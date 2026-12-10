"""Tests of the security applicator (stdlib unittest, no network, no composer update).

Run: bash tests/security-apply.test.sh    or    python3 -m unittest discover -s tests -p 'test_security_apply.py' -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import security_apply as ap  # noqa: E402
import security_audit as sa  # noqa: E402

GRID = sa.load_grid()
LEVELS = ["now", "tomorrow"]


def action(pkg, level, installed="1.0.0", target="1.0.1", jump="patch", hits=0, files=(), conf=(), patches=None, collateral=None,
           blocked=None, ignored=None, before_merge=False, dev=False, adv=("A-1",)):
    return {
        "id": f"update:{pkg}", "package": pkg, "command": f"composer update {pkg}", "branches": ["prod", "current"], "before_merge": before_merge,
        "dev": dev, "installed": {"prod": installed, "current": installed}, "target": target, "jump": jump, "ignored": ignored,
        "advisories": [{"id": i, "title": "t " + i, "cve": "CVE-1", "link": "https://x/" + i, "severity": "high"} for i in adv],
        "per_branch": {"prod": {"blocked_by": blocked or []}, "current": {"blocked_by": blocked or []}},
        "triage": {"custom_usage": {"prod": {"hit_count": hits, "files": list(files), "config_objects": list(conf)},
                                    "current": {"hit_count": hits, "files": list(files), "config_objects": list(conf)}},
                   "patches": {"prod": patches or [], "current": patches or []}, "collateral_patches": collateral or {}},
        "verdict": {"level": level, "label": GRID["labels"][level], "provisional": False,
                    "reasons": ["auditor reason"], "evidence": [{"kind": "command", "detail": "composer audit"}]},
    }


def report(*actions, lock="abc"):
    return {"generated_at": "2026-12-10T10:00:00Z", "branches": {"prod": {"name": "main", "lock_sha256": lock},
                                                              "current": {"name": "feat", "lock_sha256": lock}}, "actions": list(actions)}


def sel(rep, **kw):
    kw.setdefault("levels", LEVELS)
    plan = ap.select(rep, GRID, kw.pop("levels"), kw.pop("force", ()), kw.pop("all_flag", False), kw.pop("approved", ()))
    return {d["package"]: d for d in plan["decisions"]}


class Levels(unittest.TestCase):
    def test_default_levels_select_now_and_tomorrow_only(self):
        d = sel(report(action("a/now", "now"), action("a/tom", "tomorrow"), action("a/week", "next-week"), action("a/none", "not-urgent")))
        self.assertEqual({k: v["decision"] for k, v in d.items()}, {"a/now": "apply", "a/tom": "apply", "a/week": "skip", "a/none": "skip"})
        self.assertIn("--force a/week", d["a/week"]["reasons"][0])

    def test_before_merge_action_capped_at_demain_is_applied_and_flagged(self):
        # a flaw only on the current branch is never "now" (auditor ceiling); it is applied by default like any "tomorrow"
        # and the commit goes on the current branch, flagged "avant merge"
        d = sel(report(action("v/only-current", "tomorrow", before_merge=True)))["v/only-current"]
        self.assertEqual((d["decision"], d["before_merge"], d["level"]), ("apply", True, "tomorrow"))

    def test_profile_can_restrict_to_now(self):
        d = sel(report(action("a/now", "now"), action("a/tom", "tomorrow")), levels=["now"])
        self.assertEqual(d["a/tom"]["decision"], "skip")

    def test_parse_levels(self):
        self.assertEqual(ap.parse_levels("", GRID["levels"]), ["now", "tomorrow"])
        self.assertEqual(ap.parse_levels("maintenant,next-week", GRID["levels"]), ["now", "next-week"])
        with self.assertRaises(ValueError):
            ap.parse_levels("maintenant,bientot", GRID["levels"])

    def test_ignored_package_is_skipped(self):
        d = sel(report(action("a/ign", "tomorrow", ignored="dev-only tool")))
        self.assertEqual(d["a/ign"]["decision"], "skip")
        self.assertIn("dev-only tool", d["a/ign"]["reasons"][0])

    def test_unknown_package_in_flags_is_reported(self):
        plan = ap.select(report(action("a/x", "tomorrow")), GRID, LEVELS, force=["a/nope"])
        self.assertEqual(plan["unknown_packages"], ["a/nope"])


class Bypass(unittest.TestCase):
    def test_force_applies_a_non_critical_action_and_traces_it(self):
        d = sel(report(action("a/week", "next-week"), action("a/other", "next-week")), force=["a/week"])
        self.assertEqual(d["a/week"]["decision"], "apply")
        self.assertEqual(d["a/week"]["bypass"]["text"], "applied despite the verdict Next week, reason: flag --force a/week")
        self.assertEqual(d["a/other"]["decision"], "skip")
        self.assertIsNone(d["a/other"]["bypass"])

    def test_all_applies_every_non_critical_action(self):
        d = sel(report(action("a/week", "next-week"), action("a/none", "not-urgent"), action("a/now", "now")), all_flag=True)
        self.assertTrue(all(v["decision"] == "apply" for v in d.values()))
        self.assertIsNotNone(d["a/none"]["bypass"])
        self.assertEqual(d["a/none"]["bypass"]["flag"], "--all")
        self.assertIsNone(d["a/now"]["bypass"], "a selected action is not a bypass")

    def test_no_extra_confirmation_for_a_bypass(self):
        d = sel(report(action("a/week", "next-week")), force=["a/week"])
        self.assertIsNone(d["a/week"]["question"])

    def test_bypass_does_not_cross_hard_stops(self):
        patch = [{"description": "fix", "path": "patches/a.patch"}]
        d = sel(report(action("a/p", "next-week", patches=patch)), force=["a/p"], all_flag=True)
        self.assertEqual(d["a/p"]["decision"], "blocked")
        self.assertEqual(d["a/p"]["impact"]["kind"], "patch-local")


class HardStopsAndImpact(unittest.TestCase):
    BLOCK = [{"branch": "prod", "by": "drupal/smtp", "version": "1.4.0", "constraint": "^6.1.7"}]

    ROOT_BLOCK = [{"branch": "prod", "by": "composer.json / lock constraints", "version": None, "constraint": "the simulation changes nothing"}]

    def mailer(self, **kw):
        return action("p/mailer", "next-week", "6.12.0", "7.4.0", "major", blocked=self.BLOCK, **kw)

    def test_blocked_by_a_parent_is_one_composite_action_without_impact(self):
        a = self.mailer()
        a["unblock_with"] = ["drupal/smtp"]
        a["command"] = "composer update drupal/smtp p/mailer --with-dependencies"
        x = sel(report(a), force=["p/mailer"])["p/mailer"]
        self.assertEqual(x["decision"], "apply")
        self.assertEqual(x["composite"]["parents"], ["drupal/smtp"])
        self.assertEqual(x["command"], "composer update drupal/smtp p/mailer --with-dependencies")
        self.assertEqual(x["proof"]["kind"], "major-without-usage")
        self.assertIsNone(x["question"])

    def test_composite_pins_the_parent_to_the_lowest_compatible_version(self):
        a = self.mailer()
        a["unblock_with"] = [{"package": "drupal/smtp", "version": "1.5.0"}]
        x = sel(report(a), force=["p/mailer"])["p/mailer"]
        # the parent AND the vulnerable package are pinned on their lowest announced version (never the latest allowed)
        self.assertEqual(x["composite"]["with"], {"drupal/smtp": "~1.5.0", "p/mailer": "~7.4.0"})
        a["unblock_with"] = [{"package": "drupal/smtp", "constraint": "^1.5"}]  # no version: the constraint is the only information
        self.assertEqual(sel(report(a), force=["p/mailer"])["p/mailer"]["composite"]["with"]["drupal/smtp"], "^1.5")
        a["unblock_with"] = [{"package": "drupal/smtp", "version": "1.5.0", "constraint": "^1.5"}]  # both: the version wins over the constraint
        self.assertEqual(sel(report(a), force=["p/mailer"])["p/mailer"]["composite"]["with"]["drupal/smtp"], "~1.5.0")

    def test_composite_falls_back_to_blocked_by_when_the_auditor_fields_are_absent(self):
        x = sel(report(self.mailer()), force=["p/mailer"])["p/mailer"]
        self.assertEqual(x["decision"], "apply")
        self.assertEqual(x["composite"]["parents"], ["drupal/smtp"])
        self.assertEqual(x["command"], "composer update drupal/smtp p/mailer --with-dependencies")

    def test_composite_major_with_usage_asks_the_question(self):
        a = self.mailer(hits=2, files=["web/modules/custom/m/src/Mail.php"])
        x = sel(report(a), force=["p/mailer"])["p/mailer"]
        self.assertEqual(x["decision"], "awaiting-user")
        self.assertIn("with drupal/smtp", x["question"])
        self.assertIn("web/modules/custom/m/src/Mail.php", x["question"])

    def test_composite_parent_usage_counts(self):
        def fn(act, package=None):
            return {"hit_count": 4, "files": ["web/modules/custom/m/S.php"], "config_objects": [], "patches": []} if package == "drupal/smtp" else \
                {"hit_count": 0, "files": [], "config_objects": [], "patches": []}
        a = self.mailer()
        plan = ap.select(report(a), GRID, LEVELS, force=["p/mailer"], usage_fn=fn)
        self.assertEqual(plan["decisions"][0]["decision"], "awaiting-user")

    def test_composite_parent_with_local_patch_is_a_stop(self):
        def fn(act, package=None):
            return {"hit_count": 0, "files": [], "config_objects": [], "patches": [{"path": "patches/smtp.patch", "package": "drupal/smtp"}] if package else []}
        plan = ap.select(report(self.mailer()), GRID, LEVELS, force=["p/mailer"], usage_fn=fn)
        self.assertEqual(plan["decisions"][0]["decision"], "blocked")
        self.assertIn("local patch", plan["decisions"][0]["reasons"][-1])

    def test_composite_approved_applies(self):
        a = self.mailer(hits=2, files=["a.php"])
        x = sel(report(a), force=["p/mailer"], approved=["p/mailer"])["p/mailer"]
        self.assertEqual(x["decision"], "apply")
        self.assertIsNone(x["question"])

    def test_blocked_without_unblocking_parent_stays_blocked(self):
        a = action("p/mailer", "next-week", "6.12.0", "7.4.0", "major", blocked=self.ROOT_BLOCK)
        x = sel(report(a), force=["p/mailer"])["p/mailer"]
        self.assertEqual(x["decision"], "blocked")
        a2 = self.mailer()
        a2["unblock_with"] = []
        self.assertEqual(sel(report(a2), force=["p/mailer"])["p/mailer"]["decision"], "blocked")

    def test_local_patch_is_a_stop(self):
        patch = [{"description": "x", "path": "patches/webform/x.patch"}]
        d = sel(report(action("d/webform", "tomorrow", patches=patch)))
        self.assertEqual(d["d/webform"]["decision"], "blocked")
        self.assertIn("patches/webform/x.patch", d["d/webform"]["reasons"][0])

    def test_collateral_patch_is_a_stop(self):
        d = sel(report(action("d/m", "tomorrow", collateral={"other/pkg": [{"description": "y", "path": "patches/other.patch"}]})))
        self.assertEqual(d["d/m"]["decision"], "blocked")

    def test_no_fix_version_is_blocked(self):
        d = sel(report(action("d/m", "now", target=None)))
        self.assertEqual(d["d/m"]["decision"], "blocked")

    def test_major_jump_without_usage_applies_without_asking_and_proves_it(self):
        d = sel(report(action("p/mailer", "tomorrow", "6.12.0", "7.4.0", "major", hits=0)))
        x = d["p/mailer"]
        self.assertEqual(x["decision"], "apply")
        self.assertIsNone(x["question"])
        self.assertEqual(x["proof"]["kind"], "major-without-usage")
        self.assertEqual(x["proof"]["usage"]["hit_count"], 0)

    def test_major_jump_with_usage_asks_and_lists_usages(self):
        d = sel(report(action("p/mailer", "tomorrow", "6.12.0", "7.4.0", "major", hits=3, files=["web/modules/custom/a/src/Mail.php"])))
        x = d["p/mailer"]
        self.assertEqual(x["decision"], "awaiting-user")
        self.assertEqual(x["impact"]["kind"], "major-with-usage")
        self.assertIn("web/modules/custom/a/src/Mail.php", x["question"])
        self.assertIn("--approve p/mailer", x["question"])

    def test_major_jump_with_only_config_usage_is_an_impact(self):
        d = sel(report(action("d/m", "tomorrow", "1.0.0", "2.0.0", "major", conf=["config/sync/m.settings.yml"])))
        self.assertEqual(d["d/m"]["decision"], "awaiting-user")

    def test_approval_resumes_the_action(self):
        d = sel(report(action("p/mailer", "tomorrow", "6.12.0", "7.4.0", "major", hits=3, files=["a.php"])), approved=["p/mailer"])
        self.assertEqual(d["p/mailer"]["decision"], "apply")
        self.assertIn("approved by the user", " ".join(d["p/mailer"]["reasons"]))

    def test_minor_jump_with_usage_is_not_an_impact(self):
        d = sel(report(action("d/webform", "tomorrow", "6.3.1", "6.3.2", "minor", hits=9, files=["a.php"])))
        self.assertEqual(d["d/webform"]["decision"], "apply")

    def test_fresh_usage_function_is_used_when_given(self):
        rep = report(action("p/mailer", "tomorrow", "6.12.0", "7.4.0", "major", hits=0))
        plan = ap.select(rep, GRID, LEVELS, usage_fn=lambda a, package=None: {"hit_count": 2, "files": ["x.php"], "config_objects": []})
        self.assertEqual(plan["decisions"][0]["decision"], "awaiting-user")


class Freshness(unittest.TestCase):
    def test_hash_match_stale_and_missing(self):
        with tempfile.TemporaryDirectory() as t:
            lock = Path(t, "composer.lock")
            lock.write_text('{"packages":[]}')
            h = sa.sha('{"packages":[]}')
            self.assertEqual(ap.freshness(report(lock=h), lock)[0], "fresh")
            self.assertEqual(ap.freshness(report(lock="0" * 64), lock)[0], "stale")
            self.assertEqual(ap.freshness(report(lock=h), Path(t, "nope.lock"))[0], "no-lock")

    def test_only_prod_role_is_used_when_there_is_no_current(self):
        rep = {"branches": {"prod": {"lock_sha256": "h1"}}, "actions": []}
        self.assertEqual(ap.report_lock_hash(rep), ("h1", "prod"))


class Tickets(unittest.TestCase):
    def test_title_and_parent_set_at_creation(self):
        a = action("spomky-labs/pki-framework", "next-week", "1.6.3", "1.6.4")
        dec = sel(report(a), force=["spomky-labs/pki-framework"])["spomky-labs/pki-framework"]
        self.assertEqual(ap.ticket_title(a), "Security update: spomky-labs/pki-framework 1.6.3 -> 1.6.4")
        pl = ap.jira_payload(a, dec, report(a), "ABC-9", "ABC", "Task", ["security"])
        self.assertEqual(pl["fields"]["parent"], {"key": "ABC-9"})
        self.assertEqual(pl["fields"]["summary"], ap.ticket_title(a))
        text = json.dumps(pl["fields"]["description"], ensure_ascii=False)
        for needle in ("A-1", "CVE-1", "https://x/A-1", "auditor reason", "composer audit", "BYPASS", "flag --force"):
            self.assertIn(needle, text)

    def test_commit_message_follows_the_profile_format(self):
        a = action("a/b", "tomorrow", "1.0.0", "1.0.1")
        self.assertEqual(ap.commit_message("[{key}] {type}:{message}", "ABC-12", a), "[ABC-12] fix:update a/b 1.0.0 to 1.0.1 (security)")
        self.assertEqual(ap.commit_message("{type}({key}): {message}", "ABC-12", a), "fix(ABC-12): update a/b 1.0.0 to 1.0.1 (security)")

    def test_adf_groups_bullets(self):
        d = ap.adf(["Titre", "- a", "- b", "", "Fin"])
        self.assertEqual([c["type"] for c in d["content"]], ["paragraph", "bulletList", "paragraph"])


class Audit(unittest.TestCase):
    def _repo(self, t):
        Path(t, "composer.json").write_text("{}")
        Path(t, "composer.lock").write_text("{}")

    def test_reaudit_ok_when_advisory_is_gone(self):
        with tempfile.TemporaryDirectory() as t:
            self._repo(t)
            r = ap.reaudit(t, "a/b", ["A-1"], audit_fn=lambda files: ({"advisories": {}}, None))
            self.assertTrue(r["ok"])

    def test_reaudit_fails_when_advisory_remains(self):
        audit = {"advisories": {"a/b": [{"advisoryId": "A-1", "title": "x", "severity": "high"}], "c/d": [{"advisoryId": "Z", "title": "y"}]}}
        with tempfile.TemporaryDirectory() as t:
            self._repo(t)
            r = ap.reaudit(t, "a/b", ["A-1"], audit_fn=lambda files: (audit, None))
            self.assertFalse(r["ok"])
            self.assertEqual(r["remaining"], ["A-1"])
            self.assertEqual(r["other_advisories"], ["c/d"])

    def test_reaudit_reports_a_failed_audit_as_failure(self):
        with tempfile.TemporaryDirectory() as t:
            self._repo(t)
            self.assertFalse(ap.reaudit(t, "a/b", ["A-1"], audit_fn=lambda files: (None, "network"))["ok"])

    def test_changed_packages(self):
        before = json.dumps({"packages": [{"name": "a/b", "version": "1.0.0"}, {"name": "c/d", "version": "2.0.0"}], "packages-dev": []})
        after = json.dumps({"packages": [{"name": "a/b", "version": "1.0.1"}, {"name": "c/d", "version": "2.0.0"}, {"name": "n/w", "version": "1"}], "packages-dev": []})
        self.assertEqual(ap.changed_packages(before, after), [{"package": "a/b", "from": "1.0.0", "to": "1.0.1"}, {"package": "n/w", "from": None, "to": "1"}])


class Cli(unittest.TestCase):
    """The shell entry point on a throwaway git repository with a profile kept elsewhere (DRUPAL_FACTORY_PROFILE)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.repo = t / "repo"
        self.repo.mkdir()
        for c in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(self.repo), *c], check=True)
        (self.repo / "composer.json").write_text("{}")
        (self.repo / "composer.lock").write_text('{"packages":[]}')
        subprocess.run(["git", "-C", str(self.repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "init"], check=True)
        self.state = t / "state"
        self.profile = t / "profile.env"
        self.profile.write_text(f'STATE_DIR="{self.state}"\nDASHBOARD="off"\nRUNTIME_EXEC=""\nSECURITY_EPIC="ABC-9"\nJIRA_PROJECT_KEY="ABC"\n')
        self.env = dict(os.environ, DRUPAL_FACTORY_PROFILE=str(self.profile))
        self.script = str(HERE.parent / "scripts" / "security-apply.sh")

    def tearDown(self):
        self.tmp.cleanup()

    def run_sh(self, *args):
        return subprocess.run(["bash", self.script, *args], cwd=self.repo, env=self.env, capture_output=True, text=True)

    def write_report(self, lock, *actions):
        d = self.state / "security-audit"
        d.mkdir(parents=True, exist_ok=True)
        (d / "report.json").write_text(json.dumps(report(*actions, lock=lock)))

    def test_no_report_exit_5(self):
        r = self.run_sh("check")
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertIn("run /drupal-factory:module-security-audit", r.stderr)

    def test_stale_report_exit_4(self):
        self.write_report("0" * 64, action("a/b", "tomorrow"))
        r = self.run_sh("check")
        self.assertEqual(r.returncode, 4)
        self.assertIn("stale", r.stdout)

    def test_check_writes_a_plan_with_bypass_and_question(self):
        h = sa.sha('{"packages":[]}')
        acts = [action("a/now", "now"), action("a/week", "next-week"),
                action("a/major", "tomorrow", "1.0.0", "2.0.0", "major", hits=2, files=["web/modules/custom/x/A.php"])]
        self.write_report(h, *acts)
        r = self.run_sh("check", "--report-usage", "--force", "a/week", "--non-interactive")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        plan = json.loads((self.state / "security-apply" / "plan.json").read_text())
        dec = {d["package"]: d for d in plan["decisions"]}
        self.assertEqual(dec["a/now"]["decision"], "apply")
        self.assertEqual(dec["a/week"]["bypass"]["flag"], "--force a/week")
        self.assertEqual(dec["a/major"]["decision"], "awaiting-user")
        self.assertIn("applied despite the verdict Next week", r.stdout)
        journal = (self.state / "security-apply" / "journal.jsonl").read_text()
        self.assertIn("BYPASS a/week", journal)
        self.assertIn("AWAITING-USER a/major", journal)

    def test_dry_run_ticket_writes_files_and_calls_no_jira(self):
        h = sa.sha('{"packages":[]}')
        self.write_report(h, action("a/week", "next-week"))
        self.assertEqual(self.run_sh("check", "--report-usage", "--force", "a/week").returncode, 0)
        r = self.run_sh("ticket", "a/week", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "DRYRUN-1")
        d = self.state / "security-apply" / "dry-run" / "a__week"
        payload = json.loads((d / "jira-payload.json").read_text())
        self.assertEqual(payload["fields"]["parent"], {"key": "ABC-9"})
        self.assertTrue((d / "mr-description.md").exists())

    def test_ticket_without_epic_exit_6(self):
        self.profile.write_text(f'STATE_DIR="{self.state}"\nDASHBOARD="off"\nRUNTIME_EXEC=""\n')
        h = sa.sha('{"packages":[]}')
        self.write_report(h, action("a/now", "now"))
        self.assertEqual(self.run_sh("check", "--report-usage").returncode, 0)
        self.assertEqual(self.run_sh("ticket", "a/now", "--dry-run").returncode, 6)

    def test_apply_refuses_an_action_that_is_not_apply(self):
        h = sa.sha('{"packages":[]}')
        self.write_report(h, action("a/week", "next-week"))
        self.assertEqual(self.run_sh("check", "--report-usage").returncode, 0)
        r = self.run_sh("apply", "a/week", "--ticket", "ABC-1", "--dry-run")
        self.assertEqual(r.returncode, 3)
        self.assertIn("'skip'", r.stderr)

    def test_push_dry_run_pushes_nothing(self):
        r = self.run_sh("push", "ABC-1", "--dry-run")
        self.assertEqual(r.returncode, 0)
        self.assertIn("no push", r.stdout)


if __name__ == "__main__":
    unittest.main()


FIX = HERE / "fixtures" / "security-apply"


def real(name):
    return json.loads((FIX / name).read_text())


class RealAuditorSchema(unittest.TestCase):
    """Actions copied from a real report.json of the auditor (tests/fixtures/security-apply/)."""

    def test_real_composite_action_is_consumed_exactly(self):
        a = real("action-phpmailer__phpmailer.json")
        self.assertTrue(a["composite"] and a["packages"] == ["drupal/smtp", "phpmailer/phpmailer"])
        d = sel(report(a), force=["phpmailer/phpmailer"])["phpmailer/phpmailer"]
        self.assertEqual(d["decision"], "apply")
        self.assertEqual(d["composite"]["parents"], ["drupal/smtp"])
        self.assertTrue(d["composite"]["validated_by_dry_run"])
        self.assertEqual(d["composite"]["unblock_with"][0]["version"], "1.5.0")
        self.assertEqual(d["composite"]["unblock_with"][0]["branches"], ["prod", "current"])
        # lowest compatible version of the parent (1.5.0, not the 1.6.0 composer would choose) and lowest fix of the package
        self.assertEqual(d["with"], {"drupal/smtp": "~1.5.0", "phpmailer/phpmailer": "~7.4.0"})
        self.assertEqual(d["command"], a["command"])
        self.assertIn("--with drupal/smtp:~1.5.0", d["command"])
        self.assertNotIn("widen", d)
        self.assertEqual(d["proof"]["kind"], "major-without-usage")
        # six announced upgrades, none major: applied without asking
        self.assertEqual(len(d["collateral"]), 6)
        self.assertTrue(all(c["type"] == "upgraded" and not c["major"] for c in d["collateral"]))

    def test_real_action_of_an_older_report_without_pins_gets_them_derived(self):
        a = real("action-phpmailer__phpmailer.before-pins.json")
        self.assertNotIn("pins", a)
        d = sel(report(a), force=["phpmailer/phpmailer"])["phpmailer/phpmailer"]
        self.assertEqual(d["decision"], "apply")
        self.assertEqual(d["with"], {"drupal/smtp": "~1.5.0", "phpmailer/phpmailer": "~7.4.0"})  # version first, not ^1.5
        self.assertNotIn("collateral", d)  # the older auditor did not announce the upgrades of the whole: the run-time check will see them

    def test_unresolved_blockers_or_a_failed_whole_simulation_block(self):
        a = real("action-phpmailer__phpmailer.json")
        a["unresolved_blockers"] = [{"by": "x/y", "version": "1.0", "constraint": "^6", "reason": "no compatible version"}]
        d = sel(report(a), force=["phpmailer/phpmailer"])["phpmailer/phpmailer"]
        self.assertEqual((d["decision"], d["impact"]["kind"]), ("blocked", "fix-blocked"))
        self.assertIn("no compatible version", d["reasons"][-1])
        b = real("action-phpmailer__phpmailer.json")
        b["unblock_with"][0]["validated_by_dry_run"] = False
        d = sel(report(b), force=["phpmailer/phpmailer"])["phpmailer/phpmailer"]
        self.assertEqual(d["decision"], "blocked")
        self.assertIn("inconclusive", d["reasons"][-1])

    def test_widening_command_is_an_impact_never_applied_without_approval(self):
        a = real("action-phpmailer__phpmailer.json")
        a["command"] = ("composer require drupal/smtp:^1.5 -W && composer update drupal/smtp phpmailer/phpmailer --with-dependencies"
                        "  (composer.json must be widened for: drupal/smtp)")
        a["unblock_with"][0]["root_allows"] = False
        d = sel(report(a), force=["phpmailer/phpmailer"])["phpmailer/phpmailer"]
        self.assertEqual(d["decision"], "awaiting-user")
        self.assertEqual(d["impact"]["kind"], "constraint-widening")
        self.assertEqual(d["widen"], {"drupal/smtp": "^1.5"})
        self.assertIn("--approve phpmailer/phpmailer", d["question"])
        ok = sel(report(a), force=["phpmailer/phpmailer"], approved=["phpmailer/phpmailer"])["phpmailer/phpmailer"]
        self.assertEqual((ok["decision"], ok["widen"]), ("apply", {"drupal/smtp": "^1.5"}))
        # the ticket says it
        self.assertIn("Constraint widening", "\n".join(ap.description_lines(a, ok, report(a))))

    def test_json_changes_only_the_approved_widening_may_change_composer_json(self):
        before = json.dumps({"require": {"drupal/smtp": "^1.4", "a/b": "^1"}, "extra": {"patches": {}}})
        after = json.dumps({"require": {"drupal/smtp": "^1.5", "a/b": "^1"}, "extra": {"patches": {}}})
        self.assertEqual(ap.json_changes(before, after), ["require:drupal/smtp"])
        self.assertEqual(ap.json_changes(before, json.dumps({"require": {"drupal/smtp": "^1.4", "a/b": "^1"}, "extra": {"patches": {"x": 1}}})), ["extra"])


class Collateral(unittest.TestCase):
    """jwt-library 4.2.6 -> 4.2.10: composer resolved 4.3.1 and ADDED web-token/jwt-rsa15 and jwt-unsecured."""

    def jwt(self, collateral):
        a = real("action-web-token__jwt-library.json")
        a["collateral"] = collateral
        return a

    ADDED = [{"package": "web-token/jwt-rsa15", "type": "installed", "from": None, "to": "4.3.1", "jump": None, "major": False, "branches": ["prod", "current"]},
             {"package": "web-token/jwt-unsecured", "type": "installed", "from": None, "to": "4.3.1", "jump": None, "major": False, "branches": ["prod", "current"]}]

    def test_real_jwt_action_is_pinned_on_the_lowest_fix_without_collateral(self):
        a = real("action-web-token__jwt-library.json")
        self.assertEqual(a["pins"], {"web-token/jwt-library": "~4.2.10"})
        self.assertEqual(a["collateral"], [])
        d = sel(report(a), force=["web-token/jwt-library"])["web-token/jwt-library"]
        self.assertEqual((d["decision"], d["with"]), ("apply", {"web-token/jwt-library": "~4.2.10"}))

    def test_announced_added_packages_ask_for_agreement(self):
        a = self.jwt(self.ADDED)
        d = sel(report(a), force=["web-token/jwt-library"])["web-token/jwt-library"]
        self.assertEqual((d["decision"], d["impact"]["kind"]), ("awaiting-user", "collateral"))
        self.assertIn("web-token/jwt-rsa15 added (4.3.1)", d["question"])
        ok = sel(report(a), force=["web-token/jwt-library"], approved=["web-token/jwt-library"])["web-token/jwt-library"]
        self.assertEqual(ok["decision"], "apply")
        self.assertIn("web-token/jwt-unsecured", "\n".join(ap.description_lines(a, ok, report(a))))

    def test_announced_major_or_removal_asks_and_a_minor_upgrade_is_applied(self):
        up = {"package": "x/dep", "type": "upgraded", "from": "1.2.0", "to": "1.3.0", "jump": "minor", "major": False}
        d = sel(report(self.jwt([up])), force=["web-token/jwt-library"])["web-token/jwt-library"]
        self.assertEqual(d["decision"], "apply")
        self.assertTrue(any("x/dep" in r and "applied" in r for r in d["reasons"]))
        major = dict(up, to="2.0.0", jump="major", major=True)
        self.assertEqual(sel(report(self.jwt([major])), force=["web-token/jwt-library"])["web-token/jwt-library"]["decision"], "awaiting-user")
        gone = {"package": "x/old", "type": "removed", "from": "1.0.0", "to": None, "jump": None, "major": False}
        self.assertEqual(sel(report(self.jwt([gone])), force=["web-token/jwt-library"])["web-token/jwt-library"]["decision"], "awaiting-user")

    def test_collateral_with_a_local_patch_is_a_stop(self):
        a = self.jwt([{"package": "x/dep", "type": "upgraded", "from": "1.2.0", "to": "1.3.0", "jump": "minor", "major": False}])
        a["triage"]["collateral_patches"] = {"x/dep": [{"path": "patches/x.patch", "source": "composer.json"}]}
        self.assertEqual(sel(report(a), force=["web-token/jwt-library"])["web-token/jwt-library"]["decision"], "blocked")

    def test_older_report_collateral_updates_are_read_as_upgrades(self):
        a = action("v/lib", "tomorrow")
        a["per_branch"]["prod"]["collateral_updates"] = [{"package": "x/dep", "from": "1.2.0", "to": "2.0.0"}]
        c = ap.collateral_of(a)
        self.assertEqual((c[0]["type"], c[0]["major"]), ("upgraded", True))

    def test_run_time_difference_is_detected(self):
        own = {"web-token/jwt-library"}
        got = [{"package": "web-token/jwt-library", "from": "4.2.6", "to": "4.3.1"},
               {"package": "web-token/jwt-rsa15", "from": None, "to": "4.3.1"}, {"package": "web-token/jwt-unsecured", "from": None, "to": "4.3.1"}]
        # nothing announced: both additions are a difference (the exact incident)
        r = ap.compare_collateral(own, [], got)
        self.assertEqual(sorted(x["package"] for x in r["unexpected"]), ["web-token/jwt-rsa15", "web-token/jwt-unsecured"])
        # announced: no difference
        self.assertEqual(ap.compare_collateral(own, self.ADDED, got)["unexpected"], [])
        # announced with another version: a difference
        other = [dict(c, to="4.3.0") for c in self.ADDED]
        self.assertEqual(len(ap.compare_collateral(own, other, got)["unexpected"]), 2)
        # announced as an addition but resolved as an upgrade: another effect
        up = [{"package": "x/dep", "from": "1.0.0", "to": "1.1.0"}]
        self.assertEqual(len(ap.compare_collateral(own, [dict(self.ADDED[0], package="x/dep", to="1.1.0")], up)["unexpected"]), 1)
        # removal
        self.assertEqual(ap.compare_collateral(own, [], [{"package": "x/gone", "from": "1.0.0", "to": None}])["unexpected"][0]["type"], "removed")

    def test_collateral_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)

            def lock(pk):
                return json.dumps({"packages": [{"name": n, "version": v} for n, v in pk.items()], "packages-dev": []})
            (t / "before.lock").write_text(lock({"web-token/jwt-library": "4.2.6"}))
            (t / "after.lock").write_text(lock({"web-token/jwt-library": "4.3.1", "web-token/jwt-rsa15": "4.3.1", "web-token/jwt-unsecured": "4.3.1"}))
            plan = {"decisions": [{"package": "web-token/jwt-library", "collateral": []}]}
            (t / "plan.json").write_text(json.dumps(plan))
            cmd = [sys.executable, "-I", str(HERE.parent / "scripts" / "security_apply.py"), "collateral", "--plan", str(t / "plan.json"),
                   str(t / "before.lock"), str(t / "after.lock"), "web-token/jwt-library"]
            r = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("jwt-rsa15", r.stdout)
            plan["decisions"][0]["collateral"] = self.ADDED
            (t / "plan.json").write_text(json.dumps(plan))
            self.assertEqual(subprocess.run(cmd, capture_output=True, text=True).returncode, 0)


class TestScope(unittest.TestCase):
    """Only composer.lock changes: ONLY the custom modules that use the package (direct usage or Drupal module dependency); none = not run."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def info(self, name, deps):
        d = self.root / "web/modules/custom" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.info.yml").write_text("name: x\ntype: module\ndependencies:\n" + "".join(f"  - {x}\n" for x in deps) + "core_version_requirement: ^11\n")

    def test_modules_using_the_package(self):
        a = real("action-web-token__jwt-library.json")
        d = sel(report(a), force=["web-token/jwt-library"])["web-token/jwt-library"]
        self.assertEqual(d["usage"]["files"], ["web/modules/custom/web_smith_auth/tests/src/Traits/OidcStubIdentityProviderTrait.php"])
        s = ap.phpunit_scope(d, "web/modules/custom", self.root)
        self.assertEqual((s["mode"], s["modules"]), ("modules", ["web_smith_auth"]))

    def test_no_custom_usage_means_phpunit_is_not_run(self):
        d = sel(report(action("v/lib", "tomorrow")))["v/lib"]
        s = ap.phpunit_scope(d, "web/modules/custom", self.root)
        self.assertEqual((s["mode"], s["modules"]), ("none", []))
        self.assertIn("no custom code uses the package", s["why"])

    def test_drupal_module_dependency_counts(self):
        self.info("site_forms", ["drupal:node", "webform:webform (>=6.0)"])
        self.info("site_other", ["drupal:node"])
        self.info("site_quoted", ["'webform:webform_ui'", "webform"])
        d = {"usage": {"files": []}, "drupal_modules": ["webform"]}
        s = ap.phpunit_scope(d, "web/modules/custom", self.root)
        self.assertEqual((s["mode"], s["modules"]), ("modules", ["site_forms", "site_quoted"]))
        self.assertIn("Drupal module dependency", s["why"])

    def test_direct_usage_and_dependency_are_merged_and_a_module_does_not_depend_on_itself(self):
        self.info("site_forms", ["webform:webform"])
        self.info("webform", ["webform:webform"])
        d = {"usage": {"files": ["web/modules/custom/zz/src/A.php"]}, "drupal_modules": ["webform"]}
        self.assertEqual(ap.phpunit_scope(d, "web/modules/custom", self.root)["modules"], ["site_forms", "zz"])

    def test_auditor_records_the_drupal_modules_of_the_package(self):
        self.assertIn('"drupal_modules"', (HERE.parent / "scripts" / "security_audit.py").read_text())

    def test_usage_outside_the_custom_dir_does_not_count_and_parents_do(self):
        d = {"usage": {"files": ["web/themes/custom/t/a.php", "web/modules/custom/m2/src/A.php", "web/modules/custom/m1/x.php"]}}
        self.assertEqual(ap.phpunit_scope(d, "web/modules/custom/", self.root)["modules"], ["m1", "m2"])

    def test_script_default_and_override(self):
        src = (HERE.parent / "scripts" / "security-apply.sh").read_text()
        self.assertIn('phpunit-scope --plan "$PLAN"', src)
        self.assertIn('pcmd="bash $HERE/phpunit-all-custom.sh $(jq -r', src)
        self.assertIn('if [ -n "${APPLY_PHPUNIT_CMD:-}" ]; then pcmd="$APPLY_PHPUNIT_CMD"', src)
        self.assertIn("--full-tests", src)
        self.assertIn("--allow-test-timeout", src)
        self.assertIn("APPLY_PHPUNIT_TIMEOUT", src)
        self.assertNotIn("--changed", src.replace("never `--changed`", "").replace("`--changed` maps", "").replace("--changed would", ""))
