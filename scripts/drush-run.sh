#!/bin/bash
#
# Token-lean Drush runner for the implementation subagent.
#
# Drush's [notice]/[success] bootstrap chatter is verbose by design and rarely
# actionable. This wrapper keeps the raw output on disk in full and prints
# only [error]/[warning] lines, exception headers, and stack frames inside
# custom code - or a one-line OK when there's nothing to report.
#
# Usage: drush-run.sh <drush subcommand + args...>
# Example: drush-run.sh cr
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"

mkdir -p "$FACTORY_LOG_DIR"
RAW_LOG="$FACTORY_LOG_DIR/drush-$$.log"

factory_runtime "$DRUSH_BIN" "$@" >"$RAW_LOG" 2>&1
STATUS=$?

CUSTOM_CODE_RE="(${CUSTOM_MODULES_DIR}|${CUSTOM_MODULES_DIR/modules/themes})"
FILTERED=$(grep -E \
  -e '^\s*\[(error|warning)\]' \
  -e '^(In |PHP Fatal error|Uncaught|Exception|Error):' \
  -e 'Exception|Error\)' \
  -e "#[0-9]+ .*/${CUSTOM_CODE_RE}/" \
  "$RAW_LOG")

if [ "$STATUS" -eq 0 ] && [ -z "$FILTERED" ]; then
  echo "OK - no errors/warnings. Full log: $RAW_LOG"
else
  echo "$FILTERED"
  echo "STATUS=$STATUS - full log: $RAW_LOG"
fi

exit $STATUS
