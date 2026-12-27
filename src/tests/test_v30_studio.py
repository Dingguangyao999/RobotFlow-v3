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
        ns.out = Path("/tmp/srv_out")
        prep = rf.preflight_execution(plan_rt, "policy-server", plan_rt["variants"][0], ns)
        self.assertEqual(prep["cmd"][:4], ["/opt/env/bin/python", "-u", "-m", "lerobot.scripts.lerobot_policy_server"])
        self.assertIn("--config_path=/tmp/srv_out/policy_server.json", prep["cmd"])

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
            "total_episodes": 4,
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

        tbl = pa.table({"episode_index": rows_ep, "frame_index": rows_fr, "timestamp": rows_ts, "action": rows_ac})
        pq.write_table(tbl, syn / "data" / "chunk-000" / "file-000.parquet")

        rep = dq.analyze_dataset(syn)
        # Strict RFC 8259 JSON serialization MUST succeed without NaN/Inf
        serialized = json.dumps(rep, allow_nan=False)
        self.assertTrue(serialized)
        self.assertEqual(rep["unit_mode"], "rad_or_normalized")
        self.assertEqual(rep["total_episodes"], 4)
        self.assertEqual(rep["total_frames"], 91)  # includes 1-frame ep 3!
        ep_map = {e["episode_index"]: e for e in rep["episodes"]}
        self.assertEqual(ep_map[0]["status"], "PASS")
        self.assertEqual(ep_map[1]["status"], "EXCLUDE")
        self.assertEqual(ep_map[1]["non_finite"], 1)  # NOT double-counted!
        self.assertEqual(ep_map[2]["status"], "EXCLUDE")  # NaN timestamp NEVER passes!
        self.assertEqual(ep_map[3]["status"], "EXCLUDE")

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
