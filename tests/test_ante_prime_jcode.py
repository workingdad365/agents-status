import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from agents_status.browser import RELEASE_PAGES
from agents_status.core import (
    AGENTS, AgentStatus, StatusKind, config_paths, install_command, scan_agent, uninstall_plan, update_command,
)
from agents_status.instructions import sync_instructions
from agents_status.latest import ReleaseSource, parse_version, release_source


SPECS = {spec.key: spec for spec in AGENTS}
ELF = b"\x7fELF\x02"
PE = b"MZ\x90\x00"


class AntePrimeJcodeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        environment = patch.dict(os.environ, {
            "HOME": str(self.home),
            "APPDATA": str(self.home / "AppData/Roaming"),
            "LOCALAPPDATA": str(self.home / "AppData/Local"),
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        platform = patch("agents_status.core.sys.platform", "linux")
        platform.start()
        self.addCleanup(platform.stop)

    def file(self, relative, data=ELF):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        path.chmod(0o755)
        return path

    def symlink(self, relative, target):
        link = self.home / relative
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        return link

    def status(self, key, executable, version="1.0.0"):
        return AgentStatus(SPECS[key], StatusKind.INSTALLED, executable, version, "-")

    def probe(self, key, env=None):
        return SPECS[key].provider_probe(self.home, env or {})

    def test_ante_provider_and_directories(self):
        self.assertEqual(self.probe("ante"), "unknown")
        self.file(".ante/auth/credentials/oauth/anthropic", "token")
        self.assertEqual(self.probe("ante"), "anthropic (인증 기반 추정)")
        self.file(".ante/auth/credentials/secret/openai", "key")
        self.assertEqual(self.probe("ante"), "자동 선택 (인증 후보: anthropic,openai)")
        self.file(".ante/settings.json", json.dumps({"provider": "gemini"}))
        self.assertEqual(self.probe("ante"), "gemini")
        self.file(".ante/pi.settings.json", json.dumps({"provider": "offline"}))
        self.assertEqual(self.probe("ante", {"ANTE_PROFILE": "pi"}), "offline")
        self.assertEqual(self.probe("ante", {"ANTE_PROFILE": "missing"}), "gemini")
        self.file("custom-ante/settings.json", json.dumps({"provider": "openrouter"}))
        self.assertEqual(self.probe("ante", {"ANTE_HOME": str(self.home / "custom-ante")}), "openrouter")
        self.file(".ante/settings.json", "{invalid")
        self.assertEqual(self.probe("ante"), "unknown")
        self.file(".ante/settings.json", "[]")
        self.assertEqual(self.probe("ante"), "unknown")
        self.assertEqual(config_paths(SPECS["ante"], home=self.home), (
            self.home / ".ante", self.home / ".cache/ante",
        ))
        with patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.home / "xdg-cache")}):
            self.assertEqual(config_paths(SPECS["ante"], home=self.home), (
                self.home / ".ante", self.home / "xdg-cache/ante",
            ))
        with patch("agents_status.core.sys.platform", "darwin"):
            self.assertEqual(config_paths(SPECS["ante"], home=self.home), (
                self.home / ".ante", self.home / "Library/Caches/ante",
            ))
        with patch("agents_status.core.sys.platform", "win32"):
            self.assertEqual(config_paths(SPECS["ante"], home=self.home), (
                self.home / ".ante", self.home / "AppData/Local/ante",
            ))

    def test_prime_agent_provider_and_directories(self):
        self.assertEqual(self.probe("prime-agent"), "unknown")
        self.file(".prime/agent/auth.json", json.dumps({
            "serper": {"type": "api_key"}, "eco": {"type": "api_key"},
            "mcp:github": {"type": "oauth"}, "prime-inference": {"type": "api_key"},
        }))
        self.assertEqual(self.probe("prime-agent"), "prime-inference (인증 기반 추정)")
        self.file(".prime/agent/auth.json", json.dumps({
            "prime-inference": {"type": "api_key"}, "anthropic": {"type": "api_key"},
        }))
        self.assertEqual(self.probe("prime-agent"), "자동 선택 (인증 후보: prime-inference,anthropic)")
        self.file(".prime/agent/settings.json", json.dumps({"defaultProvider": "openai-codex"}))
        self.assertEqual(self.probe("prime-agent"), "openai-codex")
        self.assertEqual(self.probe("prime-agent", {"PRIME_AGENT_MODEL_PROVIDER": "google"}), "google")
        self.file("custom-prime/settings.json", json.dumps({"defaultProvider": "openrouter"}))
        self.assertEqual(self.probe("prime-agent", {"PRIME_AGENT_CODING_AGENT_DIR": "~/custom-prime"}), "openrouter")
        self.assertEqual(self.probe("prime-agent", {"PRIME_AGENT_CODING_AGENT_DIR": "~\\custom-prime"}), "openrouter")
        self.file(".prime/agent/settings.json", "{broken")
        self.assertEqual(self.probe("prime-agent"), "unknown")
        # ~/.prime/config.json(prime-cli 공유 설정)을 보존하기 위해 ~/.prime/agent만 삭제 대상에 포함함.
        self.assertEqual(config_paths(SPECS["prime-agent"], home=self.home), (self.home / ".prime/agent",))

    def test_jcode_provider_and_directories(self):
        self.assertEqual(self.probe("jcode"), "unknown")
        self.file(".jcode/auth.json", "{}")
        self.assertEqual(self.probe("jcode"), "claude (인증 기반 추정)")
        self.file(".config/jcode/openrouter.env", "OPENROUTER_API_KEY=x\n")
        self.assertEqual(self.probe("jcode"), "자동 선택 (인증 후보: claude,openrouter)")
        self.file(".jcode/config.toml", '[provider]\ndefault_model = "copilot:claude-opus-4.6"\n')
        self.assertEqual(self.probe("jcode"), "copilot")
        self.file(".jcode/config.toml", '[provider]\ndefault_provider = "auto"\ndefault_model = "claude-api:claude-fable-5"\n')
        self.assertEqual(self.probe("jcode"), "claude-api")
        self.file(".jcode/config.toml", '[provider]\ndefault_provider = "openai"\n')
        self.assertEqual(self.probe("jcode"), "openai")
        self.assertEqual(self.probe("jcode", {"JCODE_PROVIDER": "auto"}), "openai")
        self.assertEqual(self.probe("jcode", {"JCODE_PROVIDER": "gemini"}), "gemini")
        self.assertEqual(self.probe("jcode", {
            "JCODE_INITIAL_PROVIDER_EXPLICIT": "1",
            "JCODE_ACTIVE_PROVIDER": "antigravity",
            "JCODE_PROVIDER": "gemini",
        }), "antigravity")
        self.file("custom-jcode/config/jcode/deepseek.env", "DEEPSEEK_API_KEY=x\n")
        self.assertEqual(self.probe("jcode", {"JCODE_HOME": str(self.home / "custom-jcode")}), "deepseek (인증 기반 추정)")
        self.file(".jcode/config.toml", "[provider\n")
        self.assertEqual(self.probe("jcode"), "unknown")
        self.assertEqual(config_paths(SPECS["jcode"], home=self.home), (
            self.home / ".jcode", self.home / ".config/jcode", self.home / ".cache/jcode",
        ))
        with patch.dict(os.environ, {"JCODE_HOME": str(self.home / "custom-jcode")}):
            self.assertEqual(config_paths(SPECS["jcode"], home=self.home), (self.home / "custom-jcode",))
        with patch("agents_status.core.sys.platform", "darwin"):
            self.assertEqual(config_paths(SPECS["jcode"], home=self.home), (
                self.home / ".jcode",
                self.home / "Library/Application Support/jcode",
                self.home / "Library/Caches/jcode",
            ))
        with patch("agents_status.core.sys.platform", "win32"):
            self.assertEqual(config_paths(SPECS["jcode"], home=self.home), (
                self.home / ".jcode",
                self.home / "AppData/Roaming/jcode",
                self.home / "AppData/Local/jcode",
            ))

    def test_instruction_destinations_and_overrides(self):
        source = self.file("global.md", "# Instructions\n")
        expected = {
            "ante": ".ante/AGENTS.md",
            "prime-agent": ".prime/agent/AGENTS.md",
            "jcode": ".jcode/prompt-overlay.md",
        }
        for relative in expected.values():
            (self.home / relative).parent.mkdir(parents=True, exist_ok=True)
        results = sync_instructions(source, tuple(SPECS[key] for key in expected), home=self.home, env={})
        self.assertEqual([result.outcome for result in results], ["copy", "copy", "copy"])
        for relative in expected.values():
            self.assertEqual((self.home / relative).read_bytes(), source.read_bytes())
        for key, variable, filename in (
            ("ante", "ANTE_HOME", "AGENTS.md"),
            ("prime-agent", "PRIME_AGENT_CODING_AGENT_DIR", "AGENTS.md"),
            ("jcode", "JCODE_HOME", "prompt-overlay.md"),
        ):
            with self.subTest(key=key):
                root = self.home / f"custom-{key}"
                root.mkdir()
                env = {variable: str(root), "PATH": ""}
                self.assertEqual(scan_agent(SPECS[key], home=self.home, env=env).status, StatusKind.CONFIG_ONLY)
                result = sync_instructions(source, (SPECS[key],), home=self.home, env=env)[0]
                self.assertEqual((result.outcome, result.destination), ("copy", root / filename))

    def test_install_commands(self):
        with patch("agents_status.core._which", side_effect=lambda name, path=None: name):
            with patch("agents_status.core.sys.platform", "linux"):
                command, reason = install_command(self.status("ante", None))
                self.assertEqual(reason, "")
                self.assertEqual(command.display, "curl -fsSL https://ante.run/install.sh | bash")
                command, reason = install_command(self.status("prime-agent", None))
                self.assertEqual(reason, "")
                self.assertEqual(command.display, "curl -fsSL https://app.primeintellect.ai/prime-agent/install.sh | sh")
                command, reason = install_command(self.status("jcode", None))
                self.assertEqual(reason, "")
                self.assertEqual(command.display, "curl -fsSL https://jcode.sh/install | bash")
            with patch("agents_status.core.sys.platform", "win32"):
                command, reason = install_command(self.status("ante", None))
                self.assertIsNone(command)
                self.assertIn("WSL", reason)
                command, reason = install_command(self.status("prime-agent", None))
                self.assertEqual(reason, "")
                self.assertIn("irm https://app.primeintellect.ai/prime-agent/install.ps1", command.display)
                command, reason = install_command(self.status("jcode", None))
                self.assertEqual(reason, "")
                self.assertIn("irm https://jcode.sh/install.ps1", command.display)

    def test_scan_finds_official_install_outside_path(self):
        if sys.platform != "win32":
            for key, relative, env in (
                ("ante", ".ante/bin/ante", {}),
                ("ante", "ante-bin/ante", {"ANTE_INSTALL_DIR": str(self.home / "ante-bin")}),
                ("prime-agent", ".local/bin/prime-agent", {}),
                ("prime-agent", "pa-prefix/bin/prime-agent", {"PRIME_AGENT_RUST_PREFIX": str(self.home / "pa-prefix")}),
                ("jcode", ".local/bin/jcode", {}),
                ("jcode", "jc-bin/jcode", {"JCODE_INSTALL_DIR": str(self.home / "jc-bin")}),
                ("jcode", "jc-home/bin/jcode", {"JCODE_HOME": str(self.home / "jc-home")}),
            ):
                with self.subTest(key=key, relative=relative):
                    executable = self.file(relative)
                    with patch("agents_status.core._version", return_value="1.0.0"):
                        status = scan_agent(SPECS[key], home=self.home, env={**env, "PATH": ""})
                    self.assertEqual((status.status, status.executable), (StatusKind.INSTALLED, executable))
                    executable.unlink()
        with patch("agents_status.core.sys.platform", "win32"), patch("agents_status.core._version", return_value="1.0.0"):
            pa_cmd = self.file(".local/bin/prime-agent.cmd", "@echo off\r\n")
            status = scan_agent(SPECS["prime-agent"], home=self.home, env={"PATH": ""})
            self.assertEqual((status.status, status.executable), (StatusKind.INSTALLED, pa_cmd))
            jcode_exe = self.file("AppData/Local/jcode/bin/jcode.exe", PE)
            status = scan_agent(SPECS["jcode"], home=self.home, env={"PATH": ""})
            self.assertEqual((status.status, status.executable), (StatusKind.INSTALLED, jcode_exe))

    @unittest.skipIf(sys.platform == "win32", "POSIX Homebrew 구조 검증")
    def test_homebrew_installs_use_brew(self):
        brew = self.file("brew/bin/brew", "#!/bin/sh\n")
        for key, directory, package, flag in (
            ("ante", "Cellar", "ante", "--formula"),
            ("prime-agent", "Cellar", "prime-agent", "--formula"),
            ("prime-agent", "Caskroom", "prime-agent", "--cask"),
            ("jcode", "Cellar", "jcode", "--formula"),
        ):
            with self.subTest(key=key, directory=directory):
                target = self.file(f"brew/{directory}/{package}/1.0.0/bin/{SPECS[key].binaries[0]}")
                executable = self.symlink(f"brew/bin/{SPECS[key].binaries[0]}", target)
                command, reason = update_command(self.status(key, executable), home=self.home)
                self.assertEqual(reason, "")
                self.assertEqual(command.argv, (str(brew), "upgrade", flag, package))
                plan, reason = uninstall_plan(self.status(key, executable), home=self.home)
                self.assertEqual(reason, "")
                self.assertEqual(plan.command.argv, (str(brew), "uninstall", flag, package))
                executable.unlink()

    def test_ante_uninstall_layouts(self):
        binary = self.file(".ante/bin/ante")
        plan, reason = uninstall_plan(self.status("ante", binary), home=self.home)
        self.assertEqual((plan.paths, reason), ((self.home / ".ante/bin",), ""))
        with patch.dict(os.environ, {"ANTE_INSTALL_DIR": str(self.home / "tools")}):
            custom = self.file("tools/ante")
            plan, reason = uninstall_plan(self.status("ante", custom), home=self.home)
            self.assertEqual((plan.paths, reason), ((custom,), ""))
        other = self.file("opt/ante")
        plan, _ = uninstall_plan(self.status("ante", other), home=self.home)
        self.assertIsNone(plan)

    def test_prime_agent_unix_and_windows_update_and_uninstall(self):
        # Unix 공식 설치 레이아웃: ~/.local/bin/prime-agent 런처 + ~/.local/share/prime-agent 페이로드.
        launcher = self.file(".local/bin/prime-agent", '#!/bin/sh\nexec "$(dirname "$0")/../share/prime-agent/prime-agent" "$@"\n')
        self.file(".local/bin/uv")
        self.file(".local/share/prime-agent/prime-agent")
        self.file(".local/share/prime-agent/.prime-agent-install", "install-rust.sh channel stable\n")
        old_gen = self.home / ".local/share/prime-agent.old.123"
        old_gen.mkdir(parents=True)
        generations = self.file(".local/share/.prime-agent-install-generations", "x\n")
        command, reason = update_command(self.status("prime-agent", launcher), home=self.home)
        self.assertEqual((command.argv, reason), ((str(launcher), "update"), ""))
        plan, reason = uninstall_plan(self.status("prime-agent", launcher), home=self.home)
        self.assertEqual(reason, "")
        self.assertEqual(plan.prepare.argv, (str(launcher), "shutdown", "--force"))
        self.assertEqual(plan.paths, (
            launcher, self.home / ".local/share/prime-agent", generations, old_gen,
        ))
        self.assertNotIn(self.home / ".local/bin/uv", plan.paths)
        # 알 수 없는 래퍼는 삭제하지 않음.
        unrelated = self.file(".local/bin/prime-agent", "#!/bin/sh\necho custom\n")
        self.assertIsNone(uninstall_plan(self.status("prime-agent", unrelated), home=self.home)[0])

        # Windows 공식 설치 레이아웃: PowerShell 설치 스크립트 재실행으로 업데이트하고 런처 쌍+페이로드 삭제.
        prefix = self.home / "custom-pa"
        win_cmd = self.file("custom-pa/bin/prime-agent.cmd", '@echo off\r\n"%~dp0..\\share\\prime-agent\\prime-agent.exe" %*\r\n')
        win_sh = self.file("custom-pa/bin/prime-agent", '#!/bin/sh\nexec "$(dirname "$0")/../share/prime-agent/prime-agent.exe" "$@"\n')
        self.file("custom-pa/share/prime-agent/prime-agent.exe", PE)
        win_old = self.home / "custom-pa/share/prime-agent.old"
        win_old.mkdir(parents=True)
        with patch("agents_status.core.sys.platform", "win32"), \
                patch("agents_status.core._which", side_effect=lambda name, path=None: name):
            command, reason = update_command(self.status("prime-agent", win_cmd), home=self.home)
            self.assertEqual(reason, "")
            self.assertIn(f"$env:PRIME_AGENT_RUST_PREFIX = '{prefix}'", command.display)
            self.assertIn("irm https://app.primeintellect.ai/prime-agent/install.ps1", command.display)
            plan, reason = uninstall_plan(self.status("prime-agent", win_cmd), home=self.home)
            self.assertEqual(reason, "")
            self.assertEqual(plan.prepare.argv, (str(win_cmd), "shutdown", "--force"))
            self.assertEqual(plan.paths, (
                win_cmd, win_sh, prefix / "share/prime-agent", win_old,
            ))

    @unittest.skipIf(sys.platform == "win32", "POSIX 심볼릭 링크 검증")
    def test_jcode_unix_uninstall_removes_launcher_and_builds(self):
        # Linux x86_64 릴리스는 버전 디렉터리에 래퍼 스크립트와 실제 바이너리를 함께 둠.
        target = self.file(".jcode/builds/versions/v1.4.0/jcode", "#!/bin/sh\nexec jcode-linux-x86_64.bin \"$@\"\n")
        stable = self.symlink(".jcode/builds/stable/jcode", target)
        launcher = self.symlink(".local/bin/jcode", stable)
        self.file(".jcode/config.toml", '[provider]\ndefault_provider = "claude"\n')
        plan, reason = uninstall_plan(self.status("jcode", launcher), home=self.home)
        self.assertEqual(reason, "")
        self.assertEqual(plan.prepare.argv, (str(launcher), "server", "stop", "--force"))
        self.assertEqual(plan.paths, (launcher, self.home / ".jcode/builds"))
        # Termux 래퍼 스크립트도 builds 경로 참조 시 공식 설치로 판별함.
        launcher.unlink()
        wrapper = self.file(".local/bin/jcode", f"#!/bin/sh\nexec '{self.home / '.jcode/builds/stable/jcode'}' \"$@\"\n")
        plan, reason = uninstall_plan(self.status("jcode", wrapper), home=self.home)
        self.assertEqual(reason, "")
        self.assertEqual(plan.paths, (wrapper, self.home / ".jcode/builds"))

    def test_jcode_windows_uninstall_layouts(self):
        with patch("agents_status.core.sys.platform", "win32"), patch("agents_status.core._which", return_value=None):
            default_exe = self.file("AppData/Local/jcode/bin/jcode.exe", PE)
            builds = self.home / "AppData/Local/jcode/builds"
            builds.mkdir(parents=True)
            plan, reason = uninstall_plan(self.status("jcode", default_exe), home=self.home)
            self.assertEqual(reason, "")
            self.assertEqual(plan.prepare.argv, (str(default_exe), "server", "stop", "--force"))
            self.assertEqual(plan.paths, (self.home / "AppData/Local/jcode/bin", builds))
            with patch.dict(os.environ, {"JCODE_INSTALL_DIR": str(self.home / "tools")}):
                custom_exe = self.file("tools/jcode.exe", PE)
                backup = self.file("tools/.jcode-launcher-old-123.exe", PE)
                plan, reason = uninstall_plan(self.status("jcode", custom_exe), home=self.home)
                self.assertEqual(reason, "")
                self.assertEqual(plan.paths, (custom_exe, backup, builds))

    def test_latest_sources_versions_and_release_pages(self):
        for key, repo, output, expected in (
            ("ante", "AntigmaLabs/ante", "ante 0.4.2", "0.4.2"),
            ("prime-agent", "PrimeIntellect-ai/prime-agent", "0.10.7", "0.10.7"),
            ("jcode", "1jehuang/jcode", "jcode v1.4.0 (abc1234)", "1.4.0"),
        ):
            with self.subTest(key=key):
                status = self.status(key, Path(key), output)
                self.assertEqual(release_source(status, home=self.home), ReleaseSource("github", repo, prefix="v"))
                self.assertEqual(parse_version(key, output), expected)
                self.assertEqual(RELEASE_PAGES[key], f"https://github.com/{repo}/releases")


if __name__ == "__main__":
    unittest.main()
