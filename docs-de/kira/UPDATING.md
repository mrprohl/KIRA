# KIRA aktualisieren

Was zu prüfen ist, wenn eine Komponente eine neue Version bekommt – LibreChat, Bifrost, Onyx, der Code-Interpreter, die
übrigen Images, die KI-Modelle und das KIRA-Paket selbst. Die Versionen stehen fest in
`/opt/<stack>/env/versions.env` (Vorlage `versions.env.example` in jedem Stack-Ordner), die Modellnamen in
`kira/models.env`.

## Jedes Update, in dieser Reihenfolge

1. **Release Notes lesen** – alle Versionen zwischen der alten und der neuen (Links unten). Achten auf
   Datenbank-Migrationen, entfernte Einstellungen und inkompatible Änderungen. Immer nur eine Komponente auf einmal.
2. **Sichern:** `bash /opt/kira/scripts/backup.sh` (Bifrost-DB, MongoDB, RAG, Onyx-DB, Uploads, `/opt` mit den
   Secrets). Den alten Tag notieren.
3. **Tag ändern** in `/opt/<stack>/env/versions.env`.
4. **Ausführen:** `bash /opt/kira/setup.sh` – lädt den neuen Tag und startet neu, was sich geändert hat. Neue Images
   zum *selben* Tag (z. B. `latest`): `bash /opt/kira/setup.sh --update`.
5. **Prüfen:** `bash /opt/kira/scripts/self-test.sh --request`, danach die Punkte der Komponente unten, dann
   `docker logs --since 10m <container>` auf Fehler.
6. **Zurück**, wenn etwas nicht stimmt: alten Tag in `versions.env`, erneut `setup.sh`. Eine Version, die ihre Datenbank
   migriert hat, lässt sich meist nur mit der Sicherung zurücknehmen – zurückspielen ([Überblick](README.md),
   „Wiederherstellen“ unter der Betriebstabelle).

## Das KIRA-Paket

- Das neue Paket über `/opt` entpacken (`unzip -o kira-stack.zip -d /opt`), danach `bash /opt/kira/setup.sh`. Es ergänzt
  Variablen, die in `versions.env.example` neu sind, in `env/versions.env` (gesetzte Versionen bleiben) und fragt nur
  neue Fragen.
- Bleibt erhalten: jeder `env/`-Ordner (Secrets, `setup.env`, eigene Modellnamen in `env/models.env`), `kira/config/`,
  `kira/agents/groups.env`, `bifrost/config/bifrost.json`, von Hand geänderte Caddy-Site-Dateien (`setup.sh` legt
  `<name>.new` daneben). Ersetzt: jede Datei des Pakets, auch `kira/models.env` und die Agenten des Pakets – eigene
  Agenten unter eigenen Dateinamen (z. B. `65-vertrieb.env`) bleiben. Ebenfalls ersetzt: die Texte der Produktseite
  (`site/src`) – geänderte Seiten woanders aufbewahren, zurückkopieren und `setup.sh` ausführen.
- **Agenten je Gruppe, ab dieser Version:** Wer in mehreren Gruppen ist, sieht die Agenten aller (bisher: einer), und
  `GUARD_EXEMPT_GROUP` ist ein Schalter – Agenten mit `GUARD_EXEMPT=true` stehen in den normalen Gruppen und werden
  für alle geprüft, die nicht Mitglied sind (bisher: nur für diese eine Gruppe sichtbar). Eine vorhandene `groups.env`
  funktioniert weiter: Eine Gruppe, die zugleich `GUARD_EXEMPT_GROUP` ist und mit Agenten aufgeführt wird, verhält
  sich wie bisher. Neu: Auch Admins werden geprüft, wenn sie nicht Mitglied sind, und beides braucht das
  Keycloak-Dienstkonto (`env/keycloak-sync.env`).
- Änderungen am Code dieses Repositorys: vorher die Tests laufen lassen (`tests/README.md`; die CI führt sie bei jedem
  Push aus).

## KI-Modelle

Alle Modellnamen, die nicht je Agent gewählt werden, stehen in **`kira/models.env`**: die Modelle der Anbieter (für die
Bifrost-Keys freigegeben), das kleine Modell für Titel und Zusammenfassungen, das Embedding-Modell, die im Setup
angebotenen Vorgaben, die Modelle des Onyx-Keys und externer Dienste, die Fallbacks zwischen Claude und GPT und die
Preise für die Verbrauchsangaben von LibreChat. Eigene Werte gehören nach `env/models.env` (gleiche Namen, nur die
geänderten Zeilen – bleibt bei Updates erhalten).

Neue Modellgeneration, z. B. ein neues Claude-Modell:

1. `env/models.env`: den neuen Namen in `ANTHROPIC_MODELS` aufnehmen (den alten behalten, bis ihn kein Agent mehr nutzt)
   und – wenn er ein Modell ablöst – in `SMALL_MODEL`, `DOCS_VISION_DEFAULT`, `GUARD_TEST_DEFAULT`, `DEFAULT_FALLBACKS`,
   `MODEL_PRICES`.
2. Agenten: `MODEL=` in `kira/agents/<agent>.env`; Modellgruppen eigener Agenten: `builder.<gruppe>=` in
   `agents/groups.env`; Werte in `env/setup.env`, die ein Modell nennen (`DOCS_VISION_MODEL`, `GUARD_TEST_*_MODEL`,
   `MODEL_FALLBACKS`, `MODEL_REPLACEMENTS`).
3. `bash /opt/kira/setup.sh` – nimmt neue Namen in `bifrost.json` auf (Anbieter-Keys und der Key von LibreChat) und
   erzeugt die Fallback-Regeln und `librechat.yaml` neu. Es entfernt nie einen Namen: Alte Modelle bleiben freigegeben,
   bis sie in der Bifrost-Oberfläche entfernt werden (Virtual Keys, Providers).
4. Die Keys von Onyx (`vk-onyx`) und externen Diensten (`vk-<name>`) entstehen einmalig – ihre Modelle in der
   Bifrost-Oberfläche ändern.
5. `EMBEDDING_MODEL` nur mit Bedacht: Uploads, die mit dem alten Modell indiziert sind, werden nicht mehr gefunden – sie
   müssen neu hochgeladen werden.

## LibreChat (Stack `kira`)

Versionen: `LIBRECHAT_TAG`, `RAG_API_TAG` – [LibreChat-Releases](https://github.com/danny-avila/LibreChat/releases),
[RAG API](https://github.com/danny-avila/rag_api/releases).

- [ ] **Konfigurationsversion:** `CONFIG_VERSION` in `kira/scripts/librechat-config.py` – die `librechat.yaml`-Version
      des Releases (Changelog bzw. `librechat.example.yaml` dieses Tags). Einstellungen, die KIRA schreibt (interface,
      endpoints, modelSpecs, agents, mcpServers, webSearch, speech, memory, summarization), können umbenannt sein.
- [ ] **Schema-Test:** `librechat-data-provider` in `tests/librechat/package.json` auf die Version dieses Releases, dann
      die Setup-Profile (`tests/setup/run-profiles.sh`) – sie prüfen jede erzeugte `librechat.yaml` gegen das Schema
      von LibreChat.
- [ ] **Agenten je Gruppe und Builder-Profile:** `scripts/agent-groups.js` und `scripts/builder-sync.js` laufen im
      Container mit internen Modulen von LibreChat (`~/db`, `~/models`: Rollen, Rollen-Konfigurationen,
      Nutzer-Konfigurationen, Tombstones). Das ist keine öffentliche Schnittstelle – nach dem Update
      `bash /opt/kira/scripts/agent-groups.sh` ausführen und als Nutzer zweier Gruppen anmelden: nach dem nächsten Lauf
      von `builder-sync.py` die Agenten beider, keine fremden Endpunkte, Bild-Agent vorhanden; als Mitglied von
      `GUARD_EXEMPT_GROUP` antwortet der ungeprüfte Agent ohne Hinweis des Privacy Guard.
      `tests/setup/groups_check.py` führt diese Profile mit LibreChats eigenem Code zusammen
      (`@librechat/data-schemas`, Version in `tests/librechat/package.json` – mit `LIBRECHAT_TAG` anheben).
- [ ] **Stylesheet:** Mit `UI_HIDE_EXTRAS=true` müssen die Seitenleiste „MCP Server“ und der Button „Fork“ weiter
      ausgeblendet sein (Selektoren in `setup.sh`, Überblick, Abschnitt „Branding“, „Eigenes Stylesheet“) – sonst sind sie nur
      wieder sichtbar.
- [ ] **MCP-Werkzeuge:** Websuche, Intranet (Onyx) und Dokumente (`dokumente_suchen`, `dokument_lesen`) funktionieren im Chat;
      `docker logs librechat 2>&1 | grep -i mcp`.
- [ ] **Anmeldung, Upload und Suche:** Keycloak-Anmeldung, ein Datei-Upload mit einer Frage dazu (RAG API), ein
      temporärer Chat, Sprache und Bilder, falls eingeschaltet, der Dialog der Nutzungsbedingungen, falls eingeschaltet.
- [ ] MongoDB (`MONGO_TAG`): eine neue Hauptversion nur mit `mongodump`/`mongorestore`. Meilisearch (`MEILI_TAG`): eine
      neue Version braucht einen neuen Index – Volume löschen, LibreChat baut ihn neu auf. pgvector: wie im offiziellen
      Paket von LibreChat.

## Bifrost (Stack `bifrost`)

Version: `BIFROST_TAG` – [Changelog](https://docs.getbifrost.ai/changelogs). Bifrost migriert seine Datenbank beim
Start: vorher sichern, ohne Sicherung kein Weg zurück.

- [ ] **Konfiguration:** `setup.sh` schreibt `bifrost/config/bifrost.json` (`source_of_truth: config.json`: Provider,
      Governance mit Budgets, Virtual Keys, Routing-Regeln, Plugins). Im Changelog auf umbenannte Felder achten – die
      Setup-Profile zeigen, was erzeugt wird (`tests/out/bifrost-<profil>.json`).
- [ ] **Privacy Guard:** Mit `PRIVACY_GUARD=true` baut `setup.sh` Bifrost mit dem Plugin aus dem Quellcode des neuen
      Tags (`bifrost/plugins/privacy-guard/Dockerfile`, Basis-Images aus dem Dockerfile von Bifrost). Der Build führt
      die Tests des Guards aus und bricht ab, wenn sich die Plugin-Schnittstelle geändert hat (`kiraguard/main.go`) –
      dann das Plugin anpassen, `tests/guard/run.sh`. Nach dem Start: `self-test.sh --request` (die Test-IBAN muss
      lokal beantwortet werden).
- [ ] **Keys und Budgets:** In der Bifrost-Oberfläche sind alle Virtual Keys, Budgets und Fallback-Regeln (`fb-…`) da;
      ein externer Dienst und Onyx erreichen weiter ihre Modelle.
- [ ] Postgres (`POSTGRES_TAG`): eine neue Hauptversion nur mit `pg_dump`/`pg_restore`.

## Onyx (Stack `onyx`, optional)

Version: `ONYX_TAG` – [Releases](https://github.com/onyx-dot-app/onyx/releases). Die Hilfs-Images (`ONYX_POSTGRES_TAG`,
`OPENSEARCH_TAG`, `ONYX_REDIS_TAG`, `ONYX_NGINX_TAG`) folgen Onyx' eigener
`deployment/docker_compose/docker-compose.yml` desselben Tags.

- [ ] **Compose-Datei:** `onyx/compose.yml` mit Onyx' `docker-compose.yml` des neuen Tags vergleichen – neue oder
      umbenannte Dienste, Umgebungsvariablen, Volumes, die Modell-Server.
- [ ] **nginx:** `onyx/nginx/` enthält Kopien der Vorlagen von Onyx (`app.conf.template`, `mcp*.conf.inc.template`,
      `run-nginx.sh`, Lizenz in `onyx/nginx/LICENSE`) – mit dem neuen Tag vergleichen und Änderungen übernehmen.
- [ ] **Dokumenten-Sync:** `docs/app/kiradocs` nutzt die API von Onyx (`/onyx-api/ingestion`,
      `/manage/admin/document-set`, `/manage/admin/connector-with-mock-credential`). Nach dem Update:
      `docker logs --tail 50 docs-sync` ohne Fehler, ein Agent mit Dokumenten findet ein Dokument und der Link zum
      Original öffnet sich.
- [ ] **Intranet-Agent:** Eine Frage an den Intranet-Agenten liefert Treffer (Onyx MCP, `onyx-mcp`); der Admin-Bereich
      von Onyx öffnet sich (Domain der Onyx-Oberfläche) und der LLM-Anbieter „Bifrost“ ist noch eingerichtet.
- [ ] Hauptversionen von OpenSearch oder Postgres: den Upgrade-Hinweisen von Onyx folgen – Onyx indiziert unter Umständen
      alles neu (Stunden).

## Code-Interpreter (Stack `codeinterpreter`, optional)

Versionen: `CODEAPI_VERSION` **und** `CODEAPI_COMMIT` –
[Releases](https://github.com/ClickHouse/code-interpreter/releases); der Commit eines Tags:
`git ls-remote https://github.com/ClickHouse/code-interpreter refs/tags/<tag>^{}`.

- [ ] **Override:** `codeinterpreter/compose.kira.yml` ändert die eigene `docker-compose.yaml` des Projekts (Anmeldung
      mit den Tokens von KIRA, eigene Secrets, keine Ports, kein Internet, Containernamen `codeapi-*`, Limits).
      Dienstnamen und Variablen mit dem neuen Release vergleichen.
- [ ] **Neu bauen:** `rm -rf /opt/codeinterpreter/src`, dann `setup.sh` – klont den Tag, prüft den Commit und baut die
      Images (30 Minuten oder länger).
- [ ] **Prüfen:** `self-test.sh` (Abschnitt „Code interpreter“), danach im Chat mit dem Code-Agenten: ein Diagramm und
      eine Word-Datei mit Vorschau und Download. `setup.sh` führt `lifecycle.js` (Ablauf gespeicherter Dateien) im
      Container `codeapi-files` aus – keine Warnung dazu in seiner Ausgabe.

## Admin-Oberfläche (Stack `admin`, optional)

Versionen: `OAUTH2_PROXY_TAG`, `PYTHON_IMAGE`; Python-Pakete fest in `admin/app/requirements.txt`. Die Oberfläche liest
die Datenbanken von Bifrost und LibreChat direkt – deren Updates wiegen schwerer als ihre eigenen.

- [ ] **Nach einem Bifrost-Update:** Die Seiten Kosten und Anfragen zeigen aktuelle Zahlen. Die Oberfläche fragt die
      Datenbank, welche Spalten die Log-Tabelle hat, und lässt fehlende weg (`admin/app/kiraadmin/sources.py`); eine
      umbenannte Spalte zeigt sich als „–“ oder leere Token – Abfrage anpassen, `tests/run-checks.sh admin` (mit
      `ADMIN_TEST_PG_DSN`).
- [ ] **Nach einem LibreChat-Update:** Seiten Nutzung und Chats – Personen, Unterhaltungen je Agent (Feld `spec` der
      Unterhaltungen), Nachrichten (Felder `text` / `content`). Eine Unterhaltung nach einer Freischaltung öffnen.
- [ ] **Eine neue oder geänderte Frage in `setup.sh`:** in `admin/app/kiraadmin/settings.json` nachtragen (Form,
      Abschnitt, Schalter, von dem sie abhängt) – sonst zeigt die Seite Einstellungen sie nicht, und die Installation
      im Browser bleibt an dieser Frage stehen. Die Setup-Profile fahren die Installation im Browser von Anfang bis
      Ende durch (`--web`).
- [ ] **Nach einer Änderung der Logzeile des Privacy Guards** (`guard.go`): `scripts/admin-collect.sh` wertet sie aus;
      die Setup-Profile testen das mit Beispielzeilen (`tests/setup/stub/docker`).

## Übrige Komponenten

| Komponente | Version | Prüfen nach dem Update |
|---|---|---|
| Caddy | `CADDY_TAG` (`2-alpine` = neuestes Caddy 2) | `docker exec caddy caddy validate --config /etc/caddy/Caddyfile`; alle Domains antworten, Zertifikate werden erneuert |
| SearXNG, Firecrawl | `SEARXNG_TAG`, `FIRECRAWL_TAG`, `FIRECRAWL_PLAYWRIGHT_TAG`, `FIRECRAWL_NUQ_TAG` | eine Websuche im Chat mit Quellen; `docker logs firecrawl` |
| Dokumente | `OAUTH2_PROXY_TAG`, `PYTHON_IMAGE`; Python-Pakete fest in `docs/app/requirements.txt` | vorher `tests/run-checks.sh docs`; danach: Anmeldung für einen Download, ein Scan wird gelesen |
| vLLM (GPU-Server) | `VLLM_TAG` je Instanz (`vllm/*.env`), die Modelle (`MODEL=`) | `self-test.sh`, Abschnitt Privacy Guard; die bereitgestellten Namen (`kira-privacy`, `kira-safety`, `kira-answer`, `kira-embedding`, `kira-vision`) bleiben |
| Postgres von Bifrost, MongoDB, Meilisearch | siehe die Stacks oben | Hauptversionen nur mit Dump und Restore |
| Code dieses Repositorys | Go (Basis-Image des Bifrost-Builds), Node im Image von LibreChat | die CI (`.github/workflows/ci.yml`) |

Images, die es nur als `latest` gibt (Hilfsdienste von Firecrawl, MinIO), ändern sich nur mit `setup.sh --update`; per
Digest festlegen (`image@sha256:…`), wenn sie sich nicht unbemerkt ändern dürfen.
