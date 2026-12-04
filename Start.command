#!/bin/bash
set -e
cd "$(dirname "$0")"
for PY in python3.13 python3.12 python3; do
  if command -v "$PY" >/dev/null 2>&1 && "$PY" -c 'import sys; sys.exit(0 if sys.version_info[:2] in ((3,12),(3,13)) else 1)' >/dev/null 2>&1; then
    exec "$PY" -m intelligence.launch "$@"
  fi
done
echo "Python 3.12 or 3.13 is required. No system software was installed."
exit 1
