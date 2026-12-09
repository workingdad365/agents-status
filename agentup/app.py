from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import webbrowser

from rich.cells import get_character_cell_size
from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult, SuspendNotSupported
from textual.binding import Binding, BindingsMap
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.geometry import Offset
from textual.message import Message
from textual.screen import ModalScreen
from textual.selection import Selection
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Button, Checkbox, DataTable, Footer, Header, Label, LoadingIndicator, RichLog, Static

from . import __version__
from .browser import RELEASE_PAGES, open_release_page
from .self_update import (
    PreparedUpdate, Release, UpdateError, acknowledge_startup, apply_update,
    check_for_update, discard_prepared_update, installation_root, prepare_update,
)
from .core import (
    AGENTS, AgentSpec, AgentStatus, StatusKind, UpdateCommand, UninstallPlan, config_paths,
    install_command, link_opencode_for_desktop, scan_agents, run_uninstall, run_update, uninstall_plan,
    update_command, version_failed,
)
from .instructions import (
    bundled_instructions_path, default_instructions_path, instructions_fingerprint,
    restore_bundled_instructions, sync_instructions, user_instructions_path,
)
from .defaults import apply_defaults
from .i18n import language, load_language, set_language, tr
from .latest import is_outdated, latest_versions
from .settings import migrate_legacy_config


def _cell_to_index(text: str, cell: int) -> int:
    """셀 위치에 해당하는 문자 인덱스를 구함. 한글 등 2칸 문자를 고려함."""
    width = 0
    for index, character in enumerate(text):
        if width >= cell:
            return index
        width += get_character_cell_size(character)
    return len(text)


class CheckmarkCheckbox(Checkbox):
    """선명한 테두리와 체크 기호로 선택 상태를 표시함."""

    BUTTON_LEFT = "["
    BUTTON_INNER = "\u2713"
    BUTTON_RIGHT = "]"

    @property
    def _button(self) -> Content:
        border_style = self.get_visual_style("toggle--label")
        return Content.assemble(
            (self.BUTTON_LEFT, border_style),
            (self.BUTTON_INNER if self.value else " ", self.get_visual_style("toggle--button")),
            (self.BUTTON_RIGHT, border_style),
        )


class AgentTable(DataTable):
    ALLOW_SELECT = False

    class OpenRelease(Message):
        def __init__(self, key: str) -> None:
            super().__init__()
            self.key = key

    async def _on_click(self, event: events.Click) -> None:
        await super()._on_click(event)
        row = event.style.meta.get("row", -1)
        column = event.style.meta.get("column", -1)
        if event.button == 1 and event.chain == 2 and 0 <= row < self.row_count and column >= 0:
            self.post_message(self.OpenRelease(str(self.ordered_rows[row].key.value)))


class SelectableRichLog(RichLog):
    """마우스 드래그로 텍스트를 선택하고 복사할 수 있는 RichLog.

    RichLog는 선택 영역의 텍스트 추출과 강조 표시를 구현하지 않으므로
    Log 위젯과 같은 방식으로 문자 오프셋 메타와 선택 스타일을 적용함.
    """

    def on_mount(self) -> None:
        self._drag_position: Offset | None = None
        self._dragging = False
        self.set_interval(0.05, self._scroll_selection)

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button == 1 and self.scrollable_content_region.contains(*event.screen_offset):
            self._drag_position = event.screen_offset
            self._dragging = False
            self.capture_mouse()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._drag_position is not None:
            self._dragging |= self._drag_position != event.screen_offset
            self._drag_position = event.screen_offset

    def on_mouse_up(self, event: events.MouseUp) -> None:
        self._drag_position = None
        self.release_mouse()

    def _scroll_selection(self) -> None:
        position = self._drag_position
        screen = self.screen
        if position is None or not self._dragging or not screen._selecting or not self.lines:
            return
        region = self.scrollable_content_region
        direction_x = -1 if position.x <= region.x else 1 if position.x >= region.right - 1 else 0
        direction_y = -1 if position.y <= region.y else 1 if position.y >= region.bottom - 1 else 0
        if not (direction_x or direction_y):
            return
        self.scroll_relative(x=direction_x, y=direction_y, animate=False, immediate=True)
        row = min(len(self.lines) - 1, int(self.scroll_y) + max(0, min(position.y - region.y, region.height - 1)))
        # 스크롤 한계에서도 오른쪽 경계 밖으로 드래그하면 마지막 문자까지 선택함.
        column = max(0, min(position.x - region.x, region.width)) + int(self.scroll_x)
        # Textual의 선택 시작점은 유지하고 스크롤된 문서 좌표로 끝점만 갱신함.
        screen._select_end = (self, position, Offset(_cell_to_index(self.lines[row].text, column), row))

    def get_selection(self, selection: Selection) -> tuple[str, str] | None:
        text = "\n".join(strip.text for strip in self.lines)
        selected = selection.extract(text)
        return "\n".join(line.rstrip() for line in selected.split("\n")), "\n"

    def selection_updated(self, selection: Selection | None) -> None:
        self._line_cache.clear()
        self.refresh()

    def _render_line(self, y: int, scroll_x: int, width: int) -> Strip:
        if y >= len(self.lines):
            return Strip.blank(width, self.rich_style)
        selection = self.text_selection
        key = (y + self._start_line, scroll_x, width, self._widest_line_width, selection)
        if key in self._line_cache:
            return self._line_cache[key]
        source = self.lines[y]
        line = source
        span = selection.get_span(y) if selection is not None else None
        if span is not None:
            start, end = span
            text = Text(no_wrap=True, end="")
            for segment in source:
                text.append(segment.text, segment.style)
            text.stylize(self.screen.get_component_rich_style("screen--selection"), start, None if end == -1 else end)
            line = Strip(text.render(self.app.console), source.cell_length)
        line = line.crop_extend(scroll_x, scroll_x + width, self.rich_style)
        line = line.apply_offsets(_cell_to_index(source.text, scroll_x), y)
        self._line_cache[key] = line
        return line


class ConfirmUpdate(ModalScreen[bool]):
    DEFAULT_CSS = """
    ConfirmUpdate { align: center middle; background: $background 70%; }
    ConfirmUpdate > Vertical { width: 64; height: auto; padding: 1 2; border: round $accent; background: $surface; }
    ConfirmUpdate Horizontal { height: auto; align-horizontal: right; margin-top: 1; }
    ConfirmUpdate Button { margin-left: 1; }
    """

    def __init__(self, name: str, command: str, operation: str | None = None) -> None:
        super().__init__()
        self.agent_name = name
        self.command = command
        self.operation = operation or tr("Update", "업데이트")

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(tr(f"{self.operation} [b]{self.agent_name}[/b]?",
                           f"[b]{self.agent_name}[/b]을(를) {self.operation}하시겠습니까?"))
            yield Static(f"[dim]$ {self.command}[/dim]")
            with Horizontal():
                yield Button(tr("Cancel", "취소"), id="cancel")
                yield Button(self.operation, id="confirm", variant="primary")

    @on(Button.Pressed, "#cancel")
    def cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#confirm")
    def confirm(self) -> None:
        self.dismiss(True)


class ConfirmAppUpdate(ModalScreen[bool]):
    DEFAULT_CSS = """
    ConfirmAppUpdate { align: center middle; background: $background 70%; }
    ConfirmAppUpdate > Vertical { width: 72; height: auto; padding: 1 2; border: round $accent; background: $surface; }
    ConfirmAppUpdate Horizontal { height: auto; align-horizontal: right; margin-top: 1; }
    ConfirmAppUpdate Button { margin-left: 1; }
    """
    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

    def __init__(self, release: Release) -> None:
        super().__init__()
        self.release = release

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(f"agentup {__version__} → {self.release.version}")
            yield Static(Text(tr(f"Release notes: {self.release.notes_url}", f"릴리스 노트: {self.release.notes_url}")))
            yield Static(tr("After the download is verified, the app quits and restarts with the new version.",
                            "다운로드와 검증을 마치면 앱을 종료하고 새 버전으로 다시 시작합니다."))
            with Horizontal():
                yield Button(tr("Later", "나중에"), id="later")
                yield Button(tr("Update and Restart", "업데이트 후 재시작"), id="apply", variant="primary")

    @on(Button.Pressed, "#later")
    def action_cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#apply")
    def accept(self) -> None:
        self.dismiss(True)


class ConfirmQuit(ConfirmUpdate):
    BINDINGS = [Binding("escape", "keep_running", "Keep running", show=False)]

    def __init__(self) -> None:
        super().__init__(tr("Running task", "진행 중인 작업"), "", tr("Stop and Quit", "중단 후 종료"))

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(tr("A task is running. Stop it and quit?", "작업이 진행 중입니다. 중단하고 종료하시겠습니까?"))
            yield Static(tr("Changes already applied are not rolled back.\nIf an update is stopped, check the installation state separately.",
                            "이미 적용된 변경은 롤백되지 않습니다.\n업데이트 중단 시 설치 상태를 별도로 확인해야 합니다."))
            with Horizontal():
                yield Button(tr("Keep Running", "계속 실행"), id="cancel", variant="primary")
                yield Button(self.operation, id="confirm", variant="error")

    def action_keep_running(self) -> None:
        self.dismiss(False)


class ConfirmDelete(ModalScreen[bool | None]):
    DEFAULT_CSS = """
    ConfirmDelete { align: center middle; background: $background 70%; }
    ConfirmDelete > Vertical { width: 76; height: auto; max-height: 95%; padding: 1 2; border: round $error; background: $surface; overflow-y: auto; }
    ConfirmDelete Horizontal { height: auto; align-horizontal: right; margin-top: 1; }
    ConfirmDelete Button { margin-left: 1; }
    """
    BINDINGS = [
        Binding("y,Y", "answer(True)", "Delete settings", show=False),
        Binding("n,N", "answer(False)", "Keep settings", show=False),
        Binding("escape", "cancel", "Cancel", show=False),
    ]

    def __init__(self, status: AgentStatus, plan: UninstallPlan) -> None:
        super().__init__()
        self.status = status
        self.plan = plan

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(tr(f"Also delete the settings when deleting [b]{self.status.spec.name}[/b]? (Y/N)",
                           f"[b]{self.status.spec.name}[/b] 삭제 시 설정도 삭제하시겠습니까? (Y/N)"))
            yield Static(self.plan.display, markup=False)
            for note in self.plan.notes:
                yield Static(tr(f"Note: {note}", f"안내: {note}"), markup=False)
            yield Static(tr("Y: also delete the settings, credentials and history below\n", "Y: 아래 설정·인증·사용 기록까지 삭제\n")
                         + "\n".join(map(str, config_paths(self.status.spec))), markup=False)
            if self.status.spec.key in ("pi", "pi-bolt"):
                yield Static(tr("Pi and Pi-Bolt share the settings above.", "Pi와 Pi-Bolt는 위 설정을 공유합니다."))
            yield Static(tr("N: keep the settings and delete only the program", "N: 설정을 보존하고 프로그램만 삭제"))
            with Horizontal():
                yield Button(tr("Cancel", "취소"), id="cancel-delete")
                yield Button(tr("N · Keep Settings", "N · 설정 보존"), id="keep-config", variant="primary")
                yield Button(tr("Y · Delete Settings", "Y · 설정 삭제"), id="delete-config", variant="error")

    def action_answer(self, delete_config: bool) -> None:
        self.dismiss(delete_config)

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed)
    def answer_pressed(self, event: Button.Pressed) -> None:
        self.dismiss({"delete-config": True, "keep-config": False}.get(event.button.id))


def platform_name() -> str:
    """헤더에 표시할 실행 환경 이름(Windows, Linux, Linux (WSL), macOS)."""
    system = platform.system()
    if system == "Linux":
        try:
            if "microsoft" in Path("/proc/version").read_text(encoding="utf-8", errors="replace").lower():
                return "Linux (WSL)"
        except OSError:
            pass
        return "Linux"
    return {"Windows": "Windows", "Darwin": "macOS"}.get(system, system or "unknown")


def app_title() -> str:
    return tr("AI Coding Agent Status and Install Manager", "AI 코딩 에이전트 상태 조회 및 설치 관리")


def key_bindings() -> list[Binding]:
    """현재 언어로 설명을 붙인 단축키. 한글 자판 상태의 같은 자리 키도 함께 처리함."""
    refresh, update, quit_ = tr("Refresh", "새로고침"), tr("Update", "업데이트"), tr("Quit", "종료")
    # 언어 전환 키의 설명은 전환될 언어 이름으로 표시함.
    switch = tr("한국어", "English")
    return [
        Binding("r", "refresh", refresh),
        Binding("R,ㄱ", "refresh", refresh, show=False),
        Binding("u", "update", update),
        Binding("U,ㅕ", "update", update, show=False),
        Binding("l", "toggle_language", switch),
        Binding("L,ㅣ", "toggle_language", switch, show=False),
        Binding("q", "quit", quit_),
        Binding("Q,ㅂ", "quit", quit_, show=False),
    ]


class AgentUpApp(App[None]):
    TITLE = "AI Coding Agent Status and Install Manager"
    SUB_TITLE = platform_name()
    CSS = """
    Screen { layout: vertical; }
    Header, Header.-tall { height: 1; }
    Header HeaderClockSpace { display: none; }
    #app-version { dock: right; width: auto; padding: 0 1; content-align: right middle; height: 100%; }
    #self-update-bar { height: 3; padding: 0 1; }
    #self-update-status { width: 1fr; height: 3; content-align: left middle; color: $text-muted; }
    #self-update, #language { width: auto; min-width: 0; height: 3; border: round $primary; padding: 0 1; }
    #language { margin-left: 1; }
    #summary { height: 3; padding: 1 2; background: $boost; }
    DataTable { height: 1fr; }
    #actions { height: 3; padding: 0 1; overflow-x: auto; scrollbar-size-horizontal: 0; }
    #actions Button { width: auto; min-width: 0; height: 3; border: round $primary; padding: 0 1; margin-right: 1; }
    #actions #update { width: 14; }
    #actions #update, #actions #update-all { color: $accent; border: round $accent; }
    #actions #delete { color: $error; border: round $error; }
    #actions Button:hover, #self-update:hover, #language:hover { border: round $accent; }
    #actions Button:focus, #self-update:focus, #language:focus { border: double $accent; }
    #actions Button:disabled, #actions #update:disabled, #actions #update-all:disabled,
    #actions #delete:disabled, #self-update:disabled, #language:disabled { border: round $primary; }
    #action-status { height: 1; padding: 0 1; }
    #overwrite-instructions { height: 1; margin: 0 1; }
    #instructions-source { width: 100%; height: auto; padding: 0 1; content-align: left top; color: $text-muted; }
    #progress { display: none; width: 8; height: 1; }
    #activity { width: 1fr; height: 1; color: $text-muted; }
    RichLog { height: 9; border-top: solid $accent; padding: 0 1; }
    """
    BINDINGS = key_bindings()

    def __init__(self, instructions_source: Path | None = None) -> None:
        super().__init__()
        self.title = app_title()
        self._apply_bindings()
        self.statuses: list[AgentStatus] = []
        self._updated_agents: set[str] = set()
        self._update_versions: dict[str, str] = {}
        self.latest: dict[str, str | None] = {}
        self._checking_latest = False
        self.busy = False
        self._quitting = False
        self.available_release: Release | None = None
        self.prepared_update: PreparedUpdate | None = None
        self._checking_release = False
        self._release_state: str | None = None
        self._preparing_update = False
        self._custom_instructions_source = instructions_source is not None
        self.instructions_source = (instructions_source if instructions_source is not None else default_instructions_path()).expanduser().resolve()

    def compose(self) -> ComposeResult:
        with Header():
            yield Label(f"v{__version__}", id="app-version")
        yield Static(self._loading_text(), id="summary")
        with Horizontal(id="self-update-bar"):
            yield Label("", id="self-update-status")
            yield Button(tr("Check for App Update", "앱 업데이트 확인"), id="self-update")
            yield Button(tr("한국어", "English"), id="language", tooltip=self._language_tooltip())
        yield AgentTable(id="agents", cursor_type="row", zebra_stripes=True)
        with Horizontal(id="actions"):
            for button_id, label in self._action_labels().items():
                yield Button(label, id=button_id)
        yield CheckmarkCheckbox(
            self._overwrite_label(), id="overwrite-instructions",
            compact=True, disabled=self._custom_instructions_source,
            tooltip=self._overwrite_tooltip(),
        )
        yield Static(self._instructions_source_text(), id="instructions-source")
        with Horizontal(id="action-status"):
            yield LoadingIndicator(id="progress")
            yield Label("", id="activity")
        yield SelectableRichLog(id="log", highlight=True, markup=True)
        yield Footer()

    def on_mount(self) -> None:
        for widget in self.screen.walk_children(Widget):
            widget.ALLOW_SELECT = isinstance(widget, SelectableRichLog)
        table = self.query_one(DataTable)
        table.add_columns(*self._column_labels())
        acknowledge_startup()
        self.load_statuses()
        if installation_root() is not None:
            self.check_app_release()

    def _loading_text(self) -> str:
        return tr("Looking up agent information…", "에이전트 정보를 조회하는 중입니다…")

    @staticmethod
    def _language_tooltip() -> str:
        return tr("Switch the display language to Korean (saved for next start)", "표시 언어를 영어로 전환함(다음 실행에도 유지)")

    @staticmethod
    def _action_labels() -> dict[str, str]:
        return {
            "refresh": tr("Refresh", "새로고침"),
            "update": tr("Update", "업데이트"),
            "update-all": tr("Update All", "전체 업데이트"),
            "delete": tr("Delete", "삭제"),
            "edit-instructions": tr("Edit Instructions", "지침 편집"),
            "sync": tr("Sync", "지침 동기화"),
            "sync-all": tr("Sync All", "지침 전체 동기화"),
            "apply-defaults": tr("Apply Defaults", "기본 설정 적용"),
        }

    @staticmethod
    def _overwrite_label() -> str:
        return tr("Overwrite edits with the bundled instructions when syncing", "동기화 시 배포 지침으로 편집본 덮어쓰기")

    @staticmethod
    def _overwrite_tooltip() -> str:
        return tr("Replaces your edited copy with the instructions bundled in this app. Not applied with --instructions.",
                  "현재 앱에 포함된 지침으로 사용자 편집본을 교체함. --instructions 사용 시 적용하지 않음.")

    def _instructions_source_text(self) -> Text:
        return Text(tr(f"Instructions source: {self.instructions_source}", f"공통 지침 위치: {self.instructions_source}"),
                    overflow="fold", no_wrap=False)

    @staticmethod
    def _column_labels() -> tuple[str, ...]:
        return (
            tr("Status", "상태"), tr("Agent", "에이전트"), tr("Version", "버전"),
            tr("Latest", "최신"), tr("Provider", "프로바이더"), tr("Executable", "실행 파일"),
        )

    def _apply_bindings(self) -> None:
        """클래스에 병합된 기본 단축키(App 기본값 포함)에 현재 언어의 설명을 덮어씀."""
        bindings = self._merged_bindings.copy()
        bindings.key_to_bindings.update(BindingsMap(key_bindings()).key_to_bindings)
        self._bindings = bindings

    def _render_release_status(self) -> None:
        state = self._release_state
        release = self.available_release
        if state == "checking":
            text = tr("Checking for a new app version…", "앱 새 버전 확인 중…")
        elif state == "available" and release is not None:
            text = tr(f"New version {release.version} available", f"새 버전 {release.version} 사용 가능")
        elif state == "current":
            text = tr(f"Current version {__version__}", f"현재 버전 {__version__}")
        elif state == "failed":
            text = tr("Cannot check for app updates · all other features still work.",
                      "앱 업데이트 확인 불가 · 현재 기능은 계속 사용할 수 있습니다.")
        else:
            text = ""
        self.query_one("#self-update-status", Label).update(text)
        self._set_button_label(
            self.query_one("#self-update", Button),
            tr("Update App", "앱 업데이트") if release is not None else tr("Check for App Update", "앱 업데이트 확인"),
        )

    @staticmethod
    def _set_button_label(button: Button, label: str) -> None:
        """Button.label 변경은 다시 그리기만 하므로 width: auto 너비를 새 문구 기준으로 다시 계산함."""
        button.label = label
        button.refresh(layout=True)

    def _apply_language(self) -> None:
        """현재 언어로 화면 문구와 단축키 설명을 다시 표시함. 로그는 기존 내용을 유지함."""
        self.title = app_title()
        self._apply_bindings()
        self.refresh_bindings()
        for button_id, label in self._action_labels().items():
            self._set_button_label(self.query_one(f"#{button_id}", Button), label)
        language_button = self.query_one("#language", Button)
        self._set_button_label(language_button, tr("한국어", "English"))
        language_button.tooltip = self._language_tooltip()
        checkbox = self.query_one("#overwrite-instructions", Checkbox)
        checkbox.label = self._overwrite_label()
        checkbox.tooltip = self._overwrite_tooltip()
        self.query_one("#instructions-source", Static).update(self._instructions_source_text())
        self._render_release_status()
        table = self.query_one(DataTable)
        selected_key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key if table.row_count else None
        table.clear(columns=True)
        table.add_columns(*self._column_labels())
        if self.statuses:
            self._render_table()
            if selected_key in table.rows:
                table.move_cursor(row=table.get_row_index(selected_key))
        else:
            self.query_one("#summary", Static).update(self._loading_text())
        self._set_buttons(self.busy)

    @on(Button.Pressed, "#language")
    def language_pressed(self) -> None:
        self.action_toggle_language()

    def action_toggle_language(self) -> None:
        if self.busy:
            return
        try:
            set_language("ko" if language() == "en" else "en")
        except OSError as error:
            self.notify(tr(f"Could not save the language setting: {error}", f"언어 설정을 저장하지 못했습니다: {error}"),
                        severity="warning", timeout=8)
        self._apply_language()
        # 프로바이더 주석 등 조회 결과에 포함된 문구도 새 언어로 다시 조회함.
        self.load_statuses()

    @on(events.TextSelected)
    def copy_selection(self) -> None:
        # macOS는 터미널의 OSC 52 지원 여부와 무관하게 시스템 클립보드에 복사함.
        log = self.query_one("#log", SelectableRichLog)
        selection = log.text_selection
        text = log.get_selection(selection)[0] if selection is not None else ""
        if text:
            if sys.platform == "darwin":
                self.copy_macos_selection(text)
                return
            self.copy_to_clipboard(text)
            self.notify(tr("Copied the selected text to the clipboard.", "선택한 텍스트를 클립보드에 복사했습니다."), timeout=2)

    @work(group="clipboard", exclusive=True)
    async def copy_macos_selection(self, text: str) -> None:
        try:
            await asyncio.to_thread(
                subprocess.run, ["/usr/bin/pbcopy"], input=text.encode("utf-8"),
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True, timeout=5,
            )
        except (OSError, subprocess.SubprocessError) as error:
            self.notify(tr(f"Failed to copy to the clipboard: {error}", f"클립보드 복사에 실패했습니다: {error}"), severity="error")
        else:
            self.notify(tr("Copied the selected text to the clipboard.", "선택한 텍스트를 클립보드에 복사했습니다."), timeout=2)

    @on(AgentTable.OpenRelease)
    def release_requested(self, event: AgentTable.OpenRelease) -> None:
        self.open_agent_release(event.key)

    @work(group="browser", exclusive=True)
    async def open_agent_release(self, key: str) -> None:
        try:
            await asyncio.to_thread(open_release_page, key)
        except (OSError, subprocess.TimeoutExpired, webbrowser.Error) as error:
            self.notify(f"{error}\n{RELEASE_PAGES[key]}", title=tr("Failed to open browser", "브라우저 실행 실패"),
                        severity="error", timeout=8)

    @work(exclusive=True, group="scan")
    async def load_statuses(self, refresh_latest: bool = False) -> None:
        self.busy = True
        self._set_buttons(True)
        log = self.query_one("#log", RichLog)
        try:
            self.statuses = await scan_agents()
            # 조회 중 앱이 종료되면 위젯이 이미 제거되었으므로 화면 갱신을 중단함.
            if not self.is_running:
                return
            attempted = set(self._update_versions)
            for status in self.statuses:
                previous = self._update_versions.get(status.spec.key)
                if (status.status == StatusKind.INSTALLED
                        and previous not in (None, "", "-", version_failed())
                        and status.version not in ("", "-", version_failed())
                        and status.version != previous):
                    self._updated_agents.add(status.spec.key)
            self._update_versions.clear()
            self._checking_latest = True
            self._render_table()
            try:
                self.latest, errors = await asyncio.to_thread(latest_versions, tuple(self.statuses), refresh=refresh_latest)
            finally:
                self._checking_latest = False
            if not self.is_running:
                return
            self._render_table()
            if errors:
                log.write(Text(tr(f"Latest version check failed for {len(errors)} source(s): {errors[0]}",
                                  f"최신 버전 확인 실패 {len(errors)}건: {errors[0]}")))
            for status in self.statuses:
                if status.spec.key in attempted and is_outdated(status, self.latest.get(status.spec.key)):
                    latest = self.latest[status.spec.key]
                    log.write(Text(tr(
                        f"{status.spec.name}: still older than the latest version ({latest}) after the update. "
                        f"Current {status.version}",
                        f"{status.spec.name}: 업데이트 후에도 최신 버전({latest})보다 낮음. 현재 {status.version}",
                    )))
            log.write(tr("[green]Status lookup completed.[/green]", "[green]상태 조회를 완료했습니다.[/green]"))
        finally:
            self.busy = False
            if self.is_running:
                self._set_buttons(False)

    def _render_table(self) -> None:
        table = self.query_one(DataTable)
        selected_key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key if table.row_count else None
        table.clear()
        colors = {
            StatusKind.INSTALLED: "green",
            StatusKind.CONFIG_ONLY: "yellow",
            StatusKind.MISSING: "dim",
        }
        outdated = 0
        for status in sorted(self.statuses, key=lambda item: item.spec.name.casefold()):
            path = str(status.executable) if status.executable else "-"
            updated = status.status == StatusKind.INSTALLED and status.spec.key in self._updated_agents
            available = is_outdated(status, self.latest.get(status.spec.key)) is True
            outdated += available
            label = tr("Update available", "업데이트 가능") if available else tr("Updated", "갱신됨") if updated else status.status.label
            color = "magenta" if available else "cyan" if updated else colors[status.status]
            table.add_row(
                f"[{color}]{label}[/{color}]",
                status.spec.name, status.version, self._latest_label(status), status.provider, path,
                key=status.spec.key,
            )
        if selected_key in table.rows:
            table.move_cursor(row=table.get_row_index(selected_key))
        counts = {kind: sum(item.status == kind for item in self.statuses) for kind in StatusKind}
        self.query_one("#summary", Static).update(
            tr(f"[b]Total {len(self.statuses)}[/b]  ", f"[b]합계 {len(self.statuses)}개[/b]  ")
            + f"[green]{tr('Installed', '설치')} {counts[StatusKind.INSTALLED]}[/green]  "
            + (f"[magenta]{tr('Updates available', '업데이트 가능')} {outdated}[/magenta]  " if outdated else "")
            + f"[yellow]{StatusKind.CONFIG_ONLY.label} {counts[StatusKind.CONFIG_ONLY]}[/yellow]  "
            f"[dim]{StatusKind.MISSING.label} {counts[StatusKind.MISSING]}[/dim]"
        )

    def _latest_label(self, status: AgentStatus) -> str:
        if status.status != StatusKind.INSTALLED:
            return "-"
        if self._checking_latest:
            return tr("Checking…", "확인 중…")
        if status.spec.key not in self.latest:
            return "-"
        return self.latest[status.spec.key] or tr("Check failed", "확인 실패")

    def _update_needed(self, status: AgentStatus) -> bool:
        """최신 버전이 확인된 에이전트만 제외하며 판단할 수 없으면 업데이트를 허용함."""
        return is_outdated(status, self.latest.get(status.spec.key)) is not False

    def _selected(self) -> AgentStatus | None:
        table = self.query_one(DataTable)
        if not self.statuses or not table.row_count or table.cursor_row < 0:
            return None
        key = str(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value)
        return next((status for status in self.statuses if status.spec.key == key), None)

    def _set_buttons(self, disabled: bool) -> None:
        self.query_one("#refresh", Button).disabled = disabled
        status = self._selected()
        button = self.query_one("#update", Button)
        button.label = tr("Install", "설치") if status and status.status != StatusKind.INSTALLED else tr("Update", "업데이트")
        button.disabled = disabled or status is None or not self._update_needed(status)
        self.query_one("#update-all", Button).disabled = disabled or not any(
            is_outdated(item, self.latest.get(item.spec.key)) is True for item in self.statuses
        )
        self.query_one("#delete", Button).disabled = disabled or status is None or status.status == StatusKind.MISSING
        self.query_one("#sync", Button).disabled = disabled or status is None
        self.query_one("#sync-all", Button).disabled = disabled
        self.query_one("#apply-defaults", Button).disabled = disabled
        self.query_one("#edit-instructions", Button).disabled = disabled
        self.query_one("#overwrite-instructions", Checkbox).disabled = disabled or self._custom_instructions_source
        self.query_one("#self-update", Button).disabled = disabled or self._checking_release
        self.query_one("#language", Button).disabled = disabled

    @work(exclusive=True, group="release-check")
    async def check_app_release(self) -> None:
        self._checking_release = True
        self.query_one("#self-update", Button).disabled = True
        self._release_state = "checking"
        self._render_release_status()
        try:
            self.available_release = await asyncio.to_thread(check_for_update)
            if not self.is_running:
                return
            self._release_state = "current" if self.available_release is None else "available"
            self._render_release_status()
            if self.available_release is not None:
                version = self.available_release.version
                self.notify(tr(f"agentup {version} is available.", f"agentup {version} 업데이트가 있습니다."), timeout=8)
        except (UpdateError, OSError, ValueError) as error:
            if not self.is_running:
                return
            self._release_state = "failed"
            self._render_release_status()
            self.query_one("#log", RichLog).write(Text(tr(f"App update check failed: {error}", f"앱 업데이트 확인 실패: {error}")))
        finally:
            self._checking_release = False
            if self.is_running:
                self.query_one("#self-update", Button).disabled = self.busy

    @on(Button.Pressed, "#self-update")
    def app_update_pressed(self) -> None:
        if self.busy or self._checking_release:
            return
        if self.available_release is None:
            self.check_app_release()
            return
        if installation_root() is None:
            self.notify(
                tr("Source/uv installs do not update themselves. Use the release install migration steps in the README.",
                   "소스·uv 설치는 자체 업데이트하지 않습니다. README의 릴리스 설치 전환 절차를 사용해 주세요."),
                title=tr("Release install required", "릴리스 설치 필요"), severity="warning", timeout=10,
            )
            return
        release = self.available_release
        self.push_screen(ConfirmAppUpdate(release), lambda accepted: self._accept_app_update(release) if accepted else None)

    def _accept_app_update(self, release: Release) -> None:
        if self.busy or self._preparing_update:
            return
        self.busy = True
        self._preparing_update = True
        self._set_buttons(True)
        self.prepare_app_update(release)

    @work(exclusive=True, group="self-update")
    async def prepare_app_update(self, release: Release) -> None:
        self.query_one("#progress", LoadingIndicator).styles.display = "block"
        self.query_one("#activity", Label).update(tr("Downloading and verifying the app update…", "앱 업데이트 다운로드 및 검증 중…"))
        try:
            self.prepared_update = await asyncio.to_thread(prepare_update, release)
        except (UpdateError, OSError, ValueError) as error:
            self.query_one("#log", RichLog).write(Text(tr(f"App update failed: {error}", f"앱 업데이트 실패: {error}")))
            self.notify(tr("The app update failed. Keeping the current version.", "앱 업데이트에 실패했습니다. 기존 버전을 유지합니다."),
                        severity="error", timeout=8)
        finally:
            self._preparing_update = False
            self.busy = False
            self._set_buttons(False)
            self.query_one("#progress", LoadingIndicator).styles.display = "none"
            self.query_one("#activity", Label).update("")
        if self.prepared_update is not None:
            self._quitting = True
            self.exit()

    @on(Button.Pressed, "#sync")
    def sync_pressed(self) -> None:
        if not self.busy and (status := self._selected()) is not None:
            self._start_sync((status.spec,))

    @on(Button.Pressed, "#sync-all")
    def sync_all_pressed(self) -> None:
        if not self.busy:
            self._start_sync(AGENTS)

    def _set_instructions_source(self, source: Path) -> None:
        self.instructions_source = source.expanduser().resolve()
        self.query_one("#instructions-source", Static).update(self._instructions_source_text())

    @on(Button.Pressed, "#edit-instructions")
    def edit_instructions_pressed(self) -> None:
        if self.busy:
            return
        candidates = ("edit", "notepad") if sys.platform == "win32" else ("nano", "vi")
        editor = next((path for name in candidates if (path := shutil.which(name))), None)
        if editor is None:
            self.notify(tr(f"No editor found: {', '.join(candidates)}", f"편집기를 찾지 못했습니다: {', '.join(candidates)}"), severity="error")
            return
        self.busy = True
        self._set_buttons(True)
        error_message = ""
        changed = False
        try:
            if not self._custom_instructions_source:
                source = default_instructions_path().expanduser().resolve()
                destination = user_instructions_path().resolve()
                if source != destination:
                    destination = restore_bundled_instructions()
                self._set_instructions_source(destination)
            before = instructions_fingerprint(self.instructions_source.read_bytes())
            with self.suspend():
                # 오류도 suspend 블록 안에서 처리하여 터미널 복구를 보장함.
                try:
                    subprocess.run([editor, str(self.instructions_source)], check=True)
                except (OSError, subprocess.SubprocessError) as error:
                    error_message = str(error)
            changed = before != instructions_fingerprint(self.instructions_source.read_bytes())
            if not self._custom_instructions_source:
                self._set_instructions_source(default_instructions_path())
        except (OSError, UnicodeError, ValueError, SuspendNotSupported) as error:
            error_message = str(error)
        finally:
            self.busy = False
            self._set_buttons(False)
        if error_message:
            self.notify(tr(f"Instructions editing failed: {error_message}", f"지침 편집 처리 실패: {error_message}"), severity="error")
        elif changed:
            self.query_one("#log", RichLog).write(tr("Instructions changed. Run Sync to apply the saved content.",
                                                   "지침 내용이 변경됨. 저장한 내용을 적용하려면 지침 동기화 실행 필요."))
        else:
            self.query_one("#log", RichLog).write(tr("Closed the instructions editor. No changes.", "지침 편집기를 닫음. 변경된 내용 없음."))

    @on(Button.Pressed, "#apply-defaults")
    def defaults_pressed(self) -> None:
        if not self.busy:
            self.busy = True
            self._set_buttons(True)
            self.apply_agent_defaults()

    @work(exclusive=True, group="update")
    async def apply_agent_defaults(self) -> None:
        log = self.query_one("#log", RichLog)
        self.query_one("#progress", LoadingIndicator).styles.display = "block"
        self.query_one("#activity", Label).update(tr("Applying defaults…", "기본 설정 적용 중…"))
        try:
            results = await asyncio.to_thread(apply_defaults, tuple(self.statuses))
            for result in results:
                detail = f" ({result.detail})" if result.detail else ""
                log.write(Text(f"[{result.outcome}] {result.name}: {result.destination}{detail}"))
            written = sum(result.outcome == "write" for result in results)
            skipped = sum(result.outcome == "skip" for result in results)
            failed = sum(result.outcome == "error" for result in results)
            summary = tr(f"Apply defaults: {written} written, {skipped} skipped, {failed} failed",
                         f"기본 설정 적용: {written}개 작성, {skipped}개 건너뜀, {failed}개 실패")
            log.write(Text(summary))
            self.notify(summary, severity="error" if failed else "information")
        finally:
            self.query_one("#progress", LoadingIndicator).styles.display = "none"
            self.query_one("#activity", Label).update("")
            self.busy = False
            self._set_buttons(False)

    def _start_sync(self, specs: tuple[AgentSpec, ...]) -> None:
        self.busy = True
        self._set_buttons(True)
        self.sync_agents(specs)

    @work(exclusive=True, group="update")
    async def sync_agents(self, specs: tuple[AgentSpec, ...]) -> None:
        log = self.query_one("#log", RichLog)
        self.query_one("#progress", LoadingIndicator).styles.display = "block"
        self.query_one("#activity", Label).update(tr("Syncing instructions…", "지침 동기화 진행 중…"))
        try:
            if not self._custom_instructions_source:
                if self.query_one("#overwrite-instructions", Checkbox).value:
                    destination = await asyncio.to_thread(restore_bundled_instructions)
                    log.write(Text(tr(f"Overwrote the edited copy with the bundled instructions: {destination}",
                                      f"배포 지침으로 사용자 편집본 덮어씀: {destination}")))
                self._set_instructions_source(await asyncio.to_thread(default_instructions_path))
            log.write(Text(tr(f"Instructions sync source: {self.instructions_source}", f"지침 동기화 원본: {self.instructions_source}")))
            results = await asyncio.to_thread(sync_instructions, self.instructions_source, specs)
            for result in results:
                detail = f" ({result.detail})" if result.detail else ""
                log.write(Text(f"[{result.outcome}] {result.name}: {result.destination}{detail}"))
            written = sum(result.outcome in ("copy", "merge") for result in results)
            skipped = sum(result.outcome == "skip" for result in results)
            failed = sum(result.outcome == "error" for result in results)
            summary = tr(f"Instructions sync: {written} written, {skipped} skipped, {failed} failed",
                         f"지침 동기화: {written}개 작성, {skipped}개 건너뜀, {failed}개 실패")
            log.write(Text(summary))
            self.notify(summary, severity="error" if failed else "information")
        except (OSError, UnicodeError, ValueError) as error:
            log.write(Text(tr(f"Instructions sync failed: {error}", f"지침 동기화 실패: {error}")))
            self.notify(tr("Instructions sync failed. Check the source path and the log.",
                           "지침 동기화에 실패했습니다. 원본 경로와 로그를 확인해 주세요."), severity="error")
        finally:
            self.query_one("#progress", LoadingIndicator).styles.display = "none"
            self.query_one("#activity", Label).update("")
            self.busy = False
            self._set_buttons(False)

    @on(DataTable.RowHighlighted)
    def selection_changed(self) -> None:
        if self.is_running:
            self._set_buttons(self.busy)

    @on(Button.Pressed, "#delete")
    def delete_pressed(self) -> None:
        if self.busy:
            return
        status = self._selected()
        if status is None or status.status == StatusKind.MISSING:
            return
        plan, reason = uninstall_plan(status)
        if plan is None:
            # 알림은 잠시 후 사라지므로 수동 삭제 안내 등 사유를 로그에도 남김.
            self.query_one("#log", RichLog).write(Text(tr(f"{status.spec.name} not deleted: {reason}", f"{status.spec.name} 삭제 안 함: {reason}")))
            self.notify(reason, title=status.spec.name, severity="warning", timeout=5)
            return
        self.push_screen(
            ConfirmDelete(status, plan),
            lambda answer: self.delete_agent(status, plan, answer) if answer is not None else None,
        )

    @work(exclusive=True, group="update")
    async def delete_agent(self, status: AgentStatus, plan: UninstallPlan, delete_config: bool) -> None:
        self.busy = True
        self._set_buttons(True)
        log = self.query_one("#log", RichLog)
        log.write(Text(tr(f"Delete {status.spec.name}: {plan.display}", f"{status.spec.name} 삭제: {plan.display}")))
        self.query_one("#progress", LoadingIndicator).styles.display = "block"
        self.query_one("#activity", Label).update(tr(f"Deleting {status.spec.name}…", f"{status.spec.name} 삭제 진행 중…"))
        try:
            result = await run_uninstall(
                plan, config_paths(status.spec) if delete_config else (),
                on_output=lambda line: log.write(Text.from_ansi(line)),
            )
            log.write(Text(result.output))
            if result.returncode == 0:
                for note in plan.notes:
                    log.write(Text(tr(f"Note: {note}", f"안내: {note}")))
            if result.returncode:
                message = tr("Delete failed. Check the log.", "삭제에 실패했습니다. 로그를 확인해 주세요.")
            elif plan.notes:
                message = tr("Delete completed. Check the notes in the log.", "삭제를 완료했습니다. 로그의 안내를 확인해 주세요.")
            else:
                message = tr("Delete completed.", "삭제를 완료했습니다.")
            self.notify(message, title=status.spec.name, severity="information" if result.returncode == 0 else "error")
        finally:
            self.query_one("#progress", LoadingIndicator).styles.display = "none"
            self.query_one("#activity", Label).update("")
            self.busy = False
            self._set_buttons(False)
            if not self._quitting:
                self.load_statuses()

    @on(Button.Pressed, "#refresh")
    def refresh_pressed(self) -> None:
        self.action_refresh()

    @on(Button.Pressed, "#update")
    def update_pressed(self) -> None:
        self.action_update()

    async def action_quit(self) -> None:
        if self._preparing_update:
            self.notify(tr("Please wait until the app update is verified.", "앱 업데이트 검증이 끝날 때까지 기다려 주세요."), severity="warning")
            return
        if self._quitting or isinstance(self.screen, ConfirmQuit):
            return
        if self.busy:
            self.push_screen(ConfirmQuit(), self._confirm_quit)
        else:
            self.exit()

    async def _confirm_quit(self, confirmed: bool) -> None:
        if not confirmed:
            return
        self._quitting = True
        workers = list(self.workers)
        self.workers.cancel_all()
        await asyncio.gather(*(worker.wait() for worker in workers), return_exceptions=True)
        self.exit()

    def action_refresh(self) -> None:
        if not self.busy:
            self.query_one("#log", RichLog).write(tr("Looking up the status again…", "상태를 다시 조회합니다…"))
            self.load_statuses(refresh_latest=True)

    def action_update(self) -> None:
        if self.busy:
            return
        status = self._selected()
        if status is None:
            self.notify(tr("Select an agent.", "에이전트를 선택해 주세요."), severity="warning")
            return
        installed = status.status == StatusKind.INSTALLED
        if installed and not self._update_needed(status):
            latest = self.latest[status.spec.key]
            self.notify(tr(f"Already up to date ({latest}).", f"이미 최신 버전입니다({latest})."), title=status.spec.name, timeout=5)
            return
        command, reason = update_command(status) if installed else install_command(status)
        if command is None:
            self.notify(reason, title=status.spec.name, severity="warning", timeout=5)
            return
        if not installed:
            self.update_agent(status, command)
            return
        self.push_screen(
            ConfirmUpdate(status.spec.name, command.display, tr("Update", "업데이트")),
            lambda confirmed: self.update_agent(status, command) if confirmed else None,
        )

    @work(exclusive=True, group="update")
    async def update_agent(self, status: AgentStatus, command: UpdateCommand) -> None:
        self.busy = True
        self._set_buttons(True)
        try:
            await self._run_agent_update(status, command)
        finally:
            self._finish_agent_updates()

    @on(Button.Pressed, "#update-all")
    def update_all_pressed(self) -> None:
        if self.busy:
            return
        statuses = tuple(sorted(self.statuses, key=lambda item: item.spec.name.casefold()))
        if not any(is_outdated(item, self.latest.get(item.spec.key)) is True for item in statuses):
            return
        self.busy = True
        self._set_buttons(True)
        self.update_all_agents(statuses)

    @work(exclusive=True, group="update")
    async def update_all_agents(self, statuses: tuple[AgentStatus, ...]) -> None:
        log = self.query_one("#log", RichLog)
        succeeded = failed = skipped = 0
        try:
            for index, status in enumerate(statuses, 1):
                log.write(Text(f"[{index}/{len(statuses)}] {status.spec.name}"))
                if status.status != StatusKind.INSTALLED:
                    skipped += 1
                    log.write(Text(tr("Skipped: agent not installed", "건너뜀: 설치되지 않은 에이전트")))
                    continue
                outdated = is_outdated(status, self.latest.get(status.spec.key))
                if outdated is not True:
                    skipped += 1
                    reason = (
                        tr(f"already up to date ({self.latest[status.spec.key]})", f"최신 버전 사용 중({self.latest[status.spec.key]})")
                        if outdated is False else tr("cannot determine whether an update is needed", "업데이트 필요 여부를 확인할 수 없음")
                    )
                    log.write(Text(tr(f"Skipped: {reason}", f"건너뜀: {reason}")))
                    continue
                try:
                    command, reason = update_command(status)
                    if command is None:
                        skipped += 1
                        log.write(Text(tr(f"Skipped: {reason}", f"건너뜀: {reason}")))
                        continue
                    if await self._run_agent_update(status, command):
                        succeeded += 1
                    else:
                        failed += 1
                except (OSError, ValueError) as error:
                    failed += 1
                    log.write(Text(tr(f"{status.spec.name} update failed: {error}", f"{status.spec.name} 업데이트 실패: {error}")))
            summary = tr(f"Update all: {succeeded} succeeded, {failed} failed, {skipped} skipped",
                         f"전체 업데이트: {succeeded}개 성공, {failed}개 실패, {skipped}개 건너뜀")
            log.write(Text(summary))
            self.notify(summary, severity="error" if failed else "information")
        finally:
            self._finish_agent_updates()

    def _finish_agent_updates(self) -> None:
        self.query_one("#progress", LoadingIndicator).styles.display = "none"
        self.query_one("#activity", Label).update("")
        self.busy = False
        self._set_buttons(False)
        if not self._quitting:
            self.load_statuses()

    async def _run_agent_update(self, status: AgentStatus, command: UpdateCommand) -> bool:
        log = self.query_one("#log", RichLog)
        installed = status.status == StatusKind.INSTALLED
        english = "update" if installed else "installation"
        korean = "업데이트" if installed else "설치"
        log.write(tr(f"[bold]{status.spec.name} {english}[/bold]: $ {command.display}",
                     f"[bold]{status.spec.name} {korean}[/bold]: $ {command.display}"))
        log.write(tr(f"[yellow]{english.capitalize()} started. Please wait until it finishes.[/yellow]",
                     f"[yellow]{korean}를 시작했습니다. 완료될 때까지 기다려 주세요.[/yellow]"))
        self.query_one("#progress", LoadingIndicator).styles.display = "block"
        self.query_one("#activity", Label).update(tr(f"{status.spec.name} {english} in progress…", f"{status.spec.name} {korean} 진행 중…"))
        warned = False

        def receive_output(line: str) -> None:
            nonlocal warned
            log.write(Text.from_ansi(line))
            if status.spec.key == "openclaw" and not warned and "Could not inspect OpenClaw processes" in line:
                warned = True
                log.write(Text(tr(
                    "OpenClaw failed to inspect its processes. It may not have resolved an executable path in another "
                    "isolated environment. 'still running' is not a progress indicator, and a successful package-install "
                    "alone does not mean the update finished. Do not delete the temporary runtime; check the OpenClaw status.",
                    "OpenClaw의 프로세스 검사에 실패했습니다. 다른 격리 환경의 실행 경로를 "
                    "해석하지 못한 경우일 수 있습니다. still running은 진행률이 아니며, "
                    "package-install 성공만으로 업데이트 완료를 의미하지 않습니다. "
                    "임시 런타임을 삭제하지 말고 OpenClaw 상태를 확인해 주세요.",
                )))
                self.notify(tr("OpenClaw internal process inspection error: check the log.",
                               "OpenClaw 내부 프로세스 검사 오류: 로그를 확인해 주세요."), severity="warning", timeout=10)

        if status.status == StatusKind.INSTALLED:
            self._update_versions[status.spec.key] = status.version
        result = await run_update(command, on_output=receive_output)
        if result.returncode == 0:
            message = tr(f"{english.capitalize()} completed.", f"{korean}를 완료했습니다.")
            self.notify(message, title=status.spec.name)
            log.write(f"[green]{message}[/green]")
            if status.spec.key == "opencode":
                await self._link_opencode_for_desktop()
        else:
            message = tr(f"{english.capitalize()} failed (exit code {result.returncode})", f"{korean} 실패(종료 코드 {result.returncode})")
            self.notify(message, title=status.spec.name, severity="error")
            log.write(f"[red]{message}[/red]")
        return result.returncode == 0

    async def _link_opencode_for_desktop(self) -> None:
        """OpenCode Desktop의 WSL 서버 추가가 설치본을 인식하도록 연결함. 실패해도 업데이트 결과는 유지함."""
        log = self.query_one("#log", RichLog)
        try:
            target = await asyncio.to_thread(link_opencode_for_desktop)
        except OSError as error:
            log.write(Text(tr(f"Failed to link OpenCode for OpenCode Desktop: {error}",
                              f"OpenCode Desktop 연결 링크 생성 실패: {error}")))
            return
        if target is not None:
            log.write(Text(tr(f"Linked for OpenCode Desktop: ~/.opencode/bin/opencode -> {target}",
                              f"OpenCode Desktop 연결: ~/.opencode/bin/opencode -> {target}")))


def main() -> None:
    load_language()
    parser = argparse.ArgumentParser(description=tr("Manage AI coding agent status and global instructions",
                                                    "AI 코딩 에이전트 상태 및 글로벌 지침 관리"))
    parser.add_argument("--version", action="version", version=f"agentup {__version__}")
    parser.add_argument("--self-check", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--instructions", type=Path, help=tr("global instructions source file to sync", "동기화할 글로벌 지침 원본 경로"))
    args = parser.parse_args()
    if args.self_check:
        from .self_update import _ssl_context

        _ssl_context()
        source = bundled_instructions_path()
        if not source.is_file() or not source.read_text(encoding="utf-8").strip():
            parser.exit(1, tr("Cannot read the bundled global instructions file.\n", "번들 글로벌 지침 파일을 읽을 수 없습니다.\n"))
        if get_character_cell_size("한") != 2:
            parser.exit(1, tr("Failed to load the Korean text rendering resources.\n", "한글 렌더링 자원을 불러오지 못했습니다.\n"))
        print(f"agentup {__version__} ready")
        return
    try:
        migrate_legacy_config()
    except OSError as error:
        print(tr(f"Failed to copy the previous settings (previous settings kept): {error}",
                 f"이전 설정 복사 실패(기존 설정 유지): {error}"), file=sys.stderr)
    app = AgentUpApp(instructions_source=args.instructions)
    try:
        app.run()
        if app.return_code:
            raise SystemExit(app.return_code)
        if isinstance(app.prepared_update, PreparedUpdate):
            try:
                result = apply_update(app.prepared_update, sys.argv[1:])
            except (UpdateError, OSError, ValueError) as error:
                print(tr(f"App update failed: {error}", f"앱 업데이트 실패: {error}"), file=sys.stderr)
                result = 1
            raise SystemExit(result)
    finally:
        if isinstance(app.prepared_update, PreparedUpdate):
            discard_prepared_update(app.prepared_update)


if __name__ == "__main__":
    main()
