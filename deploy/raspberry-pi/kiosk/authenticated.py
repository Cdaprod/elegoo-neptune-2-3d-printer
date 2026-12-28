#!/usr/bin/env python3
"""Launch Chromium directly; authenticate over a private DevTools pipe."""

import json
import os
import select
import signal
import stat
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("NEPTUNE_OBSERVATORY_ROOT", Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(ROOT / "scripts"))
from setup_env import parse_env  # noqa: E402


class DevTools:
    def __init__(self, read_fd, write_fd):
        self.read_fd, self.write_fd = read_fd, write_fd
        self.buffer = b""
        self.sequence = 0

    def receive(self, deadline):
        while b"\0" not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.read_fd], [], [], remaining)[0]:
                raise TimeoutError("Chromium control timed out")
            chunk = os.read(self.read_fd, 65536)
            if not chunk:
                raise EOFError("Chromium control closed")
            self.buffer += chunk
            if len(self.buffer) > 4 * 1024**2:
                raise ValueError("Chromium control message exceeds limit")
        raw, self.buffer = self.buffer.split(b"\0", 1)
        return json.loads(raw)

    def call(self, method, params=None, session=None):
        self.sequence += 1
        request = {"id": self.sequence, "method": method, "params": params or {}}
        if session:
            request["sessionId"] = session
        data = json.dumps(request).encode() + b"\0"
        while data:
            data = data[os.write(self.write_fd, data) :]
        deadline = time.monotonic() + 30
        while True:
            response = self.receive(deadline)
            if response.get("id") == self.sequence:
                if "error" in response:
                    raise RuntimeError("Chromium rejected " + method)
                return response.get("result", {})


def main():
    env = ROOT / ".env"
    info = env.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise SystemExit("Kiosk requires a private .env owned by the desktop user")
    token = parse_env(env.read_text()).get("NEPTUNE_OBSERVATORY_TOKEN", "")
    if not token or token.startswith("replace-with-"):
        raise SystemExit("Observatory credential is missing")
    origin = "http://localhost:8000"
    route = os.environ.get("NEPTUNE_KIOSK_PATH", "/hmi")
    if route not in ("/", "/hmi"):
        raise SystemExit("Unsupported kiosk presentation")
    args = [
        "/usr/bin/chromium",
        "--ozone-platform=wayland",
        "--kiosk",
        "--no-first-run",
        "--no-default-browser-check",
        "--password-store=basic",
        "--disable-pinch",
        "--disable-features=OverscrollHistoryNavigation",
        "--user-data-dir=" + str(Path.home() / ".config/neptune-kiosk"),
        "--remote-debugging-pipe",
    ]
    inspection = os.environ.get("NEPTUNE_KIOSK_INSPECTION_PORT")
    if inspection:
        port = int(inspection)
        if not 1024 <= port <= 65535:
            raise SystemExit("Invalid loopback inspection port")
        args += ["--remote-debugging-address=127.0.0.1", "--remote-debugging-port=" + str(port)]
    args.append("about:blank")
    child_read, parent_write = os.pipe()
    parent_read, child_write = os.pipe()
    actions = [(os.POSIX_SPAWN_DUP2, child_read, 3), (os.POSIX_SPAWN_DUP2, child_write, 4)]
    actions += [
        (os.POSIX_SPAWN_CLOSE, fd)
        for fd in (child_read, parent_write, parent_read, child_write)
        if fd not in (3, 4)
    ]
    pid = os.posix_spawn(args[0], args, os.environ, file_actions=actions)
    os.close(child_read)
    os.close(child_write)
    dev = DevTools(parent_read, parent_write)

    def stop(_signum, _frame):
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        target = dev.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        session = dev.call("Target.attachToTarget", {"targetId": target, "flatten": True})[
            "sessionId"
        ]
        dev.call("Page.enable", session=session)
        cookie = dev.call(
            "Network.setCookie",
            {
                "name": "neptune_observatory_session",
                "value": token,
                "url": origin,
                "httpOnly": True,
                "sameSite": "Strict",
                "path": "/",
            },
            session,
        )
        if not cookie.get("success"):
            raise RuntimeError("Kiosk authentication cookie rejected")
        script = "window.__NEPTUNE_KIOSK__ = true;"
        if os.environ.get("NEPTUNE_UPDATE_UI") == "1":
            script += "\n" + Path(__file__).with_name("update-overlay.js").read_text()
        dev.call("Page.addScriptToEvaluateOnNewDocument", {"source": script}, session)
        nav = dev.call("Page.navigate", {"url": origin + route}, session)
        if nav.get("errorText"):
            raise RuntimeError("Kiosk navigation failed")
        # Close the initial blank tab only after the authenticated tab exists.
        for item in dev.call("Target.getTargets").get("targetInfos", []):
            if (
                item.get("type") == "page"
                and item.get("targetId") != target
                and item.get("url") == "about:blank"
            ):
                dev.call("Target.closeTarget", {"targetId": item["targetId"]})
        print("Authenticated kiosk navigation requested.", flush=True)
        # Keep the private pipe drained without a persistent browser automation driver.
        while True:
            finished, status = os.waitpid(pid, os.WNOHANG)
            if finished:
                return os.waitstatus_to_exitcode(status)
            try:
                dev.receive(time.monotonic() + 5)
            except TimeoutError:
                pass
    finally:
        os.close(parent_read)
        os.close(parent_write)
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        print("Kiosk bootstrap failed; check local service and display.", file=sys.stderr)
        sys.exit(1)
