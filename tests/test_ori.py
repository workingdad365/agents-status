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
    AGENTS, AgentStatus, StatusKind, _version, config_paths, install_command, scan_agent, uninstall_plan,
    update_command,
)
from agentup.instructions import sync_instructions
from agentup.latest import LatestError, ReleaseSource, fetch_latest, is_outdated, parse_version, release_source


SPEC = next(spec for spec in AGENTS if spec.key == "ori")


class OriTests(unittest.TestCase):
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

    def file(self, relative, data=b"\x7fELF\x02"):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o755)
        return path

    def status(self, executable, version="ori 0.18.5 (stable, updates off)"):
        return AgentStatus(SPEC, StatusKind.INSTALLED, executable, version, "openrouter")

    def test_spec_and_metadata(self):
        self.assertEqual(
            (SPEC.name, SPEC.binaries, SPEC.config_root, SPEC.version_args, SPEC.update_args),
            ("Ori", ("ori",), ".ori", ("--version", "--human"), ("update",)),
        )
        self.assertEqual(RELEASE_PAGES["ori"], "https://openrouter.ai/docs/guides/ori/changelog")

    def test_provider_probe(self):
        self.assertEqual(SPEC.provider_probe(self.home, {}), "openrouter")
        self.file(".ori/config.json", json.dumps({"region": "eu"}).encode())
        self.assertEqual(SPEC.provider_probe(self.home, {}), "openrouter (eu)")
        self.assertEqual(SPEC.provider_probe(self.home, {"ORI_OPENROUTER_REGION": "global"}), "openrouter")
        self.file(".ori/config.json", json.dumps({"endpoint": "https://gateway.example/api/v1", "region": "us"}).encode())
        self.assertEqual(SPEC.provider_probe(self.home, {}), "openrouter (https://gateway.example/api/v1)")
        self.assertEqual(
            SPEC.provider_probe(self.home, {"ORI_OPENROUTER_BASE_URL": "https://proxy.example/v1"}),
            "openrouter (https://proxy.example/v1)",
        )
        self.file(".ori/config.json", json.dumps({"env": {"ORI_OPENROUTER_ENDPOINT": "https://env.example/v1"}}).encode())
        self.assertEqual(SPEC.provider_probe(self.home, {}), "openrouter (https://env.example/v1)")
        self.file(".ori/config.json", b"{invalid")
        self.assertEqual(SPEC.provider_probe(self.home, {}), "openrouter")

    def test_config_paths_and_state_dir(self):
        self.assertEqual(config_paths(SPEC, home=self.home), (self.home / ".ori",))
        with patch.dict(os.environ, {"ORI_STATE_DIR": str(self.home / ".ori/agent")}):
            self.assertEqual(config_paths(SPEC, home=self.home), (self.home / ".ori",))
        with patch.dict(os.environ, {"ORI_STATE_DIR": str(self.home / "ori-state")}):
            self.assertEqual(config_paths(SPEC, home=self.home), (self.home / ".ori", self.home / "ori-state"))
        with patch.dict(os.environ, {"ORI_STATE_DIR": "~/ori-state"}):
            self.assertEqual(config_paths(SPEC, home=self.home), (self.home / ".ori", self.home / "ori-state"))

    def test_instructions_sync_skips_ori(self):
        source = self.file("global.md", b"# Instructions\n")
        (self.home / ".ori").mkdir()
        results = sync_instructions(source, (SPEC,), home=self.home, env={"PATH": ""})
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].outcome, "skip")
        self.assertEqual(results[0].destination, self.home / ".ori")
        self.assertIn("미지원", results[0].detail)

    @unittest.skipIf(sys.platform == "win32", "POSIX 실행 권한 검증")
    def test_scan_finds_official_install_and_disables_update_check(self):
        for env in ({}, {"ORI_INSTALL_DIR": str(self.home / "custom-bin")}):
            with self.subTest(env=env):
                directory = Path(env.get("ORI_INSTALL_DIR", self.home / ".local/bin"))
                executable = directory / "ori"
                executable.parent.mkdir(parents=True, exist_ok=True)
                executable.write_bytes(b"\x7fELF\x02")
                executable.chmod(0o755)
                with patch("agentup.core._version", return_value="ori 0.18.5 (stable, updates off)") as probe:
                    status = scan_agent(SPEC, home=self.home, env={**env, "PATH": ""})
                self.assertEqual((status.status, status.executable), (StatusKind.INSTALLED, executable))
                self.assertEqual(probe.call_args.args[1], ("--version", "--human"))
                self.assertEqual(probe.call_args.kwargs.get("extra_env"), {"ORI_NO_UPDATE_CHECK": "1"})
                executable.unlink()

    def test_version_passes_extra_env(self):
        script = "import os; print('ori 0.18.5' if os.environ.get('ORI_NO_UPDATE_CHECK') == '1' else 'bad')"
        self.assertEqual(
            _version(Path(sys.executable), ("-c", script), extra_env={"ORI_NO_UPDATE_CHECK": "1"}),
            "ori 0.18.5",
        )

    def test_install_and_update_commands(self):
        status = self.status(self.home / ".local/bin/ori")
        with patch("agentup.core._which", side_effect=lambda name: name):
            for platform_name, url, marker in (
                ("linux", "https://openrouter.ai/labs/ori/install.sh", "pipefail"),
                ("win32", "https://openrouter.ai/labs/ori/install.ps1", "LASTEXITCODE"),
            ):
                with self.subTest(platform=platform_name), patch("agentup.core.sys.platform", platform_name):
                    command, reason = install_command(status)
                    self.assertEqual(reason, "")
                    self.assertIn(url, command.display)
                    self.assertIn(marker, " ".join(command.argv))
        command, reason = update_command(status)
        self.assertEqual((command.argv, command.display, reason), ((str(status.executable), "update"), "ori update", ""))

    @unittest.skipIf(sys.platform == "win32", "POSIX Homebrew 경로 검증")
    def test_homebrew_update_and_uninstall(self):
        prefix = self.home / "homebrew"
        brew = self.file("homebrew/bin/brew", b"#!/bin/sh\n")
        target = self.file("homebrew/Cellar/ori/0.18.5/bin/ori")
        executable = prefix / "bin/ori"
        executable.symlink_to(target)
        status = self.status(executable)
        command, reason = update_command(status)
        self.assertEqual((command.argv, reason), ((str(brew), "upgrade", "--formula", "ori"), ""))
        plan, reason = uninstall_plan(status, home=self.home)
        self.assertEqual((plan.command.argv, reason), ((str(brew), "uninstall", "--formula", "ori"), ""))

    @unittest.skipIf(sys.platform == "win32", "POSIX 심볼릭 링크 검증")
    def test_unix_uninstall_removes_binary_and_symlink(self):
        binary = self.file(".local/bin/ori")
        plan, reason = uninstall_plan(self.status(binary), home=self.home)
        self.assertEqual((plan.paths, reason), ((binary,), ""))
        link = self.home / "usr-local-bin/ori"
        link.parent.mkdir(parents=True)
        link.symlink_to(binary)
        plan, reason = uninstall_plan(self.status(link), home=self.home)
        self.assertEqual((plan.paths, reason), ((link, binary), ""))
        custom_dir = self.home / "tools"
        custom = self.file("tools/ori")
        with patch.dict(os.environ, {"ORI_INSTALL_DIR": str(custom_dir)}):
            plan, reason = uninstall_plan(self.status(custom), home=self.home)
        self.assertEqual((plan.paths, reason), ((custom,), ""))

    def test_windows_uninstall_removes_binary_and_old_backup(self):
        executable = self.file(".local/bin/ori.exe", b"MZ\x90\x00")
        stale = self.file(".local/bin/ori.exe.old", b"MZ\x90\x00")
        with patch("agentup.core.sys.platform", "win32"), patch("agentup.core._which", return_value=None):
            plan, reason = uninstall_plan(self.status(executable), home=self.home)
        self.assertEqual((plan.paths, reason), ((executable, stale), ""))

    def test_unknown_layout_is_not_uninstalled(self):
        executable = self.file("opt/ori", b"#!/bin/sh\n")
        plan, reason = uninstall_plan(self.status(executable), home=self.home)
        self.assertIsNone(plan)
        self.assertIn("Ori", reason)

    def test_latest_channel_selection_and_parsing(self):
        status = self.status(self.home / ".local/bin/ori", "ori 0.18.5 (alpha, updates off)")
        self.assertEqual(parse_version("ori", status.version), "0.18.5")
        self.assertEqual(release_source(status, home=self.home), ReleaseSource("ori", "stable"))
        self.assertEqual(
            release_source(self.status(self.home / ".local/bin/ori", "ori 0.18.5-alpha (alpha)"), home=self.home),
            ReleaseSource("ori", "alpha"),
        )
        self.file(".ori/config.json", json.dumps({"earlyAccess": True}).encode())
        self.assertEqual(release_source(status, home=self.home), ReleaseSource("ori", "alpha"))
        self.file(".ori/config.json", json.dumps({"earlyAccess": True, "channel": "stable"}).encode())
        self.assertEqual(release_source(status, home=self.home), ReleaseSource("ori", "stable"))
        with patch.dict(os.environ, {"ORI_CHANNEL": "alpha"}):
            self.assertEqual(release_source(status, home=self.home), ReleaseSource("ori", "alpha"))

        with patch("agentup.latest._fetch", return_value=b"0.18.5+eeae653\n") as fetch:
            latest = fetch_latest(ReleaseSource("ori", "stable"))
            self.assertEqual(latest, "0.18.5+eeae653")
            fetch.assert_called_once_with("https://openrouter.ai/labs/ori/version", "text/plain")
        self.assertFalse(is_outdated(status, "0.18.5+eeae653"))
        self.assertTrue(is_outdated(self.status(self.home / ".local/bin/ori", "ori 0.18.4"), "0.18.5+eeae653"))

        with patch("agentup.latest._fetch", return_value=b"0.18.5-alpha+f65bc70\n") as fetch:
            latest = fetch_latest(ReleaseSource("ori", "alpha"))
            self.assertEqual(latest, "0.18.5-alpha+f65bc70")
            fetch.assert_called_once_with(
                "https://raw.githubusercontent.com/OpenRouterLabs/ori-releases/main/version-alpha",
                "text/plain",
            )
        self.assertFalse(is_outdated(status, "0.18.5-alpha+f65bc70"))

        for body in (b"", b"v0.18.5\n", b"<html>", b"\xff"):
            with self.subTest(body=body), patch("agentup.latest._fetch", return_value=body):
                with self.assertRaises(LatestError):
                    fetch_latest(ReleaseSource("ori", "stable"))


if __name__ == "__main__":
    unittest.main()
