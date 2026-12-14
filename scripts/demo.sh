#!/usr/bin/env bash
# One command from a fresh checkout to a running demo (Phase 6, part 3).
#
#   scripts/demo.sh            start everything and seed the demo agency
#   scripts/demo.sh --reset    delete the demo agency first, then seed it again
#
# Needs Docker, uv (or an existing apps/api/.venv), Node 22 and pnpm. Starts Postgres, Redis and the
# Celery worker in Docker, applies migrations, then runs the API and the web app in the background
# (logs in .demo/). Safe to run again: whatever is already running is reused.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
started=$SECONDS
mkdir -p .demo

step() { printf '\n== %s\n' "$*"; }
up() { curl -fsS -m 2 "$1" >/dev/null 2>&1; }
wait_for() { # url, name, seconds
  for _ in $(seq 1 "$3"); do up "$1" && return 0; sleep 1; done
  echo "$2 did not come up in $3 s; see .demo/" >&2
  exit 1
}

if command -v uv >/dev/null; then
  uv sync --project apps/api --all-groups --quiet
  py=(uv run --project apps/api python)
else
  venv="$root/apps/api/.venv"
  py=("$([ -d "$venv/Scripts" ] && echo "$venv/Scripts/python.exe" || echo "$venv/bin/python")")
fi

step "Settings"
if [ ! -f .env ]; then
  cp .env.example .env
  secret="$("${py[@]}" -c 'import secrets; print(secrets.token_urlsafe(48))')"
  fernet="$("${py[@]}" -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
  sed -i.bak "s|^JWT_SECRET=.*|JWT_SECRET=$secret|; s|^FERNET_KEYS=.*|FERNET_KEYS=$fernet|" .env && rm -f .env.bak
  echo "created .env with new secrets"
else
  echo ".env exists"
fi

step "Postgres, Redis and the worker"
docker compose up -d --wait postgres redis worker
cd apps/api

step "Migrations"
"${py[@]}" -m alembic upgrade head

step "API"
if up http://localhost:8000/api/v1/health; then
  echo "already running on :8000"
else
  nohup "${py[@]}" -m uvicorn app.main:app --port 8000 >"$root/.demo/api.log" 2>&1 &
  wait_for http://localhost:8000/api/v1/health "the API" 60
fi

step "Web app"
cd ../web
if up http://localhost:3000; then
  echo "already running on :3000"
else
  [ -d node_modules ] || pnpm install --frozen-lockfile
  nohup pnpm dev >"$root/.demo/web.log" 2>&1 &
  wait_for http://localhost:3000 "the web app" 120
fi

step "Demo data"
cd ../api
args=()
[ "${1:-}" = "--reset" ] && args+=(--reset)
"${py[@]}" seed/seed_demo.py "${args[@]}"

printf '\nReady in %s s: http://localhost:3000\nSign in as admin.demo@example.com / DemoPass-2026!\n' "$((SECONDS - started))"
