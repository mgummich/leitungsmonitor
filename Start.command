#!/bin/zsh
# macOS double-clickable launcher: verifies Docker daemon, migrates legacy volume ownership
# to non-root UID 10001 if needed, starts Compose stack, and opens the dashboard once ready.
set -euo pipefail

cd "$(dirname "$0")"
export PATH="/Applications/Docker.app/Contents/Resources/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  echo "Bitte Docker Desktop starten, die Einrichtung abschließen und erneut versuchen."
  exit 1
fi

if docker compose version >/dev/null 2>&1; then
  COMPOSE_CMD=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE_CMD=(docker-compose)
elif [[ -x /Applications/Docker.app/Contents/Resources/cli-plugins/docker-compose ]]; then
  COMPOSE_CMD=(/Applications/Docker.app/Contents/Resources/cli-plugins/docker-compose)
else
  echo "Docker Compose wurde nicht gefunden. Bitte Docker Desktop aktualisieren."
  exit 1
fi

"${COMPOSE_CMD[@]}" build
"${COMPOSE_CMD[@]}" run --rm --no-deps -u 0:0 monitor \
  python -c "import os, pathlib; p = pathlib.Path('/data')
for x in [p, *p.iterdir()]:
  if x.stat().st_uid != 10001:
    try: os.chown(x, 10001, 10001)
    except PermissionError: os.chmod(x, 0o777 if x.is_dir() else 0o666)" \
  >/dev/null 2>&1 || true
"${COMPOSE_CMD[@]}" up -d

for _ in {1..30}; do
  if curl -fs --max-time 2 http://127.0.0.1:8787/health >/dev/null 2>&1; then
    open http://127.0.0.1:8787/
    exit 0
  fi
  sleep 1
done

echo "Noch nicht bereit. Bitte die Container-Logs in Docker Desktop prüfen."
exit 1
