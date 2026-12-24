#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-$(command -v python3.12 || command -v python3.11 || command -v python3)}"
echo "[setup] Python: $PY"
if [ ! -d backend/.venv ]; then
  "$PY" -m venv backend/.venv
fi
backend/.venv/bin/python -m pip install --upgrade pip
backend/.venv/bin/pip install -r backend/requirements-dev.txt
npm --prefix frontend install
echo "[setup] done"
