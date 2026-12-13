#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -eq 0 ]]; then
  echo "Error: Do not run this script with sudo/root. It installs systemd user services." >&2
  exit 1
fi

for cmd in curl unzip systemctl python3; do
  if ! command -v "${cmd}" >/dev/null 2>&1; then
    echo "Error: Required command '${cmd}' not found." >&2
    exit 1
  fi
done

REPO="wholee/HyperLED"
RELEASE_ZIP_URL="https://github.com/${REPO}/releases/latest/download/HyperLED.zip"

INSTALL_DIR="$(pwd)/hyperled"
SETTINGS_DIR="${INSTALL_DIR}/settings"
RUNTIME_DIR="${INSTALL_DIR}/data"
SYSTEMD_USER_DIR="${HOME}/.config/systemd/user"

prompt_positive_int() {
  local prompt_text="$1"
  local default_val="$2"
  local input
  while true; do
    read -r -p "${prompt_text} [${default_val}]: " input
    input="${input:-${default_val}}"
    if [[ "${input}" =~ ^[1-9][0-9]*$ ]]; then
      printf '%s\n' "${input}"
      return 0
    fi
    echo "Please enter a positive whole number." >&2
  done
}

echo "HyperLED Standalone Setup"
echo "Press Enter to accept the default value in [brackets]."
echo

# 1. Local vs Remote HyperHDR
USE_REMOTE=false
REMOTE_IP=""
REMOTE_PORT="19400"
while true; do
  read -r -p "Use local HyperHDR on this device or a remote HyperHDR server? (local/remote) [local]: " MODE_INPUT
  MODE_INPUT="${MODE_INPUT:-local}"
  case "${MODE_INPUT,,}" in
    local|l)
      USE_REMOTE=false
      break
      ;;
    remote|r)
      USE_REMOTE=true
      while true; do
        read -r -p "Remote HyperHDR IP address or hostname: " REMOTE_IP
        if [[ -z "${REMOTE_IP}" ]]; then
          echo "Remote IP/hostname cannot be empty." >&2
        elif [[ "${REMOTE_IP}" =~ [[:space:]] ]]; then
          echo "Remote IP/hostname cannot contain spaces." >&2
          REMOTE_IP=""
        else
          break
        fi
      done
      REMOTE_PORT="$(prompt_positive_int "Remote HyperHDR FlatBuffers port (-p)" "19400")"
      break
      ;;
    *)
      echo "Please enter 'local' or 'remote'." >&2
      ;;
  esac
done

# 2. Capture resolution & FPS
CAPTURE_WIDTH="$(prompt_positive_int "Capture width in pixels (-w)" "128")"
CAPTURE_HEIGHT="$(prompt_positive_int "Capture height in pixels (-h)" "72")"
CAPTURE_FPS="$(prompt_positive_int "Capture framerate / FPS (-f)" "30")"

echo
echo "Summary of actions:"
echo "  - Install directory: ${INSTALL_DIR}"
echo "  - Capture settings:  ${CAPTURE_WIDTH}x${CAPTURE_HEIGHT} @ ${CAPTURE_FPS} FPS"
if [[ "${USE_REMOTE}" == true ]]; then
  echo "  - HyperHDR target:   Remote (${REMOTE_IP}:${REMOTE_PORT})"
  echo "  - Systemd service:   hyperled-bridge.service"
else
  echo "  - HyperHDR target:   Local headless HyperHDR + Local Web UI (http://127.0.0.1:8095)"
  echo "  - Systemd service:   hyperled.service"
fi
echo

# Stop existing standalone services (including legacy v1.x units) before updating binaries
systemctl --user stop hyperled.service hyperled-bridge.service hyperhdr.service 2>/dev/null || true

mkdir -p "${INSTALL_DIR}/bin" "${SYSTEMD_USER_DIR}"

TMP_ZIP="$(mktemp /tmp/HyperLED.XXXXXX.zip)"
TMP_UNPACK="$(mktemp -d /tmp/hyperled-unpack.XXXXXX)"
trap 'rm -rf "${TMP_ZIP}" "${TMP_UNPACK}"' EXIT

echo "Downloading HyperLED.zip from latest release..."
curl -fL --progress-bar "${RELEASE_ZIP_URL}" -o "${TMP_ZIP}"

if [[ "${USE_REMOTE}" == false ]]; then
  echo "Extracting HyperLED standalone bundle..."
  mkdir -p "${SETTINGS_DIR}" "${RUNTIME_DIR}"
  unzip -qo "${TMP_ZIP}" -d "${TMP_UNPACK}"
  cp -a "${TMP_UNPACK}/HyperLED/." "${INSTALL_DIR}/"
  chmod +x \
    "${INSTALL_DIR}/bin/hyperled-bridge" \
    "${INSTALL_DIR}/bin/hyperled-tray" \
    "${INSTALL_DIR}/bin/HyperHDR-custom.AppImage"

  # Migrate legacy v1.x standalone userdata/db/hyperhdr.db if upgrading
  if [[ -f "${INSTALL_DIR}/userdata/db/hyperhdr.db" && ! -f "${RUNTIME_DIR}/hyperhdr/db/hyperhdr.db" ]]; then
    echo "Migrating existing HyperHDR database from userdata/db/hyperhdr.db..."
    mkdir -p "${RUNTIME_DIR}/hyperhdr/db"
    cp -a "${INSTALL_DIR}/userdata/db/hyperhdr.db" "${RUNTIME_DIR}/hyperhdr/db/hyperhdr.db"
  fi

  # Seed or update settings.json with autostart and chosen resolution/FPS
  python3 - "${SETTINGS_DIR}/settings.json" "${CAPTURE_WIDTH}" "${CAPTURE_HEIGHT}" "${CAPTURE_FPS}" <<'PY'
import json
import sys
from pathlib import Path

cfg_path = Path(sys.argv[1])
width, height, fps = int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])

cfg = {}
if cfg_path.is_file():
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            cfg = loaded
    except Exception:
        cfg = {}

cfg.setdefault("auto_hdr", True)
cfg.setdefault("exclude_steam_overlay", True)
cfg.setdefault("desktop_mode_capture", True)
cfg.setdefault("desktop_tray_icon", True)
cfg.setdefault("web_ui_port", 8095)
cfg["autostart_hyperhdr"] = True
cfg["autostart_bridge"] = True
cfg["width"] = width
cfg["height"] = height
cfg["fps"] = fps

cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
PY
else
  echo "Extracting hyperled-bridge..."
  unzip -jo "${TMP_ZIP}" "HyperLED/bin/hyperled-bridge" -d "${INSTALL_DIR}/bin" >/dev/null
  chmod +x "${INSTALL_DIR}/bin/hyperled-bridge"
fi

echo "Creating systemd user service in ${SYSTEMD_USER_DIR}..."

systemd_quote() {
  local val="$1"
  val="${val//\\/\\\\}"
  val="${val//\"/\\\"}"
  val="${val//%/%%}"
  printf '"%s"' "${val}"
}

QUOTED_INSTALL_DIR="$(systemd_quote "${INSTALL_DIR}")"
QUOTED_SETTINGS_DIR="$(systemd_quote "${SETTINGS_DIR}")"
QUOTED_RUNTIME_DIR="$(systemd_quote "${RUNTIME_DIR}")"
QUOTED_MAIN_PY="$(systemd_quote "${INSTALL_DIR}/main.py")"
QUOTED_BRIDGE_BIN="$(systemd_quote "${INSTALL_DIR}/bin/hyperled-bridge")"

if [[ "${USE_REMOTE}" == false ]]; then
  # Retire legacy split units from v1.x standalone installs if present
  systemctl --user disable --now hyperled-bridge.service hyperhdr.service 2>/dev/null || true
  rm -f "${SYSTEMD_USER_DIR}/hyperled-bridge.service" "${SYSTEMD_USER_DIR}/hyperhdr.service"

  cat > "${SYSTEMD_USER_DIR}/hyperled.service" <<EOF
[Unit]
Description=HyperLED Standalone Controller (Headless HyperHDR, Bridge, Web UI & Tray)
After=pipewire.service network-online.target
Wants=pipewire.service

[Service]
Type=simple
WorkingDirectory=${QUOTED_INSTALL_DIR}
Environment=DECKY_PLUGIN_DIR=${QUOTED_INSTALL_DIR}
Environment=DECKY_PLUGIN_SETTINGS_DIR=${QUOTED_SETTINGS_DIR}
Environment=DECKY_PLUGIN_RUNTIME_DIR=${QUOTED_RUNTIME_DIR}
ExecStart=/usr/bin/python3 ${QUOTED_MAIN_PY} --standalone
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
else
  systemctl --user disable --now hyperled.service hyperhdr.service 2>/dev/null || true
  rm -f "${SYSTEMD_USER_DIR}/hyperled.service" "${SYSTEMD_USER_DIR}/hyperhdr.service"

  cat > "${SYSTEMD_USER_DIR}/hyperled-bridge.service" <<EOF
[Unit]
Description=HyperLED Capture Bridge (Remote HyperHDR)
After=pipewire.service network-online.target

[Service]
Type=simple
WorkingDirectory=${QUOTED_INSTALL_DIR}
ExecStart=${QUOTED_BRIDGE_BIN} -i ${REMOTE_IP} -p ${REMOTE_PORT} -w ${CAPTURE_WIDTH} -h ${CAPTURE_HEIGHT} -f ${CAPTURE_FPS}
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
EOF
fi

echo "Reloading systemd user daemon and enabling/starting service..."
systemctl --user daemon-reload
if [[ "${USE_REMOTE}" == false ]]; then
  systemctl --user enable --now hyperled.service
else
  systemctl --user enable --now hyperled-bridge.service
fi

echo
echo "Done! Service is installed, enabled for autostart, and started."
echo "Files location: ${INSTALL_DIR}"
if [[ "${USE_REMOTE}" == false ]]; then
  PIN_FILE="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/hyperled/webui-pin.txt"
  sleep 1
  echo "HyperLED Local Web UI: http://127.0.0.1:8095"
  echo "  - In Desktop Mode: click the HyperLED system tray icon for 1-click browser login."
  if [[ -f "${PIN_FILE}" ]]; then
    echo "  - Local 6-digit setup PIN: $(cat "${PIN_FILE}") (from ${PIN_FILE})"
  else
    echo "  - Local 6-digit setup PIN file: ${PIN_FILE}"
  fi
  echo "  - Over SSH from another PC: ssh -L 8095:127.0.0.1:8095 $(whoami)@<host-ip>"
  echo "  - For Desktop Mode capture (Wayland/X11): sudo setcap cap_sys_admin+ep \"${INSTALL_DIR}/bin/hyperled-bridge\" && systemctl --user restart hyperled.service"
else
  echo "Streaming to remote HyperHDR at ${REMOTE_IP}:${REMOTE_PORT}"
fi
