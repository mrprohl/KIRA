#!/usr/bin/env python3
# ============================================================================
# site-build.py – builds the product page (stack "site") from /opt/site/src into /opt/site/public.
#
#   python3 -I site-build.py <src> <out>      called by setup.sh; values from the environment:
#     SITE_CHAT_URL     https://<KIRA domain> – target of "Log in" (fixed here, the page has no redirect of its own)
#     SITE_IMPRINT_URL  optional – without it the link "Imprint" is left out
#     SITE_PRIVACY_URL  optional – without it the link "Privacy policy" is left out
#     SITE_REPO_URL     optional – default: the public repository
#
# The page is static: no script, no form, no cookie. Placeholders {{NAME}} are replaced by the checked and escaped
# value; <!--if:NAME-->…<!--end--> stays only if NAME is set. Files in <out> that are not in <src> are removed, the
# directory itself stays (Caddy mounts it).
# ============================================================================
import html
import os
import re
import shutil
import sys

URL = re.compile(r"https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/?#&=%+@:,;-]*)?")
NAMES = ("CHAT_URL", "IMPRINT_URL", "PRIVACY_URL", "REPO_URL")
DEFAULTS = {"REPO_URL": "https://github.com/mrprohl/KIRA"}
TEXT = (".html", ".css", ".txt", ".svg", ".webmanifest")


def values():
    out = {}
    for name in NAMES:
        value = os.environ.get("SITE_" + name, "").strip() or DEFAULTS.get(name, "")
        if value and not URL.fullmatch(value):
            sys.exit(f"site-build.py: SITE_{name} must be an address with https:// (no quotes, spaces or angle brackets).")
        out[name] = value
    if not out["CHAT_URL"]:
        sys.exit("site-build.py: SITE_CHAT_URL is missing.")
    return out


def render(text, vals):
    text = re.sub(r"<!--if:([A-Z_]+)-->(.*?)<!--end-->\n?", lambda m: m.group(2) + "\n" if vals.get(m.group(1)) else "", text, flags=re.S)
    text = re.sub(r"\{\{([A-Z_]+)\}\}", lambda m: html.escape(vals[m.group(1)], quote=True), text)
    return text


def main():
    if len(sys.argv) != 3:
        sys.exit("usage: site-build.py <src> <out>")
    src, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    vals = values()
    wanted = set()
    for base, _dirs, files in os.walk(src):
        for name in files:
            path = os.path.join(base, name)
            rel = os.path.relpath(path, src)
            if os.path.islink(path) or rel.startswith("."):
                continue
            wanted.add(rel)
            target = os.path.join(out, rel)
            os.makedirs(os.path.dirname(target), mode=0o755, exist_ok=True)
            if name.endswith(".html"):
                with open(path, encoding="utf-8") as fh:
                    data = render(fh.read(), vals)
                if "{{" in data or "<!--if:" in data:
                    sys.exit(f"site-build.py: {rel} has a placeholder this script does not know.")
                with open(target + ".tmp", "w", encoding="utf-8") as fh:
                    fh.write(data)
                os.replace(target + ".tmp", target)
            else:
                shutil.copyfile(path, target + ".tmp")
                os.replace(target + ".tmp", target)
            os.chmod(target, 0o644)
    for base, dirs, files in os.walk(out, topdown=False):
        for name in files:
            if os.path.relpath(os.path.join(base, name), out) not in wanted:
                os.remove(os.path.join(base, name))
        for name in dirs:
            path = os.path.join(base, name)
            if not os.listdir(path):
                os.rmdir(path)
            else:
                os.chmod(path, 0o755)
    os.chmod(out, 0o755)


if __name__ == "__main__":
    main()
