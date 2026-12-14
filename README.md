<div align="center">

<img src="docs/assets/banner.png" alt="HyperLED Banner" width="760" />

# HyperLED

**Zero-copy ambilight capture and full HyperHDR LED control for Gaming Mode and Desktop Mode on SteamOS and Linux—no GStreamer or OS modifications required.**

A [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) plugin (with standalone Linux support) pairing a native PipeWire, DRM/KMS, X11, and EGL capture bridge (`hyperled-bridge`) with a bundled headless [HyperHDR](https://github.com/awawa-dev/HyperHDR) daemon.

[![Release](https://img.shields.io/github/v/release/wholee/HyperLED?style=flat-square&label=release&color=blue)](https://github.com/wholee/HyperLED/releases)
[![License](https://img.shields.io/badge/license-MIT-green.svg?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-SteamOS%20%7C%20Linux-1a9fff.svg?style=flat-square)](https://github.com/ValveSoftware/SteamOS)
[![HyperHDR](https://img.shields.io/badge/HyperHDR-v22.0.0.0-purple.svg?style=flat-square)](https://github.com/awawa-dev/HyperHDR)

[Choose Your Platform](#choose-your-platform) • [Screenshots](#screenshots) • [Features](#features) • [How It Works](#how-it-works) • [Installation](#installation) • [First-Time Setup](#first-time-setup) • [FAQ](#faq)

<br />

[![Support my coffee addiction at KO-FI](https://img.shields.io/badge/Support%20my%20coffee%20addiction%20at%20KO--FI-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/wholee)

</div>

---

> [!IMPORTANT]
> Report issues with HyperLED or its bundled HyperHDR build to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), **not** to upstream HyperHDR.

> [!TIP]
> **All documentation, screenshots, issues, and unified release downloads live here in `wholee/HyperLED`.** Pick your platform below to jump straight to the right repository or installer.

## Choose Your Platform

| Platform / Use Case | Repository / Guide | Status |
| :--- | :--- | :--- |
| **SteamOS / Gamescope (Decky Loader)**<br>*Steam Deck, Steam Machine, Bazzite/CachyOS Gaming Mode* | [**`wholee/HyperLED-decky`**](https://github.com/wholee/HyperLED-decky) | **Active** (`HyperLED.zip` & `HyperLED-root.zip`) |
| **Linux Desktop (Standalone, no Decky)**<br>*Bazzite, CachyOS, Arch, Fedora, Ubuntu, SteamOS Desktop* | [**`wholee/HyperLED-desktop`**](https://github.com/wholee/HyperLED-desktop) · [Manual Guide](docs/extras/manual-install-instructions.md) | **Active** (`.deb`, `.rpm`, AUR, portable `.tar.gz`) |
| **Remote HyperHDR Capture Bridge Only**<br>*Stream PipeWire/KMS/X11/Portal frames to an existing HyperHDR server* | [**`wholee/HyperLED-bridge`**](https://github.com/wholee/HyperLED-bridge) · [CLI & Socket Docs](docs/hyperled-bridge-cli-and-sockets.md) | **Active** (`x86_64` & `aarch64`) |
| **Batocera Linux, Recalbox & LibreELEC (`x86_64` / `aarch64`)**<br>*Retro-gaming & Kodi DRM Prime appliances* | [**`wholee/HyperLED-batocera`**](https://github.com/wholee/HyperLED-batocera) | **Active** (`.pkg.tar.zst`, `.tar.gz`, Kodi `.zip`) |

### Architecture & Component Repositories
- [**`wholee/HyperLED-core`**](https://github.com/wholee/HyperLED-core) — Shared platform-agnostic Python daemon (`RuntimeHost`, headless HyperHDR RPC, LED hardware & 2D layout engine, Local Web UI) and `@hyperled/ui` React components.
- [**`wholee/HyperLED-bridge`**](https://github.com/wholee/HyperLED-bridge) — Native C zero-copy PipeWire/EGL, DRM/KMS, X11, and Wayland portal capture bridge.
- [**`wholee/HyperLED-hyperhdr`**](https://github.com/wholee/HyperLED-hyperhdr) — Reproducible 100% headless Debian 12 build of upstream HyperHDR `v22.0.0.0` ([Patch Docs](docs/hyperhdr-patches.md)).

---

## Highlights

- **Self-Contained & OS-Safe:** Runs as a Decky plugin with a native C capture bridge (`hyperled-bridge`)—no GStreamer, `steamos-readonly disable`, or OS file changes.
- **Automatic 10-bit HDR & Tone-Mapping:** Detects 10-bit PQ/HLG HDR signals across Gamescope and Desktop Mode and toggles HyperHDR's 3D LUT tone-mapping live, with optional per-game overrides.
- **Native LED Hardware & 2D Layout Wizard:** Auto-discover and configure 18 physical LED strip, panel, serial, and DMX/network drivers (WLED, Adalight/USB Serial, DDP, Hyperk, UDP Raw, TPM2 / TPM2.net, E1.31/sACN, Art-Net, Nanoleaf, Cololight, FadeCandy, AtmoOrb, Skydimo, Karatelight, AtmoLight, DMX, and SEDU-Board), blink/identify LEDs, run a 2-click RGB byte-order wizard, and build your 2D screen perimeter layout with surrounding `-`/`+` edge steppers, live RGB color streaming, live streamed video preview, and a full-screen controller LED picker right inside Gaming Mode—no external HyperHDR Web UI needed.
- **Desktop Mode Tray, Local Web UI, Phone QR Pairing & Diagnostics:** Runs a lightweight `StatusNotifierItem` system tray menu on KDE Plasma and other SNI-compatible Linux desktops backed by HyperLED's unified React Local Web UI (`:8095`) with full Decky feature parity (Startup/Background Effects, 8-row RGB Calibration Matrix, Smoothing, Blackbar Detection, Auto-Activation Rules), **on-demand Phone / Tablet QR Code pairing** (right next to **Open Web Setup** in Decky Settings, in the Web UI topbar, and in the Desktop tray), and one-click **Settings & Profiles Backup/Restore** + **Redacted Debug Bundle** export (`--export-debug`).
- **In-Game LED Controls:** Adjust color calibration, 3- / 8-channel RGB matrix, Infinite Color Engine, gamma, brightness, saturation, smoothing, blackbar detection, and effects inside Gaming Mode.
- **Centered Calibration Modal:** Opens Settings in the center of the screen so the edges of your game stay visible while calibrating.
- **Global, Per-Game & Auto-Matched Desktop Profiles:** Keep a baseline **Global** profile, create explicit **Custom Game Profiles** per game, or build named presets and **Auto-Activation Rules** (matching Steam App IDs, Linux/Proton `.exe` processes, playing MPRIS2 media players, and focused X11 windows) with quick pinning from the Tray or Web UI.
- **Exclude Steam Overlay:** Filters capture to the active game window by default so the Steam Menu and Quick Access Menu don't flash your LEDs.
- **Desktop Mode Capture (`HyperLED-root.zip`):** Switches to zero-copy DRM/KMS capture (with EDID monitor selection and hardware rotation/cropping) in Desktop Mode without screen-sharing prompts, and returns to Gamescope in Gaming Mode.
- **Zero-Copy Native Bridge:** Downscales frames on the GPU via PipeWire, DRM/KMS, DMA-BUF, and GLES2, streaming over a private UNIX socket or TCP/IP FlatBuffers.
- **Broad App Compatibility:** Tested with Steam games, DeckTube, RetroArch, Dolphin, Cemu, and other Gamescope apps.

---

## Screenshots

| Quick Access Menu (QAM) | Centered Calibration & Global Profile |
| :---: | :---: |
| ![Quick Access Menu](docs/assets/screenshots/qam-panel.jpg)<br>*HyperHDR and Gamescope Capture toggles with live status dots, private FlatBuffers socket status, Autostart controls, and Settings launcher* | ![Centered Calibration & Global Profile](docs/assets/screenshots/centered-calibration.jpg)<br>*4-tab centered Settings modal with live `HDR`/`SDR` signal, active profile, CPU telemetry bar, Global Profile controls, and Target FPS* |

| LED Hardware & 2-Click RGB Wizard | 2D LED Perimeter Layout & Live Colors |
| :---: | :---: |
| ![LED Hardware Controller Setup](docs/assets/screenshots/led-hardware-controller.jpg)<br>*Top one-click Save button, physical controller selection, LAN/USB device discovery, Blink / Identify LEDs, and 2-click RGB byte-order wizard* | ![2D LED Perimeter Layout](docs/assets/screenshots/led-hardware-layout.jpg)<br>*2D perimeter layout editor streaming live LED strip colors onto the SVG preview framed by Top, Bottom, Left, and Right `-`/`+` edge count steppers* |

| Full-Screen Controller LED Picker | Full-Screen LED Picker — Live Streamed Video |
| :---: | :---: |
| ![Full-Screen Controller LED Picker](docs/assets/screenshots/led-picker-fullscreen.jpg)<br>*Edge-to-edge gamepad LED picker (`D-pad` spatial move, `L1`/`R1` wiring step, `A` physical LED blink, `X` live LEDs, `Y` live video, hold `B` 5s to exit)* | ![Full-Screen LED Picker Live Streamed Video](docs/assets/screenshots/led-picker-live-video.jpg)<br>*Live captured video (`Y`) and live LED colors (`X`) streaming inside the 2D LED perimeter with a compact bottom HUD pill* |

| Desktop Mode System Tray Menu (`StatusNotifierItem`) |
| :---: |
| ![Desktop Mode System Tray Menu](docs/assets/screenshots/desktop-tray-menu.jpg)<br>*Zero-dependency KDE Plasma / Linux Desktop system tray icon with live status, HyperHDR & capture toggles, Profile submenu, EDID Monitor selector, and 1-click Local Web UI launcher* |

| Local Web UI — LED Hardware & Layout (`:8095`) | Local Web UI — Profiles & Auto-Activation Rules |
| :---: | :---: |
| ![Local Web UI](docs/assets/screenshots/local-webui.jpg)<br>*Unified React Web UI (`@hyperled/ui`) with live 2D LED perimeter, controller discovery, Blink/Identify, and 2-click RGB Wizard* | ![Local Web UI Profiles and Auto-Activation Rules](docs/assets/screenshots/local-webui-profiles.jpg)<br>*Auto/Pin profile bar, Copy From Profile, Background Effect, 8-row RGB Calibration Matrix, Smoothing, Blackbar Detection, and Auto-Activation Rules* |

| Local Web UI — Phone / Tablet QR Pairing | Local Web UI — Plugin Settings, Remote Pairing & Diagnostics |
| :---: | :---: |
| ![Local Web UI Phone QR Pairing](docs/assets/screenshots/local-webui-qr.jpg)<br>*Zero-dependency ISO 18004 QR code + 6-digit fallback PIN for 1-scan phone/tablet access over Wi-Fi* | ![Local Web UI Settings and Diagnostics](docs/assets/screenshots/local-webui-settings.jpg)<br>*Capture/HDR/LAN toggles, Startup Effect, HyperLED-to-HyperLED Remote PIN Pairing, and 1-click Backup/Restore & Redacted Debug Bundle export* |

| Per-Game Profile | Load & Apply Saved Profile |
| :---: | :---: |
| ![Per-Game Profile](docs/assets/screenshots/per-game-profile.jpg)<br>*Custom Game Profile tab showing the running game title, profile import, per-game Off switch, HDR override toggle, and Target FPS* | ![Load & Apply Saved Profile](docs/assets/screenshots/load-saved-profile.jpg)<br>*Searchable profile picker to copy settings from Global or any saved game* |

| 3- / 8-Channel RGB Color Calibration Matrix | Smoothing |
| :---: | :---: |
| ![RGB Color Calibration Matrix](docs/assets/screenshots/color-calibration-matrix.jpg)<br>*Dynamic RGB calibration matrix (3-channel when Infinite Color Engine is off; 8-channel `Red`, `Green`, `Blue`, `Cyan`, `Magenta`, `Yellow`, `White`, `Black` when on) with live auto-save* | ![Smoothing](docs/assets/screenshots/smoothing.jpg)<br>*Interpolator type, time/Hz, stiffness/damping, Anti-Flickering Filter, and Continuous Output* |

| Blackbar Detection | Background Effect |
| :---: | :---: |
| ![Blackbar Detection](docs/assets/screenshots/blackbar-detection.jpg)<br>*Detection mode, luminance threshold, border lock frames, timeout, and edge blur removal* | ![Background Effect](docs/assets/screenshots/effects.jpg)<br>*Per-profile Background Effect / solid color fallback controls (automatically pausing the capture bridge while active)* |

| Settings & Capture Preferences | HDR, Startup Effect & Desktop Mode Setup |
| :---: | :---: |
| ![Settings & Capture Preferences](docs/assets/screenshots/settings-tab.jpg)<br>*Capture Preferences including Exclude Steam Overlay, Desktop Mode Capture & Monitor (`HyperLED-root.zip`), Always Send Bridge Data, and Capture Resolution* | ![HDR, Startup Effect & Desktop Mode Setup](docs/assets/screenshots/settings-hdr-web.jpg)<br>*Automatic HDR & per-game HDR override toggles, Startup Effect, and Desktop Mode Tray Icon / Local Web Setup controls* |

---

## Features

### HyperHDR LED Controls

Adjust everyday HyperHDR settings directly in the plugin UI. Sliders and color controls **save and apply live after 2 seconds** over JSON-RPC (and flush immediately when switching tabs or closing the modal), while discrete switches such as **Enable Background Effect**, **Enable Startup Effect**, and **Target FPS** presets apply immediately:

<details>
<summary><strong>View all exposed HyperHDR LED and effect settings</strong></summary>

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

Under the **LED Hardware** tab (and in the Local Web UI):

- **18 Supported Physical Controller Drivers:**
  - **Network / UDP:** WLED (`wled`), DDP (`ddp`), Hyperk (`hyperk`), UDP Raw (`udpraw`), TPM2.net (`tpm2net`), E1.31 / sACN (`udpe131`), Art-Net (`udpartnet`), Nanoleaf (`nanoleaf`), Cololight (`cololight`), FadeCandy (`fadecandy`), and AtmoOrb (`atmoorb`).
  - **USB Serial:** Adalight (`adalight`, including **HyperHDR AWA Protocol Integrity** Fletcher checksums for `HyperSerialESP32` / `HyperSerialPico`), Skydimo (`skydimo`), TPM2 (`tpm2`), Karatelight (`karate`), AtmoLight (`atmo`), DMX (`dmx`), and SEDU-Board (`sedu`).
- **Auto-Discovery & Pre-Save Blink / Identify:** Scan your LAN or USB bus with **Scan for `<TYPE>` Devices** and test connectivity with **Blink / Identify LEDs** (supports direct LAN/UDP probing for WLED, DDP, Hyperk, and UDP Raw even before saving or while HyperHDR is stopped, automatically restoring WLED's prior power/live state).
- **2-Click RGB Byte-Order Wizard:** Sends two live primary test colors to your strip and resolves the exact channel byte order (`RGB`, `GRB`, `BGR`, `RBG`, `GBR`, `BRG`) in two clicks.
- **2D Perimeter Layout, Live Colors & Live Streamed Video:** Configure Top, Bottom, Left, and Right LED counts with surrounding `-`/`+` edge steppers (which highlight the active edge on the diagram), bottom stand gap, start corner, `CW`/`CCW` strip direction, fine start offset (`-50` to `+50`), corner zones, and horizontal/vertical sampling depth (`2–30%`). Toggle **Show Live LED Colors** to stream real-time HyperHDR LED output onto the 2D SVG diagram, toggle **Show Live Streamed Video** (in the Local Web UI or via **`Y`** inside the **Full-Screen LED Picker**) to view the captured video feed directly inside the perimeter, run **Highlight Physical LED #1 & Direction**, or tap/click any LED zone to blink that single physical LED.
- **Live Apply & Offline Staging:** Click **Save LED Hardware & `<N>`-LED Layout** at the top of the tab to apply live over JSON-RPC without restarting HyperHDR (or stage directly to HyperHDR's SQLite database when the daemon is stopped).

### Desktop Mode System Tray & Local Web UI

- **Desktop System Tray Menu (`tray_helper.py`):** Displays a live `StatusNotifierItem` icon and summary in Desktop Mode (KDE Plasma and other SNI-compatible Linux desktops) with quick actions to **Start / Stop HyperHDR**, **Start / Pause Screen Capture**, switch profiles via the **Profile** radio submenu, pick a display output (labeled with autodetected EDID monitor names) via the **Monitor** submenu, open Web Setup, or open the **Phone / Mobile QR Code**.
- **Authenticated Local Web UI (`127.0.0.1:8095`):** Exposes all three configuration views (**LED Hardware & Layout** with live LED colors and live streamed video preview, **Profiles & Calibration**—with named presets, **Auto-Activation Rules**, **Quick-Add from Currently Running Apps**, and **Pin Selected / Return to Auto**—and **Plugin Settings**, including **Automatic Desktop Profile Switching**) over loopback HTTP + SSE, protected by single-use launch tickets, `HttpOnly; SameSite=Strict` session cookies, strict `Host`/`Origin` validation, and a 6-digit local fallback PIN (`$XDG_RUNTIME_DIR/hyperled/webui-pin.txt`).
- **Standalone Desktop Fallback:** Syncs an XDG autostart helper (`~/.config/autostart/hyperled-tray.desktop`) when enabled so the tray and Web UI remain available in Desktop Mode even if Decky Loader is not running, automatically yielding when Decky Loader starts.

### Centered Calibration

Decky's side Quick Access Menu covers the screen edges that ambilight samples. Clicking **Settings** in the QAM closes the side menu and opens a **centered 4-tab Settings window** (**Global profile**, **Custom Game Profile**, **LED Hardware**, **Settings**), keeping the screen perimeter visible while you tune calibration, smoothing, and blackbar detection in real time.

### Profiles

- **Global Profile (`default`):** Active in the Steam UI and any game without a custom profile. Restored automatically when you exit a game that uses a custom profile.
- **Custom Game Profile:** Open the **Custom Game Profile** tab while a game is running and click **Create Profile** to override color, smoothing, blackbar detection, background effect, capture resolution, HDR tone-mapping, or turn LEDs **Off** for that game. Saved by Steam App ID and applied automatically on launch; delete anytime to revert to Global.
- **Profile Import:** Click **Load & Apply Saved Profile** in either profile tab to search by name or App ID and copy settings from Global or any saved game.
- **Desktop Auto-Activation & Named Presets:** In the Local Web UI's **Profiles & Calibration** tab, create named profiles (e.g., `Cinema`, `Night`) as manual presets or attach **Auto-Activation Rules** matching Steam App IDs, running Linux/Proton `.exe` executables, playing MPRIS2 media players (e.g., `mpv`, `vlc`, `kodi`), or focused X11 window classes (`WM_CLASS`)—with a **Quick-Add from Currently Running Apps** scanner and **Pin Selected / Return to Auto** overrides.

### HDR Detection & Tone-Mapping

Under the **Settings** tab → **HDR**:

- **Automatic HDR detection & tone mapping** *(default: on)*: Negotiates 10-bit PQ/HLG capture in `hyperled-bridge` (reading DRM/KMS `HDR_OUTPUT_METADATA`, PipeWire `colorTransfer`, and Gamescope XWayland HDR feedback atoms so SDR games never false-trigger HDR) and automatically toggles HyperHDR's live 3D LUT tone-mapping for **Global profile** and any game without a custom override (falling back to GPU GLES2 shader tone-mapping if streaming to an unpatched remote HyperHDR server).
- **Enable per-game HDR override** *(default: off)*: Shows a manual **HDR** toggle inside **Custom Game Profile** (enabled while receiving an active HDR signal) so individual games can force HDR-to-SDR tone-mapping on or off independently of Automatic HDR.

### Capture Preferences

Under the **Settings** tab → **Capture Preferences**:

- **Exclude Steam Overlay** *(default: on)*: Binds capture to the active game's Steam App ID (`SPA_FORMAT_VIDEO_gamescope_focus_appid`) so Steam menus, notifications, and the QAM don't affect LEDs. Disable to capture the full Gamescope composite (`focus_appid = 0`).
- **Desktop Mode Capture** *(`HyperLED-root.zip` only in Decky UI, default: on)*: Switches to zero-copy DRM/KMS capture (with **Desktop Mode Monitor** selection—`Auto (Prefer External)`, `External Display`, `Internal Display` on devices with a built-in screen, or a specific DRM connector with EDID model detection—plus hardware plane rotation/reflection, CRTC viewport cropping, and X11 fallback) when Gamescope exits for Desktop Mode, and back to Gamescope in Gaming Mode. When disabled, the bridge disconnects in Desktop Mode so HyperHDR turns off the LEDs instead of freezing on the last frame.
- **Always Send Bridge Data** *(default: off)*: Keep `hyperled-bridge` streaming frames even when the active profile is set to **Off**.
- **Enable per profile capture resolution** *(default: off)*: Configure capture downscale width and height separately inside **Global profile** and individual **Custom Game Profiles** instead of globally.

### Target FPS & Resolution

Set **Target FPS** (`5`, `10`, `20`, `30`, `60`, or **Custom** `2–240`; default `30`) in the **Global profile** or **Custom Game Profile** tab, and set **Capture Resolution** (default `128×72`) under the **Settings** tab → **Capture Preferences** (or per profile when **Enable per profile capture resolution** is enabled).

- **Rate limiting & deduplication:** `hyperled-bridge` enforces a minimum frame interval (`1 / Target FPS`), skips excess PipeWire frames before GPU readback, and deduplicates identical static frames over TCP while preserving 1 Hz keepalives.
- **Recommended range (20–30 FPS):** Lower capture rates reduce GPU/CPU load and preserve battery life, while HyperHDR **Smoothing** still interpolates LED output at 50 Hz+.
- **Target FPS above game framerate:** The bridge never duplicates frames—Gamescope only delivers frames as fast as the game renders (plus a 1 Hz idle keepalive). Setting Target FPS above the game framerate adds no visual benefit and only risks extra wakeups from overlay updates.

### Integrated HyperHDR & Standalone Mode

- **Bundled Headless HyperHDR (Decky Plugin):** Release zips bundle a custom-patched **100% headless HyperHDR v22.0.0.0** AppImage (`bin/HyperHDR-custom.AppImage`, built against Debian 12 `bookworm` in [`wholee/HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr) and pinned via `artifacts.lock.json` in each platform repo; see [Headless HyperHDR Build Patches](docs/hyperhdr-patches.md)) with zero LAN listeners (`WebServer` `:8090`/`:8092`, `SSDP` `:1900`, and TCP `:19400` disabled by default), ephemeral-secret loopback RPC (`127.0.0.1:19444`), a private `0700` FlatBuffers UNIX socket, live HDR 3D LUT tone mapping, and a pre-generated 3D LUT.
- **Remote HyperLED-to-HyperLED PIN Pairing:** Pair a capture client (e.g. Steam Deck or Gaming PC) with a remote HyperLED host (e.g. HTPC, Batocera, or Raspberry Pi) using a 6-digit PIN so per-game profiles forward over LAN automatically.
- **Standalone & Remote Installs:** Prebuilt `x86_64` and `aarch64` binaries are published on [`wholee/HyperLED-bridge`](https://github.com/wholee/HyperLED-bridge) and [`wholee/HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr), with shared LED layout, wizard, and Web UI components in [`wholee/HyperLED-core`](https://github.com/wholee/HyperLED-core). See [Standalone SteamOS & Linux Install Instructions](docs/extras/manual-install-instructions.md) and [`hyperled-bridge` CLI Switches, Socket Protocol & Build Flags](docs/hyperled-bridge-cli-and-sockets.md).

### Other Features

- **Unified Header Telemetry & Notification Bar:** Displays live **`HDR` / `SDR`** signal detection, the active profile (with smooth marquee scrolling on long game titles in both the status bar and tab header), real-time + 30s average CPU usage (with active green / paused amber status dots) for **HyperHDR** and **Bridge**, and auto-scrolling status notifications.
- **Form-Factor Aware UI (`Disable when undocked`):** Stops HyperHDR and `hyperled-bridge` when no external display is connected and restarts them when docked; automatically hides handheld-only options (`Disable when undocked` and `Internal Display`) on desktop/console hardware without a built-in panel.
- **Debug Logging & Built-in Updater:** Optional verbose **Debug Logging** toggle, monthly automatic GitHub Release checks (with toast reminders throttled to detection and every third boot), and one-click updates with a Decky Loader restart prompt.

---

## How It Works

```text
┌────────────────── SteamOS & Linux (Gaming & Desktop Mode) ────────────────────┐
│                                                                               │
│  Gaming Mode: Gamescope (PipeWire 8/10-bit — composite or focus_appid game)   │
│  Desktop Mode: Direct DRM/KMS scanout FB (DMA-BUF; legacy X11 fallback)       │
│     │                                                                         │
│     ▼                                                                         │
│  hyperled-bridge (Native C / PipeWire + DRM/KMS + EGL / GLES2)                │
│     │  1. Rate-limits to Target FPS & tracks HDR/SDR transfer metadata        │
│     │  2. Zero-copy GPU downscale to 128×72 RGB24 (~27 KB/frame)              │
│     │  3. Sends FlatBuffers Register + Image packets (with TCP frame dedup)   │
│     │                                                                         │
│     └──► Private UNIX Socket ($XDG_RUNTIME_DIR/hyperled/hyperhdr-flatbuf.sock) │
│             └──► Bundled Headless HyperHDR (zero LAN ports)                   │
│                                                                               │
│  HyperLED Python Backend (main.py)                                            │
│     ├──► Loopback JSON-RPC (127.0.0.1:19444 + HYPERLED_RPC_SECRET)            │
│     │       └──► LED Hardware Wizard, 2D Layout, Profiles, Live HDR LUT       │
│     └──► Local Web UI (:8095 + Phone QR) + Desktop System Tray (tray_helper)  │
└───────────────────────────────────────────────────────────────────────────────┘
```

---

## Installation

### Prerequisites

- **SteamOS** or another Linux distribution running Gamescope (such as **Bazzite** or **CachyOS**) with **[Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader)** — or any systemd Linux desktop via the [standalone install guide](docs/extras/manual-install-instructions.md)
- A supported LED strip/panel controller (e.g., WLED, Adalight/USB serial, DDP, Hyperk, Arduino, ESP32, RP2040, Skydimo, Nanoleaf)

### Install

1. Download a release zip from [**Unified HyperLED Releases**](https://github.com/wholee/HyperLED/releases) or [**`wholee/HyperLED-decky` Releases**](https://github.com/wholee/HyperLED-decky/releases):
   - **`HyperLED.zip`** — Unprivileged Decky plugin for Gaming Mode capture (also contains binaries for [standalone installs](docs/extras/manual-install-instructions.md)).
   - **`HyperLED-root.zip`** — Applies `cap_sys_admin+ep` to `hyperled-bridge` to enable **Desktop Mode Capture** (both HyperHDR and the bridge still drop privileges and run as your regular desktop user, e.g. `deck` on SteamOS).
2. Install via **Decky Loader → Settings → Developer → Install Plugin from ZIP**, or extract into `~/homebrew/plugins/HyperLED`.
3. Restart Decky Loader (or reboot) and open **HyperLED** from the Quick Access Menu.

---

## First-Time Setup

1. Open **Quick Access Menu → HyperLED** and turn on **HyperHDR** and **Gamescope Capture**.
2. Enable **Autostart HyperHDR** and **Autostart Gamescope Capture** to start on boot.
3. Open **HyperLED → Settings → LED Hardware** (or click the **HyperLED** system tray icon in Desktop Mode) to configure your LED controller and 2D screen perimeter layout.

### Configure Your LEDs (Gaming Mode or Desktop Mode Tray)

While HyperHDR is set to the default `Debug / File Output (Disabled Hardware)` controller, the Settings header displays: `Please configure your LED controller in the LED Hardware tab.`

- **In Gaming Mode (Gamepad):**
  1. Open **HyperLED → Settings → LED Hardware**.
  2. Select your **Controller Type** (e.g., WLED, Adalight/USB Serial, DDP, Hyperk, Skydimo, Nanoleaf), select **Scan for `<TYPE>` Devices** to auto-discover hardware (or enter the IP / serial port), use **Blink / Identify LEDs** to confirm communication, and optionally run the **2-Click RGB Byte-Order Wizard**.
  3. Set your Top, Bottom, Left, and Right LED counts, stand gap, start corner, and strip direction while checking the **2D SVG Perimeter Preview** (use **Highlight Physical LED #1 & Direction** or **Show Live LED Colors** to verify physical wiring).
     - Select **Full-Screen LED Picker** to verify individual LEDs with a gamepad: move with the **D-pad**, step along the wiring order with **L1 / R1**, press **A** to blink the selected physical LED, press **X** to turn on live LEDs, press **Y** to see the entire video as it is being streamed (switching to a compact bottom HUD pill), and **hold B for 5 seconds** to exit (or tap **✕ Close** on a touchscreen).
  4. Select **Save LED Hardware & `<N>`-LED Layout** at the top of the tab to apply live without restarting HyperHDR.
- **In Desktop Mode (System Tray & Browser):**
  - Click the **HyperLED** icon in the system tray and choose **LED Hardware & Layout Setup...** (or click **Open Web Setup** under **HyperLED → Settings → Settings tab → Desktop Mode & Web Setup**).
  - You can toggle **Desktop Mode Tray Icon** on or off anytime under **Settings tab → Desktop Mode & Web Setup** (enabled by default; also works as a standalone Desktop Mode fallback if Decky Loader is unavailable).
  - The 2D perimeter diagram in the Web UI includes **Show Live LED Colors** and **Show Live Streamed Video** buttons and is keyboard and gamepad friendly: focus it and press **Enter / A** to pick an LED, use the **arrow keys / D-pad** to move, **PageUp / PageDown / L1 / R1** to step, and **Esc / B** to finish.

---

## FAQ

<details>
<summary><strong>My Steam notifications or Quick Access Menu make my LEDs flash.</strong></summary>

Verify **Exclude Steam Overlay** is enabled under **HyperLED → Settings → Settings tab → Capture Preferences** (on by default).

</details>

<details>
<summary><strong>Does HyperLED work in Desktop Mode?</strong></summary>

Yes, with **`HyperLED-root.zip`**. On the standard `HyperLED.zip` build, you can also enable it manually by running `sudo setcap cap_sys_admin+ep ~/homebrew/plugins/HyperLED/bin/hyperled-bridge` and restarting Decky Loader (must be re-run after plugin updates; the Decky Gaming Mode Settings tab hides the toggle on non-root zip installs, though the Desktop Mode system tray **Monitor** menu and Local Web UI at `127.0.0.1:8095` still expose Desktop Mode Capture and monitor selection).

</details>

<details>
<summary><strong>Will SteamOS updates break or wipe HyperLED?</strong></summary>

No. HyperLED runs as a Decky plugin (or standalone user services under `~/.local/share/hyperled-app`) without modifying SteamOS system files, so OS updates leave it intact.

</details>

<details>
<summary><strong>Why aren't my LEDs lighting up after installing HyperLED?</strong></summary>

Confirm you configured and saved your physical controller in the **LED Hardware** tab (or via the Desktop Mode system tray Web UI), **Gamescope Capture** is on, the active profile isn't set to **Off**, and **Disable when undocked** isn't pausing services in handheld mode.

</details>

<details>
<summary><strong>Why are Global Profile settings locked while a game is running?</strong></summary>

When the active game has a **Custom Game Profile**, Global profile edits are locked to prevent changing the wrong profile. Edit the **Custom Game Profile** tab, exit the game, or delete the custom profile to edit Global.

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
- [HyperHDR](https://github.com/awawa-dev/HyperHDR)

Also powered by:

- Gemini AI
- Coffee
- Insomnia
- Stubbornness

---

## License

HyperLED uses the **MIT License** (and keeps the original `decky-plugin-template` BSD 3-Clause notice as required by Decky Plugin Store guidelines). See [LICENSE](LICENSE) for details.

### Third-Party Licenses

HyperLED includes a custom-patched headless build (`HyperHDR-custom.AppImage` / `HyperHDR-custom/AppRun`) built from upstream [HyperHDR](https://github.com/awawa-dev/HyperHDR) tag [`v22.0.0.0`](https://github.com/awawa-dev/HyperHDR/tree/v22.0.0.0) (MIT License; see [LICENSE-HyperHDR](LICENSE-HyperHDR)), native capture binaries (`hyperled-bridge` and `hyperled-bridge-kms`) from [`wholee/HyperLED-bridge`](https://github.com/wholee/HyperLED-bridge), and shared core packages from [`wholee/HyperLED-core`](https://github.com/wholee/HyperLED-core), all pinned by SHA-256 in each platform repository's `artifacts.lock.json`.

- **Corresponding Source & Patches:** All modifications applied to `HyperHDR` `v22.0.0.0` and its reproducible Debian 12 (`bookworm`, `glibc 2.36`) build recipe are maintained in [`wholee/HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr) (summarized in [docs/hyperhdr-patches.md](docs/hyperhdr-patches.md)). Upstream HyperHDR also bundles third-party components listed in `3RD_PARTY_LICENSES-HyperHDR` (including `fast-hdr` under GPLv3).
- **Packaged Licenses:** In release builds, `LICENSE-HyperHDR` and `3RD_PARTY_LICENSES-HyperHDR` are packaged in `bin/`, and the AppImage includes HyperHDR's `LICENSE` and `3RD_PARTY_LICENSES` under `usr/share/licenses/hyperhdr/` along with the license files and package manifest (`PACKAGES.txt`) for bundled Debian 12 shared libraries (`Qt6`, `glib2`, `systemd`, etc.) under `usr/share/licenses/system/`.
- **Frontend Libraries:** The Decky frontend uses `@decky/api` and `@decky/ui` (LGPL-2.1), `@decky/rollup` (BSD-3-Clause), `react-icons` (MIT), and `tslib` (0BSD).

Report issues with this bundled HyperHDR build to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), not to upstream HyperHDR.
