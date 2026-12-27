#!/usr/bin/env python3
"""RobotFlow v2.1. Extensible offline configuration, preflight, Ubuntu setup, and explicit LeRobot CLI dispatch."""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import importlib.metadata as packages
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import struct
import tempfile
import time
from datetime import datetime, timezone

if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8")

# The browser only encodes JSON here. Neither a recorded command nor a shell is accepted.
PACKAGE = ""
HERE = Path(__file__).resolve().parent
REGISTRY_ORDER = ("ubuntu_presets", "hardware", "policies", "optimizations", "data_ops")

MOTION = {"calibrate-robot", "calibrate-teacher", "teleop", "record", "replay", "rollout"}
STAGES = [
    "find-port",
    "find-cameras",
    "calibrate-robot",
    "calibrate-teacher",
    "teleop",
    "record",
    "viz",
    "replay",
    "train",
    "rollout",
]
EDIT_OPS = {
    "recompute_stats",
    "modify_tasks",
    "delete_episodes",
    "split",
    "merge",
    "remove_features",
    "convert_video",
}

LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
FIELD = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*")
REPO_ID_RE = re.compile(r"[\w-]+/[\w.-]+", re.ASCII)
ENDPOINT_RE = re.compile(r"^(?:tcp://|tcp/)?[a-zA-Z0-9._-]+:\d{1,5}$")
CAN_IFACE_RE = re.compile(r"^[a-zA-Z0-9_.-]{1,15}$")
UPSTREAM_ONLY_OPTS = {"rtc_guided", "rtc_trained", "peft_lora", "remote_server", "rollout_dagger"}
UPSTREAM_ONLY_POLICIES = {"groot", "xvla"}
RESERVED_POLICY_KEYS = {
    "path",
    "pretrained_path",
    "type",
    "push_to_hub",
    "repo_id",
    "trust_remote_code",
    "device",
    "normalization_mapping",
    "use_relative_actions", "optimizer_lr", "optimizer_weight_decay", "optimizer_grad_clip_norm",
}
RESERVED_ROLLOUT_KEYS = {
    "policy",
    "robot",
    "teleop",
    "device",
    "fps",
    "task",
    "duration",
    "inference",
    "strategy", "dataset", "rename_map", "play_sounds", "resume",
    "interactive", "return_to_initial_position",
}
RESERVED_SAFETY_KEYS = {
    "hold_position_on_connect",
    "disable_torque_on_disconnect",
    "max_relative_target",
    "left_arm_config.hold_position_on_connect",
    "left_arm_config.disable_torque_on_disconnect",
    "left_arm_config.max_relative_target",
    "right_arm_config.hold_position_on_connect",
    "right_arm_config.disable_torque_on_disconnect",
    "right_arm_config.max_relative_target",
}
RESERVED_CAMERA_KEYS = {"type", "index_or_path", "serial_number_or_name", "width", "height", "fps", "use_depth", "fourcc"}
CLI_MODULES = {
    "lerobot-train": "lerobot.scripts.lerobot_train",
    "lerobot-rollout": "lerobot.scripts.lerobot_rollout",
    "lerobot-record": "lerobot.scripts.lerobot_record",
    "lerobot-calibrate": "lerobot.scripts.lerobot_calibrate",
    "lerobot-teleoperate": "lerobot.scripts.lerobot_teleoperate",
    "lerobot-replay": "lerobot.scripts.lerobot_replay",
    "lerobot-find-port": "lerobot.scripts.lerobot_find_port",
    "lerobot-find-cameras": "lerobot.scripts.lerobot_find_cameras",
    "lerobot-dataset-viz": "lerobot.scripts.lerobot_dataset_viz",
    "lerobot-edit-dataset": "lerobot.scripts.lerobot_edit_dataset",
    "lerobot-policy-server": "lerobot.scripts.lerobot_policy_server",
}
DEFAULT_COLLECTION = {
    "episodeTimeS": 60,
    "resetTimeS": 15,
    "displayData": True,
    "displayMode": "rerun",
    "displayPort": None,
    "displayFps": None,
    "displayCompressed": False,
    "playSounds": False,
    "resume": False,
    "videoEncoding": True,
    "streamingEncoding": False,
    "videoEncodingBatchSize": 1,
    "imageWriterThreads": None,
    "imageWriterProcesses": None,
    "multiTasks": [],
    "extraArgs": [],
}
ALLOWED_COLLECTION_EXTRA_KEYS = {
    "--dataset.encoder_threads",
    "--dataset.encoder_queue_maxsize",
    "--dataset.rgb_encoder.crf",
    "--dataset.rgb_encoder.preset",
    "--dataset.rgb_encoder.g",
    "--dataset.rgb_encoder.pix_fmt",
    "--dataset.rgb_encoder.fast_decode",
    "--dataset.rgb_encoder.video_backend",
    "--dataset.depth_encoder.vcodec",
    "--dataset.depth_encoder.crf",
    "--dataset.depth_encoder.preset",
    "--dataset.depth_encoder.g",
    "--dataset.depth_encoder.pix_fmt",
    "--dataset.depth_encoder.depth_min",
    "--dataset.depth_encoder.depth_max",
    "--dataset.depth_encoder.shift",
    "--dataset.depth_encoder.use_log",
    "--dataset.tags",
    "--dataset.no_stamp",
    "--display_ip",
}
EXTRA_ARG_RE = re.compile(r"^--[A-Za-z_][A-Za-z0-9_.-]*=[^\r\n\x00]+$")
DEFAULT_ROLLOUT = {
    "interactive": False,
    "returnToInitialPosition": False,
    "displayData": False,
    "displayMode": "rerun",
    "displayPort": 9877,
    "interpolationMultiplier": 1,
}
DEFAULT_HARDWARE_SAFETY = {
    "holdPositionOnConnect": None,
    "disableTorqueOnDisconnect": None,
    "maxRelativeTarget": None,
    "calibrationIdOverride": "",
    "leaderCalibrationIdOverride": "",
}
DEFAULT_RUNTIME = {
    "pythonBin": "",
    "extraPath": "",
    "offlineMode": False,
    "numWorkers": None,
}
SAFETY_FIELD_MAP = (
    ("holdPositionOnConnect", "hold_position_on_connect"),
    ("disableTorqueOnDisconnect", "disable_torque_on_disconnect"),
    ("maxRelativeTarget", "max_relative_target"),
)


def need(ok, message):
    if not ok:
        raise ValueError(message)


def clean(value, label):
    need(isinstance(value, str) and value.strip() and all(ord(c) >= 32 for c in value), f"{label} 不能为空或含控制字符")
    return value.strip()


def identifier(value, label):
    need(isinstance(value, str) and LABEL.fullmatch(clean(value, label)) and value == value.strip(),
         f"{label} 仅用字母、数字、短横线和下划线，且以字母或数字开头")
    return value


def integer(v, low, high, what):
    need(type(v) is int and low <= v <= high, f"{what} 需为 {low} 到 {high} 的整数")
    return v


def number(v, low, high, what):
    need(type(v) in (int, float) and math.isfinite(v) and low <= v <= high, f"{what} 需为 {low} 到 {high} 的有限数值")
    return v


def read_json(path):
    with Path(path).open("r", encoding="utf-8-sig") as f:
        obj = json.load(f)
    if not isinstance(obj, dict):
        raise ValueError(f"{path} 顶层需要 JSON 对象")
    return obj


def _load_base_catalog():
    if PACKAGE:
        bundle = json.loads(base64.b64decode(PACKAGE))
        if isinstance(bundle, dict) and isinstance(bundle.get("catalog"), dict):
            return bundle, bundle["catalog"]
    else:
        bundle = {}

    reg_dir = HERE / "registry"
    if reg_dir.is_dir():
        cat = {}
        for name in REGISTRY_ORDER:
            fp = reg_dir / f"{name}.json"
            if fp.is_file():
                cat.update(read_json(fp))
        if cat.get("hardware") and cat.get("policies"):
            return bundle, cat

    return bundle, read_json(HERE / "catalog.json")


BUNDLE, CAT = _load_base_catalog()


def merge_catalog(base_cat, *extensions):
    """Return a merged copy of catalog with custom hardware/policies/optimizations/dataOps applied."""
    merged = copy.deepcopy(base_cat)
    for key in ("hardware", "policies", "optimizations", "dataOps", "references"):
        merged.setdefault(key, [])

    def upsert(items, incoming, id_key):
        if not incoming:
            return items
        need(isinstance(incoming, list), f"扩展注册表 {id_key} 列表必须为数组")
        by_id = {item[id_key]: idx for idx, item in enumerate(items) if isinstance(item, dict) and id_key in item}
        out = list(items)
        for entry in incoming:
            need(isinstance(entry, dict) and id_key in entry, f"扩展条目缺少 {id_key}")
            identifier(entry[id_key], f"扩展 {id_key}")
            item_copy = copy.deepcopy(entry)
            if entry[id_key] in by_id:
                out[by_id[entry[id_key]]] = item_copy
            else:
                by_id[entry[id_key]] = len(out)
                out.append(item_copy)
        return out

    for ext in extensions:
        if not ext:
            continue
        need(isinstance(ext, dict), "扩展注册表必须为 JSON 对象")
        if "hardware" in ext:
            merged["hardware"] = upsert(merged["hardware"], ext["hardware"], "key")
        if "policies" in ext:
            merged["policies"] = upsert(merged["policies"], ext["policies"], "id")
        if "optimizations" in ext:
            merged["optimizations"] = upsert(merged["optimizations"], ext["optimizations"], "id")
        if "dataOps" in ext:
            merged["dataOps"] = upsert(merged["dataOps"], ext["dataOps"], "id")
        if "references" in ext and isinstance(ext["references"], list):
            merged["references"] = merged["references"] + copy.deepcopy(ext["references"])
    return merged


def catalog_for(p=None, extra_registry=None):
    custom_cat = p.get("customCatalog") if isinstance(p, dict) else None
    if not custom_cat and not extra_registry:
        return CAT
    return merge_catalog(CAT, extra_registry, custom_cat)


def robots_map(cat):
    return {d["key"]: d for d in cat.get("hardware", [])}


def policies_map(cat):
    return {d["id"]: d for d in cat.get("policies", [])}


def opts_map(cat):
    return {d["id"]: d for d in cat.get("optimizations", [])}


# Backward-compatible module-level index references
ROBOTS = robots_map(CAT)
POLICIES = policies_map(CAT)
OPTIMIZATIONS = opts_map(CAT)


def as_text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def options(prefix, params, reserved=()):
    need(isinstance(params, dict), f"{prefix} 参数应为 JSON 对象")
    args = []
    for k, v in params.items():
        need(isinstance(k, str) and FIELD.fullmatch(k) and k.split(".")[0] not in reserved,
             f"不可覆盖受管参数或含非法键名 {prefix}.{k}")
        val = clean(as_text(v), k)
        args.append(f"--{prefix}.{k}={val}")
    return args


def _default_ubuntu(cat):
    defaults = (cat.get("ubuntuPresets") or {}).get("defaults") or {}
    return {
        "distro": defaults.get("distro", "22.04"),
        "lerobotSource": defaults.get("lerobotSource", "auto"),
        "canBitrate": defaults.get("canBitrate", 1000000),
        "canDbitrate": defaults.get("canDbitrate", 5000000),
        "canFd": defaults.get("canFd", True),
        "usbLowLatency": defaults.get("usbLowLatency", True),
        "videoBackend": defaults.get("videoBackend", "pyav"),
        "vcodec": defaults.get("vcodec", "libsvtav1"),
    }


def _detect_platform(raw):
    if raw.get("platform") in ("ubuntu", "windows"):
        return raw["platform"]
    ports = list(raw.get("ports") or []) + list(raw.get("leaders") or [])
    if any(isinstance(x, str) and (x.startswith("/dev/") or x.startswith("can")) for x in ports):
        return "ubuntu"
    if any(isinstance(x, str) and x.upper().startswith("COM") for x in ports):
        return "windows"
    return "ubuntu"


def migrate_plan(raw, cat=None):
    """Losslessly migrate a schema v1 plan to schema v2, or normalize a v2 plan without mutating input."""
    need(isinstance(raw, dict), "方案顶层必须为 JSON 对象")
    schema = raw.get("schema")
    need(schema in (1, 2), f"不支持的配置版本 schema={schema}，仅支持 v1 或 v2")
    c = catalog_for(raw, cat if cat and cat is not CAT else None) if cat is None else merge_catalog(cat, raw.get("customCatalog"))
    pols = policies_map(c)
    p = copy.deepcopy(raw)

    if schema == 1:
        p["schema"] = 2
        p["platform"] = _detect_platform(p)
        p["ubuntu"] = _default_ubuntu(c)
        p.setdefault("customCatalog", {"hardware": [], "policies": [], "optimizations": []})
        p.setdefault("collection", copy.deepcopy(DEFAULT_COLLECTION))
        p.setdefault("dataPipeline", {
            "renameMap": {},
            "editOps": {
                "modifyTasksText": "",
                "deleteEpisodes": "",
                "splitRatio": "0.9,0.1",
                "mergeRepoIds": [],
                "removeFeatures": [],
            },
        })
        p["training"] = {
            "steps": p.pop("steps", 20000),
            "saveFreq": 5000,
            "logFreq": 100,
            "evalFreq": 0,
            "seed": p.pop("seed", 42),
            "device": p.pop("device", "cuda"),
            "duration": p.pop("duration", 20),
            "resume": False,
        }
        old_policies = p.pop("policies", [])
        need(isinstance(old_policies, list), "旧版方案 policies 字段无效")
        variants = []
        for m in old_policies:
            need(isinstance(m, dict) and "id" in m, "旧版策略条目格式无效")
            pid = m["id"]
            spec = pols.get(pid) or {}
            params = copy.deepcopy(m.get("params") or {})
            need(isinstance(params, dict), "旧版 params 必须为键值对象")
            variants.append({
                "variantId": pid,
                "label": spec.get("title", pid),
                "policyId": pid,
                "base": m.get("base", spec.get("base", "")),
                "batch": m.get("batch", spec.get("defaultBatch", 4)),
                "steps": None,
                "saveFreq": None,
                "lr": spec.get("defaultLr"),
                "weightDecay": None,
                "gradClipNorm": None,
                "optimizerType": spec.get("defaultOptimizer", ""),
                "schedulerType": spec.get("defaultScheduler", ""),
                "chunkSize": params.pop(spec.get("chunkSizeKey") or "chunk_size", spec.get("defaultChunkSize")),
                "nActionSteps": params.pop(spec.get("actionStepsKey") or "n_action_steps", spec.get("defaultActionSteps")),
                "lossConfig": {},
                "renameMap": {},
                "optimizations": [],
                "params": params,
                "rolloutParams": {},
            })
        p["variants"] = variants
        p["training"].setdefault("evalSplit", 0.1)
        upgraded_cams = []
        for cam in p.get("cameras") or []:
            if isinstance(cam, dict):
                nc = copy.deepcopy(cam)
                nc.setdefault("type", "opencv")
                nc.setdefault("fps", None)
                nc.setdefault("useDepth", False)
                nc.setdefault("extraParams", {})
                upgraded_cams.append(nc)
        p["cameras"] = upgraded_cams
        if isinstance(p.get("results"), list):
            for r in p["results"]:
                if isinstance(r, dict):
                    r.setdefault("variantId", r.get("model", ""))
                    r.setdefault("variantLabel", r.get("model", ""))
                    r.setdefault("policyId", r.get("model", ""))
                    r.setdefault("optTags", [])
                    r.setdefault("checkpointStep", r.get("steps", "last"))
        p.setdefault("rollout", copy.deepcopy(DEFAULT_ROLLOUT))
        p.setdefault("hardwareSafety", copy.deepcopy(DEFAULT_HARDWARE_SAFETY))
        p.setdefault("runtime", copy.deepcopy(DEFAULT_RUNTIME))
        p.setdefault("trainingLogs", [])
        return p

    # Normalize optional sections on schema 2
    p.setdefault("platform", "ubuntu")
    ub = _default_ubuntu(c)
    if isinstance(p.get("ubuntu"), dict):
        ub.update(p["ubuntu"])
    p["ubuntu"] = ub
    p.setdefault("custom", {
        "robot": "", "teacher": "", "robotParams": {}, "teacherParams": {},
        "state": [], "action": [], "unit": "", "space": "", "tool": "",
    })
    cc = p.get("customCatalog")
    if not isinstance(cc, dict):
        p["customCatalog"] = {"hardware": [], "policies": [], "optimizations": []}
    else:
        cc.setdefault("hardware", [])
        cc.setdefault("policies", [])
        cc.setdefault("optimizations", [])
    col = copy.deepcopy(DEFAULT_COLLECTION)
    if isinstance(p.get("collection"), dict):
        col.update(p["collection"])
    p["collection"] = col
    dp = p.get("dataPipeline")
    if not isinstance(dp, dict):
        dp = {}
    dp.setdefault("renameMap", {})
    eops = {
        "modifyTasksText": "", "deleteEpisodes": "", "splitRatio": "0.9,0.1",
        "mergeRepoIds": [], "mergeRoots": [], "removeFeatures": [],
    }
    if isinstance(dp.get("editOps"), dict):
        eops.update(dp["editOps"])
    dp["editOps"] = eops
    p["dataPipeline"] = dp
    tr = {
        "steps": 20000, "saveFreq": 5000, "logFreq": 100, "evalFreq": 0, "evalSplit": 0.1,
        "seed": 42, "device": "cuda", "duration": 20, "resume": False,
    }
    if isinstance(p.get("training"), dict):
        tr.update(p["training"])
    p["training"] = tr
    ro = copy.deepcopy(DEFAULT_ROLLOUT)
    if isinstance(p.get("rollout"), dict):
        ro.update(p["rollout"])
    p["rollout"] = ro
    hs = copy.deepcopy(DEFAULT_HARDWARE_SAFETY)
    if isinstance(p.get("hardwareSafety"), dict):
        hs.update(p["hardwareSafety"])
    p["hardwareSafety"] = hs
    rt = copy.deepcopy(DEFAULT_RUNTIME)
    if isinstance(p.get("runtime"), dict):
        rt.update(p["runtime"])
    p["runtime"] = rt
    if isinstance(p.get("cameras"), list):
        for cam in p["cameras"]:
            if isinstance(cam, dict):
                cam.setdefault("type", "opencv")
                cam.setdefault("fps", None)
                cam.setdefault("useDepth", False)
                cam.setdefault("fourcc", "")
                cam.setdefault("extraParams", {})
    if isinstance(p.get("variants"), list):
        for v in p["variants"]:
            if isinstance(v, dict):
                v.setdefault("label", v.get("variantId", ""))
                v.setdefault("base", "")
                v.setdefault("steps", None)
                v.setdefault("saveFreq", None)
                v.setdefault("lr", None)
                v.setdefault("weightDecay", None)
                v.setdefault("gradClipNorm", None)
                v.setdefault("optimizerType", "")
                v.setdefault("schedulerType", "")
                v.setdefault("chunkSize", None)
                v.setdefault("nActionSteps", None)
                v.setdefault("lossConfig", {})
                v.setdefault("renameMap", {})
                v.setdefault("optimizations", [])
                v.setdefault("params", {})
                v.setdefault("rolloutParams", {})
                v.setdefault("runtime", {})
    p.setdefault("results", [])
    p.setdefault("trainingLogs", [])
    return p


def robot_for(p, cat=None):
    c = catalog_for(p, cat)
    rmap = robots_map(c)
    need(p.get("hardware") in rmap, f"设备模板 {p.get('hardware')} 不存在")
    r = copy.deepcopy(rmap[p["hardware"]])
    if p["hardware"] == "custom":
        custom = p.get("custom") or {}
        need(isinstance(custom, dict), "custom 设备定义无效")
        for k in ("robot", "teacher", "state", "action", "unit", "space", "tool"):
            need(k in custom, f"自定义设备缺少 {k}")
            r[k] = custom[k]
        identifier(r["robot"], "机器人插件名")
        if r["teacher"]:
            identifier(r["teacher"], "遥操作插件名")
        for k in ("unit", "space", "tool"):
            clean(r[k], k)
        for k in ("state", "action"):
            names = r[k]
            need(isinstance(names, list) and names and all(isinstance(x, str) and x.strip() for x in names)
                 and len(set(names)) == len(names), f"{k} 必须为有序、非空、无重复的字段列表")
        for k in ("robotParams", "teacherParams"):
            options("plugin", custom.get(k, {}), {"id", "type", "cameras", "calibration_dir", *RESERVED_SAFETY_KEYS})
    else:
        need(isinstance(r.get("state"), list) and r["state"], "硬件模板缺少 state 定义")
        need(isinstance(r.get("action"), list) and r["action"], "硬件模板缺少 action 定义")
        r.setdefault("portKeys", [])
    return r


def _validate_rename_map(rmap, label="renameMap"):
    need(isinstance(rmap, dict), f"{label} 必须为 JSON 对象")
    out = {}
    for k, v in rmap.items():
        ks = clean(k, f"{label} 源键")
        vs = clean(v, f"{label} 目标键")
        need(FIELD.fullmatch(ks) and FIELD.fullmatch(vs), f"{label} 键名格式无效: {ks} -> {vs}")
        out[ks] = vs
    return out


def _effective_rename_map(p, variant):
    merged = {}
    dp = (p.get("dataPipeline") or {}).get("renameMap") or {}
    if isinstance(dp, dict):
        merged.update(dp)
    vr = variant.get("renameMap") or {}
    if isinstance(vr, dict):
        merged.update(vr)
    mapping = _validate_rename_map(merged, "rename_map")
    if mapping:
        # Check all target names, including pass-through cameras, before a dict can drop a view.
        raw = set(visual_shapes(p))
        keys = raw | set(mapping)
        mapped = [mapping.get(k, k) for k in keys]
        need(len(set(mapped)) == len(mapped), "rename_map 多个来源映射到同一目标，会丢失一个视角")
    return mapping


def _parse_opt_param_value(spec, raw_val, opt_id):
    ptype = spec.get("type", "string")
    key = spec["key"]
    if spec.get("fixed"):
        if raw_val is not None and raw_val != spec.get("default"):
            raise ValueError(f"优化插件 {opt_id}.{key} 为固定值 {spec.get('default')}，不可修改")
        val = spec.get("default")
    else:
        val = spec.get("default") if raw_val is None else raw_val

    if ptype == "int":
        lo = spec.get("min") if spec.get("min") is not None else -10**9
        hi = spec.get("max") if spec.get("max") is not None else 10**9
        integer(val, int(lo), int(hi), f"{opt_id}.{key}")
    elif ptype == "float":
        lo = spec.get("min") if spec.get("min") is not None else -1e12
        hi = spec.get("max") if spec.get("max") is not None else 1e12
        number(val, float(lo), float(hi), f"{opt_id}.{key}")
    elif ptype == "bool":
        need(isinstance(val, bool), f"{opt_id}.{key} 需为布尔值")
    elif ptype == "select":
        opts = spec.get("options") or []
        need(val in opts, f"{opt_id}.{key} 需为 {opts} 之一")
    elif ptype == "json":
        if isinstance(val, str):
            try:
                val = json.loads(val)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{opt_id}.{key} JSON 语法无效: {exc}") from exc
        need(isinstance(val, (dict, list)), f"{opt_id}.{key} 需为 JSON 对象或数组")
        clean(as_text(val), f"{opt_id}.{key}")
    elif ptype == "list_str":
        if isinstance(val, str):
            raw_s = val.strip()
            if raw_s.startswith("["):
                try:
                    val = json.loads(raw_s)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{opt_id}.{key} 列表 JSON 语法无效: {exc}") from exc
            elif raw_s:
                val = [x.strip() for x in raw_s.split(",") if x.strip()]
            else:
                val = []
        need(isinstance(val, list) and all(isinstance(x, str) and x.strip() and all(ord(c) >= 32 for c in x) for x in val),
             f"{opt_id}.{key} 需为非空字符串数组")
    else:
        val = clean(str(val), f"{opt_id}.{key}")
        fmt = spec.get("format")
        if fmt == "identifier":
            identifier(val, f"{opt_id}.{key}")
        elif fmt == "endpoint":
            need(ENDPOINT_RE.fullmatch(val) and 1 <= int(val.rsplit(":", 1)[1]) <= 65535, f"{opt_id}.{key} 地址格式无效（应为 host:port 或 tcp://host:port）")
    return val


BUILTIN_POLICIES = frozenset(("act", "diffusion", "vqbet", "pi0", "pi05", "pi0_fast", "smolvla", "groot", "xvla"))


SCHEDULERS = {"constant_with_warmup", "cosine_annealing_with_warmup", "cosine_decay_with_warmup", "diffuser"}


def no_duplicate_flags(args):
    keys = [arg.partition("=")[0] for arg in args if arg.startswith("--")]
    need(len(set(keys)) == len(keys), "命令中存在重复参数，已停止导出：" + " ".join(sorted(k for k in set(keys) if keys.count(k)>1)))
    return args


def visual_shapes(p):
    shapes = {}
    for name, cam in cameras(p).items():
        streams = []
        if cam.get("use_rgb", True):
            streams.append((name, 3))
        if cam.get("use_depth"):
            streams.append((name + "_depth", 1))
        need(streams, f"{name} 没有可用的图像流")
        for key, channels in streams:
            full = "observation.images." + key
            need(full not in shapes, f"相机输出字段重名 {key}")
            shapes[full] = [cam["height"], cam["width"], channels]
    return shapes


def resolve_variant(p, variant, cat=None):
    """Validate and resolve a single variant's effective hyperparameters and optimization flags (pure, no mutation)."""
    c = catalog_for(p, cat)
    pols = policies_map(c)
    omap = opts_map(c)
    pid = identifier(variant.get("policyId"), "策略标识")
    vid = identifier(variant.get("variantId"), "变体标识")
    pspec = pols.get(pid)

    tr = p["training"]
    batch = integer(variant.get("batch"), 1, 65536, f"{vid}.batch")
    steps = tr["steps"] if variant.get("steps") is None else integer(variant["steps"], 1, 100000000, f"{vid}.steps")
    save_freq = tr["saveFreq"] if variant.get("saveFreq") is None else integer(variant["saveFreq"], 0, 100000000, f"{vid}.saveFreq")

    if pid == "groot":
        need("n1.5" not in str(variant.get("base", "")).lower(), "当前 LeRobot 仅支持 GR00T N1.7；N1.5 旧方案须单独迁移")
    if variant.get("base") or (pspec and pspec.get("base")):
        clean(variant.get("base"), f"{vid} 基础权重")

    lr = variant.get("lr")
    if lr is not None and lr != "":
        number(lr, 1e-9, 10.0, f"{vid}.lr")
    else:
        lr = None
    weight_decay = variant.get("weightDecay")
    if weight_decay is not None and weight_decay != "":
        number(weight_decay, 0.0, 10.0, f"{vid}.weightDecay")
    else:
        weight_decay = None
    grad_clip = variant.get("gradClipNorm")
    if grad_clip is not None and grad_clip != "":
        number(grad_clip, 0.0, 10000.0, f"{vid}.gradClipNorm")
    else:
        grad_clip = None

    opt_type = variant.get("optimizerType") or ""
    if opt_type:
        need(opt_type in ("adamw", "adam", "sgd", "xvla-adamw"), f"{vid}.optimizerType 需为已知优化器")
    sched_type = variant.get("schedulerType") or ""
    if sched_type:
        need(sched_type in SCHEDULERS, f"{vid}.schedulerType 需为已支持的调度器，或留空采用策略默认")

    chunk_size = variant.get("chunkSize")
    if chunk_size is not None:
        integer(chunk_size, 1, 4096, f"{vid}.chunkSize")
    action_steps = variant.get("nActionSteps")
    if action_steps is not None:
        integer(action_steps, 1, 4096, f"{vid}.nActionSteps")
    eff_chunk = chunk_size if chunk_size is not None else (pspec.get("defaultChunkSize") if pspec else None)
    eff_action = action_steps if action_steps is not None else (pspec.get("defaultActionSteps") if pspec else None)
    if pid == "vqbet":
        # LeRobot VQBeT has action_chunk_size and n_action_pred_token, no n_action_steps.
        need(action_steps in (None, eff_chunk), "VQBeT 无独立 n_action_steps，请用动作分块和 n_action_pred_token")
        action_steps = eff_action = None
    if pid == "diffusion" and eff_chunk is not None:
        down = (variant.get("params") or {}).get("down_dims", (512, 1024, 2048))
        need(isinstance(down, (list, tuple)) and 0 < len(down) <= 12, "Diffusion down_dims 需为非空数组")
        need(all(type(d) is int and d>0 for d in down), "Diffusion down_dims 需由正整数组成")
        obs = (variant.get("lossConfig") or {}).get("n_obs_steps", (variant.get("params") or {}).get("n_obs_steps",2))
        integer(obs,1,4096,"diffusion.n_obs_steps")
        need(eff_action is None or eff_action+obs-1<=eff_chunk, "Diffusion 执行步数加观察历史减一不能超过 horizon")
        factor = 2 ** len(down)
        need(eff_chunk % factor == 0, f"{vid} 的 horizon 需为 {factor} 的倍数")
    if eff_chunk is not None and eff_action is not None:
        need(eff_action <= eff_chunk, f"{vid} 的执行步数 nActionSteps ({eff_action}) 不能大于分块长度 chunkSize ({eff_chunk})")

    loss_cfg = variant.get("lossConfig") or {}
    need(isinstance(loss_cfg, dict), f"{vid}.lossConfig 必须为 JSON 对象")
    options("policy", loss_cfg, RESERVED_POLICY_KEYS)

    rmap = _effective_rename_map(p, variant)
    need(not rmap or bool(variant.get("base")) or tr.get("resume"),
         f"{vid} 从零训练时不接受 rename_map，请只给要加载预训练权重的变体设置映射")
    if pid == "groot" and str(variant.get("base","")).startswith("nvidia/GR00T-"):
        need(not rmap, "使用原始 GR00T 权重时请按本体适配数据，rename_map 需要已转换的 LeRobot 检查点")
    if pid == "xvla":
        need(not {"domain_id", "num_inference_steps"}.intersection(loss_cfg),
             "X-VLA 使用 num_denoising_steps 和 domain_feature_key，请更新旧字段")

    # Validate optimizations
    opt_entries = variant.get("optimizations") or []
    need(isinstance(opt_entries, list), f"{vid}.optimizations 必须为数组")
    seen_opts = set()
    active_specs = []
    for entry in opt_entries:
        need(isinstance(entry, dict) and "id" in entry, f"{vid} 优化插件条目格式无效")
        oid = identifier(entry["id"], f"{vid} 优化插件")
        need(oid not in seen_opts, f"{vid} 重复启用了优化插件 {oid}")
        need(oid in omap, f"优化插件 {oid} 未在注册表中定义")
        seen_opts.add(oid)
        ospec = omap[oid]
        applicable = ospec.get("applicablePolicies") or ["*"]
        need("*" in applicable or pid in applicable, f"优化插件 {oid} 不适用于策略 {pid}")
        if oid == "peft_lora":
            need(variant.get("base") and not (pid=="groot" and str(variant.get("base")).startswith("nvidia/GR00T-")),
                 "LoRA 需要已转换且兼容的 LeRobot 预训练检查点，请先更换权重或关闭 LoRA")
        active_specs.append((ospec, entry.get("params") or {}))

    # Bidirectional conflict check
    for ospec, _ in active_specs:
        for conflict in ospec.get("conflictsWith") or []:
            need(conflict not in seen_opts, f"变体 {vid} 的优化插件 {ospec['id']} 与 {conflict} 互斥，不可同时启用")

    train_opt_args = []
    rollout_opt_args = []
    resolved_opts = []
    strategy_override = None
    is_remote = False
    remote_cfg = None
    extra_deps = set()
    opt_train_policy_keys = set()
    force_action_one = False

    for ospec, raw_params in active_specs:
        need(isinstance(raw_params, dict), f"{vid}.{ospec['id']}.params 必须为 JSON 对象")
        oid = ospec["id"]
        extra_deps.update(ospec.get("extraDeps") or [])
        constraints = ospec.get("constraints") or {}
        if constraints.get("forceActionStepsOne"):
            force_action_one = True
            if variant.get("nActionSteps") is not None and variant["nActionSteps"] != 1:
                raise ValueError(f"{vid} 启用 {oid} 时，nActionSteps 必须为 1（当前为 {variant['nActionSteps']}）")
            eff_action = 1

        param_defs = ospec.get("params") or []
        known_keys = set()
        alias_to_key = {}
        for pdef in param_defs:
            known_keys.add(pdef["key"])
            for al in pdef.get("aliases") or []:
                alias_to_key[al] = pdef["key"]
        for k in raw_params:
            need(k in known_keys or k in alias_to_key, f"优化插件 {oid} 不支持参数 {k}")

        resolved_p = {}
        for pdef in param_defs:
            key = pdef["key"]
            raw_val = raw_params.get(key)
            if raw_val is None:
                for al in pdef.get("aliases") or []:
                    if al in raw_params:
                        raw_val = raw_params[al]
                        break
            val = _parse_opt_param_value(pdef, raw_val, oid)
            resolved_p[key] = val

            flag = pdef.get("cliFlag")
            target = pdef.get("cliTarget")
            if flag:
                need(flag.startswith("--") and FIELD.fullmatch(flag[2:]) and target in ("train", "rollout"), f"优化插件 {oid} 的 cliFlag 非法: {flag}")
                formatted = f"{flag}={as_text(val)}"
                if target == "train":
                    train_opt_args.append(formatted)
                    if flag.startswith("--policy."):
                        opt_train_policy_keys.add(flag.removeprefix("--policy."))
                elif target == "rollout":
                    if flag == "--strategy.type":
                        strategy_override = str(val)
                    else:
                        rollout_opt_args.append(formatted)

        # Apply chunk-size relational constraints
        if eff_chunk is not None:
            for k in constraints.get("lteChunkSize") or []:
                if k in resolved_p:
                    need(resolved_p[k] <= eff_chunk, f"{vid}.{oid}.{k} ({resolved_p[k]}) 不能大于分块长度 ({eff_chunk})")
            for k in constraints.get("ltChunkSize") or []:
                if k in resolved_p:
                    need(resolved_p[k] < eff_chunk, f"{vid}.{oid}.{k} ({resolved_p[k]}) 必须严格小于分块长度 ({eff_chunk})")

        if oid == "rtc_trained":
            delay = resolved_p["rtc_training_max_delay"]
            horizon = resolved_p["execution_horizon"]
            q_thr = resolved_p.get("queue_threshold", 25)
            need(eff_chunk and delay <= horizon <= eff_chunk - delay and delay <= q_thr,
                 f"{vid} T-RTC 要求最大延迟 ≤ 前缀容量 ≤ 动作块长度 − 最大延迟，且最大延迟不得超过队列阈值 ({q_thr})")
        if oid == "pi05_mem_memory":
            need(bool(resolved_p.get("use_visual_memory")) or bool(resolved_p.get("use_proprioceptive_memory")),
                 f"{vid} 启用 MEM 短时程记忆时，视觉记忆与本体状态记忆至少需开启一项")
        if oid == "remote_server":
            is_remote = True
            remote_cfg = {"endpoint": resolved_p.get("endpoint", "127.0.0.1:8080"),
                          "deployment": resolved_p.get("deployment", "robotflow")}
        resolved_opts.append({"id": oid, "params": resolved_p})

    # Managed params protection on user extra params
    reserved_pol = set(RESERVED_POLICY_KEYS) | opt_train_policy_keys
    if pspec:
        if chunk_size is not None and pspec.get("chunkSizeKey"):
            reserved_pol.add(pspec["chunkSizeKey"])
        if (action_steps is not None or force_action_one) and pspec.get("actionStepsKey"):
            reserved_pol.add(pspec["actionStepsKey"])
    reserved_pol.update({"chunk_size", "n_action_steps", "horizon", "action_chunk_size", "base_model_path"})
    options("policy", loss_cfg, reserved_pol)
    extra_train_args = options("policy", variant.get("params") or {}, reserved_pol | set(loss_cfg))
    if pspec:
        for item in pspec.get("paramsSchema", []):
            k = item["key"]
            if k in loss_cfg:
                _parse_opt_param_value(item, loss_cfg[k], vid)
    for opts in (train_opt_args, rollout_opt_args):
        no_duplicate_flags(opts)
    extra_rollout_args = []
    rparams = variant.get("rolloutParams") or {}
    need(isinstance(rparams, dict), f"{vid}.rolloutParams 必须为 JSON 对象")
    for k, v in rparams.items():
        need(isinstance(k, str) and FIELD.fullmatch(k) and k.split(".")[0] not in RESERVED_ROLLOUT_KEYS,
             f"不可覆盖受管推理参数 {k}")
        extra_rollout_args.append(f"--{k}={clean(as_text(v), k)}")

    vrt = variant.get("runtime") or {}
    need(isinstance(vrt, dict), f"{vid}.runtime 必须为 JSON 对象")
    _validate_runtime(vrt, f"{vid}.runtime")
    return {
        "variantId": vid,
        "policyId": pid,
        "spec": pspec,
        "batch": batch,
        "steps": steps,
        "saveFreq": save_freq,
        "lr": lr,
        "weightDecay": weight_decay,
        "gradClipNorm": grad_clip,
        "optimizerType": opt_type,
        "schedulerType": sched_type,
        "chunkSize": chunk_size,
        "effectiveChunkSize": eff_chunk,
        "nActionSteps": 1 if force_action_one else action_steps,
        "effectiveActionSteps": eff_action,
        "lossConfig": loss_cfg,
        "renameMap": rmap,
        "optimizations": resolved_opts,
        "trainOptArgs": train_opt_args,
        "rolloutOptArgs": rollout_opt_args,
        "extraTrainArgs": extra_train_args,
        "extraRolloutArgs": extra_rollout_args,
        "strategyType": strategy_override or "base",
        "isRemote": is_remote,
        "remoteConfig": remote_cfg,
        "extraDeps": sorted(extra_deps),
        "forceActionStepsOne": force_action_one,
        "runtime": _effective_runtime(p, variant),
    }


def _validate_runtime(rt, label="runtime"):
    need(isinstance(rt, dict), f"{label} 需为 JSON 对象")
    for k in ("pythonBin", "extraPath"):
        val = rt.get(k)
        if val not in (None, ""):
            need(isinstance(val, str) and val.strip() == val and all(ord(c) >= 32 for c in val), f"{label}.{k} 路径格式无效")
    if "offlineMode" in rt and rt["offlineMode"] is not None:
        need(isinstance(rt["offlineMode"], bool), f"{label}.offlineMode 需为布尔值")
    if rt.get("numWorkers") is not None:
        integer(rt["numWorkers"], 0, 64, f"{label}.numWorkers")


def _effective_runtime(p, variant=None):
    rt = copy.deepcopy(DEFAULT_RUNTIME)
    if isinstance(p.get("runtime"), dict):
        for k, v in p["runtime"].items():
            if k in rt and v is not None and v != "":
                rt[k] = v
            elif k == "offlineMode" and isinstance(v, bool):
                rt[k] = v
    if isinstance(variant, dict) and isinstance(variant.get("runtime"), dict):
        for k, v in variant["runtime"].items():
            if k in rt and v is not None and v != "":
                rt[k] = v
            elif k == "offlineMode" and isinstance(v, bool):
                rt[k] = v
    return rt


def _cli_prefix(rt, cli_name):
    py = (rt or {}).get("pythonBin") or ""
    if py and cli_name in CLI_MODULES:
        return [py, "-u", "-m", CLI_MODULES[cli_name]]
    return [cli_name]


def _subprocess_env(rt):
    if not rt:
        return None
    extra_path = rt.get("extraPath") or ""
    offline = bool(rt.get("offlineMode"))
    if not extra_path and not offline:
        return None
    env = os.environ.copy()
    if extra_path:
        env["PATH"] = f"{extra_path}{os.pathsep}{env.get('PATH', '')}"
    if offline:
        env["HF_HUB_OFFLINE"] = "1"
        env["TRANSFORMERS_OFFLINE"] = "1"
        env["TOKENIZERS_PARALLELISM"] = "false"
    return env


def validate(raw_plan, cat=None):
    """Validate (and migrate v1->v2 if needed) a RobotFlow plan, returning normalized v2 plan."""
    p = migrate_plan(raw_plan, cat)
    c = catalog_for(p, cat)
    need(p["schema"] == 2, "配置版本不匹配")
    need(p["platform"] in ("ubuntu", "windows"), "platform 仅支持 ubuntu 或 windows")

    ub = p["ubuntu"]
    need(ub.get("distro") in ("22.04", "24.04"), "Ubuntu 版本仅支持 22.04 或 24.04")
    need(ub.get("lerobotSource", "auto") in ("auto", "huggingface_main", "seeed_pinned"),
         "ubuntu.lerobotSource 仅支持 auto / huggingface_main / seeed_pinned")
    integer(ub.get("canBitrate"), 10000, 5000000, "ubuntu.canBitrate")
    integer(ub.get("canDbitrate"), 10000, 12000000, "ubuntu.canDbitrate")
    need(isinstance(ub.get("canFd"), bool), "ubuntu.canFd 需为布尔值")
    need(isinstance(ub.get("usbLowLatency"), bool), "ubuntu.usbLowLatency 需为布尔值")
    need(ub.get("videoBackend") in ("pyav", "torchcodec"), "ubuntu.videoBackend 仅支持 pyav 或 torchcodec")
    need(ub.get("vcodec") in ("libsvtav1", "h264", "hevc"), "ubuntu.vcodec 仅支持 libsvtav1 / h264 / hevc")

    r = robot_for(p, c)
    ids = p.get("physicalIds") or {}
    need(isinstance(ids, dict) and all(isinstance(k,str) and FIELD.fullmatch(k) and isinstance(v,str)
         and v.strip() and v.strip() == v and v.isprintable() for k,v in ids.items()),
         "设备物理标识必须是角色到序列号的键值表")
    need(len(set(ids.values())) == len(ids), "物理设备序列号不可重复")
    if p.get("calibrationDigest"):
        need(re.fullmatch("[0-9a-fA-F]{64}", p["calibrationDigest"]), "标定内容摘要需要 64 个十六进制字符")
    for k in ("run", "deviceId", "calibration"):
        identifier(p.get(k), k)
    integer(p.get("fps"), 1, 240, "fps")
    integer(p.get("episodes"), 1, 100000, "episodes")

    col = p["collection"]
    integer(col.get("episodeTimeS"), 1, 86400, "collection.episodeTimeS")
    integer(col.get("resetTimeS"), 0, 3600, "collection.resetTimeS")
    for bk in ("displayData", "displayCompressed", "playSounds", "resume", "videoEncoding", "streamingEncoding"):
        need(isinstance(col.get(bk), bool), f"collection.{bk} 需为布尔值")
    need(col.get("displayMode", "rerun") in ("rerun", "foxglove"), "collection.displayMode 仅支持 rerun 或 foxglove")
    if col.get("displayPort") is not None:
        integer(col["displayPort"], 1, 65535, "collection.displayPort")
    if col.get("displayFps") is not None:
        integer(col["displayFps"], 1, 240, "collection.displayFps")
    integer(col.get("videoEncodingBatchSize", 1), 1, 1000, "collection.videoEncodingBatchSize")
    if col.get("imageWriterThreads") is not None:
        integer(col["imageWriterThreads"], 1, 32, "collection.imageWriterThreads")
    if col.get("imageWriterProcesses") is not None:
        integer(col["imageWriterProcesses"], 0, 32, "collection.imageWriterProcesses")
    mtasks = col.get("multiTasks")
    need(isinstance(mtasks, list) and all(isinstance(t, str) and t.strip() for t in mtasks),
         "collection.multiTasks 需为非空字符串数组")
    extra_col = col.get("extraArgs")
    need(isinstance(extra_col, list) and all(isinstance(x, str) and EXTRA_ARG_RE.fullmatch(x.strip()) for x in extra_col),
         "collection.extraArgs 需为合法的 --key=value 参数数组")
    seen_extra = set()
    for raw_flag in extra_col:
        flag_key = raw_flag.strip().partition("=")[0]
        need(flag_key in ALLOWED_COLLECTION_EXTRA_KEYS, f"collection.extraArgs 仅允许安全调优白名单字段，拒绝 {flag_key}")
        need(flag_key not in seen_extra, f"collection.extraArgs 包含重复参数 {flag_key}")
        seen_extra.add(flag_key)

    tr = p["training"]
    integer(tr.get("steps"), 1, 100000000, "training.steps")
    integer(tr.get("saveFreq"), 0, 100000000, "training.saveFreq")
    integer(tr.get("logFreq"), 1, 1000000, "training.logFreq")
    integer(tr.get("evalFreq"), 0, 100000000, "training.evalFreq")
    if tr["evalFreq"]:
        number(tr.get("evalSplit", 0.1), 0.000001, 0.999999, "training.evalSplit")
    integer(tr.get("seed"), 0, 2147483647, "training.seed")
    integer(tr.get("duration"), 1, 3600, "training.duration")
    need(tr.get("device") in ("cuda", "cpu", "mps"), "未知计算设备")
    need(isinstance(tr.get("resume"), bool), "training.resume 需为布尔值")

    ro = p.get("rollout") or {}
    need(isinstance(ro, dict), "rollout 配置需为 JSON 对象")
    for bk in ("interactive", "returnToInitialPosition", "displayData"):
        need(isinstance(ro.get(bk, False), bool), f"rollout.{bk} 需为布尔值")
    need(ro.get("displayMode", "rerun") in ("rerun", "foxglove"), "rollout.displayMode 仅支持 rerun 或 foxglove")
    integer(ro.get("displayPort", 9877), 1, 65535, "rollout.displayPort")
    integer(ro.get("interpolationMultiplier", 1), 1, 8, "rollout.interpolationMultiplier")

    hs = p.get("hardwareSafety") or {}
    need(isinstance(hs, dict), "hardwareSafety 配置需为 JSON 对象")
    supported_safety = set(r.get("supportedSafetyFlags") or [])
    for ck in ("calibrationIdOverride", "leaderCalibrationIdOverride"):
        if hs.get(ck):
            identifier(hs[ck], f"hardwareSafety.{ck}")
    if hs.get("holdPositionOnConnect") is not None:
        need(isinstance(hs["holdPositionOnConnect"], bool), "hardwareSafety.holdPositionOnConnect 需为布尔值")
        need(r["key"] == "custom" or "hold_position_on_connect" in supported_safety,
             f"当前本体 {r['key']} 不支持 hold_position_on_connect 参数")
    if hs.get("disableTorqueOnDisconnect") is not None:
        need(isinstance(hs["disableTorqueOnDisconnect"], bool), "hardwareSafety.disableTorqueOnDisconnect 需为布尔值")
        need(r["key"] == "custom" or "disable_torque_on_disconnect" in supported_safety,
             f"当前本体 {r['key']} 不支持 disable_torque_on_disconnect 参数")
    if hs.get("maxRelativeTarget") is not None:
        number(hs["maxRelativeTarget"], 0.1, 360.0, "hardwareSafety.maxRelativeTarget")
        need(r["key"] == "custom" or "max_relative_target" in supported_safety,
             f"当前本体 {r['key']} 不支持 max_relative_target 参数")

    _validate_runtime(p.get("runtime") or {}, "runtime")

    for k in ("task", "root", "dataset"):
        clean(p.get(k), k)
    need(REPO_ID_RE.fullmatch(p["dataset"]) and not p["dataset"].split("/")[1].startswith((".", "eval_")),
         "数据 ID 请使用 owner/name，采集库不使用 eval_ 前缀")

    _validate_rename_map(p["dataPipeline"].get("renameMap") or {}, "dataPipeline.renameMap")

    ports = []
    for group in ("ports", "leaders"):
        need(isinstance(p.get(group), list) and len(p[group]) == len(r["portKeys"]), "端口个数和设备不匹配")
        need(all(clean(val,"端口")==val for val in p[group]), "端口不可带首尾空格")
        ports.extend(port.casefold() for port in p[group])
    need(len(set(ports)) == len(ports), "主从臂端口重复")
    if r.get("bus") == "serial":
        if p["platform"] == "windows":
            need(all(not x.startswith("/dev/") for x in ports), "Windows 不能用 Linux 串口路径，请重新选择端口")
        else:
            need(all(not re.fullmatch(r"com[0-9]+", x) for x in ports), "Ubuntu 不能用 COM 串口，请重新选择设备")
    if r.get("bus") == "can":
        need(all(CAN_IFACE_RE.fullmatch(x) and x[0].isalnum() for x in ports), "CAN 接口名非法")
    for k in ("state","action"):
        cols = r.get(k)
        need(isinstance(cols, list) and cols and all(isinstance(x, str) and x.strip() for x in cols)
             and len(set(cols)) == len(cols), "硬件字段必须有序且不能重复或为空")
    if r.get("units"):
        need(set(r["units"]) == set(r["action"]) and all(isinstance(x,str) and x.strip() for x in r["units"].values()),
             "逐轴单位必须完整覆盖动作字段")

    roles, devices = set(), set()
    need(isinstance(p.get("cameras"), list) and p["cameras"], "视觉工作流至少需要一台相机")
    for cam in p["cameras"]:
        need(isinstance(cam, dict), "相机配置需为对象")
        key = identifier(cam.get("key"), "相机角色")
        ctype = cam.get("type", "opencv")
        need(ctype in ("opencv", "intelrealsense", "custom"), f"不支持的相机类型 {ctype}")
        need(type(cam.get("index")) in (str,int),"相机地址类型无效")
        index = clean(str(cam.get("index", "")), "相机地址")
        need(index == str(cam["index"]) and not re.fullmatch(r"-[0-9]+",index), "相机地址含首尾空格或为负数")
        if ctype=="opencv" and p["platform"]=="windows":
            need(not index.startswith("/dev/"), "Windows 不能使用 Linux 相机路径")
        normalized = str(int(index)) if ctype != "intelrealsense" and index.isdecimal() else index
        dev_sig = f"{ctype}:{normalized}"
        need(key not in roles and dev_sig not in devices, "相机角色或地址重复")
        roles.add(key)
        devices.add(dev_sig)
        for f in ("width", "height"):
            integer(cam.get(f), 1, 16384, f"cameras.{key}.{f}")
        if cam.get("fps") is not None:
            integer(cam["fps"], 1, 240, f"cameras.{key}.fps")
        need(isinstance(cam.get("useDepth", False), bool), f"cameras.{key}.useDepth 需为布尔值")
        if cam.get("fourcc"):
            need(ctype == "opencv" and isinstance(cam["fourcc"], str) and re.fullmatch(r"[A-Za-z0-9]{4}", cam["fourcc"]),
                 f"cameras.{key}.fourcc 仅 OpenCV 相机支持，且需为 4 位编码（如 MJPG）")
        if cam.get("useDepth"):
            need(ctype == "intelrealsense" and r.get("key") != "lekiwi", f"{key} 该模板或驱动不支持此深度流")
        ep = cam.get("extraParams") or {}
        need(isinstance(ep, dict), f"cameras.{key}.extraParams 需为 JSON 对象")
        for ek, ev in ep.items():
            need(isinstance(ek, str) and FIELD.fullmatch(ek) and ek not in RESERVED_CAMERA_KEYS,
                 f"相机扩展参数键名非法或覆盖受管字段: {ek}")
            clean(as_text(ev), f"cameras.{key}.extraParams.{ek}")

    visual_shapes(p)
    variants = p.get("variants")
    need(isinstance(variants, list) and variants, "至少配置一个模型变体")
    seen_vids = set()
    for variant in variants:
        need(isinstance(variant, dict), "变体配置必须为 JSON 对象")
        vid = identifier(variant.get("variantId"), "变体标识")
        need(vid not in seen_vids, f"变体标识重复: {vid}")
        seen_vids.add(vid)
        resolve_variant(p, variant, c)

    return p


def cameras(p):
    out = {}
    for c in p["cameras"]:
        ctype = c.get("type", "opencv")
        source = str(c["index"]).strip()
        cam_fps = c["fps"] if c.get("fps") is not None else p["fps"]
        if ctype == "intelrealsense":
            entry = {
                "type": "intelrealsense",
                "serial_number_or_name": source,
                "width": c["width"],
                "height": c["height"],
                "fps": cam_fps,
                "use_depth": bool(c.get("useDepth", False)),
            }
        elif ctype == "custom":
            entry = {
                "type": str((c.get("extraParams") or {}).get("driver_type", "custom")),
                "index_or_path": int(source) if source.isdecimal() else source,
                "width": c["width"],
                "height": c["height"],
                "fps": cam_fps,
            }
        else:
            entry = {
                "type": "opencv",
                "index_or_path": int(source) if source.isdecimal() else source,
                "width": c["width"],
                "height": c["height"],
                "fps": cam_fps,
            }
            if c.get("fourcc"):
                entry["fourcc"] = c["fourcc"]
        for ek, ev in (c.get("extraParams") or {}).items():
            if ctype == "custom" and ek == "driver_type":
                continue
            entry[ek] = ev
        out[c["key"]] = entry
    return out


def digest_json(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf8")).hexdigest()


def device_identity(p, leader=False):
    hs = p.get("hardwareSafety") or {}
    override = hs.get("leaderCalibrationIdOverride" if leader else "calibrationIdOverride") or ""
    if override:
        return override
    # User IDs can contain delimiters. The digest disambiguates (left_aux,v2) from (left,aux_v2).
    prefix = "teleop" if leader else "robot"
    ids = {k:v for k,v in (p.get("physicalIds") or {}).items() if k==prefix or k.startswith(prefix+".")}
    key = [p["hardware"], p["deviceId"], p["calibration"], prefix, ids or p["leaders" if leader else "ports"]]
    return "rf_" + "_".join(k[:12] for k in key[:3]) + "_" + digest_json(key)[:16] + ("_leader" if leader else "")


def hardware_args(p, leader=False, vision=False, cat=None):
    r = robot_for(p, cat)
    prefix, driver, ports = ("teleop", r["teacher"], p["leaders"]) if leader else ("robot", r["robot"], p["ports"])
    if not driver:
        return []
    identity = device_identity(p, leader)
    fields = {"type": driver, "id": identity, **dict(zip(r["portKeys"], ports))}
    if r["key"] == "openarm":
        ub = p["ubuntu"]
        fields.update(use_can_fd=ub["canFd"], can_bitrate=ub["canBitrate"], can_data_bitrate=ub["canDbitrate"])
    if not leader:
        hs = p.get("hardwareSafety") or {}
        supported = set(r.get("supportedSafetyFlags") or [])
        arm_prefixes = r.get("safetyArmPrefixes") or [""]
        for plan_key, flag_key in SAFETY_FIELD_MAP:
            val = hs.get(plan_key)
            if val is not None and (r["key"] == "custom" or flag_key in supported):
                for ap in arm_prefixes:
                    fields[f"{ap}.{flag_key}" if ap else flag_key] = val
    if r["key"] != "custom":
        extra = r.get("teacherParams" if leader else "robotParams", {})
        options("hardware", extra, set(fields) | {"type", "id", "cameras", "calibration_dir"})
        fields.update(extra)
    if r["key"] == "custom":
        extra_custom = p["custom"].get("teacherParams" if leader else "robotParams", {})
        options("plugin", extra_custom, {"type", "id", "cameras", "calibration_dir", *RESERVED_SAFETY_KEYS})
        fields.update(extra_custom)
    if vision and not leader:
        fields["cameras"] = cameras(p)
    return options(prefix, fields)


def contract(p, cat=None):
    r = robot_for(p, cat)
    return {
        "schema": p["schema"],
        "hardware": r["key"],
        "robot": r["robot"],
        "device": p["deviceId"],
        "driverId": device_identity(p),
        "rolePorts": dict(zip(r["portKeys"], p["ports"])),
        "platform": p["platform"],
        "channelUnits": r.get("units", {}),
        "can": {"fd": bool(p["ubuntu"]["canFd"]) and r.get("canPreset") != "classic",
                "bitrate": p["ubuntu"]["canBitrate"], "dataBitrate": p["ubuntu"]["canDbitrate"]}
               if r.get("bus") == "can" else None,
        "physicalIds": p.get("physicalIds") or {},
        "calibrationDigest": p.get("calibrationDigest") or "",
        "calibration": p["calibration"],
        "space": r["space"],
        "unit": r["unit"],
        "tool": r["tool"],
        "state": r["state"],
        "action": r["action"],
        "cameras": cameras(p),
        "fps": p["fps"],
        "hardware_options": p["custom"].get("robotParams", {}) if r["key"] == "custom" else r.get("robotParams", {}),
    }


def output(p, variant):
    vid = variant["variantId"] if isinstance(variant, dict) else str(variant)
    return Path("runs") / p["run"] / p["hardware"] / p["deviceId"] / vid


def normalize_checkpoint_name(checkpoint, total_steps=0):
    if checkpoint is None or str(checkpoint).strip() == "" or str(checkpoint).strip() == "last":
        return "last"
    text = str(checkpoint).strip()
    need(re.fullmatch(r"\d{1,12}", text), "checkpoint 仅支持 'last' 或非负整数步数（如 5000 或 005000）")
    step_num = int(text)
    need(step_num >= 1, "checkpoint 步数必须大于 0")
    return str(step_num).zfill(max(6, len(str(total_steps))))


def checkpoint_dir(p, variant, checkpoint="last"):
    total = (variant.get("steps") if isinstance(variant, dict) else None) or p["training"]["steps"]
    ckpt = normalize_checkpoint_name(checkpoint, total)
    root = output(p, variant) / "checkpoints"
    if root.is_dir():
        candidates = [d for d in root.iterdir() if d.name.isdecimal() and d.is_dir() and not d.is_symlink()]
        if ckpt == "last" and candidates:
            ckpt = max(candidates, key=lambda d: int(d.name)).name
        elif ckpt != "last" and not (root / ckpt).is_dir():
            found = [d for d in candidates if int(d.name) == int(ckpt)]
            need(len(found) <= 1, "步数对应多个检查点，需整理目录")
            if found:
                ckpt = found[0].name
    return root / ckpt / "pretrained_model"


def _parse_indices(value):
    if isinstance(value, list):
        items = value
    elif isinstance(value, str):
        parts = [x.strip() for x in value.replace("，", ",").split(",") if x.strip()]
        need(parts, "deleteEpisodes 不能为空，请填写非负整数编号")
        items = []
        for x in parts:
            need(re.fullmatch(r"\d+", x), f"无效的回合编号: {x}")
            items.append(int(x))
    else:
        raise ValueError("deleteEpisodes 格式无效")
    need(items and all(type(i) is int and i >= 0 for i in items), "回合编号必须为非负整数列表")
    return sorted(set(items))


def _parse_split_ratios(value):
    if isinstance(value, str):
        parts = [x.strip() for x in value.replace("，", ",").split(",") if x.strip()]
        need(len(parts) in (2, 3), "splitRatio 需为 2 个或 3 个正数比例，如 0.9,0.1 或 0.8,0.1,0.1")
        vals = [float(x) for x in parts]
    elif isinstance(value, list):
        need(len(value) in (2, 3), "splitRatio 需为 2 个或 3 个正数比例")
        vals = [float(x) for x in value]
    else:
        raise ValueError("splitRatio 格式无效")
    need(all(math.isfinite(x) and x > 0 for x in vals), "splitRatio 每项必须为正数")
    need(abs(sum(vals) - 1.0) <= 1e-4, f"splitRatio 之和必须等于 1.0（当前为 {sum(vals):.4f}）")
    names = ("train", "val") if len(vals) == 2 else ("train", "val", "test")
    return dict(zip(names, vals))


def edit_target_info(p, op):
    need(op in EDIT_OPS, f"不支持的数据编辑操作 {op}，可选: {sorted(EDIT_OPS)}")
    root = Path(p["root"]).expanduser().resolve()
    suffix_map = {
        "recompute_stats": "_stats",
        "modify_tasks": "_tasks",
        "delete_episodes": "_cleaned",
        "split": "_split",
        "merge": "_merged",
        "remove_features": "_pruned",
        "convert_video": "_video",
    }
    suffix = suffix_map[op]
    target_root = root.with_name(root.name + suffix)
    target_repo = p["dataset"] + suffix
    return root, target_root, target_repo


def _merge_root_args(settings, repos):
    roots = settings.get("mergeRoots") or []
    need(isinstance(roots, list) and (not roots or len(roots) == len(repos)), "本地合并路径与数据 ID 数量须相同")
    if not roots:
        return []
    resolved = [str(Path(clean(x, "合并来源")).expanduser().resolve()) for x in roots]
    need(len(set(resolved)) == len(resolved), "合并路径不能重复")
    return ["--operation.roots=" + as_text(resolved)]


def _edit_data_argv(p, op):
    src_root, target_root, target_repo = edit_target_info(p, op)
    eops = (p.get("dataPipeline") or {}).get("editOps") or {}
    edit_bin = _cli_prefix(_effective_runtime(p), "lerobot-edit-dataset")

    if op == "recompute_stats":
        return [
            *edit_bin,
            f"--repo_id={p['dataset']}",
            f"--root={src_root}",
            f"--new_repo_id={target_repo}",
            f"--new_root={target_root}",
            "--operation.type=recompute_stats",
            "--operation.overwrite=false",
            "--push_to_hub=false",
        ]

    if op == "modify_tasks":
        # LeRobot's modify_tasks mutates --root in place; always target an isolated copy created before execution.
        text = str(eops.get("modifyTasksText") or "").strip()
        need(text, "请在 dataPipeline.editOps.modifyTasksText 中填写新指令文本或分回合 JSON 映射")
        cmd = [
            *edit_bin,
            f"--repo_id={target_repo}",
            f"--root={target_root}",
            "--operation.type=modify_tasks",
            "--push_to_hub=false",
        ]
        if text.startswith("{"):
            mapping = json.loads(text)
            need(isinstance(mapping, dict) and mapping, "分回合指令映射需为非空 JSON 对象")
            cleaned = {}
            for k, v in mapping.items():
                need(re.fullmatch(r"\d+", str(k)), f"分回合键必须为非负整数回合号: {k}")
                cleaned[str(k)] = clean(str(v), f"episode[{k}] 指令")
            cmd.append(f"--operation.episode_tasks={as_text(cleaned)}")
        else:
            cmd.append(f"--operation.new_task={clean(text, 'modifyTasksText')}")
        return cmd

    if op == "delete_episodes":
        indices = _parse_indices(eops.get("deleteEpisodes"))
        return [
            *edit_bin,
            f"--repo_id={p['dataset']}",
            f"--root={src_root}",
            f"--new_repo_id={target_repo}",
            f"--new_root={target_root}",
            "--operation.type=delete_episodes",
            f"--operation.episode_indices={as_text(indices)}",
            "--push_to_hub=false",
        ]

    if op == "split":
        splits = _parse_split_ratios(eops.get("splitRatio", "0.9,0.1"))
        return [
            *edit_bin,
            f"--repo_id={p['dataset']}",
            f"--root={src_root}",
            f"--new_repo_id={target_repo}",
            f"--new_root={target_root}",
            "--operation.type=split",
            f"--operation.splits={as_text(splits)}",
            "--push_to_hub=false",
        ]

    if op == "merge":
        repos = eops.get("mergeRepoIds") or []
        need(isinstance(repos, list) and len(repos) >= 2, "mergeRepoIds 至少需要 2 个来源数据集 ID")
        cleaned_repos = []
        for r in repos:
            rs = clean(str(r), "mergeRepoIds")
            need(REPO_ID_RE.fullmatch(rs), f"来源数据集 ID 格式无效: {rs}")
            cleaned_repos.append(rs)
        need(len(set(cleaned_repos)) == len(cleaned_repos), "mergeRepoIds 存在重复的来源数据集 ID")
        return [
            *edit_bin,
            f"--new_repo_id={target_repo}",
            f"--new_root={target_root}",
            "--operation.type=merge",
            *_merge_root_args(eops, cleaned_repos),
            f"--operation.repo_ids={as_text(cleaned_repos)}",
            "--push_to_hub=false",
        ]

    if op == "remove_features":
        feats = eops.get("removeFeatures") or []
        need(isinstance(feats, list) and feats, "removeFeatures 需为非空特征名数组")
        cleaned = [clean(str(x), "removeFeatures") for x in feats]
        need(all(FIELD.fullmatch(x) for x in cleaned), "removeFeatures 中存在非法特征名")
        need(not (set(cleaned) & {"action", "observation.state"}), "不可移除核心字段 action 或 observation.state")
        return [
            *edit_bin,
            f"--repo_id={p['dataset']}",
            f"--root={src_root}",
            f"--new_repo_id={target_repo}",
            f"--new_root={target_root}",
            "--operation.type=remove_feature",
            f"--operation.feature_names={as_text(cleaned)}",
            "--push_to_hub=false",
        ]

    # convert_video
    return [
        *edit_bin,
        f"--repo_id={p['dataset']}",
        f"--root={src_root}",
        f"--new_repo_id={target_repo}",
        f"--new_root={target_root}",
        "--operation.type=convert_image_to_video",
        f"--operation.rgb_encoder.vcodec={p['ubuntu']['vcodec']}",
        "--push_to_hub=false",
    ]


def remote_semantics(p, variant, checkpoint, cat=None):
    rv = resolve_variant(p, variant, cat)
    # Tie the negotiated action convention to the selected checkpoint as well as its physical axes.
    step = checkpoint_dir(p, variant, checkpoint).parent.name
    return "rf_" + digest_json([contract(p, cat), p["run"], p["dataset"], rv["policyId"],
                                rv["variantId"], step, rv["renameMap"]])[:32]


def zenoh_endpoint(endpoint):
    address = re.sub(r"^tcp(?:://|/)", "", endpoint)
    return "tcp/" + address


def policy_server_config(raw_plan, variant, checkpoint="last", cat=None):
    p = validate(raw_plan, cat)
    c = catalog_for(p, cat)
    rv = resolve_variant(p, variant, c)
    need(rv["isRemote"], f"变体 {rv['variantId']} 未启用 remote_server 优化插件")
    rcfg = rv["remoteConfig"]
    r = robot_for(p, c)
    semantics = remote_semantics(p, variant, checkpoint, c)
    def vector(name, cols):
        return {"name": name, "shape": [len(cols)], "dtype": "float32", "kind": "tensor",
                "names": cols, "semantics": semantics}
    features = [vector("observation.state", r["state"])]
    for k, shape in visual_shapes(p).items():
        need(shape[2] == 3, "上游远程 RGB 协议不支持深度流，请使用本地策略或适配器")
        features.append({"name": rv["renameMap"].get(k, k), "shape": shape, "kind": "rgb",
                         "dtype": "uint8", "semantics": semantics})
    return {"deployment": rcfg["deployment"], "semantics": semantics,
            "robot_type": "so_follower" if r["key"] in ("so100","so101") else r["robot"],
            "model": {"repo_or_path": str(checkpoint_dir(p, variant, checkpoint)), "device": p["training"]["device"]},
            "execution": {"action_fps": float(p["fps"]), "supported_modes": ["chunk"]},
            "zenoh": {"listen_endpoints": [zenoh_endpoint(rcfg["endpoint"])]},
            "features": features, "action_feature": vector("action", r["action"])}


def optimizer_args(rv):
    spec = rv["spec"] or {}
    typ = rv["optimizerType"] or spec.get("defaultOptimizer")
    sched = rv["schedulerType"]
    clip = rv["gradClipNorm"]
    preset = spec.get("defaultOptimizer")
    # A custom optimizer is meaningful only together with a concrete scheduler in LeRobot.
    manual = bool(sched or (typ and typ != preset) or
                  (not spec.get("policyClip") and clip is not None and clip != spec.get("defaultClip", 10)))
    params = {"lr":rv["lr"],"weight_decay":rv["weightDecay"],"grad_clip_norm":clip}
    if not manual and spec.get("id") in BUILTIN_POLICIES:
        return [f"--policy.optimizer_{k}={v}" for k,v in params.items()
                if v is not None and (k != "grad_clip_norm" or spec.get("policyClip"))]
    if not manual and not typ and not any(x is not None for x in params.values()):
        return []
    if not sched:
        sched = "diffuser" if rv["policyId"] in ("diffusion", "groot") else "constant_with_warmup"
    args = ["--use_policy_training_preset=false", "--optimizer.type=" + (typ or "adamw")]
    args.extend(f"--optimizer.{k}={v}" for k,v in params.items() if v is not None)
    args += ["--scheduler.type=" + sched]
    warmup = 0 if sched == "constant_with_warmup" else min(500, rv["steps"] // 10)
    args.append(f"--scheduler.num_warmup_steps={warmup}")
    if sched == "cosine_decay_with_warmup":
        lr = rv["lr"] or spec.get("defaultLr") or 1e-4
        args += [f"--scheduler.peak_lr={lr}", f"--scheduler.decay_lr={lr / 10}",
                 f"--scheduler.num_decay_steps={rv['steps']}"]
    return args


def resolved_task(p, index=None):
    if index is None:
        return p["task"]
    pool = p["collection"].get("multiTasks") or []
    return pool[integer(index, 0, len(pool)-1, "任务池序号")]


def argv_for(raw_plan, stage, variant=None, episode=0, checkpoint="last", op=None, cat=None):
    p = validate(raw_plan, cat)
    c = catalog_for(p, cat)
    root = str(Path(p["root"]).expanduser().resolve())
    data = [f"--dataset.repo_id={p['dataset']}", f"--dataset.root={root}"]
    robot = hardware_args(p, cat=c)
    teacher = hardware_args(p, leader=True, cat=c)
    sensor_robot = hardware_args(p, vision=True, cat=c)
    base_rt = _effective_runtime(p)

    if stage == "find-port":
        return _cli_prefix(base_rt, "lerobot-find-port")
    if stage == "find-cameras":
        cam_types = {cam.get("type", "opencv") for cam in p["cameras"]}
        if len(cam_types) > 1 or "custom" in cam_types:
            return _cli_prefix(base_rt, "lerobot-find-cameras")
        return [*_cli_prefix(base_rt, "lerobot-find-cameras"), "realsense" if cam_types == {"intelrealsense"} else "opencv"]
    if stage in ("calibrate-teacher", "record", "teleop"):
        need(teacher, "没有遥操插件。可使用外部示教数据，或先配置 teleoperator")
    if stage in ("calibrate-robot", "calibrate-teacher"):
        return _cli_prefix(base_rt, "lerobot-calibrate") + (robot if stage == "calibrate-robot" else teacher)
    if stage == "teleop":
        col = p["collection"]
        t_args = [*_cli_prefix(base_rt, "lerobot-teleoperate"), *sensor_robot, *teacher, f"--fps={p['fps']}", f"--display_data={as_text(col['displayData'])}"]
        if col["displayData"]:
            mode = col.get("displayMode", "rerun")
            if mode != "rerun":
                t_args.append(f"--display_mode={mode}")
            eff_port = col.get("displayPort") if col.get("displayPort") is not None else (8766 if mode == "foxglove" else None)
            if eff_port is not None:
                t_args.append(f"--display_port={eff_port}")
            if col.get("displayCompressed"):
                t_args.append("--display_compressed_images=true")
        return t_args
    if stage == "record":
        col = p["collection"]
        mode = col.get("displayMode", "rerun")
        eff_port = col.get("displayPort") if col.get("displayPort") is not None else (8766 if mode == "foxglove" else None)
        rec_args = [
            *_cli_prefix(base_rt, "lerobot-record"),
            *sensor_robot,
            *teacher,
            *data,
            f"--dataset.fps={p['fps']}",
            f"--dataset.num_episodes={p['episodes']}",
            f"--dataset.episode_time_s={col['episodeTimeS']}",
            f"--dataset.reset_time_s={col['resetTimeS']}",
            f"--dataset.single_task={p['task']}",
            f"--dataset.video={as_text(col['videoEncoding'])}",
            *([f"--dataset.rgb_encoder.vcodec={p['ubuntu']['vcodec']}"] if col["videoEncoding"] else []),
            *(["--dataset.streaming_encoding=true"] if col["videoEncoding"] and col.get("streamingEncoding") else []),
            *([f"--dataset.video_encoding_batch_size={col['videoEncodingBatchSize']}"] if col["videoEncoding"] and col.get("videoEncodingBatchSize", 1) > 1 else []),
            *([f"--dataset.num_image_writer_threads_per_camera={col['imageWriterThreads']}"] if col.get("imageWriterThreads") is not None else []),
            *([f"--dataset.num_image_writer_processes={col['imageWriterProcesses']}"] if col.get("imageWriterProcesses") is not None else []),
            f"--display_data={as_text(col['displayData'])}",
            *([f"--display_mode={mode}"] if col["displayData"] and mode != "rerun" else []),
            *([f"--display_port={eff_port}"] if col["displayData"] and eff_port is not None else []),
            *([f"--display_fps={col['displayFps']}"] if col["displayData"] and col.get("displayFps") is not None else []),
            *(["--display_compressed_images=true"] if col["displayData"] and col.get("displayCompressed") else []),
            "--dataset.push_to_hub=false",
            f"--play_sounds={as_text(col.get('playSounds', False))}",
            *(["--resume=true"] if col.get("resume") else []),
        ]
        if col.get("extraArgs"):
            rec_args.extend(x.strip() for x in col["extraArgs"] if x.strip())
            return no_duplicate_flags(rec_args)
        return rec_args
    if stage == "viz":
        integer(episode, 0, 999999999, "episode")
        return [
            *_cli_prefix(base_rt, "lerobot-dataset-viz"),
            f"--repo-id={p['dataset']}",
            f"--root={root}",
            "--mode=local",
            f"--episode-index={episode}",
        ]
    if stage == "stats":
        return _edit_data_argv(p, "recompute_stats")
    if stage == "edit-data":
        need(op, "edit-data 需要指定 --op")
        return _edit_data_argv(p, op)
    if stage == "replay":
        integer(episode, 0, 999999999, "episode")
        return [*_cli_prefix(base_rt, "lerobot-replay"), *robot, *data, f"--dataset.episode={episode}", "--play_sounds=false"]

    # Variant-scoped stages
    need(variant is not None and any(v["variantId"] == variant.get("variantId") for v in p["variants"]),
         "请指定方案中已配置的模型变体")
    rv = resolve_variant(p, variant, c)
    vrt = rv["runtime"]
    tr = p["training"]
    out_dir = output(p, variant)

    if stage == "train":
        args = [
            *_cli_prefix(vrt, "lerobot-train"),
            *data,
            f"--policy.type={rv['policyId']}",
            f"--policy.device={tr['device']}",
            "--policy.push_to_hub=false",
            "--trackio.enable=false",
            f"--dataset.video_backend={p['ubuntu']['videoBackend']}",
            f"--steps={rv['steps']}",
            f"--save_freq={rv['saveFreq']}",
            f"--log_freq={tr['logFreq']}",
            f"--seed={tr['seed']}",
            f"--batch_size={rv['batch']}",
            *([f"--num_workers={vrt['numWorkers']}"] if vrt.get("numWorkers") is not None else []),
            f"--output_dir={out_dir}",
        ]
        if tr["evalFreq"] > 0:
            args.extend([f"--eval_steps={tr['evalFreq']}", f"--dataset.eval_split={tr.get('evalSplit', 0.1)}"])
        if tr["resume"]:
            cfg = checkpoint_dir(p, variant, "last") / "train_config.json"
            # Do not re-apply the current policy preset over the optimizer state of a checkpoint.
            return [*_cli_prefix(vrt, "lerobot-train"), "--resume=true", f"--config_path={cfg}",
                    f"--steps={rv['steps']}", f"--save_freq={rv['saveFreq']}", f"--log_freq={tr['logFreq']}",
                    *([f"--num_workers={vrt['numWorkers']}"] if vrt.get("numWorkers") is not None else []),
                    f"--output_dir={out_dir}", *data, "--trackio.enable=false", "--policy.push_to_hub=false"]
        if variant.get("base"):
            key = "base_model_path" if rv["policyId"] == "groot" and variant["base"].startswith("nvidia/GR00T-") else "pretrained_path"
            args.append(f"--policy.{key}=" + variant["base"])
        args.extend(optimizer_args(rv))
        pspec = rv["spec"]
        chunk_key = (pspec or {}).get("chunkSizeKey") or "chunk_size"
        action_key = (pspec or {}).get("actionStepsKey") or "n_action_steps"
        if rv["chunkSize"] is not None:
            args.append(f"--policy.{chunk_key}={rv['chunkSize']}")
        if rv["nActionSteps"] is not None:
            args.append(f"--policy.{action_key}={rv['nActionSteps']}")
        if rv["lossConfig"]:
            args.extend(options("policy", rv["lossConfig"], RESERVED_POLICY_KEYS))
        if rv["renameMap"]:
            args.append(f"--rename_map={as_text(rv['renameMap'])}")
        args.extend(rv["trainOptArgs"])
        args.extend(rv["extraTrainArgs"])
        return no_duplicate_flags(args)

    if stage == "policy-server":
        policy_server_config(p, variant, checkpoint, c)
        cfg_file = out_dir / "policy_server.json"
        return [*_cli_prefix(vrt, "lerobot-policy-server"), f"--config_path={cfg_file}"]

    need(stage == "rollout", f"未识别的流程阶段: {stage}")
    args = [*_cli_prefix(vrt, "lerobot-rollout"), f"--strategy.type={rv['strategyType']}"]
    if not rv["isRemote"]:
        ckpt = checkpoint_dir(p, variant, checkpoint)
        args.append(f"--policy.path={ckpt}")
        args.append(f"--device={tr['device']}")
    args.extend(sensor_robot)
    if rv["strategyType"] == "dagger" and teacher:
        args.extend(teacher)
    if rv["strategyType"] in ("dagger", "episodic"):
        step = checkpoint_dir(p, variant, checkpoint).parent.name
        suffix = digest_json([p["run"], p["hardware"], p["deviceId"], p["calibration"], rv["variantId"], step])[:12]
        eval_repo = f"local/rollout_{p['run'][:24]}_{rv['variantId'][:24]}_{step}_{suffix}"
        eval_root = Path("eval_datasets") / p["run"] / p["hardware"] / p["deviceId"] / rv["variantId"] / step / suffix
        args.extend([
            f"--dataset.repo_id={eval_repo}",
            f"--dataset.root={eval_root}",
            f"--dataset.fps={p['fps']}",
            "--dataset.push_to_hub=false",
        ])
    ro = p.get("rollout") or {}
    args.extend([
        f"--fps={p['fps']}",
        f"--task={p['task']}",
        f"--duration={tr['duration']}",
        "--play_sounds=false",
        f"--interactive={as_text(bool(ro.get('interactive', False)))}",
        f"--return_to_initial_position={as_text(bool(ro.get('returnToInitialPosition', False)))}",
    ])
    if ro.get("displayData"):
        args.extend([
            "--display_data=true",
            f"--display_mode={ro.get('displayMode', 'rerun')}",
            f"--display_port={ro.get('displayPort', 9877)}",
        ])
    opt_rollout_keys = {a.partition("=")[0] for a in rv["rolloutOptArgs"]}
    if ro.get("interpolationMultiplier", 1) > 1 and "--interpolation_multiplier" not in opt_rollout_keys:
        args.append(f"--interpolation_multiplier={ro['interpolationMultiplier']}")
    if rv["renameMap"]:
        args.append("--rename_map=" + as_text(rv["renameMap"]))
    for arg in rv["rolloutOptArgs"]:
        if arg.startswith("--inference.endpoint="):
            arg = "--inference.endpoint=" + zenoh_endpoint(arg.partition("=")[2])
        args.append(arg)
    if rv["isRemote"]:
        args.append("--inference.semantics=" + remote_semantics(p, variant, checkpoint, c))
    args.extend(rv["extraRolloutArgs"])
    return no_duplicate_flags(args)


def field_names(feature):
    names = feature.get("names")
    if isinstance(names, dict) and len(names) == 1:
        return next(iter(names.values()))
    return names


def valid_vector(values, n):
    return isinstance(values, list) and len(values) == n and all(
        type(v) in (int, float) and math.isfinite(v) for v in values
    )


def _analyze_feature_stats(series, expected_names, dim):
    summary = {"dim": dim, "zero_std_dims": [], "nonfinite_keys": [], "inverted_bounds": []}
    if not isinstance(series, dict) or not series:
        return summary
    for stat_key in ("min", "max", "mean", "std", "q01", "q99"):
        vals = series.get(stat_key)
        if vals is not None:
            if not valid_vector(vals, dim):
                summary["nonfinite_keys"].append(stat_key)
    stds = series.get("std")
    mins = series.get("min")
    maxs = series.get("max")
    if valid_vector(stds, dim):
        for idx, val in enumerate(stds):
            if val == 0:
                fname = expected_names[idx] if idx < len(expected_names) else f"dim_{idx}"
                summary["zero_std_dims"].append({"index": idx, "name": fname})
    elif valid_vector(mins, dim) and valid_vector(maxs, dim):
        for idx, (lo, hi) in enumerate(zip(mins, maxs)):
            if lo == hi:
                fname = expected_names[idx] if idx < len(expected_names) else f"dim_{idx}"
                summary["zero_std_dims"].append({"index": idx, "name": fname})
    for lo_k, hi_k in (("min", "max"), ("q01", "q99")):
        lo_v, hi_v = series.get(lo_k), series.get(hi_k)
        if valid_vector(lo_v, dim) and valid_vector(hi_v, dim):
            if any(x > y for x, y in zip(lo_v, hi_v)):
                summary["inverted_bounds"].append(f"{lo_k}/{hi_k}")
    return summary


def inspect_meta(raw_plan, info, stats, cat=None):
    """Separate trainability from hardware equivalence and report per-variant & statistical diagnostics."""
    p = validate(raw_plan, cat)
    c = catalog_for(p, cat)
    r = robot_for(p, c)
    pols = policies_map(c)
    features = info.get("features") or {}
    need(isinstance(features, dict), "features 字段无效")

    shared, binding, notes = [], [], []
    variant_issues = {}
    policy_issues = {}
    stats_summary = {}

    if info.get("codebase_version") != "v3.0":
        shared.append("目标读取器为 LeRobot v3.0，请导出匹配版本的副本")
    if type(info.get("fps")) not in (float,int) or not 0 < info["fps"] <= 10000:
        shared.append("采集频率无效")
    if info.get("fps") != p["fps"]:
        binding.append("采集频率与部署配置不一致")
    if type(info.get("total_episodes")) is not int or info["total_episodes"] < 1:
        shared.append("缺少有效的回合数")

    aliases = {r["robot"], *(r.get("robotAliases") or [])}
    if r["key"] in ("so101", "so100"):
        aliases.add("so_follower")
    if info.get("robot_type") not in aliases:
        binding.append("robot_type 与设备模板不一致")

    dims = {}
    for key, expected in [("observation.state", r["state"]), ("action", r["action"])]:
        f = features.get(key) or {}
        shape = f.get("shape")
        if not isinstance(shape, list) or len(shape) != 1 or type(shape[0]) is not int or shape[0] <= 0:
            shared.append(f"{key} 缺失或非一维")
            continue
        dims[key] = shape[0]
        if shape != [len(expected)] or field_names(f) != expected:
            binding.append(f"{key} 的维度或字段顺序不符，或未记录名称")
        fsum = _analyze_feature_stats((stats or {}).get(key), expected, shape[0])
        stats_summary[key] = fsum
        if fsum["zero_std_dims"]:
            names_txt = ", ".join(x["name"] for x in fsum["zero_std_dims"])
            notes.append(f"{key} 检测到零方差静止维度: {names_txt}")

    raw_views = {k.removeprefix("observation.images."): v for k, v in features.items() if k.startswith("observation.images.")}
    if not raw_views:
        shared.append("没有 observation.images.* 图像")
    expected_shapes = visual_shapes(p)
    if set(raw_views) != {k.removeprefix("observation.images.") for k in expected_shapes}:
        binding.append("相机角色不同")
    for full, shape in expected_shapes.items():
        if full in features and features[full].get("shape") not in (shape, [shape[2], *shape[:2]]):
            binding.append(f"{full} 的图像尺寸或通道不同")
    for key, cfg in cameras(p).items():
        if cfg["fps"] < p["fps"]:
            notes.append(f"{key} 的帧率低于控制频率，可能重复用帧，需核对时间戳")
    if not stats:
        notes.append("未提供 stats.json")
    if any(c.get("useDepth") for c in p["cameras"]):
        notes.append("RGB-D 的深度流按独立单通道字段检查，实际模型仍须支持深度输入")

    for variant in p["variants"]:
        rv = resolve_variant(p, variant, c)
        vid = rv["variantId"]
        pid = rv["policyId"]
        spec = pols.get(pid)
        issues = []
        if not spec:
            notes.append(f"{vid} ({pid}) 由插件定义，需单独核对输入和统计量")
        else:
            if pid == "diffusion" and len({tuple(d.get("shape",[])) for d in raw_views.values()}) > 1:
                issues.append("Diffusion 要求各相机图像尺寸和通道数一致，请先对齐视角")
            if spec.get("language") and "task_index" not in features and "task" not in features:
                issues.append("缺少 task_index 或 task")
            max_dim = spec.get("maxDim")
            if max_dim and max(dims.values(), default=0) > max_dim:
                issues.append(f"超出默认 {max_dim} 维，需要单独检查策略配置")
            for name, count in dims.items():
                limit = spec.get("maxActionDim" if name == "action" else "maxStateDim")
                if limit and count > limit:
                    issues.append(f"{name} 超出默认 {limit} 维，请核对本体适配器和动作模式")
                if not spec.get("stats"):
                    continue
                lo, hi = spec["stats"]
                series = (stats or {}).get(name) or {}
                if not all(valid_vector(series.get(k), count) for k in (lo, hi)):
                    issues.append(f"{name} 缺少有效 {lo}/{hi}")
                elif (lo == "mean" and any(x < 0 for x in series[hi])) or (
                    lo != "mean" and any(x > y for x, y in zip(series[lo], series[hi]))
                ):
                    issues.append(f"{name} 的 {lo}/{hi} 数值异常")

            if not spec.get("stats"):
                notes.append(f"{vid} 使用策略专用的输入处理，请核对基座模型的本体和统计配置")
            if rv["renameMap"]:
                keys = set(features)
                missing = set(rv["renameMap"]) - keys
                if missing:
                    issues.append("数据中没有映射源字段 " + ", ".join(sorted(missing)))
                if len({rv["renameMap"].get(k,k) for k in keys}) != len(keys):
                    issues.append("映射后数据字段重名")
            # Check camera expectations after applying renameMap
            expected_cams = spec.get("expectedCameras") or []
            if expected_cams:
                mapped_views = set()
                for vname in raw_views:
                    full_k = "observation.images." + vname
                    mapped_full = rv["renameMap"].get(full_k, full_k)
                    mapped_views.add(mapped_full.removeprefix("observation.images."))
                missing_cams = [ec for ec in expected_cams if ec not in mapped_views]
                if missing_cams:
                    notes.append(f"{vid} 建议在 rename_map 中映射期望视角: {', '.join(missing_cams)}")

            # Check compile_model on non-cuda
            for opt in rv["optimizations"]:
                if opt["id"] == "train_perf_pack" and opt["params"].get("compile_model") and p["training"]["device"] != "cuda":
                    notes.append(f"{vid} 在非 CUDA 设备 ({p['training']['device']}) 上启用了 compile_model，建议关闭")

        variant_issues[vid] = issues
        # Aggregate by policyId for backward compatibility
        if pid not in policy_issues:
            policy_issues[pid] = list(issues)
        else:
            for item in issues:
                if item not in policy_issues[pid]:
                    policy_issues[pid].append(item)

    return {
        "data": shared,
        "hardware": binding,
        "variants": variant_issues,
        "policies": policy_issues,
        "notes": notes,
        "stats_summary": stats_summary,
    }


SOURCE_CARD = "robotflow_source.json"


def sha_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_once(path, value):
    """Publish a complete new card without replacing a previously recorded identity."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if path.exists() or path.is_symlink():
        need(not path.is_symlink() and read_json(path) == value, f"记录已存在且内容不同，保留原记录 {path}")
        return
    with path.open("x", encoding="utf-8", newline="\n") as f:
        f.write(text)


def dataset_digest(root):
    entries = []
    for sub in ("meta", "data", "videos", "images"):
        folder = root / sub
        if not folder.exists():
            continue
        need(folder.is_dir() and not folder.is_symlink(), f"{sub} 必须为真实目录")
        for f in sorted(folder.rglob("*")):
            need(not f.is_symlink(), f"数据中存在未固定的链接 {f.name}")
            if f.is_file() and f.suffix.lower() in {".parquet", ".json", ".mp4", ".avi", ".png", ".jpg", ".jpeg"}:
                entries.append([f.relative_to(root).as_posix(), f.stat().st_size, sha_file(f)])
    return digest_json(entries)


def parquet_rows(path, pq, columns=None):
    with pq.ParquetFile(path) as handle:
        if columns is not None:
            missing = set(columns) - set(handle.schema_arrow.names)
            need(not missing, f"{path.name} 缺少列 {sorted(missing)}")
        for batch in handle.iter_batches(batch_size=4096, columns=columns):
            yield from batch.to_pylist()


def audit_payload(root, info):
    """Read actual v3 records, index ranges and media. Process bounded batches, not a dataset in RAM."""
    try:
        import pyarrow.parquet as pq
    except ImportError as error:
        raise ValueError("完整检查需要当前执行环境中的 pyarrow；仅预览可用 check --metadata-only") from error
    files = sorted((root / "data").rglob("*.parquet"))
    episode_files = sorted((root / "meta" / "episodes").rglob("*.parquet"))
    need(files and episode_files, "缺少数据分片或 meta/episodes 索引")
    ids = set()
    task_file = root / "meta/tasks.parquet"
    need(task_file.is_file(), "缺少 meta/tasks.parquet")
    task_names = {}
    for row in parquet_rows(task_file, pq):
        idx = row.get("task_index")
        need(type(idx) is int and idx >= 0 and idx not in ids, "任务索引缺失、重复或无效")
        ids.add(idx)
        name = row.get("task", row.get("__index_level_0__"))
        if isinstance(name,str):
            task_names[idx] = name
    need(ids, "任务表为空")
    need(ids == set(range(len(ids))) and len(task_names)==len(ids) and all(t.strip() for t in task_names.values()),
         "任务索引须从 0 连续排列且有非空标签")
    need(len(set(task_names.values()))==len(ids), "任务表含重复名称")
    ranges, media = {}, {}
    visual = {k:f for k,f in info["features"].items() if k.startswith("observation.images.")}
    videos = [k for k,f in visual.items() if f.get("dtype") == "video"]
    images = [k for k,f in visual.items() if f.get("dtype") == "image"]
    need(len(visual) == len(videos)+len(images), "图像特征的存储类型应为 image 或 video")
    for path in episode_files:
        for row in parquet_rows(path, pq):
            ep = row.get("episode_index")
            start, end = row.get("dataset_from_index"), row.get("dataset_to_index")
            need(type(ep) is int and ep >= 0 and ep not in ranges, "回合索引重复或非法")
            need(type(start) is int and type(end) is int and end > start >= 0 and row.get("length") == end-start,
                 f"回合 {ep} 的长度和数据范围不符")
            tasks = row.get("tasks") or []
            need(isinstance(tasks,list) and tasks and all(isinstance(t,str) and t in task_names.values() for t in tasks),
                 f"回合 {ep} 的任务表为空或存在未知标注")
            ranges[ep] = (start, end, tasks)
            for key in videos:
                prefix = "videos/" + key + "/"
                chunk = row.get(prefix+"chunk_index")
                index = row.get(prefix+"file_index")
                amin, amax = row.get(prefix+"from_timestamp"), row.get(prefix+"to_timestamp")
                need(type(chunk) is int and type(index) is int and min(chunk,index)>=0,
                     f"回合 {ep} 的 {key} 缺少视频分片位置")
                need(all(isinstance(t,(int,float)) and math.isfinite(t) for t in (amin,amax)) and 0 <= amin < amax,
                     f"回合 {ep} 的 {key} 视频时间范围异常")
                template = info.get("video_path") or "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4"
                movie = (root / template.format(video_key=key,chunk_index=chunk,file_index=index)).resolve()
                need(movie.is_relative_to((root/"videos").resolve()) and movie.is_file(), f"回合 {ep} 缺少 {key} 对应的视频")
                until = max(round(amax*info["fps"]), round(amin*info["fps"])+(end-start))
                media[movie] = (key, max(until, media.get(movie, ("",0))[1]))
    need(len(ranges)==info["total_episodes"] and set(ranges)==set(range(len(ranges))), "回合索引与 total_episodes 不符")
    end = 0
    for ep in range(len(ranges)):
        start, stop, _ = ranges[ep]
        need(start == end, f"回合 {ep} 的索引范围重叠或断开")
        end = stop
    need(end == info.get("total_frames"), "回合索引和 total_frames 不符")
    vector_dims = {k:info["features"][k]["shape"][0] for k in ("observation.state","action")}
    columns = ["index","episode_index","frame_index","timestamp","task_index", *vector_dims]
    groups = {}
    for ep in range(len(ranges)):
        start, stop, tasks = ranges[ep]
        groups.setdefault(tasks[0],[]).append(stop-start)
    count, max_gap, previous = 0, 0, None
    for f in files:
        with pq.ParquetFile(f) as handle:
            need(not (set(images) - set(handle.schema_arrow.names)), f"{f.name} 缺少图像列")
            need(not (set(columns) - set(handle.schema_arrow.names)),f"{f.name} 缺少动作、状态或索引列")
            for key in images:
                for batch in handle.iter_batches(batch_size=16,columns=[key]):
                    for cell in batch.column(0):
                        data = cell.as_py()
                        if isinstance(data,dict):
                            payload, link = data.get("bytes"), data.get("path")
                        else:
                            payload, link = data, None
                        need(payload or link, f"{key} 存在空图像")
                        import io
                        from PIL import Image
                        if payload:
                            image_source = io.BytesIO(payload)
                        else:
                            img = (root/link).resolve()
                            need(img.is_relative_to(root.resolve()) and img.is_file() and img.suffix.lower() in
                                 {".png",".jpg",".jpeg"} and img.is_relative_to((root/"images").resolve()),
                                 f"{key} 外部图像路径不在数据集 images 中")
                            image_source = img
                        with Image.open(image_source) as im:
                            h,w,c = visual[key]["shape"]
                            need(im.size==(w,h) and len(im.getbands()) == c, f"{key} 实际图像尺寸或通道不符")
                            im.load()
        for row in parquet_rows(f,pq,columns):
            ep, n, stamp = row["episode_index"], row["frame_index"], row["timestamp"]
            need(all(type(row[k]) is int for k in ("index","episode_index","frame_index","task_index")),
                 f"第 {count} 帧索引字段必须为整数")
            need(ep in ranges and row["index"] == count, f"全局第 {count} 帧索引错位")
            start, stop, tasks = ranges[ep]
            need(n == count - start and count < stop and n >= 0, f"回合 {ep} 第 {n} 帧序号错位")
            need(row["task_index"] in ids, f"回合 {ep} 第 {n} 帧任务索引越界")
            task_name = task_names.get(row["task_index"])
            if task_name and tasks:
                need(task_name in tasks, f"回合 {ep} 的标签不在回合任务表中")
            need(type(stamp) in (int,float) and math.isfinite(stamp) and stamp >= 0, f"回合 {ep} 时间戳无效")
            if not n:
                need(stamp < 1 / info["fps"], f"回合 {ep} 首帧时间偏移超过一个周期")
            if n:
                need(stamp > previous, f"回合 {ep} 第 {n} 帧时间戳未严格递增")
                max_gap = max(max_gap,stamp-previous)
            previous = stamp
            for key,dim in vector_dims.items():
                need(valid_vector(row[key],dim), f"回合 {ep} 第 {n} 帧 {key} 维度不符或包含 NaN/Inf")
            count += 1
    need(count == end, f"数据实际 {count} 帧，索引声明 {end} 帧")
    if videos:
        try:
            import av
        except ImportError as error:
            raise ValueError("完整视频检查需要 PyAV（av）") from error
        for movie,(key, minimum) in media.items():
            h,w,_ = visual[key]["shape"]
            with av.open(str(movie)) as container:
                decoded=0
                for frame in container.decode(video=0):
                    need((frame.height,frame.width)==(h,w),f"{key} 的实际视频分辨率不符")
                    decoded+=1
            need(decoded >= minimum, f"{key} 视频解码帧数不足，需覆盖到 {minimum}，实际 {decoded}")
    return {"frames":count,"episodes":len(ranges),"video_files":len(media),"image_columns":len(images),
            "max_interval_s":round(max_gap,6),"tasks":len(ids),"episode_lengths_by_task":list(groups.values())}


def check_training_windows(p,result,cat=None):
    groups = result["payload"].pop("episode_lengths_by_task",[])
    if not groups:
        return
    split = p["training"].get("evalSplit",.1) if p["training"]["evalFreq"] else 0
    n_eval = [math.ceil(len(g)*split) for g in groups]
    train = [n for g,k in zip(groups,n_eval) for n in g[:len(g)-k]]
    valid = [n for g,k in zip(groups,n_eval) for n in g[len(g)-k:]]
    result["payload"]["train_episodes"] = len(train)
    result["payload"]["eval_episodes"] = len(valid)
    if split and any(len(g)==k for g,k in zip(groups,n_eval)):
        result["notes"].append("部分任务的回合全部进入验证集，建议补采同一任务的独立回合")
    for v in p["variants"]:
        problems = result["variants"][v["variantId"]]
        if not train:
            problems.append("按任务分别向上取整留出后，没有训练回合，请调小验证比例或补采")
        elif v["policyId"]=="diffusion":
            settings = {**(v.get("params") or {}), **(v.get("lossConfig") or {})}
            skipped = integer(settings.get("drop_n_last_frames",7),0,10**8,"drop_n_last_frames")
            skipped += integer(settings.get("drop_n_first_frames",0),0,10**8,"drop_n_first_frames")
            if max(train)<=skipped or (valid and max(valid)<=skipped):
                problems.append("Diffusion 忽略首尾帧后没有可用样本，请增加回合长度或调整丢帧设置")
        for issue in problems:
            if issue not in result["policies"][v["policyId"]]:
                result["policies"][v["policyId"]].append(issue)


def bind_dataset(p, result, cat=None, origin="record"):
    need(result.get("deep_verified") and not result["hardware"], "只有完整校验且与设备一致的数据才能建立来源记录")
    card = {"format":1, "origin":origin, "dataset":p["dataset"], "binding":contract(p,cat),
            "payload_digest":result["payload_digest"]}
    write_once(Path(p["root"]).expanduser() / SOURCE_CARD, card)
    return card


def check_source(p, result, cat=None):
    path = Path(p["root"]).expanduser() / SOURCE_CARD
    if not path.is_file():
        return "未找到采集来源。旧数据如需真机回放，请先核对原设备和标定后用 bind-data 登记"
    try:
        source = read_json(path)
        if source.get("format") != 1 or source.get("binding") != contract(p,cat):
            return "采集设备、端口、标定、控制单位或相机与当前方案不同"
        if source.get("dataset") != p["dataset"] or source.get("payload_digest") != result.get("payload_digest"):
            return "采集数据 ID 或内容已改变，来源记录失效"
        return ""
    except (ValueError, OSError) as exc:
        return f"无法读取来源记录 {exc}"


def dataset_check(raw_plan, cat=None, *, deep=True):
    p = validate(raw_plan, cat)
    root = Path(p["root"]).expanduser()
    meta = root / "meta"
    info = read_json(meta / "info.json")
    stats = read_json(meta / "stats.json") if (meta / "stats.json").is_file() else {}
    result = inspect_meta(p, info, stats, cat)
    if not (root / "data").is_dir() or not any((root / "data").rglob("*.parquet")):
        result["data"].append("没有找到 data 下的 parquet 文件")
    if any(isinstance(f, dict) and f.get("dtype") == "video" for f in info.get("features", {}).values()):
        if not (root / "videos").is_dir() or not any((root / "videos").rglob("*.mp4")):
            result["data"].append("视频型数据缺少 videos 下的 MP4")
    raw = json.dumps([info, stats], sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    result["meta_digest"] = hashlib.sha256(raw).hexdigest()
    result["total_episodes"] = info.get("total_episodes")
    result["deep_verified"] = False
    if deep and not result["data"]:
        try:
            result["payload"] = audit_payload(root, info)
            check_training_windows(p,result,cat)
            result["payload_digest"] = dataset_digest(root)
            result["deep_verified"] = True
            if result["payload"]["max_interval_s"] > 1.5 / info["fps"]:
                result["notes"].append("相邻帧间隔超过标称周期的 1.5 倍，请核对丢帧和同步")
        except Exception as exc:
            result["data"].append(f"实际数据检查失败 · {type(exc).__name__} {exc}")
    if not deep:
        result["notes"].append("仅检查元数据，未验证帧、视频、任务索引和设备来源")
    result["source_issue"] = check_source(p,result,cat) if result["deep_verified"] else "数据未完成深度校验"
    if result["source_issue"]:
        result["notes"].append(result["source_issue"])
    return result


def weights_files(folder):
    """Distinguish model/adapter tensors from observation statistics and check shard completeness."""
    files, shards = [], {}
    for prefix in ("model","adapter_model"):
        main = folder / (prefix + ".safetensors")
        index = folder / (prefix + ".safetensors.index.json")
        if index.is_file():
            m = read_json(index).get("weight_map")
            need(isinstance(m,dict) and m, "分片索引缺少 weight_map")
            need(all(isinstance(key,str) and isinstance(part,str) for key,part in m.items()),"分片索引必须为张量到文件名的映射")
            for name,part in m.items():
                shards.setdefault(part,set()).add(name)
            for part in sorted(set(m.values())):
                need(isinstance(part,str) and Path(part).name == part and part.endswith(".safetensors"),
                     "权重分片名无效")
                files.append(folder / part)
        elif main.is_file():
            files.append(main)
        else:
            continue
        if prefix == "adapter_model":
            need((folder / "adapter_config.json").is_file(), "缺少 PEFT adapter_config.json")
            read_json(folder / "adapter_config.json")
        break
    need(files, "缺少模型权重或 PEFT 适配器，归一化参数不能替代模型")
    for f in files:
        need(f.is_file() and not f.is_symlink() and f.stat().st_size > 10, f"权重文件缺失或为空 {f.name}")
        with f.open("rb") as stream:
            size = struct.unpack("<Q",stream.read(8))[0]
            total = f.stat().st_size - size - 8
            need(2 < size <= 100_000_000 and total > 0, f"{f.name} 不是完整的 safetensors 文件")
            header = json.loads(stream.read(size))
        need(isinstance(header,dict), "权重文件头格式错误")
        offsets = []
        if shards:
            need(set(header)-{"__metadata__"}==shards[f.name],f"{f.name} 分片实际张量名与索引不符")
        for name, spec in header.items():
            if name == "__metadata__":
                continue
            need(isinstance(spec,dict) and spec.get("dtype") and isinstance(spec.get("shape"),list),
                 f"{f.name} 张量描述无效")
            bounds=spec.get("data_offsets") or []
            need(len(bounds)==2 and all(type(x) is int for x in bounds) and 0<=bounds[0]<=bounds[1]<=total,
                 f"{f.name} 张量数据范围越界")
            dims=spec["shape"]
            need(all(type(x) is int and x>=0 for x in dims),f"{f.name} 张量形状错误")
            bits={"BOOL":8, "F4":4, "F6_E2M3":6, "F6_E3M2":6, "F8_E4M3":8, "F8_E5M2":8, "F8_E8M0":8,
                  "U8":8, "I8":8, "I16":16, "U16":16, "F16":16, "BF16":16, "U32":32, "I32":32,
                  "F32":32, "I64":64, "U64":64, "F64":64, "C64":64}.get(spec["dtype"])
            need(bits and math.prod(dims)*bits == 8*(bounds[1]-bounds[0]), f"{f.name} 张量类型、形状和字节数不符")
            offsets.append(tuple(bounds))
        cursor = 0
        for a,b in sorted(offsets):
            need(a==cursor, f"{f.name} 张量范围断开或重叠")
            cursor=b
        need(offsets and cursor==total, f"{f.name} 张量数据不完整")
    return files


def artifact_digest(folder):
    weights_files(folder)
    files = {}
    for f in sorted(folder.iterdir()):
        if f.suffix in (".json",".safetensors") and f.is_file():
            need(not f.is_symlink(), f"检查点文件不可指向外部链接 {f.name}")
            files[f.name] = sha_file(f)
    need("config.json" in files, "缺少模型配置 config.json")
    return digest_json(files)


def state_digest(step):
    folder=step/"training_state"
    if not folder.is_dir():
        return None
    need(not folder.is_symlink(),"续训状态目录须位于本步内")
    files = {}
    for item in sorted(folder.rglob("*")):
        need(not item.is_symlink(),"续训状态不能使用外部链接")
        if item.is_file():
            files[item.relative_to(folder).as_posix()]=sha_file(item)
    return digest_json(files)


def training_signature(p, v, result, cat=None):
    rv = resolve_variant(p,v,cat)
    train = p["training"]
    # Steps and logging intervals can change. Input semantics, data, optimizer and model cannot.
    return digest_json({
        "binding": contract(p,cat), "dataset":p["dataset"], "payload":result["payload_digest"],
        "variant":{k:val for k,val in v.items() if k not in ("steps","saveFreq","label","rolloutParams","optimizations")},
        "trainOptions":rv["trainOptArgs"], "mapping":rv["renameMap"], "optimizer":optimizer_args(rv),
        "task":p["task"], "seed":train["seed"], "evalSplit":train.get("evalSplit",.1) if train["evalFreq"] else 0,
    })


def frozen_card(p,v,cmd,result,cat=None):
    rv=resolve_variant(p,v,cat)
    return {"format":21, "schema":p["schema"], "binding":contract(p,cat),
            "signature":training_signature(p,v,result,cat), "variant":v, "dataset":p["dataset"],
            "task":p["task"], "train_command":cmd, "environment":get_env(cat),
            "resolved":{k:rv[k] for k in ("variantId","policyId","steps","saveFreq","batch","renameMap","optimizations","extraDeps")},
            "check":result, "settings":{k:val for k,val in p.items() if k not in ("results","trainingLogs","hardwareCache")}}


def checked_dir(p,v,checkpoint):
    root=output(p,v)
    folder=checkpoint_dir(p,v,checkpoint)
    need(folder.is_dir(), f"未找到检查点目录 {folder}")
    need(folder.resolve().is_relative_to(root.resolve()) and not folder.is_symlink(), "检查点路径越出了训练输出目录")
    return folder


def checkpoint_receipt(folder, card):
    path=folder.parent / "robotflow_step.json"
    need(path.is_file() and not path.is_symlink(), f"该步缺少独立训练记录 {path}，不得自动认领旧权重")
    receipt=read_json(path)
    need(receipt.get("signature")==card.get("signature") and receipt.get("snapshot")==digest_json(card)
         and receipt.get("step")==folder.resolve().parent.name, "检查点与训练记录不一致")
    need(receipt.get("artifact")==artifact_digest(folder),"模型或处理器内容与保存时不同")
    return receipt


def validate_resume(p,v,result,cat=None):
    root=output(p,v)
    need(root.is_dir(), f"开启 resume 时必须存在已有输出目录 ({root})")
    record=root/"robotflow.json"
    need(record.is_file() and not record.is_symlink(), "缺少本次实验的原始训练记录，请保留旧目录并新建实验")
    card=read_json(record)
    need(card.get("format")==21 and card.get("signature")==training_signature(p,v,result,cat),
         "拒绝续训：原始本体、标定、数据内容、任务或训练参数已改变，请另建实验编号")
    folder=checked_dir(p,v,"last")
    checkpoint_receipt(folder,card)
    frozen_state=read_json(folder.parent/"robotflow_step.json").get("state")
    need(frozen_state and frozen_state==state_digest(folder.parent),"续训状态缺失或已改变，保留原实验")
    need((folder/"train_config.json").is_file() and (folder.parent/"training_state"/"training_step.json").is_file(),
         "续训需要完整的训练配置与训练状态")
    step=read_json(folder.parent/"training_state"/"training_step.json").get("step")
    need(type(step) is int and str(step)==str(int(folder.resolve().parent.name)), "续训步数和目录不一致")
    need(resolve_variant(p,v,cat)["steps"] > step, f"总步数须大于当前已训练步数 {step}")
    return card


def seal_checkpoints(root,card,existing=()):
    """Stamp only new numbered directories. A resume never relabels a historical step."""
    if not root.is_dir():
        return []
    write_once(root/"robotflow.json",card)
    saved=[]
    parent=root/"checkpoints"
    if not parent.is_dir():
        return saved
    need(parent.resolve().is_relative_to(root.resolve()), "检查点父目录不可指向实验外部")
    for step in sorted(parent.iterdir()):
        if not step.name.isdecimal() or step.name in existing or not step.is_dir():
            continue
        folder=step/"pretrained_model"
        need(not step.is_symlink() and not folder.is_symlink(),"不能为链接生成检查点记录")
        if not (folder/"config.json").is_file():
            continue
        label={"format":21,"step":step.name,"signature":card["signature"],"snapshot":digest_json(card),
               "artifact":artifact_digest(folder),"state":state_digest(step)}
        write_once(step/"robotflow_step.json",label)
        saved.append(step.name)
    return saved


def record_training(p,v,cmd,result,exe,cat=None,env=None):
    root=output(p,v)
    if p["training"]["resume"]:
        card=validate_resume(p,v,result,cat)
    else:
        need(not root.exists() and not root.is_symlink(), f"输出目录已存在 ({root})")
        card=frozen_card(p,v,cmd,result,cat)
    steps=root/"checkpoints"
    existing={s.name for s in steps.iterdir()} if steps.is_dir() else set()
    # The upstream trainer rejects an existing output directory, so persist intent next to it.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    history = root.parent / (root.name + ".history") / (stamp + ".json")
    write_once(history, {"started":stamp,"command":cmd,"snapshot":card})
    try:
        proc=subprocess.run([exe,*cmd[1:]],shell=False,check=False,env=env) if env is not None else subprocess.run([exe,*cmd[1:]],shell=False,check=False)
    finally:
        saved=seal_checkpoints(root,card,existing)
        if saved:
            print("已独立校验并登记新检查点",", ".join(saved))
    need(proc.returncode==0, f"上游 CLI 退出码为 {proc.returncode}，没有继续下一步")
    goal=resolve_variant(p,v,cat)["steps"]
    need(any(int(k)==goal for k in saved), f"上游没有生成并校验最终检查点 {goal}，请检查训练日志")
    print("保留原始训练快照",root/"robotflow.json")


def check_checkpoint(raw_plan, variant, checkpoint="last", cat=None):
    p=validate(raw_plan,cat)
    c=catalog_for(p,cat)
    rv=resolve_variant(p,variant,c)
    folder=checked_dir(p,variant,checkpoint)
    path=output(p,variant)/"robotflow.json"
    need(path.is_file() and not path.is_symlink(),"找不到该训练的 RobotFlow 原始记录")
    card=read_json(path)
    need(card.get("binding")==contract(p,c),"本体、端口、标定、相机或控制约定与训练记录不一致")
    trained=card.get("variant") or {}
    need(trained.get("variantId")==variant["variantId"] and trained.get("policyId")==variant["policyId"],
         "当前变体标识或策略与训练记录不一致")
    need(card.get("dataset")==p["dataset"], "训练数据 ID 不一致")
    opts={o["id"]:o for o in (card.get("resolved") or {}).get("optimizations",[]) if isinstance(o,dict)}
    if any(o["id"]=="rtc_trained" for o in rv["optimizations"]):
        need("rtc_trained" in opts,"该检查点训练时未启用 T-RTC")
    need(card.get("format")==21,"旧版检查点没有逐步溯源信息，请保留旧版并在独立实验中重新验证")
    check=card.get("check") or {}
    need(check.get("deep_verified") and not check.get("hardware") and not check.get("source_issue"),
         "该训练的来源或硬件未核实，仅可离线使用")
    need((card.get("resolved") or {}).get("renameMap",{})==rv["renameMap"],"相机或字段映射与训练快照不同")
    checkpoint_receipt(folder,card)
    cfg=read_json(folder/"config.json")
    need(cfg.get("type")==rv["policyId"],"权重类型不匹配")
    r=robot_for(p,c)
    features=cfg.get("input_features") or {}
    need(features.get("observation.state",{}).get("shape")==[len(r["state"])],"权重状态维度不匹配")
    need((cfg.get("output_features") or {}).get("action",{}).get("shape")==[len(r["action"])],"权重动作维度不匹配")
    names=cfg.get("action_feature_names")
    if names:
        need(list(names)==r["action"],"训练动作顺序与当前执行器不符")
    seen={k for k in features if k.startswith("observation.images.") and not k.startswith("observation.images.empty_camera_")}
    wanted={rv["renameMap"].get(k,k):shape for k,shape in visual_shapes(p).items()}
    need(seen==set(wanted),"权重相机键与当前映射不一致")
    for key,(height,width,channels) in wanted.items():
        need(features[key].get("shape")==[channels,height,width],f"{key} 的图像尺寸或通道数不匹配")
    for opt in rv["optimizations"]:
        if opt["id"]=="rtc_trained":
            delay=cfg.get("rtc_training_max_delay") or 0
            horizon=opt["params"]["execution_horizon"]
            need(delay==opt["params"]["rtc_training_max_delay"] and 0<delay<=horizon<=cfg.get("chunk_size",0)-delay,
                 "推理窗口与检查点的真实 T-RTC 参数不一致")
    return folder


def required_extras(raw_plan, cat=None):
    p = validate(raw_plan, cat)
    c = catalog_for(p, cat)
    r = robot_for(p, c)
    ubp = c.get("ubuntuPresets") or {}
    extras = list(ubp.get("defaultExtras") or ["core_scripts", "training"])
    if r.get("driver"):
        extras.append(r["driver"])
    cam_extras = ubp.get("cameraExtras") or {}
    for cam in p["cameras"]:
        ex = cam_extras.get(cam.get("type", "opencv"))
        if ex:
            extras.append(ex)
    pols = policies_map(c)
    for variant in p["variants"]:
        rv = resolve_variant(p, variant, c)
        pspec = pols.get(rv["policyId"])
        if pspec and pspec.get("extra"):
            extras.append(pspec["extra"])
        extras.extend(rv["extraDeps"])
    # Deduplicate preserving order
    seen = set()
    ordered = []
    for item in extras:
        if item and item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def plan_upstream_reasons(p):
    reasons = ["LeKiwi 入口注册"] if p.get("hardware") == "lekiwi" else []
    for v in p.get("variants") or []:
        if v.get("policyId") in UPSTREAM_ONLY_POLICIES:
            reasons.append(f"策略 {v['policyId']}")
        for o in v.get("optimizations") or []:
            if isinstance(o, dict) and o.get("id") in UPSTREAM_ONLY_OPTS:
                reasons.append(f"优化 {o['id']}")
    return list(dict.fromkeys(reasons))


def ubuntu_setup_bundle(raw_plan, cat=None):
    """Generate Ubuntu 22.04/24.04 setup shell scripts and udev rules (LF-only)."""
    p = validate(raw_plan, cat)
    c = catalog_for(p, cat)
    r = robot_for(p, c)
    ub = p["ubuntu"]
    ubp = c.get("ubuntuPresets") or {}
    distro = ub["distro"]
    pkgs = ((ubp.get("distros") or {}).get(distro) or {}).get("packages") or ["git", "ffmpeg", "v4l-utils", "can-utils"]
    extras = required_extras(p, c)
    for ex in extras:
        need(LABEL.fullmatch(ex), f"依赖 extra 名称非法: {ex}")
    extras_str = ",".join(extras)
    ref = c.get("ref") or "d490e472a5d1a207cfe0255caaaf74b6d66e4656"
    upstream_reasons = plan_upstream_reasons(p)
    src_mode = ub.get("lerobotSource", "auto")
    use_upstream = src_mode == "huggingface_main" or (src_mode == "auto" and bool(upstream_reasons))
    repo_url = "https://github.com/huggingface/lerobot.git" if use_upstream else "https://github.com/Seeed-Projects/lerobot.git"
    if use_upstream:
        ref = c["upstreamRef"]
    need(re.fullmatch("[0-9a-f]{40}", ref), "安装版本需要完整提交号")
    need(all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.+-]*", k) for k in pkgs), "软件包名称无效")
    title = clean(r["title"], "本体名称")
    warnings = []
    if not use_upstream and upstream_reasons:
        warnings.append(f"方案包含上游特性 ({', '.join(upstream_reasons)})，但已锁定 Seeed 0.7.1 提交，建议切换为 huggingface_main 或 auto")
    repo_note = (
        f"# 选用上游 huggingface/lerobot（原因: {', '.join(upstream_reasons) if upstream_reasons else '手动指定上游主线'}）"
        if use_upstream
        else f"# 选用 Seeed 0.7.1 课程锁定提交 {ref}"
    )

    setup_lines = [
        "#!/usr/bin/env bash",
        f"# RobotFlow v2.1 · Ubuntu {distro} · {p['run']} · {title}",
        repo_note,
        *(["# 警告: " + w for w in warnings]),
        "# 使用前请阅读每一步命令；按实际 GPU/CUDA 版本安装匹配的 PyTorch。",
        "set -euo pipefail",
        "",
        "echo '[1/4] 安装系统基础依赖（FFmpeg / V4L2 / CAN / USB 编译工具）'",
        "sudo apt-get update",
        "sudo apt-get install -y " + " ".join(pkgs),
        "",
        "echo '[2/4] 将当前用户加入 dialout 与 video 组（完成后需重新登录生效）'",
        'sudo usermod -aG dialout,video "$USER"',
        "",
        f"echo '[3/4] 准备独立 Python 3.12 环境并安装 {'huggingface/lerobot 上游版本' if use_upstream else 'Seeed LeRobot 0.7.1'}'",
        "# 如使用 conda: conda create -y -n robotflow python=3.12 && conda activate robotflow",
        "python3 -c 'import sys; assert sys.version_info >= (3,12), \"请先激活 Python 3.12+ 环境\"'",
        f"ref={ref}",
        'src="lerobot-${ref:0:12}"',
        'if [ ! -e "$src" ]; then',
        f'  git clone --no-checkout {repo_url} "$src"',
        '  git -C "$src" checkout --detach "$ref"',
        "fi",
        'test "$(git -C "$src" rev-parse HEAD)" = "$ref" || { echo "已有目录版本不符，已停止"; exit 2; }',
        'test -z "$(git -C "$src" status --porcelain --untracked-files=no)" || { echo "上游源码有本地改动，请先核对"; exit 2; }',
        'python3 -m venv ".rf-venv-${ref:0:12}"',
        'source ".rf-venv-${ref:0:12}/bin/activate"',
        f'python -m pip install -e "./$src[{extras_str}]"',
        'echo "下次请执行 source .rf-venv-${ref:0:12}/bin/activate"',
        "",
        "echo '[4/4] 检查硬件持久路径与 GPU 状态'",
        "ls -l /dev/serial/by-id/ 2>/dev/null || echo '未检测到串口设备'",
        "ls -l /dev/v4l/by-id/ 2>/dev/null || echo '未检测到 V4L2 by-id 相机'",
        "ls -l /dev/v4l/by-path/ 2>/dev/null || echo '未检测到 V4L2 by-path 相机'",
        "nvidia-smi || echo '未检测到 NVIDIA GPU，纯 CPU/离线规划可忽略'",
        "echo '准备完成。请重新登录后再执行设备标定与采集。'",
        "",
    ]

    udev_tpl = ubp.get("udev") or {}
    serial_tpl = udev_tpl.get(
        "serial",
        'SUBSYSTEM=="tty", ATTRS{serial}=="REPLACE_{serial_value}", GROUP="dialout", MODE="0660", SYMLINK+="robotflow/{alias}"',
    )
    cam_tpl = udev_tpl.get(
        "camera",
        'SUBSYSTEM=="video4linux", ATTR{index}=="0", ATTRS{serial}=="REPLACE_{serial_value}", GROUP="video", MODE="0660", SYMLINK+="robotflow/{alias}"',
    )
    latency_tpl = udev_tpl.get(
        "latency",
        'ACTION=="add", SUBSYSTEM=="tty", KERNEL=="ttyUSB[0-9]*", ATTRS{serial}=="REPLACE_{serial_value}", TEST=="device/latency_timer", ATTR{device/latency_timer}="1"',
    )

    udev_lines = [
        f"# RobotFlow udev 持久命名规则模板 · 实验 {p['run']} · 硬件 {r['key']}",
        "# 查询真实序列号: udevadm info -a -n /dev/ttyACM0 | grep -m1 ATTRS{serial}",
        "# 安装方法: sudo cp 99-robotflow.rules /etc/udev/rules.d/ && sudo udevadm control --reload-rules && sudo udevadm trigger",
        "",
    ]
    def _fill_udev(tpl, serial, alias=""):
        return tpl.replace("{serial_value}", serial).replace("{alias}", alias)

    if r.get("bus") == "serial":
        for idx, _pk in enumerate(r.get("portKeys") or []):
            alias_f = f"{p['deviceId']}_follower_{idx}"
            alias_l = f"{p['deviceId']}_leader_{idx}"
            udev_lines.append(_fill_udev(serial_tpl, f"FOLLOWER_{idx}", alias_f))
            udev_lines.append(_fill_udev(serial_tpl, f"LEADER_{idx}", alias_l))
            if ub["usbLowLatency"]:
                udev_lines.append(_fill_udev(latency_tpl, f"FOLLOWER_{idx}"))
                udev_lines.append(_fill_udev(latency_tpl, f"LEADER_{idx}"))
    for cam in p["cameras"]:
        alias_c = f"cam_{cam['key']}"
        udev_lines.append(_fill_udev(cam_tpl, f"CAM_{cam['key'].upper()}", alias_c))
        if udev_tpl.get("cameraByPath"):
            udev_lines.append(_fill_udev(udev_tpl["cameraByPath"], f"CAM_{cam['key'].upper()}", alias_c))
    udev_lines.append("")

    can_lines = [
        "#!/usr/bin/env bash",
        f"# RobotFlow SocketCAN 启动脚本 · 硬件: {title}",
        "# 仅在机械臂已停机、急停就绪且确认终端电阻与固件速率后执行。",
        "set -euo pipefail",
        "",
    ]
    can_ifaces = list(p["ports"]) + list(p["leaders"]) if r.get("bus")=="can" else []
    if not can_ifaces:
        can_lines.append("echo '本体未配置 CAN 接口，未对任何接口作修改。'")
    else:
        for iface in can_ifaces:
            need(CAN_IFACE_RE.fullmatch(iface) and iface[0].isalnum(),f"CAN 接口名非法 {iface}")
            can_lines.append(f'test "$(cat /sys/class/net/{iface}/type)" = 280 || {{ echo "请核对 CAN 接口 {iface}"; exit 2; }}')
        can_lines.append('test "${1:-}" = "--apply" || { echo "仅检查。确认停机后执行 bash can_setup.sh --apply"; exit 0; }')
    use_fd = bool(ub["canFd"]) and r.get("canPreset") != "classic"
    for iface in can_ifaces:
        q_iface = shlex.quote(iface)
        can_lines.append(f"sudo ip link set {q_iface} down")
        if use_fd:
            can_lines.append(
                f"sudo ip link set {q_iface} up type can bitrate {ub['canBitrate']} dbitrate {ub['canDbitrate']} fd on"
            )
        else:
            can_lines.append(f"sudo ip link set {q_iface} up type can bitrate {ub['canBitrate']}")
        can_lines.append(f"ip -details link show dev {q_iface}")
    can_lines.append("")

    return {
        "extras": extras,
        "repo": repo_url,
        "use_upstream": use_upstream, "commit": ref,
        "warnings": warnings,
        "files": {
            "ubuntu_setup.sh": "\n".join(setup_lines),
            "99-robotflow.rules": "\n".join(udev_lines),
            "can_setup.sh": "\n".join(can_lines),
        },
    }


def write_ubuntu_setup(raw_plan, out_dir, cat=None):
    bundle = ubuntu_setup_bundle(raw_plan, cat)
    target = Path(out_dir).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    written = []
    for fname in bundle["files"]:
        fp = target / fname
        need(not fp.exists() and not fp.is_symlink(), f"目标文件已存在，拒绝覆盖: {fp}")
    for fname, content in bundle["files"].items():
        fp = target / fname
        with fp.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
        written.append(str(fp))
    return written


def show(cmd):
    return subprocess.list2cmdline(cmd) if os.name == "nt" else shlex.join(cmd)


def _probe_linux_ubuntu():
    info = {
        "distro": "unknown",
        "groups": [],
        "missing_groups": [],
        "serial_by_id": [],
        "v4l_by_id": [],
        "can0_present": False,
        "nvidia_smi": shutil.which("nvidia-smi"),
        "ffmpeg": shutil.which("ffmpeg"),
        "v4l2_ctl": shutil.which("v4l2-ctl"),
        "disk_free_gib": None,
    }
    os_rel = Path("/etc/os-release")
    if os_rel.is_file():
        kv = {}
        for line in os_rel.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                kv[k.strip()] = v.strip().strip('"')
        info["distro"] = f"{kv.get('ID', 'linux')} {kv.get('VERSION_ID', '')}".strip()
    try:
        import grp
        gids = os.getgroups()
        gnames = []
        for g in gids:
            try:
                gnames.append(grp.getgrgid(g).gr_name)
            except KeyError:
                pass
        info["groups"] = sorted(set(gnames))
        info["missing_groups"] = [g for g in ("dialout", "video") if g not in info["groups"]]
    except Exception:
        pass
    for key, dpath in (("serial_by_id", Path("/dev/serial/by-id")), ("v4l_by_id", Path("/dev/v4l/by-id"))):
        if dpath.is_dir():
            info[key] = sorted(str(x) for x in dpath.iterdir())
    info["can0_present"] = Path("/sys/class/net/can0").exists()
    try:
        usage = shutil.disk_usage(".")
        info["disk_free_gib"] = round(usage.free / (1024**3), 1)
    except OSError:
        pass
    return info


def get_env(cat=None):
    c = cat or CAT
    try:
        ver = packages.version("lerobot")
    except packages.PackageNotFoundError:
        ver = "未安装"
    tools = [
        "lerobot-" + x
        for x in (
            "find-port",
            "find-cameras",
            "calibrate",
            "teleoperate",
            "record",
            "edit-dataset",
            "dataset-viz",
            "replay",
            "train",
            "rollout",
            "policy-server",
        )
    ]
    env_info = {
        "Python": sys.version.split()[0],
        "Platform": sys.platform,
        "LeRobot": ver,
        "target": c.get("version", "0.7.1"),
        "CLI": {name: shutil.which(name) for name in tools},
    }
    if sys.platform.startswith("linux"):
        env_info["ubuntu"] = _probe_linux_ubuntu()
    return env_info


def _select_variants(p, variant_arg, policy_arg):
    variants = p["variants"]
    if variant_arg:
        matched = [v for v in variants if v["variantId"] == variant_arg]
        need(matched, f"变体 {variant_arg} 未在方案中启用")
        return matched
    if policy_arg:
        matched = [v for v in variants if v["policyId"] == policy_arg or v["variantId"] == policy_arg]
        need(matched, f"策略/变体 {policy_arg} 未在方案中启用")
        return matched
    return list(variants)


def edited_outputs(p, op):
    _, target, name = edit_target_info(p,op)
    if op == "split":
        ratios = _parse_split_ratios(p["dataPipeline"]["editOps"].get("splitRatio","0.9,0.1"))
        return [(p["dataset"] + "_" + key, target / key) for key in ratios]
    return [(name,target)]


def restore_video_tasks(p,folder):
    """Some LeRobot converters copy tasks.parquet but omit the per-episode tasks needed for eval splits."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    source,target,_ = edit_target_info(p,"convert_video")
    need(folder.resolve()==target and not folder.is_symlink() and target!=source,
         "只允许处理当前转码新副本")
    original = {}
    for path in sorted((source/"meta/episodes").rglob("*.parquet")):
        for row in parquet_rows(path,pq,["episode_index","length","tasks"]):
            index = row["episode_index"]
            need(index not in original and row["tasks"],"原始回合任务缺失或重复")
            original[index]=(row["length"],row["tasks"])
    pending,seen = [],set()
    for path in sorted((folder/"meta/episodes").rglob("*.parquet")):
        need(path.resolve().is_relative_to(folder.resolve()) and not path.is_symlink(),"回合分片必须位于新副本")
        with pq.ParquetFile(path) as handle:
            data = handle.read()
        tasks = []
        for row in data.select(["episode_index","length"]).to_pylist():
            index = row["episode_index"]
            need(index in original and index not in seen and original[index][0]==row["length"],
                 "转码前后的回合编号或长度不一致，不能恢复标签")
            seen.add(index)
            tasks.append(original[index][1])
        if "tasks" not in data.column_names:
            pending.append((path,data.append_column("tasks",pa.array(tasks,type=pa.list_(pa.string())))))
        else:
            need(data["tasks"].to_pylist()==tasks,"转码后已有的回合标签与原始数据不一致")
    need(seen and seen==set(original),"转码前后的回合无法一一对应")
    for path,data in pending:
        with tempfile.NamedTemporaryFile(dir=path.parent,suffix=".rf-tmp",delete=False) as stream:
            temp=Path(stream.name)
            pq.write_table(data,stream)
        os.replace(temp,path)
    if pending:
        print("已在转码新副本恢复每回合任务",len(seen))


def verify_edits(p, op, cat=None):
    outputs = edited_outputs(p,op)
    for dataset, folder in outputs:
        need(folder.is_dir() and not folder.is_symlink() and (folder/"meta/info.json").is_file(),
             f"上游未生成有效数据目录 {folder}")
        source, target, _ = edit_target_info(p,op)
        copied = folder / SOURCE_CARD
        if copied.is_file():
            parent = source / SOURCE_CARD
            need(folder.resolve().is_relative_to(target) and not copied.is_symlink() and parent.is_file()
                 and sha_file(copied)==sha_file(parent), "新数据副本带有未知来源记录，禁止自动重新登记")
            archive = folder/"robotflow_parent_source.json"
            if archive.exists():
                archive = folder/("robotflow_parent_source_"+sha_file(copied)[:16]+".json")
            need(not archive.exists() and not archive.is_symlink(),"新副本的父数据记录已存在，请核对")
            copied.rename(archive)
        if op == "convert_video":
            restore_video_tasks(p,folder)
        check = dataset_check(dict(p,root=str(folder),dataset=dataset),cat)
        need(check["deep_verified"], f"新数据校验失败 {folder} · " + " / ".join(check["data"]))
        if op == "recompute_stats":
            need((folder/"meta/stats.json").is_file(),"未生成统计文件")
        if op == "convert_video":
            need(check["payload"]["video_files"]>0,"未生成视频文件")
        if check["hardware"]:
            print("新副本的硬件设置需要调整", " / ".join(check["hardware"]))
        print("已验证", dataset, "→", folder, f"（{check['total_episodes']} 回合）")
    print("编辑结果未自动继承真机授权。核对新数据后可用 bind-data 登记。")


SO_RIGS = {"so101","so100","bi_so"}


def device_token(p,cat=None):
    r = robot_for(p,cat)
    teacher = (p["custom"] if r["key"]=="custom" else r).get("teacherParams",{})
    hs = p.get("hardwareSafety") or {}
    safety_sig = {k: hs.get(k) for k in ("holdPositionOnConnect", "disableTorqueOnDisconnect", "maxRelativeTarget", "calibrationIdOverride", "leaderCalibrationIdOverride") if hs.get(k) not in (None, "")}
    body = [contract(p,cat),r.get("teacher"),device_identity(p,True) if r.get("teacher") else "",dict(zip(r["portKeys"],p["leaders"])),teacher,safety_sig]
    return "-".join([p["hardware"],p["deviceId"],p["calibration"],digest_json(body)[:12]])


def missing_identities(p,cat=None,*,robot=True,leader=False):
    r = robot_for(p,cat)
    ids = p.get("physicalIds") or {}
    missing = []
    for prefix,ports,enabled in (("robot", p["ports"],robot), ("teleop", p["leaders"],leader)):
        if not enabled:
            continue
        if not r["portKeys"] and not ids.get(prefix):
            missing.append(prefix)
        for name,value in zip(r["portKeys"], ports):
            key = prefix+"."+name
            # Stable symlinks are allowed only by explicit path, never by a transient tty number.
            stable = (re.fullmatch(r"/dev/serial/by-id/[^/]+",value) and Path(value).name not in (".","..")
                      and p["platform"]=="ubuntu" and r.get("bus")=="serial")
            if not ids.get(key) and not stable:
                missing.append(key)
    return missing


def so_calibration(p, leader=False):
    """Read the selected LeRobot SO files without instantiating a robot or opening a port."""
    need(p["hardware"] in SO_RIGS,"当前适配器未定义 SO 标定目录")
    hf = Path(os.getenv("HF_HOME") or Path(os.getenv("XDG_CACHE_HOME") or "~/.cache")/"huggingface")
    home = Path(os.getenv("HF_LEROBOT_HOME") or hf/"lerobot")
    base = Path(os.getenv("HF_LEROBOT_CALIBRATION") or home/"calibration").expanduser()
    folder = base / ("teleoperators/so_leader" if leader else "robots/so_follower")
    identity = device_identity(p,leader)
    parts = ["_left","_right"] if p["hardware"]=="bi_so" else [""]
    paths = [folder/(identity+suffix+".json") for suffix in parts]
    state = {"files":[str(path) for path in paths],"digest":"","issue":""}
    try:
        hashes = []
        for path in paths:
            need(path.is_file() and not path.is_symlink(),f"未找到独立标定文件 {path.name}")
            data = read_json(path)
            need(data and all(isinstance(x,dict) for x in data.values()), f"标定文件无效 {path.name}")
            hashes.append(sha_file(path))
        state["digest"] = hashes[0] if len(hashes)==1 else digest_json(hashes)
    except (ValueError,OSError) as exc:
        state["issue"] = str(exc)
    return state


def identity_report(p,cat=None):
    r = robot_for(p,cat)
    report = {"hardware":p["hardware"],"device":p["deviceId"],"calibration":p["calibration"],
              "ports":dict(zip(r["portKeys"],p["ports"])),"teacherPorts":dict(zip(r["portKeys"],p["leaders"])),
              "physicalIds":p.get("physicalIds") or {},"confirm_device":device_token(p,cat),
              "missing_ids":missing_identities(p,cat,leader=bool(r.get("teacher"))),
              "calibrationDigest":p.get("calibrationDigest") or ""}
    if p["hardware"] in SO_RIGS:
        report["follower"] = so_calibration(p)
        report["leader"] = so_calibration(p,True)
        report["follower_matches"] = bool(report["follower"]["digest"]) and (
            report["follower"]["digest"]==report["calibrationDigest"].lower())
    return report


def require_confirmation(p,args,cat=None,*,stage=None,leader=False):
    expected = device_token(p,cat)
    need(getattr(args,"confirm_device",None)==expected,
         f"请核对设备、端口、机位、标定、控制单位、工作区和急停，再显式传入 --confirm-device {expected}")
    pending = missing_identities(p,cat,robot=stage!="calibrate-teacher",leader=leader)
    need(not pending, "请核对真实设备，在 physicalIds 补齐序列号或使用稳定的串口 by-id 路径：" + ", ".join(pending))
    if p["hardware"] in SO_RIGS and stage not in ("calibrate-robot","calibrate-teacher"):
        need(p.get("calibrationDigest"), "SO 系列请先用 identity 核对并填写从臂标定摘要")
        if stage!="bind-data":
            calibrated = so_calibration(p)
            need(not calibrated["issue"],calibrated["issue"])
            need(calibrated["digest"]==p["calibrationDigest"].lower(),"从臂标定文件已改变，请重新核对设备与标定")
            if leader:
                control = so_calibration(p,True)
                need(not control["issue"],control["issue"])


def apply_manual_record_flags(p, cmd, *, unlimited=False):
    need(
        p.get("hardware") == "so101",
        f"手动 Home 按键模式 (--manual_episode_control) 仅适用于 SO-101，当前本体 ({p.get('hardware')}) 请切换为「LeRobot 通用多本体按键模式」",
    )
    out = list(cmd)
    if unlimited:
        out = ["--dataset.num_episodes=0" if a.startswith("--dataset.num_episodes=") else a for a in out]
    existing_keys = {a.partition("=")[0] for a in out if a.startswith("--")}
    if "--robot.use_degrees" not in existing_keys:
        out.append("--robot.use_degrees=true")
    if "--teleop.use_degrees" not in existing_keys:
        out.append("--teleop.use_degrees=true")
    if "--manual_episode_control" not in existing_keys:
        out.append("--manual_episode_control=true")
    return no_duplicate_flags(out)


def _atomic_write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    tmp = path.parent / f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp"
    try:
        with tmp.open("x", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def preflight_execution(raw_plan, stage, variant, args, cat=None):
    """Single source of truth for execution authorization, safety gates & pre-checks."""
    p = validate(raw_plan, cat)
    c = catalog_for(p, cat)
    op = getattr(args, "op", None)
    ckpt = getattr(args, "checkpoint", "last")
    episode = getattr(args, "episode", 0)
    manual_record = bool(getattr(args, "manual_episode_control", False))
    unlimited_manual = bool(getattr(args, "unlimited_manual_episodes", False))
    interactive_rollout = bool(getattr(args, "interactive_rollout", False))
    studio_port = getattr(args, "studio_port", None)

    if stage == "rollout" and interactive_rollout:
        p = copy.deepcopy(p)
        p["rollout"]["interactive"] = True

    cmd = argv_for(p, stage, variant, episode=episode, checkpoint=ckpt, op=op, cat=c)
    if stage == "record" and manual_record:
        cmd = apply_manual_record_flags(p, cmd, unlimited=unlimited_manual)
    if stage == "policy-server" and getattr(args, "out", None):
        replaced = False
        new_flag = "--config_path=" + str(Path(args.out) / "policy_server.json")
        for idx, tok in enumerate(cmd):
            if tok.startswith("--config_path="):
                cmd[idx] = new_flag
                replaced = True
                break
        if not replaced:
            cmd.append(new_flag)

    if stage == "policy-server":
        if getattr(args, "execute", False):
            need(False, "policy-server 仅提供命令与配置预览，请在服务端主机核对端口与监听地址后手动启动")
        return {"plan": p, "cat": c, "cmd": cmd, "result": None, "resume_prev": None, "env": None, "executable": None}

    if not getattr(args, "execute", False):
        return {"plan": p, "cat": c, "cmd": cmd, "result": None, "resume_prev": None, "env": None, "executable": None}

    if stage in ("record", "teleop") and p["hardware"] == "lekiwi":
        need(
            False,
            "LeKiwi 为 9 通道机械臂+底盘复合控制，当前单臂遥操适配器尚未集成底盘速度通道；暂禁实时采集/遥操（仍可用于离线规划与外部数据训练）",
        )

    if stage in ("record", "teleop") and studio_port and p["collection"].get("displayData") and p["collection"].get("displayMode") == "foxglove":
        fg_port = p["collection"].get("displayPort") or 8766
        need(
            int(fg_port) != int(studio_port),
            f"Foxglove 可视化端口 ({fg_port}) 与 Studio 服务端口 ({studio_port}) 冲突，请在 02 调优参数中更换 displayPort",
        )

    if stage in MOTION:
        require_confirmation(
            p, args, c, stage=stage,
            leader=(stage == "calibrate-teacher" or any(x.startswith("--teleop.type=") for x in cmd)),
        )

    if stage in ("train", "rollout") and variant and variant["policyId"] == "pi0_fast":
        need(getattr(args, "reviewed_fast", False), "请先审核 FAST 分词器和依赖版本，再决定是否传入 --reviewed-fast")
        if getattr(args, "fast_trust_flag", False):
            cmd.append("--policy.trust_remote_code=true")

    if stage == "train" and p["training"]["resume"]:
        need(output(p, variant).is_dir(), f"开启 resume 时必须存在已有输出目录 ({output(p, variant)})")

    if stage in ("stats", "edit-data"):
        eff_op = "recompute_stats" if stage == "stats" else op
        src, target, _ = edit_target_info(p, eff_op)
        need(not target.exists() and not target.is_symlink(), f"目标副本目录已存在或为符号链接，未修改任何数据: {target}")
        if eff_op != "merge":
            need(src.is_dir() and (src / "meta/info.json").is_file(), "请先提供本地原始数据集")
            info = read_json(src / "meta/info.json")
            need(info.get("codebase_version") == "v3.0", "请先转换为 LeRobot v3.0")
            if eff_op == "delete_episodes":
                total_eps = info.get("total_episodes")
                need(isinstance(total_eps, int) and total_eps >= 1, "原始数据集缺少有效 total_episodes")
                indices = _parse_indices((p.get("dataPipeline") or {}).get("editOps", {}).get("deleteEpisodes"))
                need(max(indices) < total_eps, f"删除回合索引 {max(indices)} 超出范围（总回合数 {total_eps}）")
                need(len(indices) < total_eps, "不能删除全部回合，至少保留 1 个回合")
        elif p["dataPipeline"]["editOps"].get("mergeRoots"):
            for folder in p["dataPipeline"]["editOps"]["mergeRoots"]:
                origin = Path(folder).expanduser().resolve()
                need((origin / "meta/info.json").is_file(), f"合并来源无效 {origin}")
                need(not target.is_relative_to(origin) and not origin.is_relative_to(target), "合并目标与来源重叠")
        if eff_op == "modify_tasks":
            need(not any(f.is_symlink() for f in src.rglob("*")), "原始数据包含链接，请先固定数据文件")

    resume_prev = None
    if stage == "record":
        rec_root = Path(p["root"]).expanduser()
        need(not rec_root.is_symlink(), f"采集目录不可为符号链接: {rec_root}")
        if p["collection"].get("resume"):
            need(rec_root.is_dir() and (rec_root / "meta" / "info.json").is_file(),
                 "开启续采 (--resume=true) 时，目标采集目录必须已存在且包含 meta/info.json")
            prev_check = dataset_check(p, c, deep=True)
            need(not prev_check["data"] and not prev_check["hardware"],
                 "续采前历史数据校验未通过：" + " / ".join(prev_check["data"] + prev_check["hardware"]))
            need(
                not prev_check["source_issue"],
                f"拒绝续采：{prev_check['source_issue']}（如需接续旧数据，请先用 bind-data 显式核验登记来源）",
            )
            resume_prev = {
                "previous_episodes": prev_check.get("total_episodes"),
                "previous_digest": prev_check.get("payload_digest"),
            }
        else:
            need(not rec_root.exists(), "采集目录已存在，请使用新目录或开启续采 (--resume=true)，防止覆盖旧数据")

    result = None
    if stage in ("train", "replay", "viz"):
        result = dataset_check(p, c)
        problems = list(result["data"])
        if stage == "viz":
            need(not problems, " / ".join(problems))
            need(episode < result["total_episodes"], "episode 超出范围")
        elif stage == "replay":
            problems += result["hardware"]
            if result["source_issue"]:
                problems.append(result["source_issue"])
            need(not problems, " / ".join(problems))
            need(episode < result["total_episodes"], "episode 超出范围")
        else:
            problems += result["variants"][variant["variantId"]]
            need(not problems, " / ".join(problems))
            if p["training"]["resume"]:
                validate_resume(p, variant, result, c)
            else:
                need(not output(p, variant).exists() and not output(p, variant).is_symlink(),
                     f"输出目录已存在 ({output(p, variant)})，请修改实验编号或启用 resume")

    if stage == "rollout":
        rv = resolve_variant(p, variant, c)
        if p["rollout"].get("interactive"):
            need(
                rv["strategyType"] in ("base", "sentry"),
                f"交互推理模式 (--interactive=true) 仅支持 base / sentry 策略，当前策略为 {rv['strategyType']}",
            )
        if not rv["isRemote"]:
            check_checkpoint(p, variant, ckpt, c)
        else:
            need(str(ckpt) != "last", "远程部署须指定数字步数 --checkpoint，禁止使用漂移的 last")
            expected = getattr(args, "expected_artifact", None)
            need(expected and clean(expected, "服务端 artifact") == expected,
                 "远程部署须由操作者核对上游服务端标识并传入 --expected-artifact")
            cmd.append("--inference.expected_artifact=" + expected)
        for arg in cmd:
            if arg.startswith("--dataset.root="):
                out_eval = Path(arg.partition("=")[2])
                need(not out_eval.exists() and not out_eval.is_symlink(), f"评测目录已存在 {out_eval}，请更换实验编号或评测目录")

    rt_eff = _effective_runtime(p, variant if stage in ("train", "rollout", "policy-server") else None)
    sub_env = _subprocess_env(rt_eff)
    explicit_py = (rt_eff.get("pythonBin") or "").strip()
    if explicit_py:
        need(Path(explicit_py).is_file(), f"配置的 pythonBin 解释器不存在: {explicit_py}")
    executable = cmd[0] if Path(cmd[0]).is_file() else shutil.which(cmd[0], path=sub_env["PATH"] if sub_env else None)
    need(executable, f"当前环境中未找到 {cmd[0]}。请先激活对应 LeRobot 环境或在 runtime.pythonBin 中指定解释器路径")
    return {
        "plan": p,
        "cat": c,
        "cmd": cmd,
        "result": result,
        "resume_prev": resume_prev,
        "env": sub_env,
        "executable": executable,
        "manual_record": manual_record,
    }


def dispatch(raw_plan, stage, variant, args, cat=None):
    op = getattr(args, "op", None)
    ckpt = getattr(args, "checkpoint", "last")
    prep = preflight_execution(raw_plan, stage, variant, args, cat)
    p, c, cmd = prep["plan"], prep["cat"], prep["cmd"]
    print(show(cmd), flush=True)
    if stage == "policy-server":
        cfg = policy_server_config(p, variant, ckpt, c)
        print("# policy_server.json 预览", json.dumps(cfg, ensure_ascii=False, indent=2), flush=True)
        if getattr(args, "out", None) and not getattr(args, "execute", False):
            need(ckpt != "last", "远程配置导出必须指定实际的 --checkpoint 数字步数")
            check_checkpoint(p, variant, ckpt, c)
            target = Path(args.out) / "policy_server.json"
            write_once(target, cfg)
            print("已导出服务端配置", target, "。请在服务器核对监听地址、模型路径及真实 artifact 标识。")
        return
    if not getattr(args, "execute", False):
        return

    result = prep["result"]
    sub_env = prep["env"]
    executable = prep["executable"]
    if stage == "train" and result and (result["hardware"] or result["source_issue"]):
        print("仅限离线训练，此配置禁止实机部署", " / ".join(result["hardware"] + [result["source_issue"]]))

    if stage == "edit-data" and op == "modify_tasks":
        # Only copy original dataset AFTER confirming upstream CLI exists and pre-checks passed
        src, target, _ = edit_target_info(p, "modify_tasks")
        shutil.copytree(src, target, symlinks=False,
                        ignore=lambda directory, names: [SOURCE_CARD] if Path(directory) == src else [])
    print("准备执行", show(cmd), flush=True)
    if stage == "train":
        return record_training(p, variant, cmd, result, executable, c, env=sub_env)
    proc = subprocess.run([executable, *cmd[1:]], shell=False, check=False, env=sub_env) if sub_env is not None else subprocess.run([executable, *cmd[1:]], shell=False, check=False)
    if proc.returncode != 0 and stage == "edit-data" and op == "modify_tasks":
        src, target, _ = edit_target_info(p, "modify_tasks")
        print(f"提示：原始数据集 {src} 未被改动；失败的隔离副本位于 {target}，排查后可手动清理。", file=sys.stderr)
    need(proc.returncode == 0, f"上游 CLI 退出码为 {proc.returncode}，没有继续下一步")

    if stage in ("stats", "edit-data"):
        verify_edits(p, "recompute_stats" if stage == "stats" else op, c)
    if stage == "record":
        recorded = dataset_check(p, c)
        need(not recorded["data"] and not recorded["hardware"],
             "上游采集完成，但数据或设备未通过核验：" + " / ".join(recorded["data"] + recorded["hardware"]))
        if p["collection"].get("resume"):
            card_path = Path(p["root"]).expanduser() / SOURCE_CARD
            prev_card = read_json(card_path) if card_path.is_file() else {}
            history = list(prev_card.get("resume_history") or [])
            if prep["resume_prev"]:
                history.append(prep["resume_prev"])
            new_card = {
                "format": 1,
                "origin": "record_resumed",
                "dataset": p["dataset"],
                "binding": contract(p, c),
                "meta_digest": recorded["meta_digest"],
                "payload_digest": recorded["payload_digest"],
                "resume_history": history,
            }
            _atomic_write_json(card_path, new_card)
            print("续采数据已验证，并原子更新来源记录", SOURCE_CARD)
        else:
            bind_dataset(p, recorded, c, origin="record")
            print("采集数据已验证，并保存来源记录", SOURCE_CARD)


def main(argv=None):
    all_stages = ["plan", "identity", "doctor", "ubuntu-setup", "check", "bind-data", "verify", "stats", "edit-data", "policy-server", *STAGES]
    parser = argparse.ArgumentParser(description="RobotFlow v2.2 · 只在明确指定 --execute 时调用 LeRobot")
    parser.add_argument("stage", choices=all_stages, default="plan", nargs="?")
    parser.add_argument("--config", type=Path, help="工作台导出的 JSON 实验方案（支持 v1 与 v2）")
    parser.add_argument("--registry", type=Path, help="可选：外部自定义硬件/模型/优化扩展注册表 JSON")
    parser.add_argument("--variant", help="单个模型变体标识，如 pi05_vanilla、pi05_rtc_trained")
    parser.add_argument("--policy", help="兼容参数：按策略标识匹配（当仅存在唯一变体时）")
    parser.add_argument("--checkpoint", default="last", help="rollout / policy-server 指定检查点步数（如 10000 或 last）")
    parser.add_argument("--op", choices=sorted(EDIT_OPS), help="edit-data 操作类型")
    parser.add_argument("--out", type=Path, help="ubuntu-setup 脚本或 policy-server 配置的输出目录")
    parser.add_argument("--all", action="store_true", help="按配置顺序逐个训练所有已选变体，遇到错误即停止")
    parser.add_argument("--episode", type=int, default=0)
    parser.add_argument("--execute", action="store_true", help="实际调用所选步骤，不自动衔接到下一步")
    parser.add_argument("--confirm-device", help="核对 identity 报告中的端口、设备和标定后填写本方案确认码")
    parser.add_argument("--reviewed-fast", action="store_true", help="已审核并接受 FAST 分词器代码")
    parser.add_argument("--fast-trust-flag", action="store_true", help="仅给要求显式 trust_remote_code 的新版 FAST 传递授权")
    parser.add_argument("--metadata-only",action="store_true",help="check 仅预览元数据，不做训练或部署授权")
    parser.add_argument("--task-index",type=int,help="使用多任务池中的第 N 条指令，序号从 0 开始")
    parser.add_argument("--expected-artifact", help="上游服务器实际报告的模型及处理器身份标识")
    parser.add_argument("--manual-episode-control", action="store_true", help="SO-101 手动 Home 与回合按键控制")
    parser.add_argument("--unlimited-manual-episodes", action="store_true", help="SO-101 手动模式下不限回合数")
    parser.add_argument("--interactive-rollout", action="store_true", help="强制以交互模式启动真机推理 (/start 启动)")
    parser.add_argument("--studio-port", type=int, help="可选：调用方 Studio 监听端口，用于检查 Foxglove 端口冲突")
    a = parser.parse_args(argv)

    ext_reg = read_json(a.registry) if a.registry else None
    base_cat = merge_catalog(CAT, ext_reg) if ext_reg else CAT

    if a.stage == "doctor":
        print(json.dumps(get_env(base_cat), indent=2, ensure_ascii=False))
        return 0

    raw = read_json(a.config) if a.config else BUNDLE.get("plan") or read_json(HERE / "example.json")
    p = validate(raw, base_cat)
    c = catalog_for(p, base_cat)
    need(a.episode >= 0, "episode 不能为负数")
    need(a.out is None or a.stage in ("ubuntu-setup","policy-server"),"--out 仅适用于 ubuntu-setup / policy-server")
    need(not a.metadata_only or a.stage=="check", "--metadata-only 仅对 check 有效")
    if a.task_index is not None:
        p["task"] = resolved_task(p,a.task_index)
    if a.stage == "identity":
        need(not a.execute, "identity 是只读检查")
        report = identity_report(p,c)
        print(json.dumps(report,ensure_ascii=False,indent=2))
        print("物理编号由操作员申报，请逐一核对标签与接线。此步骤没有连接设备。")
        return 0
    if a.stage == "bind-data":
        result=dataset_check(p,c)
        need(not result["data"] and not result["hardware"], " / ".join(result["data"]+result["hardware"]))
        print("准备登记现有数据，请由采集人员核对真实设备及标定",p["dataset"],p["hardware"],p["deviceId"],p["calibration"])
        print("内容摘要",result["payload_digest"])
        if not a.execute:
            print("仅预览。确认来源后使用 --execute 和 --confirm-device，不连接设备。")
            return 0
        require_confirmation(p,a,c,stage="bind-data")
        bind_dataset(p,result,c,origin="operator_verified")
        print("已登记人工核验的来源", SOURCE_CARD)
        return 0
    if a.stage == "verify":
        selected = _select_variants(p,a.variant,a.policy)
        need(len(selected)==1,"请用 --variant 指定一个变体")
        checked = check_checkpoint(p,selected[0],a.checkpoint,c)
        print("检查点和数据来源已核对",checked,"。离线检查不代表真机已验收。")
        return 0

    if a.stage == "ubuntu-setup":
        if a.out:
            written = write_ubuntu_setup(p, a.out, c)
            print("已生成 Ubuntu 适配脚本与规则（LF 换行）:")
            for fp in written:
                print(" -", fp)
        else:
            bundle = ubuntu_setup_bundle(p, c)
            print("# 所需 LeRobot extras:", ",".join(bundle["extras"]))
            for fname, content in bundle["files"].items():
                print(f"\n===== {fname} =====\n{content}")
        return 0

    if a.stage == "check":
        result = dataset_check(p, c, deep=not a.metadata_only)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        has_err = bool(result["data"] or result["hardware"] or any(result["variants"].values()))
        return 2 if has_err else 0

    if a.stage == "plan":
        need(not a.execute, "plan 只负责预览，不能启动设备")
        print("设备核对码",device_token(p,c),"。请用 identity 核对标定文件和端口。")
        for stage in STAGES:
            if stage in ("calibrate-teacher", "record", "teleop") and not robot_for(p, c)["teacher"]:
                print(stage, "未配置遥操插件，跳过")
                continue
            if stage in ("train", "rollout"):
                for v in p["variants"]:
                    print(f"{stage}[{v['variantId']}]", show(argv_for(p, stage, v, a.episode, a.checkpoint, cat=c)))
            else:
                print(stage, show(argv_for(p, stage, None, a.episode, a.checkpoint, cat=c)))
        for v in p["variants"]:
            if resolve_variant(p, v, c)["isRemote"]:
                print(f"policy-server[{v['variantId']}]", show(argv_for(p, "policy-server", v, checkpoint=a.checkpoint, cat=c)))
        return 0

    need(not (a.all and (a.stage != "train" or a.variant or a.policy)), "--all 仅用于 train，且不能同时指定单个变体或策略")

    if a.stage in ("train", "rollout", "policy-server"):
        selected = _select_variants(p, a.variant, a.policy)
        if a.stage in ("rollout", "policy-server") or (a.execute and not a.all):
            need(len(selected) == 1, "存在多个变体，请使用 --variant 指定单个变体；批量训练可显式指定 train --all")
        if a.all and a.execute:
            result = dataset_check(p, c)
            for v in selected:
                issues = result["data"] + result["variants"][v["variantId"]]
                need(not issues, v["variantId"] + " / " + " / ".join(issues))
                if p["training"]["resume"]:
                    validate_resume(p,v,result,c)
                else:
                    need(not output(p, v).exists(), f"输出目录已存在 ({output(p, v)})，请修改实验编号")
                need(v["policyId"] != "pi0_fast" or a.reviewed_fast, "批量任务中包含尚未审核的 FAST 分词器")
    else:
        need(not a.variant and not a.policy, "此步骤不使用变体或策略参数")
        selected = [None]

    if not a.execute:
        print("仅预览，不连接设备，不启动训练。")
    for v in selected:
        dispatch(p, a.stage, v, a, c)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, json.JSONDecodeError) as error:
        print("RobotFlow 已停止 ·", error, file=sys.stderr)
        raise SystemExit(2)
