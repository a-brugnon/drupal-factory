#!/bin/bash
# Sourced by profile.sh and security-audit.sh: resolves REPO_ROOT (the audited PROJECT) reliably.
#   - DRUPAL_FACTORY_PROJECT (set by the `--project <path>` option of the security scripts) wins over the current directory;
#   - otherwise the git repository containing the current directory;
#   - the plugin repository itself is refused: launched from the plugin directory, the scripts would read the plugin's own
#     composer.lock instead of the project's (a misleading result), so they stop with a clear message.
_DF_PLUGIN_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
if [ -n "${DRUPAL_FACTORY_PROJECT:-}" ]; then
  if [ ! -d "$DRUPAL_FACTORY_PROJECT" ]; then
    echo "ERROR: --project $DRUPAL_FACTORY_PROJECT is not a directory." >&2
    exit 2
  fi
  REPO_ROOT="$(cd "$DRUPAL_FACTORY_PROJECT" && { git rev-parse --show-toplevel 2>/dev/null || pwd -P; })"
else
  REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd -P)"
fi
if [ "$(cd "$REPO_ROOT" && pwd -P)" = "$_DF_PLUGIN_ROOT" ]; then
  echo "ERROR: the project root resolves to the drupal-factory plugin itself ($_DF_PLUGIN_ROOT): run from the project root (cd <project>) or pass --project <path>." >&2
  exit 2
fi
unset _DF_PLUGIN_ROOT
