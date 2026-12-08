#!/bin/bash
# Sourced by every plugin script: loads the project profile (.claude/drupal-factory.env at the
# root of the git repository containing the current directory) and defines factory_runtime.
FACTORY_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
PROFILE_FILE="$REPO_ROOT/.claude/drupal-factory.env"
if [ ! -f "$PROFILE_FILE" ]; then
  echo "ERROR: project profile $PROFILE_FILE not found. Copy $FACTORY_ROOT/templates/drupal-factory.env there and edit it." >&2
  exit 2
fi
# shellcheck disable=SC1090
. "$PROFILE_FILE"

RUNTIME_EXEC="${RUNTIME_EXEC-ddev exec}"
DRUSH_BIN="${DRUSH_BIN:-vendor/bin/drush}"
INTEGRATION_BRANCH="${INTEGRATION_BRANCH:-main}"
CUSTOM_MODULES_DIR="${CUSTOM_MODULES_DIR:-web/modules/custom}"
CONFIG_SYNC_DIR="${CONFIG_SYNC_DIR:-config/sync}"
RECIPES_DIR="${RECIPES_DIR:-recipes}"
DOCS_DIR="${DOCS_DIR:-docs}"
LOGIN_PATH="${LOGIN_PATH:-/user/login}"
if [ -z "$RUNTIME_EXEC" ]; then
  RUNTIME_ROOT="$REPO_ROOT"
else
  RUNTIME_ROOT="${RUNTIME_ROOT:-/var/www/html}"
fi
FACTORY_LOG_DIR="$REPO_ROOT/.claude/drupal-factory/.logs"

factory_runtime() {
  if [ -n "$RUNTIME_EXEC" ]; then
    (cd "$REPO_ROOT" && $RUNTIME_EXEC "$@")
  else
    (cd "$REPO_ROOT" && "$@")
  fi
}
