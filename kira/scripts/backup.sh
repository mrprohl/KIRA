#!/usr/bin/env bash
# ============================================================================
# backup.sh – daily via cron (/etc/cron.d/kira), can also be run by hand:
#   Bifrost DB, LibreChat MongoDB, RAG vector database, Onyx DB (if active), LibreChat uploads/images, the state of
#   the document sync (transcriptions – saves model calls) and the download log (if active) and
#   /opt/{caddy,bifrost,kira,websearch,onyx,codeinterpreter,docs} (incl. env/ – secrets!; without the code interpreter
#   sources) to $BACKUP_DIR/<date_time>/, kept for $BACKUP_KEEP_DAYS days.
#   Result -> Uptime Kuma (push monitor "KIRA Backup"), errors also -> Slack.
# Not backed up (rebuilt automatically): Meilisearch index, Onyx OpenSearch index, Firecrawl queues, code interpreter
# sources and its temporary files (results are stored in LibreChat), the copy of the NAS files (docs-sync fetches it
# again).
# Restore: README, section "Operations".
# ============================================================================
set -euo pipefail
. "$(dirname "$0")/lib.sh"

ts=$(date +%F_%H%M)
target="$BACKUP_DIR/$ts"

fail() {   # reason in the language of KIRA – it goes into the Slack message
  local msg="Backup $ts failed: $1"
  echo "$msg" >&2
  rm -rf "$target"            # do not leave an incomplete backup behind
  kuma_push "${KUMA_PUSH_BACKUP:-}" down "$msg"
  slack ":x: *KIRA – Backup $ts $(tr_ fehlgeschlagen failed):* $1 (Details: journalctl -t kira-backup)"
  exit 1
}
trap 'fail "$(tr_ "Fehler in Zeile" "error in line") $LINENO"' ERR

umask 077
mkdir -p "$target"
chmod 700 "$BACKUP_DIR"

# --- Bifrost (configuration, logs, budgets) ---
docker exec bifrost-db pg_dump -U postgres -Fc bifrost > "$target/bifrost.dump"
[ -s "$target/bifrost.dump" ] || fail "Dump Bifrost ist leer"

# --- LibreChat (MongoDB) ---
# credentials from the container's environment (env/mongodb.env); the password goes to mongodump in a config file
# (printf is a shell builtin) – never as an argument, which would show up in the process list of the host
docker exec librechat-mongodb sh -c 'umask 077; c=/tmp/.mongodump.yaml; trap "rm -f $c" EXIT
  printf "password: \"%s\"\n" "$MONGO_INITDB_ROOT_PASSWORD" > "$c"
  mongodump --quiet --archive --gzip --db LibreChat --authenticationDatabase admin \
    --username "$MONGO_INITDB_ROOT_USERNAME" --config "$c"' > "$target/librechat-mongo.archive.gz"
[ -s "$target/librechat-mongo.archive.gz" ] || fail "Dump MongoDB ist leer"

# --- RAG (vectors of the uploaded documents) ---
docker exec librechat-vectordb sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > "$target/rag.dump"
[ -s "$target/rag.dump" ] || fail "Dump RAG ist leer"

# --- LibreChat files (uploads, generated images) ---
docker cp librechat:/app/uploads - | gzip > "$target/librechat-uploads.tar.gz"
docker cp librechat:/app/client/public/images - | gzip > "$target/librechat-images.tar.gz"

# --- Onyx (incl. uploaded files, FILE_STORE_BACKEND=postgres) ---
if [ "$ONYX_ENABLED" = "true" ]; then
  docker exec onyx-db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc postgres' > "$target/onyx.dump"
  [ -s "$target/onyx.dump" ] || fail "Dump Onyx ist leer"
fi

# --- documents: state of the sync (incl. transcriptions) and download log ---
if [ "${DOCS_ENABLED:-}" = "true" ] && [ "$(docker inspect -f '{{.State.Running}}' docs-sync 2>/dev/null)" = "true" ]; then
  docker exec docs-sync python -c 'import sqlite3, sys; s = sqlite3.connect("/data/state.db"); d = sqlite3.connect("/tmp/state.db"); s.backup(d); d.close()'
  docker cp docs-sync:/tmp/state.db - | gzip > "$target/docs-state.tar.gz"
  docker exec docs-sync rm -f /tmp/state.db
  docker cp docs-download:/logs - 2>/dev/null | gzip > "$target/docs-logs.tar.gz" || true
fi

# --- admin interface: audit log and unlocks ---
if [ "${ADMIN_ENABLED:-}" = "true" ] && [ "$(docker inspect -f '{{.State.Running}}' admin-web 2>/dev/null)" = "true" ]; then
  docker cp admin-web:/state - | gzip > "$target/admin-state.tar.gz"
fi

# --- stack folders incl. secrets ---
dirs=()
for d in caddy bifrost kira websearch onyx codeinterpreter docs admin; do [ -d "/opt/$d" ] && dirs+=("$d"); done
tar czf "$target/opt-stacks.tgz" --exclude=codeinterpreter/src -C /opt "${dirs[@]}"

trap - ERR
find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -mtime +"$BACKUP_KEEP_DAYS" -exec rm -rf {} +

size=$(du -sh "$target" | cut -f1)
kuma_push "${KUMA_PUSH_BACKUP:-}" up "OK $ts ($size)"
echo "Backup $ts done: $target ($size)"
