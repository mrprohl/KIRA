#!/usr/bin/env python3
# ============================================================================
# admin-apply.py – applies the changes requested in the admin interface (stack admin). Runs on the host as root
# (cron, every minute, only with ADMIN_ENABLED=true); the interface itself can change nothing on the server.
#
#   /opt/admin/queue/pending/<id>.json   written by admin-web: who, what, and a list of operations
#   /opt/admin/data/changes.jsonl        result of every request (read by admin-web): ok / failed / rejected
#   /opt/admin/history/<id>/             the files as they were before the change (for "revert"), last 50 changes
#
# A request is untrusted input – admin-web is reachable from the network. So:
#   - only the operations below, only on the files listed in ALLOWED, every value checked against a fixed form
#   - nothing from a request is ever executed; the only command run is  bash /opt/kira/setup.sh --apply
#   - setup.sh checks the result as a whole (agents, groups, models); if it fails, the files are put back and
#     setup.sh runs again, so a refused change leaves KIRA as it was
#
# Operations:  {"op": "write", "path": …, "text": …}      text file (agent settings, instruction, groups, models)
#              {"op": "image", "path": …, "data": <base64>}   agent icon (PNG, JPEG, WebP)
#              {"op": "delete", "path": …}
#              {"op": "setenv", "values": {KEY: value}}        model mapping in kira/env/setup.env (SETUP_KEYS)
#              {"op": "settings", "values": {KEY: value}}      settings of kira/env/setup.env, each in the form of
#                                                              admin/app/kiraadmin/settings.json; protected ones (allowed
#                                                              IPs, LAN block, privacy guard …) only with
#                                                              ADMIN_EDIT_PROTECTED=true in env/setup.env
#              {"op": "secret", "id": …, "value": …}           a key or secret of that schema: handed to setup.sh as an
#                                                              answer and, where it is stored in a file, written there
#              {"op": "revert", "id": <request id>}            put the files of an earlier change back
#              {"op": "service", "action": "add", "name": …, "day": …, "month": …, "key": "sk-bf-…"}
#              {"op": "service", "action": "remove", "name": …}   external service via the LLM API: virtual key, budget
#                                                              per day and month, rate limit (scripts/external-service.py)
#              {"op": "budget", "id": "budget-…", "limit": …}  new upper limit of an existing budget in bifrost.json
#              {"op": "icon", "file": "NN-name", "title": …, "description": …}   icon of an agent drawn by a model from the
#                                                              title (scripts/agent-icon.py: only plain shapes are kept)
#
#   admin-apply.py            process the queue once
#   admin-apply.py --check <file>   only validate a request file (exit 1 with the reason)
# Python standard library only.
# ============================================================================
import base64
import datetime
import fcntl
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time

ROOT = os.path.realpath(os.environ.get("KIRA_ROOT", "/opt"))   # tests use a copy
# the description of the settings is part of the package (root-owned), shared with the interface
sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "..", "admin", "app"))
from kiraadmin import settings as schema_mod  # noqa: E402

SCHEMA = schema_mod.load()
ADMIN = os.path.join(ROOT, "admin")
PENDING = os.path.join(ADMIN, "queue", "pending")
DATA = os.path.join(ADMIN, "data")
HISTORY = os.path.join(ADMIN, "history")
SETUP_CMD = shlex.split(os.environ.get("KIRA_SETUP_CMD", "")) or ["bash", f"{ROOT}/kira/setup.sh", "--apply"]
COLLECT_CMD = shlex.split(os.environ.get("KIRA_COLLECT_CMD", "")) or ["bash", f"{ROOT}/kira/scripts/admin-collect.sh"]
MAX_REQUEST = 3 * 1024 * 1024
MAX_OPS, MAX_TEXT, MAX_IMAGE, KEEP = 60, 200 * 1024, 256 * 1024, 50

AGENT = r"kira/agents/\d{2}-[a-z0-9][a-z0-9-]{0,40}"
ID_RE = re.compile(r"^[0-9a-f]{16}$")
# value of a KEY=VALUE line: bare, or in double quotes without ", $, ` and \ (the files are read, never executed –
# the limit keeps them harmless for every reader)
BARE = r"[A-Za-z0-9._/:,+@%=-]*"
QUOTED = r'"[^"$`\\\r\n]*"'
AGENT_KEYS = {"NAME", "TITLE", "DESCRIPTION", "TITLE_EN", "DESCRIPTION_EN", "MODEL", "ICON", "TEMPERATURE", "DEFAULT",
              "WEB_SEARCH", "FILE_SEARCH", "INTRANET", "DOCS", "DOCS_READ", "DOCS_UNCHECKED", "TEMPLATES", "CONFIDENTIAL", "GUARD_EXEMPT", "IMAGES",
              "CODE", "AGENT_ID", "ENABLED"}
MODEL_KEYS = {"ANTHROPIC_MODELS", "OPENAI_MODELS", "SMALL_MODEL", "EMBEDDING_MODEL", "DOCS_VISION_DEFAULT", "ICON_MODEL_DEFAULT",
              "GUARD_TEST_DEFAULT", "EXTERNAL_MODELS", "ONYX_MODELS", "DEFAULT_FALLBACKS", "MODEL_PRICES"}
# keys of env/setup.env the interface may set (more in a later stage): model mapping
SETUP_KEYS = {"MODEL_FALLBACKS": r"^[A-Za-z0-9._/=,: -]{0,4000}$", "MODEL_REPLACEMENTS": r"^[A-Za-z0-9._/=,: -]{0,4000}$",
              "AZURE_FALLBACK_OUT": r"^(true|false)$"}


BIFROST_JSON, BIFROST_ENV = "bifrost/config/bifrost.json", "bifrost/env/bifrost.env"


def script(name):
    """A script next to this one as a module (their file names are no module names)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(name.replace("-", "_")[:-3], os.path.join(os.path.dirname(os.path.abspath(__file__)), name))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def external():
    """scripts/external-service.py – the functions that change bifrost.json."""
    return script("external-service.py")


def draw_icons(plan):
    """Replaces every ("icon", path, (file, title, description)) of the plan by the file a model drew – before anything
    is written, so a model that gives no usable answer leaves everything as it was."""
    if not any(kind == "icon" for kind, _, _ in plan):
        return plan
    icon = script("agent-icon.py")
    icon.KIRA = os.path.join(ROOT, "kira")
    out = []
    for kind, path, content in plan:
        if kind == "icon":
            try:
                content, kind = icon.generate(*content), "write"
            except icon.Refused as err:
                raise Rejected(f"the icon could not be drawn – {err}") from None
        out.append((kind, path, content))
    return out


class Rejected(Exception):
    """The request breaks a rule – nothing was changed."""


def env_lines(text, key_ok, what):
    for no, line in enumerate(text.split("\n"), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.fullmatch(rf"([A-Za-z0-9._-]+)=({BARE}|{QUOTED})", line)
        if not m or not key_ok(m.group(1)):
            raise Rejected(f"{what}, line {no}: not allowed")


def check_text(path, text):
    if not isinstance(text, str) or len(text.encode("utf-8", "replace")) > MAX_TEXT or "\x00" in text or "\r" in text:
        raise Rejected(f"{path}: text too long or with control characters")
    if re.fullmatch(AGENT + r"\.env", path):
        env_lines(text, AGENT_KEYS.__contains__, path)
    elif path == "kira/agents/groups.env":
        env_lines(text, lambda k: True, path)
    elif path == "kira/env/models.env":
        env_lines(text, MODEL_KEYS.__contains__, path)
    elif not re.fullmatch(AGENT + r"(\.en)?\.md", path):
        raise Rejected(f"{path}: this file cannot be written")


def check_image(path, data):
    if not re.fullmatch(AGENT + r"\.(png|jpg|webp)", path):
        raise Rejected(f"{path}: not an icon file of an agent")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, TypeError):
        raise Rejected(f"{path}: image is not base64") from None
    kinds = {"png": raw[:8] == b"\x89PNG\r\n\x1a\n", "jpg": raw[:3] == b"\xff\xd8\xff",
             "webp": raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"}
    if not raw or len(raw) > MAX_IMAGE or not kinds[path.rsplit(".", 1)[1]]:
        raise Rejected(f"{path}: not a PNG, JPEG or WebP image of at most {MAX_IMAGE // 1024} KB")
    return raw


def check_delete(path):
    if not (re.fullmatch(AGENT + r"\.(env|md|en\.md|png|jpg|webp|svg)", path) or path == "kira/env/models.env"):
        raise Rejected(f"{path}: this file cannot be deleted")


def validate(req):
    """Checks a request and returns the plan: [(kind, relative path, content)] with kind write/delete/setenv."""
    if not isinstance(req, dict) or not ID_RE.match(str(req.get("id", ""))):
        raise Rejected("no valid id")
    ops = req.get("ops")
    if not isinstance(ops, list) or not 0 < len(ops) <= MAX_OPS:
        raise Rejected("no operations (or too many)")
    for field in ("actor", "title"):
        if not isinstance(req.get(field), str) or not 0 < len(req[field]) <= 300 or re.search(r"[\x00-\x1f]", req[field]):
            raise Rejected(f"{field} is missing")
    plan, seen = [], set()
    bifrost = None                       # working copy of bifrost.json and bifrost.env while services and budgets change
    for op in ops:
        if not isinstance(op, dict):
            raise Rejected("operation is not an object")
        kind, path = op.get("op"), op.get("path")
        if kind in ("service", "budget"):
            ext = external()
            if bifrost is None:
                try:
                    with open(inside(BIFROST_JSON), encoding="utf-8") as fh:
                        cfg = json.load(fh)
                    with open(inside(BIFROST_ENV), encoding="utf-8") as fh:
                        env_text = fh.read()
                except (OSError, ValueError):
                    raise Rejected("bifrost.json or bifrost.env cannot be read") from None
                bifrost = {"cfg": cfg, "have": ext.env_file(inside(BIFROST_ENV)), "add": {}, "remove": [], "env": env_text}
            text = lambda key: op.get(key) if isinstance(op.get(key), str) and len(op[key]) <= 200 else ""  # noqa: E731
            try:
                if kind == "budget":
                    ext.set_budget(bifrost["cfg"], text("id"), text("limit"))
                elif op.get("action") == "add":
                    ext.KIRA = os.path.join(ROOT, "kira")
                    env = ext.add_service(bifrost["cfg"], dict(bifrost["have"], **bifrost["add"]), text("name"), text("day"),
                                          text("month"), text("key"), ext.model("EXTERNAL_MODELS"))
                    bifrost["add"][env] = op["key"]
                elif op.get("action") == "remove":
                    env = ext.remove_service(bifrost["cfg"], text("name"))
                    bifrost["remove"].append(env)
                    bifrost["add"].pop(env, None)
                else:
                    raise ValueError("unknown action")
            except ValueError as err:
                raise Rejected(f"bifrost.json: {err}") from None
            except SystemExit as err:                  # ext.model(): EXTERNAL_MODELS missing
                raise Rejected(f"bifrost.json: {err}") from None
            continue
        if kind in ("write", "image", "delete"):
            if not isinstance(path, str) or path in seen:
                raise Rejected("path missing or used twice")
            seen.add(path)
        if kind == "write":
            check_text(path, op.get("text"))
            plan.append(("write", path, op["text"].encode("utf-8")))
        elif kind == "image":
            plan.append(("write", path, check_image(path, op.get("data"))))
        elif kind == "delete":
            check_delete(path)
            plan.append(("delete", path, None))
        elif kind == "setenv":
            values = op.get("values")
            if not isinstance(values, dict) or not values:
                raise Rejected("setenv without values")
            for key, value in values.items():
                if key not in SETUP_KEYS or not isinstance(value, str) or not re.match(SETUP_KEYS[key], value):
                    raise Rejected(f"setup.env: {key} cannot be set this way")
            plan.append(("setenv", "kira/env/setup.env", dict(values)))
        elif kind == "settings":
            values = op.get("values")
            if not isinstance(values, dict) or not values:
                raise Rejected("settings without values")
            for key, value in values.items():
                field = SCHEMA["fields"].get(key)
                try:
                    ok = field is not None and isinstance(value, str) and schema_mod.check(field, value) == value
                except schema_mod.Invalid:
                    ok = False
                if not ok:
                    raise Rejected(f"setup.env: {str(key)[:40]} is unknown or its value has the wrong form")
                if field.get("protected") and not protected_allowed():
                    raise Rejected(f"setup.env: {key} is protected – it can only be changed on the server "
                                   "(or set ADMIN_EDIT_PROTECTED=true in env/setup.env)")
            plan.append(("setenv", "kira/env/setup.env", dict(values)))
        elif kind == "secret":
            secret = SCHEMA["secret_ids"].get(op.get("id"))
            value = op.get("value")
            try:
                ok = secret is not None and isinstance(value, str) and schema_mod.check_secret(secret, value) == value
            except schema_mod.Invalid:
                ok = False
            if not ok or (not value and not secret.get("optional")):
                raise Rejected("secret: unknown name or a value in the wrong form")
            plan.append(("secret", secret["id"], value))
        elif kind == "icon":
            stem, title, desc = op.get("file"), op.get("title"), op.get("description", "")
            path = f"kira/agents/{stem}.svg"
            if not isinstance(stem, str) or not re.fullmatch(AGENT, f"kira/agents/{stem}") or path in seen \
                    or not all(isinstance(v, str) and re.fullmatch(r'[^"$`\\\r\n<>]{0,300}', v) for v in (title, desc)) or not title:
                raise Rejected("icon: file name, title or description have a form that is not allowed")
            seen.add(path)
            plan.append(("icon", path, (stem, title, desc)))
        elif kind == "revert":
            if len(ops) != 1 or not ID_RE.match(str(op.get("id", ""))):
                raise Rejected("revert stands alone and names a request id")
            plan.append(("revert", op["id"], None))
        else:
            raise Rejected(f"unknown operation {str(kind)[:30]!r}")
    if bifrost is not None:
        lines = [ln for ln in bifrost["env"].split("\n") if ln.split("=", 1)[0] not in bifrost["remove"]]
        while lines and lines[-1] == "":
            lines.pop()
        lines += [f"{k}={v}" for k, v in bifrost["add"].items()]
        plan.append(("write", BIFROST_JSON, (json.dumps(bifrost["cfg"], indent=2, ensure_ascii=False) + "\n").encode("utf-8")))
        plan.append(("write", BIFROST_ENV, ("\n".join(lines) + "\n").encode("utf-8")))
    return plan


def protected_allowed():
    """ADMIN_EDIT_PROTECTED=true in env/setup.env – a decision made on the server, never through the interface."""
    try:
        with open(os.path.join(ROOT, "kira", "env", "setup.env"), encoding="utf-8") as fh:
            return any(re.fullmatch(r'ADMIN_EDIT_PROTECTED="?true"?', line.strip()) for line in fh)
    except OSError:
        return False


# ---------------------------------------------------------------- files
def inside(path):
    """Absolute path of a relative one below ROOT; refuses anything that leaves it or passes a symbolic link."""
    full = os.path.join(ROOT, path)
    parent = os.path.realpath(os.path.dirname(full))
    if parent != os.path.dirname(os.path.normpath(full)) or os.path.islink(full):
        raise Rejected(f"{path}: not a plain file below {ROOT}")
    return full


def read_request(path):
    """A request file as admin-web wrote it – a regular file of limited size, never a link."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_REQUEST:
            raise Rejected("not a regular file or too large")
        try:
            return json.loads(fh.read().decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise Rejected("not JSON") from None


def write_file(full, content, mode=0o644):
    tmp = full + ".admin-tmp"
    with open(tmp, "wb") as fh:
        fh.write(content)
    os.chmod(tmp, mode)
    os.replace(tmp, full)


def set_env(full, values):
    """Replace or append KEY="value" lines, as setup.sh writes them."""
    lines = open(full, encoding="utf-8").read().split("\n") if os.path.exists(full) else []
    left = dict(values)
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0]
        if key in left and "=" in line:
            lines[i] = f'{key}="{left.pop(key)}"'
    lines = [ln for ln in lines if ln != ""] + [f'{k}="{v}"' for k, v in left.items()]
    write_file(full, ("\n".join(lines) + "\n").encode("utf-8"), 0o600)


def backup(req_id, paths):
    """Keep the current version of every file the change touches (or note that it did not exist)."""
    folder = os.path.join(HISTORY, req_id)
    os.makedirs(os.path.join(folder, "files"), mode=0o700, exist_ok=True)
    manifest = {}
    for path in paths:
        full = inside(path)
        manifest[path] = os.path.isfile(full)
        if manifest[path]:
            dst = os.path.join(folder, "files", path)
            os.makedirs(os.path.dirname(dst), mode=0o700, exist_ok=True)
            shutil.copy2(full, dst)
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh)
    return folder


def restore(folder):
    """Put the files of a backup back; returns the paths."""
    with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    for path, existed in manifest.items():
        full = inside(path)
        if existed:
            shutil.copy2(os.path.join(folder, "files", path), full)
        elif os.path.isfile(full):
            os.unlink(full)
    return sorted(manifest)


def secret_file(secret_id):
    """Relative path of the env file a secret is stored in, if it has one and the file exists."""
    secret = SCHEMA["secret_ids"][secret_id]
    if secret.get("file") and os.path.isfile(os.path.join(ROOT, secret["file"])):
        return secret["file"]
    return None


def apply_plan(plan):
    """Write the files; returns the answers for setup.sh (keys and secrets it asks for when they are missing)."""
    answers = {}
    for kind, path, content in plan:
        if kind == "secret":
            answers[path] = content
            target = secret_file(path)
            if target:
                set_env(inside(target), {SCHEMA["secret_ids"][path]["key"]: content})
            continue
        full = inside(path)
        if kind == "write":
            write_file(full, content, 0o600 if path.startswith("kira/env/") or path == BIFROST_ENV else 0o644)
        elif kind == "delete":
            if os.path.isfile(full):
                os.unlink(full)
        elif kind == "setenv":
            set_env(full, content)
    return answers


def run(cmd, timeout, answers=None, bifrost=False, mask=()):
    """Run a fixed command; (exit code, last lines of its output). answers: {name: value} for setup.sh's questions,
    handed over in a file only root can read and removed afterwards. bifrost: bifrost.json was changed here, so setup.sh
    has to restart Bifrost (it only sees what it changes itself)."""
    env, answers_file = dict(os.environ), None
    if bifrost:
        env["KIRA_BIFROST_CHANGED"] = "1"
    if answers is not None:
        # a question setup.sh may ask for an optional key gets the answer "empty" unless the request brought one
        answers = dict({s["id"]: "" for s in SCHEMA["secrets"] if s.get("optional")}, **answers)
        answers_file = os.path.join(ADMIN, f".answers-{os.getpid()}")
        fd = os.open(answers_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.writelines(f"{k}={v}\n" for k, v in answers.items())
        env["KIRA_ANSWERS"] = answers_file
    try:
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                             timeout=timeout, check=False)        # cmd is a constant of this script, never from a request
        out, code = res.stdout.decode("utf-8", "replace"), res.returncode
    except subprocess.TimeoutExpired as err:
        out, code = (err.stdout or b"").decode("utf-8", "replace") + "\n(timeout)", 124
    finally:
        if answers_file:
            try:
                os.unlink(answers_file)
            except OSError:
                pass
    for value in list((answers or {}).values()) + list(mask):   # a secret never reaches the result the interface shows
        if len(value) >= 8:
            out = out.replace(value, "…")
    lines = [ln for ln in out.splitlines() if ln.strip()]
    return code, "\n".join(lines[-40:])[-6000:]


def record(entry):
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, "changes.jsonl")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    os.chmod(path, 0o644)


def process(req_file):
    """One request: validate, back up, write, run setup.sh --apply; on failure put everything back."""
    started = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    entry = {"id": os.path.basename(req_file)[:-5][:16], "actor": "?", "title": "?", "time": started, "files": []}
    try:
        answers = {}
        req = read_request(req_file)
        entry.update(id=str(req.get("id", entry["id"]))[:16], actor=str(req.get("actor", "?"))[:300],
                     title=str(req.get("title", "?"))[:300], requested=str(req.get("time", ""))[:40])
        plan = draw_icons(validate(req))
        if plan[0][0] == "revert":
            source = os.path.join(HISTORY, plan[0][1])
            if not os.path.isfile(os.path.join(source, "manifest.json")):
                raise Rejected("the files of that change are no longer kept")
            with open(os.path.join(source, "manifest.json"), encoding="utf-8") as fh:
                paths = sorted(json.load(fh))
            folder = backup(entry["id"], paths)
            restore(source)
        else:
            paths = sorted({p for k, p, _ in plan if k != "secret"} | {secret_file(p) for k, p, _ in plan
                                                                         if k == "secret" and secret_file(p)})
            folder = backup(entry["id"], paths)
            answers = apply_plan(plan)
        entry["files"] = paths + [f"({p})" for k, p, _ in plan if k == "secret"]
    except Rejected as err:
        entry.update(status="rejected", log=str(err))
        return entry
    except OSError as err:
        entry.update(status="rejected", log=f"file error: {err.strerror}")
        return entry
    bifrost = any(p.startswith("bifrost/") for p in paths)
    # a virtual key never reaches the result the interface shows
    mask = [m for _kind, p, content in plan if p == BIFROST_ENV for m in re.findall(r"sk-bf-[A-Za-z0-9_-]+", content.decode())]
    code, log = run(SETUP_CMD, 3600, answers, bifrost, mask)
    if code == 0:
        entry.update(status="ok", log=log)
    else:
        restore(folder)
        code2, _ = run(SETUP_CMD, 3600, bifrost=bifrost)
        entry.update(status="failed", log=log, restored=code2 == 0)
    entry["finished"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    return entry


def remove(path):
    """Remove an entry of the queue – a file or link by unlinking it, a folder with its content."""
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            os.unlink(path)
    except OSError:
        pass


def prune_history():
    try:
        folders = sorted((os.path.getmtime(os.path.join(HISTORY, d)), d) for d in os.listdir(HISTORY))
    except OSError:
        return
    for _, name in folders[:-KEEP]:
        shutil.rmtree(os.path.join(HISTORY, name), ignore_errors=True)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--check":
        try:
            validate(read_request(sys.argv[2]))
        except Rejected as err:
            sys.exit(f"rejected: {err}")
        print("ok")
        return
    os.makedirs(PENDING, exist_ok=True)
    os.makedirs(HISTORY, mode=0o700, exist_ok=True)
    if os.path.islink(PENDING) or os.path.islink(os.path.dirname(PENDING)):
        sys.exit(f"{PENDING} is a link – refusing to work on it")
    lock = open(os.path.join(ADMIN, ".apply.lock"), "w", encoding="ascii")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return                                            # another run is still applying
    try:
        names = sorted(n for n in os.listdir(PENDING) if re.fullmatch(r"[0-9a-f]{16}\.json", n))
        for name in sorted(names, key=lambda n: os.lstat(os.path.join(PENDING, n)).st_mtime):
            path = os.path.join(PENDING, name)
            entry = process(path)
            remove(path)
            record(entry)
            print(f"{entry['id']} {entry.get('status')}: {entry.get('title')} ({entry.get('actor')})")
        if names:
            run(COLLECT_CMD, 300)
            prune_history()
        for name in os.listdir(PENDING):                      # anything else in the queue is not a request
            if re.fullmatch(r"[0-9a-f]{16}\.json", name):
                continue
            path = os.path.join(PENDING, name)
            try:      # a request being written (.<id>.tmp) is left alone for a minute
                fresh = name.startswith(".") and time.time() - os.lstat(path).st_mtime < 60
            except OSError:
                continue
            if not fresh:
                remove(path)
    finally:
        lock.close()


if __name__ == "__main__":
    main()
