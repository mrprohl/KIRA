"""KIRA admin interface – web server (stack admin, container admin-web).

Login: Caddy asks the login service (oauth2-proxy, Keycloak client kira-admin) and passes the e-mail address and the
groups in X-Auth-Request-*. This service trusts these headers only because nothing but Caddy can reach it (own
internal network); it still checks the group itself: ADMIN_GROUPS may do everything, AUDITOR_GROUPS may read.

Personal data: names and chat content are shown as pseudonyms / not at all until an admin unlocks plain text with a
reason (audit.py). Every unlock and every plain-text view is written to the audit log.

This stage is read-only: nothing here changes KIRA.
"""
import base64
import csv
import datetime
import hashlib
import hmac
import io
import mimetypes
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from . import manage, ui
from .audit import REASON_MIN, UNLOCK_MINUTES, AuditLog, Unlocks
from .common import Pseudonyms, env, fmt_dt, fmt_num, fmt_usd, lang, local, now, parse_ts, set_lang, setup_logging, tr
from .ui import e

log = setup_logging("admin-web")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
CONV_RE = re.compile(r"^[A-Za-z0-9-]{1,80}$")
PERSON_RE = re.compile(r"^[A-Za-z]+-[0-9a-f]{8}$")
PAGE = 50


class App:
    """Configuration and data sources, created once at start."""

    def __init__(self, status, bifrost, chats, state_dir, secret, admin_groups, auditor_groups, demo_user="",
                 queue_dir=None, data_dir=None):
        self.status, self.bifrost, self.chats = status, bifrost, chats
        # change requests for the host (kira/scripts/admin-apply.py) and their results
        self.queue = manage.Queue(queue_dir or os.path.join(state_dir, "queue"), data_dir or state_dir)
        self.audit = AuditLog(os.path.join(state_dir, "audit.jsonl"))
        self.unlocks = Unlocks(os.path.join(state_dir, "unlocks.json"), self.audit)
        self.secret = secret.encode()
        self.pseudo = Pseudonyms(secret)
        self.admin_groups, self.auditor_groups = set(admin_groups), set(auditor_groups)
        self.demo_user = demo_user
        # "Log out": the sign-out of the login service, which sends the browser on to Keycloak (written by setup.sh)
        logout = env("LOGOUT_URL", "")
        self.logout_url = logout if re.fullmatch(r"/oauth2/sign_out(\?rd=[A-Za-z0-9%._~-]{1,600})?", logout) else ""

    def role_of(self, groups):
        groups = {g.strip().lstrip("/") for g in groups if g and g.strip()}
        if groups & self.admin_groups:
            return "admin"
        if groups & self.auditor_groups:
            return "auditor"
        return None

    def csrf(self, user):
        day = now().strftime("%Y-%m-%d")
        return hmac.new(self.secret, f"csrf|{user}|{day}".encode(), hashlib.sha256).hexdigest()[:32]


class Ctx:
    """One request: who asks, for which period, what is unlocked."""

    def __init__(self, app, user, role, path, query):
        self.app, self.user, self.role, self.path, self.query = app, user, role, path, query
        try:
            self.days = int(query.get("d", ["30"])[0])
        except ValueError:
            self.days = 30
        if self.days not in (1, 7, 30, 90):
            self.days = 30
        self.end = now()
        midnight = local(self.end).replace(hour=0, minute=0, second=0, microsecond=0)
        self.start = midnight - datetime.timedelta(days=self.days - 1)
        self.unlocks = app.unlocks.active(user)
        self.notes = []            # (kind, text) shown at the top of the page
        self.names_shown = False   # a real name was put on the page → one audit entry per request

    def period_query(self):
        return f"?d={self.days}" if self.days != 30 else ""

    def csrf_field(self):
        return f'<input type="hidden" name="csrf" value="{self.app.csrf(self.user)}">'

    def clock(self, iso):
        ts = local(parse_ts(iso))
        return ts.strftime("%H:%M") if ts else "?"

    def offset(self):
        try:
            return max(0, int(self.query.get("o", ["0"])[0]))
        except ValueError:
            return 0

    def get(self, fn, default, what):
        """Call a data source; a failure becomes a note on the page instead of an error page."""
        try:
            return fn()
        except Exception as err:                         # noqa: BLE001 – database or file not reachable
            log.warning("%s: %s", what, type(err).__name__)
            text = tr(f"{what}: Daten sind gerade nicht erreichbar.", f"{what}: data is not reachable right now.")
            if ("critical", text) not in self.notes:
                self.notes.append(("critical", text))
            return default

    def person(self, email):
        """HTML for a person: the pseudonym, or the e-mail address if this admin unlocked it."""
        if not email:
            return f'<span class="muted">{e(tr("ohne Person", "no person"))}</span>'
        pseud = self.app.pseudo.of(email)
        if self.app.unlocks.allows(self.user, person=pseud):
            self.names_shown = True
            return f'{e(email)} <span class="muted">{e(pseud)}</span>'
        return e(pseud)


# ---------------------------------------------------------------- pages
def problems(ctx, st):
    """What needs attention right now: [(state, text)]."""
    out = []
    if not st:
        return [("warning", tr("Der Server hat noch keinen Zustand gemeldet (scripts/admin-collect.sh läuft alle 2 Minuten).",
                               "The server has not reported its state yet (scripts/admin-collect.sh runs every 2 minutes)."))]
    seen = parse_ts(st.get("time"))
    if not seen or (now() - seen).total_seconds() > 600:
        out.append(("warning", tr(f"Der Zustand ist veraltet (zuletzt {fmt_dt(seen)}).",
                                  f"The state is stale (last {fmt_dt(seen)}).")))
    running = {c["name"]: c for c in st.get("containers", [])}
    for name in st.get("expected", []):
        c = running.get(name)
        if not c:
            out.append(("critical", tr(f"Container {name} fehlt.", f"Container {name} is missing.")))
        elif c.get("state") != "running" or c.get("health") == "unhealthy":
            out.append(("critical", tr(f"Container {name}: {c.get('state')} {c.get('health') or ''}".strip() + ".",
                                       f"Container {name}: {c.get('state')} {c.get('health') or ''}".strip() + ".")))
    for d in st.get("disk", []):
        share = d["used"] / d["total"] if d.get("total") else 0
        if share >= 0.85:
            out.append(("critical" if share >= 0.95 else "warning",
                        tr(f"Speicher {d['mount']} ist zu {fmt_num(share * 100)} % belegt.",
                           f"Disk {d['mount']} is {fmt_num(share * 100)} % full.")))
    last = parse_ts((st.get("backup") or {}).get("last"))
    if not last:
        out.append(("warning", tr("Es gibt noch keine Sicherung.", "There is no backup yet.")))
    elif (now() - last).total_seconds() > 26 * 3600:
        out.append(("critical", tr(f"Letzte Sicherung: {fmt_dt(last)} – älter als ein Tag.",
                                   f"Last backup: {fmt_dt(last)} – older than a day.")))
    if st.get("firewall") is False:
        out.append(("critical", tr("Die LAN-Sperre ist nicht aktiv.", "The LAN block is not active.")))
    return out


def page_overview(ctx):
    app = ctx.app
    st = ctx.get(app.status.current, {}, tr("Systemzustand", "System state"))
    issues = problems(ctx, st)
    ok, _, _ = app.audit.verify()
    if not ok:
        issues.append(("critical", tr("Das Protokoll wurde verändert (Prüfsummen stimmen nicht).",
                                      "The audit log was changed (check sums do not match).")))
    budgets = ctx.get(app.bifrost.budgets, [], "Bifrost")
    for b in budgets:
        if b["limit"] and b["used"] / b["limit"] >= 0.8:
            issues.append(("warning", tr(f"Budget {b['id']} ist zu {fmt_num(100 * b['used'] / b['limit'])} % verbraucht.",
                                         f"Budget {b['id']} is {fmt_num(100 * b['used'] / b['limit'])} % used.")))
    today = local(ctx.end).replace(hour=0, minute=0, second=0, microsecond=0)
    month = today.replace(day=1)
    t_today = ctx.get(lambda: app.bifrost.totals(today, ctx.end), {}, "Bifrost")
    t_month = ctx.get(lambda: app.bifrost.totals(month, ctx.end), {}, "Bifrost")
    chats = ctx.get(lambda: app.chats.totals(today, ctx.end), {}, "LibreChat")
    week = ctx.end - datetime.timedelta(days=7)
    events = ctx.get(lambda: app.status.guard_events(week, ctx.end), [], tr("Privacy Guard", "Privacy guard"))
    events = [ev for ev in events if ev.get("endpoint") != "title"]      # the title of a chat is checked too – not a message
    found = sum(ev.get("decision") in ("local", "refuse") for ev in events)
    containers = st.get("containers", [])
    healthy = sum(c.get("state") == "running" and c.get("health") != "unhealthy" for c in containers)
    crit = any(s == "critical" for s, _ in issues)
    errors = t_today.get("errors") or 0
    body = ui.tiles([
        (tr("Systemzustand", "System state"),
         tr("Störung", "Problem") if crit else tr("Hinweise", "Notices") if issues else tr("In Ordnung", "All fine"),
         tr(f"{healthy} von {len(containers)} Containern laufen", f"{healthy} of {len(containers)} containers running"),
         "critical" if crit else "warning" if issues else "good"),
        (tr("Kosten heute", "Costs today"), fmt_usd(t_today.get("cost")),
         tr(f"im Monat bisher {fmt_usd(t_month.get('cost'))}", f"this month so far {fmt_usd(t_month.get('cost'))}"), ""),
        (tr("Anfragen heute", "Requests today"), fmt_num(t_today.get("requests") or 0),
         tr(f"davon {fmt_num(errors)} mit Fehler", f"{fmt_num(errors)} of them failed"), "warning" if errors else ""),
        (tr("Aktive Personen heute", "Active people today"), fmt_num(chats.get("active") or 0),
         tr(f"{fmt_num(chats.get('messages') or 0)} Fragen", f"{fmt_num(chats.get('messages') or 0)} questions"), ""),
        (tr("Befunde in 7 Tagen", "Findings in 7 days"), fmt_num(found),
         tr(f"bei {fmt_num(len(events))} geprüften Nachrichten", f"in {fmt_num(len(events))} checked messages"), ""),
    ])
    if issues:
        rows = [[ui.pill(state), e(text)] for state, text in issues]
        body += ui.section(tr("Das braucht Aufmerksamkeit", "This needs attention"),
                           ui.table([tr("Status", "State"), tr("Meldung", "Message")], rows, cls="plain"))
    days = ctx.get(lambda: app.bifrost.by_day(ctx.start, ctx.end), [], "Bifrost")
    body += ui.section(tr("Kosten je Tag", "Costs per day"),
                       ui.bar_chart(days, [("cost", tr("Kosten", "Costs"))], fmt_usd,
                                    tr("Kosten je Tag in US-Dollar", "Costs per day in US dollars")))
    return ui.page(ctx, "overview", tr("Überblick", "Overview"), body)


def page_operations(ctx):
    st = ctx.get(ctx.app.status.current, {}, tr("Systemzustand", "System state"))
    issues = problems(ctx, st)
    body = ""
    if issues:
        body += ui.section(tr("Das braucht Aufmerksamkeit", "This needs attention"),
                           ui.table([tr("Status", "State"), tr("Meldung", "Message")],
                                    [[ui.pill(s), e(t)] for s, t in issues], cls="plain"))
    running = {c["name"]: c for c in st.get("containers", [])}
    names = list(dict.fromkeys(list(st.get("expected", [])) + sorted(running)))
    rows = []
    for name in names:
        c = running.get(name)
        if not c:
            rows.append([e(name), ui.pill("critical", tr("fehlt", "missing")), "–", "–", "–"])
            continue
        bad = c.get("state") != "running" or c.get("health") == "unhealthy"
        label = " ".join(x for x in (c.get("state"), c.get("health")) if x)
        rows.append([e(name), ui.pill("critical" if bad else "good", label), e(fmt_dt(parse_ts(c.get("started")))),
                     e(fmt_num(c.get("restarts") or 0)), f'<span class="muted">{e(c.get("image") or "")}</span>'])
    body += ui.section(tr("Container", "Containers"),
                       ui.table([tr("Name", "Name"), tr("Status", "State"), tr("Gestartet", "Started"),
                                 tr("Neustarts", "Restarts"), "Image"], rows, numeric=(3,),
                                empty=tr("Noch kein Zustand gemeldet.", "No state reported yet.")),
                       tr(f"Stand: {fmt_dt(parse_ts(st.get('time')))} – der Server meldet alle 2 Minuten.",
                          f"As of {fmt_dt(parse_ts(st.get('time')))} – the server reports every 2 minutes.") if st else None)
    gb = 1024 ** 3
    res = []
    for d in st.get("disk", []):
        res.append([e(tr("Speicher", "Disk") + " " + d["mount"]), ui.meter(d["used"], d["total"]),
                    e(f"{fmt_num(d['used'] / gb, 1)} / {fmt_num(d['total'] / gb, 1)} GB")])
    mem = st.get("memory") or {}
    if mem.get("total"):
        used = mem["total"] - mem.get("available", 0)
        res.append([e(tr("Arbeitsspeicher", "Memory")), ui.meter(used, mem["total"]),
                    e(f"{fmt_num(used / gb, 1)} / {fmt_num(mem['total'] / gb, 1)} GB")])
    if st.get("load"):
        res.append([e(tr("Last (1, 5, 15 Minuten)", "Load (1, 5, 15 minutes)")), "",
                    e(" · ".join(fmt_num(x, 2) for x in st["load"]) + tr(f" bei {st.get('cpus', '?')} Kernen",
                                                                          f" on {st.get('cpus', '?')} cores"))])
    backup = st.get("backup") or {}
    if backup.get("last"):
        res.append([e(tr("Letzte Sicherung", "Last backup")), "",
                    e(f"{fmt_dt(parse_ts(backup['last']))}, {fmt_num((backup.get('size') or 0) / gb, 1)} GB, "
                      + tr(f"{backup.get('count', '?')} Stände vorhanden", f"{backup.get('count', '?')} backups kept"))])
    if "firewall" in st:
        res.append([e(tr("LAN-Sperre", "LAN block")), "",
                    ui.pill("good", tr("aktiv", "active")) if st["firewall"] else
                    ui.pill("off" if st["firewall"] is None else "critical",
                            tr("ausgeschaltet", "switched off") if st["firewall"] is None else tr("nicht aktiv", "not active"))])
    body += ui.section(tr("Server", "Server"), ui.table(["", tr("Auslastung", "Use"), tr("Wert", "Value")], res, cls="plain",
                                                        empty=tr("Noch kein Zustand gemeldet.", "No state reported yet.")))
    setup = st.get("setup") or {}
    versions = st.get("versions") or {}
    if setup or versions:
        rows = [[f"<code>{e(k)}</code>", e(v)] for k, v in sorted(setup.items())]
        rows += [[f"<code>{e(k)}</code>", e(v)] for k, v in sorted(versions.items())]
        body += ui.section(tr("Einstellungen und Versionen", "Settings and versions"),
                           ui.table([tr("Name", "Name"), tr("Wert", "Value")], rows, cls="plain"),
                           tr("Auszug aus env/setup.env und den versions.env der Stacks – ohne Geheimnisse. Ändern lassen "
                              "sie sich vorerst nur auf dem Server.",
                              "Extract of env/setup.env and the stacks' versions.env – no secrets. For now they can only be "
                              "changed on the server."))
    return ui.page(ctx, "operations", tr("Systemzustand", "System state"), body, periods=False)


def page_costs(ctx):
    bf = ctx.app.bifrost
    fmt = ctx.query.get("csv", [""])[0]
    if fmt in ("day", "model", "key", "person"):
        return csv_costs(ctx, fmt)
    total = ctx.get(lambda: bf.totals(ctx.start, ctx.end), {}, "Bifrost")
    days = ctx.get(lambda: bf.by_day(ctx.start, ctx.end), [], "Bifrost")
    requests = total.get("requests") or 0
    body = ui.tiles([
        (tr("Kosten", "Costs"), fmt_usd(total.get("cost")),
         tr(f"im Schnitt {fmt_usd((total.get('cost') or 0) / ctx.days)} je Tag", f"{fmt_usd((total.get('cost') or 0) / ctx.days)} per day on average"), ""),
        (tr("Anfragen", "Requests"), fmt_num(requests),
         tr(f"{fmt_num(total.get('errors') or 0)} mit Fehler", f"{fmt_num(total.get('errors') or 0)} failed"), ""),
        (tr("Kosten je Anfrage", "Cost per request"), fmt_num((total.get("cost") or 0) / requests if requests else 0, 4) + " $", "", ""),
        (tr("Token", "Tokens"), fmt_num((total.get("tokens_in") or 0) + (total.get("tokens_out") or 0)),
         tr(f"{fmt_num(total.get('tokens_in') or 0)} Eingabe, {fmt_num(total.get('tokens_out') or 0)} Ausgabe",
            f"{fmt_num(total.get('tokens_in') or 0)} in, {fmt_num(total.get('tokens_out') or 0)} out"), ""),
    ])
    body += ui.section(tr("Kosten je Tag", "Costs per day"),
                       ui.bar_chart(days, [("cost", tr("Kosten", "Costs"))], fmt_usd,
                                    tr("Kosten je Tag in US-Dollar", "Costs per day in US dollars")) + export_link(ctx, "day"))
    extra = [(tr("Anfragen", "Requests"), "requests", fmt_num), (tr("Token", "Tokens"), "tokens", fmt_num)]
    budgets = ctx.get(bf.budgets, [], "Bifrost")
    if budgets:
        rows = [[f"<code>{e(b['id'])}</code>", ui.meter(b["used"], b["limit"]),
                 e(f"{fmt_usd(b['used'])} / {fmt_usd(b['limit'])}"), e(b.get("reset") or "")] for b in budgets]
        body += ui.section(tr("Budgets", "Budgets"),
                           ui.table([tr("Budget", "Budget"), tr("Verbraucht", "Used"), tr("Betrag", "Amount"),
                                     tr("Zeitfenster", "Window")], rows, cls="plain"),
                           tr("Ist ein Budget aufgebraucht, lehnt Bifrost weitere Anfragen dieses Schlüssels ab.",
                              "Once a budget is used up, Bifrost refuses further requests of that key."))
    for dim, title in (("model", tr("Kosten je Modell", "Costs per model")),
                       ("key", tr("Kosten je Anwendung (Virtual Key)", "Costs per application (virtual key)"))):
        rows = ctx.get(lambda d=dim: bf.by(d, ctx.start, ctx.end), [], "Bifrost")
        body += ui.section(title, ui.bar_list(rows, "name", "cost", fmt_usd, tr("Kosten", "Costs"), extra) + export_link(ctx, dim))
    people = ctx.get(lambda: bf.by("person", ctx.start, ctx.end), [], "Bifrost")
    body += ui.section(tr("Kosten je Person", "Costs per person"),
                       ui.bar_list(people, "name", "cost", fmt_usd, tr("Kosten", "Costs"), extra,
                                   name_html=lambda r: ctx.person(r["name"])) + export_link(ctx, "person"),
                       tr("Personen erscheinen als Pseudonym, bis Sie Klartext freischalten. „Ohne Person“ sind Anfragen ohne "
                          "Nutzerangabe, z. B. von Onyx oder externen Diensten.",
                          "People appear as pseudonyms until you unlock plain text. \"No person\" are requests without a "
                          "user, e.g. from Onyx or external services."))
    return ui.page(ctx, "costs", tr("Kosten", "Costs"), body)


def export_link(ctx, kind):
    return (f'<p class="export"><a href="/costs?d={ctx.days}&amp;csv={kind}">'
            f'{e(tr("Als CSV herunterladen", "Download as CSV"))}</a></p>')


def csv_costs(ctx, kind):
    bf = ctx.app.bifrost
    out = io.StringIO()
    w = csv.writer(out, delimiter=";" if lang() == "de" else ",")
    if kind == "day":
        w.writerow(["day", "requests", "errors", "cost_usd"])
        for r in bf.by_day(ctx.start, ctx.end):
            w.writerow([r["day"], r["requests"], r["errors"], f"{r['cost']:.4f}"])
    else:
        w.writerow([kind, "requests", "tokens", "cost_usd"])
        for r in bf.by(kind, ctx.start, ctx.end, limit=5000):
            name = r["name"] or ""
            if kind == "person" and name:
                pseud = ctx.app.pseudo.of(name)
                if ctx.app.unlocks.allows(ctx.user, person=pseud):
                    ctx.names_shown = True
                else:
                    name = pseud
            if name[:1] in "=+-@\t":                      # a spreadsheet must not read a name as a formula
                name = "'" + name
            w.writerow([name, r["requests"], r["tokens"], f"{r['cost']:.4f}"])
    ctx.app.audit.append(ctx.user, "export", what=f"costs-{kind}", days=ctx.days, names=ctx.names_shown)
    ctx.names_shown = False                               # already in the export entry
    return ("csv", f"kira-costs-{kind}-{ctx.days}d.csv", "﻿" + out.getvalue())


def page_usage(ctx):
    ch = ctx.app.chats
    total = ctx.get(lambda: ch.totals(ctx.start, ctx.end), {}, "LibreChat")
    days = ctx.get(lambda: ch.by_day(ctx.start, ctx.end), [], "LibreChat")
    people = ctx.get(ch.people, {}, "LibreChat")
    body = ui.tiles([
        (tr("Aktive Personen", "Active people"), fmt_num(total.get("active") or 0),
         tr(f"von {fmt_num(total.get('users') or 0)} angemeldeten", f"of {fmt_num(total.get('users') or 0)} registered"), ""),
        (tr("Unterhaltungen", "Conversations"), fmt_num(total.get("conversations") or 0), "", ""),
        (tr("Fragen", "Questions"), fmt_num(total.get("messages") or 0),
         tr(f"im Schnitt {fmt_num((total.get('messages') or 0) / ctx.days, 1)} je Tag",
            f"{fmt_num((total.get('messages') or 0) / ctx.days, 1)} per day on average"), ""),
    ])
    body += ui.section(tr("Fragen je Tag", "Questions per day"),
                       ui.bar_chart(days, [("messages", tr("Fragen", "Questions"))], fmt_num,
                                    tr("Fragen der Nutzer je Tag", "Questions of the users per day")))
    body += ui.section(tr("Aktive Personen je Tag", "Active people per day"),
                       ui.bar_chart(days, [("active", tr("Personen", "People"))], fmt_num,
                                    tr("Personen mit mindestens einer Frage je Tag", "People with at least one question per day")))
    agents = ctx.get(lambda: ch.by_agent(ctx.start, ctx.end), [], "LibreChat")
    body += ui.section(tr("Nutzung je Agent", "Usage per agent"),
                       ui.bar_list(agents, "name", "conversations", fmt_num, tr("Unterhaltungen", "Conversations"),
                                   [(tr("Nachrichten", "Messages"), "messages", fmt_num),
                                    (tr("Personen", "People"), "people", fmt_num)]))
    rows = ctx.get(lambda: ch.by_person(ctx.start, ctx.end), [], "LibreChat")
    body += ui.section(tr("Nutzung je Person", "Usage per person"),
                       ui.bar_list(rows[:100], "user", "messages", fmt_num, tr("Fragen", "Questions"),
                                   [(tr("Unterhaltungen", "Conversations"), "conversations", fmt_num),
                                    (tr("Zuletzt", "Last"), "last", fmt_dt)],
                                   name_html=lambda r: ctx.person((people.get(r["user"]) or {}).get("email"))),
                       tr("Personen erscheinen als Pseudonym, bis Sie Klartext freischalten.",
                          "People appear as pseudonyms until you unlock plain text."))
    return ui.page(ctx, "usage", tr("Nutzung", "Usage"), body)


DECISIONS = {"external": ("Nach außen gesendet", "Sent out"), "local": ("Lokal beantwortet", "Answered locally"),
             "refuse": ("Abgelehnt", "Refused")}


def page_findings(ctx):
    events = ctx.get(lambda: ctx.app.status.guard_events(ctx.start, ctx.end), [], tr("Privacy Guard", "Privacy guard"))
    st = ctx.get(ctx.app.status.current, {}, tr("Systemzustand", "System state"))
    setup = st.get("setup") or {}
    if setup.get("PRIVACY_GUARD") == "false":
        ctx.notes.append(("warning", tr("Der Privacy Guard ist ausgeschaltet – es gibt keine Befunde.",
                                        "The privacy guard is switched off – there are no findings.")))
    # LibreChat asks for a title for every new chat – the guard checks that request as well and decides the same way.
    # Counted are the messages; the title requests are listed below, marked as such.
    titles = [ev for ev in events if ev.get("endpoint") == "title"]
    every = events
    events = [ev for ev in events if ev.get("endpoint") != "title"]
    count = {k: sum(ev.get("decision") == k for ev in events) for k in DECISIONS}
    failed = sum(bool(ev.get("failed")) for ev in events)
    n = len(events) or 1
    mode = setup.get("GUARD_MODE") or "?"
    body = ui.tiles([
        (tr("Geprüfte Nachrichten", "Checked messages"), fmt_num(len(events)),
         tr(f"Modus {mode} · dazu {fmt_num(len(titles))} Chat-Titel", f"mode {mode} · plus {fmt_num(len(titles))} chat titles"), ""),
        (tr(*DECISIONS["local"]), fmt_num(count["local"]),
         tr(f"{fmt_num(100 * count['local'] / n, 1)} % – personenbezogene oder heikle Inhalte",
            f"{fmt_num(100 * count['local'] / n, 1)} % – personal or sensitive content"), ""),
        (tr(*DECISIONS["refuse"]), fmt_num(count["refuse"]),
         tr(f"{fmt_num(100 * count['refuse'] / n, 1)} % – Sicherheitsbefunde", f"{fmt_num(100 * count['refuse'] / n, 1)} % – safety findings"), ""),
        (tr("Prüfung fehlgeschlagen", "Check failed"), fmt_num(failed),
         tr("Prüfmodell nicht erreichbar oder zu langsam", "check model unreachable or too slow"),
         "warning" if failed else ""),
    ])
    per_day = {}
    for ev in events:
        row = per_day.setdefault(local(ev["ts"]).date().isoformat(), {"local": 0, "refuse": 0})
        if ev.get("decision") in row:
            row[ev["decision"]] += 1
    from .sources import days_between
    days = [dict(day=d, **per_day.get(d, {"local": 0, "refuse": 0})) for d in days_between(ctx.start, ctx.end)]
    body += ui.section(tr("Befunde je Tag", "Findings per day"),
                       ui.bar_chart(days, [("local", tr(*DECISIONS["local"])), ("refuse", tr(*DECISIONS["refuse"]))],
                                    fmt_num, tr("Lokal beantwortete und abgelehnte Anfragen je Tag",
                                                "Requests answered locally and refused per day")),
                       tr("Gezählt werden Nachrichten. Der Privacy Guard protokolliert weder Inhalte noch Personen – nur "
                          "Entscheidung und Kategorie.",
                          "Messages are counted. The privacy guard logs neither content nor people – only decision and category."))
    cats = {}
    for ev in events:
        if ev.get("decision") in ("local", "refuse"):
            for c in ev.get("categories") or []:
                row = cats.setdefault(c, {"name": c, "local": 0, "refuse": 0, "total": 0})
                row[ev["decision"]] += 1
                row["total"] += 1
    body += ui.section(tr("Kategorien", "Categories"),
                       ui.bar_list(sorted(cats.values(), key=lambda r: -r["total"]), "name", "total", fmt_num,
                                   tr("Befunde", "Findings"),
                                   [(tr(*DECISIONS["local"]), "local", fmt_num), (tr(*DECISIONS["refuse"]), "refuse", fmt_num)]))
    kinds = {"chat": tr("Nachricht", "Message"), "title": tr("Chat-Titel (automatisch)", "Chat title (automatic)")}
    # also listed: what the guard found only in an agent's own documents (not checked, agents/README.md: DOCS_UNCHECKED) – patterns such as an IBAN are still counted
    found = [ev for ev in every if ev.get("decision") in ("local", "refuse") or ev.get("failed") or ev.get("docs")]
    # filter of the list: category, decision, kind – offered are the values that occur in the period
    all_cats = sorted({c for ev in found for c in (ev.get("categories") or []) + (ev.get("docs") or [])}, key=str.lower)
    want_cat = ctx.query.get("cat", [""])[0]
    want_dec = ctx.query.get("dec", [""])[0]
    want_kind = ctx.query.get("kind", [""])[0]
    want_cat = want_cat if want_cat in all_cats else ""
    want_dec = want_dec if want_dec in ("local", "refuse", "failed") else ""
    want_kind = want_kind if want_kind in ("chat", "title") else ""

    def day(name):
        """A day of the filter (from/to) inside the period of the page, otherwise None."""
        try:
            value = datetime.date.fromisoformat(ctx.query.get(name, [""])[0])
        except ValueError:
            return None
        return value if first_day <= value <= last_day else None
    first_day, last_day = local(ctx.start).date(), local(ctx.end).date()
    want_from, want_to = day("from"), day("to")
    if want_from and want_to and want_from > want_to:
        want_from, want_to = want_to, want_from
    latest = [ev for ev in found
              if (not want_from or local(ev["ts"]).date() >= want_from)
              and (not want_to or local(ev["ts"]).date() <= want_to)
              and (not want_cat or want_cat in (ev.get("categories") or []) + (ev.get("docs") or []))
              and (not want_dec or (ev.get("failed") if want_dec == "failed" else ev.get("decision") == want_dec))
              and (not want_kind or (ev.get("endpoint") == "title") == (want_kind == "title"))]
    matches = len(latest)
    latest = latest[-200:][::-1]

    def options(pairs, chosen):
        return "".join(f'<option value="{e(v)}"{" selected" if v == chosen else ""}>{e(label)}</option>' for v, label in pairs)
    active = bool(want_cat or want_dec or want_kind or want_from or want_to)
    span = f'min="{first_day.isoformat()}" max="{last_day.isoformat()}"'
    filters = (
        f'<form class="filters" method="get" action="/findings"><input type="hidden" name="d" value="{ctx.days}">'
        f'<span><label for="f_cat">{e(tr("Kategorie", "Category"))}</label><select id="f_cat" name="cat">'
        + options([("", tr("alle", "all"))] + [(c, c) for c in all_cats], want_cat) + "</select></span>"
        f'<span><label for="f_dec">{e(tr("Entscheidung", "Decision"))}</label><select id="f_dec" name="dec">'
        + options([("", tr("alle", "all")), ("refuse", tr(*DECISIONS["refuse"])), ("local", tr(*DECISIONS["local"])),
                   ("failed", tr("Prüfung fehlgeschlagen", "Check failed"))], want_dec) + "</select></span>"
        f'<span><label for="f_kind">{e(tr("Art", "Kind"))}</label><select id="f_kind" name="kind">'
        + options([("", tr("alle", "all")), ("chat", kinds["chat"]), ("title", kinds["title"])], want_kind) + "</select></span>"
        f'<span><label for="f_from">{e(tr("Von", "From"))}</label><input type="date" id="f_from" name="from" {span} '
        f'value="{want_from.isoformat() if want_from else ""}"></span>'
        f'<span><label for="f_to">{e(tr("Bis", "To"))}</label><input type="date" id="f_to" name="to" {span} '
        f'value="{want_to.isoformat() if want_to else ""}"></span>'
        f'<button>{e(tr("Filtern", "Filter"))}</button>'
        + (f' <a href="/findings?d={ctx.days}">{e(tr("Filter aufheben", "Clear filter"))}</a>' if active else "")
        + f'</form><p class="hint" role="status">{e(tr(f"{fmt_num(matches)} Befunde", f"{fmt_num(matches)} findings"))}'
        + (e(tr(" passen zum Filter", " match the filter")) if active else "")
        + (e(tr(" – gezeigt werden die letzten 200", " – the latest 200 are shown")) if matches > 200 else "") + ".</p>")
    rows = [[e(fmt_dt(ev["ts"], seconds=True)),
             e(tr(*DECISIONS["external"])) if ev.get("decision") == "external" else
             ui.pill("critical" if ev.get("decision") == "refuse" else "warning",
                     tr(*DECISIONS.get(ev.get("decision"), ("?", "?")))),
             e("; ".join(x for x in (", ".join(ev.get("categories") or []),
                                     tr("in Dokumenten des Agenten: ", "in the agent's documents: ") + ", ".join(ev["docs"])
                                     if ev.get("docs") else "") if x) or "–"),
             e(kinds.get(ev.get("endpoint"), ev.get("endpoint") or "")), e(ev.get("mode") or ""),
             ui.pill("warning", tr("fehlgeschlagen", "failed")) if ev.get("failed") else ""] for ev in latest]
    body += ui.section(tr("Letzte Befunde", "Latest findings"),
                       filters + ui.table([tr("Zeit", "Time"), tr("Entscheidung", "Decision"), tr("Kategorien", "Categories"),
                                           tr("Art", "Kind"), tr("Modus", "Mode"), tr("Prüfung", "Check")], rows,
                                          empty=tr("Kein Befund passt zu diesem Filter.", "No finding matches this filter.") if active else None),
                       tr("Zu jedem neuen Chat lässt KIRA automatisch einen Titel erzeugen. Der Privacy Guard prüft auch diese "
                          "Anfrage und entscheidet wie bei der Nachricht – deshalb steht eine abgelehnte erste Nachricht hier zweimal. "
                          "In den Zahlen oben zählt sie einmal. „Von“ und „Bis“ grenzen die Liste auf Tage innerhalb des oben "
                          "gewählten Zeitraums ein; für ältere Befunde dort einen längeren Zeitraum wählen.",
                          "For every new chat KIRA has a title created automatically. The privacy guard checks that request as well "
                          "and decides as for the message – so a refused first message appears twice here. In the numbers above it "
                          "counts once. \"From\" and \"To\" narrow the list to days inside the period chosen above; for older "
                          "findings choose a longer period there."))
    return ui.page(ctx, "findings", tr("Datenschutz und Sicherheit", "Privacy and safety"), body)


def page_requests(ctx):
    only = ctx.query.get("s", [""])[0] == "error"
    off = ctx.offset()
    rows = ctx.get(lambda: ctx.app.bifrost.requests(ctx.start, ctx.end, PAGE + 1, off, "error" if only else None), [], "Bifrost")
    more = len(rows) > PAGE
    cells = []
    for r in rows[:PAGE]:
        okay = r.get("status") == "success"
        tokens = "–" if r.get("tokens_in") is None else f"{fmt_num(r['tokens_in'])} / {fmt_num(r.get('tokens_out') or 0)}"
        cells.append([e(fmt_dt(r["ts"], seconds=True)), e("/".join(x for x in (r.get("provider"), r.get("model")) if x)),
                      e(r.get("key") or "–"), ctx.person(r.get("email")),
                      ui.pill("good" if okay else "critical", tr("ok", "ok") if okay else r.get("status") or "?"),
                      e(tokens), e(fmt_num(r.get("cost") or 0, 4)),
                      e("–" if r.get("latency") is None else fmt_num(r["latency"] / 1000, 1) + " s")])
    switch = (f'<p class="filter"><a href="/requests?d={ctx.days}"{"" if only else ui.CURRENT}>{e(tr("Alle", "All"))}</a>'
              f'<a href="/requests?d={ctx.days}&amp;s=error"{ui.CURRENT if only else ""}>{e(tr("Nur Fehler", "Errors only"))}</a></p>')
    extra = "&amp;s=error" if only else ""
    nav = ui.pager(ctx, off, PAGE, off + len(rows[:PAGE]) + (1 if more else 0), extra) if (off or more) else ""
    body = ui.section(tr("Anfragen an die Modelle", "Requests to the models"),
                      switch + ui.table([tr("Zeit", "Time"), tr("Modell", "Model"), tr("Anwendung", "Application"),
                                         tr("Person", "Person"), tr("Status", "State"), tr("Token ein / aus", "Tokens in / out"),
                                         tr("Kosten $", "Cost $"), tr("Dauer", "Duration")], cells, numeric=(5, 6, 7)) + nav,
                      tr("Aus dem Protokoll von Bifrost – ohne Inhalte.", "From Bifrost's log – without content."))
    return ui.page(ctx, "requests", tr("Anfragen", "Requests"), body)


def page_chats(ctx):
    app, ch = ctx.app, ctx.app.chats
    people = ctx.get(ch.people, {}, "LibreChat")
    off = ctx.offset()
    person = ctx.query.get("p", [""])[0]
    user = None
    if person and PERSON_RE.match(person):
        user = next((uid for uid, p in people.items() if app.pseudo.of(p["email"]) == person), "-")
    total = ctx.get(lambda: ch.count_conversations(ctx.start, ctx.end, user), 0, "LibreChat")
    convs = ctx.get(lambda: ch.conversations(ctx.start, ctx.end, PAGE, off, user), [], "LibreChat")
    rows = []
    for c in convs:
        email = (people.get(c["user"]) or {}).get("email")
        pseud = app.pseudo.of(email)
        open_ = app.unlocks.allows(ctx.user, conversation=c["id"], person=pseud)
        if open_:
            ctx.names_shown = True
            title = f'<a href="/chats/{quote(c["id"])}">{e(c["title"] or tr("(ohne Titel)", "(no title)"))}</a>'
        elif ctx.role == "admin":
            title = (f'<a class="quiet" href="/unlock?scope=conv:{quote(c["id"])}&amp;person={quote(pseud)}">'
                     f'{e(tr("Klartext freischalten", "Unlock plain text"))}</a>')
        else:
            title = f'<span class="muted">{e(tr("nicht freigeschaltet", "not unlocked"))}</span>'
        who = ctx.person(email)
        if email:
            who = f'{who} <a class="quiet" href="/chats?d={ctx.days}&amp;p={quote(pseud)}">{e(tr("nur diese", "only this one"))}</a>'
        rows.append([e(fmt_dt(c["updated"])), who, e(c["agent"]), e(fmt_num(c["messages"])), title])
    filt = ""
    if person:
        filt = (f'<p class="filter"><span>{e(tr("Nur", "Only"))} {e(person)}</span>'
                f'<a href="/chats?d={ctx.days}">{e(tr("Alle Personen", "All people"))}</a></p>')
    extra = f"&amp;p={quote(person)}" if person else ""
    body = ui.section(tr("Unterhaltungen", "Conversations"),
                      filt + ui.table([tr("Zuletzt geändert", "Last changed"), tr("Person", "Person"), tr("Agent", "Agent"),
                                       tr("Nachrichten", "Messages"), tr("Inhalt", "Content")], rows, numeric=(3,))
                      + ui.pager(ctx, off, PAGE, total, extra),
                      tr("Ohne Freischaltung sehen Sie weder Namen noch Titel noch Inhalte. Eine Freischaltung braucht eine "
                         "Begründung, gilt nur für Sie und für begrenzte Zeit und wird protokolliert.",
                         "Without an unlock you see neither names nor titles nor content. An unlock needs a reason, applies "
                         "only to you and for a limited time, and is logged."))
    return ui.page(ctx, "chats", tr("Chats", "Chats"), body)


def page_chat(ctx, conversation_id):
    app = ctx.app
    if not CONV_RE.match(conversation_id):
        return None
    people = ctx.get(app.chats.people, {}, "LibreChat")
    owner = ctx.get(lambda: app.chats.conversation_owner(conversation_id), None, "LibreChat")
    if owner is None:
        return None
    email = (people.get(owner) or {}).get("email")
    pseud = app.pseudo.of(email)
    grant = app.unlocks.allows(ctx.user, conversation=conversation_id, person=pseud)
    if not grant:
        app.audit.append(ctx.user, "denied", what="chat", conversation=conversation_id)
        return ("redirect", f"/unlock?scope=conv:{quote(conversation_id)}&person={quote(pseud)}")
    conv = ctx.get(lambda: app.chats.conversation(conversation_id), None, "LibreChat")
    if not conv:
        return None
    app.audit.append(ctx.user, "view_chat", conversation=conversation_id, person=pseud, unlock=grant["id"])
    msgs = []
    for m in conv["messages"]:
        who = tr("Frage", "Question") if m["own"] else (m.get("sender") or tr("Antwort", "Answer"))
        meta = " · ".join(x for x in (who, fmt_dt(m["ts"], seconds=True), m.get("model")) if x)
        msgs.append(f'<article class="msg {"msg-own" if m["own"] else "msg-reply"}"><p class="msg-meta">{e(meta)}</p>'
                    f'<div class="msg-text">{e(m["text"]) or "<span class=muted>–</span>"}</div></article>')
    head = ui.table([tr("Person", "Person"), tr("Agent", "Agent"), tr("Begonnen", "Started"), tr("Zuletzt geändert", "Last changed")],
                    [[f'{e(email or "–")} <span class="muted">{e(pseud)}</span>', e(conv["agent"]), e(fmt_dt(conv["created"])),
                      e(fmt_dt(conv["updated"]))]], cls="plain")
    body = ui.section(conv["title"] or tr("(ohne Titel)", "(no title)"), head + "".join(msgs),
                      tr("Dieser Aufruf steht im Protokoll.", "This view is in the audit log."))
    body += f'<p><a href="/chats?d={ctx.days}">{e(tr("Zurück zur Liste", "Back to the list"))}</a></p>'
    return ui.page(ctx, "chats", tr("Unterhaltung", "Conversation"), body, periods=False)


def page_unlock(ctx, error=None, form=None):
    if ctx.role != "admin":
        ctx.notes.append(("warning", tr("Als Prüfer können Sie keinen Klartext freischalten.",
                                        "As an auditor you cannot unlock plain text.")))
        return ui.page(ctx, "chats", tr("Klartext freischalten", "Unlock plain text"), "", periods=False)
    form = form or {}
    scope = form.get("scope") or ctx.query.get("scope", ["all"])[0]
    person = form.get("person") or ctx.query.get("person", [""])[0]
    if error:
        ctx.notes.append(("critical", error))
    options = []
    conv = scope.split(":", 1)[1] if scope.startswith("conv:") and CONV_RE.match(scope.split(":", 1)[1]) else ""
    if conv:
        options.append((f"conv:{conv}", tr("Nur diese Unterhaltung", "Only this conversation")))
    if person and PERSON_RE.match(person):
        options.append((f"person:{person}", tr(f"Alle Unterhaltungen und Angaben von {person}",
                                               f"All conversations and data of {person}")))
    options.append(("all", tr("Alle Chats und alle Namen", "All chats and all names")))
    chosen = scope if scope in [o[0] for o in options] else options[0][0]
    radios = "".join(f'<label class="radio"><input type="radio" name="scope" value="{e(v)}"{" checked" if v == chosen else ""}> {e(t)}</label>'
                     for v, t in options)
    minutes = "".join(f'<option value="{m}"{" selected" if m == 30 else ""}>{m} {e(tr("Minuten", "minutes"))}</option>'
                      for m in UNLOCK_MINUTES)
    body = ui.section(
        tr("Begründung angeben", "State the reason"),
        f"""<form class="form" method="post" action="/unlock">{ctx.csrf_field()}
<input type="hidden" name="person" value="{e(person)}"><input type="hidden" name="back" value="{e(conv)}">
<fieldset><legend>{e(tr("Umfang", "Scope"))}</legend>{radios}</fieldset>
<label for="reason">{e(tr("Begründung", "Reason"))}</label>
<p class="hint" id="reason-hint">{e(tr(f"Mindestens {REASON_MIN} Zeichen: Anlass und wer ihn veranlasst hat, z. B. eine Ticketnummer.",
                                     f"At least {REASON_MIN} characters: the occasion and who requested it, e.g. a ticket number."))}</p>
<textarea id="reason" name="reason" rows="3" required minlength="{REASON_MIN}" maxlength="500" aria-describedby="reason-hint">{e(form.get("reason", ""))}</textarea>
<label for="minutes">{e(tr("Dauer", "Duration"))}</label><select id="minutes" name="minutes">{minutes}</select>
<button>{e(tr("Klartext freischalten", "Unlock plain text"))}</button></form>""",
        tr("Die Freischaltung gilt nur für Sie und endet von selbst. Ihr Name, die Zeit, der Umfang und die Begründung "
           "stehen danach im Protokoll, ebenso jede Unterhaltung, die Sie öffnen.",
           "The unlock applies only to you and ends by itself. Your name, the time, the scope and the reason are then in "
           "the audit log, as is every conversation you open."))
    return ui.page(ctx, "chats", tr("Klartext freischalten", "Unlock plain text"), body, periods=False)


ACTIONS = {"unlock": ("Klartext freigeschaltet", "Plain text unlocked"), "unlock_end": ("Freischaltung beendet", "Unlock ended"),
           "view_chat": ("Unterhaltung gelesen", "Conversation read"), "view_names": ("Namen angezeigt", "Names shown"),
           "export": ("Daten heruntergeladen", "Data downloaded"), "change": ("Änderung beauftragt", "Change requested"), "denied": ("Zugriff ohne Freischaltung", "Access without unlock"),
           "forbidden": ("Anmeldung ohne Berechtigung", "Login without permission")}


def page_audit(ctx):
    app = ctx.app
    ok, count, broken = app.audit.verify()
    state = ui.pill("good", tr(f"{fmt_num(count)} Einträge, Prüfsummen stimmen", f"{fmt_num(count)} entries, check sums match")) if ok \
        else ui.pill("critical", tr(f"Eintrag {broken} wurde verändert oder entfernt", f"entry {broken} was changed or removed"))
    rows = []
    for en in app.audit.latest(300):
        detail = en.get("detail") or {}
        text = "; ".join(f"{k}: {v}" for k, v in detail.items() if v not in ("", None))
        rows.append([e(fmt_dt(parse_ts(en.get("ts")), seconds=True)), e(en.get("actor")),
                     e(tr(*ACTIONS.get(en.get("action"), (en.get("action"), en.get("action"))))), e(text)])
    body = ui.section(tr("Protokoll der Admin-Oberfläche", "Audit log of the admin interface"),
                      f"<p>{state}</p>" + ui.table([tr("Zeit", "Time"), tr("Wer", "Who"), tr("Was", "What"), tr("Einzelheiten", "Details")],
                                                   rows, empty=tr("Noch keine Einträge.", "No entries yet.")),
                      tr("Jede Freischaltung, jeder Klartext-Aufruf und jeder Download. Die Einträge sind verkettet – eine "
                         "nachträgliche Änderung fällt auf.",
                         "Every unlock, every plain-text view and every download. The entries are chained – a later change "
                         "is noticed."))
    return ui.page(ctx, "audit", tr("Protokoll", "Audit log"), body, periods=False)


ROUTES = {"/": page_overview, "/operations": page_operations, "/costs": page_costs, "/usage": page_usage,
          "/findings": page_findings, "/requests": page_requests, "/chats": page_chats, "/audit": page_audit,
          "/unlock": page_unlock, "/agents": manage.page_agents, "/agents/edit": manage.page_agent_edit,
          "/groups": manage.page_groups, "/models": manage.page_models, "/changes": manage.page_changes,
          "/settings": manage.page_settings, "/access": manage.page_access}
POSTS = {"/access/save": manage.save_budgets, "/access/add": manage.add_service, "/access/remove": manage.remove_service,
         "/agents/save": manage.save_agent, "/agents/delete": manage.delete_agent, "/groups/save": manage.save_groups,
         "/models/save": manage.save_models, "/settings/save": manage.save_settings, "/changes/submit": manage.submit, "/changes/revert": manage.revert}


class Form(dict):
    """Form fields: get() gives the first value, get_all() every value of a field (check boxes)."""

    def __init__(self, fields):
        super().__init__({k: v[0] for k, v in fields.items()})
        self.fields = fields

    def get_all(self, key):
        return list(self.fields.get(key, []))


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "kira-admin"
    sys_version = ""
    app = None                 # set by serve()

    def log_message(self, fmt, *args):  # noqa: D102
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8", extra=()):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'self'; style-src-attr 'unsafe-inline'; script-src 'self'; img-src 'self'; "
                         "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _plain(self, code, text):
        self._send(code, text, "text/plain; charset=utf-8")

    def _icon(self, name):
        """The icon of an agent as the server reported it (config.json) – an image only: no script runs in it."""
        ctx = self._context("/agents", {})
        if not ctx:
            return None
        kinds = {"svg": "image/svg+xml", "png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
        data = (ctx.app.status.config().get("icon_files") or {}).get(name) if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", name) else None
        ext = name.rsplit(".", 1)[-1]
        if not data or ext not in kinds:
            return self._plain(404, "Not found")
        try:
            raw = base64.b64decode(data, validate=True)
        except ValueError:
            return self._plain(404, "Not found")
        self.send_response(200)
        self.send_header("Content-Type", kinds[ext])
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; sandbox")
        self.send_header("Cache-Control", "private, max-age=60")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)
        return None

    def _static(self, name):
        if not re.fullmatch(r"[a-z]+\.(css|js|svg)", name):
            return self._plain(404, "Not found")
        try:
            with open(os.path.join(STATIC, name), "rb") as fh:
                data = fh.read()
        except OSError:
            return self._plain(404, "Not found")
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "private, max-age=300")
        self.end_headers()
        self.wfile.write(data)

    def _context(self, path, query):
        """The request context, or None after answering 401/403."""
        app = self.app
        user = (self.headers.get("X-Auth-Request-Email") or "").strip().lower()
        groups = (self.headers.get("X-Auth-Request-Groups") or "").split(",")
        if app.demo_user:
            user, groups = app.demo_user, list(app.admin_groups)
        if not user:
            self._plain(401, tr("Nicht angemeldet.", "Not logged in."))
            return None
        role = app.role_of(groups)
        if not role:
            app.audit.append(user, "forbidden", path=path)
            self._plain(403, tr("Für die Admin-Oberfläche fehlt Ihnen die Berechtigung.",
                                "You have no permission for the admin interface."))
            return None
        return Ctx(app, user, role, path, query)

    def _finish(self, ctx, result):
        if ctx.names_shown:
            ctx.app.audit.append(ctx.user, "view_names", page=ctx.path)
        if result is None:
            return self._plain(404, tr("Nicht gefunden.", "Not found."))
        if isinstance(result, tuple) and result[0] == "redirect":
            return self._send(303, "", extra=[("Location", result[1])])
        if isinstance(result, tuple) and result[0] == "csv":
            return self._send(200, result[2], "text/csv; charset=utf-8",
                              extra=[("Content-Disposition", f'attachment; filename="{result[1]}"')])
        return self._send(200, result)

    def _language(self):
        """The language the admin chose (cookie kira_lang) for this request; without it the language of KIRA."""
        m = re.search(r"(?:^|;\s*)kira_lang=(de|en)(?:;|$)", self.headers.get("Cookie") or "")
        set_lang(m.group(1) if m else None)

    def do_GET(self):  # noqa: N802
        url = urlsplit(self.path)
        path = url.path.rstrip("/") or "/"
        if path == "/health":
            return self._plain(200, "ok")
        if path.startswith("/static/"):
            return self._static(path[len("/static/"):])
        self._language()
        if path.startswith("/agent-icon/"):
            return self._icon(path[len("/agent-icon/"):])
        if path in ("/lang/de", "/lang/en"):             # only a display preference: no login state, nothing is changed
            back = parse_qs(url.query).get("back", ["/"])[0]
            if not re.fullmatch(r"/[A-Za-z0-9/_-]*", back) or back.startswith("//"):
                back = "/"
            return self._send(303, "", extra=[("Location", back), ("Set-Cookie", f"kira_lang={path[-2:]}; Path=/; Max-Age=31536000; "
                                                                                  "Secure; HttpOnly; SameSite=Lax")])
        ctx = self._context(path, parse_qs(url.query))
        if not ctx:
            return None
        try:
            if path.startswith("/chats/"):
                result = page_chat(ctx, path[len("/chats/"):])
            elif path in ROUTES:
                result = ROUTES[path](ctx)
            else:
                result = None
        except Exception:                                # noqa: BLE001 – never show a stack trace
            log.exception("page %s", path)
            return self._plain(500, tr("Die Seite konnte nicht erstellt werden – Einzelheiten im Log von admin-web.",
                                       "The page could not be built – details in the log of admin-web."))
        return self._finish(ctx, result)

    do_HEAD = do_GET  # noqa: N815

    def do_POST(self):  # noqa: N802
        url = urlsplit(self.path)
        path = url.path.rstrip("/")
        self._language()
        ctx = self._context(path, {})
        if not ctx:
            return None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > 600000:
            return self._plain(413, "Too large")
        form = Form(parse_qs(self.rfile.read(length).decode("utf-8", "replace"), keep_blank_values=True))
        if not hmac.compare_digest(form.get("csrf", ""), ctx.app.csrf(ctx.user)):
            return self._plain(403, tr("Das Formular ist abgelaufen – bitte die Seite neu laden.",
                                       "The form has expired – please reload the page."))
        if path == "/unlock/end":
            # the button of one unlock ends that one; without an id (older page) nothing is guessed
            unlock_id = form.get("id", "")
            if re.fullmatch(r"[0-9a-f]{12}", unlock_id):
                ctx.app.unlocks.end(ctx.user, unlock_id)
            return self._send(303, "", extra=[("Location", "/chats")])
        if path == "/unlock":
            if ctx.role != "admin":
                ctx.app.audit.append(ctx.user, "denied", what="unlock")
                return self._plain(403, tr("Als Prüfer können Sie keinen Klartext freischalten.",
                                           "As an auditor you cannot unlock plain text."))
            scope = form.get("scope", "")
            valid = scope == "all" or (scope.startswith("conv:") and CONV_RE.match(scope[5:])) \
                or (scope.startswith("person:") and PERSON_RE.match(scope[7:]))
            try:
                if not valid:
                    raise ValueError("scope")
                ctx.app.unlocks.grant(ctx.user, form.get("reason", ""), scope, int(form.get("minutes") or 0))
            except ValueError as err:
                msg = {"reason": tr(f"Bitte eine Begründung mit mindestens {REASON_MIN} Zeichen angeben.",
                                    f"Please state a reason of at least {REASON_MIN} characters.")}.get(
                    str(err), tr("Bitte Umfang und Dauer wählen.", "Please choose scope and duration."))
                ctx.query = {}
                return self._send(400, page_unlock(ctx, msg, form))
            back = form.get("back", "")
            target = f"/chats/{quote(back)}" if scope.startswith("conv:") and CONV_RE.match(back) else "/chats"
            return self._send(303, "", extra=[("Location", target)])
        if path in POSTS:
            if ctx.role != "admin":
                ctx.app.audit.append(ctx.user, "denied", what=path)
                return self._plain(403, tr("Als Prüfer können Sie nichts ändern.", "As an auditor you cannot change anything."))
            try:
                result = POSTS[path](ctx, form)
            except Exception:                            # noqa: BLE001 – never show a stack trace
                log.exception("form %s", path)
                return self._plain(500, tr("Die Änderung konnte nicht vorbereitet werden – Einzelheiten im Log von admin-web.",
                                           "The change could not be prepared – details in the log of admin-web."))
            return self._finish(ctx, result)
        return self._plain(404, tr("Nicht gefunden.", "Not found."))


def build_app():
    tz_name = env("KIRA_TZ", "Europe/Berlin")
    secret = env("ADMIN_SECRET", required=True)
    groups = [g.strip() for g in env("ADMIN_GROUPS", "").split(",") if g.strip()]
    auditors = [g.strip() for g in env("AUDITOR_GROUPS", "").split(",") if g.strip()]
    state = env("STATE_DIR", "/state")
    if env("ADMIN_DEMO", "false") == "true":
        from .demo import Demo
        demo = Demo()
        log.warning("ADMIN_DEMO=true – invented data, no login")
        return App(demo.status, demo.bifrost, demo.chats, state, secret, groups or ["kira-admins"], auditors,
                   demo_user=env("ADMIN_DEMO_USER", "admin@example.org"))
    if not groups:
        raise SystemExit("ADMIN_GROUPS is not set")
    from .sources import Bifrost, Chats, Status
    data = env("DATA_DIR", "/data")
    return App(Status(data), Bifrost(env("BIFROST_DSN", required=True), tz_name),
               Chats.connect(env("MONGO_URI", required=True), tz_name), state, secret, groups, auditors,
               queue_dir=env("QUEUE_DIR", "/queue"), data_dir=data)


def serve(app, port=8080):
    Handler.app = app
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    return server


def main():
    server = serve(build_app(), int(env("PORT", "8080")))
    log.info("admin interface on port %s", server.server_address[1])
    server.serve_forever()


if __name__ == "__main__":
    main()
