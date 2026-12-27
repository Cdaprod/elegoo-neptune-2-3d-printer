"""Exercise dashboard recovery on an isolated tmux server with fake log commands."""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path


@unittest.skipUnless(shutil.which("tmux"), "tmux is required")
class OperationsRecoveryTest(unittest.TestCase):
    def test_missing_session_and_pane_recover(self):
        tmux = shutil.which("tmux")
        socket = "neptune-test-" + uuid.uuid4().hex
        script = Path(__file__).with_name("neptune-ops").resolve()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wrapper = root / "tmux"
            wrapper.write_text(f'#!/bin/sh\nexec "{tmux}" -L "{socket}" "$@"\n')
            wrapper.chmod(0o755)
            for name in ("docker", "journalctl"):
                cmd = root / name
                cmd.write_text("#!/bin/sh\nsleep 30\n")
                cmd.chmod(0o755)
            env = {**os.environ, "PATH": tmp + os.pathsep + os.environ["PATH"],
                   "NEPTUNE_OPS_INTERVAL": "0.2"}
            env.pop("TMUX", None)

            def command(*args):
                return subprocess.run([tmux, "-L", socket, *args], env=env,
                                      capture_output=True, text=True)

            def wait_for_count(count):
                for _ in range(100):
                    result = command("list-panes", "-t", "neptune-ops:Operations", "-F", "#{pane_id}")
                    if result.returncode == 0 and len(result.stdout.splitlines()) == count:
                        return
                    time.sleep(0.1)
                self.fail(f"Dashboard did not reach {count} panes: {result.stdout} {result.stderr}; "
                          f"titles={command('list-panes','-a','-F','#{pane_title}').stdout}; "
                          f"supervisor={proc.poll()}")

            proc = subprocess.Popen(["bash", str(script)], env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                wait_for_count(6)
                # Initial creation titles panes after splitting them.
                for _ in range(100):
                    titles = command("list-panes", "-t", "neptune-ops:Operations", "-F", "#{pane_title}").stdout
                    if "WAVESHARE KIOSK" in titles:
                        break
                    time.sleep(0.1)
                time.sleep(0.3)
                pane = command("list-panes", "-t", "neptune-ops:Operations", "-F", "#{pane_id}").stdout.splitlines()[0]
                self.assertEqual(command("kill-pane", "-t", pane).returncode, 0)
                wait_for_count(6)
                self.assertEqual(command("kill-session", "-t", "neptune-ops").returncode, 0)
                wait_for_count(6)
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                command("kill-server")


if __name__ == "__main__":
    unittest.main()
