# RobotFlow v3.0 Studio

**一个双模（本机 Live Studio 网页控制台 + 零依赖单文件离线 HTML）、多本体通用、以 π0.5 为主线的 VLA 全流程工作台。**

- **Live Studio 模式（推荐实机使用）**：运行 `bash launch_studio.sh` 启动本机零依赖服务，打开 `http://127.0.0.1:8765/`，直接拥有**按键式数采可视化控制台、硬件一键扫描与相机预检截图、RDS 风格数据集质量体检、π0.5 权重插值融合（Model Arithmetic）、训练实时监控与 Loss 曲线、真机推理交互控制台与一键评测计分**。
- **单文件离线模式（兼容迁移/规划）**：直接双击 [RobotFlow.html](RobotFlow.html) 即可离线配置方案、对比 19 个优化插件、导出独立 Python 运行器，无需启动服务端。

## v3.0.1 完整版升级（现场全功能数采 + 独立安全审查加固）

参考并整合了 `leLab` / `phosphobot` / `LeStudio` / `Robot Data Studio (RDS)` / `lerobot-dataset-visualizer` / `Hibiscus` / `LeForge` / `openpi` / `χ₀` 的核心体验，并完成两轮自审 + Codex 独立审查全量修复（全部 8 项 P0、13 项 P1、7 项 P2 逐项落地），**跨机器人本体通用**且**零新增第三方依赖**（纯 Python 标准库）：

1. **01 硬件一键扫描 & 多本体精准回填**：自动探测 `/dev/serial/by-id`、`/dev/v4l/by-path`、`/dev/v4l/by-id`、SocketCAN (`can0`/`can1`) 与 NVIDIA GPU；按当前本体总线类型与左右臂（如 `bi_so` 左右臂、`openarm` CAN）动态生成回填按钮；「核对设备身份与标定摘要」明确展示缺失序列号或标定异常。
2. **02 现场全功能按键式数采控制台（可按现场随时调整）**：
   - **采前准备工具栏**：一键 `🕹️ 遥操试手感 (teleop)`、`⚖️ 标定从臂 / 主臂`、`📷 刷新全部 OpenCV 相机预检`（服务端互斥相机锁，杜绝 V4L2 冲突）、`🔎 检查目录状态`、`🕒 新批次时间戳目录`、`👁️ 预览实际命令`。
   - **现场高频调优参数（全部通过真实 LeRobot `RecordConfig` / `TeleoperateConfig` 解析）**：支持 `🔄 续采已有数据集 (--resume=true)`（续采前深度校验历史摘要与来源凭据，完成后原子更新来源卡）、`🔊 语音播报提示 (--play_sounds)`、`Rerun / Foxglove`（Foxglove 默认端口 `8766` 避开 Studio `8765` 并自动检测冲突）、`display_fps` 降帧防卡顿、`display_compressed_images` 省带宽、`⚡ 边采边流式编码 (--dataset.streaming_encoding)`、`video_encoding_batch_size`、写图线程/子进程、`libsvtav1 / h264 / hevc` 统一编码器，以及**安全白名单附加 CLI 参数**。
   - **双模按键与实机防误触**：手动 Home 模式（仅限 SO-101，自动补齐 `use_degrees=true`）与 LeRobot 标准跨本体模式（X11 桌面自动强制 `TerminalKeyListener` + 单字节 `n/r/q`）；快捷键严格限定在 02 页且忽略 `Ctrl/Alt/Cmd` 组合键与重复触发，标定无换行提示自动实时刷出，支持底部 PTY 快捷回车/输入；支持按 **0 起真实数据集索引** 随手标坏回合并一键填入隔离清洗框，以及直接通过 `robotflow.py` 在网页触发完整 `check` 和全部非破坏性 `edit-data` 编辑操作。
3. **02 RDS 风格多本体只读数据集质量体检（`src/dataset_quality.py`）**：
   - 分批流式读取 Parquet，按特征名自动区分单臂/双臂/多夹爪/底盘速度通道并自适应弧度与角度阈值，严格拦截 NaN/Inf 状态/动作/时间戳与单帧残缺回合，严格 RFC 8259 JSON 输出（`allow_nan=False`）。
4. **03 π0.5 主线 19 项优化插件 + 安全 Model Arithmetic 权重融合（`src/pi05_merge.py`）**：
   - 仅融合经 `robotflow.weights_files()` 确认的主策略/适配器权重分片，对 `config.json` 做严格结构与有限值校验（仅忽略显式发布/运行期元数据字段；LoRA 适配器还强制校验完整 `adapter_config.json` 与底座路径一致），并对预处理器/归一化统计执行字节级一致性校验（绝不错误插值统计量）、张量 dtype/有限性及非浮点缓冲区一致检查，经同级暂存目录原子发布并生成 `experimental: true` 溯源凭据。
5. **04 一键训练控制台 & 实时监控**：经 `robotflow.py` 单一门禁校验数据与续训签名并自动签封 `robotflow.json` / `robotflow_step.json`；实时绘制内联 SVG Loss 曲线，导入历史 `train.log` 独立存储不被轮询覆盖。
6. **06 按键式真机推理控制台 & 不可变快照计分**：
   - 强制开启 `--interactive=true`（模型加载就绪前静止等待，明确透传 `--return_to_initial_position=true|false`），严格对齐 LeRobot `interactive.py` 真实协议（`/start`、`/subtask <text>`、`/vqa <text>`、`/reset`、`/stop`），且快捷记分绑定本次已部署模型的不可变快照（变体/检查点/已确认任务/会话 ID）。
7. **单一权威安全门禁与本机 HTTP 加固**：
   - 全部实机与训练/编辑阶段统一走 `robotflow.preflight_execution()` 与 `robotflow.py` 执行（完整保留 `physicalIds`、SO 标定摘要校验、`check_checkpoint()`、`dataset_check()`、`lekiwi` 复合控制拦截与来源凭据签发）。
   - Studio 服务默认强制仅绑定回环地址，启用每次启动随机 256-bit 会话令牌 (`X-RobotFlow-Token`)、严格 `Host` / 同源 `Origin` / `application/json` 校验、CSP `frame-ancestors 'none'`、不可变每会话 `sessionId` 隔离与 SSE 溢出自动 `resync`。

## 快速启动（Live Studio 模式）

Live Studio 的 POSIX PTY 交互控制与训练执行仅支持 Linux/Ubuntu。Windows 下可以直接双击离线 `RobotFlow.html` 规划并导出方案，运行 CLI 预览和单测，也可以通过 `python src/studio_server.py` 启动非 PTY 本地接口。

```bash
cd RobotFlow-v3
bash launch_studio.sh
# 浏览器打开 http://127.0.0.1:8765/
# 可选指定端口：ROBOTFLOW_PORT=8766 bash launch_studio.sh
```

> 安全设计：服务默认仅绑定 `127.0.0.1` 并校验本机 `Origin`；所有会触发实机运动的阶段（标定/遥操/数采/真机推理）仍强制要求「确认执行实机动作 + 与 `identity` 一致的 `confirmDevice` 核对码」双重门禁。

## 保留的 v2.2 多本体 & 隔离运行特性

- **全硬件通用能力（不绑定单一机型）**：
  - `hardwareSafety` 按本体驱动声明能力自动适配 `hold_position_on_connect`、`disable_torque_on_disconnect`、`max_relative_target`（双臂如 `bi_so` 自动同步左右双臂），并支持 `calibrationIdOverride` 复用已有标定 ID（保留 SHA-256 摘要校验）。
  - `runtime` 支持方案级与单变体级独立 `pythonBin`、`extraPath`、`offlineMode`（`HF_HUB_OFFLINE=1`）与 `numWorkers`，适配多策略隔离虚拟环境零污染并存。
  - `rollout` 通用支持 `--interactive=true`、`--return_to_initial_position=true`、Rerun/Foxglove 可视化与控制频率插值；OpenCV 相机支持 `fourcc`（如 `MJPG`）与 Ubuntu `by-path` 持久路径提示。
  - `sha_file` 兼容 Python 3.10+（Ubuntu 22.04 默认 `python3` 可直接启动服务与全部单测）。
- 跨本体通用 5 变体示例 [examples/pi05-optimization-suite.json](examples/pi05-optimization-suite.json) 与说明文档 [docs/pi05-optimizations.md](docs/pi05-optimizations.md)。

## 从已跑通的 SO-101 实验开始

1. 进入 **01 硬件与环境**。在 Windows 做方案时，平台选项填最终执行机的系统。核对相机角色、采集帧率、物理设备编号和标定版本。切换本体或系统后端口按组合分别缓存。
2. 在 **02 数据与标注** 选择一个独立的数据目录。可先载入 `meta/info.json` 和 `meta/stats.json` 预览。实际帧、视频与来源由 Python 运行器检查。
3. 在 **03 模型与优化** 添加 ACT、Diffusion 或 π0.5 等变体。先用一个基线贯通流程，再在相同数据和评测协议上增加变体。默认示例包括 ACT、π0.5 和 π0.5 T-RTC。
4. **04 运行清单** 可导出独立 Python 和方案 JSON。只搬走 Python 也能预览。数据、模型权重、LeRobot 运行环境和厂商驱动仍需在执行机准备。
5. **05 Ubuntu 适配** 提供安装脚本、udev 规则、串口或 CAN 预检。先读脚本，核对完整源码提交号、依赖、序列号和接口。脚本不会由网页自动执行。
6. **06 评测与对比** 用同一协议记录成功、试验次数、延迟和人工接管。演示样例和真实数据分开，可以随时切回实测。工作台不会自行判断搬运是否成功。
7. 用 **07 扩展与参考** 增加模板，保存方案并导出 JSON。浏览器本地仅保留最近 25 份记录，跨目录、跨浏览器迁移请用文件。

## 先离线预览

在本目录打开终端。以下示例使用 Python 3.12。Windows 可用 `python` 或 `py -3.12`，Linux 可用 `python3`。导出的独立文件可替代 `src/robotflow.py`。
 
```sh
python src/robotflow.py plan
python src/robotflow.py identity
python src/robotflow.py train --variant act_base
python src/robotflow.py train --variant pi05_vanilla
python src/robotflow.py rollout --variant pi05_rtc_trained --checkpoint 10000
```

若使用外部方案，可在脚本名后加 `--config my_plan.json`。用 `--registry my_ext.json` 载入另一个本地注册表。默认示例 [src/example.json](src/example.json) 展示配置字段。

### 现场使用前

- `doctor` 只检查环境。`identity` 展示当前端口、待填的物理角色、确认码和支持的 SO 标定文件。设备序列号由操作者核对，程序无法证明物理接线正确。
- 先在 **01** 填写真实设备身份。SO 系列完成标定后再执行 `identity`，将 `follower.digest` 填入摘要栏并重新导出。标定 ID 已变更，旧文件保留，勿借用另一台设备的记录。确认码会跟随本体、接线、相机及申报信息改变。
- `check --metadata-only` 用于快速预览。`check` 读取真实数据，需安装当前 LeRobot 环境中的 PyArrow、Pillow 和 PyAV。缺少来源记录的数据可用于合格的离线训练，其产物不放行真机。若能确认原采集条件，请在训练前按 [使用说明](docs/architecture-framework.md) 登记来源。
- 训练、数据编辑和设备命令默认仅预览。添加 `--execute` 才启动相应步骤。实机相关步骤另需 `--confirm-device`，其值来自本次 `identity`。`--out` 会写出新文件。完成前一项不会自动运行下一项。
- 不要将网页显示的“方案格式通过”视作硬件验收。未核实的 G1 厂商驱动、坐标定义和关节限位仍需单独接入。换本体后需要重新验证数据、动作语义和模型，通常还要重新采集或微调。

## 上游源码与模型权重来源说明

本仓库不内置上游框架代码或模型权重。19 项优化全部基于官方 LeRobot 的原生 CLI 能力。运行 `ubuntu-setup` 生成的 `ubuntu_setup.sh` 会按环境方案拉取固定提交号的 LeRobot 源码，并安装对应的 Python extras。训练时，LeRobot 按方案从 Hugging Face Hub 下载所需的预训练底座，例如 `lerobot/pi05_base`。

本工作台调用 LeRobot 内置的 PyTorch 移植版 π0.5。**本工作台不会下载或运行 `Physical-Intelligence/openpi` 原版源码**，`openpi` 仅作为设计参考。

## 本次验证覆盖

包含 10 个本体入口、9 个策略模板、19 类训练或推理优化选项。覆盖范围见 [选型和接入清单](docs/方案与选型.md) 与 [π0.5 优化指南](docs/pi05-optimizations.md)。全部新增 π0.5 优化插件、多本体安全开关与推理参数均已通过 Python 3.10/3.12 单元测试、真实 LeRobot `TrainPipelineConfig`/`RolloutConfig` 配置解析及离线单文件 UI 回归。详见 [验证记录](docs/验证记录.md)。

## 开发和回归测试

修改 `src/registry/*.json`、`src/web/`、`src/scripts/ubuntu_preflight.sh` 或 `src/robotflow.py` 后重建单文件页面。`src/catalog.json` 和 `RobotFlow.html` 由构建生成。开发时不要只改生成品。

```sh
python src/build.py
python -B -m unittest discover -s src/tests -p "test_*.py" -v
node src/tests/offline.cjs
```

可选浏览器回归需要本地 Playwright 和 Chromium。用 `node src/tests/browser.cjs` 启动。`PLAYWRIGHT_DIR` 与 `ROBOTFLOW_BROWSER` 可指定已有安装位置。离线 Node 回归使用内存中的页面元素替身，不检验真实排版。

## 文件和隐私

注册表和界面不自带上游模型、驱动或数据。运行器仅把方案转成参数数组，调用本地安装的命令。LeRobot 根据模型路径可能访问 Hugging Face 或加载第三方代码，执行前应检查来源和权限。默认关闭 Hub 推送。独立脚本剔除了日志和评测历史，但含设备、端口和路径。请勿将实验数据、硬件配置或本地备份一同公开发布。

[接入方法与开源参考](docs/方案与选型.md) · [π0.5 优化与多本体迁移](docs/pi05-optimizations.md) · [命令与数据约定](docs/architecture-framework.md) · [测试和限制](docs/验证记录.md)
