# DS-Lite & O₂ Störungsdiagnose (Praxishandbuch)

Dieses Kapitel beschreibt, wie sich aus dem Zusammenspiel der fünf Messspuren die **tatsächliche Störungsursache** an einem O₂-Kabelanschluss mit FRITZ!Box und DS-Lite ablesen lässt.

---

## 1. Warum Korrelation entscheidend ist

Ein einzelner verlorener ICMP-Ping beweist für sich genommen **keinen** Anschlussausfall — öffentliche Anycast-Server wie `1.1.1.1` dürfen ICMP bei Lastspitzen depriorisieren.

Aussagekräftig wird die Messung erst durch die **zeitgleiche Korrelation** aller fünf Pfade im 15-Sekunden-Raster über Stunden und Tage:

- `1.1.1.1` (IPv4) und `2606:4700:4700::1111` (IPv6) liegen im **selben Zielnetz (Cloudflare)**, nehmen ab der FRITZ!Box aber zwei völlig unterschiedliche Wege durch das O₂-Netz:
  - **IPv6** läuft nativ über das Kabelsegment direkt ins Peering.
  - **IPv4** muss durch das **O₂-AFTR-Gateway (`b-vulk.bsr.telefonica.de`)** getunnelt und per Carrier-Grade-NAT übersetzt werden.

---

## 2. Fehlermuster-Matrix

| FRITZ!Box | Internet IPv4 | Internet IPv6 | AFTR · DNS 1 & 2 | Diagnose / Wahrscheinlichste Ursache |
| :---: | :---: | :---: | :---: | --- |
| 🟢 `OK` | 🔴 `Timeout` / 🟠 `Verlust` | 🟢 `OK` | 🟢 `OK` | **Klassischer DS-Lite-/AFTR-Engpass:** Heimnetz, Koaxialkabel und natives IPv6 sind intakt. Die Störung liegt im IPv4-Tunnel bzw. CGNAT/AFTR-Gateway von O₂ (typisch in den Abendstunden 19–23 Uhr). |
| 🟢 `OK` | 🟢 `OK` (Latenz >> IPv6) | 🟢 `OK` (niedrige ms) | 🟢 `OK` | **AFTR-Überlastung / Bufferbloat im Tunnel:** IPv6 bleibt stabil bei z. B. 12–15 ms, während IPv4 auf 80–250 ms ansteigt. |
| 🟢 `OK` | 🔴 `Timeout` / 🟠 `Verlust` | 🔴 `Timeout` / 🟠 `Verlust` | 🔴 `Timeout` / 🟠 | **Kompletter Anschluss- oder DOCSIS-Ausfall:** Die FRITZ!Box selbst antwortet im LAN perfekt, aber weder IPv6 noch IPv4 kommen durch (Rückkanalstörer, CMTS-/Segmentausfall, Modem-Resync). |
| 🟢 `OK` | 🟢 / 🟠 | 🟢 `OK` | 🔴 `Timeout` / `SERVFAIL` (beide!) | **Störung der O₂-DNS-Resolver:** Natives IPv6 ins Internet steht, aber beide O₂-Resolver (`2a01:c30::531` / `::530`) antworten nicht oder liefern Fehlercodes. Führt im Alltag zu „Webseite nicht gefunden“ trotz bestehender Leitung. |
| 🟢 `OK` | 🟠 kurzer Aussetzer | 🟢 `OK` | 🔄 `AFTR-Wechsel` | **AFTR-Gateway-Failover bei O₂:** Die DNS-Abfrage für `b-vulk.bsr.telefonica.de` liefert plötzlich eine neue IPv6-Zieladresse. Laufende IPv4-NAT-Sessions über das alte Gateway können dabei kurz abreißen. |
| 🔴 `Timeout` / 🟠 `Verlust` | 🔴 / 🟠 | 🔴 / 🟠 | 🔴 / 🟠 | **Lokales Heimnetzproblem:** Bereits die Strecke vom Messrechner zur FRITZ!Box ist gestört (WLAN-Abbruch, defektes Patchkabel, Energiesparmodus, Neustart der FRITZ!Box) — **kein** Beleg für eine O₂-Netzstörung! |
| 🟢 `OK` | 🟢 `OK` | ⚪ `Keine Route` / `Messfehler` | ⚪ `Keine Route` | **Lokale Container-/Host-Einschränkung:** Dem Messcontainer fehlt IPv6-Routing oder Socket-Berechtigung. Grau markierte Proben fließen **nicht** als Ausfall in die Verfügbarkeitsquote oder Webhook-Alarme ein. |

---

## 3. Kennzahlen (KPI-Karten) verstehen

Oberhalb der Verfügbarkeitsbalken berechnet das Dashboard vier Echtzeit-Kennzahlen für den gewählten Zeitraum (`1 Std.`, `6 Std.`, `24 Std.`, `7 Tage` oder `30 Tage`):

1. **IPv4 / DS-Lite:**
   - Prozentuale Verfügbarkeit (`OK`-Proben geteilt durch alle *messbaren* Proben; graue `Keine Route`/`Messfehler`-Zeiten werden fair herausgerechnet).
   - `Ø` (Mittelwert), `P95` (95.-Perzentil — blendet seltene Einzel-Ausreißer aus und zeigt die typische Spitzenlast) sowie `Max` (höchster gemessener Runden-Mittelwert in ms).
2. **IPv6 Nativ:**
   - Dieselben Verfügbarkeits- und Latenzwerte für den direkten IPv6-Pfad als Referenzlinie zum Vergleich mit IPv4.
3. **DS-Lite-Engpass:**
   - Zählt **ausschließlich** Messrunden, in denen zeitgleich gilt:
     `FRITZ!Box == OK` **UND** `Internet IPv6 == OK` **UND** `Internet IPv4 == Verlust oder Fehler`.
   - Rechnet die Probenzahl direkt in betroffene Gesamtzeit um (z. B. `24 Proben · ca. 6,0 Min.`). Diese Zahl ist das stärkste Argument gegenüber dem technischen Support, wenn behauptet wird, „das Modem sei doch synchron“ oder „es liege am Heimnetz“.
4. **O₂ DNS & AFTR:**
   - Kombinierte Erfolgsquote beider O₂-DNS-Server, aktuell aufgelöste AFTR-IPv6-Adresse sowie Anzahl beobachteter `AFTR-Wechsel` im Zeitfenster.

---

## 4. Diagramme & Filter optimal nutzen

- **Verfügbarkeitsbalken (`Erreichbarkeit`):**
  Auf langen Zeiträumen (`7 Tage`, `30 Tage`) fasst ein einzelner Bildschirm-Pixel mehrere Messrunden zusammen. Leitungsmonitor färbt jeden Pixel nach dem **schwersten Befund** in diesem Pixel-Intervall (`Fehler` > `Verlust` > `Nicht messbar` > `OK`). Dadurch geht selbst im 30-Tage-Überblick kein einziger kurzer Aussetzer optisch unter!
- **Antwortzeit-Diagramm (`+ DNS-Latenz`):**
  Auf `7 Tage` und `30 Tage` zeichnet das Diagramm pro Pixelspalte sowohl die **mittlere Antwortzeit** (durchgezogene Linie) als auch ein halbtransparentes **Min–Max-Spitzenband**. So bleiben kurzzeitige Latenzspitzen auf 150+ ms sichtbar, ohne die Grundlinie zu verdecken. Über den Button **`+ DNS-Latenz`** lassen sich zusätzlich die Antwortzeiten von `AFTR · DNS 1` und `DNS 2` einblenden.
- **Ereignistabelle & Filter (`Ereignisse`):**
  Aufeinanderfolgende gleiche Störungsbefunde werden zu einer Ereignisgruppe mit Startzeit (`Erstmals`), Endzeit (`Zuletzt`) und Anzahl betroffener Messrunden (`Proben`) zusammengefasst. Über die Dropdowns lässt sich gezielt nach Messpunkt (z. B. nur `Internet IPv4` oder `AFTR-Endpunkt`) und Befundart (`Nur Fehler`, `Nur Paketverlust`, `AFTR-Wechsel`) filtern.

---

## 5. Nachweise für ein O₂-Störungsticket aufbereiten

Wenn du eine Störung meldest, helfen präzise Zeitfenster und die Trennung zwischen Heimnetz, IPv6 und DS-Lite-Tunnel enorm:

1. **Zeitraum wählen:** Im Dashboard z. B. auf **`7 Tage`** oder **`24 Std.`** schalten.
2. **Kurzbericht kopieren (`📋 Störungsbericht`):**
   Ein Klick kopiert eine strukturierte Textzusammenfassung (lokale Zeit + UTC, Verfügbarkeit & P95-Latenzen je Ziel, Anzahl reiner DS-Lite-Störungen, beobachtete AFTR-Gateways und die letzten 15 Ereignisblöcke) direkt in die Zwischenablage — ideal für Ticketformulare oder Forenbeiträge.
3. **Rohdaten als CSV sichern (`↓ CSV-Export`):**
   Lädt `messungen-<Stunden>h.csv` herunter (`;`-getrennt, UTF-8 mit BOM — öffnet sich in deutschem Microsoft Excel, LibreOffice Calc und Apple Numbers sofort mit korrekten Spalten und Umlauten). Alle Zeitstempel im CSV sind eindeutig in **UTC (ISO-8601)** angegeben und enthalten Paketverlust in Prozent sowie die exakt zurückgegebenen `AAAA`-IPv6-Adressen des AFTR-Gateways.
