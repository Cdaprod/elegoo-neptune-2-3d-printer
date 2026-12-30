"""Read-only, bounded printer communication capture for Neptune Observatory.

OctoPrint retains exclusive ownership of the printer connection.
The send/receive hooks only append to an in-memory ring; they neither
write G-code nor modify any incoming firmware response.
"""

from collections import deque
from datetime import datetime, timezone
from threading import Lock
import re
import uuid

import flask
import octoprint.plugin
from octoprint.access.permissions import Permissions


_REDACT = re.compile(
    r"(?i)(\b(?:authorization|api[_-]?key|password|token|secret)\b\s*[:=]\s*)"
    r"(?!\[REDACTED\])(?:[^\s,;]+)"
)


class NeptuneTerminalPlugin(octoprint.plugin.SimpleApiPlugin, octoprint.plugin.EventHandlerPlugin):
    """In-memory serial console; no file I/O or socket I/O in comm hooks."""

    def __init__(self):
        self._events = deque(maxlen=500)
        self._sequence = 0
        self._lock = Lock()
        self._connection_epoch = None
        self._reference_epoch = None
        self._homed_axes = set()
        self._pending_home = set()

    def on_event(self, event, payload):
        # Invalidate mode evidence across reconnects; never issue commands here.
        from octoprint.events import Events

        if event in (Events.CONNECTING, Events.DISCONNECTING, Events.DISCONNECTED,
                     Events.ERROR, Events.CONNECTED, Events.PRINTER_RESET, Events.POWER_OFF, Events.E_STOP):
            with self._lock:
                self._events.clear()
                if event in (Events.CONNECTING, Events.DISCONNECTING, Events.DISCONNECTED, Events.ERROR):
                    self._connection_epoch = None
                elif event == Events.CONNECTED:
                    self._connection_epoch = uuid.uuid4().hex
                self._reference_epoch = uuid.uuid4().hex if self._connection_epoch else None
                self._homed_axes.clear()
                self._pending_home.clear()

    def is_api_protected(self):
        return True

    def is_api_adminonly(self):
        return False

    def get_api_commands(self):
        # No POST actions. This plugin cannot send printer commands.
        return {}

    def _capture(self, direction, raw):
        if not isinstance(raw, str) or not raw:
            return
        # Only bounded formatting and an in-memory append in the comm thread.
        message = _REDACT.sub(r"\1[REDACTED]", raw.strip()[:600])
        if not message:
            return
        with self._lock:
            if direction == 'send':
                # Only a completed G28 in this connection supplies homing evidence.
                self._pending_home.clear()
                if re.match(r'^(?:G28|G92|M18|M84|M112|M999)(?:\s|$)', message, re.I):
                    self._reference_epoch = uuid.uuid4().hex
                    if not re.match(r'^G28(?:\s|$)', message, re.I):
                        self._homed_axes.clear()
                home = re.match(r'^G28(?:\s+(.*))?$', message, re.I)
                if home:
                    args = home.group(1)
                    axes = set('xyz') if not args else {
                        m.group(1).lower() for m in re.finditer(
                            r'(?:^|\s)([XYZ])(?:[-+]?\d+(?:\.\d+)?)?(?=\s|$)', args, re.I
                        )
                    }
                    if not axes:
                        self._homed_axes.clear()
                    else:
                        self._homed_axes.difference_update(axes)
                    self._pending_home.update(axes)
            elif self._pending_home:
                if re.match(r'^ok(?:\s|$)', message, re.I):
                    self._homed_axes.update(self._pending_home)
                    self._pending_home.clear()
                elif message.lower().startswith(('error:', '!!', 'unknown command')):
                    self._pending_home.clear()
            self._sequence += 1
            self._events.append(
                {
                    "sequence": self._sequence,
                    "direction": direction,
                    "text": ("Send: " if direction == "send" else "Recv: ") + message,
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                    "source": "octoprint_live_terminal_hook",
                }
            )

    def sent(self, comm_instance, phase, cmd, cmd_type, gcode, *args, **kwargs):
        try:
            self._capture("send", cmd)
        except Exception:
            # Monitoring must never interfere with printing.
            pass
        return None

    def received(self, comm_instance, line, *args, **kwargs):
        try:
            self._capture("recv", line)
        except Exception:
            pass
        # Critical: returning None would suppress firmware replies in OctoPrint.
        return line

    def on_api_get(self, request):
        if not Permissions.STATUS.can():
            flask.abort(403)
        try:
            limit = int(request.args.get("limit", "250"))
        except (TypeError, ValueError):
            flask.abort(400)
        if not 1 <= limit <= 500:
            flask.abort(400)
        with self._lock:
            latest = list(self._events)[-limit:]
            sequence = self._sequence
            epoch = self._connection_epoch
            reference_epoch = self._reference_epoch
            homed_axes = sorted(self._homed_axes)
        return flask.jsonify(
            {
                "status": "available",
                "source": "octoprint_live_terminal_hook",
                "events": latest,
                "limit": limit,
                "latest_sequence": sequence,
                "connection_epoch": epoch,
                "reference_epoch": reference_epoch,
                "homed_axes_acknowledged": homed_axes,
                "note": (
                    "Captured directly from OctoPrint's send/receive hooks "
                    "since the Neptune Terminal plugin was loaded. "
                    "No printer commands are issued by this API."
                ),
            }
        )


__plugin_name__ = "Neptune Observatory Terminal"
__plugin_description__ = "Bounded, read-only OctoPrint serial communications bridge."
__plugin_pythoncompat__ = ">=3.8,<4"


def __plugin_load__():
    global __plugin_implementation__
    global __plugin_hooks__
    __plugin_implementation__ = NeptuneTerminalPlugin()
    __plugin_hooks__ = {
        "octoprint.comm.protocol.gcode.sent": __plugin_implementation__.sent,
        "octoprint.comm.protocol.gcode.received": __plugin_implementation__.received,
    }
