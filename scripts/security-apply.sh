#!/bin/bash
#
# Applicator of the security updates recommended by the auditor (/drupal-factory:module-security-audit).
# Mechanical steps only; the judgement calls (questions, ticket wording) live in commands/module-security-apply.md.
#
# Usage: security-apply.sh [--project <path>] <command> ...   (run from the project root, or pass --project; the plugin directory is refused)
#        security-apply.sh check   [--levels a,b] [--force <pkg>]... [--all] [--approve <pkg>]... [--non-interactive] [--report-usage]
#        security-apply.sh ticket  <pkg> [--dry-run]                create the Jira ticket (parent = SECURITY_EPIC, set at creation);
#                                                                   --dry-run prints a fake key (DRYRUN-n) and remembers it for `apply --dry-run`
#        security-apply.sh apply   <pkg> [--ticket KEY] [--dry-run] [--no-branch] [--base <ref>] [--full-tests] [--allow-test-timeout]
#                                                                   --ticket is optional with --dry-run (the last fake ticket of the package is reused)
#        security-apply.sh blocked <pkg> --ticket KEY --reason TEXT  follow-up for an action that cannot be applied
#        security-apply.sh report                                    the test report of the run (STATE_DIR/runs/<run>/test-report.md)
#        security-apply.sh push   <KEY> [--dry-run]                  the ONE final push of the batch (opens the MR); never with --dry-run
#        security-apply.sh path                                      print the working directory of the applicator
# --dry-run: no Jira call, no push, no MR: the ticket and the merge request that would be created are written under
#   <path>/dry-run/<package>/. Git, composer and the tests still run for real (on the branch the script creates).
# Exit: 0 ok, 2 usage/setup, 3 refused, 4 report stale, 5 no report, 6 SECURITY_EPIC missing, 7 action failed (rolled back),
#   130/143 interrupted by SIGINT/SIGTERM during `apply` (rolled back: composer files, vendor, trial branch and test directories).
# Environment (profile or shell): SECURITY_APPLY_LEVELS (now,tomorrow; the former French identifiers are accepted), SECURITY_EPIC,
#   SECURITY_ISSUE_TYPE (Task), SECURITY_TICKET_LABELS (security), SECURITY_SMOKE_PATHS, COMMIT_MESSAGE_FORMAT ("[{key}] {type}:{message}"),
#   JIRA_STATUS_BLOCKED (Blocked), APPLY_COMPOSER_FLAGS (extra flags of composer, e.g. "--ignore-platform-reqs --no-scripts --no-install" when
#   the local PHP differs), APPLY_SKIP_DRUSH=1, APPLY_SKIP_PHPUNIT=1, APPLY_SKIP_SMOKE=1 (each skipped step is reported "not run", never "ok"),
#   APPLY_RUN_ID, LOCAL_SITE_URL (smoke test; else the runtime URL, `ddev describe -j`),
#   PHPUNIT SCOPE: by default ONLY the custom modules that use the package (direct usage in their code, or a .info.yml dependency on the
#   package's Drupal module); none -> phpunit is NOT run ("not run: no custom code uses the package"). The whole custom suite only on request:
#   --full-tests or APPLY_PHPUNIT_CMD (replaces the command). APPLY_PHPUNIT_TIMEOUT: seconds per run (default 900, 0 = no limit); beyond it the
#   step is "interrupted (timeout)" and the action fails (rollback) unless --allow-test-timeout (then a warning, never "ok").
# Never writes a secret. Never merges. Only composer.json and composer.lock are ever staged.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "${1:-}" = "--project" ]; then
  [ -n "${2:-}" ] || { echo "ERROR: --project needs a path" >&2; exit 2; }
  export DRUPAL_FACTORY_PROJECT="$2"; shift 2
fi
. "$HERE/lib/profile.sh"
export REPO_ROOT FACTORY_ROOT STATE_DIR CUSTOM_MODULES_DIR CONFIG_SYNC_DIR
export SECURITY_EPIC="${SECURITY_EPIC:-}" SECURITY_IGNORE_PACKAGES="${SECURITY_IGNORE_PACKAGES:-}" SECURITY_WATCH_PACKAGES="${SECURITY_WATCH_PACKAGES:-}" \
  SECURITY_GRID_FILE="${SECURITY_GRID_FILE:-}" SECURITY_CUSTOM_PATHS="${SECURITY_CUSTOM_PATHS:-}" SECURITY_PATCHES_DIR="${SECURITY_PATCHES_DIR:-}" \
  SECURITY_DEPLOY_PATHS="${SECURITY_DEPLOY_PATHS:-}" SECURITY_CI_PATHS="${SECURITY_CI_PATHS:-}" SECURITY_KNOWN_EXPLOITED="${SECURITY_KNOWN_EXPLOITED:-}" \
  JIRA_PROJECT_KEY="${JIRA_PROJECT_KEY:-}" SECURITY_APPLY_LEVELS="${SECURITY_APPLY_LEVELS:-now,tomorrow}"
case "$STATE_DIR" in /*) STATE_ABS="$STATE_DIR" ;; *) STATE_ABS="$REPO_ROOT/$STATE_DIR" ;; esac
AUDIT_DIR="$STATE_ABS/security-audit"
APPLY_DIR="$STATE_ABS/security-apply"
RUN_ID="${APPLY_RUN_ID:-security-apply}"
REPORT="$AUDIT_DIR/report.json"
PLAN="$APPLY_DIR/plan.json"
PY=(python3 -I "$HERE/security_apply.py")
COMMIT_FORMAT="${COMMIT_MESSAGE_FORMAT:-}"; [ -n "$COMMIT_FORMAT" ] || COMMIT_FORMAT='[{key}] {type}:{message}'
PHPUNIT_TIMEOUT="${APPLY_PHPUNIT_TIMEOUT:-900}"
command -v jq >/dev/null || { echo "ERROR: jq is required" >&2; exit 2; }

now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
slug_of() { printf '%s' "${1//\//__}"; }
emit() { # emit <status> <message> [extra args]: real-time event (the timestamp is taken by emit-event.sh)
  [ "${DASHBOARD:-on}" != "off" ] || return 0
  local status="$1" msg="$2"; shift 2
  bash "$HERE/emit-event.sh" "$RUN_ID" --status "$status" --agent module-security-apply "$@" "$msg" >/dev/null 2>&1 || true
}
log() { mkdir -p "$APPLY_DIR"; jq -cn --arg t "$(now)" --arg m "$*" '{at:$t,msg:$m}' >> "$APPLY_DIR/journal.jsonl"; }
decision_of() { jq -c --arg p "$1" '.decisions[] | select(.package == $p)' "$PLAN" 2>/dev/null; }

# Long steps run in the background and are waited for, so that a SIGINT/SIGTERM is handled at once (bash only runs a trap after a
# foreground command ends); the trap kills the whole process tree of the running step.
CHILD=""
kill_tree() { local c; for c in $(pgrep -P "$1" 2>/dev/null); do kill_tree "$c"; done; kill -TERM "$1" 2>/dev/null || true; }
run() { # run <outfile> <command...>: output to the file, returns the exit code of the command
  local out="$1"; shift
  "$@" >"$out" 2>&1 </dev/null &
  CHILD=$!; wait "$CHILD"; local rc=$?; CHILD=""; return "$rc"
}
tailout() { tr '\n' ' ' < "$1" | sed 's/  */ /g'; }

runtime_url() { # base URL of the local site when LOCAL_SITE_URL is empty: the runtime (ddev describe -j) knows it
  case "${RUNTIME_EXEC:-}" in
    ddev*) (cd "$REPO_ROOT" && ddev describe -j 2>/dev/null) | jq -r 'select(.raw != null) | .raw | (.primary_url // .httpsurl // .httpurl // empty)' 2>/dev/null | head -1 ;;
  esac
}

cmd="${1:-}"; [ "$#" -gt 0 ] && shift
case "$cmd" in
  path) echo "$APPLY_DIR"; exit 0 ;;

  check)
    mkdir -p "$APPLY_DIR"
    "${PY[@]}" check --report "$REPORT" --out "$PLAN" "$@"; rc=$?
    case "$rc" in
      4) emit info "Audit report stale or from an older plugin version: re-run the auditor" --level warn ;;
      5) emit info "No audit report: run the auditor first" --level warn ;;
    esac
    if [ "$rc" = 0 ]; then
      jq -c '.decisions[] | select(.bypass != null) | {package, bypass}' "$PLAN" | while read -r line; do
        pkg="$(jq -r .package <<<"$line")"; txt="$(jq -r .bypass.text <<<"$line")"
        emit info "Bypass: $pkg: $txt" --level warn
        log "BYPASS $pkg: $txt"
      done
      jq -c '.decisions[] | select(.decision == "awaiting-user") | {package, question}' "$PLAN" | while read -r line; do
        emit awaiting-user "$(jq -r '.package + ": " + .question' <<<"$line")" --level warn
        log "AWAITING-USER $(jq -r .package <<<"$line")"
      done
    fi
    exit "$rc" ;;

  ticket)
    pkg="${1:-}"; shift || true; dry=0
    for a in "$@"; do [ "$a" = "--dry-run" ] && dry=1; done
    [ -n "$pkg" ] && [ -f "$PLAN" ] || { echo "usage: $0 ticket <pkg> [--dry-run] (after check)" >&2; exit 2; }
    slug="$(slug_of "$pkg")"; out="$APPLY_DIR/dry-run/$slug"; [ "$dry" = 1 ] || out="$APPLY_DIR/tickets/$slug.draft"
    keyargs=()
    if [ "$dry" = 1 ]; then
      # fake key: one counter for the batch (unique keys), remembered per package (tickets/<slug>.json, dry-run/keys.tsv) for `apply --dry-run`
      mkdir -p "$APPLY_DIR/dry-run"
      n=$(( $(cat "$APPLY_DIR/dry-run/counter" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$APPLY_DIR/dry-run/counter"
      key="DRYRUN-$n"; keyargs=(--key "$key")
    fi
    "${PY[@]}" ticket --report "$REPORT" --plan "$PLAN" --out "$out" "${keyargs[@]}" "$pkg" >/dev/null; rc=$?
    [ "$rc" = 0 ] || exit "$rc"
    mkdir -p "$APPLY_DIR/tickets"
    if [ "$dry" = 1 ]; then
      jq -cn --arg k "$key" --arg p "$pkg" '{key:$k, dry_run:true, package:$p}' > "$APPLY_DIR/tickets/$slug.json"
      printf '%s\t%s\n' "$pkg" "$key" >> "$APPLY_DIR/dry-run/keys.tsv"
      echo "$key"; log "TICKET dry-run $pkg -> $key (payload $out/jira-payload.json, no Jira call)"
      emit info "Ticket planned (dry-run, no Jira call) for $pkg: $key" --ticket "$key"
      exit 0
    fi
    resp="$(bash "$HERE/jira.sh" NONE create "$out/jira-payload.json")" || { echo "ERROR: Jira ticket creation failed" >&2; exit 4; }
    key="$(jq -r .key <<<"$resp")"
    jq -cn --arg k "$key" --arg p "$pkg" '{key:$k, dry_run:false, package:$p}' > "$APPLY_DIR/tickets/$slug.json"
    echo "$key"; log "TICKET created $pkg -> $key (parent $SECURITY_EPIC)"
    emit planning "Ticket created for $pkg: $key (epic $SECURITY_EPIC)" --ticket "$key"
    exit 0 ;;

  apply)
    pkg="${1:-}"; shift || true; key=""; dry=0; nobranch=0; base=""; fulltests=0; allowtimeout=0
    while [ "$#" -gt 0 ]; do
      case "$1" in --ticket) key="$2"; shift ;; --dry-run) dry=1 ;; --no-branch) nobranch=1 ;; --base) base="$2"; shift ;;
        --full-tests) fulltests=1 ;; --allow-test-timeout) allowtimeout=1 ;; *) echo "unknown option $1" >&2; exit 2 ;; esac
      shift
    done
    slug="$(slug_of "$pkg")"
    if [ -z "$key" ] && [ "$dry" = 1 ] && [ -n "$pkg" ] && [ "$(jq -r '.dry_run // false' "$APPLY_DIR/tickets/$slug.json" 2>/dev/null)" = true ]; then
      key="$(jq -r .key "$APPLY_DIR/tickets/$slug.json")"   # last fake ticket of the package (ticket --dry-run)
      echo "dry-run: reusing the fake ticket $key of $pkg" >&2
    fi
    [ -n "$pkg" ] && [ -n "$key" ] && [ -f "$PLAN" ] || { echo "usage: $0 apply <pkg> --ticket KEY [--dry-run] (after check; --ticket optional with --dry-run after ticket --dry-run)" >&2; exit 2; }
    dec="$(decision_of "$pkg")"; [ -n "$dec" ] || { echo "ERROR: $pkg is not in the plan" >&2; exit 2; }
    [ "$(jq -r .decision <<<"$dec")" = apply ] || { echo "REFUSED: $pkg is '$(jq -r .decision <<<"$dec")' in the plan, not 'apply'" >&2; exit 3; }
    res="$APPLY_DIR/results/$slug.json"; mkdir -p "$APPLY_DIR/results" "$APPLY_DIR/logs"
    cd "$REPO_ROOT" || exit 2
    git diff --quiet -- composer.json composer.lock && git diff --cached --quiet -- composer.json composer.lock \
      || { echo "REFUSED: composer.json/composer.lock have uncommitted changes" >&2; exit 3; }
    orig_branch="$(git rev-parse --abbrev-ref HEAD)"; start_head="$(git rev-parse HEAD)"
    steps="$APPLY_DIR/logs/$slug.steps"; : > "$steps"
    step() { # step <name> <ok|failed|not-run|warning> <detail>
      jq -cn --arg n "$1" --arg s "$2" --arg d "$3" --arg t "$(now)" '{step:$n,status:$s,detail:$d,at:$t}' >> "$steps"; log "STEP $pkg $1 $2 $3"
    }
    # test directories created by a run (vfs, simpletest): snapshot now, an interruption removes ONLY the ones created since
    web_root="${CUSTOM_MODULES_DIR%%/*}"
    snap_testdirs() { ls -d "$REPO_ROOT/$web_root"/vfs:* "$REPO_ROOT/$web_root"/sites/simpletest/* "$REPO_ROOT"/sites/simpletest/* 2>/dev/null | sort -u; }
    snap_testdirs > "$APPLY_DIR/logs/$slug.testdirs.before"
    branch="$orig_branch"; created_branch=0; APPLY_DONE=0; APPLY_ACTIVE=0
    write_result() { # write_result <status> <summary>
      jq -s --arg s "$1" --arg m "$2" --arg p "$pkg" --arg k "$key" --arg b "$branch" --arg t "$(now)" --argjson d "$dec" --argjson dry "$dry" \
        '{package:$p, ticket:$k, branch:$b, status:$s, summary:$m, finished_at:$t, dry_run:($dry==1), decision:$d, steps:.}' "$steps" > "$res"
    }
    ticket_update() { # ticket_update <text> [blocked]: comment on the ticket (dry-run: written to a file, no Jira call)
      if [ "$dry" = 1 ]; then mkdir -p "$APPLY_DIR/dry-run/$slug"; printf '%s\n\n' "$1" >> "$APPLY_DIR/dry-run/$slug/ticket-update.txt"
      else
        printf '%s' "$1" > "$APPLY_DIR/logs/$slug.comment.txt"
        bash "$HERE/jira.sh" "$key" comment "$APPLY_DIR/logs/$slug.comment.txt" >/dev/null 2>&1 || step ticket-update warning "Jira comment refused"
        if [ "${2:-}" = blocked ]; then bash "$HERE/jira.sh" "$key" block >/dev/null 2>&1 || step ticket-update warning "transition to ${JIRA_STATUS_BLOCKED:-Blocked} impossible"; fi
      fi
    }
    rollback_work() { # restore composer.json/composer.lock, resynchronise vendor, restore the config directory; sets $rb
      git checkout -- composer.json composer.lock 2>/dev/null
      case " ${APPLY_COMPOSER_FLAGS:-} " in *" --no-install "*) rb="composer.json/composer.lock restored (vendor untouched: --no-install)" ;;
        *) factory_runtime composer install --no-interaction ${APPLY_COMPOSER_FLAGS:-} >"$APPLY_DIR/logs/$slug.rollback.log" 2>&1 </dev/null \
             && rb="composer.json/composer.lock restored, vendor resynchronised" || rb="composer.json/composer.lock restored; composer install failed (see logs/$slug.rollback.log)" ;; esac
      [ -z "$(git status --porcelain -- "$CONFIG_SYNC_DIR" 2>/dev/null)" ] || git checkout -- "$CONFIG_SYNC_DIR" 2>/dev/null
    }
    clean_testdirs() { # remove the test directories created since the snapshot (only those)
      local d; snap_testdirs > "$APPLY_DIR/logs/$slug.testdirs.after"
      while IFS= read -r d; do [ -n "$d" ] && case "$d" in "$REPO_ROOT"/*) rm -rf -- "$d" ;; esac; done \
        < <(comm -13 "$APPLY_DIR/logs/$slug.testdirs.before" "$APPLY_DIR/logs/$slug.testdirs.after")
    }
    fail() { # fail <step> <reason>: rollback, blocked, result, exit 7
      APPLY_DONE=1
      step "$1" failed "$2"
      rollback_work
      clean_testdirs
      step rollback ok "$rb"
      write_result blocked "$2"
      emit blocked "$pkg: failure at step $1, rollback done: $2" --ticket "$key" --branch "$branch" --level error
      ticket_update "BLOCKED (step $1): $2. Rollback: $rb." blocked
      echo "FAILED $pkg at $1: $2 (rolled back; branch $branch left for inspection)" >&2
      exit 7
    }
    on_exit() { # EXIT trap: an apply cut short (SIGINT/SIGTERM, any unexpected exit) is rolled back as a failed one, then the trial branch goes
      local rc=$?
      trap - EXIT INT TERM
      if [ "$APPLY_ACTIVE" = 1 ] && [ "$APPLY_DONE" = 0 ]; then
        [ -z "$CHILD" ] || kill_tree "$CHILD"
        step interrupted failed "interrupted (exit $rc) during the run"
        rollback_work
        clean_testdirs
        local extra=""
        if [ "$created_branch" = 1 ] && [ "$(git rev-parse HEAD)" = "$start_head" ]; then
          if git switch -q "$orig_branch" 2>/dev/null; then
            git branch -D "$key" >/dev/null 2>&1 && extra="; back on $orig_branch, trial branch $key deleted" || extra="; back on $orig_branch, trial branch $key kept (delete failed)"
          else extra="; could not switch back to $orig_branch (trial branch $key kept)"; fi
        fi
        step rollback ok "interrupted, rolled back: $rb; test directories created by the run removed$extra"
        write_result blocked "interrupted, rolled back"
        emit blocked "$pkg: interrupted, rolled back$extra" --ticket "$key" --level warn
        ticket_update "INTERRUPTED: the apply of $pkg was cut short and rolled back. Rollback: $rb$extra."
        echo "interrupted, rolled back ($pkg): $rb$extra" >&2
      fi
      exit "$rc"
    }
    trap on_exit EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    if [ "$nobranch" = 0 ]; then
      if [ -z "$base" ]; then
        if [ "$(jq -r .before_merge <<<"$dec")" = true ]; then base="HEAD"; else
          prodname="$(jq -r '.branches.prod.name // empty' "$REPORT")"
          if git rev-parse --verify --quiet "origin/$prodname^{commit}" >/dev/null; then base="origin/$prodname"; else base="$prodname"; fi
        fi
      fi
      git switch -c "$key" "$base" >/dev/null 2>&1 || { echo "ERROR: cannot create branch $key from $base" >&2; exit 3; }
      branch="$key"; created_branch=1; start_head="$(git rev-parse HEAD)"; step branch ok "branch $key created from $base"
    else
      step branch ok "current branch kept ($branch, batch)"
    fi
    APPLY_ACTIVE=1
    emit implementing "$pkg: targeted composer update" --ticket "$key" --branch "$branch"
    cp composer.lock "$APPLY_DIR/logs/$slug.lock.before"; cp composer.json "$APPLY_DIR/logs/$slug.json.before"
    target="$(jq -r .target <<<"$dec")"; ccmd="$(jq -r .command <<<"$dec")"
    wd=""; case "$ccmd" in *--with-dependencies*) wd="--with-dependencies" ;; esac
    # --- a. targeted composer update --------------------------------------------------------------------------------
    comp="$(jq -r '.composite.why // empty' <<<"$dec")"
    if [ -n "$comp" ]; then step composite ok "composite action ($ccmd): the fix of $pkg is blocked by $comp; the parent(s) $(jq -r '.composite.parents | join(", ")' <<<"$dec") are updated with it, a single ticket"
    elif [ -n "$wd" ]; then step with-dependencies ok "--with-dependencies because the audit saw mandatory collateral updates (see the report)"; fi
    # shellcheck disable=SC2086
    upkgs="$(jq -r '(.composite.parents // []) + [.package] | join(" ")' <<<"$dec")"
    # approved widening of composer.json (`composer require ... -W` of the auditor): requirement edited WITHOUT resolving, the pinned update below resolves
    widen=(); while IFS= read -r w; do [ -n "$w" ] && widen+=("$w"); done < <(jq -r '(.widen // {}) | to_entries[] | .key + ":" + .value' <<<"$dec")
    if [ "${#widen[@]}" -gt 0 ]; then
      run "$APPLY_DIR/logs/$slug.widen.log" factory_runtime composer require --no-update --no-interaction "${widen[@]}" \
        || fail composer-update "constraint widening refused by composer (${widen[*]}): see logs/$slug.widen.log"
      step widen ok "composer.json constraint(s) widened, user approval: ${widen[*]}"
    fi
    # lowest announced versions, not the latest allowed by the constraints (composer.json untouched by this)
    withs=(); while IFS= read -r w; do [ -n "$w" ] && withs+=(--with "$w"); done < <(jq -r '(.with // .composite.with // {}) | to_entries[] | .key + ":" + .value' <<<"$dec")
    [ "${#withs[@]}" = 0 ] || step with-constraint ok "versions pinned to the lowest announced ones (composer.json intact): ${withs[*]}"
    # shellcheck disable=SC2086
    if ! run "$APPLY_DIR/logs/$slug.composer.log" factory_runtime composer update $upkgs $wd "${withs[@]}" --no-interaction ${APPLY_COMPOSER_FLAGS:-}; then
      fail composer-update "composer update $pkg failed (see logs/$slug.composer.log): $(grep -m1 -iE 'problem|error|conflict|requires' "$APPLY_DIR/logs/$slug.composer.log" | head -c 200)"
    fi
    # --- b. local patches and constraints must be untouched ---------------------------------------------------------
    jres="$("${PY[@]}" jsondiff --plan "$PLAN" "$APPLY_DIR/logs/$slug.json.before" composer.json "$pkg")" \
      || fail patches "composer.json was changed beyond the approval ($(jq -rc '.unexpected | join(", ")' <<<"$jres")): stop, nothing is bypassed"
    changed="$("${PY[@]}" changed "$APPLY_DIR/logs/$slug.lock.before" composer.lock)"
    got="$(jq -r --arg p "$pkg" '.[] | select(.package == $p) | .to' <<<"$changed")"
    [ -n "$got" ] || fail composer-update "$pkg did not change version in composer.lock"
    [ "$(printf '%s\n%s\n' "${got#v}" "${target#v}" | sort -V | head -1)" = "${target#v}" ] \
      || fail composer-update "$pkg resolved to ${got#v}, below the auditor target $target"
    others="$(jq -r --arg p "$pkg" '[.[] | select(.package != $p) | .package + " " + (.from // "-") + "->" + (.to // "-")] | join(", ")' <<<"$changed")"
    # collateral: what the auditor announced is applied; any difference found now (unannounced package, added/removed, other version) = stop and rollback
    cres="$("${PY[@]}" collateral --plan "$PLAN" "$APPLY_DIR/logs/$slug.lock.before" composer.lock "$pkg")" \
      || fail composer-update "collateral not announced by the auditor (difference found at run time): $(jq -rc '.unexpected | map(.package + " " + .type + " " + (.from // "-") + "->" + (.to // "-") + (if .announced then " (announced: " + (.announced | join(", ")) + ")" else "" end)) | join(", ")' <<<"$cres")"
    step composer-update ok "$pkg -> ${got#v} (auditor target $target)${others:+; collateral: $others}"
    patch_dir="${SECURITY_PATCHES_DIR:-patches}"
    git diff --quiet -- "$patch_dir" 2>/dev/null || fail patches "the $patch_dir directory changed"
    step patches ok "composer.json and $patch_dir unchanged (extra.patches untouched)"
    # --- c. updb, config export and diff ----------------------------------------------------------------------------
    if [ "${APPLY_SKIP_DRUSH:-0}" = 1 ]; then step drush not-run "APPLY_SKIP_DRUSH=1: updb and config diff not run"
    else
      emit implementing "$pkg: drush updb and config diff" --ticket "$key" --branch "$branch"
      run "$APPLY_DIR/logs/$slug.drush.out" bash "$HERE/drush-run.sh" updb -y || fail drush-updb "drush updb failed: $(tailout "$APPLY_DIR/logs/$slug.drush.out" | head -c 300)"
      run "$APPLY_DIR/logs/$slug.drush.out" bash "$HERE/drush-run.sh" cex -y || fail drush-cex "drush cex failed: $(tailout "$APPLY_DIR/logs/$slug.drush.out" | head -c 300)"
      cdiff="$(git status --porcelain -- "$CONFIG_SYNC_DIR")"
      if [ -n "$cdiff" ]; then
        # the FULL list goes to a file of the state directory (no truncation); the unexpected diff is reverted, never committed
        printf '%s\n' "$cdiff" > "$APPLY_DIR/logs/$slug.config-diff.txt"
        step config-diff warning "UNEXPECTED config diff after updb/cex ($(printf '%s\n' "$cdiff" | wc -l | tr -d ' ') entries, reverted, not committed): full list in $APPLY_DIR/logs/$slug.config-diff.txt"
        git checkout -- "$CONFIG_SYNC_DIR" 2>/dev/null; git clean -fdq -- "$CONFIG_SYNC_DIR" 2>/dev/null
      else step config-diff ok "no config diff after updb/cex"; fi
      step drush ok "updb and cex done"
    fi
    # --- d. phpunit (only the custom modules using the package) + smoke --------------------------------------------------
    if [ "${APPLY_SKIP_PHPUNIT:-0}" = 1 ]; then step phpunit not-run "APPLY_SKIP_PHPUNIT=1 or test environment unavailable"
    else
      pcmd=""
      if [ -n "${APPLY_PHPUNIT_CMD:-}" ]; then pcmd="$APPLY_PHPUNIT_CMD"; step phpunit-scope ok "APPLY_PHPUNIT_CMD replaces the default scope"
      elif [ "$fulltests" = 1 ]; then pcmd="bash $HERE/phpunit-all-custom.sh"; step phpunit-scope ok "--full-tests: the whole custom suite, on request"
      else
        scope="$("${PY[@]}" phpunit-scope --plan "$PLAN" --custom-dir "$CUSTOM_MODULES_DIR" --repo "$REPO_ROOT" "$pkg")" || fail phpunit "test scope not found in the plan"
        step phpunit-scope ok "$(jq -r .why <<<"$scope")"
        if [ "$(jq -r .mode <<<"$scope")" = none ]; then
          step phpunit not-run "not run: no custom code uses the package (the smoke test and the re-audit are the proof)"
        else pcmd="bash $HERE/phpunit-all-custom.sh $(jq -r '.modules | join(" ")' <<<"$scope")"; fi
      fi
      if [ -n "$pcmd" ]; then
        emit reviewing "$pkg: phpunit" --ticket "$key" --branch "$branch"
        tcmd=(bash -c "$pcmd"); [ "$PHPUNIT_TIMEOUT" = 0 ] || tcmd=(timeout -k 15 "${PHPUNIT_TIMEOUT}s" bash -c "$pcmd")
        run "$APPLY_DIR/logs/$slug.phpunit.out" "${tcmd[@]}"; prc=$?
        if [ "$prc" = 0 ]; then step phpunit ok "$pcmd: $(tail -3 "$APPLY_DIR/logs/$slug.phpunit.out" | tr '\n' ' ' | head -c 300)"
        elif [ "$PHPUNIT_TIMEOUT" != 0 ] && { [ "$prc" = 124 ] || [ "$prc" = 137 ]; }; then
          if [ "$allowtimeout" = 1 ]; then step phpunit warning "interrupted (timeout) after ${PHPUNIT_TIMEOUT}s ($pcmd): accepted by --allow-test-timeout, tests NOT verified"
          else fail phpunit "interrupted (timeout) after ${PHPUNIT_TIMEOUT}s ($pcmd); raise APPLY_PHPUNIT_TIMEOUT, or pass --allow-test-timeout to accept it with a warning"; fi
        else fail phpunit "tests failed ($pcmd): $(tail -5 "$APPLY_DIR/logs/$slug.phpunit.out" | tr '\n' ' ' | head -c 400)"; fi
      fi
    fi
    if [ "${APPLY_SKIP_SMOKE:-0}" = 1 ]; then step smoke not-run "APPLY_SKIP_SMOKE=1"
    else
      site="${LOCAL_SITE_URL:-}"; site_src="LOCAL_SITE_URL"
      if [ -z "$site" ]; then site="$(runtime_url)"; site_src="runtime URL (${RUNTIME_EXEC:-none} describe)"; fi
      if [ -z "$site" ]; then step smoke not-run "not run: no site URL (LOCAL_SITE_URL is empty and the runtime gave none)"
      else
        bad=""; seen=""; for pth in / ${SECURITY_SMOKE_PATHS:-}; do
          c="$(curl -sk -o /dev/null -m 20 -w '%{http_code}' "${site%/}$pth" 2>/dev/null)"
          seen="$seen ${site%/}$pth -> ${c:-no response};"
          case "$c" in 2*|3*) ;; *) bad="$bad $pth(${c:-none})" ;; esac
        done
        [ -z "$bad" ] && step smoke ok "home page and SECURITY_SMOKE_PATHS answer 2xx/3xx (from $site_src):$seen" || fail smoke "error response:$bad (from $site_src:$seen)"
      fi
    fi
    # --- e. re-audit --------------------------------------------------------------------------------------------------
    rj="$("${PY[@]}" reaudit --report "$REPORT" --repo "$REPO_ROOT" "$pkg")" || fail reaudit "the advisory is still in composer audit: $(jq -rc '.remaining // .error' <<<"$rj")"
    step reaudit ok "composer audit: the advisories of $pkg are gone (other packages still concerned: $(jq -r '.other_advisories | join(", ")' <<<"$rj"))"
    # --- commit (composer files only) -----------------------------------------------------------------------------------
    title="$(jq -rn --arg f "$COMMIT_FORMAT" --arg k "$key" --arg m "update $pkg $(jq -r '.installed | to_entries | map(.value) | unique | join("/")' <<<"$dec") to ${got#v} (security)" '$f | gsub("\\{key\\}"; $k) | gsub("\\{type\\}"; "fix") | gsub("\\{message\\}"; $m)')"
    bypass="$(jq -r '.bypass.text // empty' <<<"$dec")"
    git add composer.json composer.lock
    advs="$(jq -r --arg p "$pkg" '.actions[] | select(.package == $p) | .advisories | map(.id) | join(", ")' "$REPORT")"
    git commit -q -m "$title" -m "Advisories: $advs. Re-audited with composer audit: gone.${bypass:+
$bypass}${APPLY_COMMIT_TRAILER:+

$APPLY_COMMIT_TRAILER}" || fail commit "git commit failed"
    APPLY_DONE=1
    step commit ok "$title ($(git rev-parse --short HEAD))"
    write_result applied "$pkg -> ${got#v}, advisory gone"
    emit committed "$pkg: applied and re-audited, commit $(git rev-parse --short HEAD)" --ticket "$key" --branch "$branch"
    summary="$(jq -r '.steps[] | "- " + .step + ": " + .status + ": " + .detail' "$res")"
    ticket_update "Applied: $pkg -> ${got#v}. Re-audit: the advisory is gone from composer audit.${bypass:+ BYPASS: $bypass.}
$summary
Branch: $branch. Merge request link: at the opening of the batch (a single final push)."
    echo "APPLIED $pkg -> ${got#v} on branch $branch (commit $(git rev-parse --short HEAD))"
    exit 0 ;;

  blocked)
    pkg="${1:-}"; shift || true; key=""; reason=""; dry=0
    while [ "$#" -gt 0 ]; do case "$1" in --ticket) key="$2"; shift ;; --reason) reason="$2"; shift ;; --dry-run) dry=1 ;; esac; shift; done
    [ -n "$pkg" ] && [ -n "$key" ] && [ -n "$reason" ] || { echo "usage: $0 blocked <pkg> --ticket KEY --reason TEXT [--dry-run]" >&2; exit 2; }
    slug="$(slug_of "$pkg")"; mkdir -p "$APPLY_DIR/results" "$APPLY_DIR/dry-run/$slug"
    dec="$(decision_of "$pkg")"
    jq -cn --arg p "$pkg" --arg k "$key" --arg r "$reason" --arg t "$(now)" --argjson d "${dec:-null}" \
      '{package:$p, ticket:$k, status:"blocked", summary:$r, finished_at:$t, decision:$d, steps:[]}' > "$APPLY_DIR/results/$slug.json"
    if [ "$dry" = 1 ]; then printf 'BLOCKED: %s\n' "$reason" >> "$APPLY_DIR/dry-run/$slug/ticket-update.txt"
    else
      printf 'BLOCKED: %s' "$reason" > "$APPLY_DIR/logs-$slug.comment.txt"
      bash "$HERE/jira.sh" "$key" comment "$APPLY_DIR/logs-$slug.comment.txt" >/dev/null 2>&1 || echo "WARN: Jira comment failed" >&2
      bash "$HERE/jira.sh" "$key" block >/dev/null 2>&1 || echo "WARN: transition to ${JIRA_STATUS_BLOCKED:-Blocked} failed" >&2
    fi
    emit blocked "$pkg: $reason" --ticket "$key" --level warn
    log "BLOCKED $pkg $reason"; exit 0 ;;

  report)
    "${PY[@]}" report --plan "$PLAN" --results "$APPLY_DIR/results" --out "$STATE_ABS/runs/$RUN_ID/test-report.md" --dry-run-dir "$APPLY_DIR/dry-run" ;;

  push)
    key="${1:-}"; shift || true; dry=0
    for a in "$@"; do [ "$a" = "--dry-run" ] && dry=1; done
    [ -n "$key" ] || { echo "usage: $0 push <branch> [--dry-run]" >&2; exit 2; }
    if [ "$dry" = 1 ]; then echo "DRY-RUN: no push, no MR. Would push $key into ${INTEGRATION_BRANCH}."; exit 0; fi
    [ -f "$APPLY_DIR/mr-description.md" ] || { echo "ERROR: $APPLY_DIR/mr-description.md missing" >&2; exit 2; }
    exec bash "$HERE/push-and-open-mr.sh" "$key" "$INTEGRATION_BRANCH" "$(cat "$APPLY_DIR/mr-title.txt" 2>/dev/null || echo "Security updates")" "$APPLY_DIR/mr-description.md" ;;

  *) sed -n '3,29p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
