"""The settings of KIRA (env/setup.env) as a schema: what exists, in which form, when it applies.

One description (settings.json) for three users: the settings page of the admin interface, the installation in the
browser (kira/scripts/install-wizard.py) and the host side that checks every change (kira/scripts/admin-apply.py).
The forms of the values are those setup.sh asks for.
"""
import html
import json
import os
import re

SCHEMA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
DOMAIN = r"[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+"
IP = r"([0-9]{1,3}\.){3}[0-9]{1,3}"
FORMS = {"domain": DOMAIN, "ipv4": IP, "iplist": rf"{IP}(/[0-9]{{1,2}})?( +{IP}(/[0-9]{{1,2}})?)*",
         "email": r"[^@ \"$`\\]+@[^@ \"$`\\]+\.[^@ \"$`\\]+", "url": r"https?://[A-Za-z0-9.-]+(:[0-9]+)?(/[^\s\"$`\\]*)?",
         "vllm_url": r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?/?", "https_host": r"https://[A-Za-z0-9.-]+/?",
         "https_url": r"https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/?#&=%+@:,;-]*)?",
         "gmodel": r"(anthropic|openai|azure)/[A-Za-z0-9][A-Za-z0-9._-]*", "mname": r"[A-Za-z0-9][A-Za-z0-9._-]*",
         "level": r"([1-9]|10)", "money": r"[0-9]{1,6}([.][0-9]{1,2})?"}
SAFE = re.compile(r"^[][A-Za-z0-9 ._:/@,+=?&%~-]*$")          # what setup.sh accepts as an answer (no quotes, $, `, \)
HINTS = {"domain": ("ein Hostname wie kira.example.com", "a host name like kira.example.com"),
         "ipv4": ("eine IPv4-Adresse", "an IPv4 address"),
         "iplist": ("IPv4-Adressen oder Netze, durch Leerzeichen getrennt", "IPv4 addresses or networks, space-separated"),
         "email": ("eine E-Mail-Adresse", "an e-mail address"), "url": ("eine Adresse mit https://", "an address with https://"),
         "vllm_url": ("die Form http://host:port", "the form http://host:port"),
         "https_host": ("die Form https://<name>", "the form https://<name>"),
         "https_url": ("eine Adresse mit https://", "an address with https://"),
         "gmodel": ("die Form anbieter/modell (anthropic, openai, azure)", "the form provider/model (anthropic, openai, azure)"),
         "mname": ("ein Modellname ohne Anbieter", "a model name without provider"), "level": ("1 bis 10", "1 to 10"),
         "money": ("ein Betrag wie 25 oder 7.5", "an amount like 25 or 7.5")}


def load(path=SCHEMA_FILE):
    with open(path, encoding="utf-8") as fh:
        schema = json.load(fh)
    schema["fields"] = {f["key"]: f for s in schema["sections"] for f in s["fields"]}
    schema["secret_ids"] = {s["id"]: s for s in schema["secrets"]}
    return schema


class Invalid(ValueError):
    """A value does not have the form of its setting; args[0] = (German, English) hint."""


def check(field, raw):
    """A value in the form setup.env stores it; raises Invalid."""
    value = " ".join(str(raw or "").split())
    kind = field["type"]
    if kind == "bool":
        if value not in ("true", "false"):
            raise Invalid(("ja oder nein", "yes or no"))
        return value
    if value == "":
        return value
    if not SAFE.match(value) or len(value) > 2000:
        raise Invalid(("ohne Anführungszeichen, $, ` und \\", "without quotes, $, ` and \\"))
    if kind == "choice":
        if value not in field["choices"]:
            raise Invalid((" / ".join(c for c in field["choices"] if c),) * 2)
    elif kind == "number":
        if not re.fullmatch(r"[0-9]{1,9}", value) or not field["min"] <= int(value) <= field["max"]:
            raise Invalid((f"eine Zahl von {field['min']} bis {field['max']}", f"a number from {field['min']} to {field['max']}"))
        value = str(int(value))
    elif kind in ("duration", "days"):
        m = re.fullmatch(r"([0-9]{1,5})([hd])", value.lower())
        hours = int(m.group(1)) * (24 if m.group(2) == "d" else 1) if m else -1
        if not m or (kind == "days" and m.group(2) != "d") or not field["min"] * (24 if kind == "days" else 1) <= hours \
                <= field["max"] * (24 if kind == "days" else 1):
            raise Invalid(("eine Dauer wie 12h oder 90d im erlaubten Bereich", "a duration like 12h or 90d within the allowed range")
                          if kind == "duration" else ("ganze Tage wie 90d", "whole days like 90d"))
        value = value.lower()
    elif kind == "text":
        if not re.fullmatch(field["pattern"].strip("^$"), value):
            raise Invalid(("eine andere Form (siehe Hinweis)", "another form (see the hint)"))
    elif not re.fullmatch(FORMS[kind], value):
        raise Invalid(HINTS[kind])
    return value


def check_secret(secret, raw):
    value = str(raw or "").strip()
    if value and (not SAFE.match(value) or len(value) > 2000
                  or (secret.get("pattern") and not re.fullmatch(secret["pattern"].strip("^$"), value))):
        raise Invalid(("eine andere Form – ohne Anführungszeichen, $, ` und \\", "another form – without quotes, $, ` and \\"))
    return value


def holds(cond, values):
    """'KEY' = switch on, 'KEY!' = not empty, 'KEY=value' = exactly this value."""
    if not cond:
        return True
    if cond.endswith("!"):
        return bool(values.get(cond[:-1]))
    if "=" in cond:
        key, _, want = cond.partition("=")
        return values.get(key, "") == want
    return values.get(cond) == "true"


def applies(item, values):
    """Does this field matter with these values? (its switch is on, and what excludes it is off)"""
    return holds(item.get("when"), values) and not (item.get("unless") and holds(item["unless"], values))


def cond_attrs(item):
    """The conditions of a field as attributes – static/app.js greys fields in and out while the form is filled in."""
    return "".join(f' data-{k}="{html.escape(item[k], quote=True)}"' for k in ("when", "unless") if item.get(k))


def read_form(schema, section, form, current, lang, first=False, locked=()):
    """One section of a form → (values, secrets, errors). current: all values so far (for conditions).
    Switches that are not ticked become false; fields that do not apply keep their value; locked keys are ignored."""
    def tr(pair):
        return pair[1] if lang == "en" else pair[0]
    values, secrets, errors = {}, {}, []
    merged = dict(current)
    for f in section["fields"]:                           # switches first: they decide which fields apply
        if f["type"] == "bool" and f["key"] not in locked:
            values[f["key"]] = merged[f["key"]] = "true" if form.get(f["key"]) == "true" else "false"
    for f in section["fields"]:
        key = f["key"]
        if f["type"] == "bool" or key in locked:
            continue
        if f["type"] == "level" and not applies(f, merged):   # a slider always sends a value – hidden, it changes nothing
            continue
        try:
            values[key] = merged[key] = check(f, form.get(key, current.get(key, "")))
        except Invalid as err:
            errors.append(f"{f['label'][lang]}: {tr(err.args[0])}.")
            values[key] = merged[key] = str(form.get(key, ""))
    for f in section["fields"]:
        if f.get("required") and f["key"] not in locked and applies(f, merged) and not merged.get(f["key"]):
            errors.append(tr((f"{f['label']['de']} fehlt.", f"{f['label']['en']} is missing.")))
    for s in schema["secrets"]:
        if s["section"] != section["id"]:
            continue
        try:
            value = check_secret(s, form.get("secret_" + s["id"], ""))
        except Invalid as err:
            errors.append(f"{s['label'][lang]}: {tr(err.args[0])}.")
            continue
        if value:
            secrets[s["id"]] = value
        elif first and not s.get("optional") and applies(s, merged):
            errors.append(tr((f"{s['label']['de']} fehlt.", f"{s['label']['en']} is missing.")))
    return values, secrets, errors


def e(value):
    return html.escape("" if value is None else str(value), quote=True)


def render(schema, section, values, lang, first=False, locked=(), given=(), examples=None):
    """Form fields of one section (without the <form>). Fields that do not apply are hidden (static/app.css; without JavaScript greyed), so a switch can be
    turned on and its fields filled in at once. given: ids of secrets already entered (installation)."""
    def tr(de, en):
        return en if lang == "en" else de
    out = []

    def helptext(item):
        """{NAME} in a help text = the value of that name in models.env (example models stay in one place)."""
        return re.sub(r"\{([A-Z_]+)\}", lambda m: (examples or {}).get(m.group(1)) or "…", item["help"][lang])

    def secret(s):
        dim = "" if applies(s, values) else " field-off"
        text = helptext(s) if s.get("help") else ""
        if not first and not s.get("file"):      # asked once by setup.sh: a new value only counts while none is stored
            text = (text + " " if text else "") + tr("Wird nur beim ersten Einschalten gebraucht; später ändern: auf dem Server.",
                                                     "Only needed when the feature is first switched on; to change it later: on the server.")
        hint = f'<p class="hint">{e(text)}</p>' if text else ""
        kind = "text" if s.get("plain") else "password"
        state = tr("ist eingetragen – leer lassen, um es zu behalten", "is entered – leave empty to keep it") if s["id"] in given \
            else ("" if first else tr("leer lassen, um den bisherigen Wert zu behalten", "leave empty to keep the current value"))
        out.append(f'<div class="field{dim}"{cond_attrs(s)}><label for="secret_{s["id"]}">{e(s["label"][lang])}</label>{hint}'
                   f'<input id="secret_{s["id"]}" name="secret_{s["id"]}" type="{kind}" value="" placeholder="{e(state)}" autocomplete="off"></div>')

    own = [s for s in schema["secrets"] if s["section"] == section["id"]]
    for f in section["fields"]:
        for s in own:                             # "before": a key or secret that belongs next to a field, not at the end
            if s.get("before") == f["key"]:
                secret(s)
        key, value = f["key"], values.get(f["key"], "")
        lock = key in locked
        attrs = " disabled" if lock else ""
        note = f' <span class="muted">{e(tr("nur auf dem Server änderbar", "can only be changed on the server"))}</span>' if lock else ""
        dim = "" if applies(f, values) else " field-off"
        hint = f'<p class="hint">{e(helptext(f))}</p>' if f.get("help") else ""
        if f["type"] == "bool":
            out.append(f'<div class="field{dim}"{cond_attrs(f)}><label class="radio"><input type="checkbox" name="{key}" value="true"'
                       f'{" checked" if value == "true" else ""}{attrs}> <strong>{e(f["label"][lang])}</strong>{note}</label>{hint}</div>')
            continue
        label = f'<label for="{key}">{e(f["label"][lang])}{note}</label>{hint}'
        if f["type"] == "level":                  # strictness: a slider from lax (green) to strict (red) with what the level means
            level = value if re.fullmatch(FORMS["level"], value or "") else f.get("default", "5")
            texts = f.get("levels", {}).get(lang) or []
            now = texts[int(level) - 1] if texts else ""
            word = tr("Stufe", "Level")
            out.append(f'<div class="field{dim}"{cond_attrs(f)}>{label}<div class="level"><span>1 · {e(tr("locker", "lax"))}</span>'
                       f'<input type="range" id="{key}" name="{key}" min="1" max="10" step="1" value="{e(level)}"{attrs} '
                       f'data-word="{e(word)}" data-levels="{e(json.dumps(texts, ensure_ascii=False))}">'
                       f'<span>10 · {e(tr("streng", "strict"))}</span></div>'
                       f'<output class="level-text" for="{key}">{e(word)} {e(level)}: {e(now)}</output></div>')
            continue
        if f["type"] == "choice":
            opts = "".join(f'<option value="{e(c)}"{" selected" if c == (value or f.get("default", "")) else ""}>'
                           f'{e(c or tr("(Vorgabe)", "(default)"))}</option>' for c in f["choices"])
            control = f'<select id="{key}" name="{key}"{attrs}>{opts}</select>'
        else:
            holder = f' placeholder="{e(f["default"])}"' if f.get("default") else ""
            control = f'<input id="{key}" name="{key}" value="{e(value)}"{holder}{attrs} autocomplete="off">'
        out.append(f'<div class="field{dim}"{cond_attrs(f)}>{label}{control}</div>')
    keys = {f["key"] for f in section["fields"]}
    for s in own:
        if s.get("before") not in keys:
            secret(s)
    return "".join(out)
