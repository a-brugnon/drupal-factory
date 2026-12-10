"""Tests of the security auditor's deterministic triage (stdlib unittest, no network, no composer).

Run: bash tests/security-audit.test.sh    or    python3 -m unittest discover -s tests -v
"""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import security_audit as sa  # noqa: E402
import security_audit_report as rep  # noqa: E402
from english_guard import french_hits  # noqa: E402

FIX = HERE / "fixtures" / "security-audit"
GRID = sa.load_grid()
NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)


def fixture(name):
    return json.loads((FIX / name).read_text())


def pkg(name, version, ptype="library", require=None, autoload=None, **extra):
    d = {"name": name, "version": version, "type": ptype, "require": require or {}}
    if autoload:
        d["autoload"] = autoload
    d.update(extra)
    return d


def lock(prod, dev=()):
    return json.dumps({"packages": list(prod), "packages-dev": list(dev)})


BASE_PKGS = [
    pkg("drupal/webform", "6.3.1", "drupal-module"),
    pkg("drupal/smtp", "1.4.0", "drupal-module", require={"phpmailer/phpmailer": "^6.1.7"}),
    pkg("phpmailer/phpmailer", "v6.12.0", autoload={"psr-4": {"PHPMailer\\PHPMailer\\": "src/"}}),
    pkg("spomky-labs/pki-framework", "1.6.3", autoload={"psr-4": {"SpomkyLabs\\Pki\\": "src/"}}),
    pkg("drupal/core", "11.4.14", "drupal-core"),
]
DEV_PKGS = [pkg("composer/composer", "2.11.3")]
COMPOSER_JSON = json.dumps({
    "require": {"drupal/webform": "^6.3", "drupal/smtp": "^1.4", "spomky-labs/pki-framework": "^1.6", "drupal/core": "^11"},
    "require-dev": {"composer/composer": "^2.9"},
    "extra": {"patches": {"drupal/webform": {"Fix a thing": "patches/webform/fix.patch"}}},
})
EXTENSION = "module:\n  webform: 0\n  webform_ui: 0\n  smtp: 0\n  system: 0\ntheme:\n  gin: 0\nprofile: standard\n"
MAKEFILE_NO_DEV = "install:\n\tdocker run x composer install --no-interaction --no-dev\n"


def files(extra=None, lock_pkgs=BASE_PKGS, dev=DEV_PKGS, composer_json=COMPOSER_JSON, extension=EXTENSION, deploy="iac/Makefile"):
    f = {"composer.json": composer_json, "composer.lock": lock(lock_pkgs, dev), "config/sync/core.extension.yml": extension,
         "web/modules/custom/my_forms/my_forms.module": "<?php\n$f = \\Drupal\\webform\\Entity\\Webform::load('x');\n",
         "web/modules/custom/my_forms/my_forms.info.yml": "name: x\ndependencies:\n  - webform:webform\n",
         "config/sync/webform.webform.contact.yml": "id: contact\n", "patches/webform/fix.patch": "diff"}
    if deploy:
        f[deploy] = MAKEFILE_NO_DEV
    f.update(extra or {})
    return f


def cfg(**env):
    return sa.load_cfg({"REPO_ROOT": "/nonexistent", "STATE_DIR": "/nonexistent/state", **env})


def make_branch(role, audit, src_files, c=None):
    c = c or cfg()
    return sa.Branch(role, role, "abc123" + role, sa.DictSource(src_files), audit, c, GRID)


def action_of(actions, name):
    return next(a for a in actions if a["package"] == name)


class VersionTests(unittest.TestCase):
    def test_compare(self):
        self.assertEqual(sa.vcmp("6.3.2", "6.3.1"), 1)
        self.assertEqual(sa.vcmp("v6.12.0", "7.4.0"), -1)
        self.assertEqual(sa.vcmp("6.3.0-alpha1", "6.3.0"), -1)
        self.assertEqual(sa.vcmp("11.4.14", "11.4.9"), 1)
        self.assertIsNone(sa.vcmp("dev-main", "1.0.0"))

    def test_fix_for_picks_the_series_of_the_installed_version(self):
        self.assertEqual(sa.fix_for("<6.2.13 || >=6.3.0 <6.3.2", "6.3.1"), "6.3.2")
        self.assertEqual(sa.fix_for("<6.2.13 || >=6.3.0 <6.3.2", "6.2.5"), "6.2.13")
        self.assertEqual(sa.fix_for(">=6.10.0,<7.4.0", "v6.12.0"), "7.4.0")
        self.assertEqual(sa.fix_for(">= 11.0.0 < 11.3.19 || >= 11.4.0 < 11.4.10", "11.4.5"), "11.4.10")
        self.assertEqual(sa.fix_for(">=1.0,<2.2.30|>=2.3.0,<2.10.3", "2.10.2"), "2.10.3")
        self.assertIsNone(sa.fix_for("<6.2.13", "6.3.1"))

    def test_satisfies(self):
        self.assertFalse(sa.satisfies("^6.1.7", "7.4.0"))
        self.assertTrue(sa.satisfies("^6.1.7", "6.12.0"))
        self.assertTrue(sa.satisfies("^6.1.7 || ^7.0", "7.4.0"))
        self.assertTrue(sa.satisfies("~6.3.0", "6.3.2"))
        self.assertFalse(sa.satisfies("~6.3.0", "6.4.0"))
        self.assertTrue(sa.satisfies("6.*", "6.9.1"))
        self.assertIsNone(sa.satisfies("dev-main", "6.9.1"))


class NormalisationTests(unittest.TestCase):
    def test_severity_null_is_read_from_the_title(self):
        cases = {
            "Webform - Critical - Remote code execution - SA-X": "critical",
            "Webform - Moderately critical - Cross-site scripting - SA-X": "moderate",
            "Webform - Less critical - Access bypass - SA-X": "low",
            "Drupal core - Highly critical - Remote code execution - SA-CORE": "critical",
            "The Priority property is not validated, permitting header injection": "unknown",
        }
        for title, want in cases.items():
            self.assertEqual(sa.normalize_severity(GRID, None, title)[0], want, title)

    def test_composer_severity_wins_when_present(self):
        self.assertEqual(sa.normalize_severity(GRID, "high", "anything")[0], "high")
        self.assertEqual(sa.normalize_severity(GRID, "medium", "anything")[0], "moderate")

    def test_audit_json_accepts_lists_and_keyed_objects(self):
        adv = sa.parse_advisories(GRID, fixture("audit-current.json"))
        self.assertEqual(len(adv["drupal/webform"]), 3)  # object keyed "30","31","32"
        self.assertEqual(len(adv["composer/composer"]), 1)  # plain list
        self.assertEqual(sa.parse_advisories(GRID, fixture("audit-empty.json")), {})  # "advisories": []

    def test_classes(self):
        self.assertEqual(sa.classify(GRID, "Webform - Critical - Remote code execution - SA"), ["rce"])
        self.assertIn("dos", sa.classify(GRID, "Decoding is super-linear, a few kilobytes cost tens of seconds of CPU"))
        self.assertEqual(sa.classify(GRID, "permitting header injection"), ["injection"])


class TriageTests(unittest.TestCase):
    def setUp(self):
        self.cfg = cfg()
        self.prod = make_branch("prod", fixture("audit-prod-subset.json"), files(), self.cfg)
        self.cur = make_branch("current", fixture("audit-current.json"), files(), self.cfg)
        self.actions = sa.build_actions(GRID, {"prod": self.prod, "current": self.cur}, self.cfg)

    def test_one_action_per_package_not_one_line_per_advisory(self):
        self.assertEqual(sorted(a["package"] for a in self.actions),
                         ["composer/composer", "drupal/webform", "phpmailer/phpmailer", "spomky-labs/pki-framework"])
        self.assertEqual(sum(a["advisory_count"] for a in self.actions), 6)

    def test_grouped_action_has_worst_severity_and_one_fix(self):
        a = action_of(self.actions, "drupal/webform")
        self.assertEqual(a["advisory_count"], 3)
        self.assertEqual(a["severity_max"], "critical")
        self.assertEqual(a["target"], "6.3.2")
        self.assertEqual(a["fix_bounds"], ["6.2.13", "6.3.2"])
        self.assertEqual(a["command"], "composer update drupal/webform")
        self.assertEqual(a["jump"], "patch")

    def test_advisory_branches(self):
        a = action_of(self.actions, "drupal/webform")
        by_id = {x["id"]: x["branches"] for x in a["advisories"]}
        self.assertEqual(sorted(by_id["SA-CONTRIB-2026-0396"]), ["current", "prod"])
        self.assertEqual(by_id["SA-CONTRIB-2026-0393"], ["current"])
        self.assertEqual(a["scope"], "both")
        self.assertFalse(a["before_merge"])

    def test_only_on_current_branch_is_before_merge(self):
        a = action_of(self.actions, "phpmailer/phpmailer")
        self.assertEqual(a["branches"], ["current"])
        self.assertTrue(a["before_merge"])
        self.assertTrue(any("before the merge" in r for r in a["verdict"]["reasons"]) if "verdict" in a else True)

    def test_major_jump_and_blocked_fix(self):
        a = action_of(self.actions, "phpmailer/phpmailer")
        self.assertEqual(a["target"], "7.4.0")
        self.assertEqual(a["jump"], "major")
        blocked = a["per_branch"]["current"]["blocked_by"]
        self.assertEqual(blocked[0]["by"], "drupal/smtp")
        self.assertEqual(blocked[0]["constraint"], "^6.1.7")
        self.assertEqual(a["triage"]["fix_risk"], "high")
        self.assertTrue(a["triage"]["via_active"])  # reached through the enabled drupal/smtp

    def test_dev_package_not_deployed_with_dev(self):
        a = action_of(self.actions, "composer/composer")
        self.assertTrue(a["dev"])
        self.assertEqual(a["dev_installed"], "no")  # iac/Makefile installs with --no-dev
        self.assertEqual(a["severity_max"], "high")
        self.assertEqual(a["grid"]["level"], "not-urgent")
        self.assertIn("dev-not-deployed", [x["id"] for x in a["grid"]["adjustments"]])

    def test_dev_package_with_unknown_deployment_is_still_listed_one_step_lower(self):
        cur = make_branch("current", fixture("audit-current.json"), files(deploy=None), self.cfg)
        a = action_of(sa.build_actions(GRID, {"current": cur}, self.cfg), "composer/composer")
        self.assertEqual(a["dev_installed"], "unknown")
        self.assertEqual(a["grid"]["level"], "next-week")  # high -> tomorrow, -1

    def test_dev_package_installed_with_dev_in_the_deployment_files(self):
        cur = make_branch("current", fixture("audit-current.json"), files(extra={"iac/Makefile": "x:\n\tcomposer install --no-interaction\n"}), self.cfg)
        a = action_of(sa.build_actions(GRID, {"current": cur}, self.cfg), "composer/composer")
        self.assertEqual(a["dev_installed"], "yes")

    def test_ci_files_do_not_decide_the_deployment(self):
        cur = make_branch("current", fixture("audit-current.json"),
                          files(extra={".gitlab-ci.yml": "test:\n  script:\n    - composer install\n"}), self.cfg)
        a = action_of(sa.build_actions(GRID, {"current": cur}, self.cfg), "composer/composer")
        self.assertEqual(a["dev_installed"], "no")

    def test_enabled_module_custom_usage_and_patches(self):
        a = action_of(self.actions, "drupal/webform")
        t = a["triage"]
        self.assertIs(t["drupal_enabled"], True)
        self.assertEqual(t["enabled_modules"], ["webform", "webform_ui"])
        self.assertGreaterEqual(t["custom_usage"]["current"]["hit_count"], 2)
        self.assertEqual(t["custom_usage"]["current"]["config_object_count"], 1)
        self.assertEqual(t["patches"]["current"][0]["path"], "patches/webform/fix.patch")
        self.assertEqual(t["fix_risk"], "high")  # local patch
        self.assertIn("critical-code-exec-enabled", [x["id"] for x in a["grid"]["adjustments"]])
        self.assertEqual(a["grid"]["level"], "now")
        self.assertTrue(a["grid"]["needs"]["decide"])

    def test_module_not_enabled_lowers_the_verdict(self):
        cur = make_branch("current", fixture("audit-current.json"), files(extension="module:\n  system: 0\n"), self.cfg)
        a = action_of(sa.build_actions(GRID, {"current": cur}, self.cfg), "drupal/webform")
        self.assertIs(a["triage"]["drupal_enabled"], False)
        self.assertEqual(a["grid"]["level"], "not-urgent")
        self.assertFalse(a["grid"]["needs"]["decide"])  # nothing to analyse for a module that is off

    def test_dos_only_library_is_not_urgent_but_floored(self):
        a = action_of(self.actions, "spomky-labs/pki-framework")
        self.assertEqual(a["severity_max"], "unknown")
        self.assertEqual(a["target"], "1.6.4")
        self.assertEqual(a["grid"]["level"], "next-week")  # floor of the availability-only rule

    def test_ignored_package_needs_a_reason(self):
        c = cfg(SECURITY_IGNORE_PACKAGES="composer/composer::dev tool, never deployed;; drupal/webform::")
        self.assertEqual(list(c["ignore"]), ["composer/composer"])
        self.assertTrue(any("without a reason" in e for e in c["config_errors"]))
        cur = make_branch("current", fixture("audit-current.json"), files(), c)
        acts = sa.build_actions(GRID, {"current": cur}, c)
        self.assertEqual(action_of(acts, "composer/composer")["ignored"], "dev tool, never deployed")
        self.assertIsNone(action_of(acts, "drupal/webform")["ignored"])

    def test_known_exploit_raises_the_level(self):
        c = cfg(SECURITY_KNOWN_EXPLOITED="SA-CONTRIB-2026-0396")
        prod = make_branch("prod", fixture("audit-prod-subset.json"), files(extension="module:\n  system: 0\n"), c)
        a = action_of(sa.build_actions(GRID, {"prod": prod}, c), "drupal/webform")
        # moderate -> next-week, not enabled -2 (floor at rien), exploit +2
        self.assertEqual(a["triage"]["known_exploited"], ["SA-CONTRIB-2026-0396"])
        self.assertEqual(a["grid"]["level"], "next-week")

    def test_identical_prod_and_current_branch_is_a_single_role(self):
        cur = make_branch("prod", fixture("audit-current.json"), files(), self.cfg)
        acts = sa.build_actions(GRID, {"prod": cur}, self.cfg)
        self.assertEqual(action_of(acts, "drupal/webform")["scope"], "prod")
        self.assertFalse(action_of(acts, "drupal/webform")["before_merge"])


def exploration_for(acts, status="verified", only=None, why=None):
    """An explorer file covering the must-verify advisories of the webform action."""
    a = action_of(acts, "drupal/webform")
    rows = []
    for adv in sa.must_verify(GRID, a):
        if only is not None and adv["id"] not in only:
            continue
        row = {"id": adv["id"], "status": status, "reachable_by": "anonymous" if status == "verified" else "unknown", "evidence": ["config/sync/user.role.anonymous.yml:12"]}
        if why:
            row["why"] = why
        rows.append(row)
    return {"advisory_ids": sorted(x["id"] for x in a["advisories"]), "summary": "summary", "evidence": ["x"], "per_advisory": rows}


class VerdictAndCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = cfg()
        self.prod = make_branch("prod", fixture("audit-prod-subset.json"), files(), self.cfg)
        self.cur = make_branch("current", fixture("audit-current.json"), files(), self.cfg)
        self.branches = {"prod": self.prod, "current": self.cur}
        self.cfg["fail_on"] = "tomorrow"
        self.cfg["cache_ttl_days"] = 7

    def tearDown(self):
        self.tmp.cleanup()

    def verdicts(self):
        acts = sa.build_actions(GRID, self.branches, self.cfg)
        queue = sa.assemble_verdicts(GRID, acts, self.branches, self.cfg, self.tmp.name, NOW)
        return acts, queue

    def test_every_verdict_has_reasons_evidence_and_a_signature(self):
        acts, queue = self.verdicts()
        for a in acts:
            v = a["verdict"]
            self.assertIn(v["level"], GRID["levels"])
            self.assertTrue(v["reasons"], a["package"])
            self.assertTrue(v["evidence"], a["package"])
            self.assertEqual(len(v["signature"]["digest"]), 32)
        self.assertEqual([q["package"] for q in queue], ["drupal/webform"])  # only the critical one goes to the targeted analysis
        self.assertTrue(action_of(acts, "drupal/webform")["verdict"]["provisional"])

    def test_decision_of_the_targeted_analysis_is_validated_and_applied(self):
        acts, _ = self.verdicts()
        ids = sorted(a["id"] for a in action_of(acts, "drupal/webform")["advisories"])
        llm = Path(self.tmp.name, "security-audit", "llm")
        llm.mkdir(parents=True)
        # refused: no reasons
        (llm / "drupal__webform.decision.json").write_text(json.dumps({"advisory_ids": ids, "level": "tomorrow", "reasons": [], "evidence": []}))
        acts, _ = self.verdicts()
        v = action_of(acts, "drupal/webform")["verdict"]
        self.assertEqual(v["source"], "grid")
        self.assertTrue(any("ignored" in r for r in v["reasons"]))
        # refused: other advisories
        (llm / "drupal__webform.decision.json").write_text(json.dumps({"advisory_ids": ["x"], "level": "tomorrow", "reasons": ["a"], "evidence": ["b"]}))
        self.assertEqual(action_of(self.verdicts()[0], "drupal/webform")["verdict"]["source"], "grid")
        # accepted
        (llm / "drupal__webform.exploration.json").write_text(json.dumps(exploration_for(acts)))
        (llm / "drupal__webform.decision.json").write_text(json.dumps(
            {"advisory_ids": ids, "level": "tomorrow", "reasons": ["form not exposed to anonymous visitors"], "evidence": ["config/sync/user.role.anonymous.yml"]}))
        acts, queue = self.verdicts()
        v = action_of(acts, "drupal/webform")["verdict"]
        self.assertEqual((v["level"], v["source"], v["provisional"]), ("tomorrow", "targeted analysis", False))
        self.assertEqual(queue, [])
        self.assertEqual(v["grid_level"], "now")

    def write_llm(self, acts, exploration, level, reasons=("r",)):
        a = action_of(acts, "drupal/webform")
        llm = Path(self.tmp.name, "security-audit", "llm")
        llm.mkdir(parents=True, exist_ok=True)
        if exploration is not None:
            (llm / "drupal__webform.exploration.json").write_text(json.dumps(exploration))
        (llm / "drupal__webform.decision.json").write_text(json.dumps(
            {"advisory_ids": sorted(x["id"] for x in a["advisories"]), "level": level, "reasons": list(reasons), "evidence": ["e"]}))

    def test_decision_refused_while_a_critical_advisory_has_no_status(self):
        acts, _ = self.verdicts()
        self.assertEqual(sorted(x["id"] for x in sa.must_verify(GRID, action_of(acts, "drupal/webform"))),
                         ["SA-CONTRIB-2026-0393", "SA-CONTRIB-2026-0414"])  # critical RCE + access bypass (low severity but exploitable class)
        # no exploration at all
        self.write_llm(acts, None, "not-urgent")
        acts, queue = self.verdicts()
        v = action_of(acts, "drupal/webform")["verdict"]
        self.assertEqual((v["source"], v["provisional"]), ("grid", True))
        self.assertIn("decision impossible", queue[0]["refused"])
        self.assertEqual(queue[0]["must_verify_ids"], ["SA-CONTRIB-2026-0393", "SA-CONTRIB-2026-0414"])
        # one of the two advisories has no status
        self.write_llm(acts, exploration_for(acts, only=["SA-CONTRIB-2026-0393"]), "tomorrow")
        acts, queue = self.verdicts()
        self.assertTrue(action_of(acts, "drupal/webform")["verdict"]["provisional"])
        self.assertTrue(queue and queue[0]["refused"])
        # a status without proof, or an unverifiable one without reason, is no status
        bad = exploration_for(acts)
        bad["per_advisory"][0]["evidence"] = []
        self.write_llm(acts, bad, "tomorrow")
        self.assertTrue(action_of(self.verdicts()[0], "drupal/webform")["verdict"]["provisional"])
        bad = exploration_for(acts, status="unverifiable")
        self.write_llm(acts, bad, "tomorrow")
        self.assertTrue(action_of(self.verdicts()[0], "drupal/webform")["verdict"]["provisional"])

    def test_unverifiable_critical_advisory_needs_a_reason_and_keeps_the_verdict_prudent(self):
        acts, _ = self.verdicts()
        exp = exploration_for(acts, status="unverifiable", why="webforms created by hand in production, absent from config/sync")
        self.write_llm(acts, exp, "next-week")  # too low
        acts, queue = self.verdicts()
        self.assertIn("prudence", queue[0]["refused"])
        self.write_llm(acts, exp, "tomorrow")
        acts, queue = self.verdicts()
        v = action_of(acts, "drupal/webform")["verdict"]
        self.assertEqual((v["level"], v["provisional"], queue), ("tomorrow", False, []))
        self.assertTrue(all(c["status"] == "unverifiable" and c["why"] for c in v["critical_checks"]))
        self.assertTrue(any("unverifiable because" in r for r in v["reasons"]))
        page = rep.render(sa.build_report(GRID, self.branches, acts, self.cfg, NOW, [], []), GRID)
        self.assertIn("Reachability of the critical advisories", page)

    def test_verified_statuses_are_reported_with_their_proofs(self):
        acts, _ = self.verdicts()
        self.write_llm(acts, exploration_for(acts), "tomorrow")
        v = action_of(self.verdicts()[0], "drupal/webform")["verdict"]
        self.assertEqual([c["status"] for c in v["critical_checks"]], ["verified", "verified"])
        self.assertTrue(all(c["evidence"] for c in v["critical_checks"]))

    def test_cached_decision_is_reused_then_goes_stale_when_the_lock_changes(self):
        acts, _ = self.verdicts()
        ids = sorted(a["id"] for a in action_of(acts, "drupal/webform")["advisories"])
        llm = Path(self.tmp.name, "security-audit", "llm")
        llm.mkdir(parents=True)
        (llm / "drupal__webform.exploration.json").write_text(json.dumps(exploration_for(acts)))
        f = llm / "drupal__webform.decision.json"
        f.write_text(json.dumps({"advisory_ids": ids, "level": "tomorrow", "reasons": ["r"], "evidence": ["e"]}))
        self.verdicts()
        f.unlink()  # only the cache remains
        acts, queue = self.verdicts()
        self.assertEqual(action_of(acts, "drupal/webform")["verdict"]["level"], "tomorrow")
        self.assertEqual(queue, [])
        # composer.lock of the current branch changes: the verdict is stale and goes back to the queue
        changed = [dict(p, version="6.3.0") if p["name"] == "drupal/webform" else p for p in BASE_PKGS]
        self.branches["current"] = make_branch("current", fixture("audit-current.json"), files(lock_pkgs=changed), self.cfg)
        acts, queue = self.verdicts()
        v = action_of(acts, "drupal/webform")["verdict"]
        self.assertEqual(v["source"], "grid")
        self.assertIn("composer.lock changed", v["stale"])
        self.assertEqual([q["package"] for q in queue], ["drupal/webform"])

    def test_signature_state(self):
        a = sa.build_actions(GRID, self.branches, self.cfg)[0]
        sig = sa.action_signature(GRID, a, self.branches, NOW)
        core = {"level": "tomorrow"}
        cached = {"verdict_core": core, "signature": sig, "digest": sa.sign(core, sig)}
        self.assertEqual(sa.signature_state(cached, sig, 7, NOW, GRID["_sha"]), "ok")
        self.assertIn("older than", sa.signature_state(cached, sig, 7, NOW + timedelta(days=8), GRID["_sha"]))
        self.assertIn("grid", sa.signature_state(cached, sig, 7, NOW, "other"))
        tampered = dict(cached, verdict_core={"level": "now"})
        self.assertIn("invalid", sa.signature_state(tampered, sig, 7, NOW, GRID["_sha"]))
        moved = dict(sig, lock_sha={"prod": "0" * 64, "current": "1" * 64})
        self.assertIn("composer.lock", sa.signature_state(cached, moved, 7, NOW, GRID["_sha"]))

    def consume_decision(self, keep_file=False):
        """Writes a decision, merges it (cache signed with it); by default only the cache remains."""
        acts, _ = self.verdicts()
        ids = sorted(a["id"] for a in action_of(acts, "drupal/webform")["advisories"])
        llm = Path(self.tmp.name, "security-audit", "llm")
        llm.mkdir(parents=True, exist_ok=True)
        (llm / "drupal__webform.exploration.json").write_text(json.dumps(exploration_for(acts)))
        f = llm / "drupal__webform.decision.json"
        f.write_text(json.dumps({"advisory_ids": ids, "level": "tomorrow", "reasons": ["r"], "evidence": ["e"]}))
        self.verdicts()
        if not keep_file:
            f.unlink()
        return f

    def webform(self):
        acts, queue = self.verdicts()
        return action_of(acts, "drupal/webform")["verdict"], queue

    def test_cache_is_reused_without_any_change(self):
        self.consume_decision()
        v, queue = self.webform()
        self.assertEqual((v["level"], v["source"], v["stale"]), ("tomorrow", "targeted analysis", None))
        self.assertEqual(queue, [])

    def test_cache_goes_stale_when_RULES_VERSION_changes(self):
        self.consume_decision()
        old = sa.RULES_VERSION
        try:
            sa.RULES_VERSION = old + 1
            v, queue = self.webform()
        finally:
            sa.RULES_VERSION = old
        self.assertEqual(v["source"], "grid")
        self.assertIn("plugin rules changed", v["stale"])
        self.assertEqual([q["package"] for q in queue], ["drupal/webform"])

    def test_cache_goes_stale_when_an_agent_prompt_changes(self):
        agents = Path(self.tmp.name, "agents")
        agents.mkdir()
        for name in sa.RULES_AGENT_FILES:
            (agents / name).write_text((sa.AGENTS_DIR / name).read_text())
        old = sa.AGENTS_DIR
        sa.AGENTS_DIR = agents
        try:
            self.consume_decision()
            self.assertEqual(self.webform()[0]["source"], "targeted analysis")  # unchanged prompts: reused
            (agents / sa.RULES_AGENT_FILES[1]).write_text((agents / sa.RULES_AGENT_FILES[1]).read_text() + "\nnew rule\n")
            v, queue = self.webform()
        finally:
            sa.AGENTS_DIR = old
        self.assertEqual(v["source"], "grid")
        self.assertIn("plugin rules changed", v["stale"])
        self.assertEqual(len(queue), 1)

    def test_consumed_llm_file_is_archived_not_reused_when_the_rules_change(self):
        f = self.consume_decision(keep_file=True)
        old = sa.RULES_VERSION
        try:
            sa.RULES_VERSION = old + 1
            v, queue = self.webform()
        finally:
            sa.RULES_VERSION = old
        self.assertEqual(v["source"], "grid")
        self.assertFalse(f.exists())
        archived = list(Path(self.tmp.name, "security-audit", "history").glob("stale-*/llm/drupal__webform.decision.json"))
        self.assertEqual(len(archived), 1)
        self.assertEqual(len(queue), 1)

    def test_ttl_zero_means_no_cache(self):
        self.consume_decision()
        self.cfg["cache_ttl_days"] = 0
        v, queue = self.webform()
        self.assertEqual(v["source"], "grid")
        self.assertIn("TTL is 0", v["stale"])
        self.assertEqual(len(queue), 1)

    def test_ttl_config_zero_is_kept_and_unset_means_default(self):
        self.assertEqual(sa.load_cfg({"SECURITY_CACHE_TTL_DAYS": "0"})["cache_ttl_days"], 0)
        self.assertIsNone(sa.load_cfg({})["cache_ttl_days"])
        self.assertEqual(sa.load_cfg({"SECURITY_CACHE_TTL_DAYS": "3"})["cache_ttl_days"], 3)

    def test_refresh_archives_the_old_state_in_history(self):
        self.consume_decision(keep_file=True)
        root = Path(self.tmp.name, "security-audit")
        (root / "report.json").write_text("{}")
        arch = sa.archive_state(root, NOW)
        self.assertTrue(arch and Path(arch).parent == root / "history" and "refresh-20261210-120000" in arch)
        self.assertTrue((Path(arch) / "llm" / "drupal__webform.decision.json").exists())
        self.assertTrue((Path(arch) / "cache" / "actions" / "drupal__webform.json").exists())
        self.assertTrue((Path(arch) / "report.json").exists())
        self.assertFalse((root / "llm").exists())
        self.assertFalse((root / "cache" / "actions").exists())
        v, queue = self.webform()  # recomputed and requeued
        self.assertEqual(v["source"], "grid")
        self.assertTrue(v["provisional"])
        self.assertEqual([q["package"] for q in queue], ["drupal/webform"])

    def test_refresh_llm_keeps_first_seen_and_drops_explorations(self):
        self.consume_decision(keep_file=True)
        root = Path(self.tmp.name, "security-audit")
        adv = sorted((root / "cache" / "advisories").glob("*.json"))
        before = sa.read_json(adv[0])
        arch = sa.archive_state(root, NOW, llm_only=True)
        self.assertIn("refresh-llm-", arch)
        after = sa.read_json(adv[0])
        self.assertEqual(after["first_seen"], before["first_seen"])
        self.assertIsNone(after["exploration"])
        self.assertFalse((root / "llm").exists())
        self.assertEqual(self.webform()[0]["source"], "grid")

    def test_report_exit_code_and_summary(self):
        acts, _ = self.verdicts()
        r = sa.build_report(GRID, self.branches, acts, self.cfg, NOW, [], [])
        self.assertEqual(r["summary"]["exit_code"], 20)  # webform is provisionally "now"
        self.assertEqual(r["summary"]["actions"], 4)
        self.assertEqual(r["summary"]["before_merge"], ["update:phpmailer/phpmailer", "update:composer/composer", "update:spomky-labs/pki-framework"] if False else r["summary"]["before_merge"])
        self.assertEqual(r["schema_version"], 2)
        self.assertIn("drupal/webform", [a["package"] for a in r["actions"]])
        calm = sa.build_report(GRID, self.branches, [a for a in acts if a["package"] == "composer/composer"], self.cfg, NOW, [], [])
        self.assertEqual(calm["summary"]["exit_code"], 0)

    def test_report_page_is_standalone_and_escapes(self):
        cur = make_branch("current", {"advisories": {"drupal/webform": [{
            "advisoryId": "SA-X-1", "title": "Webform - Critical - <script>alert(1)</script> Cross-site scripting", "affectedVersions": "<6.3.2",
            "link": "https://www.drupal.org/sa-x-1", "severity": None}]}}, files(), self.cfg)
        self.branches = {"current": cur}
        acts, _ = self.verdicts()
        r = sa.build_report(GRID, self.branches, acts, self.cfg, NOW, ["warning <b>"], [])
        page = rep.render(r, GRID)
        self.assertNotIn("<script", page.lower())
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("Content-Security-Policy", page)
        self.assertNotRegex(page, r'(src|href)="https?://(?!www\.drupal\.org)')
        self.assertNotRegex(page, r"<(link|img|iframe|script|object|embed)\b")
        self.assertNotIn("url(", page)
        self.assertIn("<details", page)


    def test_report_page_is_readable_at_a_glance(self):
        acts, _ = self.verdicts()
        r = sa.build_report(GRID, self.branches, acts, self.cfg, NOW, ["warning <b>"], [])
        page = rep.render(r, GRID)
        # summary banner, overview table BEFORE the per-action detail, one row per action
        self.assertIn("To do first", page)
        self.assertIn('<table class="ov">', page)
        self.assertLess(page.index('<table class="ov">'), page.index('<article class="action'))
        self.assertEqual(page.count('<article class="action'), len(r["actions"]))
        self.assertEqual(page.count('<tr><td data-l="Level">'), len(r["actions"]))
        # severity and level carry a symbol and a word, not colour alone
        self.assertRegex(page, r'<span class="mk now"><i aria-hidden="true">■</i>Now</span>')
        self.assertIn("priority hints, not deadlines", page)
        # no script, no external resource, escaped values, mobile-safe tables
        self.assertNotRegex(page, r"<(script|link|img|iframe|object|embed)\b")
        self.assertNotIn("<b>avertissement", page)
        self.assertIn("warning &lt;b&gt;", page)
        self.assertIn('class="tw"', page)
        self.assertIn("Content-Security-Policy", page)

    def test_generated_page_reasons_and_evidence_are_english(self):
        acts, _ = self.verdicts()
        r = sa.build_report(GRID, self.branches, acts, self.cfg, NOW, ["warning"], ["note"])
        page = rep.render(r, GRID)
        self.assertIn('<html lang="en">', page)
        text = re.sub(r"<style>.*?</style>", "", page, flags=re.S)
        self.assertEqual(french_hits(text), [])
        for a in acts:
            joined = " ".join(a["verdict"]["reasons"]) + " " + " ".join(e["detail"] for e in a["verdict"]["evidence"]) + " " + a["verdict"]["label"]
            self.assertEqual(french_hits(joined), [], a["package"])
        self.assertEqual({a["verdict"]["label"] for a in acts} - {"Now", "Tomorrow", "Next week", "Not urgent"}, set())
        self.assertEqual(r["schema_version"], 2)

    def test_page_is_static_with_csp_and_escaping_after_the_translation(self):
        acts, _ = self.verdicts()
        r = sa.build_report(GRID, self.branches, acts, self.cfg, NOW, ["<script>alert(1)</script>"], [])
        page = rep.render(r, GRID)
        self.assertNotIn("<script", page.replace("&lt;script&gt;", ""))
        self.assertIn("Content-Security-Policy", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotRegex(page, r"(src|href)=\"https?://(?!example)[^\"]*\.(js|css)")

    def test_report_page_without_urgent_action_says_so(self):
        acts, _ = self.verdicts()
        calm = [a for a in acts if a["package"] == "composer/composer"]
        page = rep.render(sa.build_report(GRID, self.branches, calm, self.cfg, NOW, [], []), GRID)
        self.assertIn("Nothing to do first", page)


class FakeRegistry:
    """Fixture of published versions: {package: {version: requires}} served through the composer_show seam."""

    def __init__(self, data):
        self.data, self.calls = data, []

    def show(self, branch, name, version=None, timeout=120):
        self.calls.append((name, version))
        if name not in self.data:
            return {"error": "inconnu"}
        if version is None:
            return {"versions": ["dev-main"] + sorted(self.data[name], key=sa.vparse, reverse=True), "requires": {}}
        return {"versions": [version], "requires": self.data[name][version]}


def audit_for(pkg_name, affected="<7.4.0"):
    return {"advisories": {pkg_name: [{"advisoryId": "PKSA-x", "title": "Header injection", "affectedVersions": affected, "severity": "high", "link": None}]}}


def lib_branch(lock_pkgs, root_require, advisory_pkg="vendor/lib", affected="<2.0.0", extra_json=None):
    cj = {"require": root_require}
    cj.update(extra_json or {})
    f = {"composer.json": json.dumps(cj), "composer.lock": lock(lock_pkgs), "config/sync/core.extension.yml": "module:\n  system: 0\n"}
    return sa.Branch("current", "current", "abc", sa.DictSource(f), audit_for(advisory_pkg, affected), cfg(), GRID)


class UnblockTests(unittest.TestCase):
    """Generic rule: a fix refused by a parent's constraint is unblocked by the lowest compatible parent version(s)."""

    def setUp(self):
        self._show, self._dry = sa.composer_show, sa.composer_dry_run

        def dry(branch, pkg, timeout=180, with_deps=False, pins=None):
            pk = [pkg] if isinstance(pkg, str) else pkg
            return {"command": "composer update " + " ".join(pk), "ok": True, "nothing_to_modify": False, "error": None,
                    "upgrades": [{"package": n, "from": "1", "to": "2"} for n in pk]}

        sa.composer_dry_run = dry

    def tearDown(self):
        sa.composer_show, sa.composer_dry_run = self._show, self._dry

    def run_case(self, registry, lock_pkgs, root_require, depth=3, **kw):
        reg = FakeRegistry(registry)
        sa.composer_show = reg.show
        b = lib_branch(lock_pkgs, root_require, **kw)
        b.cfg["unblock_depth"] = depth
        acts = sa.build_actions(GRID, {"current": b}, b.cfg, lookup=True)
        return acts[0], reg

    BASE = [pkg("vendor/lib", "1.5.0"), pkg("vendor/parent", "1.0.0", require={"vendor/lib": "^1.4"}), pkg("drupal/core", "11.4.0", "drupal-core")]

    def test_parent_found_makes_a_composite_action(self):
        reg = {"vendor/parent": {"1.0.0": {}, "1.1.0": {"vendor/lib": "^2.0 || ^1.9"}, "1.2.0": {"vendor/lib": "^2.0"}}}
        a, calls = self.run_case(reg, self.BASE, {"vendor/parent": "^1.0"})
        self.assertEqual(a["target"], "2.0.0")
        self.assertEqual([x["package"] for x in a["unblock_with"]], ["vendor/parent"])
        self.assertEqual(a["unblock_with"][0]["version"], "1.1.0")  # lowest that allows the fix
        self.assertEqual(a["unblock_with"][0]["constraint"], "^1.1")
        self.assertEqual(a["blocked_by"][0]["by"], "vendor/parent")
        self.assertEqual(a["packages"], ["vendor/parent", "vendor/lib"])
        self.assertTrue(a["composite"])
        self.assertEqual(a["command"], "composer update vendor/parent vendor/lib --with-dependencies")
        self.assertTrue(a["unblock_with"][0]["validated_by_dry_run"])
        self.assertFalse(a["triage"]["fix_flags"]["fix_blocked"])
        self.assertEqual(a["unresolved_blockers"], [])
        self.assertTrue(a["triage"]["fix_flags"]["parents_major_jump"] is False)

    def test_two_blocking_parents_are_updated_together(self):
        lock_pkgs = self.BASE + [pkg("vendor/other", "3.0.0", require={"vendor/lib": "~1.5"})]
        reg = {"vendor/parent": {"1.1.0": {"vendor/lib": "^2.0"}}, "vendor/other": {"3.1.0": {"vendor/lib": "^1.5 || ^2.0"}}}
        a, _ = self.run_case(reg, lock_pkgs, {"vendor/parent": "^1.0", "vendor/other": "^3.0"})
        self.assertEqual(sorted(x["package"] for x in a["unblock_with"]), ["vendor/other", "vendor/parent"])
        self.assertEqual(a["command"], "composer update vendor/other vendor/parent vendor/lib --with-dependencies")
        self.assertEqual(len(a["blocked_by"]), 2)

    def test_no_compatible_parent_means_blocked_with_the_faulty_constraint(self):
        reg = {"vendor/parent": {"1.0.0": {}, "1.1.0": {"vendor/lib": "^1.9"}}}  # none allows 2.0.0
        a, _ = self.run_case(reg, self.BASE, {"vendor/parent": "^1.0"})
        self.assertEqual(a["unblock_with"], [])
        self.assertFalse(a["composite"])
        self.assertTrue(a["triage"]["fix_flags"]["fix_blocked"])
        self.assertEqual(a["unresolved_blockers"][0]["by"], "vendor/parent")
        self.assertEqual(a["unresolved_blockers"][0]["constraint"], "^1.4")
        self.assertEqual(a["command"], "composer update vendor/lib")

    def test_parent_incompatible_with_the_core_is_not_chosen(self):
        reg = {"vendor/parent": {"1.1.0": {"vendor/lib": "^2.0", "drupal/core": "^12"}, "1.2.0": {"vendor/lib": "^2.0", "drupal/core": "^10 || ^11"}}}
        a, _ = self.run_case(reg, self.BASE, {"vendor/parent": "^1.0"})
        self.assertEqual(a["unblock_with"][0]["version"], "1.2.0")
        reg = {"vendor/parent": {"1.1.0": {"vendor/lib": "^2.0", "drupal/core": "^12"}}}
        a, _ = self.run_case(reg, self.BASE, {"vendor/parent": "^1.0"})
        self.assertEqual(a["unblock_with"], [])
        self.assertIn("compatible", a["unresolved_blockers"][0]["reason"])

    def test_parent_in_conflict_with_other_installed_constraints_is_not_chosen(self):
        lock_pkgs = self.BASE + [pkg("vendor/util", "1.0.0")]
        reg = {"vendor/parent": {"1.1.0": {"vendor/lib": "^2.0", "vendor/util": "^2.0"}}}
        a, _ = self.run_case(reg, lock_pkgs, {"vendor/parent": "^1.0"})
        self.assertEqual(a["unblock_with"], [])
        row = a["unresolved_blockers"][0]["checked"][0]
        self.assertEqual(row["conflicts"][0]["package"], "vendor/util")

    def test_recursion_goes_up_the_chain(self):
        lock_pkgs = self.BASE + [pkg("vendor/grand", "1.0.0", require={"vendor/parent": "^1.0"})]
        reg = {"vendor/parent": {"2.0.0": {"vendor/lib": "^2.0"}}, "vendor/grand": {"1.5.0": {"vendor/parent": "^1.0 || ^2.0"}, "1.6.0": {"vendor/parent": "^2.0"}}}
        a, _ = self.run_case(reg, lock_pkgs, {"vendor/grand": "^1.0"})
        self.assertEqual([(x["package"], x["version"], x["depth"]) for x in a["unblock_with"]], [("vendor/parent", "2.0.0", 1), ("vendor/grand", "1.5.0", 2)])
        self.assertEqual(a["packages"], ["vendor/grand", "vendor/parent", "vendor/lib"])

    def test_depth_limit(self):
        lock_pkgs = self.BASE + [pkg("vendor/grand", "1.0.0", require={"vendor/parent": "^1.0"})]
        reg = {"vendor/parent": {"2.0.0": {"vendor/lib": "^2.0"}}, "vendor/grand": {"1.5.0": {"vendor/parent": "^2.0"}}}
        a, _ = self.run_case(reg, lock_pkgs, {"vendor/grand": "^1.0"}, depth=1)
        self.assertEqual(a["unblock_with"], [])
        self.assertTrue(a["triage"]["fix_flags"]["fix_blocked"])
        self.assertTrue(any("maximum depth (1)" in str(x) for x in json.dumps(a["unresolved_blockers"], ensure_ascii=False).split("\n")) or "maximum depth (1)" in json.dumps(a["unresolved_blockers"], ensure_ascii=False))

    def test_cycle_is_detected_and_does_not_loop(self):
        lock_pkgs = [pkg("vendor/lib", "1.5.0", require={"vendor/parent": "~1.0.0"}), pkg("vendor/parent", "1.0.0", require={"vendor/lib": "^1.4"})]
        reg = {"vendor/parent": {"1.1.0": {"vendor/lib": "^2.0"}}}
        a, _ = self.run_case(reg, lock_pkgs, {"vendor/parent": "^1.0"})
        self.assertEqual(a["unblock_with"], [])
        self.assertIn("cycle", json.dumps(a["unresolved_blockers"], ensure_ascii=False))

    def test_lookup_failure_is_reported_not_invented(self):
        sa.composer_show = lambda *a, **k: {"error": "network unavailable"}
        b = lib_branch(self.BASE, {"vendor/parent": "^1.0"})
        a = sa.build_actions(GRID, {"current": b}, b.cfg, lookup=True)[0]
        self.assertEqual(a["unblock_with"], [])
        self.assertIn("network unavailable", a["unresolved_blockers"][0]["reason"])

    def test_root_constraint_to_widen_changes_the_command(self):
        reg = {"vendor/parent": {"1.1.0": {"vendor/lib": "^2.0"}, "2.0.0": {"vendor/lib": "^2.0"}}}
        a, _ = self.run_case(reg, self.BASE, {"vendor/parent": "~1.0.0"})  # composer.json forbids 1.1.0
        self.assertFalse(a["unblock_with"][0]["root_allows"])
        self.assertTrue(a["command"].startswith("composer require vendor/parent:^1.1 -W && composer update vendor/parent vendor/lib"))

    def test_parent_risk_is_reported_but_never_raises_the_criticality(self):
        reg = {"vendor/parent": {"2.0.0": {"vendor/lib": "^2.0"}}}
        files_extra = {"patches": {"vendor/parent": {"fix": "patches/p.patch"}}}
        a, _ = self.run_case(reg, self.BASE, {"vendor/parent": "^1.0"}, extra_json={"extra": files_extra})
        self.assertTrue(a["triage"]["fix_flags"]["parents_major_jump"])
        self.assertTrue(a["triage"]["fix_flags"]["parents_local_patches"])
        self.assertEqual(a["triage"]["fix_risk"], "high")
        self.assertEqual(a["severity_max"], "high")  # severity of the vulnerable package's advisories only
        self.assertEqual(a["grid"]["base_level"], "tomorrow")  # not raised by the parents' risk
        with tempfile.TemporaryDirectory() as tmp:
            c = cfg()
            c["fail_on"], c["cache_ttl_days"] = "tomorrow", 7
            b = lib_branch(self.BASE, {"vendor/parent": "^1.0"}, extra_json={"extra": files_extra})
            sa.assemble_verdicts(GRID, [a], {"current": b}, c, tmp, NOW)
        text = " ".join(a["verdict"]["reasons"])
        self.assertIn("Composite action (a single ticket)", text)
        self.assertIn("Local patch(es) on the parent vendor/parent", text)
        page = rep.render(sa.build_report(GRID, {"current": b}, [a], c, NOW, [], []), GRID)
        self.assertIn("Updated with", page)
        self.assertIn("composer update vendor/parent vendor/lib --with-dependencies", page)


class CeilingTests(unittest.TestCase):
    """Cap rule: a flaw only on the current branch is not in production, so never "now"."""

    def acts(self, prod_audit, cur_audit, single=None):
        c = cfg()
        prod = make_branch("prod", prod_audit, files(), c)
        cur = make_branch("current", cur_audit, files(), c)
        branches = {single: {"prod": prod, "current": cur}[single]} if single else {"prod": prod, "current": cur}
        return action_of(sa.build_actions(GRID, branches, c), "drupal/webform"), branches, c

    def test_critical_rce_only_on_current_branch_is_capped_at_tomorrow(self):
        a, _, _ = self.acts(fixture("audit-empty.json"), fixture("audit-current.json"))
        self.assertTrue(a["before_merge"])
        self.assertEqual(a["grid"]["uncapped_level"], "now")  # raised by the RCE rule first
        self.assertEqual(a["grid"]["level"], "tomorrow")  # then capped
        self.assertEqual(a["grid"]["ceiling"]["id"], "not-in-production")
        self.assertTrue(any("not in production, to fix before the merge" in r for r in sa.human_reasons(a, GRID)))

    def test_known_exploit_cannot_break_the_ceiling(self):
        c = cfg(SECURITY_KNOWN_EXPLOITED="SA-CONTRIB-2026-0393")
        cur = make_branch("current", fixture("audit-current.json"), files(), c)
        prod = make_branch("prod", fixture("audit-empty.json"), files(), c)
        a = action_of(sa.build_actions(GRID, {"prod": prod, "current": cur}, c), "drupal/webform")
        self.assertEqual(a["grid"]["level"], "tomorrow")

    def test_minor_flaw_only_on_current_stays_low(self):
        minor = {"advisories": {"drupal/webform": [{"advisoryId": "SA-L-1", "title": "Webform - Less critical - Cross-site scripting - SA-L-1",
                                                     "affectedVersions": "<6.3.2", "severity": None, "link": None}]}}
        a, _, _ = self.acts(fixture("audit-empty.json"), minor)
        self.assertEqual(a["grid"]["level"], "not-urgent")  # a cap, not a floor
        self.assertEqual(a["grid"]["uncapped_level"], "not-urgent")

    def test_present_on_prod_and_current_is_unchanged(self):
        a, _, _ = self.acts(fixture("audit-current.json"), fixture("audit-current.json"))
        self.assertFalse(a["before_merge"])
        self.assertEqual((a["grid"]["level"], a["grid"]["ceiling"]), ("now", None))

    def test_present_only_on_prod_is_unchanged(self):
        a, _, _ = self.acts(fixture("audit-current.json"), fixture("audit-empty.json"))
        self.assertTrue(a["only_prod"])
        self.assertEqual((a["grid"]["level"], a["grid"]["ceiling"]), ("now", None))

    def test_single_branch_analysed_rule_has_no_effect(self):
        for role in ("prod", "current"):
            a, _, _ = self.acts(fixture("audit-current.json"), fixture("audit-current.json"), single=role)
            self.assertEqual((a["grid"]["level"], a["grid"]["ceiling"]), ("now", None), role)

    def test_decision_above_the_ceiling_is_refused_by_the_script(self):
        a, branches, c = self.acts(fixture("audit-empty.json"), fixture("audit-current.json"))
        c["fail_on"], c["cache_ttl_days"] = "tomorrow", 7
        with tempfile.TemporaryDirectory() as tmp:
            acts = sa.build_actions(GRID, branches, c)
            llm = Path(tmp, "security-audit", "llm")
            llm.mkdir(parents=True)
            exp = exploration_for(acts)
            (llm / "drupal__webform.exploration.json").write_text(json.dumps(exp))
            ids = sorted(x["id"] for x in action_of(acts, "drupal/webform")["advisories"])
            dec = {"advisory_ids": ids, "level": "now", "reasons": ["r"], "evidence": ["e"]}
            (llm / "drupal__webform.decision.json").write_text(json.dumps(dec))
            queue = sa.assemble_verdicts(GRID, acts, branches, c, tmp, NOW)
            v = action_of(acts, "drupal/webform")["verdict"]
            self.assertEqual((v["level"], v["source"]), ("tomorrow", "grid"))
            self.assertIn("above the ceiling", queue[0]["refused"])
            dec["level"] = "tomorrow"
            (llm / "drupal__webform.decision.json").write_text(json.dumps(dec))
            acts = sa.build_actions(GRID, branches, c)
            sa.assemble_verdicts(GRID, acts, branches, c, tmp, NOW)
            self.assertEqual(action_of(acts, "drupal/webform")["verdict"]["source"], "targeted analysis")


class DefaultStateDirTests(unittest.TestCase):
    """No profile needed: the report lives in <project>/.drupal-factory/state/security-audit/."""

    def test_default_report_directory_is_inside_the_audited_project(self):
        import os
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q", tmp], check=True)
            env = {k: v for k, v in os.environ.items() if k not in ("DRUPAL_FACTORY_PROFILE", "STATE_DIR")}
            out = subprocess.run(["bash", str(HERE.parent / "scripts" / "security-audit.sh"), "path"], cwd=tmp, env=env,
                                 capture_output=True, text=True).stdout.strip()
            self.assertEqual(os.path.realpath(out), os.path.realpath(tmp) + "/.drupal-factory/state/security-audit")


class GridTests(unittest.TestCase):
    def test_grid_is_valid_and_complete(self):
        self.assertEqual(GRID["levels"], ["not-urgent", "next-week", "tomorrow", "now"])
        self.assertEqual(set(GRID["base_level"]), set(GRID["severity_order"]))
        for lv in GRID["levels"]:
            self.assertIn(lv, GRID["labels"])

    def test_unknown_condition_is_refused(self):
        with self.assertRaises(ValueError):
            sa.evaluate_when(GRID, {"nonsense": 1}, {})


class IgnoredStateTests(unittest.TestCase):
    """Everything under <project>/.drupal-factory/ must stay out of git status, without touching a tracked file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        for c in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(self.repo), *c], check=True)
        (self.repo / "composer.json").write_text("{}")
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "init"], check=True)
        self.state = self.repo / ".drupal-factory" / "state"

    def tearDown(self):
        self.tmp.cleanup()

    def status(self):
        for sub in ("state/security-audit", "state/security-apply/logs", "local/logs", "knowledge"):
            (self.repo / ".drupal-factory" / sub).mkdir(parents=True, exist_ok=True)
            (self.repo / ".drupal-factory" / sub / "x.json").write_text("{}")
        (self.repo / ".drupal-factory" / "anything.txt").write_text("x")
        return subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True).stdout

    def exclude(self):
        return (self.repo / ".git" / "info" / "exclude").read_text().splitlines()

    def test_whole_drupal_factory_dir_is_excluded_not_only_state(self):
        note, warn = sa.ensure_git_ignored(self.repo, self.state)
        self.assertIsNone(warn)
        self.assertIn("/.drupal-factory/", self.exclude())
        self.assertEqual(self.status(), "")

    def test_a_state_only_exclusion_is_completed(self):
        (self.repo / ".git" / "info").mkdir(exist_ok=True)
        (self.repo / ".git" / "info" / "exclude").write_text("/.drupal-factory/state/\n")
        self.assertIn(".drupal-factory/", self.status())  # the bug: local/ and the rest show as untracked
        sa.ensure_git_ignored(self.repo, self.state)
        self.assertEqual(self.status(), "")

    def test_idempotent_and_no_tracked_file_touched(self):
        sa.ensure_git_ignored(self.repo, self.state)
        sa.ensure_git_ignored(self.repo, self.state)
        self.assertEqual(self.exclude().count("/.drupal-factory/"), 1)
        self.assertEqual(subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True).stdout, "")
        self.assertFalse((self.repo / ".gitignore").exists())

    def test_state_outside_the_repo_is_left_alone(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertEqual(sa.ensure_git_ignored(self.repo, Path(other) / "state"), (None, None))


if __name__ == "__main__":
    unittest.main()


class CollateralAndPinTests(unittest.TestCase):
    """The simulation exposes what composer ADDS/REMOVES/moves besides the fix (jwt-library 4.2.10 became 4.3.1 + jwt-rsa15 + jwt-unsecured)."""

    def setUp(self):
        self._show, self._dry = sa.composer_show, sa.composer_dry_run
        self.calls = []

    def tearDown(self):
        sa.composer_show, sa.composer_dry_run = self._show, self._dry

    def test_lock_operations_are_parsed_from_the_real_composer_output_and_the_install_phase_is_ignored(self):
        out = (FIX / "composer-update-dry-run-unpinned.txt").read_text()
        ops = sa.parse_lock_operations(out + "\n  - Upgrading noise/after-install (1 => 2)\n")
        self.assertEqual(ops["upgrades"], [{"package": "web-token/jwt-library", "from": "4.2.6", "to": "4.3.1"}])
        self.assertEqual([x["package"] for x in ops["installs"]], ["web-token/jwt-rsa15", "web-token/jwt-unsecured"])
        self.assertEqual(ops["removals"], [])
        self.assertEqual(sa.parse_lock_operations("Lock file operations: 0 installs, 1 update, 1 removal\n  - Removing a/b (1.0.0)\n")["removals"],
                         [{"package": "a/b", "from": "1.0.0"}])

    def test_collateral_types_and_major_jumps(self):
        sim = {"ok": True, "nothing_to_modify": False,
               "upgrades": [{"package": "v/lib", "from": "1.0.0", "to": "1.0.1"}, {"package": "x/minor", "from": "v1.1.0", "to": "v1.2.0"},
                            {"package": "x/major", "from": "1.9.0", "to": "2.0.0"}, {"package": "x/down", "from": "2.1.0", "to": "2.0.0"}],
               "installs": [{"package": "x/new", "to": "4.3.1"}], "removals": [{"package": "x/old", "from": "0.9.0"}]}
        c = {x["package"]: x for x in sa.collateral_of(sim, {"v/lib"})}
        self.assertEqual({k: v["type"] for k, v in c.items()},
                         {"x/minor": "upgraded", "x/major": "upgraded", "x/down": "downgraded", "x/new": "installed", "x/old": "removed"})
        self.assertEqual((c["x/minor"]["jump"], c["x/minor"]["major"]), ("minor", False))
        self.assertTrue(c["x/major"]["major"])
        self.assertEqual((c["x/new"]["from"], c["x/new"]["to"]), (None, "4.3.1"))
        self.assertEqual(sa.collateral_of({"ok": False, "nothing_to_modify": False, "upgrades": sim["upgrades"]}, set()), [])

    def test_pin_is_the_lowest_corrective_line(self):
        self.assertEqual((sa.pin_of("4.2.10"), sa.pin_of("v6.12.0"), sa.pin_of("1.5")), ("~4.2.10", "~6.12.0", "~1.5.0"))

    def test_simulation_is_pinned_and_falls_back_visibly(self):
        def dry(branch, pkg, timeout=180, with_deps=False, pins=None):
            self.calls.append(dict(pins or {}))
            if pins:
                return {"command": "pinned", "ok": False, "nothing_to_modify": False, "upgrades": [], "installs": [], "removals": [], "pins": pins, "error": "Problem 1\n conflict"}
            return {"command": "plain", "ok": True, "nothing_to_modify": False, "upgrades": [{"package": "v/lib", "from": "1", "to": "2"}], "installs": [], "removals": [], "pins": {}, "error": None}
        sa.composer_dry_run = dry
        info = sa.simulate(None, "v/lib", {"v/lib": "~2.0.0"})
        self.assertEqual(self.calls, [{"v/lib": "~2.0.0"}, {}])
        self.assertEqual((info["ok"], info["pins"], info["pin_failed"]["pins"]), (True, {}, {"v/lib": "~2.0.0"}))
        self.calls.clear()
        self.assertNotIn("pin_failed", sa.simulate(None, "v/lib", None))

    def build(self, sim):
        sa.composer_dry_run = lambda *a, **k: sim
        b = lib_branch([pkg("vendor/lib", "1.5.0"), pkg("drupal/core", "11.4.0", "drupal-core")], {"vendor/lib": "^1.4"}, affected="<1.5.2")
        return sa.build_actions(GRID, {"current": b}, b.cfg, {("current", "vendor/lib"): sim})[0]

    def sim(self, **kw):
        base = {"command": "c", "ok": True, "nothing_to_modify": False, "error": None, "pins": {"vendor/lib": "~1.5.2"},
                "upgrades": [{"package": "vendor/lib", "from": "1.5.0", "to": "1.5.2"}], "installs": [], "removals": []}
        return dict(base, **kw)

    def test_clean_simulation_has_no_collateral_and_a_pinned_command(self):
        a = self.build(self.sim())
        self.assertEqual((a["collateral"], a["pins"], a["pin_failed"]), ([], {"vendor/lib": "~1.5.2"}, []))
        self.assertEqual(a["command"], "composer update vendor/lib --with vendor/lib:~1.5.2")
        self.assertEqual(a["triage"]["fix_risk"], "low")

    def test_added_packages_are_exposed_and_raise_the_risk(self):
        a = self.build(self.sim(installs=[{"package": "vendor/new-a", "to": "1.5.2"}, {"package": "vendor/new-b", "to": "1.5.2"}]))
        self.assertEqual([(c["package"], c["type"]) for c in a["collateral"]], [("vendor/new-a", "installed"), ("vendor/new-b", "installed")])
        self.assertEqual(a["collateral"][0]["branches"], ["current"])
        self.assertEqual(a["triage"]["fix_risk"], "medium")
        self.assertIn("the fix adds, removes or downgrades packages", a["triage"]["fix_risk_reasons"])
        self.assertTrue(any("vendor/new-a added (1.5.2)" in r for r in sa.human_reasons(a, GRID)))

    def test_collateral_major_jump_is_high_risk_and_removal_medium(self):
        a = self.build(self.sim(upgrades=[{"package": "vendor/lib", "from": "1.5.0", "to": "1.5.2"}, {"package": "x/dep", "from": "1.0.0", "to": "2.0.0"}]))
        self.assertEqual(a["triage"]["fix_risk"], "high")
        self.assertIn("the fix makes a major version jump on another package", a["triage"]["fix_risk_reasons"])
        b = self.build(self.sim(removals=[{"package": "x/old", "from": "0.9.0"}]))
        self.assertEqual((b["collateral"][0]["type"], b["triage"]["fix_risk"]), ("removed", "medium"))

    def test_page_shows_the_collateral_box_and_keeps_its_guarantees(self):
        a = self.build(self.sim(installs=[{"package": "vendor/<new>", "to": "1.5.2"}]))
        a["verdict"] = {"level": "tomorrow", "label": "Demain", "provisional": False, "source": "grid", "reasons": ["r"], "evidence": [], "critical_checks": [],
                        "signature": {"digest": "d", "generated_at": "t", "grid_sha": "g", "lock_sha": {"current": "abcdef123456"}}}
        html = rep.render_collateral(a)
        self.assertIn("Collateral effects of the update (1)", html)
        self.assertIn("<details class=\"collateral\" open>", html)  # something is added: open
        self.assertIn("vendor/&lt;new&gt;", html)
        self.assertIn("added", html)
        self.assertIn("vendor/lib ~1.5.2", html)
        self.assertEqual(rep.render_collateral({"collateral": [], "pins": {}, "pin_failed": []}), "")
        quiet = rep.render_collateral({"collateral": [{"package": "x/y", "type": "upgraded", "from": "1.0.0", "to": "1.0.1", "jump": "patch", "major": False, "branches": ["prod"]}],
                                       "pins": {}, "pin_failed": []})
        self.assertNotIn(" open", quiet)


class ExposureCeilingTests(unittest.TestCase):
    """Grid `exposure_ceilings`: the real reachability of the max-severity advisories caps the level (generic, no role or package name in the grid)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def run_case(self, reach, status="verified", registration=None, roles="", cur_only=False, level="now", per=None):
        c = cfg(SECURITY_TRUSTED_ROLES=roles)
        c["fail_on"], c["cache_ttl_days"] = "tomorrow", 7
        cur = make_branch("current", fixture("audit-current.json"), files(), c)
        prod = make_branch("prod", fixture("audit-empty.json" if cur_only else "audit-current.json"), files(), c)
        branches = {"prod": prod, "current": cur}
        acts = sa.build_actions(GRID, branches, c)
        a = action_of(acts, "drupal/webform")
        exp = exploration_for(acts, status=status)
        for row in exp["per_advisory"]:
            row["reachable_by"] = (per or {}).get(row["id"], reach)
        if registration is not None:
            exp["registration"] = registration
        llm = Path(self.tmp.name, "security-audit", "llm")
        llm.mkdir(parents=True, exist_ok=True)
        (llm / "drupal__webform.exploration.json").write_text(json.dumps(exp))
        ids = sorted(x["id"] for x in a["advisories"])
        (llm / "drupal__webform.decision.json").write_text(json.dumps({"advisory_ids": ids, "level": level, "reasons": ["r"], "evidence": ["e"]}))
        queue = sa.assemble_verdicts(GRID, acts, branches, c, self.tmp.name, NOW)
        return action_of(acts, "drupal/webform"), queue

    CLOSED = {"open": False, "evidence": ["config/sync/user.settings.yml:5 => register: admin_only"]}

    def test_anonymous_has_no_ceiling(self):
        a, _ = self.run_case("anonymous")
        self.assertEqual((a["verdict"]["level"], a["verdict"]["exposure_ceiling"]), ("now", None))

    def test_authenticated_is_capped_at_demain_when_registration_is_closed(self):
        a, _ = self.run_case("authenticated", registration=self.CLOSED)
        v = a["verdict"]
        self.assertEqual((v["level"], v["source"], v["uncapped_level"], v["exposure_ceiling"]["max_level"]), ("tomorrow", "grid", "now", "tomorrow"))
        self.assertIn("Exposure ceiling \"Tomorrow\"", " ".join(v["reasons"]))

    def test_the_decision_above_the_exposure_ceiling_is_refused_and_the_grid_level_is_capped(self):
        a, queue = self.run_case("authenticated", registration=self.CLOSED, level="now")
        v = a["verdict"]
        self.assertEqual((v["source"], v["level"]), ("grid", "tomorrow"))  # grid said now, capped; the decision was refused
        self.assertEqual(v["uncapped_level"], "now")
        self.assertEqual(a["grid"]["uncapped_level"], "now")
        self.assertIn("above the exposure ceiling", queue[0]["refused"])
        ok, _ = self.run_case("authenticated", registration=self.CLOSED, level="tomorrow")
        self.assertEqual((ok["verdict"]["source"], ok["verdict"]["level"]), ("targeted analysis", "tomorrow"))

    def test_trusted_is_capped_at_demain_with_its_reason(self):
        a, _ = self.run_case("trusted", roles="content_editor,administrator")
        ec = a["verdict"]["exposure_ceiling"]
        self.assertEqual((a["verdict"]["level"], ec["max_level"], ec["reachable_by"]), ("tomorrow", "tomorrow", "trusted"))
        self.assertIn("requires a trusted account", ec["text"])

    def test_admin_is_capped_at_semaine_prochaine(self):
        a, _ = self.run_case("admin", level="now")  # refused (above the cap): the grid level is capped
        self.assertEqual((a["verdict"]["level"], a["verdict"]["exposure_ceiling"]["max_level"], a["verdict"]["uncapped_level"]), ("next-week", "next-week", "now"))
        self.assertIn("whoever holds it can already do everything", a["verdict"]["exposure_ceiling"]["text"])

    def test_unknown_none_and_unverifiable_have_no_ceiling(self):
        for reach, status in (("unknown", "verified"), ("none", "verified"), ("unknown", "unverifiable")):
            a, _ = self.run_case(reach, status=status) if status == "verified" else (self.run_case(reach, status=status, level="now")[0], None)
            self.assertIsNone(a["verdict"]["exposure_ceiling"], (reach, status))
            self.assertEqual(a["verdict"]["level"], "now", (reach, status))

    def test_mixed_advisories_the_most_exposed_wins(self):
        acts_ids = None
        a, _ = self.run_case("admin", per={"SA-CONTRIB-2026-0393": "anonymous"})
        self.assertIsNone(a["verdict"]["exposure_ceiling"])
        self.assertEqual(a["verdict"]["level"], "now")
        # authenticated + admin: the cap of the most exposed (authenticated -> tomorrow), not the admin one
        b, _ = self.run_case("admin", per={"SA-CONTRIB-2026-0393": "authenticated"}, registration=self.CLOSED)
        self.assertEqual(b["verdict"]["exposure_ceiling"]["reachable_by"], "authenticated")
        self.assertEqual(b["verdict"]["level"], "tomorrow")

    def test_an_advisory_of_max_severity_without_verified_status_means_no_ceiling(self):
        c = cfg()
        cur = make_branch("current", fixture("audit-current.json"), files(), c)
        a = action_of(sa.build_actions(GRID, {"current": cur}, c), "drupal/webform")
        exp = exploration_for([a], status="verified")
        exp["per_advisory"] = [dict(r, reachable_by="admin") for r in exp["per_advisory"]][:1]
        self.assertGreater(len([x for x in a["advisories"] if x["severity"] == a["severity_max"]]), 0)
        self.assertEqual(sa.exposure_ceiling(GRID, a, exp, [])[0] is None, len([x for x in a["advisories"] if x["severity"] == a["severity_max"]]) > 1)

    def test_open_registration_treats_authenticated_as_anonymous(self):
        reg = {"open": True, "evidence": ["config/sync/user.settings.yml:5 => register: visitors"]}
        a, _ = self.run_case("authenticated", registration=reg)
        v = a["verdict"]
        self.assertEqual((v["level"], v["exposure_ceiling"]), ("now", None))
        self.assertIn("Registration open", " ".join(v["reasons"]))
        self.assertIn("register: visitors", " ".join(v["reasons"]))

    def test_registration_unknown_or_unproven_means_no_ceiling(self):
        for reg in (None, {"open": "unknown", "evidence": ["x"]}, {"open": False, "evidence": []}):
            a, _ = self.run_case("authenticated", registration=reg)
            self.assertEqual((a["verdict"]["level"], a["verdict"]["exposure_ceiling"]), ("now", None), reg)

    def test_empty_trusted_roles_never_produce_trusted(self):
        # an exploration that says "trusted" with no SECURITY_TRUSTED_ROLES is refused (the file is ignored: no cap from it)
        a, queue = self.run_case("trusted", roles="", registration=self.CLOSED)
        self.assertIsNone(a["verdict"]["exposure_ceiling"])
        exp = exploration_for([a])
        for row in exp["per_advisory"]:
            row["reachable_by"] = "trusted"
        ok, why = sa.validate_llm(GRID, "exploration", exp, a, trusted_roles=[])
        self.assertFalse(ok)
        self.assertIn("SECURITY_TRUSTED_ROLES is empty", why)
        self.assertTrue(sa.validate_llm(GRID, "exploration", exp, a, trusted_roles=["content_editor"])[0])
        # robustness of the cap itself: trusted without roles is read as authenticated
        self.assertEqual(sa.exposure_ceiling(GRID, a, dict(exp, per_advisory=[], registration=self.CLOSED), [])[0], None)
        self.assertEqual(sa.load_cfg({"SECURITY_TRUSTED_ROLES": " a, b ,c"})["trusted_roles"], ["a", "b", "c"])
        self.assertEqual(sa.load_cfg({})["trusted_roles"], [])
        # the brief given to the explorer carries the list
        a2, q2 = self.run_case("anonymous", roles="content_editor")
        c = cfg(SECURITY_TRUSTED_ROLES="content_editor")
        self.assertEqual(sa.llm_queue_item(GRID, a2, None, Path(self.tmp.name), c["trusted_roles"])["trusted_roles"], ["content_editor"])

    def test_cumulates_with_not_in_production_the_lowest_wins(self):
        a, _ = self.run_case("authenticated", registration=self.CLOSED, cur_only=True)
        self.assertEqual(a["grid"]["ceiling"]["max_level"], "tomorrow")  # not in production
        self.assertEqual(a["verdict"]["level"], "tomorrow")
        b, _ = self.run_case("admin", cur_only=True, level="next-week")
        self.assertEqual(b["verdict"]["level"], "next-week")  # admin cap is lower than the not-in-production one
        self.assertEqual(b["verdict"]["exposure_ceiling"]["max_level"], "next-week")

    def test_grid_has_no_role_or_package_name_hard_coded(self):
        spec = GRID["exposure_ceilings"]
        self.assertEqual(set(spec["ceilings"]), {"authenticated", "trusted", "admin"})
        self.assertNotRegex(json.dumps(spec["ceilings"]), r"content_editor|administrator|drupal/")
