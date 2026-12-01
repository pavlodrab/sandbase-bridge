#!/bin/sh
# systemd-сервис. Запуск: sudo ./install.sh [порт]
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${1:-12063}"
NAME="deepseek-free"
python3 - "$DIR/config.json" "$PORT" <<'PYCFG'
import json, sys
path, port = sys.argv[1], sys.argv[2]
d = json.load(open(path))
d["listen"] = "127.0.0.1:" + port
json.dump(d, open(path, "w"), indent=2)
PYCFG
if ! python3 -c "import aiohttp" 2>/dev/null; then
  python3 -m pip install -q --break-system-packages -r "$DIR/requirements.txt" \
    || pip3 install -q --break-system-packages -r "$DIR/requirements.txt" \
    || apt-get install -y python3-aiohttp
fi
cat > /etc/systemd/system/$NAME.service <<UNIT
[Unit]
Description=Free DeepSeek bridge
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$DIR
ExecStart=/usr/bin/python3 -u $DIR/server.py
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now $NAME
sleep 1
systemctl --no-pager status $NAME | head -10
