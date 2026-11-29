#!/bin/bash
# Start Otto's Pulse scheduler (website watchers + standing tasks).
cd "$(dirname "$0")"
mkdir -p logs
if [ -f pulse.pid ] && kill -0 "$(cat pulse.pid)" 2>/dev/null; then
  echo "Pulse already running (pid $(cat pulse.pid))"
  exit 0
fi
nohup python3 pulse.py >> logs/pulse.log 2>&1 &
echo $! > pulse.pid
echo "Pulse started (pid $(cat pulse.pid))"
