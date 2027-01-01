#!/usr/bin/env bash
set -Eeuo pipefail
root="$HOME/elegoo-neptune-2-3d-printer"
state="$HOME/.local/state/neptune-update"
export NEPTUNE_OBSERVATORY_ROOT="$root" NEPTUNE_UPDATE_UI=1
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if [[ -z ${WAYLAND_DISPLAY:-} ]]; then
  sockets=()
  for s in "$XDG_RUNTIME_DIR"/wayland-*; do
    [[ ! -S "$s" ]] || sockets+=("$s")
  done
  [[ ${#sockets[@]} == 1 ]] || { echo "Cannot identify Wayland display" >&2; exit 1; }
  export WAYLAND_DISPLAY="$(basename "${sockets[0]}")"
fi
source "$root/deploy/raspberry-pi/profiles/waveshare-7.9.env"
export NEPTUNE_KIOSK_PATH="${NEPTUNE_KIOSK_PATH:-$KIOSK_PATH}"
exec "$HOME/.local/share/neptune-kiosk/venv/bin/python" "$state/authenticated.py"
