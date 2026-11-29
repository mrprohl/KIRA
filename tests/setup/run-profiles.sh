#!/usr/bin/env bash
# ============================================================================
# run-profiles.sh – runs setup.sh with the answer profiles of run_setup.py (no container is started).
#
#   sudo KIRA_TEST_OVERWRITE_OPT=yes tests/setup/run-profiles.sh [profile …]
#
# DELETES AND REPLACES /opt/caddy, /opt/bifrost, /opt/kira, /opt/websearch, /opt/onyx, /opt/codeinterpreter,
# /opt/docs, /opt/admin and /opt/site, removes the KIRA Docker networks and writes /etc/cron.d/kira – only for a throw-away machine or CI.
# Needs: root, Docker, python3 with pexpect; optional node + `npm ci` in tests/librechat (checks every generated
# librechat.yaml against LibreChat's schema). Logs: tests/out/setup-<profile>.log (not in git).
#
# Profiles (run_setup.py): a name starts from a fresh /opt, "+name" runs on the result of the previous profile
# (second run, update). Default: the list below. Exit 1 if a profile fails.
# ============================================================================
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
OUT=$ROOT/tests/out
STACKS=(caddy bifrost kira websearch onyx codeinterpreter docs admin site)
PROFILES=("$@")
[ ${#PROFILES[@]} -gt 0 ] || PROFILES=(voll +wieder klein guardtest english guardnoslack guardkey guardnoclaude noopenai
                                       noclaude proxycerts azimage guardvision)

[ "${KIRA_TEST_OVERWRITE_OPT:-}" = yes ] || { echo "Refused: this test replaces /opt/<stack> – set KIRA_TEST_OVERWRITE_OPT=yes (throw-away machine or CI only)." >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "Run as root (sudo)." >&2; exit 2; }
docker info >/dev/null 2>&1 || { echo "Docker is not running." >&2; exit 2; }
python3 -c 'import pexpect' 2>/dev/null || { echo "python3 module pexpect missing (pip install pexpect)." >&2; exit 2; }
mkdir -p "$OUT"
# setup.sh asks for the code interpreter only with hardware virtualisation – a dummy device is enough for the questions
[ -e /dev/kvm ] || mknod /dev/kvm c 10 232

reset_opt() {
  local d n
  for d in "${STACKS[@]}"; do
    rm -rf "/opt/$d"
    cp -r "$ROOT/$d" "/opt/$d"
    find "/opt/$d" -name __pycache__ -prune -exec rm -rf {} +
  done
  # the Keycloak client file that kira/keycloak/setup-realm.sh would write (invented values, CRLF line end on purpose)
  mkdir -p /opt/kira/env
  printf '%s\n' "# client kira in the realm kira – test values" "OAUTH_CLIENT_ID=kira" "OAUTH_CLIENT_SECRET=not-a-real-secret" \
    "OPENID_PROVIDER_URL=https://id.example.com/realms/kira/.well-known/openid-configuration" > /opt/kira/env/keycloak-client.env
  printf '\r\n' >> /opt/kira/env/keycloak-client.env
  for n in $(docker network ls --format '{{.Name}}' | grep -E '^(kira-|bifrost-outbound|websearch-outbound|onyx-outbound|docs-|admin-)'); do
    docker network rm "$n" >/dev/null 2>&1 || true
  done
  rm -f /etc/cron.d/kira /etc/systemd/system/kira-egress-firewall.service /opt/kira/agents/groups.env
}

# images setup.sh would build (privacy guard plugin, document services): empty images under the expected tag, so the
# test does not build them (same hash as setup.sh)
fake_images() {
  local h t p
  h=$(cd /opt/bifrost/plugins/privacy-guard && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-10)
  t=$(sed -n 's/^BIFROST_TAG=//p' /opt/bifrost/versions.env.example)
  docker image inspect "kira/bifrost-guard:$t-$h" >/dev/null 2>&1 || tar cf - --files-from /dev/null | docker import - "kira/bifrost-guard:$t-$h" >/dev/null
  p=$(sed -n 's/^PYTHON_IMAGE=//p' /opt/docs/versions.env.example)
  h=$( { (cd /opt/docs/app && find . -type f ! -name '*.pyc' ! -path '*/__pycache__/*' -print0 | sort -z | xargs -0 sha256sum); echo "$p"; } | sha256sum | cut -c1-10)
  docker image inspect "kira/docs:$h" >/dev/null 2>&1 || tar cf - --files-from /dev/null | docker import - "kira/docs:$h" >/dev/null
  p=$(sed -n 's/^PYTHON_IMAGE=//p' /opt/admin/versions.env.example)
  h=$( { (cd /opt/admin/app && find . -type f ! -name '*.pyc' ! -path '*/__pycache__/*' -print0 | sort -z | xargs -0 sha256sum); echo "$p"; } | sha256sum | cut -c1-10)
  docker image inspect "kira/admin:$h" >/dev/null 2>&1 || tar cf - --files-from /dev/null | docker import - "kira/admin:$h" >/dev/null
}

failed=0
for p in "${PROFILES[@]}"; do
  name=${p#+}
  if [ "$p" = "$name" ]; then reset_opt; fi
  fake_images
  log=$OUT/setup-$name.log
  timeout 300 python3 "$ROOT/tests/setup/run_setup.py" "$name" > "$log" 2>&1
  rc=$?
  result="ok"
  [ $rc -eq 0 ] || result="FAILED (exit $rc, $(grep -o '### .* ###' "$log" | tail -1))"
  if [ $rc -eq 0 ] && [ -d "$ROOT/tests/librechat/node_modules" ]; then
    node "$ROOT/tests/librechat/validate.js" /opt/kira/config/librechat.yaml >> "$log" 2>&1 \
      || result="FAILED (librechat.yaml rejected by LibreChat's schema)"
  fi
  # the compose files with the env files setup.sh wrote must be valid for Docker Compose (stacks switched on only)
  if [ $rc -eq 0 ]; then
    for s in caddy bifrost kira websearch onyx docs admin; do
      case $s in
        onyx) grep -q '^ONYX_ENABLED=true' /opt/kira/env/setup.env || continue ;;
        docs) grep -q '^DOCS_ENABLED=true' /opt/kira/env/setup.env || continue ;;
        admin) grep -q '^ADMIN_ENABLED=true' /opt/kira/env/setup.env || continue ;;
      esac
      docker compose -f "/opt/$s/docker-compose.yml" config -q >> "$log" 2>&1 \
        || result="FAILED (docker compose config of /opt/$s)"
    done
  fi
  # admin interface: the collector of the host with a stand-in for docker – state and guard decisions, no duplicates
  if [ $rc -eq 0 ] && grep -q '^ADMIN_ENABLED=true' /opt/kira/env/setup.env && grep -q '^PRIVACY_GUARD=true' /opt/kira/env/setup.env; then
    rm -f /opt/admin/data/guard-events.jsonl /opt/admin/data/.guard-since
    for _ in 1 2; do PATH="$ROOT/tests/setup/stub:$PATH" /opt/kira/scripts/admin-collect.sh >> "$log" 2>&1 || result="FAILED (admin-collect.sh)"; done
    python3 - >> "$log" 2>&1 <<'PYCHECK' || result="FAILED (admin-collect.sh: unexpected output)"
import json
st = json.load(open("/opt/admin/data/status.json"))
assert [c["name"] for c in st["containers"]] == ["bifrost", "librechat"], st["containers"]
assert "admin-web" in st["expected"] and st["setup"]["PRIVACY_GUARD"] == "true"
assert not any("SECRET" in k or "PASSWORD" in k or "KEY" in k for k in st["setup"]), st["setup"]
ev = [json.loads(line) for line in open("/opt/admin/data/guard-events.jsonl")]
assert [(e["decision"], e["categories"], e["ms"]) for e in ev] == [("local", ["iban", "email"], 312), ("refuse", ["Violent"], 200)], ev
PYCHECK
  fi
  # agents per group: several groups per user and GUARD_EXEMPT_GROUP as a switch (puts /opt back as it was)
  # (profiles with Claude and OpenAI only: the check names their endpoints)
  if [ $rc -eq 0 ] && { [ "$name" = voll ] || [ "$name" = wieder ]; } && grep -q '^AGENT_GROUPS="\?true' /opt/kira/env/setup.env \
     && grep -q '^PRIVACY_GUARD="\?true' /opt/kira/env/setup.env; then
    python3 "$ROOT/tests/setup/groups_check.py" "$ROOT" >> "$log" 2>&1 || result="FAILED (agents per group: groups_check.py)"
  fi
  # product page: built with the link to KIRA, and Caddy got its site
  if [ $rc -eq 0 ] && grep -q '^SITE_ENABLED="\?true' /opt/kira/env/setup.env; then
    { grep -q "href=\"https://$(sed -n 's/^KIRA_DOMAIN="\?\([^"]*\)"\?$/\1/p' /opt/kira/env/setup.env)\"" /opt/site/public/index.html \
      && [ -f /opt/site/public/en/index.html ] && grep -q "default-src 'none'" /opt/caddy/config/sites/site.caddy; } >> "$log" 2>&1 \
      || result="FAILED (product page not built or site.caddy missing)"
  fi
  [ "$result" = ok ] || failed=1
  printf '%-14s %s\n' "$name" "$result"
  cp /opt/caddy/config/Caddyfile "$OUT/Caddyfile-$name" 2>/dev/null || true
  cp /opt/bifrost/config/bifrost.json "$OUT/bifrost-$name.json" 2>/dev/null || true
done
# setup.sh --apply (used by the admin interface) must never wait for an answer: on a fresh /opt it stops at once
if [ $# -eq 0 ]; then
  reset_opt
  out=$(timeout 60 bash /opt/kira/setup.sh --apply < /dev/null 2>&1); rc=$?
  if [ $rc -eq 1 ] && grep -q "needs an answer that only the server can give" <<<"$out"; then printf '%-14s %s\n' "--apply" "ok"
  else printf '%-14s %s\n' "--apply" "FAILED (exit $rc – expected a stop at the first question)"; failed=1; fi
  # the installation in the browser (setup.sh --web): every step like a person, then setup.sh --apply without starting
  reset_opt; fake_images
  log=$OUT/setup-web.log; result=ok
  timeout 600 python3 "$ROOT/tests/setup/wizard_test.py" > "$log" 2>&1 || result="FAILED ($(tail -1 "$log" | cut -c1-200))"
  if [ "$result" = ok ] && [ -d "$ROOT/tests/librechat/node_modules" ]; then
    node "$ROOT/tests/librechat/validate.js" /opt/kira/config/librechat.yaml >> "$log" 2>&1 || result="FAILED (librechat.yaml rejected by LibreChat's schema)"
  fi
  if [ "$result" = ok ]; then
    for s in caddy bifrost kira websearch onyx docs admin; do
      docker compose -f "/opt/$s/docker-compose.yml" config -q >> "$log" 2>&1 || result="FAILED (docker compose config of /opt/$s)"
    done
  fi
  [ "$result" = ok ] || failed=1
  printf '%-14s %s\n' "--web" "$result"
fi
[ $failed -eq 0 ] || { echo "At least one profile failed – logs in $OUT." >&2; exit 1; }
