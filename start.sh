#!/usr/bin/env bash
# Ubuntu / Linux launcher with IPv6 & accept_ra preflight checks, automatic volume
# UID migration for non-root execution (10001:10001), and readiness verification.
# Usage:
#   ./start.sh              # Standard isolated Docker IPv6 bridge (compose.yaml)
#   ./start.sh --host-net   # Host networking fallback (compose.host.yaml, localhost-bound)
set -euo pipefail

cd "$(dirname "$0")"

COMPOSE_FILE="compose.yaml"
if [[ "${1:-}" == "--host-net" ]]; then
  COMPOSE_FILE="compose.host.yaml"
elif [[ -n "${1:-}" ]]; then
  echo "Verwendung: $0 [--host-net]"
  exit 1
fi

if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  echo "Fehler: Docker läuft nicht oder der aktuelle Benutzer hat keine Docker-Berechtigung."
  exit 1
fi

if docker compose version >/dev/null 2>&1; then
  COMPOSE_CMD=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE_CMD=(docker-compose)
else
  echo "Fehler: Docker Compose wurde nicht gefunden (apt install docker-compose-plugin)."
  exit 1
fi

# 1. Linux IPv6 & Router Advertisement (accept_ra) preflight checks.
HOST_HAS_V6=0
if command -v ip >/dev/null 2>&1; then
  DEFAULT_V6_IFACE="$(ip -6 route show default 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="dev") {print $(i+1); exit}}')"
  if [[ -n "${DEFAULT_V6_IFACE}" ]]; then
    HOST_HAS_V6=1
    FWD_FILE="/proc/sys/net/ipv6/conf/${DEFAULT_V6_IFACE}/forwarding"
    RA_FILE="/proc/sys/net/ipv6/conf/${DEFAULT_V6_IFACE}/accept_ra"
    if [[ -r "${FWD_FILE}" && -r "${RA_FILE}" ]]; then
      FWD_VAL="$(cat "${FWD_FILE}")"
      RA_VAL="$(cat "${RA_FILE}")"
      if [[ "${FWD_VAL}" == "1" && "${RA_VAL}" -lt 2 ]]; then
        echo "Warnung: IPv6-Forwarding ist aktiv, aber net.ipv6.conf.${DEFAULT_V6_IFACE}.accept_ra=${RA_VAL} (< 2)."
        echo "         Ubuntu Server kann dadurch nach ca. 30 Min. die FRITZ!Box-IPv6-Route verlieren."
        echo "         Empfehlung: In Netplan 'accept-ra: true' bzw. sysctl net.ipv6.conf.${DEFAULT_V6_IFACE}.accept_ra=2 setzen."
      fi
    fi
  else
    echo "Warnung: Keine globale IPv6-Standardroute auf dem Host gefunden ('ip -6 route show default' leer)."
  fi
fi

if [[ "${COMPOSE_FILE}" == "compose.host.yaml" && -r /proc/sys/net/ipv4/ping_group_range ]]; then
  MAX_PING_GID="$(awk '{print $2}' /proc/sys/net/ipv4/ping_group_range)"
  if [[ "${MAX_PING_GID}" -lt 10001 ]]; then
    echo "Warnung: net.ipv4.ping_group_range erlaubt GID 10001 nicht (aktuell max ${MAX_PING_GID})."
    echo "         Empfehlung: sudo sysctl -w 'net.ipv4.ping_group_range=0 2147483647'"
  fi
fi

# 2. Build image and migrate existing root-owned `/data` volume to UID/GID 10001 if needed.
"${COMPOSE_CMD[@]}" -f "${COMPOSE_FILE}" build
"${COMPOSE_CMD[@]}" -f "${COMPOSE_FILE}" run --rm --no-deps -u 0:0 monitor \
  python -c "import os, pathlib; p = pathlib.Path('/data')
for x in [p, *p.iterdir()]:
  if x.stat().st_uid != 10001:
    try: os.chown(x, 10001, 10001)
    except PermissionError: os.chmod(x, 0o777 if x.is_dir() else 0o666)" \
  >/dev/null 2>&1 || true

# 3. Start service.
"${COMPOSE_CMD[@]}" -f "${COMPOSE_FILE}" up -d

# 4. Wait for initial probe completion (/health == 200).
echo "Warte auf erste Messrunde …"
for _ in {1..30}; do
  if curl -fs --max-time 2 http://127.0.0.1:8787/health >/dev/null 2>&1; then
    if [[ "${HOST_HAS_V6}" -eq 1 && "${COMPOSE_FILE}" == "compose.yaml" ]]; then
      if curl -fs --max-time 2 http://127.0.0.1:8787/data?h=1 2>/dev/null | grep -q '"Keine Route"'; then
        echo "Hinweis: Host hat IPv6, aber im Docker-Bridge-Netz fehlt eine IPv6-Route ('Keine Route')."
        echo "         Abhilfe: Docker CE 27+ nutzen oder auf Host-Netzwerk wechseln mit: ./start.sh --host-net"
      fi
    fi
    echo "Bereit: http://127.0.0.1:8787/"
    if [[ -n "${SSH_CONNECTION:-}" ]]; then
      HOST_ADDR="$(printf '%s' "${SSH_CONNECTION}" | awk '{print $3}')"
      echo "SSH-Tunnel vom lokalen Rechner: ssh -L 8787:127.0.0.1:8787 ${USER:-benutzer}@${HOST_ADDR:-server}"
    elif command -v xdg-open >/dev/null 2>&1 && [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
      xdg-open http://127.0.0.1:8787/ >/dev/null 2>&1 || true
    fi
    exit 0
  fi
  sleep 1
done

echo "Noch nicht bereit. Bitte Logs prüfen mit: ${COMPOSE_CMD[*]} -f ${COMPOSE_FILE} logs --tail 50"
exit 1
