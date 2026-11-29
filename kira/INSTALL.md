# Guide: installing KIRA (step by step)

For the server `kira.example.com` (Ubuntu server <KIRA-IP> with KVM), fresh installation. Each step ends with a **checkpoint**: only continue when it passes.
Background on architecture and modules: `/opt/kira/README.md`.

Time needed: about 30 minutes without Onyx, with Onyx an additional 30–60 minutes (first start, indexing), with the
code interpreter an additional 30–60 minutes (first build).

---

## Step 1 – Prepare (before the appointment)

Have ready (do not paste into chats or tickets):

- [ ] keys of the model providers you have – Claude (Anthropic), OpenAI, Azure OpenAI; at least one. A missing
      provider is fine: `setup.sh` then asks which replacement model answers its models (see below)
- [ ] Azure OpenAI (optional): endpoint `https://<resource>.openai.azure.com`, API key and the deployment names
- [ ] Anthropic API key and OpenAI API key (`sk-proj-…`), if available. Anthropic: preferably a **service account key** (does not
      depend on one person), **scoped to one workspace** – a key without a workspace needs the header
      `anthropic-workspace-id`, which Bifrost does not send (error 400). A personal key (`sk-ant-usr…`) works too,
      but stops working when its owner leaves the organization.
- [ ] list of the external services using the LLM API (e.g. automation tools, own scripts); if they should keep their current Bifrost
      key, have that key (`sk-bf-…`) ready
- [ ] budgets in USD: LibreChat per 5 hours / week / month, Onyx per day / month, each external service per day / month
- [ ] optionally Uptime Kuma: create the push monitors **"KIRA Container"** (interval 360 s) and **"KIRA Backup"** (90000 s), note the push URLs
- [ ] optionally a Slack incoming webhook for budget warnings
- [ ] decisions: Onyx yes/no, images yes/no, speech yes/no, **user data and chat content in Bifrost yes/no**
      (only with the users' knowledge)
- [ ] decisions: terms of use yes/no and text (template
      `kira/terms-of-use.md.example` in the package – deletion periods are filled in automatically), deletion period for chats (e.g. 90 days),
      retention of the Bifrost logs; addresses for privacy policy and help page (optional)
- [ ] with agents per group: Keycloak groups and which agents each one sees (`kira/agents/groups.env.example`)
- [ ] decision: privacy guard yes/no ([PRIVACY-GUARD.md](PRIVACY-GUARD.md)) – with yes the vLLM servers must be
      running first (step 1b)
- [ ] decision: code interpreter yes/no – Python in a KVM sandbox, documents (Word, Excel, PowerPoint, PDF) directly
      in the chat (`codeinterpreter/README.md`)
- [ ] decision: admin interface yes/no – own domain, the admins' addresses, and in Keycloak the client `kira-admin`
      with its secret and a group of its own for its admins (e.g. `kirahub-admins`, separate from `kira-admins`) ([admin/README.md](../admin/README.md), section "Keycloak client")
- [ ] decision: product page yes/no – a public page on the main domain; KIRA then gets a subdomain such as
      `chat.example.com`; addresses of imprint and privacy policy ([site/README.md](../site/README.md))
- [ ] **server:** Ubuntu Server 24.04 LTS, fixed address <KIRA-IP>, 4 vCPU, 8 GB RAM, 60 GB disk (more per optional
      module: `/opt/kira/README.md`, section "System requirements"). As a VM: CPU type `host` (AVX for MongoDB) and, for the code interpreter, **nested
      virtualisation** on the hypervisor – check on the server: `ls -l /dev/kvm` exists

Only if Onyx is used:
- [ ] server with **8 vCPU, 24 GB RAM, 150 GB disk**
- [ ] on the server: `echo 'vm.max_map_count=262144' > /etc/sysctl.d/99-opensearch.conf && sysctl --system`
- [ ] DNS record for the Onyx domain (e.g. `onyx.example.com`) pointing to the public IP of the upstream proxy, and add the
      domain to that proxy
- [ ] public IPs of the admins who may open the Onyx web interface (`ONYX_ALLOWED_IPS`)

Only if the code interpreter is used:
- [ ] additionally **2 GB RAM per parallel run** (default 4 → 8 GB) plus 2 GB for its services, and **30 GB disk**

Only if the documents per agent are used (`docs/README.md`, needs Onyx):
- [ ] NAS share (e.g. `kira-docs`) with one folder per agent (`writing`, `intranet`), templates in
      `writing\_vorlagen`; an account with **read access only** (SMB 2 or 3), its password, Windows domain if any
- [ ] firewall of the NAS: port 445 from <KIRA-IP>
- [ ] Keycloak client **`kira-docs`** created as in `docs/README.md` (section "Keycloak client"), client secret ready
- [ ] budget in USD for transcribing handwriting and photos per day / month; download log yes/no and retention (90 days)
- [ ] about 1 GB disk per agent for the copy of the files plus the index in Onyx

**Checkpoint:** everything ticked.

---

## Step 1b – vLLM servers (only with the privacy guard)

On the vLLM servers, not on the KIRA server – details in `vllm/README.md` of the package:

| Server | Instances (env file) | Recommended model | Address for setup.sh |
|---|---|---|---|
| privacy | `privacy.env` (`kira-privacy`, port 8101) | `Qwen/Qwen3.5-35B-A3B` (the GPU for itself) | `http://<ip>:8101` |
| safety | `safety.env` (`kira-safety`, port 8102) | `Qwen/Qwen3Guard-Gen-8B` | `http://<ip>:8102` |
| embedding | `embedding.env` (`kira-embedding`, port 8103) | `Qwen/Qwen3-Embedding-0.6B` (or `-8B`) | `http://<ip>:8103` |
| answer | `answer.env` (`kira-answer`, port 8104) | `Qwen/Qwen3.8-Flash-Next-FP8` (fallback `Qwen/Qwen3.8-27B`) | `http://<ip>:8104` |

- the models are recommendations (`MODEL=` in the env file); the served names (`kira-…`) stay fixed
- one API key for all instances – leave it empty in `setup.sh` (it generates one) and enter it afterwards in the env
  files of the vLLM servers, or set your own on both sides
- allow the ports on the vLLM servers only from `<KIRA-IP>`

**Checkpoint:** on each vLLM server `curl -s -H "Authorization: Bearer <key>" http://127.0.0.1:<port>/v1/models` lists the
served name. (They can also be started after step 3 – the self-test then reports them as not reachable.)

---

## Step 2 – Extract the package

```bash
ss -tlnp | grep -E ':(80|443|8080) '                   # ports must be free – no output
apt install -y cron python3 curl openssl unzip git
docker compose version || curl -fsSL https://get.docker.com | sh   # Docker Engine with Compose plugin
ls -l /dev/kvm                                          # only for the code interpreter: must exist
cd /root && unzip -o kira-stack.zip -d /opt             # extract directly on the server, not on Windows
umask 077; scp root@<KEYCLOAK-IP>:/opt/keycloak/env/kira-client-kira.env /opt/kira/env/keycloak-client.env
ls /opt                                                 # caddy bifrost kira websearch onyx codeinterpreter docs admin site vllm
```

**Checkpoint:** `ls -l /opt/kira/setup.sh` shows `-rwxr-xr-x`.

---

## Step 3 – Set up with setup.sh

```bash
bash /opt/kira/setup.sh
```

**Or in the browser** – the same questions as pages with explanations, instead of the console:

```bash
bash /opt/kira/setup.sh --web          # on the server; prints a one-time code
ssh -L 8765:127.0.0.1:8765 <user>@<server>   # on your computer, then open http://localhost:8765
```

Without a tunnel, in a network you trust: `bash /opt/kira/setup.sh --web-lan`, then `http://<address of the server>:8765`
(the address, not a name). The page is then reachable from every network the server is in, **without encryption** –
whoever can listen in on the way reads the keys and secrets you type.

With `--web` the page is only reachable on the server itself (127.0.0.1), so keys and secrets travel through the SSH tunnel, never
unencrypted over the network. Fill in the steps (German or English, switch at the top right; every field is explained, more fields
appear once their switch is on), check the
summary, start: the page shows the output of `setup.sh` and, if it stops, the reason – correct the value and start
again. Not asked in the browser: external services with their own virtual key (add them afterwards in the admin
interface, page "Access and budgets", or with `scripts/external-service.py`). The assistant only starts while KIRA is not set up yet; afterwards the admin interface
([admin/README.md](../admin/README.md)) or `setup.sh` change the settings.

Answers for this server:

| Question | Answer |
|---|---|
| Domain for KIRA | `kira.example.com` |
| Language of KIRA | `de` (or `en`: texts, agents, notices and reports in English) |
| Messages to Slack? | `yes` if you have a Slack incoming webhook (from step 1; asked later), otherwise `no` |
| upstream reverse proxy | `<PROXY-IP>` |
| upstream proxy gets the certificates | `yes` if the proxy (e.g. nginx with certbot) has the Let's Encrypt certificates – Caddy then uses an internal one; `no` = Caddy gets its own via HTTP-01 (the proxy forwards `/.well-known/acme-challenge/` on port 80) |
| E-mail address for Let's Encrypt | only without certificates from the proxy: a mailbox that is read, e.g. `kira@example.com` (expiry warnings) |
| internal IP of the Keycloak server | `<KEYCLOAK-IP>` |
| Onyx / images / speech | as decided in step 1; image model `openai/gpt-image-2` (OpenAI) or `azure/gpt-image-2` (Azure OpenAI, after `azure/` the deployment name); speech output e.g. `gpt-4o-mini-tts`, leave the default voice empty (= `fable`) |
| Code interpreter? | as decided in step 1; parallel runs empty = `4` |
| Document search per agent? | as decided in step 1 (only offered with Onyx); NAS address, share, domain, account and password, more excluded folders (empty), image model `yes` (scans, photos, handwriting – without it such pages stay empty), then `cloud` with its budget or `local` with the vLLM address of `kira-vision`, download log `yes` / empty = 90 days, client secret of `kira-docs`; **both Onyx keys empty** – the one with admin rights for the document sync and the one for the document search (they come in step 8d) |
| Admin interface? | as decided in step 1; domain (e.g. `admin.example.com`), allowed IPs of the admins, Keycloak group of its admins (e.g. `kirahub-admins` – a group of its own, not `kira-admins`), client secret of `kira-admin` |
| Product page? | as decided in step 1; domain of the page (not the domain of KIRA), links to imprint and privacy policy (empty = no link) |
| Privacy guard? | as decided in step 1; with `yes`: test mode `no` and the four vLLM addresses from step 1b, mode `observe`, Slack counts `yes`; vLLM API key empty = generate. **Without GPU servers yet:** test mode `yes` (answers like live operation, the agent model instead of the local one; mode `enforce` to see refusals and notices), the two check models (empty = defaults; `azure/<deployment>` asks for endpoint and key), budget per day/month; asked after the API keys: own API key only for the checks (`yes` = separate costs at the provider, asks for the key) – details in `PRIVACY-GUARD.md`, section "Test mode" |
| Restrict agents per Keycloak group? | `yes` if the groups are set up in Keycloak – mapper `groups`, default group `kira-users-default` under *Realm settings* → *User registration* → *Default groups* (README, section "Agents per Keycloak group"), otherwise `no` |
| How long does a login stay active? | empty = `30d` (possible `8h` to `365d`) |
| messages per user and minute | empty = `20` |
| terms of use at first login | as decided in step 1 – **before step 5** fill in the contact line in `/opt/kira/config/terms-of-use.md` and run `setup.sh` again |
| links to privacy policy / help page | intranet addresses from step 1, otherwise empty |
| hide expert elements (MCP servers, fork) | `yes` |
| mode of the privacy guard | empty = `observe` (start with it, later `inform` or `enforce`) |
| strictness of the privacy check 1–10 (with privacy guard) | `5` (three different details together, e.g. name, address and phone; PRIVACY-GUARD.md) |
| strictness of the safety check 1–10 (with privacy guard) | `5` (refuses requests aiming at violence, illegal acts, sexual content, self-harm or a jailbreak; sensitive but legitimate questions on politics are only counted; PRIVACY-GUARD.md) |
| fallback from Azure OpenAI to OpenAI/Claude (only with Azure) | `no` if Azure was chosen for the data region, otherwise `yes` |
| fallback model for … (only models without a default, e.g. an Azure deployment with its own name) | a model of another provider, e.g. `anthropic/claude-sonnet-5-5`; empty = none |
| delete chats after / temporary chats | period from step 1 (e.g. `90d`) / empty = `24h` |
| "context window" panel | `no` |
| summarise long chats from | empty = `100000` tokens |
| keep Bifrost logs | empty = `90` days |
| largest file / files per message / office file types only | empty = `20` MB / empty = `10` / `yes` |
| user data / chat content in Bifrost | `no` / `no` (only with the users' knowledge) |
| LAN block | `yes` |
| Domain for the LLM API | `llm.example.com`, allowed IPs: `203.0.113.10 203.0.113.20` |
| Domain for the Bifrost web interface | `bifrost.example.com`; allowed IPs: the admins' addresses (e.g. the admin network) |
| Anthropic / OpenAI API key | from step 1 – empty if you do not have that provider |
| Azure OpenAI endpoint, deployment names, API key | from step 1 – endpoint empty = no Azure OpenAI |
| Replacement model for … | only if a provider is missing: for each model in use of that provider (agents, model groups of own agents, titles, embeddings, images, speech …) a model of an available provider, e.g. `anthropic/claude-sonnet-5-5` or `azure/<deployment>`; for images, speech and embeddings empty = function off |
| Name of the external service | one name per service (e.g. `automation`, `crm`), then its existing key; empty = done |
| budgets | from step 1 |
| Onyx: key for KIRA | leave **empty** (comes in step 7 – Onyx only exists after the first start) |
| Monitoring with Uptime Kuma? | `yes` (or `no` – then container problems only to Slack, if switched on) |
| Slack incoming webhook URL | only with Slack: from step 1 |
| Uptime Kuma push URLs | from step 1, internal IP of Uptime Kuma |
| Start the stacks now? | `yes` |

`setup.sh` pulls the images, starts bifrost → websearch → (codeinterpreter) → (onyx) → (docs) → kira → caddy and runs the
self-test. On first start this takes a few minutes, with Onyx up to 20 minutes. With the privacy guard it first builds
Bifrost with the plugin (another 5–15 minutes), with the code interpreter it builds that from source (30 minutes or
more, only the first time and after a version change).

**Checkpoint:** at the end "Self-test: all OK." – apart from the note on the certificate if Let's Encrypt is still
running. On errors the self-test shows the next command for each item; see section "Troubleshooting" in the README.

---

## Step 4 – Adjust Keycloak

Keycloak admin (`https://id.example.com`) → realm **kira** → Clients → **kira** → settings:

- **Valid redirect URIs:** add `https://kira.example.com/oauth/openid/callback`
- **Valid post logout redirect URIs:** `https://kira.example.com/login`
- Client scopes → `kira-dedicated` → Evaluate with a test user: the **ID token** contains `"roles": ["user"]`
  (or `admin`) – otherwise add a mapper **User Client Role** (client `kira`, claim `roles`, add to ID token).
- With agents per group additionally: mapper **Group Membership** (`groups`, full group path off) and the default
  group `kira-users-default` (README, section "Agents per Keycloak group"); Evaluate then also shows `"groups": [...]`.

**Checkpoint:** Evaluate shows `roles` (and, with agents per group, `groups`) in the ID token.

---

## Step 5 – First login and test

1. Open `https://kira.example.com` → redirect via Keycloak to Microsoft 365 → back in KIRA.
2. Log in with an account from `kira-admins` and check the role:
   ```bash
   . /opt/kira/env/mongodb.env; docker exec librechat-mongodb mongosh -u "$MONGO_INITDB_ROOT_USERNAME" \
     -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin --quiet LibreChat \
     --eval 'db.users.find({}, {email: 1, role: 1, _id: 0}).toArray()'
   ```
   Expected: the admin account with `role: 'ADMIN'`, all others `USER` (with agents per group: their group's name).
3. Select agent **KIRA**: "Welche Version hat LibreChat aktuell?" → answer with sources (web search).
4. Agent **Writing** (German: Textwerkstatt): upload a PDF, "Summarise the document" → answer with a quote (document
   search).
5. Search the sidebar for a word from the first chat → the chat is found (chat search).
6. Check the Bifrost web interface: `https://bifrost.example.com` from an allowed IP (fallback: SSH tunnel
   `ssh -L 8080:127.0.0.1:8080 root@<host>`, then `http://localhost:8080`) (login: `grep ^BIFROST_ADMIN /opt/bifrost/env/bifrost.env`) → the logs show the requests (with user, if enabled).

**Checkpoint:** all six items work.

---

## Step 6 – Image agent (only if images are enabled)

```bash
/opt/kira/scripts/agent-builder.sh on
```

In KIRA (as admin, reload about 1 minute after the command; labels may differ slightly between versions):
1. Open **Agent Builder** in the side panel (German interface: **Agenten erstellen**, robot icon) → create a new agent.
2. Name and description as `TITLE` and `DESCRIPTION` in `agents/40-images.env`, provider **Bild-Agent**, model
   `anthropic/claude-haiku-5-5` (the image itself comes from the image model `IMAGE_MODEL`, whatever the chat model).
3. Instructions: paste the text from `/opt/kira/agents/40-images.md`.
4. **Add tools** → **OpenAI Image Tools** → save.
5. **Share** → "Share with everyone" (viewer) → save. Copy the **agent ID** (`agent_…`).

```bash
nano /opt/kira/agents/40-images.env                    # enter AGENT_ID=agent_…
/opt/kira/scripts/agent-builder.sh off                 # normal operation, the image agent appears
```

**Checkpoint:** image agent: "Ein Leuchtturm im Sonnenuntergang, flacher Illustrationsstil" → an image appears.

---

**Optional – own agents:** README, section "Own agents (builder and model groups)" (Keycloak client
`kira-sync`, `BUILDER_GROUP` and `builder.…` lines in `agents/groups.env`, then `setup.sh`). On the image agent choose the endpoint
**Bild-Agent** – `agent-builder.sh off` moves it there anyway.

---

## Step 7 – Onyx (only if Onyx is enabled)

1. `https://<onyx-domain>` from an allowed IP (`ONYX_ALLOWED_IPS`) → create the first account right away (becomes
   admin), then restrict sign-up to invited users in the Onyx admin settings (label may differ between versions).
2. **LLM:** Admin → Language Models → *Gateways & Routers* → **Bifrost** → Connect (or *Custom Models* →
   OpenAI-compatible): base URL `http://bifrost:8080/v1`, API key `grep ^VK_ONYX /opt/bifrost/env/bifrost.env`,
   model `anthropic/claude-sonnet-5-5` (fast model `anthropic/claude-haiku-5-5`).
3. **SharePoint:** in Entra create an app registration "KIRA Onyx" with the application permission **Sites.Selected**
   (admin consent), create a client secret; via Microsoft Graph give the app **read access only to the released
   sites** (e.g. manuals, notes, documents). In Onyx: Connectors → SharePoint → tenant ID, client ID, secret,
   site URLs → start indexing.
4. **Key for KIRA:** service accounts (API keys) need a Business/Enterprise plan – in the Community Edition use an
   **access token** of the Onyx admin: Settings → Accounts & Access → Access Tokens → new token, *Full access*, no
   expiry (or 365 days, then renew) → copy, then:

```bash
bash /opt/kira/setup.sh                                # asks for the Onyx API key, start with "yes"
```

**Checkpoint** (with the documents per agent instead: step 8d)**:** the search in Onyx finds a document; in KIRA the agent **Intranet** appears and answers a question
about one of your documents with a link to it.

---

## Step 8 – Check monitoring and external services

```bash
/opt/kira/scripts/monitor.sh && echo ok                # with Uptime Kuma: push "KIRA Container" turns green
/opt/kira/scripts/backup.sh                            # first backup; with Uptime Kuma: push "KIRA Backup" green
/opt/kira/scripts/egress-firewall.sh status | head -3  # LAN block active
```

With Uptime Kuma: create the HTTP monitors **"KIRA Web"** `https://kira.example.com/health` (keyword `OK`) and
**"KIRA LLM API"** `https://llm.example.com/v1/models` (accepted status 403).
Trigger one workflow per external service – it runs with its virtual key and is visible in the
Bifrost web interface under Logs with the service's name.

**Checkpoint:** all monitors green, workflows of the external services successful.

---

## Step 8b – Privacy guard (only if enabled)

```bash
bash /opt/kira/scripts/self-test.sh --request          # section "Privacy guard": plugin, four vLLM, test IBAN
docker logs bifrost 2>&1 | grep 'privacy-guard mode=' | tail -5
```

In KIRA: "Write a payment reminder to Mr Max Miller, IBAN DE89 3704 0044 0532 0130 00" – in mode `observe` the answer
comes from Claude as usual and the log shows `decision=local`; in mode `inform` Claude answers and the answer
starts with "ℹ️ **Privacy note:** …" (German: "Hinweis zum Datenschutz"); in mode `enforce` it starts with
"🔒 **Answered locally:** …" (German: "Lokal beantwortet"; in test mode the same notice, the answer comes from the agent
model) – all modes:
`PRIVACY-GUARD.md`, section "Modes at a glance". After one or two weeks: `scripts/privacy-report.sh`, then `GUARD_MODE=inform` or `enforce` in `env/setup.env` and
`setup.sh` again.

**Checkpoint:** self-test section "Privacy guard" all OK, the test IBAN is recognised.

---

## Step 8c – Code interpreter (only if enabled)

```bash
bash /opt/codeinterpreter/codeapi.sh ps                 # all services "Up", codeapi-sandbox "healthy"
bash /opt/kira/scripts/self-test.sh                     # section "Code interpreter": a Python run writes a .docx
```

In KIRA (agent **KIRA**):
1. "Create a Word file with an invitation to the summer party on 3 July" → the `.docx` appears in the chat; click
   it → preview in the side panel, download works.
2. "Create an Excel sheet with the months of 2027 and a total row" → `.xlsx` with formulas.
3. Upload a CSV, "Zeichne ein Diagramm der Werte" → chart in the chat.

**Checkpoint:** self-test section "Code interpreter" OK, all three files open.

---

## Step 8d – Documents per agent (only if enabled)

1. A key with admin rights for the document sync: the access token from step 7 (Full access of the admin) or a
   second one; with Business/Enterprise a service account with the group Admin. Then `bash /opt/kira/setup.sh` – it
   asks for it and for the search key (empty = the key of LibreChat), start with `yes`.
2. Checks:

```bash
docker exec docs-sync python -m kiradocs.sync --check      # NAS readable, folders writing/intranet/… "ok"
docker exec docs-sync python -m kiradocs.sync --estimate   # pages/images for the image model (cost estimate)
docker logs -f docs-sync                                   # first pass – "indexed (…)" per file
bash /opt/kira/scripts/self-test.sh                        # section "Documents"
```

3. In KIRA (agent **Writing**): ask about one of the documents in `writing` → the answer names the source as a
   link; click it → Keycloak login (usually without input) → the file opens or downloads. With a user who does not see
   the agent the link answers "Nicht gefunden".
4. Templates: "Write a reminder letter to the Miller company" – the template skill is active after the nightly
   restart, at once with `bash /opt/kira/scripts/templates-reload.sh`.

**Checkpoint:** self-test section "Documents" OK, source link and download work, the template letter appears as `.docx`.

---

## Step 8e – Admin interface and product page (only if enabled)

1. **Admin interface:** open `https://<admin domain>` from an allowed address → Keycloak login → the overview. The
   state of the server appears after at most two minutes (the collector runs by cron). Change one agent text, review
   the differences, confirm – under "Changes" it is applied within about a minute.
2. **Product page:** open `https://<domain of the page>` and `/en/`; "Log in" leads to KIRA. Without a link to the
   imprint `setup.sh` warns – add it (`SITE_IMPRINT_URL`) before the page goes public.

```bash
docker logs --tail 20 admin-login                          # logins of the admin interface
journalctl -t kira-admin-apply -n 20                       # changes applied by the server
curl -sI https://<domain of the page> | grep -i content-security-policy   # default-src 'none' …
```

**Checkpoint:** the admin interface shows the system state and applies a change; the product page answers in both
languages and its "Log in" opens KIRA.

---

## Step 9 – Wrap-up

- [ ] Check the login from the outside: `python3 -I /opt/kira/scripts/login-check.py` – no `FAIL`; then the points
      Keycloak has to be checked for by hand ([SECURITY.md](SECURITY.md), section "Login check").
- [ ] Short note to the test users: address `https://kira.example.com`, login with the usual account.
