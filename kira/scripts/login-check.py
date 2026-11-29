#!/usr/bin/env python3
# ============================================================================
# login-check.py – checks the login of KIRA from the outside, the way an attacker's browser would see it.
#
#   python3 -I /opt/kira/scripts/login-check.py            on the server: addresses from env/setup.env and librechat.env
#   python3 -I login-check.py --chat https://chat.example.com --issuer https://id.example.com/realms/kira \
#           --client kira [--site https://example.com] [--admin https://admin.example.com] [--json]
#
# It only sends requests anyone can send: no password, no account, nothing is changed. Run it from a network that
# reaches the public addresses (the admin interface answers 404 to addresses that are not allowed – that counts as ok).
#
#   product page   static, the headers that forbid script/frames, no cookie, only GET, "Log in" leads to KIRA only
#   KIRA           no password login, no registration, no password reset; the login starts at Keycloak with the
#                  authorization code flow, PKCE (S256), state and the exact callback address
#   Keycloak       refuses a foreign or widened redirect address, the implicit flow and a login without PKCE
#   admin          nothing without a login, forged login headers change nothing
#
# Result per check: ok / WARN (works, but weaker than it could be) / FAIL / skip. Exit 1 if a check fails.
# It does not replace a penetration test: it cannot see inside Keycloak (brute-force protection, password rules,
# second factor – see kira/SECURITY.md, section "Login").
# ============================================================================
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

KIRA = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOW_HTTP = os.environ.get("KIRA_LOGIN_CHECK_ALLOW_HTTP") == "1"      # tests against a local stand-in only
RESULTS = []


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


class Answer:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    def get(self, name):
        return self.headers.get(name) or ""

    def cookies(self):
        return self.headers.get_all("Set-Cookie") or []


def fetch(url, method="GET", data=None, headers=None):
    """One request without following redirects → Answer, or None if the address cannot be reached."""
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method, headers=dict(
        {"User-Agent": "kira-login-check", "Accept": "*/*"}, **({"Content-Type": "application/json"} if body else {}), **(headers or {})))
    try:
        with OPENER.open(req, timeout=12) as res:
            return Answer(res.status, res.headers, res.read(400000).decode("utf-8", "replace"))
    except urllib.error.HTTPError as err:
        return Answer(err.code, err.headers, err.read(400000).decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def note(state, ident, text):
    RESULTS.append({"state": state, "id": ident, "text": text})


def check(ident, good, text, bad=None, level="FAIL"):
    note("ok" if good else level, ident, text if good else (bad or text))
    return good


def env_file(path):
    out = {}
    try:
        for line in open(path, encoding="utf-8"):
            m = re.match(r'^([A-Z0-9_]+)="?([^"\n]*)"?\s*$', line)
            if m:
                out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def transport(ident, url):
    good = url.startswith("https://") or ALLOW_HTTP
    check(ident, good, f"{url} uses HTTPS", f"{url} does not use HTTPS")
    return good


def headers_common(prefix, res):
    hsts = res.get("Strict-Transport-Security")
    m = re.search(r"max-age=(\d+)", hsts)
    check(prefix + "-hsts", bool(m) and int(m.group(1)) >= 15552000, "HSTS for at least 180 days",
          f"Strict-Transport-Security is missing or short ({hsts or 'none'}) – a first visit can be downgraded to HTTP")
    check(prefix + "-nosniff", res.get("X-Content-Type-Options").lower() == "nosniff", "X-Content-Type-Options: nosniff",
          "X-Content-Type-Options: nosniff is missing")
    check(prefix + "-server", not res.get("Server"), "no Server header",
          f"the Server header names the software ({res.get('Server')})", "WARN")


def check_site(site, chat):
    if not transport("site-https", site):
        return
    res = fetch(site + "/")
    if not check("site-reach", bool(res) and res.status == 200, "the product page answers",
                 f"the product page does not answer with 200 ({res.status if res else 'not reachable'})"):
        return
    headers_common("site", res)
    csp = res.get("Content-Security-Policy")
    check("site-csp", "default-src 'none'" in csp and "script-src" not in csp and "unsafe" not in csp,
          "Content-Security-Policy forbids every script", f"Content-Security-Policy allows more than the page needs ({csp or 'none'})")
    check("site-frame", "frame-ancestors 'none'" in csp or res.get("X-Frame-Options").upper() == "DENY",
          "the page cannot be framed (clickjacking)", "the page can be embedded in a foreign frame")
    check("site-form", "form-action 'none'" in csp, "forms are forbidden by the policy", "the policy does not forbid forms", "WARN")
    check("site-cookie", not res.cookies(), "the page sets no cookie", "the page sets a cookie")
    html = res.body
    check("site-script", not re.search(r"<script|<iframe|<object|<embed|\son[a-z]+\s*=|javascript:", html, re.I),
          "no script, frame or event handler in the page", "the page contains script, a frame or an event handler")
    check("site-noform", not re.search(r"<form|<input", html, re.I), "no form in the page – nothing can be typed in here",
          "the page contains a form or input field")
    foreign = [u for u in re.findall(r'<(?:link|img|script|source|video|audio)[^>]*?(?:href|src)="([^"]+)"', html, re.I)
               if re.match(r"(https?:)?//", u)]
    check("site-own", not foreign, "styles and images come from the page itself", f"the page loads from elsewhere: {', '.join(foreign[:3])}")
    logins = set(re.findall(r'<a class="button" href="([^"]+)"', html))
    wanted = {chat, chat + "/"}
    targets = {u for u in logins if not u.startswith(("https://github.com/",))}
    check("site-login", bool(targets) and targets <= wanted, f"\"Log in\" leads to {chat} and nowhere else",
          f"\"Log in\" leads to {', '.join(sorted(targets)) or 'nothing'} – expected {chat}")
    post = fetch(site + "/", method="POST", data={"x": 1})
    check("site-get", bool(post) and post.status in (403, 405), "the page only accepts GET",
          f"a POST is answered with {post.status if post else 'no answer'}")
    for path in ("/.env", "/.git/config"):
        hidden = fetch(site + path)
        check("site-hidden" + path.replace("/", "-"), bool(hidden) and hidden.status in (403, 404), f"{path} is not served",
              f"{path} is answered with {hidden.status if hidden else 'no answer'}")
    if site.startswith("https://"):
        plain = fetch("http://" + site[len("https://"):] + "/")
        check("site-redirect", bool(plain) and plain.status in (301, 308) and plain.get("Location").startswith("https://"),
              "HTTP is redirected to HTTPS", "HTTP is not redirected to HTTPS (or port 80 is closed)", "WARN")


def check_chat(chat, issuer, client):
    """→ the authorization address the login of KIRA starts at (for the Keycloak checks), or None."""
    if not transport("chat-https", chat):
        return None
    res = fetch(chat + "/login")
    if not check("chat-reach", bool(res) and res.status in (200, 302, 303), "KIRA answers",
                 f"KIRA does not answer ({res.status if res else 'not reachable'})"):
        return None
    headers_common("chat", res)
    cfg = fetch(chat + "/api/config")
    try:
        cfg = json.loads(cfg.body) if cfg and cfg.status == 200 else None
    except ValueError:
        cfg = None
    if cfg is None:
        note("WARN", "chat-config", "/api/config of KIRA could not be read – password login and registration not checked this way")
    else:
        for key, text in (("emailLoginEnabled", "login with e-mail and password"), ("registrationEnabled", "registration"),
                          ("passwordResetEnabled", "password reset")):
            if key not in cfg:
                note("WARN", "chat-" + key, f"KIRA does not say whether {text} is on ({key} missing in /api/config)")
            else:
                check("chat-" + key, cfg[key] is False, f"{text} is switched off", f"{text} is switched ON – the login must go via Keycloak only")
    for path, data, text in (("/api/auth/login", {"email": "login-check@example.invalid", "password": "login-check-0000"}, "a password login"),
                             ("/api/auth/register", {"email": "login-check@example.invalid", "name": "check", "username": "check",
                                                     "password": "login-check-0000", "confirm_password": "login-check-0000"}, "a registration")):
        ans = fetch(chat + path, method="POST", data=data)
        check("chat-post" + path.replace("/", "-"), bool(ans) and ans.status not in (200, 201), f"{text} is refused ({ans.status if ans else '-'})",
              f"{text} is accepted ({ans.status if ans else 'no answer'})")
    start = fetch(chat + "/oauth/openid")
    loc = start.get("Location") if start else ""
    if not check("chat-oidc", bool(start) and start.status in (302, 303) and loc.startswith(issuer + "/"),
                 "the login starts at Keycloak", f"/oauth/openid does not lead to {issuer} ({loc[:120] or (start.status if start else 'not reachable')})"):
        return None
    q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query).items()}
    check("chat-code", q.get("response_type") == "code", "authorization code flow", f"response_type is {q.get('response_type')}, not code")
    check("chat-pkce", q.get("code_challenge_method") == "S256" and len(q.get("code_challenge", "")) >= 43,
          "PKCE with S256", "the login is started without PKCE (S256)")
    check("chat-state", len(q.get("state", "")) >= 16, "state against forged answers (CSRF)", "the login is started without a state value")
    check("chat-callback", q.get("redirect_uri") == chat + "/oauth/openid/callback", "the callback is exactly /oauth/openid/callback of KIRA",
          f"unexpected callback address {q.get('redirect_uri')}")
    check("chat-client", not client or q.get("client_id") == client, f"client {q.get('client_id')}", f"client is {q.get('client_id')}, expected {client}")
    for cookie in start.cookies():
        name = cookie.split("=", 1)[0]
        flags = cookie.lower()
        check("chat-cookie-" + name, "httponly" in flags and ("secure" in flags or ALLOW_HTTP), f"cookie {name}: HttpOnly and Secure",
              f"cookie {name} of the login lacks HttpOnly or Secure", "WARN")
    return loc.split("?", 1)[0], q


def rejected(res, redirect_uri):
    """Did Keycloak refuse the request (error page, or back to the client with error=) instead of showing a login?"""
    if res is None:
        return None
    if res.status in (400, 401, 403):
        return True
    loc = res.get("Location")
    return res.status in (302, 303) and loc.startswith(redirect_uri) and "error=" in loc


def check_keycloak(issuer, started):
    if not transport("kc-https", issuer):
        return
    conf = fetch(issuer + "/.well-known/openid-configuration")
    try:
        conf = json.loads(conf.body) if conf and conf.status == 200 else None
    except ValueError:
        conf = None
    if not check("kc-reach", conf is not None, "Keycloak publishes its configuration", f"{issuer}/.well-known/openid-configuration cannot be read"):
        return
    check("kc-issuer", conf.get("issuer") == issuer, "the issuer matches", f"Keycloak names another issuer ({conf.get('issuer')})")
    check("kc-s256", "S256" in (conf.get("code_challenge_methods_supported") or []), "Keycloak supports PKCE with S256", "Keycloak does not list S256")
    if not started:
        note("skip", "kc-requests", "the requests to Keycloak need a working login start of KIRA")
        return
    auth, q = started
    check("kc-endpoint", auth == conf.get("authorization_endpoint"), "KIRA uses the authorization address Keycloak publishes",
          f"KIRA starts at {auth}, Keycloak publishes {conf.get('authorization_endpoint')}")
    good = q["redirect_uri"]
    base = good.rsplit("/oauth/openid/callback", 1)[0]

    def ask(change, drop=()):
        params = {k: v for k, v in dict(q, **change).items() if k not in drop}
        return fetch(auth + "?" + urllib.parse.urlencode(params)), params.get("redirect_uri", "")

    for ident, uri, text in (("kc-foreign", "https://login-check.invalid/callback", "a foreign redirect address"),
                             ("kc-wide", base + "/login-check", "another path on the domain of KIRA (wildcard)"),
                             ("kc-http", "http://" + good.split("://", 1)[1], "the callback without HTTPS")):
        if ident == "kc-http" and good.startswith("http://"):
            continue
        res, _ = ask({"redirect_uri": uri})
        back = bool(res) and res.status in (302, 303) and res.get("Location").startswith(uri)
        state = rejected(res, "\0") and not back
        if res is None:
            note("WARN", ident, "Keycloak did not answer the test request")
        else:
            check(ident, bool(state), f"Keycloak refuses {text}", f"Keycloak ACCEPTS {text} ({uri}) – set the exact redirect URI in the client, no *",
                  "WARN" if ident == "kc-wide" else "FAIL")
    res, uri = ask({"response_type": "token"}, drop=("code_challenge", "code_challenge_method"))
    state = rejected(res, uri)
    check("kc-implicit", bool(state), "the implicit flow is refused", "Keycloak accepts the implicit flow (response_type=token) – switch it off in the client")
    res, uri = ask({}, drop=("code_challenge", "code_challenge_method"))
    state = rejected(res, uri)
    check("kc-pkce", bool(state), "a login without PKCE is refused",
          "Keycloak accepts a login without PKCE – KIRA always sends it; to enforce it switch on \"Require PKCE\" (S256) in the client", "WARN")


def check_admin(admin):
    if not transport("admin-https", admin):
        return
    for ident, headers, text in (("admin-login", {}, "nothing without a login"),
                                 ("admin-forged", {"X-Auth-Request-Email": "login-check@example.invalid", "X-Auth-Request-Groups": "kira-admins",
                                                   "X-Forwarded-Email": "login-check@example.invalid"}, "forged login headers change nothing")):
        res = fetch(admin + "/", headers=headers)
        if res is None:
            note("WARN", ident, "the admin interface is not reachable from here")
            continue
        check(ident, res.status in (302, 303, 401, 403, 404), f"admin interface: {text} ({res.status})",
              f"the admin interface answers {res.status} without a login")


def main():
    ap = argparse.ArgumentParser(description="Checks the login of KIRA from the outside.")
    for name in ("chat", "issuer", "client", "site", "admin"):
        ap.add_argument("--" + name, default="")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    setup, lc = env_file(os.path.join(KIRA, "env", "setup.env")), env_file(os.path.join(KIRA, "env", "librechat.env"))
    host = lambda key, on=None: "https://" + setup[key] if setup.get(key) and (on is None or setup.get(on) == "true") else ""  # noqa: E731
    chat = (args.chat or host("KIRA_DOMAIN")).rstrip("/")
    issuer = (args.issuer or lc.get("OPENID_ISSUER", "")).rstrip("/")
    client = args.client or lc.get("OPENID_CLIENT_ID", "")
    site = (args.site or host("SITE_DOMAIN", "SITE_ENABLED")).rstrip("/")
    admin = (args.admin or host("ADMIN_DOMAIN", "ADMIN_ENABLED")).rstrip("/")
    if not chat or not issuer:
        sys.exit("login-check.py: --chat and --issuer are needed (or run it on the server, where env/setup.env and env/librechat.env exist).")
    if site:
        check_site(site, chat)
    started = check_chat(chat, issuer, client)
    check_keycloak(issuer, started)
    if admin:
        check_admin(admin)
    failed = [r for r in RESULTS if r["state"] == "FAIL"]
    warned = [r for r in RESULTS if r["state"] == "WARN"]
    if args.json:
        print(json.dumps(RESULTS, ensure_ascii=False, indent=1))
    else:
        for r in RESULTS:
            print(f"{r['state']:<5} {r['id']:<28} {r['text']}")
        print(f"\n{len(RESULTS) - len(failed) - len(warned)} ok, {len(warned)} warnings, {len(failed)} failed.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
