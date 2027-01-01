"""Shared delivery and execution orchestration. OctoPrint remains the sole controller."""

import asyncio
import hmac
import os
from urllib.parse import urlsplit

from fastapi import HTTPException


def direct_authorized(request):
    """A separately provisioned, revocable credential; never accept ingestion authority."""
    token = os.getenv("NEPTUNE_ORCA_PRINT_TOKEN", "")
    if os.getenv("NEPTUNE_ORCA_PRINT_ENABLED", "false").lower() != "true" or not token:
        return False
    others = (
        os.getenv("NEPTUNE_INGESTION_TOKEN", ""),
        getattr(request.app.state, "auth_token", "") or "",
        os.getenv("OCTOPRINT_API_KEY", ""),
    )
    if any(other and hmac.compare_digest(token.encode(), other.encode()) for other in others):
        raise HTTPException(503, "Orca print credential must be separate from other credentials")
    supplied = request.headers.get("x-api-key", "")
    if not supplied or not hmac.compare_digest(token.encode(), supplied.encode()):
        return False
    origin = request.headers.get("origin")
    if origin:
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in {"http", "https"}
            or parsed.netloc.lower() != request.headers.get("host", "").lower()
        ):
            raise HTTPException(403, "Request origin is not allowed")
    return True


def print_telemetry_blocker(snapshot):
    if snapshot.get("stale") or not snapshot.get("connection", {}).get("connected"):
        return "Printer telemetry is disconnected or stale"
    age = snapshot.get("data_age_seconds")
    if age is None or age > 5:
        return "Printer telemetry is too old"
    telemetry = snapshot.get("telemetry") or {}
    external = telemetry.get("external_sd") or {}
    if (
        (telemetry.get("printer_state") or {}).get("value") != "idle"
        or (telemetry.get("print_active") or {}).get("value") is True
        or external.get("state") in {"printing", "paused"}
    ):
        return "Printer is not idle"
    return None


class PrintExecutionService:
    def __init__(self, deliver, start):
        self.deliver = deliver
        self.start = start
        self.direct_lock = asyncio.Lock()

    async def execute(self, stage, authorize, *, select_only=False):
        # Serialize native requests through delivery and dispatch. The shared stage
        # transitions and printer locks also protect against concurrent HMI actions.
        async with self.direct_lock:
            if not authorize():
                raise HTTPException(403, "Direct Orca printing is not authorized")
            status = stage["status"]
            if status == "staged_requires_compatibility_confirmation":
                result = await self.deliver(stage["id"], require_declared=True)
                if result.get("sha256") != stage["sha256"]:
                    raise HTTPException(409, "Delivered executable identity mismatch")
            elif status != "delivered_octoprint_local":
                raise HTTPException(
                    409,
                    "Submission already started or has an uncertain outcome; "
                    "inspect OctoPrint before creating another attempt",
                )
            if not authorize():
                raise HTTPException(403, "Direct Orca printing authorization was revoked")
            # Keep a dispatched request alive through a client disconnect. The
            # underlying stage is reserved durably before the physical command.
            task = asyncio.create_task(
                self.start(
                    stage["id"],
                    {"enabled": False, "after_layer": None},
                    select_only=select_only,
                    require_declared=True,
                    authorize=authorize,
                )
            )
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
