#!/bin/bash
# Sourced by every plugin script: loads the project profile (.drupal-factory/profile.env at the
# root of the project: --project <path>, else the git repository containing the current directory) and defines factory_runtime.
#
# Everything the plugin keeps in a project lives under .drupal-factory/, never under .claude/:
# Claude Code treats .claude/ as sensitive and refuses agent edits there.
#   .drupal-factory/profile.env   the project profile (committed)
#   .drupal-factory/state/        orchestrator state, run logs, dashboard feed (STATE_DIR, ignored)
#   .drupal-factory/local/        script logs, test PHP config, run marker, dashboard pid (ignored)
FACTORY_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/project-root.sh"  # REPO_ROOT: --project / DRUPAL_FACTORY_PROJECT, else the cwd repository; the plugin itself is refused
FACTORY_DIR_REL=".drupal-factory"
PROFILE_FILE="${DRUPAL_FACTORY_PROFILE:-$REPO_ROOT/$FACTORY_DIR_REL/profile.env}"  # DRUPAL_FACTORY_PROFILE: profile kept elsewhere (tests, scheduled runs)
LEGACY_PROFILE_FILE="$REPO_ROOT/.claude/drupal-factory.env"
if [ ! -f "$PROFILE_FILE" ] && [ -f "$LEGACY_PROFILE_FILE" ]; then
  echo "WARN: using the legacy profile $LEGACY_PROFILE_FILE; move it to $PROFILE_FILE (git mv), agents cannot edit files under .claude/." >&2
  PROFILE_FILE="$LEGACY_PROFILE_FILE"
fi
if [ ! -f "$PROFILE_FILE" ]; then
  echo "ERROR: project profile $PROFILE_FILE not found. Run $FACTORY_ROOT/scripts/init-project.sh (or copy $FACTORY_ROOT/templates/drupal-factory.env there) and edit it." >&2
  exit 2
fi
# Carriage returns are dropped before sourcing: with core.autocrlf=true (common on Windows/WSL),
# git checks the profile out with CRLF line endings, which bash cannot source.
# shellcheck disable=SC1090
. <(tr -d '\r' < "$PROFILE_FILE")

RUNTIME_EXEC="${RUNTIME_EXEC-ddev exec}"
DRUSH_BIN="${DRUSH_BIN:-vendor/bin/drush}"
MAIN_BRANCH="${MAIN_BRANCH:-main}"
INTEGRATION_BRANCH="${INTEGRATION_BRANCH:-main}"
CUSTOM_MODULES_DIR="${CUSTOM_MODULES_DIR:-web/modules/custom}"
CONFIG_SYNC_DIR="${CONFIG_SYNC_DIR:-config/sync}"
RECIPES_DIR="${RECIPES_DIR:-recipes}"
DOCS_DIR="${DOCS_DIR:-docs}"
LOGIN_PATH="${LOGIN_PATH:-/user/login}"
STATE_DIR="${STATE_DIR:-$FACTORY_DIR_REL/state}"
KNOWLEDGE_BASE_DIR="${KNOWLEDGE_BASE_DIR:-$FACTORY_DIR_REL/knowledge}"
JIRA_EPIC_CHILDREN="${JIRA_EPIC_CHILDREN:-parent}"
if [ -z "$RUNTIME_EXEC" ]; then
  RUNTIME_ROOT="$REPO_ROOT"
else
  RUNTIME_ROOT="${RUNTIME_ROOT:-/var/www/html}"
fi
FACTORY_LOCAL_REL="$FACTORY_DIR_REL/local"
FACTORY_LOCAL_DIR="$REPO_ROOT/$FACTORY_LOCAL_REL"
FACTORY_LOG_DIR="$FACTORY_LOCAL_DIR/logs"

factory_runtime() {
  if [ -n "$RUNTIME_EXEC" ]; then
    (cd "$REPO_ROOT" && $RUNTIME_EXEC "$@")
  else
    (cd "$REPO_ROOT" && "$@")
  fi
}
