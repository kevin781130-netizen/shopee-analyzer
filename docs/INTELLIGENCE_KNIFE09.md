# Knife 09 — authorized feed boundary

Audit date 2026-12-04:
- Shopee Open Platform seller integration is shop-authorized, not demonstrated to support full-market competitor search: https://open.shopee.com/ and https://ithelp.ithome.com.tw/articles/10286031
- Taiwan affiliate program exists: https://affiliate.shopee.tw/ ; official Taiwan help article documents Product Feed partners: https://help.shopee.tw/portal/10/article/172901
- Affiliate API keyword search and basic product details are reported by a third-party integration: https://ce-docs.keywordrush.com/modules/affiliate/shopee . Taiwan account-specific API schema, endpoint, permission for independent selection research, sales time window and coverage not verified. Do not infer Taiwan schema from Vietnam or Brazil.
- Affiliate terms: https://help.shopee.tw/portal/4/article/77310 ; general terms: https://help.shopee.tw/portal/4/article/77267 . Obtain applicable permission; affiliate eligibility alone does not establish market-research rights.
- No provider selected, no account credentials, no direct official API calls, no scraper activation. No claim of live Shopee integration.

Implemented: single local CLI refresh from an operator-approved normalized HTTPS JSON endpoint or authorized normalized JSON export. Source-specific mapping must be implemented/verified against actual licensed data contract before use. No URL configured by default, no browser-facing network fetch, no redirects, no proxy, no background polling. Bearer token read from environment SHOPEE_FEED_TOKEN only. URL must not include query secrets. Approval reference nonsecret and retained in snapshots; operator attestation is not independent proof. Same existing SQLite and gate, no new service.

Normalized schema: object {"schema_version":1,"rows":[...]}. Each row has exact fields product_id,name,price (decimal string),source_url,evidence_id,observed_at (ISO 8601 offset, provider's actual observation time),market ("tw"),currency ("TWD"),sales_period ("30d" only when explicitly documented, "lifetime" when explicitly documented, otherwise "unknown"),sales (integer or null for unknown). Stable shop/item/variant ID. No guessed price conversion or freshness substitution. Unknown sales excluded from ranking. 4 MiB and 5000 rows maximum. Batch atomic; same normalized duplicate accepted, conflicting timestamp rejected. Stale or invalid observation rejects batch.

Usage from root (replace placeholders with approved values):
python -m intelligence.authorized_feed --db selekt/selekt-frontend/selekt.db --endpoint APPROVED_NORMALIZED_HTTPS_URL --source-kind licensed_provider --authorization-reference NONSECRET_PERMISSION_REF --attest-authorized
For an approved normalized local JSON export replace --endpoint with --input FILE. Use authorized_api only for actual authorized platform API provenance. This is a transport and contract boundary, not a native Shopee API client; direct Affiliate GraphQL authentication, mapping and pagination remain blocked on official Taiwan documentation/credentials and permission.

Also closes a Windows CI test database handle via contextlib.closing. Previous Linux and both hosted macOS runners passed; Windows failed only cleanup WinError 32, prior Pylint passed. Current CI must confirm.
