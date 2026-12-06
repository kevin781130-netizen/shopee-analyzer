"""Offline UI localization test for the retained SELEKT donor page."""
from pathlib import Path
import unittest
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "selekt" / "selekt-frontend"


class SelektLanguageTests(unittest.TestCase):
    def test_main_page_language_and_business_values(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                def handle(route):
                    url = route.request.url
                    if url.endswith("/index.html"):
                        route.fulfill(content_type="text/html; charset=utf-8",
                                      body=(FRONT / "index.html").read_text(encoding="utf-8"))
                    elif url.endswith("/i18n.js"):
                        route.fulfill(content_type="application/javascript",
                                      body=(FRONT / "i18n.js").read_text(encoding="utf-8"))
                    elif "/api/v1/products?" in url:
                        route.fulfill(json={"data": []})
                    elif url.endswith("/api/license/status"):
                        route.fulfill(json={"status": "licensed"})
                    elif url.endswith("chart.umd.min.js"):
                        route.fulfill(content_type="application/javascript",
                                      body="window.Chart=class{destroy(){}};")
                    elif url.startswith("https://"):
                        route.fulfill(status=200, body="")
                    else:
                        route.fulfill(status=404, body="")
                page.route("**/*", handle)
                page.goto("http://localhost:8002/index.html")
                picker = page.locator("#selekt-language-select")
                expect(picker).to_have_value("zh-TW")
                expect(page.locator("#pg-title")).to_have_text("儀表板")
                picker.select_option("en")
                expect(page.locator("html")).to_have_attribute("lang", "en")
                expect(page.locator("#pg-title")).to_have_text("Dashboard")
                expect(page.locator("#f-cat option").first).to_have_text("Storage")
                self.assertEqual(page.locator("#f-cat").input_value(), "收納")
                expect(page.locator("#db-tbody")).to_contain_text("No product data yet", timeout=15000)
                page.evaluate("renderDashTable([{id:1,name:'收納',category:'收納',price_twd:199,monthly_sales:10,source_price_cny:25,weight_kg:1,logistics_class:'small',profit_rate:20,score_demand:80,score_competition:70,score_logistics:90,score_total:80,grade:'A'}])")
                expect(page.locator("#db-tbody tr td").first).to_have_text("收納")
                expect(page.locator("#db-tbody tr td").nth(1)).to_have_text("Storage")
                page.evaluate("setApiState('offline', labelUI('後端離線'))")
                expect(page.locator("#api-txt")).to_have_text("Backend offline")
                page.reload()
                expect(picker).to_have_value("en")
                picker.select_option("zh-TW")
                expect(page.locator("#pg-title")).to_have_text("儀表板")
                expect(page.locator("#f-cat option").first).to_have_text("收納")
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
