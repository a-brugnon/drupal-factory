#!/bin/bash
# Usage: tasks-tick-audit.sh <openspec-change-dir>...
# Lists the unticked tasks of each change's tasks.md that are not owned by User, with their line number.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"
[ "$#" -ge 1 ] || { echo "usage: $0 <change-dir>..." >&2; exit 2; }
for d in "$@"; do
  f="$d/tasks.md"
  [ -f "$f" ] || { echo "ERROR: $f not found" >&2; exit 3; }
  grep -nE '^\s*(- \[ \]|\|.*\[ \])' "$f" | grep -viE 'user' | sed "s|^|$f:|" || true
done
