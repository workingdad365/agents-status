import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import tests  # noqa: F401  -s tests 실행에서도 공통 테스트 환경(오프라인, 한국어) 적용
from agentup.core import (
    AGENTS, AgentStatus, StatusKind, config_paths, install_command, scan_agent, uninstall_plan, update_command,
)
from agentup.instructions import sync_instructions
from agentup.latest import LatestError, ReleaseSource, fetch_latest, parse_version, release_source


SPEC = next(spec for spec in AGENTS if spec.key == "grok")


class GrokTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        environment = patch.dict(os.environ, {"HOME": str(self.home), "LOCALAPPDATA": str(self.home / "AppData/Local")}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def file(self, relative, data=b"\x7fELF\x02"):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o755)
        return path

    def symlink(self, relative, target):
        link = self.home / relative
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        return link

    def status(self, executable):
        return AgentStatus(SPEC, StatusKind.INSTALLED, executable, "grok 1.0.100 (a43f92cc35ed) [stable]", "-")

    def test_provider_follows_default_model_endpoint(self):
        self.assertEqual(SPEC.provider_probe(self.home, {}), "xai")
        self.file(".grok/config.toml", b'[models]\ndefault = "grok-build"\n')
        self.assertEqual(SPEC.provider_probe(self.home, {}), "xai")
        self.assertEqual(
            SPEC.provider_probe(self.home, {"GROK_MODELS_BASE_URL": "https://gateway.example/v1"}),
            "openai 호환 (https://gateway.example/v1)",
        )
        self.file("custom/config.toml", (
            b'[models]\ndefault = "local"\n'
            b'[model.other]\nbase_url = "https://wrong.example/v1"\n'
            b'[model.local]\nmodel = "llama"\nbase_url = "http://localhost:11434/v1"\n'
        ))
        env = {"GROK_HOME": str(self.home / "custom")}
        self.assertEqual(SPEC.provider_probe(self.home, env), "openai 호환 (http://localhost:11434/v1)")
        self.file("custom/config.toml", b"[models\n")
        self.assertEqual(SPEC.provider_probe(self.home, env), "unknown")

    def test_config_home_override_and_instructions(self):
        source = self.file("global.md", b"# Instructions\n")
        root = self.home / "custom-grok"
        root.mkdir()
        env = {"GROK_HOME": str(root), "PATH": ""}
        with patch.dict(os.environ, env):
            status = scan_agent(SPEC, home=self.home, env=env)
            self.assertEqual(status.status, StatusKind.CONFIG_ONLY)
            self.assertEqual(config_paths(SPEC, home=self.home), (root,))
            result = sync_instructions(source, (SPEC,), home=self.home, env=env)[0]
        self.assertEqual((result.outcome, result.destination), ("copy", root / "AGENTS.md"))
        self.assertEqual(result.destination.read_bytes(), source.read_bytes())

    @unittest.skipIf(sys.platform == "win32", "POSIX 실행 권한 검증")
    def test_scan_finds_official_bin_outside_path(self):
        for env in ({}, {"GROK_BIN_DIR": str(self.home / "tools")}):
            with self.subTest(env=env):
                directory = Path(env.get("GROK_BIN_DIR", self.home / ".grok/bin"))
                executable = directory / "grok"
                executable.parent.mkdir(parents=True, exist_ok=True)
                executable.write_text("#!/bin/sh\n", encoding="utf-8")
                executable.chmod(0o755)
                with patch("agentup.core._version", return_value="grok 1.0.100 (a43f92cc35ed) [stable]"):
                    status = scan_agent(SPEC, home=self.home, env={**env, "PATH": ""})
                self.assertEqual((status.status, status.executable), (StatusKind.INSTALLED, executable))
                executable.unlink()

    def test_install_and_update_commands(self):
        status = self.status(self.home / ".grok/bin/grok")
        with patch("agentup.core._which", side_effect=lambda name: name):
            for platform, url, marker in (
                ("linux", "https://x.ai/cli/install.sh", "pipefail"),
                ("win32", "https://x.ai/cli/install.ps1", "LASTEXITCODE"),
            ):
                with self.subTest(platform=platform), patch("agentup.core.sys.platform", platform):
                    command, reason = install_command(status)
                    self.assertEqual(reason, "")
                    self.assertIn(url, command.display)
                    self.assertIn(marker, " ".join(command.argv))
        command, reason = update_command(status)
        self.assertEqual((command.argv, command.display, reason), ((str(status.executable), "update"), "grok update", ""))

    @unittest.skipIf(sys.platform == "win32", "POSIX 심볼릭 링크 검증")
    def test_npm_grok_command_is_not_updated(self):
        target = self.file("npm/lib/node_modules/@vibe-kit/grok-cli/dist/index.js", b"#!/usr/bin/env node\n")
        executable = self.symlink("npm/bin/grok", target)
        command, reason = update_command(self.status(executable))
        self.assertIsNone(command)
        self.assertIn("Grok Build가 아니므로", reason)

    @unittest.skipIf(sys.platform == "win32", "POSIX 심볼릭 링크 검증")
    def test_unix_uninstall_removes_links_binary_and_preserves_settings(self):
        binary = self.file(".grok/downloads/grok-linux-x86_64")
        settings = self.file(".grok/config.toml", b"[models]\n")
        for name in ("grok", "agent"):
            self.symlink(f".grok/bin/{name}", Path("../downloads/grok-linux-x86_64"))
            self.symlink(f".local/bin/{name}", self.home / f".grok/bin/{name}")
        unrelated = self.symlink(".local/bin/other", binary)
        plan, reason = uninstall_plan(self.status(self.home / ".local/bin/grok"), home=self.home)
        self.assertEqual(reason, "")
        self.assertEqual(plan.paths, (
            self.home / ".local/bin/grok", self.home / ".local/bin/agent",
            self.home / ".grok/bin", self.home / ".grok/downloads",
        ))
        self.assertNotIn(settings, plan.paths)
        self.assertNotIn(unrelated, plan.paths)
        plan, _ = uninstall_plan(self.status(self.home / ".grok/bin/grok"), home=self.home)
        self.assertEqual(plan.paths, (
            self.home / ".local/bin/grok", self.home / ".local/bin/agent",
            self.home / ".grok/bin", self.home / ".grok/downloads",
        ))
        for name in ("grok", "agent"):
            (self.home / f".local/bin/{name}").unlink()
        plan, _ = uninstall_plan(self.status(self.home / ".grok/bin/grok"), home=self.home)
        self.assertEqual(plan.paths, (self.home / ".grok/bin", self.home / ".grok/downloads"))

    def test_windows_uninstall_removes_copied_binaries_and_bundled_git(self):
        executable = self.file(".grok/bin/grok.exe", b"MZ\x90\x00")
        self.file(".grok/downloads/grok-windows-x86_64.exe", b"MZ\x90\x00")
        git = self.home / "AppData/Local/grok/git"
        git.mkdir(parents=True)
        with patch("agentup.core.sys.platform", "win32"), patch("agentup.core._which", return_value=None):
            plan, reason = uninstall_plan(self.status(executable), home=self.home)
        self.assertEqual(reason, "")
        self.assertEqual(plan.paths, (self.home / ".grok/bin", self.home / ".grok/downloads", git))

    def test_unknown_layout_is_not_uninstalled(self):
        executable = self.file("opt/grok", b"#!/bin/sh\n")
        plan, reason = uninstall_plan(self.status(executable), home=self.home)
        self.assertIsNone(plan)
        self.assertIn("Grok Build", reason)

    def test_latest_follows_channel_pointer(self):
        status = self.status(self.home / ".grok/bin/grok")
        self.assertEqual(parse_version("grok", status.version), "1.0.100")
        self.assertEqual(release_source(status, home=self.home), ReleaseSource("grok", "stable"))
        for value, expected in (("alpha", "alpha"), ("enterprise", "enterprise"), ("unknown", "stable")):
            with self.subTest(channel=value):
                self.file(".grok/config.toml", f'[cli]\ninstaller = "internal"\nchannel = "{value}"\n'.encode())
                self.assertEqual(release_source(status, home=self.home), ReleaseSource("grok", expected))
        with patch("agentup.latest._fetch", return_value=b"1.0.103\n") as fetch:
            self.assertEqual(fetch_latest(ReleaseSource("grok", "alpha")), "1.0.103")
            fetch.assert_called_once_with("https://x.ai/cli/alpha", "text/plain")
        for body in (b"", b"v1.0.0\n", b"<html>", b"\xff"):
            with self.subTest(body=body), patch("agentup.latest._fetch", return_value=body):
                with self.assertRaises(LatestError):
                    fetch_latest(ReleaseSource("grok", "stable"))


if __name__ == "__main__":
    unittest.main()
