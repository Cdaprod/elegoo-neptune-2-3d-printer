"""Load the shared, dependency-free ingestion helpers by their exact paths.

Do not add integration directories to sys.path: both contain generic module
names that can shadow one another in host deployment scripts.
"""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load shared ingestion helper {name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


artifact_policy = load(
    "neptune_native_airdrop._artifact_policy",
    ROOT / "integrations/mks-wifi/src/mks_wifi_bridge/artifact_policy.py",
)
forward = load(
    "neptune_native_airdrop._ingestion_client", ROOT / "integrations/lilbitdrop/ingestion_client.py"
).forward
