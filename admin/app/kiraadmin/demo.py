"""Invented data with the methods of sources.py – for ADMIN_DEMO=true (look at the interface without a server) and
the tests. Names, addresses and texts are made up; the same seed gives the same data."""
import base64
import datetime
import random

from .common import TZ, now
from .sources import days_between

NAMES = ["Anna Beispiel", "Bernd Muster", "Carla Probe", "Deniz Test", "Eva Vorlage", "Frank Entwurf",
         "Greta Modell", "Hakan Skizze", "Ines Fassung", "Jonas Ansicht", "Klara Vorschau", "Lars Platzhalter"]
AGENTS = ["kira", "code", "intranet", "writing", "minutes", "images"]
MODELS = [("anthropic", "claude-sonnet-5-5", 0.021), ("anthropic", "claude-opus-5-5", 0.058),
          ("anthropic", "claude-haiku-5-5", 0.002), ("openai", "gpt-6.1-sol", 0.019),
          ("openai", "text-embedding-3-small", 0.0002)]
QUESTIONS = ["Bitte fasse das Protokoll der letzten Sitzung in fünf Punkten zusammen.",
             "Schreibe eine Einladung zur Informationsveranstaltung im Januar.",
             "Welche Unterlagen brauche ich für die Anmeldung zur Meisterprüfung?",
             "Erkläre mir den Unterschied zwischen einer Liste und einem Tupel in Python.",
             "Formuliere diese E-Mail freundlicher und kürzer."]
ANSWER = ("Gern. Hier ist ein Vorschlag, den Sie anpassen können:\n\n1. Anlass und Termin\n2. Ablauf\n"
          "3. Anmeldung bis zum genannten Datum\n\nSoll ich den Text förmlicher fassen?")


def _mail(name):
    return name.lower().replace(" ", ".") + "@example.org"


class Demo:
    """Builds one consistent data set; .status, .bifrost and .chats are the three sources."""

    def __init__(self, days=90, seed=7):
        rnd = random.Random(seed)
        self.end = now()
        start = self.end - datetime.timedelta(days=days)
        self.people = {f"u{i:02d}": {"email": _mail(n), "name": n} for i, n in enumerate(NAMES)}
        self.convs, self.msgs, self.reqs, self.events = [], {}, [], []
        ids = list(self.people)
        for n in range(days * 9):
            created = start + datetime.timedelta(seconds=rnd.uniform(0, days * 86400))
            local = created.astimezone(TZ)
            if local.weekday() >= 5 and rnd.random() < 0.8:
                continue                                 # quiet weekends
            created = created.replace(hour=rnd.randint(7, 16))
            if created > self.end - datetime.timedelta(hours=1):
                created = self.end - datetime.timedelta(hours=rnd.uniform(1, 6))
            user = rnd.choices(ids, weights=[9, 7, 6, 5, 4, 4, 3, 2, 2, 1, 1, 1])[0]
            agent = rnd.choices(AGENTS, weights=[10, 4, 5, 6, 3, 2])[0]
            cid = f"c{n:05d}-{rnd.randrange(16 ** 8):08x}"
            turns = rnd.randint(1, 6)
            msgs, ts = [], created
            for _ in range(turns):
                msgs.append({"ts": ts, "own": True, "sender": "User", "model": "", "text": rnd.choice(QUESTIONS)})
                ts += datetime.timedelta(seconds=rnd.randint(4, 40))
                msgs.append({"ts": ts, "own": False, "sender": "KIRA", "model": "claude-sonnet-5-5", "text": ANSWER})
                ts += datetime.timedelta(seconds=rnd.randint(30, 600))
                prov, model, price = rnd.choices(MODELS, weights=[10, 2, 4, 3, 2])[0]
                ok = rnd.random() > 0.02
                self.reqs.append({"ts": ts, "provider": prov, "model": model, "key": "librechat",
                                  "email": self.people[user]["email"], "status": "success" if ok else "error",
                                  "cost": price * rnd.uniform(0.3, 2.5) if ok else 0.0,
                                  "tokens_in": rnd.randint(300, 9000), "tokens_out": rnd.randint(50, 1500),
                                  "latency": rnd.uniform(600, 9000)})
                roll = rnd.random()
                decision = "external" if roll < 0.93 else ("local" if roll < 0.985 else "refuse")
                cats = {"external": [], "local": [rnd.choice(["person_name", "email", "phone", "iban", "health"])],
                        "refuse": [rnd.choice(["Violent", "Jailbreak", "Non-violent Illegal Acts"])]}[decision]
                self.events.append({"ts": ts, "mode": "enforce", "decision": decision, "endpoint": "chat",
                                    "categories": cats, "failed": rnd.random() < 0.004, "ms": rnd.randint(120, 900)})
            self.convs.append({"id": cid, "user": user, "agent": agent, "model": "claude-sonnet-5-5",
                               "title": rnd.choice(QUESTIONS)[:40], "created": created, "updated": ts,
                               "messages": len(msgs)})
            self.msgs[cid] = msgs
        for d in range(days):                            # external services and Onyx with their own keys
            ts = start + datetime.timedelta(days=d, hours=10)
            for key, n in (("onyx", 6), ("crm", 3)):
                for _ in range(n):
                    self.reqs.append({"ts": ts, "provider": "anthropic", "model": "claude-haiku-5-5", "key": key,
                                      "email": None, "status": "success", "cost": 0.003, "tokens_in": 1200,
                                      "tokens_out": 200, "latency": 900.0})
        self.convs.sort(key=lambda c: c["updated"], reverse=True)
        self.reqs.sort(key=lambda r: r["ts"], reverse=True)
        self.events.sort(key=lambda e: e["ts"])
        self.status, self.bifrost, self.chats = DemoStatus(self), DemoBifrost(self), DemoChats(self)


def _day(ts):
    return ts.astimezone(TZ).date().isoformat()


class DemoStatus:
    def __init__(self, demo):
        self.d = demo

    def current(self):
        names = ["caddy", "bifrost", "bifrost-db", "librechat", "librechat-mongodb", "librechat-meilisearch",
                 "librechat-rag", "librechat-vectordb", "searxng", "firecrawl", "firecrawl-playwright", "onyx-api",
                 "onyx-background", "docs-sync", "docs-search", "admin-web", "admin-login"]
        started = (self.d.end - datetime.timedelta(days=3, hours=4)).isoformat(timespec="seconds")
        containers = [{"name": n, "state": "running", "health": "healthy" if i % 3 else "", "started": started,
                       "restarts": 0, "image": "example/" + n + ":1.0"} for i, n in enumerate(names)]
        containers[9].update(state="restarting", health="unhealthy", restarts=4)
        gb = 1024 ** 3
        return {"time": (self.d.end - datetime.timedelta(minutes=2)).isoformat(timespec="seconds"),
                "host": "kira-demo", "containers": containers, "expected": names + ["onyx-web"],
                "disk": [{"mount": "/", "total": 240 * gb, "used": 131 * gb},
                         {"mount": "/var/backups/kira", "total": 500 * gb, "used": 212 * gb}],
                "memory": {"total": 64 * gb, "available": 23 * gb}, "load": [1.4, 1.1, 0.9], "cpus": 16,
                "backup": {"last": (self.d.end - datetime.timedelta(hours=9)).isoformat(timespec="seconds"),
                           "size": 18 * gb, "count": 14},
                "firewall": True,
                "setup": {"KIRA_DOMAIN": "kira.example.org", "PRIVACY_GUARD": "true", "GUARD_MODE": "enforce",
                          "GUARD_PRIVACY_LEVEL": "5", "GUARD_SAFETY_LEVEL": "5", "ONYX_ENABLED": "true",
                          "DOCS_ENABLED": "true", "CODE_INTERPRETER": "false", "AGENT_GROUPS": "true",
                          "SEND_USER_HEADERS": "true", "LOG_CHAT_CONTENT": "false", "CHAT_RETENTION": "90d"},
                "versions": {"LIBRECHAT_TAG": "v0.8.9", "BIFROST_TAG": "v2.6.0", "ONYX_TAG": "v5.1.3"}}

    def config(self):
        def agent(no, name, title, model, **flags):
            env = {"NAME": name, "TITLE": title, "DESCRIPTION": f"Beispiel-Agent {title}", "MODEL": model,
                   "ICON": f"{no}-{name}.svg", "ENABLED": "true", "WEB_SEARCH": "true", "FILE_SEARCH": "true"}
            env.update({k.upper(): "true" for k, v in flags.items() if v})
            return {"file": f"{no}-{name}", "env": env, "md_en": None,
                    "md": f"Du bist {title}, ein Assistent der Beispiel-Organisation.\nAntworte knapp und sachlich.\n"}
        agents = [agent("10", "kira", "KIRA", "anthropic/claude-sonnet-5-5", default=True),
                  agent("20", "code", "Code", "anthropic/claude-opus-5-5", code=True),
                  agent("30", "intranet", "Intranet", "anthropic/claude-sonnet-5-5", intranet=True),
                  agent("50", "writing", "Textwerkstatt", "anthropic/claude-sonnet-5-5", docs=True, templates=True, code=True),
                  agent("60", "minutes", "Protokolle", "openai/gpt-6.1-sol")]
        return {"time": self.d.end.isoformat(timespec="seconds"), "agents": agents,
                "icons": [f"{a['file']}.svg" for a in agents],
                "icon_files": {f"{a['file']}.svg": base64.b64encode(
                    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#3f43b3"/>'
                    b'<circle cx="32" cy="32" r="14" fill="#fff"/></svg>').decode() for a in agents},
                "groups": ("ADMIN_GROUP=kira-admins\n\nkira-users-default=kira,intranet,writing,minutes\n"
                           "kira-users-it=kira,code,intranet,writing,minutes\n\nBUILDER_GROUP=kira-builder\n"
                           "builder.kira-model-default=anthropic/claude-haiku-5-5,openai/gpt-6-luna\n"),
                "groups_template": "ADMIN_GROUP=kira-admins\n",
                "access": {"keys": [{"id": "vk-librechat", "name": "librechat", "description": "KIRA (LibreChat) incl. document search, images, speech",
                                     "external": False, "models": ["anthropic/claude-sonnet-5-5", "openai/gpt-6.1-sol"]},
                                    {"id": "vk-onyx", "name": "onyx", "description": "Onyx", "external": False, "models": ["anthropic/claude-haiku-5-5"]},
                                    {"id": "vk-automation", "name": "automation", "description": "External service automation via the LLM API",
                                     "external": True, "models": ["anthropic/claude-haiku-5-5", "anthropic/claude-sonnet-5-5"]}],
                           "budgets": [{"id": "budget-librechat-5h", "key": "vk-librechat", "limit": 5.0, "reset": "5h"},
                                       {"id": "budget-librechat-1w", "key": "vk-librechat", "limit": 60.0, "reset": "1w"},
                                       {"id": "budget-librechat-1M", "key": "vk-librechat", "limit": 200.0, "reset": "1M"},
                                       {"id": "budget-onyx-1d", "key": "vk-onyx", "limit": 2.0, "reset": "1d"},
                                       {"id": "budget-automation-1d", "key": "vk-automation", "limit": 3.0, "reset": "1d"},
                                       {"id": "budget-automation-1M", "key": "vk-automation", "limit": 40.0, "reset": "1M"}]},
                "models": {"ANTHROPIC_MODELS": "claude-sonnet-5-5 claude-opus-5-5 claude-haiku-5-5",
                           "OPENAI_MODELS": "gpt-6-astra gpt-6.1-sol gpt-6.1-terra gpt-6-luna",
                           "SMALL_MODEL": "anthropic/claude-haiku-5-5", "ICON_MODEL_DEFAULT": "anthropic/claude-sonnet-5-5",
                           "DEFAULT_FALLBACKS": "anthropic/claude-sonnet-5-5=openai/gpt-6.1-sol openai/gpt-6.1-sol=anthropic/claude-sonnet-5-5",
                           "MODEL_PRICES": "claude-haiku-5-5=0.1/0.5 claude-sonnet-5-5=2/10 gpt-6.1-sol=2/10"},
                "settings": {"KIRA_DOMAIN": "kira.example.org", "KIRA_LANGUAGE": "de", "KIRA_TIMEZONE": "Europe/Berlin",
                             "ACME_EMAIL": "it@example.org", "LOGIN_DURATION": "30d", "AGENT_GROUPS": "true",
                             "MESSAGE_LIMIT": "20", "CHAT_RETENTION": "90d", "IMAGE_GENERATION": "false", "SPEECH": "false",
                             "CODE_INTERPRETER": "false", "BIFROST_UI_DOMAIN": "bifrost.example.org",
                             "BIFROST_UI_ALLOWED_IPS": "192.0.2.10", "SEND_USER_HEADERS": "true", "LOG_CHAT_CONTENT": "false",
                             "LAN_BLOCK": "true", "PRIVACY_GUARD": "true", "GUARD_TEST": "false", "GUARD_MODE": "enforce",
                             "GUARD_PRIVACY_URL": "http://192.0.2.50:8101", "GUARD_SAFETY_URL": "http://192.0.2.51:8102",
                             "GUARD_EMBEDDING_URL": "http://192.0.2.52:8103", "GUARD_ANSWER_URL": "http://192.0.2.53:8104",
                             "ONYX_ENABLED": "true", "ONYX_DOMAIN": "onyx.example.org", "ONYX_ALLOWED_IPS": "192.0.2.10",
                             "DOCS_ENABLED": "false", "ADMIN_ENABLED": "true", "ADMIN_DOMAIN": "admin.example.org",
                             "ADMIN_ALLOWED_IPS": "192.0.2.10", "SLACK": "true", "UPTIME_KUMA": "false"},
                "protected_editable": False, "secrets_set": ["ANTHROPIC", "OPENAI", "SLACK_URL"],
                "models_own": {}, "mapping": {"MODEL_FALLBACKS": "", "MODEL_REPLACEMENTS": "", "AZURE_FALLBACK_OUT": "true"},
                "allowed_models": ["anthropic/claude-haiku-5-5", "anthropic/claude-opus-5-5", "anthropic/claude-sonnet-5-5",
                                   "openai/gpt-6-astra", "openai/gpt-6-luna", "openai/gpt-6.1-sol", "openai/gpt-6.1-terra"]}

    def guard_events(self, start, end):
        return [dict(e) for e in self.d.events if start <= e["ts"] <= end]


class DemoBifrost:
    def __init__(self, demo):
        self.d = demo

    def available(self):
        return True

    def _rows(self, start, end):
        return [r for r in self.d.reqs if start <= r["ts"] < end]

    def totals(self, start, end):
        rows = self._rows(start, end)
        lat = [r["latency"] for r in rows]
        return {"requests": len(rows), "errors": sum(r["status"] != "success" for r in rows),
                "cost": sum(r["cost"] for r in rows), "tokens_in": sum(r["tokens_in"] for r in rows),
                "tokens_out": sum(r["tokens_out"] for r in rows), "latency": sum(lat) / len(lat) if lat else None}

    def by_day(self, start, end):
        out = {d: {"day": d, "requests": 0, "errors": 0, "cost": 0.0} for d in days_between(start, end)}
        for r in self._rows(start, end):
            row = out.get(_day(r["ts"]))
            if row:
                row["requests"] += 1
                row["errors"] += r["status"] != "success"
                row["cost"] += r["cost"]
        return list(out.values())

    def by(self, dim, start, end, limit=50):
        out = {}
        for r in self._rows(start, end):
            name = {"model": f"{r['provider']}/{r['model']}", "key": r["key"], "person": r["email"]}[dim]
            row = out.setdefault(name, {"name": name, "requests": 0, "cost": 0.0, "tokens": 0})
            row["requests"] += 1
            row["cost"] += r["cost"]
            row["tokens"] += r["tokens_in"] + r["tokens_out"]
        return sorted(out.values(), key=lambda r: -r["cost"])[:limit]

    def requests(self, start, end, limit=100, offset=0, status=None):
        rows = [r for r in self._rows(start, end) if status != "error" or r["status"] != "success"]
        return rows[offset:offset + limit]

    def budgets(self):
        return [{"id": "budget-librechat-5h", "limit": 5.0, "used": 1.92, "reset": "5h", "last_reset": None},
                {"id": "budget-librechat-1w", "limit": 60.0, "used": 44.1, "reset": "1w", "last_reset": None},
                {"id": "budget-librechat-1M", "limit": 200.0, "used": 187.4, "reset": "1M", "last_reset": None},
                {"id": "budget-onyx-1d", "limit": 2.0, "used": 0.02, "reset": "1d", "last_reset": None}]


class DemoChats:
    def __init__(self, demo):
        self.d = demo

    def available(self):
        return True

    def people(self):
        return self.d.people

    def _convs(self, start, end, user=None):
        return [c for c in self.d.convs if start <= c["updated"] < end and (not user or c["user"] == user)]

    def totals(self, start, end):
        convs = self._convs(start, end)
        own = [m for c in convs for m in self.d.msgs[c["id"]] if m["own"] and start <= m["ts"] < end]
        return {"users": len(self.d.people), "active": len({c["user"] for c in convs}),
                "conversations": len(convs), "messages": len(own)}

    def by_day(self, start, end):
        out = {d: {"day": d, "messages": 0, "users": set()} for d in days_between(start, end)}
        for c in self.d.convs:
            for m in self.d.msgs[c["id"]]:
                row = out.get(_day(m["ts"])) if m["own"] and start <= m["ts"] < end else None
                if row:
                    row["messages"] += 1
                    row["users"].add(c["user"])
        return [{"day": r["day"], "messages": r["messages"], "active": len(r["users"])} for r in out.values()]

    def by_agent(self, start, end):
        out = {}
        for c in self._convs(start, end):
            row = out.setdefault(c["agent"], {"name": c["agent"], "conversations": 0, "messages": 0, "users": set()})
            row["conversations"] += 1
            row["messages"] += c["messages"]
            row["users"].add(c["user"])
        return sorted(({"name": r["name"], "conversations": r["conversations"], "messages": r["messages"],
                        "people": len(r["users"])} for r in out.values()), key=lambda r: -r["conversations"])

    def conversations(self, start, end, limit=50, offset=0, user=None):
        return [dict(c) for c in self._convs(start, end, user)[offset:offset + limit]]

    def count_conversations(self, start, end, user=None):
        return len(self._convs(start, end, user))

    def conversation(self, conversation_id):
        for c in self.d.convs:
            if c["id"] == conversation_id:
                return dict(c, messages=self.d.msgs[conversation_id])
        return None

    def conversation_owner(self, conversation_id):
        conv = self.conversation(conversation_id)
        return conv["user"] if conv else None

    def by_person(self, start, end):
        out = {}
        for c in self._convs(start, end):
            row = out.setdefault(c["user"], {"user": c["user"], "conversations": 0, "messages": 0, "last": None})
            row["conversations"] += 1
            row["messages"] += c["messages"] // 2
            if row["last"] is None or c["updated"] > row["last"]:
                row["last"] = c["updated"]
        return sorted(out.values(), key=lambda r: -r["messages"])
