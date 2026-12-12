<div align="center">

<img src="docs/assets/banner.png" alt="HyperLED Banner" width="760" />

# HyperLED

**Zero-copy Gamescope ambilight capture and full HyperHDR LED control inside SteamOS Gaming Mode, with no GStreamer or SteamOS modifications required.**

A [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) plugin with a native PipeWire and EGL capture bridge (`hyperled-bridge`) and an embedded [HyperHDR](https://github.com/awawa-dev/HyperHDR) daemon.

[![Version](https://img.shields.io/github/package-json/v/wholee/HyperLED?style=flat-square&label=version&color=blue)](https://github.com/wholee/HyperLED/releases)
[![License](https://img.shields.io/badge/license-MIT-green.svg?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-SteamOS-1a9fff.svg?style=flat-square)](https://github.com/ValveSoftware/SteamOS)
[![HyperHDR](https://img.shields.io/badge/HyperHDR-v22.0.0.0-purple.svg?style=flat-square)](https://github.com/awawa-dev/HyperHDR)

[Features](#features) • [Screenshots](#screenshots) • [How It Works](#how-it-works) • [Installation](#installation) • [First-Time Setup](#first-time-setup) • [FAQ](#faq)

<br />

[![Support my coffee addiction at KO-FI](https://img.shields.io/badge/Support%20my%20coffee%20addiction%20at%20KO--FI-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/wholee)

</div>

---

> [!IMPORTANT]
> Report issues with HyperLED or its bundled HyperHDR build to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), **not** to upstream HyperHDR.

> [!TIP]
> **Prefer running without Decky Loader?** Follow the [Standalone SteamOS Install Instructions](docs/extras/manual-install-instructions.md) to run HyperHDR and `hyperled-bridge` as systemd user services.

## Highlights

- **Self-Contained & OS-Safe:** Runs as a Decky plugin with a native C capture bridge (`hyperled-bridge`)—no GStreamer, `steamos-readonly disable`, or OS file changes.
- **Automatic 10-bit HDR & Tone-Mapping:** Detects 10-bit PQ/HLG HDR signals across Gamescope and Desktop Mode and toggles HyperHDR's 3D LUT tone-mapping live, with optional per-game overrides.
- **Native LED Hardware & 2D Layout Wizard:** Discover and configure WLED, Adalight/USB Serial, DDP, UDP Raw, Philips Hue, Nanoleaf, Skydimo, TPM2, and 45+ HyperHDR LED drivers, run a 2-click RGB byte-order wizard, and build your 2D screen perimeter layout with a live SVG preview right inside Gaming Mode—no external HyperHDR Web UI needed.
- **SteamOS Desktop Mode Tray Icon & Local Web Setup:** Shows a lightweight `StatusNotifierItem` icon in the KDE Plasma system tray in Desktop Mode (toggleable in Decky Settings) that opens HyperLED's authenticated Local Web UI (`127.0.0.1:8095`) even when Decky Loader is unavailable or only accessible in Big Picture Mode.
- **In-Game LED Controls:** Adjust color calibration, 3- / 8-channel RGB matrix, Infinite Color Engine, gamma, brightness, saturation, smoothing, blackbar detection, and effects inside Gaming Mode.
- **Centered Calibration Modal:** Opens Settings in the center of the screen so the edges of your game stay visible while calibrating.
- **Global & Per-Game Profiles:** Keep a baseline **Global** profile, create explicit **Custom Game Profiles** per game, or copy settings from saved profiles.
- **Exclude Steam Overlay:** Filters capture to the active game window by default so the Steam Menu and Quick Access Menu don't flash your LEDs.
- **Desktop Mode Capture (`HyperLED-root.zip`):** Switches to zero-copy DRM/KMS capture (with multi-monitor selection and hardware rotation/cropping) in Desktop Mode without screen-sharing prompts, and returns to Gamescope in Gaming Mode.
- **Zero-Copy Native Bridge:** Downscales frames on the GPU via PipeWire, DRM/KMS, DMA-BUF, and GLES2, streaming over a local UNIX socket or TCP/IP FlatBuffers.
- **Broad App Compatibility:** Tested with Steam games, DeckTube, RetroArch, Dolphin, Cemu, and other Gamescope apps.

---

## Screenshots

| Quick Access Menu (QAM) | Centered Calibration & Global Profile |
| :---: | :---: |
| ![Quick Access Menu](docs/assets/screenshots/qam-panel.jpg)<br>*HyperHDR and Gamescope Capture toggles with live status dots, Autostart, Disable when undocked, and Settings* | ![Centered Calibration & Global Profile](docs/assets/screenshots/centered-calibration.jpg)<br>*Centered Settings modal with live CPU monitor, Global Profile controls, and Target FPS* |

| Per-Game Profile | Load & Apply Saved Profile |
| :---: | :---: |
| ![Per-Game Profile](docs/assets/screenshots/per-game-profile.jpg)<br>*Custom Game Profile tab with per-game Off switch, Background Effect, and profile import/delete* | ![Load & Apply Saved Profile](docs/assets/screenshots/load-saved-profile.jpg)<br>*Searchable profile picker to copy settings from Global or any saved game* |

| 3- / 8-Channel RGB Color Calibration Matrix | Smoothing |
| :---: | :---: |
| ![RGB Color Calibration Matrix](docs/assets/screenshots/color-calibration-matrix.jpg)<br>*Dynamic RGB calibration matrix (3-channel when Infinite Color Engine is off; 8-channel `Red`, `Green`, `Blue`, `Cyan`, `Magenta`, `Yellow`, `White`, `Black` when on) with live auto-save* | ![Smoothing](docs/assets/screenshots/smoothing.jpg)<br>*Interpolator type, time/Hz, stiffness/damping, Anti-Flickering Filter, and Continuous Output* |

| Blackbar Detection | Effects |
| :---: | :---: |
| ![Blackbar Detection](docs/assets/screenshots/blackbar-detection.jpg)<br>*Detection mode, luminance threshold, border lock frames, timeout, and edge blur removal* | ![Effects](docs/assets/screenshots/effects.jpg)<br>*Per-profile Background Effect and solid color fallback controls* |

| Settings & Capture Preferences |
| :---: |
| ![Settings & Capture Preferences](docs/assets/screenshots/settings-tab.jpg)<br>*Settings tab with Capture Preferences, HDR options, Startup Effect, Logging, and Updates* |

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
  - **3- / 8-Channel RGB Calibration Matrix** (`Red`, `Green`, `Blue` when Infinite Color Engine is off; adds `Cyan`, `Magenta`, `Yellow`, `White`, `Black` when on)
  - **Colored Backlight** & **Minimum Backlight Level (%)** (default `0%`; raises dark-scene floor to prevent sudden LED turn-on from black)
  - **Temperature** (`Disabled`, `Cold`, `Neutral`, `Warm`, `Custom` RGB multipliers)
  - **Scale Color**, **User Gamma**, **Brightness / Luminance**, **Saturation**, and **Limit Power Output (%)**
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

- **Global Profile (`default`):** Active in the Steam UI and any game without a custom profile. Restored automatically when you exit a game that uses a custom profile.
- **Custom Game Profile:** Open **Settings → Custom Game Profile** while a game is running and click **Create Profile** to override color, smoothing, blackbar detection, background effect, capture resolution, HDR tone-mapping, or turn LEDs **Off** for that game. Saved by Steam App ID and applied automatically on launch; delete anytime to revert to Global.
- **Profile Import:** Click **Load & Apply Saved Profile** in either profile tab to search by name or App ID and copy settings from Global or any saved game.

### HDR Detection & Tone-Mapping

Under **Settings → Settings → HDR**:

- **Automatic HDR detection & tone mapping** *(default: on)*: Negotiates 10-bit PQ/HLG capture in `hyperled-bridge` (reading DRM/KMS `HDR_OUTPUT_METADATA`, PipeWire `colorTransfer`, and Gamescope XWayland HDR feedback atoms so SDR games never false-trigger HDR) and automatically toggles HyperHDR's live 3D LUT tone-mapping for **Global profile** and any game without a custom override.
- **Enable per-game HDR override** *(default: off)*: Shows a manual **HDR** toggle inside **Custom Game Profile** (enabled while receiving an active HDR signal) so individual games can force HDR-to-SDR tone-mapping on or off independently of Automatic HDR.

### Capture Preferences

Under **Settings → Settings → Capture Preferences**:

- **Exclude Steam Overlay** *(default: on)*: Binds capture to the active game's Steam App ID (`SPA_FORMAT_VIDEO_gamescope_focus_appid`) so Steam menus, notifications, and the QAM don't affect LEDs. Disable to capture the full Gamescope composite (`focus_appid = 0`).
- **Desktop Mode Capture** *(`HyperLED-root.zip` only, default: on)*: Switches to zero-copy DRM/KMS capture (with **Desktop Mode Monitor** selection—`Auto (Prefer External)`, `External Display`, `Internal Display` on devices with a built-in screen, or a specific DRM connector—plus hardware plane rotation/reflection, CRTC viewport cropping, and X11 fallback) when Gamescope exits for Desktop Mode, and back to Gamescope in Gaming Mode. When disabled, the bridge disconnects in Desktop Mode so HyperHDR turns off the LEDs instead of freezing on the last frame.
- **Enable per profile capture resolution** *(default: off)*: Configure capture downscale width and height separately for Global profile and individual Custom Game Profiles.
- **Always Send Bridge Data** *(default: off)*: Keep `hyperled-bridge` streaming frames even when the active profile is set to **Off**.

### Target FPS & Resolution

Set **Target FPS** (`5`, `10`, `20`, `30`, `60`, or **Custom** `2–240`; default `30`) and capture downscale resolution (default `128×72`) under **Settings → Settings → Capture Preferences** (or per profile when **Enable per profile capture resolution** is on).

- **Rate limiting & deduplication:** `hyperled-bridge` enforces a minimum frame interval (`1 / Target FPS`), skips excess PipeWire frames before GPU readback, and deduplicates identical static frames over TCP while preserving 1 Hz keepalives.
- **Recommended range (20–30 FPS):** Lower capture rates reduce GPU/CPU load and preserve battery life, while HyperHDR **Smoothing** still interpolates LED output at 50 Hz+.
- **Target FPS above game framerate:** The bridge never duplicates frames—Gamescope only delivers frames as fast as the game renders (plus a 1 Hz idle keepalive). Setting Target FPS above the game framerate adds no visual benefit and only risks extra wakeups from overlay updates.

### Integrated HyperHDR & Standalone Mode

- **Bundled Headless HyperHDR (Decky Plugin):** Release zips bundle a custom-patched **100% headless HyperHDR v22.0.0.0** AppImage (`bin/HyperHDR-custom.AppImage`, built against Debian 12 `bookworm` in [`wholee/HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr) and pinned via [`artifacts.lock.json`](artifacts.lock.json); see [Headless HyperHDR Build Patches](docs/hyperhdr-patches.md)) with zero LAN listeners (`WebServer` `:8090`/`:8092`, `SSDP` `:1900`, and TCP `:19400` disabled by default), ephemeral-secret loopback RPC (`127.0.0.1:19444`), a private `0700` FlatBuffers UNIX socket, live HDR 3D LUT tone mapping, and a pre-generated 3D LUT.
- **Standalone & Remote Installs:** Prebuilt `x86_64` and `aarch64` binaries are published on [`wholee/HyperLED-bridge`](https://github.com/wholee/HyperLED-bridge) and [`wholee/HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr), with shared LED layout, wizard, and Web UI components in [`wholee/HyperLED-core`](https://github.com/wholee/HyperLED-core). See [Standalone SteamOS Install Instructions](docs/extras/manual-install-instructions.md) and [`hyperled-bridge` CLI Switches, Socket Protocol & Build Flags](docs/hyperled-bridge-cli-and-sockets.md).

### Other Features

- **Live Signal, Profile & CPU Telemetry Bar:** Displays live **`HDR` / `SDR`** signal detection, the currently active profile (with smooth marquee scrolling for long game titles), and real-time + 30s average CPU usage (with active/paused status dots) for **HyperHDR** and the **Bridge** in the Settings header.
- **Disable When Undocked:** Stops HyperHDR and `hyperled-bridge` when no external display is connected, and restarts them when docked (automatically hidden on desktop/console hardware without a built-in panel).
- **Built-in Updater:** Checks GitHub Releases monthly, supports one-click updates in Settings, and prompts to restart Decky Loader after updating.

---

## How It Works

```text
┌─────────────────────── SteamOS (Gaming & Desktop Mode) ───────────────────────┐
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
│     └──► Local Web UI (127.0.0.1:8095) + SteamOS Desktop Tray (hyperled-tray) │
└───────────────────────────────────────────────────────────────────────────────┘
```

---

## Installation

### Prerequisites

- Stock **SteamOS** in Gaming Mode
- **[Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader)**
- A **HyperHDR**-supported LED controller (e.g., WLED, USB serial/Adalight, Arduino, RP2040)

### Install

1. Download a release zip from [**Releases**](https://github.com/wholee/HyperLED/releases):
   - **`HyperLED.zip`** — Unprivileged Decky plugin for Gaming Mode capture (also contains binaries for [standalone installs](docs/extras/manual-install-instructions.md)).
   - **`HyperLED-root.zip`** — Applies `cap_sys_admin+ep` to `hyperled-bridge` to enable **Desktop Mode Capture** (both HyperHDR and the bridge still drop privileges and run as `deck`).
2. Install via **Decky Loader → Settings → Developer → Install Plugin from ZIP**, or extract into `~/homebrew/plugins/HyperLED`.
3. Restart Decky Loader (or reboot) and open **HyperLED** from the Quick Access Menu.

---

## First-Time Setup

1. Open **Quick Access Menu → HyperLED** and turn on **HyperHDR** and **Gamescope Capture**.
2. Enable **Autostart HyperHDR** and **Autostart Gamescope Capture** to start on boot.
3. Open **HyperLED → Settings → LED Hardware** (or click the **HyperLED** system tray icon in SteamOS Desktop Mode) to configure your LED controller and 2D screen perimeter layout.

### Configure Your LEDs (Gaming Mode or Desktop Mode Tray)

While HyperHDR is set to the default `Debug / file` controller, the Settings header displays: `Please configure your LED controller in the LED Hardware tab.`

- **In SteamOS Gaming Mode (Gamepad):**
  1. Open **HyperLED → Settings → LED Hardware**.
  2. Select your **Controller Type** (e.g., WLED, Adalight/USB Serial, DDP, Philips Hue, Nanoleaf), click **Scan** to auto-discover devices (or enter the IP / serial port), and optionally run the **2-Click RGB Byte-Order Wizard**.
  3. Set your Top, Bottom, Left, and Right LED counts, stand gap, start corner, and strip direction while checking the live **2D SVG Perimeter Preview** (use **Highlight Physical LED #1 & Direction** to confirm physical wiring).
     - Select **Open Full-Screen LED Picker (Controller)** to verify individual LEDs with a gamepad: move with the **D-pad**, step along the wiring order with **L1 / R1**, press **A** to blink the selected physical LED, and **hold B for 5 seconds** to exit.
  4. Select **Save LED Hardware & Layout** to apply live without restarting HyperHDR.
- **In SteamOS Desktop Mode (System Tray & Browser):**
  - Click the **HyperLED** icon in the KDE Plasma system tray and choose **LED Hardware & Layout Setup...** (or click **Open Web Setup** under **HyperLED → Settings → Settings → Desktop Mode & Web Setup**).
  - You can toggle **Desktop Mode Tray Icon** on or off anytime under **Settings → Desktop Mode & Web Setup** (enabled by default; also works as a standalone Desktop Mode fallback if Decky Loader is unavailable).
  - The 2D perimeter diagram in the Web UI is keyboard and gamepad friendly: focus it and press **Enter / A** to pick an LED, use the **arrow keys / D-pad** to move, **PageUp / PageDown / L1 / R1** to step, and **Esc / B** to finish.

---

## FAQ

<details>
<summary><strong>My Steam notifications or Quick Access Menu make my LEDs flash.</strong></summary>

Verify **Exclude Steam Overlay** is enabled under **Settings → Settings → Capture Preferences** (on by default).

</details>

<details>
<summary><strong>Does HyperLED work in Desktop Mode?</strong></summary>

Yes, with **`HyperLED-root.zip`**. On the standard `HyperLED.zip` build, you can also enable it manually by running `sudo setcap cap_sys_admin+ep ~/homebrew/plugins/HyperLED/bin/hyperled-bridge` and restarting Decky Loader (must be re-run after plugin updates; the Settings toggle is only available in `HyperLED-root.zip`).

</details>

<details>
<summary><strong>Will SteamOS updates break or wipe HyperLED?</strong></summary>

No. HyperLED runs as a Decky plugin (or standalone user services under `~/hyperled`) without modifying SteamOS system files, so OS updates leave it intact.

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

HyperLED includes a custom-patched headless build (`bin/HyperHDR-custom.AppImage`) built from upstream [HyperHDR](https://github.com/awawa-dev/HyperHDR) tag [`v22.0.0.0`](https://github.com/awawa-dev/HyperHDR/tree/v22.0.0.0) (MIT License; see [LICENSE-HyperHDR](LICENSE-HyperHDR)) and [`hyperled-bridge`](https://github.com/wholee/HyperLED-bridge), both pinned by SHA-256 in [`artifacts.lock.json`](artifacts.lock.json).

- **Corresponding Source & Patches:** All modifications applied to `HyperHDR` `v22.0.0.0` and its reproducible Debian 12 (`bookworm`, `glibc 2.36`) build recipe are maintained in [`wholee/HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr) (summarized in [docs/hyperhdr-patches.md](docs/hyperhdr-patches.md)). Upstream HyperHDR also bundles third-party components listed in `3RD_PARTY_LICENSES-HyperHDR` (including `fast-hdr` under GPLv3).
- **Packaged Licenses:** In release builds, `LICENSE-HyperHDR` and `3RD_PARTY_LICENSES-HyperHDR` are packaged in `bin/`, and the AppImage includes HyperHDR's `LICENSE` and `3RD_PARTY_LICENSES` under `usr/share/licenses/hyperhdr/` along with the license files and package manifest (`PACKAGES.txt`) for bundled Debian 12 shared libraries (`Qt6`, `glib2`, `systemd`, etc.) under `usr/share/licenses/system/`.
- **Frontend Libraries:** The Decky frontend uses `@decky/api` and `@decky/ui` (LGPL-2.1), `@decky/rollup` (BSD-3-Clause), `react-icons` (MIT), and `tslib` (0BSD).

Report issues with this bundled HyperHDR build to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), not to upstream HyperHDR.
