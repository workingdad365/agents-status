"""표시 언어 선택. 영문이 기본이며 한국어 선택은 설정 파일에 저장해 재기동 후에도 유지함."""
from __future__ import annotations

from .settings import load_settings, save_setting

LANGUAGES = ("en", "ko")
DEFAULT_LANGUAGE = "en"
_language = DEFAULT_LANGUAGE


def language() -> str:
    return _language


def tr(en: str, ko: str) -> str:
    """현재 언어에 맞는 문구를 반환함."""
    return ko if _language == "ko" else en


def load_language() -> str:
    """저장된 언어를 적용함. 저장된 값이 없거나 올바르지 않으면 영문을 사용함."""
    global _language
    value = load_settings().get("language")
    _language = value if value in LANGUAGES else DEFAULT_LANGUAGE
    return _language


def set_language(code: str, *, persist: bool = True) -> None:
    """현재 실행의 언어를 바꾸고 persist이면 저장함. 저장 실패 시 언어는 바뀐 채로 OSError를 전달함."""
    global _language
    if code not in LANGUAGES:
        raise ValueError(f"unsupported language: {code}")
    _language = code
    if persist:
        save_setting("language", code)
