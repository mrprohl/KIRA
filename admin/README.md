# Admin interface (optional)

A web interface for the people who run KIRA: is everything running, what does it cost, who uses what, what did the
privacy guard find – and, only after an unlock with a reason, what was written in a chat. Own domain, allowed IPs only,
login via Keycloak. Switch: `ADMIN_ENABLED` in `/opt/kira/env/setup.env` (asked by `setup.sh`).

It reads everything and changes agents, groups, models and settings; the first installation can run in the browser
as well (`bash /opt/kira/setup.sh --web`, [INSTALL.md](../kira/INSTALL.md), step 3).

| Page | Shows | Source |
|---|---|---|
| Overview | state, costs and requests today, active people, findings of 7 days, what needs attention | all below |
| System state | containers (expected, state, restarts), disk, memory, load, last backup, LAN block, switches, versions | the server, every 2 minutes |
| Requests | every request to the models: time, model, application, person, state, tokens, cost, duration – no content | Bifrost database |
| Costs | per day, model, application (virtual key) and person; budgets with their use; CSV download | Bifrost database |
| Usage | active people, conversations and questions per day, per agent and per person | LibreChat database |
| Privacy and safety | decisions of the privacy guard per day and category, the latest findings | Bifrost log |
| Chats | conversations as a list without names, titles and content; plain text after an unlock | LibreChat database |
| Audit log | every unlock, every plain-text view, every download, every refused access, every change requested | the interface itself |
| Agents | all agents with icon, model, abilities, groups; edit, create, hide, delete; icon: choose one, upload an image, or have it drawn from the title by a model | files of the server |
| Groups | which Keycloak group sees which agent (matrix; users in several groups see the agents of all of them), admin group, the group whose members use the agents with `GUARD_EXEMPT=true` without the privacy guard (a switch, no agents of its own), builder group and model groups | `agents/groups.env` |
| Models | models of the providers, small model, model mapping (replacement models, fallbacks), prices | `models.env`, `env/setup.env` |
| Access and budgets | upper limits of every budget (KIRA, Onyx, checks, documents, external services) with the amount used in the current window; external services via the LLM API: add (key shown once, or an existing key entered), remove | `bifrost.json`, `bifrost.env` |
| Settings | every switch and value `setup.sh` asks for, in ten sections; keys of the providers, Slack and Uptime Kuma (write only) | `env/setup.env` |
| Changes | requests waiting for the server, the result of every change with the server's output, revert | the server |

## Personal data: pseudonyms and unlocks

- Without an unlock the interface shows **no names, no e-mail addresses, no chat titles and no content**. People appear
  as pseudonyms (`Person-1a2b3c4d`), the same everywhere, so costs, usage and chats of one person still belong
  together. The pseudonym is a keyed hash of the e-mail address (`ADMIN_SECRET` in `env/admin-web.env`).
- **Unlock:** an admin states a reason (at least 20 characters – the occasion and who asked for it), chooses the scope
  – one conversation, one person or everything – and 15, 30 or 60 minutes. The unlock applies to this admin only and
  ends by itself; a band at the top of every page shows it and ends it at a click.
- **Audit log:** the unlock (who, when, scope, reason), every conversation opened, every page that showed real names
  and every download are written to `audit.jsonl` (volume `admin_state`). Each entry carries the hash of the previous
  one; the page "Audit log" checks the chain and reports a changed or removed entry. The log is not shortened
  automatically.
- **Two roles:** the admin group may unlock; an optional second group (`ADMIN_AUDITOR_GROUP`, e.g. data protection or
  audit) sees everything pseudonymised and the audit log, but cannot unlock.
- The privacy guard logs neither content nor users – its findings are counts and categories and cannot be assigned to a
  person here.
- Per-person costs and requests need `SEND_USER_HEADERS=true`; otherwise Bifrost knows no person.

Reading employees' chats and evaluating use per person touch data protection and co-determination law. The technical
safeguards above do not replace the agreement with the data protection officer and the staff council – clarify before
switching the interface on who may unlock for which occasions. (No legal advice.)

## Changing KIRA: request, check, apply

The interface cannot change anything on the server itself – it has no access to `/opt` and no Docker socket. A change
goes this way:

1. **Form → differences.** The form (agent, groups, models) becomes a list of file operations. Before anything
   happens, the page shows the differences line by line; the admin confirms.
2. **Queue.** The confirmed request is written to `/opt/admin/queue/pending` – the only folder of the server the
   container can write to – and noted in the audit log (who, what, which files).
3. **Check and apply on the host.** `scripts/admin-apply.py` (cron, every minute, as root) treats the request as
   untrusted: only these operations, only these files, every line in a fixed form –

   | May be changed | Not possible |
   |---|---|
   | `kira/agents/NN-name.env`, `.md`, `.en.md`, icons (PNG, JPEG, WebP) | any other file, any path outside `kira/agents` |
   | `kira/agents/groups.env` | secrets (`env/*.env`), `setup.sh`, scripts, compose files |
   | `kira/env/models.env` (the model names of `models.env`) | other keys |
   | in `kira/env/setup.env`: the settings described in `admin/app/kiraadmin/settings.json`, each in its fixed form, and the model mapping | any other key; **protected settings** (below) unless the server allows it |
   | keys and secrets named in that file – handed to `setup.sh`, the provider keys, Slack and Uptime Kuma URLs also written to their env file | reading a secret; any other secret |

   Nothing from a request is executed. The script keeps the previous files, writes the new ones and runs
   `bash /opt/kira/setup.sh --apply` – the same checks as on the console (agents, groups, models against Bifrost), then
   the restart of what changed. **If `setup.sh` refuses the result, the previous files are put back** and `setup.sh`
   runs again; KIRA stays as it was.
4. **Result.** The page "Changes" shows applied / refused with the last lines of the server's output. "Revert" puts
   the files of a change back as a new, checked change (the server keeps the last 50).

**Protected settings.** Some settings decide who reaches what or what is recorded: the allowed IPs of the admin
interface, Bifrost, Onyx and the LLM API, the admin interface itself (on/off, domain, auditor group), the LAN block,
the privacy guard (on/off, test mode, mode), and whether users and chat content are logged in Bifrost. The interface
shows them but cannot change them – a stolen admin session or a flaw in the interface must not open the server.
Change them in `env/setup.env` on the server; or allow the interface to do it with `ADMIN_EDIT_PROTECTED=true` there
(a decision that can only be made on the server).

**Keys and secrets** can be entered, never read: the page shows only whether one is stored. A new value travels in
the request (a file only the interface and root can read, gone within a minute), reaches `setup.sh` as an answer and
is never written to the result or the audit log. Provider keys (Anthropic, OpenAI, Azure), the Slack webhook and the
Uptime Kuma URLs can be replaced at any time; the other secrets (Keycloak client secrets, NAS password, Onyx keys,
vLLM key) are only used when their feature is first switched on – to change them later: on the server.

Not in the interface: versions
(`versions.env`, [UPDATING.md](../kira/UPDATING.md)) and the Keycloak client of KIRA.

Good to know:

- Applying takes about a minute and restarts LibreChat briefly – running answers are cut off. Collect changes instead
  of sending many single ones during working hours.
- `setup.sh --apply` asks nothing. A model without a known fallback gets none (warning in the output – set one under
  Models); a change that still needs an answer (e.g. a feature switched on without its secret) stops with the
  question in the output and is undone – fill in the field and send it again.
- A file edited in the interface is written in a fixed order without the comments of the supplied file.
- New agents get one of the existing icons; own icon files are copied to `/opt/kira/agents` on the server.
- Auditors see these pages but cannot change anything.
- A new package replaces the supplied agents (`kira/agents/10-…` to `60-…`): changes to them made here are lost with a
  package update – for lasting changes create an own agent (own number and name) and hide the supplied one.

## How it is built

| Container | Task | Networks |
|---|---|---|
| `admin-web` | the interface (Python). Read-only file system, no internet, no Docker access | `kira-adminweb-app` (Caddy), `kira-admin-bifrostdb`, `kira-admin-mongo` |
| `admin-login` | Keycloak login (oauth2-proxy, client `kira-admin`); only the admin and auditor group get a session | `kira-adminweb-login` (Caddy), `admin-auth` (Keycloak) |

- **Databases:** `setup.sh` creates the account `kira_admin_ro` in the Bifrost database (PostgreSQL, read-only) and in
  the LibreChat database (MongoDB, role `read`). Each database is reachable from `admin-web` over a network of its own;
  nothing else is in these networks.
- **State of the server:** the interface has no Docker socket. `scripts/admin-collect.sh` (cron, every 2 minutes) writes
  `/opt/admin/data/status.json`, the configuration the interface edits (`config.json`: agents, groups, model names) and
  the decisions of the privacy guard (`guard-events.jsonl`, kept for
  `ADMIN_GUARD_DAYS`, default `180d`); `admin-web` mounts the folder read-only. No secrets are written there.
- **Caddy** (`sites/admin.caddy`): allowed IPs (`ADMIN_ALLOWED_IPS`), then the login, then `admin-web`. The headers
  `X-Auth-Request-*` from the browser are removed; `admin-web` is reachable from Caddy only and checks the group again.
- Pages are built on the server; the browser loads nothing from elsewhere (`Content-Security-Policy: default-src
  'none'`), forms carry a token that only fits the logged-in admin.

## Setup questions (stored in `/opt/kira/env/setup.env`)

| Variable | Meaning |
|---|---|
| `ADMIN_ENABLED` | switches the stack on; `false` removes the Caddy site and the cron entry (stop the stack: `docker compose -f /opt/admin/docker-compose.yml down`) |
| `ADMIN_DOMAIN` | own domain, e.g. `admin.example.com` (DNS like the KIRA domain) |
| `ADMIN_ALLOWED_IPS` | addresses that may reach the interface at all (others: 404) |
| `ADMIN_CLIENT_ID` | Keycloak client, default `kira-admin` |
| `ADMIN_UI_GROUP` | Keycloak group of the admins of the admin interface, e.g. `kirahub-admins` – a group of its own, **not** the admins of KIRA (`ADMIN_GROUP` in `agents/groups.env`); `setup.sh` refuses the same name. Empty (installations from before this question): the admins of KIRA, until `setup.sh` is run on the console and asks |
| `ADMIN_AUDITOR_GROUP` | not asked. Optional second group (or role) that may only read |
| `ADMIN_GUARD_DAYS` | not asked. How long the decisions of the privacy guard are kept for the interface, e.g. `90d` (default `180d`) |
| `ADMIN_EDIT_PROTECTED` | not asked, and only to be set here on the server. `true` lets the interface change the protected settings as well (default: off) |

### Keycloak client `kira-admin`

Once in the realm of KIRA (labels of Keycloak 26):

| Setting | Value |
|---|---|
| Client type / Client ID / Name | OpenID Connect / `kira-admin` / KIRAhub Admin |
| Client authentication | **On** (secret – `setup.sh` asks for it) |
| Standard flow | **On**; Direct access grants, Implicit flow, Service accounts, Device grant, CIBA: Off |
| PKCE method | S256 |
| Root URL / Home URL | `https://<admin domain>` / `https://<admin domain>/` |
| Valid redirect URIs | `https://<admin domain>/oauth2/callback` (exactly this, no `*`) |
| Web origins | empty |

Client scopes → `kira-admin-dedicated` → Add mapper → By configuration:

| Mapper | Settings |
|---|---|
| Group Membership | name `groups`, claim `groups`, full group path **off**, ID token, access token and userinfo on |
| User Client Role | name `roles`, client = the KIRA client (`OPENID_CLIENT_ID` of LibreChat), claim `roles`, multivalued on, ID token, access token and userinfo on |
| Audience | name `audience`, included client audience `kira-admin`, access token on |

The admin user must be a member of the group of the admin interface (`ADMIN_UI_GROUP`, e.g. `kirahub-admins`). That
group is separate from the admins of KIRA (`kira-admins`): membership in one gives nothing in the other. The e-mail address must be verified (`"email_verified": true`); the login service refuses others.
A user removed from the group keeps access for at most 30 minutes (session refresh); at once:
"Log out" at the top right (it also ends the session at Keycloak – and with it the login to KIRA in this browser), or restart
`admin-login`.

The interface is in the language of KIRA (`KIRA_LANGUAGE`); every admin can switch between German and English at the
top right. The choice is kept in the browser (cookie `kira_lang`) and changes nothing for others.

### Icons of agents

Under "Edit agent" an icon can be chosen from the existing ones, uploaded (PNG, JPEG or WebP, at most 256 KB) or
created from the title: when the change is applied, the server asks a model for a pictogram
(`kira/scripts/agent-icon.py`) and puts it on a tile in the style of the supplied icons. The colour follows the file
name, so an agent keeps it when the icon is drawn again. The model: `ICON_MODEL` (Settings → Functions), otherwise
`ICON_MODEL_DEFAULT` in `kira/models.env`; the request goes through Bifrost with the key of KIRA and counts towards
KIRA's budget. The answer of the model is treated as data: only plain shapes with numbers, white and the accent colour
are kept – no script, style, link, text or address. If there is no usable answer, the whole change is refused. On the
console: `python3 -I /opt/kira/scripts/agent-icon.py <NN-name> "<title>"`.

## Operation and troubleshooting

| Task | How |
|---|---|
| Look at the interface without a server | `cd admin/app && ADMIN_DEMO=true ADMIN_SECRET=x STATE_DIR=/tmp/kira-admin python3 -m kiraadmin.web`, then `http://localhost:8080` – invented data, no login |
| Logs | `docker logs admin-web` · `docker logs admin-login` (logins) · `journalctl -t kira-admin` (collector) · `journalctl -t kira-admin-apply` (changes) |
| A change stays "waiting for the server" | cron runs `scripts/admin-apply.py` every minute – `python3 -I /opt/kira/scripts/admin-apply.py` by hand shows the reason; a long `setup.sh` run (image build) blocks the next one until it ends |
| Check a request by hand | `python3 -I /opt/kira/scripts/admin-apply.py --check /opt/admin/queue/pending/<id>.json` |
| Earlier versions of changed files | `/opt/admin/history/<id>/` (root only), result of every change: `/opt/admin/data/changes.jsonl` |
| "The server has not reported its state yet" | `bash /opt/kira/scripts/admin-collect.sh` – error? cron installed (`/etc/cron.d/kira`)? |
| "Bifrost / LibreChat: data is not reachable" | the read-only account is missing: run `setup.sh` again while both databases are running; `docker logs admin-web` names the kind of error |
| Costs per person are empty | `SEND_USER_HEADERS=false` – Bifrost gets no user |
| 403 after the login | the user is not in the admin or auditor group, or the claim `groups`/`roles` is missing in the token (mappers above) |
| Audit log in the backup | the nightly backup stores the volume `admin_state` (`audit.jsonl`, `unlocks.json`) as `admin-state.tar.gz`; by hand: `docker cp admin-web:/state/audit.jsonl .` |
| New pseudonyms | change `ADMIN_SECRET` in `env/admin-web.env`, `setup.sh` – old pseudonyms in the audit log no longer match |
| Tests | `tests/run-checks.sh admin` |

Columns of Bifrost's log table differ between versions; the interface asks the database which exist and leaves out
what is missing. After a Bifrost or LibreChat update check the pages Costs, Requests, Usage and Chats
([UPDATING.md](../kira/UPDATING.md)).
