#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
./setup.sh
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 &
api=$!
ui=""
cleanup() {
  kill "$api" ${ui:+"$ui"} 2>/dev/null || true
  wait || true
}
trap cleanup EXIT
trap 'exit 130' INT TERM
for attempt in {1..100}; do
  kill -0 "$api" || exit 1
  if curl -fs -H 'X-Actor: alice@east.test' http://127.0.0.1:8000/api/courses >/dev/null; then
    (cd frontend && exec node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5173 --strictPort) &
    ui=$!
    while kill -0 "$ui" && kill -0 "$api"; do sleep 1; done
    exit 1
  fi
  sleep .2
done
echo "API 启动超时" >&2
exit 1
