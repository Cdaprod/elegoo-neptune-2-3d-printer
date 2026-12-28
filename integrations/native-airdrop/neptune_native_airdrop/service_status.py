"""Read systemd state and classify bounded, invocation scoped startup evidence."""

import re
import subprocess
import time

UNIT = "neptune-awdl.service"
PROPERTIES = "LoadState,ActiveState,SubState,Result,ExecMainStatus,InvocationID"


class TransportFailure(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class TransportPending(ValueError):
    """The service is running but its transport is not ready yet."""


def service_report(unit=UNIT):
    try:
        result = subprocess.run(
            ["systemctl", "show", unit, "--property=" + PROPERTIES],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise TransportFailure(
            "status_unavailable", "Cannot read guarded service status"
        ) from error
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    state = fields.get("ActiveState", "unknown")
    report = {
        "load": fields.get("LoadState", "unknown"),
        "state": state,
        "substate": fields.get("SubState", "unknown"),
        "result": fields.get("Result", "unknown"),
        "exit_status": fields.get("ExecMainStatus", "unknown"),
        "code": "not_ready",
    }
    if report["load"] != "loaded":
        report["code"] = "unit_unavailable"
    elif state == "active" and report["substate"] == "running":
        report["code"] = "service_running"
    elif state == "activating":
        report["code"] = "starting"
    elif state == "failed" or report["result"] not in ("success", "unknown"):
        report["code"] = "service_failed"
        invocation = fields.get("InvocationID", "")
        if re.fullmatch(r"[0-9a-f]{32}", invocation):
            try:
                journal = subprocess.run(
                    [
                        "journalctl",
                        "-b",
                        "--no-pager",
                        "-o",
                        "cat",
                        "-n",
                        "80",
                        "_SYSTEMD_INVOCATION_ID=" + invocation,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                if journal.returncode == 0:
                    if (
                        "Could not put device in monitor mode" in journal.stdout
                        and "Operation not supported" in journal.stdout
                    ):
                        report["code"] = "radio_operation_unsupported"
                    elif "could not initialize core" in journal.stdout:
                        report["code"] = "owl_initialization_failed"
            except (OSError, subprocess.SubprocessError):
                pass  # No journal access is not evidence of a particular cause.
    return report


def failure(report):
    messages = {
        "unit_unavailable": "Guarded AWDL system unit is not installed or loaded",
        "radio_operation_unsupported": (
            "Kernel rejected OWL's active monitor mode: operation not supported"
        ),
        "owl_initialization_failed": "OWL failed to initialize; inspect the guarded unit journal",
        "service_failed": "Guarded AWDL service failed; inspect its journal",
        "not_ready": "Guarded AWDL service is not running",
    }
    code = report["code"]
    return TransportFailure(
        code,
        f"{messages.get(code, 'Guarded AWDL service is not ready')} "
        f"(state={report['state']}, result={report['result']}, "
        f"exit={report['exit_status']})",
    )


def require_active(unit=UNIT):
    report = service_report() if unit == UNIT else service_report(unit)
    if report["code"] == "starting":
        raise TransportPending("Guarded AWDL service is starting")
    if report["code"] != "service_running":
        raise failure(report)


def wait_ready(check, timeout=30):
    deadline = time.monotonic() + timeout
    while True:
        try:
            check()
            return
        except TransportPending as pending:
            if time.monotonic() >= deadline:
                raise TransportFailure(
                    "readiness_timeout", f"Readiness timed out: {pending}"
                ) from pending
            time.sleep(0.5)
