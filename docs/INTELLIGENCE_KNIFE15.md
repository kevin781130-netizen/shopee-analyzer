# Knife 15 — enforce loopback peer at the application boundary

Date: 2026-12-06

## Finding

The supported launcher binds Uvicorn to 127.0.0.1, but the FastAPI middleware previously checked only the HTTP Host header. If the application were accidentally started on a wildcard interface, a remote peer could send a forged `Host: 127.0.0.1:<port>` and pass the Host-only guard on read-only routes.

## Change

- Added `is_loopback_client(request)`, which validates the actual TCP peer address using `ipaddress.ip_address(...).is_loopback`.
- The global middleware now requires both a loopback TCP peer and an explicit `localhost` / `127.0.0.1` Host on every route, including UI, docs, license and read-only APIs.
- Operator-token issuance reuses the same loopback peer validation; token, Origin and constant-time token comparison remain unchanged.
- Added a regression test using a remote client address (`192.0.2.10`) with a forged local Host. Root, UI, docs, license status, snapshots and ranking routes must all reject it.
- No service, dependency, launcher topology, database schema or MAIN change.

## Verification

Code commit: `e7b1258695aecc1f5cd6dd5b34a3b0c08be82e3d`

GitHub Actions run:
- Intelligence tests: https://github.com/kevin781130-netizen/shopee-analyzer/actions/runs/47637204143
- Pylint: https://github.com/kevin781130-netizen/shopee-analyzer/actions/runs/47637204097

Same code commit, all offline acceptance jobs PASS:
- Ubuntu x86_64 / Python 3.12.16: 78/78
- Windows AMD64 / Python 3.13.17: 78/78
- macOS ARM64 / Python 3.13.17: 78/78
- macOS Intel x86_64 / Python 3.12.10: 78/78
- Pylint errors-only intelligence core: PASS
- All four UAT reports: `OFFLINE_PASS`, `working_tree_clean=true`

## Remaining release gates

Hosted macOS Intel is not physical macOS Monterey 12.6.2 UAT. Physical Windows/macOS launcher and default-browser interaction, actual LM Studio inference, authorized Taiwan provider account/response, data-use permission, data coverage and official fee validation remain separate gates. This change does not establish live Shopee integration or production readiness. No automatic merge or MAIN change.
