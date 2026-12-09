import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import tests  # noqa: F401  -s tests 실행에서도 공통 테스트 환경(오프라인, 한국어) 적용
from agentup import settings
from agentup.instructions import user_instructions_path


class LegacyConfigMigrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.enterContext(patch("agentup.settings._config_base", return_value=self.base))
        self.legacy = self.base / "agents-status"

    def test_copies_legacy_directory_and_keeps_original(self):
        self.legacy.mkdir()
        (self.legacy / "GLOBAL_INSTRUCTIONS.md").write_text("edited", encoding="utf-8")
        (self.legacy / "GLOBAL_INSTRUCTIONS.base.sha256").write_text("abc\n", encoding="ascii")
        self.assertEqual(settings.migrate_legacy_config(), self.base / "agentup")
        self.assertEqual(user_instructions_path().read_text(encoding="utf-8"), "edited")
        self.assertEqual((self.base / "agentup/GLOBAL_INSTRUCTIONS.base.sha256").read_text(encoding="ascii"), "abc\n")
        self.assertTrue((self.legacy / "GLOBAL_INSTRUCTIONS.md").is_file())
        self.assertEqual(sorted(path.name for path in self.base.iterdir()), ["agents-status", "agentup"])

    def test_existing_new_directory_is_not_overwritten(self):
        self.legacy.mkdir()
        (self.legacy / "GLOBAL_INSTRUCTIONS.md").write_text("old", encoding="utf-8")
        (self.base / "agentup").mkdir()
        (self.base / "agentup/GLOBAL_INSTRUCTIONS.md").write_text("new", encoding="utf-8")
        self.assertIsNone(settings.migrate_legacy_config())
        self.assertEqual(user_instructions_path().read_text(encoding="utf-8"), "new")

    def test_missing_legacy_directory_creates_nothing(self):
        self.assertIsNone(settings.migrate_legacy_config())
        self.assertEqual(list(self.base.iterdir()), [])

    def test_copy_failure_leaves_no_partial_directory(self):
        self.legacy.mkdir()
        (self.legacy / "GLOBAL_INSTRUCTIONS.md").write_text("edited", encoding="utf-8")
        with patch("agentup.settings.shutil.copytree", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                settings.migrate_legacy_config()
        self.assertEqual([path.name for path in self.base.iterdir()], ["agents-status"])


class ConfigDirectoryTests(unittest.TestCase):
    @unittest.skipIf(sys.platform in ("win32", "darwin"), "XDG 경로는 Linux 전용")
    def test_linux_uses_xdg_config_home(self):
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/xdg-config"}):
            self.assertEqual(settings.config_dir(), Path("/tmp/xdg-config/agentup"))
            self.assertEqual(settings.legacy_config_dir(), Path("/tmp/xdg-config/agents-status"))


if __name__ == "__main__":
    unittest.main()
