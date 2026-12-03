"""OctoPrint-hosted, file-scoped layer checkpoint interception.

The archived G-code is never edited. Observatory supplies a verified execution
copy with @neptune_checkpoint markers before each following fabrication layer.
No marker is sent to firmware. This adapter is inert until explicitly armed for
the exact stage and OctoPrint-local filename. Parking remains capability-gated.
"""

import re
from math import isfinite
from threading import Lock

import flask
import octoprint.plugin
from octoprint.access.permissions import Permissions
from octoprint.events import Events

_STAGE = re.compile(r"[0-9a-f]{32}\Z")
_FILE = re.compile(r"[0-9a-f]{32}-[0-9a-f]{16}\.gcode\Z")


class CheckpointState:
    """Small in-memory state machine; restart never rearms a job."""

    def __init__(self):
        self.lock = Lock()
        self.stage = None
        self.filename = None
        self.checkpoints = set()
        self.consumed = set()
        self.active = False
        self.current_layer = 0
        self.layer_count = 0
        self.pause_reason = None
        self.generation = 0

    def arm(self, stage, filename, layer_count, checkpoints):
        if (
            not isinstance(stage, str)
            or not _STAGE.fullmatch(stage)
            or not isinstance(filename, str)
            or not _FILE.fullmatch(filename)
            or not isinstance(checkpoints, list)
            or not checkpoints
            or type(layer_count) is not int
            or layer_count < 2
            or any(type(layer) is not int or not 1 <= layer < layer_count for layer in checkpoints)
            or len(set(checkpoints)) != len(checkpoints)
        ):
            raise ValueError("Invalid file-scoped checkpoint policy")
        with self.lock:
            if self.active:
                raise ValueError("A print is already active")
            self.stage = stage
            self.filename = filename
            self.checkpoints = set(checkpoints)
            self.layer_count = layer_count
            self.consumed = set()
            self.current_layer = 0
            self.pause_reason = None
            self.generation += 1

    def begin(self, filename):
        with self.lock:
            self.active = bool(self.stage and filename == self.filename)
            if not self.active:
                self.stage = None
                self.filename = None
                self.checkpoints = set()
                self.layer_count = 0
            return self.active

    def boundary(self, stage, layer):
        """Consume at most once, before any following-layer command is read."""
        with self.lock:
            if not self.active or stage != self.stage or layer <= self.current_layer:
                return False
            self.current_layer = layer
            if layer not in self.checkpoints or layer in self.consumed:
                return False
            self.consumed.add(layer)
            self.pause_reason = "after_layer"
            return True

    def schedule(self, stage, layer):
        with self.lock:
            if not self.active or stage != self.stage or type(layer) is not int:
                raise ValueError("No matching active print")
            if not self.current_layer < layer < self.layer_count:
                raise ValueError("Checkpoint must follow the current completed layer")
            self.checkpoints.add(layer)

    def clear_future(self, stage):
        with self.lock:
            if not self.active or stage != self.stage:
                raise ValueError("No matching active print")
            self.checkpoints.clear()

    def finish(self):
        with self.lock:
            self.stage = None
            self.filename = None
            self.checkpoints = set()
            self.layer_count = 0
            self.active = False
            self.pause_reason = None
            self.generation += 1

    def snapshot(self):
        with self.lock:
            return {
                "stage_id": self.stage,
                "filename": self.filename,
                "active": self.active,
                "current_layer": self.current_layer,
                "layer_count": self.layer_count,
                "scheduled_after_layers": sorted(self.checkpoints - self.consumed),
                "consumed_after_layers": sorted(self.consumed),
                "pause_reason": self.pause_reason,
                "generation": self.generation,
            }


class NeptuneLayerInspectionPlugin(
    octoprint.plugin.SimpleApiPlugin,
    octoprint.plugin.EventHandlerPlugin,
    octoprint.plugin.SettingsPlugin,
):
    def __init__(self):
        self.state = CheckpointState()
        self.axes_relative = False
        self.extruder_relative = False
        self.paused_modes = None

    def get_settings_defaults(self):
        # No motion settings or commissioning approval are inferred from a
        # printer profile. These require a supervised machine-specific pass.
        return {
            "parking_commissioned": False,
            "park_x": None,
            "park_y": None,
            "z_lift": None,
            "retract_mm": None,
            "standby_c": None,
        }

    def parking_config(self):
        try:
            if not self._settings.get_boolean(["parking_commissioned"]):
                return None
            profile = self._printer_profile_manager.get_current()
            volume = profile["volume"]
            if (
                profile["extruder"]["count"] != 1
                or volume["origin"] != "lowerleft"
                or volume["formFactor"] != "rectangular"
            ):
                return None
            connection = self._printer.get_current_connection()
            if not str(connection[1]).startswith(("/dev/ttyUSB", "/dev/serial/")):
                return None
            comm = getattr(self._printer, "_comm", None)
            if comm is None or getattr(comm, "_log_position_on_pause", None) is not True:
                return None
            values = {
                key: self._settings.get([key])
                for key in ("park_x", "park_y", "z_lift", "retract_mm", "standby_c")
            }
            if any(type(value) not in (int, float) or not isfinite(value)
                   for value in values.values()):
                return None
            x, y = values["park_x"], values["park_y"]
            lift, retract, standby = (
                values["z_lift"], values["retract_mm"], values["standby_c"]
            )
            if not (
                0 <= x <= volume["width"]
                and 0 <= y <= volume["depth"]
                and 0 < lift <= min(20, volume["height"])
                and 0 <= retract <= 5
                and 0 <= standby <= 200
            ):
                return None
            return {**values, "height": float(volume["height"])}
        except (AttributeError, KeyError, TypeError, ValueError):
            return None

    def is_api_protected(self):
        return True

    def is_api_adminonly(self):
        return True

    def get_api_commands(self):
        return {
            "arm": ["stage_id", "filename", "layer_count", "checkpoints"],
            "schedule": ["stage_id", "after_layer"],
            "clear": ["stage_id"],
            "disarm": ["stage_id"],
        }

    def on_api_get(self, request):
        if not Permissions.MONITOR.can():
            flask.abort(403)
        parking = self.parking_config()
        return flask.jsonify(
            {
                "schema_version": 1,
                "host_adapter": True,
                "automatic_parking": parking is not None,
                "parking_commissioned": parking is not None,
                "motherboard_sd": False,
                **self.state.snapshot(),
            }
        )

    def on_api_command(self, command, data):
        if not Permissions.ADMIN.can():
            flask.abort(403)
        try:
            if command == "arm":
                if self._printer.is_printing() or self._printer.is_paused():
                    raise ValueError("Printer must be idle before arming")
                self.state.arm(
                    data["stage_id"], data["filename"], data["layer_count"],
                    data["checkpoints"],
                )
            elif command == "schedule":
                self.state.schedule(data["stage_id"], data["after_layer"])
            elif command == "clear":
                self.state.clear_future(data["stage_id"])
            elif command == "disarm":
                if self.state.snapshot()["stage_id"] != data["stage_id"]:
                    raise ValueError("Stage mismatch")
                self.state.finish()
            else:
                flask.abort(400)
        except (KeyError, ValueError, TypeError) as exc:
            flask.abort(409, description=str(exc))
        return flask.jsonify(self.state.snapshot())

    def on_event(self, event, payload):
        if event == Events.PRINT_STARTED:
            self.axes_relative = False
            self.extruder_relative = False
            self.paused_modes = None
            if (payload or {}).get("origin") != "local":
                self.state.finish()
            else:
                self.state.begin((payload or {}).get("name"))
        elif event == Events.PRINT_PAUSED:
            with self.state.lock:
                if self.state.active and self.state.pause_reason is None:
                    self.state.pause_reason = "manual"
        elif event == Events.PRINT_RESUMED:
            with self.state.lock:
                self.state.pause_reason = None
            self.paused_modes = None
        elif event in {Events.PRINT_DONE, Events.PRINT_FAILED, Events.PRINT_CANCELLED}:
            self.state.finish()
            self.paused_modes = None

    def track_modes(self, comm, phase, cmd, cmd_type, gcode, subcode=None,
                    tags=None, *args, **_kwargs):
        if phase != "queuing" or "source:file" not in (tags or set()):
            return
        if gcode == "G90":
            self.axes_relative = False
        elif gcode == "G91":
            self.axes_relative = True
        elif gcode == "M82":
            self.extruder_relative = False
        elif gcode == "M83":
            self.extruder_relative = True

    def parking_script(self, comm, script_type, script_name, *args, **kwargs):
        if script_type != "gcode" or not self.state.snapshot()["active"]:
            return None
        config = self.parking_config()
        if config is None:
            return None
        condition = (
            "pause_position is defined and pause_position.x is not none "
            "and pause_position.y is not none and pause_position.z is not none "
            "and pause_position.e is not none "
            f"and pause_position.z + {config['z_lift']} <= {config['height']}"
        )
        if script_name == "afterPrintPaused":
            self.paused_modes = (self.axes_relative, self.extruder_relative)
            lines = [
                "{% if " + condition + " %}",
                "G91", "M83",
                f"G1 E-{config['retract_mm']} F1800",
                f"G1 Z{config['z_lift']} F900",
                "G90",
                f"G1 X{config['park_x']} Y{config['park_y']} F3000",
                ("{% if pause_temperature is defined and 0 in pause_temperature "
                 "and pause_temperature[0].target is not none "
                 f"and pause_temperature[0].target > {config['standby_c']} %}}"),
                f"M104 S{config['standby_c']}",
                "{% endif %}",
                "{% endif %}",
            ]
            return None, "\n".join(lines)
        if script_name == "beforePrintResumed" and self.paused_modes is not None:
            axes, extruder = self.paused_modes
            lines = [
                "{% if " + condition + " %}",
                ("{% if pause_temperature is defined and 0 in pause_temperature "
                 "and pause_temperature[0].target is not none "
                 f"and pause_temperature[0].target > {config['standby_c']} %}}"),
                "M109 S{{ pause_temperature[0].target }}",
                "{% endif %}",
                "G90",
                "G1 X{{ pause_position.x }} Y{{ pause_position.y }} F3000",
                "G1 Z{{ pause_position.z }} F900",
                "M83",
                f"G1 E{config['retract_mm']} F1800",
                "G92 E{{ pause_position.e }}",
                "M83" if extruder else "M82",
                "G91" if axes else "G90",
                "{% if pause_position.f is not none %}G1 F{{ pause_position.f }}{% endif %}",
                "{% endif %}",
            ]
            return "\n".join(lines), None
        return None

    def checkpoint(self, comm, phase, command, parameters, tags=None, *args, **_kwargs):
        if phase != "queuing" or command.lower() != "neptune_checkpoint":
            return
        if "source:file" not in (tags or set()):
            return
        parts = parameters.split()
        if len(parts) != 2 or not _STAGE.fullmatch(parts[0]) or not parts[1].isdigit():
            return
        if self.state.boundary(parts[0], int(parts[1])):
            # OctoPrint's position-on-pause path queues M400, then M114 and
            # awaits the firmware response before running afterPrintPaused.
            # The file reader stops at this host command before the next layer.
            comm.setPause(
                True,
                tags={"source:plugin", "plugin:neptune_layer_inspection"},
            )


__plugin_name__ = "Neptune Layer Inspection"
__plugin_description__ = "File-scoped host checkpoints; parking requires separate commissioning."
__plugin_pythoncompat__ = ">=3.8,<4"


def __plugin_load__():
    global __plugin_implementation__, __plugin_hooks__
    __plugin_implementation__ = NeptuneLayerInspectionPlugin()
    __plugin_hooks__ = {
        "octoprint.comm.protocol.atcommand.queuing": __plugin_implementation__.checkpoint,
        "octoprint.comm.protocol.gcode.queuing": __plugin_implementation__.track_modes,
        "octoprint.comm.protocol.scripts": __plugin_implementation__.parking_script,
    }
