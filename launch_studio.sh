#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "${HERE}"
PORT="${ROBOTFLOW_PORT:-8765}"
URL="http://127.0.0.1:${PORT}/"

echo "============================================================"
echo " RobotFlow v3 Studio · 按键式数采 / 体检 / 训练 / 评测工作台"
echo " 工作目录: ${HERE}"
echo " 访问地址: ${URL}"
echo " 离线兼容: 也可直接双击 ${HERE}/RobotFlow.html"
echo "============================================================"

exec python3 "${HERE}/src/studio_server.py" --host 127.0.0.1 --port "${PORT}"
