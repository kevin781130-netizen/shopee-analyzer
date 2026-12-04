"""Real subprocess smoke test: loopback server, local reviewed import, reads, shutdown."""
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]


class LaunchSmokeTests(unittest.TestCase):
    def test_real_server(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"smoke.db"
            env=dict(os.environ, SELEKT_LICENSE_SECRET="", SHOPEE_LMSTUDIO_MODEL="")
            proc=subprocess.Popen([sys.executable,"-m","intelligence.launch","--serve-only","--no-browser",
                                   "--port",str(port),"--db",str(db)],cwd=ROOT,env=env,
                                  stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            base=f"http://127.0.0.1:{port}"
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            try:
                deadline=time.monotonic()+35
                page=""
                while time.monotonic()<deadline:
                    if proc.poll() is not None:
                        self.fail(f"launcher exited {proc.returncode}")
                    try:
                        with opener.open(base+"/ui",timeout=1) as r:
                            page=r.read().decode()
                        if "const operatorToken=" in page:
                            break
                    except OSError:
                        pass
                    time.sleep(.2)
                match=re.search(r'const operatorToken="([a-f0-9]{64})"',page)
                self.assertIsNotNone(match,"local operator page token unavailable")
                row=dict(product_id="smoke",name="test fixture",price="200",source_url="https://example.invalid/item",
                         evidence_id="fixture",observed_at=datetime.now(timezone.utc).isoformat(),
                         sales_period="30d",sales=5)
                request=urllib.request.Request(base+"/api/v1/intelligence/operator/import/snapshots",
                          data=json.dumps({"attested":True,"rows":[row]}).encode(),
                          headers={"Content-Type":"application/json","Origin":base,"X-Operator-Token":match.group(1)})
                with opener.open(request,timeout=5) as r:
                    self.assertEqual(json.load(r)["imported"],1)
                with opener.open(base+"/api/v1/intelligence/snapshots",timeout=5) as r:
                    self.assertEqual(json.load(r)["total"],1)
                with opener.open(base+"/api/v1/intelligence/market",timeout=5) as r:
                    self.assertEqual(json.load(r)["sample_count"],1)
            finally:
                # Stop only this test's process tree; no broad process-name matching.
                if proc.poll() is None:
                    if os.name=="nt":
                        subprocess.run(["taskkill","/PID",str(proc.pid),"/T","/F"],check=False,
                                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    else:
                        # Launcher handles SIGTERM and terminates its own child.
                        proc.terminate()
                    proc.wait(timeout=15)
