# Fabrication ingestion API (v1)

External transports are sidecars to Observatory, not its storage authority.
The existing FabricationIngestion service owns typed submission and canonical
SHA-256 custody; the registry owns interpretation. Orca's OctoPrint-compatible
route and the native API share the scoped authorization and submission helpers.

## Native adapter contract

- GET /api/fabrication/ingestion/capabilities: discover remotely accepted
  formats, provider names, maximum bytes and processing capabilities.
- POST /api/fabrication/ingest?filename=NAME: raw octet-stream, bounded
  Content-Length, X-Content-SHA256, X-Api-Key (NEPTUNE_INGESTION_TOKEN),
  X-Artifact-Provider and X-Artifact-Source. Optional artifact_kind must
  agree with the filename. The source URI is an opaque provenance claim,
  not a path to open or a URL to fetch.
- GET /api/fabrication/ingestion/receipts/{identity}: verify a canonical
  submission using the receipt ID from its response. No new receipt database:
  the identifier combines the content hash and a hash of the provenance key.
  Identical provenance retries update last_seen; distinct sources preserve
  distinct receipts. This is not an event-per-transfer audit log.
- OrcaSlicer POST /api/files/local and GET /api/version remain compatible.
  Native Print intent creates a pending, content-addressed stage but never
  selects, delivers or starts a physical print. The scoped ingestion credential
  never gains operator privileges.

Use a distinct strong ingestion token (not the operator token). The scope
permits submission and lookup, not operator history, model mutations or printer
control. Keep the native service on a trusted loopback/SSH tunnel or reviewed
HTTPS gateway; do not publish credentials over plaintext LAN HTTP. Existing
operator/browser publication remains compatible, including explicit derivative
registration, which is not granted by the ingestion scope.

Remote admission: G-code/GCO/GC/G, 3MF, STL, OBJ, STEP/STP, FCStd; 50 MiB.
Signature/container checks are not geometry validation or print-safety checks.
STL and G-code have existing preview implementations. OBJ, STEP and FCStd
are archive-only. 3MF originals are archived; body and plate processing remains
the existing explicit Mac publication workflow. No auto slicing or execution.

## LilBitDrop

The receiver supports API forwarding with --ingestion-token-file and
--ingestion-port (default 8000). Keep it on IPv4 loopback; its inbound
receiver credential is separate. SSH and iOS Share Sheet still call the
receiver, which verifies bytes and forwards them over host loopback.
Success in API mode requires verified canonical archival; upstream errors
return a retryable failure, not a misleading success. Temporary bytes are
discarded; repeat the identical transfer safely. In API mode the completed
directory overlay is unnecessary. Without the API credential option, the
existing completed-directory mode remains available explicitly for offline
delivery; it reports pending ingestion, not canonical receipt.

No production deployment is implied by this document. Configure the private
token file (0600) and Observatory's matching NEPTUNE_INGESTION_TOKEN, add the
receiver flags through a reviewed systemd override, and validate real transfers.
The iOS bridge still needs a trusted HTTPS gateway. Native AirDrop is separate.

## Registry and UI handoff

The receipt reports canonical_archive=verified, processing=not_confirmed
and gallery=not_confirmed. These intentionally do not promise processing.
Use existing registry/preview APIs and source observations to present
actual availability. Do not infer ownership, authorship, revision equivalence,
engineering dates or print history from a receipt. Display ingestion dates as
such; source modification dates and actual execution dates are separate
evidence. Distinguish no recorded executions from a known unprinted state.

The existing Mac publication script prefers the scoped credential for original
and derivative byte uploads when configured, while retaining explicit operator
credentials for registration. This does not expand the scope of the ingestion key.


## OrcaSlicer default destination and bundled jobs

Use a separate **Neptune Observatory** preset inheriting the existing Neptune 2
preset. Host type is **Octo/Klipper (OctoPrint)**; host is
`http://127.0.0.1:18000`, device UI is `http://127.0.0.1:18000/hmi`, and the API
key is the private scoped ingestion credential. Set the printer option `use_3mf`
to true so Orca sends a sliced `.gcode.3mf`, including original mesh bodies,
plate arrangements, settings and `Metadata/plate_N.gcode`. Existing MKS,
filament and process presets are retained. Use OrcaSlicer's existing **Print** split button (not Export). Observatory
accepts its native print intent as **queue this job**, not as machine execution.
An exact sliced plate is ingested, registered and idempotently staged for the
operator in Print Bay. Selection intent is acknowledged but never selects a
physical OctoPrint file; operator confirmation still gates delivery and start.

The Mac LaunchAgent `com.cdaprod.neptune-orca-tunnel` runs at login, reconnects
on SSH failure, and forwards only IPv4 loopback port 18000 to Pi loopback port
8000. Its SSH options require BatchMode, StrictHostKeyChecking,
ExitOnForwardFailure and server-alive probes. No LAN HTTP listener, credential
in URL/argv, or daily manual tunnel command is needed. macOS must be logged in
and able to reach the Pi; sleeping/offline Macs naturally cannot upload.

After canonical custody, the Orca intake runs the existing bounded 3MF processor
(one worker at a time) and model registry. Mesh bodies, plate geometry and exact
embedded G-code become separate content-addressed artifacts. Original package
bytes remain intact. Object/component and plate references establish associations;
filenames alone never establish identity. Repeated submissions reuse registrations
and original bytes. Resulting models remain candidates with unapproved authority.
Processing/registration status is persisted in existing artifact metadata and
exposed in submission receipts. Failures retain archived original bytes and may
be retried. Passive uploads only archive/register; native Print submissions
stage exact registered G-code but do not select, deliver or execute it.

Plain G-code still works and receives toolpath previews, but cannot supply missing
source geometry. Native design documents are not magically recovered from meshes:
publish FCStd/STEP/CadQuery sources through the existing model publication workflow
when available. Source provenance does not establish design authorship.
