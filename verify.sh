#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
./setup.sh
.venv/bin/python -m pytest -v -s tests
npm --prefix frontend test
npm --prefix frontend run build
