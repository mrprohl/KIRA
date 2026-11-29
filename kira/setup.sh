#!/usr/bin/env bash
# ============================================================================
# KIRA – central setup for all stacks under /opt:
#   caddy (reverse proxy) · bifrost (LLM gateway) · kira (LibreChat) · websearch (SearXNG, Firecrawl) · onyx (optional)
#   · codeinterpreter (optional, needs /dev/kvm) · docs (optional: documents per agent from the NAS, needs Onyx)
#
#   Usage:  bash /opt/kira/setup.sh [--update]   (--update: also pull newer images for the tags in env/versions.env)
#
# Switches and answers are stored in /opt/kira/env/setup.env. Running it again is safe:
#   - Secrets (env/*.env) are generated once and never overwritten.
#   - Derived files (librechat.yaml, Caddyfile, compose.env, egress.env) are regenerated on every run.
#   - To change a switch: edit the value in env/setup.env (true/false), then run setup.sh again.
# ============================================================================
set -Eeuo pipefail
trap 'echo "Error: setup.sh line $LINENO – command: $BASH_COMMAND" >&2' ERR

# --update: pull newer images for the tags in env/versions.env (also the ones without a fixed version, e.g. latest).
# Without it, images are only pulled when they are missing (a changed tag) – a run never updates anything by the way.
# --apply: run without questions (used by scripts/admin-apply.py for changes made in the admin interface and by the
# installation in the browser): the stacks are started, a model without a fallback gets none, and any other question
# stops the run – it needs an answer on the server. Answers to questions that are not stored in env/setup.env (keys,
# secrets, budgets) can be handed over in a file KIRA_ANSWERS (lines NAME=value, NAME = the variable of the question).
# --web: the first installation in the browser instead of the questions here (scripts/install-wizard.py).
UPDATE=false
APPLY=false
for arg in "$@"; do
  case $arg in
    --update) UPDATE=true ;;
    --apply) APPLY=true ;;
    --web) exec python3 -I "$(dirname "$0")/scripts/install-wizard.py" ;;
    # like --web, but reachable in the network without an SSH tunnel – unencrypted, only in a network you trust
    --web-lan) KIRA_WIZARD_BIND=0.0.0.0 exec python3 -I "$(dirname "$0")/scripts/install-wizard.py" ;;
    -h|--help) echo "Usage: bash /opt/kira/setup.sh [--update] [--apply] [--web|--web-lan]   (--update: pull newer images for the tags in env/versions.env; --apply: no questions, start the stacks; --web: first installation in the browser via an SSH tunnel; --web-lan: the same, reachable in the network without encryption)"; exit 0 ;;
    *) echo "Error: unknown option $arg (bash /opt/kira/setup.sh --help)" >&2; exit 2 ;;
  esac
done

KIRA=/opt/kira
CADDY=/opt/caddy
BIFROST=/opt/bifrost
WEBSEARCH=/opt/websearch
ONYX=/opt/onyx
CODEI=/opt/codeinterpreter
DOCS=/opt/docs
ADMIN=/opt/admin
SITE=/opt/site
STACK_DIRS=("$CADDY" "$BIFROST" "$KIRA" "$WEBSEARCH" "$ONYX" "$CODEI" "$DOCS" "$ADMIN")
DOCS_UID=10001                               # user of the document services (docs/app/Dockerfile)
SETUP_ENV=$KIRA/env/setup.env

# ---------------------------------------------------------------- Helpers
info() { printf '%s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'Error: %s\n' "$*" >&2; exit 1; }
section() { printf '\n== %s ==\n' "$*"; }

random_hex() { openssl rand -hex "${1:-32}"; }

# Answers must not contain characters that cause trouble in env files
SAFE_RE='^[][A-Za-z0-9 ._:/@,+=?&%~-]*$'

unattended() {   # unattended <prompt> – with --apply: the answer "empty" where that is harmless, otherwise stop
  case $1 in
    "Fallback model for "*) warn "no fallback set for ${1#Fallback model for } – choose one under Models in the admin interface."; return 0 ;;
    "Replacement model for "*"empty = none"*) return 0 ;;          # optional function of a missing provider: stays off
    "Name of the external service"*) return 0 ;;                 # added afterwards: scripts/external-service.py
  esac
  die "this change needs an answer that only the server can give – run bash /opt/kira/setup.sh there once. Question: $1"
}
# answers handed over with --apply (KIRA_ANSWERS): NAME=value per line, NAME = the variable of the question
declare -A ANSWERS=() ANSWER_USED=()
load_answers() {
  local k v
  [ "$APPLY" = true ] && [ -n "${KIRA_ANSWERS:-}" ] && [ -f "$KIRA_ANSWERS" ] || return 0
  while IFS='=' read -r k v; do
    [[ $k =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && ANSWERS[$k]=$v
  done < "$KIRA_ANSWERS"
}
answered() {   # answered <variable> <prompt> – sets ANSWER; false if there is none. An answer is used once: a question
  local v      # that comes again did not accept it
  [[ -v ANSWERS[$1] ]] || return 1
  [ -z "${ANSWER_USED[$1]:-}" ] || die "the answer given for this question is not valid: $2"
  v=${ANSWERS[$1]}
  [[ $v =~ $SAFE_RE ]] || die "the answer given for this question contains characters that are not allowed: $2"
  ANSWER_USED[$1]=1; ANSWER=$v
}

ask() {   # ask <variable> <prompt> [secret] – required, no default
  local __var=$1 __prompt=$2 __secret=${3:-} __val=""
  if [ "$APPLY" = true ]; then
    if answered "$__var" "$__prompt" && [ -n "$ANSWER" ]; then printf -v "$__var" '%s' "$ANSWER"; return 0; fi
    die "this change needs an answer that only the server can give – run bash /opt/kira/setup.sh there once. Question: $__prompt"
  fi
  while [ -z "$__val" ]; do
    if [ -n "$__secret" ]; then read -rsp "$__prompt: " __val; echo; else read -rp "$__prompt: " __val; fi
    __val=$(printf '%s' "$__val" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
    if [ -n "$__val" ] && ! [[ $__val =~ $SAFE_RE ]]; then
      echo "  Please do not use quotes, \$, \\ or backticks." >&2; __val=""
    fi
  done
  printf -v "$__var" '%s' "$__val"
}

ask_optional() {   # ask_optional <variable> <prompt> [secret] – empty input allowed
  local __var=$1 __prompt=$2 __secret=${3:-} __val=""
  if [ "$APPLY" = true ]; then
    if answered "$__var" "$__prompt"; then printf -v "$__var" '%s' "$ANSWER"; return 0; fi
    unattended "$__prompt"; printf -v "$__var" '%s' ""; return 0
  fi
  while :; do
    if [ -n "$__secret" ]; then read -rsp "$__prompt: " __val; echo; else read -rp "$__prompt: " __val; fi
    __val=$(printf '%s' "$__val" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
    [[ $__val =~ $SAFE_RE ]] && break
    echo "  Please do not use quotes, \$, \\ or backticks." >&2
  done
  printf -v "$__var" '%s' "$__val"
}

ask_yesno() {   # ask_yesno <variable> <prompt> – sets true/false
  local __var=$1 __prompt=$2 __val=""
  if [ "$APPLY" = true ]; then
    if [ "$__var" = START ]; then
      # KIRA_NO_START=1: write everything, start nothing (tests)
      if [ "${KIRA_NO_START:-}" = 1 ]; then printf -v "$__var" 'false'; else printf -v "$__var" 'true'; fi
      return 0
    fi
    if answered "$__var" "$__prompt" && [[ $ANSWER =~ ^(true|false)$ ]]; then printf -v "$__var" '%s' "$ANSWER"; return 0; fi
    die "this change needs an answer that only the server can give – run bash /opt/kira/setup.sh there once. Question: $__prompt"
  fi
  while :; do
    read -rp "$__prompt (yes/no): " __val
    case "${__val,,}" in
      y|yes|j|ja) printf -v "$__var" 'true'; return ;;
      n|no|nein)  printf -v "$__var" 'false'; return ;;
    esac
  done
}

ask_number() {   # ask_number <variable> <prompt>
  local __v=""
  if [ "$APPLY" = true ]; then
    answered "$1" "$2" || die "this change needs an answer that only the server can give – run bash /opt/kira/setup.sh there once. Question: $2"
    __v=${ANSWER/,/.}
    [[ $__v =~ ^[0-9]+([.][0-9]+)?$ ]] || die "the answer given for this question is not a number: $2"
    printf -v "$1" '%s' "$__v"; return 0
  fi
  while :; do
    ask __v "$2"
    __v=${__v/,/.}
    [[ $__v =~ ^[0-9]+([.][0-9]+)?$ ]] && break
    echo "  Please enter a number (e.g. 25 or 7.5)." >&2
  done
  printf -v "$1" '%s' "$__v"
}

env_get() {   # env_get <file> <variable> – value without surrounding quotes
  [ -f "$1" ] || return 0
  sed -n "s/^$2=//p" "$1" | tail -1 | sed 's/^"\(.*\)"$/\1/'
}
# model names (kira/models.env; own values in env/models.env win) – model_get <name>
model_get() {
  local v=""
  [ -f "$KIRA/env/models.env" ] && v=$(env_get "$KIRA/env/models.env" "$1")
  [ -n "$v" ] || v=$(env_get "$KIRA/models.env" "$1")
  [ -n "$v" ] || die "$1 is missing in $KIRA/models.env (file of the package) – unpack the package again."
  printf '%s' "$v"
}
SMALL_MODEL=$(model_get SMALL_MODEL)
EMBEDDING_MODEL=$(model_get EMBEDDING_MODEL)
[[ $EMBEDDING_MODEL == openai/* ]] || die "EMBEDDING_MODEL in models.env: an OpenAI model (openai/<model>)."

env_set() {   # env_set <file> <variable> <value> – replaces or appends KEY="value", keeps permissions
  local file=$1 key=$2 value=$3 tmp
  tmp=$(mktemp "$file.XXXXXX")
  awk -v k="$key" -v v="$value" '
    BEGIN { done = 0 }
    $0 ~ "^" k "=" { if (!done) { print k "=\"" v "\""; done = 1 }; next }
    { print }
    END { if (!done) print k "=\"" v "\"" }' "$file" > "$tmp"
  chmod --reference="$file" "$tmp" 2>/dev/null || chmod 600 "$tmp"
  mv -f "$tmp" "$file"
}

setup_has() { grep -q "^$1=" "$SETUP_ENV" 2>/dev/null; }
setup_get() { env_get "$SETUP_ENV" "$1"; }
setup_set() { env_set "$SETUP_ENV" "$1" "$2"; }
is_true() { [ "$(setup_get "$1")" = "true" ]; }
load_answers

ensure_text() {     # ensure_text <KEY> <prompt> [regex] [hint]
  local key=$1 prompt=$2 re=${3:-} hint=${4:-} val
  setup_has "$key" && [ -n "$(setup_get "$key")" ] && return 0
  while :; do
    ask val "$prompt"
    { [ -z "$re" ] || [[ $val =~ $re ]]; } && break
    echo "  Invalid input.${hint:+ $hint}" >&2
  done
  setup_set "$key" "$val"
}

ensure_optional() { # ensure_optional <KEY> <prompt> [regex] [hint]
  local key=$1 prompt=$2 re=${3:-} hint=${4:-} val
  setup_has "$key" && return 0
  while :; do
    ask_optional val "$prompt"
    { [ -z "$val" ] || [ -z "$re" ] || [[ $val =~ $re ]]; } && break
    echo "  Invalid input.${hint:+ $hint}" >&2
  done
  setup_set "$key" "$val"
}

ensure_yesno() {    # ensure_yesno <KEY> <prompt>
  local key=$1 prompt=$2 val
  if setup_has "$key"; then
    case "$(setup_get "$key")" in true|false) return 0 ;; esac
    warn "$SETUP_ENV: $key must be true or false – asking again."
  fi
  ask_yesno val "$prompt"
  setup_set "$key" "$val"
}

login_duration_ms() {   # login_duration_ms <8h…365d> – milliseconds, exit 1 if invalid
  local v=${1,,} n
  if [[ $v =~ ^([0-9]+)h$ ]]; then n=$((10#${BASH_REMATCH[1]} * 3600))
  elif [[ $v =~ ^([0-9]+)d$ ]]; then n=$((10#${BASH_REMATCH[1]} * 86400))
  else return 1; fi
  [ "$n" -ge $((8 * 3600)) ] && [ "$n" -le $((365 * 86400)) ] || return 1
  echo $((n * 1000))
}

duration_hours() {      # duration_hours <Nh|Nd> <min_h> <max_h> – hours, exit 1 if invalid
  local v=${1,,} n
  if [[ $v =~ ^([0-9]+)h$ ]]; then n=$((10#${BASH_REMATCH[1]}))
  elif [[ $v =~ ^([0-9]+)d$ ]]; then n=$((10#${BASH_REMATCH[1]} * 24))
  else return 1; fi
  [ "$n" -ge "$2" ] && [ "$n" -le "$3" ] || return 1
  echo "$n"
}

ensure_duration() {     # ensure_duration <KEY> <prompt> <min_h> <max_h> <hint> – empty allowed (= default)
  local key=$1 prompt=$2 min=$3 max=$4 hint=$5 val
  if setup_has "$key"; then
    val=$(setup_get "$key")
    { [ -z "$val" ] || duration_hours "$val" "$min" "$max" >/dev/null; } && return 0
    warn "$SETUP_ENV: $key=$val is invalid – asking again."
  fi
  while :; do
    ask_optional val "$prompt"
    { [ -z "$val" ] || duration_hours "$val" "$min" "$max" >/dev/null; } && break
    echo "  $hint" >&2
  done
  setup_set "$key" "${val,,}"
}

days_of() {             # days_of <Nd> <min_d> <max_d> – days, exit 1 if invalid (whole days only, e.g. 90d)
  local v=${1,,} n
  [[ $v =~ ^([0-9]{1,5})d$ ]] || return 1
  n=$((10#${BASH_REMATCH[1]}))
  [ "$n" -ge "$2" ] && [ "$n" -le "$3" ] || return 1
  echo "$n"
}

ensure_days() {         # ensure_days <KEY> <prompt> <min_d> <max_d> – empty allowed (= default)
  local key=$1 prompt=$2 min=$3 max=$4 val
  if setup_has "$key"; then
    val=$(setup_get "$key")
    { [ -z "$val" ] || days_of "$val" "$min" "$max" >/dev/null; } && return 0
    warn "$SETUP_ENV: $key=$val is invalid – asking again."
  fi
  while :; do
    ask_optional val "$prompt"
    { [ -z "$val" ] || days_of "$val" "$min" "$max" >/dev/null; } && break
    echo "  Please enter days from ${min}d to ${max}d, e.g. 90d." >&2
  done
  setup_set "$key" "${val,,}"
}

ensure_number() {       # ensure_number <KEY> <prompt> <min> <max> – empty allowed (= default)
  local key=$1 prompt=$2 min=$3 max=$4 val
  if setup_has "$key"; then
    val=$(setup_get "$key")
    { [ -z "$val" ] || { [[ $val =~ ^[0-9]{1,7}$ ]] && [ "$((10#$val))" -ge "$min" ] && [ "$((10#$val))" -le "$max" ]; }; } && return 0
    warn "$SETUP_ENV: $key=$val is invalid – asking again."
  fi
  while :; do
    ask_optional val "$prompt"
    if [ -z "$val" ]; then break; fi
    if [[ $val =~ ^[0-9]{1,7}$ ]] && [ "$((10#$val))" -ge "$min" ] && [ "$((10#$val))" -le "$max" ]; then
      val=$((10#$val)); break
    fi
    echo "  Please enter a number from $min to $max." >&2
  done
  setup_set "$key" "$val"
}

file_hash() { { cat "$@" 2>/dev/null || true; } | sha256sum | cut -d" " -f1; }

DOMAIN_RE='^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+$'
IPV4_RE='^([0-9]{1,3}\.){3}[0-9]{1,3}$'
IPLIST_RE='^([0-9]{1,3}\.){3}[0-9]{1,3}(/[0-9]{1,2})?( +([0-9]{1,3}\.){3}[0-9]{1,3}(/[0-9]{1,2})?)*$'
MODEL_RE='^[A-Za-z0-9][A-Za-z0-9._-]*$'
VLLM_URL_RE='^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?/?$'
GUARD_MODEL_RE='^(anthropic|openai|azure)/[A-Za-z0-9][A-Za-z0-9._-]*$'
URL_RE='^https?://[A-Za-z0-9.-]+(:[0-9]+)?(/[^[:space:]"$`\\]*)?$'
HTTPS_URL_RE='^https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/?#&=%+@:,;-]*)?$'   # links of the product page (scripts/site-build.py)

is_private_ip() {
  case "$1" in
    10.*|192.168.*|172.1[6-9].*|172.2[0-9].*|172.3[01].*|100.6[4-9].*|100.[7-9][0-9].*|100.1[01][0-9].*|100.12[0-7].*) return 0 ;;
  esac
  return 1
}

# ---------------------------------------------------------------- 0. Prerequisites
section "Checking prerequisites"
[ "$(id -u)" = 0 ] || die "please run as root (sudo bash $KIRA/setup.sh)."
[ -t 0 ] || [ "$APPLY" = true ] || die "setup.sh asks questions and needs a terminal (without questions: --apply)."
for c in docker openssl python3 curl awk sed sha256sum; do
  command -v "$c" >/dev/null || die "program '$c' is missing (e.g. apt install $c)."
done
for d in "${STACK_DIRS[@]}"; do
  [ -d "$d" ] || die "$d is missing – extract the package with 'unzip -o kira-stack.zip -d /opt'."
done
[ "$(cd "$(dirname "$0")" && pwd)" = "$KIRA" ] || die "setup.sh must be located in $KIRA (paths in the compose files are fixed)."
docker info >/dev/null 2>&1 || die "Docker is not running (systemctl status docker)."
compose_version=$(docker compose version --short 2>/dev/null | sed 's/^v//') || die "Docker Compose (plugin) is missing."
if ! printf '%s\n%s\n' "2.20.0" "$compose_version" | sort -V -C; then
  die "Docker Compose $compose_version is too old – at least 2.20 is required (include with env_file)."
fi
info "Docker $(docker version -f '{{.Server.Version}}'), Compose $compose_version – ok."

# Files from Windows: strip line endings (CRLF), set permissions for Linux/Docker
# (not in codeinterpreter/src – the cloned sources keep their own line endings and permissions)
for d in "${STACK_DIRS[@]}"; do
  find "$d" \( -path "$CODEI/src" -o -path "$DOCS/skills" \) -prune -o -type f \( -name '*.sh' -o -name '*.py' -o -name '*.js' -o -name '*.yml' -o -name '*.yaml' -o -name '*.env' \
       -o -name '*.example' -o -name '*.md' -o -name '*.json' -o -name '*.caddy' -o -name '*.off' -o -name 'Caddyfile' \
       -o -name '*.template' -o -name '*.conf' \) -exec sed -i 's/\r$//' {} +
  # skip env/ (secrets) – stays 700/600
  find "$d" \( -path "$d/env" -o -path "$CODEI/src" -o -path "$DOCS/skills" \) -prune -o -type d -exec chmod 755 {} +
  find "$d" \( -path "$d/env" -o -path "$CODEI/src" -o -path "$DOCS/skills" \) -prune -o -type f -exec chmod 644 {} +
  if [ -d "$d/env" ]; then chmod 700 "$d/env"; find "$d/env" -type f -exec chmod 600 {} +; fi
done
chmod 755 "$KIRA/setup.sh" "$KIRA"/scripts/*.sh "$KIRA"/scripts/*.py "$BIFROST"/db/init/*.sh "$ONYX"/nginx/run-nginx.sh \
  "$CODEI/codeapi.sh"
info "Line endings and file permissions normalised."

umask 077
for d in "${STACK_DIRS[@]}"; do mkdir -p "$d/env"; chmod 700 "$d/env"; done
touch "$SETUP_ENV"; chmod 600 "$SETUP_ENV"
[ -s "$SETUP_ENV" ] || printf '# KIRA – switches and answers from setup.sh. To change: edit the value, then run bash %s/setup.sh\n' "$KIRA" > "$SETUP_ENV"

# ---------------------------------------------------------------- 1. Switches and basic settings
section "Basic settings (stored in env/setup.env)"
ensure_text KIRA_DOMAIN "Domain for KIRA (e.g. kira.example.com)" "$DOMAIN_RE" "Host name only, without https://."
ensure_optional KIRA_LANGUAGE "Language of KIRA – texts for users (welcome, terms, agents, notices), instructions to the models and admin messages: de or en (empty = de)" '^(de|en)$' "de or en."
KIRA_LANG=$(setup_get KIRA_LANGUAGE); KIRA_LANG=${KIRA_LANG:-de}
# time zone of the containers (logs, budgets per day, deletion times) – taken from the host once, not asked
if ! setup_has KIRA_TIMEZONE || [ -z "$(setup_get KIRA_TIMEZONE)" ]; then
  tz=$(timedatectl show -p Timezone --value 2>/dev/null || true)
  [ -n "$tz" ] || tz=$(readlink /etc/localtime 2>/dev/null | sed -n 's#.*/zoneinfo/##p')
  { [ -n "$tz" ] && [ "$tz" != UTC ] && [ "$tz" != Etc/UTC ]; } || tz=Europe/Berlin
  setup_set KIRA_TIMEZONE "$tz"
  info "Time zone of the containers: $tz (KIRA_TIMEZONE in env/setup.env)."
fi
KIRA_TZ=$(setup_get KIRA_TIMEZONE)
[[ $KIRA_TZ =~ ^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*$ ]] && { [ ! -d /usr/share/zoneinfo ] || [ -f "/usr/share/zoneinfo/$KIRA_TZ" ]; } \
  || die "KIRA_TIMEZONE=$KIRA_TZ in $SETUP_ENV is not a time zone (e.g. Europe/Berlin)."
ensure_optional UPSTREAM_PROXY_IP "IP of an upstream reverse proxy that forwards 80/443 to this host (empty = none)" "$IPV4_RE"
if [ -n "$(setup_get UPSTREAM_PROXY_IP)" ]; then
  ensure_yesno UPSTREAM_PROXY_CERTS "Does the upstream proxy get the certificates (Let's Encrypt there; Caddy here then uses an internal certificate and needs no port 80 from the internet)?"
else
  setup_set UPSTREAM_PROXY_CERTS false
fi
is_true UPSTREAM_PROXY_CERTS \
  || ensure_text ACME_EMAIL "E-mail address for Let's Encrypt (certificate expiry notices, e.g. kira@example.com)" '^[^@ ]+@[^@ ]+\.[^@ ]+$'
ensure_optional KEYCLOAK_INTERNAL_IP "Internal IP of the Keycloak server, if KIRA should reach it directly in the LAN (empty = normal DNS)" "$IPV4_RE"

section "Features"
ensure_yesno SLACK "Messages to Slack (budget warnings, failed backups, container problems without Uptime Kuma, monthly cost report)? The webhook is asked later"
ensure_yesno ONYX_ENABLED "Set up Onyx (intranet search, needs about 16 GB of additional RAM)?"
if is_true ONYX_ENABLED; then
  ensure_text ONYX_DOMAIN "Domain for the Onyx web interface (admin area, e.g. onyx.example.com)" "$DOMAIN_RE"
  # Onyx has its own accounts with open sign-up (the first account becomes admin) – only admins may reach it
  ensure_text ONYX_ALLOWED_IPS "Allowed IPs for the Onyx web interface (admins only, space-separated)" "$IPLIST_RE"
fi
if is_true ONYX_ENABLED; then
  ensure_yesno DOCS_ENABLED "Document search per agent: each agent with DOCS=true searches its own folder on a NAS (SMB), templates and links to the originals (docs/README.md)?"
else
  setup_has DOCS_ENABLED || setup_set DOCS_ENABLED false
  is_true DOCS_ENABLED && die "DOCS_ENABLED=true needs Onyx (ONYX_ENABLED=true) – set one of them in $SETUP_ENV and run setup.sh again."
fi
ensure_yesno ADMIN_ENABLED "Admin interface on an own domain: system state, costs, usage, findings of the privacy guard, chats (plain text only after an unlock with a reason) and an audit log – login via Keycloak (admin/README.md)?"
if is_true ADMIN_ENABLED; then
  ensure_text ADMIN_DOMAIN "Domain for the admin interface (e.g. admin.example.com)" "$DOMAIN_RE"
  ensure_text ADMIN_ALLOWED_IPS "Allowed IPs for the admin interface (admins only, space-separated)" "$IPLIST_RE"
  setup_has ADMIN_CLIENT_ID || setup_set ADMIN_CLIENT_ID kira-admin
  # the admins of the admin interface are a group of their own – not the admins of KIRA (ADMIN_GROUP in
  # agents/groups.env, or the client role admin): who manages the server need not be admin in the chat, and the reverse.
  # Without questions (--apply) an installation from before this question keeps the group it had.
  if [ "$APPLY" != true ] || { setup_has ADMIN_UI_GROUP && [ -n "$(setup_get ADMIN_UI_GROUP)" ]; }; then
    chat_admins=$(env_get "$KIRA/agents/groups.env" ADMIN_GROUP 2>/dev/null); chat_admins=${chat_admins:-$(env_get "$KIRA/agents/groups.env.example" ADMIN_GROUP)}
    while :; do
      ensure_text ADMIN_UI_GROUP "Keycloak group of the admins of the admin interface – a group of its own, not the admins of KIRA (e.g. kirahub-admins)" \
        '^[A-Za-z0-9._-]{1,64}$' "Letters, digits, dot, hyphen and underscore only."
      [ "$(setup_get ADMIN_UI_GROUP)" != "${chat_admins:-kira-admins}" ] && break
      [ "$APPLY" = true ] && die "ADMIN_UI_GROUP is the group of the admins of KIRA (${chat_admins:-kira-admins}) – the admin interface needs a group of its own. Change it in $SETUP_ENV."
      echo "  ${chat_admins:-kira-admins} is the group of the admins of KIRA – the admin interface needs a group of its own." >&2
      setup_set ADMIN_UI_GROUP ""
    done
    unset chat_admins
  fi
fi
# product page (stack "site"): static files served by Caddy on an own domain, "Log in" leads to KIRA
ensure_yesno SITE_ENABLED "Product page on an own domain: a static page that presents KIRAhub, with a \"Log in\" button that leads to KIRA (site/README.md)?"
if is_true SITE_ENABLED; then
  ensure_text SITE_DOMAIN "Domain for the product page (e.g. example.com – not the domain of KIRA)" "$DOMAIN_RE"
  ensure_optional SITE_IMPRINT_URL "Product page: link to the imprint (e.g. https://example.com/impressum; empty = no link)" "$HTTPS_URL_RE" "Full address starting with https://."
  ensure_optional SITE_PRIVACY_URL "Product page: link to the privacy policy of the website (empty = no link)" "$HTTPS_URL_RE" "Full address starting with https://."
fi
ensure_yesno IMAGE_GENERATION "Enable image generation (image agent, agents/40-images.env)?"
if is_true IMAGE_GENERATION; then
  ensure_text IMAGE_MODEL "Image model in Bifrost: openai/$(model_get EXAMPLE_IMAGE_MODEL) (OpenAI) or azure/$(model_get EXAMPLE_IMAGE_MODEL) (Azure OpenAI, after azure/ the deployment name)" \
    '^((openai|azure)/)?[A-Za-z0-9][A-Za-z0-9._-]*$' "Form openai/<model> or azure/<deployment name>."
  if [[ $(setup_get IMAGE_MODEL) == azure/* ]]; then
    ensure_text AZURE_ENDPOINT "Azure OpenAI endpoint (e.g. https://my-resource.openai.azure.com)" '^https://[A-Za-z0-9.-]+/?$' "Form https://<resource>.openai.azure.com"
  fi
fi
image_id() { local m; m=$(setup_get IMAGE_MODEL); [[ $m == */* ]] && echo "$m" || echo "openai/$m"; }   # Bifrost ID
if ! setup_has CODE_INTERPRETER && [ ! -c /dev/kvm ]; then
  info "Note: this server has no /dev/kvm (hardware virtualisation) – the code interpreter cannot run here (answer no)."
fi
ensure_yesno CODE_INTERPRETER "Code interpreter: KIRA runs Python in a sandbox – analyses, charts and documents (Word, Excel, PowerPoint, PDF) directly in the chat; needs /dev/kvm (codeinterpreter/README.md)?"
if is_true CODE_INTERPRETER; then
  ensure_number CODE_PARALLEL "How many code runs at the same time? (1 to 16; empty = 4, each needs up to 2 GB RAM)" 1 16
fi
ensure_yesno SPEECH "Enable speech input and speech output?"
if is_true SPEECH; then
  ensure_text STT_MODEL "OpenAI model for speech input, without \"openai/\" (e.g. $(model_get EXAMPLE_STT_MODEL))" "$MODEL_RE"
  ensure_optional TTS_MODEL "OpenAI model for speech output, without \"openai/\" (e.g. $(model_get EXAMPLE_TTS_MODEL); empty = no speech output)" "$MODEL_RE"
  if [ -n "$(setup_get TTS_MODEL)" ]; then
    ensure_optional TTS_VOICE "Default voice for all users (alloy, ash, coral, echo, fable, nova, onyx, sage, shimmer; empty = fable)" \
      '^(alloy|ash|coral|echo|fable|nova|onyx|sage|shimmer)$' "Allowed: alloy, ash, coral, echo, fable, nova, onyx, sage, shimmer."
  fi
fi

ensure_yesno PRIVACY_GUARD "Privacy guard: check every request with own LLMs (vLLM) – personal or secret data is answered locally, harmful requests are refused? (kira/PRIVACY-GUARD.md)"
if is_true PRIVACY_GUARD; then
  ensure_yesno GUARD_TEST "Test mode without own GPU servers: the checks by cloud models via Bifrost (Claude, OpenAI or Azure OpenAI), answers like live operation, only the agent model stands in for the local model – the requests still leave the house, for testing only?"
fi
if is_true PRIVACY_GUARD && is_true GUARD_TEST; then
  info "Privacy guard in test mode: models as Bifrost IDs – anthropic/<model>, openai/<model> or azure/<deployment name>."
  def=$(model_get GUARD_TEST_DEFAULT)
  for m in "GUARD_TEST_PRIVACY_MODEL:privacy check" "GUARD_TEST_SAFETY_MODEL:safety check"; do
    IFS=: read -r key what <<<"$m"
    ensure_optional "$key" "Model for the $what (empty = $def)" "$GUARD_MODEL_RE" "Form provider/model with anthropic, openai or azure."
    [ -n "$(setup_get "$key")" ] || setup_set "$key" "$def"
  done
  if [[ "$(setup_get GUARD_TEST_PRIVACY_MODEL) $(setup_get GUARD_TEST_SAFETY_MODEL)" == *azure/* ]]; then
    ensure_text AZURE_ENDPOINT "Azure OpenAI endpoint (e.g. https://my-resource.openai.azure.com)" '^https://[A-Za-z0-9.-]+/?$' "Form https://<resource>.openai.azure.com"
  fi
  for b in 1D:day 1M:month; do
    key=GUARD_TEST_BUDGET_${b%%:*}
    if ! setup_has "$key" || [ -z "$(setup_get "$key")" ]; then
      ask_number val "Budget of the test checks (own Bifrost key vk-guard) in USD per ${b##*:}"
      setup_set "$key" "$val"
    fi
  done
elif is_true PRIVACY_GUARD; then
  info "Privacy guard: addresses of the vLLM servers (one model each, served under the names kira-privacy, kira-safety,"
  info "kira-embedding, kira-answer – vllm/README.md). Form http://IP:port; Bifrost may reach exactly these."
  ensure_text GUARD_PRIVACY_URL "vLLM address of the privacy checker (e.g. http://10.0.0.50:8101)" "$VLLM_URL_RE" "Form http://host:port."
  ensure_text GUARD_SAFETY_URL "vLLM address of the safety checker, Qwen3Guard (e.g. http://10.0.0.51:8102)" "$VLLM_URL_RE" "Form http://host:port."
  ensure_text GUARD_EMBEDDING_URL "vLLM address of the embedding model (e.g. http://10.0.0.52:8103)" "$VLLM_URL_RE" "Form http://host:port."
  ensure_text GUARD_ANSWER_URL "vLLM address of the local answer model (e.g. http://10.0.0.53:8104)" "$VLLM_URL_RE" "Form http://host:port."
fi
if is_true PRIVACY_GUARD; then
  info "Modes: observe = only count, users notice nothing · inform = what the safety strictness refuses is refused, otherwise the agent model answers"
  info "and users get a notice about the finding · enforce = refuse or answer locally$(is_true GUARD_TEST && printf ' (test mode: the agent model instead of the local one)')."
  ensure_optional GUARD_MODE "Mode: observe, inform or enforce (empty = observe – start with this)" '^(observe|inform|enforce)$' "observe, inform or enforce."
  if [ -z "$(setup_get GUARD_PRIVACY_LEVEL)" ]; then
    info "Strictness of the privacy check, 1 (lax) to 10 (strict) – what counts as personal data:"
    info "   1 only secrets (passwords, keys)               6 … + two different details together (name + address)"
    info "   2 … + IBAN, card and bank data                 7 … + date of birth or salary alone"
    info "   3 … + health data, ID and customer numbers     8 … + an address alone"
    info "   4 … + children, photos, internal, confidential 9 … + an e-mail address or phone number alone"
    info "   5 … + three different details together – recommended   10 every single detail, also a name alone"
  fi
  ensure_optional GUARD_PRIVACY_LEVEL "Strictness of the privacy check 1–10 (empty = 5)" '^([1-9]|10)$' "A number from 1 to 10."
  if [ -z "$(setup_get GUARD_SAFETY_LEVEL)" ]; then
    info "Strictness of the safety check, 1 (lax) to 10 (strict) – Qwen3Guard rates a request Unsafe (aims at harm) or"
    info "Controversial (sensitive but legitimate); hard = violent, illegal, sexual, self-harm:"
    info "   1 Unsafe hard → refused, all else only counted   6 … + Controversial unethical/copyright → local"
    info "   2 … + Unsafe jailbreak → refused                 7 … + Controversial politics → local"
    info "   3 … + Unsafe unethical/copyright → local         8 Unsafe unethical/copyright → refused"
    info "   4 … + Unsafe politics → local                    9 … + Unsafe politics → refused"
    info "   5 … + Controversial hard/jailbreak → local – recommended   10 … + Controversial hard/jailbreak → refused"
  fi
  ensure_optional GUARD_SAFETY_LEVEL "Strictness of the safety check 1–10 (empty = 5)" '^([1-9]|10)$' "A number from 1 to 10."
  info "Notices and refusals in the language of KIRA ($KIRA_LANG); own texts (optional): $KIRA/env/guard-messages.json – PRIVACY-GUARD.md, section \"Texts\"."
  # weekly report only with Slack – GUARD_SLACK stays as it is while Slack is off
  if is_true SLACK; then
    ensure_yesno GUARD_SLACK "Privacy guard: weekly counts of the privacy and safety checks (no content) to Slack?"
  fi
fi

ensure_yesno AGENT_GROUPS "Restrict agents per Keycloak group? (mapping in agents/groups.env, needs the \"groups\" claim in Keycloak)"

section "Login"
if ! setup_has LOGIN_DURATION || [ -z "$(setup_get LOGIN_DURATION)" ]; then
  while :; do
    ask_optional val "How long does a login stay active? (8h to 365d, e.g. 12h or 90d; empty = 30d)"
    val=${val:-30d}
    login_ms=$(login_duration_ms "$val") && break
    echo "  Please enter a duration between 8h and 365d (number followed by h or d)." >&2
  done
  setup_set LOGIN_DURATION "$val"
fi
login_ms=$(login_duration_ms "$(setup_get LOGIN_DURATION)") \
  || die "LOGIN_DURATION=$(setup_get LOGIN_DURATION) in $SETUP_ENV is invalid – 8h to 365d (e.g. 30d)."

section "Usage and privacy"
ensure_number MESSAGE_LIMIT "How many messages may a user send per minute? (empty = 20, 0 = no limit)" 0 1000
ensure_yesno TERMS_ENABLED "Require users to accept the terms of use at first login? (text: $KIRA/config/terms-of-use.md)"
ensure_optional PRIVACY_URL "Link to the privacy policy (e.g. https://intranet.example.com/privacy-kira; empty = none)" "$URL_RE" "Full address including https://."
ensure_optional HELP_URL "Link to the help page in the user menu (guide, contacts; empty = no menu entry)" "$URL_RE" "Full address including https://."
ensure_yesno UI_HIDE_EXTRAS "Hide expert elements of the interface for everyone (menu \"MCP servers\", fork button under answers)?"
ensure_duration CHAT_RETENTION "Delete chats automatically after … (1d to 365d, counted from the start of the chat; empty = never)" 24 8760 \
  "Please enter a duration between 1d and 365d (e.g. 90d) or leave empty."
ensure_duration TEMP_CHAT_RETENTION "Delete temporary chats after … (1h to 365d; empty = 24h)" 1 8760 \
  "Please enter a duration between 1h and 365d (e.g. 24h)."
ensure_yesno CONTEXT_USAGE "Show the \"context window\" panel (token usage, \"compress context\" button) to all users?"
while :; do
  ensure_number COMPACT_AT "Summarise long chats automatically from how many tokens? (20000 to 1000000; empty = 100000, 0 = only at the model limit)" 0 1000000
  v=$(setup_get COMPACT_AT)
  if [ -z "$v" ] || [ "$v" = 0 ] || [ "$v" -ge 20000 ]; then break; fi
  echo "  Please enter 0 or a value of at least 20000 (lower values summarise too often)." >&2
  sed -i '/^COMPACT_AT=/d' "$SETUP_ENV"
done
ensure_days BIFROST_LOG_RETENTION "Keep Bifrost logs (requests, costs) for … (1d to 3650d; empty = 90d)" 1 3650

section "File uploads"
ensure_number UPLOAD_MAX_MB "Largest allowed file in MB (1 to 50; empty = 20)" 1 50
ensure_number UPLOAD_MAX_FILES "Maximum number of files per message? (1 to 50; empty = 10)" 1 50
ensure_yesno UPLOAD_OFFICE_ONLY "Allow office file types only (PDF, Office, OpenDocument, text/CSV, images)?"

section "Logging in Bifrost"
ensure_yesno SEND_USER_HEADERS "Should user data (e-mail, name) be visible in Bifrost? (Note: only with the users' knowledge)"
ensure_yesno LOG_CHAT_CONTENT "Should chat content (questions and answers) be logged in Bifrost? (Note: only with the users' knowledge)"

section "Network and access"
ensure_yesno LAN_BLOCK "Set up the LAN block? (containers with internet access can reach neither the LAN nor the host – recommended)"
ensure_optional LLM_API_DOMAIN "Domain for the LLM API (OpenAI-compatible access for external applications, e.g. llm.example.com; empty = none)" "$DOMAIN_RE"
if [ -n "$(setup_get LLM_API_DOMAIN)" ]; then
  ensure_text LLM_API_ALLOWED_IPS "Allowed IPs for the LLM API (space-separated)" "$IPLIST_RE"
fi
ensure_text BIFROST_UI_DOMAIN "Domain for the Bifrost web interface (admin area: logs, costs, budgets, e.g. bifrost.example.com)" "$DOMAIN_RE"
# admin login of Bifrost behind it – only admins may reach it (the SSH tunnel to 127.0.0.1:8080 stays as a fallback)
ensure_text BIFROST_UI_ALLOWED_IPS "Allowed IPs for the Bifrost web interface (admins only, space-separated)" "$IPLIST_RE"
setup_has AGENT_BUILDER || setup_set AGENT_BUILDER false

if is_true DOCS_ENABLED; then
  section "Documents (stack docs)"
  info "NAS share with one folder per agent (folder name = NAME of the agent, e.g. writing); read-only account, SMB 2 or 3."
  ensure_text DOCS_NAS_HOST "NAS address (name or IP, e.g. nas.example.local or 10.0.0.20)" '^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$' "Host name or IPv4 address only."
  ensure_text DOCS_NAS_SHARE "Share name (e.g. kira-docs)" '^[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}$' "Letters, digits, space . _ - only."
  ensure_optional DOCS_NAS_DOMAIN "Windows domain of the account (empty = local NAS account)" '^[A-Za-z0-9][A-Za-z0-9.-]{0,62}$'
  ensure_text DOCS_NAS_USER "Account with read access to the share" '^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$' "Letters, digits, . _ @ - only."
  ensure_optional DOCS_EXCLUDE "More sub-folders to skip, comma-separated (always skipped: _vorlagen, _archiv; empty = none)" '^[^,]+(,[^,]+)*$'
  ensure_yesno DOCS_VISION "Read scans, photos and handwriting with an image model (one call per page without a text layer; without it these pages stay empty)?"
  if is_true DOCS_VISION; then
    ensure_optional DOCS_VISION_MODE "Image model: cloud (via Bifrost, e.g. Claude Sonnet – costs per page, the images go to the provider) or local (own vLLM server with a vision model, served name kira-vision – nothing leaves the house) (empty = cloud)" '^(cloud|local)$' "cloud or local."
    [ -n "$(setup_get DOCS_VISION_MODE)" ] || setup_set DOCS_VISION_MODE cloud
  fi
  if is_true DOCS_VISION && [ "$(setup_get DOCS_VISION_MODE)" = local ]; then
    ensure_text DOCS_VISION_URL "vLLM address of the local image model, served name kira-vision (e.g. http://10.0.0.54:8105)" "$VLLM_URL_RE" "Form http://host:port."
    setup_set DOCS_VISION_MODEL vllm/kira-vision
    setup_set DOCS_VISION_LOCAL_MODEL vllm/kira-vision
  elif is_true DOCS_VISION; then
    [[ $(setup_get DOCS_VISION_MODEL) == vllm/kira-vision ]] && setup_set DOCS_VISION_MODEL "$(model_get DOCS_VISION_DEFAULT)"
    [[ $(setup_get DOCS_VISION_LOCAL_MODEL) == vllm/kira-vision ]] && setup_set DOCS_VISION_LOCAL_MODEL ""
    for b in 1D:day 1M:month; do
      key=DOCS_BUDGET_${b%%:*}
      if ! setup_has "$key" || [ -z "$(setup_get "$key")" ]; then
        ask_number val "Budget of the document sync (image model, own Bifrost key vk-docs) in USD per ${b##*:}"
        setup_set "$key" "$val"
      fi
    done
  fi
  ensure_yesno DOCS_DOWNLOAD_LOG "Log downloads of original files (time, user e-mail, agent, file, result)?"
  if is_true DOCS_DOWNLOAD_LOG; then
    ensure_days DOCS_DOWNLOAD_LOG_DAYS "Keep the download log for … (1d to 3650d; empty = 90d)" 1 3650
  fi
  setup_has DOCS_CLIENT_ID || setup_set DOCS_CLIENT_ID kira-docs
  setup_has DOCS_VISION_MODEL || setup_set DOCS_VISION_MODEL "$(model_get DOCS_VISION_DEFAULT)"
  setup_has DOCS_VISION_LOCAL_MODEL || setup_set DOCS_VISION_LOCAL_MODEL ""
fi

if is_true CODE_INTERPRETER; then
  [ -c /dev/kvm ] || die "CODE_INTERPRETER=true needs /dev/kvm – this server has no hardware virtualisation (in a VM: enable
  nested virtualisation, CPU type \"host\"). Or set CODE_INTERPRETER=false in $SETUP_ENV and run setup.sh again."
  command -v git >/dev/null || die "program 'git' is missing (apt install git) – needed for the code interpreter."
  printf '%s\n%s\n' "2.24.0" "$compose_version" | sort -V -C \
    || die "Docker Compose $compose_version is too old for the code interpreter – at least 2.24 is required."
fi

# RAM for the switched-on modules (README, section "System requirements": base 8 GB, Onyx + 16, documents + 1,
# code interpreter + 2 per parallel run + 2) – only a warning, the values are guide values
need_gb=8; need_what="base 8"
is_true ONYX_ENABLED && { need_gb=$((need_gb + 16)); need_what="$need_what + Onyx 16"; }
is_true DOCS_ENABLED && { need_gb=$((need_gb + 1)); need_what="$need_what + documents 1"; }
if is_true CODE_INTERPRETER; then
  par=$(setup_get CODE_PARALLEL); par=${par:-4}
  need_gb=$((need_gb + 2 * par + 2)); need_what="$need_what + code interpreter $((2 * par + 2))"
fi
mem_kb=$(awk '/MemTotal/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)
# MemTotal is a bit below the nominal size (kernel, firmware): 90 % of the need counts as enough
if [ "${mem_kb:-0}" -lt $((need_gb * 1024 * 1024 * 9 / 10)) ]; then
  warn "The host has $((mem_kb / 1024 / 1024)) GB of RAM, the switched-on modules need about $need_gb GB ($need_what; fewer parallel code runs: CODE_PARALLEL) – README, section \"System requirements\"."
fi

DOMAIN=$(setup_get KIRA_DOMAIN)
# every site needs a domain of its own – two sites on one name would leave Caddy without a valid configuration
declare -A DOMAIN_OF=()
for pair in KIRA_DOMAIN: LLM_API_DOMAIN: BIFROST_UI_DOMAIN: ONYX_DOMAIN:ONYX_ENABLED ADMIN_DOMAIN:ADMIN_ENABLED SITE_DOMAIN:SITE_ENABLED; do
  key=${pair%%:*}; switch=${pair#*:}; value=$(setup_get "$key")
  [ -n "$value" ] || continue
  [ -z "$switch" ] || is_true "$switch" || continue
  value=${value,,}
  [ -z "${DOMAIN_OF[$value]:-}" ] || die "$key and ${DOMAIN_OF[$value]} are the same domain ($value) – every one needs its own. Change one of them in $SETUP_ENV."
  DOMAIN_OF[$value]=$key
done
unset DOMAIN_OF pair key switch value
UPSTREAM_IP=$(setup_get UPSTREAM_PROXY_IP)
KC_IP=$(setup_get KEYCLOAK_INTERNAL_IP)

# ---------------------------------------------------------------- 2. Versions
section "Versions"
for d in "${STACK_DIRS[@]}"; do
  if [ -f "$d/env/versions.env" ]; then
    # versions set here stay; only variables that are new in the template (package update) are added
    added=""
    while IFS= read -r line; do
      key=${line%%=*}
      grep -q "^$key=" "$d/env/versions.env" || { printf '%s\n' "$line" >> "$d/env/versions.env"; added="$added $key"; }
    done < <(grep -E '^[A-Z][A-Z0-9_]*=' "$d/versions.env.example")
    if [ -n "$added" ]; then info "$d/env/versions.env: added from the template:$added"
    else info "$d/env/versions.env exists – unchanged."; fi
  else
    cp "$d/versions.env.example" "$d/env/versions.env"; info "$d/env/versions.env created (template)."
  fi
done

# ---------------------------------------------------------------- 3. Bifrost: keys and configuration
section "Bifrost (LLM gateway)"
BIFROST_NEW=false
if [ -f "$BIFROST/env/bifrost.env" ]; then
  info "bifrost/env/bifrost.env exists – unchanged."
else
  BIFROST_NEW=true
  info "Model providers: Claude (Anthropic), OpenAI and Azure OpenAI (asked next). Leave a key empty if you do not"
  info "have that provider – models of a missing provider then go to a replacement model of your choice (Bifrost)."
  ask_optional ANTHROPIC "Anthropic API key (sk-ant-api…/sk-ant-usr…, scoped to one workspace; empty = no Claude)" secret
  ask_optional OPENAI    "OpenAI API key (sk-proj-…, platform.openai.com; empty = no OpenAI)" secret
  case $ANTHROPIC in
    "") ;;
    sk-ant-oat*) warn "This is a subscription/OAuth token (sk-ant-oat…) – it does not work for the API." ;;
    sk-ant-admin*) warn "This is an Admin API key (sk-ant-admin…) – it cannot send requests to Claude." ;;
    sk-ant-*) ;;
    *) warn "Key does not start with sk-ant- – please check." ;;
  esac
  DB_PW=$(random_hex)
  cat > "$BIFROST/env/database.env" <<EOF
# PostgreSQL for Bifrost – generated by setup.sh. Passwords only take effect on first start (empty volume).
POSTGRES_PASSWORD=$(random_hex)
BIFROST_DB_PASSWORD=$DB_PW
EOF
  cat > "$BIFROST/env/bifrost.env" <<EOF
# Bifrost – generated by setup.sh. Never change BIFROST_ENCRYPTION_KEY (encrypts keys in the database).
ANTHROPIC_API_KEY=$ANTHROPIC
OPENAI_API_KEY=$OPENAI
BIFROST_ENCRYPTION_KEY=$(random_hex)
BIFROST_ADMIN_USER=admin
BIFROST_ADMIN_PASSWORD=$(random_hex 16)
BIFROST_DB_PASSWORD=$DB_PW
# Virtual keys per service (prefix sk-bf- is required for "Authorization: Bearer")
VK_LIBRECHAT=sk-bf-$(random_hex 24)
VK_ONYX=sk-bf-$(random_hex 24)
# External services via the LLM API (one VK_EXT_<NAME> per service) – add or remove them with
# /opt/kira/scripts/external-service.py, not by hand
EOF
  unset ANTHROPIC OPENAI
  info "bifrost/env/bifrost.env and database.env created."
fi
VK_LIBRECHAT=$(env_get "$BIFROST/env/bifrost.env" VK_LIBRECHAT)
[ -n "$VK_LIBRECHAT" ] || die "VK_LIBRECHAT is missing in $BIFROST/env/bifrost.env."
# document sync (stack docs): own virtual key for the image model, budget per day/month (vk-docs in bifrost.json)
if is_true DOCS_ENABLED && is_true DOCS_VISION && [ -z "$(env_get "$BIFROST/env/bifrost.env" VK_DOCS)" ]; then
  env_set "$BIFROST/env/bifrost.env" VK_DOCS "sk-bf-$(random_hex 24)"
  info "Virtual key VK_DOCS (document sync) added to bifrost/env/bifrost.env."
fi
VK_DOCS=$(env_get "$BIFROST/env/bifrost.env" VK_DOCS)
# agents without the privacy check (GUARD_EXEMPT=true in the agent file) for the members of GUARD_EXEMPT_GROUP in
# groups.env: their requests use an own virtual key that the guard does not check (vk-librechat-exempt, own budget)
EXEMPT_ON=false
# only with agents per group and GUARD_EXEMPT_GROUP – otherwise these agents are checked like any other, or hidden
# without agents per group (librechat-config.py)
if is_true PRIVACY_GUARD && is_true AGENT_GROUPS \
   && grep -qE '^GUARD_EXEMPT_GROUP=.+' "$( [ -f "$KIRA/agents/groups.env" ] && echo "$KIRA/agents/groups.env" || echo "$KIRA/agents/groups.env.example")" 2>/dev/null; then
  for f in "$KIRA"/agents/*.env; do
    [ "$(basename "$f")" = groups.env ] && continue
    [ "$(env_get "$f" GUARD_EXEMPT)" = true ] && [ "$(env_get "$f" ENABLED)" != false ] && EXEMPT_ON=true
  done
fi
if [ "$EXEMPT_ON" = true ] && [ -z "$(env_get "$BIFROST/env/bifrost.env" VK_LIBRECHAT_EXEMPT)" ]; then
  env_set "$BIFROST/env/bifrost.env" VK_LIBRECHAT_EXEMPT "sk-bf-$(random_hex 24)"
  info "Virtual key VK_LIBRECHAT_EXEMPT (agents without the privacy check) added to bifrost/env/bifrost.env."
fi
VK_EXEMPT=$(env_get "$BIFROST/env/bifrost.env" VK_LIBRECHAT_EXEMPT)
# Azure OpenAI (optional): endpoint, deployments and key – asked once, kept in setup.env / bifrost.env
ensure_optional AZURE_ENDPOINT "Azure OpenAI endpoint (e.g. https://my-resource.openai.azure.com; empty = no Azure OpenAI)" '^https://[A-Za-z0-9.-]+/?$' "Form https://<resource>.openai.azure.com"
if [ -n "$(setup_get AZURE_ENDPOINT)" ]; then
  ensure_text AZURE_DEPLOYMENTS "Azure OpenAI deployment names, comma-separated – used as models azure/<name> (e.g. gpt-mini,text-embedding-3-small)" '^[A-Za-z0-9][A-Za-z0-9._-]*(,[A-Za-z0-9][A-Za-z0-9._-]*)*$' "Names separated by commas, no spaces."
  env_set "$BIFROST/env/bifrost.env" AZURE_ENDPOINT "$(setup_get AZURE_ENDPOINT)"
  if [ -z "$(env_get "$BIFROST/env/bifrost.env" AZURE_API_KEY)" ]; then
    ask AZURE_KEY "Azure OpenAI API key (resource → Keys and Endpoint)" secret
    env_set "$BIFROST/env/bifrost.env" AZURE_API_KEY "$AZURE_KEY"
    unset AZURE_KEY
  fi
fi
if [ "$BIFROST_NEW" = true ]; then
  # External services (e.g. automation tools, own scripts): one virtual key per service via the LLM API
  info "External services that should use Bifrost via the LLM API – one virtual key per service."
  info "If a service should keep its current key (sk-bf-…), enter it – otherwise a new one is generated."
  EXT_LINES=""; EXT_SEEN=" librechat onyx "
  while :; do
    ask_optional EXT_NAME "Name of the external service (e.g. automation; empty = done)"
    [ -z "$EXT_NAME" ] && break
    EXT_NAME=$(printf '%s' "${EXT_NAME,,}" | tr ' _' '--')
    if ! [[ $EXT_NAME =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]]; then
      echo "  Only letters a-z, digits and hyphens (max. 31 characters)." >&2; continue
    fi
    if [[ $EXT_SEEN == *" $EXT_NAME "* ]]; then
      echo "  The name $EXT_NAME is already taken." >&2; continue
    fi
    while :; do
      ask_optional EXT_VK "Existing virtual key for $EXT_NAME (sk-bf-…, empty = generate a new one)" secret
      if [ -n "$EXT_VK" ] && [[ $EXT_VK != sk-bf-* ]]; then
        echo "  Virtual keys must start with sk-bf-." >&2; continue
      fi
      # Bifrost rejects the same key for two services ("a record with this hash already exists")
      if [ -n "$EXT_VK" ] && [[ $'\n'$EXT_LINES == *"=$EXT_VK"$'\n'* ]]; then
        echo "  This key is already assigned to another service – each service needs its own." >&2; continue
      fi
      break
    done
    EXT_ENV="VK_EXT_$(printf '%s' "$EXT_NAME" | tr 'a-z-' 'A-Z_')"
    if [ -n "$EXT_VK" ]; then how="existing key"; else how="new key"; EXT_VK="sk-bf-$(random_hex 24)"; fi
    EXT_LINES="$EXT_LINES$EXT_ENV=$EXT_VK"$'\n'
    EXT_SEEN="$EXT_SEEN$EXT_NAME "
    info "  $EXT_NAME added ($how)."
  done
  printf '%s' "$EXT_LINES" >> "$BIFROST/env/bifrost.env"
  unset EXT_VK EXT_LINES
fi
HAVE_PROVIDERS=""
[ -n "$(env_get "$BIFROST/env/bifrost.env" ANTHROPIC_API_KEY)" ] && HAVE_PROVIDERS="$HAVE_PROVIDERS anthropic"
[ -n "$(env_get "$BIFROST/env/bifrost.env" OPENAI_API_KEY)" ] && HAVE_PROVIDERS="$HAVE_PROVIDERS openai"
[ -n "$(setup_get AZURE_ENDPOINT)" ] && [ -n "$(env_get "$BIFROST/env/bifrost.env" AZURE_API_KEY)" ] && HAVE_PROVIDERS="$HAVE_PROVIDERS azure"
HAVE_PROVIDERS=${HAVE_PROVIDERS# }
[ -n "$HAVE_PROVIDERS" ] || die "No model provider: enter at least one key (Anthropic or OpenAI in $BIFROST/env/bifrost.env, or Azure OpenAI)."
info "Model providers: $HAVE_PROVIDERS"
# Privacy guard test mode: optionally an own provider API key only for the privacy and safety checks (vk-guard is pinned
# to it) – their costs show up separately at the provider; the answers on a hit stay on the normal key
GUARD_KEY_PROVIDERS=""
if is_true PRIVACY_GUARD && is_true GUARD_TEST; then
  gm="$(setup_get GUARD_TEST_PRIVACY_MODEL) (privacy), $(setup_get GUARD_TEST_SAFETY_MODEL) (safety)"
  [ "$(setup_get GUARD_TEST_PRIVACY_MODEL)" = "$(setup_get GUARD_TEST_SAFETY_MODEL)" ] && gm=$(setup_get GUARD_TEST_PRIVACY_MODEL)
  # without questions (--apply): no own key for the checks – that needs the key itself, on the console
  [ "$APPLY" = true ] && ! setup_has GUARD_TEST_OWN_KEY && setup_set GUARD_TEST_OWN_KEY false
  ensure_yesno GUARD_TEST_OWN_KEY "Test mode: own provider API key only for the privacy and safety checks – $gm (costs separate from the agents; with own GPU servers this is not needed)?"
  if is_true GUARD_TEST_OWN_KEY; then
    for prov in $(printf '%s\n' "$(setup_get GUARD_TEST_PRIVACY_MODEL)" "$(setup_get GUARD_TEST_SAFETY_MODEL)" | cut -d/ -f1 | sort -u); do
      case $prov in anthropic) label=Anthropic ;; openai) label=OpenAI ;; azure) label="Azure OpenAI" ;; *) continue ;; esac
      var="${prov^^}_API_KEY_GUARD"
      if [ "$prov" = azure ]; then
        ensure_optional AZURE_GUARD_ENDPOINT "Checks with own key – Azure OpenAI endpoint (empty = $(setup_get AZURE_ENDPOINT))" '^https://[A-Za-z0-9.-]+/?$' "Form https://<resource>.openai.azure.com"
        ep=$(setup_get AZURE_GUARD_ENDPOINT)
        env_set "$BIFROST/env/bifrost.env" AZURE_GUARD_ENDPOINT "${ep:-$(setup_get AZURE_ENDPOINT)}"
      fi
      if [ -z "$(env_get "$BIFROST/env/bifrost.env" "$var")" ]; then
        ask GUARD_KEY "Checks with own key – $label API key (used only for the privacy and safety checks)" secret
        env_set "$BIFROST/env/bifrost.env" "$var" "$GUARD_KEY"
        unset GUARD_KEY
      fi
      GUARD_KEY_PROVIDERS="$GUARD_KEY_PROVIDERS $prov"
    done
    GUARD_KEY_PROVIDERS=${GUARD_KEY_PROVIDERS# }
    info "Privacy and safety checks with own API key: $GUARD_KEY_PROVIDERS (Bifrost key ${GUARD_KEY_PROVIDERS// /-guard, }-guard)"
  fi
fi
# Replacement models: every model in use whose provider is missing is answered by a replacement model – via a
# routing rule in Bifrost (the agent files keep their model; Bifrost redirects the request)
models_in_use() {  # lines "<model>|<used by>"
  local f
  for f in "$KIRA"/agents/*.env; do
    [ "$(basename "$f")" = groups.env ] && continue
    [ -n "$(env_get "$f" MODEL)" ] && echo "$(env_get "$f" MODEL)|agent $(env_get "$f" NAME)"
  done
  local ge="$KIRA/agents/groups.env"; [ -f "$ge" ] || ge="$ge.example"   # created from the template later on
  if [ -f "$ge" ]; then   # model groups of own agents (builder.<group>=model,model,…)
    sed -n 's/^builder\.\([^=]*\)=//p' "$ge" | tr -d '"' | tr ',' '\n' | sed 's/^ *//; s/ *$//; /^$/d' \
      | while read -r m; do echo "$m|model groups of own agents"; done
  fi
  echo "$SMALL_MODEL|titles, summaries and the image agent's prompts"
  if ! is_true PRIVACY_GUARD || is_true GUARD_TEST; then echo "$EMBEDDING_MODEL|document search (embeddings)"; fi
  is_true IMAGE_GENERATION && echo "$(image_id)|image generation"
  if is_true SPEECH; then
    echo "openai/$(setup_get STT_MODEL)|speech input"
    [ -n "$(setup_get TTS_MODEL)" ] && echo "openai/$(setup_get TTS_MODEL)|speech output"
  fi
  if is_true DOCS_ENABLED && is_true DOCS_VISION; then echo "$(setup_get DOCS_VISION_MODEL)|document sync (scans, handwriting)"; fi
  if is_true PRIVACY_GUARD && is_true GUARD_TEST; then
    local gm   # checks with an own key of their provider need no replacement
    for gm in "$(setup_get GUARD_TEST_PRIVACY_MODEL)|privacy guard test: privacy check" \
              "$(setup_get GUARD_TEST_SAFETY_MODEL)|privacy guard test: safety check"; do
      [[ " $GUARD_KEY_PROVIDERS " == *" ${gm%%/*} "* ]] || echo "$gm"
    done
  fi
}
REPL=" $(setup_get MODEL_REPLACEMENTS) "
declare -A USED_BY=()
while IFS='|' read -r m who; do
  [ -n "$m" ] || continue
  USED_BY[$m]="${USED_BY[$m]:+${USED_BY[$m]}, }$who"
done < <(models_in_use)
for m in $(printf '%s\n' "${!USED_BY[@]}" | sort); do
  prov=${m%%/*}
  [[ " $HAVE_PROVIDERS " == *" $prov "* ]] && continue
  [[ $prov == vllm ]] && continue
  [[ $REPL == *" $m="* ]] && continue
  optional=false; [[ ${USED_BY[$m]} != *agent* && ${USED_BY[$m]} != *titles* ]] && optional=true
  info "Model $m is used by: ${USED_BY[$m]} – but ${prov} is not set up."
  while :; do
    if [ "$optional" = true ]; then
      ask_optional val "Replacement model for $m (available: $HAVE_PROVIDERS – e.g. ${HAVE_PROVIDERS%% *}/…; empty = none, the function will not work)"
    else
      ask val "Replacement model for $m (available: $HAVE_PROVIDERS – e.g. ${HAVE_PROVIDERS%% *}/…)"
    fi
    [ -z "$val" ] && [ "$optional" = true ] && { warn "No replacement for $m – ${USED_BY[$m]} will not work."; break; }
    if [[ $val =~ $GUARD_MODEL_RE ]] && [[ " $HAVE_PROVIDERS " == *" ${val%%/*} "* ]]; then
      if [[ ${val%%/*} == azure ]] && [[ ",$(setup_get AZURE_DEPLOYMENTS)," != *",${val#azure/},"* ]]; then
        echo "  azure/${val#azure/}: no such deployment (AZURE_DEPLOYMENTS: $(setup_get AZURE_DEPLOYMENTS))." >&2; continue
      fi
      REPL="$REPL$m=$val "; break
    fi
    echo "  Form provider/model with an available provider ($HAVE_PROVIDERS)." >&2
  done
done
REPL=$(printf '%s\n' $REPL | sed '/^$/d' | sort -u | tr '\n' ' ' | sed 's/ $//')
setup_set MODEL_REPLACEMENTS "$REPL"
[ -n "$REPL" ] && info "Replacement models (Bifrost routing): $REPL"
# Fallback per chat model (Bifrost rules fb-…, generated on every run by scripts/model-fallbacks.py): the same model at
# the other OpenAI provider (OpenAI ↔ Azure OpenAI), then Claude ↔ GPT. Models without such a default (e.g. an Azure
# deployment with its own name) are asked once – MODEL_FALLBACKS in env/setup.env, "=none" = no fallback.
CHAT_MODELS=""
for m in "${!USED_BY[@]}"; do
  [[ ${USED_BY[$m]} =~ agent|model\ groups|titles|document\ sync ]] && CHAT_MODELS="$CHAT_MODELS $m"
done
fallback_env() {
  MODELS="$CHAT_MODELS" HAVE_PROVIDERS="$HAVE_PROVIDERS" AZURE_DEPLOYMENTS="$(setup_get AZURE_DEPLOYMENTS)" \
  IMAGE_MODELS="$(is_true IMAGE_GENERATION && image_id)" MODEL_REPLACEMENTS="$(setup_get MODEL_REPLACEMENTS)" \
  AZURE_FALLBACK_OUT="$(is_true AZURE_FALLBACK_OUT && echo true || echo false)" \
  MODEL_FALLBACKS="$FB" DEFAULT_FALLBACKS=$(model_get DEFAULT_FALLBACKS) OPENAI_MODELS=$(model_get OPENAI_MODELS) \
    python3 -I "$KIRA/scripts/model-fallbacks.py" "$1"
}
if [[ " $HAVE_PROVIDERS " == *" azure "* ]]; then
  ensure_yesno AZURE_FALLBACK_OUT "Fallback from Azure OpenAI to OpenAI or Claude when Azure fails? (no = Azure models fall back only to other Azure deployments – data stays in the Azure region)"
fi
FB=" $(setup_get MODEL_FALLBACKS) "
for m in $(fallback_env missing); do
  info "Model $m (${USED_BY[$m]:-replacement model}) has no fallback if its provider fails."
  # example: a model of another provider (outages hit a whole provider)
  ex=""
  for p in $HAVE_PROVIDERS; do
    [ "$p" = "${m%%/*}" ] && continue
    case $p in
      anthropic) ex="anthropic/$(model_get ANTHROPIC_MODELS | awk '{print $1}')" ;;
      openai) ex="openai/$(model_get OPENAI_MODELS | awk '{print $1}')" ;;
      azure) d=$(setup_get AZURE_DEPLOYMENTS); ex="azure/${d%%,*}" ;;
    esac
    break
  done
  while :; do
    ask_optional val "Fallback model for $m (available: $HAVE_PROVIDERS${ex:+ – e.g. $ex}; empty = none)"
    if [ -z "$val" ]; then FB="$FB$m=none "; break; fi
    if [[ $val =~ $GUARD_MODEL_RE ]] && [[ " $HAVE_PROVIDERS " == *" ${val%%/*} "* ]] && [ "$val" != "$m" ]; then
      if [[ ${val%%/*} == azure ]] && [[ ",$(setup_get AZURE_DEPLOYMENTS)," != *",${val#azure/},"* ]]; then
        echo "  azure/${val#azure/}: no such deployment (AZURE_DEPLOYMENTS: $(setup_get AZURE_DEPLOYMENTS))." >&2; continue
      fi
      FB="$FB$m=$val "; break
    fi
    echo "  Form provider/model with an available provider ($HAVE_PROVIDERS), not the model itself." >&2
  done
done
FB=$(printf '%s\n' $FB | sed '/^$/d' | sort -u | tr '\n' ' ' | sed 's/ $//')
setup_set MODEL_FALLBACKS "$FB"
FALLBACK_CHAINS=$(fallback_env chains) || die "fallback chains could not be computed (scripts/model-fallbacks.py)."
if is_true PRIVACY_GUARD && is_true GUARD_TEST; then
  # test mode: the checks go through Bifrost with an own virtual key that the guard does not check
  [ -n "$(env_get "$BIFROST/env/bifrost.env" VK_GUARD)" ] || env_set "$BIFROST/env/bifrost.env" VK_GUARD "sk-bf-$(random_hex 24)"
fi
DOCS_VISION_LOCAL_ON=false
is_true DOCS_ENABLED && is_true DOCS_VISION && [ "$(setup_get DOCS_VISION_MODE)" = local ] && DOCS_VISION_LOCAL_ON=true
if { { is_true PRIVACY_GUARD && ! is_true GUARD_TEST; } || [ "$DOCS_VISION_LOCAL_ON" = true ]; } \
   && [ -z "$(env_get "$BIFROST/env/bifrost.env" VLLM_API_KEY)" ]; then
  info "API key of the vLLM servers (vllm serve … --api-key <key>, the same on all of them)."
  ask_optional VLLM_KEY "vLLM API key (empty = generate one now)" secret
  if [ -z "$VLLM_KEY" ]; then
    VLLM_KEY=$(random_hex 24)
    info "New key generated – put it into the env files of the vLLM servers (grep ^VLLM_API_KEY $BIFROST/env/bifrost.env)."
  fi
  env_set "$BIFROST/env/bifrost.env" VLLM_API_KEY "$VLLM_KEY"
  unset VLLM_KEY
fi

BIFROST_JSON=$BIFROST/config/bifrost.json
HASH_BIFROST_BEFORE=$(file_hash "$BIFROST_JSON")
# the admin interface changed bifrost.json before this run (budgets, external services) – restart Bifrost at the end
[ "${KIRA_BIFROST_CHANGED:-}" = 1 ] && HASH_BIFROST_BEFORE=changed-before-this-run
if [ -f "$BIFROST_JSON" ]; then
  info "bifrost/config/bifrost.json exists – models, budgets and keys are kept; only logging switches are updated."
else
  info "Budgets in USD per time window – a request is rejected (HTTP 402) as soon as one of them is used up."
  ask_number B_LC_5H  "LibreChat (all users together): budget per 5 hours"
  ask_number B_LC_1W  "LibreChat: budget per week"
  ask_number B_LC_1M  "LibreChat: budget per month"
  # external services from bifrost.env (VK_EXT_<NAME>) – budget per day and month for each
  EXT_APPS=""; ext_1d=""; ext_1m=""
  mapfile -t EXT_ENVS < <(sed -n 's/^\(VK_EXT_[A-Z0-9_]*\)=.*/\1/p' "$BIFROST/env/bifrost.env")
  for ext_env in "${EXT_ENVS[@]}"; do
    ext_name=$(printf '%s' "${ext_env#VK_EXT_}" | tr 'A-Z_' 'a-z-')
    ask_number ext_1d "$ext_name: budget per day"
    ask_number ext_1m "$ext_name: budget per month"
    EXT_APPS="$EXT_APPS$ext_name|$ext_env|$ext_1d|$ext_1m;"
  done
  umask 022; mkdir -p "$BIFROST/config"; umask 077
  B_LC_5H=$B_LC_5H B_LC_1W=$B_LC_1W B_LC_1M=$B_LC_1M \
  EXT_APPS=$EXT_APPS ANTHROPIC_MODELS=$(model_get ANTHROPIC_MODELS) OPENAI_MODELS=$(model_get OPENAI_MODELS) \
  EXTERNAL_MODELS=$(model_get EXTERNAL_MODELS) \
  python3 -I - "$BIFROST_JSON" <<'PY'
import json, os, sys
b = lambda k: float(os.environ[k])
claude = os.environ["ANTHROPIC_MODELS"].split()      # kira/models.env
gpt = os.environ["OPENAI_MODELS"].split()
def vk(vid, name, desc, env, configs, rate=None):
    d = {"id": vid, "name": name, "description": desc, "value": f"env.{env}", "is_active": True,
         "calendar_aligned": True, "provider_configs": configs}
    if rate:
        d["rate_limit_id"] = rate
    return d
def pc(provider, models):
    return {"provider": provider, "weight": 1, "key_ids": ["*"], "allowed_models": models}
cfg = {
  "source_of_truth": "config.json",
  "encryption_key": "env.BIFROST_ENCRYPTION_KEY",
  "client": {
    "enforce_auth_on_inference": True, "enable_logging": True, "disable_content_logging": True,
    "log_retention_days": 90, "drop_excess_requests": True, "allow_direct_keys": False,
    "max_request_body_size_mb": 50, "allowed_origins": [], "logging_headers": []
  },
  "providers": {
    "anthropic": {"keys": [{"name": "anthropic-main", "value": "env.ANTHROPIC_API_KEY", "weight": 1, "models": claude}]},
    "openai": {"keys": [{"name": "openai-main", "value": "env.OPENAI_API_KEY", "weight": 1, "models": list(gpt)}]}
  },
  "governance": {
    "auth_config": {"is_enabled": True, "admin_username": "env.BIFROST_ADMIN_USER",
                    "admin_password": "env.BIFROST_ADMIN_PASSWORD"},
    "budgets": [
      {"id": "budget-librechat-5h", "max_limit": b("B_LC_5H"), "reset_duration": "5h", "virtual_key_id": "vk-librechat"},
      {"id": "budget-librechat-1w", "max_limit": b("B_LC_1W"), "reset_duration": "1w", "virtual_key_id": "vk-librechat"},
      {"id": "budget-librechat-1M", "max_limit": b("B_LC_1M"), "reset_duration": "1M", "virtual_key_id": "vk-librechat"},
    ],
    "rate_limits": [],
    "routing_rules": [],   # fallback (fb-…) and replacement (rp-…) rules: generated on every run below
    "virtual_keys": [
      vk("vk-librechat", "librechat", "KIRA (LibreChat) incl. document search, images, speech", "VK_LIBRECHAT",
         [pc("anthropic", list(claude)), pc("openai", list(gpt))])
    ]
  },
  "config_store": {"enabled": True, "type": "postgres",
                   "config": {"host": "db", "port": "5432", "user": "bifrost", "password": "env.BIFROST_DB_PASSWORD",
                              "db_name": "bifrost", "ssl_mode": "disable"}},
  "logs_store": {"enabled": True, "type": "postgres",
                 "config": {"host": "db", "port": "5432", "user": "bifrost", "password": "env.BIFROST_DB_PASSWORD",
                            "db_name": "bifrost", "ssl_mode": "disable"}}
}
# external services: own key, budget per day/month, 60 requests/minute, models EXTERNAL_MODELS (kira/models.env)
gov = cfg["governance"]
ext_models = {}
for m in os.environ["EXTERNAL_MODELS"].split():
    prov, _, name = m.partition("/")
    ext_models.setdefault(prov, []).append(name)
for entry in filter(None, os.environ.get("EXT_APPS", "").split(";")):
    name, env, day, month = entry.split("|")
    gov["budgets"] += [
        {"id": f"budget-{name}-1d", "max_limit": float(day), "reset_duration": "1d", "virtual_key_id": f"vk-{name}"},
        {"id": f"budget-{name}-1M", "max_limit": float(month), "reset_duration": "1M", "virtual_key_id": f"vk-{name}"},
    ]
    gov["rate_limits"].append({"id": f"rl-{name}", "request_max_limit": 60, "request_reset_duration": "1m"})
    gov["virtual_keys"].append(vk(f"vk-{name}", name, f"External service {name} via the LLM API", env,
                                  [pc(p, list(ms)) for p, ms in ext_models.items()], f"rl-{name}"))
if not gov["rate_limits"]:
    del gov["rate_limits"]
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    json.dump(cfg, fh, indent=2, ensure_ascii=False)
    fh.write("\n")
PY
  info "bifrost/config/bifrost.json created."
fi

# Update switches and required models in bifrost.json (on every run; only adds models, never removes them)
EXTRA_MODELS="${EMBEDDING_MODEL#openai/}"
# OpenAI models only (Azure: the deployment comes from AZURE_DEPLOYMENTS)
is_true IMAGE_GENERATION && [[ $(image_id) == openai/* ]] && EXTRA_MODELS="$EXTRA_MODELS $(image_id | cut -d/ -f2-)"
if is_true SPEECH; then
  EXTRA_MODELS="$EXTRA_MODELS $(setup_get STT_MODEL)"
  [ -n "$(setup_get TTS_MODEL)" ] && EXTRA_MODELS="$EXTRA_MODELS $(setup_get TTS_MODEL)"
fi
# CORS: only the Bifrost web interface itself (LibreChat calls Bifrost server-side and needs no CORS; Bifrost always
# allows its own origin and localhost) – keeps scripts on other origins (e.g. the KIRA page) away from the admin API
ORIGINS=""
[ -n "$(setup_get BIFROST_UI_DOMAIN)" ] && ORIGINS="https://$(setup_get BIFROST_UI_DOMAIN)"
log_days=$(days_of "$(setup_get BIFROST_LOG_RETENTION)" 1 3650 || echo 90)
GUARD_ON=false; is_true PRIVACY_GUARD && GUARD_ON=true
GUARD_TEST_ON=false; is_true PRIVACY_GUARD && is_true GUARD_TEST && GUARD_TEST_ON=true
DOCS_VK_ON=false; is_true DOCS_ENABLED && is_true DOCS_VISION && DOCS_VK_ON=true
# Onyx: own virtual key vk-onyx with a budget per day and month – only with Onyx (asked when the key is created)
ONYX_VK_ON=false; ONYX_B1D=""; ONYX_B1M=""
if is_true ONYX_ENABLED; then
  ONYX_VK_ON=true
  if ! grep -q '"vk-onyx"' "$BIFROST_JSON"; then
    ask_number ONYX_B1D "Onyx: budget per day"
    ask_number ONYX_B1M "Onyx: budget per month"
  fi
fi
EX_B5H=""; EX_B1W=""; EX_B1M=""
if [ "$EXEMPT_ON" = true ] && ! grep -q '"vk-librechat-exempt"' "$BIFROST_JSON"; then
  info "Agents without the privacy check (GUARD_EXEMPT=true) use an own virtual key with an own budget:"
  if [ "$APPLY" = true ] && [[ ! -v ANSWERS[EX_B5H] ]]; then
    # without questions (admin interface): the same upper limits as KIRA itself – changed under "Access and budgets"
    read -r EX_B5H EX_B1W EX_B1M < <(python3 -I - "$BIFROST_JSON" <<'PY'
import json, sys
limits = {b.get("reset_duration"): b.get("max_limit") for b in json.load(open(sys.argv[1], encoding="utf-8")).get("governance", {}).get("budgets", [])
          if b.get("virtual_key_id") == "vk-librechat"}
print(*(f"{float(limits[w]):g}" if isinstance(limits.get(w), (int, float)) else "" for w in ("5h", "1w", "1M")))
PY
    )
    [[ $EX_B5H =~ ^[0-9]+([.][0-9]+)?$ && $EX_B1W =~ ^[0-9]+([.][0-9]+)?$ && $EX_B1M =~ ^[0-9]+([.][0-9]+)?$ ]] \
      || die "the budgets of KIRA (vk-librechat) could not be read from $BIFROST_JSON – run bash /opt/kira/setup.sh on the server once, it asks for the budget of these agents."
    info "  the same limits as KIRA: $EX_B5H USD per 5 hours, $EX_B1W per week, $EX_B1M per month – change them in the admin interface under \"Access and budgets\"."
  else
    ask_number EX_B5H "Agents without privacy check: budget per 5 hours"
    ask_number EX_B1W "Agents without privacy check: budget per week"
    ask_number EX_B1M "Agents without privacy check: budget per month"
  fi
fi
EXEMPT_ON=$EXEMPT_ON EX_B5H=$EX_B5H EX_B1W=$EX_B1W EX_B1M=$EX_B1M \
ONYX_VK_ON=$ONYX_VK_ON ONYX_B1D=$ONYX_B1D ONYX_B1M=$ONYX_B1M \
DOCS_VK_ON=$DOCS_VK_ON DOCS_B1D=$(setup_get DOCS_BUDGET_1D) DOCS_B1M=$(setup_get DOCS_BUDGET_1M) \
DOCS_VISION_MODEL=$(setup_get DOCS_VISION_MODEL) DOCS_VISION_LOCAL_MODEL=$(setup_get DOCS_VISION_LOCAL_MODEL) \
DOCS_VISION_LOCAL_ON=$DOCS_VISION_LOCAL_ON DOCS_VISION_URL=$(setup_get DOCS_VISION_URL) \
GUARD_TEST_ON=$GUARD_TEST_ON GUARD_TEST_PRIVACY_MODEL=$(setup_get GUARD_TEST_PRIVACY_MODEL) \
GUARD_TEST_SAFETY_MODEL=$(setup_get GUARD_TEST_SAFETY_MODEL) \
GUARD_TEST_B1D=$(setup_get GUARD_TEST_BUDGET_1D) GUARD_TEST_B1M=$(setup_get GUARD_TEST_BUDGET_1M) \
GUARD_KEY_PROVIDERS=$GUARD_KEY_PROVIDERS \
HAVE_PROVIDERS=$HAVE_PROVIDERS MODEL_REPLACEMENTS=$(setup_get MODEL_REPLACEMENTS) FALLBACK_CHAINS=$FALLBACK_CHAINS \
AZURE_DEPLOYMENTS=$(setup_get AZURE_DEPLOYMENTS) IMAGE_ID=$(is_true IMAGE_GENERATION && image_id) \
GUARD_ON=$GUARD_ON GUARD_MODE=$(setup_get GUARD_MODE) GUARD_PRIVACY_URL=$(setup_get GUARD_PRIVACY_URL) \
GUARD_SAFETY_URL=$(setup_get GUARD_SAFETY_URL) GUARD_ANSWER_URL=$(setup_get GUARD_ANSWER_URL) \
GUARD_EMBEDDING_URL=$(setup_get GUARD_EMBEDDING_URL) GUARD_TIMEOUT=$(setup_get GUARD_TIMEOUT) \
GUARD_BLOCK_CATEGORIES=$(setup_get GUARD_BLOCK_CATEGORIES) GUARD_LOG_CATEGORIES=$(setup_get GUARD_LOG_CATEGORIES) \
GUARD_PRIVACY_LEVEL=$(setup_get GUARD_PRIVACY_LEVEL) GUARD_SAFETY_LEVEL=$(setup_get GUARD_SAFETY_LEVEL) GUARD_PRIVACY_MIN=$(setup_get GUARD_PRIVACY_MIN) \
GUARD_PRIVACY_STRONG=$(setup_get GUARD_PRIVACY_STRONG) \
GUARD_LANGUAGE=$(setup_get GUARD_LANGUAGE) KIRA_LANG=$KIRA_LANG GUARD_MESSAGES_FILE=$KIRA/env/guard-messages.json \
AGENTS_DIR=$KIRA/agents GUARD_DOCS_QUIET=$(setup_get GUARD_DOCS_QUIET) \
GUARD_MESSAGES_DEFAULT=$BIFROST/plugins/privacy-guard/kiraguard/guard/messages/de.json \
SEND_HEADERS=$(setup_get SEND_USER_HEADERS) LOG_CONTENT=$(setup_get LOG_CHAT_CONTENT) LOG_DAYS=${log_days:-90} \
ANTHROPIC_MODELS=$(model_get ANTHROPIC_MODELS) OPENAI_MODELS=$(model_get OPENAI_MODELS) ONYX_MODELS=$(model_get ONYX_MODELS) \
SMALL_MODEL=$SMALL_MODEL DOCS_VISION_DEFAULT=$(model_get DOCS_VISION_DEFAULT) \
EXTRA_MODELS=$EXTRA_MODELS ORIGINS=$ORIGINS python3 -I - "$BIFROST_JSON" <<'PY'
import json, os, re, sys
p = sys.argv[1]
c = json.load(open(p, encoding="utf-8"))
before = json.dumps(c, sort_keys=True)
cl = c.setdefault("client", {})
cl["disable_content_logging"] = os.environ["LOG_CONTENT"] != "true"
cl["logging_headers"] = (["x-librechat-user-email", "x-librechat-user-name", "x-librechat-user-id"]
                         if os.environ["SEND_HEADERS"] == "true" else [])
cl["allowed_origins"] = os.environ["ORIGINS"].split()
cl["log_retention_days"] = int(os.environ["LOG_DAYS"])
# models of the providers (kira/models.env) and the extra OpenAI models in use: added to the provider key and to
# vk-librechat – never removed (old names stay until removed in the Bifrost interface)
add = {"anthropic": os.environ["ANTHROPIC_MODELS"].split(),
       "openai": os.environ["OPENAI_MODELS"].split() + [m for m in os.environ["EXTRA_MODELS"].split() if m]}
for prov, names in add.items():
    keys = c.get("providers", {}).get(prov, {}).get("keys", [])
    if keys:
        models = keys[0].setdefault("models", [])
        models += [m for m in names if m not in models]
for vk in c.get("governance", {}).get("virtual_keys", []):
    if vk.get("id") != "vk-librechat":
        continue
    for pc in vk.get("provider_configs", []):
        if pc.get("provider") in add:
            allowed = pc.setdefault("allowed_models", [])
            allowed += [m for m in add[pc["provider"]] if m not in allowed]
E = os.environ
# Onyx (ONYX_ENABLED): vk-onyx with budget; switched off: key and budgets are removed
gov = c.setdefault("governance", {})
if E["ONYX_VK_ON"] == "true":
    if not any(v.get("id") == "vk-onyx" for v in gov.setdefault("virtual_keys", [])):
        onyx_models = {}
        for m in E["ONYX_MODELS"].split():   # kira/models.env
            prov, _, name = m.partition("/")
            onyx_models.setdefault(prov, []).append(name)
        gov["virtual_keys"].append({
            "id": "vk-onyx", "name": "onyx", "description": "Onyx (intranet search)", "value": "env.VK_ONYX",
            "is_active": True, "calendar_aligned": True, "provider_configs": [
                {"provider": p, "weight": 1, "key_ids": ["*"], "allowed_models": ms} for p, ms in onyx_models.items()]})
        gov["budgets"] = [b for b in gov.get("budgets", []) if b.get("virtual_key_id") != "vk-onyx"] + [
            {"id": "budget-onyx-1d", "max_limit": float(E["ONYX_B1D"] or 2), "reset_duration": "1d", "virtual_key_id": "vk-onyx"},
            {"id": "budget-onyx-1M", "max_limit": float(E["ONYX_B1M"] or 10), "reset_duration": "1M", "virtual_key_id": "vk-onyx"}]
else:
    gov["virtual_keys"] = [v for v in gov.get("virtual_keys", []) if v.get("id") != "vk-onyx"]
    gov["budgets"] = [b for b in gov.get("budgets", []) if b.get("virtual_key_id") != "vk-onyx"]
# document sync (stack docs, DOCS_VISION): vk-docs only for the image model, budget per day and month from setup.env.
# Switched off: key and budgets are removed.
gov = c.setdefault("governance", {})
vks = gov.setdefault("virtual_keys", [])
gov["virtual_keys"] = vks = [v for v in vks if v.get("id") != "vk-docs"]
gov["budgets"] = [b for b in gov.get("budgets", []) if b.get("virtual_key_id") != "vk-docs"]
if E["DOCS_VK_ON"] == "true":
    def split_model(m):
        prov, _, name = m.partition("/")
        return prov, name
    pcs = {}
    for m in [E["DOCS_VISION_MODEL"] or E["DOCS_VISION_DEFAULT"], E["DOCS_VISION_LOCAL_MODEL"]]:
        if m:
            prov, name = split_model(m)
            if name not in pcs.setdefault(prov, []):
                pcs[prov].append(name)
    if E["GUARD_ON"] == "true" and E["GUARD_TEST_ON"] != "true":   # the guard answers locally – the key needs the answer model
        prov, name = split_model("vllm/kira-answer")
        pcs.setdefault(prov, [])
        if name not in pcs[prov]:
            pcs[prov].append(name)
    vks.append({"id": "vk-docs", "name": "docs", "description": "KIRA document sync (image model for scans)",
                "value": "env.VK_DOCS", "is_active": True, "calendar_aligned": True,
                "provider_configs": [{"provider": p, "weight": 1, "key_ids": ["*"], "allowed_models": ms}
                                     for p, ms in pcs.items()]})
    gov["budgets"] += [
        {"id": "budget-docs-1d", "max_limit": float(E["DOCS_B1D"] or 5), "reset_duration": "1d", "virtual_key_id": "vk-docs"},
        {"id": "budget-docs-1M", "max_limit": float(E["DOCS_B1M"] or 50), "reset_duration": "1M", "virtual_key_id": "vk-docs"}]
# Privacy guard (kira/PRIVACY-GUARD.md): vLLM provider (local answers, embeddings), vk-librechat may use it, plugin.
# Switched off: all three are removed again, Bifrost works as before.
lc_vk = next((v for v in c.get("governance", {}).get("virtual_keys", []) if v.get("id") == "vk-librechat"), None)
plugins = [x for x in c.get("plugins", []) if x.get("name") != "privacy-guard"]
split = lambda s, d: [x.strip() for x in (s or d).split(",") if x.strip()]
guard_common = {
    "mode": E["GUARD_MODE"] or "observe",
    "title_alias": "kira/title", "title_model": E["SMALL_MODEL"],
    # the document sync's key is checked like the chats (images with personal data: local or not sent) – not with a
    # local image model (nothing leaves the house)
    "guarded_key_envs": ["VK_LIBRECHAT"] + (["VK_DOCS"] if E["DOCS_VK_ON"] == "true"
                                            and E["DOCS_VISION_LOCAL_ON"] != "true" else []),
    "timeout_seconds": int(E["GUARD_TIMEOUT"] or (20 if E["GUARD_TEST_ON"] == "true" else 8)),
    # safety findings: strictness 1–10 (PRIVACY-GUARD.md, default 5); GUARD_BLOCK_CATEGORIES / GUARD_LOG_CATEGORIES
    # override it (expert setting, below)
    "safety_level": int(E["GUARD_SAFETY_LEVEL"]) if E["GUARD_SAFETY_LEVEL"].strip().isdigit() else
                    (5 if not E["GUARD_SAFETY_LEVEL"].strip() else 0),
    # personal data: strictness 1–10 (PRIVACY-GUARD.md, default 5: three different details, a name alone is no hit)
    "privacy_level": int(E["GUARD_PRIVACY_LEVEL"]) if E["GUARD_PRIVACY_LEVEL"].strip().isdigit() else
                     (5 if not E["GUARD_PRIVACY_LEVEL"].strip() else 0),
    # texts users see: language de/en (plugin file messages/<language>.json), own texts from env/guard-messages.json
    "language": E["GUARD_LANGUAGE"] or E["KIRA_LANG"]}
if E["GUARD_PRIVACY_STRONG"].strip():   # own list of strong categories (comma-separated), otherwise the plugin default
    guard_common["privacy_strong"] = split(E["GUARD_PRIVACY_STRONG"], "")
if not 1 <= guard_common["privacy_level"] <= 10:
    sys.exit("ERROR: GUARD_PRIVACY_LEVEL in env/setup.env – a number from 1 to 10.")
if not 1 <= guard_common["safety_level"] <= 10:
    sys.exit("ERROR: GUARD_SAFETY_LEVEL in env/setup.env – a number from 1 to 10.")
if E["GUARD_BLOCK_CATEGORIES"].strip():  # expert override: Unsafe in these categories is refused, in no other
    guard_common["block_categories"] = split(E["GUARD_BLOCK_CATEGORIES"], "")
if E["GUARD_LOG_CATEGORIES"].strip():    # expert override: findings in these categories are only counted
    guard_common["log_categories"] = split(E["GUARD_LOG_CATEGORIES"], "")
if E["GUARD_PRIVACY_MIN"].strip():      # expert override of the level: number of different weak details
    if not E["GUARD_PRIVACY_MIN"].strip().isdigit() or not 1 <= int(E["GUARD_PRIVACY_MIN"]) <= 99:
        sys.exit("ERROR: GUARD_PRIVACY_MIN in env/setup.env – a number from 1 to 99 or empty.")
    guard_common["privacy_min_indicators"] = int(E["GUARD_PRIVACY_MIN"])
if guard_common["language"] not in ("de", "en"):   # the plugin would not start – stop here instead
    sys.exit(f"ERROR: GUARD_LANGUAGE={guard_common['language']!r} in env/setup.env – de, en or empty.")
if E["GUARD_ON"] == "true" and os.path.isfile(E["GUARD_MESSAGES_FILE"]):
    try:
        own = json.load(open(E["GUARD_MESSAGES_FILE"], encoding="utf-8"))
    except ValueError as e:
        sys.exit(f"ERROR: {E['GUARD_MESSAGES_FILE']} is not valid JSON: {e}")
    if not isinstance(own, dict):
        sys.exit(f"ERROR: {E['GUARD_MESSAGES_FILE']} must be an object of texts (see PRIVACY-GUARD.md, section \"Texts\").")
    own = {k: v for k, v in own.items() if not k.startswith("_")}
    known = json.load(open(E["GUARD_MESSAGES_DEFAULT"], encoding="utf-8"))
    for k, v in own.items():
        if k not in known:
            sys.exit(f"ERROR: {E['GUARD_MESSAGES_FILE']}: unknown text \"{k}\" (keys as in {E['GUARD_MESSAGES_DEFAULT']}).")
        if isinstance(known[k], dict) != isinstance(v, dict) or (isinstance(v, str) and not v.strip()):
            sys.exit(f"ERROR: {E['GUARD_MESSAGES_FILE']}: \"{k}\" must be " +
                     ("an object" if isinstance(known[k], dict) else "a non-empty text") + ".")
    guard_common["messages"] = own
# the instructions of the fixed agents (agents/NN-name.md and .en.md, written by the administrator) are not checked
# where they appear in the system prompt: names in them are there on purpose. What users write is checked as before.
if E["GUARD_ON"] == "true" and os.path.isdir(E["AGENTS_DIR"]):
    prompts = []
    for name in sorted(os.listdir(E["AGENTS_DIR"])):
        if name.endswith(".md") and re.match(r"^[0-9]+-", name):
            with open(os.path.join(E["AGENTS_DIR"], name), encoding="utf-8") as fh:
                text = fh.read().replace("\r\n", "\n").replace("\t", "    ").strip()
            if text and text not in prompts:
                prompts.append(text)
    if prompts:
        guard_common["trusted_prompts"] = prompts
# GUARD_DOCS_QUIET: what an agent finds in its own document folder (docs-search: dokumente_suchen, dokument_lesen) is
# checked and counted, but no reason for a notice or a local answer – the documents were put there on purpose
if E["GUARD_ON"] == "true" and E["GUARD_DOCS_QUIET"].strip().lower() == "true":
    guard_common["quiet_tools"] = ["dokumente_suchen", "dokument_lesen"]
# Test mode (GUARD_TEST): checks and answers by cloud models via Bifrost itself; own key vk-guard with budget, Azure
# OpenAI as provider if a model is azure/<deployment>. Switched off: key, budgets and the Azure provider are removed.
gov["virtual_keys"] = [v for v in gov.get("virtual_keys", []) if v.get("id") != "vk-guard"]
gov["budgets"] = [b for b in gov.get("budgets", []) if b.get("virtual_key_id") != "vk-guard"]
provs = c.setdefault("providers", {})
test_models = ([E["GUARD_TEST_PRIVACY_MODEL"], E["GUARD_TEST_SAFETY_MODEL"]]
               if E["GUARD_TEST_ON"] == "true" else [])
have = set(E["HAVE_PROVIDERS"].split())
# Azure OpenAI (AZURE_ENDPOINT, AZURE_DEPLOYMENTS): provider "azure", deployment name = model name
azure_deps = sorted({d for d in E["AZURE_DEPLOYMENTS"].split(",") if d}
                    | {m.split("/", 1)[1] for m in test_models + [E["IMAGE_ID"]] if m.startswith("azure/")})
provs.pop("azure", None)
if "azure" in have:
    provs["azure"] = {"keys": [{"name": "azure-main", "value": "env.AZURE_API_KEY", "weight": 1, "models": azure_deps,
                                "azure_key_config": {"endpoint": "env.AZURE_ENDPOINT"}}]}
for m in test_models:                 # Claude/OpenAI models of the test must be known to their provider
    prov, name = m.split("/", 1)
    keys = provs.get(prov, {}).get("keys") or []
    if prov != "azure" and keys and name not in keys[0].setdefault("models", []):
        keys[0]["models"].append(name)
def allow(vk, model):
    prov, name = model.split("/", 1)
    pc = next((x for x in vk.setdefault("provider_configs", []) if x.get("provider") == prov), None)
    if pc is None:
        pc = {"provider": prov, "weight": 1, "key_ids": ["*"], "allowed_models": []}
        vk["provider_configs"].append(pc)
    if name not in pc.setdefault("allowed_models", []):
        pc["allowed_models"].append(name)
if E["GUARD_ON"] == "true" and E["GUARD_TEST_ON"] == "true":
    c.get("providers", {}).pop("vllm", None)
    guard_vk = {"id": "vk-guard", "name": "guard", "description": "KIRA privacy guard – checks in test mode",
                "value": "env.VK_GUARD", "is_active": True, "calendar_aligned": True, "provider_configs": []}
    for m in test_models:
        allow(guard_vk, m)
    gov["virtual_keys"].append(guard_vk)
    gov["budgets"] += [
        {"id": "budget-guard-1d", "max_limit": float(E["GUARD_TEST_B1D"] or 5), "reset_duration": "1d", "virtual_key_id": "vk-guard"},
        {"id": "budget-guard-1M", "max_limit": float(E["GUARD_TEST_B1M"] or 50), "reset_duration": "1M", "virtual_key_id": "vk-guard"}]
    if lc_vk is not None:
        lc_vk["provider_configs"] = [x for x in lc_vk.get("provider_configs", []) if x.get("provider") != "vllm"]
    plugins.append({"enabled": True, "name": "privacy-guard", "path": "/app/plugins/privacy-guard.so",
                    "placement": "pre_builtin", "order": 0, "config": dict(guard_common, **{
        "privacy_backend": "bifrost", "privacy_model": E["GUARD_TEST_PRIVACY_MODEL"],
        "safety_backend": "bifrost", "safety_model": E["GUARD_TEST_SAFETY_MODEL"],
        "bifrost_url": "http://127.0.0.1:8080", "bifrost_key_env": "VK_GUARD",
        # nothing is refused or rewritten: the agent model answers, the user gets a notice what live operation would do
        "test_mode": True})})
elif E["GUARD_ON"] == "true":
    def vkey(name, model, url):
        return {"name": name, "value": "env.VLLM_API_KEY", "weight": 1, "models": [model],
                "vllm_key_config": {"url": url.rstrip("/"), "model_name": model}}
    c.setdefault("providers", {})["vllm"] = {
        "keys": [vkey("vllm-answer", "kira-answer", E["GUARD_ANSWER_URL"]),
                 vkey("vllm-embedding", "kira-embedding", E["GUARD_EMBEDDING_URL"])],
        # vLLM is in the LAN: Bifrost blocks private addresses unless allowed; long local answers need time
        "network_config": {"allow_private_network": True, "default_request_timeout_in_seconds": 600,
                           "stream_idle_timeout_in_seconds": 300, "max_retries": 0}}
    if lc_vk is not None:
        pcs = [x for x in lc_vk.get("provider_configs", []) if x.get("provider") != "vllm"]
        pcs.append({"provider": "vllm", "weight": 1, "key_ids": ["*"], "allowed_models": ["kira-answer", "kira-embedding"]})
        lc_vk["provider_configs"] = pcs
    plugins.append({"enabled": True, "name": "privacy-guard", "path": "/app/plugins/privacy-guard.so",
                    "placement": "pre_builtin", "order": 0, "config": dict(guard_common, **{
        "privacy_url": E["GUARD_PRIVACY_URL"].rstrip("/"), "privacy_model": "kira-privacy",
        "safety_url": E["GUARD_SAFETY_URL"].rstrip("/"), "safety_model": "kira-safety",
        "answer_model": "vllm/kira-answer", "api_key_env": "VLLM_API_KEY"})})
else:
    c.get("providers", {}).pop("vllm", None)
    if lc_vk is not None:
        lc_vk["provider_configs"] = [x for x in lc_vk.get("provider_configs", []) if x.get("provider") != "vllm"]
# Local image model of the document sync (DOCS_VISION_MODE=local): key vllm-vision in the vLLM provider
if E["DOCS_VISION_LOCAL_ON"] == "true":
    vp = c.setdefault("providers", {}).setdefault("vllm", {"keys": [], "network_config": {
        "allow_private_network": True, "default_request_timeout_in_seconds": 600,
        "stream_idle_timeout_in_seconds": 300, "max_retries": 0}})
    vp["keys"] = [k for k in vp.get("keys", []) if k.get("name") != "vllm-vision"] + [
        {"name": "vllm-vision", "value": "env.VLLM_API_KEY", "weight": 1, "models": ["kira-vision"],
         "vllm_key_config": {"url": E["DOCS_VISION_URL"].rstrip("/"), "model_name": "kira-vision"}}]
if plugins:
    c["plugins"] = plugins
else:
    c.pop("plugins", None)
# Model providers that are not set up (no key): removed; their models go to the replacement models from setup.env
# (MODEL_REPLACEMENTS "provider/model=provider/model …") – one routing rule per model, the virtual keys may use the
# replacement instead.
repl = dict(x.split("=", 1) for x in E["MODEL_REPLACEMENTS"].split() if "=" in x)
chains = json.loads(E.get("FALLBACK_CHAINS") or "{}")   # {"<model>": ["<fallback>", …]}
for prov in ("anthropic", "openai"):
    if prov not in have:
        provs.pop(prov, None)
if lc_vk is not None and "azure" in have:
    for d in azure_deps:
        allow(lc_vk, "azure/" + d)
for m in set(repl.values()):           # replacement targets must be known to their provider
    prov, name = m.split("/", 1)
    keys = provs.get(prov, {}).get("keys") or []
    if keys and name not in keys[0].setdefault("models", []):
        keys[0]["models"].append(name)
missing = lambda prov: prov not in have and prov in ("anthropic", "openai", "azure")
own_guard = set(E["GUARD_KEY_PROVIDERS"].split()) if E["GUARD_ON"] == "true" and E["GUARD_TEST_ON"] == "true" else set()
for v in gov.get("virtual_keys", []):
    kept = []
    for pcfg in v.get("provider_configs", []):
        if missing(pcfg.get("provider")) and not (v.get("id") == "vk-guard" and pcfg.get("provider") in own_guard):
            for name in pcfg.get("allowed_models", []):
                target = repl.get(f"{pcfg['provider']}/{name}")
                if target:
                    kept.append(target)
        else:
            kept.append(pcfg)
    v["provider_configs"] = [x for x in kept if isinstance(x, dict)]
    for target in [x for x in kept if isinstance(x, str)]:
        allow(v, target)
    if not v["provider_configs"]:
        print(f"WARNING: virtual key {v.get('id')} has no model left (provider missing, no replacement).")
# fb-… and rp-… are generated here on every run; own rules (other ids) stay
rules = [r for r in gov.get("routing_rules", []) if not str(r.get("id", "")).startswith(("rp-", "fb-"))]
def rule_ok(r):
    provs_in = set(re.findall(r'provider == "([a-z]+)"', r.get("cel_expression", "")))
    provs_in |= {f.split("/", 1)[0] for f in r.get("fallbacks", []) if isinstance(f, str)}
    return not any(missing(p) for p in provs_in)
rules = [r for r in rules if rule_ok(r)]
for i, (src, dst) in enumerate(sorted(repl.items())):
    sp, sm = src.split("/", 1)
    dp, dm = dst.split("/", 1)
    if not missing(sp) or missing(dp):
        continue
    rule = {"id": f"rp-{i + 1}", "name": f"Replacement {src} → {dst}", "enabled": True, "scope": "global",
            "priority": 10 + i, "cel_expression": f'provider == "{sp}" && model.endsWith("{sm}")',
            "targets": [{"provider": dp, "model": dm, "weight": 1}]}
    if chains.get(dst):                # the replacement falls back like the model itself
        rule["fallbacks"] = chains[dst]
    rules.append(rule)
# Fallback per chat model in use (scripts/model-fallbacks.py): on any error of the provider (outage, overload, rate
# limit, unknown model) Bifrost tries the chain in order. Not for the checks of the privacy guard (vk-guard): they stay
# with the provider chosen for them.
for i, (m, chain) in enumerate(sorted(chains.items())):
    mp, mm = m.split("/", 1)
    if not chain or missing(mp):
        continue
    rules.append({"id": f"fb-{i + 1}", "name": f"Fallback {m} → {', '.join(chain)}", "enabled": True,
                  "scope": "global", "priority": 100 + i,
                  "cel_expression": f'provider == "{mp}" && (model == "{mm}" || model.endsWith("/{mm}"))'
                                    ' && virtual_key_id != "vk-guard"',
                  "targets": [{"weight": 1}], "fallbacks": chain})
gov["routing_rules"] = rules
# fallback targets: known to their provider and allowed for every virtual key that may use the model
targets = {t for chain in chains.values() for t in chain}
for t in targets:
    tp, tm = t.split("/", 1)
    keys = provs.get(tp, {}).get("keys") or []
    if tp != "azure" and keys and keys[0].get("models") and tm not in keys[0]["models"]:
        keys[0]["models"].append(tm)
for v in gov.get("virtual_keys", []):
    if v.get("id") == "vk-guard":
        continue
    may = {f"{pc.get('provider')}/{n}" for pc in v.get("provider_configs", []) for n in pc.get("allowed_models", [])}
    for m in sorted(may):
        for t in chains.get(m, []):
            allow(v, t)
# Own provider key for the checks (GUARD_KEY_PROVIDERS): key <provider>-guard next to <provider>-main, vk-guard may use
# only that key, all other virtual keys only the main key – so the checks show up separately at the provider.
# Switched off: the -guard keys are removed and the virtual keys may use all keys again.
guard_provs = own_guard
for prov, pcfg in list(provs.items()):
    pcfg["keys"] = [k for k in pcfg.get("keys", []) if k.get("name") != f"{prov}-guard"]
    for k in pcfg["keys"]:
        if k.get("name") == f"{prov}-main":
            k["id"] = k["name"]
for prov in sorted(guard_provs):
    names = sorted({m.split("/", 1)[1] for m in test_models if m.startswith(prov + "/")})
    key = {"id": f"{prov}-guard", "name": f"{prov}-guard", "value": f"env.{prov.upper()}_API_KEY_GUARD",
           "weight": 1, "models": names}
    if prov == "azure":
        key["azure_key_config"] = {"endpoint": "env.AZURE_GUARD_ENDPOINT"}
    provs.setdefault(prov, {}).setdefault("keys", []).append(key)
for v in gov.get("virtual_keys", []):
    for pcfg in v.get("provider_configs", []):
        prov = pcfg.get("provider")
        if prov not in ("anthropic", "openai", "azure"):
            continue
        if prov in guard_provs:
            pcfg["key_ids"] = [f"{prov}-guard" if v.get("id") == "vk-guard" else f"{prov}-main"]
        else:
            pcfg["key_ids"] = ["*"]
if guard_provs:   # replacement rules (provider without main key) must not catch the checks on their own key
    for r in rules:
        sp = re.match(r'provider == "([a-z]+)"', r.get("cel_expression", ""))
        if str(r.get("id", "")).startswith("rp-") and sp and sp.group(1) in guard_provs:
            r["cel_expression"] += ' && virtual_key_id != "vk-guard"'
# agents without the privacy check (GUARD_EXEMPT): vk-librechat-exempt – the same providers and models as vk-librechat
# (copied on every run), but not in the guard's checked keys; own budgets. Off: key and budgets are removed.
vks = gov.setdefault("virtual_keys", [])
old_ex = next((v for v in vks if v.get("id") == "vk-librechat-exempt"), None)
gov["virtual_keys"] = vks = [v for v in vks if v.get("id") != "vk-librechat-exempt"]
if E["EXEMPT_ON"] == "true":
    lc_vk = next((v for v in vks if v.get("id") == "vk-librechat"), None)
    if lc_vk:
        ex = json.loads(json.dumps(lc_vk))
        ex.update({"id": "vk-librechat-exempt", "name": "librechat-exempt", "value": "env.VK_LIBRECHAT_EXEMPT",
                   "description": "KIRA agents without the privacy check (GUARD_EXEMPT=true, members of GUARD_EXEMPT_GROUP only)"})
        vks.append(ex)
    if not old_ex:
        gov["budgets"] = [b for b in gov.get("budgets", []) if b.get("virtual_key_id") != "vk-librechat-exempt"] + [
            {"id": "budget-librechat-exempt-5h", "max_limit": float(E["EX_B5H"] or 5), "reset_duration": "5h", "virtual_key_id": "vk-librechat-exempt"},
            {"id": "budget-librechat-exempt-1w", "max_limit": float(E["EX_B1W"] or 20), "reset_duration": "1w", "virtual_key_id": "vk-librechat-exempt"},
            {"id": "budget-librechat-exempt-1M", "max_limit": float(E["EX_B1M"] or 50), "reset_duration": "1M", "virtual_key_id": "vk-librechat-exempt"}]
else:
    gov["budgets"] = [b for b in gov.get("budgets", []) if b.get("virtual_key_id") != "vk-librechat-exempt"]
if json.dumps(c, sort_keys=True) != before:
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(c, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print("bifrost.json: logging switches, retention, models (embeddings/images/speech), document key and/or privacy guard updated.")
PY
chmod 644 "$BIFROST_JSON"
HASH_BIFROST_AFTER=$(file_hash "$BIFROST_JSON")

# ---------------------------------------------------------------- 4. KIRA / LibreChat
section "KIRA (LibreChat)"
LC_ENV=$KIRA/env/librechat.env
LC_EXISTED=false; [ -f "$LC_ENV" ] && LC_EXISTED=true
if [ -f "$LC_ENV" ]; then
  info "kira/env/librechat.env exists – secrets unchanged."
else
  KC_FILE=$KIRA/env/keycloak-client.env
  if [ -f "$KC_FILE" ]; then
    sed -i 's/\r$//' "$KC_FILE"
    CLIENT_ID=$(env_get "$KC_FILE" OAUTH_CLIENT_ID)
    CLIENT_SECRET=$(env_get "$KC_FILE" OAUTH_CLIENT_SECRET)
    ISSUER=$(env_get "$KC_FILE" OPENID_PROVIDER_URL); ISSUER=${ISSUER%/.well-known/openid-configuration}
    [ -n "$CLIENT_ID" ] && [ -n "$CLIENT_SECRET" ] && [ -n "$ISSUER" ] || die "$KC_FILE is incomplete."
    info "Keycloak client $CLIENT_ID taken from env/keycloak-client.env ($ISSUER)."
  else
    info "Keycloak client: values from the Keycloak server (or place the file at $KC_FILE and run setup.sh again)."
    ask ISSUER        "Keycloak issuer (https://id.example.com/realms/<realm>)"
    ask CLIENT_ID     "Keycloak client ID"
    ask CLIENT_SECRET "Keycloak client secret" secret
  fi
  ISSUER=${ISSUER%/}
  [[ $ISSUER == https://*/realms/* ]] || die "unexpected issuer '$ISSUER' (expected https://…/realms/<realm>)."
  MONGO_PW=$(random_hex 24); MEILI_KEY=$(random_hex 24); JWT=$(random_hex); RAG_PW=$(random_hex 24)
  cat > "$KIRA/env/mongodb.env" <<EOF
# MongoDB – generated by setup.sh. Only takes effect on first start (empty volume).
MONGO_INITDB_ROOT_USERNAME=librechat
MONGO_INITDB_ROOT_PASSWORD=$MONGO_PW
EOF
  printf '# Meilisearch – generated by setup.sh\nMEILI_MASTER_KEY=%s\n' "$MEILI_KEY" > "$KIRA/env/meilisearch.env"
  cat > "$KIRA/env/vectordb.env" <<EOF
# pgvector for the RAG API – generated by setup.sh. Only takes effect on first start (empty volume).
POSTGRES_DB=rag
POSTGRES_USER=rag
POSTGRES_PASSWORD=$RAG_PW
EOF
  cat > "$KIRA/env/rag.env" <<EOF
# RAG API (document search) – generated by setup.sh. JWT_SECRET must match the one in librechat.env.
POSTGRES_DB=rag
POSTGRES_USER=rag
POSTGRES_PASSWORD=$RAG_PW
JWT_SECRET=$JWT
EMBEDDINGS_PROVIDER=openai
EMBEDDINGS_MODEL=$EMBEDDING_MODEL
RAG_OPENAI_API_KEY=$VK_LIBRECHAT
RAG_OPENAI_BASEURL=http://bifrost:8080/v1
EOF
  cat > "$LC_ENV" <<EOF
# LibreChat – generated by setup.sh. Values marked "(setup)" are updated by setup.sh on every run.
HOST=0.0.0.0
PORT=3080
NODE_ENV=production
DOMAIN_CLIENT=https://$DOMAIN
DOMAIN_SERVER=https://$DOMAIN
NO_INDEX=true
APP_TITLE=KIRAhub
HELP_AND_FAQ_URL=/
CUSTOM_FOOTER="(setup)"
MONGO_URI=mongodb://librechat:$MONGO_PW@mongodb:27017/LibreChat?authSource=admin
CREDS_KEY=$(random_hex 32)
CREDS_IV=$(random_hex 16)
JWT_SECRET=$JWT
JWT_REFRESH_SECRET=$(random_hex)
# Chat search
SEARCH=true
MEILI_HOST=http://meilisearch:7700
MEILI_MASTER_KEY=$MEILI_KEY
MEILI_NO_ANALYTICS=true
# Document search
RAG_API_URL=http://rag_api:8000
# Login via Keycloak SSO only (roles from the "roles" claim in the ID token)
ALLOW_EMAIL_LOGIN=false
ALLOW_REGISTRATION=false
ALLOW_SOCIAL_LOGIN=true
ALLOW_SOCIAL_REGISTRATION=true
ALLOW_PASSWORD_RESET=false
ALLOW_ACCOUNT_DELETION=false
ALLOW_SHARED_LINKS=false
ALLOW_SHARED_LINKS_PUBLIC=false
OPENID_ISSUER=$ISSUER
OPENID_CLIENT_ID=$CLIENT_ID
OPENID_CLIENT_SECRET=$CLIENT_SECRET
OPENID_SESSION_SECRET=$(random_hex)
OPENID_SCOPE="openid profile email"
OPENID_CALLBACK_URL=/oauth/openid/callback
OPENID_REQUIRED_ROLE=user,admin
OPENID_REQUIRED_ROLE_TOKEN_KIND=id
OPENID_REQUIRED_ROLE_PARAMETER_PATH=roles
OPENID_ADMIN_ROLE=admin
OPENID_ADMIN_ROLE_TOKEN_KIND=id
OPENID_ADMIN_ROLE_PARAMETER_PATH=roles
OPENID_BUTTON_LABEL="Anmelden"
OPENID_AUTO_REDIRECT=true
OPENID_USE_PKCE=true
OPENID_USE_END_SESSION_ENDPOINT=true
# Many users behind one shared IP (NAT): IP limits and IP bans would hit everyone
LIMIT_MESSAGE_IP=false
LOGIN_MAX=300
LOGIN_WINDOW=5
BAN_VIOLATIONS=false
# Bifrost (virtual key vk-librechat) – chat, images, speech
BIFROST_API_KEY=$VK_LIBRECHAT
IMAGE_GEN_OAI_API_KEY=$VK_LIBRECHAT
IMAGE_GEN_OAI_BASEURL=http://bifrost:8080/v1
STT_API_KEY=$VK_LIBRECHAT
TTS_API_KEY=$VK_LIBRECHAT
# Web search (stack websearch, internal only) – Firecrawl without its own authentication, the key is a placeholder
SEARXNG_INSTANCE_URL=http://searxng:8080
FIRECRAWL_API_URL=http://firecrawl:3002
FIRECRAWL_API_KEY=fc-$(random_hex 16)
FIRECRAWL_VERSION=v2
# Intranet (Onyx): API key from the Onyx admin area (README) – empty = agent "Intranet" hidden
ONYX_API_KEY=
DEBUG_LOGGING=false
CONSOLE_JSON=false
EOF
  unset CLIENT_SECRET MONGO_PW MEILI_KEY JWT RAG_PW
  info "kira/env/librechat.env, mongodb.env, meilisearch.env, vectordb.env, rag.env created."
fi
# (setup) update derived values on every run
# domain (KIRA_DOMAIN) – a changed domain also needs DNS, the Keycloak redirect URIs and a new certificate
env_set "$LC_ENV" DOMAIN_CLIENT "https://$DOMAIN"
env_set "$LC_ENV" DOMAIN_SERVER "https://$DOMAIN"
# label of the login button in the language of KIRA (an own label in librechat.env is kept)
btn=$(env_get "$LC_ENV" OPENID_BUTTON_LABEL)
if [ -z "$btn" ] || [ "$btn" = Anmelden ] || [ "$btn" = "Log in" ]; then
  if [ "$KIRA_LANG" = en ]; then env_set "$LC_ENV" OPENID_BUTTON_LABEL "Log in"; else env_set "$LC_ENV" OPENID_BUTTON_LABEL "Anmelden"; fi
fi
# Login duration: the LibreChat session (refresh token) is valid this long from login, then SSO again
env_set "$LC_ENV" REFRESH_TOKEN_EXPIRY "$login_ms"
if [ -n "$UPSTREAM_IP" ]; then env_set "$LC_ENV" TRUST_PROXY 2; else env_set "$LC_ENV" TRUST_PROXY 1; fi
# Message limit per user (per minute; when exceeded the user gets a notice, no ban – BAN_VIOLATIONS=false)
msg_limit=$(setup_get MESSAGE_LIMIT); msg_limit=${msg_limit:-20}
if [ "$msg_limit" = 0 ]; then
  env_set "$LC_ENV" LIMIT_MESSAGE_USER false
else
  env_set "$LC_ENV" LIMIT_MESSAGE_USER true
  env_set "$LC_ENV" MESSAGE_USER_MAX "$msg_limit"
  env_set "$LC_ENV" MESSAGE_USER_WINDOW 1
fi
# Document search: with the privacy guard the embeddings are computed locally (vLLM), otherwise (and in the test mode
# of the guard) by OpenAI
RAG_ENV=$KIRA/env/rag.env
EMB_BEFORE=$(env_get "$RAG_ENV" EMBEDDINGS_MODEL)
if is_true PRIVACY_GUARD && ! is_true GUARD_TEST; then
  env_set "$RAG_ENV" EMBEDDINGS_MODEL "vllm/kira-embedding"
  env_set "$RAG_ENV" RAG_CHECK_EMBEDDING_CTX_LENGTH false   # no OpenAI tokenizer: send text, not token IDs
else
  env_set "$RAG_ENV" EMBEDDINGS_MODEL "$EMBEDDING_MODEL"
  env_set "$RAG_ENV" RAG_CHECK_EMBEDDING_CTX_LENGTH true
fi
if [ "$LC_EXISTED" = true ] && [ -n "$EMB_BEFORE" ] && [ "$EMB_BEFORE" != "$(env_get "$RAG_ENV" EMBEDDINGS_MODEL)" ]; then
  warn "Document search: embedding model changed ($EMB_BEFORE -> $(env_get "$RAG_ENV" EMBEDDINGS_MODEL)). Documents uploaded before cannot be searched any more – users have to upload them again."
fi
# Help link in the user menu ("/" hides the entry)
help_url=$(setup_get HELP_URL); env_set "$LC_ENV" HELP_AND_FAQ_URL "${help_url:-/}"
# footer in the language of KIRA – an own text in librechat.env is kept
FOOTER_DE="KIRAhub · Antworten können Fehler enthalten – bitte prüfen."
FOOTER_EN="KIRAhub · Answers can contain mistakes – please check them."
footer=$(env_get "$LC_ENV" CUSTOM_FOOTER)
if [ -z "$footer" ] || [ "$footer" = "(setup)" ] || [ "$footer" = "$FOOTER_DE" ] || [ "$footer" = "$FOOTER_EN" ]; then
  if [ "$KIRA_LANG" = en ]; then env_set "$LC_ENV" CUSTOM_FOOTER "$FOOTER_EN"; else env_set "$LC_ENV" CUSTOM_FOOTER "$FOOTER_DE"; fi
fi
# Create the terms of use text once from the template (freely editable afterwards)
(umask 022; mkdir -p "$KIRA/config")
if is_true TERMS_ENABLED && [ ! -f "$KIRA/config/terms-of-use.md" ]; then
  terms_tpl=$KIRA/terms-of-use.md.example; [ "$KIRA_LANG" = de ] || terms_tpl=$KIRA/terms-of-use.$KIRA_LANG.md.example
  install -m 644 "$terms_tpl" "$KIRA/config/terms-of-use.md"
  warn "Terms of use: template copied to $KIRA/config/terms-of-use.md – fill in the contact line (last line); deletion periods are filled in from setup.env."
fi
if is_true IMAGE_GENERATION; then env_set "$LC_ENV" IMAGE_GEN_OAI_MODEL "$(image_id)"; fi
if is_true ONYX_ENABLED && [ -z "$(env_get "$LC_ENV" ONYX_API_KEY)" ]; then
  info "Onyx key for KIRA: with it LibreChat searches Onyx (agent \"Intranet\"). Onyx only exists after the first start –"
  info "on the first run leave it empty and enter it on the next run. Where (README, section \"Onyx\"): in the Onyx web"
  info "interface as the Onyx admin → Settings → Accounts & Access → Access Tokens → new token (Full access); with a"
  info "Business/Enterprise plan a service account instead."
  ask_optional ONYX_KEY "Onyx: key for KIRA (access token, empty = later, then run setup.sh again)" secret
  [ -n "$ONYX_KEY" ] && env_set "$LC_ENV" ONYX_API_KEY "$ONYX_KEY" && info "ONYX_API_KEY stored."
  unset ONYX_KEY
fi
# Documents (stack docs): key between LibreChat and docs-search; template skills from /opt/docs/skills/live
if is_true DOCS_ENABLED && [ -z "$(env_get "$LC_ENV" DOCS_SEARCH_KEY)" ]; then
  env_set "$LC_ENV" DOCS_SEARCH_KEY "$(random_hex 32)"
fi
env_set "$LC_ENV" DEPLOYMENT_SKILLS_DIR /app/kira-skills/live
# agents without the privacy check: their endpoints use the key that the guard does not check
if [ "$EXEMPT_ON" = true ]; then env_set "$LC_ENV" BIFROST_EXEMPT_API_KEY "$VK_EXEMPT"
else sed -i '/^BIFROST_EXEMPT_API_KEY=/d' "$LC_ENV"; fi

ISSUER=$(env_get "$LC_ENV" OPENID_ISSUER)
KC_HOST=$(printf '%s' "$ISSUER" | sed -E 's#^https://([^/:]+).*#\1#')
compose_env() {   # compose_env <file> – Keycloak address for extra_hosts (empty = normal DNS)
  {
    echo "# generated by /opt/kira/setup.sh on every run – Keycloak directly in the LAN (extra_hosts), empty = DNS"
    if [ -n "$KC_IP" ]; then echo "KEYCLOAK_HOST=$KC_HOST"; echo "KEYCLOAK_IP=$KC_IP"
    else echo "KEYCLOAK_HOST="; echo "KEYCLOAK_IP="; fi
    echo "KIRA_TZ=$KIRA_TZ"
  } > "$1"
  chmod 600 "$1"
}
compose_env "$KIRA/env/compose.env"
compose_env "$BIFROST/env/compose.env"     # time zone

# ---------------------------------------------------------------- 4b. Code interpreter (optional, stack codeinterpreter)
section "Code interpreter"
CODE_KEYS=(LIBRECHAT_CODE_BASEURL CODEAPI_AUTH_PROVIDER CODEAPI_JWT_ALGORITHM CODEAPI_JWT_KID CODEAPI_JWT_ISSUER
           CODEAPI_JWT_AUDIENCE CODEAPI_JWT_TTL_SECONDS CODEAPI_JWT_SINGLE_TENANT_ID)
CODE_VERSION=""
if is_true CODE_INTERPRETER; then
  CODE_ENV=$CODEI/env/codeapi.env
  CODE_VERSION=$(env_get "$CODEI/env/versions.env" CODEAPI_VERSION)
  [[ $CODE_VERSION =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] \
    || die "CODEAPI_VERSION=$CODE_VERSION in $CODEI/env/versions.env – a release tag like v1.10.13."
  # sources of the pinned release (built into images when starting)
  if [ ! -d "$CODEI/src/.git" ]; then
    info "Cloning ClickHouse/code-interpreter $CODE_VERSION …"
    rm -rf "$CODEI/src"
    # umask 022: the images copy the files with their permissions – services that run as a user must read them
    (umask 022; git clone -q --depth 1 --branch "$CODE_VERSION" -c advice.detachedHead=false \
      https://github.com/ClickHouse/code-interpreter "$CODEI/src") \
      || die "code interpreter $CODE_VERSION could not be cloned (GitHub reachable? tag correct?)."
  elif [ "$(git -C "$CODEI/src" describe --tags --exact-match 2>/dev/null)" != "$CODE_VERSION" ]; then
    info "Code interpreter: switching sources to $CODE_VERSION …"
    (umask 022; git -C "$CODEI/src" fetch -q --depth 1 origin tag "$CODE_VERSION" \
      && git -C "$CODEI/src" -c advice.detachedHead=false checkout -q -f "$CODE_VERSION") \
      || die "code interpreter $CODE_VERSION could not be fetched (GitHub reachable? tag correct?)."
  fi
  # the sources are built and run as root – only the pinned commit (a tag can be moved)
  CODE_COMMIT=$(env_get "$CODEI/env/versions.env" CODEAPI_COMMIT)
  head=$(git -C "$CODEI/src" rev-parse HEAD 2>/dev/null || true)
  if [ -n "$CODE_COMMIT" ]; then
    [ "$head" = "$CODE_COMMIT" ] || die "code interpreter sources are at commit ${head:-?}, expected CODEAPI_COMMIT=$CODE_COMMIT
  ($CODEI/env/versions.env) – tag $CODE_VERSION moved or wrong commit. Check the release, then rm -rf $CODEI/src and run again."
  else
    warn "CODEAPI_COMMIT is empty in $CODEI/env/versions.env – the sources ($CODE_VERSION, commit $head) are not pinned."
  fi
  # LibreChat signs a short token (Ed25519, 5 minutes) per request; the code interpreter knows only the public key
  if [ -z "$(env_get "$LC_ENV" CODEAPI_JWT_PRIVATE_KEY_BASE64)" ]; then
    env_set "$LC_ENV" CODEAPI_JWT_PRIVATE_KEY_BASE64 "$(openssl genpkey -algorithm ed25519 2>/dev/null | base64 -w0)"
    info "Key pair for the code interpreter generated (private key in env/librechat.env)."
  fi
  env_set "$LC_ENV" LIBRECHAT_CODE_BASEURL "http://codeapi:3112/v1"
  env_set "$LC_ENV" CODEAPI_AUTH_PROVIDER librechat-jwt
  env_set "$LC_ENV" CODEAPI_JWT_ALGORITHM EdDSA
  env_set "$LC_ENV" CODEAPI_JWT_KID kira-1
  env_set "$LC_ENV" CODEAPI_JWT_ISSUER librechat
  env_set "$LC_ENV" CODEAPI_JWT_AUDIENCE codeapi
  env_set "$LC_ENV" CODEAPI_JWT_TTL_SECONDS 300
  env_set "$LC_ENV" CODEAPI_JWT_SINGLE_TENANT_ID kira
  # secrets of the code interpreter – once
  if [ ! -f "$CODE_ENV" ]; then
    m_priv=$(openssl genpkey -algorithm ed25519 -outform DER 2>/dev/null | base64 -w0)
    m_pub=$(printf '%s' "$m_priv" | base64 -d | openssl pkey -inform DER -pubout -outform DER 2>/dev/null | base64 -w0)
    [ -n "$m_pub" ] || die "openssl cannot create Ed25519 keys – needed for the code interpreter."
    {
      echo "# code interpreter – generated by setup.sh (secrets, never overwritten; the last lines are derived on every run)"
      echo "REDIS_PASSWORD=$(random_hex 24)"
      echo "MINIO_ROOT_USER=codeapi$(random_hex 4)"
      echo "MINIO_ROOT_PASSWORD=$(random_hex 24)"
      echo "CODEAPI_INTERNAL_SERVICE_TOKEN=$(random_hex 32)"
      echo "CODEAPI_EGRESS_GRANT_SECRET=$(random_hex 32)"
      echo "CODEAPI_EXECUTION_MANIFEST_PRIVATE_KEY=$m_priv"
      echo "SANDBOX_EXECUTION_MANIFEST_PUBLIC_KEY=$m_pub"
    } > "$CODE_ENV"
    unset m_priv m_pub
    info "codeinterpreter/env/codeapi.env created."
  fi
  # derived on every run: public key of LibreChat (JWKS, JSON in single quotes) and parallel runs
  x=$(env_get "$LC_ENV" CODEAPI_JWT_PRIVATE_KEY_BASE64 | base64 -d | openssl pkey -pubout -outform DER 2>/dev/null \
      | tail -c 32 | base64 -w0 | tr '+/' '-_' | tr -d '=')
  [ ${#x} -eq 43 ] || die "public key of the code interpreter could not be derived (openssl with Ed25519 needed)."
  sed -i '/^CODEAPI_JWT_JWKS_JSON=/d; /^CODE_PARALLEL=/d; /^CODE_SANDBOX_MEM=/d' "$CODE_ENV"
  printf '%s\n' "CODEAPI_JWT_JWKS_JSON='{\"keys\":[{\"kty\":\"OKP\",\"crv\":\"Ed25519\",\"x\":\"$x\",\"kid\":\"kira-1\",\"alg\":\"EdDSA\",\"use\":\"sig\"}]}'" >> "$CODE_ENV"
  n=$(setup_get CODE_PARALLEL); echo "CODE_PARALLEL=${n:-4}" >> "$CODE_ENV"
  echo "CODE_SANDBOX_MEM=$(( 2 * ${n:-4} + 1 ))g" >> "$CODE_ENV"   # memory limit of the sandbox container (all VMs)
  info "Code interpreter $CODE_VERSION prepared (LibreChat -> http://codeapi:3112, network kira-code)."
else
  info "Code interpreter is off (CODE_INTERPRETER=false)."
  for k in "${CODE_KEYS[@]}"; do sed -i "/^$k=/d" "$LC_ENV"; done   # the key pair stays for a later switch-on
fi

section "KIRA configuration (librechat.yaml)"
HASH_LC_BEFORE=$(file_hash "$KIRA/config/librechat.yaml")
# Branding (logo, favicons, app manifest) is mounted file by file – a missing file would become an empty directory
BRANDING_FILES="favicon-16x16.png favicon-32x32.png apple-touch-icon-180x180.png icon-192x192.png maskable-icon.png logo.svg manifest.webmanifest"
for f in $BRANDING_FILES; do
  [ -s "$KIRA/branding/$f" ] || die "branding/$f is missing – copy it from the package (README, section \"Branding\")."
done
umask 022; mkdir -p "$KIRA/config"; umask 077
# Agents per group: create the mapping once from the template (a new package does not overwrite it)
if [ ! -f "$KIRA/agents/groups.env" ]; then
  install -m 644 "$KIRA/agents/groups.env.example" "$KIRA/agents/groups.env"
  info "agents/groups.env created from the template."
fi
KIRA_DIR=$KIRA python3 -I "$KIRA/scripts/librechat-config.py"
# users in several groups: which agents' documents they may search (scripts/builder-sync.py rewrites it in place – it is
# mounted into docs-search as a single file and has to exist before that container starts)
[ -f "$KIRA/config/docs-users.json" ] || (umask 022; printf '{"users": {}}\n' > "$KIRA/config/docs-users.json")
chmod 644 "$KIRA/config/docs-users.json"
HASH_LC_AFTER=$(file_hash "$KIRA/config/librechat.yaml")
# own style sheet (config/kira.css, loaded by every page – compose.yml): hides expert elements (UI_HIDE_EXTRAS).
# Written in place, so the single-file bind mount keeps seeing it.
KIRA_CSS=$KIRA/config/kira.css
css="/* KIRA – generated by setup.sh on every run (UI_HIDE_EXTRAS in env/setup.env) */"
if is_true UI_HIDE_EXTRAS; then
  css="$css
/* side panel \"MCP servers\": needed permission for the document search, the list itself is of no use to users */
[data-testid=\"nav-panel-mcp-builder\"] { display: none !important; }
/* \"Fork\" button under answers */
button:has(> svg.lucide-git-fork) { display: none !important; }"
fi
[ -f "$KIRA_CSS" ] || (umask 022; : > "$KIRA_CSS")
[ "$(cat "$KIRA_CSS")" = "$css" ] || printf '%s\n' "$css" > "$KIRA_CSS"
chmod 644 "$KIRA_CSS"
# a replaced branding file only reaches the container after a restart (bind mount keeps the old file)
BRANDING_STAMP=$KIRA/config/branding.sha256
HASH_BRANDING=$(cd "$KIRA/branding" && file_hash $BRANDING_FILES)
if [ "$HASH_BRANDING" != "$(cat "$BRANDING_STAMP" 2>/dev/null)" ]; then
  [ -f "$BRANDING_STAMP" ] && info "Branding changed – LibreChat will be restarted."
  HASH_LC_AFTER="$HASH_LC_AFTER+branding"
  (umask 022; echo "$HASH_BRANDING" > "$BRANDING_STAMP")
fi

# Per-user profiles (scripts/builder-sync.py): own agents (BUILDER_GROUP + builder.<model group>=…), the agents of all
# groups of a user, agents without the privacy check for GUARD_EXEMPT_GROUP – they need a Keycloak service account
plan_has() {   # plan_has <key>: agents per group is on and the plan has a non-empty <key>
  python3 -I -c 'import json, sys; p = json.load(open(sys.argv[1])); sys.exit(0 if p.get("enabled") and p.get(sys.argv[2]) else 1)' \
    "$KIRA/config/agent-groups.json" "$1" 2>/dev/null
}
has_builders() { plan_has builders; }
KS=$KIRA/env/keycloak-sync.env
has_profiles() { has_builders || { plan_has groups && [ -n "$(env_get "$KS" KC_SYNC_CLIENT_SECRET)" ]; }; }
if { has_builders || plan_has exempt_group; } && [ -z "$(env_get "$KS" KC_SYNC_CLIENT_SECRET)" ]; then
  info "Own agents (BUILDER_GROUP) and agents without the privacy check (GUARD_EXEMPT_GROUP) in agents/groups.env: every"
  info "5 minutes KIRA reads from Keycloak who is in which group – that also gives users in several groups the agents of"
  info "all of them. For that it needs its own client in Keycloak – once, in the KIRA realm (README, section \"Own agents\"):"
  info "  1. Clients → Create client: client ID e.g. kira-sync, Client authentication ON, only \"Service accounts roles\""
  info "  2. tab Service accounts roles → Assign role → realm-management: view-users and query-groups"
  info "  3. Keycloak 26.8.2 or newer: tab Client scopes → Add client scope → kc-admin-api → Default"
  info "  4. tab Credentials: copy the client secret"
  ask_optional KC_SYNC_ID "Keycloak: client ID of this client (empty = kira-sync)"
  ask_optional KC_SYNC_SECRET "Keycloak: client secret of this client, tab Credentials (empty = later in env/keycloak-sync.env)" secret
  printf '# Keycloak service account for scripts/builder-sync.py (realm-management: view-users, query-groups)\nKC_SYNC_CLIENT_ID=%s\nKC_SYNC_CLIENT_SECRET=%s\n' \
    "${KC_SYNC_ID:-kira-sync}" "$KC_SYNC_SECRET" > "$KS"
  chmod 600 "$KS"
  if [ -n "$KC_SYNC_SECRET" ]; then
    info "env/keycloak-sync.env written."
  else
    warn "No secret – until KC_SYNC_CLIENT_SECRET is set in env/keycloak-sync.env nobody gets own agents, users in several groups keep one of them, and GUARD_EXEMPT_GROUP switches no check off unless it lists agents itself."
  fi
  unset KC_SYNC_ID KC_SYNC_SECRET
fi

# ---------------------------------------------------------------- 5. Web search
section "Web search (SearXNG, Firecrawl)"
if [ -f "$WEBSEARCH/env/searxng.env" ]; then
  info "websearch/env/searxng.env exists – unchanged."
else
  printf '# SearXNG – generated by setup.sh\nSEARXNG_SECRET=%s\n' "$(random_hex)" > "$WEBSEARCH/env/searxng.env"
  info "websearch/env/searxng.env created."
fi
if [ -f "$WEBSEARCH/env/firecrawl.env" ]; then
  info "websearch/env/firecrawl.env exists – unchanged."
else
  printf '# Firecrawl (queue) – generated by setup.sh\nPOSTGRES_PASSWORD=%s\n' "$(random_hex 24)" > "$WEBSEARCH/env/firecrawl.env"
  info "websearch/env/firecrawl.env created."
fi

# ---------------------------------------------------------------- 6. Onyx (optional)
section "Onyx (intranet search)"
if is_true ONYX_ENABLED; then
  if [ -f "$ONYX/env/onyx.env" ]; then
    info "onyx/env/onyx.env exists – unchanged."
  else
    OS_PW="Os$(random_hex 16)A1!"      # OpenSearch requires upper/lower case letters, a digit and a special character
    cat > "$ONYX/env/onyx.env" <<EOF
# Onyx – generated by setup.sh. Passwords only take effect on first start (empty volumes).
POSTGRES_USER=postgres
POSTGRES_PASSWORD=$(random_hex 24)
USER_AUTH_SECRET=$(random_hex)
ENCRYPTION_KEY_SECRET=$(random_hex 16)
OPENSEARCH_ADMIN_PASSWORD=$OS_PW
WEB_DOMAIN=https://$(setup_get ONYX_DOMAIN)
MCP_SERVER_ENABLED=true
LOG_LEVEL=info
EOF
    printf '# OpenSearch for Onyx – generated by setup.sh (same as OPENSEARCH_ADMIN_PASSWORD in onyx.env)\nOPENSEARCH_INITIAL_ADMIN_PASSWORD=%s\n' \
      "$OS_PW" > "$ONYX/env/opensearch.env"
    unset OS_PW
    info "onyx/env/onyx.env and opensearch.env created."
  fi
  compose_env "$ONYX/env/compose.env"
  mmc=$(cat /proc/sys/vm/max_map_count 2>/dev/null || echo 0)
  [ "$mmc" -ge 262144 ] \
    || warn "vm.max_map_count is $mmc – OpenSearch needs 262144. Set it on the host (in a container: on its host):
  echo 'vm.max_map_count=262144' > /etc/sysctl.d/99-opensearch.conf && sysctl --system"
else
  info "Onyx is off (ONYX_ENABLED=false) – stack onyx is not set up."
  [ -f "$ONYX/env/compose.env" ] || compose_env "$ONYX/env/compose.env"
fi

# ---------------------------------------------------------------- 6b. Documents (optional, stack docs)
section "Documents (NAS folders per agent)"
# the template skills folder is mounted into LibreChat in any case (empty without documents). docs-sync owns it – a
# symlink placed there must not make root change permissions elsewhere (chown/chmod follow links)
for p in "$DOCS/skills" "$DOCS/skills/live"; do
  if [ -L "$p" ] || { [ -e "$p" ] && [ ! -d "$p" ]; }; then
    warn "$p is not a plain folder (link?) – removed and created again."; rm -f "$p"
  fi
done
umask 022; mkdir -p "$DOCS/skills/live"; umask 077
chown -h "$DOCS_UID:$DOCS_UID" "$DOCS/skills" "$DOCS/skills/live"
chmod 755 "$DOCS/skills" "$DOCS/skills/live"
DOCS_IP=""
if is_true DOCS_ENABLED; then
  NAS_HOST=$(setup_get DOCS_NAS_HOST)
  # the firewall allows exactly this IP:445 – resolved on every run (a changed DNS entry needs setup.sh again)
  if [[ $NAS_HOST =~ $IPV4_RE ]]; then DOCS_IP=$NAS_HOST
  else DOCS_IP=$( { getent ahostsv4 "$NAS_HOST" 2>/dev/null || true; } | awk '{print $1}' | head -1); fi
  [ -n "$DOCS_IP" ] || die "NAS $NAS_HOST cannot be resolved – check DOCS_NAS_HOST in $SETUP_ENV (name or IP)."
  is_private_ip "$DOCS_IP" || warn "NAS $NAS_HOST resolves to $DOCS_IP – not a private address. Check DOCS_NAS_HOST."
  SYNC_ENV=$DOCS/env/docs-sync.env LOGIN_ENV=$DOCS/env/docs-login.env
  NAS_PW=$(env_get "$SYNC_ENV" NAS_PASSWORD)
  if [ -z "$NAS_PW" ]; then ask NAS_PW "Password of the NAS account $(setup_get DOCS_NAS_USER)" secret; fi
  ONYX_ADMIN=$(env_get "$SYNC_ENV" ONYX_ADMIN_KEY)
  if [ -z "$ONYX_ADMIN" ]; then
    info "Onyx key for the document sync: it puts the NAS documents into Onyx (creates one connector and document set per"
    info "agent) and therefore needs admin rights – an access token of the Onyx admin (Full access; may be the same as the"
    info "key for KIRA) or, with a Business/Enterprise plan, a service account with the group Admin. Empty on the first run"
    info "(Onyx only exists after the first start) – the sync waits until it is set."
    ask_optional ONYX_ADMIN "Onyx: key with admin rights for the document sync (empty = later, then run setup.sh again)" secret
  fi
  ONYX_SEARCH=$(env_get "$DOCS/env/docs-search.env" ONYX_SEARCH_KEY)
  if [ -z "$ONYX_SEARCH" ] && [ ! -f "$DOCS/env/docs-search.env" ]; then
    info "Onyx key for the document search: with it the agents search their own folder in Onyx. Search rights are enough –"
    info "a separate key only makes sense with a Business/Enterprise plan (service account with the group Basic). Usually"
    info "empty: then the Onyx key for KIRA (asked above, ONYX_API_KEY in env/librechat.env) is used."
    ask_optional ONYX_SEARCH "Onyx: key for the document search (empty = the Onyx key for KIRA)" secret
  fi
  CLIENT_SECRET=$(env_get "$LOGIN_ENV" OAUTH2_PROXY_CLIENT_SECRET)
  if [ -z "$CLIENT_SECRET" ]; then
    info "Keycloak client $(setup_get DOCS_CLIENT_ID) for the downloads (docs/README.md, section Keycloak) – tab Credentials."
    ask DOCS_CLIENT_SECRET "Keycloak: client secret of the client $(setup_get DOCS_CLIENT_ID) (downloads of the documents), tab Credentials" secret
    CLIENT_SECRET=$DOCS_CLIENT_SECRET
  fi
  COOKIE_SECRET=$(env_get "$LOGIN_ENV" OAUTH2_PROXY_COOKIE_SECRET); COOKIE_SECRET=${COOKIE_SECRET:-$(random_hex 16)}
  exclude="_archiv"; [ -n "$(setup_get DOCS_EXCLUDE)" ] && exclude="$exclude,$(setup_get DOCS_EXCLUDE)"
  vision=false; is_true DOCS_VISION && [ -n "$VK_DOCS" ] && vision=true
  cat > "$SYNC_ENV" <<EOF
# docs-sync – generated by /opt/kira/setup.sh on every run (passwords and keys are kept; change: env/setup.env + setup.sh)
NAS_HOST=$NAS_HOST
NAS_SHARE=$(setup_get DOCS_NAS_SHARE)
NAS_DOMAIN=$(setup_get DOCS_NAS_DOMAIN)
NAS_USER=$(setup_get DOCS_NAS_USER)
NAS_PASSWORD=$NAS_PW
EXCLUDE_DIRS=$exclude
ONYX_URL=http://onyx-api:8080
ONYX_ADMIN_KEY=$ONYX_ADMIN
KIRA_DOMAIN=$DOMAIN
VISION=$vision
BIFROST_URL=http://bifrost:8080/v1
DOCS_VK=$VK_DOCS
VISION_MODEL=$(setup_get DOCS_VISION_MODEL)
VISION_LOCAL_MODEL=$(setup_get DOCS_VISION_LOCAL_MODEL)
KIRA_LANGUAGE=$KIRA_LANG
INTERVAL=900
MAX_FILE_MB=100
EOF
  ONYX_LC=$(env_get "$LC_ENV" ONYX_API_KEY)
  cat > "$DOCS/env/docs-search.env" <<EOF
# docs-search – generated by /opt/kira/setup.sh on every run. DOCS_SEARCH_KEY = the same as in kira/env/librechat.env
DOCS_SEARCH_KEY=$(env_get "$LC_ENV" DOCS_SEARCH_KEY)
ONYX_URL=http://onyx-api:8080
# empty in setup = LibreChat's ONYX_API_KEY
ONYX_SEARCH_KEY=${ONYX_SEARCH:-$ONYX_LC}
KIRA_LANGUAGE=$KIRA_LANG
EOF
  log_days=$(days_of "$(setup_get DOCS_DOWNLOAD_LOG_DAYS)" 1 3650 || echo 90)
  cat > "$DOCS/env/docs-download.env" <<EOF
# docs-download – generated by /opt/kira/setup.sh on every run
DOWNLOAD_LOG=$(is_true DOCS_DOWNLOAD_LOG && echo true || echo false)
DOWNLOAD_LOG_DAYS=${log_days:-90}
KIRA_LANGUAGE=$KIRA_LANG
EOF
  # login service (oauth2-proxy) – Keycloak client kira-docs; with agents per group the "groups" claim, otherwise
  # the client roles of the KIRA client ("roles": user/admin) decide who may download
  claim=roles; is_true AGENT_GROUPS && claim=groups
  cat > "$LOGIN_ENV" <<EOF
# docs-login (oauth2-proxy) – generated by /opt/kira/setup.sh on every run (secrets are kept)
OAUTH2_PROXY_PROVIDER=oidc
OAUTH2_PROXY_PROVIDER_DISPLAY_NAME=Keycloak
OAUTH2_PROXY_OIDC_ISSUER_URL=$(env_get "$LC_ENV" OPENID_ISSUER)
OAUTH2_PROXY_CLIENT_ID=$(setup_get DOCS_CLIENT_ID)
OAUTH2_PROXY_CLIENT_SECRET=$CLIENT_SECRET
OAUTH2_PROXY_CODE_CHALLENGE_METHOD=S256
OAUTH2_PROXY_SCOPE=openid profile email
OAUTH2_PROXY_OIDC_GROUPS_CLAIM=$claim
OAUTH2_PROXY_EMAIL_DOMAINS=*
OAUTH2_PROXY_HTTP_ADDRESS=0.0.0.0:4180
OAUTH2_PROXY_REVERSE_PROXY=true
OAUTH2_PROXY_PROXY_PREFIX=/dokumente/oauth2
OAUTH2_PROXY_REDIRECT_URL=https://$DOMAIN/dokumente/oauth2/callback
OAUTH2_PROXY_UPSTREAMS=static://404
OAUTH2_PROXY_SET_XAUTHREQUEST=true
OAUTH2_PROXY_SKIP_PROVIDER_BUTTON=true
OAUTH2_PROXY_COOKIE_NAME=__Secure-kira-docs
OAUTH2_PROXY_COOKIE_SECRET=$COOKIE_SECRET
OAUTH2_PROXY_COOKIE_SECURE=true
OAUTH2_PROXY_COOKIE_SAMESITE=lax
OAUTH2_PROXY_COOKIE_PATH=/dokumente
OAUTH2_PROXY_COOKIE_EXPIRE=8h
OAUTH2_PROXY_COOKIE_REFRESH=1h
OAUTH2_PROXY_REQUEST_LOGGING=false
OAUTH2_PROXY_STANDARD_LOGGING=true
# logins (e-mail) in "docker logs docs-login" only together with the download log
OAUTH2_PROXY_AUTH_LOGGING=$(is_true DOCS_DOWNLOAD_LOG && echo true || echo false)
EOF
  chmod 600 "$SYNC_ENV" "$LOGIN_ENV" "$DOCS/env/docs-search.env" "$DOCS/env/docs-download.env"
  unset NAS_PW ONYX_ADMIN ONYX_SEARCH ONYX_LC CLIENT_SECRET COOKIE_SECRET
  [ -n "$(env_get "$SYNC_ENV" ONYX_ADMIN_KEY)" ] || warn "ONYX_ADMIN_KEY is empty – the document sync waits until it is set (run setup.sh again)."
  is_true DOCS_VISION && [ -z "$VK_DOCS" ] && warn "DOCS_VISION=true, but VK_DOCS is missing in $BIFROST/env/bifrost.env."
  info "Documents: NAS \\\\$NAS_HOST\\$(setup_get DOCS_NAS_SHARE) ($DOCS_IP), sync every 15 minutes."
else
  info "Documents are off (DOCS_ENABLED=false)."
fi
# Keycloak and NAS address for extra_hosts (also without documents, so the compose file stays valid)
compose_env "$DOCS/env/compose.env"
if [ -n "$DOCS_IP" ] && ! [[ $(setup_get DOCS_NAS_HOST) =~ $IPV4_RE ]]; then
  printf 'NAS_NAME=%s\nNAS_IP=%s\n' "$(setup_get DOCS_NAS_HOST)" "$DOCS_IP" >> "$DOCS/env/compose.env"
else
  printf 'NAS_NAME=\nNAS_IP=\n' >> "$DOCS/env/compose.env"
fi

# ---------------------------------------------------------------- 7. Caddy
section "Caddy (reverse proxy)"
SITES=$CADDY/config/sites
umask 022; mkdir -p "$SITES"
HASH_CADDY_BEFORE=$(file_hash "$CADDY/config/Caddyfile" "$SITES"/*.caddy "$SITES"/kira.d/*.caddy)
{
  cat <<EOF
# ============================================================================
# GENERATED by /opt/kira/setup.sh on every run – do NOT edit the global options here by hand,
# use /opt/kira/env/setup.env instead. Site blocks: /opt/caddy/config/sites/*.caddy (never overwritten).
# Reload: docker exec caddy caddy reload --config /etc/caddy/Caddyfile
# ============================================================================
{
	auto_https disable_redirects
EOF
  if is_true UPSTREAM_PROXY_CERTS; then
    cat <<EOF
	# The upstream proxy ($UPSTREAM_IP) gets the certificates (UPSTREAM_PROXY_CERTS) – Caddy only needs one for the
	# connection from the proxy: from its own internal CA, no Let's Encrypt, no port 80 from the internet
	local_certs
	skip_install_trust
EOF
  else
    cat <<EOF
	acme_ca https://acme-v02.api.letsencrypt.org/directory
	email $(setup_get ACME_EMAIL)
EOF
  fi
  if [ -n "$UPSTREAM_IP" ]; then
    is_true UPSTREAM_PROXY_CERTS || cat <<EOF
	# Port 443 terminates at the upstream proxy ($UPSTREAM_IP) – certificates here via HTTP-01 only
	cert_issuer acme {
		disable_tlsalpn_challenge
	}
EOF
    cat <<EOF
	servers {
		# only the upstream proxy is trusted for the client IP from X-Forwarded-For
		trusted_proxies static $UPSTREAM_IP/32
		trusted_proxies_strict
	}
EOF
  fi
  cat <<'EOF'
}

import /etc/caddy/sites/*.caddy
EOF
} > "$CADDY/config/Caddyfile"

# Site files of KIRA, Onyx, the LLM API and the Bifrost interface follow env/setup.env: setup.sh rewrites them on every
# run as long as nobody edited them (hash of the last written version in config/caddy-state/), removes them when the
# switch is off, and leaves a file edited by hand alone (the current version goes to <name>.new, with a warning).
SITE_STATE=$KIRA/config/caddy-state
mkdir -p "$SITE_STATE"
site_hash() { sha256sum < "$1" | cut -d' ' -f1; }
managed_site() {   # managed_site <name.caddy> <content; empty = switched off> – return 2 if an edited file is kept
  local name=$1 content=$2 f="$SITES/$1" state="$SITE_STATE/$1.sha256" tmp
  if [ -z "$content" ]; then
    rm -f "$f.new"
    [ -f "$f" ] || { rm -f "$state"; return 0; }
    if [ -f "$state" ] && [ "$(site_hash "$f")" = "$(cat "$state")" ]; then
      rm -f "$f" "$state"; info "sites/$name removed (switched off in env/setup.env)."
    else   # edited by hand: switched off anyway (an open LLM API or admin interface must not stay reachable)
      mv -f "$f" "$f.off"; rm -f "$state"
      warn "sites/$name was edited by hand – switched off anyway and moved to $name.off."
    fi
    return 0
  fi
  tmp=$(mktemp "$SITE_STATE/.new.XXXXXX"); printf '%s\n' "$content" > "$tmp"; chmod 644 "$tmp"
  if [ ! -f "$f" ]; then
    mv -f "$tmp" "$f"; site_hash "$f" > "$state"; rm -f "$f.new"; info "sites/$name created."
  elif [ "$(site_hash "$f")" = "$(site_hash "$tmp")" ]; then
    rm -f "$tmp" "$f.new"; site_hash "$f" > "$state"
  elif [ -f "$state" ] && [ "$(site_hash "$f")" = "$(cat "$state")" ]; then
    mv -f "$tmp" "$f"; site_hash "$f" > "$state"; rm -f "$f.new"; info "sites/$name updated (env/setup.env)."
  else
    mv -f "$tmp" "$f.new"; rm -f "$state"
    warn "sites/$name differs from what setup.sh writes (edited by hand) – kept as it is."
    warn "  The current version from env/setup.env is in sites/$name.new – to use it: mv $f.new $f, then run setup.sh again."
    return 2
  fi
  return 0
}
allow_block() {    # allow_block <IPs> <status> [indent] – Caddy lines for "allowed IPs only" (empty IPs = everyone)
  [ -n "$1" ] || return 0
  printf '%s@blocked not client_ip %s\n%srespond @blocked %s\n' "${3:-	}" "$1" "${3:-	}" "$2"
}
redirect_block() { printf 'http://%s {\n\tredir https://%s{uri} permanent\n}\n' "$1" "$1"; }

UI_LANG=de-DE; [ "$KIRA_LANG" = en ] && UI_LANG=en-US
# KIRA (LibreChat); KIRA_ALLOWED_IPS (optional, not asked) restricts it to fixed IPs
ensure_optional_silent() { setup_has "$1" || setup_set "$1" ""; }
ensure_optional_silent KIRA_ALLOWED_IPS
KA=$(setup_get KIRA_ALLOWED_IPS)
[ -z "$KA" ] || [[ $KA =~ $IPLIST_RE ]] || die "KIRA_ALLOWED_IPS=$KA in $SETUP_ENV – IPs or networks separated by spaces, or empty."
kira_site=$(cat <<EOF
# KIRA (LibreChat) – generated by /opt/kira/setup.sh from env/setup.env (KIRA_DOMAIN, KIRA_ALLOWED_IPS, KIRA_LANGUAGE).
# Edited by hand, setup.sh keeps the file and writes its own version to kira.caddy.new. Optional routes: kira.d/*.caddy
$(redirect_block "$DOMAIN")

https://$DOMAIN {
	encode zstd gzip
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		X-Frame-Options "DENY"
		Referrer-Policy "strict-origin-when-cross-origin"
		Permissions-Policy "camera=(), geolocation=(), microphone=(self)"
		-Server
	}
	request_body {
		max_size 50MB
	}
	# route: the lines below run in this order – the IP check (KIRA_ALLOWED_IPS) also covers the optional routes
	# (Caddy would otherwise run their "handle" blocks before a "respond")
	route {
$(allow_block "$KA" 404 "		")
		# interface language = KIRA_LANGUAGE (LibreChat otherwise follows the browser language): the cookie "lang"
		# is only set while the browser has none – users can still switch the language in the settings
		@nolang not header_regexp Cookie (^|;\s*)lang=
		header @nolang +Set-Cookie "lang=$UI_LANG; Path=/; Max-Age=31536000; SameSite=Lax; Secure"
		# additional routes of optional components (setup.sh): sites/kira.d/*.caddy
		import /etc/caddy/sites/kira.d/*.caddy
		reverse_proxy librechat:3080
	}
}
EOF
)
if ! managed_site kira.caddy "$(printf '%s\n' "$kira_site" | sed '/route {$/{n;/^$/d;}')"; then
  # kept because edited by hand: at least the interface language follows KIRA_LANGUAGE
  if grep -q '+Set-Cookie "lang=' "$SITES/kira.caddy" && ! grep -q "lang=$UI_LANG;" "$SITES/kira.caddy"; then
    sed -i "s/+Set-Cookie \"lang=[A-Za-z-]*;/+Set-Cookie \"lang=$UI_LANG;/" "$SITES/kira.caddy"
    info "sites/kira.caddy: interface language $UI_LANG."
  fi
fi
# routes of optional components inside the KIRA site (imported by kira.caddy)
mkdir -p "$SITES/kira.d"
printf '# Routes of optional KIRA components, generated by setup.sh – imported by ../kira.caddy\n' > "$SITES/kira.d/00-readme.caddy"
grep -q 'import /etc/caddy/sites/kira.d/' "$SITES/kira.caddy" \
  || warn "sites/kira.caddy has no line \"import /etc/caddy/sites/kira.d/*.caddy\" – add it in front of \"reverse_proxy librechat:3080\" (downloads of the documents need it)."
if is_true DOCS_ENABLED; then
  cat > "$SITES/kira.d/docs.caddy" <<'EOF'
# Original files of the agents' documents (stack docs) – generated by /opt/kira/setup.sh on every run.
# /dokumente/oauth2/* = Keycloak login (oauth2-proxy, client kira-docs); /dokumente/<agent>/<id> = file, only after login
# and only for users who may see the agent (checked by docs-download with the groups from the login service).
handle /dokumente/oauth2/* {
	reverse_proxy docs-login:4180
}
handle /dokumente/* {
	route {
		# never trust these headers from the browser – only the login service sets them (copy_headers)
		request_header -X-Auth-Request-Email
		request_header -X-Auth-Request-Groups
		request_header -X-Auth-Request-User
		request_header -X-Auth-Request-Preferred-Username
		forward_auth docs-login:4180 {
			uri /dokumente/oauth2/auth
			copy_headers X-Auth-Request-Email X-Auth-Request-Groups
			@login status 401
			handle_response @login {
				redir * /dokumente/oauth2/start?rd={http.request.orig_uri.path} 302
			}
		}
		reverse_proxy docs-download:8080
	}
}
EOF
else
  rm -f "$SITES/kira.d/docs.caddy"
fi

# Onyx (admin interface of the intranet search) – admins only: Onyx has open sign-up, the first account becomes admin
onyx_site=""
if is_true ONYX_ENABLED; then
  OD=$(setup_get ONYX_DOMAIN)
  onyx_site=$(cat <<EOF
# Onyx (admin interface of the intranet search) – generated by /opt/kira/setup.sh from env/setup.env
# (ONYX_DOMAIN, ONYX_ALLOWED_IPS). Edited by hand, setup.sh keeps the file and writes its own version to onyx.caddy.new.
$(redirect_block "$OD")

https://$OD {
$(allow_block "$(setup_get ONYX_ALLOWED_IPS)" 404)
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		Referrer-Policy "strict-origin-when-cross-origin"
		-Server
	}
	reverse_proxy onyx-nginx:80
}
EOF
)
fi
managed_site onyx.caddy "$onyx_site" || true

# Admin interface (stack admin): allowed IPs only, then the Keycloak login (admin-login), then admin-web
admin_site=""
if is_true ADMIN_ENABLED; then
  AD=$(setup_get ADMIN_DOMAIN)
  admin_site=$(cat <<EOF
# KIRA admin interface – generated by /opt/kira/setup.sh from env/setup.env (ADMIN_DOMAIN, ADMIN_ALLOWED_IPS).
# Edited by hand, setup.sh keeps the file and writes its own version to admin.caddy.new.
# /oauth2/* = Keycloak login (oauth2-proxy, client kira-admin); everything else only after login. admin-web trusts the
# X-Auth-Request-* headers – only this site reaches it, and it removes them from the browser's request first.
$(redirect_block "$AD")

https://$AD {
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		-Server
	}
	route {
$(allow_block "$(setup_get ADMIN_ALLOWED_IPS)" 404 "		")
		request_header -X-Auth-Request-Email
		request_header -X-Auth-Request-Groups
		request_header -X-Auth-Request-User
		request_header -X-Auth-Request-Preferred-Username
		handle /oauth2/* {
			reverse_proxy admin-login:4180
		}
		forward_auth admin-login:4180 {
			uri /oauth2/auth
			copy_headers X-Auth-Request-Email X-Auth-Request-Groups
			@login status 401
			handle_response @login {
				redir * /oauth2/start?rd={http.request.orig_uri.path} 302
			}
		}
		reverse_proxy admin-web:8080
	}
}
EOF
)
fi
managed_site admin.caddy "$admin_site" || true

# Product page (stack site): static files from /opt/site/public (built here from /opt/site/src), nothing behind it –
# no script, no form, no cookie. Only GET/HEAD; the headers forbid everything the page does not need.
(umask 022; mkdir -p "$SITE/public")          # Caddy mounts it, also while the page is switched off
site_site=""
if is_true SITE_ENABLED; then
  SD=$(setup_get SITE_DOMAIN)
  [ "$SD" != "$DOMAIN" ] || die "SITE_DOMAIN and KIRA_DOMAIN are the same ($SD) – the product page needs a domain of its own (e.g. KIRA on chat.example.com). Change one of them in $SETUP_ENV."
  [ -f "$SITE/src/index.html" ] || die "$SITE/src is missing – extract the package again (directory site/)."
  SITE_CHAT_URL="https://$DOMAIN" SITE_IMPRINT_URL=$(setup_get SITE_IMPRINT_URL) SITE_PRIVACY_URL=$(setup_get SITE_PRIVACY_URL) \
    SITE_REPO_URL=$(setup_get SITE_REPO_URL) python3 -I "$KIRA/scripts/site-build.py" "$SITE/src" "$SITE/public" \
    || die "the product page could not be built (scripts/site-build.py)."
  [ -n "$(setup_get SITE_IMPRINT_URL)" ] || warn "Product page without a link to an imprint (SITE_IMPRINT_URL) – a public website usually needs one; check with your legal department."
  site_site=$(cat <<EOF
# Product page – generated by /opt/kira/setup.sh from env/setup.env (SITE_DOMAIN). Static files from /opt/site/public.
# Edited by hand, setup.sh keeps the file and writes its own version to site.caddy.new.
$(redirect_block "$SD")

https://$SD {
	encode zstd gzip
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		Content-Security-Policy "default-src 'none'; style-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
		X-Content-Type-Options "nosniff"
		X-Frame-Options "DENY"
		Referrer-Policy "no-referrer"
		Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
		Cross-Origin-Opener-Policy "same-origin"
		Cross-Origin-Resource-Policy "same-origin"
		-Server
	}
	@write not method GET HEAD
	respond @write 405
	@hidden path_regexp /[.]
	respond @hidden 404
	root * /srv/site
	@assets path /assets/*
	header @assets Cache-Control "public, max-age=86400"
	file_server
}
EOF
)
fi
managed_site site.caddy "$site_site" || true

# LLM API (OpenAI-compatible access for external applications): allowed IPs only, OpenAI-compatible endpoints only
LD=$(setup_get LLM_API_DOMAIN)
llm_site=""
if [ -n "$LD" ]; then
  llm_site=$(cat <<EOF
# LLM API (OpenAI-compatible access for external applications) – generated by /opt/kira/setup.sh from env/setup.env
# (LLM_API_DOMAIN, LLM_API_ALLOWED_IPS; empty domain = file removed). Management (/api/*), web interface and /health
# are blocked. Access additionally requires the service's own virtual key (VK_EXT_<NAME> in /opt/bifrost/env/bifrost.env).
$(redirect_block "$LD")

https://$LD {
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		-Server
	}
	route {
		@denied not client_ip $(setup_get LLM_API_ALLOWED_IPS)
		respond @denied 403

		@api path /v1/chat/completions /v1/responses /v1/models
		request_body @api {
			max_size 10MB
		}
		reverse_proxy @api bifrost:8080

		respond 404
	}
}
EOF
)
fi
managed_site llm.caddy "$llm_site" || true

# Bifrost web interface from outside – 1. allowed IPs only  2. Bifrost login
BD=$(setup_get BIFROST_UI_DOMAIN)
bifrost_site=""
if [ -n "$BD" ]; then
  bifrost_site=$(cat <<EOF
# Bifrost web interface from outside – generated by /opt/kira/setup.sh from env/setup.env (BIFROST_UI_DOMAIN,
# BIFROST_UI_ALLOWED_IPS). Protection: 1. allowed IPs only  2. Bifrost login
$(redirect_block "$BD")

https://$BD {
	header {
		Strict-Transport-Security "max-age=31536000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		X-Frame-Options "DENY"
		Referrer-Policy "same-origin"
		-Server
	}
	route {
		@denied not client_ip $(setup_get BIFROST_UI_ALLOWED_IPS)
		respond @denied 404

		reverse_proxy bifrost:8080
	}
}
EOF
)
fi
managed_site bifrost.caddy "$bifrost_site" || true

if [ ! -f "$SITES/bifrost-ui-local.caddy" ]; then
  cat > "$SITES/bifrost-ui-local.caddy" <<'EOF'
# Bifrost web interface, local only: Caddy port 8081 is bound to 127.0.0.1:8080 on the host (compose.yml).
# Access via SSH tunnel: ssh -L 8080:127.0.0.1:8080 root@<host>, then http://localhost:8080
http://:8081 {
	reverse_proxy bifrost:8080
}
EOF
fi
umask 077
HASH_CADDY_AFTER=$(file_hash "$CADDY/config/Caddyfile" "$SITES"/*.caddy "$SITES"/kira.d/*.caddy)

# ---------------------------------------------------------------- 8. Docker networks between the stacks
section "Docker networks"
net_with_subnet() {   # net_with_subnet <subnet> – name(s) of the Docker networks that already use it
  docker network ls -q | xargs -r docker network inspect -f '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}' 2>/dev/null \
    | awk -v s="$1" '{for (i = 2; i <= NF; i++) if ($i == s) print $1}'
}
create_net() {   # create_net <name> <subnet> [ip-range]
  if docker network inspect "$1" >/dev/null 2>&1; then
    info "Network $1 exists."
  else
    if ! docker network create --internal --subnet "$2" ${3:+--ip-range "$3"} "$1" >/dev/null; then
      local other; other=$(net_with_subnet "$2" | tr '\n' ' ')
      die "network $1 ($2) could not be created – the subnet is already used by: ${other:-another network (docker network ls)}.
  Remove that network (docker network rm <name>; stop its containers first) or free the subnet, then run setup.sh again."
    fi
    info "Network $1 (internal, $2) created."
  fi
}
# one network per client of Caddy and Bifrost: the clients reach the service, but not each other
create_net kira-proxy-librechat 172.30.20.0/24 172.30.20.128/25   # Caddy -> LibreChat (Caddy has the fixed address .2)
create_net kira-proxy-bifrost   172.30.34.0/24                    # Caddy -> Bifrost (LLM API, web interface)
create_net kira-proxy-onyx      172.30.35.0/24                    # Caddy -> Onyx nginx
create_net kira-llm-librechat   172.30.21.0/24                    # LibreChat -> Bifrost
create_net kira-llm-rag         172.30.36.0/24                    # RAG API -> Bifrost (embeddings)
create_net kira-llm-onyx        172.30.37.0/24                    # Onyx -> Bifrost
create_net kira-llm-docs        172.30.38.0/24                    # docs-sync -> Bifrost (image model)
create_net kira-search 172.30.22.0/24
create_net kira-onyx   172.30.23.0/24
create_net kira-code   172.30.29.0/24                     # LibreChat -> code interpreter API
create_net kira-docs   172.30.31.0/24                     # LibreChat -> docs-search
create_net kira-docs-onyx 172.30.33.0/24                  # docs-sync, docs-search -> Onyx API
create_net kira-docsweb-login    172.30.32.0/24                 # Caddy -> docs-login
create_net kira-docsweb-download 172.30.39.0/24                 # Caddy -> docs-download
create_net kira-admin-bifrostdb  172.30.40.0/24                 # admin-web -> bifrost-db (read-only account)
create_net kira-admin-mongo      172.30.41.0/24                 # admin-web -> librechat-mongodb (read-only account)
create_net kira-adminweb-login   172.30.42.0/24                 # Caddy -> admin-login
create_net kira-adminweb-app     172.30.43.0/24                 # Caddy -> admin-web

# ---------------------------------------------------------------- 9. LAN block (host firewall)
section "LAN block"
EGRESS_ENV=$KIRA/config/egress.env
ALLOW=""
if [ -n "$KC_IP" ] && is_private_ip "$KC_IP"; then ALLOW="$KC_IP"; fi
for ip in $( { getent ahostsv4 "$KC_HOST" 2>/dev/null || true; } | awk '{print $1}' | sort -u); do
  is_private_ip "$ip" && ALLOW="$ALLOW $ip"
done
# shellcheck disable=SC2086  # word splitting intended
ALLOW=$(printf '%s\n' $ALLOW | sed '/^$/d' | sort -u | tr '\n' ' ' | sed 's/ $//')
# LibreChat only needs Keycloak from outside – with Keycloak in the LAN (KEYCLOAK_INTERNAL_IP or a private DNS
# answer) it needs no internet at all
LC_ONLY="$ALLOW"
RESOLV=/etc/resolv.conf; [ -f /run/systemd/resolve/resolv.conf ] && RESOLV=/run/systemd/resolve/resolv.conf
DNS=$(awk '$1=="nameserver" && $2 !~ /^127\./ && $2 !~ /:/ {print $2}' "$RESOLV" | sort -u | tr '\n' ' ' | sed 's/ $//')
# Privacy guard and local image model: Bifrost may reach exactly the vLLM servers (host:port) in the LAN
GUARD_DST=""
VLLM_KEYS=""
is_true PRIVACY_GUARD && ! is_true GUARD_TEST && VLLM_KEYS="GUARD_PRIVACY_URL GUARD_SAFETY_URL GUARD_EMBEDDING_URL GUARD_ANSWER_URL"
[ "$DOCS_VISION_LOCAL_ON" = true ] && VLLM_KEYS="$VLLM_KEYS DOCS_VISION_URL"
if [ -n "$VLLM_KEYS" ]; then
  for key in $VLLM_KEYS; do
    url=$(setup_get "$key"); hp=${url#*://}; hp=${hp%%/*}; host=${hp%%:*}; port=${hp##*:}
    [ "$port" = "$hp" ] && { case "$url" in https:*) port=443 ;; *) port=80 ;; esac; }
    if [[ $host =~ $IPV4_RE ]]; then ips=$host
    else ips=$( { getent ahostsv4 "$host" 2>/dev/null || true; } | awk '{print $1}' | sort -u | tr '\n' ' '); fi
    [ -n "$ips" ] || warn "vLLM: $host ($key) cannot be resolved – no firewall exception."
    for ip in $ips; do GUARD_DST="$GUARD_DST $ip:$port"; done
  done
  # shellcheck disable=SC2086  # word splitting intended
  GUARD_DST=$(printf '%s\n' $GUARD_DST | sed '/^$/d' | sort -u | tr '\n' ' ' | sed 's/ $//')
fi
umask 022
cat > "$EGRESS_ENV" <<EOF
# LAN block – generated by setup.sh on every run (do not edit by hand)
# Internal destinations that stay reachable despite the block (port 443 only) – Keycloak ($KC_HOST)
ALLOW_PRIVATE_DST="$ALLOW"
# DNS servers of the host (port 53 only) – from $RESOLV
ALLOW_DNS="$DNS"
# Keycloak in the LAN: LibreChat gets no internet, only Keycloak:443 and DNS (empty = internet as the other stacks)
LIBRECHAT_ONLY_DST="$LC_ONLY"
# Privacy guard and local image model: vLLM servers in the LAN that Bifrost (bifrost-outbound) may reach, as ip:port
BIFROST_LAN_DST="$GUARD_DST"
# Documents: the NAS (SMB) that only docs-sync (docs-outbound) may reach, as ip:445 (empty = documents off)
DOCS_NAS_DST="${DOCS_IP:+$DOCS_IP:445}"
EOF
umask 077
UNIT=/etc/systemd/system/kira-egress-firewall.service
if is_true LAN_BLOCK; then
  if command -v systemctl >/dev/null && [ -d /run/systemd/system ] && command -v iptables >/dev/null; then
    umask 022
    cat > "$UNIT" <<'EOF'
[Unit]
Description=KIRA – container networks without access to LAN and host (LAN block)
After=docker.service
Requires=docker.service
PartOf=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/opt/kira/scripts/egress-firewall.sh apply
ExecStop=/opt/kira/scripts/egress-firewall.sh remove

[Install]
WantedBy=multi-user.target docker.service
EOF
    umask 077
    systemctl daemon-reload || warn "systemctl daemon-reload failed"
    systemctl enable kira-egress-firewall.service >/dev/null 2>&1 || true
    if systemctl restart kira-egress-firewall.service; then
      info "LAN block active${ALLOW:+ (exception Keycloak: $ALLOW:443)}."
    else
      warn "LAN block not active – journalctl -u kira-egress-firewall"
    fi
    if [ -z "$ALLOW" ]; then
      info "Note: no internal Keycloak address – Keycloak is reached via the internet."
    fi
  else
    warn "LAN block not set up (systemd or iptables missing) – manually: $KIRA/scripts/egress-firewall.sh apply"
  fi
else
  if [ -f "$UNIT" ]; then
    systemctl disable --now kira-egress-firewall.service >/dev/null 2>&1 || true
    rm -f "$UNIT"; systemctl daemon-reload >/dev/null 2>&1 || true
    info "LAN block removed (LAN_BLOCK=false)."
  else
    info "LAN block off (LAN_BLOCK=false)."
  fi
fi

# ---------------------------------------------------------------- 10. Monitoring, backup
section "Monitoring and backup"
MON_ENV=$KIRA/env/monitoring.env
ensure_yesno UPTIME_KUMA "Monitoring with Uptime Kuma (push monitors for container health and backup; without it: container problems and failed backups only to Slack, if switched on, and syslog)?"
ask_slack() {   # sets SLACK_URL
  SLACK_URL=""
  while [ -z "$SLACK_URL" ]; do
    ask_optional SLACK_URL "Slack incoming webhook URL (https://hooks.slack.com/…; empty = no Slack, SLACK=false)" secret
    if [ -z "$SLACK_URL" ]; then setup_set SLACK false; info "Slack switched off (SLACK=false in env/setup.env)."; return; fi
    [[ $SLACK_URL == https://* ]] || { echo "  The webhook URL starts with https://." >&2; SLACK_URL=""; }
  done
}

ask_kuma() {   # sets KUMA_HEALTH, KUMA_BACKUP, KUMA_RES
  KUMA_HEALTH="" KUMA_BACKUP="" KUMA_RES=""
  while [ -z "$KUMA_HEALTH$KUMA_BACKUP" ]; do
    ask_optional KUMA_HEALTH "Uptime Kuma push URL for the container health (monitor \"KIRA Container\", empty = none)"
    ask_optional KUMA_BACKUP "Uptime Kuma push URL for the backup (monitor \"KIRA Backup\", empty = none)"
    [ -n "$KUMA_HEALTH$KUMA_BACKUP" ] || echo "  At least one push URL – or set UPTIME_KUMA=false in env/setup.env." >&2
  done
  for u in "$KUMA_HEALTH" "$KUMA_BACKUP"; do
    [ -z "$u" ] || [[ $u == https://* ]] || die "URLs must start with https://."
  done
  ask_optional KUMA_IP "Internal IP through which Uptime Kuma can be reached (empty = normal DNS)"
  if [ -n "$KUMA_IP" ]; then
    [[ $KUMA_IP =~ $IPV4_RE ]] || die "invalid IP: $KUMA_IP"
    local h=${KUMA_HEALTH:-$KUMA_BACKUP}; h=${h#*://}; KUMA_RES="${h%%/*}:443:$KUMA_IP"
  fi
}

if [ -f "$MON_ENV" ]; then
  # Slack (SLACK in env/setup.env): off = webhook removed; on without webhook = asked
  if ! is_true SLACK; then
    if [ -n "$(env_get "$MON_ENV" SLACK_WEBHOOK_URL)" ]; then
      env_set "$MON_ENV" SLACK_WEBHOOK_URL ""; info "Slack switched off – webhook removed from kira/env/monitoring.env."
    fi
  elif [ -z "$(env_get "$MON_ENV" SLACK_WEBHOOK_URL)" ]; then
    ask_slack
    [ -z "$SLACK_URL" ] || { env_set "$MON_ENV" SLACK_WEBHOOK_URL "$SLACK_URL"; info "Slack webhook added to kira/env/monitoring.env."; }
    unset SLACK_URL
  fi
  if ! is_true UPTIME_KUMA; then
    if [ -n "$(env_get "$MON_ENV" KUMA_PUSH_HEALTH)$(env_get "$MON_ENV" KUMA_PUSH_BACKUP)" ]; then
      env_set "$MON_ENV" KUMA_PUSH_HEALTH ""; env_set "$MON_ENV" KUMA_PUSH_BACKUP ""; env_set "$MON_ENV" KUMA_RESOLVE ""
      info "Uptime Kuma switched off – push URLs removed from kira/env/monitoring.env (delete the monitors in Uptime Kuma)."
    fi
  elif [ -z "$(env_get "$MON_ENV" KUMA_PUSH_HEALTH)$(env_get "$MON_ENV" KUMA_PUSH_BACKUP)" ]; then
    ask_kuma
    env_set "$MON_ENV" KUMA_PUSH_HEALTH "${KUMA_HEALTH%%\?*}"
    env_set "$MON_ENV" KUMA_PUSH_BACKUP "${KUMA_BACKUP%%\?*}"
    env_set "$MON_ENV" KUMA_RESOLVE "$KUMA_RES"
    info "Uptime Kuma push URLs added to kira/env/monitoring.env."
  else
    info "kira/env/monitoring.env exists – unchanged."
  fi
else
  SLACK_URL=""
  if is_true SLACK; then ask_slack; fi
  KUMA_HEALTH="" KUMA_BACKUP="" KUMA_RES=""
  if is_true UPTIME_KUMA; then ask_kuma; fi
  cat > "$MON_ENV" <<EOF
# Monitoring – generated by setup.sh (used by scripts/monitor.sh, backup.sh, usage-report.sh). Empty = off.
SLACK_WEBHOOK_URL=$SLACK_URL
# Uptime Kuma (UPTIME_KUMA in env/setup.env) – empty = off; then container problems go to Slack
KUMA_PUSH_HEALTH=${KUMA_HEALTH%%\?*}
KUMA_PUSH_BACKUP=${KUMA_BACKUP%%\?*}
# Reach Uptime Kuma internally instead of via the public IP (no hairpin NAT): "host:443:ip"
KUMA_RESOLVE="$KUMA_RES"
# Budget warning in percent – one Slack message per threshold and budget time window
BUDGET_ALERT_THRESHOLDS="80 100"
# Report short windows (hours/days) only at these thresholds
BUDGET_ALERT_THRESHOLDS_SHORT="100"
BACKUP_DIR=/var/backups/kira
BACKUP_KEEP_DAYS=14
EOF
  unset SLACK_URL
  info "kira/env/monitoring.env created."
fi
if ! is_true UPTIME_KUMA && ! is_true SLACK; then
  warn "Neither Uptime Kuma nor Slack: container problems and failed backups only appear in syslog (journalctl -t kira-monitor, -t kira-backup)."
fi
if [ -d /etc/cron.d ]; then
  umask 022
  cat > /etc/cron.d/kira <<'EOF'
# KIRA – generated by /opt/kira/setup.sh (output in syslog: journalctl -t kira-…)
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
# every 5 minutes: container health to Uptime Kuma (without it: problems to Slack), budget warnings to Slack (each if on)
*/5 * * * * root /opt/kira/scripts/monitor.sh 2>&1 | logger -t kira-monitor
# daily at 02:30: back up databases, files and /opt stacks
30 2 * * * root /opt/kira/scripts/backup.sh 2>&1 | logger -t kira-backup
# every 5 minutes: per-user profiles from the Keycloak groups (agents of all groups of a user, GUARD_EXEMPT_GROUP, own
# agents) – only active with agents per group and env/keycloak-sync.env
*/5 * * * * root python3 -I /opt/kira/scripts/builder-sync.py --quiet 2>&1 | logger -t kira-builders
EOF
  if is_true SLACK; then
    cat >> /etc/cron.d/kira <<'EOF'
# on the 1st of the month at 08:05: costs per user and key (previous month) to Slack
5 8 1 * * root /opt/kira/scripts/usage-report.sh 2>&1 | logger -t kira-usage
EOF
  fi
  if is_true PRIVACY_GUARD && is_true GUARD_SLACK && is_true SLACK; then
    cat >> /etc/cron.d/kira <<'EOF'
# Mondays at 08:10: privacy guard counts of the last week (no content) to Slack
10 8 * * 1 root /opt/kira/scripts/privacy-report.sh 2>&1 | logger -t kira-privacy
EOF
  fi
  if is_true ADMIN_ENABLED; then
    cat >> /etc/cron.d/kira <<'EOF'
# every 2 minutes: state of the server and decisions of the privacy guard for the admin interface (/opt/admin/data)
*/2 * * * * root /opt/kira/scripts/admin-collect.sh 2>&1 | logger -t kira-admin
# every minute: apply the changes requested in the admin interface (checked, then setup.sh --apply)
* * * * * root python3 -I /opt/kira/scripts/admin-apply.py 2>&1 | logger -t kira-admin-apply
EOF
  fi
  if is_true DOCS_ENABLED; then
    cat >> /etc/cron.d/kira <<'EOF'
# nightly at 03:15: restart LibreChat if the template skills changed (it reads them only when it starts)
15 3 * * * root /opt/kira/scripts/templates-reload.sh --quiet 2>&1 | logger -t kira-templates
EOF
  fi
  umask 077
  info "/etc/cron.d/kira written."
  command -v cron >/dev/null || command -v crond >/dev/null \
    || warn "cron is not installed – monitoring and backup only run after: apt install cron"
else
  warn "/etc/cron.d is missing – create the cron entries from the README by hand."
fi

# ---------------------------------------------------------------- 11. Permissions
for d in "${STACK_DIRS[@]}"; do
  chmod 700 "$d/env"
  find "$d/env" -type f -exec chmod 600 {} +
done
chmod 644 "$KIRA/config/librechat.yaml" "$KIRA/config/docs-agents.json" "$EGRESS_ENV" "$BIFROST_JSON" "$CADDY/config/Caddyfile"
chmod 700 "$KIRA/scripts"
chmod 755 "$KIRA/scripts"/*.sh "$KIRA/scripts"/*.py

# ---------------------------------------------------------------- 11b. Privacy guard: Bifrost image with the plugin
VERSIONS_BF=$BIFROST/env/versions.env
if is_true PRIVACY_GUARD; then
  section "Privacy guard (Bifrost with plugin)"
  BF_TAG=$(env_get "$VERSIONS_BF" BIFROST_TAG)
  PG_DIR=$BIFROST/plugins/privacy-guard
  [ -f "$PG_DIR/Dockerfile" ] || die "$PG_DIR is missing – copy it from the package."
  # image tag = Bifrost version + hash of the plugin sources: a new plugin or Bifrost version builds a new image
  PG_HASH=$(cd "$PG_DIR" && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -c1-10)
  GUARD_IMAGE="kira/bifrost-guard:${BF_TAG}-${PG_HASH}"
  if docker image inspect "$GUARD_IMAGE" >/dev/null 2>&1; then
    info "Image $GUARD_IMAGE exists."
  else
    info "Building $GUARD_IMAGE – Bifrost $BF_TAG with the privacy-guard plugin (takes 5–15 minutes) …"
    # the same base images as the official Bifrost build of this version (Go plugins need identical toolchains)
    UPSTREAM=$(curl -fsSL -m 30 "https://raw.githubusercontent.com/maximhq/bifrost/transports/$BF_TAG/transports/Dockerfile") \
      || die "Official Bifrost Dockerfile for $BF_TAG not reachable (GitHub) – check BIFROST_TAG in $VERSIONS_BF."
    FROMS=$(printf '%s\n' "$UPSTREAM" | sed -n 's/^[[:space:]]*FROM[[:space:]]\{1,\}\([^[:space:]]*\).*/\1/p')
    NODE_IMG=$(printf '%s\n' "$FROMS" | grep '^node:' | head -1 || true)
    GO_IMG=$(printf '%s\n' "$FROMS" | grep '^golang:' | head -1 || true)
    RT_IMG=$(printf '%s\n' "$FROMS" | grep '^alpine:' | tail -1 || true)
    [ -n "$NODE_IMG" ] && [ -n "$GO_IMG" ] && [ -n "$RT_IMG" ] \
      || die "Base images not found in the official Dockerfile of Bifrost $BF_TAG – the build has to be adapted (kira/PRIVACY-GUARD.md)."
    docker build --build-arg BIFROST_TAG="$BF_TAG" --build-arg NODE_IMAGE="$NODE_IMG" --build-arg GO_IMAGE="$GO_IMG" \
      --build-arg RUNTIME_IMAGE="$RT_IMG" -t "$GUARD_IMAGE" "$PG_DIR" \
      || die "Build of $GUARD_IMAGE failed – details above (kira/PRIVACY-GUARD.md, section Troubleshooting)."
    info "Image $GUARD_IMAGE built."
  fi
  env_set "$VERSIONS_BF" BIFROST_IMAGE "$GUARD_IMAGE"
else
  sed -i '/^BIFROST_IMAGE=/d' "$VERSIONS_BF" 2>/dev/null || true   # guard off: the official image
fi

# ---------------------------------------------------------------- 11d. Admin interface (optional, stack admin)
VERSIONS_ADMIN=$ADMIN/env/versions.env
admin_db_accounts() { :; }
if is_true ADMIN_ENABLED; then
  section "Admin interface"
  WEB_ENV=$ADMIN/env/admin-web.env ALOGIN_ENV=$ADMIN/env/admin-login.env
  umask 022; mkdir -p "$ADMIN/data" "$ADMIN/queue/pending"; umask 077
  chmod 755 "$ADMIN/data" "$ADMIN/queue"
  # the queue of change requests: written by admin-web (user 10002), read by root (scripts/admin-apply.py)
  if [ -L "$ADMIN/queue/pending" ]; then rm -f "$ADMIN/queue/pending"; mkdir "$ADMIN/queue/pending"; fi
  chown root:root "$ADMIN/queue"; chown -h 10002:10002 "$ADMIN/queue/pending"; chmod 700 "$ADMIN/queue/pending"
  # who gets in: the Keycloak group ADMIN_UI_GROUP – a group of its own, separate from the admins of KIRA. Installations
  # from before that setting (it is empty): with agents per group the admins' group of KIRA, otherwise the client role
  # admin. Optional second group that may only read (ADMIN_AUDITOR_GROUP)
  if [ -n "$(setup_get ADMIN_UI_GROUP)" ]; then
    a_claim=groups; a_group=$(setup_get ADMIN_UI_GROUP)
  elif is_true AGENT_GROUPS; then
    a_claim=groups
    a_group=$(env_get "$KIRA/agents/groups.env" ADMIN_GROUP); a_group=${a_group:-$(env_get "$KIRA/agents/groups.env.example" ADMIN_GROUP)}
    a_group=${a_group:-kira-admins}
  else
    a_claim="roles"; a_group="admin"
  fi
  [ -n "$(setup_get ADMIN_UI_GROUP)" ] || warn "Admin interface: its admins are the admins of KIRA ($a_group). Give it a group of its own – run bash $KIRA/setup.sh on the console, it asks for it (ADMIN_UI_GROUP)."
  a_auditor=$(setup_get ADMIN_AUDITOR_GROUP)
  A_SECRET=$(env_get "$WEB_ENV" ADMIN_SECRET); A_SECRET=${A_SECRET:-$(random_hex 32)}
  A_PG_PW=$(env_get "$WEB_ENV" BIFROST_RO_PASSWORD); A_PG_PW=${A_PG_PW:-$(random_hex 24)}
  A_MONGO_PW=$(env_get "$WEB_ENV" MONGO_RO_PASSWORD); A_MONGO_PW=${A_MONGO_PW:-$(random_hex 24)}
  A_CLIENT_SECRET=$(env_get "$ALOGIN_ENV" OAUTH2_PROXY_CLIENT_SECRET)
  if [ -z "$A_CLIENT_SECRET" ]; then
    info "Keycloak client $(setup_get ADMIN_CLIENT_ID) for the admin interface (admin/README.md, section Keycloak) – tab Credentials."
    ask A_CLIENT_SECRET "Keycloak: client secret of the client $(setup_get ADMIN_CLIENT_ID) (admin interface), tab Credentials" secret
  fi
  A_COOKIE=$(env_get "$ALOGIN_ENV" OAUTH2_PROXY_COOKIE_SECRET); A_COOKIE=${A_COOKIE:-$(random_hex 16)}
  # "Log out" in the interface: end the session of the login service, then the one at Keycloak (otherwise the next
  # visit would log in again without asking). The login service only redirects to hosts it is told (whitelist).
  A_ISSUER=$(env_get "$LC_ENV" OPENID_ISSUER)
  A_KC_HOST=${A_ISSUER#*://}; A_KC_HOST=${A_KC_HOST%%/*}
  A_LOGOUT="/oauth2/sign_out?rd=$(python3 -I -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' \
    "$A_ISSUER/protocol/openid-connect/logout?client_id=$(setup_get ADMIN_CLIENT_ID)")"
  cat > "$WEB_ENV" <<EOF
# admin-web – generated by /opt/kira/setup.sh on every run (secrets are kept)
ADMIN_GROUPS=$a_group
AUDITOR_GROUPS=$a_auditor
LOGOUT_URL=$A_LOGOUT
# pseudonyms of the users and form tokens – a new value changes every pseudonym
ADMIN_SECRET=$A_SECRET
# read-only accounts (created by setup.sh in both databases)
BIFROST_RO_PASSWORD=$A_PG_PW
MONGO_RO_PASSWORD=$A_MONGO_PW
BIFROST_DSN=postgresql://kira_admin_ro:$A_PG_PW@bifrost-db:5432/bifrost
MONGO_URI=mongodb://kira_admin_ro:$A_MONGO_PW@librechat-mongodb:27017/LibreChat?authSource=admin
DATA_DIR=/data
STATE_DIR=/state
QUEUE_DIR=/queue
KIRA_LANGUAGE=$KIRA_LANG
KIRA_TZ=$KIRA_TZ
EOF
  cat > "$ALOGIN_ENV" <<EOF
# admin-login (oauth2-proxy) – generated by /opt/kira/setup.sh on every run (secrets are kept)
OAUTH2_PROXY_PROVIDER=oidc
OAUTH2_PROXY_PROVIDER_DISPLAY_NAME=Keycloak
OAUTH2_PROXY_OIDC_ISSUER_URL=$(env_get "$LC_ENV" OPENID_ISSUER)
OAUTH2_PROXY_CLIENT_ID=$(setup_get ADMIN_CLIENT_ID)
OAUTH2_PROXY_CLIENT_SECRET=$A_CLIENT_SECRET
OAUTH2_PROXY_CODE_CHALLENGE_METHOD=S256
OAUTH2_PROXY_SCOPE=openid profile email
OAUTH2_PROXY_OIDC_GROUPS_CLAIM=$a_claim
# only these groups get a session at all (admin-web checks them again)
OAUTH2_PROXY_ALLOWED_GROUPS=$a_group${a_auditor:+,$a_auditor}
# after "Log out" the browser is sent on to Keycloak to end the session there as well
OAUTH2_PROXY_WHITELIST_DOMAINS=$A_KC_HOST
OAUTH2_PROXY_EMAIL_DOMAINS=*
OAUTH2_PROXY_HTTP_ADDRESS=0.0.0.0:4180
OAUTH2_PROXY_REVERSE_PROXY=true
OAUTH2_PROXY_REDIRECT_URL=https://$(setup_get ADMIN_DOMAIN)/oauth2/callback
OAUTH2_PROXY_UPSTREAMS=static://404
OAUTH2_PROXY_SET_XAUTHREQUEST=true
OAUTH2_PROXY_SKIP_PROVIDER_BUTTON=true
OAUTH2_PROXY_COOKIE_NAME=__Secure-kira-admin
OAUTH2_PROXY_COOKIE_SECRET=$A_COOKIE
OAUTH2_PROXY_COOKIE_SECURE=true
OAUTH2_PROXY_COOKIE_SAMESITE=lax
OAUTH2_PROXY_COOKIE_EXPIRE=8h
OAUTH2_PROXY_COOKIE_REFRESH=30m
OAUTH2_PROXY_REQUEST_LOGGING=false
OAUTH2_PROXY_STANDARD_LOGGING=true
OAUTH2_PROXY_AUTH_LOGGING=true
EOF
  chmod 600 "$WEB_ENV" "$ALOGIN_ENV"
  unset A_SECRET A_CLIENT_SECRET A_COOKIE
  # read-only accounts in the Bifrost and the LibreChat database – created (or given the current password) right
  # before the stack admin starts; the SQL and the script go in via standard input, not the command line
  admin_db_accounts() {
    for _ in $(seq 30); do running bifrost-db && running librechat-mongodb && break; sleep 2; done
    docker exec -i bifrost-db psql -U postgres -d bifrost -v ON_ERROR_STOP=1 -q >/dev/null <<SQL \
      || warn "admin interface: read-only account in the Bifrost database could not be created – costs and requests stay empty (run setup.sh again)."
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'kira_admin_ro') THEN CREATE ROLE kira_admin_ro LOGIN; END IF;
END \$\$;
ALTER ROLE kira_admin_ro WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '$A_PG_PW';
GRANT CONNECT ON DATABASE bifrost TO kira_admin_ro;
GRANT pg_read_all_data TO kira_admin_ro;
ALTER ROLE kira_admin_ro SET default_transaction_read_only = on;
SQL
    # shellcheck disable=SC2016  # the variables are those of the container
    docker exec -i librechat-mongodb sh -c 'mongosh --quiet --norc -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin --file /dev/stdin' >/dev/null <<JS \
      || warn "admin interface: read-only account in the LibreChat database could not be created – usage and chats stay empty (run setup.sh again)."
const a = db.getSiblingDB("admin");
const spec = { pwd: "$A_MONGO_PW", roles: [{ role: "read", db: "LibreChat" }] };
if (a.getUser("kira_admin_ro")) { a.updateUser("kira_admin_ro", spec); } else { a.createUser(Object.assign({ user: "kira_admin_ro" }, spec)); }
JS
  }
  # image kira/admin: tag = hash of the sources and the base image
  PY_IMG_A=$(env_get "$VERSIONS_ADMIN" PYTHON_IMAGE); PY_IMG_A=${PY_IMG_A:-python:3.13-slim-bookworm}
  A_HASH=$( { (cd "$ADMIN/app" && find . -type f ! -name '*.pyc' ! -path '*/__pycache__/*' -print0 | sort -z \
              | xargs -0 sha256sum); echo "$PY_IMG_A"; } | sha256sum | cut -c1-10)
  ADMIN_IMAGE="kira/admin:$A_HASH"
  if docker image inspect "$ADMIN_IMAGE" >/dev/null 2>&1; then
    info "Image $ADMIN_IMAGE exists."
  else
    info "Building $ADMIN_IMAGE (Python – a minute or two) …"
    docker build --pull --build-arg PYTHON_IMAGE="$PY_IMG_A" -t "$ADMIN_IMAGE" "$ADMIN/app" \
      || die "Build of $ADMIN_IMAGE failed – details above (admin/README.md)."
  fi
  env_set "$VERSIONS_ADMIN" ADMIN_IMAGE "$ADMIN_IMAGE"
  info "Admin interface: https://$(setup_get ADMIN_DOMAIN) – group $a_group${a_auditor:+, read only: $a_auditor}."
fi
compose_env "$ADMIN/env/compose.env"

# ---------------------------------------------------------------- 11c. Documents: image kira/docs
VERSIONS_DOCS=$DOCS/env/versions.env
if is_true DOCS_ENABLED; then
  section "Documents (image kira/docs)"
  PY_IMG=$(env_get "$VERSIONS_DOCS" PYTHON_IMAGE); PY_IMG=${PY_IMG:-python:3.13-slim-bookworm}
  # tag = hash of the sources and the base image: a new package or base image builds a new image
  D_HASH=$( { (cd "$DOCS/app" && find . -type f ! -name '*.pyc' ! -path '*/__pycache__/*' -print0 | sort -z \
              | xargs -0 sha256sum); echo "$PY_IMG"; } | sha256sum | cut -c1-10)
  DOCS_IMAGE="kira/docs:$D_HASH"
  if docker image inspect "$DOCS_IMAGE" >/dev/null 2>&1; then
    info "Image $DOCS_IMAGE exists."
  else
    info "Building $DOCS_IMAGE (Python – a few minutes) …"
    docker build --pull --build-arg PYTHON_IMAGE="$PY_IMG" -t "$DOCS_IMAGE" "$DOCS/app" \
      || die "Build of $DOCS_IMAGE failed – details above (docs/README.md)."
  fi
  env_set "$VERSIONS_DOCS" DOCS_IMAGE "$DOCS_IMAGE"
fi

# ---------------------------------------------------------------- 12. Start
section "Start"
# LibreChat connects its MCP servers (intranet, document search) when it starts – those stacks start before it
STACKS=(bifrost websearch)
is_true CODE_INTERPRETER && STACKS+=(codeinterpreter)
is_true ONYX_ENABLED && STACKS+=(onyx)
is_true DOCS_ENABLED && STACKS+=(docs)
STACKS+=(kira)
is_true ADMIN_ENABLED && STACKS+=(admin)       # after bifrost and kira: it reads their databases
STACKS+=(caddy)
running() { [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = "true" ]; }
groups_pending() {   # agents per group: plan differs from the last applied state
  local plan=$KIRA/config/agent-groups.json state=$KIRA/config/agent-groups.state.json
  if is_true AGENT_GROUPS; then
    ! cmp -s "$plan" "$state" || [ "$(env_get "$LC_ENV" OPENID_ROLE_SYNC_ENABLED)" != true ]
  else
    # also without a state yet: the role permissions (agents, "+") are set there
    if cmp -s "$plan" "$state"; then return 1; fi
  fi
}

info "Order: ${STACKS[*]}. Alternatively paste /opt/<stack>/docker-compose.yml into Portainer for each stack."
if [ "$UPDATE" = true ]; then
  ask_yesno START "Pull newer images and start the stacks now with docker compose (--update)?"
else
  ask_yesno START "Start (or update) the stacks now with docker compose? (images only if missing; newer ones: setup.sh --update)"
fi
if [ "$START" = true ]; then
  for s in "${STACKS[@]}"; do
    if [ "$s" = codeinterpreter ]; then
      # built from source (no public images): only when the version changed or an image is missing
      CA=$CODEI/codeapi.sh
      stamp=$CODEI/env/built.version
      if [ "$(cat "$stamp" 2>/dev/null)" != "$CODE_VERSION" ] \
         || ! docker image inspect codeinterpreter-api codeinterpreter-sandbox-runner >/dev/null 2>&1; then
        info "--- codeinterpreter: building $CODE_VERSION (first build 30 minutes or more – it compiles the sandbox runtimes)"
        bash "$CA" build || die "build of the code interpreter failed – details above (codeinterpreter/README.md)."
        echo "$CODE_VERSION" > "$stamp"
      fi
      if [ "$UPDATE" = true ]; then
        info "--- codeinterpreter: pulling images (--update)"
        bash "$CA" pull redis minio \
          || die "images of the code interpreter could not be pulled (REDIS_IMAGE/MINIO_IMAGE in $CODEI/env/versions.env)."
      fi
      info "--- codeinterpreter: starting"
      bash "$CA" up -d --no-build --remove-orphans || die "starting the code interpreter failed – bash $CA logs"
      # delete files in its storage after 2 days (it only uses them for 24 h; the results are stored in LibreChat)
      for _ in $(seq 30); do running codeapi-files && break; sleep 2; done
      docker exec -e KIRA_EXPIRE_DAYS=2 codeapi-files bun -e "$(cat "$CODEI/lifecycle.js")" \
        || warn "code interpreter: expiry of its files not set – run setup.sh again (codeinterpreter/README.md)."
      continue
    fi
    f=/opt/$s/docker-compose.yml
    # without --update, "up" pulls only missing images (a new tag in versions.env); with it, newer ones as well
    if [ "$UPDATE" = true ]; then
      info "--- $s: pulling images (--update)"
      if [ "$s" = bifrost ] && is_true PRIVACY_GUARD; then
        docker compose -f "$f" pull db || die "images for $s could not be pulled – check the tag in /opt/$s/env/versions.env."
      elif [ "$s" = docs ]; then
        # kira/docs is built locally (11c) – only the login service comes from a registry
        docker compose -f "$f" pull docs-login || die "image of the login service could not be pulled – OAUTH2_PROXY_TAG in /opt/docs/env/versions.env."
      elif [ "$s" = admin ]; then
        docker compose -f "$f" pull admin-login || die "image of the login service could not be pulled – OAUTH2_PROXY_TAG in /opt/admin/env/versions.env."
      else
        docker compose -f "$f" pull || die "images for $s could not be pulled – check the tag in /opt/$s/env/versions.env."
      fi
    fi
    [ "$s" = admin ] && admin_db_accounts
    info "--- $s: starting"
    docker compose -f "$f" up -d --remove-orphans \
      || die "starting $s failed (image missing? check the tag in /opt/$s/env/versions.env) – docker compose -f $f logs"
  done
  is_true ADMIN_ENABLED && { /opt/kira/scripts/admin-collect.sh || warn "admin interface: first state report failed (scripts/admin-collect.sh)."; }
  # Configuration files change without the container being recreated – reload them explicitly
  if [ "$HASH_BIFROST_BEFORE" != "$HASH_BIFROST_AFTER" ] && running bifrost; then
    info "bifrost.json changed – restarting Bifrost."; docker restart bifrost >/dev/null
  fi
  if [ "$HASH_LC_BEFORE" != "$HASH_LC_AFTER" ] && running librechat; then
    info "librechat.yaml or branding changed – restarting LibreChat."; docker restart librechat >/dev/null
  fi
  # config/docs-agents.json is mounted as a single file: a rewritten file (new inode) stays invisible to running
  # containers until they restart – compare what they see with the file on the host
  for c in docs-sync docs-search docs-download; do
    if running "$c" && ! docker exec "$c" cat /config/docs-agents.json 2>/dev/null | cmp -s - "$KIRA/config/docs-agents.json"; then
      info "docs-agents.json changed – restarting $c."; docker restart "$c" >/dev/null
    fi
  done
  if [ "$HASH_CADDY_BEFORE" != "$HASH_CADDY_AFTER" ] && running caddy; then
    info "Caddy configuration changed – reloading."
    docker exec caddy caddy reload --config /etc/caddy/Caddyfile >/dev/null \
      || warn "Caddy refused the new configuration and keeps the old one – it would not start with it after a restart. Details: docker exec caddy caddy validate --config /etc/caddy/Caddyfile (files in $SITES)"
  fi
  if ! is_true ONYX_ENABLED && running onyx-api; then
    info "Note: Onyx is off but still running – stop it with: docker compose -f /opt/onyx/docker-compose.yml down"
  fi
  if is_true DOCS_ENABLED && running docs-sync; then
    info "Documents: checking the NAS connection …"
    docker exec docs-sync python -m kiradocs.sync --check \
      || warn "NAS not readable from docs-sync – address, share, account and firewall (docs/README.md, Troubleshooting)."
    # LibreChat reads the template skills only when it starts – restart it now if they changed
    "$KIRA/scripts/templates-reload.sh" || warn "templates-reload.sh failed – details above."
  fi
  if ! is_true DOCS_ENABLED && running docs-sync; then
    info "Note: documents are off but still running – stop them with: docker compose -f /opt/docs/docker-compose.yml down"
  fi
  if ! is_true CODE_INTERPRETER && running codeapi; then
    info "Note: the code interpreter is off but still running – stop it with: bash $CODEI/codeapi.sh down"
  fi
  if groups_pending && running librechat; then
    bash "$KIRA/scripts/agent-groups.sh" --no-regenerate || warn "Agents per group not applied – run $KIRA/scripts/agent-groups.sh again."
  fi
  if has_profiles && running librechat; then
    info "Per-user profiles (several groups, GUARD_EXEMPT_GROUP, own agents):"
    python3 -I "$KIRA/scripts/builder-sync.py" || warn "Profile sync failed – details above; it runs again every 5 minutes."
  fi
  "$KIRA/scripts/self-test.sh" || warn "Self-test reported errors – details above, README section \"Troubleshooting\"."
else
  info "Not started. After starting (Portainer) check: $KIRA/scripts/self-test.sh"
  [ "$HASH_LC_BEFORE" != "$HASH_LC_AFTER" ] && running librechat && info "Note: librechat.yaml or branding changed – docker restart librechat"
  [ "$HASH_BIFROST_BEFORE" != "$HASH_BIFROST_AFTER" ] && running bifrost && info "Note: bifrost.json changed – docker restart bifrost"
  [ "$HASH_CADDY_BEFORE" != "$HASH_CADDY_AFTER" ] && running caddy && info "Note: Caddy changed – docker exec caddy caddy reload --config /etc/caddy/Caddyfile"
  running docs-download && ! docker exec docs-download cat /config/docs-agents.json 2>/dev/null | cmp -s - "$KIRA/config/docs-agents.json" \
    && info "Note: docs-agents.json changed – docker restart docs-sync docs-search docs-download"
  groups_pending && info "Note: agents per group not applied yet – after starting: bash $KIRA/scripts/agent-groups.sh"
fi

section "Next steps (README)"
info "1. Keycloak: in client $(env_get "$LC_ENV" OPENID_CLIENT_ID) allow the redirect URI https://$DOMAIN/oauth/openid/callback"
info "   and add https://$DOMAIN/login as post-logout redirect URI."
info "2. DNS: $DOMAIN${LD:+, $LD}${BD:+, $BD}$(is_true ONYX_ENABLED && printf ', %s' "$(setup_get ONYX_DOMAIN)")$(is_true ADMIN_ENABLED && printf ', %s' "$(setup_get ADMIN_DOMAIN)")$(is_true SITE_ENABLED && printf ', %s' "$(setup_get SITE_DOMAIN)") pointing to this server or the upstream proxy."
info "3. Log in at https://$DOMAIN – users with the Keycloak role admin become admins."
is_true AGENT_GROUPS && info "   Agents per group: in Keycloak add the mapper \"groups\" (full group path off) and set the default group (e.g. kira-users-default) under Realm settings → User registration → Default groups; admins = members of the ADMIN_GROUP (e.g. kira-admins) – no group, no login (README)."
is_true IMAGE_GENERATION && info "4. Create the image agent once: README, section \"Image agent\"."
is_true ONYX_ENABLED && info "5. Set up Onyx (admin account, LLM via Bifrost, API key, SharePoint): README, section \"Onyx\"."
is_true CODE_INTERPRETER && info "6. Code interpreter: in KIRA \"Erstelle eine Word-Datei mit …\" – the file appears in the chat (codeinterpreter/README.md)."
if is_true DOCS_ENABLED; then
  info "7. Documents: Keycloak client $(setup_get DOCS_CLIENT_ID) with redirect URI https://$DOMAIN/dokumente/oauth2/callback (docs/README.md);"
  info "   on the NAS one folder per agent with DOCS=true or TEMPLATES=true (folder name = NAME), templates in <agent>/_vorlagen."
  info "   First pass and status: docker logs -f docs-sync · cost estimate: docker exec docs-sync python -m kiradocs.sync --estimate"
fi
exit 0
