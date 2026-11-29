#!/usr/bin/env bash
# Unit tests of the privacy guard (bifrost/plugins/privacy-guard/kiraguard/guard, Go standard library only).
# The package is built inside the Bifrost image without a go.mod of its own – the test copies it into a temporary
# module. Needs Go 1.24 or newer.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
cp -r "$ROOT/bifrost/plugins/privacy-guard/kiraguard/guard" "$TMP/guard"
printf 'module kiratest\n\ngo 1.24\n' > "$TMP/go.mod"
cd "$TMP"
go vet ./guard
go test -count=1 "$@" ./guard
