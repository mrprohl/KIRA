"""Management pages of the admin interface: agents, groups, models – and the queue of change requests.

Nothing here changes KIRA directly. A form builds a change request (a list of file operations), the admin sees the
differences and confirms, and the request is put into the queue. The host applies it (kira/scripts/admin-apply.py):
it checks every operation again, runs setup.sh and puts the files back if setup.sh refuses the result.
"""
import base64
import difflib
import hashlib
import hmac
import json
import os
import re
import secrets

from . import settings as cfgschema
from . import ui
from .common import fmt_dt, fmt_usd, lang, now, parse_ts, tr
from .ui import e

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
FILE_RE = re.compile(r"^\d{2}-[a-z0-9][a-z0-9-]{0,40}$")
GROUP_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MODEL_RE = re.compile(r"^[a-z]+/[A-Za-z0-9][A-Za-z0-9._-]*$")
TEXT_RE = re.compile(r'^[^"$`\\\r\n]{0,300}$')                 # what a quoted value of an env file may hold
# (key, label, what it does – shown under the switch)
FLAGS = [
    ("WEB_SEARCH", ("Websuche", "Web search"),
     ("Der Agent sucht bei Bedarf im Internet und nennt seine Quellen als Links. Dabei verlassen Suchbegriffe den Server – "
      "auch bei einem vertraulichen Agenten.",
      "The agent searches the internet when needed and names its sources as links. Search terms leave the server for that – "
      "also with a confidential agent.")),
    ("FILE_SEARCH", ("Hochgeladene Dateien durchsuchen", "Search uploaded files"),
     ("Nutzer können Dateien in den Chat hochladen. Der Agent liest sie nicht am Stück, sondern sucht darin die Stellen, die "
      "zur Frage passen – das spart Kosten bei großen Dateien.",
      "Users can upload files to the chat. The agent does not read them in one piece but looks for the passages that match "
      "the question – that saves costs with large files.")),
    ("INTRANET", ("Intranet durchsuchen (Onyx)", "Search the intranet (Onyx)"),
     ("Der Agent durchsucht das Intranet und alles andere, was in Onyx angebunden ist, und nennt die Fundstellen als Links. "
      "Braucht Onyx (Einstellungen).",
      "The agent searches the intranet and everything else that is connected in Onyx, and names the hits as links. Needs "
      "Onyx (Settings).")),
    ("DOCS", ("Dokumente aus eigenem Ordner durchsuchen", "Search documents in its own folder"),
     ("Der Agent hat einen eigenen Ordner auf dem Dateiserver und durchsucht die Dokumente darin. Der Ordner heißt wie der "
      "technische Name des Agenten. Zu einer Frage bekommt er die passenden Textstellen und nennt die Datei als Link.",
      "The agent has a folder of its own on the file server and searches the documents in it. The folder is named like "
      "the technical name of the agent. For a question it gets the matching passages and names the file as a link.")),
    ("DOCS_READ", ("Dokumente aus eigenem Ordner ganz lesen", "Read documents in its own folder in full"),
     ("Zusätzlich zur Suche darf der Agent ein gefundenes Dokument am Stück lesen – für Zusammenfassungen und lange "
      "Abschnitte, bei denen Textstellen nicht reichen. Dabei geht deutlich mehr Text an das Modell: höhere Kosten, und bei "
      "einem Cloud-Modell mehr Inhalt an den Anbieter. Braucht „Dokumente aus eigenem Ordner durchsuchen“.",
      "Besides searching, the agent may read a document it found in one piece – for summaries and long sections where "
      "passages are not enough. Much more text goes to the model for that: higher costs, and with a cloud model more "
      "content at the provider. Needs \"Search documents in its own folder\".")),
    ("DOCS_UNCHECKED", ("Dokumente aus eigenem Ordner nicht prüfen", "Do not check documents in its own folder"),
     ("An (Vorgabe) = was der Agent in seinem Ordner findet, prüft der Privacy Guard nicht: kein Hinweis, keine lokale "
      "Antwort, auch wenn ein Dokument z. B. eine IBAN oder Namen enthält – Sie haben die Dokumente bewusst dort "
      "abgelegt. Was Nutzer schreiben oder hochladen, wird geprüft wie immer. Aus = auch die Fundstellen aus dem Ordner "
      "werden geprüft; sinnvoll für Ordner mit Personendaten, wenn der Agent ein Cloud-Modell nutzt.",
      "On (default) = the privacy guard does not check what the agent finds in its folder: no notice, no local answer, "
      "even if a document contains e.g. an IBAN or names – you put the documents there on purpose. What users write or "
      "upload is checked as always. Off = the hits from the folder are checked as well; sensible for folders with "
      "personal data when the agent uses a cloud model.")),
    ("TEMPLATES", ("Dateien nach Vorlagen erstellen", "Create files from templates"),
     ("Der Agent schreibt Briefe und Dokumente als Datei nach den Vorlagen im Unterordner _vorlagen seines Ordners (Word, "
      "Excel, PowerPoint). Braucht „Code ausführen und Dateien erstellen“ und „Dokumente je Agent“.",
      "The agent writes letters and documents as files from the templates in the subfolder _vorlagen of its folder (Word, "
      "Excel, PowerPoint). Needs \"Run code and create files\" and \"documents per agent\".")),
    ("CODE", ("Code ausführen und Dateien erstellen", "Run code and create files"),
     ("Der Agent kann Python ausführen: rechnen, Daten auswerten, Diagramme zeichnen und Dateien erzeugen (Word, Excel, "
      "PDF). Jeder Lauf ist abgeschottet und hat kein Netzwerk. Braucht den Code-Interpreter (Einstellungen); ohne diesen "
      "Haken kann der Agent keine Dateien erstellen.",
      "The agent can run Python: calculate, analyse data, draw charts and create files (Word, Excel, PDF). Every run is "
      "isolated and has no network. Needs the code interpreter (Settings); without this tick the agent cannot create "
      "files.")),
    ("CONFIDENTIAL", ("Nur lokales Modell (vertraulich)", "Local model only (confidential)"),
     ("Alle Antworten kommen vom lokalen Modell auf dem eigenen Server, nichts geht an einen Cloud-Anbieter – das oben "
      "gewählte Modell gilt dann nicht. Braucht den Privacy Guard mit lokalem Modell. Die Websuche sendet weiterhin "
      "Suchbegriffe ins Internet.",
      "All answers come from the local model on your own server, nothing goes to a cloud provider – the model chosen above "
      "does not apply then. Needs the privacy guard with a local model. The web search still sends search terms to the "
      "internet.")),
    ("GUARD_EXEMPT", ("Privacy Guard für Sondergruppe aus", "Privacy guard off for the special group"),
     ("Für Mitglieder der Sondergruppe (Seite „Gruppen“) gehen die Chats dieses Agenten ungeprüft an sein Modell – "
      "gedacht für Daten, die der Guard sonst zurückhalten würde, etwa Logs mit IP-Adressen. Für alle anderen wird der "
      "Agent geprüft wie jeder andere. Nicht zusammen mit „Nur lokales Modell“.",
      "For members of the special group (page \"Groups\") the chats of this agent go to its model unchecked – "
      "meant for data the guard would otherwise hold back, such as logs with IP addresses. For everyone else the agent "
      "is checked like any other. Not together with \"Local model only\".")),
    ("DEFAULT", ("Standard-Agent im neuen Chat", "Default agent in a new chat"),
     ("Dieser Agent ist in einem neuen Chat schon ausgewählt. Nur ein Agent kann das sein; sieht ein Nutzer ihn nicht, "
      "bekommt er den ersten seiner Liste.",
      "This agent is already selected in a new chat. Only one agent can be; a user who does not see it gets the first of "
      "their list.")),
    ("ENABLED", ("Aktiv", "Active"),
     ("Aus = der Agent bleibt gespeichert, erscheint aber bei niemandem. Wer ihn sieht, wenn er aktiv ist, legen die "
      "Gruppen fest (Seite „Gruppen“).",
      "Off = the agent stays stored but appears for nobody. Who sees it when it is active is set by the groups (page "
      "\"Groups\").")),
]
def flag_hint(key, hint, settings):
    """The explanation under a switch – for the two searches it depends on whether this server keeps documents per
    agent (DOCS_ENABLED): then Onyx also holds every agent's folder, and a search across all of Onyx is not offered."""
    per_agent = settings.get("DOCS_ENABLED") == "true"
    if key == "INTRANET" and per_agent:
        return tr("So erscheint dieser Agent nicht in KIRA: Auf diesem Server sucht jeder Agent nur in seinem eigenen "
                  "Dokumentenordner. Haken Sie den nächsten Schalter an und legen Sie die Intranet-Unterlagen in den Ordner "
                  "des Agenten – oder entfernen Sie diesen Haken.",
                  "Like this the agent does not appear in KIRA: on this server every agent searches its own document "
                  "folder only. Tick the next switch and put the intranet documents into the folder of the agent – or "
                  "remove this tick.")
    if key == "DOCS" and not per_agent:
        return tr(*hint) + " " + tr("Wirkt erst, wenn in den Einstellungen „Dokumente je Agent“ eingeschaltet ist.",
                                    "Only takes effect once \"documents per agent\" is switched on in the settings.")
    return tr(*hint)


def flag_hidden(key, env, settings):
    """A switch that has no effect on this server is not shown (its value stays in the agent file): with documents
    per agent the search across all of Onyx. Kept visible where it alone would keep the agent out of KIRA – an agent
    with that search and no folder of its own."""
    if key == "DOCS_UNCHECKED":                 # only means something with the privacy guard
        return settings.get("PRIVACY_GUARD") != "true"
    return (key == "INTRANET" and settings.get("DOCS_ENABLED") == "true"
            and not (env.get("INTRANET") == "true" and env.get("DOCS") != "true"))


FLAG_WHEN = {"DOCS_READ": "DOCS", "DOCS_UNCHECKED": "DOCS"}      # switches that only show while another one is ticked
FLAG_DEFAULT_ON = {"DOCS_UNCHECKED"}        # switches that count as on while the agent file does not say otherwise


AGENT_ORDER = ["NAME", "TITLE", "DESCRIPTION", "TITLE_EN", "DESCRIPTION_EN", "MODEL", "ICON", "TEMPERATURE", "DEFAULT",
               "WEB_SEARCH", "FILE_SEARCH", "INTRANET", "IMAGES", "DOCS", "DOCS_READ", "DOCS_UNCHECKED", "TEMPLATES", "CONFIDENTIAL", "GUARD_EXEMPT",
               "CODE", "AGENT_ID", "ENABLED"]
MODEL_LISTS = [("ANTHROPIC_MODELS", ("Modelle von Anthropic", "Models of Anthropic")), ("OPENAI_MODELS", ("Modelle von OpenAI", "Models of OpenAI"))]
MODEL_PAIRS = [("DEFAULT_FALLBACKS", ("Standard-Fallbacks (Modell=Ersatz bei Ausfall)", "Default fallbacks (model=replacement on failure)")),
               ("MODEL_PRICES", ("Preise je Million Token (Modell=Eingabe/Ausgabe in USD)", "Prices per million tokens (model=input/output in USD)"))]
MAPPING = [("MODEL_REPLACEMENTS", ("Ersatzmodelle für fehlende Anbieter (Modell=Ersatz)", "Replacement models for missing providers (model=replacement)")),
           ("MODEL_FALLBACKS", ("Eigene Fallbacks (Modell=Ersatz, „none“ = keiner)", "Own fallbacks (model=replacement, \"none\" = none)"))]


class FormError(Exception):
    """The form has a mistake the admin can fix – shown above the form."""


# ---------------------------------------------------------------- queue
class Queue:
    def __init__(self, pending_dir, data_dir):
        self.pending_dir, self.data_dir = pending_dir, data_dir

    def submit(self, actor, title, ops):
        req = {"id": secrets.token_hex(8), "actor": actor, "title": title, "time": now().isoformat(timespec="seconds"),
               "ops": ops}
        os.makedirs(self.pending_dir, exist_ok=True)
        tmp = os.path.join(self.pending_dir, f".{req['id']}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(req, fh, ensure_ascii=False)
        os.replace(tmp, os.path.join(self.pending_dir, f"{req['id']}.json"))
        return req

    def pending(self):
        out = []
        try:
            names = sorted(os.listdir(self.pending_dir))
        except OSError:
            return out
        for name in names:
            if re.fullmatch(r"[0-9a-f]{16}\.json", name):
                try:
                    with open(os.path.join(self.pending_dir, name), encoding="utf-8") as fh:
                        req = json.load(fh)
                    out.append({"id": req["id"], "actor": req["actor"], "title": req["title"], "time": req["time"]})
                except (OSError, ValueError, KeyError):
                    continue
        return out

    def history(self, limit=100):
        rows = []
        try:
            with open(os.path.join(self.data_dir, "changes.jsonl"), encoding="utf-8") as fh:
                for line in fh:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            pass
        return rows[-limit:][::-1]


# ---------------------------------------------------------------- files as text
def quote(value):
    return f'"{value}"'


def agent_env(fields):
    """Text of an agent's .env file from the form fields (fixed order, as the supplied agents)."""
    lines = ["# Agent – edited in the KIRA admin interface (fields: agents/README.md)"]
    for key in AGENT_ORDER:
        value = fields.get(key)
        if value in (None, ""):
            continue
        plain = re.fullmatch(r"[A-Za-z0-9._/:,+-]*", value) and key not in ("TITLE", "DESCRIPTION", "TITLE_EN", "DESCRIPTION_EN")
        lines.append(f"{key}={value if plain else quote(value)}")
    return "\n".join(lines) + "\n"


def parse_groups(text):
    """groups.env → {'admin', 'exempt', 'builder', 'groups': {name: [agents]}, 'model_groups': {name: [models]}}."""
    out = {"admin": "", "exempt": "", "builder": "", "groups": {}, "model_groups": {}}
    for line in (text or "").split("\n"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (x.strip().strip('"') for x in line.split("=", 1))
        items = [x.strip() for x in value.split(",") if x.strip()]
        if key == "ADMIN_GROUP":
            out["admin"] = value
        elif key == "GUARD_EXEMPT_GROUP":
            out["exempt"] = value
        elif key == "BUILDER_GROUP":
            out["builder"] = value
        elif key.lower().startswith("builder."):
            out["model_groups"][key.split(".", 1)[1]] = items
        else:
            out["groups"][key] = items
    return out


def groups_env(g):
    lines = ["# Agents per Keycloak group – edited in the KIRA admin interface (explanations: agents/groups.env.example)",
             f"ADMIN_GROUP={g['admin']}"]
    if g["exempt"]:
        lines.append(f"GUARD_EXEMPT_GROUP={g['exempt']}")
    lines.append("")
    lines += [f"{name}={','.join(agents)}" for name, agents in g["groups"].items()]
    if g["builder"] or g["model_groups"]:
        lines.append("")
        if g["builder"]:
            lines.append(f"BUILDER_GROUP={g['builder']}")
        lines += [f"builder.{name}={','.join(models)}" for name, models in g["model_groups"].items()]
    return "\n".join(lines) + "\n"


def pairs_text(value):
    """'a=b c=d' → one pair per line (for a text area)."""
    return "\n".join((value or "").split())


def pairs_value(text, what, right):
    """Lines 'left=right' → 'left=right left=right'; right: regex for the right side."""
    out = []
    for line in (text or "").replace(",\n", "\n").split():
        left, sep, value = line.partition("=")
        if not sep or not MODEL_RE.match(left if "/" in left else "x/" + left) or not re.fullmatch(right, value):
            raise FormError(tr(f"{what}: „{line}“ hat nicht die Form Modell=Wert.", f"{what}: \"{line}\" is not of the form model=value."))
        out.append(f"{left}={value}")
    return " ".join(out)


# ---------------------------------------------------------------- preview and confirmation
def sign(app, user, payload):
    return hmac.new(app.secret, f"change|{user}|{payload}".encode(), hashlib.sha256).hexdigest()


def current_text(cfg, path):
    """Current content of a file the interface edits, from the configuration the host exported ('' = new file)."""
    if path == "kira/agents/groups.env":
        return cfg.get("groups") or ""
    if path == "kira/env/models.env":
        return "".join(f'{k}="{v}"\n' for k, v in (cfg.get("models_own") or {}).items())
    m = re.fullmatch(r"kira/agents/(.+?)\.(env|md|en\.md)", path)
    if m:
        agent = next((a for a in cfg.get("agents", []) if a["file"] == m.group(1)), None)
        if agent:
            if m.group(2) == "env":
                return agent_env(agent["env"])
            return agent.get("md" if m.group(2) == "md" else "md_en") or ""
    return ""


def diff_html(old, new, name):
    lines = list(difflib.unified_diff(old.split("\n"), new.split("\n"), lineterm="", n=2))[2:]
    if not lines:
        return f'<p class="muted">{e(tr("unverändert", "unchanged"))}</p>'
    out = []
    for line in lines[:400]:
        cls = "add" if line.startswith("+") else "del" if line.startswith("-") else "hunk" if line.startswith("@@") else ""
        out.append(f'<span class="{cls}">{e(line) or " "}</span>')
    return f'<pre class="diff" aria-label="{e(name)}">' + "".join(out) + "</pre>"


def confirm_page(ctx, active, title, ops, back):
    """Shows what would change and asks for confirmation; the operations travel signed in the form."""
    cfg = ctx.app.status.config()
    parts, changed = [], False
    for op in ops:
        if op["op"] == "write":
            old = current_text(cfg, op["path"])
            changed = changed or old != op["text"]
            head = tr("neu", "new") if not old else tr("geändert", "changed")
            parts.append(f'<h3><code>{e(op["path"])}</code> <span class="muted">{e(head)}</span></h3>' + diff_html(old, op["text"], op["path"]))
        elif op["op"] == "delete":
            changed = True
            parts.append(f'<h3><code>{e(op["path"])}</code> <span class="muted">{e(tr("wird gelöscht", "is deleted"))}</span></h3>')
        elif op["op"] == "setenv":
            for key, value in op["values"].items():
                old = (cfg.get("mapping") or {}).get(key, "")
                changed = changed or old != value
                parts.append(f'<h3><code>setup.env: {e(key)}</code></h3>' + diff_html(pairs_text(old), pairs_text(value), key))
        elif op["op"] == "settings":
            current = cfg.get("settings") or {}
            for key, value in op["values"].items():
                changed = True
                parts.append(f'<h3><code>setup.env: {e(key)}</code></h3>' + diff_html(current.get(key, ""), value, key))
        elif op["op"] == "secret":
            changed = True
            label = cfgschema.load()["secret_ids"][op["id"]]["label"][lang()]
            parts.append(f'<h3>{e(label)} <span class="muted">{e(tr("wird neu gesetzt (Wert nicht angezeigt)", "is set anew (value not shown)"))}</span></h3>')
        elif op["op"] == "revert":
            changed = True
            parts.append(f'<p>{e(tr("Die Dateien dieser Änderung werden auf den Stand davor zurückgesetzt.", "The files of this change are put back to the state before it."))}</p>')
        elif op["op"] == "image":
            changed = True
            size = len(op["data"]) * 3 // 4 // 1024 + 1
            parts.append(f'<h3><code>{e(op["path"])}</code> <span class="muted">{e(tr(f"hochgeladenes Symbol, etwa {size} KB", f"uploaded icon, about {size} KB"))}</span></h3>')
        elif op["op"] == "icon":
            changed = True
            parts.append(f'<h3><code>kira/agents/{e(op["file"])}.svg</code> <span class="muted">{e(tr("Symbol wird beim Anwenden aus dem Titel erzeugt", "icon is created from the title when the change is applied"))}</span></h3>'
                         f'<p>{e(tr("Gibt das Modell kein brauchbares Symbol zurück, wird die ganze Änderung abgelehnt und nichts geändert.", "If the model returns no usable icon, the whole change is refused and nothing is changed."))}</p>')
        elif op["op"] == "budget":
            old = next((b.get("limit") for b in (cfg.get("access") or {}).get("budgets", []) if b.get("id") == op["id"]), None)
            changed = True
            parts.append(f'<h3>{e(budget_label(cfg, op["id"]))}</h3>'
                         + diff_html("" if old is None else f"{old:g} USD", f'{float(op["limit"]):g} USD', op["id"]))
        elif op["op"] == "service" and op["action"] == "add":
            changed = True
            day, month = op["day"], op["month"]
            parts.append(
                f'<h3>{e(tr("Neuer externer Dienst", "New external service"))}: {e(op["name"])}</h3>'
                f'<p>{e(tr(f"Budget {day} USD je Tag und {month} USD je Monat, höchstens 60 Anfragen je Minute.", f"Budget {day} USD per day and {month} USD per month, at most 60 requests per minute."))}</p>'
                + (f'<div class="note"><p>{e(tr(f"Der Dienst nutzt den Schlüssel, den Sie eingetragen haben (endet auf …{op["key"][-4:]}). Gültig ist er für diesen Dienst erst, wenn die Änderung angewendet ist. Gehört er schon einem anderen Dienst, lehnt der Server die Änderung ab.", f"The service uses the key you entered (ends in …{op["key"][-4:]}). It only becomes valid for this service once the change is applied. If it already belongs to another service, the server refuses the change."))}</p></div>'
                   if op.get("own") else
                f'<div class="note note-warning"><label for="newkey"><strong>{e(tr("Schlüssel dieses Dienstes – jetzt kopieren", "Key of this service – copy it now"))}</strong></label>'
                f'<input id="newkey" class="key" readonly value="{e(op["key"])}">'
                f'<p class="hint">{e(tr("Er wird nach dem Anwenden nicht wieder angezeigt. Auf dem Server steht er in /opt/bifrost/env/bifrost.env. Gültig ist er erst, wenn die Änderung angewendet ist.", "It is not shown again after the change is applied. On the server it is in /opt/bifrost/env/bifrost.env. It only becomes valid once the change is applied."))}</p></div>'))
        elif op["op"] == "service":
            changed = True
            parts.append(f'<h3>{e(tr("Externer Dienst wird entfernt", "External service is removed"))}: {e(op["name"])}</h3>'
                         f'<p>{e(tr("Sein Schlüssel wird ab dann abgelehnt; Budgets und Grenze entfallen.", "Its key is refused from then on; budgets and limit are dropped."))}</p>')
    if not changed:
        ctx.notes.append(("warning", tr("Es hat sich nichts geändert.", "Nothing has changed.")))
        return ui.page(ctx, active, title, f'<p><a href="{e(back)}">{e(tr("Zurück", "Back"))}</a></p>', periods=False)
    payload = base64.b64encode(json.dumps({"title": title, "ops": ops}, ensure_ascii=False).encode()).decode()
    form = (f'<form class="form" method="post" action="/changes/submit">{ctx.csrf_field()}'
            f'<input type="hidden" name="payload" value="{payload}"><input type="hidden" name="sig" value="{sign(ctx.app, ctx.user, payload)}">'
            f'<button>{e(tr("Änderung anwenden", "Apply change"))}</button> '
            f'<a href="{e(back)}">{e(tr("Abbrechen", "Cancel"))}</a></form>')
    body = ui.section(tr("Das ändert sich", "This changes"), "".join(parts) + form,
                      tr("Der Server prüft die Änderung und wendet sie innerhalb etwa einer Minute an. Dabei startet KIRA "
                         "(LibreChat) kurz neu, laufende Antworten brechen ab. Lehnt die Prüfung die Änderung ab, bleibt "
                         "alles, wie es war.",
                         "The server checks the change and applies it within about a minute. KIRA (LibreChat) restarts "
                         "briefly, running answers are cut off. If the check refuses the change, everything stays as it was."))
    return ui.page(ctx, active, title, body, periods=False)


def submit(ctx, form):
    """POST /changes/submit – the confirmed request goes into the queue."""
    payload, sig = form.get("payload", ""), form.get("sig", "")
    if not hmac.compare_digest(sig, sign(ctx.app, ctx.user, payload)):
        return None
    data = json.loads(base64.b64decode(payload))
    req = ctx.app.queue.submit(ctx.user, data["title"], data["ops"])
    files = [op.get("path") or ("setup.env: " + ", ".join(op.get("values", {})) if op["op"] in ("setenv", "settings")
                                else "secret " + op.get("id", "") if op["op"] == "secret"
                                else "icon " + op.get("file", "") if op["op"] == "icon"
                                else "budget " + op.get("id", "") if op["op"] == "budget"
                                else f'service {op.get("action", "")} {op.get("name", "")}' if op["op"] == "service"      # never the key
                                else "revert " + op.get("id", ""))
             for op in data["ops"]]
    ctx.app.audit.append(ctx.user, "change", id=req["id"], title=data["title"], files=", ".join(files))
    return ("redirect", "/changes")


# ---------------------------------------------------------------- pages
def need_config(ctx):
    cfg = ctx.get(ctx.app.status.config, {}, tr("Konfiguration", "Configuration"))
    if not cfg.get("agents"):
        ctx.notes.append(("warning", tr("Der Server hat die Konfiguration noch nicht gemeldet (scripts/admin-collect.sh).",
                                        "The server has not reported the configuration yet (scripts/admin-collect.sh).")))
    return cfg


def read_only_note(ctx):
    if ctx.role != "admin":
        ctx.notes.append(("warning", tr("Als Prüfer können Sie hier nichts ändern.", "As an auditor you cannot change anything here.")))


def all_models(cfg):
    models = set(cfg.get("allowed_models") or [])
    merged = dict(cfg.get("models") or {}, **(cfg.get("models_own") or {}))
    models |= {"anthropic/" + m for m in merged.get("ANTHROPIC_MODELS", "").split()}
    models |= {"openai/" + m for m in merged.get("OPENAI_MODELS", "").split()}
    return sorted(m for m in models if "embedding" not in m and "image" not in m and "transcribe" not in m and "tts" not in m)


def page_agents(ctx):
    cfg = need_config(ctx)
    read_only_note(ctx)
    groups = parse_groups(cfg.get("groups") or cfg.get("groups_template"))
    rows = []
    for a in cfg.get("agents", []):
        env = a["env"]
        name = env.get("NAME", "")
        on = [tr(*label) for key, label, _ in FLAGS if env.get(key) == "true" and key not in ("ENABLED", "DEFAULT", "DOCS_UNCHECKED")
              and not flag_hidden(key, env, cfg.get("settings") or {})]
        seen = [g for g, agents in groups["groups"].items() if name in agents]
        hidden = env.get("ENABLED") == "false"
        title = e(env.get("TITLE") or name)
        if ctx.role == "admin":
            title = f'<a href="/agents/edit?f={e(a["file"])}">{title}</a>'
        if env.get("ICON") in (cfg.get("icon_files") or {}):
            title = f'<img class="agent-icon" src="/agent-icon/{e(env["ICON"])}" alt="" width="28" height="28"> ' + title
        # title, name, model and each group stay on one line; the abilities take the rest of the width
        rows.append([f'<span class="nowrap">{title}</span>'
                     + (f'<br><span class="muted">{e(tr("Standard-Agent", "default agent"))}</span>' if env.get("DEFAULT") == "true" else ""),
                     f'<code class="nowrap">{e(name)}</code>', f'<span class="nowrap">{e(env.get("MODEL", ""))}</span>',
                     e(", ".join(on) or "–"), "<br>".join(f'<span class="nowrap">{e(g)}</span>' for g in seen) or "–",
                     ui.pill("off", tr("inaktiv", "inactive")) if hidden else ui.pill("good", tr("aktiv", "active"))])
    new = f'<p class="export"><a href="/agents/edit">{e(tr("Neuen Agenten anlegen", "Create a new agent"))}</a></p>' if ctx.role == "admin" else ""
    body = ui.section(tr("Agenten", "Agents"),
                      ui.table([tr("Titel", "Title"), tr("Name", "Name"), tr("Modell", "Model"), tr("Fähigkeiten", "Abilities"),
                                tr("Gruppen", "Groups"), tr("Status", "State")], rows) + new,
                      tr("Die Reihenfolge in KIRA folgt der Zahl am Anfang des Dateinamens. Wer welchen Agenten sieht, steht unter Gruppen.",
                         "The order in KIRA follows the number at the start of the file name. Who sees which agent is under Groups."))
    return ui.page(ctx, "agents", tr("Agenten", "Agents"), body, periods=False)


def _field(label, name, value, hint="", attrs=""):
    hint_html = f'<p class="hint">{e(hint)}</p>' if hint else ""
    return f'<label for="{name}">{e(label)}</label>{hint_html}<input id="{name}" name="{name}" value="{e(value)}" {attrs}>'


def agent_form(ctx, cfg, agent, values=None):
    env = dict(values if values is not None else (agent["env"] if agent else {"ENABLED": "true", "WEB_SEARCH": "true", "FILE_SEARCH": "true"}))
    new = agent is None
    used = [int(a["file"][:2]) for a in cfg.get("agents", [])]
    number = env.pop("_number", None) or (agent["file"][:2] if agent else f"{min(99, (max(used or [0]) // 5 + 1) * 5):02d}")
    md = env.pop("_md", None)
    md = md if md is not None else ((agent or {}).get("md") or "")
    md_en = env.pop("_md_en", None)
    md_en = md_en if md_en is not None else ((agent or {}).get("md_en") or "")
    models = all_models(cfg)
    if env.get("MODEL") and env["MODEL"] not in models:
        models.append(env["MODEL"])
    if env.get("IMAGES") == "true" and not env.get("MODEL"):
        models.insert(0, "")                 # the image agent: its model is the stored agent's (README, image agent)
    model_opts = "".join(f'<option value="{e(m)}"{" selected" if m == env.get("MODEL", "") else ""}>'
                         f'{e(m or tr("(Modell des Bild-Agenten)", "(model of the image agent)"))}</option>' for m in models)
    icons = [""] + list(cfg.get("icons") or [])
    icon_opts = "".join(f'<option value="{e(i)}"{" selected" if i == env.get("ICON", "") else ""}>{e(i or tr("(kein Symbol)", "(no icon)"))}</option>' for i in icons)
    current_icon = (f'<p><img class="agent-icon large" src="/agent-icon/{e(env["ICON"])}" alt="{e(tr("Aktuelles Symbol", "Current icon"))}" width="56" height="56"></p>'
                    if env.get("ICON") in (cfg.get("icon_files") or {}) else "")
    icon_model = (cfg.get("settings") or {}).get("ICON_MODEL") or dict(cfg.get("models") or {}, **(cfg.get("models_own") or {})).get("ICON_MODEL_DEFAULT", "")
    icon_hint = tr(f"Beim Anwenden zeichnet das Modell {icon_model or '?'} ein Symbol im Stil der mitgelieferten: farbige Kachel, weißes Piktogramm. "
                   "Das Ergebnis sehen Sie danach hier und in der Liste; gefällt es nicht, erzeugen Sie es erneut oder nehmen die Änderung zurück. "
                   "Kostet eine kurze Anfrage. Modell ändern: Einstellungen → Funktionen.",
                   f"When the change is applied, the model {icon_model or '?'} draws an icon in the style of the supplied ones: coloured tile, white "
                   "pictogram. You see the result here and in the list afterwards; if you do not like it, create it again or revert the change. "
                   "Costs one short request. To change the model: Settings → Functions.")
    settings = cfg.get("settings") or {}
    # a hidden switch keeps its value: it applies again when the server changes (flag_hidden)
    flags = "".join(f'<input type="hidden" name="{key}" value="{e(env.get(key, "true" if key in FLAG_DEFAULT_ON else ""))}">'
                    if flag_hidden(key, env, settings) else
                    f'<div class="flag{" field-off" if key in FLAG_WHEN and env.get(FLAG_WHEN[key]) != "true" else ""}"'
                    f'{" data-when=" + chr(34) + FLAG_WHEN[key] + chr(34) if key in FLAG_WHEN else ""}>'
                    f'<label class="radio"><input type="checkbox" name="{key}" value="true" aria-describedby="h_{key}"'
                    f'{" checked" if env.get(key, "true" if key in FLAG_DEFAULT_ON else "") == "true" else ""}> {e(tr(*label))}</label>'
                    f'<p class="hint" id="h_{key}">{e(flag_hint(key, hint, settings))}</p></div>' for key, label, hint in FLAGS)
    ident = (_field(tr("Reihenfolge (00–99)", "Order (00–99)"), "_number", number, attrs='inputmode="numeric" pattern="[0-9]{2}" required size="3"')
             + _field(tr("Technischer Name", "Technical name"), "NAME", env.get("NAME", ""),
                      tr("Nur a–z, 0–9 und Bindestrich. Lässt sich später nicht ändern – Gruppen und Dokumentenordner hängen daran.",
                         "Only a–z, 0–9 and hyphen. Cannot be changed later – groups and document folders depend on it."),
                      'required pattern="[a-z0-9][a-z0-9-]{0,40}"')) if new else \
        f'<input type="hidden" name="_file" value="{e(agent["file"])}"><p><code>{e(agent["file"])}</code> · {e(tr("Name", "name"))} <code>{e(env.get("NAME", ""))}</code></p>'
    body = f"""<form class="form form-wide" method="post" action="/agents/save">{ctx.csrf_field()}
{ident}
{_field(tr("Titel", "Title"), "TITLE", env.get("TITLE", ""), attrs='required maxlength="80"')}
{_field(tr("Beschreibung (Untertitel in der Auswahl)", "Description (subtitle in the selection)"), "DESCRIPTION", env.get("DESCRIPTION", ""), attrs='maxlength="300"')}
<label for="MODEL">{e(tr("Modell", "Model"))}</label><select id="MODEL" name="MODEL">{model_opts}</select>
{_field(tr("Temperatur (leer = Vorgabe des Modells)", "Temperature (empty = the model's default)"), "TEMPERATURE", env.get("TEMPERATURE", ""),
        tr("0 bis 1 für Claude, 0 bis 2 für OpenAI: niedrig = sachlich, hoch = kreativ.", "0 to 1 for Claude, 0 to 2 for OpenAI: low = factual, high = creative."),
        'inputmode="decimal" size="5"')}
<fieldset class="icon-choice"><legend>{e(tr("Symbol", "Icon"))}</legend>
{current_icon}
<label for="ICON">{e(tr("Vorhandenes Symbol", "Existing icon"))}</label><select id="ICON" name="ICON">{icon_opts}</select>
<label for="icon_file">{e(tr("Oder ein Bild hochladen", "Or upload an image"))}</label>
<p class="hint">{e(tr("PNG, JPEG oder WebP, quadratisch, höchstens 256 KB. Es ersetzt die Auswahl oben.", "PNG, JPEG or WebP, square, at most 256 KB. It replaces the choice above."))}</p>
<input type="file" id="icon_file" accept="image/png,image/jpeg,image/webp" data-icon-upload>
<input type="hidden" name="_icon_data" id="_icon_data"><input type="hidden" name="_icon_type" id="_icon_type">
<p class="hint" id="icon_note" role="status"></p>
<label class="radio"><input type="checkbox" name="_icon_generate" value="true"> {e(tr("Oder: Symbol aus dem Titel erzeugen (KI)", "Or: create the icon from the title (AI)"))}</label>
<p class="hint">{e(icon_hint)}</p></fieldset>
<fieldset><legend>{e(tr("Fähigkeiten und Status", "Abilities and state"))}</legend>{flags}</fieldset>
<label for="_md">{e(tr("Anweisung (Systemprompt)", "Instruction (system prompt)"))}</label>
<textarea id="_md" name="_md" rows="16" required>{e(md)}</textarea>
<details><summary>{e(tr("Englische Fassung (nur mit KIRA_LANGUAGE=en)", "English version (only with KIRA_LANGUAGE=en)"))}</summary>
{_field(tr("Titel (englisch)", "Title (English)"), "TITLE_EN", env.get("TITLE_EN", ""), attrs='maxlength="80"')}
{_field(tr("Beschreibung (englisch)", "Description (English)"), "DESCRIPTION_EN", env.get("DESCRIPTION_EN", ""), attrs='maxlength="300"')}
<label for="_md_en">{e(tr("Anweisung (englisch)", "Instruction (English)"))}</label><textarea id="_md_en" name="_md_en" rows="8">{e(md_en)}</textarea></details>
<input type="hidden" name="IMAGES" value="{e(env.get("IMAGES", ""))}"><input type="hidden" name="AGENT_ID" value="{e(env.get("AGENT_ID", ""))}">
<button>{e(tr("Änderungen ansehen", "Review changes"))}</button></form>"""
    delete = ""
    if not new:
        delete = ui.section(tr("Agent löschen", "Delete agent"),
                            f'<form class="form" method="post" action="/agents/delete">{ctx.csrf_field()}<input type="hidden" name="_file" value="{e(agent["file"])}">'
                            f'<button class="danger">{e(tr("Löschen vorbereiten", "Prepare deletion"))}</button></form>',
                            tr("Zum Ausblenden genügt es, „Aktiv“ abzuwählen. Agenten aus dem Paket kommen mit dem nächsten Paket-Update zurück.",
                               "To hide an agent, unticking \"Visible\" is enough. Agents of the package come back with the next package update."))
    title = tr("Neuer Agent", "New agent") if new else tr("Agent bearbeiten", "Edit agent")
    return ui.page(ctx, "agents", title, ui.section(title, body) + delete, periods=False)


def page_agent_edit(ctx):
    cfg = need_config(ctx)
    if ctx.role != "admin":
        return ("redirect", "/agents")
    stem = ctx.query.get("f", [""])[0]
    agent = next((a for a in cfg.get("agents", []) if a["file"] == stem), None)
    if stem and not agent:
        return None
    return agent_form(ctx, cfg, agent)


def save_agent(ctx, form):
    cfg = ctx.app.status.config()
    stem = form.get("_file", "")
    agent = next((a for a in cfg.get("agents", []) if a["file"] == stem), None)
    env = dict(agent["env"]) if agent else {}
    for key in ("TITLE", "DESCRIPTION", "TITLE_EN", "DESCRIPTION_EN", "MODEL", "ICON", "TEMPERATURE", "IMAGES", "AGENT_ID"):
        env[key] = " ".join(form.get(key, "").split())
    for key, _, _ in FLAGS:                    # an unticked switch the file never had is left out (a file without changes
        if form.get(key) == "true":         # stays without differences)
            if key not in FLAG_DEFAULT_ON or key in env or agent is None:
                env[key] = "true"
        elif key in env or agent is None or key in FLAG_DEFAULT_ON:
            env[key] = "false"            # (a switch that is on by default is written when it is switched off)
    md, md_en = form.get("_md", "").replace("\r\n", "\n").strip() + "\n", form.get("_md_en", "").replace("\r\n", "\n").strip()
    try:
        if agent is None:
            number, name = form.get("_number", ""), form.get("NAME", "").strip()
            if not re.fullmatch(r"\d{2}", number) or not NAME_RE.match(name):
                raise FormError(tr("Reihenfolge: zwei Ziffern; Name: nur a–z, 0–9 und Bindestrich.", "Order: two digits; name: only a–z, 0–9 and hyphen."))
            if any(a["env"].get("NAME") == name for a in cfg.get("agents", [])):
                raise FormError(tr(f"Den Namen {name} gibt es schon.", f"The name {name} already exists."))
            stem, env["NAME"] = f"{number}-{name}", name
            if any(a["file"] == stem for a in cfg.get("agents", [])):
                raise FormError(tr(f"Die Datei {stem} gibt es schon.", f"The file {stem} already exists."))
        if not env["TITLE"] or not all(TEXT_RE.match(env[k]) for k in ("TITLE", "DESCRIPTION", "TITLE_EN", "DESCRIPTION_EN")):
            raise FormError(tr('Titel und Beschreibung: bitte ohne Anführungszeichen ("), $, ` und \\ – der Titel darf nicht leer sein.',
                               'Title and description: please without quotes ("), $, ` and \\ – the title must not be empty.'))
        if not MODEL_RE.match(env["MODEL"]) and not (env.get("IMAGES") == "true" and not env["MODEL"]):
            raise FormError(tr("Bitte ein Modell wählen.", "Please choose a model."))
        if env["TEMPERATURE"] and not re.fullmatch(r"[0-2](\.\d{1,2})?", env["TEMPERATURE"].replace(",", ".")):
            raise FormError(tr("Temperatur: eine Zahl von 0 bis 2, z. B. 0.3.", "Temperature: a number from 0 to 2, e.g. 0.3."))
        env["TEMPERATURE"] = env["TEMPERATURE"].replace(",", ".")
        if env["ICON"] and env["ICON"] not in (cfg.get("icons") or []):
            raise FormError(tr("Dieses Symbol gibt es nicht.", "This icon does not exist."))
        upload, kind = form.get("_icon_data", ""), form.get("_icon_type", "")
        if upload:
            ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(kind)
            try:
                raw = base64.b64decode(upload, validate=True)
            except ValueError:
                raw = b""
            magic = {"png": raw[:8] == b"\x89PNG\r\n\x1a\n", "jpg": raw[:3] == b"\xff\xd8\xff", "webp": raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"}
            if not ext or not raw or len(raw) > 256 * 1024 or not magic[ext]:
                raise FormError(tr("Das hochgeladene Bild muss ein PNG, JPEG oder WebP mit höchstens 256 KB sein.",
                                   "The uploaded image must be a PNG, JPEG or WebP of at most 256 KB."))
        if upload and form.get("_icon_generate") == "true":
            raise FormError(tr("Bitte entweder ein Bild hochladen oder das Symbol erzeugen lassen.", "Please either upload an image or have the icon created."))
        if len(md.strip()) < 20:
            raise FormError(tr("Die Anweisung fehlt (mindestens 20 Zeichen).", "The instruction is missing (at least 20 characters)."))
        if env.get("DOCS_READ") == "true" and env.get("DOCS") != "true":
            env["DOCS_READ"] = "false"          # its switch is hidden without the folder: it goes with it
        if env.get("CONFIDENTIAL") == "true" and env.get("GUARD_EXEMPT") == "true":
            raise FormError(tr("„Nur lokales Modell (vertraulich)“ und „Privacy Guard für Sondergruppe aus“ schließen sich aus.",
                               "\"Local model only (confidential)\" and \"Privacy guard off for the special group\" exclude each other."))
    except FormError as err:
        ctx.notes.append(("critical", str(err)))
        values = dict(env, _md=md, _md_en=md_en, _number=form.get("_number", ""))
        return agent_form(ctx, cfg, agent, values)
    base = f"kira/agents/{stem}"
    extra = []
    if upload:
        env["ICON"] = f"{stem}.{ext}"
        extra.append({"op": "image", "path": f"{base}.{ext}", "data": upload})
    elif form.get("_icon_generate") == "true":
        env["ICON"] = f"{stem}.svg"
        extra.append({"op": "icon", "file": stem, "title": env["TITLE"], "description": env["DESCRIPTION"]})
    ops = [{"op": "write", "path": base + ".env", "text": agent_env(env)}, {"op": "write", "path": base + ".md", "text": md}] + extra
    if md_en:
        ops.append({"op": "write", "path": base + ".en.md", "text": md_en + "\n"})
    elif agent and agent.get("md_en"):
        ops.append({"op": "delete", "path": base + ".en.md"})
    title = tr(f"Agent {env.get('NAME')} angelegt", f"Agent {env.get('NAME')} created") if agent is None \
        else tr(f"Agent {env.get('NAME')} geändert", f"Agent {env.get('NAME')} changed")
    return confirm_page(ctx, "agents", title, ops, f"/agents/edit?f={stem}" if agent else "/agents")


def delete_agent(ctx, form):
    cfg = ctx.app.status.config()
    agent = next((a for a in cfg.get("agents", []) if a["file"] == form.get("_file", "")), None)
    if not agent:
        return None
    base = f"kira/agents/{agent['file']}"
    ops = [{"op": "delete", "path": base + ".env"}, {"op": "delete", "path": base + ".md"}]
    if agent.get("md_en"):
        ops.append({"op": "delete", "path": base + ".en.md"})
    name = agent["env"].get("NAME", "")
    groups = parse_groups(cfg.get("groups"))
    if cfg.get("groups") and any(name in agents for agents in groups["groups"].values()):
        groups["groups"] = {g: [a for a in agents if a != name] for g, agents in groups["groups"].items()}
        ops.append({"op": "write", "path": "kira/agents/groups.env", "text": groups_env(groups)})
    return confirm_page(ctx, "agents", tr(f"Agent {name} gelöscht", f"Agent {name} deleted"), ops, f"/agents/edit?f={agent['file']}")


def page_groups(ctx, values=None):
    cfg = need_config(ctx)
    read_only_note(ctx)
    g = values or parse_groups(cfg.get("groups") or cfg.get("groups_template"))
    if not cfg.get("groups") and not values:
        ctx.notes.append(("warning", tr("Es gibt noch keine groups.env – gezeigt wird die Vorlage. Wirksam nur mit AGENT_GROUPS=true.",
                                        "There is no groups.env yet – the template is shown. Effective only with AGENT_GROUPS=true.")))
    agents = [(a["env"].get("NAME", ""), a["env"].get("TITLE") or a["env"].get("NAME", "")) for a in cfg.get("agents", [])]
    head = "".join(f'<th scope="col" class="check">{e(title)}</th>' for _, title in agents)
    rows = []
    names = list(g["groups"]) + ["", ""]
    for i, group in enumerate(names):
        cells = "".join(f'<td class="check"><input type="checkbox" name="a{i}" value="{e(name)}" aria-label="{e(title)}"'
                        f'{" checked" if name in g["groups"].get(group, []) else ""}></td>' for name, title in agents)
        rows.append(f'<tr><th scope="row"><input name="g{i}" value="{e(group)}" size="26" aria-label="{e(tr("Keycloak-Gruppe", "Keycloak group"))}"'
                    f' placeholder="{e(tr("neue Gruppe", "new group"))}"></th>{cells}</tr>')
    matrix = (f'<div class="table-wrap"><table class="matrix"><thead><tr><th scope="col">{e(tr("Keycloak-Gruppe", "Keycloak group"))}</th>{head}</tr></thead>'
              f'<tbody>{"".join(rows)}</tbody></table></div><input type="hidden" name="rows" value="{len(names)}">')
    model_groups = "\n".join(f"{name}={','.join(models)}" for name, models in g["model_groups"].items())
    disabled = "" if ctx.role == "admin" else " disabled"
    unchecked = [a["env"].get("TITLE") or a["env"].get("NAME", "") for a in cfg.get("agents", []) if a["env"].get("GUARD_EXEMPT") == "true"]
    which = (tr("Zurzeit: ", "At present: ") + ", ".join(unchecked) + ".") if unchecked \
        else tr("Zurzeit ist das bei keinem Agenten eingeschaltet.", "At present no agent has it switched on.")
    exempt_help = tr(
        "Ein Schalter, keine Agentenliste: Für Mitglieder dieser Keycloak-Gruppe laufen die Agenten ohne Prüfung, bei denen unter "
        "„Agenten“ der Schalter „Privacy Guard für Sondergruppe aus“ an ist. " + which + " Welche Agenten jemand sieht, bestimmen "
        "weiterhin seine anderen Gruppen in der Tabelle oben – ein solcher Agent wird dort wie jeder andere angehakt und für alle "
        "geprüft, die nicht in dieser Gruppe sind. Das gilt auch für Admins: ohne Prüfung nur als Mitglied. Die Gruppe braucht keine "
        "Zeile in der Tabelle; wer nur in ihr ist, kann sich nicht anmelden. Wirkt bis zu fünf Minuten nach der Änderung in Keycloak "
        "(bis dahin sehen Mitglieder die Agenten, die alle Gruppen gemeinsam haben, sonst nur den Hinweis „Agenten werden eingerichtet“) "
        "und braucht das Keycloak-Dienstkonto (env/keycloak-sync.env). Beim ersten Einschalten bekommen diese Agenten ein eigenes "
        "Budget in Höhe der Budgets von KIRA – ändern unter „Zugänge und Budgets“.",
        "A switch, not a list of agents: for members of this Keycloak group the agents run unchecked that have the switch \"Privacy "
        "guard off for the special group\" on under \"Agents\". " + which + " Which agents somebody sees is still decided by their "
        "other groups in the table above – such an agent is ticked there like any other and is checked for everyone who is not in "
        "this group. That applies to admins as well: unchecked only as members. The group needs no row in the table; whoever is "
        "only in it cannot log in. Takes effect up to five minutes after the change in Keycloak (until then members see the "
        "agents all groups share, otherwise only the note \"Agents are being set up\") and needs the Keycloak service "
        "account (env/keycloak-sync.env). When it is switched on for the first time, these agents get a budget of their own as "
        "high as the budgets of KIRA – change it under \"Access and budgets\".")
    body = f"""<form class="form form-wide" method="post" action="/groups/save">{ctx.csrf_field()}
{ui.section(tr("Wer sieht welchen Agenten", "Who sees which agent"), matrix,
            tr("Eine Zeile je Keycloak-Gruppe; eine Zeile mit leerem Namen wird entfernt. Wer in mehreren Gruppen ist, sieht die "
               "Agenten aller seiner Gruppen – bis zu fünf Minuten nach der Anmeldung oder der Änderung in Keycloak, bis dahin die "
               "einer Gruppe (braucht das Keycloak-Dienstkonto, env/keycloak-sync.env; ohne es bleibt es bei einer Gruppe). Admins "
               "sehen alle Agenten.",
               "One row per Keycloak group; a row with an empty name is removed. A user in several groups sees the agents of all "
               "their groups – up to five minutes after the login or the change in Keycloak, until then those of one group (needs "
               "the Keycloak service account, env/keycloak-sync.env; without it one group stays). Admins see all agents."))}
{ui.section(tr("Besondere Gruppen", "Special groups"),
            _field(tr("Gruppe der Admins", "Group of the admins"), "admin", g["admin"], attrs="required")
            + _field(tr("Sondergruppe: ohne Prüfung durch den Privacy Guard (leer = niemand)", "Special group: without the check by the privacy guard (empty = nobody)"), "exempt", g["exempt"],
                     exempt_help))}
{ui.section(tr("Eigene Agenten (Modellsteuerung)", "Own agents (model control)"),
            _field(tr("Gruppe, die eigene Agenten bauen darf (leer = niemand)", "Group that may build own agents (empty = nobody)"), "builder", g["builder"])
            + f'<label for="model_groups">{e(tr("Modellgruppen: Gruppe=Modell,Modell", "Model groups: group=model,model"))}</label>'
            + f'<p class="hint">{e(tr("Eine Zeile je Keycloak-Gruppe. Mitglieder dürfen in eigenen Agenten diese Modelle nutzen; mehrere Gruppen addieren sich.", "One line per Keycloak group. Members may use these models in own agents; several groups add up."))}</p>'
            + f'<textarea id="model_groups" name="model_groups" rows="5" spellcheck="false">{e(model_groups)}</textarea>')}
<button{disabled}>{e(tr("Änderungen ansehen", "Review changes"))}</button></form>"""
    return ui.page(ctx, "groups", tr("Gruppen", "Groups"), body, periods=False)


def save_groups(ctx, form):
    cfg = ctx.app.status.config()
    known = {a["env"].get("NAME", "") for a in cfg.get("agents", [])}
    g = {"admin": form.get("admin", "").strip(), "exempt": form.get("exempt", "").strip(), "builder": form.get("builder", "").strip(),
         "groups": {}, "model_groups": {}}
    try:
        for i in range(min(200, int(form.get("rows", "0") or 0))):
            name = form.get(f"g{i}", "").strip()
            if not name:
                continue
            if not GROUP_RE.match(name) or name in g["groups"]:
                raise FormError(tr(f"Gruppenname „{name}“: nur Buchstaben, Ziffern, . _ - und jede Gruppe nur einmal.",
                                   f"Group name \"{name}\": only letters, digits, . _ - and each group only once."))
            g["groups"][name] = [a for a in form.get_all(f"a{i}") if a in known]
            if not g["groups"][name]:
                raise FormError(tr(f"Die Gruppe {name} hat keinen Agenten.", f"The group {name} has no agent."))
        for key in ("admin", "exempt", "builder"):
            if g[key] and not GROUP_RE.match(g[key]):
                raise FormError(tr("Gruppennamen: nur Buchstaben, Ziffern, . _ -", "Group names: only letters, digits, . _ -"))
        if not g["admin"] or not g["groups"]:
            raise FormError(tr("Es braucht die Gruppe der Admins und mindestens eine Gruppe mit Agenten.",
                               "The group of the admins and at least one group with agents are needed."))
        # what librechat-config.py refuses on the server, said here already and in plain words
        if g["exempt"] and g["exempt"].lower() == g["admin"].lower():
            raise FormError(tr("Die Sondergruppe darf nicht die Gruppe der Admins sein. Admins, die Agenten ohne Prüfung "
                               "nutzen sollen, kommen in Keycloak in beide Gruppen.",
                               "The special group must not be the group of the admins. Admins who are to use agents "
                               "without the check join both groups in Keycloak."))
        for line in form.get("model_groups", "").replace("\r", "").split("\n"):
            if not line.strip():
                continue
            name, sep, models = (x.strip() for x in line.partition("="))
            items = [m.strip() for m in models.split(",") if m.strip()]
            if not sep or not GROUP_RE.match(name) or not items or not all(MODEL_RE.match(m) for m in items):
                raise FormError(tr(f"Modellgruppe „{line.strip()}“: Form Gruppe=anbieter/modell,anbieter/modell.",
                                   f"Model group \"{line.strip()}\": form group=provider/model,provider/model."))
            g["model_groups"][name] = items
        # own agents need both: who may build (the group) and with which models (at least one model group)
        if g["builder"] and not g["model_groups"]:
            raise FormError(tr(f"Die Gruppe {g['builder']} darf eigene Agenten bauen, aber es ist keine Modellgruppe eingetragen – "
                               "niemand bekäme ein Modell. Tragen Sie unter „Modellgruppen“ mindestens eine Zeile ein, z. B. "
                               "kira-model-default=anthropic/claude-haiku-5-5, oder leeren Sie das Feld der Gruppe, wenn "
                               "niemand eigene Agenten bauen soll.",
                               f"The group {g['builder']} may build own agents, but no model group is entered – nobody would get "
                               "a model. Enter at least one line under \"Model groups\", e.g. "
                               "kira-model-default=anthropic/claude-haiku-5-5, or empty the field of the group if nobody is to "
                               "build own agents."))
        if g["model_groups"] and not g["builder"]:
            raise FormError(tr("Modellgruppen wirken nur zusammen mit der Gruppe, die eigene Agenten bauen darf – tragen Sie sie "
                               "ein oder leeren Sie die Modellgruppen.",
                               "Model groups only work together with the group that may build own agents – enter it or empty "
                               "the model groups."))
    except FormError as err:
        ctx.notes.append(("critical", str(err)))
        return page_groups(ctx, g)
    ops = [{"op": "write", "path": "kira/agents/groups.env", "text": groups_env(g)}]
    return confirm_page(ctx, "groups", tr("Gruppen geändert", "Groups changed"), ops, "/groups")


def page_models(ctx, values=None):
    cfg = need_config(ctx)
    read_only_note(ctx)
    merged = dict(cfg.get("models") or {}, **(cfg.get("models_own") or {}))
    mapping = cfg.get("mapping") or {}
    v = values or dict({k: "\n".join(merged.get(k, "").split()) for k, _ in MODEL_LISTS},
                       **{k: pairs_text(merged.get(k, "")) for k, _ in MODEL_PAIRS},
                       **{k: pairs_text(mapping.get(k, "")) for k, _ in MAPPING},
                       SMALL_MODEL=merged.get("SMALL_MODEL", ""), AZURE_FALLBACK_OUT=mapping.get("AZURE_FALLBACK_OUT", "true"))

    def area(key, label, rows=5):
        return (f'<label for="{key}">{e(tr(*label))}</label>'
                f'<textarea id="{key}" name="{key}" rows="{rows}" spellcheck="false">{e(v.get(key, ""))}</textarea>')
    models = all_models(cfg)
    if v.get("SMALL_MODEL") and v["SMALL_MODEL"] not in models:
        models.append(v["SMALL_MODEL"])
    small = "".join(f'<option{" selected" if m == v.get("SMALL_MODEL") else ""}>{e(m)}</option>' for m in models)
    used = {}
    for a in cfg.get("agents", []):
        used.setdefault(a["env"].get("MODEL", ""), []).append(a["env"].get("TITLE") or a["env"].get("NAME", ""))
    usage = ui.table([tr("Modell", "Model"), tr("Agenten", "Agents")], [[e(m), e(", ".join(t))] for m, t in sorted(used.items())], cls="plain")
    disabled = "" if ctx.role == "admin" else " disabled"
    body = f"""<form class="form form-wide" method="post" action="/models/save">{ctx.csrf_field()}
{ui.section(tr("Modelle der Anbieter", "Models of the providers"),
            "".join(area(k, label, 5) for k, label in MODEL_LISTS)
            + f'<label for="SMALL_MODEL">{e(tr("Kleines Modell für Titel, Zusammenfassungen und den Bild-Agenten", "Small model for titles, summaries and the image agent"))}</label>'
            + f'<select id="SMALL_MODEL" name="SMALL_MODEL">{small}</select>',
            tr("Ein Modell je Zeile, ohne Anbieter. Neue Namen gibt der Server für KIRA frei; entfernte bleiben in Bifrost freigegeben, "
               "bis sie dort gelöscht werden.",
               "One model per line, without provider. The server allows new names for KIRA; removed ones stay allowed in Bifrost until "
               "they are deleted there."))}
{ui.section(tr("Modellmapping", "Model mapping"),
            "".join(area(k, label, 4) for k, label in MAPPING + MODEL_PAIRS[:1])
            + f'<label class="radio"><input type="checkbox" name="AZURE_FALLBACK_OUT" value="true"{" checked" if v.get("AZURE_FALLBACK_OUT") != "false" else ""}> '
            + e(tr("Azure-Modelle dürfen auf OpenAI oder Claude ausweichen (sonst bleiben die Daten in der Azure-Region)",
                   "Azure models may fall back to OpenAI or Claude (otherwise the data stays in the Azure region)")) + "</label>",
            tr("Ein Paar je Zeile, Modelle mit Anbieter (anthropic/…, openai/…, azure/…). Ersatzmodelle leiten ein Modell dauerhaft um; "
               "Fallbacks greifen nur, wenn der Anbieter ausfällt.",
               "One pair per line, models with provider (anthropic/…, openai/…, azure/…). Replacement models redirect a model "
               "permanently; fallbacks only apply when the provider fails."))}
{ui.section(tr("Preise", "Prices"), area(*MODEL_PAIRS[1], 7),
            tr("Nur für die Verbrauchsangaben von LibreChat und die Kontextgrenze eigener Agenten – Kosten und Budgets zählt Bifrost.",
               "Only for LibreChat's usage records and the context limit of own agents – Bifrost counts costs and budgets."))}
<button{disabled}>{e(tr("Änderungen ansehen", "Review changes"))}</button></form>
{ui.section(tr("Modell je Agent", "Model per agent"), usage, tr("Das Modell eines Agenten ändern Sie unter Agenten.", "Change an agent's model under Agents."))}"""
    return ui.page(ctx, "models", tr("Modelle", "Models"), body, periods=False)


def save_models(ctx, form):
    cfg = ctx.app.status.config()
    v = {k: form.get(k, "").replace("\r", "") for k in [k for k, _ in MODEL_LISTS + MODEL_PAIRS + MAPPING] + ["SMALL_MODEL"]}
    v["AZURE_FALLBACK_OUT"] = "true" if form.get("AZURE_FALLBACK_OUT") == "true" else "false"
    try:
        own = {}
        for key, label in MODEL_LISTS:
            names = v[key].split()
            if not names or not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", n) for n in names):
                raise FormError(tr(f"{tr(*label)}: ein Modellname je Zeile, ohne Anbieter.", f"{tr(*label)}: one model name per line, without provider."))
            own[key] = " ".join(names)
        if not MODEL_RE.match(v["SMALL_MODEL"]):
            raise FormError(tr("Bitte ein kleines Modell wählen.", "Please choose a small model."))
        own["SMALL_MODEL"] = v["SMALL_MODEL"]
        own["DEFAULT_FALLBACKS"] = pairs_value(v["DEFAULT_FALLBACKS"], tr(*MODEL_PAIRS[0][1]), r"[a-z]+/[A-Za-z0-9][A-Za-z0-9._-]*")
        own["MODEL_PRICES"] = pairs_value(v["MODEL_PRICES"], tr(*MODEL_PAIRS[1][1]), r"\d+(\.\d+)?/\d+(\.\d+)?")
        mapping = {"MODEL_REPLACEMENTS": pairs_value(v["MODEL_REPLACEMENTS"], tr(*MAPPING[0][1]), r"[a-z]+/[A-Za-z0-9][A-Za-z0-9._-]*"),
                   "MODEL_FALLBACKS": pairs_value(v["MODEL_FALLBACKS"], tr(*MAPPING[1][1]), r"(none|[a-z]+/[A-Za-z0-9][A-Za-z0-9._-]*(,[a-z]+/[A-Za-z0-9][A-Za-z0-9._-]*)*)"),
                   "AZURE_FALLBACK_OUT": v["AZURE_FALLBACK_OUT"]}
    except FormError as err:
        ctx.notes.append(("critical", str(err)))
        return page_models(ctx, v)
    defaults = cfg.get("models") or {}
    kept = {k: val for k, val in (cfg.get("models_own") or {}).items() if k not in own}      # keys this page does not edit
    differing = dict(kept, **{k: val for k, val in own.items() if val != defaults.get(k, "")})
    ops = []
    text = "".join(f'{k}="{val}"\n' for k, val in differing.items())
    if text != current_text(cfg, "kira/env/models.env"):
        ops.append({"op": "write", "path": "kira/env/models.env",
                    "text": "# Own model names – edited in the KIRA admin interface (defaults and explanations: kira/models.env)\n" + text}
                   if differing else {"op": "delete", "path": "kira/env/models.env"})
    old = cfg.get("mapping") or {}
    changed = {k: val for k, val in mapping.items() if val != old.get(k, "true" if k == "AZURE_FALLBACK_OUT" else "")}
    if changed:
        ops.append({"op": "setenv", "values": changed})
    if not ops:
        ctx.notes.append(("warning", tr("Es hat sich nichts geändert.", "Nothing has changed.")))
        return page_models(ctx, v)
    return confirm_page(ctx, "models", tr("Modelle geändert", "Models changed"), ops, "/models")


def page_settings(ctx, values=None, sec_id=None):
    cfg = need_config(ctx)
    read_only_note(ctx)
    schema = cfgschema.load()
    sec_id = sec_id or ctx.query.get("s", [schema["sections"][0]["id"]])[0]
    section = next((s for s in schema["sections"] if s["id"] == sec_id), schema["sections"][0])
    current = dict(cfg.get("settings") or {})
    shown = dict(current, **(values or {}))
    locked = () if cfg.get("protected_editable") else [f["key"] for f in section["fields"] if f.get("protected")]
    tabs = "".join(f'<a href="/settings?s={e(s["id"])}"{ui.CURRENT if s["id"] == section["id"] else ""}>{e(s["title"][lang()])}</a>'
                   for s in schema["sections"])
    disabled = "" if ctx.role == "admin" else " disabled"
    fields = cfgschema.render(schema, section, shown, lang(), locked=locked, given=cfg.get("secrets_set") or (),
                             examples=dict(cfg.get("models") or {}, **(cfg.get("models_own") or {})))
    form = (f'<form class="form form-wide settings" method="post" action="/settings/save">{ctx.csrf_field()}'
            f'<input type="hidden" name="_section" value="{e(section["id"])}">{fields}'
            f'<button{disabled}>{e(tr("Änderungen ansehen", "Review changes"))}</button></form>')
    hint = tr("Weitere Felder erscheinen, sobald ihr Schalter an ist. Leer heißt: die Vorgabe.",
              "More fields appear once their switch is on. Empty means: the default.")
    if locked:
        hint += " " + tr("Geschützte Einstellungen (erlaubte IPs, LAN-Sperre, Privacy Guard, Protokollierung) ändert nur der Server – "
                         "oder die Oberfläche, wenn dort ADMIN_EDIT_PROTECTED=true in env/setup.env steht.",
                         "Protected settings (allowed IPs, LAN block, privacy guard, logging) are changed on the server only – or "
                         "here, once ADMIN_EDIT_PROTECTED=true is set in env/setup.env there.")
    body = f'<nav class="tabs" aria-label="{e(tr("Abschnitte", "Sections"))}">{tabs}</nav>' + ui.section(section["title"][lang()], form, hint)
    return ui.page(ctx, "settings", tr("Einstellungen", "Settings"), body, periods=False)


def save_settings(ctx, form):
    cfg = ctx.app.status.config()
    schema = cfgschema.load()
    section = next((s for s in schema["sections"] if s["id"] == form.get("_section")), None)
    if not section:
        return None
    current = dict(cfg.get("settings") or {})
    locked = () if cfg.get("protected_editable") else [f["key"] for f in section["fields"] if f.get("protected")]
    values, secrets, errors = cfgschema.read_form(schema, section, form, current, lang(), locked=locked)
    if errors:
        for err in errors:
            ctx.notes.append(("critical", err))
        return page_settings(ctx, values, section["id"])
    changed = {k: v for k, v in values.items() if v != current.get(k, "false" if schema["fields"][k]["type"] == "bool" else "")}
    ops = ([{"op": "settings", "values": changed}] if changed else []) + [{"op": "secret", "id": k, "value": v} for k, v in secrets.items()]
    if not ops:
        ctx.notes.append(("warning", tr("Es hat sich nichts geändert.", "Nothing has changed.")))
        return page_settings(ctx, values, section["id"])
    title = tr(f"Einstellungen geändert: {section['title']['de']}", f"Settings changed: {section['title']['en']}")
    return confirm_page(ctx, "settings", title, ops, f"/settings?s={section['id']}")


# ---------------------------------------------------------------- access and budgets
WINDOWS = {"5h": ("je 5 Stunden", "per 5 hours"), "1d": ("je Tag", "per day"), "1w": ("je Woche", "per week"), "1M": ("je Monat", "per month")}
KEY_NAMES = {"vk-librechat": ("KIRA – alle Nutzer zusammen", "KIRA – all users together"),
             "vk-librechat-exempt": ("KIRA – Agenten ohne Prüfung durch den Privacy Guard", "KIRA – agents not checked by the privacy guard"),
             "vk-onyx": ("Onyx – Intranet-Suche", "Onyx – intranet search"), "vk-guard": ("Privacy Guard – Prüfungen im Testbetrieb", "Privacy guard – checks in test mode"),
             "vk-docs": ("Dokumente – Bildmodell für Scans", "Documents – image model for scans")}
SERVICE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
SERVICE_KEY_RE = re.compile(r"sk-bf-[A-Za-z0-9_-]{16,128}")      # as KEY in scripts/external-service.py
MONEY_RE = re.compile(r"^[0-9]{1,6}([.,][0-9]{1,2})?$")


def key_label(key):
    if key.get("id") in KEY_NAMES:
        return tr(*KEY_NAMES[key["id"]])
    return (tr("Externer Dienst: ", "External service: ") if key.get("external") else "") + (key.get("name") or key.get("id", ""))


def budget_label(cfg, budget_id):
    acc = cfg.get("access") or {}
    b = next((b for b in acc.get("budgets", []) if b.get("id") == budget_id), None)
    if not b:
        return budget_id
    key = next((k for k in acc.get("keys", []) if k.get("id") == b.get("key")), {"id": b.get("key", "")})
    return f'{key_label(key)} – {tr("Budget", "budget")} {tr(*WINDOWS.get(b.get("reset"), (b.get("reset", ""),) * 2))}'


def money(text):
    """'12,5' or '12.5' → '12.5'; FormError if it is no amount above 0."""
    text = text.strip()
    if not MONEY_RE.match(text) or float(text.replace(",", ".")) <= 0:
        raise FormError(tr("Ein Budget ist ein Betrag in USD über 0, z. B. 5 oder 7,5.", "A budget is an amount in USD above 0, e.g. 5 or 7.5."))
    return text.replace(",", ".")


def page_access(ctx, values=None, error=None):
    cfg = need_config(ctx)
    read_only_note(ctx)
    if error:
        ctx.notes.append(("critical", error))
    acc = cfg.get("access") or {}
    keys, budgets = acc.get("keys", []), acc.get("budgets", [])
    if cfg.get("agents") and not keys:
        ctx.notes.append(("warning", tr("Der Server hat Schlüssel und Budgets noch nicht gemeldet – nach dem nächsten Lauf von "
                                        "scripts/admin-collect.sh (alle zwei Minuten) erscheinen sie hier.",
                                        "The server has not reported keys and budgets yet – they appear here after the next run of "
                                        "scripts/admin-collect.sh (every two minutes).")))
    used = {b["id"]: b for b in ctx.get(ctx.app.bifrost.budgets, [], "Bifrost")}
    values = values or {}
    disabled = "" if ctx.role == "admin" else " disabled"
    rows = []
    for key in keys:
        own = [b for b in budgets if b.get("key") == key.get("id")]
        for i, b in enumerate(own):
            now = used.get(b["id"])
            shown = values.get("b_" + b["id"], f'{b["limit"]:g}'.replace(".", "," if lang() == "de" else ".") if isinstance(b.get("limit"), (int, float)) else "")
            name = f'<strong>{e(key_label(key))}</strong>' if i == 0 else ""
            rows.append([name, e(tr(*WINDOWS.get(b.get("reset"), (b.get("reset", ""),) * 2))),
                         f'<input class="amount" name="b_{e(b["id"])}" value="{e(shown)}" inputmode="decimal" autocomplete="off" '
                         f'aria-label="{e(budget_label(cfg, b["id"]))}"{disabled}> USD',
                         e(fmt_usd(now["used"])) if now else "–"])
        if not own:
            rows.append([f'<strong>{e(key_label(key))}</strong>', "–", e(tr("kein Budget", "no budget")), "–"])
    table = ui.table([tr("Zugang", "Access"), tr("Zeitfenster", "Window"), tr("Obergrenze", "Upper limit"), tr("Verbraucht", "Used")], rows,
                     numeric=(3,), empty=tr("Noch keine Budgets gemeldet.", "No budgets reported yet."), cls="plain")
    body = ui.section(
        tr("Budgets", "Budgets"),
        f'<form class="form form-wide" method="post" action="/access/save">{ctx.csrf_field()}{table}'
        f'<button{disabled}>{e(tr("Änderungen ansehen", "Review changes"))}</button></form>',
        tr("In USD je Zeitfenster. Ist ein Budget aufgebraucht, lehnt Bifrost weitere Anfragen dieses Zugangs ab, bis das Zeitfenster neu "
           "beginnt. „Verbraucht“ ist der Stand im laufenden Zeitfenster.",
           "In USD per time window. Once a budget is used up, Bifrost refuses further requests of this access until the window starts "
           "anew. \"Used\" is the state in the current window."))
    settings = cfg.get("settings") or {}
    domain, ips = settings.get("LLM_API_DOMAIN", ""), settings.get("LLM_API_ALLOWED_IPS", "")
    where = (tr(f"Externe Dienste rufen https://{domain}/v1 mit ihrem Schlüssel auf – nur von diesen Adressen: {ips or '–'}. ",
                f"External services call https://{domain}/v1 with their key – only from these addresses: {ips or '–'}. ") if domain else
             tr("Es gibt noch keine Domain für die LLM-API – ohne sie ist kein Schlüssel von außen nutzbar. Einstellungen → KI-Anbieter und Bifrost. ",
                "There is no domain for the LLM API yet – without it no key can be used from outside. Settings → AI providers and Bifrost. "))
    ext = []
    for key in keys:
        if not key.get("external"):
            continue
        remove = (f'<form method="post" action="/access/remove">{ctx.csrf_field()}<input type="hidden" name="name" value="{e(key["name"])}">'
                  f'<button class="quiet-button"{disabled}>{e(tr("Entfernen", "Remove"))}</button></form>')
        ext.append([f'<strong>{e(key["name"])}</strong>', e(", ".join(key.get("models") or []) or "–"), remove])
    services = ui.table([tr("Dienst", "Service"), tr("Erlaubte Modelle", "Allowed models"), ""], ext, cls="plain",
                        empty=tr("Noch kein externer Dienst.", "No external service yet."))
    add = (f'<form class="form" method="post" action="/access/add">{ctx.csrf_field()}<h3>{e(tr("Neuen Dienst anlegen", "Add a new service"))}</h3>'
           + _field(tr("Name", "Name"), "name", values.get("name", ""),
                    tr("Kleinbuchstaben, Ziffern und Bindestriche, z. B. automation oder crm. Der Name erscheint in der Kostenauswertung.",
                       "Lower-case letters, digits and hyphens, e.g. automation or crm. The name appears in the cost analysis."),
                    'required maxlength="31" autocomplete="off"' + disabled)
           + _field(tr("Budget je Tag (USD)", "Budget per day (USD)"), "day", values.get("day", ""), "", 'required inputmode="decimal" autocomplete="off"' + disabled)
           + _field(tr("Budget je Monat (USD)", "Budget per month (USD)"), "month", values.get("month", ""), "", 'required inputmode="decimal" autocomplete="off"' + disabled)
           # never filled in again after an error: a key does not travel back into a page
           + _field(tr("Vorhandener Schlüssel (optional)", "Existing key (optional)"), "key", "",
                    tr("Leer lassen: Es wird ein neuer Schlüssel erzeugt und einmal angezeigt. Nur wenn ein Dienst seinen bisherigen Schlüssel "
                       "behalten soll, hier eintragen – Form sk-bf-…, danach mindestens 16 Buchstaben, Ziffern, - oder _. Jeder Dienst braucht "
                       "einen eigenen; ein Schlüssel, der schon einem anderen Dienst gehört, wird beim Anwenden abgelehnt.",
                       "Leave empty: a new key is created and shown once. Enter one only if a service is to keep the key it has – form "
                       "sk-bf-…, then at least 16 letters, digits, - or _. Every service needs its own; a key that already belongs to "
                       "another service is refused when the change is applied."),
                    'type="password" maxlength="134" autocomplete="off" spellcheck="false"' + disabled)
           + f'<button{disabled}>{e(tr("Weiter", "Continue"))}</button></form>')
    body += ui.section(
        tr("Externe Dienste", "External services"), services + add,
        where + tr("Jeder Dienst bekommt einen eigenen Schlüssel, ein Budget je Tag und Monat und höchstens 60 Anfragen je Minute. Der "
                   "Schlüssel wird beim Anlegen einmal gezeigt – oder Sie tragen einen vorhandenen ein; die Budgets eines Dienstes ändern Sie oben. Welche Modelle externe Dienste "
                   "nutzen dürfen, steht unter Modelle (EXTERNAL_MODELS).",
                   "Every service gets a key of its own, a budget per day and month and at most 60 requests per minute. The key is shown "
                   "once when the service is added – or you enter an existing one; change the budgets of a service above. Which models external services may use is "
                   "set under Models (EXTERNAL_MODELS)."))
    return ui.page(ctx, "access", tr("Zugänge und Budgets", "Access and budgets"), body, periods=False)


def save_budgets(ctx, form):
    cfg = ctx.app.status.config()
    ops, values = [], {k: v for k, v in form.items() if k.startswith("b_")}
    try:
        for b in (cfg.get("access") or {}).get("budgets", []):
            raw = form.get("b_" + b["id"])
            if raw is None:
                continue
            new = money(raw)
            if not isinstance(b.get("limit"), (int, float)) or float(new) != float(b["limit"]):
                ops.append({"op": "budget", "id": b["id"], "limit": new})
    except FormError as err:
        return page_access(ctx, values, str(err))
    return confirm_page(ctx, "access", tr("Budgets geändert", "Budgets changed"), ops, "/access")


def add_service(ctx, form):
    cfg = ctx.app.status.config()
    name = form.get("name", "").strip().lower().replace(" ", "-").replace("_", "-")
    values = {"name": name, "day": form.get("day", ""), "month": form.get("month", "")}
    try:
        if not SERVICE_RE.match(name):
            raise FormError(tr("Der Name darf nur Kleinbuchstaben, Ziffern und Bindestriche enthalten (höchstens 31 Zeichen).",
                               "The name may only contain lower-case letters, digits and hyphens (at most 31 characters)."))
        taken = {k.get("name") for k in (cfg.get("access") or {}).get("keys", [])} | {"librechat", "librechat-exempt", "onyx", "guard", "docs"}
        if name in taken:
            raise FormError(tr(f"Den Namen {name} gibt es schon.", f"The name {name} is already taken."))
        day, month = money(values["day"]), money(values["month"])
        if float(month) < float(day):
            raise FormError(tr("Das Budget je Monat ist kleiner als das je Tag.", "The budget per month is smaller than the one per day."))
        own = form.get("key", "").strip()
        if own and not SERVICE_KEY_RE.fullmatch(own):
            raise FormError(tr("Der Schlüssel muss mit sk-bf- beginnen, danach 16 bis 128 Buchstaben, Ziffern, - oder _. Bitte erneut eintragen.",
                               "The key must start with sk-bf-, followed by 16 to 128 letters, digits, - or _. Please enter it again."))
    except FormError as err:
        return page_access(ctx, values, str(err))
    ops = [{"op": "service", "action": "add", "name": name, "day": day, "month": month, "key": own or "sk-bf-" + secrets.token_hex(24)}]
    if own:
        ops[0]["own"] = True                                                 # the confirmation does not show a key the admin typed
    return confirm_page(ctx, "access", tr(f"Externer Dienst {name} angelegt", f"External service {name} added"), ops, "/access")


def remove_service(ctx, form):
    cfg = ctx.app.status.config()
    name = form.get("name", "")
    if not any(k.get("external") and k.get("name") == name for k in (cfg.get("access") or {}).get("keys", [])):
        return page_access(ctx, error=tr("Diesen externen Dienst gibt es nicht.", "There is no such external service."))
    return confirm_page(ctx, "access", tr(f"Externer Dienst {name} entfernt", f"External service {name} removed"),
                        [{"op": "service", "action": "remove", "name": name}], "/access")


STATUS = {"ok": ("good", ("angewendet", "applied")), "failed": ("critical", ("abgelehnt – alles wie zuvor", "refused – everything as before")),
          "rejected": ("critical", ("nicht zulässig", "not permitted"))}


def page_changes(ctx):
    queue = ctx.app.queue
    pending = queue.pending()
    body = ""
    if pending:
        rows = [[e(fmt_dt(parse_ts(p["time"]), seconds=True)), e(p["actor"]), e(p["title"]), ui.pill("warning", tr("wartet auf den Server", "waiting for the server"))]
                for p in pending]
        body += ui.section(tr("In Arbeit", "In progress"),
                           ui.table([tr("Zeit", "Time"), tr("Wer", "Who"), tr("Änderung", "Change"), tr("Status", "State")], rows, cls="plain"),
                           tr("Der Server sieht jede Minute nach. Diese Seite lädt sich selbst neu.", "The server checks every minute. This page reloads itself."))
    rows = []
    for h in queue.history():
        state, label = STATUS.get(h.get("status"), ("off", (h.get("status") or "?",) * 2))
        log = f'<details><summary>{e(tr("Ausgabe des Servers", "Output of the server"))}</summary><pre class="diff">{e(h.get("log") or "")}</pre></details>' if h.get("log") else ""
        revert = ""
        if ctx.role == "admin" and h.get("status") == "ok" and not pending:
            revert = (f'<form method="post" action="/changes/revert">{ctx.csrf_field()}<input type="hidden" name="id" value="{e(h.get("id"))}">'
                      f'<button class="quiet-button">{e(tr("Zurücknehmen", "Revert"))}</button></form>')
        rows.append([e(fmt_dt(parse_ts(h.get("time")), seconds=True)), e(h.get("actor")),
                     e(h.get("title")) + f'<br><span class="muted">{e(", ".join(h.get("files") or []))}</span>{log}', ui.pill(state, tr(*label)), revert])
    body += ui.section(tr("Verlauf", "History"),
                       ui.table([tr("Zeit", "Time"), tr("Wer", "Who"), tr("Änderung", "Change"), tr("Ergebnis", "Result"), ""], rows,
                                empty=tr("Noch keine Änderungen über die Oberfläche.", "No changes through the interface yet.")),
                       tr("Zurücknehmen stellt die Dateien einer Änderung auf den Stand davor – als neue Änderung, die ebenfalls geprüft wird. "
                          "Der Server bewahrt dafür die letzten 50 Änderungen auf.",
                          "Revert puts the files of a change back to the state before it – as a new change that is checked as well. The "
                          "server keeps the last 50 changes for this."))
    html = ui.page(ctx, "changes", tr("Änderungen", "Changes"), body, periods=False)
    if pending:
        html = html.replace("<head>", '<head><meta http-equiv="refresh" content="15">', 1)
    return html


def revert(ctx, form):
    rid = form.get("id", "")
    entry = next((h for h in ctx.app.queue.history(500) if h.get("id") == rid and h.get("status") == "ok"), None)
    if not entry:
        return None
    title = tr(f"Zurückgenommen: {entry.get('title')}", f"Reverted: {entry.get('title')}")[:290]
    return confirm_page(ctx, "changes", title, [{"op": "revert", "id": rid}], "/changes")
