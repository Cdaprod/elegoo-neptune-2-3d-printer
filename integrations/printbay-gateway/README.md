# Print Bay Gateway

The Mac receives native AirDrop into Downloads. A user LaunchAgent watches
for new supported files with a macOS AirDrop quarantine hint; it snapshots
stable files into a private intake queue. The hint is not sender authentication.
Other downloads are ignored. If macOS does not attach the hint, explicitly
submit the chosen file with the gateway CLI. Existing files are not scanned
as new arrivals.

The worker resolves the installed Elegoo preset inheritance, slices STL, OBJ
and single-plate unsliced 3MF with the local Orca CLI, and sends original and
G-code through the existing archive-only ingestion client over the existing
loopback SSH tunnel. STEP, STP, FCStd and G-code are archived without slicing.
Sliced and multi-plate 3MF files require separate review. No printer endpoint
is called. A source and its slice are not approved for printing by ingestion.

## Installation and operation

Run `python3 integrations/printbay-gateway/install.py --request-downloads`
from the repository on the Mac. This builds and signs the native intake helper,
installs two user LaunchAgents, and opens the Downloads access dialog. Choose
**Enable Downloads Access** and approve the macOS permission prompt. If
permission was denied, enable Print Bay Intake in System Settings → Privacy &
Security → Files and Folders, then open the installed Print Bay Intake app again.
No administrator access is required. Provision the existing scoped key first
with `python3 integrations/printbay-gateway/gateway.py provision`; the command
uses strict SSH host verification and stores the key in the user's Keychain.
The existing Neptune SSH tunnel must be running. No operator or printer key is
used. Keychain access may prompt under the user's login session.

The installed CLI is `~/Library/Application Support/Print Bay Gateway/app/gateway.py`.
Use `python3 -B "PATH_TO_GATEWAY" status` for job receipts and state,
`check` for archive-only capabilities, `submit FILE` for explicit intake,
and `retry SHA256` for a failed or pending-gallery job. Job data, source
snapshots, generated G-code and manifests stay under
`~/Library/Application Support/Print Bay Gateway`. The watcher status is in
`watcher-status.json`; `downloads_permission_required` means the native
permission flow is still pending. The two agents are
`com.cdaprod.printbay-intake` and `com.cdaprod.printbay-gateway`.
`install.py --update-worker` updates only the managed worker and preserves
the queue and intake permission. Stop both agents with `launchctl bootout`
for their respective `gui/UID/LABEL` if needed; retain the state directory
for recovery.

Profiles currently selected in `profiles.py` are Neptune Observatory,
Elegoo Neptune 2 0.20 mm Balanced and Panchroma PLA Matte - Neptune 2.
Resolution follows the installed Elegoo parent chain. The manifest records
the names, chain fingerprint, Orca version, timing, estimates and both hashes.
The slice provenance claim is carried through the existing ingestion source
field. The Observatory change validates that claim against archived source
and executable hashes and links candidate representations without granting
print authority. The claim is not independent proof of geometry or authorship.

The gallery's Print Bay view presents linked jobs by intake time, with the
original name, source and G-code, profiles, estimates and slicer warnings.
Orca's noncritical warnings are retained with the job; the gateway archives
the result for operator review and never starts a print. In particular, a
floating-region warning requires inspecting orientation/supports in Orca
before using the generated G-code. No support or profile settings are changed.
Failed jobs can be retried by SHA after updating the worker and Observatory.

## Qualification and current production boundary

The Mac's OrcaSlicer 2.5.0-rc successfully sliced an existing STL with the
resolved profiles. A live archive-only submission verified both SHA-256
receipts and reported no printer commands, staging, selection or printing.
The existing toolpath renderer produced and was visually inspected as a
768×576 preview. The worker survived a restart and a repeated delivery did
not create a new local job.

The running Observatory image returned `gallery=not_confirmed`; its installed
ingestion implementation lacks automatic model registration. The gateway keeps
that job in `archived_pending_gallery`. The source changes in this PR add
candidate linking and gallery display, but require a separately authorized
Observatory deployment. After deployment, retry the pending job to verify
registration and linking. Live iPhone discovery, AirDrop metadata and the
Downloads permission must still be qualified on the Mac. If the hint is
missing, use explicit `submit` rather than treating all downloads as AirDrop.
No physical printer operation or Pi radio activation is part of this workflow.

## Process profiles and review

`install.py --install-process-profiles` adds Print Bay Standard and Print Bay
AutoSupport to the existing Orca user process directory without overwriting
different presets. Both inherit the configured Neptune process. Edit supported
support settings in the installed AutoSupport preset to customize them; the
resolved settings are fingerprinted for each slice. Managed defaults and the
schema version live in `profiles.py`. Existing printer, filament, speed,
temperature and start/end settings are inherited unchanged.

Standard is attempted first. A floating-region, support or overhang warning
causes exactly one AutoSupport attempt. Arrangement may translate objects;
rotation and scaling are disabled. The worker checks for extrusion moves and
records both estimates, warning messages, selected profile hashes and whether
support paths were actually emitted. A result with warnings requires explicit,
artifact-specific review in the print workflow. Fatal slice failures are not
retried automatically. Standard comparison G-code is retained beside the
selected output in the private job directory. `reslice SHA256` preserves
earlier manifests and receipts in the local job history.

The Pi kiosk launches Chromium directly and authenticates through a private
DevTools pipe without retaining a Playwright driver process. Geometry work is
limited to two concurrent jobs even after a client disconnects; closing an
inspector aborts its fetch and disposes its WebGL context. A busy renderer
reports an actionable retry response.

## Support qualification and toolpath inspection

A vanished floating-region warning is not evidence that support was deposited.
The worker counts positive XY extrusion moves by Orca feature annotation and
cross-checks the support volume from Orca's `--export-statistics` output.
Missing or contradictory evidence requires review. An automatic support retry
always requires operator review, even when paths exist; it does not establish
coverage or grant print authority. Source orientation, scale and presets are
preserved. The gallery's toolpath view colors walls, infill, solid, bridges,
supports, support interfaces and overhangs separately. Single layer mode clips
the reconstructed paths to one layer.

Run the isolated diagnostic on a local STL (it never contacts the printer):

```sh
python3 integrations/printbay-gateway/qualify_support.py /path/to/model.stl --output /private/path/new-report
```

The new directory contains the generated G-code, resolved settings, Orca logs
and `qualification.json`. Keep it private: these files can contain model
geometry and local paths. The report includes a connected cantilever positive
control, standard/tree/normal comparisons, applied G-code settings, feature
counts and layer proximity samples. The proximity grid is approximate and
cannot establish structural continuity or safe support coverage. Omitting
`--output` deletes the temporary outputs after printing the summary.

### December 28 qualification, OrcaSlicer 2.5.0-rc

The positive control produced 20,485 tree support moves and 118 interface moves
(552.025 mm³ reported support volume); normal support produced 1,420 and 172
respectively. Standard reported zero. The operator's label produced zero tree
support or interface moves and zero reported support volume, despite the
warning disappearing. Its standard and tree estimates were both 3m45s and
0.20 g. Normal support produced 990 support and 370 interface moves
(122.574 mm³); its estimates were 6m03s and 0.35 g. These are slicer estimates,
not physical measurements.

The emitted settings confirmed tree support was enabled. Disabling small
overhang filtering, reducing XY clearance from 0.35 to 0.15 mm, or changing
the threshold to 15° individually still produced no tree paths. Arachne
changed wall segmentation but retained the floating-region warning; reducing
its minimum feature size to 10% did not resolve it. Classic thin-wall detection
failed with Orca reporting empty layers between Z 4.8 and 5.4 mm.

At Z 5.0 and 5.2 mm the standard/tree output had six wall moves per layer.
At Z 5.4 mm it had 13 wall, 22 overhang and nine infill moves. The coarse
prior-layer check flagged overhang samples there; normal supports added paths
near those layers but still left some samples without nearby prior-layer paths.
This does not prove the snap bridges are printable or that normal supports
cover every region. Compare individual layers in the viewer and inspect the
source model before approving a print. No physical print was performed.

## Isolated support optimization

This experiment does not modify installed Orca presets, the gateway queue,
production deployment, source geometry or printer state. It is deliberately
not part of automatic print selection. Run with the Observatory Python
environment for PNG previews:

```sh
integrations/mks-wifi/.venv/bin/python integrations/printbay-gateway/optimize_support.py \
  /path/to/model.stl --output /private/path/new-sweep --previews
```

Use a new private output directory. Each candidate retains its G-code,
resolved settings, logs and optional color-coded preview. `report.json`
contains the requested and emitted settings, model and support volumes from
Orca statistics, estimates, feature counts, geometric proxies and an
inspection ranking. `comparison.png` shows representative candidates.
`--resume --output /private/path/existing-sweep` recalculates metrics without
slicing again, after checking the source hash. The report and G-code contain
private geometry and should remain local.

The bounded sweep compares standard and previous tree baselines with normal
snug and tree supports at 20°, 25° and 30°, both build plate restrictions and
critical region settings. A second set varies support spacing (3.5 and 5 mm)
and XY clearance (0.35 and 0.45 mm). Spacing is an Orca setting; its effect
depends on support type. Settings are checked against the emitted G-code.
The 0.1 mm grid estimates unbacked model paths and the projected overlap or
proximity of support to model paths. These are proxies, not physical contact
area. The 0.05 mm contour samples compare deposition with adjacent layers
using an estimated XY translation. They cannot prove mechanical strength,
removability or complete coverage. Zero-support candidates are excluded from
the support inspection rank. No candidate is automatically selected.

### December 28 isolated result

The source has three contours across the sampled Z 4.8–5.2 mm interval.
At two sections, all 34 candidates showed similar modeled extrusion overlap
with the source contours and adjacent layers. This is evidence the slicer
retains paths through the narrow connections, not proof that they will print
reliably. All tree variants produced zero support volume. The snug variants
at 0.35 mm clearance produced about 2.191 mm³ support versus 158.548 mm³ model,
with an estimated 3m47s total and 66.83 mm filament. The standard baseline
estimated 3m45s and 65.79 mm filament. The tested 0.45 mm snug variants
produced zero support. The earlier default normal support produced
122.574 mm³, so the snug result used substantially less material, but its
support near the model still needs inspection. No profile was installed and
no candidate was approved for printing.

### Publishing existing candidates for review

The Print Bay gallery groups linked candidates by source SHA-256. Open a job,
choose Standard, Tree or Snug, and inspect its exact G-code and toolpath colors.
The inspector shows support volume, estimates and warnings. Sending a selected
artifact to Print Bay still requires the existing preflight and warning review;
selection never starts a print. Missing support paths do not establish that a
bridge is printable.

To prepare the three existing sweep outputs for archive-only publication:

```sh
python3 integrations/printbay-gateway/archive_sweep.py /path/to/model.stl \
  --sweep /private/path/existing-sweep
```

Add `--archive` only to publish through the authenticated archive-only gateway.
The source hash must match the sweep. This does not slice, stage or print.
Older sweeps without recorded CLI elapsed time use a labeled filesystem estimate.
Keep the sweep and its geometry private. Routine intake does not run the sweep.
