#!/bin/bash
# Start the personal-agent web GUI (tailnet only, port 8765).
cd "$(dirname "$0")"
mkdir -p logs
if [ -f gui.pid ] && kill -0 "$(cat gui.pid)" 2>/dev/null; then
  echo "GUI already running (pid $(cat gui.pid))"
  exit 0
fi
nohup python3 server.py >> logs/gui.log 2>&1 &
echo $! > gui.pid
echo "GUI started (pid $(cat gui.pid)) — open http://127.0.0.1:8765"
