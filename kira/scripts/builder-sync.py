#!/usr/bin/env python3
# ============================================================================
# builder-sync.py – per-user profiles in LibreChat from the Keycloak groups (agents/groups.env)
#
#   Reads from Keycloak (admin API, service account from env/keycloak-sync.env) who is in which group and gives a
#   user a personal LibreChat profile where the role alone (one group per user) is not enough:
#     - several groups with agents: the agents of all their groups
#     - GUARD_EXEMPT_GROUP: the agents with GUARD_EXEMPT=true on the endpoint the privacy guard does not check
#       (admins too – only as members of that group)
#     - own agents (BUILDER_GROUP=<group>, builder.<model group>=<models>): agent builder visible, providers/models
#       = those of their model groups (+ image agent); several model groups add up. Members of the admin group
#       (ADMIN_GROUP) build without these groups: all models and all parameters.
#   Profiles of users who no longer need one are removed. LibreChat applies changes within about 1 minute (no
#   restart). For the document search it writes config/docs-users.json: which agents such a user may search.
#
#   Runs every 5 minutes via /etc/cron.d/kira; manually:
#     python3 /opt/kira/scripts/builder-sync.py            show what is applied
#     python3 /opt/kira/scripts/builder-sync.py --dry-run  only show the memberships, change nothing
#   Users who have never logged in to KIRA get their profile after their first login (next run).
#   Python standard library + curl only.
# ============================================================================
import base64
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.parse

KIRA_DIR = os.environ.get("KIRA_DIR", "/opt/kira")
PLAN = os.path.join(KIRA_DIR, "config", "agent-groups.json")
STATE = os.path.join(KIRA_DIR, "config", "builder-sync.state.json")
DOCS_USERS = os.path.join(KIRA_DIR, "config", "docs-users.json")
CRED = os.path.join(KIRA_DIR, "env", "keycloak-sync.env")
JS = os.path.join(KIRA_DIR, "scripts", "builder-sync.js")
PENDING_RECHECK = 5 * 60           # users without a LibreChat account yet: look again on every run
QUIET = "--quiet" in sys.argv
DRY = "--dry-run" in sys.argv


def say(msg):
    if not QUIET:
        print(msg)


def read_env(path):
    values = {}
    if not os.path.exists(path):
        return values
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key.strip()] = value
    return values


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save_state(state):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=1)
    os.chmod(tmp, 0o600)        # contains Keycloak user IDs
    os.replace(tmp, STATE)


def quote(value):
    """Value for a curl config line (in "…")."""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


class Keycloak:
    """Keycloak admin API via curl; secrets and token go through stdin (-K -), not the command line."""

    def __init__(self, issuer, resolve, client_id, secret):
        parsed = urllib.parse.urlsplit(issuer)
        parts = parsed.path.rstrip("/").split("/")
        if len(parts) < 3 or parts[-2] != "realms":
            raise RuntimeError(f"OPENID_ISSUER {issuer!r} – expected …/realms/<realm>")
        self.realm = parts[-1]
        self.root = f"{parsed.scheme}://{parsed.netloc}{'/'.join(parts[:-2])}"
        self.resolve = resolve
        self.client_id = client_id
        self.secret = secret
        self.token = None

    def _curl(self, config_lines):
        args = ["curl", "-sS", "-m", "20", "-K", "-", "-w", "\n%{http_code}\n%header{server}"]
        for r in self.resolve:
            args += ["--resolve", r]
        res = subprocess.run(args, input="\n".join(config_lines) + "\n", capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Keycloak not reachable: {res.stderr.strip() or 'curl exit ' + str(res.returncode)}")
        rest, _, server = res.stdout.rpartition("\n")
        body, _, code = rest.rpartition("\n")
        self.last = f"server: {server or '-'}, answer: {body.strip()[:160] or '-'}"
        return int(code or 0), body

    def login(self):
        code, body = self._curl([
            f"url = {quote(self.root + '/realms/' + self.realm + '/protocol/openid-connect/token')}",
            f"data-urlencode = {quote('grant_type=client_credentials')}",
            f"data-urlencode = {quote('client_id=' + self.client_id)}",
            f"data-urlencode = {quote('client_secret=' + self.secret)}",
        ])
        if code != 200:
            raise RuntimeError(f"Keycloak login of {self.client_id} failed (HTTP {code}) – client/secret in "
                               "env/keycloak-sync.env, \"Service accounts roles\" on?")
        self.token = json.loads(body)["access_token"]

    def get(self, path, **params):
        url = f"{self.root}/admin/realms/{self.realm}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        code, body = self._curl([f"url = {quote(url)}", f"header = {quote('Authorization: Bearer ' + self.token)}"])
        if code == 403:
            raise RuntimeError(f"Keycloak: HTTP 403 for {url.split('?')[0]} ({self.last}) – either the service "
                               "account lacks view-users/query-groups (realm-management) or a proxy in front of "
                               "Keycloak blocks /admin")
        if code == 401:
            raise RuntimeError(f"Keycloak: HTTP 401 for {url.split('?')[0]} ({self.last}) – since Keycloak 26.8.2 "
                               "the client kira-sync needs the client scope kc-admin-api as Default (README, "
                               "section \"Own agents\")")
        if code != 200:
            raise RuntimeError(f"Keycloak: {url.split('?')[0]} → HTTP {code} ({self.last})")
        return json.loads(body)

    def members(self, group):
        found = [g for g in self.get("/groups", search=group, exact="true", briefRepresentation="true")
                 if g.get("name") == group]
        if not found:
            return None
        users, first, size = [], 0, 500
        while True:
            page = self.get(f"/groups/{found[0]['id']}/members", first=first, max=size, briefRepresentation="true")
            users += [(u["id"], (u.get("email") or "").strip().lower()) for u in page if u.get("enabled", True)]
            if len(page) < size:
                return users
            first += size


ADMIN = "(admin)"   # marker in the group list of a user: member of the admin group
ADMIN_DROP_PARAMS = ["useResponsesApi", "web_search"]


def run_js(payload):
    """Apply the profiles in LibreChat (inside the container); returns the result line of builder-sync.js."""
    with open(JS, encoding="utf-8") as fh:
        script = fh.read()
    b64 = base64.b64encode(json.dumps(payload).encode()).decode()
    src = f"'use strict';\nprocess.env.KIRA_BUILDERS = '{b64}';\n{script}"
    res = subprocess.run(["docker", "exec", "-i", "-w", "/app", "librechat", "node", "-"],
                         input=src, capture_output=True, text=True)
    lines = [ln for ln in res.stdout.splitlines() if ln.startswith("KIRA_RESULT ")]
    if res.returncode != 0 or not lines:
        err = [ln for ln in (res.stderr + res.stdout).splitlines() if ln.startswith("Error")]
        raise RuntimeError(err[-1] if err else f"builder-sync.js failed (exit {res.returncode})")
    for ln in res.stdout.splitlines():
        if ln.startswith("  "):
            say(ln)
    return json.loads(lines[-1][len("KIRA_RESULT "):])


def librechat_healthy():
    res = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}/{{if .State.Health}}{{.State.Health.Status}}{{end}}",
                          "librechat"], capture_output=True, text=True)
    return res.returncode == 0 and res.stdout.strip() in ("true/healthy", "true/")


def tr(de, en):
    """Text in the language of KIRA (KIRA_LANGUAGE in env/setup.env)."""
    return en if read_env(os.path.join(KIRA_DIR, "env", "setup.env")).get("KIRA_LANGUAGE") == "en" else de


def slack(text):
    """Message to Slack (language of KIRA, like the other KIRA messages); the webhook URL goes via stdin (-K -)."""
    url = read_env(os.path.join(KIRA_DIR, "env", "monitoring.env")).get("SLACK_WEBHOOK_URL", "")
    if not url:
        return
    subprocess.run(["curl", "-fsS", "-m", "15", "-o", "/dev/null", "-H", "Content-Type: application/json",
                    "--data-binary", json.dumps({"text": text}), "-K", "-"],
                   input=f"url = {quote(url)}\n", capture_output=True, text=True)


def agent_lists(plan, member_of):
    """Who needs an agent list of their own: {sub: {"names", "unchecked", "list", "groups", "email"}}.
    member_of: {group: [(sub, email), …]} – only groups that exist in Keycloak."""
    rows = plan.get("groups") or {}
    roles = plan.get("roles") or {}
    specs = plan.get("specs") or []
    exempt = plan.get("exempt_specs") or {}
    guard = plan.get("exempt_group") or ""
    admins = {sub for sub, _ in member_of.get(plan.get("admin_group") or "", [])}
    guarded = {sub for sub, _ in member_of.get(guard, [])} if guard else set()
    mine, email = {}, {}
    for group in rows:                                  # order as in agents/groups.env
        for sub, mail in member_of.get(group, []):
            mine.setdefault(sub, []).append(group)
            email[sub] = mail
    for sub, mail in member_of.get(guard, []) if guard else []:
        email.setdefault(sub, mail)
    out = {}
    for sub in sorted(set(mine) | (guarded & admins)):
        unchecked = sub in guarded
        if sub in admins:
            # admins see all agents (librechat.yaml, all checked); without the check only as members of the group
            if not unchecked:
                continue
            names = {sp["name"] for sp in specs}
        else:
            groups = mine[sub]
            names = {n for g in groups for n in rows[g]}
            # the role LibreChat gives this user at the login (the role of GUARD_EXEMPT_GROUP comes first): no profile
            # if it shows exactly these agents – and, for a member, already without the check (only if that group
            # lists agents itself)
            role = next((g for g in plan.get("priority", []) if g in groups or (g == guard and unchecked)), None)
            switch_only = unchecked and guard not in rows and any(n in exempt for n in names)
            if names == {i["name"] for i in roles.get(role, [])} and not switch_only:
                continue
        visible = [json.loads(json.dumps(sp)) for sp in specs if sp["name"] in names]
        if not visible:
            continue
        default = next((sp["name"] for sp in visible if sp.get("default")), visible[0]["name"])
        for sp in visible:
            sp.pop("default", None)
            if sp["name"] == default:
                sp["default"] = True
            if unchecked and sp["name"] in exempt:
                sp["preset"]["endpoint"] = exempt[sp["name"]]
        out[sub] = {"names": [sp["name"] for sp in visible], "unchecked": unchecked, "list": visible,
                    "groups": mine.get(sub, []) + ([guard] if unchecked else []), "email": email.get(sub, "")}
    return out


def write_docs_users(lists, admins):
    """config/docs-users.json for the document search: {e-mail: [agents]} for users whose role does not say it all.
    Written in place – the file is mounted into docs-search as a single file."""
    grants = {v["email"]: v["names"] for sub, v in sorted(lists.items()) if v["email"] and sub not in admins}
    text = json.dumps({"users": grants}, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    try:
        with open(DOCS_USERS, encoding="utf-8") as fh:
            if fh.read() == text:
                return
    except OSError:
        pass
    new = not os.path.exists(DOCS_USERS)
    with open(DOCS_USERS, "w", encoding="utf-8") as fh:
        fh.write(text)
    if new:
        os.chmod(DOCS_USERS, 0o644)


def main():
    if os.geteuid() != 0:
        sys.exit("Error: please run as root.")
    plan = load_json(PLAN, {})
    state = load_json(STATE, {})
    builders = (plan.get("builders") or {}) if plan.get("enabled") else {}
    rows = (plan.get("groups") or {}) if plan.get("enabled") else {}
    priority = plan.get("builder_priority", 137)
    image = plan.get("image_agent")

    desired = {}          # sub → sorted model groups (ADMIN for admins)
    lists, admin_subs = {}, set()
    if builders or rows:
        cred = read_env(CRED)
        if not cred.get("KC_SYNC_CLIENT_ID") or not cred.get("KC_SYNC_CLIENT_SECRET"):
            say("env/keycloak-sync.env (KC_SYNC_CLIENT_ID/KC_SYNC_CLIENT_SECRET) is missing – no profiles: no own "
                "agents, users in several groups keep one of them, nobody runs without the privacy check via "
                "GUARD_EXEMPT_GROUP unless it lists agents itself (README, section \"Agents per group\").")
            builders, rows = {}, {}           # below: profiles from an earlier run are removed
    if builders or rows:
        lc = read_env(os.path.join(KIRA_DIR, "env", "librechat.env"))
        comp = read_env(os.path.join(KIRA_DIR, "env", "compose.env"))
        resolve = []
        if comp.get("KEYCLOAK_HOST") and comp.get("KEYCLOAK_IP"):
            resolve.append(f"{comp['KEYCLOAK_HOST']}:443:{comp['KEYCLOAK_IP']}")
        kc = Keycloak(lc.get("OPENID_ISSUER", ""), resolve, cred["KC_SYNC_CLIENT_ID"], cred["KC_SYNC_CLIENT_SECRET"])
        kc.login()
        member_of = {}

        def members(group):
            """Members of a Keycloak group as [(sub, email)], None if the group does not exist (asked once)."""
            if group not in member_of:
                member_of[group] = kc.members(group)
            return member_of[group]

        def subs_of(group):
            found = members(group)
            return None if found is None else [sub for sub, _ in found]

        # may build = member of BUILDER_GROUP; which models = membership in the model groups (builder.<group>=…)
        builder_group = plan.get("builder_group") or ""
        found = subs_of(builder_group) if builder_group and builders else None
        may_build = set(found or [])
        if builder_group and builders:
            if found is None:
                say(f"  Note: group {builder_group} (BUILDER_GROUP) does not exist in Keycloak (realm {kc.realm}) – "
                    "nobody except the admins may build agents.")
            else:
                say(f"  Group {builder_group} (may build agents): {len(may_build)} member(s)")
        in_model_group = set()
        for group in builders:
            subs = subs_of(group)
            if subs is None:
                say(f"  Note: model group {group} does not exist in Keycloak (realm {kc.realm}).")
                continue
            say(f"  Model group {group}: {len(subs)} member(s)")
            in_model_group.update(subs)
            for sub in subs:
                if sub in may_build:
                    desired.setdefault(sub, []).append(group)
        no_models = may_build - in_model_group
        if no_models:
            say(f"  Note: {len(no_models)} member(s) of {builder_group} without a model group – no builder for them.")
        # admins build without these groups: all models and all parameters
        admin_group = plan.get("admin_group") or ""
        if admin_group:
            subs = subs_of(admin_group)
            if subs is None:
                say(f"  Note: admin group {admin_group} does not exist in Keycloak (realm {kc.realm}).")
            else:
                admin_subs = set(subs)
                if builders:
                    say(f"  Admin group {admin_group}: {len(subs)} member(s) – all models and parameters")
                    for sub in subs:
                        desired.setdefault(sub, []).append(ADMIN)
        # agents of all groups of a user; agents without the privacy check for the members of GUARD_EXEMPT_GROUP
        guard = plan.get("exempt_group") or ""
        for group in list(rows) + ([guard] if guard else []):
            if members(group) is None:
                say(f"  Note: group {group} does not exist in Keycloak (realm {kc.realm}).")
        if guard and members(guard) is not None:
            say(f"  Group {guard} (agents with GUARD_EXEMPT=true without the privacy check): {len(members(guard))} member(s)")
        lists = agent_lists(plan, {g: m for g, m in member_of.items() if m is not None})
        if lists:
            say(f"  Own agent list (several groups or {guard or 'GUARD_EXEMPT_GROUP'}): {len(lists)} user(s)")

    users = []
    for sub in sorted(set(desired) | set(lists)):
        groups = sorted(set(desired.get(sub, [])))
        overrides = {}
        if groups:
            admin = ADMIN in groups
            mine = {m for g in groups if g != ADMIN for m in builders[g]["models"]}
            providers, custom = [], []
            for name, mods in (plan.get("builder_endpoints") or {}).items():
                usable = list(mods) if admin else [m for m in mods if m in mine]   # order as in agents/groups.env
                if usable:
                    providers.append(name)
                    # same endpoint, but only the models of this user's model groups (LibreChat checks every message)
                    entry = {"name": name, "models": {"default": usable, "fetch": False}}
                    if admin:
                        # all parameters in the builder (and when the admin chats) – except the technical switches
                        # Bifrost does not serve (OpenAI Responses API, OpenAI's own web search)
                        entry["dropParams"] = ADMIN_DROP_PARAMS
                    custom.append(entry)
            if image and image.get("endpoint") and image["endpoint"] not in providers:
                providers.append(image["endpoint"])
            overrides = {
                "interface": {"modelSelect": True},
                "endpoints": {"agents": {"disableBuilder": False, "allowedProviders": providers}, "custom": custom},
                "modelSpecs": {"enforce": False, "addedEndpoints": ["agents"]},
            }
        if sub in lists:
            overrides.setdefault("modelSpecs", {})["list"] = lists[sub]["list"]
            groups = groups + [g for g in lists[sub]["groups"] if g not in groups]
        users.append({"sub": sub, "groups": groups, "overrides": overrides})
    fingerprint = hashlib.sha256(json.dumps([priority, users], sort_keys=True).encode()).hexdigest()

    if DRY:
        for u in users:
            eps = "; ".join(f"{c['name']}: {', '.join(c['models']['default'])}"
                            for c in u["overrides"].get("endpoints", {}).get("custom", []))
            own = lists.get(u["sub"])
            agents = (", ".join(own["names"]) + (" – without the privacy check where GUARD_EXEMPT=true" if own["unchecked"] else "")) if own else "-"
            print(f"  {u['sub']}: {', '.join(u['groups'])} → builder: {eps or '-'}; agents: {agents}")
        print(f"Dry run: {len(users)} profile(s), nothing changed.")
        return 0
    if plan.get("enabled"):
        write_docs_users(lists, admin_subs)

    pending_due = state.get("pending") and time.time() - state.get("checked", 0) >= PENDING_RECHECK
    if fingerprint == state.get("fingerprint") and not pending_due and not state.get("error") and QUIET:
        return 0
    if not users and not state.get("fingerprint") and QUIET:
        return 0           # never had profiles – nothing to clean up

    if QUIET and not librechat_healthy():
        return 0           # LibreChat is (re)starting, e.g. during setup.sh – the next run applies the changes
    result = run_js({"priority": priority, "users": users})
    state.update({"fingerprint": fingerprint, "pending": result.get("pending", []), "checked": time.time()})
    if state.pop("error", None):
        slack(tr(":white_check_mark: KIRA: Abgleich der Keycloak-Gruppen (Agentenlisten, eigene Agenten) läuft wieder.",
                 ":white_check_mark: KIRA: synchronisation of the Keycloak groups (agent lists, own agents) works again."))
    save_state(state)
    changed = result.get("applied", 0) + result.get("removed", 0)
    if changed or not QUIET:
        print(f"Profile sync: {len(users)} user(s) with a profile – {result.get('applied', 0)} set, "
              f"{result.get('removed', 0)} removed, {result.get('unchanged', 0)} unchanged, "
              f"{len(result.get('pending', []))} without a KIRA account yet (after their first login).")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 – one message for cron/syslog and Slack
        msg = str(exc) or exc.__class__.__name__
        print(f"Error: {msg}", file=sys.stderr)
        st = load_json(STATE, {})
        if not DRY and st.get("error") != msg:
            if not st.get("error"):
                slack(tr(f":warning: KIRA: Abgleich der Keycloak-Gruppen (Agentenlisten, eigene Agenten) fehlgeschlagen – {msg} "
                         "(Details: journalctl -t kira-builders)",
                         f":warning: KIRA: synchronisation of the Keycloak groups (agent lists, own agents) failed – {msg} "
                         "(details: journalctl -t kira-builders)"))
            st["error"] = msg
            try:
                save_state(st)
            except OSError:
                pass
        sys.exit(1)
