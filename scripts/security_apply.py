#!/usr/bin/env python3
"""Applicator of the security updates recommended by /drupal-factory:module-security-audit (stdlib only).

Deterministic parts only (no LLM, no Jira call, no composer update): the orchestration lives in security-apply.sh and in
commands/module-security-apply.md. Subcommands:

  check     report freshness (composer.lock hash against the verdict) + selection of the actions -> plan.json
  usage     fresh search of the direct usages of a package in the custom code (reuses the auditor's Branch.usage)
  ticket    Jira ticket payload (parent set at creation) + merge request text of one action, written to files
  reaudit   composer audit on the working tree: did the advisories of the action disappear?
  changed   packages whose version changed between two composer.lock files (collateral updates)
  collateral compare the lock changes of a run with what the auditor announced (any difference = stop and rollback)
  jsondiff  which requirements of composer.json changed (only a constraint widening that was approved may change it)
  phpunit-scope  modules to test for an action (the custom modules using the package, else the whole custom suite)

Plan decisions (one per action of the report):
  apply          to be applied (flag `bypass` set when the verdict alone would not select it)
  skip           not selected (level not in SECURITY_APPLY_LEVELS, ignored, no flag)
  blocked        cannot be applied: fix blocked by a constraint, local patch, no fix version (never silently worked around)
  awaiting-user  an impact was detected (usage of the package in the custom code on a major jump, a constraint widening of
                 composer.json (`composer require ... -W` in the auditor's command), a collateral package ADDED, REMOVED,
                 DOWNGRADED or with a major jump): the exact question is in `question`; answer with --approve <vendor/pkg>

Schema consumed (the auditor's, see report.json): action.packages, composite, blocked_by [{by, version, constraint}],
unblock_with [{package, installed, version, constraint, jump, root_allows, validated_by_dry_run, branches, ...}],
unresolved_blockers, pins {package: constraint} (the lowest corrective versions its simulation validated), pin_failed,
collateral [{package, type: installed|upgraded|downgraded|removed, from, to, jump, major, branches}], command.
Tolerant fallback: `unblock_with` as a list of names or of {package|name, version|constraint}; no `pins` -> derived from them;
no `collateral` -> per_branch[*].collateral_updates read as upgrades.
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


def _pin(ver):
    """`1.5.0` / `v1.5.0` -> `~1.5.0` (the lowest corrective line); a real constraint (^1.5, >=1.5 <2) is kept as given."""
    ver = str(ver).strip()
    if re.search(r"[~^*<>|, ]", ver):
        return ver
    v = ver.lstrip("v")
    return "~" + v + ".0" * max(0, 3 - (v.count(".") + 1))


def pins_of(action):
    """Temporary composer constraints (`composer update ... --with pkg:constraint`, composer.json untouched): the LOWEST version the
    auditor announces, never the latest the constraints allow (composer would pick 4.3.1 for a 4.2.10 fix, smtp 1.6.0 for 1.5.0).
    The auditor's `pins` are used as given, an empty dict included (its pinned simulation failed: the announced one is unpinned).
    Fallback (older report): the `version` of every `unblock_with` entry (its `constraint` only when no version) + ~target of the package."""
    if isinstance(action.get("pins"), dict):
        return dict(action["pins"])
    pins = {}
    for u in action.get("unblock_with") or []:
        if isinstance(u, dict):
            name = u.get("package") or u.get("name")
            ver = u.get("version") or u.get("target") or u.get("constraint")
            if name and ver:
                pins[name] = _pin(ver)
    if action.get("target"):
        pins[action["package"]] = _pin(action["target"])
    return pins


def widening_of(action):
    """Constraint widening of composer.json: {package: constraint} when the auditor's command starts with `composer require ... -W`
    (an unblock_with entry has root_allows False). It changes the project's own constraints: an impact, never applied without --approve."""
    out = {}
    m = re.match(r"\s*composer require\s+(.+?)\s+-W\b", action.get("command") or "")
    if m:
        for tok in m.group(1).split():
            if ":" in tok and not tok.startswith("-"):
                name, con = tok.split(":", 1)
                out[name] = con
    for u in action.get("unblock_with") or []:
        if isinstance(u, dict) and u.get("root_allows") is False:
            name = u.get("package") or u.get("name")
            out.setdefault(name, u.get("constraint") or _pin(u.get("version")))
    return out


def collateral_of(action):
    """What the auditor announces besides the action's own packages: [{package, type, from, to, jump, major}]."""
    out = [dict(c) for c in action.get("collateral") or []]
    if not out and "collateral" not in action:  # older report: per_branch collateral_updates (upgrades only)
        seen = set()
        for pb in (action.get("per_branch") or {}).values():
            for c in pb.get("collateral_updates") or []:
                key = (c.get("package"), c.get("from"), c.get("to"))
                if key not in seen:
                    seen.add(key)
                    jump = sa.jump_kind(c.get("from"), c.get("to"))
                    out.append({"package": c["package"], "type": "upgraded", "from": c.get("from"), "to": c.get("to"), "jump": jump, "major": jump == "majeur"})
    return out


COLLATERAL_FR = {"installed": "ajouté", "upgraded": "mis à jour", "downgraded": "rétrogradé", "removed": "retiré"}


def collateral_text(c):
    v = {"installed": f"{c.get('to')}", "removed": f"{c.get('from')}"}.get(c["type"], f"{c.get('from')} -> {c.get('to')}")
    return f"{c['package']} {COLLATERAL_FR.get(c['type'], c['type'])} ({v})" + (", saut majeur" if c.get("major") else "")


def _ver(v):
    return None if v is None else str(v).lstrip("v")


def compare_collateral(own, announced, changed):
    """Differences between the lock changes of a run (`changed`: [{package, from, to}]) and the auditor's announcement.
    `own`: the packages of the action (vulnerable one + parents), free to move. Anything else must be announced, with the same effect
    (type and resulting version): an unannounced package, a different version or a different effect = a difference found at run time."""
    ann = {}
    for c in announced:
        ann.setdefault(c["package"], []).append(c)
    unexpected = []
    for ch in changed:
        name = ch["package"]
        if name in own:
            continue
        typ = "installed" if ch["from"] is None else ("removed" if ch["to"] is None else
                                                       ("downgraded" if (sa.vcmp(ch["to"], ch["from"]) or 0) < 0 else "upgraded"))
        if not any(a["type"] == typ and _ver(a.get("to")) == _ver(ch["to"]) for a in ann.get(name, [])):
            known = ann.get(name)
            unexpected.append({"package": name, "type": typ, "from": ch["from"], "to": ch["to"],
                               "announced": [collateral_text(a) for a in known] if known else None})
    missing = sorted(n for n in ann if n not in own and not any(c["package"] == n for c in changed))
    return {"unexpected": unexpected, "missing": missing}


def phpunit_scope(decision, custom_dir):
    """Which tests when only composer.lock changes: the custom modules whose code uses the package (or its parents); when none does,
    the whole custom suite (`--changed` maps a lock change to no module, so it would run nothing)."""
    files = (decision.get("usage") or {}).get("files") or []
    prefix = custom_dir.rstrip("/") + "/"
    mods = sorted({f[len(prefix):].split("/")[0] for f in files if f.startswith(prefix)})
    if mods:
        return {"mode": "modules", "modules": mods, "why": f"modules custom qui utilisent le paquet : {', '.join(mods)}"}
    return {"mode": "all", "modules": [], "why": "aucun module custom n'utilise le paquet : suite custom complète (--changed ne couvre pas un changement de composer.lock seul)"}


def json_changes(before, after):
    """Top-level keys and requirement entries of composer.json that differ: ['require:pkg', 'extra', ...]."""
    b, a = json.loads(before), json.loads(after)
    out = []
    for k in sorted(set(a) | set(b)):
        if k in ("require", "require-dev"):
            for n in sorted(set(a.get(k, {})) | set(b.get(k, {}))):
                if a.get(k, {}).get(n) != b.get(k, {}).get(n):
                    out.append(f"{k}:{n}")
        elif a.get(k) != b.get(k):
            out.append(k)
    return out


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
    ups = [u for u in action.get("unblock_with") or [] if isinstance(u, dict)]
    if action.get("unresolved_blockers"):
        un = "; ".join(f"{x.get('by')}" + (f" {x['version']}" if x.get("version") else "") + f" exige {x.get('constraint')} ({x.get('reason', 'sans issue')})"
                       for x in action["unresolved_blockers"])
        d.update(decision="blocked", impact={"kind": "fix-blocked", "constraints": blockers, "unresolved": action["unresolved_blockers"]})
        d["reasons"].append(f"correctif {action['target']} bloqué par une contrainte sans issue trouvée par l'auditeur ({un}) : "
                            "pas résolu en éditant composer.json ; ticket de suivi")
        return d
    if blockers:
        parents = unblock_packages(action, blockers)
        txt = "; ".join(f"{b['by']}" + (f" {b['version']}" if b.get("version") else "") + f" exige {b['constraint']}" for b in blockers)
        d["impact"] = {"kind": "fix-blocked", "constraints": blockers}
        if not parents:
            d["decision"] = "blocked"
            d["reasons"].append(f"correctif {action['target']} bloqué par une contrainte ({txt}) et aucun paquet parent débloquant n'est connu : "
                                "pas résolu en éditant composer.json ; ticket de suivi")
            return d
        if any(u.get("validated_by_dry_run") is False for u in ups):
            d["decision"] = "blocked"
            d["reasons"].append(f"la simulation composer update --dry-run de l'ensemble ({', '.join(parents + [pkg])}) n'est pas concluante pour {pkg} "
                                f"(cible {action['target']} non atteinte) : stop, signalé, la contrainte n'est pas élargie en silence")
            return d
        # composite action: the blocking parent(s) and the vulnerable package are updated together, one ticket
        d["composite"] = {"parents": parents, "blocked_by": blockers, "why": txt,
                          "command": composite_command(action, parents), "with": pins_of(action),
                          "unblock_with": [{k: u.get(k) for k in ("package", "installed", "version", "constraint", "jump", "depth", "root_allows",
                                                                  "validated_by_dry_run", "branches")} for u in ups],
                          "validated_by_dry_run": next((u["validated_by_dry_run"] for u in ups if "validated_by_dry_run" in u), None)}
        d["command"] = d["composite"]["command"]
        d["reasons"].append(f"action composite : {', '.join(parents)} est mis à jour avec {pkg} car {txt}")
        if d["composite"]["validated_by_dry_run"] is None:
            d["reasons"].append("simulation de l'ensemble indisponible lors de l'audit : confirmation seulement à l'application")
    d["with"] = pins_of(action)
    if d["with"]:
        d["reasons"].append("versions épinglées (--with, composer.json intact) : " + ", ".join(f"{k}:{v}" for k, v in sorted(d["with"].items())))
    elif action.get("pin_failed"):
        d["reasons"].append("la résolution épinglée a échoué lors de l'audit : l'ensemble annoncé est celui de la simulation sans épingle")
    # Impact rule: major jump (of the package or of its blocking parent) with a direct usage, or a local patch on a parent
    for par in parents:
        pp = [x for x in (usage_fn(action, par).get("patches") or [])]
        if pp:
            d.update(decision="blocked", impact={"kind": "patch-local", "patches": pp})
            d["reasons"].append(f"patch local sur le paquet parent {par} : stop, signalé, jamais contourné")
            return d
    u = usage_fn(action)
    for par in parents:
        up = usage_fn(action, par)
        u = {"hit_count": u["hit_count"] + up["hit_count"], "files": sorted(set(u["files"]) | set(up["files"])),
             "config_objects": sorted(set(u["config_objects"]) | set(up["config_objects"]))}
    d["usage"] = {"hit_count": u["hit_count"], "files": u["files"], "config_objects": u["config_objects"]}
    impacts, questions = [], []
    # a. widening of composer.json (`composer require ... -W`): the project's own constraints change
    wide = widening_of(action)
    if wide:
        d["widen"] = wide
        impacts.append({"kind": "constraint-widening", "constraints": wide})
        questions.append("Élargissement de contrainte dans composer.json (" + ", ".join(f"{k} -> {v}" for k, v in sorted(wide.items()))
                         + ") : la contrainte du projet change, hors du seul composer.lock.")
    # b. collateral announced by the auditor's simulation
    coll = collateral_of(action)
    if coll:
        d["collateral"] = coll
        loud = [c for c in coll if c["type"] in ("installed", "removed", "downgraded") or c.get("major")]
        if loud:
            impacts.append({"kind": "collateral", "collateral": loud})
            questions.append("Effets collatéraux annoncés par l'auditeur : " + "; ".join(collateral_text(c) for c in loud) + ".")
        quiet = [c for c in coll if c not in loud]
        if quiet:
            d["reasons"].append("collatéral prévu et annoncé par l'auditeur, sans saut majeur ni patch, appliqué : " + "; ".join(collateral_text(c) for c in quiet))
    # c. major jump (of the package or of a blocking parent) with direct usage
    majeur = action.get("jump") == "majeur" or any(x.get("jump") == "majeur" for x in ups)
    if majeur:
        if u["hit_count"] > 0 or u["config_objects"]:
            impacts.append({"kind": "major-with-usage", "usage": u})
            questions.append(f"Saut majeur {pkg} {_inst(action)} -> {action['target']}" + (f" (avec {', '.join(parents)})" if parents else "")
                             + f" : {u['hit_count']} usage(s) direct(s) dans le code custom "
                             f"({', '.join(u['files'][:6]) or 'config seulement'}"
                             + (f" ; config : {', '.join(u['config_objects'][:4])}" if u["config_objects"] else "") + ").")
        else:
            d["proof"] = {"kind": "major-without-usage", "usage": u,
                          "text": "saut majeur sans usage direct dans le code custom (aucune occurrence du namespace/module"
                                  + (f" de {pkg} ni de {', '.join(parents)}" if parents else "")
                                  + " dans les chemins analysés) et sans patch local : appliqué sans demander"}
    if questions:
        d["impact"] = impacts[0] if len(impacts) == 1 else {"kind": "multiple", "items": impacts}
        d["question"] = " ".join(questions) + f" Appliquer quand même ? Réponse : --approve {pkg}"
        if pkg not in approved:
            d["decision"] = "awaiting-user"
            d["reasons"].append("impact détecté (" + ", ".join(i["kind"] for i in impacts) + ") : accord demandé")
            return d
        d["answered_question"], d["question"] = d["question"], None
        d["reasons"].append("impact (" + ", ".join(i["kind"] for i in impacts) + ") approuvé par l'utilisateur")
    if d.get("proof"):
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
    if decision.get("with"):
        lines += ["", "Versions épinglées (contrainte temporaire --with, composer.json intact) : "
                  + ", ".join(f"{k} {v}" for k, v in sorted(decision["with"].items()))]
    if decision.get("collateral"):
        lines += ["", "Effets collatéraux annoncés par l'auditeur :"] + _bullets([collateral_text(c) for c in decision["collateral"]])
    if decision.get("widen"):
        lines += ["", "Élargissement de contrainte dans composer.json : " + ", ".join(f"{k} -> {v}" for k, v in sorted(decision["widen"].items()))
                  + (" (approuvé par l'utilisateur)" if decision.get("answered_question") else "")]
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


def cmd_collateral(a):
    """Exit 0: the lock changes match the announcement; 1: a difference found at run time (the caller stops and rolls back)."""
    plan = json.loads(Path(a.plan).read_text())
    dec = next((d for d in plan["decisions"] if d["package"] == a.package), None)
    if not dec:
        print(f"ERROR: {a.package} absent du plan", file=sys.stderr)
        return 2
    changed = changed_packages(Path(a.before).read_text(), Path(a.after).read_text())
    own = {a.package} | set((dec.get("composite") or {}).get("parents") or [])
    res = compare_collateral(own, dec.get("collateral") or [], changed)
    res["changed"] = changed
    print(json.dumps(res, ensure_ascii=False))
    return 1 if res["unexpected"] else 0


def cmd_jsondiff(a):
    """Exit 0: composer.json changed only on the approved widening; 1: anything else changed."""
    plan = json.loads(Path(a.plan).read_text())
    dec = next((d for d in plan["decisions"] if d["package"] == a.package), None) or {}
    allowed = {f"{k}:{p}" for p in (dec.get("widen") or {}) for k in ("require", "require-dev")}
    ch = json_changes(Path(a.before).read_text(), Path(a.after).read_text())
    bad = [c for c in ch if c not in allowed]
    print(json.dumps({"changed": ch, "unexpected": bad}, ensure_ascii=False))
    return 1 if bad else 0


def cmd_phpunit_scope(a):
    plan = json.loads(Path(a.plan).read_text())
    dec = next((d for d in plan["decisions"] if d["package"] == a.package), None)
    if not dec:
        print(f"ERROR: {a.package} absent du plan", file=sys.stderr)
        return 2
    print(json.dumps(phpunit_scope(dec, a.custom_dir), ensure_ascii=False))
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
    co = sub.add_parser("collateral")
    co.add_argument("--plan", required=True)
    co.add_argument("before")
    co.add_argument("after")
    co.add_argument("package")
    co.set_defaults(fn=cmd_collateral)
    jd = sub.add_parser("jsondiff")
    jd.add_argument("--plan", required=True)
    jd.add_argument("before")
    jd.add_argument("after")
    jd.add_argument("package")
    jd.set_defaults(fn=cmd_jsondiff)
    ps = sub.add_parser("phpunit-scope")
    ps.add_argument("--plan", required=True)
    ps.add_argument("--custom-dir", required=True)
    ps.add_argument("package")
    ps.set_defaults(fn=cmd_phpunit_scope)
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
