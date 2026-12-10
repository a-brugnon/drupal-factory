#!/bin/bash
#
# Security auditor of the Composer dependencies (read only). One line per "update action", a verdict per action.
#
# Usage: security-audit.sh run   [--no-dry-run] [--no-llm] [--refresh|--refresh-llm]   collect (composer audit on the production branch and the
#                                                            current branch), triage, report.json + report.html
#                                                            --refresh: ignore the verdict cache and llm/ files, recompute and requeue
#                                                            everything (old state archived in history/refresh-<date>/);
#                                                            --refresh-llm: invalidate only the targeted analyses (archived)
#        security-audit.sh merge [--no-llm]                  same, from the saved snapshot (no composer audit again):
#                                                            use it after the targeted analyses wrote their files
#        security-audit.sh grid                              validate the verdict grid
#        security-audit.sh path                              print the directory of the report
# Needs no interaction (cron friendly). Exit code: 0 nothing at or above SECURITY_FAIL_ON (default "demain");
# 10 something at or above, nothing "maintenant"; 20 at least one "maintenant"; 2 bad setup; 3 the audit failed
# (composer, network). Never writes in the repository: only under STATE_DIR/security-audit/.
# The profile is optional (the auditor works with detected defaults): .drupal-factory/profile.env or DRUPAL_FACTORY_PROFILE.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export FACTORY_ROOT="$(cd "$HERE/.." && pwd)"
export REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"

PROFILE_FILE="${DRUPAL_FACTORY_PROFILE:-$REPO_ROOT/.drupal-factory/profile.env}"
HAVE_PROFILE=0
if [ -f "$PROFILE_FILE" ]; then
  HAVE_PROFILE=1
  # shellcheck disable=SC1090
  . "$HERE/lib/profile.sh"
else
  echo "NOTE: no project profile ($PROFILE_FILE): defaults and detection are used (see templates/drupal-factory.env)." >&2
  STATE_DIR="${STATE_DIR:-.drupal-factory/state}"
fi
export STATE_DIR PROD_BRANCH="${PROD_BRANCH:-}" PROJECT_NAME="${PROJECT_NAME:-}" CUSTOM_MODULES_DIR="${CUSTOM_MODULES_DIR:-web/modules/custom}" \
  CONFIG_SYNC_DIR="${CONFIG_SYNC_DIR:-config/sync}"
export SECURITY_EPIC="${SECURITY_EPIC:-}" SECURITY_IGNORE_PACKAGES="${SECURITY_IGNORE_PACKAGES:-}" SECURITY_WATCH_PACKAGES="${SECURITY_WATCH_PACKAGES:-}" \
  SECURITY_KNOWN_EXPLOITED="${SECURITY_KNOWN_EXPLOITED:-}" SECURITY_TRUSTED_ROLES="${SECURITY_TRUSTED_ROLES:-}" SECURITY_FAIL_ON="${SECURITY_FAIL_ON:-}" SECURITY_GRID_FILE="${SECURITY_GRID_FILE:-}" \
  SECURITY_CUSTOM_PATHS="${SECURITY_CUSTOM_PATHS:-}" SECURITY_DEPLOY_PATHS="${SECURITY_DEPLOY_PATHS:-}" SECURITY_PATCHES_DIR="${SECURITY_PATCHES_DIR:-}" SECURITY_CI_PATHS="${SECURITY_CI_PATHS:-}" SECURITY_UNBLOCK_DEPTH="${SECURITY_UNBLOCK_DEPTH:-}" \
  SECURITY_CACHE_TTL_DAYS="${SECURITY_CACHE_TTL_DAYS:-}"

emit() { # emit <status> <message> [extra args]: real-time event, unless DASHBOARD="off" (works without a profile too)
  [ "${DASHBOARD:-on}" != "off" ] || return 0
  local status="$1" msg="$2"; shift 2
  if [ "$HAVE_PROFILE" = 1 ]; then
    bash "$HERE/emit-event.sh" security-audit --status "$status" --agent module-security-audit "$@" "$msg" >/dev/null 2>&1 || true
  else
    python3 -I "$HERE/dashboard.py" emit security-audit --status "$status" --agent module-security-audit "$@" "$msg" >/dev/null 2>&1 || true
  fi
}

case "${1:-}" in
  run|merge)
    mode="$1"; shift
    args=()
    case " $* " in *" --refresh "*|*" --refresh-llm "*)
      [ "$mode" = merge ] && { echo "ERROR: --refresh/--refresh-llm only with 'run' (merge would archive the files of the analyses it must read)." >&2; exit 2; } ;;
    esac
    [ "$mode" = merge ] && args+=(--reuse-snapshot)
    emit implementing "Audit de sécurité : collecte et tri ($mode)"
    out="$(python3 -I "$HERE/security_audit.py" run "${args[@]}" "$@")"; rc=$?
    printf '%s\n' "$out"
    summary="$(printf '%s\n' "$out" | sed -n '1p')"
    case "$rc" in
      0)  emit done "$summary" ;;
      10) emit done "$summary (au moins une action à demain ou plus)" --level warn ;;
      20) emit done "$summary (au moins une action MAINTENANT)" --level error ;;
      *)  emit failed "Audit de sécurité en échec (code $rc)" --level error ;;
    esac
    exit "$rc" ;;
  grid)
    exec python3 -I "$HERE/security_audit.py" check-grid ;;
  path)
    case "$STATE_DIR" in /*) echo "$STATE_DIR/security-audit" ;; *) echo "$REPO_ROOT/$STATE_DIR/security-audit" ;; esac ;;
  *)
    sed -n '3,18p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
