# Knife 04 — trusted ingress and legacy isolation

- One running analysis service, loopback only via selekt/start.sh. This is a temporary foreground launcher; Windows native launcher remains pending. If an earlier collector is already running, stop it separately.
- Existing DB path preserved; SELEKT_DB_PATH can explicitly select another DB. Legacy products/competitors/events remain intact and are treated as unverified by isolation, not copied to the new table. No automatic seed.
- All legacy v1 analysis, import, editing and profit routes are disabled with HTTP 503. The legacy HTML remains in the tree but /ui serves the interim read-only price page. No old API can feed the new snapshot table.
- Only local operator-reviewed JSON is enabled; no API or automatic scraping adapter. The CLI accepts no provenance flags from the input file; the operator must explicitly attest that each item and evidence were reviewed and authorized. Attestation is not independent verification or legal advice. Keep evidence IDs resolvable by the operator. No public HTTP ingestion.
- Each observation has a product identifier (use stable shop ID + item ID; for variant prices use stable variant ID), observed UTC timestamp, evidence URL/ID, decimal price, explicit sales period. Latest snapshots only, 24-hour freshness. No recommendation until cost/competition data are integrated.
- Run from repository root: python -m intelligence.import_manual --db selekt/selekt-frontend/selekt.db --input reviewed.json --attest-reviewed
- JSON array entries must contain exactly product_id, name, price (decimal string), source_url (HTTPS), evidence_id, observed_at (ISO 8601 with offset), sales_period (30d/lifetime/unknown), sales (integer or null if unknown).
- CLI import is atomic; duplicate observation keys are rejected; historical records are preserved. Do not use sample fixtures as real observations.
- Tests: python -m unittest discover -s tests -p 'test_intelligence_*.py' -v (existing backend requirements plus httpx). CI added. No live Shopee requests.
- Next: Decimal profit and fee engine with explicit costs, no fabricated defaults.
