import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from rich.cells import cell_len
from textual.widgets import Button, Checkbox, DataTable

import tests  # noqa: F401  -s tests 실행에서도 공통 테스트 환경(오프라인, 한국어) 적용
from agentup.app import AgentUpApp
from agentup.core import AGENTS, AgentStatus, StatusKind, UninstallPlan, version_failed
from agentup.i18n import language, load_language, set_language, tr
from agentup.settings import settings_path


class SettingsIsolation:
    """사용자 설정 디렉터리를 임시 디렉터리로 바꾸고 테스트 후 한국어 고정 상태로 복구함."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.enterContext(patch("agentup.settings._config_base", return_value=self.base))
        self.addCleanup(set_language, "ko", persist=False)


class LanguageSettingTests(SettingsIsolation, unittest.TestCase):
    def test_english_is_default_without_settings(self):
        self.assertEqual(load_language(), "en")
        self.assertEqual(tr("Installed", "설치됨"), "Installed")
        self.assertEqual(StatusKind.INSTALLED.label, "Installed")
        self.assertEqual(StatusKind.CONFIG_ONLY.label, "Config only")
        self.assertEqual(StatusKind.MISSING.label, "Not installed")
        self.assertEqual(version_failed(), "Lookup failed")
        self.assertEqual(UninstallPlan().display, "No installed program")

    def test_korean_choice_is_saved_and_restored(self):
        set_language("ko")
        self.assertEqual(json.loads(settings_path().read_text(encoding="utf-8")), {"language": "ko"})
        set_language("en", persist=False)
        self.assertEqual(load_language(), "ko")
        self.assertEqual(StatusKind.INSTALLED.label, "설치됨")
        self.assertEqual(version_failed(), "조회 실패")

    def test_saving_keeps_other_settings(self):
        settings_path().parent.mkdir(parents=True)
        settings_path().write_text('{"other": 1}', encoding="utf-8")
        set_language("ko")
        self.assertEqual(json.loads(settings_path().read_text(encoding="utf-8")), {"other": 1, "language": "ko"})

    def test_invalid_or_unreadable_settings_fall_back_to_english(self):
        settings_path().parent.mkdir(parents=True)
        for content in ("{broken", '["ko"]', '{"language": "fr"}', '{"language": 1}'):
            with self.subTest(content=content):
                settings_path().write_text(content, encoding="utf-8")
                set_language("ko", persist=False)
                self.assertEqual(load_language(), "en")

    def test_unsupported_language_is_rejected(self):
        set_language("en", persist=False)
        with self.assertRaises(ValueError):
            set_language("fr")
        self.assertEqual(language(), "en")
        self.assertFalse(settings_path().exists())


def statuses() -> list[AgentStatus]:
    return [
        AgentStatus(AGENTS[0], StatusKind.INSTALLED, Path("claude"), "1.0.0", "anthropic"),
        AgentStatus(AGENTS[1], StatusKind.CONFIG_ONLY, None, "-", "openai"),
        AgentStatus(AGENTS[2], StatusKind.MISSING, None, "-", "-"),
    ]


class EnglishAppTests(SettingsIsolation, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        set_language("en", persist=False)

    def footer_descriptions(self, app) -> set[str]:
        return {key.description for key in app.query("FooterKey")}

    async def test_english_mode_is_default_screen(self):
        with patch("agentup.app.scan_agents", AsyncMock(return_value=statuses())):
            app = AgentUpApp()
            async with app.run_test(size=(160, 40)) as pilot:
                await app.workers.wait_for_complete()
                await pilot.pause()
                table = app.query_one(DataTable)
                self.assertEqual(app.title, "AI Coding Agent Status and Install Manager")
                self.assertEqual([str(column.label) for column in table.ordered_columns],
                                 ["Status", "Agent", "Version", "Latest", "Provider", "Executable"])
                self.assertEqual(table.get_row("claude")[0], "[green]Installed[/green]")
                self.assertEqual(table.get_row("codex")[0], "[yellow]Config only[/yellow]")
                self.assertEqual(str(app.query_one("#update", Button).label), "Update")
                self.assertEqual(str(app.query_one("#language", Button).label), "한국어")
                self.assertEqual(str(app.query_one("#overwrite-instructions", Checkbox).label),
                                 "Overwrite edits with the bundled instructions when syncing")
                self.assertIn("Total 3", str(app.query_one("#summary").render()))
                self.assertTrue({"Refresh", "Update", "한국어", "Quit"} <= self.footer_descriptions(app))

    async def test_switching_language_updates_screen_saves_choice_and_rescans(self):
        scan = AsyncMock(return_value=statuses())
        with patch("agentup.app.scan_agents", scan):
            app = AgentUpApp()
            async with app.run_test(size=(160, 40)) as pilot:
                await app.workers.wait_for_complete()
                table = app.query_one(DataTable)
                table.move_cursor(row=table.get_row_index("codex"))
                await pilot.click("#language")
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertEqual(language(), "ko")
                self.assertEqual(json.loads(settings_path().read_text(encoding="utf-8")), {"language": "ko"})
                self.assertEqual(scan.await_count, 2)
                self.assertEqual(app.title, "AI 코딩 에이전트 상태 조회 및 설치 관리")
                self.assertEqual([str(column.label) for column in table.ordered_columns],
                                 ["상태", "에이전트", "버전", "최신", "프로바이더", "실행 파일"])
                self.assertEqual(table.get_row("claude")[0], "[green]설치됨[/green]")
                self.assertEqual(str(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value), "codex")
                self.assertEqual(str(app.query_one("#update", Button).label), "설치")
                self.assertEqual(str(app.query_one("#refresh", Button).label), "새로고침")
                self.assertEqual(str(app.query_one("#language", Button).label), "English")
                self.assertTrue({"새로고침", "업데이트", "English", "종료"} <= self.footer_descriptions(app))
                await pilot.press("l")
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertEqual(language(), "en")
                self.assertEqual(json.loads(settings_path().read_text(encoding="utf-8")), {"language": "en"})
                self.assertEqual(str(app.query_one("#refresh", Button).label), "Refresh")
                self.assertTrue({"Refresh", "한국어"} <= self.footer_descriptions(app))

    async def test_app_default_bindings_remain_after_switch(self):
        with patch("agentup.app.scan_agents", AsyncMock(return_value=[])):
            app = AgentUpApp()
            async with app.run_test(size=(160, 40)) as pilot:
                await app.workers.wait_for_complete()
                before = set(app._bindings.key_to_bindings)
                app.action_toggle_language()
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertEqual(set(app._bindings.key_to_bindings), before)
                self.assertIn("ctrl+q", before)

    async def test_button_widths_follow_label_after_switch(self):
        with patch("agentup.app.scan_agents", AsyncMock(return_value=statuses())):
            app = AgentUpApp()
            async with app.run_test(size=(160, 40)) as pilot:
                await app.workers.wait_for_complete()
                await pilot.pause()
                for expected in ("ko", "en"):
                    app.action_toggle_language()
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                    self.assertEqual(language(), expected)
                    for button in app.query(Button):
                        if button.id == "update":
                            continue
                        self.assertEqual(button.size.width, cell_len(str(button.label)) + 2,
                                         f"{button.id}: {button.label}")

    async def test_switch_is_ignored_while_busy(self):
        with patch("agentup.app.scan_agents", AsyncMock(return_value=statuses())):
            app = AgentUpApp()
            async with app.run_test(size=(160, 40)) as pilot:
                await app.workers.wait_for_complete()
                app.busy = True
                app._set_buttons(True)
                self.assertTrue(app.query_one("#language", Button).disabled)
                app.action_toggle_language()
                await pilot.pause()
                self.assertEqual(language(), "en")
                self.assertFalse(settings_path().exists())

    async def test_save_failure_still_switches_for_this_session(self):
        with patch("agentup.app.scan_agents", AsyncMock(return_value=statuses())), \
                patch("agentup.i18n.save_setting", side_effect=PermissionError("denied")):
            app = AgentUpApp()
            async with app.run_test(size=(160, 40)) as pilot:
                await app.workers.wait_for_complete()
                with patch.object(app, "notify") as notify:
                    app.action_toggle_language()
                await app.workers.wait_for_complete()
                await pilot.pause()
                self.assertEqual(language(), "ko")
                self.assertEqual(str(app.query_one("#refresh", Button).label), "새로고침")
                self.assertIn("denied", notify.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
