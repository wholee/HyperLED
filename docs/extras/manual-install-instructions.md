# How to Operate HyperLED on SteamOS Without Decky Loader

This guide tells you how to operate **HyperHDR** and **`hyperled-bridge`** directly on SteamOS as standalone **systemd user services**. You do not need Decky Loader, GStreamer, `steamos-readonly disable`, or SteamOS system file changes.

Follow the [Manual Installation](#manual-installation-step-by-step) steps below, or use the [Automated Setup Script](#automated-setup-script) at the end of this guide.

> [!TIP]
> **On CachyOS, Bazzite, or standard desktop Linux?** Consider using the all-in-one `HyperLED-desktop.tar.gz` bundle (includes `main.py`, Local Web UI on `:8095`, system tray icon, and `install.sh`) documented in [Running HyperLED on CachyOS, Bazzite, and Standard Linux](../other-os-guide.md).

> [!IMPORTANT]
> - Do all commands as your regular SteamOS user (`deck`). Do **not** use `sudo`.
> - Do not move or delete the `~/hyperled/` folder after installation. The systemd services point directly to the binary files in that folder.
> - Report issues with the bundled `HyperHDR.AppImage` to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), **not** to upstream HyperHDR.

---

## Manual Installation (Step by Step)

### 1. Open a terminal
Open **Konsole** in **SteamOS Desktop Mode**, or connect through **SSH** as `deck`.

### 2. Create the required directories
Create the folder for the binary files and HyperHDR configuration (`~/hyperled`), and create the systemd user service directory:

```bash
mkdir -p ~/hyperled/userdata ~/.config/systemd/user
```

### 3. Download and unpack the binary files from the latest release
Download `HyperLED.zip` from the latest release. Unpack `hyperled-bridge` and the unpatched `HyperHDR.AppImage` directly into `~/hyperled/`:

```bash
curl -fL "https://github.com/wholee/HyperLED/releases/latest/download/HyperLED.zip" -o /tmp/HyperLED.zip
unzip -jo /tmp/HyperLED.zip "HyperLED/bin/hyperled-bridge" "HyperLED/bin/HyperHDR.AppImage" -d ~/hyperled
rm -f /tmp/HyperLED.zip
```

> [!NOTE]
> - `HyperLED/bin/HyperHDR.AppImage` inside `HyperLED.zip` does not include the Decky-specific patches of HyperLED. The full HyperHDR Web UI (Effects, Image Processing, LUT, and other pages) and capture backends remain available. (`HyperLED.zip` also contains `HyperLED/bin/HyperHDR-custom.AppImage` for the Decky plugin.)
> - If you send frames to a **remote HyperHDR server**, you need only `HyperLED/bin/hyperled-bridge`. You can remove `"HyperLED/bin/HyperHDR.AppImage"` from the `unzip` command.

### 4. Make the binary files executable
Set execute permissions on the downloaded binary files:

```bash
chmod +x ~/hyperled/hyperled-bridge ~/hyperled/HyperHDR.AppImage
```

### 5. Create the `hyperhdr.service` unit file
Create `~/.config/systemd/user/hyperhdr.service`. If your username or install path is different from `/home/deck/hyperled`, change the paths in the file:

```bash
cat > ~/.config/systemd/user/hyperhdr.service <<'EOF'
[Unit]
Description=HyperHDR Ambilight Daemon
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/home/deck/hyperled
ExecStartPre=-/usr/bin/rm -f /tmp/hyperhdr-domain
ExecStart=/home/deck/hyperled/HyperHDR.AppImage --userdata /home/deck/hyperled/userdata
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
```

### 6. Create the `hyperled-bridge.service` unit file
Create `~/.config/systemd/user/hyperled-bridge.service`:

```bash
cat > ~/.config/systemd/user/hyperled-bridge.service <<'EOF'
[Unit]
Description=HyperLED Gamescope PipeWire Capture Bridge
After=pipewire.service hyperhdr.service
Wants=hyperhdr.service

[Service]
Type=simple
WorkingDirectory=/home/deck/hyperled
ExecStart=/home/deck/hyperled/hyperled-bridge -u /tmp/hyperhdr-domain -w 128 -h 72 -f 30
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
EOF
```

> [!NOTE]
> You can change the capture flags in `ExecStart` for your setup:
> - **`-w 128` / `-h 72`** — Downscaled capture width and height in pixels. Lower values reduce CPU and bandwidth usage. Higher values add detail for high-density LED strips. Keep the aspect ratio of your display (for example, `128x72` for 16:9 or `128x80` for 16:10).
> - **`-f 30`** — Target capture framerate (FPS). Increase this value (for example, to `60`) for faster LED response, or decrease it to save resources.
> - To send frames to a **remote HyperHDR server** instead of a local one, see [Change FPS, Resolution, or the Target HyperHDR Server](#change-fps-resolution-or-the-target-hyperhdr-server).
> - For every available flag, environment variable, and runtime socket command, see [hyperled-bridge CLI Switches & Socket Usage](../hyperled-bridge-cli-and-sockets.md).

### 7. Reload systemd, enable autostart, and start both services
Do these commands to reload systemd, enable autostart, and start both services:

```bash
systemctl --user daemon-reload
systemctl --user enable --now hyperhdr.service
systemctl --user enable --now hyperled-bridge.service
```

### 8. Set HyperHDR LED Hardware and Switch to Gaming Mode
1. **Set your LED hardware in HyperHDR:**
   - Open the HyperHDR Web UI at `http://<steamos-ip>:8090` from another device, or open `http://127.0.0.1:8090` in Desktop Mode.
   - Go to **LED Hardware**. Set your controller (WLED, Adalight/USB serial, or another controller) and LED layout, then click **Save**.
2. **Switch to Gaming Mode:**
   - `hyperled-bridge` waits automatically for the Gamescope PipeWire stream. It sends downscaled frames to HyperHDR through `/tmp/hyperhdr-domain` when Gaming Mode is active.

### Update Manually
To update to a newer release and keep your `~/hyperled/userdata/` configuration intact, do these commands:

```bash
systemctl --user stop hyperled-bridge.service hyperhdr.service
curl -fL "https://github.com/wholee/HyperLED/releases/latest/download/HyperLED.zip" -o /tmp/HyperLED.zip
unzip -jo /tmp/HyperLED.zip "HyperLED/bin/hyperled-bridge" "HyperLED/bin/HyperHDR.AppImage" -d ~/hyperled
rm -f /tmp/HyperLED.zip
chmod +x ~/hyperled/hyperled-bridge ~/hyperled/HyperHDR.AppImage
systemctl --user start hyperhdr.service hyperled-bridge.service
```

---

## How to Manage and Customize the Services

### Check service status
```bash
systemctl --user status hyperhdr.service hyperled-bridge.service
```

### View live logs
```bash
journalctl --user -u hyperhdr.service -u hyperled-bridge.service -f
```

### Stop or restart services
```bash
systemctl --user stop hyperled-bridge.service hyperhdr.service
systemctl --user restart hyperhdr.service hyperled-bridge.service
```

### Change FPS, Resolution, or the Target HyperHDR Server
Edit `~/.config/systemd/user/hyperled-bridge.service` and change the `ExecStart` flags:

- **Local HyperHDR (default, UNIX socket):**
  ```ini
  ExecStart=/home/deck/hyperled/hyperled-bridge -u /tmp/hyperhdr-domain -w 128 -h 72 -f 30
  ```
- **Remote HyperHDR (TCP/IP):**
  ```ini
  ExecStart=/home/deck/hyperled/hyperled-bridge -i <REMOTE_IP> -p 19400 -w 128 -h 72 -f 30
  ```
  *(If you use a remote HyperHDR server, you can also disable the local daemon: `systemctl --user disable --now hyperhdr.service`.)*

After you edit the service file, reload systemd and restart the service:
```bash
systemctl --user daemon-reload
systemctl --user restart hyperled-bridge.service
```

### Enable Direct DRM/KMS Desktop Mode Capture (Optional)
By default, `hyperled-bridge` captures Gamescope in Gaming Mode and falls back to Desktop Mode capture when Gamescope exits. On Wayland Desktop Mode (such as KDE Plasma 6 Wayland), unprivileged capture falls back to `xdg-desktop-portal`, which shows a one-time screen-sharing prompt (and saves a restore token at `$XDG_STATE_HOME/hyperled/portal-restore-token`, or `~/.local/state/hyperled/portal-restore-token` by default).

To capture **Wayland and X11 Desktop Mode directly without prompts** (GPU zero-copy via DRM/KMS):

**Requirements:**
- `setcap` installed (`/usr/bin/setcap` or `/usr/sbin/setcap`, pre-installed on SteamOS, CachyOS, and Bazzite).
- `hyperled-bridge` stored on a filesystem that supports file capabilities and is **not** mounted `nosuid` (SteamOS `/home` is `ext4` without `nosuid`).
- A DRM/KMS GPU driver supporting `drmModeGetFB2` + `drmPrimeHandleToFD` DMA-BUF export with EGL (works out of the box on AMD/Intel Mesa and headless NVIDIA proprietary drivers via `EGL_PLATFORM_DEVICE_EXT`).

**Setup:**
1. Grant `CAP_SYS_ADMIN` to the bridge binary:
   ```bash
   sudo setcap cap_sys_admin+ep ~/hyperled/hyperled-bridge
   ```
   *(If you later replace or update `~/hyperled/hyperled-bridge`, re-run this command.)*
2. Restart the bridge service:
   ```bash
   systemctl --user restart hyperled-bridge.service
   ```
3. *(Optional)* Add `-N` to `ExecStart` in `~/.config/systemd/user/hyperled-bridge.service` if you want to strictly block Wayland screen-sharing prompts (direct `kms`/`x11` only), or add `-D` to disable Desktop Mode capture completely so the LEDs turn off outside Gaming Mode.

> [!TIP]
> For a full reference of all `hyperled-bridge` switches, environment variables, and UNIX socket control commands, see [hyperled-bridge CLI Switches & Socket Usage](../hyperled-bridge-cli-and-sockets.md).

---

## Uninstall

To remove the services and files, do these commands:

```bash
systemctl --user disable --now hyperled-bridge.service hyperhdr.service
rm -f ~/.config/systemd/user/hyperled-bridge.service ~/.config/systemd/user/hyperhdr.service
systemctl --user daemon-reload
rm -rf ~/hyperled
```
*(Change `~/hyperled` if you installed the files in a different directory.)*

---

## Automated Setup Script

If you want to automate the manual steps above, you can use `install-hyperled-standalone.sh`.

> [!CAUTION]
> **Scripts from the internet can harm your system.** Do not start a downloaded shell script before you read it. Check its contents first to verify what it does on your system, or follow the [Manual Installation](#manual-installation-step-by-step) steps above instead.

### What the script does
1. Asks you for configuration choices (press **Enter** to accept the default values):
   - **Local or remote HyperHDR** (`local` by default. If you select `remote`, the script also asks for the server IP or hostname and the FlatBuffers port, default `19400`).
   - **Capture width (`-w`)** — default `128`.
   - **Capture height (`-h`)** — default `72`.
   - **Capture FPS (`-f`)** — default `30`.
2. Creates a **`hyperled/`** subfolder inside your **current working directory** (for example, `~/hyperled` if you start the script from `~`).
3. Downloads the latest `HyperLED.zip` from GitHub Releases. It unpacks **`hyperled-bridge`** into `hyperled/`. For local setups, it also unpacks the unpatched **`HyperHDR.AppImage`** and creates `hyperled/userdata/`.
4. Installs the systemd **user** service files in `~/.config/systemd/user/` (`hyperhdr.service` for local setups, and `hyperled-bridge.service` with your selected settings).
5. Enables the services for **autostart** and **starts them immediately**.

### How to download and start the script
1. Open a terminal in **SteamOS Desktop Mode** (Konsole), or connect through **SSH** as `deck`. Do **not** use `sudo`.
2. Go to the directory where you want the `hyperled/` subfolder (for example, your home directory):
   ```bash
   cd ~
   ```
3. Download the script with `wget`:
   ```bash
   wget https://raw.githubusercontent.com/wholee/HyperLED/main/docs/extras/install-hyperled-standalone.sh
   ```
4. Read the script before you start it:
   ```bash
   less install-hyperled-standalone.sh
   ```
5. Set execute permissions on the script and start it:
   ```bash
   chmod +x install-hyperled-standalone.sh
   ./install-hyperled-standalone.sh
   ```
   When the script asks, enter your choices (local or remote HyperHDR, capture width `-w`, height `-h`, and FPS `-f`). Or press **Enter** to keep the default values (`local`, `128x72`, `30` FPS).
6. Open the HyperHDR Web UI at `http://<steamos-ip>:8090` (or `http://127.0.0.1:8090` locally) to set your **LED Hardware**. Then switch to **Gaming Mode**.

> [!TIP]
> To update later with the script, start `./install-hyperled-standalone.sh` again from the same parent directory. It stops the services, updates the binary files, restarts the services, and keeps `hyperled/userdata/`.
