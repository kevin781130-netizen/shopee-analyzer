# ChatGPT account-funded analysis (development)

Primary mode: official Sign in with ChatGPT for eligible open-source/local deployments. This is not an API-key workflow; the public Responses endpoint uses the OAuth grant from the user's ChatGPT plan. MCP remains optional. Paid or hosted distribution may need approval.

Install with Python 3.12/3.13: python -m pip install -r selekt/selekt-frontend/requirements.txt -r requirements-mcp.txt -r requirements-chatgpt.txt

Start the application first, then use its existing database path:

    python -m intelligence.chatgpt_account --db <absolute-db-path> sign-in
    python -m intelligence.chatgpt_account --db <absolute-db-path> models
    python -m intelligence.chatgpt_account --db <absolute-db-path> analyze --model <catalog-slug> --analysis-type margin

The analyze command explicitly submits local evidence to OpenAI using the selected account's allowance. It saves only completed, validated results in the existing report store. No background calls or alternate billing fallback. Account status, profile selection, and sign-out are supported in CLI. Sign-out may require separate remote revocation in ChatGPT settings if the revocation request cannot be confirmed.

OAuth tokens are encrypted at rest with an OS-keyring-protected key. The OAuth host ID and registrations survive restart. Do not copy the encrypted file between installations. The local UI now provides sign-in, reauthorization, profile selection, sign-out, model catalog, and one-click analysis with explicit per-run consent. UI responses never contain OAuth tokens. Account operations are serialized within the local web service; each inference is pinned to the selected account grant. A separate Windows candidate build checks packaged startup, encrypted synthetic account state, report persistence and restart. It creates a CI artifact only; real account authorization and real inference acceptance remain mandatory before release.

Official references:
- https://developers.openai.com/siwc/token-sharing-open-source/sign-in
- https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions
- https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference
