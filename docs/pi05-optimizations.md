# RobotFlow v3.0 · π0.5 主线优化插件与多本体迁移指南

本指南整理了 RobotFlow v3.0 内置、全部经过 LeRobot 源码与真实 `TrainPipelineConfig` / `RolloutConfig` 解析核验的 **π0.5 优化方案**，以及如何在**不绑定单一硬件**的前提下将同一套 π0.5 优化流水线平滑迁移到单臂、双臂、CAN 机械臂及外部新本体。

---

## 1. π0.5 优化插件全景表（全部源自 LeRobot 真实配置字段）

| 插件 ID | 阶段 | 对应上游 CLI 参数 | 核心收益与适用场景 | 互斥规则 |
|---|---|---|---|---|
| `pi05_freeze_vision` | 训练 | `--policy.freeze_vision_encoder=true`<br>`--policy.train_expert_only=false` | **推荐主力**：冻结 SigLIP 视觉编码器（微调 `3.73B/4.14B`），防小样本过拟合桌面纹理并显著省显存，便于放大 Batch。 | 与 `pi05_expert_only` 互斥 |
| `pi05_expert_only` | 训练 | `--policy.train_expert_only=true` | **极速低显存**：冻结整个 PaliGemma VLM，仅微调 `300M` Action Expert 与投影层；保留预训练语言泛化，适合小样本与新本体首轮快验。 | 与 `pi05_freeze_vision`、`peft_lora` 互斥 |
| `peft_lora` | 训练 | `--peft.method_type=LORA --peft.r=16 --peft.lora_alpha=32` | 低秩适配器微调，大幅压缩显存与保存权重体积。 | 与 `pi05_expert_only` 互斥 |
| `pi05_relative_actions` | 训练 | `--policy.use_relative_actions=true`<br>`--policy.relative_exclude_joints=["gripper"]` | 将关节动作转为相对当前状态的增量（夹爪保持绝对值），显著提升**初始位姿偏移与多本体迁移**鲁棒性；写入训练签名，严防与绝对动作断点混用。 | 无（注意不可混用旧绝对动作断点） |
| `pi05_mem_memory` | 训练 | `--policy.use_visual_memory` / `use_proprioceptive_memory`<br>`--policy.memory_frames=6 --policy.memory_stride=30` | MEM 短时程记忆（arXiv:2603.03596）：融合历史视觉/本体帧，解决遮挡与长程多阶段任务状态记忆；`memory_stride` 按数据集 FPS 缩放（约 `1s` 步距）。 | 无（视觉/本体记忆至少开一项） |
| `photometric_aug` | 训练 | `--dataset.image_transforms.enable=true`<br>`--dataset.image_transforms.backend=dataloader`<br>`--dataset.image_transforms.tfs={5项纯光度JSON}` | **强烈推荐**：仅做亮度/对比度/饱和度/色相/锐度扰动，**显式剔除 `RandomAffine`**，提升光照鲁棒性且不破坏像素到抓取坐标的几何对应。 | 与 `image_aug` 互斥 |
| `ema_weights` | 训练 | `--ema.type=constant --ema.decay=0.999 --ema.update_after_step=100` | 权重指数滑动平均，抑制小批量微调震荡，提升轨迹平滑度。 | 无 |
| `grad_accum` | 训练 | `--accelerator.gradient_accumulation.steps=2` | 梯度累积，在 24GB 级显存上模拟大 Batch（如等效 `bs=8/16`）。 | 无 |
| `train_perf_pack` | 训练 | `--policy.dtype=bfloat16`<br>`--policy.gradient_checkpointing=true`<br>`--policy.compile_model=false` | BF16 + 梯度检查点，π0.5 微调基础显存配置。 | 无 |
| `rtc_trained` | 训练+推理 | `--policy.rtc_training_max_delay=10`<br>`--inference.type=rtc --inference.rtc.mode=trained`<br>`--inference.rtc.execution_horizon=10`<br>`--inference.queue_threshold=25` | **推荐异步推理**：训练期注入前缀条件，推理期走无梯度硬补全，推块延迟最低且保持 `30/60 Hz` 零饥饿；自动校验 `D ≤ H ≤ C−D` 且 `D ≤ Q`。 | 与 `rtc_guided`、`remote_server` 互斥 |
| `rtc_guided` | 推理 | `--inference.type=rtc --inference.rtc.mode=guided`<br>`--inference.rtc.execution_horizon=10`<br>`--inference.rtc.max_guidance_weight=10`<br>`--inference.queue_threshold=25` | 无需重新训练即可用于原生 π0.5 断点，块接缝平滑度极佳（推理需额外梯度引导，延迟略高于 `trained`）。 | 与 `rtc_trained`、`remote_server` 互斥 |
| `pi05_rollout_fast` | 推理 | `--policy.num_inference_steps=5`<br>`--interpolation_multiplier=2` | 推理期独立将流匹配去噪步数降至 5 步（提速约 38% 且实测精度不降反升），同时 2× 插值（如 30 Hz → 60 Hz）减轻实机抖动。 | 无 |
| `rollout_compile` | 推理 | `--use_torch_compile=true`<br>`--torch_compile_mode=reduce-overhead`<br>`--compile_warmup_inferences=2` | 推理预热编译 `predict_action_chunk`，适合与 `rtc_trained` 搭配进一步压低延迟。 | 无 |

此外，在 π0.5 策略专属超参（`lossConfig`）中还直接开放了：
- `empty_cameras`（如双摄本体对齐预训练 3 相机槽位时设 `1`，三摄本体设 `0`）
- `scheduler_warmup_steps` / `scheduler_decay_steps` / `scheduler_decay_lr`（按实际总步数精确控制余弦退火）

---

## 2. 推荐分阶段推进路线（跨本体通用）

可直接在工作台 **03 模型与优化** 点击 **「π0.5 主线全套优化对照」**，或导入 [examples/pi05-optimization-suite.json](../examples/pi05-optimization-suite.json)：

1. **第一梯队（主力基线）：`pi05_opt_v2_trtc`**
   - 组合：`pi05_freeze_vision` + `photometric_aug` + `rtc_trained (D=10, H=10, Q=25)` + `train_perf_pack` + `pi05_rollout_fast (d=5, interp=2)`
   - 建议数据遍历量 ≥ 2 epochs，优先作为任意新本体的主力微调配置。
2. **第二梯队（小样本 / 显存紧张 / 快速验证新本体）：`pi05_expert_trtc` 或 `pi05_lora_ema`**
   - 显存要求大幅降低，可用于新本体首轮冒烟与小样本快速迭代；若配合 `grad_accum` 可在单张 24GB 显卡上跑出稳定大 Batch 梯度。
3. **第三梯队（初始位姿变化大 / 长程遮挡任务）：`pi05_rel_mem`**
   - 在主力配置上叠加 `pi05_relative_actions`（夹爪排除，注意双臂本体请将 `relative_exclude_joints` 填为如 `["left_gripper.pos","right_gripper.pos"]` 或对应的夹爪关键词）与 `pi05_mem_memory`（先开本体记忆 `use_proprioceptive_memory=true`，显存充足再叠加视觉记忆）。

---

## 3. 多本体复用说明（不限定硬件）

换到双臂 SO、OpenArm、Koch、LeKiwi 或外部自定义本体（含后续人形/双臂新本体）时：
1. 在 **01 硬件与环境** 切换本体（或在 **07 扩展与参考** 注册新本体模板），工作台会**保留全部 π0.5 变体与优化配置**；
2. 硬件安全项（`holdPositionOnConnect`、`disableTorqueOnDisconnect`、`maxRelativeTarget`）会按当前本体驱动声明的能力自动启用或隐藏，双臂模板自动同步下发到左右双臂；
3. 若不同本体或不同策略使用独立虚拟环境，在 **01** 的全局 `runtime` 或 **03** 的单变体 `runtime.pythonBin` / `extraPath` / `offlineMode` 分别指定即可，零环境污染。
