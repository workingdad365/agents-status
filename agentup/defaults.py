from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Mapping, Sequence

from .core import AgentStatus, StatusKind
from .i18n import tr
from .instructions import SyncResult, _atomic_write


def _add_missing(target: dict, defaults: dict) -> bool:
    """기존 값을 보존하며 누락된 설정만 추가함."""
    changed = False
    for key, value in defaults.items():
        if key not in target:
            target[key] = value
            changed = True
        elif isinstance(value, dict) and isinstance(target[key], dict):
            changed = _add_missing(target[key], value) or changed
    return changed


def _add_missing_yaml(text: str, defaults: Mapping[str, Mapping[str, str]]) -> tuple[str, bool]:
    """기존 YAML 값을 보존하며 누락된 2단계 매핑 설정만 추가함."""
    lines = text.splitlines()
    changed = False
    for section, children in defaults.items():
        section_idx = None
        section_inline_empty = False
        section_non_mapping = False
        for idx, line in enumerate(lines):
            if re.match(rf"^{re.escape(section)}:\s*(?:#.*)?$", line):
                section_idx = idx
                break
            if re.match(rf"^{re.escape(section)}:\s*\{{\s*\}}\s*(?:#.*)?$", line):
                section_idx = idx
                section_inline_empty = True
                break
            if re.match(rf"^{re.escape(section)}:\s*\S", line):
                section_non_mapping = True
                break
        if section_non_mapping:
            continue
        if section_idx is None:
            lines.append(f"{section}:")
            for key, value in children.items():
                lines.append(f"  {key}: {value}")
            changed = True
            continue
        end_idx = section_idx + 1
        indent = "  "
        found_keys: set[str] = set()
        insert_idx = section_idx + 1
        while end_idx < len(lines):
            line = lines[end_idx]
            stripped = line.strip()
            if stripped and not line[0].isspace() and not stripped.startswith("#"):
                break
            if stripped and not stripped.startswith("#"):
                match = re.match(r"^(\s+)([^\s:#]+)\s*:", line)
                if match:
                    indent = match.group(1)
                    found_keys.add(match.group(2))
                insert_idx = end_idx + 1
            end_idx += 1
        missing = [(key, value) for key, value in children.items() if key not in found_keys]
        if not missing:
            continue
        if section_inline_empty:
            lines[section_idx] = f"{section}:"
        for offset, (key, value) in enumerate(missing):
            lines.insert(insert_idx + offset, f"{indent}{key}: {value}")
        changed = True
    if not changed:
        return text, False
    return "\n".join(lines) + "\n", True


def apply_defaults(
    statuses: Sequence[AgentStatus], *, home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> list[SyncResult]:
    """설치된 에이전트에 기본 설정을 추가하고 파일별 결과를 반환함."""
    home = Path.home() if home is None else home
    env = os.environ if env is None else env
    config = Path(env.get("XDG_CONFIG_HOME") or home / ".config")
    data = Path(env.get("XDG_DATA_HOME") or home / ".local/share")
    crush_config = Path(env.get("CRUSH_GLOBAL_CONFIG") or config / "crush")
    json_defaults = {
        "commandcode": (home / ".commandcode/config.json", {"tasteLearning": False}),
        "crush": (crush_config / "crush.json", {
            "options": {"data_directory": str(data / "crush/project-data")},
        }),
        "opencode": (config / "opencode/cli.json", {
            "$schema": "https://opencode.ai/v2/cli.json", "terminal": {"copy": "select"},
        }),
    }
    yaml_defaults = {
        "omp": (home / ".omp/agent/config.yml", {
            "composer": {"predictions": "false"},
            "spelling": {"autocomplete": "off"},
        }),
    }
    results = []
    for status in statuses:
        key = status.spec.key
        if key in json_defaults:
            path, settings = json_defaults[key]
            if status.status != StatusKind.INSTALLED:
                results.append(SyncResult(status.spec.name, path, "skip", tr("not installed", "미설치")))
                continue
            try:
                try:
                    content = json.loads(path.read_text(encoding="utf-8"))
                except FileNotFoundError:
                    content = {}
                if not isinstance(content, dict):
                    raise ValueError(tr("top-level value of the settings file is not a JSON object",
                                        "설정 파일의 최상위 값이 JSON 객체가 아님"))
                if not _add_missing(content, settings):
                    results.append(SyncResult(status.spec.name, path, "skip", tr("existing settings kept", "기존 설정 보존")))
                    continue
                _atomic_write(path, (json.dumps(content, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
                results.append(SyncResult(status.spec.name, path, "write"))
            except (OSError, UnicodeError, ValueError) as error:
                results.append(SyncResult(status.spec.name, path, "error", str(error)))
        elif key in yaml_defaults:
            path, settings = yaml_defaults[key]
            if status.status != StatusKind.INSTALLED:
                results.append(SyncResult(status.spec.name, path, "skip", tr("not installed", "미설치")))
                continue
            try:
                try:
                    text = path.read_text(encoding="utf-8")
                except FileNotFoundError:
                    text = ""
                updated, changed = _add_missing_yaml(text, settings)
                if not changed:
                    results.append(SyncResult(status.spec.name, path, "skip", tr("existing settings kept", "기존 설정 보존")))
                    continue
                _atomic_write(path, updated.encode("utf-8"))
                results.append(SyncResult(status.spec.name, path, "write"))
            except (OSError, UnicodeError, ValueError) as error:
                results.append(SyncResult(status.spec.name, path, "error", str(error)))
    return results
