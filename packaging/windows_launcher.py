"""Standalone Windows launcher for the Shopee Intelligence desktop bundle."""
from __future__ import annotations

import argparse
import importlib.util
import os
from pathlib import Path
import secrets
import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn


def _bundle_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[1]


def _prepare_import_paths(root: Path) -> None:
    if not getattr(sys, "frozen", False):
        frontend = root / "selekt" / "selekt-frontend"
        if frontend.is_dir():
            sys.path.insert(0, str(frontend))
    sys.path.insert(0, str(root))


def _load_app(root: Path):
    # Load the frontend entry by exact path; the repository also has a legacy root main.py.
    main_path = (
        root / "main.py" if getattr(sys, "frozen", False)
        else root / "selekt" / "selekt-frontend" / "main.py"
    )
    spec = importlib.util.spec_from_file_location("main", main_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Packaged application entry is missing: {main_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules["main"] = module
    spec.loader.exec_module(module)
    return module.app


def _default_data_dir() -> Path:
    override = os.environ.get("SHOPEE_ANALYZER_DATA_DIR")
    if override:
        return Path(override).expanduser()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "ShopeeAnalyzer"
    return Path.home() / ".local" / "share" / "ShopeeAnalyzer"


def _open_browser_when_ready(url: str, token: str) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=1) as response:
                page = response.read(1024 * 1024)
            if response.status == 200 and token.encode("ascii") in page:
                webbrowser.open(url)
                return
        except (OSError, ValueError):
            pass
        time.sleep(0.25)


def main() -> int:
    parser = argparse.ArgumentParser(description="Shopee Intelligence local desktop service.")
    parser.add_argument("--port", type=int, default=8002)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--data-dir", type=Path, help="Override the persistent application data directory.")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    data_dir = (args.data_dir.expanduser() if args.data_dir else _default_data_dir())
    data_dir.mkdir(parents=True, exist_ok=True)
    database = Path(os.environ.get("SELEKT_DB_PATH", data_dir / "selekt.db")).expanduser()
    database.parent.mkdir(parents=True, exist_ok=True)
    os.environ["SELEKT_DB_PATH"] = str(database.resolve())
    os.environ["SHOPEE_OPERATOR_TOKEN"] = secrets.token_hex(32)
    os.environ["PYTHONUTF8"] = "1"

    root = _bundle_root()
    _prepare_import_paths(root)
    app = _load_app(root)

    url = f"http://127.0.0.1:{args.port}/ui"
    if not args.no_browser:
        threading.Thread(
            target=_open_browser_when_ready,
            args=(url, os.environ["SHOPEE_OPERATOR_TOKEN"]),
            name="shopee-browser-opener",
            daemon=True,
        ).start()

    print(f"Shopee Intelligence is running at {url}", flush=True)
    print(f"Application data: {database.parent}", flush=True)
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=args.port,
        proxy_headers=False,
        http="h11",
        ws="none",
        access_log=False,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
