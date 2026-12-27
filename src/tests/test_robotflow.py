"""Offline acceptance tests for RobotFlow v2, including hardware safety boundaries. Never sends a hardware command."""
import argparse
import copy
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build as rf_build
import robotflow as rf


def make_variant(policy_id, variant_id=None, optimizations=None, **overrides):
    spec = rf.POLICIES.get(policy_id) or {}
    v = {
        "variantId": variant_id or policy_id,
        "label": spec.get("title", policy_id),
        "policyId": policy_id,
        "base": spec.get("base", ""),
        "batch": spec.get("defaultBatch", 4),
        "steps": None,
        "saveFreq": None,
        "lr": spec.get("defaultLr"),
        "weightDecay": 1e-4,
        "gradClipNorm": 10.0,
        "optimizerType": spec.get("defaultOptimizer", "adamw"),
        "schedulerType": "",
        "chunkSize": spec.get("defaultChunkSize"),
        "nActionSteps": spec.get("defaultActionSteps"),
        "lossConfig": {},
        "renameMap": {},
        "optimizations": optimizations or [],
        "params": {},
        "rolloutParams": {},
    }
    v.update(overrides)
    return v


def plan(key="so101", platform="ubuntu"):
    p = rf.read_json(rf.HERE / "example.json")
    p["platform"] = platform
    p["hardware"] = key
    hw = rf.ROBOTS[key]
    ports_key = "defaultPortsUbuntu" if platform == "ubuntu" else "defaultPortsWindows"
    leaders_key = "defaultLeadersUbuntu" if platform == "ubuntu" else "defaultLeadersWindows"
    p["ports"] = list(hw.get(ports_key) or [])
    p["leaders"] = list(hw.get(leaders_key) or [])
    if hw.get("cameraDefaults"):
        p["cameras"] = copy.deepcopy(hw["cameraDefaults"])
    p["variants"] = [make_variant(m["id"]) for m in rf.CAT["policies"]]
    if key == "custom":
        p["custom"] = {
            "robot": "lab_arm",
            "teacher": "lab_leader",
            "state": ["a", "b", "c", "d"],
            "action": ["a", "b", "width"],
            "unit": "rad_mm",
            "tool": "positive_open",
            "space": "joint_position",
            "robotParams": {"port": "/dev/ttyACM9"},
            "teacherParams": {"port": "/dev/ttyACM10"},
        }
    return p


def sample(p):
    r = rf.robot_for(p)
    info = {
        "codebase_version": "v3.0",
        "robot_type": r["robot"],
        "fps": p["fps"],
        "total_episodes": 5,
        "features": {"task_index": {"shape": [1]}},
    }
    stats = {}
    for name, fields in [("action", r["action"]), ("observation.state", r["state"])]:
        info["features"][name] = {"shape": [len(fields)], "names": list(fields)}
        stats[name] = {
            k: [v] * len(fields)
            for k, v in [("min", -1.0), ("max", 1.0), ("mean", 0.0), ("std", 0.2), ("q01", -0.9), ("q99", 0.9)]
        }
    for cam in p["cameras"]:
        info["features"]["observation.images." + cam["key"]] = {"shape": [cam["height"], cam["width"], 3]}
    return info, stats


def flags(execute=True, confirmed=True, **kwargs):
    ns = argparse.Namespace(
        episode=0,
        execute=execute,
        reviewed_fast=False,
        fast_trust_flag=False,
        checkpoint="last",
        op=None,
        confirm_device="so101-arm01-v1" if confirmed else None,
    )
    for k, v in kwargs.items():
        setattr(ns, k, v)
    return ns


def tiny_weights(path):
    import struct
    header = json.dumps({"x":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}).encode()
    header += b" " * (-len(header) % 8)
    path.write_bytes(struct.pack("<Q",len(header)) + header + bytes(4))


def create_dataset_dir(root: Path, p, info=None, stats=None):
    (root / "meta").mkdir(parents=True, exist_ok=True)
    (root / "data").mkdir(exist_ok=True)
    (root / "data" / "chunk-000.parquet").write_bytes(b"PAR1")
    if info is None or stats is None:
        info, stats = sample(p)
    (root / "meta" / "info.json").write_text(json.dumps(info), encoding="utf-8")
    (root / "meta" / "stats.json").write_text(json.dumps(stats), encoding="utf-8")
    return info, stats


class OfflineV2(unittest.TestCase):
    def test_01_registry_merge_catalog(self):
        cat = rf_build.merge_catalog()
        self.assertEqual(cat["schema"], 2)
        self.assertEqual(len(cat["hardware"]), 10)
        self.assertEqual(len(cat["policies"]), 9)
        self.assertEqual(len(cat["optimizations"]), 19)
        self.assertEqual(len(cat["dataOps"]), 8)
        self.assertGreaterEqual(len(cat["references"]), 10)

    def test_02_recipe_matrix_10_hardware_x_9_policies(self):
        total = 0
        for key in rf.ROBOTS:
            p = plan(key)
            res = rf.inspect_meta(p, *sample(p))
            self.assertFalse(res["data"] or res["hardware"] or any(res["variants"].values()), f"failed for {key}: {res}")
            for v in p["variants"]:
                train_cmd = rf.argv_for(p, "train", v)
                self.assertIn("--policy.type=" + v["policyId"], train_cmd)
                self.assertIn("--policy.push_to_hub=false", train_cmd)
                self.assertFalse(any(x.startswith("--robot") for x in train_cmd))
                roll_cmd = rf.argv_for(p, "rollout", v)
                self.assertIn("--robot.type=" + rf.robot_for(p)["robot"], roll_cmd)
                total += 1
        self.assertEqual(total, 90)

    def test_03_migrate_v1_plan_lossless(self):
        v1 = {
            "schema": 1,
            "run": "legacy_run",
            "hardware": "so101",
            "deviceId": "arm01",
            "calibration": "v1",
            "ports": ["COM3"],
            "leaders": ["COM4"],
            "custom": {
                "robot": "", "teacher": "", "robotParams": {}, "teacherParams": {},
                "state": [], "action": [], "unit": "", "space": "", "tool": "",
            },
            "cameras": [{"key": "front", "index": "0", "width": 640, "height": 480}],
            "task": "把方块放到托盘",
            "dataset": "local/so101_v1",
            "root": "datasets/so101_v1",
            "fps": 30,
            "episodes": 15,
            "steps": 12000,
            "seed": 7,
            "device": "cuda",
            "duration": 25,
            "policies": [
                {"id": "act", "base": "", "batch": 8, "params": {}},
                {"id": "pi05", "base": "lerobot/pi05_base", "batch": 2, "params": {}},
            ],
            "results": [{"model": "act", "protocol": "p1", "trials": 10, "success": 8, "interventions": 1}],
        }
        migrated = rf.validate(v1)
        self.assertEqual(migrated["schema"], 2)
        self.assertEqual(migrated["platform"], "windows")
        self.assertEqual(migrated["training"]["steps"], 12000)
        self.assertEqual([v["variantId"] for v in migrated["variants"]], ["act", "pi05"])
        self.assertEqual(migrated["results"][0]["variantId"], "act")
        self.assertEqual(migrated["cameras"][0]["type"], "opencv")

    def test_04_same_policy_multiple_variants_coexist(self):
        p = plan("so101")
        p["variants"] = [
            make_variant("pi05", variant_id="pi05_vanilla"),
            make_variant(
                "pi05",
                variant_id="pi05_rtc_guided",
                optimizations=[{"id": "rtc_guided", "params": {"execution_horizon": 12, "max_guidance_weight": 8.5, "prefix_attention_schedule": "LINEAR"}}],
            ),
            make_variant(
                "pi05",
                variant_id="pi05_rtc_trained",
                steps=30000,
                saveFreq=10000,
                optimizations=[
                    {"id": "rtc_trained", "params": {"rtc_training_max_delay": 10, "execution_horizon": 10, "prefix_attention_schedule": "EXP"}},
                    {"id": "train_perf_pack", "params": {"dtype": "bfloat16", "gradient_checkpointing": True, "compile_model": False}},
                ],
            ),
            make_variant(
                "pi05",
                variant_id="pi05_lora",
                optimizations=[{"id": "peft_lora", "params": {"r": 16, "lora_alpha": 32}}],
            ),
        ]
        rf.validate(p)
        cmd_guided = rf.argv_for(p, "rollout", p["variants"][1])
        self.assertIn("--inference.type=rtc", cmd_guided)
        self.assertIn("--inference.rtc.mode=guided", cmd_guided)
        self.assertIn("--inference.rtc.execution_horizon=12", cmd_guided)
        self.assertIn("--inference.rtc.prefix_attention_schedule=LINEAR", cmd_guided)

        cmd_trained_tr = rf.argv_for(p, "train", p["variants"][2])
        self.assertIn("--steps=30000", cmd_trained_tr)
        self.assertIn("--save_freq=10000", cmd_trained_tr)
        self.assertIn("--policy.rtc_training_max_delay=10", cmd_trained_tr)
        self.assertIn("--policy.dtype=bfloat16", cmd_trained_tr)
        self.assertIn("--policy.gradient_checkpointing=true", cmd_trained_tr)

        cmd_trained_ro = rf.argv_for(p, "rollout", p["variants"][2], checkpoint="10000")
        self.assertIn("--inference.rtc.mode=trained", cmd_trained_ro)
        self.assertTrue(any("010000" in x for x in cmd_trained_ro))

        cmd_lora = rf.argv_for(p, "train", p["variants"][3])
        self.assertIn("--peft.method_type=LORA", cmd_lora)
        self.assertIn("--peft.r=16", cmd_lora)
        self.assertIn("--peft.lora_alpha=32", cmd_lora)

    def test_05_optimization_conflicts_blocked(self):
        p = plan("so101")
        p["variants"] = [
            make_variant("pi05", variant_id="bad_rtc", optimizations=[{"id": "rtc_guided", "params": {}}, {"id": "rtc_trained", "params": {}}])
        ]
        with self.assertRaisesRegex(ValueError, "互斥"):
            rf.validate(p)

        p["variants"] = [
            make_variant("pi05", variant_id="bad_remote", optimizations=[{"id": "rtc_trained", "params": {}}, {"id": "remote_server", "params": {}}])
        ]
        with self.assertRaisesRegex(ValueError, "互斥"):
            rf.validate(p)

    def test_06_optimization_applicability_blocked(self):
        p = plan("so101")
        p["variants"] = [make_variant("act", optimizations=[{"id": "rtc_guided", "params": {}}])]
        with self.assertRaisesRegex(ValueError, "不适用于策略"):
            rf.validate(p)

    def test_07_temporal_ensembling_enforces_action_steps_one(self):
        p = plan("so101")
        # Explicit nActionSteps != 1 must be rejected
        p["variants"] = [make_variant("act", nActionSteps=10, optimizations=[{"id": "temporal_ensembling", "params": {"temporal_ensemble_coeff": 0.01}}])]
        with self.assertRaisesRegex(ValueError, "nActionSteps 必须为 1"):
            rf.validate(p)

        # Unset nActionSteps resolves to 1 without mutating input
        p["variants"] = [make_variant("act", nActionSteps=None, optimizations=[{"id": "temporal_ensembling", "params": {"temporal_ensemble_coeff": 0.02}}])]
        cmd = rf.argv_for(p, "train", p["variants"][0])
        self.assertIn("--policy.n_action_steps=1", cmd)
        self.assertIn("--policy.temporal_ensemble_coeff=0.02", cmd)
        self.assertIsNone(p["variants"][0]["nActionSteps"])

    def test_08_ddim_and_chunk_size_keys_per_policy(self):
        p = plan("so101")
        v_diff = make_variant("diffusion", chunkSize=16, nActionSteps=8, optimizations=[{"id": "ddim_fast", "params": {"num_inference_steps": 12}}])
        v_vq = make_variant("vqbet", chunkSize=5, nActionSteps=5)
        p["variants"] = [v_diff, v_vq]
        c_diff = rf.argv_for(p, "train", v_diff)
        self.assertIn("--policy.horizon=16", c_diff)
        self.assertIn("--policy.n_action_steps=8", c_diff)
        self.assertIn("--policy.noise_scheduler_type=DDIM", c_diff)
        self.assertIn("--policy.num_inference_steps=12", c_diff)
        c_vq = rf.argv_for(p, "train", v_vq)
        self.assertIn("--policy.action_chunk_size=5", c_vq)

    def test_09_chunk_relational_constraints(self):
        p = plan("so101")
        p["variants"] = [
            make_variant("pi05", chunkSize=10, nActionSteps=10, optimizations=[{"id": "rtc_trained", "params": {"rtc_training_max_delay": 10}}])
        ]
        with self.assertRaisesRegex(ValueError, "严格小于分块长度"):
            rf.validate(p)

    def test_10_image_aug_and_dagger_and_remote_server(self):
        p = plan("so101")
        v_dag = make_variant(
            "act",
            variant_id="act_dagger",
            optimizations=[
                {"id": "image_aug", "params": {"max_num_transforms": 2}},
                {"id": "rollout_dagger", "params": {"mode": "dagger"}},
            ],
        )
        v_rem = make_variant(
            "pi05",
            variant_id="pi05_remote",
            optimizations=[{"id": "remote_server", "params": {"endpoint": "tcp://192.168.1.10:7447", "deployment": "pi05_srv"}}],
        )
        p["variants"] = [v_dag, v_rem]
        tr_dag = rf.argv_for(p, "train", v_dag)
        self.assertIn("--dataset.image_transforms.enable=true", tr_dag)
        self.assertIn("--dataset.image_transforms.max_num_transforms=2", tr_dag)
        ro_dag = rf.argv_for(p, "rollout", v_dag)
        self.assertIn("--strategy.type=dagger", ro_dag)
        self.assertTrue(any(x.startswith("--teleop.type=") for x in ro_dag))

        ro_rem = rf.argv_for(p, "rollout", v_rem)
        self.assertIn("--inference.type=remote", ro_rem)
        self.assertIn("--inference.endpoint=tcp/192.168.1.10:7447", ro_rem)
        self.assertFalse(any(x.startswith("--policy.path=") for x in ro_rem))
        srv_cmd = rf.argv_for(p, "policy-server", v_rem, checkpoint="5000")
        self.assertEqual(srv_cmd[0], "lerobot-policy-server")
        srv_cfg = rf.policy_server_config(p, v_rem, "5000")
        self.assertEqual(srv_cfg["zenoh"]["listen_endpoints"], ["tcp/192.168.1.10:7447"])
        self.assertTrue(srv_cfg["features"])
        self.assertEqual(srv_cfg["execution"]["action_fps"],p["fps"])
        self.assertIn("005000", srv_cfg["model"]["repo_or_path"])

    def test_11_multimodal_cameras_realsense_and_custom(self):
        p = plan("so101")
        p["cameras"] = [
            {"key": "front", "type": "opencv", "index": "/dev/v4l/by-id/usb-cam0", "width": 640, "height": 480, "fps": 30, "useDepth": False, "extraParams": {}},
            {"key": "wrist", "type": "intelrealsense", "index": "23456789", "width": 640, "height": 480, "fps": 15, "useDepth": True, "extraParams": {}},
            {"key": "tactile", "type": "custom", "index": "2", "width": 320, "height": 240, "fps": None, "useDepth": False, "extraParams": {"driver_type": "gelsight", "exposure": 50}},
        ]
        cams = rf.cameras(p)
        self.assertEqual(cams["front"]["index_or_path"], "/dev/v4l/by-id/usb-cam0")
        self.assertEqual(cams["wrist"]["type"], "intelrealsense")
        self.assertEqual(cams["wrist"]["serial_number_or_name"], "23456789")
        self.assertTrue(cams["wrist"]["use_depth"])
        self.assertEqual(cams["wrist"]["fps"], 15)
        self.assertEqual(cams["tactile"]["type"], "gelsight")
        self.assertEqual(cams["tactile"]["fps"], 30)
        self.assertIn("intelrealsense", rf.required_extras(p))

    def test_12_openarm_and_piper_can_setup(self):
        p_oa = plan("openarm")
        b_oa = rf.ubuntu_setup_bundle(p_oa)
        self.assertIn("fd on", b_oa["files"]["can_setup.sh"])
        self.assertNotIn("\r", b_oa["files"]["can_setup.sh"])
        self.assertNotIn("\r", b_oa["files"]["ubuntu_setup.sh"])
        self.assertNotIn("\r", b_oa["files"]["99-robotflow.rules"])

        p_piper = plan("piper")
        b_piper = rf.ubuntu_setup_bundle(p_piper)
        self.assertNotIn("fd on", b_piper["files"]["can_setup.sh"])
        self.assertIn("bitrate 1000000", b_piper["files"]["can_setup.sh"])

    def test_13_ubuntu_setup_extras_and_lf_write(self):
        p = plan("so101")
        p["variants"] = [
            make_variant("pi05", variant_id="pi05_lora", optimizations=[{"id": "peft_lora", "params": {}}]),
            make_variant("smolvla", variant_id="smolvla_remote", optimizations=[{"id": "remote_server", "params": {}}]),
        ]
        extras = rf.required_extras(p)
        for need_ex in ("core_scripts", "training", "feetech", "pi", "peft", "smolvla", "remote"):
            self.assertIn(need_ex, extras)
        with tempfile.TemporaryDirectory() as tmp:
            written = rf.write_ubuntu_setup(p, tmp)
            self.assertEqual(len(written), 3)
            for fp in written:
                raw_bytes = Path(fp).read_bytes()
                self.assertNotIn(b"\r\n", raw_bytes, f"{fp} should use LF line endings")
            with self.assertRaisesRegex(ValueError, "拒绝覆盖"):
                rf.write_ubuntu_setup(p, tmp)

    def test_14_custom_catalog_and_external_registry_injection(self):
        ext = {
            "hardware": [{
                "key": "ur5e_custom",
                "title": "UR5e Lab",
                "desc": "6 轴工业臂",
                "category": "工业与人形",
                "robot": "ur5e_follower",
                "teacher": "",
                "driver": "",
                "bus": "ethernet",
                "unit": "rad",
                "space": "joint_position",
                "tool": "robotiq_2f85",
                "state": ["j1", "j2", "j3", "j4", "j5", "j6", "g"],
                "action": ["j1", "j2", "j3", "j4", "j5", "j6", "g"],
                "portKeys": [],
                "role": "工业臂",
            }],
            "policies": [{
                "id": "openpi_bridge",
                "title": "OpenPI Bridge",
                "family": "vla",
                "kind": "视觉语言动作",
                "base": "openpi/pi05_droid",
                "extra": "",
                "stats": ["q01", "q99"],
                "language": True,
                "defaultBatch": 4,
            }],
            "optimizations": [{
                "id": "ema_custom",
                "title": "EMA 权重平均",
                "stage": "train",
                "applicablePolicies": ["*"],
                "conflictsWith": [],
                "extraDeps": [],
                "params": [{"key": "ema_decay", "type": "float", "default": 0.995, "min": 0.5, "max": 0.9999, "cliTarget": "train", "cliFlag": "--policy.ema_decay"}],
            }],
        }
        p = plan("so101")
        p["hardware"] = "ur5e_custom"
        p["ports"], p["leaders"] = [], []
        p["variants"] = [make_variant("openpi_bridge", variant_id="openpi_ema", base="openpi/pi05_droid", optimizations=[{"id": "ema_custom", "params": {"ema_decay": 0.999}}])]
        # Without ext registry, fails
        with self.assertRaises(ValueError):
            rf.validate(p)
        # With ext registry, succeeds without mutating global CAT
        cmd = rf.argv_for(p, "train", p["variants"][0], cat=rf.merge_catalog(rf.CAT, ext))
        self.assertIn("--policy.type=openpi_bridge", cmd)
        self.assertIn("--policy.ema_decay=0.999", cmd)
        self.assertNotIn("ur5e_custom", rf.ROBOTS)

        # Embedded inside plan.customCatalog also works automatically
        p["customCatalog"] = ext
        cmd2 = rf.argv_for(p, "train", p["variants"][0])
        self.assertIn("--policy.ema_decay=0.999", cmd2)

    def test_15_rename_map_and_zero_std_diagnostics(self):
        p = plan("so101")
        p["dataPipeline"]["renameMap"] = {"observation.images.side": "observation.images.wrist"}
        p["variants"] = [make_variant("groot",base="local/converted_groot")]
        info, stats = sample(p)
        stats["action"]["std"][5] = 0.0
        res = rf.inspect_meta(p, info, stats)
        self.assertFalse(res["variants"]["groot"])
        self.assertEqual(res["stats_summary"]["action"]["zero_std_dims"][0]["name"], "gripper.pos")
        self.assertTrue(any("零方差" in n for n in res["notes"]))
        # Without renameMap, groot notes missing expected wrist view
        p["dataPipeline"]["renameMap"] = {}
        res2 = rf.inspect_meta(p, info, stats)
        self.assertTrue(any("wrist" in n for n in res2["notes"]))
        tr = rf.argv_for(p, "train", p["variants"][0])
        self.assertFalse(any(x.startswith("--rename_map=") for x in tr))
        p["variants"][0]["renameMap"] = {"observation.images.side": "observation.images.wrist"}
        tr2 = rf.argv_for(p, "train", p["variants"][0])
        self.assertTrue(any(x.startswith("--rename_map=") and "wrist" in x for x in tr2))

    @patch("robotflow.shutil.which", return_value="virtual-lerobot")
    @patch("robotflow.subprocess.run")
    @patch("robotflow.audit_payload", new=lambda *_: {"max_interval_s":.033,"video_files":0})
    def test_16_modify_tasks_isolates_original_dataset(self, proc, _which):
        p = plan("so101")
        p["dataPipeline"]["editOps"]["modifyTasksText"] = "抓起红色方块放到蓝色托盘"
        proc.return_value.returncode = 0
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            src = Path(tmp) / "ds"
            create_dataset_dir(src, p)
            orig_info = (src / "meta/info.json").read_text(encoding="utf-8")
            p["root"] = str(src)
            rf.dispatch(p, "edit-data", None, flags(op="modify_tasks"))
            target = src.with_name("ds_tasks")
            self.assertTrue(target.is_dir())
            # Command must point to the copy, never the original directory
            called_cmd = proc.call_args.args[0]
            self.assertIn(f"--root={target.resolve()}", called_cmd)
            self.assertNotIn(f"--root={src.resolve()}", called_cmd)
            self.assertEqual((src / "meta/info.json").read_text(encoding="utf-8"), orig_info)
            # Second invocation refuses overwrite
            with self.assertRaisesRegex(ValueError, "已存在"):
                rf.dispatch(p, "edit-data", None, flags(op="modify_tasks"))

    @patch("robotflow.subprocess.run")
    def test_17_edit_data_delete_episodes_bounds_and_all_ops(self, proc):
        p = plan("so101")
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            src = Path(tmp) / "ds"
            create_dataset_dir(src, p)  # total_episodes = 5
            p["root"] = str(src)
            p["dataPipeline"]["editOps"]["deleteEpisodes"] = "0,5"  # out of range
            with self.assertRaisesRegex(ValueError, "超出范围"):
                rf.dispatch(p, "edit-data", None, flags(op="delete_episodes"))

            p["dataPipeline"]["editOps"]["deleteEpisodes"] = "0,1,2,3,4"  # delete all
            with self.assertRaisesRegex(ValueError, "不能删除全部回合"):
                rf.dispatch(p, "edit-data", None, flags(op="delete_episodes"))

            p["dataPipeline"]["editOps"]["deleteEpisodes"] = "1,3"
            cmd_del = rf.argv_for(p, "edit-data", op="delete_episodes")
            self.assertIn("--operation.episode_indices=[1,3]", cmd_del)

            cmd_split = rf.argv_for(p, "edit-data", op="split")
            self.assertIn("--operation.type=split", cmd_split)

            p["dataPipeline"]["editOps"]["mergeRepoIds"] = ["local/a", "local/b"]
            cmd_merge = rf.argv_for(p, "edit-data", op="merge")
            self.assertIn("--operation.type=merge", cmd_merge)

            p["dataPipeline"]["editOps"]["removeFeatures"] = ["observation.images.aux"]
            cmd_rm = rf.argv_for(p, "edit-data", op="remove_features")
            self.assertIn("--operation.type=remove_feature", cmd_rm)

            p["dataPipeline"]["editOps"]["removeFeatures"] = ["action"]
            with self.assertRaisesRegex(ValueError, "不可移除核心字段"):
                rf.argv_for(p, "edit-data", op="remove_features")

            cmd_conv = rf.argv_for(p, "edit-data", op="convert_video")
            self.assertIn("--operation.type=convert_image_to_video", cmd_conv)
        proc.assert_not_called()

    def test_18_viz_and_find_tools(self):
        p = plan("so101")
        self.assertEqual(rf.argv_for(p, "find-port"), ["lerobot-find-port"])
        self.assertEqual(rf.argv_for(p, "find-cameras"), ["lerobot-find-cameras", "opencv"])
        viz_cmd = rf.argv_for(p, "viz", episode=3)
        self.assertEqual(viz_cmd[0], "lerobot-dataset-viz")
        self.assertIn("--episode-index=3", viz_cmd)
        self.assertIn("--mode=local", viz_cmd)

    def test_19_multi_checkpoint_binding_and_symlink_escape_guard(self):
        with tempfile.TemporaryDirectory() as tmp, patch("robotflow.output", return_value=Path(tmp)):
            p = plan("so101")
            p["variants"] = [make_variant("pi05", variant_id="pi05_rtc")]
            v = p["variants"][0]
            root = Path(tmp)
            cp10k = root / "checkpoints/010000/pretrained_model"
            cp10k.mkdir(parents=True)
            card = rf.frozen_card(p,v,["offline-test"],{"hardware":[],"deep_verified":True,
                "source_issue":"", "payload_digest":"a"*64})
            cfg = {
                "type": "pi05",
                "input_features": {
                    "observation.state": {"shape": [6]},
                    "observation.images.front": {"shape": [3, 480, 640]},
                    "observation.images.side": {"shape": [3, 480, 640]},
                },
                "output_features": {"action": {"shape": [6]}},
            }
            (cp10k / "config.json").write_text(json.dumps(cfg))
            (cp10k / "model.safetensors").touch()
            with self.assertRaisesRegex(ValueError, "为空"):
                rf.seal_checkpoints(root,card)
            tiny_weights(cp10k / "model.safetensors")
            self.assertEqual(rf.seal_checkpoints(root,card),["010000"])

            rf.check_checkpoint(p, v, checkpoint="10000")
            rf.check_checkpoint(p, v, checkpoint="010000")
            weight = cp10k / "model.safetensors"
            weight.write_bytes(weight.read_bytes()[:-1] + b"1")
            with self.assertRaisesRegex(ValueError,"内容与保存时不同"):
                rf.check_checkpoint(p,v,checkpoint="10000")
            with self.assertRaisesRegex(ValueError, "未找到检查点"):
                rf.check_checkpoint(p, v, checkpoint="20000")
            with self.assertRaisesRegex(ValueError, "checkpoint"):
                rf.normalize_checkpoint_name("../outside")

    def test_20_real_metadata_public_example(self):
        fixture = rf.read_json(rf.HERE / "web/public-example.json")
        p = plan("so100")
        p["cameras"][0]["key"] = "up"
        res = rf.inspect_meta(p, fixture["info"], fixture["stats"])
        self.assertFalse(res["hardware"])
        self.assertFalse(res["variants"]["act"])
        self.assertFalse(res["variants"]["diffusion"])
        self.assertIn("q01/q99", str(res["variants"]["pi05"]))

    def test_21_two_families_same_shape_not_interchangeable(self):
        a, b = plan("so101"), plan("koch")
        self.assertEqual(rf.contract(a)["action"], rf.contract(b)["action"])
        self.assertNotEqual(rf.contract(a)["unit"], rf.contract(b)["unit"])
        self.assertTrue(rf.inspect_meta(a, *sample(b))["hardware"])

    def test_22_nonfinite_and_inverted_stats(self):
        p = plan("so101")
        i, s = sample(p)
        s["action"]["q01"][0] = float("nan")
        r = rf.inspect_meta(p, i, s)
        self.assertTrue(r["variants"]["pi05"])
        self.assertFalse(r["variants"]["diffusion"])
        s["action"]["q01"][0] = 2.0  # > q99 (0.9)
        r2 = rf.inspect_meta(p, i, s)
        self.assertTrue(r2["variants"]["pi05"])
        self.assertIn("q01/q99", r2["stats_summary"]["action"]["inverted_bounds"])

    def test_23_protect_managed_options_and_injection(self):
        for bad in ["push_to_hub", "trust_remote_code", "path", "--help", "params=5", "type", "use_relative_actions"]:
            p = plan("so101")
            p["variants"][0]["params"] = {bad: True}
            with self.assertRaises(ValueError):
                rf.validate(p)
        for bad_r in ["policy", "robot", "inference", "--bad"]:
            p = plan("so101")
            p["variants"][0]["rolloutParams"] = {bad_r: "x"}
            with self.assertRaises(ValueError):
                rf.validate(p)
        for k, val in [("run", "../tmp"), ("fps", 0), ("leaders", ["/dev/ttyACM0"]), ("task", "")]:
            p = plan("so101")
            p[k] = val
            with self.assertRaises(ValueError):
                rf.validate(p)

    @patch("robotflow.subprocess.run")
    def test_24_preview_and_hardware_confirmation_and_fast_gate(self, proc):
        p = plan("so101")
        with redirect_stdout(io.StringIO()):
            for stage in rf.STAGES:
                rf.dispatch(p, stage, p["variants"][0], flags(execute=False))
            for stage in rf.MOTION:
                with self.assertRaises(ValueError):
                    rf.dispatch(p, stage, p["variants"][0], flags(execute=True, confirmed=False))
        proc.assert_not_called()

    @patch("robotflow.shutil.which", return_value="virtual-lerobot")
    @patch("robotflow.subprocess.run")
    def test_25_pi0_fast_requires_review_flag(self, proc, _which):
        p = plan("so101")
        v_fast = make_variant("pi0_fast")
        p["variants"] = [v_fast]
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            src = Path(tmp) / "ds"
            create_dataset_dir(src, p)
            p["root"] = str(src)
            with patch("robotflow.output", return_value=Path(tmp) / "out"):
                with self.assertRaisesRegex(ValueError, "--reviewed-fast"):
                    rf.dispatch(p, "train", v_fast, flags(execute=True, reviewed_fast=False))
        proc.assert_not_called()

    @patch("robotflow.shutil.which", return_value="virtual-lerobot")
    @patch("robotflow.subprocess.run")
    @patch("robotflow.audit_payload", new=lambda *_: {"max_interval_s":.033,"video_files":0})
    def test_26_training_dispatch_snapshot_v2(self, proc, _which):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            tmp = Path(tmp)
            p = plan("so101")
            p["variants"] = [
                make_variant("pi05", variant_id="pi05_rtc", optimizations=[{"id": "rtc_trained", "params": {"rtc_training_max_delay": 8}}])
            ]
            src = tmp / "data root"
            create_dataset_dir(src, p)
            p["root"] = str(src)
            proc.return_value.returncode = 0
            dest = tmp / "test-run"

            def fake_train(*_args, **_kwargs):
                goal = rf.resolve_variant(p,p["variants"][0])["steps"]
                directory = dest/"checkpoints"/rf.normalize_checkpoint_name(goal,goal)/"pretrained_model"
                directory.mkdir(parents=True)
                (directory/"config.json").write_text('{"type":"pi05"}',encoding="utf8")
                tiny_weights(directory/"model.safetensors")
                return proc.return_value

            proc.side_effect = fake_train
            with patch("robotflow.output", return_value=dest):
                rf.dispatch(p, "train", p["variants"][0], flags())
                proc.assert_called_once()
                self.assertIs(proc.call_args.kwargs["shell"], False)
                self.assertIn("--policy.rtc_training_max_delay=8", proc.call_args.args[0])
                snap = rf.read_json(dest / "robotflow.json")
                self.assertEqual(snap["binding"], rf.contract(p))
                self.assertEqual(snap["resolved"]["variantId"], "pi05_rtc")
                with self.assertRaises(ValueError):
                    rf.dispatch(p, "train", p["variants"][0], flags())
                proc.assert_called_once()

    def test_27_record_collection_flags(self):
        p = plan("so101")
        p["collection"]["episodeTimeS"] = 45
        p["collection"]["resetTimeS"] = 10
        p["collection"]["displayData"] = False
        cmd = rf.argv_for(p, "record")
        self.assertIn("--dataset.episode_time_s=45", cmd)
        self.assertIn("--dataset.reset_time_s=10", cmd)
        self.assertIn("--display_data=false", cmd)
        self.assertIn("--dataset.push_to_hub=false", cmd)

    def test_28_custom_without_teacher_blocks_teleop_allows_train(self):
        p = plan("custom")
        p["custom"]["teacher"] = ""
        v = make_variant("act", variant_id="act_custom")
        p["variants"] = [v]
        self.assertIn("--policy.type=act", rf.argv_for(p, "train", v))
        self.assertIn("--robot.port=/dev/ttyACM9", rf.argv_for(p, "rollout", v))
        with self.assertRaises(ValueError):
            rf.argv_for(p, "teleop")

    def test_29_stats_alias_and_symlink_protection(self):
        p = plan("so101")
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            src = Path(tmp) / "data"
            create_dataset_dir(src, p)
            p["root"] = str(src)
            args = rf.argv_for(p, "stats")
            self.assertIn("--operation.type=recompute_stats", args)
            self.assertIn("--operation.overwrite=false", args)
            src.with_name("data_stats").mkdir()
            with self.assertRaisesRegex(ValueError, "已存在"):
                rf.dispatch(p, "stats", None, flags())

    def test_30_cli_main_plan_doctor_ubuntu_setup(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc_doc = rf.main(["doctor"])
            rc_plan = rf.main(["plan"])
            rc_ub = rf.main(["ubuntu-setup"])
        self.assertEqual(rc_doc, 0)
        self.assertEqual(rc_plan, 0)
        self.assertEqual(rc_ub, 0)
        out = buf.getvalue()
        self.assertIn("pi05_rtc_trained", out)
        self.assertIn("99-robotflow.rules", out)

    def test_31_can_iface_shell_injection_blocked(self):
        p = plan("openarm")
        p["ports"] = ["can0; rm -rf /"]
        with self.assertRaisesRegex(ValueError, "CAN 接口名非法"):
            rf.ubuntu_setup_bundle(p)

    def test_32_ubuntu_lerobot_source_auto_switch_and_warning(self):
        # Pure classic SO-101 + ACT defaults to Seeed 0.7.1 when lerobotSource=auto
        p_classic = plan("so101")
        p_classic["variants"] = [make_variant("act")]
        b1 = rf.ubuntu_setup_bundle(p_classic)
        self.assertFalse(b1["use_upstream"])
        self.assertIn("Seeed-Projects/lerobot.git", b1["files"]["ubuntu_setup.sh"])
        self.assertFalse(b1["warnings"])

        # Enabling T-RTC or LoRA or GR00T switches auto -> huggingface/lerobot upstream
        p_rtc = plan("so101")
        p_rtc["variants"] = [make_variant("pi05", optimizations=[{"id": "rtc_trained", "params": {}}])]
        b2 = rf.ubuntu_setup_bundle(p_rtc)
        self.assertTrue(b2["use_upstream"])
        self.assertIn("huggingface/lerobot.git", b2["files"]["ubuntu_setup.sh"])

        # Forcing seeed_pinned with upstream optimization emits explicit compatibility warning
        p_rtc["ubuntu"]["lerobotSource"] = "seeed_pinned"
        b3 = rf.ubuntu_setup_bundle(p_rtc)
        self.assertFalse(b3["use_upstream"])
        self.assertTrue(b3["warnings"])

    @patch("robotflow.shutil.which", return_value=None)
    def test_33_modify_tasks_no_copy_when_cli_missing(self, _which):
        p = plan("so101")
        p["dataPipeline"]["editOps"]["modifyTasksText"] = "新任务标注"
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            src = Path(tmp) / "ds"
            create_dataset_dir(src, p)
            p["root"] = str(src)
            with self.assertRaisesRegex(ValueError, "未找到 lerobot-edit-dataset"):
                rf.dispatch(p, "edit-data", None, flags(op="modify_tasks"))
            self.assertFalse(src.with_name("ds_tasks").exists())

    @patch("robotflow.shutil.which", return_value="virtual-lerobot")
    @patch("robotflow.subprocess.run")
    def test_34_resume_adds_config_path_and_requires_existing_dir(self, proc, _which):
        p = plan("so101")
        p["training"]["resume"] = True
        v = make_variant("act")
        p["variants"] = [v]
        cmd = rf.argv_for(p, "train", v)
        self.assertIn("--resume=true", cmd)
        self.assertTrue(any(x.startswith("--config_path=") and x.endswith("train_config.json") for x in cmd))
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            src = Path(tmp) / "ds"
            create_dataset_dir(src, p)
            p["root"] = str(src)
            with patch("robotflow.output", return_value=Path(tmp) / "missing_out"):
                with self.assertRaisesRegex(ValueError, "必须存在已有输出目录"):
                    rf.dispatch(p, "train", v, flags())
        proc.assert_not_called()

    def test_35_check_checkpoint_blocks_untrained_rtc_trained_mode(self):
        with tempfile.TemporaryDirectory() as tmp, patch("robotflow.output", return_value=Path(tmp)):
            p = plan("so101")
            v_rtc = make_variant("pi05", variant_id="pi05_v", optimizations=[{"id": "rtc_trained", "params": {}}])
            p["variants"] = [v_rtc]
            root = Path(tmp)
            cp = root / "checkpoints/last/pretrained_model"
            cp.mkdir(parents=True)
            # Snapshot recorded WITHOUT rtc_trained
            (root / "robotflow.json").write_text(json.dumps({
                "binding": rf.contract(p),
                "dataset": p["dataset"],
                "variant": make_variant("pi05", variant_id="pi05_v"),
                "resolved": {"variantId": "pi05_v", "policyId": "pi05", "optimizations": []},
                "check": {"hardware": []},
            }))
            (cp / "config.json").write_text(json.dumps({
                "type": "pi05",
                "input_features": {
                    "observation.state": {"shape": [6]},
                    "observation.images.front": {"shape": [3, 480, 640]},
                    "observation.images.side": {"shape": [3, 480, 640]},
                },
                "output_features": {"action": {"shape": [6]}},
            }))
            (cp / "model.safetensors").touch()
            with self.assertRaisesRegex(ValueError, "未启用 T-RTC"):
                rf.check_checkpoint(p, v_rtc)


if __name__ == "__main__":
    unittest.main()
