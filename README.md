# Leitungsmonitor für O₂ Kabel mit DS-Lite

Schlanker, abhängigkeitsfreier Langzeitmonitor zur Eingrenzung von Paketverlust, Latenzspitzen,
DS-Lite-/AFTR-Engpässen und DNS-Aussetzern an einem **O₂-Kabelanschluss mit FRITZ!Box und DS-Lite**.

> **Persönliches Projekt & Hinweis zum Einsatzzweck:**
> Dieses Projekt ist aus meinem **eigenen, persönlichen Anwendungsfall** entstanden, weil ich an meinem
> privaten O₂-Kabelanschluss (FRITZ!Box hinter DS-Lite) wiederkehrende Verbindungsprobleme, IPv4-Aussetzer
> und Latenzspitzen hatte und sauber nachweisen wollte, ob die Ursache im lokalen Heimnetz, auf der
> Kabelstrecke (IPv6), im O₂-DS-Lite-Tunnel (AFTR `b-vulk.bsr.telefonica.de`) oder bei den O₂-DNS-Servern liegt.
>
> Der Code ist als Open Source (MIT-Lizenz) veröffentlicht, falls jemand mit demselben Setup vor dem
> gleichen Problem steht. Es handelt sich um ein privates Diagnosewerkzeug „wie besehen“ (as-is) — ohne
> Verbindung zu Telefónica Germany (O₂) oder AVM (FRITZ!Box) und ohne Anspruch auf allgemeinen Multi-ISP-Support.
> Es werden **keine** FRITZ!Box-Zugangsdaten benötigt und keine Routerprotokolle ausgelesen.

---

## Dokumentation (GitHub Pages)

Die ausführliche Dokumentation (Installationsanleitung für Ubuntu & macOS, Praxishandbuch zur
DS-Lite-Störungsdiagnose, Webhook-/Prometheus-Rezepte, Architektur-Referenz sowie eine **interaktive Live-Demo**
des Dashboards) liegt im Ordner [`docs/`](docs/index.md) und wird automatisch über **GitHub Pages** bereitgestellt.

- **GitHub Pages aktivieren:** Im GitHub-Repository unter *Settings → Pages → Build and deployment → Source* die Option **GitHub Actions** auswählen. Jeder Push auf `main` baut und veröffentlicht die Dokumentation automatisch über [`.github/workflows/pages.yml`](.github/workflows/pages.yml).

---

## Schnellstart

### Ubuntu / Linux (Empfohlen für 24/7-Dauermessung)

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
- **Zugriff auf entfernten Ubuntu-Rechner per SSH-Tunnel:**
  ```sh
  ssh -L 8787:127.0.0.1:8787 benutzer@server
  ```
  Die Oberfläche besitzt bewusst keine Anmeldung — die Portbindung daher immer auf `127.0.0.1` belassen.
- **Stoppen:** `docker compose down` (das Volume `messdaten` mit `/data/monitor.db` bleibt erhalten; **kein** `-v` angeben, solange Messdaten behalten werden sollen).

### macOS (Docker Desktop)

Projektordner öffnen, Docker Desktop starten und ausführen (oder im Finder doppelt anklicken):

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

---

## Konfiguration

Alle Parameter werden über Umgebungsvariablen (z. B. in `compose.yaml` oder `compose.host.yaml`) gesetzt:

| Variable | Standardwert | Beschreibung |
| --- | --- | --- |
| `ROUTER` | `10.10.10.1` | Lokale IP-Adresse der FRITZ!Box / des Routers (ICMP-Ping, Standard bei AVM oft `192.168.178.1`, in meinem Netz `10.10.10.1`) |
| `PING4` | `1.1.1.1` | Öffentliches IPv4-Pingziel (Cloudflare, läuft durch den DS-Lite-/AFTR-Tunnel) |
| `PING6` | `2606:4700:4700::1111` | Öffentliches IPv6-Pingziel (Cloudflare, nativer IPv6-Pfad) |
| `AFTR` | `b-vulk.bsr.telefonica.de` | Zu prüfender O₂-AFTR-Hostname (AAAA-Abfrage) |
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

> **Wichtiger Hinweis zu `ROUTER`:** Meine FRITZ!Box nutzt im Heimnetz `10.10.10.1`. Bei einer FRITZ!Box
> in Werkseinstellung einfach `ROUTER: "192.168.178.1"` in `compose.yaml` eintragen. Werden Ziele nachträglich
> geändert, erkennt Leitungsmonitor dies über die `meta`-Tabelle automatisch und markiert den Übergang im Dashboard.

---

## Funktionsumfang im Überblick

- **5 parallele Messpfade alle 15 s:** FRITZ!Box (Heimnetz), IPv4 (DS-Lite/AFTR), IPv6 (nativ) sowie beide O₂-IPv6-DNS-Server mit direkter `AAAA`-Auflösung des AFTR-Gateways.
- **Zeiträume bis 30 Tage (`1 Std.` bis `30 Tage`):** Inkrementelles `?since=`-Delta-Polling (~200 Byte pro Update) und `gzip`-Kompression für minimalen Bandbreitenbedarf (auch über SSH-Tunnel bei gestörter Leitung).
- **SLA-Kennzahlen & 1-Klick-Störungsbericht (`📋 Störungsbericht`):** Verfügbarkeit in %, Mittelwert / P95 / Max der Latenz sowie automatische Zählung **reiner DS-Lite-Engpässe** (*IPv4 gestört bei gleichzeitig intakter FRITZ!Box & IPv6*).
- **AFTR-Failover-Protokollierung:** Erkennt und protokolliert Wechsel der aufgelösten AFTR-IPv6-Adresse (`AFTR-Wechsel`).
- **Dark Mode, DNS-Latenz-Overlay & Ereignisfilter:** Systemweiter oder manueller Hell-/Dunkelmodus, zuschaltbare DNS-Kurven im Antwortzeitdiagramm und Filterung der Ereignistabelle.
- **Prometheus (`/metrics`), CSV-Export (`/messungen.csv`) & Webhooks (`ALERT_URL`):** Ohne eine einzige externe Python- oder JavaScript-Abhängigkeit.
- **Gehärteter Non-Root-Container (`UID 10001`):** `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, strikte `Content-Security-Policy` und Schutz gegen CSV-Formelinjektion.

---

## Tests & Mitwirken

Vollständige Offline-Testsuite (benötigt keinen Internetzugriff):

```sh
python3 -W error -m unittest -v
```

Siehe [`CONTRIBUTING.md`](CONTRIBUTING.md) für Projektgrenzen, [`SECURITY.md`](SECURITY.md) für das Sicherheitsmodell
und [`AGENTS.md`](AGENTS.md) für technische Architekturdetails. Lizenz: [MIT](LICENSE).
