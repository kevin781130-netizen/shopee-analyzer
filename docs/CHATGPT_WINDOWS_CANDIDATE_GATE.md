# ChatGPT account Windows candidate security gate

- Official OAuth endpoints, PKCE S256, nonce, state and issued-client binding reviewed against the OpenAI sign-in guide. Explicit denial terminates the listener; callback sockets time out. No auth code or tokens in HTTP logs.
- Model catalog and streaming inference use one OAuth access token, public Responses endpoint, store=false and stream=true, no alternate billing fallback.
- Empty, failed and incomplete model responses cannot be saved. Account state encrypted with OS credential-store key; local UI never receives tokens.
- Candidate workflow is read-only on repository contents and does not publish or overwrite beta.1. Full Windows offline acceptance plus packaged smoke required before candidate ZIP upload.
- Smoke test uses synthetic credentials and a synthetic locally saved report. It exercises packaged vault decryption, restart persistence and token-free status; it does not authenticate with OpenAI or run paid inference.
- Remaining release gates: real eligible ChatGPT account login, actual catalog and completed inference, sign-out/remote revocation, physical-machine UAT. Multi-process sign-out during an already-started inference cannot cancel the accepted server request. Model arithmetic remains unverified.
- Existing external feed DNS/IP pinning and native Shopee adapters/scheduling are separate pending work; do not enable unverified external feeds. No release-ready claim.

## Candidate packaging repair

Run 47814510659 passed Windows offline acceptance but failed PyInstaller collection: collecting the entire optional MCP package imported mcp.cli, which exited because typer was missing. The account-funded desktop application now uses an independent shared license loader, explicit hidden imports for its dynamically loaded backend, and excludes MCP from this EXE. Source-mode MCP remains supported and tested. This is not a relaxation of the offline or packaged smoke gates.
