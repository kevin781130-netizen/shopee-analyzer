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
import urllib.error
from intelligence.pricing import NUMERIC_FIELDS
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]


class LaunchSmokeTests(unittest.TestCase):
    def test_real_server(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"nested"/"data"/"smoke.db"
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
                def get(path):
                    with opener.open(base+path, timeout=5) as r:
                        return json.load(r)

                def post(path, payload, token=None):
                    headers={"Content-Type":"application/json","Origin":base}
                    if token is not None:
                        headers["X-Operator-Token"]=token
                    request=urllib.request.Request(base+path,data=json.dumps(payload).encode(),headers=headers)
                    with opener.open(request,timeout=5) as r:
                        return json.load(r)

                self.assertTrue(db.is_file(), "launcher must create a missing custom DB parent directory")
                self.assertEqual(get("/api/v1/intelligence/snapshots")["total"],0)
                self.assertEqual(get("/api/v1/intelligence/rank?cohort=smoke")["total"],0)
                row=dict(product_id="smoke",name="test fixture",price="200",source_url="https://example.invalid/item",
                         evidence_id="fixture",observed_at=datetime.now(timezone.utc).isoformat(),
                         sales_period="30d",sales=5)
                import_path="/api/v1/intelligence/operator/import/snapshots"
                with self.assertRaises(urllib.error.HTTPError) as denied:
                    post(import_path,{"attested":True,"rows":[row]})
                self.assertEqual(denied.exception.code,403)
                denied.exception.close()
                token=match.group(1)
                self.assertEqual(post(import_path,{"attested":True,"rows":[row]},token)["imported"],1)
                self.assertEqual(get("/api/v1/intelligence/snapshots")["total"],1)
                self.assertEqual(get("/api/v1/intelligence/market")["sample_count"],1)
                self.assertEqual(get("/api/v1/intelligence/history?product_id=smoke")["total"],1)
                quote=dict.fromkeys(NUMERIC_FIELDS,"0")
                quote.update(sale_price="200",purchase_price_cny="20",fx_twd_per_cny="4.5",
                             platform_fee_pct="10",target_margin_pct="20",
                             cost_reference="test fixture",cost_as_of=row["observed_at"])
                self.assertEqual(post("/api/v1/intelligence/quote",quote)["net_profit"],"90.00")
                profile=dict(product_id="smoke",cohort="smoke",comparable_count=5,
                             competition_reference="test fixture",competition_as_of=row["observed_at"],
                             snapshot_evidence_id="fixture",snapshot_observed_at=row["observed_at"],quote=quote)
                self.assertEqual(post("/api/v1/intelligence/operator/import/profiles",
                                     {"attested":True,"rows":[profile]},token)["imported"],1)
                rank=get("/api/v1/intelligence/rank?cohort=smoke")
                self.assertEqual(rank["total"],1)
                self.assertEqual(rank["data"][0]["product_id"],"smoke")
                self.assertEqual(post("/api/v1/intelligence/explain?cohort=smoke",{},token)["reason"],"model_not_configured")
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
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    with socket.socket() as probe:
                        probe.settimeout(.3)
                        if probe.connect_ex(("127.0.0.1",port)) != 0:
                            break
                    time.sleep(.1)
                else:
                    self.fail("test server still listening after shutdown")
