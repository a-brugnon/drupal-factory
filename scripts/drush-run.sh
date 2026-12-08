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
#
# Commands that wipe or rewrite the project's database (site:install, sql:drop, sql:create,
# sql:sync, sql:cli, sql:query and their aliases) are refused (exit 3): an option such as --uri does
# not protect the site, since an unmapped --uri falls back to sites/default. Only the user may run
# them, or allow one call with DRUPAL_FACTORY_ALLOW_DESTRUCTIVE=1.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"

DRUSH_CMD=""
for arg in "$@"; do
  case "$arg" in -*) ;; *) DRUSH_CMD="$arg"; break ;; esac
done
case "$DRUSH_CMD" in
  site:install | site-install | si | sql:drop | sql-drop | sql:create | sql-create | sql:sync | sql-sync | \
  sql:cli | sql-cli | sqlc | sql:query | sql-query | sqlq)
    if [ "${DRUPAL_FACTORY_ALLOW_DESTRUCTIVE:-}" != 1 ]; then
      echo "REFUSED: 'drush $DRUSH_CMD' can wipe or rewrite the project's database (an unmapped --uri falls back to sites/default). Trial in a Kernel test instead, or ask the user." >&2
      exit 3
    fi
    ;;
esac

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
  [ -n "$FILTERED" ] && echo "$FILTERED"
  if [ "$STATUS" -ne 0 ]; then
    # Drush prints console errors as an "In <File>.php line <N>:" header followed by an indented
    # message block, which the patterns above do not catch: show the end of the log, where it is.
    echo "--- end of the raw log:"
    sed -e 's/\x1b\[[0-9;]*m//g' "$RAW_LOG" | grep -v '^\s*$' | grep -Ev '^#[0-9]+ .*/(vendor|web/core)/|^#[0-9]+ \{main\}' \
      | sed -e 's/^ \{2,\}/  /' | tail -n 15
  fi
  echo "STATUS=$STATUS - full log: $RAW_LOG"
fi

exit $STATUS
