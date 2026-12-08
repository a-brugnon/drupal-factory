#!/bin/bash
# Usage: tasks-tick-audit.sh <openspec-change-dir>...
# Lists the unticked tasks of each change's tasks.md that are not owned by User, with their line number.
# A task is User-owned when it carries the owner tag "(User)" or sits in a table row with a "User"
# owner cell; the word "user" elsewhere in a task ("user-facing", "user role") does not count.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"
[ "$#" -ge 1 ] || { echo "usage: $0 <change-dir>..." >&2; exit 2; }
for d in "$@"; do
  f="$d/tasks.md"
  [ -f "$f" ] || { echo "ERROR: $f not found" >&2; exit 3; }
  tr -d '\r' < "$f" | grep -nE '^\s*(- \[ \]|\|.*\[ \])' | grep -vE '\(User\)|\|\s*`?User`?\s*\|' | sed "s|^|$f:|" || true
done
