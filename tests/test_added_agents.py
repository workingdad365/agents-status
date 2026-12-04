import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from textual.widgets import RichLog

from agents_status.app import AgentsStatusApp, ConfirmDelete
from agents_status.core import (
    AGENTS, AgentStatus, CommandResult, StatusKind, UninstallPlan, _version, config_paths, install_command, scan_agent,
    uninstall_plan, update_command,
)
from agents_status.instructions import sync_instructions
from agents_status.latest import ReleaseSource, fetch_latest, parse_version, release_source


SPECS = {spec.key: spec for spec in AGENTS}
ELF = b"\x7fELF\x02"
PE = b"MZ\x90\x00"


class AddedAgentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.process_environment = os.environ.copy()
        environment = patch.dict(os.environ, {
            "HOME": str(self.home),
            "APPDATA": str(self.home / "AppData/Roaming"),
            "LOCALAPPDATA": str(self.home / "AppData/Local"),
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        # 기본 경로 기대값을 CI의 모든 OS에서 같게 하고, Windows 동작은 개별 테스트에서 다시 지정함.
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

    def test_droid_provider(self):
        self.assertEqual(self.probe("droid"), "factory")
        custom = [{"id": "custom:other", "provider": "anthropic"}, {"id": "custom:mine", "provider": "openai"}]
        for settings, expected in (
            ({"sessionDefaultSettings": {"model": "custom:mine"}, "model": "custom:other", "customModels": custom}, "openai"),
            ({"model": "custom:other", "customModels": custom}, "anthropic"),
            ({"model": "custom:missing", "customModels": custom}, "custom"),
            ({"sessionDefaultSettings": {"model": "claude-opus-5-5"}}, "factory"),
            ({"model": "auto"}, "factory"),
            ([], "unknown"),
        ):
            with self.subTest(settings=settings):
                self.file(".factory/settings.json", json.dumps(settings))
                self.assertEqual(self.probe("droid"), expected)
        self.file(".factory/settings.json", "{invalid")
        self.assertEqual(self.probe("droid"), "unknown")

    def test_goose_provider_and_directories(self):
        self.assertEqual(self.probe("goose"), "unknown")
        self.file(".config/goose/config.yaml", "GOOSE_PROVIDER: openai\nGOOSE_MODEL: gpt-5\n")
        self.assertEqual(self.probe("goose"), "openai")
        self.file(".config/goose/config.yaml", (
            "GOOSE_PROVIDER: openai\nactive_provider: 'anthropic'  # 선택한 제공자\n"
            "providers:\n  anthropic:\n    active_provider: wrong\n"
        ))
        self.assertEqual(self.probe("goose"), "anthropic")
        self.assertEqual(self.probe("goose", {"GOOSE_PROVIDER": "ollama"}), "ollama")
        self.file("xdg/goose/config.yaml", "active_provider: google\n")
        self.assertEqual(self.probe("goose", {"XDG_CONFIG_HOME": str(self.home / "xdg")}), "google")
        self.assertEqual(self.probe("goose", {"XDG_CONFIG_HOME": "relative"}), "anthropic")
        self.file("root/config/config.yaml", "active_provider: groq\n")
        self.assertEqual(self.probe("goose", {"GOOSE_PATH_ROOT": str(self.home / "root")}), "groq")
        self.assertEqual(config_paths(SPECS["goose"], home=self.home), (
            self.home / ".config/goose", self.home / ".local/share/goose", self.home / ".local/state/goose",
        ))
        with patch("agents_status.core.sys.platform", "win32"):
            self.file("AppData/Roaming/Block/goose/config/config.yaml", "active_provider: azure_openai\n")
            self.assertEqual(SPECS["goose"].provider_probe(self.home, os.environ), "azure_openai")
            self.assertEqual(config_paths(SPECS["goose"], home=self.home), (
                self.home / "AppData/Roaming/Block/goose/config", self.home / "AppData/Roaming/Block/goose",
                self.home / "AppData/Local/Block/goose",
            ))

    def test_vibe_provider(self):
        self.assertEqual(self.probe("vibe"), "mistral")
        self.file(".vibe/config.toml", (
            'active_model = "local"\n'
            '[[models]]\nname = "devstral"\nprovider = "llamacpp"\nalias = "local"\n'
            '[[models]]\nname = "gpt"\nprovider = "openai"\n'
            '[[providers]]\nname = "llamacpp"\napi_base = "http://127.0.0.1:8080/v1"\n'
        ))
        self.assertEqual(self.probe("vibe"), "llamacpp")
        self.assertEqual(self.probe("vibe", {"VIBE_ACTIVE_MODEL": "gpt"}), "openai")
        self.assertEqual(self.probe("vibe", {"VIBE_ACTIVE_MODEL": "mistral-medium-3-5"}), "mistral")
        self.file("custom-vibe/config.toml", 'active_model = "fast"\n[models.fast]\nname = "x"\nprovider = "groq"\n')
        self.assertEqual(self.probe("vibe", {"VIBE_HOME": str(self.home / "custom-vibe")}), "groq")
        self.file(".vibe/config.toml", "active_model = [\n")
        self.assertEqual(self.probe("vibe"), "unknown")

    def test_codebuddy_provider(self):
        self.assertEqual(self.probe("codebuddy"), "codebuddy")
        self.file(".codebuddy/settings.json", json.dumps({"model": "gpt-5", "env": {"CODEBUDDY_INTERNET_ENVIRONMENT": "internal"}}))
        self.assertEqual(self.probe("codebuddy"), "codebuddy (internal)")
        self.assertEqual(self.probe("codebuddy", {"CODEBUDDY_INTERNET_ENVIRONMENT": "ioa"}), "codebuddy (ioa)")
        self.file(".codebuddy/models.json", json.dumps({"models": [
            {"id": "other", "vendor": "wrong"}, {"id": "my-model", "vendor": "OpenRouter", "url": "https://openrouter.ai/api/v1"},
        ]}))
        self.assertEqual(self.probe("codebuddy", {"CODEBUDDY_MODEL": "my-model"}), "OpenRouter")
        root = self.home / "custom-codebuddy"
        self.file("custom-codebuddy/settings.json", "{broken")
        self.assertEqual(self.probe("codebuddy", {"CODEBUDDY_CONFIG_DIR": str(root)}), "unknown")
        self.assertEqual(self.probe("codebuddy", {"CODEBUDDY_CONFIG_DIR": str(self.home / "missing")}), "codebuddy")

    def test_mimo_provider_and_directories(self):
        self.assertEqual(self.probe("mimo"), "unknown")
        self.file(".local/state/mimocode/model.json", json.dumps({"recent": [{"providerID": "xiaomi", "modelID": "mimo-v2.6-pro"}]}))
        self.assertEqual(self.probe("mimo"), "xiaomi (최근 사용)")
        self.file(".config/mimocode/config.json", json.dumps({"model": "openai/gpt-5"}))
        self.assertEqual(self.probe("mimo"), "openai")
        self.file(".config/mimocode/mimocode.jsonc", '{\n  // 우선 적용\n  "model": "xiaomi-token-plan-sgp/mimo-v2.6-pro"\n}')
        self.assertEqual(self.probe("mimo"), "xiaomi-token-plan-sgp")
        self.file("mimo-home/config/mimocode.json", json.dumps({"model": "anthropic/claude"}))
        env = {"MIMOCODE_HOME": str(self.home / "mimo-home")}
        self.assertEqual(self.probe("mimo", env), "anthropic")
        with patch.dict(os.environ, env):
            self.assertEqual(config_paths(SPECS["mimo"], home=self.home), tuple(
                self.home / "mimo-home" / name for name in ("config", "data", "state", "cache")
            ))
        self.assertEqual(config_paths(SPECS["mimo"], home=self.home), (
            self.home / ".config/mimocode", self.home / ".local/share/mimocode",
            self.home / ".local/state/mimocode", self.home / ".cache/mimocode",
        ))

    def test_kiro_and_codebuddy_data_directories(self):
        self.assertEqual(self.probe("kiro"), "kiro")
        for platform, expected in (
            ("linux", self.home / ".local/share/kiro-cli"),
            ("darwin", self.home / "Library/Application Support/kiro-cli"),
            ("win32", self.home / "AppData/Local/kiro-cli"),
        ):
            with self.subTest(platform=platform), patch("agents_status.core.sys.platform", platform):
                self.assertEqual(config_paths(SPECS["kiro"], home=self.home), (self.home / ".kiro", expected))
        self.assertEqual(config_paths(SPECS["codebuddy"], home=self.home),
                         (self.home / ".codebuddy", self.home / ".local/share/codebuddy"))
        with patch("agents_status.core.sys.platform", "win32"):
            self.assertEqual(config_paths(SPECS["codebuddy"], home=self.home),
                             (self.home / ".codebuddy", self.home / "AppData/Local/codebuddy/Data"))

    def test_instruction_destinations_and_home_overrides(self):
        source = self.file("global.md", "# Instructions\n")
        expected = {
            "droid": ".factory/AGENTS.md", "kiro": ".kiro/steering/AGENTS.md", "goose": ".config/goose/.goosehints",
            "vibe": ".vibe/AGENTS.md", "codebuddy": ".codebuddy/CODEBUDDY.md", "mimo": ".config/mimocode/AGENTS.md",
        }
        for key, relative in expected.items():
            (self.home / relative).parent.mkdir(parents=True, exist_ok=True)
        results = sync_instructions(source, tuple(SPECS[key] for key in expected), home=self.home, env={})
        self.assertEqual([result.outcome for result in results], ["copy"] * len(expected))
        for key, relative in expected.items():
            self.assertEqual((self.home / relative).read_bytes(), source.read_bytes())
        for key, variable in (("kiro", "KIRO_HOME"), ("vibe", "VIBE_HOME"), ("codebuddy", "CODEBUDDY_CONFIG_DIR")):
            with self.subTest(key=key):
                root = self.home / f"custom-{key}"
                root.mkdir()
                env = {variable: str(root), "PATH": ""}
                self.assertEqual(scan_agent(SPECS[key], home=self.home, env=env).status, StatusKind.CONFIG_ONLY)
                result = sync_instructions(source, (SPECS[key],), home=self.home, env=env)[0]
                self.assertEqual(result.destination.parent.parent if key == "kiro" else result.destination.parent, root)

    def test_install_commands(self):
        cases = {
            "droid": ("curl -fsSL https://app.factory.ai/cli | sh", "irm https://app.factory.ai/cli/windows"),
            "kiro": ("curl -fsSL https://cli.kiro.dev/install | bash", "irm https://cli.kiro.dev/install.ps1"),
            "goose": ("download_cli.sh | CONFIGURE=false bash", "$env:CONFIGURE = 'false'; & ([scriptblock]::Create((irm https://raw.githubusercontent.com/aaif-goose/goose/main/download_cli.ps1)))"),
            "mimo": ("curl -fsSL https://mimo.xiaomi.com/install | bash", "irm https://mimo.xiaomi.com/install.ps1"),
            "vibe": ("curl -LsSf https://mistral.ai/vibe/install.sh | bash", "uv tool install --python 3.14 mistral-vibe"),
        }
        with patch("agents_status.core._which", side_effect=lambda name, path=None: name):
            for key, (unix, windows) in cases.items():
                status = self.status(key, None)
                for platform, expected in (("linux", unix), ("win32", windows)):
                    with self.subTest(key=key, platform=platform), patch("agents_status.core.sys.platform", platform):
                        command, reason = install_command(status)
                        self.assertEqual(reason, "")
                        self.assertIn(expected, command.display)
            command, _ = install_command(self.status("codebuddy", None))
            self.assertEqual(command.argv, ("npm", "install", "--global", "@tencent-ai/codebuddy-code@latest"))
        with patch("agents_status.core._which", return_value=None), patch("agents_status.core.sys.platform", "win32"):
            command, reason = install_command(self.status("vibe", None))
            self.assertIsNone(command)
            self.assertIn("uv", reason)

    def test_self_update_commands(self):
        for key, args in (("droid", ("update",)), ("kiro", ("update",)), ("goose", ("update",)),
                          ("codebuddy", ("update",)), ("mimo", ("upgrade",))):
            with self.subTest(key=key):
                executable = self.file(f"opt/{key}")
                command, reason = update_command(self.status(key, executable), home=self.home)
                self.assertEqual((command.argv, reason), ((str(executable), *args), ""))

    @unittest.skipIf(sys.platform == "win32", "POSIX npm 전역 설치 구조 검증")
    def test_npm_update_and_uninstall_use_package_manager(self):
        for key, package in (("droid", "droid"), ("droid", "@factory/cli"), ("codebuddy", "@tencent-ai/codebuddy-code"),
                             ("mimo", "@mimo-ai/cli")):
            with self.subTest(package=package), tempfile.TemporaryDirectory() as directory:
                prefix = Path(directory).resolve()
                self.file(str(prefix / "bin/npm"), "#!/bin/sh\n")
                module = prefix / "lib/node_modules" / package
                self.file(str(module / "package.json"), json.dumps({"name": package}))
                target = self.file(str(module / "bin/entry"), "#!/usr/bin/env node\n")
                executable = prefix / "bin" / SPECS[key].binaries[0]
                executable.symlink_to(target)
                command, reason = update_command(self.status(key, executable), home=self.home)
                options = (f"--allow-scripts={package}", "--ignore-scripts=false") if key != "codebuddy" else ()
                self.assertEqual(command.argv, (str(prefix / "bin/npm"), "install", "--global", "--prefix", str(prefix),
                                                *options, f"{package}@latest"))
                plan, reason = uninstall_plan(self.status(key, executable), home=self.home)
                self.assertEqual(plan.command.argv[1:], ("uninstall", "--global", "--prefix", str(prefix), package))

    @unittest.skipIf(sys.platform == "win32", "POSIX Homebrew 구조 검증")
    def test_homebrew_installs_use_brew(self):
        brew = self.file("brew/bin/brew", "#!/bin/sh\n")
        for key, directory, package, flag in (
            ("goose", "Cellar", "block-goose-cli", "--formula"),
            ("kiro", "Caskroom", "kiro-cli", "--cask"),
            ("vibe", "Cellar", "mistral-vibe", "--formula"),
        ):
            with self.subTest(key=key):
                target = self.file(f"brew/{directory}/{package}/1.0.0/bin/{SPECS[key].binaries[0]}")
                executable = self.symlink(f"brew/bin/{SPECS[key].binaries[0]}", target)
                command, reason = update_command(self.status(key, executable), home=self.home)
                self.assertEqual(command.argv, (str(brew), "upgrade", flag, package))
                plan, _ = uninstall_plan(self.status(key, executable), home=self.home)
                self.assertEqual(plan.command.argv, (str(brew), "uninstall", flag, package))

    def test_kiro_user_install_reinstalls_with_force(self):
        executable = self.file(".local/bin/kiro-cli")
        with patch("agents_status.core.sys.platform", "linux"), \
                patch("agents_status.core._which", side_effect=lambda name, path=None: name):
            command, reason = update_command(self.status("kiro", executable), home=self.home)
            self.assertEqual(command.argv[-1], "curl -fsSL https://cli.kiro.dev/install | bash -s -- --force")
            plan, reason = uninstall_plan(self.status("kiro", executable), home=self.home)
            self.assertEqual(plan.paths, (executable,))
        with patch("agents_status.core.sys.platform", "win32"), patch("agents_status.core._which", return_value=None):
            executable = self.file("AppData/Local/Kiro-Cli/kiro-cli.exe", PE)
            command, reason = update_command(self.status("kiro", executable), home=self.home)
            self.assertEqual(command.argv, (str(executable), "update"))
            plan, reason = uninstall_plan(self.status("kiro", executable), home=self.home)
            self.assertIsNone(plan)
            self.assertIn("앱 목록", reason)
            self.assertIn("다시 선택해 삭제(Y)", reason)
            # MSI 설치 폴더와 데이터 디렉터리가 대소문자만 다른 같은 폴더이므로, MSI 삭제 후에만 설정을 지우도록 안내함.
            self.assertEqual(config_paths(SPECS["kiro"], home=self.home)[1].parent, executable.parent.parent)
            self.assertEqual(config_paths(SPECS["kiro"], home=self.home)[1].name.lower(), executable.parent.name.lower())
            plan, reason = uninstall_plan(AgentStatus(SPECS["kiro"], StatusKind.CONFIG_ONLY, None, "-", "-"), home=self.home)
            self.assertEqual((plan, reason), (UninstallPlan(), ""))

    @unittest.skipIf(sys.platform == "win32", "POSIX 심볼릭 링크 검증")
    def test_vibe_uv_tool_update_and_uninstall(self):
        tool = self.home / ".local/share/uv/tools/mistral-vibe"
        self.file(".local/share/uv/tools/mistral-vibe/uv-receipt.toml", "[tool]\n")
        target = self.file(".local/share/uv/tools/mistral-vibe/bin/vibe", "#!/usr/bin/env python\n")
        executable = self.symlink(".local/bin/vibe", target)
        uv = self.file(".local/bin/uv")
        with patch("agents_status.core._which", return_value=None):
            command, reason = update_command(self.status("vibe", executable), home=self.home)
            self.assertEqual(command.argv, (str(uv), "tool", "upgrade", "mistral-vibe"))
            plan, reason = uninstall_plan(self.status("vibe", executable), home=self.home)
            self.assertEqual(plan.command.argv, (str(uv), "tool", "uninstall", "mistral-vibe"))
            uv.unlink()
            command, reason = update_command(self.status("vibe", executable), home=self.home)
            self.assertIsNone(command)
            self.assertIn("uv가 필요", reason)
        other = self.file("opt/vibe", "#!/bin/sh\n")
        command, reason = update_command(self.status("vibe", other), home=self.home)
        self.assertIsNone(command)
        self.assertIn("uv tool/Homebrew", reason)
        self.assertTrue(tool.is_dir())

    def test_vibe_windows_copy_matches_receipt_entrypoint(self):
        executable = self.file(".local/bin/vibe.exe", PE)
        receipt = (
            "[tool]\nrequirements = [{ name = \"mistral-vibe\" }]\nentrypoints = [\n"
            f"  {{ name = \"vibe\", install-path = {json.dumps(str(executable))}, from = \"mistral-vibe\" }},\n]\n"
        )
        self.file("AppData/Roaming/uv/data/tools/mistral-vibe/uv-receipt.toml", receipt)
        with patch("agents_status.core.sys.platform", "win32"), \
                patch("agents_status.core._which", side_effect=lambda name, path=None: name):
            command, reason = update_command(self.status("vibe", executable), home=self.home)
            self.assertEqual(command.argv, ("uv", "tool", "upgrade", "mistral-vibe"))
            other = self.file("other/vibe.exe", PE)
            command, reason = update_command(self.status("vibe", other), home=self.home)
            self.assertIsNone(command)

    def test_native_uninstall_layouts(self):
        droid = self.file(".local/bin/droid")
        plan, reason = uninstall_plan(self.status("droid", droid), home=self.home)
        self.assertEqual((plan.paths, reason), ((droid,), ""))
        goose = self.file(".local/bin/goose")
        backup = self.file(".local/bin/goose.old")
        plan, reason = uninstall_plan(self.status("goose", goose), home=self.home)
        self.assertEqual(plan.paths, (goose, backup))
        plan, reason = uninstall_plan(self.status("goose", self.file("opt/goose")), home=self.home)
        self.assertIsNone(plan)
        mimo = self.file(".mimocode/bin/mimo")
        plan, reason = uninstall_plan(self.status("mimo", mimo), home=self.home)
        self.assertEqual(plan.paths, (self.home / ".mimocode/bin",))
        with patch("agents_status.core.sys.platform", "win32"), patch("agents_status.core._which", return_value=None):
            droid = self.file("bin/droid.exe", PE)
            plan, reason = uninstall_plan(self.status("droid", droid), home=self.home)
            self.assertEqual(plan.paths, (droid,))
            codebuddy = self.file("AppData/Local/codebuddy/bin/codebuddy.exe", PE)
            self.file("AppData/Local/codebuddy/Data/versions/2.188.1/codebuddy.exe", PE)
            plan, reason = uninstall_plan(self.status("codebuddy", codebuddy), home=self.home)
            self.assertEqual(plan.paths, (codebuddy.parent, self.home / "AppData/Local/codebuddy/Data/versions"))
            with patch.dict(os.environ, {"MIMOCODE_INSTALL_DIR": str(self.home / "tools")}):
                mimo = self.file("tools/mimo.exe", PE)
                plan, reason = uninstall_plan(self.status("mimo", mimo), home=self.home)
                self.assertEqual(plan.paths, (mimo,))

    def test_goose_windows_notes_preserved_runtime_dlls(self):
        with patch("agents_status.core.sys.platform", "win32"), patch("agents_status.core._which", return_value=None):
            goose = self.file(".local/bin/goose.exe", PE)
            plan, reason = uninstall_plan(self.status("goose", goose), home=self.home)
            self.assertEqual((plan.paths, plan.notes, reason), ((goose,), (), ""))
            for name in ("libgcc_s_seh-1.dll", "libwinpthread-1.dll", "other.dll"):
                self.file(f".local/bin/{name}", PE)
            plan, reason = uninstall_plan(self.status("goose", goose), home=self.home)
            self.assertEqual(plan.paths, (goose,))
            self.assertEqual(len(plan.notes), 1)
            self.assertIn("libgcc_s_seh-1.dll, libwinpthread-1.dll)", plan.notes[0])
            self.assertNotIn("other.dll", plan.notes[0])
            self.assertIn(str(goose.parent), plan.notes[0])
        with patch("agents_status.core.sys.platform", "linux"):
            goose = self.file(".local/bin/goose")
            plan, reason = uninstall_plan(self.status("goose", goose), home=self.home)
            self.assertEqual(plan.notes, ())

    @unittest.skipIf(sys.platform == "win32", "POSIX 심볼릭 링크 검증")
    def test_codebuddy_unix_native_link_and_copy(self):
        target = self.file(".local/share/codebuddy/versions/2.188.1/codebuddy")
        link = self.symlink(".local/bin/codebuddy", target)
        versions = self.home / ".local/share/codebuddy/versions"
        plan, reason = uninstall_plan(self.status("codebuddy", link), home=self.home)
        self.assertEqual(plan.paths, (link, versions))
        link.unlink()
        copy = self.file(".local/bin/codebuddy")
        plan, reason = uninstall_plan(self.status("codebuddy", copy), home=self.home)
        self.assertEqual(plan.paths, (copy, versions))

    @unittest.skipIf(sys.platform == "win32", "POSIX 실행 권한 검증")
    def test_scan_finds_official_install_outside_path(self):
        for key, relative, env in (
            ("droid", ".local/bin/droid", {}), ("kiro", ".local/bin/kiro-cli", {}),
            ("goose", "tools/goose", {"GOOSE_BIN_DIR": str(self.home / "tools")}),
            ("vibe", "uv-bin/vibe", {"UV_TOOL_BIN_DIR": str(self.home / "uv-bin")}),
            ("codebuddy", ".local/bin/codebuddy", {}), ("mimo", ".mimocode/bin/mimo", {}),
        ):
            with self.subTest(key=key):
                executable = self.file(relative)
                with patch("agents_status.core._version", return_value="1.0.0"):
                    status = scan_agent(SPECS[key], home=self.home, env={**env, "PATH": ""})
                self.assertEqual((status.status, status.executable), (StatusKind.INSTALLED, executable))
                executable.unlink()

    def test_mimo_version_runs_with_private_temp_directory(self):
        # Bun 실행 파일이 임시 디렉터리에 남기는 라이브러리를 흉내 내고, 조회 후 디렉터리째 삭제되는지 확인함.
        record = self.home / "temp-path.txt"
        script = (
            "import os, sys; d = os.environ.get('BUN_TMPDIR', 'none'); "
            "d != 'none' and os.environ['TMPDIR'] == d and open(os.path.join(d, '.abc-00000000.so'), 'wb').write(b'x'); "
            "open(sys.argv[1], 'w', encoding='utf-8').write(d); print('0.1.18')"
        )
        with patch.dict(os.environ, self.process_environment):
            self.assertEqual(_version(Path(sys.executable), ("-c", script, str(record)), private_temp=True), "0.1.18")
            directory = Path(record.read_text(encoding="utf-8"))
            self.assertTrue(directory.name.startswith("agents-status-"))
            self.assertFalse(directory.exists())
            self.assertEqual(_version(Path(sys.executable), ("-c", script, str(record))), "0.1.18")
            self.assertEqual(record.read_text(encoding="utf-8"), self.process_environment.get("BUN_TMPDIR", "none"))

    @unittest.skipIf(sys.platform == "win32", "POSIX 실행 권한 검증")
    def test_only_mimo_version_uses_private_temp_directory(self):
        for key in ("mimo", "droid"):
            with self.subTest(key=key), patch("agents_status.core._version", return_value="1.0.0") as probe:
                executable = self.file(f"bin/{SPECS[key].binaries[0]}")
                scan_agent(SPECS[key], home=self.home, env={"PATH": str(executable.parent)})
                self.assertEqual(probe.call_args.kwargs, {"private_temp": True} if key == "mimo" else {})

    def test_latest_sources_and_versions(self):
        for key, source, output, version in (
            ("droid", ReleaseSource("npm", "droid"), "1.26.0", "1.26.0"),
            ("kiro", ReleaseSource("kiro", "stable"), "kiro-cli 3.8.1", "3.8.1"),
            ("goose", ReleaseSource("github", "aaif-goose/goose", prefix="v"), "1.61.1", "1.61.1"),
            ("vibe", ReleaseSource("pypi", "mistral-vibe"), "vibe 3.2.0", "3.2.0"),
            ("codebuddy", ReleaseSource("npm", "@tencent-ai/codebuddy-code"), "2.188.1", "2.188.1"),
            ("mimo", ReleaseSource("npm", "@mimo-ai/cli"), "0.1.18", "0.1.18"),
        ):
            with self.subTest(key=key):
                status = self.status(key, Path(key), output)
                self.assertEqual(release_source(status, home=self.home), source)
                self.assertEqual(parse_version(key, output), version)
        for source, payload, expected, url in (
            (ReleaseSource("kiro", "stable"), {"version": "3.8.1", "packages": []}, "3.8.1",
             "https://prod.download.cli.kiro.dev/stable/latest/manifest.json"),
            (ReleaseSource("pypi", "mistral-vibe"), {"info": {"version": "3.2.0"}}, "3.2.0",
             "https://pypi.org/pypi/mistral-vibe/json"),
        ):
            with self.subTest(source=source), patch("agents_status.latest._fetch_json", return_value=payload) as fetch:
                self.assertEqual(fetch_latest(source), expected)
                fetch.assert_called_once_with(url)


class DeleteGuidanceAppTests(unittest.IsolatedAsyncioTestCase):
    async def run_delete(self, plan, reason="", key="n"):
        status = AgentStatus(SPECS["goose"], StatusKind.INSTALLED, Path("goose.exe"), "1.61.1", "-")
        with patch("agents_status.app.scan_agents", AsyncMock(return_value=[status])), \
                patch("agents_status.app.latest_versions", return_value=({}, [])), \
                patch("agents_status.app.uninstall_plan", return_value=(plan, reason)), \
                patch("agents_status.app.run_uninstall", AsyncMock(return_value=CommandResult(0, "삭제를 완료했습니다."))) as run:
            app = AgentsStatusApp()
            async with app.run_test(size=(120, 40)) as pilot:
                # 초기 조회가 끝난 뒤 버튼을 조작하고, 종료 전 삭제 후 재조회까지 완료함.
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertFalse(app.busy)
                self.assertTrue(await pilot.click("#delete"))
                await pilot.pause()
                dialog = "\n".join(str(widget.render()) for widget in app.screen.query("Static")) \
                    if isinstance(app.screen, ConfirmDelete) else None
                if dialog is not None:
                    await pilot.press(key)
                    await pilot.pause()
                await app.workers.wait_for_complete()
                await pilot.pause()
                log = "\n".join(line.text for line in app.query_one(RichLog).lines)
        return dialog, log, run

    async def test_notes_are_shown_before_and_after_delete(self):
        note = "C:\\Users\\me\\.local\\bin에 남은 DLL을 직접 삭제해 주세요."
        dialog, log, run = await self.run_delete(UninstallPlan(paths=(Path("goose.exe"),), notes=(note,)))
        self.assertIn(f"안내: {note}", dialog)
        run.assert_awaited_once()
        self.assertLess(log.index("삭제를 완료했습니다."), log.index(f"안내: {note}"))

    async def test_plan_without_notes_logs_no_guidance(self):
        dialog, log, run = await self.run_delete(UninstallPlan(paths=(Path("goose.exe"),)))
        self.assertNotIn("안내:", dialog)
        self.assertNotIn("안내:", log)

    async def test_blocked_delete_reason_is_logged(self):
        dialog, log, run = await self.run_delete(None, "Windows 설정의 앱 목록에서 삭제한 뒤 다시 삭제(Y)해 주세요.")
        self.assertIsNone(dialog)
        run.assert_not_awaited()
        self.assertIn("Goose 삭제 안 함: Windows 설정의 앱 목록에서 삭제한 뒤 다시 삭제(Y)해 주세요.", log)


if __name__ == "__main__":
    unittest.main()
