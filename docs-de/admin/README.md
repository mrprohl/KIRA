# Admin-Oberfläche (optional)

Eine Weboberfläche für alle, die KIRA betreiben: Läuft alles, was kostet es, wer nutzt was, was hat der Privacy Guard
gefunden – und, nur nach einer Freischaltung mit Begründung, was in einem Chat stand. Eigene Domain, nur für erlaubte
IPs, Anmeldung über Keycloak. Schalter: `ADMIN_ENABLED` in `/opt/kira/env/setup.env` (fragt `setup.sh`).

Sie liest alles und ändert Agenten, Gruppen, Modelle und Einstellungen; auch die Erstinstallation kann im Browser
laufen (`bash /opt/kira/setup.sh --web`, [Installation](../kira/INSTALL.md), Schritt 3).

| Seite | Zeigt | Quelle |
|---|---|---|
| Überblick | Zustand, Kosten und Anfragen heute, aktive Personen, Befunde aus 7 Tagen, was Aufmerksamkeit braucht | alle folgenden |
| Systemzustand | Container (erwartet, Status, Neustarts), Speicher, Arbeitsspeicher, Last, letzte Sicherung, LAN-Sperre, Schalter, Versionen | der Server, alle 2 Minuten |
| Anfragen | jede Anfrage an die Modelle: Zeit, Modell, Anwendung, Person, Status, Token, Kosten, Dauer – ohne Inhalte | Bifrost-Datenbank |
| Kosten | je Tag, Modell, Anwendung (Virtual Key) und Person; Budgets mit ihrem Verbrauch; CSV-Download | Bifrost-Datenbank |
| Nutzung | aktive Personen, Unterhaltungen und Fragen je Tag, je Agent und je Person | LibreChat-Datenbank |
| Datenschutz und Sicherheit | Entscheidungen des Privacy Guards je Tag und Kategorie, die letzten Befunde | Bifrost-Log |
| Chats | Unterhaltungen als Liste ohne Namen, Titel und Inhalte; Klartext nach einer Freischaltung | LibreChat-Datenbank |
| Protokoll | jede Freischaltung, jeder Klartext-Aufruf, jeder Download, jeder abgewiesene Zugriff, jede beauftragte Änderung | die Oberfläche selbst |
| Agenten | alle Agenten mit Symbol, Modell, Fähigkeiten, Gruppen; bearbeiten, anlegen, ausblenden, löschen; Symbol: eines wählen, ein Bild hochladen oder von einem Modell aus dem Titel zeichnen lassen | Dateien des Servers |
| Gruppen | welche Keycloak-Gruppe welchen Agenten sieht (Matrix; wer in mehreren Gruppen ist, sieht die Agenten aller), Admin-Gruppe, die Gruppe, deren Mitglieder die Agenten mit `GUARD_EXEMPT=true` ohne Privacy Guard nutzen (ein Schalter, keine eigenen Agenten), Builder-Gruppe und Modellgruppen | `agents/groups.env` |
| Modelle | Modelle der Anbieter, kleines Modell, Modellmapping (Ersatzmodelle, Fallbacks), Preise | `models.env`, `env/setup.env` |
| Zugänge und Budgets | Obergrenze jedes Budgets (KIRA, Onyx, Prüfungen, Dokumente, externe Dienste) mit dem Verbrauch im laufenden Zeitfenster; externe Dienste über die LLM-API: anlegen (Schlüssel einmal gezeigt oder ein vorhandener eingetragen), entfernen | `bifrost.json`, `bifrost.env` |
| Einstellungen | jeder Schalter und Wert, nach dem `setup.sh` fragt, in zehn Abschnitten; Schlüssel der Anbieter, von Slack und Uptime Kuma (nur schreibend) | `env/setup.env` |
| Änderungen | Aufträge, die auf den Server warten, das Ergebnis jeder Änderung mit der Ausgabe des Servers, Zurücknehmen | der Server |

## Personenbezogene Daten: Pseudonyme und Freischaltungen

- Ohne Freischaltung zeigt die Oberfläche **keine Namen, keine E-Mail-Adressen, keine Chat-Titel und keine Inhalte**.
  Personen erscheinen als Pseudonym (`Person-1a2b3c4d`), überall dasselbe – Kosten, Nutzung und Chats einer Person
  gehören also weiterhin zusammen. Das Pseudonym ist ein Hash der E-Mail-Adresse mit einem Schlüssel dieser Installation
  (`ADMIN_SECRET` in `env/admin-web.env`).
- **Freischaltung:** Ein Admin gibt eine Begründung an (mindestens 20 Zeichen – der Anlass und wer ihn veranlasst hat),
  wählt den Umfang – eine Unterhaltung, eine Person oder alles – und 15, 30 oder 60 Minuten. Die Freischaltung gilt nur
  für diesen Admin und endet von selbst; ein Band oben auf jeder Seite zeigt sie an und beendet sie per Klick.
- **Protokoll:** Die Freischaltung (wer, wann, Umfang, Begründung), jede geöffnete Unterhaltung, jede Seite, die echte
  Namen gezeigt hat, und jeder Download stehen in `audit.jsonl` (Volume `admin_state`). Jeder Eintrag trägt die
  Prüfsumme des vorigen; die Seite „Protokoll“ prüft die Kette und meldet einen geänderten oder entfernten Eintrag. Das
  Protokoll wird nicht automatisch gekürzt.
- **Zwei Rollen:** Die Admin-Gruppe darf freischalten; eine optionale zweite Gruppe (`ADMIN_AUDITOR_GROUP`, z. B.
  Datenschutz oder Revision) sieht alles pseudonymisiert und das Protokoll, kann aber nicht freischalten.
- Der Privacy Guard protokolliert weder Inhalte noch Personen – seine Befunde sind Zahlen und Kategorien und lassen
  sich hier keiner Person zuordnen.
- Kosten und Anfragen je Person brauchen `SEND_USER_HEADERS=true`; sonst kennt Bifrost keine Person.

Das Lesen von Chats der Beschäftigten und die Auswertung der Nutzung je Person berühren Datenschutz- und
Mitbestimmungsrecht. Die technischen Vorkehrungen oben ersetzen nicht die Abstimmung mit der oder dem
Datenschutzbeauftragten und dem Personalrat – vor dem Einschalten klären, wer zu welchen Anlässen freischalten darf.
(Keine Rechtsberatung.)

## KIRA ändern: beauftragen, prüfen, anwenden

Die Oberfläche kann auf dem Server selbst nichts ändern – sie hat keinen Zugriff auf `/opt` und keinen Docker-Socket.
Eine Änderung geht diesen Weg:

1. **Formular → Unterschiede.** Aus dem Formular (Agent, Gruppen, Modelle) wird eine Liste von Dateioperationen. Bevor
   etwas geschieht, zeigt die Seite die Unterschiede Zeile für Zeile; der Admin bestätigt.
2. **Warteschlange.** Der bestätigte Auftrag wird nach `/opt/admin/queue/pending` geschrieben – der einzige Ordner des
   Servers, in den der Container schreiben kann – und im Protokoll vermerkt (wer, was, welche Dateien).
3. **Prüfen und Anwenden auf dem Host.** `scripts/admin-apply.py` (cron, jede Minute, als root) behandelt den Auftrag
   als nicht vertrauenswürdig: nur diese Operationen, nur diese Dateien, jede Zeile in fester Form –

   | Darf geändert werden | Nicht möglich |
   |---|---|
   | `kira/agents/NN-name.env`, `.md`, `.en.md`, Symbole (PNG, JPEG, WebP) | jede andere Datei, jeder Pfad außerhalb von `kira/agents` |
   | `kira/agents/groups.env` | Geheimnisse (`env/*.env`), `setup.sh`, Skripte, Compose-Dateien |
   | `kira/env/models.env` (die Modellnamen aus `models.env`) | andere Schlüssel |
   | in `kira/env/setup.env`: die in `admin/app/kiraadmin/settings.json` beschriebenen Einstellungen, jede in ihrer festen Form, und das Modellmapping | jeder andere Schlüssel; **geschützte Einstellungen** (unten), solange der Server es nicht erlaubt |
   | dort benannte Schlüssel und Geheimnisse – an `setup.sh` übergeben, Anbieter-Schlüssel sowie Slack- und Uptime-Kuma-URLs zusätzlich in ihre env-Datei geschrieben | ein Geheimnis lesen; jedes andere Geheimnis |

   Nichts aus einem Auftrag wird ausgeführt. Das Skript sichert die bisherigen Dateien, schreibt die neuen und startet
   `bash /opt/kira/setup.sh --apply` – dieselben Prüfungen wie auf der Konsole (Agenten, Gruppen, Modelle gegen
   Bifrost), danach der Neustart dessen, was sich geändert hat. **Lehnt `setup.sh` das Ergebnis ab, werden die
   bisherigen Dateien zurückgelegt** und `setup.sh` läuft erneut; KIRA bleibt, wie es war.
4. **Ergebnis.** Die Seite „Änderungen“ zeigt angewendet / abgelehnt mit den letzten Zeilen der Ausgabe des Servers.
   „Zurücknehmen“ stellt die Dateien einer Änderung als neue, geprüfte Änderung wieder her (der Server bewahrt die
   letzten 50 auf).

**Geschützte Einstellungen.** Einige Einstellungen entscheiden, wer was erreicht oder was aufgezeichnet wird: die
erlaubten IPs von Admin-Oberfläche, Bifrost, Onyx und LLM-API, die Admin-Oberfläche selbst (an/aus, Domain,
Prüfer-Gruppe), die LAN-Sperre, der Privacy Guard (an/aus, Testbetrieb, Modus) und ob Nutzer und Chat-Inhalte in
Bifrost protokolliert werden. Die Oberfläche zeigt sie, kann sie aber nicht ändern – eine gestohlene Admin-Sitzung
oder ein Fehler in der Oberfläche darf den Server nicht öffnen. Geändert werden sie in `env/setup.env` auf dem
Server; oder man erlaubt es der Oberfläche dort mit `ADMIN_EDIT_PROTECTED=true` (eine Entscheidung, die nur auf dem
Server getroffen werden kann).

**Schlüssel und Geheimnisse** lassen sich eintragen, nie lesen: Die Seite zeigt nur, ob einer gespeichert ist. Ein
neuer Wert reist im Auftrag (eine Datei, die nur die Oberfläche und root lesen können, nach höchstens einer Minute
weg), erreicht `setup.sh` als Antwort und steht nie im Ergebnis oder im Protokoll. Anbieter-Schlüssel (Anthropic,
OpenAI, Azure), der Slack-Webhook und die Uptime-Kuma-URLs lassen sich jederzeit ersetzen; die übrigen Geheimnisse
(Keycloak-Client-Secrets, NAS-Kennwort, Onyx-Schlüssel, vLLM-Schlüssel) werden nur beim ersten Einschalten ihrer
Funktion verwendet – später ändern: auf dem Server.

Nicht in der Oberfläche: Versionen
(`versions.env`, [Aktualisieren](../kira/UPDATING.md)) und der Keycloak-Client von KIRA.

Gut zu wissen:

- Das Anwenden dauert etwa eine Minute und startet LibreChat kurz neu – laufende Antworten brechen ab. Änderungen
  sammeln, statt in der Arbeitszeit viele einzelne zu schicken.
- `setup.sh --apply` fragt nichts. Ein Modell ohne bekannten Fallback bekommt keinen (Warnung in der Ausgabe – unter
  Modelle einen setzen); eine Änderung, der noch eine Antwort fehlt (z. B. eine Funktion ohne ihr Geheimnis
  eingeschaltet), bricht mit der Frage in der Ausgabe ab und wird zurückgenommen – Feld ausfüllen und erneut senden.
- Eine in der Oberfläche bearbeitete Datei wird in fester Reihenfolge geschrieben, ohne die Kommentare der
  mitgelieferten Datei.
- Neue Agenten bekommen eines der vorhandenen Symbole; eigene Symboldateien werden auf dem Server nach
  `/opt/kira/agents` kopiert.
- Prüfer sehen diese Seiten, können aber nichts ändern.
- Ein neues Paket ersetzt die mitgelieferten Agenten (`kira/agents/10-…` bis `60-…`): Änderungen daran aus der
  Oberfläche gehen mit einem Paket-Update verloren – für Dauerhaftes einen eigenen Agenten anlegen (eigene Nummer und
  eigener Name) und den mitgelieferten ausblenden.

## Aufbau

| Container | Aufgabe | Netzwerke |
|---|---|---|
| `admin-web` | die Oberfläche (Python). Dateisystem nur lesbar, kein Internet, kein Docker-Zugriff | `kira-adminweb-app` (Caddy), `kira-admin-bifrostdb`, `kira-admin-mongo` |
| `admin-login` | Keycloak-Anmeldung (oauth2-proxy, Client `kira-admin`); nur die Admin- und die Prüfer-Gruppe bekommen eine Sitzung | `kira-adminweb-login` (Caddy), `admin-auth` (Keycloak) |

- **Datenbanken:** `setup.sh` legt das Konto `kira_admin_ro` in der Bifrost-Datenbank (PostgreSQL, nur lesend) und in
  der LibreChat-Datenbank (MongoDB, Rolle `read`) an. Jede Datenbank erreicht `admin-web` über ein eigenes Netzwerk, in
  dem sonst nichts hängt.
- **Zustand des Servers:** Die Oberfläche hat keinen Docker-Socket. `scripts/admin-collect.sh` (cron, alle 2 Minuten)
  schreibt `/opt/admin/data/status.json`, die Konfiguration, die die Oberfläche bearbeitet (`config.json`: Agenten,
  Gruppen, Modellnamen), und die Entscheidungen des Privacy Guards (`guard-events.jsonl`, aufbewahrt
  für `ADMIN_GUARD_DAYS`, Standard `180d`); `admin-web` bindet den Ordner nur lesend ein. Geheimnisse stehen dort
  nicht.
- **Caddy** (`sites/admin.caddy`): erlaubte IPs (`ADMIN_ALLOWED_IPS`), dann die Anmeldung, dann `admin-web`. Die Header
  `X-Auth-Request-*` aus dem Browser werden entfernt; `admin-web` ist nur von Caddy aus erreichbar und prüft die Gruppe
  noch einmal selbst.
- Die Seiten entstehen auf dem Server; der Browser lädt nichts von anderswo (`Content-Security-Policy: default-src
  'none'`), Formulare tragen ein Token, das nur zum angemeldeten Admin passt.

## Fragen des Setups (gespeichert in `/opt/kira/env/setup.env`)

| Variable | Bedeutung |
|---|---|
| `ADMIN_ENABLED` | schaltet den Stack ein; `false` entfernt die Caddy-Site und den Cron-Eintrag (Stack stoppen: `docker compose -f /opt/admin/docker-compose.yml down`) |
| `ADMIN_DOMAIN` | eigene Domain, z. B. `admin.example.com` (DNS wie die KIRA-Domain) |
| `ADMIN_ALLOWED_IPS` | Adressen, die die Oberfläche überhaupt erreichen dürfen (andere: 404) |
| `ADMIN_CLIENT_ID` | Keycloak-Client, Standard `kira-admin` |
| `ADMIN_UI_GROUP` | Keycloak-Gruppe der Admins der Admin-Oberfläche, z. B. `kirahub-admins` – eine eigene Gruppe, **nicht** die Admins von KIRA (`ADMIN_GROUP` in `agents/groups.env`); denselben Namen lehnt `setup.sh` ab. Leer (Installationen von vor dieser Frage): die Admins von KIRA, bis `setup.sh` auf der Konsole läuft und danach fragt |
| `ADMIN_AUDITOR_GROUP` | wird nicht gefragt. Optionale zweite Gruppe (oder Rolle), die nur lesen darf |
| `ADMIN_GUARD_DAYS` | wird nicht gefragt. Wie lange die Entscheidungen des Privacy Guards für die Oberfläche aufbewahrt werden, z. B. `90d` (Standard `180d`) |
| `ADMIN_EDIT_PROTECTED` | wird nicht gefragt und nur hier auf dem Server gesetzt. `true` lässt die Oberfläche auch die geschützten Einstellungen ändern (Standard: aus) |

### Keycloak-Client `kira-admin`

Einmalig im Realm von KIRA (Bezeichnungen von Keycloak 26):

| Einstellung | Wert |
|---|---|
| Client type / Client ID / Name | OpenID Connect / `kira-admin` / KIRAhub Admin |
| Client authentication | **On** (Secret – `setup.sh` fragt danach) |
| Standard flow | **On**; Direct access grants, Implicit flow, Service accounts, Device grant, CIBA: Off |
| PKCE method | S256 |
| Root URL / Home URL | `https://<Admin-Domain>` / `https://<Admin-Domain>/` |
| Valid redirect URIs | `https://<Admin-Domain>/oauth2/callback` (genau so, kein `*`) |
| Web origins | leer |

Client scopes → `kira-admin-dedicated` → Add mapper → By configuration:

| Mapper | Einstellungen |
|---|---|
| Group Membership | Name `groups`, Claim `groups`, Full group path **aus**, ID token, Access token und Userinfo an |
| User Client Role | Name `roles`, Client = der KIRA-Client (`OPENID_CLIENT_ID` von LibreChat), Claim `roles`, Multivalued an, ID token, Access token und Userinfo an |
| Audience | Name `audience`, Included client audience `kira-admin`, Access token an |

Der Admin-Nutzer muss Mitglied der Gruppe der Admin-Oberfläche sein (`ADMIN_UI_GROUP`, z. B. `kirahub-admins`). Diese
Gruppe ist getrennt von den Admins von KIRA (`kira-admins`): Die Mitgliedschaft in der einen gibt in der anderen nichts. Die E-Mail-Adresse muss bestätigt sein (`"email_verified": true`); andere weist der Anmeldedienst ab.
Wer aus der Gruppe entfernt wird, behält den Zugang höchstens 30 Minuten (Erneuerung der Sitzung); sofort:
„Abmelden“ oben rechts (beendet auch die Sitzung bei Keycloak – und damit die Anmeldung an KIRA in diesem Browser) oder
`admin-login` neu starten.

Die Oberfläche erscheint in der Sprache von KIRA (`KIRA_LANGUAGE`); jeder Admin kann oben rechts zwischen Deutsch und
Englisch umschalten. Die Wahl bleibt im Browser (Cookie `kira_lang`) und ändert für andere nichts.

### Symbole der Agenten

Unter „Agent bearbeiten“ lässt sich ein Symbol aus den vorhandenen wählen, hochladen (PNG, JPEG oder WebP, höchstens
256 KB) oder aus dem Titel erzeugen: Beim Anwenden bittet der Server ein Modell um ein Piktogramm
(`kira/scripts/agent-icon.py`) und setzt es auf eine Kachel im Stil der mitgelieferten Symbole. Die Farbe folgt dem
Dateinamen, ein Agent behält sie also, wenn das Symbol neu gezeichnet wird. Das Modell: `ICON_MODEL` (Einstellungen →
Funktionen), sonst `ICON_MODEL_DEFAULT` in `kira/models.env`; die Anfrage läuft über Bifrost mit dem Schlüssel von KIRA
und zählt zu KIRAs Budget. Die Antwort des Modells gilt als Daten: Übernommen werden nur einfache Formen mit Zahlen,
Weiß und der Akzentfarbe – kein Skript, kein Stil, kein Link, kein Text, keine Adresse. Kommt keine brauchbare Antwort,
wird die ganze Änderung abgelehnt. Auf der Konsole: `python3 -I /opt/kira/scripts/agent-icon.py <NN-name> "<Titel>"`.

## Betrieb und Fehlersuche

| Aufgabe | So geht es |
|---|---|
| Oberfläche ohne Server ansehen | `cd admin/app && ADMIN_DEMO=true ADMIN_SECRET=x STATE_DIR=/tmp/kira-admin python3 -m kiraadmin.web`, dann `http://localhost:8080` – erfundene Daten, keine Anmeldung |
| Logs | `docker logs admin-web` · `docker logs admin-login` (Anmeldungen) · `journalctl -t kira-admin` (Sammler) · `journalctl -t kira-admin-apply` (Änderungen) |
| Eine Änderung bleibt bei „wartet auf den Server“ | cron startet `scripts/admin-apply.py` jede Minute – von Hand zeigt `python3 -I /opt/kira/scripts/admin-apply.py` den Grund; ein langer `setup.sh`-Lauf (Image-Build) hält den nächsten auf, bis er fertig ist |
| Einen Auftrag von Hand prüfen | `python3 -I /opt/kira/scripts/admin-apply.py --check /opt/admin/queue/pending/<id>.json` |
| Frühere Fassungen geänderter Dateien | `/opt/admin/history/<id>/` (nur root), Ergebnis jeder Änderung: `/opt/admin/data/changes.jsonl` |
| „Der Server hat noch keinen Zustand gemeldet“ | `bash /opt/kira/scripts/admin-collect.sh` – Fehler? cron installiert (`/etc/cron.d/kira`)? |
| „Bifrost / LibreChat: Daten sind gerade nicht erreichbar“ | das Nur-Lese-Konto fehlt: `setup.sh` erneut ausführen, während beide Datenbanken laufen; `docker logs admin-web` nennt die Art des Fehlers |
| Kosten je Person sind leer | `SEND_USER_HEADERS=false` – Bifrost bekommt keine Person |
| 403 nach der Anmeldung | der Nutzer ist nicht in der Admin- oder Prüfer-Gruppe, oder der Claim `groups`/`roles` fehlt im Token (Mapper oben) |
| Protokoll in der Sicherung | die nächtliche Sicherung legt das Volume `admin_state` (`audit.jsonl`, `unlocks.json`) als `admin-state.tar.gz` ab; von Hand: `docker cp admin-web:/state/audit.jsonl .` |
| Neue Pseudonyme | `ADMIN_SECRET` in `env/admin-web.env` ändern, `setup.sh` – alte Pseudonyme im Protokoll passen dann nicht mehr |
| Tests | `tests/run-checks.sh admin` |

Die Spalten der Log-Tabelle von Bifrost unterscheiden sich je Version; die Oberfläche fragt die Datenbank, welche es
gibt, und lässt Fehlendes weg. Nach einem Update von Bifrost oder LibreChat die Seiten Kosten, Anfragen, Nutzung und
Chats prüfen ([Aktualisieren](../kira/UPDATING.md)).
