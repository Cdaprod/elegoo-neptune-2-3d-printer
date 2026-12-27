#!/usr/bin/env python3
"""Authenticate the local kiosk without keyboard input or exposing token in argv."""

import os
import stat
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(os.environ.get("NEPTUNE_OBSERVATORY_ROOT", Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(ROOT / "scripts"))
from setup_env import parse_env  # noqa: E402


def main():
    env = ROOT / ".env"
    info = env.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise SystemExit("Kiosk requires a private .env owned by the desktop user")
    token = parse_env(env.read_text()).get("NEPTUNE_OBSERVATORY_TOKEN", "")
    if not token or token.startswith("replace-with-"):
        raise SystemExit("Run make setup first")
    origin = "http://localhost:8000"
    route = os.environ.get("NEPTUNE_KIOSK_PATH", "/hmi")
    if route not in ("/", "/hmi"):
        raise SystemExit("Unsupported kiosk presentation")
    url = origin + route
    expected = url.rstrip("/")
    inspection = os.environ.get("NEPTUNE_KIOSK_INSPECTION_PORT")
    inspection_args = []
    if inspection:
        port = int(inspection)
        if not 1024 <= port <= 65535:
            raise SystemExit("Invalid loopback inspection port")
        inspection_args = [
            "--remote-debugging-address=127.0.0.1",
            f"--remote-debugging-port={port}",
        ]
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(Path.home() / ".config/neptune-kiosk"),
            executable_path="/usr/bin/chromium",
            headless=False,
            no_viewport=True,
            chromium_sandbox=True,
            ignore_default_args=["--enable-automation"],
            args=[
                "--ozone-platform=wayland",
                "--kiosk",
                "--no-first-run",
                "--no-default-browser-check",
                "--password-store=basic",
                "--disable-pinch",
                "--disable-features=OverscrollHistoryNavigation",
                *inspection_args,
            ],
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.add_init_script("window.__NEPTUNE_KIOSK__ = true")
            if os.environ.get("NEPTUNE_UPDATE_UI") == "1":
                page.add_init_script("""window.addEventListener('DOMContentLoaded', () => {
                  if (location.origin !== 'http://localhost:8000') return;
                  const link = document.createElement('a');
                  link.href = 'http://localhost:18766/';
                  link.textContent = 'Updates';
                  link.setAttribute('aria-label', 'Review Observatory update');
                  link.style.cssText = [
                    'position:fixed;top:8px;right:125px;z-index:9999;',
                    'background:#193247;color:#bce6ff;border:1px solid #456b83;',
                    'border-radius:8px;padding:9px 14px;font:600 15px system-ui;',
                    'text-decoration:none'
                  ].join('');
                  document.body.appendChild(link);
                })""")
            page.goto(url, wait_until="domcontentloaded")
            if page.url.rstrip("/") != expected:
                raise RuntimeError("Unexpected kiosk navigation")
            field = page.get_by_label(
                "Observatory access token" if route == "/hmi" else "Access token", exact=True
            )
            button = page.get_by_role(
                "button", name="Connect" if route == "/hmi" else "Connect dashboard", exact=True
            )
            # Existing authenticated sessions may not display the dialog.
            try:
                field.wait_for(state="visible", timeout=10000)
            except Exception:
                print("No access dialog detected; verify dashboard on display.", flush=True)
            else:
                if page.url.rstrip("/") != expected:
                    raise RuntimeError("Unexpected kiosk origin")
                field.fill(token)
                button.click()
                field.wait_for(state="hidden", timeout=15000)
                print("Kiosk access dialog dismissed.", flush=True)
            # Enforce native fullscreen after authentication.
            cdp = context.new_cdp_session(page)
            cdp.send("Emulation.setPageScaleFactor", {"pageScaleFactor": 1})
            window = cdp.send("Browser.getWindowForTarget")

            cdp.send(
                "Browser.setWindowBounds",
                {
                    "windowId": window["windowId"],
                    "bounds": {"windowState": "fullscreen"},
                },
            )

            print("Native fullscreen requested.", flush=True)

            print(
                "Display geometry:",
                page.evaluate("""() => ({
                    width: window.innerWidth,
                    height: window.innerHeight,
                    screenWidth: screen.width,
                    screenHeight: screen.height
                })"""),
                flush=True,
            )

            if os.environ.get("NEPTUNE_UPDATE_UI") == "1":
                try:
                    import json

                    # Reuse the same authenticated kiosk credential as Observatory.
                    # Cookies are scoped to localhost; the supervisor also checks
                    # the exact Host and Origin on its own loopback listener.
                    context.add_cookies(
                        [
                            {
                                "name": "neptune_observatory_session",
                                "value": token,
                                "url": origin,
                                "httpOnly": True,
                                "sameSite": "Strict",
                            }
                        ]
                    )
                    plan = json.loads(
                        (Path.home() / ".local/state/neptune-update/plan.json").read_text()
                    )
                    if plan.get("status") in (
                        "ready",
                        "deferred",
                        "deploying",
                        "interrupted",
                        "failed",
                    ):
                        page.goto("http://localhost:18766/", wait_until="domcontentloaded")
                except Exception:
                    print("Update view unavailable; Observatory remains accessible.", flush=True)

            while not page.is_closed():
                time.sleep(1)
        finally:
            context.close()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Browser automation exceptions may include sensitive input values.
        print("Kiosk bootstrap failed; check local service and display.", file=sys.stderr)
        sys.exit(1)
