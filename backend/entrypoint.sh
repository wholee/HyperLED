#!/bin/sh
set -e
mkdir -p /backend/out
cp -r /workspace/out/* /backend/out
echo "HyperHDR AppImage extracted to /backend/out."