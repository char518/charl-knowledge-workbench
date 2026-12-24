#!/usr/bin/env bash
set -euo pipefail
cd /app
python -m uvicorn app.main:app --app-dir /app/backend --host 127.0.0.1 --port 8787 &
BACKEND_PID=$!
nginx -g 'daemon off; pid /tmp/nginx.pid;' &
NGINX_PID=$!
trap 'kill $BACKEND_PID $NGINX_PID 2>/dev/null || true' TERM INT
wait -n $BACKEND_PID $NGINX_PID
