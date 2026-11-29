#!/usr/bin/env python3
# ============================================================================
# install-wizard.py – the first installation of KIRA in the browser instead of the questions of setup.sh.
#   bash /opt/kira/setup.sh --web
#
# Starts a small web server on this host, ONLY on 127.0.0.1 – API keys and secrets are typed into it, and there is no
# certificate yet. Reach it through an SSH tunnel from your computer:
#     ssh -L 8765:127.0.0.1:8765 <user>@<server>      then open  http://localhost:8765
# and enter the one-time code this script prints. The pages ask what setup.sh would ask (the same description of the
# settings as the admin interface: admin/app/kiraadmin/settings.json), write env/setup.env and run
#     bash /opt/kira/setup.sh --apply
# with the keys and secrets handed over in a file only root can read (removed afterwards). The output of setup.sh is
# shown; if it stops, correct the values and start again. The server ends after the installation, after 60 minutes
# without a request or with Ctrl+C. It refuses to start if KIRA is already set up (env/setup.env exists) – then the
# admin interface or setup.sh is the way.
# Python standard library only.
# ============================================================================
import hmac
import html
import ipaddress
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.realpath(__file__))
KIRA = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(KIRA, "..", "admin", "app"))
from kiraadmin import settings as S  # noqa: E402

STATIC = os.path.join(KIRA, "..", "admin", "app", "kiraadmin", "static")
SETUP_ENV = os.path.join(KIRA, "env", "setup.env")
PORT = int(os.environ.get("KIRA_WIZARD_PORT", "8765"))
# setup.sh --web-lan: listen on every address of this server instead of 127.0.0.1 only (unencrypted in the own network)
BIND = os.environ.get("KIRA_WIZARD_BIND", "127.0.0.1")
LAN = BIND != "127.0.0.1"
IDLE = 3600
SCHEMA = S.load()
KEYCLOAK = {"id": "keycloak", "title": {"de": "Keycloak", "en": "Keycloak"}, "fields": []}
BUDGETS = {"id": "budgets", "title": {"de": "Budgets", "en": "Budgets"}, "fields": []}
STEPS = [SCHEMA["sections"][0], KEYCLOAK] + SCHEMA["sections"][1:] + [BUDGETS]


class State:
    def __init__(self):
        self.code = os.environ.get("KIRA_WIZARD_CODE") or secrets.token_urlsafe(9)
        self.session = None            # cookie value after the code was entered
        self.tries = 0
        self.values = {"KIRA_LANGUAGE": os.environ.get("KIRA_WIZARD_LANG", "de"), "LAN_BLOCK": "true",
                       "AGENT_GROUPS": "true", "ADMIN_ENABLED": "true", "GUARD_MODE": "observe"}
        self.secrets = {}
        self.done = set()              # ids of the steps already filled in
        self.log, self.running, self.result = [], False, None
        self.last = time.time()

    @property
    def lang(self):
        return "en" if self.values.get("KIRA_LANGUAGE") == "en" else "de"


ST = State()


def tr(de, en):
    return en if ST.lang == "en" else de


def e(value):
    return html.escape("" if value is None else str(value), quote=True)


def keycloak_given():
    """setup-realm.sh may have left the client of KIRA in env/keycloak-client.env – then setup.sh does not ask."""
    return os.path.isfile(os.path.join(KIRA, "env", "keycloak-client.env"))


def page(title, body, step=None):
    nav = ""
    if ST.session:
        items = []
        for s in STEPS:
            cur = ' aria-current="page"' if step == s["id"] else ""
            mark = " ✓" if s["id"] in ST.done else ""
            items.append(f'<a href="/step/{s["id"]}"{cur}>{e(s["title"][ST.lang])}{mark}</a>')
        cur = ' aria-current="page"' if step == "summary" else ""
        items.append(f'<a href="/summary"{cur}>{e(tr("Zusammenfassung und Start", "Summary and start"))}</a>')
        nav = f'<nav class="side" aria-label="{e(tr("Schritte", "Steps"))}">{"".join(items)}</nav>'
    return f"""<!doctype html><html lang="{ST.lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{e(title)} – KIRAhub</title>
<link rel="stylesheet" href="/static/app.css"><link rel="icon" href="/static/icon.svg">
<script src="/static/app.js" defer></script><noscript><link rel="stylesheet" href="/static/noscript.css"></noscript></head><body>
<header class="top"><span class="brand"><img src="/static/icon.svg" alt="" width="28" height="28"><span>KIRA<span class="hub">hub</span> {e(tr("einrichten", "setup"))}</span></span>
<nav class="lang" aria-label="{e(tr("Sprache", "Language"))}"><a href="/lang/de" lang="de"{' aria-current="true"' if ST.lang == "de" else ""}>Deutsch</a><a href="/lang/en" lang="en"{' aria-current="true"' if ST.lang == "en" else ""}>English</a></nav></header>
<div class="frame">{nav or "<span></span>"}<main id="main"><div class="head"><h1>{e(title)}</h1></div>{body}</main></div></body></html>"""


def token_field():
    return f'<input type="hidden" name="csrf" value="{e(hmac.new(ST.session.encode(), b"form", "sha256").hexdigest()[:32])}">'


def step_fields(step):
    """The schema section of a step with the questions that only setup.sh asks (keys, secrets, budgets)."""
    if step["id"] == "budgets":
        rows = []
        for b in SCHEMA["budgets"]:
            dim = "" if S.applies(b, ST.values) else " field-off"
            hint = f'<p class="hint">{e(b["help"][ST.lang])}</p>' if b.get("help") else ""
            rows.append(f'<div class="field{dim}"{S.cond_attrs(b)}><label for="b_{b["id"]}">{e(b["label"][ST.lang])}</label>{hint}'
                        f'<input id="b_{b["id"]}" name="b_{b["id"]}" value="{e(ST.secrets.get(b["id"], ""))}" inputmode="decimal" autocomplete="off"></div>')
        return "".join(rows)
    return S.render(SCHEMA, step, ST.values, ST.lang, first=True, given=set(ST.secrets), examples=models_env())


def page_step(step, errors=()):
    notes = "".join(f'<p class="note note-critical">{e(x)}</p>' for x in errors)
    hint = tr("Weitere Felder erscheinen, sobald ihr Schalter an ist. Leer heißt: die Vorgabe.",
              "More fields appear once their switch is on. Empty means: the default.")
    if step["id"] == "keycloak":
        hint = tr("Der Client von KIRA im Keycloak-Realm (kira/INSTALL.md, Abschnitt Keycloak).",
                  "The client of KIRA in the Keycloak realm (kira/INSTALL.md, section Keycloak).")
        if keycloak_given():
            hint += " " + tr("Issuer, Client-ID und Secret stehen schon in env/keycloak-client.env – die drei Felder können leer bleiben.",
                             "Issuer, client ID and secret are already in env/keycloak-client.env – the three fields can stay empty.")
    if step["id"] == "budgets":
        hint = tr("In USD je Zeitfenster. Ist ein Budget aufgebraucht, lehnt Bifrost weitere Anfragen ab. Später ändern: in /opt/bifrost/config/bifrost.json, dann docker restart bifrost.",
                  "In USD per time window. Once a budget is used up, Bifrost refuses further requests. To change it later: in /opt/bifrost/config/bifrost.json, then docker restart bifrost.")
    body = (f'{notes}<section class="panel"><p class="hint">{e(hint)}</p><form class="form form-wide settings" method="post" action="/step/{step["id"]}">'
            f'{token_field()}{step_fields(step)}<button>{e(tr("Speichern und weiter", "Save and continue"))}</button></form></section>')
    return page(step["title"][ST.lang], body, step["id"])


def save_step(step, form):
    errors = []
    if step["id"] == "budgets":
        for b in SCHEMA["budgets"]:
            value = form.get("b_" + b["id"], "").strip().replace(",", ".")
            if re.fullmatch(S.FORMS["money"], value):
                ST.secrets[b["id"]] = value
            elif S.applies(b, ST.values):
                errors.append(tr(f"{b['label']['de']}: ein Betrag wie 25 oder 7.5.", f"{b['label']['en']}: an amount like 25 or 7.5."))
        return errors
    if step["fields"]:
        values, _, errors = S.read_form(SCHEMA, step, form, ST.values, ST.lang, first=False)
        ST.values.update(values)
    for sec in SCHEMA["secrets"]:                         # keys and secrets: required unless optional or already entered
        if sec["section"] != step["id"]:
            continue
        try:
            value = S.check_secret(sec, form.get("secret_" + sec["id"], ""))
        except S.Invalid as err:
            errors.append(f"{sec['label'][ST.lang]}: {err.args[0][1 if ST.lang == 'en' else 0]}.")
            continue
        if value:
            ST.secrets[sec["id"]] = value
        given = sec["id"] in ST.secrets or (sec["id"] in ("ISSUER", "CLIENT_ID", "CLIENT_SECRET") and keycloak_given())
        if not given and not sec.get("optional") and S.applies(sec, ST.values):
            errors.append(tr(f"{sec['label']['de']} fehlt.", f"{sec['label']['en']} is missing."))
    if step["id"] == "providers" and not (ST.secrets.get("ANTHROPIC") or ST.secrets.get("OPENAI") or ST.secrets.get("AZURE_KEY")):
        errors.append(tr("Mindestens ein Anbieter-Schlüssel wird gebraucht.", "At least one provider key is needed."))
    return list(dict.fromkeys(errors))


def models_env():
    out = {}
    for path in (os.path.join(KIRA, "models.env"), os.path.join(KIRA, "env", "models.env")):
        try:
            for line in open(path, encoding="utf-8"):
                m = re.match(r'^([A-Z_]+)="?([^"]*)"?\s*$', line.strip())
                if m:
                    out[m.group(1)] = m.group(2)
        except OSError:
            pass
    return out


def replacements():
    """With only one of Anthropic and OpenAI: send the models of the missing one to their default fallback."""
    have = {p for p, key in (("anthropic", "ANTHROPIC"), ("openai", "OPENAI")) if ST.secrets.get(key)}
    if len(have) != 1:
        return ""
    pairs = []
    for item in models_env().get("DEFAULT_FALLBACKS", "").split():
        src, _, dst = item.partition("=")
        if src.split("/")[0] not in have and dst.split("/")[0] in have:
            pairs.append(f"{src}={dst}")
    return " ".join(pairs)


def page_summary(errors=()):
    missing = [s["title"][ST.lang] for s in STEPS if s["id"] not in ST.done]
    rows = []
    for s in SCHEMA["sections"]:
        for f in s["fields"]:
            value = ST.values.get(f["key"], "")
            if S.applies(f, ST.values) and value not in ("", "false"):
                shown = tr("ja", "yes") if value == "true" else value
                rows.append(f"<tr><td>{e(f['label'][ST.lang])}</td><td>{e(shown)}</td></tr>")
    for sec in SCHEMA["secrets"]:
        if sec["id"] in ST.secrets:
            shown = ST.secrets[sec["id"]] if sec.get("plain") else tr("eingetragen", "entered")
            rows.append(f"<tr><td>{e(sec['label'][ST.lang])}</td><td>{e(shown)}</td></tr>")
    notes = "".join(f'<p class="note note-critical">{e(x)}</p>' for x in errors)
    if missing:
        notes += f'<p class="note note-warning">{e(tr("Noch nicht ausgefüllt: ", "Not filled in yet: ") + ", ".join(missing))}</p>'
    start = "" if missing else (f'<form class="form" method="post" action="/install">{token_field()}'
                                f'<button>{e(tr("Installation starten", "Start the installation"))}</button></form>')
    body = (f'{notes}<section class="panel"><h2>{e(tr("Das wird eingerichtet", "This will be set up"))}</h2>'
            f'<p class="hint">{e(tr("setup.sh erzeugt alle Geheimnisse und Konfigurationen, lädt die Images und startet die Container – je nach Leitung und Modulen 10 bis 60 Minuten.", "setup.sh generates all secrets and configuration, pulls the images and starts the containers – 10 to 60 minutes depending on the line and the modules."))}</p>'
            f'<div class="table-wrap"><table class="plain"><tbody>{"".join(rows)}</tbody></table></div>{start}</section>')
    return page(tr("Zusammenfassung und Start", "Summary and start"), body, "summary")


def write_env():
    """env/setup.env with every setting of the schema (empty = default), as setup.sh writes it."""
    os.makedirs(os.path.dirname(SETUP_ENV), mode=0o700, exist_ok=True)
    lines = ["# KIRA – settings, written by the installation in the browser (scripts/install-wizard.py); maintained by setup.sh"]
    for s in SCHEMA["sections"]:
        for f in s["fields"]:
            if f["key"] == "KIRA_TIMEZONE" and not ST.values.get(f["key"]):
                continue                                    # setup.sh takes the server's time zone
            value = ST.values.get(f["key"], "false" if f["type"] == "bool" else "")
            if not S.applies(f, ST.values):
                value = "false" if f["type"] == "bool" else ""
            if f["key"] == "LOGIN_DURATION" and not value:
                value = "30d"                               # setup.sh asks again for an empty value
            lines.append(f'{f["key"]}="{value}"')
    lines.append('GUARD_TEST_OWN_KEY="false"')
    repl = replacements()
    if repl:
        lines.append(f'MODEL_REPLACEMENTS="{repl}"')
    fd = os.open(SETUP_ENV, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def install():
    """Runs setup.sh --apply; its output goes to ST.log, the exit code to ST.result."""
    answers = os.path.join(KIRA, "env", ".install-answers")
    try:
        write_env()
        fd = os.open(answers, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            given = dict({s["id"]: "" for s in SCHEMA["secrets"] if s.get("optional")}, **ST.secrets)   # optional: "empty"
            fh.writelines(f"{k}={v}\n" for k, v in given.items())
        cmd = os.environ.get("KIRA_SETUP_CMD", "").split() or ["bash", os.path.join(KIRA, "setup.sh"), "--apply"]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=dict(os.environ, KIRA_ANSWERS=answers), text=True, errors="replace")
        for line in proc.stdout:
            for value in ST.secrets.values():                # never show a key or secret
                if len(value) >= 8:
                    line = line.replace(value, "…")
            ST.log.append(line.rstrip("\n"))
        ST.result = proc.wait()
    except OSError as err:
        ST.log.append(f"Error: {err.strerror}")
        ST.result = 1
    finally:
        try:
            os.unlink(answers)
        except OSError:
            pass
        ST.running = False


def page_progress():
    log = "\n".join(ST.log[-200:])
    if ST.running:
        state = f'<p class="note note-warning">{e(tr("setup.sh läuft … diese Seite lädt sich alle 5 Sekunden neu.", "setup.sh is running … this page reloads every 5 seconds."))}</p>'
    elif ST.result == 0:
        admin = ST.values.get("ADMIN_DOMAIN") if ST.values.get("ADMIN_ENABLED") == "true" else ""
        state = (f'<p class="note"><strong>{e(tr("KIRA ist eingerichtet.", "KIRA is set up."))}</strong> '
                 f'{e(tr("Die nächsten Schritte stehen am Ende der Ausgabe unten (DNS, Keycloak, Selbsttest).", "The next steps are at the end of the output below (DNS, Keycloak, self-test)."))} '
                 + (e(tr(f"Die Admin-Oberfläche: https://{admin}. ", f"The admin interface: https://{admin}. ")) if admin else "")
                 + e(tr("Dieses Fenster und den SSH-Tunnel können Sie schließen – der Assistent beendet sich.", "You can close this window and the SSH tunnel – the assistant ends itself.")) + "</p>")
    else:
        state = (f'<p class="note note-critical">{e(tr("setup.sh hat abgebrochen – die letzte Zeile unten nennt den Grund. Werte korrigieren und erneut starten.", "setup.sh stopped – the last line below gives the reason. Correct the values and start again."))} '
                 f'<a href="/summary">{e(tr("Zur Zusammenfassung", "To the summary"))}</a></p>')
    body = f'{state}<section class="panel"><h2>{e(tr("Ausgabe von setup.sh", "Output of setup.sh"))}</h2><pre class="diff">{e(log)}</pre></section>'
    out = page(tr("Installation", "Installation"), body, "summary")
    return out.replace("<head>", '<head><meta http-equiv="refresh" content="5">', 1) if ST.running else out


class Handler(BaseHTTPRequestHandler):
    server_version = "kira-install"
    sys_version = ""

    def log_message(self, fmt, *args):  # noqa: D102
        pass

    def send(self, code, body, ctype="text/html; charset=utf-8", extra=()):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; form-action 'self'; "
                                                    "frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Cache-Control", "no-store" if ctype.startswith("text/html") else "private, max-age=300")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def authed(self):
        cookie = self.headers.get("Cookie") or ""
        m = re.search(r"(?:^|;\s*)kira_install=([A-Za-z0-9_-]+)", cookie)
        return bool(ST.session and m and hmac.compare_digest(m.group(1), ST.session))

    def host_ok(self):
        """Only requests addressed to this machine itself (protects against a web page calling 127.0.0.1 by name)."""
        host = (self.headers.get("Host") or "").split(":")[0]
        if host in ("localhost", "127.0.0.1"):
            return True
        if not LAN:
            return False
        try:                                   # in the network: by address only, never by a name (DNS rebinding)
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return False

    def login_page(self, error=""):
        note = f'<p class="note note-critical">{e(error)}</p>' if error else ""
        body = (f'{note}<section class="panel"><form class="form" method="post" action="/login"><label for="code">{e(tr("Einmal-Code aus der Konsole", "One-time code from the console"))}</label>'
                f'<input id="code" name="code" autocomplete="off" autofocus required><button>{e(tr("Weiter", "Continue"))}</button></form></section>')
        return page(tr("Anmelden", "Sign in"), body)

    def do_GET(self):  # noqa: N802
        ST.last = time.time()
        path = urlsplit(self.path).path
        if not self.host_ok():
            return self.send(403, "Forbidden", "text/plain")
        if path.startswith("/static/") and re.fullmatch(r"[a-z]+\.(css|svg|js)", path[8:]):
            try:
                with open(os.path.join(STATIC, path[8:]), "rb") as fh:
                    return self.send(200, fh.read(), {"css": "text/css; charset=utf-8", "js": "text/javascript; charset=utf-8"}.get(path.rsplit(".", 1)[1], "image/svg+xml"))
            except OSError:
                return self.send(404, "Not found", "text/plain")
        if path in ("/lang/de", "/lang/en"):      # language of the setup = language of KIRA (field in the first step)
            ST.values["KIRA_LANGUAGE"] = path[-2:]
            back = urlsplit(self.headers.get("Referer") or "").path
            return self.send(303, "", extra=[("Location", back if back.startswith("/step/") or back == "/summary" else "/")])
        if not self.authed():
            return self.send(200, self.login_page())
        if ST.running or ST.result is not None and path in ("/", "/progress"):
            return self.send(200, page_progress())
        step = next((s for s in STEPS if path == f"/step/{s['id']}"), None)
        if step:
            return self.send(200, page_step(step))
        if path == "/summary":
            return self.send(200, page_summary())
        nxt = next((s for s in STEPS if s["id"] not in ST.done), None)
        return self.send(303, "", extra=[("Location", f"/step/{nxt['id']}" if nxt else "/summary")])

    def do_POST(self):  # noqa: N802
        ST.last = time.time()
        path = urlsplit(self.path).path
        if not self.host_ok():
            return self.send(403, "Forbidden", "text/plain")
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 200000)
        except ValueError:
            length = 0
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8", "replace"), keep_blank_values=True).items()}
        if path == "/login":
            if ST.session:                                   # one browser only
                return self.send(403, tr("Es ist schon jemand angemeldet.", "Somebody is already signed in."), "text/plain; charset=utf-8")
            ST.tries += 1
            if hmac.compare_digest(form.get("code", "").strip(), ST.code):
                ST.session = secrets.token_urlsafe(24)
                return self.send(303, "", extra=[("Location", "/"), ("Set-Cookie", f"kira_install={ST.session}; HttpOnly; SameSite=Strict; Path=/")])
            if ST.tries >= 5:
                print("Too many wrong codes – the installation in the browser was stopped. Start it again: bash /opt/kira/setup.sh --web", flush=True)
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            return self.send(200, self.login_page(tr("Der Code stimmt nicht.", "The code is not correct.")))
        if not self.authed() or not hmac.compare_digest(form.get("csrf", ""), hmac.new(ST.session.encode(), b"form", "sha256").hexdigest()[:32]):
            return self.send(403, "Forbidden", "text/plain")
        if ST.running:
            return self.send(303, "", extra=[("Location", "/progress")])
        step = next((s for s in STEPS if path == f"/step/{s['id']}"), None)
        if step:
            errors = save_step(step, form)
            if errors:
                return self.send(200, page_step(step, errors))
            ST.done.add(step["id"])
            nxt = next((s for s in STEPS[STEPS.index(step) + 1:]), None)
            return self.send(303, "", extra=[("Location", f"/step/{nxt['id']}" if nxt else "/summary")])
        if path == "/install":
            if any(s["id"] not in ST.done for s in STEPS):
                return self.send(303, "", extra=[("Location", "/summary")])
            ST.log, ST.result, ST.running = [], None, True
            threading.Thread(target=install, daemon=True).start()
            return self.send(303, "", extra=[("Location", "/progress")])
        return self.send(404, "Not found", "text/plain")


def main():
    if os.path.exists(SETUP_ENV) and os.environ.get("KIRA_WIZARD_FORCE") != "1":
        sys.exit(f"KIRA is already set up ({SETUP_ENV} exists) – change it in the admin interface or with bash {KIRA}/setup.sh.")
    if os.geteuid() != 0 and os.environ.get("KIRA_WIZARD_FORCE") != "1":
        sys.exit("Run as root (sudo).")
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    server.daemon_threads = True
    if LAN:
        print(f"""
KIRAhub – installation in the browser (reachable in the network)

  1. In the browser:     http://<address of this server>:{PORT}     (the address, not a name)
  2. One-time code:      {ST.code}

WARNING: the page is reachable from every network this server is in, WITHOUT encryption – the API keys and secrets
you type can be read by anyone who can listen in on the way. Only in a network you trust; otherwise: setup.sh --web
(SSH tunnel). End with Ctrl+C; it also ends after the installation or 60 minutes without a request.
""", flush=True)
    else:
        print_local()
    serve(server)


def print_local():
    print(f"""
KIRAhub – installation in the browser

  1. On your computer:   ssh -L {PORT}:127.0.0.1:{PORT} <user>@<this server>
  2. In the browser:     http://localhost:{PORT}
  3. One-time code:      {ST.code}

The page is only reachable on this server itself (127.0.0.1) – keys and secrets do not travel unencrypted over the
network. End with Ctrl+C; it also ends after the installation or 60 minutes without a request.
""", flush=True)


def serve(server):
    def watchdog():
        finished = None
        while True:
            time.sleep(5)
            if ST.result == 0 and not ST.running:
                finished = finished or time.time()
                if time.time() - finished > 120:
                    break
            elif not ST.running and time.time() - ST.last > IDLE:
                print("No request for 60 minutes – ended.", flush=True)
                break
        server.shutdown()
    threading.Thread(target=watchdog, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    sys.exit(0 if ST.result in (0, None) else 1)


if __name__ == "__main__":
    main()
