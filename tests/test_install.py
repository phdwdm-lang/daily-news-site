"""Smoke tests for an unpacked release; no network or browser launches."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

PACKAGE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("daily_news_setup", PACKAGE / "scripts/setup.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)


class InstallationTests(unittest.TestCase):
    def test_new_path_and_repeated_init_preserve_private_profile(self):
        with tempfile.TemporaryDirectory() as scratch:
            workspace = Path(scratch) / "测试 空间" / "每日信息站"
            result = setup.initialize(workspace, package=PACKAGE)
            self.assertEqual(result["status"], "initialized")
            self.assertEqual(result["website"], "not-configured")
            profile = workspace / ".daily-news/profile.json"
            profile.write_text('{"schema_version":1,"facts":[]}', encoding="utf-8")
            saved = profile.read_bytes()
            self.assertEqual(setup.initialize(workspace, package=PACKAGE)["status"], "unchanged")
            self.assertEqual(profile.read_bytes(), saved)
            config = json.loads((workspace / ".daily-news/config.json").read_text(encoding="utf-8"))
            self.assertEqual(config["context"]["mode"], "none")
            self.assertEqual(config["theme"], "light")
            self.assertEqual(list((workspace / "data/issues").iterdir()), [])
            self.assertTrue((workspace / "skills/daily-news-site/scripts/collect.mjs").is_file())
            bundled_assets = workspace / "skills/daily-news-site/assets"
            self.assertFalse((bundled_assets / "project-template").exists())
            for name in ("site.js", "people.js"):
                renderer = Path("site-template/web") / name
                self.assertEqual((bundled_assets / renderer).read_bytes(),
                                 (PACKAGE / "assets" / renderer).read_bytes())
            self.assertTrue((workspace / "resources/vendor/alpine.min.js").is_file())
            self.assertFalse((workspace / "site").exists())
            self.assertFalse((workspace / "deployment").exists())
            self.assertTrue((workspace / "scripts/prepare_data_update.py").is_file())
            self.assertTrue((workspace / "scripts/upload_issue.mjs").is_file())
            self.assertTrue((workspace / "scripts/site_access.mjs").is_file())

    def test_clean_workspace_data_diagnostics_need_no_browser(self):
        with tempfile.TemporaryDirectory() as scratch:
            workspace = Path(scratch) / "data-workspace"
            setup.initialize(workspace, package=PACKAGE)
            doctor_spec = importlib.util.spec_from_file_location("installed_data_doctor", workspace / "scripts/doctor.py")
            doctor = importlib.util.module_from_spec(doctor_spec)
            doctor_spec.loader.exec_module(doctor)
            with patch.object(doctor.shutil, "which", side_effect=AssertionError("No browser probe in data mode")):
                result = doctor.diagnose(workspace)
            self.assertNotEqual(result["status"], "blocked", result)
            self.assertFalse(result["browser_required"])
            self.assertFalse(result["data_submission_verified"])
            self.assertTrue(any(row["name"] == "configuration" and row["status"] == "ok" for row in result["checks"]))

    def test_unrelated_existing_directory_is_untouched(self):
        with tempfile.TemporaryDirectory() as scratch:
            target = Path(scratch)
            marker = target / "my-content.txt"
            marker.write_text("preserve", encoding="utf-8")
            with self.assertRaises(ValueError):
                setup.initialize(target, package=PACKAGE)
            self.assertEqual(marker.read_text(encoding="utf-8"), "preserve")
            self.assertEqual(len(list(target.iterdir())), 1)


if __name__ == "__main__":
    unittest.main()
