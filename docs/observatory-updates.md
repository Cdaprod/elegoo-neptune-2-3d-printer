# Observatory candidate updates

The Pi runs a separate user systemd service, `neptune-update.service`, on
loopback only. The authenticated kiosk opens its release view in a modal over
the current workspace. After a verified deployment or deferral, the modal
shows the outcome briefly and closes, preserving the underlying workspace.
Close also dismisses the view without taking a deployment action. The service
accepts the existing Observatory session cookie, requires the exact local
origin for changes, and binds approval to a candidate SHA and one-use nonce.
The browser cannot supply commands, paths, credentials, image names or Compose
options. The service never sends printer commands.

## Lifecycle

The owner or engineering agent prepares a reviewed, clean checkout at the
full candidate SHA with `supervisor.py prepare ROOT SHA`, as the desktop user.
Preparation captures the running Compose identity, preserves the image and
private configuration, verifies a consistent SQLite and fabrication archive
backup, builds from the exact Git archive, and checks the candidate image and
imports. A separate print credential is generated if absent. The original
configuration remains active until approval. Preparation requires a connected,
idle printer on the existing supported USB transport; no transport changes
are made.

Install the release view using `deploy/raspberry-pi/update/install.sh` from
the reviewed source after preparation. The installer adds a user service and
a kiosk override without replacing the Observatory or OctoPrint containers.
It restarts the kiosk only. The view shows the running image revision (or an
unrecorded revision and separately identified source match), candidate,
backup and rollback checks, and the observed printer state. Defer leaves
the deployment unchanged. Approve rechecks image IDs, private configuration,
backup integrity and idle USB status before recreating only
`neptune-observatory` in its existing Compose project and volumes.

Approval and progress are stored in the private
`~/.local/state/neptune-update/plan.json`, outside the container. On success,
the supervisor verifies image identity, health, flags and read-only printer
status. On a failure after configuration changes, it attempts to restore the
previous image and configuration only if the retained materials match and the
printer is idle. An interrupted supervisor marks the plan interrupted and
never retries it automatically. Inspect the retained image, configuration and
backup before recovery. A verified deployed plan can be archived with
`supervisor.py retire` before preparing the next candidate. Private plan
files and backups must never be committed.

Removing the update integration consists of disabling the user service,
removing only its kiosk override, reloading systemd and restarting the kiosk.
Retain the private state and rollback image until the owner accepts the release.
This does not stop OctoPrint or alter printer settings. Physical print acceptance
requires separate authorization.

## Operations dashboard

`deploy/raspberry-pi/ops/neptune-ops` and `neptune-ops.service` preserve the
installed six-pane tmux dashboard: Observatory, printer serial log, Docker
events, OctoPrint core, resources and kiosk. The user service restarts the
supervisor, which recreates a missing session and respawns dead panes.
Install the script as `~/.local/bin/neptune-ops` and the unit under the user's
systemd directory. Existing sessions are retained.

## PR #64 candidate preparation evidence

On 2026-12-27 the Pi prepared candidate
`6a59b7f588260a93c645bb3ebdad6f07f4a166d5`. The running image had no revision
label; its installed application files matched the source tree at
`18c71c35b236298f2d7e480288462af394bb499b`. This does not establish the
original image build commit. Both package versions reported 0.1.0.

- Running image: `sha256:a25c5f1066366272b0f10fb75a262a9b9fa8e473dbe74941e4b08c490baab4c7`
- Candidate image: `sha256:81cf757972807e06cbb52a23f80c32ce17257c3ec71bd927e00e8646122908c0`
- Verified backup SHA-256: `4c92498d372a6060e4d07315d35e02a60a789f3f975e91b016e51cdfa229c33a`
- Candidate image import and revision checks passed. OctoPrint reported
  Operational, no active job, USB and a rectangular 220 × 220 × 250 mm profile.
- Existing Observatory remained running. Print flags and a distinct credential
  were staged privately. A separate Mac Orca preset was created; the original
  preset was preserved.
- The authenticated release view was observed on the physical 1280 × 400
  display: [approval screen](screenshots/observatory-update-approval-1280x400.png).

The operator approved the candidate on the touchscreen. The supervisor verified
the running image, revision, health, configuration and idle USB status. No print,
heating or motion command was issued. Physical print acceptance remains pending.
The kiosk now returns to its workspace after
the update result instead of leaving a standalone release page open.

## Pause and approval overlays

The pause overlay follows fresh printer telemetry from the shared status API.
It opens for reported pauses regardless of origin. The header badge reopens it
after dismissal; Close and Escape never issue a command. It shows the reported
filename, state and elapsed time, plus the managed checkpoint reason and layer
counts when the exact execution identity is verified. Unreported values remain
unknown. Resume and cancel require an exact fresh USB local job and explicit
operator confirmation through the existing control endpoint. An uncertain
request is not automatically retried.

The release overlay displays recorded candidate qualification, commit summaries
and the target service. **Reject** consumes the candidate without deploying.
**Approve & Apply** requires recorded qualification and the existing authenticated
candidate and nonce checks. The supervisor still applies Observatory only.
An OctoPrint image or service restart requires separate approval and rollback
preparation; building a qualification image does not activate it. Old plans
without structured evidence cannot be approved by the updated supervisor.

## Native SD and operations

Native SD GET polling reads only the last explicitly refreshed inventory.
**Read native SD directory** requests a guarded, attended refresh through the
existing OctoPrint owner, requiring fresh idle USB telemetry. An unavailable
bridge or uncommissioned firmware is reported. Background archiving consumes
the cached inventory and never refreshes the directory itself. Directory
identity is not a content hash; retrieval verifies the snapshot separately.

The installed Pi operations script and unit matched the repository copies.
The supervisor now repairs missing named panes as well as missing sessions.
`deploy/raspberry-pi/ops/install.sh` installs the script and user unit and
restarts only the operations supervisor. It preserves the existing tmux
session. The Pi has user lingering enabled.

## Qualification evidence, 2026-12-27

Live read-only checks reported fresh idle OctoPrint telemetry, controls enabled,
no inspection host adapter, and no cached SD listing. The live release supervisor
reported the previously deployed candidate. No printer action was sent.

An isolated Pi build of the OctoPrint source at `02e8a52` produced
`neptune-octoprint:qual-02e8a52` (image
`sha256:29ff44bf9eb2c5be2f07fcfcc4282f06a76054f4cd910e964b4ed8faf932fcc8`).
With network disabled, no devices and a temporary volume, OctoPrint discovered
all three bundled Neptune plugins in its active plugin directory; serial
logging was enabled. The temporary container was removed. The running
OctoPrint container was not recreated. Scheduled parking remains locked by the
native resume interlock and commissioning requirements.

The following images show isolated presentation simulations, not physical
printer or deployment acceptance:

- [Pause overlay](screenshots/pause-overlay-simulated-1280x400.png)
- [Approval overlay](screenshots/update-approval-simulated-1280x400.png)

The HTTP tests exercise the actual supervisor and Observatory handlers with
isolated state and a fake printer backend. They verify rejection, candidate
binding, guarded control dispatch and cached SD reads without serial traffic.
## Preparing OctoPrint separately

The Observatory supervisor targets only Observatory. Recreating OctoPrint
while it owns a connected printer can interrupt USB and trigger connection
handshakes, so it is not part of that cutover. Build and qualify the OctoPrint
image in isolation first. With an image tagged
`neptune-octoprint:candidate-<short-sha>` and labeled with the full revision,
`python3 deploy/raspberry-pi/octoprint/prepare.py --prepare FULL_SHA`
retains the running image and verifies a private snapshot of its named volume.
The helper has no network or printer devices and mounts the volume read only.
SQLite databases use the online backup API; logs are omitted. The snapshot
contains private configuration and must remain private. No container is
recreated. Perform a separate guarded cutover only during an authorized
maintenance window with the printer disconnected and auto-connect disabled;
verify plugin discovery and serial logging before reconnecting under separate
authorization.

After building the candidate with its full revision label, run
`python3 deploy/raspberry-pi/octoprint/qualify.py --snapshot PRIVATE_SNAPSHOT --revision FULL_SHA`.
This verifies the snapshot and rollback image, renders the existing Compose
project with a private candidate overlay, and boots a disposable copy of the
snapshot with networking and printer devices unavailable. It checks HTTP,
plugin discovery, serial logging and disabled automatic connection. The
temporary container and volume are removed afterwards. The overlay and
preflight receipt remain beside the private snapshot. The script never
recreates the live service. A new snapshot is required if the live image or
volume changes; refresh the snapshot immediately before an authorized cutover
to preserve subsequent data changes.

The connection initializer now writes OctoPrint 2's
`printerConnection` preferences and keeps any pending legacy serial
migration consistent. USB startup always disables automatic connection.
The MKS auto-connect opt-in is restricted to the matching Wi-Fi endpoint.
FilamentManager 1.9.1 imports a removed OctoPrint 1 symbol. The startup
compatibility check removes that import only after verifying it is unused;
it fails closed if the plugin begins using the symbol. Its pinned SQLAlchemy
1.1 also fails under the image's Python 3.10. The image build patches the
wheel dependency metadata and its RECORD to use SQLAlchemy 1.4.54, with
both changes checked against the expected original wheel. Review this
compatibility patch when upgrading the plugin. The offline probe
checks that the three Neptune plugins and FilamentManager are enabled by
the running candidate, rather than relying on files being present.

For the authorized `81b3db4` maintenance cutover, `cutover.py` verifies
the disconnected host device, candidate and rollback identities, private
snapshot, and rendered Compose service. It recreates only OctoPrint with
USB passthrough removed and auto-connect disabled. Failed runtime checks
restore the retained image using a separately restored volume. The
`S6_KEEP_ENV=1` setting supplies the Compose environment to the legacy
init scripts in this image; without it the connection initializer can fail
without stopping the container. The offline probe checks the initializer
and preferred USB port explicitly.

After successful cutover, `--stage-usb` renders a private USB mapping
overlay without applying it. Once the cable is present, restoring that
mapping requires another guarded service recreation with auto-connect off.
Connecting the printer remains a separate authorized action.

For the authorized USB reconnection, `reconnect.py` validates the device,
snapshot, candidate, mapping and rollback before recreating only OctoPrint.
It sends one connection request, polls read-only telemetry and enables the
persisted auto-connect preference only after Observatory synchronization
passes. An ambiguous connection is never retried automatically. The USB
Compose override preserves an existing preference for the matching port;
it does not turn auto-connect on by itself. A failed mapping rolls back to
the disconnected image and a separately restored volume.

If Docker has lost the running image record, preparation exports the running
filesystem without pausing the controller and imports only allowlisted image
defaults. Runtime configuration is retained separately. The resulting image
is a filesystem snapshot, not the original image identity. To reuse a
previously verified snapshot after a failed preparation, pass its full image
ID with `--reuse-rollback-image`; the retained tag must match. To reuse a
rollback image from an earlier candidate, also pass its scoped
`--reuse-rollback-tag`. Preparation requires a verified prior snapshot
matching the live image and volume before reusing that tag.

## Upgrading an existing supervisor

For an installed supervisor whose previous plan is deployed or rejected,
`python3 deploy/raspberry-pi/update/upgrade.py` compares the four installed
files. With owner authorization, `--apply` snapshots those files privately,
restarts only the user supervisor and verifies its authenticated state endpoint.
On failure it restores the snapshot. `--rollback SNAPSHOT` checks the recorded
hashes before restoring. This does not approve or deploy an application
candidate. Retire a completed plan before preparing the next candidate.
