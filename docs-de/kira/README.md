# KIRA – KI-Assistentin (Proof of Concept)

Stand 27.11.2026 · Paket `kira-stack.zip`, entpackt nach `/opt`. Chat-Oberfläche **LibreChat** mit festen Agenten,
Modelle über das Gateway **Bifrost**, Websuche über **SearXNG + Firecrawl**, Intranet-Suche (optional) über **Onyx**,
Code und Dokumente (optional) über den **Code-Interpreter** in einer KVM-Sandbox, Dokumente je Agent von einem NAS
(optional, Stack **docs**). Anmeldung nur über Keycloak-SSO (Weiterleitung zu Microsoft 365).
Installation Schritt für Schritt: Kapitel „Installation“.

## Architektur

![Architektur von KIRA](docs/architecture.png)

## Module

| Stack | Dienst | Aufgabe | Warum er dabei ist |
|---|---|---|---|
| caddy | Caddy | Zertifikate (Let's Encrypt, oder interne hinter einem vorgeschalteten Proxy, der die Zertifikate hält), HTTPS, Weiterleitung zu den Diensten | der einzige Weg von außen hinein; die Dienste veröffentlichen keine Ports |
| bifrost | Bifrost | eine OpenAI-kompatible Schnittstelle für Claude, OpenAI und Azure OpenAI: Virtual Key je Dienst, Budgets, Ratenlimits, Fallback, Ersatzmodelle für einen fehlenden Anbieter, Protokolle | die Anbieter-Schlüssel liegen an einer Stelle; Kosten je Dienst (und optional je Nutzer) sind sichtbar |
| | PostgreSQL | Konfiguration und Protokolle von Bifrost | |
| kira | LibreChat | Weboberfläche von KIRA, SSO, Agenten, Datei-Upload, Sprache, Bilder | ähnlich wie ChatGPT, MIT-Lizenz, Agenten per Konfiguration festgelegt |
| | MongoDB | Nutzer, Chats, Agenten | Datenbank von LibreChat |
| | Meilisearch | Suche in den eigenen Chats (Suchleiste) | ohne sie funktioniert die Chat-Suche nicht |
| | RAG API + pgvector | zerlegt hochgeladene Dokumente, Embeddings über Bifrost, Suche für die Agenten | „frag dein Dokument“ |
| websearch | SearXNG | Metasuche (Google, Bing, Brave, Startpage, Mojeek) ohne Konto oder API-Kosten | liefert die Trefferliste |
| | Firecrawl (+ Playwright, Redis, RabbitMQ, Postgres) | ruft die Ergebnisseiten ab und macht daraus lesbaren Text | das Modell selbst kommt über die API nicht ins Internet |
| onyx | Onyx Community Edition | indiziert SharePoint (Dokumente, Notizen …), stellt die Suche über MCP bereit | Intranet-Wissen ohne Upload je Agent; braucht 12–16 GB RAM |
| docs | docs-sync, docs-search, docs-download, docs-login (oauth2-proxy) | ein Ordner je Agent auf dem NAS → Onyx (Text, Bildmodell für Scans und Handschrift – Cloud oder lokal); Suche nur im eigenen Ordner des Agenten; Vorlagen als Skill; Links auf die Originale hinter der Anmeldung | Dokumente je Agent mit Quellen und Rechten wie bei den Agenten – Kapitel „Dokumente je Agent“ |
| admin | admin-web, admin-login (oauth2-proxy) | Admin-Oberfläche: Systemzustand, Kosten, Nutzung, Befunde, Chats hinter einer Freischaltung mit Begründung, Protokoll – Nur-Lese-Konten in beiden Datenbanken, kein Docker-Zugriff | ein Ort, an dem man sieht, was KIRA tut und kostet; optional |
| codeinterpreter | Code-Interpreter ([ClickHouse/code-interpreter](https://github.com/ClickHouse/code-interpreter), Apache 2.0): API, Worker, KVM-Sandbox, Dateiserver, Redis, MinIO | führt vom Modell geschriebenes Python in einer kleinen VM je Lauf aus: Auswertungen, Diagramme und Dokumente (Word, Excel, PowerPoint, PDF, CSV) | Dateien erscheinen direkt im Chat mit Vorschau und Download; aus dem Quellcode gebaut, braucht `/dev/kvm` – Kapitel „Code-Interpreter“ |

## Verbindungen und Netzwerke

Diagramm und Tabelle Container × Netzwerk: Kapitel „Netzwerke und Container“.

Alle Netzwerke haben feste Subnetze. „intern“ = ohne Internetzugang. Netzwerke mit Internet sind durch die
**LAN-Sperre** (`scripts/egress-firewall.sh`, Schalter `LAN_BLOCK`) von LAN und Host getrennt – einzige Ausnahmen sind
Keycloak auf Port 443 (nur für LibreChat, Onyx und den Anmeldedienst der Dokumente) und das NAS auf Port 445 (nur für
`docs-sync`). Mit Keycloak im LAN (`KEYCLOAK_INTERNAL_IP`) bekommt LibreChat gar kein Internet, nur Keycloak:443 und DNS.

| Netzwerk | Subnetz | Wer | Zweck |
|---|---|---|---|
| `kira-proxy-librechat`, `-bifrost`, `-onyx` | 172.30.20.0/24 (Caddy .2), 172.30.34.0/24, 172.30.35.0/24, intern | Caddy und je ein Dienst: LibreChat, Bifrost, Onyx-nginx | Caddy → Dienste (die Dienste sehen einander nicht) |
| `kira-llm-librechat`, `-rag`, `-onyx`, `-docs` | 172.30.21.0/24, 172.30.36.0/24, 172.30.37.0/24, 172.30.38.0/24, intern | Bifrost und je ein Client: LibreChat, RAG API, Onyx, docs-sync | Modelle/Embeddings über Bifrost (die Clients sehen einander nicht) |
| `kira-search` | 172.30.22.0/24, intern | LibreChat, SearXNG, Firecrawl | Websuche |
| `kira-onyx` | 172.30.23.0/24, intern | LibreChat, Onyx MCP | Agent „Intranet“ |
| `kira-code` | 172.30.29.0/24, intern | LibreChat, Code-Interpreter-API (`codeapi`) | Code ausführen |
| `kira-docs` | 172.30.31.0/24, intern | LibreChat, docs-search | Dokumentensuche je Agent |
| `kira-docs-onyx` | 172.30.33.0/24, intern | docs-sync, docs-search, Onyx-API | Dokumente in Onyx, Suche in Onyx |
| `kira-docsweb-login`, `-download` | 172.30.32.0/24, 172.30.39.0/24, intern | Caddy und docs-login / docs-download | Anmeldung und Download der Originaldateien |
| `kira-adminweb-login`, `-app` | 172.30.42.0/24, 172.30.43.0/24, intern | Caddy und admin-login / admin-web | Anmeldung und Seiten der Admin-Oberfläche |
| `kira-admin-bifrostdb`, `-mongo` | 172.30.40.0/24, 172.30.41.0/24, intern | admin-web und bifrost-db / librechat-mongodb | die Admin-Oberfläche liest beide Datenbanken (Nur-Lese-Konten) |
| `*_backend` | 172.30.24–27.0/24, intern | die Datenbanken jedes Stacks | Datenbanken nur innerhalb des eigenen Stacks |
| `codeinterpreter_backend` | 172.30.30.0/24, intern | alle Dienste des Code-Interpreters | Sandbox ↔ Egress-Gateway, Dateiserver, Redis, MinIO – kein Internet |
| `kira-edge` | 172.31.60.0/24 | Caddy | Zertifikate |
| `bifrost-outbound` | 172.31.61.0/24 | Bifrost | Anthropic, OpenAI, Azure OpenAI; vLLM-Server im LAN (genau ip:port) |
| `kira-outbound` | 172.31.62.0/24 | LibreChat | Keycloak (OIDC) – mit Keycloak im LAN (`KEYCLOAK_INTERNAL_IP` oder eine private DNS-Antwort) sonst nichts (kein Internet) |
| `websearch-outbound` | 172.31.63.0/24 | SearXNG, Firecrawl, sein Browser (Playwright) | Suchmaschinen, Webseiten |
| `onyx-outbound` | 172.31.64.0/24 | Onyx | SharePoint, Hugging Face (Modelle beim ersten Start) |
| `docs-outbound` | 172.31.65.0/24 | docs-sync | nur das NAS (ip:445) – kein Internet |
| `docs-auth` | 172.31.66.0/24 | docs-login | Keycloak (Regeln wie für LibreChat) |

MongoDB, Meilisearch, pgvector, die RAG API und alle Datenbanken haben keinen Internetzugang.

## Systemvoraussetzungen

### KIRA-Server

Die Basis wird immer installiert; jedes optionale Modul kommt hinzu. Die Werte sind Richtwerte für einige Dutzend
Nutzer, abgeleitet aus den Speicherlimits der Container (Onyx hat keine – sein Wert ist geschätzt) und den Anleitungen der
Module – `setup.sh` warnt, wenn der Host weniger RAM hat, als die eingeschalteten Module brauchen. Im Betrieb prüfen
(`docker stats`, `df -h`).

| Modul | vCPU | RAM | Platte | Weitere Voraussetzungen |
|---|---|---|---|---|
| **Basis** (LibreChat, Bifrost, Websuche, Caddy) – immer | 4 | 8 GB | 60 GB | Ubuntu Server (24.04 LTS empfohlen), Docker mit Compose ≥ 2.20, `python3`, `curl`, `openssl`; Ports 80 und 443 frei; als VM CPU-Typ `host` (AVX für MongoDB); Keycloak-Realm mit einem Client für KIRA; API-Schlüssel für mindestens einen Anbieter (Anthropic, OpenAI, Azure OpenAI) |
| Onyx (Intranet-Suche, `ONYX_ENABLED`) | + 4 | + 16 GB | + 90 GB | `vm.max_map_count=262144` (OpenSearch); SharePoint-App-Registrierung für den Connector |
| Dokumente je Agent (`DOCS_ENABLED`) | – | + 1 GB (Sync bis 2 GB) | etwa 1 GB je Agent (Kopie) + Index in Onyx | **braucht Onyx**; NAS-Freigabe mit SMB 2/3 und einem Konto nur mit Leserecht, Port 445 vom KIRA-Server; Keycloak-Client `kira-docs`; für Scans, Fotos und Handschrift ein Bildmodell: Cloud (Budget) oder lokal (vLLM-Server `kira-vision`, GPU-Server unten) |
| Admin-Oberfläche (`ADMIN_ENABLED`) | – | + 0,5 GB | gering (Protokoll, Guard-Entscheidungen) | eigene Domain; Keycloak-Client `kira-admin` |
| Code-Interpreter (`CODE_INTERPRETER`) | – (mehr parallele Läufe brauchen mehr Kerne) | + 2 GB je parallelem Lauf + 2 GB (Standard 4 Läufe → + 10 GB) | + 30 GB | Hardware-Virtualisierung `/dev/kvm` (Bare Metal oder eine VM mit verschachtelter Virtualisierung, **kein** LXC-Container), Compose ≥ 2.24, `git`, Internet für den Build (GitHub, Docker Hub, Paketspiegel) |
| Vorlagen (`TEMPLATES=true` bei einem Agenten) | – | – | – | Dokumente je Agent **und** Code-Interpreter |
| Bilder, Sprache (`IMAGE_GENERATION`, `SPEECH`) | – | – | – | nur Anbieterkosten (Bild- und Sprachmodelle bei OpenAI oder Azure OpenAI) |
| Privacy Guard (`PRIVACY_GUARD`) | – | – | einige GB für das auf dem Server gebaute Bifrost-Image | GPU-Server im LAN (unten) – oder der Testbetrieb mit Cloud-Modellen, dann keine GPU; Internet für den Image-Build (GitHub, Go-Module, Docker Hub) |
| Agenten je Gruppe (`AGENT_GROUPS`) | – | – | – | Keycloak-Gruppen und der Mapper `groups` |
| Monitoring (`UPTIME_KUMA`), Slack | – | – | – | eine vorhandene Uptime-Kuma-Instanz (Push-Monitore) oder ein Slack-Incoming-Webhook – beides optional |

Beispiele: nur die Basis 4 vCPU, 8 GB RAM, 60 GB; mit Onyx und Dokumenten 8 vCPU, 25 GB RAM, 150 GB + 1 GB je Agent;
alles (Onyx, Dokumente, Code-Interpreter mit 4 Läufen) 8 vCPU, 35 GB RAM, 180 GB + 1 GB je Agent. Sicherungen
(`/var/backups/kira`, 14 Tage) brauchen zusätzlich Platz – abhängig von Uploads und der Onyx-Datenbank.

### GPU-Server (nur Privacy Guard oder lokales Bildmodell)

Eigene Server im LAN, nie der KIRA-Server – jeweils mit NVIDIA-Treiber, NVIDIA Container Toolkit und Docker mit
Compose ≥ 2.20 (Kapitel „vLLM-Server“). GPU-Speicher je Instanz (Gewichte plus Platz für den Cache):

| Instanz | Modell (Vorschlag) | GPU-Speicher |
|---|---|---|
| `kira-privacy` | `Qwen/Qwen3.5-35B-A3B` | BF16 (Gewichte etwa 70 GB): eine GPU mit 80 GB allein; FP8-Variante (etwa 35 GB): ab 48 GB |
| `kira-safety` | `Qwen/Qwen3Guard-Gen-8B` | Gewichte etwa 16 GB: ab 24 GB |
| `kira-embedding` | `Qwen/Qwen3-Embedding-0.6B` (bessere Suche: `-8B`) | 0.6B (etwa 1,2 GB): ab 8 GB; 8B (etwa 16 GB): ab 24 GB |
| `kira-answer` | `Qwen/Qwen3.8-Flash-Next-FP8` | Gewichte etwa 173 GiB: mehrere GPUs mit Tensor-Parallelität (z. B. 4 × 80 GB); Ausweichmodell `Qwen/Qwen3.8-27B` mit weniger GPUs |
| `kira-vision` (Dokumente, `DOCS_VISION_MODE=local`, optional) | ein Vision-Modell, z. B. aus der Qwen-VL-Reihe | abhängig vom Modell; kann sich eine GPU mit einer anderen Instanz teilen |

Der Privacy Guard braucht die ersten vier; ohne sie den Testbetrieb nutzen (`GUARD_TEST=true`, Kapitel „Privacy Guard“).

## Installation

Voraussetzungen: Abschnitt „Systemvoraussetzungen“. Die Zertifikate liegen im Volume `caddy_data` und überstehen eine
Neuinstallation.

```bash
unzip -o kira-stack.zip -d /opt          # legt /opt/caddy, bifrost, kira, websearch, onyx, codeinterpreter, docs an – auf dem Server
# optional: den Keycloak-Client übernehmen (setup.sh fragt dann nicht danach)
umask 077; scp root@<keycloak-host>:/opt/keycloak/env/kira-client-kira.env /opt/kira/env/keycloak-client.env
bash /opt/kira/setup.sh                  # fragt alles ab, setzt Rechte, startet auf Wunsch und testet
```

`setup.sh` erzeugt die Geheimnisse, generiert die Konfigurationen, die Docker-Netzwerke, die LAN-Sperre (systemd) und
`/etc/cron.d/kira` (Monitoring, Backup, Kostenbericht). Ein erneuter Lauf ist ungefährlich – er lädt Images nur, wenn
sie fehlen (ein neuer Tag in `env/versions.env`); `bash /opt/kira/setup.sh --update` lädt auch neuere Images zu denselben
Tags. Startreihenfolge: bifrost → websearch → codeinterpreter → onyx → docs → kira → caddy (LibreChat verbindet beim
Start die MCP-Server von Onyx und der Dokumentensuche) – per CLI aus `setup.sh` oder in Portainer
(für jeden Stack `/opt/<stack>/docker-compose.yml` einfügen, keine Umgebungsvariablen). Code-Interpreter und
Dokumentendienste werden auf dem Server gebaut und nur von `setup.sh` gestartet (oder `codeinterpreter/codeapi.sh`,
`docker compose -f /opt/docs/docker-compose.yml`), nicht in Portainer.

**Keycloak** (Client `kira`): gültige Redirect-URI `https://<kira-domain>/oauth/openid/callback`, Post-Logout-Redirect
`https://<kira-domain>/login`; PKCE S256; Mapper „User Client Role“ mit dem Claim-Namen `roles` im **ID-Token**.
Rolle `user` = Zugang, `admin` = Admin in KIRA. Danach `https://<kira-domain>` öffnen.

Prüfen: `/opt/kira/scripts/self-test.sh` (zusätzlich `--request` für eine echte Mini-Anfrage an Claude).

## Schalter (`/opt/kira/env/setup.env`)

Zum Ändern: Wert bearbeiten (`true`/`false`), dann `bash /opt/kira/setup.sh` – es erzeugt alles Abgeleitete neu und
startet die betroffenen Dienste neu.

| Schalter | Wirkung |
|---|---|
| `KIRA_LANGUAGE` | `de` (Standard) oder `en` – eine Sprache für alles, was KIRA selbst schreibt: Begrüßung, Fußzeile, voreingestellte Oberflächensprache, Vorlage der Nutzungsbedingungen, Titel/Beschreibungen/Anweisungen der Agenten (`TITLE_EN`, `DESCRIPTION_EN`, `NN-name.en.md`, sonst die deutschen), die Zusatzanweisungen der Agenten (Code, Dokumente, Vorlagen), die Hinweise des Privacy Guards, Dokumentensuche und Übertragung sowie Berichte und Slack-Meldungen. Die Oberfläche von LibreChat selbst folgt der Spracheinstellung jedes Nutzers. Bereits angelegte Dateien (`config/terms-of-use.md`, eigene Texte) werden nicht ersetzt |
| `ONYX_ENABLED` | Onyx und Agent „Intranet“ an/aus |
| `ONYX_ALLOWED_IPS` | IPs, die die Onyx-Weboberfläche öffnen dürfen (Admins) – `sites/onyx.caddy` folgt bei jedem Lauf (Abschnitt „Caddy-Site-Dateien“) |
| `SEND_USER_HEADERS` | LibreChat schickt E-Mail, Name und ID des Nutzers an Bifrost → Kosten je Nutzer in den Bifrost-Protokollen und im Monatsbericht. **Nur mit Wissen der Nutzer.** |
| `LOG_CHAT_CONTENT` | Bifrost speichert Fragen und Antworten (so lange wie `BIFROST_LOG_RETENTION`). **Nur mit Wissen der Nutzer.** Beide `false` = Nutzung nur je Dienst. |
| `IMAGE_GENERATION`, `IMAGE_MODEL` | Bildgenerierung (Bild-Agent); `IMAGE_MODEL` = `openai/<modell>` (z. B. `openai/gpt-image-2`; ohne Präfix ebenfalls OpenAI) oder `azure/<deployment-name>` für Azure OpenAI (z. B. `azure/gpt-image-2`; fragt nach dem Azure-Endpunkt, das Deployment wird automatisch zu den Azure-Modellen hinzugefügt) |
| `ICON_MODEL` | wird nicht gefragt. Modell, das in der Admin-Oberfläche das Symbol eines eigenen Agenten aus dessen Titel zeichnet (`anbieter/modell`; leer = `ICON_MODEL_DEFAULT` in `models.env`) |
| `SPEECH`, `STT_MODEL`, `TTS_MODEL`, `TTS_VOICE` | Spracheingabe/-ausgabe über Bifrost (`TTS_MODEL` leer = nur Eingabe). Voreinstellung für alle Nutzer: Engine „Extern“, Deutsch, automatisch transkribieren (Empfindlichkeit −65 dB) und nach 3 s senden, Stimme `TTS_VOICE` (Standard `fable`), Vorlesen nur per Klick. Eigene Änderungen der Nutzer bleiben erhalten |
| `LOGIN_DURATION` | wie lange eine Anmeldung gilt, `8h` bis `365d` (Standard `30d`); ab der Anmeldung gezählt, dann erneut SSO (meist ohne Eingabe) |
| `MESSAGE_LIMIT` | höchstens so viele Nachrichten je Nutzer und Minute (leer = 20, `0` = keine Grenze); darüber bekommen Nutzer einen Hinweis, keine Sperre |
| `TERMS_ENABLED` | Nutzungsbedingungen bei der ersten Anmeldung annehmen; Text in `config/terms-of-use.md` (beim ersten Mal aus der Vorlage erzeugt – nur die Kontaktzeile muss ausgefüllt werden). Erste Zeile `# …` = Überschrift. Platzhalter werden bei jedem Lauf aus `setup.env` gefüllt: `{{CHAT_RETENTION}}`, `{{TEMP_CHAT_RETENTION}}`, `{{LOG_RETENTION}}`, `{{USER_IN_LOGS}}`, `{{LOG_CONTENT}}`, `{{MESSAGE_LIMIT}}` – so passt der Text immer zu den Einstellungen. Wer ablehnt, wird abgemeldet |
| `PRIVACY_URL`, `HELP_URL` | Link zur Datenschutzerklärung (unten auf der Startseite) und zur Hilfeseite im Nutzermenü; leer = kein Link |
| `UI_HIDE_EXTRAS` | blendet Expertenelemente für alle aus: die Seitenleiste „MCP Server“ (nur eine Liste der Server der Dokumentensuche – die Berechtigung dahinter wird gebraucht, deshalb lässt sie sich nicht abschalten) und den Button „Fork“ unter den Antworten. Umgesetzt mit einem eigenen Stylesheet (Abschnitt „Branding“) |
| `CHAT_RETENTION` | alle Chats samt Dateien automatisch löschen, `1d` bis `365d` **ab Beginn des Chats** (leer = nie). Gilt für Chats, die nach dem Einschalten angelegt oder fortgesetzt werden |
| `TEMP_CHAT_RETENTION` | temporäre Chats nach `1h` bis `365d` löschen (leer = 24h) |
| `CONTEXT_USAGE` | Bereich „Kontextfenster“ (Token-Verbrauch und Button „Kontext komprimieren“) für alle Nutzer; Standard aus |
| `COMPACT_AT` | Kontextgrenze je Chat in Token (leer = 100000, `0` = Grenze des Modells, etwa 900000): darüber fasst Claude Haiku die älteren Teile zusammen, die letzten 2 Runden bleiben wörtlich. Senkt die Kosten langer Chats; Einzelheiten von weit oben sind danach nur noch zusammengefasst vorhanden. Gilt nicht für den Bild-Agenten (eigener gespeicherter Agent) |
| `AGENT_GROUPS` | Agenten je Keycloak-Gruppe (Abschnitt „Agenten je Keycloak-Gruppe“) |
| `BIFROST_LOG_RETENTION` | Aufbewahrung der Bifrost-Protokolle in Tagen, z. B. `90d` (1d bis 3650d; leer = 90d) |
| `UPLOAD_MAX_MB`, `UPLOAD_MAX_FILES` | größte Datei 1–50 MB (leer = 20), Dateien je Nachricht 1–50 (leer = 10) |
| `UPLOAD_OFFICE_ONLY` | nur PDF, Word/Excel/PowerPoint, OpenDocument, RTF, Text (inkl. CSV, Markdown, Code) und Bilder; kein ZIP, Audio, Video oder Programmdateien |
| `LAN_BLOCK` | LAN-Sperre für alle Container mit Internetzugang |
| `KIRA_ALLOWED_IPS` | optional, nicht gefragt: KIRA nur von diesen IPs oder Netzen (durch Leerzeichen getrennt; leer = alle) – gilt auch für die Downloads der Dokumente |
| `KIRA_TIMEZONE` | Zeitzone der Container (Protokolle, Budgets je Tag, Löschzeiten) – beim ersten Lauf vom Host übernommen, nicht gefragt |
| `SLACK` | optionale Nachrichten an Slack (Incoming Webhook, von `setup.sh` gefragt, gespeichert in `env/monitoring.env`): Budgetwarnungen, fehlgeschlagene Backups, Container-Probleme ohne Uptime Kuma, monatlicher Kostenbericht, Fehler des Builder-Abgleichs und – mit `GUARD_SLACK` – die wöchentlichen Zahlen des Privacy Guard. `false`: kein Webhook, die Meldungen gehen nur ins Syslog |
| `UPTIME_KUMA` | optionales Monitoring mit Uptime Kuma: Push-Monitore „KIRA Container“ (alle 5 Min.) und „KIRA Backup“; die Push-URLs stehen in `env/monitoring.env`. `false`: Container-Probleme gehen an Slack, wenn sie beginnen, sich ändern oder enden, fehlgeschlagene Backups immer an Slack; ohne Slack nur ins Syslog (`journalctl -t kira-monitor`, `-t kira-backup`) |
| `UPSTREAM_PROXY_IP` | vorgeschalteter Reverse Proxy: Caddy vertraut nur ihm bei der Client-IP, Zertifikate nur über HTTP-01 |
| `UPSTREAM_PROXY_CERTS` | `true` = der vorgeschaltete Proxy holt die Zertifikate (Let's Encrypt dort); Caddy nutzt ein internes Zertifikat (`local_certs`), braucht kein Let's Encrypt und keinen Port 80 aus dem Internet – der Proxy verbindet sich per HTTPS; um Caddys Zertifikat dort zu prüfen, Caddys Root vertrauen (`docker exec caddy cat /data/caddy/pki/authorities/local/root.crt`, nginx: `proxy_ssl_verify on; proxy_ssl_trusted_certificate …`) |
| `ACME_EMAIL` | E-Mail-Adresse für Let's Encrypt (Hinweise zu Zertifikaten, die nicht verlängert werden konnten); wird gefragt, außer der vorgeschaltete Proxy holt die Zertifikate |
| `KEYCLOAK_INTERNAL_IP` | Keycloak direkt im LAN (extra_hosts + Ausnahme in der LAN-Sperre); LibreChat bekommt dann kein Internet, nur Keycloak:443 und DNS |
| `LLM_API_DOMAIN`, `BIFROST_UI_DOMAIN` (+ `…_ALLOWED_IPS`) | LLM-API für externe Anwendungen und Bifrost-Weboberfläche von außen; leeres `LLM_API_DOMAIN` = LLM-API abgeschaltet (`sites/llm.caddy` entfernt) |
| `AGENT_BUILDER` | nur über `scripts/agent-builder.sh on|off` umschalten |
| `CODE_INTERPRETER`, `CODE_PARALLEL` | Code-Interpreter (Stack codeinterpreter, braucht `/dev/kvm`): Auswertungen, Diagramme und Dokumente im Chat; `CODE_PARALLEL` = gleichzeitige Läufe (1–16, Standard 4) – Abschnitt „Code-Interpreter“ |
| `AZURE_ENDPOINT`, `AZURE_DEPLOYMENTS`, `MODEL_REPLACEMENTS` | Azure OpenAI als dritter Anbieter; Ersatzmodelle für die Modelle eines fehlenden Anbieters (Bifrost-Routing) – Abschnitt „Modellanbieter und Ersatzmodelle“ |
| `SITE_ENABLED`, `SITE_*` | optionale Produktseite auf eigener Domain: statische Dateien, die Caddy ausliefert, „Anmelden“ führt zu KIRA; `SITE_DOMAIN` (muss sich von `KIRA_DOMAIN` unterscheiden), `SITE_IMPRINT_URL`, `SITE_PRIVACY_URL` ([Produktseite](../site/README.md)) |
| `ADMIN_ENABLED`, `ADMIN_*` | optionale Admin-Oberfläche auf eigener Domain: Systemzustand, Kosten, Nutzung, Befunde des Privacy Guards, Chats (Klartext nur nach Freischaltung mit Begründung) und ein Protokoll; Anmeldung über Keycloak (Client `kira-admin`) – [Admin-Oberfläche](../admin/README.md) |
| `DOCS_ENABLED`, `DOCS_*` | Dokumente je Agent vom NAS (braucht Onyx): NAS-Adresse, Freigabe, Konto, ausgeschlossene Ordner, Bildmodell und sein Budget, Download-Protokoll – Kapitel „Dokumente je Agent“ |
| `PRIVACY_GUARD`, `GUARD_*` | Privacy Guard mit eigenen LLMs auf vLLM-Servern: personenbezogene/geheime Daten und heikle Sicherheitsbefunde lokal beantwortet, schädliche Anfragen abgelehnt (je eine Strenge 1–10, `GUARD_PRIVACY_LEVEL`, `GUARD_SAFETY_LEVEL`); ohne GPU-Server ein Testbetrieb – Prüfung durch Claude, OpenAI oder Azure OpenAI, Antworten wie im Echtbetrieb mit dem Modell des Agenten statt des lokalen (`GUARD_TEST`) – Kapitel „Privacy Guard“. `false` = wie ohne ihn |

## Agenten

Die Agenten liegen in `/opt/kira/agents/` – je Agent eine `.env` (Einstellungen) und eine `.md` (Anweisung).
Feldbeschreibung im Kapitel „Agenten festlegen“. Nutzer sehen nur diese Agenten, keine nackten Modelle, keine Parameter.
Titel, Beschreibungen und Anweisungen sind deutsch; mit `KIRA_LANGUAGE=en` werden die englischen Varianten genutzt
(`TITLE_EN`, `DESCRIPTION_EN`, `NN-name.en.md`), sofern vorhanden.

| Agent (`NAME`) | Titel (wie ausgeliefert; `KIRA_LANGUAGE=en`: `TITLE_EN`) | Modell | Websuche | Dateien | Intranet | Bilder | Code | Dokumente |
|---|---|---|---|---|---|---|---|---|
| `kira` (Standard) | KIRA | Claude Sonnet 5.5 | ja | ja | – | – | ja¹ | – |
| `code` | Code | Claude Opus 5.5 | ja | ja | – | – | ja¹ | – |
| `intranet` | Intranet | GPT-6.1 Terra | – | – | ja (Onyx)³ | – | – | ja² |
| `images` | wie `TITLE` in `40-images.env` (Bilder / Images) | Claude Haiku 5.5 (Prompt), Bild: `IMAGE_MODEL` | – | ja | – | ja | – | – |
| `writing` | Textwerkstatt / Writing | Claude Sonnet 5.5 | – | ja | – | – | ja¹ | ja², Vorlagen |
| `minutes` | Protokoll / Minutes | Claude Sonnet 5.5 | – | ja | – | – | ja¹ | – |
| `security` ⁴ | Security | Claude Opus 5.5 | ja | ja | – | – | ja¹ | – |

¹ nur mit `CODE_INTERPRETER=true` – führt Python aus und schreibt Dokumente (Abschnitt „Code-Interpreter“).
² nur mit `DOCS_ENABLED=true` – durchsucht den eigenen NAS-Ordner (`DOCS`), Vorlagen aus `_vorlagen` (`TEMPLATES`) –
Kapitel „Dokumente je Agent“. ³ mit `DOCS_ENABLED=true` durch den eigenen Ordner des Agenten ersetzt.
⁴ IT-Sicherheit (Logs, Alarme, Phishing, Härtung, Vorfälle) mit `GUARD_EXEMPT=true`: braucht `AGENT_GROUPS=true` und
erscheint für die Gruppen, die ihn in `agents/groups.env` aufführen, sonst ausgeblendet. Der Privacy Guard prüft ihn wie
jeden Agenten – außer für die Mitglieder von `GUARD_EXEMPT_GROUP` (Kapitel „Privacy Guard“, Abschnitt „Agenten ohne
Datenschutzprüfung“).

Titel von Chats und Zusammenfassungen langer Chats: Claude Haiku 5.5. Opus ignoriert `TEMPERATURE` (Bifrost lässt sie weg).

### Bild-Agent

In LibreChat gibt es das Bildwerkzeug nur für Agenten aus der Datenbank, nicht für Agenten aus der Konfiguration.
Den Bild-Agenten einmal anlegen:

1. `/opt/kira/scripts/agent-builder.sh on` (erlaubt vorübergehend Anlegen/Teilen und zeigt die Endpunktauswahl)
2. Als Admin in KIRA: Seitenleiste **Agenten erstellen** → neuer Agent: Name und Beschreibung wie `TITLE`/`DESCRIPTION`
   in `agents/40-images.env`, Endpunkt **Bild-Agent**, Modell `SMALL_MODEL` aus `models.env`
   (Standard `anthropic/claude-haiku-5-5`; das Bild kommt von `IMAGE_MODEL`), die Anweisung aus `agents/40-images.md` kopieren, das Werkzeug **„OpenAI Image Tools“** hinzufügen,
   `agents/40-images.png` als Avatar hochladen (oben auf das runde Bild klicken) – so zeigt die Startseite dasselbe Symbol
   wie bei den anderen Agenten – und bei „Ansprechpartner-Kontakt“ `KIRA` eintragen (sonst steht dort dein Name), speichern.
3. Teilen → **mit allen** (Rolle „Betrachter“). Die Agent-ID (`agent_…`) kopieren.
4. Bei `AGENT_ID=` in `agents/40-images.env` eintragen, dann `/opt/kira/scripts/agent-builder.sh off`.

Der Bild-Agent läuft auf einem eigenen Endpunkt **„Bild-Agent“** (gleicher Bifrost-Schlüssel, nur Haiku), damit die
Anbieter-Grenzen der Modellgruppen (siehe „Eigene Agenten“) ihn nicht blockieren. `agent-groups.sh` (aufgerufen von
`setup.sh` und `agent-builder.sh`) verschiebt einen Bild-Agenten, der mit einem anderen Endpunkt gespeichert wurde,
automatisch dorthin. Wird das Bildwerkzeug versehentlich vom Bild-Agenten entfernt, fügt `agent-groups.sh` es wieder hinzu.

### Agenten je Keycloak-Gruppe

Schalter `AGENT_GROUPS=true`, Zuordnung in `agents/groups.env` (aus der Vorlage `groups.env.example`, von neuen Paketen
nicht überschrieben). Eine Zeile je Gruppe `<Keycloak-Gruppe>=<Agenten>`; `ADMIN_GROUP=` nennt die Gruppe der Admins
(sieht alle Agenten).

**Keine Gruppe, kein Agent:** Anmelden können sich nur Nutzer mit einer der aufgeführten Gruppen oder der Admin-Gruppe
im Claim `groups` (`OPENID_REQUIRED_ROLE`). **Admins sind dann die Mitglieder von `ADMIN_GROUP`** (`OPENID_ADMIN_ROLE`
wechselt von der Client-Rolle `admin` zur Gruppe) – vor dem Einschalten jeden Admin in `kira-admins` aufnehmen, sonst
verliert er bei der nächsten Anmeldung die Admin-Rechte. Angemeldete Nutzer, die ihre Gruppe verlieren, sehen nach der
nächsten Anmeldung keinen Agenten (Rolle `USER` ohne Endpunkt). Neue Konten landen über die Standardgruppe von Keycloak
automatisch in `kira-users-default`.

So funktioniert es: `setup.sh` ruft `scripts/agent-groups.sh` auf. Es legt je Gruppe eine gleichnamige LibreChat-Rolle
an (Rechte wie normale Nutzer; Code-Ausführung nur, wenn einer ihrer Agenten `CODE=true` hat) mit eigener Agentenliste
und schaltet die Rollen-Synchronisierung ein: LibreChat liest bei der Anmeldung den Claim `groups` aus dem ID-Token.
Die Zuordnung gilt ab der nächsten Anmeldung; bereits angemeldete Nutzer müssen sich einmal ab- und anmelden (bis dahin
sehen sie keinen Agenten).

**Mehrere Gruppen je Nutzer:** Ein Nutzer sieht die Agenten aller seiner Gruppen. LibreChat selbst gibt einem Nutzer
eine Rolle (eine Gruppe: zuerst eine mit Code-Ausführung, dann die mit den meisten Agenten; bei Gleichstand die
Reihenfolge in der Datei). Alles darüber hinaus kommt von `scripts/builder-sync.py`: Es liest alle 5 Minuten die
Mitglieder der Gruppen aus Keycloak und gibt Nutzern, deren Rolle nicht alles zeigt, ein Profil mit eigener
Agentenliste. Eine neue Mitgliedschaft wirkt also bis zu 5 Minuten nach der Änderung in Keycloak oder nach der ersten
Anmeldung – bis dahin sieht der Nutzer die Agenten dieser einen Gruppe. Das braucht das Keycloak-Dienstkonto
(`env/keycloak-sync.env`, Abschnitt „Eigene Agenten“); ohne es bleibt es bei einer Gruppe je Nutzer. Code ausführen ist
ein Recht der Rolle: Ein Nutzer hat es, wenn eine seiner Gruppen einen Agenten mit `CODE=true` hat.

Einmalig in Keycloak (Realm `kira`):
1. Die Gruppen anlegen (z. B. `kira-users-default`, `kira-users-all`); jeden Nutzer in mindestens eine aufnehmen.
2. *Clients* → `kira` → *Client scopes* → `kira-dedicated` → *Add mapper* → *By configuration* →
   **Group Membership**: Name und *Token Claim Name* `groups`, **Full group path aus**, *Add to ID token* an.
3. **Standardgruppe:** *Realm settings* → *User registration* → *Default groups* → `kira-users-default`. Neue Konten
   (auch bei der ersten Anmeldung über Microsoft 365) landen automatisch in `kira-users-default`; bestehende Konten ohne
   Gruppe einmal von Hand zuordnen (Standardgruppen gelten nicht rückwirkend).
4. Prüfen: *Client scopes* → *Evaluate* → Testnutzer → *Generated ID token*: `"groups": ["kira-users-default"]`.

**Agenten ohne Datenschutzprüfung** (`GUARD_EXEMPT=true` in der Agentendatei, nur mit Privacy Guard): Ein solcher Agent
steht in den Gruppen wie jeder andere und wird für alle geprüft – außer für die Mitglieder von `GUARD_EXEMPT_GROUP=` in
`groups.env` (z. B. `kira-wo-guard`). Diese Gruppe ist ein Schalter, keine Agentenliste: Sie braucht keine eigene Zeile,
und alle anderen bekommen die ungeprüften Endpunkte gar nicht. Einzelheiten: Kapitel „Privacy Guard“, Abschnitt
„Agenten ohne Datenschutzprüfung“.

Zum Ändern: `agents/groups.env` bearbeiten, `bash /opt/kira/setup.sh` (oder nur `scripts/agent-groups.sh`); das Skript
löscht entfernte Gruppen in LibreChat. Zum Abschalten: `AGENT_GROUPS=false`, `setup.sh` – dann gilt wieder die Anmeldung
über die Rollen `user`/`admin` (Admins über die Client-Rolle `admin`), und alle sehen alle Agenten.

### Eigene Agenten (Builder und Modellgruppen)

Optional, nur mit `AGENT_GROUPS=true`. Drei Arten von Keycloak-Gruppen, jede mit einer Aufgabe:

| Gruppe | Sagt aus | Beispiel |
|---|---|---|
| Agentengruppe | welche festen Agenten jemand sieht | `kira-users-default` |
| `BUILDER_GROUP` | ob jemand eigene Agenten bauen darf (ja/nein) | `kira-builder` |
| Modellgruppe | welche Modelle dafür erlaubt sind | `kira-model-default` |

![Gruppen in KIRA](docs/groups.svg)

Builder = Mitglied von `BUILDER_GROUP` **und** mindestens einer Modellgruppe. Eins von beiden allein ergibt keinen
Agent-Builder: `kira-builder` sagt *ob*, die Modellgruppen sagen *womit*. Mehrere Modellgruppen addieren sich. Admins
brauchen keins von beidem. Die Agentengruppe ist davon unabhängig – sie entscheidet nur, welche festen Agenten erscheinen,
und die festen Agenten behalten ihre Modelle (z. B. bleibt „Code“ auf Opus, auch wenn der Builder nur Sonnet nutzen darf).

Beispiele (Gruppen wie in `agents/groups.env.example`):

| Nutzer | Keycloak-Gruppen | Feste Agenten | Agent-Builder | Modelle im Builder |
|---|---|---|---|---|
| Anna | `kira-users-default` | Standard-Agenten | nein | – |
| Ben | `kira-users-all`, `kira-builder`, `kira-model-default` | alle Agenten | ja | Haiku, Luna, Terra |
| Clara | `kira-users-default`, `kira-builder`, `kira-model-default`, `kira-model-plus` | Standard-Agenten | ja | Haiku, Sonnet, Luna, Terra, Sol |
| David | `kira-users-default`, `kira-model-premium` | Standard-Agenten | nein – `kira-builder` fehlt | – |
| Eva | `kira-users-default`, `kira-builder` | Standard-Agenten | nein – Modellgruppe fehlt (der Abgleich meldet das) | – |
| Admin | `kira-admins` | alle | ja | alle, mit allen Parametern |

```
# agents/groups.env
BUILDER_GROUP=kira-builder
builder.kira-model-default=anthropic/claude-haiku-5-5,openai/gpt-6-luna,openai/gpt-6.1-terra
builder.kira-model-plus=anthropic/claude-sonnet-5-5,openai/gpt-6.1-sol
builder.kira-model-premium=anthropic/claude-opus-5-5,openai/gpt-6-astra
```

Die Stufen überschneiden sich nicht: Wer auch günstigere Modelle nutzen soll, bekommt die anderen Modellgruppen dazu.
Die Modelle müssen in Bifrost für den Schlüssel `vk-librechat` erlaubt sein – `setup.sh` prüft das gegen `bifrost.json`
(fängt Tippfehler wie `gpt-6.1-luna` ab).

So funktioniert es:

- Je Anbieter gibt es einen Endpunkt, im Agent-Builder als „Anbieter“ angezeigt: **„Anthropic“**, **„OpenAI“** (andere
  mit dem Namen ihres Anbieters) – gleicher Bifrost-Schlüssel, mit allen Builder-Modellen dieses Anbieters. Darunter
  sieht jeder Nutzer nur die Modelle seiner eigenen Modellgruppen: `builder-sync.py` schränkt die Modellliste je Nutzer
  ein, und LibreChat prüft das Modell bei jeder Nachricht. Nur „Anthropic“ bekommt Prompt-Caching (`cache_control`) –
  Bifrost würde es an OpenAI weitergeben, das es ablehnt. `endpoints.agents.allowedProviders` lässt gespeicherte Agenten
  nur auf den Endpunkten der Modellgruppen des Nutzers laufen (von LibreChat bei jeder Nachricht geprüft, nicht nur in
  der Oberfläche).
- LibreChat kennt je Nutzer nur eine Rolle und übernimmt Keycloak-Gruppen nicht von selbst (nur mit Entra ID). Deshalb
  liest `scripts/builder-sync.py` alle 5 Minuten die Mitglieder der Gruppen (Agentengruppen, `GUARD_EXEMPT_GROUP`,
  `BUILDER_GROUP`, Modellgruppen) über die
  Keycloak-Admin-API (Cron, Syslog `journalctl -t kira-builders`) und gibt jedem Mitglied ein persönliches
  LibreChat-Profil (User-Config, Priorität 137): Builder sichtbar, seine Anbieter und Modelle, eigene Agenten auswählbar
  („Meine Agenten“ neben den festen Agenten). Änderungen gelten nach etwa 5 Minuten plus 1 Minute Cache und einem
  Neuladen der Seite – kein Neustart. Nutzer, die sich noch nie angemeldet haben, bekommen ihr Profil nach der ersten
  Anmeldung (nächster Lauf). Wer `BUILDER_GROUP` oder alle Modellgruppen verlässt, verliert das Profil; seine eigenen
  Agenten bleiben gespeichert, lassen sich aber nicht mehr nutzen.
- Die Rollen der Agentengruppen bekommen die Berechtigung „Agenten erstellen“; für alle anderen bleibt der Builder
  verborgen (`disableBuilder`), und ihre gespeicherten Agenten könnten ohnehin nicht laufen (`allowedProviders`,
  Model Specs erzwungen).
- Eigene Agenten sind privat: Teilen bleibt aus.
- Mit dem Code-Interpreter können Builder die Code-Ausführung für eigene Agenten einschalten – nur wenn ihre Gruppe einen
  Agenten mit `CODE=true` hat (sonst hat die Gruppenrolle keine Code-Berechtigung).
- Werkzeugbibliothek: nur „OpenAI Image Tools“ (bei eingeschalteter Bildgenerierung), kein Google, Wolfram, Tavily,
  Flux … (`includedTools`). Wer Agenten bauen darf, darf das Bildwerkzeug zu eigenen Agenten hinzufügen (Bilder laufen
  über denselben Bifrost-Schlüssel und dasselbe Budget).
- „Übergaben“ (Handoffs) stehen immer in der Werkzeugbibliothek: LibreChat v0.8.9 hat dafür keine Fähigkeit und keine
  Rollenberechtigung (absichtlich – es ignoriert `capabilities`). Unkritisch: Ein Builder kann nur an Agenten übergeben,
  die er selbst sieht (seine eigenen und den Bild-Agenten, nicht die festen KIRA-Agenten), so ist kein Modell einer
  höheren Stufe erreichbar. Normale Nutzer sehen den Agent-Builder nie.
- Bewusst einfach gehalten: Bei den Modellparametern lassen sich nur **Temperatur** und **Denkaufwand** einstellen (mehr
  Qualität bei schweren Aufgaben, aber mehr Token und Zeit); alles andere (Token-Grenzen, Reasoning-Zusammenfassung,
  Stop-Sequenzen, Responses-API, …) ist verborgen und wird nicht gesendet (`dropParams`). Lange Chats werden ab
  `COMPACT_AT` zusammengefasst wie bei den festen Agenten (`tokenConfig` des Endpunkts). Der Endpunkt „Bifrost“
  erscheint für Builder nie – nur ihre Anbieter („Anthropic“, „OpenAI“, …) und „Bild-Agent“.
- **Admins** (Mitglieder von `ADMIN_GROUP`, z. B. `kira-admins`) bekommen den Builder ohne `BUILDER_GROUP` oder
  Modellgruppe (sobald mindestens eine Zeile `builder.…` existiert): alle Modelle und alle Parameter (nur die
  Responses-API und die eigene Websuche von OpenAI bleiben aus – Bifrost bedient sie nicht). Zusätzliche Parameter
  wirken nur, wenn der Admin selbst mit dem Agenten chattet; für alle anderen lässt LibreChat sie wieder weg (ihr Profil
  erlaubt nur Temperatur und Denkaufwand).
- Fehler des Abgleichs gehen einmal an Slack (in der Sprache von KIRA) und noch einmal, wenn es wieder läuft.

Einmalig in Keycloak (Realm `kira`):
1. Die Gruppen anlegen (oberste Ebene): `kira-builder` und die Modellgruppen `kira-model-default`, `kira-model-plus`,
   `kira-model-premium`; die Nutzer aufnehmen – zusätzlich zu ihrer Agentengruppe.
2. *Clients* → *Create client*: Client-ID `kira-sync`, **Client authentication an**, nur **Service accounts roles**
   (kein Standard-Flow) → speichern → Reiter *Credentials*: das Client-Secret kopieren.
3. Reiter *Service accounts roles* → *Assign role* → nach Clients filtern → `realm-management`: **view-users** und
   **query-groups**. Keycloak 26.8.2 oder neuer: Reiter *Client scopes* → *Add client scope* → **kc-admin-api** →
   *Add* → **Default** (die Admin-REST-API akzeptiert nur Token mit diesem Scope/dieser Audience, sonst HTTP 401).
4. Wenn ein Proxy vor Keycloak `/admin` sperrt (auf id.example.com: `@admin_external` in `/opt/keycloak/caddy/*.caddy`),
   diesem Server lesenden Zugriff auf die Gruppen erlauben – innerhalb des Matchers:
   ```
   not {
   	client_ip <KIRA-IP>
   	method GET
   	path /admin/realms/kira/groups /admin/realms/kira/groups/*
   }
   ```
   Sonst endet der Abgleich mit „HTTP 403 … a proxy in front of Keycloak blocks /admin“.
5. Die Builder-Zeilen in `agents/groups.env` eintragen, `bash /opt/kira/setup.sh` – es fragt einmal nach Client-ID und
   Secret (`env/keycloak-sync.env`) und führt den ersten Abgleich aus. Jederzeit prüfen:
   `python3 /opt/kira/scripts/builder-sync.py --dry-run` (Mitglieder und Endpunkte, ändert nichts).

Grenzen: Builder können mit selbst gebauten API-Anfragen trotzdem den Endpunkt „Bifrost“ erreichen (alle Modelle der
festen Agenten), weil Model Specs für sie nicht erzwungen werden – die Oberfläche bietet ihn nicht an. Die Kosten laufen
über denselben Schlüssel und dasselbe Budget wie die festen Agenten. Der Endpunkt „Bild-Agent“ (Haiku) wird im Builder
ebenfalls angeboten, weil der Bild-Agent ihn braucht. Mit Onyx können Builder auch den MCP-Server „intranet“ zu eigenen
Agenten hinzufügen – sie durchsuchen dann das Intranet, auch wenn ihre Agentengruppe den Agenten „Intranet“ nicht
enthält. Nur Personen zu Buildern machen, die die Intranet-Inhalte sehen dürfen. Mit der Dokumentensuche
(`DOCS_ENABLED=true`) ist der MCP-Server „intranet“ gar nicht konfiguriert; die Dokumentensuchen (`Lokale-Dokumente-<Nummer>`) lehnen
eigene Agenten ab, auch wenn ein Builder sie hinzufügt.

## Onyx (Intranet-Suche)

Die Onyx-Weboberfläche ist nur von `ONYX_ALLOWED_IPS` erreichbar (`setup.sh` fragt; Caddy antwortet allen anderen mit
404). Grund: Onyx hat eigene Konten mit offener Registrierung, das erste Konto wird Admin, und jedes weitere Konto
könnte die indizierten Intranet-Inhalte durchsuchen. KIRA selbst spricht intern mit Onyx (MCP) und ist nicht betroffen.

1. `https://<onyx-domain>` von einer erlaubten IP öffnen und **direkt nach dem Start** das erste Konto anlegen – es wird
   Admin. Danach die Registrierung in den Onyx-Admin-Einstellungen auf eingeladene Nutzer beschränken (invite-only; die
   Bezeichnung kann sich je Version unterscheiden). (Optional später SSO über Keycloak: Admin → Organization → SSO
   Providers → OIDC; in der Community Edition enthalten.)
2. **LLM:** Admin → Language Models → *Gateways & Routers* → **Bifrost** (oder *Custom Models* → OpenAI-kompatibel):
   Basis-URL `http://bifrost:8080/v1`, API-Schlüssel `VK_ONYX` (`grep ^VK_ONYX /opt/bifrost/env/bifrost.env`), Modelle
   z. B. `anthropic/claude-sonnet-5-5`.
3. **Schlüssel für KIRA:** Service Accounts (API-Schlüssel) brauchen einen Business-/Enterprise-Plan; in der Community
   Edition ein **Access Token** des Onyx-Admins (Settings → Accounts & Access → Access Tokens, *Full access*). Dann
   `bash /opt/kira/setup.sh` – es fragt nach dem Schlüssel und zeigt den Agenten „Intranet“. Das Token handelt als dieser
   Admin: Wird das Konto gelöscht oder läuft das Token ab, verliert KIRA den Zugriff (ein eigenes Onyx-Admin-Konto nur
   für KIRA macht es unabhängig von Personen).
4. **SharePoint:** In Entra eine App-Registrierung mit der Anwendungsberechtigung **`Sites.Selected`** anlegen (statt
   `Sites.Read.All`) und ihr über Microsoft Graph nur Lesezugriff auf die freigegebenen Sites geben (z. B. Dokumente,
   Notizen). In Onyx den Connector „SharePoint“ mit Tenant-ID, Client-ID, Secret und den Site-URLs anlegen. Onyx sieht
   dann nur, was alle sehen dürfen – die Übernahme von SharePoint-Berechtigungen gibt es nur in der kostenpflichtigen
   Version.
5. **Mit den Dokumenten je Agent** (`DOCS_ENABLED`): ein Schlüssel mit Admin-Rechten für den Dokumenten-Sync (das Access
   Token des Admins oder ein Service Account mit der Gruppe Admin) und optional einer für die Suche (`setup.sh` fragt).
   Der Ordner jedes Agenten wird zum Document Set `kira-<agent>`; ein SharePoint-Connector für einen Agenten kommt in
   dasselbe Set (Kapitel „Dokumente je Agent“). Jeder mit einem Onyx-Konto sieht alle Document Sets – Onyx-Konten auf
   Admins beschränken.

OpenSearch braucht `vm.max_map_count=262144` auf dem Host (`setup.sh` warnt; in einem Container auf dessen Host setzen).

## Dokumente je Agent (optional)

Schalter `DOCS_ENABLED` (braucht Onyx). Jeder Agent mit `DOCS=true` durchsucht nur seinen eigenen Ordner auf dem NAS
(`\\<nas>\<freigabe>\<NAME>\`, SMB 2/3, nur lesend, alle 15 Minuten synchronisiert) und nennt seine Quellen als Links
auf die Originaldatei – der Download verlangt die Keycloak-Anmeldung (Client `kira-docs`) und prüft dieselben Gruppen
wie die Agenten. Scans, Handschrift und Fotos liest ein Bildmodell über Bifrost – in der Cloud (eigener Schlüssel
`vk-docs` mit Budget, vom Privacy Guard geprüft, wenn er an ist) oder lokal auf einem vLLM-Server
(`DOCS_VISION_MODE=local`). Agenten mit `TEMPLATES=true` schreiben Briefe nach den Word-/Excel-/PowerPoint-Vorlagen in
`<NAME>/_vorlagen` (Skill `vorlagen-<NAME>`, braucht den Code-Interpreter; Änderungen wirken nach dem nächtlichen
Neustart von LibreChat oder mit `scripts/templates-reload.sh`). Einrichtung, Keycloak-Client, Ordner, Sicherheit und
Fehlersuche: Kapitel „Dokumente je Agent“.

## Code-Interpreter

Mit `CODE_INTERPRETER=true` führen die Agenten mit `CODE=true` (KIRA, Code, Textwerkstatt, Protokoll) Python in einer
Sandbox aus. Das umfasst Berechnungen, Auswertungen hochgeladener Dateien, Diagramme – und **Dokumente**: Das Modell
schreibt die Datei mit python-docx, openpyxl, python-pptx oder reportlab nach `/mnt/data`, und LibreChat zeigt sie
**im Chat** – Word, Excel und PowerPoint mit Vorschau in der Seitenleiste, jede Datei mit Download-Button. Die Dateien
werden in LibreChat wie Uploads gespeichert (mit dem Chat gelöscht, `CHAT_RETENTION`).

```
LibreChat ── kira-code ──► codeapi (API) ─► worker ─► sandbox: eine kleine VM je Lauf (eigener Kernel, kein Netz)
 (signiertes Token, Ed25519, 5 min)                    └► egress gateway ─► file server ─► MinIO   (alles intern)
```

- Stack `/opt/codeinterpreter`: `setup.sh` klont das festgelegte Release (`CODEAPI_VERSION` in `env/versions.env`)
  nach `src/`, erzeugt die Geheimnisse (`env/codeapi.env`) und baut die Images – der erste Build dauert 30 Minuten oder
  länger, spätere Läufe von `setup.sh` bauen nur bei einer neuen Version erneut.
- Anmeldung: LibreChat signiert je Anfrage ein Token mit seinem privaten Schlüssel (`env/librechat.env`); der
  Code-Interpreter kennt nur den öffentlichen Schlüssel. Keine veröffentlichten Ports, kein Internet, kein LAN – die
  Sandbox erreicht nur das Egress-Gateway.
- Eigene Vorlagen (Briefkopf): die `.docx`/`.pptx` im Chat hochladen und KIRA bitten, sie zu verwenden.
- Der eigene Speicher hält Dateien nur 2 Tage (Lifecycle-Regel, von `setup.sh` gesetzt); wer Code ausführen darf:
  Agenten mit `CODE=true`, bei Agenten je Gruppe nur Gruppen, die einen solchen Agenten haben.
- Betrieb: `bash /opt/codeinterpreter/codeapi.sh ps | logs --tail 50 <dienst> | restart` – Einzelheiten im Kapitel
  „Code-Interpreter“.

## Modellanbieter und Ersatzmodelle

**Modellnamen an einer Stelle:** `kira/models.env` – die Modelle der Anbieter (für die Bifrost-Keys freigegeben), das
kleine Modell für Titel, Zusammenfassungen und den Bild-Agenten (`SMALL_MODEL`), das Embedding-Modell, die im Setup
angebotenen Vorgaben, die Modelle des Onyx-Keys und externer Dienste, die Standard-Fallbacks und die Preise für die
Verbrauchsangaben von LibreChat. Eigene Werte gehören nach `env/models.env` (gleiche Namen, nur die geänderten Zeilen;
bleibt bei Updates erhalten), danach `setup.sh`. Nur das Modell je Agent (`MODEL=` in `agents/*.env`), die
Modellgruppen eigener Agenten (`groups.env`) und die Antworten des Setups (`env/setup.env`) stehen woanders – eine neue
Modellgeneration Schritt für Schritt: [Aktualisieren](UPDATING.md), Abschnitt „KI-Modelle“.

Bifrost kennt bis zu drei Anbieter: Claude (Anthropic), OpenAI und Azure OpenAI (`AZURE_ENDPOINT`, `AZURE_DEPLOYMENTS`
in `env/setup.env`, Modelle `azure/<deployment>`). `setup.sh` fragt nach jedem Schlüssel; mindestens einer wird gebraucht.

Fehlt ein Anbieter, listet `setup.sh` jedes genutzte Modell dieses Anbieters auf – Agenten (`agents/*.env`),
Modellgruppen eigener Agenten, Titel und Zusammenfassungen, Embeddings, Bilder, Sprache, Bildübertragung der Dokumente,
den Testbetrieb des Privacy Guards – und fragt nach einem **Ersatzmodell** eines verfügbaren Anbieters. Die
Agenten-Dateien bleiben unverändert: Bifrost leitet die Anfrage mit einer Routing-Regel um (`rp-…` in `bifrost.json`,
z. B. `openai/gpt-6.1-terra` → `azure/gpt-mini`), die Virtual Keys dürfen den Ersatz nutzen, und LibreChat setzt den
Agenten auf den Endpunkt des Ersatzes (kein Claude-Prompt-Caching bei anderen Anbietern). Die Antworten stehen in
`MODEL_REPLACEMENTS` in `env/setup.env` (`anbieter/modell=anbieter/modell …`) – zum Ändern dort bearbeiten oder
löschen und `setup.sh` erneut ausführen.

**Fallbacks:** `setup.sh` erzeugt bei jedem Lauf eine Fallback-Regel je genutztem Chat-Modell (`fb-…` in
`bifrost.json`, berechnet von `scripts/model-fallbacks.py`; Ersatzregeln `rp-…` bekommen die Fallbacks ihres Ziels). Bei
jedem Fehler des Anbieters – Ausfall, Überlastung, Ratenlimit, unbekanntes Modell – probiert Bifrost die Kette der Reihe
nach:

1. dasselbe Modell beim anderen OpenAI-Anbieter: `openai/<modell>` → `azure/<modell>`, wenn Azure OpenAI ein
   Deployment mit diesem Namen hat, `azure/<modell>` → `openai/<modell>`, wenn das Deployment wie ein OpenAI-Modell
   heißt (auch für das Bildmodell, z. B. `azure/gpt-image-2` ↔ `openai/gpt-image-2`);
2. die andere Modellfamilie (`DEFAULT_FALLBACKS` in `models.env`): Claude Sonnet ↔ GPT-6.1 Sol, Opus ↔ GPT-6 Astra,
   Haiku ↔ GPT-6 Luna, GPT-6.1 Terra → Claude Sonnet.

Für ein Modell ohne solchen Standard (z. B. ein Azure-Deployment mit eigenem Namen, ein neues Modell in einem Agenten)
wird einmal gefragt; die Antwort steht in `MODEL_FALLBACKS` (`anbieter/modell=anbieter/modell[,anbieter/modell] …`,
`=none` = kein Fallback). Mit Azure OpenAI fragt `setup.sh`, ob Azure-Modelle auf OpenAI oder Claude ausweichen dürfen
(`AZURE_FALLBACK_OUT`) – `no` hält sie auf anderen Azure-Deployments, die Daten bleiben also in der Azure-Region (z. B.
einer EU-Datenzone); ein Fallback zu einem anderen Anbieter ändert, wo die Anfrage verarbeitet wird. Fallback-Ziele sind
für jeden Virtual Key erlaubt, der das Modell nutzen darf. Nicht für die Prüfungen des Privacy Guards (`vk-guard`), das
lokale Modell (`vllm`) und ein aufgebrauchtes Budget (HTTP 402). Eigene Regeln mit anderen IDs in der Bifrost-Oberfläche
bleiben unberührt; `fb-…` und `rp-…` werden bei jedem Lauf ersetzt.

Embeddings, Bilder und Sprache können ohne Ersatz bleiben (Anthropic hat nichts davon) – diese Funktionen gehen dann nicht.

## Betrieb

| Was | Wie |
|---|---|
| Bifrost-Weboberfläche (Protokolle, Kosten, Budgets) | `https://<BIFROST_UI_DOMAIN>` von den erlaubten IPs (`BIFROST_UI_ALLOWED_IPS`); Rückfallweg `ssh -L 8080:127.0.0.1:8080 root@<host>`, dann `http://localhost:8080`; Anmeldung: `grep ^BIFROST_ADMIN /opt/bifrost/env/bifrost.env` |
| Modelle, Budgets, Schlüssel | Budgets: Admin-Oberfläche, Seite „Zugänge und Budgets“ – oder `/opt/bifrost/config/bifrost.json` (maßgeblich, Änderungen in der Bifrost-Weboberfläche gehen beim Neustart verloren), dann `docker restart bifrost` |
| Externen Dienst hinzufügen | Admin-Oberfläche, Seite „Zugänge und Budgets“ – oder auf dem Server: `python3 -I /opt/kira/scripts/external-service.py add <name> <USD je Tag> <USD je Monat>` – legt den Virtual Key `vk-<name>` mit Budget und 60 Anfragen je Minute an, zeigt den Schlüssel einmal und startet Bifrost neu (`--key sk-bf-…` behält einen Schlüssel, den der Dienst schon hat; `list`, `remove <name>`). Der Dienst nutzt `https://<LLM_API_DOMAIN>/v1` von einer Adresse aus `LLM_API_ALLOWED_IPS`. `setup.sh` fragt solche Dienste nur bei der Erstinstallation auf der Konsole ab |
| Nutzungsbedingungen ändern | `config/terms-of-use.md` bearbeiten, `bash /opt/kira/setup.sh`, dann `scripts/terms-reset.sh` – alle Nutzer müssen erneut zustimmen (LibreChat merkt sich keine Version) |
| Kosten je Nutzer/Schlüssel | `/opt/kira/scripts/usage-report.sh current` (mit `SLACK=true` monatlich automatisch an Slack, in der Sprache von KIRA) |
| Monitoring | Cron alle 5 Min.: Zustand aller Container der eingeschalteten Stacks, auch des Code-Interpreters → Uptime-Kuma-Push „KIRA Container“ (mit `UPTIME_KUMA=true`, sonst Probleme → Slack), Budgetwarnungen → Slack |
| Profile je Nutzer (mehrere Gruppen, `GUARD_EXEMPT_GROUP`, eigene Agenten) | Cron alle 5 Min. `scripts/builder-sync.py` (nur mit Agenten je Gruppe und `env/keycloak-sync.env`); prüfen mit `python3 /opt/kira/scripts/builder-sync.py --dry-run`, Protokoll `journalctl -t kira-builders` |
| Backup | täglich um 02:30 nach `/var/backups/kira/<datum>/` (Bifrost-DB, MongoDB, RAG, Onyx-DB, Uploads, Stand des Dokumenten-Syncs und Download-Protokoll, `/opt`-Stacks inkl. Geheimnisse), 14 Tage; Push „KIRA Backup“ (mit Uptime Kuma), Fehler → Slack |
| Dokumente je Agent | `docker logs -f docs-sync`, `docker exec docs-sync python -m kiradocs.sync --check`; Vorlagen-Skills wirken nach dem nächtlichen Neustart von LibreChat oder mit `scripts/templates-reload.sh` – Kapitel „Dokumente je Agent“ |
| Versionen | `/opt/<stack>/env/versions.env` bearbeiten, danach `bash /opt/kira/setup.sh` (lädt den neuen Tag); neuere Images zu denselben Tags (z. B. `latest`): `bash /opt/kira/setup.sh --update`. Variablen, die mit einem Paket-Update neu hinzukommen, ergänzt `setup.sh` in `versions.env` selbst; gesetzte Versionen bleiben. Vorher sichern. Feste Versionen statt `latest`, wo möglich. Mit Privacy Guard, Bifrost: `BIFROST_TAG` ändern, dann `setup.sh` (baut das Image mit dem Plugin). Was je Komponente zu prüfen ist: [Aktualisieren](UPDATING.md) |
| Caddy | Site-Dateien folgen `env/setup.env` (Abschnitt „Caddy-Site-Dateien“); eigene Sites als weitere `/opt/caddy/config/sites/*.caddy`, `docker exec caddy caddy reload --config /etc/caddy/Caddyfile` |
| Code-Interpreter | `bash /opt/codeinterpreter/codeapi.sh ps` · `… logs --tail 50 sandbox-runner`; Ende-zu-Ende-Test: `scripts/self-test.sh` (Abschnitt „Code interpreter“); Update: `CODEAPI_VERSION` und `CODEAPI_COMMIT` in `/opt/codeinterpreter/env/versions.env`, dann `setup.sh` |
| Privacy Guard | Entscheidungen `docker logs bifrost 2>&1 \| grep 'privacy-guard mode='`, Zahlen `scripts/privacy-report.sh` – Kapitel „Privacy Guard“ |
| Logo und Favicon | die Dateien in `/opt/kira/branding/` ersetzen, `bash /opt/kira/setup.sh` (startet LibreChat neu) – Abschnitt „Branding“ |

**Wiederherstellen** (Stack stoppen, nur die Datenbank starten): `pg_restore -U postgres -d bifrost --clean` (Bifrost;
`rag.dump` genauso in `librechat-vectordb`, `onyx.dump` in `onyx-db`) oder `mongorestore --archive --gzip --drop` (mit
dem Nutzer aus `env/mongodb.env`, `--authenticationDatabase admin`) mit den Dateien aus dem Backup; Uploads und Bilder:
`zcat librechat-uploads.tar.gz | docker cp - librechat:/app` und
`zcat librechat-images.tar.gz | docker cp - librechat:/app/client/public`. Dokumente:
`zcat docs-state.tar.gz | docker cp - docs-sync:/data` und `zcat docs-logs.tar.gz | docker cp - docs-download:/`
(Container gestoppt), dann starten – docs-sync holt die Dateien erneut vom NAS, die Übertragungen kommen aus dem
wiederhergestellten Stand. `opt-stacks.tgz` bei Bedarf nach `/opt` entpacken (auf einem neuen Server **vor** dem Paket –
es enthält die Geheimnisse). Die Indizes von Meilisearch und OpenSearch werden neu aufgebaut.

## Caddy-Site-Dateien

`setup.sh` schreibt die Site-Dateien in `/opt/caddy/config/sites/` bei jedem Lauf aus `env/setup.env` – Änderungen dort
wirken mit dem nächsten `setup.sh`:

| Datei | Aus | Abgeschaltet |
|---|---|---|
| `kira.caddy` | `KIRA_DOMAIN`, `KIRA_ALLOWED_IPS`, `KIRA_LANGUAGE` | – |
| `onyx.caddy` | `ONYX_DOMAIN`, `ONYX_ALLOWED_IPS` | `ONYX_ENABLED=false`: entfernt |
| `llm.caddy` | `LLM_API_DOMAIN`, `LLM_API_ALLOWED_IPS` | leeres `LLM_API_DOMAIN`: entfernt |
| `bifrost.caddy` | `BIFROST_UI_DOMAIN`, `BIFROST_UI_ALLOWED_IPS` | – |
| `kira.d/docs.caddy` | `DOCS_ENABLED` | entfernt |
| `admin.caddy` | `ADMIN_ENABLED`, `ADMIN_DOMAIN`, `ADMIN_ALLOWED_IPS` | entfernt |
| `site.caddy` | `SITE_ENABLED`, `SITE_DOMAIN` | entfernt |

Eine von Hand bearbeitete Datei bleibt erhalten: `setup.sh` erkennt sie (Hash der zuletzt geschriebenen Fassung in
`config/caddy-state/`), legt seine Fassung als `<name>.new` daneben und warnt. Übernehmen: `mv <name>.new <name>`, danach
erneut `setup.sh`. Eine von Hand bearbeitete Datei, deren Schalter ausgeschaltet wird, wird trotzdem abgeschaltet (nach
`<name>.off` verschoben) – eine LLM-API oder Admin-Oberfläche darf nicht erreichbar bleiben. Eigene zusätzliche
Sites: weitere Dateien
`sites/<name>.caddy`, die `setup.sh` nicht anfasst.

## Branding

LibreChat hat keine Einstellung für Logo und Favicon – sie sind Dateien im Image. Der Stack bindet eigene Dateien aus
`/opt/kira/branding/` schreibgeschützt darüber (`compose.yml`), so bleibt das Image unverändert und Updates behalten
das Logo.

| Datei in `branding/` | Größe | Angezeigt als |
|---|---|---|
| `favicon-16x16.png`, `favicon-32x32.png` | 16 / 32 px, transparente Ecken | Browser-Tab |
| `apple-touch-icon-180x180.png` | 180 px, quadratisch ohne Transparenz (iOS rundet ab) | Startbildschirm iPhone/iPad |
| `icon-192x192.png` | 192 px | installierte App (Android, Chrome) |
| `maskable-icon.png` | 512 px, quadratisch, Symbol in den inneren 80 % (Android schneidet auf Kreis/Squircle zu) | installierte App (Android) |
| `logo.svg` | beliebig (40 px hoch angezeigt) | Anmeldeseite – Symbol mit dem Schriftzug KIRAhub |
| `manifest.webmanifest` | – | Name („KIRAhub“), Farben und Symbole der installierten App |

Der Tab-Titel kommt aus `APP_TITLE=KIRAhub` (setup.sh). Logo ändern: die Dateien ersetzen (gleiche Namen und Größen),
`bash /opt/kira/setup.sh` ausführen – es bemerkt die Änderung und startet LibreChat neu (eine ersetzte Datei erreicht
den Container erst nach einem Neustart). `scripts/self-test.sh` prüft, dass der Container die Dateien aus `branding/`
ausliefert. Browser behalten Favicons lange: nach einer Änderung hart neu laden (Strg+F5) oder die Website-Daten
löschen; eine installierte KIRA-App muss eventuell neu installiert werden.

**Eigenes Stylesheet:** Auch für eigenes CSS hat LibreChat keine Einstellung. `setup.sh` schreibt `config/kira.css`
(mit `UI_HIDE_EXTRAS=true` blendet es die Seitenleiste „MCP Server“ und den Button „Fork“ aus, sonst ist es leer);
`compose.yml` bindet es als `/assets/kira.css` ein, und der Startbefehl des Containers verknüpft es mit der Seite des
verwendeten Images – so wirkt es auch nach einem Image-Update ohne `setup.sh`. Die Selektoren folgen dem Markup von
LibreChat (`[data-testid="nav-panel-mcp-builder"]`, der Button mit dem Symbol `lucide-git-fork`); nach einem
LibreChat-Update prüfen, ob beides noch ausgeblendet ist – falls nicht, geht nichts kaputt, es ist nur wieder sichtbar.
`self-test.sh` prüft, dass das Stylesheet aktiv ist.

## Fehlersuche

| Meldung | Ursache / Lösung |
|---|---|
| `$'\r': command not found` beim Start von setup.sh | Datei unter Windows bearbeitet: `sed -i 's/\r$//' /opt/kira/setup.sh` |
| `env file … not found` in Portainer | `setup.sh` ist nicht gelaufen, oder Portainer hat kein Volume `/opt:/opt:ro` |
| Images lassen sich nicht laden | Tag/Registry in `env/versions.env` prüfen (LibreChat: auf `ghcr.io/librechat-ai/…` ausweichen) |
| `setup.sh`: „CODE_INTERPRETER=true needs /dev/kvm“ | keine Hardware-Virtualisierung: in einer VM verschachtelte Virtualisierung und CPU-Typ `host` einschalten; in einem LXC-Container geht es nicht – `CODE_INTERPRETER=false` |
| `setup.sh`: „code interpreter sources are at commit …, expected CODEAPI_COMMIT=…“ | der Tag zeigt auf einen anderen Commit als festgelegt – das Release prüfen; nach einem bewussten Update `CODEAPI_COMMIT` auf dessen Commit setzen, `rm -rf /opt/codeinterpreter/src`, erneut ausführen |
| Code-Interpreter: Build schlägt fehl | `bash /opt/codeinterpreter/codeapi.sh build` zeigt den Schritt; braucht Internet (GitHub, Docker Hub, Paketspiegel) und etwa 30 GB Platte |
| Code-Interpreter: 401 im Self-Test | Schlüsselpaar geändert – `setup.sh` erneut ausführen (es schreibt den öffentlichen Schlüssel nach `codeinterpreter/env/codeapi.env`), dann `bash /opt/codeinterpreter/codeapi.sh up -d` |
| Code-Interpreter: Läufe hängen oder enden mit 5xx | `codeapi.sh logs --tail 80 service-worker sandbox-runner`; `codeapi-sandbox` unhealthy = `/dev/kvm` fehlt im Container oder die Uhr des Hosts geht falsch (NTP) |
| Dokument erscheint nur als Download, ohne Vorschau | Vorschau nur für Word, Excel, PowerPoint und CSV bis zu einigen MB; andere Dateien (PDF, Bilder in Dateien) nur zum Download |
| SSO: „You must have … role“ | Claim `roles` (oder `groups` mit `AGENT_GROUPS=true`) fehlt im ID-Token, oder der Nutzer ist in keiner zugelassenen Gruppe |
| SSO: `redirect_uri` ungültig | die Redirect-URI im Keycloak-Client eintragen (siehe Installation) |
| SSO: Fehler 500 / Timeout bei der Anmeldung | LibreChat erreicht Keycloak nicht: `KEYCLOAK_INTERNAL_IP`, Ausnahme in der LAN-Sperre, Firewall des Keycloak-Servers |
| Agent antwortet nicht / 401 | `BIFROST_API_KEY` (librechat.env) ≠ `VK_LIBRECHAT` (bifrost.env); `docker logs bifrost` |
| 402 | ein Budget ist aufgebraucht – `max_limit` in `bifrost.json` erhöhen oder das Zeitfenster abwarten |
| Websuche leer | `docker logs searxng`; Suchmaschine gesperrt (CAPTCHA) – andere in `searxng/settings.yml` einschalten |
| Agent „Intranet“ fehlt | Onyx aus oder `ONYX_API_KEY` fehlt → Onyx Schritt 3; nach einem Onyx-Neustart `docker restart librechat`; mit `DOCS_ENABLED=true` braucht er `DOCS=true` |
| Dokumente: keine Treffer, NAS-Fehler, Downloads enden bei der Anmeldung | Kapitel „Dokumente je Agent“, Abschnitt „Betrieb und Fehlersuche“ |
| MongoDB startet nicht („Illegal instruction“) | CPU ohne AVX (z. B. Proxmox-CPU-Typ kvm64) – CPU-Typ `host` |
| OpenSearch beendet sich | `vm.max_map_count` zu klein (siehe Onyx) oder zu wenig RAM |
| viele Nutzer kommen nicht hinein | die Grenzen für gemeinsame IPs sind bereits erhöht (`LOGIN_MAX`, keine IP-Sperren); `docker logs librechat` |
| Builder sieht „Agenten erstellen“ nicht | `python3 /opt/kira/scripts/builder-sync.py` (Fehler, Mitglieder); der Nutzer muss in `BUILDER_GROUP` und einer Modellgruppe sein, sich einmal angemeldet haben und in einer Agentengruppe sein; 1 Minute warten |
| Nutzer sieht keine / falsche Agenten | `bash /opt/kira/scripts/user-check.sh <e-mail>` – Rolle, Agentenliste, Builder-Profil; Rolle `USER` = bei der letzten Anmeldung keine passende Gruppe (in Keycloak beheben, ab- und anmelden) |
| `builder-sync.py`: Keycloak HTTP 401/403 | `bash /opt/kira/scripts/keycloak-check.sh` – Token-Inhalt und Gruppen-API (401 = Client-Scope `kc-admin-api` fehlt, 403 = Rollen `view-users`/`query-groups` fehlen oder `/admin` wird vom Proxy vor Keycloak gesperrt) |
| „Beim Verarbeiten der Audiodatei ist ein Fehler aufgetreten“ | die Spracherkennung lieferte keinen Text (Stille, Mikrofon, Empfindlichkeit) oder einen Serverfehler – `docker logs librechat \| grep -i stt` |

## Sicherheit

Vollständige Prüfung mit Bedrohungsmodell, Testergebnissen und Restrisiken: Kapitel „Sicherheitsprüfung“.

Was das Paket tut:

- **Anmeldung nur über Keycloak** (PKCE, Pflichtrolle/-gruppe); keine lokalen Konten, keine Registrierung, kein
  Passwort-Reset und keine geteilten Links in LibreChat. Nutzer können keine Agenten (außer Builder, siehe „Eigene
  Agenten“), Prompts, Skills, MCP-Server oder Presets anlegen; Erinnerungen sind aus; Code läuft nur in der KVM-Sandbox
  des Code-Interpreters (falls eingeschaltet).
- **Netzwerke:** Datenbanken haben kein Internet; interne Netzwerke zwischen den Stacks; nur Caddy veröffentlicht Ports.
  Die LAN-Sperre hindert Container mit Internet daran, das LAN und den Host zu erreichen (Ausnahmen: Keycloak :443 nur für
  LibreChat, Onyx und den Anmeldedienst der Dokumente, das NAS :445 nur für den Dokumenten-Sync, DNS), und kein
  Container-Netzwerk – auch kein internes – erreicht Dienste des Hosts. Mit Keycloak im LAN hat LibreChat gar kein
  Internet (nur Keycloak und DNS).
- **Bifrost:** Virtual Key für jede Anfrage Pflicht, keine direkten Anbieter-Schlüssel, Admin-Anmeldung für die
  Weboberfläche, Weboberfläche nur von erlaubten IPs (plus 127.0.0.1 für den SSH-Tunnel); LLM-API von erlaubten IPs, nur
  OpenAI-Endpunkte. CORS nur für die Bifrost-Weboberfläche selbst (`allowed_origins`), damit Skripte auf anderen Seiten
  die Admin-API eines angemeldeten Admins nicht nutzen können. Chat-Inhalte werden nicht protokolliert, außer es ist
  eingeschaltet (`LOG_CHAT_CONTENT`).
- **Onyx** nur von erlaubten IPs (siehe oben). **Websuche:** Die LAN-Sperre hindert Firecrawl und seinen Browser daran,
  private Adressen zu erreichen (SSRF über Weiterleitungen – CVE-2024-56800 ist in der Firecrawl-API behoben, sein
  Playwright-Dienst ist upstream nicht patchbar). Firecrawl und SearXNG sind nur von LibreChat erreichbar; RabbitMQ läuft
  ohne seine Management-Weboberfläche.
- **Agenten:** keine OpenAPI-Actions, keine eigenen MCP-Server – ein Agent kann keine beliebigen Adressen aus dem Stack
  heraus aufrufen; interne Adressen für Websuche, Endpunkte und MCP stehen auf einer Erlaubnisliste (`allowedAddresses`).
- **Geheimnisse** nur in `env/` (700/600), zufällig erzeugt; nicht in Portainer, nicht im Paket. Slack- und
  Uptime-Kuma-URLs gehen über `-K` an curl, nicht über die Kommandozeile.
- Links der Form `…?prompt=…&submit=true` füllen nur den Prompt aus (`autoSubmitFromUrl: false`); `/api/config` zeigt
  keine Build-Informationen (`buildInfo: false`).
- Container mit `no-new-privileges`, `cap_drop: ALL` (außer Onyx, der Firecrawl-API und MinIO und Sandbox-Runner des
  Code-Interpreters – ihre Images brauchen die Standard-Capabilities), Speichergrenzen (außer Onyx), Log-Rotation; kein
  Container bekommt den Docker-Socket.
- **Dokumente je Agent** (optional): Jeder Agent durchsucht nur seinen eigenen Ordner (in der Konfiguration festgelegt,
  vom Suchdienst erneut gegen die Rolle des Nutzers geprüft; eigene Agenten werden abgelehnt); Downloads nur nach
  Keycloak-Anmeldung mit denselben Gruppenregeln, gefälschte Anmelde-Header aus dem Browser werden entfernt; der Sync
  erreicht nur das NAS auf Port 445 – Einzelheiten in den Kapiteln „Dokumente je Agent“ und „Sicherheitsprüfung“.
- **Code-Interpreter** (optional): eine KVM-MicroVM je Lauf ohne Netzwerk, Anmeldung nur mit von LibreChat signierten
  Token, keine Ports, nur internes Netzwerk, Quellen auf den Release-Commit festgelegt – Einzelheiten im Kapitel
  „Sicherheitsprüfung“.
- **Profil-Abgleich:** Der Keycloak-Service-Account liest nur Nutzer und Gruppen (`view-users`, `query-groups`); sein
  Secret und das Token gehen über stdin an curl; die Zustandsdatei (Keycloak-Nutzer-IDs) ist nur für root lesbar.
  Für die Dokumentensuche schreibt er `config/docs-users.json` (E-Mail-Adressen der Nutzer in mehreren Gruppen und
  ihre Agenten).

Empfohlen außerhalb des Pakets (von hier nicht prüfbar):

- **Firewall** des Servers (oder des Hypervisors): TCP 80/443 nur von <PROXY-IP>, 22 und 9443 (Portainer = root auf dem
  Host) nur aus dem Admin-Netz.
- **Backups** in `/var/backups/kira` enthalten die Geheimnisse aus `env/`, alle Chats und die übertragenen
  Dokumenttexte unverschlüsselt (Ordner 700) – nur verschlüsselt auf ein anderes System kopieren.
- **Image-Versionen festlegen:** `SEARXNG_TAG`, `FIRECRAWL_PLAYWRIGHT_TAG` und `FIRECRAWL_NUQ_TAG` stehen auf `latest`;
  sie werden nur mit `setup.sh --update` aktualisiert, nicht bei einem normalen Lauf. Bei Bedarf per Digest festlegen
  (`image@sha256:…`).
- **Budget:** Alle KIRA-Nutzer teilen sich einen Virtual Key – ein Nutzer kann das Budget für alle aufbrauchen; das
  Nachrichtenlimit je Nutzer (`MESSAGE_LIMIT`) bremst das.
- Updates: Releases von LibreChat/Bifrost/Onyx regelmäßig auf Sicherheitsfixes prüfen und die Tags in
  `env/versions.env` anheben.
- **Bekannte Restrisiken** (akzeptiert): Builder erreichen mit selbst gebauten API-Anfragen den Endpunkt „Bifrost“ der
  festen Agenten (siehe „Eigene Agenten“); Firecrawls Redis hat kein Passwort (nur internes Netzwerk, Redis lehnt
  HTTP-artige Anfragen ab); MongoDB-Backup und `terms-reset.sh` übergeben das Datenbankpasswort auf der Kommandozeile
  (Host nur für root); keine Content-Security-Policy für LibreChat (seine Artefakte laden Code aus externen Sandboxes);
  Dokumente: Wer einen Agenten sieht, sieht alle Dateien seines Ordners, Texte in den Dokumenten können versuchen, den
  Agenten zu steuern (Prompt Injection) – nur vertrauenswürdige Personen schreiben in die NAS-Ordner.

## Hinweise

- **Oberfläche für Nutzer:** Lesezeichen (Markierungen für Chats) an; Prompt-Bibliothek, Skills, Erinnerungen, Presets,
  Marktplatz aus; „+“/multiConvo (zwei Antworten nebeneinander) nur für Admins. Festgelegt in
  `scripts/librechat-config.py` (`interface`); die Gruppenrollen übernehmen ihre Berechtigungen von dort
  (`agent-groups.js`).
- **Datenschutz:** Nutzerdaten und Chat-Inhalte in Bifrost sind Schalter (siehe oben). Bevor andere Personen KIRA
  nutzen, ihnen sagen, was wie lange gespeichert wird, und die Auftragsverarbeitungsbedingungen von Anthropic/OpenAI
  prüfen – diese Hinweise sind unverbindlich und keine Rechtsberatung.
- **Prompt-Caching (Claude):** LibreChat schickt `cache_control` mit jeder Anfrage; Anthropic speichert den Verlauf
  5 Minuten zwischen, wiederholte Teile kosten dann etwa ein Zehntel. Prüfen: ab der zweiten Frage im selben Chat zeigt
  der Bereich „Kontextfenster“ „Cache gelesen“ > 0, und zwischengespeicherte Token erscheinen in der
  Bifrost-Weboberfläche.
- **Oberflächensprache:** LibreChat folgt selbst der Browsersprache; Caddy (`sites/kira.caddy`, von `setup.sh`
  ergänzt) setzt deshalb das Cookie `lang=de-DE` (`KIRA_LANGUAGE=en`: `en-US`), solange der Browser keins hat – Nutzer
  können trotzdem unter Einstellungen → Allgemein → Sprache wechseln. Auch die Bifrost-Weboberfläche folgt der
  Browsersprache (Deutsch enthalten); zeigt sie Englisch, einmal auf der Anmeldeseite oder über die Befehlspalette
  „Deutsch“ wählen (wird im Browser gespeichert).
- **Code-Ausführung** nur mit `CODE_INTERPRETER=true` (Abschnitt „Code-Interpreter“); ohne ihn schreibt der Code-Agent
  Code, führt ihn aber nicht aus.
- **Lokales LLM später:** einen Anbieter (z. B. `vllm`/`ollama`) in `bifrost.json` ergänzen und für den Schlüssel
  `vk-librechat` erlauben, dann `MODEL=` in einer Agenten-Datei anpassen.
