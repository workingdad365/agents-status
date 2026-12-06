"""사용자 설정 디렉터리 위치, 설정 파일 저장, 이전 이름(agents-status) 설정의 이전."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

APP_NAME = "agentup"
LEGACY_NAME = "agents-status"


def _config_base() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))


def config_dir() -> Path:
    """앱 업데이트와 독립적인 사용자 설정 디렉터리를 반환함."""
    return _config_base() / APP_NAME


def legacy_config_dir() -> Path:
    return _config_base() / LEGACY_NAME


def settings_path() -> Path:
    return config_dir() / "settings.json"


def load_settings() -> dict:
    """설정 파일을 읽음. 없거나 읽을 수 없거나 형식이 틀리면 빈 설정으로 간주함."""
    try:
        value = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def save_setting(key: str, value: object) -> None:
    """다른 설정 값은 보존하고 한 항목만 바꿔 원자적으로 저장함."""
    path = settings_path()
    content = load_settings()
    content[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".settings-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(content, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def migrate_legacy_config() -> Path | None:
    """새 설정 디렉터리가 없을 때만 이전 설정 디렉터리를 복사하고 복사한 위치를 반환함.

    이전 디렉터리는 롤백에 대비해 보존함. 복사 도중 실패하면 새 디렉터리를 만들지 않음.
    """
    target = config_dir()
    legacy = legacy_config_dir()
    if target.exists() or target.is_symlink() or legacy.is_symlink() or not legacy.is_dir():
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{APP_NAME}-migrate-", dir=target.parent))
    try:
        copied = staging / APP_NAME
        shutil.copytree(legacy, copied, symlinks=True)
        os.replace(copied, target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return target
