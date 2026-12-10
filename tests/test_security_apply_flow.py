"""Flow tests of security-apply.sh on a throwaway git repository with stub `composer`, `ddev`, `drush` (no network, no real composer update):
phpunit scope and timeout, interruption rollback, project root, smoke test URL fallback, config diff file, dry-run fake key, legacy
report and French level aliases, English-only generated texts."""
import http.server
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(HERE))
import security_apply as ap  # noqa: E402
import security_audit as sa  # noqa: E402
from english_guard import french_hits  # noqa: E402
from test_security_apply import action, report  # noqa: E402

LOCK = '{"packages":[{"name":"a/b","version":"1.0.0"}]}'

COMPOSER_STUB = """#!/bin/bash
echo "$@" >> "$STUB_LOG"
case "$1" in
  update)
    mkdir -p "web/vfs:created"
    [ -z "${STUB_STARTED:-}" ] || touch "$STUB_STARTED"
    [ -z "${STUB_SLEEP:-}" ] || sleep "$STUB_SLEEP"
    sed -i 's/"1.0.0"/"1.0.1"/' composer.lock; exit 0 ;;
  install) touch "$STUB_INSTALLED"; exit 0 ;;
  audit) echo '{"advisories":{}}'; exit 0 ;;
  *) exit 0 ;;
esac
"""
DDEV_STUB = """#!/bin/bash
case "$1" in
  describe) echo "{\\"raw\\":{\\"primary_url\\":\\"$STUB_URL\\"}}" ;;
  exec) shift; exec "$@" ;;
esac
"""
DRUSH_STUB = """#!/bin/bash
if [ "$1" = cex ] && [ -n "${STUB_CONFIG_FILES:-}" ]; then
  for i in $(seq 1 "$STUB_CONFIG_FILES"); do echo x > "config/sync/some.long.config.object.name.number.$i.yml"; done
fi
exit 0
"""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        code = 200 if self.path == "/" else 404
        self.send_response(code)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


class Flow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.repo = t / "repo"
        self.repo.mkdir()
        g = lambda *c: subprocess.run(["git", "-C", str(self.repo), *c], check=True, capture_output=True)
        g("init", "-q", "-b", "main")
        g("config", "user.email", "t@t")
        g("config", "user.name", "t")
        (self.repo / "composer.json").write_text("{}")
        (self.repo / "composer.lock").write_text(LOCK)
        (self.repo / "config" / "sync").mkdir(parents=True)
        (self.repo / "config" / "sync" / ".gitkeep").write_text("")
        g("add", ".")
        g("commit", "-qm", "init")
        self.git = g
        self.state = t / "state"
        self.bin = t / "bin"
        self.bin.mkdir()
        for name, body in (("composer", COMPOSER_STUB), ("ddev", DDEV_STUB), ("drush", DRUSH_STUB)):
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        self.profile = t / "profile.env"
        self.write_profile()
        self.log = t / "stub.log"
        self.installed = t / "installed"
        self.started = t / "started"
        self.env = dict(os.environ, DRUPAL_FACTORY_PROFILE=str(self.profile), PATH=f"{self.bin}:{os.environ['PATH']}", STUB_LOG=str(self.log),
                        STUB_INSTALLED=str(self.installed), STUB_STARTED=str(self.started), APPLY_SKIP_DRUSH="1")
        self.script = str(ROOT / "scripts" / "security-apply.sh")
        self.audit_script = str(ROOT / "scripts" / "security-audit.sh")
        self.write_report(action("a/b", "now", "1.0.0", "1.0.1"))

    def write_profile(self, extra=""):
        self.profile.write_text(f'STATE_DIR="{self.state}"\nDASHBOARD="off"\nRUNTIME_EXEC=""\nSECURITY_EPIC="ABC-9"\nJIRA_PROJECT_KEY="ABC"\n'
                                f'DRUSH_BIN="{self.bin}/drush"\n{extra}')

    def tearDown(self):
        self.tmp.cleanup()

    def write_report(self, *actions):
        d = self.state / "security-audit"
        d.mkdir(parents=True, exist_ok=True)
        (d / "report.json").write_text(json.dumps(report(*actions, lock=sa.sha(LOCK))))

    def sh(self, *args, cwd=None, env=None, script=None):
        return subprocess.run(["bash", script or self.script, *args], cwd=cwd or self.repo, env=env or self.env, capture_output=True, text=True, timeout=120)

    def check(self, *args):
        r = self.sh("check", "--report-usage", *args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def result(self, slug="a__b"):
        return json.loads((self.state / "security-apply" / "results" / f"{slug}.json").read_text())

    def step(self, name, slug="a__b"):
        return next(s for s in self.result(slug)["steps"] if s["step"] == name)

    # ---- Lot 2: phpunit scope and timeout ---------------------------------------------------------------------------
    def test_no_custom_usage_phpunit_not_run_never_ok(self):
        self.check()
        r = self.sh("apply", "a/b", "--ticket", "ABC-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = self.step("phpunit")
        self.assertEqual(st["status"], "not-run")
        self.assertIn("not run: no custom code uses the package", st["detail"])
        self.assertNotIn("ok", [s["status"] for s in self.result()["steps"] if s["step"] == "phpunit"])

    def test_full_tests_and_command_override_run_the_given_command(self):
        self.check()
        env = dict(self.env, APPLY_PHPUNIT_CMD="echo PHPUNIT-RAN")
        r = self.sh("apply", "a/b", "--ticket", "ABC-1", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.step("phpunit")["status"], "ok")
        self.assertIn("PHPUNIT-RAN", self.step("phpunit")["detail"])

    def test_timeout_fails_with_rollback(self):
        self.check()
        env = dict(self.env, APPLY_PHPUNIT_CMD="sleep 30", APPLY_PHPUNIT_TIMEOUT="1")
        t0 = time.time()
        r = self.sh("apply", "a/b", "--ticket", "ABC-1", env=env)
        self.assertLess(time.time() - t0, 25)
        self.assertEqual(r.returncode, 7, r.stdout + r.stderr)
        st = self.step("phpunit")
        self.assertEqual(st["status"], "failed")
        self.assertTrue(st["detail"].startswith("interrupted (timeout)"), st)
        self.assertEqual((self.repo / "composer.lock").read_text(), LOCK)
        self.assertEqual(self.result()["status"], "blocked")

    def test_allow_test_timeout_warns_never_ok_and_is_in_the_report(self):
        self.check()
        env = dict(self.env, APPLY_PHPUNIT_CMD="sleep 30", APPLY_PHPUNIT_TIMEOUT="1")
        r = self.sh("apply", "a/b", "--ticket", "ABC-1", "--allow-test-timeout", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = self.step("phpunit")
        self.assertEqual(st["status"], "warning")
        self.assertIn("interrupted (timeout)", st["detail"])
        rep = self.sh("report")
        self.assertEqual(rep.returncode, 0, rep.stderr)
        text = (self.state / "runs" / "security-apply" / "test-report.md").read_text()
        self.assertIn("interrupted (timeout)", text.split("## 4. Not verified")[1])

    # ---- Lot 3a: interruption -----------------------------------------------------------------------------------------
    def interrupt(self, sig):
        self.check()
        (self.repo / "web").mkdir(exist_ok=True)
        (self.repo / "web" / "vfs:old").mkdir()
        env = dict(self.env, STUB_SLEEP="61.37")
        p = subprocess.Popen(["bash", self.script, "apply", "a/b", "--ticket", "ABC-7"], cwd=self.repo, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        for _ in range(100):
            if self.started.exists():
                break
            time.sleep(0.2)
        self.assertTrue(self.started.exists(), "the composer stub never started")
        p.send_signal(sig)
        out, err = p.communicate(timeout=60)
        return p.returncode, out, err

    def assert_rolled_back(self, rc, err, code):
        self.assertEqual(rc, code, err)
        self.assertIn("interrupted, rolled back", err)
        self.assertEqual(subprocess.run(["git", "-C", str(self.repo), "branch", "--show-current"], capture_output=True, text=True).stdout.strip(), "main")
        self.assertEqual(subprocess.run(["git", "-C", str(self.repo), "branch", "--list", "ABC-7"], capture_output=True, text=True).stdout.strip(), "")
        self.assertEqual((self.repo / "composer.lock").read_text(), LOCK)
        self.assertTrue(self.installed.exists(), "vendor not resynchronised (composer install)")
        self.assertFalse((self.repo / "web" / "vfs:created").exists())
        self.assertTrue((self.repo / "web" / "vfs:old").exists(), "a pre-existing test directory must not be removed")
        self.assertEqual(subprocess.run(["pgrep", "-x", "-f", "sleep 61.37"], capture_output=True, text=True).stdout.strip(), "")
        res = self.result()
        self.assertEqual(res["status"], "blocked")
        self.assertIn("interrupted, rolled back", res["summary"])

    def test_sigterm_during_a_step_rolls_back(self):
        rc, out, err = self.interrupt(signal.SIGTERM)
        self.assert_rolled_back(rc, err, 143)

    def test_sigint_during_a_step_rolls_back(self):
        rc, out, err = self.interrupt(signal.SIGINT)
        self.assert_rolled_back(rc, err, 130)

    # ---- Lot 3b: project root -----------------------------------------------------------------------------------------
    def test_launched_from_the_plugin_directory_is_refused_with_a_clear_message(self):
        for script in (self.script, self.audit_script):
            r = self.sh("check" if script == self.script else "path", cwd=ROOT, script=script)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("run from the project root", r.stderr)
            self.assertIn("--project", r.stderr)

    def test_project_option_resolves_the_project_from_anywhere(self):
        r = self.sh("--project", str(self.repo), "check", cwd=ROOT)
        self.assertEqual(self.sh("--project", str(self.repo), "check", cwd=ROOT).returncode, 0, r.stderr)  # the report of the project is read
        self.assertNotIn("run from the project root", r.stderr)
        r2 = self.sh("--project", str(self.repo), "path", cwd=ROOT, script=self.audit_script)
        self.assertEqual(r2.returncode, 0, r2.stderr)

    # ---- Lot 3c: smoke test --------------------------------------------------------------------------------------------
    def serve(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def test_smoke_falls_back_on_the_runtime_url_and_logs_urls_and_codes(self):
        url = self.serve()
        self.write_profile('RUNTIME_EXEC="ddev exec"\n')
        self.check()
        env = dict(self.env, STUB_URL=url, SECURITY_SMOKE_PATHS="/")
        r = self.sh("apply", "a/b", "--ticket", "ABC-1", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = self.step("smoke")
        self.assertEqual(st["status"], "ok")
        self.assertIn(url + "/ -> 200", st["detail"])
        self.assertIn("runtime URL", st["detail"])

    def test_smoke_reports_the_http_code_of_a_failing_path(self):
        url = self.serve()
        self.check()
        env = dict(self.env, LOCAL_SITE_URL=url, SECURITY_SMOKE_PATHS="/missing")
        r = self.sh("apply", "a/b", "--ticket", "ABC-1", env=env)
        self.assertEqual(r.returncode, 7, r.stdout + r.stderr)
        self.assertIn("/missing(404)", self.step("smoke")["detail"])

    def test_smoke_not_run_only_without_any_url(self):
        self.check()
        r = self.sh("apply", "a/b", "--ticket", "ABC-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = self.step("smoke")
        self.assertEqual(st["status"], "not-run")
        self.assertIn("no site URL", st["detail"])

    # ---- Lot 3d: config diff ---------------------------------------------------------------------------------------------
    def test_config_diff_full_list_goes_to_a_file_and_the_diff_is_reverted(self):
        self.check()
        env = dict(self.env, APPLY_SKIP_DRUSH="0", STUB_CONFIG_FILES="40")
        r = self.sh("apply", "a/b", "--ticket", "ABC-1", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = self.step("config-diff")
        self.assertEqual(st["status"], "warning")
        path = self.state / "security-apply" / "logs" / "a__b.config-diff.txt"
        self.assertIn(str(path), st["detail"])
        listed = path.read_text().splitlines()
        self.assertEqual(len(listed), 40)
        self.assertIn("some.long.config.object.name.number.40.yml", listed[-1] + listed[-2] + listed[0] + "".join(listed))
        self.assertIn("40 entries", st["detail"])
        self.assertEqual(subprocess.run(["git", "-C", str(self.repo), "status", "--porcelain", "--", "config"], capture_output=True, text=True).stdout, "")
        files = subprocess.run(["git", "-C", str(self.repo), "show", "--stat", "--format=", "HEAD"], capture_output=True, text=True).stdout
        self.assertNotIn("config/", files)

    # ---- Lot 3e/3f: dry-run fake key ---------------------------------------------------------------------------------------
    def test_dry_run_key_is_remembered_and_put_in_the_mr_title(self):
        self.check()
        k = self.sh("ticket", "a/b", "--dry-run")
        self.assertEqual(k.returncode, 0, k.stderr)
        self.assertEqual(k.stdout.strip(), "DRYRUN-1")
        d = self.state / "security-apply" / "dry-run"
        title = (d / "a__b" / "mr-title.txt").read_text()
        self.assertIn("DRYRUN-1", title)
        self.assertNotIn("assigned by Jira", title)
        self.assertNotIn("assigned by Jira", (d / "a__b" / "mr-description.md").read_text())
        self.assertIn("a/b\tDRYRUN-1", (d / "keys.tsv").read_text())
        r = self.sh("apply", "a/b", "--dry-run")  # no --ticket: the last fake ticket of the package
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("DRYRUN-1", r.stderr)
        self.assertEqual(self.result()["ticket"], "DRYRUN-1")

    def test_apply_without_ticket_and_without_dry_run_is_a_usage_error(self):
        self.check()
        self.assertEqual(self.sh("apply", "a/b").returncode, 2)
        self.assertEqual(self.sh("apply", "a/b", "--dry-run").returncode, 2)  # no fake ticket yet

    # ---- Lot 1: aliases, legacy report, English output ---------------------------------------------------------------------
    def test_french_level_aliases_are_accepted_by_the_environment(self):
        r = self.sh("check", "--report-usage", env=dict(self.env, SECURITY_APPLY_LEVELS="maintenant,demain"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        plan = json.loads((self.state / "security-apply" / "plan.json").read_text())
        self.assertEqual(plan["levels"], ["now", "tomorrow"])
        self.assertEqual(plan["decisions"][0]["decision"], "apply")

    def test_default_levels_are_now_and_tomorrow(self):
        self.check()
        self.assertEqual(json.loads((self.state / "security-apply" / "plan.json").read_text())["levels"], ["now", "tomorrow"])

    def test_old_french_report_is_declared_stale(self):
        old = action("a/b", "now")
        old["verdict"]["level"] = "maintenant"
        self.write_report(old)
        r = self.sh("check", "--report-usage")
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn("re-run the audit", r.stdout)
        rep = json.loads((self.state / "security-audit" / "report.json").read_text())
        rep["actions"][0]["verdict"]["level"] = "now"
        rep["schema_version"] = 1
        (self.state / "security-audit" / "report.json").write_text(json.dumps(rep))
        self.assertEqual(self.sh("check", "--report-usage").returncode, 4)

    def test_generated_texts_are_english(self):
        self.check()
        self.assertEqual(self.sh("ticket", "a/b", "--dry-run").returncode, 0)
        self.assertEqual(self.sh("apply", "a/b", "--dry-run").returncode, 0)
        self.assertEqual(self.sh("report").returncode, 0)
        base = self.state
        texts = [(base / "security-apply" / "dry-run" / "a__b" / n).read_text() for n in ("jira-payload.json", "mr-title.txt", "mr-description.md")]
        texts.append((base / "runs" / "security-apply" / "test-report.md").read_text())
        texts.append((base / "security-apply" / "dry-run" / "a__b" / "ticket-update.txt").read_text())
        texts.append((base / "security-apply" / "mr-description.md").read_text())
        texts.append((base / "security-apply" / "journal.jsonl").read_text())
        texts.append(json.dumps(self.result(), ensure_ascii=False))
        for t in texts:
            self.assertEqual(french_hits(t), [], t[:300])


if __name__ == "__main__":
    unittest.main()
