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
