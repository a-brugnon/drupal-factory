#!/bin/bash
# Tests of the security auditor (triage, verdict grid, cache signature, static report). No network, no composer.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 -m unittest discover -s "$HERE" -p 'test_security_audit.py' -v "$@" || exit $?
python3 -m unittest discover -s "$HERE" -p 'test_english_only.py' -v "$@"
