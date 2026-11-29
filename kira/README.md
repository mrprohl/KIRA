<img src="agents/10-kira.svg" alt="KIRA logo" width="72">

# KIRA – AI assistant (proof of concept)

As of 27.11.2026 · package `kira-stack.zip`, extracted to `/opt`. Chat interface **LibreChat** with fixed agents,
models via the gateway **Bifrost**, web search via **SearXNG + Firecrawl**, intranet search (optional) via **Onyx**,
code and documents (optional) via the **code interpreter** in a KVM sandbox, documents per agent from a NAS (optional,
stack **docs**). Login via Keycloak SSO only (forwarding to Microsoft 365).
Step-by-step installation: `INSTALL.md`.

## Architecture

```mermaid
flowchart LR
  U([Browser / PWA]) -->|HTTPS| C
  EXT([External applications]) -->|HTTPS, allowed IPs only| C

  subgraph caddy["/opt/caddy"]
    C[Caddy<br/>TLS, reverse proxy]
  end

  subgraph kira["/opt/kira"]
    LC[LibreChat<br/>web interface, agents]
    MO[(MongoDB)]
    ME[Meilisearch<br/>chat search]
    RAG[RAG API<br/>documents]
    VDB[(pgvector)]
  end

  subgraph bifrost["/opt/bifrost"]
    BF[Bifrost<br/>LLM gateway]
    BDB[(PostgreSQL)]
  end

  subgraph websearch["/opt/websearch"]
    SX[SearXNG<br/>result list]
    FC[Firecrawl<br/>reads pages]
  end

  subgraph onyx["/opt/onyx (optional)"]
    OX[Onyx<br/>intranet index, MCP]
  end

  subgraph codei["/opt/codeinterpreter (optional)"]
    CI[Code interpreter<br/>KVM sandbox: Python,<br/>Word, Excel, PowerPoint, PDF]
  end

  subgraph docs["/opt/docs (optional)"]
    DS[docs-sync<br/>NAS → Onyx, image model, templates]
    DQ[docs-search<br/>search per agent]
    DD[docs-login + docs-download<br/>original files]
  end

  C --> LC
  C -->|LLM API, admin UI| BF
  C -->|admin UI| OX
  LC --> MO & ME & RAG
  RAG --> VDB
  LC -->|chat, images, speech| BF
  RAG -->|embeddings| BF
  LC -->|web search| SX & FC
  LC -->|MCP: agent Intranet| OX
  OX -->|LLM| BF
  LC -->|run code, files back into the chat| CI
  LC -->|MCP: documents of the agent| DQ
  DQ & DS --> OX
  DS -->|image model, cloud or local| BF
  C -->|/dokumente/| DD
  DS ==>|SMB, only the NAS| NAS([NAS: one folder per agent])
  BF --> BDB
  LC -.->|OIDC| KC([Keycloak → Microsoft 365])
  BF ==>|internet| AI([Anthropic, OpenAI, Azure OpenAI])
  BF -.->|privacy guard, local image model| VL([vLLM servers in the LAN, optional])
  SX & FC ==>|internet| WEB([search engines, web pages])
  OX ==>|internet| SP([SharePoint / Graph])
```

Large version as an image: [docs/architecture.png](docs/architecture.png).

## Modules

| Stack | Service | Task | Why it is included |
|---|---|---|---|
| caddy | Caddy | certificates (Let's Encrypt, or internal ones behind an upstream proxy that holds the certificates), HTTPS, forwarding to the services | the only way in from outside; services publish no ports |
| bifrost | Bifrost | one OpenAI-compatible interface for Claude, OpenAI and Azure OpenAI: virtual key per service, budgets, rate limits, fallback, replacement models for a missing provider, logs | provider keys stay in one place; costs per service (and optionally per user) are visible |
| | PostgreSQL | configuration and logs of Bifrost | |
| kira | LibreChat | KIRA web interface, SSO, agents, file upload, speech, images | ChatGPT-like, MIT licence, agents fixed by configuration |
| | MongoDB | users, chats, agents | LibreChat's database |
| | Meilisearch | search in the user's own chats (search bar) | without it chat search does not work |
| | RAG API + pgvector | splits uploaded documents, embeddings via Bifrost, search for the agents | "ask your document" |
| websearch | SearXNG | meta search (Google, Bing, Brave, Startpage, Mojeek) without account or API costs | returns the result list |
| | Firecrawl (+ Playwright, Redis, RabbitMQ, Postgres) | fetches the result pages and turns them into readable text | the model itself cannot access the internet via the API |
| onyx | Onyx Community Edition | indexes SharePoint (documents, notes …), provides the search via MCP | intranet knowledge without uploading per agent; needs 12–16 GB RAM |
| docs | docs-sync, docs-search, docs-download, docs-login (oauth2-proxy) | one folder per agent on the NAS → Onyx (text, image model for scans and handwriting – cloud or local); search only in the agent's own folder; templates as skill; links to the originals behind login | documents per agent with sources and rights like the agents – [docs/README.md](../docs/README.md) |
| admin | admin-web, admin-login (oauth2-proxy) | admin interface: system state, costs, usage, findings, chats behind an unlock with a reason, audit log – read-only accounts in both databases, no Docker access | one place to see what KIRA does and costs; optional |
| codeinterpreter | code interpreter ([ClickHouse/code-interpreter](https://github.com/ClickHouse/code-interpreter), Apache 2.0): API, worker, KVM sandbox, file server, Redis, MinIO | runs Python written by the model in a small VM per run: analyses, charts and documents (Word, Excel, PowerPoint, PDF, CSV) | files appear directly in the chat with preview and download; built from source, needs `/dev/kvm` – [codeinterpreter/README.md](../codeinterpreter/README.md) |

## Connections and networks

Diagram and container × network table: [NETWORK.md](NETWORK.md).

All networks have fixed subnets. "internal" = without internet access. Networks with internet are separated from
LAN and host by the **LAN block** (`scripts/egress-firewall.sh`, switch `LAN_BLOCK`) – the only exceptions are Keycloak on port 443 (only for LibreChat, Onyx and the login service of the documents) and the NAS on port 445 (only for `docs-sync`).
With Keycloak in the LAN (`KEYCLOAK_INTERNAL_IP`) LibreChat gets no internet at all, only Keycloak:443 and DNS.

| Network | Subnet | Who | Purpose |
|---|---|---|---|
| `kira-proxy-librechat`, `-bifrost`, `-onyx` | 172.30.20.0/24 (Caddy .2), 172.30.34.0/24, 172.30.35.0/24, internal | Caddy and one service each: LibreChat, Bifrost, Onyx nginx | Caddy → services (the services do not see each other) |
| `kira-llm-librechat`, `-rag`, `-onyx`, `-docs` | 172.30.21.0/24, 172.30.36.0/24, 172.30.37.0/24, 172.30.38.0/24, internal | Bifrost and one client each: LibreChat, RAG API, Onyx, docs-sync | models/embeddings via Bifrost (the clients do not see each other) |
| `kira-search` | 172.30.22.0/24, internal | LibreChat, SearXNG, Firecrawl | web search |
| `kira-onyx` | 172.30.23.0/24, internal | LibreChat, Onyx MCP | agent "Intranet" |
| `kira-code` | 172.30.29.0/24, internal | LibreChat, code interpreter API (`codeapi`) | run code |
| `kira-docs` | 172.30.31.0/24, internal | LibreChat, docs-search | document search per agent |
| `kira-docs-onyx` | 172.30.33.0/24, internal | docs-sync, docs-search, Onyx API | documents into Onyx, search in Onyx |
| `kira-docsweb-login`, `-download` | 172.30.32.0/24, 172.30.39.0/24, internal | Caddy and docs-login / docs-download | login and download of the original files |
| `kira-adminweb-login`, `-app` | 172.30.42.0/24, 172.30.43.0/24, internal | Caddy and admin-login / admin-web | login and pages of the admin interface |
| `kira-admin-bifrostdb`, `-mongo` | 172.30.40.0/24, 172.30.41.0/24, internal | admin-web and bifrost-db / librechat-mongodb | the admin interface reads both databases (read-only accounts) |
| `*_backend` | 172.30.24–27.0/24, internal | each stack's databases | databases only within their own stack |
| `codeinterpreter_backend` | 172.30.30.0/24, internal | all code interpreter services | sandbox ↔ egress gateway, file server, Redis, MinIO – no internet |
| `kira-edge` | 172.31.60.0/24 | Caddy | certificates |
| `bifrost-outbound` | 172.31.61.0/24 | Bifrost | Anthropic, OpenAI, Azure OpenAI; vLLM servers in the LAN (exactly ip:port) |
| `kira-outbound` | 172.31.62.0/24 | LibreChat | Keycloak (OIDC) – with Keycloak in the LAN (`KEYCLOAK_INTERNAL_IP` or a private DNS answer) nothing else (no internet) |
| `websearch-outbound` | 172.31.63.0/24 | SearXNG, Firecrawl, its browser (Playwright) | search engines, web pages |
| `onyx-outbound` | 172.31.64.0/24 | Onyx | SharePoint, Hugging Face (models on first start) |
| `docs-outbound` | 172.31.65.0/24 | docs-sync | only the NAS (ip:445) – no internet |
| `docs-auth` | 172.31.66.0/24 | docs-login | Keycloak (rules as for LibreChat) |

MongoDB, Meilisearch, pgvector, the RAG API and all databases have no internet access.

## System requirements

### KIRA server

The base is always installed; each optional module adds to it. The values are guide values for a few dozen users,
derived from the memory limits of the containers (Onyx has none – its value is an estimate) and the module guides –
`setup.sh` warns when the host has less RAM than the switched-on modules need. Check them in operation
(`docker stats`, `df -h`).

| Module | vCPU | RAM | Disk | Further requirements |
|---|---|---|---|---|
| **Base** (LibreChat, Bifrost, web search, Caddy) – always | 4 | 8 GB | 60 GB | Ubuntu Server (24.04 LTS recommended), Docker with Compose ≥ 2.20, `python3`, `curl`, `openssl`; ports 80 and 443 free; as a VM CPU type `host` (AVX for MongoDB); Keycloak realm with a client for KIRA; API key for at least one provider (Anthropic, OpenAI, Azure OpenAI) |
| Onyx (intranet search, `ONYX_ENABLED`) | + 4 | + 16 GB | + 90 GB | `vm.max_map_count=262144` (OpenSearch); SharePoint app registration for the connector |
| Documents per agent (`DOCS_ENABLED`) | – | + 1 GB (sync up to 2 GB) | about 1 GB per agent (copy) + index in Onyx | **needs Onyx**; NAS share with SMB 2/3 and a read-only account, port 445 from the KIRA server; Keycloak client `kira-docs`; for scans, photos and handwriting an image model: cloud (budget) or local (vLLM server `kira-vision`, GPU server below) |
| Admin interface (`ADMIN_ENABLED`) | – | + 0.5 GB | small (audit log, guard decisions) | own domain; Keycloak client `kira-admin` |
| Code interpreter (`CODE_INTERPRETER`) | – (more parallel runs need more cores) | + 2 GB per parallel run + 2 GB (default 4 runs → + 10 GB) | + 30 GB | hardware virtualisation `/dev/kvm` (bare metal or a VM with nested virtualisation, **not** an LXC container), Compose ≥ 2.24, `git`, internet for the build (GitHub, Docker Hub, package mirrors) |
| Templates (`TEMPLATES=true` on an agent) | – | – | – | documents per agent **and** code interpreter |
| Images, speech (`IMAGE_GENERATION`, `SPEECH`) | – | – | – | only provider costs (image and speech models at OpenAI or Azure OpenAI) |
| Privacy guard (`PRIVACY_GUARD`) | – | – | a few GB for the Bifrost image built on the server | GPU servers in the LAN (below) – or the test mode with cloud models, then no GPU; internet for the image build (GitHub, Go modules, Docker Hub) |
| Agents per group (`AGENT_GROUPS`) | – | – | – | Keycloak groups and the mapper `groups` |
| Monitoring (`UPTIME_KUMA`), Slack | – | – | – | an existing Uptime Kuma instance (push monitors) or a Slack incoming webhook – both optional |

Examples: base only 4 vCPU, 8 GB RAM, 60 GB; with Onyx and documents 8 vCPU, 25 GB RAM, 150 GB + 1 GB per agent;
everything (Onyx, documents, code interpreter with 4 runs) 8 vCPU, 35 GB RAM, 180 GB + 1 GB per agent. Backups
(`/var/backups/kira`, 14 days) need extra disk on top – depending on uploads and the Onyx database.

### GPU servers (only privacy guard or local image model)

Separate servers in the LAN, never the KIRA server – each with an NVIDIA driver, the NVIDIA Container Toolkit and Docker
with Compose ≥ 2.20 ([vllm/README.md](../vllm/README.md)). GPU memory per instance (weights plus room for the cache):

| Instance | Model (proposal) | GPU memory |
|---|---|---|
| `kira-privacy` | `Qwen/Qwen3.5-35B-A3B` | BF16 (weights about 70 GB): one GPU with 80 GB alone; FP8 variant (about 35 GB): from 48 GB |
| `kira-safety` | `Qwen/Qwen3Guard-Gen-8B` | weights about 16 GB: from 24 GB |
| `kira-embedding` | `Qwen/Qwen3-Embedding-0.6B` (better search: `-8B`) | 0.6B (about 1.2 GB): from 8 GB; 8B (about 16 GB): from 24 GB |
| `kira-answer` | `Qwen/Qwen3.8-Flash-Next-FP8` | weights about 173 GiB: several GPUs with tensor parallelism (e.g. 4 × 80 GB); fallback `Qwen/Qwen3.8-27B` with fewer GPUs |
| `kira-vision` (documents, `DOCS_VISION_MODE=local`, optional) | a vision model, e.g. from the Qwen-VL series | depends on the model; can share a GPU with another instance |

The privacy guard needs the first four; without them use the test mode (`GUARD_TEST=true`, PRIVACY-GUARD.md).

## Installation

Requirements: section "System requirements". The certificates live in the volume `caddy_data` and survive a reinstall.

```bash
unzip -o kira-stack.zip -d /opt          # creates /opt/caddy, bifrost, kira, websearch, onyx, codeinterpreter, docs – on the server
# optional: take over the Keycloak client (setup.sh then does not ask for it)
umask 077; scp root@<keycloak-host>:/opt/keycloak/env/kira-client-kira.env /opt/kira/env/keycloak-client.env
bash /opt/kira/setup.sh                  # asks everything, sets permissions, starts on request and tests
```

`setup.sh` creates the secrets, generates the configurations, the Docker networks, the LAN block (systemd) and
`/etc/cron.d/kira` (monitoring, backup, cost report). Running it again is safe – it pulls images only when they are
missing (a new tag in `env/versions.env`); `bash /opt/kira/setup.sh --update` also pulls newer images for the same tags.
Start order: bifrost → websearch → codeinterpreter → onyx → docs → kira → caddy (LibreChat connects the MCP servers of
Onyx and the document search when it starts) – via CLI from `setup.sh` or in Portainer
(paste `/opt/<stack>/docker-compose.yml` for each stack, no environment variables). The code interpreter and the
document services are built on the server and are only started by `setup.sh` (or `codeinterpreter/codeapi.sh`,
`docker compose -f /opt/docs/docker-compose.yml`), not in Portainer.

**Keycloak** (client `kira`): valid redirect URI `https://<kira-domain>/oauth/openid/callback`, post-logout redirect
`https://<kira-domain>/login`; PKCE S256; mapper "User Client Role" with claim name `roles` in the **ID token**.
Role `user` = access, `admin` = admin in KIRA. Then open `https://<kira-domain>`.

Check: `/opt/kira/scripts/self-test.sh` (additionally `--request` for a real mini request to Claude).

## Switches (`/opt/kira/env/setup.env`)

To change: edit the value (`true`/`false`), then `bash /opt/kira/setup.sh` – it regenerates everything derived and
restarts the affected services.

| Switch | Effect |
|---|---|
| `KIRA_LANGUAGE` | `de` (default) or `en` – one language for everything KIRA itself writes: welcome text, footer, preset interface language, terms template, agent titles/descriptions/instructions (`TITLE_EN`, `DESCRIPTION_EN`, `NN-name.en.md`, otherwise the German ones), the instructions added to the agents (code, documents, templates), the privacy guard's notices, the document search and transcription, and the reports and Slack messages. LibreChat's own interface follows each user's language setting. Already created files (`config/terms-of-use.md`, own texts) are not replaced |
| `ONYX_ENABLED` | Onyx and agent "Intranet" on/off |
| `ONYX_ALLOWED_IPS` | IPs that may open the Onyx web interface (admins) – `sites/onyx.caddy` follows it on every run (section "Caddy site files") |
| `SEND_USER_HEADERS` | LibreChat sends the user's e-mail, name and ID to Bifrost → costs per user in the Bifrost logs and the monthly report. **Only with the users' knowledge.** |
| `LOG_CHAT_CONTENT` | Bifrost stores questions and answers (as long as `BIFROST_LOG_RETENTION`). **Only with the users' knowledge.** Both `false` = usage per service only. |
| `IMAGE_GENERATION`, `IMAGE_MODEL` | image generation (image agent); `IMAGE_MODEL` = `openai/<model>` (e.g. `openai/gpt-image-2`; without prefix also OpenAI) or `azure/<deployment name>` for Azure OpenAI (e.g. `azure/gpt-image-2`; asks for the Azure endpoint, the deployment is added to the Azure models automatically) |
| `ICON_MODEL` | not asked. Model that draws the icon of an own agent from its title in the admin interface (`provider/model`; empty = `ICON_MODEL_DEFAULT` in `models.env`) |
| `SPEECH`, `STT_MODEL`, `TTS_MODEL`, `TTS_VOICE` | speech input/output via Bifrost (`TTS_MODEL` empty = input only). Preset for all users: engine "External", German, transcribe automatically (sensitivity −65 dB) and send after 3 s, voice `TTS_VOICE` (default `fable`), read aloud only on click. Users' own changes are kept |
| `LOGIN_DURATION` | how long a login stays active, `8h` to `365d` (default `30d`); counted from login, then SSO again (usually without input) |
| `MESSAGE_LIMIT` | at most this many messages per user and minute (empty = 20, `0` = no limit); above it users get a notice, no ban |
| `TERMS_ENABLED` | accept the terms of use at first login; text in `config/terms-of-use.md` (created from the template the first time – only the contact line needs to be filled in). First line `# …` = heading. Placeholders are filled from `setup.env` on every run: `{{CHAT_RETENTION}}`, `{{TEMP_CHAT_RETENTION}}`, `{{LOG_RETENTION}}`, `{{USER_IN_LOGS}}`, `{{LOG_CONTENT}}`, `{{MESSAGE_LIMIT}}` – so the text always matches the settings. Users who decline are logged out |
| `PRIVACY_URL`, `HELP_URL` | link to the privacy policy (bottom of the start page) and help page in the user menu; empty = no link |
| `UI_HIDE_EXTRAS` | hides expert elements for everyone: the side panel "MCP servers" (only a list of the document search servers – the permission behind it is needed, so it cannot be switched off) and the "Fork" button under answers. Done with an own style sheet (section "Branding") |
| `CHAT_RETENTION` | delete all chats including files automatically, `1d` to `365d` **from the start of the chat** (empty = never). Applies to chats created or continued after switching it on |
| `TEMP_CHAT_RETENTION` | delete temporary chats after `1h` to `365d` (empty = 24h) |
| `CONTEXT_USAGE` | "context window" panel (token usage and the "compress context" button) for all users; default off |
| `COMPACT_AT` | context limit per chat in tokens (empty = 100000, `0` = model limit, about 900000): above it Claude Haiku summarises the older parts, the last 2 turns stay verbatim. Lowers the cost of long chats; details from far above are only kept in summary afterwards. Does not apply to the image agent (separate stored agent) |
| `AGENT_GROUPS` | agents per Keycloak group (section "Agents per Keycloak group") |
| `BIFROST_LOG_RETENTION` | retention of the Bifrost logs in days, e.g. `90d` (1d to 3650d; empty = 90d) |
| `UPLOAD_MAX_MB`, `UPLOAD_MAX_FILES` | largest file 1–50 MB (empty = 20), files per message 1–50 (empty = 10) |
| `UPLOAD_OFFICE_ONLY` | only PDF, Word/Excel/PowerPoint, OpenDocument, RTF, text (incl. CSV, Markdown, code) and images; no ZIP, audio, video or program files |
| `LAN_BLOCK` | LAN block for all containers with internet access |
| `KIRA_ALLOWED_IPS` | optional, not asked: KIRA only from these IPs or networks (space-separated; empty = everyone) – also covers the downloads of the documents |
| `KIRA_TIMEZONE` | time zone of the containers (logs, budgets per day, deletion times) – taken from the host on the first run, not asked |
| `SLACK` | optional messages to Slack (incoming webhook, asked by `setup.sh`, stored in `env/monitoring.env`): budget warnings, failed backups, container problems without Uptime Kuma, monthly cost report, errors of the builder sync and – with `GUARD_SLACK` – the weekly counts of the privacy guard. `false`: no webhook, the messages only go to syslog |
| `UPTIME_KUMA` | optional monitoring with Uptime Kuma: push monitors "KIRA Container" (every 5 min) and "KIRA Backup"; the push URLs are in `env/monitoring.env`. `false`: container problems go to Slack when they start, change or end, failed backups always go to Slack; without Slack only to syslog (`journalctl -t kira-monitor`, `-t kira-backup`) |
| `UPSTREAM_PROXY_IP` | upstream reverse proxy: Caddy only trusts it for the client IP, certificates via HTTP-01 only |
| `UPSTREAM_PROXY_CERTS` | `true` = the upstream proxy gets the certificates (Let's Encrypt there); Caddy uses an internal certificate (`local_certs`), needs no Let's Encrypt and no port 80 from the internet – the proxy connects with HTTPS; to check Caddy's certificate there, trust Caddy's root (`docker exec caddy cat /data/caddy/pki/authorities/local/root.crt`, nginx: `proxy_ssl_verify on; proxy_ssl_trusted_certificate …`) |
| `ACME_EMAIL` | e-mail address for Let's Encrypt (notices about certificates that could not be renewed); asked unless the upstream proxy gets the certificates |
| `KEYCLOAK_INTERNAL_IP` | Keycloak directly in the LAN (extra_hosts + exception in the LAN block); LibreChat then gets no internet, only Keycloak:443 and DNS |
| `LLM_API_DOMAIN`, `BIFROST_UI_DOMAIN` (+ `…_ALLOWED_IPS`) | LLM API for external applications and Bifrost web interface from outside; empty `LLM_API_DOMAIN` = the LLM API is switched off (`sites/llm.caddy` removed) |
| `AGENT_BUILDER` | only switch via `scripts/agent-builder.sh on|off` |
| `CODE_INTERPRETER`, `CODE_PARALLEL` | code interpreter (stack codeinterpreter, needs `/dev/kvm`): analyses, charts and documents in the chat; `CODE_PARALLEL` = runs at the same time (1–16, default 4) – section "Code interpreter" |
| `AZURE_ENDPOINT`, `AZURE_DEPLOYMENTS`, `MODEL_REPLACEMENTS` | Azure OpenAI as third provider; replacement models for the models of a missing provider (Bifrost routing) – section "Model providers and replacement models" |
| `SITE_ENABLED`, `SITE_*` | optional product page on an own domain: static files served by Caddy, "Log in" leads to KIRA; `SITE_DOMAIN` (must differ from `KIRA_DOMAIN`), `SITE_IMPRINT_URL`, `SITE_PRIVACY_URL` ([site/README.md](../site/README.md)) |
| `ADMIN_ENABLED`, `ADMIN_*` | optional admin interface on an own domain: system state, costs, usage, findings of the privacy guard, chats (plain text only after an unlock with a reason) and an audit log; login via Keycloak (client `kira-admin`) – [admin/README.md](../admin/README.md) |
| `DOCS_ENABLED`, `DOCS_*` | documents per agent from the NAS (needs Onyx): NAS address, share, account, excluded folders, image model and its budget, download log – [docs/README.md](../docs/README.md) |
| `PRIVACY_GUARD`, `GUARD_*` | privacy guard with own LLMs on vLLM servers: personal/secret data and sensitive safety findings answered locally, harmful requests refused (strictness 1–10 each, `GUARD_PRIVACY_LEVEL`, `GUARD_SAFETY_LEVEL`); without GPU servers a test mode – checks by Claude, OpenAI or Azure OpenAI, answers like live operation with the agent model instead of the local one (`GUARD_TEST`) – [PRIVACY-GUARD.md](PRIVACY-GUARD.md). `false` = as without it |

## Agents

The agents live in `/opt/kira/agents/` – per agent one `.env` (settings) and one `.md` (instruction).
Field description in `agents/README.md`. Users only see these agents, no raw models, no parameters.
Titles, descriptions and instructions are German; with `KIRA_LANGUAGE=en` the English variants are used (`TITLE_EN`,
`DESCRIPTION_EN`, `NN-name.en.md`) where they exist.

| Agent (`NAME`) | Title (as shipped, German; `KIRA_LANGUAGE=en`: `TITLE_EN`) | Model | Web search | Files | Intranet | Images | Code | Documents |
|---|---|---|---|---|---|---|---|---|
| `kira` (default) | KIRA | Claude Sonnet 5.5 | yes | yes | – | – | yes¹ | – |
| `code` | Code | Claude Opus 5.5 | yes | yes | – | – | yes¹ | – |
| `intranet` | Intranet | GPT-6.1 Terra | – | – | yes (Onyx)³ | – | – | yes² |
| `images` | as `TITLE` in `40-images.env` (Bilder / Images) | Claude Haiku 5.5 (prompt), image: `IMAGE_MODEL` | – | yes | – | yes | – | – |
| `writing` | Textwerkstatt / Writing | Claude Sonnet 5.5 | – | yes | – | – | yes¹ | yes², templates |
| `minutes` | Protokoll / Minutes | Claude Sonnet 5.5 | – | yes | – | – | yes¹ | – |
| `security` ⁴ | Security | Claude Opus 5.5 | yes | yes | – | – | yes¹ | – |

¹ only with `CODE_INTERPRETER=true` – runs Python and writes documents (section "Code interpreter").
² only with `DOCS_ENABLED=true` – searches its own NAS folder (`DOCS`), templates from `_vorlagen` (German for "templates", `TEMPLATES`) –
[docs/README.md](../docs/README.md). ³ with `DOCS_ENABLED=true` replaced by the agent's own folder.
⁴ IT security (logs, alerts, phishing, hardening, incidents) with `GUARD_EXEMPT=true`: needs `AGENT_GROUPS=true` and
appears for the groups that list it in `agents/groups.env`, otherwise hidden. Checked by the privacy guard like every
agent – except for the members of `GUARD_EXEMPT_GROUP` ([PRIVACY-GUARD.md](PRIVACY-GUARD.md), section "Agents without
the privacy check").

Titles of chats and summaries of long chats: Claude Haiku 5.5. Opus ignores `TEMPERATURE` (Bifrost drops it).

### Image agent

In LibreChat the image tool only exists for agents from the database, not for agents from the configuration.
Create the image agent once:

1. `/opt/kira/scripts/agent-builder.sh on` (temporarily allows creating/sharing and shows the endpoint selection)
2. As admin in KIRA: side panel **Agent Builder** (German interface: "Agenten erstellen") → new agent: name and description as
   `TITLE`/`DESCRIPTION` in `agents/40-images.env`, endpoint **Bild-Agent**, model `SMALL_MODEL` from
   `models.env` (default `anthropic/claude-haiku-5-5`; the image comes from `IMAGE_MODEL`),
   copy the instruction from `agents/40-images.md`, add the tool **"OpenAI Image Tools"**, upload
   `agents/40-images.png` as the avatar (click the round picture at the top) – so the start page shows the same
   icon as the other agents – and enter `KIRA` at "Ansprechpartner-Kontakt" (otherwise your name appears there), save.
3. Share → **with everyone** (role "Viewer"). Copy the agent ID (`agent_…`).
4. Enter it at `AGENT_ID=` in `agents/40-images.env`, then `/opt/kira/scripts/agent-builder.sh off`.

The image agent runs on its own endpoint **"Bild-Agent"** (same Bifrost key, only Haiku), so that the provider limits
of the model groups (see "Own agents") do not block it. `agent-groups.sh` (called by `setup.sh` and
`agent-builder.sh`) moves an image agent that was saved with another endpoint there automatically.
If the image tool is removed from the image agent by mistake, `agent-groups.sh` adds it again.

### Agents per Keycloak group

Switch `AGENT_GROUPS=true`, mapping in `agents/groups.env` (from the template `groups.env.example`, not overwritten
by new packages). One line per group `<Keycloak group>=<agents>`; `ADMIN_GROUP=` names the admins' group
(sees all agents).

**No group, no agent:** only users with one of the listed groups or the admin group in the `groups` claim can log in
(`OPENID_REQUIRED_ROLE`). **Admins are then the members of `ADMIN_GROUP`** (`OPENID_ADMIN_ROLE` switches from the
client role `admin` to the group) – put every admin into `kira-admins` before switching on, otherwise they lose admin
rights at their next login. Users who are logged in and lose their group see no agent after their next login
(role `USER` without endpoint). New accounts land in `kira-users-default` automatically via Keycloak's default group.

How it works: `setup.sh` calls `scripts/agent-groups.sh`. It creates one LibreChat role per group with the same name
(permissions like normal users; code execution only if one of its agents has `CODE=true`) and its own agent list,
and switches on the role sync: LibreChat reads the `groups`
claim from the ID token at login. The mapping applies from the next login; users who are already logged in have to
log out and in once (until then they see no agent).

**Several groups per user:** a user sees the agents of all their groups. LibreChat itself gives a user one role (one
group: the first with code execution, then the one with the most agents; tie: order in the file). Everything beyond
that comes from `scripts/builder-sync.py`: every 5 minutes it reads the members of the groups from Keycloak and gives
users whose role does not show everything a profile with their own agent list. So a new membership takes effect up
to 5 minutes after the change in Keycloak or after the first login – until then the user sees the agents of that one
group. This needs the Keycloak service account (`env/keycloak-sync.env`, section "Own agents"); without it one group
per user stays. Running code is a permission of the role: a user gets it if one of their groups has an agent with
`CODE=true`.

Once in Keycloak (realm `kira`):
1. Create the groups (e.g. `kira-users-default`, `kira-users-all`); put each user in at least one.
2. *Clients* → `kira` → *Client scopes* → `kira-dedicated` → *Add mapper* → *By configuration* →
   **Group Membership**: name and *Token Claim Name* `groups`, **Full group path off**, *Add to ID token* on.
3. **Default group:** *Realm settings* → *User registration* → *Default groups* → `kira-users-default`. New accounts (also on
   first login via Microsoft 365) land in `kira-users-default` automatically; assign existing accounts without a group once by
   hand (default groups do not apply retroactively).
4. Check: *Client scopes* → *Evaluate* → test user → *Generated ID token*: `"groups": ["kira-users-default"]`.

**Agents without the privacy check** (`GUARD_EXEMPT=true` in the agent file, only with the privacy guard): such an agent
is listed in the groups like any other and is checked for everyone – except for the members of
`GUARD_EXEMPT_GROUP=` in `groups.env` (e.g. `kira-wo-guard`). That group is a switch, not a list of agents: it needs no
line of its own, and everyone else does not even get the unchecked endpoints. Details:
[PRIVACY-GUARD.md](PRIVACY-GUARD.md), section "Agents without the privacy check".

To change: edit `agents/groups.env`, `bash /opt/kira/setup.sh` (or just `scripts/agent-groups.sh`); the script
deletes removed groups in LibreChat. To switch off: `AGENT_GROUPS=false`, `setup.sh` – login via the roles
`user`/`admin` applies again (admins via the client role `admin`) and everyone sees all agents.

### Own agents (builder and model groups)

Optional, only with `AGENT_GROUPS=true`. Three kinds of Keycloak groups, each with one job:

| Group | Says | Example |
|---|---|---|
| agent group | which fixed agents someone sees | `kira-users-default` |
| `BUILDER_GROUP` | whether someone may build own agents (yes/no) | `kira-builder` |
| model group | which models they may use for that | `kira-model-default` |

![KIRA groups](docs/groups.svg)

Builder = member of `BUILDER_GROUP` **and** of at least one model group. One of the two alone gives no agent builder:
`kira-builder` says *whether*, the model groups say *with what*. Several model groups add up. Admins need neither.
The agent group is independent of this – it only decides which fixed agents appear, and the fixed agents keep their
models (e.g. "Code" stays on Opus, even if the builder may only use Sonnet).

Examples (groups as in `agents/groups.env.example`):

| User | Keycloak groups | Fixed agents | Agent builder | Models in the builder |
|---|---|---|---|---|
| Anna | `kira-users-default` | default agents | no | – |
| Ben | `kira-users-all`, `kira-builder`, `kira-model-default` | all agents | yes | Haiku, Luna, Terra |
| Clara | `kira-users-default`, `kira-builder`, `kira-model-default`, `kira-model-plus` | default agents | yes | Haiku, Sonnet, Luna, Terra, Sol |
| David | `kira-users-default`, `kira-model-premium` | default agents | no – `kira-builder` missing | – |
| Eva | `kira-users-default`, `kira-builder` | default agents | no – model group missing (the sync reports it) | – |
| Admin | `kira-admins` | all | yes | all, with all parameters |

```
# agents/groups.env
BUILDER_GROUP=kira-builder
builder.kira-model-default=anthropic/claude-haiku-5-5,openai/gpt-6-luna,openai/gpt-6.1-terra
builder.kira-model-plus=anthropic/claude-sonnet-5-5,openai/gpt-6.1-sol
builder.kira-model-premium=anthropic/claude-opus-5-5,openai/gpt-6-astra
```

The tiers do not overlap: whoever should also use cheaper models gets the other model groups too. The models must be allowed for the key
`vk-librechat` in Bifrost – `setup.sh` checks this against `bifrost.json` (catches typos such as `gpt-6.1-luna`).

How it works:

- Per provider there is an endpoint, shown as "Anbieter" in the agent builder: **"Anthropic"**, **"OpenAI"** (others
  by their provider name) – same Bifrost key, with all builder models of that provider. Below it, each user only sees
  the models of their own model groups: `builder-sync.py` narrows the model list per user, and LibreChat checks the
  model on every message. Only "Anthropic" gets prompt caching (`cache_control`) – Bifrost would pass it on to OpenAI,
  which rejects it. `endpoints.agents.allowedProviders` lets stored agents run only on the endpoints
  of the user's model groups (checked by LibreChat on every message, not only in the interface).
- LibreChat knows only one role per user and does not take over Keycloak groups by itself (only with Entra ID).
  Therefore `scripts/builder-sync.py` reads the members of the groups (agent groups, `GUARD_EXEMPT_GROUP`, `BUILDER_GROUP`, model groups) every 5 minutes via the Keycloak admin
  API (cron, syslog `journalctl -t kira-builders`) and gives each member a personal LibreChat profile (user config,
  priority 137): builder visible, their providers and models, own agents selectable ("My Agents" next to the fixed agents).
  Changes apply within about 5 minutes plus 1 minute cache and a page reload – no restart. Users who have never logged in
  get their profile after their first login (next run). Leaving `BUILDER_GROUP` or all model groups removes the profile; their own
  agents stay stored but cannot be used any more.
- The agent group roles get the permission "create agents"; for everyone else the builder stays
  hidden (`disableBuilder`) and their stored agents could not run anyway (`allowedProviders`, model specs enforced).
- Own agents are private: sharing stays off.
- With the code interpreter, builders can switch on code execution for their own agents – only if their group
  has an agent with `CODE=true` (otherwise the group role has no code permission).
- Tool library: only "OpenAI Image Tools" (with image generation on), no Google, Wolfram, Tavily, Flux …
  (`includedTools`). Everyone who can build agents may add the image tool to their own agents (images go over the
  same Bifrost key and budget).
- "Handoffs" (German interface: "Übergaben") are always in the tool library: LibreChat v0.8.9 has no capability or role permission for it
  (intentionally – it ignores `capabilities`). Uncritical: a builder can only hand over to agents they can see
  themselves (their own and the image agent, not the fixed KIRA agents), so no model of a higher tier can be reached.
  Normal users never see the agent builder.
- Kept simple: in the model parameters only **Temperature** and **Reasoning effort** (German interface: Temperatur,
  Denkaufwand; more quality for
  hard tasks, but more tokens and time) can be set; everything else (token limits, reasoning summary, stop sequences,
  Responses API, …) is hidden and not sent (`dropParams`). Long chats are summarised from `COMPACT_AT`
  like the fixed agents (`tokenConfig` of the endpoint). The endpoint "Bifrost" never appears for builders – only
  their providers ("Anthropic", "OpenAI", …) and "Bild-Agent".
- **Admins** (members of `ADMIN_GROUP`, e.g. `kira-admins`) get the builder without `BUILDER_GROUP` or a model group (as
  soon as at least one `builder.…` line exists): all models and all parameters (only the Responses API and OpenAI's own
  web search stay off – Bifrost does not serve them). Extra parameters only take effect when the admin chats with the
  agent; for everyone else LibreChat drops them again (their profile only allows temperature and reasoning effort).
- Errors of the sync go to Slack once (language of KIRA) and again when it works again.

Once in Keycloak (realm `kira`):
1. Create the groups (top level): `kira-builder` and the model groups `kira-model-default`, `kira-model-plus`,
   `kira-model-premium`; add the users – in addition to their agent group.
2. *Clients* → *Create client*: client ID `kira-sync`, **Client authentication on**, only **Service accounts roles**
   (no standard flow) → save → tab *Credentials*: copy the client secret.
3. Tab *Service accounts roles* → *Assign role* → filter by clients → `realm-management`: **view-users** and
   **query-groups**.
   Keycloak 26.8.2 or newer: tab *Client scopes* → *Add client scope* → **kc-admin-api** → *Add* → **Default**
   (the Admin REST API only accepts tokens with this scope/audience, otherwise HTTP 401).
4. If a proxy in front of Keycloak blocks `/admin` (on id.example.com: `@admin_external` in
   `/opt/keycloak/caddy/*.caddy`), allow this server read-only access to the groups – inside the matcher:
   ```
   not {
   	client_ip <KIRA-IP>
   	method GET
   	path /admin/realms/kira/groups /admin/realms/kira/groups/*
   }
   ```
   Otherwise the sync ends with "HTTP 403 … a proxy in front of Keycloak blocks /admin".
5. Enter the builder lines in `agents/groups.env`, `bash /opt/kira/setup.sh` – it asks once for client ID and secret
   (`env/keycloak-sync.env`) and runs the first sync. Check any time: `python3 /opt/kira/scripts/builder-sync.py
   --dry-run` (members and endpoints, changes nothing).

Limits: builders can, with hand-made API requests, still reach the endpoint "Bifrost" (all models of
the fixed agents), because model specs are not enforced for them – the interface does not offer it. Costs run over
the same key and budget as the fixed agents. The endpoint "Bild-Agent" (Haiku) is also offered in the builder,
because the image agent needs it. With Onyx, builders can also add the MCP server "intranet" to their own agents –
they then search the intranet even if their agent group does not include the agent "Intranet". Only make people
builders who may see the intranet content. With the document search (`DOCS_ENABLED=true`) the MCP server "intranet"
is not configured at all; the document searches (`Local-documents-<number>`, German `Lokale-Dokumente-<Nummer>`) refuse own agents, even if a builder adds them.

## Onyx (intranet search)

The Onyx web interface is only reachable from `ONYX_ALLOWED_IPS` (`setup.sh` asks; Caddy answers 404 to everyone
else). Reason: Onyx has its own accounts with open sign-up, the first account becomes admin, and every further account
could search the indexed intranet content. KIRA itself talks to Onyx internally (MCP) and is not affected.

1. Open `https://<onyx-domain>` from an allowed IP and create the first account **right after the start** – it becomes
   admin. Then restrict sign-up in the Onyx admin settings to invited users (invite-only; the label may differ between
   versions). (Optionally SSO via Keycloak later: Admin → Organization → SSO Providers → OIDC; included in the
   Community Edition.)
2. **LLM:** Admin → Language Models → *Gateways & Routers* → **Bifrost** (or *Custom Models* → OpenAI-compatible):
   base URL `http://bifrost:8080/v1`, API key `VK_ONYX` (`grep ^VK_ONYX /opt/bifrost/env/bifrost.env`), models e.g.
   `anthropic/claude-sonnet-5-5`.
3. **Key for KIRA:** service accounts (API keys) need a Business/Enterprise plan; in the Community Edition an
   **access token** of the Onyx admin (Settings → Accounts & Access → Access Tokens, *Full access*). Then
   `bash /opt/kira/setup.sh` – it asks for the key and shows the agent "Intranet". The token acts as that admin: if
   the account is deleted or the token expires, KIRA loses the access (a separate Onyx admin account just for KIRA
   keeps it independent of people).
4. **SharePoint:** in Entra create an app registration with the application permission **`Sites.Selected`** (instead of
   `Sites.Read.All`) and grant it read access only to the released sites via Microsoft Graph (e.g. documents,
   notes). In Onyx create the connector "SharePoint" with tenant ID, client ID, secret and the site URLs. Onyx then only
   sees what everyone may see – taking over SharePoint permissions is only available in the paid version.
5. **With the documents per agent** (`DOCS_ENABLED`): a key with admin rights for the document sync (the admin's
   access token, or a service account with the group Admin) and optionally one for the search (`setup.sh` asks). Each agent's folder becomes the document set
   `kira-<agent>`; a SharePoint connector for an agent goes into the same set ([docs/README.md](../docs/README.md)).
   Everyone with an Onyx account sees all document sets – keep Onyx accounts to admins.

OpenSearch needs `vm.max_map_count=262144` on the host (`setup.sh` warns; in a container set it on its host).

## Documents per agent (optional)

Switch `DOCS_ENABLED` (needs Onyx). Each agent with `DOCS=true` searches only its own folder on the NAS
(`\\<nas>\<share>\<NAME>\`, SMB 2/3, read only, synchronised every 15 minutes) and names its sources as links to
the original file – the download asks for the Keycloak login (client `kira-docs`) and checks the same groups as the
agents. Scans, handwriting and photos are read by an image model via Bifrost – in the cloud (own key
`vk-docs` with budget, checked by the privacy guard when it is on) or local on a vLLM server (`DOCS_VISION_MODE=local`). Agents with `TEMPLATES=true` write letters from the Word/Excel/PowerPoint
templates in `<NAME>/_vorlagen` (skill `vorlagen-<NAME>`, needs the code interpreter; changes take effect after the
nightly LibreChat restart or `scripts/templates-reload.sh`). Setup, Keycloak client, folders, security and
troubleshooting: [docs/README.md](../docs/README.md).

## Code interpreter

With `CODE_INTERPRETER=true` the agents with `CODE=true` (KIRA, Code, Writing, Minutes) run Python in a
sandbox. That covers calculations, analyses of uploaded files, charts – and **documents**: the model writes the file
with python-docx, openpyxl, python-pptx or reportlab to `/mnt/data`, and LibreChat shows it **in the chat** – Word,
Excel and PowerPoint with a preview in the side panel, every file with a download button. The files are stored in
LibreChat like uploads (deleted with the chat, `CHAT_RETENTION`).

```
LibreChat ── kira-code ──► codeapi (API) ─► worker ─► sandbox: one small VM per run (own kernel, no network)
 (signed token, Ed25519, 5 min)                       └► egress gateway ─► file server ─► MinIO   (all internal)
```

- Stack `/opt/codeinterpreter`: `setup.sh` clones the pinned release (`CODEAPI_VERSION` in `env/versions.env`) to
  `src/`, generates the secrets (`env/codeapi.env`) and builds the images – the first build takes 30 minutes or more,
  later runs of `setup.sh` only build again when the version changes.
- Login: LibreChat signs a token per request with its private key (`env/librechat.env`); the code interpreter only
  knows the public key. No published ports, no internet, no LAN – the sandbox only reaches the egress gateway.
- Own templates (letterhead): upload the `.docx`/`.pptx` in the chat and ask KIRA to use it.
- Its own storage keeps files only 2 days (lifecycle rule, set by `setup.sh`); who may run code: agents with
  `CODE=true`, with agents per group only groups that have such an agent.
- Operation: `bash /opt/codeinterpreter/codeapi.sh ps | logs --tail 50 <service> | restart` – details in
  [codeinterpreter/README.md](../codeinterpreter/README.md).

## Model providers and replacement models

**Model names in one place:** [`models.env`](models.env) – the models of the providers (allowed for the Bifrost keys),
the small model for titles, summaries and the image agent (`SMALL_MODEL`), the embedding model, the defaults offered
in the setup, the models of the Onyx key and of external services, the default fallbacks and the prices for
LibreChat's records. Own values go to `env/models.env` (same names, only the changed lines; kept on updates), then
`setup.sh`. Only the model of each agent (`MODEL=` in `agents/*.env`), the model groups of own agents (`groups.env`)
and the answers of the setup (`env/setup.env`) are elsewhere – a new model generation step by step:
[UPDATING.md](UPDATING.md), section "AI models".

Bifrost knows up to three providers: Claude (Anthropic), OpenAI and Azure OpenAI (`AZURE_ENDPOINT`, `AZURE_DEPLOYMENTS`
in `env/setup.env`, models `azure/<deployment>`). `setup.sh` asks for each key; at least one is needed.

If a provider is missing, `setup.sh` lists every model in use from it – agents (`agents/*.env`), model groups of own
agents, titles and summaries, embeddings, images, speech, image transcription of the documents, the test mode of the
privacy guard – and asks for a **replacement model** of an available provider. The agent files stay unchanged: Bifrost
redirects the request with a routing rule (`rp-…` in `bifrost.json`, e.g. `openai/gpt-6.1-terra` → `azure/gpt-mini`),
the virtual keys may use the replacement, and LibreChat puts the agent on the endpoint of the replacement (no Claude
prompt caching for other providers). The answers are stored in `MODEL_REPLACEMENTS` in `env/setup.env`
(`provider/model=provider/model …`) – to change one, edit or delete it there and run `setup.sh` again.

**Fallbacks:** `setup.sh` generates one fallback rule per chat model in use on every run (`fb-…` in `bifrost.json`,
computed by `scripts/model-fallbacks.py`; replacement rules `rp-…` get the fallbacks of their target). On any error of
the provider – outage, overload, rate limit, unknown model – Bifrost tries the chain in order:

1. the same model at the other OpenAI provider: `openai/<model>` → `azure/<model>` if Azure OpenAI has a deployment of
   that name, `azure/<model>` → `openai/<model>` if the deployment is named like an OpenAI model (also for the image
   model, e.g. `azure/gpt-image-2` ↔ `openai/gpt-image-2`);
2. the other provider family (`DEFAULT_FALLBACKS` in `models.env`): Claude Sonnet ↔ GPT-6.1 Sol, Opus ↔ GPT-6
   Astra, Haiku ↔ GPT-6 Luna, GPT-6.1 Terra → Claude Sonnet.

A model without such a default (e.g. an Azure deployment with its own name, a new model in an agent) is asked once;
the answer is stored in `MODEL_FALLBACKS` (`provider/model=provider/model[,provider/model] …`, `=none` = no fallback).
With Azure OpenAI, `setup.sh` asks whether Azure models may fall back to OpenAI or Claude (`AZURE_FALLBACK_OUT`) –
`no` keeps them on other Azure deployments, so the data stays in the Azure region (e.g. an EU data zone); a fallback to
another provider changes where the request is processed. Fallback targets are allowed for every virtual key that may
use the model. Not for the checks of the privacy guard
(`vk-guard`), the local model (`vllm`) and an exhausted budget (HTTP 402). Own rules with other ids in the Bifrost web
interface stay untouched; `fb-…` and `rp-…` are replaced on every run.

Embeddings, images and speech can stay without replacement
(Anthropic has none of them) – these functions then do not work.

## Operations

| What | How |
|---|---|
| Bifrost web interface (logs, costs, budgets) | `https://<BIFROST_UI_DOMAIN>` from the allowed IPs (`BIFROST_UI_ALLOWED_IPS`); fallback `ssh -L 8080:127.0.0.1:8080 root@<host>`, then `http://localhost:8080`; login: `grep ^BIFROST_ADMIN /opt/bifrost/env/bifrost.env` |
| Models, budgets, keys | budgets: admin interface, page "Access and budgets" – or `/opt/bifrost/config/bifrost.json` (authoritative, changes in the Bifrost web interface are lost on restart), then `docker restart bifrost` |
| Add an external service | admin interface, page "Access and budgets" – or on the server: `python3 -I /opt/kira/scripts/external-service.py add <name> <USD per day> <USD per month>` – creates the virtual key `vk-<name>` with budget and 60 requests per minute, shows the key once and restarts Bifrost (`--key sk-bf-…` keeps a key the service already has; `list`, `remove <name>`). The service uses `https://<LLM_API_DOMAIN>/v1` from an address in `LLM_API_ALLOWED_IPS`. `setup.sh` asks for such services only at the first installation on the console |
| Change the terms of use | edit `config/terms-of-use.md`, `bash /opt/kira/setup.sh`, then `scripts/terms-reset.sh` – all users have to accept again (LibreChat does not remember a version) |
| Costs per user/key | `/opt/kira/scripts/usage-report.sh current` (with `SLACK=true` monthly to Slack automatically, in the language of KIRA) |
| Monitoring | cron every 5 min: health of all containers of the switched-on stacks, incl. the code interpreter → Uptime Kuma push "KIRA Container" (with `UPTIME_KUMA=true`, otherwise problems → Slack), budget warnings → Slack |
| Per-user profiles (several groups, `GUARD_EXEMPT_GROUP`, own agents) | cron every 5 min `scripts/builder-sync.py` (only with agents per group and `env/keycloak-sync.env`); check `python3 /opt/kira/scripts/builder-sync.py --dry-run`, log `journalctl -t kira-builders` |
| Backup | daily at 02:30 to `/var/backups/kira/<date>/` (Bifrost DB, MongoDB, RAG, Onyx DB, uploads, state of the document sync and download log, `/opt` stacks incl. secrets), 14 days; push "KIRA Backup" (with Uptime Kuma), errors → Slack |
| Documents per agent | `docker logs -f docs-sync`, `docker exec docs-sync python -m kiradocs.sync --check`; template skills take effect after the nightly LibreChat restart or `scripts/templates-reload.sh` – [docs/README.md](../docs/README.md) |
| Versions | edit `/opt/<stack>/env/versions.env`, then `bash /opt/kira/setup.sh` (pulls the new tag); newer images for the same tags (e.g. `latest`): `bash /opt/kira/setup.sh --update`. Variables that are new in a package update are added to `versions.env` automatically, set versions stay. Back up first. Pinned versions instead of `latest` where possible. With the privacy guard, Bifrost: change `BIFROST_TAG`, then `setup.sh` (builds the image with the plugin). What to check per component: [UPDATING.md](UPDATING.md) |
| Caddy | site files follow `env/setup.env` (section "Caddy site files"); own sites as further `/opt/caddy/config/sites/*.caddy`, `docker exec caddy caddy reload --config /etc/caddy/Caddyfile` |
| Code interpreter | `bash /opt/codeinterpreter/codeapi.sh ps` · `… logs --tail 50 sandbox-runner`; end-to-end test: `scripts/self-test.sh` (section "Code interpreter"); update: `CODEAPI_VERSION` and `CODEAPI_COMMIT` in `/opt/codeinterpreter/env/versions.env`, then `setup.sh` |
| Privacy guard | decisions `docker logs bifrost 2>&1 \| grep 'privacy-guard mode='`, counts `scripts/privacy-report.sh` – [PRIVACY-GUARD.md](PRIVACY-GUARD.md) |
| Logo and favicon | replace the files in `/opt/kira/branding/`, `bash /opt/kira/setup.sh` (restarts LibreChat) – section "Branding" |

**Restore** (stop the stack, start only the database): `pg_restore -U postgres -d bifrost --clean` (Bifrost;
`rag.dump` the same way in `librechat-vectordb`, `onyx.dump` in `onyx-db`) or `mongorestore --archive --gzip --drop`
(with the user from `env/mongodb.env`, `--authenticationDatabase admin`) with the files from the backup; uploads and
images: `zcat librechat-uploads.tar.gz | docker cp - librechat:/app` and
`zcat librechat-images.tar.gz | docker cp - librechat:/app/client/public`. Documents: `zcat docs-state.tar.gz | docker cp -
docs-sync:/data` and `zcat docs-logs.tar.gz | docker cp - docs-download:/` (container stopped), then start – docs-sync
fetches the files from the NAS again, the transcriptions come from the restored state. Extract `opt-stacks.tgz` to `/opt` if
needed (on a new server **before** the package – it holds the secrets). The Meilisearch and OpenSearch indexes are
rebuilt.

## Caddy site files

`setup.sh` writes the site files in `/opt/caddy/config/sites/` from `env/setup.env` on every run – changes there take
effect with the next `setup.sh`:

| File | From | Switched off |
|---|---|---|
| `kira.caddy` | `KIRA_DOMAIN`, `KIRA_ALLOWED_IPS`, `KIRA_LANGUAGE` | – |
| `onyx.caddy` | `ONYX_DOMAIN`, `ONYX_ALLOWED_IPS` | `ONYX_ENABLED=false`: removed |
| `llm.caddy` | `LLM_API_DOMAIN`, `LLM_API_ALLOWED_IPS` | empty `LLM_API_DOMAIN`: removed |
| `bifrost.caddy` | `BIFROST_UI_DOMAIN`, `BIFROST_UI_ALLOWED_IPS` | – |
| `kira.d/docs.caddy` | `DOCS_ENABLED` | removed |
| `admin.caddy` | `ADMIN_ENABLED`, `ADMIN_DOMAIN`, `ADMIN_ALLOWED_IPS` | removed |
| `site.caddy` | `SITE_ENABLED`, `SITE_DOMAIN` | removed |

A file edited by hand is kept: `setup.sh` notices it (hash of the version it wrote last in `config/caddy-state/`),
writes its own version next to it as `<name>.new` and warns. To use that version: `mv <name>.new <name>`, then
`setup.sh` again. A file edited by hand whose switch is turned off is switched off anyway (moved to `<name>.off`) – an
LLM API or admin interface must not stay reachable. Own additional sites: further files `sites/<name>.caddy`, which `setup.sh` does not touch.

## Branding

LibreChat has no setting for its logo and favicon – they are files in the image. The stack mounts its own files from
`/opt/kira/branding/` read-only over them (`compose.yml`), so the image stays unchanged and updates keep the logo.

| File in `branding/` | Size | Shown as |
|---|---|---|
| `favicon-16x16.png`, `favicon-32x32.png` | 16 / 32 px, transparent corners | browser tab |
| `apple-touch-icon-180x180.png` | 180 px, square without transparency (iOS rounds it) | iPhone/iPad home screen |
| `icon-192x192.png` | 192 px | installed app (Android, Chrome) |
| `maskable-icon.png` | 512 px, square, symbol within the inner 80 % (Android crops to circle/squircle) | installed app (Android) |
| `logo.svg` | any (shown 40 px high) | login page – icon with the word mark KIRAhub |
| `manifest.webmanifest` | – | name ("KIRAhub"), colours and icons of the installed app |

The tab title comes from `APP_TITLE=KIRAhub` (setup.sh). To change the logo: replace the files (same names and sizes), run
`bash /opt/kira/setup.sh` – it notices the change and restarts LibreChat (a replaced file only reaches the container
after a restart). `scripts/self-test.sh` checks that the container serves the files from `branding/`.
Browsers keep favicons for a long time: after a change reload hard (Ctrl+F5) or delete the site data; an installed
KIRA app may have to be installed again.

**Own style sheet:** LibreChat has no setting for own CSS either. `setup.sh` writes `config/kira.css` (with
`UI_HIDE_EXTRAS=true` it hides the "MCP servers" panel and the "Fork" button, otherwise it is empty); `compose.yml`
mounts it as `/assets/kira.css` and the start command of the container links it into the page of the image in use –
so it also works after an image update without `setup.sh`. The selectors follow LibreChat's markup
(`[data-testid="nav-panel-mcp-builder"]`, the button with the `lucide-git-fork` icon); after a LibreChat update check
that both are still hidden – if not, nothing breaks, they are simply visible again. `self-test.sh` checks that the style
sheet is active.

## Troubleshooting

| Message | Cause / solution |
|---|---|
| `$'\r': command not found` when starting setup.sh | file edited on Windows: `sed -i 's/\r$//' /opt/kira/setup.sh` |
| `env file … not found` in Portainer | `setup.sh` has not run, or Portainer has no volume `/opt:/opt:ro` |
| images cannot be pulled | check tag/registry in `env/versions.env` (LibreChat: fall back to `ghcr.io/librechat-ai/…`) |
| `setup.sh`: "CODE_INTERPRETER=true needs /dev/kvm" | no hardware virtualisation: in a VM enable nested virtualisation and CPU type `host`; in an LXC container it does not work – `CODE_INTERPRETER=false` |
| `setup.sh`: "code interpreter sources are at commit …, expected CODEAPI_COMMIT=…" | the tag points to another commit than pinned – check the release; after a deliberate update set `CODEAPI_COMMIT` to its commit, `rm -rf /opt/codeinterpreter/src`, run again |
| code interpreter: build fails | `bash /opt/codeinterpreter/codeapi.sh build` shows the step; needs internet (GitHub, Docker Hub, package mirrors) and about 30 GB disk |
| code interpreter: 401 in the self-test | key pair changed – run `setup.sh` again (it writes the public key to `codeinterpreter/env/codeapi.env`), then `bash /opt/codeinterpreter/codeapi.sh up -d` |
| code interpreter: runs hang or fail with 5xx | `codeapi.sh logs --tail 80 service-worker sandbox-runner`; `codeapi-sandbox` unhealthy = `/dev/kvm` missing in the container or clock skew of the host (NTP) |
| document appears only as a download, without preview | preview only for Word, Excel, PowerPoint and CSV up to a few MB; other files (PDF, images in files) are download-only |
| SSO: "You must have … role" | claim `roles` (or `groups` with `AGENT_GROUPS=true`) missing in the ID token, or user in no permitted group |
| SSO: `redirect_uri` invalid | add the redirect URI in the Keycloak client (see Installation) |
| SSO: error 500 / timeout at login | LibreChat cannot reach Keycloak: `KEYCLOAK_INTERNAL_IP`, LAN block exception, firewall of the Keycloak server |
| agent does not answer / 401 | `BIFROST_API_KEY` (librechat.env) ≠ `VK_LIBRECHAT` (bifrost.env); `docker logs bifrost` |
| 402 | a budget is used up – increase `max_limit` in `bifrost.json` or wait for the time window |
| web search empty | `docker logs searxng`; search engine blocked (CAPTCHA) – enable others in `searxng/settings.yml` |
| agent "Intranet" missing | Onyx off or `ONYX_API_KEY` missing → Onyx step 3; after an Onyx restart `docker restart librechat`; with `DOCS_ENABLED=true` it needs `DOCS=true` |
| documents: no hits, NAS errors, downloads end at the login | [docs/README.md](../docs/README.md), section "Operation and troubleshooting" |
| MongoDB does not start ("Illegal instruction") | CPU without AVX (e.g. Proxmox CPU type kvm64) – CPU type `host` |
| OpenSearch exits | `vm.max_map_count` too small (see Onyx) or too little RAM |
| many users cannot get in | limits for shared IPs are already raised (`LOGIN_MAX`, no IP bans); `docker logs librechat` |
| builder sees no "Agent Builder" | `python3 /opt/kira/scripts/builder-sync.py` (errors, members); user must be in `BUILDER_GROUP` and a model group, have logged in once and be in an agent group; wait 1 minute |
| user sees no agents / wrong agents | `bash /opt/kira/scripts/user-check.sh <e-mail>` – role, agent list, builder profile; role `USER` = no matching group at the last login (fix in Keycloak, log out and in) |
| `builder-sync.py`: Keycloak HTTP 401/403 | `bash /opt/kira/scripts/keycloak-check.sh` – token content and groups API (401 = client scope `kc-admin-api` missing, 403 = roles `view-users`/`query-groups` or `/admin` blocked by the proxy in front of Keycloak) |
| "An error occurred while processing the audio" | the speech recognition returned no text (silence, microphone, sensitivity) or a server error – `docker logs librechat \| grep -i stt` |

## Security

Full review with threat model, test results and residual risks: [SECURITY.md](SECURITY.md).

What the package does:

- **Login only via Keycloak** (PKCE, required role/group); no local accounts, registration, password reset or shared
  links in LibreChat. Users cannot build agents (except builders, see "Own agents"), prompts, skills, MCP servers or
  presets; memories are off; code runs only in the KVM sandbox of the code interpreter (if switched on).
- **Networks:** databases have no internet; internal networks between the stacks; only Caddy publishes ports. The
  LAN block stops containers with internet from reaching the LAN and the host (exceptions: Keycloak :443 for LibreChat,
  Onyx and the documents' login service only, the NAS :445 for the document sync only, DNS),
  and no container network – internal ones included – reaches services of the host.
  With Keycloak in the LAN, LibreChat has no internet at all (only Keycloak and DNS).
- **Bifrost:** virtual key required for every request, no direct provider keys, admin login for the web interface,
  web interface from allowed IPs only (plus 127.0.0.1 for the SSH tunnel); LLM API from allowed IPs, OpenAI endpoints only.
  CORS only for the Bifrost web interface itself (`allowed_origins`), so scripts on other pages cannot use the admin
  API of a logged-in admin. Chat contents are not logged unless switched on (`LOG_CHAT_CONTENT`).
- **Onyx** from allowed IPs only (see above). **Web search:** the LAN block stops Firecrawl and its browser from
  reaching private addresses (SSRF via redirects – CVE-2024-56800 is fixed in the Firecrawl API, its Playwright
  service is not patchable upstream). Firecrawl and SearXNG are only reachable from LibreChat; RabbitMQ runs without
  its management web interface.
- **Agents:** no OpenAPI actions, no own MCP servers – an agent cannot call arbitrary addresses
  from inside the stack; internal addresses for web search, endpoints and MCP are allow-listed (`allowedAddresses`).
- **Secrets** only in `env/` (700/600), generated randomly; not in Portainer, not in the package. Slack and Uptime Kuma
  URLs are passed to curl via `-K`, not on the command line.
- Links of the form `…?prompt=…&submit=true` only fill in the prompt (`autoSubmitFromUrl: false`); `/api/config`
  shows no build information (`buildInfo: false`).
- Containers with `no-new-privileges`, `cap_drop: ALL` (except Onyx, the Firecrawl API and the code interpreter's MinIO
  and sandbox runner – their images need the default capabilities), memory limits (except Onyx), log rotation; no
  container gets the Docker socket.
- **Documents per agent** (optional): each agent searches only its own folder (fixed in the configuration, checked
  again by the search service against the user's role; own agents are refused); downloads only after Keycloak login
  with the same group rules, forged login headers from the browser are removed; the sync reaches only the NAS on
  port 445 – details in [docs/README.md](../docs/README.md) and [SECURITY.md](SECURITY.md).
- **Code interpreter** (optional): one KVM microVM per run without network, login only with tokens signed by LibreChat,
  no ports, internal network only, sources pinned to the release commit – details in [SECURITY.md](SECURITY.md).
- **Profile sync:** the Keycloak service account only reads users and groups (`view-users`, `query-groups`); its
  secret and the token go to curl on stdin; the state file (Keycloak user IDs) is readable by root only. For the
  document search it writes `config/docs-users.json` (e-mail addresses of users in several groups and their agents).

Recommended outside the package (not checkable from here):

- **Firewall** of the server (or the hypervisor): TCP 80/443 only from <PROXY-IP>, 22 and 9443 (Portainer = root on
  the host) only from the admin network.
- **Backups** in `/var/backups/kira` contain the secrets from `env/`, all chats and the transcribed document texts unencrypted (folder 700) – copy them
  only encrypted to another system.
- **Pin image versions:** `SEARXNG_TAG`, `FIRECRAWL_PLAYWRIGHT_TAG` and `FIRECRAWL_NUQ_TAG` are `latest`; they are
  only updated with `setup.sh --update`, not by a normal run. If needed pin them by digest (`image@sha256:…`).
- **Budget:** all KIRA users share one virtual key – one user can use up the budget for everyone; the message limit
  per user (`MESSAGE_LIMIT`) slows this down.
- Updates: check LibreChat/Bifrost/Onyx releases for security fixes regularly and raise the tags in `env/versions.env`.
- **Known residual risks** (accepted): builders reach the endpoint "Bifrost" of the fixed agents with hand-made API
  requests (see "Own agents"); Firecrawl's Redis has no password (internal network only, Redis refuses HTTP-style
  requests); MongoDB backup and `terms-reset.sh` pass the database password on the command line (root-only host);
  no Content-Security-Policy for LibreChat (its artifacts load code from external sandboxes); documents: whoever sees
  an agent sees all files of its folder, texts in the documents can try to steer the agent (prompt injection) – only
  trusted people write to the NAS folders.

## Notes

- **Interface for users:** bookmarks (labels for chats) on; prompt library, skills, memories, presets, marketplace off;
  "+"/multiConvo (two answers side by side) only for admins. Set in `scripts/librechat-config.py` (`interface`);
  the group roles take their permissions from there (`agent-groups.js`).

- **Data protection:** user data and chat content in Bifrost are switches (see above). Before other people use KIRA,
  tell them what is stored and for how long, and check the data processing terms of Anthropic/OpenAI – these notes
  are non-binding and no legal advice.
- **Prompt caching (Claude):** LibreChat sends `cache_control` with every request; Anthropic caches the history for
  5 minutes, repeated parts then cost about a tenth. Check: from the second question in the same chat the
  "context window" panel shows "cache read" > 0, and cached tokens appear in the Bifrost web interface.
- **Interface language:** LibreChat itself follows the browser language; Caddy (`sites/kira.caddy`, added by
  `setup.sh`) therefore sets the cookie `lang=de-DE` (`KIRA_LANGUAGE=en`: `en-US`) as long as the browser has none –
  users can still switch under Settings → General → Language. The Bifrost web interface also follows the browser language (German included); if it
  shows English, choose "Deutsch" once on the login page or via the command palette (stored in the browser).
- **Code execution** only with `CODE_INTERPRETER=true` (section "Code interpreter"); without it the Code agent writes
  code but does not run it.
- **Local LLM later:** add a provider (e.g. `vllm`/`ollama`) in `bifrost.json` and allow it for the key `vk-librechat`,
  then adjust `MODEL=` in an agent file.
