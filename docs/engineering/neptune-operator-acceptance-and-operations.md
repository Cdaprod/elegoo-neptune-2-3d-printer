# Neptune Observatory — operator approval, deployment identity, and Pi operations acceptance

Status: **requested / not implemented by this document**. Implementation target: draft PR #64 (`feat/63-multi-plate-fabrication`), coordinated with issues #65 and #67. This supplements rather than replaces the normative HMI journeys in those issues and `AGENTS.md`.

## Operator's physical environment and field evidence (2026-12-27)

- Raspberry Pi 4 SSH host `cda-rpi-4-printer`; physical Waveshare HMI resolution **1280×400**.
- The graphical service **`neptune-kiosk.service`** is running and launches `deploy/raspberry-pi/kiosk/launch.sh`; do **not** remove, disable, or repurpose this service.
- Separate historical tmux session `neptune-kiosk` originally followed `journalctl --user -u neptune-kiosk.service -n 100 -f`. Operator manually renamed it to `neptune-ops` and assembled one `Operations` window with six panes. ShellFish's `shellfish-1` session is independent.
- Running containers: `neptune-observatory` (port 8000) and `neptune-octoprint` (host port 5001).
- OctoPrint image `cdaprod/neptune-octoprint:local`, container created 2026-12-04T15:17:29Z. Running `octoprint serve --basedir /octoprint/octoprint`, with config `/octoprint/octoprint/config.yaml`.
- `OCTOPRINT_CONFIG_DIR` unset. `integrations/octoprint/91-configure-mks-remote` defaults `config_dir` to `/octoprint`; it exited **1** on initialization, while `90-install-octoprint-plugins` exited **0** and OctoPrint started anyway.
- All three plugin sources are packaged at `/opt/neptune-plugins/{neptune_terminal,neptune_sd_read,neptune_layer_inspection}.py`; the active `/octoprint/octoprint/plugins/` directory was empty; no `neptune_*.py` was found under `/octoprint`.
- Repeated `404 GET /api/plugin/neptune_sd_read` requests approximately every two seconds from Observatory to OctoPrint; an additional Observatory `OctoPrint API is unreachable or timed out` message was observed.
- `serial.log` explicitly reported disabled; checkbox was selected in the OctoPrint UI, but active logging/reconnect has not been verified. Prefer the native in-memory terminal bridge over continuous disk logging if available.
- These observations **do not prove** the reason script 91 exited 1: retrieve the unfiltered startup traceback and inspect transport environment/config before implementing the fix. They do establish a basedir mismatch that must be corrected.

## A. Foreground physical touchscreen print approval

A native OrcaSlicer `Upload and Print` request must create a durable **pending physical approval** intent, not silently stage only and not actuate on an archive-only token. Observatory Print Bay's existing final **full-width** Review & Print flow and plate selector from #65 must remain intact.

- Present a high-priority, non-clipped, touch-friendly fullscreen overlay in the physical 1280×400 kiosk from any workspace, including cinematic idle; restore prior workspace after disposition. Do not require navigating to Settings, though Settings must also show pending/history.
- Show exact source (Orca, Gallery, Print Bay), file and immutable executable hash, selected plate and preview when available, printer identity/connection, material safety information, readiness errors, and requested action. Large **Reject** and **Approve & Print** controls.
- Persist queue and decision state across API/container/kiosk restarts; notify frontend promptly using existing event transport where suitable, with bounded retry/reconciliation after reconnection. Do not confuse receipt of a request with permission to execute.
- Bind approval to exact action, user/device/session, artifact digest, selected plate, printer, expiry and one-time claim; enforce authenticated local kiosk/operator presence with server-side authorization rather than assuming any browser request proves physical touch. Remote API or Codex requests cannot impersonate a tap.
- On approval, re-run current operator safety/telemetry/USB ownership/hash checks and once-only dispatch using existing delivery/start authority. Ambiguous physical outcomes must never auto-retry. Show accepted vs telemetry-confirmed states truthfully.
- No printer movement, heat, extrusion, motor changes, SD mutation or physical print without the specific physical operator action. Keep archive-only `Upload` non-actuating. Deployment/configuration approvals must be **distinct** from physical print approval; a touch approval system cannot bypass Codex/platform-enforced permissions.
- Cover double-tap, replay, stale request, changed artifact, restart, network loss, competing requests, unauthorized remote client, disabled capability, and offline kiosk with deterministic tests and actual 1280×400 visual evidence.

## B. Version and deployment provenance

- Display concise actual `vX.Y.Z` at the top right near **Desktop**; full semantic version, commit SHA, image identity, build timestamp, rollout state and runtime capabilities in Settings and diagnostics.
- One authoritative release version; derive build revision automatically from immutable source/build metadata, not the current Pi Git checkout or arbitrary defaults. Missing metadata must display `unknown`, not fabricate a version.
- Add packaging/runtime tests and a documented version/release policy. Keep deployment identity distinct for Observatory and OctoPrint.

## C. OctoPrint runtime correction and capability gating

- Diagnose script 91's exact failure from full container startup output; reconcile `OCTOPRINT_CONFIG_DIR` with OctoPrint's actual `--basedir` and persisted volume, avoiding config duplication or migration of operator settings.
- Ensure all bundled single-file Neptune plugins are installed into the active plugin directory, registered and discoverable, with image/boot initialization failure surfaced as unhealthy/degraded rather than silently continuing as fully functional.
- Retain existing authenticated credentials, sole OctoPrint printer connection, transport, archive and database volumes. Do not provision a new USB client or turn on native SD retrieval without the separate hardware/transport prerequisites documented in `docs/native-robin-sd.md`.
- Gate Observatory calls to optional plugins on verified runtime capabilities. Absent plugin endpoints should report unavailable once with useful context and bounded retry/backoff, not 404 every 2 seconds indefinitely. Do not simply suppress warnings in the log dashboard.
- Test both installed and absent-plugin modes. Verify actual endpoint availability and plugin activation after deployment; maintain rollback.
- OctoPrint/Python/plugin upgrades are **separate compatibility-qualified maintenance**, not a reason to change working transport or rush a destructive update during this recovery.

## D. One-window, boot-persistent `neptune-ops` console

Implement version-controlled installer, idempotent launcher, systemd user unit and tests/docs under `deploy/raspberry-pi/operations/` (or an existing canonical equivalent).

Exactly **one** tmux session `neptune-ops` with **one** window `Operations`, six live panes:

1. Observatory useful application/deployment/approval/print logs (retain errors; suppress only repetitive successful polling in presentation).
2. Printer communication through existing plugin read-only events where supported; otherwise honest capability-unavailable status. Do not force high-volume `serial.log`.
3. Docker container lifecycle/health events; avoid health probe `exec_create/start/die` spam.
4. OctoPrint core log, including plugin failures and 404 until fixed.
5. Bounded, narrow-terminal system/container metrics.
6. Waveshare kiosk journal and graphical-session diagnostics.

Requirements: stable pane titles, restart-safe log reconnects, no duplicate windows/sessions/process followers, single attach command from ShellFish, graceful empty streams, and correctly sized viewport behavior. Must not mutate printer or restart the kiosk. Preserve independent interactive SSH shell.

Inspect *all* actual tmux/screen/SSH/systemd boot hooks before changing any. Remove only the **obsolete journal-only console bootstrap**, not `neptune-kiosk.service`, not ShellFish, and not unrelated terminal sessions. Document the distinction and any intentional session name migration. Enable user service at boot with appropriate user lingering only after confirming policy and ownership. Include startup, reboot, idempotency, shutdown, attach and rollback tests; never claim reboot qualification without evidence.

## E. Delivery / acceptance

- Implement code, tests, deployment configuration and documentation on PR #64's existing head after reconciling concurrent Codex changes. Maintain issue #65's historical full-width Review & Print journey and #67's verified physical print path, without duplicating authority/queue implementations.
- Add screenshots at 1280×400 and test receipts as PR artifacts/comments with exact commit. Include failure and degraded-state coverage and proof that neither deployment nor a passive upload moves the printer.
- Provide a single safe, copy-pasteable Pi deployment and rollback procedure, preserving config, database, archive and prior images. Verify runtime image revision, actual plugin load and API, version metadata, six-pane boot session and physical-kiosk UI separately.
- Do **not** declare owner physical approval or actual printing complete from mocked tests or API 2xx responses. Keep PR #64 draft and issues #65/#67 open pending physical acceptance.
- All implementation and routine engineering decisions within this scope may proceed without further task-level chat approvals; runtime permission boundaries, deployment identity checks and real-world physical operation authorizations remain enforced.
