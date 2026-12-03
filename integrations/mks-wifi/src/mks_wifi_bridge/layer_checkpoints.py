"""Immutable-source layer boundaries and per-execution inspection policy."""

import re
from dataclasses import dataclass, field


class InspectionUnavailable(ValueError):
    """Host execution cannot honor a requested inspection checkpoint."""


@dataclass
class InspectionPolicy:
    enabled: bool = True
    checkpoints: list[int] = field(default_factory=lambda: [1])
    park_toolhead: bool = True
    resume_policy: str = "operator_only"

    def validate(self, layer_count, *, transport, parking_commissioned=False):
        if not self.enabled:
            return
        if transport != "octoprint_host":
            raise ValueError("Deterministic checkpoints require OctoPrint-hosted execution")
        if not layer_count or any(
            type(n) is not int or not 1 <= n <= layer_count for n in self.checkpoints
        ):
            raise ValueError("Checkpoint must reference a parsed fabrication layer")
        if len(set(self.checkpoints)) != len(self.checkpoints):
            raise ValueError("Duplicate checkpoints are not allowed")
        if self.resume_policy != "operator_only":
            raise ValueError("Automatic resume is not supported")
        if self.park_toolhead and not parking_commissioned:
            raise ValueError("Inspection parking requires supervised commissioning")


def layer_boundaries(lines):
    """Return byte offsets immediately before the next explicit fabrication layer.

    Recognize Orca/Prusa and Cura markers, never Z travel or Z-hop. Missing or
    missing marker schemes fail closed. Orca markers take precedence when a
    file also carries Cura comments. Layer numbers exposed to operators are 1-based.
    The final layer ends at EOF, not at an inferred Z position.
    """
    markers = {"orca": [], "cura": []}
    offset = 0
    for raw in lines:
        if not isinstance(raw, bytes):
            raise TypeError("Binary G-code lines required for stable byte offsets")
        comment = raw.strip()
        if comment in {b";LAYER_CHANGE", b"; CHANGE_LAYER"}:
            markers["orca"].append(offset)
        elif re.fullmatch(rb";LAYER:\s*\d+", comment):
            markers["cura"].append(offset)
        offset += len(raw)
    # Real Orca exports can also contain Cura-style comments. Never count both.
    scheme = "orca" if markers["orca"] else "cura"
    offsets = markers[scheme]
    if not offsets:
        raise ValueError("Explicit fabrication-layer metadata unavailable")
    return {
        "layer_count": len(offsets),
        "scheme": scheme,
        "after_layer_offsets": offsets[1:] + [offset],
        "final_boundary": "eof_only_not_safe_for_automatic_parking",
    }


def parse_inspection_request(payload, stage_id):
    """Validate an explicit start choice; never silently ignore inspection.

    The host checkpoint executor is not yet installed, so an enabled policy
    must fail before the stage is reserved or any OctoPrint command is sent.
    Legacy clients retain their existing uninterrupted-start contract.
    """
    if not isinstance(payload, dict) or payload.get("confirmation") != "START " + stage_id:
        raise ValueError("Exact stage start confirmation required")
    if set(payload) == {"confirmation"}:
        return None
    if set(payload) != {"confirmation", "inspection"}:
        raise ValueError("Unexpected print start fields")
    policy = payload["inspection"]
    if not isinstance(policy, dict) or set(policy) != {"enabled", "after_layer"}:
        raise ValueError("Invalid inspection policy")
    if type(policy["enabled"]) is not bool:
        raise ValueError("Inspection enabled must be a boolean")
    if policy["enabled"]:
        if type(policy["after_layer"]) is not int or policy["after_layer"] < 1:
            raise ValueError("Inspection layer must be a positive integer")
        raise InspectionUnavailable(
            "Layer inspection execution is unavailable; no print was started"
        )
    if policy["after_layer"] is not None:
        raise ValueError("Disabled inspection must not include a checkpoint")
    return {"enabled": False, "after_layer": None}


def install(app, read_auth, archive):
    """Read-only preflight, intentionally independent of any printer commands."""
    from fastapi import Depends, HTTPException

    @app.get("/api/fabrication/inspection/capabilities", dependencies=[Depends(read_auth)])
    def capabilities():
        return {
            "schema_version": 1,
            "layer_metadata": True,
            "scheduled_pause": False,
            "automatic_parking": False,
            "motherboard_sd": False,
            "resume_policy": "operator_only",
            "reason": "Host checkpoint adapter and parking commissioning pending",
        }

    @app.get("/api/fabrication/artifacts/{sha}/layers", dependencies=[Depends(read_auth)])
    def metadata(sha: str):
        try:
            with archive.verified(sha).open("rb") as source:
                result = layer_boundaries(source)
            return {
                "schema_version": 1,
                "sha256": sha,
                **result,
                "archive_modified": False,
                "printer_command_sent": False,
            }
        except (ValueError, OSError) as error:
            raise HTTPException(422, str(error)) from error
