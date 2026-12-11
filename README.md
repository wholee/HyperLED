<div align="center">

<img src="docs/assets/banner.png" alt="HyperLED Banner" width="760" />

# HyperLED

**Zero-copy Gamescope ambilight capture and full HyperHDR LED control inside SteamOS Gaming Mode, with no GStreamer or SteamOS modifications required.**

A [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) plugin with a native PipeWire and EGL capture bridge (`hyperled-bridge`) and an embedded [HyperHDR](https://github.com/awawa-dev/HyperHDR) daemon.

[![Version](https://img.shields.io/github/package-json/v/wholee/HyperLED?style=flat-square&label=version&color=blue)](https://github.com/wholee/HyperLED/releases)
[![License](https://img.shields.io/badge/license-MIT-green.svg?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-SteamOS%20%7C%20CachyOS%20%7C%20Bazzite%20%7C%20Linux-1a9fff.svg?style=flat-square)](docs/other-os-guide.md)
[![HyperHDR](https://img.shields.io/badge/HyperHDR-v22.0.0.0-purple.svg?style=flat-square)](https://github.com/awawa-dev/HyperHDR)

[Features](#features) • [Screenshots](#screenshots) • [How It Works](#how-it-works) • [Installation](#installation) • [First-Time Setup](#first-time-setup) • [FAQ](#faq)

<br />

[![Support my coffee addiction at KO-FI](https://img.shields.io/badge/Support%20my%20coffee%20addiction%20at%20KO--FI-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/wholee)

</div>

---

> [!IMPORTANT]
> Report issues with HyperLED or its bundled HyperHDR builds to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), **not** to upstream HyperHDR.

> [!TIP]
> **Running on CachyOS, Bazzite, or without Decky Loader?** See the [Other OS & Standalone Desktop Guide](docs/other-os-guide.md) (all-in-one `HyperLED-desktop.tar.gz` with Local Web UI + system tray, or AUR packages) or the [Manual SteamOS Systemd Instructions](docs/extras/manual-install-instructions.md).

## Highlights

- **Self-Contained & OS-Safe:** Runs as a Decky plugin with a native C capture bridge (`hyperled-bridge`)—no GStreamer, `steamos-readonly disable`, or OS file changes.
- **In-Game LED Controls:** Adjust color calibration, 8-channel RGB matrix, Infinite Color Engine, gamma, brightness, saturation, smoothing, blackbar detection, and effects inside Gaming Mode.
- **Centered Calibration Modal:** Opens Settings in the center of the screen so the edges of your game stay visible while calibrating.
- **Global & Per-Game Profiles:** Keep a baseline **Global** profile, override any game with a **Custom Game Profile**, or copy settings from saved profiles.
- **Exclude Steam Overlay:** Filters capture to the active game window by default so the Steam Menu and Quick Access Menu don't flash your LEDs.
- **Desktop Mode Capture (`HyperLED-root.zip`):** Switches to zero-copy DRM/KMS capture in Desktop Mode without screen-sharing prompts, supports multi-GPU & multi-monitor selection, and returns to Gamescope in Gaming Mode.
- **Local Web UI & Standalone Desktop Mode:** Built-in Local Web UI at `http://127.0.0.1:8095` (with an embedded, reverse-proxied HyperHDR **LED Hardware** tab and optional LAN/phone access), plus a standalone desktop bundle (`HyperLED-desktop.tar.gz`) and D-Bus system tray icon for CachyOS, Bazzite, and standard Linux.
- **Zero-Copy Native Bridge:** Downscales frames on the GPU via PipeWire, DRM/KMS, DMA-BUF, and GLES2 (including `EGL_PLATFORM_DEVICE_EXT` fallback for headless NVIDIA), streaming over a local UNIX socket or TCP/IP FlatBuffers.
- **Broad App Compatibility:** Tested with Steam games, DeckTube, RetroArch, Dolphin, Cemu, and other Gamescope apps.

---

## Screenshots

| Quick Access Menu (QAM) | Centered Calibration & Global Profile |
| :---: | :---: |
| ![Quick Access Menu](docs/assets/screenshots/qam-panel.jpg)<br>*HyperHDR and Gamescope Capture toggles with live status dots, Autostart, Disable when undocked, and Settings* | ![Centered Calibration & Global Profile](docs/assets/screenshots/centered-calibration.jpg)<br>*Centered Settings modal with live CPU monitor, Global Profile controls, and Target FPS* |

| Per-Game Profile | Load & Apply Saved Profile |
| :---: | :---: |
| ![Per-Game Profile](docs/assets/screenshots/per-game-profile.jpg)<br>*Custom Game Profile tab with per-game Off switch, Background Effect, and profile import/delete* | ![Load & Apply Saved Profile](docs/assets/screenshots/load-saved-profile.jpg)<br>*Searchable profile picker to copy settings from Global or any saved game* |

| 8-Channel RGB Color Calibration Matrix | Smoothing |
| :---: | :---: |
| ![8-Channel RGB Color Calibration Matrix](docs/assets/screenshots/color-calibration-matrix.jpg)<br>*8-channel RGB calibration matrix (`Red`, `Green`, `Blue`, `Cyan`, `Magenta`, `Yellow`, `White`, `Black`) with live auto-save* | ![Smoothing](docs/assets/screenshots/smoothing.jpg)<br>*Interpolator type, time/Hz, stiffness/damping, Anti-Flickering Filter, and Continuous Output* |

| Blackbar Detection | Effects |
| :---: | :---: |
| ![Blackbar Detection](docs/assets/screenshots/blackbar-detection.jpg)<br>*Detection mode, luminance threshold, border lock frames, timeout, and edge blur removal* | ![Effects](docs/assets/screenshots/effects.jpg)<br>*Per-profile Background Effect and solid color fallback controls* |

| Settings & Capture Preferences | Patched & Normal HyperHDR Build |
| :---: | :---: |
| ![Settings & Capture Preferences](docs/assets/screenshots/settings-tab.jpg)<br>*Exclude Steam Overlay, Capture Resolution, and HyperHDR Build selector* | ![Patched & Normal HyperHDR Build](docs/assets/screenshots/hyperhdr-build-selector.jpg)<br>*Switch between **Integrated (Recommended)** and **Standard (Upstream)** HyperHDR builds* |

| Desktop Mode Capture (Setting) | Desktop Mode Capture (Desktop) |
| :---: | :---: |
| ![Desktop Mode Capture Setting](docs/assets/screenshots/desktop-mode-setting.jpg)<br>*Desktop Mode Capture toggle (`HyperLED-root.zip`)* | ![Desktop Mode Capture](docs/assets/screenshots/desktop-mode.jpg)<br>*Direct DRM/KMS capture running in SteamOS Desktop Mode (`HyperLED-root.zip`)* |

---

## Features

### HyperHDR LED Controls

Adjust everyday HyperHDR settings directly in the plugin UI. Changes **save and apply live after 2 seconds** over JSON-RPC:

<details>
<summary><strong>View all exposed HyperHDR LED and effect settings</strong></summary>

- **Color Calibration**
  - **LED Area Assignment** (`imageToLedMappingType`)
  - **Sparse Processing** (samples fewer pixels to lower CPU load on high-resolution or high-FPS captures)
  - **Infinite Color Engine** (floating-point linear sRGB processing)
  - **Colored Backlight** & **Minimum Backlight Level** (prevents sudden LED turn-on from black in dark scenes)
  - **Temperature** (`Disabled`, `Cold`, `Neutral`, `Warm`, `Custom` RGB multipliers)
  - **8-Channel RGB Calibration Matrix** (`Red`, `Green`, `Blue`, `Cyan`, `Magenta`, `Yellow`, `White`, `Black`)
  - **Scale Color**, **User Gamma**, **Brightness / Luminance**, **Saturation**, and **Limit Power Output**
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

### Centered Calibration

Decky's side Quick Access Menu covers the screen edges that ambilight samples. HyperLED closes the side menu and opens a **centered floating Settings window**, keeping the screen perimeter visible while you tune calibration, smoothing, and blackbar detection in real time.

### Profiles

- **Global Profile (`default`):** Active in the Steam UI and any game without a custom profile. Restored when you exit a game that uses a custom profile.
- **Custom Game Profile:** Open **Settings → Custom Game Profile** while a game is running to override color, smoothing, blackbar detection, background effect, or turn LEDs **Off** for that game. Saved by Steam App ID and applied on launch; delete anytime to revert to Global.
- **Profile Import:** Click **Load & Apply Saved Profile** in either profile tab to search by name or App ID and copy settings from Global or any saved game.

### Capture Preferences

Under **Settings → Settings → Capture Preferences**:

- **Exclude Steam Overlay** *(default: on)*: Binds capture to the active game's Steam App ID (`SPA_FORMAT_VIDEO_gamescope_focus_appid`) so Steam menus, notifications, and the QAM don't affect LEDs. Disable to capture the full Gamescope composite (`focus_appid = 0`).
- **Desktop Mode Capture** *(`HyperLED-root.zip` only, default: on)*: Switches to zero-copy DRM/KMS capture (with X11 fallback) when Gamescope exits for Desktop Mode, and back to Gamescope in Gaming Mode. When disabled, the bridge disconnects in Desktop Mode so HyperHDR turns off the LEDs instead of freezing on the last frame.

### Target FPS & Resolution

Set **Target FPS** per profile (`5`, `10`, `20`, `30`, `60`, or **Custom** `2–240`; default `30`) and capture downscale resolution (default `128×72`) under **Settings → Settings → Capture Preferences**.

- **Rate limiting:** `hyperled-bridge` enforces a minimum frame interval (`1 / Target FPS`) and skips excess PipeWire frames before GPU readback or FlatBuffers transfer.
- **Recommended range (20–30 FPS):** Lower capture rates reduce GPU/CPU load and preserve battery life, while HyperHDR **Smoothing** still interpolates LED output at 50 Hz+.
- **Target FPS above game framerate:** The bridge never duplicates frames—Gamescope only delivers frames as fast as the game renders (plus a 1 Hz idle keepalive). Setting Target FPS above the game framerate adds no visual benefit and only risks extra wakeups from overlay updates.

### HyperHDR Builds & Standalone Mode

- **Bundled HyperHDR (Decky Plugin):** Both release zips bundle two **HyperHDR v22.0.0.0** AppImages, switchable under **Settings → Settings → HyperHDR → HyperHDR Build**:
  - **`Integrated (Recommended)` (`bin/HyperHDR-custom.AppImage`, default):** Custom-patched headless build ([`backend/patches/`](backend/patches/), [`backend/Dockerfile`](backend/Dockerfile)) adding live loopback updates, live HDR tone mapping, bundled LUT generation, and a simplified Web UI.
  - **`Standard (Upstream)` (`bin/HyperHDR.AppImage`, unsupported):** Unpatched upstream build with all capture backends and the full Web UI; some changes require a HyperHDR restart.
- **Standalone & Remote Installs:** Use **`HyperLED-desktop.tar.gz`** (all-in-one daemon, `HyperHDR-custom.AppImage`, `hyperled-bridge`, Local Web UI, tray icon, and `install.sh`), **`hyperled-bridge-linux-x86_64.tar.gz`** (bridge-only for remote/existing HyperHDR), or extract `HyperLED/bin/HyperHDR.AppImage` and `HyperLED/bin/hyperled-bridge` from `HyperLED.zip`. See [Other OS & Standalone Desktop Guide](docs/other-os-guide.md) and [Manual SteamOS Install Instructions](docs/extras/manual-install-instructions.md).

### Other Features

- **Live CPU Monitor:** Shows real-time and 30s average CPU usage (with active/paused indicators) for **HyperHDR** and the **Bridge** in the Settings header.
- **Disable When Undocked:** Stops HyperHDR and `hyperled-bridge` when no external display is connected, and restarts them when docked.
- **Built-in Updater:** Checks GitHub Releases monthly, supports one-click updates in Settings, and prompts to restart Decky Loader after updating.

---

## How It Works

```text
┌─────────────────────── SteamOS (Gaming & Desktop Mode) ───────────────────────┐
│                                                                               │
│  Gaming Mode: Gamescope (PipeWire node — composite or focus_appid game-only)  │
│  Desktop Mode: Direct DRM/KMS scanout FB (DMA-BUF; legacy X11 fallback)       │
│     │                                                                         │
│     ▼                                                                         │
│  hyperled-bridge (Native C / PipeWire + DRM/KMS + EGL / GLES2)                │
│     │  1. Rate-limits to Target FPS                                           │
│     │  2. Zero-copy GPU downscale to 128×72 RGB24 (~27 KB/frame)              │
│     │  3. Wraps frame in HyperHDR FlatBuffers packet                          │
│     │                                                                         │
│     └──► UNIX Socket (/tmp/hyperhdr-domain) ──► Bundled HyperHDR              │
│                                                                               │
│  HyperLED Python Backend (main.py)                                            │
│     └──► JSON-RPC (127.0.0.1:19444) ──► Profiles, Calibration,                │
│                                         Smoothing, Effects, On/Off            │
└───────────────────────────────────────────────────────────────────────────────┘
```

---

## Installation

### Prerequisites

- **SteamOS**, **CachyOS**, **Bazzite**, or standard Linux (x86_64)
- **[Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader)** *(optional — only needed for Gaming Mode QAM UI; standalone desktop installs do not require Decky)*
- A **HyperHDR**-supported LED controller (e.g., WLED, USB serial/Adalight, Arduino, RP2040)

### Install

1. Download a release archive from [**Releases**](https://github.com/wholee/HyperLED/releases):
   - **`HyperLED.zip`** — Unprivileged Decky plugin for Gaming Mode capture.
   - **`HyperLED-root.zip`** — Applies `cap_sys_admin+ep` to `hyperled-bridge` to enable silent **Desktop Mode Capture** (both HyperHDR and the bridge drop privileges to the desktop user while preserving supplementary groups).
   - **`HyperLED-desktop.tar.gz`** — Standalone desktop Linux bundle with `install.sh`, Local Web UI (`:8095`), and system tray helper (see [Other OS Guide](docs/other-os-guide.md)).
   - **`hyperled-bridge-linux-x86_64.tar.gz`** — Lightweight capture-bridge-only archive for existing local or remote HyperHDR servers.
2. Install via **Decky Loader → Settings → Developer → Install Plugin from ZIP**, or extract into `~/homebrew/plugins/HyperLED`.
3. Restart Decky Loader (or reboot) and open **HyperLED** from the Quick Access Menu.

---

## First-Time Setup

1. Open **Quick Access Menu → HyperLED** and turn on **HyperHDR** and **Gamescope Capture**.
2. Enable **Autostart HyperHDR** and **Autostart Gamescope Capture** to start on boot.
3. Configure your physical LEDs in the HyperHDR Web UI (below), then tune settings in **HyperLED → Settings**.

### Configure Your LEDs

> [!IMPORTANT]
> **HyperLED does not configure your physical LED hardware.** While HyperHDR is set to the default `Debug / file` controller, the Settings window shows: `Please set up your LED controller in HyperHDR.`
>
> With **HyperHDR** running, open `http://<device-ip>:8090` (or `http://127.0.0.1:8090` locally):
> 1. Go to **LED Hardware**.
> 2. Select your controller (e.g., WLED, Adalight, USB serial), set its IP/device, LED count, and screen layout.
> 3. Click **Save**, then return to HyperLED in Gaming Mode.

---

## FAQ

<details>
<summary><strong>My Steam notifications or Quick Access Menu make my LEDs flash.</strong></summary>

Verify **Exclude Steam Overlay** is enabled under **Settings → Settings → Capture Preferences** (on by default).

</details>

<details>
<summary><strong>Does HyperLED work in Desktop Mode?</strong></summary>

Yes, with **`HyperLED-root.zip`** (or standalone via `HyperLED-desktop.tar.gz`). You can also manage capture, monitors, profiles, and HyperHDR LED hardware in Desktop Mode via the built-in Local Web UI at `http://127.0.0.1:8095`. On the standard `HyperLED.zip` build, you can enable KMS manually by running `sudo setcap cap_sys_admin+ep ~/homebrew/plugins/HyperLED/bin/hyperled-bridge` and restarting Decky Loader (must be re-run after plugin updates; the Settings toggle is only available in `HyperLED-root.zip`).

</details>

<details>
<summary><strong>Will SteamOS updates break or wipe HyperLED?</strong></summary>

No. HyperLED runs as a Decky plugin (or standalone user services under `~/hyperled`) without modifying SteamOS system files, so OS updates leave it intact.

</details>

<details>
<summary><strong>Why aren't my LEDs lighting up after installing HyperLED?</strong></summary>

Confirm you configured your controller under **LED Hardware** in the HyperHDR Web UI (`http://<device-ip>:8090`), **Gamescope Capture** is on, the active profile isn't set to **Off**, and **Disable when undocked** isn't pausing services in handheld mode.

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

HyperLED includes both a custom-patched build (`bin/HyperHDR-custom.AppImage`) and an unpatched build (`bin/HyperHDR.AppImage`) built from upstream [HyperHDR](https://github.com/awawa-dev/HyperHDR) tag [`v22.0.0.0`](https://github.com/awawa-dev/HyperHDR/tree/v22.0.0.0) (MIT License; see [LICENSE-HyperHDR](LICENSE-HyperHDR)).

- **Corresponding Source & Patches:** All modifications applied to `HyperHDR` `v22.0.0.0` are provided in [`backend/patches/`](backend/patches/), and the reproducible build recipe for both AppImages is in [`backend/Dockerfile`](backend/Dockerfile). Upstream HyperHDR also bundles third-party components listed in `3RD_PARTY_LICENSES-HyperHDR` (including `fast-hdr` under GPLv3).
- **Packaged Licenses:** In release builds, `LICENSE-HyperHDR` and `3RD_PARTY_LICENSES-HyperHDR` are packaged in `bin/`, and each AppImage includes HyperHDR's `LICENSE` and `3RD_PARTY_LICENSES` under `usr/share/licenses/hyperhdr/` along with the license files and package manifest (`PACKAGES.txt`) for bundled SteamOS Holo/Arch shared libraries (`Qt6`, `glib2`, `systemd-libs`, etc.) under `usr/share/licenses/system/`.
- **Frontend Libraries:** The Decky frontend uses `@decky/api` and `@decky/ui` (LGPL-2.1), `@decky/rollup` (BSD-3-Clause), `react-icons` (MIT), and `tslib` (0BSD).

Report issues with these bundled HyperHDR builds to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), not to upstream HyperHDR.
