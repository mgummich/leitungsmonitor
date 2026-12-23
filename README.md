# Leitungsmonitor für O₂ Kabel mit DS-Lite

Schlanker, abhängigkeitsfreier Langzeitmonitor zur Diagnose von Paketverlust, Latenzspitzen,
IPv4/DS-Lite-Engpässen und DNS/AFTR-Störungen an O₂-Kabelanschlüssen mit DS-Lite.
Es werden keinerlei Router-Zugangsdaten benötigt und keine Routerprotokolle ausgelesen.

## Schnellstart

### Ubuntu / Linux (Empfohlen für 24/7-Betrieb)

```sh
./start.sh
```

`start.sh` prüft automatisch die IPv6-Standardroute sowie `accept_ra` (wichtig bei Ubuntu Server + Netplan),
migriert bei Bedarf Dateirechte älterer Volumes auf den unprivilegierten Container-Benutzer (`10001:10001`),
startet den Stack und prüft die erste Messrunde.

- **Fallback ohne Docker-IPv6-Bridge (`network_mode: host`, weiterhin strikt `127.0.0.1:8787`):**
  ```sh
  ./start.sh --host-net
  ```
  *(Alternativ manuell: `docker compose up -d --build` bzw. `docker compose -f compose.host.yaml up -d --build`.)*
- **Zugriff auf entfernten Ubuntu-Server (SSH-Tunnel):**
  ```sh
  ssh -L 8787:127.0.0.1:8787 benutzer@server
  ```
  Die Oberfläche besitzt bewusst keine Anmeldung — die Portbindung daher immer auf `127.0.0.1` belassen.
- **Stoppen:** `docker compose down` (das Volume `messdaten` mit `/data/monitor.db` bleibt erhalten; **kein** `-v` angeben, solange Messdaten behalten werden sollen).

### macOS (Docker Desktop)

ZIP entpacken, Docker Desktop starten und im Projektordner ausführen (oder im Finder doppelt anklicken):

```sh
zsh Start.command
```

### Nativer Start ohne Docker (macOS / Linux)

Falls Docker Desktop auf macOS keine funktionsfähige IPv6-Route bereitstellt, läuft der Monitor direkt
auf dem Host (Voraussetzungen: Python 3.10+, `ping` / `ping6`, `dig`):

```sh
python3 monitor.py
```

Legt lokal `monitor.db` im Arbeitsverzeichnis an und lauscht auf `http://127.0.0.1:8787/` (Beenden mit `Ctrl+C`).

## Konfiguration

Alle Parameter werden über Umgebungsvariablen (z. B. in `compose.yaml` oder `compose.host.yaml`) gesetzt:

| Variable | Standardwert | Beschreibung |
| --- | --- | --- |
| `ROUTER` | `10.10.10.1` | Lokale IP-Adresse des Routers / der FRITZ!Box (ICMP-Ping) |
| `PING4` | `1.1.1.1` | Öffentliches IPv4-Pingziel (Cloudflare, läuft über DS-Lite/AFTR) |
| `PING6` | `2606:4700:4700::1111` | Öffentliches IPv6-Pingziel (Cloudflare, nativer IPv6-Pfad) |
| `AFTR` | `b-vulk.bsr.telefonica.de` | Zu prüfender AFTR-Hostname (AAAA-Abfrage) |
| `DNS1` | `2a01:c30::531` | Primärer O₂-DNS-Server (direkte AAAA-Abfrage) |
| `DNS2` | `2a01:c30::530` | Sekundärer O₂-DNS-Server (direkte AAAA-Abfrage) |
| `INTERVAL` | `15` | Messintervall in Sekunden (Minimum: `10`) |
| `DAYS` | `30` | Aufbewahrungsdauer in der SQLite-Datenbank in Tagen (Minimum: `1`) |
| `ALERT_URL` | *(leer = aus)* | Optionaler HTTP(S)-Webhook (ntfy.sh, Discord, Slack, Home Assistant, JSON) |
| `ALERT_THRESHOLD` | `3` | Aufeinanderfolgende gestörte Messrunden bis zur Alarmierung |
| `ALERT_COOLDOWN` | `300` | Mindestabstand (Sekunden) zwischen neuen Störungsmeldungen |
| `DB` | `monitor.db` (`/data/monitor.db`) | Pfad zur SQLite-Datenbank (WAL-Modus) |
| `BIND` | `127.0.0.1` (`0.0.0.0` im Bridge-Container) | Lokale Bind-Adresse des HTTP-Servers |
| `PORT` | `8787` | Port des HTTP-Servers |
| `LOG_HTTP` | `0` | Bei `1` werden auch erfolgreiche HTTP-200-Abrufe geloggt |

> **Automatische Zielwechsel-Erkennung:** Werden Ziel-IPs oder `AFTR` über einer bestehenden Datenbank
> geändert, erkennt Leitungsmonitor dies anhand der `meta`-Tabelle und blendet im gewählten Zeitfenster
> automatisch einen Hinweis samt Markierung im Diagramm ein.

## Dashboard-Funktionen & Auswertung

Alle `INTERVAL` Sekunden laufen **parallel** fünf Messungen:

1. **FRITZ!Box (`ROUTER`)** — 3 ICMP-Pings im Abstand von 0,5 s
2. **Internet IPv4 (`PING4`)** — 3 ICMP-Pings über den DS-Lite-Tunnel
3. **Internet IPv6 (`PING6`)** — 3 ICMP-Pings nativ über IPv6
4. **AFTR · DNS 1 (`DNS1`)** — direkte `dig`-AAAA-Abfrage für `AFTR`
5. **AFTR · DNS 2 (`DNS2`)** — direkte `dig`-AAAA-Abfrage für `AFTR`

### Highlights der Oberfläche

- **Zeiträume bis 30 Tage (`1 Std.`, `6 Std.`, `24 Std.`, `7 Tage`, `30 Tage`):** Schnelles inkrementelles Delta-Polling (`?since=`) überträgt im Live-Betrieb nur neue Messpunkte (~200 Byte alle 15 s).
- **Kennzahlen (KPI-Karten) & 1-Klick-Störungsbericht (`📋 Störungsbericht`):** Berechnet Verfügbarkeit in %, Mittelwert / P95 / Maximum der Antwortzeiten sowie **reine DS-Lite-Engpässe** (*IPv4 gestört bei zeitgleich intaktem Router & IPv6*) und kopiert einen versandfertigen Textbericht für O₂-Störungstickets in die Zwischenablage.
- **AFTR-Failover-Erkennung:** Zeigt die aufgelöste IPv6-Adresse des AFTR-Gateways an und protokolliert IP-Wechsel (`AFTR-Wechsel`) direkt in der Ereignistabelle.
- **Interaktive Filter, DNS-Latenz-Overlay & Dark Mode:** Ereignisse lassen sich nach Messpunkt und Befundart filtern, DNS-Antwortzeiten optional im Latenzdiagramm einblenden (`+ DNS-Latenz`) und das Design folgt dem Systemmodus oder dem Umschalter (`☀ Hell` / `☾ Dunkel`).

## HTTP-Endpunkte & Sicherheit

- `GET /` — Web-Dashboard (`index.html`, strikte `Content-Security-Policy`)
- `GET /data?h=1|6|24|168|720[&since=<unix_ts>]` — JSON-Zeitreihen (Delta-Polling + `gzip`)
- `GET /messungen.csv?h=1|6|24|168|720` — CSV-Export (`;`-getrennt, UTF-8 mit BOM, Formelinjektionsschutz)
- `GET /metrics` — Prometheus-Metriken (`leitungsmonitor_target_up`, `leitungsmonitor_target_rtt_ms`, `leitungsmonitor_target_loss_percent`, `leitungsmonitor_healthy`) für Grafana / Home Assistant / Uptime Kuma
- `GET /health` (`HEAD /health`) — `200` bei aktueller Messung (`< 3 × INTERVAL`), sonst `503`

Der Container läuft **unprivilegiert als Benutzer `10001:10001`** (Non-Root) mit `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true` sowie automatischer Log-Rotation.

## Tests & Entwicklung

Vollständige Offline-Testsuite (ohne Netzwerkzugriff):

```sh
python3 -W error -m unittest -v
```

Architekturdetails, Datenformate und Konventionen für Entwickler und KI-Assistenten sind in `AGENTS.md` dokumentiert.
