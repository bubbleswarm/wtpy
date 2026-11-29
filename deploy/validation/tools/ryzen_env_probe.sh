#!/bin/sh
# 只读环境复核（在 ryzen 上通过 Tabby MCP exec_command 执行；不写任何文件）。
echo "host=$(hostname)  uptime=$(uptime -p 2>/dev/null)"
echo "kernel=$(uname -sr)"
echo "groups=$(id -nG)"
echo "user=$(id -un) uid=$(id -u)"
timeout 25 docker info >/dev/null 2>&1 && echo "DOCKER_OK" || echo "DOCKER_DENIED: $(timeout 25 docker info 2>&1 | head -1)"
timeout 10 docker compose version 2>/dev/null | head -1
echo "--- ~/wt-validation ---"
ls -1 "$HOME/wt-validation" 2>/dev/null || echo "absent"
echo "--- py314 ---"
"$HOME/wt-validation/py314/bin/python3.14" -VV 2>&1 | head -1
echo "--- tools dir ---"
ls -1 "$HOME/wt-validation/tools" 2>/dev/null
echo "--- evidence file ---"
ls -l "$HOME/wt-validation/evidence-linux-native-probe.txt" 2>/dev/null || echo "evidence absent"
tail -2 "$HOME/wt-validation/evidence-linux-native-probe.txt" 2>/dev/null
echo "--- dirs that must stay untouched ---"
ls -d "$HOME/wtpy" "$HOME/wt-linux-verify" 2>/dev/null
echo "--- ports 18099/8099 ---"
ss -ltnH 2>/dev/null | awk '{print $4}' | grep -E ':(18099|8099)$' || echo "neither 18099 nor 8099 listening"
