# Knife 06 — observed price history

No new database, dependency or collector. Shared snapshot validation for all read paths. TWD price contract bounded to 0 < price <= 9999999999.999999 with up to six decimal places; malformed and out-of-contract rows excluded rather than modified.

GET /api/v1/intelligence/history?product_id=...&days=30&limit=200 returns newest first, 1–90 day range, max 500 rows, provenance retained; excludes invalid entries and never claims continuous history.
GET /api/v1/intelligence/market?days=30&limit=100 uses one latest eligible snapshot per ID within 24h; distribution counts are all eligible observations, not limited by result limit. Six nonoverlapping bins; no currency mixing. Compare latest with immediately preceding observation within selected window, reject invalid predecessor rather than skipping it. Unchanged, unpaired and excluded counts separate. Changes sorted by latest observed timestamp then ID; limit affects list only. Decimal difference and rounded percent, no fabricated data. Not a price alert feed, search-volume trend, market share or proof of competing listings; no category/keyword cohort metadata yet. Same stable item/variant identity and comparable price conditions remain operator responsibility.

UI shows sample distribution, observed changes and per-product lookup. Legacy mock endpoints remain disabled. No live data source. Existing history from daily imports can grow; no retroactive backfill added. Test through existing CI.
