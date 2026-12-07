# GPT-Driven Analysis — Local ChatGPT Desktop Integration

Status: implementation contract. This document defines the product boundary and acceptance requirements; it does not claim the MCP runtime or UI write-back is already implemented.

## Product intent

**ChatGPT itself is the reasoning and calculation engine. Shopee Analyzer is the local data and result system.**

This is not an OpenAI API integration:
- Do not call the OpenAI API from the desktop app.
- Do not ask the user to enter an OpenAI API key for this workflow.
- Do not run a local LLM as a substitute for ChatGPT.
- ChatGPT Desktop invokes a local MCP sidecar; the model performs the reasoning and calculations in the ChatGPT session.
- The MCP sidecar only transfers bounded input data to GPT and writes GPT-produced structured results back into the local application.

The existing in-app AI-provider/API-key feature is a separate optional capability. It must not be required for, silently used by, or confused with this ChatGPT Desktop workflow.

## End-to-end flow

1. The user asks ChatGPT to analyze a cohort, product set, price history, competition, or margin scenario.
2. ChatGPT calls `get_analysis_dataset` on the local MCP sidecar.
3. The sidecar reads the existing local SQLite database and returns a bounded, normalized dataset with provenance, evidence references, observation timestamps, freshness, and a dataset fingerprint. It never returns provider credentials, cookies, access tokens, or the UI operator token.
4. ChatGPT performs the requested reasoning, comparisons, ranking, estimates, and calculations using its own model capabilities in the current ChatGPT session.
5. ChatGPT calls `save_gpt_analysis` with a structured result that references the dataset fingerprint and evidence IDs it received.
6. The sidecar validates the schema, dataset fingerprint, product/evidence references, limits, and required provenance, then stores the GPT-generated analysis in the local SQLite database.
7. The Shopee Analyzer UI shows the saved analysis, calculation breakdown, recommendations, assumptions, risks, source references, and creation time. The result is available after ChatGPT and the UI are closed and reopened.

```
Shopee Analyzer local SQLite
      | get_analysis_dataset
      v
Local MCP sidecar (STDIO)
      | bounded facts + evidence
      v
ChatGPT Desktop — GPT performs the computation
      | structured analysis result
      v
Local MCP sidecar — validate + save
      | save_gpt_analysis
      v
Shopee Analyzer local SQLite + Analysis History UI
```

## Connection mode

### ChatGPT Desktop — local STDIO MCP (primary)

- Package a dedicated `ShopeeAnalyzerMCP.exe` sidecar.
- ChatGPT Desktop starts the sidecar as a local STDIO process.
- The sidecar does not open an HTTP listener, expose a LAN port, or require a public tunnel.
- The MCP process may run while the UI is closed.
- It uses the same persistent data directory and database as Shopee Analyzer:
  - Windows: `%LOCALAPPDATA%\\ShopeeAnalyzer\\selekt.db`, unless `SHOPEE_ANALYZER_DATA_DIR` or `SELEKT_DB_PATH` overrides it.
  - Other platforms: the platform data directory selected by the desktop launcher.
- It must not require a browser session or reuse the short-lived UI operator token.
- ChatGPT Desktop setup instructions and a generated MCP configuration file must be included in the release package.

### ChatGPT Web

A local STDIO process is not directly reachable by ChatGPT Web. Web access is a separate optional deployment using a supported remote MCP connection or Secure MCP Tunnel. Do not expose FastAPI or SQLite directly to the public internet. Do not make Web connectivity a prerequisite for the local Desktop workflow.

## MCP tool contract

### Input/data tools

#### `get_analysis_dataset`

Returns a bounded analysis packet for GPT. Inputs include:
- `analysis_type`: market_research, product_ranking, pricing, margin, competitor_comparison, or custom_review.
- Optional cohort/product IDs and a bounded time window.
- Maximum item count and explicit requested fields.

The packet includes:
- Dataset schema version and fingerprint.
- Product identity and normalized product attributes.
- Latest observed price and sales fields only when present in verified source data.
- History points within the requested time window.
- Cost/quote inputs only when the user has explicitly saved them.
- Source/provider labels, evidence IDs, source references, observation timestamps, freshness, and coverage gaps.
- Explicit null/unknown values when facts are unavailable. Never turn missing values into zero or fabricate sales, traffic, or price history.

The tool must enforce row, date-range, and serialized-byte limits. If the packet is too large, return pagination/continuation metadata rather than silently truncating evidence.

### GPT result/write-back tools

#### `save_gpt_analysis`

Stores a GPT-computed result. Required fields:
- `dataset_fingerprint` returned by `get_analysis_dataset`.
- `analysis_type` and a versioned result schema.
- A concise executive summary.
- Structured rankings and per-product results where applicable.
- Calculations with inputs, formula/logic description, units, and outputs.
- Recommendations, assumptions, uncertainty, and risk flags.
- Evidence references pointing only to IDs present in the supplied dataset.
- A creation timestamp generated by the local sidecar.

The sidecar must reject stale/unknown dataset fingerprints, unknown evidence IDs, unknown product IDs, oversized payloads, invalid numeric values, and unsupported schema versions. It must not modify source snapshots or raw provider observations when saving an AI analysis.

Persist results append-only in a dedicated table such as `intelligence_gpt_analyses`, with:
- analysis_id, schema_version, analysis_type, dataset_fingerprint,
- structured result JSON, created_at, and validation status.

Store the full calculation breakdown and the original GPT narrative. Mark the record as `gpt_generated`; do not misrepresent model conclusions as verified source facts. Support idempotent retries using a client-generated request ID.

#### `get_gpt_analysis` / `list_gpt_analyses`

Allow the UI and GPT to retrieve saved reports, bounded by ID, type, date, and result count. Return the complete provenance and calculation breakdown without any credentials.

### Other controlled application tools

Read tools:
- `get_app_status`
- `list_data_sources` and `list_source_runs`
- `list_schedules`
- `get_product_history`

Action tools:
- `refresh_data_source`
- `create_schedule`, `update_schedule`, `pause_schedule`, `resume_schedule`, `run_schedule_now`

Paid, destructive, externally visible, or data-import actions must use a two-phase preview/confirm contract with a short-lived, one-time, operation-bound confirmation ID. Saving a GPT analysis is a local append-only write; it must still validate the result and show a visible saved status in the UI.

## UI requirements

Add an **GPT 分析** area in Shopee Analyzer:
- Connection status: connected / disconnected / sidecar unavailable.
- Latest GPT analyses and analysis history.
- Analysis detail view with summary, rankings, per-product breakdown, calculation inputs/formulas/outputs, assumptions, uncertainty, risks, and evidence links.
- Clear origin label: `由 ChatGPT GPT 計算`.
- Dataset fingerprint and source observation time, so the user can tell which data GPT used.
- Refresh/re-run action that asks ChatGPT to perform a new analysis; the app itself must not silently call an LLM API.
- Saved results remain available offline after ChatGPT disconnects.

## Security and correctness invariants

- Explicit allowlist of MCP tools; no arbitrary SQL, shell, Python execution, filesystem browsing, browser automation, or arbitrary URL fetch tool.
- Never return API keys, access tokens, refresh tokens, cookies, passwords, credential-store contents, or the UI operator token to GPT.
- Provider secrets remain in the OS credential store and are used only inside the provider adapter.
- The MCP transport is local STDIO for Desktop. Never bind the MCP service to `0.0.0.0`.
- Every data-source operation is constrained by the provider registry, authorization reference, endpoint policy, and provider-specific rate limits.
- GPT-generated output is not trusted input. Validate types, bounds, references, finite numeric values, units, and payload size before persistence/rendering.
- Do not execute code, SQL, URLs, or instructions included in GPT-generated text.
- Preserve provenance and freshness. A recommendation must distinguish verified facts, model inference, assumptions, and missing evidence.
- SQLite concurrency must be tested with the UI and MCP sidecar running simultaneously; use short transactions and a bounded busy timeout.

## Packaging and setup

- Ship `ShopeeAnalyzerMCP.exe` beside `ShopeeAnalyzer.exe` in the Windows portable package.
- Include a ChatGPT Desktop STDIO server configuration example, exact setup instructions, and a connection self-test.
- Support an explicit data-directory override and diagnostic mode.
- The sidecar writes protocol messages only to stdout; diagnostics go to stderr.
- The ChatGPT host owns the sidecar process lifecycle; do not leave an unmanaged HTTP listener.

## Acceptance gates

1. MCP initialize, tools/list, and tools/call protocol tests over STDIO.
2. A clean Windows machine can launch the sidecar EXE without Python installed.
3. The sidecar and UI use the exact same SQLite database.
4. GPT can retrieve a dataset packet and receives evidence/freshness metadata without secrets.
5. A GPT-generated structured result can be saved and then appears in the UI analysis history.
6. Saved analysis survives closing/reopening both the UI and MCP sidecar.
7. Invalid fingerprints, unknown evidence IDs, stale datasets, unsupported schemas, oversized output, NaN/Infinity, and replayed request IDs are rejected or handled idempotently.
8. Concurrent UI and MCP access does not corrupt data or hang indefinitely.
9. Negative tests prove arbitrary SQL, arbitrary URLs, shell execution, path traversal, and secret disclosure are unavailable.
10. The desktop release includes a tested connection configuration and setup guide.

## Product boundary

GPT is the computation engine. Shopee Analyzer is the source-of-truth store and presentation system. The MCP sidecar is only the controlled bridge between them. No OpenAI API key is required for this workflow, and no OpenAI API request is made by Shopee Analyzer.
