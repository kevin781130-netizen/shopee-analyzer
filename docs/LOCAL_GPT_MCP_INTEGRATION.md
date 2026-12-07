# Local GPT / ChatGPT MCP Integration

Status: design baseline; implementation and acceptance are pending.

## Goal

Let GPT operate Shopee Analyzer's existing product research workflows through explicit, typed tools. GPT must use the same local database and domain services as the desktop application; it must not invent market data or bypass evidence and authorization gates.

## Supported connection modes

### 1. ChatGPT Desktop — local STDIO MCP (primary)

- Package a dedicated `ShopeeAnalyzerMCP.exe` sidecar.
- ChatGPT Desktop launches the sidecar as a local STDIO process.
- The sidecar does not open an HTTP listener, expose a LAN port, or require a public tunnel.
- It resolves the same persistent data directory as the desktop launcher:
  - Windows: `%LOCALAPPDATA%\\ShopeeAnalyzer\\selekt.db` unless `SHOPEE_ANALYZER_DATA_DIR` / `SELEKT_DB_PATH` overrides it.
  - Other platforms: use the platform data directory already selected by the desktop launcher.
- The MCP process may run while the UI is closed. It must not require a browser session or reuse the short-lived UI operator token.

### 2. ChatGPT Web — secure tunnel (optional follow-up)

- A local MCP server is not directly reachable by ChatGPT Web.
- If Web access is required, use OpenAI Secure MCP Tunnel or a properly authenticated remote MCP deployment.
- Do not expose the local FastAPI service or SQLite database directly to the public internet.
- Do not add an unauthenticated ngrok/public HTTP endpoint as a shortcut.

## Process and data architecture

```
ChatGPT Desktop
    | MCP / STDIO
    v
ShopeeAnalyzerMCP.exe
    | shared, typed domain-service layer
    v
Shopee Analyzer local SQLite + OS Credential Manager / Keychain
    ^
    | same domain services
ShopeeAnalyzer.exe / local UI
```

- Extract or reuse typed domain services; do not import the legacy root `main.py`.
- Avoid duplicating business rules in MCP handlers.
- Use the same DB path and credential-store service identifiers as the desktop app.
- Set SQLite busy timeout and use short transactions; concurrent UI/MCP access must be tested.
- The MCP sidecar must not start the GUI or write protocol logs to stdout. Diagnostics go to stderr.

## Tool contract

### Read tools

- `get_app_status`: app version, DB availability, provider/scheduler readiness; no secret values.
- `list_latest_products`: bounded latest observations with source, evidence, observation time and freshness.
- `get_product_history`: bounded history for a product.
- `get_market_summary`: summary for a bounded time window.
- `rank_products`: only existing, reviewed profiles; preserve exclusion reasons and evidence references.
- `calculate_quote`: calculate only from explicitly supplied cost inputs; label result as estimate.
- `list_data_sources` / `list_source_runs`: metadata and sanitized run history only.
- `list_schedules`: persisted schedule metadata and next/last run status.

### Write / action tools

- `create_data_source`, `set_data_source_enabled`, `delete_data_source`.
- `refresh_data_source`: may incur provider charges or consume quota.
- `create_schedule`, `update_schedule`, `pause_schedule`, `resume_schedule`, `run_schedule_now`.
- `import_reviewed_observations`: only after the user confirms source authorization and evidence review.

Destructive, paid, externally visible, or data-import operations must use a two-phase preview/confirm contract with a short-lived one-time confirmation ID. Do not rely only on the model's natural-language claim that the user approved it.

## Security invariants

- Explicit allowlist of tools and providers; no arbitrary SQL, shell, Python execution, filesystem browsing, browser automation, or arbitrary URL fetch tool.
- Never return API keys, access tokens, refresh tokens, cookies, passwords, credential-store contents, or the UI operator token to GPT.
- Provider secrets remain in the OS credential store. The MCP process may retrieve a secret only inside the relevant provider adapter at execution time.
- Every data-source operation is constrained by the provider registry, authorization reference, endpoint policy, and provider-specific rate limits.
- Read tools are bounded by row count, date range, and response size.
- Return provenance, freshness, data coverage, and explicit unavailable/unsupported states. Do not imply that empty data means zero market demand.
- The MCP transport is STDIO for local Desktop. Never bind the MCP service to 0.0.0.0.

## Packaging and ChatGPT setup

- Ship `ShopeeAnalyzerMCP.exe` beside `ShopeeAnalyzer.exe` in the portable Windows package.
- Include a copyable ChatGPT Desktop STDIO server configuration example and exact setup instructions.
- The sidecar command must support a data-directory override and a diagnostic/self-test mode.
- The ChatGPT host should launch and stop the sidecar; do not leave an unmanaged background listener.
- Refresh/reinstall the MCP connection after tool schema changes.

## Acceptance gates

1. MCP initialize / tools-list / tool-call protocol tests over STDIO.
2. A clean machine can launch the sidecar from the packaged EXE without Python installed.
3. MCP and UI read the exact same SQLite DB; writes made by one are visible to the other after commit.
4. Concurrent UI and MCP reads/writes do not corrupt data or hang indefinitely.
5. No secret appears in tool output, logs, exceptions, protocol stdout, SQLite, or test artifacts.
6. Negative tests prove arbitrary SQL, arbitrary URLs, shell execution, path traversal, and disabled providers are unavailable.
7. Confirmation IDs are one-time, short-lived, operation-bound, and rejected on replay or mismatch.
8. Read-only tools work without the UI running; action tools enforce license, provider, authorization, and confirmation gates.
9. Windows packaged sidecar smoke test and regression suite pass before a new Release is created.

## Product boundary

MCP gives GPT access to Shopee Analyzer's supported application operations and data. It does not mean GPT can click arbitrary desktop controls. GUI interaction remains a separate, explicitly scoped capability. The Shopee Open Platform and third-party market adapters must be completed and independently verified before GPT can invoke those acquisition operations.
