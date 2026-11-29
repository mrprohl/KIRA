#!/usr/bin/env python3
"""Product page and login check.

1. kira/scripts/site-build.py: placeholders, optional links, refused values, stale files; the built page is static
   (no script, form, inline style, external resource) and German and English have the same structure.
2. kira/scripts/login-check.py against stand-ins for product page, KIRA, Keycloak and admin interface on 127.0.0.1:
   a correct setup passes every check, a careless one is caught check by check.
All values are invented."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BUILD = os.path.join(ROOT, "kira", "scripts", "site-build.py")
SRC = os.path.join(ROOT, "site", "src")
CHAT = "https://chat.example.com"
CSP = "default-src 'none'; style-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"

os.environ["KIRA_LOGIN_CHECK_ALLOW_HTTP"] = "1"
spec = importlib.util.spec_from_file_location("login_check", os.path.join(ROOT, "kira", "scripts", "login-check.py"))
lc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lc)


def build(out, **env):
    full = dict(os.environ, **dict({"SITE_CHAT_URL": CHAT}, **env))
    return subprocess.run([sys.executable, "-I", BUILD, SRC, out], env=full, capture_output=True, text=True)


class Build(unittest.TestCase):
    def test_build(self):
        with tempfile.TemporaryDirectory() as out:
            open(os.path.join(out, "old.html"), "w").write("stale")
            res = build(out, SITE_IMPRINT_URL="https://example.com/impressum?a=1&b=2")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(os.path.exists(os.path.join(out, "old.html")), "a stale file stayed")
            pages = {}
            for rel in ("index.html", "en/index.html"):
                text = pages[rel] = open(os.path.join(out, rel), encoding="utf-8").read()
                self.assertNotIn("{{", text)
                self.assertNotIn("<!--if", text)
                self.assertIn(f'href="{CHAT}"', text)
                self.assertIn('href="https://example.com/impressum?a=1&amp;b=2"', text)      # escaped, link kept
                self.assertEqual(len(re.findall(r"example\.com/(datenschutz|privacy)", text)), 0)   # not set → no link
                # static: nothing that runs or sends, nothing inline, nothing from elsewhere
                self.assertIsNone(re.search(r"<script|<form|<input|<iframe|<object|\son[a-z]+\s*=|javascript:|\sstyle\s*=|<style", text, re.I), rel)
                for url in re.findall(r'<(?:link|img)[^>]*?(?:href|src)="([^"]+)"', text):
                    self.assertTrue(url.startswith("/"), f"{rel}: external resource {url}")
                    if not url.endswith("/"):
                        self.assertTrue(os.path.isfile(os.path.join(out, url.lstrip("/"))), f"{rel}: {url} is missing")
                for target in re.findall(r'<a [^>]*href="(https?://[^"]+)"', text):
                    self.assertRegex(target, r"^https://(chat\.example\.com|example\.com/impressum|github\.com/)")
            shape = lambda t: re.sub(r">[^<]+<", "><", re.sub(r'(lang|hreflang|href|content|alt|aria-label)="[^"]*"', "", t))  # noqa: E731
            self.assertEqual(len(re.findall(r"<(section|h2|h3|li|dt)\b", pages["index.html"])),
                             len(re.findall(r"<(section|h2|h3|li|dt)\b", pages["en/index.html"])), "German and English differ in structure")
            self.assertEqual(len(shape(pages["index.html"]).splitlines()), len(shape(pages["en/index.html"]).splitlines()))
            css = open(os.path.join(out, "assets", "site.css"), encoding="utf-8").read()
            self.assertIsNone(re.search(r"@import|url\(\s*['\"]?(https?:)?//", css), "the style sheet loads from elsewhere")

    def test_refuses(self):
        with tempfile.TemporaryDirectory() as out:
            for env in ({"SITE_IMPRINT_URL": "http://example.com/x"}, {"SITE_IMPRINT_URL": 'https://example.com/"><script>'},
                        {"SITE_PRIVACY_URL": "javascript:alert(1)"}, {"SITE_CHAT_URL": ""}, {"SITE_REPO_URL": "https://example.com/a b"}):
                res = build(out, **env)
                self.assertNotEqual(res.returncode, 0, env)
                self.assertIn("site-build.py", res.stderr)


class Stand(BaseHTTPRequestHandler):
    """One stand-in per port; self.server.role and .bad decide what it answers."""
    def log_message(self, *args):
        pass

    def reply(self, status, body="", headers=(), ctype="text/html; charset=utf-8"):
        data = body.encode()
        self.send_response_only(status)             # without the Server header of http.server
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def secure(self):
        return [] if self.server.bad else [("Strict-Transport-Security", "max-age=31536000; includeSubDomains"), ("X-Content-Type-Options", "nosniff")]

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        role, bad = self.server.role, self.server.bad
        if role == "site":
            return self.reply(200 if bad else 405, "x")
        if role == "chat":
            return self.reply(200 if bad else 404, "{}", ctype="application/json")
        self.reply(404)

    def do_GET(self):  # noqa: N802
        role, bad, env = self.server.role, self.server.bad, self.server.env
        url = urllib.parse.urlsplit(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if role == "site":
            if url.path != "/":
                return self.reply(200 if bad else 404, "SECRET=1")
            page = env["page"] + ('<script src="https://cdn.example.net/x.js"></script><form><input name="pw"></form>' if bad else "")
            extra = [("Set-Cookie", "track=1")] if bad else [("Content-Security-Policy", CSP), ("X-Frame-Options", "DENY")]
            return self.reply(200, page, self.secure() + extra)
        if role == "chat":
            if url.path == "/login":
                return self.reply(200, "login", self.secure())
            if url.path == "/api/config":
                return self.reply(200, json.dumps({"emailLoginEnabled": bad, "registrationEnabled": bad, "passwordResetEnabled": False}), ctype="application/json")
            if url.path == "/oauth/openid":
                params = {"client_id": "kira", "response_type": "code", "scope": "openid", "redirect_uri": env["chat"] + "/oauth/openid/callback"}
                if not bad:
                    params.update(state="s" * 24, code_challenge="c" * 43, code_challenge_method="S256")
                cookie = "connect.sid=abc; Path=/" + ("" if bad else "; HttpOnly; Secure; SameSite=Lax")
                return self.reply(302, "", [("Location", env["issuer"] + "/protocol/openid-connect/auth?" + urllib.parse.urlencode(params)), ("Set-Cookie", cookie)])
            return self.reply(404)
        if role == "kc":
            if url.path.endswith("/.well-known/openid-configuration"):
                return self.reply(200, json.dumps({"issuer": env["issuer"], "authorization_endpoint": env["issuer"] + "/protocol/openid-connect/auth",
                                                   "code_challenge_methods_supported": ["plain", "S256"]}), ctype="application/json")
            if url.path.endswith("/protocol/openid-connect/auth"):
                if bad:
                    return self.reply(200, "login form")
                uri = q.get("redirect_uri", "")
                if uri != env["chat"] + "/oauth/openid/callback":
                    return self.reply(400, "Invalid parameter: redirect_uri")
                if q.get("response_type") != "code":
                    return self.reply(302, "", [("Location", uri + "?error=unauthorized_client")])
                if q.get("code_challenge_method") != "S256":
                    return self.reply(302, "", [("Location", uri + "?error=invalid_request&error_description=Missing+parameter%3A+code_challenge_method")])
                return self.reply(200, "login form")
            return self.reply(404)
        if role == "admin":
            if bad and self.headers.get("X-Auth-Request-Email"):
                return self.reply(200, "admin")
            return self.reply(302, "", [("Location", "/oauth2/start?rd=/")])
        self.reply(404)


class LoginCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.assertEqual(build(self.tmp.name).returncode, 0)
        self.env = {"page": open(os.path.join(self.tmp.name, "index.html"), encoding="utf-8").read()}
        self.servers = {}
        for role in ("site", "chat", "kc", "admin"):
            srv = ThreadingHTTPServer(("127.0.0.1", 0), Stand)
            srv.role, srv.bad, srv.env, srv.daemon_threads = role, False, self.env, True
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.servers[role] = srv
        url = lambda role: f"http://127.0.0.1:{self.servers[role].server_address[1]}"  # noqa: E731
        self.site, self.chat, self.admin = url("site"), url("chat"), url("admin")
        self.issuer = url("kc") + "/realms/kira"
        self.env.update(chat=self.chat, issuer=self.issuer)

    def tearDown(self):
        for srv in self.servers.values():
            srv.shutdown()
            srv.server_close()
        self.tmp.cleanup()

    def run_checks(self, bad=False):
        for srv in self.servers.values():
            srv.bad = bad
        lc.RESULTS.clear()
        lc.check_site(self.site, CHAT)
        started = lc.check_chat(self.chat, self.issuer, "kira")
        lc.check_keycloak(self.issuer, started)
        lc.check_admin(self.admin)
        return {r["id"]: r["state"] for r in lc.RESULTS}

    def test_good(self):
        got = self.run_checks()
        self.assertEqual({k: v for k, v in got.items() if v != "ok"}, {}, got)
        for ident in ("site-csp", "site-login", "site-get", "chat-emailLoginEnabled", "chat-pkce", "chat-state", "chat-callback",
                      "kc-foreign", "kc-wide", "kc-implicit", "kc-pkce", "admin-login", "admin-forged"):
            self.assertIn(ident, got)

    def test_bad(self):
        got = self.run_checks(bad=True)
        for ident in ("site-hsts", "site-csp", "site-frame", "site-cookie", "site-script", "site-noform", "site-own", "site-get", "site-hidden-.env",
                      "chat-emailLoginEnabled", "chat-registrationEnabled", "chat-post-api-auth-login", "chat-pkce", "chat-state",
                      "kc-foreign", "kc-implicit", "admin-forged"):
            self.assertEqual(got.get(ident), "FAIL", f"{ident}: {got.get(ident)}")
        for ident in ("kc-wide", "kc-pkce", "chat-cookie-connect.sid"):
            self.assertEqual(got.get(ident), "WARN", f"{ident}: {got.get(ident)}")
        self.assertEqual(got.get("chat-passwordResetEnabled"), "ok")

    def test_login_link(self):
        lc.RESULTS.clear()
        lc.check_site(self.site, "https://other.example.com")      # the page links to chat.example.com – not what is expected
        self.assertEqual({r["id"]: r["state"] for r in lc.RESULTS}["site-login"], "FAIL")


if __name__ == "__main__":
    unittest.main()
