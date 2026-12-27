# Neptune Observatory development rules

## Implementation before commissioning

- Hardware verification is not a prerequisite for software implementation. Implement documented functionality, test with simulated hardware, deploy complete features, and handle integration failures at runtime.
- Treat printer support and MKS transport support as separate facts. Document protocol evidence and surface unsupported behavior as a runtime error; do not use missing commissioning history to hide implemented controls.
- Transport acknowledgment is not proof of physical completion. Preserve requested, dispatched, acknowledged, telemetry-confirmed, operator-observed, failed, and unknown outcomes distinctly.
- Keep authentication, explicit action buttons, runtime state checks, motion/thermal bounds, extrusion interlocks and serialized transport. Normal controls require no arming or manual attestation checklists; startup must never dispatch a command. Optional locking and explicit commissioning remain separate.
- Never automatically retry an ambiguous physical command. Never send printer commands, upload G-code, move axes, heat, extrude, enable/release motors, alter settings, or start/pause/cancel prints unless the current user request explicitly authorizes that specific physical action.
- Do not request operator input for ordinary engineering decisions. Continue independent software work when hardware behavior is unknown.
- Use mocks and simulated responses for software tests. Treat CAD authoring as upstream by default. Explicitly authorized read-only engineering inventory and preview inspection are in scope; never execute discovered scripts or infer authority from names or locations.

## Product delivery

- Finish the UI, backend, validation, error reporting, tests, documentation, and deployment for a feature; do not stop at a backend scaffold or preview-only placeholder when a safe documented operation can be implemented.
- Keep read-only monitoring usable when machine control is unavailable. Explain the exact runtime prerequisite when an operation is blocked.
- Preserve unrelated user changes and local runtime data. Never commit credentials, `.env`, databases, logs, caches, or machine-specific runtime state.

## Efficient validation and durable fabrication history

- Reuse existing worktrees, source inventories and valid test evidence. Inspect changed contracts and their callers before reading whole files.
- Run focused tests during implementation and the required CI suite once at the final integration head. Repeat checks only for changed behavior, failures or invalidated evidence; do not add tests that merely mirror trivial implementation details.
- Use deterministic software fixtures rather than physical printer actions. Keep fixtures outside production archives. Inspect representative saved/rendered results; avoid redundant screenshots and reports.
- Extend the existing timeline/manufacturing persistence. Artifact bytes, model revisions and individual print attempts are distinct identities. Deduplicate bytes by SHA-256; never infer identity from a filename or infer success from missing evidence.
- Historical artifacts and executions are durable records, not disposable preview caches. Preserve them across source removal, upgrades and reprints. Reprinting must retain the original execution unchanged and pass existing operator safety gates.

- Keep the registry model-centric. Logical models, branching revisions, immutable artifacts, locations, scoped authorities, baselines and executions remain separate. Inventory may register uncertain observations without hydrating originals or approving relationships.
- Use `make commission-pi` for routine target inspection; retain strict SSH host verification and cached read-only APIs. Deployment and physical actions require their own authorization.


## Fabrication ingestion boundary

- External artifact producers (LilBitDrop, OrcaSlicer, CAD publishers, filesystem
  watchers and CI) integrate through the native archive-only ingestion API or
  its existing protocol adapters. Internal adapters may call FabricationIngestion.
  Never give external producers direct access to the registry database or archive.
- The optional completed-directory handoff is a legacy/offline delivery mode,
  not a second archive. Do not add new transports, databases or slicers to
  implement provenance, gallery ordering or model reconciliation.
- Scoped ingestion credentials grant archive submission and receipt lookup only.
  Do not reuse operator credentials for new transports. Preserve explicit
  operator gates for staging, selection, printing and hardware control.
  The native Orca adapter may execute an explicit Upload and Print or Select
  only with a distinct, revocable owner-provisioned print credential and
  explicit direct-print opt-in. It must use the shared execution authority,
  exact executable verification and the existing printer safety guards.
  Ordinary ingestion credentials never acquire this authority.
- Distinguish canonical artifact hash, source observation/receipt, logical model,
  revision and manufacturing execution. Arrival timestamps are not engineering
  creation dates or print dates. Source paths, transport and filenames are
  evidence, never proof of authorship, ownership, authority or revision identity.
  No recorded execution is unknown print history, not proof of never printed.
- Reuse existing source observations, artifact_provenance and relationship tables
  for HMI provenance inspection and chronology. Keep source date evidence with
  its meaning; do not invent a date or silently substitute an ingestion date.
  Native API 3MF processing remains explicit upstream publication. The validated
  Orca sliced-package consumer may extract bodies and embedded toolpaths after
  canonical custody and register candidate observations. No transport may slice,
  run embedded commands, approve authority, stage or print.
- See docs/architecture/ingestion-api.md for the versioned adapter contract.
  Preserve compatibility with published clients and report actual capability
  and processing evidence rather than inferring gallery availability from receipt.
