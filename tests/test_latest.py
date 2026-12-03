import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from textual.widgets import Button, DataTable, RichLog

from agents_status import latest
from agents_status.app import AgentsStatusApp
from agents_status.core import AGENTS, AgentStatus, CommandResult, StatusKind, UpdateCommand
from agents_status.latest import (
    LatestError, ReleaseSource, compare_versions, fetch_latest, is_outdated, latest_versions,
    parse_version, release_source,
)

SPECS = {spec.key: spec for spec in AGENTS}


def installed(key: str, version: str) -> AgentStatus:
    spec = SPECS[key]
    return AgentStatus(spec, StatusKind.INSTALLED, Path(spec.binaries[0]), version, "-")


class VersionParsingTests(unittest.TestCase):
    def test_real_version_outputs(self):
        cases = {
            "claude": ("2.1.333 (Claude Code)", "2.1.333"),
            "codex": ("codex-cli 0.172.0", "0.172.0"),
            "copilot": ("GitHub Copilot CLI 1.0.117.", "1.0.117"),
            "opencode": ("opencode v2.4.3", "2.4.3"),
            "omp": ("omp/19.4.0", "19.4.0"),
            "pi-bolt": ("1.6.0 (Pi-Bolt 1.3.1, linux-x64, JIT off)", "1.3.1"),
            "crush": ("crush version v0.102.0", "0.102.0"),
            "hermes": ("Hermes Agent v0.23.4 (2026.9.24) · stable · local 8fc037444731", "0.23.4"),
            "openclaw": ("OpenClaw 2026.10.8 (dc2523e)", "2026.10.8"),
            "kimi": ("2.8.1", "2.8.1"),
        }
        for key, (text, expected) in cases.items():
            with self.subTest(key=key):
                self.assertEqual(parse_version(key, text), expected)

    def test_unparsable_versions(self):
        for text in ("조회 실패", "-", "", "1.2", "1.2.3.4", "build abc"):
            with self.subTest(text=text):
                self.assertIsNone(parse_version("claude", text))

    def test_compare_versions(self):
        self.assertLess(compare_versions("1.9.0", "1.10.0"), 0)
        self.assertGreater(compare_versions("2.0.0", "1.99.99"), 0)
        self.assertEqual(compare_versions("1.0.0", "v1.0.0"), 0)
        self.assertLess(compare_versions("1.0.0-beta.2", "1.0.0"), 0)
        self.assertLess(compare_versions("1.0.0-alpha", "1.0.0-alpha.1"), 0)
        self.assertLess(compare_versions("1.0.0-2", "1.0.0-beta"), 0)
        self.assertEqual(compare_versions("garbage", "1.0.0"), 0)

    def test_is_outdated(self):
        self.assertTrue(is_outdated(installed("kimi", "2.8.0"), "2.8.1"))
        self.assertFalse(is_outdated(installed("kimi", "2.8.1"), "2.8.1"))
        self.assertFalse(is_outdated(installed("kimi", "2.9.0"), "2.8.1"))
        self.assertIsNone(is_outdated(installed("kimi", "조회 실패"), "2.8.1"))
        self.assertIsNone(is_outdated(installed("kimi", "2.8.0"), None))
        missing = AgentStatus(SPECS["kimi"], StatusKind.MISSING, None, "-", "-")
        self.assertIsNone(is_outdated(missing, "2.8.1"))


class ReleaseSourceTests(unittest.TestCase):
    def test_every_agent_has_source(self):
        for spec in AGENTS:
            with self.subTest(key=spec.key):
                self.assertIsNotNone(release_source(installed(spec.key, "1.0.0")))

    def test_opencode_follows_installed_major(self):
        self.assertEqual(release_source(installed("opencode", "opencode v2.4.3")).name, "@opencode/cli")
        self.assertEqual(release_source(installed("opencode", "1.19.6")).name, "opencode-ai")

    def test_claude_channel(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.assertEqual(release_source(installed("claude", "2.1.0"), home=home).tag, "latest")
            (home / ".claude").mkdir()
            (home / ".claude/settings.json").write_text(json.dumps({"autoUpdatesChannel": "stable"}), encoding="utf-8")
            self.assertEqual(release_source(installed("claude", "2.1.0"), home=home).tag, "stable")

    def test_github_and_agy_sources(self):
        self.assertEqual(release_source(installed("hermes", "0.23.4")), ReleaseSource("github", "NousResearch/hermes-agent", prefix="v"))
        with patch("agents_status.latest.platform.system", return_value="Windows"), patch("agents_status.latest.platform.machine", return_value="AMD64"):
            self.assertEqual(release_source(installed("antigravity", "1.5.20")), ReleaseSource("agy", "windows_amd64"))


class FetchLatestTests(unittest.TestCase):
    def test_parses_each_source(self):
        cases = [
            (ReleaseSource("npm", "@moonshot-ai/kimi-code"), {"latest": "2.8.1", "canary": "2.9.0-canary.1"}, "2.8.1",
             "https://registry.npmjs.org/-/package/@moonshot-ai%2Fkimi-code/dist-tags"),
            (ReleaseSource("npm", "@anthropic-ai/claude-code", tag="stable"), {"stable": "2.1.330", "latest": "2.1.333"}, "2.1.330", None),
            (ReleaseSource("github", "NousResearch/hermes-agent", prefix="v"), {"tag_name": "v0.23.5"}, "0.23.5",
             "https://api.github.com/repos/NousResearch/hermes-agent/releases/latest"),
            (ReleaseSource("agy", "linux_amd64"), {"version": "1.5.20"}, "1.5.20", None),
        ]
        for source, payload, expected, url in cases:
            with self.subTest(source=source), patch("agents_status.latest._fetch_json", return_value=payload) as fetch:
                self.assertEqual(fetch_latest(source), expected)
                if url:
                    fetch.assert_called_once_with(url)

    def test_rejects_invalid_payloads(self):
        for source, payload in (
            (ReleaseSource("npm", "x"), {"next": "1.0.0"}),
            (ReleaseSource("npm", "x"), {"latest": "v1.0.0"}),
            (ReleaseSource("github", "a/b", prefix="v"), {"tag_name": "rust-v1.0.0"}),
            (ReleaseSource("agy", "linux_amd64"), ["1.0.0"]),
        ):
            with self.subTest(payload=payload), patch("agents_status.latest._fetch_json", return_value=payload):
                with self.assertRaises(LatestError):
                    fetch_latest(source)


class LatestVersionsTests(unittest.TestCase):
    def setUp(self):
        latest.clear_cache()
        self.addCleanup(latest.clear_cache)

    def test_offline_variable_skips_lookup(self):
        with patch("agents_status.latest.fetch_latest") as fetch:
            self.assertEqual(latest_versions([installed("kimi", "2.8.0")], env={"AGENTS_STATUS_OFFLINE": "1"}), ({}, []))
            fetch.assert_not_called()

    def test_lookup_caches_results_and_failures(self):
        statuses = [installed("kimi", "2.8.0"), installed("qwen", "0.29.1"),
                    AgentStatus(SPECS["codex"], StatusKind.MISSING, None, "-", "-")]

        def fetch(source):
            if source.name == "@qwen-code/qwen-code":
                raise LatestError("timeout")
            return "2.8.1"

        with patch("agents_status.latest.fetch_latest", side_effect=fetch) as mocked:
            versions, errors = latest_versions(statuses, env={})
            self.assertEqual(versions, {"kimi": "2.8.1", "qwen": None})
            self.assertEqual(errors, ["timeout"])
            self.assertEqual(mocked.call_count, 2)
            self.assertEqual(latest_versions(statuses, env={})[0], versions)
            self.assertEqual(mocked.call_count, 2)
            latest_versions(statuses, refresh=True, env={})
            self.assertEqual(mocked.call_count, 4)


class AppLatestTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_outdated_agents_are_updated(self):
        items = [
            installed("claude", "2.1.0 (Claude Code)"),
            installed("codex", "codex-cli 0.172.0"),
            installed("kimi", "조회 실패"),
            installed("copilot", "2.0.0"),
            installed("commandcode", "1.0.0"),
            installed("opencode", "1.0.0"),
        ]
        found = {"claude": "2.1.333", "codex": "0.172.0", "kimi": "2.8.1", "copilot": "1.0.0", "commandcode": None}
        calls = []

        async def run(command, **kwargs):
            calls.append(command.argv[0])
            return CommandResult(0, "ok")

        with patch("agents_status.app.scan_agents", AsyncMock(return_value=items)), \
                patch("agents_status.app.latest_versions", return_value=(found, [])), \
                patch("agents_status.app.update_command", side_effect=lambda status: (UpdateCommand((status.spec.key,), status.spec.key), "")) as plan, \
                patch("agents_status.app.run_update", side_effect=run):
            app = AgentsStatusApp()
            async with app.run_test(size=(160, 40)) as pilot:
                await pilot.pause()
                table = app.query_one(DataTable)
                self.assertEqual(table.get_row("claude")[0], "[magenta]업데이트 가능[/magenta]")
                self.assertEqual(table.get_row("claude")[3], "2.1.333")
                self.assertEqual(table.get_row("codex")[0], "[green]설치됨[/green]")
                self.assertEqual(table.get_row("kimi")[0], "[green]설치됨[/green]")
                table.move_cursor(row=table.get_row_index("codex"))
                await pilot.pause()
                self.assertTrue(app.query_one("#update", Button).disabled)
                app.action_update()
                await pilot.pause()
                self.assertEqual(calls, [])
                await pilot.click("#update-all")
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertEqual(calls, ["claude"])
                self.assertEqual([call.args[0].spec.key for call in plan.call_args_list], ["claude"])
                text = "\n".join(line.text for line in app.query_one(RichLog).lines)
                self.assertIn("건너뜀: 최신 버전 사용 중(0.172.0)", text)
                self.assertIn("건너뜀: 최신 버전 사용 중(1.0.0)", text)
                self.assertIn("건너뜀: 업데이트 필요 여부를 확인할 수 없음", text)
                self.assertIn("1개 성공, 0개 실패, 5개 건너뜀", text)
                self.assertIn("Claude: 업데이트 후에도 최신 버전(2.1.333)보다 낮음", text)

    async def test_lookup_failure_keeps_update_available(self):
        items = [installed("kimi", "2.8.0")]
        with patch("agents_status.app.scan_agents", AsyncMock(return_value=items)), \
                patch("agents_status.app.latest_versions", return_value=({"kimi": None}, ["registry: timeout"])), \
                patch("agents_status.app.run_update") as execute:
            app = AgentsStatusApp()
            async with app.run_test() as pilot:
                await pilot.pause()
                await app.workers.wait_for_complete()
                table = app.query_one(DataTable)
                self.assertEqual(table.get_row("kimi")[3], "확인 실패")
                self.assertFalse(app.query_one("#update", Button).disabled)
                self.assertTrue(app.query_one("#update-all", Button).disabled)
                app.update_all_pressed()
                execute.assert_not_called()
                text = "\n".join(line.text for line in app.query_one(RichLog).lines)
                self.assertIn("최신 버전 확인 실패 1건: registry: timeout", text)

    async def test_no_confirmed_updates_disables_bulk_action(self):
        for version, found in [
            ("1.0.0", {"kimi": "1.0.0"}),
            ("2.0.0", {"kimi": "1.0.0"}),
            ("조회 실패", {"kimi": "2.0.0"}),
            ("1.0.0", {}),
        ]:
            with self.subTest(version=version, latest=found), \
                    patch("agents_status.app.scan_agents", AsyncMock(return_value=[installed("kimi", version)])), \
                    patch("agents_status.app.latest_versions", return_value=(found, [])), \
                    patch("agents_status.app.update_command") as plan, \
                    patch("agents_status.app.run_update") as execute:
                app = AgentsStatusApp()
                async with app.run_test() as pilot:
                    await pilot.pause()
                    await app.workers.wait_for_complete()
                    self.assertTrue(app.query_one("#update-all", Button).disabled)
                    app.update_all_pressed()
                    await app.workers.wait_for_complete()
                    plan.assert_not_called()
                    execute.assert_not_called()

    async def test_refresh_forces_new_lookup(self):
        with patch("agents_status.app.scan_agents", AsyncMock(return_value=[installed("kimi", "2.8.1")])), \
                patch("agents_status.app.latest_versions", return_value=({"kimi": "2.8.1"}, [])) as lookup:
            app = AgentsStatusApp()
            async with app.run_test() as pilot:
                await pilot.pause()
                await app.workers.wait_for_complete()
                self.assertFalse(lookup.call_args.kwargs["refresh"])
                app.action_refresh()
                await app.workers.wait_for_complete()
                self.assertTrue(lookup.call_args.kwargs["refresh"])


if __name__ == "__main__":
    unittest.main()
