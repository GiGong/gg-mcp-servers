#!/usr/bin/env bash
# Run one server as a background service that starts at login and restarts
# after an abnormal exit: a launchd agent on macOS, a systemd user service on
# Linux.
#
#   ./deploy/install.sh stocks
#   LABEL=com.myname.gg-mcp-stocks ./deploy/install.sh stocks   # macOS only
#   ./deploy/install.sh --uninstall stocks
#
# Re-run after editing that server's .env to pick up the new configuration.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

usage() {
  echo "usage: $0 [--uninstall] <server>    (available: $(ls "$REPO_DIR/servers" | tr '\n' ' '))" >&2
  exit 1
}

UNINSTALL=0
SERVER=""
for arg in "$@"; do
  case "$arg" in
    --uninstall) UNINSTALL=1 ;;
    -*) echo "error: unknown option: $arg" >&2; usage ;;
    *)
      [[ -z "$SERVER" ]] || { echo "error: one server at a time" >&2; usage; }
      SERVER="${arg%/}"
      ;;
  esac
done
[[ -n "$SERVER" ]] || usage

SERVER_DIR="$REPO_DIR/servers/$SERVER"

[[ -d "$SERVER_DIR" ]] || { echo "error: no such server: $SERVER_DIR" >&2; exit 1; }

case "$(uname -s)" in
  Darwin) SYSTEM=launchd ;;
  Linux) SYSTEM=systemd ;;
  *)
    echo "error: unsupported system '$(uname -s)'. Supported: macOS (launchd), Linux (systemd)." >&2
    exit 1
    ;;
esac

check_systemd_user() {
  command -v systemctl >/dev/null 2>&1 || {
    echo "error: systemctl not found. On Linux this installer needs systemd." >&2
    exit 1
  }
  systemctl --user show-environment >/dev/null 2>&1 || {
    echo "error: no systemd user session ('systemctl --user' failed)." >&2
    echo "       Run this from your own login session, not through sudo or su." >&2
    exit 1
  }
}

# Uninstall finds services by the server directory they run in, so it needs no
# .env or venv and also removes one installed under a custom LABEL. It leaves
# .env and logs/ alone.
uninstall_launchd() {
  local agents="$HOME/Library/LaunchAgents"
  local domain="gui/$(id -u)"
  local plist label
  for plist in "$agents/"*.plist; do
    [[ -e "$plist" ]] || continue
    grep -qF "<string>$SERVER_DIR</string>" "$plist" 2>/dev/null || continue
    label="$(basename "$plist" .plist)"
    launchctl bootout "$domain/$label" 2>/dev/null || true
    rm -f "$plist"
    echo "removed: $plist"
    REMOVED=1
  done
}

uninstall_systemd() {
  check_systemd_user
  local units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  local unit name
  for unit in "$units/"*.service; do
    [[ -e "$unit" ]] || continue
    grep -qxF "WorkingDirectory=${SERVER_DIR//\%/%%}" "$unit" 2>/dev/null || continue
    name="$(basename "$unit" .service)"
    systemctl --user disable --now --quiet "$name" 2>/dev/null || true
    rm -f "$unit"
    echo "removed: $unit"
    REMOVED=1
  done
  if (( REMOVED )); then
    systemctl --user daemon-reload
  fi
}

if (( UNINSTALL )); then
  REMOVED=0
  "uninstall_$SYSTEM"
  (( REMOVED )) || echo "nothing to remove: no service runs $SERVER_DIR"
  exit 0
fi

[[ -f "$SERVER_DIR/.env" ]] || {
  echo "error: $SERVER_DIR/.env not found. Copy .env.example and fill it in." >&2
  exit 1
}

PYTHON="$REPO_DIR/.venv/bin/python"
[[ -x "$PYTHON" ]] || {
  echo "error: $PYTHON not found. Run: uv sync" >&2
  exit 1
}

# The command comes from the first [project.scripts] entry in the server's
# pyproject.toml, so the installer does not assume any naming scheme.
NAME="$("$PYTHON" - "$SERVER_DIR/pyproject.toml" <<'PY'
import sys
import tomllib

with open(sys.argv[1], "rb") as f:
    scripts = tomllib.load(f).get("project", {}).get("scripts", {})
print(next(iter(scripts), ""))
PY
)"
[[ -n "$NAME" ]] || {
  echo "error: no [project.scripts] entry in $SERVER_DIR/pyproject.toml" >&2
  exit 1
}

BIN="$REPO_DIR/.venv/bin/$NAME"
[[ -x "$BIN" ]] || {
  echo "error: $BIN not found. Run: uv sync" >&2
  exit 1
}

LOG_DIR="$REPO_DIR/logs"

PORT="$(grep -E '^MCP_PORT=' "$SERVER_DIR/.env" | cut -d= -f2- | tr -d '[:space:]' || true)"
[[ -n "$PORT" ]] || {
  echo "error: MCP_PORT is not set in $SERVER_DIR/.env" >&2
  exit 1
}

install_launchd() {
  local label="${LABEL:-com.local.$NAME}"
  local agents="$HOME/Library/LaunchAgents"
  local target="$agents/$label.plist"
  local domain="gui/$(id -u)"

  # Guard against a second copy of the same server under a different label,
  # which would fight over the port and crash-loop.
  local plist other
  for plist in "$agents/"*.plist; do
    [[ -e "$plist" ]] || continue
    other="$(basename "$plist" .plist)"
    [[ "$other" == "$label" ]] && continue
    if grep -q "servers/$SERVER\b" "$plist" 2>/dev/null; then
      echo "error: '$other' already runs servers/$SERVER (port $PORT would clash)." >&2
      echo "       Keep it and pass LABEL=$other, or remove it first:" >&2
      echo "         launchctl bootout $domain/$other && rm '$plist'" >&2
      exit 1
    fi
  done

  mkdir -p "$agents" "$LOG_DIR"

  sed -e "s|__BIN__|$BIN|g" \
      -e "s|__SERVER_DIR__|$SERVER_DIR|g" \
      -e "s|__LOG_DIR__|$LOG_DIR|g" \
      -e "s|__NAME__|$NAME|g" \
      -e "s|__LABEL__|$label|g" \
      "$REPO_DIR/deploy/com.example.mcp.plist" > "$target"
  # launchd refuses a job file that others can write to.
  chmod 644 "$target"

  launchctl bootout "$domain/$label" 2>/dev/null || true
  # bootout returns before the old instance is gone. Bootstrapping too early
  # fails with "Bootstrap failed: 5: Input/output error", so wait it out.
  for _ in $(seq 1 20); do
    launchctl print "$domain/$label" >/dev/null 2>&1 || break
    sleep 0.5
  done
  launchctl bootstrap "$domain" "$target"
  launchctl enable "$domain/$label"
  launchctl kickstart -k "$domain/$label"

  echo "installed: $target"
  LOG_HINT="check $LOG_DIR/$NAME.launchd.log"
}

install_systemd() {
  check_systemd_user

  local units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  local target="$units/$NAME.service"

  # Same guard as on macOS: one unit per server.
  local unit other
  for unit in "$units/"*.service; do
    [[ -e "$unit" ]] || continue
    other="$(basename "$unit" .service)"
    [[ "$other" == "$NAME" ]] && continue
    if grep -q "servers/$SERVER\b" "$unit" 2>/dev/null; then
      echo "error: '$other' already runs servers/$SERVER (port $PORT would clash)." >&2
      echo "       Remove it first:" >&2
      echo "         systemctl --user disable --now $other && rm '$unit'" >&2
      exit 1
    fi
  done

  mkdir -p "$units" "$LOG_DIR"

  # systemd reads % as the start of a specifier, so paths need it doubled.
  sed -e "s|__BIN__|${BIN//\%/%%}|g" \
      -e "s|__SERVER_DIR__|${SERVER_DIR//\%/%%}|g" \
      -e "s|__NAME__|$NAME|g" \
      "$REPO_DIR/deploy/example-mcp.service" > "$target"
  chmod 644 "$target"

  systemctl --user daemon-reload
  systemctl --user enable --quiet "$NAME"
  systemctl --user restart "$NAME"

  echo "installed: $target"
  if ! loginctl show-user "$(id -un)" --property=Linger 2>/dev/null | grep -q '=yes'; then
    echo "note: user services stop when you log out. To keep it running:"
    echo "        loginctl enable-linger $(id -un)"
  fi
  LOG_HINT="check: journalctl --user -u $NAME"
}

"install_$SYSTEM"

echo "waiting for the server to come up..."

for _ in $(seq 1 20); do
  if curl -fsS --max-time 2 "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then
    echo "healthy: http://127.0.0.1:$PORT/healthz"
    curl -s "http://127.0.0.1:$PORT/healthz"; echo
    exit 0
  fi
  sleep 1
done

echo "error: the server did not become healthy on port $PORT." >&2
echo "       $LOG_HINT" >&2
exit 1
