"""Remove the unused OctoPrint 1 admin import from FilamentManager on OctoPrint 2."""

import ast
import base64
import csv
import hashlib
import io
import os
import sys
import tempfile
import zipfile
from importlib import metadata, util
from pathlib import Path


def patch_wheel(wheelhouse):
    """Allow the legacy plugin to use the Python 3.10 compatible SQLAlchemy 1.4."""
    wheels = list(Path(wheelhouse).glob("*[Ff]ilament*[Mm]anager*1.9.1*.whl"))
    if len(wheels) != 1:
        raise ValueError("Expected exactly one FilamentManager 1.9.1 wheel")
    wheel = wheels[0]
    with zipfile.ZipFile(wheel) as source:
        metadata_name = next(n for n in source.namelist() if n.endswith(".dist-info/METADATA"))
        record_name = next(n for n in source.namelist() if n.endswith(".dist-info/RECORD"))
        metadata = source.read(metadata_name)
        old = b"Requires-Dist: SQLAlchemy<1.2,>=1.1.15"
        if metadata.count(old) != 1:
            raise ValueError("Unexpected FilamentManager dependency metadata")
        metadata = metadata.replace(old, b"Requires-Dist: SQLAlchemy>=1.4.54,<2")
        rows = list(csv.reader(io.StringIO(source.read(record_name).decode())))
        digest = base64.urlsafe_b64encode(hashlib.sha256(metadata).digest()).rstrip(b"=").decode()
        for row in rows:
            if row[0] == metadata_name:
                row[1:] = ["sha256=" + digest, str(len(metadata))]
        record = io.StringIO(newline="")
        csv.writer(record, lineterminator="\n").writerows(rows)
        fd, temporary = tempfile.mkstemp(dir=wheel.parent)
        os.close(fd)
        try:
            with zipfile.ZipFile(temporary, "w") as target:
                for entry in source.infolist():
                    data = (
                        metadata
                        if entry.filename == metadata_name
                        else record.getvalue().encode()
                        if entry.filename == record_name
                        else source.read(entry.filename)
                    )
                    target.writestr(entry, data)
            os.replace(temporary, wheel)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def patch(path):
    source = path.read_text()
    tree = ast.parse(source)
    imports = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module == "octoprint.server"
        and any(alias.name == "admin_permission" for alias in node.names)
    ]
    if not imports:
        return False
    if len(imports) != 1 or len(imports[0].names) != 1 or imports[0].names[0].asname:
        raise ValueError("Unexpected FilamentManager admin import")
    if any(isinstance(node, ast.Name) and node.id == "admin_permission" for node in ast.walk(tree)):
        raise ValueError("FilamentManager uses the removed admin permission")
    lines = source.splitlines(keepends=True)
    del lines[imports[0].lineno - 1]
    updated = "".join(lines)
    ast.parse(updated)
    reference = path.stat()
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(updated)
        os.chmod(name, reference.st_mode & 0o777)
        os.chown(name, reference.st_uid, reference.st_gid)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return True


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--wheelhouse":
        patch_wheel(Path(sys.argv[2]))
        raise SystemExit(0)
    if int(metadata.version("OctoPrint").split(".", 1)[0]) >= 2:
        package = util.find_spec("octoprint_filamentmanager")
        if package is None or not package.submodule_search_locations:
            raise SystemExit("FilamentManager package missing")
        path = Path(next(iter(package.submodule_search_locations))) / "api/__init__.py"
        print("[neptune-compat] FilamentManager import corrected:", patch(path))
