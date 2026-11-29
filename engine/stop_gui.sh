#!/bin/bash
# Stop the personal-agent web GUI.
cd "$(dirname "$0")"
if [ -f gui.pid ]; then
  kill "$(cat gui.pid)" 2>/dev/null && echo "GUI stopped"
  rm -f gui.pid
else
  echo "GUI not running (no gui.pid)"
fi
