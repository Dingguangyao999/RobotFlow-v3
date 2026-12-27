"""v2.1 regression tests. No connections, hardware calls, external network or upstream install."""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_robotflow import rf, flags, plan, make_variant, sample, tiny_weights


class Version21(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.p = plan()
        self.p["root"] = str(self.tmp/"dataset")
        self.p["variants"] = [make_variant("act")]
        self.v = self.p["variants"][0]
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.stack.enter_context(patch.dict(os.environ,{"HF_LEROBOT_CALIBRATION":str(self.tmp/"cal")}))
        self.call = self.stack.enter_context(patch("robotflow.subprocess.run",side_effect=AssertionError("unexpected command")))

    def test_token_and_role_binding(self):
        a=plan("bi_so")
        b=copy.deepcopy(a)
        b["ports"].reverse()
        self.assertNotEqual(rf.contract(a),rf.contract(b))
        self.assertNotEqual(rf.device_token(a),rf.device_token(b))
        with self.assertRaisesRegex(ValueError,"confirm-device"):
            rf.require_confirmation(b,flags(confirm_device=rf.device_token(a)))
        c=copy.deepcopy(a)
        c["leaders"].reverse()
        self.assertNotEqual(rf.device_token(a),rf.device_token(c))
        self.assertEqual(rf.contract(a),rf.contract(c))

    def test_identity_collisions(self):
        p=self.p
        samples=[dict(p,hardware="so101"),dict(p,hardware="so100"),
                 dict(p,deviceId="left_aux",calibration="v2"),
                 dict(p,deviceId="left",calibration="aux_v2"),
                 dict(p,physicalIds={"robot.port":"X9"})]
        self.assertEqual(len({rf.device_identity(s) for s in samples}),5)
        self.assertNotEqual(rf.device_identity(p),rf.device_identity(p,True))

    def test_default_cannot_arm(self):
        p=self.p
        a=flags(confirm_device=rf.device_token(p))
        for name in ("calibrate-robot","calibrate-teacher","record","teleop","rollout","replay"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "physicalIds"):
                rf.dispatch(p,name,self.v,a)
        self.call.assert_not_called()

    def test_by_id_and_duplicate_physical_ids(self):
        p=self.p
        p["ports"]=["/dev/serial/by-id/usb-EXAMPLE"]
        self.assertEqual(rf.missing_identities(p,leader=True),["teleop.port"])
        p["physicalIds"]={"robot.port":"A","teleop.port":"A"}
        with self.assertRaisesRegex(ValueError,"序列号不可重复"):
            rf.validate(p)

    def test_local_so_calibration_drift(self):
        p=self.p
        p["physicalIds"]={"robot.port":"armA","teleop.port":"controlB"}
        info=rf.identity_report(p)
        self.assertTrue(info["follower"]["issue"])
        for key in ("follower","leader"):
            path=Path(info[key]["files"][0])
            path.parent.mkdir(parents=True)
            path.write_text('{"joint":{"id":1}}',encoding="utf-8")
        p["calibrationDigest"]=rf.so_calibration(p)["digest"]
        a=flags(confirm_device=rf.device_token(p))
        rf.require_confirmation(p,a,stage="record",leader=True)
        Path(info["follower"]["files"][0]).write_text('{"joint":{"id":2}}',encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"从臂标定文件已改变"):
            rf.dispatch(p,"record",None,a)
        self.call.assert_not_called()

    def test_bimanual_calibration_uses_both_files(self):
        p=plan("bi_so")
        names=rf.so_calibration(p)["files"]
        self.assertTrue(names[0].endswith("_left.json") and names[1].endswith("_right.json"))
        Path(names[0]).parent.mkdir(parents=True)
        Path(names[0]).write_text('{"a":{}}')
        self.assertTrue(rf.so_calibration(p)["issue"])
        Path(names[1]).write_text('{"b":{}}')
        original=rf.so_calibration(p)["digest"]
        Path(names[1]).write_text('{"b":{"id":8}}')
        self.assertNotEqual(original,rf.so_calibration(p)["digest"])

    def test_ports_and_indices_match_platform(self):
        for value in ("COM7"," /dev/ttyUSB0","/dev/ttyACM1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                rf.validate(dict(self.p,ports=[value]))
        for value in ("00",None,False,"-2"," 3"):
            p=copy.deepcopy(self.p)
            p["cameras"][1]["index"]=value
            with self.subTest(value=value), self.assertRaises(ValueError):
                rf.validate(p)

    def test_ubuntu_can_scope_and_udev(self):
        scripts=rf.ubuntu_setup_bundle(self.p)["files"]
        self.assertNotIn("ip link set",scripts["can_setup.sh"])
        rules=[l for l in scripts["99-robotflow.rules"].splitlines() if l and not l.startswith("#")]
        self.assertEqual(len(rules),6)
        self.assertTrue(all('ATTRS{serial}=="REPLACE_' in l for l in rules))
        self.assertIn(rf.CAT["ref"],scripts["ubuntu_setup.sh"])
        arm=plan("openarm")
        arm.update(ports=["can8"],leaders=["can9"])
        scripts=rf.ubuntu_setup_bundle(arm)["files"]
        self.assertLess(scripts["can_setup.sh"].index("--apply"),scripts["can_setup.sh"].index("can8 down"))
        self.assertNotIn("can0 down",scripts["can_setup.sh"])
        self.assertIn(rf.CAT["upstreamRef"],scripts["ubuntu_setup.sh"])

    def test_existing_setup_files_remain_untouched(self):
        target=self.tmp/"99-robotflow.rules"
        target.write_text("local")
        with self.assertRaisesRegex(ValueError,"拒绝覆盖"):
            rf.write_ubuntu_setup(self.p,self.tmp)
        self.assertEqual(target.read_text(),"local")
        self.assertFalse((self.tmp/"ubuntu_setup.sh").exists())

    def test_rgbd_and_diffusion(self):
        p=self.p
        p["variants"]=[make_variant("diffusion")]
        p["cameras"][1].update(type="intelrealsense",index="12345",useDepth=True)
        self.assertEqual(rf.visual_shapes(p)["observation.images.side_depth"],[480,640,1])
        info,stats=sample(p)
        info["features"]["observation.images.side_depth"]={"shape":[480,640,1]}
        result=rf.inspect_meta(p,info,stats)
        self.assertFalse(result["hardware"])
        self.assertTrue(any("通道" in error for error in result["variants"]["diffusion"]))

    def test_diffusion_execution_window(self):
        for horizon,actions,obs in ((15,7,2),(16,16,2),(16,10,9)):
            v=make_variant("diffusion",chunkSize=horizon,nActionSteps=actions,lossConfig={"n_obs_steps":obs})
            with self.subTest(horizon=horizon,actions=actions),self.assertRaises(ValueError):
                rf.validate(dict(self.p,variants=[v]))

    def test_task_pool_is_explicit(self):
        self.p["collection"]["multiTasks"]=["pick red","lift blue"]
        self.assertEqual(rf.resolved_task(self.p,0),"pick red")
        self.assertEqual(rf.resolved_task(self.p,1),"lift blue")
        with self.assertRaises(ValueError):
            rf.resolved_task(self.p,2)

    def test_split_per_task_rounding(self):
        p=self.p
        p["training"].update(evalFreq=500,evalSplit=.2)
        result={"payload":{"episode_lengths_by_task":[[10],[10]]},"notes":[],
                "policies":{"act":[]},"variants":{"act":[]}}
        rf.check_training_windows(p,result)
        self.assertEqual(result["payload"]["train_episodes"],0)
        self.assertTrue(result["variants"]["act"])
        args=rf.argv_for(p,"train",self.v)
        self.assertIn("--eval_steps=500",args)
        self.assertIn("--dataset.eval_split=0.2",args)

    def test_rename_collision_and_raw_groot(self):
        src="observation.images.front"
        for v in (make_variant("pi05",renameMap={src:"observation.images.side"}),
                  make_variant("act",renameMap={src:"observation.images.external"}),
                  make_variant("groot",renameMap={src:"observation.images.base"})):
            with self.subTest(model=v["policyId"]),self.assertRaises(ValueError):
                rf.validate(dict(self.p,variants=[v]))

    def test_remote_requires_number_and_artifact(self):
        v=make_variant("pi05",optimizations=[{"id":"remote_server","params":{}}])
        p=dict(self.p,variants=[v])
        first=rf.policy_server_config(p,v,5000)
        second=rf.policy_server_config(p,v,10000)
        self.assertNotEqual(first["semantics"],second["semantics"])
        self.assertIn("--inference.semantics="+first["semantics"],rf.argv_for(p,"rollout",v,checkpoint=5000))
        with patch("robotflow.require_confirmation"):
            for step,reason in (("last","数字步数"),("5000","expected-artifact")):
                with self.subTest(step=step),self.assertRaisesRegex(ValueError,reason):
                    rf.dispatch(p,"rollout",v,flags(checkpoint=step))
        self.call.assert_not_called()

    def test_rtc_training_constraints(self):
        for pid,delay,h in (("pi0",10,20),("pi05",10,5),("pi05",10,41)):
            opt={"id":"rtc_trained","params":{"rtc_training_max_delay":delay,"execution_horizon":h}}
            with self.subTest(pid=pid,h=h),self.assertRaises(ValueError):
                rf.validate(dict(self.p,variants=[make_variant(pid,optimizations=[opt])]))

    def test_optimizer_user_values_reach_policy(self):
        v=make_variant("pi05",lr=.000073,weightDecay=.0002,gradClipNorm=9)
        cmd=rf.argv_for(dict(self.p,variants=[v]),"train",v)
        self.assertIn("--policy.optimizer_weight_decay=0.0002",cmd)
        self.assertIn("--policy.optimizer_grad_clip_norm=9",cmd)
        self.assertFalse(any(a.startswith("--optimizer.") for a in cmd))
        v.update(optimizerType="adam",schedulerType="constant_with_warmup")
        self.assertIn("--use_policy_training_preset=false",rf.argv_for(dict(self.p,variants=[v]),"train",v))

    def test_no_flag_collision(self):
        for part in ("params","lossConfig"):
            with self.subTest(part=part),self.assertRaises(ValueError):
                rf.validate(dict(self.p,variants=[dict(self.v,**{part:{"n_action_steps":3}})]))

    def test_source_receipt_never_relabels(self):
        r={"hardware":[],"deep_verified":True,"payload_digest":"1"*64}
        self.assertTrue(rf.check_source(self.p,r))
        rf.bind_dataset(self.p,r)
        self.assertEqual("",rf.check_source(self.p,r))
        self.assertTrue(rf.check_source(self.p,dict(r,payload_digest="2"*64)))
        p=dict(self.p,calibration="next")
        self.assertTrue(rf.check_source(p,r))
        with self.assertRaisesRegex(ValueError,"保留原记录"):
            rf.bind_dataset(p,r)

    def test_safetensors_shard_integrity(self):
        (self.tmp/"config.json").write_text("{}")
        tiny_weights(self.tmp/"normalizer.safetensors")
        with self.assertRaisesRegex(ValueError,"缺少模型权重"):
            rf.artifact_digest(self.tmp)
        part="model-00001-of-00001.safetensors"
        index=self.tmp/"model.safetensors.index.json"
        index.write_text(json.dumps({"weight_map":{"x":part}}))
        with self.assertRaisesRegex(ValueError,"权重文件缺失"):
            rf.artifact_digest(self.tmp)
        tiny_weights(self.tmp/part)
        original=rf.artifact_digest(self.tmp)
        self.assertEqual(len(original),64)
        index.write_text(json.dumps({"weight_map":{"wrong":part}}))
        with self.assertRaisesRegex(ValueError,"实际张量名"):
            rf.artifact_digest(self.tmp)

    def test_training_state_receipt(self):
        p=self.p
        p["training"]["steps"]=2
        v=self.v
        result={"hardware":[],"deep_verified":True,"payload_digest":"f"*64,"source_issue":""}
        folder=self.tmp/"checkpoints/000001"
        model=folder/"pretrained_model"
        model.mkdir(parents=True)
        tiny_weights(model/"model.safetensors")
        (model/"config.json").write_text("{}")
        (model/"train_config.json").write_text("{}")
        state=folder/"training_state"
        state.mkdir()
        (state/"training_step.json").write_text('{"step":1}')
        (state/"optimizer.json").write_text("{}")
        with patch("robotflow.output",return_value=self.tmp):
            card=rf.frozen_card(p,v,["offline-test"],result)
            rf.seal_checkpoints(self.tmp,card)
            self.assertEqual(rf.validate_resume(p,v,result)["signature"],card["signature"])
            (state/"optimizer.json").write_text('{"lr":7}')
            with self.assertRaisesRegex(ValueError,"状态缺失或已改变"):
                rf.validate_resume(p,v,result)

    def test_edit_root_list_and_no_overwrite(self):
        self.p["dataPipeline"]["editOps"].update(mergeRepoIds=["local/a","local/b"],mergeRoots=["a","a"])
        with self.assertRaisesRegex(ValueError,"路径不能重复"):
            rf.argv_for(self.p,"edit-data",op="merge")
        self.p["dataPipeline"]["editOps"]["mergeRoots"]=["a","b"]
        cmd=rf.argv_for(self.p,"edit-data",op="merge")
        self.assertTrue(any(x.startswith("--new_repo_id=") for x in cmd))
        self.assertTrue(any(x.startswith("--operation.roots=") for x in cmd))

    def test_numbered_checkpoints_survive_step_width_change(self):
        self.assertEqual(rf.normalize_checkpoint_name(5000,1000000),"0005000")
        with patch("robotflow.output",return_value=self.tmp):
            base=self.tmp/"checkpoints"
            (base/"005000/pretrained_model").mkdir(parents=True)
            (base/"010000/pretrained_model").mkdir(parents=True)
            self.p["training"]["steps"]=1000000
            self.assertEqual(rf.checkpoint_dir(self.p,self.v,"last").parent.name,"010000")
            self.assertEqual(rf.checkpoint_dir(self.p,self.v,5000).parent.name,"005000")


if __name__=="__main__":
    unittest.main()
