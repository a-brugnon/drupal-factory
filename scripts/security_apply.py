#!/usr/bin/env python3
"""Applicator of the security updates recommended by /drupal-factory:module-security-audit (stdlib only).

Deterministic parts only (no LLM, no Jira call, no composer update): the orchestration lives in security-apply.sh and in
commands/module-security-apply.md. Subcommands:

  check     report freshness (composer.lock hash against the verdict) + selection of the actions -> plan.json
  usage     fresh search of the direct usages of a package in the custom code (reuses the auditor's Branch.usage)
  ticket    Jira ticket payload (parent set at creation) + merge request text of one action, written to files
  reaudit   composer audit on the working tree: did the advisories of the action disappear?
  changed   packages whose version changed between two composer.lock files (collateral updates)

Plan decisions (one per action of the report):
  apply          to be applied (flag `bypass` set when the verdict alone would not select it)
  skip           not selected (level not in SECURITY_APPLY_LEVELS, ignored, no flag)
  blocked        cannot be applied: fix blocked by a constraint, local patch, no fix version (never silently worked around)
  awaiting-user  an impact was detected (usage of the package in the custom code on a major jump, or a constraint change):
                 the exact question is in `question`; answer with --approve <vendor/pkg>
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import security_audit as sa  # noqa: E402  (the auditor: grid, Branch, composer audit, versions)

DEFAULT_LEVELS = ("maintenant", "demain")
EXIT_STALE = 4
EXIT_NO_REPORT = 5


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------------------------------------------
# Freshness
# ---------------------------------------------------------------------------------------------------------------
def report_lock_hash(report):
    """Hash of the composer.lock the verdicts were computed on: the current branch, else the production one."""
    br = report.get("branches") or {}
    for role in ("current", "prod"):
        if role in br:
            return br[role]["lock_sha256"], role
    return None, None


def freshness(report, lock_path):
    """('fresh'|'stale'|'no-lock', message)."""
    want, role = report_lock_hash(report)
    p = Path(lock_path)
    if want is None or not p.exists():
        return "no-lock", f"composer.lock ou hash du verdict introuvable ({lock_path})"
    have = sa.sha(p.read_text())
    if have != want:
        return "stale", (f"le composer.lock de l'arbre de travail ({have[:12]}) n'est plus celui du verdict "
                         f"({want[:12]}, branche {role}) : le rapport est périmé")
    return "fresh", f"composer.lock {have[:12]} identique à celui du verdict (branche {role})"


# ---------------------------------------------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------------------------------------------
def parse_levels(raw, grid_levels):
    levels = [x.strip() for x in (raw or "").replace(";", ",").split(",") if x.strip()] or list(DEFAULT_LEVELS)
    bad = [x for x in levels if x not in grid_levels]
    if bad:
        raise ValueError(f"SECURITY_APPLY_LEVELS: niveau inconnu {bad} (niveaux de la grille : {', '.join(grid_levels)})")
    return levels


def usage_of(action):
    """Direct usages of the package in the custom code, from the report: (hit_count, files, config objects)."""
    hits, files, conf = 0, set(), set()
    for u in ((action.get("triage") or {}).get("custom_usage") or {}).values():
        hits += u.get("hit_count", 0)
        files.update(u.get("files") or [])
        conf.update(u.get("config_objects") or [])
    return {"hit_count": hits, "files": sorted(files), "config_objects": sorted(conf)}


def blockers_of(action):
    out = []
    for b in action.get("blocked_by") or []:
        if isinstance(b, dict) and "by" in b:
            out.append({"branch": b.get("branch", "*"), **{k: v for k, v in b.items() if k != "branch"}})
    for role, pb in (action.get("per_branch") or {}).items():
        for b in pb.get("blocked_by") or []:
            if not any((o["by"], o.get("version"), o["constraint"]) == (b["by"], b.get("version"), b["constraint"]) for o in out):
                out.append({"branch": role, **b})
    return out


def unblock_packages(action, blockers):
    """Blocking parent packages to update together with the vulnerable one. Auditor field `unblock_with` when present
    (list of names or of {package: ...}; an empty list = no known way out); fallback: the packages named in blocked_by."""
    if "unblock_with" in action:
        out = [u if isinstance(u, str) else (u.get("package") or u.get("name")) for u in (action.get("unblock_with") or [])]
    else:
        out = [b["by"] for b in blockers]
    return sorted({x for x in out if x and re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", x) and x != action["package"]})


def unblock_pins(action):
    """Temporary composer constraints (`composer update --with pkg:constraint`, composer.json untouched) for the parents the auditor
    gave with a version: the lowest compatible one, not the latest. {package: constraint}."""
    pins = {}
    for u in action.get("unblock_with") or []:
        if isinstance(u, dict):
            name = u.get("package") or u.get("name")
            ver = u.get("constraint") or u.get("version") or u.get("target")
            if name and ver:
                pins[name] = ver if re.search(r"[~^*<>|, ]", ver) else "~" + ver.lstrip("v") + ("" if ver.count(".") >= 2 else ".0")
    return pins


def composite_command(action, parents):
    cmd = action.get("command") or ""
    if all(p in cmd.split() for p in parents) and "--with-dependencies" in cmd:
        return cmd
    return "composer update " + " ".join(list(parents) + [action["package"]]) + " --with-dependencies"


def patches_of(action):
    t = action.get("triage") or {}
    found = []
    for role, lst in (t.get("patches") or {}).items():
        found += [dict(p, package=action["package"], branch=role) for p in lst]
    for pkg, lst in (t.get("collateral_patches") or {}).items():
        found += [dict(p, package=pkg, branch="collateral") for p in lst]
    return found


def decide(action, grid, levels, force, all_flag, approved, usage_fn=None):
    """One decision for one action. Pure: everything it needs is in its arguments."""
    pkg, verdict = action["package"], action["verdict"]
    usage_fn = usage_fn or (lambda act, package=None: usage_of(act))
    level, label = verdict["level"], verdict.get("label") or grid["labels_fr"].get(verdict["level"], verdict["level"])
    d = {"id": action["id"], "package": pkg, "level": level, "label": label, "installed": action.get("installed"),
         "target": action.get("target"), "jump": action.get("jump"), "command": action.get("command"), "branches": action.get("branches"),
         "before_merge": bool(action.get("before_merge")), "dev": bool(action.get("dev")), "decision": "apply", "bypass": None,
         "reasons": [], "impact": None, "question": None, "proof": None}
    forced = pkg in force or all_flag
    selected = level in levels and not action.get("ignored")
    if not selected:
        why = (f"ignoré par la configuration ({action['ignored']})" if action.get("ignored")
               else f"niveau « {label} » hors de SECURITY_APPLY_LEVELS ({','.join(levels)})")
        if not forced:
            d.update(decision="skip", reasons=[why + " ; contournement possible : --force " + pkg + " ou --all"])
            return d
        via = f"--force {pkg}" if pkg in force else "--all"
        d["bypass"] = {"verdict": label, "level": level, "flag": via,
                       "text": f"appliqué malgré le verdict {label}, raison : flag {via}"}
        d["reasons"].append(why + f" ; contourné par {via}")
    # Hard stops, never worked around by editing composer.json
    patches = patches_of(action)
    if patches:
        d.update(decision="blocked", impact={"kind": "patch-local", "patches": patches})
        d["reasons"].append("patch local sur le paquet ou une mise à jour collatérale : stop, signalé, jamais contourné ("
                            + ", ".join(sorted({p["path"] for p in patches})) + ")")
        return d
    if not action.get("target"):
        d.update(decision="blocked", impact={"kind": "no-fix"})
        d["reasons"].append("aucune version corrective connue pour ce paquet")
        return d
    blockers = blockers_of(action)
    parents = []
    if blockers:
        parents = unblock_packages(action, blockers)
        txt = "; ".join(f"{b['by']}" + (f" {b['version']}" if b.get("version") else "") + f" exige {b['constraint']}" for b in blockers)
        d["impact"] = {"kind": "fix-blocked", "constraints": blockers}
        if not parents:
            d["decision"] = "blocked"
            d["reasons"].append(f"correctif {action['target']} bloqué par une contrainte ({txt}) et aucun paquet parent débloquant n'est connu : "
                                "pas résolu en éditant composer.json ; ticket de suivi")
            return d
        # composite action: the blocking parent(s) and the vulnerable package are updated together, one ticket
        d["composite"] = {"parents": parents, "blocked_by": blockers, "why": txt,
                          "command": composite_command(action, parents), "with": unblock_pins(action)}
        d["command"] = d["composite"]["command"]
        d["reasons"].append(f"action composite : {', '.join(parents)} est mis à jour avec {pkg} car {txt}")
    # Impact rule: major jump (of the package or of its blocking parent) with a direct usage, or a local patch on a parent
    for par in parents:
        pp = [x for x in (usage_fn(action, par).get("patches") or [])]
        if pp:
            d.update(decision="blocked", impact={"kind": "patch-local", "patches": pp})
            d["reasons"].append(f"patch local sur le paquet parent {par} : stop, signalé, jamais contourné")
            return d
    if action.get("jump") == "majeur" or parents:
        u = usage_fn(action)
        for par in parents:
            up = usage_fn(action, par)
            u = {"hit_count": u["hit_count"] + up["hit_count"], "files": sorted(set(u["files"]) | set(up["files"])),
                 "config_objects": sorted(set(u["config_objects"]) | set(up["config_objects"]))}
        if action.get("jump") != "majeur":
            pass  # a minor/patch update with a composite parent: parent jump is not known offline, usage alone does not block
        elif u["hit_count"] > 0 or u["config_objects"]:
            d["impact"] = {"kind": "major-with-usage", "usage": u}
            d["question"] = (f"Saut majeur {pkg} {_inst(action)} -> {action['target']}" + (f" (avec {', '.join(parents)})" if parents else "")
                             + f" : {u['hit_count']} usage(s) direct(s) dans le code custom "
                             f"({', '.join(u['files'][:6]) or 'config seulement'}"
                             + (f" ; config : {', '.join(u['config_objects'][:4])}" if u["config_objects"] else "")
                             + f"). Appliquer quand même ? Réponse : --approve {pkg}")
            if pkg not in approved:
                d["decision"] = "awaiting-user"
                d["reasons"].append("saut majeur avec usage direct de l'API du paquet : accord demandé")
                return d
            d["answered_question"], d["question"] = d["question"], None
            d["reasons"].append("saut majeur avec usage direct, approuvé par l'utilisateur")
        if action.get("jump") == "majeur" and not (u["hit_count"] > 0 or u["config_objects"]):
            d["proof"] = {"kind": "major-without-usage", "usage": u,
                          "text": "saut majeur sans usage direct dans le code custom (aucune occurrence du namespace/module"
                                  + (f" de {pkg} ni de {', '.join(parents)}" if parents else "")
                                  + " dans les chemins analysés) et sans patch local : appliqué sans demander"}
            d["reasons"].append(d["proof"]["text"])
    d["reasons"].append(f"{pkg} {_inst(action)} -> {action['target']} ({action.get('jump')})")
    return d


def _inst(action):
    return "/".join(sorted({str(v) for v in (action.get("installed") or {}).values()})) or "?"


def select(report, grid, levels, force=(), all_flag=False, approved=(), usage_fn=None):
    force, approved = set(force), set(approved)
    known = {a["package"] for a in report["actions"]}
    unknown = sorted(p for p in force | approved if p not in known)
    decisions = [decide(a, grid, levels, force, all_flag, approved, usage_fn) for a in report["actions"]]
    return {"unknown_packages": unknown, "decisions": decisions}


# ---------------------------------------------------------------------------------------------------------------
# Ticket and merge request text
# ---------------------------------------------------------------------------------------------------------------
def ticket_title(action):
    return f"Mise à jour sécurité : {action['package']} {_inst(action)} → {action['target']}"


def _bullets(items):
    return [f"- {x}" for x in items]


def description_lines(action, decision, report):
    v = action["verdict"]
    lines = [f"Verdict de l'auditeur : {decision['label']} ({decision['level']})"
             + (" [provisoire]" if v.get("provisional") else ""), "", "Avis de sécurité :"]
    for a in action.get("advisories", []):
        cve = f" ({a['cve']})" if a.get("cve") else ""
        lines.append(f"- {a['id']}{cve} : {a['title']} [{a.get('severity')}] {a.get('link') or ''}".rstrip())
    lines += ["", "Raisons du verdict :"]
    lines += _bullets([r if isinstance(r, str) else r.get("text", json.dumps(r, ensure_ascii=False)) for r in v.get("reasons", [])][:12])
    proofs = v.get("evidence") or []
    if proofs:
        lines += ["", "Preuves de l'auditeur :"]
        lines += _bullets([(f"{p.get('kind', '')} : {p.get('detail', '')}" if isinstance(p, dict) else str(p)) for p in proofs][:12])
    lines += ["", f"Branches concernées : {', '.join(action.get('branches') or [])}"
              + (" (présent seulement sur la branche courante : à corriger avant merge)" if action.get("before_merge") else ""),
              f"Commande : {decision.get('command')}"]
    if decision.get("proof"):
        lines += ["", "Saut majeur sans impact : " + decision["proof"]["text"]]
    if decision.get("bypass"):
        lines += ["", "CONTOURNEMENT : " + decision["bypass"]["text"]]
    lines += ["", "Rapport d'audit : " + (report.get("generated_at") or "?") + " ; lock " + (report_lock_hash(report)[0] or "?")[:12]]
    return lines


def adf(lines):
    """Plain lines -> Atlassian Document Format (paragraphs; '- ' lines become one bullet list)."""
    content, bullets = [], []

    def flush():
        if bullets:
            content.append({"type": "bulletList", "content": [
                {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": b}]}]} for b in bullets]})
            bullets.clear()
    for ln in lines:
        if ln.startswith("- "):
            bullets.append(ln[2:])
            continue
        flush()
        if ln.strip():
            content.append({"type": "paragraph", "content": [{"type": "text", "text": ln}]})
    flush()
    return {"type": "doc", "version": 1, "content": content or [{"type": "paragraph", "content": []}]}


def jira_payload(action, decision, report, epic, project_key, issue_type, labels):
    """The parent is part of the creation payload, never set afterwards."""
    fields = {"project": {"key": project_key}, "parent": {"key": epic}, "issuetype": {"name": issue_type},
              "summary": ticket_title(action), "description": adf(description_lines(action, decision, report))}
    if labels:
        fields["labels"] = labels
    return {"fields": fields}


def commit_message(fmt, key, action):
    msg = f"update {action['package']} {_inst(action)} to {action['target']} (security)"
    return fmt.replace("{key}", key).replace("{type}", "fix").replace("{message}", msg)


def mr_text(action, decision, key, result=None):
    title = commit_message("[{key}] {type}:{message}", key, action)
    body = [f"Ticket : {key}", ""] + description_lines(action, decision, {"generated_at": None, "branches": {}})[:-2]
    if result:
        body += ["", "Résultat de l'application :"] + _bullets(result)
    return title, "\n".join(body) + "\n"


# ---------------------------------------------------------------------------------------------------------------
# Re-audit and collateral
# ---------------------------------------------------------------------------------------------------------------
def reaudit(repo, pkg, advisory_ids, audit_fn=None):
    """Did the advisories of the action disappear from `composer audit` on the working tree?"""
    root = Path(repo)
    files = {n: (root / n).read_text() for n in ("composer.json", "composer.lock")}
    audit, err = (audit_fn or sa.run_composer_audit)(files)
    if audit is None:
        return {"ok": False, "error": err, "remaining": []}
    grid = sa.load_grid()
    remaining = [a["id"] for a in sa.parse_advisories(grid, audit).get(pkg, []) if a["id"] in set(advisory_ids)]
    return {"ok": not remaining, "error": None, "remaining": remaining,
            "other_advisories": sorted(p for p in sa.parse_advisories(grid, audit) if p != pkg)}


def lock_versions(text):
    d = json.loads(text)
    return {p["name"]: p["version"] for k in ("packages", "packages-dev") for p in d.get(k, [])}


def changed_packages(before_text, after_text):
    b, a = lock_versions(before_text), lock_versions(after_text)
    return [{"package": n, "from": b.get(n), "to": a.get(n)} for n in sorted(set(a) | set(b)) if a.get(n) != b.get(n)]


# ---------------------------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------------------------
def env_cfg():
    return sa.load_cfg()


def load_report(path):
    return json.loads(Path(path).read_text())


def find_action(report, pkg):
    for a in report["actions"]:
        if a["package"] == pkg:
            return a
    return None


def fresh_usage_fn(cfg):
    """Usage computed now on HEAD by the auditor's own code (not read from the report): the proof of (non) usage."""
    repo = cfg["repo"]
    grid = sa.load_grid(cfg["grid_file"] or None)
    rc, rev = sa.git(repo, "rev-parse", "HEAD")
    branch = sa.Branch("current", "HEAD", rev, sa.GitSource(repo, rev), {}, cfg, grid)

    def fn(action, package=None):
        name = package or action["package"]
        u = branch.usage(name)
        return {"package": name, "hit_count": u["hit_count"], "files": u["files"], "config_objects": u["config_objects"], "patterns": u["patterns"],
                "hits": [list(h) for h in u["hits"]], "patches": [dict(x, package=name) for x in branch.patches(name)] if package else []}
    return fn


def cmd_check(a):
    cfg = env_cfg()
    grid = sa.load_grid(cfg["grid_file"] or None)
    rp = Path(a.report)
    if not rp.exists():
        print(f"NO-REPORT: {rp} absent : lancer /drupal-factory:module-security-audit d'abord", file=sys.stderr)
        return EXIT_NO_REPORT
    report = load_report(rp)
    state, msg = freshness(report, Path(cfg["repo"]) / "composer.lock")
    print(f"freshness: {state} : {msg}")
    if state != "fresh":
        return EXIT_STALE
    try:
        levels = parse_levels(a.levels or os.environ.get("SECURITY_APPLY_LEVELS"), grid["levels"])
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    usage_fn = fresh_usage_fn(cfg) if not a.report_usage else None
    plan = select(report, grid, levels, a.force, a.all, a.approve, usage_fn)
    plan.update(generated_at=now_iso(), levels=levels, report_generated_at=report.get("generated_at"), force=a.force, all=a.all,
                approved=a.approve, interactive=not a.non_interactive)
    if plan["unknown_packages"]:
        print("ERROR: paquet(s) absent(s) du rapport : " + ", ".join(plan["unknown_packages"]), file=sys.stderr)
        return 2
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n")
    for d in plan["decisions"]:
        extra = f"  [{d['bypass']['text']}]" if d["bypass"] else ""
        print(f"  {d['decision']:<13} {d['label']:<18} {d['package']:<30} {d['reasons'][-1] if d['reasons'] else ''}{extra}")
        if d["question"]:
            print(f"                QUESTION: {d['question']}")
    print(f"plan: {a.out}")
    return 0


def cmd_usage(a):
    cfg = env_cfg()
    report = load_report(a.report)
    act = find_action(report, a.package)
    if not act:
        print(f"ERROR: {a.package} absent du rapport", file=sys.stderr)
        return 2
    print(json.dumps(fresh_usage_fn(cfg)(act), indent=2, ensure_ascii=False))
    return 0


def cmd_ticket(a):
    cfg = env_cfg()
    grid = sa.load_grid(cfg["grid_file"] or None)
    report = load_report(a.report)
    plan = json.loads(Path(a.plan).read_text())
    act = find_action(report, a.package)
    dec = next((d for d in plan["decisions"] if d["package"] == a.package), None)
    if not act or not dec:
        print(f"ERROR: {a.package} absent du rapport ou du plan", file=sys.stderr)
        return 2
    epic = cfg.get("security_epic")
    if not epic:
        print("ERROR: SECURITY_EPIC absent du profil : demander l'epic de sécurité à l'utilisateur (le ticket est toujours créé dans un epic)", file=sys.stderr)
        return 6
    project_key = os.environ.get("JIRA_PROJECT_KEY") or epic.rsplit("-", 1)[0]
    labels = [x for x in (os.environ.get("SECURITY_TICKET_LABELS", "security")).replace(",", " ").split() if x]
    payload = jira_payload(act, dec, report, epic, project_key, os.environ.get("SECURITY_ISSUE_TYPE") or "Task", labels)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "jira-payload.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    key = a.key or "(clé attribuée par Jira)"
    title, body = mr_text(act, dec, key)
    (out / "mr-title.txt").write_text(title + "\n")
    (out / "mr-description.md").write_text(body)
    print(str(out / "jira-payload.json"))
    return 0


def cmd_reaudit(a):
    report = load_report(a.report)
    act = find_action(report, a.package)
    if not act:
        print(f"ERROR: {a.package} absent du rapport", file=sys.stderr)
        return 2
    res = reaudit(a.repo, a.package, [x["id"] for x in act["advisories"]])
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["ok"] else 1


def cmd_changed(a):
    print(json.dumps(changed_packages(Path(a.before).read_text(), Path(a.after).read_text()), ensure_ascii=False))
    return 0


def cmd_report(a):
    """Test report of the run (templates/test-report.md layout) + the batch merge request text."""
    plan = json.loads(Path(a.plan).read_text())
    results = [json.loads(p.read_text()) for p in sorted(Path(a.results).glob("*.json"))] if Path(a.results).is_dir() else []
    by_pkg = {r["package"]: r for r in results}
    applied = [r for r in results if r["status"] == "applied"]
    bad = [r for r in results if r["status"] != "applied"]
    waiting = [d for d in plan["decisions"] if d["decision"] == "awaiting-user"]
    bypass = [d for d in plan["decisions"] if d.get("bypass")]
    dry = any(r.get("dry_run") for r in results)
    not_run = sorted({f"{r['package']} : {st['step']} : {st['detail']}" for r in results for st in r.get("steps", []) if st["status"] == "non-exécuté"})
    branches = sorted({r["branch"] for r in applied})
    L = [f"# Test report security-apply", "",
         f"> {len(applied)} action(s) appliquée(s) sur {len(plan['decisions'])} · {len(bypass)} contournement(s) · {len(waiting)} en attente de l'utilisateur · "
         f"{len(not_run)} point(s) non vérifié(s)" + (" · MODE DRY-RUN : aucun appel Jira/GitLab, aucun push" if dry else ""), "",
         "## 1. Before you test", "",
         f"- **Branch:** {', '.join('`'+b+'`' for b in branches) or 'none'}; **merge request:** " + ("prévue, non ouverte (dry-run)" if dry else "à l'ouverture, un seul push final"),
         "- **Merge and deploy order:** one merge request per batch; no merge done by the applicator",
         "- **Environment:** `composer install`, `drush updb -y`, `drush cim -y`, `drush cr`",
         f"- **Rapport d'audit:** généré {plan.get('report_generated_at')}; niveaux appliqués {', '.join(plan['levels'])}", "",
         "## 2. Checks to run", ""]
    for r in applied:
        d = r["decision"]
        L += [f"### {r['ticket']} — {r['package']} {_inst(d)} → {d['target']}", "",
              f"- [ ] `composer audit` ne liste plus les avis de `{r['package']}`", "  - Expected: aucun avis pour ce paquet", "  - Source: ré-audit de l'applicateur",
              "- [ ] Page d'accueil et une route du module/paquet répondent", "  - Expected: 2xx",
              "  - Source: " + ("smoke test de l'applicateur" if any(s["step"] == "smoke" and s["status"] == "ok" for s in r["steps"]) else "not run: smoke non exécuté"), ""]
    L += ["## 3. Decisions to confirm", "", "| Ref | Point | Choice made | Alternative | Risk | How to reverse |", "|-----|-------|-------------|-------------|------|----------------|"]
    n = 0
    for d in plan["decisions"]:
        if d.get("bypass") and by_pkg.get(d["package"], {}).get("status") == "applied":
            n += 1
            L.append(f"| D{n} | {d['package']} : {d['bypass']['text']} | appliqué | attendre le niveau voulu | Medium | `git revert` du commit de la branche |")
        if d.get("proof") and by_pkg.get(d["package"], {}).get("status") == "applied":
            n += 1
            L.append(f"| D{n} | {d['package']} saut majeur | appliqué sans demander : {d['proof']['text']} | demander | Low | `git revert` |")
    if n == 0:
        L.append("| - | aucune décision | | | | |")
    L += ["", "## 4. Not verified", ""]
    L += [f"- {x}" for x in not_run] or ["- (rien d'omis par l'applicateur)"]
    L += [f"- {d['package']} : en attente de l'utilisateur : {d['question']}" for d in waiting]
    L += ["", "## 5. Blocked or failed tickets", ""]
    L += [f"- {r['ticket']} {r['package']} : {r['status']} : {r['summary']}" for r in bad] or ["- none"]
    L += [f"- {d['package']} ({d['decision']}) : {d['reasons'][-1] if d['reasons'] else ''}" for d in plan["decisions"] if d["decision"] == "blocked" and d["package"] not in by_pkg]
    L += [""]
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L))
    # merge request of the batch (one push at the end)
    mr_dir = Path(a.dry_run_dir).parent
    title = (f"[{applied[0]['ticket']}] fix:security updates ({len(applied)} package(s))" if len(applied) > 1 else
             (f"[{applied[0]['ticket']}] fix:update {applied[0]['package']} to {applied[0]['decision']['target']} (security)" if applied else "Security updates"))
    body = ["Mises à jour de sécurité appliquées par /drupal-factory:module-security-apply", ""]
    for r in applied:
        body.append(f"- {r['ticket']} : {r['package']} {_inst(r['decision'])} -> {r['decision']['target']} : ré-audit ok" +
                    (f" ; CONTOURNEMENT : {r['decision']['bypass']['text']}" if r["decision"].get("bypass") else ""))
    body += ["", "Étapes non exécutées : " + (" | ".join(not_run) or "aucune"), "", "Rapport de test : " + str(out)]
    (mr_dir / "mr-title.txt").write_text(title + "\n")
    (mr_dir / "mr-description.md").write_text("\n".join(body) + "\n")
    print(str(out))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--report", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--levels")
    c.add_argument("--force", action="append", default=[])
    c.add_argument("--approve", action="append", default=[])
    c.add_argument("--all", action="store_true")
    c.add_argument("--non-interactive", action="store_true")
    c.add_argument("--report-usage", action="store_true", help="use the usages stored in the report instead of a fresh search")
    c.set_defaults(fn=cmd_check)
    u = sub.add_parser("usage")
    u.add_argument("--report", required=True)
    u.add_argument("package")
    u.set_defaults(fn=cmd_usage)
    t = sub.add_parser("ticket")
    t.add_argument("--report", required=True)
    t.add_argument("--plan", required=True)
    t.add_argument("--out", required=True)
    t.add_argument("--key")
    t.add_argument("package")
    t.set_defaults(fn=cmd_ticket)
    r = sub.add_parser("reaudit")
    r.add_argument("--report", required=True)
    r.add_argument("--repo", required=True)
    r.add_argument("package")
    r.set_defaults(fn=cmd_reaudit)
    ch = sub.add_parser("changed")
    ch.add_argument("before")
    ch.add_argument("after")
    ch.set_defaults(fn=cmd_changed)
    rp = sub.add_parser("report")
    rp.add_argument("--plan", required=True)
    rp.add_argument("--results", required=True)
    rp.add_argument("--out", required=True)
    rp.add_argument("--dry-run-dir", required=True)
    rp.set_defaults(fn=cmd_report)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
