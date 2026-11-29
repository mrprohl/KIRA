# Sicherheitsprüfung

Prüfung des KIRA-Stack-Pakets (Stacks `caddy`, `kira`, `bifrost`, `websearch`, `onyx`, `codeinterpreter`, `docs`, `admin`, `site`) mit
Stand **29.11.2026**, Versionen LibreChat v0.8.9 (neuestes Release), Bifrost v2.6.0, Firecrawl 2.11, Code-Interpreter
v1.10.13. Geprüft: Code, Skripte, erzeugte Konfiguration und die Netzwerkregeln (Firewall-Regeln mit echtem Verkehr in
Network Namespaces getestet). Nicht geprüft: der laufende Server, Keycloak, der Hypervisor, der vorgeschaltete Proxy –
siehe „Außerhalb des Pakets“.

Überblick über Netzwerke und Container: Kapitel „Netzwerke und Container“. Gruppen und Berechtigungen: Kapitel
„Überblick“, Abschnitt „Eigene Agenten“.

## Ergebnis

Kein kritischer Befund. Die Schutzmaßnahmen sind unten nach Bereichen aufgeführt; einige kleine Restrisiken sind
akzeptiert und unter „Akzeptierte Restrisiken“ aufgelistet.

## Bedrohungsmodell

| Wer / was | Ziel | Hauptschutz |
|---|---|---|
| Jeder im Internet | einen Dienst erreichen, sich anmelden | nur Caddy veröffentlicht Ports; Anmeldung nur über Keycloak; Admin-Oberflächen nur von erlaubten IPs |
| Angemeldeter Nutzer | mehr nutzen als erlaubt (Agenten, Modelle, Geld) | Rolle je Keycloak-Gruppe, Agentenliste von LibreChat erzwungen, Budgets in Bifrost, Nachrichtenlimit |
| Builder | teure Modelle, Agenten teilen, an Internes kommen | Modellgruppen, keine Teilen-Berechtigung, keine Actions oder eigenen MCP-Server; Code nur in der Sandbox und nur, wenn seine Gruppe Code ausführen darf |
| Vom Modell geschriebener Code (auch über Prompt Injection in einem Dokument oder einer Webseite gesteuert) | Geheimnisse lesen, LAN oder Host erreichen, weiterlaufen | eine KVM-MicroVM je Lauf ohne Netzwerk, Egress-Gateway, interne Netzwerke, keine Host-Dienste aus Container-Netzwerken, Grenzen |
| Bösartige Webseite (Websuche) | den Scraper interne Adressen aufrufen lassen (SSRF) | LAN-Sperre, rein interne Netzwerke, Firecrawl-Fix für Weiterleitungen |
| Kompromittierter Container | sich ins LAN, auf den Host, in andere Stacks ausbreiten | LAN-Sperre, ein internes Netzwerk je Stack, `cap_drop`, `no-new-privileges`, kein Docker-Socket |
| Skript auf einer anderen Webseite | die Sitzung eines angemeldeten Admins nutzen | CORS von Bifrost nur für die eigene Oberfläche, `X-Frame-Options: DENY` |
| Angemeldeter Nutzer (Dokumente) | Dokumente eines Agenten lesen, den er nicht sieht | Suche je Agent festgelegt und gegen die Rolle geprüft; Downloads nur nach Anmeldung mit derselben Gruppenregel; Anmelde-Header aus dem Browser entfernt |
| Verfasser einer Datei in einem NAS-Ordner (oder eine präparierte Datei) | den Agenten steuern (Prompt Injection), einen Dateiparser ausnutzen | Schreibzugriff auf die Ordner nur für vertrauenswürdige Personen; Parser laufen in `docs-sync` ohne Internet, nur NAS und Onyx erreichbar, schreibgeschütztes Root-Dateisystem, uid 10001, Grenzen; gerenderte Seiten in der Größe begrenzt |

## Schutzmaßnahmen nach Bereich

### Erreichbarkeit (Caddy)

- Nur Caddy veröffentlicht Ports: 80, 443 und `127.0.0.1:8080` (Bifrost-Oberfläche über SSH-Tunnel als Rückfallweg; der
  normale Weg ist eine eigene Domain von den erlaubten IPs, von `setup.sh` abgefragt).
- Onyx, die LLM-API und die Bifrost-Oberfläche nur von erlaubten IPs (`*_ALLOWED_IPS`); die LLM-API leitet nur
  `/v1/chat/completions`, `/v1/responses` und `/v1/models` weiter, alles andere bekommt 404.
- Hinter einem vorgeschalteten Proxy wird nur diesem bei der Client-IP vertraut (`trusted_proxies_strict`). Hält der
  Proxy die Zertifikate (`UPSTREAM_PROXY_CERTS=true`), nutzt Caddy Zertifikate seiner eigenen internen CA
  (`local_certs`, kein Let's Encrypt, kein Port 80 aus dem Internet); die Strecke vom Proxy ist trotzdem verschlüsselt.
- Sicherheits-Header: HSTS, `nosniff`, `X-Frame-Options: DENY`, Referrer-Policy, kein `Server`-Header; Upload-Grenze
  50 MB (KIRA) und 10 MB (LLM-API).
- Werte aus dem Setup (Domains, IP-Listen, E-Mail) werden gegen strenge Muster geprüft, bevor sie in die
  Caddy-Konfiguration geschrieben werden – keine Einschleusung von Caddy-Direktiven.

### Anmeldung und Berechtigungen (LibreChat)

- Anmeldung nur über Keycloak (OIDC mit PKCE); keine lokalen Konten, keine Registrierung, kein Passwort-Reset, kein
  Löschen von Konten, keine geteilten Links.
- Zugang nur mit einer Pflichtrolle oder -gruppe im ID-Token (`OPENID_REQUIRED_ROLE`); Admins über Gruppe/Rolle.
- Agenten je Gruppe: Jede Keycloak-Gruppe bekommt eine LibreChat-Rolle mit eigener Agentenliste; Nutzer ohne passende
  Gruppe bekommen die Rolle `USER` und sehen keinen Agenten. Die Model Specs werden erzwungen, ein Nutzer kann also mit
  selbst gebauten Anfragen keine anderen Agenten ausführen.
- Eigene Agenten nur für Mitglieder von `BUILDER_GROUP` **und** einer Modellgruppe; die Modelle werden je Nutzer
  eingeschränkt und von LibreChat bei jeder Nachricht geprüft. Builder können Agenten nicht teilen. Admins bekommen
  alle Modelle und Parameter.
- Für Nutzer aus: Prompt-Bibliothek, Skills, Erinnerungen, Presets, Marktplatz, „+“ (multiConvo, nur Admins),
  OpenAPI-Actions, eigene MCP-Server; Code-Ausführung nur mit dem Code-Interpreter, für Agenten mit `CODE=true`.
- Links mit `?prompt=…&submit=true` füllen nur den Prompt aus; `/api/config` zeigt keine Build-Informationen.

### Produktseite (optional)

- Statische Dateien, die Caddy auf einer eigenen Domain ausliefert (`SITE_ENABLED`, [Produktseite](../site/README.md)):
  kein Skript, kein Formular, kein Cookie, nichts dahinter. Nur `GET`/`HEAD`; keine Punkt-Dateien.
- `Content-Security-Policy: default-src 'none'` mit nur eigenen Stilen und Bildern, kein Einbetten, keine Formulare;
  HSTS, `nosniff`, `Referrer-Policy: no-referrer`, kein `Server`-Header.
- „Anmelden“ ist ein fester Link zu KIRA, beim Bauen der Seite aus geprüften Werten geschrieben – kein
  Weiterleitungs-Parameter.

### LLM-Gateway (Bifrost)

- Für jede Anfrage ist ein Virtual Key Pflicht (`enforce_auth_on_inference`); keine direkten Anbieter-Schlüssel
  (`allow_direct_keys: false`).
- Budgets je Schlüssel und Zeitfenster; externe Dienste zusätzlich 60 Anfragen je Minute und nur Haiku/Sonnet.
- Admin-Anmeldung für die Weboberfläche (zufälliges Passwort in `env/`).
- CORS (`allowed_origins`) nur für die Bifrost-Oberfläche selbst – Skripte auf anderen Seiten, auch auf der KIRA-Seite,
  können die Admin-API nicht mit der Sitzung eines angemeldeten Admins nutzen.
- Chat-Inhalte werden nicht protokolliert, außer es ist eingeschaltet (`LOG_CHAT_CONTENT`); Aufbewahrung einstellbar.
- Optionaler Privacy Guard (Kapitel „Privacy Guard“): Anfragen mit personenbezogenen oder geheimen Daten oder einem
  heiklen Sicherheitsbefund beantwortet ein lokales Modell, schädliche Anfragen werden abgelehnt (je eine Strenge
  1–10); fail-closed, wenn eine Prüfung ausfällt. Modi: `observe` (zählt nur), `inform` (Hinweis, was die Strenge
  ablehnt, wird abgelehnt, alles andere beantwortet das Modell des Agenten), `enforce` (lokal antworten, ablehnen) – Kapitel „Privacy
  Guard“, „Die Modi im Überblick“; Testbetrieb mit Cloud-Modellen (eigener Virtual Key `vk-guard`, optional ein eigener
  Anbieter-Schlüssel). Bifrost läuft dann als eigener Build mit dem Plugin und darf genau die vLLM-Server im LAN
  erreichen (ip:port). Die Prüfungen sind Sprachmodelle – keine Garantie, die Auftragsverarbeitungsverträge bleiben
  nötig. Kategorienamen aus den Antworten der Prüfmodelle werden auf die bekannten Namen reduziert, bevor sie einen
  Hinweis (Markdown) oder das Protokoll erreichen – ein geprüfter Text kann über eine gesteuerte Antwort des Prüfmodells
  keine Links oder Protokollzeilen einschleusen. Eigene Texte (`env/guard-messages.json`) und
  `KIRA_LANGUAGE`/`GUARD_LANGUAGE` prüft `setup.sh`, bevor Bifrost neu startet.
- Optionaler Code-Interpreter (`CODE_INTERPRETER`): Vom Modell geschriebener Code läuft in einer KVM-MicroVM je Lauf
  (eigener Gast-Kernel, darin NsJail und seccomp, signierte Ausführungsmanifeste – die Härtung des Projekts bleibt an).
  Der Stack hat keine veröffentlichten Ports, kein Internet und kein LAN (`codeinterpreter_backend` ist intern); die
  Sandbox erreicht nur ihr Egress-Gateway. LibreChat signiert je Lauf ein Token (Ed25519, 5 Minuten); der
  Code-Interpreter kennt nur den öffentlichen Schlüssel. Restrisiko: Ein Ausbruch aus der Sandbox landete auf dem
  KIRA-Server – Host und `CODEAPI_VERSION` aktuell halten.

### Netzwerke und Egress

- Datenbanken und Caches haben kein Internet und sitzen nur im internen Netzwerk ihres eigenen Stacks.
- Gemeinsame interne Netzwerke verbinden je einen Client mit einem Dienst: Caddy und Bifrost haben ein Netzwerk je
  Client (`kira-proxy-*`, `kira-llm-*`, `kira-docsweb-*`), ein kompromittierter Client (z. B. Onyx oder der
  Dokumenten-Sync) erreicht also weder LibreChat noch die RAG-API noch einen anderen Client; `kira-search`,
  `kira-onyx`, `kira-code`, `kira-docs` (nur LibreChat und der Dienst), `kira-docs-onyx`.
- Admin-Oberfläche (optional): `admin-web` erreicht die Datenbanken von Bifrost und LibreChat über je ein Netzwerk
  (`kira-admin-*`) mit Nur-Lese-Konten und ist selbst nur von Caddy aus erreichbar (`kira-adminweb-app`). Kein
  Docker-Socket, kein Internet; den Zustand des Servers liest sie aus Dateien, die der Host schreibt. Namen und
  Chat-Inhalte nur nach einer Freischaltung mit Begründung, jeder Zugriff in einem verketteten Protokoll. Änderungen
  (Agenten, Gruppen, Modelle) sind Aufträge in einer Warteschlange: Ein Skript auf dem Host prüft sie gegen eine feste
  Liste von Dateien und Formen, startet `setup.sh` und legt die Dateien zurück, wenn es ablehnt – eine kompromittierte
  Oberfläche kann höchstens beauftragen, was ein Admin könnte, nie ein Geheimnis lesen, ein Skript schreiben oder
  eine geschützte Einstellung ändern (erlaubte IPs, LAN-Sperre, Privacy Guard, Protokollierung – nur mit
  `ADMIN_EDIT_PROTECTED=true`, gesetzt auf dem Server). Ein von einem Modell gezeichnetes Symbol baut der Server nur aus
  einfachen Formen neu auf (Zahlen, Weiß, eine Akzentfarbe) – sonst erreicht nichts aus der Antwort die Datei. Die Erstinstallation im Browser (`setup.sh --web`) lauscht
  nur auf 127.0.0.1 und verlangt einen Einmal-Code (fünf falsche Codes beenden sie) –
  [Admin-Oberfläche](../admin/README.md). `setup.sh --web-lan` öffnet sie stattdessen ins Netz: derselbe Code, Anfragen
  nur über die IP-Adresse (kein Name – DNS-Rebinding), aber ohne Verschlüsselung – siehe „Akzeptierte Restrisiken“.
- LAN-Sperre (`kira-egress-firewall`): Container mit Internet erreichen weder LAN noch Host. Ausnahmen: DNS-Server des
  Hosts (Port 53), Keycloak auf Port 443 – **nur für LibreChat, Onyx und den Anmeldedienst der Dokumente** – und das NAS
  auf Port 445 **nur für den Dokumenten-Sync** (der sonst nichts bekommt).
- Kein Container-Netzwerk erreicht Dienste des Hosts (SSH, Portainer …): Die LAN-Sperre verwirft neue Verbindungen zum
  Host aus den Egress-Netzwerken **und** aus allen internen Netzwerken (`172.30.0.0/16` – Docker hält interne Netzwerke
  von LAN und Internet fern, aber nicht von den eigenen Adressen des Hosts).
- Mit Keycloak im LAN hat LibreChat **gar kein Internet** (nur Keycloak und DNS).

Mit echtem Verkehr getestet (Network Namespaces, iptables wie auf dem Server):

| Netzwerk | Keycloak:443 | Internet:443 | DNS |
|---|:-:|:-:|:-:|
| LibreChat (`kira-outbound`) | ✔ | gesperrt | ✔ |
| Onyx (`onyx-outbound`) | ✔ | ✔ | ✔ |
| Bifrost (`bifrost-outbound`) | gesperrt | ✔ | ✔ |
| Websuche (`websearch-outbound`) | gesperrt | ✔ | ✔ |

### Websuche (SSRF)

- Die Firecrawl-API 2.11 enthält den Fix für CVE-2024-56800 (Weiterleitungen auf interne Adressen). Ihr
  Playwright-Dienst ist upstream nicht patchbar – die LAN-Sperre hindert ihn daran, private Adressen zu erreichen.
- Firecrawl und SearXNG sind nur von LibreChat erreichbar (`kira-search`); LibreChat akzeptiert für die Websuche nur
  diese internen Adressen (`allowedAddresses`).
- RabbitMQ läuft ohne seine Management-Weboberfläche; Redis lehnt HTTP-artige Anfragen ab.

### Agenten und Werkzeuge

- Fähigkeiten: Dateisuche, Websuche, Artefakte, Kontext, das Bildwerkzeug, Code-Ausführung (nur mit
  `CODE_INTERPRETER=true`, siehe unten). Keine OpenAPI-Actions, keine eigenen MCP-Server – ein Agent kann keine
  beliebigen Adressen aus dem Stack heraus aufrufen.
- Werkzeugbibliothek nur mit „OpenAI Image Tools“ (Google, Wolfram, Tavily, … werden nicht geladen).
- „Übergaben“ (Handoffs) lassen sich in LibreChat v0.8.9 nicht abschalten; unkritisch, weil Übergaben nur an Agenten
  gehen, die der Nutzer ohnehin sieht.

### Code-Interpreter (optional)

- Jeder Lauf bekommt seine eigene KVM-MicroVM (eigener Gast-Kernel, darin NsJail und seccomp, eigener Nutzer je Lauf,
  2 GB, 2 vCPUs, 300 s). Die VM hat kein Netzwerk; der Launcher leitet nur zum Egress-Gateway weiter, das nur Dateien und
  Werkzeugaufrufe durchlässt (signierte Ausführungsmanifeste). `KVM_ENABLED=false` wird nie genutzt.
- Der Stack veröffentlicht keine Ports und sitzt im internen Netzwerk `codeinterpreter_backend` (kein Internet, kein
  LAN, keine Host-Dienste). LibreChat erreicht nur die API `codeapi:3112` über `kira-code`.
- Anmeldung: LibreChat signiert je Anfrage ein Token (Ed25519, 5 Minuten, Issuer/Audience geprüft); der
  Code-Interpreter kennt nur den öffentlichen Schlüssel. Ohne gültiges Token kein Lauf (`LOCAL_MODE=false`).
  Remote-Bridge (externe Sandboxes) aus. Dateien und Ausgaben sind je Nutzer getrennt (die Nutzer-ID im Token).
- Wer Code ausführen darf: nur Agenten mit `CODE=true`; bei Agenten je Gruppe nur Gruppen, die einen solchen Agenten
  haben (LibreChat-Berechtigung `RUN_CODE`).
- Quellen: Das festgelegte Release wird vor dem Build gegen seinen Commit geprüft (`CODEAPI_COMMIT`) – ein verschobener
  Tag wird abgelehnt. Eigene Geheimnisse statt der Beispiele des Projekts (`env/codeapi.env`, 600).
- Dienste mit `no-new-privileges`, `cap_drop: ALL` (Redis: nur die Capabilities zum Nutzerwechsel), Speichergrenzen;
  der Sandbox-Runner behält die Einstellungen des Projekts (er startet die VMs und die Nutzer je Lauf) mit einer
  Speichergrenze für alle VMs zusammen.
- Dateien in seinem Speicher (MinIO) werden nach 2 Tagen gelöscht (Lifecycle-Regel von `setup.sh`); Ergebnisse werden in
  LibreChat gespeichert und mit dem Chat gelöscht (`CHAT_RETENTION`).

### Dokumente je Agent (optional)

- Ein Onyx-Document-Set je Agent (`kira-<agent>`); die kostenlose Onyx-Edition kann sie nicht auf Gruppen beschränken,
  deshalb setzt KIRA die Trennung selbst durch: Jeder Agent hat seinen eigenen MCP-Eintrag `Lokale-Dokumente-<Nummer des Agenten>` (Agentenname in
  der Konfiguration festgelegt, nicht vom Modell gewählt); `docs-search` prüft einen gemeinsamen Schlüssel, lehnt eigene
  Agenten ab (`X-Agent-Id` ist bei gespeicherten Agenten gesetzt) und prüft die Rolle des Nutzers
  (`{{LIBRECHAT_USER_ROLE}}`) gegen `config/docs-agents.json`. Der Onyx-MCP-Server („intranet“, ganzer Index) ist nicht
  konfiguriert, solange die Dokumentensuche an ist.
- Downloads: Caddy entfernt `X-Auth-Request-*` aus dem Browser, fragt den Anmeldedienst (oauth2-proxy, Keycloak-Client
  `kira-docs`, PKCE, Cookie `__Secure-`, Pfad `/dokumente`) und übernimmt nur E-Mail und Gruppen; `docs-download` prüft
  die Gruppen wie KIRA (die Agenten aller Gruppen des Nutzers, Admins alle), antwortet für alles andere mit 404,
  liefert `_vorlagen` nie aus, lehnt Pfade außerhalb des Agentenordners ab, liefert Dateien außer PDF/Bildern nur als
  Anhang mit `nosniff` und Bilder mit `CSP: sandbox`. Getestet: gefälschte Header ohne Sitzung enden bei der Anmeldung.
- Netzwerke: `docs-sync` erreicht nur das NAS ip:445 (Kette `KIRA-EGRESS-DOCS`, kein Internet, kein DNS), `docs-login`
  nur Keycloak (wie LibreChat), `docs-search` und `docs-download` haben keinen Zugang nach außen; `docs-download` und
  `docs-search` lesen die Kopie schreibgeschützt (`docs-search` nur den ausgelesenen Text der Dokumente des aufrufenden
  Agenten). LibreChat erreicht nur `docs-search` (`kira-docs`), nicht die Onyx-API (`kira-docs-onyx`).
  Container `read_only`, `no-new-privileges`, `cap_drop: ALL`, Speicher- und Prozessgrenzen, uid 10001; PDF-Seiten
  werden mit Größenbegrenzung gerendert.
- Vorlagen-Skills: `docs-sync` gehört `/opt/docs/skills`; `setup.sh` (root) folgt dort abgelegten Links nicht,
  LibreChat bindet den übergeordneten Ordner schreibgeschützt ein, Links lösen sich also im Container auf; Dateinamen und
  Skill-Text werden innerhalb der Grenzen von LibreChat erzeugt (ein ungültiger Skill würde den Start von LibreChat
  verhindern).
- Das NAS-Konto liest nur; Geheimnisse in `/opt/docs/env/` (600). Download-Protokoll (E-Mail, Datei) und das
  Anmeldeprotokoll von `docs-login` nur, wenn eingeschaltet, mit täglicher Löschung nach den eingestellten Tagen
  (Docker-Log-Rotation für das Anmeldeprotokoll).
- Bildmodell: in der Cloud (`vk-docs` mit Budget, vom Privacy Guard geprüft) oder lokal auf vLLM
  (`DOCS_VISION_MODE=local`, Bifrost erreicht genau seine ip:port, nichts verlässt das Haus). Es gibt keine OCR mehr auf
  dem KIRA-Server – weniger Pakete im Image, aber im Cloud-Modus geht jede Seite ohne Textebene an den Anbieter.
- Der Onyx-Schlüssel von `docs-sync` hat Admin-Rechte (die Ingestion-API verlangt das) – er bleibt im Container, der die
  Dateien zerlegt. In der Community Edition gibt es keine Service Accounts: Die Schlüssel sind Access Tokens eines
  Onyx-Admins (Vollzugriff) – `docs-search` und LibreChat halten dann ebenfalls ein Admin-Token; ein eigenes
  Onyx-Admin-Konto nur für KIRA nutzen, die Token nur in `env/` (600) aufbewahren und bei Ablauf erneuern.

### Geheimnisse

- Nur in `env/` jedes Stacks (Ordner 700, Dateien 600); mit `openssl rand` erzeugt; nicht im Paket, nicht in Portainer,
  nicht in der erzeugten Konfiguration (`librechat.yaml` und `bifrost.json` verweisen nur auf Umgebungsvariablen).
- Slack-/Uptime-Kuma-URLs und das Secret des Keycloak-Service-Accounts gehen über stdin (`-K`) an curl, nicht über die
  Kommandozeile; das Backup übergibt das MongoDB-Passwort an `mongodump` in einer Konfigurationsdatei im Container
  (nicht als Argument, das in der Prozessliste des Hosts sichtbar wäre).
- Die Caddy-Site-Dateien folgen `env/setup.env`: Ein geleertes `LLM_API_DOMAIN` entfernt die LLM-API, geänderte erlaubte
  IPs wirken mit dem nächsten `setup.sh`; von Hand bearbeitete Dateien bleiben, werden aber abgeschaltet, wenn ihr
  Schalter ausgeschaltet wird.
- Die Zustandsdatei des Builder-Abgleichs (Keycloak-Nutzer-IDs) ist nur für root lesbar.

### Container

- `no-new-privileges` überall außer beim Sandbox-Runner des Code-Interpreters; `cap_drop: ALL` außer bei Onyx, der
  Firecrawl-API, MinIO und dem Sandbox-Runner (ihre Images brauchen die Standard-Capabilities); Speichergrenzen außer bei
  Onyx; Log-Rotation; kein Container bekommt den Docker-Socket; nur der Sandbox-Runner bekommt ein Gerät (`/dev/kvm`).

### Keycloak-Service-Account (Builder-Abgleich)

- Liest nur Nutzer und Gruppen (`realm-management`: `view-users`, `query-groups`); die Admin-API wird vom Host aus
  erreicht, nicht aus einem Container; sein Secret und das Token gehen über stdin an curl; die Zustandsdatei
  (Keycloak-Nutzer-IDs) ist 600. Fehler gehen einmal an Slack, plus eine Meldung bei Wiederherstellung.

### Skripte

- `shellcheck` und `pyflakes` ohne Befund; alle Werte, die an JavaScript in den Containern übergeben werden, sind base64-
  oder JSON-kodiert (keine Einschleusung); temporäre Dateien mit restriktiver `umask`.

## Akzeptierte Restrisiken

| Risiko | Warum akzeptiert |
|---|---|
| Builder erreichen mit selbst gebauten API-Anfragen den Endpunkt „Bifrost“ der festen Agenten (und seine Modelle) | die festen Agenten laufen darauf; ihn zu schließen würde sie für Builder kaputt machen. Budgets und Nachrichtenlimit gelten weiter |
| Firecrawls Redis hat kein Passwort | nur im internen Netzwerk der Websuche; Redis lehnt HTTP-artige Anfragen ab; ein Passwort ließ sich hier nicht testen |
| MongoDB-Backup und `terms-reset.sh` übergeben das Datenbankpasswort auf der Kommandozeile | kurz in der Prozessliste sichtbar; den Host nutzt nur root |
| Keine Content-Security-Policy für LibreChat | seine Artefakte laden Code aus externen Sandboxes; eine strenge Policy würde sie kaputt machen |
| Alle KIRA-Nutzer teilen sich einen Virtual Key | ein Nutzer kann das Budget für alle aufbrauchen; `MESSAGE_LIMIT` bremst das |
| Builder können den MCP-Server „intranet“ (Onyx) zu eigenen Agenten hinzufügen | nur Personen zu Buildern machen, die das Intranet sehen dürfen |
| `SEARXNG_TAG`, `FIRECRAWL_PLAYWRIGHT_TAG`, `FIRECRAWL_NUQ_TAG` stehen auf `latest` | upstream gibt es für einige keine Versions-Tags; aktualisiert nur mit `setup.sh --update` (ein normaler Lauf lädt nur fehlende Images); bei Bedarf per Digest festlegen |
| Code-Interpreter: Ein Ausbruch aus der Sandbox (Fehler in KVM oder Gast-Kernel) landet auf dem KIRA-Server | gestaffelte Abwehr (MicroVM + NsJail + seccomp, kein Netzwerk, nur internes Netzwerk); Host und `CODEAPI_VERSION` aktuell halten |
| Code-Interpreter: MinIO selbst veröffentlicht keine freien Images mehr (Docker Hub gelöscht, quay.io seit 09/2026 nur mit Anmeldung, das Community-Projekt ist archiviert) – das Paket nutzt `cgr.dev/chainguard/minio:latest` (von Chainguard aus dem Quellcode gebaut) | nur internes Netzwerk, eigene Zugangsdaten, keine Capabilities; `MINIO_IMAGE` nach dem ersten Start per Digest festlegen; langfristig eine S3-Alternative, falls das Code-Interpreter-Projekt wechselt |
| Code-Interpreter: Das Redis-Passwort steht auf der Kommandozeile von `codeapi-redis` (Standard des Projekts) | nur auf dem Host sichtbar (`docker inspect`); Redis ist nur in seinem internen Netzwerk erreichbar |
| Nutzer können beliebigen Code in der Sandbox ausführen (auch über „Code ausführen“ bei Codeblöcken) | das ist die Funktion; er läuft isoliert, mit Zeit-, Speicher- und Parallelitätsgrenzen |
| Dokumente: Wer einen Agenten sieht, sieht alle Dateien seines Ordners; NAS-Dateirechte werden nicht übernommen | gewollt (Entscheidung 27.11.2026); kleinere Kreise bekommen einen eigenen Agenten/Ordner |
| Dokumente: Mit `CONFIDENTIAL=false` gehen Treffer an das Modell des Agenten (Claude, OpenAI oder Azure OpenAI) und mit einem Cloud-Bildmodell jede Seite ohne Textebene (Scans, Fotos) an dessen Anbieter; die Onyx-Suche nutzt das LLM von Onyx | Auftragsverarbeitungsverträge; Mitgliederdaten nur nach Klärung mit dem Datenschutz; `CONFIDENTIAL=true` mit dem Privacy Guard für sensible Ordner |
| Dokumente: Vorlagen-Skills sind Deployment-Skills; mit eingeschalteter Fähigkeit `skills` könnte ein Builder versuchen, sie mit einer selbst gebauten Anfrage für einen eigenen Agenten zu aktivieren | Skills-Bereich und -API sind für Nutzer aus (Berechtigung `SKILLS`); nur feste Agenten führen sie auf; Vorlagen (Briefköpfe) sind nicht geheim |
| Privacy Guard im Testbetrieb (`GUARD_TEST`): Prüfungen durch Cloud-Modelle, das Modell des Agenten springt für das lokale Modell ein – alle Chat-Inhalte erreichen die gewählten Anbieter; Ablehnungen, Hinweise und entfernte Werkzeuge wie im Echtbetrieb | nur zum Testen, mit erfundenen Daten oder freigegebenen Anbietern – der Hinweis „hat die KIRA-Umgebung nicht verlassen“ stimmt im Test nicht, die Tester müssen wissen, dass es ein Test ist; `vk-guard` mit eigenem Budget (optional eigener Anbieter-Schlüssel) |
| Privacy Guard im Modus `inform`: Personenbezogene Daten und Sicherheitsbefunde, die `enforce` lokal beantworten würde, werden nicht im Haus gehalten – sie erreichen das Modell des Agenten, Nutzer bekommen nur einen Hinweis (was die Strenge ablehnt, wird abgelehnt) | zur Sensibilisierung und für die Testphase; die eigene Moderation des Anbieters gilt weiter; `enforce` zum Schutz |
| `setup.sh --web-lan`: Die Erstinstallation im Browser über das Netz ist nicht verschlüsselt – wer zwischen dem Rechner des Admins und dem Server mitlesen kann, liest die eingetippten Anbieter-Schlüssel und Client-Secrets | nur auf Wunsch, mit Warnung auf der Konsole; nur in einem Netz, dem man vertraut, und nur bis die Installation fertig ist (die Seite beendet sich danach selbst). Vorgabe ist `--web` mit SSH-Tunnel. Schlüssel, die so durch ein nicht vollständig kontrolliertes Netz gingen: danach ersetzen |
| Vorgeschalteter Proxy mit `UPSTREAM_PROXY_CERTS=true`: Der Proxy verbindet sich per HTTPS mit Caddy, prüft Caddys internes Zertifikat aber standardmäßig nicht – jemand im LAN zwischen Proxy und KIRA-Server könnte mitlesen | Firewall: 443 auf dem KIRA-Server nur vom Proxy; zum Prüfen Caddys Root auf dem Proxy vertrauen (`docker exec caddy cat /data/caddy/pki/authorities/local/root.crt`, nginx `proxy_ssl_verify on`) |
| vLLM-Server (Privacy Guard, lokales Bildmodell) sprechen reines HTTP mit API-Schlüssel – Anfragen und Seitenbilder gehen unverschlüsselt durchs LAN | eigenes VLAN oder Firewall-Regeln zwischen KIRA- und GPU-Servern; in einem nicht vertrauenswürdigen LAN ein TLS-Proxy vor vLLM (`https://…` in `setup.sh`) |
| Bifrost v2.7.0 (27.11.2026) ist erschienen; das Paket bleibt auf v2.6.0, bis der Plugin-Build damit getestet ist | v2.7.0 nennt keine hier relevanten Sicherheitsfixes (Relay-Funktionen, nicht genutzt); die bekannten kritischen Bifrost-CVEs (CVE-2026-90898, CVE-2026-86242) sind seit v2.1.0 behoben, und die Admin-Anmeldung ist an |
| Dokumente: Der Anmeldedienst lehnt Nutzer ab, deren E-Mail nicht verifiziert ist | beabsichtigt; Keycloak *Trust Email* für den Microsoft-Provider |
| Dokumente: Texte in den Dateien können versuchen, den Agenten zu steuern (Prompt Injection), z. B. hin zu irreführenden Links | nur vertrauenswürdige Personen schreiben in die NAS-Ordner; Agenten ohne Websuche können keine Daten nach außen senden; Antworten sind Entwürfe |
| Dokumente: Eine geänderte Keycloak-Gruppe wirkt für Downloads nach höchstens einer Stunde (Sitzungserneuerung) | kurz genug für den Zweck; sofort: der Nutzer meldet sich ab (`/dokumente/oauth2/sign_out`) |
| Fallbacks (`fb-…` in Bifrost): Fällt ein Anbieter aus, geht die Anfrage an das Fallback-Modell eines anderen Anbieters (Claude ↔ OpenAI, OpenAI ↔ Azure OpenAI) – sie kann also von einem anderen Anbieter als dem des Agenten verarbeitet werden | Ausfallsicherheit; jeder genutzte Anbieter muss durch einen Auftragsverarbeitungsvertrag abgedeckt sein; Azure-Modelle bleiben mit `AZURE_FALLBACK_OUT=false` in Azure, einzelne Modelle ohne Fallback mit `MODEL_FALLBACKS="<modell>=none"` |
| Privacy Guard: Kann das Plugin nicht starten (z. B. ein von Hand bearbeitetes `bifrost.json`), läuft Bifrost womöglich ohne es – Anfragen werden dann nicht geprüft | `setup.sh` prüft alles, was es dem Plugin übergibt; `self-test.sh` meldet „plugin not loaded“; nach jeder Änderung prüfen |
| Privacy Guard: Der Dokumenten-Sync erkennt die Hinweise des Guards an ihrem Symbol (🔒 ⛔ ℹ️) – eine Seite, deren Übertragung selbst mit einem solchen Symbol beginnt, wird nicht indiziert oder verliert ihren ersten Absatz | betrifft nur die Suche in dieser Seite; eigene Texte müssen die Symbole behalten (Kapitel „Privacy Guard“, „Texte“) |
| Nutzungsbedingungen: Die Vorlagen (Deutsch, Englisch) sind Beispiele, keine Rechtsberatung | vor dem Einsatz von der Datenschutz- bzw. Rechtsabteilung prüfen lassen |
| Dokumente: PDFs öffnen sich im PDF-Viewer des Browsers auf der KIRA-Domain (keine CSP-Sandbox – sie würde den Viewer kaputt machen) | als `application/pdf` mit `nosniff` ausgeliefert, nie als HTML; die Viewer führen PDF-Skripte isoliert aus |

## Außerhalb des Pakets (empfohlen, von hier nicht prüfbar)

- **Firewall** des Servers (oder des Hypervisors): TCP 80/443 nur vom vorgeschalteten Proxy (<PROXY-IP>; mit
  `UPSTREAM_PROXY_CERTS=true` wird Port 80 von außen gar nicht gebraucht); SSH und Portainer (9443 = root auf dem Host)
  nur aus dem Admin-Netz.
- **Backups** in `/var/backups/kira` enthalten die Geheimnisse, alle Chats und die übertragenen Dokumenttexte
  unverschlüsselt (Ordner 700) – nur verschlüsselt auf ein anderes System kopieren.
- **Keycloak:** `/admin` vom KIRA-Host nur für den Service Account; der Client `kira` vertraulich mit PKCE.
- **Updates:** Releases von LibreChat, Bifrost, Onyx, Firecrawl und Code-Interpreter regelmäßig auf Sicherheitsfixes
  prüfen und die Tags in `env/versions.env` anheben; den Host-Kernel aktuell halten (KVM).

## Anmeldung prüfen

`scripts/login-check.py` betrachtet die Anmeldung von außen, mit Anfragen, die jeder schicken kann (kein Passwort, kein
Konto, nichts wird geändert). Nach der Installation, nach jeder Änderung in Keycloak und nach Updates ausführen:

```bash
python3 -I /opt/kira/scripts/login-check.py        # Adressen aus env/setup.env und env/librechat.env
python3 -I login-check.py --chat https://chat.example.com --issuer https://id.example.com/realms/kira --client kira \
        --site https://example.com --admin https://admin.example.com      # von jedem Rechner, ohne das Paket
```

| Bereich | Was geprüft wird |
|---|---|
| Produktseite | HTTPS und die Umleitung von HTTP, HSTS, die Richtlinie, die jedes Skript verbietet, kein Einbetten, kein Cookie, kein Skript oder Formular in der Seite, nichts von woanders geladen, „Anmelden“ führt nur zu KIRA, nur `GET`, keine Punkt-Dateien |
| KIRA | keine Anmeldung mit E-Mail und Passwort, keine Registrierung, kein Passwort-Reset (`/api/config` und ein echter Versuch); die Anmeldung beginnt bei Keycloak mit dem Authorization-Code-Flow, PKCE (S256), einem `state`-Wert und genau dem Callback `/oauth/openid/callback`; die Cookies der Anmeldung sind `HttpOnly` und `Secure` |
| Keycloak | nennt den erwarteten Issuer; lehnt eine fremde Redirect-Adresse, einen anderen Pfad auf der Domain von KIRA (Wildcard), den Callback ohne HTTPS, den Implicit Flow und eine Anmeldung ohne PKCE ab |
| Admin-Oberfläche | nichts ohne Anmeldung; gefälschte Anmelde-Header ändern nichts (404 für eine nicht erlaubte Adresse zählt als in Ordnung) |

`FAIL` = vor dem Start schließen. `WARN` = funktioniert, ist aber schwächer als möglich (z. B. „Require PKCE“ im
Client `kira` nicht eingeschaltet oder eine Redirect-URI mit `*`). Das Skript endet mit 1, wenn eine Prüfung
fehlschlägt.

**Was es nicht sehen kann – in Keycloak von Hand prüfen:**

- **Schutz vor Durchprobieren:** Realm settings → Security defenses → Brute force detection: an (Sperre nach
  wiederholt falschen Passwörtern). Liegen die Passwörter in einem anderen Verzeichnis (z. B. Microsoft 365 als
  Identity Provider), gelten dessen Schutz und zweiter Faktor – dann das Passwortformular von Keycloak für den Realm
  abschalten oder keine lokalen Nutzer mit Passwort lassen.
- **Zweiter Faktor** für die Admins von KIRA und von Keycloak (in Keycloak oder beim Identity Provider).
- **Clients** `kira`, `kira-docs`, `kira-admin`: Client authentication an, nur „Standard flow“, „Require PKCE“ mit
  S256, je genau eine Redirect-URI ohne `*`, Web origins leer.
- **Sitzungen:** SSO Session Idle/Max nicht länger als nötig; `LOGIN_DURATION` von KIRA passt dazu.
- **Admin-Konsole** von Keycloak (`/admin`) nicht aus dem Internet erreichbar; Keycloak selbst aktuell.
- **Ereignisse:** Realm settings → Events: Login-Ereignisse speichern, damit sich fehlgeschlagene Anmeldungen
  nachvollziehen lassen.

Das Skript ist kein Penetrationstest. Vor dem ersten öffentlichen Einsatz die öffentlichen Adressen von einer
unabhängigen Stelle prüfen lassen, erst recht, wenn personenbezogene Daten verarbeitet werden.

## Auf dem Server prüfen

```bash
bash /opt/kira/scripts/self-test.sh                       # inkl. LAN-Sperre und „LibreChat ohne Internet“
bash /opt/kira/scripts/egress-firewall.sh status          # Firewall-Regeln
python3 -c 'import json; print(json.load(open("/opt/bifrost/config/bifrost.json"))["client"]["allowed_origins"])'
bash /opt/kira/scripts/user-check.sh <e-mail>             # Rolle und Agentenliste eines Nutzers
bash /opt/codeinterpreter/codeapi.sh ps                   # Code-Interpreter: keine Ports unter PORTS
docker exec docs-sync python -m kiradocs.sync --check     # Dokumente: NAS lesbar (nur ip:445 erlaubt)
ss -tlnp | grep -E ':(80|443|8080) '                      # nur Caddy (docker-proxy) lauscht
```

## Quellen

- [Bifrost – Security Best Practices](https://docs.getbifrost.ai/deployment-guides/how-to/security-best-practices)
- [Bifrost – Client-Konfiguration](https://docs.getbifrost.ai/deployment-guides/config-json/client)
- [NVD – CVE-2024-56800 (Firecrawl SSRF)](https://nvd.nist.gov/vuln/detail/CVE-2024-56800)
- [Bifrost – CVE-2026-90898 und CVE-2026-86242 in v2.1.0 behoben](https://www.getmaxim.ai/bifrost/blog/security-update-cve-2026-90898-and-cve-2026-86242-are-fixed-in-bifrost-v2-1-0)
- [LibreChat v0.8.9 Changelog (Sicherheitsupdates)](https://www.librechat.ai/changelog/v0.8.9)
