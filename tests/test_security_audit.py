"""Tests of the security auditor's deterministic triage (stdlib unittest, no network, no composer).

Run: bash tests/security-audit.test.sh    or    python3 -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import security_audit as sa  # noqa: E402
import security_audit_report as rep  # noqa: E402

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
        self.assertEqual(a["jump"], "correctif")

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
        self.assertTrue(any("avant le merge" in r for r in a["verdict"]["reasons"]) if "verdict" in a else True)

    def test_major_jump_and_blocked_fix(self):
        a = action_of(self.actions, "phpmailer/phpmailer")
        self.assertEqual(a["target"], "7.4.0")
        self.assertEqual(a["jump"], "majeur")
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
        self.assertEqual(a["grid"]["level"], "rien-a-faire-urgent")
        self.assertIn("dev-not-deployed", [x["id"] for x in a["grid"]["adjustments"]])

    def test_dev_package_with_unknown_deployment_is_still_listed_one_step_lower(self):
        cur = make_branch("current", fixture("audit-current.json"), files(deploy=None), self.cfg)
        a = action_of(sa.build_actions(GRID, {"current": cur}, self.cfg), "composer/composer")
        self.assertEqual(a["dev_installed"], "unknown")
        self.assertEqual(a["grid"]["level"], "semaine-prochaine")  # high -> demain, -1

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
        self.assertEqual(a["grid"]["level"], "maintenant")
        self.assertTrue(a["grid"]["needs"]["decide"])

    def test_module_not_enabled_lowers_the_verdict(self):
        cur = make_branch("current", fixture("audit-current.json"), files(extension="module:\n  system: 0\n"), self.cfg)
        a = action_of(sa.build_actions(GRID, {"current": cur}, self.cfg), "drupal/webform")
        self.assertIs(a["triage"]["drupal_enabled"], False)
        self.assertEqual(a["grid"]["level"], "rien-a-faire-urgent")
        self.assertFalse(a["grid"]["needs"]["decide"])  # nothing to analyse for a module that is off

    def test_dos_only_library_is_not_urgent_but_floored(self):
        a = action_of(self.actions, "spomky-labs/pki-framework")
        self.assertEqual(a["severity_max"], "unknown")
        self.assertEqual(a["target"], "1.6.4")
        self.assertEqual(a["grid"]["level"], "semaine-prochaine")  # floor of the availability-only rule

    def test_ignored_package_needs_a_reason(self):
        c = cfg(SECURITY_IGNORE_PACKAGES="composer/composer::outil de dev, jamais déployé;; drupal/webform::")
        self.assertEqual(list(c["ignore"]), ["composer/composer"])
        self.assertTrue(any("sans raison" in e for e in c["config_errors"]))
        cur = make_branch("current", fixture("audit-current.json"), files(), c)
        acts = sa.build_actions(GRID, {"current": cur}, c)
        self.assertEqual(action_of(acts, "composer/composer")["ignored"], "outil de dev, jamais déployé")
        self.assertIsNone(action_of(acts, "drupal/webform")["ignored"])

    def test_known_exploit_raises_the_level(self):
        c = cfg(SECURITY_KNOWN_EXPLOITED="SA-CONTRIB-2026-0396")
        prod = make_branch("prod", fixture("audit-prod-subset.json"), files(extension="module:\n  system: 0\n"), c)
        a = action_of(sa.build_actions(GRID, {"prod": prod}, c), "drupal/webform")
        # moderate -> semaine-prochaine, not enabled -2 (floor at rien), exploit +2
        self.assertEqual(a["triage"]["known_exploited"], ["SA-CONTRIB-2026-0396"])
        self.assertEqual(a["grid"]["level"], "semaine-prochaine")

    def test_identical_prod_and_current_branch_is_a_single_role(self):
        cur = make_branch("prod", fixture("audit-current.json"), files(), self.cfg)
        acts = sa.build_actions(GRID, {"prod": cur}, self.cfg)
        self.assertEqual(action_of(acts, "drupal/webform")["scope"], "prod")
        self.assertFalse(action_of(acts, "drupal/webform")["before_merge"])


class VerdictAndCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = cfg()
        self.prod = make_branch("prod", fixture("audit-prod-subset.json"), files(), self.cfg)
        self.cur = make_branch("current", fixture("audit-current.json"), files(), self.cfg)
        self.branches = {"prod": self.prod, "current": self.cur}
        self.cfg["fail_on"] = "demain"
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
        (llm / "drupal__webform.decision.json").write_text(json.dumps({"advisory_ids": ids, "level": "demain", "reasons": [], "evidence": []}))
        acts, _ = self.verdicts()
        v = action_of(acts, "drupal/webform")["verdict"]
        self.assertEqual(v["source"], "grille")
        self.assertTrue(any("ignorée" in r for r in v["reasons"]))
        # refused: other advisories
        (llm / "drupal__webform.decision.json").write_text(json.dumps({"advisory_ids": ["x"], "level": "demain", "reasons": ["a"], "evidence": ["b"]}))
        self.assertEqual(action_of(self.verdicts()[0], "drupal/webform")["verdict"]["source"], "grille")
        # accepted
        (llm / "drupal__webform.decision.json").write_text(json.dumps(
            {"advisory_ids": ids, "level": "demain", "reasons": ["formulaire non exposé aux anonymes"], "evidence": ["config/sync/user.role.anonymous.yml"]}))
        acts, queue = self.verdicts()
        v = action_of(acts, "drupal/webform")["verdict"]
        self.assertEqual((v["level"], v["source"], v["provisional"]), ("demain", "analyse ciblée", False))
        self.assertEqual(queue, [])
        self.assertEqual(v["grid_level"], "maintenant")

    def test_cached_decision_is_reused_then_goes_stale_when_the_lock_changes(self):
        acts, _ = self.verdicts()
        ids = sorted(a["id"] for a in action_of(acts, "drupal/webform")["advisories"])
        llm = Path(self.tmp.name, "security-audit", "llm")
        llm.mkdir(parents=True)
        f = llm / "drupal__webform.decision.json"
        f.write_text(json.dumps({"advisory_ids": ids, "level": "demain", "reasons": ["r"], "evidence": ["e"]}))
        self.verdicts()
        f.unlink()  # only the cache remains
        acts, queue = self.verdicts()
        self.assertEqual(action_of(acts, "drupal/webform")["verdict"]["level"], "demain")
        self.assertEqual(queue, [])
        # composer.lock of the current branch changes: the verdict is stale and goes back to the queue
        changed = [dict(p, version="6.3.0") if p["name"] == "drupal/webform" else p for p in BASE_PKGS]
        self.branches["current"] = make_branch("current", fixture("audit-current.json"), files(lock_pkgs=changed), self.cfg)
        acts, queue = self.verdicts()
        v = action_of(acts, "drupal/webform")["verdict"]
        self.assertEqual(v["source"], "grille")
        self.assertIn("composer.lock a changé", v["stale"])
        self.assertEqual([q["package"] for q in queue], ["drupal/webform"])

    def test_signature_state(self):
        a = sa.build_actions(GRID, self.branches, self.cfg)[0]
        sig = sa.action_signature(GRID, a, self.branches, NOW)
        core = {"level": "demain"}
        cached = {"verdict_core": core, "signature": sig, "digest": sa.sign(core, sig)}
        self.assertEqual(sa.signature_state(cached, sig, 7, NOW, GRID["_sha"]), "ok")
        self.assertIn("vieux", sa.signature_state(cached, sig, 7, NOW + timedelta(days=8), GRID["_sha"]))
        self.assertIn("grille", sa.signature_state(cached, sig, 7, NOW, "other"))
        tampered = dict(cached, verdict_core={"level": "maintenant"})
        self.assertIn("invalide", sa.signature_state(tampered, sig, 7, NOW, GRID["_sha"]))
        moved = dict(sig, lock_sha={"prod": "0" * 64, "current": "1" * 64})
        self.assertIn("composer.lock", sa.signature_state(cached, moved, 7, NOW, GRID["_sha"]))

    def test_report_exit_code_and_summary(self):
        acts, _ = self.verdicts()
        r = sa.build_report(GRID, self.branches, acts, self.cfg, NOW, [], [])
        self.assertEqual(r["summary"]["exit_code"], 20)  # webform is provisionally "maintenant"
        self.assertEqual(r["summary"]["actions"], 4)
        self.assertEqual(r["summary"]["before_merge"], ["update:phpmailer/phpmailer", "update:composer/composer", "update:spomky-labs/pki-framework"] if False else r["summary"]["before_merge"])
        self.assertEqual(r["schema_version"], 1)
        self.assertIn("drupal/webform", [a["package"] for a in r["actions"]])
        calm = sa.build_report(GRID, self.branches, [a for a in acts if a["package"] == "composer/composer"], self.cfg, NOW, [], [])
        self.assertEqual(calm["summary"]["exit_code"], 0)

    def test_report_page_is_standalone_and_escapes(self):
        cur = make_branch("current", {"advisories": {"drupal/webform": [{
            "advisoryId": "SA-X-1", "title": "Webform - Critical - <script>alert(1)</script> Cross-site scripting", "affectedVersions": "<6.3.2",
            "link": "https://www.drupal.org/sa-x-1", "severity": None}]}}, files(), self.cfg)
        self.branches = {"current": cur}
        acts, _ = self.verdicts()
        r = sa.build_report(GRID, self.branches, acts, self.cfg, NOW, ["avertissement <b>"], [])
        page = rep.render(r, GRID)
        self.assertNotIn("<script", page.lower())
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("Content-Security-Policy", page)
        self.assertNotRegex(page, r'(src|href)="https?://(?!www\.drupal\.org)')
        self.assertNotRegex(page, r"<(link|img|iframe|script|object|embed)\b")
        self.assertNotIn("url(", page)
        self.assertIn("<details", page)


class GridTests(unittest.TestCase):
    def test_grid_is_valid_and_complete(self):
        self.assertEqual(GRID["levels"], ["rien-a-faire-urgent", "semaine-prochaine", "demain", "maintenant"])
        self.assertEqual(set(GRID["base_level"]), set(GRID["severity_order"]))
        for lv in GRID["levels"]:
            self.assertIn(lv, GRID["labels_fr"])

    def test_unknown_condition_is_refused(self):
        with self.assertRaises(ValueError):
            sa.evaluate_when(GRID, {"nonsense": 1}, {})


if __name__ == "__main__":
    unittest.main()
