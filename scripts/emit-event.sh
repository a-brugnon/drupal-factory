#!/bin/bash
#
# Appends one progress event of a run to the dashboard feed (never blocks the work).
# The timestamp is taken here, at write time: never pass one.
#
# Usage: emit-event.sh <run-id> --status queued|planning|awaiting-user|implementing|reviewing|committed|mr|done|blocked|failed|info
#          [--ticket KEY] [--phase "wave 2"] [--agent drupal-developer] [--slices 2/4]
#          [--level warn|error] [--url <mr-url>] [--branch <name>] "one short line"
# Does nothing when DASHBOARD is "off" in the project profile. <run-id> is the ID given to run-log.sh.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"

[ "${DASHBOARD:-on}" = "off" ] && exit 0
export REPO_ROOT FACTORY_ROOT STATE_DIR="${STATE_DIR:-.claude/state/orchestrating-epic-tickets}"
exec python3 -I "$(dirname "${BASH_SOURCE[0]}")/dashboard.py" emit "$@"
