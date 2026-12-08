#!/bin/bash
#
# Initializes drupal-factory in the project of the current directory. Idempotent: never overwrites
# an existing file, only creates what is missing.
#
# Creates: .claude/drupal-factory.env (profile template), the docs/ skeleton (module and endpoint
# registers and templates, adr/), and the .gitignore entries for the local state and logs.
#
# Usage: init-project.sh
set -euo pipefail

FACTORY_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "ERROR: run it inside the project's git repository." >&2; exit 2; }
cd "$REPO_ROOT"

created=0
skipped=0
copy_if_missing() {
  local src="$1" dst="$2"
  if [ -e "$dst" ]; then
    echo "skip   $dst (exists)"
    skipped=$((skipped + 1))
  else
    mkdir -p "$(dirname "$dst")"
    cp "$src" "$dst"
    echo "create $dst"
    created=$((created + 1))
  fi
}

copy_if_missing "$FACTORY_ROOT/templates/drupal-factory.env" ".claude/drupal-factory.env"

for f in modules/README.md modules/_template.md endpoints/README.md endpoints/_template.md endpoints/_template.openapi.yaml; do
  copy_if_missing "$FACTORY_ROOT/templates/docs/$f" "docs/$f"
done
mkdir -p docs/adr docs/good-practices

touch .gitignore
for entry in ".claude/state/" ".claude/drupal-factory/"; do
  if ! grep -qxF "$entry" .gitignore; then
    printf '%s\n' "$entry" >> .gitignore
    echo "add    $entry to .gitignore"
    created=$((created + 1))
  fi
done

echo "Done: $created created, $skipped already present."
echo "Next: edit .claude/drupal-factory.env, create the Jira credentials file named by JIRA_CREDENTIALS_FILE (chmod 600), paste $FACTORY_ROOT/templates/CLAUDE.snippet.md into CLAUDE.md, then run check-docs.sh."
