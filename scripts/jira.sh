#!/bin/bash
# Usage: jira.sh <TICKET> get|raw|transitions|assign|sprint|go <transition-id>|to <status-name>|create <payload.json>|link <payload.json>|unlink <link-id> (create, link, unlink: <TICKET> is ignored)
# No secret inside: JIRA_EMAIL and JIRA_API_TOKEN are read at runtime from the file named by JIRA_CREDENTIALS_FILE (project profile).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"
[ "$#" -ge 2 ] || { echo "usage: $0 <TICKET> get|raw|transitions|assign|sprint|go|to|create|link|unlink [arg]" >&2; exit 2; }
if [ -z "${JIRA_CREDENTIALS_FILE:-}" ] || [ ! -f "$JIRA_CREDENTIALS_FILE" ]; then
  echo "ERROR: Jira credentials file '${JIRA_CREDENTIALS_FILE:-}' not found. Create it (chmod 600, outside the repository) with: export JIRA_EMAIL=... and export JIRA_API_TOKEN=..." >&2
  exit 5
fi
# shellcheck disable=SC1090
. "$JIRA_CREDENTIALS_FILE"
for V in JIRA_EMAIL JIRA_API_TOKEN JIRA_BASE_URL; do
  [ -n "${!V:-}" ] || { echo "ERROR: $V is not set (credentials file $JIRA_CREDENTIALS_FILE and project profile)." >&2; exit 5; }
done
T="$1"
J() { curl -s -u "${JIRA_EMAIL}:${JIRA_API_TOKEN}" -H 'Content-Type: application/json' "$@"; }
case "$2" in
 raw) J "$JIRA_BASE_URL/rest/api/3/issue/$T" ;;
 link) J -X POST -d @"$3" -w "%{http_code}\n" "$JIRA_BASE_URL/rest/api/3/issueLink" ;;
 unlink) J -X DELETE -w "%{http_code}\n" "$JIRA_BASE_URL/rest/api/3/issueLink/$3" ;;
 create) J -X POST -d @"$3" "$JIRA_BASE_URL/rest/api/3/issue" ;;
 get) J "$JIRA_BASE_URL/rest/api/3/issue/$T?fields=summary,status,description,issuelinks,assignee" ;;
 transitions) J "$JIRA_BASE_URL/rest/api/3/issue/$T/transitions" ;;
 assign) ME=$(J "$JIRA_BASE_URL/rest/api/3/myself" | grep -o '"accountId":"[^"]*"' | head -1 | cut -d'"' -f4)
  J -X PUT -d "{\"accountId\":\"$ME\"}" -w "%{http_code}\n" "$JIRA_BASE_URL/rest/api/3/issue/$T/assignee" ;;
 sprint)
  # Always resolve the CURRENT active sprint of the scrum board (never cache an id): refuse if 0 or >1.
  B=$(J "$JIRA_BASE_URL/rest/agile/1.0/board?projectKeyOrId=$JIRA_PROJECT_KEY&type=scrum" | grep -o '"id":[0-9]*,"self"' | head -1 | grep -o '[0-9]*')
  S=$(J "$JIRA_BASE_URL/rest/agile/1.0/board/$B/sprint?state=active")
  N=$(printf '%s' "$S" | grep -o '"state":"active"' | wc -l)
  if [ "$N" != "1" ]; then echo "ERROR: expected exactly 1 active sprint on board $B, found $N" >&2; exit 3; fi
  SID=$(printf '%s' "$S" | grep -o '"id":[0-9]*' | head -1 | grep -o '[0-9]*')
  SNAME=$(printf '%s' "$S" | grep -o '"name":"[^"]*"' | head -1)
  CODE=$(J -X POST -d "{\"issues\":[\"$T\"]}" -o /dev/null -w "%{http_code}" "$JIRA_BASE_URL/rest/agile/1.0/sprint/$SID/issue")
  echo "$T -> sprint $SID $SNAME (HTTP $CODE, expected 204)" ;;
 to)
  # Walks the workflow of JIRA_STATUS_ORDER one transition at a time until <status-name> is reached.
  ORDER="$JIRA_STATUS_ORDER"
  STEPS=$(printf '%s' "$ORDER" | tr '|' '\n' | wc -l)
  for _ in $(seq 1 "$STEPS"); do
   CUR=$(J "$JIRA_BASE_URL/rest/api/3/issue/$T?fields=status" | python3 -I -c "import json,sys;print(json.load(sys.stdin)['fields']['status']['name'])")
   [ "$CUR" = "$3" ] && { echo "$T -> $CUR"; exit 0; }
   TID=$(J "$JIRA_BASE_URL/rest/api/3/issue/$T/transitions" | python3 -I -c "
import json,sys
order,target,cur=sys.argv[1].split('|'),sys.argv[2],sys.argv[3]
ts=json.load(sys.stdin)['transitions']
direct=[t for t in ts if t['to']['name']==target]
if direct: print(direct[0]['id']); sys.exit()
ahead=[t for t in ts if t['to']['name'] in order and cur in order and order.index(t['to']['name'])>order.index(cur) and order.index(t['to']['name'])<=order.index(target)]
ahead.sort(key=lambda t:-order.index(t['to']['name']))
print(ahead[0]['id'] if ahead else '')" "$ORDER" "$3" "$CUR")
   [ -z "$TID" ] && { echo "ERROR: no transition from '$CUR' towards '$3'" >&2; exit 4; }
   J -X POST -d "{\"transition\":{\"id\":\"$TID\"}}" "$JIRA_BASE_URL/rest/api/3/issue/$T/transitions" >/dev/null
  done
  echo "ERROR: '$3' not reached" >&2; exit 4 ;;
 go) J -X POST -d "{\"transition\":{\"id\":\"$3\"}}" "$JIRA_BASE_URL/rest/api/3/issue/$T/transitions" ;;
esac
