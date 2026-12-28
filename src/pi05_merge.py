#!/usr/bin/env python3
"""RobotFlow v3 · Safe non-destructive π0.5 / VLA checkpoint weight merger (Model Arithmetic).

Inspired by OpenDriveLab χ₀ Model Arithmetic: interpolates ONLY verified policy/adapter weight shards
  theta_merged = alpha * theta_A + (1 - alpha) * theta_B
into a brand-new sibling staging directory and publishes atomically, without ever touching
either parent checkpoint or interpolating preprocessor/postprocessor normalization tensors.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import robotflow as rf  # noqa: E402

CONFIG_STRICT_KEYS = (
    "type",
    "input_features",
    "output_features",
    "normalization_mapping",
    "chunk_size",
    "n_action_steps",
    "horizon",
    "use_relative_actions",
    "paligemma_variant",
    "action_expert_variant",
)
CONFIG_IGNORED_KEYS = frozenset({
    "repo_id", "private", "tags", "license", "push_to_hub", "pretrained_path",
    "pretrained_revision", "device",
})
CONFIG_ADAPTER_IGNORED_KEYS = frozenset({
    "repo_id", "private", "tags", "license", "push_to_hub", "device",
})


def _reject_json_constant(token: str):
    raise ValueError(f"配置文件包含非法非标准 JSON 数值常量 `{token}`，拒绝融合")


def _validate_finite_json(obj, label: str) -> None:
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError(f"{label} 包含非有限浮点值（NaN/Inf/溢出），拒绝融合")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _validate_finite_json(v, f"{label}.{k}")
    elif isinstance(obj, list):
        for idx, v in enumerate(obj):
            _validate_finite_json(v, f"{label}[{idx}]")


def _load_strict_json_object(path: Path, label: str) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)
    if not isinstance(data, dict):
        raise ValueError(f"{label} 必须为 JSON 对象: {path.name}")
    _validate_finite_json(data, label)
    return data


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_no_symlink_ancestors(path: Path, label: str) -> None:
    raw = Path(path).expanduser()
    cur = raw if raw.is_absolute() else (Path.cwd() / raw)
    # Walk from top existing ancestor down to target without resolving symlinks first
    for part in [cur, *cur.parents]:
        if part.is_symlink():
            raise ValueError(f"{label} 路径或其上级目录包含符号链接，出于隔离安全拒绝访问: {part}")


def _resolve_model_dir(path: Path, label: str) -> Path:
    _check_no_symlink_ancestors(path, label)
    p = Path(path).expanduser().resolve()
    if not p.is_dir():
        raise ValueError(f"{label} 目录不存在: {p}")
    sub = p / "pretrained_model"
    if sub.exists() or sub.is_symlink():
        if sub.is_symlink():
            raise ValueError(f"{label} 的 pretrained_model 为符号链接，拒绝融合: {sub}")
        if (sub / "config.json").is_file():
            return sub
    return p


def _collect_weight_shards(model_dir: Path, label: str) -> list[Path]:
    files = rf.weights_files(model_dir)
    for f in files:
        if f.is_symlink():
            raise ValueError(f"{label} 权重文件为符号链接，拒绝融合: {f.name}")
    return sorted(files, key=lambda x: x.name)


def _collect_processor_artifacts(model_dir: Path, weight_names: set[str]) -> dict[str, Path]:
    out = {}
    for item in sorted(model_dir.iterdir(), key=lambda x: x.name):
        if item.name in weight_names:
            continue
        if item.is_symlink():
            raise ValueError(f"检查点目录含符号链接文件，拒绝融合: {item}")
        if item.is_file():
            # Processor configs and processor safetensors (normalization stats)
            if item.name.endswith(".safetensors") or "processor" in item.name.lower():
                out[item.name] = item
    return out


def inspect_merge(ckpt_a: Path, ckpt_b: Path, output_dir: Path, alpha: float) -> dict:
    if not (0.0 < alpha < 1.0):
        raise ValueError(f"融合权重 alpha 必须在 (0, 1) 之间，收到 {alpha}")

    raw_out = Path(output_dir).expanduser()
    _check_no_symlink_ancestors(raw_out, "目标输出目录")
    if raw_out.exists() or raw_out.is_symlink():
        raise ValueError(f"目标输出目录已存在（禁止覆盖）: {raw_out}")

    dir_a = _resolve_model_dir(ckpt_a, "检查点 A")
    dir_b = _resolve_model_dir(ckpt_b, "检查点 B")
    out = raw_out.resolve()

    if out.exists() or out.is_symlink():
        raise ValueError(f"目标输出目录已存在（禁止覆盖）: {out}")
    if dir_a == dir_b:
        raise ValueError("检查点 A 与 B 指向同一目录，无需融合")
    for parent_lbl, pdir in (("检查点 A", dir_a), ("检查点 B", dir_b)):
        if out == pdir or out.is_relative_to(pdir) or pdir.is_relative_to(out):
            raise ValueError(f"目标输出目录与{parent_lbl}路径重叠，禁止嵌套写入: {out}")

    cfg_a_path = dir_a / "config.json"
    cfg_b_path = dir_b / "config.json"
    if not cfg_a_path.is_file() or cfg_a_path.is_symlink():
        raise ValueError(f"检查点 A 缺少有效 config.json: {dir_a}")
    if not cfg_b_path.is_file() or cfg_b_path.is_symlink():
        raise ValueError(f"检查点 B 缺少有效 config.json: {dir_b}")

    cfg_a = _load_strict_json_object(cfg_a_path, "检查点 A config.json")
    cfg_b = _load_strict_json_object(cfg_b_path, "检查点 B config.json")
    if not isinstance(cfg_a.get("type"), str) or not cfg_a["type"].strip():
        raise ValueError("检查点 A 的 config.json 缺少有效的模型 `type` 字段")
    if not isinstance(cfg_b.get("type"), str) or not cfg_b["type"].strip():
        raise ValueError("检查点 B 的 config.json 缺少有效的模型 `type` 字段")

    # Detect PEFT/LoRA adapter checkpoints before deciding ignored keys
    adapter_a_path = dir_a / "adapter_config.json"
    adapter_b_path = dir_b / "adapter_config.json"
    has_adapter_a = adapter_a_path.exists() or adapter_a_path.is_symlink()
    has_adapter_b = adapter_b_path.exists() or adapter_b_path.is_symlink()

    # Select ONLY true policy/adapter weight shards via robotflow.weights_files()
    files_a = _collect_weight_shards(dir_a, "检查点 A")
    files_b = _collect_weight_shards(dir_b, "检查点 B")
    names_a = [f.name for f in files_a]
    names_b = [f.name for f in files_b]
    is_adapter = (
        has_adapter_a
        or has_adapter_b
        or any("adapter" in n.lower() for n in (*names_a, *names_b))
    )

    ignored_keys = CONFIG_ADAPTER_IGNORED_KEYS if is_adapter else CONFIG_IGNORED_KEYS
    other_keys = (cfg_a.keys() | cfg_b.keys()) - ignored_keys - set(CONFIG_STRICT_KEYS)
    for key in (*CONFIG_STRICT_KEYS, *sorted(other_keys)):
        same_presence = (key in cfg_a) == (key in cfg_b)
        same_value = json.dumps(cfg_a.get(key), sort_keys=True, allow_nan=False) == json.dumps(
            cfg_b.get(key), sort_keys=True, allow_nan=False
        )
        if not same_presence or not same_value:
            raise ValueError(f"检查点 A/B 的模型配置字段 `{key}` 不一致，拒绝融合")

    if names_a != names_b:
        raise ValueError(f"两个检查点的主权重分片文件不一致: {names_a} vs {names_b}")

    adapter_config_sha = None
    if is_adapter:
        if not adapter_a_path.is_file() or adapter_a_path.is_symlink():
            raise ValueError(f"适配器检查点 A 缺少有效 adapter_config.json: {dir_a}")
        if not adapter_b_path.is_file() or adapter_b_path.is_symlink():
            raise ValueError(f"适配器检查点 B 缺少有效 adapter_config.json: {dir_b}")
        acfg_a = _load_strict_json_object(adapter_a_path, "检查点 A adapter_config.json")
        acfg_b = _load_strict_json_object(adapter_b_path, "检查点 B adapter_config.json")
        for key in sorted(acfg_a.keys() | acfg_b.keys()):
            same_presence = (key in acfg_a) == (key in acfg_b)
            same_value = json.dumps(acfg_a.get(key), sort_keys=True, allow_nan=False) == json.dumps(
                acfg_b.get(key), sort_keys=True, allow_nan=False
            )
            if not same_presence or not same_value:
                raise ValueError(f"适配器检查点 A/B 的 adapter_config.json 字段 `{key}` 不一致，拒绝融合")
        adapter_config_sha = {"a_sha256": _sha256(adapter_a_path), "b_sha256": _sha256(adapter_b_path)}

    # Verify processor/normalization state is identical (never blindly average normalization stats!)
    proc_a = _collect_processor_artifacts(dir_a, set(names_a))
    proc_b = _collect_processor_artifacts(dir_b, set(names_b))
    if set(proc_a.keys()) != set(proc_b.keys()):
        raise ValueError(f"检查点 A/B 的预处理器或归一化统计文件列表不一致: {sorted(proc_a)} vs {sorted(proc_b)}")
    for pname in sorted(proc_a):
        if _sha256(proc_a[pname]) != _sha256(proc_b[pname]):
            raise ValueError(
                f"预处理器/归一化状态文件 `{pname}` 在 A/B 间不一致（禁止直接插值归一化统计，请先确保两个检查点共享同一归一化基线）"
            )

    try:
        from safetensors import safe_open
    except ImportError as exc:
        raise RuntimeError(
            f"当前 Python 缺少 safetensors（{exc}），请在 01 页面的 runtime.pythonBin 中指向已安装 LeRobot/π0.5 的环境"
        ) from exc

    total_tensors = 0
    total_params = 0
    for fa, fb in zip(files_a, files_b):
        with safe_open(str(fa), framework="pt", device="cpu") as sa, safe_open(str(fb), framework="pt", device="cpu") as sb:
            keys_a = set(sa.keys())
            keys_b = set(sb.keys())
            if keys_a != keys_b:
                diff = sorted(keys_a.symmetric_difference(keys_b))[:5]
                raise ValueError(f"分片 {fa.name} 权重键不一致（示例: {diff}）")
            for k in sorted(keys_a):
                sl_a = sa.get_slice(k)
                sl_b = sb.get_slice(k)
                if sl_a.get_shape() != sl_b.get_shape():
                    raise ValueError(f"张量 {k} 形状不匹配: {sl_a.get_shape()} vs {sl_b.get_shape()}")
                if sl_a.get_dtype() != sl_b.get_dtype():
                    raise ValueError(f"张量 {k} 数据类型不匹配: {sl_a.get_dtype()} vs {sl_b.get_dtype()}")
                total_tensors += 1
                prod = 1
                for dim in sl_a.get_shape():
                    prod *= dim
                total_params += prod

    return {
        "policy_type": cfg_a.get("type"),
        "ckpt_a": str(dir_a),
        "ckpt_b": str(dir_b),
        "output_dir": str(out),
        "alpha": alpha,
        "beta": round(1.0 - alpha, 6),
        "shards": names_a,
        "is_adapter": is_adapter,
        "adapter_config_sha256": adapter_config_sha,
        "processor_files_verified": sorted(proc_a.keys()),
        "total_tensors": total_tensors,
        "total_params": total_params,
        "compatible": True,
        "experimental": True,
    }


def merge_checkpoints(ckpt_a: Path, ckpt_b: Path, output_dir: Path, alpha: float, *, execute: bool = False) -> dict:
    plan = inspect_merge(ckpt_a, ckpt_b, output_dir, alpha)
    if not execute:
        plan["executed"] = False
        return plan

    import torch
    from safetensors.torch import load_file, save_file

    dir_a = Path(plan["ckpt_a"])
    dir_b = Path(plan["ckpt_b"])
    out = Path(plan["output_dir"])
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".rf_merge_staging_", dir=str(out.parent)))

    weight_set = set(plan["shards"])
    try:
        # Copy non-weight files (config, verified identical processor JSON/safetensors, tokenizer)
        for item in dir_a.iterdir():
            if item.is_symlink():
                raise ValueError(f"跳过并拒绝符号链接文件: {item}")
            if item.is_file() and item.name not in weight_set:
                shutil.copy2(item, staging / item.name)

        shard_hashes = {}
        for shard_name in plan["shards"]:
            fa = dir_a / shard_name
            fb = dir_b / shard_name
            ta = load_file(str(fa), device="cpu")
            tb = load_file(str(fb), device="cpu")
            merged = {}
            for k, va in ta.items():
                vb = tb[k]
                if va.dtype != vb.dtype or va.shape != vb.shape:
                    raise ValueError(f"张量 {k} 在加载时发生形状或类型不匹配")
                if va.is_floating_point():
                    if not torch.isfinite(va).all() or not torch.isfinite(vb).all():
                        raise ValueError(f"源权重张量 {k} 包含 NaN/Inf，拒绝融合")
                    m = (va.to(torch.float32) * alpha + vb.to(torch.float32) * (1.0 - alpha)).to(va.dtype)
                    if not torch.isfinite(m).all():
                        raise ValueError(f"融合后张量 {k} 溢出为非有限数值，中止写入")
                else:
                    if not torch.equal(va, vb):
                        raise ValueError(f"非浮点缓冲区张量 {k} 在 A/B 间不一致，拒绝静默偏向检查点 A")
                    m = va.clone()
                merged[k] = m
            out_shard = staging / shard_name
            save_file(merged, str(out_shard))
            shard_hashes[shard_name] = {
                "a_sha256": _sha256(fa),
                "b_sha256": _sha256(fb),
                "merged_sha256": _sha256(out_shard),
            }

        # Verify saved shards can be reopened cleanly via robotflow.weights_files
        rf.weights_files(staging)

        receipt = {
            "format": "robotflow_model_arithmetic_v2",
            "experimental": True,
            "verified_for_hardware": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "policy_type": plan["policy_type"],
            "ckpt_a": str(dir_a),
            "ckpt_b": str(dir_b),
            "alpha": alpha,
            "beta": round(1.0 - alpha, 6),
            "total_tensors": plan["total_tensors"],
            "total_params": plan["total_params"],
            "processor_files_verified": plan["processor_files_verified"],
            "is_adapter": plan.get("is_adapter", False),
            "adapter_config_sha256": plan.get("adapter_config_sha256"),
            "shards": shard_hashes,
            "note": "Experimental Model Arithmetic interpolation of policy weights only; processor stats verified identical; original checkpoints untouched. Perform offline & safe hardware validation before deployment.",
        }
        (staging / "robotflow_merge_receipt.json").write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )

        # Atomic publish without overwriting an existing destination
        if out.exists() or out.is_symlink():
            raise ValueError(f"目标输出目录已被占用（禁止覆盖）: {out}")
        os.rename(staging, out)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    plan["executed"] = True
    plan["receipt"] = str(out / "robotflow_merge_receipt.json")
    return plan


def main(argv=None):
    ap = argparse.ArgumentParser(description="RobotFlow v3 · Safe π0.5 / VLA checkpoint weight merger")
    ap.add_argument("--ckpt-a", required=True, type=Path)
    ap.add_argument("--ckpt-b", required=True, type=Path)
    ap.add_argument("--output-dir", required=True, type=Path)
    ap.add_argument("--alpha", type=float, default=0.5, help="Weight for checkpoint A in (0, 1)")
    ap.add_argument("--execute", action="store_true", help="Actually write merged checkpoint (default preview only)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        res = merge_checkpoints(args.ckpt_a, args.ckpt_b, args.output_dir, args.alpha, execute=args.execute)
    except Exception as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False, allow_nan=False))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(res, ensure_ascii=False, allow_nan=False))
    else:
        mode = "MERGED" if res["executed"] else "PREVIEW"
        print(f"[{mode}] {res['policy_type']} tensors={res['total_tensors']} params={res['total_params']} alpha={res['alpha']} -> {res['output_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
