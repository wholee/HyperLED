#!/usr/bin/env bash
# User-space uninstaller for HyperLED Desktop.
set -euo pipefail

PURGE=0
for arg in "$@"; do
  case "$arg" in
    --purge) PURGE=1 ;;
    -h|--help)
      echo "Usage: $0 [--purge]"
      echo "  --purge  Also remove ~/.config/hyperled settings and profiles"
      exit 0
      ;;
  esac
done

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user disable --now hyperled-tray.service 2>/dev/null || true
  systemctl --user disable --now hyperled.service 2>/dev/null || true
fi

rm -f "${HOME}/.config/systemd/user/hyperled.service" \
      "${HOME}/.config/systemd/user/hyperled-tray.service" \
      "${HOME}/.config/systemd/user/hyperled-bridge.service" \
      "${HOME}/.local/bin/hyperled" \
      "${HOME}/.local/bin/hyperled-bridge" \
      "${HOME}/.local/bin/hyperled-tray" \
      "${HOME}/.local/share/applications/hyperled.desktop"

rm -rf "${HOME}/.local/share/hyperled"

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload || true
fi

if [[ "${PURGE}" == "1" ]]; then
  rm -rf "${HOME}/.config/hyperled"
  echo "[HyperLED] Uninstalled and purged ~/.config/hyperled."
else
  echo "[HyperLED] Uninstalled. User config preserved at ~/.config/hyperled (pass --purge to remove)."
fi
