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

# Deliberate release interlock: do not remove until all native resume entry
# points, including firmware actions, are covered and tested on installed host.
NATIVE_RESUME_INTERLOCK_IMPLEMENTED = False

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
        self.local_filename = None
        self.pause_mode = "inspection"
        self.park_state = "idle"
        self.park_generation = 0
        self.pause_config = None
        self.service_invalidated = False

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
            "off_bed_verified": False,
            "native_resume_guard_verified": False,
            "cleaning_commissioned": False,
            "maintenance_commissioned": False,
            "purge_mm": None,
            "wipe_z": None,
            "wipe_end_x": None,
            "wipe_end_y": None,
            "maintenance_z": None,
        }

    def parking_config(self):
        try:
            if not NATIVE_RESUME_INTERLOCK_IMPLEMENTED:
                return None
            if not all(
                self._settings.get_boolean([key])
                for key in (
                    "parking_commissioned",
                    "off_bed_verified",
                    "native_resume_guard_verified",
                )
            ):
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
            if any(
                type(value) not in (int, float) or not isfinite(value) for value in values.values()
            ):
                return None
            x, y = values["park_x"], values["park_y"]
            lift, retract, standby = (values["z_lift"], values["retract_mm"], values["standby_c"])
            if not (
                0 <= x <= volume["width"]
                and 0 <= y <= volume["depth"]
                and 0 < lift <= min(20, volume["height"])
                and 0 <= retract <= 5
                and 0 <= standby <= 200
            ):
                return None
            if x == 0 and y == 0:
                return None
            return {
                **values,
                "height": float(volume["height"]),
                "width": float(volume["width"]),
                "depth": float(volume["depth"]),
            }
        except (AttributeError, KeyError, TypeError, ValueError):
            return None

    def service_config(self, mode, base=None):
        """Optional automation shares the same commissioned park and snapshot."""
        base = base if base is not None else self.parking_config()
        if base is None or mode not in {"inspection", "cleaning", "maintenance"}:
            return None
        result = dict(base)
        if mode == "inspection":
            return result
        try:
            if not self._settings.get_boolean([mode + "_commissioned"]):
                return None
            keys = (
                ("purge_mm", "wipe_z", "wipe_end_x", "wipe_end_y")
                if mode == "cleaning"
                else ("maintenance_z",)
            )
            values = {key: self._settings.get([key]) for key in keys}
            if any(type(v) not in (int, float) or not isfinite(v) for v in values.values()):
                return None
            if mode == "cleaning":
                if not (
                    0 <= values["purge_mm"] <= 20
                    and 0 < values["wipe_z"] < base["height"]
                    and 0 <= values["wipe_end_x"] <= base["width"]
                    and 0 <= values["wipe_end_y"] <= base["depth"]
                    and 0
                    < (
                        (values["wipe_end_x"] - base["park_x"]) ** 2
                        + (values["wipe_end_y"] - base["park_y"]) ** 2
                    )
                    <= 40**2
                ):
                    return None
            elif not 0 < values["maintenance_z"] < base["height"]:
                return None
            result.update(values)
            return result
        except (KeyError, TypeError, ValueError, AttributeError):
            return None

    def service_status(self, parking):
        modes = (
            [
                mode
                for mode in ("inspection", "cleaning", "maintenance")
                if self.service_config(mode, parking) is not None
            ]
            if parking
            else []
        )
        return {
            "filename": self.local_filename,
            "available_modes": modes,
            "mode": self.pause_mode,
            "state": self.park_state,
            "resume_blocked": (
                self.service_invalidated
                or self.park_state in {"parking", "blocked"}
                or (self.pause_config is not None and parking is None)
            ),
        }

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
            "prepare_pause": ["filename", "mode"],
            "invalidate_resume": ["filename"],
        }

    def on_api_get(self, request):
        if not Permissions.MONITOR.can():
            flask.abort(403)
        parking = self.parking_config()
        return flask.jsonify(
            {
                "schema_version": 1,
                "host_adapter": True,
                "native_resume_interlock_implemented": NATIVE_RESUME_INTERLOCK_IMPLEMENTED,
                "automatic_parking": parking is not None,
                "parking_commissioned": parking is not None,
                "motherboard_sd": False,
                "service": self.service_status(parking),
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
                    data["stage_id"],
                    data["filename"],
                    data["layer_count"],
                    data["checkpoints"],
                )
            elif command == "schedule":
                self.state.schedule(data["stage_id"], data["after_layer"])
            elif command == "clear":
                self.state.clear_future(data["stage_id"])
            elif command == "prepare_pause":
                if (
                    data["filename"] != self.local_filename
                    or not self.local_filename
                    or not self._printer.is_printing()
                    or self._printer.is_paused()
                    or self.service_config(data["mode"]) is None
                ):
                    raise ValueError("Exact local print and commissioned pause mode required")
                self.pause_mode = data["mode"]
            elif command == "invalidate_resume":
                if (
                    not self.local_filename
                    or data["filename"] != self.local_filename
                    or not self._printer.is_paused()
                ):
                    raise ValueError("Exact paused local print required")
                self.service_invalidated = True
                self.park_state = "blocked"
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
            self.local_filename = None
            self.pause_mode = "inspection"
            self.park_state = "idle"
            self.pause_config = None
            self.service_invalidated = False
            if (payload or {}).get("origin") != "local":
                self.state.finish()
            else:
                self.local_filename = (payload or {}).get("path") or (payload or {}).get("name")
                self.state.begin(self.local_filename)
        elif event == Events.PRINT_PAUSED:
            with self.state.lock:
                if self.state.active and self.state.pause_reason is None:
                    self.state.pause_reason = "manual"
        elif event == Events.PRINT_RESUMED:
            with self.state.lock:
                self.state.pause_reason = None
            self.paused_modes = None
            self.pause_config = None
            self.pause_mode = "inspection"
            self.park_state = "idle"
        elif event in {Events.PRINT_DONE, Events.PRINT_FAILED, Events.PRINT_CANCELLED}:
            self.state.finish()
            self.paused_modes = None
            self.local_filename = None
            self.pause_config = None
            self.pause_mode = "inspection"
            self.park_state = "idle"
            self.service_invalidated = False

    def track_modes(
        self, comm, phase, cmd, cmd_type, gcode, subcode=None, tags=None, *args, **_kwargs
    ):
        if phase != "queuing":
            return
        if "source:file" not in (tags or set()):
            # External position/thermal/motor changes during a managed pause
            # invalidate restoration; the commissioning tests must verify tags.
            if (
                self.park_state == "ready"
                and "source:script" not in (tags or set())
                and gcode
                in {
                    "G0",
                    "G1",
                    "G28",
                    "G90",
                    "G91",
                    "G92",
                    "M18",
                    "M84",
                    "M82",
                    "M83",
                    "M104",
                    "M109",
                }
            ):
                self.service_invalidated = True
                self.park_state = "blocked"
            return
        if gcode == "G90":
            self.axes_relative = False
            self.extruder_relative = False
        elif gcode == "G91":
            self.axes_relative = True
            self.extruder_relative = True
        elif gcode == "M82":
            self.extruder_relative = False
        elif gcode == "M83":
            self.extruder_relative = True

    def parking_script(self, comm, script_type, script_name, *args, **kwargs):
        if script_type != "gcode" or not self.local_filename:
            return None
        if script_name == "afterPrintPaused":
            config = self.service_config(self.pause_mode)
            if config is None:
                if self.state.snapshot()["active"] or self.pause_mode != "inspection":
                    self.park_state = "blocked"
                return None
            self.paused_modes = (self.axes_relative, self.extruder_relative)
            self.pause_config = dict(config)
            self.park_generation += 1
            self.park_state = "parking"
            generation = self.park_generation
            target = f"pause_position.z + {config['z_lift']}"
            if self.pause_mode == "maintenance":
                target = f"[pause_position.z + {config['z_lift']}, {config['maintenance_z']}] | max"
            if self.pause_mode == "cleaning":
                target = f"[pause_position.z + {config['z_lift']}, {config['wipe_z']}] | max"
            condition = (
                "pause_position is defined and pause_position.x is not none "
                "and pause_position.y is not none and pause_position.z is not none "
                "and pause_position.e is not none and pause_position.f is not none "
                f"and 0 <= pause_position.x <= {config['width']} "
                f"and 0 <= pause_position.y <= {config['depth']} "
                f"and 0 <= pause_position.z and ({target}) <= {config['height']} "
                "and pause_temperature is defined and 0 in pause_temperature "
                "and pause_temperature[0].target is not none "
                "and pause_temperature[0].target >= 180"
            )
            lines = [
                "{% if " + condition + " %}",
                "G91",
                "M83",
                f"G1 E-{config['retract_mm']} F1800",
                "G90",
                "G1 Z{{ " + target + " }} F300",
                f"G1 X{config['park_x']} Y{config['park_y']} F3000",
            ]
            if self.pause_mode == "cleaning":
                lines += [
                    "M109 S{{ pause_temperature[0].target }}",
                    f"G1 Z{config['wipe_z']} F300",
                    "M83",
                    f"G1 E{config['purge_mm'] + config['retract_mm']} F120",
                    f"G1 X{config['wipe_end_x']} Y{config['wipe_end_y']} F600",
                    f"G1 X{config['park_x']} Y{config['park_y']} F600",
                    f"G1 E-{config['retract_mm']} F1800",
                    "G1 Z{{ " + target + " }} F300",
                ]
            lines += [
                (f"{{% if pause_temperature[0].target > {config['standby_c']} %}}"),
                f"M104 S{config['standby_c']}",
                "{% endif %}",
                "M400",
                f"@neptune_park_ready {generation}",
                "{% else %}",
                f"@neptune_park_blocked {generation}",
                "{% endif %}",
            ]
            return None, "\n".join(lines)
        if script_name == "beforePrintResumed" and self.pause_config is not None:
            if self.park_state != "ready" or self.service_invalidated or self.paused_modes is None:
                # Observatory rejects resume before reaching this hook.
                # Direct OctoPrint bypass remains a commissioning blocker.
                return None
            config = self.pause_config
            if self.parking_config() is None:
                self.park_state = "blocked"
                return None
            axes, extruder = self.paused_modes
            lines = [
                "M109 S{{ pause_temperature[0].target }}",
                "G90",
                "G1 X{{ pause_position.x }} Y{{ pause_position.y }} F3000",
                "G1 Z{{ pause_position.z }} F300",
                "M83",
                f"G1 E{config['retract_mm']} F1800",
                "G92 E{{ pause_position.e }}",
                "G91" if axes else "G90",
                "M83" if extruder else "M82",
                "G1 F{{ pause_position.f }}",
                "M400",
            ]
            return "\n".join(lines), None
        return None

    def park_marker(self, comm, phase, command, parameters, tags=None, *args, **kwargs):
        if phase != "sending" or command.lower() not in {
            "neptune_park_ready",
            "neptune_park_blocked",
        }:
            return
        if "source:file" in (tags or set()) or parameters.strip() != str(self.park_generation):
            return
        if self.park_state == "parking":
            self.park_state = "ready" if command.lower() == "neptune_park_ready" else "blocked"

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
        "octoprint.comm.protocol.atcommand.sending": __plugin_implementation__.park_marker,
        "octoprint.comm.protocol.gcode.queuing": __plugin_implementation__.track_modes,
        "octoprint.comm.protocol.scripts": __plugin_implementation__.parking_script,
    }
