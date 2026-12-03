"""Immutable-source layer boundaries and per-execution inspection policy."""

import re
from dataclasses import dataclass, field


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
    mixed marker schemes fail closed. Layer numbers exposed to operators are 1-based.
    The final layer ends at EOF, not at an inferred Z position.
    """
    offsets = []
    offset = 0
    scheme = None
    for raw in lines:
        if not isinstance(raw, bytes):
            raise TypeError("Binary G-code lines required for stable byte offsets")
        comment = raw.strip()
        marker = None
        if comment == b";LAYER_CHANGE":
            marker = "orca"
        elif re.fullmatch(rb";LAYER:\s*\d+", comment):
            marker = "cura"
        if marker:
            if scheme and scheme != marker:
                raise ValueError("Mixed layer marker schemes")
            scheme = marker
            offsets.append(offset)
        offset += len(raw)
    if not offsets:
        raise ValueError("Explicit fabrication-layer metadata unavailable")
    return {
        "layer_count": len(offsets),
        "scheme": scheme,
        "after_layer_offsets": offsets[1:] + [offset],
    }
