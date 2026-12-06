#!/usr/bin/env bash
set -euo pipefail

CLI_LOCATION="$(pwd)/.vscode/cli"
TMP_DIR="/tmp/decky-$(id -u)"

echo "Building plugin in $(pwd)"

if docker info >/dev/null 2>&1; then
    "$CLI_LOCATION/decky" plugin build -t "$TMP_DIR" "$(pwd)"
else
    printf "Docker is not accessible as %s; requesting sudo.\n" "$(whoami)"
    sudo -E "$CLI_LOCATION/decky" plugin build "$(pwd)"
    sudo chown -R "$(id -u):$(id -g)" "$(pwd)"
fi