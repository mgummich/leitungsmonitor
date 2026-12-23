# Architektur, Sicherheit & API-Referenz

Dieses Kapitel dokumentiert den technischen Aufbau von Leitungsmonitor für Entwickler, technisch Interessierte und KI-Assistenten (ergänzend zu `AGENTS.md` im Repository-Wurzelverzeichnis).

---

## 1. Designprinzipien

1. **Zero External Dependencies:**
   Weder `pip install` noch `npm install` zur Laufzeit. Weniger Abhängigkeiten bedeuten keine Supply-Chain-Risiken, keine kaputten Builds nach Jahren und einen winzigen Ressourcenverbrauch im 24/7-Dauerbetrieb.
2. **Kompakte, abwärtskompatible Datenhaltung:**
   30 Tage Messung im 15-Sekunden-Takt entsprechen `172.800` Messrunden (`864.000` Einzelproben). Durch kompakte JSON-Arrays je Zeitstempel bleibt die SQLite-Datei bei rund **22 MB** und kommt ohne externe Zeitreihendatenbank aus.
3. **Schnelle Reaktion auch über langsame Verbindungen:**
   Vorgespeicherte JSON-Fragmente werden beim Abruf von `/data` ohne erneutes `json.loads()`/`json.dumps()`-Decoding in Python zusammengefügt (~40 ms für volle 30 Tage), mit `gzip` komprimiert (~590 KB) und danach per `?since=` inkrementell aktualisiert (~200 Byte alle 15 s).

---

## 2. Datenfluss im Laufzeitbetrieb

```mermaid
sequenceDiagram
    participant C as Collector (5 Threads)
    participant OS as ping / ping6 / dig
    participant DB as SQLite (WAL-Modus)
    participant H as ThreadingHTTPServer
    participant UI as Browser (index.html)

    loop Alle INTERVAL Sekunden (Standard: 15 s)
        C->>OS: 5 parallele Subprozesse (LC_ALL=C, Timeout 5 s)
        OS-->>C: stdout + stderr (SIGINT-Flush bei Timeout)
        C->>DB: INSERT sample + DELETE t < now - DAYS*86400
        C->>C: Update in-memory _last_values & AlertTracker
    end

    UI->>H: Initialer Abruf GET /data?h=168 (Accept-Encoding: gzip)
    H->>DB: SELECT t, v FROM samples WHERE t >= cutoff
    DB-->>H: Rohe JSON-Zeilen (kein Re-Parsing)
    H-->>UI: Gzip-JSON (rows + total + config_changed_at)

    loop Alle 15 s (nur wenn Browser-Tab sichtbar)
        UI->>H: Delta-Poll GET /data?h=168&since=<last_ts>
        H->>DB: SELECT t, v WHERE t > since + COUNT(*)
        H-->>UI: ~200 Byte Delta + total (Self-Healing-Check)
    end
```

---

## 3. SQLite-Datenbankschema

Die Datenbank läuft mit `PRAGMA journal_mode = WAL`, `PRAGMA synchronous = NORMAL` und `PRAGMA busy_timeout = 5000`, sodass parallele HTTP-Lesezugriffe niemals den schreibenden Collector blockieren.

```sql
CREATE TABLE IF NOT EXISTS samples(t INTEGER PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
```

### Aufbau von `samples`

- **`t` (`INTEGER PRIMARY KEY`):** Unix-Epoch-Zeitstempel der Messrunde in Sekunden (UTC).
- **`v` (`TEXT`):** Kompaktes JSON-Array mit exakt **5 Einträgen** in fester Reihenfolge (`[ROUTER, PING4, PING6, DNS1, DNS2]`):
  ```json
  [
    ["OK", 0.85, 0, ""],
    ["Verlust", 28.4, 33, ""],
    ["OK", 13.1, 0, ""],
    ["OK", 11, null, "2a01:c30::1"],
    ["OK", 12, null, "2a01:c30::1"]
  ]
  ```
- Jedes der 5 Tupel besitzt das Format **`[status, ms, loss, answer]`**:
  - `status` (`string`): `"OK"`, `"Verlust"`, `"Timeout"`, `"Keine Route"`, `"Messfehler"`, `"Kein AAAA"` oder ein DNS-RCODE (`"SERVFAIL"`, `"NXDOMAIN"`, `"REFUSED"`, …).
  - `ms` (`number | null`): Mittlere Antwortzeit beantworteter Pings in ms (auf 2 Nachkommastellen gerundet) bzw. `dig`-Abfragezeit in ms; `null`, falls keine Antwort eintraf.
  - `loss` (`integer | null`): Paketverlust in Prozent (`0`, `33`, `67`, `100`) bei ICMP-Zielen; `null` bei lokalen Messfehlern/fehlender Route sowie bei DNS-Zielen.
  - `answer` (`string`): Kanonisch normalisierte (`ipaddress.IPv6Address`), deduplizierte und alphabetisch sortierte `AAAA`-Adressen (leerzeichengetrennt) bei DNS-Zielen; `""` bei ICMP-Zielen. Die Sortierung verhindert Fehlalarme durch DNS-Round-Robin-Rotation.

### Aufbau von `meta`

| Schlüssel (`k`) | Beispielwert (`v`) | Zweck |
| --- | --- | --- |
| `config` | `{"targets":[...],"host":"..."}` | Aktiver Konfigurations-Fingerabdruck beim Start. |
| `prev_config` | `{"targets":[...],"host":"..."}` | Vorherige Konfiguration (falls über nicht-leerer DB geändert). |
| `config_changed_at` | `"1700001234"` | Unix-Zeitstempel des letzten Zielwechsels über bestehenden Daten (`"0"`, falls unverändert). |

---

## 4. HTTP-API-Referenz

Alle Endpunkte unterstützen `GET` sowie `HEAD` und setzen strikte Sicherheits-Header (`Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`).

### `GET /`
Liefert `index.html` aus einem `(mtime_ns, size)`-gecachten Speicherpuffer inklusive strikter `Content-Security-Policy`.

### `GET /data?h=<1|6|24|168|720>[&since=<unix_ts>]`
Liefert Zeitreihen und Metadaten als `application/json; charset=utf-8` (ab 1 KB automatisch `gzip`-komprimiert, sofern `Accept-Encoding: gzip` gesendet wird). Unbekannte `h`-Werte fallen sicher auf `1` zurück.

```json
{
  "rows": [[1700000015, [["OK", 0.9, 0, ""], ["OK", 14.2, 0, ""], ["OK", 12.8, 0, ""], ["OK", 11, null, "2a01:c30::1"], ["OK", 12, null, "2a01:c30::1"]]]],
  "labels": ["FRITZ!Box", "Internet IPv4", "Internet IPv6", "AFTR · DNS 1", "AFTR · DNS 2"],
  "targets": ["10.10.10.1", "1.1.1.1", "2606:4700:4700::1111", "2a01:c30::531", "2a01:c30::530"],
  "host": "b-vulk.bsr.telefonica.de",
  "step": 15,
  "now": 1700000015,
  "total": 240,
  "config_changed_at": 0
}
```

- Ohne `since`: `rows` enthält sämtliche Messpunkte mit `t >= now - h * 3600`.
- Mit `since`: `rows` enthält nur neue Messpunkte mit `t > since` innerhalb des Fensters, während `total` stets die **Gesamtanzahl** aller Proben im Zeitfenster `[now - h*3600, now]` angibt. Weicht nach dem clientseitigen Zusammenführen `rows.length` von `total` ab (z. B. nach externem Datenbank-Reset), lädt das Frontend selbstheilend das gesamte Fenster neu.

### `GET /messungen.csv?h=<1|6|24|168|720>`
Liefert alle Einzelproben des Zeitfensters als `;`-getrenntes CSV (`UTF-8` mit BOM `utf-8-sig` und `Content-Disposition: attachment`). Zellen, die mit `=`, `+`, `-`, `@`, `\t` oder `\r` beginnen, werden mit führendem `'` entschärft (Schutz vor Spreadsheet-Formelinjektion).

### `GET /metrics`
Prometheus-Metriken (`text/plain; version=0.0.4; charset=utf-8`), bedient direkt aus dem letzten In-Memory-Messergebnis.

### `GET /health`
Gibt HTTP `200` (Body: Zeitstempel `last`) zurück, sobald mindestens eine Messung vorliegt und `(now - last) < 3 * STEP` gilt — andernfalls HTTP `503`.

---

## 5. Sicherheits- & Plattform-Details

- **Non-Root-Container (`UID/GID 10001`):**
  `Dockerfile` führt Python als unprivilegierten Benutzer `monitor` (`10001:10001`) aus. Über `net.ipv4.ping_group_range=0 2147483647` nutzt Linux `iputils-ping` unprivilegierte `SOCK_DGRAM`-ICMP-Sockets sowohl für IPv4 (`IPPROTO_ICMP`) als auch für IPv6 (`IPPROTO_ICMPV6`), ganz ohne Root-Rechte und mit `no-new-privileges:true`.
- **Schutz vor CLI-Injection & SSRF:**
  Alle Ziel-IPs werden beim Start über `ipaddress.ip_address()` kanonisiert, `AFTR` gegen ein striktes RFC-1123-Regex geprüft (kein führendes `-` möglich), Subprozesse ausschließlich ohne Shell (`Popen([...])`) gestartet und `ALERT_URL` auf `http://` bzw. `https://` beschränkt.
- **macOS `ping6` vs. Linux `iputils-ping`:**
  Unter Linux akzeptiert `ping -W <Sekunden>` ein Antwort-Timeout für IPv4 und IPv6. Unter macOS akzeptiert IPv4-`ping` `-W <Millisekunden>`, während BSD-`ping6` **gar keine** `-W <Timeout>`-Option besitzt (`-W` ist dort ein boolesches Flag für alte ICMPv6-Node-Information-Abfragen!). `_ping_args()` trennt beide Plattformen sauber.
- **`SIGINT`-Flush vor `SIGKILL`:**
  Überschreitet ein `ping`/`ping6`-Prozess das Zeitlimit (5 s), sendet `command()` zuerst `SIGINT` (0,3 s Gnadenfrist), damit bereits empfangene Teil-Antworten aus dem C-Stdio-Puffer ausgegeben werden und 33 % / 67 % Paketverlust korrekt statt 100 % Timeout erkannt werden.
- **Paketfreier IPv6-Routen-Vorabtest:**
  Vor jedem IPv6-Subprozess führt `sample()` ein `connect((ip, 53))` auf einem `AF_INET6`/`SOCK_DGRAM`-UDP-Socket aus. Dieser Systemaufruf versendet **null Netzwerkpakete**, prüft synchron die Kernel-Routingtabelle und bricht in Containern ohne IPv6 sofort mit `"Keine Route"` ab, statt hängende Subprozesse zu erzeugen.

---

## 6. Tests & Weiterentwicklung

Die Offline-Testsuite benötigt keinerlei Netzwerkzugriff und prüft mit `-W error` auch auf nicht geschlossene Datei-/SQLite-Handles:

```sh
python3 -W error -m unittest -v
bash -n start.sh
zsh -n Start.command
```
