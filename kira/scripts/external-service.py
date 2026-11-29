#!/usr/bin/env python3
# ============================================================================
# external-service.py – access for another program (automation, own scripts) to the models via the LLM API:
# one virtual key per service with its own budget. setup.sh asks for such services only at the first installation
# on the console; this script adds, lists and removes them afterwards.
#
#   python3 -I /opt/kira/scripts/external-service.py list
#   python3 -I /opt/kira/scripts/external-service.py add <name> <USD per day> <USD per month> [--key sk-bf-…]
#   python3 -I /opt/kira/scripts/external-service.py remove <name>
# The admin interface does the same on the page "Access and budgets" (admin-apply.py uses the functions below).
#
# add     writes VK_EXT_<NAME> to /opt/bifrost/env/bifrost.env (a new key, or --key to keep the one a service has),
#         adds the virtual key vk-<name> with a budget per day and month and 60 requests per minute to
#         /opt/bifrost/config/bifrost.json (models: EXTERNAL_MODELS in kira/models.env) and restarts Bifrost.
#         The key is shown once – afterwards: grep ^VK_EXT_<NAME> /opt/bifrost/env/bifrost.env
#         (--key puts the key into the shell history – clear that line afterwards, or let the script make a new one)
# remove  takes key, budgets and rate limit out again and restarts Bifrost; the service is refused from then on.
#
# The service calls https://<LLM_API_DOMAIN>/v1/… with "Authorization: Bearer <key>" from an address in
# LLM_API_ALLOWED_IPS (both in env/setup.env; setup.sh asks for them). Run as root.
# ============================================================================
import json
import os
import re
import secrets
import subprocess
import sys

KIRA = os.environ.get("KIRA_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIFROST = os.environ.get("BIFROST_DIR") or os.path.join(os.path.dirname(KIRA), "bifrost")
ENV = os.path.join(BIFROST, "env", "bifrost.env")
CONF = os.path.join(BIFROST, "config", "bifrost.json")
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")
RESERVED = {"librechat", "librechat-exempt", "onyx", "guard", "docs"}
MONEY = re.compile(r"[0-9]{1,6}([.][0-9]{1,2})?")
KEY = re.compile(r"sk-bf-[A-Za-z0-9_-]{16,128}")


def new_key():
    return "sk-bf-" + secrets.token_hex(24)


def die(text):
    sys.exit(f"external-service.py: {text}")


def env_file(path):
    out = {}
    try:
        for line in open(path, encoding="utf-8"):
            m = re.match(r'^([A-Z0-9_]+)="?([^"\n]*)"?\s*$', line)
            if m:
                out[m.group(1)] = m.group(2)
    except OSError:
        pass
    return out


def model(key):
    own = env_file(os.path.join(KIRA, "env", "models.env")).get(key)
    return own or env_file(os.path.join(KIRA, "models.env")).get(key) or die(f"{key} is missing in {KIRA}/models.env.")


def load():
    try:
        with open(CONF, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as err:
        die(f"{CONF} cannot be read ({err}) – run bash {KIRA}/setup.sh first.")


def save(cfg):
    tmp = CONF + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.chmod(tmp, os.stat(CONF).st_mode & 0o777)
    os.replace(tmp, CONF)


def env_name(name):
    return "VK_EXT_" + name.upper().replace("-", "_")


def write_env(lines):
    tmp = ENV + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.writelines(lines)
    os.replace(tmp, ENV)


def restart():
    """Bifrost reads bifrost.env only when the container is created – recreate it (that loads bifrost.json too)."""
    if os.environ.get("KIRA_NO_START") == "1":
        return
    running = subprocess.run(["docker", "ps", "-q", "-f", "name=^bifrost$"], capture_output=True, text=True)   # noqa: S603,S607
    if running.returncode == 0 and running.stdout.strip():
        done = subprocess.run(["docker", "compose", "-f", os.path.join(BIFROST, "docker-compose.yml"), "up", "-d",      # noqa: S603,S607
                               "--force-recreate", "bifrost"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("Bifrost restarted." if done.returncode == 0 else f"Bifrost could not be restarted – run bash {KIRA}/setup.sh.")
    else:
        print("Bifrost is not running – the change applies when it starts.")


def services(cfg):
    gov = cfg.get("governance", {})
    budgets = gov.get("budgets", [])
    out = []
    for vk in gov.get("virtual_keys", []):
        value = vk.get("value", "")
        if not value.startswith("env.VK_EXT_"):
            continue
        limit = {b.get("reset_duration"): b.get("max_limit") for b in budgets if b.get("virtual_key_id") == vk.get("id")}
        out.append((vk.get("name", ""), value[4:], limit.get("1d"), limit.get("1M")))
    return out


def cmd_list():
    rows = services(load())
    if not rows:
        print("No external service. Add one: external-service.py add <name> <USD per day> <USD per month>")
        return
    print(f"{'service':<24} {'USD/day':>9} {'USD/month':>10}  key in bifrost.env")
    for name, env, day, month in rows:
        print(f"{name:<24} {day if day is not None else '-':>9} {month if month is not None else '-':>10}  {env}")


def add_service(cfg, have, name, day, month, key, external_models):
    """Adds the service to cfg (bifrost.json as a dict). have: the lines of bifrost.env as {name: value}.
    Returns the name of its line in bifrost.env; raises ValueError with the reason."""
    if not NAME.fullmatch(name):
        raise ValueError("the name may only contain letters a-z, digits and hyphens (at most 31 characters).")
    if name in RESERVED:
        raise ValueError(f"the name {name} is used by KIRA itself.")
    for value, what in ((day, "per day"), (month, "per month")):
        if not MONEY.fullmatch(value):
            raise ValueError(f"the budget {what} must be an amount in USD like 5 or 7.5.")
    if float(month) < float(day):
        raise ValueError("the budget per month is smaller than the budget per day.")
    if not KEY.fullmatch(key):
        raise ValueError("the key must be a virtual key of the form sk-bf-… (letters, digits, - and _).")
    gov = cfg.setdefault("governance", {})
    if any(vk.get("id") == f"vk-{name}" or vk.get("name") == name for vk in gov.get("virtual_keys", [])):
        raise ValueError(f"there is already a virtual key for {name}.")
    env = env_name(name)
    if env in have:
        raise ValueError(f"{env} already exists in bifrost.env – remove that line first or choose another name.")
    if key in have.values():
        raise ValueError("this key already belongs to another service – each service needs its own.")
    wanted = {}
    for m in external_models.split():
        prov, _, short = m.partition("/")
        wanted.setdefault(prov, []).append(short)
    configs = [{"provider": p, "weight": 1, "key_ids": ["*"], "allowed_models": ms}
               for p, ms in wanted.items() if cfg.get("providers", {}).get(p, {}).get("keys")]
    if not configs:
        raise ValueError("none of the providers of EXTERNAL_MODELS (kira/models.env) has a key in bifrost.json.")
    gov.setdefault("budgets", []).extend([
        {"id": f"budget-{name}-1d", "max_limit": float(day), "reset_duration": "1d", "virtual_key_id": f"vk-{name}"},
        {"id": f"budget-{name}-1M", "max_limit": float(month), "reset_duration": "1M", "virtual_key_id": f"vk-{name}"}])
    gov.setdefault("rate_limits", []).append({"id": f"rl-{name}", "request_max_limit": 60, "request_reset_duration": "1m"})
    gov.setdefault("virtual_keys", []).append({
        "id": f"vk-{name}", "name": name, "description": f"External service {name} via the LLM API", "value": f"env.{env}",
        "is_active": True, "calendar_aligned": True, "provider_configs": configs, "rate_limit_id": f"rl-{name}"})
    return env


def remove_service(cfg, name):
    """Takes the service out of cfg; returns the name of its line in bifrost.env. ValueError if there is none."""
    gov = cfg.get("governance", {})
    vk = next((v for v in gov.get("virtual_keys", []) if v.get("name") == name and v.get("value", "").startswith("env.VK_EXT_")), None)
    if not vk:
        raise ValueError(f"there is no external service {name}.")
    gov["virtual_keys"] = [v for v in gov["virtual_keys"] if v is not vk]
    gov["budgets"] = [b for b in gov.get("budgets", []) if b.get("virtual_key_id") != vk["id"]]
    gov["rate_limits"] = [r for r in gov.get("rate_limits", []) if r.get("id") != vk.get("rate_limit_id")]
    if not gov["rate_limits"]:
        del gov["rate_limits"]
    return vk["value"][4:]


def set_budget(cfg, budget_id, limit):
    """New upper limit (USD) of an existing budget. ValueError if the budget does not exist or the amount is no amount."""
    if not MONEY.fullmatch(limit) or float(limit) <= 0:
        raise ValueError("a budget must be an amount in USD above 0, like 5 or 7.5.")
    for b in cfg.get("governance", {}).get("budgets", []):
        if b.get("id") == budget_id:
            b["max_limit"] = float(limit)
            return
    raise ValueError(f"there is no budget {budget_id}.")


def cmd_add(name, day, month, key):
    name = name.lower().replace(" ", "-").replace("_", "-")
    cfg = load()
    key = key or new_key()
    try:
        env = add_service(cfg, env_file(ENV), name, day, month, key, model("EXTERNAL_MODELS"))
    except ValueError as err:
        die(str(err))
    with open(ENV, encoding="utf-8") as fh:
        lines = fh.readlines()
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    write_env(lines + [f"{env}={key}\n"])
    save(cfg)
    configs = cfg["governance"]["virtual_keys"][-1]["provider_configs"]
    setup = env_file(os.path.join(KIRA, "env", "setup.env"))
    domain = setup.get("LLM_API_DOMAIN", "")
    print(f"Service {name} added: {day} USD per day, {month} USD per month, 60 requests per minute.")
    print(f"Models: {', '.join(p['provider'] + '/' + m for p in configs for m in p['allowed_models'])}")
    print(f"Key (shown once, later: grep ^{env} {ENV}):\n  {key}")
    if domain:
        print(f"Address: https://{domain}/v1 – only from {setup.get('LLM_API_ALLOWED_IPS') or 'the allowed IPs (LLM_API_ALLOWED_IPS)'}.")
    else:
        print(f"There is no domain for the LLM API yet (LLM_API_DOMAIN) – set it and the allowed IPs with bash {KIRA}/setup.sh.")
    restart()


def cmd_remove(name):
    cfg = load()
    try:
        env = remove_service(cfg, name)
    except ValueError as err:
        die(str(err))
    save(cfg)
    with open(ENV, encoding="utf-8") as fh:
        write_env([line for line in fh if not line.startswith(env + "=")])
    print(f"Service {name} removed – its key is refused from now on.")
    restart()


def main():
    args = sys.argv[1:]
    if args[:1] == ["list"] and len(args) == 1:
        return cmd_list()
    if args[:1] in (["add"], ["remove"]) and os.geteuid() != 0 and not os.environ.get("BIFROST_DIR"):
        die("run as root (sudo).")
    if args[:1] == ["add"] and len(args) in (4, 6) and (len(args) == 4 or args[4] == "--key"):
        return cmd_add(args[1], args[2], args[3], args[5] if len(args) == 6 else "")
    if args[:1] == ["remove"] and len(args) == 2:
        return cmd_remove(args[1])
    sys.exit("usage: external-service.py list | add <name> <USD per day> <USD per month> [--key sk-bf-…] | remove <name>")


if __name__ == "__main__":
    main()
