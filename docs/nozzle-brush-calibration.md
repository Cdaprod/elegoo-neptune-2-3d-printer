# Nozzle brush calibration

Controls → Motion → Nozzle Cleaning captures printer-reported coordinates through
OctoPrint. Opening the panel does not send commands. M114 reports the firmware's
logical position, not measured carriage position. The operator must establish a
trusted home and physically verify the brush, clips, cables and the entire path.

## Commissioning

1. Deploy the Observatory and OctoPrint images together using the project's
   approved deployment and rollback procedure. The Neptune Terminal plugin must
   report a current connection and reference epoch. Do not restart OctoPrint
   during a print.
2. Set a unique `NEPTUNE_CLEANING_PRINTER_ID` for the physical printer and a
   `NEPTUNE_CLEANING_MACHINE_REVISION` for its physical configuration. Bump the
   revision after changing the brush, firmware settings or other hardware that
   OctoPrint cannot report. The calibration also fingerprints the active
   OctoPrint profile, connection settings and software axis limits. A change
   requires recapturing all four waypoints and repeating physical qualification.
   Confirm
   the configured axis limits against the actual machine. Enable
   `NEPTUNE_CLEANING_POSITION_QUERY_ENABLED` for explicit one-shot captures.
   No periodic position polling is enabled. Leave
   `NEPTUNE_NOZZLE_CLEANING_ENABLED` off until the path is reviewed. Contact
   and clearance execution also require the existing OctoPrint controls and
   an armed Observatory control session.
3. With the printer idle, establish the correct reference using the existing
   operator controls. The terminal must observe acknowledged homing of all
   three axes on the current connection. Motor release, coordinate resets and
   reconnects invalidate that evidence. If modal evidence is missing, the
   separately confirmed mode setup sets millimetres, absolute positioning and
   the operator-selected extrusion mode without moving or heating. Jog manually
   and read XYZ at each waypoint. Existing jogs may reset extrusion mode;
   establish modes again after the final jog if preview requires them. Capture safe
   approach, wipe start, wipe end and safe exit; approach and exit must each
   be at least 2 mm above the highest contact point. Captures are rate limited
   and expire after 30 minutes. A changed connection or reference requires
   new captures. Save the versioned calibration after confirming the reference.
4. Read a fresh XYZ sample and preview the above-brush clearance test. Inspect
   the XY path, Z range and commands. Physically verify clearance, enter
   `CLEARANCE TEST` and explicitly start. It uses at most 5 mm/s and keeps
   brush traversals at the clearance height. Moves involving Z are capped at
   a 3 mm/s Z component. Observe the whole run and confirm
   it only after checking the actual clearance.
5. Read a fresh position and preview the contact wipe. Confirm the path and
   enter `WIPE` to start it separately. An optional temperature is a required
   observed nozzle temperature within 5 °C; this feature never heats. Use
   existing authorized controls separately if heating is needed. After observing
   a successful wipe, mark it physically qualified. Changing the calibration
   invalidates clearance approval.

The service checks fresh idle telemetry, the OctoPrint job and connection,
configured bounds, the current reference, terminal mode evidence and matching
firmware replies. It uses G90, waits for M400 after each move, then restores
the observed positioning and extrusion modes. The terminal must have seen
explicit, acknowledged G21, positioning and extrusion mode commands in the current connection;
if it cannot establish them, preview is blocked. Do not guess the modes.
Interleaved commands, lost acknowledgments, reference changes and reconnects
stop the operation with an unknown or failed outcome. Cancel stops after the
current move; a cancellation received before dispatch prevents the next move.
It is not an emergency stop. Inspect the printer and terminal
before any recovery. The service does not retry motion or resume after restart.
Keep other OctoPrint clients and automated command sources idle during a run.

## Records and future preflight

Calibration versions and execution receipts are stored in the existing
Observatory database. The read-only `/api/nozzle-cleaning/preflight` endpoint
returns a versioned, hashed fragment only after an operator confirms a physical
contact wipe. Supply `extrusion_mode=M82` or `M83`. The fragment assumes
the caller has already homed, established G90 and that extrusion mode, reached
the safe approach waypoint, verified clearance and checked temperature. It
does not heat, home or update an OrcaSlicer profile. Review the preconditions
before manually incorporating it into a future start sequence. Requalify after
moving the brush or changing the printer reference or configuration.

## Qualification status

The brush dimensions supplied by the operator do not establish machine
coordinates. No physical waypoints, brush contact, or live execution have been
qualified by this implementation. The installed OctoPrint plugin and firmware
must be checked during commissioning; if the firmware does not acknowledge
M114 or M400 as expected, the operation stops. No production start G-code or
historical artifact is modified.
