"""Guard: nothing the plugin generates or ships as a message is French. Fails on accents or common French words in the sources of the
messages (string literals of the scripts, shell scripts, grid, agents, commands, template) and in the generated outputs (see also the
generated-output checks in test_security_audit.py and test_security_apply.py)."""
import ast
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts"))
from english_guard import french_hits  # noqa: E402

# the French aliases kept for backward compatibility are the only French words allowed in the sources
ALLOWED = ("maintenant", "demain", "semaine-prochaine", "rien-a-faire-urgent")


def strip_allowed(text):
    for w in ALLOWED:
        text = text.replace(w, "")
    return text


class SourcesAreEnglish(unittest.TestCase):
    def test_python_string_literals(self):
        bad = []
        for name in ("security_audit.py", "security_apply.py", "security_audit_report.py"):
            tree = ast.parse((ROOT / "scripts" / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 4000:
                    hits = french_hits(strip_allowed(node.value))
                    if hits:
                        bad.append(f"{name}:{node.lineno} {hits} {node.value[:80]!r}")
        self.assertEqual(bad, [])

    def test_shell_scripts_and_markdown(self):
        files = [ROOT / "scripts" / "security-apply.sh", ROOT / "scripts" / "security-audit.sh", ROOT / "scripts" / "lib" / "project-root.sh",
                 ROOT / "commands" / "module-security-apply.md", ROOT / "commands" / "module-security-audit.md",
                 ROOT / "agents" / "drupal-security-decider.md", ROOT / "agents" / "drupal-security-explorer.md",
                 ROOT / "security-audit" / "verdict-grid.json", ROOT / "templates" / "test-report.md"]
        bad = []
        for f in files:
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                hits = french_hits(strip_allowed(line))
                if hits:
                    bad.append(f"{f.name}:{n} {hits}")
        self.assertEqual(bad, [])

    def test_grid_texts_and_keys(self):
        grid = json.loads((ROOT / "security-audit" / "verdict-grid.json").read_text(encoding="utf-8"))
        self.assertEqual(grid["levels"], ["not-urgent", "next-week", "tomorrow", "now"])
        self.assertEqual(grid["labels"], {"now": "Now", "tomorrow": "Tomorrow", "next-week": "Next week", "not-urgent": "Not urgent"})
        self.assertEqual(grid["severity_labels"]["critical"], "Critical")
        self.assertFalse([k for k in grid if k.endswith("_fr")])

    def test_the_guard_itself_catches_french(self):
        self.assertTrue(french_hits("Le paquet est à jour"))
        self.assertTrue(french_hits("mise à jour"))
        self.assertEqual(french_hits("The package is up to date, ignore the cache"), [])


class ProfileExample(unittest.TestCase):
    def test_example_is_generic_english_and_complete(self):
        text = (ROOT / "examples" / "security-profile.env.example").read_text(encoding="utf-8")
        for key in ("PROD_BRANCH", "SECURITY_TRUSTED_ROLES", "SECURITY_EPIC", "SECURITY_APPLY_LEVELS", "SECURITY_IGNORE_PACKAGES", "SECURITY_WATCH_PACKAGES",
                    "SECURITY_KNOWN_EXPLOITED", "SECURITY_CACHE_TTL_DAYS", "APPLY_PHPUNIT_TIMEOUT", "LOCAL_SITE_URL"):
            self.assertIn(key + "=", text)
        self.assertIn("content_editor,site_manager", text)
        self.assertIn('SECURITY_APPLY_LEVELS="now,tomorrow"', text)
        self.assertEqual(french_hits(text), [])
        self.assertNotRegex(text, r"(?i)(token|password|secret)\s*=\s*\S")

    def test_no_real_profile_in_the_plugin_repository(self):
        found = [p for p in ROOT.rglob("profile.env") if ".git" not in p.parts]
        self.assertEqual(found, [])
        self.assertIn("profile.env", (ROOT / ".gitignore").read_text())


if __name__ == "__main__":
    unittest.main()
