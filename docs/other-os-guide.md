# Running HyperLED on CachyOS, Bazzite, and Standard Linux

HyperLED works on SteamOS as well as **CachyOS** (Arch-based, Handheld & Desktop), **Bazzite** (Fedora Atomic / `rpm-ostree`, Deck/HTPC & Desktop), and standard desktop Linux distributions.

---

## 1. Handheld / HTPC with Decky Loader (CachyOS Handheld & Bazzite Deck)

Both CachyOS Handheld and Bazzite (`ujust setup-decky`) use the standard Decky `plugin_loader` service.

- **Wayland Desktop Mode:** Both CachyOS and Bazzite default to Wayland in Desktop Mode. Because the Decky plugin suppresses interactive Wayland portal prompts (`-N`), use **`HyperLED-root.zip`** if you want silent Desktop Mode capture via DRM/KMS.
- **USB Serial LED Controllers (`/dev/ttyUSB*`, `/dev/ttyACM*`):**
  - HyperLED preserves your user's supplementary groups when dropping privileges from root.
  - Ensure your user is in the serial group:
    - **CachyOS / Arch:** `sudo usermod -aG uucp "$USER"` (re-login required)
    - **Bazzite / Fedora:** `sudo usermod -aG dialout "$USER"` (re-login required)
- **Local Web UI in Desktop Mode:** Even when Decky's QAM UI is unavailable in Desktop Mode, HyperLED's Local Web UI is reachable at **`http://127.0.0.1:8095`** (including an embedded **LED Hardware** tab proxied to HyperHDR).

### Bazzite SELinux Verification Checklist

Bazzite ships with SELinux enforcing. When testing `HyperLED-root.zip` on Bazzite hardware, verify:

1. `setcap cap_sys_admin+ep` applied cleanly (`getcap ~/homebrew/plugins/HyperLED/bin/hyperled-bridge`).
2. DRM/KMS capture starts without permission denials in Desktop Mode (`journalctl -u plugin_loader -n 100`).
3. AppImage FUSE mounting succeeds (if SELinux blocks FUSE, HyperLED automatically retries with `APPIMAGE_EXTRACT_AND_RUN=1`).
4. Check for any SELinux AVC denials:
   ```bash
   sudo ausearch -m avc -ts recent
   ```

---

## 2. Standalone Desktop Installs (No Decky Loader)

### Option A: Universal User-Space Tarball (Recommended for Bazzite & General Linux)

Installs entirely into `~/.local/` and `~/.config/` so it survives Bazzite `rpm-ostree` upgrades without OS layering:

```bash
tar -xzf HyperLED-desktop.tar.gz
cd HyperLED-desktop
./install.sh
```

- Works out of the box without root on Wayland via `xdg-desktop-portal` ScreenCast (remembered via restore token).
- For silent zero-copy DRM/KMS capture (no portal prompt), re-run with `--enable-kms-cap` or run:
  ```bash
  sudo setcap cap_sys_admin+ep ~/.local/share/hyperled/bin/hyperled-bridge
  ```
- Uninstall at any time with `./uninstall.sh` (add `--purge` to also delete `~/.config/hyperled`).

### Option B: AUR Packages (CachyOS / Arch Linux)

PKGBUILDs are provided under `desktop/aur/`:

- **`hyperled-desktop-bin`**: Prebuilt standalone daemon, bundled `HyperHDR-custom.AppImage`, `hyperled-bridge`, Local Web UI, and `hyperled-tray`.
- **`hyperled-bridge`**: Compiles only `hyperled-bridge` from source against host `libpipewire`/`libdrm`/`mesa` for streaming to an existing local or remote HyperHDR server.

---

## 3. Local Web UI, Phone/LAN Calibration & System Tray

- **Local Web UI:** Open `http://127.0.0.1:8095` for Dashboard controls (HyperHDR, Capture Bridge, Monitor selector, Profiles), Capture Settings, and the embedded **LED Hardware** tab (reverse-proxied to HyperHDR `:8090` over HTTP & WebSocket).
- **Phone / Couch Calibration (LAN):** Set `web_ui_host` to `"0.0.0.0"` in Capture Settings (or pass `--web-host 0.0.0.0` in standalone mode) and open `http://<machine-ip>:8095` from your phone.
- **System Tray Icon:** `hyperled-tray` exports a lightweight D-Bus `StatusNotifierItem` icon (`python-gobject` only; no GTK/Qt windowing dependencies) with quick Pause/Resume, Switch Monitor, and Web UI shortcuts.

---

## 4. NVIDIA & Multi-GPU / Multi-Monitor KMS Capture

- **NVIDIA Proprietary Drivers:** `hyperled-bridge` automatically falls back from `EGL_PLATFORM_SURFACELESS_MESA` to `EGL_PLATFORM_DEVICE_EXT` (`eglQueryDevicesEXT`) for headless GPU downscaling.
- **Multi-GPU Recovery:** If a KMS scanout CRTC lives on a secondary GPU, `hyperled-bridge` automatically re-initializes EGL against that card's DRM device node.
- **Monitor Selection:** Configure `kms_monitor` (`auto`, `external`, `internal`, or a DRM connector like `DP-1` / `HDMI-A-1`), pass `-m <policy>` to `hyperled-bridge`, or switch live via the Local Web UI, tray icon, or `MONITOR <name|next>` / `MONITORS` on `hyperled-bridge.sock`.
