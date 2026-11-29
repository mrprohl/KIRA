"""docs-search – MCP server (streamable HTTP, stateless, JSON answers) with two tools: dokumente_suchen (passages that
match a question, from Onyx) and, for agents with DOCS_READ=true, dokument_lesen (the text of one document found that
way, page by page, from the texts docs-sync extracted – for summaries and long sections, where passages are not enough).

LibreChat has one MCP server entry per agent ("Dokumentensuche-<title>" / "Document-search-<title>"), all pointing here; the entry sets fixed headers:
  Authorization: Bearer <DOCS_SEARCH_KEY>     only LibreChat knows it
  X-Kira-Agent:  <agent>                       which document set – from the configuration, not from the model
  X-Kira-Role:   {{LIBRECHAT_USER_ROLE}}       role of the user (group role with agents per group)
  X-Agent-Id:    {{LIBRECHAT_AGENT_ID}}        empty for the fixed KIRA agents, agent_… for own agents (builders)
  X-Kira-User:   {{LIBRECHAT_USER_EMAIL}}      for the log only
A request is answered only if the key matches, the call comes from a fixed agent (no own agent), the agent has
DOCS=true and the user's role may see that agent. The Onyx search then runs on exactly that agent's document set, and
only documents of that agent can be read.
"""
import hmac
import json
import os
import re
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .common import env, load_agents, load_users, role_may_use, setup_logging, tr
from .onyx import Onyx, OnyxError

log = setup_logging("docs-search")
KEY = env("DOCS_SEARCH_KEY", required=True)
ONYX = Onyx(env("ONYX_URL", "http://onyx-api:8080"), env("ONYX_SEARCH_KEY", ""), log)
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_RESULTS = 8
MAX_CHARS = 2500
READ_CHARS = 40000                     # dokument_lesen: text per call (about 10 pages); the answer says where to go on
STATE_DB = os.path.join(env("DATA_DIR", "/data"), "state.db")      # written by docs-sync, mounted read-only here
DOC_RE = re.compile(r"kira-[a-z0-9-]+-[0-9a-f]{24}")
# The privacy guard does not check what dokumente_suchen and dokument_lesen return (quiet_tools in bifrost.json): the
# documents were put into the agent's folder on purpose. An agent with DOCS_UNCHECKED=false gets the same tools under
# these names instead, which the guard checks like every other tool result.
CHECKED_SUFFIX = "_geprueft"
TOOL = {
    "name": "dokumente_suchen",
    "description": tr("Durchsucht die Dokumente dieses Agenten (Ordner auf dem Dateiserver). Nutze das Werkzeug bei "
                      "Fragen zu internen Unterlagen. Gib in der Antwort zu jeder genutzten Fundstelle den Titel als "
                      "Markdown-Link auf das Feld 'link' an. Texte mit dem Hinweis 'Automatisch übertragen' können "
                      "Lesefehler enthalten – weise darauf hin.",
                      "Searches this agent's documents (folder on the file server). Use the tool for questions about "
                      "internal documents. In the answer, give the title of every hit used as a Markdown link to the "
                      "field 'link'. Texts marked 'Transcribed automatically' can contain reading errors – point that "
                      "out."),
    # the parameter name "frage" stays in every language (agents and tool calls use it)
    "inputSchema": {"type": "object", "properties": {
        "frage": {"type": "string", "description": tr("Suchanfrage in eigenen Worten, möglichst konkret",
                                                      "Search query in your own words, as specific as possible")}},
        "required": ["frage"]},
}
READ_TOOL = {
    "name": "dokument_lesen",
    "description": tr("Liest den Text eines Dokuments dieses Agenten am Stück, Seite für Seite. Nutze es, wenn die Suche "
                      "ein Dokument gefunden hat und Fundstellen nicht reichen: für Zusammenfassungen, ganze Abschnitte "
                      "oder wenn eine Fundstelle abgeschnitten ist ('gekuerzt'). Übergib das Feld 'link' der Fundstelle. "
                      "Lange Dokumente kommen in Teilen: Steht in der Antwort 'weiter', rufe das Werkzeug mit diesem Wert "
                      "erneut auf, bis du alles hast, was du brauchst.",
                      "Reads the text of one of this agent's documents in one piece, page by page. Use it when the search "
                      "found a document and passages are not enough: for summaries, whole sections or when a hit is cut "
                      "off ('truncated'). Pass the field 'link' of the hit. Long documents come in parts: if the answer "
                      "has 'weiter', call the tool again with that value until you have everything you need."),
    # the parameter names stay in every language (agents and tool calls use them)
    "inputSchema": {"type": "object", "properties": {
        "dokument": {"type": "string", "description": tr("Feld 'link' einer Fundstelle aus dokumente_suchen",
                                                         "Field 'link' of a hit from dokumente_suchen")},
        "ab_seite": {"type": "integer", "minimum": 1,
                     "description": tr("optional: ab dieser Seite lesen (nur bei Dokumenten mit Seiten, z. B. PDF)",
                                       "optional: start reading at this page (documents with pages only, e.g. PDF)")},
        "weiter": {"type": "integer", "minimum": 0,
                   "description": tr("optional: Wert 'weiter' aus der vorigen Antwort, um weiterzulesen",
                                     "optional: value 'weiter' of the previous answer, to read on")}},
        "required": ["dokument"]},
}
_cfg = {"t": 0.0, "data": None, "users": {}}


def config():
    if time.time() - _cfg["t"] > 30:
        _cfg["data"], _cfg["users"], _cfg["t"] = load_agents(), load_users(), time.time()
    return _cfg["data"]


def rpc_result(rid, result):
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def rpc_error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def tool_text(text, is_error=False):
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def allowed(headers):
    """(agent, user, None) if this call may use the agent's documents, otherwise (agent, user, refusal)."""
    agent = (headers.get("X-Kira-Agent") or "").strip()
    role = headers.get("X-Kira-Role") or ""
    user = headers.get("X-Kira-User") or "?"
    if (headers.get("X-Agent-Id") or "").strip():
        log.warning("refused: own agent %s (user %s, %s)", headers.get("X-Agent-Id"), user, agent)
        return agent, user, tool_text(tr("Die Dokumentensuche steht nur den KIRA-Agenten zur Verfügung.",
                                         "The document search is only available to the KIRA agents."), True)
    if not role_may_use(config(), agent, role, user, _cfg["users"]):
        log.warning("refused: role %r may not use %s (user %s)", role, agent, user)
        return agent, user, tool_text(tr("Für diese Dokumente fehlt die Berechtigung.",
                                         "You are not allowed to use these documents."), True)
    return agent, user, None


def stored_pages(agent, did):
    """(file name, pages as docs-sync extracted them) of a document of this agent; (None, None) if there is no such
    document, (name, None) if its text is not kept (a page could not be read)."""
    db = sqlite3.connect(f"file:{STATE_DB}?mode=ro", uri=True, timeout=5)
    try:
        row = db.execute("SELECT rel, sha FROM files WHERE agent=? AND doc_id=?", (agent, did)).fetchone()
        if not row:
            return None, None
        cached = db.execute("SELECT pages FROM cache WHERE sha=?", (row[1],)).fetchone()
        return os.path.basename(row[0]), json.loads(cached[0]) if cached else None
    finally:
        db.close()


def tools_of(agent):
    """The tools of this agent as {name: (definition, function)} – the names say whether the guard checks the results."""
    a = config()["agents"].get(agent) or {}
    suffix = CHECKED_SUFFIX if a.get("checked") else ""
    out = {TOOL["name"] + suffix: (dict(TOOL, name=TOOL["name"] + suffix), search)}
    if a.get("read"):
        out[READ_TOOL["name"] + suffix] = (dict(READ_TOOL, name=READ_TOOL["name"] + suffix), read)
    return out


def may_read(agent):
    """DOCS_READ=true in the agent file (docs-agents.json: read)."""
    return bool((config()["agents"].get(agent) or {}).get("read"))


def read(headers, args):
    agent, user, refusal = allowed(headers)
    if refusal:
        return refusal
    if not may_read(agent):
        log.warning("refused: %s may not read whole documents (user %s)", agent, user)
        return tool_text(tr("Dieser Agent darf Dokumente nicht am Stück lesen – nutze die Fundstellen der Suche.",
                            "This agent may not read documents in one piece – use the hits of the search."), True)
    found = DOC_RE.search(str(args.get("dokument") or ""))
    if not found:
        return tool_text(tr("Bitte das Feld 'link' einer Fundstelle aus dokumente_suchen angeben.",
                            "Please pass the field 'link' of a hit from dokumente_suchen."), True)
    try:
        name, pages = stored_pages(agent, found.group(0))
    except (sqlite3.Error, ValueError) as err:
        log.error("read %s: %s", agent, err)
        return tool_text(tr("Das Dokument ist im Moment nicht lesbar.", "The document cannot be read at the moment."), True)
    if name is None:                       # also: a document of another agent
        log.warning("read %s by %s: unknown document", agent, user)
        return tool_text(tr("Dieses Dokument gibt es bei diesem Agenten nicht.", "This agent has no such document."), True)
    parts = [((tr("[Seite ", "[Page ") + f"{p['page']}]\n") if p.get("page") else "") + (p.get("text") or "").strip()
             for p in pages or [] if (p.get("text") or "").strip()]
    if not parts:
        return tool_text(tr(f"Der Text von {name} liegt nicht vor (z. B. Scan ohne Bildübertragung, oder eine Seite war "
                            "nicht lesbar). Nutze die Fundstellen der Suche.",
                            f"The text of {name} is not available (e.g. a scan without image transcription, or a page "
                            "could not be read). Use the hits of the search."), True)
    text = "\n\n".join(parts)

    def number(key):
        try:
            return max(0, int(args.get(key) or 0))
        except (TypeError, ValueError):
            return 0
    start = min(number("weiter"), len(text))
    if number("ab_seite") and not number("weiter"):
        at = text.find(tr("[Seite ", "[Page ") + f"{number('ab_seite')}]\n")
        if at < 0:
            return tool_text(tr(f"{name} hat keine Seite {number('ab_seite')} mit Text.",
                                f"{name} has no page {number('ab_seite')} with text."), True)
        start = at
    end = min(len(text), start + READ_CHARS)
    if end < len(text):
        # stop at the end of a paragraph if there is one in the last part
        cut = text.rfind("\n\n", start + READ_CHARS // 2, end)
        end = cut if cut > 0 else end
    paged = [p["page"] for p in pages if p.get("page")]
    out = {tr("titel", "title"): name, "text": text[start:end]}
    if paged:
        out[tr("seiten", "pages")] = max(paged)
    if any(p.get("method") == "vision" for p in pages):
        out[tr("hinweis", "note")] = tr("Automatisch übertragen – Lesefehler möglich.", "Transcribed automatically – reading errors possible.")
    if end < len(text):
        out["weiter"] = end
    log.info("read %s by %s: %s, characters %d-%d of %d", agent, user, found.group(0), start, end, len(text))
    return tool_text(json.dumps(out, ensure_ascii=False))


def search(headers, args):
    agent, user, refusal = allowed(headers)
    if refusal:
        return refusal
    query = (args.get("frage") or "").strip()[:2000]
    if not query:
        return tool_text(tr("Bitte eine Suchanfrage angeben.", "Please give a search query."), True)
    try:
        results = ONYX.search(query, f"kira-{agent}")
    except OnyxError as err:
        log.error("search %s: %s", agent, err)
        return tool_text(tr("Die Dokumentensuche ist gerade nicht erreichbar.", "The document search is currently unavailable."), True)
    keys = tr(("titel", "stand", "inhalt", "ergebnisse", "gekuerzt"), ("title", "updated", "content", "results", "truncated"))
    out = [{keys[0]: r.get("title"), "link": r.get("link"), keys[1]: r.get("updated_at"),
            keys[2]: (r.get("content") or "")[:MAX_CHARS],
            # a passage, not the document (the rest: dokument_lesen, where the agent has it)
            **({keys[4]: True} if len(r.get("content") or "") > MAX_CHARS else {})} for r in results[:MAX_RESULTS]]
    log.info("search %s by %s: %d results", agent, user, len(out))
    if not out:
        return tool_text(tr("Keine passenden Dokumente gefunden.", "No matching documents found."))
    return tool_text(json.dumps({keys[3]: out}, ensure_ascii=False))


def handle(msg, headers):
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return rpc_error(None, -32600, "invalid request")
    rid, method = msg.get("id"), msg.get("method")
    if rid is None:                       # notification (e.g. notifications/initialized)
        return None
    if method == "initialize":
        asked = (msg.get("params") or {}).get("protocolVersion")
        return rpc_result(rid, {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                                "capabilities": {"tools": {"listChanged": False}},
                                "serverInfo": {"name": "kira-docs", "version": "1.0"}})
    if method == "ping":
        return rpc_result(rid, {})
    if method == "tools/list":
        # each agent has its own MCP entry, so the list can differ: dokument_lesen only with DOCS_READ=true, other
        # names with DOCS_UNCHECKED=false
        return rpc_result(rid, {"tools": [t for t, _ in tools_of((headers.get("X-Kira-Agent") or "").strip()).values()]})
    if method == "tools/call":
        params = msg.get("params") or {}
        # only under the names this agent has: a checked agent cannot be called by the unchecked name
        tool = tools_of((headers.get("X-Kira-Agent") or "").strip()).get(params.get("name"), (None, None))[1]
        if not tool:
            return rpc_error(rid, -32602, "unknown tool")
        args = params.get("arguments")
        return rpc_result(rid, tool(headers, args if isinstance(args, dict) else {}))
    return rpc_error(rid, -32601, "method not found")


class Handler(BaseHTTPRequestHandler):
    server_version = "kira-docs"
    sys_version = ""

    def log_message(self, fmt, *args):  # noqa: D102 – access log not needed
        pass

    def _send(self, code, body=None):
        data = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        if body is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            return self._send(200, {"status": "ok"})
        return self._send(405, {"error": "method not allowed"})

    def do_DELETE(self):  # noqa: N802
        return self._send(405, {"error": "method not allowed"})

    def do_POST(self):  # noqa: N802
        if self.path.split("?")[0] != "/mcp":
            return self._send(404, {"error": "not found"})
        auth = self.headers.get("Authorization") or ""
        if not hmac.compare_digest(auth.encode(), f"Bearer {KEY}".encode()):
            return self._send(401, {"error": "unauthorized"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1_000_000:
            return self._send(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(length) or b"null")
        except ValueError:
            return self._send(400, rpc_error(None, -32700, "parse error"))
        if isinstance(body, list):
            answers = [a for a in (handle(m, self.headers) for m in body) if a is not None]
            return self._send(200, answers) if answers else self._send(202)
        answer = handle(body, self.headers)
        return self._send(200, answer) if answer is not None else self._send(202)


def main():
    port = int(env("PORT", "8095"))
    log.info("listening on %s", port)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
