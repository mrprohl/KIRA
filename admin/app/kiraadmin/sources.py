"""Data sources of the admin interface – all read-only.

Status    files the host writes every few minutes (kira/scripts/admin-collect.sh): containers, disk, backup, switches
          and the decisions of the privacy guard (no content, no user – the plugin logs neither)
Bifrost   the Bifrost database (requests, costs, tokens, virtual keys, budgets) with a read-only account
Chats     the LibreChat database (users, conversations, messages) with a read-only account

The methods return plain lists and dicts; demo.py offers the same methods with invented data (ADMIN_DEMO=true, tests).
"""
import datetime
import json
import os

from .common import TZ, UTC, parse_ts

# e-mail address of the user from the header LibreChat sends (only with SEND_USER_HEADERS=true) – as in usage-report.sh
USER_SQL = ("NULLIF(CASE WHEN l.metadata IS NOT NULL AND l.metadata::text <> '' "
            "THEN l.metadata::jsonb ->> 'x-librechat-user-email' END, '')")


def days_between(start, end):
    """Local days from start to end (inclusive) as 'YYYY-MM-DD'."""
    day, last, out = start.astimezone(TZ).date(), end.astimezone(TZ).date(), []
    while day <= last:
        out.append(day.isoformat())
        day += datetime.timedelta(days=1)
    return out


# ---------------------------------------------------------------- status files of the host
class Status:
    def __init__(self, data_dir):
        self.dir = data_dir

    def current(self):
        """status.json of the host collector; {} if it has not run yet."""
        try:
            with open(os.path.join(self.dir, "status.json"), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def config(self):
        """config.json of the host collector: agents, groups, model names, model mapping; {} if not there yet."""
        try:
            with open(os.path.join(self.dir, "config.json"), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def guard_events(self, start, end):
        """Decisions of the privacy guard in the period, oldest first."""
        out = []
        try:
            with open(os.path.join(self.dir, "guard-events.jsonl"), encoding="utf-8") as fh:
                for line in fh:
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    ts = parse_ts(ev.get("ts"))
                    if ts and start <= ts <= end:
                        ev["ts"] = ts
                        out.append(ev)
        except OSError:
            pass
        return out


# ---------------------------------------------------------------- Bifrost (PostgreSQL)
class Bifrost:
    """Requests and costs from Bifrost's log table. The columns differ between Bifrost versions – what is missing is
    left out (None) instead of failing."""

    def __init__(self, dsn, tz_name):
        self.dsn, self.tz = dsn, tz_name
        self._cols = {}

    def _connect(self):
        import psycopg
        return psycopg.connect(self.dsn, connect_timeout=5, autocommit=True,
                               options="-c default_transaction_read_only=on -c statement_timeout=20000")

    def _query(self, sql, params=()):
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            names = [d.name for d in cur.description]
            return [dict(zip(names, row)) for row in cur.fetchall()]

    def columns(self, table):
        if table not in self._cols:
            rows = self._query("SELECT column_name FROM information_schema.columns "
                               "WHERE table_schema = current_schema() AND table_name = %s", (table,))
            cols = {r["column_name"] for r in rows}
            if not cols:
                return set()                           # not cached: the table may appear after Bifrost's first start
            self._cols[table] = cols
        return self._cols[table]

    def _col(self, name, fallback="NULL::numeric"):
        return f'l."{name}"' if name in self.columns("logs") else fallback

    def _key_sql(self):
        """(select expression, join) for the name of the virtual key."""
        if "governance_virtual_keys" in self._tables() and "virtual_key_id" in self.columns("logs"):
            return ("COALESCE(vk.name, l.virtual_key_id, '')",
                    "LEFT JOIN governance_virtual_keys vk ON vk.id = l.virtual_key_id")
        return (self._col("virtual_key_name", self._col("virtual_key_id", "''")), "")

    def _tables(self):
        if "_tables" not in self._cols:
            rows = self._query("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
            self._cols["_tables"] = {r["table_name"] for r in rows}
        return self._cols["_tables"]

    def available(self):
        try:
            return bool(self.columns("logs"))
        except Exception:                               # noqa: BLE001 – any driver or network error means "not available"
            return False

    def totals(self, start, end):
        row = self._query(
            f"""SELECT count(*) AS requests,
                       count(*) FILTER (WHERE l.status <> 'success') AS errors,
                       COALESCE(sum(l.cost), 0)::float8 AS cost,
                       COALESCE(sum({self._col('prompt_tokens', '0')}), 0)::bigint AS tokens_in,
                       COALESCE(sum({self._col('completion_tokens', '0')}), 0)::bigint AS tokens_out,
                       avg({self._col('latency')})::float8 AS latency
                  FROM logs l WHERE l."timestamp" >= %s AND l."timestamp" < %s""", (start, end))[0]
        return row

    def by_day(self, start, end):
        rows = self._query(
            """SELECT to_char(date_trunc('day', l."timestamp" AT TIME ZONE %s), 'YYYY-MM-DD') AS day,
                      count(*) AS requests, count(*) FILTER (WHERE l.status <> 'success') AS errors,
                      COALESCE(sum(l.cost), 0)::float8 AS cost
                 FROM logs l WHERE l."timestamp" >= %s AND l."timestamp" < %s GROUP BY 1 ORDER BY 1""",
            (self.tz, start, end))
        found = {r["day"]: r for r in rows}
        return [found.get(d, {"day": d, "requests": 0, "errors": 0, "cost": 0.0}) for d in days_between(start, end)]

    def by(self, dim, start, end, limit=50):
        """Requests, cost and tokens per 'model', 'key' or 'person' (e-mail, None without user header)."""
        key, join = self._key_sql()
        expr = {"model": "COALESCE(" + self._col("provider", "''") + " || '/', '') || COALESCE("
                         + self._col("model", "''") + ", '')",
                "key": key, "person": USER_SQL}[dim]
        return self._query(
            f"""SELECT {expr} AS name, count(*) AS requests, COALESCE(sum(l.cost), 0)::float8 AS cost,
                       COALESCE(sum({self._col('total_tokens', '0')}), 0)::bigint AS tokens
                  FROM logs l {join if dim == 'key' else ''}
                 WHERE l."timestamp" >= %s AND l."timestamp" < %s
                 GROUP BY 1 ORDER BY 3 DESC, 2 DESC LIMIT %s""", (start, end, limit))

    def requests(self, start, end, limit=100, offset=0, status=None):
        """Single requests, newest first (no content – only what Bifrost counts)."""
        key, join = self._key_sql()
        where, params = 'l."timestamp" >= %s AND l."timestamp" < %s', [start, end]
        if status == "error":
            where += " AND l.status <> 'success'"
        return self._query(
            f"""SELECT l."timestamp" AS ts, {self._col('provider', "''")} AS provider, {self._col('model', "''")} AS model,
                       {key} AS key, {USER_SQL} AS email, l.status AS status, l.cost::float8 AS cost,
                       {self._col('prompt_tokens')} AS tokens_in, {self._col('completion_tokens')} AS tokens_out,
                       {self._col('latency')}::float8 AS latency
                  FROM logs l {join} WHERE {where}
                 ORDER BY l."timestamp" DESC LIMIT %s OFFSET %s""", (*params, limit, offset))

    def budgets(self):
        """Budgets of the virtual keys with their current use; [] if this Bifrost version stores them differently."""
        try:
            cols = self.columns("governance_budgets")
            if not {"id", "max_limit", "current_usage"} <= cols:
                return []
            reset = "b.reset_duration" if "reset_duration" in cols else "''"
            last = "b.last_reset" if "last_reset" in cols else "NULL"
            return self._query(f"""SELECT b.id AS id, b.max_limit::float8 AS "limit", b.current_usage::float8 AS used,
                                          {reset} AS reset, {last} AS last_reset
                                     FROM governance_budgets b ORDER BY b.id""")
        except Exception:                               # noqa: BLE001 – optional view
            return []


# ---------------------------------------------------------------- LibreChat (MongoDB)
def message_text(msg):
    """Text of a LibreChat message: the field text, or the text parts of content (agents)."""
    text = msg.get("text")
    if isinstance(text, str) and text.strip():
        return text
    parts = []
    for part in msg.get("content") or []:
        if not isinstance(part, dict):
            continue
        value = part.get("text")
        if isinstance(value, dict):
            value = value.get("value")
        if isinstance(value, str) and part.get("type", "text") in ("text", "think", "error"):
            parts.append(value)
    return "\n".join(parts)


class Chats:
    def __init__(self, db, tz_name):
        """db: a pymongo database (LibreChat)."""
        self.db, self.tz = db, tz_name

    @classmethod
    def connect(cls, uri, tz_name):
        import pymongo
        client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=5000, connectTimeoutMS=5000, socketTimeoutMS=20000,
                                     appname="kira-admin", tz_aware=True)
        return cls(client.get_default_database(), tz_name)

    def available(self):
        try:
            self.db.command("ping")
            return True
        except Exception:                               # noqa: BLE001
            return False

    def people(self):
        """{user id: {'email', 'name'}} – LibreChat stores the user id as text in conversations and messages."""
        return {str(u["_id"]): {"email": u.get("email") or "", "name": u.get("name") or u.get("username") or ""}
                for u in self.db.users.find({}, {"email": 1, "name": 1, "username": 1})}

    def totals(self, start, end):
        span = {"$gte": start, "$lt": end}
        return {"users": self.db.users.count_documents({}),
                "active": len(self.db.messages.distinct("user", {"createdAt": span, "isCreatedByUser": True})),
                "conversations": self.db.conversations.count_documents({"updatedAt": span}),
                "messages": self.db.messages.count_documents({"createdAt": span, "isCreatedByUser": True})}

    def by_day(self, start, end):
        """Questions of the users and active users per local day."""
        found = {}
        cursor = self.db.messages.find({"createdAt": {"$gte": start, "$lt": end}, "isCreatedByUser": True},
                                       {"createdAt": 1, "user": 1})
        for m in cursor:
            ts = m.get("createdAt")
            if not ts:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=UTC)
            row = found.setdefault(ts.astimezone(TZ).date().isoformat(), {"messages": 0, "users": set()})
            row["messages"] += 1
            row["users"].add(m.get("user"))
        return [{"day": d, "messages": found.get(d, {}).get("messages", 0), "active": len(found.get(d, {}).get("users", ()))}
                for d in days_between(start, end)]

    @staticmethod
    def agent_of(conv):
        """Name of the agent of a conversation: the model spec (fixed agents), else an own agent or the model."""
        return conv.get("spec") or conv.get("agent_id") or conv.get("model") or conv.get("endpoint") or "?"

    def _message_counts(self, ids):
        counts = {}
        if ids:
            for row in self.db.messages.aggregate([{"$match": {"conversationId": {"$in": ids}}},
                                                   {"$group": {"_id": "$conversationId", "n": {"$sum": 1}}}]):
                counts[row["_id"]] = row["n"]
        return counts

    def by_agent(self, start, end):
        """Conversations, messages and people per agent (conversations changed in the period)."""
        convs = list(self.db.conversations.find({"updatedAt": {"$gte": start, "$lt": end}},
                                                {"conversationId": 1, "spec": 1, "agent_id": 1, "model": 1,
                                                 "endpoint": 1, "user": 1}))
        counts = self._message_counts([c.get("conversationId") for c in convs])
        out = {}
        for c in convs:
            row = out.setdefault(self.agent_of(c), {"conversations": 0, "messages": 0, "users": set()})
            row["conversations"] += 1
            row["messages"] += counts.get(c.get("conversationId"), 0)
            row["users"].add(c.get("user"))
        return sorted(({"name": n, "conversations": r["conversations"], "messages": r["messages"], "people": len(r["users"])}
                       for n, r in out.items()), key=lambda r: (-r["conversations"], r["name"]))

    def conversations(self, start, end, limit=50, offset=0, user=None):
        """Conversations changed in the period, newest first. No titles or content here – see conversation()."""
        query = {"updatedAt": {"$gte": start, "$lt": end}}
        if user:
            query["user"] = user
        convs = list(self.db.conversations.find(query, {"conversationId": 1, "spec": 1, "agent_id": 1, "model": 1,
                                                        "endpoint": 1, "user": 1, "title": 1, "createdAt": 1,
                                                        "updatedAt": 1})
                     .sort("updatedAt", -1).skip(offset).limit(limit))
        counts = self._message_counts([c.get("conversationId") for c in convs])
        return [{"id": c.get("conversationId"), "user": c.get("user"), "agent": self.agent_of(c),
                 "model": c.get("model") or "", "title": c.get("title") or "", "created": c.get("createdAt"),
                 "updated": c.get("updatedAt"), "messages": counts.get(c.get("conversationId"), 0)} for c in convs]

    def count_conversations(self, start, end, user=None):
        query = {"updatedAt": {"$gte": start, "$lt": end}}
        if user:
            query["user"] = user
        return self.db.conversations.count_documents(query)

    def conversation(self, conversation_id):
        """One conversation with its messages (plain text) – only called after an unlock."""
        conv = self.db.conversations.find_one({"conversationId": conversation_id})
        if not conv:
            return None
        msgs = self.db.messages.find({"conversationId": conversation_id}).sort("createdAt", 1).limit(2000)
        return {"id": conversation_id, "user": conv.get("user"), "agent": self.agent_of(conv),
                "model": conv.get("model") or "", "title": conv.get("title") or "", "created": conv.get("createdAt"),
                "updated": conv.get("updatedAt"),
                "messages": [{"ts": m.get("createdAt"), "own": bool(m.get("isCreatedByUser")),
                              "sender": m.get("sender") or "", "model": m.get("model") or "",
                              "text": message_text(m)} for m in msgs]}

    def conversation_owner(self, conversation_id):
        conv = self.db.conversations.find_one({"conversationId": conversation_id}, {"user": 1})
        return conv.get("user") if conv else None

    def by_person(self, start, end):
        """Conversations and questions per user id in the period."""
        out = {}
        for c in self.db.conversations.find({"updatedAt": {"$gte": start, "$lt": end}}, {"user": 1, "updatedAt": 1}):
            row = out.setdefault(c.get("user"), {"conversations": 0, "messages": 0, "last": None})
            row["conversations"] += 1
            if c.get("updatedAt") and (row["last"] is None or c["updatedAt"] > row["last"]):
                row["last"] = c["updatedAt"]
        for r in self.db.messages.aggregate([
                {"$match": {"createdAt": {"$gte": start, "$lt": end}, "isCreatedByUser": True}},
                {"$group": {"_id": "$user", "n": {"$sum": 1}}}]):
            out.setdefault(r["_id"], {"conversations": 0, "messages": 0, "last": None})["messages"] = r["n"]
        return [dict(user=u, **r) for u, r in sorted(out.items(), key=lambda kv: -kv[1]["messages"])]
