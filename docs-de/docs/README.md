# Dokumente je Agent (Stack `docs`, optional)

Jeder Agent mit `DOCS=true` durchsucht **seinen eigenen Ordner** auf einem NAS und nennt seine Quellen mit einem Link auf
die Originaldatei. Agenten mit `TEMPLATES=true` schreiben außerdem Briefe und Dokumente aus **ihren eigenen Vorlagen**
(Word, Excel, PowerPoint). Eingeschaltet in `setup.sh` (`DOCS_ENABLED`); braucht Onyx (`ONYX_ENABLED=true`), Vorlagen
brauchen zusätzlich den Code-Interpreter.

```
NAS  \\<nas>\<share>\<agent>\…            ── docs-sync (alle 15 min, SMB 2/3, nur lesend) ──┐
                       \<agent>\_vorlagen\ ── Skill vorlagen-<agent> ──> LibreChat (Skills)  │
                                                                                            v
LibreChat ── MCP je Agent ──────> docs-search ── Onyx-Suche, Document Set kira-<agent> <── Onyx
Browser ── /dokumente/<agent>/<id> ──> Caddy ── Anmeldung (docs-login, Keycloak) ──> docs-download (Kopie)
```

| Dienst | Aufgabe | Netzwerke |
|---|---|---|
| `docs-sync` | alle 15 Minuten: Agentenordner vom NAS → Kopie auf diesem Server + Text → Onyx; `_vorlagen` → Skill | `docs-outbound` (nur das NAS auf Port 445), `kira-docs-onyx` (Onyx-API), `kira-llm-docs` (Bildmodell über Bifrost) |
| `docs-search` | MCP-Server für LibreChat: `dokumente_suchen` (Textstellen, die zu einer Frage passen – höchstens 8, je bis 2.500 Zeichen) und, für Agenten mit `DOCS_READ=true`, `dokument_lesen` (der Text eines so gefundenen Dokuments, Seite für Seite, etwa 40.000 Zeichen je Aufruf), immer nur für die Dokumente des aufrufenden Agenten | `kira-docs` (LibreChat), `kira-docs-onyx` (Onyx-API) |
| `docs-download` | gibt die Originaldateien aus der Kopie heraus, nach Anmeldung und Rechteprüfung | `kira-docsweb-download` |
| `docs-login` | Keycloak-Anmeldung für die Downloads (oauth2-proxy, Client `kira-docs`) | `kira-docsweb-login`, `docs-auth` (Keycloak) |

Das Image `kira/docs:<hash>` (Python, poppler) baut `setup.sh` aus `docs/app/`; der Anmeldedienst kommt von
`quay.io/oauth2-proxy/oauth2-proxy` (`OAUTH2_PROXY_TAG` in `env/versions.env`).

## Ordner auf dem NAS

```
\\nas.example.local\kira-docs\
  writing\                    ← Agent „Textwerkstatt“ (NAME=writing)
    Hausstil.pdf
    Leitfaeden\…               Unterordner werden mitgelesen
    _archiv\…                  übersprungen (weitere in DOCS_EXCLUDE)
    _vorlagen\                 Vorlagen (TEMPLATES=true) – nie Teil der Suche, nie herunterladbar
      Brief_HWK.docx
      Brief_HWK.md             optionaler Hinweis für das Modell (Zweck, Anrede, Unterschrift)
  intranet\
```

- Ordnername = `NAME` aus der Agentendatei. Ein Ordner ohne Agent mit `DOCS=true`/`TEMPLATES=true` wird ignoriert; einen
  fehlenden Ordner meldet `setup.sh` und der Self-Test.
- Konto: nur lesend auf der Freigabe. `_vorlagen`: nur Admins schreiben, das KIRA-Konto liest.
- Größe: ausgelegt auf etwa 1 GB je Agent; Dateien über 100 MB werden übersprungen (`MAX_FILE_MB` in
  `env/docs-sync.env`).
- Ein Agent, der kein `DOCS=true` mehr hat (abgeschaltet, umbenannt oder gelöscht): Beim nächsten Durchlauf entfernt
  `docs-sync` seine Dokumente aus Onyx und aus der Kopie auf dem Server (Protokoll „no longer an agent with documents“);
  den leeren Connector und das Document Set `kira-<agent>` kann man danach im Onyx-Admin-Bereich löschen. Der Ordner auf
  dem NAS bleibt unberührt.
- Wer einen Agenten sehen darf, darf **alle** Dokumente in seinem Ordner sehen – Dateirechte auf dem NAS werden nicht
  übernommen. Dokumente für einen kleineren Kreis in den Ordner eines Agenten legen, den nur diese Gruppe sieht
  (`agents/groups.env`).

## Schalter in den Agentendateien

| Feld | Bedeutung |
|---|---|
| `DOCS=true` | der Agent durchsucht seinen Ordner `<NAME>` (Werkzeug `dokumente_suchen`, Quellen als Links) – Textstellen, keine ganzen Dateien. Während der Suche zeigt der Chat `Dokumentensuche-<Titel des Agenten>`, z. B. `Dokumentensuche-Textwerkstatt` (nur Buchstaben, Ziffern und Bindestriche – jeder Agent braucht einen eigenen Eintrag) |
| `DOCS_READ=true` | zusätzlich liest der Agent einzelne Dokumente ganz, für Zusammenfassungen und lange Abschnitte (Werkzeug `dokument_lesen`); dabei geht deutlich mehr Text an das Modell. Vorgabe: aus |
| `TEMPLATES=true` | der Agent nutzt die Vorlagen aus `<NAME>/_vorlagen` (Skill `vorlagen-<NAME>`; braucht `CODE=true`) |
| `CONFIDENTIAL=true` | Antworten, Titel und Bildtranskription nur mit dem lokalen Modell (Privacy Guard). Ohne `PRIVACY_GUARD=true` gibt es kein lokales Modell – `setup.sh` bricht mit einem Hinweis ab |

Start: `DOCS=true` für Textwerkstatt (`writing`, auch `TEMPLATES=true`) und Intranet (`intranet`), alle
`CONFIDENTIAL=false`. Nach einer Änderung: `bash /opt/kira/setup.sh`.

Mit eingeschalteter Dokumentensuche wird `INTRANET=true` (Onyx-MCP-Server) nicht genutzt: Er würde ganz Onyx durchsuchen –
einschließlich der Ordner aller anderen Agenten. Der Agent „Intranet“ durchsucht stattdessen seinen eigenen Ordner
`intranet`.

## Lesen der Dateien

| Datei | Wie | Kosten |
|---|---|---|
| PDF mit Text, Word, Excel, PowerPoint, Text, CSV | Text direkt gelesen | keine |
| gescannte PDF-Seiten, Bilder, Fotos, Handschrift | Bildmodell über Bifrost (`DOCS_VISION`, Schlüssel `vk-docs`) – **Cloud** (`DOCS_VISION_MODE=cloud`, z. B. Claude Sonnet, Budget je Tag/Monat) oder **lokal** (`DOCS_VISION_MODE=local`, eigener vLLM-Server mit einem Vision-Modell, bereitgestellter Name `kira-vision`) | Cloud: ein Modellaufruf je Seite; lokal: keine (GPU-Zeit) |

Auf dem KIRA-Server gibt es keine OCR: Ohne Bildmodell (`DOCS_VISION=false`) bleiben Seiten ohne Textebene leer (der
Agent findet nur den Dateinamen).

- **Lokales Bildmodell:** eine vLLM-Instanz mit einem Vision-Modell, z. B. aus der Qwen-VL-Reihe (Vorlage
  `vllm/vision.env.example`, bereitgestellter Name `kira-vision`); `setup.sh` fragt nach seiner Adresse
  (`DOCS_VISION_URL`) und dem vLLM-API-Schlüssel, trägt es in Bifrost (Schlüssel `vllm-vision`) und in die
  Firewall-Ausnahme ein. Nichts verlässt das Haus, deshalb prüft der Privacy Guard `vk-docs` dann nicht; wird auch für
  `CONFIDENTIAL`-Agenten genutzt.
- Text aus dem Bildmodell ist mit „Automatisch übertragen – Lesefehler möglich“ gekennzeichnet; die Agenten weisen darauf
  hin.
- Ergebnisse werden je Datei gespeichert (`state.db`): Nur neue oder geänderte Dateien werden erneut gelesen. Nicht
  gesendete (Privacy Guard) oder fehlgeschlagene Dateien werden nach einem Tag erneut versucht.
- Schätzung vor dem ersten echten Lauf: `docker exec docs-sync python -m kiradocs.sync --estimate` (zählt Seiten und
  Bilder, die an das Bildmodell gingen; keine Modellaufrufe).
- **Privacy Guard** (`PRIVACY_GUARD`, Cloud-Bildmodell): aus → Bilder gehen an den Anbieter des Bildmodells (wie
  eingestellt, `DOCS_VISION_MODEL`, Standard Claude Sonnet). An → der Guard prüft den Schlüssel `vk-docs` wie die Chats
  (gleicher Modus observe/inform/enforce); bei personenbezogenen Daten wird die Datei lokal beantwortet oder nicht
  gesendet (`inform`: trotzdem transkribiert, der Hinweis wird entfernt). Agenten mit `CONFIDENTIAL=true` schicken Bilder
  nie an ein Cloud-Modell: nur an `DOCS_VISION_LOCAL_MODEL` (leer = solche Seiten bleiben leer).

## Vorlagen (Skill je Agent)

- `docs-sync` macht aus `<agent>/_vorlagen` den Skill `vorlagen-<agent>` in `/opt/docs/skills/live`: die Dateien
  (`.docx`, `.xlsx`, `.pptx`, Logos als `.png`/`.jpg`/`.svg`, je max. 10 MB) plus Anleitung in der Sprache von KIRA
  (`KIRA_LANGUAGE`). Dateinamen werden auf Buchstaben, Ziffern, `.`, `_`, `-` gekürzt (Umlaute → ae/oe/ue); der
  Originalname steht im Skill.
- Platzhalter wie `{{ empfaenger }}`, `{{ datum }}`, `{{ betreff }}`, `{{ anrede }}`, `{{ text }}`, `{{ gruss }}` werden
  erkannt und aufgelistet; das Modell füllt sie mit `docxtpl`. Ohne Platzhalter schreibt es unter den Briefkopf.
- `<name>.md` neben einer Vorlage = Hinweis zu dieser Vorlage; andere `.md`-Dateien = allgemeine Hinweise.
- Nur der Agent selbst nutzt seinen Skill (`skills: [vorlagen-<agent>]` in seiner Model Spec, `skills: false` bei allen
  anderen); der Skill-Bereich ist in der Oberfläche ausgeblendet.
- **Wann wirken Änderungen?** LibreChat liest Skills nur beim Start. `/etc/cron.d/kira` startet LibreChat um **03:15**
  neu, wenn sich die Skills geändert haben (laufende Chats würden tagsüber abgebrochen). Sofort:
  `bash /opt/kira/scripts/templates-reload.sh`; Status: `templates-reload.sh --status`.
- Im Chat: „Schreib ein Erinnerungsschreiben an die Firma Müller“ → das Modell lädt den Skill, füllt die Vorlage im
  Code-Interpreter, und die `.docx` erscheint im Chat mit Vorschau und Download – als zu prüfender Entwurf.

## Downloads (Links in den Antworten)

- Jedes Dokument in Onyx trägt den Link `https://<KIRA-Domain>/dokumente/<agent>/<dokument-id>` (PDF mit `#page=N`).
- Caddy (`sites/kira.d/docs.caddy`): `/dokumente/oauth2/*` → Anmeldedienst; `/dokumente/*` → `forward_auth` beim
  Anmeldedienst, danach `docs-download`. Die Header `X-Auth-Request-*` aus dem Browser werden zuerst entfernt; nur der
  Anmeldedienst setzt E-Mail und Gruppen.
- `docs-download` prüft die Gruppen gegen dieselbe Zuordnung wie die Agenten (`agents/groups.env`: die Agenten
  aller Gruppen des Nutzers; Admins sehen alles). Die Suche selbst bekommt von LibreChat die Rolle des Nutzers – eine
  Gruppe – und für Nutzer in mehreren Gruppen die Liste, die `scripts/builder-sync.py` schreibt
  (`/opt/kira/config/docs-users.json`). Ohne Agentengruppen: Keycloak-Rolle `user`/`admin`.
  Kein Zugriff, unbekannte ID, `_vorlagen` oder ein Pfad außerhalb des Ordners: **404**.
- PDFs und Bilder öffnen im Browser (Bilder mit `Content-Security-Policy: sandbox`); alles andere (Word, Excel, HTML,
  SVG …) wird immer heruntergeladen (`Content-Disposition: attachment`, `nosniff`).
- Download-Protokoll (`DOCS_DOWNLOAD_LOG`, `DOCS_DOWNLOAD_LOG_DAYS`, Standard 90 Tage): Zeit, E-Mail des Nutzers, Agent,
  Dokument, Ergebnis (`geliefert`/`verweigert`/`unbekannt`), im Volume `docs_logs` (`downloads.jsonl`); ältere Einträge
  werden täglich gelöscht. Aus: Das Protokoll wird gelöscht, und auch der Anmeldedienst protokolliert keine Anmeldungen
  (`docker logs docs-login`).
- Ein aus einer Gruppe entfernter Nutzer behält den Download-Zugriff höchstens eine Stunde (Sitzungsauffrischung);
  sofort: abmelden über `https://<KIRA-Domain>/dokumente/oauth2/sign_out`.

### Keycloak-Client `kira-docs`

Einmal im Realm von KIRA (Bezeichnungen von Keycloak 26):

| Einstellung | Wert |
|---|---|
| Client type / Client ID / Name | OpenID Connect / `kira-docs` / KIRA Dokumente |
| Client authentication | **On** (Secret – `setup.sh` fragt danach) |
| Standard flow | **On**; Direct access grants, Implicit flow, Service accounts, Device grant, CIBA: Off |
| PKCE method | S256 |
| Root URL / Home URL | `https://<KIRA-Domain>` / `https://<KIRA-Domain>/` |
| Valid redirect URIs | `https://<KIRA-Domain>/dokumente/oauth2/callback` (genau das, kein `*`) |
| Valid post logout redirect URIs | `https://<KIRA-Domain>/` |
| Web origins | leer |
| Advanced → Front channel logout | Off |

Client scopes → `kira-docs-dedicated` → Add mapper → By configuration:

| Mapper | Einstellungen |
|---|---|
| Group Membership | Name `groups`, Claim `groups`, Full group path **aus**, ID-Token, Access-Token und Userinfo an |
| User Client Role | Name `roles`, Client = der KIRA-Client (`OPENID_CLIENT_ID` von LibreChat), Claim `roles`, Multivalued an, ID-Token, Access-Token und Userinfo an |
| Audience | Name `audience`, Included client audience `kira-docs`, Access-Token an |

`profile` und `email` bleiben Default-Scopes. Prüfen mit Client scopes → Evaluate → Nutzer → Generated ID token:
`groups` (mit Agentengruppen) oder `roles`, `email` und `"email_verified": true` (für Nutzer aus Microsoft: beim
Identity Provider *Trust Email* einschalten – der Anmeldedienst lehnt unbestätigte E-Mails ab).

## Setup-Fragen (gespeichert in `/opt/kira/env/setup.env`)

| Schlüssel | Frage |
|---|---|
| `DOCS_ENABLED` | Dokumentensuche je Agent (nur mit Onyx) |
| `DOCS_NAS_HOST`, `DOCS_NAS_SHARE`, `DOCS_NAS_DOMAIN`, `DOCS_NAS_USER` | NAS (Name oder IP), Freigabe, Windows-Domäne (leer = lokales Konto), Konto |
| `DOCS_EXCLUDE` | weitere zu überspringende Unterordner (kommagetrennt; `_vorlagen`, `_archiv` immer) |
| `DOCS_VISION`, `DOCS_VISION_MODE`, `DOCS_VISION_URL` | Bildmodell für Scans, Fotos und Handschrift: `cloud` oder `local` (vLLM-Adresse von `kira-vision`) |
| `DOCS_BUDGET_1D`, `DOCS_BUDGET_1M` | Budget des Cloud-Bildmodells in USD je Tag und Monat (Schlüssel `vk-docs`) |
| `DOCS_DOWNLOAD_LOG`, `DOCS_DOWNLOAD_LOG_DAYS` | Download-Protokoll an/aus und Tage (leer = 90 Tage) |
| `DOCS_CLIENT_ID` | Keycloak-Client (Standard `kira-docs`) |
| `DOCS_VISION_MODEL`, `DOCS_VISION_LOCAL_MODEL` | Bildmodell (Standard `anthropic/claude-sonnet-5-5`); lokales Bildmodell für `CONFIDENTIAL`-Agenten (leer = keins); beide `vllm/kira-vision` mit `DOCS_VISION_MODE=local` |

Geheimnisse nur in `/opt/docs/env/` (600): NAS-Passwort und Onyx-Admin-Schlüssel (`docs-sync.env`), Suchschlüssel
(`docs-search.env`), Client- und Cookie-Secret (`docs-login.env`); `DOCS_SEARCH_KEY` auch in `kira/env/librechat.env`,
`VK_DOCS` in `bifrost/env/bifrost.env`. Onyx-Schlüssel: in der Community Edition Access Tokens des Onyx-Admins
(Settings → Accounts & Access → Access Tokens, *Full access*) – der Sync braucht Admin-Rechte (legt Connectoren und
Document Sets an); mit Business-/Enterprise-Plan Service Accounts (Gruppe Admin für den Sync, Basic für die Suche).
Suchschlüssel leer = `ONYX_API_KEY` von LibreChat.

`setup.sh` löst den NAS-Namen bei jedem Lauf auf und erlaubt genau diese IP auf Port 445 (`DOCS_NAS_DST` in
`config/egress.env`); nach dem Start prüft es die Verbindung (`python -m kiradocs.sync --check`).

## Sicherheit

- Die Trennung je Agent setzt KIRA durch (die freie Onyx-Edition kann Document Sets nicht auf Gruppen beschränken): ein
  Document Set `kira-<agent>` je Agent; der MCP-Eintrag eines Agenten legt den Agentennamen fest; `docs-search` prüft den
  Schlüssel, lehnt eigene Agenten ab (Agent Builder – `X-Agent-Id` gesetzt) und prüft die Rolle des Nutzers gegen
  `config/docs-agents.json`.
- `docs-sync` erreicht nur das NAS (ip:445) – kein Internet, kein anderes LAN-Ziel; `docs-login` nur Keycloak;
  `docs-search` und `docs-download` haben überhaupt keinen Zugriff nach außen. `docs-download` und `docs-search` lesen die Kopie nur
  lesend (`docs-search` nur den ausgelesenen Text der Dokumente des aufrufenden Agenten, für `dokument_lesen`). LibreChat erreicht nur `docs-search` (Netzwerk `kira-docs`), nicht die Onyx-API (`kira-docs-onyx`).
- Wer ein Konto in der Weboberfläche von Onyx hat, sieht alle Document Sets – Onyx-Konten auf Admins beschränken.
- Alle Container: `read_only`, `no-new-privileges`, `cap_drop: ALL`, Speicherlimits; die Python-Dienste laufen als uid
  10001.
- **Restrisiken:** Mit `CONFIDENTIAL=false` gehen Suchtreffer an das antwortende Modell (Claude, OpenAI oder Azure
  OpenAI) und Bilder an das Bildmodell – abgedeckt durch die Auftragsverarbeitungsverträge; Mitgliederdaten vorher mit dem
  Datenschutz klären. Die Onyx-Suche selbst nutzt das in Onyx eingestellte LLM (Claude über `vk-onyx`) – mit
  `CONFIDENTIAL=true` im Onyx-Admin-Bereich auf das lokale Modell umstellen. Texte in den Dokumenten können versuchen,
  den Agenten zu steuern (Prompt Injection, z. B. irreführende Links) – nur vertrauenswürdige Personen schreiben in die
  Ordner. Vorlagen sind nicht geheim: Eine gezielt gebaute Anfrage eines Builders könnte sie erreichen.

## Betrieb und Fehlersuche

```bash
docker logs -f docs-sync                                   # Durchläufe, Fehler je Agent
docker exec docs-sync cat /data/status.json                # letzter Durchlauf
docker exec docs-sync python -m kiradocs.sync --check      # NAS lesbar? welche Agentenordner gibt es?
docker exec docs-sync python -m kiradocs.sync --estimate   # Seiten/Bilder für das Bildmodell
bash /opt/kira/scripts/templates-reload.sh --status        # Vorlagen-Skills geändert?
bash /opt/kira/scripts/self-test.sh                        # Abschnitt „Dokumente“
```

| Symptom | Prüfen |
|---|---|
| `NAS … not readable` | Adresse/Freigabe/Konto in `env/setup.env`, Passwort in `env/docs-sync.env`; SMB 2/3 auf dem NAS aktiviert; `egress-firewall.sh status` zeigt die NAS-IP unter `KIRA-EGRESS-DOCS` |
| `ONYX_ADMIN_KEY is empty` / HTTP 401/403 von Onyx | Admin-Schlüssel in `env/docs-sync.env` (setup.sh fragt erneut, wenn leer) |
| Agent antwortet „Die Dokumentensuche ist gerade nicht erreichbar“ | `docker logs docs-search`, Onyx läuft, `ONYX_SEARCH_KEY` |
| Agent meldet, er habe nur Teile eines Dokuments gefunden oder könne einen Abschnitt nicht zusammenfassen | Die Suche liefert Textstellen (höchstens 8, je bis 2.500 Zeichen); für ganze Abschnitte beim Agenten `DOCS_READ=true` einschalten (Admin-Oberfläche: „Dokumente aus eigenem Ordner ganz lesen“) – er liest das Dokument dann mit `dokument_lesen`. „Der Text von … liegt nicht vor“: Die Seiten sind Scans und die Bildübertragung ist aus, oder eine Seite war nicht lesbar (`docker logs docs-sync`) |
| „Für diese Dokumente fehlt die Berechtigung“ | die Gruppe des Nutzers sieht diesen Agenten nicht (`agents/groups.env`) |
| Download endet auf der Keycloak-Fehlerseite | Redirect-URI von `kira-docs`, Client-Secret, `email_verified` |
| Download: „502 Bad Gateway“ von einem vorgeschalteten nginx direkt nach der Anmeldung (`/dokumente/oauth2/callback`) | die Anmeldung setzt große Sitzungs-Cookies – nginx-Log „upstream sent too big header“; im Server-Block der KIRA-Domain `proxy_buffer_size 32k; proxy_buffers 8 32k; proxy_busy_buffers_size 64k;` |
| Download 404, obwohl angemeldet | Gruppenzuordnung (Mapper `groups`/`roles`), Dokument noch im Index (`docker exec docs-sync cat /data/mirror/<agent>.index.json`) |
| LibreChat startet nach einer Vorlagenänderung nicht | `docker logs librechat 2>&1 \| grep -i skill`; `TEMPLATES=false` setzen, `setup.sh`, die Datei melden |

Sicherungen (`scripts/backup.sh`): `/opt/docs` einschließlich `env/`, der Sync-Zustand (`state.db`, spart Modellaufrufe)
und das Download-Protokoll. Die Kopie der NAS-Dateien wird nicht gesichert – `docs-sync` holt sie erneut.

**SharePoint später:** je Agent ein Onyx-SharePoint-Connector auf `…/<bibliothek>/<agent>/` (App-Registrierung mit
`Sites.Selected`), dem Document Set `kira-<agent>` hinzugefügt; Links zeigen dann auf SharePoint mit
SharePoint-Berechtigungen.
