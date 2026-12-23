# Konfiguration, Webhooks & Prometheus

Leitungsmonitor wird vollständig über **Umgebungsvariablen** konfiguriert (in `compose.yaml`, `compose.host.yaml` oder beim direkten Aufruf vor `python3 monitor.py`). Es gibt keine versteckten Konfigurationsdateien.

---

## 1. Alle Umgebungsvariablen

| Variable | Standardwert | Gültige Werte | Beschreibung |
| --- | --- | --- | --- |
| `ROUTER` | `10.10.10.1` | IPv4- oder IPv6-Literal | Lokale IP der FRITZ!Box / des Heimrouters. *(Bei AVM-Standardnetz auf `192.168.178.1` setzen!)* |
| `PING4` | `1.1.1.1` | IPv4-Literal | Öffentliches IPv4-Pingziel durch den DS-Lite-Tunnel (z. B. `1.1.1.1`, `9.9.9.9`, `8.8.8.8`). |
| `PING6` | `2606:4700:4700::1111` | IPv6-Literal | Öffentliches IPv6-Pingziel über natives IPv6 (z. B. Cloudflare `2606:4700:4700::1111` oder Quad9 `2620:fe::fe`). |
| `AFTR` | `b-vulk.bsr.telefonica.de` | RFC-1123-Hostname | FQDN des O₂-AFTR-Gateways für die DNS-`AAAA`-Prüfung (steht in der FRITZ!Box unter *Internet → Online-Monitor*). |
| `DNS1` | `2a01:c30::531` | IPv6- oder IPv4-Literal | Primärer O₂-DNS-Resolver (aus der FRITZ!Box-Übersicht *Genutzte DNS-Server*). |
| `DNS2` | `2a01:c30::530` | IPv6- oder IPv4-Literal | Sekundärer O₂-DNS-Resolver. |
| `INTERVAL` | `15` | Ganzzahl `>= 10` | Abstand zwischen zwei Messrunden in Sekunden. Werte unter `10` werden automatisch auf `10` begrenzt. |
| `DAYS` | `30` | Ganzzahl `>= 1` | Aufbewahrungsdauer in Tagen. Ältere Proben werden automatisch aus der SQLite-Datenbank bereinigt. |
| `ALERT_URL` | *(leer)* | `http://...` oder `https://...` | Optionaler Webhook-Endpunkt für Push-Benachrichtigungen bei Störung & Entwarnung. |
| `ALERT_THRESHOLD` | `3` | Ganzzahl `>= 1` | Anzahl aufeinanderfolgender gestörter Runden, bevor ein Alarm ausgelöst wird (`3 × 15 s = 45 s`). |
| `ALERT_COOLDOWN` | `300` | Ganzzahl `>= 0` | Mindestwartezeit in Sekunden zwischen zwei neuen Störungsalarmen. |
| `DB` | `monitor.db` | Dateipfad | Pfad zur SQLite-Datenbank (im Container `/data/monitor.db`). |
| `BIND` | `127.0.0.1` | IP-Adresse | Lokale Bind-Adresse des HTTP-Servers (`0.0.0.0` innerhalb des isolierten Bridge-Containers, `127.0.0.1` bei `compose.host.yaml`). |
| `PORT` | `8787` | `1..65535` | TCP-Port des HTTP-Servers. |
| `LOG_HTTP` | `0` | `0`, `1`, `true`, `yes` | Aktiviert bei `1` Access-Logs auch für reguläre HTTP-200-Abrufe (Fehler `>= 400` werden immer geloggt). |

### Eigenen O₂-AFTR-Hostnamen in der FRITZ!Box nachschlagen

Je nach Region / Bundesland weist O₂ unterschiedliche regionale AFTR-Gateways zu (in meinem Fall `b-vulk.bsr.telefonica.de`). Du findest deinen genauen AFTR-Namen ohne Zusatztools direkt in der FRITZ!Box-Oberfläche:

1. **`http://fritz.box`** öffnen → **Internet → Online-Monitor**.
2. Unter **IPv4** steht z. B.: `FRITZ!Box verwendet einen DS-Lite-Tunnel · AFTR-Gateway: <hostname>` (oder eine IPv6-Adresse; unter *System → Ereignisse → Internetverbindung* steht beim Verbindungsaufbau ebenfalls der Name bzw. die DNS-Server `2a01:c30::...`).
3. Diesen Hostnamen bei Bedarf in `compose.yaml` unter `AFTR` eintragen und `./start.sh` ausführen.

### Was passiert beim nachträglichen Ändern von Zielen?

Die Tabelle `samples` speichert Messwerte platzsparend positionsbasiert (Index `0..4`). Damit alte Messreihen nach einer Zieländerung nicht unbemerkt unter neuem Namen interpretiert werden, speichert Leitungsmonitor in der SQLite-Tabelle `meta` einen Fingerabdruck aus `TARGETS` und `HOST`:

- Änderst du später eine Zieladresse über einer bereits gefüllten Datenbank, merkt sich `monitor.py` den Änderungszeitpunkt (`config_changed_at`).
- Solange das gewählte Dashboard-Zeitfenster ältere Messwerte vor der Änderung enthält, erscheint oben automatisch ein gelber Hinweisbanner sowie eine gestrichelte vertikale Markierungslinie im Latenzdiagramm.

---

## 2. Push-Benachrichtigungen per Webhook (`ALERT_URL`)

Wenn `ALERT_URL` gesetzt ist, überwacht `AlertTracker` jede Messrunde:

- **Kein Fehlalarm bei Einzel-Ausreißern:** Erst wenn mindestens `ALERT_THRESHOLD` Messrunden in Folge (Standard: `3` Runden = 45 Sekunden) Paketverlust oder Ausfälle aufweisen, wird ein **Störungs-Webhook** gesendet.
- **Lokale Einschränkungen werden ignoriert:** Graue Zustände (`Keine Route`, `Messfehler`) lösen keine Störungsalarme aus.
- **Offline-Ausfallschutz:** Fällt die gesamte Internetleitung komplett aus, kann ein externer Cloud-Webhook (wie ntfy.sh oder Discord) während des Ausfalls naturgemäß nicht erreicht werden. Leitungsmonitor merkt sich den nicht zugestellten Alarm, versucht es in den Folgerunden erneut und sendet spätestens im **Entwarnungs-Webhook** (*„Störung behoben nach ca. X s (Versand während des Ausfalls war offline blockiert)“*) die exakte Ausfalldauer nach, sobald die Leitung wieder steht! *(Ein lokaler Home-Assistant-Server im selben LAN erhält den Alarm natürlich sofort live.)*

### Konfigurationsbeispiele für `compose.yaml`

=== "ntfy.sh (Smartphone-Push)"

    ```yaml
    environment:
      ALERT_URL: "https://ntfy.sh/mein-geheimer-leitungsmonitor-kanal"
      ALERT_THRESHOLD: "3"
      ALERT_COOLDOWN: "300"
    ```
    *Erkennt `ntfy` in der URL automatisch und sendet Plain-Text inklusive `Title`-Header.*

=== "Discord Webhook"

    ```yaml
    environment:
      ALERT_URL: "https://discord.com/api/webhooks/1234567890/abcdef..."
      ALERT_THRESHOLD: "3"
    ```
    *Sendet automatisch das von Discord erwartete JSON-Format `{"content": "..."}`.*

=== "Slack Webhook"

    ```yaml
    environment:
      ALERT_URL: "https://hooks.slack.com/services/T000.../B000.../XXXX..."
      ALERT_THRESHOLD: "3"
    ```
    *Sendet automatisch `{"text": "..."}`.*

=== "Home Assistant / Generisches JSON"

    ```yaml
    environment:
      ALERT_URL: "http://10.10.10.50:8123/api/webhook/leitungsmonitor-geheim"
      ALERT_THRESHOLD: "3"
    ```
    *Sendet ein strukturiertes JSON-Objekt:*
    ```json
    {
      "event": "incident",
      "title": "Leitungsmonitor · Störung erkannt",
      "message": "Seit 3 Messrunden gestört: Internet IPv4: Timeout (100%)",
      "timestamp": 1700000045,
      "host": "b-vulk.bsr.telefonica.de",
      "targets": ["10.10.10.1", "1.1.1.1", "2606:4700:4700::1111", "2a01:c30::531", "2a01:c30::530"]
    }
    ```

---

## 3. Prometheus & Grafana (`/metrics`)

Unter `http://127.0.0.1:8787/metrics` stellt Leitungsmonitor aktuelle Metriken im **Prometheus Text Exposition Format (0.0.4)** bereit — direkt aus dem Arbeitsspeicher (`_last_values`), ohne bei jedem Scrape die SQLite-Datenbank abzufragen.

### Bereitgestellte Metriken

| Metrikname | Typ | Labels | Beschreibung |
| --- | --- | --- | --- |
| `leitungsmonitor_healthy` | `gauge` | — | `1`, wenn letzte Messung jünger als `3 × INTERVAL` ist, sonst `0`. |
| `leitungsmonitor_last_sample_timestamp_seconds` | `gauge` | — | Unix-Zeitstempel (Sekunden) der letzten gespeicherten Messrunde. |
| `leitungsmonitor_collection_interval_seconds` | `gauge` | — | Konfiguriertes Messintervall (`INTERVAL`). |
| `leitungsmonitor_config_changed_timestamp_seconds` | `gauge` | — | Zeitstempel des letzten Zielwechsels über bestehender Datenbank (`0`, falls unverändert). |
| `leitungsmonitor_target_up` | `gauge` | `index`, `label`, `target`, `type` | `1` bei Status `OK`, `0` bei Verlust, Fehler oder Nicht-Messbarkeit. |
| `leitungsmonitor_target_degraded` | `gauge` | `index`, `label`, `target`, `type` | `1` bei Teil-Paketverlust (`Verlust`), sonst `0`. |
| `leitungsmonitor_target_rtt_ms` | `gauge` | `index`, `label`, `target`, `type` | Mittlere Antwortzeit in Millisekunden (wird bei unbeantworteten Proben ausgelassen). |
| `leitungsmonitor_target_loss_percent` | `gauge` | `index`, `label`, `target`, `type` | Paketverlust in Prozent (`0`, `33`, `67`, `100`) für `type="icmp"`. |

### Beispiel für `prometheus.yml` (auf demselben Ubuntu-Host)

```yaml
scrape_configs:
  - job_name: "leitungsmonitor"
    scrape_interval: 15s
    static_configs:
      - targets: ["127.0.0.1:8787"]
```

### Nützliche PromQL-Abfrage für DS-Lite-Engpässe

Zeigt `1`, sobald FRITZ!Box und IPv6 erreichbar sind, IPv4 durch den DS-Lite-Tunnel aber gestört ist:

```promql
(leitungsmonitor_target_up{index="0"} == 1)
and on() (leitungsmonitor_target_up{index="2"} == 1)
and on() (leitungsmonitor_target_up{index="1"} == 0)
```
