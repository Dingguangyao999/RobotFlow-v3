#!/usr/bin/env bash
# RobotFlow v2 · Ubuntu 只读预检。可指定一个已存在的数据盘目录，默认检查当前目录。
set -u
shopt -s nullglob
warnings=0
ok()   { printf '[正常] %s\n' "$*"; }
note() { printf '[提示] %s\n' "$*"; }
warn() { printf '[检查] %s\n' "$*"; warnings=$((warnings + 1)); }
has()  { command -v "$1" >/dev/null 2>&1; }

printf 'RobotFlow Ubuntu 预检 · 不安装依赖、不写入设备、不启动 LeRobot\n'
if [[ -r /etc/os-release ]]; then
    distro=$(awk -F= '$1=="ID" {gsub(/"/,"",$2); print $2}' /etc/os-release)
    release=$(awk -F= '$1=="VERSION_ID" {gsub(/"/,"",$2); print $2}' /etc/os-release)
    case "$distro/$release" in
        ubuntu/22.04|ubuntu/24.04) ok "Ubuntu $release" ;;
        *) warn "当前系统 $distro $release，请核对 Ubuntu 22.04 或 24.04 的依赖差异。" ;;
    esac
else
    warn '无法读取 /etc/os-release，请确认正在目标 Ubuntu 主机上执行。'
fi

groups_now=" $(id -nG) "
for group in dialout video; do
    if [[ $groups_now == *" $group "* ]]; then
        ok "当前会话已加入 $group 组"
    else
        warn "缺少 $group 组，建议由管理员执行 sudo usermod -aG $group \"\$USER\" 后重新登录。"
    fi
done

for directory in /dev/serial/by-id /dev/v4l/by-id; do
    entries=("$directory"/*)
    if (( ${#entries[@]} == 0 )); then
        warn "$directory 没有持久设备路径，请检查连接、udev 规则和容器设备映射。"
    fi
    for path in "${entries[@]}"; do
        if [[ -r $path && -w $path ]]; then
            ok "$path -> $(readlink -f -- "$path")"
        else
            warn "$path 不可读写，请核对设备连接和用户组。"
        fi
    done
done

if has ip && can=$(ip -details link show dev can0 2>/dev/null); then
    printf 'SocketCAN %s\n' "$can"
    if [[ $can == *"state DOWN"* || $can == *"BUS-OFF"* || $can != *"UP"* ]]; then
        warn 'can0 未正常启用。停机后按厂商说明核对终端电阻、比特率和 CAN FD 配置。'
    else
        ok '已检测到 can0，请核对仲裁速率和数据速率。'
    fi
else
    note '未发现 SocketCAN can0。使用 CAN 时请检查 iproute2、驱动和接口名。'
fi

timers=(/sys/bus/usb-serial/devices/ttyUSB*/latency_timer)
if (( ${#timers[@]} == 0 )); then
    note '未发现 USB latency_timer，仅部分 USB 串口支持此项。'
fi
for timer in "${timers[@]}"; do
    if [[ -r $timer ]] && read -r latency < "$timer"; then
        if [[ $latency == 1 ]]; then
            ok "$timer 为 1 ms"
        else
            note "$timer 为 $latency ms，确认适配器支持后可按序列号单独设置低延迟。"
        fi
    else
        warn "无法读取 $timer，请检查 sysfs 权限。"
    fi
done
note '多相机可用 lsusb -t 检查带宽，优先分散到不同 USB 控制器。'

if has nvidia-smi && gpu=$(nvidia-smi 2>&1); then
    ok 'nvidia-smi 可用，以下 CUDA 版本表示驱动能力。'
    printf '%s\n' "$gpu"
else
    warn 'nvidia-smi 不可用。使用 GPU 时核对 NVIDIA 驱动和容器 GPU 映射。'
fi
if has nvcc; then
    nvcc --version || warn 'CUDA 编译器无法运行，请核对 Toolkit 安装。'
else
    note '未发现 nvcc，编译 CUDA 扩展时需要对应 Toolkit。请另行核对 PyTorch 运行环境。'
fi

for tool in ffmpeg v4l2-ctl; do
    if has "$tool"; then
        ok "$tool 位于 $(command -v "$tool")"
    else
        warn "缺少 $tool，建议安装 ffmpeg 和 v4l-utils。"
    fi
done

volume=${1:-.}
if space=$(df -Pk -- "$volume" 2>/dev/null); then
    kib=$(awk 'NR==2 {print $4}' <<< "$space")
    if [[ $kib =~ ^[0-9]+$ ]]; then
        gib=$((kib / 1024 / 1024))
        if (( gib < 20 )); then
            warn "$volume 可用空间仅 $gib GiB。请为视频、处理副本和多个检查点预留空间。"
        else
            ok "$volume 可用空间 $gib GiB，按实际数据量复核预算。"
        fi
    else
        warn '无法解析磁盘可用空间，请手动运行 df -h。'
    fi
else
    warn "$volume 不可访问，请指定已挂载的数据目录。"
fi

for cli in lerobot-find-port lerobot-find-cameras lerobot-calibrate lerobot-teleoperate \
           lerobot-record lerobot-replay lerobot-dataset-viz lerobot-edit-dataset \
           lerobot-train lerobot-rollout lerobot-policy-server; do
    if has "$cli"; then
        ok "$cli 位于 $(command -v "$cli")"
    else
        warn "未找到 $cli，请核对 LeRobot 版本、所选 extras 及当前 Python 环境。"
    fi
done
printf '巡检完成，共 %d 项需复核。按本次使用的设备和功能处理，仍需现场确认急停、限位和标定。\n' "$warnings"
