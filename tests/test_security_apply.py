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
LEVELS = ["maintenant", "demain"]


def action(pkg, level, installed="1.0.0", target="1.0.1", jump="correctif", hits=0, files=(), conf=(), patches=None, collateral=None,
           blocked=None, ignored=None, before_merge=False, dev=False, adv=("A-1",)):
    return {
        "id": f"update:{pkg}", "package": pkg, "command": f"composer update {pkg}", "branches": ["prod", "current"], "before_merge": before_merge,
        "dev": dev, "installed": {"prod": installed, "current": installed}, "target": target, "jump": jump, "ignored": ignored,
        "advisories": [{"id": i, "title": "t " + i, "cve": "CVE-1", "link": "https://x/" + i, "severity": "high"} for i in adv],
        "per_branch": {"prod": {"blocked_by": blocked or []}, "current": {"blocked_by": blocked or []}},
        "triage": {"custom_usage": {"prod": {"hit_count": hits, "files": list(files), "config_objects": list(conf)},
                                    "current": {"hit_count": hits, "files": list(files), "config_objects": list(conf)}},
                   "patches": {"prod": patches or [], "current": patches or []}, "collateral_patches": collateral or {}},
        "verdict": {"level": level, "label": GRID["labels_fr"][level], "provisional": False,
                    "reasons": ["raison de l'auditeur"], "evidence": [{"kind": "commande", "detail": "composer audit"}]},
    }


def report(*actions, lock="abc"):
    return {"generated_at": "2026-12-10T10:00:00Z", "branches": {"prod": {"name": "main", "lock_sha256": lock},
                                                              "current": {"name": "feat", "lock_sha256": lock}}, "actions": list(actions)}


def sel(rep, **kw):
    kw.setdefault("levels", LEVELS)
    plan = ap.select(rep, GRID, kw.pop("levels"), kw.pop("force", ()), kw.pop("all_flag", False), kw.pop("approved", ()))
    return {d["package"]: d for d in plan["decisions"]}


class Levels(unittest.TestCase):
    def test_default_levels_select_maintenant_and_demain_only(self):
        d = sel(report(action("a/now", "maintenant"), action("a/tom", "demain"), action("a/week", "semaine-prochaine"), action("a/none", "rien-a-faire-urgent")))
        self.assertEqual({k: v["decision"] for k, v in d.items()}, {"a/now": "apply", "a/tom": "apply", "a/week": "skip", "a/none": "skip"})
        self.assertIn("--force a/week", d["a/week"]["reasons"][0])

    def test_before_merge_action_capped_at_demain_is_applied_and_flagged(self):
        # a flaw only on the current branch is never "maintenant" (auditor ceiling); it is applied by default like any "demain"
        # and the commit goes on the current branch, flagged "avant merge"
        d = sel(report(action("v/only-current", "demain", before_merge=True)))["v/only-current"]
        self.assertEqual((d["decision"], d["before_merge"], d["level"]), ("apply", True, "demain"))

    def test_profile_can_restrict_to_maintenant(self):
        d = sel(report(action("a/now", "maintenant"), action("a/tom", "demain")), levels=["maintenant"])
        self.assertEqual(d["a/tom"]["decision"], "skip")

    def test_parse_levels(self):
        self.assertEqual(ap.parse_levels("", GRID["levels"]), ["maintenant", "demain"])
        self.assertEqual(ap.parse_levels("maintenant,semaine-prochaine", GRID["levels"]), ["maintenant", "semaine-prochaine"])
        with self.assertRaises(ValueError):
            ap.parse_levels("maintenant,bientot", GRID["levels"])

    def test_ignored_package_is_skipped(self):
        d = sel(report(action("a/ign", "demain", ignored="dev-only tool")))
        self.assertEqual(d["a/ign"]["decision"], "skip")
        self.assertIn("dev-only tool", d["a/ign"]["reasons"][0])

    def test_unknown_package_in_flags_is_reported(self):
        plan = ap.select(report(action("a/x", "demain")), GRID, LEVELS, force=["a/nope"])
        self.assertEqual(plan["unknown_packages"], ["a/nope"])


class Bypass(unittest.TestCase):
    def test_force_applies_a_non_critical_action_and_traces_it(self):
        d = sel(report(action("a/week", "semaine-prochaine"), action("a/other", "semaine-prochaine")), force=["a/week"])
        self.assertEqual(d["a/week"]["decision"], "apply")
        self.assertEqual(d["a/week"]["bypass"]["text"], "appliqué malgré le verdict Semaine prochaine, raison : flag --force a/week")
        self.assertEqual(d["a/other"]["decision"], "skip")
        self.assertIsNone(d["a/other"]["bypass"])

    def test_all_applies_every_non_critical_action(self):
        d = sel(report(action("a/week", "semaine-prochaine"), action("a/none", "rien-a-faire-urgent"), action("a/now", "maintenant")), all_flag=True)
        self.assertTrue(all(v["decision"] == "apply" for v in d.values()))
        self.assertIsNotNone(d["a/none"]["bypass"])
        self.assertEqual(d["a/none"]["bypass"]["flag"], "--all")
        self.assertIsNone(d["a/now"]["bypass"], "a selected action is not a bypass")

    def test_no_extra_confirmation_for_a_bypass(self):
        d = sel(report(action("a/week", "semaine-prochaine")), force=["a/week"])
        self.assertIsNone(d["a/week"]["question"])

    def test_bypass_does_not_cross_hard_stops(self):
        patch = [{"description": "fix", "path": "patches/a.patch"}]
        d = sel(report(action("a/p", "semaine-prochaine", patches=patch)), force=["a/p"], all_flag=True)
        self.assertEqual(d["a/p"]["decision"], "blocked")
        self.assertEqual(d["a/p"]["impact"]["kind"], "patch-local")


class HardStopsAndImpact(unittest.TestCase):
    BLOCK = [{"branch": "prod", "by": "drupal/smtp", "version": "1.4.0", "constraint": "^6.1.7"}]

    ROOT_BLOCK = [{"branch": "prod", "by": "composer.json / contraintes du lock", "version": None, "constraint": "la simulation ne modifie rien"}]

    def mailer(self, **kw):
        return action("p/mailer", "semaine-prochaine", "6.12.0", "7.4.0", "majeur", blocked=self.BLOCK, **kw)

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
        self.assertEqual(x["composite"]["with"], {"drupal/smtp": "~1.5.0"})
        a["unblock_with"] = [{"package": "drupal/smtp", "constraint": "^1.5"}]
        self.assertEqual(sel(report(a), force=["p/mailer"])["p/mailer"]["composite"]["with"], {"drupal/smtp": "^1.5"})

    def test_composite_falls_back_to_blocked_by_when_the_auditor_fields_are_absent(self):
        x = sel(report(self.mailer()), force=["p/mailer"])["p/mailer"]
        self.assertEqual(x["decision"], "apply")
        self.assertEqual(x["composite"]["parents"], ["drupal/smtp"])
        self.assertEqual(x["command"], "composer update drupal/smtp p/mailer --with-dependencies")

    def test_composite_major_with_usage_asks_the_question(self):
        a = self.mailer(hits=2, files=["web/modules/custom/m/src/Mail.php"])
        x = sel(report(a), force=["p/mailer"])["p/mailer"]
        self.assertEqual(x["decision"], "awaiting-user")
        self.assertIn("avec drupal/smtp", x["question"])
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
        self.assertIn("patch local", plan["decisions"][0]["reasons"][-1])

    def test_composite_approved_applies(self):
        a = self.mailer(hits=2, files=["a.php"])
        x = sel(report(a), force=["p/mailer"], approved=["p/mailer"])["p/mailer"]
        self.assertEqual(x["decision"], "apply")
        self.assertIsNone(x["question"])

    def test_blocked_without_unblocking_parent_stays_blocked(self):
        a = action("p/mailer", "semaine-prochaine", "6.12.0", "7.4.0", "majeur", blocked=self.ROOT_BLOCK)
        x = sel(report(a), force=["p/mailer"])["p/mailer"]
        self.assertEqual(x["decision"], "blocked")
        a2 = self.mailer()
        a2["unblock_with"] = []
        self.assertEqual(sel(report(a2), force=["p/mailer"])["p/mailer"]["decision"], "blocked")

    def test_local_patch_is_a_stop(self):
        patch = [{"description": "x", "path": "patches/webform/x.patch"}]
        d = sel(report(action("d/webform", "demain", patches=patch)))
        self.assertEqual(d["d/webform"]["decision"], "blocked")
        self.assertIn("patches/webform/x.patch", d["d/webform"]["reasons"][0])

    def test_collateral_patch_is_a_stop(self):
        d = sel(report(action("d/m", "demain", collateral={"other/pkg": [{"description": "y", "path": "patches/other.patch"}]})))
        self.assertEqual(d["d/m"]["decision"], "blocked")

    def test_no_fix_version_is_blocked(self):
        d = sel(report(action("d/m", "maintenant", target=None)))
        self.assertEqual(d["d/m"]["decision"], "blocked")

    def test_major_jump_without_usage_applies_without_asking_and_proves_it(self):
        d = sel(report(action("p/mailer", "demain", "6.12.0", "7.4.0", "majeur", hits=0)))
        x = d["p/mailer"]
        self.assertEqual(x["decision"], "apply")
        self.assertIsNone(x["question"])
        self.assertEqual(x["proof"]["kind"], "major-without-usage")
        self.assertEqual(x["proof"]["usage"]["hit_count"], 0)

    def test_major_jump_with_usage_asks_and_lists_usages(self):
        d = sel(report(action("p/mailer", "demain", "6.12.0", "7.4.0", "majeur", hits=3, files=["web/modules/custom/a/src/Mail.php"])))
        x = d["p/mailer"]
        self.assertEqual(x["decision"], "awaiting-user")
        self.assertEqual(x["impact"]["kind"], "major-with-usage")
        self.assertIn("web/modules/custom/a/src/Mail.php", x["question"])
        self.assertIn("--approve p/mailer", x["question"])

    def test_major_jump_with_only_config_usage_is_an_impact(self):
        d = sel(report(action("d/m", "demain", "1.0.0", "2.0.0", "majeur", conf=["config/sync/m.settings.yml"])))
        self.assertEqual(d["d/m"]["decision"], "awaiting-user")

    def test_approval_resumes_the_action(self):
        d = sel(report(action("p/mailer", "demain", "6.12.0", "7.4.0", "majeur", hits=3, files=["a.php"])), approved=["p/mailer"])
        self.assertEqual(d["p/mailer"]["decision"], "apply")
        self.assertIn("approuvé", " ".join(d["p/mailer"]["reasons"]))

    def test_minor_jump_with_usage_is_not_an_impact(self):
        d = sel(report(action("d/webform", "demain", "6.3.1", "6.3.2", "mineur", hits=9, files=["a.php"])))
        self.assertEqual(d["d/webform"]["decision"], "apply")

    def test_fresh_usage_function_is_used_when_given(self):
        rep = report(action("p/mailer", "demain", "6.12.0", "7.4.0", "majeur", hits=0))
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
        a = action("spomky-labs/pki-framework", "semaine-prochaine", "1.6.3", "1.6.4")
        dec = sel(report(a), force=["spomky-labs/pki-framework"])["spomky-labs/pki-framework"]
        self.assertEqual(ap.ticket_title(a), "Mise à jour sécurité : spomky-labs/pki-framework 1.6.3 → 1.6.4")
        pl = ap.jira_payload(a, dec, report(a), "ABC-9", "ABC", "Task", ["security"])
        self.assertEqual(pl["fields"]["parent"], {"key": "ABC-9"})
        self.assertEqual(pl["fields"]["summary"], ap.ticket_title(a))
        text = json.dumps(pl["fields"]["description"], ensure_ascii=False)
        for needle in ("A-1", "CVE-1", "https://x/A-1", "raison de l'auditeur", "composer audit", "CONTOURNEMENT", "flag --force"):
            self.assertIn(needle, text)

    def test_commit_message_follows_the_profile_format(self):
        a = action("a/b", "demain", "1.0.0", "1.0.1")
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
        self.assertIn("lancer /drupal-factory:module-security-audit", r.stderr)

    def test_stale_report_exit_4(self):
        self.write_report("0" * 64, action("a/b", "demain"))
        r = self.run_sh("check")
        self.assertEqual(r.returncode, 4)
        self.assertIn("périmé", r.stdout)

    def test_check_writes_a_plan_with_bypass_and_question(self):
        h = sa.sha('{"packages":[]}')
        acts = [action("a/now", "maintenant"), action("a/week", "semaine-prochaine"),
                action("a/major", "demain", "1.0.0", "2.0.0", "majeur", hits=2, files=["web/modules/custom/x/A.php"])]
        self.write_report(h, *acts)
        r = self.run_sh("check", "--report-usage", "--force", "a/week", "--non-interactive")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        plan = json.loads((self.state / "security-apply" / "plan.json").read_text())
        dec = {d["package"]: d for d in plan["decisions"]}
        self.assertEqual(dec["a/now"]["decision"], "apply")
        self.assertEqual(dec["a/week"]["bypass"]["flag"], "--force a/week")
        self.assertEqual(dec["a/major"]["decision"], "awaiting-user")
        self.assertIn("appliqué malgré le verdict Semaine prochaine", r.stdout)
        journal = (self.state / "security-apply" / "journal.jsonl").read_text()
        self.assertIn("BYPASS a/week", journal)
        self.assertIn("AWAITING-USER a/major", journal)

    def test_dry_run_ticket_writes_files_and_calls_no_jira(self):
        h = sa.sha('{"packages":[]}')
        self.write_report(h, action("a/week", "semaine-prochaine"))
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
        self.write_report(h, action("a/now", "maintenant"))
        self.assertEqual(self.run_sh("check", "--report-usage").returncode, 0)
        self.assertEqual(self.run_sh("ticket", "a/now", "--dry-run").returncode, 6)

    def test_apply_refuses_an_action_that_is_not_apply(self):
        h = sa.sha('{"packages":[]}')
        self.write_report(h, action("a/week", "semaine-prochaine"))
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
