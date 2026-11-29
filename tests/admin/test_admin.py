"""Tests of the KIRA admin interface (admin/app/kiraadmin) – invented data, no server needed.

MongoDB is replaced by mongomock (pip install mongomock). The queries against Bifrost's PostgreSQL run only if
ADMIN_TEST_PG_DSN names a throw-away database (the CI starts one); otherwise that test is skipped.
"""
import base64
import datetime
import http.client
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "admin", "app"))
os.environ.setdefault("KIRA_LANGUAGE", "de")
TMP = tempfile.mkdtemp(prefix="kiraadmin-")

from kiraadmin import audit, common, demo, settings, sources, web  # noqa: E402

UTC = datetime.timezone.utc


class AuditTests(unittest.TestCase):
    def test_chain_detects_changes(self):
        path = os.path.join(tempfile.mkdtemp(dir=TMP), "audit.jsonl")
        log = audit.AuditLog(path)
        for i in range(5):
            log.append("a@example.org", "view_chat", conversation=f"c{i}")
        self.assertEqual(log.verify(), (True, 5, None))
        self.assertEqual([e["detail"]["conversation"] for e in log.latest(2)], ["c4", "c3"])
        lines = open(path, encoding="utf-8").read().splitlines()
        changed = json.loads(lines[2])
        changed["detail"]["conversation"] = "other"
        open(path, "w", encoding="utf-8").write("\n".join(lines[:2] + [json.dumps(changed)] + lines[3:]) + "\n")
        self.assertEqual(log.verify()[::2], (False, 3))          # entry 3 was altered
        open(path, "w", encoding="utf-8").write("\n".join(lines[:1] + lines[2:]) + "\n")
        self.assertEqual(log.verify()[::2], (False, 2))          # an entry was removed

    def test_unlock_rules(self):
        d = tempfile.mkdtemp(dir=TMP)
        log = audit.AuditLog(os.path.join(d, "audit.jsonl"))
        un = audit.Unlocks(os.path.join(d, "unlocks.json"), log)
        with self.assertRaises(ValueError):
            un.grant("a@example.org", "zu kurz", "all", 30)
        with self.assertRaises(ValueError):
            un.grant("a@example.org", "x" * 30, "all", 600)
        with self.assertRaises(ValueError):
            un.grant("a@example.org", "x" * 30, "everything", 30)
        self.assertFalse(un.allows("a@example.org", conversation="c1"))
        un.grant("a@example.org", "Ticket 4711, Beschwerde prüfen", "conv:c1", 15)
        self.assertTrue(un.allows("a@example.org", conversation="c1"))
        self.assertFalse(un.allows("a@example.org", conversation="c2"))
        self.assertFalse(un.allows("b@example.org", conversation="c1"))    # belongs to one admin only
        un.grant("a@example.org", "Ticket 4712, Auskunftsersuchen", "person:Person-0a1b2c3d", 15)
        self.assertTrue(un.allows("a@example.org", conversation="c9", person="Person-0a1b2c3d"))
        rows = json.load(open(un.path))
        rows[0]["until"] = "2000-01-01T00:00:00+00:00"            # expired
        json.dump(rows, open(un.path, "w"))
        self.assertFalse(un.allows("a@example.org", conversation="c1"))
        self.assertEqual(un.end("a@example.org"), 1)
        self.assertEqual([e["action"] for e in log.entries()], ["unlock", "unlock", "unlock_end"])
        self.assertIn("Ticket 4711", open(log.path, encoding="utf-8").read())


class FormatTests(unittest.TestCase):
    def test_numbers_and_times(self):
        self.assertEqual(common.fmt_num(1234567.891, 2), "1.234.567,89")
        self.assertEqual(common.fmt_usd(0.5), "0,50 $")
        ts = common.parse_ts("2026-11-29T12:00:01.123456789Z")
        self.assertEqual((ts.second, ts.microsecond, ts.utcoffset()), (1, 123456, datetime.timedelta(0)))
        self.assertIsNone(common.parse_ts("gestern"))
        p = common.Pseudonyms("s1")
        self.assertEqual(p.of("Anna@Example.org"), p.of(" anna@example.org"))
        self.assertNotEqual(p.of("anna@example.org"), common.Pseudonyms("s2").of("anna@example.org"))


class Site:
    """The web server with invented data and real login headers."""

    def __init__(self):
        self.demo = demo.Demo(days=40, seed=3)
        self.state = tempfile.mkdtemp(dir=TMP)
        self.app = web.App(self.demo.status, self.demo.bifrost, self.demo.chats, self.state, "test-secret",
                           ["kira-admins"], ["kira-pruefer"])
        self.server = web.serve(self.app, 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def request(self, method, path, user="chef@example.org", groups="kira-admins", form=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        headers = {}
        if user:
            headers.update({"X-Auth-Request-Email": user, "X-Auth-Request-Groups": groups})
        body = None
        if form is not None:
            body = urllib.parse.urlencode(form)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request(method, path, body=body, headers=headers)
        res = conn.getresponse()
        text = res.read().decode("utf-8", "replace")
        conn.close()
        return res.status, dict(res.getheaders()), text


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = Site()
        cls.emails = [p["email"] for p in cls.site.demo.people.values()]

    def actions(self):
        return [e["action"] for e in self.site.app.audit.entries()]

    def test_login_and_roles(self):
        s = self.site
        self.assertEqual(s.request("GET", "/", user=None)[0], 401)
        self.assertEqual(s.request("GET", "/", groups="kira-users-all")[0], 403)
        self.assertIn("forbidden", self.actions())
        self.assertEqual(s.request("GET", "/", groups="/kira-admins,other")[0], 200)
        status, _, text = s.request("GET", "/", user="pruefung@example.org", groups="kira-pruefer")
        self.assertEqual(status, 200)
        self.assertIn("Prüfer", text)
        self.assertEqual(s.request("GET", "/health", user=None)[0], 200)
        self.assertEqual(s.request("GET", "/static/app.css", user=None)[0], 200)
        self.assertEqual(s.request("GET", "/static/../web.py", user=None)[0], 404)
        self.assertEqual(s.request("GET", "/nothing")[0], 404)

    def test_findings_count_messages_not_titles(self):
        """Every new chat causes a second checked request for its title – counted are the messages."""
        import datetime
        demo, kept = self.site.demo, self.site.demo.events
        ts = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)
        base = {"ts": ts, "mode": "inform", "categories": [], "failed": False, "ms": 200}
        demo.events = [dict(base, decision=d, endpoint=kind, categories=["illegal"] if d == "refuse" else [])
                       for d in ("external", "external", "external", "refuse") for kind in ("chat", "title")]
        try:
            text = self.site.request("GET", "/findings?d=1")[2]
        finally:
            demo.events = kept
        tiles = dict(re.findall(r'tile-label">([^<]+)</p><p class="tile-value">([^<]+)<', text))
        self.assertEqual(tiles.get("Geprüfte Nachrichten"), "4", tiles)
        self.assertEqual(tiles.get("Abgelehnt"), "1", tiles)
        self.assertIn("dazu 4 Chat-Titel", text)
        self.assertIn("Chat-Titel (automatisch)", text)           # the refused title is still listed, marked as such
        # filter of the list: by category, decision and kind; unknown values are ignored
        demo.events = [dict(base, decision="refuse", endpoint="chat", categories=["illegal"]),
                       dict(base, decision="local", endpoint="chat", categories=["iban", "email"]),
                       dict(base, decision="refuse", endpoint="title", categories=["Violent"])]
        try:
            rows = lambda q: re.findall(r"<tr><td>[^<]+</td><td>.*?</tr>", self.site.request("GET", "/findings?d=1" + q)[2], re.S)  # noqa: E731
            self.assertEqual(len(rows("")), 3)
            self.assertEqual(len(rows("&cat=illegal")), 1)
            self.assertIn("illegal", rows("&cat=illegal")[0])
            self.assertEqual(len(rows("&dec=refuse")), 2)
            self.assertEqual(len(rows("&dec=refuse&kind=chat")), 1)
            self.assertEqual(len(rows("&cat=iban&dec=refuse")), 0)
            self.assertEqual(len(rows("&cat=%3Cscript%3E&dec=x")), 3)
            page = self.site.request("GET", "/findings?d=1&cat=illegal")[2]
            self.assertIn('<option value="illegal" selected>', page)
            self.assertIn("Filter aufheben", page)
            self.assertNotIn("<script>", page)
            # a finding only in an agent's own documents (not checked): listed as sent out, with where it was found
            demo.events.append(dict(base, decision="external", endpoint="chat", categories=[], docs=["iban", "name"]))
            self.assertEqual(len(rows("")), 4)
            self.assertIn("in Dokumenten des Agenten: iban, name", rows("&cat=name")[0])
            self.assertIn("Nach außen gesendet", rows("&cat=name")[0])
            # … and by day inside the period of the page: from, to, both (in either order); other values are ignored
            from kiraadmin.common import local
            old = ts - datetime.timedelta(days=3)
            demo.events = [dict(base, decision="refuse", endpoint="chat", categories=["illegal"]),
                           dict(base, ts=old, decision="local", endpoint="chat", categories=["iban"])]
            rows = lambda q: re.findall(r"<tr><td>[^<]+</td><td>.*?</tr>", self.site.request("GET", "/findings?d=7" + q)[2], re.S)  # noqa: E731
            new_day, old_day = local(ts).date().isoformat(), local(old).date().isoformat()
            self.assertEqual(len(rows("")), 2)
            self.assertEqual(len(rows(f"&from={new_day}")), 1)
            self.assertIn("illegal", rows(f"&from={new_day}")[0])
            self.assertIn("iban", rows(f"&to={old_day}")[0])
            self.assertEqual(len(rows(f"&from={old_day}&to={old_day}")), 1)
            self.assertEqual(len(rows(f"&from={new_day}&to={old_day}")), 2)             # swapped: the whole span
            self.assertEqual(len(rows(f"&from={new_day}&dec=local")), 0)
            self.assertEqual(len(rows("&from=2001-01-01&to=kaputt")), 2)
            page = self.site.request("GET", f"/findings?d=7&from={new_day}")[2]
            self.assertIn(f'name="from" min=', page)
            self.assertIn(f'value="{new_day}"', page)
            self.assertIn("Filter aufheben", page)
        finally:
            demo.events = kept

    def test_pages_show_no_names_without_unlock(self):
        for path in ("/", "/operations", "/costs", "/usage", "/findings", "/requests", "/chats", "/audit", "/access",
                     "/costs?d=7", "/usage?d=90", "/requests?s=error", "/costs?csv=person", "/costs?csv=day"):
            status, headers, text = self.site.request("GET", path, user="leser@example.org", groups="kira-pruefer")
            self.assertEqual(status, 200, path)
            self.assertIn("default-src 'none'", headers.get("Content-Security-Policy", ""), path)
            for email in self.emails:
                self.assertNotIn(email, text, path)
            for name in demo.NAMES + demo.QUESTIONS:
                self.assertNotIn(name[:25], text, path)

    def test_unlock_flow(self):
        s = self.site
        admin = "aufsicht@example.org"
        conv = s.demo.convs[0]
        email = s.demo.people[conv["user"]]["email"]
        pseud = s.app.pseudo.of(email)
        status, headers, _ = s.request("GET", f"/chats/{conv['id']}", user=admin)
        self.assertEqual(status, 303)                                     # no unlock: to the form, logged
        self.assertTrue(headers["Location"].startswith("/unlock?scope=conv:"))
        self.assertIn("denied", self.actions())
        _, _, form = s.request("GET", headers["Location"], user=admin)
        token = re.search(r'name="csrf" value="([0-9a-f]+)"', form).group(1)
        base = {"scope": f"conv:{conv['id']}", "minutes": "15", "back": conv["id"], "person": pseud}
        self.assertEqual(s.request("POST", "/unlock", user=admin, form=dict(base, reason="Ticket 1: Prüfung der Beschwerde", csrf="0" * 32))[0], 403)
        status, _, text = s.request("POST", "/unlock", user=admin, form=dict(base, reason="kurz", csrf=token))
        self.assertEqual(status, 400)
        self.assertIn("mindestens", text)
        # an auditor cannot unlock, another admin's token does not work
        other = s.app.csrf("leser@example.org")
        self.assertEqual(s.request("POST", "/unlock", user="leser@example.org", groups="kira-pruefer",
                                   form=dict(base, reason="Ticket 1: Prüfung der Beschwerde", csrf=other))[0], 403)
        status, headers, _ = s.request("POST", "/unlock", user=admin,
                                       form=dict(base, reason="Ticket 1: Prüfung der Beschwerde", csrf=token))
        self.assertEqual((status, headers["Location"]), (303, f"/chats/{conv['id']}"))
        status, _, text = s.request("GET", f"/chats/{conv['id']}", user=admin)
        self.assertEqual(status, 200)
        self.assertIn(email, text)
        self.assertIn("Klartext ist freigeschaltet", text)
        self.assertIn(common.tr("Gern. Hier ist ein Vorschlag", ""), text)
        # the unlock covers this conversation only, and only this admin
        other_conv = next(c for c in s.demo.convs if c["user"] != conv["user"])
        self.assertEqual(s.request("GET", f"/chats/{other_conv['id']}", user=admin)[0], 303)
        self.assertEqual(s.request("GET", f"/chats/{conv['id']}", user="chef@example.org")[0], 303)
        _, _, costs = s.request("GET", "/costs", user=admin)
        self.assertNotIn(email, costs)
        last = [e for e in s.app.audit.entries() if e["actor"] == admin]
        self.assertEqual([e["action"] for e in last], ["denied", "unlock", "view_chat", "denied"])
        self.assertEqual(last[1]["detail"]["reason"], "Ticket 1: Prüfung der Beschwerde")
        self.assertEqual(last[2]["detail"]["person"], pseud)
        # unlock everything: names appear and that is logged; ending it hides them again
        s.request("POST", "/unlock", user=admin, form={"scope": "all", "minutes": "15", "csrf": token,
                                                       "reason": "Ticket 2: Auswertung für die Geschäftsführung"})
        _, _, costs = s.request("GET", "/costs", user=admin)
        self.assertIn(email, costs)
        self.assertIn("view_names", self.actions())
        _, _, export = s.request("GET", "/costs?csv=person", user=admin)
        self.assertIn(email, export)
        self.assertEqual([e for e in s.app.audit.entries() if e["action"] == "export"][-1]["detail"]["names"], True)
        # two unlocks: the button of one ends that one only – and never the unlock of another admin
        s.request("POST", "/unlock", user=admin, form={"csrf": token, "scope": "person:Person-0000aaaa", "minutes": "15",
                                                       "reason": "Ticket 3: Rückfrage zu einer einzelnen Person"})
        mine = s.app.unlocks.active(admin)
        self.assertGreaterEqual(len(mine), 2)
        page = s.request("GET", "/costs", user=admin)[2]
        self.assertEqual(sorted(re.findall(r'name="id" value="([0-9a-f]{12})"', page)), sorted(u["id"] for u in mine))
        other = s.app.unlocks.grant("zweite@example.org", "Ticket 4: anderer Admin, andere Freischaltung", "all", 15)
        single = next(u for u in mine if u["scope"].startswith("person:"))
        self.assertEqual(s.request("POST", "/unlock/end", user=admin, form={"csrf": token, "id": single["id"]})[0], 303)
        self.assertEqual([u["id"] for u in s.app.unlocks.active(admin)], [u["id"] for u in mine if u["id"] != single["id"]])
        self.assertIn(email, s.request("GET", "/costs", user=admin)[2])
        s.request("POST", "/unlock/end", user=admin, form={"csrf": token, "id": other["id"]})      # not mine: stays
        s.request("POST", "/unlock/end", user=admin, form={"csrf": token})                         # no id: nothing ends
        self.assertEqual(len(s.app.unlocks.active(admin)), len(mine) - 1)
        self.assertEqual(len(s.app.unlocks.active("zweite@example.org")), 1)
        for rest in s.app.unlocks.active(admin):
            self.assertEqual(s.request("POST", "/unlock/end", user=admin, form={"csrf": token, "id": rest["id"]})[0], 303)
        self.assertEqual(s.app.unlocks.active(admin), [])
        self.assertNotIn(email, s.request("GET", "/costs", user=admin)[2])
        self.assertTrue(s.app.audit.verify()[0])
        self.assertIn("Prüfsummen stimmen", s.request("GET", "/audit", user=admin)[2])

    def test_source_failure_is_a_note(self):
        class Broken:
            def __getattr__(self, name):
                def fail(*a, **k):
                    raise RuntimeError("db down: password=geheim")
                return fail
        app = web.App(self.site.demo.status, Broken(), Broken(), tempfile.mkdtemp(dir=TMP), "s", ["kira-admins"], [])
        server = web.serve(app, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
        for path in ("/", "/costs", "/usage", "/chats", "/requests"):
            conn.request("GET", path, headers={"X-Auth-Request-Email": "a@example.org", "X-Auth-Request-Groups": "kira-admins"})
            res = conn.getresponse()
            text = res.read().decode()
            self.assertEqual(res.status, 200, path)
            self.assertIn("nicht erreichbar", text, path)
            self.assertNotIn("geheim", text, path)
        web.Handler.app = self.site.app
        server.shutdown()


class ManageTests(unittest.TestCase):
    """Agents, groups and models: forms become change requests that the host side (admin-apply.py) accepts."""

    @classmethod
    def setUpClass(cls):
        cls.site = Site()
        spec = importlib.util.spec_from_file_location("admin_apply", os.path.join(ROOT, "kira", "scripts", "admin-apply.py"))
        cls.apply = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.apply)
        cls.admin = "verwaltung@example.org"
        cls.token = cls.site.app.csrf(cls.admin)

    def post(self, path, fields, **kw):
        return self.site.request("POST", path, user=kw.pop("user", self.admin), form=dict(fields, csrf=kw.pop("csrf", self.token)), **kw)

    def confirm(self, page):
        """Press "apply" on a confirmation page; returns the request the host will read."""
        payload = re.search(r'name="payload" value="([^"]+)"', page).group(1)
        sig = re.search(r'name="sig" value="([0-9a-f]+)"', page).group(1)
        before = set(os.listdir(self.site.app.queue.pending_dir)) if os.path.isdir(self.site.app.queue.pending_dir) else set()
        status, headers, _ = self.post("/changes/submit", {"payload": payload, "sig": sig})
        self.assertEqual((status, headers["Location"]), (303, "/changes"))
        new = set(os.listdir(self.site.app.queue.pending_dir)) - before
        self.assertEqual(len(new), 1)
        req = json.load(open(os.path.join(self.site.app.queue.pending_dir, new.pop()), encoding="utf-8"))
        self.apply.validate(req)                                  # the host accepts what the interface builds
        return req

    def test_pages_and_roles(self):
        for path in ("/agents", "/agents/edit?f=20-code", "/agents/edit", "/groups", "/models", "/changes"):
            self.assertEqual(self.site.request("GET", path, user=self.admin)[0], 200, path)
        self.assertEqual(self.site.request("GET", "/agents/edit?f=99-nope", user=self.admin)[0], 404)
        # the explanations of the two searches follow the installation: with documents per agent the search across
        # all of Onyx is not offered
        from kiraadmin import manage
        hint = dict((k, h) for k, _, h in manage.FLAGS)
        self.assertIn("Braucht Onyx", manage.flag_hint("INTRANET", hint["INTRANET"], {"DOCS_ENABLED": "false"}))
        on, off = {"DOCS_ENABLED": "true"}, {"DOCS_ENABLED": "false"}
        self.assertIn("erscheint dieser Agent nicht", manage.flag_hint("INTRANET", hint["INTRANET"], on))
        # … and its switch is not shown at all – unless it alone would keep the agent out of KIRA
        self.assertTrue(manage.flag_hidden("INTRANET", {"INTRANET": "true", "DOCS": "true"}, on))
        self.assertTrue(manage.flag_hidden("INTRANET", {}, on))
        self.assertFalse(manage.flag_hidden("INTRANET", {"INTRANET": "true", "DOCS": "false"}, on))
        self.assertFalse(manage.flag_hidden("INTRANET", {"INTRANET": "true", "DOCS": "true"}, off))
        self.assertFalse(manage.flag_hidden("DOCS", {"INTRANET": "true"}, on))
        self.assertIn("Wirkt erst", manage.flag_hint("DOCS", hint["DOCS"], {}))
        self.assertNotIn("Wirkt erst", manage.flag_hint("DOCS", hint["DOCS"], {"DOCS_ENABLED": "true"}))
        # auditors read, but cannot open the editor or send a change
        self.assertEqual(self.site.request("GET", "/agents", user="leser@example.org", groups="kira-pruefer")[0], 200)
        self.assertEqual(self.site.request("GET", "/agents/edit?f=20-code", user="leser@example.org", groups="kira-pruefer")[0], 303)
        for path in ("/agents/save", "/groups/save", "/models/save", "/changes/submit", "/changes/revert", "/agents/delete"):
            status = self.post(path, {"x": "1"}, user="leser@example.org", groups="kira-pruefer", csrf=self.site.app.csrf("leser@example.org"))[0]
            self.assertEqual(status, 403, path)
        self.assertEqual(self.post("/agents/save", {"_file": "20-code"}, csrf="0" * 32)[0], 403)

    def test_agent_icon(self):
        """Upload and "create from the title": the form builds the operations; a wrong upload stays on the page."""
        import base64
        fields = {"_file": "20-code", "TITLE": "Code", "DESCRIPTION": "Hilft beim Programmieren", "MODEL": "anthropic/claude-opus-5-5",
                  "ICON": "20-code.svg", "CODE": "true", "ENABLED": "true", "_md": "Du bist Code und hilfst beim Programmieren.\n", "_md_en": ""}
        ops_of = lambda page: json.loads(base64.b64decode(re.search(r'name="payload" value="([^"]+)"', page).group(1)))["ops"]  # noqa: E731
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 200).decode()
        page = self.post("/agents/save", dict(fields, _icon_data=png, _icon_type="image/png"))[2]
        ops = {op.get("path") or op["op"]: op for op in ops_of(page)}
        self.assertEqual(ops["kira/agents/20-code.png"], {"op": "image", "path": "kira/agents/20-code.png", "data": png})
        self.assertIn("ICON=20-code.png\n", ops["kira/agents/20-code.env"]["text"])
        self.apply.validate({"id": "0" * 16, "actor": "a", "title": "t", "ops": list(ops.values())})
        for bad in (dict(_icon_data=png, _icon_type="image/svg+xml"), dict(_icon_data=base64.b64encode(b"<svg/>").decode(), _icon_type="image/png"),
                    dict(_icon_data="not base64!", _icon_type="image/png"), dict(_icon_data=png, _icon_type="image/png", _icon_generate="true")):
            page = self.post("/agents/save", dict(fields, **bad))[2]
            self.assertNotIn('name="payload"', page, bad)
        page = self.post("/agents/save", dict(fields, _icon_generate="true"))[2]
        self.assertIn("aus dem Titel erzeugt", page)
        ops = ops_of(page)
        self.assertIn({"op": "icon", "file": "20-code", "title": "Code", "description": "Hilft beim Programmieren"}, ops)
        self.assertIn("ICON=20-code.svg\n", ops[0]["text"])
        self.apply.validate({"id": "0" * 16, "actor": "a", "title": "t", "ops": ops})
        # the interface shows the icons the server reported – as images, nothing else
        status, headers, body = self.site.request("GET", "/agent-icon/20-code.svg", user=self.admin)
        self.assertEqual((status, headers["Content-Type"]), (200, "image/svg+xml"))
        self.assertIn("sandbox", headers["Content-Security-Policy"])
        self.assertEqual(self.site.request("GET", "/agent-icon/../web.py", user=self.admin)[0], 404)
        self.assertEqual(self.site.request("GET", "/agent-icon/20-code.svg", user=None)[0], 401)
        self.assertIn('src="/agent-icon/20-code.svg"', self.site.request("GET", "/agents", user=self.admin)[2])

    def test_access_and_budgets(self):
        """External services and budgets: the forms build what admin-apply.py accepts; the key is shown once and logged nowhere."""
        import base64
        reader = {"user": "leser@example.org", "groups": "kira-pruefer"}
        status, _, page = self.site.request("GET", "/access", user=self.admin)
        self.assertEqual(status, 200)
        self.assertIn("Externer Dienst: automation", page)
        self.assertNotRegex(page, r"sk-bf-[A-Za-z0-9_-]")
        self.assertEqual(self.site.request("GET", "/access", **reader)[0], 200)
        for path in ("/access/save", "/access/add", "/access/remove"):
            self.assertEqual(self.post(path, {"name": "x"}, csrf=self.site.app.csrf(reader["user"]), **reader)[0], 403, path)
        # wrong input stays on the page, nothing is queued
        for fields, text in (({"name": "onyx", "day": "1", "month": "2"}, "gibt es schon"), ({"name": "automation", "day": "1", "month": "2"}, "gibt es schon"),
                             ({"name": "a b!", "day": "1", "month": "2"}, "Kleinbuchstaben"), ({"name": "crm", "day": "9", "month": "2"}, "kleiner"),
                             ({"name": "crm", "day": "x", "month": "2"}, "Betrag")):
            page = self.post("/access/add", fields)[2]
            self.assertIn(text, page, fields)
            self.assertNotIn('name="payload"', page)
        page = self.post("/access/add", {"name": "CRM Tool", "day": "2,5", "month": "30"})[2]
        ops = json.loads(base64.b64decode(re.search(r'name="payload" value="([^"]+)"', page).group(1)))["ops"]
        self.assertEqual({k: v for k, v in ops[0].items() if k != "key"},
                         {"op": "service", "action": "add", "name": "crm-tool", "day": "2.5", "month": "30"})
        key = ops[0]["key"]
        self.assertRegex(key, r"^sk-bf-[0-9a-f]{48}$")
        self.assertIn(f'value="{key}"', page)                                # shown once, on this page
        # an existing key: accepted in the right form only, and neither the form nor the confirmation shows it
        own = "sk-bf-" + "Ab3_" * 6 + "-zz9"
        bad = self.post("/access/add", {"name": "crm", "day": "1", "month": "2", "key": "geheim-" + "x" * 20})[2]
        self.assertIn("sk-bf-", bad)
        self.assertNotIn('name="payload"', bad)
        self.assertNotIn("geheim-", bad)
        mine = self.post("/access/add", {"name": "crm", "day": "1", "month": "2", "key": f" {own} "})[2]
        op = json.loads(base64.b64decode(re.search(r'name="payload" value="([^"]+)"', mine).group(1)))["ops"][0]
        self.assertEqual((op["key"], op["own"]), (own, True))
        self.assertNotIn(own, mine)
        self.assertIn("…-zz9", mine)
        sig = re.search(r'name="sig" value="([0-9a-f]+)"', page).group(1)
        payload = re.search(r'name="payload" value="([^"]+)"', page).group(1)
        self.assertEqual(self.post("/changes/submit", {"payload": payload, "sig": sig})[0], 303)
        self.assertNotIn(key, json.dumps(list(self.site.app.audit.entries())))
        self.assertNotIn(key, self.site.request("GET", "/changes", user=self.admin)[2])
        self.assertNotIn(key, self.site.request("GET", "/audit", user=self.admin)[2])
        # budgets: only what changed becomes an operation
        page = self.post("/access/save", {"b_budget-librechat-1M": "250", "b_budget-librechat-1w": "60", "b_budget-onyx-1d": "2,00"})[2]
        ops = json.loads(base64.b64decode(re.search(r'name="payload" value="([^"]+)"', page).group(1)))["ops"]
        self.assertEqual(ops, [{"op": "budget", "id": "budget-librechat-1M", "limit": "250"}])
        self.assertIn("Es hat sich nichts geändert", self.post("/access/save", {"b_budget-librechat-1M": "200"})[2])
        self.assertIn("Betrag", self.post("/access/save", {"b_budget-librechat-1M": "0"})[2])
        page = self.post("/access/remove", {"name": "automation"})[2]
        ops = json.loads(base64.b64decode(re.search(r'name="payload" value="([^"]+)"', page).group(1)))["ops"]
        self.assertEqual(ops, [{"op": "service", "action": "remove", "name": "automation"}])
        self.assertIn("gibt es nicht", self.post("/access/remove", {"name": "librechat"})[2])

    def test_agent_change(self):
        fields = {"_file": "20-code", "TITLE": "Code und Skripte", "DESCRIPTION": "Hilft beim Programmieren", "MODEL": "anthropic/claude-sonnet-5-5",
                  "TEMPERATURE": "0,3", "ICON": "20-code.svg", "CODE": "true", "ENABLED": "true",
                  "_md": "Du bist Code.\r\nNutze $HOME und `ls` nur als Beispiel, nie \"wirklich\".\r\n", "_md_en": ""}
        status, _, page = self.post("/agents/save", dict(fields, TITLE='Code "X"'))
        self.assertEqual(status, 200)
        self.assertIn("ohne Anführungszeichen", page)                                         # form error, nothing queued
        self.assertIn("Hilft beim Programmieren", page)                                       # the input is kept
        status, _, page = self.post("/agents/save", dict(fields, MODEL="bad model"))
        self.assertIn("Modell wählen", page)
        status, _, page = self.post("/agents/save", dict(fields, CONFIDENTIAL="true", GUARD_EXEMPT="true"))
        self.assertIn("schließen sich aus", page)
        status, _, page = self.post("/agents/save", fields)
        self.assertIn("Das ändert sich", page)
        self.assertIn("+MODEL=anthropic/claude-sonnet-5-5", page)
        self.assertIn("-MODEL=anthropic/claude-opus-5-5", page)
        # "do not check documents in its own folder" is on unless the file says otherwise: the form shows it ticked,
        # leaving it ticked changes nothing, switching it off is written down
        self.assertIn("+DOCS_UNCHECKED=false", page)
        self.assertNotIn("DOCS_UNCHECKED", self.post("/agents/save", dict(fields, DOCS_UNCHECKED="true"))[2])
        self.assertRegex(self.site.request("GET", "/agents/edit?f=20-code", user=self.admin)[2], r'name="DOCS_UNCHECKED" value="true"[^>]* checked')
        req = self.confirm(page)
        ops = {op["path"]: op for op in req["ops"]}
        self.assertEqual(sorted(ops), ["kira/agents/20-code.env", "kira/agents/20-code.md"])
        env = ops["kira/agents/20-code.env"]["text"]
        self.assertIn('TITLE="Code und Skripte"\n', env)
        self.assertIn("TEMPERATURE=0.3\n", env)
        self.assertIn("WEB_SEARCH=false\n", env)                                             # unticked
        self.assertIn("NAME=code\n", env)                                                    # the name cannot be changed by the form
        self.assertEqual(ops["kira/agents/20-code.md"]["text"].count("\r"), 0)
        self.assertEqual((req["actor"], req["title"]), (self.admin, "Agent code geändert"))
        last = [e for e in self.site.app.audit.entries() if e["action"] == "change"][-1]
        self.assertEqual((last["actor"], last["detail"]["id"]), (self.admin, req["id"]))
        self.assertIn("wartet auf den Server", self.site.request("GET", "/changes", user=self.admin)[2])
        # a changed payload is not accepted
        payload = re.search(r'name="payload" value="([^"]+)"', page).group(1)
        forged = base64.b64encode(json.dumps({"title": "x", "ops": [{"op": "delete", "path": "kira/agents/10-kira.env"}]}).encode()).decode()
        sig = re.search(r'name="sig" value="([0-9a-f]+)"', page).group(1)
        self.assertEqual(self.post("/changes/submit", {"payload": forged, "sig": sig})[0], 404)
        self.assertEqual(self.post("/changes/submit", {"payload": payload, "sig": sig}, user="chef@example.org",
                                   csrf=self.site.app.csrf("chef@example.org"))[0], 404)       # signed for another admin

    def test_new_and_deleted_agent(self):
        new = {"_number": "70", "NAME": "vertrieb", "TITLE": "Vertrieb", "DESCRIPTION": "", "MODEL": "openai/gpt-6.1-sol", "TEMPERATURE": "",
               "ICON": "", "ENABLED": "true", "_md": "Du unterstützt den Vertrieb der Beispiel-Organisation.", "_md_en": "You support sales."}
        self.assertIn("gibt es schon", self.post("/agents/save", dict(new, NAME="code"))[2])
        self.assertIn("zwei Ziffern", self.post("/agents/save", dict(new, NAME="Vertrieb!"))[2])
        req = self.confirm(self.post("/agents/save", new)[2])
        self.assertEqual(sorted(op["path"] for op in req["ops"]),
                         ["kira/agents/70-vertrieb.en.md", "kira/agents/70-vertrieb.env", "kira/agents/70-vertrieb.md"])
        req = self.confirm(self.post("/agents/delete", {"_file": "30-intranet"})[2])
        self.assertEqual([(op["op"], op["path"]) for op in req["ops"]][:2],
                         [("delete", "kira/agents/30-intranet.env"), ("delete", "kira/agents/30-intranet.md")])
        groups = next(op for op in req["ops"] if op["path"] == "kira/agents/groups.env")["text"]
        self.assertNotIn("intranet", groups)                                                  # removed from every group too
        self.assertIn("kira-users-default=kira,writing,minutes", groups)

    def test_groups_and_models(self):
        base = {"rows": "3", "g0": "kira-users-default", "g1": "kira-users-it", "g2": "kira-users-neu", "admin": "kira-admins", "exempt": "",
                "builder": "kira-builder", "model_groups": "kira-model-default=anthropic/claude-haiku-5-5,openai/gpt-6-luna\n"}
        body = urllib.parse.urlencode(list(base.items()) + [("a0", "kira"), ("a0", "writing"), ("a1", "kira"), ("a1", "code"),
                                                            ("a2", "kira"), ("a2", "gibtsnicht"), ("csrf", self.token)])
        conn = http.client.HTTPConnection("127.0.0.1", self.site.port, timeout=20)
        conn.request("POST", "/groups/save", body=body, headers={"Content-Type": "application/x-www-form-urlencoded",
                     "X-Auth-Request-Email": self.admin, "X-Auth-Request-Groups": "kira-admins"})
        page = conn.getresponse().read().decode()
        req = self.confirm(page)
        text = req["ops"][0]["text"]
        self.assertIn("kira-users-default=kira,writing\nkira-users-it=kira,code\nkira-users-neu=kira\n", text)   # unknown agent dropped
        self.assertIn("BUILDER_GROUP=kira-builder\nbuilder.kira-model-default=anthropic/claude-haiku-5-5,openai/gpt-6-luna\n", text)
        self.assertIn("keinen Agenten", self.post("/groups/save", dict(base, rows="1"))[2])
        self.assertIn("Modellgruppe", self.post("/groups/save", dict(base, rows="1", a0="kira", model_groups="x=kein modell"))[2])
        # own agents: the builder group and at least one model group belong together
        self.assertIn("keine Modellgruppe", self.post("/groups/save", dict(base, rows="1", a0="kira", model_groups=""))[2])
        self.assertIn("nur zusammen", self.post("/groups/save", dict(base, rows="1", a0="kira", builder=""))[2])
        self.assertIn('name="payload"', self.post("/groups/save", dict(base, rows="1", a0="kira", builder="", model_groups=""))[2])
        # the group without the check is a switch: no row needed, but not the admins' group
        page = self.post("/groups/save", dict(base, rows="1", a0="kira", exempt="kira-wo-guard"))[2]
        self.assertIn("GUARD_EXEMPT_GROUP=kira-wo-guard\n", self.confirm(page)["ops"][0]["text"])
        self.assertIn('name="payload"', self.post("/groups/save", dict(base, rows="1", a0="kira", exempt="kira-users-default"))[2])
        page = self.post("/groups/save", dict(base, rows="1", a0="kira", exempt="Kira-Admins"))[2]
        self.assertIn("nicht die Gruppe der Admins", page)
        self.assertNotIn('name="payload"', page)
        models = {"ANTHROPIC_MODELS": "claude-sonnet-5-5\nclaude-opus-5-5\nclaude-haiku-5-5\nclaude-sonnet-6", "OPENAI_MODELS": "gpt-6-astra gpt-6.1-sol gpt-6.1-terra gpt-6-luna",
                  "SMALL_MODEL": "anthropic/claude-haiku-5-5", "DEFAULT_FALLBACKS": "anthropic/claude-sonnet-5-5=openai/gpt-6.1-sol\nopenai/gpt-6.1-sol=anthropic/claude-sonnet-5-5",
                  "MODEL_PRICES": "claude-haiku-5-5=0.1/0.5\nclaude-sonnet-5-5=2/10\ngpt-6.1-sol=2/10", "MODEL_REPLACEMENTS": "",
                  "MODEL_FALLBACKS": "anthropic/claude-sonnet-6=openai/gpt-6.1-sol", "AZURE_FALLBACK_OUT": "true"}
        req = self.confirm(self.post("/models/save", models)[2])
        self.assertEqual(req["ops"][0]["path"], "kira/env/models.env")
        self.assertIn('ANTHROPIC_MODELS="claude-sonnet-5-5 claude-opus-5-5 claude-haiku-5-5 claude-sonnet-6"\n', req["ops"][0]["text"])
        self.assertNotIn("OPENAI_MODELS", req["ops"][0]["text"])                              # unchanged values stay defaults
        self.assertEqual(req["ops"][1], {"op": "setenv", "values": {"MODEL_FALLBACKS": "anthropic/claude-sonnet-6=openai/gpt-6.1-sol"}})
        self.assertIn("Modell=Wert", self.post("/models/save", dict(models, MODEL_PRICES="claude=teuer"))[2])
        unchanged = dict(models, ANTHROPIC_MODELS="claude-sonnet-5-5 claude-opus-5-5 claude-haiku-5-5", MODEL_FALLBACKS="")
        self.assertIn("nichts geändert", self.post("/models/save", unchanged)[2])


class SettingsTests(unittest.TestCase):
    """The settings page: one description for the form, the checks and the host side."""

    @classmethod
    def setUpClass(cls):
        ManageTests.setUpClass.__func__(cls)

    post, confirm = ManageTests.post, ManageTests.confirm

    def test_every_section_renders_and_protected_fields_are_locked(self):
        schema = settings.load()
        keys = [f["key"] for s in schema["sections"] for f in s["fields"]]
        self.assertEqual(len(keys), len(set(keys)))
        for s in schema["sections"]:
            status, _, page = self.site.request("GET", f"/settings?s={s['id']}", user=self.admin)
            self.assertEqual(status, 200, s["id"])
            for f in s["fields"]:
                self.assertIn(f'name="{f["key"]}"', page)
        page = self.site.request("GET", "/settings?s=privacy", user=self.admin)[2]
        self.assertRegex(page, r'name="LAN_BLOCK" value="true" checked disabled')
        self.assertNotIn("sk-ant", page)

    def test_change_becomes_a_request_the_host_accepts(self):
        base = {"_section": "use", "LOGIN_DURATION": "12h", "AGENT_GROUPS": "true", "MESSAGE_LIMIT": "30", "CHAT_RETENTION": "90d"}
        page = self.post("/settings/save", dict(base, MESSAGE_LIMIT="viele", PRIVACY_URL="intranet/datenschutz"))[2]
        self.assertIn("eine Zahl von 0 bis 1000", page)
        self.assertIn("eine Adresse mit https://", page)
        self.assertIn('value="12h"', page)                                                    # the input is kept
        req = self.confirm(self.post("/settings/save", base)[2])
        self.assertEqual(req["ops"], [{"op": "settings", "values": {"LOGIN_DURATION": "12h", "MESSAGE_LIMIT": "30"}}])   # only what changed
        # a switch with its fields and a key; the key is not shown and not in the audit log
        page = self.post("/settings/save", {"_section": "monitoring", "SLACK": "true", "UPTIME_KUMA": "true",
                                            "secret_KUMA_HEALTH": "https://kuma.example.org/api/push/abc123", "secret_SLACK_URL": ""})[2]
        self.assertNotIn("abc123", page.replace(re.search(r'name="payload" value="([^"]+)"', page).group(1), ""))
        req = self.confirm(page)
        self.assertEqual(req["ops"], [{"op": "settings", "values": {"UPTIME_KUMA": "true"}},
                                      {"op": "secret", "id": "KUMA_HEALTH", "value": "https://kuma.example.org/api/push/abc123"}])
        self.assertNotIn("abc123", open(self.site.app.audit.path, encoding="utf-8").read())
        # protected fields are ignored even if a form sends them
        page = self.post("/settings/save", {"_section": "privacy", "LAN_BLOCK": "", "SEND_USER_HEADERS": "", "LOG_CHAT_CONTENT": "true"})[2]
        self.assertIn("nichts geändert", page)


class ChatSourceTests(unittest.TestCase):
    def test_with_mongomock(self):
        try:
            import mongomock
        except ImportError:
            self.skipTest("mongomock is not installed")
        db = mongomock.MongoClient(tz_aware=True).LibreChat
        t0 = datetime.datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
        u1, u2 = db.users.insert_one({"email": "a@example.org", "name": "A"}).inserted_id, \
            db.users.insert_one({"email": "b@example.org", "name": "B"}).inserted_id
        db.conversations.insert_many([
            {"conversationId": "c1", "user": str(u1), "spec": "kira", "model": "m", "title": "Titel 1",
             "createdAt": t0, "updatedAt": t0 + datetime.timedelta(hours=1)},
            {"conversationId": "c2", "user": str(u2), "agent_id": "agent_x", "title": "Titel 2",
             "createdAt": t0, "updatedAt": t0 + datetime.timedelta(days=2)},
            {"conversationId": "old", "user": str(u1), "spec": "kira", "createdAt": t0 - datetime.timedelta(days=60),
             "updatedAt": t0 - datetime.timedelta(days=60)}])
        db.messages.insert_many([
            {"conversationId": "c1", "user": str(u1), "isCreatedByUser": True, "text": "Frage 1", "createdAt": t0},
            {"conversationId": "c1", "user": str(u1), "isCreatedByUser": False, "sender": "KIRA", "createdAt": t0 + datetime.timedelta(seconds=5),
             "content": [{"type": "text", "text": "Antwort A"}, {"type": "tool_call", "tool_call": {}}, {"type": "text", "text": {"value": "Teil B"}}]},
            {"conversationId": "c2", "user": str(u2), "isCreatedByUser": True, "text": "Frage 2", "createdAt": t0 + datetime.timedelta(days=2)},
            {"conversationId": "c2", "user": str(u2), "isCreatedByUser": True, "text": "Frage 3", "createdAt": t0 + datetime.timedelta(days=2, minutes=1)}])
        ch = sources.Chats(db, "Europe/Berlin")
        start, end = t0 - datetime.timedelta(days=1), t0 + datetime.timedelta(days=5)
        self.assertEqual(ch.totals(start, end), {"users": 2, "active": 2, "conversations": 2, "messages": 3})
        days = {r["day"]: r for r in ch.by_day(start, end)}
        self.assertEqual((days["2026-11-20"]["messages"], days["2026-11-22"]["messages"], days["2026-11-22"]["active"]), (1, 2, 1))
        self.assertEqual(len(days), 7)
        self.assertEqual({r["name"]: (r["conversations"], r["messages"]) for r in ch.by_agent(start, end)},
                         {"kira": (1, 2), "agent_x": (1, 2)})
        convs = ch.conversations(start, end)
        self.assertEqual([c["id"] for c in convs], ["c2", "c1"])
        self.assertEqual(ch.count_conversations(start, end, str(u1)), 1)
        conv = ch.conversation("c1")
        self.assertEqual([m["text"] for m in conv["messages"]], ["Frage 1", "Antwort A\nTeil B"])
        self.assertEqual(ch.conversation_owner("c2"), str(u2))
        self.assertIsNone(ch.conversation("nope"))
        self.assertEqual(ch.people()[str(u1)]["email"], "a@example.org")
        self.assertEqual({r["user"]: r["messages"] for r in ch.by_person(start, end)}, {str(u1): 1, str(u2): 2})


class BifrostSourceTests(unittest.TestCase):
    def test_with_postgres(self):
        dsn = os.environ.get("ADMIN_TEST_PG_DSN")
        if not dsn:
            self.skipTest("ADMIN_TEST_PG_DSN is not set")
        import psycopg
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("DROP TABLE IF EXISTS logs, governance_virtual_keys, governance_budgets")
            conn.execute("""CREATE TABLE logs (id text, "timestamp" timestamptz, provider text, model text, status text,
                            cost double precision, prompt_tokens int, completion_tokens int, total_tokens int,
                            latency double precision, virtual_key_id text, metadata text)""")
            conn.execute("CREATE TABLE governance_virtual_keys (id text, name text)")
            conn.execute("""CREATE TABLE governance_budgets (id text, max_limit double precision,
                            current_usage double precision, reset_duration text, last_reset timestamptz)""")
            conn.execute("INSERT INTO governance_virtual_keys VALUES ('vk-librechat', 'librechat'), ('vk-onyx', 'onyx')")
            conn.execute("INSERT INTO governance_budgets VALUES ('budget-librechat-1M', 200, 50, '1M', now())")
            meta = json.dumps({"x-librechat-user-email": "a@example.org"})
            rows = [("1", "2026-11-20T08:00:00+00", "anthropic", "claude-x", "success", 0.5, 100, 20, 120, 900, "vk-librechat", meta),
                    ("2", "2026-11-20T23:30:00+00", "anthropic", "claude-x", "error", 0, 10, 0, 10, 50, "vk-librechat", meta),
                    ("3", "2026-11-21T09:00:00+00", "openai", "gpt-y", "success", 0.25, 50, 5, 55, 400, "vk-onyx", ""),
                    ("4", "2026-11-21T09:00:00+00", "openai", "gpt-y", "success", 0.25, 50, 5, 55, 400, "vk-onyx", None)]
            for r in rows:
                conn.execute("INSERT INTO logs VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", r)
        bf = sources.Bifrost(dsn, "Europe/Berlin")
        self.assertTrue(bf.available())
        start = datetime.datetime(2026, 11, 20, tzinfo=UTC)
        end = datetime.datetime(2026, 11, 22, tzinfo=UTC)
        total = bf.totals(start, end)
        self.assertEqual((total["requests"], total["errors"], total["cost"], total["tokens_in"]), (4, 1, 1.0, 210))
        days = bf.by_day(start, end)
        # 23:30 UTC is already the next day in Berlin
        self.assertEqual([(d["day"], d["requests"]) for d in days], [("2026-11-20", 1), ("2026-11-21", 3), ("2026-11-22", 0)])
        self.assertEqual({r["name"]: r["requests"] for r in bf.by("model", start, end)}, {"anthropic/claude-x": 2, "openai/gpt-y": 2})
        self.assertEqual({r["name"]: round(r["cost"], 2) for r in bf.by("key", start, end)}, {"librechat": 0.5, "onyx": 0.5})
        self.assertEqual({r["name"]: r["requests"] for r in bf.by("person", start, end)}, {"a@example.org": 2, None: 2})
        reqs = bf.requests(start, end, limit=10)
        self.assertEqual(len(reqs), 4)
        self.assertEqual((reqs[-1]["email"], reqs[-1]["key"], reqs[-1]["tokens_in"]), ("a@example.org", "librechat", 100))
        self.assertEqual(len(bf.requests(start, end, status="error")), 1)
        self.assertEqual(bf.budgets()[0]["used"], 50)
        with self.assertRaises(Exception):                    # the connection is read-only
            bf._query("DELETE FROM logs RETURNING id")
        # an older Bifrost without some columns still answers
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("ALTER TABLE logs DROP COLUMN latency, DROP COLUMN prompt_tokens, DROP COLUMN total_tokens")
            conn.execute("DROP TABLE governance_budgets")
        bf = sources.Bifrost(dsn, "Europe/Berlin")
        self.assertEqual(bf.totals(start, end)["latency"], None)
        self.assertEqual(bf.requests(start, end)[0]["tokens_in"], None)
        self.assertEqual(bf.budgets(), [])
        self.assertEqual(sum(r["tokens"] for r in bf.by("model", start, end)), 0)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
