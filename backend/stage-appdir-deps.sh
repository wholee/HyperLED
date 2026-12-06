#!/bin/sh
#
# stage-appdir-deps.sh - Package a built HyperHDR AppDir into an x86_64 AppImage.
#
# Intended to run inside an Arch Linux build container after HyperHDR has been
# installed into $APPDIR/usr. This script:
#   1. Copies HyperHDR licenses, icon, and required Qt6 plugins into the AppDir.
#   2. Resolves shared-library dependencies via ldd, excluding core system/ABI
#      and GPU/display libraries that must come from the target host (SteamOS).
#   3. Collects Arch package license files and metadata for all bundled libraries
#      and Qt6 plugins to satisfy redistribution requirements.
#   4. Generates the AppRun launcher (with headless Qt fallback) and .desktop
#      metadata, then invokes appimagetool to produce the final AppImage.
#
# Usage: stage-appdir-deps.sh <appdir> <output-appimage>

set -eu
APPDIR="$1"
OUT_APPIMAGE="$2"

mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/plugins" "$APPDIR/usr/share/licenses/hyperhdr" "$APPDIR/usr/share/licenses/system" /workspace/out
cp LICENSE "$APPDIR/usr/share/licenses/hyperhdr/LICENSE"
cp 3RD_PARTY_LICENSES "$APPDIR/usr/share/licenses/hyperhdr/3RD_PARTY_LICENSES"
cp resources/icons/hyperhdr-icon-256px.png "$APPDIR/hyperhdr.png"

# Bundle only the Qt6 plugin categories HyperHDR needs at runtime:
#   - platforms:  offscreen/xcb/wayland QPA backends
#   - tls:        OpenSSL/TLS backends for HTTPS/WLED/Hue integrations
#   - sqldrivers: SQLite driver for HyperHDR's configuration database
PLUGIN_SRCS=""
for d in platforms tls sqldrivers; do
    if [ -d "/usr/lib/qt6/plugins/$d" ]; then
        cp -r "/usr/lib/qt6/plugins/$d" "$APPDIR/usr/plugins/"
        PLUGIN_SRCS="$PLUGIN_SRCS /usr/lib/qt6/plugins/$d"
    fi
done

LIBS_LIST="$(mktemp)"
PKGS_LIST="$(mktemp)"
trap 'rm -f "$LIBS_LIST" "$PKGS_LIST"' EXIT

# Walk shared-library dependencies of both the HyperHDR binary and the bundled
# Qt6 plugins, excluding base OS, C/C++ runtime, GPU driver (GL/EGL/Vulkan/DRM),
# X11, ALSA, and D-Bus libraries so the AppImage stays portable across host
# glibc and Mesa driver versions (e.g. SteamOS updates).
ldd "$APPDIR/usr/bin/hyperhdr" "$APPDIR"/usr/plugins/*/*.so 2>/dev/null \
    | awk '/=> \// {print $3}' \
    | sort -u \
    | grep -vE '/(ld-linux|libc\.so|libm\.so|libdl\.so|librt\.so|libpthread\.so|libresolv\.so|libutil\.so|libnss_|libstdc\+\+\.so|libgcc_s\.so|libGL\.so|libEGL\.so|libGLX\.so|libGLdispatch\.so|libOpenGL\.so|libdrm\.so|libgbm\.so|libvulkan\.so|libX11\.so|libxcb\.so|libasound\.so|libdbus-1\.so)' \
    > "$LIBS_LIST" || true

# Copy each resolved library (dereferencing symlinks with -L) and record its
# owning Arch package for license attribution below.
while IFS= read -r lib; do
    [ -n "$lib" ] || continue
    cp -L "$lib" "$APPDIR/usr/lib/"
    pkg="$(pacman -Qoq "$lib" 2>/dev/null || pacman -Qoq "$(readlink -f "$lib")" 2>/dev/null || true)"
    if [ -n "$pkg" ]; then
        printf '%s\n' "$pkg" >> "$PKGS_LIST"
    fi
done < "$LIBS_LIST"

# Also attribute the copied Qt6 plugin shared objects to their owning packages.
for pdir in $PLUGIN_SRCS; do
    for pfile in "$pdir"/*.so; do
        [ -e "$pfile" ] || continue
        pkg="$(pacman -Qoq "$pfile" 2>/dev/null || pacman -Qoq "$(readlink -f "$pfile")" 2>/dev/null || true)"
        if [ -n "$pkg" ]; then
            printf '%s\n' "$pkg" >> "$PKGS_LIST"
        fi
    done
done

# Copy shared Arch license texts (common/spdx) plus per-package license files
# and a summary manifest (PACKAGES.txt) for every bundled dependency.
for std_dir in common spdx; do
    if [ -d "/usr/share/licenses/$std_dir" ]; then
        cp -r "/usr/share/licenses/$std_dir" "$APPDIR/usr/share/licenses/system/"
    fi
done

sort -u "$PKGS_LIST" | while IFS= read -r pkg; do
    [ -n "$pkg" ] || continue
    if [ -d "/usr/share/licenses/$pkg" ]; then
        cp -r "/usr/share/licenses/$pkg" "$APPDIR/usr/share/licenses/system/"
    fi
    pacman -Qi "$pkg" 2>/dev/null | grep -E '^(Name|Version|Licenses|URL)[[:space:]]*:' >> "$APPDIR/usr/share/licenses/system/PACKAGES.txt" || true
    printf '\n' >> "$APPDIR/usr/share/licenses/system/PACKAGES.txt"
done

# Generate the AppRun entrypoint. When launched as a headless background daemon
# (no DISPLAY or WAYLAND_DISPLAY, e.g. under SteamOS Game Mode), default to the
# Qt "offscreen" QPA platform so HyperHDR starts without a display server.
printf '%s\n' \
    '#!/bin/sh' \
    'HERE="$(dirname "$(readlink -f "$0")")"' \
    'export LD_LIBRARY_PATH="$HERE/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"' \
    'export QT_PLUGIN_PATH="$HERE/usr/plugins"' \
    'if [ -z "$DISPLAY" ] && [ -z "$WAYLAND_DISPLAY" ] && [ -z "$QT_QPA_PLATFORM" ]; then' \
    '    export QT_QPA_PLATFORM=offscreen' \
    'fi' \
    'exec "$HERE/usr/bin/hyperhdr" "$@"' \
    > "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun"

# Minimal desktop entry required by appimagetool at the AppDir root.
printf '%s\n' \
    '[Desktop Entry]' \
    'Type=Application' \
    'Name=HyperHDR' \
    'Exec=hyperhdr' \
    'Icon=hyperhdr' \
    'Terminal=false' \
    'Categories=Utility;AudioVideo;' \
    > "$APPDIR/hyperhdr.desktop"

# Invoke the pre-extracted appimagetool squashfs-root directly so packaging works
# inside unprivileged containers without FUSE.
ARCH=x86_64 /workspace/appimagetool/squashfs-root/AppRun "$APPDIR" "$OUT_APPIMAGE"

