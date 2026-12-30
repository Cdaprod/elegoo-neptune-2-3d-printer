# Manufacturing system qualification

## Precision contract recovery

Candidate `e1b8bda` was deployed through the guarded supervisor. The Observatory
image reported healthy and the read-only USB connection remained Operational.
The managed Mac worker was updated after a private rollback snapshot of its
configuration, application and SQLite ledger. No printer command was issued.

The retained calibration request specified 0.08 mm Arachne. Its three older
G-code files actually embedded 0.20 mm Classic. Their original bytes and
receipts remain archived; the archive metadata now records the mismatch
separately from the original gateway claim. The audit script verifies the
source association and each archived SHA before annotating:
`scripts/audit_printbay_slices.py`. Its default mode is read only.

Live slicing produced 0.08 mm Arachne alternatives for both the calibration STL
and the independently submitted 3MF. Delivery exposed a contract defect:
the deployed validator accepted precision version 3 only, while the gateway
sent version 4. HTTP 422 prevented linking. The follow-up accepts both versions,
shows the historical classification in the gallery, and treats nontransient
HTTP rejections as terminal. Its deployment and successful live delivery require
separate verification. The 3MF submission is a new ingestion exercise, not a
fresh iPhone AirDrop.

The reconciliation API was also shadowed by the collection route. The follow-up
registers the fixed route first and tests it through the HTTP application.
The read-only archive audit found 255 originals: 163 geometry, 51 projects and
41 G-code artifacts. Fifty projects retained the older processor version;
26 G-code source relationships were unverified. These are observations, not
proof that missing relationships can be reconstructed. The preview queue was
still processing, with 151 surface caches and 152 thumbnails absent at the
sample time.

For the newly generated standard STL derivative, SHA-256
`e341a48fa8a88947d04e321dd2a0557b8f5ff8212949a8e6cf4cee7f10df2e8e`,
the independent comparison at Z=2.36 mm counted 7,812 reference extrusion
moves and 6,261 display spans. The sampled maximum centerline distances
were 0.037 and 0.036 mm. This compares the same file and layer, not physical
deposition or a live kiosk screenshot. Actual kiosk verification of the linked
replacement remains necessary after deployment.

The deployed kiosk did render the archived, unlinked Snug derivative
`e8e07dd5ade53aa9eae6687198fda14dc1997076cfda4439b158849d4400c8bb`:
the single-layer control showed layer 29/80 at Z=2.36 mm in
[the kiosk capture](precision-calibration-v1/waveshare-layer29.png).
The gallery also generated competing thumbnail requests and HTTP 503s.
The follow-up queues visible thumbnails one at a time and releases their
resources when cards leave the gallery. A simulated 1280 × 400 browser
check observed one concurrent thumbnail request and no page errors.

The gateway can reconcile explicitly requested precision jobs from their
embedded settings. It retains previous receipts and candidates, verifies source
identity, limits requeueing to one job per pass and records a durable attempt
marker. Jobs without authoritative intent or source bytes require review.
The archive preview reconciler remains bounded; STEP and FCStd native surface
rendering and automatic reprocessing of historical 3MF projects are not
implemented. Do not infer missing source relationships from filenames.

### Physical measurement checklist

After separate authorization for a supervised print, record source and G-code
SHA-256, effective profile, material, nozzle and instrument resolution. Measure
base X/Y/Z, wall thickness, slot width and ramp angle with repeated readings.
Inspect recessed lettering depth, opening width, counters, backing and paint
fill with magnification; compare minimum features to the actual toolpaths.
Record first-layer distortion separately. The exploratory snap clearances in
the v1 coupon do not match their nominal manifest values and must not be used
as calibrated references.

## Scope and current state

This is a source qualification, not a production deployment or physical print. The
Pi was inspected read only at deployed revision `871976f`; the checkout and the
installed Mac worker differ. No printer commands, staging, heating, or motion were
requested. The current kiosk has not been verified with these changes.

The archive snapshot contained 160 STL, one OBJ, 50 3MF and 36 G-code objects
before the calibration intake. Of the STL objects, 153 lacked a resident surface
cache and 151 lacked a resident thumbnail; the OBJ lacked both. All 50 project
records reported `3mf-bodies-v1`, while the checkout uses `3mf-bodies-v2`.
The project manifests listed 69 plates with G-code hashes; this is registration
evidence, not independent verification of every plate's bytes. A later snapshot
found 24 G-code objects without a recorded source relationship. Absence of a
relationship does not establish that the objects are unrelated or never printed.
Cache absence can also mean eviction, not a failed generation.

The new bounded reconciler inventories archived originals, cache residency,
registration, project processor versions and source links. It verifies source
hashes before generating supported surface and toolpath previews and registers
eligible transport originals as unapproved candidates. It uses the existing archive
database, one job at a time, with bounded retries; cache eviction does not trigger
an endless rebuild. Authenticated `GET /api/fabrication/reconciliation` returns a
cursor page of findings. Older 3MF projects require explicit processing review;
STEP native surface rendering and absent historical source associations remain
unverified. The worker does not slice, approve, stage or print historical files.
Run the existing explicit project processor when a reviewed 3MF needs reprocessing.

## Qualification artifact

`examples/precision-calibration-v1/` contains the parametric coupon and manifest.
The base is 80 × 50 × 2.4 mm, with recessed F01, AC-L1 and SIG8 text, thin walls,
slots and 10/20/30° ramps. STEP round-trip validity and volume, STL watertightness
and winding, and 3MF reimport were checked. The cantilever features are exploratory:
the generated wall is 3 mm farther from the hook than the nominal `0.2/0.3/0.4`
values in the manifest. Do not use those values as measured snap clearances.
The geometry was left unchanged for the renderer investigation.

Generate a new revision into a new directory with
`python scripts/generate_precision_calibration.py --output NEW_DIRECTORY` using
CadQuery and Trimesh. The comparison script additionally requires NumPy, SciPy,
Matplotlib and Pillow. It accepts `--stl`, `--gcode`, and a new `--output` directory.
It independently parses linear Orca moves; it deliberately rejects arcs. The
production renderer has separate arc regression fixtures.

## Actual slicing and renderer evidence

The first archive-only intake ran on the installed older Mac worker. Its generated
G-code used 0.20 mm and Classic walls despite the requested precision family.
Those historical receipts remain unqualified. The checkout now uses distinct
resumable states for new pipeline v3 jobs, preventing older workers from claiming
them. An installed old worker still needs an authorized update before unattended
precision intake can be qualified. The distinct states protect new jobs; they do
not retroactively repair old receipts.

An isolated checkout run of OrcaSlicer 2.5.0-rc produced the three candidates in
`precision-calibration-v1/qualification.json`. Each output embeds 0.08 mm and
Arachne; the settings and output hashes are recorded there. These isolated outputs
were not published as corrected production jobs. Orca's estimate is not a print
measurement. No support was required or generated for this flat coupon; this is
not a positive control for support generation.

The renderer had skipped moves with feed rates above the coordinate bound, such
as `F12000`. This can connect unrelated positions and draw false diagonals. The
fix updates position for fast travel without depositing it, handles retraction
debt across `G92`, splits coordinated unretractions, reads width and layer-height
annotations and supports bounded XY I/J and R arcs. `G90/G91` reset the extrusion
mode as documented for [Marlin](https://marlinfw.org/docs/gcode/M083.html);
other firmware dialects may differ. Non-XY and invalid arcs fall back to disclosed
chords. Display paths remain simplified and are not recorded nozzle motion.

The aligned comparison in `precision-calibration-v1/` uses the same standard
G-code, SHA-256 `22748e0387b101c33da72999cb96e539e18b3f07e51d8d38e7fa7fbe5d4665cb`.
The selected layer is Z=2.36 mm, the last layer at or below the 2.4 mm base top;
it is not an exact Z=2.4 layer. It contains 7,812 reference moves and 6,261
display spans. Sampled bidirectional maximum centerline distances were 0.037 and
0.036 mm. These include sampling error and are not bead boundary measurements.
The layer's commanded filament volume was 308.5 mm³; the display's approximate
bead model gave 324.8 mm³. The raster estimates in `comparison.json` use assumed
bead widths and rectangular feature regions; they do not establish character
legibility or physical cavity depth. Inspect the equal-scale overlays before
accepting a small feature. The independent parser compares emitted G-code, not
an Orca GUI screenshot.

### Live commissioning receipt

Candidate `beb1fb1` is running on the Pi with healthy Observatory and a managed
Mac worker. The prior deployment and a private Mac rollback snapshot were
retained. The guarded deployment verified idle USB; no printer command was sent.
The worker recovered two calibration intake jobs through its supported retry
path. Both source hashes and all six linked Standard, Tree and Snug G-code
hashes were verified against archived bytes. Each candidate reports 0.08 mm
Arachne. Three older derivatives remain marked incorrectly classified.

The STL Standard candidate `e341a48fa8a88947d04e321dd2a0557b8f5ff8212949a8e6cf4cee7f10df2e8e`
was staged in the Observatory archive for operator review only. Its status is
*requires compatibility confirmation*; no file was sent to OctoPrint. Review
warnings and physical fit remain unqualified. The 3MF was admitted through
the ordinary gateway submit path, not a database edit; delivery required
recovery after the earlier contract mismatch. This does not prove a new
iPhone AirDrop.

The actual 1280 × 400 kiosk displayed the linked Bridges candidate in
`precision-calibration-v1/waveshare-bridges-layer.png`. Its exact G-code
`516c3a851dc366316b5f4780844ef75451da94af9a929fe1f76e910b5dab9b29`
was independently compared at Z=2.36 mm: 7,812 reference moves, 6,261 display
spans, and maximum sampled centerline distances of 0.037 and 0.036 mm.
These are display comparisons, not physical measurements.

Rapid candidate switching also exposed preview slot contention. The next
source revision defers still images until interactive preview fails, pauses
gallery thumbnails while inspecting, and retries busy previews with a bounded
deadline. Single-plate 3MF sources resolve to their fingerprinted plate mesh;
multiple plates require an explicit selection. The isolated browser regression
covers busy recovery, plate identity and the artifact completeness display.
The inspector reports actual derivative residency, processing and source-link
status for each linked artifact. It reports unsupported CAD previews and
unprocessed projects for review. The Pi reconciliation queue remains bounded;
at the live check it had 36 complete, 37 evicted, 343 pending and two failed
derivatives. Both failures were G-code without deposited filament paths.
Evicted caches are regenerated on demand, not continuously. Historical G-code
without verified source links and old project processing remain review items.
Deploying this revision requires its own guarded approval.

### Final deployment receipt

The operator approved `a35fa5d319f970129c0832d7bd6de42c3e9bbcb9`.
The guarded supervisor rechecked preflight at 00:14:21 UTC on December 30,
2026, and verified the running revision, health, configuration and idle USB at
00:14:37 UTC. OctoPrint remained running. Rollback assets were retained.
The authenticated staging queue returned the verified `Precision-Calibration.stl`
source and Precision Bridges V4 profile for the staged Standard G-code above.
The actual kiosk displayed that source and mounted the G-code viewer canvas.
The first preview request returned 503 under contention; a later direct read
returned 200 and reopening the viewer succeeded. The interactive preview may
still need a retry while rendering slots are occupied. No printer action was sent.

## Commissioning and measurement

1. Obtain deployment authorization, then deploy the gateway and Observatory with
   the existing integrity and rollback procedure. Confirm running revisions and
   verify the read-only reconciliation endpoint and worker health. Keep OctoPrint
   and printer controls untouched.
2. Confirm a fresh, explicitly permitted intake reaches the installed worker with
   the intended family, effective layer height and wall generator. Check the
   source hash, linked candidate hashes and gallery state. Verify the actual
   Waveshare at 1280 × 400: inspect lettering, scrub layers and compare the same
   G-code with Orca's preview. A cache or API success alone is insufficient.
3. Request separate authorization for a supervised coupon print. Record the
   source SHA-256, selected G-code SHA-256, profile fingerprint, execution ID,
   material, nozzle, printer and date. Never promote the profile based on digital
   results alone. Record completion and any observed defects separately.
4. Measure base X/Y/Z and wall thickness with calibrated instruments; use a
   microscope or optical comparator for engraving width/depth and character
   counters. Record nominal, measured value, instrument resolution and repeated
   readings. Check ramp angle and slot fit; exclude the unqualified snap references
   until their gap geometry is corrected. Record first-layer distortion separately.
5. Compare measurements to the intended part tolerances, including uncertainty.
   Retain failed results with the exact execution record. Approve a manufacturing
   baseline only after operator review of physical results.

## Production qualification PQ-01–05

The read-only production inventory at revision `a35fa5d` contained 259 archived
assets: 163 manufacturing geometries, 51 projects and 45 G-code files. Fifty
projects used the older processor and 24 G-code files lacked a recorded source
link. The snapshot showed substantial preview eviction and two toolpath failures;
eviction is not evidence of missing original bytes. These counts describe the
pre-update deployment, not the candidate's eventual reconciliation results.

The candidate adds **Fabrication gallery → ⋯ → Asset qualification** and
authenticated `GET /api/fabrication/reconciliation/status`. The inventory
endpoint supports cursor paging and classification filters. Complete means the
applicable recorded derivatives are present; it does not mean print approved.
Stale settings are compared against embedded G-code, with missing intent
reported as unverified. Integrity checks retain the verification time and file
size/mtime; changed files are rechecked. Original bytes are retained.

The single worker resumes interrupted jobs on startup, limits work to one
background job at a time, and yields to interactive previews and resource
pressure. Identical interactive requests share work even if one client closes.
Preview caches remain bounded and evicted items are generated on demand.
Previously registered 3MF projects may refresh only when all extracted
geometry hashes match; prior manifests are retained. Larger projects, changed
geometry, unregistered projects, unavailable CAD renderers and unverified source
links require review. The worker cannot slice or authorize a print. Mac-side
slicing remains in the gateway; preview generation stays on the Pi because the
existing authenticated ingestion interface does not provide a source-download
worker contract.

The staged precision coupon exposes **Calibration measurements** in Print Bay.
The form records repeated measurements, instrument resolution, lettering,
paint fill, fit and optional photos against the exact source and G-code hashes
and embedded settings. Records are append-only operator observations. Nominal
snap values remain unqualified. No measurement or print is inferred.

Fresh iPhone AirDrop acceptance remains pending until the operator sends a new
file. Observe the gateway and gallery without advancing queues or substituting
artifacts. Physical coupon measurements require a separately authorized print.
Review the candidate's deployment receipt and live inventory before declaring
PQ-01–05 complete.

The live kiosk generates thumbnail requests continuously. The first deployed
candidate's five-second quiet timer could starve background reconciliation.
The follow-up removes that timer while retaining the in-flight and resource
limits, and rechecks resources between individual jobs with a short yield.
Idle or resource-deferred workers still back off. This is covered by a
regression exercising repeated cached requests.

### Live qualification receipt

At 2026-12-30 02:08 UTC, revision `c815e02` was deployed and healthy;
OctoPrint remained running. A low priority read-only SHA-256 pass verified
all 259 archived originals. Independent embedded-settings inspection of the
45 G-code files found 8 matching recorded settings, 34 unverified and 3
incorrectly classified. The three contained 0.20 mm Classic rather than the
requested 0.08 mm Arachne; their source already has three newer 0.08 mm
alternatives. Historical bytes remain intact. A match covers recorded keys,
not physical print qualification.

The live inventory showed 139 processing, 53 stale and 67 blocked at the
sample time; it is a changing worker snapshot, not a final completion count.
The cache used approximately 108 MiB, the archive 417 MiB including cache,
and retained update state 2.1 GiB. Root storage had 26 GiB free. The
touchscreen showed the inventory and calibration form at 1280×400. Routine
requests exposed costly per-asset database connections in inventory reads;
the follow-up batches these reads and tests the connection count.

The operator was unable to AirDrop during this session. The fresh transfer
and physical calibration remain pending. No printer commands were sent.

The operator approved `879f940`; the guarded deployment completed and the
running Observatory image reported that exact revision and healthy status.
OctoPrint remained running. The two live inventory pages returned 259 unique
assets in 0.17 s and 0.14 s, and the kiosk displayed the qualification dialog
at 128×400. At that snapshot the classifications were 139 processing, 53 stale,
67 blocked, 0 complete and 0 incomplete; these are not final worker results.
Preview cache eviction is expected. Three toolpaths contained no deposited
filament and one exceeded the display budget; their originals remain intact.
Release acceptance still requires the worker to settle, review of blocked
assets, a fresh unattended iPhone transfer and operator-controlled physical
calibration. No printer commands were sent.

## Release acceptance RA-01–05

### RA-01: production inventory and convergence

At 2026-12-30 02:43 UTC, production revision `879f940` was healthy.
The independent read-only SHA-256 pass verified all 259 original files.
The registry contained 259 unique originals. The reconciliation API reported
7 complete, 15 incomplete, 121 processing, 69 blocked and 47 stale.
Counting the API's applicable resident derivatives and checks separately from
its classification gave 7 with all present, 46 with some and 206 with none.
These are point-in-time counts: caches are evictable and a missing check is
not a missing original or a print failure.

Nonresident items: 223 integrity checks, 36 settings checks, 44 project
refreshes, 156 surfaces and 156 surface thumbnails, 37 toolpaths and 36
toolpath thumbnails. The queue contained 302 pending, 0 running, 0 retrying,
8 failed, 82 complete and 380 evicted entries. Its 302 pending entries were
222 integrity checks, 36 settings checks and 44 project refreshes; the
additional nonresident integrity check was not yet reflected in the queue.
Snapshots can change while the worker runs.

The blockers included 43 registrations requiring review, 24 unverified G-code
source relationships, 44 older project processors and 9 unverified effective
settings. Four toolpaths and their thumbnails failed: three had no deposited
filament and one exceeded the display budget. These are terminal derivative
failures, not deleted originals. Three historical derivatives embedded 0.20 mm
Classic despite a 0.08 mm Arachne request; their source already has newer
0.08 mm alternatives. Preserve both sets. Missing historical relationships and
unqualified project changes require evidence or operator review.

The queue advanced across scheduling cycles without duplicate canonical
originals, but had **not converged**. Its preview cache is bounded; eviction
does not schedule a perpetual rebuild. The sampled cache held approximately
118 MB, including four duplicate-content cache files totaling about 254 KB;
the canonical registry had no duplicate SHA identities. The data volume had
about 24.6 GiB free. Cache copies are disposable derivatives, not duplicate
originals.

Continuous interactive previews could also defer non-rendering checks. The
follow-up source change allows integrity and settings checks under the same
memory, disk and load limits while a preview is active; rendering still waits
for the shared pool. The isolated held-preview regression reproduced the
condition. This change is **not deployed** to `879f940`; convergence and
contention behavior must be rechecked after an approved deployment.

### RA-02: resilience

The isolated suite exercises interrupted job recovery, bounded retries,
single-flight previews, contention recovery and cache eviction without endless
regeneration. Python: 494 passed; browser: 45 passed and the isolated
1280 × 400 preview recovery check passed. These tests use temporary state and
do not restart OctoPrint or production services. The follow-up preserves the
preview concurrency cap and limits nonrendering work to the existing worker.

### RA-03 and RA-04: operator acceptance

The managed Mac intake and gateway were running with the Downloads intake
policy enabled. A fresh iPhone transfer was unavailable during qualification.
For acceptance, AirDrop a new STL to the MacBook, then observe the gateway job
and Print Bay gallery without inserting, retrying or advancing a job. Check
source SHA, linked alternatives, effective settings, warnings and previews.
An earlier job remains in `archived_pending_gallery` with legacy receipts
that do not confirm gallery linkage; it is not evidence of fresh acceptance.

The calibration source is `61288af05fa4cfd0325a9cc2a96f3acc718a29d37cef5e554358fb037ede1f8c`.
Its review-ready Precision Bridges G-code is
`e341a48fa8a88947d04e321dd2a0557b8f5ff8212949a8e6cf4cee7f10df2e8e`.
The embedded configuration reports 0.08 mm Arachne, 0.4 mm nozzle and no
generated supports; the profile is Print Bay Precision Bridges V4 with the
Neptune 2 and Panchroma PLA Matte. The verified profile fingerprint is
`bf4b971b0a8618983934c806e69eb5a3ddb9166e1b5f842b918ad118e6b201db`.
The nominal base is 80 × 50 × 2.4 mm, with 0.40 mm engraving, walls of
0.4/0.6/0.8/1.2 mm, slots of 0.2/0.3/0.4/0.5 mm and 10/20/30° ramps.
Use Print Bay's calibration measurements form after separately authorized
physical execution. Record instrument resolution, repeated dimensions,
lettering, paint fill, fit and photos. Snap features remain exploratory;
their nominal clearances are not qualified references. No measurements or
physical print are implied by the stored G-code.

### RA-05: release decision and recovery

The production service and original integrity are healthy. Release acceptance
remains open for reconciliation convergence, review of blocked historical
assets, the scheduler correction and fresh unattended ingestion. Physical
calibration is a separate operator acceptance step. No printer commands were
sent and PR #64 must remain unmerged until the owner accepts the release.

For a separately authorized deployment, follow
[the guarded update procedure](../observatory-updates.md). Prepare the exact
clean commit, verify the backup and candidate image, then approve through the
release view. The supervisor checks the idle USB state and restores the
previous Observatory image and private configuration on a failed deployment
when its safety checks pass. If interrupted, inspect the private plan and
retained image, configuration hashes and backup before recovery. Do not
overwrite the live archive or database; restore a backup to a new directory
for inspection. Keep OctoPrint and all physical controls untouched. After
deployment, verify the running revision, health, inventory progress and
fresh intake before requesting release acceptance.

### Guarded deployment receipt

The operator approved `1820537`. The supervisor rechecked preflight at
2026-12-30 02:59:11 UTC and verified revision, health, configuration and idle
USB at 02:59:27 UTC. The running image reported the exact candidate revision;
OctoPrint remained Operational. The previous image and verified backup were
retained. No printer commands were sent.

At 03:00 UTC the live inventory still contained 259 originals: 38 complete,
71 incomplete, 54 processing, 74 blocked and 22 stale. The queue had 250
complete, 380 evicted, 8 failed and 134 pending entries, with no retrying or
running entries at that sample. Integrity checks had reached 159 of 259.
These moving counts demonstrate progress, not convergence. Continue monitoring
the worker and review historical blockers. Fresh iPhone ingestion and physical
calibration remain unverified.

### Gallery preview refresh correction

The gallery previously waited for viewport intersection before requesting
thumbnails and rebuilt cards on each 15-second refresh. The follow-up prefetches
the first 24 matching cards, loads later cards before they enter the viewport,
and retains thumbnails in a bounded 128-entry / 32 MiB cache. Unchanged Print Bay
and model registry responses retain their existing cards. Requests remain
serial, with bounded retries for temporary failures.

The candidate gallery was inspected at 1280 × 400 against read-only production
data in a local browser. The Print Bay cards displayed geometry previews.
Physical kiosk verification requires a separately approved deployment.

The operator approved `dc44232`. The guarded supervisor verified the running
revision, health, configuration and idle USB at 03:46:21 UTC. The kiosk still
had the previous script loaded, so the idle gallery page was refreshed and
returned to its previous view. The live kiosk then loaded the new script:
11 of 11 thumbnail cards had decoded images, including 6 outside the viewport.
OctoPrint remained running. No printer commands were sent.

### Single-layer coupon execution, 2026-12-30

The operator approved candidate `184cf83`. The supervisor verified the backup,
rollback image, candidate imports, Compose configuration and idle USB before
deployment; the new Observatory was healthy at 17:29 UTC. OctoPrint was not
restarted. The existing coupon upload was read back and verified as the source
G-code plus DisplayLayerProgress layer messages and its footer. The exact
execution copy was archived separately before the one authorized start request.

OctoPrint reported Printing, then Operational at 100% at 17:32 UTC. Both heater
targets were zero on return to Operational. The physical first layer and finished
coupon require operator observation. The execution claim has the verified
execution hash but its session association is still unlinked; do not treat the
API completion as physical acceptance or start another print to resolve it.

The operator subsequently confirmed a first line, a square and surrounding
outline, and a cleared bed. Photos show a thin strand between the part and
nozzle. The coupon's end code retracted along a model wipe path and presented
the print; it contained no brush movement. The brush position and safe travel
envelope have not been commissioned. No brush motion is enabled by this change.

The follow-up adds a completion notice when a previously observed running job
is reported completed in print history. It exits the idle display, offers a
history link and dismisses without issuing printer commands. Historical jobs
already present on first use do not trigger notices. Deployment remains separate.
