#!/bin/bash
#
# Whole custom-module suite, one paratest call per module test directory
# (Kernel, then Unit), with a one-line verdict per directory and the full
# per-directory logs left by phpunit-run.sh.
#
# Usage: phpunit-all-custom.sh [<module>...]
#        phpunit-all-custom.sh --changed[=<ref>]
#
# Without arguments, every custom module that has tests, submodules included.
# --changed runs only the modules impacted by the files changed since the
# merge base with <ref> (default: origin/<INTEGRATION_BRANCH>, the MR target), committed or
# not, untracked files included: the modules owning those files, every module
# depending on them (info.yml dependencies, transitively), and every module
# whose tests enable one of them. A changed file outside the custom modules directory
# that can affect tests (config, composer, patches, phpunit.xml...) maps to no
# module: it is listed, and only a full run covers it. Markdown, the docs directory,
# openspec/, .claude/ and .drupal-factory/ files are ignored.
#
# Used twice per batch: as the baseline during Phase 1, while
# planning agents leave the database and CPUs idle, so reds that pre-date the
# batch are known before the first wave; and as the final pass after the last
# wave, run alongside the code reviews.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"
cd "$REPO_ROOT" || exit 1
RUN="$FACTORY_ROOT/scripts/phpunit-run.sh"
CUSTOM="$CUSTOM_MODULES_DIR"

# "<module> <dir>" for every custom module; test-only modules under tests/
# are not modules of their own here.
module_dirs() {
  find "$CUSTOM" -name '*.info.yml' -not -path '*/tests/*' \
    | sed -E 's#^(.*)/([^/]+)\.info\.yml$#\2 \1#' | sort
}

# "<dependency> <dependent>" for every custom-module dependency.
dependency_edges() {
  local name dir
  while read -r name dir; do
    awk -v me="$name" '
      /^dependencies:/ { in_deps = 1; next }
      in_deps && /^[^ \t-]/ { in_deps = 0 }
      in_deps && /^[ \t]*-/ {
        dep = $0
        sub(/^[ \t]*-[ \t]*/, "", dep)
        sub(/[ \t(].*$/, "", dep)
        sub(/^.*:/, "", dep)
        gsub(/["\047]/, "", dep)
        if (dep != "") print dep, me
      }
    ' "$dir/$name.info.yml"
  done < <(module_dirs)
}

changed_modules() {
  local ref="$1" base name dir
  base=$(git merge-base HEAD "$ref") || { echo "phpunit-all-custom.sh: unknown ref '$ref'" >&2; exit 2; }
  local all_dirs
  all_dirs=$(module_dirs)

  # Each changed file goes to the module with the longest matching directory,
  # so a submodule wins over its parent; "-" marks a file outside any module.
  local mapping impacted outside
  mapping=$({ git diff --no-renames --name-only "$base"; git ls-files --others --exclude-standard -- "$CUSTOM"; } | sort -u \
    | awk -v dirs="$all_dirs" '
      BEGIN {
        n = split(dirs, lines, "\n")
        for (i = 1; i <= n; i++) { split(lines[i], f, " "); name[i] = f[1]; dir[i] = f[2] "/" }
      }
      NF {
        best = "-"; best_len = 0
        for (i = 1; i <= n; i++) {
          if (index($0, dir[i]) == 1 && length(dir[i]) > best_len) { best = name[i]; best_len = length(dir[i]) }
        }
        print best, $0
      }')
  impacted=$(echo "$mapping" | awk '$1 != "-" { print $1 }' | sort -u)
  outside=$(echo "$mapping" | awk '$1 == "-" { print $2 }' | grep -vE "(\.md\$|^(${DOCS_DIR}|openspec|\.claude|\.drupal-factory)/)")

  if [ -n "$outside" ]; then
    echo "Changed files outside custom modules (covered only by a full run): $(echo "$outside" | wc -l)" >&2
    echo "$outside" | head -20 | sed 's/^/  /' >&2
  fi

  local edges queue seen=" " current dependent test_dir
  edges=$(dependency_edges)
  queue="$impacted"
  while [ -n "$queue" ]; do
    current=$(echo "$queue" | head -1)
    queue=$(echo "$queue" | tail -n +2)
    case "$seen" in *" $current "*) continue ;; esac
    seen="$seen$current "
    for dependent in $(echo "$edges" | awk -v d="$current" '$1 == d { print $2 }'); do
      queue=$(printf '%s\n%s' "$queue" "$dependent" | sed '/^$/d')
    done
  done

  # A test may enable a module its own module does not depend on.
  for current in $seen; do
    while read -r name dir; do
      test_dir="$dir/tests"
      [ -d "$test_dir" ] || continue
      case "$seen" in *" $name "*) continue ;; esac
      grep -rqF "'$current'" "$test_dir" --include='*.php' && seen="$seen$name "
    done <<<"$all_dirs"
  done

  echo $seen
}

if [ "${1:-}" = "--changed" ] || [[ "${1:-}" == --changed=* ]]; then
  REF="origin/$INTEGRATION_BRANCH"
  [[ "$1" == --changed=* ]] && REF="${1#--changed=}"
  MODULES=$(changed_modules "$REF")
  if [ -z "$MODULES" ]; then
    echo "No custom module impacted by the changes since $REF."
    exit 0
  fi
  echo "Impacted modules: $MODULES"
elif [ "$#" -gt 0 ]; then
  MODULES="$*"
else
  MODULES=$(module_dirs | awk '{ print $1 }')
fi

ALL_DIRS=$(module_dirs)
FAILED=0
for M in $MODULES; do
  MODULE_DIR=$(echo "$ALL_DIRS" | awk -v m="$M" '$1 == m { print $2 }')
  [ -n "$MODULE_DIR" ] || { echo "SKIP $M (no such custom module)"; continue; }
  for T in Kernel Unit; do
    D="$MODULE_DIR/tests/src/$T"
    [ -d "$D" ] || continue
    OUT=$(bash "$RUN" --parallel "$D" 2>&1)
    STATUS=$?
    SUMMARY=$(echo "$OUT" | grep -E '^(OK|Tests:)' | tail -1)
    LOG=$(echo "$OUT" | grep -oE 'full log: .*' | tail -1)
    if [ "$STATUS" -eq 0 ]; then
      echo "PASS $M/$T  $SUMMARY"
    else
      FAILED=1
      echo "FAIL $M/$T  $SUMMARY  ($LOG)"
    fi
  done
done

exit $FAILED
