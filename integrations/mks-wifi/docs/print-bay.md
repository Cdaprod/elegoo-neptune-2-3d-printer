# Print Bay and Manufacturing as Code

Print Bay is part of Observatory at `/print-bay`, linked from its sidebar and the native Waveshare `/hmi` header. It uses the existing FastAPI authentication, static assets, Three.js/OrbitControls, OctoPrint backend and Compose stack. No additional web/controller service is required. The native Mac worker runs CAD and Orca; the optional Pi agent copies source snapshots and staged artifacts over the authenticated build-node API into its own local filesystem and SQLite registry. SQLite is never shared over LAN.

## Manifest contract

The authoritative v1alpha1 JSON schema is [`schemas/manufacturing.schema.json`](../../../schemas/manufacturing.schema.json). The concrete [display-mount example](../../../examples/manufacturing/manufacturing.yaml) maps the actual FreeCAD objects and 3MF resource IDs. Copy the manifest beside the CAD document and its source 3MF. Configure `NEPTUNE_MANUFACTURING_PROJECTS` to that directory or a directory containing project directories. Project names are unique manifest metadata, independent of directory names.

Paths are relative and confined to the project, including symlink resolution. Unknown fields, duplicate mappings, disabled validation, `autoPrint: true`, and disabling approval are rejected. `parameters` maps `Object.Property` to native FreeCAD property values; existing expressions cannot be silently replaced. `protectedParameters` asserts unchanged numeric design dimensions. CadQuery source receives a `PARAMETERS` dictionary and must publish named Workplanes/Shapes matching `cadObject`; declare imported source files under `dependencies`. Treat CAD scripts/manifests as trusted code reviewed in Git, never as untrusted uploads.

Each object explicitly declares its 3MF `meshPath`, `meshObjectId`, `projectObjectId`, and relevant `parameterKeys`. These are not inferred from filenames or labels. Plate names resolve through `Metadata/model_settings.config` to Orca's numeric `--slice` index; exact plate membership must match. Embedded machine, process, filament and object settings remain authoritative. External profile override files are fingerprinted but deliberately rejected at slicing until typed machine/process/filament precedence is implemented; embed effective profiles in the 3MF.

## Run on the Mac

```sh
cd integrations/mks-wifi
uv sync --locked --extra web --extra dev
export NEPTUNE_MANUFACTURING_PROJECTS='/path/to/projects'
export NEPTUNE_MANUFACTURING_STORAGE='/path/to/manufacturing'
export FREECAD_CMD='/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd'
export ORCASLICER_PATH='/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer'
uv run neptune-observatory --host 127.0.0.1 --port 8000
# In another terminal with the same environment:
uv run neptune-manufacturing
```

The worker watches for changes by default, and new manifests default to automatic building, slicing and staging. Use `--once` for one scheduling/processing pass or `--no-watch` to process only explicitly queued jobs. Explicit `false` manifest policies remain an opt-out. Polling watches content rather than mtimes. Slicer version changes invalidate the plate cache. Both CLI paths are configurable, checked at execution and never invented MCP commands. Missing CAD/slicer runtimes fail jobs while read-only monitoring continues. `CADQUERY_PYTHON` selects an interpreter with CadQuery installed. Native CAD saves a build copy, never the authoritative source document.

For LAN access, bind Observatory to the Mac's LAN interface and configure its existing `NEPTUNE_OBSERVATORY_TOKEN`. The agent must have that build-node token; keep it in private environment configuration. Use a trusted LAN or TLS reverse proxy. The token authorizes source snapshots containing CAD source and job submission.

## Run on the Pi

Build the existing Observatory image and apply the optional root `compose.manufacturing.yaml` overlay. Set `NEPTUNE_BUILD_NODE_URL` to the Mac's Observatory origin and `NEPTUNE_BUILD_NODE_TOKEN` to its token. The `manufacturing-agent` profile enables a small polling cache process, with no FreeCAD or Orca dependency. Observatory forwards build jobs to the Mac; the agent downloads fresh staged revisions, verifies every file checksum and mirrors desired source inputs. Offline, previously synchronized revisions remain available against the last synchronized desired state. New upstream changes cannot be discovered while offline; no automatic upload or print occurs. On reconnection, changed sources or invalidated slicer fingerprints make cached older revisions stale.

The agent's project directory is exclusively a disposable source mirror. Do not point it at an authoritative design workspace. The API and agent share a local Docker volume, not a network SQLite database. Cached G-code is independent of Mac availability. `NEPTUNE_MANUFACTURING_INVENTORY` optionally lists OS-path-separated read-only scan roots, limited to four levels and 250 candidates; discovery never imports or slices files.

For SD export, use `NEPTUNE_SD_MOUNT=/Volumes/NEPTUNE` on macOS. In Docker, add an explicit bind mount of the card at `/mnt/NEPTUNE`; it must be a real mount and its basename must match the declared volume, so configure a container path ending in `/NEPTUNE`. The application never creates a missing mountpoint, overwrites differing files, or deletes existing card contents. An identical file is a successful no-op. If the output name already contains different G-code, retain the card file and use an explicitly chosen alternate export filename (download through the registry), or manage the existing file yourself.

## API and state transitions

OpenAPI is available at `/docs`; the following routes use Observatory authentication. Mutation routes also enforce its existing same-origin policy.

| Endpoint | Meaning |
|---|---|
| `GET /api/manufacturing/projects` | Discover valid manifests and validation errors |
| `GET /api/manufacturing/inventory` | List unimported CAD/Orca candidates |
| `GET /api/manufacturing/projects/{name}/snapshot` | Declared source inputs as a ZIP for the deployment cache |
| `POST /api/manufacturing/projects/{name}/jobs` | Queue `{plate, action}`; never run expensive work in the request |
| `GET /api/manufacturing/worker` | Build worker heartbeat and local delivery availability |
| `GET /api/manufacturing/jobs` | Queued/running/succeeded/failed build results |
| `GET /api/manufacturing/artifacts?project=…` | Revisions, freshness, checksums and provenance |
| `GET /api/manufacturing/artifacts/{id}/files/{filename}` | G-code, geometry, project, logs and metadata |
| `POST …/artifacts/{id}/stage` | Verify and mark a revision staged |
| `POST …/artifacts/{id}/deploy` | Explicit upload only; `{confirmation: "UPLOAD <id>"}` |
| `POST …/artifacts/{id}/export-sd` | Explicit SD copy; `{confirmation: "EXPORT <id>"}` |

Job actions are `build`, `slice`, `build-slice`, `slice-stage`, `build-slice-stage`, and `reconcile`. `slice`/`slice-stage` require current validated geometry; they never silently initiate a CAD build. The watcher runs building first when authorized by `autoBuild`. Physical deployment is never a job action.

Every slice generates a deterministic 320×320 PNG from the transformed plate meshes and embeds it as comments in G-code, because the installed headless Orca CLI did not emit its GUI PNG previews. This leaves printer instructions intact and is idempotent during cache reuse.

Artifacts include immutable G-code, reconciled 3MF, selected-object STL previews, BREP validation results, SHA-256 sidecar, source parameters, manifest, input identities and slicer version. Versions are monotonically allocated per project. `build.outputDirectory` is relative to the registry storage root. The geometry cache records checksums for native build output; artifact checksums are verified again before staging/deployment. Geometry-equivalent edits reuse G-code while creating a new provenance revision, preserving historical receipts. Plate fingerprints include selected meshes, relevant CAD parameters, membership, transformations, effective object settings/modifiers, embedded printer/process/filament settings and slicer version. Other plate geometry is excluded.

Reconciliation replaces mapped normal-part meshes only, applying the original source offsets and retaining transforms. All other ZIP entries are byte-checked against the source, preserving plate locks, membership, supports/settings, modifier geometry and untouched models. Facet painting on changed topology, shared mesh resources, nested/inline component layouts, ambiguous mappings and mismatched plates stop with an explicit error. This release does not promise arbitrary 3MF format coverage or topology-aware painting migration. Exporting a new standalone STL plate through MCP would lose project context, so this adapter invokes the verified installed CLI directly on the preserved project.

Upload additionally requires `NEPTUNE_MANUFACTURING_UPLOAD_ENABLED=true`, explicit per-artifact confirmation, configured OctoPrint, fresh idle telemetry, and Observatory's existing serialized OctoPrint control lock. It submits `select=false` and `print=false`. Upload acknowledgment is not physical completion; ambiguous uploads are never automatically retried. Starting a print remains a separate explicit operator action in OctoPrint. No endpoint in this feature starts a print.

One worker owns each registry. After a crash, its abandoned build jobs become failed on restart; failed input signatures are not automatically retried. The operator can retry preparation from the main card, with manual tools under Preparation details & recovery. Source changes mid-build/slice, validation errors, checksum corruption and missing mounts prevent registration/deployment.

## Verification

Run `uv run --extra web --extra dev pytest -q`, `ruff check src tests`, `ruff format --check src tests`, and the existing Node checks. Manufacturing tests cover cache invalidation, preserved 3MF contents, unsupported painting, stale/corrupt artifact refusal, job outcomes, authenticated API behavior, SD collision preservation, non-printing OctoPrint uploads, and Pi offline caching/reconnection invalidation. The real integration evidence and UI preview are linked from the root README.

## Existing Neptune TFT thumbnails

On 2026-11-25, all 19 non-hidden G-code files read from the mounted NEPTUNE card contained valid 320×320 PNG thumbnails. None contained the legacy `simage`/`gimage` TFT encoding. This explains why the slicer preview setting can be enabled while the current printer display still shows no thumbnail. [Elegoo links the compatible converter](https://wiki.elegoo.com/en/machines/neptune/maintenance/neptune-4-series/cura-prusa-orca-slice-print-file-thumbnail-plugins); the [postprocessor documentation](https://github.com/Molodos/ElegooNeptuneThumbnails-Prusa#installation) separately requires PNG thumbnail generation and post-processing, and explicitly supports Neptune 2. Firmware has not been changed and TFT display behavior has not been physically verified.

Observatory's existing PNG/JPEG extractor reads these previews without firmware changes. Its `.GCO` indexing omission is corrected here, including uppercase short SD filenames and exclusion of AppleDouble `._` files. With the mounted card configured as its local source, the updated index found all 19 previews read-only. The manufacturing provenance additionally records embedded image dimensions and whether legacy TFT markers are present. Marker presence is reported as unverified, not proof of a working TFT preview. No existing SD files were rewritten and no converter was silently installed. A tested target-specific postprocessor remains necessary before promising stock-TFT thumbnail compatibility; interactive Waveshare/Observatory previews use the actual STL geometry independently.

## Ready-first operation

Print Bay is an artifact arrival point. The main card presents a fresh, validated and staged revision with explicit upload/SD delivery choices. Geometry rebuilds, slicing, preview/checksum generation and staging happen before that state in the native worker. The UI polls progress automatically without resetting interactive model cameras. Preparation phases, worker disconnection and failures are visible; a stale or unstaged revision never enables delivery. Build tools, logs and older revisions are available in collapsed diagnostic sections.

Automatic reconciliation is persisted in SQLite, so worker restarts neither create duplicate preparation jobs for current artifacts nor repeatedly retry failed inputs. A changed source/configuration or slicer version creates new preparation work and reuses unaffected G-code. Automation never uploads, exports to removable storage or starts a print. The worker must be running for new changes to become prepared; cached staged revisions remain available offline.


## Operator fabrication workspace (OrcaSlicer and archived G-code)

The 1280×400 Waveshare `/hmi` Print Bay opens in **Archived prints** mode.
**CAD builds** remains available as a separate workspace for declarative
`manufacturing.yaml` projects. A manifest is **not required** to print an
artifact already ingested from OrcaSlicer.

1. Slice the plate in OrcaSlicer using the Neptune 2 presets and choose
   **Upload** to the saved `Neptune Observatory` device, never
   **Upload and Print**. The scoped upload adapter is archive-only.
2. A `.gcode.3mf` package is retained byte-for-byte in the canonical archive.
   Extracted geometry and exact embedded G-code are independently SHA-256
   addressed. Failed processing leaves the original safely archived, records
   its error and partial registrations, and permits a content-idempotent retry.
3. In **Fabrication Gallery → Recent fabrications** inspect received projects
   and toolpaths. The **Find sliced G-code in Print Bay** action carries the
   exact parent 3MF SHA-256; it does **not** guess associations by filename.
   Unconfirmed executable relationships are shown as such.
4. In **Print Bay → Archived prints** inspect a candidate's filename, exact
   SHA-256 and originating 3MF plate when known. **Prepare print** creates
   an immutable, compatibility-pending stage; it does not send commands.
5. **Copy to OctoPrint local** is explicitly confirmed by the operator. The
   backend checks a fresh USB-owned connection, current printer profile and
   G-code deposited envelope, and verifies the delivered OctoPrint file's
   SHA-1 against the canonical archive before storing its exact delivered
   filename. Unknown deliveries stay quarantined; no automatic retry.
6. **Start print · confirm** is only available for an exactly verified
   delivery when both `NEPTUNE_HMI_IMPORT_ENABLED=true` and
   `NEPTUNE_OCTOPRINT_CONTROLS_ENABLED=true` are deliberately configured.
   The operator must affirm the physical machine is ready. The backend
   rechecks idle, fresh telemetry, USB ownership, exact file content and a
   single-use stage; it records the request before dispatch to avoid duplicate
   starts. An ambiguous outcome is never retried automatically.
7. Observe live print state and the first layer. An accepted OctoPrint request
   is **not** proof of physical completion; existing session recording and
   exact-content reconciliation associate execution with the canonical SHA
   only when trustworthy telemetry provides the necessary evidence.

### Operator endpoints

- `GET /api/fabrication/library/executables`: authenticated exact executable
  candidates, including verified `source_packages` link evidence and
  ingestion timestamps
- `POST /api/fabrication/artifacts/{sha}/stage`: operator-authenticated,
  non-actuating stage request
- `GET /api/fabrication/staging/queue`: durable stage states
- `POST /api/fabrication/staging/{stage_id}/deliver`: guarded delivery only
- `POST /api/fabrication/staging/{stage_id}/start`: separately guarded physical
  start, exact JSON confirmation `{"confirmation":"START <stage_id>"}`,
  no implicit retry and no claim of hardware-verified completion

The scoped `NEPTUNE_INGESTION_TOKEN` **cannot** use operator execution APIs.
Browser login remains separate from OctoPrint application authorization.
The workstation must be supervised and the physical power switch accessible.
Production commissioning and Pi deployment must be verified on the target;
repository CI validates simulated paths, not physical printer readiness.

## Observatory and Orca print execution

Gallery **Send to Print Bay** creates an incoming preparation or exact G-code
stage. Select it in Incoming Print Jobs. For a package, choose a registered
sliced plate in the Build Plates dialog and confirm the plate; Close returns
without committing. Review & Print occupies the full workspace. Check the
four physical readiness items and use **Confirm & Start Print**. Optional
layer inspection is off by default and requires the commissioned OctoPrint
checkpoint adapter. Its diagnostics run only when enabled.

Both the HMI and native Orca host use the same delivery, verification and
start authority. OctoPrint owns USB. The service checks the live connection,
idle telemetry, current rectangular build volume, G-code declaration, canonical
SHA-256 and OctoPrint file hash. A durable stage claim precedes the single start
request. Acceptance is not proof of physical movement; use live telemetry and
observe the first layer. Pause, resume and cancel use the existing guarded
OctoPrint controls and require fresh matching job identity.

### Native host and authorization

The existing loopback tunnel is `http://127.0.0.1:18000`. Orca's OctoPrint host
sends multipart `print`, `path`, optional one-based `plateindex`, and `file`.
Upload archives only. Select requires the print credential and selects the
verified host file without starting. Upload and Print requires the same
credential and requests exactly one start. A multi-plate package without a
unique selected executable is rejected; export one plate or use the HMI
selector. Direct printing requires a Neptune 2 declaration in the G-code.
A 201 response after a print request means OctoPrint accepted the start
request; it does not claim the printer is already printing.

In the Pi's private root `.env`, configure the existing OctoPrint API key and
operator token, then explicitly enable:

```dotenv
NEPTUNE_HMI_IMPORT_ENABLED=true
NEPTUNE_OCTOPRINT_CONTROLS_ENABLED=true
NEPTUNE_ORCA_PRINT_ENABLED=true
```

Provision a separate strong `NEPTUNE_ORCA_PRINT_TOKEN` in that private file.
Use it as the API key in the Neptune Observatory Orca preset only after owner
approval. Keep `NEPTUNE_INGESTION_TOKEN` separate for archive-only clients.
Never reuse the operator or OctoPrint key. Disable direct printing by setting
`NEPTUNE_ORCA_PRINT_ENABLED=false` and recreating Observatory, or revoke by
rotating the print token. Keep the existing SSH loopback forwarding and network
restrictions; do not expose this credential over plaintext LAN HTTP.

### Deployment and recovery

Before cutover, use `make commission-pi SSH_HOST=neptune` with the existing
trusted SSH alias. The read-only report discovers running containers, image IDs,
revision labels, configured flags and credential presence without printing
secrets. An unrecorded revision cannot establish the deployed source commit.
Check the actual Compose project and persistent volume mounts on the Pi.
Preserve the current image under a rollback tag and back up the existing
Observatory database and archive consistently using the storage backup
procedure in [observatory storage](../../../docs/observatory-storage.md).
Retain the prior private configuration securely.

After owner approval, build the reviewed checkout on the Pi with
`NEPTUNE_BUILD_REVISION="$(git rev-parse HEAD)" docker compose build neptune-observatory`.
The owner can then recreate only `neptune-observatory` with the existing
Compose project and volumes. Verify the revision label, health, flags, live
USB owner and idle telemetry. Keep OctoPrint and the archive volume intact.
For rollback, restore the previous image and private configuration and recreate
only Observatory using the same Compose project; retain the backup until
acceptance. No physical print is part of deployment.

If a start is pending or its response was lost, inspect the physical printer
and OctoPrint. With fresh idle telemetry, **Reconcile after inspection** records
the operator's observation and retires that attempt. It sends no printer
command. Start a new attempt explicitly only after inspection. Repeating the
same native request cannot rearm an uncertain or started stage; use the HMI to
prepare a new attempt when appropriate.

### Qualification

Automated tests use an in-memory OctoPrint substitute and a 1280×400 touch
viewport. They cover archive-only upload, authorized selection and start,
multi-plate identity, duplicate and unauthorized requests, busy/disconnected
telemetry, hash mismatch, unknown outcomes, and optional inspection. Physical
Waveshare interaction, actual Orca GUI behavior and printer movement require
owner acceptance after cutover.
