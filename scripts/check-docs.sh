#!/bin/bash
#
# Mechanical documentation check of a project's docs/ tree against the drupal-factory conventions
# (see examples/README.md). Reads the project profile; changes nothing.
#
# Usage: check-docs.sh [--strict] [--only modules|endpoints|links]
# Exit: 0 = no error, 1 = at least one error (with --strict, warnings count as errors), 2 = usage/profile error.
set -uo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"

export REPO_ROOT CUSTOM_MODULES_DIR DOCS_DIR DOCS_MODULES_DIR DOCS_ENDPOINTS_DIR
exec python3 -I "$(dirname "${BASH_SOURCE[0]}")/check-docs.py" "$@"
