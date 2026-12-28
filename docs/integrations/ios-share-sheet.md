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

## Native AirDrop integration

The native receiver is separate from the HTTPS Share Sheet bridge. Native
reception is available only in a supervised, five minute quarantine window.
Neither service is enabled at boot. Native iPhone discovery and transfer still
require hardware acceptance. The existing Share Sheet services remain independent.

The existing Pi installation was reconciled against OpenDrop 0.13.0,
setuptools 80.9.0 and OWL source revision
`0ee3263f944ea721c355f826aa90d636d012a512`. The reviewed OWL binary SHA-256
was `af69c6e67aa828de0e3a461c10684f5e93c8aa84204c89ea3b76ba80f528f1fc`.
These identify the inspected artifacts; they do not establish radio compatibility.
The receiver was qualified with OpenDrop's libarchive CPIO output and an isolated
Observatory API. No native service was started or production configuration changed.

### Components and boundaries

- The system OWL service uses only the dedicated USB adapter. Its supervisor
  checks the USB identity, absence of a LAN address/default route on that
  adapter, and the management address and IPv4 default route on wlan0.
  It stops the child if those checks fail. It never edits NetworkManager,
  routes or the management interface. After a failure it requires operator
  review; it does not restart the radio automatically.
- The user receiver requires the active guarded OWL unit and a link-local
  IPv6 address on awdl0. It binds to that address, checks the peer's link
  scope, and advertises through OpenDrop 0.13.0. It does not configure radios.
  The service exits if its transport checks fail. Systemd bounds restart attempts.
- OpenDrop does not authenticate Apple peers. An explicitly authorized window
  accepts one claimed STL, STEP/STP or 3MF filename with bounded gzip/CPIO and
  HTTP input. Only the envelope headers are inspected. Original wire bytes and
  their SHA-256 are retained in a private quarantine directory. No model is
  extracted, validated as geometry, submitted, sliced, staged or printed.
  An HTTP success means quarantined, not archived. The quarantine is limited to
  32 items and 512 MiB with a 1 GiB free space reserve. Review and promotion
  require separate authorization; the archive worker never scans quarantine.

### Installation and activation boundaries

The root installer at `deploy/raspberry-pi/airdrop/install.py` defaults to a
dry run. It requires the reviewed OWL binary and its SHA-256; with `--install`
it stages a root-owned binary, guard and system unit, refusing to overwrite an
existing installation. Review the binary provenance and dependencies first.
The user installer stages disabled units and creates a disabled private
configuration. Neither installer starts or enables anything. The existing
OpenDrop virtual environment must contain version 0.13.0; its setuptools pin
is 80.9.0. The legacy archive worker does not read quarantine.

`start-window.py --revision FULL_COMMIT_SHA` requires an exact clean tracked
checkout and interactive sudo authentication. It installs the reviewed
transport if absent, checks installed files, starts the guarded transport and
a transient user receiver, and stops both when the window closes. The root
transport and receiver have independent runtime limits; the receiver also
enforces the earliest boot-scoped monotonic deadline during transfers. A lost
terminal cannot extend the window. No units are enabled. Stopping these units
leaves Share Sheet and printer services independent. The supervisor cannot
prove driver stability or iOS discovery.

### Hardware acceptance still required

1. Confirm the guarded OWL process starts on the dedicated ALFA adapter
   without changing wlan0, its connection, address or default route. Check
   stability across repeated transfers and an orderly stop. If the driver
   cannot sustain the required AWDL operations, stop and preserve management
   connectivity; a different compatible adapter may be needed.
2. Confirm the iPhone's native AirDrop picker actually lists **Neptune Print
   Bay** with its discoverability settings appropriate for the test. OWL
   requires active monitor support; advertised monitor capability alone is
   insufficient. OpenDrop is experimental and does not provide Apple peer
   authentication. Its upstream BLE discovery limitations also mean visibility
   cannot be guaranteed from a running service or mDNS announcement.
3. Send one STL, STEP and 3MF from iOS. Verify the quarantined envelope receipts
   and hashes. No model should appear in Observatory until separately reviewed
   and explicitly promoted through canonical ingestion. Check that unsupported
   filenames are rejected and nothing is staged or printed.
4. Stop the native services and verify the management network and independent
   HTTPS Share Sheet remain available. Record any discovery or transfer
   failure before changing driver or firmware.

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

### Guarded qualification checkpoint

At revision `4980e81`, the Pi checkout was fast-forwarded without changing
tracked local edits. The dedicated-adapter guard and OWL binary hash check
passed. The user units were staged with a disabled configuration; the receiver
and drain timer remain inactive. The Share Sheet archive-only health check
passed. The system unit was not installed: the SSH account requires interactive
sudo authentication. No radio service was started.

Before a supervised native test, the owner must authenticate the privileged
installation and explicitly acknowledge that OpenDrop cannot authenticate the
sender as their iPhone. Link-local scope is not identity. If this exposure is
unacceptable, keep the native receiver disabled and use the authenticated
Share Sheet bridge. Active monitor support and iOS visibility remain untested;
stop if OWL reports unsupported capabilities. No fallback to the onboard radio
or to a guard bypass is permitted.

### Startup import correction

The first supervised attempt authenticated and installed the system unit, then
failed because a generic `receiver` import resolved to LilBitDrop. The launcher
now imports `neptune_native_airdrop.receiver` before authentication. Its
`--check-imports` option verifies the source without starting services. A
subprocess regression test preloads LilBitDrop's `receiver` and runs the actual
launcher. After the failed attempt, the Pi reported the native services
inactive, no window configuration or quarantined items, no `awdl0`, and the
dedicated interface back in managed mode. The Share Sheet health check passed.
The installed guarded system unit is retained and remains disabled at boot.
Native discovery and transfers have not yet been verified.

At `8b778e4`, the Pi checkout resolved `transport_ready` to the dedicated
package both normally and with LilBitDrop's `receiver` preloaded. The same
check passed under the OpenDrop virtual environment in a transient user unit
with the receiver's sandbox properties. The installed root guard and unit
matched the checkout. These checks did not start the radio or receiver.

### AWDL startup failure

The next supervised attempt started the system unit, but OWL exited five
seconds later. Its invocation journal reported a netlink “Operation not
supported” error followed by failure to enter monitor mode. The installed OWL
source requests active monitor mode at that point. This establishes that the
current adapter/driver/kernel combination rejected that operation; it does not
identify a specific firmware defect. The unit was `Type=simple`, so systemd
reported it started before OWL initialized. The receiver correctly refused to
open. This was not a dependency ordering or authentication failure.

`start-window.py --check-service` reports the systemd state and a bounded
classification of the latest invocation journal without starting anything.
The launcher stops immediately on a failed service, waits only for a running
service's interface to become ready, and refuses another attempt after the
observed unsupported operation. Journal access failures remain unclassified.
After cleanup, the unit was inactive/failed, `awdl0` absent, the dedicated
interface managed, the management guard and Share Sheet health passed, and no
window configuration or quarantined items remained. No new radio test is
authorized by this diagnostic correction.

At `80b6ece`, the Pi's read-only `--check-service` reported
`radio_operation_unsupported`, `failed`, exit status 1, both in the normal
shell and the sandboxed OpenDrop environment. The receiver diagnostic
reported `ready: false`; OpenDrop 0.13.0 was present. The guarded unit and
installed guard matched the checkout. No service was restarted for these
checks.

### RTL8821AU driver research (2026-12-28)

OWL's [monitor request](https://github.com/seemoo-lab/owl/blob/0ee3263f944ea721c355f826aa90d636d012a512/daemon/netutils.c#L202)
uses `NL80211_MNTR_FLAG_ACTIVE`. The Pi kernel's
[nl80211 gate](https://github.com/raspberrypi/linux/blob/ba32401d1a428be5a16e4900d03ec8334f8e5a42/net/wireless/nl80211.c#L4313)
requires the wiphy to advertise `NL80211_FEATURE_ACTIVE_MONITOR`. Ordinary
monitor mode and TX status reporting are separate capabilities. The prior
supervised attempt on one adapter returned `Operation not supported`; the
second adapter has not been exercised. Matching chipset names do not prove
matching hardware revisions or behavior.

| Candidate | Source and maintenance evidence | Assessment |
| --- | --- | --- |
| Pi in-tree rtw88 | [Pi 6.18 branch snapshot](https://github.com/raspberrypi/linux/tree/ba32401d1a428be5a16e4900d03ec8334f8e5a42/drivers/net/wireless/realtek/rtw88) includes [RTL8821AU USB ID 0bda:0811](https://github.com/raspberrypi/linux/blob/ba32401d1a428be5a16e4900d03ec8334f8e5a42/drivers/net/wireless/realtek/rtw88/rtw8821au.c). The driver source does not explicitly advertise the active-monitor feature; [hardware registration](https://github.com/raspberrypi/linux/blob/ba32401d1a428be5a16e4900d03ec8334f8e5a42/drivers/net/wireless/realtek/rtw88/main.c#L2132) reports TX status separately. | Maintained in the Pi kernel; observed rejection on the installed combination. Keep production unchanged. |
| [morrownr/8821au-20210708](https://github.com/morrownr/8821au-20210708) | [Source at 1a81999](https://github.com/morrownr/8821au-20210708/blob/1a819991f5b75e64dfcf922b96a6681f367cbba0/os_dep/linux/ioctl_cfg80211.c#L10153) declares monitor interface types, not the active-monitor feature. README describes ARM64 and community kernel support, and recommends the in-tree driver on newer kernels. | Vendor-derived candidate only; no verified Pi 6.18.50 build or OWL interoperability. A claimed kernel range is not proof of active monitoring. |
| [kimocoder/8821au](https://github.com/kimocoder/8821au) | [Source at f25c9b0](https://github.com/kimocoder/8821au/blob/f25c9b074abd8b0bf5966227949636aa5089f806/os_dep/linux/ioctl_cfg80211.c#L9479) declares monitor types but no active-monitor feature. Last inspected commit dates to 2020; README targets much older kernels. | No evidence for Pi 6.18.50 or OWL; not a maintained replacement to deploy. |
| [lwfinger/rtw88](https://github.com/lwfinger/rtw88) | Backport of the same driver family, rather than an independent RTL8821AU implementation. | No demonstrated active-monitor improvement over the in-tree driver. No reason to replace the production module. |

The Pi branch snapshot is source evidence, not a verified build match for
`6.18.50+rpt-rpi-v8`. The vendor source trees were inspected for explicit
`NL80211_FEATURE_ACTIVE_MONITOR`, `NL80211_MNTR_FLAG_ACTIVE` and
`MONITOR_FLAG_ACTIVE` declarations; none were found in their C/header files.
Absence of those declarations does not establish what every downstream build
does. No replacement driver was built, installed or tested on the Pi.

[OWL](https://github.com/seemoo-lab/owl) is experimental and archived; its
documented reference hardware does not establish RTL8821AU interoperability.
There is no verified drop-in option for either adapter. Retain the current
production driver and authenticated Share Sheet fallback. Any future hardware
evaluation should first establish documented OWL support and Pi compatibility
on an isolated setup; active-monitor support alone would still not establish
iOS discovery, transfer, or sender authentication.

### OWL hardware evidence (2026-12-28)

The upstream [requirements](https://github.com/seemoo-lab/owl#requirements)
recommend AR9280 as the development chipset. [Issue 9](https://github.com/seemoo-lab/owl/issues/9)
also explains that operation without active monitor can be possible in theory,
but missing ACKs may cause retries and HTTPS discovery timeouts. This does
not mean the installed OWL launcher supports that configuration: its guarded
startup rejected the active-monitor request. Do not remove the guard on the
production Pi.

| Hardware | Historical evidence | Pi 6.18.50 and modern iOS |
| --- | --- | --- |
| AR9280 PCI/PCIe | OWL's own development recommendation. [ath9k](https://wiki.debian.org/ath9k) is the PCI/PCIe driver. | Pi 4 has no conventional PCIe card slot; a bare card is not a USB dongle. No verified drop-in Pi configuration or current iOS transfer found. |
| AR7010 + AR9280 USB | [Linux Wireless lists](https://wireless.docs.kernel.org/en/latest/en/users/drivers/ath9k_htc/devices.html) Netgear WNDA3200, Sony UWA-BR100 and Penguin TPE-NUSBDB examples under ath9k_htc. | Independent USB candidates to investigate, not proven OWL equivalents to PCI AR9280. Confirm exact USB ID, revision and firmware availability; no current Pi/iOS transfer verified. |
| Archer T1U, reported USB 2357:0105 | The [OWL maintainer's reference](https://github.com/seemoo-lab/owl/issues/9) points to [issue 10](https://github.com/seemoo-lab/owl/issues/10): the 2019 Linux/macOS reporter eventually exchanged IPv6 pings, not a documented AirDrop file transfer. [mt76 issue 310](https://github.com/openwrt/mt76/issues/310) records the earlier TX failure. | MT7610U USB ID appears in [mt76x0u source](https://github.com/raspberrypi/linux/blob/rpi-6.18.y/drivers/net/wireless/mediatek/mt76/mt76x0/usb.c). TP-Link lists [V1 and V2](https://www.tp-link.com/ae/support/download/archer-t1u/); the historical report does not identify the retail revision. No current iOS transfer or Pi test verified. |
| Existing RTL8821AU | Prior supervised Pi attempt rejected active monitor. | Retain production rtw88 and Share Sheet; the second adapter is untested. |

Read-only inspection on the Pi confirmed `CONFIG_ATH9K=m`,
`CONFIG_ATH9K_HTC=m` and `CONFIG_MT76x0U=m` and the corresponding module
files under the running kernel's module directory. This establishes driver
availability, not adapter operation, firmware loading, active monitor or
AirDrop compatibility. A separate USB radio can be independent of wlan0, but
the actual adapter must still be qualified on an isolated setup.

No purchase is recommended on the evidence alone. If evaluating hardware,
prefer a returnable device with a confirmed USB ID and revision and seek a
recent successful receive from the same iOS version. Verify discovery and
complete file receipt under the existing supervised quarantine policy before
claiming support. [OpenDrop](https://github.com/seemoo-lab/opendrop#current-limitationstodos)
documents missing Bluetooth triggering and peer authentication; OWL is archived.
Keep the HTTPS fallback and production network unchanged. No drivers or radio
configuration were changed for this research.

### Modern AirDrop alternatives (2026-12-28)

Direct native reception remains unqualified on this Pi. The target is an
actual picker entry and a complete iOS 18.7.8 file transfer into the verified
canonical archive, not just an AWDL peer or an HTTP listener. The following
are upstream reports, not results reproduced on our equipment:

| Project | Evidence and limitations | Fit |
| --- | --- | --- |
| [opendrop-rs](https://github.com/ayourtch-llm/opendrop-rs) | Rust port of OWL/OpenDrop reports iOS 18 → Linux transfers. Its [protocol notes](https://github.com/ayourtch-llm/opendrop-rs/blob/main/docs/airdrop-protocol.md) identify iOS 18.6.2 and chunked/dvzip differences. Uses ordinary monitor mode with frame transmission; no active-monitor requirement in its design. Reports Atheros carl9170 as known good and Realtek 8822BU data TX failure. Large transfers can stall. | Strongest protocol lead for iOS 18; no proof for 18.7.8, RTL8821AU or this Pi. No BLE wake for an idle phone. |
| [airdropd](https://github.com/alexfrih/airdropd) | Rust receiver built around the same filin/luftlift approach. Claims iOS 18/26/27 support and documents verified Intel AX201 and carl9170, not RTL8821AU. Its link design uses an additional IBSS interface for acknowledgements. | Recent desktop-oriented project; its installer changes network management/firewall/service policy. Review and isolate any future integration; do not run its installer on production. |
| [Owly](https://github.com/t4t5/owly) / [Omdrop](https://github.com/netmojo-systems/omdrop-plugin) | Newer Linux AWDL and AirDrop stack with a JSON interface and per-transfer acceptance. Supports ordinary monitor based modes on some hardware. [RTL8821AU report](https://github.com/t4t5/owly/issues/93) saw peers but no usable data path and a picker timeout. | Worth tracking for integration, not evidence of success on either ALFA. Its hardware table is not a Pi 6.18 qualification. |
| [LilBitDrop upstream PoC](https://github.com/matsuo-koya/LilBitDrop) | Separate project from our local ingestion adapter. Reports iPhone iOS 27.2 picker visibility and 0.1–4 MB photo reception on Pi 4B with AR9170/carl9170. Uses opendrop-rs; exact hardware revisions matter. | Strongest Pi-specific report, but different radio, iOS and file types. Not a verified STL/STEP/3MF solution for this installation. |

The archived OWL launcher requests active monitor, whereas newer stacks can
use ordinary monitor plus other link-layer strategies. This is not proof that
every ordinary-monitor radio can carry AWDL data. The existing Pi's guarded
OWL startup was rejected; the separate Owly report is stronger evidence
against assuming RTL8821AU works, but neither of our adapters has been tested
with these alternatives. No driver, radio, or service was changed.

Source review at opendrop-rs `dccc798`, airdropd `2279801`, Owly `b611c30`
and LilBitDrop `578721d`: the [opendrop-rs upload handler](https://github.com/ayourtch-llm/opendrop-rs/blob/dccc798e244363eb92d35e3c52e9a913188dda91/crates/luftlift-rs/src/handlers.rs)
auto-accepts requests and the [server](https://github.com/ayourtch-llm/opendrop-rs/blob/dccc798e244363eb92d35e3c52e9a913188dda91/crates/luftlift-rs/src/server.rs)
writes received files. It is not a drop-in replacement for our quarantine
boundary. [Owly's JSON contract](https://github.com/t4t5/owly/blob/b611c3024924cf9fa20a048dfeaaafd3ce1e39c2/docs/cli-json.md)
offers per-request decisions and completion events, but its reported RTL
failure still applies. Airdropd documents an optional confirmation mode;
none of these claims establishes our required storage limits, sender identity,
or canonical receipt semantics. Any integration needs a bounded private
quarantine, fail-closed review and the existing archive-only adapter. Do not
enable automatic acceptance or run upstream installers on the Pi.

#### Mac-assisted fallback

Apple documents native AirDrop acceptance and automatic acceptance between
devices on the same Apple Account; some received files land in Downloads
and some may be handled by their originating app. [Apple's guide](https://support.apple.com/en-by/guide/mac-help/mh35868/mac)
and [Folder Actions](https://support.apple.com/en-eg/guide/automator/aut7cac58839/2.10/mac/15.0)
support a Mac gateway design. The local Mac reports macOS 15.7.3; no transfer
or automation was performed. The native picker would show the **Mac**, not
an independently discoverable Neptune receiver. This does not meet direct
native acceptance.

| | Direct Pi | Mac-assisted |
| --- | --- | --- |
| Hardware | Separate qualified radio; existing RTL8821AU unproven. | Existing Mac and its native Wi-Fi/Bluetooth; Mac must be awake and reachable. |
| Reliability / latency | Radio, timing and iOS protocol remain unverified; observed upstream reports are hardware specific. | Apple handles AirDrop; forwarding adds a LAN/SSH hop and needs a logged-in session. Latency has not been measured. |
| Maintenance / security | Privileged radio service and reverse-engineered protocol; isolate from wlan0, require bounded quarantine and explicit review. | User-session agent and scoped SSH/ingestion credential; macOS folder permissions and partial downloads need handling. Do not forward all Downloads. |

For an optional gateway, use an explicitly opted-in intake folder or reviewed
selection, wait for stable completed files, and reuse the existing
`integrations/lilbitdrop/send.py` SSH handoff to the loopback receiver. Require
an API-mode canonical receipt with matching SHA-256 and no printer actions;
retain failures for retry, never delete originals on an unverified receipt.
The existing sender checks hash and `printing` only, so tighten receipt checks
before unattended forwarding. Keep credentials on their respective hosts,
use strict SSH host verification, and avoid processing unrelated Downloads.
No gateway agent has been installed or enabled.

Next: evaluate the modern protocol code and its bounded quarantine interface
without radio activation first. A direct acceptance test still needs an
isolated qualified radio and a supervised iPhone transfer of each requested
format, with canonical receipt and library confirmation. Seek explicit
authorization before any radio activation. Keep the HTTPS Share Sheet path
independent and operational. No hardware purchase is justified by these
reports alone.

### Guarded Rust qualification (2026-12-28)

The candidate uses `filin` from [opendrop-rs](https://github.com/ayourtch-llm/opendrop-rs/tree/dccc798e244363eb92d35e3c52e9a913188dda91)
as an interchangeable AWDL link backend. The existing restricted OpenDrop
receiver remains the HTTPS application endpoint. The upstream Rust `luftlift`
binary was built and tested but is **not** deployed as the receiver: its
default upload handling and listener do not enforce our quarantine and
link-only boundaries. The restricted endpoint now handles bounded chunked
Discover/Ask and framed dvzip uploads as well as the existing CPIO path.
Successful upload means quarantine only. An operator must inspect the file
digest and explicitly approve it before the existing archive queue can
submit it to the authenticated ingestion API. No receiver path slices,
stages or prints.

The [pinned build script](../../deploy/raspberry-pi/airdrop/build-opendrop-rs.sh)
builds from source in an unprivileged Linux ARM64 container using the locked
dependencies and a pinned Rust image. Upstream is GPL-3.0-only; review its
license and corresponding source obligations before distributing binaries.
The isolated ARM64 release build and all 373 upstream tests passed with
rustc 1.100.1. This is a Debian bookworm userspace build, not a runtime
qualification against the Pi kernel. Build artifacts are not committed.

| Adapter | Observed | Still unknown |
| --- | --- | --- |
| TP-Link Archer T2U Plus, `2357:0120` | Connected as wlan1 with rtw88_8821au. Read-only `filin --check` and the project probe advertise monitor mode; active monitor is not advertised. The wlan0 management address and route guard passed. | Data transmission, AWDL peer negotiation, iPhone picker visibility and full file transfer. Monitor advertisement alone does not establish these. |
| ALFA RTL8821AU, `0bda:0811` | Not connected during this qualification; the backend is separately allowlisted. | Independent probe and live interoperability. Do not infer a pass or failure from the TP-Link result. |

The upstream PoC uses AR9170/carl9170; its exact retail hardware revision
has not been established. Neither existing adapter has been shown to fail
the Rust data path in this qualification, so no purchase is recommended.
No driver, firmware, network configuration, production service or printer
was changed. No privileged installation or radio activation was performed.

Backend selection is allowlisted (`owl`, `rust-alfa`, `rust-tplink`).
The Rust system unit is separate from the OWL unit and is not enabled at
boot. The administrator staging tool installs a checksum-pinned binary
and guard without starting a service. Installation, systemd reload and
live activation require separate authorization. The existing five-minute
window and management-route checks still apply. A production activation
also needs a reviewed recovery plan for the dedicated radio: upstream
filin changes its mode and releases it from NetworkManager, and stopping
the process alone does not prove that its previous state was restored.
Validate restoration on the dedicated adapter before accepting live use;
never change wlan0.

Read-only `neptune_native_airdrop.probe` reports adapter identity, advertised
capabilities, the management guard and the count of link-local AWDL neighbor
cache entries when available. Neighbor entries are a diagnostic signal, not
proof of a working peer data path. Receiver status reports bounded
Discover/Ask/upload counters and recent archive and gallery receipt states
without peer names or filenames. These HTTP events do not prove AWDL
discovery; actual radio discovery and iPhone visibility remain unverified.
The local review command (`neptune_native_airdrop.review inspect`, then
`approve --sha256` with the reviewed digest and quarantine ID) queues only
the verified payload. The existing queue drain produces the canonical
receipt; gallery registration is reported independently. Keep the HTTPS
Share Sheet fallback separate and operational.

The final local integration suite passed 447 tests, including an isolated
HTTP receiver, quarantine review and recovery, authenticated archive and
gallery registration test. Ruff checks and formatting passed. The Pi's authenticated
archive-only health and Share Sheet
unauthenticated rejection checks passed without submitting a file.

Live acceptance requires authorization for privileged staging and a
supervised bounded radio window, followed by an actual iPhone transfer
and comparison of the source SHA-256, canonical receipt and gallery
registration. Until then, direct native reception is unverified.
