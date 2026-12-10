#!/bin/bash
# Usage: jira.sh <TICKET> <subcommand> [arg]
#   get | raw | transitions | children | assign | sprint | go <transition-id> | to <status-name>
#   create <payload.json> | link <payload.json> | unlink <link-id>   (for these three, <TICKET> is ignored)
#   comment <text-file> (plain text added as a comment) | block (transition named JIRA_STATUS_BLOCKED, default "Blocked", whatever the workflow order)
# children: the epic's children, one "KEY<TAB>STATUS<TAB>SUMMARY" line each, found as JIRA_EPIC_CHILDREN
#   of the project profile says ("parent", or "link:<link type name>").
# Exit: 0 ok, 2 usage, 3 refused (sprint: not exactly one active sprint or no scrum board),
#       4 Jira answered an error (HTTP >= 400, message on stderr) or no transition leads to the status,
#       5 credentials missing, 6 Jira unreachable.
# No secret inside: JIRA_EMAIL and JIRA_API_TOKEN are read at runtime from the file named by JIRA_CREDENTIALS_FILE (project profile).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"

usage() {
  echo "usage: $0 <TICKET> get|raw|transitions|children|assign|sprint|go <id>|to <status>|create <file>|link <file>|unlink <id>|comment <file>|block" >&2
  exit 2
}
[ "$#" -ge 2 ] || usage
T="$1"; CMD="$2"; ARG="${3:-}"
case "$CMD" in
  get|raw|transitions|children|assign|sprint|block) ;;
  go|to|unlink) [ -n "$ARG" ] || usage ;;
  create|link|comment) [ -f "$ARG" ] || { echo "ERROR: payload file '$ARG' not found" >&2; exit 2; } ;;
  *) echo "ERROR: unknown subcommand '$CMD'" >&2; usage ;;
esac
command -v jq >/dev/null || { echo "ERROR: jq is required" >&2; exit 2; }

if [ -z "${JIRA_CREDENTIALS_FILE:-}" ] || [ ! -f "$JIRA_CREDENTIALS_FILE" ]; then
  echo "ERROR: Jira credentials file '${JIRA_CREDENTIALS_FILE:-}' not found. Create it (chmod 600, outside the repository) with: export JIRA_EMAIL=... and export JIRA_API_TOKEN=..." >&2
  exit 5
fi
# shellcheck disable=SC1090
. <(tr -d '\r' < "$JIRA_CREDENTIALS_FILE")
for V in JIRA_EMAIL JIRA_API_TOKEN JIRA_BASE_URL; do
  [ -n "${!V:-}" ] || { echo "ERROR: $V is not set (credentials file $JIRA_CREDENTIALS_FILE and project profile)." >&2; exit 5; }
done
JIRA_BASE_URL="${JIRA_BASE_URL%/}"

# call METHOD PATH [curl args...]: sets BODY and CODE; exits 6 when Jira is unreachable and 4 on
# an HTTP error, with the message on stderr. Never call it inside $(...): the globals would be lost.
BODY=""
CODE=""
call() {
  local method="$1" path="$2" out rc=0
  shift 2
  out=$(curl -sS -u "${JIRA_EMAIL}:${JIRA_API_TOKEN}" -H 'Content-Type: application/json' \
    -H 'Accept: application/json' -X "$method" "$@" -w '\n%{http_code}' "$JIRA_BASE_URL$path" 2>/dev/null) || rc=$?
  if [ "$rc" -ne 0 ]; then
    echo "ERROR: Jira unreachable at $JIRA_BASE_URL (curl exit $rc)" >&2
    exit 6
  fi
  CODE="${out##*$'\n'}"
  BODY="${out%$'\n'*}"
  [ "$BODY" = "$CODE" ] && BODY=""
  if ! [ "$CODE" -lt 400 ] 2>/dev/null; then
    echo "ERROR: Jira answered HTTP $CODE to $method $path: $(printf '%s' "$BODY" | head -c 500)" >&2
    exit 4
  fi
}

case "$CMD" in
  raw)
    call GET "/rest/api/3/issue/$T"
    printf '%s\n' "$BODY" ;;
  get)
    call GET "/rest/api/3/issue/$T?fields=summary,status,description,issuelinks,assignee,parent,issuetype"
    printf '%s\n' "$BODY" ;;
  transitions)
    call GET "/rest/api/3/issue/$T/transitions"
    printf '%s\n' "$BODY" ;;
  children)
    case "$JIRA_EPIC_CHILDREN" in
      parent)
        JQL=$(jq -rn --arg v "parent = $T ORDER BY key" '$v|@uri')
        call GET "/rest/api/3/search/jql?jql=$JQL&fields=summary,status&maxResults=100"
        printf '%s' "$BODY" | jq -r '.issues[] | [.key, .fields.status.name, .fields.summary] | @tsv' ;;
      link:?*)
        call GET "/rest/api/3/issue/$T?fields=issuelinks"
        printf '%s' "$BODY" | jq -r --arg type "${JIRA_EPIC_CHILDREN#link:}" \
          '.fields.issuelinks[] | select(.type.name == $type and .outwardIssue != null) | .outwardIssue
           | [.key, .fields.status.name, .fields.summary] | @tsv' ;;
      *)
        echo "ERROR: JIRA_EPIC_CHILDREN must be \"parent\" or \"link:<link type name>\", not '$JIRA_EPIC_CHILDREN'" >&2
        exit 2 ;;
    esac ;;
  assign)
    call GET "/rest/api/3/myself"
    ME=$(printf '%s' "$BODY" | jq -r '.accountId // empty')
    [ -n "$ME" ] || { echo "ERROR: no accountId in /rest/api/3/myself" >&2; exit 4; }
    call PUT "/rest/api/3/issue/$T/assignee" -d "{\"accountId\":\"$ME\"}"
    echo "$CODE" ;;
  sprint)
    # Always resolve the CURRENT active sprint of the scrum board (never cache an id): refuse if 0 or >1.
    call GET "/rest/agile/1.0/board?projectKeyOrId=$JIRA_PROJECT_KEY&type=scrum"
    B=$(printf '%s' "$BODY" | jq -r '.values[0].id // empty')
    [ -n "$B" ] || { echo "ERROR: no scrum board for project $JIRA_PROJECT_KEY" >&2; exit 3; }
    call GET "/rest/agile/1.0/board/$B/sprint?state=active"
    N=$(printf '%s' "$BODY" | jq '[.values[] | select(.state == "active")] | length')
    if [ "$N" != "1" ]; then echo "ERROR: expected exactly 1 active sprint on board $B, found $N" >&2; exit 3; fi
    SID=$(printf '%s' "$BODY" | jq -r '[.values[] | select(.state == "active")][0].id')
    SNAME=$(printf '%s' "$BODY" | jq -r '[.values[] | select(.state == "active")][0].name')
    call POST "/rest/agile/1.0/sprint/$SID/issue" -d "{\"issues\":[\"$T\"]}"
    echo "$T -> sprint $SID \"$SNAME\" (HTTP $CODE, expected 204)" ;;
  to)
    # Walks the workflow of JIRA_STATUS_ORDER one transition at a time until <status-name> is reached.
    ORDER="$JIRA_STATUS_ORDER"
    if ! printf '%s' "$ORDER" | tr '|' '\n' | grep -qxF "$ARG"; then
      echo "ERROR: '$ARG' is not a status of JIRA_STATUS_ORDER ($ORDER)" >&2
      exit 2
    fi
    STEPS=$(printf '%s' "$ORDER" | tr '|' '\n' | wc -l)
    for _ in $(seq 0 "$STEPS"); do
      call GET "/rest/api/3/issue/$T?fields=status"
      CUR=$(printf '%s' "$BODY" | jq -r '.fields.status.name')
      [ "$CUR" = "$ARG" ] && { echo "$T -> $CUR"; exit 0; }
      call GET "/rest/api/3/issue/$T/transitions"
      TID=$(printf '%s' "$BODY" | python3 -I -c "
import json,sys
order,target,cur=sys.argv[1].split('|'),sys.argv[2],sys.argv[3]
ts=json.load(sys.stdin).get('transitions',[])
direct=[t for t in ts if t['to']['name']==target]
if direct: print(direct[0]['id']); sys.exit()
ahead=[t for t in ts if t['to']['name'] in order and cur in order and order.index(cur)<order.index(t['to']['name'])<=order.index(target)]
ahead.sort(key=lambda t:-order.index(t['to']['name']))
print(ahead[0]['id'] if ahead else '')" "$ORDER" "$ARG" "$CUR")
      [ -n "$TID" ] || { echo "ERROR: no transition from '$CUR' towards '$ARG'" >&2; exit 4; }
      call POST "/rest/api/3/issue/$T/transitions" -d "{\"transition\":{\"id\":\"$TID\"}}"
    done
    echo "ERROR: '$ARG' not reached" >&2; exit 4 ;;
  go)
    call POST "/rest/api/3/issue/$T/transitions" -d "{\"transition\":{\"id\":\"$ARG\"}}"
    echo "$CODE" ;;
  create)
    call POST "/rest/api/3/issue" -d @"$ARG"
    printf '%s\n' "$BODY" ;;
  comment)
    PAYLOAD=$(jq -Rs '{body:{type:"doc",version:1,content:[{type:"paragraph",content:[{type:"text",text:.}]}]}}' "$ARG")
    call POST "/rest/api/3/issue/$T/comment" -d "$PAYLOAD"
    echo "$CODE" ;;
  block)
    call GET "/rest/api/3/issue/$T/transitions"
    TID=$(printf '%s' "$BODY" | jq -r --arg n "${JIRA_STATUS_BLOCKED:-Blocked}" '[.transitions[] | select((.to.name | ascii_downcase) == ($n | ascii_downcase))][0].id // empty')
    [ -n "$TID" ] || { echo "ERROR: no transition to '${JIRA_STATUS_BLOCKED:-Blocked}' from the current status of $T" >&2; exit 4; }
    call POST "/rest/api/3/issue/$T/transitions" -d "{\"transition\":{\"id\":\"$TID\"}}"
    echo "$CODE" ;;
  link)
    call POST "/rest/api/3/issueLink" -d @"$ARG"
    echo "$CODE" ;;
  unlink)
    call DELETE "/rest/api/3/issueLink/$ARG"
    echo "$CODE" ;;
esac
