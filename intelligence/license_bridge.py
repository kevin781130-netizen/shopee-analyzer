"""Shared desktop license gate, independent of optional MCP transport."""
import importlib.util
from pathlib import Path
import sys

FRONTEND = Path(__file__).resolve().parents[1] / "selekt" / "selekt-frontend"


def load_license_check():
    """Use the exact same license implementation as the desktop backend."""
    path = (Path(sys._MEIPASS) if getattr(sys, "frozen", False) else FRONTEND) / "license.py"
    spec = importlib.util.spec_from_file_location("_shopee_shared_license", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("license_module_unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.is_allowed
