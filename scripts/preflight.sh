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
      warn "vendor/bin/$BIN missing: composer require --dev $([ "$BIN" = phpunit ] && echo drupal/core-dev || echo brianium/paratest)."
    fi
  done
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
