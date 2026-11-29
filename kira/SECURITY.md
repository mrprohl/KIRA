# KIRA – security review

Review of the KIRA stack package (stacks `caddy`, `kira`, `bifrost`, `websearch`, `onyx`, `codeinterpreter`, `docs`, `admin`, `site`) as of
**29.11.2026**, versions LibreChat v0.8.9 (latest release), Bifrost v2.6.0, Firecrawl 2.11, code interpreter v1.10.13. Checked: code,
scripts, generated configuration and the network rules (firewall rules tested with real traffic in network
namespaces). Not checked: the running server, Keycloak, the hypervisor, the upstream proxy – see "Outside the package".

Overview of networks and containers: [NETWORK.md](NETWORK.md). Groups and permissions: [README.md](README.md),
section "Own agents".

## Result

No critical finding. The controls are listed by area below; some small residual risks are accepted and listed under
"Accepted residual risks".

## Threat model

| Who / what | Goal | Main protection |
|---|---|---|
| Anyone on the internet | reach a service, log in | only Caddy publishes ports; login only via Keycloak; admin interfaces only from allowed IPs |
| Logged-in user | use more than allowed (agents, models, money) | role per Keycloak group, agent list enforced by LibreChat, budgets in Bifrost, message limit |
| Builder | expensive models, share agents, reach internals | model groups, no sharing permission, no actions or own MCP servers; code only in the sandbox and only if their group may run code |
| Code written by the model (also steered by a prompt injection in a document or web page) | read secrets, reach the LAN or the host, keep running | one KVM microVM per run without network, egress gateway, internal networks, no host services from container networks, limits |
| Malicious web page (web search) | make the scraper call internal addresses (SSRF) | LAN block, internal-only networks, Firecrawl fix for redirects |
| Compromised container | spread to the LAN, the host, other stacks | LAN block, one internal network per stack, `cap_drop`, `no-new-privileges`, no Docker socket |
| Script on another web page | use a logged-in admin's session | CORS of Bifrost only for its own interface, `X-Frame-Options: DENY` |
| Logged-in user (documents) | read documents of an agent they do not see | search fixed per agent and checked against the role; downloads only after login with the same group rule; login headers from the browser removed |
| Author of a file in a NAS folder (or a crafted file) | steer the agent (prompt injection), exploit a file parser | write access to the folders only for trusted people; parsers run in `docs-sync` without internet and with only the NAS and Onyx reachable, read-only root, uid 10001, limits; rendered pages capped in size |

## Controls by area

### Exposure (Caddy)

- Only Caddy publishes ports: 80, 443 and `127.0.0.1:8080` (Bifrost interface via SSH tunnel as a fallback; the
  normal way is its own domain from the allowed IPs, asked by `setup.sh`).
- Onyx, the LLM API and the Bifrost interface only from allowed IPs (`*_ALLOWED_IPS`); the LLM API only forwards
  `/v1/chat/completions`, `/v1/responses` and `/v1/models`, everything else gets 404.
- Behind an upstream proxy only that proxy is trusted for the client IP (`trusted_proxies_strict`). If the proxy holds
  the certificates (`UPSTREAM_PROXY_CERTS=true`), Caddy uses certificates of its own internal CA (`local_certs`, no
  Let's Encrypt, no port 80 from the internet); the hop from the proxy is still encrypted.
- Security headers: HSTS, `nosniff`, `X-Frame-Options: DENY`, referrer policy, no `Server` header; upload limit
  50 MB (KIRA) and 10 MB (LLM API).
- Values from the setup (domains, IP lists, e-mail) are checked against strict patterns before they are written into
  the Caddy configuration – no injection of Caddy directives.

### Login and permissions (LibreChat)

- Login only via Keycloak (OIDC with PKCE); no local accounts, registration, password reset, account deletion or
  shared links.
- Access only with a required role or group in the ID token (`OPENID_REQUIRED_ROLE`); admins by group/role.
- Agents per group: each Keycloak group gets a LibreChat role with its own agent list; users without a matching group
  get the role `USER` and see no agent. The model specs are enforced, so a user cannot run other agents with
  hand-made requests.
- Own agents only for members of `BUILDER_GROUP` **and** a model group; the models are narrowed per user and checked
  by LibreChat on every message. Builders cannot share agents. Admins get all models and parameters.
- Off for users: prompt library, skills, memories, presets, marketplace, "+" (multiConvo, admins only), OpenAPI
  actions, own MCP servers; code execution only with the code interpreter, for agents with `CODE=true`.
- Links with `?prompt=…&submit=true` only fill in the prompt; `/api/config` shows no build information.

### Product page (optional)

- Static files served by Caddy on a domain of its own (`SITE_ENABLED`, [site/README.md](../site/README.md)): no
  script, no form, no cookie, nothing behind it. Only `GET`/`HEAD`; no dot files.
- `Content-Security-Policy: default-src 'none'` with only own styles and images, no framing, no forms; HSTS, `nosniff`,
  `Referrer-Policy: no-referrer`, no `Server` header.
- "Log in" is a fixed link to KIRA, written when the page is built from checked values – no redirect parameter.

### LLM gateway (Bifrost)

- A virtual key is required for every request (`enforce_auth_on_inference`); no direct provider keys
  (`allow_direct_keys: false`).
- Budgets per key and time window; external services additionally 60 requests per minute and only Haiku/Sonnet.
- Admin login for the web interface (random password in `env/`).
- CORS (`allowed_origins`) only for the Bifrost interface itself – scripts on other pages, including the KIRA page,
  cannot use the admin API with a logged-in admin's session.
- Chat contents are not logged unless switched on (`LOG_CHAT_CONTENT`); log retention configurable.
- Optional privacy guard ([PRIVACY-GUARD.md](PRIVACY-GUARD.md)): requests with personal or secret data or a sensitive
  safety finding are answered by a local model, harmful requests refused (strictness 1–10 each); fail-closed when a
  checker is down. Modes: `observe` (only counts), `inform` (notice, what the strictness refuses is refused, the agent model answers everything else), `enforce` (answer locally, refuse) – PRIVACY-GUARD.md, "Modes at a glance"; test mode
  with cloud models (own virtual key `vk-guard`, optionally its own provider key). Bifrost then runs as an own build with
  the plugin and may reach exactly the vLLM servers in the LAN (ip:port). The checkers are language models – no
  guarantee, the data processing agreements stay necessary. Category names from the checkers' answers are reduced to
  the known names before they reach a notice (Markdown) or the log – a checked text cannot inject links or log lines
  through a steered checker answer. Own texts (`env/guard-messages.json`) and `KIRA_LANGUAGE`/`GUARD_LANGUAGE` are
  validated by `setup.sh` before Bifrost restarts.
- Optional code interpreter (`CODE_INTERPRETER`): code written by the model runs in a KVM microVM per run (own guest
  kernel, NsJail and seccomp inside, signed execution manifests – the hardening of the project stays on). The stack has
  no published ports, no internet and no LAN (`codeinterpreter_backend` is internal); the sandbox only reaches its egress
  gateway. LibreChat signs a token per run (Ed25519, 5 minutes); the code interpreter only knows the public key.
  Residual risk: a sandbox escape would land on the KIRA server – keep the host and `CODEAPI_VERSION` up to date.

### Networks and egress

- Databases and caches have no internet and sit only in the internal network of their own stack.
- Shared internal networks connect one client with one service each: Caddy and Bifrost have one network per client
  (`kira-proxy-*`, `kira-llm-*`, `kira-docsweb-*`), so a compromised client (e.g. Onyx or the document sync) reaches
  neither LibreChat nor the RAG API nor another client; `kira-search`, `kira-onyx`, `kira-code`, `kira-docs` (only
  LibreChat and the service), `kira-docs-onyx`.
- Admin interface (optional): `admin-web` reaches the Bifrost and the LibreChat database over one network each
  (`kira-admin-*`) with read-only accounts and is itself reachable from Caddy only (`kira-adminweb-app`). It has no
  Docker socket and no internet; the state of the server comes from files the host writes. Names and chat content
  only after an unlock with a reason, every access in a chained audit log. Changes (agents, groups, models) are
  requests in a queue: a script on the host checks them against a fixed list of files and forms, runs `setup.sh` and
  puts the files back if it refuses – a compromised interface can at most request what an admin could, never
  read a secret, write a script, or change a protected setting (allowed IPs, LAN block, privacy guard, logging –
  only with `ADMIN_EDIT_PROTECTED=true`, set on the server). An icon drawn by a model is rebuilt on the server from
  plain shapes only (numbers, white, one accent colour) – nothing else of the answer reaches the file. The first installation in the browser
  (`setup.sh --web`) listens on 127.0.0.1 only and asks for a one-time code (five wrong codes end it) –
  [admin/README.md](../admin/README.md). `setup.sh --web-lan` opens it to the network instead: same code, requests
  only by IP address (no name – DNS rebinding), but without encryption – see "Accepted residual risks".
- LAN block (`kira-egress-firewall`): containers with internet cannot reach the LAN or the host. Exceptions:
  DNS servers of the host (port 53), Keycloak on port 443 – **only for LibreChat, Onyx and the documents' login
  service** – and the NAS on port 445 **only for the document sync** (which gets nothing else).
- No container network reaches services of the host (SSH, Portainer …): the LAN block drops new connections to the
  host from the egress networks **and** from all internal networks (`172.30.0.0/16` – Docker keeps internal networks
  away from LAN and internet, but not from the host's own addresses).
- With Keycloak in the LAN, LibreChat has **no internet at all** (only Keycloak and DNS).

Tested with real traffic (network namespaces, iptables as on the server):

| Network | Keycloak:443 | Internet:443 | DNS |
|---|:-:|:-:|:-:|
| LibreChat (`kira-outbound`) | ✔ | blocked | ✔ |
| Onyx (`onyx-outbound`) | ✔ | ✔ | ✔ |
| Bifrost (`bifrost-outbound`) | blocked | ✔ | ✔ |
| Web search (`websearch-outbound`) | blocked | ✔ | ✔ |

### Web search (SSRF)

- Firecrawl API 2.11 contains the fix for CVE-2024-56800 (redirects to internal addresses). Its Playwright service
  is not patchable upstream – the LAN block stops it from reaching private addresses.
- Firecrawl and SearXNG are only reachable from LibreChat (`kira-search`); LibreChat only accepts these internal
  addresses for the web search (`allowedAddresses`).
- RabbitMQ runs without its management web interface; Redis refuses HTTP-style requests.

### Agents and tools

- Capabilities: file search, web search, artifacts, context, the image tool, code execution (only with
  `CODE_INTERPRETER=true`, see below). No OpenAPI actions, no own MCP servers – an agent cannot call arbitrary
  addresses from inside the stack.
- Tool library only with "OpenAI Image Tools" (Google, Wolfram, Tavily, … are not loaded).
- "Handoffs" (German interface: "Übergaben") cannot be switched off in LibreChat v0.8.9; uncritical, because handovers only go to agents
  the user can see anyway.

### Code interpreter (optional)

- Every run gets its own KVM microVM (own guest kernel, NsJail and seccomp inside, per-run user, 2 GB, 2 vCPUs,
  300 s). The VM has no network; the launcher only forwards to the egress gateway, which only passes files and tool
  calls (signed execution manifests). `KVM_ENABLED=false` is never used.
- The stack publishes no ports and sits in the internal network `codeinterpreter_backend` (no internet, no LAN, no
  host services). LibreChat reaches only the API `codeapi:3112` over `kira-code`.
- Login: LibreChat signs a token per request (Ed25519, 5 minutes, issuer/audience checked); the code interpreter
  only knows the public key. Without a valid token no run (`LOCAL_MODE=false`). Remote bridge (external sandboxes)
  off. Files and outputs are separated per user (the user ID in the token).
- Who may run code: only agents with `CODE=true`; with agents per group only groups that have such an agent
  (LibreChat permission `RUN_CODE`).
- Sources: the pinned release is checked against its commit (`CODEAPI_COMMIT`) before it is built – a moved tag is
  refused. Own secrets instead of the project's examples (`env/codeapi.env`, 600).
- Services with `no-new-privileges`, `cap_drop: ALL` (Redis: only the capabilities to switch users), memory limits;
  the sandbox runner keeps the project's settings (it starts the VMs and the per-run users) with a memory limit for
  all VMs together.
- Files in its storage (MinIO) are deleted after 2 days (lifecycle rule set by `setup.sh`); results are stored in
  LibreChat and deleted with the chat (`CHAT_RETENTION`).

### Documents per agent (optional)

- One Onyx document set per agent (`kira-<agent>`); the free Onyx edition cannot restrict them to groups, so KIRA
  enforces the separation itself: each agent has its own MCP entry `Local-documents-<number of the agent>` (German: `Lokale-Dokumente-<Nummer>`) (agent name fixed in the
  configuration, not chosen by the model); `docs-search` checks a shared key, refuses own agents (`X-Agent-Id` is set
  for stored agents) and checks the user's role (`{{LIBRECHAT_USER_ROLE}}`) against `config/docs-agents.json`.
  The Onyx MCP server ("intranet", whole index) is not configured while the document search is on.
- Downloads: Caddy removes `X-Auth-Request-*` from the browser, asks the login service (oauth2-proxy, Keycloak client
  `kira-docs`, PKCE, cookie `__Secure-`, path `/dokumente`) and copies only e-mail and groups; `docs-download` checks
  the groups like KIRA (the agents of all groups of the user, admins all), answers 404 for everything else, never
  serves `_vorlagen`, refuses paths outside the agent's folder, delivers non-PDF/image files only as attachment with
  `nosniff` and images with `CSP: sandbox`. Tested: forged headers without a session end at the login.
- Networks: `docs-sync` reaches only the NAS ip:445 (chain `KIRA-EGRESS-DOCS`, no internet, no DNS), `docs-login`
  only Keycloak (like LibreChat), `docs-search` and `docs-download` have no external access; `docs-download` and `docs-search` read the
  copy read-only (`docs-search` only the extracted text of the calling agent's documents). LibreChat reaches only `docs-search` (`kira-docs`), not the Onyx API (`kira-docs-onyx`). Containers
  `read_only`, `no-new-privileges`, `cap_drop: ALL`, memory and process limits, uid 10001; PDF pages are rendered with
  a size cap.
- Template skills: `docs-sync` owns `/opt/docs/skills`; `setup.sh` (root) does not follow links placed there, LibreChat
  mounts the parent folder read-only, so links resolve inside the container; file names and skill text are generated
  within LibreChat's limits (an invalid skill would stop LibreChat from starting).
- The NAS account only reads; secrets in `/opt/docs/env/` (600). Download log (e-mail, file) and the login log of
  `docs-login` only if switched on, with daily deletion after the configured days (Docker log rotation for the login log).
- Image model: in the cloud (`vk-docs` with budget, checked by the privacy guard) or local on vLLM
  (`DOCS_VISION_MODE=local`, Bifrost reaches exactly its ip:port, nothing leaves the house). There is no OCR on the
  KIRA server any more – fewer packages in the image, but in the cloud mode every page without a text layer goes to
  the provider.
- The Onyx key of `docs-sync` has admin rights (the ingestion API needs it) – it stays in the container that parses
  the files. In the Community Edition there are no service accounts: the keys are access tokens of an Onyx admin
  (full access) – `docs-search` and LibreChat then also hold an admin token; use a separate Onyx admin account just for
  KIRA, keep the tokens only in `env/` (600) and renew them when they expire.

### Secrets

- Only in `env/` of each stack (folders 700, files 600); generated with `openssl rand`; not in the package, not in
  Portainer, not in the generated configuration (`librechat.yaml` and `bifrost.json` only reference environment
  variables).
- Slack/Uptime Kuma URLs and the Keycloak service account secret go to curl via stdin (`-K`), not on the command line;
  the backup passes the MongoDB password to `mongodump` in a config file inside the container (not as an argument,
  which would be visible in the host's process list).
- Caddy site files follow `env/setup.env`: an emptied `LLM_API_DOMAIN` removes the LLM API, changed allowed IPs take
  effect with the next `setup.sh`; files edited by hand are kept, but switched off when their switch is turned off.
- The builder sync's state file (Keycloak user IDs) is readable by root only.

### Containers

- `no-new-privileges` everywhere except the code interpreter's sandbox runner; `cap_drop: ALL` except Onyx, the
  Firecrawl API, MinIO and the sandbox runner (their images need the default capabilities); memory limits except
  Onyx; log rotation; no container gets the Docker socket; only the sandbox runner gets a device (`/dev/kvm`).

### Keycloak service account (builder sync)

- Only reads users and groups (`realm-management`: `view-users`, `query-groups`); the admin API is reached from the
  host, not from a container; its secret and the token go to curl on stdin; the state file (Keycloak user IDs) is 600.
  Errors go to Slack once, plus a recovery message.

### Scripts

- `shellcheck` and `pyflakes` without findings; all values passed into JavaScript inside the containers are
  base64 or JSON encoded (no injection); temporary files with restrictive `umask`.

## Accepted residual risks

| Risk | Why accepted |
|---|---|
| Builders reach the endpoint "Bifrost" of the fixed agents (and its models) with hand-made API requests | the fixed agents run on it; closing it would break them for builders. Budgets and the message limit still apply |
| Firecrawl's Redis has no password | internal network of the web search only; Redis refuses HTTP-style requests; a password could not be tested here |
| MongoDB backup and `terms-reset.sh` pass the database password on the command line | visible in the process list for a moment; the host is used by root only |
| No Content-Security-Policy for LibreChat | its artifacts load code from external sandboxes; a strict policy would break them |
| All KIRA users share one virtual key | one user can use up the budget for everyone; `MESSAGE_LIMIT` slows this down |
| Builders can add the MCP server "intranet" (Onyx) to their own agents | only make people builders who may see the intranet |
| `SEARXNG_TAG`, `FIRECRAWL_PLAYWRIGHT_TAG`, `FIRECRAWL_NUQ_TAG` are `latest` | upstream offers no version tags for some of them; updated only with `setup.sh --update` (a normal run pulls only missing images); pin by digest if needed |
| Code interpreter: a sandbox escape (KVM or guest kernel bug) lands on the KIRA server | defence in depth (microVM + NsJail + seccomp, no network, internal network only); keep the host and `CODEAPI_VERSION` up to date |
| Code interpreter: MinIO itself publishes no free images any more (Docker Hub deleted, quay.io only with login since 09/2026, the community project is archived) – the package uses `cgr.dev/chainguard/minio:latest` (built from source by Chainguard) | internal network only, own credentials, no capabilities; pin `MINIO_IMAGE` by digest after the first start; in the long run an S3 alternative if the code interpreter project switches |
| Code interpreter: the Redis password is on the command line of `codeapi-redis` (project default) | visible only on the host (`docker inspect`); Redis is reachable only in its internal network |
| Users can run any code in the sandbox (also via "Run code" on code blocks) | that is the feature; it runs isolated, with time, memory and parallel limits |
| Documents: whoever sees an agent sees all files of its folder; NAS file permissions are not taken over | wanted (decision 27.11.2026); smaller circles get their own agent/folder |
| Documents: with `CONFIDENTIAL=false` hits go to the agent model (Claude, OpenAI or Azure OpenAI) and, with a cloud image model, every page without a text layer (scans, photos) to its provider; the Onyx search uses Onyx's LLM | data processing agreements; member data only after clarification with data protection; `CONFIDENTIAL=true` with the privacy guard for sensitive folders |
| Documents: template skills are deployment skills; with the capability `skills` on, a builder could try to enable them for an own agent by a hand-made request | the skills area and API are off for users (`SKILLS` permission); only fixed agents list them; templates (letterheads) are not secret |
| Privacy guard in test mode (`GUARD_TEST`): checks by cloud models, the agent model stands in for the local model – all chat content reaches the chosen providers; refusals, notices and removed tools as in live operation | for testing only, with invented data or approved providers – the notice "did not leave the KIRA environment" (German: "hat die KIRA-Umgebung nicht verlassen") is not true in the test, the testers must know it is a test; `vk-guard` with its own budget (optionally its own provider key) |
| Privacy guard in mode `inform`: personal data and safety findings answered locally in `enforce` are not kept in the house – they reach the agent model, users only get a notice (what the strictness refuses is refused) | for awareness and the test phase; the provider's own moderation still applies; `enforce` for protection |
| `setup.sh --web-lan`: the first installation in the browser over the network is not encrypted – whoever can listen in between the admin's computer and the server reads the provider keys and client secrets that are typed in | opt-in, with a warning on the console; only for a network you trust, only until the installation is done (the page ends itself afterwards). Default is `--web` with an SSH tunnel. Keys that travelled this way through a network you do not fully control: replace them afterwards |
| Upstream proxy with `UPSTREAM_PROXY_CERTS=true`: the proxy connects to Caddy with HTTPS, but does not check Caddy's internal certificate by default – someone in the LAN between proxy and KIRA server could read along | firewall: 443 on the KIRA server only from the proxy; to check it, trust Caddy's root on the proxy (`docker exec caddy cat /data/caddy/pki/authorities/local/root.crt`, nginx `proxy_ssl_verify on`) |
| vLLM servers (privacy guard, local image model) speak plain HTTP with an API key – requests and page images cross the LAN unencrypted | own VLAN or firewall rules between KIRA and GPU servers; in an untrusted LAN a TLS proxy in front of vLLM (`https://…` in `setup.sh`) |
| Bifrost v2.7.0 (27.11.2026) is out; the package stays on v2.6.0 until the plugin build is tested with it | v2.7.0 lists no security fixes relevant here (relay features, not used); the known critical Bifrost CVEs (CVE-2026-90898, CVE-2026-86242) are fixed since v2.1.0, and the admin login is on |
| Documents: the login service refuses users whose e-mail is not verified | intended; Keycloak *Trust Email* for the Microsoft provider |
| Documents: texts in the files can try to steer the agent (prompt injection), e.g. towards misleading links | only trusted people write to the NAS folders; agents without web search cannot send data out; answers are drafts |
| Documents: a changed Keycloak group takes effect for downloads after at most one hour (session refresh) | short enough for the use case; immediately: the user logs out (`/dokumente/oauth2/sign_out`) |
| Fallbacks (`fb-…` in Bifrost): when a provider fails, the request goes to the fallback model of another provider (Claude ↔ OpenAI, OpenAI ↔ Azure OpenAI) – so it can be processed by a provider other than the agent's | resilience; every provider used must be covered by a data processing agreement; Azure models stay in Azure with `AZURE_FALLBACK_OUT=false`, single models without fallback with `MODEL_FALLBACKS="<model>=none"` |
| Privacy guard: if the plugin cannot start (e.g. a hand-edited `bifrost.json`), Bifrost may run without it – requests are then not checked | `setup.sh` validates everything it passes to the plugin; `self-test.sh` reports "plugin not loaded"; check after every change |
| Privacy guard: the document sync recognises the guard's notices by their icon (🔒 ⛔ ℹ️) – a page whose transcription itself starts with such an icon is not indexed or loses its first paragraph | only affects the search of that page; own texts must keep the icons (PRIVACY-GUARD.md, "Texts") |
| Terms of use: the templates (German, English) are examples, no legal advice | have them checked by your data protection / legal department before use |
| Documents: PDFs open in the browser's PDF viewer on the KIRA domain (no CSP sandbox – it would break the viewer) | delivered as `application/pdf` with `nosniff`, never as HTML; the viewers run PDF scripts isolated |

## Outside the package (recommended, not checkable from here)

- **Firewall** of the server (or the hypervisor): TCP 80/443 only from the upstream proxy (<PROXY-IP>; with
  `UPSTREAM_PROXY_CERTS=true` port 80 is not needed from outside at all); SSH and
  Portainer (9443 = root on the host) only from the admin network.
- **Backups** in `/var/backups/kira` contain the secrets, all chats and the transcribed document texts unencrypted (folder 700) – copy them only
  encrypted to another system.
- **Keycloak:** `/admin` from the KIRA host only for the service account; the client `kira` confidential with PKCE.
- **Updates:** check LibreChat, Bifrost, Onyx, Firecrawl and code interpreter releases for security fixes regularly and
  raise the tags in `env/versions.env`; keep the host kernel patched (KVM).

## Login check

`scripts/login-check.py` looks at the login from the outside, with requests anyone can send (no password, no account,
nothing is changed). Run it after the installation, after every change in Keycloak and after updates:

```bash
python3 -I /opt/kira/scripts/login-check.py        # addresses from env/setup.env and env/librechat.env
python3 -I login-check.py --chat https://chat.example.com --issuer https://id.example.com/realms/kira --client kira \
        --site https://example.com --admin https://admin.example.com      # from any computer, without the package
```

| Area | What it checks |
|---|---|
| Product page | HTTPS and the redirect from HTTP, HSTS, the policy that forbids every script, no framing, no cookie, no script or form in the page, nothing loaded from elsewhere, "Log in" leads to KIRA only, only `GET`, no dot files |
| KIRA | no login with e-mail and password, no registration, no password reset (`/api/config` and a real attempt); the login starts at Keycloak with the authorization code flow, PKCE (S256), a `state` value and exactly the callback `/oauth/openid/callback`; the cookies of the login are `HttpOnly` and `Secure` |
| Keycloak | publishes the expected issuer; refuses a foreign redirect address, another path on the domain of KIRA (wildcard), the callback without HTTPS, the implicit flow and a login without PKCE |
| Admin interface | nothing without a login; forged login headers change nothing (404 for an address that is not allowed counts as ok) |

`FAIL` = close it before going live. `WARN` = works, but weaker than it could be (e.g. "Require PKCE" not switched on
in the client `kira`, or a redirect URI with `*`). The script exits with 1 if a check fails.

**What it cannot see – check these in Keycloak by hand:**

- **Brute-force protection:** Realm settings → Security defenses → Brute force detection: on (lock after repeated
  wrong passwords). If the passwords live in another directory (e.g. Microsoft 365 as identity provider), its
  protection and second factor apply – then switch off the password form of Keycloak for the realm or leave no local
  users with passwords.
- **Second factor** for admins of KIRA and of Keycloak (in Keycloak or at the identity provider).
- **Clients** `kira`, `kira-docs`, `kira-admin`: client authentication on, only "Standard flow", "Require PKCE" with
  S256, exactly one redirect URI each without `*`, web origins empty.
- **Sessions:** SSO session idle/max not longer than needed; `LOGIN_DURATION` of KIRA matches them.
- **Admin console** of Keycloak (`/admin`) not reachable from the internet; Keycloak itself up to date.
- **Events:** Realm settings → Events: save login events, so failed logins can be traced.

The script is no penetration test. Before the first public use have the public addresses checked by someone
independent, especially if personal data is processed.

## Checking it on the server

```bash
bash /opt/kira/scripts/self-test.sh                       # incl. LAN block and "LibreChat without internet"
bash /opt/kira/scripts/egress-firewall.sh status          # firewall rules
python3 -c 'import json; print(json.load(open("/opt/bifrost/config/bifrost.json"))["client"]["allowed_origins"])'
bash /opt/kira/scripts/user-check.sh <e-mail>             # role and agent list of a user
bash /opt/codeinterpreter/codeapi.sh ps                   # code interpreter: no ports listed under PORTS
docker exec docs-sync python -m kiradocs.sync --check     # documents: NAS readable (only ip:445 allowed)
ss -tlnp | grep -E ':(80|443|8080) '                      # only Caddy (docker-proxy) listens
```

## Sources

- [Bifrost – security best practices](https://docs.getbifrost.ai/deployment-guides/how-to/security-best-practices)
- [Bifrost – client configuration](https://docs.getbifrost.ai/deployment-guides/config-json/client)
- [NVD – CVE-2024-56800 (Firecrawl SSRF)](https://nvd.nist.gov/vuln/detail/CVE-2024-56800)
- [Bifrost – CVE-2026-90898 and CVE-2026-86242 fixed in v2.1.0](https://www.getmaxim.ai/bifrost/blog/security-update-cve-2026-90898-and-cve-2026-86242-are-fixed-in-bifrost-v2-1-0)
- [LibreChat v0.8.9 changelog (security updates)](https://www.librechat.ai/changelog/v0.8.9)
