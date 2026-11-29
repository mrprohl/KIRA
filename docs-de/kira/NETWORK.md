# Netzwerke und Container

Welcher Container an welchem Docker-Netzwerk hängt. Maßgeblich: die `compose.yml`-Dateien der Stacks und `setup.sh`
(legt die gemeinsamen Netzwerke an). Subnetze im Kapitel „Überblick“, Abschnitt „Verbindungen und Netzwerke“.

![Netzwerke von KIRA](docs/network.svg)

## Regeln

- **Nur Caddy veröffentlicht Ports** auf dem Host: 80, 443 und `127.0.0.1:8080` (Bifrost-Oberfläche über SSH-Tunnel).
  Jeder andere Dienst ist nur über Caddy und sein `kira-proxy-*`-Netzwerk erreichbar.
- **Datenbanken haben kein Internet.** Sie sitzen nur im internen Netzwerk ihres eigenen Stacks (`*_backend`); ein
  Stack kann die Datenbank eines anderen nicht erreichen. Eine Ausnahme: Die optionale Admin-Oberfläche liest die
  Datenbanken von Bifrost und LibreChat mit Nur-Lese-Konten (Tabelle unten).
- **Jedes gemeinsame Netzwerk verbindet einen Client mit einem Dienst:** Die Clients von Caddy und Bifrost haben je ein
  eigenes Netzwerk, sie erreichen also den Dienst, aber nicht einander – ein kompromittierter Client (z. B. Onyx oder
  der Dokumenten-Sync) erreicht weder LibreChat noch die RAG-API noch einen anderen Client:
    - `kira-proxy-librechat`, `kira-proxy-bifrost`, `kira-proxy-onyx` → Caddy zu LibreChat, Bifrost, Onyx-nginx
    - `kira-llm-librechat`, `kira-llm-rag`, `kira-llm-onyx`, `kira-llm-docs` → LibreChat, die RAG-API, Onyx und der
      Dokumenten-Sync zu Bifrost
    - `kira-docsweb-login`, `kira-docsweb-download` → Caddy zur Anmeldung und zum Download der Originaldateien
    - `kira-adminweb-login`, `kira-adminweb-app` → Caddy zur Anmeldung und zu den Seiten der Admin-Oberfläche;
      `kira-admin-bifrostdb`, `kira-admin-mongo` → die Admin-Oberfläche zu den beiden Datenbanken, die sie liest
    - `kira-search` → Websuche, `kira-onyx` → Onyx MCP, `kira-code` → Code-Interpreter-API, `kira-docs` →
      Dokumentensuche (jeweils nur LibreChat und dieser Dienst); `kira-docs-onyx` → Dokumenten-Sync und -Suche zur
      Onyx-API

- **Internet nur, wo nötig**, jeder Stack über sein eigenes Egress-Netzwerk (`172.31.60–67.0/24`). Die LAN-Sperre
  (`kira-egress-firewall`) verwirft Verkehr aus diesen Netzwerken ins LAN und zum Host – und aus allen internen
  Netzwerken (`172.30.0.0/16`) zu den eigenen Diensten des Hosts.
- **LibreChat hat kein Internet**, wenn Keycloak im LAN steht (`KEYCLOAK_INTERNAL_IP` gesetzt oder sein Name löst zu
  einer privaten Adresse auf) und die LAN-Sperre an ist: Aus `kira-outbound` sind nur Keycloak:443 und DNS erlaubt. Mit
  Keycloak nur über das Internet bekommt LibreChat Internet wie die anderen Stacks. KI, Websuche und Intranet laufen
  immer über die internen Netzwerke.
- **Nur LibreChat, Onyx und die Anmeldedienste der Dokumente und der Admin-Oberfläche erreichen Keycloak** im LAN (Anmeldung; Onyx für optionales
  SSO in seinem Admin-Bereich) – Bifrost und die Websuche nicht. `builder-sync.py` läuft auf dem Host und ist nicht
  betroffen.
- **Nur `docs-sync` erreicht das NAS** – genau seine IP auf Port 445, sonst nichts (kein Internet, kein DNS, kein
  anderes LAN-Ziel; Kette `KIRA-EGRESS-DOCS`).

## Container × Netzwerk

✔ = angeschlossen. „Internet“ = das Egress-Netzwerk des Stacks (`kira-edge`, `kira-outbound`, `bifrost-outbound`,
`websearch-outbound`, `onyx-outbound`, `docs-outbound`, `docs-auth`, `admin-auth`). „Stack-intern“ = `kira_backend`,
`bifrost_backend`, `websearch_backend`, `onyx_backend`, `codeinterpreter_backend`. Alle Netzwerke außer den
Egress-Netzwerken sind `internal` (kein Internet). Bei `kira-proxy-*` und `kira-llm-*` steht das Netzwerk des
Containers (z. B. `librechat` = `kira-proxy-librechat`).

| Stack | Container | Internet | kira-proxy-* | kira-llm-* | kira-search | kira-onyx | kira-code | Stack-intern |
|---|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| caddy | `caddy` | ✔ | alle drei (`librechat` .2) | | | | | |
| kira | `librechat` | ✔ (nur Keycloak:443 + DNS) | `librechat` | `librechat` | ✔ | ✔ | ✔ | ✔ |
| kira | `librechat-mongodb` | | | | | | | ✔ |
| kira | `librechat-meilisearch` | | | | | | | ✔ |
| kira | `librechat-rag` | | | `rag` | | | | ✔ |
| kira | `librechat-vectordb` | | | | | | | ✔ |
| bifrost | `bifrost` | ✔ (KI-Anbieter) | `bifrost` | alle vier | | | | ✔ |
| bifrost | `bifrost-db` | | | | | | | ✔ |
| websearch | `searxng` | ✔ | | | ✔ | | | |
| websearch | `firecrawl` | ✔ | | | ✔ | | | ✔ |
| websearch | `firecrawl-playwright` | ✔ | | | | | | ✔ |
| websearch | `firecrawl-redis` | | | | | | | ✔ |
| websearch | `firecrawl-rabbitmq` | | | | | | | ✔ |
| websearch | `firecrawl-nuq-postgres` | | | | | | | ✔ |
| onyx | `onyx-nginx` | | `onyx` | | | | | ✔ |
| onyx | `onyx-api` | ✔ | | `onyx` | | | | ✔ |
| onyx | `onyx-background` | ✔ | | `onyx` | | | | ✔ |
| onyx | `onyx-web` | | | | | | | ✔ |
| onyx | `onyx-mcp` | | | | | ✔ | | ✔ |
| onyx | `onyx-inference-model` | ✔ | | | | | | ✔ |
| onyx | `onyx-indexing-model` | ✔ | | | | | | ✔ |
| onyx | `onyx-db` | | | | | | | ✔ |
| onyx | `onyx-opensearch` | | | | | | | ✔ |
| onyx | `onyx-cache` | | | | | | | ✔ |
| codeinterpreter | `codeapi` (API) | | | | | | ✔ | ✔ |
| codeinterpreter | `codeapi-worker`, `codeapi-sandbox`, `codeapi-egress`, `codeapi-toolcall`, `codeapi-files`, `codeapi-redis`, `codeapi-minio` | | | | | | | ✔ |

Dokumente (Stack `docs`, nur mit `DOCS_ENABLED=true`):

| Container | Egress | kira-docs | kira-docs-onyx | kira-docsweb-* | kira-llm-* |
|---|:-:|:-:|:-:|:-:|:-:|
| `docs-sync` | `docs-outbound`: nur das NAS ip:445 | | ✔ | | `docs` |
| `docs-search` | | ✔ | ✔ | | |
| `docs-download` | | | | `download` | |
| `docs-login` | `docs-auth`: Keycloak (wie LibreChat) | | | `login` | |
| `librechat` | | ✔ | | | |
| `onyx-api` | | | ✔ | | |
| `caddy` | | | | beide | |
| `bifrost` | | | | | `docs` |

Admin-Oberfläche (Stack `admin`, nur mit `ADMIN_ENABLED=true`):

| Container | Egress | kira-adminweb-* | kira-admin-bifrostdb | kira-admin-mongo |
|---|:-:|:-:|:-:|:-:|
| `admin-web` | | `app` | ✔ | ✔ |
| `admin-login` | `admin-auth`: Keycloak (wie LibreChat) | `login` | | |
| `caddy` | | beide | | |
| `bifrost-db` | | | ✔ | |
| `librechat-mongodb` | | | | ✔ |

Die beiden Datenbanken sind die einzige Ausnahme von „Datenbanken nur im eigenen Stack“: Die Admin-Oberfläche liest sie
mit Nur-Lese-Konten, jeweils über ein Netzwerk, in dem sonst nichts hängt.

Die Onyx-Container laufen nur, wenn Onyx im Setup eingeschaltet ist; sonst bleiben `kira-onyx`, `kira-proxy-onyx` und
`kira-llm-onyx` leer. Der Code-Interpreter läuft nur mit `CODE_INTERPRETER=true`; er hat überhaupt kein Internet und
kein LAN (`codeinterpreter_backend` ist intern) – die Sandbox-VMs erreichen nur das Egress-Gateway und LibreChat nur die
API `codeapi:3112`.

## Was nach außen geht

| Egress-Netzwerk | Container | Ziele |
|---|---|---|
| `kira-edge` | Caddy | Let's Encrypt (nicht nötig mit `UPSTREAM_PROXY_CERTS=true`) |
| `kira-outbound` | LibreChat | nur Keycloak (mit Keycloak im LAN sonst nichts) |
| `bifrost-outbound` | Bifrost | Anthropic, OpenAI, Azure OpenAI; mit Privacy Guard die vier vLLM-Server und mit `DOCS_VISION_MODE=local` das Bildmodell im LAN (genau ip:port, `BIFROST_LAN_DST`) |
| `websearch-outbound` | SearXNG, Firecrawl, Browser | Suchmaschinen, Webseiten |
| `onyx-outbound` | Onyx-API, Indizierung, Modelle | SharePoint/Graph, Hugging Face, Keycloak (optionales SSO) |
| `docs-outbound` | docs-sync | das NAS, genau ip:445 (`DOCS_NAS_DST`) – sonst nichts |
| `docs-auth` | docs-login | nur Keycloak (Regeln wie für LibreChat) |
| `admin-auth` | admin-login | nur Keycloak (Regeln wie für LibreChat) |

Prüfen auf dem Server: `docker network inspect <netzwerk> -f '{{range .Containers}}{{.Name}} {{end}}'`.
