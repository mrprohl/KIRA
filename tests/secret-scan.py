#!/usr/bin/env python3
"""
secret-scan.py – refuses a tree that contains something that looks like a real secret.

    python3 tests/secret-scan.py [folder]        (default: the repository)

Looks for API keys of the providers (Anthropic, OpenAI, Bifrost virtual keys, GitHub, Slack), Slack webhook URLs,
private keys and assignments like PASSWORD=/SECRET=/TOKEN=/API_KEY= with a long random value. Test values in this
repository are short or plainly fake on purpose (sk-ant-api03-TESTTESTTEST, not-a-real-secret) and are not reported.
Used by tools/make-public.py (before publishing) and the CI. Exit 1 with a list of hits, 0 if nothing was found.
A false alarm: change the example value (shorter, or with "example"/"test" in it) – never add an exception for a
real key, rotate it instead.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {".git", "node_modules", "__pycache__"}
SKIP_REL = {os.path.join("tests", "out"), os.path.join("codeinterpreter", "src")}   # test logs, cloned sources
PATTERNS = [
    ("Anthropic API key", r"sk-ant-[A-Za-z0-9_-]{32,}"),
    ("OpenAI API key", r"sk-(proj|svcacct|admin)-[A-Za-z0-9_-]{32,}"),
    ("OpenAI API key (old form)", r"\bsk-[A-Za-z0-9]{40,}"),
    ("Bifrost virtual key", r"sk-bf-[A-Za-z0-9]{20,}"),
    ("GitHub token", r"\b(ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{30,}"),
    ("Slack token", r"\bxox[abpr]-[A-Za-z0-9-]{20,}"),
    ("Slack webhook", r"hooks\.slack\.com/services/T[A-Z0-9]{6,}/B[A-Z0-9]{6,}/[A-Za-z0-9]{16,}"),
    ("private key", r"^\s*-----BEGIN [A-Z ]*PRIVATE KEY-----\s*$"),     # a key file, not a mention in code
    ("secret assignment", r"\b[A-Z0-9_]*(SECRET|PASSWORD|PASSWD|TOKEN|API_KEY|PRIVATE_KEY)[A-Z0-9_]*\s*[=:]\s*[\"']?"
                          r"(?![\"']?\$)(?=[A-Za-z0-9+/_-]*[0-9])(?=[A-Za-z0-9+/_-]*[A-Za-z])[A-Za-z0-9+/_-]{24,}"),
]
FAKE = re.compile(r"example|test|dummy|placeholder|changeme|abcdefgh|x{8,}|0{8,}|<|\.\.\.|…", re.IGNORECASE)
RE = [(name, re.compile(rx)) for name, rx in PATTERNS]


def scan(root):
    hits = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and os.path.relpath(os.path.join(base, d), root) not in SKIP_REL]
        for f in files:
            path = os.path.join(base, f)
            try:
                with open(path, encoding="utf-8") as fh:
                    lines = fh.readlines()
            except (UnicodeDecodeError, OSError):
                continue                                   # binary file (images)
            for no, line in enumerate(lines, 1):
                for name, rx in RE:
                    m = rx.search(line)
                    if m and not FAKE.search(m.group(0)):
                        hits.append(f"{os.path.relpath(path, root)}:{no}: {name}: {m.group(0)[:12]}…")
    return hits


def main():
    root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ROOT)
    hits = scan(root)
    if hits:
        print("Error: possible secrets found (rotate real keys, then remove them):", *hits, sep="\n  ")
        sys.exit(1)
    print(f"No secrets found in {root}.")


if __name__ == "__main__":
    main()
