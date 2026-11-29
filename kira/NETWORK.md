# KIRA – networks and containers

Which container is attached to which Docker network. Source of truth: the `compose.yml` files of the stacks and
`setup.sh` (creates the shared networks). Subnets in [README.md](README.md#connections-and-networks).

![KIRA networks](docs/network.svg)

## Rules

- **Only Caddy publishes ports** on the host: 80, 443 and `127.0.0.1:8080` (Bifrost UI via SSH tunnel). Every other
  service is reachable only through Caddy and its `kira-proxy-*` network.
- **Databases have no internet.** They sit only in the internal network of their own stack (`*_backend`); one
  stack cannot reach the database of another. One exception: the optional admin interface reads the Bifrost and the
  LibreChat database with read-only accounts (table below).
- **Each shared network connects one client with one service:** the clients of Caddy and Bifrost each have a network
  of their own, so they reach the service but not each other – a compromised client (e.g. Onyx or the document sync)
  reaches neither LibreChat nor the RAG API nor another client:
    - `kira-proxy-librechat`, `kira-proxy-bifrost`, `kira-proxy-onyx` → Caddy to LibreChat, Bifrost, Onyx nginx
    - `kira-llm-librechat`, `kira-llm-rag`, `kira-llm-onyx`, `kira-llm-docs` → LibreChat, the RAG API, Onyx and the
      document sync to Bifrost
    - `kira-docsweb-login`, `kira-docsweb-download` → Caddy to the login and to the download of the original files
    - `kira-adminweb-login`, `kira-adminweb-app` → Caddy to the login and to the pages of the admin interface;
      `kira-admin-bifrostdb`, `kira-admin-mongo` → the admin interface to the two databases it reads
    - `kira-search` → web search, `kira-onyx` → Onyx MCP, `kira-code` → code interpreter API, `kira-docs` → document
      search (each only LibreChat and that service); `kira-docs-onyx` → document sync and search to the Onyx API

- **Internet only where needed**, each stack through its own egress network (`172.31.60–67.0/24`). The LAN block
  (`kira-egress-firewall`) drops traffic from these networks to the LAN and to the host – and from all internal
  networks (`172.30.0.0/16`) to the host's own services.
- **LibreChat has no internet** when Keycloak is in the LAN (`KEYCLOAK_INTERNAL_IP` set, or its name resolves to a
  private address) and the LAN block is on: from `kira-outbound` only Keycloak:443 and DNS are allowed. With Keycloak
  only via the internet, LibreChat gets internet like the other stacks.
  AI, web search and intranet always run over the internal networks.
- **Only LibreChat, Onyx and the login services of the documents and the admin interface reach Keycloak** in the LAN (login; Onyx for optional SSO in
  its admin area) – Bifrost and the web search do not. `builder-sync.py` runs on the host and is not affected.
- **Only `docs-sync` reaches the NAS** – exactly its IP on port 445, nothing else (no internet, no DNS, no other LAN
  destination; chain `KIRA-EGRESS-DOCS`).

## Container × network

✔ = attached. "Internet" = the egress network of the stack (`kira-edge`, `kira-outbound`, `bifrost-outbound`,
`websearch-outbound`, `onyx-outbound`, `docs-outbound`, `docs-auth`, `admin-auth`). "Stack internal" = `kira_backend`, `bifrost_backend`, `websearch_backend`,
`onyx_backend`, `codeinterpreter_backend`. All networks except the egress networks are `internal` (no internet).

`kira-proxy-*` and `kira-llm-*` name the network of the container (e.g. `librechat` = `kira-proxy-librechat`).

| Stack | Container | Internet | kira-proxy-* | kira-llm-* | kira-search | kira-onyx | kira-code | Stack internal |
|---|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| caddy | `caddy` | ✔ | all three (`librechat` .2) | | | | | |
| kira | `librechat` | ✔ (only Keycloak:443 + DNS) | `librechat` | `librechat` | ✔ | ✔ | ✔ | ✔ |
| kira | `librechat-mongodb` | | | | | | | ✔ |
| kira | `librechat-meilisearch` | | | | | | | ✔ |
| kira | `librechat-rag` | | | `rag` | | | | ✔ |
| kira | `librechat-vectordb` | | | | | | | ✔ |
| bifrost | `bifrost` | ✔ (AI providers) | `bifrost` | all four | | | | ✔ |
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

Documents (stack `docs`, only with `DOCS_ENABLED=true`):

| Container | Egress | kira-docs | kira-docs-onyx | kira-docsweb-* | kira-llm-* |
|---|:-:|:-:|:-:|:-:|:-:|
| `docs-sync` | `docs-outbound`: only the NAS ip:445 | | ✔ | | `docs` |
| `docs-search` | | ✔ | ✔ | | |
| `docs-download` | | | | `download` | |
| `docs-login` | `docs-auth`: Keycloak (like LibreChat) | | | `login` | |
| `librechat` | | ✔ | | | |
| `onyx-api` | | | ✔ | | |
| `caddy` | | | | both | |
| `bifrost` | | | | | `docs` |

Admin interface (stack `admin`, only with `ADMIN_ENABLED=true`):

| Container | Egress | kira-adminweb-* | kira-admin-bifrostdb | kira-admin-mongo |
|---|:-:|:-:|:-:|:-:|
| `admin-web` | | `app` | ✔ | ✔ |
| `admin-login` | `admin-auth`: Keycloak (like LibreChat) | `login` | | |
| `caddy` | | both | | |
| `bifrost-db` | | | ✔ | |
| `librechat-mongodb` | | | | ✔ |

The two databases are the only exception to "databases only within their own stack": the admin interface reads them
with read-only accounts, each over a network that holds nothing else.

The Onyx containers only run when Onyx is enabled in the setup; otherwise `kira-onyx`, `kira-proxy-onyx` and `kira-llm-onyx` stay empty. The code
interpreter only runs with `CODE_INTERPRETER=true`; it has no internet and no LAN at all (`codeinterpreter_backend`
is internal) – the sandbox VMs only reach the egress gateway, and LibreChat only the API `codeapi:3112`.

## What goes out

| Egress network | Container | Destinations |
|---|---|---|
| `kira-edge` | Caddy | Let's Encrypt (not needed with `UPSTREAM_PROXY_CERTS=true`) |
| `kira-outbound` | LibreChat | Keycloak only (with Keycloak in the LAN nothing else) |
| `bifrost-outbound` | Bifrost | Anthropic, OpenAI, Azure OpenAI; with the privacy guard the four vLLM servers and with `DOCS_VISION_MODE=local` the image model in the LAN (exactly ip:port, `BIFROST_LAN_DST`) |
| `websearch-outbound` | SearXNG, Firecrawl, browser | search engines, web pages |
| `onyx-outbound` | Onyx API, indexing, models | SharePoint/Graph, Hugging Face, Keycloak (optional SSO) |
| `docs-outbound` | docs-sync | the NAS, exactly ip:445 (`DOCS_NAS_DST`) – nothing else |
| `docs-auth` | docs-login | Keycloak only (rules as for LibreChat) |
| `admin-auth` | admin-login | Keycloak only (rules as for LibreChat) |

Check on the server: `docker network inspect <network> -f '{{range .Containers}}{{.Name}} {{end}}'`.
