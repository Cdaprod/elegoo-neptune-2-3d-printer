#!/usr/bin/env bash
set -Eeuo pipefail
# Explicit operator installation. Does not touch printer or container services.
[[ $(id -u) != 0 ]] || { echo "Run as the desktop user" >&2; exit 1; }
src=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$HOME/.local/bin" "$units"
install -m 755 "$src/neptune-ops" "$HOME/.local/bin/.neptune-ops.new"
mv "$HOME/.local/bin/.neptune-ops.new" "$HOME/.local/bin/neptune-ops"
install -m 644 "$src/neptune-ops.service" "$units/neptune-ops.service"
systemctl --user daemon-reload
systemctl --user enable --now neptune-ops.service
systemctl --user restart neptune-ops.service
