# Installation & Betrieb

Für eine aussagekräftige Langzeitmessung sollte der Monitor **rund um die Uhr (24/7)** auf einem per **LAN-Kabel** an die FRITZ!Box angeschlossenen Rechner laufen (z. B. Ubuntu-Homeserver, Mini-PC oder Raspberry Pi). Über WLAN gemessene Paketverluste spiegeln oft Funkstörungen statt Leitungsstörungen wider.

---

## 1. Ubuntu / Linux mit Docker Compose (Empfohlen)

### Voraussetzungen auf dem Ubuntu-Host

1. **Docker Engine & Compose Plugin** — idealerweise das offizielle **Docker CE 27+** (`docker-ce` & `docker-compose-plugin`), da Docker ab Version 27 IPv6-Bridge-Netze (`enable_ipv6: true`) automatisch mit einem ULA-Subnetz und `ip6tables`-NAT66 versorgt.
2. **Funktionierendes IPv6 auf dem Host:** Die FRITZ!Box verteilt im Heimnetz per SLAAC / Router Advertisement ein öffentliches `/64`-IPv6-Präfix.

Vor dem ersten Start gegebenenfalls in `compose.yaml` die lokale IP der FRITZ!Box anpassen (Standard im Repository ist mein Heimnetz `10.10.10.1`; AVM-Werkseinstellung ist `192.168.178.1`):

```yaml
    environment:
      ROUTER: "192.168.178.1"   # Eigene FRITZ!Box-IP eintragen
```

### Start über `start.sh`

```sh
./start.sh
```

Was `start.sh` automatisch erledigt:

1. Prüft, ob Docker und Docker Compose laufen.
2. Prüft die globale IPv6-Standardroute des Linux-Hosts (`ip -6 route show default`).
3. Prüft auf **Ubuntu Server** die Kernel-Einstellung `accept_ra` (siehe Warnhinweis unten).
4. Baut das Container-Image und migriert bei einem Upgrade älterer Volumes automatisch die Dateiberechtigungen in `/data` auf den unprivilegierten Benutzer `10001:10001`.
5. Startet den Container im Hintergrund, wartet bis `/health` den Status `200` meldet (erste Messrunde gespeichert) und prüft direkt, ob der Container IPv6-Ziele routen kann.

### Wichtige Besonderheit auf Ubuntu Server (`accept_ra`)

!!! warning "IPv6-Abbruch nach ~30 Minuten auf Ubuntu Server vermeiden"
    Sobald Docker mit IPv6 startet, aktiviert Docker im Linux-Kernel IPv6-Forwarding (`net.ipv6.conf.all.forwarding = 1`).
    Unter Linux gilt: Steht auf dem LAN-Interface `forwarding = 1` und `accept_ra = 1` (Kernel-Standard), **ignoriert der Kernel künftige Router Advertisements der FRITZ!Box**! Nach Ablauf der RA-Lifetime (~30 Minuten) verliert der Ubuntu-Server seine IPv6-Standardroute.

    - **Ubuntu Desktop (NetworkManager):** Setzt `accept_ra = 2` automatisch — kein Eingriff nötig.
    - **Ubuntu Server (Netplan / `systemd-networkd`):** In `/etc/netplan/*.yaml` beim LAN-Interface explizit `accept-ra: true` setzen (bzw. per `sysctl` `net.ipv6.conf.<iface>.accept_ra = 2` eintragen):

    ```yaml
    network:
      version: 2
      ethernets:
        eth0:
          dhcp4: true
          accept-ra: true
    ```

    Danach `sudo netplan apply` ausführen. `start.sh` erkennt diese Konstellation automatisch und gibt eine konkrete Warnung mit dem betroffenen Interface-Namen aus.

### Fallback: Host-Netzwerkmodus (`--host-net`)

Falls auf einem älteren Ubuntu-System das Distributionspaket `docker.io` (< Version 27) ohne `ip6tables`-NAT66 installiert ist und die drei IPv6-/DNS-Spuren im Bridge-Modus grau (`Keine Route`) bleiben, kann der Container direkt den nativen IPv6-Stack des Ubuntu-Hosts nutzen:

```sh
./start.sh --host-net
```

Dies startet `compose.host.yaml` (`network_mode: host`) und setzt gleichzeitig `BIND: "127.0.0.1"`, sodass das Web-Dashboard trotz Host-Netzwerk **ausschließlich lokal auf `127.0.0.1:8787`** erreichbar bleibt. Das Datenbank-Volume `messdaten` bleibt dabei identisch — es gehen keine Messwerte verloren.

---

## 2. Zugriff per SSH-Tunnel (Headless Ubuntu-Server)

Da das Dashboard bewusst **keine Benutzeranmeldung** besitzt, lauscht Port `8787` ausschließlich auf `127.0.0.1` des Docker-Hosts.

Von deinem Arbeitsrechner (Mac, Linux oder Windows) leitest du den Port einfach per SSH weiter:

```sh
ssh -L 8787:127.0.0.1:8787 benutzer@ubuntu-server
```

Anschließend öffnest du lokal im Browser: **`http://127.0.0.1:8787/`**

!!! note "Geringer Datenverbrauch auch bei gestörter Leitung"
    Alle Antworten ab 1 KB werden per `gzip` komprimiert (30 Tage Historie ~590 KB beim Erstladen), und laufende 15-Sekunden-Updates übertragen dank `?since=`-Delta-Polling nur **~200 Byte**. Das Dashboard bleibt damit selbst über einen langsamen oder gestörten Anschluss reaktionsschnell.

---

## 3. macOS (Docker Desktop oder Nativ)

### Variante A: Per Doppelklick / Terminal mit Docker Desktop

```sh
zsh Start.command
```

Das Skript findet `docker compose` (auch wenn `docker-compose` nur als Docker-Desktop-Plugin unter `/Applications/Docker.app/...` liegt), startet den Container und öffnet `http://127.0.0.1:8787/`, sobald die erste Messung vorliegt.

### Variante B: Nativer Start auf macOS (ohne Docker-VM)

Docker Desktop auf macOS routet IPv6 je nach Version und Host-Netzwerk nicht immer in die Linux-VM durch. Falls auf dem Mac selbst IPv6 funktioniert, im Container aber dauerhaft `Keine Route` steht:

1. Gegenprobe im macOS-Terminal:
   ```sh
   ping6 -c 3 2606:4700:4700::1111
   dig @2a01:c30::531 b-vulk.bsr.telefonica.de AAAA
   ```
2. Direktstart ohne Docker (benötigt nur macOS-Bordmittel `ping`, `ping6`, `dig` sowie Python 3.10+):
   ```sh
   ROUTER=192.168.178.1 python3 monitor.py
   ```
   Die Daten werden lokal in `./monitor.db` gespeichert; das Dashboard läuft unter `http://127.0.0.1:8787/` (Beenden mit `Ctrl+C`).

---

## 4. Checkliste nach dem ersten Start

Prüfe zunächst bei **funktionierendem Anschluss**, ob die Grundkonfiguration stimmt:

| Anzeige im Dashboard | Bedeutung | Maßnahme |
| --- | --- | --- |
| **Alle 5 Spuren grün (`OK`)** | Idealzustand: Heimnetz, DS-Lite-Tunnel, natives IPv6 und beide O₂-DNS-Server sind erreichbar. | Dauermessung laufen lassen. |
| **Nur FRITZ!Box rot (`Timeout`)** | Falsche `ROUTER`-IP oder Router blockiert ICMP. | `ROUTER` in `compose.yaml` prüfen (z. B. `192.168.178.1` statt `10.10.10.1`) und neu starten. |
| **IPv6 & beide DNS grau (`Keine Route`)** | Dem Docker-Container fehlt eine IPv6-Route. | Auf Ubuntu `./start.sh --host-net` (oder Docker CE 27+) nutzen; auf macOS nativ `python3 monitor.py` testen. |
| **Spuren grau (`Messfehler`)** | Fehlende ICMP-Rechte (`ping_group_range` / `NET_RAW`) oder fehlendes Systemwerkzeug (`dig`). | Auf Linux `sysctl net.ipv4.ping_group_range` prüfen (Standard: `0 2147483647`). |

---

## 5. Betrieb, Stoppen & Datensicherung

- **Logs einsehen:**
  ```sh
  docker compose logs --tail 50 -f
  ```
  *(Erfolgreiche HTTP-200-Polls werden standardmäßig unterdrückt, damit die Logs sauber bleiben.)*
- **Container stoppen (Messdaten behalten):**
  ```sh
  docker compose down
  ```
  !!! danger "Kein `-v` beim Stoppen verwenden!"
      `docker compose down -v` löscht das Docker-Volume `messdaten` samt der 30-Tage-Historie unwiderruflich.
- **SQLite-Datenbank sichern:**
  Am einfachsten jederzeit über den Button **`↓ CSV-Export`** im Dashboard (für `1 Std.` bis `30 Tage`) oder durch Kopieren aus dem Volume:
  ```sh
  docker compose cp monitor:/data/monitor.db ./backup-monitor.db
  ```
