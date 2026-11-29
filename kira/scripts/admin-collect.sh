#!/usr/bin/env bash
# ============================================================================
# admin-collect.sh – reports the state of the server to the admin interface (stack admin). Cron runs it every
# 2 minutes (only with ADMIN_ENABLED=true); the interface itself has no Docker access and reads these files only.
#
#   /opt/admin/data/status.json         containers, disk, memory, load, last backup, LAN block, switches, versions
#   /opt/admin/data/config.json         what the interface edits: agents, groups, model names, model mapping
#   /opt/admin/data/guard-events.jsonl  decisions of the privacy guard from the Bifrost log (decision and category –
#                                       the plugin logs neither content nor users); kept for ADMIN_GUARD_DAYS days
#
# No secrets are written: of env/setup.env only the switches listed below.
# ============================================================================
set -euo pipefail
. "$(dirname "$0")/lib.sh"

DATA=/opt/admin/data
umask 022
mkdir -p "$DATA"
setup_get() { sed -n "s/^$1=//p" "$KIRA_DIR/env/setup.env" | tail -1 | tr -d '"'; }
[ "$(setup_get ADMIN_ENABLED)" = "true" ] || exit 0

firewall=null
if [ "$(setup_get LAN_BLOCK)" = "true" ]; then
  if "$KIRA_DIR/scripts/egress-firewall.sh" status >/dev/null 2>&1; then firewall=true; else firewall=false; fi
fi
keep_days=$(setup_get ADMIN_GUARD_DAYS); keep_days=${keep_days%d}      # "180d", like the other periods; a bare number works too
[[ $keep_days =~ ^[1-9][0-9]{0,3}$ ]] || keep_days=180

EXPECTED="${CONTAINERS[*]}" FIREWALL=$firewall BACKUP_DIR="${BACKUP_DIR:-/var/backups/kira}" KEEP_DAYS=$keep_days \
DATA=$DATA KIRA_DIR=$KIRA_DIR python3 -I - <<'PY'
import datetime, glob, json, os, re, shutil, subprocess

DATA, KIRA = os.environ["DATA"], os.environ["KIRA_DIR"]
now = datetime.datetime.now(datetime.timezone.utc)


def run(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


# containers of all stacks
containers = []
ids = run("docker", "ps", "-aq").split()
fmt = "{{.Name}}|{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.State.StartedAt}}|{{.RestartCount}}|{{.Config.Image}}"
for line in (run("docker", "inspect", "-f", fmt, *ids) if ids else "").splitlines():
    parts = line.split("|")
    if len(parts) == 6:
        containers.append({"name": parts[0].lstrip("/"), "state": parts[1], "health": parts[2], "started": parts[3],
                           "restarts": int(parts[4] or 0), "image": parts[5]})
containers.sort(key=lambda c: c["name"])

# disk: the mounts of /, Docker's data and the backups (each mount once)
disk, seen = [], set()
docker_root = run("docker", "info", "-f", "{{.DockerRootDir}}").strip() or "/var/lib/docker"
for path in ("/", docker_root, os.environ["BACKUP_DIR"]):
    if not os.path.isdir(path):
        continue
    dev = os.stat(path).st_dev
    if dev in seen:
        continue
    seen.add(dev)
    use = shutil.disk_usage(path)
    disk.append({"mount": path, "total": use.total, "used": use.used})

mem = {}
for line in open("/proc/meminfo", encoding="ascii"):
    key, _, value = line.partition(":")
    if key in ("MemTotal", "MemAvailable"):
        mem["total" if key == "MemTotal" else "available"] = int(value.split()[0]) * 1024

# backups: one folder per run (backup.sh)
backup = {}
runs = sorted(d for d in glob.glob(os.path.join(os.environ["BACKUP_DIR"], "*")) if os.path.isdir(d))
if runs:
    last = runs[-1]
    size = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(last) for f in fs)
    backup = {"last": datetime.datetime.fromtimestamp(os.path.getmtime(last), datetime.timezone.utc).isoformat(timespec="seconds"),
              "size": size, "count": len(runs)}

# switches (no secrets, no addresses of other systems) and versions
SHOW = {"KIRA_DOMAIN", "KIRA_LANGUAGE", "PRIVACY_GUARD", "GUARD_MODE", "GUARD_TEST", "GUARD_PRIVACY_LEVEL",
        "GUARD_SAFETY_LEVEL", "ONYX_ENABLED", "DOCS_ENABLED", "CODE_INTERPRETER", "IMAGE_GENERATION", "SPEECH",
        "AGENT_GROUPS", "AGENT_BUILDER", "SEND_USER_HEADERS", "LOG_CHAT_CONTENT", "CHAT_RETENTION",
        "TEMP_CHAT_RETENTION", "BIFROST_LOG_RETENTION", "SLACK", "UPTIME_KUMA", "TERMS_ENABLED", "LAN_BLOCK",
        "AZURE_DEPLOYMENTS"}


def env_file(path, wanted):
    out = {}
    try:
        for line in open(path, encoding="utf-8"):
            m = re.match(r"^([A-Z0-9_]+)=(.*)$", line.strip())
            if m and wanted(m.group(1)):
                out[m.group(1)] = m.group(2).strip().strip('"')
    except OSError:
        pass
    return out


setup = env_file(os.path.join(KIRA, "env", "setup.env"), SHOW.__contains__)
versions = {}
for path in sorted(glob.glob("/opt/*/env/versions.env")):
    versions.update(env_file(path, lambda k: k.endswith("_TAG") or k == "CODEAPI_VERSION"))

status = {"time": now.isoformat(timespec="seconds"), "host": os.uname().nodename, "containers": containers,
          "expected": os.environ["EXPECTED"].split(), "disk": disk, "memory": mem,
          "load": [float(x) for x in open("/proc/loadavg", encoding="ascii").read().split()[:3]],
          "cpus": os.cpu_count(), "backup": backup, "firewall": json.loads(os.environ["FIREWALL"]),
          "setup": setup, "versions": versions}
write(os.path.join(DATA, "status.json"), json.dumps(status, ensure_ascii=False))

# what the interface may edit (agents, groups, model names, model mapping) – it has no access to /opt itself
def text(path, limit=300000):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read(limit)
    except (OSError, UnicodeDecodeError):
        return None


agents_dir = os.path.join(KIRA, "agents")
agents = []
for path in sorted(glob.glob(os.path.join(agents_dir, "[0-9][0-9]-*.env"))):
    stem = os.path.basename(path)[:-4]
    agents.append({"file": stem, "env": env_file(path, lambda k: True), "md": text(os.path.join(agents_dir, stem + ".md")),
                   "md_en": text(os.path.join(agents_dir, stem + ".en.md"))})
allowed = set()
access = {"keys": [], "budgets": []}      # virtual keys and their budgets for the page "Access and budgets" – never a key itself
try:
    gov = json.load(open("/opt/bifrost/config/bifrost.json", encoding="utf-8")).get("governance", {})
    for vk in gov.get("virtual_keys", []):
        models = sorted(f"{pc.get('provider')}/{m}" for pc in vk.get("provider_configs", []) for m in pc.get("allowed_models", []))
        if vk.get("id") == "vk-librechat":
            allowed |= set(models)
        access["keys"].append({"id": str(vk.get("id", "")), "name": str(vk.get("name", "")), "description": str(vk.get("description", "")),
                               "external": str(vk.get("value", "")).startswith("env.VK_EXT_"), "models": models})
    for b in gov.get("budgets", []):
        access["budgets"].append({"id": str(b.get("id", "")), "key": str(b.get("virtual_key_id", "")),
                                  "limit": b.get("max_limit"), "reset": str(b.get("reset_duration", ""))})
except (OSError, ValueError):
    pass
config = {"time": now.isoformat(timespec="seconds"), "agents": agents,
          "icons": sorted(os.path.basename(p) for ext in ("svg", "png", "webp", "jpg")
                          for p in glob.glob(os.path.join(agents_dir, "*." + ext))),
          "groups": text(os.path.join(agents_dir, "groups.env")),
          "groups_template": text(os.path.join(agents_dir, "groups.env.example")),
          "models": env_file(os.path.join(KIRA, "models.env"), lambda k: True),
          "models_own": env_file(os.path.join(KIRA, "env", "models.env"), lambda k: True),
          "mapping": env_file(os.path.join(KIRA, "env", "setup.env"),
                              {"MODEL_FALLBACKS", "MODEL_REPLACEMENTS", "AZURE_FALLBACK_OUT"}.__contains__),
          "allowed_models": sorted(allowed), "access": access}
# the icons themselves, so the interface can show them (small files only, 2 MB in total)
import base64
config["icon_files"], total = {}, 0
for name in config["icons"]:
    try:
        data = open(os.path.join(agents_dir, name), "rb").read()
    except OSError:
        continue
    if len(data) <= 256 * 1024 and total + len(data) <= 2 * 1024 * 1024:
        config["icon_files"][name] = base64.b64encode(data).decode()
        total += len(data)
# all settings of the schema (admin/app/kiraadmin/settings.json) with their current values – no secrets: of those
# only whether one is stored
try:
    schema = json.load(open("/opt/admin/app/kiraadmin/settings.json", encoding="utf-8"))
    keys = {f["key"] for s in schema["sections"] for f in s["fields"]}
    config["settings"] = env_file(os.path.join(KIRA, "env", "setup.env"), keys.__contains__)
    config["protected_editable"] = env_file(os.path.join(KIRA, "env", "setup.env"),
                                            "ADMIN_EDIT_PROTECTED".__eq__).get("ADMIN_EDIT_PROTECTED") == "true"
    config["secrets_set"] = sorted(s["id"] for s in schema["secrets"] if s.get("file")
                                   and env_file(os.path.join("/opt", s["file"]), s["key"].__eq__).get(s["key"]))
except (OSError, ValueError, KeyError):
    pass
write(os.path.join(DATA, "config.json"), json.dumps(config, ensure_ascii=False))

# privacy guard: new decisions since the last run. Docker prefixes every line with its time, always in the form
# 2026-11-29T12:00:01.123456789Z – times in this form can be compared as text
def stamp(ts):
    return ts.strftime("%Y-%m-%dT%H:%M:%S.000000000Z")


events_file, mark_file = os.path.join(DATA, "guard-events.jsonl"), os.path.join(DATA, ".guard-since")
try:
    since = open(mark_file, encoding="ascii").read().strip()
except OSError:
    since = stamp(now - datetime.timedelta(days=int(os.environ["KEEP_DAYS"])))
if setup.get("PRIVACY_GUARD") == "true":
    new, last = [], since
    try:
        logs = subprocess.run(["docker", "logs", "-t", "--since", since, "bifrost"], capture_output=True, text=True,
                              timeout=120)
        lines = (logs.stdout + logs.stderr).splitlines()
    except (OSError, subprocess.SubprocessError):
        lines = []
    for line in lines:
        m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{9}Z)\s.*?privacy-guard (mode=\S+ decision=.*)$", line)
        if not m or m.group(1) <= since:
            continue
        f = dict(re.findall(r"(\w+)=([^\s\"}]+)", m.group(2)))   # the line may sit inside a JSON log entry
        lst = lambda k: [c for c in f.get(k, "-").split(",") if c and c != "-"]
        cats = lst("categories")
        if f.get("decision") == "local":       # safety findings answered locally by the strictness (as privacy-report.sh)
            cats += [c for c in lst("safety_categories") if c not in lst("safety_below") and c not in cats]
        new.append({"ts": m.group(1), "mode": f.get("mode", ""), "decision": f.get("decision", ""),
                    "endpoint": f.get("endpoint", ""), "categories": cats, "below": lst("below"), "docs": lst("docs"),
                    "safety_below": lst("safety_below"), "failed": f.get("failed") == "true",
                    "ms": int(f["ms"]) if f.get("ms", "").isdigit() else None})
        last = max(last, m.group(1))
    if new:
        with open(events_file, "a", encoding="utf-8") as fh:
            fh.writelines(json.dumps(ev, ensure_ascii=False) + "\n" for ev in sorted(new, key=lambda ev: ev["ts"]))
        os.chmod(events_file, 0o644)
        write(mark_file, last)
# once a day: drop decisions older than ADMIN_GUARD_DAYS
if now.hour == 3 and now.minute < 2 and os.path.exists(events_file):
    limit = stamp(now - datetime.timedelta(days=int(os.environ["KEEP_DAYS"])))
    keep = [ln for ln in open(events_file, encoding="utf-8") if ln[8:38] >= limit]   # {"ts": "<time as Docker writes it>
    write(events_file, "".join(keep))
PY
