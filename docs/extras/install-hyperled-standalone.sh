#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -eq 0 ]]; then
  echo "Error: Do not run this script with sudo/root. It installs systemd user services." >&2
  exit 1
fi

for cmd in curl unzip systemctl; do
  if ! command -v "${cmd}" >/dev/null 2>&1; then
    echo "Error: Required command '${cmd}' not found." >&2
    exit 1
  fi
done

REPO="wholee/HyperLED"
RELEASE_ZIP_URL="https://github.com/${REPO}/releases/latest/download/HyperLED.zip"

INSTALL_DIR="$(pwd)/hyperled"
USERDATA_DIR="${INSTALL_DIR}/userdata"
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
  echo "  - HyperHDR target:   Local UNIX socket (/tmp/hyperhdr-domain)"
  echo "  - Systemd services:  hyperhdr.service, hyperled-bridge.service"
fi
echo

# Stop existing services if re-running to update binaries
systemctl --user stop hyperled-bridge.service hyperhdr.service 2>/dev/null || true

mkdir -p "${INSTALL_DIR}" "${SYSTEMD_USER_DIR}"
if [[ "${USE_REMOTE}" == false ]]; then
  mkdir -p "${USERDATA_DIR}"
fi

TMP_ZIP="$(mktemp /tmp/HyperLED.XXXXXX.zip)"
trap 'rm -f "${TMP_ZIP}"' EXIT

echo "Downloading HyperLED.zip from latest release..."
curl -fL --progress-bar "${RELEASE_ZIP_URL}" -o "${TMP_ZIP}"

echo "Extracting hyperled-bridge..."
unzip -jo "${TMP_ZIP}" "HyperLED/bin/hyperled-bridge" -d "${INSTALL_DIR}" >/dev/null
chmod +x "${INSTALL_DIR}/hyperled-bridge"

if [[ "${USE_REMOTE}" == false ]]; then
  echo "Extracting HyperHDR-custom.AppImage..."
  unzip -jo "${TMP_ZIP}" "HyperLED/bin/HyperHDR-custom.AppImage" -d "${INSTALL_DIR}" >/dev/null
  chmod +x "${INSTALL_DIR}/HyperHDR-custom.AppImage"
fi

echo "Creating systemd user service(s) in ${SYSTEMD_USER_DIR}..."

systemd_quote() {
  local val="$1"
  val="${val//\\/\\\\}"
  val="${val//\"/\\\"}"
  val="${val//%/%%}"
  printf '"%s"' "${val}"
}

QUOTED_INSTALL_DIR="$(systemd_quote "${INSTALL_DIR}")"
QUOTED_USERDATA_DIR="$(systemd_quote "${USERDATA_DIR}")"
QUOTED_HYPERHDR_BIN="$(systemd_quote "${INSTALL_DIR}/HyperHDR-custom.AppImage")"
QUOTED_BRIDGE_BIN="$(systemd_quote "${INSTALL_DIR}/hyperled-bridge")"

if [[ "${USE_REMOTE}" == false ]]; then
  cat > "${SYSTEMD_USER_DIR}/hyperhdr.service" <<EOF
[Unit]
Description=HyperHDR Ambilight Daemon
After=network-online.target

[Service]
Type=simple
WorkingDirectory=${QUOTED_INSTALL_DIR}
ExecStartPre=-/usr/bin/rm -f /tmp/hyperhdr-domain
ExecStart=${QUOTED_HYPERHDR_BIN} --userdata ${QUOTED_USERDATA_DIR}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

  cat > "${SYSTEMD_USER_DIR}/hyperled-bridge.service" <<EOF
[Unit]
Description=HyperLED Gamescope PipeWire Capture Bridge
After=pipewire.service hyperhdr.service
Wants=hyperhdr.service

[Service]
Type=simple
WorkingDirectory=${QUOTED_INSTALL_DIR}
ExecStart=${QUOTED_BRIDGE_BIN} -u /tmp/hyperhdr-domain -w ${CAPTURE_WIDTH} -h ${CAPTURE_HEIGHT} -f ${CAPTURE_FPS}
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
EOF
else
  # Disable local hyperhdr.service if switching from local to remote
  systemctl --user disable --now hyperhdr.service 2>/dev/null || true

  cat > "${SYSTEMD_USER_DIR}/hyperled-bridge.service" <<EOF
[Unit]
Description=HyperLED Gamescope PipeWire Capture Bridge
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

echo "Reloading systemd user daemon and enabling/starting service(s)..."
systemctl --user daemon-reload
if [[ "${USE_REMOTE}" == false ]]; then
  systemctl --user enable --now hyperhdr.service
fi
systemctl --user enable --now hyperled-bridge.service

echo
echo "Done! Service(s) are installed, enabled for autostart, and started."
echo "Files location: ${INSTALL_DIR}"
if [[ "${USE_REMOTE}" == false ]]; then
  LAN_IP=""
  if command -v ip >/dev/null 2>&1; then
    LAN_IP="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1; i<=NF; i++) if ($i == "src") {print $(i+1); exit}}' || true)"
  fi
  if [[ -z "${LAN_IP}" ]] && command -v hostname >/dev/null 2>&1; then
    LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
  fi
  echo "HyperHDR Web UI: http://${LAN_IP:-<steamos-ip>}:8090 (or http://127.0.0.1:8090 locally)"
else
  echo "Streaming to remote HyperHDR at ${REMOTE_IP}:${REMOTE_PORT}"
fi
