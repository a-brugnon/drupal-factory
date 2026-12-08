#!/bin/bash
#
# Environment pre-flight for an orchestrated run (Phase 0, before any agent).
#
# A session on native Windows is a STOP (restart Claude Code inside WSL); every
# other check is a warning only, so the script never stops a run on Linux,
# macOS or WSL for a missing optional tool.
#
# Usage: preflight.sh
# Exit: 0 = go (warnings possible), 1 = STOP (relay the STOP lines to the user).
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"

LOGIN_URL="${LOCAL_SITE_URL:-}${LOGIN_PATH}"
STOPS=0

stop() { echo "STOP: $1"; STOPS=$((STOPS + 1)); }
warn() { echo "WARN: $1"; }
ok() { echo "OK: $1"; }

case "$(uname -s)" in
  Darwin) PLATFORM=macos ;;
  MINGW* | MSYS* | CYGWIN*) PLATFORM=windows ;;
  Linux)
    if grep -qi microsoft /proc/version 2>/dev/null; then PLATFORM=wsl; else PLATFORM=linux; fi
    ;;
  *) PLATFORM=other ;;
esac
echo "Platform: $PLATFORM"

if [ "$PLATFORM" = windows ]; then
  stop "the session runs on Windows. Restart Claude Code inside WSL (cd to the repository in WSL, then run claude) before starting the run."
fi

if [ "$PLATFORM" != windows ]; then
  if grep -q '"playwright"' "$REPO_ROOT/.mcp.json" 2>/dev/null; then
    ok "Playwright MCP server declared in .mcp.json"
  else
    warn "no Playwright MCP server in .mcp.json: needed only by the browser-based form review loop."
  fi
  if [ "$(git -C "$REPO_ROOT" rev-parse --git-dir)" != "$(git -C "$REPO_ROOT" rev-parse --git-common-dir)" ]; then
    warn "linked worktree: make sure it has its own Drupal runtime and database."
  fi
  RUNTIME_WORD="${RUNTIME_EXEC%% *}"
  if [ -n "$RUNTIME_WORD" ] && ! command -v "$RUNTIME_WORD" >/dev/null 2>&1; then
    warn "runtime command '$RUNTIME_WORD' (RUNTIME_EXEC) not found on PATH."
  elif factory_runtime "$DRUSH_BIN" status --field=bootstrap 2>/dev/null | grep -q 'Successful'; then
    ok "Drupal runtime answers and bootstraps"
  else
    warn "Drupal runtime not reachable or Drupal not bootstrapped (RUNTIME_EXEC='$RUNTIME_EXEC'): start it before the first wave."
  fi
  if [ -f "$REPO_ROOT/phpunit.xml" ]; then
    ok "phpunit.xml at the repository root"
  else
    warn "no phpunit.xml at the repository root: phpunit-run.sh refuses to run (init-project.sh derives one from core/phpunit.xml.dist)."
  fi
  for BIN in phpunit paratest; do
    if [ -e "$REPO_ROOT/vendor/bin/$BIN" ]; then
      ok "vendor/bin/$BIN"
    else
      if [ "$BIN" = phpunit ]; then
        warn "vendor/bin/phpunit missing: composer require --dev \"drupal/core-dev:<major.minor of drupal/core>.*\" -W, before paratest (core-dev must match the installed core, or the wrong PHPUnit comes in)."
      else
        warn "vendor/bin/paratest missing: composer require --dev brianium/paratest (without -W, so it keeps the installed PHPUnit)."
      fi
    fi
  done
  CORE_V=""; DEV_V=""
  if [ -f "$REPO_ROOT/composer.lock" ] && command -v jq >/dev/null 2>&1; then
    lock_version() { jq -r --arg n "$1" '[(.packages // []), (."packages-dev" // [])] | add | map(select(.name == $n)) | .[0].version // ""' "$REPO_ROOT/composer.lock" | sed 's/^v//'; }
    CORE_V=$(lock_version drupal/core); DEV_V=$(lock_version drupal/core-dev)
  fi
  if [ -n "$CORE_V" ] && [ -z "$DEV_V" ]; then
    warn "drupal/core-dev is not installed: composer require --dev \"drupal/core-dev:$(echo "$CORE_V" | cut -d. -f1,2).*\" -W (Kernel and Functional tests need it)."
  elif [ -n "$CORE_V" ] && [ -n "$DEV_V" ]; then
    if [ "$(echo "$CORE_V" | cut -d. -f1,2)" = "$(echo "$DEV_V" | cut -d. -f1,2)" ]; then
      ok "drupal/core-dev $DEV_V matches drupal/core $CORE_V"
    else
      warn "drupal/core-dev $DEV_V does not match drupal/core $CORE_V: tests may not run (wrong PHPUnit). Align it: composer require --dev \"drupal/core-dev:$(echo "$CORE_V" | cut -d. -f1,2).*\" -W."
    fi
  fi
  for BIN in jq curl python3; do
    command -v "$BIN" >/dev/null 2>&1 || warn "$BIN not found on PATH: the plugin scripts need it."
  done
  if command -v openspec >/dev/null 2>&1; then
    ok "OpenSpec CLI $(openspec --version 2>/dev/null | head -1)"
  else
    warn "OpenSpec CLI not found: npm install -g @fission-ai/openspec."
  fi
  if [ -d "$REPO_ROOT/openspec" ]; then
    ok "openspec/ directory"
  else
    warn "no openspec/ directory: run 'openspec init --tools none .' (never --tools claude: the plugin brings its own skills)."
  fi
  CREDS="${JIRA_CREDENTIALS_FILE:-}"
  if [ -z "${JIRA_BASE_URL:-}" ] || [[ "$JIRA_BASE_URL" == *example.atlassian.net* ]]; then
    warn "JIRA_BASE_URL is not set in the project profile."
  elif [ -z "$CREDS" ] || [ ! -f "$CREDS" ]; then
    warn "Jira credentials file '${CREDS}' not found (JIRA_CREDENTIALS_FILE): create it, chmod 600, with export JIRA_EMAIL=... and export JIRA_API_TOKEN=..."
  else
    JIRA_CODE=$( (. <(tr -d '\r' < "$CREDS"); curl -s -o /dev/null -w '%{http_code}' --max-time 10 -u "${JIRA_EMAIL:-}:${JIRA_API_TOKEN:-}" "${JIRA_BASE_URL%/}/rest/api/3/myself") || true)
    if [ "$JIRA_CODE" = 200 ]; then
      ok "Jira answers and accepts the credentials"
    else
      warn "Jira ${JIRA_BASE_URL} answers '${JIRA_CODE:-none}' with the credentials of $CREDS (401: wrong email or token; 000: unreachable)."
    fi
  fi
  if [ -n "${LOCAL_SITE_URL:-}" ]; then
    HTTP_CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$LOGIN_URL" || true)
    if [ "$HTTP_CODE" = 200 ]; then
      ok "$LOGIN_URL answers 200"
    else
      warn "$LOGIN_URL answers '${HTTP_CODE:-none}': the form review loop needs it."
    fi
  else
    warn "LOCAL_SITE_URL is empty in the project profile."
  fi
fi

echo "INFO: at most ${CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS:-20} concurrent subagents: launch agents in groups of that size."

[ "$STOPS" -eq 0 ] || exit 1
exit 0
