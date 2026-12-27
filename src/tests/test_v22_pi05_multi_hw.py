import copy
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import build as rf_build
import robotflow as rf


def load_pi05_suite():
    return json.loads((ROOT / "examples" / "pi05-optimization-suite.json").read_text(encoding="utf-8"))


class Version22Pi05AndMultiHardware(unittest.TestCase):
    def test_01_pi05_suite_validates_and_emits_all_five_variants(self):
        p = load_pi05_suite()
        norm = rf.validate(p)
        self.assertEqual(len(norm["variants"]), 5)

        vmap = {v["variantId"]: v for v in norm["variants"]}

        # Opt-v2 T-RTC variant
        cmd_tr = rf.argv_for(norm, "train", vmap["pi05_opt_v2_trtc"])
        self.assertIn("--policy.freeze_vision_encoder=true", cmd_tr)
        self.assertIn("--policy.train_expert_only=false", cmd_tr)
        self.assertIn("--policy.empty_cameras=1", cmd_tr)
        self.assertIn("--policy.rtc_training_max_delay=10", cmd_tr)
        self.assertIn("--dataset.image_transforms.enable=true", cmd_tr)
        self.assertIn("--dataset.image_transforms.backend=dataloader", cmd_tr)
        self.assertIn("--dataset.image_transforms.random_order=true", cmd_tr)
        self.assertIn("--num_workers=4", cmd_tr)
        tfs_arg = [a for a in cmd_tr if a.startswith("--dataset.image_transforms.tfs=")][0]
        tfs = json.loads(tfs_arg.partition("=")[2])
        self.assertEqual(set(tfs.keys()), {"brightness", "contrast", "saturation", "hue", "sharpness"})
        self.assertNotIn("affine", tfs)

        cmd_ro = rf.argv_for(norm, "rollout", vmap["pi05_opt_v2_trtc"], checkpoint=10000)
        self.assertIn("--inference.type=rtc", cmd_ro)
        self.assertIn("--inference.rtc.mode=trained", cmd_ro)
        self.assertIn("--inference.queue_threshold=25", cmd_ro)
        self.assertIn("--policy.num_inference_steps=5", cmd_ro)
        self.assertIn("--interpolation_multiplier=2", cmd_ro)
        self.assertIn("--interactive=true", cmd_ro)
        self.assertIn("--return_to_initial_position=true", cmd_ro)
        self.assertIn("--display_data=true", cmd_ro)
        self.assertIn("--display_mode=rerun", cmd_ro)
        self.assertIn("--display_port=9877", cmd_ro)
        self.assertIn("--robot.hold_position_on_connect=true", cmd_ro)
        self.assertIn("--robot.disable_torque_on_disconnect=false", cmd_ro)
        self.assertIn("--robot.max_relative_target=6", cmd_ro)
        cam_arg = [a for a in cmd_ro if a.startswith("--robot.cameras=")][0]
        cams = json.loads(cam_arg.partition("=")[2])
        self.assertEqual(cams["external"]["fourcc"], "MJPG")

        # Expert-only variant
        cmd_exp = rf.argv_for(norm, "train", vmap["pi05_expert_trtc"])
        self.assertIn("--policy.train_expert_only=true", cmd_exp)

        # LoRA + EMA + Guided RTC variant
        cmd_lora = rf.argv_for(norm, "train", vmap["pi05_lora_ema"])
        self.assertIn("--peft.method_type=LORA", cmd_lora)
        self.assertIn("--ema.type=constant", cmd_lora)
        self.assertIn("--ema.decay=0.999", cmd_lora)
        self.assertIn("--ema.update_after_step=100", cmd_lora)
        cmd_lora_ro = rf.argv_for(norm, "rollout", vmap["pi05_lora_ema"], checkpoint=10000)
        self.assertIn("--inference.rtc.mode=guided", cmd_lora_ro)
        self.assertIn("--inference.queue_threshold=25", cmd_lora_ro)

        # Relative actions + MEM + Grad accum variant
        cmd_rel = rf.argv_for(norm, "train", vmap["pi05_rel_mem"])
        self.assertIn("--policy.use_relative_actions=true", cmd_rel)
        self.assertIn('--policy.relative_exclude_joints=["gripper"]', cmd_rel)
        self.assertIn("--policy.use_visual_memory=false", cmd_rel)
        self.assertIn("--policy.use_proprioceptive_memory=true", cmd_rel)
        self.assertIn("--policy.memory_frames=6", cmd_rel)
        self.assertIn("--policy.memory_stride=30", cmd_rel)
        self.assertIn("--accelerator.gradient_accumulation.steps=2", cmd_rel)

    def test_02_pi05_optimization_conflicts_and_constraints(self):
        base = load_pi05_suite()
        v = copy.deepcopy(base["variants"][0])

        # freeze_vision vs expert_only
        v1 = copy.deepcopy(v)
        v1["optimizations"] = [{"id": "pi05_freeze_vision", "params": {}}, {"id": "pi05_expert_only", "params": {}}]
        with self.assertRaises(ValueError):
            rf.validate({**base, "variants": [v1]})

        # expert_only vs peft_lora
        v2 = copy.deepcopy(v)
        v2["optimizations"] = [{"id": "pi05_expert_only", "params": {}}, {"id": "peft_lora", "params": {}}]
        with self.assertRaises(ValueError):
            rf.validate({**base, "variants": [v2]})

        # photometric_aug vs image_aug
        v3 = copy.deepcopy(v)
        v3["optimizations"] = [{"id": "photometric_aug", "params": {}}, {"id": "image_aug", "params": {}}]
        with self.assertRaises(ValueError):
            rf.validate({**base, "variants": [v3]})

        # pi05_mem_memory requires at least one memory channel
        v4 = copy.deepcopy(v)
        v4["optimizations"] = [{"id": "pi05_mem_memory", "params": {"use_visual_memory": False, "use_proprioceptive_memory": False}}]
        with self.assertRaises(ValueError):
            rf.validate({**base, "variants": [v4]})

        # raw params still blocked from setting use_relative_actions directly
        v5 = copy.deepcopy(v)
        v5["params"] = {"use_relative_actions": True}
        with self.assertRaises(ValueError):
            rf.validate({**base, "variants": [v5]})

        # rtc_trained respects queue_threshold
        v6 = copy.deepcopy(v)
        v6["optimizations"] = [{"id": "rtc_trained", "params": {"rtc_training_max_delay": 12, "execution_horizon": 12, "queue_threshold": 10}}]
        with self.assertRaises(ValueError):
            rf.validate({**base, "variants": [v6]})

    def test_03_multi_hardware_portability_and_safety_gating(self):
        suite = load_pi05_suite()
        v_opt = suite["variants"][1]

        # 1) Dual-arm bi_so: rejects unsupported hold_position_on_connect (BiSOFollower 0.7.1 does not forward it),
        #    propagates disable_torque_on_disconnect + max_relative_target to both left_arm_config and right_arm_config
        bi = copy.deepcopy(suite)
        bi["hardware"] = "bi_so"
        bi["ports"] = ["/dev/ttyACM0", "/dev/ttyACM2"]
        bi["leaders"] = ["/dev/ttyACM1", "/dev/ttyACM3"]
        bi["hardwareSafety"] = {
            "holdPositionOnConnect": True,
            "disableTorqueOnDisconnect": False,
            "maxRelativeTarget": 5,
            "calibrationIdOverride": "",
            "leaderCalibrationIdOverride": "",
        }
        with self.assertRaises(ValueError):
            rf.validate(bi)
        bi["hardwareSafety"]["holdPositionOnConnect"] = None
        cmd_bi = rf.argv_for(bi, "rollout", v_opt, checkpoint=5000)
        self.assertFalse(any("hold_position_on_connect" in a for a in cmd_bi))
        self.assertIn("--robot.left_arm_config.disable_torque_on_disconnect=false", cmd_bi)
        self.assertIn("--robot.right_arm_config.disable_torque_on_disconnect=false", cmd_bi)
        self.assertIn("--robot.left_arm_config.max_relative_target=5", cmd_bi)
        self.assertIn("--robot.right_arm_config.max_relative_target=5", cmd_bi)

        # 2) OpenArm CAN: rejects holdPositionOnConnect, accepts disableTorqueOnDisconnect + maxRelativeTarget
        oa = copy.deepcopy(suite)
        oa["hardware"] = "openarm"
        oa["ports"] = ["can0"]
        oa["leaders"] = ["can1"]
        with self.assertRaises(ValueError):
            rf.validate(oa)  # holdPositionOnConnect=True not supported on openarm
        oa["hardwareSafety"]["holdPositionOnConnect"] = None
        cmd_oa = rf.argv_for(oa, "rollout", v_opt, checkpoint=5000)
        self.assertIn("--robot.type=openarm_follower", cmd_oa)
        self.assertIn("--robot.disable_torque_on_disconnect=false", cmd_oa)
        self.assertIn("--robot.max_relative_target=6", cmd_oa)
        self.assertFalse(any("hold_position_on_connect" in a for a in cmd_oa))

        # 3) Custom external rig (e.g. future humanoid/dual-arm SDK): supports arbitrary robot + safety
        ext = copy.deepcopy(suite)
        ext["hardware"] = "custom"
        ext["ports"] = []
        ext["leaders"] = []
        ext["custom"] = {
            "robot": "g1_custom_follower",
            "teacher": "",
            "robotParams": {"sdk_host": "127.0.0.1"},
            "teacherParams": {},
            "state": ["j1.pos", "j2.pos", "j3.pos", "j4.pos", "j5.pos", "j6.pos", "gripper.pos"],
            "action": ["j1.pos", "j2.pos", "j3.pos", "j4.pos", "j5.pos", "j6.pos", "gripper.pos"],
            "unit": "rad",
            "space": "joint_position",
            "tool": "gripper_mm",
        }
        ext["hardwareSafety"] = {
            "holdPositionOnConnect": None,
            "disableTorqueOnDisconnect": None,
            "maxRelativeTarget": None,
            "calibrationIdOverride": "g1_lab_arm_01",
            "leaderCalibrationIdOverride": "",
        }
        cmd_ext = rf.argv_for(ext, "rollout", v_opt, checkpoint=5000)
        self.assertIn("--robot.type=g1_custom_follower", cmd_ext)
        self.assertIn("--robot.id=g1_lab_arm_01", cmd_ext)
        self.assertIn("--robot.sdk_host=127.0.0.1", cmd_ext)

    def test_04_per_variant_isolated_runtime_and_offline_env(self):
        suite = load_pi05_suite()
        suite["runtime"] = {
            "pythonBin": "/opt/envs/base/bin/python",
            "extraPath": "/opt/tools/bin",
            "offlineMode": True,
            "numWorkers": 4,
        }
        v_pi = copy.deepcopy(suite["variants"][1])
        v_pi["runtime"] = {"pythonBin": "/opt/envs/pi05/bin/python", "numWorkers": 6}
        suite["variants"][1] = v_pi

        cmd_tr = rf.argv_for(suite, "train", v_pi)
        self.assertEqual(cmd_tr[:4], ["/opt/envs/pi05/bin/python", "-u", "-m", "lerobot.scripts.lerobot_train"])
        self.assertIn("--num_workers=6", cmd_tr)

        cmd_base = rf.argv_for(suite, "find-cameras")
        self.assertEqual(cmd_base[:4], ["/opt/envs/base/bin/python", "-u", "-m", "lerobot.scripts.lerobot_find_cameras"])

        env = rf._subprocess_env(rf._effective_runtime(suite, v_pi))
        self.assertTrue(env["PATH"].startswith("/opt/tools/bin"))
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(env["TRANSFORMERS_OFFLINE"], "1")
        self.assertEqual(env["TOKENIZERS_PARALLELISM"], "false")

    def test_05_rollout_compile_and_ddim_rollout_and_by_path_ubuntu(self):
        suite = load_pi05_suite()
        v_compile = copy.deepcopy(suite["variants"][1])
        v_compile["optimizations"].append({
            "id": "rollout_compile",
            "params": {"torch_compile_mode": "reduce-overhead", "compile_warmup_inferences": 2},
        })
        cmd_ro = rf.argv_for({**suite, "variants": [v_compile]}, "rollout", v_compile, checkpoint=5000)
        self.assertIn("--use_torch_compile=true", cmd_ro)
        self.assertIn("--torch_compile_mode=reduce-overhead", cmd_ro)
        self.assertIn("--compile_warmup_inferences=2", cmd_ro)

        v_diff = {
            "variantId": "diff_v22",
            "label": "Diffusion DDIM4",
            "policyId": "diffusion",
            "base": "",
            "batch": 32,
            "chunkSize": 64,
            "nActionSteps": 32,
            "lossConfig": {"crop_ratio": 1.0, "do_mask_loss_for_padding": True},
            "optimizations": [
                {"id": "ddim_fast", "params": {"num_inference_steps": 16}},
                {"id": "ddim_rollout", "params": {"num_inference_steps": 4}},
                {"id": "photometric_aug", "params": {"max_num_transforms": 3}},
            ],
            "params": {},
            "rolloutParams": {},
            "runtime": {},
        }
        cmd_dtr = rf.argv_for({**suite, "variants": [v_diff]}, "train", v_diff)
        cmd_dro = rf.argv_for({**suite, "variants": [v_diff]}, "rollout", v_diff, checkpoint=10000)
        self.assertIn("--policy.noise_scheduler_type=DDIM", cmd_dtr)
        self.assertIn("--policy.num_inference_steps=16", cmd_dtr)
        self.assertIn("--policy.do_mask_loss_for_padding=true", cmd_dtr)
        self.assertIn("--policy.num_inference_steps=4", cmd_dro)

        bundle = rf.ubuntu_setup_bundle(suite)
        self.assertIn("/dev/v4l/by-path/", bundle["files"]["ubuntu_setup.sh"])
        self.assertIn("KERNELS==", bundle["files"]["99-robotflow.rules"])


if __name__ == "__main__":
    unittest.main()
