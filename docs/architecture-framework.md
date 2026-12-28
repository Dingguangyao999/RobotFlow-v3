# RobotFlow v3.0 · 使用说明与接口约定

## 配置如何变成命令

1. `src/registry/` 下的硬件、策略、优化、数据操作和 Ubuntu 预设是内置模板。`src/build.py` 组合注册表、网页、示例和独立运行器，生成 `src/catalog.json` 以及顶层单文件网页。
2. 网页在本地保存与导出方案。方案字段版本仍是 `schema=2`，工作台为 v3.0.1，LeRobotDataset 目标格式为 v3.0。三者分别描述不同内容。v1 导入时迁移主要字段，旧策略参数有冲突时需人工确认。修改前另存方案 JSON。
3. 配置可叠加 `customCatalog` 或 `--registry`。先检查驱动和依赖，再载入可信的 JSON。使用新键名，避免同名定义覆盖已有模板。扩展包只能描述参数，驱动、训练器、坐标转换、硬件限制和中止行为由执行环境提供。
4. 运行器先验证参数和约束，再生成命令参数数组，通过 `subprocess.run(..., shell=False)` 调用本地对应程序。实机和训练按阶段显式启动，网页不会打开串口或自动执行命令。

## 从导入到检查

先选一个样例，计划运行的目录会影响相对路径。下面的命令只做预览。在 Linux 将 `python` 替换为环境里的 `python3` 即可。

```sh
python src/robotflow.py --config examples/so101-three-models.json plan
python src/robotflow.py --config examples/bi-so-three-models.json identity
python src/robotflow.py --config examples/external-rig-template.json train --variant act_base
python src/robotflow.py --config examples/so101-three-models.json record --task-index 1
python src/robotflow.py --config examples/so101-three-models.json train --variant diffusion_base
```

`--task-index` 从 0 开始，省略使用主任务。它只切换任务文本。新批次应同步更换数据 ID 与目录，运行器拒绝覆盖已有采集目录。若需多任务合并，请在 02 指定彼此对应的数据 ID 和本地路径。

| 阶段 | 已实现的行为和限制 |
| --- | --- |
| `doctor` | 查看 Python、LeRobot 版本、命令和执行机环境。不会下发动作。安装脚本固定两个源码版本，当前环境由操作者负责确认。 |
| `identity` | 显示申报的从臂、主臂与端口、缺失编号、当前确认码和支持的 SO 标定文件。不会打开驱动。 |
| `find-port`、`find-cameras` | 显式执行时调用上游发现工具，可能访问硬件。预览只显示命令。 |
| `calibrate-robot`、`calibrate-teacher` | 分开标定。需先固定物理编号或受支持的稳定路径。按厂商流程完成正在操作的一侧。 |
| `teleop`、`record` | 遥操作与采集分开执行。采集结束后检查真实数据并记录来源。无遥操器的模板不自动推断示教设备。 |
| `check --metadata-only`、`check` | 前者仅查看元数据，后者读取分片、回合、时间戳、任务表、状态、动作、内嵌图片或解码视频，计算内容摘要。 |
| `bind-data` | 在原采集人员已确认设备和标定后，为完整通过检查的已有数据建立来源记录。登记是人工声明。不会从数据自动推断实际硬件。 |
| `viz --episode 0`、`replay --episode 0` | 前者查看数据，后者涉及真实运动。回放需要数据来源、设备和动作约定一致。 |
| `train --variant act_base`、`train --all` | 单变体或顺序批量训练。批量执行前统一检查，失败时不进入下一变体。 |
| `verify --variant act_base --checkpoint 10000` | 离线核对可部署的检查点、权重摘要、模型输入输出、映射和训练记录。不会连接设备。 |
| `rollout --variant act_base --checkpoint 10000` | 预览或显式评测。运行前仍需按现场规程核对标定、范围、限位与紧急停止。 |
| `ubuntu-setup --out ubuntu_env` | 写出全新目录中的安装、预检、udev 与 CAN 脚本。已存在目标文件时拒绝覆盖。不会启动脚本。 |

### 身份和标定

在 **01** 的「设备身份」内逐角色填写现场实物编号。单臂通常是 `robot.port` 和 `teleop.port`。双臂分别是 `robot.left_arm_config.port`、`robot.right_arm_config.port` 及对应的 `teleop` 角色。无端口插件使用 `robot` 或 `teleop`。Ubuntu 串口可填经现场确认的 `/dev/serial/by-id/...`。普通 `COM3`、`ttyACM0` 或 `can0` 单独不足以区分物理设备。

- 先固定身份再开始标定。SO-100、SO-101 与双臂 SO 的驱动 ID 随型号、设备号、标定版本、主从角色和身份信息变化。双臂左右各有标定文件。读取路径遵循 `HF_LEROBOT_CALIBRATION`、`HF_LEROBOT_HOME` 和 Hugging Face 默认缓存位置。见 [上游机器人基类](https://github.com/huggingface/lerobot/blob/d490e472a5d1a207cfe0255caaaf74b6d66e4656/src/lerobot/robots/robot.py)。
- 标定完重新运行 `identity`。从臂摘要为单文件 SHA-256，双臂为有序左右文件摘要列表的规范 JSON 摘要。填写 `follower.digest` 后重新导出并复查 `follower_matches`。主臂会检查文件存在与基本格式。从臂执行前重新计算摘要。未接入自动标定文件校验的厂商本体须按 SDK 自行核对。
- 设备命令默认只预览。需要实机时，核对现场及本次 `identity` 输出后，才在对应步骤附加 `--execute --confirm-device` 和完整的 `confirm_device` 值。`bind-data` 写入来源时也使用该确认。确认码主要防止不同配置混用，无法认证接线、阻止伪造或限制实际电机运动。
- 旧方案如果没有可靠来源，先作为离线数据使用。完成正确登记后重新训练，勿修改旧实验卡让它看似匹配。预览、离线数据检查、训练服务器和真机控制器可以分开使用。

### 数据和留出验证

**数据来源**　`robotflow_source.json` 记录数据 ID、设备约定和数据内容摘要。`check` 返回结果中的 `data` 为共用数据问题，`hardware` 为设备不一致，`variants` 是各模型的问题，`source_issue` 说明数据来源能否用于真机。仅离线训练可以使用设备或来源尚未匹配的数据，实际模型仍须通过其数据检查。完整检查会读取全部帧并计算文件摘要，请给大数据集预留时间。

**划分**　启用离线验证后，按每回合的首条任务分组，每组留出末尾向上取整的比例。检查阶段预估训练和验证回合数。如果每组只有一回合，可能全部被留出。`edit-data --op split` 则生成独立数据副本，不会让训练器自动将同级 `val` 当作验证集。使用独立测试集时先确定评测方案，避免重复拆分。参考 [官方划分逻辑](https://github.com/huggingface/lerobot/blob/d490e472a5d1a207cfe0255caaaf74b6d66e4656/src/lerobot/datasets/factory.py#L229-L264)。

**编辑**　下面每项在 `edit-data --op` 后选择。追加 `--execute` 才生效。成功后检查新目录，再将工作台中的 ID 和路径切到新数据。如需真实回放，先确认新副本的实际采集来源。

| 操作 | 目录后缀 | 特别说明 |
| --- | --- | --- |
| `modify_tasks` | `_tasks` | 先复制独立副本，再由上游编辑 |
| `delete_episodes` | `_cleaned` | 受检回合号从 0 开始，禁止删除全部 |
| `split` | `_split` | 子目录 `train`、`val`，可含 `test` |
| `merge` | `_merged` | 来源 ID 与本地路径按顺序一一对应，先核对字段、设备、标定、任务和帧率。未给出本地来源时遵循上游的缓存或 Hub 行为 |
| `remove_features` | `_pruned` | 删除视角后同步调整相机或模型配置 |
| `convert_video` | `_video` | 新副本缺回合任务列时，按完全对应的回合编号和长度补回，再解码检查 |
| `recompute_stats` | `_stats` | 重算统计，旧来源记录若被复制则在新目录中转为父数据记录 |

对完整数据读取的校验不能证明物体放对了位置、动作没有碰撞或画面已经物理同步。请保留视频回看和手工抽查。

### 训练、续训与远程推理

每个变体的输出目录为 `runs/<run>/<hardware>/<deviceId>/<variantId>/`。记录包括 `robotflow.json`、每个数字检查点的 `robotflow_step.json` 和同级 `<variantId>.history`。训练退出后验证新生成的数字目录。若上游在保存后报错，运行器保留现场并报告失败。

- 续训沿用原有策略、数据、设备、标定、输入处理和优化配置。修改总步数时，新总步数须大于已保存步数。部分手动调度器的参数也依赖总步数，遇到签名变化请另建实验。续训读取保存的训练配置和状态。
- 本地可选 `last` 或具体数字，推荐评测记录写数字。工作台为长日程保留至多 16 个预览点，仍可在终端选择其他实际节点。
- 远程变体先使用 `policy-server --variant <ID> --checkpoint <数字> --out <新目录>`。这会检查本地可部署产物并导出 `policy_server.json`。在服务端核对路径、网络和权限，按上游文档单独启动。客户端执行时必须给出数字步数和服务端实际报告的 `--expected-artifact`。不要把本地数据摘要当作服务端标识。服务端参数只验证了解码，尚未做网络联调。[上游远程推理说明](https://github.com/huggingface/lerobot/blob/9f4476652dc4371618fcbe1607620e2e3b9e46a2/docs/source/remote_inference.mdx)。
- 远程身份核对、设备确认、文件摘要和本地记录都不能替代驱动级实时保护。不要直接对外暴露未经核验的策略服务。
- Ubuntu 安装脚本的源码提交固定，软件依赖仍须根据 Python、GPU、CUDA 和驱动环境复核。串口配置下 CAN 脚本不执行接口变更。CAN 配置只处理填写的接口，默认只读检查。现场确认可停机后才使用 `--apply`。先替换 udev 的 `REPLACE_...` 值，保留 `ATTRS{serial}` 属性名。[systemd udev 手册](https://www.freedesktop.org/software/systemd/man/latest/udev.html) 与 [内核 SocketCAN 文档](https://docs.kernel.org/networking/can.html)。
