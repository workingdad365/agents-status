import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from textual.widgets import RichLog

import tests  # noqa: F401  -s tests 실행에서도 공통 테스트 환경(오프라인, 한국어) 적용
from agentup.app import AgentUpApp
from agentup.core import (
    AGENTS, AgentStatus, CommandResult, StatusKind, UpdateCommand, link_opencode_for_desktop, uninstall_plan,
)

SPECS = {spec.key: spec for spec in AGENTS}


@unittest.skipIf(os.name != "posix", "심볼릭 링크 검증은 POSIX 전용")
class OpenCodeDesktopLinkTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        self.link = self.home / ".opencode/bin/opencode"
        wsl = patch("agentup.core._is_wsl", return_value=True)
        wsl.start()
        self.addCleanup(wsl.stop)

    def npm_install(self, name="prefix", data=b"\x7fELF\x02\x01\x01"):
        """npm 전역 설치 구조: <prefix>/bin/opencode -> ../lib/node_modules/@opencode/cli/bin/opencode.exe"""
        prefix = self.root / name
        package = prefix / "lib/node_modules/@opencode/cli"
        (package / "bin").mkdir(parents=True)
        (package / "package.json").write_text('{"name":"@opencode/cli"}', encoding="utf-8")
        binary = package / "bin/opencode.exe"
        binary.write_bytes(data)
        binary.chmod(0o755)
        shim = prefix / "bin/opencode"
        shim.parent.mkdir(parents=True)
        shim.symlink_to("../lib/node_modules/@opencode/cli/bin/opencode.exe")
        return shim

    def test_links_package_install_and_keeps_existing_link(self):
        shim = self.npm_install()
        self.assertEqual(link_opencode_for_desktop(home=self.home, path=str(shim.parent)), shim)
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(Path(os.readlink(self.link)), shim)
        self.assertTrue(os.access(self.link, os.X_OK))
        self.assertIsNone(link_opencode_for_desktop(home=self.home, path=str(shim.parent)))
        self.assertEqual(Path(os.readlink(self.link)), shim)

    def test_replaces_stale_link_even_when_link_directory_comes_first_in_path(self):
        old = self.npm_install("old")
        new = self.npm_install("new")
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(old)
        path = os.pathsep.join((str(self.link.parent), str(new.parent)))
        self.assertEqual(link_opencode_for_desktop(home=self.home, path=path), new)
        self.assertEqual(Path(os.readlink(self.link)), new)
        self.assertEqual(list(self.link.parent.iterdir()), [self.link])

    def test_replaces_broken_link(self):
        shim = self.npm_install()
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(self.root / "missing/opencode")
        self.assertEqual(link_opencode_for_desktop(home=self.home, path=str(shim.parent)), shim)
        self.assertEqual(Path(os.readlink(self.link)), shim)

    def test_official_install_is_not_touched(self):
        shim = self.npm_install()
        self.link.parent.mkdir(parents=True)
        self.link.write_bytes(b"\x7fELF official")
        self.assertIsNone(link_opencode_for_desktop(home=self.home, path=str(shim.parent)))
        self.assertFalse(self.link.is_symlink())
        self.assertEqual(self.link.read_bytes(), b"\x7fELF official")

    def test_skips_script_target_and_missing_command(self):
        shim = self.npm_install(data=b"#!/usr/bin/env node\n")
        self.assertIsNone(link_opencode_for_desktop(home=self.home, path=str(shim.parent)))
        self.assertIsNone(link_opencode_for_desktop(home=self.home, path=str(self.root / "empty")))
        self.assertFalse(self.link.is_symlink())

    def test_skips_outside_wsl(self):
        shim = self.npm_install()
        with patch("agentup.core._is_wsl", return_value=False):
            self.assertIsNone(link_opencode_for_desktop(home=self.home, path=str(shim.parent)))
        self.assertFalse(self.link.is_symlink())

    def test_uninstall_removes_link_to_package(self):
        shim = self.npm_install()
        npm = shim.parent / "npm"
        npm.write_text("#!/bin/sh\n", encoding="utf-8")
        npm.chmod(0o755)
        self.link.parent.mkdir(parents=True)
        self.link.symlink_to(shim)
        status = AgentStatus(SPECS["opencode"], StatusKind.INSTALLED, shim, "2.5.0", "openai")
        plan, _ = uninstall_plan(status, home=self.home)
        self.assertEqual(plan.command.argv[1:3], ("uninstall", "--global"))
        self.assertEqual(plan.paths, (self.link,))
        # 다른 설치본을 가리키는 링크는 삭제하지 않음.
        other = self.npm_install("other")
        self.link.unlink()
        self.link.symlink_to(other)
        plan, _ = uninstall_plan(status, home=self.home)
        self.assertEqual(plan.paths, ())


class OpenCodeDesktopAppTests(unittest.IsolatedAsyncioTestCase):
    async def run_update(self, key, link):
        status = AgentStatus(SPECS[key], StatusKind.INSTALLED, Path(key), "1.0.0", "-")
        with patch("agentup.app.scan_agents", AsyncMock(return_value=[status])), \
                patch("agentup.app.latest_versions", return_value=({key: "2.0.0"}, [])), \
                patch("agentup.app.run_update", AsyncMock(return_value=CommandResult(0, "ok"))), \
                patch("agentup.app.link_opencode_for_desktop", link):
            app = AgentUpApp()
            async with app.run_test(size=(160, 40)) as pilot:
                await app.workers.wait_for_complete()
                app.update_agent(status, UpdateCommand(("update",), "update"))
                await app.workers.wait_for_complete()
                await pilot.pause()
                return "\n".join(line.text for line in app.query_one(RichLog).lines)

    async def test_opencode_update_links_for_desktop(self):
        target = Path("/prefix/bin/opencode")
        link = Mock(return_value=target)
        text = await self.run_update("opencode", link)
        link.assert_called_once_with()
        self.assertIn(f"OpenCode Desktop 연결: ~/.opencode/bin/opencode -> {target}", text)

    async def test_link_failure_keeps_update_success(self):
        text = await self.run_update("opencode", Mock(side_effect=PermissionError("denied")))
        self.assertIn("업데이트를 완료했습니다.", text)
        self.assertIn("OpenCode Desktop 연결 링크 생성 실패: denied", text)

    async def test_other_agents_are_not_linked(self):
        link = Mock()
        await self.run_update("claude", link)
        link.assert_not_called()


if __name__ == "__main__":
    unittest.main()
