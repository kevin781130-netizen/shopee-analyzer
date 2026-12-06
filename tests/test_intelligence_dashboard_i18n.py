"""Offline bilingual regression for the retained legacy dashboard (no backend startup)."""
from pathlib import Path
import unittest

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "selekt" / "shopee-backend" / "templates" / "dashboard.html"
I18N = ROOT / "selekt" / "selekt-frontend" / "i18n.js"


class LegacyDashboardLanguageTests(unittest.TestCase):
    def test_switching_localizes_labels_without_changing_data_or_filters(self):
        product = {"id": 1, "name": "商品數據庫", "price": 200, "sales": 12000,
                   "rating": 4.8, "score": 90, "verdict": "強烈推薦"}
        stats = {"total_products": 1, "total_jobs": 1, "total_favorites": 1,
                 "verdicts": {"強烈推薦": 1}, "score_distribution": {"s80": 1},
                 "top_keywords": [{"keyword": "商品數據庫", "cnt": 1}]}
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page(accept_downloads=True)
                page.set_default_timeout(15000)
                errors = []
                writes = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))

                def handle(route):
                    url = route.request.url
                    if route.request.method != "GET":
                        writes.append(url)
                        route.fulfill(status=403, body="")
                    elif url.endswith("/dashboard"):
                        route.fulfill(content_type="text/html; charset=utf-8",
                                      body=DASHBOARD.read_text(encoding="utf-8"))
                    elif url.endswith("/i18n.js"):
                        route.fulfill(content_type="application/javascript",
                                      body=I18N.read_text(encoding="utf-8"))
                    elif url.endswith("chart.umd.min.js"):
                        route.fulfill(content_type="application/javascript",
                                      body="window.Chart=class{constructor(c,o){this.data=o.data}destroy(){}};")
                    elif url.endswith("/api/stats"):
                        route.fulfill(json=stats)
                    elif "/api/products?" in url:
                        route.fulfill(json={"products": [product]})
                    elif url.endswith("/api/favorites"):
                        route.fulfill(json={"favorites": [product]})
                    elif url.endswith("/api/jobs"):
                        route.fulfill(json={"jobs": [{"id": 1, "keyword": "商品數據庫",
                            "status": "done", "total": 1, "created_at": 1700000000}]})
                    elif url.endswith("/api/schedules"):
                        route.fulfill(json={"schedules": []})
                    else:
                        route.fulfill(status=204, body="")

                page.route("**/*", handle)
                page.goto("http://localhost:8000/dashboard")
                picker = page.locator("#selekt-language-select")
                expect(picker).to_have_value("zh-TW")
                expect(page.locator("#page-dashboard .page-title")).to_have_text("資料看板")
                expect(page.locator("#s-recommend")).to_have_text("1")
                picker.select_option("en")
                expect(page.locator("html")).to_have_attribute("lang", "en")
                expect(page.locator("#page-dashboard .page-title")).to_have_text("Dashboard")
                expect(page.locator("#s-recommend")).to_have_text("1")
                self.assertEqual(page.evaluate("charts['chart-verdict'].data.labels[0]"),
                                 "Highly recommended")
                self.assertEqual(page.evaluate("charts['chart-keywords'].data.labels[0]"),
                                 "商品數據庫")
                page.locator(".nav-item[onclick=\"nav('products')\"]").click()
                expect(page.locator("#prod-tbody tr").first).to_contain_text("商品數據庫")
                expect(page.locator("#prod-tbody tr").first).to_contain_text("Highly recommended")
                page.locator("#prod-verdict").select_option("強烈推薦")
                expect(page.locator("#prod-count")).to_have_text("1 items")
                self.assertEqual(page.locator("#prod-verdict").input_value(), "強烈推薦")
                with page.expect_download() as download:
                    page.locator("button[onclick='exportCSV()']").click()
                self.assertTrue(download.value.suggested_filename.startswith("shopee_products_"))
                csv_text = Path(download.value.path()).read_text(encoding="utf-8-sig")
                self.assertIn("Product name", csv_text)
                self.assertIn("商品數據庫", csv_text)
                page.locator(".nav-item[onclick=\"nav('favorites')\"]").click()
                expect(page.locator("#fav-tbody tr").first).to_contain_text("Highly recommended")
                page.locator(".nav-item[onclick=\"nav('jobs')\"]").click()
                expect(page.locator("#jobs-tbody tr").first).to_contain_text("Completed")
                expect(page.locator("#jobs-tbody tr").first).to_contain_text("商品數據庫")
                page.locator(".nav-item[onclick=\"nav('schedule')\"]").click()
                expect(page.locator("#sch-tbody")).to_contain_text("No scheduled jobs yet")
                self.assertEqual(page.locator("#sch-preset").input_value(), "0 9 * * *")
                page.locator(".nav-item[onclick=\"nav('collect')\"]").click()
                expect(page.locator("#btn-start")).to_have_text("▶ Start collection")
                self.assertEqual(page.locator("#kw-input").input_value(), "收納盒")
                page.reload()
                expect(picker).to_have_value("en")
                picker.select_option("zh-TW")
                expect(page.locator("#page-dashboard .page-title")).to_have_text("資料看板")
                self.assertEqual(writes, [])
                self.assertEqual(errors, [])
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
