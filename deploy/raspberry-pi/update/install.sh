#!/usr/bin/env bash
set -Eeuo pipefail
# Run as the desktop user after preparing a candidate. Does not deploy it.
[[ $(id -u) != 0 ]] || { echo "Run as the desktop user" >&2; exit 1; }
src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
state="$HOME/.local/state/neptune-update"
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
override="$units/neptune-kiosk.service.d/90-update.conf"
[[ -f "$state/plan.json" ]] || { echo "Prepare a candidate first" >&2; exit 1; }
python3 -c 'import json,sys; assert json.load(open(sys.argv[1]))["status"] in ("ready","deferred")' "$state/plan.json"
[[ ! -e "$override" ]] || { echo "Existing kiosk override; review before replacing" >&2; exit 1; }
umask 077
mkdir -p "$units" "$(dirname "$override")"
for file in supervisor.py index.html app.js style.css launch-kiosk.sh; do
  install -m 600 "$src/$file" "$state/$file"
done
install -m 600 "$src/../kiosk/authenticated.py" "$state/authenticated.py"
install -m 600 "$src/../kiosk/update-overlay.js" "$state/update-overlay.js"
install -m 600 "$src/neptune-update.service" "$units/neptune-update.service"
cat > "$override" <<'EOF'
[Service]
ExecStart=
ExecStart=/bin/bash %h/.local/state/neptune-update/launch-kiosk.sh
EOF
systemctl --user daemon-reload
systemctl --user enable --now neptune-update.service
systemctl --user is-active --quiet neptune-update.service
systemctl --user restart neptune-kiosk.service
