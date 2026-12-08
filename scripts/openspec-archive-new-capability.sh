#!/bin/bash
# Usage: openspec-archive-new-capability.sh <change-name> <capability> <purpose-file>
# Close-out step for a change whose delta spec only ADDS a brand-new capability: creates
# openspec/specs/<capability>/spec.md (Purpose from <purpose-file>, then the delta's requirements),
# moves the change to openspec/changes/archive/<today>-<change-name> with git mv, validates the specs.
# Refuses when the capability already exists or the delta holds anything but ADDED requirements:
# merge those by hand (MODIFIED/REMOVED/RENAMED must edit the existing main spec).
set -euo pipefail
. "$(dirname "${BASH_SOURCE[0]}")/lib/profile.sh"
[ "$#" -eq 3 ] || { echo "usage: $0 <change-name> <capability> <purpose-file>" >&2; exit 2; }
CHANGE="$1"; CAP="$2"; PURPOSE_FILE="$3"
PURPOSE_FILE="$(cd "$(dirname "$PURPOSE_FILE")" && pwd)/$(basename "$PURPOSE_FILE")"
cd "$REPO_ROOT"
C="openspec/changes/$CHANGE"
M="openspec/specs/$CAP"
DELTA="$C/specs/$CAP/spec.md"
[ -f "$DELTA" ] || { echo "ERROR: delta spec $DELTA not found" >&2; exit 3; }
[ -f "$PURPOSE_FILE" ] || { echo "ERROR: purpose file $PURPOSE_FILE not found" >&2; exit 3; }
[ ! -e "$M/spec.md" ] || { echo "ERROR: $M/spec.md already exists; merge the delta by hand" >&2; exit 3; }
if grep -qE '^## (MODIFIED|REMOVED|RENAMED) Requirements' "$DELTA"; then
  echo "ERROR: delta holds MODIFIED/REMOVED/RENAMED requirements; merge by hand" >&2; exit 3
fi
# Every check runs before the first write, so a refusal leaves nothing half done.
DEST="openspec/changes/archive/$(date +%F)-$CHANGE"
[ ! -e "$DEST" ] || { echo "ERROR: $DEST already exists" >&2; exit 3; }
if [ -z "$(git ls-files -- "$C")" ] || [ -n "$(git status --porcelain -- "$C")" ]; then
  echo "ERROR: $C must be committed and clean before the archive (git mv moves committed files only)" >&2; exit 3
fi
mkdir -p "$M" "$(dirname "$DEST")"
{
  echo "## Purpose"
  echo
  cat "$PURPOSE_FILE"
  echo
  echo "## Requirements"
  sed '1{/^## ADDED Requirements/d}' "$DELTA"
} > "$M/spec.md"
if ! git mv "$C" "$DEST"; then
  rm -rf "$M"
  echo "ERROR: git mv $C $DEST failed; the new main spec was removed again" >&2; exit 3
fi
openspec validate --specs 2>&1 | tail -3
