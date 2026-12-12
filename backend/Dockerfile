FROM debian:bookworm-slim

ARG TARGET_ARCH=x86_64
ARG CUSTOM_APPIMAGE_NAME=HyperHDR-custom.AppImage

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    python3 && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /workspace
COPY artifacts.lock.json /workspace/artifacts.lock.json
COPY fetch_locked_artifacts.py /workspace/fetch_locked_artifacts.py
RUN python3 /workspace/fetch_locked_artifacts.py "${TARGET_ARCH}" "${CUSTOM_APPIMAGE_NAME}" && \
    rm -f /workspace/artifacts.lock.json /workspace/fetch_locked_artifacts.py

WORKDIR /workspace/out
COPY entrypoint.sh /backend/entrypoint.sh
RUN chmod +x /backend/entrypoint.sh
ENTRYPOINT ["/backend/entrypoint.sh"]
