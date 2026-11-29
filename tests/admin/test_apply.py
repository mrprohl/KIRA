"""Tests of kira/scripts/admin-apply.py – the host side of the admin interface. A request is untrusted input: these
tests try to get past the checks, and check that a refused change leaves the files as they were."""
import base64
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TMP = tempfile.mkdtemp(prefix="kira-apply-")
OPT = os.path.join(TMP, "opt")
STUB = os.path.join(TMP, "setup-stub.py")
# stands in for "setup.sh --apply": refuses an agent whose model is "bad/model", like the real check would
open(STUB, "w").write('''import glob, sys
for f in glob.glob(sys.argv[1] + "/kira/agents/*.env"):
    if "MODEL=bad/model" in open(f).read():
        print("Error: " + f + ": MODEL is not allowed"); sys.exit(1)
print("setup ok")
''')
os.environ.update(KIRA_ROOT=OPT, KIRA_SETUP_CMD=f"{sys.executable} {STUB} {OPT}", KIRA_COLLECT_CMD="true")
spec = importlib.util.spec_from_file_location("admin_apply", os.path.join(ROOT, "kira", "scripts", "admin-apply.py"))
apply = importlib.util.module_from_spec(spec)
spec.loader.exec_module(apply)

AGENT_ENV = 'NAME=code\nTITLE="Code"\nMODEL=anthropic/claude-x\nENABLED=true\n'
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 50).decode()


def request(ops, rid="0123456789abcdef"):
    return {"id": rid, "actor": "admin@example.org", "title": "Test", "time": "2026-11-29T12:00:00+00:00", "ops": ops}


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


class ValidateTests(unittest.TestCase):
    def rejected(self, ops, **kw):
        with self.assertRaises(apply.Rejected, msg=json.dumps(ops)[:200]):
            apply.validate(request(ops, **kw))

    def test_accepts_the_forms_of_the_interface(self):
        plan = apply.validate(request([
            {"op": "write", "path": "kira/agents/20-code.env", "text": "# Kommentar\n" + AGENT_ENV},
            {"op": "write", "path": "kira/agents/20-code.md", "text": "Du bist Code.\nMit $Variablen, `Backticks` und \"Zitaten\" im Text.\n"},
            {"op": "write", "path": "kira/agents/20-code.en.md", "text": "You are Code.\n"},
            {"op": "image", "path": "kira/agents/20-code.png", "data": PNG},
            {"op": "write", "path": "kira/agents/groups.env", "text": "ADMIN_GROUP=kira-admins\nkira-users=kira,code\nbuilder.kira-m=anthropic/claude-x,openai/gpt-y\n"},
            {"op": "write", "path": "kira/env/models.env", "text": 'ANTHROPIC_MODELS="claude-a claude-b"\nMODEL_PRICES="claude-a=1/5 claude-b=0.1/0.5"\n'},
            {"op": "setenv", "values": {"MODEL_FALLBACKS": "anthropic/claude-a=openai/gpt-y,azure/x openai/gpt-y=none", "AZURE_FALLBACK_OUT": "false"}},
            {"op": "delete", "path": "kira/agents/65-old.env"}]))
        self.assertEqual(len(plan), 8)
        self.assertEqual(apply.validate(request([{"op": "revert", "id": "f" * 16}])), [("revert", "f" * 16, None)])

    def test_rejects_everything_else(self):
        text = {"op": "write", "text": AGENT_ENV}
        for path in ("kira/agents/../env/librechat.env", "kira/env/librechat.env", "kira/env/setup.env", "kira/setup.sh",
                     "/etc/cron.d/x", "kira/agents/20-code.sh", "kira/agents/code.env", "kira/agents/20-Code.env",
                     "kira/agents/20-code.env/../../x", "bifrost/config/bifrost.json", "kira/agents/20-code.svg", ""):
            self.rejected([dict(text, path=path)])
        for bad in ("NAME=code\nEVIL=1\n", "NAME=$(id)\n", "TITLE=`id`\n", 'TITLE="a"b"\n', 'TITLE="x\\"\n', "TITLE=two words\n",
                    "NAME=code\r\nX\n", "export NAME=code\n", "NAME=code; rm -rf /\n", "just text\n", "NAME=co\x00de\n"):
            self.rejected([{"op": "write", "path": "kira/agents/20-code.env", "text": bad}])
        self.rejected([{"op": "write", "path": "kira/env/models.env", "text": 'BIFROST_API_KEY="x"\n'}])
        self.rejected([{"op": "write", "path": "kira/agents/groups.env", "text": "group=a b; c\n"}])
        self.rejected([{"op": "write", "path": "kira/agents/20-code.md", "text": "x" * (apply.MAX_TEXT + 1)}])
        self.rejected([{"op": "write", "path": "kira/agents/20-code.md", "text": 5}])
        for values in ({"ADMIN_ALLOWED_IPS": "0.0.0.0/0"}, {"LAN_BLOCK": "false"}, {"MODEL_FALLBACKS": "a=b\nLAN_BLOCK=false"},
                       {"MODEL_FALLBACKS": 'a="$(id)"'}, {"AZURE_FALLBACK_OUT": "maybe"}, {}):
            self.rejected([{"op": "setenv", "values": values}])
        self.rejected([{"op": "image", "path": "kira/agents/20-code.png", "data": base64.b64encode(b"<svg onload=x>").decode()}])
        self.rejected([{"op": "image", "path": "kira/agents/20-code.svg", "data": PNG}])
        self.rejected([{"op": "image", "path": "kira/agents/20-code.png", "data": "not base64!"}])
        self.rejected([{"op": "delete", "path": "kira/agents/groups.env"}])
        self.rejected([{"op": "delete", "path": "kira/env/setup.env"}])
        self.rejected([{"op": "exec", "cmd": "id"}])
        self.rejected([{"op": "revert", "id": "../../x"}])
        self.rejected([{"op": "revert", "id": "f" * 16}, {"op": "delete", "path": "kira/agents/65-old.env"}])
        self.rejected([dict(text, path="kira/agents/20-code.env")] * 2)                       # same path twice
        self.rejected([{"op": "delete", "path": f"kira/agents/{i:02d}-a.env"} for i in range(apply.MAX_OPS + 1)])
        self.rejected([dict(text, path="kira/agents/20-code.env")], rid="../../../etc/x")
        self.rejected([])
        with self.assertRaises(apply.Rejected):
            apply.validate(["not", "an", "object"])


class ApplyTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(OPT, ignore_errors=True)
        write(os.path.join(OPT, "kira/agents/20-code.env"), AGENT_ENV)
        write(os.path.join(OPT, "kira/agents/20-code.md"), "alt\n")
        write(os.path.join(OPT, "kira/env/setup.env"), 'KIRA_DOMAIN="kira.example.org"\nMODEL_FALLBACKS=""\nLAN_BLOCK="true"\n')
        write(os.path.join(OPT, "kira/env/librechat.env"), "CREDS_KEY=geheim\n")
        os.makedirs(apply.PENDING, exist_ok=True)

    def submit(self, ops, rid):
        write(os.path.join(apply.PENDING, rid + ".json"), json.dumps(request(ops, rid)))

    def results(self):
        return [json.loads(line) for line in open(os.path.join(apply.DATA, "changes.jsonl"), encoding="utf-8")]

    def read(self, rel):
        return open(os.path.join(OPT, rel), encoding="utf-8").read()

    def test_apply_refuse_and_revert(self):
        new_env = AGENT_ENV.replace("claude-x", "claude-y")
        self.submit([{"op": "write", "path": "kira/agents/20-code.env", "text": new_env},
                     {"op": "write", "path": "kira/agents/65-neu.md", "text": "neu\n"},
                     {"op": "setenv", "values": {"MODEL_FALLBACKS": "anthropic/claude-y=none"}}], "a" * 16)
        apply.main()
        self.assertEqual(self.results()[-1]["status"], "ok")
        self.assertEqual(self.read("kira/agents/20-code.env"), new_env)
        self.assertEqual(self.read("kira/agents/65-neu.md"), "neu\n")
        self.assertEqual(self.read("kira/env/setup.env"),
                         'KIRA_DOMAIN="kira.example.org"\nMODEL_FALLBACKS="anthropic/claude-y=none"\nLAN_BLOCK="true"\n')
        self.assertEqual(os.listdir(apply.PENDING), [])
        # setup.sh refuses the result: everything is put back
        self.submit([{"op": "write", "path": "kira/agents/20-code.env", "text": AGENT_ENV.replace("anthropic/claude-x", "bad/model")},
                     {"op": "delete", "path": "kira/agents/20-code.md"}], "b" * 16)
        apply.main()
        last = self.results()[-1]
        self.assertEqual((last["status"], last["restored"]), ("failed", True))
        self.assertIn("MODEL is not allowed", last["log"])
        self.assertEqual(self.read("kira/agents/20-code.env"), new_env)
        self.assertEqual(self.read("kira/agents/20-code.md"), "alt\n")
        # revert the first change: the old files are back, the new file is gone
        self.submit([{"op": "revert", "id": "a" * 16}], "c" * 16)
        apply.main()
        self.assertEqual(self.results()[-1]["status"], "ok")
        self.assertEqual(self.read("kira/agents/20-code.env"), AGENT_ENV)
        self.assertFalse(os.path.exists(os.path.join(OPT, "kira/agents/65-neu.md")))
        self.assertIn('MODEL_FALLBACKS=""', self.read("kira/env/setup.env"))
        self.submit([{"op": "revert", "id": "d" * 16}], "e" * 16)                               # nothing kept under that id
        apply.main()
        self.assertEqual(self.results()[-1]["status"], "rejected")

    def test_services_and_budgets(self):
        """External services and budgets: bifrost.json and bifrost.env change together, a refused request changes nothing."""
        write(os.path.join(OPT, "kira/models.env"), "EXTERNAL_MODELS=anthropic/model-a openai/model-b\n")
        env0 = "ANTHROPIC_API_KEY=sk-ant-test-ALT\nVK_LIBRECHAT=sk-bf-test-librechat-key\n"
        write(os.path.join(OPT, "bifrost/env/bifrost.env"), env0)
        cfg0 = {"providers": {"anthropic": {"keys": [{"name": "anthropic-main"}]}},
                "governance": {"budgets": [{"id": "budget-librechat-1M", "max_limit": 100.0, "reset_duration": "1M", "virtual_key_id": "vk-librechat"}],
                               "virtual_keys": [{"id": "vk-librechat", "name": "librechat", "value": "env.VK_LIBRECHAT"}]}}
        write(os.path.join(OPT, "bifrost/config/bifrost.json"), json.dumps(cfg0))
        key = "sk-bf-" + "ab12" * 12
        self.submit([{"op": "service", "action": "add", "name": "auto-tool", "day": "3", "month": "40", "key": key},
                     {"op": "budget", "id": "budget-librechat-1M", "limit": "250"},
                     {"op": "budget", "id": "budget-auto-tool-1d", "limit": "4.5"}], "a" * 16)
        apply.main()
        last = self.results()[-1]
        self.assertEqual(last["status"], "ok", last)
        self.assertNotIn(key, json.dumps(last))
        self.assertEqual(self.read("bifrost/env/bifrost.env"), env0 + f"VK_EXT_AUTO_TOOL={key}\n")
        self.assertEqual(os.stat(os.path.join(OPT, "bifrost/env/bifrost.env")).st_mode & 0o777, 0o600)
        gov = json.loads(self.read("bifrost/config/bifrost.json"))["governance"]
        self.assertEqual({b["id"]: b["max_limit"] for b in gov["budgets"]},
                         {"budget-librechat-1M": 250.0, "budget-auto-tool-1d": 4.5, "budget-auto-tool-1M": 40.0})
        self.assertEqual([(v["id"], v["value"], [p["provider"] for p in v["provider_configs"]]) for v in gov["virtual_keys"][1:]],
                         [("vk-auto-tool", "env.VK_EXT_AUTO_TOOL", ["anthropic"])])
        before = (self.read("bifrost/env/bifrost.env"), self.read("bifrost/config/bifrost.json"))
        for ops in ([{"op": "service", "action": "add", "name": "auto-tool", "day": "1", "month": "2", "key": "sk-bf-" + "cd34" * 12}],   # twice
                    [{"op": "service", "action": "add", "name": "crm", "day": "1", "month": "2", "key": key}],                       # key of another
                    [{"op": "service", "action": "add", "name": "onyx", "day": "1", "month": "2", "key": "sk-bf-" + "cd34" * 12}],
                    [{"op": "service", "action": "add", "name": "crm", "day": "1", "month": "2", "key": "x\nANTHROPIC_API_KEY=evil"}],
                    [{"op": "service", "action": "add", "name": "crm\nX=1", "day": "1", "month": "2", "key": "sk-bf-" + "cd34" * 12}],
                    [{"op": "service", "action": "remove", "name": "librechat"}],
                    [{"op": "budget", "id": "budget-nothing", "limit": "5"}], [{"op": "budget", "id": "budget-librechat-1M", "limit": "0"}],
                    [{"op": "budget", "id": "budget-librechat-1M", "limit": "1e9"}],
                    [{"op": "write", "path": "bifrost/config/bifrost.json", "text": "{}"}]):
            self.submit(ops, "b" * 16)
            apply.main()
            self.assertEqual(self.results()[-1]["status"], "rejected", ops)
            self.assertEqual((self.read("bifrost/env/bifrost.env"), self.read("bifrost/config/bifrost.json")), before, ops)
        self.submit([{"op": "service", "action": "remove", "name": "auto-tool"}], "c" * 16)
        apply.main()
        self.assertEqual(self.results()[-1]["status"], "ok")
        self.assertEqual(self.read("bifrost/env/bifrost.env"), env0)
        gov = json.loads(self.read("bifrost/config/bifrost.json"))["governance"]
        self.assertEqual(([v["id"] for v in gov["virtual_keys"]], [b["id"] for b in gov["budgets"]]), (["vk-librechat"], ["budget-librechat-1M"]))
        self.submit([{"op": "revert", "id": "c" * 16}], "d" * 16)                # the removed service comes back with its key
        apply.main()
        self.assertEqual(self.results()[-1]["status"], "ok")
        self.assertIn(f"VK_EXT_AUTO_TOOL={key}", self.read("bifrost/env/bifrost.env"))

    def test_icon_from_a_model(self):
        """Operation "icon": the answer of the model is data – only plain shapes reach the file; no usable answer, no change."""
        import http.server
        import threading
        answers = []

        class Model(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((self.headers.get("Authorization"), body["model"], body["messages"][0]["content"]))
                data = json.dumps({"choices": [{"message": {"content": answers.pop(0)}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        seen = []
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Model)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        os.environ["KIRA_ICON_URL"] = f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions"
        try:
            write(os.path.join(OPT, "kira/models.env"), "ICON_MODEL_DEFAULT=anthropic/claude-x\n")
            write(os.path.join(OPT, "kira/env/librechat.env"), "BIFROST_API_KEY=sk-bf-test-librechat-key\n")
            env = AGENT_ENV + "ICON=20-code.svg\n"
            ops = [{"op": "write", "path": "kira/agents/20-code.env", "text": env},
                   {"op": "icon", "file": "20-code", "title": "Code und Skripte", "description": "Hilft beim Programmieren"}]
            # a hostile answer: script, handler, link, foreign address, text – and one real shape
            answers.append('Here you go: <svg onload="alert(1)"><script>alert(1)</script><a href="https://evil.example.net"><text>x</text></a>'
                           '<image href="https://evil.example.net/x.png"/><rect x="14" y="16" width="36" height="30" rx="5" fill="#fff" '
                           'style="background:url(https://evil.example.net)" onclick="x()"/><path d="M20 26h24" stroke="accent" stroke-width="3"/></svg>')
            self.submit(ops, "a" * 16)
            apply.main()
            self.assertEqual(self.results()[-1]["status"], "ok", self.results()[-1])
            svg = self.read("kira/agents/20-code.svg")
            self.assertEqual(svg.count("<rect"), 2)                              # the tile and the one shape
            for bad in ("script", "onload", "onclick", "evil", "href", "style", "<text", "<image", "<a "):
                self.assertNotIn(bad, svg)
            self.assertRegex(svg, r'<path d="M20 26h24" stroke="#[0-9a-f]{6}" stroke-width="3" fill="none"/></svg>')
            self.assertEqual(self.read("kira/agents/20-code.env"), env)
            self.assertEqual(seen[0][:2], ("Bearer sk-bf-test-librechat-key", "anthropic/claude-x"))
            self.assertIn("Code und Skripte", seen[0][2])
            # ICON_MODEL of setup.env wins; two useless answers: refused, nothing changes
            write(os.path.join(OPT, "kira/env/setup.env"), 'ICON_MODEL="openai/gpt-y"\n')
            answers.extend(["Sorry, I cannot draw.", "<text>only text</text>"])
            self.submit([{"op": "write", "path": "kira/agents/20-code.md", "text": "neu\n"},
                         {"op": "icon", "file": "20-code", "title": "Anderer Titel"}], "b" * 16)
            apply.main()
            last = self.results()[-1]
            self.assertEqual(last["status"], "rejected")
            self.assertIn("icon could not be drawn", last["log"])
            self.assertEqual(seen[-1][1], "openai/gpt-y")
            self.assertEqual((self.read("kira/agents/20-code.svg"), self.read("kira/agents/20-code.md")), (svg, "alt\n"))
            for ops in ([{"op": "icon", "file": "../../etc/x", "title": "x"}], [{"op": "icon", "file": "20-code", "title": 'a"b'}],
                        [{"op": "icon", "file": "20-code", "title": "<script>"}], [{"op": "icon", "file": "20-code", "title": ""}],
                        [{"op": "write", "path": "kira/agents/20-code.svg", "text": "<svg/>"}]):
                self.submit(ops, "c" * 16)
                apply.main()
                self.assertEqual(self.results()[-1]["status"], "rejected", ops)
        finally:
            del os.environ["KIRA_ICON_URL"]
            srv.shutdown()
            srv.server_close()

    def test_settings_and_secrets(self):
        write(os.path.join(OPT, "bifrost/env/bifrost.env"), 'ANTHROPIC_API_KEY="alt"\nBIFROST_ENCRYPTION_KEY="bleibt"\n')
        # ordinary settings in the form of the schema; a key goes to its file and to setup.sh as an answer
        self.submit([{"op": "settings", "values": {"MESSAGE_LIMIT": "30", "CHAT_RETENTION": "90d", "TERMS_ENABLED": "true"}},
                     {"op": "secret", "id": "ANTHROPIC", "value": "sk-ant-test-NEUERSCHLUESSEL"},
                     {"op": "secret", "id": "NAS_PW", "value": "nas-kennwort-1"}], "a" * 16)
        apply.main()
        last = self.results()[-1]
        self.assertEqual(last["status"], "ok", last)
        setup = self.read("kira/env/setup.env")
        self.assertIn('MESSAGE_LIMIT="30"', setup)
        self.assertIn('LAN_BLOCK="true"', setup)
        self.assertEqual(self.read("bifrost/env/bifrost.env"), 'ANTHROPIC_API_KEY="sk-ant-test-NEUERSCHLUESSEL"\nBIFROST_ENCRYPTION_KEY="bleibt"\n')
        self.assertIn("(ANTHROPIC)", last["files"])
        everything = json.dumps(self.results()) + " ".join(os.listdir(apply.ADMIN))
        self.assertNotIn("NEUERSCHLUESSEL", everything)                                        # never in results
        self.assertNotIn("nas-kennwort", everything)
        self.assertNotIn(".answers", everything)                                                # answers file removed
        # protected settings: refused unless the server allows it
        for values in ({"LAN_BLOCK": "false"}, {"ADMIN_ALLOWED_IPS": "0.0.0.0/0"}, {"PRIVACY_GUARD": "false"}, {"LOG_CHAT_CONTENT": "true"},
                       {"GUARD_MODE": "observe"}, {"MESSAGE_LIMIT": "30", "ONYX_ALLOWED_IPS": "0.0.0.0/0"}):
            self.submit([{"op": "settings", "values": values}], "b" * 16)
            apply.main()
            self.assertEqual(self.results()[-1]["status"], "rejected", values)
            self.assertIn("protected", self.results()[-1]["log"])
        self.assertIn('LAN_BLOCK="true"', self.read("kira/env/setup.env"))
        # values in a wrong form, unknown keys, and the switch that allows protected changes itself
        for values in ({"MESSAGE_LIMIT": "viele"}, {"MESSAGE_LIMIT": "5000"}, {"KIRA_DOMAIN": "https://x"}, {"CHAT_RETENTION": "90"},
                       {"ADMIN_EDIT_PROTECTED": "true"}, {"UNKNOWN": "1"}, {"HELP_URL": 'https://x/"$(id)"'}, {"TERMS_ENABLED": "yes"},
                       {"MESSAGE_LIMIT": "30\nLAN_BLOCK=false"}, {"MESSAGE_LIMIT": 30}):
            self.submit([{"op": "settings", "values": values}], "c" * 16)
            apply.main()
            self.assertEqual(self.results()[-1]["status"], "rejected", values)
        for op in ({"op": "secret", "id": "CREDS_KEY", "value": "x"}, {"op": "secret", "id": "ANTHROPIC", "value": 'a"b'},
                   {"op": "secret", "id": "SLACK_URL", "value": "https://evil.example.com/x"}, {"op": "secret", "id": "NAS_PW", "value": ""}):
            self.submit([op], "d" * 16)
            apply.main()
            self.assertEqual(self.results()[-1]["status"], "rejected", op)
        # the server allows it: ADMIN_EDIT_PROTECTED=true in setup.env
        with open(os.path.join(OPT, "kira/env/setup.env"), "a") as fh:
            fh.write('ADMIN_EDIT_PROTECTED="true"\n')
        self.submit([{"op": "settings", "values": {"LAN_BLOCK": "false"}}], "e" * 16)
        apply.main()
        self.assertEqual(self.results()[-1]["status"], "ok")
        self.assertIn('LAN_BLOCK="false"', self.read("kira/env/setup.env"))

    def test_queue_is_untrusted(self):
        secret = os.path.join(OPT, "kira/env/librechat.env")
        os.symlink(secret, os.path.join(apply.PENDING, "1" * 16 + ".json"))                    # a link instead of a request
        write(os.path.join(apply.PENDING, "2" * 16 + ".json"), "{not json")
        write(os.path.join(apply.PENDING, "3" * 16 + ".json"), json.dumps(request(
            [{"op": "write", "path": "kira/env/librechat.env", "text": "CREDS_KEY=x\n"}], "3" * 16)))
        write(os.path.join(apply.PENDING, "evil.sh"), "#!/bin/sh\n")
        os.makedirs(os.path.join(apply.PENDING, "4" * 16 + ".json"))                           # a folder named like a request
        # a write through a linked folder must not leave the tree
        outside = os.path.join(TMP, "outside")
        os.makedirs(outside, exist_ok=True)
        shutil.rmtree(os.path.join(OPT, "kira/agents"))
        os.symlink(outside, os.path.join(OPT, "kira/agents"))
        write(os.path.join(apply.PENDING, "5" * 16 + ".json"), json.dumps(request(
            [{"op": "write", "path": "kira/agents/20-code.md", "text": "x\n"}], "5" * 16)))
        apply.main()
        self.assertEqual([r["status"] for r in self.results()[-5:]], ["rejected"] * 5)
        self.assertEqual(open(secret).read(), "CREDS_KEY=geheim\n")
        self.assertNotIn("geheim", open(os.path.join(apply.DATA, "changes.jsonl")).read())
        self.assertEqual(os.listdir(outside), [])
        self.assertEqual(os.listdir(apply.PENDING), [])


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
