#!/bin/bash
#
# Initializes drupal-factory in the project of the current directory. Idempotent: never overwrites
# an existing file, only creates what is missing.
#
# Creates: .drupal-factory/profile.env (profile template; a legacy .claude/drupal-factory.env is
# moved there), the docs/ skeleton (module and endpoint registers and templates, adr/), the
# .gitignore entries for the local state and logs, the .drupal-factory/.gitattributes rule that keeps
# the profile in LF line endings, a root phpunit.xml derived from Drupal core's phpunit.xml.dist, and
# the openspec/ directory (`openspec init --tools none`: the plugin brings its own skills, so OpenSpec
# must not add its agent skills and commands under .claude/).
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

PROFILE=".drupal-factory/profile.env"
LEGACY=".claude/drupal-factory.env"
if [ ! -e "$PROFILE" ] && [ -e "$LEGACY" ]; then
  mkdir -p .drupal-factory
  if git ls-files --error-unmatch "$LEGACY" >/dev/null 2>&1; then git mv "$LEGACY" "$PROFILE"; else mv "$LEGACY" "$PROFILE"; fi
  sed -i.bak -e 's#\.claude/state/orchestrating-epic-tickets#.drupal-factory/state#' -e 's#\.claude/knowledge#.drupal-factory/knowledge#' "$PROFILE" && rm -f "$PROFILE.bak"
  # Profiles written before JIRA_EPIC_CHILDREN existed found epic children by "Contain" links: keep that.
  if ! grep -q '^JIRA_EPIC_CHILDREN=' "$PROFILE"; then
    printf '\n# Added by init-project.sh when moving the profile: epic children were found by "Contain" links.\nJIRA_EPIC_CHILDREN="link:Contain"\n' >> "$PROFILE"
  fi
  echo "move   $LEGACY -> $PROFILE (agents cannot edit files under .claude/)"
  created=$((created + 1))
fi
copy_if_missing "$FACTORY_ROOT/templates/drupal-factory.env" "$PROFILE"

for f in modules/README.md modules/_template.md endpoints/README.md endpoints/_template.md endpoints/_template.openapi.yaml; do
  copy_if_missing "$FACTORY_ROOT/templates/docs/$f" "docs/$f"
done
mkdir -p docs/adr docs/good-practices

add_line() {
  local file="$1" line="$2"
  touch "$file"
  if ! tr -d '\r' < "$file" | grep -qxF "$line"; then
    [ -s "$file" ] && [ -n "$(tail -c 1 "$file")" ] && printf '\n' >> "$file"
    printf '%s\n' "$line" >> "$file"
    echo "add    $line to $file"
    created=$((created + 1))
  fi
}
add_line .gitignore ".drupal-factory/state/"
add_line .gitignore ".drupal-factory/local/"
# The profile is sourced by bash: with core.autocrlf=true, git would check it out with CRLF. The rule
# lives in .drupal-factory/.gitattributes: Drupal's composer scaffold rewrites the root one.
add_line .drupal-factory/.gitattributes "profile.env text eol=lf"

# phpunit-run.sh runs `phpunit -c phpunit.xml` from the repository root (the file the CI test job
# should use too). Derive it from core's phpunit.xml.dist, with paths made relative to the root.
if [ ! -e phpunit.xml ]; then
  CORE_DIST=""
  for docroot in web docroot html public .; do
    if [ -f "$docroot/core/phpunit.xml.dist" ]; then CORE_DIST="$docroot/core/phpunit.xml.dist"; break; fi
  done
  if [ -n "$CORE_DIST" ]; then
    CORE_DIR="$(dirname "$CORE_DIST")"
    sed -e "s#bootstrap=\"tests/bootstrap.php\"#bootstrap=\"$CORE_DIR/tests/bootstrap.php\"#" \
        -e "s#<directory>\./#<directory>./$CORE_DIR/#g" \
        -e "s#<file>\./#<file>./$CORE_DIR/#g" \
        "$CORE_DIST" > phpunit.xml
    echo "create phpunit.xml (from $CORE_DIST)"
    created=$((created + 1))
  else
    echo "WARN   no core/phpunit.xml.dist found: create phpunit.xml at the repository root yourself (phpunit-run.sh needs it)."
  fi
else
  echo "skip   phpunit.xml (exists)"
  skipped=$((skipped + 1))
fi

if [ -d openspec ]; then
  echo "skip   openspec/ (exists)"
  skipped=$((skipped + 1))
elif command -v openspec >/dev/null 2>&1; then
  if openspec init --tools none --no-animation . >/dev/null 2>&1 && [ -d openspec ]; then
    echo "create openspec/ (openspec init --tools none)"
    created=$((created + 1))
  else
    echo "WARN   openspec init failed: run 'openspec init --tools none .' yourself."
  fi
else
  echo "WARN   OpenSpec CLI not found: install it (npm install -g @fission-ai/openspec), then run 'openspec init --tools none .'."
fi

echo "Done: $created created, $skipped already present."
echo "Next: edit $PROFILE, create the Jira credentials file named by JIRA_CREDENTIALS_FILE (chmod 600), paste $FACTORY_ROOT/templates/CLAUDE.snippet.md into CLAUDE.md, then run preflight.sh and check-docs.sh."
