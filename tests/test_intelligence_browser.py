"""Headless Chromium end-to-end acceptance for the actual local UI."""
from datetime import datetime, timezone
import json
from contextlib import closing
import sqlite3
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import unittest
from playwright.sync_api import expect, sync_playwright

from intelligence.pricing import NUMERIC_FIELDS
from intelligence.gpt_analysis import get_analysis_dataset, save_gpt_analysis

ROOT = Path(__file__).resolve().parents[1]


class BrowserUITests(unittest.TestCase):
    def test_operator_import_history_quote_rank_and_console(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]

        with tempfile.TemporaryDirectory(prefix="shopee-browser-uat-") as tmp:
            db = Path(tmp) / "nested" / "data" / "browser-smoke.db"
            log_path = Path(tmp) / "server.log"
            env = dict(os.environ, SELEKT_LICENSE_SECRET="", SHOPEE_LMSTUDIO_MODEL="",
                       SHOPEE_OPERATOR_TOKEN="", PYTHONUTF8="1")
            with log_path.open("w+", encoding="utf-8") as server_log:
                proc = subprocess.Popen(
                    [sys.executable, "-m", "intelligence.launch", "--serve-only",
                     "--no-browser", "--port", str(port), "--db", str(db)],
                    cwd=ROOT, env=env, stdout=server_log, stderr=subprocess.STDOUT
                )
                base = f"http://127.0.0.1:{port}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                browser = None
                try:
                    deadline = time.monotonic() + 35
                    while time.monotonic() < deadline:
                        if proc.poll() is not None:
                            self.fail(f"launcher exited early: {proc.returncode}")
                        try:
                            with opener.open(base + "/ui", timeout=1) as response:
                                if response.status == 200:
                                    break
                        except OSError:
                            pass
                        time.sleep(0.2)
                    else:
                        self.fail("local server did not become ready")

                    console_errors = []
                    page_errors = []
                    external_requests = []
                    with sync_playwright() as playwright:
                        browser = playwright.chromium.launch(headless=True)
                        try:
                            page = browser.new_page()
                            page.set_default_timeout(12000)
                            page.on("console", lambda message: console_errors.append(message.text)
                                    if message.type == "error" else None)
                            page.on("pageerror", lambda error: page_errors.append(str(error)))
                            page.on("request", lambda request: external_requests.append(request.url)
                                    if not request.url.startswith(base + "/") else None)
                            page.route("**/favicon.ico",
                                       lambda route: route.fulfill(status=204, body=""))
                            page.goto(base + "/ui", wait_until="networkidle", timeout=30000)
                            page.locator("#operator-panel > summary").click()
    
                            expect(page.get_by_role("heading", name="蝦皮智慧選品")).to_be_visible()
                            expect(page.locator("#operator-panel")).to_be_visible()
                            expect(page.locator("#status")).to_contain_text("目前沒有符合規則的價格資料")
                            expect(page.locator("#rows tr")).to_have_count(0)
    
                            observed_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
                            product_id = "ui-smoke-123-456"
                            evidence_id = "ui-smoke-evidence-001"
                            snapshot = [{
                                "product_id": product_id,
                                "name": "商品價格與銷量",
                                "price": "200",
                                "source_url": "https://shopee.tw/product/123/456",
                                "evidence_id": evidence_id,
                                "observed_at": observed_at,
                                "sales_period": "30d",
                                "sales": 50,
                            }]
                            page.locator("#operator-file").set_input_files({
                                "name": "ui-snapshot.json",
                                "mimeType": "application/json",
                                "buffer": json.dumps(snapshot).encode("utf-8"),
                            })
                            page.locator("#operator-attest").check()
                            page.locator("#operator-form button").click()
                            expect(page.locator("#operator-status")).to_contain_text("成功匯入 1 筆")
                            expect(page.locator("#rows tr")).to_have_count(1)
                            expect(page.locator("#rows tr")).to_contain_text("商品價格與銷量")
                            expect(page.locator("#market-status")).to_contain_text("近 24 小時商品樣本 1")
                            expect(page.locator("#market-bins tr")).to_have_count(6)
    
                            page.locator("#history-id").fill(product_id)
                            page.locator("#history-form button").click()
                            expect(page.locator("#history-status")).to_contain_text("有效歷史觀測 1")
                            expect(page.locator("#history-rows tr")).to_have_count(1)
    
                            quote_values = dict.fromkeys(NUMERIC_FIELDS, "0")
                            quote_values.update(
                                sale_price="200", purchase_price_cny="20",
                                fx_twd_per_cny="4.5", platform_fee_pct="10",
                                target_margin_pct="20",
                            )
                            for field, value in quote_values.items():
                                page.locator(f'input[name="{field}"]').fill(value)
                            page.locator('input[name="cost_reference"]').fill("UI smoke synthetic cost")
                            local_now = datetime.now().astimezone().replace(
                                second=0, microsecond=0
                            ).strftime("%Y-%m-%dT%H:%M")
                            page.locator('input[name="cost_as_of"]').fill(local_now)
                            page.locator("#quote-form button[type=submit]").click()
                            expect(page.locator("#quote-status")).to_contain_text("試算結果")
                            expect(page.locator("#quote-result dd").nth(4)).to_have_text("90.00")
                            page.locator('input[name="sale_price"]').fill("invalid")
                            page.locator("#quote-form button[type=submit]").click()
                            expect(page.locator("#quote-status")).to_contain_text("必須輸入十進位數字")
                            page.locator('input[name="sale_price"]').fill("200")
                            page.locator('input[name="platform_fee_pct"]').fill("90")
                            page.locator("#quote-form button[type=submit]").click()
                            expect(page.locator("#quote-status")).to_contain_text("百分比費用與目標淨利率合計必須低於 100%")
                            page.locator('input[name="platform_fee_pct"]').fill("10")

    
                            profile_quote = dict(quote_values)
                            profile_quote.update(
                                cost_reference="UI smoke synthetic cost",
                                cost_as_of=observed_at,
                            )
                            profile = [{
                                "product_id": product_id,
                                "cohort": "ui-smoke-cohort",
                                "comparable_count": 5,
                                "competition_reference": "UI smoke synthetic comparable sample",
                                "competition_as_of": observed_at,
                                "snapshot_evidence_id": evidence_id,
                                "snapshot_observed_at": observed_at,
                                "quote": profile_quote,
                            }]
                            page.locator("#operator-kind").select_option("profiles")
                            page.locator("#operator-file").set_input_files({
                                "name": "ui-profile.json",
                                "mimeType": "application/json",
                                "buffer": json.dumps(profile).encode("utf-8"),
                            })
                            page.locator("#operator-attest").check()
                            page.locator("#operator-form button").click()
                            expect(page.locator("#operator-status")).to_contain_text("成功匯入 1 筆")
    
                            page.locator("#rank-cohort").fill("ui-smoke-cohort")
                            page.locator("#rank-form button").click()
                            expect(page.locator("#rank-status")).to_contain_text("合格 1")
                            expect(page.locator("#rank-rows tr")).to_have_count(1)
                            expect(page.locator("#rank-rows tr")).to_contain_text("商品價格與銷量")
    
                            page.locator("#explain-rank").click()
                            expect(page.locator("#ai-status")).to_contain_text(
                                "AI 不可用：尚未設定模型 (model_not_configured)"
                            )
                            page.wait_for_load_state("networkidle")

                            page.locator("#ai-settings-panel summary").click()
                            expect(page.locator("#ai-provider")).to_have_value("lm_studio")
                            page.locator("#ai-model").fill("browser-fixture-model")
                            expect(page.locator("#ai-test")).to_be_disabled()
                            page.locator("#ai-settings-form button[type=submit]").click()
                            expect(page.locator("#ai-settings-status")).to_contain_text("設定已儲存")
                            expect(page.locator("#ai-test")).to_be_enabled()
                            page.reload(wait_until="networkidle")
                            expect(page.locator("#ai-model")).to_have_value("browser-fixture-model")

                            if not page.locator("#operator-panel").evaluate("(element) => element.open"):
                                page.locator("#operator-panel > summary").click()
                            page.locator("#source-management summary").click()
                            expect(page.locator("#source-provider option[value='shopee_open_platform']")).to_have_attribute("disabled", "")
                            page.locator("#source-name").fill("Browser authorized feed")
                            page.locator("#source-endpoint").fill("https://feed.example.com/v1/products")
                            page.locator("#source-authorization").fill("browser-fixture-permission")
                            page.locator("#source-attest").check()
                            page.locator("#source-form button[type=submit]").click()
                            expect(page.locator("#source-status")).to_contain_text("資料來源已建立")
                            expect(page.locator("#source-rows tr")).to_have_count(1)
                            source_row = page.locator("#source-rows tr").first
                            expect(source_row).to_contain_text("Browser authorized feed")
                            expect(source_row).to_contain_text("Authorized JSON Feed")

                            observed_run = {
                                "run_id": "browser-refresh-run",
                                "source_id": "browser-source",
                                "provider_key": "authorized_json_feed",
                                "status": "success",
                                "started_at": datetime.now(timezone.utc).isoformat(),
                                "completed_at": datetime.now(timezone.utc).isoformat(),
                                "inserted": 1,
                                "unchanged": 0,
                                "error_code": None,
                            }
                            page.route(
                                "**/api/v1/intelligence/sources/*/refresh",
                                lambda route: route.fulfill(status=200, json={
                                    "status": "success", "run": observed_run
                                }),
                            )
                            page.route(
                                "**/api/v1/intelligence/sources/*/runs*",
                                lambda route: route.fulfill(status=200, json={
                                    "data": [observed_run], "total": 1
                                }),
                            )
                            source_row.locator("button").nth(0).click()
                            expect(page.locator("#source-status")).to_contain_text("採集成功")
                            expect(page.locator("#source-history-rows tr")).to_have_count(1)
                            expect(page.locator("#source-history-rows tr").first).to_contain_text("採集成功")
                            expect(page.locator("#source-history-rows tr").first).to_contain_text("1")

                            source_row = page.locator("#source-rows tr").first
                            source_row.locator("button").nth(1).click()
                            expect(page.locator("#source-rows tr").first).to_contain_text("已停用")
                            expect(page.locator("#source-rows tr").first.locator("button").nth(0)).to_be_disabled()

                            page.once("dialog", lambda dialog: dialog.accept())
                            page.locator("#source-rows tr").first.locator("button").nth(3).click()
                            expect(page.locator("#source-status")).to_contain_text("資料來源已刪除")
                            expect(page.locator("#source-rows tr")).to_contain_text("尚無資料來源")

                            picker = page.locator("#selekt-language-select")
                            expect(picker).to_have_value("zh-TW")
                            expect(page.get_by_role("heading", name="蝦皮智慧選品")).to_be_visible()
                            picker.select_option("en")
                            expect(page.locator("html")).to_have_attribute("lang", "en")
                            expect(page.get_by_role("heading", name="Shopee Intelligence")).to_be_visible()
                            expect(page.locator("#status")).to_contain_text("Valid observations: 1")
                            expect(page.locator("#rows tr").first).to_contain_text("商品價格與銷量")
                            expect(page.locator("#ai-model")).to_have_value("browser-fixture-model")
                            expect(page.locator("#quote-fields label").first).to_contain_text("Planned selling price")
                            page.locator("#ai-settings-panel summary").click()
                            expect(page.locator("#ai-settings-form button[type=submit]")).to_have_text("Save settings")
                            page.locator("#ai-provider").select_option("openai")
                            expect(page.locator("#ai-key-row")).to_be_visible()
                            expect(page.locator("#ai-test")).to_be_disabled()
                            page.locator("#history-id").fill(product_id)
                            page.locator("#history-form button").click()
                            expect(page.locator("#history-status")).to_contain_text("Valid historical observations: 1")
                            page.locator("#rank-cohort").fill("ui-smoke-cohort")
                            page.locator("#rank-form button").click()
                            expect(page.locator("#rank-status")).to_contain_text("Eligible: 1")
                            expect(page.locator("#rank-rows tr").first).to_contain_text("商品價格與銷量")
                            page.reload(wait_until="networkidle")
                            expect(picker).to_have_value("en")
                            expect(page.locator("#ai-provider")).to_have_value("lm_studio")
                            picker.select_option("zh-TW")
                            expect(page.get_by_role("heading", name="蝦皮智慧選品")).to_be_visible()
                            expect(page.locator("#ai-model")).to_have_value("browser-fixture-model")
                            expect(page.locator("#rows tr").first).to_contain_text("商品價格與銷量")


                            # Simulate the local sidecar writing into the actual UI database.
                            now = datetime.now(timezone.utc)
                            with closing(sqlite3.connect(db)) as conn:
                                packet = get_analysis_dataset(conn, analysis_type="pricing", now=now)
                                save_gpt_analysis(conn, request_id="browser-gpt-fixture",
                                                  dataset_fingerprint=packet["dataset_fingerprint"],
                                                  analysis_type="pricing", now=now,
                                                  result={"schema_version": 1, "summary": "<img src=x onerror=alert(1)>",
                                                          "assumptions": ["Cost unknown"], "risks": ["Sample only"],
                                                          "items": [{"product_id": product_id,
                                                                     "evidence_ids": [evidence_id],
                                                                     "rank": None, "reason": "Observed price",
                                                                     "recommendation": "Review",
                                                                     "calculations": [{"label": "Scenario", "formula": "200 - 100",
                                                                                       "inputs": [{"label": "Price", "value": "200",
                                                                                                   "unit": "TWD", "basis": "dataset"}],
                                                                                       "output": "100", "unit": "TWD"}]}]})
                            expect(page.locator("#gpt-refresh")).to_be_enabled()
                            page.locator("#gpt-refresh").click()
                            expect(page.locator("#gpt-rows tr")).to_have_count(1)
                            page.locator("#gpt-rows button").click()
                            expect(page.locator("#gpt-detail")).to_be_visible()
                            expect(page.locator("#gpt-summary")).to_have_text("<img src=x onerror=alert(1)>")
                            expect(page.locator("#gpt-summary img")).to_have_count(0)
                            expect(page.locator("#gpt-items")).to_contain_text("200 - 100 = 100 TWD")
                            expect(page.locator("#gpt-evidence")).to_contain_text(evidence_id)
                            page.reload(wait_until="networkidle")
                            expect(page.locator("#gpt-rows tr")).to_have_count(1)
                            page.locator("#gpt-rows button").click()
                            expect(page.locator("#gpt-summary")).to_contain_text("onerror=alert(1)")


                            # Browser account controls use mocked OAuth/model responses;
                            # the saved report itself is read from the real SQLite database.
                            profile = "d" * 32
                            state = {"active": profile, "profiles": [{"profile_id": profile,
                                     "email": "fixture@example.invalid", "connected": True, "sharing": True}]}
                            with closing(sqlite3.connect(db)) as conn:
                                saved_id = conn.execute("SELECT analysis_id FROM intelligence_gpt_analyses").fetchone()[0]
                            calls = []
                            page.route("**/api/v1/intelligence/chatgpt/sign-in",
                                       lambda route: route.fulfill(json=state))
                            page.route("**/api/v1/intelligence/chatgpt/models",
                                       lambda route: route.fulfill(json={"models": [
                                           {"slug": "fixture-model", "display_name": "Fixture model"}]}))

                            def finish_analysis(route):
                                calls.append(route.request.post_data_json)
                                route.fulfill(json={"analysis_id": saved_id})
                            page.route("**/api/v1/intelligence/chatgpt/analyze", finish_analysis)
                            expect(page.locator("#chatgpt-signin")).to_be_enabled()
                            page.locator("#chatgpt-signin").click()
                            expect(page.locator("#chatgpt-profile")).to_have_value(profile)
                            page.locator("#chatgpt-models").click()
                            expect(page.locator("#chatgpt-model")).to_have_value("fixture-model")
                            expect(page.locator("#chatgpt-run")).to_be_disabled()
                            page.locator("#chatgpt-consent").check()
                            page.locator("#chatgpt-run").click()
                            expect(page.locator("#chatgpt-status")).to_contain_text("已保存報告")
                            expect(page.locator("#gpt-detail")).to_be_visible()
                            self.assertEqual(len(calls), 1)
                            self.assertEqual(calls[0]["profile"], profile)
                            self.assertEqual(calls[0]["model"], "fixture-model")
                            self.assertIs(calls[0]["consent"], True)
                            expect(page.locator("#chatgpt-run")).to_be_disabled()

                            self.assertEqual(external_requests, [], "UI must not contact external hosts")
                            self.assertEqual(page_errors, [], "uncaught browser JavaScript exceptions")
                            self.assertEqual(console_errors, [], "browser console errors")
                        finally:
                            browser.close()
                            browser = None
                except Exception as exc:
                    server_log.flush()
                    server_log.seek(0)
                    details = server_log.read()
                    raise AssertionError(f"{exc}\n--- local server log ---\n{details}") from exc
                finally:
                    if proc.poll() is None:
                        if os.name == "nt":
                            subprocess.run(
                                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                                check=False, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=15,
                            )
                        else:
                            proc.terminate()
                        proc.wait(timeout=15)

                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        with socket.socket() as probe:
                            probe.settimeout(0.3)
                            if probe.connect_ex(("127.0.0.1", port)) != 0:
                                break
                        time.sleep(0.1)
                    else:
                        self.fail("browser test server still listening after shutdown")


if __name__ == "__main__":
    unittest.main()
