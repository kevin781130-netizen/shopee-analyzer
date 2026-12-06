"""Three-page language contract and shared-cookie browser acceptance."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unittest

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT / "selekt" / "selekt-frontend"
PAGES = (
    (FRONT / "index.html", "http://localhost:8002/index.html", "#pg-title", "儀表板", "Dashboard"),
    (FRONT / "intelligence.html", "http://localhost:8002/ui", "h1", "蝦皮智慧選品", "Shopee Intelligence"),
    (ROOT / "selekt/shopee-backend/templates/dashboard.html",
     "http://localhost:8000/dashboard", "#page-dashboard .page-title", "資料看板", "Dashboard"),
)
SKIP = {"script", "style", "code", "pre", "textarea", "noscript"}
HAN = re.compile(r"[\u3400-\u9fff]")


class StaticLabels(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = None
        self.labels = set()

    def capture(self, value):
        value = " ".join((value or "").split())
        if HAN.search(value):
            self.labels.add(value)

    def handle_starttag(self, tag, attrs):
        if self.skip:
            return
        if tag in SKIP:
            self.skip = tag
        else:
            for key, value in attrs:
                if key in ("placeholder", "title", "aria-label", "alt"):
                    self.capture(value)

    def handle_endtag(self, tag):
        if tag == self.skip:
            self.skip = None

    def handle_data(self, data):
        if not self.skip:
            self.capture(data)


class ThreePageI18nTests(unittest.TestCase):
    def test_static_han_labels_are_in_explicit_dictionaries(self):
        for path, *_ in PAGES:
            with self.subTest(page=path.name):
                source = path.read_text(encoding="utf-8")
                self.assertIn('data-i18n-mode="explicit"', source)
                match = re.search(r"window\.SelektPageMessages=(.*?);</script>", source, re.S)
                self.assertIsNotNone(match)
                dictionary = json.loads(match.group(1))
                parser = StaticLabels()
                parser.feed(source)
                self.assertEqual(parser.labels - dictionary.keys(), set())
                for label in parser.labels:
                    english, chinese = dictionary[label]
                    self.assertTrue(english.strip())
                    self.assertTrue(chinese.strip())
                    self.assertIsNone(HAN.search(english), label)

    def test_language_cookie_shared_across_three_pages_and_ports(self):
        pages = {url: path for path, url, *_ in PAGES}
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                context = browser.new_context()
                page = context.new_page()
                page.set_default_timeout(15000)
                def handle(route):
                    url = route.request.url
                    if url in pages:
                        route.fulfill(content_type="text/html; charset=utf-8",
                                      body=pages[url].read_text(encoding="utf-8"))
                    elif url.endswith("/i18n.js"):
                        route.fulfill(content_type="application/javascript",
                                      body=(FRONT / "i18n.js").read_text(encoding="utf-8"))
                    elif url.endswith("chart.umd.min.js"):
                        route.fulfill(content_type="application/javascript",
                                      body="window.Chart=class{destroy(){}};")
                    elif url.endswith("/api/license/status"):
                        route.fulfill(json={"status": "licensed"})
                    elif url.endswith("/api/stats"):
                        route.fulfill(json={"total_products": 0, "total_jobs": 0,
                                            "total_favorites": 0})
                    elif url.endswith("/api/v1/intelligence/ai/settings"):
                        route.fulfill(json={"provider": "lm_studio", "model": "",
                                            "api_key_required": False})
                    elif "/api/v1/intelligence/market?" in url:
                        route.fulfill(json={"sample_count": 0, "distribution": [], "changes": []})
                    elif "/api/v1/products?" in url or url.endswith("/api/v1/intelligence/snapshots"):
                        route.fulfill(json={"data": [], "total": 0})
                    else:
                        route.fulfill(status=404, body="")
                context.route("**/*", handle)
                for _, url, selector, chinese, _ in PAGES:
                    page.goto(url, wait_until="domcontentloaded")
                    expect(page.locator("#selekt-language-select")).to_have_value("zh-TW")
                    expect(page.locator(selector)).to_have_text(chinese)
                page.locator("#selekt-language-select").select_option("en")
                expect(page.locator("html")).to_have_attribute("lang", "en")
                for _, url, selector, _, english in PAGES:
                    page.goto(url, wait_until="domcontentloaded")
                    expect(page.locator("#selekt-language-select")).to_have_value("en")
                    expect(page.locator(selector)).to_have_text(english)
                page.locator("#selekt-language-select").select_option("zh-TW")
                expect(page.locator("html")).to_have_attribute("lang", "zh-TW")
                for _, url, selector, chinese, _ in PAGES:
                    page.goto(url, wait_until="domcontentloaded")
                    expect(page.locator("#selekt-language-select")).to_have_value("zh-TW")
                    expect(page.locator(selector)).to_have_text(chinese)
                context.close()
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
