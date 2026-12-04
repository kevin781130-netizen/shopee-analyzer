# Knife 12 — consolidation and release audit

Base: 6dc8504e136da368b29018668c86edd5e97abed1. Main unchanged; do not merge automatically.

## Fixed
- Retired analysis functions, hardcoded mock trends, old fee engine, router-unregister trick, legacy table creation/migration and redundant CORS removed from active analysis service. No deletion or schema mutation of pre-existing legacy tables. Historical code remains accessible via Git and unused donor source. Active service imports only shared core; API paths preserved, retired /api/v1 paths return 503.
- Canonical default database path independent of current working directory; existing explicit SELEKT_DB_PATH respected.
- Authorized feed duplicates use the same pure normalization as manual ingress. No temporary DELETE/INSERT on existing observations; transactional append and exact duplicate comparison. Regression test with SQLite no-delete/no-update triggers.
- Existing tests adapted to verify fresh DB contains only active tables and old schema remains untouched.

## Release gates
- Same commit four OS jobs, Pylint errors-only core, and smoke server test PASS required. Hosted Intel macOS is not Monterey.
- Actual Windows and macOS Monterey Intel native launcher, Python venv, browser interaction, import, quote, history, ranking and graceful shutdown require UAT. Actual LM Studio server inference not verified.
- Live-data release blocked: provider permission, credentials, Taiwan actual response, station code, price/currency and timestamps, sales coverage and validation against listings. Do not call product finished as real-time market service. No live API charge or data collection in CI.
- Selection thresholds are heuristic; estimates, not purchase instructions. No independent verification of operator attestation, no official fee-tier calculation, no automated sourcing/ordering.
- No automatic merge, purchase or new provider subscription.

## UAT (from branch checkout)
Start.bat or Start.command; confirm service at http://127.0.0.1:8002/ui; empty DB must show no recommendations. Import locally reviewed data only; validate quote and history. Ctrl-C stops the launched service; ensure port released. Use separate test DB, no production records overwritten. Record OS, Python, commit, observed results. Do not paste secrets into GitHub or chat.
