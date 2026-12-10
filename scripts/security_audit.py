#!/usr/bin/env python3
"""drupal-factory security auditor: deterministic triage of `composer audit`, signed verdict cache, report.

STRICTLY READ ONLY on the project: it reads git objects (`git show`, `git grep`, `git ls-tree`), never writes in
the repository, never runs a real `composer update` (the dry-run happens in a throwaway directory) and writes only
under STATE_DIR/security-audit/.

  security_audit.py run   [--no-dry-run] [--reuse-snapshot] [--no-llm]   collect, triage, merge targeted analyses, write report
  security_audit.py check-grid                                          validate the verdict grid

Environment (exported by scripts/security-audit.sh from the project profile): REPO_ROOT, FACTORY_ROOT, STATE_DIR,
PROD_BRANCH, SECURITY_* and CUSTOM_MODULES_DIR / CONFIG_SYNC_DIR (see templates/drupal-factory.env).

Stages (see README, "Security audit"):
  1. collect   per branch: composer.json, composer.lock, `composer audit --locked --format=json`, core.extension, deployment files
  2. triage    per ACTION (one `composer update vendor/pkg`): severity, fix version, jump, dev/prod, enabled, custom usage,
               local patches, blocked fix, then the grid verdict (security-audit/verdict-grid.json), no LLM
  3. analysis  actions the script cannot settle are written to llm-queue.json; the command asks Sonnet (explore) and the
               most capable model (decide); their JSON files are merged here (validated, signed, cached)
  4. report    report.json (one record per action, for the future applicator) and report.html (static, standalone)
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA_VERSION = 1
HERE = Path(__file__).resolve().parent
DEFAULT_GRID = HERE.parent / "security-audit" / "verdict-grid.json"
PLATFORM_RE = re.compile(r"^(php|hhvm|ext-.*|lib-.*|composer-plugin-api|composer-runtime-api|composer)$")


def utcnow():
    return datetime.now(timezone.utc)


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def sha(text):
    if isinstance(text, str):
        text = text.encode()
    return hashlib.sha256(text).hexdigest()


def canon(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------------------------------------------
# Versions and constraints
# ---------------------------------------------------------------------------------------------------------------
_STAB = {"dev": 0, "alpha": 1, "a": 1, "beta": 2, "b": 2, "rc": 3, "stable": 4, "p": 5, "patch": 5, "pl": 5}


def vparse(version):
    """Comparable key of a version string, or None for a branch name (dev-main) or something unparsable."""
    if version is None:
        return None
    v = str(version).strip().lower()
    if v.startswith("v"):
        v = v[1:]
    m = re.match(r"^(\d+(?:\.\d+)*)(?:[-_.]?(dev|alpha|beta|rc|a|b|patch|pl|p)[-_.]?(\d*))?(?:\+.*)?$", v)
    if not m:
        return None
    nums = [int(x) for x in m.group(1).split(".")][:4]
    nums += [0] * (4 - len(nums))
    stab = _STAB[m.group(2)] if m.group(2) else _STAB["stable"]
    return (tuple(nums), stab, int(m.group(3) or 0))


def vcmp(a, b):
    ka, kb = vparse(a), vparse(b)
    if ka is None or kb is None:
        return None
    return (ka > kb) - (ka < kb)


def vmax(versions):
    best = None
    for v in versions:
        if v is None:
            continue
        if best is None or (vcmp(v, best) or 0) > 0:
            best = v
    return best


def major(version):
    k = vparse(version)
    return k[0][0] if k else None


def minor(version):
    k = vparse(version)
    return k[0][1] if k else None


_TERM_RE = re.compile(r"(\^|~|>=|<=|!=|==|>|<|=)?\s*(v?[0-9*xX][\w.*\-+]*)")


def _terms(alt):
    alt = re.sub(r"\s+as\s+\S+", "", alt.strip())
    if " - " in alt:  # hyphen range, rare: not supported
        return None
    out = []
    rest = alt
    for m in _TERM_RE.finditer(alt):
        out.append((m.group(1) or "", m.group(2)))
    stripped = _TERM_RE.sub("", rest)
    if re.sub(r"[\s,]", "", stripped):
        return None
    return out


def _term_ok(op, ver, v):
    ver_l = ver.lower().lstrip("v")
    if "*" in ver_l or ver_l.endswith(".x"):
        parts = [p for p in re.split(r"\.", ver_l) if p not in ("*", "x")]
        want = [int(p) for p in parts if p.isdigit()]
        return list(v[0][: len(want)]) == want
    k = vparse(ver)
    if k is None:
        return None
    n = [int(x) for x in re.findall(r"\d+", ver_l.split("-")[0])][:4]
    n += [0] * (3 - len(n))
    if op == "^":
        if n[0] > 0:
            hi = (n[0] + 1, 0, 0, 0)
        elif n[1] > 0:
            hi = (0, n[1] + 1, 0, 0)
        else:
            hi = (0, 0, n[2] + 1, 0)
        return k <= v and v[0] < hi
    if op == "~":
        hi = (n[0], n[1] + 1, 0, 0) if len(re.findall(r"\d+", ver_l.split("-")[0])) >= 3 else (n[0] + 1, 0, 0, 0)
        return k <= v and v[0] < hi
    if op in ("", "=", "=="):
        return v[0] == k[0] and v[1] == k[1]
    if op == "!=":
        return v != k
    return {">=": v >= k, "<=": v <= k, ">": v > k, "<": v < k}[op]


def satisfies(constraint, version):
    """True/False, or None when the constraint or the version cannot be evaluated."""
    v = vparse(version)
    if v is None or not constraint:
        return None
    unknown = False
    for alt in re.split(r"\s*\|\|?\s*", constraint.strip()):
        terms = _terms(alt)
        if terms is None or not terms:
            unknown = True
            continue
        results = [_term_ok(op, ver, v) for op, ver in terms]
        if any(r is None for r in results):
            unknown = True
            continue
        if all(results):
            return True
    return None if unknown else False


def clauses(affected):
    """Split an advisory's affectedVersions into AND-clauses of (operator, version)."""
    out = []
    for alt in re.split(r"\s*\|\|?\s*", (affected or "").strip()):
        terms = _terms(alt)
        if terms:
            out.append(terms)
    return out


def clause_match(terms, version):
    v = vparse(version)
    if v is None:
        return None
    res = []
    for op, ver in terms:
        k = vparse(ver)
        if k is None:
            return None
        res.append({"": v == k, "=": v == k, "==": v == k, "!=": v != k, ">=": v >= k, "<=": v <= k, ">": v > k, "<": v < k}.get(op))
    return all(res)


def fix_for(affected, installed):
    """Version that fixes an advisory for the installed version: the upper bound of the clause containing it."""
    for terms in clauses(affected):
        if clause_match(terms, installed):
            for op, ver in terms:
                if op == "<":
                    return ver
            return None
    return None


def all_fix_bounds(affected):
    return [ver for terms in clauses(affected) for op, ver in terms if op == "<"]


# ---------------------------------------------------------------------------------------------------------------
# Sources: read-only access to a branch
# ---------------------------------------------------------------------------------------------------------------
class GitSource:
    """Reads files of a git revision without touching the working tree."""

    def __init__(self, repo, rev):
        self.repo, self.rev = str(repo), rev

    def _git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], capture_output=True, text=True, errors="replace")

    def read(self, path):
        r = self._git("show", f"{self.rev}:{path}")
        return r.stdout if r.returncode == 0 else None

    def ls(self, prefix):
        r = self._git("ls-tree", "-r", "--name-only", self.rev, "--", prefix)
        return [x for x in r.stdout.splitlines() if x] if r.returncode == 0 else []

    def grep(self, patterns, paths, limit=40):
        """Extended-regex search: list of (file, line number, text)."""
        if not patterns or not paths:
            return []
        args = ["grep", "-n", "-I", "-E"]
        for p in patterns:
            args += ["-e", p]
        args += [self.rev, "--", *paths]
        r = self._git(*args)
        out = []
        prefix = self.rev + ":"
        for line in r.stdout.splitlines():
            if line.startswith(prefix):
                line = line[len(prefix):]
            m = re.match(r"^(.*?):(\d+):(.*)$", line)
            if m:
                out.append((m.group(1), int(m.group(2)), m.group(3).strip()[:200]))
        return out


class DictSource:
    """In-memory source for the tests: {path: content}."""

    def __init__(self, files):
        self.files = dict(files)

    def read(self, path):
        return self.files.get(path)

    def ls(self, prefix):
        prefix = prefix.rstrip("/")
        return sorted(p for p in self.files if p == prefix or p.startswith(prefix + "/"))

    def grep(self, patterns, paths, limit=40):
        out = []
        rx = [re.compile(p.replace("[[:space:]]", r"\s")) for p in patterns]
        for path in sorted(self.files):
            if not any(path == p.rstrip("/") or path.startswith(p.rstrip("/") + "/") for p in paths):
                continue
            for n, line in enumerate(self.files[path].splitlines(), 1):
                if any(r.search(line) for r in rx):
                    out.append((path, n, line.strip()[:200]))
        return out


# ---------------------------------------------------------------------------------------------------------------
# Grid, normalisation
# ---------------------------------------------------------------------------------------------------------------
def load_grid(path=None):
    path = Path(path) if path else DEFAULT_GRID
    text = path.read_text(encoding="utf-8")
    grid = json.loads(text)
    grid["_sha"] = sha(text)[:16]
    grid["_path"] = str(path)
    for key in ("levels", "base_level", "adjustments", "severity_order", "classes", "llm", "labels_fr"):
        if key not in grid:
            raise ValueError(f"verdict grid {path}: missing '{key}'")
    for lv in grid["base_level"].values():
        if lv not in grid["levels"]:
            raise ValueError(f"verdict grid: unknown level {lv}")
    return grid


def sev_rank(grid, sev):
    return grid["severity_order"].index(sev)


def normalize_severity(grid, raw, title):
    """composer's severity is often null for Drupal: the level is then in the title ('Moderately critical')."""
    if raw:
        mapped = grid["severity_from_composer"].get(str(raw).lower())
        if mapped:
            return mapped, "composer"
    for rule in grid["severity_from_title"]:
        if re.search(rule["pattern"], title or "", re.I):
            return rule["severity"], "titre"
    return "unknown", "aucune"


def classify(grid, title):
    found = [c["id"] for c in grid["classes"] if re.search(c["pattern"], title or "", re.I)]
    # a specific class beats the generic "injection"
    if "injection" in found and len(found) > 1:
        found.remove("injection")
    return found or ["other"]


def parse_advisories(grid, audit):
    """composer audit JSON -> {package: [advisory]}; values are a list or an object keyed by position."""
    result = {}
    adv = (audit or {}).get("advisories") or {}
    if isinstance(adv, list):
        adv = {}
    for pkg, entries in adv.items():
        items = list(entries.values()) if isinstance(entries, dict) else list(entries)
        for e in items:
            sev, origin = normalize_severity(grid, e.get("severity"), e.get("title"))
            result.setdefault(pkg, []).append({
                "id": e.get("advisoryId") or e.get("remoteId") or sha(canon(e))[:12],
                "title": e.get("title") or "",
                "cve": e.get("cve"),
                "link": e.get("link"),
                "reported_at": e.get("reportedAt"),
                "affected_versions": e.get("affectedVersions"),
                "severity_raw": e.get("severity"),
                "severity": sev,
                "severity_from": origin,
                "classes": classify(grid, e.get("title")),
            })
    return result


# ---------------------------------------------------------------------------------------------------------------
# Branch facts
# ---------------------------------------------------------------------------------------------------------------
def parse_core_extension(text):
    """Minimal reader of config/sync/core.extension.yml: {'module': {...}, 'theme': {...}}."""
    out = {"module": set(), "theme": set()}
    section = None
    for line in (text or "").splitlines():
        m = re.match(r"^(\w+):\s*(.*)$", line)
        if m:
            section = m.group(1) if m.group(1) in out and not m.group(2) else None
            continue
        m = re.match(r"^  ([\w]+):", line)
        if m and section:
            out[section].add(m.group(1))
    return out


class Branch:
    """Everything the triage needs to know about one branch, read once."""

    def __init__(self, role, name, rev, source, audit, cfg, grid):
        self.role, self.name, self.rev, self.source = role, name, rev, source
        self.cfg, self.grid = cfg, grid
        self.json_text = source.read("composer.json")
        self.lock_text = source.read("composer.lock")
        if self.lock_text is None or self.json_text is None:
            raise FileNotFoundError(f"{name}: composer.json or composer.lock is missing at the root of the branch")
        self.composer = json.loads(self.json_text)
        self.lock = json.loads(self.lock_text)
        self.lock_sha = sha(self.lock_text)
        self.audit = audit
        self.advisories = parse_advisories(grid, audit)
        self.pkgs = {}
        for key, dev in (("packages", False), ("packages-dev", True)):
            for p in self.lock.get(key, []):
                p = dict(p)
                p["_dev"] = dev
                self.pkgs[p["name"]] = p
        self.root_require = dict(self.composer.get("require") or {})
        self.root_require_dev = dict(self.composer.get("require-dev") or {})
        self._provides = {}
        for n, p in self.pkgs.items():
            for alias in list((p.get("replace") or {}).keys()) + list((p.get("provide") or {}).keys()):
                self._provides.setdefault(alias, n)
        ext = source.read(f"{cfg['config_sync_dir'].rstrip('/')}/core.extension.yml")
        self.extension = parse_core_extension(ext) if ext is not None else None
        self.extension_path = f"{cfg['config_sync_dir'].rstrip('/')}/core.extension.yml"
        self.deploy = self._deploy_info()
        self._patches = None
        self._usage = {}

    # -- graph -----------------------------------------------------------------------------------------------
    def resolve(self, name):
        return name if name in self.pkgs else self._provides.get(name)

    def requires_of(self, name):
        p = self.pkgs.get(name) or {}
        return [r for r in (p.get("require") or {}) if not PLATFORM_RE.match(r)]

    def roots_reaching(self, target):
        """Direct requirements (composer.json) whose dependency tree contains target, with one shortest chain each."""
        found = {}
        for root in list(self.root_require) + list(self.root_require_dev):
            r = self.resolve(root)
            if not r:
                continue
            prev = {r: None}
            queue = [r]
            while queue:
                cur = queue.pop(0)
                if cur == target:
                    chain, node = [], cur
                    while node is not None:
                        chain.append(node)
                        node = prev[node]
                    found[root] = list(reversed(chain))
                    break
                for nxt in self.requires_of(cur):
                    n = self.resolve(nxt)
                    if n and n not in prev:
                        prev[n] = cur
                        queue.append(n)
        return found

    def dependents(self, target):
        out = []
        for n, p in self.pkgs.items():
            if n != target and target in (p.get("require") or {}):
                out.append((n, p.get("version"), p["require"][target]))
        for n, c in list(self.root_require.items()) + list(self.root_require_dev.items()):
            if n == target:
                out.append(("composer.json", None, c))
        return out

    # -- Drupal ----------------------------------------------------------------------------------------------
    def kind(self, name):
        p = self.pkgs.get(name) or {}
        t = p.get("type") or ""
        if t == "drupal-core" or name == "drupal/core":
            return "drupal-core"
        if t in ("drupal-module", "drupal-profile"):
            return "drupal-module"
        if t == "drupal-theme":
            return "drupal-theme"
        return "library"

    def project_name(self, name):
        p = self.pkgs.get(name) or {}
        installer = ((p.get("extra") or {}).get("installer-name"))
        return installer or name.split("/", 1)[-1]

    def enabled(self, name):
        """(True|False|None, [matched machine names], why)."""
        kind = self.kind(name)
        if kind == "drupal-core":
            return True, ["core"], "le coeur est toujours chargé"
        if kind not in ("drupal-module", "drupal-theme"):
            return None, [], "paquet PHP, pas un module Drupal"
        if self.extension is None:
            return None, [], f"{self.extension_path} introuvable sur la branche"
        project = self.project_name(name)
        others = {self.project_name(n) for n in self.pkgs if n != name and self.kind(n) in ("drupal-module", "drupal-theme")}
        section = "theme" if kind == "drupal-theme" else "module"
        names = sorted(
            m for m in self.extension[section]
            if m == project or (m.startswith(project + "_") and m not in others)
        )
        return bool(names), names, f"{self.extension_path} section {section}"

    # -- usage, patches, deployment --------------------------------------------------------------------------
    def usage(self, name):
        if name in self._usage:
            return self._usage[name]
        kind = self.kind(name)
        pats = []
        if kind in ("drupal-module", "drupal-theme"):
            p = re.escape(self.project_name(name))
            pats = [rf"Drupal\\{p}\\", rf"[@'\"]{p}\.", rf"^[[:space:]]*-[[:space:]]*['\"]?{p}(:{p})?['\"]?[[:space:]]*$", rf"\b{p}_[a-z]"]
        elif kind == "library":
            autoload = ((self.pkgs.get(name) or {}).get("autoload") or {})
            for ns in list((autoload.get("psr-4") or {}).keys()) + list((autoload.get("psr-0") or {}).keys()):
                ns = ns.strip("\\")
                if ns:
                    pats.append(re.escape(ns) + r"\\")
        hits = self.source.grep(pats, self.cfg["custom_paths"]) if pats else []
        config_objects = []
        if kind in ("drupal-module", "drupal-theme"):
            proj = self.project_name(name)
            sync = self.cfg["config_sync_dir"].rstrip("/")
            config_objects = [f for f in self.source.ls(sync) if os.path.basename(f).startswith(proj + ".")]
        res = {"patterns": pats, "hits": hits[:12], "hit_count": len(hits), "files": sorted({h[0] for h in hits})[:12],
               "config_objects": config_objects[:12], "config_object_count": len(config_objects)}
        self._usage[name] = res
        return res

    def patches(self, name):
        if self._patches is None:
            found = {}
            extra = (self.composer.get("extra") or {})
            src = dict(extra.get("patches") or {})
            pf = extra.get("patches-file")
            if pf:
                text = self.source.read(pf)
                if text:
                    try:
                        for k, v in (json.loads(text).get("patches") or {}).items():
                            src.setdefault(k, v)
                    except ValueError:
                        pass
            for pkg, entries in src.items():
                items = list(entries.items()) if isinstance(entries, dict) else [(str(e), str(e)) for e in entries]
                found[pkg] = [{"description": d, "path": p, "source": "composer.json extra.patches"} for d, p in items]
            self._patches = found
        res = list(self._patches.get(name, []))
        slug = name.split("/", 1)[-1]
        for f in self.source.ls(self.cfg["patches_dir"]):
            if re.search(rf"(^|[/_.-]){re.escape(slug)}([/_.-]|$)", f) and not any(r["path"] == f for r in res):
                res.append({"description": "fichier dans " + self.cfg["patches_dir"], "path": f, "source": "dossier patches"})
        return res

    def _deploy_info(self):
        """Deployment build files decide (iac/, ci/, Dockerfile...); CI test jobs and dev scripts are only listed."""
        pat = [r"composer[[:space:]]+(install|update|require)"]
        rows = []
        for paths, decisive in ((self.cfg["deploy_paths"], True), (self.cfg["ci_paths"], False)):
            for f, n, text in self.source.grep(pat, paths):
                t = text.lstrip()
                if t.startswith("#") or t.startswith("//") or any(r["file"] == f and r["line"] == n for r in rows):
                    continue
                rows.append({"file": f, "line": n, "text": text, "no_dev": "--no-dev" in text, "decisive": decisive})
        deciding = [r for r in rows if r["decisive"]]
        if not deciding:
            state = "unknown"
        elif any(not r["no_dev"] for r in deciding):
            state = "yes"
        else:
            state = "no"
        return {"dev_installed": state, "lines": rows[:14]}


# ---------------------------------------------------------------------------------------------------------------
# Dry run in a throwaway directory
# ---------------------------------------------------------------------------------------------------------------
def composer_dry_run(branch, pkg, timeout=180):
    """`composer update <pkg> --dry-run` on a COPY of composer.json/lock. Returns a dict, never raises."""
    cmd = ["composer", "update", pkg, "--dry-run", "--no-scripts", "--no-plugins", "--no-interaction", "--no-audit",
           "--no-progress", "--ignore-platform-reqs"]
    info = {"command": " ".join(cmd) + "  (copie temporaire de composer.json/composer.lock de la branche)", "ok": False, "upgrades": [],
            "nothing_to_modify": False, "error": None}
    tmp = tempfile.mkdtemp(prefix="drupal-factory-dryrun-")
    try:
        Path(tmp, "composer.json").write_text(branch.json_text)
        Path(tmp, "composer.lock").write_text(branch.lock_text)
        env = dict(os.environ, COMPOSER_NO_INTERACTION="1", COMPOSER_ALLOW_SUPERUSER="1")
        r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, timeout=timeout, env=env, errors="replace")
        out = r.stdout + "\n" + r.stderr
        for m in re.finditer(r"^\s*- (Upgrading|Downgrading) (\S+) \((\S+) => (\S+)\)", out, re.M):
            info["upgrades"].append({"package": m.group(2), "from": m.group(3), "to": m.group(4)})
        info["nothing_to_modify"] = "Nothing to modify in lock file" in out
        info["ok"] = r.returncode == 0
        if r.returncode != 0:
            info["error"] = "\n".join(l for l in out.splitlines() if l.strip())[:600]
    except FileNotFoundError:
        info["error"] = "composer introuvable"
    except subprocess.TimeoutExpired:
        info["error"] = f"délai dépassé ({timeout}s)"
    except OSError as e:
        info["error"] = str(e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return info


# ---------------------------------------------------------------------------------------------------------------
# Triage
# ---------------------------------------------------------------------------------------------------------------
def jump_kind(installed, target):
    if not target or vparse(installed) is None or vparse(target) is None:
        return "inconnu" if target else "aucun"
    if major(target) > major(installed):
        return "majeur"
    if minor(target) > minor(installed):
        return "mineur"
    return "correctif"


def slug_of(pkg):
    return pkg.replace("/", "__")


def triage_branch(branch, pkg, dry_run):
    advs = branch.advisories.get(pkg, [])
    installed = (branch.pkgs.get(pkg) or {}).get("version")
    fixes = []
    for a in advs:
        fixes.append(fix_for(a["affected_versions"], installed))
    target = vmax([f for f in fixes if f])
    bounds = sorted({b for a in advs for b in all_fix_bounds(a["affected_versions"])}, key=lambda v: vparse(v) or ((0,), 0, 0))
    blocked = []
    if target:
        for dep, ver, constraint in branch.dependents(pkg):
            if satisfies(constraint, target) is False:
                blocked.append({"by": dep, "version": ver, "constraint": constraint})
    dr = None
    reachable = None
    collateral = []
    if dry_run is not None:
        dr = dry_run
        if dr["ok"] or dr["nothing_to_modify"]:
            got = [u for u in dr["upgrades"] if u["package"] == pkg]
            collateral = [u for u in dr["upgrades"] if u["package"] != pkg]
            if target:
                reachable = bool(got) and (vcmp(got[0]["to"], target) or 0) >= 0
        elif dr.get("error"):
            reachable = None
    if reachable is False and not blocked and dr and dr.get("nothing_to_modify"):
        blocked.append({"by": "composer.json / contraintes du lock", "version": None, "constraint": "la simulation ne modifie rien"})
    return {
        "installed": installed,
        "target": target,
        "fix_bounds": bounds,
        "jump": jump_kind(installed, target),
        "advisory_ids": [a["id"] for a in advs],
        "blocked_by": blocked,
        "dry_run": dr,
        "reachable": reachable,
        "collateral_updates": collateral,
        "dev": bool((branch.pkgs.get(pkg) or {}).get("_dev")),
        "dev_installed": branch.deploy["dev_installed"],
    }


def evaluate_when(grid, when, ctx):
    order = grid["severity_order"]
    for key, want in when.items():
        if key == "scope":
            if ctx["scope"] != want:
                return False
        elif key == "dev_deployed":
            wants = want if isinstance(want, list) else [want]
            if ctx["dev_deployed"] not in wants:
                return False
        elif key == "drupal_enabled":
            if ctx["drupal_enabled"] is not want:
                return False
        elif key == "drupal_enabled_not":
            if ctx["drupal_enabled"] is want:
                return False
        elif key == "kind":
            if ctx["kind"] != want:
                return False
        elif key == "severity_at_least":
            if order.index(ctx["severity"]) < order.index(want):
                return False
        elif key == "severity_at_most":
            if order.index(ctx["severity"]) > order.index(want):
                return False
        elif key == "class_any":
            if not set(ctx["worst_classes"]) & set(want):
                return False
        elif key == "class_all":
            if not ctx["all_classes"] or not set(ctx["all_classes"]) <= set(want):
                return False
        elif key in ("fix_risk",):
            if ctx["fix_risk"] != want:
                return False
        elif key in ("known_exploited", "watched", "custom_usage", "transitive", "fix_blocked", "only_current_branch", "ambiguous", "via_active"):
            if bool(ctx.get(key)) is not want:
                return False
        else:
            raise ValueError(f"verdict grid: unknown condition '{key}'")
    return True


def grid_verdict(grid, ctx):
    levels = grid["levels"]
    base = grid["base_level"][ctx["severity"]]
    idx = levels.index(base)
    applied = []
    for adj in grid["adjustments"]:
        if evaluate_when(grid, adj["when"], ctx):
            new = idx + adj["delta"]
            if adj.get("floor") and adj["delta"] < 0:
                # a floor stops THIS rule from going lower, it never raises a level that was already lower
                new = max(new, min(idx, levels.index(adj["floor"])))
            idx = max(0, min(len(levels) - 1, new))
            applied.append({"id": adj["id"], "delta": adj["delta"], "text": adj["text"]})
    return levels[idx], base, applied


def risk_of_fix(grid, flags):
    spec = grid["fix_risk"]
    high = [f for f in spec["high_if"] if flags.get(f)]
    med = [f for f in spec["medium_if"] if flags.get(f)]
    labels = {
        "major_jump": "saut de version majeure", "fix_blocked": "correctif bloqué par une contrainte", "local_patches": "patch local à rejouer",
        "custom_usage": "API utilisée par le code custom", "minor_jump": "saut de version mineure", "collateral_updates": "le correctif met à jour d'autres paquets",
    }
    if high:
        return "high", [labels[f] for f in high + med]
    if med:
        return "medium", [labels[f] for f in med]
    return "low", []


def build_actions(grid, branches, cfg, dry_runs=None):
    """One action per package with at least one advisory on any branch. dry_runs: {(role, pkg): info}."""
    dry_runs = dry_runs or {}
    pkgs = sorted({p for b in branches.values() for p in b.advisories})
    actions = []
    for pkg in pkgs:
        roles = [r for r, b in branches.items() if pkg in b.advisories]
        per = {r: triage_branch(branches[r], pkg, dry_runs.get((r, pkg))) for r in roles}
        # merged advisories
        merged = {}
        for r in roles:
            for a in branches[r].advisories[pkg]:
                m = merged.setdefault(a["id"], dict(a, branches=[]))
                m["branches"].append(r)
        advs = sorted(merged.values(), key=lambda a: (-sev_rank(grid, a["severity"]), a["id"]))
        worst = advs[0]["severity"]
        worst_classes = sorted({c for a in advs if a["severity"] == worst for c in a["classes"]})
        all_classes = sorted({c for a in advs for c in a["classes"]})
        target = vmax([per[r]["target"] for r in roles])
        scope_roles = "both" if len(roles) == len(branches) and len(roles) > 1 else roles[0]
        only_current = roles == ["current"] and len(branches) > 1
        only_prod = roles == ["prod"] and len(branches) > 1

        ref = branches[roles[0]]
        main_role = "prod" if "prod" in roles else roles[0]
        mb = branches[main_role]
        kind = mb.kind(pkg)
        enabled, matched, enabled_why = mb.enabled(pkg)
        enabled_by_role = {r: branches[r].enabled(pkg) for r in roles}
        if any(v[0] for v in enabled_by_role.values()):
            enabled, matched, enabled_why = next(v for v in enabled_by_role.values() if v[0])
        elif all(v[0] is False for v in enabled_by_role.values()):
            enabled, matched, enabled_why = enabled_by_role[main_role]
        elif enabled is not True:
            enabled = None if kind != "library" else None
        dev = all(per[r]["dev"] for r in roles)
        dev_states = {per[r]["dev_installed"] for r in roles if per[r]["dev"]}
        dev_installed = "yes" if "yes" in dev_states else ("unknown" if "unknown" in dev_states else ("no" if dev_states else "n/a"))
        usage = {r: branches[r].usage(pkg) for r in roles}
        custom_usage = any(u["hit_count"] > 0 for u in usage.values())
        patches = {r: branches[r].patches(pkg) for r in roles}
        collateral = {}
        for r in roles:
            for u in per[r]["collateral_updates"]:
                collateral.setdefault(u["package"], []).extend(branches[r].patches(u["package"]))
        collateral_patched = {k: v for k, v in collateral.items() if v}
        has_patches = any(patches[r] for r in roles) or bool(collateral_patched)
        # dependency chains (composer why equivalent, read from the lock)
        via = {}
        for r in roles:
            via[r] = branches[r].roots_reaching(pkg)
        direct = any(pkg in (branches[r].root_require_dev if per[r]["dev"] else branches[r].root_require) for r in roles) or any(
            pkg in branches[r].root_require or pkg in branches[r].root_require_dev for r in roles)
        transitive = not direct
        via_active, via_notes = _via_status(grid, branches, roles, via, pkg, direct)
        watched_reason = cfg["watch"].get(pkg)
        known = [a["id"] for a in advs if a["id"] in cfg["known_exploited"] or (a.get("cve") and a["cve"] in cfg["known_exploited"])]
        flags = {
            "major_jump": any(per[r]["jump"] == "majeur" for r in roles),
            "minor_jump": any(per[r]["jump"] == "mineur" for r in roles),
            "fix_blocked": any(per[r]["blocked_by"] for r in roles) or any(per[r]["reachable"] is False for r in roles),
            "local_patches": has_patches,
            "custom_usage": custom_usage,
            "collateral_updates": any(per[r]["collateral_updates"] for r in roles),
        }
        if target is None:
            flags["fix_blocked"] = True
        fix_risk, fix_risk_reasons = risk_of_fix(grid, flags)
        ambiguous = (
            (bool(set(worst_classes) & set(grid["llm"]["ambiguous_classes"])) or worst == "unknown")
            and enabled is not False and not (dev and dev_installed == "no")
            and (kind != "library" or custom_usage or via_active or sev_rank(grid, worst) >= sev_rank(grid, "high"))
        )
        ctx = {
            "severity": worst, "worst_classes": worst_classes, "all_classes": all_classes,
            "scope": "dev" if dev else "prod", "dev_deployed": dev_installed, "drupal_enabled": enabled, "kind": kind,
            "fix_risk": fix_risk, "known_exploited": bool(known), "watched": bool(watched_reason), "custom_usage": custom_usage,
            "transitive": transitive, "fix_blocked": flags["fix_blocked"], "only_current_branch": only_current,
            "ambiguous": ambiguous, "via_active": via_active,
        }
        level, base, applied = grid_verdict(grid, ctx)
        needs = {"decide": any(evaluate_when(grid, w, ctx) for w in grid["llm"]["decide_when_any"]),
                 "explore": any(evaluate_when(grid, w, ctx) for w in grid["llm"]["explore_when_any"])}
        ignored = cfg["ignore"].get(pkg)
        action = {
            "id": f"update:{pkg}",
            "package": pkg,
            "slug": slug_of(pkg),
            "command": f"composer update {pkg}" + (" --with-dependencies" if flags["collateral_updates"] else ""),
            "kind": kind,
            "scope": scope_roles,
            "branches": roles,
            "before_merge": only_current,
            "only_prod": only_prod,
            "dev": dev,
            "dev_installed": dev_installed,
            "installed": {r: per[r]["installed"] for r in roles},
            "target": target,
            "fix_bounds": sorted({b for r in roles for b in per[r]["fix_bounds"]}, key=lambda v: vparse(v) or ((0,), 0, 0)),
            "jump": "majeur" if flags["major_jump"] else ("mineur" if flags["minor_jump"] else ("correctif" if target else "aucun")),
            "advisory_count": len(advs),
            "severity_max": worst,
            "classes": all_classes,
            "advisories": advs,
            "per_branch": per,
            "triage": {
                "scope_note": ("paquet de développement (require-dev)" if dev else "paquet de production (require)")
                              + (" transitif" if transitive else " direct"),
                "drupal_enabled": enabled, "enabled_modules": matched, "enabled_why": enabled_why,
                "custom_usage": {r: {k: usage[r][k] for k in ("hit_count", "files", "hits", "config_object_count", "config_objects")} for r in roles},
                "patches": {r: patches[r] for r in roles}, "collateral_patches": collateral_patched,
                "chains": {r: via[r] for r in roles}, "via_active": via_active, "via_notes": via_notes,
                "deploy": {r: branches[r].deploy for r in roles},
                "fix_flags": flags, "fix_risk": fix_risk, "fix_risk_reasons": fix_risk_reasons,
                "ambiguous": ambiguous, "known_exploited": known, "watched": watched_reason,
            },
            "grid": {"base_level": base, "level": level, "adjustments": applied, "needs": needs},
            "ignored": ignored,
        }
        actions.append(action)
    return actions


def _via_status(grid, branches, roles, via, pkg, direct):
    """Is the package reached through something that is really in use? (enabled Drupal module, core, used library)."""
    notes, active = [], False
    for r in roles:
        b = branches[r]
        for root, chain in via[r].items():
            rk = b.kind(b.resolve(root) or root)
            if rk == "drupal-core":
                state, why = True, "coeur"
            elif rk in ("drupal-module", "drupal-theme"):
                state, _, why = b.enabled(b.resolve(root))
                why = "module activé" if state else ("module non activé" if state is False else "activation inconnue")
            else:
                u = b.usage(b.resolve(root)) if b.resolve(root) else {"hit_count": 0}
                state, why = (u["hit_count"] > 0), ("utilisé dans le code custom" if u["hit_count"] else "aucun usage custom trouvé")
                if root in ("composer/installers", "cweagans/composer-patches") or not state:
                    pass
            notes.append(f"{r}: {' -> '.join(chain)} ({why})")
            if state or state is None:
                active = True
    if not via and direct:
        active = True
    return active, notes


# ---------------------------------------------------------------------------------------------------------------
# Verdict assembly: grid + targeted analysis + signature
# ---------------------------------------------------------------------------------------------------------------
def human_reasons(action, grid):
    t, g = action["triage"], action["grid"]
    sev = grid["severity_labels_fr"]
    r = []
    worst = [a for a in action["advisories"] if a["severity"] == action["severity_max"]][0]
    r.append(f"Gravité maximale : {sev[action['severity_max']]} ({worst['title']}). Gravité lue dans "
             + {"composer": "le champ severity de composer", "titre": "le titre de l'avis (le champ severity de composer est vide)", "aucune": "aucune source (ni champ composer ni titre) : traitée comme inconnue"}[worst["severity_from"]] + ".")
    r.append(f"{action['advisory_count']} avis, un seul correctif : {action['command']} vers {action['target'] or 'aucune version corrective connue'}"
             + (f" (correctifs publiés : {', '.join(action['fix_bounds'])})" if len(action['fix_bounds']) > 1 else "") + ".")
    r.append(t["scope_note"] + ("." if not action["dev"] else
             {"no": ". Le déploiement du dépôt installe avec --no-dev : il n'arrive pas en production.",
              "yes": ". Un composer install sans --no-dev l'embarque (voir les preuves).",
              "unknown": ". Aucune commande composer install trouvée dans la configuration de déploiement : on ne peut pas exclure qu'il soit embarqué."}.get(action["dev_installed"], ".")))
    if t["drupal_enabled"] is True:
        r.append(f"Module/thème activé dans la configuration exportée ({', '.join(t['enabled_modules'])}).")
    elif t["drupal_enabled"] is False:
        r.append("Module/thème installé mais absent de core.extension : non activé.")
    for role, u in t["custom_usage"].items():
        if u["hit_count"]:
            r.append(f"Usage dans le code custom sur {role} : {u['hit_count']} occurrence(s) dans {len(u['files'])} fichier(s).")
        if u["config_object_count"]:
            r.append(f"{u['config_object_count']} objet(s) de configuration du paquet dans la configuration exportée ({role}).")
    if t["via_notes"] and action["kind"] == "library":
        r.append("Chaîne de dépendance : " + " ; ".join(t["via_notes"][:3]) + ".")
    for role, pa in t["patches"].items():
        if pa:
            r.append(f"Patch(s) local(aux) sur {action['package']} ({role}) : {', '.join(p['path'] for p in pa)} : à vérifier après la mise à jour.")
    for k in t["collateral_patches"]:
        r.append(f"Le correctif met aussi à jour {k}, qui a des patchs locaux.")
    if action["jump"] == "majeur":
        r.append("Saut de version majeure : API potentiellement incompatible.")
    for role, p in action["per_branch"].items():
        for b in p["blocked_by"]:
            r.append(f"Correctif bloqué sur {role} : {b['by']}{' ' + b['version'] if b['version'] else ''} impose {b['constraint']}.")
    if t["fix_risk_reasons"]:
        r.append(f"Risque du correctif : {t['fix_risk']} ({', '.join(t['fix_risk_reasons'])}).")
    if action["before_merge"]:
        r.append("Présent seulement sur la branche courante : à corriger avant le merge (la production n'est pas touchée).")
    elif action["only_prod"]:
        r.append("Présent seulement sur la branche de production : déjà corrigé (ou absent) sur la branche courante.")
    if t["known_exploited"]:
        r.append("Exploit public connu pour : " + ", ".join(t["known_exploited"]) + ".")
    if t["watched"]:
        r.append("Paquet à surveiller : " + t["watched"])
    for a in g["adjustments"]:
        r.append(f"Grille : {a['text']} ({a['delta']:+d})")
    r.append(f"Niveau de base {grid['labels_fr'][g['base_level']]} (gravité {sev[action['severity_max']]}), niveau de la grille : {grid['labels_fr'][g['level']]}.")
    return r


def evidence_of(action):
    """Evidence lines; a line that is identical on several branches is written once, tagged 'prod+current'."""
    t = action["triage"]
    items = []  # (kind, detail, role)

    def add(kind, detail, role=None):
        items.append((kind, detail, role))

    add("commande", "composer audit --locked --format=json (par branche, sur une copie de composer.json/composer.lock lue avec git show)")
    for role, p in action["per_branch"].items():
        add("valeur", f"version installée {p['installed']}, correctif {p['target']}, saut {p['jump']}", role)
        for c in t["chains"].get(role, {}).values():
            add("chaîne", "composer why (lu dans le lock) " + " -> ".join(c), role)
        dr = p["dry_run"]
        if dr:
            ups = ", ".join(f"{u['package']} {u['from']} -> {u['to']}" for u in dr["upgrades"]) or "aucune modification"
            add("commande", f"{dr['command']} => " + (ups if (dr["ok"] or dr["nothing_to_modify"]) else f"échec : {dr['error']}"), role)
        for d in t["deploy"].get(role, {}).get("lines", []):
            add("fichier", f"{d['file']}:{d['line']} {d['text']}" + ("" if d["decisive"] else "  (CI ou script de dev : informatif, ne décide pas)"), role)
    add("fichier", f"{t['enabled_why']} => " + (", ".join(t["enabled_modules"]) or "aucun module correspondant"))
    for role, u in t["custom_usage"].items():
        for f, n, text in u["hits"][:6]:
            add("fichier", f"{f}:{n} {text}", role)
        for f in u["config_objects"][:4]:
            add("fichier", f"configuration {f}", role)
    for role, pa in t["patches"].items():
        for p in pa:
            add("fichier", f"patch {p['path']} ({p['source']})", role)
    roles = list(action["per_branch"])
    out, seen = [], {}
    for kind, detail, role in items:
        if role is None:
            out.append({"kind": kind, "detail": detail})
            continue
        key = (kind, detail)
        if key in seen and len(roles) > 1:
            seen[key]["roles"].append(role)
            continue
        entry = {"kind": kind, "detail": detail, "roles": [role]}
        seen[key] = entry
        out.append(entry)
    for e in out:
        if "roles" in e:
            label = "+".join(e.pop("roles")) if len(roles) > 1 else None
            e["detail"] = (f"[{label}] " if label else "") + e["detail"]
    return out


def action_signature(grid, action, branches, now):
    body = {
        "lock_sha": {r: branches[r].lock_sha for r in action["branches"]},
        "grid_sha": grid["_sha"],
        "advisories_sha": sha(canon(sorted(a["id"] for a in action["advisories"])))[:16],
        "generated_at": iso(now),
    }
    return body


def sign(verdict_core, signature):
    return sha(canon({"v": verdict_core, "s": signature}))[:32]


def signature_state(cached, current_sig, ttl_days, now, grid_sha):
    """'ok' when the cached verdict can be reused, else the reason why it is stale."""
    sig = cached.get("signature") or {}
    if cached.get("digest") != sign(cached.get("verdict_core"), sig):
        return "signature invalide (fichier de cache modifié)"
    if sig.get("lock_sha") != current_sig["lock_sha"]:
        return "composer.lock a changé depuis le verdict"
    if sig.get("advisories_sha") != current_sig["advisories_sha"]:
        return "l'ensemble des avis a changé depuis le verdict"
    if sig.get("grid_sha") != grid_sha:
        return "la grille de verdict a changé depuis le verdict"
    try:
        age = now - datetime.strptime(sig["generated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (KeyError, ValueError):
        return "date de signature illisible"
    if age > timedelta(days=ttl_days):
        return f"verdict vieux de plus de {ttl_days} jours"
    return "ok"


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False) + "\n", encoding="utf-8")


def validate_llm(grid, kind, data, action):
    """Returns (ok, why). A verdict without reasons and evidence is refused."""
    if not isinstance(data, dict):
        return False, "pas un objet JSON"
    ids = sorted(data.get("advisory_ids") or [])
    if ids != sorted(a["id"] for a in action["advisories"]):
        return False, "avis analysés différents des avis actuels de l'action"
    if kind == "decision":
        if data.get("level") not in grid["levels"]:
            return False, f"niveau invalide ({data.get('level')!r})"
        if not data.get("reasons") or not data.get("evidence"):
            return False, "raisons ou preuves manquantes (pas de verdict sans raisons)"
    else:
        if not data.get("summary") or not data.get("evidence"):
            return False, "résumé ou preuves manquants"
    return True, ""


def assemble_verdicts(grid, actions, branches, cfg, state_dir, now, use_llm=True):
    """Fills action['verdict'], writes the cache and returns the queue of targeted analyses."""
    root = Path(state_dir) / "security-audit"
    queue = []
    for a in actions:
        sig = action_signature(grid, a, branches, now)
        g = a["grid"]
        reasons = human_reasons(a, grid)
        evidence = evidence_of(a)
        explore = read_json(root / "llm" / f"{a['slug']}.exploration.json")
        decision = read_json(root / "llm" / f"{a['slug']}.decision.json")
        cache_path = root / "cache" / "actions" / f"{a['slug']}.json"
        cached = read_json(cache_path)
        status_note = None
        llm = None
        if a["ignored"]:
            verdict = {"level": "rien-a-faire-urgent", "source": "ignoré", "grid_level": g["level"], "provisional": False, "stale": None,
                       "reasons": [f"Paquet ignoré par le profil du projet : {a['ignored']}"] + reasons, "evidence": evidence}
        else:
            level, source, provisional = g["level"], "grille", False
            if explore:
                ok, why = validate_llm(grid, "exploration", explore, a)
                if not ok:
                    status_note = f"analyse d'exploration ignorée : {why}"
                    explore = None
            if decision:
                ok, why = validate_llm(grid, "decision", decision, a)
                if not ok:
                    status_note = f"décision ignorée : {why}"
                    decision = None
            if decision is None and cached and use_llm:
                st = signature_state(cached, sig, cfg["cache_ttl_days"], now, grid["_sha"])
                if st == "ok" and (cached.get("verdict_core") or {}).get("llm_decision"):
                    decision = cached["verdict_core"]["llm_decision"]
                    explore = explore or (cached["verdict_core"] or {}).get("llm_exploration")
                    status_note = f"décision de l'analyse ciblée reprise du cache ({cached['signature']['generated_at']})"
                elif (cached.get("verdict_core") or {}).get("llm_decision"):
                    status_note = f"verdict en cache périmé : {st}"
                    a["stale"] = st
            if decision:
                level, source = decision["level"], "analyse ciblée"
                llm = {"decision": decision, "exploration": explore}
            elif explore and not a["grid"]["needs"]["decide"]:
                reasons.append(f"[analyse ciblée] exposition : {explore['summary']}")
                for e in explore["evidence"]:
                    evidence.append({"kind": "exploration", "detail": e if isinstance(e, str) else (e.get("detail") or json.dumps(e, ensure_ascii=False))})
                level_note = "L'exploration confirme le niveau de la grille (aucune décision de niveau demandée pour cette action)."
                reasons.append(level_note)
                llm = {"decision": None, "exploration": explore}
            elif a["grid"]["needs"]["decide"] or a["grid"]["needs"]["explore"]:
                provisional = True
            core = {"level": level, "source": source, "llm_decision": decision, "llm_exploration": explore}
            if decision:
                reasons = [f"[analyse ciblée] {x}" for x in decision["reasons"]] + (
                    [f"[analyse ciblée] exposition : {explore['summary']}"] if explore else []) + [f"[grille, niveau {grid['labels_fr'][g['level']]}] " + x for x in reasons]
                for e in decision["evidence"]:
                    evidence.append({"kind": "analyse", "detail": e if isinstance(e, str) else (e.get("detail") or json.dumps(e, ensure_ascii=False))})
                if explore:
                    for e in explore["evidence"]:
                        evidence.append({"kind": "exploration", "detail": e if isinstance(e, str) else (e.get("detail") or json.dumps(e, ensure_ascii=False))})
            elif provisional:
                reasons.append("Provisoire : l'analyse ciblée (exposition réelle) n'a pas encore tranché ; le niveau de la grille est affiché par prudence.")
            verdict = {"level": level, "source": source, "grid_level": g["level"], "provisional": provisional,
                       "stale": a.get("stale"), "reasons": reasons, "evidence": evidence}
            if status_note:
                verdict["reasons"].append(status_note.capitalize() + ".")
            if (provisional or a.get("stale")) and use_llm and not a["ignored"]:
                queue.append(llm_queue_item(grid, a, cached, root))
            # sign and cache
            write_json(cache_path, {"package": a["package"], "verdict_core": core, "signature": sig, "digest": sign(core, sig)})
        verdict["label"] = grid["labels_fr"][verdict["level"]]
        verdict["signature"] = dict(sig, digest=sign({"level": verdict["level"], "source": verdict["source"], "llm_decision": (llm or {}).get("decision")}, sig))
        a["verdict"] = verdict
        # per-advisory cache (first seen, exploration reuse)
        for adv in a["advisories"]:
            p = root / "cache" / "advisories" / f"{adv['id']}.json"
            old = read_json(p) or {}
            write_json(p, {"id": adv["id"], "package": a["package"], "title": adv["title"], "first_seen": old.get("first_seen") or iso(now),
                           "last_seen": iso(now), "content_sha": sha(canon({k: adv[k] for k in ("title", "affected_versions", "severity_raw", "cve")}))[:16],
                           "exploration": (explore if explore and not a["ignored"] else old.get("exploration"))})
    return queue


def llm_queue_item(grid, a, cached, root):
    known = []
    for adv in a["advisories"]:
        p = read_json(root / "cache" / "advisories" / f"{adv['id']}.json")
        if p and p.get("exploration"):
            known.append(adv["id"])
    return {
        "action_id": a["id"], "package": a["package"], "slug": a["slug"],
        "tier": "decide" if a["grid"]["needs"]["decide"] else "explore",
        "needs": a["grid"]["needs"],
        "grid_level": a["grid"]["level"], "severity_max": a["severity_max"],
        "why": "critique ou ambigu : l'exposition réelle ne peut pas être tranchée par le script",
        "stale": a.get("stale"),
        "advisory_ids": sorted(x["id"] for x in a["advisories"]),
        "advisories_already_explored": known,
        "models": grid["llm"]["models"],
        "exploration_file": f"llm/{a['slug']}.exploration.json",
        "decision_file": f"llm/{a['slug']}.decision.json",
    }


# ---------------------------------------------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------------------------------------------
def build_report(grid, branches, actions, cfg, now, warnings, notes):
    levels = grid["levels"]
    live = [a for a in actions if not a["ignored"]]
    by_level = {lv: [a["id"] for a in live if a["verdict"]["level"] == lv] for lv in reversed(levels)}
    fail_idx = levels.index(cfg["fail_on"])
    over = [a for a in live if levels.index(a["verdict"]["level"]) >= fail_idx]
    exit_code = 0
    if over:
        exit_code = 10
    if by_level.get("maintenant"):
        exit_code = 20
    report = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": iso(now),
        "plugin": {"name": "drupal-factory", "command": "module-security-audit", "grid": grid["_path"], "grid_sha": grid["_sha"]},
        "project": cfg["project_name"],
        "mode": "read-only",
        "security_epic": cfg.get("security_epic") or None,
        "branches": {r: {"name": b.name, "rev": b.rev, "lock_sha256": b.lock_sha, "composer_json_sha256": sha(b.json_text)} for r, b in branches.items()},
        "summary": {
            "actions": len(live), "ignored": len(actions) - len(live),
            "advisories": sum(a["advisory_count"] for a in actions),
            "by_level": {lv: len(ids) for lv, ids in by_level.items()},
            "before_merge": [a["id"] for a in live if a["before_merge"]],
            "provisional": [a["id"] for a in live if a["verdict"]["provisional"]],
            "stale": [a["id"] for a in live if a["verdict"].get("stale")],
            "fail_on": cfg["fail_on"], "exit_code": exit_code,
        },
        "warnings": warnings,
        "notes": notes,
        "actions": sorted(actions, key=lambda a: (-levels.index(a["verdict"]["level"]) if not a["ignored"] else 1, -sev_rank(grid, a["severity_max"]), a["package"])),
    }
    report["report_hash"] = sha(canon({k: v for k, v in report.items() if k != "generated_at"}))
    return report


# ---------------------------------------------------------------------------------------------------------------
# Configuration, collection, CLI
# ---------------------------------------------------------------------------------------------------------------
def parse_pairs(raw, what):
    """'vendor/pkg::reason;; vendor/other::reason' -> ({pkg: reason}, [errors])."""
    out, errors = {}, []
    for entry in re.split(r";;", raw or ""):
        entry = entry.strip()
        if not entry:
            continue
        pkg, _, reason = entry.partition("::")
        pkg, reason = pkg.strip(), reason.strip()
        if not re.match(r"^[\w.-]+/[\w.-]+$", pkg):
            errors.append(f"{what}: '{entry}' n'est pas de la forme vendor/paquet::raison")
        elif not reason:
            errors.append(f"{what}: {pkg} sans raison (la raison est obligatoire), entrée ignorée")
        else:
            out[pkg] = reason
    return out, errors


def load_cfg(env=os.environ):
    ignore, e1 = parse_pairs(env.get("SECURITY_IGNORE_PACKAGES"), "SECURITY_IGNORE_PACKAGES")
    watch, e2 = parse_pairs(env.get("SECURITY_WATCH_PACKAGES"), "SECURITY_WATCH_PACKAGES")
    paths = (env.get("SECURITY_CUSTOM_PATHS") or "").split() or [env.get("CUSTOM_MODULES_DIR") or "web/modules/custom", "web/themes/custom", "web/profiles/custom"]
    deploy = (env.get("SECURITY_DEPLOY_PATHS") or "").split() or ["ci", "iac", "deploy", "docker", "Dockerfile", "Makefile", "helm", "k8s"]
    ci = (env.get("SECURITY_CI_PATHS") or "").split() or [".gitlab-ci.yml", ".gitlab", ".github", ".ddev", "scripts"]
    sync = env.get("CONFIG_SYNC_DIR") or "config/sync"
    return {
        "project_name": env.get("PROJECT_NAME") or "",
        "repo": env.get("REPO_ROOT") or os.getcwd(),
        "state_dir": env.get("STATE_DIR") or ".drupal-factory/state",
        "prod_branch": env.get("PROD_BRANCH") or "",
        "security_epic": env.get("SECURITY_EPIC") or "",
        "custom_paths": paths,
        "config_sync_dir": sync,
        "deploy_paths": deploy, "ci_paths": ci,
        "patches_dir": env.get("SECURITY_PATCHES_DIR") or "patches",
        "ignore": ignore, "watch": watch, "config_errors": e1 + e2,
        "known_exploited": {x.strip() for x in re.split(r"[,\s]+", env.get("SECURITY_KNOWN_EXPLOITED") or "") if x.strip()},
        "fail_on": env.get("SECURITY_FAIL_ON") or "",
        "grid_file": env.get("SECURITY_GRID_FILE") or "",
        "cache_ttl_days": int(env.get("SECURITY_CACHE_TTL_DAYS") or 0),
    }


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, errors="replace")
    return r.returncode, r.stdout.strip()


def resolve_prod(repo, wanted):
    """(display name, ref, note). Prefers the remote-tracking ref: production is what was pushed."""
    candidates = [wanted] if wanted else ["main", "master"]
    for name in candidates:
        for ref in ([name] if name.startswith("origin/") else [f"origin/{name}", name]):
            rc, out = git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
            if rc == 0:
                note = "" if ref.startswith("origin/") else "branche locale (aucune branche distante origin/ trouvée)"
                if not wanted:
                    note = (note + " " if note else "") + "détectée automatiquement (PROD_BRANCH non défini dans le profil)"
                return name, ref, out, note
    return None, None, None, f"branche de production introuvable ({wanted or 'main/master'})"


def run_composer_audit(branch_dir_files):
    """composer audit --locked --format=json on a COPY of composer.json/lock. Returns (json|None, error)."""
    tmp = tempfile.mkdtemp(prefix="drupal-factory-audit-")
    try:
        for name, text in branch_dir_files.items():
            Path(tmp, name).write_text(text)
        env = dict(os.environ, COMPOSER_NO_INTERACTION="1", COMPOSER_ALLOW_SUPERUSER="1")
        r = subprocess.run(["composer", "audit", "--locked", "--format=json", "--no-interaction"], cwd=tmp, capture_output=True,
                           text=True, timeout=240, env=env, errors="replace")
        try:
            return json.loads(r.stdout), None
        except ValueError:
            return None, ((r.stderr or r.stdout).strip()[:500] or f"composer audit exit {r.returncode} sans JSON")
    except FileNotFoundError:
        return None, "composer introuvable dans le PATH"
    except subprocess.TimeoutExpired:
        return None, "composer audit : délai dépassé (réseau ?)"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_run(args):
    cfg = load_cfg()
    grid = load_grid(cfg["grid_file"] or None)
    cfg["fail_on"] = cfg["fail_on"] or grid.get("exit_code", {}).get("fail_on_level", "demain")
    cfg["cache_ttl_days"] = cfg["cache_ttl_days"] or grid.get("cache", {}).get("ttl_days", 7)
    if cfg["fail_on"] not in grid["levels"]:
        print(f"ERROR: SECURITY_FAIL_ON={cfg['fail_on']} is not a level of the grid ({', '.join(grid['levels'])})", file=sys.stderr)
        return 2
    repo = cfg["repo"]
    state = Path(cfg["state_dir"])
    state = state if state.is_absolute() else Path(repo) / state
    out_dir = state / "security-audit"
    now = utcnow()
    warnings = list(cfg["config_errors"])
    notes = []

    if git(repo, "rev-parse", "--git-dir")[0] != 0:
        print("ERROR: not a git repository", file=sys.stderr)
        return 2
    prod_name, prod_ref, prod_rev, prod_note = resolve_prod(repo, cfg["prod_branch"])
    if not prod_ref:
        print(f"ERROR: {prod_note}. Set PROD_BRANCH in .drupal-factory/profile.env.", file=sys.stderr)
        return 2
    if prod_note:
        notes.append(f"Branche de production : {prod_note}.")
    _, cur_name = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    _, cur_rev = git(repo, "rev-parse", "HEAD")
    dirty = git(repo, "status", "--porcelain", "--", "composer.json", "composer.lock")[1]
    if dirty:
        warnings.append("composer.json ou composer.lock a des modifications non commitées sur la branche courante : l'audit lit le dernier commit (HEAD), pas l'arbre de travail.")

    snap_path = out_dir / "snapshot.json"
    audits = {}
    if args.reuse_snapshot and snap_path.exists():
        snap = read_json(snap_path)
        audits = snap["audits"]
        notes.append(f"Instantané réutilisé (collecte du {snap['collected_at']}) : composer audit n'a pas été relancé.")
    refs = {"prod": (prod_name, prod_rev, prod_ref)}
    if cur_rev != prod_rev:
        refs["current"] = (cur_name, cur_rev, cur_rev)
    else:
        notes.append(f"La branche courante ({cur_name}) est au même commit que la production ({prod_name}) : une seule branche analysée.")
    branches = {}
    for role, (name, rev, ref) in refs.items():
        src = GitSource(repo, rev)
        if role not in audits:
            jt, lt = src.read("composer.json"), src.read("composer.lock")
            if jt is None or lt is None:
                print(f"ERROR: composer.json/composer.lock not found on {name}", file=sys.stderr)
                return 2
            audit, err = run_composer_audit({"composer.json": jt, "composer.lock": lt})
            if audit is None:
                print(f"ERROR: composer audit failed on {name} ({role}): {err}", file=sys.stderr)
                return 3
            audits[role] = audit
        branches[role] = Branch(role, name, rev, src, audits[role], cfg, grid)
    if not args.reuse_snapshot:
        write_json(snap_path, {"collected_at": iso(now), "audits": audits})

    dry_runs = {}
    if not args.no_dry_run:
        for role, b in branches.items():
            for pkg in sorted(b.advisories):
                dry_runs[(role, pkg)] = composer_dry_run(b, pkg)
        failed = [f"{r}/{p}" for (r, p), d in dry_runs.items() if not d["ok"] and not d["nothing_to_modify"]]
        if failed:
            warnings.append("composer update --dry-run a échoué (réseau, contraintes ?) pour : " + ", ".join(failed) + ". Les conclusions sur le correctif atteignable viennent alors des contraintes du lock uniquement.")
    else:
        notes.append("Simulation composer update --dry-run désactivée (--no-dry-run) : le correctif atteignable est déduit des contraintes du lock.")

    actions = build_actions(grid, branches, cfg, dry_runs)
    queue = assemble_verdicts(grid, actions, branches, cfg, state, now, use_llm=not args.no_llm)
    report = build_report(grid, branches, actions, cfg, now, warnings, notes)
    write_json(out_dir / "report.json", report)
    write_json(out_dir / "llm-queue.json", {"generated_at": iso(now), "items": queue})
    hist = out_dir / "history"
    hist.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(out_dir / "report.json", hist / f"{now.strftime('%Y%m%d-%H%M%S')}.json")
    sys.path.insert(0, str(HERE))
    import security_audit_report
    (out_dir / "report.html").write_text(security_audit_report.render(report, grid), encoding="utf-8")
    s = report["summary"]
    print(f"security-audit: {s['actions']} action(s) pour {s['advisories']} avis, "
          + ", ".join(f"{grid['labels_fr'][lv]}: {n}" for lv, n in s["by_level"].items()))
    for a in report["actions"]:
        flag = " [provisoire]" if a["verdict"]["provisional"] else ""
        print(f"  {a['verdict']['label']:<18} {a['package']:<28} {a['advisory_count']:>2} avis  {'/'.join(sorted(set(str(v) for v in a['installed'].values())))} -> {a['target']}"
              f"  [{ 'dev' if a['dev'] else 'prod'}; {a['scope']}{'; avant merge' if a['before_merge'] else ''}]{flag}")
    print(f"report: {out_dir / 'report.html'}")
    print(f"queue: {len(queue)} analyse(s) ciblée(s) : {out_dir / 'llm-queue.json'}")
    print(f"exit: {s['exit_code']}")
    return s["exit_code"]


def cmd_check_grid(args):
    try:
        grid = load_grid(os.environ.get("SECURITY_GRID_FILE") or None)
        for adj in grid["adjustments"]:
            evaluate_when(grid, adj["when"], {"severity": "low", "scope": "prod", "dev_deployed": "n/a", "drupal_enabled": None, "kind": "library",
                                              "worst_classes": [], "all_classes": [], "fix_risk": "low"})
        print(f"grid ok ({grid['_path']}, sha {grid['_sha']})")
        return 0
    except (ValueError, OSError) as e:
        print(f"grid invalid: {e}", file=sys.stderr)
        return 2


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--no-dry-run", action="store_true")
    r.add_argument("--reuse-snapshot", action="store_true")
    r.add_argument("--no-llm", action="store_true")
    r.set_defaults(fn=cmd_run)
    c = sub.add_parser("check-grid")
    c.set_defaults(fn=cmd_check_grid)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
