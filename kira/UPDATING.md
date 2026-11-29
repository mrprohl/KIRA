# Updating KIRA

What to check when a component gets a new version – LibreChat, Bifrost, Onyx, the code interpreter, the other images,
the AI models and the KIRA package itself. The versions are pinned in `/opt/<stack>/env/versions.env` (template
`versions.env.example` in every stack folder); the model names in `kira/models.env`.

## Every update, in this order

1. **Read the release notes** of every version between the old and the new one (links below) – look for database
   migrations, removed settings and breaking changes. Take one component at a time.
2. **Back up:** `bash /opt/kira/scripts/backup.sh` (Bifrost DB, MongoDB, RAG, Onyx DB, uploads, `/opt` with the
   secrets). Note the old tag.
3. **Change the tag** in `/opt/<stack>/env/versions.env`.
4. **Run** `bash /opt/kira/setup.sh` – it pulls the new tag and restarts what changed. New images for the *same* tag
   (e.g. `latest`): `bash /opt/kira/setup.sh --update`.
5. **Check:** `bash /opt/kira/scripts/self-test.sh --request`, then the checks of the component below, then
   `docker logs --since 10m <container>` for errors.
6. **Back out** if something is wrong: old tag in `versions.env`, `setup.sh` again. A version that migrated its
   database usually cannot go back without the backup – restore it ([README](README.md), "Restore" below the operation
   table).

## The KIRA package

- Extract the new package over `/opt` (`unzip -o kira-stack.zip -d /opt`), then `bash /opt/kira/setup.sh`. It adds
  variables that are new in `versions.env.example` to `env/versions.env` (set versions stay) and asks only new
  questions.
- Stays: every `env/` folder (secrets, `setup.env`, own model names in `env/models.env`), `kira/config/`,
  `kira/agents/groups.env`, `bifrost/config/bifrost.json`, Caddy site files edited by hand (`setup.sh` writes
  `<name>.new` next to them). Replaced: every file of the package, also `kira/models.env` and the agents of the
  package – own agents under own file names (e.g. `65-sales.env`) stay. Also replaced: the texts of the product
  page (`site/src`) – keep changed pages elsewhere and copy them back, then run `setup.sh`.
- **Agents per group, from this version on:** a user in several groups sees the agents of all of them (before: of one),
  and `GUARD_EXEMPT_GROUP` is a switch – agents with `GUARD_EXEMPT=true` are listed in the normal groups and checked
  for everyone who is not a member (before: visible to that one group only). An existing `groups.env` keeps working:
  a group that is both `GUARD_EXEMPT_GROUP` and listed with agents behaves as before. New: admins are checked too
  unless they are members, and both features need the Keycloak service account (`env/keycloak-sync.env`).
- Changes to the code of this repository: run the tests first ([tests/README.md](../tests/README.md); the CI runs them on
  every push).

## AI models

All model names that are not chosen per agent live in **`kira/models.env`**: the models of the providers (allowed
for the Bifrost keys), the small model for titles and summaries, the embedding model, the defaults offered in the
setup, the models of the Onyx key and of external services, the fallbacks between Claude and GPT and the prices for
LibreChat's records. Own values go to `env/models.env` (same names, only the changed lines – kept on updates).

New model generation, e.g. a new Claude:

1. `env/models.env`: the new name in `ANTHROPIC_MODELS` (keep the old one until no agent uses it), and – if it
   replaces one – in `SMALL_MODEL`, `DOCS_VISION_DEFAULT`, `GUARD_TEST_DEFAULT`, `DEFAULT_FALLBACKS`, `MODEL_PRICES`.
2. Agents: `MODEL=` in `kira/agents/<agent>.env`; model groups of own agents: `builder.<group>=` in
   `agents/groups.env`; values in `env/setup.env` that name a model (`DOCS_VISION_MODEL`, `GUARD_TEST_*_MODEL`,
   `MODEL_FALLBACKS`, `MODEL_REPLACEMENTS`).
3. `bash /opt/kira/setup.sh` – it adds new names to `bifrost.json` (provider keys and LibreChat's key) and regenerates
   the fallback rules and `librechat.yaml`. It never removes a name: old models stay allowed until they are removed
   in the Bifrost interface (Virtual Keys, Providers).
4. The keys of Onyx (`vk-onyx`) and of external services (`vk-<name>`) are created once – change their models in the
   Bifrost interface.
5. `EMBEDDING_MODEL` only with care: uploads indexed with the old model are no longer found – they have to be uploaded
   again.

## LibreChat (stack `kira`)

Versions: `LIBRECHAT_TAG`, `RAG_API_TAG` – [LibreChat releases](https://github.com/danny-avila/LibreChat/releases),
[RAG API](https://github.com/danny-avila/rag_api/releases).

- [ ] **Config version:** `CONFIG_VERSION` in `kira/scripts/librechat-config.py` – the `librechat.yaml` version of
      the release (changelog / `librechat.example.yaml` of that tag). Settings KIRA writes (interface, endpoints,
      modelSpecs, agents, mcpServers, webSearch, speech, memory, summarization) may be renamed.
- [ ] **Schema test:** `librechat-data-provider` in `tests/librechat/package.json` to the version of that release,
      then the setup profiles (`tests/setup/run-profiles.sh`) – they check every generated `librechat.yaml` against
      LibreChat's schema.
- [ ] **Agents per group and builder profiles:** `scripts/agent-groups.js` and `scripts/builder-sync.js` run inside
      the container with LibreChat's internal modules (`~/db`, `~/models`: roles, role configs, user configs,
      tombstones). They are not a public interface – after the update run `bash /opt/kira/scripts/agent-groups.sh`
      and log in as a user of two groups: after the next run of `builder-sync.py` the agents of both, no foreign
      endpoints, image agent present; as a member of `GUARD_EXEMPT_GROUP` the unchecked agent answers without a notice
      of the privacy guard. `tests/setup/groups_check.py` merges these profiles with LibreChat's own code
      (`@librechat/data-schemas`, version in `tests/librechat/package.json` – raise it with `LIBRECHAT_TAG`).
- [ ] **Style sheet:** with `UI_HIDE_EXTRAS=true` the "MCP servers" panel and the "Fork" button must still be
      hidden (selectors in `setup.sh`, README section "Own style sheet") – if not, they are only visible again.
- [ ] **MCP tools:** web search, intranet (Onyx) and documents (`dokumente_suchen`, `dokument_lesen`) work in a chat;
      `docker logs librechat 2>&1 | grep -i mcp`.
- [ ] **Login, upload and search:** Keycloak login, a file upload with a question about it (RAG API), a temporary
      chat, speech and images if switched on, the terms of use dialog if switched on.
- [ ] MongoDB (`MONGO_TAG`): a new major version only with `mongodump`/`mongorestore`. Meilisearch (`MEILI_TAG`): a new
      version needs a fresh index – delete its volume, LibreChat rebuilds it. pgvector: as in LibreChat's own package.

## Bifrost (stack `bifrost`)

Version: `BIFROST_TAG` – [changelog](https://docs.getbifrost.ai/changelogs). Bifrost migrates its database on start:
back up first, no way back without the backup.

- [ ] **Configuration:** `setup.sh` writes `bifrost/config/bifrost.json` (`source_of_truth: config.json`: providers,
      governance with budgets, virtual keys, routing rules, plugins). Check the changelog for renamed fields – the
      setup profiles show what is generated (`tests/out/bifrost-<profile>.json`).
- [ ] **Privacy guard:** with `PRIVACY_GUARD=true` `setup.sh` builds Bifrost with the plugin from the source of the new
      tag (`bifrost/plugins/privacy-guard/Dockerfile`, base images from Bifrost's own Dockerfile). The build runs the
      guard's tests and stops if the plugin interface changed (`kiraguard/main.go`) – then adapt the plugin, run
      `tests/guard/run.sh`. After the start: `self-test.sh --request` (the test IBAN must be answered locally).
- [ ] **Keys and budgets:** in the Bifrost interface all virtual keys, budgets and the fallback rules (`fb-…`) are
      there; an external service and Onyx can still call their models.
- [ ] Postgres (`POSTGRES_TAG`): a new major version only with `pg_dump`/`pg_restore`.

## Onyx (stack `onyx`, optional)

Version: `ONYX_TAG` – [releases](https://github.com/onyx-dot-app/onyx/releases). The helper images
(`ONYX_POSTGRES_TAG`, `OPENSEARCH_TAG`, `ONYX_REDIS_TAG`, `ONYX_NGINX_TAG`) follow Onyx's own
`deployment/docker_compose/docker-compose.yml` of the same tag.

- [ ] **Compose file:** compare `onyx/compose.yml` with Onyx's `docker-compose.yml` of the new tag – new or renamed
      services, environment variables, volumes, the model servers.
- [ ] **nginx:** `onyx/nginx/` holds copies of Onyx's templates (`app.conf.template`, `mcp*.conf.inc.template`,
      `run-nginx.sh`, licence in `onyx/nginx/LICENSE`) – diff them with the new tag and take over changes.
- [ ] **Document sync:** `docs/app/kiradocs` uses Onyx's API (`/onyx-api/ingestion`, `/manage/admin/document-set`,
      `/manage/admin/connector-with-mock-credential`). After the update: `docker logs --tail 50 docs-sync` without
      errors, an agent with documents finds a document and the link to the original opens.
- [ ] **Intranet agent:** a question to the intranet agent returns hits (Onyx MCP, `onyx-mcp`); Onyx's admin area
      opens (domain of the Onyx web interface) and the LLM provider "Bifrost" is still set up.
- [ ] OpenSearch or Postgres major versions: follow Onyx's upgrade notes – Onyx may re-index everything (hours).

## Code interpreter (stack `codeinterpreter`, optional)

Versions: `CODEAPI_VERSION` **and** `CODEAPI_COMMIT` – [releases](https://github.com/ClickHouse/code-interpreter/releases);
the commit of a tag: `git ls-remote https://github.com/ClickHouse/code-interpreter refs/tags/<tag>^{}`.

- [ ] **Override:** `codeinterpreter/compose.kira.yml` changes the project's own `docker-compose.yaml` (login with
      KIRA's tokens, own secrets, no ports, no internet, container names `codeapi-*`, limits). Compare service names
      and variables with the new release.
- [ ] **Rebuild:** `rm -rf /opt/codeinterpreter/src`, then `setup.sh` – it clones the tag, checks the commit and builds
      the images (30 minutes or more).
- [ ] **Check:** `self-test.sh` (section "Code interpreter"), then in a chat with the code agent: a chart and a Word
      file with preview and download. `setup.sh` runs `lifecycle.js` (expiry of stored files) in the container
      `codeapi-files` – no warning about it in its output.

## Admin interface (stack `admin`, optional)

Versions: `OAUTH2_PROXY_TAG`, `PYTHON_IMAGE`; Python packages pinned in `admin/app/requirements.txt`. The interface
reads the databases of Bifrost and LibreChat directly – their updates matter more than its own.

- [ ] **After a Bifrost update:** pages Costs and Requests show current numbers. The interface asks the database which
      columns the log table has and leaves out missing ones (`admin/app/kiraadmin/sources.py`); a renamed column shows
      as "–" or empty tokens – adapt the query, `tests/run-checks.sh admin` (with `ADMIN_TEST_PG_DSN`).
- [ ] **After a LibreChat update:** pages Usage and Chats – people, conversations per agent (field `spec` of the
      conversations), messages (fields `text` / `content`). Open one conversation after an unlock.
- [ ] **A new or changed question in `setup.sh`:** add it to `admin/app/kiraadmin/settings.json` (form, section,
      switch it depends on) – otherwise the settings page does not show it and the installation in the browser stops
      at that question. The setup profiles run the installation in the browser from start to end (`--web`).
- [ ] **After a change of the privacy guard's log line** (`guard.go`): `scripts/admin-collect.sh` parses it; the setup
      profiles test it with sample lines (`tests/setup/stub/docker`).

## Other components

| Component | Version | Check after the update |
|---|---|---|
| Caddy | `CADDY_TAG` (`2-alpine` = newest Caddy 2) | `docker exec caddy caddy validate --config /etc/caddy/Caddyfile`; all domains answer, certificates renew |
| SearXNG, Firecrawl | `SEARXNG_TAG`, `FIRECRAWL_TAG`, `FIRECRAWL_PLAYWRIGHT_TAG`, `FIRECRAWL_NUQ_TAG` | a web search in the chat with sources; `docker logs firecrawl` |
| Documents | `OAUTH2_PROXY_TAG`, `PYTHON_IMAGE`; Python packages pinned in `docs/app/requirements.txt` | `tests/run-checks.sh docs` before; after: login to a download, a scan is read |
| vLLM (GPU servers) | `VLLM_TAG` per instance (`vllm/*.env`), the models (`MODEL=`) | `self-test.sh` section privacy guard; the served names (`kira-privacy`, `kira-safety`, `kira-answer`, `kira-embedding`, `kira-vision`) stay |
| Bifrost Postgres, MongoDB, Meilisearch | see the stacks above | major versions only with dump and restore |
| Code of this repository | Go (base image of the Bifrost build), Node in LibreChat's image | the CI (`.github/workflows/ci.yml`) |

Images that only exist as `latest` (Firecrawl's helpers, MinIO) change only with `setup.sh --update`; pin them by
digest (`image@sha256:…`) if they must not change unnoticed.
