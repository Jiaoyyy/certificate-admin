#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if command -v uv >/dev/null; then
  if [[ ! -x .venv/bin/python ]]; then uv venv --python 3.12; fi
  uv pip install --python .venv/bin/python -r requirements.txt
else
  if [[ ! -x .venv/bin/python ]]; then "${PYTHON:-python3}" -m venv .venv; fi
  .venv/bin/python -m pip install -r requirements.txt
fi
npm --prefix frontend ci --no-audit --no-fund
