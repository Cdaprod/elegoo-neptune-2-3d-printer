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
