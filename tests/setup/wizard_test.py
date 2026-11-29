#!/usr/bin/env python3
"""Drives the installation in the browser (kira/scripts/install-wizard.py) on a fresh /opt, like a person would:
code, every step, start – and checks that setup.sh --apply runs through without a question. Called by
run-profiles.sh (KIRA_NO_START=1: nothing is started). All values are invented."""
import http.client
import os
import re
import subprocess
import sys
import time
import urllib.parse

PORT, CODE = 8799, "test-code-1"
env = dict(os.environ, KIRA_WIZARD_PORT=str(PORT), KIRA_WIZARD_CODE=CODE, KIRA_NO_START="1")
proc = subprocess.Popen([sys.executable, "-I", "/opt/kira/scripts/install-wizard.py"], env=env, stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT, text=True)
cookie = {}


def call(method, path, form=None, host="localhost"):
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    headers = {"Host": f"{host}:{PORT}"}
    if cookie:
        headers["Cookie"] = "kira_install=" + cookie["v"]
    body = None
    if form is not None:
        body = urllib.parse.urlencode(form)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    conn.request(method, path, body=body, headers=headers)
    res = conn.getresponse()
    text = res.read().decode("utf-8", "replace")
    setc = res.getheader("Set-Cookie") or ""
    m = re.search(r"kira_install=([A-Za-z0-9_-]+)", setc)
    if m:
        cookie["v"] = m.group(1)
    return res.status, res.getheader("Location"), text


def fail(msg):
    proc.terminate()
    print("WIZARD TEST FAILED:", msg)
    sys.exit(1)


for _ in range(50):
    try:
        call("GET", "/")
        break
    except OSError:
        time.sleep(0.2)
else:
    fail("server did not start")

if call("GET", "/", host="evil.example.com")[0] != 403:
    fail("a foreign Host header was accepted")
status, _, text = call("GET", "/step/basics")
if "name=\"code\"" not in text:
    fail("a step was shown without the code")
if "stimmt nicht" not in call("POST", "/login", {"code": "wrong"})[2]:
    fail("a wrong code was accepted")
if call("POST", "/login", {"code": CODE})[0] != 303 or not cookie:
    fail("the right code was refused")
token = re.search(r'name="csrf" value="([0-9a-f]+)"', call("GET", "/step/basics")[2]).group(1)
if call("POST", "/step/basics", {"KIRA_DOMAIN": "kira.example.de"})[0] != 403:
    fail("a form without token was accepted")

STEPS = [
    ("basics", {"KIRA_DOMAIN": "kira.example.de", "KIRA_LANGUAGE": "de", "ACME_EMAIL": "it@example.de", "KEYCLOAK_INTERNAL_IP": "192.168.50.99"}),
    ("keycloak", {"secret_ISSUER": "https://id.example.com/realms/kira", "secret_CLIENT_ID": "kira", "secret_CLIENT_SECRET": "not-a-real-secret"}),
    ("use", {"LOGIN_DURATION": "12h", "AGENT_GROUPS": "true", "MESSAGE_LIMIT": "30", "CHAT_RETENTION": "90d", "UPLOAD_MAX_MB": "20"}),
    ("features", {"IMAGE_GENERATION": "true", "IMAGE_MODEL": "openai/gpt-image-2", "SPEECH": "true", "STT_MODEL": "gpt-transcribe"}),
    ("providers", {"secret_ANTHROPIC": "sk-ant-api03-TESTTESTTEST", "secret_OPENAI": "sk-proj-TESTTEST", "BIFROST_UI_DOMAIN": "bifrost.example.de",
                   "BIFROST_UI_ALLOWED_IPS": "192.168.50.0/24", "BIFROST_LOG_RETENTION": "30d"}),
    ("privacy", {"LAN_BLOCK": "true", "SEND_USER_HEADERS": "true"}),
    ("guard", {"PRIVACY_GUARD": "true", "GUARD_TEST": "true", "GUARD_TEST_BUDGET_1D": "3", "GUARD_TEST_BUDGET_1M": "30", "GUARD_MODE": "inform",
               "GUARD_PRIVACY_LEVEL": "7"}),
    ("onyx", {"ONYX_ENABLED": "true", "ONYX_DOMAIN": "onyx.example.de", "ONYX_ALLOWED_IPS": "192.168.50.0/24"}),
    ("docs", {"DOCS_ENABLED": "true", "DOCS_NAS_HOST": "192.168.50.20", "DOCS_NAS_SHARE": "kira-docs", "DOCS_NAS_USER": "svc-kira", "DOCS_VISION": "true",
              "DOCS_VISION_MODE": "cloud", "DOCS_BUDGET_1D": "3", "DOCS_BUDGET_1M": "30", "secret_NAS_PW": "nas-pass-123",
              "secret_DOCS_CLIENT_SECRET": "docs-secret-1"}),
    ("site", {"SITE_ENABLED": "true", "SITE_DOMAIN": "example.de", "SITE_IMPRINT_URL": "https://example.de/impressum"}),
    ("admin", {"ADMIN_ENABLED": "true", "ADMIN_DOMAIN": "admin.example.de", "ADMIN_ALLOWED_IPS": "192.168.50.0/24", "ADMIN_UI_GROUP": "kirahub-admins", "secret_A_CLIENT_SECRET": "admin-secret-1"}),
    ("monitoring", {"SLACK": "true", "secret_SLACK_URL": "https://hooks.slack.com/services/T0/B0/xyz"}),
    ("budgets", {"b_B_LC_5H": "5", "b_B_LC_1W": "10", "b_B_LC_1M": "50,5", "b_ONYX_B1D": "2", "b_ONYX_B1M": "10"}),
]
# wrong input is refused and named
status, _, text = call("POST", "/step/basics", {"csrf": token, "KIRA_DOMAIN": "https://kira", "ACME_EMAIL": ""})
if status != 200 or "Hostname" not in text or "fehlt" not in text:
    fail("wrong input in the first step was not refused")
status, _, text = call("POST", "/step/providers", {"csrf": token, "BIFROST_UI_DOMAIN": "bifrost.example.de", "BIFROST_UI_ALLOWED_IPS": "192.168.50.0/24"})
if "Mindestens ein Anbieter" not in text:
    fail("a setup without any provider key was accepted")
if call("POST", "/install", {"csrf": token})[1] != "/summary":
    fail("the installation started before all steps were filled in")
for step, fields in STEPS:
    status, location, text = call("POST", f"/step/{step}", dict(fields, csrf=token))
    if status != 303:
        fail(f"step {step}: " + " | ".join(re.findall(r'note-critical">([^<]*)', text)))
summary = call("GET", "/summary")[2]
if "sk-ant-api03" in summary or "nas-pass-123" in summary or "Installation starten" not in summary:
    fail("the summary shows a secret or no start button")
call("POST", "/install", {"csrf": token})
for _ in range(600):
    text = call("GET", "/progress")[2]
    if "läuft" not in text:
        break
    time.sleep(1)
if "KIRA ist eingerichtet" not in text:
    log = re.search(r'<pre class="diff">(.*?)</pre>', text, re.S)
    fail("setup.sh did not finish: " + (log.group(1)[-1500:] if log else text[-500:]))
if "sk-ant-api03" in text or "nas-pass-123" in text or "not-a-real-secret" in text:
    fail("the output shows a secret")
proc.terminate()
setup = open("/opt/kira/env/setup.env").read()
for want in ('KIRA_DOMAIN="kira.example.de"', 'LOGIN_DURATION="12h"', 'GUARD_MODE="inform"', 'ADMIN_DOMAIN="admin.example.de"', 'SLACK="true"'):
    if want not in setup:
        fail(f"{want} is missing in setup.env")
if os.path.exists("/opt/kira/env/.install-answers"):
    fail("the answers file was not removed")
if "sk-ant-api03-TESTTESTTEST" not in open("/opt/bifrost/env/bifrost.env").read():
    fail("the provider key did not reach bifrost.env")
if "ADMIN_GROUPS=kirahub-admins\n" not in open("/opt/admin/env/admin-web.env").read():
    fail("the admin interface did not get its own group")
if not os.path.isfile("/opt/kira/config/librechat.yaml") or not os.path.isfile("/opt/caddy/config/sites/admin.caddy"):
    fail("configuration files are missing")
page = open("/opt/site/public/index.html", encoding="utf-8").read() if os.path.isfile("/opt/site/public/index.html") else ""
if 'href="https://kira.example.de"' not in page or "example.de/impressum" not in page or not os.path.isfile("/opt/caddy/config/sites/site.caddy"):
    fail("the product page was not built or its site is missing")
print("wizard ok")
