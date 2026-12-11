# HyperHDR Build Patches (`v22.0.0.0`)

`backend/Dockerfile` builds two `HyperHDR` AppImages from the same upstream source and packages both in `HyperLED.zip` and `HyperLED-root.zip` (`bin/`), while `HyperLED-desktop.tar.gz` bundles `HyperHDR-custom.AppImage`:
1. **`HyperHDR.AppImage`**: `backend/Dockerfile` builds this image first from the clean, unpatched upstream source. This build enables capture backends and systray (`ENABLE_PIPEWIRE`, `ENABLE_PIPEWIRE_EGL`, `ENABLE_X11`, `ENABLE_FRAMEBUFFER`, `ENABLE_V4L2`, `ENABLE_SYSTRAY`).
2. **`HyperHDR-custom.AppImage`**: `backend/Dockerfile` builds this image after it applies all patches in `backend/patches/` in alphabetical order. This build disables capture backends and systray, and includes the pre-generated default 3D LUT.

> [!IMPORTANT]
> Report issues with these bundled HyperHDR builds to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), **not** to upstream HyperHDR.

```dockerfile
COPY patches /workspace/patches
RUN set -e && \
    for p in /workspace/patches/*.patch; do git apply "$p"; done
```

---

## Build-Time LUT Export and Grabber-Less Fallback (Applied First)

### `0000-lut-export-and-fallback.patch` (`sources/flatbuffers/server/FlatBuffersServer.cpp`, `sources/hyperhdr/main.cpp`)
- **Reason:**
  1. HyperHDR v21+ does not include pre-generated LUT files in upstream releases. If you build with `-DENABLE_V4L2=OFF -DENABLE_PIPEWIRE=OFF` (a grabber-less build), `videoGrabber` is `nullptr`. Because `videoGrabber` is `nullptr`, `FlatBuffersServer::requestLUT()` refuses automatic LUT generation when HDR tone mapping is enabled.
  2. Even in builds with a grabber, `LutCalibrator::CreateDefaultLut()` starts only when frames arrive. If SteamOS generates a 144 MiB uncompressed LUT on first start, CPU load increases and it uses extra disk space.
- **Change:**
  - Changes `FlatBuffersServer::requestLUT()` (`if (videoGrabber != nullptr)` to `if (true)`). Automatic LUT generation remains available at runtime if needed in grabber-less builds.
  - Changes `sources/hyperhdr/main.cpp` to add a hidden `--export-lut` CLI flag. This flag calls `LutCalibrator::CreateDefaultLut(<userdata>)` and waits on `QThreadPool::globalInstance()` until all worker threads finish. It then verifies the 150,994,944-byte (`3 * 256^3 * 3`) `lut_lin_tables.3d` file.
- **Order:** Apply this patch first (`0000-`), before `0001` to `0020`.

---

## Live Settings and HDR Patches (Remove HyperHDR Restarts)

### `0001-loopback-token-admin-auth.patch` (`sources/api/HyperAPI.cpp`)
- **Change:** A client can authenticate through `authorize/login` with a valid 36-character app token over loopback (`QHostAddress(_peerAddress).isLoopback()`). Loopback includes `127.0.0.1`, `::1`, and `::ffff:127.0.0.1`. When this happens, HyperHDR sets `_adminAuthorized = true` for that connection.
- **Security:** This change does not affect unauthenticated local connections or LAN and remote clients. (`localAdminAuth` remains active, and LAN app tokens remain non-admin.)
- **Effect:** Unlocks `config/getconfig` and `config/setconfig` for the local loopback connection of HyperLED. All HyperHDR settings apply live without SQLite database edits and daemon restarts:
  - `color.sparse_processing`
  - `smoothing` (`type`, `updateFrequency`, `smoothingFactor`, `stiffness`, `damping`, `y_limit`, `antiFlickeringFilter`, `continuousOutput`, `time_ms`, `enable`)
  - `blackborderdetector` (`mode`, `threshold`, `unknownFrameCnt`, `borderFrameCnt`, `maxInconsistentCnt`, `blurRemoveCnt`, `enable`)
  - `flatbufServer.hdrToneMapping`
  - `backgroundEffect`, `foregroundEffect`, and `network`
- **Integration:** `main.py` already tries `config/getconfig` and `config/setconfig` before it uses SQLite and a restart. It uses the live path automatically when the patched `HyperHDR-custom.AppImage` is present.

### `0002-flatbuffers-live-hdr-toggle.patch` (`sources/flatbuffers/server/FlatBuffersServer.cpp`)
- **Change:** In `FlatBuffersServer::signalRequestSourceHandler`, when `COMP_HDR` is enabled (`listen == true`), this patch sets `_hdrToneMappingEnabled` to `(_flatbufferToneMappingMode != 0) ? _flatbufferToneMappingMode : 1` instead of `_flatbufferToneMappingMode`.
- **Effect:** Direct `videomodehdr` (`HDR: 1`) and `componentstate` (`HDR: true`) RPC calls can enable HDR tone mapping and load the LUT live. This works even when HyperHDR started with `flatbufServer.hdrToneMapping = false`.

---

## WebUI Sidebar & Callout Removal Patches

Patches `0003`–`0009` remove unused sidebar navigation items from `www/index.html`, and `0010` removes a promotional callout from `www/js/light_source.js` (`-DUSE_EMBEDDED_WEB_RESOURCES=ON` embeds web resources into the HyperHDR binary):

1. **`0003-webui-remove-effects.patch`** — Removes **Effects** (`#effects`).
2. **`0004-webui-remove-image-processing.patch`** — Removes **Image Processing** (`#processing`).
3. **`0005-webui-remove-remote-control.patch`** — Removes **Remote Control** (`#remote`).
4. **`0006-webui-remove-advanced-misc.patch`** — Removes **Advanced → Misc** (RGB byte-order wizard, Benchmark, Streamer, Change Password).
5. **`0007-webui-remove-lut.patch`** — Removes **Advanced → LUT** (Download LUT, LUT calibration, LUT table).
6. **`0008-webui-remove-json-api.patch`** — Removes **Advanced → JSON API** (`#json_api`).
7. **`0009-webui-remove-update.patch`** — Removes **Advanced → Update** (`#update`).
8. **`0010-webui-remove-hyperk-callout.patch`** (`www/js/light_source.js`) — Removes the promotional Hyperk warning callout (`about_hyperk`) in **LED Hardware** when you select `wled`, `hyperk`, or `ddp`. (Hyperk LED device discovery remains intact.)

### Remaining WebUI Sidebar Items
- Overview
- General
- LED Hardware
- Capturing Hardware
- Log
- Advanced
  - Language
  - Network
  - About

> [!NOTE]
> Patches `0003` to `0009` are a sequential patch series on `www/index.html`, and adjacent menu items share diff context. If you remove one patch from the middle of the series, update the context lines of the next patch so `git apply` still works.

---

## WebUI Network Services, Theme, and Popup Patches

1. **`0011-webui-network-remove-web-config.patch`** (`www/js/network.js`) — Removes the **Web Configuration** panel from **Network Services**.
2. **`0012-webui-network-remove-json-server.patch`** (`www/js/network.js`) — Removes the **JSON Server** panel from **Network Services**.
3. **`0013-webui-network-remove-proto-server.patch`** (`www/js/network.js`) — Removes the **Protocol Buffers Server** panel from **Network Services**.
4. **`0014-webui-network-remove-udp-raw.patch`** (`www/js/network.js`) — Removes the **UDP raw receiver** panel from **Network Services**.
5. **`0015-webui-network-remove-token-management.patch`** (`www/content/network.html`, `www/js/network.js`) — Removes the **Token Management** card and token code from **Network Services**.
6. **`0016-webui-remove-off-button.patch`** (`www/index.html`) — Removes the **Off / Lock UI** (`#btn_lock_ui`) button from the main sidebar menu.
7. **`0017-webui-default-dark-mode.patch`** (`www/index.html`, `www/js/index.js`) — Enables dark mode by default on initial load. (Manual switch with `#btn_darkmode` remains available.)
8. **`0018-webui-remove-notification-popups.patch`** (`www/js/ui_utils.js`) — Disables `showNotification()`. This prevents all slide-in notification popups, such as log error warnings, default password warnings, and missing LUT warnings.
9. **`0019-webui-logo-for-hyperled.patch`** (`www/index.html`, `www/content/connection_lost.html`) — Adds a right-aligned `for HyperLED` subtitle that links to `https://github.com/wholee/HyperLED`. The subtitle appears below the top-left HyperHDR sidebar logo (`#left_top_hyperhdr_logo`) and below `#no_connection_img` on the **Lost connection to HyperHDR service!** screen. The HyperHDR logo link (`http://www.hyperhdr.eu/`) remains unchanged, and `.logo-xl` hides the subtitle automatically when you collapse the sidebar.
10. **`0020-webui-embedded-mode.patch`** (`www/index.html`) — Detects `?embedded=1` in the URL query string and adds `body.hyperled-embedded` to hide HyperHDR's sidebar, top navbar, and footer when embedded inside HyperLED's Local Web UI (`http://127.0.0.1:8095`) **LED Hardware** tab.

> [!NOTE]
> Patches `0011` to `0015` are a sequential patch series on `www/js/network.js`, and adjacent sections share diff context. If you remove one patch from the middle of the series, update the context lines of the next patch so `git apply` still works.
