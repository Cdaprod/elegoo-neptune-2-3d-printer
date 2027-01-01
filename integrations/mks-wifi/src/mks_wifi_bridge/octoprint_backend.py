"""Authenticated OctoPrint adapter for Neptune Observatory.

OctoPrint owns the single native MKS WiFi TCP session. This adapter never
connects directly to the printer. Control operations are explicit and allowlisted.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .printer_console import MAX_LOG_BYTES, parse_serial_log


class OctoPrintError(RuntimeError):
    """Sanitized upstream failure; API keys and full URLs are never reported."""


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


def _field(value: Any, **extra: Any) -> dict[str, Any]:
    if value is None:
        return {"status": "unsupported_or_not_reported", "value": None, **extra}
    return {"status": "available", "value": value, "source": "octoprint_api", **extra}


class OctoPrintBackend:
    """One OctoPrint API origin, server-side secret, bounded API requests."""

    def __init__(self, base_url: str, api_key: str, timeout: float = 3.0) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
            or not api_key.strip()
            or not 0 < timeout <= 30
        ):
            raise ValueError("Invalid OctoPrint URL, API key, or request timeout")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.connection_transport = None
        self.factory_observations = {}
        self.host = parsed.hostname
        self.port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self._opener = build_opener(_NoRedirects())

    def _get_sync(self, endpoint: str) -> dict[str, Any]:
        request = Request(
            self.base_url + endpoint,
            headers={"X-Api-Key": self.api_key, "Accept": "application/json"},
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                if response.status != 200:
                    raise OctoPrintError("OctoPrint returned an unexpected response status")
                raw = response.read(1_048_577)
            if len(raw) > 1_048_576:
                raise OctoPrintError("OctoPrint response exceeds the 1 MiB limit")
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise OctoPrintError("OctoPrint returned an invalid JSON object")
            return payload
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise OctoPrintError("OctoPrint API authentication failed") from None
            raise OctoPrintError(f"OctoPrint API returned HTTP {exc.code}") from None
        except (OSError, URLError, TimeoutError):
            raise OctoPrintError("OctoPrint API is unreachable or timed out") from None
        except (ValueError, UnicodeError):
            raise OctoPrintError("OctoPrint returned malformed JSON") from None

    async def read_local_file(self, filename: str) -> bytes:
        """Read back one named local file without trusting optional listing hashes."""
        from .octoprint_local_import import MAX_IMPORT_BYTES, NAME

        if not NAME.fullmatch(filename) or ".." in filename:
            raise ValueError("Invalid OctoPrint local filename")

        def read() -> bytes:
            request = Request(
                self.base_url + "/downloads/files/local/" + quote(filename, safe=""),
                headers={"X-Api-Key": self.api_key},
                method="GET",
            )
            try:
                with self._opener.open(request, timeout=30) as response:
                    if response.status != 200:
                        raise OctoPrintError("OctoPrint file read returned unexpected status")
                    data = response.read(MAX_IMPORT_BYTES + 1)
                if not data or len(data) > MAX_IMPORT_BYTES:
                    raise OctoPrintError("OctoPrint file read exceeded size limits")
                return data
            except (HTTPError, URLError, OSError, TimeoutError):
                raise OctoPrintError("OctoPrint file read failed") from None

        return await asyncio.to_thread(read)

    def _read_serial_log_sync(self, limit: int) -> dict[str, Any]:
        """Read OctoPrint's *fixed* authenticated log-download path; no printer writes."""
        if isinstance(limit, bool) or not 1 <= limit <= 500:
            raise ValueError("Terminal history limit must be between 1 and 500")
        request = Request(
            self.base_url + "/downloads/logs/serial.log",
            headers={
                "X-Api-Key": self.api_key,
                "Accept": "text/plain",
                # Some OctoPrint deployments support range requests.
                "Range": f"bytes=-{MAX_LOG_BYTES}",
            },
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                if response.status not in {200, 206}:
                    raise OctoPrintError("OctoPrint serial log download returned unexpected status")
                content = response.read(MAX_LOG_BYTES + 1)
            if len(content) > MAX_LOG_BYTES:
                raise OctoPrintError("OctoPrint serial log exceeded the bounded reader")
            return parse_serial_log(
                content,
                limit=limit,
                truncated=(response.status == 206),
            )
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise OctoPrintError(
                    "OctoPrint serial log access denied (administrator permission required)"
                ) from None
            if exc.code == 404:
                raise OctoPrintError(
                    "OctoPrint serial.log unavailable; verify serial logging is enabled"
                ) from None
            raise OctoPrintError(f"OctoPrint serial log returned HTTP {exc.code}") from None
        except (OSError, URLError, TimeoutError):
            raise OctoPrintError("OctoPrint serial log is unreachable or timed out") from None

    async def serial_console(self, limit: int = 200) -> dict[str, Any]:
        """Prefer live OctoPrint hooks over optional, potentially empty serial.log."""
        if isinstance(limit, bool) or not 1 <= limit <= 500:
            raise ValueError("Terminal history limit must be between 1 and 500")
        try:
            response = await asyncio.to_thread(
                self._get_sync, f"/api/plugin/neptune_terminal?limit={limit}"
            )
        except OctoPrintError as exc:
            # Old image without the plugin: retain read-only file compatibility.
            # Do not hide plugin permission/auth errors behind a misleading 0-line log.
            if "HTTP 404" not in str(exc):
                raise
            fallback = await asyncio.to_thread(self._read_serial_log_sync, limit)
            if not fallback["events"]:
                return {
                    **fallback,
                    "status": "unavailable",
                    "note": (
                        "Live terminal bridge not installed yet and OctoPrint "
                        "serial.log has no Send/Recv messages. Deploy the updated "
                        "OctoPrint image after the SD print finishes."
                    ),
                }
            return fallback

        events = response.get("events")
        if (
            response.get("status") != "available"
            or response.get("source") != "octoprint_live_terminal_hook"
            or not isinstance(events, list)
            or len(events) > 500
        ):
            raise OctoPrintError("Neptune live terminal plugin returned an invalid response")
        validated = []
        for item in events[-limit:]:
            if not isinstance(item, dict):
                raise OctoPrintError("Neptune live terminal plugin returned an invalid event")
            direction = item.get("direction")
            message = item.get("text")
            observed_at = item.get("observed_at")
            if (
                direction not in {"send", "recv"}
                or not isinstance(message, str)
                or len(message) > 610
                or not message.startswith("Send: " if direction == "send" else "Recv: ")
                or not isinstance(observed_at, str)
                or len(observed_at) > 64
            ):
                raise OctoPrintError("Neptune live terminal plugin returned an invalid event")
            validated.append(
                {
                    "direction": direction,
                    "text": message,
                    "observed_at": observed_at,
                    "source": "octoprint_live_terminal_hook",
                }
            )
        return {
            "status": "available",
            "source": "octoprint_live_terminal_hook",
            "events": validated,
            "limit": limit,
            "note": (
                "Real OctoPrint printer communications captured since the "
                "Neptune live terminal plugin loaded. No G-code is sent."
            ),
        }

    async def get(self, endpoint: str) -> dict[str, Any]:
        # Endpoints are fixed internal literals, never caller-controlled URLs.
        terminal = re.fullmatch(r"/api/plugin/neptune_terminal\?limit=([1-9][0-9]{0,2})", endpoint)
        if not (terminal and int(terminal.group(1)) <= 500) and endpoint not in {
            "/api/connection",
            "/api/printerprofiles",
            "/api/printer",
            "/api/job",
            "/api/files",
            "/api/files/local",
            "/api/plugin/neptune_sd_read",
        }:
            raise ValueError("Unrecognized read-only OctoPrint endpoint")
        return await asyncio.to_thread(self._get_sync, endpoint)

    async def print_job_history(self, limit: int = 200, offset: int = 0) -> dict[str, Any]:
        """Read-only, bounded PrintJobHistory plugin API, never direct printer I/O."""
        if isinstance(limit, bool) or not 1 <= limit <= 500:
            raise ValueError("History limit must be between 1 and 500")
        if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 10000000:
            raise ValueError("Invalid history offset")
        from urllib.parse import urlencode

        query = urlencode(
            {
                "from": offset,
                "to": offset + limit,
                "sortColumn": "printStartDateTime",
                "sortOrder": "desc",
                "filterName": "all",
                "searchQuery": "",
            }
        )
        payload = await asyncio.to_thread(
            self._get_sync,
            "/plugin/PrintJobHistory/loadPrintJobHistoryByQuery?" + query,
        )
        records = payload.get("allPrintJobs")
        total = payload.get("totalItemCount")
        if not isinstance(records, list) or not isinstance(total, int):
            raise OctoPrintError("PrintJobHistory returned an unexpected response")
        result = []
        for entry in records[:limit]:
            if not isinstance(entry, dict):
                continue
            status = str(entry.get("printStatusResult") or "unknown").lower()
            outcome = {
                "success": "reported_completed",
                "failed": "reported_failed",
                "fail": "reported_failed",
                "cancel": "reported_cancelled",
                "cancelled": "reported_cancelled",
                "canceled": "reported_cancelled",
            }.get(status, "ended_unverified")
            result.append(
                {
                    "id": "octoprint-" + str(entry.get("databaseId", "unknown")),
                    "filename": entry.get("fileName"),
                    "started_at": entry.get("printStartDateTimeFormatted"),
                    "ended_at": entry.get("printEndDateTimeFormatted"),
                    "duration_seconds": entry.get("duration"),
                    "progress": None,
                    "state": status,
                    "outcome": outcome,
                    "outcome_verified": False,
                    "source": "OctoPrint PrintJobHistory plugin",
                    "material": (entry.get("filamentModels") or {})
                    .get("total", {})
                    .get("material"),
                    "filament_weight_g": (entry.get("filamentModels") or {})
                    .get("total", {})
                    .get("usedWeight"),
                }
            )
        return {
            "sessions": result,
            "total": total,
            "returned": len(result),
            "limit": limit,
            "source": "OctoPrint PrintJobHistory plugin",
            "note": (
                "Historical print outcomes reported by the OctoPrint PrintJobHistory "
                "plugin. No physical inspection or independent verification is implied."
            ),
        }

    def _post_sync(self, endpoint: str, command: str) -> dict[str, Any]:
        allowed = {
            ("/api/job", "pause"): {"command": "pause", "action": "pause"},
            ("/api/job", "resume"): {"command": "pause", "action": "resume"},
            ("/api/job", "cancel"): {"command": "cancel"},
            ("/api/printer/printhead", "home_x"): {"command": "home", "axes": ["x"]},
            ("/api/printer/printhead", "home_y"): {"command": "home", "axes": ["y"]},
            ("/api/printer/printhead", "home_z"): {"command": "home", "axes": ["z"]},
        }
        body = allowed.get((endpoint, command))
        if body is None:
            raise ValueError("Unsupported OctoPrint control operation")
        return {**self._post_json_sync(endpoint, body), "operation": command}

    def _post_json_sync(self, endpoint, body):
        request = Request(
            self.base_url + endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "X-Api-Key": self.api_key,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                if response.status not in {200, 201, 202, 204}:
                    raise OctoPrintError("OctoPrint rejected the control request")
            return {"accepted": True, "endpoint": endpoint}
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise OctoPrintError("OctoPrint control authorization failed") from None
            if exc.code in {409, 422}:
                raise OctoPrintError("OctoPrint rejected the current printer state") from None
            raise OctoPrintError(f"OctoPrint control returned HTTP {exc.code}") from None
        except (OSError, URLError, TimeoutError):
            raise OctoPrintError("OctoPrint control request failed or timed out") from None

    async def submit_fixed_command(self, command):
        from .executor import _COMMAND_PATTERN

        if not _COMMAND_PATTERN.fullmatch(command) or command.startswith(
            ("M23", "M24", "M25", "M524")
        ):
            raise ValueError("Not a supported fixed command")
        return await asyncio.to_thread(
            self._post_json_sync, "/api/printer/command", {"command": command}
        )

    async def select_sd_file(self, filename, *, start=False):
        from urllib.parse import quote

        if not filename or filename.startswith((".", "/")) or ".." in filename or "\\" in filename:
            raise ValueError("Invalid printer SD path")
        storage = getattr(self, "_file_api_storage", None)
        if storage is None:
            version = await self.get("/api/version")
            match = re.match(r"^([12])\.", str(version.get("server", "")))
            if match is None:
                raise OctoPrintError("Cannot identify a supported OctoPrint file API version")
            storage = "printer" if match[1] == "2" else "sdcard"
            self._file_api_storage = storage
        return await asyncio.to_thread(
            self._post_json_sync,
            "/api/files/" + storage + "/" + quote(filename, safe=""),
            {"command": "select", "print": start},
        )

    async def select_local_file(self, filename: str) -> dict[str, Any]:
        from urllib.parse import quote

        if not re.fullmatch(r"[a-f0-9]{32}(?:-[a-f0-9]{16})?\.gcode", filename):
            raise ValueError("Only a verified, stage-addressed local G-code may be selected")
        return await asyncio.to_thread(
            self._post_json_sync,
            "/api/files/local/" + quote(filename, safe=""),
            {"command": "select", "print": False},
        )

    async def start_local_file(self, filename: str) -> dict[str, Any]:
        """Explicit operator start; a caller must verify the delivered file and idle printer."""
        from urllib.parse import quote

        if not re.fullmatch(r"[a-f0-9]{32}(?:-[a-f0-9]{16})?\.gcode", filename):
            raise ValueError("Only a verified, stage-addressed local G-code may be started")
        return await asyncio.to_thread(
            self._post_json_sync,
            "/api/files/local/" + quote(filename, safe=""),
            {"command": "select", "print": True},
        )

    async def inspection_status(self) -> dict[str, Any]:
        """Read the bundled host adapter; absence is an unavailable capability."""
        return await self.get("/api/plugin/neptune_layer_inspection")

    async def inspection_command(self, command: str, **fields) -> dict[str, Any]:
        if command not in {
            "arm",
            "schedule",
            "clear",
            "disarm",
            "prepare_pause",
            "invalidate_resume",
        }:
            raise ValueError("Unknown inspection command")
        await asyncio.to_thread(
            self._post_json_sync,
            "/api/plugin/neptune_layer_inspection",
            {"command": command, **fields},
        )
        return await self.inspection_status()

    async def execute_control(self, operation: str) -> dict[str, Any]:
        endpoint = "/api/printer/printhead" if operation.startswith("home_") else "/api/job"
        return await asyncio.to_thread(self._post_sync, endpoint, operation)

    async def read_state(self) -> dict[str, Any]:
        connection = await self.get("/api/connection")
        current = connection.get("current") or {}
        serial_port = str(current.get("port") or "")
        self.connection_transport = (
            "usb"
            if serial_port.startswith(("/dev/ttyUSB", "/dev/ttyACM", "/dev/serial/", "/dev/cu.usb"))
            else "mks_wifi"
        )
        self.factory_observations = {}
        if self.connection_transport == "usb":
            try:
                bridge = await self.get("/api/plugin/neptune_sd_read")
                self.factory_observations = (bridge.get("factory_usb") or {}).get(
                    "observations", {}
                )
            except OctoPrintError:
                pass
        state = str(current.get("state") or "unknown").lower()
        if state in {"closed", "offline", "error", "unknown"}:
            raise OctoPrintError("OctoPrint is reachable but its printer is disconnected")

        printer = await self.get("/api/printer")
        job = await self.get("/api/job")
        state_info = printer.get("state") or {}
        flags = state_info.get("flags") or {}
        if flags.get("printing") is True:
            normalized = "printing"
        elif flags.get("paused") is True or flags.get("pausing") is True:
            normalized = "paused"
        elif flags.get("operational") is True and not flags.get("error"):
            normalized = "idle"
        else:
            normalized = None
        temperatures = printer.get("temperature") or {}
        nozzle = temperatures.get("tool0") or {}
        bed = temperatures.get("bed") or {}
        job_file = (job.get("job") or {}).get("file") or {}
        content_identity = {"status": "unsupported_or_not_reported", "value": None}
        if (
            normalized in {"printing", "paused"}
            and job_file.get("origin") == "local"
            and self.connection_transport == "usb"
        ):
            path = job_file.get("path")
            if (
                isinstance(path, str)
                and path
                and len(path) <= 1024
                and not path.startswith("/")
                and "\\" not in path
                and all(part not in {"", ".", ".."} for part in path.split("/"))
            ):
                try:
                    info = await self.get("/api/files/local/" + quote(path, safe="/"))
                    check = await self.get("/api/job")
                    selected = (check.get("job") or {}).get("file") or {}
                    digest = info.get("hash")
                    if (
                        selected == job_file
                        and info.get("path") == path
                        and all(
                            info.get(key) == job_file[key]
                            for key in ("name", "date", "size")
                            if key in job_file
                        )
                        and isinstance(digest, str)
                        and len(digest) == 40
                        and all(c in "0123456789abcdef" for c in digest.lower())
                    ):
                        content_identity = {
                            "status": "available",
                            "value": {
                                "algorithm": "sha1",
                                "digest": digest.lower(),
                                "origin": "local",
                                "path": path,
                                "source": "octoprint_file_metadata",
                            },
                        }
                except OctoPrintError:
                    pass  # Metadata plugins/endpoints must not invalidate telemetry.
        progress = job.get("progress") or {}
        active = normalized in {"printing", "paused"} if normalized is not None else None
        return {
            "nozzle_temperature": _field(
                nozzle.get("actual"), target_c=nozzle.get("target"), unit="°C"
            ),
            "bed_temperature": _field(bed.get("actual"), target_c=bed.get("target"), unit="°C"),
            "printer_state": {
                "status": "available" if normalized is not None else "unsupported_or_not_reported",
                "value": normalized,
                "raw_value": state_info.get("text") or current.get("state"),
                "source": "octoprint_api",
            },
            "print_active": _field(active) if active is not None else _field(None),
            "firmware_identification": _field(
                self.factory_observations.get("firmware", {}).get("data", {}).get("firmware"),
                source="factory_usb_M115",
            ),
            "connection_transport": self.connection_transport,
            "factory_usb": self.factory_observations,
            "progress_percent": _field(progress.get("completion"), unit="%"),
            "current_file": _field(job_file.get("name")),
            "content_identity": content_identity,
            "file_size_bytes": _field(job_file.get("size")),
            "elapsed_seconds": _field(progress.get("printTime")),
            "remaining_seconds": _field(progress.get("printTimeLeft")),
        }

    def _refresh_sd_sync(self) -> None:
        """Ask OctoPrint to refresh firmware SD files; never open MKS TCP."""
        request = Request(
            self.base_url + "/api/files/sdcard",
            data=b'{"command":"refresh"}',
            headers={
                "X-Api-Key": self.api_key,
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                if response.status not in {200, 202, 204}:
                    raise OctoPrintError("OctoPrint rejected the SD refresh request")
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise OctoPrintError("OctoPrint SD refresh unauthorized") from None
            if exc.code in {404, 409}:
                raise OctoPrintError(
                    "SD refresh unavailable; check printer connection and SD initialization"
                ) from None
            raise OctoPrintError(f"OctoPrint SD refresh returned HTTP {exc.code}") from None
        except (OSError, URLError, TimeoutError):
            raise OctoPrintError("OctoPrint SD refresh is unreachable or timed out") from None

    async def list_files(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        from .factory_usb import catalog_visible, query

        if refresh and self.connection_transport == "usb":
            try:
                result = await query(self, {"operation": "list_long"})
                return result["data"]["entries"]
            except OctoPrintError:
                # The core catalog remains available without the optional bridge.
                pass
        elif refresh:
            await asyncio.to_thread(self._refresh_sd_sync)
        payload = await self.get("/api/files")
        entries: list[dict[str, Any]] = []
        for item in payload.get("files") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            if not isinstance(name, str) or not catalog_visible(name):
                continue
            # Physical SD files only; OctoPrint uploads are a separate origin.
            if item.get("origin") not in {"sdcard", "printer"}:
                continue
            kind = "directory" if item.get("type") == "folder" else "file"
            entries.append(
                {
                    "name": name,
                    "kind": kind,
                    "size_bytes": item.get("size"),
                    "source": "octoprint_sdcard",
                }
            )
        return entries
