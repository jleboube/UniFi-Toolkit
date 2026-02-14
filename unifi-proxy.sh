#!/bin/bash
# ==========================================================================
# UniFi Proxy - socat forwarder for Docker Desktop (macOS)
# ==========================================================================
# Docker Desktop (macOS) runs containers in a VM that cannot always route
# traffic to LAN devices. This script bridges the gap using socat:
#
#   Container  -->  host.docker.internal:9443  -->  192.168.100.1:443
#
# Commands:
#   ./unifi-proxy.sh start     - Start the forwarder (background)
#   ./unifi-proxy.sh stop      - Stop the forwarder
#   ./unifi-proxy.sh status    - Check if running + health check
#   ./unifi-proxy.sh install   - Auto-start on login (macOS LaunchAgent)
#   ./unifi-proxy.sh uninstall - Remove auto-start
#   ./unifi-proxy.sh health    - Test full chain (host -> controller)
# ==========================================================================

set -euo pipefail

CONTROLLER_IP="${UNIFI_CONTROLLER_IP:-192.168.100.1}"
CONTROLLER_PORT=443
LOCAL_PORT=9443
PIDFILE="/tmp/unifi-socat-proxy.pid"
SCRIPT_PATH="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
PLIST_NAME="com.unifi-toolkit.proxy"
PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_NAME}.plist"
LOG_DIR="$HOME/Library/Logs"
LOG_FILE="${LOG_DIR}/unifi-proxy.log"

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

_require_socat() {
  if ! command -v socat &>/dev/null; then
    echo "ERROR: socat not found. Install with: brew install socat"
    exit 1
  fi
}

_is_running() {
  # Check PID file first (manual start), then check for LaunchAgent-managed process
  if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    return 0
  fi
  # LaunchAgent starts socat directly without a PID file
  pgrep -f "socat TCP-LISTEN:${LOCAL_PORT}" &>/dev/null
}

_log() {
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"
}

# Check if the controller is reachable from the host
_controller_reachable() {
  curl -sk --connect-timeout 3 -o /dev/null -w "%{http_code}" \
    "https://${CONTROLLER_IP}:${CONTROLLER_PORT}/" 2>/dev/null | grep -qE '^[23]'
}

# Check if the local proxy port is accepting connections
_proxy_listening() {
  curl -sk --connect-timeout 3 -o /dev/null -w "%{http_code}" \
    "https://localhost:${LOCAL_PORT}/" 2>/dev/null | grep -qE '^[23]'
}

# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

cmd_start() {
  if _is_running; then
    echo "Already running (PID $(cat "$PIDFILE"))"
    return 0
  fi

  _require_socat

  # Verify controller is reachable before starting
  if ! _controller_reachable; then
    echo "WARNING: Controller at ${CONTROLLER_IP}:${CONTROLLER_PORT} is not reachable."
    echo "Starting proxy anyway - it will forward once the controller comes online."
  fi

  socat TCP-LISTEN:${LOCAL_PORT},fork,reuseaddr \
        TCP:${CONTROLLER_IP}:${CONTROLLER_PORT} &
  echo $! > "$PIDFILE"

  _log "Started socat proxy: localhost:${LOCAL_PORT} -> ${CONTROLLER_IP}:${CONTROLLER_PORT} (PID $!)"
  echo ""
  echo "In the UniFi Toolkit settings, use this controller URL:"
  echo "  https://host.docker.internal:${LOCAL_PORT}"
}

cmd_stop() {
  if [ -f "$PIDFILE" ]; then
    kill "$(cat "$PIDFILE")" 2>/dev/null
    rm -f "$PIDFILE"
    echo "Stopped."
  else
    echo "Not running."
  fi
}

cmd_status() {
  if _is_running; then
    local pid
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
      pid=$(cat "$PIDFILE")
    else
      pid=$(pgrep -f "socat TCP-LISTEN:${LOCAL_PORT}" | head -1)
    fi
    echo "Running (PID ${pid})  localhost:${LOCAL_PORT} -> ${CONTROLLER_IP}:${CONTROLLER_PORT}"

    # Quick health check
    if _proxy_listening; then
      echo "Health: OK - proxy is forwarding traffic"
    else
      echo "Health: DEGRADED - proxy process alive but port not responding"
    fi
  else
    echo "Not running."
    rm -f "$PIDFILE" 2>/dev/null

    # Check if LaunchAgent is installed
    if [ -f "$PLIST_PATH" ]; then
      echo "LaunchAgent is installed but proxy is not running."
      echo "Try: launchctl kickstart -k gui/$(id -u)/${PLIST_NAME}"
    fi
  fi
}

cmd_health() {
  local exit_code=0

  echo "UniFi Proxy Health Check"
  echo "========================"

  # 1. socat installed?
  if command -v socat &>/dev/null; then
    echo "[OK] socat is installed ($(which socat))"
  else
    echo "[FAIL] socat not installed (brew install socat)"
    exit_code=1
  fi

  # 2. Controller reachable from host?
  if _controller_reachable; then
    echo "[OK] Controller reachable at ${CONTROLLER_IP}:${CONTROLLER_PORT}"
  else
    echo "[FAIL] Controller NOT reachable at ${CONTROLLER_IP}:${CONTROLLER_PORT}"
    exit_code=1
  fi

  # 3. Proxy process running?
  if _is_running; then
    local proxy_pid
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
      proxy_pid=$(cat "$PIDFILE")
    else
      proxy_pid=$(pgrep -f "socat TCP-LISTEN:${LOCAL_PORT}" | head -1)
    fi
    echo "[OK] Proxy process running (PID ${proxy_pid})"
  else
    echo "[FAIL] Proxy process not running"
    exit_code=1
  fi

  # 4. Proxy port responding?
  if _proxy_listening; then
    echo "[OK] Proxy port ${LOCAL_PORT} responding"
  else
    echo "[FAIL] Proxy port ${LOCAL_PORT} not responding"
    exit_code=1
  fi

  # 5. Docker running?
  if docker info &>/dev/null 2>&1; then
    echo "[OK] Docker Desktop is running"

    # 6. Container can reach proxy?
    local container_check
    container_check=$(docker exec unifi-toolkit \
      curl -sk --connect-timeout 3 -o /dev/null -w "%{http_code}" \
      "https://host.docker.internal:${LOCAL_PORT}/" 2>/dev/null || echo "000")
    if echo "$container_check" | grep -qE '^[23]'; then
      echo "[OK] Container can reach controller via proxy (HTTP ${container_check})"
    else
      echo "[FAIL] Container cannot reach controller via proxy (HTTP ${container_check})"
      exit_code=1
    fi
  else
    echo "[WARN] Docker Desktop not running - cannot test container connectivity"
  fi

  # 7. LaunchAgent installed?
  if [ -f "$PLIST_PATH" ]; then
    echo "[OK] LaunchAgent installed (auto-start on login)"
  else
    echo "[INFO] LaunchAgent not installed (run: $0 install)"
  fi

  echo ""
  if [ $exit_code -eq 0 ]; then
    echo "All checks passed."
  else
    echo "Some checks failed. Run '$0 start' to start the proxy."
  fi

  return $exit_code
}

cmd_install() {
  _require_socat

  local socat_path
  socat_path="$(which socat)"

  mkdir -p "$HOME/Library/LaunchAgents" "$LOG_DIR"

  cat > "$PLIST_PATH" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${PLIST_NAME}</string>

  <key>ProgramArguments</key>
  <array>
    <string>${socat_path}</string>
    <string>TCP-LISTEN:${LOCAL_PORT},fork,reuseaddr</string>
    <string>TCP:${CONTROLLER_IP}:${CONTROLLER_PORT}</string>
  </array>

  <key>RunAtLoad</key>
  <true/>

  <key>KeepAlive</key>
  <dict>
    <key>SuccessfulExit</key>
    <false/>
  </dict>

  <key>ThrottleInterval</key>
  <integer>5</integer>

  <key>StandardOutPath</key>
  <string>${LOG_FILE}</string>
  <key>StandardErrorPath</key>
  <string>${LOG_FILE}</string>
</dict>
</plist>
PLIST

  # Load the agent
  launchctl bootstrap "gui/$(id -u)" "$PLIST_PATH" 2>/dev/null || \
    launchctl load "$PLIST_PATH" 2>/dev/null || true

  echo "LaunchAgent installed and loaded."
  echo ""
  echo "  Proxy:  localhost:${LOCAL_PORT} -> ${CONTROLLER_IP}:${CONTROLLER_PORT}"
  echo "  Plist:  ${PLIST_PATH}"
  echo "  Log:    ${LOG_FILE}"
  echo ""
  echo "The proxy will now auto-start on login and restart if it crashes."
  echo "To remove: $0 uninstall"
}

cmd_uninstall() {
  if [ -f "$PLIST_PATH" ]; then
    launchctl bootout "gui/$(id -u)/${PLIST_NAME}" 2>/dev/null || \
      launchctl unload "$PLIST_PATH" 2>/dev/null || true
    rm -f "$PLIST_PATH"
    echo "LaunchAgent removed. Proxy will no longer auto-start."
  else
    echo "LaunchAgent not installed."
  fi

  # Also stop the manual proxy if running
  cmd_stop
}

# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

case "${1:-status}" in
  start)     cmd_start ;;
  stop)      cmd_stop ;;
  status)    cmd_status ;;
  health)    cmd_health ;;
  install)   cmd_install ;;
  uninstall) cmd_uninstall ;;
  *)
    echo "Usage: $0 {start|stop|status|health|install|uninstall}"
    echo ""
    echo "  start     - Start the socat forwarder"
    echo "  stop      - Stop the forwarder"
    echo "  status    - Check if running + quick health"
    echo "  health    - Full diagnostic (host, proxy, container, Docker)"
    echo "  install   - Auto-start on login (macOS LaunchAgent)"
    echo "  uninstall - Remove auto-start and stop proxy"
    exit 1
    ;;
esac
