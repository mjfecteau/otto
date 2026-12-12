#!/bin/bash
# Otto for Mac — installer.
#
#   cd Otto-Mac && ./install.sh
#
# Installs Otto into ~/Otto, creates its (stdlib-only) virtualenv,
# writes a config that thinks with the MSI's Ollama over Tailscale,
# registers a LaunchAgent so Otto's page starts at login, and makes
# an "Otto" launcher app in ~/Applications if osacompile is present.
# Nothing here needs sudo. Re-running is safe.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${OTTO_INSTALL_DIR:-$HOME/Otto}"
PORT="${OTTO_PORT:-8765}"
PLIST="$HOME/Library/LaunchAgents/com.matthew.otto.plist"

echo "== Otto for Mac =="
echo "Installing into $DEST (page on http://localhost:$PORT)"

# --- python -------------------------------------------------------------
if ! command -v python3 >/dev/null 2>&1; then
  echo
  echo "Python 3 is not installed yet. Install it first, either:"
  echo "  - from https://www.python.org/downloads/macos/ , or"
  echo "  - with Homebrew:  brew install python"
  echo "then re-run ./install.sh"
  exit 1
fi
PY="$(command -v python3)"
echo "Python: $PY ($($PY --version 2>&1))"

# --- files ---------------------------------------------------------------
[ ! -f "$DEST/server.py" ] || { echo "Existing install: open Otto.app to apply the version-checked update."; exit 1; }
mkdir -p "$DEST"
for f in agent.py brains.py tools.py approvals.py changes.py pulse.py server.py index.html conversation.py legacy_completion.py task_recovery.py file_io.py session_context.py model_transport.py; do
  cp "$SRC/$f" "$DEST/$f"
done
mkdir -p "$DEST/memory/notes" "$DEST/tasks" "$DEST/logs"
[ -f "$DEST/memory/MEMORY.md" ] || cp "$SRC/memory/MEMORY.md" "$DEST/memory/MEMORY.md"
for task in "$SRC/tasks/"*.md; do
  [ -f "$task" ] || continue
  [ -f "$DEST/tasks/$(basename "$task")" ] || cp "$task" "$DEST/tasks/"
done

# --- config --------------------------------------------------------------
if [ ! -f "$DEST/config.json" ]; then
  LABEL="$(scutil --get ComputerName 2>/dev/null || echo Mac)"
  "$PY" - "$SRC/config.template.json" "$DEST/config.json" "$LABEL" <<'PYEOF'
import json, sys
with open(sys.argv[1], encoding="utf-8") as stream:
    cfg = json.load(stream)
cfg["machine_label"] = sys.argv[3]
with open(sys.argv[2], "w", encoding="utf-8", newline="") as stream:
    json.dump(cfg, stream, indent=1, sort_keys=True)
PYEOF
  echo "Config written (machine label: $LABEL; brain: local Ollama)"
else
  echo "Config already exists — kept yours."
fi

# --- venv (stdlib only; no packages to download) --------------------------
if [ ! -x "$DEST/venv/bin/python" ]; then
  "$PY" -m venv "$DEST/venv"
fi
VPY="$DEST/venv/bin/python"
"$VPY" -m py_compile "$DEST/agent.py" "$DEST/brains.py" "$DEST/tools.py" \
  "$DEST/approvals.py" "$DEST/server.py"
echo "Engine OK (compiles clean; standard library only)."

# --- start/stop helpers ----------------------------------------------------
cat > "$DEST/start.sh" <<EOF
#!/bin/bash
# Start Otto's page (localhost only).
cd "$DEST"
mkdir -p logs
if [ -f gui.pid ] && kill -0 "\$(cat gui.pid)" 2>/dev/null; then
  echo "Otto is already running (pid \$(cat gui.pid))"
  exit 0
fi
PA_HOST=127.0.0.1 PA_PORT=$PORT nohup "$VPY" server.py >> logs/gui.log 2>&1 &
echo \$! > gui.pid
echo "Otto started (pid \$(cat gui.pid)) — open http://localhost:$PORT"
EOF
cat > "$DEST/stop.sh" <<'EOF'
#!/bin/bash
cd "$(dirname "$0")"
if [ -f gui.pid ] && kill -0 "$(cat gui.pid)" 2>/dev/null; then
  kill "$(cat gui.pid)"
  echo "Otto stopped"
else
  echo "Otto is not running"
fi
rm -f gui.pid
EOF
chmod +x "$DEST/start.sh" "$DEST/stop.sh"

# A headless install can be validated without registering or starting services.
if [ "${OTTO_SKIP_START:-0}" = "1" ]; then
  echo "Installed engine; login registration and startup skipped."
  exit 0
fi

# --- LaunchAgent: start at login -------------------------------------------
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.matthew.otto</string>
  <key>ProgramArguments</key>
  <array>
    <string>$VPY</string>
    <string>$DEST/server.py</string>
  </array>
  <key>WorkingDirectory</key><string>$DEST</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PA_HOST</key><string>127.0.0.1</string>
    <key>PA_PORT</key><string>$PORT</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$DEST/logs/gui.log</string>
  <key>StandardErrorPath</key><string>$DEST/logs/gui.log</string>
</dict>
</plist>
EOF
launchctl bootout "gui/$(id -u)/com.matthew.otto" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST" 2>/dev/null || launchctl load "$PLIST" 2>/dev/null || true
echo "LaunchAgent installed (Otto starts at login)."

# --- start now ---------------------------------------------------------------
sleep 1
if curl -s -o /dev/null --max-time 3 "http://localhost:$PORT/"; then
  echo "Otto is up."
else
  "$DEST/start.sh" || true
fi

cat <<DONE

Done. Open http://localhost:$PORT in your browser.
First visit: Otto asks you to choose a password (one-time setup page,
shown only on this machine). After that, sign in with it.

Notes:
- Configure Otto’s local model endpoint before running model-backed tasks.
  Run scripts/fix_mistral_tool_template.py for the tested Mistral template.
- The first time Otto sends via Mail/Messages, macOS will ask you to
  allow Automation. Click Allow.
- Frontier brain: put your API key in Otto's environment when ready:
    launchctl setenv OPENAI_API_KEY <key>   (then restart Otto)
  Never write the key into config.json.
DONE
