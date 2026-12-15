# HyperLED Screenshots Gallery

A visual tour of HyperLED across **Gaming Mode (Decky Loader)**, **Desktop Mode (System Tray)**, and the **Local Web UI (`:8095`)**.

[← Back to README](../README.md)

---

## Gaming Mode (Decky Loader)

### Quick Access Menu & Centered Calibration

| Quick Access Menu (QAM) | Centered Calibration & Global Profile |
| :---: | :---: |
| ![Quick Access Menu](assets/screenshots/qam-panel.jpg)<br>*HyperHDR and Gamescope Capture toggles with live status dots, live connection status, Autostart controls, and Settings launcher.* | ![Centered Calibration & Global Profile](assets/screenshots/centered-calibration.jpg)<br>*4-tab centered Settings modal with live `HDR`/`SDR` signal badge, active profile indicator, CPU telemetry bar, Global Profile controls, and Target FPS.* |

### LED Hardware, 2D Perimeter & Full-Screen Picker

| LED Hardware Controller Setup | 2D LED Strip Perimeter (Dedicated Screen) |
| :---: | :---: |
| ![LED Hardware Controller Setup](assets/screenshots/led-hardware-controller.jpg)<br>*Configure 2D LED Strip Perimeter launcher with live layout summary, 18-driver selector, LAN/USB discovery, Blink / Identify LEDs, and 2-click RGB byte-order wizard.* | ![2D LED Strip Perimeter](assets/screenshots/led-hardware-layout.jpg)<br>*Dedicated chromeless 2D perimeter screen (press `B` to return) streaming live LED colors onto the SVG preview, surrounded by Top/Bottom/Left/Right `-`/`+` steppers, single 4-button action bar (Full-Screen Picker, Live LEDs, Live Video, Blink #1), and Advanced Layout Settings launcher.* |

| Advanced Layout Settings (Dedicated Screen) | Full-Screen LED Picker (Gamepad) |
| :---: | :---: |
| ![Advanced Layout Settings](assets/screenshots/led-hardware-advanced.jpg)<br>*Full-width Advanced Layout Settings subpage (First LED #1 position, strip direction, bottom stand gap, fine start offset, corner zones, and sampling depth) with live auto-save and instant `B` / Back return.* | ![Full-Screen Controller LED Picker](assets/screenshots/led-picker-fullscreen.jpg)<br>*Edge-to-edge gamepad LED picker (`D-pad` spatial move, `L1`/`R1` wiring step, `A` physical LED blink, `X` live LEDs, `Y` live video, hold `B` 2s to exit).* |

| Full-Screen LED Picker (Live Video) |
| :---: |
| ![Full-Screen LED Picker Live Streamed Video](assets/screenshots/led-picker-live-video.jpg)<br>*Live captured video (`Y`) streaming inside the 2D LED perimeter with a compact bottom HUD pill and `HOLD 2S: EXIT` footer.* |

### Profiles, Color Calibration & Effects

| Per-Game Profile | Load & Apply Saved Profile |
| :---: | :---: |
| ![Per-Game Profile](assets/screenshots/per-game-profile.jpg)<br>*Custom Game Profile tab showing the running game title, profile import, per-game Off switch, HDR override toggle, and Target FPS.* | ![Load & Apply Saved Profile](assets/screenshots/load-saved-profile.jpg)<br>*Searchable profile picker to copy settings from Global or any saved game.* |

| 3- / 8-Channel RGB Color Calibration Matrix | Smoothing |
| :---: | :---: |
| ![RGB Color Calibration Matrix](assets/screenshots/color-calibration-matrix.jpg)<br>*Dynamic RGB calibration matrix (3-channel when Infinite Color Engine is off; 8-channel `Red`, `Green`, `Blue`, `Cyan`, `Magenta`, `Yellow`, `White`, `Black` when on) with live auto-save.* | ![Smoothing](assets/screenshots/smoothing.jpg)<br>*Interpolator type, smoothing time (ms), update frequency (Hz), stiffness/damping, Anti-Flickering Filter, and Continuous Output.* |

| Blackbar Detection | Background Effect |
| :---: | :---: |
| ![Blackbar Detection](assets/screenshots/blackbar-detection.jpg)<br>*Detection mode, luminance threshold, border lock frames, unknown frame timeout, and edge blur removal.* | ![Background Effect](assets/screenshots/effects.jpg)<br>*Per-profile Background Effect or solid color fallback controls (automatically pauses the capture bridge while enabled).* |

### Plugin Settings, Web Setup & Phone QR Pairing

| Capture Preferences | Desktop Mode, LAN Access & Web Setup |
| :---: | :---: |
| ![Capture Preferences](assets/screenshots/settings-tab.jpg)<br>*Exclude Steam Overlay, Desktop Mode Capture & Monitor (`HyperLED-root.zip`), Always Send Bridge Data, and Capture Resolution.* | ![Desktop Mode, LAN Access & Web Setup](assets/screenshots/settings-hdr-web.jpg)<br>*Desktop Mode Tray Icon, Allow LAN / Phone Access, and side-by-side Open Web Setup & Show QR Code buttons.* |

| Gaming Mode — Phone / Tablet QR Code |
| :---: |
| ![Gaming Mode Phone QR Code](assets/screenshots/decky-qr-code.jpg)<br>*On-demand Phone / Tablet Web UI QR code modal opened directly from Decky Settings, with 1-scan auto-login and a 6-digit fallback PIN.* |

---

## Desktop Mode & Local Web UI

### Desktop Mode System Tray Menu

![Desktop Mode System Tray Menu](assets/screenshots/desktop-tray-menu.jpg)
*Zero-dependency KDE Plasma / Linux Desktop `StatusNotifierItem` system tray icon with live status, HyperHDR & capture toggles, Profile submenu, EDID Monitor selector, 1-click Local Web UI launcher, and Phone / Mobile QR Code.*

### Local Web UI (`:8095`)

| LED Hardware & Layout | Profiles & Auto-Activation Rules |
| :---: | :---: |
| ![Local Web UI LED Hardware & Layout](assets/screenshots/local-webui.jpg)<br>*Unified React Web UI (`@hyperled/ui`) with live 2D LED perimeter, controller discovery, Blink / Identify, and 2-click RGB Wizard.* | ![Local Web UI Profiles and Auto-Activation Rules](assets/screenshots/local-webui-profiles.jpg)<br>*Auto/Pin profile bar, Copy From Profile, Background Effect, 8-row RGB Calibration Matrix, Smoothing, Blackbar Detection, and Auto-Activation Rules.* |

| Phone / Tablet QR Pairing | Settings, Remote Pairing & Diagnostics |
| :---: | :---: |
| ![Local Web UI Phone QR Pairing](assets/screenshots/local-webui-qr.jpg)<br>*Zero-dependency ISO 18004 QR code + 6-digit fallback PIN for 1-scan phone/tablet access over Wi-Fi.* | ![Local Web UI Settings and Diagnostics](assets/screenshots/local-webui-settings.jpg)<br>*Capture/HDR/LAN toggles, Startup Effect, HyperLED-to-HyperLED Remote PIN Pairing, and 1-click Backup/Restore & Redacted Debug Bundle export.* |

---

[← Back to README](../README.md)
