# Knife 16 — multi-provider AI settings

Date: 2026-12-06

## Delivered

- Added a unified provider adapter for LM Studio, OpenAI, Claude, Gemini and user-configured OpenAI-compatible endpoints.
- Added a front-end AI Engine Settings panel with provider selection, exact model ID, custom API Base URL, write-only API Key input, save and explicit connection test.
- Settings persist in the existing local SQLite database. API Keys are stored per provider in the operating system credential store through Python keyring: Windows Credential Manager, macOS Keychain, or Linux Secret Service when available.
- API Keys are never returned by settings APIs, placed in browser storage, or written to SQLite. The UI clears the password input after saving.
- Custom remote endpoints require HTTPS; HTTP is accepted only for loopback endpoints. DNS results for remote endpoints are checked and pinned to public IPs before TLS connections. No proxies or redirects are used.
- Connection testing sends only a minimal test prompt. AI explanations receive only numeric ranking metrics; product names, URLs, references and cohort text are excluded.
- No automatic cloud fallback. A provider failure returns an unavailable status and never changes ranking, score, pricing or import data.

## Configuration and limits

- LM Studio uses the local 127.0.0.1:1234/v1 server. Model ID is selected in the UI; no API Key is required.
- Official cloud providers use their fixed HTTPS endpoints.
- OpenAI-compatible providers use an operator-entered Base URL. The operator is responsible for trusting that endpoint; the selected endpoint receives its configured API Key.
- Cloud API Key persistence requires an available OS credential-store backend. If unavailable, the UI reports the condition and does not write the secret to SQLite as a fallback.
- Model IDs are entered exactly as supplied by the provider. The application does not silently substitute models.
- No provider account, paid API call, real model inference or live Shopee data is included in offline UAT.

## Verification

The new provider unit, backend authorization/persistence, and browser UI settings tests run through the existing offline UAT runner on Python 3.12/3.13. Physical Windows and macOS testing, actual local model inference, and live provider API credentials remain separate acceptance gates.
