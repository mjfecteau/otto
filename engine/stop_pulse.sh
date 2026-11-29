#!/bin/bash
# Stop Otto's Pulse scheduler.
cd "$(dirname "$0")"
if [ -f pulse.pid ]; then
  kill "$(cat pulse.pid)" 2>/dev/null && echo "Pulse stopped"
  rm -f pulse.pid
else
  echo "Pulse not running (no pulse.pid)"
fi
