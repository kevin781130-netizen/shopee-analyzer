#!/usr/bin/env bash
# Knife 04: foreground analysis service only; no collector or network listener.
set -e
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT/selekt-frontend"
echo "Shopee Intelligence: http://127.0.0.1:8002/ui (Ctrl-C to stop)"
exec .venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8002
