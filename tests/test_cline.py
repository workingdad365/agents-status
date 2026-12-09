import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import tests  # noqa: F401  -s tests 실행에서도 공통 테스트 환경(오프라인, 한국어) 적용
from agentup.browser import RELEASE_PAGES
from agentup.core import (
    AGENTS, AgentStatus, StatusKind, config_paths, install_command, uninstall_plan, update_command,
)
from agentup.instructions import sync_instructions
from agentup.latest import ReleaseSource, release_source


SPECS = {spec.key: spec for spec in AGENTS}


class ClineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        environment = patch.dict(os.environ, {"HOME": str(self.home)}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        platform = patch("agentup.core.sys.platform", "linux")
        platform.start()
        self.addCleanup(platform.stop)

    def file(self, relative, data):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")
        return path

    def probe(self, env=None):
        return SPECS["cline"].provider_probe(self.home, env or {})

    def npm_install(self):
        prefix = self.home / "node"
        root = prefix / "lib/node_modules/cline"
        (root / "bin").mkdir(parents=True)
        (root / "package.json").write_text(json.dumps({"name": "cline"}))
        target = root / "bin/cline"
        target.touch()
        (prefix / "bin").mkdir()
        npm = prefix / "bin/npm"
        npm.touch()
        executable = prefix / "bin/cline"
        executable.symlink_to(target)
        return prefix, npm, executable

    def test_spec_and_metadata(self):
        spec = SPECS["cline"]
        self.assertEqual((spec.name, spec.binaries, spec.config_root, spec.update_args),
                         ("Cline CLI", ("cline",), ".cline", ("update",)))
        self.assertIn("cline", RELEASE_PAGES)
        status = AgentStatus(spec, StatusKind.INSTALLED, Path("/x/cline"), "3.0.76", "-")
        self.assertEqual(release_source(status, home=self.home), ReleaseSource("npm", "cline"))

    def test_provider_precedence(self):
        self.assertEqual(self.probe(), "unknown")
        settings = ".cline/data/settings/providers.json"
        self.file(settings, json.dumps({"version": 1, "providers": {"anthropic": {"settings": {}}}}))
        self.assertEqual(self.probe(), "anthropic (인증 기반 추정)")
        self.file(settings, json.dumps({"providers": {"cline": {}, "openrouter": {}}}))
        self.assertEqual(self.probe(), "자동 선택 (인증 후보: cline,openrouter)")
        self.file(settings, json.dumps({"lastUsedProvider": "openrouter", "providers": {"cline": {}}}))
        self.assertEqual(self.probe(), "openrouter")
        self.file("custom/data/settings/providers.json", json.dumps({"lastUsedProvider": "gemini"}))
        self.assertEqual(self.probe({"CLINE_DIR": str(self.home / "custom")}), "gemini")
        self.file("data-only/settings/providers.json", json.dumps({"lastUsedProvider": "ollama"}))
        self.assertEqual(self.probe({"CLINE_DATA_DIR": str(self.home / "data-only")}), "ollama")
        self.assertEqual(self.probe({"CLINE_DATA_DIR": "~/data-only"}), "ollama")
        self.file(settings, "{invalid")
        self.assertEqual(self.probe(), "unknown")
        self.file(settings, "[]")
        self.assertEqual(self.probe(), "unknown")

    def test_config_paths_include_custom_data_dir(self):
        self.assertEqual(config_paths(SPECS["cline"], home=self.home), (self.home / ".cline",))
        with patch.dict(os.environ, {"CLINE_DIR": str(self.home / "conf"), "CLINE_DATA_DIR": str(self.home / "state")}):
            self.assertEqual(config_paths(SPECS["cline"], home=self.home), (self.home / "conf", self.home / "state"))

    def test_instructions_go_to_global_rules(self):
        source = self.file("source.md", "# 지침\n")
        (self.home / ".cline").mkdir()
        results = sync_instructions(source, (SPECS["cline"],), home=self.home, env={"PATH": ""})
        self.assertEqual([result.outcome for result in results], ["copy"])
        self.assertEqual((self.home / ".cline/rules/AGENTS.md").read_text(encoding="utf-8"), "# 지침\n")

    @unittest.skipIf(sys.platform == "win32", "POSIX npm/Bun 전역 설치 구조 검증")
    def test_npm_install_update_and_uninstall(self):
        prefix, npm, executable = self.npm_install()
        status = AgentStatus(SPECS["cline"], StatusKind.INSTALLED, executable, "3.0.70", "-")
        options = ("--allow-scripts=cline", "--ignore-scripts=false", "--include=optional")
        command, reason = update_command(status)
        self.assertEqual(reason, "")
        self.assertEqual(command.argv, (str(npm), "install", "--global", "--prefix", str(prefix), *options, "cline@latest"))
        plan, reason = uninstall_plan(status, home=self.home)
        self.assertEqual(reason, "")
        self.assertEqual(plan.command.argv, (str(npm), "uninstall", "--global", "--prefix", str(prefix), "cline"))
        self.assertEqual(plan.prepare.argv, (str(executable), "hub", "stop"))
        missing = AgentStatus(SPECS["cline"], StatusKind.MISSING, None, "-", "-")
        with patch("agentup.core._which", return_value="/usr/bin/npm"):
            command, reason = install_command(missing)
        self.assertEqual(command.argv, ("/usr/bin/npm", "install", "--global", *options, "cline@latest"))

    @unittest.skipIf(sys.platform == "win32", "POSIX npm/Bun 전역 설치 구조 검증")
    def test_bun_install_uses_bun_and_unknown_install_uses_self_update(self):
        root = self.home / ".bun/install/global/node_modules/cline"
        root.mkdir(parents=True)
        (root / "package.json").write_text(json.dumps({"name": "cline"}))
        (root / "cline").touch()
        (self.home / ".bun/bin").mkdir(parents=True)
        bun = self.home / ".bun/bin/bun"
        bun.touch()
        executable = self.home / ".bun/bin/cline"
        executable.symlink_to(root / "cline")
        status = AgentStatus(SPECS["cline"], StatusKind.INSTALLED, executable, "3.0.70", "-")
        command, _ = update_command(status)
        self.assertEqual(command.argv, (str(bun), "add", "--global", "cline@latest"))
        other = AgentStatus(SPECS["cline"], StatusKind.INSTALLED, Path("/opt/custom/cline"), "3.0.70", "-")
        command, reason = update_command(other)
        self.assertEqual((command.argv, reason), (("/opt/custom/cline", "update"), ""))


if __name__ == "__main__":
    unittest.main()
