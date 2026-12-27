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

## Unified native pause service — commissioning extension

The native Pause button and layer checkpoint share one saved position. Ordinary
OctoPrint-local prints can use the same park lifecycle after commissioning.
Print Bay adds a compact Pause options menu: inspection park, pause + clean,
maintenance park and existing layer scheduling. Service modes are independently
capability-gated and use the existing exact-job control endpoint. A cleaning
mode adds bounded purge/wipe to the post-pause script; maintenance raises to at
least the measured service height. Resume uses the original position and Marlin
mode order (G90/G91 before M82/M83). No nozzle replacement or motor release is
permitted during resumable maintenance. External motion, motor or heater changes
invalidate the Observatory restoration gate; cancel and recover locally.

**Release blocker:** `NATIVE_RESUME_INTERLOCK_IMPLEMENTED = False` intentionally
prevents all physical parking, even if settings are set true. The Observatory
resume guard and host-script markers are candidates, not a proven universal
interlock. Before removing the release gate, implement and verify protection of
native OctoPrint UI/API, firmware action commands, plugin resume paths, lost
position, disconnect/restart, stepper timeout and failed restoration. Verify
M400/host marker ordering and actual installed OctoPrint Jinja context. Do not
interpret the marker as physical proof without an attended trial. No automated
motion or production deployment is authorized. Do not simply toggle settings or
remove the constant to bypass unfinished safety work.

### Machine-specific profile (all measurements required; no guessed coordinates)

```yaml
plugins:
  neptune_layer_inspection:
    parking_commissioned: false
    off_bed_verified: false
    native_resume_guard_verified: false
    park_x: null
    park_y: null
    z_lift: null
    retract_mm: null
    standby_c: null
    cleaning_commissioned: false
    purge_mm: null
    wipe_z: null
    wipe_end_x: null
    wipe_end_y: null
    maintenance_commissioned: false
    maintenance_z: null
```

- Operator confirmed Marlin, front-left off-bed preference, and Orca → Print Bay → verify → print workflow. Confirm actual USB host streaming.
- Measure reachable off-bed station, safe bed/carriage swept envelope, waste catch and brush path. Keep within verified profile bounds; never disable endstops.
- Confirm safe clearance including tall prints, temperature/retraction, and service height. No arbitrary homing during a paused print.
- Verify no competing scripts, motor holding, thermal timeout policy, and emergency cancellation. Timed heater shutdown and pre-resume purge/wipe remain follow-up work.
- Run unit tests, real OctoPrint integration and 1280×400 browser regressions before a supervised sacrificial print.

### Wide appliance presentation refinement

The existing cards, masked artwork, gradients and three Print Bay workspaces are retained. HMI-only near-black neutral surfaces use cyan for selection/navigation, vivid orange for service and inspection, green for start/resume and red for failures. Existing desktop styling is unchanged. The pause options popover uses the available width for service and checkpoint columns, with 44px action targets. Incoming jobs, archived executables and CAD plates use explicit page navigation rather than scrolling, preserving the selected job review and limiting displayed CAD previews. Browser geometry assertions cover the shorter 1280×240 fixture as well as the 1280×400 parent HMI. These are presentation changes only; physical commissioning remains locked.

## Multi-plate preflight integration (PR #64)

The dedicated full-width review is bound to the exact resolved executable, not
package geometry or the selected filename alone. Layer metadata and inspection
capability reads each have a ten-second deadline. Failed or invalid responses
inhibit inspection-enabled start; Retry inspection diagnostics repeats only
read operations and retains the current review and readiness acknowledgments.
A stale response from another review cannot authorize this stage. A single-layer
artifact defaults to uninterrupted printing. An operator may explicitly disable
inspection for an ordinary print, subject to all remaining readiness and server
control gates. Queue refresh failure inhibits start independently of inspection.
The native resume release blocker and physical commissioning requirements above
remain unchanged. Browser fixtures are simulated and not commissioning evidence.

### Print Bay operator flow and pause notice

Review & Print opens the build-plate selector. A standalone G-code file is
shown as one executable, without inferring a source plate number. A recorded
source relationship must match the exact executable before it is used.
Review selected G-code opens the full width preflight; it sends no printer
command. The four readiness checks and current execution capabilities still
gate Confirm & Start Print.

Inspection diagnostics request a compact layer summary and retain a bounded
cache by verified artifact hash. If the host cannot honor inspection, the
review explains the blocker and offers **Use uninterrupted print**. This
explicitly clears the inspection choice; it does not start a print.

Fresh telemetry for a verified paused local job opens a small notice in Print
Bay. Elsewhere the HMI shows a Print paused button that opens the notice.
Resume requires an explicit attendance and clear-travel acknowledgment;
cancellation has a separate confirmation. Both use the existing exact-job
control path and recheck telemetry. Closing the notice does not resume.
A request with an uncertain outcome is not automatically retried.

The OctoPrint image installs bundled Neptune plugins into the active
`/octoprint/octoprint/plugins` directory at startup. The layer plugin's
native resume interlock and machine-specific commissioning still gate
scheduled inspection and parking. Installing the plugin alone does not
commission the printer or authorize motion.
