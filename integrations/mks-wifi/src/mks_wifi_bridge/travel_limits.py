"""Operator verified Y service travel, separate from the printable envelope."""

import json
from datetime import UTC, datetime
from pathlib import Path

PRINT_Y_MAX = 220.0
FACTORY_Y_MAX = 235.0  # Reference only; installed firmware and clearance are unverified.
STANDARD_SERVICE_Y_MAX = 240.0  # Normal UI ceiling, not a verified machine limit.
MAX_CONFIGURABLE_Y = 250.0  # Explicit service override ceiling; not a firmware limit.


class TravelLimitStore:
    def __init__(self, path: Path | None, printer_id: str, machine_revision: str):
        self.path = path
        self.identity = (printer_id.strip(), machine_revision.strip())

    @property
    def available(self) -> bool:
        return bool(self.path and all(self.identity))

    def load(self) -> float:
        if not self.available:
            return PRINT_Y_MAX
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            value = float(data["y_max_mm"])
            if (
                data["identity"] == list(self.identity)
                and data["verified"] is True
                and PRINT_Y_MAX <= value <= MAX_CONFIGURABLE_Y
                and (value <= STANDARD_SERVICE_Y_MAX or data.get("extended_override") is True)
            ):
                return value
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return PRINT_Y_MAX

    def save(self, value: float, *, extended_override: bool = False) -> None:
        if (
            not self.available
            or not PRINT_Y_MAX <= value <= MAX_CONFIGURABLE_Y
            or (value > STANDARD_SERVICE_Y_MAX and not extended_override)
        ):
            raise ValueError("A configured machine and a verified Y service limit are required.")
        data = {
            "identity": list(self.identity),
            "y_max_mm": value,
            "verified": True,
            "extended_override": value > STANDARD_SERVICE_Y_MAX and extended_override,
            "verified_at": datetime.now(UTC).isoformat(),
        }
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        temporary.replace(self.path)
