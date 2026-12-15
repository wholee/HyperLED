<div align="center">

<img src="docs/assets/banner.png" alt="HyperLED Banner" width="760" />

# HyperLED

**Zero-copy ambilight capture and a custom UI wrapper around a stripped-down headless HyperHDR engine for SteamOS, Linux Desktop, and retro-gaming / media appliances, with no GStreamer or OS modifications required.**

A unified ambilight suite for **Decky Loader (SteamOS / Gamescope)**, **Standalone Linux Desktop**, and **Batocera, Recalbox & LibreELEC**. HyperLED wraps a bundled, stripped-down 100% headless **HyperHDR** engine ([`HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr), derived from upstream [HyperHDR `v22.0.0.0`](https://github.com/awawa-dev/HyperHDR/tree/v22.0.0.0)) with a native capture bridge (`hyperled-bridge`) and HyperLED's own Decky UI, Local Web UI, and System Tray, adapting HyperHDR's configuration model, LED driver schemas, and calibration/layout UI concepts while stripping out its built-in WebUI, grabbers, and LAN servers.

[![Release](https://img.shields.io/github/v/release/wholee/HyperLED?style=flat-square&label=release&color=blue)](https://github.com/wholee/HyperLED/releases)
[![License](https://img.shields.io/badge/license-MIT-green.svg?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-SteamOS%20%7C%20Linux%20%7C%20Appliances-1a9fff.svg?style=flat-square)](https://github.com/ValveSoftware/SteamOS)
[![Headless Engine](https://img.shields.io/badge/Headless%20Engine-HyperLED--hyperhdr%20(v22.0.0.0)-purple.svg?style=flat-square)](https://github.com/wholee/HyperLED-hyperhdr)

[Choose Your Platform](#choose-your-platform) • [Highlights](#highlights) • [Screenshots](#screenshots) • [Features](#features) • [How It Works](#how-it-works) • [Installation](#installation) • [First-Time Setup](#first-time-setup) • [FAQ](#faq)

<br />

[![Support my coffee addiction at KO-FI](https://img.shields.io/badge/Support%20my%20coffee%20addiction%20at%20KO--FI-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/wholee)

</div>

---

> [!IMPORTANT]
> Report issues with HyperLED or its bundled HyperHDR build to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), **not** to upstream HyperHDR.

> [!TIP]
> **All documentation, screenshots, issues, and unified release downloads live here in `wholee/HyperLED`.** Pick your platform below to jump straight to the right repository or installer.

## Choose Your Platform

| Platform / Use Case | Repository / Guide | Downloads / Formats |
| :--- | :--- | :--- |
| **SteamOS / Gamescope (Decky Loader)**<br>*Steam Deck, Steam Machine, Bazzite/CachyOS Gaming Mode* | [**`wholee/HyperLED-decky`**](https://github.com/wholee/HyperLED-decky) | `HyperLED.zip` & `HyperLED-root.zip` |
| **Linux Desktop (Standalone, no Decky)**<br>*Bazzite, CachyOS, Arch, Fedora, Ubuntu, SteamOS Desktop* | [**`wholee/HyperLED-desktop`**](https://github.com/wholee/HyperLED-desktop) · [Standalone Guide](docs/extras/manual-install-instructions.md) | `.deb`, `.rpm`, AUR (`PKGBUILD`), portable `.tar.gz` |
| **Batocera Linux, Recalbox & LibreELEC (`x86_64` / `aarch64`)**<br>*Retro-gaming & Kodi DRM Prime appliances* | [**`wholee/HyperLED-batocera`**](https://github.com/wholee/HyperLED-batocera) | Batocera Content Downloader (`pacman`), `.pkg.tar.zst`, `.tar.gz`, Kodi `.zip` |
| **Remote HyperHDR Capture Bridge Only**<br>*Stream PipeWire/KMS/X11/Portal frames to an existing HyperHDR server* | [**`wholee/HyperLED-bridge`**](https://github.com/wholee/HyperLED-bridge) · [CLI & Socket Docs](docs/hyperled-bridge-cli-and-sockets.md) | Static `x86_64` & `aarch64` binaries |

### Architecture & Component Repositories
- [**`wholee/HyperLED-core`**](https://github.com/wholee/HyperLED-core) - Shared platform-agnostic Python daemon (`RuntimeHost`, headless HyperHDR RPC, LED hardware & 2D layout engine, Local Web UI) and `@hyperled/ui` React components.
- [**`wholee/HyperLED-bridge`**](https://github.com/wholee/HyperLED-bridge) - Native C zero-copy PipeWire/EGL, DRM/KMS (including Kodi DRM Prime video overlay planes), X11, and Wayland portal capture bridge.
- [**`wholee/HyperLED-hyperhdr`**](https://github.com/wholee/HyperLED-hyperhdr) - Reproducible, stripped-down 100% headless Debian 12 LED engine derived from upstream HyperHDR `v22.0.0.0` (WebUI, built-in grabbers, MQTT, CEC, Protobuf, SSDP, and systray removed; replaced by HyperLED's own UI and capture bridge - [Patch Docs](docs/hyperhdr-patches.md)).

> [!NOTE]
> **Testing & Platform Support:** HyperLED has been **extensively tested by me on SteamOS (Steam Machine and Steam Deck)**. Other Linux distributions (**Ubuntu, Bazzite, CachyOS**, etc.) and appliance builds (**Batocera, Recalbox, LibreELEC**) have only had **limited testing** (mostly from an external drive). If you run into any issues on another distro or device, please report them in [HyperLED Issues](https://github.com/wholee/HyperLED/issues) along with a Debug Bundle!

---

## Highlights

- **Self-Contained & OS-Safe:** Bundles a native C capture bridge (`hyperled-bridge`) and headless HyperHDR with no GStreamer, `steamos-readonly disable`, or OS file changes.
- **Native LED Hardware & 2D Layout Wizard:** Auto-discover and configure **18 physical LED drivers** (WLED, Adalight/USB Serial, DDP, Hyperk, Art-Net, E1.31/sACN, Nanoleaf, Skydimo, DMX, and more), blink/identify LEDs, run a **2-click RGB byte-order wizard**, and build your 2D perimeter layout with live LED colors, live video preview, and a **Full-Screen Gamepad LED Picker**, with no external HyperHDR Web UI required.
- **Automatic 10-bit HDR & Tone-Mapping:** Detects 10-bit PQ/HLG HDR signals across Gamescope and Desktop Mode and toggles HyperHDR's live 3D LUT tone-mapping automatically, with optional per-game overrides.
- **Desktop System Tray, Local Web UI & Phone QR Pairing:** Includes a lightweight system tray icon on KDE Plasma and other Linux desktops, a browser-based Local Web UI (`:8095`) with all the same controls as Decky, and **1-scan Phone / Tablet QR Code pairing** (plus a 6-digit fallback PIN).
- **Global, Per-Game & Auto-Matched Desktop Profiles:** Maintain a baseline **Global** profile, create **Custom Game Profiles** per game, or build named presets with **Auto-Activation Rules** (Steam games, Linux/Proton `.exe` apps, media players like `mpv`/`vlc`/`kodi`, and desktop windows).
- **Centered In-Game Calibration & Overlay Exclusion:** Opens Decky Settings in the center of the screen so game edges stay visible while tuning color calibration, smoothing, blackbar detection, and effects, while keeping Steam menus and notifications from flashing your LEDs by default.
- **Desktop Mode & Appliance Capture:** Works in Desktop Mode and on retro-gaming/media appliances (with automatic monitor detection by display name, screen rotation/cropping, and Kodi hardware video support), using either standard Wayland screen sharing or silent GPU capture with no pop-ups.
- **Remote HyperLED-to-HyperLED PIN Pairing:** Pair a capture client (e.g., Steam Deck or Gaming PC) with a remote HyperLED host (e.g., HTPC, Batocera box, or Raspberry Pi) using a 6-digit PIN so per-game profiles forward over your network automatically.
- **Backup, Restore & Redacted Diagnostics:** One-click JSON **Settings & Profiles Backup/Restore** and **Redacted Debug Bundle** export (`--export-debug`) for safe bug reports.
- **Fast & Private by Design:** Downscales video directly on your GPU for minimal CPU and battery impact, keeps HyperHDR completely off your network by default, protects the Web UI with QR/PIN login, and verifies in-app updates with SHA-256 checksums.

---

## Screenshots

A quick look at HyperLED in **Gaming Mode** and the **Local Web UI**:

| Quick Access Menu (QAM) | Centered Calibration & Global Profile |
| :---: | :---: |
| ![Quick Access Menu](docs/assets/screenshots/qam-panel.jpg)<br>*HyperHDR & Gamescope Capture toggles, live status dots, Autostart controls, and Settings launcher.* | ![Centered Calibration & Global Profile](docs/assets/screenshots/centered-calibration.jpg)<br>*4-tab centered Settings modal with live `HDR`/`SDR` signal, active profile, CPU telemetry bar, and Target FPS.* |

| 2D LED Strip Perimeter & Live Colors | Full-Screen LED Picker (Live Video) |
| :---: | :---: |
| ![2D LED Strip Perimeter](docs/assets/screenshots/led-hardware-layout.jpg)<br>*Dedicated chromeless 2D perimeter screen streaming live LED colors with `-`/`+` edge steppers and a 4-button action bar.* | ![Full-Screen LED Picker Live Streamed Video](docs/assets/screenshots/led-picker-live-video.jpg)<br>*Live captured video (`Y`) streaming inside the 2D LED perimeter with a compact HUD pill (`Hold B 2s` to exit).* |

| Local Web UI - LED Hardware & Layout | Local Web UI - Phone / Tablet QR Pairing |
| :---: | :---: |
| ![Local Web UI](docs/assets/screenshots/local-webui.jpg)<br>*Unified React Web UI (`:8095`) with live 2D LED perimeter, controller discovery, Blink/Identify, and 2-click RGB Wizard.* | ![Local Web UI Phone QR Pairing](docs/assets/screenshots/local-webui-qr.jpg)<br>*Zero-dependency QR code + 6-digit fallback PIN for 1-scan phone/tablet access over Wi-Fi.* |

> **[View the full Screenshots Gallery →](docs/screenshots.md)**
> *(Includes LED Hardware controller setup, Full-Screen Gamepad Picker, Desktop Mode System Tray, Per-Game Profiles, 8-Channel RGB Matrix, Smoothing, Blackbar Detection, Effects, Settings, Remote Pairing, and Diagnostics.)*

---

## Features

### Ambilight, Calibration & LED Controls

HyperLED's Decky UI and Local Web UI wrap the headless HyperHDR engine's color calibration, smoothing, blackbar detection, and effects controls (adapting HyperHDR's configuration model and UI workflows); changes save and apply live automatically:

<details>
<summary><strong>View all exposed LED calibration, smoothing, and effect settings</strong></summary>

- **Color Calibration**
  - **LED Area Assignment** (`imageToLedMappingType`)
  - **Sparse Processing** (samples fewer pixels to lower CPU load on high-resolution or high-FPS captures)
  - **Infinite Color Engine** (floating-point linear sRGB processing)
  - **3- / 8-Channel RGB Calibration Matrix** (`Red`, `Green`, `Blue` when Infinite Color Engine is off; adds `Cyan`, `Magenta`, `Yellow`, `White`, `Black` when on)
  - **Colored Backlight** & **Minimum Backlight Level** (`0–100%`, default `0%`; raises dark-scene floor to prevent sudden LED turn-on from black)
  - **Temperature** (`Disabled`, `Warm` *(default)*, `Neutral`, `Cold`, `Custom` RGB multipliers)
  - **Scale Color**, **User Gamma**, **Brightness / Luminance**, **Saturation**, and **Limit Power Output** (`0–100%`)
- **Smoothing**
  - Enable/disable, **Smoothing Type** (`HybridRgbInterpolator`, `HybridInterpolator`, `RgbInterpolator`, `YuvInterpolator`, and others)
  - **Smoothing Time (ms)**, **Update Frequency (Hz)**, **Smoothing Factor**, **Stiffness**, **Damping**, **Y Limit**
  - **Anti-Flickering Filter** & **Continuous Output**
- **Blackbar Detection**
  - Enable/disable, **Detection Mode**, **Luminance Threshold (%)**
  - **Border Lock Frames**, **Unknown Frame Timeout**, **Max Inconsistent Frames**, **Edge Blur Removal (px)**
- **Effects & Output Control**
  - **Startup Effect** (global foreground effect or solid color and duration on HyperHDR start)
  - **Background Effect** (per-profile fallback effect or solid color when idle; pauses the capture bridge while enabled)
  - **Off** toggle per profile (disables LED output for Global or a specific game)

</details>

### LED Hardware & 2D Perimeter Layout

Under the **LED Hardware** tab (in Decky Settings or the Local Web UI):

- **18 Supported Physical Controller Drivers:**
  - **Network / UDP:** WLED (`wled`), DDP (`ddp`), Hyperk (`hyperk`), UDP Raw (`udpraw`), TPM2.net (`tpm2net`), E1.31 / sACN (`udpe131`), Art-Net (`udpartnet`), Nanoleaf (`nanoleaf`), Cololight (`cololight`), FadeCandy (`fadecandy`), and AtmoOrb (`atmoorb`).
  - **USB Serial:** Adalight (`adalight`, including **HyperHDR AWA Protocol Integrity** Fletcher checksums for `HyperSerialESP32` / `HyperSerialPico`), Skydimo (`skydimo`), TPM2 (`tpm2`), Karatelight (`karate`), AtmoLight (`atmo`), DMX (`dmx`), and SEDU-Board (`sedu`).
- **Auto-Discovery & Pre-Save Blink / Identify:** Scan your LAN or USB bus with **Scan for `<TYPE>` Devices** and verify communication with **Blink / Identify LEDs** (supports direct LAN/UDP probing for WLED, DDP, Hyperk, and UDP Raw even before saving or while HyperHDR is stopped, automatically restoring WLED's prior power/live state).
- **2-Click RGB Byte-Order Wizard:** Sends two live primary test colors to your strip and resolves the exact channel byte order (`RGB`, `GRB`, `BGR`, `RBG`, `GBR`, `BRG`) in two clicks.
- **2D Perimeter Layout, Live Colors & Live Streamed Video:** Open **Configure 2D LED Strip Perimeter** from the **LED Hardware** tab to adjust Top, Bottom, Left, and Right LED counts with surrounding `-`/`+` edge steppers (highlighting the active edge on the diagram), bottom stand gap, start corner, `CW`/`CCW` strip direction, fine start offset (`-50` to `+50`), corner zones, and horizontal/vertical sampling depth (`2–30%`). Toggle **Show Live LED Colors** to stream real-time HyperHDR output onto the SVG diagram, toggle **Show Live Streamed Video** (in the Local Web UI or via **`Y`** inside the **Full-Screen LED Picker**) to view the captured video feed inside the perimeter, run **Highlight Physical LED #1 & Direction**, or open **Full-Screen LED Picker** to blink individual physical LEDs.
- **Live Auto-Save:** Every change across **LED Hardware**, **2D LED Strip Perimeter**, and **Advanced Layout Settings** saves and applies live automatically without restarting HyperHDR (or stages directly to HyperHDR's SQLite database when stopped).

### Desktop Tray, Local Web UI & Phone QR Pairing

- **Desktop System Tray Menu (`tray_helper.py`):** Displays a live system tray icon on KDE Plasma and other Linux desktops (`StatusNotifierItem`) with quick actions to **Start / Stop HyperHDR**, **Start / Pause Screen Capture**, switch profiles via the **Profile** submenu, pick a display (labeled with your monitor's model name) via the **Monitor** submenu, open the Local Web UI, or show the **Phone / Mobile QR Code**.
- **Authenticated Local Web UI (`:8095`):** Exposes all three configuration views (**LED Hardware & Layout** (with live LED colors and live video preview), **Profiles & Calibration** (with named presets, **Auto-Activation Rules**, **Quick-Add from Currently Running Apps**, and **Pin Selected / Return to Auto**), and **Plugin Settings** (including **Startup Effect**, **Remote HyperLED Box Pairing**, and **Backup, Restore & Diagnostics**) in any local browser with live status updates.
- **Phone / Tablet QR Code Pairing:** Enable **Allow LAN / Phone Access** and open **Show QR Code** (in Decky Settings → **Desktop Mode & Web Setup**), **Phone QR** (in the Web UI topbar), or **Phone / Mobile QR Code...** (in the Desktop tray) to scan a QR code from your phone or tablet on the same Wi-Fi network.
- **Secure Web Access:** Uses single-use login links (valid for 1 week on QR codes), secure session cookies, local-network origin checks (blocking DNS-rebinding attacks), and a rate-limited 6-digit fallback PIN (`$XDG_RUNTIME_DIR/hyperled/webui-pin.txt`).
- **Standalone Desktop Fallback:** Syncs an XDG autostart helper (`~/.config/autostart/hyperled-tray.desktop`) when enabled so the tray and Web UI remain available in SteamOS Desktop Mode even if Decky Loader is not running, automatically yielding when Decky Loader starts.

### Centered Calibration

Decky's side Quick Access Menu covers the screen edges that ambilight samples. Selecting **Settings** in the QAM closes the side menu and opens a **centered 4-tab Settings window** (**Global profile**, **Custom Game Profile**, **LED Hardware**, **Settings**), keeping the screen perimeter visible while you tune calibration, smoothing, and blackbar detection in real time.

### Profiles & Auto-Activation Rules

- **Global Profile (`default`):** Active in the Steam UI and any game or app without a custom profile. Restored automatically when you exit a game that uses a custom profile.
- **Custom Game Profile:** Open the **Custom Game Profile** tab while a game is running and select **Create Profile** to override color, smoothing, blackbar detection, background effect, capture resolution, HDR tone-mapping, or turn LEDs **Off** for that game. Saved by Steam App ID and applied automatically on launch; delete anytime to revert to Global.
- **Profile Import:** Select **Load & Apply Saved Profile** in either profile tab to search by name or App ID and copy settings from Global or any saved game.
- **Desktop Auto-Activation & Named Presets:** In the Local Web UI's **Profiles & Calibration** tab, create named profiles (e.g., `Cinema`, `Night`) as manual presets or attach **Auto-Activation Rules** matching Steam App IDs, running Linux/Proton `.exe` executables, playing MPRIS2 media players (e.g., `mpv`, `vlc`, `kodi`), or focused X11 window classes (`WM_CLASS`), with a **Quick-Add from Currently Running Apps** scanner and **Pin Selected / Return to Auto** overrides.

### HDR Detection & Tone-Mapping

Under **Settings** → **HDR**:

- **Automatic HDR detection & tone mapping** *(default: on)*: Negotiates 10-bit PQ/HLG capture in `hyperled-bridge` (reading DRM/KMS `HDR_OUTPUT_METADATA`, PipeWire `colorTransfer`, and Gamescope XWayland HDR feedback atoms so SDR games never false-trigger HDR) and automatically toggles HyperHDR's live 3D LUT tone-mapping for **Global profile** and any game without a custom override (falling back to GPU GLES2 shader tone-mapping when streaming to an unpatched remote HyperHDR server).
- **Enable per-game HDR override** *(default: off)*: Shows a manual **HDR** toggle inside **Custom Game Profile** (enabled while receiving an active HDR signal) so individual games can force HDR-to-SDR tone-mapping on or off independently of Automatic HDR.

### Capture Preferences

Under **Settings** → **Capture Preferences**:

- **Exclude Steam Overlay** *(default: on)*: Captures only the running game window so Steam menus, notifications, and the Quick Access Menu don't flash your LEDs. Turn this off if you also want LEDs to react to Steam menus and overlays.
- **Desktop Mode Capture** *(Decky `HyperLED-root.zip` default: on)*: Automatically switches to capturing your desktop screen when you exit Gaming Mode, and back to Gamescope when you return. Includes **Desktop Mode Monitor** selection (`Auto (Prefer External)`, `External Display`, `Internal Display` on handhelds, or a specific display detected by model name) plus automatic screen rotation and cropping. When disabled, HyperLED pauses capture in Desktop Mode so your LEDs turn off cleanly instead of freezing on the last frame. *(On standalone `HyperLED-desktop`, Wayland uses standard screen sharing by default, with an optional `hyperled-enable-kms` helper for silent GPU capture with no pop-ups.)*
- **Always Send Bridge Data** *(default: off)*: Keep `hyperled-bridge` streaming frames even when the active profile is set to **Off**.
- **Enable per profile capture resolution** *(default: off)*: Configure capture downscale width and height separately inside **Global profile** and individual **Custom Game Profiles** instead of globally.

### Target FPS & Resolution

Set **Target FPS** (`5`, `10`, `20`, `30`, `60`, or **Custom** `2–240`; default `30`) in **Global profile** or **Custom Game Profile**, and set **Capture Resolution** (default `128×72`) under **Settings** → **Capture Preferences** (or per profile when **Enable per profile capture resolution** is enabled).

- **Rate limiting & deduplication:** `hyperled-bridge` enforces a minimum frame interval (`1 / Target FPS`), skips excess PipeWire frames before GPU readback, and deduplicates identical static frames over TCP while preserving 1 Hz keepalives.
- **Recommended range (20–30 FPS):** Lower capture rates reduce GPU/CPU load and preserve battery life, while HyperHDR **Smoothing** still interpolates LED output at 50 Hz+.
- **Target FPS above game framerate:** The bridge never duplicates frames: Gamescope only delivers frames as fast as the game renders (plus a 1 Hz idle keepalive). Setting Target FPS above the game framerate adds no visual benefit and only risks extra wakeups from overlay updates.

### Remote PIN Pairing, Backup & Diagnostics

Available in the Local Web UI under **Plugin Settings**:

- **Remote HyperLED Box Pairing:** Pair a capture client (e.g., Steam Deck or Gaming PC) with a remote HyperLED host (e.g., HTPC, Batocera box, or Raspberry Pi) over **LAN, VLAN, or Tailscale/WireGuard** by entering its **Remote Host / IP**, **Remote Web UI Port**, and **6-Digit Pairing PIN**, then clicking **Pair Remote Box**. Once paired, per-game and auto-matched profile changes forward automatically.
- **Settings & Profiles Backup / Restore:** Click **Export Settings & Profiles** to download a portable JSON backup of `settings.json` and all saved profiles (ideal for migrating between Decky and Linux Desktop), and click **Restore Backup (.json)** anytime to restore them.
- **Redacted Debug Bundle Export:** Generate a privacy-redacted diagnostic bundle (stripped of tokens, PINs, and secrets) in one click from **Plugin Settings → Backup, Restore & Diagnostics**, or from the terminal via `hyperled-desktop --export-debug ~/hyperled-debug.json`, ready to attach to [HyperLED Issues](https://github.com/wholee/HyperLED/issues).

### Integrated Headless HyperHDR, Appliances & Standalone Mode

- **Bundled Stripped-Down Headless LED Engine:** Release packages bundle a custom-patched, stripped-down **100% headless LED engine** derived from HyperHDR `v22.0.0.0` (built against Debian 12 `bookworm` in [`wholee/HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr) and pinned by SHA-256 in each platform repo's `artifacts.lock.json`; see [Headless HyperHDR Build Patches](docs/hyperhdr-patches.md)). Upstream HyperHDR's WebUI, built-in screen/V4L2/audio grabbers, MQTT, CEC, Protobuf, and systray are all compiled out (replaced by HyperLED's own UI and `hyperled-bridge`), leaving zero LAN listeners (`WebServer` `:8090`/`:8092`, `SSDP` `:1900`, and TCP `:19400` disabled by default), ephemeral-secret loopback RPC (`127.0.0.1:19444`), a private `0700` FlatBuffers UNIX socket, live HDR 3D LUT tone mapping, and a pre-generated 3D LUT.
- **Batocera, Recalbox & LibreELEC Appliances:** [`wholee/HyperLED-batocera`](https://github.com/wholee/HyperLED-batocera) provides `x86_64` and `aarch64` builds using `hyperled-bridge-kms` with **DRM video overlay plane capture** (for Kodi DRM Prime hardware playback on LibreELEC), EmulationStation game hooks, an automated Batocera Content Downloader (`pacman`) repository, and an on-TV QR code launcher under **Ports → HyperLED**.
- **Standalone & Remote Bridge Installs:** Prebuilt `x86_64` and `aarch64` binaries are published on [`wholee/HyperLED-bridge`](https://github.com/wholee/HyperLED-bridge) and [`wholee/HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr). See [Standalone Linux Installation Guide](docs/extras/manual-install-instructions.md) and [`hyperled-bridge` CLI Switches, Socket Protocol & Build Flags](docs/hyperled-bridge-cli-and-sockets.md).

### Other Features

- **Unified Header Telemetry & Notification Bar:** Displays live **`HDR` / `SDR`** signal detection, the active profile (with smooth marquee scrolling on long game titles in both the status bar and tab header), real-time + 30s average CPU usage (with active green / paused amber status dots) for **HyperHDR** and **Bridge**, and auto-scrolling status notifications.
- **Form-Factor Aware UI (`Disable when undocked`):** Stops HyperHDR and `hyperled-bridge` when no external display is connected and restarts them when docked; automatically hides handheld-only options (`Disable when undocked` and `Internal Display`) on desktop/console hardware without a built-in panel.
- **Debug Logging & SHA-256 Verified Updater:** Optional verbose **Debug Logging** toggle, monthly automatic GitHub Release checks (with toast reminders throttled to detection and every third boot), and one-click in-app updates verified against **SHA-256 checksums** before installing.

---

## How It Works

```text
┌─────────────── SteamOS, Linux Desktop & Bare-Metal Appliances ────────────────┐
│                                                                               │
│  Gaming Mode:   Gamescope (PipeWire 8/10-bit - composite or focus_appid game) │
│  Desktop Mode:  Wayland Portal, direct DRM/KMS scanout (DMA-BUF), or X11      │
│  Appliances:    DRM/KMS scanout + active video overlay plane (Kodi DRM Prime) │
│     │                                                                         │
│     ▼                                                                         │
│  hyperled-bridge (Native C / PipeWire + Wayland Portal + DRM/KMS + EGL/GLES2) │
│     │  1. Rate-limits to Target FPS & tracks HDR/SDR transfer metadata        │
│     │  2. Zero-copy GPU downscale to 128×72 RGB24 (~27 KB/frame)              │
│     │  3. Sends FlatBuffers Register + Image packets (with TCP frame dedup)   │
│     │                                                                         │
│     └──► Private UNIX Socket ($XDG_RUNTIME_DIR/hyperled/hyperhdr-flatbuf.sock) │
│             └──► Bundled Headless HyperHDR (zero LAN ports)                   │
│                                                                               │
│  HyperLED Core Runtime (RuntimeHost)                                          │
│     ├──► Loopback JSON-RPC (127.0.0.1:19444 + HYPERLED_RPC_SECRET)            │
│     │       └──► LED Hardware Wizard, 2D Layout, Profiles, Live HDR LUT       │
│     └──► Local Web UI (:8095 + Phone QR + Remote PIN) & Desktop System Tray   │
└───────────────────────────────────────────────────────────────────────────────┘
```

---

## Installation

### Prerequisites

- A supported **LED strip/panel controller** (e.g., WLED, Adalight/USB serial, DDP, Hyperk, Arduino, ESP32, RP2040, Skydimo, Nanoleaf, Art-Net, E1.31/sACN)
- One of the supported platforms below:

### Option 1: SteamOS / Gamescope (Decky Loader)

Requires **[Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader)** on SteamOS, Bazzite, or CachyOS Gaming Mode.

1. Download a release zip from [**Unified HyperLED Releases**](https://github.com/wholee/HyperLED/releases) or [**`wholee/HyperLED-decky` Releases**](https://github.com/wholee/HyperLED-decky/releases):
   - **`HyperLED.zip`** - Unprivileged Decky plugin for Gaming Mode capture (no root required).
   - **`HyperLED-root.zip`** - **Pick this if you also want ambilight in Desktop Mode.** Grants screen-capture permission only to `hyperled-bridge` (`cap_sys_admin+ep`) so Desktop Mode works silently without pop-ups, while both HyperHDR and the bridge still run as your regular user (e.g. `deck` on SteamOS).
2. Install via **Decky Loader → Settings → Developer → Install Plugin from ZIP**, or extract into `~/homebrew/plugins/HyperLED`.
3. Restart Decky Loader (or reboot) and open **HyperLED** from the Quick Access Menu.

### Option 2: Linux Desktop (Standalone, No Decky)

For **Ubuntu, Debian, Fedora, Arch, CachyOS, Bazzite, or Decky-free SteamOS Desktop**:

- Download the `.deb`, `.rpm`, AUR `PKGBUILD`, or portable `.tar.gz` (for immutable distros like Bazzite and SteamOS) from [**Unified HyperLED Releases**](https://github.com/wholee/HyperLED/releases) or [**`wholee/HyperLED-desktop` Releases**](https://github.com/wholee/HyperLED-desktop/releases).
- Follow the step-by-step commands (including optional silent DRM/KMS capture via `hyperled-enable-kms` and USB serial group setup) in the **[Standalone Linux Installation Guide](docs/extras/manual-install-instructions.md)**.

### Option 3: Batocera Linux, Recalbox & LibreELEC (`x86_64` / `aarch64`)

- **Batocera:** Add the `[hyperled]` Content Downloader (`pacman`) repository or extract the portable `.tar.gz` into `/userdata/` and enable the `hyperled` service.
- **Recalbox:** Extract the `.tar.gz` and run `./install.sh`.
- **LibreELEC:** Install `service.hyperled-<ver>-x86_64.zip` via **Kodi → Add-ons → Install from zip file**.
- See full copy-paste commands in [**`wholee/HyperLED-batocera`**](https://github.com/wholee/HyperLED-batocera).

### Option 4: Remote HyperHDR Capture Bridge Only

If HyperHDR is already running on another machine and you only want to stream this PC's screen to it over TCP (`:19400`), download `hyperled-bridge` from [**`wholee/HyperLED-bridge` Releases**](https://github.com/wholee/HyperLED-bridge/releases) and follow **Option B** in the [Standalone Linux Installation Guide](docs/extras/manual-install-instructions.md#option-b-remote-hyperhdr-server-hyperled-bridge-only) or the [CLI & Socket Docs](docs/hyperled-bridge-cli-and-sockets.md).

---

## First-Time Setup

### Step 1: Start HyperLED

- **Decky Loader (Gaming Mode):** Open **Quick Access Menu → HyperLED**, turn on **HyperHDR** and **Gamescope Capture**, and enable **Autostart HyperHDR** and **Autostart Gamescope Capture** to start on boot.
- **Linux Desktop (Standalone):** Enable the user service with `systemctl --user enable --now hyperled.service` (the installer does this automatically for portable `.tar.gz` installs).
- **Batocera / Recalbox / LibreELEC:** Enable the `hyperled` service (or Kodi add-on), then open `http://<device-ip>:8095` or launch **Ports → HyperLED** on your TV to scan the QR code.

### Step 2: Configure Your LED Controller & 2D Layout

While HyperHDR is using the default `Debug / File Output (Disabled Hardware)` controller, the header displays: `Please configure your LED controller in the LED Hardware tab.`

Choose whichever interface is most convenient; all three edit the exact same configuration:

#### A. In Gaming Mode (Gamepad)
1. Open **HyperLED → Settings → LED Hardware**.
2. Pick your **Controller Type** (e.g., WLED, Adalight/USB Serial, DDP, Hyperk, Skydimo, Nanoleaf), select **Scan for `<TYPE>` Devices** to auto-discover hardware (or enter the IP / serial port), and select **Blink / Identify LEDs** to confirm communication.
3. *(Optional)* Run the **2-Click RGB Byte-Order Wizard** if your red/green/blue colors are swapped.
4. Select **Configure 2D LED Strip Perimeter** to set your **Top, Bottom, Left, and Right** LED counts with the surrounding `-`/`+` edge steppers while watching the live **2D SVG Perimeter Preview** (use **Blink #1** or **Live LEDs** to verify wiring), and open **Advanced Layout Settings** for stand gap, start corner, strip direction, corner zones, and sampling depth.
   - Select **Full-Screen LED Picker** to verify individual LEDs edge-to-edge with a gamepad:
     - **D-pad:** Move spatially between LEDs
     - **L1 / R1:** Step forward or backward along physical wiring order
     - **A:** Blink the selected physical LED
     - **X:** Toggle live LED colors
     - **Y:** Toggle live streamed video inside the perimeter (switches to a compact bottom HUD pill)
     - **Hold B (2s):** Exit (or tap **✕ Close** on a touchscreen)
5. All changes save and apply live automatically without restarting HyperHDR.

#### B. In Desktop Mode (System Tray & Browser)
1. Click the **HyperLED** icon in your system tray and choose **LED Hardware & Layout Setup...** (this signs into `http://127.0.0.1:8095` automatically, no PIN required).
   - *Decky users:* You can also open this from **HyperLED → Settings → Settings tab → Desktop Mode & Web Setup → Open Web Setup**, and toggle **Desktop Mode Tray Icon** on or off there (enabled by default).
2. Configure your controller, run the **2-Click RGB Byte-Order Wizard**, and set your 2D perimeter counts (with **Show Live LED Colors** and **Show Live Streamed Video** previews); changes save and apply live automatically.
   - The 2D perimeter diagram is keyboard and gamepad friendly: focus it and press **Enter / A** to pick an LED, **Arrow keys / D-pad** to move, **PageUp / PageDown / L1 / R1** to step, and **Esc / B** to finish.

#### C. From Your Phone or Tablet (QR Code)
1. Make sure **Allow LAN / Phone Access** is enabled (in Decky: **Settings tab → Desktop Mode & Web Setup**; in Web UI: **Plugin Settings → Capture, HDR & Network Preferences**).
2. Open the QR code from any of four places:
   - **Decky Gaming Mode:** **Settings tab → Desktop Mode & Web Setup → Show QR Code**
   - **Local Web UI:** Click **Phone QR** in the top-right bar
   - **Desktop System Tray:** Click **Phone / Mobile QR Code...**
   - **Batocera:** Launch **Ports → HyperLED** on your TV
3. Scan the QR code with your phone or tablet on the same Wi-Fi network. It signs in automatically for 1 week (if the link expires, enter the 6-digit fallback PIN shown below the QR code).

> [!NOTE]
> **USB Serial Controllers (Adalight, Skydimo, TPM2, etc.):** On standalone Linux installs, if your serial port doesn't appear or fails to open, add your user to the serial port group and log out/in once (`sudo usermod -aG uucp "$USER"` on Arch/CachyOS/SteamOS, or `sudo usermod -aG dialout "$USER"` on Ubuntu/Debian/Fedora/Bazzite).

### Step 3: Back Up Your Setup *(Recommended)*

Once your settings and profiles are tuned, open **Plugin Settings → Backup, Restore & Diagnostics** in the Local Web UI and click **Export Settings & Profiles** to save a portable JSON backup of `settings.json` and all saved profiles.

---

## FAQ

<details>
<summary><strong>Should I install <code>HyperLED.zip</code> or <code>HyperLED-root.zip</code> on SteamOS?</strong></summary>

- Choose **`HyperLED-root.zip`** if you want ambilight in **both Gaming Mode and Desktop Mode** without screen-sharing pop-ups. It only grants screen-capture permission (`cap_sys_admin+ep`) to `hyperled-bridge` and still runs as your normal user (`deck`).
- Choose **`HyperLED.zip`** if you only use Gaming Mode or prefer a standard unprivileged Decky install.

</details>

<details>
<summary><strong>Does HyperLED work in Desktop Mode?</strong></summary>

- **Decky Loader:** Yes, out of the box with **`HyperLED-root.zip`**. On the standard `HyperLED.zip` build, you can enable it manually by running `sudo setcap cap_sys_admin+ep ~/homebrew/plugins/HyperLED/bin/hyperled-bridge` and restarting Decky Loader (note: this command must be re-run after plugin updates, and the Decky Gaming Mode Settings tab hides the Desktop Mode Capture toggle on non-root installs (though the Desktop tray **Monitor** menu and Local Web UI at `127.0.0.1:8095` still expose it).
- **Standalone Linux Desktop (`HyperLED-desktop`):** Yes, out of the box using standard Wayland screen sharing (approve the prompt once and it remembers your choice), or with silent GPU capture and no pop-ups after running `hyperled-enable-kms`.

</details>

<details>
<summary><strong>How do I open the Web UI from my phone or tablet?</strong></summary>

1. Enable **Allow LAN / Phone Access** under **Desktop Mode & Web Setup** (Decky) or **Plugin Settings** (Web UI).
2. Click **Show QR Code** (Decky), **Phone QR** (Web UI topbar), or **Phone / Mobile QR Code...** (Desktop system tray).
3. Scan the QR code on the same Wi-Fi network. If you're typing the URL manually or over SSH (`http://<ip>:8095`), enter the 6-digit PIN from `$XDG_RUNTIME_DIR/hyperled/webui-pin.txt`.

</details>

<details>
<summary><strong>My Steam notifications or Quick Access Menu make my LEDs flash.</strong></summary>

Verify **Exclude Steam Overlay** is enabled under **HyperLED → Settings → Settings tab → Capture Preferences** (enabled by default).

</details>

<details>
<summary><strong>Will SteamOS or Bazzite updates break or wipe HyperLED?</strong></summary>

No. HyperLED runs as a Decky plugin (or standalone user services under `~/.local/share/hyperled-app`) without modifying read-only OS files, so system updates leave it intact.

</details>

<details>
<summary><strong>Why aren't my LEDs lighting up after installing HyperLED?</strong></summary>

Check these four things:
1. You selected and **saved** your physical LED controller in the **LED Hardware** tab (or Local Web UI).
2. **HyperHDR** and **Gamescope Capture** (or `hyperled.service`) are both turned on.
3. The active profile is not set to **Off** (and doesn't have an all-black Background Effect active).
4. **Disable when undocked** is not pausing services while in handheld mode.

</details>

<details>
<summary><strong>Why are Global Profile settings locked while a game is running?</strong></summary>

When the active game has a **Custom Game Profile**, Global profile edits are locked to prevent accidentally editing the wrong profile. Edit the **Custom Game Profile** tab, exit the game, or delete the custom profile to edit Global.

</details>

<details>
<summary><strong>How do I back up my settings or collect logs for a bug report?</strong></summary>

Open the Local Web UI → **Plugin Settings → Backup, Restore & Diagnostics**:
- Click **Export Settings & Profiles** / **Restore Backup (.json)** to back up or restore `settings.json` and all saved profiles.
- Click **Export Debug Bundle** (or run `hyperled-desktop --export-debug ~/hyperled-debug.json`) to create a redacted diagnostic file you can safely attach to a GitHub issue.

</details>

---

## Backstory & Notes

I've been tinkering with ambilight setups for over 15 years, and none of the ready-made, and a lot of DIY, solutions ever quite had everything I wanted, there was always at least one (and usually more than one) customization or feature missing. Between my Steam Machine, a WLED controller, and now HyperLED, I finally have the setup I wanted. I hope it ends up being just as useful to someone else.

This project actually started a long time ago and was semi-functional, and clunky, using GStreamer, code "borrowed" from decky-recorder and custom compiled HyperHDR before eventually getting rebuilt around a dedicated PipeWire/EGL bridge so it wouldn't rely on GStreamer or SteamOS modifications like all the other plugins I found.

I am a software developer, but this plugin is mostly vibecoded as I'm way too old, and more importantly, too lazy to properly learn Python and React.js. That said, the code has been reviewed and manually updated where needed to the best of my ability. Working through the UI also gave me a whole new level of respect for frontend developers, and I would genuinely like to know what kind of drugs they use to keep their sanity.

This plugin is a product of a lot of late-night sessions, and while Gemini AI did ~~most~~ all of the heavy lifting, I am still proud of my participation trophy and how the plugin turned out.

---

## Credits & References

This project was influenced by and references code/ideas from:

- [Decky Recorder](https://github.com/marissa999/decky-recorder)
- [GabeCubeAura](https://github.com/Alyenax/GabeCubeAura)
- [HyperHDR](https://github.com/awawa-dev/HyperHDR) - HyperLED is built as a custom UI and capture wrapper around a stripped-down, headless build of the HyperHDR engine, adapting its LED driver schemas, calibration/smoothing/blackbar configuration model, and UI concepts.

Also powered by:

- Gemini AI
- Coffee
- Insomnia
- Stubbornness

---

## License

HyperLED uses the **MIT License** (and keeps the original `decky-plugin-template` BSD 3-Clause notice as required by Decky Plugin Store guidelines). See [LICENSE](LICENSE) for details.

### Third-Party Licenses

I've done my best to follow all upstream open-source licenses properly, keeping original copyright notices, license files, third-party attributions, and the full patch/build sources in every release. I'm not trying to hide where any of this comes from, so if I missed a license file, credit, or attribution somewhere, please open an issue on [HyperLED Issues](https://github.com/wholee/HyperLED/issues) and I'll fix it right away.

HyperLED includes a stripped-down, custom-patched headless LED engine (`HyperHDR-custom.AppImage` / `HyperHDR-custom/AppRun`) derived from upstream [HyperHDR](https://github.com/awawa-dev/HyperHDR) tag [`v22.0.0.0`](https://github.com/awawa-dev/HyperHDR/tree/v22.0.0.0) (MIT License; see [LICENSE-HyperHDR](LICENSE-HyperHDR)), native capture binaries (`hyperled-bridge` and `hyperled-bridge-kms`) from [`wholee/HyperLED-bridge`](https://github.com/wholee/HyperLED-bridge), and shared core packages from [`wholee/HyperLED-core`](https://github.com/wholee/HyperLED-core), all pinned by SHA-256 in each platform repository's `artifacts.lock.json`.

- **Corresponding Source & Patches:** All modifications applied to `HyperHDR` `v22.0.0.0` and its reproducible Debian 12 (`bookworm`, `glibc 2.36`) build recipe are maintained in [`wholee/HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr) (summarized in [docs/hyperhdr-patches.md](docs/hyperhdr-patches.md)). Upstream HyperHDR also bundles third-party components listed in `3RD_PARTY_LICENSES-HyperHDR` (including `fast-hdr` under GPLv3).
- **Packaged Licenses:** In release builds, `LICENSE-HyperHDR` and `3RD_PARTY_LICENSES-HyperHDR` are packaged in `bin/`, and the AppImage includes HyperHDR's `LICENSE` and `3RD_PARTY_LICENSES` under `usr/share/licenses/hyperhdr/` along with the license files and package manifest (`PACKAGES.txt`) for bundled Debian 12 shared libraries (`Qt6`, `glib2`, `systemd`, etc.) under `usr/share/licenses/system/`.
- **Frontend Libraries:** The Decky frontend uses `@decky/api` and `@decky/ui` (LGPL-2.1), `@decky/rollup` (BSD-3-Clause), `react-icons` (MIT), and `tslib` (0BSD).

Report issues with this bundled HyperHDR build to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), not to upstream HyperHDR.
