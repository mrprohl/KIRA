"""Audit log of the admin interface and the unlocks for plain text.

Audit log: one JSON object per line, never changed afterwards. Every entry carries the hash of the previous one
(hash chain) – a removed or altered line is found by verify().
Unlocks: an admin sees names and chat content only after stating a reason; the unlock is limited in time and scope,
belongs to this admin alone, and every unlock and every plain-text view is written to the audit log.
"""
import datetime
import fcntl
import hashlib
import json
import os
import secrets
import threading

from .common import now, parse_ts

REASON_MIN = 20           # characters – a reason, not a filler
UNLOCK_MINUTES = (15, 30, 60)
_lock = threading.Lock()


def _digest(prev, body):
    raw = prev + json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


class AuditLog:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)

    def _last_hash(self, fh):
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        if not size:
            return ""
        fh.seek(max(0, size - 65536))
        lines = [ln for ln in fh.read().decode("utf-8", "replace").splitlines() if ln.strip()]
        try:
            return json.loads(lines[-1]).get("hash", "")
        except (ValueError, IndexError):
            return ""

    def append(self, actor, action, **detail):
        """Write one entry; returns it. action e.g. unlock, unlock_end, view_chat, view_names, export, denied."""
        body = {"ts": now().isoformat(timespec="seconds"), "actor": actor, "action": action, "detail": detail}
        with _lock, open(self.path, "a+b") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            prev = self._last_hash(fh)
            entry = dict(body, prev=prev, hash=_digest(prev, body))
            fh.seek(0, os.SEEK_END)
            fh.write((json.dumps(entry, ensure_ascii=False) + "\n").encode())
            fh.flush()
            os.fsync(fh.fileno())
        return entry

    def entries(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        try:
                            yield json.loads(line)
                        except ValueError:
                            yield {"ts": "", "actor": "?", "action": "unreadable", "detail": {}, "prev": "", "hash": ""}
        except OSError:
            return

    def latest(self, limit=200, action=None):
        rows = [e for e in self.entries() if not action or e.get("action") == action]
        return rows[-limit:][::-1]

    def verify(self):
        """(ok, number of entries, number of the first broken entry or None)."""
        prev, count = "", 0
        for count, entry in enumerate(self.entries(), 1):
            body = {k: entry.get(k) for k in ("ts", "actor", "action", "detail")}
            if entry.get("prev", "") != prev or entry.get("hash") != _digest(prev, body):
                return False, count, count
            prev = entry["hash"]
        return True, count, None


class Unlocks:
    """Active unlocks, kept in a small JSON file (survives a restart, ends by itself)."""

    def __init__(self, path, audit):
        self.path, self.audit = path, audit

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                rows = json.load(fh)
        except (OSError, ValueError):
            return []
        current = now()
        return [r for r in rows if (parse_ts(r.get("until")) or current) > current]

    def _save(self, rows):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rows, fh)
        os.replace(tmp, self.path)

    def grant(self, actor, reason, scope, minutes):
        """scope: 'all', 'conv:<conversation id>' or 'person:<pseudonym>'. Raises ValueError with the reason shown."""
        reason = " ".join((reason or "").split())
        if len(reason) < REASON_MIN:
            raise ValueError("reason")
        if minutes not in UNLOCK_MINUTES:
            raise ValueError("minutes")
        if not (scope == "all" or scope.startswith(("conv:", "person:"))) or len(scope) > 200:
            raise ValueError("scope")
        until = now() + datetime.timedelta(minutes=minutes)
        row = {"id": secrets.token_hex(6), "actor": actor, "reason": reason, "scope": scope,
               "since": now().isoformat(timespec="seconds"), "until": until.isoformat(timespec="seconds")}
        with _lock:
            rows = self._load()
            rows.append(row)
            self._save(rows)
        self.audit.append(actor, "unlock", id=row["id"], scope=scope, minutes=minutes, reason=reason)
        return row

    def active(self, actor):
        return [r for r in self._load() if r.get("actor") == actor]

    def end(self, actor, unlock_id=None):
        """Ends one unlock of this admin (unlock_id) or all of them (None) – never somebody else's."""
        with _lock:
            rows = self._load()
            mine = [r for r in rows if r.get("actor") == actor and unlock_id in (None, r.get("id"))]
            gone = {r["id"] for r in mine}
            self._save([r for r in rows if r.get("id") not in gone])
        for r in mine:
            self.audit.append(actor, "unlock_end", id=r["id"], scope=r["scope"])
        return len(mine)

    def allows(self, actor, conversation=None, person=None):
        """Is plain text unlocked for this admin – for everything, this conversation or this person?"""
        for r in self.active(actor):
            scope = r["scope"]
            if scope == "all" or (conversation and scope == f"conv:{conversation}") \
                    or (person and scope == f"person:{person}"):
                return r
        return None
