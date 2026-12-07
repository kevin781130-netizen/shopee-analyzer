"""Packaged Windows EXE smoke test: HTTP, SQLite persistence and Windows Credential Manager."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timezone
import sqlite3
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


SERVICE_NAME = "Shopee Intelligence Data Sources"
BEARER_TOKEN = "packaged-smoke-secret-do-not-persist-in-sqlite"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request_json(opener, url, *, method="GET", payload=None, token=None):
    headers = {}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Operator-Token"] = token
        headers["Origin"] = url.split("/api/", 1)[0]
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with opener.open(request, timeout=5) as response:
        raw = response.read()
        return response.status, json.loads(raw.decode("utf-8"))


def stop_process(proc):
    if proc.poll() is not None:
        return
    try:
        proc.send_signal(signal.CTRL_BREAK_EVENT)
        proc.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def start_and_wait(exe: Path, port: int, data_dir: Path, env):
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen(
        [str(exe), "--port", str(port), "--no-browser", "--data-dir", str(data_dir)],
        cwd=str(exe.parent),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=flags,
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            output = proc.stdout.read().decode("utf-8", errors="replace") if proc.stdout else ""
            raise AssertionError(f"Packaged EXE exited with {proc.returncode}:\n{output[-6000:]}")
        try:
            with opener.open(base + "/ui", timeout=1) as response:
                page = response.read(1024 * 1024).decode("utf-8")
            match = re.search(r'const operatorToken="([a-f0-9]{64})"', page)
            if match:
                return proc, opener, base, match.group(1), page
        except (OSError, ValueError):
            pass
        time.sleep(0.2)
    stop_process(proc)
    output = proc.stdout.read().decode("utf-8", errors="replace") if proc.stdout else ""
    raise AssertionError(f"Packaged EXE readiness timed out:\n{output[-6000:]}")


def main():
    if os.name != "nt":
        raise SystemExit("This smoke test must run on Windows.")
    exe = Path(sys.argv[1]).resolve()
    if not exe.is_file():
        raise SystemExit(f"EXE not found: {exe}")

    import keyring
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from intelligence.chatgpt_account import Vault, SERVICE
    from intelligence.import_manual import import_manual
    from intelligence.gpt_analysis import get_analysis_dataset, save_gpt_analysis

    with tempfile.TemporaryDirectory(prefix="shopee-exe-smoke-") as temp:
        data_dir = Path(temp) / "user-data"
        port = free_port()
        env = os.environ.copy()
        env.pop("SELEKT_DB_PATH", None)
        env["SELEKT_LICENSE_SECRET"] = ""
        env["SHOPEE_FEED_ALLOWED_HOSTS"] = "feed.example.com"
        env["PYTHONUTF8"] = "1"
        source_id = None
        account = None
        vault = None
        profile = "a" * 32
        synthetic = "synthetic-oauth-access-token-not-real"
        try:
            proc, opener, base, token, page = start_and_wait(exe, port, data_dir, env)
            try:
                status, health = request_json(opener, base + "/")
                assert status == 200 and health["service"] == "Shopee Intelligence"
                assert "管理資料來源 API" in page
                with opener.open(base + "/i18n.js", timeout=5) as response:
                    assert response.status == 200
                    assert "zh-TW" in response.read().decode("utf-8")

                payload = {
                    "provider_key": "authorized_json_feed",
                    "name": "Packaged Windows Credential Test",
                    "endpoint": "https://feed.example.com/v1/products",
                    "market": "tw",
                    "authorization_reference": "windows-exe-smoke-acceptance",
                    "attested": True,
                    "interval_minutes": 60,
                    "enabled": True,
                    "credentials": {"bearer_token": BEARER_TOKEN},
                }
                status, created = request_json(
                    opener, base + "/api/v1/intelligence/sources",
                    method="POST", payload=payload, token=token,
                )
                assert status == 200, created
                source_id = created["source_id"]
                account = "source:" + source_id
                assert created["credentials_configured"] is True
                assert BEARER_TOKEN not in json.dumps(created)

                db_path = data_dir / "selekt.db"
                assert db_path.is_file(), "SQLite database was not created in user data directory"
                assert BEARER_TOKEN.encode("utf-8") not in db_path.read_bytes(), "Credential leaked into SQLite"
                stored = keyring.get_password(SERVICE_NAME, account)
                assert stored and json.loads(stored)["bearer_token"] == BEARER_TOKEN
                assert 'id="chatgpt-signin"' in page
                prefix = base + "/api/v1/intelligence/chatgpt"
                status, empty = request_json(opener, prefix + "/status", token=token)
                assert status == 200 and empty["profiles"] == []
                vault = Vault(data_dir)
                with vault.locked():
                    state = vault.read()
                    state["active"] = profile
                    state["profiles"][profile] = {
                        "client_id": "fixture", "identity": {"email": "fixture@example.invalid"},
                        "access_token": synthetic, "refresh_token": synthetic,
                        "scopes": ["resource.invoke", "chatgpt.tokens.use.direct"],
                        "expires_at": int(time.time()) + 3600,
                    }
                    vault.write(state)
                status, session = request_json(opener, prefix + "/status", token=token)
                assert status == 200 and session["active"] == profile
                assert session["profiles"][0]["sharing"] is True
                assert synthetic not in json.dumps(session)
                assert synthetic.encode() not in vault.path.read_bytes()
                assert synthetic.encode() not in db_path.read_bytes()
                now = datetime.now(timezone.utc)
                with closing(sqlite3.connect(db_path)) as conn:
                    import_manual(conn, [dict(product_id="fixture", name="fixture", price="100",
                        source_url="https://example.invalid/item", evidence_id="fixture",
                        observed_at=now.isoformat(), sales_period="unknown", sales=None)],
                        now=now, attested=True)
                    packet = get_analysis_dataset(conn, analysis_type="pricing", now=now)
                    saved = save_gpt_analysis(conn, request_id="packaged-fixture",
                        dataset_fingerprint=packet["dataset_fingerprint"], analysis_type="pricing",
                        now=now, result={"schema_version": 1, "summary": "Synthetic report",
                        "assumptions": [], "risks": ["fixture only"], "items": [{
                            "product_id": "fixture", "evidence_ids": ["fixture"], "rank": None,
                            "reason": "fixture", "recommendation": "review", "calculations": []}]})
            finally:
                stop_process(proc)

            # A second process must read the same SQLite source metadata and OS credential.
            proc, opener, base, token, _page = start_and_wait(exe, port, data_dir, env)
            try:
                status, sources = request_json(
                    opener, base + "/api/v1/intelligence/sources", token=token
                )
                assert status == 200 and sources["total"] == 1
                assert sources["data"][0]["source_id"] == source_id
                status, session = request_json(opener, base + "/api/v1/intelligence/chatgpt/status", token=token)
                assert status == 200 and session["active"] == profile
                assert synthetic not in json.dumps(session)
                status, report = request_json(opener, base + "/api/v1/intelligence/gpt/analyses/" +
                                              saved["analysis_id"], token=token)
                assert status == 200 and report["result"]["summary"] == "Synthetic report"
                stored = keyring.get_password(SERVICE_NAME, account)
                assert stored and json.loads(stored)["bearer_token"] == BEARER_TOKEN
            finally:
                stop_process(proc)
        finally:
            if vault:
                try:
                    keyring.delete_password(SERVICE, vault.account)
                except keyring.errors.PasswordDeleteError:
                    pass
            if account:
                try:
                    keyring.delete_password(SERVICE_NAME, account)
                except keyring.errors.PasswordDeleteError:
                    pass

    print("PACKAGED_WINDOWS_EXE_SMOKE_PASS")


if __name__ == "__main__":
    main()
