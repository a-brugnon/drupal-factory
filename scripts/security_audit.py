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

SCHEMA_VERSION = 2
# Version of the verdict LOGIC of this file. INCREMENT IT whenever a change alters a verdict (triage, ceilings, raises, validation of the
# analyses...): every cached verdict signed with another version is stale and recomputed. The prompts of the two analysis agents are
# hashed too (see rules_sha), the grid has its own hash.
RULES_VERSION = 2
HERE = Path(__file__).resolve().parent
AGENTS_DIR = HERE.parent / "agents"
RULES_AGENT_FILES = ("drupal-security-explorer.md", "drupal-security-decider.md")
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
    for key in ("levels", "base_level", "adjustments", "severity_order", "classes", "llm", "labels"):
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
            return rule["severity"], "title"
    return "unknown", "none"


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
            return True, ["core"], "core is always loaded"
        if kind not in ("drupal-module", "drupal-theme"):
            return None, [], "PHP package, not a Drupal module"
        if self.extension is None:
            return None, [], f"{self.extension_path} not found on the branch"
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
                res.append({"description": "file in " + self.cfg["patches_dir"], "path": f, "source": "patches directory"})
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
def pin_of(version):
    """Temporary composer constraint holding the LOWEST corrective line: `~X.Y.Z` = >=X.Y.Z <X.(Y+1).0."""
    v = str(version).lstrip("v")
    return "~" + v + (".0" * max(0, 3 - (v.count(".") + 1)))


def composer_dry_run(branch, pkg, timeout=180, with_deps=False, pins=None):
    """`composer update <pkg...> --dry-run` on a COPY of composer.json/lock. Returns a dict, never raises.
    pkg is a package name or a list of names (a fix that needs its blocking parent updated too).
    pins: {package: constraint} -> `--with package:constraint` (temporary, composer.json untouched): keeps the resolution on the
    lowest corrective line instead of the latest version. The lock-file operations are read (the part before the install phase):
    upgrades (Upgrading/Downgrading), installs (Locking: package ADDED), removals (Removing)."""
    pkgs = [pkg] if isinstance(pkg, str) else list(pkg)
    pins = dict(pins or {})
    cmd = ["composer", "update", *pkgs, *(["--with-dependencies"] if with_deps else []),
           *[x for k, v in sorted(pins.items()) for x in ("--with", f"{k}:{v}")],
           "--dry-run", "--no-scripts", "--no-plugins", "--no-interaction", "--no-audit", "--no-progress", "--ignore-platform-reqs"]
    info = {"command": " ".join(cmd) + "  (temporary copy of the branch composer.json/composer.lock)", "ok": False, "upgrades": [],
            "installs": [], "removals": [], "pins": pins, "nothing_to_modify": False, "error": None}
    tmp = tempfile.mkdtemp(prefix="drupal-factory-dryrun-")
    try:
        Path(tmp, "composer.json").write_text(branch.json_text)
        Path(tmp, "composer.lock").write_text(branch.lock_text)
        env = dict(os.environ, COMPOSER_NO_INTERACTION="1", COMPOSER_ALLOW_SUPERUSER="1")
        r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, timeout=timeout, env=env, errors="replace")
        out = r.stdout + "\n" + r.stderr
        info.update(parse_lock_operations(out))
        info["nothing_to_modify"] = "Nothing to modify in lock file" in out
        info["ok"] = r.returncode == 0
        if r.returncode != 0:
            info["error"] = "\n".join(l for l in out.splitlines() if l.strip())[:600]
    except FileNotFoundError:
        info["error"] = "composer not found"
    except subprocess.TimeoutExpired:
        info["error"] = f"timed out ({timeout}s)"
    except OSError as e:
        info["error"] = str(e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return info


def parse_lock_operations(out):
    """Lock-file operations of a `composer update --dry-run` output. Only the part before "Installing dependencies from lock file"
    counts: after it composer lists the whole vendor/ of the (empty) throwaway directory."""
    head = out.split("Installing dependencies from lock file")[0]
    res = {"upgrades": [], "installs": [], "removals": []}
    for m in re.finditer(r"^\s*- (Upgrading|Downgrading) (\S+) \((\S+) => (\S+)\)", head, re.M):
        res["upgrades"].append({"package": m.group(2), "from": m.group(3), "to": m.group(4)})
    for m in re.finditer(r"^\s*- Locking (\S+) \((\S+)\)", head, re.M):
        res["installs"].append({"package": m.group(1), "to": m.group(2)})
    for m in re.finditer(r"^\s*- Removing (\S+) \((\S+)\)", head, re.M):
        res["removals"].append({"package": m.group(1), "from": m.group(2)})
    return res


def simulate(branch, names, pins=None, with_deps=False):
    """Dry-run on the pinned (lowest corrective) versions; when that resolution fails, the plain dry-run is run instead and the
    failure of the pinned one is kept in `pin_failed` (never silent: the report says the pin did not hold)."""
    pins = dict(pins or {})
    if not pins:
        return composer_dry_run(branch, names, with_deps=with_deps)
    info = composer_dry_run(branch, names, with_deps=with_deps, pins=pins)
    if info["ok"] or info["nothing_to_modify"]:
        return info
    plain = composer_dry_run(branch, names, with_deps=with_deps)
    plain["pin_failed"] = {"pins": pins, "error": info.get("error")}
    return plain


def collateral_of(sim, own):
    """Packages the simulation adds, removes or moves besides the packages of the action itself (`own`).
    [{package, type: installed|upgraded|downgraded|removed, from, to, jump, major}]; `major` is a major jump of an existing package."""
    out = []
    if not sim or not (sim.get("ok") or sim.get("nothing_to_modify")):
        return out
    for u in sim.get("upgrades") or []:
        if u["package"] in own:
            continue
        down = (vcmp(u["to"], u["from"]) or 0) < 0
        jump = jump_kind(u["to"], u["from"]) if down else jump_kind(u["from"], u["to"])
        out.append({"package": u["package"], "type": "downgraded" if down else "upgraded", "from": u["from"], "to": u["to"], "jump": jump,
                    "major": jump == "major"})
    for u in sim.get("installs") or []:
        if u["package"] not in own:
            out.append({"package": u["package"], "type": "installed", "from": None, "to": u["to"], "jump": None, "major": False})
    for u in sim.get("removals") or []:
        if u["package"] not in own:
            out.append({"package": u["package"], "type": "removed", "from": u["from"], "to": None, "jump": None, "major": False})
    return sorted(out, key=lambda c: (c["type"], c["package"]))


def composer_show(branch, name, version=None, timeout=120):
    """`composer show -a --format=json <name> [version]` run in a throwaway copy (it needs the project's repositories).
    Returns {'versions': [...], 'requires': {...}} or {'error': str}. Network: packagist / packages.drupal.org."""
    cmd = ["composer", "show", "-a", "--format=json", "--no-interaction", name] + ([version] if version else [])
    tmp = tempfile.mkdtemp(prefix="drupal-factory-show-")
    try:
        Path(tmp, "composer.json").write_text(branch.json_text)
        env = dict(os.environ, COMPOSER_NO_INTERACTION="1", COMPOSER_ALLOW_SUPERUSER="1")
        r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, timeout=timeout, env=env, errors="replace")
        try:
            data = json.loads(r.stdout)
        except ValueError:
            return {"error": ((r.stderr or r.stdout).strip()[:300] or f"composer show exit {r.returncode}")}
        return {"versions": data.get("versions") or [], "requires": data.get("requires") or {}}
    except FileNotFoundError:
        return {"error": "composer not found"}
    except subprocess.TimeoutExpired:
        return {"error": f"timed out ({timeout}s)"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _show_cached(branch, name, version=None):
    cache = branch.__dict__.setdefault("_show_cache", {})
    key = (name, version)
    if key not in cache:
        cache[key] = composer_show(branch, name, version)
    return cache[key]


def parent_candidates(branch, blocker, pkg, target, max_versions=8):
    """Published versions of `blocker` above the installed one, oldest first, each with the checks of the rule:
    (1) its constraint on `pkg` accepts `target`; (2) it stays compatible with the installed core, the declared PHP
    platform and the constraints on the other installed packages. Returns {'rows': [...], 'error': str|None}."""
    installed = (branch.pkgs.get(blocker) or {}).get("version")
    first = _show_cached(branch, blocker)
    if "error" in first:
        return {"installed": installed, "rows": [], "error": first["error"]}
    stable = [v for v in first["versions"] if re.match(r"^v?\d+(\.\d+)*$", v) and (vcmp(v, installed) or 0) > 0]
    stable.sort(key=lambda v: vparse(v))
    core = (branch.pkgs.get("drupal/core") or {}).get("version")
    php = ((branch.composer.get("config") or {}).get("platform") or {}).get("php")
    rows = []
    for v in stable[:max_versions]:
        info = _show_cached(branch, blocker, v)
        if "error" in info:
            rows.append({"version": v, "error": info["error"], "eligible": False})
            continue
        req = info["requires"]
        core_req = req.get("drupal/core")
        conflicts = []
        for dep, c in req.items():
            if PLATFORM_RE.match(dep) or dep in (pkg, "drupal/core"):
                continue
            inst = (branch.pkgs.get(dep) or {}).get("version")
            if inst and satisfies(c, inst) is False:
                conflicts.append({"package": dep, "constraint": c, "installed": inst})
        row = {
            "version": v, "requires_target": req.get(pkg), "allows_fix": bool(req.get(pkg)) and satisfies(req[pkg], target) is True,
            "core_constraint": core_req, "core_ok": (satisfies(core_req, core) is not False) if core_req else True,
            "php_constraint": req.get("php"), "php_ok": (satisfies(req["php"], php) is not False) if (php and req.get("php")) else True,
            "conflicts": conflicts,
        }
        row["eligible"] = row["allows_fix"] and row["core_ok"] and row["php_ok"] and not conflicts
        rows.append(row)
    return {"installed": installed, "rows": rows, "error": None}


def resolve_unblocks(branch, pkg, target, max_depth, chain=(), depth=1):
    """Generic rule: when the fix `target` of `pkg` is refused by the constraint of installed parent packages, find for each
    blocking parent the lowest version that allows it and stays compatible; a parent's new version may itself be refused by ITS
    parents: recurse up to `max_depth`, with cycle detection. Returns (unblocks, unresolved): all-or-nothing per blocker."""
    unblocks, unresolved = [], []
    for dep, ver, constraint in branch.dependents(pkg):
        if satisfies(constraint, target) is not False:
            continue
        blocker = {"by": dep, "version": ver, "constraint": constraint}
        if dep not in branch.pkgs:  # composer.json itself
            if depth > 1:
                continue  # a parent's new version outside composer.json's range: reported through root_allows (composer require)
            unresolved.append(dict(blocker, reason="composer.json constraint to widen by hand"))
            continue
        if dep in chain or dep == pkg:
            unresolved.append(dict(blocker, reason=f"dependency cycle ({' -> '.join(list(chain) + [pkg, dep])})"))
            continue
        if depth > max_depth:
            unresolved.append(dict(blocker, reason=f"maximum depth ({max_depth}) exceeded"))
            continue
        cands = parent_candidates(branch, dep, pkg, target)
        if cands["error"]:
            unresolved.append(dict(blocker, reason=f"search impossible: {cands['error']}"))
            continue
        chosen, sub_un, sub_unres, last_reason = None, [], [], None
        for row in cands["rows"]:
            if not row["eligible"]:
                continue
            su, sr = resolve_unblocks(branch, dep, row["version"], max_depth, tuple(chain) + (pkg,), depth + 1)
            if sr:
                last_reason = sr
                continue
            chosen, sub_un = row, su
            break
        if not chosen:
            why = "no published version above the installed one allows the fix while staying compatible (core, PHP, other constraints)"
            if last_reason:
                why = "the versions that allow the fix are themselves refused by their parents: " + "; ".join(
                    f"{x['by']} {x['constraint']} ({x['reason']})" for x in last_reason)
            unresolved.append(dict(blocker, reason=why, checked=cands["rows"]))
            continue
        m = vparse(chosen["version"])[0]
        root = branch.root_require.get(dep) or branch.root_require_dev.get(dep)
        unblocks.append({
            "package": dep, "installed": cands["installed"], "version": chosen["version"],
            "constraint": f"^{m[0]}.{m[1]}" if m[0] else f"^0.{m[1]}", "unblocks": pkg, "depth": depth,
            "requires_target": chosen["requires_target"], "root_constraint": root,
            "root_allows": None if root is None else satisfies(root, chosen["version"]),
            "jump": jump_kind(cands["installed"], chosen["version"]),
            "candidates": [r for r in cands["rows"] if r.get("eligible")], "checked": cands["rows"],
        })
        unblocks.extend(sub_un)
    return unblocks, unresolved


# ---------------------------------------------------------------------------------------------------------------
# Triage
# ---------------------------------------------------------------------------------------------------------------
def jump_kind(installed, target):
    if not target or vparse(installed) is None or vparse(target) is None:
        return "unknown" if target else "none"
    if major(target) > major(installed):
        return "major"
    if minor(target) > minor(installed):
        return "minor"
    return "patch"


def slug_of(pkg):
    return pkg.replace("/", "__")


def branch_target(branch, pkg):
    """Lowest version that fixes every advisory of `pkg` on this branch (None when there is none)."""
    installed = (branch.pkgs.get(pkg) or {}).get("version")
    return vmax([f for f in (fix_for(a["affected_versions"], installed) for a in branch.advisories.get(pkg, [])) if f])


def triage_branch(branch, pkg, dry_run, lookup=False):
    advs = branch.advisories.get(pkg, [])
    installed = (branch.pkgs.get(pkg) or {}).get("version")
    target = branch_target(branch, pkg)
    bounds = sorted({b for a in advs for b in all_fix_bounds(a["affected_versions"])}, key=lambda v: vparse(v) or ((0,), 0, 0))
    blocked = []
    if target:
        for dep, ver, constraint in branch.dependents(pkg):
            if satisfies(constraint, target) is False:
                blocked.append({"by": dep, "version": ver, "constraint": constraint})
    dr = None
    reachable = None
    if dry_run is not None:
        dr = dry_run
        if dr["ok"] or dr["nothing_to_modify"]:
            got = [u for u in dr["upgrades"] if u["package"] == pkg]
            if target:
                reachable = bool(got) and (vcmp(got[0]["to"], target) or 0) >= 0
        elif dr.get("error"):
            reachable = None
    if reachable is False and not blocked and dr and dr.get("nothing_to_modify"):
        blocked.append({"by": "composer.json / lock constraints", "version": None, "constraint": "the simulation changes nothing"})
    unblock = None
    unblock_dry = None
    if blocked and lookup and target:
        un, unres = resolve_unblocks(branch, pkg, target, branch.cfg["unblock_depth"] or branch.grid.get("unblock", {}).get("max_depth", 3))
        unblock = {"list": un, "unresolved": unres}
        if un and not unres:
            names = sorted({u["package"] for u in un}) + [pkg]
            pins = {u["package"]: pin_of(u["version"]) for u in un}
            pins[pkg] = pin_of(target)
            unblock_dry = simulate(branch, names, pins, with_deps=True)
            if unblock_dry["ok"] or unblock_dry["nothing_to_modify"]:
                got = [x for x in unblock_dry["upgrades"] if x["package"] == pkg]
                unblock["validated"] = bool(got) and (vcmp(got[0]["to"], target) or 0) >= 0
            else:
                unblock["validated"] = None
    # what the simulation moves besides the action's own packages: the one of the whole (composite) action when there is one
    sim = unblock_dry if unblock_dry is not None and (unblock_dry["ok"] or unblock_dry["nothing_to_modify"]) else dr
    own = {pkg} | {u["package"] for u in (unblock or {}).get("list") or []}
    collateral = collateral_of(sim, own)
    collateral_updates = [{"package": c["package"], "from": c["from"], "to": c["to"]} for c in collateral if c["type"] in ("upgraded", "downgraded")]
    return {
        "installed": installed,
        "target": target,
        "fix_bounds": bounds,
        "jump": jump_kind(installed, target),
        "advisory_ids": [a["id"] for a in advs],
        "blocked_by": blocked,
        "unblock": unblock,
        "unblock_dry_run": unblock_dry,
        "dry_run": dr,
        "reachable": reachable,
        "collateral_updates": collateral_updates,
        "collateral": collateral,
        "pins": ((sim or {}).get("pins") or {}),
        "pin_failed": (sim or {}).get("pin_failed"),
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


def grid_ceiling(grid, ctx):
    """Generic CAP rule (grid `ceilings`): the strictest matching ceiling, applied AFTER every raise. A cap, never a floor."""
    best = None
    for c in grid.get("ceilings", []):
        if evaluate_when(grid, c["when"], ctx):
            if best is None or grid["levels"].index(c["max_level"]) < grid["levels"].index(best["max_level"]):
                best = {"id": c["id"], "max_level": c["max_level"], "text": c["text"]}
    return best


def exposure_ceiling(grid, action, exploration, trusted_roles=()):
    """Generic CAP from the REAL reachability (grid `exposure_ceilings`). Returns (ceiling|None, note|None).
    It only plays when the exploration says `verified` (with a proof) for EVERY advisory of the maximal severity of the action; the most
    exposed advisory wins (one reachable by an anonymous visitor, or a status unknown/unverifiable/none, means no ceiling).
    `authenticated` counts only when the exported config proves that registration is NOT open (exploration `registration.open` false with evidence):
    open registration = anyone can become authenticated = anonymous; unknown = no ceiling. `trusted` without SECURITY_TRUSTED_ROLES is read as `authenticated`."""
    spec = (grid or {}).get("exposure_ceilings")
    if not spec or not isinstance(exploration, dict):
        return None, None
    table = spec["ceilings"]
    given = {x.get("id"): x for x in exploration.get("per_advisory") or [] if isinstance(x, dict)}
    reg = exploration.get("registration") if isinstance(exploration.get("registration"), dict) else {}
    found, note = [], None
    for adv in [a for a in action["advisories"] if a["severity"] == action["severity_max"]]:
        x = given.get(adv["id"])
        if not x or x.get("status") != "verified" or not x.get("evidence"):
            return None, None
        r = x.get("reachable_by")
        if r == "trusted" and not trusted_roles:
            r = "authenticated"
        if r == "authenticated":
            if reg.get("open") is True:
                return None, ("Registration open to any visitor: an authenticated account is equivalent to anonymous access, no exposure ceiling ("
                              + "; ".join(str(e) for e in (reg.get("evidence") or [])[:2]) + ").")
            if reg.get("open") is not False or not reg.get("evidence"):
                return None, "Registration not established (user.settings configuration missing or without proof): an authenticated account stays treated as unknown, no ceiling."
        if r not in table:
            return None, None
        found.append(r)
    if not found:
        return None, None
    lv = grid["levels"]
    r = max(found, key=lambda k: lv.index(table[k]["max_level"]))
    return {"id": "exposure-" + r, "max_level": table[r]["max_level"], "text": table[r]["text"], "reachable_by": r,
            "advisories": sorted(a["id"] for a in action["advisories"] if a["severity"] == action["severity_max"])}, None


def risk_of_fix(grid, flags):
    spec = grid["fix_risk"]
    high = [f for f in spec["high_if"] if flags.get(f)]
    med = [f for f in spec["medium_if"] if flags.get(f)]
    labels = {
        "major_jump": "major version jump", "fix_blocked": "fix blocked by a constraint", "local_patches": "local patch to replay",
        "custom_usage": "API used by custom code", "minor_jump": "minor version jump", "collateral_updates": "the fix updates other packages",
        "collateral_added": "the fix adds, removes or downgrades packages", "collateral_major": "the fix makes a major version jump on another package", "unblock_update": "the fix also requires updating the parent package that blocks it",
    }
    if high:
        return "high", [labels[f] for f in high + med]
    if med:
        return "medium", [labels[f] for f in med]
    return "low", []


def build_actions(grid, branches, cfg, dry_runs=None, lookup=False):
    """One action per package with at least one advisory on any branch. dry_runs: {(role, pkg): info}."""
    dry_runs = dry_runs or {}
    pkgs = sorted({p for b in branches.values() for p in b.advisories})
    actions = []
    for pkg in pkgs:
        roles = [r for r, b in branches.items() if pkg in b.advisories]
        per = {r: triage_branch(branches[r], pkg, dry_runs.get((r, pkg)), lookup) for r in roles}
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
            for u in per[r]["collateral"]:
                if u["type"] != "installed":
                    collateral.setdefault(u["package"], []).extend(branches[r].patches(u["package"]))
        collateral_patched = {k: v for k, v in collateral.items() if v}
        has_patches = any(patches[r] for r in roles) or bool(collateral_patched)
        collateral_all = []
        for r in roles:
            for c in per[r]["collateral"]:
                same = next((x for x in collateral_all if all(x[k] == c[k] for k in ("package", "type", "from", "to"))), None)
                if same:
                    same["branches"].append(r)
                else:
                    collateral_all.append(dict(c, branches=[r]))
        pins_all, pin_failed = {}, []
        for r in roles:
            pins_all.update(per[r].get("pins") or {})
            if per[r].get("pin_failed"):
                pin_failed.append(dict(per[r]["pin_failed"], branch=r))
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
        def blocked_role(r):
            return bool(per[r]["blocked_by"]) or per[r]["reachable"] is False

        def resolved_role(r):
            u = per[r].get("unblock") or {}
            return bool(u.get("list")) and not u.get("unresolved") and u.get("validated") is not False

        blocked_by = []
        for r in roles:
            for b in per[r]["blocked_by"]:
                if not any(x["by"] == b["by"] and x["constraint"] == b["constraint"] for x in blocked_by):
                    blocked_by.append(dict(b))
        unblock_with, unresolved_all = [], []
        for r in roles:
            u = per[r].get("unblock") or {}
            for x in u.get("list") or []:
                if not any(y["package"] == x["package"] and y["version"] == x["version"] for y in unblock_with):
                    unblock_with.append(dict(x, validated_by_dry_run=u.get("validated"), branches=[r]))
                else:
                    next(y for y in unblock_with if y["package"] == x["package"] and y["version"] == x["version"])["branches"].append(r)
            for x in u.get("unresolved") or []:
                if not any(y["by"] == x["by"] and y["reason"] == x["reason"] for y in unresolved_all):
                    unresolved_all.append(x)
        blocker_usage, blocker_patches = {}, {}
        for r in roles:
            for x in unblock_with:
                bu = branches[r].usage(x["package"])
                blocker_usage.setdefault(r, {})[x["package"]] = {"hit_count": bu["hit_count"], "files": bu["files"], "config_object_count": bu["config_object_count"]}
                pa = branches[r].patches(x["package"])
                if pa:
                    blocker_patches.setdefault(r, {})[x["package"]] = pa
        flags = {
            "major_jump": any(per[r]["jump"] == "major" for r in roles),
            "minor_jump": any(per[r]["jump"] == "minor" for r in roles),
            "unblock_update": any(blocked_role(r) and resolved_role(r) for r in roles),
            "parents_major_jump": any(x["jump"] == "major" for x in unblock_with),
            "parents_custom_usage": any(v["hit_count"] for d in blocker_usage.values() for v in d.values()),
            "parents_local_patches": bool(blocker_patches),
            "fix_blocked": any(blocked_role(r) and not resolved_role(r) for r in roles),
            "local_patches": has_patches,
            "custom_usage": custom_usage,
            "collateral_updates": any(per[r]["collateral_updates"] for r in roles),
            "collateral_added": any(c["type"] in ("installed", "removed", "downgraded") for c in collateral_all),
            "collateral_major": any(c["major"] for c in collateral_all),
        }
        if target is None:
            flags["fix_blocked"] = True
        risk_flags = dict(flags, major_jump=flags["major_jump"] or flags["parents_major_jump"],
                          custom_usage=flags["custom_usage"] or flags["parents_custom_usage"],
                          local_patches=flags["local_patches"] or flags["parents_local_patches"])
        fix_risk, fix_risk_reasons = risk_of_fix(grid, risk_flags)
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
        uncapped = level
        ceiling = grid_ceiling(grid, ctx)
        if ceiling and grid["levels"].index(level) > grid["levels"].index(ceiling["max_level"]):
            level = ceiling["max_level"]
        needs = {"decide": any(evaluate_when(grid, w, ctx) for w in grid["llm"]["decide_when_any"]),
                 "explore": any(evaluate_when(grid, w, ctx) for w in grid["llm"]["explore_when_any"])}
        ignored = cfg["ignore"].get(pkg)
        action = {
            "id": f"update:{pkg}",
            "package": pkg,
            "slug": slug_of(pkg),
            "command": _command(pkg, flags, unblock_with, pins_all),
            "packages": sorted({x["package"] for x in unblock_with}) + [pkg],
            "composite": bool(unblock_with),
            "unresolved_blockers": unresolved_all,
            "pins": pins_all,
            "pin_failed": pin_failed,
            "collateral": collateral_all,
            "blocked_by": blocked_by,
            "unblock_with": unblock_with,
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
            "jump": "major" if flags["major_jump"] else ("minor" if flags["minor_jump"] else ("patch" if target else "none")),
            "advisory_count": len(advs),
            "severity_max": worst,
            "classes": all_classes,
            "advisories": advs,
            "per_branch": per,
            "triage": {
                "scope_note": ("development package (require-dev)" if dev else "production package (require)")
                              + (", transitive" if transitive else ", direct"),
                "drupal_enabled": enabled, "enabled_modules": matched, "enabled_why": enabled_why,
                "drupal_modules": sorted(set(matched) | ({mb.project_name(pkg)} if kind in ("drupal-module", "drupal-theme") else set())),
                "custom_usage": {r: {k: usage[r][k] for k in ("hit_count", "files", "hits", "config_object_count", "config_objects")} for r in roles},
                "patches": {r: patches[r] for r in roles}, "collateral_patches": collateral_patched,
                "chains": {r: via[r] for r in roles}, "blocker_usage": blocker_usage, "blocker_patches": blocker_patches, "via_active": via_active, "via_notes": via_notes,
                "deploy": {r: branches[r].deploy for r in roles},
                "fix_flags": flags, "fix_risk": fix_risk, "fix_risk_reasons": fix_risk_reasons,
                "ambiguous": ambiguous, "known_exploited": known, "watched": watched_reason,
            },
            "grid": {"base_level": base, "level": level, "uncapped_level": uncapped, "adjustments": applied, "ceiling": ceiling, "needs": needs},
            "ignored": ignored,
        }
        actions.append(action)
    return actions


def _command(pkg, flags, unblocks, pins=None):
    """The command of the action. `pins` (the lowest corrective versions the simulation validated) are written as temporary
    `--with` constraints: without them composer picks the latest version the constraints allow, not the lowest fix."""
    withs = "".join(f" --with {k}:{v}" for k, v in sorted((pins or {}).items()))
    if unblocks:
        names = sorted({u["package"] for u in unblocks}) + [pkg]
        wide = [u for u in unblocks if u.get("root_allows") is False]
        if wide:
            req = " ".join(f"{u['package']}:{u['constraint']}" for u in wide)
            return (f"composer require {req} -W && composer update {' '.join(names)} --with-dependencies{withs}"
                    f"  (composer.json must be widened for: {', '.join(u['package'] for u in wide)})")
        return f"composer update {' '.join(names)} --with-dependencies{withs}"
    return f"composer update {pkg}" + (" --with-dependencies" if flags["collateral_updates"] else "") + withs


def _via_status(grid, branches, roles, via, pkg, direct):
    """Is the package reached through something that is really in use? (enabled Drupal module, core, used library)."""
    notes, active = [], False
    for r in roles:
        b = branches[r]
        for root, chain in via[r].items():
            rk = b.kind(b.resolve(root) or root)
            if rk == "drupal-core":
                state, why = True, "core"
            elif rk in ("drupal-module", "drupal-theme"):
                state, _, why = b.enabled(b.resolve(root))
                why = "module enabled" if state else ("module not enabled" if state is False else "activation unknown")
            else:
                u = b.usage(b.resolve(root)) if b.resolve(root) else {"hit_count": 0}
                state, why = (u["hit_count"] > 0), ("used in custom code" if u["hit_count"] else "no custom usage found")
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
COLLATERAL_LABEL = {"installed": "added", "upgraded": "updated", "downgraded": "downgraded", "removed": "removed"}


def collateral_text(c):
    v = {"installed": f"{c['to']}", "removed": f"{c['from']}"}.get(c["type"], f"{c['from']} -> {c['to']}")
    return f"{c['package']} {COLLATERAL_LABEL[c['type']]} ({v})" + (", major jump" if c.get("major") else "")


def human_reasons(action, grid):
    t, g = action["triage"], action["grid"]
    sev = grid["severity_labels"]
    r = []
    worst = [a for a in action["advisories"] if a["severity"] == action["severity_max"]][0]
    r.append(f"Maximum severity: {sev[action['severity_max']]} ({worst['title']}). Severity read from "
             + {"composer": "the severity field of composer", "title": "the advisory title (the composer severity field is empty)", "none": "no source (neither composer field nor title): treated as unknown"}[worst["severity_from"]] + ".")
    r.append(f"{action['advisory_count']} advisories, a single fix: {action['command']} to {action['target'] or 'no known fixed version'}"
             + (f" (published fixes: {', '.join(action['fix_bounds'])})" if len(action['fix_bounds']) > 1 else "") + ".")
    r.append(t["scope_note"] + ("." if not action["dev"] else
             {"no": ". The repository deployment installs with --no-dev: it does not reach production.",
              "yes": ". A composer install without --no-dev ships it (see the evidence).",
              "unknown": ". No composer install command found in the deployment configuration: it cannot be ruled out that it is shipped."}.get(action["dev_installed"], ".")))
    if t["drupal_enabled"] is True:
        r.append(f"Module/theme enabled in the exported configuration ({', '.join(t['enabled_modules'])}).")
    elif t["drupal_enabled"] is False:
        r.append("Module/theme installed but absent from core.extension: not enabled.")
    for role, u in t["custom_usage"].items():
        if u["hit_count"]:
            r.append(f"Usage in custom code on {role}: {u['hit_count']} occurrence(s) in {len(u['files'])} file(s).")
        if u["config_object_count"]:
            r.append(f"{u['config_object_count']} configuration object(s) of the package in the exported configuration ({role}).")
    if t["via_notes"] and action["kind"] == "library":
        r.append("Dependency chain: " + "; ".join(t["via_notes"][:3]) + ".")
    for role, pa in t["patches"].items():
        if pa:
            r.append(f"Local patch(es) on {action['package']} ({role}): {', '.join(p['path'] for p in pa)}: to check after the update.")
    for k in t["collateral_patches"]:
        r.append(f"The fix also updates {k}, which has local patches.")
    if action.get("pins"):
        r.append("Versions pinned by the simulation (temporary --with constraint, composer.json untouched): "
                 + ", ".join(f"{k} {v}" for k, v in sorted(action["pins"].items())) + ": the lowest fixed version, not the latest published.")
    for pf in action.get("pin_failed") or []:
        r.append(f"The pinned resolution ({', '.join(sorted(pf['pins']))}) failed on {pf['branch']}: the unpinned simulation is announced instead ("
                 + (pf.get("error") or "").splitlines()[0][:160] + ").")
    cl = action.get("collateral") or []
    if cl:
        r.append("Collateral effects announced by the simulation: " + "; ".join(collateral_text(c) for c in cl) + ".")
    if action["jump"] == "major":
        r.append("Major version jump: potentially incompatible API.")
    for b in action["blocked_by"]:
        r.append(f"Constraint preventing {action['package']} from being updated alone: {b['by']}{' ' + b['version'] if b['version'] else ''} requires {b['constraint']}.")
    for u in action["unblock_with"]:
        row = next((c for c in u["candidates"] if c["version"] == u["version"]), {})
        r.append(f"Parent to update with the package: {u['package']} {u['installed']} -> {u['version']} (constraint {u['constraint']}), "
                 f"{'which unblocks ' + u['unblocks'] if u['depth'] == 1 else 'at depth ' + str(u['depth']) + ', which unblocks ' + u['unblocks']}"
                 f" (it requires {u['unblocks']} {row.get('requires_target')}); {u['jump']} jump, compatible with core and the installed constraints.")
        if u["root_allows"] is False:
            r.append(f"The composer.json constraint on {u['package']} ({u['root_constraint']}) will have to be widened.")
    if action["unblock_with"]:
        r.append(f"Composite action (a single ticket): {', '.join(action['packages'])} to update together; "
                 + {True: "confirmed by the composer update --dry-run simulation of the whole set.", False: "the simulation of the whole set is inconclusive: to check.",
                    None: "simulation of the whole set unavailable."}[action["unblock_with"][0]["validated_by_dry_run"]]
                 + " The severity stays that of the advisories of the vulnerable package; the risk of the parents is listed here without raising the criticality.")
        for role, d in t["blocker_usage"].items():
            for pk, bu in d.items():
                r.append(f"Usage of {pk} in custom code ({role}): "
                         + (f"{bu['hit_count']} occurrence(s) in {len(bu['files'])} file(s)" if bu["hit_count"] else "no occurrence (no direct call to the package or its classes)") + ".")
        for role, d in t["blocker_patches"].items():
            for pk, pa in d.items():
                r.append(f"Local patch(es) on the parent {pk} ({role}): {', '.join(p['path'] for p in pa)}.")
    for x in action["unresolved_blockers"]:
        r.append(f"BLOCKED: {x['by']}{' ' + x['version'] if x.get('version') else ''} requires {x['constraint']}; {x['reason']}.")
    if action["blocked_by"] and action["target"] and not action["unblock_with"] and not action["unresolved_blockers"]:
        for role, p in action["per_branch"].items():
            ub = p.get("unblock")
            if ub is None:
                r.append(f"Search for an unblocking parent not done ({role}): simulation disabled.")
    if t["fix_risk_reasons"]:
        r.append(f"Fix risk: {t['fix_risk']} ({', '.join(t['fix_risk_reasons'])}).")
    if action["before_merge"]:
        r.append("Present only on the current branch: to fix before the merge (production is not affected).")
    elif action["only_prod"]:
        r.append("Present only on the production branch: already fixed (or absent) on the current branch.")
    if t["known_exploited"]:
        r.append("Known public exploit for: " + ", ".join(t["known_exploited"]) + ".")
    if t["watched"]:
        r.append("Watched package: " + t["watched"])
    for a in g["adjustments"]:
        r.append(f"Grid: {a['text']} ({a['delta']:+d})")
    if g.get("ceiling"):
        c = g["ceiling"]
        capped = g["uncapped_level"] != g["level"]
        r.append(f"Ceiling \"{grid['labels'][c['max_level']]}\": {c['text']}"
                 + (f" Grid level before the ceiling: {grid['labels'][g['uncapped_level']]}, brought down to {grid['labels'][g['level']]}." if capped else " (the grid level is already under the ceiling)."))
    r.append(f"Base level {grid['labels'][g['base_level']]} (severity {sev[action['severity_max']]}), grid level: {grid['labels'][g['level']]}.")
    return r


def sim_text(sim):
    parts = [f"{x['package']} {x['from']} -> {x['to']}" for x in sim["upgrades"]]
    parts += [f"+ {x['package']} {x['to']}" for x in sim.get("installs") or []]
    parts += [f"- {x['package']} {x['from']}" for x in sim.get("removals") or []]
    return ", ".join(parts) or "no change"


def evidence_of(action):
    """Evidence lines; a line that is identical on several branches is written once, tagged 'prod+current'."""
    t = action["triage"]
    items = []  # (kind, detail, role)

    def add(kind, detail, role=None):
        items.append((kind, detail, role))

    add("command", "composer audit --locked --format=json (per branch, on a copy of composer.json/composer.lock read with git show)")
    for role, p in action["per_branch"].items():
        add("value", f"installed version {p['installed']}, fix {p['target']}, jump {p['jump']}", role)
        for c in t["chains"].get(role, {}).values():
            add("chain", "composer why (read from the lock) " + " -> ".join(c), role)
        ub = p.get("unblock") or {}
        for u in ub.get("list", []):
            add("command", f"composer show -a --format=json {u['package']} [version] (temporary copy, network) => " + "; ".join(
                (f"{c['version']}: requires {u['unblocks']} {c.get('requires_target')}, core {c.get('core_constraint')}, "
                 f"{'eligible' if c.get('eligible') else 'refused'}" + (f" (conflicts {c['conflicts']})" if c.get('conflicts') else "")) if "error" not in c else f"{c['version']}: {c['error']}"
                for c in u["checked"]), role)
        ud = p.get("unblock_dry_run")
        if ud:
            ups = sim_text(ud)
            add("command", f"{ud['command']} => " + (ups if (ud["ok"] or ud["nothing_to_modify"]) else f"failed: {ud['error']}"), role)
        dr = p["dry_run"]
        if dr:
            ups = sim_text(dr)
            add("command", f"{dr['command']} => " + (ups if (dr["ok"] or dr["nothing_to_modify"]) else f"failed: {dr['error']}"), role)
        for d in t["deploy"].get(role, {}).get("lines", []):
            add("file", f"{d['file']}:{d['line']} {d['text']}" + ("" if d["decisive"] else "  (CI or dev script: informative, does not decide)"), role)
    add("file", f"{t['enabled_why']} => " + (", ".join(t["enabled_modules"]) or "no matching module"))
    for role, u in t["custom_usage"].items():
        for f, n, text in u["hits"][:6]:
            add("file", f"{f}:{n} {text}", role)
        for f in u["config_objects"][:4]:
            add("file", f"configuration {f}", role)
    for role, pa in t["patches"].items():
        for p in pa:
            add("file", f"patch {p['path']} ({p['source']})", role)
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


def rules_sha(agents_dir=None):
    """Signature of the plugin rules: RULES_VERSION + content of the explorer and decider prompts (they change the verdict)."""
    d = Path(agents_dir or AGENTS_DIR)
    parts = [f"rules:{RULES_VERSION}"]
    for name in RULES_AGENT_FILES:
        try:
            parts.append(sha((d / name).read_text(encoding="utf-8")))
        except OSError:
            parts.append("missing")
    return sha("|".join(parts))[:16]


def action_signature(grid, action, branches, now):
    body = {
        "lock_sha": {r: branches[r].lock_sha for r in action["branches"]},
        "grid_sha": grid["_sha"],
        "rules_sha": rules_sha(),
        "rules_version": RULES_VERSION,
        "advisories_sha": sha(canon(sorted(a["id"] for a in action["advisories"])))[:16],
        "generated_at": iso(now),
    }
    return body


def sign(verdict_core, signature):
    return sha(canon({"v": verdict_core, "s": signature}))[:32]


def signature_state(cached, current_sig, ttl_days, now, grid_sha):
    """'ok' when the cached verdict can be reused, else the reason why it is stale. ttl_days: None = no age limit, 0 = no cache."""
    sig = cached.get("signature") or {}
    if cached.get("digest") != sign(cached.get("verdict_core"), sig):
        return "invalid signature (cache file modified)"
    if sig.get("lock_sha") != current_sig["lock_sha"]:
        return "composer.lock changed since the verdict"
    if sig.get("advisories_sha") != current_sig["advisories_sha"]:
        return "the set of advisories changed since the verdict"
    if sig.get("grid_sha") != grid_sha:
        return "the verdict grid changed since the verdict"
    if sig.get("rules_sha") != current_sig.get("rules_sha"):
        return "plugin rules changed (rules version or agent prompts) since the verdict"
    if ttl_days is not None and ttl_days <= 0:
        return "TTL is 0: no cache"
    try:
        age = now - datetime.strptime(sig["generated_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (KeyError, ValueError):
        return "unreadable signature date"
    if ttl_days is not None and age > timedelta(days=ttl_days):
        return f"verdict older than {ttl_days} days"
    return "ok"


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False) + "\n", encoding="utf-8")


def must_verify(grid, action):
    """Advisories that may not stay unverified: critical ones and the exploitable classes (grid llm.must_verify)."""
    spec = grid["llm"].get("must_verify") or {}
    sev, cls = set(spec.get("severity", [])), set(spec.get("classes", []))
    return [a for a in action["advisories"] if a["severity"] in sev or set(a["classes"]) & cls]


def check_statuses(grid, action, exploration):
    """(ok, why, rows): every must-verify advisory has a status verified|unverifiable, a proof, a reason when unverifiable."""
    rows, missing = [], []
    given = {x.get("id"): x for x in (exploration or {}).get("per_advisory") or [] if isinstance(x, dict)}
    for a in must_verify(grid, action):
        x = given.get(a["id"])
        ev = (x or {}).get("evidence")
        if not x or x.get("status") not in ("verified", "unverifiable") or not ev or not (x.get("reachable_by")):
            missing.append(a["id"])
            continue
        if x["status"] == "unverifiable" and not str(x.get("why") or "").strip():
            missing.append(a["id"])
            continue
        rows.append({"id": a["id"], "title": a["title"], "status": x["status"], "reachable_by": x["reachable_by"],
                     "why": x.get("why"), "evidence": ev if isinstance(ev, list) else [ev]})
    if missing:
        return False, "critical advisory without a verified/unverifiable status with proof (and a reason if unverifiable): " + ", ".join(missing), rows
    return True, "", rows


def validate_llm(grid, kind, data, action, exploration=None, trusted_roles=None):
    """Returns (ok, why). A verdict without reasons and evidence is refused; so is one that leaves a critical advisory without status."""
    if not isinstance(data, dict):
        return False, "not a JSON object"
    ids = sorted(data.get("advisory_ids") or [])
    if ids != sorted(a["id"] for a in action["advisories"]):
        return False, "analysed advisories differ from the current advisories of the action"
    if kind == "decision":
        if data.get("level") not in grid["levels"]:
            return False, f"invalid level ({data.get('level')!r})"
        if not data.get("reasons") or not data.get("evidence"):
            return False, "reasons or evidence missing (no verdict without reasons)"
        ceil = (action.get("grid") or {}).get("ceiling")
        if ceil and grid["levels"].index(data["level"]) > grid["levels"].index(ceil["max_level"]):
            return False, f"level \"{data['level']}\" above the ceiling \"{ceil['max_level']}\" ({ceil['text']})"
        ex, _ = exposure_ceiling(grid, action, exploration, trusted_roles or ())
        if ex and grid["levels"].index(data["level"]) > grid["levels"].index(ex["max_level"]):
            return False, f"level \"{data['level']}\" above the exposure ceiling \"{ex['max_level']}\" ({ex['text']})"
        if must_verify(grid, action):
            ok, why, rows = check_statuses(grid, action, exploration)
            if not ok:
                return False, "decision impossible: " + why
            floor = grid["llm"]["must_verify"].get("prudent_floor", "tomorrow")
            if any(r["status"] == "unverifiable" for r in rows) and grid["levels"].index(data["level"]) < grid["levels"].index(floor):
                return False, f"a critical advisory is unverifiable: the verdict cannot be lower than \"{floor}\" (prudence)"
    else:
        if not data.get("summary") or not data.get("evidence"):
            return False, "summary or evidence missing"
        known = {"anonymous", "authenticated", "trusted", "admin", "none", "unknown"}
        for x in data.get("per_advisory") or []:
            if isinstance(x, dict) and x.get("reachable_by") not in known:
                return False, f"invalid reachable_by for {x.get('id')} ({x.get('reachable_by')!r}) : {', '.join(sorted(known))}"
            if isinstance(x, dict) and x.get("reachable_by") == "trusted" and trusted_roles is not None and not trusted_roles:
                return False, "reachable_by \"trusted\" produced while SECURITY_TRUSTED_ROLES is empty: use \"authenticated\""
        if must_verify(grid, action):
            ok, why, _ = check_statuses(grid, action, data)
            if not ok:
                return False, why
    return True, ""


def assemble_verdicts(grid, actions, branches, cfg, state_dir, now, use_llm=True, merge=False):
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
        refused = None
        llm = None
        ttl = cfg["cache_ttl_days"]
        cached_core = (cached or {}).get("verdict_core") or {}
        if cached and cached_core.get("llm_decision") and not a["ignored"]:
            # An llm/ file already consumed by a previous run (same decision as the cached one) is as stale as the cache: it carries no
            # signature of its own. During `merge` the age is not judged (the files were just written by the analyses of this run).
            st = signature_state(cached, sig, None if merge else ttl, now, grid["_sha"])
            same = decision is not None and decision == cached_core["llm_decision"]
            if st != "ok" and same:
                archive_llm_files(root, a["slug"], now)
                explore, decision = None, None
                a["stale"] = st
        if a["ignored"]:
            verdict = {"level": "not-urgent", "source": "ignored", "grid_level": g["level"], "provisional": False, "stale": None,
                       "reasons": [f"Package ignored by the project profile: {a['ignored']}"] + reasons, "evidence": evidence}
        else:
            level, source, provisional = g["level"], "grid", False
            if explore:
                ok, why = validate_llm(grid, "exploration", explore, a, trusted_roles=cfg.get("trusted_roles") or [])
                if not ok:
                    status_note = f"exploration analysis ignored: {why}"
                    refused = why
                    explore = None
            if decision:
                ok, why = validate_llm(grid, "decision", decision, a, explore, trusted_roles=cfg.get("trusted_roles") or [])
                if not ok:
                    status_note = f"decision ignored: {why}"
                    refused = why
                    decision = None
            if decision is None and cached and use_llm:
                st = signature_state(cached, sig, ttl, now, grid["_sha"])
                if st == "ok" and (cached.get("verdict_core") or {}).get("llm_decision"):
                    decision = cached["verdict_core"]["llm_decision"]
                    explore = explore or (cached["verdict_core"] or {}).get("llm_exploration")
                    status_note = f"decision of the targeted analysis taken from the cache ({cached['signature']['generated_at']})"
                elif (cached.get("verdict_core") or {}).get("llm_decision"):
                    status_note = f"cached verdict stale: {st}"
                    a["stale"] = st
            if decision:
                level, source = decision["level"], "targeted analysis"
                llm = {"decision": decision, "exploration": explore}
            elif explore and not a["grid"]["needs"]["decide"]:
                reasons.append(f"[targeted analysis] exposure: {explore['summary']}")
                for e in explore["evidence"]:
                    evidence.append({"kind": "exploration", "detail": e if isinstance(e, str) else (e.get("detail") or json.dumps(e, ensure_ascii=False))})
                level_note = "The exploration confirms the grid level (no level decision requested for this action)."
                reasons.append(level_note)
                llm = {"decision": None, "exploration": explore}
            elif a["grid"]["needs"]["decide"] or a["grid"]["needs"]["explore"]:
                provisional = True
            # exposure cap (grid exposure_ceilings): the real reachability caps the level, after every raise, cumulated with `ceilings` (lowest wins)
            exp_ceil, exp_note = exposure_ceiling(grid, a, explore, cfg.get("trusted_roles") or [])
            uncapped_level = level
            if exp_ceil and grid["levels"].index(level) > grid["levels"].index(exp_ceil["max_level"]):
                level = exp_ceil["max_level"]
            a["grid"]["exposure_ceiling"] = exp_ceil
            core = {"level": level, "source": source, "llm_decision": decision, "llm_exploration": explore}
            if decision:
                reasons = [f"[targeted analysis] {x}" for x in decision["reasons"]] + (
                    [f"[targeted analysis] exposure: {explore['summary']}"] if explore else []) + [f"[grid, level {grid['labels'][g['level']]}] " + x for x in reasons]
                for e in decision["evidence"]:
                    evidence.append({"kind": "analysis", "detail": e if isinstance(e, str) else (e.get("detail") or json.dumps(e, ensure_ascii=False))})
                if explore:
                    for e in explore["evidence"]:
                        evidence.append({"kind": "exploration", "detail": e if isinstance(e, str) else (e.get("detail") or json.dumps(e, ensure_ascii=False))})
            elif provisional:
                reasons.append("Provisional: the targeted analysis (real exposure) has not decided yet; the grid level is shown out of prudence.")
            verdict = {"level": level, "source": source, "grid_level": g["level"], "provisional": provisional,
                       "stale": a.get("stale"), "reasons": reasons, "evidence": evidence}
            verdict["exposure_ceiling"] = exp_ceil
            verdict["uncapped_level"] = uncapped_level if exp_ceil and uncapped_level != level else None
            if exp_ceil:
                verdict["reasons"].append(
                    f"Exposure ceiling \"{grid['labels'][exp_ceil['max_level']]}\" (reachable only by: {exp_ceil['reachable_by']}): {exp_ceil['text']}"
                    + (f" Level before the ceiling: {grid['labels'][uncapped_level]}, brought down to {grid['labels'][level]}." if verdict["uncapped_level"]
                       else " (the level is already under the ceiling)."))
            if exp_note:
                verdict["reasons"].append(exp_note)
            if status_note:
                verdict["reasons"].append(status_note.capitalize() + ".")
            checks = []
            if explore and must_verify(grid, a):
                checks = check_statuses(grid, a, explore)[2]
            verdict["critical_checks"] = checks
            if checks:
                verdict["reasons"].append("Reachability of the critical advisories: " + "; ".join(
                    f"{c['id']} {c['status']} ({c['reachable_by']})" + (f", unverifiable because: {c['why']}" if c["status"] == "unverifiable" else "")
                    for c in checks) + ".")
            if (provisional or a.get("stale")) and use_llm and not a["ignored"]:
                item = llm_queue_item(grid, a, cached, root, cfg.get("trusted_roles") or [])
                item["refused"] = refused
                queue.append(item)
            # sign and cache
            write_json(cache_path, {"package": a["package"], "verdict_core": core, "signature": sig, "digest": sign(core, sig)})
        verdict["label"] = grid["labels"][verdict["level"]]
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


def archive_llm_files(root, slug, now):
    """Moves the llm/ files of an action to history/stale-<date>/llm/ (nothing is deleted for good)."""
    dest = Path(root) / "history" / f"stale-{now.strftime('%Y%m%d-%H%M%S')}" / "llm"
    for f in sorted((Path(root) / "llm").glob(f"{slug}.*.json")):
        dest.mkdir(parents=True, exist_ok=True)
        shutil.move(str(f), str(dest / f.name))


def archive_state(root, now, llm_only=False):
    """--refresh / --refresh-llm: archives the previous state in history/<kind>-<date>/ and returns the archive path (None if empty).
    --refresh moves cache/, llm/ and the last report; --refresh-llm moves llm/ and cache/actions/ (the decisions) and keeps
    cache/advisories/ (first_seen) with its explorations stripped."""
    root = Path(root)
    dest = root / "history" / f"{'refresh-llm' if llm_only else 'refresh'}-{now.strftime('%Y%m%d-%H%M%S')}"
    moved = []
    def move(rel):
        src = root / rel
        if src.exists():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest / rel))
            moved.append(rel)
    move("llm")
    move("cache/actions")
    if llm_only:
        adv = root / "cache" / "advisories"
        if adv.exists():
            (dest / "cache").mkdir(parents=True, exist_ok=True)
            shutil.copytree(adv, dest / "cache" / "advisories")
            moved.append("cache/advisories (copy)")
            for f in adv.glob("*.json"):
                d = read_json(f)
                if d and d.get("exploration") is not None:
                    d["exploration"] = None
                    write_json(f, d)
    else:
        move("cache/advisories")
        for name in ("report.json", "llm-queue.json"):
            if (root / name).exists():
                dest.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / name, dest / name)
                moved.append(name + " (copy)")
    return str(dest) if moved else None


def llm_queue_item(grid, a, cached, root, trusted_roles=None):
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
        "why": "critical or ambiguous: the real exposure cannot be settled by the script",
        "stale": a.get("stale"),
        "advisory_ids": sorted(x["id"] for x in a["advisories"]),
        "advisories_already_explored": known,
        "must_verify_ids": sorted(x["id"] for x in must_verify(grid, a)),
        "trusted_roles": trusted_roles or [],
        "exposure_rule": "reachable_by: anonymous | authenticated | trusted (a role of trusted_roles) | admin | none | unknown; read user.settings (registration.open) if authenticated; write reasons, evidence and why in English",
        "must_verify_rule": "every advisory of must_verify_ids: status verified|unverifiable + reachable_by + proof (+ why if unverifiable)",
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
    if by_level.get("now"):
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
            errors.append(f"{what}: '{entry}' is not of the form vendor/package::reason")
        elif not reason:
            errors.append(f"{what}: {pkg} without a reason (the reason is mandatory), entry ignored")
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
        "cache_ttl_days": int(env["SECURITY_CACHE_TTL_DAYS"]) if (env.get("SECURITY_CACHE_TTL_DAYS") or "").strip().lstrip("-").isdigit() else None,
        "unblock_depth": int(env.get("SECURITY_UNBLOCK_DEPTH") or 0),
        "trusted_roles": [x for x in re.split(r"[,\s]+", env.get("SECURITY_TRUSTED_ROLES") or "") if x],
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
                note = "" if ref.startswith("origin/") else "local branch (no remote origin/ branch found)"
                if not wanted:
                    note = (note + " " if note else "") + "detected automatically (PROD_BRANCH not set in the profile)"
                return name, ref, out, note
    return None, None, None, f"production branch not found ({wanted or 'main/master'})"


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
            return None, ((r.stderr or r.stdout).strip()[:500] or f"composer audit exit {r.returncode} without JSON")
    except FileNotFoundError:
        return None, "composer not found in PATH"
    except subprocess.TimeoutExpired:
        return None, "composer audit: timed out (network?)"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ensure_git_ignored(repo, state_dir):
    """Everything the plugin writes under <project>/.drupal-factory/ (state, local, logs) must stay out of `git status`.
    When a probe path is not ignored, the WHOLE `/.drupal-factory/` directory (or the state dir if it lives elsewhere in the repo) is added
    to .git/info/exclude (a local file, never tracked: no tracked file is modified). Returns (note, warning), both optional."""
    root = Path(repo).resolve()
    try:
        rel = Path(state_dir).resolve().relative_to(root)
    except ValueError:
        return None, None
    if not rel.parts:
        return None, None
    whole = rel.parts[0] == ".drupal-factory"
    probes = [(rel / "probe").as_posix()] + ([".drupal-factory/local/probe", ".drupal-factory/probe"] if whole else [])
    if all(git(repo, "check-ignore", "-q", p)[0] == 0 for p in probes):
        return None, None
    pattern = "/.drupal-factory/" if whole else "/" + rel.as_posix() + "/"
    rc, path = git(repo, "rev-parse", "--git-path", "info/exclude")
    if rc != 0 or not path:
        return None, f"{pattern} is not ignored by git and .git/info/exclude could not be located: add it to .gitignore."
    exclude = Path(path) if Path(path).is_absolute() else root / path
    try:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
        if pattern not in existing.splitlines():
            exclude.write_text(existing + ("" if not existing or existing.endswith("\n") else "\n") + pattern + "\n", encoding="utf-8")
    except OSError as err:
        return None, f"{pattern} is not ignored by git and .git/info/exclude is not writable ({err}): add it to .gitignore."
    if any(git(repo, "check-ignore", "-q", p)[0] != 0 for p in probes):
        return None, f"{pattern} is still not ignored by git after writing {exclude}: check the ignore rules."
    return f"{pattern} added to {exclude} (local, untracked): the plugin files under it never show in git status.", None


def cmd_run(args):
    cfg = load_cfg()
    grid = load_grid(cfg["grid_file"] or None)
    cfg["fail_on"] = cfg["fail_on"] or grid.get("exit_code", {}).get("fail_on_level", "tomorrow")
    if cfg["cache_ttl_days"] is None:  # unset: default of the grid (7); an explicit 0 means "no cache"
        cfg["cache_ttl_days"] = grid.get("cache", {}).get("ttl_days", 7)
    cfg["unblock_depth"] = cfg["unblock_depth"] or grid.get("unblock", {}).get("max_depth", 3)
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
        notes.append(f"Production branch: {prod_note}.")
    _, cur_name = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    _, cur_rev = git(repo, "rev-parse", "HEAD")
    dirty = git(repo, "status", "--porcelain", "--", "composer.json", "composer.lock")[1]
    if dirty:
        warnings.append("composer.json or composer.lock has uncommitted changes on the current branch: the audit reads the last commit (HEAD), not the working tree.")

    ignored_note, ignored_warning = ensure_git_ignored(repo, out_dir)
    if ignored_note:
        notes.append(ignored_note)
    if ignored_warning:
        warnings.append(ignored_warning)

    if args.refresh or args.refresh_llm:
        arch = archive_state(out_dir, now, llm_only=not args.refresh)
        notes.append(("--refresh" if args.refresh else "--refresh-llm") + ": "
                     + (f"previous state archived in {arch}" if arch else "nothing to archive (no previous state)")
                     + ("; cache and analyses ignored, everything recomputed and requeued." if args.refresh else "; targeted analyses invalidated, the rest is kept."))

    snap_path = out_dir / "snapshot.json"
    audits = {}
    if args.reuse_snapshot and snap_path.exists():
        snap = read_json(snap_path)
        audits = snap["audits"]
        notes.append(f"Snapshot reused (collected {snap['collected_at']}): composer audit was not run again.")
    refs = {"prod": (prod_name, prod_rev, prod_ref)}
    if cur_rev != prod_rev:
        refs["current"] = (cur_name, cur_rev, cur_rev)
    else:
        notes.append(f"The current branch ({cur_name}) is at the same commit as production ({prod_name}): a single branch analysed.")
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
                tgt = branch_target(b, pkg)
                dry_runs[(role, pkg)] = simulate(b, pkg, {pkg: pin_of(tgt)} if tgt else None)
        failed = [f"{r}/{p}" for (r, p), d in dry_runs.items() if not d["ok"] and not d["nothing_to_modify"]]
        if failed:
            warnings.append("composer update --dry-run failed (network, constraints?) for: " + ", ".join(failed) + ". Conclusions about the reachable fix then come from the lock constraints only.")
    else:
        notes.append("composer update --dry-run simulation disabled (--no-dry-run): the reachable fix is deduced from the lock constraints.")

    actions = build_actions(grid, branches, cfg, dry_runs, lookup=not args.no_dry_run)
    queue = assemble_verdicts(grid, actions, branches, cfg, state, now, use_llm=not args.no_llm, merge=args.reuse_snapshot)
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
    print(f"security-audit: {s['actions']} action(s) for {s['advisories']} advisories, "
          + ", ".join(f"{grid['labels'][lv]}: {n}" for lv, n in s["by_level"].items()))
    for a in report["actions"]:
        flag = " [provisional]" if a["verdict"]["provisional"] else ""
        print(f"  {a['verdict']['label']:<18} {a['package']:<28} {a['advisory_count']:>2} adv.  {'/'.join(sorted(set(str(v) for v in a['installed'].values())))} -> {a['target']}"
              f"  [{ 'dev' if a['dev'] else 'prod'}; {a['scope']}{'; before merge' if a['before_merge'] else ''}]{flag}"
              + (f"  composite: {' + '.join(a['packages'])}" if a["composite"] else ""))
    print(f"report: {out_dir / 'report.html'}")
    print(f"queue: {len(queue)} targeted analysis(es): {out_dir / 'llm-queue.json'}")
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
    r.add_argument("--refresh", action="store_true", help="ignore the verdict cache and llm/ files (archived in history/refresh-<date>/), recompute and requeue everything")
    r.add_argument("--refresh-llm", action="store_true", help="invalidate only the targeted analyses (archived), keep the rest")
    r.set_defaults(fn=cmd_run)
    c = sub.add_parser("check-grid")
    c.set_defaults(fn=cmd_check_grid)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
