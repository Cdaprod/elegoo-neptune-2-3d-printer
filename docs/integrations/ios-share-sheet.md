# iPhone Share Sheet → CDA Neptune PrintBay

**This is not native AirDrop.** A Bluetooth name or BLE advertisement does not
make Linux appear in Apple's AirDrop device picker. Native AirDrop requires a
compatible discovery/transfer stack that has not been validated on this Pi.
Do not advertise iOS AirDrop support until actual iPhone discovery and transfer
are demonstrated on the target hardware.

## Architecture

iOS Files / CAD application's Share action → configured iOS Shortcut → HTTPS
reverse proxy (LAN, authenticated, TLS certificate trusted by iOS) →
`ios_share.py` (Pi loopback :8092) → existing authenticated receiver
(Pi loopback :8091) → atomic `completed/` handoff → read-only Observatory
ingestion → SHA-256-addressed archive. No automatic staging, delivery or printing.

The bridge accepts 3MF, STL, OBJ, STEP/STP, FCStd and G-code/GCO/GC/G
through the shared transport policy (50 MiB). Format signatures are checked;
receipt does not establish CAD validity or print safety. Python scripts, macros,
backup documents and other unlisted formats are rejected. The canonical archive
preserves original bytes, filename, SHA-256 and transport-specific provenance.

STL and OBJ surfaces use bounded Observatory previews. STEP/STP headers and
FCStd document metadata are inspected without running CAD; an embedded FCStd
thumbnail is displayed when present. Unsliced 3MF bodies are registered by the
existing package processor. All registrations remain candidates. Original files
can be downloaded for manual slicing. No automatic authority, slicing, staging
or printer execution is implied.

## Raspberry Pi commissioning (not automatic)

The existing `lilbitdrop-receiver.service` must be deployed and commissioned first.
Keep both the receiver and this bridge on loopback. Use the existing private
receiver token at `/home/cdaprod/.config/lilbitdrop/receiver-token`.

Run a manual, non-actuating smoke test of the share bridge via the actual Pi,
rather than exposing its loopback port directly to the LAN:

```sh
python3 integrations/lilbitdrop/ios_share.py \
  --token-file /home/cdaprod/.config/lilbitdrop/receiver-token
```

Production deployment requires a **separately reviewed** HTTPS gateway
with a valid certificate and request-size, rate, connection and timeout
limits. Authenticate the upload at the bridge, limit the gateway to trusted
LAN/VPN access, and ensure request URLs and bearer tokens are not logged.
Do not expose port 8092 directly; it has no TLS implementation.

For an iOS Shortcuts proof of concept, configure a Shortcut with:
- **Show in Share Sheet**, accepting Files.
- **Get Details of Files → Name** and no separate extension allowlist; the receiver applies the shared policy.
- **Get Contents of URL** using POST with the file as an octet-stream request
  body. Use a reviewed HTTPS URL such as
  `https://printbay.example.invalid/share?filename=<URL-encoded-name>`.
- Set `Authorization: Bearer <private receiver token>` and
  `Content-Type: application/octet-stream`. Store the token in a
  private Shortcut field; avoid screenshots, sharing or iCloud sync of
  credential-bearing Shortcuts. Prefer a scoped share token in a future
  revision rather than reusing the receiver token.
- Display the returned JSON receipt. A receipt indicates receipt, **not**
  completed canonical archival, processing or gallery availability. The receipt
  reports these separately as pending or unconfirmed; check Observatory for
  canonical archival and existing preview/registration status.

The shown URL is illustrative; replace it with the actual private hostname
and TLS setup **after commissioning**. Never use a public anonymous endpoint.

## Acceptance gates

Validate bridge authentication (no token, wrong token, correct token),
truncated upload, invalid filename, incorrect content type, oversized file,
concurrent uploads, loopback-only bind, unresponsive receiver, exact SHA
verification and a real end-to-end handoff. Verify the receiving G-code appears
in Observatory without any staging or printer action. Record the Pi commit,
service states and actual iOS Shortcut test result.

Native AirDrop discovery remains **unverified** until an iPhone actually lists
CDA Neptune PrintBay in its AirDrop picker and a transfer completes. The
fallback Share Sheet upload is a different, explicitly labeled capability.

## User service management and qualification

The Pi's existing user units use the same receiver and bridge; do not install a
second listener. The templates in `deploy/raspberry-pi/lilbitdrop` describe the
reproducible API-first installation. The user must already own the incoming
directory and have separate private, owned `receiver-token` and
`ingestion-token` files under `~/.config/lilbitdrop`. The latter must match
Observatory's scoped ingestion credential. Neither grants printer control.

Run `python3 deploy/raspberry-pi/lilbitdrop/manage.py --check` for a read-only
comparison and authenticated loopback health check. After reviewing any
differences, `--apply` replaces only those two user unit files, records a
private rollback snapshot, reloads the user manager and checks archive-only
health. On failure it restores the prior units. `--rollback SNAPSHOT` restores
the recorded units only if their installed hashes still match. The installer
does not modify Caddy, private configuration or the archive. Existing working
units can be retained when their effective configuration has been verified.
User services require the desktop session or user lingering.

The `Caddyfile.example` snippet is for integration into a reviewed existing
HTTPS site. Preserve its certificate and the iPhone's trust chain; do not
replace the live Caddyfile or regenerate the CA. Keep the site restricted to
the intended LAN/VPN, disable request logging for the share route and validate
the full Caddy configuration before a separately authorized reload. The
snippet does not itself enforce network access restrictions.

For an explicitly authorized, nonprinting end-to-end check, run
`python3 deploy/raspberry-pi/lilbitdrop/qualify.py --submit-fixture`. This
submits one fixed synthetic OBJ, checks unauthenticated rejection, and verifies
the SHA-256 and receipt through Observatory. It never stages or prints. Add
`--https-url https://YOUR_PRIVATE_HOST/share` and, if needed, `--ca-file` with
the public CA certificate to check the TLS gateway with certificate validation.
The same fixture and provenance are reused on repeat runs. An iPhone Share
Sheet interaction remains a separate operator check.

## Native AirDrop boundary

Native discovery and transport are separate from the Share Sheet. The
read-only `deploy/raspberry-pi/airdrop/check.py` identifies USB wireless
candidates without configuring interfaces. It cannot establish AWDL support.
The `neptune-airdrop-ingest@.service` file is an inactive template, not a
receiver. A future qualified receiver must atomically publish a complete
regular file to the owned `~/.local/share/neptune/airdrop-complete` spool
before invoking an instance. The adapter rejects symlinks, unsafe names,
changing files and oversized or unsupported artifacts, then uses the same
canonical ingestion API with distinct `native_airdrop` provenance. It never
deletes the source or stages, selects or prints it.

Do not activate OWL, OpenDrop, Nexmon or monitor interfaces on the management
radio. Hardware qualification requires a dedicated compatible adapter, an
isolated transport and an actual iPhone discovery and transfer. A compiled
binary or USB device alone does not establish native AirDrop support. Preserve
stock boot firmware and plan any driver replacement or reboot for an approved
maintenance window with a recovery path.


## API-first handoff (preferred)

Configure the receiver with --ingestion-token-file pointing to a separate
private token file matching Observatory's NEPTUNE_INGESTION_TOKEN. The bridge
then returns an archived receipt only after canonical SHA-256 verification.
Without that flag, the original completed-directory handoff remains supported
and returns received_pending_ingestion. Neither status confirms gallery or
processing availability. See [ingestion API](../architecture/ingestion-api.md).

### Compatibility limits

The dedicated ALFA USB adapter remains separate from the management radio.
The previously observed rtw88_8821au monitor advertisement and available
channels are preliminary evidence only. They do not prove active monitor
operation, stable frame transmission or AWDL interoperability. OWL documents
active monitor mode and direct hardware access as requirements and describes
itself as experimental and unmaintained. OpenDrop requires AWDL and describes
its protocol compatibility as experimental. A reported rtw88 transmit timeout
is not proof of successful or failed AirDrop on this adapter.

References: [OWL requirements](https://github.com/seemoo-lab/owl#requirements),
[OpenDrop requirements](https://github.com/seemoo-lab/opendrop#requirements),
[rtw88 timeout report](https://github.com/lwfinger/rtw88/issues/316).
No radio was activated for model intake qualification. Native discovery and
an iPhone transfer remain unverified. The authenticated Share Sheet and
local spool adapter were exercised against the same isolated canonical API;
this does not establish native AirDrop compatibility.
