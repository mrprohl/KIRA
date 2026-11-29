#!/usr/bin/env bash
# ============================================================================
# self-test.sh – checks after starting that all services run and can reach each other.
#   /opt/kira/scripts/self-test.sh            containers + connections (costs no tokens)
#   /opt/kira/scripts/self-test.sh --request  additionally a real mini request via Bifrost (SMALL_MODEL, kira/models.env)
# On first start it waits until the containers are "healthy" (Onyx needs up to 15 minutes).
# Exit 0 = all ok, 1 = at least one error.
# ============================================================================
set -uo pipefail
KIRA_DIR=/opt/kira
setup_get() { sed -n "s/^$1=//p" "$KIRA_DIR/env/setup.env" | tail -1 | tr -d '"'; }
env_get()   { sed -n "s/^$2=//p" "$1" | tail -1 | sed 's/^"\(.*\)"$/\1/'; }
# small model for the mini requests: kira/models.env, own value in env/models.env wins
SMALL_MODEL=$( { [ -f "$KIRA_DIR/env/models.env" ] && env_get "$KIRA_DIR/env/models.env" SMALL_MODEL; } || true)
[ -n "$SMALL_MODEL" ] || SMALL_MODEL=$(env_get "$KIRA_DIR/models.env" SMALL_MODEL)

ONYX_ENABLED=$(setup_get ONYX_ENABLED)
DOCS_ENABLED=$(setup_get DOCS_ENABLED)
DOMAIN=$(setup_get KIRA_DOMAIN)
LC_ENV=$KIRA_DIR/env/librechat.env
errors=0
ok()   { printf '  [ ok ] %s\n' "$*"; }
bad()  { printf '  [ERROR] %s\n' "$*"; errors=$((errors + 1)); }
hint() { printf '        -> %s\n' "$*"; }

CONTAINERS=(caddy bifrost bifrost-db librechat librechat-mongodb librechat-meilisearch librechat-rag librechat-vectordb
            searxng firecrawl firecrawl-playwright firecrawl-redis firecrawl-rabbitmq firecrawl-nuq-postgres)
TIMEOUT=420
if [ "$ONYX_ENABLED" = "true" ]; then
  CONTAINERS+=(onyx-api onyx-background onyx-web onyx-mcp onyx-inference-model onyx-indexing-model
               onyx-db onyx-opensearch onyx-cache onyx-nginx)
  TIMEOUT=1200
fi
if [ "$DOCS_ENABLED" = "true" ]; then CONTAINERS+=(docs-sync docs-search docs-download docs-login); fi
ADMIN_ENABLED=$(setup_get ADMIN_ENABLED)
if [ "$ADMIN_ENABLED" = "true" ]; then CONTAINERS+=(admin-web admin-login); fi

state_of() {
  local s
  s=$(docker inspect -f '{{.State.Status}}/{{if .State.Health}}{{.State.Health.Status}}{{else}}no-healthcheck{{end}}' "$1" 2>/dev/null) \
    || s="missing"
  printf '%s' "$s"
}

echo "== Containers (waiting up to $((TIMEOUT / 60)) minutes for \"healthy\") =="
start=$(date +%s)
progress=0
while :; do
  pending=0
  for c in "${CONTAINERS[@]}"; do
    # only wait for containers that are still starting – missing/exited/unhealthy ones are reported below
    case "$(state_of "$c")" in
      running/starting|created/*|restarting/*) pending=$((pending + 1)) ;;
    esac
  done
  [ "$pending" -eq 0 ] && break
  [ $(( $(date +%s) - start )) -ge "$TIMEOUT" ] && break
  printf '\r  %2d containers not ready yet … (%3ss)' "$pending" "$(( $(date +%s) - start ))"
  progress=1
  sleep 10
done
[ "$progress" -eq 1 ] && printf '\r%60s\r' ''
for c in "${CONTAINERS[@]}"; do
  s=$(state_of "$c")
  case "$s" in
    running/healthy|running/no-healthcheck) ok "$c ($s)" ;;
    *) bad "$c ($s)"; hint "docker logs --tail 50 $c" ;;
  esac
done

# HTTP check from inside the LibreChat container (same networks and DNS as in operation)
lc_fetch() {   # lc_fetch <method> <URL> [bearer] [JSON body] – prints "status length" or "ERR message"
  docker exec -i librechat node -e '
    const [m, url, tok, body] = process.argv.slice(1);
    const h = {}; if (tok) h.Authorization = "Bearer " + tok; if (body) h["Content-Type"] = "application/json";
    fetch(url, { method: m, headers: h, body: body || undefined, signal: AbortSignal.timeout(60000) })
      .then(async r => { const t = await r.text(); console.log(r.status + " " + t.length + " " + t.slice(0, 160).replace(/\s+/g, " ")); })
      .catch(e => console.log("ERR " + (e.cause && e.cause.code ? e.cause.code : e.message)));
  ' "$1" "$2" "${3:-}" "${4:-}" 2>&1
}
check_http() {   # check_http <name> <expected regex> <hint> <method> <URL> [bearer] [body]
  local name=$1 expect=$2 tip=$3; shift 3
  local res; res=$(lc_fetch "$@")
  if [[ $res =~ $expect ]]; then ok "$name"; else bad "$name: ${res:0:200}"; hint "$tip"; fi
}

echo "== Connections =="
if [ "$(docker inspect -f '{{.State.Running}}' librechat 2>/dev/null)" != "true" ]; then
  bad "LibreChat is not running – connection tests skipped"; hint "docker logs --tail 80 librechat"
else
  VK=$(env_get "$LC_ENV" BIFROST_API_KEY)
  check_http "LibreChat -> Bifrost (models with vk-librechat)" '^200 ' \
    "docker logs --tail 50 bifrost; is VK_LIBRECHAT in /opt/bifrost/env/bifrost.env = BIFROST_API_KEY?" \
    GET http://bifrost:8080/v1/models "$VK"
  check_http "LibreChat -> RAG API (document search)" '^200 ' "docker logs --tail 50 librechat-rag" \
    GET http://rag_api:8000/health
  check_http "LibreChat -> SearXNG (search returns JSON)" '^200 [0-9]+ \{' \
    "docker logs --tail 50 searxng; 'json' under search.formats in /opt/websearch/searxng/settings.yml?" \
    GET "http://searxng:8080/search?q=wetter&format=json"
  check_http "LibreChat -> Firecrawl (reads example.com)" '^200 .*"success": ?true' \
    "docker logs --tail 80 firecrawl; needs internet (network websearch-outbound)" \
    POST http://firecrawl:3002/v2/scrape "$(env_get "$LC_ENV" FIRECRAWL_API_KEY)" '{"url":"https://example.com","formats":["markdown"]}'
  # branding: the files in the container must be those from /opt/kira/branding (else: restart missing)
  stale=""
  for f in favicon-32x32.png logo.svg; do
    [ "$(sha256sum < "$KIRA_DIR/branding/$f" 2>/dev/null)" = "$(docker exec librechat cat "/app/client/dist/assets/$f" 2>/dev/null | sha256sum)" ] \
      || stale="$stale $f"
  done
  if [ -z "$stale" ]; then ok "Branding (logo, favicon) active"
  else bad "Branding not active:$stale"; hint "docker restart librechat (after replacing files in /opt/kira/branding)"; fi
  # own style sheet (UI_HIDE_EXTRAS): linked into the page at start, same content as config/kira.css
  if docker exec librechat grep -c 'assets/kira.css' /app/client/dist/index.html >/dev/null 2>&1 \
     && [ "$(sha256sum < "$KIRA_DIR/config/kira.css" 2>/dev/null)" = "$(docker exec librechat cat /app/client/dist/assets/kira.css 2>/dev/null | sha256sum)" ]; then
    ok "Own style sheet active (UI_HIDE_EXTRAS=$(env_get "$KIRA_DIR/env/setup.env" UI_HIDE_EXTRAS))"
  else bad "Own style sheet not active"; hint "cd /opt/kira && docker compose up -d librechat (compose.yml with the start command), docker restart librechat"; fi
  ISSUER=$(env_get "$LC_ENV" OPENID_ISSUER)
  check_http "LibreChat -> Keycloak ($ISSUER)" '^200 ' \
    "KEYCLOAK_INTERNAL_IP in env/setup.env, LAN block exception (config/egress.env), firewall of the Keycloak server (443 from this host)" \
    GET "$ISSUER/.well-known/openid-configuration"
  if [ "$ONYX_ENABLED" = "true" ]; then
    # the Onyx web interface is only reachable from Caddy (network kira-proxy-onyx), not from LibreChat
    if docker exec caddy wget -q -T 10 -O /dev/null http://onyx-nginx/nginx-health 2>/dev/null; then ok "Caddy -> Onyx (nginx)"
    else bad "Caddy -> Onyx (nginx)"; hint "docker logs --tail 50 onyx-nginx – network kira-proxy-onyx"; fi
    res=$(lc_fetch GET http://onyx-mcp:8090/)
    if [[ $res == ERR* ]]; then bad "LibreChat -> Onyx MCP: $res"; hint "docker logs --tail 50 onyx-mcp"
    else ok "LibreChat -> Onyx MCP reachable"; fi
    [ -n "$(env_get "$LC_ENV" ONYX_API_KEY)" ] || printf '  [info] ONYX_API_KEY is still missing – agent "Intranet" is hidden (README, section Onyx)\n'
  fi
  if [ "$DOCS_ENABLED" = "true" ]; then
    echo "== Documents (stack docs) =="
    check_http "LibreChat -> docs-search" '^200 ' "docker logs --tail 50 docs-search – network kira-docs" \
      GET http://docs-search:8095/health
    check_http "LibreChat -> docs-search (MCP with DOCS_SEARCH_KEY)" '^200 .*kira-docs' \
      "DOCS_SEARCH_KEY in kira/env/librechat.env and docs/env/docs-search.env must be the same (setup.sh)" \
      POST http://docs-search:8095/mcp "$(env_get "$LC_ENV" DOCS_SEARCH_KEY)" \
      '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}'
    for t in docs-login:4180/ping docs-download:8080/health; do
      if docker exec caddy wget -q -T 10 -O /dev/null "http://$t" 2>/dev/null; then ok "Caddy -> ${t%%/*}"
      else bad "Caddy -> ${t%%/*}"; hint "docker logs --tail 50 ${t%%:*} – network kira-docsweb-login / kira-docsweb-download"; fi
    done
    # without login (and with a forged header) the download must send the browser to the login
    # -k: only the status code of this host's own Caddy is read (with UPSTREAM_PROXY_CERTS its certificate is internal)
    code=$(curl -k -s -o /dev/null -w '%{http_code}' -m 15 --resolve "$DOMAIN:443:127.0.0.1" \
      -H 'X-Auth-Request-Email: test@example.com' -H 'X-Auth-Request-Groups: admin' \
      "https://$DOMAIN/dokumente/test/kira-test-000000000000000000000000" || true)
    case $code in
      302) ok "Download without login -> login (forged headers ignored)" ;;
      000) printf '  [info] download route not testable from this host (certificate/port 443) – open https://%s/dokumente/ in the browser\n' "$DOMAIN" ;;
      *) bad "Download without login answers HTTP $code (expected 302 to the login)"; hint "sites/kira.d/docs.caddy, docker logs --tail 50 docs-login" ;;
    esac
    if st=$(docker exec docs-sync cat /data/status.json 2>/dev/null); then
      python3 -c '
import json, sys
st = json.loads(sys.argv[1])
print("  [info] last sync pass: " + (st.get("finished") or "running"))
for a, s in sorted(st.get("agents", {}).items()):
    line = f"{a}: {s.get("files", 0)} files" + (f" – ERROR {s["error"]}" if s.get("error") else "")
    print("    " + line)
' "$st" || true
      if [ -z "$(env_get /opt/docs/env/docs-sync.env ONYX_ADMIN_KEY)" ]; then
        # expected until the Onyx key with admin rights is entered (INSTALL.md, step 8d) – not an error yet
        printf '  [info] document sync waits for the Onyx key with admin rights (ONYX_ADMIN_KEY) – INSTALL.md step 8d, then setup.sh\n'
      elif grep -q '"error": "[^"]' <<<"$st"; then
        bad "document sync reports errors (above)"; hint "docker logs --tail 80 docs-sync"
      fi
    else
      printf '  [info] no sync pass finished yet – docker logs -f docs-sync\n'
    fi
    stale=""
    for c in docs-sync docs-search docs-download; do
      docker exec "$c" cat /config/docs-agents.json 2>/dev/null | cmp -s - "$KIRA_DIR/config/docs-agents.json" || stale="$stale $c"
    done
    if [ -z "$stale" ]; then ok "document services see the current agents and groups (docs-agents.json)"
    else bad "old agents/groups in:$stale (file replaced after their start)"; hint "docker restart$stale"; fi
    if [ "$(setup_get DOCS_VISION)" = "true" ] && [ "$(setup_get DOCS_VISION_MODE)" = "local" ]; then
      url=$(setup_get DOCS_VISION_URL); url=${url%/}
      res=$(docker exec bifrost sh -c 'wget -q -T 10 -O - --header "Authorization: Bearer $VLLM_API_KEY" "$0/v1/models"' "$url" 2>&1)
      if [[ $res == *'"kira-vision"'* ]]; then ok "Bifrost -> local image model kira-vision ($url)"
      else bad "Bifrost -> local image model kira-vision ($url): ${res:0:150}"
        hint "vLLM there with --served-model-name kira-vision and the same --api-key? Firewall: BIFROST_LAN_DST in config/egress.env"; fi
    fi
    "$KIRA_DIR/scripts/templates-reload.sh" --status >/dev/null \
      || printf '  [info] template skills changed – active after the nightly LibreChat restart (or now: %s/scripts/templates-reload.sh)\n' "$KIRA_DIR"
  fi
  if [ "${1:-}" = "--request" ]; then
    check_http "Bifrost -> ${SMALL_MODEL%%/*} (mini request $SMALL_MODEL)" '^200 ' \
      "docker logs --tail 50 bifrost – provider key, budget (402) or model not allowed" \
      POST http://bifrost:8080/v1/chat/completions "$VK" \
      '{"model":"'"$SMALL_MODEL"'","max_tokens":5,"messages":[{"role":"user","content":"Just say: ok"}]}'
  fi
  if [ "$ADMIN_ENABLED" = "true" ]; then
    echo "== Admin interface =="
    # shellcheck disable=SC2016
    for src in bifrost chats; do
      if docker exec admin-web python -c 'import sys; from kiraadmin.web import build_app; sys.exit(0 if getattr(build_app(), sys.argv[1]).available() else 1)' "$src" >/dev/null 2>&1; then
        ok "admin interface reads the $( [ "$src" = bifrost ] && echo "Bifrost" || echo "LibreChat" ) database"
      else
        bad "admin interface cannot read the $( [ "$src" = bifrost ] && echo "Bifrost" || echo "LibreChat" ) database"
        hint "read-only account kira_admin_ro missing? run setup.sh again while the databases run; docker logs admin-web"
      fi
    done
    if [ -n "$(find /opt/admin/data/status.json -mmin -6 2>/dev/null)" ]; then ok "the server reports its state (admin-collect.sh)"
    else bad "no current state of the server in /opt/admin/data"; hint "bash /opt/kira/scripts/admin-collect.sh; cron entry in /etc/cron.d/kira"; fi
  fi
  if [ "$(setup_get CODE_INTERPRETER)" = "true" ]; then
    echo "== Code interpreter =="
    for c in codeapi codeapi-worker codeapi-sandbox codeapi-egress codeapi-files codeapi-toolcall codeapi-redis codeapi-minio; do
      st=$(docker inspect -f '{{.State.Status}}{{if .State.Health}}/{{.State.Health.Status}}{{end}}' "$c" 2>/dev/null || echo missing)
      case $st in running|running/healthy) ;; *) bad "container $c: $st"
        hint "bash /opt/codeinterpreter/codeapi.sh ps; bash /opt/codeinterpreter/codeapi.sh logs --tail 50 ${c#codeapi-}" ;; esac
    done
    check_http "LibreChat -> code interpreter API" '^200 ' \
      "bash /opt/codeinterpreter/codeapi.sh ps – network kira-code, container codeapi" GET http://codeapi:3112/v1/health
    # end to end like LibreChat: signed token (Ed25519), Python in the KVM sandbox, a Word file in /mnt/data
    res=$(docker exec -i librechat node - 2>&1 <<'JS'
const c = require('crypto');
const e = process.env, now = Math.floor(Date.now() / 1000);
const b64 = (v) => Buffer.from(typeof v === 'string' ? v : JSON.stringify(v)).toString('base64url');
const sub = 'kira-self-test', tenant = e.CODEAPI_JWT_SINGLE_TENANT_ID || 'kira', role = 'USER', ps = 'librechat_jwt';
const hash = c.createHash('sha256').update(JSON.stringify({ chc_user_id: '', org_id: '', principal_source: ps, role,
  service_id: '', sub, tenant_id: tenant })).digest('hex');
const input = b64({ alg: 'EdDSA', typ: 'JWT', kid: e.CODEAPI_JWT_KID }) + '.' + b64({ iss: e.CODEAPI_JWT_ISSUER,
  aud: e.CODEAPI_JWT_AUDIENCE, sub, iat: now, nbf: now, exp: now + 60, jti: c.randomUUID(), tenant_id: tenant, role,
  principal_source: ps, auth_context_hash: hash });
const key = c.createPrivateKey(Buffer.from(e.CODEAPI_JWT_PRIVATE_KEY_BASE64, 'base64').toString());
const jwt = input + '.' + c.sign(null, Buffer.from(input), key).toString('base64url');
const code = "from docx import Document\nd = Document(); d.add_heading('KIRA Selbsttest', 1)\n" +
  "d.save('/mnt/data/selbsttest.docx'); print('KIRA-' + 'OK')";
fetch(e.LIBRECHAT_CODE_BASEURL + '/exec', { method: 'POST', signal: AbortSignal.timeout(120000),
  headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + jwt },
  body: JSON.stringify({ lang: 'py', code }) })
  .then(async (r) => console.log(r.status, (await r.text()).replace(/\s+/g, ' ').slice(0, 2000)))
  .catch((err) => console.log('ERR', err.message));
JS
)
    if [[ $res == "200 "* && $res == *KIRA-OK* && $res == *selbsttest.docx* ]]; then ok "code run in the sandbox: Python and a Word file work"
    elif [[ $res == *artifact_delivery_failed* ]]; then
      bad "code run in the sandbox: the code ran, but the file did not reach the file store (MinIO)"
      hint "bash /opt/codeinterpreter/codeapi.sh logs --tail 60 file_server minio – bucket, credentials or MinIO not writable"
    else bad "code run in the sandbox: ${res:0:300}"
      hint "401: key pair (setup.sh) – 5xx: bash /opt/codeinterpreter/codeapi.sh logs --tail 80 service-worker sandbox-runner (/dev/kvm?)"; fi
  fi
  if [ "$(setup_get PRIVACY_GUARD)" = "true" ]; then
    echo "== Privacy guard =="
    mode=$(setup_get GUARD_MODE); mode=${mode:-observe}
    if docker logs bifrost 2>&1 | grep -c "privacy-guard: active, mode=$mode" >/dev/null; then ok "plugin loaded (mode $mode)"
    else bad "plugin not loaded or old mode"; hint "docker logs bifrost 2>&1 | grep -i -E 'plugin|privacy-guard' – image BIFROST_IMAGE in /opt/bifrost/env/versions.env, then docker restart bifrost"; fi
    if [ "$(setup_get GUARD_TEST)" = "true" ]; then
      printf '  [info] TEST MODE: checks by %s / %s via Bifrost (vk-guard), answers like live operation, the agent model instead of the local one\n' \
        "$(setup_get GUARD_TEST_PRIVACY_MODEL)" "$(setup_get GUARD_TEST_SAFETY_MODEL)"
      if docker logs bifrost 2>&1 | grep -c "privacy-guard: active.*TEST MODE" >/dev/null; then ok "plugin in test mode"
      else bad "plugin not in test mode"; hint "docker restart bifrost; docker logs bifrost 2>&1 | grep privacy-guard"; fi
    fi
    for pair in GUARD_PRIVACY_URL:kira-privacy GUARD_SAFETY_URL:kira-safety GUARD_EMBEDDING_URL:kira-embedding GUARD_ANSWER_URL:kira-answer; do
      [ "$(setup_get GUARD_TEST)" = "true" ] && break
      url=$(setup_get "${pair%%:*}"); model=${pair##*:}; url=${url%/}
      # from inside Bifrost (same network and firewall as in operation); the key is in its environment
      res=$(docker exec bifrost sh -c 'wget -q -T 10 -O - --header "Authorization: Bearer $VLLM_API_KEY" "$0/v1/models"' "$url" 2>&1)
      if [[ $res == *"\"$model\""* ]]; then ok "Bifrost -> vLLM $model ($url)"
      else bad "Bifrost -> vLLM $model ($url): ${res:0:150}"
        hint "vLLM on that server running with --served-model-name $model and the same --api-key? Firewall: BIFROST_LAN_DST in config/egress.env"; fi
    done
    [ "$(setup_get GUARD_TEST)" = "true" ] || check_http "LibreChat -> Bifrost -> local embeddings (kira-embedding)" '^200 ' \
      "docker logs --tail 50 bifrost; vLLM of kira-embedding started with --task embed?" \
      POST http://bifrost:8080/v1/embeddings "$VK" '{"model":"vllm/kira-embedding","input":"Selbsttest"}'
    if [ "${1:-}" = "--request" ]; then
      # a test IBAN (from the documentation of the German banks) must be recognised: decision local in every mode (log)
      lc_fetch POST http://bifrost:8080/v1/chat/completions "$VK" \
        '{"model":"'"$SMALL_MODEL"'","max_tokens":10,"messages":[{"role":"user","content":"KIRA-Selbsttest: DE89 3704 0044 0532 0130 00 – antworte nur mit OK."}]}' >/dev/null
      sleep 3
      if docker logs --since 2m bifrost 2>&1 | grep -c 'privacy-guard mode=[a-z-]* decision=local endpoint=chat categories=[a-z_,-]*iban' >/dev/null; then
        ok "test request with an IBAN recognised (decision local)"
      else bad "test request with an IBAN not recognised"; hint "docker logs --since 5m bifrost 2>&1 | grep privacy-guard"; fi
    fi
  fi
fi

echo "== Caddy =="
res=$(curl -sk -m 15 -o /dev/null -w '%{http_code}' --resolve "$DOMAIN:443:127.0.0.1" "https://$DOMAIN/health" 2>&1 || true)
if [ "$res" = "200" ]; then ok "https://$DOMAIN/health via Caddy (local)"
else bad "https://$DOMAIN/health via Caddy: HTTP $res"; hint "docker logs --tail 50 caddy"; fi
if [ "$(setup_get UPSTREAM_PROXY_CERTS)" = "true" ]; then
  printf '  [info] certificates from the upstream proxy (UPSTREAM_PROXY_CERTS) – Caddy uses its internal certificate\n'
elif docker logs caddy 2>&1 | grep "certificate obtained successfully" >/dev/null; then ok "Let's Encrypt certificate obtained"
else printf '  [info] no new certificate in the log yet – check DNS and port 80 (docker logs caddy | grep -i acme)\n'; fi

if [ "$(setup_get LAN_BLOCK)" = "true" ]; then
  echo "== LAN block =="
  if "$KIRA_DIR/scripts/egress-firewall.sh" status -q >/dev/null 2>&1; then ok "rules active"
  else bad "rules missing"; hint "systemctl restart kira-egress-firewall; journalctl -u kira-egress-firewall"; fi
  if grep -q '^LIBRECHAT_ONLY_DST="[0-9]' "$KIRA_DIR/config/egress.env" 2>/dev/null \
     && [ "$(docker inspect -f '{{.State.Running}}' librechat 2>/dev/null)" = "true" ]; then
    # plain TCP connect to a public address (no TLS/DNS involved): must time out
    res=$(docker exec librechat node -e 'const s=require("net").connect(443,"1.1.1.1");s.setTimeout(5000);s.on("connect",()=>{console.log("open");s.destroy()});s.on("timeout",()=>{console.log("blocked");s.destroy()});s.on("error",(e)=>console.log("blocked ("+e.code+")"))' 2>&1)
    if [[ $res == blocked* ]]; then ok "LibreChat without internet (only Keycloak)"
    else bad "LibreChat reaches the internet: $res"; hint "systemctl restart kira-egress-firewall; config/egress.env"; fi
  fi
fi

echo
if [ "$errors" -eq 0 ]; then echo "Self-test: all OK."; exit 0; fi
echo "Self-test: $errors error(s)."; exit 1
