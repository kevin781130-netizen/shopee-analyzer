"""Native, loopback-only launcher; never launches the legacy collector."""
import argparse
import hashlib
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "selekt" / "selekt-frontend"
VENV = ROOT / ".venv-intelligence"
REQUIREMENTS = FRONTEND / "requirements.txt"


def venv_python():
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def ensure_environment():
    if sys.version_info[:2] not in ((3, 12), (3, 13)):
        raise RuntimeError("Python 3.12 or 3.13 is required; no system installation is performed.")
    exe = venv_python()
    if not exe.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
    stamp = VENV / "requirements.sha256"
    wanted = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    if not stamp.is_file() or stamp.read_text(encoding="ascii") != wanted:
        subprocess.run([str(exe), "-m", "pip", "install", "-r", str(REQUIREMENTS)], check=True)
        subprocess.run([str(exe), "-m", "pip", "check"], check=True)
        stamp.write_text(wanted, encoding="ascii")
    return exe


def serve(exe, *, port, open_browser=True, db=None):
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            raise RuntimeError(f"Port {port} is already in use; stop the existing service manually.") from exc
    env = os.environ.copy()
    db_path = Path(db or env.get("SELEKT_DB_PATH") or FRONTEND / "selekt.db").expanduser().resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    env["SELEKT_DB_PATH"] = str(db_path)
    env["SHOPEE_OPERATOR_TOKEN"] = secrets.token_hex(32)
    env["PYTHONUTF8"] = "1"
    url = f"http://127.0.0.1:{port}/ui"
    proc = subprocess.Popen([str(exe), "-m", "uvicorn", "main:app", "--host", "127.0.0.1",
                             "--port", str(port), "--no-proxy-headers"],
                            cwd=FRONTEND, env=env)
    previous_handler = signal.getsignal(signal.SIGTERM)
    def stop_handler(_signum, _frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop_handler)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"Backend exited ({proc.returncode}).")
            try:
                with opener.open(url, timeout=1) as response:
                    page = response.read(1024 * 1024)
                    if response.status == 200 and env["SHOPEE_OPERATOR_TOKEN"].encode() in page:
                        break
            except (OSError, ValueError):
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError("Backend readiness check timed out.")
        print(f"Shopee Intelligence: {url}", flush=True)
        if open_browser:
            webbrowser.open(url)
        return proc.wait()
    except KeyboardInterrupt:
        return 0
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        if proc.poll() is None:
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install-only", action="store_true")
    parser.add_argument("--uat", action="store_true", help="Run isolated offline acceptance and write evidence.")
    parser.add_argument("--serve-only", action="store_true", help="Use current Python; for CI or prepared environments.")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=8002)
    parser.add_argument("--db", type=Path)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or sum((args.install_only, args.serve_only, args.uat)) > 1:
        parser.error("invalid port or incompatible options")
    try:
        exe = sys.executable if args.serve_only else ensure_environment()
        if args.install_only:
            return 0
        if args.uat:
            subprocess.run([str(exe), "-m", "pip", "install", "-r", str(ROOT / "requirements-uat.txt")], check=True)
            return subprocess.call([str(exe), "-m", "intelligence.uat"], cwd=ROOT)
        return serve(exe, port=args.port, open_browser=not args.no_browser, db=args.db)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as exc:
        print(f"Launch failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
