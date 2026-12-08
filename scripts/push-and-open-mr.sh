#!/bin/bash
# Usage: push-and-open-mr.sh <branch> <target-branch> <title> <description-file>
# Close-out step: pushes <branch> and opens the merge request in the same push (GitLab push options).
# The description is read from a file. GitLab push options reject new lines, so the description is sent as one line; paste the full file into the merge request afterwards.
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"
[ "$#" -eq 4 ] || { echo "usage: $0 <branch> <target-branch> <title> <description-file>" >&2; exit 2; }
BRANCH="$1"; TARGET="$2"; TITLE="$3"; DESC_FILE="$4"
[ -f "$DESC_FILE" ] || { echo "ERROR: description file $DESC_FILE not found" >&2; exit 3; }
DESC_FILE="$(cd "$(dirname "$DESC_FILE")" && pwd)/$(basename "$DESC_FILE")"
cd "$REPO_ROOT"
git push -u origin "$BRANCH" \
  -o merge_request.create \
  -o "merge_request.target=$TARGET" \
  -o "merge_request.title=$TITLE" \
  -o "merge_request.description=$(tr '\n' ' ' < "$DESC_FILE")" 2>&1
echo "Description sent on one line; full text to paste into the merge request: $DESC_FILE"
