FROM ghcr.io/steamdeckhomebrew/holo-base:latest

ARG HYPERHDR_VERSION=v22.0.0.0
ARG CUSTOM_APPIMAGE_NAME=HyperHDR-custom.AppImage
ARG NORMAL_APPIMAGE_NAME=HyperHDR.AppImage

RUN pacman -Syu --noconfirm \
    alsa-lib \
    base-devel \
    ca-certificates \
    cmake \
    desktop-file-utils \
    git \
    gtk3 \
    libayatana-appindicator \
    libdrm \
    libftdi \
    libglvnd \
    libjpeg-turbo \
    libpipewire \
    libusb \
    libx11 \
    libxext \
    libxrandr \
    libxrender \
    mesa \
    openssl \
    pipewire \
    qt6-base \
    qt6-serialport \
    qt6-tools \
    sdbus-cpp \
    systemd-libs \
    wayland \
    wget \
    xz \
    zstd && \
    rm -rf /var/cache/pacman/pkg/*

WORKDIR /workspace/src
RUN git clone --recursive --shallow-submodules --depth 1 --branch "${HYPERHDR_VERSION}" \
    https://github.com/awawa-dev/HyperHDR.git hyperhdr

# Download and extract appimagetool once for both AppImage builds
RUN set -e && \
    mkdir -p /workspace/appimagetool /workspace/out && \
    cd /workspace/appimagetool && \
    wget -qO /workspace/appimagetool/appimagetool \
        https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage && \
    chmod +x /workspace/appimagetool/appimagetool && \
    /workspace/appimagetool/appimagetool --appimage-extract && \
    rm -f /workspace/appimagetool/appimagetool

COPY stage-appdir-deps.sh /workspace/stage-appdir-deps.sh
RUN chmod +x /workspace/stage-appdir-deps.sh

WORKDIR /workspace/src/hyperhdr

# 1. Build and package unpatched (normal) HyperHDR -> /workspace/out/HyperHDR.AppImage
RUN set -e && \
    mkdir -p build-normal && cd build-normal && \
    cmake .. -DCMAKE_BUILD_TYPE=Release \
             -DUSE_SHARED_LIBS=OFF \
             -DENABLE_PIPEWIRE=ON \
             -DENABLE_PIPEWIRE_EGL=ON \
             -DENABLE_X11=ON \
             -DENABLE_FRAMEBUFFER=ON \
             -DENABLE_CEC=OFF \
             -DENABLE_MQTT=OFF \
             -DENABLE_SOUNDCAPLINUX=OFF \
             -DENABLE_V4L2=ON \
             -DUSE_SYSTEM_MQTT_LIBS=OFF \
             -DUSE_SYSTEM_FLATBUFFERS_LIBS=OFF \
             -DENABLE_PROTOBUF=ON \
             -DENABLE_POWER_MANAGEMENT=ON \
             -DENABLE_SYSTRAY=ON \
             -DUSE_STATIC_QT_PLUGINS=OFF \
             -DUSE_EMBEDDED_WEB_RESOURCES=ON && \
    make -j"$(nproc)" && \
    cd /workspace/src/hyperhdr && \
    STAGE=/workspace/appimage-stage-normal && \
    APPDIR="$STAGE/HyperHDR.AppDir" && \
    mkdir -p "$APPDIR/usr/bin" && \
    cp build-normal/bin/hyperhdr "$APPDIR/usr/bin/" && \
    /workspace/stage-appdir-deps.sh "$APPDIR" "/workspace/out/${NORMAL_APPIMAGE_NAME}" && \
    rm -rf "$STAGE" /workspace/src/hyperhdr/build-normal

# 2. Apply HyperLED patches in alphabetical order (0000 LUT export/fallback, loopback token admin auth, live FlatBuffers HDR toggle, and streamlined Web UI)
COPY patches /workspace/patches
RUN set -e && \
    for p in /workspace/patches/*.patch; do git apply "$p"; done

# Build and package patched (custom) HyperHDR -> /workspace/out/HyperHDR-custom.AppImage
# LUT bundling details:
#   - Run 'hyperhdr --export-lut -u "$STAGE/lut"' to generate HyperHDR's default 144 MiB BT.2020 PQ -> sRGB LUT at build time.
#   - Compress it with zstd (-19) to '$APPDIR/usr/bin/lut_lin_tables.3d.zst' (~15.5 MiB) right next to
#     '$APPDIR/usr/bin/hyperhdr' and verify stream integrity with 'zstd -t'.
#   - FlatBuffersServer::loadLutFile() searches '<userdata>/flat_lut_lin_tables.3d(.zst)' and
#     '<userdata>/lut_lin_tables.3d(.zst)' BEFORE 'QCoreApplication::applicationDirPath()/lut_lin_tables.3d(.zst)'
#     ('$APPDIR/usr/bin/lut_lin_tables.3d.zst'), so HyperHDR loads the bundled LUT in ~40-100 ms out of the box
#     while still allowing any user-calibrated or Web UI-downloaded LUT in '<runtime>/hyperhdr/' to override it.
RUN set -e && \
    mkdir -p build-custom && cd build-custom && \
    cmake .. -DCMAKE_BUILD_TYPE=Release \
             -DUSE_SHARED_LIBS=OFF \
             -DENABLE_PIPEWIRE=OFF \
             -DENABLE_PIPEWIRE_EGL=OFF \
             -DENABLE_X11=OFF \
             -DENABLE_FRAMEBUFFER=OFF \
             -DENABLE_CEC=OFF \
             -DENABLE_MQTT=OFF \
             -DENABLE_SOUNDCAPLINUX=OFF \
             -DENABLE_V4L2=OFF \
             -DUSE_SYSTEM_MQTT_LIBS=OFF \
             -DUSE_SYSTEM_FLATBUFFERS_LIBS=OFF \
             -DENABLE_PROTOBUF=ON \
             -DENABLE_POWER_MANAGEMENT=ON \
             -DENABLE_SYSTRAY=OFF \
             -DUSE_STATIC_QT_PLUGINS=OFF \
             -DUSE_EMBEDDED_WEB_RESOURCES=ON && \
    make -j"$(nproc)" && \
    cd /workspace/src/hyperhdr && \
    STAGE=/workspace/appimage-stage-custom && \
    APPDIR="$STAGE/HyperHDR.AppDir" && \
    mkdir -p "$APPDIR/usr/bin" "$STAGE/lut" /workspace/out && \
    cp build-custom/bin/hyperhdr "$APPDIR/usr/bin/" && \
    cp LICENSE /workspace/out/LICENSE-HyperHDR && \
    cp 3RD_PARTY_LICENSES /workspace/out/3RD_PARTY_LICENSES-HyperHDR && \
    QT_QPA_PLATFORM=offscreen ./build-custom/bin/hyperhdr --export-lut -u "$STAGE/lut" && \
    zstd -19 -T0 --rm "$STAGE/lut/lut_lin_tables.3d" -o "$APPDIR/usr/bin/lut_lin_tables.3d.zst" && \
    zstd -t "$APPDIR/usr/bin/lut_lin_tables.3d.zst" && \
    test -s "$APPDIR/usr/bin/lut_lin_tables.3d.zst" && \
    /workspace/stage-appdir-deps.sh "$APPDIR" "/workspace/out/${CUSTOM_APPIMAGE_NAME}" && \
    rm -rf "$STAGE" /workspace/appimagetool /workspace/src/hyperhdr /workspace/patches /workspace/stage-appdir-deps.sh
    
# Build PipeWire/EGL + Desktop (X11 / Wayland portal) frame-grabber into /workspace/out
COPY bridge /workspace/src/bridge
RUN gcc -O2 -Wall -Wextra /workspace/src/bridge/*.c \
    -o /workspace/out/hyperled-bridge \
    $(pkg-config --cflags --libs libpipewire-0.3 libdrm egl glesv2 wayland-client x11 xext libsystemd)

WORKDIR /workspace/out
COPY entrypoint.sh /backend/entrypoint.sh
RUN chmod +x /backend/entrypoint.sh
ENTRYPOINT ["/backend/entrypoint.sh"]