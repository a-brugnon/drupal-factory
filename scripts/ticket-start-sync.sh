#!/bin/bash
#
# Ticket-start sync: bring the local Drupal up to date with the freshly checked-out
# ticket branch (composer install, updb, custom-module locale import, cim, recipes),
# then refuse to continue if the config sync directory is dirty afterwards.
#
# A skipped sync shows up later as unexplained `config:export` drift (config files
# marked deleted or modified). Run this right after creating the branch, before the
# propose step.
#
# Usage: ticket-start-sync.sh
# It prints each step before running it and never forces anything else.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"
SCRIPTS="$FACTORY_ROOT/scripts"
RECIPE_APPLY_BIN="${RECIPE_APPLY_BIN:-vendor/bin/dr}"

step() { echo "==> $*"; }

if [ "$(git -C "$REPO_ROOT" rev-parse --git-dir)" != "$(git -C "$REPO_ROOT" rev-parse --git-common-dir)" ]; then
  echo "WARN: linked worktree: make sure it has its own Drupal runtime and database, otherwise the sync hits the main checkout's database."
fi

step "composer install"
factory_runtime composer install --no-interaction >/dev/null || { echo "STOP: composer install failed"; exit 1; }

step "drush updb -y"
bash "$SCRIPTS/drush-run.sh" updb -y || exit 1

step "custom-module translations (locale:import)"
for po in "$REPO_ROOT/$CUSTOM_MODULES_DIR"/*/translations/*.po; do
  [ -e "$po" ] || continue
  lang=$(basename "$po" .po)
  rel=${po#"$REPO_ROOT"/}
  bash "$SCRIPTS/drush-run.sh" locale:import "$lang" "$RUNTIME_ROOT/$rel" --type=custom --override=all || exit 1
done

step "drush cim -y (overwrites local config with the branch's $CONFIG_SYNC_DIR; after the locale import, which wipes the language.en overrides)"
bash "$SCRIPTS/drush-run.sh" cim -y || exit 1

if [ -d "$REPO_ROOT/$RECIPES_DIR" ]; then
  step "$RECIPES_DIR/ (after cim; re-applying a Recipe is a no-op)"
  for recipe in "$REPO_ROOT/$RECIPES_DIR"/*/; do
    [ -e "$recipe/recipe.yml" ] || continue
    RECIPE_OUT=$(factory_runtime "$RECIPE_APPLY_BIN" recipe:apply "$RUNTIME_ROOT/$RECIPES_DIR/$(basename "$recipe")" 2>&1)
    RECIPE_STATUS=$?
    if [ "$RECIPE_STATUS" -ne 0 ]; then
      echo "$RECIPE_OUT" | tail -40
      echo "STOP: recipe $(basename "$recipe") failed (exit $RECIPE_STATUS)"
      exit 1
    fi
  done
fi

step "drush cr"
bash "$SCRIPTS/drush-run.sh" cr || exit 1

step "database must match $CONFIG_SYNC_DIR"
DRIFT=$(factory_runtime "$DRUSH_BIN" config:status --format=list 2>/dev/null | tr -d '\r')
if [ -n "$DRIFT" ]; then
  echo "STOP: database and $CONFIG_SYNC_DIR differ after the sync:"
  echo "$DRIFT" | head -20
  exit 1
fi

step "$CONFIG_SYNC_DIR must be clean"
DIRTY=$(git -C "$REPO_ROOT" status --porcelain "$CONFIG_SYNC_DIR")
if [ -n "$DIRTY" ]; then
  echo "STOP: $CONFIG_SYNC_DIR is dirty after the sync - do not start the ticket until this is understood:"
  echo "$DIRTY" | head -20
  exit 1
fi
echo "OK - local Drupal in sync with the branch, $CONFIG_SYNC_DIR clean."
