# Neptune runtime qualification

## Scope and revisions

The owner approved Observatory candidate
`5f5e327abd2410c3e51bc06f183e1ad965a03097` on the touchscreen. The
supervisor reports deployed, and the running container has that revision
label and is healthy. Read-only OctoPrint connection and job status both
reported Operational; Observatory controls and Orca print configuration
are enabled. Later commits add tooling, formatting and evidence. The
[display capture](../screenshots/observatory-update-live-ready-1280x400.png)
records the earlier ready state on the 1280×400 display.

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
- The management Wi-Fi link remains up with the default route on the
  onboard interface. The loaded Broadcom module is marked out of tree; the
  boot firmware selection was not changed. No experimental radio was
  activated and no network driver was unloaded. A stock-driver boot requires
  a maintenance window with a recovery path and suitable privileges.

## Dedicated USB adapter

Read-only observations on kernel `6.18.50+rpt-rpi-v8` identified USB
`0bda:0811` on `wlan1` with `rtw88_8821au`. Three samples five seconds
apart showed the same driver, PHY and capabilities. The interface remained
down, with no assigned addresses or default route. The management interface
and route were unchanged.

The driver advertised monitor mode, two bands, channels 6, 44 and 149,
and the `frame`, `set_channel` and `remain_on_channel` commands. It
reported no supported interface combinations. These are advertised
capabilities, not proof of successful transmission or AWDL operation.
The visible boot journal contained three register errors `-71` and one
timeout `-110` during initial attachment, followed by another firmware
initialization. No later adapter errors appeared in the visible boot log;
the short observation does not establish long-term stability.

Qualification did not bring up an interface, transmit test frames or change
a driver or route. Actual OWL interoperability and iPhone discovery and
transfer remain unverified. [OWL](https://github.com/seemoo-lab/owl) describes
additional link-layer requirements, and [OpenDrop](https://github.com/seemoo-lab/opendrop)
documents peer authentication limitations. Keep the archive-only boundary
and isolate any future receiver from the management network.

Repeat the read-only inventory with
`python3 deploy/raspberry-pi/airdrop/check.py --interface wlan1 --samples 3 --interval 5`.
It never configures a radio or treats advertised commands as a passed
transmission test.

## Software checks

The local integration suite passed 414 tests. The root suite passed 6 tests
and 2 subtests. The update supervisor passed 6 tests, tmux recovery passed
1 test, and the JavaScript suite passed 45 tests. Python lint and formatting
checks passed. Printer execution in these checks used isolated or mock backends.

## Remaining acceptance

1. Observatory deployment is verified. The supervisor rechecked the backup,
   image, configuration and idle USB status before recreating Observatory.
2. Schedule an authorized OctoPrint maintenance window with the printer
   disconnected and automatic connection disabled. The candidate image and
   private rollback snapshot are prepared separately; verify plugin discovery
   and serial logging after cutover. Reconnection and a physical print each
   require separate authorization.
3. Verify the trusted iPhone Share Sheet path and native AirDrop discovery and
   transfer with the dedicated adapter in an authorized isolated qualification.
   OpenDrop's documented
   automatic acceptance and limited peer authentication require an isolated
   receiver and an explicit security review before connecting it to production.
