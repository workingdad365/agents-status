import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from textual.widgets import Button

import tests  # noqa: F401  -s tests 실행에서도 공통 테스트 환경(오프라인, 한국어) 적용
from agentup.app import AgentUpApp
from agentup.core import AGENTS, AgentStatus, StatusKind
from agentup.defaults import apply_defaults


def statuses(kind=StatusKind.INSTALLED):
    return [AgentStatus(spec, kind, Path(spec.binaries[0]) if kind == StatusKind.INSTALLED else None, "-", "-")
            for spec in AGENTS]


class DefaultsTests(unittest.TestCase):
    def test_creation_and_idempotence(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            results = apply_defaults(statuses(), home=home, env={})
            self.assertEqual([r.outcome for r in results], ["write"] * 4)
            contents = {r.destination: r.destination.read_bytes() for r in results}
            self.assertEqual(json.loads((home / ".commandcode/config.json").read_text()), {"tasteLearning": False})
            self.assertEqual(json.loads((home / ".config/crush/crush.json").read_text())["options"]["data_directory"], str(home / ".local/share/crush/project-data"))
            self.assertEqual(
                (home / ".omp/agent/config.yml").read_text(),
                "composer:\n  predictions: false\nspelling:\n  autocomplete: off\n",
            )
            self.assertEqual(json.loads((home / ".config/opencode/cli.json").read_text()), {
                "$schema": "https://opencode.ai/v2/cli.json", "terminal": {"copy": "select"},
            })
            self.assertTrue(all(r.outcome == "skip" for r in apply_defaults(statuses(), home=home, env={})))
            self.assertEqual(contents, {p: p.read_bytes() for p in contents})

    def test_missing_agents_do_not_create_files(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            self.assertTrue(all(r.outcome == "skip" for r in apply_defaults(statuses(StatusKind.MISSING), home=home, env={})))
            self.assertEqual(list(home.iterdir()), [])

    def test_preserves_existing_values_and_merges_nested_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            paths = {
                home / ".commandcode/config.json": {"tasteLearning": True, "model": "custom"},
                home / ".config/crush/crush.json": {"options": {"debug": True}, "providers": {"custom": {}}},
                home / ".config/opencode/cli.json": {"terminal": {"copy": "manual", "title": False}},
            }
            for path, content in paths.items():
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(content))
            omp_path = home / ".omp/agent/config.yml"
            omp_path.parent.mkdir(parents=True)
            omp_path.write_text("modelRoles:\n  default: test\ncomposer:\n  predictions: true\n  other: 1\n")
            results = apply_defaults(statuses(), home=home, env={})
            self.assertEqual(results[0].outcome, "skip")
            self.assertEqual(json.loads((home / ".commandcode/config.json").read_text()), paths[home / ".commandcode/config.json"])
            crush = json.loads((home / ".config/crush/crush.json").read_text())
            self.assertTrue(crush["options"]["debug"])
            self.assertEqual(crush["providers"], {"custom": {}})
            self.assertEqual(
                omp_path.read_text(),
                "modelRoles:\n  default: test\ncomposer:\n  predictions: true\n  other: 1\nspelling:\n  autocomplete: off\n",
            )
            self.assertEqual(json.loads((home / ".config/opencode/cli.json").read_text())["terminal"], {"copy": "manual", "title": False})

    def test_invalid_file_is_preserved_and_other_agents_continue(self):
        for content in ['{invalid', '[]', 'null']:
            with self.subTest(content=content), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                path = home / ".commandcode/config.json"
                path.parent.mkdir()
                path.write_text(content)
                results = apply_defaults(statuses(), home=home, env={})
                self.assertEqual(results[0].outcome, "error")
                self.assertEqual(path.read_text(), content)
                self.assertEqual([r.outcome for r in results[1:]], ["write", "write", "write"])

    def test_environment_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            env = {"XDG_CONFIG_HOME": str(home / "config"), "XDG_DATA_HOME": str(home / "data"),
                   "CRUSH_GLOBAL_CONFIG": str(home / "crush-config")}
            apply_defaults(statuses(), home=home, env=env)
            self.assertTrue((home / "config/opencode/cli.json").is_file())
            self.assertEqual(json.loads((home / "crush-config/crush.json").read_text())["options"]["data_directory"], str(home / "data/crush/project-data"))


class DefaultsButtonTests(unittest.IsolatedAsyncioTestCase):
    async def test_button_applies_all_statuses_and_respects_busy(self):
        items = statuses()
        with patch("agentup.app.scan_agents", AsyncMock(return_value=items)), \
                patch("agentup.app.latest_versions", return_value=({}, [])), \
                patch("agentup.app.apply_defaults", return_value=[]) as apply:
            app = AgentUpApp()
            async with app.run_test(size=(120, 30)) as pilot:
                # pause는 작업 완료를 보장하지 않으므로 초기 조회를 명시적으로 기다림.
                await app.workers.wait_for_complete()
                await pilot.pause()
                button = app.query_one("#apply-defaults", Button)
                self.assertFalse(button.disabled)
                button.scroll_visible(animate=False)
                await pilot.pause()
                self.assertTrue(await pilot.click("#apply-defaults"))
                await pilot.pause()
                await app.workers.wait_for_complete()
                apply.assert_called_once_with(tuple(items))
                self.assertFalse(app.busy)
                self.assertFalse(app.query_one("#apply-defaults", Button).disabled)
                app.busy = True
                app._set_buttons(True)
                self.assertTrue(app.query_one("#apply-defaults", Button).disabled)
                app.defaults_pressed()
                apply.assert_called_once()
                app.busy = False
