# Knife 14-B — Headless Chromium end-to-end UI acceptance

Base: 4580a5f8ddac385f6cb039dad340b10d974be9e7

## Scope

Add an actual browser-driven test of the shipped local HTML UI, not only FastAPI TestClient or raw HTTP calls. The test runs Chromium headless against a real uvicorn subprocess bound to loopback and a disposable nested SQLite path.

The UI test verifies:
- initial empty state and local operator import panel
- operator-attested synthetic snapshot import through the browser file picker
- refreshed snapshot table and sample distribution
- single-product history query
- browser-side pricing form calculation and rendered net profit
- operator-attested profile import and same-cohort TOP ranking
- graceful disabled-LM-Studio status when no local model is configured
- zero uncaught JavaScript exceptions, zero console errors, and no external browser requests
- test server process termination and port release

All fixtures are explicitly synthetic, never market evidence. No live Shopee, Nexscope, LM Studio, cloud API, subscription or fee is used.

## Runtime

requirements-uat.txt pins Playwright 1.48.0 for Python 3.12/3.13. The offline UAT runner installs its matching Chromium binary; Linux additionally installs the required browser system libraries. The browser setup is recorded as a separate evidence group and the browser test is included in the offline test log.

The selected Playwright/Chromium pair is intentionally pinned to retain compatibility with older macOS test hosts, including Monterey-era Intel hardware. It is a test-only browser, not a recommendation to use this old Chromium for general browsing.

## Boundaries

This is headless Chromium UI automation on hosted OS runners. It does not prove the operating system's default browser integration, interactive desktop launch, physical LM Studio inference, live provider data rights/coverage, official Shopee fee tiers, or production readiness. Those remain separate release gates. No automatic merge or main-branch change.

## Verification result — 2026-12-06

Final browser-test code commit: 9dfb249ee9ea438c49cf794099af5f1665ad4c8b.

- Ubuntu 3.12: OFFLINE_PASS, 74/74 tests.
- Windows 3.13: OFFLINE_PASS, 74/74 tests.
- macOS 26 ARM64 / Python 3.13: OFFLINE_PASS, 74/74 tests.
- macOS 15 Intel x86_64 / Python 3.12: OFFLINE_PASS, 74/74 tests.
- Browser setup, dependency check and syntax compile: PASS on all four runners.
- Pylint errors-only intelligence core: PASS.
- UAT reports show working_tree_clean=true on all four runners.

GitHub Actions:
- Intelligence tests: https://github.com/kevin781130-netizen/shopee-analyzer/actions/runs/47632562220
- Pylint: https://github.com/kevin781130-netizen/shopee-analyzer/actions/runs/47632562219

This is hosted headless Chromium evidence. It is not physical Windows UAT or macOS Monterey 12.6.2 Intel UAT.

