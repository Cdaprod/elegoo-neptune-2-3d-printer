"""Remove the unused OctoPrint 1 admin import from FilamentManager on OctoPrint 2."""

import ast
import os
import tempfile
from importlib import metadata, util
from pathlib import Path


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
    if int(metadata.version("OctoPrint").split(".", 1)[0]) >= 2:
        package = util.find_spec("octoprint_filamentmanager")
        if package is None or not package.submodule_search_locations:
            raise SystemExit("FilamentManager package missing")
        path = Path(next(iter(package.submodule_search_locations))) / "api/__init__.py"
        print("[neptune-compat] FilamentManager import corrected:", patch(path))
