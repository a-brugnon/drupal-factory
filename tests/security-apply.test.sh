#!/bin/bash
# Tests of the security applicator (selection, bypass, impact, ticket payload, freshness, CLI exit codes). No network, no composer update.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 -m unittest discover -s "$HERE" -p 'test_security_apply.py' -v "$@" || exit $?
python3 -m unittest discover -s "$HERE" -p 'test_security_apply_flow.py' -v "$@"
