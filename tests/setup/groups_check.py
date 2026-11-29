#!/usr/bin/env python3
"""Agents per group on an installed /opt (after run_setup.py, profile with AGENT_GROUPS and PRIVACY_GUARD):
several groups per user and GUARD_EXEMPT_GROUP as a switch.

  python3 tests/setup/groups_check.py <repository root>

Rewrites /opt/kira/agents/groups.env, runs librechat-config.py, works out the per-user profiles with builder-sync.py
(the Keycloak memberships are given here) and merges them with LibreChat's own code (tests/librechat/merge.js, if its
node_modules are installed). Everything it changed is put back at the end."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = sys.argv[1]
KIRA = "/opt/kira"
GROUPS = f"{KIRA}/agents/groups.env"
LC_ENV = f"{KIRA}/env/librechat.env"
PLAN = f"{KIRA}/config/agent-groups.json"
DIREKT = "Bifrost Direkt"


def config(groups_env, expect_error=None):
    with open(GROUPS, "w", encoding="utf-8") as fh:
        fh.write(groups_env)
    res = subprocess.run([sys.executable, "-I", f"{KIRA}/scripts/librechat-config.py"], env=dict(os.environ, KIRA_DIR=KIRA),
                         capture_output=True, text=True)
    if expect_error:
        assert res.returncode != 0 and expect_error in res.stderr + res.stdout, (expect_error, res.stdout[-400:], res.stderr[-400:])
        return None
    assert res.returncode == 0, res.stderr[-800:]
    with open(PLAN, encoding="utf-8") as fh:
        return json.load(fh), res.stdout


def shown(lst):
    return [f"{i['name']}@{i['preset']['endpoint']}" for i in lst]


def merge(cases):
    if not os.path.isdir(f"{ROOT}/tests/librechat/node_modules/@librechat/data-schemas"):
        print("  (tests/librechat/node_modules missing – profiles not merged with LibreChat's code)")
        return
    res = subprocess.run(["node", f"{ROOT}/tests/librechat/merge.js", f"{KIRA}/config/librechat.yaml", PLAN],
                         input=json.dumps(cases), capture_output=True, text=True, cwd=f"{ROOT}/tests/librechat")
    print(res.stdout.strip())
    assert res.returncode == 0, res.stdout[-1500:] + res.stderr[-800:]


# stand-in for curl as builder-sync.py calls it: the request comes as a config on stdin, the answer is body, status, server
CURL_STUB = r"""#!/usr/bin/env python3
import json, os, re, sys, urllib.parse
url = re.search(r'^url = "(.*)"$', sys.stdin.read(), re.M).group(1)
members = json.load(open(os.environ["KIRA_STUB_MEMBERS"]))
path, _, query = url.partition("?")
if path.endswith("/protocol/openid-connect/token"):
    body = {"access_token": "t"}
elif path.endswith("/groups"):
    name = urllib.parse.parse_qs(query)["search"][0]
    body = [{"id": name, "name": name}] if name in members else []
else:
    group = path.split("/groups/")[1].split("/")[0]
    body = [{"id": sub, "email": mail, "enabled": True} for sub, mail in members[group]]
sys.stdout.write(json.dumps(body) + "\n200\nstub")
"""


def main():
    spec = importlib.util.spec_from_file_location("builder_sync", f"{KIRA}/scripts/builder-sync.py")
    sync = importlib.util.module_from_spec(spec)
    sys.argv = sys.argv[:1]
    spec.loader.exec_module(sync)

    head = "ADMIN_GROUP=kira-admins\nBUILDER_GROUP=kira-builder\nbuilder.kira-model-default=anthropic/claude-haiku-5-5\n"
    rows = ("kira-users-default=kira,intranet,writing,minutes\nkira-users-it=kira,code,security\n"
            "kira-users-min=kira,minutes\n")

    # 1. GUARD_EXEMPT=true without GUARD_EXEMPT_GROUP: an agent like any other, checked for everybody
    plan, out = config(head + rows)
    assert plan["exempt_group"] == "" and not plan["exempt_specs"] and not plan["hidden_endpoints"], plan["exempt_specs"]
    assert "security@Bifrost" in shown(plan["roles"]["kira-users-it"])
    assert DIREKT not in open(f"{KIRA}/config/librechat.yaml", encoding="utf-8").read()
    assert "GUARD_EXEMPT without effect" in out, out[-600:]

    # 2. GUARD_EXEMPT_GROUP as a switch: no agents of its own, no login group, first in the role order
    plan, out = config(head + "GUARD_EXEMPT_GROUP=kira-wo-guard\n" + rows)
    assert plan["exempt_group"] == "kira-wo-guard" and plan["exempt_specs"] == {"security": DIREKT}
    assert plan["priority"][0] == "kira-wo-guard" and "kira-wo-guard" not in plan["required"]
    assert set(plan["required"]) == set(plan["groups"]) == {"kira-users-default", "kira-users-it", "kira-users-min"}
    assert shown(plan["roles"]["kira-wo-guard"]) == ["kira@Bifrost"], shown(plan["roles"]["kira-wo-guard"])   # what all groups share
    assert shown(plan["roles"]["kira-users-it"]) == ["kira@Bifrost", "code@Bifrost", "security@Bifrost"]
    assert set(plan["hidden_endpoints"]) == set(plan["groups"]) and all(v == [DIREKT] for v in plan["hidden_endpoints"].values())
    assert all(sp["preset"]["endpoint"] != DIREKT for sp in plan["specs"])        # librechat.yaml (admins): all checked
    docs = json.load(open(f"{KIRA}/config/docs-agents.json", encoding="utf-8"))["access"]
    assert set(docs["rows"]) == set(plan["groups"]) and "kira-wo-guard" in docs["groups"]

    member_of = {
        "kira-admins": [("erik", "erik@example.org"), ("dora", "dora@example.org")],
        "kira-wo-guard": [("bernd", "bernd@example.org"), ("dora", "dora@example.org"), ("fritz", "fritz@example.org"),
                          ("gina", "gina@example.org")],
        "kira-users-default": [("anna", "anna@example.org"), ("carl", "carl@example.org")],
        "kira-users-it": [("anna", "anna@example.org"), ("bernd", "bernd@example.org")],
        "kira-users-min": [("gina", "gina@example.org")],
    }
    lists = sync.agent_lists(plan, member_of)
    # carl: one group, erik: admin, fritz: only the switch (no login) – no profile
    assert set(lists) == {"anna", "bernd", "dora", "gina"}, set(lists)
    anna = ["kira@Bifrost", "code@Bifrost", "intranet@Bifrost OpenAI", "writing@Bifrost", "minutes@Bifrost", "security@Bifrost"]
    assert sorted(shown(lists["anna"]["list"])) == sorted(anna), shown(lists["anna"]["list"])
    assert not lists["anna"]["unchecked"]
    bernd = ["kira@Bifrost", "code@Bifrost", f"security@{DIREKT}"]
    assert sorted(shown(lists["bernd"]["list"])) == sorted(bernd) and lists["bernd"]["unchecked"]
    assert f"security@{DIREKT}" in shown(lists["dora"]["list"]) and len(lists["dora"]["list"]) == len(plan["specs"])
    gina = sorted(shown(lists["gina"]["list"]))
    assert gina == ["kira@Bifrost", "minutes@Bifrost"], gina
    for v in lists.values():
        assert sum(1 for sp in v["list"] if sp.get("default")) == 1
    first = next(g for g in plan["priority"] if g in ("kira-users-default", "kira-users-it"))
    merge([
        {"name": "one group: its agents, no endpoint without the check", "role": "kira-users-it", "list": None,
         "expect": shown(plan["roles"]["kira-users-it"]), "without": [DIREKT]},
        {"name": "two groups: the agents of both, all checked", "role": first, "list": lists["anna"]["list"],
         "expect": shown(lists["anna"]["list"]), "without": [DIREKT]},
        {"name": "switch group before the profile: the shared agents", "role": "kira-wo-guard", "list": None,
         "expect": ["kira@Bifrost"]},
        {"name": "switch group: security without the check", "role": "kira-wo-guard", "list": lists["bernd"]["list"],
         "expect": shown(lists["bernd"]["list"])},
        {"name": "admin in the switch group: all agents, security without the check", "role": None,
         "list": lists["dora"]["list"], "expect": shown(lists["dora"]["list"])},
        {"name": "admin: all agents, all checked", "role": None, "list": None, "expect": shown(plan["specs"])},
        # not a member, but a profile that names the unchecked endpoint: LibreChat drops that agent
        {"name": "no member: an unchecked agent in a profile is dropped", "role": "kira-users-it",
         "list": lists["bernd"]["list"], "expect": ["kira@Bifrost", "code@Bifrost"], "without": [DIREKT]},
    ])

    # the list for the document search: who is in several groups, by e-mail – not the admins
    sync.DOCS_USERS = f"{KIRA}/config/docs-users.groups-check.json"
    try:
        sync.write_docs_users(lists, {"erik", "dora"})
        grants = json.load(open(sync.DOCS_USERS, encoding="utf-8"))["users"]
    finally:
        if os.path.exists(sync.DOCS_USERS):
            os.remove(sync.DOCS_USERS)
    assert set(grants) == {"anna@example.org", "bernd@example.org", "gina@example.org"} and "security" in grants["anna@example.org"], grants

    # the whole run against a stand-in for Keycloak (curl), without changing LibreChat (--dry-run): own agents and the
    # agent list end up in one profile
    stub = tempfile.mkdtemp(prefix="kira-kc-")
    try:
        with open(f"{stub}/members.json", "w", encoding="utf-8") as fh:
            json.dump(dict(member_of, **{"kira-builder": [("anna", "anna@example.org")],
                                         "kira-model-default": [("anna", "anna@example.org")]}), fh)
        with open(f"{stub}/curl", "w", encoding="utf-8") as fh:
            fh.write(CURL_STUB)
        os.chmod(f"{stub}/curl", 0o755)
        with open(f"{KIRA}/env/keycloak-sync.env", "w", encoding="utf-8") as fh:
            fh.write("KC_SYNC_CLIENT_ID=kira-sync\nKC_SYNC_CLIENT_SECRET=nur-im-test-kein-echter-wert\n")
        res = subprocess.run([sys.executable, "-I", f"{KIRA}/scripts/builder-sync.py", "--dry-run"], capture_output=True, text=True,
                             env=dict(os.environ, KIRA_DIR=KIRA, PATH=f"{stub}:{os.environ['PATH']}", KIRA_STUB_MEMBERS=f"{stub}/members.json"))
        assert res.returncode == 0, res.stdout[-800:] + res.stderr[-800:]
        rows_out = {ln.split(":", 1)[0].strip(): ln for ln in res.stdout.splitlines() if "→" in ln}
        assert set(rows_out) == {"anna", "bernd", "dora", "erik", "gina"}, res.stdout    # erik: admin, builder profile only
        assert "builder: Anthropic" in rows_out["anna"] and "security" in rows_out["anna"] and "without the privacy check" not in rows_out["anna"]
        assert "without the privacy check" in rows_out["bernd"] and "builder: -" in rows_out["bernd"], rows_out["bernd"]
        assert "agents: -" in rows_out["erik"] and "without the privacy check" in rows_out["dora"]
    finally:
        shutil.rmtree(stub, ignore_errors=True)

    # 3. as before this change: the group lists its agents itself – its members need no profile
    plan, _ = config(head + "GUARD_EXEMPT_GROUP=kira-users-guard-exempt\n" + rows + "kira-users-guard-exempt=security,kira,code\n")
    assert "kira-users-guard-exempt" in plan["required"] and plan["priority"][0] == "kira-users-guard-exempt"
    assert f"security@{DIREKT}" in shown(plan["roles"]["kira-users-guard-exempt"])
    assert "security@Bifrost" in shown(plan["roles"]["kira-users-it"]) and not plan["role_code"]
    lists = sync.agent_lists(plan, {"kira-users-guard-exempt": [("hans", "hans@example.org")],
                                    "kira-users-it": [("ida", "ida@example.org")]})
    assert lists == {}, lists

    # an agent without the check that all groups share: the role of the switch group still shows it checked – only the
    # profile switches the check off, so it ends with the profile
    plan, _ = config(head + "GUARD_EXEMPT_GROUP=kira-wo-guard\nkira-users-it=kira,security\nkira-users-sec=security,kira,code\n")
    assert sorted(shown(plan["roles"]["kira-wo-guard"])) == ["kira@Bifrost", "security@Bifrost"], shown(plan["roles"]["kira-wo-guard"])
    lists = sync.agent_lists(plan, {"kira-wo-guard": [("jan", "jan@example.org")], "kira-users-it": [("jan", "jan@example.org")]})
    assert sorted(shown(lists["jan"]["list"])) == ["kira@Bifrost", f"security@{DIREKT}"], shown(lists["jan"]["list"])

    # 4. the groups share no agent: members of the switch group start with a stand-in that only says so – never with an
    # agent of a group they may not be in
    plan, out = config(head + "GUARD_EXEMPT_GROUP=kira-wo-guard\nkira-users-it=code,security\nkira-users-min=minutes\n")
    assert [i["name"] for i in plan["roles"]["kira-wo-guard"]] == ["kira-setup"] and "share no agent" in out, out[-500:]
    assert all(sp["name"] != "kira-setup" for sp in plan["specs"])
    lists = sync.agent_lists(plan, {"kira-wo-guard": [("kai", "kai@example.org")], "kira-users-min": [("kai", "kai@example.org")]})
    assert shown(lists["kai"]["list"]) == ["minutes@Bifrost"], shown(lists["kai"]["list"])
    stand_in = shown(plan["roles"]["kira-wo-guard"])
    merge([{"name": "no shared agent: the stand-in until the profile is set", "role": "kira-wo-guard", "list": None,
            "expect": stand_in},
           {"name": "no shared agent: then the agents of the member's groups", "role": "kira-wo-guard",
            "list": lists["kai"]["list"], "expect": ["minutes@Bifrost"]},
           {"name": "no shared agent: other groups never see the stand-in", "role": "kira-users-min", "list": None,
            "expect": ["minutes@Bifrost"], "without": [DIREKT]}])
    config(head + "GUARD_EXEMPT_GROUP=kira-admins\n" + rows, expect_error="must not be ADMIN_GROUP")
    print("agents per group: several groups and GUARD_EXEMPT_GROUP ok")


if __name__ == "__main__":
    SYNC_ENV = f"{KIRA}/env/keycloak-sync.env"
    keep = {p: p + ".groups-check" for p in (GROUPS, LC_ENV, PLAN, SYNC_ENV, f"{KIRA}/config/librechat.yaml",
                                             f"{KIRA}/config/docs-agents.json") if os.path.exists(p)}
    for src, dst in keep.items():
        shutil.copy2(src, dst)
    try:
        # setup.sh writes this key once an agent without the check is in use – here it is only needed to exist
        with open(LC_ENV, "a", encoding="utf-8") as fh:
            fh.write('BIFROST_EXEMPT_API_KEY="sk-bf-nur-im-test-kein-echter-wert"\n')
        main()
    finally:
        if SYNC_ENV not in keep and os.path.exists(SYNC_ENV):
            os.remove(SYNC_ENV)
        for src, dst in keep.items():
            shutil.move(dst, src)
