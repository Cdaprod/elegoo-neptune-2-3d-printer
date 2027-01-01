"""Isolated supervisor checks; no Docker, printer, or deployment calls."""

import hashlib
import http.client
import http.server
import io
import json
import sqlite3
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import supervisor as s


class CleaningStageValidation(unittest.TestCase):
    def test_incomplete_or_unsafe_identity_rejected_before_staging(self):
        for printer, revision in (("neptune-2", None), ("bad\nkey", "1")):
            with self.assertRaisesRegex(RuntimeError, "printer ID and machine revision"):
                s.prepare(Path("/unused"), "a" * 40, printer, revision)


class SupervisorTests(unittest.TestCase):
    def test_environment_preserves_unrelated_values_and_replaces_duplicates(self):
        result = s.replace_env("KEEP=private\nFLAG=false\nFLAG=false\n", {"FLAG": "true"})
        self.assertEqual(result, b"KEEP=private\nFLAG=true\nFLAG=true\n")

    def test_backup_checks_database_and_originals(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db"
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE example(id INTEGER)")
            data = db.read_bytes()
            original = b"fixture"
            sha = hashlib.sha256(original).hexdigest()
            manifest = {
                "database_sha256": s.digest(data),
                "originals": [sha],
                "storage_names": {sha: sha + ".blob"},
            }
            archive = Path(tmp) / "archive.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                for name, content in [
                    ("ledger.sqlite", data),
                    ("manifest.json", json.dumps(manifest).encode()),
                    ("originals/" + sha + ".blob", original),
                ]:
                    info = tarfile.TarInfo(name)
                    info.size = len(content)
                    tar.addfile(info, io.BytesIO(content))
            s.verify_backup(archive)

    def test_approval_requires_session_origin_and_exact_candidate(self):
        plan = {
            "candidate": "a" * 40,
            "current_revision": "old",
            "status": "ready",
            "printer": {"state": "Operational"},
            "events": [],
            "nonce": "nonce",
        }
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), s.Handler)
        server.operator_token = "test-token"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def post(cookie, origin, candidate):
            conn = http.client.HTTPConnection(*server.server_address)
            conn.request(
                "POST",
                "/api/defer",
                json.dumps({"candidate": candidate, "nonce": "nonce"}),
                {
                    "Host": "localhost:18766",
                    "Cookie": cookie,
                    "Origin": origin,
                    "Content-Type": "application/json",
                },
            )
            response = conn.getresponse()
            response.read()
            conn.close()
            return response.status

        try:
            with patch.object(s, "load", side_effect=lambda: dict(plan)), patch.object(s, "save"):
                cookie = "neptune_observatory_session=test-token"
                self.assertEqual(post("", s.ORIGIN, plan["candidate"]), 403)
                self.assertEqual(post(cookie, "http://evil.invalid", plan["candidate"]), 403)
                self.assertEqual(post(cookie, s.ORIGIN, "b" * 40), 409)
                self.assertEqual(post(cookie, s.ORIGIN, plan["candidate"]), 200)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_reject_consumes_candidate_without_deploying(self):
        plan = {"candidate": "a" * 40, "current_revision": "old", "status": "ready",
                "printer": {"state": "Operational"}, "events": [], "nonce": "nonce"}
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), s.Handler)
        server.operator_token = "test-token"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def post(path):
            conn = http.client.HTTPConnection(*server.server_address)
            conn.request("POST", path, json.dumps({"candidate": "a" * 40, "nonce": "nonce"}), {
                "Host": "localhost:18766", "Cookie": "neptune_observatory_session=test-token",
                "Origin": s.ORIGIN, "Content-Type": "application/json"})
            response = conn.getresponse()
            result = response.status
            response.read()
            conn.close()
            return result

        try:
            with (patch.object(s, "load", return_value=plan), patch.object(s, "save"),
                  patch.object(s, "deploy") as deploy):
                self.assertEqual(post("/api/reject"), 200)
                self.assertEqual(plan["status"], "rejected")
                self.assertEqual(post("/api/approve"), 409)
                deploy.assert_not_called()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_changed_running_image_stops_before_mutation(self):
        plan = {"current_image": "old", "root": "/unused", "events": []}
        with (
            patch.object(s, "inspect", return_value={"Image": "different"}),
            patch.object(s, "run") as command,
            patch.object(s, "save"),
        ):
            s.deploy(plan)
        self.assertEqual(plan["status"], "failed")
        command.assert_not_called()

    def test_approval_consumes_candidate_once(self):
        plan = {
            "candidate": "a" * 40,
            "current_revision": "old",
            "status": "ready",
            "printer": {"state": "Operational"},
            "events": [],
            "nonce": "nonce",
            "qualification": [{"name": "Fixture", "result": "verified"}],
        }
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), s.Handler)
        server.operator_token = "test-token"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        called = threading.Event()

        def post():
            conn = http.client.HTTPConnection(*server.server_address)
            conn.request(
                "POST",
                "/api/approve",
                json.dumps({"candidate": "a" * 40, "nonce": "nonce"}),
                {
                    "Host": "localhost:18766",
                    "Cookie": "neptune_observatory_session=test-token",
                    "Origin": s.ORIGIN,
                    "Content-Type": "application/json",
                },
            )
            response = conn.getresponse()
            response.read()
            conn.close()
            return response.status

        try:
            with (
                patch.object(s, "load", return_value=plan),
                patch.object(s, "save"),
                patch.object(s, "deploy", side_effect=lambda _: called.set()) as deploy,
            ):
                self.assertEqual(post(), 200)
                self.assertTrue(called.wait(2))
                self.assertEqual(post(), 409)
                deploy.assert_called_once()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
