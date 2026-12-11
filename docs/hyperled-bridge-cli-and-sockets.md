# `hyperled-bridge` CLI Switches & Socket Usage

Reference for all command-line flags, `FLATBUF_*` environment variables, and UNIX domain sockets supported by `hyperled-bridge` (see [`backend/bridge/`](../backend/bridge/)).

---

## CLI Switches & Environment Variables

`hyperled-bridge` supports command-line switches and `FLATBUF_*` environment variables (for example, via `Environment=` lines in a systemd unit). Command-line flags override environment variables.

> [!NOTE]
> `-h` sets the capture **height** in pixels, not `--help`. Passing an unknown flag (such as `-?`) prints the built-in usage summary.

### Connection & Frame Output Switches

| Switch | Argument | Env Variable | Default | Valid Range / Notes |
| :--- | :--- | :--- | :--- | :--- |
| **`-u`** | `<unix_sock>` | `FLATBUF_UNIX_SOCK` | *(unset)* | Path to HyperHDR's FlatBuffers UNIX domain socket (e.g. `/tmp/hyperhdr-domain`, max 107 chars). Takes precedence over `-i`/`-p`. Passing `-i` without `-u` on the CLI clears `FLATBUF_UNIX_SOCK` and switches to TCP mode. |
| **`-i`** | `<host>` | `FLATBUF_HOST` | `127.0.0.1` | Hostname or IP address of the FlatBuffers TCP server (used when no UNIX socket is active). |
| **`-p`** | `<port>` | `FLATBUF_PORT` | `19400` | FlatBuffers server TCP port (`1`–`65535`). |
| **`-t`** | `<ms>` | `FLATBUF_STARTUP_TIMEOUT_MS` | `2000` | Startup TCP connect and initial send timeout (`SO_SNDTIMEO`, clamped to at least `200` ms) in milliseconds (`1`–`60000`). Used for the initial blocking TCP connection before entering the capture loop. |
| **`-T`** | `<ms>` | `FLATBUF_RUNTIME_TIMEOUT_MS` | `500` | Runtime TCP connect and send timeout (`SO_SNDTIMEO`, clamped to at least `200` ms) in milliseconds (`1`–`60000`) used for async reconnects, runtime frame writes, and `RESUME` updates. |

### Capture & Logging Switches

| Switch | Argument | Env Variable | Default | Valid Range / Notes |
| :--- | :--- | :--- | :--- | :--- |
| **`-w`** | `<width>` | `FLATBUF_WIDTH` | `128` | Downscaled output width in pixels (`1`–`3840`). |
| **`-h`** | `<height>` | `FLATBUF_HEIGHT` | `72` | Downscaled output height in pixels (`1`–`2160`). |
| **`-f`** | `<fps>` | `FLATBUF_FPS` | `30` | Maximum capture frame rate in FPS (`0`–`240`). `0` disables rate limiting for PipeWire so frames are processed as fast as PipeWire delivers them (timer-driven `kms`/`x11` Desktop Mode capture treats `0` as `60` FPS). |
| **`-a`** | `<appid>` | `FLATBUF_APPID` | `0` | Gamescope focus AppID filter (`0`–`9223372036854775807`). `0` captures the full Gamescope composite output (including Steam menus and overlays). A value `> 0` instructs Gamescope to stream only the focused game window for that Steam AppID, excluding overlays. |
| **`-D`** | *(none)* | `FLATBUF_DESKTOP_CAPTURE` | *(enabled)* | Disable Desktop Mode capture fallback (DRM/KMS, X11, and Wayland ScreenCast portal) when `gamescope` is not running. Set `FLATBUF_DESKTOP_CAPTURE=0` when using the env variable. |
| **`-N`** | *(none)* | `FLATBUF_PORTAL_CAPTURE` | *(enabled)* | Never request Wayland `xdg-desktop-portal` ScreenCast sharing (prevents Wayland screen-sharing permission dialogs; direct DRM/KMS and X11 Desktop Mode still work without prompting). Set `FLATBUF_PORTAL_CAPTURE=0` when using the env variable. |
| **`-m`** | `<policy>` | `FLATBUF_MONITOR` | `auto` | DRM/KMS Desktop Mode monitor selection policy: `auto` (prefer active external connector, fallback to internal/first), `external`, `internal`, or a specific DRM connector name such as `DP-1`, `HDMI-A-1`, `eDP-1`, or `card1:DP-1`. |
| **`-v`** | *(none)* | `FLATBUF_VERBOSE` | *(off)* | Enable verbose per-frame logging and immediate error logging (instead of throttling repeated errors to 5-second intervals). Set `FLATBUF_VERBOSE=1` when using the env variable. |

### Control Socket Switches

Instead of starting a new capture loop, `-P`, `-R`, `-S`, and `-q` act as client commands that connect to a running `hyperled-bridge` instance over its control UNIX socket:

| Switch | Argument | Env Variable | Default | Description |
| :--- | :--- | :--- | :--- | :--- |
| **`-s`** | `<ctl_sock>` | `FLATBUF_CTL_SOCK` | `$XDG_RUNTIME_DIR/hyperled-bridge.sock` *(or `/tmp/hyperled-bridge.sock` if `XDG_RUNTIME_DIR` is unset)* | Control UNIX socket path (max 107 chars). When starting the bridge, it binds and listens here; when combined with `-P`, `-R`, `-S`, or `-q`, it connects to this socket. |
| **`-P`** | *(none)* | — | — | **Pause** the active bridge instance. Stops sending frames and closes the FlatBuffers connection, while keeping the PipeWire stream attached for fast resume. |
| **`-R`** | *(none)* | — | — | **Resume** (and optionally reconfigure) a paused or running bridge instance. Applies target/capture flags (`-u`, `-i`, `-p`, `-t`, `-T`, `-w`, `-h`, `-f`, `-a`, `-D`, `-N`). |
| **`-S`** | *(none)* | — | — | **Status** query. Prints `OK connected=<0\|1> paused=<0\|1> target=<unix:path\|host:port> source=<none\|gamescope\|kms\|x11\|portal> monitor=<connector\|->` and exits `0` if running (`1` otherwise). |
| **`-q`** | *(none)* | — | — | **Quit** gracefully. Signals the running bridge to disconnect from PipeWire, clean up its control socket, and exit. |

> [!WARNING]
> When using **`-R`** from the command line, `hyperled-bridge` builds a full `RESUME` message containing all 11 configuration fields, filling in built-in defaults (or `FLATBUF_*` environment variables) for any flags you omit. If your service runs with custom settings such as `-u /tmp/hyperhdr-domain -w 160 -h 90`, pass the full flag set with `-R` (for example, `hyperled-bridge -R -u /tmp/hyperhdr-domain -w 160 -h 90 -f 60`)—or send a bare `RESUME` directly over the control socket as shown below.

---

## Using Sockets with `hyperled-bridge`

`hyperled-bridge` uses **two** separate UNIX domain sockets:

1. **FlatBuffers Frame Socket (`-u`):** Sends captured video frames to a local HyperHDR daemon.
2. **Control Socket (`-s`):** Sends runtime commands (`STATUS`, `PAUSE`, `RESUME`, `MONITOR`, `MONITORS`, `QUIT`) to a running `hyperled-bridge` process.

### 1. FlatBuffers Frame Socket (`-u`) — Local Video Streaming

When HyperHDR's FlatBuffers Server is enabled (default), it creates a local UNIX domain socket at **`/tmp/hyperhdr-domain`**. Pointing `hyperled-bridge` at this socket with `-u /tmp/hyperhdr-domain` streams frames locally without TCP/IP overhead or `NetOrigin`/token checks.

- **Start the bridge in UNIX socket mode:**
  ```bash
  ~/hyperled/hyperled-bridge -u /tmp/hyperhdr-domain -w 128 -h 72 -f 30
  ```
- **Using an environment variable instead of `-u`:**
  ```bash
  FLATBUF_UNIX_SOCK=/tmp/hyperhdr-domain ~/hyperled/hyperled-bridge
  ```
- **Stale socket cleanup:** If HyperHDR terminates unexpectedly, `/tmp/hyperhdr-domain` can remain on disk and block startup. Keep `ExecStartPre=-/usr/bin/rm -f /tmp/hyperhdr-domain` in `hyperhdr.service` (as shown in [manual-install-instructions.md](extras/manual-install-instructions.md#5-create-the-hyperhdrservice-unit-file)) so systemd removes any leftover socket before launching HyperHDR.
- **Switching from UNIX socket to TCP:** If `FLATBUF_UNIX_SOCK` is set in the environment, passing `-i <REMOTE_IP>` without `-u` overrides it and connects over TCP/IP instead.

### 2. Control Socket (`-s`) — Runtime Control & Live Reconfiguration

While running, `hyperled-bridge` listens on a `SOCK_STREAM` UNIX socket at:
- **`$XDG_RUNTIME_DIR/hyperled-bridge.sock`** when `XDG_RUNTIME_DIR` is set (on SteamOS for user `deck`, this is `/run/user/1000/hyperled-bridge.sock`)
- **`/tmp/hyperled-bridge.sock`** when `XDG_RUNTIME_DIR` is unset

#### Option A: Control via `hyperled-bridge` CLI flags

Run these commands from Konsole or SSH as `deck` (if `XDG_RUNTIME_DIR` is unset in your shell, pass `-s /run/user/1000/hyperled-bridge.sock`):

- **Check bridge connection and pause state:**
  ```bash
  ~/hyperled/hyperled-bridge -S
  ```
  Example output:
  ```text
  OK connected=1 paused=0 target=unix:/tmp/hyperhdr-domain source=gamescope monitor=-
  ```
- **Pause capture (keeps PipeWire attached, releases HyperHDR FlatBuffers source):**
  ```bash
  ~/hyperled/hyperled-bridge -P
  ```
- **Resume and apply updated capture settings live (no service restart required):**
  ```bash
  ~/hyperled/hyperled-bridge -R -u /tmp/hyperhdr-domain -w 128 -h 72 -f 60
  ```
- **Stop the running bridge gracefully:**
  ```bash
  ~/hyperled/hyperled-bridge -q
  ```
- **Target a custom control socket path (for multiple instances or non-standard runtime dirs):**
  ```bash
  ~/hyperled/hyperled-bridge -s /tmp/my-bridge.sock -u /tmp/hyperhdr-domain
  ~/hyperled/hyperled-bridge -s /tmp/my-bridge.sock -S
  ```

#### Option B: Send raw commands directly over the control socket

Any tool or script that speaks to UNIX stream sockets can send newline-terminated commands directly to the control socket. This is especially useful if you want to send a bare `RESUME` without overriding the bridge's active resolution/target settings.

| Command | Reply | Behavior |
| :--- | :--- | :--- |
| `STATUS` | `OK connected=<0\|1> paused=<0\|1> target=<unix:path\|host:port> source=<none\|gamescope\|kms\|x11\|portal> monitor=<connector\|->` | Reports whether the FlatBuffers socket is connected, whether capture is paused, the active target, the active capture source (`gamescope` in Gaming Mode, `kms`/`x11`/`portal` in Desktop Mode, or `none`), and the active DRM/KMS monitor connector (or `-` when not in KMS capture). |
| `MONITORS` | `OK <conn1,conn2,...>` | Enumerates active PRIME-exportable DRM/KMS monitor connectors across `/dev/dri/card0..7` (comma-separated, empty if none). |
| `MONITOR <policy\|next>` | `OK monitor=<name>` or `ERR ...` | Updates the KMS monitor policy (`auto`, `external`, `internal`, `<connector>`, or `next` to cycle active outputs). Switches immediately in-place when KMS capture is active. |
| `PAUSE` | `OK` | Pauses frame capture and drops the FlatBuffers connection while keeping the PipeWire stream attached. |
| `RESUME` | `OK` | Resumes capture using the current configuration unchanged. |
| `RESUME <host> <port> <w> <h> <fps> [unix_sock\|-] [startup_ms] [runtime_ms] [appid] [desktop_capture] [portal_capture]` | `OK` or `ERR invalid config` | Resumes capture and applies new settings live without restarting the process. At least the first 5 arguments are required (passing fewer than 5 arguments behaves like a bare `RESUME`). Pass `-` for `unix_sock` to use TCP `<host>:<port>`, or omit fields after argument 5 to keep their existing values. `desktop_capture` and `portal_capture` are `1` (enabled) or `0` (disabled). Changing `appid` automatically reconnects the PipeWire stream, and disabling `desktop_capture` or `portal_capture` immediately stops active Desktop Mode / portal capture. |
| `QUIT` or `STOP` | `OK` | Gracefully disconnects PipeWire, closes the FlatBuffers connection, removes the control socket, and exits. |
| *(unknown)* | `ERR` | Returned for unrecognized commands. Commands are matched case-insensitively. |

**Example using `python3` (pre-installed on SteamOS):**
```bash
python3 -c '
import os, socket
sock_path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "hyperled-bridge.sock")
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
    s.connect(sock_path)
    s.sendall(b"STATUS\n")
    print(s.recv(512).decode().strip())
'
```

To pause or resume without changing active settings, replace `b"STATUS\n"` with `b"PAUSE\n"` or `b"RESUME\n"`.

**Example using `socat` (if installed):**
```bash
echo "STATUS" | socat - UNIX-CONNECT:"${XDG_RUNTIME_DIR:-/tmp}/hyperled-bridge.sock"
echo "PAUSE"  | socat - UNIX-CONNECT:"${XDG_RUNTIME_DIR:-/tmp}/hyperled-bridge.sock"
echo "RESUME" | socat - UNIX-CONNECT:"${XDG_RUNTIME_DIR:-/tmp}/hyperled-bridge.sock"
```

---

## Desktop Mode Capture Priority & Direct KMS Mode

When `gamescope` is not running (for example, after switching from Gaming Mode to Desktop Mode) and `-D` is not set, `hyperled-bridge` automatically probes Desktop Mode capture backends in the following priority order and switches back to `gamescope` as soon as Gaming Mode returns:

1. **`kms` (DRM/KMS GPU zero-copy — no prompts):** Reads the active CRTC scanout framebuffer via `drmModeGetFB2` / `drmPrimeHandleToFD` and downscales it via EGL/GLES2 (with `EGL_PLATFORM_DEVICE_EXT` fallback for headless NVIDIA and automatic cross-GPU EGL re-init on multi-GPU systems) with **no permission dialogs** on both Wayland and X11. Requires `CAP_SYS_ADMIN` (the `HyperLED-root.zip` Decky plugin applies `cap_sys_admin+ep` automatically; standalone users can enable it with `sudo setcap cap_sys_admin+ep ~/hyperled/hyperled-bridge`).
2. **`x11` (Xorg MIT-SHM / `XGetImage` — no prompts):** Used on Xorg Desktop Mode when `kms` is unavailable (automatically skipped on XWayland).
3. **`portal` (Wayland `xdg-desktop-portal` ScreenCast):** Unprivileged Wayland fallback available when running `hyperled-bridge` standalone without `-N`. Prompts once on first use and saves a persistent `restore_token` at `$XDG_STATE_HOME/hyperled/portal-restore-token` (falling back to `~/.local/state/hyperled/portal-restore-token`, or `/tmp/hyperled-portal-restore-token`) so subsequent sessions restore without prompting.

> [!NOTE]
> The Decky Loader plugin always launches `hyperled-bridge` with `-N` so Desktop Mode capture uses direct backends (`kms` / `x11` only, never triggering Wayland screen-sharing prompts). When running `hyperled-bridge` directly or via systemd, both `-D` (disable Desktop Mode capture) and `-N` (disable Wayland portal prompts) are available as CLI flags and `FLATBUF_*` environment variables.

If no capture source is active for 3 seconds (or Desktop Mode capture is disabled via `-D`), `hyperled-bridge` clears the last frame and closes the FlatBuffers connection so HyperHDR turns off the LEDs instead of freezing on the last Gaming Mode frame.
