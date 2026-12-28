#!/usr/bin/env python3
"""RobotFlow v3 · Zero-dependency local Studio Web Server (HTTP + PTY + SSE).

Strictly binds to 127.0.0.1 by default with per-launch session token authentication,
Host/Origin enforcement, single-authority execution via robotflow.py, immutable
per-session PTY ownership, V4L2 camera reservation locks, and strict RFC 8259 JSON.
"""
import argparse
import codecs
import errno
import hmac
import json
import math
import os
import queue
import re
import secrets
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

try:
    import pty
    import termios
except ImportError:
    pty = termios = None

HAS_PTY = (pty is not None and termios is not None and hasattr(os, "killpg"))
PTY_UNAVAILABLE = "当前操作系统不支持 POSIX PTY 交互会话；Live Studio 实机控制与交互训练请在 Linux/Ubuntu 运行，Windows 下仍可使用离线单文件工作台、CLI 预览与非 PTY 接口。"

SRC_DIR = Path(__file__).resolve().parent
ROOT_DIR = SRC_DIR.parent
LOG_DIR = ROOT_DIR / "studio_logs"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import robotflow as rf  # noqa: E402

STUDIO_VERSION = "3.0.1"

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
TRAIN_LOG_RE = re.compile(
    r"step:(?P<step>[0-9.]+[KkMm]?)\s+.*?epch:(?P<epch>[0-9.]+)\s+loss:(?P<loss>[0-9.eE+-]+)"
    r"(?:\s+grdn:(?P<grdn>[0-9.eE+-]+))?(?:\s+lr:(?P<lr>[0-9.eE+-]+))?"
    r"(?:.*?step_s:(?P<step_s>[0-9.]+))?(?:.*?mem_gb:(?P<mem_gb>[0-9.]+))?"
)
MANUAL_REC_START_RE = re.compile(r"\[C\]\s*开始录制第\s*(\d+)\s*条")
STD_REC_START_RE = re.compile(r"\bRecording episode\s+(\d+)\b", re.I)
MANUAL_SAVED_RE = re.compile(r"\[S\]\s*保存完成。数据集共\s*(\d+)\s*条")
STD_SAVED_RE = re.compile(r"\bSaved episode\s+(\d+)\b", re.I)
ROLLOUT_TASK_CHANGED_RE = re.compile(r"Task:\s*.+?\s*→\s*['\"]?(.+?)['\"]?\s*\(applies", re.I)
ROLLOUT_RUNNING_TASK_RE = re.compile(r"Rollout running\s*—\s*task\s+['\"]?(.+?)['\"]?\.", re.I)

CAMERA_BUSY_STAGES = frozenset({"record", "teleop", "rollout", "find-cameras"})
INTERACTIVE_RAW_STAGES = frozenset({"calibrate-robot", "calibrate-teacher", "record", "rollout"})
ALLOWED_EXEC_STAGES = frozenset({
    "record",
    "teleop",
    "calibrate-robot",
    "calibrate-teacher",
    "replay",
    "viz",
    "train",
    "rollout",
    "check",
    "edit-data",
    "stats",
})

RECORD_MANUAL_KEYS = {
    "set_home": b"h",
    "return_home": b"b",
    "follow": b"t",
    "start_record": b"c",
    "save_return": b"s",
    "discard": b"a",
    "hold": b"\x1b",
    "quit": b"q",
}
# Single-byte terminal equivalents accepted by LeRobot TerminalKeyListener (immune to ESC-seq splitting)
RECORD_STANDARD_KEYS = {
    "save_next": b"n",
    "discard_rerecord": b"r",
    "stop_quit": b"q",
}
# Matches installed LeRobot rollout/interactive.py exact command table
ROLLOUT_COMMANDS = {
    "start": b"/start\n",
    "reset": b"/reset\n",
    "stop": b"/stop\n",
}

CSP_HEADER = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "img-src data: blob: 'self'; connect-src 'self'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)
MAX_INTERACTIVE_BYTES = 4096
MAX_LOG_BYTES = 50 * 1024 * 1024


def _parse_step_num(raw: str) -> int:
    s = raw.strip()
    mult = 1
    if s.endswith(("K", "k")):
        mult = 1000
        s = s[:-1]
    elif s.endswith(("M", "m")):
        mult = 1_000_000
        s = s[:-1]
    val = float(s) * mult
    if not math.isfinite(val) or val < 0:
        raise ValueError(f"非法步数: {raw}")
    return int(round(val))


def _parse_train_metric_line(clean: str) -> tuple[dict | None, bool]:
    """Safely parse one training metric line; returns (point, matched_but_invalid)."""
    m = TRAIN_LOG_RE.search(clean)
    if not m:
        return None, False
    try:
        step = _parse_step_num(m.group("step"))
        epch = float(m.group("epch"))
        loss = float(m.group("loss"))
        if not (math.isfinite(epch) and math.isfinite(loss)):
            return None, True
        pt: dict = {"step": step, "epch": epch, "loss": loss}
        for key in ("grdn", "lr", "step_s", "mem_gb"):
            raw = m.group(key)
            if raw:
                val = float(raw)
                if not math.isfinite(val):
                    return None, True
                pt[key] = val
        return pt, False
    except (ValueError, OverflowError):
        return None, True


def _signal_process_group(proc: subprocess.Popen | None, pgid: int | None, *, force: bool = False) -> str:
    """Signal the session's recorded process group (POSIX) or process (Windows) without PGID re-query."""
    has_pg = hasattr(os, "killpg")
    sig = getattr(signal, "SIGKILL", signal.SIGTERM) if force else signal.SIGINT
    if proc is None:
        return sig.name if has_pg else "SIGTERM"
    if has_pg:
        target_pgid = pgid if pgid is not None else proc.pid
        try:
            os.killpg(target_pgid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        return sig.name
    try:
        if force:
            proc.kill()
        else:
            proc.terminate()
    except OSError:
        pass
    return "SIGTERM"


def _terminate_and_reap(proc: subprocess.Popen | None, pgid: int | None, *, force: bool = False, wait_timeout: float = 2.0) -> tuple[bool, int]:
    """Terminate the entire process group with escalation and wait boundedly for the direct child."""
    if proc is None:
        return True, 0
    rc = proc.poll()
    if rc is not None:
        # Ensure any straggler siblings in the recorded process group are also stopped on POSIX.
        if hasattr(os, "killpg") and pgid is not None:
            try:
                os.killpg(pgid, getattr(signal, "SIGKILL", signal.SIGTERM) if force else signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        return True, rc
    _signal_process_group(proc, pgid, force=force)
    try:
        return True, proc.wait(timeout=wait_timeout)
    except subprocess.TimeoutExpired:
        pass
    if not force:
        if hasattr(os, "killpg") and pgid is not None:
            try:
                os.killpg(pgid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        else:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            return True, proc.wait(timeout=min(wait_timeout, 2.0))
        except subprocess.TimeoutExpired:
            pass
    _signal_process_group(proc, pgid, force=True)
    try:
        return True, proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        return False, -1


def _strip_ansi(line: str) -> str:
    return ANSI_RE.sub("", line).replace("\r", "")


def _discover_env_pythons(*preferred_env_names: str) -> tuple[str, ...]:
    """Discover local conda/venv Python interpreters dynamically without hardcoding user paths."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(p: Path):
        s = str(p)
        if s not in seen and p.is_file():
            seen.add(s)
            found.append(s)

    env_py = (os.environ.get("ROBOTFLOW_PYTHON") or "").strip()
    if env_py:
        _add(Path(env_py).expanduser())
    conda_prefix = (os.environ.get("CONDA_PREFIX") or "").strip()
    if conda_prefix:
        _add(Path(conda_prefix) / "bin" / "python")
    virtual_env = (os.environ.get("VIRTUAL_ENV") or "").strip()
    if virtual_env:
        _add(Path(virtual_env) / "bin" / "python")

    home = Path.home()
    roots = [
        home / "miniconda3" / "envs",
        home / "anaconda3" / "envs",
        home / "mambaforge" / "envs",
        home / "miniforge3" / "envs",
    ]
    extra_dirs = [d.strip() for d in (os.environ.get("ROBOTFLOW_ENV_DIRS") or "").split(os.pathsep) if d.strip()]
    roots.extend(Path(d).expanduser() for d in extra_dirs)

    for name in preferred_env_names:
        for base in roots:
            _add(base / name / "bin" / "python")
    for base in roots:
        if base.is_dir():
            for child in sorted(base.iterdir()):
                if child.is_dir():
                    _add(child / "bin" / "python")
    return tuple(found)


def _pick_python(preferred: str = "", fallbacks=()) -> str:
    """Resolve Python interpreter. Rejects an explicitly configured non-existent path."""
    pref = (preferred or "").strip()
    if pref:
        p = Path(pref).expanduser()
        if not p.is_file():
            raise ValueError(f"显式配置的 pythonBin 解释器不存在: {pref}")
        return str(p)
    for c in (*fallbacks, sys.executable):
        if c and Path(c).is_file():
            return c
    return sys.executable


def inspect_dataset_dir(dataset_root: str) -> dict:
    raw = Path(dataset_root).expanduser()
    is_sym = raw.is_symlink()
    root = raw.resolve()
    info_path = root / "meta" / "info.json"
    if not raw.exists() and not is_sym:
        return {"exists": False, "path": str(root), "has_info": False, "is_symlink": False}
    out = {
        "exists": True,
        "path": str(root),
        "is_symlink": is_sym,
        "has_info": info_path.is_file(),
        "has_source_card": (root / rf.SOURCE_CARD).is_file(),
    }
    if info_path.is_file():
        try:
            info = json.loads(info_path.read_text(encoding="utf-8"))
            out.update({
                "codebase_version": info.get("codebase_version"),
                "robot_type": info.get("robot_type"),
                "fps": info.get("fps"),
                "total_episodes": info.get("total_episodes"),
                "total_frames": info.get("total_frames"),
                "total_tasks": info.get("total_tasks"),
                "cameras": sorted(
                    k.removeprefix("observation.images.")
                    for k in (info.get("features") or {})
                    if k.startswith("observation.images.")
                ),
            })
        except Exception as exc:
            out["info_error"] = str(exc)
    total_bytes = 0
    file_count = 0
    try:
        for f in root.rglob("*"):
            if f.is_file():
                file_count += 1
                total_bytes += f.stat().st_size
                if file_count > 50000:
                    break
    except OSError:
        pass
    out["size_mb"] = round(total_bytes / (1024 * 1024), 1)
    return out


def query_gpu() -> dict:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return {"available": False, "gpus": []}
    try:
        res = subprocess.run(
            [
                smi,
                "--query-gpu=index,name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if res.returncode != 0:
            return {"available": False, "gpus": []}
        gpus = []
        for row in res.stdout.strip().splitlines():
            parts = [p.strip() for p in row.split(",")]
            if len(parts) < 7:
                continue

            def _f(v):
                try:
                    val = float(v)
                    return val if val == val else None
                except ValueError:
                    return None

            gpus.append({
                "index": int(parts[0]),
                "name": parts[1],
                "mem_used_mib": _f(parts[2]),
                "mem_total_mib": _f(parts[3]),
                "util_pct": _f(parts[4]),
                "temp_c": _f(parts[5]),
                "power_w": _f(parts[6]),
            })
        return {"available": bool(gpus), "gpus": gpus}
    except Exception as exc:
        return {"available": False, "gpus": [], "error": str(exc)}


def scan_hardware() -> dict:
    def _list_links(folder: Path):
        if not folder.is_dir():
            return []
        items = []
        for entry in sorted(folder.iterdir()):
            try:
                target = str(entry.resolve())
            except OSError:
                target = ""
            items.append({"path": str(entry), "name": entry.name, "target": target})
        return items

    serial_by_id = _list_links(Path("/dev/serial/by-id"))
    v4l_by_path = [x for x in _list_links(Path("/dev/v4l/by-path")) if "video-index0" in x["name"]]
    v4l_by_id = [x for x in _list_links(Path("/dev/v4l/by-id")) if "video-index0" in x["name"]]
    raw_videos = sorted(str(p) for p in Path("/dev").glob("video[0-9]*")) if Path("/dev").is_dir() else []

    can_ifaces = []
    net_dir = Path("/sys/class/net")
    if net_dir.is_dir():
        for iface in sorted(net_dir.iterdir()):
            tfile = iface / "type"
            try:
                if tfile.is_file() and tfile.read_text().strip() == "280":
                    oper = (iface / "operstate").read_text().strip() if (iface / "operstate").is_file() else "unknown"
                    can_ifaces.append({"name": iface.name, "state": oper})
            except OSError:
                continue

    return {
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "serial_by_id": serial_by_id,
        "cameras_by_path": v4l_by_path,
        "cameras_by_id": v4l_by_id,
        "raw_videos": raw_videos,
        "can_interfaces": can_ifaces,
        "gpu": query_gpu(),
    }


def parse_train_log_file(log_path: Path, max_points: int = 500) -> dict:
    if not isinstance(max_points, int) or isinstance(max_points, bool) or max_points < 1:
        raise ValueError(f"max_points 必须为正整数，收到 {max_points}")
    p = Path(log_path).expanduser().resolve()
    if not p.is_file():
        raise ValueError(f"日志文件不存在: {p}")
    with p.open("rb") as log_file:
        if os.fstat(log_file.fileno()).st_size > MAX_LOG_BYTES:
            raise ValueError("日志文件过大（超过 50 MiB），请截断后重试")
        data = log_file.read(MAX_LOG_BYTES + 1)
    if len(data) > MAX_LOG_BYTES:
        raise ValueError("日志文件过大（超过 50 MiB），请截断后重试")
    points = []
    invalid_lines = 0
    for line in data.decode("utf-8", errors="replace").splitlines():
        pt, bad = _parse_train_metric_line(_strip_ansi(line))
        if bad:
            invalid_lines += 1
        elif pt is not None:
            points.append(pt)
    orig = len(points)
    if orig > max_points:
        if max_points == 1:
            points = [points[-1]]
        else:
            points = [points[round(i * (orig - 1) / (max_points - 1))] for i in range(max_points)]
    return {"log_path": str(p), "original_count": orig, "invalid_lines": invalid_lines, "points": points}


class CameraReservation:
    """Exclusive server-side reservation preventing V4L2 races between snapshots and live sessions."""

    def __init__(self):
        self._lock = threading.Lock()
        self._session_owner: str | None = None
        self._snapshot_count: int = 0

    def acquire_snapshot(self) -> None:
        with self._lock:
            if self._session_owner is not None:
                raise RuntimeError("当前采集/遥操/推理会话正在占用相机，请通过 Rerun/Foxglove 查看实时画面")
            if self._snapshot_count > 0:
                raise RuntimeError("另一路相机预检快照正在抓取中，请稍候重试")
            self._snapshot_count += 1

    def release_snapshot(self) -> None:
        with self._lock:
            self._snapshot_count = max(0, self._snapshot_count - 1)

    def acquire_session(self, session_id: str) -> None:
        with self._lock:
            if self._snapshot_count > 0:
                raise RuntimeError("相机预检快照正在释放中，请 1 秒后重试启动")
            if self._session_owner is not None and self._session_owner != session_id:
                raise RuntimeError("已有会话占用相机资源")
            self._session_owner = session_id

    def release_session(self, session_id: str) -> None:
        with self._lock:
            if self._session_owner == session_id:
                self._session_owner = None


def capture_camera_snapshot(
    device: str,
    *,
    camera_type: str = "opencv",
    python_bin: str = "",
    width: int = 640,
    height: int = 480,
    fps: int | None = None,
    fourcc: str = "",
) -> bytes:
    if camera_type != "opencv":
        raise ValueError(
            f"网页快速快照当前仅支持 OpenCV/V4L2 相机（检测到 {camera_type}）；RealSense/自定义相机请通过遥操或采集 Rerun 预览画面"
        )
    py = _pick_python(python_bin, _discover_env_pythons("soarm", "lerobot"))
    helper = (
        "import sys, cv2\n"
        "dev = int(sys.argv[1]) if sys.argv[1].isdigit() else sys.argv[1]\n"
        "w, h, fps_s, fc = int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5]\n"
        "cap = cv2.VideoCapture(dev, cv2.CAP_V4L2) if sys.platform.startswith('linux') else cv2.VideoCapture(dev)\n"
        "if not cap.isOpened():\n"
        "    cap = cv2.VideoCapture(dev)\n"
        "if not cap.isOpened():\n"
        "    sys.stderr.write('Cannot open camera: ' + str(dev))\n"
        "    sys.exit(2)\n"
        "try:\n"
        "    if fc and len(fc) == 4:\n"
        "        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fc))\n"
        "    cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)\n"
        "    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)\n"
        "    if fps_s:\n"
        "        cap.set(cv2.CAP_PROP_FPS, float(fps_s))\n"
        "    ok, frame = False, None\n"
        "    for _ in range(4):\n"
        "        ok, frame = cap.read()\n"
        "    if not ok or frame is None:\n"
        "        sys.stderr.write('Camera returned empty frame')\n"
        "        sys.exit(3)\n"
        "    ok, buf = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])\n"
        "    if not ok:\n"
        "        sys.stderr.write('JPEG encode failed')\n"
        "        sys.exit(4)\n"
        "    sys.stdout.buffer.write(buf.tobytes())\n"
        "finally:\n"
        "    cap.release()\n"
    )
    res = subprocess.run(
        [py, "-c", helper, str(device), str(int(width)), str(int(height)), str(int(fps)) if fps else "", str(fourcc or "")],
        capture_output=True,
        timeout=8,
        check=False,
    )
    if res.returncode != 0 or not res.stdout:
        msg = res.stderr.decode("utf-8", errors="replace").strip() or f"Camera snapshot failed (rc={res.returncode})"
        raise RuntimeError(msg)
    return res.stdout


class Session:
    """Immutable-identity container owning one PTY subprocess, log file, temp files, and state."""

    def __init__(
        self,
        *,
        session_id: str,
        stage: str,
        mode: str,
        variant_id: str,
        cmd: list[str],
        log_file: Path,
        tmp_files: list[Path],
        deployed_snapshot: dict | None = None,
        uses_camera: bool = False,
    ):
        self.session_id = session_id
        self.stage = stage
        self.mode = mode
        self.variant_id = variant_id
        self.cmd = list(cmd)
        self.log_file = log_file
        self.tmp_files = list(tmp_files)
        self.deployed_snapshot = dict(deployed_snapshot) if deployed_snapshot else None
        self.uses_camera = uses_camera

        self.lifecycle = "STARTING"  # STARTING | RUNNING | STOPPING | FINISHED | FAULT
        self.proc: subprocess.Popen | None = None
        self.pgid: int | None = None
        self._fd_lock = threading.Lock()
        self._input_closed: bool = False
        self.master_fd: int | None = None
        self.fault_reason: str = ""
        self.started_at = time.time()
        self.ended_at: float | None = None
        self.returncode: int | None = None
        self.lines: deque[dict] = deque(maxlen=500)
        self.metrics: list[dict] = []
        self.ep_durations: list[float] = []
        self.seq: int = 0
        self.reader_done = threading.Event()
        self.last_state_push = 0.0

        self.record_state: dict = {
            "status": "running" if stage == "record" else "idle",
            "episodeIndex": None,
            "episodeOrdinal": 0,
            "savedCount": 0,
            "discardedCount": 0,
            "homeSet": False,
            "keyboardBackend": "terminal" if mode == "manual" else "unknown",
            "episodeStartedAt": None,
            "avgEpisodeS": None,
            "manual": mode == "manual",
        }
        self.rollout_state: dict = {
            "status": "loading" if stage == "rollout" else "idle",
            "ready": False,
            "appliedTask": (deployed_snapshot or {}).get("task", ""),
            "completedSegments": 0,
        }

    def snapshot(self) -> dict:
        running = self.lifecycle in ("STARTING", "RUNNING", "STOPPING", "FAULT")
        now = time.time()
        elapsed = round((now if running else (self.ended_at or now)) - self.started_at, 1)
        rec = dict(self.record_state)
        if running and self.stage == "record" and rec.get("status") == "recording" and rec.get("episodeStartedAt"):
            rec["episodeElapsedS"] = round(max(0.0, now - rec["episodeStartedAt"]), 1)
        else:
            rec["episodeElapsedS"] = 0.0
        return {
            "sessionId": self.session_id,
            "lifecycle": self.lifecycle,
            "running": running,
            "faultReason": self.fault_reason,
            "pid": self.proc.pid if self.proc else None,
            "stage": self.stage,
            "mode": self.mode,
            "variantId": self.variant_id,
            "cmd": self.cmd,
            "logFile": str(self.log_file),
            "startedAt": self.started_at,
            "elapsedS": elapsed,
            "returncode": self.returncode,
            "seq": self.seq,
            "recordState": rec,
            "rolloutState": dict(self.rollout_state),
            "deployedSnapshot": dict(self.deployed_snapshot) if self.deployed_snapshot else None,
            "metrics": self.metrics[-300:],
            "tail": list(self.lines)[-120:],
        }


class SessionManager:
    """Manages one active Session at a time with strict per-session ownership and SSE resync."""

    def __init__(self, log_dir: Path = LOG_DIR, camera_res: CameraReservation | None = None):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.camera_res = camera_res or CameraReservation()
        self._lock = threading.Lock()
        self._current: Session | None = None
        self._subscribers: set[queue.Queue] = set()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=256)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def _broadcast(self, event: str, payload: dict) -> None:
        msg = (event, payload)
        with self._lock:
            subs = list(self._subscribers)
        overflowed = []
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                # Drain and send explicit resync sentinel so slow SSE client closes & reconnects cleanly
                while True:
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        break
                try:
                    q.put_nowait(("resync", {"reason": "overflow"}))
                except queue.Full:
                    pass
                overflowed.append(q)
        if overflowed:
            with self._lock:
                for q in overflowed:
                    self._subscribers.discard(q)

    def snapshot(self) -> dict:
        with self._lock:
            if self._current is None:
                return {
                    "sessionId": "",
                    "lifecycle": "IDLE",
                    "running": False,
                    "pid": None,
                    "stage": "",
                    "mode": "",
                    "variantId": "",
                    "cmd": [],
                    "logFile": "",
                    "startedAt": None,
                    "elapsedS": 0.0,
                    "returncode": None,
                    "seq": 0,
                    "recordState": {
                        "status": "idle",
                        "episodeIndex": None,
                        "episodeOrdinal": 0,
                        "savedCount": 0,
                        "discardedCount": 0,
                        "homeSet": False,
                        "keyboardBackend": "unknown",
                        "episodeElapsedS": 0.0,
                        "avgEpisodeS": None,
                        "manual": False,
                    },
                    "rolloutState": {"status": "idle", "ready": False, "appliedTask": "", "completedSegments": 0},
                    "deployedSnapshot": None,
                    "metrics": [],
                    "tail": [],
                }
            return self._current.snapshot()

    def start_command(
        self,
        cmd: list[str],
        *,
        stage: str,
        mode: str = "standard",
        variant_id: str = "",
        env: dict | None = None,
        tmp_files: list[Path] | None = None,
        deployed_snapshot: dict | None = None,
    ) -> dict:
        session_id = uuid.uuid4().hex[:12]
        uses_camera = stage in CAMERA_BUSY_STAGES
        owned_tmps = list(tmp_files or [])
        camera_acquired = False
        log_handle = None
        master_fd = None
        slave_fd = None
        proc = None
        pgid = None

        try:
            if not HAS_PTY:
                raise RuntimeError(PTY_UNAVAILABLE)

            # Reserve session slot atomically; wait briefly if previous reader is finishing teardown
            prev_event = None
            with self._lock:
                cur = self._current
                if cur is not None and cur.lifecycle != "FINISHED":
                    if cur.lifecycle == "FAULT":
                        raise RuntimeError(f"上一会话 ({cur.stage}, session={cur.session_id}) 处于故障未退出状态，请先强停确认设备释放")
                    if cur.proc is not None and cur.proc.poll() is None:
                        raise RuntimeError(f"当前已有正在运行的任务 ({cur.stage}, session={cur.session_id})，请先停止后再启动新任务")
                    prev_event = cur.reader_done
            if prev_event is not None:
                if not prev_event.wait(timeout=3.0):
                    raise RuntimeError("上一会话清理尚未结束，请稍后重试")

            if uses_camera:
                self.camera_res.acquire_session(session_id)
                camera_acquired = True

            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            safe_stage = re.sub(r"[^a-zA-Z0-9_-]", "_", stage or "task")
            log_path = self.log_dir / f"{safe_stage}_{stamp}_{session_id}.log"

            log_handle = log_path.open("x", encoding="utf-8", buffering=1)
            log_handle.write(f"# RobotFlow v3 Studio Session | id={session_id} | stage={stage} | started={datetime.now().isoformat()}\n")
            log_handle.write(f"# cmd: {rf.show(cmd)}\n")

            master_fd, slave_fd = pty.openpty()
            if hasattr(os, "set_blocking"):
                os.set_blocking(master_fd, False)
            try:
                attrs = termios.tcgetattr(slave_fd)
                termios.tcsetattr(slave_fd, termios.TCSANOW, attrs)
            except termios.error:
                pass

            run_env = (env or os.environ).copy()
            run_env.setdefault("PYTHONUNBUFFERED", "1")
            run_env.setdefault("TERM", "xterm-256color")

            with self._lock:
                if self._current is not None and self._current.lifecycle != "FINISHED":
                    raise RuntimeError("并发启动冲突：已有任务正在运行")
                sess = Session(
                    session_id=session_id,
                    stage=stage,
                    mode=mode,
                    variant_id=variant_id,
                    cmd=cmd,
                    log_file=log_path,
                    tmp_files=owned_tmps,
                    deployed_snapshot=deployed_snapshot,
                    uses_camera=uses_camera,
                )
                proc = subprocess.Popen(
                    cmd,
                    stdin=slave_fd,
                    stdout=slave_fd,
                    stderr=slave_fd,
                    env=run_env,
                    start_new_session=True,
                    close_fds=True,
                )
                pgid = proc.pid
                sess.proc = proc
                sess.pgid = pgid
                sess.master_fd = master_fd
                sess.lifecycle = "RUNNING"

                # Transfer ownership before os.close so a failed close is never retried on a reused fd.
                slave_to_close, slave_fd = slave_fd, None
                os.close(slave_to_close)

                threading.Thread(
                    target=self._reader_loop,
                    args=(sess, master_fd, log_handle),
                    daemon=True,
                ).start()
                # Publish only after the reader owns the fd, log handle, and temp files.
                master_fd = None
                log_handle = None
                owned_tmps = []
                camera_acquired = False
                self._current = sess
        except Exception:
            if proc is not None:
                _terminate_and_reap(proc, pgid, force=True, wait_timeout=2.0)
            if slave_fd is not None:
                fd_to_close, slave_fd = slave_fd, None
                try:
                    os.close(fd_to_close)
                except OSError:
                    pass
            if master_fd is not None:
                fd_to_close, master_fd = master_fd, None
                try:
                    os.close(fd_to_close)
                except OSError:
                    pass
            if log_handle is not None:
                try:
                    log_handle.close()
                except OSError:
                    pass
            for tf in owned_tmps:
                try:
                    tf.unlink(missing_ok=True)
                except OSError:
                    pass
            if camera_acquired:
                self.camera_res.release_session(session_id)
            raise

        snap = self.snapshot()
        self._broadcast("state", snap)
        return snap

    def _ingest_line(self, sess: Session, raw_line: str, *, provisional: bool = False) -> None:
        clean = _strip_ansi(raw_line).rstrip("\n")
        if not clean.strip():
            return
        state_changed = False
        with self._lock:
            sess.seq += 1
            entry = {
                "sessionId": sess.session_id,
                "seq": sess.seq,
                "ts": round(time.time(), 2),
                "text": clean,
                "provisional": provisional,
            }
            sess.lines.append(entry)

            # Live training metrics parser (never raises on truncated/non-finite lines)
            pt, _bad_metric = _parse_train_metric_line(clean)
            if pt is not None:
                sess.metrics.append(pt)
                if len(sess.metrics) > 500:
                    sess.metrics = sess.metrics[-500:]
                state_changed = True

            is_studio_echo = clean.startswith("[Studio ")
            low = clean.lower()

            if sess.stage == "record" and not is_studio_echo:
                rs = sess.record_state
                if "using terminal keyboard input" in low:
                    rs["keyboardBackend"] = "terminal"
                    state_changed = True
                elif "keyboard listener started" in low:
                    rs["keyboardBackend"] = "pynput"
                    state_changed = True

                if "[h]" in low and ("作为本次采集的 home" in low or "home set" in low):
                    rs["homeSet"] = True
                    state_changed = True

                m_man_start = MANUAL_REC_START_RE.search(clean)
                m_std_start = STD_REC_START_RE.search(clean)
                if m_man_start:
                    ordinal = int(m_man_start.group(1))
                    rs["episodeOrdinal"] = ordinal
                    rs["episodeIndex"] = max(0, ordinal - 1)
                    rs["episodeStartedAt"] = time.time()
                    rs["status"] = "recording"
                    state_changed = True
                elif m_std_start:
                    ep_idx = int(m_std_start.group(1))
                    rs["episodeIndex"] = ep_idx
                    rs["episodeOrdinal"] = ep_idx + 1
                    rs["episodeStartedAt"] = time.time()
                    rs["status"] = "recording"
                    state_changed = True

                m_man_saved = MANUAL_SAVED_RE.search(clean)
                m_std_saved = STD_SAVED_RE.search(clean)
                if m_man_saved or m_std_saved:
                    rs["savedCount"] = int(rs.get("savedCount") or 0) + 1
                    if m_man_saved:
                        total_now = int(m_man_saved.group(1))
                        rs["episodeIndex"] = max(0, total_now - 1)
                        rs["episodeOrdinal"] = total_now
                    elif m_std_saved:
                        ep_idx = int(m_std_saved.group(1))
                        rs["episodeIndex"] = ep_idx
                        rs["episodeOrdinal"] = ep_idx + 1
                    ep_start = rs.get("episodeStartedAt")
                    if ep_start:
                        sess.ep_durations.append(max(0.5, time.time() - ep_start))
                        rs["avgEpisodeS"] = round(sum(sess.ep_durations) / len(sess.ep_durations), 1)
                        rs["episodeStartedAt"] = None
                    rs["status"] = "returning" if m_man_saved else "running"
                    state_changed = True
                elif "开始回 home" in low or "returning home:" in low:
                    rs["status"] = "returning"
                    state_changed = True
                elif "跟随已开启" in clean or "following enabled." in low:
                    rs["status"] = "following"
                    state_changed = True
                elif "已保持当前位置" in clean or "holding. s saves" in low:
                    rs["status"] = "holding"
                    rs["episodeStartedAt"] = None
                    state_changed = True
                elif (
                    "已放弃当前未保存的回合" in clean
                    or "unsaved episode discarded" in low
                    or "re-record episode" in low
                    or "discarded episode" in low
                ):
                    rs["status"] = "discarded"
                    rs["episodeStartedAt"] = None
                    rs["discardedCount"] = int(rs.get("discardedCount") or 0) + 1
                    state_changed = True

            if sess.stage == "rollout" and not is_studio_echo:
                ros = sess.rollout_state
                if "/start" in low and ("/subtask" in low or "/help" in low or "idle" in low or "ready" in low):
                    ros["ready"] = True
                    if ros["status"] == "loading":
                        ros["status"] = "ready"
                    state_changed = True
                m_run_task = ROLLOUT_RUNNING_TASK_RE.search(clean)
                if m_run_task:
                    ros["ready"] = True
                    ros["status"] = "running"
                    ros["appliedTask"] = m_run_task.group(1).strip()
                    state_changed = True
                m_task_chg = ROLLOUT_TASK_CHANGED_RE.search(clean)
                if m_task_chg:
                    ros["appliedTask"] = m_task_chg.group(1).strip()
                    state_changed = True
                if "rollout run ended" in low:
                    ros["status"] = "holding"
                    ros["completedSegments"] = int(ros.get("completedSegments") or 0) + 1
                    state_changed = True
                elif "resetting —" in low or "resetting robot to initial position" in low:
                    ros["status"] = "resetting"
                    state_changed = True
                elif "robot reset — holding" in low or "robot paused —" in low:
                    ros["status"] = "holding"
                    state_changed = True
                elif "reset failed" in low:
                    ros["status"] = "reset_failed"
                    state_changed = True

            now = time.time()
            should_push_state = state_changed and (now - sess.last_state_push >= 0.2)
            snap = sess.snapshot() if should_push_state else None
            if should_push_state:
                sess.last_state_push = now

        self._broadcast("line", entry)
        if snap is not None:
            self._broadcast("state", snap)

    def _reader_loop(self, sess: Session, master_fd: int, log_handle) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        buf = ""
        last_data_at = time.time()
        rc = -1
        log_ok = True

        def _write_log(text: str) -> None:
            nonlocal log_ok
            if not log_ok or not text:
                return
            try:
                log_handle.write(text)
            except OSError:
                log_ok = False

        def _safe_ingest(line: str, *, provisional: bool = False) -> None:
            try:
                self._ingest_line(sess, line, provisional=provisional)
            except Exception as exc:
                _write_log(f"\n# ingest_error={exc}\n")

        try:
            while True:
                try:
                    rlist, _, _ = select.select([master_fd], [], [], 0.15)
                except (OSError, ValueError):
                    break
                if rlist:
                    try:
                        chunk = os.read(master_fd, 4096)
                    except BlockingIOError:
                        continue
                    except OSError as exc:
                        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                            continue
                        if exc.errno == errno.EIO:
                            break
                        break
                    if not chunk:
                        break
                    text = decoder.decode(chunk, final=False)
                    if text:
                        _write_log(text)
                        buf += text
                        last_data_at = time.time()
                        while "\n" in buf or "\r" in buf:
                            idx_n = buf.find("\n")
                            idx_r = buf.find("\r")
                            idxs = [i for i in (idx_n, idx_r) if i != -1]
                            idx = min(idxs)
                            line = buf[:idx]
                            buf = buf[idx + 1:]
                            if line.strip():
                                _safe_ingest(line)
                else:
                    # Flush unterminated prompts (e.g. calibration input("... press ENTER")) after short idle
                    if buf.strip() and (time.time() - last_data_at >= 0.25):
                        _safe_ingest(buf, provisional=True)
                        buf = ""
                    if sess.proc is not None and sess.proc.poll() is not None:
                        break
            tail_text = decoder.decode(b"", final=True)
            if tail_text:
                _write_log(tail_text)
                buf += tail_text
            if buf.strip():
                _safe_ingest(buf)
        except Exception as exc:
            _write_log(f"\n# reader_error={exc}\n")
        finally:
            # Close interactive input & master fd first under _fd_lock so writers fail fast and never touch a closed fd.
            with sess._fd_lock:
                sess._input_closed = True
                fd_to_close, sess.master_fd = sess.master_fd, None
                if fd_to_close is not None:
                    try:
                        os.close(fd_to_close)
                    except OSError:
                        pass

            # Always ensure child process & its process group are stopped and reaped before releasing hardware.
            exited = True
            if sess.proc is not None:
                polled = sess.proc.poll()
                if polled is not None:
                    rc = polled
                    if hasattr(os, "killpg") and sess.pgid is not None:
                        try:
                            os.killpg(sess.pgid, signal.SIGTERM)
                        except (ProcessLookupError, PermissionError):
                            pass
                else:
                    exited, rc = _terminate_and_reap(sess.proc, sess.pgid, force=False, wait_timeout=2.0)

            _write_log(f"\n# finished={datetime.now().isoformat()} exit_code={rc} exited={exited}\n")
            try:
                log_handle.close()
            except OSError:
                pass

            if exited:
                for tf in sess.tmp_files:
                    try:
                        tf.unlink(missing_ok=True)
                    except OSError:
                        pass
            with self._lock:
                sess.returncode = rc if exited else None
                sess.ended_at = time.time() if exited else None
                sess.lifecycle = "FINISHED" if exited else "FAULT"
                if not exited:
                    sess.fault_reason = "读取线程退出但子进程未能确认终止，设备保持锁定，请人工强停"
                if sess.stage == "record":
                    sess.record_state["status"] = "finished" if exited else "holding"
                    sess.record_state["episodeStartedAt"] = None
                if sess.stage == "rollout":
                    sess.rollout_state["status"] = "finished" if exited else "holding"
                final_snap = sess.snapshot()
            if exited and sess.uses_camera:
                self.camera_res.release_session(sess.session_id)
            sess.reader_done.set()
            self._broadcast("state", final_snap)

    def send_action(self, *, session_id: str, action: str, text: str = "") -> dict:
        with self._lock:
            sess = self._current
            if sess is None or sess.lifecycle != "RUNNING":
                raise RuntimeError("当前没有运行中的交互任务")
            if not session_id or sess.session_id != session_id:
                raise ValueError(f"会话标识不匹配（当前活跃会话={sess.session_id}），已拦截过期控制指令")

            stage = sess.stage
            mode = sess.mode
            payload: bytes
            label: str

            if stage == "rollout":
                if action == "set_task":
                    clean_task = text.replace("\n", " ").replace("\r", " ").strip()
                    if not clean_task:
                        raise ValueError("子任务指令不能为空")
                    payload = f"/subtask {clean_task}\n".encode("utf-8")
                    label = f"/subtask {clean_task}"
                elif action == "vqa":
                    clean_q = text.replace("\n", " ").replace("\r", " ").strip()
                    if not clean_q:
                        raise ValueError("视觉问答内容不能为空")
                    payload = f"/vqa {clean_q}\n".encode("utf-8")
                    label = f"/vqa {clean_q}"
                elif action in ROLLOUT_COMMANDS:
                    if action == "start" and not sess.rollout_state.get("ready"):
                        raise ValueError("模型尚未就绪，请等待日志提示 /start 就绪后再点击开始")
                    payload = ROLLOUT_COMMANDS[action]
                    label = f"rollout:{action}"
                elif action == "enter":
                    payload = b"\n"
                    label = "Enter"
                else:
                    raise ValueError(f"推理阶段不支持动作: {action}")
            elif stage == "record" and mode == "manual":
                if action in RECORD_MANUAL_KEYS:
                    payload = RECORD_MANUAL_KEYS[action]
                    label = f"record_manual:{action}"
                elif action == "enter":
                    payload = b"\n"
                    label = "Enter"
                else:
                    raise ValueError(f"手动数采模式不支持动作: {action}")
            elif stage == "record" and mode == "standard":
                if action in RECORD_STANDARD_KEYS:
                    payload = RECORD_STANDARD_KEYS[action]
                    label = f"record_std:{action}"
                elif action == "enter":
                    payload = b"\n"
                    label = "Enter"
                else:
                    raise ValueError(f"标准数采模式不支持动作: {action}")
            elif stage in INTERACTIVE_RAW_STAGES and action in ("enter", "raw_line"):
                if action == "enter":
                    payload = b"\n"
                    label = "Enter"
                else:
                    safe = text.replace("\r", "").split("\n")[0]
                    payload = (safe + "\n").encode("utf-8")
                    label = safe or "Enter"
            else:
                raise ValueError(f"当前阶段 ({stage}/{mode}) 不允许交互动作: {action}")

            if len(payload) > MAX_INTERACTIVE_BYTES:
                raise ValueError(f"交互指令过长（{len(payload)} 字节，上限 {MAX_INTERACTIVE_BYTES} 字节）")

        # Hold only the fd lock during bounded non-blocking I/O; stop() sets _input_closed under the same lock.
        deadline = time.monotonic() + 1.0
        with sess._fd_lock:
            if sess._input_closed or sess.master_fd is None:
                raise RuntimeError("交互会话已停止或结束，无法发送指令")
            fd = sess.master_fd
            view = memoryview(payload)
            written_total = 0
            try:
                while written_total < len(view):
                    if sess._input_closed or sess.master_fd is None:
                        raise RuntimeError("交互会话已停止，指令发送已取消")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeError("交互终端写入超时，子进程可能阻塞，请改用停止按钮")
                    _, wlist, _ = select.select([], [fd], [], remaining)
                    if not wlist:
                        raise RuntimeError("交互终端写入超时，子进程可能阻塞，请改用停止按钮")
                    try:
                        n = os.write(fd, view[written_total:])
                    except BlockingIOError:
                        continue
                    if n <= 0:
                        raise RuntimeError("交互终端写入中断（短写未完成），请检查子进程状态")
                    written_total += n
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    raise RuntimeError("交互终端写入超时，子进程可能阻塞，请改用停止按钮") from exc
                raise RuntimeError(f"写入交互终端失败: {exc}") from exc

        self._ingest_line(sess, f"[Studio 按键] -> {label}")
        return {"ok": True, "sessionId": sess.session_id, "label": label}

    def stop(self, *, session_id: str = "", force: bool = False, wait_timeout: float = 0.0) -> dict:
        with self._lock:
            sess = self._current
            if sess is None or sess.lifecycle == "FINISHED" or sess.proc is None:
                return {"ok": True, "already_stopped": True}
            if session_id and sess.session_id != session_id:
                raise ValueError(f"停止请求的会话标识不匹配（当前={sess.session_id}）")
            if sess.lifecycle != "FAULT" and sess.proc.poll() is not None:
                return {"ok": True, "already_stopped": True}
            proc = sess.proc
            pgid = sess.pgid
            was_fault = sess.lifecycle == "FAULT"
            sess.lifecycle = "STOPPING"
            done_ev = sess.reader_done

        # Close input gate under _fd_lock before signaling so no queued send_action() can write after stop().
        with sess._fd_lock:
            sess._input_closed = True

        signal_name = _signal_process_group(proc, pgid, force=force)
        self._ingest_line(sess, f"[Studio 控制] 已发送 {signal_name}{' (优雅停止)' if signal_name == 'SIGINT' else ''}")

        if was_fault:
            exited, rc = _terminate_and_reap(proc, pgid, force=force, wait_timeout=max(wait_timeout, 2.0))
            if exited:
                for tf in sess.tmp_files:
                    try:
                        tf.unlink(missing_ok=True)
                    except OSError:
                        pass
                with self._lock:
                    sess.returncode = rc
                    sess.ended_at = time.time()
                    sess.lifecycle = "FINISHED"
                    sess.fault_reason = ""
                    snap = sess.snapshot()
                if sess.uses_camera:
                    self.camera_res.release_session(sess.session_id)
                self._broadcast("state", snap)
            else:
                with self._lock:
                    sess.lifecycle = "FAULT"
        elif wait_timeout > 0:
            if not done_ev.wait(timeout=wait_timeout):
                _terminate_and_reap(proc, pgid, force=True, wait_timeout=2.0)
                done_ev.wait(timeout=2.0)
        return {"ok": True, "sessionId": sess.session_id, "signal": signal_name}


def _build_preflight_args(payload: dict, studio_port: int | None) -> argparse.Namespace:
    return argparse.Namespace(
        op=payload.get("op"),
        checkpoint=str(payload.get("checkpoint") or "last"),
        episode=int(payload.get("episode", 0)),
        execute=bool(payload.get("execute", False)),
        confirm_device=str(payload.get("confirmDevice") or "").strip(),
        reviewed_fast=bool(payload.get("reviewedFast", False)),
        fast_trust_flag=bool(payload.get("fastTrustFlag", False)),
        expected_artifact=payload.get("expectedArtifact"),
        out=None,
        manual_episode_control=bool(payload.get("manualEpisodeControl", False)),
        unlimited_manual_episodes=bool(payload.get("unlimitedManualEpisodes", False)),
        interactive_rollout=bool(payload.get("interactiveRollout", False)),
        studio_port=studio_port,
    )


def build_stage_execution(payload: dict, *, studio_port: int | None = None, require_pty: bool = False) -> dict:
    """Validate via robotflow.preflight_execution() and build single-authority robotflow.py invocation."""
    raw_plan = payload.get("plan")
    stage = str(payload.get("stage") or "").strip()
    if not isinstance(raw_plan, dict):
        raise ValueError("缺少有效方案 JSON (plan)")
    if stage not in ALLOWED_EXEC_STAGES:
        raise ValueError(f"Studio 不支持直接执行阶段: {stage}")

    p = rf.validate(raw_plan)
    task_override = str(payload.get("taskOverride") or "").strip()
    if task_override:
        p = json.loads(json.dumps(p))
        p["task"] = task_override

    variant_id = str(payload.get("variantId") or "")
    variant = next((v for v in p["variants"] if v["variantId"] == variant_id), None) if variant_id else None
    if stage in ("train", "rollout") and variant is None:
        raise ValueError("请指定方案中已配置的模型变体 (variantId)")

    if stage == "rollout":
        # Studio interactive deck always enforces interactive mode so loading never triggers surprise motion
        payload = {**payload, "interactiveRollout": True}

    args_ns = _build_preflight_args(payload, studio_port)
    if stage != "check":
        prep = rf.preflight_execution(p, stage, variant, args_ns)
        p = prep["plan"]
        effective_cmd = prep["cmd"]
    else:
        effective_cmd = []

    if require_pty and not HAS_PTY:
        raise RuntimeError(PTY_UNAVAILABLE)

    rt_eff = rf._effective_runtime(p, variant if stage in ("train", "rollout") else None)
    env = rf._subprocess_env(rt_eff) or os.environ.copy()
    runner_py = _pick_python(
        rt_eff.get("pythonBin", ""),
        _discover_env_pythons("soarm", "lerobot"),
    )

    # For standard-mode recording on Linux X11, force TerminalKeyListener while preserving X11 DISPLAY for Rerun
    manual_record = bool(payload.get("manualEpisodeControl", False))
    if stage == "record" and not manual_record:
        env["XDG_SESSION_TYPE"] = "wayland"

    fd, tmp_name = tempfile.mkstemp(prefix="rf_studio_plan_", suffix=".json")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(json.dumps(p, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    runner_cmd = [runner_py, "-u", str(SRC_DIR / "robotflow.py"), "--config", str(tmp_path), stage]
    if stage != "check":
        runner_cmd.append("--execute")
    if stage in ("train", "rollout"):
        runner_cmd.extend(["--variant", variant_id])
    if stage == "rollout":
        runner_cmd.extend(["--checkpoint", args_ns.checkpoint, "--interactive-rollout"])
        if args_ns.expected_artifact:
            runner_cmd.extend(["--expected-artifact", str(args_ns.expected_artifact)])
    if stage in ("train", "rollout"):
        if args_ns.reviewed_fast:
            runner_cmd.append("--reviewed-fast")
        if args_ns.fast_trust_flag:
            runner_cmd.append("--fast-trust-flag")
    if stage in ("viz", "replay"):
        runner_cmd.extend(["--episode", str(args_ns.episode)])
    if stage == "edit-data":
        runner_cmd.extend(["--op", str(args_ns.op)])
    if stage in rf.MOTION:
        runner_cmd.extend(["--confirm-device", args_ns.confirm_device])
    if stage == "record" and manual_record:
        runner_cmd.append("--manual-episode-control")
        if args_ns.unlimited_manual_episodes:
            runner_cmd.append("--unlimited-manual-episodes")
    if studio_port:
        runner_cmd.extend(["--studio-port", str(studio_port)])

    mode = "manual" if (stage == "record" and manual_record) else "standard"
    deployed_snapshot = None
    if stage == "rollout" and variant is not None:
        resolved_ckpt = args_ns.checkpoint
        if resolved_ckpt == "last":
            try:
                resolved_ckpt = rf.checked_dir(p, variant, "last").parent.name
            except Exception:
                pass
        deployed_snapshot = {
            "variantId": variant["variantId"],
            "variantLabel": variant.get("label") or variant["variantId"],
            "policyId": variant["policyId"],
            "optTags": [o["id"] for o in (variant.get("optimizations") or [])],
            "checkpointStep": resolved_ckpt,
            "task": p["task"],
            "run": p["run"],
            "hardware": p["hardware"],
            "deviceId": p["deviceId"],
            "dataset": p["dataset"],
            "calibration": p["calibration"],
            "fps": p["fps"],
            "cameras": "|".join(c["key"] for c in p["cameras"]),
            "setup": json.dumps([
                p["ports"], p["cameras"], p.get("physicalIds") or {},
                p.get("calibrationDigest") or "", p["training"]["seed"],
            ], ensure_ascii=False, separators=(",", ":")),
            "planContext": json.dumps([
                variant["base"], variant["batch"], variant["lr"], variant["weightDecay"],
                variant["gradClipNorm"], variant["chunkSize"], variant["nActionSteps"],
                variant["optimizerType"], variant["schedulerType"], variant["params"],
                variant["lossConfig"], variant["renameMap"], p["dataPipeline"]["renameMap"],
                p["training"]["evalSplit"], p["training"]["evalFreq"],
            ], ensure_ascii=False, separators=(",", ":")),
            "optimizationContext": json.dumps(variant.get("optimizations") or [], ensure_ascii=False, separators=(",", ":")),
            "rolloutContext": json.dumps([p.get("rollout") or {}, variant.get("rolloutParams") or {}], ensure_ascii=False, separators=(",", ":")),
            "returnToInitialPosition": bool(p["rollout"].get("returnToInitialPosition", False)),
        }

    return {
        "cmd": runner_cmd,
        "effectiveCmd": effective_cmd,
        "env": env,
        "stage": stage,
        "mode": mode,
        "variantId": variant_id,
        "tmpFiles": [tmp_path],
        "deployedSnapshot": deployed_snapshot,
    }


def make_handler(
    session_mgr: SessionManager,
    *,
    auth_token: str,
    camera_res: CameraReservation,
    allow_custom_test_cmd: bool = False,
):
    class StudioHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def _server_port(self) -> int:
            return int(self.server.server_address[1])

        def _check_host(self) -> None:
            host = (self.headers.get("Host") or "").strip().lower()
            port = self._server_port()
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
            if host not in allowed:
                raise PermissionError(f"拒绝非法 Host 头 ({host})")

        def _check_token_and_origin(self, *, allow_query_token: bool = False, require_json: bool = False) -> None:
            self._check_host()
            port = self._server_port()
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                u = urlparse(origin)
                if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost", "::1") or u.port != port:
                    raise PermissionError(f"拒绝跨源 Origin 请求 ({origin})")

            header_tok = (self.headers.get("X-RobotFlow-Token") or "").strip()
            query_tok = ""
            if allow_query_token:
                qs = parse_qs(urlparse(self.path).query)
                query_tok = (qs.get("token") or [""])[0].strip()
            supplied = header_tok or query_tok
            if not supplied or not hmac.compare_digest(supplied, auth_token):
                raise PermissionError("缺少或无效的 Studio 会话令牌 (X-RobotFlow-Token)")

            if require_json:
                ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if ctype != "application/json":
                    raise ValueError("POST 请求必须使用 Content-Type: application/json")

        def _send_security_headers(self) -> None:
            self.send_header("Content-Security-Policy", CSP_HEADER)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")

        def _send_json(self, data: dict, status: int = 200) -> None:
            raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> dict:
            self._check_token_and_origin(require_json=True)
            length = int(self.headers.get("Content-Length") or 0)
            if length > 20 * 1024 * 1024:
                raise ValueError("请求体过大")
            raw = self.rfile.read(length) if length else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self):
            u = urlparse(self.path)
            path = u.path
            try:
                self._check_host()
                if path in ("/", "/index.html", "/RobotFlow.html"):
                    html_path = ROOT_DIR / "RobotFlow.html"
                    if not html_path.is_file():
                        self._send_json({"error": "RobotFlow.html 未生成，请先运行 python3 src/build.py"}, 500)
                        return
                    html_text = html_path.read_text(encoding="utf-8")
                    meta_tag = f'<meta name="rf-studio-token" content="{auth_token}">'
                    html_text = html_text.replace("</head>", f"{meta_tag}\n</head>", 1)
                    body = html_text.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self._send_security_headers()
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if path == "/api/health":
                    self._check_token_and_origin()
                    self._send_json({
                        "ok": True,
                        "studioVersion": STUDIO_VERSION,
                        "port": self._server_port(),
                        "python": sys.version.split()[0],
                        "rootDir": str(ROOT_DIR),
                        "gpu": query_gpu(),
                        "session": session_mgr.snapshot(),
                    })
                    return

                if path == "/api/hardware/scan":
                    self._check_token_and_origin()
                    self._send_json(scan_hardware())
                    return

                if path == "/api/session/status":
                    self._check_token_and_origin()
                    self._send_json(session_mgr.snapshot())
                    return

                if path == "/api/session/stream":
                    self._check_token_and_origin(allow_query_token=True)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    q = session_mgr.subscribe()
                    try:
                        init = json.dumps(session_mgr.snapshot(), ensure_ascii=False, allow_nan=False)
                        self.wfile.write(f"event: state\ndata: {init}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        while True:
                            try:
                                ev, pl = q.get(timeout=15)
                                data = json.dumps(pl, ensure_ascii=False, allow_nan=False)
                                self.wfile.write(f"event: {ev}\ndata: {data}\n\n".encode("utf-8"))
                                self.wfile.flush()
                                if ev == "resync":
                                    break
                            except queue.Empty:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    finally:
                        session_mgr.unsubscribe(q)
                    return

                self._send_json({"error": f"Not found: {path}"}, 404)
            except PermissionError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
            except Exception as exc:
                self._send_json({"error": str(exc)}, 500)

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                body = self._read_json_body()

                if path == "/api/identity":
                    p = rf.validate(body.get("plan"))
                    self._send_json(rf.identity_report(p))
                    return

                if path == "/api/preview-command":
                    p = rf.validate(body.get("plan"))
                    stage = str(body.get("stage") or "plan")
                    task_override = str(body.get("taskOverride") or "").strip()
                    if task_override:
                        p = json.loads(json.dumps(p))
                        p["task"] = task_override
                    if stage == "rollout" and body.get("interactiveRollout"):
                        p = json.loads(json.dumps(p))
                        p["rollout"]["interactive"] = True
                    vid = body.get("variantId")
                    v = next((x for x in p["variants"] if x["variantId"] == vid), None) if vid else None
                    cmd = rf.argv_for(
                        p, stage, variant=v,
                        checkpoint=body.get("checkpoint", "last"),
                        episode=int(body.get("episode", 0)),
                        op=body.get("op"),
                    )
                    if stage == "record" and body.get("manualEpisodeControl"):
                        cmd = rf.apply_manual_record_flags(p, cmd, unlimited=bool(body.get("unlimitedManualEpisodes")))
                    self._send_json({"cmd": cmd, "shell": rf.show(cmd)})
                    return

                if path == "/api/camera/snapshot":
                    dev = str(body.get("device") or "").strip()
                    if not dev:
                        raise ValueError("缺少 device 参数")
                    cam_type = str(body.get("cameraType") or "opencv").strip()
                    py_bin = str(body.get("pythonBin") or "").strip()
                    w = int(body.get("width") or 640)
                    h = int(body.get("height") or 480)
                    fps_raw = body.get("fps")
                    fps_val = int(fps_raw) if fps_raw not in (None, "") else None
                    fc = str(body.get("fourcc") or "").strip()
                    try:
                        camera_res.acquire_snapshot()
                    except RuntimeError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
                        return
                    try:
                        jpeg = capture_camera_snapshot(
                            dev, camera_type=cam_type, python_bin=py_bin, width=w, height=h, fps=fps_val, fourcc=fc
                        )
                    finally:
                        camera_res.release_snapshot()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(jpeg)))
                    self._send_security_headers()
                    self.end_headers()
                    self.wfile.write(jpeg)
                    return

                if path == "/api/dataset/inspect-dir":
                    ds_root = str(body.get("datasetRoot") or "").strip()
                    if not ds_root:
                        raise ValueError("请提供 datasetRoot")
                    self._send_json(inspect_dataset_dir(ds_root))
                    return

                if path == "/api/session/start":
                    if allow_custom_test_cmd and isinstance(body.get("_testCmd"), list):
                        snap = session_mgr.start_command(
                            body["_testCmd"],
                            stage=str(body.get("stage") or "record"),
                            mode=str(body.get("mode") or "manual"),
                            variant_id=str(body.get("variantId") or ""),
                            deployed_snapshot=body.get("_testDeployedSnapshot"),
                        )
                        self._send_json(snap)
                        return
                    spec = build_stage_execution(body, studio_port=self._server_port(), require_pty=True)
                    snap = session_mgr.start_command(
                        spec["cmd"],
                        stage=spec["stage"],
                        mode=spec["mode"],
                        variant_id=spec["variantId"],
                        env=spec["env"],
                        tmp_files=spec["tmpFiles"],
                        deployed_snapshot=spec["deployedSnapshot"],
                    )
                    self._send_json(snap)
                    return

                if path == "/api/session/send-key":
                    res = session_mgr.send_action(
                        session_id=str(body.get("sessionId") or "").strip(),
                        action=str(body.get("action") or "").strip(),
                        text=str(body.get("text") or ""),
                    )
                    self._send_json(res)
                    return

                if path == "/api/session/stop":
                    res = session_mgr.stop(
                        session_id=str(body.get("sessionId") or "").strip(),
                        force=bool(body.get("force", False)),
                    )
                    self._send_json(res)
                    return

                if path == "/api/dataset/audit-quality":
                    ds_root = str(body.get("datasetRoot") or "").strip()
                    if not ds_root:
                        raise ValueError("请提供本地数据集根目录 (datasetRoot)")
                    py_bin = _pick_python(
                        str(body.get("pythonBin") or "").strip(),
                        _discover_env_pythons("soarm", "lerobot"),
                    )
                    cmd = [py_bin, "-X", "utf8", str(SRC_DIR / "dataset_quality.py"), ds_root, "--json"]
                    if body.get("idleEps") not in (None, ""):
                        cmd.extend(["--idle-eps", str(float(body["idleEps"]))])
                    proc = subprocess.run(cmd, capture_output=True, encoding="utf-8", timeout=120, check=False)
                    if not proc.stdout.strip():
                        raise RuntimeError(proc.stderr.strip() or f"质量体检失败 (rc={proc.returncode})")
                    out = json.loads(proc.stdout)
                    if "error" in out:
                        raise ValueError(out["error"])
                    self._send_json(out)
                    return

                if path == "/api/pi05/merge":
                    ckpt_a = str(body.get("ckptA") or "").strip()
                    ckpt_b = str(body.get("ckptB") or "").strip()
                    out_dir = str(body.get("outputDir") or "").strip()
                    alpha = float(body.get("alpha", 0.5))
                    execute = bool(body.get("execute", False))
                    if not (ckpt_a and ckpt_b and out_dir):
                        raise ValueError("请完整填写检查点 A、检查点 B 与新的输出目录")
                    py_bin = _pick_python(
                        str(body.get("pythonBin") or "").strip(),
                        _discover_env_pythons("pi05", "soarm", "lerobot"),
                    )
                    cmd = [
                        py_bin, "-X", "utf8",
                        str(SRC_DIR / "pi05_merge.py"),
                        "--ckpt-a", ckpt_a,
                        "--ckpt-b", ckpt_b,
                        "--output-dir", out_dir,
                        "--alpha", str(alpha),
                        "--json",
                    ]
                    if execute:
                        cmd.append("--execute")
                    proc = subprocess.run(cmd, capture_output=True, encoding="utf-8", timeout=600, check=False)
                    if not proc.stdout.strip():
                        raise RuntimeError(proc.stderr.strip() or f"权重融合失败 (rc={proc.returncode})")
                    out = json.loads(proc.stdout)
                    if "error" in out:
                        raise ValueError(out["error"])
                    self._send_json(out)
                    return

                if path == "/api/train/parse-log":
                    log_path = str(body.get("logPath") or "").strip()
                    if not log_path:
                        snap = session_mgr.snapshot()
                        log_path = snap.get("logFile") or ""
                    if not log_path:
                        raise ValueError("请指定训练日志路径或先启动一次训练")
                    self._send_json(parse_train_log_file(Path(log_path)))
                    return

                self._send_json({"error": f"Not found: {path}"}, 404)
            except PermissionError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except RuntimeError as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return StudioHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    log_dir: Path = LOG_DIR,
    allow_custom_test_cmd: bool = False,
    allow_remote_bind: bool = False,
):
    if host not in ("127.0.0.1", "localhost", "::1") and not allow_remote_bind:
        raise ValueError(f"安全限制：默认禁止绑定非本机地址 ({host})；如确需暴露请显式传入 --allow-remote-bind")
    cam_res = CameraReservation()
    mgr = SessionManager(log_dir=log_dir, camera_res=cam_res)
    token = secrets.token_urlsafe(32)
    handler = make_handler(mgr, auth_token=token, camera_res=cam_res, allow_custom_test_cmd=allow_custom_test_cmd)
    server = ThreadingHTTPServer((host, port), handler)
    server.session_mgr = mgr  # type: ignore[attr-defined]
    server.camera_res = cam_res  # type: ignore[attr-defined]
    server.auth_token = token  # type: ignore[attr-defined]
    return server


def main(argv=None):
    ap = argparse.ArgumentParser(description="RobotFlow v3 · Local Studio Web Server (127.0.0.1)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--allow-remote-bind", action="store_true", help="显式允许绑定非本机回环地址（不推荐）")
    args = ap.parse_args(argv)
    server = create_server(args.host, args.port, allow_remote_bind=args.allow_remote_bind)
    print(f"RobotFlow v3 Studio 运行中 -> http://{args.host}:{args.port}/", flush=True)
    print("已启用每启动独立会话令牌、Host/Origin 严格校验与 robotflow.py 单一执行门禁。", flush=True)
    print("按 Ctrl+C 安全停止服务（离线规划仍可直接双击 RobotFlow.html）", flush=True)

    shutdown_once = threading.Event()

    def _graceful_exit(_signum, _frame):
        if shutdown_once.is_set():
            return
        shutdown_once.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _graceful_exit)
    signal.signal(signal.SIGINT, _graceful_exit)
    try:
        server.serve_forever()
    finally:
        print("\n正在监督关闭 Studio 与活跃子进程...", flush=True)
        server.session_mgr.stop(force=False, wait_timeout=5.0)
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
