# How to Operate HyperLED on SteamOS & Linux Without Decky Loader

This guide explains how to run **HyperLED** directly on SteamOS and other systemd Linux distributions (such as Bazzite, CachyOS, Arch, or Fedora) as standalone **systemd user services**—with no Decky Loader, GStreamer, `steamos-readonly disable`, or OS system file changes required.

Starting in HyperLED `v2.0.0`, the bundled `HyperHDR-custom.AppImage` is a **100% headless** build (zero LAN ports—`:8090`/`:8092`, `:1900`, and TCP `:19400` are disabled). Standalone local installs run HyperLED's pure-stdlib Python controller (`main.py --standalone`), which manages both the headless HyperHDR daemon and `hyperled-bridge` (including automatic 10-bit HDR 3D LUT switching) and provides the **Desktop Mode system tray menu** plus the **authenticated Local Web UI (`http://127.0.0.1:8095`)** for LED hardware, 2D perimeter layout, and profile setup.

Follow the [Manual Installation](#manual-installation-step-by-step) steps below, or use the [Automated Setup Script](#automated-setup-script) at the end of this guide.

> [!IMPORTANT]
> - Run all installation commands as your regular desktop user (e.g., `deck` on SteamOS). Do **not** use `sudo` (except for `sudo setcap` if enabling [Direct DRM/KMS Desktop Mode Capture](#enable-direct-drmkms-desktop-mode-capture-optional)).
> - **Desktop-only Linux users (Option A):** `hyperled.service` disables Desktop Mode capture (`-D`) until `cap_sys_admin+ep` is granted to `~/hyperled/bin/hyperled-bridge`—see [Enable Direct DRM/KMS Desktop Mode Capture](#enable-direct-drmkms-desktop-mode-capture-optional) after installing.
> - **USB serial LED controllers** (Adalight, Skydimo, TPM2, etc.) require your user to belong to the serial device group (`uucp` on SteamOS/Arch, `dialout` on Fedora/Bazzite/Debian/Ubuntu).
> - Do not move or delete `~/hyperled/` after installation; the systemd user service points directly to files in that directory.
> - Report issues with `HyperLED` or its bundled `HyperHDR-custom.AppImage` to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), **not** to upstream HyperHDR.

---

## Choose Your Standalone Mode

- **Option A — Local Headless HyperHDR + HyperLED Controller (`hyperled.service`, recommended):** Runs `HyperHDR-custom.AppImage`, `hyperled-bridge`, the Desktop Mode system tray icon (`hyperled-tray`), and the Local Web UI (`127.0.0.1:8095`) locally.
- **Option B — Remote HyperHDR Server (`hyperled-bridge.service` only):** Unpacks only `bin/hyperled-bridge` and streams downscaled GPU frames (with automatic GLES2 HDR-to-SDR tone-mapping) over TCP (`:19400`) to a HyperHDR server on another machine.

> [!NOTE]
> Prefer upstream HyperHDR's `:8090` LAN Web UI instead of HyperLED's `127.0.0.1:8095` Web UI and controller? Substitute an upstream [HyperHDR AppImage](https://github.com/awawa-dev/HyperHDR/releases) and point `hyperled-bridge` at `-u /tmp/hyperhdr-domain` (note that upstream builds do not include HyperLED's live FlatBuffers HDR LUT toggle patch; `hyperled-bridge -H auto` handles HDR tone-mapping on the GPU automatically).

---

## Manual Installation (Step by Step)

### 1. Open a terminal
Open a terminal (e.g., **Konsole** in Desktop Mode), or connect through **SSH** as your regular user (e.g., `deck` on SteamOS).

### 2. Create the required directories

```bash
mkdir -p ~/hyperled/settings ~/hyperled/data ~/.config/systemd/user
```

### 3. Download and unpack the latest release

- **For Option A (Local HyperHDR + HyperLED Controller & Local Web UI):**
  ```bash
  curl -fL "https://github.com/wholee/HyperLED/releases/latest/download/HyperLED.zip" -o /tmp/HyperLED.zip
  rm -rf /tmp/hyperled-unpack && unzip -qo /tmp/HyperLED.zip -d /tmp/hyperled-unpack
  cp -a /tmp/hyperled-unpack/HyperLED/. ~/hyperled/
  rm -rf /tmp/HyperLED.zip /tmp/hyperled-unpack
  chmod +x ~/hyperled/bin/hyperled-bridge ~/hyperled/bin/hyperled-tray ~/hyperled/bin/HyperHDR-custom.AppImage
  ```

- **For Option B (Remote HyperHDR Server — `hyperled-bridge` only):**
  ```bash
  mkdir -p ~/hyperled/bin
  curl -fL "https://github.com/wholee/HyperLED/releases/latest/download/HyperLED.zip" -o /tmp/HyperLED.zip
  unzip -jo /tmp/HyperLED.zip "HyperLED/bin/hyperled-bridge" -d ~/hyperled/bin
  rm -f /tmp/HyperLED.zip
  chmod +x ~/hyperled/bin/hyperled-bridge
  ```

### 4. Configure and create the systemd user service

#### Option A: Local Headless HyperHDR (`hyperled.service`)

1. Seed `~/hyperled/settings/settings.json` so HyperHDR and `hyperled-bridge` autostart with the service (skip if `settings.json` already exists):
   ```bash
   test -f ~/hyperled/settings/settings.json || cat > ~/hyperled/settings/settings.json <<'EOF'
   {
     "autostart_hyperhdr": true,
     "autostart_bridge": true,
     "width": 128,
     "height": 72,
     "fps": 30,
     "auto_hdr": true,
     "exclude_steam_overlay": true,
     "desktop_mode_capture": true,
     "desktop_tray_icon": true,
     "web_ui_port": 8095
   }
   EOF
   ```

   > [!NOTE]
   > Keep `"desktop_tray_icon": true` in **Option A**—turning off **Desktop Mode Tray Icon** in the Local Web UI causes `main.py --standalone` to exit cleanly on the next service restart.

2. Create `~/.config/systemd/user/hyperled.service` (`%h` automatically expands to your home directory):
   ```bash
   cat > ~/.config/systemd/user/hyperled.service <<'EOF'
   [Unit]
   Description=HyperLED Standalone Controller (Headless HyperHDR, Bridge, Web UI & Tray)
   After=pipewire.service network-online.target
   Wants=pipewire.service

   [Service]
   Type=simple
   WorkingDirectory=%h/hyperled
   Environment=DECKY_PLUGIN_DIR=%h/hyperled
   Environment=DECKY_PLUGIN_SETTINGS_DIR=%h/hyperled/settings
   Environment=DECKY_PLUGIN_RUNTIME_DIR=%h/hyperled/data
   ExecStart=/usr/bin/python3 %h/hyperled/main.py --standalone
   Restart=on-failure
   RestartSec=3

   [Install]
   WantedBy=default.target
   EOF
   ```

3. Reload systemd, enable autostart, and start the service:
   ```bash
   systemctl --user disable --now hyperled-bridge.service hyperhdr.service 2>/dev/null || true
   systemctl --user daemon-reload
   systemctl --user enable --now hyperled.service
   ```

#### Option B: Remote HyperHDR Server (`hyperled-bridge.service`)

1. Create `~/.config/systemd/user/hyperled-bridge.service` (replace `<REMOTE_IP>` with your remote HyperHDR server IP or hostname):
   ```bash
   cat > ~/.config/systemd/user/hyperled-bridge.service <<'EOF'
   [Unit]
   Description=HyperLED Capture Bridge (Remote HyperHDR)
   After=pipewire.service network-online.target

   [Service]
   Type=simple
   WorkingDirectory=%h/hyperled
   ExecStart=%h/hyperled/bin/hyperled-bridge -i <REMOTE_IP> -p 19400 -w 128 -h 72 -f 30
   Restart=always
   RestartSec=3

   [Install]
   WantedBy=default.target
   EOF
   ```

   > [!NOTE]
   > - **`-w 128` / `-h 72`** — Downscaled capture width and height in pixels (match your display aspect ratio, e.g. `128x72` for 16:9 or `128x80` for 16:10).
   > - **`-f 30`** — Target capture framerate (FPS).
   > - For every flag, environment variable, and runtime control socket command, see [`hyperled-bridge` CLI Switches & Socket Usage](../hyperled-bridge-cli-and-sockets.md).

2. Reload systemd, enable autostart, and start the bridge:
   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now hyperled-bridge.service
   ```

### 5. Configure Your LED Hardware & 2D Perimeter Layout (Option A)

With `hyperled.service` running:

- **From Desktop Mode (1-click via System Tray):**
  1. Click the **HyperLED** icon in the system tray and select **LED Hardware & Layout Setup...** (launches your browser automatically signed in).
  2. Pick your **Controller Type** (WLED, Adalight/USB Serial, DDP, Hyperk, Skydimo, Nanoleaf, etc.), scan or enter your device address, optionally run the **2-Click RGB Byte-Order Wizard**, set your 2D perimeter LED counts, and click **Save LED Hardware & `<N>`-LED Layout**.
  3. You can also tune color calibration, smoothing, blackbar detection, effects, profiles, FPS, and capture resolution under the **Profiles & Calibration** and **Plugin Settings** tabs.

- **From a Local Browser or Over SSH (6-digit PIN):**
  1. Read your local 6-digit setup PIN:
     ```bash
     cat "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/hyperled/webui-pin.txt"
     ```
  2. Open `http://127.0.0.1:8095` in a local browser—or forward the loopback port over SSH from another computer:
     ```bash
     ssh -L 8095:127.0.0.1:8095 <user>@<host-ip>
     ```
     and open `http://127.0.0.1:8095` on that computer, then enter the 6-digit PIN to unlock setup.

Switch to **Gaming Mode** anytime (on SteamOS / Gamescope setups)—`hyperled-bridge` automatically attaches to the Gamescope PipeWire stream.

---

## Update Manually

- **Option A (`hyperled.service`):** Keeps `~/hyperled/settings/` and `~/hyperled/data/` intact:
  ```bash
  systemctl --user stop hyperled.service
  curl -fL "https://github.com/wholee/HyperLED/releases/latest/download/HyperLED.zip" -o /tmp/HyperLED.zip
  rm -rf /tmp/hyperled-unpack && unzip -qo /tmp/HyperLED.zip -d /tmp/hyperled-unpack
  cp -a /tmp/hyperled-unpack/HyperLED/. ~/hyperled/
  rm -rf /tmp/HyperLED.zip /tmp/hyperled-unpack
  chmod +x ~/hyperled/bin/hyperled-bridge ~/hyperled/bin/hyperled-tray ~/hyperled/bin/HyperHDR-custom.AppImage
  systemctl --user start hyperled.service
  ```

- **Option B (`hyperled-bridge.service`):**
  ```bash
  systemctl --user stop hyperled-bridge.service
  curl -fL "https://github.com/wholee/HyperLED/releases/latest/download/HyperLED.zip" -o /tmp/HyperLED.zip
  unzip -jo /tmp/HyperLED.zip "HyperLED/bin/hyperled-bridge" -d ~/hyperled/bin
  rm -f /tmp/HyperLED.zip
  chmod +x ~/hyperled/bin/hyperled-bridge
  systemctl --user start hyperled-bridge.service
  ```

*(If you enabled [Direct DRM/KMS Desktop Mode Capture](#enable-direct-drmkms-desktop-mode-capture-optional), re-run `sudo setcap cap_sys_admin+ep ~/hyperled/bin/hyperled-bridge` before starting the service.)*

---

## How to Manage and Customize the Service

### Check service status
```bash
# Option A (local standalone controller):
systemctl --user status hyperled.service

# Option B (remote HyperHDR bridge only):
systemctl --user status hyperled-bridge.service
```

### View live logs
```bash
# Option A:
journalctl --user -u hyperled.service -f

# Option B:
journalctl --user -u hyperled-bridge.service -f
```

### Stop or restart services
```bash
# Option A:
systemctl --user stop hyperled.service
systemctl --user restart hyperled.service

# Option B:
systemctl --user stop hyperled-bridge.service
systemctl --user restart hyperled-bridge.service
```

### Change FPS, Resolution, Profiles, or Monitor Selection
- **Option A (`hyperled.service`):** Open `http://127.0.0.1:8095` (or click the **HyperLED** tray icon in Desktop Mode) and adjust settings live under **Profiles & Calibration** and **Plugin Settings**—no service restart needed.
- **Option B (`hyperled-bridge.service`):** Edit `ExecStart` in `~/.config/systemd/user/hyperled-bridge.service`, then run `systemctl --user daemon-reload && systemctl --user restart hyperled-bridge.service` (or hot-update at runtime with `~/hyperled/bin/hyperled-bridge -R -f 60`).

### Enable Direct DRM/KMS Desktop Mode Capture (Optional)

To capture **Wayland and X11 Desktop Mode directly without screen-sharing prompts** (GPU zero-copy via DRM/KMS):

> [!NOTE]
> - **Option A (`hyperled.service`):** Required for **all** Desktop Mode capture (both Wayland and X11), because `main.py` disables Desktop Mode capture (`-D`) when `cap_sys_admin+ep` is absent. Gaming Mode (Gamescope) capture works without `setcap`.
> - **Option B (`hyperled-bridge.service`):** Runs `hyperled-bridge` directly without `-D` or `-N`, so X11 and Wayland `xdg-desktop-portal` ScreenCast work without `setcap`; adding `setcap` upgrades Desktop Mode capture to silent zero-copy DRM/KMS.

**Requirements:**
- `setcap` installed (`/usr/bin/setcap`, pre-installed on SteamOS and most Linux distros).
- `hyperled-bridge` stored on a filesystem that supports file capabilities and is **not** mounted `nosuid` (SteamOS `/home` is `ext4` without `nosuid`).
- A DRM/KMS GPU driver supporting `drmModeGetFB2` + `drmPrimeHandleToFD` DMA-BUF export with EGL (works out of the box on AMD and Intel Mesa, including Steam Deck / SteamOS).

**Setup:**
1. Grant `CAP_SYS_ADMIN` to the bridge binary:
   ```bash
   sudo setcap cap_sys_admin+ep ~/hyperled/bin/hyperled-bridge
   ```
   *(Re-run this command after updating `~/hyperled/bin/hyperled-bridge`.)*
2. Restart your active service:
   ```bash
   systemctl --user restart hyperled.service          # Option A
   # or:
   systemctl --user restart hyperled-bridge.service   # Option B
   ```
3. In **Option A**, you can toggle **Desktop Mode Capture** and pick your **Desktop Mode Monitor** (labeled with EDID display names) directly from the system tray **Monitor** submenu or in the Local Web UI under **Plugin Settings**. In **Option B**, add `-N` (block Wayland portal prompts), `-m <connector>` (select monitor), or `-D` (disable Desktop Mode capture) to `ExecStart` as needed.

---

## Uninstall

```bash
systemctl --user disable --now hyperled.service hyperled-bridge.service hyperhdr.service 2>/dev/null || true
rm -f ~/.config/systemd/user/hyperled.service \
      ~/.config/systemd/user/hyperled-bridge.service \
      ~/.config/systemd/user/hyperhdr.service \
      ~/.config/autostart/hyperled-tray.desktop
systemctl --user daemon-reload
rm -rf ~/hyperled
```
*(Adjust `~/hyperled` if you installed the files in a different directory.)*

---

## Automated Setup Script

If you prefer automating the steps above, you can use [`install-hyperled-standalone.sh`](install-hyperled-standalone.sh).

> [!CAUTION]
> **Scripts from the internet can harm your system.** Always inspect a downloaded shell script before running it, or follow the [Manual Installation](#manual-installation-step-by-step) steps above instead.

### What the script does
1. Prompts for configuration choices (press **Enter** to accept defaults):
   - **Local or remote HyperHDR** (`local` by default; if `remote`, prompts for the server IP/hostname and FlatBuffers port, default `19400`).
   - **Capture width (`-w`)** — default `128`.
   - **Capture height (`-h`)** — default `72`.
   - **Capture FPS (`-f`)** — default `30`.
2. Creates a **`hyperled/`** folder inside your **current working directory** (e.g., `~/hyperled` when run from `~`).
3. Downloads the latest `HyperLED.zip` from GitHub Releases:
   - **Local mode:** Extracts the full standalone HyperLED bundle (`main.py`, `py_modules/`, `bin/HyperHDR-custom.AppImage`, `bin/hyperled-bridge`, `bin/hyperled-tray`), preserves or updates `settings/settings.json` (and migrates any legacy `userdata/db/hyperhdr.db` into `data/hyperhdr/db/`), and installs `hyperled.service`.
   - **Remote mode:** Extracts `bin/hyperled-bridge` into `hyperled/bin/` and installs `hyperled-bridge.service`.
4. Enables the service for **autostart**, starts it immediately, and prints the **Local Web UI (`http://127.0.0.1:8095`)** + 6-digit PIN location for LED hardware setup.

### How to download and run the script
1. Open a terminal in Desktop Mode or connect over **SSH** as your regular user (do **not** use `sudo`):
   ```bash
   cd ~
   curl -fsSL -o install-hyperled-standalone.sh https://raw.githubusercontent.com/wholee/HyperLED/main/docs/extras/install-hyperled-standalone.sh
   ```
2. Review the script before executing it:
   ```bash
   less install-hyperled-standalone.sh
   ```
3. Make it executable and run it:
   ```bash
   chmod +x install-hyperled-standalone.sh
   ./install-hyperled-standalone.sh
   ```
4. For **local** installs, click the **HyperLED** icon in the Desktop Mode system tray (or open `http://127.0.0.1:8095` using the 6-digit PIN printed by the script) to configure your **LED Hardware & 2D Perimeter Layout**.

> [!TIP]
> Re-run `./install-hyperled-standalone.sh` from the same parent directory anytime to update binaries in place while keeping your saved `hyperled/settings/` profiles and `hyperled/data/` HyperHDR database intact.
