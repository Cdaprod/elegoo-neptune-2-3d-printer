# Neptune runtime qualification

## Scope and revisions

The prepared Observatory candidate is
`5f5e327abd2410c3e51bc06f183e1ad965a03097`. The running Observatory
remains at `6a59b7f588260a93c645bb3ebdad6f07f4a166d5` until the owner
approves the candidate on the touchscreen. Later commits add backup tooling
and Python formatting; the prepared image retains the exact revision shown
in the approval view. The [live display capture](../screenshots/observatory-update-live-ready-1280x400.png)
shows the ready state on the 1280×400 display.

The supervisor verified the Observatory database and archive backup, retained
the rollback image, verified the candidate image revision and imports,
validated Compose, and observed an operational idle USB connection. It
targets Observatory only. No physical print or printer command was sent.

## Observed services

- LilBitDrop and the iOS bridge were reconciled to managed user units.
  Authenticated loopback submission of a fixed synthetic OBJ returned a
  verified canonical receipt and matching SHA-256; an unauthenticated request
  was rejected. The receipt reported no staging or printing. Rollback snapshots
  of the previous unit files were retained privately.
- The existing Caddy configuration and trust chain were preserved. The
  example configuration adapted successfully with Caddy. Independent HTTPS
  qualification could not verify the private CA from the Pi or Mac system
  trust store. The CA was not bypassed or regenerated. An iPhone check using
  its trusted CA remains outstanding.
- The Mac OrcaSlicer installation and both Neptune presets were inspected.
  Their credentials matched the separate ingestion and print scopes without
  exposing the values. Read-only version requests through the existing
  loopback tunnel reported upload-only and authorized-print capabilities
  respectively. No live Orca print or G-code upload was requested.
- The operations dashboard and its user service are running. The installed
  OctoPrint container lacks the bundled Neptune plugins; the candidate image
  was built and started in isolation with no network, printer devices or live
  volumes. All three plugins were discovered and serial logging was enabled.
  The live OctoPrint container was not restarted while it owns USB: its
  persisted automatic connection setting is enabled. Its
  original image record was unavailable, so an unpaused filesystem export
  was imported with sanitized image defaults and verified in isolation.
  The separately captured private volume snapshot passed checksum and SQLite
  integrity checks.
- The management Wi-Fi link is up. The loaded Broadcom module is marked out
  of tree; the boot firmware selection was not changed. No experimental radio
  was activated and no network driver was unloaded. A stock-driver boot
  requires a maintenance window with a recovery path and suitable privileges.
  The USB wireless adapter is not present; native AirDrop discovery and
  transfer are unqualified.

## Software checks

The local integration suite passed 412 tests; the root suite passed 6 tests
and 2 subtests. The update supervisor passed 6 tests, tmux recovery passed
1 test, and the JavaScript suite passed 45 tests. Python lint and formatting
checks passed. Printer execution in these checks used isolated or mock backends.

## Remaining acceptance

1. Approve the displayed Observatory candidate using the authenticated
   touchscreen. The supervisor rechecks the backup, image, configuration and
   idle USB status before recreating Observatory.
2. Schedule an authorized OctoPrint maintenance window with the printer
   disconnected and automatic connection disabled. The candidate image and
   private rollback snapshot are prepared separately; verify plugin discovery
   and serial logging after cutover. Reconnection and a physical print each
   require separate authorization.
3. Verify the trusted iPhone Share Sheet path and native AirDrop discovery and
   transfer with a dedicated compatible adapter. OpenDrop's documented
   automatic acceptance and limited peer authentication require an isolated
   receiver and an explicit security review before connecting it to production.
