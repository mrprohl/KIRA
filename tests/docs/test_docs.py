"""Tests for the KIRA document services (docs/app/kiradocs) – without NAS, Onyx, Bifrost: mocks for all three."""
import hashlib
import http.server
import importlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
APP = os.environ.get("DOCS_APP", os.path.join(ROOT, "docs", "app"))
TMP = tempfile.mkdtemp(prefix="kiradocs-")
AGENTS = os.path.join(TMP, "docs-agents.json")
os.environ.update({"KIRA_DOCS_AGENTS": AGENTS, "DOCS_SEARCH_KEY": "k" * 64, "LOG_LEVEL": "WARNING",
                   "DATA_DIR": os.path.join(TMP, "data"), "SKILLS_DIR": os.path.join(TMP, "skills"),
                   "MIRROR_DIR": os.path.join(TMP, "data", "mirror"),
                   "DOWNLOAD_LOG_FILE": os.path.join(TMP, "logs", "downloads.jsonl")})
sys.path.insert(0, APP)

CFG = {"agents": {"writing": {"label": "Textwerkstatt", "docs": True, "read": True, "templates": True, "confidential": False},
                  "intranet": {"label": "Intranet", "docs": True, "read": False, "templates": False, "confidential": True},
                  "members": {"label": "Mitglieder", "docs": True, "read": True, "checked": True, "templates": False, "confidential": False},
                  "code": {"label": "Code", "docs": False, "templates": True, "confidential": False}},
       "access": {"agent_groups": True, "admin_group": "kira-admins",
                  "groups": {"kira-users-it": ["kira", "code", "writing"], "kira-users-default": ["kira", "intranet"]},
                  "priority": ["kira-users-it", "kira-users-default"]}}
with open(AGENTS, "w") as fh:
    json.dump(CFG, fh)

# ---------------------------------------------------------------- mock Onyx
ONYX_CALLS = []


class OnyxMock(http.server.BaseHTTPRequestHandler):
    sets = {}

    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"null")

    def do_GET(self):
        ONYX_CALLS.append(("GET", self.path, None, self.headers.get("Authorization")))
        if self.path == "/manage/document-set":
            return self._send(200, list(OnyxMock.sets.values()))
        self._send(404, {"detail": "nope"})

    def do_POST(self):
        body = self._body()
        ONYX_CALLS.append(("POST", self.path, body, self.headers.get("Authorization")))
        if self.path.startswith("/manage/admin/connector-with-mock-credential"):
            return self._send(200, {"success": True, "message": "ok", "data": 100 + len(OnyxMock.sets)})
        if self.path == "/manage/admin/document-set":
            sid = len(OnyxMock.sets) + 1
            OnyxMock.sets[body["name"]] = {"id": sid, "name": body["name"], "description": body["description"],
                                           "cc_pair_summaries": [{"id": i} for i in body["cc_pair_ids"]]}
            return self._send(200, sid)
        if self.path == "/onyx-api/ingestion":
            return self._send(200, {"document_id": body["document"]["id"], "already_existed": False})
        if self.path == "/search":
            return self._send(200, {"results": [
                {"title": "Hausstil.pdf", "link": "https://kira.example.de/dokumente/writing/kira-writing-" + "a" * 24,
                 "content": "x" * 5000, "updated_at": "2026-11-01T00:00:00Z"}] * 10})
        self._send(404, {"detail": "nope"})

    def do_DELETE(self):
        ONYX_CALLS.append(("DELETE", self.path, None, self.headers.get("Authorization")))
        self._send(204, {})


def serve(handler):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


ONYX = serve(OnyxMock)
ONYX_URL = f"http://127.0.0.1:{ONYX.server_port}"
os.environ.update({"ONYX_URL": ONYX_URL, "ONYX_SEARCH_KEY": "search-key", "ONYX_ADMIN_KEY": "admin-key",
                   "KIRA_DOMAIN": "kira.example.de", "NAS_HOST": "nas", "NAS_SHARE": "s", "NAS_USER": "u"})


def minimal_pdf(text):
    """One-page PDF with real text (Helvetica)."""
    stream = f"BT /F1 12 Tf 50 750 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


def text_image(path, text, size=(1400, 300)):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 48)
    except OSError:
        font = ImageFont.load_default(size=48)
    d.text((30, 100), text, fill="black", font=font)
    img.save(path)


def docx_with(path, paragraphs):
    import docx
    d = docx.Document()
    for p in paragraphs:
        d.add_paragraph(p)
    d.save(path)


class ExtractTests(unittest.TestCase):
    def setUp(self):
        from kiradocs import extract
        self.ex = extract
        self.dir = tempfile.mkdtemp(dir=TMP)

    def test_text_pdf(self):
        p = os.path.join(self.dir, "a.pdf")
        open(p, "wb").write(minimal_pdf("Die Handwerkskammer informiert ueber die neue Gebuehrenordnung fuer 2027."))
        pages = self.ex.extract(p, self.ex.Vision(False, "", "", "", None, None))
        self.assertEqual(pages[0]["method"], "text")
        self.assertIn("Gebuehrenordnung", pages[0]["text"])

    def test_office(self):
        p = os.path.join(self.dir, "a.docx")
        docx_with(p, ["Merkblatt Ausbildung", "Die Prüfung findet im Frühjahr statt."])
        pages = self.ex.extract(p, None)
        self.assertIn("Frühjahr", pages[0]["text"])
        import openpyxl
        wb = openpyxl.Workbook()
        wb.active["A1"] = "Gebühr"
        wb.active["B1"] = 1000.5
        wb.save(os.path.join(self.dir, "b.xlsx"))
        self.assertIn("Gebühr", self.ex.extract(os.path.join(self.dir, "b.xlsx"), None)[0]["text"])
        import pptx
        pr = pptx.Presentation()
        s = pr.slides.add_slide(pr.slide_layouts[1])
        s.shapes.title.text = "Jahresbericht Folie"
        pr.save(os.path.join(self.dir, "c.pptx"))
        self.assertIn("Jahresbericht", self.ex.extract(os.path.join(self.dir, "c.pptx"), None)[0]["text"])

    def test_scan_without_image_model_stays_empty(self):
        p = os.path.join(self.dir, "scan.png")
        text_image(p, "Meisterpruefung Anmeldung bis Ende Januar")
        pages = self.ex.extract(p, self.ex.Vision(False, "", "", "", None, None))
        self.assertEqual(pages, [{"page": None, "text": "", "method": "none"}])
        self.assertEqual(self.ex.estimate(p), 1)

    def test_vision_and_guard(self):
        p = os.path.join(self.dir, "hand.png")
        from PIL import Image
        Image.new("RGB", (600, 400), "white").save(p)   # nothing OCR can read → image model
        calls = []

        def fake(method, url, body, key, timeout=0):
            calls.append((url, body["model"], key))
            return 200, {"choices": [{"message": {"content": "Notiz: Termin am 03.12.2026"}}]}
        v = self.ex.Vision(True, "http://bifrost:8080/v1", "sk-bf-x", "anthropic/claude-sonnet-5-5", fake, _Log())
        pages = self.ex.extract(p, v)
        self.assertEqual(pages[0]["method"], "vision")
        self.assertIn("03.12.2026", pages[0]["text"])
        self.assertEqual(calls[0][0], "http://bifrost:8080/v1/chat/completions")

        def guard(method, url, body, key, timeout=0):
            return 200, {"choices": [{"message": {"content": "⚠️ Lokal beantwortet – …"}}]}
        v2 = self.ex.Vision(True, "http://b/v1", "k", "m", guard, _Log())
        self.assertEqual(self.ex.extract(p, v2)[0]["method"], "skipped-privacy")

        def refused(method, url, body, key, timeout=0):
            return 403, {"error": "refused"}
        v3 = self.ex.Vision(True, "http://b/v1", "k", "m", refused, _Log())
        self.assertEqual(self.ex.extract(p, v3)[0]["method"], "skipped-privacy")
        v4 = self.ex.Vision(False, "", "", "", None, _Log())
        self.assertEqual(self.ex.extract(p, v4)[0]["method"], "none")

        def inform(method, url, body, key, timeout=0):
            return 200, {"choices": [{"message": {"content": "ℹ️ Datenschutz- und Sicherheitsprüfung – …\n\nText der Seite"}}]}
        v5 = self.ex.Vision(True, "http://b/v1", "k", "m", inform, _Log())
        self.assertEqual(self.ex.extract(p, v5)[0], {"page": None, "text": "Text der Seite", "method": "vision"})


class _Log:
    def __getattr__(self, name):
        return lambda *a, **k: None


class RulesTests(unittest.TestCase):
    def test_roles_and_groups(self):
        from kiradocs.common import groups_may_use, load_agents, role_may_use
        cfg = load_agents()
        self.assertTrue(role_may_use(cfg, "writing", "kira-users-it"))
        self.assertFalse(role_may_use(cfg, "writing", "kira-users-default"))
        self.assertTrue(role_may_use(cfg, "intranet", "ADMIN"))
        self.assertFalse(role_may_use(cfg, "code", "ADMIN"))            # code: templates only, no documents
        self.assertFalse(role_may_use(cfg, "writing", "USER"))
        self.assertFalse(role_may_use(cfg, "writing", ""))
        self.assertTrue(groups_may_use(cfg, "writing", ["kira-users-it"]))
        self.assertTrue(groups_may_use(cfg, "intranet", ["/kira-admins"]))
        # in both groups: the agents of both
        self.assertTrue(groups_may_use(cfg, "intranet", ["kira-users-default", "kira-users-it"]))
        self.assertFalse(groups_may_use(cfg, "intranet", ["kira-users-it"]))
        # document search: the role is one group – the list of builder-sync.py adds the other groups of a user
        users = {"anna@example.org": ["writing", "intranet"]}
        self.assertFalse(role_may_use(cfg, "intranet", "kira-users-it", "anna@example.org"))
        self.assertTrue(role_may_use(cfg, "intranet", "kira-users-it", " Anna@Example.org ", users))
        self.assertFalse(role_may_use(cfg, "intranet", "kira-users-it", "bernd@example.org", users))
        self.assertFalse(role_may_use(cfg, "intranet", "USER", "anna@example.org", users))
        self.assertFalse(role_may_use(cfg, "code", "kira-users-it", "anna@example.org", {"anna@example.org": ["code"]}))
        self.assertFalse(groups_may_use(cfg, "writing", ["user"]))
        flat = {"agents": cfg["agents"], "access": {"agent_groups": False, "admin_group": "", "groups": {},
                                                    "priority": []}}
        self.assertTrue(role_may_use(flat, "writing", "USER"))
        self.assertTrue(groups_may_use(flat, "writing", ["user"]))
        self.assertFalse(groups_may_use(flat, "writing", ["kira-users-it"]))


class TemplateTests(unittest.TestCase):
    def test_build_and_publish(self):
        from kiradocs import templates
        src = os.path.join(TMP, "tpl", "writing")
        os.makedirs(os.path.join(src, "Rundschreiben"))
        docx_with(os.path.join(src, "Brief HWK – Müller.docx"), ["{{ empfaenger }}", "Datum: {{datum}}", "{{ text }}"])
        open(os.path.join(src, "Brief HWK – Müller.md"), "w").write("Für Briefe an Betriebe. Unterschrift: Präsident.")
        open(os.path.join(src, "Allgemein.md"), "w").write("Immer Sie-Form verwenden.")
        docx_with(os.path.join(src, "Rundschreiben", "Rundschreiben 2027.docx"), ["Liebe Mitglieder"])
        open(os.path.join(src, "virus.exe"), "wb").write(b"MZ")
        open(os.path.join(src, "~$Brief.docx"), "wb").write(b"lock")
        from PIL import Image
        Image.new("RGB", (10, 10)).save(os.path.join(src, "Logo größer.png"))
        skills = os.environ["SKILLS_DIR"]
        res = templates.publish({"writing": "Textwerkstatt", "code": "Code"}, os.path.join(TMP, "tpl"), skills, _Log())
        self.assertEqual(res, {"writing": 2, "code": 0})
        live = os.path.join(skills, "live")
        self.assertEqual(sorted(os.listdir(live)), ["vorlagen-writing"])
        sk = os.path.join(live, "vorlagen-writing")
        md = open(os.path.join(sk, "SKILL.md"), encoding="utf-8").read()
        # LibreChat's rules: name pattern, description 20–1024, relative paths [a-zA-Z0-9._-/]
        fm = re.match(r"^---\nname: (.+)\ndescription: (\".*\")\n---\n", md)
        self.assertTrue(fm, md[:300])
        self.assertRegex(fm.group(1), r"^[a-z0-9][a-z0-9-]*$")
        desc = json.loads(fm.group(2))
        self.assertTrue(20 <= len(desc) <= 1024)
        files = []
        for d, _, names in os.walk(sk):
            files += [os.path.relpath(os.path.join(d, n), sk) for n in names]
        for f in files:
            self.assertRegex(f, r"^[a-zA-Z0-9._\-/]+$")
        self.assertIn("vorlagen/Brief_HWK_Mueller.docx", files)
        self.assertIn("vorlagen/Rundschreiben/Rundschreiben_2027.docx", files)
        self.assertIn("vorlagen/Logo_groesser.png", files)
        self.assertNotIn("vorlagen/virus.exe", files)
        self.assertFalse(any("~" in f or f.endswith(".md") and f != "SKILL.md" for f in files))
        self.assertIn("`{{ empfaenger }}`, `{{ datum }}`, `{{ text }}`", md)
        self.assertIn("Unterschrift: Präsident", md)
        self.assertIn("Immer Sie-Form", md)
        self.assertIn("/mnt/data/skills/vorlagen-writing/vorlagen/", md)
        self.assertEqual(oct(os.stat(sk).st_mode & 0o777), "0o755")
        before = os.stat(os.path.join(sk, "SKILL.md")).st_ino
        templates.publish({"writing": "Textwerkstatt"}, os.path.join(TMP, "tpl"), skills, _Log())
        self.assertEqual(os.stat(os.path.join(sk, "SKILL.md")).st_ino, before)       # unchanged → not replaced
        self.assertFalse(os.path.exists(os.path.join(skills, "tmp")))
        templates.publish({}, os.path.join(TMP, "tpl"), skills, _Log())
        self.assertEqual(os.listdir(live), [])                                      # TEMPLATES off → removed
        self._node_check(md)

    def _node_check(self, md):
        """Parse the frontmatter with js-yaml like LibreChat (if available)."""
        mod = os.path.join(ROOT, "tests", "librechat", "node_modules", "js-yaml")   # npm ci in tests/librechat
        if not os.path.isdir(mod) or not shutil.which("node"):
            return
        fm = md.split("---\n")[1]
        import subprocess
        out = subprocess.run(["node", "-e", f"const y=require('{mod}');const d=y.load(process.argv[1]);"
                              "console.log(JSON.stringify(d))", fm], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout)["name"], "vorlagen-writing")


def post(url, body, headers):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from kiradocs import search
        cls.srv = serve(search.Handler)
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}/mcp"
        cls.auth = {"Authorization": "Bearer " + "k" * 64}

    def call(self, headers, args=None):
        return post(self.url, {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                               "params": {"name": "dokumente_suchen", "arguments": args or {"frage": "Hausstil"}}},
                    {**self.auth, **headers})

    def test_handshake(self):
        st, r = post(self.url, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                "params": {"protocolVersion": "2025-03-26"}}, self.auth)
        self.assertEqual((st, r["result"]["protocolVersion"], r["result"]["serverInfo"]["name"]),
                         (200, "2025-03-26", "kira-docs"))
        st, _ = post(self.url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, self.auth)
        self.assertEqual(st, 202)
        # the list of tools per agent: dokument_lesen only where DOCS_READ=true
        # … and other names for an agent whose documents the privacy guard is to check (DOCS_UNCHECKED=false)
        for agent, tools in (("writing", ["dokumente_suchen", "dokument_lesen"]), ("intranet", ["dokumente_suchen"]), ("", ["dokumente_suchen"]),
                             ("members", ["dokumente_suchen_geprueft", "dokument_lesen_geprueft"])):
            st, r = post(self.url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, {**self.auth, "X-Kira-Agent": agent})
            self.assertEqual([t["name"] for t in r["result"]["tools"]], tools, agent)
        st, r = post(self.url, {"jsonrpc": "2.0", "id": 3, "method": "x"}, self.auth)
        self.assertEqual(r["error"]["code"], -32601)
        st, _ = post(self.url, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {"Authorization": "Bearer nope"})
        self.assertEqual(st, 401)
        st, _ = post(self.url, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, {})
        self.assertEqual(st, 401)

    def test_rights(self):
        st, r = self.call({"X-Kira-Agent": "writing", "X-Kira-Role": "kira-users-it", "X-Agent-Id": "agent_abc"})
        self.assertTrue(r["result"]["isError"])                                 # own agent (builder)
        st, r = self.call({"X-Kira-Agent": "writing", "X-Kira-Role": "kira-users-default", "X-Agent-Id": ""})
        self.assertTrue(r["result"]["isError"])                                 # role may not see writing
        st, r = self.call({"X-Kira-Agent": "code", "X-Kira-Role": "ADMIN"})
        self.assertTrue(r["result"]["isError"])                                 # no DOCS
        ONYX_CALLS.clear()
        st, r = self.call({"X-Kira-Agent": "writing", "X-Kira-Role": "kira-users-it", "X-Agent-Id": "",
                           "X-Kira-User": "a@hwk.de"})
        self.assertFalse(r["result"]["isError"])
        data = json.loads(r["result"]["content"][0]["text"])
        self.assertEqual(len(data["ergebnisse"]), 8)
        self.assertLessEqual(len(data["ergebnisse"][0]["inhalt"]), 2500)
        self.assertTrue(data["ergebnisse"][0]["gekuerzt"])                      # a passage – the rest: dokument_lesen
        call = [c for c in ONYX_CALLS if c[1] == "/search"][0]
        self.assertEqual(call[2]["document_sets"], ["kira-writing"])
        self.assertTrue(call[2]["skip_query_expansion"])
        self.assertEqual(call[3], "Bearer search-key")


    def test_checked_agent_only_by_its_own_tool_names(self):
        """An agent with checked documents answers to …_geprueft only – by the plain name the guard would not check."""
        head = {"X-Kira-Agent": "members", "X-Kira-Role": "ADMIN", "X-Agent-Id": ""}

        def call(name, agent_head):
            return post(self.url, {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                                   "params": {"name": name, "arguments": {"frage": "Satzung"}}}, {**self.auth, **agent_head})[1]
        self.assertEqual(call("dokumente_suchen", head)["error"]["code"], -32602)
        self.assertFalse(call("dokumente_suchen_geprueft", head)["result"]["isError"])
        self.assertEqual(call("dokumente_suchen_geprueft", dict(head, **{"X-Kira-Agent": "writing"}))["error"]["code"], -32602)

    def test_read_a_document(self):
        """dokument_lesen: the text docs-sync extracted, in parts, only for documents of the calling agent."""
        from kiradocs import search
        from kiradocs.sync import State, doc_id
        os.makedirs(os.path.dirname(search.STATE_DB), exist_ok=True)
        st = State(search.STATE_DB)
        long_id, other, scan = doc_id("writing", "Ordnung.pdf"), doc_id("intranet", "Geheim.pdf"), doc_id("writing", "Scan.pdf")
        st.put_file("writing", "Regeln/Ordnung.pdf", 1, 1.0, "sha-long", long_id, "text", 30)
        st.cache("sha-long", [{"page": n, "text": f"Abschnitt {n}\n\n" + "Wort " * 700, "method": "text"} for n in range(1, 31)])
        st.put_file("intranet", "Geheim.pdf", 1, 1.0, "sha-other", other, "text", 1)
        st.cache("sha-other", [{"page": 1, "text": "nur Intranet", "method": "text"}])
        st.put_file("writing", "Scan.pdf", 1, 1.0, "sha-scan", scan, "none", 1)          # nothing kept for it
        st.db.close()
        head = {"X-Kira-Agent": "writing", "X-Kira-Role": "kira-users-it", "X-Agent-Id": "", "X-Kira-User": "a@hwk.de"}

        def read(args, headers=head):
            r = post(self.url, {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                "params": {"name": "dokument_lesen", "arguments": args}}, {**self.auth, **headers})[1]["result"]
            return r["isError"], r["content"][0]["text"]
        link = f"https://kira.example.de/dokumente/writing/{long_id}#page=3"
        err, text = read({"dokument": link})
        first = json.loads(text)
        self.assertFalse(err)
        self.assertEqual((first["titel"], first["seiten"]), ("Ordnung.pdf", 30))
        self.assertTrue(first["text"].startswith("[Seite 1]\nAbschnitt 1") and len(first["text"]) <= 40000)
        # in parts until the end: every page arrives exactly once
        got, part, calls = first["text"], first, 1
        while "weiter" in part:
            part = json.loads(read({"dokument": link, "weiter": part["weiter"]})[1])
            got, calls = got + part["text"], calls + 1
        self.assertGreater(calls, 2)
        self.assertEqual([got.count(f"[Seite {n}]\n") for n in range(1, 31)], [1] * 30)
        self.assertTrue(json.loads(read({"dokument": long_id, "ab_seite": 29})[1])["text"].startswith("[Seite 29]\nAbschnitt 29"))
        self.assertTrue(read({"dokument": long_id, "ab_seite": 99})[0])
        # another agent's document, an unknown one, no document, a scan without text, and the same rights as the search
        for args in ({"dokument": other}, {"dokument": "kira-writing-" + "0" * 24}, {"dokument": "../state.db"}, {}, {"dokument": scan}):
            err, text = read(args)
            self.assertTrue(err, args)
            self.assertNotIn("nur Intranet", text)
        self.assertTrue(read({"dokument": long_id}, dict(head, **{"X-Kira-Role": "kira-users-default"}))[0])
        self.assertTrue(read({"dokument": long_id}, dict(head, **{"X-Agent-Id": "agent_abc"}))[0])
        # an agent without DOCS_READ does not have the tool: also its own documents stay closed if the model calls it
        answer = post(self.url, {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "dokument_lesen", "arguments": {"dokument": other}}},
                      {**self.auth, "X-Kira-Agent": "intranet", "X-Kira-Role": "kira-users-default", "X-Agent-Id": ""})[1]
        self.assertEqual(answer["error"]["code"], -32602)
        self.assertNotIn("nur Intranet", json.dumps(answer))


class DownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        mirror = os.environ["MIRROR_DIR"]
        os.makedirs(os.path.join(mirror, "writing", "Ordner"), exist_ok=True)
        os.makedirs(os.path.join(mirror, "writing", "_vorlagen"), exist_ok=True)
        cls.ids = {"pdf": "kira-writing-" + "1" * 24, "docx": "kira-writing-" + "2" * 24,
                   "tpl": "kira-writing-" + "3" * 24, "esc": "kira-writing-" + "4" * 24,
                   "html": "kira-writing-" + "5" * 24}
        open(os.path.join(mirror, "writing", "Ordner", "Hausstil Ä.pdf"), "wb").write(minimal_pdf("x"))
        open(os.path.join(mirror, "writing", "Brief.docx"), "wb").write(b"PK..")
        open(os.path.join(mirror, "writing", "_vorlagen", "t.docx"), "wb").write(b"PK..")
        open(os.path.join(mirror, "writing", "x.html"), "wb").write(b"<script>alert(1)</script>")
        json.dump({cls.ids["pdf"]: "Ordner/Hausstil Ä.pdf", cls.ids["docx"]: "Brief.docx",
                   cls.ids["tpl"]: "_vorlagen/t.docx", cls.ids["esc"]: "../../docs-agents.json",
                   cls.ids["html"]: "x.html"},
                  open(os.path.join(mirror, "writing.index.json"), "w"))
        os.makedirs(os.path.dirname(os.environ["DOWNLOAD_LOG_FILE"]), exist_ok=True)
        from kiradocs import download
        cls.dl = download
        cls.srv = serve(download.Handler)
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    def get(self, path, email="a@hwk.de", groups="kira-users-it"):
        h = {}
        if email:
            h["X-Auth-Request-Email"] = email
        if groups:
            h["X-Auth-Request-Groups"] = groups
        req = urllib.request.Request(self.base + path, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_downloads(self):
        st, h, b = self.get(f"/dokumente/writing/{self.ids['pdf']}")
        self.assertEqual(st, 200)
        self.assertEqual(h["Content-Type"], "application/pdf")
        self.assertTrue(h["Content-Disposition"].startswith("inline; filename*=UTF-8''Hausstil%20%C3%84.pdf"))
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        st, h, _ = self.get(f"/dokumente/writing/{self.ids['docx']}")
        self.assertEqual((st, h["Content-Type"]), (200, "application/octet-stream"))
        self.assertTrue(h["Content-Disposition"].startswith("attachment"))
        self.assertIn("sandbox", h["Content-Security-Policy"])
        st, h, _ = self.get(f"/dokumente/writing/{self.ids['html']}")
        self.assertEqual((st, h["Content-Type"]), (200, "application/octet-stream"))
        self.assertEqual(self.get(f"/dokumente/writing/{self.ids['tpl']}")[0], 404)       # templates never
        self.assertEqual(self.get(f"/dokumente/writing/{self.ids['esc']}")[0], 404)       # outside the folder
        self.assertEqual(self.get(f"/dokumente/writing/{self.ids['pdf']}", groups="kira-users-default")[0], 404)
        self.assertEqual(self.get(f"/dokumente/writing/{self.ids['pdf']}", email="")[0], 401)
        self.assertEqual(self.get(f"/dokumente/writing/{self.ids['pdf']}", groups="kira-admins")[0], 200)
        self.assertEqual(self.get("/dokumente/writing/../writing.index.json")[0], 404)
        self.assertEqual(self.get("/dokumente/writing/kira-writing-%2e%2e")[0], 404)
        self.assertEqual(self.get("/health", email="")[0], 200)
        log = [json.loads(ln) for ln in open(os.environ["DOWNLOAD_LOG_FILE"], encoding="utf-8")]
        self.assertIn("verweigert", [x["ergebnis"] for x in log])
        self.assertIn("geliefert", [x["ergebnis"] for x in log])
        # cleanup of old entries
        with open(os.environ["DOWNLOAD_LOG_FILE"], "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"zeit": "2020-01-01T00:00:00+00:00", "nutzer": "alt"}) + "\n")
        self.dl.prune_log()
        log = open(os.environ["DOWNLOAD_LOG_FILE"], encoding="utf-8").read()
        self.assertNotIn('"alt"', log)
        self.assertIn("geliefert", log)


class FakeNas:
    """Local folder instead of SMB, same interface as sync.Nas."""

    def __init__(self, root):
        self.root = root
        self.host, self.share = "nas", "s"

        class Smb:
            @staticmethod
            def listdir(p):
                return os.listdir(root)
        self.smb = Smb()

    def exists(self, agent):
        return os.path.isdir(os.path.join(self.root, agent.replace("\\", "/")))

    def walk(self, agent, exclude, only=None):
        base = os.path.join(self.root, agent, only) if only else os.path.join(self.root, agent)
        out = {}
        for d, dirs, names in os.walk(base):
            rel_d = os.path.relpath(d, base)
            if not only and rel_d == ".":
                dirs[:] = [x for x in dirs if x.lower() not in exclude]
            for n in names:
                rel = os.path.normpath(os.path.join(rel_d, n)).replace(os.sep, "/")
                st = os.stat(os.path.join(d, n))
                out[rel] = (st.st_size, st.st_mtime)
        return out

    def copy(self, agent, rel, dest, only=None):
        src = os.path.join(self.root, agent, only, rel) if only else os.path.join(self.root, agent, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(src, dest)
        return hashlib.sha256(open(src, "rb").read()).hexdigest()


class SyncTests(unittest.TestCase):
    def test_sync(self):
        from kiradocs import sync
        importlib.reload(sync)
        nas = os.path.join(TMP, "nas")
        os.makedirs(os.path.join(nas, "writing", "_vorlagen"))
        os.makedirs(os.path.join(nas, "writing", "_archiv"))
        os.makedirs(os.path.join(nas, "writing", "Unterordner"))
        os.makedirs(os.path.join(nas, "intranet"))
        open(os.path.join(nas, "writing", "a.pdf"), "wb").write(minimal_pdf("Hausstil der Kammer, gueltig ab 2027 fuer alle Schreiben."))
        docx_with(os.path.join(nas, "writing", "Unterordner", "b.docx"), ["Merkblatt"])
        open(os.path.join(nas, "writing", "_archiv", "alt.txt"), "w").write("alt")
        docx_with(os.path.join(nas, "writing", "_vorlagen", "Brief.docx"), ["{{ empfaenger }}"])
        from PIL import Image
        Image.new("RGB", (500, 300), "white").save(os.path.join(nas, "intranet", "foto.png"))
        for d in (sync.MIRROR, sync.TEMPLATES):
            os.makedirs(d, exist_ok=True)
        os.environ.update({"VISION": "true", "DOCS_VK": "sk-bf-docs", "VISION_LOCAL_MODEL": ""})
        s = sync.Syncer.__new__(sync.Syncer)
        s.domain = "kira.example.de"
        s.exclude = {"_vorlagen", "_archiv"}
        s.state = sync.State(os.path.join(sync.DATA, "state.db"))
        s.nas = FakeNas(nas)
        s.onyx = sync.Onyx(ONYX_URL, "admin-key", _Log())
        vision_calls = []

        def fake(method, url, body, key, timeout=0):
            vision_calls.append(body["model"])
            return 200, {"choices": [{"message": {"content": "Bildtext"}}]}
        s.vision = sync.extract.Vision(True, "http://b/v1", "k", "anthropic/claude-sonnet-5-5", fake, _Log())
        s.vision_local = sync.extract.Vision(False, "http://b/v1", "k", "", fake, _Log())
        ONYX_CALLS.clear()
        st = s.run_once()
        self.assertEqual(st["agents"]["writing"]["files"], 2, st)
        self.assertEqual(st["agents"]["intranet"]["files"], 1)
        self.assertIn("MISSING", "MISSING" if st["agents"]["code"]["error"] else "")   # folder code missing
        ing = [c[2]["document"] for c in ONYX_CALLS if c[1] == "/onyx-api/ingestion"]
        self.assertEqual(sorted(d["title"] for d in ing), ["a.pdf", "b.docx", "foto.png"])
        a = [d for d in ing if d["title"] == "a.pdf"][0]
        self.assertTrue(a["sections"][0]["link"].startswith("https://kira.example.de/dokumente/writing/kira-writing-"))
        self.assertTrue(a["sections"][0]["link"].endswith("#page=1"))
        foto = [d for d in ing if d["title"] == "foto.png"][0]
        self.assertEqual(vision_calls, [])            # intranet is CONFIDENTIAL and no local model → no image call
        self.assertIn("nicht auslesbar", foto["sections"][0]["text"])
        sets = [c[2]["name"] for c in ONYX_CALLS if c[1] == "/manage/admin/document-set"]
        self.assertEqual(sorted(sets), ["kira-intranet", "kira-writing"])
        self.assertTrue(all(c[3] == "Bearer admin-key" for c in ONYX_CALLS))
        idx = json.load(open(os.path.join(sync.MIRROR, "writing.index.json")))
        self.assertEqual(sorted(idx.values()), ["Unterordner/b.docx", "a.pdf"])
        self.assertTrue(os.path.isfile(os.path.join(os.environ["SKILLS_DIR"], "live", "vorlagen-writing", "SKILL.md")))
        self.assertEqual(st["templates"], {"code": 0, "writing": 1})
        # second pass: nothing new; then delete one file
        ONYX_CALLS.clear()
        s.run_once()
        self.assertFalse([c for c in ONYX_CALLS if c[1] == "/onyx-api/ingestion"])
        os.unlink(os.path.join(nas, "writing", "a.pdf"))
        ONYX_CALLS.clear()
        st = s.run_once()
        dels = [c[1] for c in ONYX_CALLS if c[0] == "DELETE"]
        self.assertEqual(len(dels), 1)
        self.assertTrue(dels[0].startswith("/onyx-api/ingestion/kira-writing-"))
        self.assertFalse(os.path.exists(os.path.join(sync.MIRROR, "writing", "a.pdf")))
        status = json.load(open(sync.STATUS))
        self.assertEqual(status["agents"]["writing"]["deleted"], 1)
        # non-confidential agent with an image → image model is called once, result cached
        Image.new("RGB", (500, 300), "white").save(os.path.join(nas, "writing", "foto2.png"))
        s.run_once()
        self.assertEqual(vision_calls, ["anthropic/claude-sonnet-5-5"])
        # restored state.db without the copy: the file is fetched again, the transcription comes from the cache
        os.unlink(os.path.join(sync.MIRROR, "writing", "foto2.png"))
        ONYX_CALLS.clear()
        s.run_once()
        self.assertTrue(os.path.isfile(os.path.join(sync.MIRROR, "writing", "foto2.png")))
        self.assertEqual(vision_calls, ["anthropic/claude-sonnet-5-5"])
        self.assertEqual(len([c for c in ONYX_CALLS if c[1] == "/onyx-api/ingestion"]), 1)
        self.assertEqual(s.check(), 0)

    def test_big_pdf_page(self):
        """An oversized scanned page is rendered with a capped size."""
        from kiradocs import extract
        from PIL import Image
        d = tempfile.mkdtemp(dir=TMP)
        p = os.path.join(d, "big.pdf")
        Image.new("RGB", (3000, 3000), "white").save(p, resolution=10)     # 300 × 300 inch page
        png = extract._page_png(p, 1)
        import io
        self.assertLessEqual(max(Image.open(io.BytesIO(png)).size), 2400)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
