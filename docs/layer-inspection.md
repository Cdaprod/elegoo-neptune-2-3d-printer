# Native layer inspection — implementation checkpoint

Branch: feat/layer-inspection, based on PR #57's workspace branch.

Implemented: explicit Orca/Prusa and Cura fabrication-layer boundary indexing,
1-based completed-layer policy, default checkpoint 1, and fail-closed transport,
layer-range, duplicate, operator-resume and parking-commissioning validation.
Original G-code is never rewritten. This module is not connected to execution.

Remaining: persist policies/events against execution sessions; integrate Print Bay
checkbox/preflight and shared Pause/Resume menu; implement an OctoPrint host-side
boundary barrier with queue-drain and state capture; bounded commissioned parking,
thermal standby and full state restoration; disconnect/restart recovery; mocked
protocol and HMI regression coverage; supervised hardware commissioning.
Do not expose the checkbox as operational or enable physical parking yet.

PauseManagement provides layer/height pause injection, but does not by itself
establish this application's custody/session identity, commissioned parking or
state restoration requirements. Prefer native OctoPrint host mechanisms and
existing Pause/Resume APIs; do not add a competing serial connection.

References:
- https://github.com/jneilliii/OctoPrint-PauseManagement
- https://docs.octoprint.org/en/main/plugins/hooks.html
- https://docs.octoprint.org/en/main/features/gcode_scripts.html

Validation so far: two isolated policy/index tests; no hardware commands,
production deployment, or claim of deterministic host interception.

## Read-only preflight patch

`GET /api/fabrication/inspection/capabilities` reports the current implementation
truthfully: metadata available, automatic pause/parking and motherboard SD false.
`GET /api/fabrication/artifacts/{sha}/layers` verifies the canonical original and
returns completed-layer byte boundaries without changing it or using the printer.
Both endpoints use existing application authentication.

Actual archived V010 GUI G-code contains both Cura and Orca markers. Orca markers
now take precedence; validation found 366 layers, matching the earlier slicer
report. Z hops are ignored. EOF is explicitly marked unsafe for automatic final-
layer parking: shutdown G-code may already have run before EOF.

Three focused tests and lint pass. The actual Pi was reachable, with Observatory
and OctoPrint healthy. No production services or printer operations were changed.
Execution adapter, policy persistence, HMI integration and supervised parking
commissioning remain outstanding; no operational checkbox has been exposed.
