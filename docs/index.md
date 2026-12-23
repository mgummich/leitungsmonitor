# Leitungsmonitor für O₂ Kabel mit FRITZ!Box & DS-Lite

**Leitungsmonitor** ist ein schlanker, komplett abhängigkeitsfreier 24/7-Netzwerkmonitor zur Langzeitdiagnose von Paketverlust, Latenzspitzen, DNS-Aussetzern und **DS-Lite-/AFTR-Tunnelengpässen**.

!!! warning "Persönliches Projekt — Warum es dieses Tool gibt"
    Dieses Projekt wurde **ausschließlich für meinen persönlichen Anwendungsfall** entwickelt: Ich hatte an meinem privaten **O₂-Kabelanschluss mit einer FRITZ!Box und DS-Lite** immer wieder sporadische Verbindungsabbrüche, hohe Latenzen am Abend und seltsame „halb funktionierende“ Internetzustände.

    Klassische Speedtests dauern nur wenige Sekunden und übersehen kurze 15- bis 60-sekündige Paketverlust-Schübe im DS-Lite-Tunnel. Gleichzeitig wollte ich **keine FRITZ!Box-Zugangsdaten** in Drittsoftware hinterlegen und keinen schweren Monitoring-Stack (InfluxDB/Grafana/Node-Container) betreiben.

    Der Quellcode ist unter der **MIT-Lizenz** frei zugänglich, falls jemand mit genau derselben Kombination (**O₂ Kabel + FRITZ!Box + DS-Lite**) vor demselben Problem steht. Es handelt sich um ein privates Hobby-/Diagnosewerkzeug („as-is“) **ohne jegliche Verbindung zu Telefónica Germany (O₂) oder AVM (FRITZ!Box)** und ohne Anspruch auf allgemeinen Support für andere Provider.

!!! tip "Interaktive Live-Vorschau im Browser"
    Du möchtest sehen, wie das Dashboard eine typische abendliche DS-Lite-/AFTR-Überlastung und einen AFTR-Gateway-Wechsel darstellt, ohne Docker zu starten?
    👉 **[Interaktive Dashboard-Demo mit simulierten O₂-DS-Lite-Messdaten öffnen](assets/demo.html)**

---

## Das Grundproblem bei O₂ Kabel mit DS-Lite

An einem **DS-Lite-Anschluss (Dual-Stack Lite)** erhält die FRITZ!Box vom Kabelnetzbetreiber lediglich ein **natives IPv6-Präfix** — jedoch **keine eigene öffentliche IPv4-Adresse**.

Sämtlicher IPv4-Datenverkehr (viele Spiele, Sprachchats, VPNs, ältere APIs, Banking- und IoT-Dienste) muss von der FRITZ!Box in IPv6-Pakete verpackt (*IPv4-in-IPv6-Tunnel*, RFC 6333) und an ein zentrales Carrier-Grade-NAT-Gateway von O₂ — das sogenannte **AFTR-Gateway** (Address Family Transition Router, z. B. `b-vulk.bsr.telefonica.de`) — geschickt werden:

```mermaid
flowchart LR
    subgraph Heimnetz["Heimnetz (LAN)"]
        M["Leitungsmonitor<br/>(Ubuntu / Docker)"]
        FB["FRITZ!Box<br/>(10.10.10.1 / 192.168.178.1)"]
    end

    subgraph O2["O₂ Kabelnetz / Telefónica Backbone"]
        DNS1["O₂ DNS 1<br/>2a01:c30::531"]
        DNS2["O₂ DNS 2<br/>2a01:c30::530"]
        AFTR["O₂ AFTR-Gateway (CGNAT)<br/>b-vulk.bsr.telefonica.de"]
    end

    subgraph Internet["Öffentliches Internet (Cloudflare)"]
        CF6["Internet IPv6<br/>2606:4700:4700::1111"]
        CF4["Internet IPv4<br/>1.1.1.1"]
    end

    M -- "1. ICMP Ping (LAN)" --> FB
    FB -- "Natives IPv6 (DOCSIS)" --> CF6
    M -. "3. ICMPv6 direkt" .-> CF6
    FB -- "IPv6 UDP/53" --> DNS1
    FB -- "IPv6 UDP/53" --> DNS2
    M -. "4. & 5. dig AAAA (AFTR)" .-> DNS1
    M -. "4. & 5. dig AAAA (AFTR)" .-> DNS2
    FB == "IPv4-in-IPv6 DS-Lite-Tunnel" ==> AFTR
    AFTR == "CGNAT IPv4" ==> CF4
    M -. "2. ICMPv4 durch Tunnel" .-> CF4
```

Wenn abends Webseiten wie Google oder YouTube (nativ per IPv6) flüssig laden, während gleichzeitig Video-Calls, Spiele, SSH-Verbindungen oder IPv4-Webseiten einfrieren, liegt die Störung fast immer **nicht** am WLAN und **nicht** am Koaxialkabel, sondern im **DS-Lite-/AFTR-Pfad** oder bei der **DNS-Auflösung**.

---

## Die 5 parallelen Messpunkte

Alle **15 Sekunden** (konfigurierbar über `INTERVAL`) führt Leitungsmonitor fünf gezielte Proben **zeitgleich** aus:

| Nr. | Messpunkt | Standardziel | Protokoll | Was dieser Pfad beweist |
| --- | --- | --- | --- | --- |
| **1** | **FRITZ!Box** | `10.10.10.1` *(anpassbar auf `192.168.178.1`)* | 3× ICMP-Ping (0,5 s Takt) | Schließt lokale Fehler im Heimnetz (LAN, Switch, WLAN, Docker-Host) aus. |
| **2** | **Internet IPv4** | `1.1.1.1` | 3× ICMP-Ping (0,5 s Takt) | Prüft den kompletten **DS-Lite-Tunnel** über das O₂-AFTR-Gateway ins Internet. |
| **3** | **Internet IPv6** | `2606:4700:4700::1111` | 3× ICMPv6-Ping (0,5 s Takt) | Prüft die **native IPv6-Kabelstrecke** am selben Zielnetz (Cloudflare) ohne AFTR. |
| **4** | **AFTR · DNS 1** | `2a01:c30::531` | Direkte `dig`-`AAAA`-Abfrage | Prüft Antwortzeit, Erreichbarkeit und aufgelöste AFTR-IPv6 am primären O₂-DNS. |
| **5** | **AFTR · DNS 2** | `2a01:c30::530` | Direkte `dig`-`AAAA`-Abfrage | Prüft Redundanz und Konsistenz der AFTR-Auflösung am sekundären O₂-DNS. |

!!! info "Warum meine Standard-IP für `ROUTER` auf `10.10.10.1` steht"
    In meinem privaten Heimnetz läuft die FRITZ!Box unter `10.10.10.1`. Nutzt deine FRITZ!Box das AVM-Standardnetz, ändere in `compose.yaml` (bzw. `compose.host.yaml`) einfach `ROUTER: "192.168.178.1"`.

---

## Wichtigste Eigenschaften

- **Null externe Laufzeit-Abhängigkeiten:** Reines Python 3.10+ (`monitor.py`, Standardbibliothek) + eine einzige HTML-Datei (`index.html` mit Vanilla-CSS/Canvas) + Systemwerkzeuge `ping`/`ping6` und `dig`.
- **Bis zu 30 Tage Historie bei minimaler Last:** SQLite im WAL-Modus (~22 MB für 30 Tage im 15-Sekunden-Takt). Im Live-Betrieb überträgt das Dashboard per `?since=`-Delta-Polling nur **~200 Byte alle 15 Sekunden**.
- **Automatische DS-Lite-Korrelation & 1-Klick-Störungsbericht:** Zählt exakt jene Messrunden, in denen FRITZ!Box und IPv6 fehlerfrei antworten, während IPv4 ausfällt oder Pakete verliert, und erzeugt per Klick einen textfertigen Störungsbericht für O₂-Tickets.
- **AFTR-Failover-Tracking:** Protokolliert jeden Wechsel der von den O₂-DNS-Servern zurückgegebenen IPv6-Adresse für `b-vulk.bsr.telefonica.de` direkt in der Ereignistabelle.
- **Gehärteter Non-Root-Container (`UID 10001`):** Schreibgeschütztes Root-Dateisystem (`read_only: true`), `cap_drop: [ALL]`, `no-new-privileges:true`, strikte `127.0.0.1`-Bindung, `Content-Security-Policy` und CSV-Formelinjektionsschutz.

---

## Weiterführende Kapitel

- **[Installation & Betrieb](installation.md)** — Schritt-für-Schritt-Setup auf Ubuntu (24/7-Server), macOS und nativ ohne Docker, inklusive IPv6- und Netplan-Prüfung.
- **[DS-Lite Störungsdiagnose](diagnose.md)** — Wie man die fünf Spuren, Latenzkurven und KPIs liest und wasserdichte Nachweise für den Support exportiert.
- **[Konfiguration, Webhooks & Metriken](konfiguration.md)** — Alle Umgebungsvariablen, Push-Alarme (ntfy.sh, Discord, Slack, Home Assistant) und Prometheus/Grafana-Anbindung.
- **[Architektur, Sicherheit & API](architektur.md)** — Interner Aufbau, SQLite-Schema, HTTP-Endpunkte, Sicherheitsmodell und Hinweise für Entwickler & KI-Assistenten.
