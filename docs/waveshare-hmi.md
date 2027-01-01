# Waveshare 7.9-inch Neptune HMI

The existing Observatory serves `/` for desktop/mobile and `/hmi` for the actual
1280×400 Waveshare viewport. Both use one backend, authentication cookie, telemetry,
file management and guarded machine-control implementation.

Deploy the commissioned Pi with `git pull --ff-only origin main && make deploy`.
See [appliance deployment](../deploy/raspberry-pi/README.md) for hardware settings,
credentials, systemd lifecycle and physical acceptance limits. The validated
`c585943` fullscreen sequence is retained; no independent Chromium launch is needed.
The profile explicitly selects `/hmi` using the existing persistent browser profile.

## Interaction

Persistent status remains above horizontal Overview / Print Bay / Fabrication
gallery / Observations / Controls navigation. Swipe on noninteractive panel space
changes views. Swipe inside a carousel scrolls its models. Orbit/pinch gestures are
captured by the 3D canvas and do not navigate the HMI. Vertical scrolling is confined
to deliberate content panels; the 1280×400 document itself does not scroll vertically.

Print Bay reuses `/print-bay?presentation=hmi` in a same-origin frame to preserve
its existing implementation and authentication. Exported STL plate models are
interactive. Automatic preparation happens before **Ready to send**; stale or invalid
artifacts are not deliverable. Upload and SD export remain explicit operations.
The desktop Print Bay keeps recovery/history controls. The Controls panel now embeds the existing Observatory machine, motion, files, history and console views with their original Operator Mode, readiness and confirmation handlers. The gallery inspector’s **Manage files & print** action opens the same file controls without selecting or starting a job.

The fabrication gallery reconstructs deposited filament from locally available
G-code, with a shaded geometry preview and a bundled Three.js orbit inspector.
The root stack reads existing OctoPrint uploads through a read-only volume; no manual
extra port or frontend service is needed. See [gallery details](gcode-fabrication-gallery.md).

## Operations with OctoPrint USB ownership

`NEPTUNE_OCTOPRINT_CONTROLS_ENABLED=true` enables the existing fixed motor controls,
macros and guided workflows through OctoPrint. Keep
`NEPTUNE_CONTROL_EXECUTION_ENABLED=false` in the OctoPrint Compose profile: that
switch controls the direct MKS transport, which remains unused. Authenticated action
buttons are available when configured; there is no mandatory arming step or manual
attendance, travel-path, gantry or first-layer checklist. Startup never dispatches
a command. Lock/unlock is optional. Fixed actions run from their named button;
parameterized actions and SD prints run after the parameter/file form is submitted.
Preview is a separate optional action.

Freshness, printer state, command allowlists, temperature limits, extrusion limits,
known home references, bounded jogging and serialized transport remain automatic.
OctoPrint queue acceptance is not firmware acknowledgment or physical completion.
Normal home/jog positions are explicitly queued/planned estimates, not measurements;
normal controls do not wait for manual observation. Motor release invalidates home
references. Optional commissioning observations remain separate.

Motion remembers the selected increment and feedrate on the kiosk. Tap the
feedrate value to edit it with the touchscreen number pad; Apply only changes
the setting. XY permits 25, 50 and 100 mm increments and up to 1200 mm/min.
Z remains limited to 10 mm and 120 mm/min; its buttons are disabled when the
selected values exceed those limits. Home references and software travel
boundaries still apply. The feedrate is a requested speed, not measured speed.
When a jog would cross a software boundary, the gateway shortens it to the
remaining estimated travel. At the boundary it sends no movement. The limit
uses the tracked position estimate; it does not verify physical endstop contact.

The default Y motion limit is 220 mm. The archived factory configuration lists
235 mm of Y travel, which is not proof of the installed firmware limit or
clearance. Under Motion → Y limit in the fixed workspace bar, an
operator may save a verified limit between 220 and 240 mm. Enable the explicit
service override in the limit dialog to select up to 260 mm. Values above 235 mm
exceed the factory reference; neither ceiling is a verified travel limit.
Confirm both the installed firmware limit and clear physical travel, including the brush and
clips, before saving an extended limit. Saving sends no printer command.
The override changes Observatory's jog boundary only. Firmware endstops remain
in force and may stop motion earlier; this setting does not extend firmware travel.
The limit is bound to the configured printer ID and machine revision; changing
either resets it to 220 mm. Update the machine revision and reverify after
changes to firmware or mechanics. The printable area remains 220 mm.

The fixed Motion workspace bar displays the saved Y motion limit in both Jog
controls and Brush setup. Select the limit to review the setting; the extension requires
separate firmware and clearance confirmations. The brush card's limit is not
the brush position. Jog settings opens a separate sheet. Brush setup has
Capture points, Settings & save, and Review & test stages; the stage selector
stays visible while the content scrolls. Telemetry opens the chart lane.
If a new display revision is available, the header offers Display update ·
Reload. Save any unfinished forms before reloading the display.

Calibration files must already be sliced in OrcaSlicer. Choosing an SD file does not
inspect its contents or stop an ordinary file after one layer. No calibration file
is generated or sliced by this workflow.
Local archived G-code continues through gallery/Print Bay delivery independently.
SD start uses the exact file's atomic select-and-print request, never an unbound
"start current job" call. File API origins are negotiated from OctoPrint version:
`sdcard` for 1.x and `printer` for the installed 2.0.2.

## Landscape Operations workspace

Controls replaces the primary bottom menu in place with Main menu, Machine,
Macros, Calibration, Motion, Print history, SD card and Console. Main menu restores
the normal navigation. There is no stacked desktop sidebar/navigation in the iframe.
Navigation messages are restricted to the same-origin parent and known view names.

Machine and Macros use two rows of compact action tiles with a separate optional
Preview button and a small state badge. Calibration instructions open separately.
Motion separates jog controls, telemetry and brush setup; history uses horizontal records. SD
files and Console have bounded data panes, with controls remaining on screen.
Long log text and file lists scroll inside their panes, not through the entire HMI.

Command sequences, responses, estimates and errors belong in Console action
history, not action tiles. New results update the tile's small badge without
resizing it. Existing server history is loaded when Console opens. Normal desktop
presentation and the direct, checklist-free action handlers remain unchanged.

## Touchscreen recovery

The dedicated kiosk launcher disables browser pinch zoom and restores page scale
on startup; ordinary browser profiles keep their normal zoom behavior. The model
canvas owns orbit and two-finger zoom/pan. Zoom is bounded to 0.5–8 and panning to
twice the model span. **Reset view** restores the fitted isometric camera;
**Exit model** remains outside the WebGL surface and clears abandoned idle input
state. The sidebar Close button and Escape remain available too.

For diagnosis, inspect `window.neptuneInspection` (viewport scale/dimensions,
active HMI/idle mode, camera position, target, zoom and pan limit). The original
reported lockup was not captured before recovery, so browser zoom is a hypothesis,
not an established root cause. Recovery restarted only the user kiosk service:
`systemctl --user restart neptune-kiosk.service`; OctoPrint was unchanged.

## Validation

```sh
cd integrations/mks-wifi
uv sync --locked --extra dev --extra web
uv run pytest -q
cd ../..
python3 scripts/test_appliance_config.py -q
python3 scripts/hmi_browser_fixture.py
# Start an isolated Observatory on port 8000 with printer controls disabled,
# NEPTUNE_GCODE_SOURCE_DIR=/tmp/neptune-hmi-browser, and writable cache paths.
node scripts/test-hmi-navigation.cjs
node scripts/test-hmi-3d-gallery.cjs
HMI_SCREENSHOT_DIR=docs/screenshots node scripts/test-appliance-hmi.cjs
```

These rendered screenshots use synthetic fixtures and unavailable printer telemetry:

![Print Bay at 1280×400](screenshots/hmi-print-bay-1280x400.png)
![Fabrication gallery at 1280×400](screenshots/hmi-gallery-1280x400.png)

CI also verifies shared authentication, desktop/mobile parity, isolated touch/orbit
interaction, and absence of automatic printer writes. Physical Pi GPU performance
and reboot acceptance remain to be checked on the commissioned appliance.

## Shared Observatory presentation

Desktop Observatory, HMI and Print Bay load `observatory_theme.css` for the same
tokens and card surface. The HMI retains its bounded layout and horizontal touch
navigation, using the Observatory logo, gradients, borders, shadows and typography.
The decorative background reuses `makeMachine` from the existing digital twin: a
slow close-up orbit around an illustrative focal point, tinted and blurred behind
translucent cards. It is not telemetry or a commanded machine pose. Rendering is
capped at 20 fps / pixel ratio 1, pauses when hidden, becomes static with reduced
motion preferences, and falls back to the gradient if WebGL is unavailable.

The overview explicitly distinguishes **SD status unverified** from OctoPrint host
idle. Missing progress hides the progress bar instead of implying a zero-percent
job. Read-only monitoring remains usable while operation gates are disabled.

![Updated Observatory HMI overview](screenshots/hmi-overview-1280x400.png)

## Continuous cinematic idle mode

After **150 seconds (2½ minutes)** without interaction, the existing HMI recedes
through a depth/focus transition while its existing Three.js renderer becomes a
full-width cinematic machine study. The same canvas and scene stay alive. A smooth
closed camera path moves between structural, build-surface and toolhead viewpoints,
with rim lighting, a fine ground grid, fog and a bounded particle field. The fixed
illustrative machine pose is not reported or commanded printer motion. The compact
telemetry caption retains the latest observed connection and temperature readings.

Touch, mouse, wheel or keyboard interaction triggers a coordinated return to the
same panel. The first wake gesture is consumed; long touches and held keys remain
captured until release, so the gesture cannot activate a control underneath. Focus
is restored without scrolling. There are no printer requests in the idle controller.
A newly lost connection or reported fault interrupts the cinematic view as well.

Activity inside Print Bay and the shared operations iframe resets the same timer.
Open authentication/confirmation/model dialogs, focused form controls and held input
suppress idle entry. New dialogs interrupt an existing cinematic presentation.
Reduced-motion preference uses a static camera and immediate visual state changes;
WebGL failure retains the gradient/HUD fallback. Rendering remains capped at 20 fps
and pixel ratio 1, with hidden-document rendering paused. No launcher, hardware,
authentication or physical-operation gates change.

Panel navigation now uses directional arrival/departure animations and responsive
navigation feedback. Reduced-motion preference disables these animations.

![Actual 1280×400 cinematic render with unavailable test telemetry](screenshots/hmi-cinematic-1280x400.png)

`node scripts/test-hmi-cinematic.cjs` uses Playwright's accelerated clock to verify
idle timing, activity inside iframes, the continuous renderer, consumed touch/key
wake, held gestures, dialog suppression, status interruption and reduced motion.
The existing browser regressions continue to check navigation, desktop/mobile,
shared authentication, overflow and absence of automatic printer writes. CI publishes
the cinematic screenshot alongside the existing HMI preview artifacts. Physical
Pi GPU performance and real touch wake remain on-device acceptance checks.

Native Robin Nano SD retrieval is documented in [the native SD integration guide](native-robin-sd.md). Stock firmware remains unsupported for byte retrieval; experimental firmware is isolated and never flashed by `make deploy`.

## Authoritative Print Bay component and state contract (#63, #65)

The HMI owns top-level navigation and Gallery inspection; the same-origin
`#print-bay-frame` owns the manufacturing workspace. The authoritative DOM
hierarchy in `static/print_bay.html` is:

- `body.hmi > main`: workspace navigation (`#bay-mode-switch`), incoming
  queue (`#archive-stage-panel`), archive candidates (`#candidate-panel`),
  and existing CAD preparation panels.
- `#archive-stage-panel > .incoming-head`: queue cards, pagination and
  queue refresh status; sibling `#incoming-selection` owns selected submission.
- `#incoming-selection`: `.incoming-preview` (exact executable thumbnail),
  `.incoming-review` (identity, provenance and actions), and
  `#incoming-review-flow` (dedicated operator preflight).
- `#incoming-review-flow`: scrollable `.review-content` containing heading,
  inspection controls, four readiness checks and monitoring message;
  `.review-footer` owns Back, readiness status and explicit start.
- `dialog.project-plate-dialog`: independent top-layer build-plate viewer
  managed by `fabrication_plate_viewer.js`; not a queue or archive grid child.
  Closing it does not resolve a preparation or change archive filtering.

| DOM attribute | Contract |
| --- | --- |
| `body[data-workspace]` | `incoming`, `archive`, or `cad`; review blocks background navigation. |
| `body[data-rendering]` | `active` or `suspended` from parent presentation messages. |
| `#incoming-selection[data-step]` | `selection` or `review`; review hides queue, workspace switch and selection panes, occupying the full workspace. |
| `[data-stage-id]`, `aria-pressed` | Queue identity and selected state; pagination does not redefine executable identity. |
| `[data-review-check]` | `plate`, `filament`, `settings`, `supervision`; all four required for start. |
| `#review-inspection-status[data-state]` | `loading`, `failed`, `ready`, `unavailable`; retry is read-only. |
| `[data-tone]` on review status | Presentation only; never execution authorization. |
| `hidden`, `disabled` | Visibility and interaction state; server-side authorization remains mandatory. |

At 1280×400 the readiness checks form one horizontal four-column region.
Below 650px the region may wrap to two columns. Review is not an overlay
on the executable preview; the build-plate dialog is a separate modal.

### Workflow state and safety

Gallery Send to Print Bay persists a package-only intent. Repeated requests
for the same package deduplicate while pending. Incoming Review & Print
opens the independent plate selector for a package intent; dismissal is
read-only. Applying a plate resolves the intent atomically to one eligible
executable stage. The client waits for the exact stage ID, executable SHA-256,
package SHA-256 and plate ID in the queue before opening review. It must
not silently select another job while awaiting that identity.

`print_bay.js` owns review session state (selection, review, monitoring),
queue refresh generations, diagnostic generations and submission locks.
Transient queue failures preserve the visible context but inhibit execution.
Diagnostics are bounded to ten seconds; failed reads can be retried without
discarding the review. Stale responses cannot authorize a different review.
Start requires current queue health, eligible stage, delivery availability,
enabled controls, four physical confirmations, valid inspection configuration
when requested, and a separate explicit physical-start confirmation.
Delivery must not select or start a print. Monitoring indicates acceptance
of the start request, not proof of physical motion.

Browser coverage lives in `scripts/test-hmi-orca-workflow.cjs`; archive
transaction coverage lives in `tests/test_fabrication_archive.py` under
`integrations/mks-wifi`. Simulated requests and layout assertions do not
constitute physical-device acceptance. Depth theming is outside this contract.
