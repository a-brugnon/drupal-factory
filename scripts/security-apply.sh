#!/bin/bash
#
# Applicator of the security updates recommended by the auditor (/drupal-factory:module-security-audit).
# Mechanical steps only; the judgement calls (questions, ticket wording) live in commands/module-security-apply.md.
#
# Usage: security-apply.sh check   [--levels a,b] [--force <pkg>]... [--all] [--approve <pkg>]... [--non-interactive] [--report-usage]
#        security-apply.sh ticket  <pkg> [--dry-run]                create the Jira ticket (parent = SECURITY_EPIC, set at creation)
#        security-apply.sh apply   <pkg> --ticket KEY [--dry-run] [--no-branch] [--base <ref>]
#        security-apply.sh blocked <pkg> --ticket KEY --reason TEXT  follow-up for an action that cannot be applied
#        security-apply.sh report                                    the test report of the run (STATE_DIR/runs/<run>/test-report.md)
#        security-apply.sh push   <KEY> [--dry-run]                  the ONE final push of the batch (opens the MR); never with --dry-run
#        security-apply.sh path                                      print the working directory of the applicator
# --dry-run: no Jira call, no push, no MR: the ticket and the merge request that would be created are written under
#   <path>/dry-run/<package>/. Git, composer and the tests still run for real (on the branch the script creates).
# Exit: 0 ok, 2 usage/setup, 3 refused, 4 report stale, 5 no report, 6 SECURITY_EPIC missing, 7 action failed (rolled back).
# Environment (profile or shell): SECURITY_APPLY_LEVELS (maintenant,demain), SECURITY_EPIC, SECURITY_ISSUE_TYPE (Task), SECURITY_TICKET_LABELS (security),
#   SECURITY_SMOKE_PATHS, COMMIT_MESSAGE_FORMAT ("[{key}] {type}:{message}"), JIRA_STATUS_BLOCKED (Blocked), APPLY_COMPOSER_FLAGS (extra flags of
#   composer, e.g. "--ignore-platform-reqs --no-scripts --no-install" when the local PHP differs), APPLY_SKIP_DRUSH=1, APPLY_SKIP_PHPUNIT=1,
#   APPLY_SKIP_SMOKE=1 (each skipped step is reported "non exécuté", never "ok"), APPLY_RUN_ID,
#   APPLY_PHPUNIT_CMD (replaces the default test scope: the custom modules that use the package, else the WHOLE custom suite; never `--changed`, which maps a lock-only change to no module).
# Never writes a secret. Never merges. Only composer.json and composer.lock are ever staged.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$HERE/lib/profile.sh"
export REPO_ROOT FACTORY_ROOT STATE_DIR CUSTOM_MODULES_DIR CONFIG_SYNC_DIR
export SECURITY_EPIC="${SECURITY_EPIC:-}" SECURITY_IGNORE_PACKAGES="${SECURITY_IGNORE_PACKAGES:-}" SECURITY_WATCH_PACKAGES="${SECURITY_WATCH_PACKAGES:-}" \
  SECURITY_GRID_FILE="${SECURITY_GRID_FILE:-}" SECURITY_CUSTOM_PATHS="${SECURITY_CUSTOM_PATHS:-}" SECURITY_PATCHES_DIR="${SECURITY_PATCHES_DIR:-}" \
  SECURITY_DEPLOY_PATHS="${SECURITY_DEPLOY_PATHS:-}" SECURITY_CI_PATHS="${SECURITY_CI_PATHS:-}" SECURITY_KNOWN_EXPLOITED="${SECURITY_KNOWN_EXPLOITED:-}" \
  JIRA_PROJECT_KEY="${JIRA_PROJECT_KEY:-}" SECURITY_APPLY_LEVELS="${SECURITY_APPLY_LEVELS:-maintenant,demain}"
case "$STATE_DIR" in /*) STATE_ABS="$STATE_DIR" ;; *) STATE_ABS="$REPO_ROOT/$STATE_DIR" ;; esac
AUDIT_DIR="$STATE_ABS/security-audit"
APPLY_DIR="$STATE_ABS/security-apply"
RUN_ID="${APPLY_RUN_ID:-security-apply}"
REPORT="$AUDIT_DIR/report.json"
PLAN="$APPLY_DIR/plan.json"
PY=(python3 -I "$HERE/security_apply.py")
COMMIT_FORMAT="${COMMIT_MESSAGE_FORMAT:-}"; [ -n "$COMMIT_FORMAT" ] || COMMIT_FORMAT='[{key}] {type}:{message}'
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

cmd="${1:-}"; [ "$#" -gt 0 ] && shift
case "$cmd" in
  path) echo "$APPLY_DIR"; exit 0 ;;

  check)
    mkdir -p "$APPLY_DIR"
    "${PY[@]}" check --report "$REPORT" --out "$PLAN" "$@"; rc=$?
    case "$rc" in
      4) emit info "Rapport d'audit périmé (composer.lock différent du verdict) : relancer l'auditeur" --level warn ;;
      5) emit info "Aucun rapport d'audit : lancer l'auditeur d'abord" --level warn ;;
    esac
    if [ "$rc" = 0 ]; then
      jq -c '.decisions[] | select(.bypass != null) | {package, bypass}' "$PLAN" | while read -r line; do
        pkg="$(jq -r .package <<<"$line")"; txt="$(jq -r .bypass.text <<<"$line")"
        emit info "Contournement : $pkg : $txt" --level warn
        log "BYPASS $pkg : $txt"
      done
      jq -c '.decisions[] | select(.decision == "awaiting-user") | {package, question}' "$PLAN" | while read -r line; do
        emit awaiting-user "$(jq -r '.package + " : " + .question' <<<"$line")" --level warn
        log "AWAITING-USER $(jq -r .package <<<"$line")"
      done
    fi
    exit "$rc" ;;

  ticket)
    pkg="${1:-}"; shift || true; dry=0
    for a in "$@"; do [ "$a" = "--dry-run" ] && dry=1; done
    [ -n "$pkg" ] && [ -f "$PLAN" ] || { echo "usage: $0 ticket <pkg> [--dry-run] (after check)" >&2; exit 2; }
    slug="$(slug_of "$pkg")"; out="$APPLY_DIR/dry-run/$slug"; [ "$dry" = 1 ] || out="$APPLY_DIR/tickets/$slug.draft"
    "${PY[@]}" ticket --report "$REPORT" --plan "$PLAN" --out "$out" "$pkg" >/dev/null; rc=$?
    [ "$rc" = 0 ] || exit "$rc"
    mkdir -p "$APPLY_DIR/tickets"
    if [ "$dry" = 1 ]; then
      n=$(( $(cat "$APPLY_DIR/dry-run/counter" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$APPLY_DIR/dry-run/counter"
      key="DRYRUN-$n"
      jq -cn --arg k "$key" --arg p "$pkg" '{key:$k, dry_run:true, package:$p}' > "$APPLY_DIR/tickets/$slug.json"
      echo "$key"; log "TICKET dry-run $pkg -> $key (payload $out/jira-payload.json, no Jira call)"
      emit info "Ticket prévu (dry-run, aucun appel Jira) pour $pkg : $key" --ticket "$key"
      exit 0
    fi
    resp="$(bash "$HERE/jira.sh" NONE create "$out/jira-payload.json")" || { echo "ERROR: Jira ticket creation failed" >&2; exit 4; }
    key="$(jq -r .key <<<"$resp")"
    jq -cn --arg k "$key" --arg p "$pkg" '{key:$k, dry_run:false, package:$p}' > "$APPLY_DIR/tickets/$slug.json"
    echo "$key"; log "TICKET created $pkg -> $key (parent $SECURITY_EPIC)"
    emit planning "Ticket créé pour $pkg : $key (epic $SECURITY_EPIC)" --ticket "$key"
    exit 0 ;;

  apply)
    pkg="${1:-}"; shift || true; key=""; dry=0; nobranch=0; base=""
    while [ "$#" -gt 0 ]; do
      case "$1" in --ticket) key="$2"; shift ;; --dry-run) dry=1 ;; --no-branch) nobranch=1 ;; --base) base="$2"; shift ;; *) echo "unknown option $1" >&2; exit 2 ;; esac
      shift
    done
    [ -n "$pkg" ] && [ -n "$key" ] && [ -f "$PLAN" ] || { echo "usage: $0 apply <pkg> --ticket KEY [--dry-run] (after check)" >&2; exit 2; }
    dec="$(decision_of "$pkg")"; [ -n "$dec" ] || { echo "ERROR: $pkg is not in the plan" >&2; exit 2; }
    [ "$(jq -r .decision <<<"$dec")" = apply ] || { echo "REFUSED: $pkg is '$(jq -r .decision <<<"$dec")' in the plan, not 'apply'" >&2; exit 3; }
    slug="$(slug_of "$pkg")"; res="$APPLY_DIR/results/$slug.json"; mkdir -p "$APPLY_DIR/results" "$APPLY_DIR/logs"
    cd "$REPO_ROOT" || exit 2
    git diff --quiet -- composer.json composer.lock && git diff --cached --quiet -- composer.json composer.lock \
      || { echo "REFUSED: composer.json/composer.lock have uncommitted changes" >&2; exit 3; }
    orig_branch="$(git rev-parse --abbrev-ref HEAD)"
    steps="$APPLY_DIR/logs/$slug.steps"; : > "$steps"
    step() { # step <name> <ok|failed|non-exécuté|warning> <detail>
      jq -cn --arg n "$1" --arg s "$2" --arg d "$3" --arg t "$(now)" '{step:$n,status:$s,detail:$d,at:$t}' >> "$steps"; log "STEP $pkg $1 $2 $3"
    }
    branch="$orig_branch"
    if [ "$nobranch" = 0 ]; then
      if [ -z "$base" ]; then
        if [ "$(jq -r .before_merge <<<"$dec")" = true ]; then base="HEAD"; else
          prodname="$(jq -r '.branches.prod.name // empty' "$REPORT")"
          if git rev-parse --verify --quiet "origin/$prodname^{commit}" >/dev/null; then base="origin/$prodname"; else base="$prodname"; fi
        fi
      fi
      git switch -c "$key" "$base" >/dev/null 2>&1 || { echo "ERROR: cannot create branch $key from $base" >&2; exit 3; }
      branch="$key"; step branch ok "branche $key créée depuis $base"
    else
      step branch ok "branche courante conservée ($branch, lot)"
    fi
    emit implementing "$pkg : composer update ciblé" --ticket "$key" --branch "$branch"
    cp composer.lock "$APPLY_DIR/logs/$slug.lock.before"; cp composer.json "$APPLY_DIR/logs/$slug.json.before"
    target="$(jq -r .target <<<"$dec")"; ccmd="$(jq -r .command <<<"$dec")"
    wd=""; case "$ccmd" in *--with-dependencies*) wd="--with-dependencies" ;; esac
    fail() { # fail <step> <reason>: rollback, blocked, result, exit 7
      step "$1" failed "$2"
      git checkout -- composer.json composer.lock 2>/dev/null
      case " ${APPLY_COMPOSER_FLAGS:-} " in *" --no-install "*) rb="composer.json/composer.lock restaurés (vendor non touché : --no-install)" ;;
        *) factory_runtime composer install --no-interaction ${APPLY_COMPOSER_FLAGS:-} >"$APPLY_DIR/logs/$slug.rollback.log" 2>&1 \
             && rb="composer.json/composer.lock restaurés, vendor resynchronisé" || rb="composer.json/composer.lock restaurés ; composer install a échoué (voir logs/$slug.rollback.log)" ;; esac
      [ -z "$(git status --porcelain -- "$CONFIG_SYNC_DIR" 2>/dev/null)" ] || git checkout -- "$CONFIG_SYNC_DIR" 2>/dev/null
      step rollback ok "$rb"
      write_result blocked "$2"
      emit blocked "$pkg : échec à l'étape $1, rollback fait : $2" --ticket "$key" --branch "$branch" --level error
      ticket_update "BLOQUÉ (étape $1) : $2. Rollback : $rb." blocked
      echo "FAILED $pkg at $1: $2 (rolled back; branch $branch left for inspection)" >&2
      exit 7
    }
    write_result() { # write_result <status> <summary>
      jq -s --arg s "$1" --arg m "$2" --arg p "$pkg" --arg k "$key" --arg b "$branch" --arg t "$(now)" --argjson d "$dec" --argjson dry "$dry" \
        '{package:$p, ticket:$k, branch:$b, status:$s, summary:$m, finished_at:$t, dry_run:($dry==1), decision:$d, steps:.}' "$steps" > "$res"
    }
    ticket_update() { # ticket_update <text>: comment on the ticket (dry-run: written to a file, no Jira call)
      if [ "$dry" = 1 ]; then printf '%s\n\n' "$1" >> "$APPLY_DIR/dry-run/$slug/ticket-update.txt" 2>/dev/null || { mkdir -p "$APPLY_DIR/dry-run/$slug"; printf '%s\n\n' "$1" >> "$APPLY_DIR/dry-run/$slug/ticket-update.txt"; }
      else
        printf '%s' "$1" > "$APPLY_DIR/logs/$slug.comment.txt"
        bash "$HERE/jira.sh" "$key" comment "$APPLY_DIR/logs/$slug.comment.txt" >/dev/null 2>&1 || step ticket-update warning "commentaire Jira refusé"
        if [ "${2:-}" = blocked ]; then bash "$HERE/jira.sh" "$key" block >/dev/null 2>&1 || step ticket-update warning "passage en ${JIRA_STATUS_BLOCKED:-Blocked} impossible"; fi
      fi
    }
    # --- a. targeted composer update --------------------------------------------------------------------------------
    comp="$(jq -r '.composite.why // empty' <<<"$dec")"
    if [ -n "$comp" ]; then step composite ok "action composite ($ccmd) : le correctif de $pkg est bloqué par $comp ; le(s) parent(s) $(jq -r '.composite.parents | join(", ")' <<<"$dec") sont mis à jour avec lui, un seul ticket"
    elif [ -n "$wd" ]; then step with-dependencies ok "--with-dependencies parce que l'audit a vu des mises à jour collatérales obligatoires (voir le rapport)"; fi
    # shellcheck disable=SC2086
    upkgs="$(jq -r '(.composite.parents // []) + [.package] | join(" ")' <<<"$dec")"
    # approved widening of composer.json (`composer require ... -W` of the auditor): requirement edited WITHOUT resolving, the pinned update below resolves
    widen=(); while IFS= read -r w; do [ -n "$w" ] && widen+=("$w"); done < <(jq -r '(.widen // {}) | to_entries[] | .key + ":" + .value' <<<"$dec")
    if [ "${#widen[@]}" -gt 0 ]; then
      factory_runtime composer require --no-update --no-interaction "${widen[@]}" >"$APPLY_DIR/logs/$slug.widen.log" 2>&1 \
        || fail composer-update "élargissement de contrainte refusé par composer (${widen[*]}) : voir logs/$slug.widen.log"
      step widen ok "contrainte(s) de composer.json élargie(s), accord de l'utilisateur : ${widen[*]}"
    fi
    # lowest announced versions, not the latest allowed by the constraints (composer.json untouched by this)
    withs=(); while IFS= read -r w; do [ -n "$w" ] && withs+=(--with "$w"); done < <(jq -r '(.with // .composite.with // {}) | to_entries[] | .key + ":" + .value' <<<"$dec")
    [ "${#withs[@]}" = 0 ] || step with-constraint ok "versions épinglées sur les plus basses annoncées (composer.json intact) : ${withs[*]}"
    if ! factory_runtime composer update $upkgs $wd "${withs[@]}" --no-interaction ${APPLY_COMPOSER_FLAGS:-} >"$APPLY_DIR/logs/$slug.composer.log" 2>&1; then
      fail composer-update "composer update $pkg a échoué (voir logs/$slug.composer.log) : $(grep -m1 -iE 'problem|error|conflict|requires' "$APPLY_DIR/logs/$slug.composer.log" | head -c 200)"
    fi
    # --- b. local patches and constraints must be untouched ---------------------------------------------------------
    jres="$("${PY[@]}" jsondiff --plan "$PLAN" "$APPLY_DIR/logs/$slug.json.before" composer.json "$pkg")" \
      || fail patches "composer.json a été modifié au-delà de l'accord ($(jq -rc '.unexpected | join(", ")' <<<"$jres")) : stop, rien n'est contourné"
    changed="$("${PY[@]}" changed "$APPLY_DIR/logs/$slug.lock.before" composer.lock)"
    got="$(jq -r --arg p "$pkg" '.[] | select(.package == $p) | .to' <<<"$changed")"
    [ -n "$got" ] || fail composer-update "$pkg n'a pas changé de version dans composer.lock"
    [ "$(printf '%s\n%s\n' "${got#v}" "${target#v}" | sort -V | head -1)" = "${target#v}" ] \
      || fail composer-update "$pkg résolu en ${got#v}, en dessous de la cible de l'auditeur $target"
    others="$(jq -r --arg p "$pkg" '[.[] | select(.package != $p) | .package + " " + (.from // "-") + "->" + (.to // "-")] | join(", ")' <<<"$changed")"
    # collateral: what the auditor announced is applied; any difference found now (unannounced package, added/removed, other version) = stop and rollback
    cres="$("${PY[@]}" collateral --plan "$PLAN" "$APPLY_DIR/logs/$slug.lock.before" composer.lock "$pkg")" \
      || fail composer-update "collatéral non annoncé par l'auditeur (différence constatée à l'exécution) : $(jq -rc '.unexpected | map(.package + " " + .type + " " + (.from // "-") + "->" + (.to // "-") + (if .announced then " (annoncé : " + (.announced | join(", ")) + ")" else "" end)) | join(", ")' <<<"$cres")"
    step composer-update ok "$pkg -> ${got#v} (cible auditeur $target)${others:+ ; collatéral : $others}"
    patch_dir="${SECURITY_PATCHES_DIR:-patches}"
    git diff --quiet -- "$patch_dir" 2>/dev/null || fail patches "le dossier $patch_dir a changé"
    step patches ok "composer.json et $patch_dir inchangés (extra.patches non touché)"
    # --- c. updb, config export and diff ----------------------------------------------------------------------------
    if [ "${APPLY_SKIP_DRUSH:-0}" = 1 ]; then step drush "non-exécuté" "APPLY_SKIP_DRUSH=1 : updb et diff de config non lancés"
    else
      emit implementing "$pkg : drush updb et diff de config" --ticket "$key" --branch "$branch"
      out="$(bash "$HERE/drush-run.sh" updb -y 2>&1)" || fail drush-updb "drush updb a échoué : $(printf '%s' "$out" | head -c 300)"
      out="$(bash "$HERE/drush-run.sh" cex -y 2>&1)" || fail drush-cex "drush cex a échoué : $(printf '%s' "$out" | head -c 300)"
      cdiff="$(git status --porcelain -- "$CONFIG_SYNC_DIR")"
      if [ -n "$cdiff" ]; then
        step config-diff warning "diff de config INATTENDU après updb/cex (annulé, non commité) : $(printf '%s' "$cdiff" | tr '\n' ';' | head -c 400)"
        git checkout -- "$CONFIG_SYNC_DIR" 2>/dev/null; git clean -fdq -- "$CONFIG_SYNC_DIR" 2>/dev/null
      else step config-diff ok "aucun diff de config après updb/cex"; fi
      step drush ok "updb et cex terminés"
    fi
    # --- d. phpunit (scope: modules using the package, else the changed scope) + smoke --------------------------------
    if [ "${APPLY_SKIP_PHPUNIT:-0}" = 1 ]; then step phpunit "non-exécuté" "APPLY_SKIP_PHPUNIT=1 ou environnement de test indisponible"
    else
      emit reviewing "$pkg : phpunit" --ticket "$key" --branch "$branch"
      # only composer.lock changes: --changed would map it to no module. Default: the custom modules using the package; none -> the whole custom suite.
      scope="$("${PY[@]}" phpunit-scope --plan "$PLAN" --custom-dir "$CUSTOM_MODULES_DIR" "$pkg")" || fail phpunit "périmètre des tests introuvable dans le plan"
      mods="$(jq -r '.modules | join(" ")' <<<"$scope")"
      pcmd="bash $HERE/phpunit-all-custom.sh${mods:+ $mods}"
      if [ -n "${APPLY_PHPUNIT_CMD:-}" ]; then pcmd="$APPLY_PHPUNIT_CMD"; step phpunit-scope ok "APPLY_PHPUNIT_CMD remplace le périmètre par défaut"
      else step phpunit-scope ok "$(jq -r .why <<<"$scope")"; fi
      if out="$(bash -c "$pcmd" 2>&1)"; then step phpunit ok "$pcmd : $(printf '%s' "$out" | tail -3 | tr '\n' ' ' | head -c 300)"
      else fail phpunit "tests en échec ($pcmd) : $(printf '%s' "$out" | tail -5 | tr '\n' ' ' | head -c 400)"; fi
    fi
    if [ "${APPLY_SKIP_SMOKE:-0}" = 1 ] || [ -z "${LOCAL_SITE_URL:-}" ]; then step smoke "non-exécuté" "pas de site local joignable (APPLY_SKIP_SMOKE ou LOCAL_SITE_URL vide)"
    else
      bad=""; for pth in / ${SECURITY_SMOKE_PATHS:-}; do
        c="$(curl -sk -o /dev/null -m 20 -w '%{http_code}' "${LOCAL_SITE_URL%/}$pth" 2>/dev/null)"
        case "$c" in 2*|3*) ;; *) bad="$bad $pth($c)" ;; esac
      done
      [ -z "$bad" ] && step smoke ok "page d'accueil et SECURITY_SMOKE_PATHS répondent 2xx/3xx" || fail smoke "réponse en erreur :$bad"
    fi
    # --- e. re-audit --------------------------------------------------------------------------------------------------
    rj="$("${PY[@]}" reaudit --report "$REPORT" --repo "$REPO_ROOT" "$pkg")" || fail reaudit "l'avis est toujours dans composer audit : $(jq -rc '.remaining // .error' <<<"$rj")"
    step reaudit ok "composer audit : les avis de $pkg ont disparu (autres paquets encore concernés : $(jq -r '.other_advisories | join(", ")' <<<"$rj"))"
    # --- commit (composer files only) -----------------------------------------------------------------------------------
    title="$(jq -rn --arg f "$COMMIT_FORMAT" --arg k "$key" --arg m "update $pkg $(jq -r '.installed | to_entries | map(.value) | unique | join("/")' <<<"$dec") to ${got#v} (security)" '$f | gsub("\\{key\\}"; $k) | gsub("\\{type\\}"; "fix") | gsub("\\{message\\}"; $m)')"
    bypass="$(jq -r '.bypass.text // empty' <<<"$dec")"
    git add composer.json composer.lock
    advs="$(jq -r --arg p "$pkg" '.actions[] | select(.package == $p) | .advisories | map(.id) | join(", ")' "$REPORT")"
    git commit -q -m "$title" -m "Advisories: $advs. Re-audited with composer audit: gone.${bypass:+
$bypass}${APPLY_COMMIT_TRAILER:+

$APPLY_COMMIT_TRAILER}" || fail commit "git commit a échoué"
    step commit ok "$title ($(git rev-parse --short HEAD))"
    write_result applied "$pkg -> ${got#v}, avis disparu"
    emit committed "$pkg : appliqué et ré-audité, commit $(git rev-parse --short HEAD)" --ticket "$key" --branch "$branch"
    summary="$(jq -r '.steps[] | "- " + .step + " : " + .status + " : " + .detail' "$res")"
    ticket_update "Appliqué : $pkg -> ${got#v}. Ré-audit : l'avis a disparu de composer audit.${bypass:+ CONTOURNEMENT : $bypass.}
$summary
Branche : $branch. Lien de la MR : à l'ouverture du lot (un seul push final)."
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
    if [ "$dry" = 1 ]; then printf 'BLOQUÉ : %s\n' "$reason" >> "$APPLY_DIR/dry-run/$slug/ticket-update.txt"
    else
      printf 'BLOQUÉ : %s' "$reason" > "$APPLY_DIR/logs-$slug.comment.txt"
      bash "$HERE/jira.sh" "$key" comment "$APPLY_DIR/logs-$slug.comment.txt" >/dev/null 2>&1 || echo "WARN: Jira comment failed" >&2
      bash "$HERE/jira.sh" "$key" block >/dev/null 2>&1 || echo "WARN: transition to ${JIRA_STATUS_BLOCKED:-Blocked} failed" >&2
    fi
    emit blocked "$pkg : $reason" --ticket "$key" --level warn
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

  *) sed -n '3,22p' "${BASH_SOURCE[0]}" >&2; exit 2 ;;
esac
