# Threat Model – VideoLoad / KI Hub Video Downloader

| Feld | Wert |
|---|---|
| Repository | `hartihard/hartihard` |
| Analysierter Stand | Commit `0bb4fb6` („Add CLI tool, desktop GUI and install script“) |
| Methode | STRIDE pro Komponente und Vertrauensgrenze, Bewertung nach Eintrittswahrscheinlichkeit × Auswirkung |
| Datum | 2026-12-11 |
| Status | Erstfassung, keine Code-Änderungen vorgenommen |

---

## 1. Systemüberblick

VideoLoad lädt Videos und Audio von Plattformen wie YouTube, TikTok oder Vimeo herunter und legt sie lokal ab, z. B. als Eingabe für ComfyUI oder Fooocus. Den eigentlichen Download übernimmt die Bibliothek **yt-dlp**, Audio wird per **ffmpeg** nach MP3 konvertiert.

Es gibt drei Oberflächen, die denselben Kern nutzen:

| Komponente | Datei | Beschreibung |
|---|---|---|
| Web-App | `app.py`, `templates/index.html` | Flask-Server auf `0.0.0.0:5000`, JSON-API plus Single-Page-Frontend |
| Desktop-GUI | `gui.py` | Tkinter-Anwendung, lokal |
| CLI | `cli.py` | Terminal-Befehl `videoload` |
| Installer | `install.sh` | installiert Pakete per `pip3 --user`, legt `~/.local/bin/videoload`, einen `.desktop`-Eintrag und PATH-Eintrag in `~/.bashrc`/`~/.zshrc` an |
| Autostart | `video-downloader.service` | systemd-User-Service, startet `app.py` dauerhaft |

### 1.1 Web-API (`app.py`)

| Route | Methode | Funktion | Authentifizierung |
|---|---|---|---|
| `/` | GET | Frontend ausliefern | keine |
| `/settings` | GET | `config.json` ausgeben (inkl. absolutem Download-Pfad) | keine |
| `/settings` | POST | `download_dir` auf **beliebigen Pfad** setzen, Verzeichnis anlegen | keine |
| `/info` | POST | Metadaten einer beliebigen URL abrufen (Server-seitiger Abruf) | keine |
| `/download` | POST | Download-Job starten (eigener Thread) | keine |
| `/status/<job_id>` | GET | Job-Status | keine |
| `/file/<job_id>` | GET | heruntergeladene Datei ausliefern | keine |
| `/cleanup/<job_id>` | DELETE | Job und Datei löschen | keine |

### 1.2 Datenfluss

```
 Browser / LAN-Client ──HTTP (unverschlüsselt)──▶ Flask app.py :5000 (0.0.0.0)
                                                     │
                                                     ├─▶ config.json  (Download-Pfad)
                                                     │
                                                     └─▶ yt-dlp ──HTTPS (Zertifikatsprüfung AUS)──▶ Internet / beliebige URL
                                                             │
                                                             ├─▶ ffmpeg (Parsing/Konvertierung untrusted Media)
                                                             └─▶ Dateisystem: <download_dir>/<job_id>_<Titel>.<ext>

 Benutzer ──▶ gui.py / cli.py ──▶ yt-dlp ──▶ Internet ──▶ ~/ComfyUI/input, ~/Fooocus/inputs, ~/Videos/Downloads, eigener Pfad
```

### 1.3 Vertrauensgrenzen

| ID | Grenze | Warum relevant |
|---|---|---|
| TB1 | Netzwerk (LAN/WLAN) → Flask-Server | Server lauscht auf allen Interfaces, ohne Authentifizierung |
| TB2 | Fremde Webseite im Browser des Benutzers → `localhost:5000` | DNS-Rebinding bzw. Browser-Requests an lokale Dienste |
| TB3 | Internet (Plattformen, beliebige URLs) → yt-dlp/ffmpeg | Titel, Dateiendung, Mediendaten und Thumbnails stammen von Dritten |
| TB4 | yt-dlp → lokales Dateisystem | Dateinamen und -endungen sind teilweise fremdbestimmt |
| TB5 | Paketquellen (PyPI) → Installation | ungepinnte Abhängigkeiten |

### 1.4 Schützenswerte Werte (Assets)

| Asset | Schutzziel |
|---|---|
| Benutzerkonto / Home-Verzeichnis (Codeausführung als Benutzer) | Integrität |
| Dateisystem (Dateien anlegen/löschen, Verzeichnisse erzeugen) | Integrität, Verfügbarkeit |
| Heruntergeladene Medien (Echtheit, z. B. als KI-Trainings-/Eingabedaten) | Integrität |
| Interne Netzwerkdienste (Router, NAS, Cloud-Metadaten) | Vertraulichkeit (SSRF) |
| Rechner-Ressourcen (Disk, CPU, Bandbreite) | Verfügbarkeit |
| Informationen über das System (Benutzername, Pfade, Download-Historie) | Vertraulichkeit |

### 1.5 Angreifermodell

| Angreifer | Fähigkeiten |
|---|---|
| A1 – Gerät im selben Netz | erreicht Port 5000 direkt (öffentliches WLAN, Gäste-WLAN, kompromittiertes IoT-Gerät) |
| A2 – Bösartige Webseite | wird im Browser des Benutzers geöffnet, kann DNS-Rebinding gegen `localhost:5000` versuchen |
| A3 – Bösartiger Inhalt | kontrolliert eine Video-URL, Metadaten (Titel), Manifeste (m3u8/DASH) oder Mediendateien |
| A4 – Netzwerk-Mittelsmann (MITM) | kann TLS-Verbindungen abfangen (öffentliches WLAN, kompromittierter Proxy) |
| A5 – Lieferkette | kompromittiertes oder veraltetes PyPI-Paket |

Nicht im Scope: ein Angreifer, der bereits als Benutzer lokal Code ausführt (dann sind alle Schutzziele bereits verletzt).

---

## 2. Bedrohungen nach STRIDE

Bewertung: **Hoch** / **Mittel** / **Niedrig** (qualitativ, Wahrscheinlichkeit × Auswirkung, bezogen auf den typischen Einsatz auf einem privaten Linux-Desktop mit aktivem Autostart-Service).

### S – Spoofing (Vortäuschen einer Identität)

| ID | Bedrohung | Fundstelle | Bewertung |
|---|---|---|---|
| S1 | **TLS-Zertifikatsprüfung global deaktiviert.** `ssl._create_default_https_context = ssl._create_unverified_context` plus `nocheckcertificate: True`. Ein MITM (A4) kann sich als YouTube & Co. ausgeben und beliebige Inhalte, Metadaten und Manifeste einschleusen. Das betrifft den gesamten Python-Prozess, nicht nur yt-dlp. | `app.py:11,106,171`, `cli.py:11,69,138-139`, `gui.py:12`, `gui.py` Optionen | **Hoch** |
| S2 | Keine Authentifizierung der Web-API: jeder Client im Netz (A1) ist „der Benutzer“. | `app.py` alle Routen | **Hoch** (siehe E1) |
| S3 | Kein Host-Header-Check: nach DNS-Rebinding (A2) gilt eine fremde Seite als Same-Origin zu `localhost:5000`. | `app.py` | **Mittel** |

### T – Tampering (Manipulation)

| ID | Bedrohung | Fundstelle | Bewertung |
|---|---|---|---|
| T1 | **Download-Verzeichnis über die API frei setzbar.** `POST /settings` übernimmt `download_dir` ungeprüft und legt es mit `mkdir(parents=True)` an. Ein Angreifer (A1/A2) kann Dateien in beliebige vom Benutzer beschreibbare Verzeichnisse schreiben lassen, z. B. `~/.config/autostart/`, `~/.local/share/applications/` oder Projektordner. | `app.py:153-161`, `app.py:55-58` | **Hoch** |
| T2 | **Mögliche Kette zur Codeausführung (nicht praktisch verifiziert):** T1 + fremdbestimmte Dateiendung. yt-dlp-Versionen vor 2024.07.01 begrenzen Endungen nicht (CVE-2024-38519); Versionen vor 2026.6.9 erlauben weiterhin `.desktop`/`.url`/`.webloc` (CVE-2026-50023). Eine `.desktop`-Datei in `~/.config/autostart/` wird beim nächsten Login ausgeführt. `requirements.txt` erlaubt mit `yt-dlp>=2024.1.0` alle betroffenen Versionen. | `requirements.txt`, `app.py:74` | **Hoch** (bei alter yt-dlp-Version) |
| T3 | Manipulierte Medien durch MITM (S1): veränderte Videos/Audios landen unbemerkt in ComfyUI/Fooocus-Eingabeordnern. | alle Oberflächen | **Mittel** |
| T4 | Ungeschützte Löschfunktion `DELETE /cleanup/<job_id>`: Wer eine Job-ID kennt (z. B. aus abgefangenem Klartext-HTTP), kann die Datei löschen. Löschen ist auf vom Server erzeugte Dateinamen begrenzt. | `app.py:226-235` | **Niedrig** |
| T5 | `install.sh` schreibt in `~/.bashrc`/`~/.zshrc` und bettet `$SCRIPT_DIR` unquotiert in die `Exec=`-Zeile der `.desktop`-Datei ein. Pfade mit Leerzeichen brechen, speziell präparierte Pfade verändern den Befehl. | `install.sh:26-29,40,54-57` | **Niedrig** |

### R – Repudiation (Abstreitbarkeit)

| ID | Bedrohung | Fundstelle | Bewertung |
|---|---|---|---|
| R1 | Kein Logging von Anfragen, Client-IP, gestarteten Downloads oder Einstellungsänderungen. Missbrauch über das Netz (z. B. Änderung des Download-Pfads) ist im Nachhinein nicht nachvollziehbar. `quiet`/`no_warnings` unterdrücken zusätzlich Warnungen von yt-dlp. | `app.py` | **Mittel** |

### I – Information Disclosure (Informationsabfluss)

| ID | Bedrohung | Fundstelle | Bewertung |
|---|---|---|---|
| I1 | **SSRF über `/info` und `/download`.** Beliebige URLs werden serverseitig abgerufen, auch interne Adressen (Router-Oberfläche, NAS, `169.254.169.254` in Cloud-VMs). Über den generischen Extraktor gelangen Teile der Antwort (z. B. Seitentitel) und Fehlermeldungen zurück an den Angreifer. Mit `/download` + `/file` lassen sich interne Ressourcen ggf. vollständig herunterladen. | `app.py:164-183,186-204,216-223` | **Hoch** (bei Netz-Exposition) |
| I2 | Vollständige Exception-Texte (`str(e)`) werden an den Client zurückgegeben; sie enthalten Pfade, interne Hostnamen und Netzwerkdetails. | `app.py:137,183` | **Mittel** |
| I3 | `GET /settings` und die Startseite verraten den absoluten Download-Pfad und damit den Benutzernamen. | `app.py:142-150` | **Niedrig** |
| I4 | Unverschlüsseltes HTTP im LAN: URLs, Titel und Dateien sind für Mitlesende sichtbar. | `app.py:241` | **Niedrig** |
| I5 | Thumbnail-URL aus fremden Metadaten wird direkt als `<img src>` geladen. Der Browser des Benutzers kontaktiert dabei beliebige Drittserver (IP-/Tracking-Leak). | `templates/index.html:606` | **Niedrig** |
| I6 | Job-IDs sind 48 Bit (`uuid4().hex[:12]`) und ausreichend schwer zu erraten, werden aber im Klartext übertragen (siehe I4). | `app.py:194` | **Niedrig** |

### D – Denial of Service (Verfügbarkeit)

| ID | Bedrohung | Fundstelle | Bewertung |
|---|---|---|---|
| D1 | Unbegrenzte parallele Downloads: jede `POST /download`-Anfrage startet einen neuen Thread, ohne Rate-Limit, Warteschlange oder Obergrenze. | `app.py:203` | **Mittel** |
| D2 | Keine Größen- oder Dauerbegrenzung (`max_filesize` fehlt), Livestreams laufen unbegrenzt: die Festplatte kann vollgeschrieben werden, auch die Partition des Home-Verzeichnisses. | `app.py:99-109` | **Mittel** |
| D3 | Das `jobs`-Dictionary wächst unbegrenzt, Einträge verschwinden nur über `/cleanup`. | `app.py:68` | **Niedrig** |
| D4 | Flask-Entwicklungsserver (Werkzeug) als Dauerdienst über systemd; er ist laut Flask-Dokumentation nicht für den Produktivbetrieb gedacht. | `app.py:241`, `video-downloader.service` | **Niedrig** |
| D5 | ffmpeg verarbeitet nicht vertrauenswürdige Mediendateien; Parser-Schwachstellen in einer veralteten ffmpeg-Version können zu Absturz oder schlimmer führen. | Audio-Postprocessing | **Niedrig** |

### E – Elevation of Privilege (Rechteausweitung)

| ID | Bedrohung | Fundstelle | Bewertung |
|---|---|---|---|
| E1 | **Netzwerkzugriff wird zu Benutzerrechten.** Durch `host="0.0.0.0"` ohne Authentifizierung erhält jedes Gerät im Netz (A1) die Funktionen „beliebige URL abrufen“, „Dateien in beliebige Verzeichnisse schreiben“ und „Dateien löschen“. Durch den systemd-Autostart ist der Dienst dauerhaft aktiv, auch in fremden WLANs. Zusammen mit T1/T2 ist Codeausführung als Benutzer denkbar. | `app.py:241`, `video-downloader.service` | **Hoch** |
| E2 | Der systemd-Service hat keine Härtung (z. B. `NoNewPrivileges`, `PrivateTmp`, `RestrictAddressFamilies`, `ReadWritePaths`). Ein kompromittierter Prozess hat vollen Zugriff auf das Home-Verzeichnis. | `video-downloader.service` | **Niedrig** |
| E3 | Lieferkette: `install.sh` installiert `yt-dlp` und `flask` ohne Versionsbindung und ohne Hash-Prüfung, `requirements.txt` erlaubt verwundbare Versionen (siehe Abschnitt 3). | `install.sh:20`, `requirements.txt` | **Mittel** |

### Bewusst geprüft, aktuell kein Befund

| Thema | Ergebnis |
|---|---|
| XSS im Frontend | Dynamische Texte werden mit `esc()` bzw. `textContent` ausgegeben; `icon` und `q` stammen aus serverseitigen bzw. lokalen festen Werten. Hinweis: `esc()` maskiert keine Anführungszeichen. Bei künftiger Verwendung in HTML-Attributen ist das unsicher. |
| Path Traversal bei `/file` | `send_from_directory` verhindert Ausbruch aus `dl_dir`; der Dateiname stammt vom Server. |
| Klassisches CSRF | `request.json` verlangt in Flask ≥ 2.1 den Content-Type `application/json`; Cross-Origin-Requests mit diesem Header lösen einen CORS-Preflight aus, der fehlschlägt. DNS-Rebinding (S3) umgeht diesen Schutz jedoch. |
| `file://`-URLs | yt-dlp lehnt `file://` standardmäßig ab (Option `enable_file_urls` ist nicht gesetzt). |
| Shell-Injection | Kein `subprocess`/`os.system` im Python-Code; yt-dlp-Optionen `--exec`, `netrc_cmd` und externe Downloader (curl/aria2c) werden nicht verwendet, daher betreffen CVE-2026-26331, CVE-2026-50019 und CVE-2026-50574 die aktuelle Konfiguration nicht direkt. |
| Secrets im Repository | `.gitignore` schließt `.env` und `config.json` aus; keine Zugangsdaten im Code gefunden. Das Repository ist öffentlich. |

---

## 3. Abhängigkeiten und bekannte Schwachstellen

Quelle: Schwachstellenangaben der PyPI-JSON-API (OSV-Daten), abgefragt am 2026-12-11.

| Paket | Erlaubt laut `requirements.txt` | Relevante Advisories für den erlaubten Bereich | Empfohlene Mindestversion |
|---|---|---|---|
| yt-dlp | `>=2024.1.0` | CVE-2024-22423 (Windows, `--exec`, behoben 2024.04.09); **CVE-2024-38519** (keine Endungsbegrenzung, behoben 2024.07.01); GHSA-3v33-3wmw-3785 (behoben 2024.07.07); CVE-2026-26331 (`netrc_cmd`, behoben 2026.02.21); **CVE-2026-50023** (`.desktop`/`.url`-Dateien, behoben 2026.6.9); CVE-2026-50019, CVE-2026-50574, GHSA-69qj-pvh9-c5wg (behoben 2026.6.9); CVE-2026-55404 (behoben 2026.7.4) | `>=2026.7.4` (aktuell: 2026.12.6, ohne bekannte Advisories) |
| Flask | `>=3.0.0` | CVE-2026-27205 (fehlender `Vary: Cookie`, behoben 3.1.3). Für diese App gering relevant, da keine Sessions genutzt werden. | `>=3.1.3` |
| ffmpeg | nicht deklariert (Systempaket) | abhängig von der Distribution | aktuelle Distributionsversion |

yt-dlp muss aus zwei Gründen laufend aktualisiert werden: Sicherheitskorrekturen und Änderungen der Plattformen. Eine feste Untergrenze allein reicht nicht.

---

## 4. Risiko-Übersicht und Maßnahmen (priorisiert)

| Prio | Risiko | Maßnahme | Aufwand |
|---|---|---|---|
| 1 | E1, S2, I1, T1 | Server nur an `127.0.0.1` binden (`app.run(host="127.0.0.1", ...)`). Netzzugriff höchstens optional per Umgebungsvariable und dann nur mit Token-Authentifizierung. | gering |
| 2 | S1, T3 | Zertifikatsprüfung wieder aktivieren: `ssl._create_unverified_context`-Zeilen und `nocheckcertificate` entfernen. Für Proxy-/Sandbox-Umgebungen stattdessen das CA-Bundle per `SSL_CERT_FILE`/`REQUESTS_CA_BUNDLE` bzw. `certifi` einbinden. | gering |
| 3 | T1, T2 | `download_dir` nicht mehr frei über die API setzbar machen, sondern nur aus einer Allowlist (z. B. `~/Videos/Downloads`, ComfyUI-/Fooocus-Eingabe) oder nur über die lokale Konfigurationsdatei. Pfad mit `Path.resolve()` normalisieren und gegen erlaubte Basisverzeichnisse prüfen. | gering |
| 4 | T2, E3 | `requirements.txt` auf `yt-dlp>=2026.7.4` und `flask>=3.1.3` anheben; zusätzlich Lockfile mit Hashes (`pip-compile --generate-hashes`) und `pip install --require-hashes`. In `install.sh` `-r requirements.txt` nutzen statt ungepinnter Pakete. Regelmäßig `pip-audit` laufen lassen. | gering |
| 5 | T2 | Zusätzlich serverseitig nur Medienendungen zulassen (z. B. `mp4`, `webm`, `mkv`, `m4a`, `mp3`, `opus`) und alles andere verwerfen. | gering |
| 6 | I1 | URL-Validierung vor dem Abruf: nur `http`/`https`, Hostname auflösen und private, Loopback- und Link-Local-Adressen ablehnen (Python-Standardmodul `ipaddress`). Optional nur bekannte Plattformen zulassen (`SUPPORTED_PLATFORMS` existiert bereits, wird aber nur zur Anzeige genutzt). | mittel |
| 7 | S3 | Host-Header prüfen (nur `localhost`/`127.0.0.1:5000` akzeptieren), um DNS-Rebinding zu verhindern. | gering |
| 8 | D1, D2, D3 | Maximal N parallele Jobs (z. B. `ThreadPoolExecutor(max_workers=2)`), `max_filesize` und `match_filter` gegen Livestreams setzen, alte Jobs nach Zeit verwerfen. | gering |
| 9 | I2, R1 | Generische Fehlermeldungen an den Client, Details nur ins Log; Logging mit Zeitstempel, Client-IP, URL und Einstellungsänderungen (Python-Modul `logging`). | gering |
| 10 | D4, E2 | Für Dauerbetrieb einen WSGI-Server (z. B. waitress oder gunicorn) verwenden; systemd-Unit härten: `NoNewPrivileges=yes`, `PrivateTmp=yes`, `ProtectSystem=strict`, `ReadWritePaths=` auf Download-Ordner und Projektverzeichnis beschränken, `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX`. | mittel |
| 11 | T5 | In `install.sh` Pfade quotieren und in der `.desktop`-Datei `Exec="python3" "<pfad>"` gemäß Desktop-Entry-Spezifikation maskieren. | gering |
| 12 | I5 | Thumbnails serverseitig nur über `https` und optional über einen Proxy laden oder eine Content-Security-Policy (`img-src`) setzen. | gering |

**Schnellster Gewinn:** Die Maßnahmen 1 bis 4 schließen die gefährlichste Kette (Netzwerk → Pfad ändern → Datei mit gefährlicher Endung schreiben → Codeausführung) und erfordern zusammen nur wenige Zeilen Änderung.

---

## 5. Restrisiken und Annahmen

- Die Codeausführungs-Kette T1 → T2 ist aus Code und Advisories abgeleitet, aber **nicht praktisch nachgestellt**. Ob ein bestimmter Extraktor eine fremdbestimmte `.desktop`-Endung für die Hauptdatei liefert, hängt von yt-dlp-Version und Extraktor ab.
- Annahme: Einsatz auf einem privaten Linux-Desktop durch eine Person. Bei Mehrbenutzer- oder Serverbetrieb steigen I1 (SSRF) und E1 deutlich.
- Rechtliche Aspekte (Nutzungsbedingungen der Plattformen, Urheberrecht beim Herunterladen und bei der Verwendung als KI-Eingabe) sind kein Sicherheitsthema, sollten aber separat geprüft werden.
- Dieses Dokument sollte bei jeder Änderung an Netzwerk-Exposition, Dateipfad-Logik oder Abhängigkeiten aktualisiert werden.

## 6. Referenzen

- STRIDE: Microsoft Threat Modeling, <https://learn.microsoft.com/azure/security/develop/threat-modeling-tool-threats>
- OWASP SSRF Prevention Cheat Sheet: <https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html>
- yt-dlp Advisories: <https://github.com/yt-dlp/yt-dlp/security/advisories>
- CVE-2024-38519 / GHSA-79w7-vh3h-8g4j: <https://github.com/yt-dlp/yt-dlp/security/advisories/GHSA-79w7-vh3h-8g4j>
- CVE-2026-50023 / GHSA-c6mh-fpjc-4pr3: <https://github.com/yt-dlp/yt-dlp/security/advisories/GHSA-c6mh-fpjc-4pr3>
- Flask Deployment-Hinweise: <https://flask.palletsprojects.com/en/stable/deploying/>
