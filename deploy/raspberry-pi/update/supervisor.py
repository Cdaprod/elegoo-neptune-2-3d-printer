#!/usr/bin/env python3
"""Local, candidate-bound Observatory deployment supervisor. No printer commands."""

import argparse
import hashlib
import hmac
import http.cookies
import http.server
import io
import json
import os
import re
import secrets
import sqlite3
import subprocess
import tarfile
import tempfile
import threading
import time
from pathlib import Path

STATE = Path.home() / ".local/state/neptune-update"
CONTAINER = "neptune-observatory"
IMAGE = "neptune-observatory:local"
ORIGIN = "http://localhost:18766"
LOCK = threading.RLock()


def run(*args, **kw):
    # Never return subprocess stderr to the browser: Compose may expand secrets.
    p = subprocess.run(args, capture_output=True, timeout=kw.pop("timeout", 60), **kw)
    if p.returncode:
        raise RuntimeError("Command failed: " + str(args[0]))
    return p.stdout


def inspect(name):
    return json.loads(run("docker", "inspect", name))[0]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def private_write(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def save(plan):
    private_write(STATE / "plan.json", json.dumps(plan, indent=2).encode())


def load():
    return json.loads((STATE / "plan.json").read_text())


def env_values(content):
    return dict(
        line.split("=", 1)
        for line in content.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )


def replace_env(content, values):
    lines = []
    seen = set()
    for line in content.splitlines():
        key = line.split("=", 1)[0].strip()
        if key in values and "=" in line and not line.lstrip().startswith("#"):
            lines.append(key + "=" + values[key])
            seen.add(key)
        else:
            lines.append(line)
    lines.extend(k + "=" + v for k, v in values.items() if k not in seen)
    return ("\n".join(lines) + "\n").encode()


def read_printer():
    # GET only, inside the existing application network. No serial access.
    code = """
import os,json,urllib.request
base=os.environ['OCTOPRINT_BASE_URL']
headers={'X-Api-Key':os.environ['OCTOPRINT_API_KEY']}
def get(path):
 request=urllib.request.Request(base+path,headers=headers)
 with urllib.request.urlopen(request,timeout=5) as r:return json.load(r)
c=get('/api/connection')['current']; j=get('/api/job'); p=get('/api/printerprofiles')['profiles']
s=get('/api/printer')
print(json.dumps({'state':c.get('state'),'port':c.get('port'),'job':j.get('state'),
 'profile':next((v.get('volume') for v in p.values() if v.get('current')),None),
 'flags':s.get('state',{}).get('flags',{})}))
"""
    return json.loads(run("docker", "exec", CONTAINER, "python", "-c", code, timeout=25))


def printer_ready():
    p = read_printer()
    flags = p.get("flags") or {}
    volume = p.get("profile") or {}
    if (
        p.get("state") != "Operational"
        or p.get("job") != "Operational"
        or not str(p.get("port", "")).startswith(("/dev/ttyUSB", "/dev/serial/"))
        or flags.get("printing")
        or flags.get("paused")
        or flags.get("error")
        or volume.get("origin") != "lowerleft"
        or volume.get("formFactor") != "rectangular"
    ):
        raise RuntimeError("Printer must be idle on the existing USB transport")
    return {"state": p["state"], "job": p["job"], "transport": "USB", "profile": volume}


def verify_backup(path):
    with tarfile.open(path, "r:gz") as tar:
        manifest = json.load(tar.extractfile("manifest.json"))
        db = tar.extractfile("ledger.sqlite").read()
        if digest(db) != manifest["database_sha256"]:
            raise RuntimeError("Database backup checksum mismatch")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ledger.sqlite"
            p.write_bytes(db)
            with sqlite3.connect(p) as conn:
                if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise RuntimeError("Database backup integrity failed")
        for sha in manifest["originals"]:
            name = manifest["storage_names"][sha]
            if not re.fullmatch(r"[0-9a-f]{64}\.(blob|gcode)", name):
                raise RuntimeError("Invalid archive member")
            with tar.extractfile("originals/" + name) as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != sha:
                    raise RuntimeError("Fabrication archive checksum mismatch")


def compose_args(plan, envfile):
    args = ["docker", "compose", "--project-name", plan["project"], "--env-file", str(envfile)]
    for f in plan["compose_files"]:
        args.extend(["-f", f])
    return args


def matching_source(root):
    # A package tree match is evidence about source bytes, not an image revision label.
    code = """import pathlib,mks_wifi_bridge,json,hashlib
r=pathlib.Path(mks_wifi_bridge.__file__).parent
def blob(p):
 return hashlib.sha1(b'blob '+str(p.stat().st_size).encode()+b'\\0'+p.read_bytes()).hexdigest()
print(json.dumps({str(p.relative_to(r)):blob(p)
for p in r.rglob('*') if p.is_file() and p.suffix in ('.py','.js','.html','.css')}))
"""
    files = json.loads(run("docker", "exec", CONTAINER, "python", "-c", code))
    prefix = "integrations/mks-wifi/src/mks_wifi_bridge/"
    commits = (
        run("git", "-C", str(root), "log", "--all", "-80", "--format=%H", "--", prefix)
        .decode()
        .splitlines()
    )
    for commit in commits:
        rows = (
            run("git", "-C", str(root), "ls-tree", "-r", commit, "--", prefix).decode().splitlines()
        )
        blobs = {row.split("\t", 1)[1][len(prefix) :]: row.split()[2] for row in rows}
        tracked = {
            k: v for k, v in blobs.items() if Path(k).suffix in (".py", ".js", ".html", ".css")
        }
        if tracked == files:
            return commit
    return None


def prepare(root, sha, cleaning_printer_id=None, cleaning_machine_revision=None):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RuntimeError("A full commit SHA is required")
    if cleaning_printer_id is not None or cleaning_machine_revision is not None:
        if not all(
            isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", v)
            for v in (cleaning_printer_id, cleaning_machine_revision)
        ):
            raise RuntimeError("Both a printer ID and machine revision are required")
    root = root.resolve()
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    if STATE.stat().st_uid != os.getuid() or STATE.stat().st_mode & 0o077:
        raise RuntimeError("State directory must be private")
    if (STATE / "plan.json").exists():
        raise RuntimeError("A plan already exists; retain it for review")
    if run("git", "-C", str(root), "rev-parse", "HEAD").decode().strip() != sha:
        raise RuntimeError("Checkout must be at the requested commit")
    if run("git", "-C", str(root), "status", "--porcelain", "--untracked-files=no").strip():
        raise RuntimeError("Tracked checkout has changes")
    env = root / ".env"
    st = env.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise RuntimeError("Existing .env must be private and owned by the operator")
    original = env.read_bytes()
    values = env_values(original.decode())
    if not all(values.get(k) for k in ("NEPTUNE_OBSERVATORY_TOKEN", "OCTOPRINT_API_KEY")):
        raise RuntimeError("Existing operator and OctoPrint credentials are required")
    current = inspect(CONTAINER)
    labels = current["Config"]["Labels"]
    project = labels["com.docker.compose.project"]
    files = labels["com.docker.compose.project.config_files"].split(",")
    if Path(labels["com.docker.compose.project.working_dir"]).resolve() != root:
        raise RuntimeError("Compose working directory mismatch")
    if not all(Path(f).is_file() for f in files):
        raise RuntimeError("Existing Compose files are missing")
    ready = printer_ready()
    old = current["Image"]
    source_match = None
    if not (current["Config"].get("Labels") or {}).get("org.opencontainers.image.revision"):
        source_match = matching_source(root)
    rollback = "neptune-observatory:rollback-" + sha[:12]
    candidate = "neptune-observatory:candidate-" + sha[:12]
    run("docker", "image", "tag", old, rollback)
    private_write(STATE / "original.env", original)
    token = values.get("NEPTUNE_ORCA_PRINT_TOKEN", "").strip()
    if not token:
        token = secrets.token_hex(32)
    if token in [
        values.get(k)
        for k in ("NEPTUNE_OBSERVATORY_TOKEN", "NEPTUNE_INGESTION_TOKEN", "OCTOPRINT_API_KEY")
    ]:
        raise RuntimeError("Print token must be distinct")
    changes = {
        "NEPTUNE_HMI_IMPORT_ENABLED": "true",
        "NEPTUNE_OCTOPRINT_CONTROLS_ENABLED": "true",
        "NEPTUNE_ORCA_PRINT_ENABLED": "true",
        "NEPTUNE_ORCA_PRINT_TOKEN": token,
    }
    if cleaning_printer_id is not None or cleaning_machine_revision is not None:
        changes.update(
            {
                "NEPTUNE_CLEANING_PRINTER_ID": cleaning_printer_id,
                "NEPTUNE_CLEANING_MACHINE_REVISION": cleaning_machine_revision,
                "NEPTUNE_CLEANING_POSITION_QUERY_ENABLED": "true",
                "NEPTUNE_NOZZLE_CLEANING_ENABLED": "true",
            }
        )
    staged = replace_env(original.decode(), changes)
    private_write(STATE / "candidate.env", staged)
    name = "update-backup-" + secrets.token_hex(8) + ".tar.gz"
    run(
        "docker",
        "exec",
        CONTAINER,
        "python",
        "-m",
        "mks_wifi_bridge.archive_backup",
        "backup",
        "/data/neptune-observatory.db",
        "/data/" + name,
        timeout=600,
    )
    backup = STATE / name
    run("docker", "cp", CONTAINER + ":/data/" + name, str(backup), timeout=600)
    backup.chmod(0o600)
    verify_backup(backup)
    # Build only tracked bytes from the exact requested revision.
    archive = run("git", "-C", str(root), "archive", sha, "integrations/mks-wifi", timeout=120)
    with tempfile.TemporaryDirectory() as d:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(d, filter="data")
        context = str(Path(d) / "integrations/mks-wifi")
        run(
            "docker",
            "build",
            "--build-arg",
            "NEPTUNE_BUILD_REVISION=" + sha,
            "-t",
            candidate,
            context,
            timeout=3600,
        )
    image = inspect(candidate)
    if image["Config"].get("Labels", {}).get("org.opencontainers.image.revision") != sha:
        raise RuntimeError("Candidate revision label mismatch")
    run(
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--entrypoint",
        "python",
        candidate,
        "-c",
        "import mks_wifi_bridge.observatory; import mks_wifi_bridge.print_execution",
        timeout=120,
    )
    base = (current["Config"].get("Labels") or {}).get(
        "org.opencontainers.image.revision"
    ) or source_match
    changes = []
    if base and re.fullmatch(r"[0-9a-f]{40}", base):
        try:
            changes = (
                run("git", "-C", str(root), "log", "-8", "--format=%s", base + ".." + sha)
                .decode()
                .splitlines()
            )
        except RuntimeError:
            pass  # An image revision need not exist in this checkout.
    plan = {
        "changes": changes or ["No recorded commit summary for this comparison"],
        "qualification": [
            {"name": "Database and archive backup", "result": "verified"},
            {"name": "Rollback image", "result": "retained"},
            {"name": "Candidate image revision and imports", "result": "verified"},
            {
                "name": "Printer idle at preparation",
                "result": ready["transport"] + " · " + ready["state"],
            },
            {"name": "Compose configuration", "result": "validated"},
        ],
        "candidate": sha,
        "candidate_image": image["Id"],
        "candidate_tag": candidate,
        "current_image": old,
        "rollback_tag": rollback,
        "current_revision": (current["Config"].get("Labels") or {}).get(
            "org.opencontainers.image.revision"
        )
        or "unrecorded",
        "current_source_match": source_match,
        "root": str(root),
        "project": project,
        "compose_files": files,
        "original_env_sha": digest(original),
        "candidate_env_sha": digest(staged),
        "backup": str(backup),
        "backup_sha": file_digest(backup),
        "current_version": run(
            "docker",
            "exec",
            CONTAINER,
            "python",
            "-c",
            "import importlib.metadata as m; print(m.version('neptune-mks-wifi'))",
        )
        .decode()
        .strip(),
        "candidate_version": run(
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "--entrypoint",
            "python",
            candidate,
            "-c",
            "import importlib.metadata as m; print(m.version('neptune-mks-wifi'))",
        )
        .decode()
        .strip(),
        "printer": ready,
        "status": "ready",
        "nonce": secrets.token_hex(24),
        "events": [
            "Database and archive verified",
            "Rollback image retained",
            "Candidate image built and import verified",
            "USB idle at preparation",
        ],
    }
    run(*compose_args(plan, STATE / "candidate.env"), "config", "--quiet", timeout=60)
    save(plan)


def deploy(plan):
    root = Path(plan["root"])
    try:
        if inspect(CONTAINER)["Image"] != plan["current_image"]:
            raise RuntimeError("Running image changed")
        if inspect(plan["candidate_tag"])["Id"] != plan["candidate_image"]:
            raise RuntimeError("Candidate image changed")
        if inspect(plan["rollback_tag"])["Id"] != plan["current_image"]:
            raise RuntimeError("Rollback image changed")
        if digest((root / ".env").read_bytes()) != plan["original_env_sha"]:
            raise RuntimeError("Private configuration changed")
        staged = (STATE / "candidate.env").read_bytes()
        if digest(staged) != plan["candidate_env_sha"]:
            raise RuntimeError("Staged configuration changed")
        backup = Path(plan["backup"])
        if file_digest(backup) != plan["backup_sha"]:
            raise RuntimeError("Backup changed")
        verify_backup(backup)
        printer_ready()
        run(*compose_args(plan, STATE / "candidate.env"), "config", "--quiet", timeout=60)
        event(plan, "Preflight rechecked")
        private_write(root / ".env", staged)
        run("docker", "image", "tag", plan["candidate_image"], IMAGE)
        event(plan, "Recreating Observatory")
        run(
            *compose_args(plan, root / ".env"),
            "up",
            "-d",
            "--no-deps",
            "--no-build",
            "--force-recreate",
            "neptune-observatory",
            timeout=300,
        )
        for _ in range(40):
            current = inspect(CONTAINER)
            health = current["State"].get("Health", {}).get("Status")
            if current["Image"] == plan["candidate_image"] and health == "healthy":
                printer_ready()
                e = dict(x.split("=", 1) for x in current["Config"]["Env"] if "=" in x)
                if not all(
                    e.get(k) == "true"
                    for k in (
                        "NEPTUNE_HMI_IMPORT_ENABLED",
                        "NEPTUNE_OCTOPRINT_CONTROLS_ENABLED",
                        "NEPTUNE_ORCA_PRINT_ENABLED",
                    )
                ):
                    raise RuntimeError("Deployed configuration mismatch")
                plan["status"] = "deployed"
                event(plan, "Revision, health, configuration and idle USB verified")
                return
            time.sleep(3)
        raise RuntimeError("Candidate did not become healthy")
    except Exception as exc:
        plan["status"] = "failed"
        # Keep rollback materials; never silently retry or send printer commands.
        event(plan, "Deployment stopped: " + str(exc)[:120])
        # Restore only our own staged change, and only while the printer is idle.
        try:
            if digest((root / ".env").read_bytes()) != plan["candidate_env_sha"]:
                return
            if inspect(plan["rollback_tag"])["Id"] != plan["current_image"]:
                raise RuntimeError("Rollback image changed")
            if inspect(CONTAINER)["Image"] not in (plan["current_image"], plan["candidate_image"]):
                raise RuntimeError("Unexpected running image")
            original = (STATE / "original.env").read_bytes()
            if digest(original) != plan["original_env_sha"]:
                raise RuntimeError("Original configuration changed")
            printer_ready()
            private_write(root / ".env", original)
            run("docker", "image", "tag", plan["current_image"], IMAGE)
            run(
                *compose_args(plan, root / ".env"),
                "up",
                "-d",
                "--no-deps",
                "--no-build",
                "--force-recreate",
                "neptune-observatory",
                timeout=300,
            )
            if inspect(CONTAINER)["Image"] != plan["current_image"]:
                raise RuntimeError("Rollback image not running")
            event(plan, "Previous image and configuration restored; inspect health")
        except Exception:
            event(plan, "Rollback requires operator review; retained image and configuration")


def event(plan, message):
    with LOCK:
        plan["events"].append(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + message)
        save(plan)


def public(plan):
    keys = ("candidate", "current_revision", "status", "printer", "events", "nonce")
    return {k: plan[k] for k in keys} | {
        "current_version": plan.get("current_version", "unrecorded"),
        "candidate_version": plan.get("candidate_version", "unrecorded"),
        "current_source_match": plan.get("current_source_match"),
        "current_image": plan.get("current_image", "unknown"),
        "target": "neptune-observatory",
        "approval_available": plan["status"] in ("ready", "deferred")
        and bool(plan.get("qualification")),
        "changes": plan.get("changes", ["Change summary not recorded for this candidate"]),
        "qualification": plan.get(
            "qualification",
            [{"name": "Preparation evidence", "result": "Not recorded in this plan"}],
        ),
    }


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def authorized(self):
        if self.headers.get("Host") != "localhost:18766":
            return False
        cookie = http.cookies.SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            token = cookie["neptune_observatory_session"].value
            return hmac.compare_digest(token, self.server.operator_token)
        except (KeyError, http.cookies.CookieError):
            return False

    def reply(self, status, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "frame-ancestors http://localhost:8000",
        )
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.authorized():
            return self.reply(401, {"error": "Use the authenticated Observatory kiosk"})
        if self.path == "/api/state":
            with LOCK:
                return self.reply(200, public(load()))
        files = {
            "/": ("index.html", "text/html"),
            "/app.js": ("app.js", "text/javascript"),
            "/style.css": ("style.css", "text/css"),
        }
        if self.path in files:
            name, mime = files[self.path]
            return self.reply(200, (Path(__file__).parent / name).read_bytes(), mime)
        return self.reply(404, {})

    def do_POST(self):
        if not self.authorized() or self.headers.get("Origin") != ORIGIN:
            return self.reply(403, {"error": "Authentication and same origin required"})
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1024:
                return self.reply(400, {})
            body = json.loads(self.rfile.read(size))
            with LOCK:
                plan = load()
                if body.get("candidate") != plan["candidate"] or not hmac.compare_digest(
                    str(body.get("nonce", "")), plan["nonce"]
                ):
                    return self.reply(409, {"error": "Candidate changed"})
                if plan["status"] not in ("ready", "deferred"):
                    return self.reply(409, {"error": "Plan already consumed"})
                if self.path == "/api/defer":
                    plan["status"] = "deferred"
                    event(plan, "Deferred by operator")
                elif self.path == "/api/reject":
                    plan["status"] = "rejected"
                    plan["nonce"] = secrets.token_hex(24)
                    event(plan, "Candidate rejected by authenticated operator")
                elif self.path == "/api/approve":
                    if not plan.get("qualification"):
                        return self.reply(
                            409, {"error": "Candidate qualification evidence is missing"}
                        )
                    plan["status"] = "deploying"
                    plan["nonce"] = secrets.token_hex(24)
                    event(plan, "Candidate approved by authenticated operator")
                    threading.Thread(target=deploy, args=(plan,), daemon=True).start()
                else:
                    return self.reply(404, {})
                return self.reply(200, public(plan))
        except (ValueError, TypeError, KeyError):
            return self.reply(400, {})


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("root", type=Path)
    p.add_argument("sha")
    p.add_argument("--cleaning-printer-id")
    p.add_argument("--cleaning-machine-revision")
    sub.add_parser("serve")
    sub.add_parser("retire")
    supersede = sub.add_parser("supersede")
    supersede.add_argument("candidate")
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "prepare":
        prepare(args.root, args.sha, args.cleaning_printer_id, args.cleaning_machine_revision)
        print("Candidate prepared; approval required")
        return
    if args.action in ("retire", "supersede"):
        plan = load()
        if args.action == "supersede":
            if plan["status"] not in ("ready", "deferred") or plan["candidate"] != args.candidate:
                raise SystemExit("Only the named unapproved candidate may be superseded")
            plan["status"] = "superseded"
            save(plan)
        elif plan["status"] not in ("deployed", "rejected"):
            raise SystemExit("Only a verified deployment or rejected candidate may be retired")
        history = STATE / "history" / (plan["candidate"] + "-" + plan["nonce"][:8])
        history.mkdir(parents=True, mode=0o700)
        for name in ("plan.json", "original.env", "candidate.env"):
            os.replace(STATE / name, history / name)
        print("Completed plan archived; backup and rollback image retained")
        return
    plan = load()
    if plan["status"] == "deploying":
        plan["status"] = "interrupted"
        event(plan, "Supervisor restarted during deployment; inspect before recovery")
    token = env_values((Path(plan["root"]) / ".env").read_text()).get(
        "NEPTUNE_OBSERVATORY_TOKEN", ""
    )
    if not token or token.startswith("replace-with-"):
        raise SystemExit("Operator authentication is not configured")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 18766), Handler)
    server.operator_token = token
    server.serve_forever()


if __name__ == "__main__":
    main()
