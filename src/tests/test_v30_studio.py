import copy
import json
import math
import os
import queue
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import dataset_quality as dq
import pi05_merge as pm
import robotflow as rf
import studio_server as ss


def _http_json(base_url, path, payload=None, *, token="", origin=None, content_type="application/json", host=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {}
    if token:
        headers["X-RobotFlow-Token"] = token
    if origin is not None:
        headers["Origin"] = origin
    if host is not None:
        headers["Host"] = host
    if data is not None and content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=data,
        headers=headers,
        method="POST" if data is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


class Version30StudioTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.server = ss.create_server("127.0.0.1", 0, log_dir=Path(self.tmpdir.name), allow_custom_test_cmd=True)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.token = self.server.auth_token
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.session_mgr.stop(force=True, wait_timeout=3.0)
        self.server.shutdown()
        self.server.server_close()
        self.tmpdir.cleanup()

    def test_01_auth_host_origin_and_health_scan(self):
        # Refuse non-loopback bind by default
        with self.assertRaises(ValueError):
            ss.create_server("0.0.0.0", 0)

        with urllib.request.urlopen(f"{self.base}/", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("frame-ancestors 'none'", resp.headers.get("Content-Security-Policy", ""))
            body = resp.read().decode("utf-8")
            self.assertIn("RobotFlow v3 Studio", body)
            m = re.search(r'<meta name="rf-studio-token" content="([^"]+)">', body)
            self.assertIsNotNone(m)
            self.assertEqual(m.group(1), self.token)

        # Missing token rejected with 403
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/health")
        self.assertEqual(ctx.exception.code, 403)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/health", token=self.token, host="evil.example")
        self.assertEqual(ctx.exception.code, 403)

        # Cross-origin rejected with 403
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/identity", {"plan": {}}, token=self.token, origin="http://evil.example:9999")
        self.assertEqual(ctx.exception.code, 403)

        # Cross-port localhost Origin rejected with 403
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/identity", {"plan": {}}, token=self.token, origin="http://127.0.0.1:9999")
        self.assertEqual(ctx.exception.code, 403)

        # Non-JSON content-type rejected with 400
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/identity", {"plan": {}}, token=self.token, origin=self.base, content_type="text/plain")
        self.assertEqual(ctx.exception.code, 400)

        # Authenticated valid requests succeed
        code, health = _http_json(self.base, "/api/health", token=self.token)
        self.assertEqual(code, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["port"], self.port)

        code, scan = _http_json(self.base, "/api/hardware/scan", token=self.token)
        self.assertEqual(code, 200)
        for k in ("serial_by_id", "cameras_by_path", "cameras_by_id", "can_interfaces", "gpu"):
            self.assertIn(k, scan)

    @unittest.skipUnless(ss.HAS_PTY, "需要 POSIX PTY 子进程")
    def test_02_pty_recording_exact_protocol_calibration_prompt_and_rollout_subtask(self):
        # 1) Manual recorder: verify false-positive phrases do NOT set recording, and 1-based ordinal maps to 0-based index
        rec_script = (
            "import sys, tty, termios\n"
            "print('[T] 跟随已开启。设置 Home 后按 C 开始录制。', flush=True)\n"
            "fd = sys.stdin.fileno()\n"
            "old = termios.tcgetattr(fd)\n"
            "try:\n"
            "    tty.setraw(fd)\n"
            "    while True:\n"
            "        ch = sys.stdin.read(1)\n"
            "        if ch == 'h':\n"
            "            sys.stdout.write('[H] 已记录从臂关节位置和夹爪开度，作为本次采集的 Home。\\r\\n'); sys.stdout.flush()\n"
            "        elif ch == 'c':\n"
            "            sys.stdout.write('[C] 开始录制第 1 条。S 保存并回 Home，A 放弃。\\r\\n'); sys.stdout.flush()\n"
            "        elif ch == 's':\n"
            "            sys.stdout.write('[S] 保存完成。数据集共 1 条。即将自动回 Home。\\r\\n'); sys.stdout.flush()\n"
            "        elif ch == 'q':\n"
            "            sys.stdout.write('[Q] 结束采集，正在关闭设备并写完数据集。\\r\\n'); sys.stdout.flush()\n"
            "            break\n"
            "finally:\n"
            "    termios.tcsetattr(fd, termios.TCSADRAIN, old)\n"
        )
        code, snap = _http_json(self.base, "/api/session/start", {
            "_testCmd": [sys.executable, "-u", "-c", rec_script],
            "stage": "record",
            "mode": "manual",
        }, token=self.token, origin=self.base)
        self.assertEqual(code, 200)
        sid = snap["sessionId"]
        self.assertTrue(sid)
        time.sleep(0.35)

        # Must NOT have falsely entered 'recording' from "设置 Home 后按 C 开始录制。"
        _, st0 = _http_json(self.base, "/api/session/status", token=self.token)
        self.assertEqual(st0["recordState"]["status"], "following")

        # Stale/wrong sessionId must be rejected
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/session/send-key", {"sessionId": "wrong_id", "action": "set_home"}, token=self.token, origin=self.base)
        self.assertEqual(ctx.exception.code, 400)

        # Send H -> C -> check 0-based index -> S -> Q
        _http_json(self.base, "/api/session/send-key", {"sessionId": sid, "action": "set_home"}, token=self.token, origin=self.base)
        time.sleep(0.15)
        _http_json(self.base, "/api/session/send-key", {"sessionId": sid, "action": "start_record"}, token=self.token, origin=self.base)
        time.sleep(0.2)
        _, st_rec = _http_json(self.base, "/api/session/status", token=self.token)
        self.assertTrue(st_rec["recordState"]["homeSet"])
        self.assertEqual(st_rec["recordState"]["status"], "recording")
        self.assertEqual(st_rec["recordState"]["episodeOrdinal"], 1)
        self.assertEqual(st_rec["recordState"]["episodeIndex"], 0)  # First manual episode == dataset index 0!

        _http_json(self.base, "/api/session/send-key", {"sessionId": sid, "action": "save_return"}, token=self.token, origin=self.base)
        time.sleep(0.15)
        _http_json(self.base, "/api/session/send-key", {"sessionId": sid, "action": "quit"}, token=self.token, origin=self.base)
        for _ in range(30):
            _, st_end = _http_json(self.base, "/api/session/status", token=self.token)
            if not st_end["running"]:
                break
            time.sleep(0.1)
        self.assertEqual(st_end["returncode"], 0)
        self.assertEqual(st_end["recordState"]["savedCount"], 1)

        # 2) Unterminated calibration prompt must become visible before Enter is sent
        cal_script = (
            "import sys\n"
            "sys.stdout.write('Move joints to middle and press ENTER....')\n"
            "sys.stdout.flush()\n"
            "sys.stdin.readline()\n"
            "print('Calibration done', flush=True)\n"
        )
        _, cal_snap = _http_json(self.base, "/api/session/start", {
            "_testCmd": [sys.executable, "-u", "-c", cal_script],
            "stage": "calibrate-robot",
        }, token=self.token, origin=self.base)
        time.sleep(0.55)
        _, st_cal = _http_json(self.base, "/api/session/status", token=self.token)
        self.assertIn("press ENTER", "\n".join(x["text"] for x in st_cal["tail"]))
        _http_json(self.base, "/api/session/send-key", {"sessionId": cal_snap["sessionId"], "action": "enter"}, token=self.token, origin=self.base)
        for _ in range(30):
            _, st_cal = _http_json(self.base, "/api/session/status", token=self.token)
            if not st_cal["running"]:
                break
            time.sleep(0.1)
        self.assertEqual(st_cal["returncode"], 0)

        # 3) Real LeRobot interactive rollout protocol (/start, /subtask, /reset, /stop)
        roll_script = (
            "import sys, time\n"
            "print('Loading policy...', flush=True)\n"
            "time.sleep(0.3)\n"
            "print('Interactive ready: /start /subtask /reset /stop /help', flush=True)\n"
            "for line in sys.stdin:\n"
            "    s = line.strip()\n"
            "    print('GOT:' + s, flush=True)\n"
            "    if s == '/start':\n"
            "        print(\"Rollout running — task 'initial task'. /subtask <text> to change it.\", flush=True)\n"
            "    elif s.startswith('/subtask '):\n"
            "        nt = s[len('/subtask '):]\n"
            "        print(f\"Task: 'initial task' → '{nt}' (applies from the next policy inference)\", flush=True)\n"
            "    elif s == '/reset':\n"
            "        print('Resetting — returning the robot to its initial position...', flush=True)\n"
            "        print('Robot reset — holding at initial position. /start to run.', flush=True)\n"
            "    elif s == '/stop':\n"
            "        print('Interactive session ended', flush=True)\n"
            "        break\n"
        )
        _, rsnap = _http_json(self.base, "/api/session/start", {
            "_testCmd": [sys.executable, "-u", "-c", roll_script],
            "stage": "rollout",
            "_testDeployedSnapshot": {"variantId": "pi05_v2", "variantLabel": "π0.5 v2", "policyId": "pi05", "checkpointStep": "10000", "task": "initial task"},
        }, token=self.token, origin=self.base)
        rsid = rsnap["sessionId"]

        # /start before ready must be rejected
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/session/send-key", {"sessionId": rsid, "action": "start"}, token=self.token, origin=self.base)
        self.assertEqual(ctx.exception.code, 400)

        time.sleep(0.55)
        _http_json(self.base, "/api/session/send-key", {"sessionId": rsid, "action": "start"}, token=self.token, origin=self.base)
        _http_json(self.base, "/api/session/send-key", {"sessionId": rsid, "action": "set_task", "text": "Pick up sponge"}, token=self.token, origin=self.base)
        _http_json(self.base, "/api/session/send-key", {"sessionId": rsid, "action": "reset"}, token=self.token, origin=self.base)
        _http_json(self.base, "/api/session/send-key", {"sessionId": rsid, "action": "stop"}, token=self.token, origin=self.base)
        for _ in range(30):
            _, st_r = _http_json(self.base, "/api/session/status", token=self.token)
            if not st_r["running"]:
                break
            time.sleep(0.1)
        self.assertFalse(st_r["running"])
        joined = "\n".join(x["text"] for x in st_r["tail"])
        self.assertIn("GOT:/start", joined)
        self.assertIn("GOT:/subtask Pick up sponge", joined)
        self.assertIn("GOT:/stop", joined)
        self.assertEqual(st_r["rolloutState"]["appliedTask"], "Pick up sponge")

    def test_03_rapid_exit_restart_race_and_sse_overflow_resync(self):
        if ss.HAS_PTY:
            # Test rapid session exit + immediate restart never corrupts new session
            for i in range(4):
                _, snap = _http_json(self.base, "/api/session/start", {
                    "_testCmd": [sys.executable, "-u", "-c", f"print('run_{i}', flush=True)"],
                    "stage": "check",
                }, token=self.token, origin=self.base)
                for _ in range(30):
                    _, st = _http_json(self.base, "/api/session/status", token=self.token)
                    if not st["running"]:
                        break
                    time.sleep(0.05)
                self.assertEqual(st["sessionId"], snap["sessionId"])
                self.assertEqual(st["returncode"], 0)

        # Test SSE queue overflow emits explicit resync sentinel instead of silently stalling
        q = self.server.session_mgr.subscribe()
        try:
            for i in range(260):
                self.server.session_mgr._broadcast("line", {"seq": i, "text": f"l{i}"})
            ev, pl = q.get(timeout=1.0)
            self.assertEqual(ev, "resync")
            self.assertEqual(pl["reason"], "overflow")
        finally:
            self.server.session_mgr.unsubscribe(q)

    @unittest.skipIf(ss.HAS_PTY, "需要不支持 POSIX PTY 的系统")
    def test_session_start_returns_conflict_when_pty_is_unavailable(self):
        cmd = [sys.executable, "-c", "pass"]
        with self.assertRaisesRegex(RuntimeError, "当前操作系统不支持 POSIX PTY 交互会话"):
            self.server.session_mgr.start_command(cmd, stage="check")

        plan = json.loads((ROOT / "examples" / "so101-three-models.json").read_text(encoding="utf-8"))
        for body in ({"_testCmd": cmd, "stage": "check"}, {"plan": plan, "stage": "check"}):
            with self.subTest(test_command="_testCmd" in body):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    _http_json(self.base, "/api/session/start", body, token=self.token, origin=self.base)
                with ctx.exception as response:
                    self.assertEqual(response.code, 409)
                    error = json.load(response)["error"]
                self.assertIn("不支持 POSIX PTY", error)
                self.assertIn("Linux/Ubuntu", error)
        _, status = _http_json(self.base, "/api/session/status", token=self.token)
        self.assertFalse(status["running"])

    def test_04_single_authority_safety_gates_calibration_and_hardware_safety(self):
        plan = rf.validate(json.loads((ROOT / "examples" / "so101-three-models.json").read_text(encoding="utf-8")))
        # 1) Default example MUST NOT arm Studio motion because physicalIds & SO calibration digest are missing!
        code, id_rep = _http_json(self.base, "/api/identity", {"plan": plan}, token=self.token, origin=self.base)
        self.assertEqual(code, 200)
        self.assertTrue(id_rep["missing_ids"])

        plan["root"] = str(Path(self.tmpdir.name) / "fresh_ds_01")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/session/start", {
                "plan": plan,
                "stage": "record",
                "execute": True,
                "confirmDevice": id_rep["confirm_device"],
            }, token=self.token, origin=self.base)
        self.assertEqual(ctx.exception.code, 400)

        # 2) Changing safety flags MUST change device_token
        t1 = rf.device_token(rf.validate(plan))
        plan_safe = copy.deepcopy(plan)
        plan_safe["hardwareSafety"]["maxRelativeTarget"] = 4.0
        t2 = rf.device_token(rf.validate(plan_safe))
        self.assertNotEqual(t1, t2)
        plan_ldr = copy.deepcopy(plan)
        plan_ldr["hardwareSafety"]["leaderCalibrationIdOverride"] = "leader_arm_02"
        t3 = rf.device_token(rf.validate(plan_ldr))
        self.assertNotEqual(t1, t3)

        # 3) Custom robotParams attempting to overwrite safety limit MUST be rejected
        cust = copy.deepcopy(plan)
        cust["hardware"] = "custom"
        cust["ports"] = []
        cust["leaders"] = []
        cust["custom"] = {
            "robot": "lab_arm",
            "teacher": "",
            "robotParams": {"max_relative_target": 30},
            "teacherParams": {},
            "state": ["j1.pos"],
            "action": ["j1.pos"],
            "unit": "rad",
            "space": "joint_position",
            "tool": "none",
        }
        with self.assertRaises(ValueError):
            rf.validate(cust)

        # 4) Rollout MUST explicitly emit --interactive=false and --return_to_initial_position=false when unchecked
        ro_cmd = rf.argv_for(plan, "rollout", plan["variants"][0], checkpoint="5000")
        self.assertIn("--interactive=false", ro_cmd)
        self.assertIn("--return_to_initial_position=false", ro_cmd)

        # 5) Preview command MUST NOT return confirmDevice token automatically
        code, prev = _http_json(self.base, "/api/preview-command", {"plan": plan, "stage": "record"}, token=self.token, origin=self.base)
        self.assertEqual(code, 200)
        self.assertNotIn("confirmDevice", prev)

        # 6) policy-server --out replaces --config_path= by flag name even with runtime.pythonBin
        plan_rt = copy.deepcopy(plan)
        plan_rt["runtime"]["pythonBin"] = "/opt/env/bin/python"
        plan_rt["variants"][0]["optimizations"] = [{"id": "remote_server", "params": {"endpoint": "127.0.0.1:8080"}}]
        ns = ss._build_preflight_args({"execute": False}, None)
        ns.out = Path(self.tmpdir.name) / "srv_out"
        prep = rf.preflight_execution(plan_rt, "policy-server", plan_rt["variants"][0], ns)
        self.assertEqual(prep["cmd"][:4], ["/opt/env/bin/python", "-u", "-m", "lerobot.scripts.lerobot_policy_server"])
        self.assertIn(f"--config_path={ns.out / 'policy_server.json'}", prep["cmd"])

        # 7) Foxglove default port is 8766 (no collision with Studio 8765) and explicit collision with studio_port is rejected
        fg = copy.deepcopy(plan)
        fg["collection"]["displayData"] = True
        fg["collection"]["displayMode"] = "foxglove"
        fg_cmd = rf.argv_for(fg, "record")
        self.assertIn("--display_port=8766", fg_cmd)
        fg["collection"]["displayPort"] = self.port
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/session/start", {
                "plan": fg,
                "stage": "record",
                "execute": True,
                "confirmDevice": rf.device_token(rf.validate(fg)),
            }, token=self.token, origin=self.base)
        self.assertEqual(ctx.exception.code, 400)

        # 8) LeKiwi live record/teleop is blocked cleanly in preflight
        lk = copy.deepcopy(plan)
        lk["hardware"] = "lekiwi"
        lk["ports"] = ["/dev/ttyACM0"]
        lk["leaders"] = ["/dev/ttyACM1"]
        with self.assertRaises(ValueError):
            rf.preflight_execution(lk, "record", None, ss._build_preflight_args({"execute": True, "confirmDevice": "x"}, None))

    def test_05_camera_reservation_and_non_opencv_rejection(self):
        # Non-OpenCV camera rejected with 400
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/camera/snapshot", {
                "device": "404543020166",
                "cameraType": "intelrealsense",
            }, token=self.token, origin=self.base)
        self.assertEqual(ctx.exception.code, 400)

        if not ss.HAS_PTY:
            return

        # While a camera session is active, snapshot returns 409 Conflict
        _, snap = _http_json(self.base, "/api/session/start", {
            "_testCmd": [sys.executable, "-u", "-c", "import time; print('cam busy', flush=True); time.sleep(2)"],
            "stage": "record",
        }, token=self.token, origin=self.base)
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                _http_json(self.base, "/api/camera/snapshot", {
                    "device": "/dev/video0",
                    "cameraType": "opencv",
                }, token=self.token, origin=self.base)
            self.assertEqual(ctx.exception.code, 409)
        finally:
            _http_json(self.base, "/api/session/stop", {"sessionId": snap["sessionId"], "force": True}, token=self.token, origin=self.base)

    def test_06_model_arithmetic_strict_weights_processor_and_isolation(self):
        try:
            import torch
            from safetensors.torch import load_file, save_file
        except ImportError:
            self.skipTest("torch/safetensors not installed in current test python")

        base = Path(self.tmpdir.name)
        dir_a = base / "ckpt_a"
        dir_b = base / "ckpt_b"
        out_dir = base / "ckpt_merged"
        dir_a.mkdir()
        dir_b.mkdir()
        cfg = {"type": "pi05", "chunk_size": 50, "n_action_steps": 25}
        (dir_a / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        (dir_b / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        # Identical processor stats safetensors (MUST be preserved, NOT interpolated!)
        proc_t = {"mean": torch.tensor([10.0, 20.0], dtype=torch.float32)}
        save_file(proc_t, str(dir_a / "policy_preprocessor_step_0_normalizer_processor.safetensors"))
        save_file(proc_t, str(dir_b / "policy_preprocessor_step_0_normalizer_processor.safetensors"))
        # Model weights with matching integer buffers
        save_file({"w": torch.tensor([1.0, 3.0], dtype=torch.float32), "i": torch.tensor([7], dtype=torch.int64)}, str(dir_a / "model.safetensors"))
        save_file({"w": torch.tensor([5.0, 7.0], dtype=torch.float32), "i": torch.tensor([7], dtype=torch.int64)}, str(dir_b / "model.safetensors"))

        # Nested output inside parent MUST be rejected
        with self.assertRaises(ValueError):
            pm.merge_checkpoints(dir_a, dir_b, dir_a / "nested_out", alpha=0.5, execute=False)

        prev = pm.merge_checkpoints(dir_a, dir_b, out_dir, alpha=0.25, execute=False)
        self.assertFalse(prev["executed"])
        self.assertEqual(prev["shards"], ["model.safetensors"])
        self.assertIn("policy_preprocessor_step_0_normalizer_processor.safetensors", prev["processor_files_verified"])

        done = pm.merge_checkpoints(dir_a, dir_b, out_dir, alpha=0.25, execute=True)
        self.assertTrue(done["executed"])
        receipt = json.loads((out_dir / "robotflow_merge_receipt.json").read_text(encoding="utf-8"))
        self.assertTrue(receipt["experimental"])
        self.assertFalse(receipt["verified_for_hardware"])
        merged = load_file(str(out_dir / "model.safetensors"))
        self.assertTrue(torch.allclose(merged["w"], torch.tensor([4.0, 6.0])))
        # Overwrite refused
        with self.assertRaises(ValueError):
            pm.merge_checkpoints(dir_a, dir_b, out_dir, alpha=0.5, execute=True)

        # Mismatched processor stats MUST be rejected during preview
        save_file({"mean": torch.tensor([99.0, 20.0], dtype=torch.float32)}, str(dir_b / "policy_preprocessor_step_0_normalizer_processor.safetensors"))
        with self.assertRaises(ValueError):
            pm.merge_checkpoints(dir_a, dir_b, base / "ckpt_merged_2", alpha=0.5, execute=False)

        # Restore processor, mismatch integer buffer MUST be rejected during execute
        save_file(proc_t, str(dir_b / "policy_preprocessor_step_0_normalizer_processor.safetensors"))
        save_file({"w": torch.tensor([5.0, 7.0], dtype=torch.float32), "i": torch.tensor([99], dtype=torch.int64)}, str(dir_b / "model.safetensors"))
        with self.assertRaises(ValueError):
            pm.merge_checkpoints(dir_a, dir_b, base / "ckpt_merged_3", alpha=0.5, execute=True)
        self.assertFalse((base / "ckpt_merged_3").exists())

    def test_merge_config_mismatch_precedes_optional_import(self):
        base = Path(self.tmpdir.name)
        dir_a, dir_b = base / "a", base / "b"
        cfg = {"type": "pi05", "rtc_training_max_delay": 8, "image_resolution": [224, 224]}
        header = b'{"w":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'
        for path in (dir_a, dir_b):
            path.mkdir()
            (path / "model.safetensors").write_bytes(len(header).to_bytes(8, "little") + header + bytes(4))
        (dir_a / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        for key, candidate in (
            ("type", {**cfg, "type": "pi0", "rtc_training_max_delay": 3}),
            ("rtc_training_max_delay", {**cfg, "rtc_training_max_delay": 3}),
            ("image_resolution", {**cfg, "image_resolution": [256, 224]}),
            ("empty_cameras", {**cfg, "empty_cameras": None}),
            ("use_visual_memory", {**cfg, "use_visual_memory": True}),
            ("max_state_dim", {**cfg, "max_state_dim": 64}),
        ):
            with self.subTest(key=key), patch.dict(sys.modules, {"safetensors": None}):
                (dir_b / "config.json").write_text(json.dumps(candidate), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, key):
                    pm.inspect_merge(dir_a, dir_b, base / "merged", alpha=0.5)
        cfg["device"] = "cpu"
        (dir_a / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        (dir_b / "config.json").write_text(json.dumps({**cfg, "device": "cuda"}), encoding="utf-8")
        with patch.dict(sys.modules, {"safetensors": None}):
            with self.assertRaisesRegex(RuntimeError, "缺少 safetensors"):
                pm.inspect_merge(dir_a, dir_b, base / "merged", alpha=0.5)
        (dir_b / "config.json").write_text(json.dumps({**cfg, "image_resolution": [256, 224]}), encoding="utf-8")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/pi05/merge", {
                "ckptA": str(dir_a), "ckptB": str(dir_b), "outputDir": str(base / "merged"),
                "pythonBin": sys.executable,
            }, token=self.token, origin=self.base)
        self.assertEqual(ctx.exception.code, 400)
        self.assertIn("image_resolution", json.load(ctx.exception)["error"])

    def test_rollout_deployed_snapshot_records_scoring_context(self):
        plan = rf.validate(json.loads((ROOT / "examples" / "pi05-optimization-suite.json").read_text(encoding="utf-8")))
        variant = next(v for v in plan["variants"] if v["optimizations"])
        spec = ss.build_stage_execution({
            "plan": plan, "stage": "rollout", "variantId": variant["variantId"], "checkpoint": "5000",
        })
        for path in spec["tmpFiles"]:
            self.addCleanup(path.unlink, missing_ok=True)
        dep = spec["deployedSnapshot"]
        self.assertEqual(dep["run"], plan["run"])
        key_order = (
            "base", "batch", "lr", "weightDecay", "gradClipNorm", "chunkSize", "nActionSteps",
            "optimizerType", "schedulerType", "params", "lossConfig", "renameMap",
        )
        for field, expected in {
            "setup": [plan["ports"], plan["cameras"], plan.get("physicalIds") or {}, plan.get("calibrationDigest") or "", plan["training"]["seed"]],
            "planContext": [
                *(variant[k] for k in key_order), plan["dataPipeline"]["renameMap"],
                plan["training"]["evalSplit"], plan["training"]["evalFreq"],
            ],
            "optimizationContext": variant["optimizations"],
            "rolloutContext": [plan["rollout"], variant["rolloutParams"]],
        }.items():
            with self.subTest(field=field):
                self.assertEqual(dep[field], json.dumps(expected, ensure_ascii=False, separators=(",", ":")))

    def test_parse_train_log_file_and_dataset_inspection(self):
        base = Path(self.tmpdir.name)
        log_path = base / "训练.log"
        with self.assertRaisesRegex(ValueError, "日志文件不存在"):
            ss.parse_train_log_file(log_path)
        log_path.write_text("header\n\x1b[32mstep:1K smpl:20 epch:0.5 loss:0.125\x1b[0m\n", encoding="utf-8")
        parsed = ss.parse_train_log_file(log_path)
        self.assertEqual(parsed["original_count"], 1)
        self.assertEqual(parsed["invalid_lines"], 0)
        self.assertEqual(parsed["points"], [{"step": 1000, "epch": 0.5, "loss": 0.125}])
        code, via_http = _http_json(self.base, "/api/train/parse-log", {"logPath": str(log_path)}, token=self.token, origin=self.base)
        self.assertEqual((code, via_http), (200, parsed))
        # M4 + L1: malformed/non-finite metric lines skipped cleanly; max_points=1 works and <1 rejected
        bad_log = base / "bad_metrics.log"
        bad_log.write_text(
            "step:100 epch:0.1 loss:0.50\n"
            "step:200 epch:0.2 loss:1e-\n"
            "step:300 epch:0.3 loss:1e999\n"
            "step:400 epch:0.4 loss:0.25 lr:bad\n",
            encoding="utf-8",
        )
        parsed_bad = ss.parse_train_log_file(bad_log, max_points=1)
        self.assertEqual(parsed_bad["original_count"], 2)
        self.assertEqual(parsed_bad["invalid_lines"], 2)
        self.assertEqual(len(parsed_bad["points"]), 1)
        self.assertEqual(parsed_bad["points"][0]["step"], 400)
        with self.assertRaises(ValueError):
            ss.parse_train_log_file(bad_log, max_points=0)
        with log_path.open("r+b") as handle:
            handle.truncate(50 * 1024 * 1024 + 1)
        with self.assertRaisesRegex(ValueError, "日志文件过大"):
            ss.parse_train_log_file(log_path)

        dataset = base / "数据集"
        (dataset / "meta").mkdir(parents=True)
        (dataset / "meta" / "info.json").write_text('{"total_episodes": 2, "fps": 30}', encoding="utf-8")
        body = {"datasetRoot": str(dataset)}
        code, info = _http_json(self.base, "/api/dataset/inspect-dir", body, token=self.token, origin=self.base)
        self.assertEqual(code, 200)
        self.assertTrue(info["has_info"])
        self.assertEqual(info["total_episodes"], 2)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            _http_json(self.base, "/api/dataset/audit-quality", {"datasetRoot": str(dataset / "不存在"), "pythonBin": sys.executable}, token=self.token, origin=self.base)
        self.assertEqual(ctx.exception.code, 400)
        self.assertIn("不存在", json.load(ctx.exception)["error"])

    def test_dataset_quality_distinguishes_absent_frame_column_from_null_index(self):
        dataset = Path(self.tmpdir.name).resolve()
        (dataset / "meta").mkdir()
        (dataset / "meta" / "info.json").write_text(
            '{"codebase_version": "v3.0", "fps": 30}', encoding="utf-8",
        )
        data = dataset / "data" / "chunk-000"
        data.mkdir(parents=True)
        readers = {}
        for name, columns in (
            ("file-000.parquet", {"episode_index": [0], "action": [[0.0]]}),
            ("file-001.parquet", {"episode_index": [1], "action": [[0.0]], "frame_index": [None]}),
        ):
            path = data / name
            path.touch()
            parquet = MagicMock()
            parquet.__enter__.return_value.schema_arrow.names = list(columns)
            batch = MagicMock()
            batch.to_pydict.return_value = columns
            parquet.__enter__.return_value.iter_batches.return_value = [batch]
            readers[path] = parquet

        pq = SimpleNamespace(ParquetFile=readers.__getitem__)
        with patch.dict(sys.modules, {
            "numpy": SimpleNamespace(), "pyarrow": SimpleNamespace(parquet=pq), "pyarrow.parquet": pq,
        }):
            report = dq.analyze_dataset(dataset)
        episodes = {episode["episode_index"]: episode for episode in report["episodes"]}
        self.assertEqual(episodes[0]["non_monotonic_frames"], 0)
        self.assertEqual(episodes[1]["non_monotonic_frames"], 1)

    def test_09_stage5_hardening_regressions(self):
        base = Path(self.tmpdir.name)

        # H1: malformed metric line never crashes _ingest_line; reader failure on live proc enters FAULT and keeps camera locked
        sess = ss.Session(
            session_id="s_h1", stage="train", mode="standard", variant_id="v1",
            cmd=["echo"], log_file=base / "h1.log", tmp_files=[], uses_camera=True,
        )
        self.server.session_mgr._ingest_line(sess, "step:100 epch:0.1 loss:1e- lr:bad")
        self.server.session_mgr._ingest_line(sess, "step:200 epch:0.2 loss:1e999")
        self.server.session_mgr._ingest_line(sess, "step:300 epch:0.3 loss:0.25")
        self.assertEqual(len(sess.metrics), 1)
        self.assertEqual(sess.metrics[0]["step"], 300)

        mgr = ss.SessionManager(log_dir=base / "h1_logs")
        mgr.camera_res.acquire_session("s_fault")
        stub_proc = MagicMock()
        stub_proc.pid = 999999
        stub_proc.poll.return_value = None
        stub_proc.wait.side_effect = ss.subprocess.TimeoutExpired(cmd=["x"], timeout=1.0)
        fault_sess = ss.Session(
            session_id="s_fault", stage="record", mode="standard", variant_id="",
            cmd=["x"], log_file=base / "h1_logs" / "f.log", tmp_files=[], uses_camera=True,
        )
        fault_sess.proc = stub_proc
        fault_sess.pgid = 999999
        fault_sess.lifecycle = "RUNNING"
        mgr._current = fault_sess
        bad_log_handle = MagicMock()
        bad_log_handle.write.side_effect = OSError("disk full")
        with patch.object(ss.select, "select", side_effect=OSError("bad fd")), \
             patch.object(ss, "_terminate_and_reap", return_value=(False, -1)):
            mgr._reader_loop(fault_sess, -1, bad_log_handle)
        self.assertEqual(fault_sess.lifecycle, "FAULT")
        self.assertTrue(fault_sess.snapshot()["running"])
        # Camera MUST remain reserved when child could not be confirmed stopped!
        with self.assertRaises(RuntimeError):
            mgr.camera_res.acquire_session("other_session")

        # H2 + H3: input closed gate on stop() blocks send_action; oversized payload rejected; partial non-blocking writes loop cleanly
        mgr2 = ss.SessionManager(log_dir=base / "h2_logs")
        s2 = ss.Session(
            session_id="s_h2", stage="rollout", mode="standard", variant_id="v1",
            cmd=["x"], log_file=base / "h2_logs" / "r.log", tmp_files=[],
        )
        s2.lifecycle = "RUNNING"
        s2.master_fd = 123
        s2.rollout_state["ready"] = True
        mgr2._current = s2
        # Oversized interactive text > MAX_INTERACTIVE_BYTES rejected
        with self.assertRaisesRegex(ValueError, "交互指令过长"):
            mgr2.send_action(session_id="s_h2", action="set_task", text="a" * (ss.MAX_INTERACTIVE_BYTES + 10))
        # Partial write + EAGAIN recovery writes full payload
        written = bytearray()
        calls = [0]
        def fake_write(fd, data):
            calls[0] += 1
            if calls[0] == 1:
                raise BlockingIOError(ss.errno.EAGAIN, "would block")
            chunk = bytes(data)[:4]
            written.extend(chunk)
            return len(chunk)
        with patch.object(ss.select, "select", return_value=([], [123], [])), \
             patch.object(ss.os, "write", side_effect=fake_write):
            res = mgr2.send_action(session_id="s_h2", action="set_task", text="pick sponge")
        self.assertTrue(res["ok"])
        self.assertEqual(bytes(written), b"/subtask pick sponge\n")
        # Closing input gate (as stop() does) immediately rejects queued send_action
        with s2._fd_lock:
            s2._input_closed = True
        with self.assertRaisesRegex(RuntimeError, "交互会话已停止或结束"):
            mgr2.send_action(session_id="s_h2", action="start")

        # M1: start_command failure cleans up passed tmp_files even when failing early
        tmp_f = base / "leaked_plan.json"
        tmp_f.write_text("{}", encoding="utf-8")
        with patch.object(ss, "HAS_PTY", False):
            with self.assertRaises(RuntimeError):
                mgr2.start_command([sys.executable, "-c", "pass"], stage="check", tmp_files=[tmp_f])
        self.assertFalse(tmp_f.exists())

        # H5 + M3: pi05_merge rejects NaN/Inf/1e999/missing type, and checks adapter_config.json + pretrained_path for LoRA
        ma, mb = base / "ma", base / "mb"
        ma.mkdir(); mb.mkdir()
        header = b'{"w":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}'
        for d in (ma, mb):
            (d / "model.safetensors").write_bytes(len(header).to_bytes(8, "little") + header + bytes(4))
        # M3: NaN / Infinity / overflow 1e999 / missing type
        for bad_cfg in (
            '{"type":"pi05","x":NaN}',
            '{"type":"pi05","x":Infinity}',
            '{"type":"pi05","x":1e999}',
            '{"chunk_size":50}',
        ):
            (ma / "config.json").write_text('{"type":"pi05"}', encoding="utf-8")
            (mb / "config.json").write_text(bad_cfg, encoding="utf-8")
            with self.assertRaises(ValueError):
                pm.inspect_merge(ma, mb, base / "m_out_m3", alpha=0.5)
        # H5: LoRA adapter checkpoints require identical adapter_config.json and pretrained_path
        la, lb = base / "la", base / "lb"
        la.mkdir(); lb.mkdir()
        for d in (la, lb):
            (d / "adapter_model.safetensors").write_bytes(len(header).to_bytes(8, "little") + header + bytes(4))
            (d / "config.json").write_text(json.dumps({"type": "pi05", "pretrained_path": "/base/a"}), encoding="utf-8")
            (d / "adapter_config.json").write_text(json.dumps({"r": 16, "lora_alpha": 32, "target_modules": ["q_proj"]}), encoding="utf-8")
        # Mismatched adapter_config.json rejected
        (lb / "adapter_config.json").write_text(json.dumps({"r": 8, "lora_alpha": 32, "target_modules": ["q_proj"]}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "adapter_config.json"):
            pm.inspect_merge(la, lb, base / "m_out_h5a", alpha=0.5)
        # Matching adapter_config.json but different pretrained_path rejected for adapters
        (lb / "adapter_config.json").write_text(json.dumps({"r": 16, "lora_alpha": 32, "target_modules": ["q_proj"]}), encoding="utf-8")
        (lb / "config.json").write_text(json.dumps({"type": "pi05", "pretrained_path": "/base/b"}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "pretrained_path"):
            pm.inspect_merge(la, lb, base / "m_out_h5b", alpha=0.5)

        # M5 + M6: dataset_quality flags negative/float/gap frame_index AND cross-shard partial missing frame_index
        ds = (base / "ds_m56").resolve()
        (ds / "meta").mkdir(parents=True)
        (ds / "meta" / "info.json").write_text('{"codebase_version":"v3.0","fps":30}', encoding="utf-8")
        dchunk = ds / "data" / "chunk-000"
        dchunk.mkdir(parents=True)
        readers = {}
        shard_specs = (
            ("file-000.parquet", {"episode_index": [0, 0, 0], "action": [[], [], []], "frame_index": [-1, 0.5, 5]}),
            ("file-001.parquet", {"episode_index": [1], "action": [[]], "frame_index": [0]}),
            ("file-002.parquet", {"episode_index": [1], "action": [[]]}),  # missing frame_index for ep 1's second shard!
        )
        for name, cols in shard_specs:
            p = dchunk / name
            p.touch()
            pq_mock = MagicMock()
            pq_mock.__enter__.return_value.schema_arrow.names = list(cols)
            batch = MagicMock()
            batch.to_pydict.return_value = cols
            pq_mock.__enter__.return_value.iter_batches.return_value = [batch]
            readers[p] = pq_mock
        pq_ns = SimpleNamespace(ParquetFile=readers.__getitem__)
        with patch.dict(sys.modules, {"numpy": SimpleNamespace(), "pyarrow": SimpleNamespace(parquet=pq_ns), "pyarrow.parquet": pq_ns}):
            rep = dq.analyze_dataset(ds)
        eps = {e["episode_index"]: e for e in rep["episodes"]}
        self.assertGreaterEqual(eps[0]["non_monotonic_frames"], 3)
        self.assertTrue(any("非法/非整数/负值" in f for f in eps[0]["flags"]))
        self.assertTrue(any("跳号/起点错位" in f for f in eps[0]["flags"]))
        self.assertEqual(eps[0]["status"], "EXCLUDE")
        self.assertTrue(eps[1]["partial_frame_col"])
        self.assertTrue(any("帧索引覆盖不完整" in f for f in eps[1]["flags"]))
        self.assertEqual(eps[1]["status"], "EXCLUDE")

    def test_07_dataset_quality_nan_inf_single_frame_multi_robot_and_real_50ep(self):
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ImportError:
            self.skipTest("pyarrow not installed in current test python")

        # Synthetic edge-case dataset: ep 0 clean, ep 1 NaN action, ep 2 NaN timestamp, ep 3 single-frame
        syn = Path(self.tmpdir.name) / "syn_ds"
        (syn / "meta").mkdir(parents=True)
        (syn / "data" / "chunk-000").mkdir(parents=True)
        info = {
            "codebase_version": "v3.0",
            "robot_type": "piper_follower",
            "fps": 30,
            "total_episodes": 6,
            "features": {
                "action": {"shape": [7], "names": ["j1.pos", "j2.pos", "j3.pos", "j4.pos", "j5.pos", "j6.pos", "gripper.pos"]},
                "observation.state": {"shape": [7], "names": ["j1.pos", "j2.pos", "j3.pos", "j4.pos", "j5.pos", "j6.pos", "gripper.pos"]},
            },
        }
        (syn / "meta" / "info.json").write_text(json.dumps(info), encoding="utf-8")

        rows_ep, rows_fr, rows_ts, rows_ac = [], [], [], []
        # ep 0: clean 30 frames in radians (0.0 -> 1.0)
        for i in range(30):
            v = i / 30.0
            rows_ep.append(0); rows_fr.append(i); rows_ts.append(i / 30.0); rows_ac.append([v, v, v, v, v, v, v])
        # ep 1: one NaN action
        for i in range(30):
            v = i / 30.0
            rows_ep.append(1); rows_fr.append(i); rows_ts.append(i / 30.0); rows_ac.append([float("nan") if i == 5 else v, v, v, v, v, v, v])
        # ep 2: one NaN timestamp
        for i in range(30):
            v = i / 30.0
            rows_ep.append(2); rows_fr.append(i); rows_ts.append(float("nan") if i == 10 else i / 30.0); rows_ac.append([v, v, v, v, v, v, v])
        # ep 3: single frame
        rows_ep.append(3); rows_fr.append(0); rows_ts.append(0.0); rows_ac.append([0.1] * 7)
        # ep 4: duplicate, backward, missing and non-finite frame indices
        for i in range(30):
            rows_ep.append(4)
            rows_fr.append({4: 3, 8: 2, 12: None, 16: float("inf")}.get(i, i))
            rows_ts.append(i / 30.0)
            rows_ac.append([i / 30.0] * 7)

        tbl = pa.table({"episode_index": rows_ep, "frame_index": rows_fr, "timestamp": rows_ts, "action": rows_ac})
        pq.write_table(tbl, syn / "data" / "chunk-000" / "file-000.parquet")
        pq.write_table(pa.table({
            "episode_index": [5] * 30,
            "timestamp": [i / 30.0 for i in range(30)],
            "action": [[i / 30.0] * 7 for i in range(30)],
        }), syn / "data" / "chunk-000" / "file-001.parquet")

        rep = dq.analyze_dataset(syn)
        # Strict RFC 8259 JSON serialization MUST succeed without NaN/Inf
        serialized = json.dumps(rep, allow_nan=False)
        self.assertTrue(serialized)
        self.assertEqual(rep["unit_mode"], "rad_or_normalized")
        self.assertEqual(rep["total_episodes"], 6)
        self.assertEqual(rep["total_frames"], 151)  # includes 1-frame ep 3
        ep_map = {e["episode_index"]: e for e in rep["episodes"]}
        self.assertEqual(ep_map[0]["status"], "PASS")
        self.assertEqual(ep_map[1]["status"], "EXCLUDE")
        self.assertEqual(ep_map[1]["non_finite"], 1)  # NOT double-counted!
        self.assertEqual(ep_map[2]["status"], "EXCLUDE")  # NaN timestamp NEVER passes!
        self.assertEqual(ep_map[3]["status"], "EXCLUDE")
        self.assertEqual(ep_map[0]["non_monotonic_frames"], 0)
        self.assertEqual(ep_map[4]["non_monotonic_frames"], 4)
        self.assertEqual(ep_map[4]["status"], "EXCLUDE")
        self.assertTrue(any("帧索引" in flag for flag in ep_map[4]["flags"]))
        self.assertEqual(ep_map[5]["non_monotonic_frames"], 0)
        self.assertEqual(ep_map[5]["status"], "PASS")

        # Optional real dataset check when ROBOTFLOW_TEST_DATASET is provided in local environment
        real_env = (os.environ.get("ROBOTFLOW_TEST_DATASET") or "").strip()
        real_ds = Path(real_env).expanduser() if real_env else None
        if real_ds and (real_ds / "meta" / "info.json").is_file():
            code, rrep = _http_json(self.base, "/api/dataset/audit-quality", {"datasetRoot": str(real_ds)}, token=self.token, origin=self.base)
            self.assertEqual(code, 200)
            self.assertGreater(rrep["total_episodes"], 0)
            self.assertGreater(rrep["total_frames"], 0)
            self.assertGreater(rrep["overall_score"], 0)

            code, info_d = _http_json(self.base, "/api/dataset/inspect-dir", {"datasetRoot": str(real_ds)}, token=self.token, origin=self.base)
            self.assertEqual(code, 200)
            self.assertTrue(info_d["exists"] and info_d["has_info"])
            self.assertEqual(info_d["total_episodes"], rrep["total_episodes"])

    def test_08_real_lerobot_record_and_teleop_draccus_parse_and_extra_allowlist(self):
        plan = json.loads((ROOT / "examples" / "so101-three-models.json").read_text(encoding="utf-8"))
        plan["collection"].update({
            "displayData": True,
            "displayMode": "foxglove",
            "displayPort": 8766,
            "displayFps": 15,
            "displayCompressed": True,
            "playSounds": True,
            "resume": True,
            "streamingEncoding": True,
            "videoEncodingBatchSize": 3,
            "imageWriterThreads": 4,
            "imageWriterProcesses": 1,
            "extraArgs": ["--dataset.encoder_threads=2", "--dataset.rgb_encoder.crf=23"],
        })
        # Disallowed extraArgs MUST be rejected
        for forbidden in ("--manual_episode_control=false", "--resume=true", "--robot.use_degrees=false", "--dataset.push_to_hub=true"):
            bad = copy.deepcopy(plan)
            bad["collection"]["extraArgs"] = [forbidden]
            with self.assertRaises(ValueError):
                rf.validate(bad)

        # Manual mode rejected on non-SO101
        biso = json.loads((ROOT / "examples" / "bi-so-three-models.json").read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            rf.apply_manual_record_flags(biso, rf.argv_for(biso, "record"))

        try:
            import draccus
            from lerobot.scripts.lerobot_record import RecordConfig
            from lerobot.scripts.lerobot_teleoperate import TeleoperateConfig
        except ImportError:
            self.skipTest("lerobot not installed in current test python")

        rec_cmd = rf.apply_manual_record_flags(plan, rf.argv_for(plan, "record"), unlimited=True)
        parsed_rec = draccus.parse(RecordConfig, args=[a for a in rec_cmd if a.startswith("--")])
        self.assertTrue(parsed_rec.manual_episode_control)
        self.assertTrue(parsed_rec.resume)
        self.assertTrue(parsed_rec.play_sounds)
        self.assertEqual(parsed_rec.display_mode, "foxglove")
        self.assertEqual(parsed_rec.display_port, 8766)
        self.assertEqual(parsed_rec.display_fps, 15)
        self.assertTrue(parsed_rec.display_compressed_images)
        self.assertTrue(parsed_rec.dataset.streaming_encoding)
        self.assertEqual(parsed_rec.dataset.video_encoding_batch_size, 3)
        self.assertEqual(parsed_rec.dataset.num_episodes, 0)

        tele_cmd = rf.argv_for(plan, "teleop")
        parsed_tele = draccus.parse(TeleoperateConfig, args=[a for a in tele_cmd if a.startswith("--")])
        self.assertEqual(parsed_tele.display_mode, "foxglove")
        self.assertEqual(parsed_tele.display_port, 8766)
        self.assertTrue(parsed_tele.display_compressed_images)


if __name__ == "__main__":
    unittest.main()
