<!-- cdaprod:branding:start -->
<p align="center">
  <img src="https://raw.githubusercontent.com/Cdaprod/Cdaprod/main/assets/branding/logo.svg#gh-light-mode-only" alt="Cdaprod/" width="80%">
  <img src="https://raw.githubusercontent.com/Cdaprod/Cdaprod/main/assets/branding/logo-dark.svg#gh-dark-mode-only" alt="Cdaprod/" width="80%">
</p>
<!-- cdaprod:branding:end -->

# Neptune Observatory

**A self-hosted dashboard for monitoring and carefully controlling an Elegoo Neptune 2 over its MKS WiFi module.**

Neptune Observatory brings printer status, temperatures, SD-card listing, motion estimates, command history, and an interactive G-code Digital Twin into one responsive web app. It runs on your own computer with Docker Compose; your printer, credentials, and runtime history stay on your network.

<p align="center">
  <img src="docs/screenshots/overview-desktop.jpg" alt="Neptune Observatory overview dashboard" width="100%">
</p>

<p align="center"><em>Live dashboard screenshot from a running Neptune Observatory instance.</em></p>

## At a glance

- **Live monitoring:** printer state, nozzle and bed temperatures, firmware identifier, connection freshness, and temperature history.
- **Machine controls:** fixed, validated operations for homing, bounded jogging, heaters, fans, extrusion, motors, and supported SD-print actions. Dashboard authentication and an explicit action button are required; normal controls do not require arming or manual checklists.
- **Motion observability:** persisted command and print-session timeline, axis-colored planned feedrate estimates, event markers, and a position page that clearly reports when firmware positions are unavailable.
- **Print-job tracking:** a compact Overview panel connects current MKS-reported file/progress/elapsed values with server-recorded recent print sessions; stale telemetry is explicitly labeled.
- **Digital Twin:** interactive Neptune 2 bed-slinger view and offline G-code simulation. Planned paths and estimated progress are labeled separately from firmware-reported state.
- **SD card:** refresh and browse the printer's root directory and use guarded print lifecycle controls. File downloads are unavailable; wireless upload is off by default and has not been validated on the target firmware.
- **Private by design:** local Docker deployment, persistent Docker volume, no external account or hosted service required.

## Screenshots

These images are captured from the running application, not mockups.

| Overview | Temperatures |
| --- | --- |
| ![Overview](docs/screenshots/overview-desktop.jpg) | ![Temperature monitoring](docs/screenshots/temperatures-desktop.jpg) |

| Machine controls | Motion telemetry |
| --- | --- |
| ![Machine control](docs/screenshots/machine-desktop.jpg) | ![Motion telemetry](docs/screenshots/motion-desktop.jpg) |

| Digital Twin | SD card |
| --- | --- |
| ![Digital Twin](docs/screenshots/twin-desktop.jpg) | ![SD card listing](docs/screenshots/sd-card-desktop.jpg) |

| Mobile overview |
| --- |
| ![Neptune Observatory on a mobile viewport](docs/screenshots/overview-mobile.jpg) |

## Supported setup

| Component | Status |
| --- | --- |
| Elegoo Neptune 2 | Target printer |
| MKS Robin Nano V1.2 / MKS WiFi ESP8266 | Target controller and network module |
| Firmware identity | `TFT28/32` is the identifier reported by the WiFi module; it is not a full Marlin build/version string |
| OrcaSlicer | G-code can be inspected/simulated; Observatory does not alter slicer profiles |
| FreeCAD | Outside this application's runtime; CAD files are not required |

The app's read-only telemetry and root SD listing have been exercised against the target printer. Dashboard `G28 X` has been physically observed to home the X carriage. Other control families are implemented behind runtime checks, but this does not mean every command has been independently verified on every firmware revision. See [feature status](docs/feature-status.md) before enabling controls.

## Root Compose deployment — OctoPrint owns the printer

The root [`compose.yaml`](compose.yaml) uses Docker Compose v2.20+ **`include:`** to load [OctoPrint](integrations/octoprint/compose.yaml) and [Neptune Observatory](integrations/mks-wifi/compose.yaml). Both join the same default Docker network. OctoPrint is the **sole** connection owner of the printer's MKS WiFi **raw TCP port 8080**; Observatory calls `http://octoprint:80` through Docker's service DNS. The root deployment forces `NEPTUNE_PRINTER_BACKEND=octoprint` and disables direct MKS controls.

```mermaid
flowchart LR
  Browser["Browser :8000"] --> Observatory["Neptune Observatory"]
  Observatory -->|"HTTP OctoPrint API :80, X-Api-Key"| OctoPrint["OctoPrint"]
  OctoPrint -->|"Remote Connection plugin: socket://PRINTER:8080"| MKS["MKS WiFi / Neptune 2"]
  OctoPrint --> Store[("OctoPrint volume: history, settings, files")]
  Observatory --> History[("Observatory volume: telemetry, digital twin")]
```

### One-command credential setup with Make

From the repository root, run `make up`. The initializer writes a private `.env` (mode 0600), uses the verified static MKS address `192.168.0.95` unless you override it in the shell or .env, and automatically generates an Observatory login token. It **does not attempt to create or ask you to invent an OctoPrint API key**.

OctoPrint itself generates the application-specific key using its supported Application Keys plugin. `make up` starts OctoPrint first, requests authorization, opens or prints the OctoPrint authorization dialog, then waits while **you approve access in the OctoPrint browser window**. The approved key is verified through the read-only `GET /api/connection` endpoint and written automatically to the private root `.env`. Observatory is started only *after* authorization succeeds. An existing working key is reused; a revoked or invalid key triggers a fresh authorization request. The key and OctoPrint password are never printed or passed as process arguments. You can rerun `make up` safely.

`/elegoo-neptune-2-3d-printer`

```bash
make up                   # OctoPrint startup -> browser approval -> Observatory startup
make check                # Verify a key exists and Compose is valid (no network calls)
make token                # Display Observatory login token locally
make authorize-octoprint  # Explicitly request/revalidate the OctoPrint key
make ps
make logs
```

If OctoPrint asks to grant **Neptune Observatory** access, log in as your existing OctoPrint user and choose **Allow**. This is the only human authorization step; you do not copy/paste any keys. If the browser did not open, visit the local approval URL printed by `make up`. If authorization is denied or interrupted, Observatory remains stopped; rerun `make up` to request a fresh approval. An interactive terminal is only needed if you choose a custom Observatory token phrase instead of accepting the generated random default.

The printer can be powered off during authorization. OctoPrint is the only component that will connect to MKS WiFi TCP port 8080 when you explicitly choose Connect in OctoPrint. Discovery is optional: `OCTOPRINT_MKS_WIFI_HOST=discover make setup` performs an HTTP-only LAN scan; the default static address never scans.

### Configure and deploy from the repository root

The preferred supported deployment is `make up` above. You do not need to copy `.env.example`, manually make an API key, or enter credentials in a terminal. OctoPrint UI is `http://localhost:5001` on the Docker host; Observatory UI is `http://localhost:8000`. You can inspect the services afterward:

`/elegoo-neptune-2-3d-printer`

```bash
docker compose ps
docker compose logs --tail=100 octoprint neptune-observatory
```

**Raw TCP preconfiguration:** The image installs the Remote Connection plugin from its prebuilt wheelhouse and its startup initializer idempotently adds the raw `socket` endpoint to OctoPrint's `/octoprint/config.yaml` without removing existing plugin entries. On a new installation it preselects `REMOTE:socket://<printer>:8080`. Previously selected ports are preserved. `OCTOPRINT_MKS_AUTO_CONNECT=false` by default—connect using OctoPrint after verifying the right printer. Setting it to `true` intentionally enables OctoPrint automatic connection *only when* the preselected port matches this remote. Existing OctoPrint authentication, files and PrintJobHistory data remain in the existing named volume.

### Verify the full path

Use OctoPrint's Connection panel to select `REMOTE:socket://<printer-host>:8080` if not already selected and connect once ready. With a valid API key, Observatory should report `printer_backend: octoprint`, `connection.transport: OctoPrint API`, and fresh temperatures in `/api/printer/status`. A disconnected OctoPrint instance leaves Observatory stale; Observatory will **never fall back to opening a competing MKS socket**. Open **Print History** to switch between the plugin's reported print outcomes and Observatory's own recorded sessions.

Both services now start with plain `docker compose up -d --build`, not a Compose profile. Existing volumes are preserved by normal rebuilds; never run `docker compose down -v` unless intentionally deleting data. USB passthrough remains a separate optional OctoPrint-only deployment, not part of this root raw TCP stack. To run Observatory directly against MKS, first disconnect/stop OctoPrint and use a separate deliberate configuration; do not run simultaneous MKS clients.

## Quick start with Docker Compose

Requirements: Docker Desktop (or Docker Engine) with Compose v2, a computer on the same network as the printer, and the printer's MKS WiFi module reachable at TCP port 8080.

1. Clone this repository and enter the app directory:

   ```sh
   git clone https://github.com/Cdaprod/elegoo-neptune-2-3d-printer.git
   cd elegoo-neptune-2-3d-printer/integrations/mks-wifi
   ```

2. Create a private environment file and generate a local dashboard token:

   ```sh
   cp .env.example .env
   python3 -c 'from pathlib import Path; import secrets; p=Path(".env"); p.write_text(p.read_text().replace("replace-with-a-long-random-token", secrets.token_urlsafe(32)))'
   ```

3. Edit `.env` and set `MKS_WIFI_HOST` to the printer's current hostname or address. Keep the token private.

4. Build and start Observatory:

   ```sh
   docker compose up -d --build
   docker compose ps
   ```

5. Open `http://localhost:8000`. From another device on the same trusted LAN, use `http://<computer-LAN-address>:8000` and enter the token from `.env`.

Compose keeps application history and command records in its named `commissioning-data` volume, and restarts the app unless explicitly stopped. To stop it, run `docker compose stop`; to resume, run `docker compose start`. `docker compose down` preserves the named data volume. For storage backup and recovery, see [storage notes](docs/observatory-storage.md).

## Configuration

All deployment-specific values belong in the ignored `integrations/mks-wifi/.env` file. A safe template is provided at [`integrations/mks-wifi/.env.example`](integrations/mks-wifi/.env.example).

| Setting | Default | Description |
| --- | --- | --- |
| `MKS_WIFI_HOST` | `printer.local` | Printer host/address; required by Compose, set it to the value for your network |
| `MKS_WIFI_PORT` | `8080` | Native MKS TCP interface |
| `MKS_WIFI_TIMEOUT` | `2.5` | Connection timeout, seconds |
| `NEPTUNE_OBSERVATORY_TOKEN` | unset | Required local dashboard credential; generate a unique value |
| `NEPTUNE_POLL_INTERVAL_SECONDS` | `2` | Shared status poll interval |
| `NEPTUNE_MOTION_QUERY_ENABLED` | `false` | Optional explicit one-shot M114 query switch |
| `NEPTUNE_MOTION_POLLING_ENABLED` | `false` | Optional periodic M114 polling; off by default |
| `NEPTUNE_SD_UPLOAD_ENABLED` | `false` | Unverified upload pathway; leave off unless you have reviewed and validated it |

See [configuration and authentication](docs/configuration.md) for the full variable reference, first-run behavior, LAN access, and security guidance.

## What the dashboard can and cannot observe

Observatory combines several data sources, but they are not interchangeable:

| Label | Meaning |
| --- | --- |
| **Firmware-reported** | A value returned by the MKS/firmware telemetry interface, such as temperatures and print state. |
| **Commanded** | An operation requested from Observatory; its command and transport response are recorded. |
| **Estimated / planned** | A position or feedrate derived from G-code and available print progress. It is not a motor measurement. |
| **Operator-observed** | A result explicitly recorded by an operator. It is evidence about that moment, not a live sensor. |
| **Unknown / unavailable** | The installed interface does not currently provide enough evidence for a trustworthy value. |

The current MKS interface has returned only `ok` for M114 in prior testing, so continuous firmware-reported coordinates are unavailable. A TFT-originated movement may not pass through the WiFi socket; unless telemetry exposes a resulting state change, Observatory cannot reconstruct its exact command, distance, or extrusion direction. Temperature-target changes may be inferred when fresh telemetry changes without a matching dashboard action. The Digital Twin never labels a planned toolpath as measured motion.

The MKS WiFi module supports a single native TCP client in the inspected Makerbase implementation. Starting Observatory may displace another host client. It polls through one serialized connection manager and does not create a connection per dashboard panel.

## Architecture

```mermaid
flowchart LR
    Browser[Desktop or phone browser] -->|Authenticated REST and WebSocket| API[FastAPI application]
    API --> Poller[Shared telemetry and history worker]
    API --> Executor[Validated fixed-command executor]
    Poller --> Lock[Serialized MKS transport]
    Executor --> Lock
    Lock -->|TCP 8080| WiFi[MKS WiFi ESP8266]
    WiFi --> Board[Robin Nano and Neptune 2 firmware]
    API --> Store[(Persistent SQLite and command history)]
    Browser --> Twin[Three.js Digital Twin and G-code simulation]
```

Dashboard API reference is available at `/docs` when signed in. Application design and development setup are in [developer architecture](docs/development.md).

## Documentation

- [Install and run](docs/installation.md)
- [Configuration and authentication](docs/configuration.md)
- [Hardware support and compatibility](docs/hardware.md)
- [MKS WiFi protocol](docs/mks-wifi-protocol.md)
- [Machine controls and runtime safety](docs/machine-control-preview.md)
- [Motion telemetry and data confidence](docs/motion-telemetry.md)
- [Digital Twin and G-code interpretation](integrations/mks-wifi/docs/digital-twin-and-console.md)
- [SD-card workflow and limitations](docs/sd-card.md)
- [Storage, persistence, and backups](docs/observatory-storage.md)
- [Troubleshooting and FAQ](docs/troubleshooting.md)
- [Feature status](docs/feature-status.md)
- [Development and tests](docs/development.md)

## Security and safety

- Run this service on a trusted private network only. Do not expose it to the public internet or configure router port forwarding.
- The application uses HTTP on the LAN; the dashboard token is not a substitute for encrypted transport on an untrusted network.
- Sign in and use explicit action buttons. Controls can be manually locked; startup never issues a command.
- Commands come from fixed, validated operations; there is no arbitrary G-code terminal. Temperature, motion, extrusion, busy-state, and freshness checks are enforced by the backend.
- A controller acknowledgment proves only that a response was received. It does not establish physical completion.
- Stay near the printer during control actions and keep access to its physical power switch. Network controls are not an emergency stop.
- Do not enable wireless uploads without validating the exact firmware behavior and file integrity.

## Project status and limitations

This is a community-maintained project for a specific printer/WiFi setup. It is functional for telemetry and offers guarded control paths, but some command families and upload behavior remain firmware-dependent or physically unverified. MKS firmware identifiers may not identify the complete Marlin build. See [feature status](docs/feature-status.md) and [network discovery notes](docs/network-discovery.md) for evidence and caveats.

## Contributing and license

Issues and pull requests are welcome. Include reproduction steps, sanitized logs, and relevant hardware/firmware details; never attach access tokens, WiFi passwords, private IPs, or database files. There is no guaranteed response time. Read [CONTRIBUTING.md](CONTRIBUTING.md) before submitting changes.

Released under the [MIT License](LICENSE).

## Print Bay: declarative CAD-to-print builds

Observatory now includes `/print-bay`: automatically prepared named plates, interactive geometry previews, background native CAD builds, preservation-focused Orca project reconciliation, selective slicing, immutable artifact revisions, checksums, staging, explicit OctoPrint upload and collision-safe SD export. A small Pi agent caches staged artifacts over the authenticated Mac API; it does not need CAD or slicing runtimes. Existing monitoring and Compose services remain in place.

See the [API, manifest, worker and deployment guide](integrations/mks-wifi/docs/print-bay.md), [versioned JSON schema](schemas/manufacturing.schema.json), [display mount manifest](examples/manufacturing/manufacturing.yaml), and [real integration evidence](docs/print-bay-integration.json). The integration used the active native FreeCAD workspace associated with the display-mount project, outside its Git checkout; source content hashes and a native build snapshot identify that input without claiming a CAD commit that does not exist.

![Print Bay with prepared bracket geometry on the Waveshare widescreen layout](docs/print-bay-preview.png)

Build, slice, stage, upload and print remain separate. The feature never starts a physical print. Existing SD contents and firmware were not changed during verification. The current Neptune TFT needs its legacy image encoding; embedded PNG previews and the Waveshare/Observatory 3D interface are independent of that requirement. `.GCO` SD filenames now participate in the existing read-only preview index.

## Commissioned Raspberry Pi touchscreen appliance

On the commissioned Pi, update with:

```sh
cd ~/elegoo-neptune-2-3d-printer
git pull --ff-only origin main
make deploy
```

This preserves the validated `c585943` native fullscreen launcher, existing Docker
volumes, credentials and Chromium profile, and selects the dedicated `/hmi` interface.
The same Observatory serves desktop/mobile clients, an integrated Print Bay with
interactive STL plate previews, and the recovered G-code fabrication gallery.
OctoPrint uploads are available for reconstruction through a read-only volume.
Touch calibration and bounded persistent journald settings are applied idempotently;
no reflash, XML editing, independent frontend or GitHub write token is required.

See [Pi deployment and remaining hardware acceptance](deploy/raspberry-pi/README.md),
[HMI interactions and rendered screenshots](docs/waveshare-hmi.md), and
[fabrication gallery](docs/gcode-fabrication-gallery.md). Physical commands are never
part of UI validation; print submission keeps its existing operator gates.

The HMI also supports a continuous cinematic idle experience after 2½ minutes:
its shared Three.js scene becomes a full-width machine study, and a consumed wake
gesture transitions back to the same panel. See [HMI motion and idle behavior](docs/waveshare-hmi.md#continuous-cinematic-idle-mode).

Native Robin Nano SD retrieval is documented in [docs/native-robin-sd.md](docs/native-robin-sd.md). Stock firmware remains unsupported for byte retrieval; experimental firmware is isolated and never flashed by `make deploy`.

Factory USB observations, exclusive ownership checks and the one-time USB migration
are documented in [Native Robin SD access](docs/native-robin-sd.md). Factory SD file-content retrieval remains unverified; no firmware flashing is part of deployment.

The [model-centric fabrication lifecycle](docs/architecture/fabrication-lifecycle.md)
defines durable artifact identity and the remaining gates for a lifelong print archive.
