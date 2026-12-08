#!/bin/bash
#
# Run log of the orchestrators: one journal per ticket (or per epic batch), captured by the
# plugin hooks while the run is active.
#
# Usage: run-log.sh start <ID> | end <ID> | status
#   start  opens the run (resumes it when it is already the active one)
#   end    closes it and writes <STATE_DIR>/runs/<ID>/SUMMARY.md
# Exit: 0 ok, 2 usage/profile error, 3 refused (another run active, no such active run, nothing captured).
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"

STATE_DIR="${STATE_DIR:-.claude/state/orchestrating-epic-tickets}"
export REPO_ROOT STATE_DIR FACTORY_ROOT
exec python3 -I "$(dirname "${BASH_SOURCE[0]}")/run-log.py" "$@"
