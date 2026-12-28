#!/usr/bin/env python3
"""RobotFlow v3 · Local-first non-destructive LeRobot v3.0 dataset quality diagnostics.

Inspired by Robot Data Studio (Peter-cuhk/robot-data-studio) and LeRobot Dataset Visualizer.
Strictly read-only: never writes into the source dataset directory.
Multi-robot aware: infers arm, gripper, and base-velocity channels from feature names,
adapts thresholds to radian vs degree scales, reads Parquet in batches of up to
4096 rows, aggregates statistics by episode,
and guarantees strict RFC 8259 JSON (allow_nan=False).
"""
import argparse
import json
import math
import sys
from pathlib import Path


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _percentile(sorted_vals, pct):
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_vals[lo])
    return float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo))


def _feature_names(feat: dict) -> list[str]:
    names = (feat or {}).get("names")
    if isinstance(names, dict) and len(names) == 1:
        names = next(iter(names.values()))
    if isinstance(names, list):
        return [str(x) for x in names]
    return []


def _classify_channels(action_names: list[str], n_dim: int) -> dict:
    """Group action channels strictly from explicit names without SO-101 assumptions."""
    if not action_names or len(action_names) != n_dim:
        return {
            "known_semantics": False,
            "arm": list(range(n_dim)),
            "gripper": [],
            "base": [],
        }
    arm, gripper, base = [], [], []
    for idx, raw in enumerate(action_names):
        low = raw.lower()
        if "gripper" in low or "claw" in low or "hand_open" in low:
            gripper.append(idx)
        elif low.endswith(".vel") or "base_" in low or low in ("x.vel", "y.vel", "theta.vel"):
            base.append(idx)
        else:
            arm.append(idx)
    if not arm and not base:
        arm = list(range(n_dim))
    return {
        "known_semantics": True,
        "arm": arm,
        "gripper": gripper,
        "base": base,
    }


def _safe_float(val, digits: int = 3):
    if val is None:
        return None
    f = float(val)
    if not math.isfinite(f):
        return None
    return round(f, digits)


def analyze_dataset(
    dataset_root: Path,
    *,
    idle_eps: float | None = None,
    spike_multiplier: float = 3.5,
    min_spike_abs: float | None = None,
) -> dict:
    root = Path(dataset_root).expanduser().resolve()
    info_path = root / "meta" / "info.json"
    if not info_path.is_file():
        raise ValueError(f"未找到 LeRobot 数据集元数据: {info_path}")
    info = _read_json(info_path)
    if info.get("codebase_version") != "v3.0":
        raise ValueError(f"当前仅支持 LeRobot v3.0 质量体检（检测到 {info.get('codebase_version')}）")

    raw_fps = info.get("fps")
    if not isinstance(raw_fps, (int, float)) or isinstance(raw_fps, bool) or not math.isfinite(raw_fps) or raw_fps <= 0:
        raise ValueError(f"数据集元数据 fps 非法: {raw_fps}")
    fps = float(raw_fps)

    features = info.get("features") or {}
    action_names = _feature_names(features.get("action") or {})
    state_names = _feature_names(features.get("observation.state") or {})
    expected_action_shape = (features.get("action") or {}).get("shape")
    expected_action_dim = (
        int(expected_action_shape[0])
        if isinstance(expected_action_shape, list) and len(expected_action_shape) == 1 and isinstance(expected_action_shape[0], int)
        else None
    )

    try:
        import numpy as np
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError(
            f"当前 Python 缺少 pyarrow/numpy（{exc}），请在 01 页面的 runtime.pythonBin 中指向已安装 LeRobot 的环境"
        ) from exc

    data_files = sorted((root / "data").glob("chunk-*/*.parquet"))
    if not data_files:
        data_files = sorted((root / "data").rglob("*.parquet"))
    if not data_files:
        raise ValueError(f"未在 {root / 'data'} 找到任何 Parquet 数据文件")

    # Read Parquet in batches and retain per-episode rows for statistics.
    ep_rows: dict[int, dict[str, list]] = {}
    want_cols = ["episode_index", "frame_index", "timestamp", "observation.state", "action"]
    for pf in data_files:
        with pq.ParquetFile(pf) as handle:
            schema_names = set(handle.schema_arrow.names)
            cols = [c for c in want_cols if c in schema_names]
            if "episode_index" not in cols or "action" not in cols:
                raise ValueError(f"数据文件 {pf.name} 缺少 episode_index 或 action 列")
            for batch in handle.iter_batches(batch_size=4096, columns=cols):
                d = batch.to_pydict()
                ep_col = d["episode_index"]
                frame_col = d.get("frame_index")
                ts_col = d.get("timestamp")
                st_col = d.get("observation.state")
                ac_col = d["action"]
                for i, raw_ep in enumerate(ep_col):
                    if raw_ep is None:
                        continue
                    ep = int(raw_ep)
                    bucket = ep_rows.get(ep)
                    if bucket is None:
                        bucket = {
                            "ts": [], "has_ts": ts_col is not None,
                            "state": [], "has_state": st_col is not None, "action": [],
                            "frame_col_present_rows": 0,
                            "frame_col_missing_rows": 0,
                            "non_monotonic_frames": 0,
                            "invalid_frame_values": 0,
                            "frame_gaps": 0,
                        }
                        ep_rows[ep] = bucket
                    row_pos = len(bucket["action"])
                    if frame_col is not None:
                        bucket["frame_col_present_rows"] += 1
                        frame_index = frame_col[i]
                        valid_int = None
                        if isinstance(frame_index, bool):
                            valid_int = None
                        elif isinstance(frame_index, int):
                            valid_int = frame_index
                        elif isinstance(frame_index, float) and math.isfinite(frame_index) and frame_index.is_integer():
                            valid_int = int(frame_index)
                        if valid_int is None or valid_int < 0:
                            bucket["invalid_frame_values"] += 1
                            bucket["non_monotonic_frames"] += 1
                        elif valid_int != row_pos:
                            if valid_int > row_pos:
                                bucket["frame_gaps"] += 1
                            bucket["non_monotonic_frames"] += 1
                    else:
                        bucket["frame_col_missing_rows"] += 1
                    if ts_col is not None:
                        bucket["ts"].append(ts_col[i])
                    if st_col is not None:
                        bucket["state"].append(st_col[i])
                    bucket["action"].append(ac_col[i])

    ep_indices = sorted(ep_rows.keys())
    if not ep_indices:
        raise ValueError("数据集中没有可分析的回合")

    # Determine action dimension and finite magnitude scale across valid rows to adapt unit thresholds
    sample_dims = set()
    arm_abs_samples = []
    for ep in ep_indices:
        for row in ep_rows[ep]["action"]:
            if isinstance(row, (list, tuple)):
                sample_dims.add(len(row))
    n_dim = expected_action_dim or (min(sample_dims) if sample_dims else 0)
    groups = _classify_channels(action_names, n_dim) if n_dim > 0 else {"known_semantics": False, "arm": [], "gripper": [], "base": []}

    for ep in ep_indices:
        for row in ep_rows[ep]["action"][::max(1, len(ep_rows[ep]["action"]) // 20)]:
            if isinstance(row, (list, tuple)) and len(row) == n_dim:
                for idx in groups["arm"]:
                    v = row[idx]
                    if isinstance(v, (int, float)) and math.isfinite(v):
                        arm_abs_samples.append(abs(float(v)))

    max_arm_mag = max(arm_abs_samples) if arm_abs_samples else 0.0
    robot_type_str = str(info.get("robot_type") or "").lower()
    is_radian_or_norm = bool(max_arm_mag > 0 and max_arm_mag <= 3.5 and "so10" not in robot_type_str and "so_follower" not in robot_type_str)
    unit_mode = "rad_or_normalized" if is_radian_or_norm else "deg_or_wide"
    eff_idle_eps = float(idle_eps) if idle_eps is not None else (0.015 if is_radian_or_norm else 0.25)
    eff_min_spike = float(min_spike_abs) if min_spike_abs is not None else (0.35 if is_radian_or_norm else 8.0)
    eff_gripper_min_span = 0.05 if is_radian_or_norm else 3.0

    # First pass: collect raw stats per episode; count EVERY frame even for invalid episodes
    raw_eps = []
    valid_lengths = []
    valid_p95_steps = []
    total_frames_all = 0
    all_actions_min = None
    all_actions_max = None

    for ep in ep_indices:
        b = ep_rows[ep]
        act_list = b["action"]
        n_frames = len(act_list)
        non_mono_frames = b["non_monotonic_frames"]
        partial_frame_col = bool(b["frame_col_present_rows"] > 0 and b["frame_col_missing_rows"] > 0)
        invalid_frame_values = b["invalid_frame_values"]
        frame_gaps = b["frame_gaps"]
        total_frames_all += n_frames

        # Check ragged rows or missing action dims
        ragged = any((not isinstance(r, (list, tuple)) or len(r) != n_dim) for r in act_list) if n_dim > 0 else True
        if n_frames < 2 or ragged:
            raw_eps.append({
                "episode_index": ep,
                "length": n_frames,
                "duration_s": round(n_frames / fps, 2),
                "non_monotonic_frames": non_mono_frames,
                "partial_frame_col": partial_frame_col,
                "invalid_frame_values": invalid_frame_values,
                "frame_gaps": frame_gaps,
                "invalid": True,
                "invalid_reason": "动作向量维度不一致或存在残缺行" if ragged else f"回合帧数过少 ({n_frames} 帧)",
            })
            continue

        act = np.asarray(act_list, dtype=np.float64)
        non_finite_act = int((~np.isfinite(act)).sum())

        has_state = bool(b["has_state"] and len(b["state"]) == n_frames)
        state_ragged = False
        non_finite_st = 0
        st = None
        if has_state:
            st_dims = {len(r) for r in b["state"] if isinstance(r, (list, tuple))}
            if len(st_dims) == 1 and all(isinstance(r, (list, tuple)) for r in b["state"]):
                st = np.asarray(b["state"], dtype=np.float64)
                non_finite_st = int((~np.isfinite(st)).sum())
            else:
                state_ragged = True
        non_finite_total = non_finite_act + non_finite_st

        # Timestamp checks (independent finiteness check — never let NaN pass silently!)
        non_finite_ts = 0
        non_mono_ts = 0
        ts_jitter = None
        if b["has_ts"] and len(b["ts"]) == n_frames:
            ts = np.asarray([float("nan") if x is None else float(x) for x in b["ts"]], dtype=np.float64)
            non_finite_ts = int((~np.isfinite(ts)).sum())
            if non_finite_ts == 0 and n_frames >= 2:
                dt = np.diff(ts)
                non_mono_ts = int((dt <= 0).sum())
                ts_jitter = float(np.max(np.abs(dt - (1.0 / fps))))
        else:
            ts_jitter = 0.0

        # Compute motion metrics strictly over finite diffs so NaN never contaminates outputs
        motion_cols = groups["arm"] if groups["arm"] else list(range(n_dim))
        p95_step = None
        max_step = None
        max_jerk = None
        if non_finite_act == 0:
            d_act = np.abs(np.diff(act[:, motion_cols], axis=0))
            step_max_per_frame = d_act.max(axis=1)
            p95_step = float(np.percentile(step_max_per_frame, 95))
            max_step = float(step_max_per_frame.max())
            if n_frames >= 3:
                max_jerk = float(np.abs(np.diff(act[:, motion_cols], n=2, axis=0)).max())
            else:
                max_jerk = 0.0

            cur_min = np.min(act, axis=0)
            cur_max = np.max(act, axis=0)
            all_actions_min = cur_min if all_actions_min is None else np.minimum(all_actions_min, cur_min)
            all_actions_max = cur_max if all_actions_max is None else np.maximum(all_actions_max, cur_max)

        # Idle head/tail detection using finite state (or finite action if no state column)
        idle_src = st if (st is not None and non_finite_st == 0) else (act if non_finite_act == 0 else None)
        idle_head_ratio = None
        idle_tail_ratio = None
        idle_total_ratio = None
        if idle_src is not None and idle_src.shape[0] >= 2:
            d_st = np.abs(np.diff(idle_src, axis=0)).max(axis=1)
            idle_mask = d_st < eff_idle_eps
            head_idle = 0
            for flag in idle_mask:
                if flag:
                    head_idle += 1
                else:
                    break
            tail_idle = 0
            for flag in idle_mask[::-1]:
                if flag:
                    tail_idle += 1
                else:
                    break
            idle_head_ratio = head_idle / n_frames
            idle_tail_ratio = tail_idle / n_frames
            idle_total_ratio = float(idle_mask.mean())

        gripper_span = None
        if groups["gripper"] and non_finite_act == 0:
            spans = [float(act[:, g_idx].max() - act[:, g_idx].min()) for g_idx in groups["gripper"]]
            gripper_span = min(spans) if spans else None

        zero_var_dims = []
        if non_finite_act == 0:
            dim_std = np.std(act, axis=0)
            zero_var_dims = [
                (action_names[idx] if idx < len(action_names) else f"dim_{idx}")
                for idx, s in enumerate(dim_std)
                if math.isfinite(float(s)) and float(s) < 1e-4
            ]

        is_clean_for_stats = (
            non_finite_total == 0 and non_finite_ts == 0 and not state_ragged
            and non_mono_ts == 0 and non_mono_frames == 0 and not partial_frame_col
        )
        if is_clean_for_stats:
            valid_lengths.append(n_frames)
            if p95_step is not None:
                valid_p95_steps.append(p95_step)

        raw_eps.append({
            "episode_index": ep,
            "length": int(n_frames),
            "duration_s": round(n_frames / fps, 2),
            "non_finite": non_finite_total,
            "non_finite_ts": non_finite_ts,
            "state_ragged": state_ragged,
            "idle_head_ratio": _safe_float(idle_head_ratio, 3),
            "idle_tail_ratio": _safe_float(idle_tail_ratio, 3),
            "idle_total_ratio": _safe_float(idle_total_ratio, 3),
            "p95_action_step": _safe_float(p95_step, 3),
            "max_action_step": _safe_float(max_step, 3),
            "max_jerk": _safe_float(max_jerk, 3),
            "gripper_span": _safe_float(gripper_span, 3),
            "zero_var_dims": zero_var_dims,
            "timestamp_max_jitter_s": _safe_float(ts_jitter, 4),
            "non_monotonic_ts": non_mono_ts,
            "non_monotonic_frames": non_mono_frames,
            "partial_frame_col": partial_frame_col,
            "invalid_frame_values": invalid_frame_values,
            "frame_gaps": frame_gaps,
            "invalid": False,
        })

    sorted_lens = sorted(valid_lengths) if valid_lengths else sorted(e["length"] for e in raw_eps)
    med_len = _percentile(sorted_lens, 50)
    q1_len = _percentile(sorted_lens, 25)
    q3_len = _percentile(sorted_lens, 75)
    iqr_len = max(q3_len - q1_len, med_len * 0.25, 30.0)
    len_lo = max(15.0, q1_len - 1.5 * iqr_len)
    len_hi = q3_len + 1.8 * iqr_len

    med_p95_step = _percentile(sorted(valid_p95_steps), 50) if valid_p95_steps else (0.05 if is_radian_or_norm else 1.0)
    spike_thr = max(eff_min_spike, med_p95_step * spike_multiplier)

    episodes_out = []
    counts = {"PASS": 0, "REVIEW": 0, "EXCLUDE": 0}
    suggested_delete = []

    for item in raw_eps:
        non_mono_frames = item["non_monotonic_frames"]
        partial_frame_col = item.get("partial_frame_col", False)
        frame_flags = []
        if partial_frame_col:
            frame_flags.append("跨分片仅部分文件包含 frame_index 列（帧索引覆盖不完整）")
        if non_mono_frames:
            details = []
            if item.get("invalid_frame_values"):
                details.append(f"非法/非整数/负值 {item['invalid_frame_values']} 处")
            if item.get("frame_gaps"):
                details.append(f"跳号/起点错位 {item['frame_gaps']} 处")
            rem = non_mono_frames - item.get("invalid_frame_values", 0) - item.get("frame_gaps", 0)
            if rem > 0:
                details.append(f"回退/重复 {rem} 处")
            detail_txt = "，".join(details) if details else f"{non_mono_frames} 处"
            frame_flags.append(f"帧索引异常 ({detail_txt})")
        if item.get("invalid"):
            episodes_out.append({
                "episode_index": item["episode_index"],
                "length": item["length"],
                "duration_s": item["duration_s"],
                "idle_head_ratio": None,
                "idle_tail_ratio": None,
                "idle_total_ratio": None,
                "p95_action_step": None,
                "max_action_step": None,
                "max_jerk": None,
                "gripper_span": None,
                "zero_var_dims": [],
                "timestamp_max_jitter_s": None,
                "non_monotonic_ts": 0,
                "non_monotonic_frames": non_mono_frames,
                "partial_frame_col": partial_frame_col,
                "non_finite": 0,
                "non_finite_ts": 0,
                "score": 0,
                "status": "EXCLUDE",
                "flags": [item["invalid_reason"], *frame_flags],
            })
            counts["EXCLUDE"] += 1
            suggested_delete.append(item["episode_index"])
            continue

        score = 100
        flags = []
        hard_exclude = False

        if item["non_finite"] > 0:
            score -= 65
            hard_exclude = True
            flags.append(f"含 {item['non_finite']} 个 NaN/Inf 状态或动作数值")
        if item["non_finite_ts"] > 0:
            score -= 65
            hard_exclude = True
            flags.append(f"含 {item['non_finite_ts']} 个 NaN/Inf 非法时间戳")
        if item["state_ragged"]:
            score -= 60
            hard_exclude = True
            flags.append("observation.state 行维度残缺不一致")
        if item["non_monotonic_ts"] > 0:
            score -= 45
            hard_exclude = True
            flags.append(f"时间戳回退/重复 ({item['non_monotonic_ts']} 处)")
        if non_mono_frames or partial_frame_col:
            score -= 45
            hard_exclude = True
            flags.extend(frame_flags)

        if item["length"] < len_lo:
            score -= 28
            flags.append(f"回合过短 ({item['duration_s']}s)")
        elif item["length"] > len_hi:
            score -= 15
            flags.append(f"回合偏长 ({item['duration_s']}s)")
        if item["idle_head_ratio"] is not None and item["idle_head_ratio"] >= 0.20:
            score -= 12
            flags.append(f"开头静止发呆 {int(item['idle_head_ratio'] * 100)}%")
        if item["idle_tail_ratio"] is not None and item["idle_tail_ratio"] >= 0.20:
            score -= 12
            flags.append(f"结尾静止发呆 {int(item['idle_tail_ratio'] * 100)}%")
        if item["max_action_step"] is not None and item["max_action_step"] > spike_thr:
            score -= 22
            flags.append(f"动作跳变毛刺 (max Δ={item['max_action_step']:.3f})")
        if item["timestamp_max_jitter_s"] is not None and item["timestamp_max_jitter_s"] > max(0.12, 3.5 / fps):
            score -= 14
            flags.append(f"帧间隔掉帧抖动 ({item['timestamp_max_jitter_s'] * 1000:.0f}ms)")
        if item["gripper_span"] is not None and item["gripper_span"] < eff_gripper_min_span:
            score -= 18
            flags.append(f"夹爪几乎无开合变化 (span={item['gripper_span']:.2f})")
        if item["zero_var_dims"]:
            score -= 12
            flags.append("零方差通道: " + ",".join(item["zero_var_dims"][:3]))

        score = max(0, min(100, int(round(score))))
        if hard_exclude or (groups["known_semantics"] and score < 60):
            status = "EXCLUDE"
            suggested_delete.append(item["episode_index"])
        elif score < 85 or flags:
            status = "REVIEW"
        else:
            status = "PASS"

        counts[status] += 1
        out_item = {k: v for k, v in item.items() if k not in ("invalid", "state_ragged", "invalid_frame_values", "frame_gaps")}
        out_item["score"] = score
        out_item["status"] = status
        out_item["flags"] = flags
        episodes_out.append(out_item)

    avg_score = round(sum(e["score"] for e in episodes_out) / len(episodes_out), 1)
    return {
        "dataset_root": str(root),
        "codebase_version": info.get("codebase_version"),
        "robot_type": info.get("robot_type"),
        "fps": fps,
        "unit_mode": unit_mode,
        "channel_groups": groups,
        "total_episodes": len(episodes_out),
        "total_frames": int(total_frames_all),
        "action_names": action_names,
        "state_names": state_names,
        "duration_s": {
            "min": round(sorted_lens[0] / fps, 2) if sorted_lens else 0.0,
            "median": round(med_len / fps, 2) if sorted_lens else 0.0,
            "p90": round(_percentile(sorted_lens, 90) / fps, 2) if sorted_lens else 0.0,
            "max": round(sorted_lens[-1] / fps, 2) if sorted_lens else 0.0,
        },
        "thresholds": {
            "idle_eps": eff_idle_eps,
            "spike_thr": round(spike_thr, 3),
            "len_lo_s": round(len_lo / fps, 2),
            "len_hi_s": round(len_hi / fps, 2),
        },
        "overall_score": avg_score,
        "counts": counts,
        "suggested_delete": suggested_delete,
        "action_range": {
            "min": [_safe_float(x, 3) for x in all_actions_min] if all_actions_min is not None else [],
            "max": [_safe_float(x, 3) for x in all_actions_max] if all_actions_max is not None else [],
        },
        "episodes": episodes_out,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="RobotFlow v3 · Read-only LeRobot v3.0 dataset quality auditor")
    ap.add_argument("dataset_root", type=Path, help="Local LeRobot v3.0 dataset root directory")
    ap.add_argument("--idle-eps", type=float, default=None)
    ap.add_argument("--json", action="store_true", help="Emit strict RFC 8259 JSON output")
    args = ap.parse_args(argv)
    try:
        res = analyze_dataset(args.dataset_root, idle_eps=args.idle_eps)
    except Exception as exc:
        if args.json:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False, allow_nan=False))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(res, ensure_ascii=False, allow_nan=False))
    else:
        print(
            f"Dataset: {res['dataset_root']} | episodes={res['total_episodes']} frames={res['total_frames']} "
            f"unit={res['unit_mode']} score={res['overall_score']}/100 | "
            f"PASS={res['counts']['PASS']} REVIEW={res['counts']['REVIEW']} EXCLUDE={res['counts']['EXCLUDE']}"
        )
        if res["suggested_delete"]:
            print("Suggested delete_episodes:", ",".join(map(str, res["suggested_delete"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
