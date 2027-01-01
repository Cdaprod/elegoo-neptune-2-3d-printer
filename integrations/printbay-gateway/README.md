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

### Independent candidates and recovery

Pipeline v2 attempts Standard (supports off), Tree and Normal Snug independently.
A fatal Standard slice does not prevent the other attempts. Each result is
persisted before delivery; deterministic failures are not retried automatically.
The worker recovers legacy empty-layer failures without a source receipt once
on startup. Successful jobs and existing archive objects are left intact.
Network delivery retries use the saved candidate receipts. An explicit
reslice retains the previous candidate records and files.

The worker reads effective settings from the generated G-code. Support-enabled
candidates require build-plate-only off, critical-only off, small-overhang
filtering on, 0.20 mm top/bottom clearance, 0.35 mm XY clearance and two
interface layers. These are isolated Print Bay settings; they do not change
the operator's existing printer, filament or process presets. The slicer may
still omit support where geometry or filtering prevents it. Minimum printable
support feature size is not exposed as a separate setting in the inspected
Orca 2.5 output; wall minimum feature size is not a support setting.

The gallery shows each successful candidate, failed alternatives, applied
settings and warnings. Inspect support layers opens a per-layer report and
selects the corresponding single-layer view. The report measures positive XY
extrusion using the declared filament diameter and projects nearby model
and support footprints on a 0.25 mm grid. These are possible contact regions,
not proof of connectivity, adhesion or removability. The bounded report marks
coverage unverified if its sampling budget is exceeded. No candidate gains
print authority from this analysis.

December 28 recovery qualification, Orca 2.5.0-rc: the latest AirDrop
(`Components-Plate.stl`) was admitted by the intake helper but the legacy
worker stopped at Standard's empty-layer error (5.2–5.8 mm). An isolated
run produced Tree only: 37 support layers, Z 0.2–7.4 mm, four interface
layers and 702.8527 mm³; no projected model-origin or underside contacts
were detected. Standard and Snug both failed with the empty-layer error.
The source contains multiple upright components; no automatic rotation was
applied. This is not a print-ready qualification.

The separate roof/floor cavity control produced zero Standard support,
29 Tree support layers and 17 Snug layers. Snug had one projected
model-origin candidate and one underside candidate; Tree had an underside
candidate but no projected model origin. The control has a much larger
cavity than the ZBF6 gap. A 0.40 mm gap with 0.20 mm clearance on each side
leaves no nominal thickness for support extrusion; do not reduce clearances
without reviewing the risk of fusing the bodies.

Deploy the Observatory candidate first so it accepts v2 provenance, then
update the managed Mac worker with `install.py --update-worker`. This
preserves the intake helper, queue, credentials and archived jobs. Use the
existing guarded release supervisor and retain its rollback image and backup.
After recovery, qualify a fresh native AirDrop without manually submitting,
slicing or inserting a queue row. Physical printing remains a separate action.

### Pipeline v2 live qualification

The guarded Observatory deployment of `dcdcde3` passed backup, rollback
image, candidate import, Compose, health and idle USB checks. Updating the
user worker recovered the previously admitted source automatically; its Tree
artifact linked to the canonical source and appeared in the 1280×400 gallery.
Standard and Snug failed rather than producing executable output.

A subsequent operator AirDrop was admitted with `macos_quarantine_sharingd`
provenance. Source SHA-256:
`5055f967897374e0ec2f2b52102d646a2775e9976aad6602c05d89fdd6bceabf`.
Without manual queue insertion or slicing, Tree produced G-code SHA-256
`c591d61a500d0e8193db396b7313cf9d25afaa192c4cabadbf35a6f12729bf5b`,
which received a linked archive receipt and appeared in the gallery.
It reported 37 support layers, Z 0.2–7.4 mm, 4 interface layers,
341.1387 mm³ support, 16m 51s and 1.11 g estimated filament.
No projected model origins or underside contacts were detected. Standard
and Snug failed on empty layers. The job remains review required.
The archive receipts reported no printing or printer command.

Thirty resource samples during preparation and recovery showed Pi available
memory of 2230–2567 MiB and 153 MiB swap in use. The Mac had substantial
pre-existing swap usage; these samples do not establish its cause. The
touchscreen check exercised the gallery, candidate details and support layer
selection through the authenticated kiosk browser.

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

## Precision Labels

The worker has an opt-in `precision-labels` family. It resolves the existing
Neptune and PLA presets, verifies a 0.4 mm nozzle, and slices independent
Bridges, Tree and Normal Snug candidates. The default is 0.12 mm; set
`precision_layer_height` to `"0.08"` in the gateway configuration for the fine
alternative. The height and family are pinned when a job is admitted. Profiles
are resolved into the job directory; installed Orca presets are not changed.
The effective settings and profile fingerprint are recorded with each slice.

Select the family explicitly with `reslice SHA256 --family precision-labels`.
This retains previous candidate history. For unattended routing, configure
`precision_labels_sha256` with source hashes. An optional
`precision_labels_names` exact-name list or `precision_labels_prefix` (at least
eight characters, e.g. `PrecisionLabels-`) is an operator-selected naming
convention, not proof of CAD provenance. No naming convention is enabled by
default. Other files continue through the standard family. All deliveries are
archive only; print selection and warning acknowledgment remain operator actions.

The source-face proximity check samples downward faces against planned model
and support extrusion. Its grid and distance tolerances are approximate:
0.32 mm XY, 0.10–0.50 mm below a target for support, and 0.08–0.30 mm below
for an existing model bead. It does not prove contact, adhesion, continuous
support, removal, or physical printability. The touchscreen displays these
counts, effective settings, support layer range and warnings alongside the
existing layer and feature controls. A possible forward relief finding is a
reason to inspect the original CAD; it does not identify characters.

For an offline comparison, run `qualify_precision.py SOURCE.stl OUTPUT.gcode
--component N --preview DIRECTORY` with NumPy, trimesh, SciPy and Pillow
installed. This writes optional projected images only to the requested directory.
The comparison assumes a translated, unrotated plate and a negative-X face;
`--skip-contact` limits it to the selected component. It is not a substitute
for native preview or inspection of individual cavities and counters.

### Qualification record: 2026-12-29

Source SHA-256:
`b1e6f0e2ad5b8226f35857b998c2e0eb129ae0452984f397e998dd3850b66389`.
The inspected binary STL has 18 connected components and bounds
43.78 × 66.4 × 10.8 mm. Its placement is consistent with the 32-label
component manifest in
[PR 8](https://github.com/Cdaprod/din-rail-component-library/pull/8);
the manifest alone does not prove this STL's export provenance.

OrcaSlicer 2.5.0-rc, Neptune 2 / PLA, actual worker output at 0.08 mm,
Arachne, 0.38 mm outer width, 20 mm/s outer speed, 10% minimum feature,
55% minimum bead. Source orientation and geometry were preserved.

| Candidate | Support mm³ | Support layers / interface | Estimate |
| --- | ---: | ---: | --- |
| Bridges | 0 | 0 / 0 | 1h 10m 9s, 1.69 g |
| Tree | 830.282 | 92 / 7 | 1h 38m 51s, 2.53 g |
| Normal Snug | 45.298 | 1 / 0 | 1h 11m 4s, 1.68 g |

Tree paths span Z 0.20–7.48 mm; Snug paths occur only at Z 0.20 mm.
Neither support candidate was near any of 1,033 sampled target faces in the
5,000-point source projection. The separate synthetic cavity control, sliced
with model-origin support enabled, found 4,668 of 4,952 targets near an
interface. The 0.20 mm top and bottom gaps consume the nominal 0.40 mm
inter-label separation before a support layer is considered. No clearance was
reduced to force support into the gap.

A 0.025 mm negative-X relief projection compared the earlier 0.20 mm Tree
artifact with the new 0.08 mm Bridges output. For the components in the
manifest's TBAC-L1/L2, F01/F02 and SIG7/SIG8 positions, projected recall
changed from 0.478 to 0.545, 0.369 to 0.969 and 0.408 to 0.972 respectively;
precision changed from 0.733 to 0.769, 0.838 to 0.828 and 0.829 to 0.819.
These are estimated bead-footprint overlaps, not character recognition or
proof of printable strokes. The new Bridges G-code SHA-256 is
`b4ec37d959ff3271b7cc04737d46b3c56c6fa4aad0618e6748677b8541da7cf5`.

The inspected F01/F02 face has letter-shaped front-plane triangles at X=0
and a broad face at X=0.18 mm in the source component. This suggests forward
relief on that face, while PR 8's manifest specifies a 0.40 mm engraved
cavity. Verify the actual exported STEP and STL against the intended face
before accepting paint-fill depth or backing. The diagnostic does not
establish cavity depth, closed counters, or physical legibility. Native Orca
preview and the physical touchscreen still require live qualification.

### Engraved source reconciliation: 2026-12-29

The `6068aba` qualification used the queued `Components-Plate.stl`, SHA-256
`b1e6f0e2ad5b8226f35857b998c2e0eb129ae0452984f397e998dd3850b66389`.
The Mac queue recorded it at 00:48:23 UTC, before PR 8's engraving fix
`c46ed84` at 03:45 UTC. Its bytes match the Downloads file. The broad face
is 0.18 mm behind the foremost character planes. This is raised lettering;
the queue did not substitute a different hash for that file. The exact
exporting revision of the old STL is not recorded.

The named corrected ZIP was not present locally. We separately rebuilt the
32-label, 18-column component plate from
[PR 8 at 32e1608](https://github.com/Cdaprod/din-rail-component-library/pull/8)
with CadQuery 2.8.0 and its pinned manifest and source STEP. The resulting STL
SHA-256 is `8d402cc6b6afbbdbdf7488901b23e467f2c12efcedcb0f6f336e45b8c0e5946d`;
the STEP is `8c1b994b7d534ea695e1d46d9d074df06b6ae2439b87d4d7f14d3f226055ee70`.
These are **rebuild** hashes, not checksums of the owner's ZIP. Verify the
ZIP's manifest and checksum before routing the actual export. A legacy-mode
rebuild had the same signed 0.18 mm raised planes but different bytes from
the queued STL; it does not establish exact legacy export provenance.

Independent STEP face and STL triangle inspections found the rebuilt face at
X=0 and recessed floors at X=+0.415 mm. PR 8's cutter starts at
`text_depth_mm + 0.015` inside the face, so the actual recess is 0.015 mm
deeper than the nominal 0.40 mm. In 100 sampled rays each for TBAC-L1/L2,
F01/F02 and SIG7/SIG8, median remaining backing was 0.185 mm; some rays
encountered thicker leg geometry. This is not a minimum-thickness guarantee.
The source geometry was not changed.

Precision profile version 4 retains Arachne and 0.08/0.12 mm options, sets
small perimeter speed to 18 mm/s and verifies the applied speed. Possible
forward relief now stops precision slicing before Orca runs. This is a
conservative negative-X heuristic, not proof of engraving when unclassified.
Ordinary slicing remains available separately.

The isolated worker used Orca 2.5.0-rc, the existing Neptune Observatory and
Panchroma PLA profiles, 0.4 mm nozzle, 0.38 mm outer walls and 20 mm/s outer
speed. All three 0.08 mm outputs retained review warnings. Bridges and Tree
produced no support; Snug produced 51.227 mm³ only at Z=0.20 mm. None of
798 sampled target points was near support. The separate cavity control
produced 21 support layers, including four interface layers; 4,605 of 4,967
target samples were near an interface. The nominal 0.20 mm clearances on each
side consume the 0.40 mm gap. Do not reduce them to force material into it.

For the Bridges candidate, 152 of 154 nominal CAD contact centers lay within
0.22 mm of model extrusion at every sampled layer from Z=5.24 through 5.64.
This is a proximity check, not proof of continuous bonding or breakaway force.
Prefer the integrated-contact candidate for supervised prototype review.
Projected recessed-floor open fractions at 0.20 → 0.08 mm were
TBAC-L1/L2 0.675 → 0.600, F01/F02 0.753 → 0.861, and SIG7/SIG8
0.793 → 0.811. Backing footprint fractions at 0.08 mm were 0.924, 1.000
and 0.979 respectively. The projection does not certify individual glyphs,
counter openings, or physical legibility; the long identifier needs review.
Inspect the actual native Orca preview before prototype approval.

The private local qualification bundle
`zbf6-rebuilt-32e1608-8d402cc6b6af.zip` contains the rebuilt CAD, three
worker outputs, profile fingerprints, projection metrics and control evidence.
It is not an archived production job. No Pi connection or printer action was
performed. Commissioning after power-on: verify Pi health and idle status
read-only; prepare and approve the guarded deployment; update the Mac worker;
verify the actual corrected export hash and opt it into precision routing at
0.08 mm; then AirDrop a fresh corrected STL and observe automatic admission,
all three linked candidates and warnings. Review the native preview and
touchscreen layers before any separately authorized prototype.

### Corrected AC lettering, 986dccf

The superseding [CAD PR 8](https://github.com/Cdaprod/din-rail-component-library/pull/8)
bundle `CNC-ZBF6-Engraved-986dccf.zip` has SHA-256
`858167b9c42de3bf99c81397787f3cd1ba61bece0e66ad0cee6454bc4e6e0e5a`.
Plate STL: `b0064e822a77b3044aa6b3551444e33e8ee218a05f90532e51c96c84f541070a`;
coupon STL: `37d3fad3677df1598535624fcc48446506eac8de4b9516d22d7af2e77915034b`.
The eight TBAC IDs retain their canonical identity; only the engraved text
uses AC. The cutter now produces a sampled 0.40 mm recess.

Orca 2.5.0-rc, Precision V4 Bridges, 0.08 mm Arachne: the complete plate
and F01/AC-L1 coupon sliced locally with review warnings. Estimated times
were 1h21m01s and 6m44s respectively. A controlled F01/TBAC-L1 coupon
versus F01/AC-L1 gave projected open fractions 0.585 vs 0.703 and backing
fractions 0.998 vs 0.995. On the old and new full plates the corresponding
upper-label fractions were 0.571 vs 0.706 open and 0.908 vs 0.993 backing.
These 0.025 mm footprint projections cannot prove individual stroke
legibility, adhesion, paint filling or physical fit. The coupon isolates
the text change at equal engraving depth; the plate comparison also includes
the cutter correction. Use `--label-index 1` to inspect the upper label.
No deployment or printer operation was performed.
