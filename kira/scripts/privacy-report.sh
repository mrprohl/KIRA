#!/usr/bin/env bash
# ============================================================================
# privacy-report.sh – counts of the privacy guard (kira/PRIVACY-GUARD.md) from the Bifrost log, output + Slack.
#   no argument: last 7 days (this is how cron runs it on Mondays)   ·   <hours>: e.g. 24 for the last day
# Counts only decisions and categories – the plugin never logs content. Report text in the language of KIRA
# (KIRA_LANGUAGE, also sent to Slack).
# Note: the Docker log of Bifrost keeps about 50 MB (5 × 10 MB); with very many requests older lines are gone.
# ============================================================================
set -euo pipefail
. "$(dirname "$0")/lib.sh"

hours=${1:-168}
[[ $hours =~ ^[0-9]+$ ]] && [ "$hours" -ge 1 ] || { echo "Usage: $0 [hours]" >&2; exit 2; }
if [ "$(sed -n 's/^PRIVACY_GUARD=//p' "$KIRA_DIR/env/setup.env" | tail -1 | tr -d '"')" != "true" ]; then
  echo "Privacy guard is off (PRIVACY_GUARD in env/setup.env)."
  exit 0
fi

lines=$(docker logs --since "${hours}h" bifrost 2>&1 | grep -o 'privacy-guard mode=[a-z-]* decision=.*' || true)
text=$(printf '%s\n' "$lines" | python3 -I -c '
import collections, os, re, sys
EN = os.environ.get("KIRA_LANG") == "en"
def tr(de, en):
    return en if EN else de
dec = collections.Counter(); cats = collections.defaultdict(collections.Counter); mode = set(); failed = 0
below = collections.Counter()   # single weak privacy indicators (e.g. a name alone) – not acted on
for line in sys.stdin:
    f = dict(re.findall(r"(\w+)=(\S+)", line))
    if "decision" not in f:
        continue
    mode.add(f.get("mode", "?"))
    d = f["decision"]; dec[d] += 1
    if f.get("failed") == "true":
        failed += 1
    for c in f.get("below", "-").split(","):
        if c and c != "-":
            below[c] += 1
    src = f.get("categories", "-")
    if d == "refuse" and f.get("safety") == "unsafe":
        src = f.get("safety_categories", "-")
    elif d == "local":   # light or medium safety findings are answered locally as well
        src += "," + f.get("safety_categories", "-")
    for c in sorted(set(src.split(","))):
        if c and c != "-":
            cats[d][c] += 1
names = {"external": tr("Nach außen (sauber)", "Sent out (clean)"),
         "local": tr("Lokal beantwortet (Datenschutz, leichte/mittlere Sicherheitsbefunde)",
                     "Answered locally (privacy, light/medium safety findings)"),
         "refuse": tr("Abgelehnt (schwere Sicherheitsbefunde, Bilder/Sprache mit Daten)",
                      "Refused (severe safety findings, images/speech with data)")}
total = sum(dec.values())
if not total:
    print(tr("Keine Anfragen im Zeitraum.", "No requests in this period.")); sys.exit()
out = []
if any(m.startswith("observe") for m in mode):
    out.append(tr("Modus: beobachten – es wurde nichts umgeleitet, nur gezählt, was passiert wäre.",
                  "Mode: observe – nothing was redirected, only counted what would have happened."))
if any(m.startswith("inform") for m in mode):
    out.append(tr("Modus: informieren – schwere Befunde wurden abgelehnt, sonst hat das Modell des Agenten geantwortet "
                  "und die Nutzer bekamen einen Hinweis; die Zahlen zu \"lokal\" zeigen, was im Modus enforce passiert wäre.",
                  "Mode: inform – severe findings were refused, otherwise the agent model answered and the users got a "
                  "notice; the \"local\" counts show what mode enforce would have done."))
if any(m.endswith("-test") for m in mode):
    out.append(tr("Testbetrieb: \"lokal beantwortet\" hat das Modell des Agenten statt eines lokalen Modells.",
                  "Test mode: \"answered locally\" was answered by the agent model instead of a local model."))
for d in ("external", "local", "refuse"):
    detail = ", ".join(f"{c} {n}" for c, n in cats[d].most_common())
    out.append(f"{names[d]}: {dec[d]}" + (f" ({detail})" if detail else ""))
if below:
    out.append(tr("Nur ein Indiz, kein Treffer", "Only one indicator, no hit") + ": " +
               ", ".join(f"{c} {n}" for c, n in below.most_common()))
out.append(tr("Prüfung fehlgeschlagen (lokal beantwortet)", "Check failed (answered locally)") + f": {failed}")
out.append(tr("Gesamt", "Total") + f": {total}")
print("\n".join(out))
')

label="$(tr_ letzte last) $((hours / 24)) $(tr_ Tage days)"; [ "$hours" -lt 48 ] && label="$(tr_ letzte last) $hours $(tr_ Stunden hours)"
title=$(tr_ "Datenschutz- und Sicherheitsprüfung" "privacy and safety check")
echo "KIRA – $title ($label)"
echo "$text"
if [ -n "${SLACK_WEBHOOK_URL:-}" ]; then
  slack ":shield: *KIRA – $title ($label)*
\`\`\`
$text
\`\`\`"
fi
