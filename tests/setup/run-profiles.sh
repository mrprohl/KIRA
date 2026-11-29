#!/usr/bin/env bash
# ============================================================================
# run-profiles.sh – runs setup.sh with the answer profiles of run_setup.py (no container is started).
#
#   sudo KIRA_TEST_OVERWRITE_OPT=yes tests/setup/run-profiles.sh [profile …]
#
# DELETES AND REPLACES /opt/caddy, /opt/bifrost, /opt/kira, /opt/websearch, /opt/onyx, /opt/codeinterpreter and
# /opt/docs, removes the KIRA Docker networks and writes /etc/cron.d/kira – only for a throw-away machine or CI.
# Needs: root, Docker, python3 with pexpect; optional node + `npm ci` in tests/librechat (checks every generated
# librechat.yaml against LibreChat's schema). Logs: tests/out/setup-<profile>.log (not in git).
#
# Profiles (run_setup.py): a name starts from a fresh /opt, "+name" runs on the result of the previous profile
# (second run, update). Default: the list below. Exit 1 if a profile fails.
# ============================================================================
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
OUT=$ROOT/tests/out
STACKS=(caddy bifrost kira websearch onyx codeinterpreter docs)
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
  for n in $(docker network ls --format '{{.Name}}' | grep -E '^(kira-|bifrost-outbound|websearch-outbound|onyx-outbound|docs-)'); do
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
    for s in caddy bifrost kira websearch onyx docs; do
      case $s in
        onyx) grep -q '^ONYX_ENABLED=true' /opt/kira/env/setup.env || continue ;;
        docs) grep -q '^DOCS_ENABLED=true' /opt/kira/env/setup.env || continue ;;
      esac
      docker compose -f "/opt/$s/docker-compose.yml" config -q >> "$log" 2>&1 \
        || result="FAILED (docker compose config of /opt/$s)"
    done
  fi
  [ "$result" = ok ] || failed=1
  printf '%-14s %s\n' "$name" "$result"
  cp /opt/caddy/config/Caddyfile "$OUT/Caddyfile-$name" 2>/dev/null || true
  cp /opt/bifrost/config/bifrost.json "$OUT/bifrost-$name.json" 2>/dev/null || true
done
[ $failed -eq 0 ] || { echo "At least one profile failed – logs in $OUT." >&2; exit 1; }
