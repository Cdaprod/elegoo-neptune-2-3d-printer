# Native layer inspection checkpoints

PR #60 targets PR #57's Print Bay workspace branch. This is a software implementation;
parking has not been physically commissioned on the Neptune 2.

The Print Bay defaults to a checkpoint after layer 1 for a multi-layer G-code
artifact. The operator may choose another completed layer before the final one or
turn inspection off. A one-layer artifact defaults to uninterrupted printing. The
original SHA-256 object and its bytes remain unchanged. For an inspection job,
Observatory archives a separate, linked execution copy with OctoPrint-only
`@neptune_checkpoint` commands before each following explicit fabrication layer.
The stage policy records the original SHA, execution SHA, exact OctoPrint filename,
and eventual print execution ID. Consumed checkpoints and operator edits are
appended to the existing execution event history.

The OctoPrint plugin only arms for the exact staged local file. Its host command
hook consumes a marker once and calls OctoPrint's own `setPause`; OctoPrint queues
M400 and M114 before running `afterPrintPaused` when position logging is enabled.
Commissioned scripts retract, lift within the configured Z limit, park, lower the
nozzle target to standby, then on explicit resume restore target temperature,
position, extrusion state, positioning modes, and feedrate. The adapter never
opens a serial connection or handles motherboard SD execution. It does not rearm
after process restart. A missing M114 position prevents the parking script from
running, leaving the print paused for operator recovery.

`GET /api/fabrication/inspection/capabilities` reads the installed adapter and
reports scheduled pause and parking only when its machine-specific commissioning
settings and OctoPrint position-on-pause configuration are valid. Enabled
inspection start returns 409 before any print command otherwise. The active
inspector endpoint verifies the live local job's SHA-1 against the archived
execution copy before displaying or editing a checkpoint. The existing Pause,
Resume, and Cancel controls remain the physical command path.

## Commissioning gate

The plugin defaults `parking_commissioned=false` and has no park coordinates or
thermal settings. An attended physical commissioning pass must establish safe
X/Y parking coordinates, Z lift, retract amount, standby temperature, M114
position capture, host pause timing, restoration in absolute and relative modes,
and cancellation recovery. Do not enable the plugin flag based on a profile or
computer simulation alone. The first real inspection print and any physical
motion require explicit operator authorization.

The immediate standby setting is implemented; a timed heater-off policy is not.
No automatic resume is implemented. A failed position capture or disconnection
requires operator inspection of OctoPrint and the machine before any resume.

OctoPrint references: [G-code scripts](https://docs.octoprint.org/en/main/features/gcode_scripts.html),
[plugin hooks](https://docs.octoprint.org/en/main/plugins/hooks.html).
