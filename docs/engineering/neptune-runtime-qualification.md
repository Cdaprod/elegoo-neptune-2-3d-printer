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

### Register errors: boot timeline

The retained kernel journal places the failures in the first USB enumeration,
not during later steady operation. Monotonic seconds since boot:

| Time | Observation |
| --- | --- |
| 7414.428 | USB device 5 enumerates |
| 7415.316 | USB descriptor read returns -71 |
| 7415.756 | Firmware 42.4.0 initializes |
| 7416.416–7416.417 | Register write/read/write return -71 |
| 7416.644 | USB device 5 disconnects |
| 7417.444 | Register read times out with -110 |
| 7417.756–7417.855 | USB device 6 enumerates and firmware 42.4.0 initializes |

Linux reports -71 as EPROTO and -110 as ETIMEDOUT. The timeout follows the
disconnect; the journal does not establish why the device disconnected or
whether that last transfer was already in flight. There were no further
matching register failures in the retained current boot journal. Earlier
retained boots had no matching driver messages, so they provide no comparison.
The Pi reported `get_throttled=0x0` at inspection; this cannot rule out a
USB signal or power issue at the adapter. The evidence favors an initial
enumeration/re-enumeration event over a demonstrated persistent fault, but
does not prove the hardware or driver fault-free. Repeated errors during
normal operation would change that assessment.

### Upstream compatibility

- The installed kernel is `6.18.50+rpt-rpi-v8`, using its in-tree
  `rtw88_8821au` module, not the separately maintained
  [rtw88 backport](https://github.com/lwfinger/rtw88). The module file is
  present under the running kernel's module tree; package ownership could
  not be established locally. The [upstream 6.18 device table](https://github.com/torvalds/linux/blob/v6.18/drivers/net/wireless/realtek/rtw88/rtw8821au.c)
  includes 0bda:0811. Its [USB implementation](https://github.com/torvalds/linux/blob/v6.18/drivers/net/wireless/realtek/rtw88/usb.c)
  uses USB control transfers for register access. This is a comparison
  to upstream 6.18, not an exact source attestation for the Pi build.
  See the [kernel USB error documentation](https://docs.kernel.org/driver-api/usb/error-codes.html).
- Installed [OWL](https://github.com/seemoo-lab/owl) checkout
  `0ee3263f944ea721c355f826aa90d636d012a512` documents active monitor
  mode and frame injection as requirements and recommends an Atheros
  adapter for its own development. The advertised Realtek capabilities
  do not establish that OWL can transmit successfully or that active
  acknowledgments work.
- Installed [OpenDrop](https://github.com/seemoo-lab/opendrop) is 0.13.0
  from checkout `11fe7ba7861093b302bc0637e8cb10adf2d29337`. Its README
  documents automatic receipt and incomplete peer authentication. Keep
  reception isolated and archive-only; native discovery and transfer remain
  hardware dependent. No radio operation was activated for this review.

The remaining radio qualification requires separate authorization for an
isolated OWL session and iPhone discovery/transfer. Preserve wlan0, the LAN
address and default route. No driver replacement is indicated by this log alone.

## OctoPrint production cutover

Candidate source `81b3db4ea5d9a0ff0c04393615af9380a710b4de` was built on the
Pi as image `sha256:af788c8caa925ef8e0bf49d3d4b4ce3c9a6d9e82c467922d2e4e732f6af730a9`.
The owner authorized maintenance after physically disconnecting USB. Fresh
private snapshots passed checksum and SQLite checks; the rollback image and
separate rollback volume were retained. The original volume was preserved.

An isolated boot using a copy of that fresh snapshot passed HTTP startup,
disabled auto-connect, serial logging and enabled-plugin checks for the
three Neptune plugins and FilamentManager. It had no network access or
printer devices. The temporary container and volume were removed. Compose
rendered the existing USB service with the candidate overlay without
recreating any live service. The Observatory remained healthy; read-only
OctoPrint connection and job endpoints reported Operational.

The first deployment failed qualification: the legacy init script did not
receive the container environment, leaving automatic connection enabled.
The guarded rollback restored the previous image to a separate volume with
auto-connect disabled. The same candidate was then requalified with
`S6_KEEP_ENV=1` and deployed successfully. The running image matches the
candidate digest above. The production container is running, Observatory is
healthy, and read-only OctoPrint endpoints report Offline. The required
Neptune plugins, serial connector, remote connection and FilamentManager are
enabled. Serial logging is enabled and the USB port is preferred.

The candidate runs without a USB device mapping while the cable is absent.
The cable can be plugged back in safely; OctoPrint cannot connect yet.
The USB mapping is staged separately for a controlled service recreation
with auto-connect still disabled. A subsequent connection and physical
print require separate authorization. No print was started.

Read-only requests through both Mac Orca presets verified upload-only and
separately authorized print capabilities. No G-code was uploaded. Native
AirDrop remains independent of the printing deployment.

## Controlled USB connection

Following owner authorization, the configured USB adapter was verified as
VID/PID `1a86:7523`, driver `ch341`, with character-device mode `0660`.
The production OctoPrint container was recreated with only the configured
USB mapping. Automatic connection remained off during startup. One explicit
connection request reached Operational; no print was started.

The deployed source was `ff6c4954ff0bb0004425b549b56b9dc1e10e8a4a`,
image `sha256:808189cde6d7655d4dc215ace5ff610ff4b4a96e4240e051ba15578de47f01b2`.
OctoPrint reported Operational and no active job. One read-only sample
reported nozzle 22.37 °C and bed 22.84 °C; Observatory reported fresh
22.49 °C and 22.80 °C readings. Its printer state was idle, with no
active print and no control capability blockers. Both Orca presets returned
their expected upload-only or separately authorized print capabilities.
These temperatures are point-in-time observations, not setpoints.

Only after connection and telemetry qualification was the persisted
auto-connect preference enabled. The USB initializer preserves that
preference only when the previously selected port matches the configured
USB port; its default remains off. Serial logging and required plugins
were verified. The prior image, snapshot and rollback volume remain
available. Native SD byte access was not advertised as available and was
not enabled or exercised. Physical printing remains pending acceptance.

## Software checks

The local integration suite passed 414 tests. The focused OctoPrint
backup, cutover and startup checks passed 14 tests and 2 subtests.
The update supervisor passed 6 tests, tmux recovery passed
1 test, and the JavaScript suite passed 45 tests. Python lint and formatting
checks passed. Printer execution in these checks used isolated or mock backends.

## Remaining acceptance

1. Observatory deployment is verified. The supervisor rechecked the backup,
   image, configuration and idle USB status before recreating Observatory.
2. OctoPrint cutover is verified. Restore the staged USB mapping after
   the cable is attached and before separately authorized connection.
   Native SD qualification and physical print acceptance remain pending.
3. Verify the trusted iPhone Share Sheet path and native AirDrop discovery and
   transfer with the dedicated adapter in an authorized isolated qualification.
   OpenDrop's documented
   automatic acceptance and limited peer authentication require an isolated
   receiver and an explicit security review before connecting it to production.
