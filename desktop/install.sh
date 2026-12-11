#!/usr/bin/env bash
# User-space installer for HyperLED Desktop (CachyOS, Bazzite, standard Linux).
# Survives Bazzite rpm-ostree upgrades cleanly by installing into ~/.local and ~/.config.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${HOME}/.local/share/hyperled"
BIN_DIR="${HOME}/.local/bin"
SYSTEMD_DIR="${HOME}/.config/systemd/user"
APPS_DIR="${HOME}/.local/share/applications"

ENABLE_KMS_CAP=0
START_SERVICES=1
for arg in "$@"; do
  case "$arg" in
    --enable-kms-cap) ENABLE_KMS_CAP=1 ;;
    --no-start)       START_SERVICES=0 ;;
    -h|--help)
      echo "Usage: $0 [--enable-kms-cap] [--no-start]"
      echo "  --enable-kms-cap  Run sudo setcap cap_sys_admin+ep on hyperled-bridge for silent KMS capture"
      echo "  --no-start        Install files without starting systemd user services"
      exit 0
      ;;
  esac
done

echo "[HyperLED] Installing into ${INSTALL_DIR}..."
mkdir -p "${INSTALL_DIR}/bin" "${BIN_DIR}" "${SYSTEMD_DIR}" "${APPS_DIR}"

cp -a "${SCRIPT_DIR}/main.py" "${INSTALL_DIR}/"
rm -rf "${INSTALL_DIR}/py_modules" "${INSTALL_DIR}/web"
cp -a "${SCRIPT_DIR}/py_modules" "${INSTALL_DIR}/"
cp -a "${SCRIPT_DIR}/web" "${INSTALL_DIR}/"
cp -a "${SCRIPT_DIR}/hyperled-tray.py" "${INSTALL_DIR}/"
chmod +x "${INSTALL_DIR}/hyperled-tray.py"

if [[ -f "${SCRIPT_DIR}/bin/hyperled-bridge" ]]; then
  cp -a "${SCRIPT_DIR}/bin/hyperled-bridge" "${INSTALL_DIR}/bin/"
  chmod +x "${INSTALL_DIR}/bin/hyperled-bridge"
  ln -sf "${INSTALL_DIR}/bin/hyperled-bridge" "${BIN_DIR}/hyperled-bridge"
fi

if [[ -f "${SCRIPT_DIR}/bin/HyperHDR-custom.AppImage" ]]; then
  cp -a "${SCRIPT_DIR}/bin/HyperHDR-custom.AppImage" "${INSTALL_DIR}/bin/"
  chmod +x "${INSTALL_DIR}/bin/HyperHDR-custom.AppImage"
fi

cat > "${BIN_DIR}/hyperled" <<EOF
#!/usr/bin/env bash
exec /usr/bin/python3 "${INSTALL_DIR}/main.py" --plugin-dir "${INSTALL_DIR}" "\$@"
EOF
chmod +x "${BIN_DIR}/hyperled"

ln -sf "${INSTALL_DIR}/hyperled-tray.py" "${BIN_DIR}/hyperled-tray"

cp -a "${SCRIPT_DIR}/systemd/hyperled.service" "${SYSTEMD_DIR}/hyperled.service"
cp -a "${SCRIPT_DIR}/systemd/hyperled-tray.service" "${SYSTEMD_DIR}/hyperled-tray.service"
cp -a "${SCRIPT_DIR}/hyperled.desktop" "${APPS_DIR}/hyperled.desktop"

if [[ "${ENABLE_KMS_CAP}" == "1" && -x "${INSTALL_DIR}/bin/hyperled-bridge" ]]; then
  SETCAP_BIN="$(command -v setcap || true)"
  if [[ -z "${SETCAP_BIN}" && -x /usr/sbin/setcap ]]; then
    SETCAP_BIN="/usr/sbin/setcap"
  fi
  if [[ -n "${SETCAP_BIN}" ]]; then
    echo "[HyperLED] Granting cap_sys_admin+ep to hyperled-bridge for silent KMS capture..."
    sudo "${SETCAP_BIN}" cap_sys_admin+ep "${INSTALL_DIR}/bin/hyperled-bridge"
  else
    echo "[HyperLED] Warning: setcap not found; skipping KMS capability."
  fi
fi

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload || true
  if [[ "${START_SERVICES}" == "1" ]]; then
    systemctl --user enable --now hyperled.service || true
    systemctl --user enable --now hyperled-tray.service || true
  fi
fi

echo ""
echo "[HyperLED] Installation complete!"
echo "  Web UI:  http://127.0.0.1:8095"
echo "  Config:  ${HOME}/.config/hyperled/settings.json"
echo "  Service: systemctl --user status hyperled.service"
if [[ "${ENABLE_KMS_CAP}" != "1" ]]; then
  echo ""
  echo "  Tip: On Wayland without root, HyperLED uses xdg-desktop-portal ScreenCast."
  echo "       For silent zero-copy KMS capture (no portal prompt), run:"
  echo "       sudo setcap cap_sys_admin+ep ${INSTALL_DIR}/bin/hyperled-bridge"
fi
