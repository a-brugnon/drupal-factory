# Jira/GitLab API credentials — never expose the token

Any Jira or GitLab API call in this workflow (status transitions, fetching a ticket
description/attachment, opening an MR via push options) needs credentials. For Jira they are
`JIRA_EMAIL` and `JIRA_API_TOKEN`, stored in the file named by `JIRA_CREDENTIALS_FILE` in the
project profile (the base URL is `JIRA_BASE_URL`); a GitLab token, when SSH is not used, lives in
the same kind of file or environment. **Never** put the literal token value in a Bash command
string or in a file written via the Write tool — both are shown in full in the visible tool-call
parameters — and never print it (no `cat` of the credentials file, no `echo "$TOKEN"`, no
`grep` that prints a whole matching line).

## The helper: `jira.sh`

All the Jira calls of the loop go through `<plugin-root>/scripts/jira.sh` (it contains NO
secret: it reads `JIRA_EMAIL`/`JIRA_API_TOKEN` from the file named by `JIRA_CREDENTIALS_FILE` at
runtime and uses them internally; its stdout, the API response, is all that appears in the tool
result). Run it as:

```
bash <plugin-root>/scripts/jira.sh <TICKET> <subcommand> [arg]
```

| Subcommand | What it does | Expected result |
|---|---|---|
| `get` | `GET /rest/api/3/issue/<TICKET>?fields=summary,status,description,issuelinks,assignee,parent,issuetype` (fetch description, links, parent) | issue JSON |
| `children` | the epic's children, found as `JIRA_EPIC_CHILDREN` says: `parent` (JQL `parent = <TICKET>`) or `link:<type>` (issues linked from the epic by that link type) | one `KEY<TAB>STATUS<TAB>SUMMARY` line per child |
| `transitions` | `GET /rest/api/3/issue/<TICKET>/transitions` — find that specific issue's own transition id (`JIRA_STATUS_IN_PROGRESS`, `JIRA_STATUS_CODE_REVIEW`); never assume it is the same id as a previous ticket's, check per issue | transitions JSON |
| `to <status>` | walks the workflow in `JIRA_STATUS_ORDER` one transition at a time until the named status is reached; use it instead of `transitions`+`go` when the target is several transitions away | `<TICKET> -> <status>` |
| `go <id>` | `POST /rest/api/3/issue/<TICKET>/transitions` with that transition id | HTTP 204 |
| `assign` | `PUT /rest/api/3/issue/<TICKET>/assignee` with the `accountId` from `/rest/api/3/myself` | HTTP 204 |
| `sprint` | resolves the CURRENT active sprint of the project's scrum board (`JIRA_PROJECT_KEY`) on every call (`GET /rest/agile/1.0/board?projectKeyOrId=<JIRA_PROJECT_KEY>&type=scrum`, then `GET /rest/agile/1.0/board/<id>/sprint?state=active`, then `POST /rest/agile/1.0/sprint/<sprintId>/issue` with `{"issues":["<TICKET>"]}`); never reuse a remembered sprint id. Refuses with exit 3 unless there is exactly one active sprint: relay that error to the user rather than picking one | `<TICKET> -> sprint <id> "<name>" (HTTP 204, expected 204)` |

Exit codes: 0 ok, 2 usage (unknown subcommand, missing argument, status not in `JIRA_STATUS_ORDER`),
3 refused (`sprint`), 4 Jira answered an error (HTTP 4xx/5xx; the message is on stderr) or no
transition leads to the status, 5 credentials missing, 6 Jira unreachable. A non-zero exit is never
a success: relay the stderr line instead of reading an empty stdout as "nothing found".

`jira.sh` is a permanent plugin script: do not delete it.

For GitLab, or any Jira call `jira.sh` does not cover, use the safe pattern below.

## The safe pattern for any other call

A script (created with Write, containing NO literal secret) that sources the credentials from the
credentials file at runtime and uses them internally. Use generic variable names and only
structurally safe extraction:

```
#!/bin/bash
set -euo pipefail
set -a
. "$CREDENTIALS_FILE"
set +a
curl -s -H "PRIVATE-TOKEN: ${SERVICE_TOKEN}" "$1"
```

`CREDENTIALS_FILE` is the path from the profile (for Jira, `JIRA_CREDENTIALS_FILE`); `SERVICE_TOKEN` stands
for the variable name that file defines (for Jira basic auth: `curl -s -u "${JIRA_EMAIL}:${JIRA_API_TOKEN}"`).

Never locate or inspect a variable with a command whose output includes the matching line:
`grep -n '^export SOME_TOKEN' file` is NOT safe — `grep -n` prints the *entire matching line*, value
included, so the literal secret lands in the visible tool output. Use something that structurally
cannot echo the value instead, e.g. `grep -c '^SOME_TOKEN='` (a bare count, no line content) or
`awk -F= '/^SOME_TOKEN=/{print NR}'` (prints only the line number, never the field after `=`). Run
the script with `bash /path/to/script.sh <args>` — the script's own stdout (the API response) is what
appears in the tool result, never the credentials. Delete the script file when done with it, same as
any other temp artifact of this workflow.

## Reading a ticket description as text: `jira-adf-to-text.py`

`jira.sh <TICKET> get` returns the description in Atlassian Document Format. To get it as plain text
(for `tickets/<id>.md`), pipe it through the helper:

```
bash <plugin-root>/scripts/jira.sh <TICKET> get | python3 <plugin-root>/scripts/jira-adf-to-text.py
```
