#!/bin/bash
#
# Test scope of one wave verification, computed from the wave's diff instead of a fixed
# "full directories every 4-5 waves" schedule.
#
# Usage: wave-test-scope.sh <base-commit> [<head>]
#   <base-commit>: the epic branch tip before the wave's first write commit.
#
# Prints two blocks:
#   FULL-DIR  one test directory per module whose wiring the wave changed
#             (.module, .install, *.services.yml, *.info.yml, a hook/event
#             subscriber/service provider class, a test base class,
#             core.extension.yml): run the whole directory, wiring reaches
#             every test of the module.
#   CLASSES   the test classes the wave added or touched, outside the FULL-DIR
#             modules: run them in one --filter call per directory.
# The verifier still adds, by judgement, the classes whose subject changed in
# a way this script cannot see (a service another module's test consumes).
# A wiring change (hook, service, subscriber) is the kind of regression a
# full-directory run catches and a classes-only run misses: this script flags it.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"
cd "$REPO_ROOT" || exit 1

BASE="${1:?usage: wave-test-scope.sh <base-commit> [<head>]}"
HEAD="${2:-HEAD}"
CUSTOM="$CUSTOM_MODULES_DIR"
CORE_EXTENSION="$CONFIG_SYNC_DIR/core.extension.yml"

for REF in "$BASE" "$HEAD"; do
  git rev-parse --verify --quiet "$REF^{commit}" >/dev/null || { echo "ERROR: '$REF' is not a commit of this repository" >&2; exit 2; }
done
FILES=$(git diff --name-only "$BASE" "$HEAD") || exit 2

declare -A FULL=()
add_full() {
  for T in Kernel Unit; do
    [ -d "$CUSTOM/$1/tests/src/$T" ] && FULL["$CUSTOM/$1/tests/src/$T"]=1
  done
}

while IFS= read -r F; do
  [ -z "$F" ] && continue
  case "$F" in
    "$CORE_EXTENSION")
      for M in $(git diff "$BASE" "$HEAD" -- "$F" | grep -E "^[+-]  ${CUSTOM_MODULE_PREFIX}" | sed -E 's/^[+-]  ([a-z_]+):.*/\1/' | sort -u); do
        add_full "$M"
      done
      ;;
    "$CUSTOM"/*)
      M=$(echo "${F#"$CUSTOM"/}" | cut -d/ -f1)
      case "$F" in
        *.module|*.install|*.services.yml|*.info.yml|*/src/Hook/*|*/src/EventSubscriber/*|*ServiceProvider.php|*TestBase.php)
          add_full "$M" ;;
      esac
      ;;
  esac
done <<< "$FILES"

echo "FULL-DIR"
for D in "${!FULL[@]}"; do echo "  $D"; done | sort

echo "CLASSES"
while IFS= read -r F; do
  case "$F" in
    "$CUSTOM"/*/tests/src/*Test.php)
      [ -f "$F" ] || continue
      D=$(dirname "$F")
      SKIP=0
      for FD in "${!FULL[@]}"; do
        case "$D" in "$FD"|"$FD"/*) SKIP=1 ;; esac
      done
      [ "$SKIP" -eq 0 ] && echo "  $F"
      ;;
  esac
done <<< "$FILES" | sort -u
