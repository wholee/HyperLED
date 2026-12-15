# Standalone Linux Installation Guide (Without Decky Loader)

This guide explains how to install and run **HyperLED** on any modern Linux desktop (**Ubuntu, Debian, Fedora, Arch, CachyOS, Bazzite, or SteamOS Desktop Mode**) without Decky Loader, GStreamer, or read-only OS modifications.

> [!TIP]
> **Looking for SteamOS Gaming Mode (Decky Loader)?** Use [`wholee/HyperLED-decky`](https://github.com/wholee/HyperLED-decky).
> **Looking for Batocera, Recalbox, or LibreELEC?** Use [`wholee/HyperLED-batocera`](https://github.com/wholee/HyperLED-batocera).

---

## Which Option Do I Need?

| Option | What It Installs | Best For |
| :--- | :--- | :--- |
| **Option A - Full Local HyperLED (Recommended)** | Stripped-down headless HyperHDR engine (`HyperLED-hyperhdr`) + `hyperled-bridge` + System Tray + HyperLED Local Web UI (`:8095`) + Phone QR Pairing | Driving LEDs directly from this PC (WLED, USB/Adalight, DDP, DMX, Nanoleaf, etc.) |
| **Option B - Capture Bridge Only** | Only `hyperled-bridge` streaming to a remote HyperHDR server over TCP (`:19400`) | Streaming this PC's screen to a HyperHDR server already running on another device |

---

## Option A: Full Local HyperLED (`HyperLED-desktop`)

All packages below bundle a **pre-extracted, stripped-down headless HyperHDR engine** (`HyperLED-hyperhdr`, no FUSE or upstream HyperHDR WebUI), `hyperled-bridge`, the zero-dependency Python system tray icon, and HyperLED's Local Web UI.

### 1. Pick Your Distro & Install

#### Ubuntu, Debian, Linux Mint, Pop!_OS (`.deb`)
```bash
curl -fL "https://github.com/wholee/HyperLED/releases/latest/download/hyperled-desktop_2.10.1_amd64.deb" -o /tmp/hyperled-desktop.deb
sudo apt install -y /tmp/hyperled-desktop.deb
systemctl --user enable --now hyperled.service
```
*(For ARM64 / Raspberry Pi desktop, use `arm64.deb` from the [Releases page](https://github.com/wholee/HyperLED/releases/latest).)*

#### Fedora (`.rpm`)
```bash
curl -fL "https://github.com/wholee/HyperLED/releases/latest/download/hyperled-desktop-2.10.1-1.x86_64.rpm" -o /tmp/hyperled-desktop.rpm
sudo dnf install -y /tmp/hyperled-desktop.rpm
systemctl --user enable --now hyperled.service
```

#### Bazzite, SteamOS Desktop, Arch, CachyOS, or Any Distro (Portable `.tar.gz`)
Installs entirely into `~/.local/` (no `sudo` required, survives immutable OS updates like Bazzite `rpm-ostree` and SteamOS):
```bash
curl -fL "https://github.com/wholee/HyperLED/releases/latest/download/HyperLED-desktop-2.10.1-linux-x86_64.tar.gz" -o /tmp/hyperled-desktop.tar.gz
mkdir -p /tmp/hyperled-install && tar -xzf /tmp/hyperled-desktop.tar.gz -C /tmp/hyperled-install --strip-components=1
/tmp/hyperled-install/install.sh
rm -rf /tmp/hyperled-desktop.tar.gz /tmp/hyperled-install
```

*(Arch & CachyOS users can also download the verified `PKGBUILD` and `.SRCINFO` directly from [`wholee/HyperLED-desktop` Releases](https://github.com/wholee/HyperLED-desktop/releases/latest) and run `makepkg -si`.)*

> [!NOTE]
> **USB Serial LED Controllers (Adalight, Skydimo, TPM2, etc.):** Make sure your user belongs to the serial port group and log out/in once:
> - Arch / CachyOS / SteamOS: `sudo usermod -aG uucp "$USER"`
> - Ubuntu / Debian / Fedora / Bazzite: `sudo usermod -aG dialout "$USER"`

---

### 2. Choose How Screen Capture Works on Wayland (Optional)

HyperLED works in **two ways** on Wayland desktops (KDE Plasma, GNOME, Hyprland, etc.):

1. **Zero-Privilege Wayland Portal (Default - No `sudo` Required):**
   - Out of the box, standalone HyperLED uses your desktop's standard `xdg-desktop-portal` ScreenCast dialog. Approve the screen share prompt once and it remembers your permission across reboots.
2. **Silent Zero-Copy DRM/KMS Capture (Optional - Zero Prompts, Lowest CPU):**
   - If you prefer completely silent GPU scanout capture with no screen-share indicator, run the bundled helper once:
     ```bash
     hyperled-enable-kms
     systemctl --user restart hyperled.service
     ```
     *(For portable `~/.local/` installs, run `~/.local/bin/hyperled-enable-kms` first. This grants `cap_sys_admin+ep` only to `hyperled-bridge`.)*

---

### 3. Configure Your LEDs & Profiles

With `hyperled.service` running, you have **three easy ways** to open the setup UI:

1. **System Tray (1-Click):** Click the **HyperLED** icon in your taskbar/tray → **LED Hardware & Layout Setup...** (opens your browser automatically signed in, no password or PIN needed).
2. **Phone or Tablet (QR Code):** Click **Phone / Mobile QR Code...** in the system tray (or click **Phone QR** in the Web UI topbar) and scan the QR code from your phone on the same Wi-Fi network.
3. **Browser / SSH Fallback (6-Digit PIN):**
   ```bash
   cat "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/hyperled/webui-pin.txt"
   ```
   Open `http://127.0.0.1:8095` (or forward it over SSH with `ssh -L 8095:127.0.0.1:8095 user@host`) and enter the 6-digit PIN.

Inside the Web UI, pick your LED controller (WLED, USB Serial, DDP, Art-Net, Nanoleaf, etc.), run the **2-Click RGB Byte-Order Wizard**, and set your 2D perimeter counts; changes save and apply live automatically. You can also back up or restore your entire setup from **Plugin Settings → Backup, Restore & Diagnostics**.

---

## Option B: Remote HyperHDR Server (`hyperled-bridge` Only)

Use this if HyperHDR is **already running on another machine** (e.g., a Raspberry Pi or server) and you only want to stream this PC's screen to it over TCP port `19400`.

### 1. Download `hyperled-bridge`
```bash
mkdir -p ~/.local/bin ~/.config/systemd/user
curl -fL "https://github.com/wholee/HyperLED-bridge/releases/latest/download/hyperled-bridge-linux-x86_64" -o ~/.local/bin/hyperled-bridge
chmod +x ~/.local/bin/hyperled-bridge
```

### 2. Create the systemd User Service
Replace `<REMOTE_IP>` with your HyperHDR server's IP or hostname (and adjust `-w`/`-h`/`-f` if needed):
```bash
cat > ~/.config/systemd/user/hyperled-bridge.service <<'EOF'
[Unit]
Description=HyperLED Capture Bridge (Remote HyperHDR)
After=pipewire.service network-online.target

[Service]
Type=simple
ExecStart=%h/.local/bin/hyperled-bridge -i <REMOTE_IP> -p 19400 -w 128 -h 72 -f 30
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
EOF
```

### 3. Enable & Start
```bash
systemctl --user daemon-reload
systemctl --user enable --now hyperled-bridge.service
```

*(See [`hyperled-bridge` CLI Switches & Socket Usage](../hyperled-bridge-cli-and-sockets.md) for all flags, HDR modes, and live runtime commands like `hyperled-bridge -S` and `hyperled-bridge -R -f 60`.)*

---

## Managing, Updating & Uninstalling

### Check Status & Live Logs
```bash
systemctl --user status hyperled.service
journalctl --user -u hyperled.service -f
```

### Export a Redacted Debug Bundle (For Bug Reports)
Click **Export Debug Bundle** under **Plugin Settings** in the Web UI, or run:
```bash
hyperled-desktop --export-debug ~/hyperled-debug.json
```

### Update
- **`.deb` / `.rpm`:** Download the latest package and install over the existing one (`sudo apt install` / `sudo dnf install`), then run `systemctl --user restart hyperled.service`.
- **Portable `.tar.gz`:** Re-run the portable install command above; your settings, profiles, and LED database are preserved automatically.

### Uninstall
- **`.deb` / `.rpm`:** `systemctl --user disable --now hyperled.service` followed by `sudo apt remove hyperled-desktop` or `sudo dnf remove hyperled-desktop`.
- **Portable `.tar.gz`:** Run `~/.local/share/hyperled-app/uninstall.sh` (preserves your settings & LED database; pass `--purge` to delete user data too).
