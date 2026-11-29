#!/usr/bin/env bash
# ============================================================================
# run-checks.sh – the checks that need neither root nor Docker (the CI runs the same, tests/README.md)
#
#   tests/run-checks.sh            all checks below
#   tests/run-checks.sh <check> …  only these: secrets shell python js docs admin site guard compose
#
# shell   bash -n and shellcheck (severity warning) for every *.sh
# python  every *.py compiles
# js      tests of kira/scripts/agent-groups.js and builder-sync.js (node)
# docs    tests of the document services (needs the packages of docs/app/requirements.txt and poppler-utils)
# admin   tests of the admin interface and of the host side that applies its changes (optional: mongomock; the
#         Bifrost queries only with ADMIN_TEST_PG_DSN)
# site    the product page (built by kira/scripts/site-build.py) and kira/scripts/login-check.py against stand-ins
# guard   Go tests of the privacy guard (needs Go)
# secrets tests/secret-scan.py
# compose the vLLM compose file with every env template (the stacks on the KIRA server: setup/run-profiles.sh)
# A check whose tool is missing is skipped with a note, unless KIRA_CHECKS_STRICT=1 (CI).
# ============================================================================
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT" || exit 2
CHECKS=("$@")
[ ${#CHECKS[@]} -gt 0 ] || CHECKS=(secrets shell python js docs admin site guard compose)
failed=0

need() {  # need <command> – false (and a note) if missing
  command -v "$1" >/dev/null 2>&1 && return 0
  if [ "${KIRA_CHECKS_STRICT:-}" = 1 ]; then echo "  $1 is missing" >&2; failed=1; else echo "  skipped: $1 is missing"; fi
  return 1
}
files() {  # files <pattern> – tracked-style list without generated or cloned folders
  find . -name "$1" -not -path './.git/*' -not -path '*/node_modules/*' -not -path './codeinterpreter/src/*' \
    -not -path './tests/out/*' -not -path '*/__pycache__/*' | sort
}

for c in "${CHECKS[@]}"; do
  echo "== $c =="
  case $c in
    secrets) python3 tests/secret-scan.py || failed=1 ;;
    shell)
      while read -r f; do bash -n "$f" || failed=1; done < <(files '*.sh')
      if need shellcheck; then files '*.sh' | xargs shellcheck -S warning || failed=1; fi ;;
    python)
      while read -r f; do
        python3 -c 'import ast, sys; ast.parse(open(sys.argv[1], encoding="utf-8").read(), sys.argv[1])' "$f" || failed=1
      done < <(files '*.py') ;;
    js)
      if need node; then
        node tests/js/test_agent_groups.js "$ROOT/kira/scripts/agent-groups.js" >/dev/null || failed=1
        node tests/js/test_run_code.js "$ROOT/kira/scripts/agent-groups.js" || failed=1
        node tests/js/test_builder_sync.js "$ROOT/kira/scripts/builder-sync.js" || failed=1
      fi ;;
    docs)
      python3 tests/docs/test_retire.py || failed=1
      if need pdftoppm; then   # poppler-utils, as in the image of the document services
        log=$(mktemp)
        if python3 tests/docs/test_docs.py > "$log" 2>&1; then tail -3 "$log"; else cat "$log"; failed=1; fi
        rm -f "$log"
      fi ;;
    admin)
      log=$(mktemp)
      if python3 tests/admin/test_admin.py > "$log" 2>&1; then tail -3 "$log"; grep -o 'skipped.*' "$log" || true; else cat "$log"; failed=1; fi
      python3 tests/admin/test_apply.py > "$log.apply" 2>&1 || { cat "$log.apply"; failed=1; }
      python3 -W ignore tests/admin/test_external.py > "$log.apply" 2>&1 || { cat "$log.apply"; failed=1; }
      rm -f "$log.apply"
      if [ "${KIRA_CHECKS_STRICT:-}" = 1 ] && grep -q "skipped" "$log"; then echo "  a test was skipped (mongomock, ADMIN_TEST_PG_DSN)" >&2; failed=1; fi
      rm -f "$log" ;;
    site)
      log=$(mktemp)
      if python3 -W ignore tests/site/test_site.py > "$log" 2>&1; then tail -3 "$log"; else cat "$log"; failed=1; fi
      rm -f "$log" ;;
    guard) if need go; then tests/guard/run.sh || failed=1; fi ;;
    compose)
      if need docker; then
        for e in vllm/*.env.example; do
          # the templates leave VLLM_TAG (and the vision model) empty on purpose – test values for the check
          m=$(sed -n 's/^MODEL=//p' "$e")
          (cd vllm && VLLM_TAG=ci VLLM_API_KEY=ci MODEL=${m:-ci/model} docker compose --env-file "${e#vllm/}" config -q) \
            && echo "  $e ok" || failed=1
        done
      fi ;;
    *) echo "unknown check: $c" >&2; failed=1 ;;
  esac
done
[ $failed -eq 0 ] && echo "All checks passed." || { echo "At least one check failed." >&2; exit 1; }
