"""HTML building blocks of the admin interface: page frame, tiles, tables, charts (SVG, drawn on the server).

No template engine and no external files: the pages are small, and the browser may only load /static of this service
(Content-Security-Policy). Every value passes through e() before it reaches the page.
"""
import html
import math

from .common import fmt_day, fmt_num, tr


def e(value):
    return html.escape("" if value is None else str(value), quote=True)


# ---------------------------------------------------------------- page frame
NAV = [
    (None, [("/", "overview", ("Überblick", "Overview"))]),
    (("Betrieb", "Operations"), [("/operations", "operations", ("Systemzustand", "System state")),
                                  ("/requests", "requests", ("Anfragen", "Requests"))]),
    (("Auswertung", "Analysis"), [("/costs", "costs", ("Kosten", "Costs")),
                                   ("/usage", "usage", ("Nutzung", "Usage"))]),
    (("Verwaltung", "Management"), [("/agents", "agents", ("Agenten", "Agents")),
                                     ("/groups", "groups", ("Gruppen", "Groups")),
                                     ("/models", "models", ("Modelle", "Models")),
                                     ("/access", "access", ("Zugänge und Budgets", "Access and budgets")),
                                     ("/settings", "settings", ("Einstellungen", "Settings")),
                                     ("/changes", "changes", ("Änderungen", "Changes"))]),
    (("Aufsicht", "Oversight"), [("/findings", "findings", ("Datenschutz und Sicherheit", "Privacy and safety")),
                                  ("/chats", "chats", ("Chats", "Chats")),
                                  ("/audit", "audit", ("Protokoll", "Audit log"))]),
]
CURRENT = ' aria-current="true"'
NUM = ' class="num"'
PERIODS = [(1, ("Heute", "Today")), (7, ("7 Tage", "7 days")), (30, ("30 Tage", "30 days")), (90, ("90 Tage", "90 days"))]


def page(ctx, active, title, body, periods=True):
    """ctx: the request context of web.py (user, role, days, unlocks, notes, csrf, path)."""
    nav = []
    for group, items in NAV:
        if group:
            nav.append(f'<p class="nav-group">{e(tr(*group))}</p>')
        for href, key, label in items:
            cur = ' aria-current="page"' if key == active else ""
            nav.append(f'<a href="{href}{ctx.period_query()}"{cur}>{e(tr(*label))}</a>')
    period = ""
    if periods:
        links = "".join(
            f'<a href="{e(ctx.path)}?d={d}"{CURRENT if d == ctx.days else ""}>{e(tr(*label))}</a>'
            for d, label in PERIODS)
        period = f'<nav class="period" aria-label="{e(tr("Zeitraum", "Period"))}">{links}</nav>'
    band = ""
    for u in ctx.unlocks:
        band += (f'<form class="unlock-band" method="post" action="/unlock/end">{ctx.csrf_field()}'
                 f'<input type="hidden" name="id" value="{e(u["id"])}">'
                 f'<p><strong>{e(tr("Klartext ist freigeschaltet", "Plain text is unlocked"))}</strong> '
                 f'{e(scope_label(u["scope"]))}, {e(tr("bis", "until"))} {e(ctx.clock(u["until"]))}. '
                 f'{e(tr("Begründung", "Reason"))}: {e(u["reason"])}</p>'
                 f'<button>{e(tr("Freischaltung beenden", "End unlock"))}</button></form>')
    notes = "".join(f'<p class="note note-{e(kind)}">{e(text)}</p>' for kind, text in ctx.notes)
    role = tr("Admin", "Admin") if ctx.role == "admin" else tr("Prüfer (nur lesen)", "Auditor (read only)")
    logout = f' · <a href="{e(ctx.app.logout_url)}">{e(tr("Abmelden", "Log out"))}</a>' if getattr(ctx.app, "logout_url", "") else ""
    return f"""<!doctype html>
<html lang="{e(tr('de', 'en'))}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} – KIRAhub Admin</title>
<link rel="stylesheet" href="/static/app.css"><link rel="icon" href="/static/icon.svg">
<script src="/static/app.js" defer></script><noscript><link rel="stylesheet" href="/static/noscript.css"></noscript></head>
<body>
<a class="skip" href="#main">{e(tr("Zum Inhalt", "Skip to content"))}</a>
<header class="top"><a class="brand" href="/"><img src="/static/icon.svg" alt="" width="28" height="28"><span>KIRA<span class="hub">hub</span> Admin</span></a>
<nav class="lang" aria-label="{e(tr('Sprache', 'Language'))}"><a href="/lang/de?back={e(ctx.path)}" lang="de"{CURRENT if tr('de', 'en') == 'de' else ''}>Deutsch</a><a href="/lang/en?back={e(ctx.path)}" lang="en"{CURRENT if tr('de', 'en') == 'en' else ''}>English</a></nav>
<p class="who">{e(ctx.user)}<span>{e(role)}{logout}</span></p></header>
{band}
<div class="frame"><nav class="side" aria-label="{e(tr('Bereiche', 'Sections'))}">{''.join(nav)}</nav>
<main id="main"><div class="head"><h1>{e(title)}</h1>{period}</div>{notes}{body}</main></div>
<div id="tip" role="status" hidden></div>
</body></html>"""


def scope_label(scope):
    if scope == "all":
        return tr("für alle Chats und Namen", "for all chats and names")
    if scope.startswith("conv:"):
        return tr("für eine Unterhaltung", "for one conversation")
    return tr("für eine Person", "for one person") + f" ({scope.split(':', 1)[1]})"


# ---------------------------------------------------------------- small parts
def tiles(items):
    """items: (label, value, hint or '', state or '') – state: good, warning, critical."""
    out = []
    for label, value, hint, state in items:
        cls = f" tile-{state}" if state else ""
        hint_html = f'<p class="tile-hint">{e(hint)}</p>' if hint else ""
        out.append(f'<div class="tile{cls}"><p class="tile-label">{e(label)}</p>'
                   f'<p class="tile-value">{e(value)}</p>{hint_html}</div>')
    return f'<div class="tiles">{"".join(out)}</div>'


STATE = {"good": ("✓", ("in Ordnung", "ok")), "warning": ("!", ("Hinweis", "notice")),
         "critical": ("✕", ("Störung", "problem")), "off": ("–", ("aus", "off"))}


def pill(state, label=None):
    """Status with sign and words – never colour alone."""
    sign, words = STATE[state]
    return f'<span class="pill pill-{state}"><span aria-hidden="true">{sign}</span> {e(label or tr(*words))}</span>'


def table(headers, rows, numeric=(), empty=None, cls=""):
    """headers: texts; rows: lists of already escaped HTML cells; numeric: column numbers aligned right."""
    if not rows:
        return f'<p class="empty">{e(empty or tr("Keine Einträge im Zeitraum.", "Nothing in this period."))}</p>'
    head = "".join(f'<th{NUM if i in numeric else ""} scope="col">{e(h)}</th>' for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(f'<td{NUM if i in numeric else ""}>{c}</td>' for i, c in enumerate(r))
                   + "</tr>" for r in rows)
    return f'<div class="table-wrap"><table class="{e(cls)}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def section(title, body, hint=None):
    hint_html = f'<p class="hint">{e(hint)}</p>' if hint else ""
    return f'<section class="panel"><h2>{e(title)}</h2>{hint_html}{body}</section>'


def pager(ctx, offset, limit, total, extra=""):
    if total <= limit:
        return ""
    links = []
    if offset > 0:
        links.append(f'<a href="{e(ctx.path)}?d={ctx.days}&amp;o={max(0, offset - limit)}{extra}">{e(tr("Neuere", "Newer"))}</a>')
    if offset + limit < total:
        links.append(f'<a href="{e(ctx.path)}?d={ctx.days}&amp;o={offset + limit}{extra}">{e(tr("Ältere", "Older"))}</a>')
    shown = f"{offset + 1}–{min(total, offset + limit)} {tr('von', 'of')} {fmt_num(total)}"
    return f'<p class="pager"><span>{e(shown)}</span>{"".join(links)}</p>'


def meter(used, limit):
    """Share of a limit as a bar with the numbers next to it."""
    share = 0 if not limit else min(1.0, used / limit)
    state = "critical" if share >= 0.95 else "warning" if share >= 0.8 else "good"
    return (f'<span class="meter meter-{state}"><span style="width:{share * 100:.1f}%"></span></span>'
            f'<span class="meter-text">{fmt_num(share * 100)} %</span>')


# ---------------------------------------------------------------- charts
def _nice_max(value):
    if value <= 0:
        return 1.0
    exp = 10 ** math.floor(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        if value <= step * exp:
            return step * exp
    return 10 * exp


def bar_chart(rows, series, fmt, label):
    """Bars per day. rows: dicts with 'day'; series: [(key, name)] – one series, or several stacked.
    fmt: number → text for axis and tooltip; label: what the chart shows (accessible name).
    Colours: fixed order (series-1 …), never by rank. Below every chart the same numbers as a table."""
    if not rows:
        return f'<p class="empty">{e(tr("Keine Daten im Zeitraum.", "No data in this period."))}</p>'
    w, h, left, bottom, top = 720, 220, 56, 24, 10
    plot_w, plot_h = w - left - 8, h - bottom - top
    peak = _nice_max(max(sum(r.get(k) or 0 for k, _ in series) for r in rows))
    if all(isinstance(r.get(k) or 0, int) for r in rows for k, _ in series):
        top_value = max(sum(r.get(k) or 0 for k, _ in series) for r in rows)   # counts: whole numbers on the grid
        exp = 10 ** max(0, math.floor(math.log10(max(1, top_value / 4))))
        peak = 4 * next(s * exp for s in (1, 2, 2.5, 5, 10) if 4 * s * exp >= top_value and (s * exp) % 1 == 0)
    slot = plot_w / len(rows)
    bar_w = max(2.0, min(28.0, slot - 2))               # 2px gap between neighbours
    parts = [f'<svg class="chart" viewBox="0 0 {w} {h}" role="img" aria-label="{e(label)}">']
    for i in range(5):                                   # recessive grid, values on the left
        y = top + plot_h - plot_h * i / 4
        parts.append(f'<line class="{"grid base" if i == 0 else "grid"}" x1="{left}" x2="{w - 8}" y1="{y:.1f}" y2="{y:.1f}"/>'
                     f'<text class="axis" x="{left - 8}" y="{y + 4:.1f}" text-anchor="end">{e(fmt(peak * i / 4))}</text>')
    every = max(1, math.ceil(len(rows) / 10))
    for i, r in enumerate(rows):
        x = left + slot * i + (slot - bar_w) / 2
        y = top + plot_h
        tip = [fmt_day(r["day"])] + [f"{name}: {fmt(r.get(k) or 0)}" for k, name in series]
        for n, (k, _) in enumerate(series):
            value = r.get(k) or 0
            bh = plot_h * value / peak
            if bh <= 0:
                continue
            seg = max(0.0, bh - (2 if n else 0))         # 2px surface gap between stacked segments
            y -= bh
            last = n == len(series) - 1 or not any((r.get(k2) or 0) > 0 for k2, _ in series[n + 1:])
            radius = min(4.0, bar_w / 2, seg) if last else 0
            parts.append(_bar(x, y, bar_w, seg, radius, n + 1))
        parts.append(f'<rect class="hit" x="{left + slot * i:.1f}" y="{top}" width="{slot:.1f}" height="{plot_h}" '
                     f'tabindex="0" data-tip="{e(" · ".join(tip))}"/>')
        if i % every == 0:
            parts.append(f'<text class="axis" x="{x + bar_w / 2:.1f}" y="{h - 6}" text-anchor="middle">{e(fmt_day(r["day"]))}</text>')
    parts.append("</svg>")
    legend = ""
    if len(series) > 1:
        legend = '<p class="legend">' + "".join(
            f'<span><i class="swatch s{n + 1}"></i>{e(name)}</span>' for n, (_, name) in enumerate(series)) + "</p>"
    rows_html = [[e(fmt_day(r["day"]))] + [e(fmt(r.get(k) or 0)) for k, _ in series] for r in rows]
    tab = table([tr("Tag", "Day")] + [name for _, name in series], rows_html, numeric=range(1, len(series) + 1))
    return (f'<figure class="figure">{legend}{"".join(parts)}'
            f'<details><summary>{e(tr("Als Tabelle anzeigen", "Show as table"))}</summary>{tab}</details></figure>')


def _bar(x, y, width, height, radius, slot):
    """A bar with rounded top corners only (the bottom stays on the baseline or the segment below)."""
    if radius <= 0:
        return f'<rect class="s{slot}" x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:.1f}"/>'
    r = radius
    return (f'<path class="s{slot}" d="M{x:.1f},{y + height:.1f} V{y + r:.1f} Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f} '
            f'H{x + width - r:.1f} Q{x + width:.1f},{y:.1f} {x + width:.1f},{y + r:.1f} V{y + height:.1f} Z"/>')


def bar_list(rows, name_key, value_key, fmt, header, columns=(), empty=None, name_html=None):
    """Ranked list as a table with a bar per row. header: name of the value; columns: [(header, key, format
    function)] after the value; name_html: row → escaped HTML of the name (default: the text of name_key)."""
    if not rows:
        return f'<p class="empty">{e(empty or tr("Keine Daten im Zeitraum.", "No data in this period."))}</p>'
    peak = max((r.get(value_key) or 0) for r in rows) or 1
    out = []
    for r in rows:
        value = r.get(value_key) or 0
        name = name_html(r) if name_html else e(r.get(name_key) or "–")
        cells = "".join(f'<td class="num">{e(f(r.get(k)))}</td>' for _, k, f in columns)
        out.append(f'<tr><th scope="row">{name}</th>'
                   f'<td class="bar"><span style="width:{max(0.5, 100 * value / peak):.1f}%"></span></td>'
                   f'<td class="num">{e(fmt(value))}</td>{cells}</tr>')
    head = "".join(f'<th class="num" scope="col">{e(h)}</th>' for h, _, _ in columns)
    return (f'<div class="table-wrap"><table class="bars"><thead><tr><th scope="col"></th><th scope="col"></th>'
            f'<th class="num" scope="col">{e(header)}</th>{head}</tr></thead>'
            f'<tbody>{"".join(out)}</tbody></table></div>')
