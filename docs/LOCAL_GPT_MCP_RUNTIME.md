# Local GPT MCP transport (development)
 
The STDIO server uses the official Python MCP SDK v1.30.0. It does not contact
an LLM API, and it does not listen on a TCP port. The host performs analysis.

## Source-mode setup

Use Python 3.12 or 3.13 and install requirements-mcp.txt in the local app
environment. Start Shopee Analyzer once so its database exists. Then configure
a compatible local MCP host to launch:

    python -m intelligence.mcp_server --db <absolute-path-to-existing-selekt.db>

Set the working directory to the repository root. Use the same DB path as
the desktop application. For a licensed deployment, inherit the same license
environment as the app. No OpenAI API key is needed.

ChatGPT Desktop local STDIO access is through supported local plugins; do not
assume a generic MCP configuration file works in regular ChatGPT Chat.
Remote custom MCP connections instead require a supported account and a
secure tunnel or authenticated remote endpoint. Actual host installation
and availability must be verified. References:
https://developers.openai.com/plugins/deploy/desktop-only
https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt

## Tool scope

Four tools only: get_analysis_dataset, save_gpt_analysis, get_gpt_analysis,
list_gpt_analyses. No shell, SQL, credentials, arbitrary URLs, or acquisition
actions. Dataset retrieval persists a local evidence receipt. Report saving
is append-only, idempotent, and uses the original analysis service.

Dataset schema v2 includes prior price/sales observations (1–90 days, at most
20 per product, default 5), current reviewed numeric cost and comparable-count
inputs, and hashed evidence references. A profile is included only if the
existing selection review gate still passes; missing/stale profiles remain null.
History is a local sample, and has_more indicates omitted prior observations.
The report schema remains v1; old saved reports remain readable. Packet size
is capped at 128 KiB with explicit page continuation. Changes to included
observations or reviewed profiles invalidate pending writes. Tool responses are sent
to the selected GPT host; local storage does not imply local model inference.
Schema and reference checks do not independently verify model arithmetic.

## Acceptance

Run python -m unittest discover -s tests -p test_intelligence_mcp.py -v.
The protocol test starts the real STDIO server in a subprocess, initializes
a client session, reads a fixture, writes a report, and rereads the same
SQLite database after shutdown. This is not a real ChatGPT account test.
UI report viewing is implemented separately; plugin packaging, actual ChatGPT
connection and Windows sidecar EXE remain release gates.
