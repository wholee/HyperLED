# Headless HyperHDR Build Patches (`v22.0.0.0` / `HyperLED-hyperhdr`)

Starting in HyperLED `v2.0.0`, the bundled HyperHDR daemon (`bin/HyperHDR-custom.AppImage`) is built out-of-tree in [`wholee/HyperLED-hyperhdr`](https://github.com/wholee/HyperLED-hyperhdr) against a portable **Debian 12 (`bookworm`, `glibc 2.36`)** baseline and pinned by SHA-256 in [`artifacts.lock.json`](../artifacts.lock.json).

HyperHDR is compiled as a **100% headless LED processing engine** (`-DUSE_EMBEDDED_WEB_RESOURCES=OFF`, `-DENABLE_PROTOBUF=OFF`, `-DENABLE_SYSTRAY=OFF`, all built-in screen/audio grabbers disabled) with only **three** small C++ patches applied to upstream `awawa-dev/HyperHDR` `v22.0.0.0`. All 17 legacy HTML/JS WebUI trimming patches (`0003`–`0019`) have been retired.

> [!IMPORTANT]
> Report issues with this bundled HyperHDR build to [HyperLED Issues](https://github.com/wholee/HyperLED/issues), **not** to upstream HyperHDR.

---

## Patch Series (`wholee/HyperLED-hyperhdr/patches/`)

### 1. `0000-lut-export-and-fallback.patch`
- **Files:** `sources/flatbuffers/server/FlatBuffersServer.cpp`, `sources/hyperhdr/main.cpp`
- **Purpose:**
  1. Keeps `FlatBuffersServer::requestLUT()` active even in grabber-less builds where `videoGrabber == nullptr`.
  2. Adds a build-time `--export-lut` CLI flag so the build container pre-generates the 150,994,944-byte (`3 * 256^3 * 3`) BT.2020 PQ → sRGB 3D LUT and bundles it Zstandard-compressed (`lut_lin_tables.3d.zst`, ~15.5 MiB) next to `usr/bin/hyperhdr`.

### 2. `0001-headless-loopback-rpc.patch`
- **Files:** `sources/api/BaseAPI.cpp`, `sources/base/HyperHdrManager.cpp`, `sources/flatbuffers/server/FlatBuffersServer.cpp`, `sources/hyperhdr/HyperHdrDaemon.cpp`, `sources/jsonserver/JsonServer.cpp`
- **Purpose:**
  - **Zero LAN attack surface:** Disables `WebServer` HTTP (`:8090`), `WebServer` HTTPS (`:8092`), and `SSDPHandler` UPnP/SSDP (`:1900`), and binds `JsonServer` (`:19444`) strictly to `QHostAddress::LocalHost` (`127.0.0.1`).
  - **Ephemeral secret authentication (`HYPERLED_RPC_SECRET`):** When `HYPERLED_RPC_SECRET` (> 36 characters) is passed in the environment, `BaseAPI::init()` rejects unauthenticated requests regardless of `localApiAuth` in `hyperhdr.db`, and `BaseAPI::isUserTokenAuthorized()` performs a constant-time comparison on loopback connections to grant `_authorized = true` and `_adminAuthorized = true` (unlocking `config/getconfig`, `config/setconfig`, `config/getschema`, `leddevice/discover`, and `leddevice/identify` without touching SQLite `auth` rows).
  - **Private FlatBuffers UNIX socket (`HYPERLED_FLATBUF_UNIX_SOCKET`):** Disables FlatBuffers TCP `:19400` by default unless `HYPERLED_ENABLE_FLATBUF_TCP=1`, and binds `QLocalServer` with `QLocalServer::UserAccessOption` (`0o700` user-only permissions) at the private socket path specified by `HYPERLED_FLATBUF_UNIX_SOCKET`.
  - **Live LED hardware hot-reload:** Connects `settingsChanged(type::LEDS)` to `LedDeviceWrapper::handleSettingsUpdate` on running `HyperHdrInstance` threads so LED counts and 2D perimeter coordinates saved via `config/setconfig` apply immediately without restarting HyperHDR.

### 3. `0002-flatbuffers-live-hdr-toggle.patch`
- **Files:** `sources/flatbuffers/server/FlatBuffersServer.cpp`
- **Purpose:** Allows `videomodehdr` (`HDR: 1`) + `componentstate` (`HDR: true`) JSON-RPC calls to toggle 3D LUT HDR-to-SDR tone mapping live at runtime even when HyperHDR booted with `flatbufServer.hdrToneMapping = false`.
