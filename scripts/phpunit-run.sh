#!/bin/bash
#
# Token-lean PHPUnit runner for the implementation subagent.
#
# Drupal's own bootstrap (schema install, config sync, DIC dump) prints
# hundreds of lines that carry no diagnostic value once a test run has
# started. This wrapper keeps the raw output on disk in full and prints only
# what an agent needs to act: the final summary on success, or the failure
# blocks (trimmed to frames inside custom code) on failure.
#
# Usage: phpunit-run.sh [--parallel] [--deprecations] [--fixture-cache|--no-fixture-cache] [phpunit args...]
# --deprecations keeps Drupal's deprecation bridge (and its DebugClassLoader)
# on, as in CI; it is off by default for speed (see below).
# --filter requires a test file path ending in .php (or an existing directory)
# as an argument, one class per call: --filter <ClassOrMethod> <path/to/Test.php>
# Without it phpunit loads the whole tree and fatals on a broken contrib test,
# so this wrapper exits 2 before starting PHPUnit.
# Example: phpunit-run.sh --filter testFoo web/modules/custom/foo/tests/src/Kernel/FooTest.php
# Example: phpunit-run.sh --parallel --testsuite kernel web/modules/custom/foo/tests/src/Kernel
#
# --parallel runs via paratest instead of plain phpunit. Only worth it across
# multiple test files (a testsuite or a directory) - a single scoped file (the
# agent's normal usage) gets no benefit from it. Drupal's Kernel/Functional
# base classes already give each test method its own randomly-prefixed DB
# schema, so concurrent workers against the same SIMPLETEST_DB don't collide.
#
# Unlike phpunit, paratest only accepts a single "path" argument - it errors
# "Too many arguments, expected arguments \"path\"" if you list several test
# files. To run several specific tests in parallel, point at their common
# parent directory and narrow to those classes with --filter instead:
#   phpunit-run.sh --parallel --filter 'ClassA::\|ClassB::' web/modules/custom/foo/tests/src/Kernel
# The `|` in that regex MUST be escaped as `\|`. A runtime prefix such as
# `ddev exec` runs the command through a shell inside the container, so an
# unescaped `|` is parsed as a real shell pipe there ("ClassB::: command not
# found") instead of reaching phpunit as part of the filter regex. This bites
# a plain (non-parallel) multi-class --filter too, not just --parallel.
#
# --parallel always adds paratest's --functional (one worker per test method
# instead of per class), so a class with many methods no longer pins one
# worker.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"

RUNNER=phpunit
WITH_DEPRECATIONS=0
FIXTURE_CACHE=auto
while [ "$#" -gt 0 ]; do
  case "$1" in
    --parallel) RUNNER=paratest ;;
    --deprecations) WITH_DEPRECATIONS=1 ;;
    --fixture-cache) FIXTURE_CACHE=1 ;;
    --no-fixture-cache) FIXTURE_CACHE=0 ;;
    *) break ;;
  esac
  shift
done

HAS_FILTER=0
HAS_PATH=0
HAS_FUNCTIONAL=0
for ARG in "$@"; do
  case "$ARG" in
    --filter|--filter=*) HAS_FILTER=1 ;;
    --functional) HAS_FUNCTIONAL=1 ;;
    *.php) HAS_PATH=1 ;;
    *) [ -d "$ARG" ] && HAS_PATH=1 ;;
  esac
done
if [ "$HAS_FILTER" -eq 1 ] && [ "$HAS_PATH" -eq 0 ]; then
  echo "phpunit-run.sh: --filter needs a test file path ending in .php (or a directory) as an argument, one class per call: --filter <ClassOrMethod> <path/to/Test.php>" >&2
  exit 2
fi
if [ "$RUNNER" = paratest ] && [ "$HAS_FUNCTIONAL" -eq 0 ]; then
  set -- --functional "$@"
fi

if [ ! -f "$REPO_ROOT/phpunit.xml" ]; then
  echo "phpunit-run.sh: no phpunit.xml at the repository root. Run init-project.sh (it derives one from core/phpunit.xml.dist) or create it." >&2
  exit 2
fi
if [ "$RUNNER" = paratest ] && [ ! -e "$REPO_ROOT/vendor/bin/paratest" ]; then
  echo "phpunit-run.sh: --parallel needs brianium/paratest (composer require --dev brianium/paratest)." >&2
  exit 2
fi

mkdir -p "$FACTORY_LOG_DIR"
LOG_DIR="$FACTORY_LOG_DIR"
RAW_LOG="$LOG_DIR/phpunit-$$.log"

# The project-root phpunit.xml is the one the CI test job runs (strict
# failOnRisky/failOnWarning flags included), so a local pass means the same
# thing as a CI pass. A caller-supplied -c/--configuration later in "$@"
# still wins, since PHPUnit honors the last one given.
set -- -c phpunit.xml "$@"

# Kernel/Functional tests need a DB connection and refuse to run without
# SIMPLETEST_DB (and SIMPLETEST_BASE_URL for Functional tests) - default to
# the profile's SIMPLETEST_DB_DEFAULT / SIMPLETEST_BASE_URL_DEFAULT: a dedicated
# test database service of the runtime, never the site's own database; an
# already-exported value (e.g. a real CI runner) wins.
: "${SIMPLETEST_DB:=${SIMPLETEST_DB_DEFAULT:-mysql://test:test@testdb/test}}"
: "${SIMPLETEST_BASE_URL:=${SIMPLETEST_BASE_URL_DEFAULT:-http://web}}"

# Opcache flags scoped to this one CLI invocation via `-d` - they never touch
# the runtime's web server PHP config (which serves the actual site), so
# they carry no risk of stale bytecode while browsing the site in dev.
OPCACHE_FLAGS="-d opcache.enable_cli=1 -d opcache.validate_timestamps=1"

# Those -d flags reach neither paratest workers nor the separate process
# PHPUnit starts for every Kernel/Functional test, and each of those starts
# with an empty opcache. php-test.d/opcache-file-cache.ini adds a shared on-disk
# opcache file cache to every test process through PHP_INI_SCAN_DIR (the leading
# ":" keeps the image's own conf.d). The plugin directory is not mounted inside
# the runtime, so the .ini is copied into the project and both paths are the
# runtime-side ones.
mkdir -p "$LOG_DIR/opcache"
INI_PROJECT_DIR="$FACTORY_LOCAL_DIR/php-test.d"
mkdir -p "$INI_PROJECT_DIR"
cp "$FACTORY_ROOT/scripts/php-test.d/opcache-file-cache.ini" "$INI_PROJECT_DIR/opcache-file-cache.ini"
INI_SCAN_DIR=":$RUNTIME_ROOT/$FACTORY_LOCAL_REL/php-test.d"
OPCACHE_DIR_ENV="DRUPAL_FACTORY_OPCACHE_DIR=$RUNTIME_ROOT/$FACTORY_LOCAL_REL/logs/opcache"

# Drupal's deprecation bridge enables Symfony's DebugClassLoader, which
# inspects every loaded class for signature deprecations: about a quarter of
# a Kernel test's time. Off by default; --deprecations turns it back on, and
# an already-exported value wins. CI never goes through this wrapper, so it
# keeps the full deprecation reporting. The variable is passed only when set:
# an empty value would also disable the bridge.
DEPRECATIONS_ENV=""
if [ -n "${SYMFONY_DEPRECATIONS_HELPER:-}" ]; then
  DEPRECATIONS_ENV="SYMFONY_DEPRECATIONS_HELPER=$SYMFONY_DEPRECATIONS_HELPER"
elif [ "$WITH_DEPRECATIONS" -eq 0 ]; then
  DEPRECATIONS_ENV="SYMFONY_DEPRECATIONS_HELPER=disabled"
fi

# Optional Kernel test fixture cache: when the project's test bases honour an
# environment variable (named by FIXTURE_CACHE_ENV_VAR in the profile; empty
# disables the feature), it points to a directory where the compiled container
# and per-class fixtures are recorded once and restored in the following
# methods. On by default with --parallel; --fixture-cache turns it on for a
# plain run, --no-fixture-cache (or NO_FIXTURE_CACHE=1) is the opt-out. The
# directory is unique to this run and removed at the end, failed run included,
# so a recording never outlives the code that produced it. CI never goes
# through this wrapper.
FIXTURE_ENV=""
FIXTURE_DIR=""
if [ -z "${FIXTURE_CACHE_ENV_VAR:-}" ]; then
  FIXTURE_CACHE=0
elif [ "$FIXTURE_CACHE" = auto ]; then
  if [ "$RUNNER" = paratest ] && [ -z "${NO_FIXTURE_CACHE:-}" ]; then FIXTURE_CACHE=1; else FIXTURE_CACHE=0; fi
fi
if [ "$FIXTURE_CACHE" -eq 1 ]; then
  FIXTURE_DIR="$LOG_DIR/fixtures-$$"
  mkdir "$FIXTURE_DIR"
  trap 'rm -rf "$FIXTURE_DIR"' EXIT
  FIXTURE_ENV="$FIXTURE_CACHE_ENV_VAR=$RUNTIME_ROOT/$FACTORY_LOCAL_REL/logs/fixtures-$$"
fi

factory_runtime env SIMPLETEST_DB="$SIMPLETEST_DB" SIMPLETEST_BASE_URL="$SIMPLETEST_BASE_URL" \
  PHP_INI_SCAN_DIR="$INI_SCAN_DIR" "$OPCACHE_DIR_ENV" $DEPRECATIONS_ENV $FIXTURE_ENV \
  php $OPCACHE_FLAGS "vendor/bin/$RUNNER" "$@" >"$RAW_LOG" 2>&1
STATUS=$?
[ -n "$FIXTURE_DIR" ] && rm -rf "$FIXTURE_DIR"

# Drop routine bootstrap chatter that appears regardless of pass/fail.
FILTERED=$(grep -Ev \
  -e '^(Installing|Rebuilding|Updating|Preparing) ' \
  -e '^(PHP Deprecated|Deprecated):' \
  -e '^Testing ' \
  "$RAW_LOG")

if [ "$STATUS" -eq 0 ]; then
  echo "$FILTERED" | grep -E '^(OK|Tests:|Assertions:|Time:|PHPUnit)'
  echo "PASS - full log: $RAW_LOG"
else
  # Keep each numbered *failure* block in full (message + frames inside
  # custom code). A numbered *deprecation-trigger* block looks the same
  # ("N) ...") but its header is a file:line (starts with "/"), never a
  # Class::method - drop those entirely (their own summary line, "N tests
  # triggered M deprecations:", is kept). Also drop trace frames inside
  # vendor/ or web/core/ (never actionable) from whatever's left.
  echo "$FILTERED" | awk '
    /^[0-9]+\) \// { inblock=0; next }
    /^[0-9]+\)/ { inblock=1; print; next }
    /^$/ { inblock=0 }
    inblock { print; next }
    /triggered [0-9]+ deprecation/ { print }
    /^(FAILURES!|ERRORS!|Tests:|Assertions:|Time:)/ { print }
  ' | grep -Ev '^#[0-9]+ .*/(vendor|web/core)/'
  # No test result at all (missing file, bad option, fatal error before the first test): show
  # the end of the raw log, which holds the cause.
  if ! grep -qE '^(Tests:|OK \(|FAILURES!|ERRORS!)' "$RAW_LOG"; then
    sed -e 's/\x1b\[[0-9;]*m//g' "$RAW_LOG" | grep -v '^\s*$' | tail -n 15
  fi
  echo "FAIL ($STATUS) - full log: $RAW_LOG"
fi

exit $STATUS
