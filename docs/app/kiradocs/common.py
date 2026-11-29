"""Shared helpers of the KIRA document services: configuration, access rules, HTTP, logging."""
import json
import logging
import os
import re
import urllib.error
import urllib.request

AGENTS_FILE = os.environ.get("KIRA_DOCS_AGENTS", "/config/docs-agents.json")
USERS_FILE = os.environ.get("KIRA_DOCS_USERS", "/config/docs-users.json")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
DOC_ID_RE = re.compile(r"^kira-[a-z0-9-]+-[0-9a-f]{24}$")
# KIRA_LANGUAGE (from env/setup.env via setup.sh): language of the texts users and the models see
LANG = os.environ.get("KIRA_LANGUAGE", "de") if os.environ.get("KIRA_LANGUAGE") in ("de", "en") else "de"


def tr(de, en):
    """The text in the language of KIRA."""
    return en if LANG == "en" else de


def setup_logging(name):
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s " + name + ": %(message)s")
    return logging.getLogger(name)


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise SystemExit(f"{name} is not set")
    return value


def load_agents(path=AGENTS_FILE):
    """docs-agents.json, written by /opt/kira/scripts/librechat-config.py:
    {"agents": {"<name>": {"label", "docs", "templates", "confidential"}},
     "access": {"agent_groups": bool, "admin_group": str, "groups": {"<role>": ["<agent>", …]},
                "rows": {"<Keycloak group>": ["<agent>", …]}, "priority": ["<group>", …]}}
    groups: what a LibreChat role shows on its own; rows: the groups of agents/groups.env (older files: groups)."""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {"agents": {}, "access": {"agent_groups": False, "admin_group": "", "groups": {}, "rows": {},
                                         "priority": []}}
    agents = {n: a for n, a in (data.get("agents") or {}).items() if NAME_RE.match(n)}
    access = data.get("access") or {}
    return {"agents": agents, "access": {"agent_groups": bool(access.get("agent_groups")),
                                         "admin_group": access.get("admin_group") or "",
                                         "groups": access.get("groups") or {},
                                         "rows": access.get("rows") or access.get("groups") or {},
                                         "priority": access.get("priority") or list(access.get("groups") or {})}}


def load_users(path=USERS_FILE):
    """docs-users.json, written by /opt/kira/scripts/builder-sync.py: {"users": {"<e-mail>": ["<agent>", …]}} – users
    whose agents do not follow from their role alone (several groups). Missing or unreadable: nobody."""
    try:
        with open(path, encoding="utf-8") as fh:
            users = json.load(fh).get("users") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return {str(k).strip().lower(): [a for a in v if isinstance(a, str)] for k, v in users.items()
            if isinstance(v, list)} if isinstance(users, dict) else {}


def role_may_use(cfg, agent, role, user="", users=None):
    """LibreChat role (MCP header {{LIBRECHAT_USER_ROLE}}) may use the documents of this agent?
    With agents per group the role is one Keycloak group of the user, ADMIN sees all; otherwise every
    logged-in user (USER/ADMIN) sees all agents. A user in several groups sees the agents of all of them: for
    those the list of builder-sync.py counts as well (users: load_users(), user: their e-mail from LibreChat)."""
    a = cfg["agents"].get(agent)
    if not a or not a.get("docs"):
        return False
    role = (role or "").strip()
    if not role:
        return False
    if role == "ADMIN":
        return True
    acc = cfg["access"]
    if not acc["agent_groups"]:
        return role == "USER"
    if agent in (acc["groups"].get(role) or []):
        return True
    return role != "USER" and agent in ((users or {}).get((user or "").strip().lower()) or [])


def groups_may_use(cfg, agent, groups):
    """Keycloak claims passed by the login service (groups – or roles user/admin without agents per group)."""
    a = cfg["agents"].get(agent)
    if not a or not a.get("docs"):
        return False
    groups = {g.strip().lstrip("/") for g in groups if g and g.strip()}
    acc = cfg["access"]
    if not acc["agent_groups"]:
        return bool(groups & {"user", "admin"})
    if acc["admin_group"] and acc["admin_group"] in groups:
        return True
    # a user in several groups sees the agents of all of them
    return any(agent in (acc["rows"].get(g) or []) for g in groups)


def http_json(method, url, body=None, token=None, timeout=60, headers=None):
    """JSON request with Bearer token; returns (status, parsed body or text)."""
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as err:
        raw = err.read()
        status = err.code
    text = raw.decode("utf-8", "replace")
    try:
        return status, json.loads(text) if text else None
    except ValueError:
        return status, text
