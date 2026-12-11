from __future__ import annotations

import asyncio
import codecs
from dataclasses import dataclass
from enum import StrEnum
import json
import os
import platform
from pathlib import Path, PureWindowsPath
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import tomllib
from typing import Callable, Mapping, Sequence

from .i18n import tr


class StatusKind(StrEnum):
    INSTALLED = "installed"
    CONFIG_ONLY = "config-only"
    MISSING = "missing"

    @property
    def label(self) -> str:
        return {
            StatusKind.INSTALLED: tr("Installed", "설치됨"),
            StatusKind.CONFIG_ONLY: tr("Config only", "설정만"),
            StatusKind.MISSING: tr("Not installed", "미설치"),
        }[self]


def version_failed() -> str:
    """버전 조회에 실패했을 때 버전 칸에 표시하는 문구."""
    return tr("Lookup failed", "조회 실패")


ProviderProbe = Callable[[Path, Mapping[str, str]], str]


@dataclass(frozen=True, slots=True)
class AgentSpec:
    key: str
    name: str
    binaries: tuple[str, ...]
    config_root: str
    provider_probe: ProviderProbe
    version_args: tuple[str, ...] = ("--version",)
    update_args: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class AgentStatus:
    spec: AgentSpec
    status: StatusKind
    executable: Path | None
    version: str
    provider: str


@dataclass(frozen=True, slots=True)
class UpdateCommand:
    argv: tuple[str, ...]
    display: str


@dataclass(frozen=True, slots=True)
class CommandResult:
    returncode: int
    output: str


@dataclass(frozen=True, slots=True)
class UninstallPlan:
    command: UpdateCommand | None = None
    paths: tuple[Path, ...] = ()
    # 값이 삭제한 경로를 가리키면 함께 제거할 사용자 환경 변수(Windows 전용).
    variables: tuple[str, ...] = ()
    # 삭제 전에 실행할 정리 명령(실행 중인 데몬 종료 등). 실패해도 삭제는 계속함.
    prepare: UpdateCommand | None = None
    # 앱이 처리하지 않는 수동 정리 안내. 삭제 확인 창과 삭제 완료 후 로그에 표시함.
    notes: tuple[str, ...] = ()

    @property
    def display(self) -> str:
        lines = [self.prepare.display] if self.prepare else []
        lines += [self.command.display] if self.command else []
        if self.paths:
            lines.append(tr("Delete: ", "삭제: ") + ", ".join(map(str, self.paths)))
            if sys.platform == "win32":
                lines.append(tr("Clean up: user PATH entries pointing to deleted paths", "정리: 삭제한 경로를 가리키는 사용자 PATH 항목")
                             + "".join(f", {name}" for name in self.variables))
        return "\n".join(lines) if lines else tr("No installed program", "설치된 프로그램 없음")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def _json_string(path: Path, key: str) -> str:
    text = _read(path)
    match = re.search(rf'"{re.escape(key)}"\s*:\s*"([^"]*)"', text)
    return match.group(1) if match else ""


def _json_dependency(path: Path, package: str) -> bool:
    """package.json의 dependencies 또는 devDependencies에 패키지가 등록되어 있는지 여부."""
    try:
        manifest = json.loads(_read(path))
    except json.JSONDecodeError:
        return False
    if not isinstance(manifest, dict):
        return False
    return any(
        isinstance(section := manifest.get(key), dict) and package in section
        for key in ("dependencies", "devDependencies")
    )


def _guessed(name: str) -> str:
    return tr(f"{name} (guessed from auth)", f"{name} (인증 기반 추정)")


def _auto_selected(names: Sequence[str]) -> str:
    return tr(f"auto (auth candidates: {','.join(names)})", f"자동 선택 (인증 후보: {','.join(names)})")


def _recently_used(provider: str) -> str:
    return tr(f"{provider} (recently used)", f"{provider} (최근 사용)")


def _provider_of(reference: str) -> str:
    return reference.partition("/")[0]


def _model_provider(reference: str) -> str:
    head, separator, tail = reference.partition("/")
    return head if separator and head and tail else ""


def _claude(home: Path, env: Mapping[str, str]) -> str:
    source = "\n".join(f"{key}={value}" for key, value in env.items())
    source += "\n" + _read(home / ".claude/settings.json")
    variants = (
        ("CLAUDE_CODE_USE_BEDROCK", "anthropic (AWS Bedrock)"),
        ("CLAUDE_CODE_USE_VERTEX", "anthropic (Google Vertex AI)"),
        ("CLAUDE_CODE_USE_FOUNDRY", "anthropic (Azure AI Foundry)"),
    )
    for variable, provider in variants:
        if re.search(rf'{variable}["=: ]+[\"]?(?:1|true)', source, re.IGNORECASE):
            return provider
    match = re.search(r'ANTHROPIC_BASE_URL["=: ]+[\"]?([^" ,\n]+)', source)
    return tr(f"anthropic compatible ({match.group(1)})", f"anthropic 호환 ({match.group(1)})") if match else "anthropic"


def _codex(home: Path, env: Mapping[str, str]) -> str:
    del env
    match = re.search(
        r'^model_provider\s*=\s*"([^"]*)"',
        _read(home / ".codex/config.toml"),
        re.MULTILINE,
    )
    if match:
        return match.group(1)
    mode = _json_string(home / ".codex/auth.json", "auth_mode")
    return {
        "chatgpt": tr("openai (ChatGPT login)", "openai (ChatGPT 로그인)"),
        "apikey": "openai (API key)",
        "": tr("openai (not logged in)", "openai (미로그인)"),
    }.get(mode, f"openai ({mode})")


def _commandcode(home: Path, env: Mapping[str, str]) -> str:
    del env
    config = home / ".commandcode/config.json"
    provider = _json_string(config, "provider") or _json_string(config, "modelProvider")
    return provider or _model_provider(_json_string(config, "model")) or "unknown"


def _fixed(value: str) -> ProviderProbe:
    def probe(home: Path, env: Mapping[str, str]) -> str:
        del home, env
        return value

    return probe


def _opencode_like(
    folder: str,
    filenames: tuple[str, ...],
    *,
    require_qualified_model: bool = False,
) -> ProviderProbe:
    def probe(home: Path, env: Mapping[str, str]) -> str:
        for filename in filenames:
            reference = _json_string(home / folder / filename, "model")
            provider = _model_provider(reference) if require_qualified_model else _provider_of(reference)
            if provider:
                return provider
        state_home = Path(env.get("XDG_STATE_HOME", home / ".local/state"))
        provider = _json_string(state_home / folder.removeprefix(".config/") / "model.json", "providerID")
        return _recently_used(provider) if provider else "unknown"

    return probe


def _yaml_child(path: Path, section: str, child: str) -> str:
    in_section = False
    for line in _read(path).splitlines():
        if re.match(rf"^{re.escape(section)}:\s*$", line):
            in_section = True
            continue
        if in_section and line and not line[0].isspace():
            in_section = False
        match = re.match(rf"^\s+{re.escape(child)}:\s*(.*)$", line) if in_section else None
        if match:
            return match.group(1).strip()
    return ""


def _omp(home: Path, env: Mapping[str, str]) -> str:
    del env
    return _provider_of(_yaml_child(home / ".omp/agent/config.yml", "modelRoles", "default")) or "unknown"


def _pi(home: Path, env: Mapping[str, str]) -> str:
    del env
    provider = _json_string(home / ".pi/agent/settings.json", "defaultProvider")
    if provider:
        return provider
    try:
        auth = json.loads(_read(home / ".pi/agent/auth.json"))
        keys = list(auth) if isinstance(auth, dict) else []
    except json.JSONDecodeError:
        keys = []
    if len(keys) == 1:
        return _guessed(keys[0])
    if keys:
        return _auto_selected(keys)
    return "unknown"


def _crush(home: Path, env: Mapping[str, str]) -> str:
    if custom := env.get("CRUSH_GLOBAL_DATA"):
        data_root = Path(custom)
    elif xdg := env.get("XDG_DATA_HOME"):
        data_root = Path(xdg) / "crush"
    elif sys.platform == "win32":
        profile = Path(env.get("USERPROFILE") or home)
        data_root = Path(env.get("LOCALAPPDATA") or profile / "AppData/Local") / "crush"
    else:
        data_root = home / ".local/share/crush"
    text = _read(data_root / "crush.json").replace("\n", "")
    large = re.search(r'"large"\s*:\s*\{[^}]*\}', text)
    provider = re.search(r'"provider"\s*:\s*"([^"]*)"', large.group(0)) if large else None
    return provider.group(1) if provider else "unknown"


def _hermes_home(home: Path, env: Mapping[str, str] | None = None) -> Path:
    """Hermes 데이터 디렉터리.

    HERMES_HOME이 우선하며, 없으면 Windows는 %LOCALAPPDATA%\\hermes, 그 외는 ~/.hermes임.
    공식 설치 스크립트는 이 디렉터리 아래 hermes-agent에 소스, bin에 실행 런처를 설치함.
    구버전은 hermes-agent/venv/Scripts에 실행 파일을 설치함.
    """
    environment = os.environ if env is None else env
    custom = environment.get("HERMES_HOME", "").strip()
    if custom:
        return Path(custom)
    if sys.platform == "win32":
        return Path(environment.get("LOCALAPPDATA", str(home / "AppData/Local"))) / "hermes"
    return home / ".hermes"


def _hermes(home: Path, env: Mapping[str, str]) -> str:
    return _yaml_child(_hermes_home(home, env) / "config.yaml", "model", "provider") or "unknown"


def _omp_install_dir(home: Path, env: Mapping[str, str] | None = None) -> Path:
    """OMP 공식 설치 스크립트가 단일 바이너리를 두는 디렉터리.

    PI_INSTALL_DIR이 우선하며, 없으면 Windows는 %LOCALAPPDATA%\\omp, 그 외는 ~/.local/bin임.
    """
    environment = os.environ if env is None else env
    custom = environment.get("PI_INSTALL_DIR", "").strip()
    if custom:
        return Path(custom)
    if sys.platform == "win32":
        return Path(environment.get("LOCALAPPDATA", str(home / "AppData/Local"))) / "omp"
    return home / ".local/bin"


def _openclaw(home: Path, env: Mapping[str, str]) -> str:
    del env
    config = home / ".openclaw/openclaw.json"
    reference = _json_string(config, "primary") or _json_string(config, "model")
    return _provider_of(reference) or "unknown"


_HOME_VARIABLES = {
    "kimi": ("KIMI_CODE_HOME", ".kimi-code"),
    "qwen": ("QWEN_HOME", ".qwen"),
    "qoder": ("QODER_CONFIG_DIR", ".qoder"),
    "grok": ("GROK_HOME", ".grok"),
    "kiro": ("KIRO_HOME", ".kiro"),
    "vibe": ("VIBE_HOME", ".vibe"),
    "codebuddy": ("CODEBUDDY_CONFIG_DIR", ".codebuddy"),
    "ante": ("ANTE_HOME", ".ante"),
    "prime-agent": ("PRIME_AGENT_CODING_AGENT_DIR", ".prime/agent"),
    "jcode": ("JCODE_HOME", ".jcode"),
    "cline": ("CLINE_DIR", ".cline"),
}


def _agent_home(home: Path, env: Mapping[str, str], key: str) -> Path:
    variable, default = _HOME_VARIABLES[key]
    value = env.get(variable) or str(home / default)
    if value == "~" or value.startswith(("~/", "~\\")):
        return home / value[2:] if value != "~" else home
    return Path(value)


def _kimi(home: Path, env: Mapping[str, str]) -> str:
    try:
        config = tomllib.loads(_read(_agent_home(home, env, "kimi") / "config.toml"))
        model = config.get("models", {}).get(config.get("default_model", ""), {})
        provider = model.get("provider")
        return provider if isinstance(provider, str) and provider else "unknown"
    except (tomllib.TOMLDecodeError, AttributeError, TypeError):
        return "unknown"


def _qwen(home: Path, env: Mapping[str, str]) -> str:
    try:
        config = json.loads(_read(_agent_home(home, env, "qwen") / "settings.json"))
        provider = config.get("security", {}).get("auth", {}).get("selectedType")
    except (json.JSONDecodeError, AttributeError):
        return "unknown"
    if not isinstance(provider, str) or not provider:
        return "unknown"
    model = config.get("model")
    providers = config.get("modelProviders")
    if not isinstance(model, dict) or not isinstance(providers, dict):
        return provider
    selected_model = model.get("name")
    models = providers.get(provider)
    if not isinstance(selected_model, str) or not selected_model or not isinstance(models, list):
        return provider
    for entry in models:
        if not isinstance(entry, dict) or entry.get("id") != selected_model:
            continue
        name = entry.get("name")
        match = re.match(r"\[([^\[\]]+)\]", name) if isinstance(name, str) else None
        if match and (service := match.group(1).strip()):
            return f"{provider} ({service})"
        return provider
    return provider


def _qoder(home: Path, env: Mapping[str, str]) -> str:
    text = _read(_agent_home(home, env, "qoder") / "settings.json")
    if not text:
        return "qoder"
    try:
        config = json.loads(text)
        model = config.get("model", {}).get("name", "")
        if not isinstance(model, str):
            return "unknown"
        # 선택한 모델의 첫 경로 요소가 제공자이며 뒤쪽 모델 제작사와 구분함.
        if "/" in model:
            return _model_provider(model) or "unknown"
        return "qoder"
    except (json.JSONDecodeError, AttributeError):
        return "unknown"


def _grok(home: Path, env: Mapping[str, str]) -> str:
    """기본 모델이 사용자 정의 OpenAI 호환 엔드포인트를 쓰면 그 주소를, 아니면 xai를 표시함."""
    try:
        config = tomllib.loads(_read(_agent_home(home, env, "grok") / "config.toml"))
    except tomllib.TOMLDecodeError:
        return "unknown"
    models = config.get("models")
    default = models.get("default") if isinstance(models, dict) else None
    entries = config.get("model")
    entry = entries.get(default) if isinstance(entries, dict) and isinstance(default, str) else None
    base_url = entry.get("base_url") if isinstance(entry, dict) else None
    if not isinstance(base_url, str) or not base_url:
        base_url = env.get("GROK_MODELS_BASE_URL", "")
    return tr(f"openai compatible ({base_url})", f"openai 호환 ({base_url})") if base_url else "xai"


def _droid(home: Path, env: Mapping[str, str]) -> str:
    """BYOK 모델(custom:)은 customModels의 provider를, 그 외 Factory 제공 모델은 factory를 표시함."""
    del env
    text = _read(home / ".factory/settings.json")
    if not text:
        return "factory"
    try:
        settings = json.loads(text)
    except json.JSONDecodeError:
        return "unknown"
    if not isinstance(settings, dict):
        return "unknown"
    # /model이 저장하는 sessionDefaultSettings.model을 우선하고, 문서 예시의 최상위 model도 확인함.
    defaults = settings.get("sessionDefaultSettings")
    model = defaults.get("model") if isinstance(defaults, dict) else None
    if not isinstance(model, str) or not model:
        model = settings.get("model")
    if not isinstance(model, str) or not model.startswith("custom:"):
        return "factory"
    models = settings.get("customModels")
    for entry in models if isinstance(models, list) else ():
        if isinstance(entry, dict) and entry.get("id") == model:
            provider = entry.get("provider")
            return provider if isinstance(provider, str) and provider else "custom"
    return "custom"


def _goose_dirs(home: Path, env: Mapping[str, str]) -> tuple[Path, ...]:
    """Goose 설정, 데이터, 상태 디렉터리(첫 항목이 설정 디렉터리).

    GOOSE_PATH_ROOT(절대 경로)가 우선하며, Windows는 %APPDATA%\\Block\\goose와
    %LOCALAPPDATA%\\Block\\goose, 그 외(macOS 포함)는 절대 경로인 XDG 변수 또는 XDG 기본 경로를 사용함.
    """
    custom = env.get("GOOSE_PATH_ROOT", "")
    if custom and Path(custom).is_absolute():
        root = Path(custom)
        return root / "config", root / "data", root / "state"
    if sys.platform == "win32":
        roaming = Path(env.get("APPDATA") or str(home / "AppData/Roaming")) / "Block/goose"
        local = Path(env.get("LOCALAPPDATA") or str(home / "AppData/Local")) / "Block/goose"
        return roaming / "config", roaming, local

    def xdg(variable: str, default: str) -> Path:
        value = env.get(variable, "")
        return (Path(value) if value and Path(value).is_absolute() else home / default) / "goose"

    return xdg("XDG_CONFIG_HOME", ".config"), xdg("XDG_DATA_HOME", ".local/share"), xdg("XDG_STATE_HOME", ".local/state")


def _yaml_value(path: Path, key: str) -> str:
    """YAML 최상위 스칼라 값. 따옴표와 줄 끝 주석은 제거함."""
    for line in _read(path).splitlines():
        match = re.match(rf"^{re.escape(key)}:\s*(.*)$", line)
        if match:
            return re.sub(r"\s+#.*$", "", match.group(1)).strip().strip("'\"")
    return ""


def _goose(home: Path, env: Mapping[str, str]) -> str:
    # 우선순위는 GOOSE_PROVIDER 환경 변수, active_provider, 레거시 최상위 GOOSE_PROVIDER 순임.
    if provider := env.get("GOOSE_PROVIDER", "").strip():
        return provider
    config = _goose_dirs(home, env)[0] / "config.yaml"
    return _yaml_value(config, "active_provider") or _yaml_value(config, "GOOSE_PROVIDER") or "unknown"


def _vibe(home: Path, env: Mapping[str, str]) -> str:
    """active_model과 이름 또는 별칭이 같은 모델의 provider. 설정에 없는 기본 모델과 카탈로그 모델은 mistral로 표시함."""
    try:
        config = tomllib.loads(_read(_agent_home(home, env, "vibe") / "config.toml"))
    except tomllib.TOMLDecodeError:
        return "unknown"
    active = env.get("VIBE_ACTIVE_MODEL") or config.get("active_model")
    if not isinstance(active, str) or not active:
        return "mistral"
    models = config.get("models")
    # [[models]] 배열과 [models.<별칭>] 테이블 형식을 모두 허용함.
    entries = (list(models.items()) if isinstance(models, dict)
               else [(None, item) for item in models] if isinstance(models, list) else [])
    for alias, entry in entries:
        if isinstance(entry, dict) and active in (alias, entry.get("alias"), entry.get("name")):
            provider = entry.get("provider")
            return provider if isinstance(provider, str) and provider else "mistral"
    return "mistral"


def _codebuddy(home: Path, env: Mapping[str, str]) -> str:
    """사용자 정의 모델은 models.json의 vendor를, 그 외는 접속 환경(CODEBUDDY_INTERNET_ENVIRONMENT)을 표시함."""
    root = _agent_home(home, env, "codebuddy")
    text = _read(root / "settings.json")
    try:
        settings = json.loads(text) if text else {}
    except json.JSONDecodeError:
        return "unknown"
    if not isinstance(settings, dict):
        return "unknown"
    model = env.get("CODEBUDDY_MODEL") or settings.get("model")
    if isinstance(model, str) and model:
        try:
            custom = json.loads(_read(root / "models.json") or "{}")
        except json.JSONDecodeError:
            custom = {}
        models = custom.get("models") if isinstance(custom, dict) else None
        for entry in models if isinstance(models, list) else ():
            if isinstance(entry, dict) and entry.get("id") == model:
                vendor = entry.get("vendor")
                if isinstance(vendor, str) and vendor:
                    return vendor
    variables = settings.get("env")
    site = env.get("CODEBUDDY_INTERNET_ENVIRONMENT") or (
        variables.get("CODEBUDDY_INTERNET_ENVIRONMENT") if isinstance(variables, dict) else None
    )
    return f"codebuddy ({site})" if isinstance(site, str) and site else "codebuddy"


def _mimo_dirs(home: Path, env: Mapping[str, str]) -> tuple[Path, ...]:
    """MiMo Code 설정, 데이터, 상태, 캐시 디렉터리(첫 항목이 설정 디렉터리).

    MIMOCODE_HOME(절대 경로)이 우선하며, Windows와 macOS도 XDG 변수 또는 XDG 기본 경로를 사용함.
    """
    custom = env.get("MIMOCODE_HOME", "")
    if custom and Path(custom).is_absolute():
        return tuple(Path(custom) / name for name in ("config", "data", "state", "cache"))
    return tuple(
        Path(env.get(variable) or str(home / default)) / "mimocode"
        for variable, default in (
            ("XDG_CONFIG_HOME", ".config"), ("XDG_DATA_HOME", ".local/share"),
            ("XDG_STATE_HOME", ".local/state"), ("XDG_CACHE_HOME", ".cache"),
        )
    )


def _mimo(home: Path, env: Mapping[str, str]) -> str:
    config, _, state, _ = _mimo_dirs(home, env)
    # 전역 설정은 config.json, mimocode.json, mimocode.jsonc 순으로 병합되어 뒤 파일이 우선함.
    for filename in ("mimocode.jsonc", "mimocode.json", "config.json"):
        if provider := _model_provider(_json_string(config / filename, "model")):
            return provider
    provider = _json_string(state / "model.json", "providerID")
    return _recently_used(provider) if provider else "unknown"


def _ante(home: Path, env: Mapping[str, str]) -> str:
    root = _agent_home(home, env, "ante")
    profile = env.get("ANTE_PROFILE", "").strip()
    settings_path = root / f"{profile}.settings.json" if profile else root / "settings.json"
    if profile and not settings_path.is_file():
        settings_path = root / "settings.json"
    text = _read(settings_path)
    if text:
        try:
            settings = json.loads(text)
        except json.JSONDecodeError:
            return "unknown"
        if not isinstance(settings, dict):
            return "unknown"
        provider = settings.get("provider")
        if isinstance(provider, str) and provider.strip():
            return provider.strip()
    credentials: list[str] = []
    for kind in ("oauth", "secret"):
        directory = root / "auth/credentials" / kind
        if directory.is_dir():
            for entry in sorted(directory.iterdir()):
                if entry.is_file() and entry.stem and entry.stem not in credentials:
                    credentials.append(entry.stem)
    if len(credentials) == 1:
        return _guessed(credentials[0])
    if credentials:
        return _auto_selected(credentials)
    return "unknown"


def _prime_agent(home: Path, env: Mapping[str, str]) -> str:
    if provider := env.get("PRIME_AGENT_MODEL_PROVIDER", "").strip():
        return provider
    root = _agent_home(home, env, "prime-agent")
    text = _read(root / "settings.json")
    if text:
        try:
            settings = json.loads(text)
        except json.JSONDecodeError:
            return "unknown"
        if not isinstance(settings, dict):
            return "unknown"
        provider = settings.get("defaultProvider")
        if isinstance(provider, str) and provider.strip():
            return provider.strip()
    try:
        auth = json.loads(_read(root / "auth.json"))
        keys = [
            key for key in auth
            if isinstance(key, str) and key not in ("serper", "eco") and not key.startswith("mcp:")
        ] if isinstance(auth, dict) else []
    except json.JSONDecodeError:
        keys = []
    if len(keys) == 1:
        return _guessed(keys[0])
    if keys:
        return _auto_selected(keys)
    return "unknown"


def _jcode_app_config_dir(home: Path, env: Mapping[str, str]) -> Path:
    if env.get("JCODE_HOME"):
        return _agent_home(home, env, "jcode") / "config/jcode"
    if sys.platform == "win32":
        return Path(env.get("APPDATA") or str(home / "AppData/Roaming")) / "jcode"
    if sys.platform == "darwin":
        return home / "Library/Application Support/jcode"
    xdg = env.get("XDG_CONFIG_HOME", "")
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else home / ".config"
    return base / "jcode"


def _jcode_builds_dir(home: Path, env: Mapping[str, str]) -> Path:
    if env.get("JCODE_HOME"):
        return _agent_home(home, env, "jcode") / "builds"
    if sys.platform == "win32":
        return Path(env.get("LOCALAPPDATA") or str(home / "AppData/Local")) / "jcode/builds"
    return home / ".jcode/builds"


def _jcode(home: Path, env: Mapping[str, str]) -> str:
    if env.get("JCODE_INITIAL_PROVIDER_EXPLICIT") == "1":
        if active := env.get("JCODE_ACTIVE_PROVIDER", "").strip():
            return active
    if provider := env.get("JCODE_PROVIDER", "").strip():
        if provider.lower() != "auto":
            return provider
    root = _agent_home(home, env, "jcode")
    text = _read(root / "config.toml")
    config: dict = {}
    if text:
        try:
            loaded = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return "unknown"
        if isinstance(loaded, dict):
            config = loaded
    section = config.get("provider")
    if isinstance(section, dict):
        default_provider = section.get("default_provider")
        if isinstance(default_provider, str) and default_provider.strip() and default_provider.strip().lower() != "auto":
            return default_provider.strip()
    model = env.get("JCODE_MODEL", "").strip()
    if not model and isinstance(section, dict):
        raw_model = section.get("default_model")
        model = raw_model.strip() if isinstance(raw_model, str) else ""
    if model:
        prefix, sep, tail = model.partition(":")
        if sep and prefix.strip() and tail.strip():
            return prefix.strip()
    found: list[str] = []
    for filename, name in (
        ("auth.json", "claude"),
        ("openai-auth.json", "openai"),
        ("antigravity_oauth.json", "antigravity"),
        ("gemini_oauth.json", "gemini"),
    ):
        if (root / filename).is_file() and name not in found:
            found.append(name)
    app_config = _jcode_app_config_dir(home, env)
    if app_config.is_dir():
        for entry in sorted(app_config.glob("*.env")):
            if entry.is_file() and entry.stem and entry.stem not in found:
                found.append(entry.stem)
    if len(found) == 1:
        return _guessed(found[0])
    if found:
        return _auto_selected(found)
    return "unknown"


def _cline_data_dir(home: Path, env: Mapping[str, str]) -> Path:
    value = env.get("CLINE_DATA_DIR", "")
    if not value:
        return _agent_home(home, env, "cline") / "data"
    if value == "~" or value.startswith(("~/", "~\\")):
        return home / value[2:] if value != "~" else home
    return Path(value)


def _cline(home: Path, env: Mapping[str, str]) -> str:
    text = _read(_cline_data_dir(home, env) / "settings/providers.json")
    if not text:
        return "unknown"
    try:
        settings = json.loads(text)
    except json.JSONDecodeError:
        return "unknown"
    if not isinstance(settings, dict):
        return "unknown"
    provider = settings.get("lastUsedProvider")
    if isinstance(provider, str) and provider.strip():
        return provider.strip()
    providers = settings.get("providers")
    keys = [key for key in providers if isinstance(key, str) and key] if isinstance(providers, dict) else []
    if len(keys) == 1:
        return _guessed(keys[0])
    if keys:
        return _auto_selected(keys)
    return "unknown"


def _ori(home: Path, env: Mapping[str, str]) -> str:
    """Ori는 OpenRouter 전용이며, 사용자 정의 엔드포인트나 리전이 지정되면 함께 표시함."""
    config: dict = {}
    if text := _read(home / ".ori/config.json"):
        try:
            loaded = json.loads(text)
            if isinstance(loaded, dict):
                config = loaded
        except json.JSONDecodeError:
            pass
    config_env = config.get("env") if isinstance(config.get("env"), dict) else {}
    for candidate in (
        env.get("ORI_OPENROUTER_BASE_URL"),
        env.get("ORI_OPENROUTER_ENDPOINT"),
        config_env.get("ORI_OPENROUTER_BASE_URL"),
        config_env.get("ORI_OPENROUTER_ENDPOINT"),
        config.get("endpoint"),
    ):
        if isinstance(candidate, str) and candidate.strip():
            return f"openrouter ({candidate.strip()})"
    for candidate in (
        env.get("ORI_OPENROUTER_REGION"),
        config_env.get("ORI_OPENROUTER_REGION"),
        config.get("region"),
    ):
        if isinstance(candidate, str) and (region := candidate.strip().lower()) in ("global", "us", "eu"):
            return f"openrouter ({region})" if region != "global" else "openrouter"
    return "openrouter"


AGENTS: tuple[AgentSpec, ...] = (
    AgentSpec("claude", "Claude", ("claude",), ".claude", _claude, update_args=("update",)),
    AgentSpec("codex", "Codex CLI", ("codex",), ".codex", _codex),
    AgentSpec(
        "commandcode", "Command Code", ("command-code", "commandcode", "cmdc"),
        ".commandcode", _commandcode, update_args=("update",),
    ),
    AgentSpec("copilot", "Copilot CLI", ("copilot",), ".copilot", _fixed("github-copilot"), update_args=("update",)),
    AgentSpec("opencode", "OpenCode", ("opencode",), ".config/opencode", _opencode_like(".config/opencode", ("opencode.jsonc", "opencode.json")), update_args=("upgrade",)),
    AgentSpec("kilo", "Kilo", ("kilo",), ".config/kilo", _opencode_like(".config/kilo", ("kilo.jsonc", "kilo.json"), require_qualified_model=True), update_args=("upgrade",)),
    AgentSpec("omp", "OMP", ("omp",), ".omp", _omp, update_args=("update",)),
    AgentSpec("pi", "Pi", ("pi",), ".pi", _pi, update_args=("update", "--self")),
    AgentSpec("pi-bolt", "Pi-Bolt", ("pi-bolt",), ".pi", _pi, update_args=("update",)),
    AgentSpec("antigravity", "Antigravity", ("agy",), ".gemini", _fixed("google")),
    AgentSpec("crush", "Crush", ("crush",), ".config/crush", _crush),
    AgentSpec("hermes", "Hermes", ("hermes",), ".hermes", _hermes, update_args=("update", "--yes")),
    AgentSpec("openclaw", "OpenClaw", ("openclaw",), ".openclaw", _openclaw, update_args=("update", "--yes")),
    AgentSpec("kimi", "Kimi Code", ("kimi",), ".kimi-code", _kimi, update_args=("upgrade", "--yes")),
    AgentSpec("qwen", "Qwen Code", ("qwen",), ".qwen", _qwen, update_args=("update",)),
    AgentSpec("qoder", "Qoder CLI", ("qodercli",), ".qoder", _qoder, update_args=("update",)),
    AgentSpec("grok", "Grok Build", ("grok",), ".grok", _grok, update_args=("update",)),
    AgentSpec("droid", "Droid", ("droid",), ".factory", _droid, update_args=("update",)),
    AgentSpec("kiro", "Kiro CLI", ("kiro-cli",), ".kiro", _fixed("kiro"), update_args=("update",)),
    AgentSpec("goose", "Goose", ("goose",), ".config/goose", _goose, update_args=("update",)),
    AgentSpec("vibe", "Mistral Vibe", ("vibe",), ".vibe", _vibe),
    AgentSpec("codebuddy", "CodeBuddy Code", ("codebuddy", "cbc"), ".codebuddy", _codebuddy, update_args=("update",)),
    AgentSpec("mimo", "MiMo Code", ("mimo",), ".config/mimocode", _mimo, update_args=("upgrade",)),
    AgentSpec("ante", "Ante", ("ante",), ".ante", _ante, update_args=("update",)),
    AgentSpec("prime-agent", "Prime Agent", ("prime-agent",), ".prime/agent", _prime_agent, update_args=("update",)),
    AgentSpec("jcode", "jcode", ("jcode",), ".jcode", _jcode, update_args=("update",)),
    AgentSpec("cline", "Cline CLI", ("cline",), ".cline", _cline, update_args=("update",)),
    AgentSpec("ori", "Ori", ("ori",), ".ori", _ori, version_args=("--version", "--human"), update_args=("update",)),
)


def _scratch_directory() -> tempfile.TemporaryDirectory[str]:
    """외부 명령의 작업 디렉터리로 쓸 임시 디렉터리.

    일부 설치 스크립트(예: @charmland/crush의 npm 래퍼)는 현재 작업 디렉터리에
    임시 파일을 남기므로 프로젝트 디렉터리가 오염되지 않도록 격리하고 종료 후 정리함.
    """
    return tempfile.TemporaryDirectory(prefix="agentup-", ignore_cleanup_errors=True)


def _config_root(spec: AgentSpec, home: Path, env: Mapping[str, str] | None = None) -> Path:
    if spec.key in _HOME_VARIABLES:
        return _agent_home(home, os.environ if env is None else env, spec.key)
    if spec.key in ("goose", "mimo"):
        directories = _goose_dirs if spec.key == "goose" else _mimo_dirs
        return directories(home, os.environ if env is None else env)[0]
    if spec.key == "hermes":
        return _hermes_home(home, env)
    return home / spec.config_root


_TERMINAL_ESCAPE = re.compile(
    # OSC(창 제목·하이퍼링크 등), CSI(색상·커서 등), 그 외 ESC 시퀀스.
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|\x1b[ -/]*[@-~]"
)


def _version(
    executable: Path,
    args: Sequence[str],
    cwd: Path | str | None = None,
    *,
    private_temp: bool = False,
    extra_env: Mapping[str, str] | None = None,
) -> str:
    environment = {**os.environ, "NO_COLOR": "1", "PYTHONIOENCODING": "utf-8"}
    if extra_env:
        environment.update(extra_env)
    temporary = tempfile.TemporaryDirectory(prefix="agentup-", ignore_cleanup_errors=True) if private_temp else None
    if temporary is not None:
        # MiMo Code(Bun 단일 실행 파일)는 실행할 때마다 내장 네이티브 라이브러리를 임시 디렉터리에 풀고 지우지
        # 않으므로, 조회 전용 임시 디렉터리를 지정하고 조회 후 삭제함. Bun은 BUN_TMPDIR, TMPDIR 순으로 사용함.
        environment.update(TMPDIR=temporary.name, BUN_TMPDIR=temporary.name)
    try:
        result = subprocess.run(
            [str(executable), *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, timeout=60, check=False, cwd=cwd,
            env=environment,
        )
    except (OSError, subprocess.TimeoutExpired):
        return version_failed()
    finally:
        if temporary is not None:
            temporary.cleanup()
    if result.returncode:
        return version_failed()
    # NO_COLOR를 무시하는 CLI도 있으므로 표시 전에 터미널 제어문자를 제거함.
    output = _TERMINAL_ESCAPE.sub("", result.stdout + "\n" + result.stderr)
    output = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", output)
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return lines[0][:80] if lines else version_failed()


def _windows_drive_path(path: Path) -> bool:
    """WSL의 Windows 드라이브 경로와 해당 경로를 가리키는 링크 여부."""
    resolved = path.resolve()
    if re.match(r"^/mnt/[a-zA-Z](?:/|$)", str(resolved)):
        return True
    # 사용자 지정 마운트 위치도 drvfs 마운트 정보를 통해 확인함.
    for line in _read(Path("/proc/mounts")).splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        if fields[2] != "drvfs" and not (fields[2] == "9p" and "aname=drvfs" in fields[3]):
            continue
        mount = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[1])
        if resolved.is_relative_to(mount):
            return True
    return False


def _which(binary: str, path: str | None = None) -> str | None:
    """WSL에서는 Windows 드라이브의 명령을 제외하고 실행 파일을 검색함."""
    if sys.platform != "linux" or "microsoft" not in platform.release().lower():
        return shutil.which(binary) if path is None else shutil.which(binary, path=path)
    search_path = os.environ.get("PATH", os.defpath) if path is None else path
    for directory in search_path.split(os.pathsep):
        if _windows_drive_path(Path(directory)):
            continue
        found = shutil.which(binary, path=directory)
        if found and not _windows_drive_path(Path(found)):
            return found
    return None


def _installer_candidates(key: str, home: Path, env: Mapping[str, str]) -> tuple[Path, ...]:
    """PATH에서 찾지 못했을 때 확인할 공식 설치기의 기본 실행 파일 위치."""
    windows = sys.platform == "win32"
    suffix = ".exe" if windows else ""
    local = Path(env.get("LOCALAPPDATA", str(home / "AppData/Local")))
    if key == "grok":
        return (Path(env.get("GROK_BIN_DIR") or str(home / ".grok/bin")) / f"grok{suffix}",)
    if key == "droid":
        return ((home / "bin/droid.exe") if windows else (home / ".local/bin/droid"),)
    if key == "kiro":
        return ((local / "Kiro-Cli/kiro-cli.exe") if windows else (home / ".local/bin/kiro-cli"),)
    if key == "goose":
        return (Path(env.get("GOOSE_BIN_DIR") or str(home / ".local/bin")) / f"goose{suffix}",)
    if key == "vibe":
        # uv tool 실행 파일 위치의 우선순위는 UV_TOOL_BIN_DIR, XDG_BIN_HOME, ~/.local/bin 순임.
        directory = env.get("UV_TOOL_BIN_DIR") or env.get("XDG_BIN_HOME") or str(home / ".local/bin")
        return (Path(directory) / f"vibe{suffix}",)
    if key == "codebuddy":
        return ((local / "codebuddy/bin/codebuddy.exe") if windows else (home / ".local/bin/codebuddy"),)
    if key == "mimo":
        directory = (env.get("MIMOCODE_INSTALL_DIR") if windows else None) or str(home / ".mimocode/bin")
        return (Path(directory) / f"mimo{suffix}",)
    if key == "ante":
        if windows:
            return ()
        return (Path(env.get("ANTE_INSTALL_DIR") or str(home / ".ante/bin")) / "ante",)
    if key == "prime-agent":
        prefix = Path(env.get("PRIME_AGENT_RUST_PREFIX") or str(home / ".local"))
        if windows:
            return (prefix / "bin/prime-agent.cmd", prefix / "share/prime-agent/prime-agent.exe")
        return (prefix / "bin/prime-agent",)
    if key == "jcode":
        items: list[Path] = []
        if custom := env.get("JCODE_INSTALL_DIR"):
            items.append(Path(custom) / f"jcode{suffix}")
        if env.get("JCODE_HOME"):
            items.append(_agent_home(home, env, "jcode") / "bin" / f"jcode{suffix}")
        items.append((local / "jcode/bin/jcode.exe") if windows else (home / ".local/bin/jcode"))
        return tuple(dict.fromkeys(items))
    if key == "ori":
        items = []
        if custom := env.get("ORI_INSTALL_DIR", "").strip():
            items.append(Path(custom) / f"ori{suffix}")
        items.append(home / ".local/bin" / f"ori{suffix}")
        return tuple(dict.fromkeys(items))
    return ()


def scan_agent(
    spec: AgentSpec,
    *,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
    path: str | None = None,
    cwd: Path | str | None = None,
) -> AgentStatus:
    environment = os.environ if env is None else env
    base = Path(environment.get("HOME", Path.home())) if home is None else home
    search_path = environment.get("PATH") if path is None else path
    found = None
    for binary in spec.binaries:
        found = _which(binary, path=search_path)
        if found:
            break
    executable = Path(found) if found else None
    config_root = _config_root(spec, base, environment)
    if executable is None and spec.key in ("kimi", "qwen", "qoder"):
        suffix = ".exe" if sys.platform == "win32" else ""
        if spec.key == "kimi":
            directory = Path(environment.get("KIMI_INSTALL_DIR") or str(base / ".kimi-code")) / "bin"
            candidates = (directory / f"kimi{suffix}",)
        elif spec.key == "qwen":
            default = (Path(environment.get("LOCALAPPDATA", str(base / "AppData/Local"))) / "qwen-code"
                       if sys.platform == "win32" else base / ".local")
            root = Path(environment.get("QWEN_INSTALL_ROOT") or str(default))
            directory = Path(environment.get("QWEN_INSTALL_BIN_DIR") or str(root / "bin"))
            candidates = (directory / ("qwen.cmd" if sys.platform == "win32" else "qwen"),)
        else:
            candidates = (base / ".local/bin" / f"qodercli{suffix}",)
            if sys.platform == "win32":
                # 공식 설치기가 PATH 등록에 실패해도 고정 진입점으로 설치를 확인함.
                candidates += (base / ".qoder/bin/qodercli/qodercli.exe",)
        executable = next((item for item in candidates if item.is_file()
                           and (sys.platform == "win32" or os.access(item, os.X_OK))), None)
    if executable is None:
        # 공식 설치기가 셸 설정이나 사용자 PATH에 등록한 설치 위치는 새 터미널을 열기 전에도 직접 확인함.
        executable = next((item for item in _installer_candidates(spec.key, base, environment) if item.is_file()
                           and (sys.platform == "win32" or os.access(item, os.X_OK))), None)
    if executable is None and sys.platform == "win32":
        # 설치 자식 프로세스가 등록한 PATH는 부모 터미널을 통해 재실행해도 오래된 값일 수 있음.
        # Hermes는 최신 설치의 bin 런처와 구버전 venv 진입점을, OMP는 공식 설치 위치를 직접 확인함.
        candidates: tuple[Path, ...] = ()
        if spec.key == "hermes":
            candidates = (
                config_root / "bin/hermes.exe",
                config_root / "bin/hermes.cmd",
                config_root / "hermes-agent/venv/Scripts/hermes.exe",
            )
        elif spec.key == "antigravity":
            candidates = (Path(environment.get("LOCALAPPDATA", str(base / "AppData/Local"))) / "agy/bin/agy.exe",)
        elif spec.key == "omp":
            candidates = (_omp_install_dir(base, environment) / "omp.exe",)
        elif spec.key == "pi-bolt":
            root = Path(environment.get("PIBOLT_INSTALL") or str(base / ".pi-bolt"))
            variant = environment.get("PIBOLT_VARIANT") or "x64"
            variants = tuple(dict.fromkeys((variant, "x64", "x64-baseline", "x64-jit")))
            candidates = tuple(root / f"pi-bolt-win32-{item}/pi-bolt.exe" for item in variants)
        executable = next((candidate for candidate in candidates if candidate.is_file()), None)
    if executable is None and spec.key == "antigravity" and sys.platform != "win32":
        candidate = base / ".local/bin/agy"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            executable = candidate
    provider = spec.provider_probe(base, environment) if executable or config_root.is_dir() else "-"
    if executable:
        # 버전 조회도 홈 디렉터리(기본) 또는 지정한 디렉터리에서 실행하여 프로젝트 디렉터리 오염을 막음.
        version_executable = executable
        if spec.key == "pi-bolt" and sys.platform != "win32":
            resolved = executable.resolve()
            launcher = resolved.with_name("pi-bolt")
            # postinstall이 생략된 npm 패키지의 .exe placeholder에는 shebang이 없으므로 정상 셸 런처를 사용함.
            if (resolved.name == "pi-bolt.exe" and launcher.is_file()
                    and _json_string(resolved.parent.parent / "package.json", "name") == "pi-bolt"):
                version_executable = launcher
        options: dict[str, object] = {}
        if spec.key == "mimo":
            options["private_temp"] = True
        elif spec.key == "ori":
            # 버전 조회 중 백그라운드 업데이트 확인을 생략함.
            options["extra_env"] = {"ORI_NO_UPDATE_CHECK": "1"}
        version = _version(version_executable, spec.version_args, base if cwd is None else cwd, **options)
        return AgentStatus(spec, StatusKind.INSTALLED, executable, version, provider)
    if config_root.is_dir():
        return AgentStatus(spec, StatusKind.CONFIG_ONLY, None, "-", provider)
    return AgentStatus(spec, StatusKind.MISSING, None, "-", "-")


async def scan_agents(specs: Sequence[AgentSpec] = AGENTS) -> list[AgentStatus]:
    with _scratch_directory() as scratch:
        return list(await asyncio.gather(*(asyncio.to_thread(scan_agent, spec, cwd=scratch) for spec in specs)))


def _tool(directory: Path, name: str) -> Path | None:
    """디렉터리의 패키지 관리자 실행 파일(Windows는 .exe 또는 .cmd).

    nvm-windows 등은 같은 디렉터리에 POSIX 셸 스크립트(npm)와 npm.cmd를 함께 두므로 Windows에서 실행
    가능한 .exe, .cmd를 먼저 찾음.
    """
    for candidate in (f"{name}.exe", f"{name}.cmd", name):
        path = directory / candidate
        if path.is_file():
            return path
    return None


def _bunx_target(executable: Path) -> Path | None:
    """Bun의 Windows shim이 가리키는 경로. shim이 아니면 None.

    Bun은 Windows에서 심볼릭 링크 대신 bin 디렉터리에 <이름>.exe shim을 두고, 같은 이름의 .bunx 파일에
    대상 경로(bin의 상위 디렉터리 기준 상대 경로, UTF-16, 큰따옴표로 끝남)를 기록함.
    """
    sidecar = executable.with_suffix(".bunx")
    if not sidecar.is_file():
        return None
    try:
        text = sidecar.read_bytes().decode("utf-16-le", errors="ignore")
    except OSError:
        return None
    target, quote, _ = text.partition('"')
    if not (quote and target):
        return None
    return Path(executable.parent.parent, *PureWindowsPath(target).parts).resolve()


def _shim_target(executable: Path) -> Path:
    """실행 파일이 가리키는 실제 경로. 심볼릭 링크 외에 Bun의 Windows shim도 따라감."""
    return _bunx_target(executable) or executable.resolve()


def _bun_shim_package(executable: Path) -> tuple[str, Path] | None:
    """Bun Windows shim이 가리키는 패키지 이름과 패키지 디렉터리."""
    target = _bunx_target(executable)
    if target is None or "node_modules" not in target.parts:
        return None
    parts = target.parts
    index = len(parts) - 1 - parts[::-1].index("node_modules")
    count = 2 if index + 1 < len(parts) and parts[index + 1].startswith("@") else 1
    names = parts[index + 1 : index + 1 + count]
    if len(names) < count:
        return None
    return "/".join(names), Path(*parts[: index + 1 + count])


def _bun_shims(executable: Path) -> tuple[Path, ...]:
    """같은 패키지를 가리키는 Bun Windows shim(.exe와 .bunx) 전체.

    bun remove --global은 Windows에서 패키지만 지우고 bin의 shim을 남기므로 함께 삭제함.
    """
    package = _bun_shim_package(executable)
    if package is None:
        return ()
    shims: list[Path] = []
    for sidecar in sorted(executable.parent.glob("*.bunx")):
        shim = sidecar.with_suffix(executable.suffix)
        if (shim == executable or _bun_shim_package(shim) == package) and shim.is_file():
            shims.extend((shim, sidecar))
    return tuple(shims)


def _package_update(executable: Path, packages: tuple[str, ...], *, uninstall: bool = False) -> UpdateCommand | None:
    resolved = _shim_target(executable)
    for root in resolved.parents:
        if root.parent.name not in ("node_modules", *{p.split("/")[0] for p in packages if p.startswith("@")}):
            continue
        package = _json_string(root / "package.json", "name")
        if package not in packages:
            continue
        modules = root.parent.parent if package.startswith("@") else root.parent
        if modules.name != "node_modules":
            continue
        # npm 전역 prefix를 고정하여 다른 Node 설치에 업데이트되는 문제 방지.
        if modules.parent.name == "lib":
            prefix = modules.parent.parent
            npm = _tool(prefix / "bin", "npm")
            if npm:
                argv = (str(npm), "uninstall" if uninstall else "install", "--global", "--prefix", str(prefix), package if uninstall else f"{package}@latest")
                return UpdateCommand(argv, " ".join(argv))
        if modules.parent.name == "global" and modules.parent.parent.name == "install":
            bun = _tool(modules.parent.parent.parent / "bin", "bun")
            if bun:
                argv = (str(bun), "remove" if uninstall else "add", "--global", package if uninstall else f"{package}@latest")
                return UpdateCommand(argv, " ".join(argv))
        # Bun은 전역 디렉터리(~/.bun/install/global)에 package.json이 없으면 상위 디렉터리에서 package.json을
        # 찾아 그곳(예: ~/package.json이 있는 홈 디렉터리)을 전역 프로젝트로 삼으므로, bun과 같은 bin 디렉터리에
        # 둔 전역 링크가 전역 프로젝트의 의존성으로 등록된 패키지를 가리키면 Bun 전역 설치로 판별함.
        bun = _tool(executable.parent, "bun")
        if bun and _json_dependency(modules.parent / "package.json", package):
            argv = (str(bun), "remove" if uninstall else "add", "--global", package if uninstall else f"{package}@latest")
            return UpdateCommand(argv, " ".join(argv))
    # Windows npm 전역 설치는 prefix 디렉터리에 <이름>.cmd shim과 node_modules를 두므로 shim 위치로 판별함.
    prefix = executable.parent
    for package in packages:
        if _json_string(prefix / "node_modules" / package / "package.json", "name") != package:
            continue
        npm = _tool(prefix, "npm") or (Path(found) if (found := _which("npm")) else None)
        if npm:
            argv = (str(npm), "uninstall" if uninstall else "install", "--global", "--prefix", str(prefix), package if uninstall else f"{package}@latest")
            return UpdateCommand(argv, " ".join(argv))
    for directory, flag in (("Cellar", "--formula"), ("Caskroom", "--cask")):
        if directory in resolved.parts:
            index = resolved.parts.index(directory)
            prefix = Path(*resolved.parts[:index])
            brew = prefix / "bin/brew"
            if brew.is_file() and len(resolved.parts) > index + 1:
                package = resolved.parts[index + 1]
                argv = (str(brew), "uninstall" if uninstall else "upgrade", flag, package)
                return UpdateCommand(argv, " ".join(argv))
    return None


PACKAGES = {
    "claude": "@anthropic-ai/claude-code",
    "codex": "@openai/codex",
    "commandcode": "command-code",
    "copilot": "@github/copilot",
    "opencode": "@opencode/cli",
    "kilo": "@kilocode/cli",
    "omp": "@oh-my-pi/pi-coding-agent",
    "pi": "@earendil-works/pi-coding-agent",
    "pi-bolt": "pi-bolt",
    "crush": "@charmland/crush",
    "openclaw": "openclaw",
    "kimi": "@moonshot-ai/kimi-code",
    "qwen": "@qwen-code/qwen-code",
    "qoder": "@qoder-ai/qodercli",
    "droid": "droid",
    "codebuddy": "@tencent-ai/codebuddy-code",
    "mimo": "@mimo-ai/cli",
    "cline": "cline",
}

# npm 패키지 이름이 바뀌었거나 같은 패키지의 별칭이 있는 도구는 모든 이름을 삭제 판별 대상으로 삼음.
_PACKAGE_ALIASES = {
    "opencode": ("opencode-ai",),
    "pi": ("@mariozechner/pi-coding-agent",),
    "droid": ("@factory/cli",),
}


def _package_names(key: str) -> tuple[str, ...]:
    package = PACKAGES.get(key)
    return (package, *_PACKAGE_ALIASES.get(key, ())) if package else ()


def _npm_install_options(package: str) -> tuple[str, ...]:
    if package not in (
        *_package_names("claude"), *_package_names("opencode"),
        *_package_names("pi-bolt"), *_package_names("openclaw"),
        *_package_names("droid"), *_package_names("mimo"), *_package_names("cline"),
    ):
        return ()
    options = (f"--allow-scripts={package}", "--ignore-scripts=false")
    # Claude, Cline은 플랫폼별 실행 파일을 optional 의존성으로 배포함.
    return (*options, "--include=optional") if package in (PACKAGES["claude"], PACKAGES["cline"]) else options


def _winget_package_directory(resolved: Path, packages: Path) -> str:
    """WinGet 패키지 루트 기준으로 실행 파일이 속한 <패키지 ID>_<원본 식별자> 디렉터리 이름."""
    canonical = packages.resolve()
    if resolved.is_relative_to(canonical):
        return resolved.relative_to(canonical).parts[0]
    if resolved.parent != (packages.parent / "Links").resolve() or not packages.is_dir():
        return ""
    # 자체 업데이트(copilot update 등)가 Links의 심볼릭 링크를 실제 파일로 바꾼 경우 패키지 디렉터리에서
    # 같은 이름의 실행 파일을 찾아 대응함. Windows 파일 이름은 대소문자를 구분하지 않으므로(copilot.EXE 등)
    # 이름을 소문자로 비교함.
    name = resolved.name.lower()
    matches = [
        entry.name for entry in packages.iterdir()
        if entry.is_dir() and any(child.name.lower() == name and child.is_file() for child in entry.iterdir())
    ]
    return matches[0] if len(matches) == 1 else ""


def _winget_uninstall(resolved: Path, base: Path) -> tuple[UninstallPlan | None, str]:
    """WinGet 이식 가능(portable) 패키지로 설치된 실행 파일의 삭제 계획.

    WinGet은 이식 가능 패키지를 패키지 루트 아래 <패키지 ID>_<원본 식별자> 디렉터리에 설치하고 Links 디렉터리에
    심볼릭 링크를 둠. 자체 업데이트(예: copilot update)로 파일이 바뀐 경우를 위해 --force를,
    백업 파일(.old)까지 지우기 위해 --purge를 사용함. Links에 실제 파일로 남은 실행 파일과 .old 백업은
    winget이 지우지 않으므로 함께 삭제함.
    """
    roots = (
        Path(os.environ.get("LOCALAPPDATA", str(base / "AppData/Local"))) / "Microsoft/WinGet/Packages",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "WinGet/Packages",
    )
    for root in roots:
        directory = _winget_package_directory(resolved, root)
        if not directory:
            continue
        identifier, separator, source = directory.partition("_")
        if not (identifier and separator and source):
            return None, ""
        winget = _which("winget")
        if not winget:
            return None, tr(f"WinGet package ({identifier}), but the winget command was not found.",
                            f"WinGet 패키지({identifier})이지만 winget 명령을 찾을 수 없습니다.")
        argv = (winget, "uninstall", "--id", identifier, "--exact", "--purge", "--force", "--disable-interactivity", "--accept-source-agreements")
        paths: tuple[Path, ...] = ()
        if resolved.parent == (root.parent / "Links").resolve() and not resolved.is_symlink():
            # 백업 이름(copilot.exe.old-<pid>-<time>)은 실행 파일 이름(copilot.EXE 등)과 대소문자가 다를 수 있음.
            prefix = f"{resolved.name.lower()}.old"
            backups = sorted(child for child in resolved.parent.iterdir() if child.name.lower().startswith(prefix) and child.is_file())
            paths = (resolved, *backups)
        return UninstallPlan(UpdateCommand(argv, " ".join(argv)), paths=paths), ""
    return None, ""


def _codex_packages(home: Path | None = None) -> Path:
    """Codex 공식 설치 스크립트가 standalone·app-server-daemon 패키지를 두는 디렉터리."""
    base = Path.home() if home is None else home
    return Path(os.environ.get("CODEX_HOME", str(base / ".codex"))) / "packages"


VIBE_PACKAGE = "mistral-vibe"


def _uv_tool_receipt(executable: Path, home: Path) -> Path | None:
    """실행 파일이 uv tool로 설치한 mistral-vibe의 진입점이면 해당 도구 환경의 uv-receipt.toml.

    Unix는 실행 파일 디렉터리에 도구 환경을 가리키는 심볼릭 링크를 두고, Windows는 복사본을 두므로
    도구 디렉터리(UV_TOOL_DIR, Windows %APPDATA%\\uv\\data\\tools, 그 외 XDG 데이터 경로의 uv/tools)의
    receipt에 기록된 진입점 경로와 비교함.
    """
    resolved = executable.resolve()
    if resolved.parent.name in ("bin", "Scripts") and resolved.parent.parent.name == VIBE_PACKAGE:
        receipt = resolved.parent.parent / "uv-receipt.toml"
        if receipt.is_file():
            return receipt
    if custom := os.environ.get("UV_TOOL_DIR"):
        tools = Path(custom)
    elif sys.platform == "win32":
        tools = Path(os.environ.get("APPDATA") or str(home / "AppData/Roaming")) / "uv/data/tools"
    else:
        tools = Path(os.environ.get("XDG_DATA_HOME") or str(home / ".local/share")) / "uv/tools"
    receipt = tools / VIBE_PACKAGE / "uv-receipt.toml"
    try:
        tool = tomllib.loads(_read(receipt)).get("tool")
    except tomllib.TOMLDecodeError:
        return None
    entries = tool.get("entrypoints") if isinstance(tool, dict) else None
    target = os.path.normcase(str(executable.parent.resolve() / executable.name))
    for entry in entries if isinstance(entries, list) else ():
        path = entry.get("install-path") if isinstance(entry, dict) else None
        if isinstance(path, str) and path and os.path.normcase(str(Path(path).parent.resolve() / Path(path).name)) == target:
            return receipt
    return None


def _uv_tool_command(executable: Path, action: str) -> tuple[UpdateCommand | None, str]:
    uv = _which("uv") or _tool(executable.parent, "uv")
    if not uv:
        return None, tr("uv is required to manage Mistral Vibe installed with uv tool.",
                        "uv tool로 설치된 Mistral Vibe를 관리하려면 uv가 필요합니다.")
    argv = (str(uv), "tool", action, VIBE_PACKAGE)
    return UpdateCommand(argv, " ".join(argv)), ""


_QWEN_WINDOWS_INSTALLER ="https://qwen-code-assets.oss-cn-hangzhou.aliyuncs.com/installation/install-qwen-standalone.ps1"


def _qwen_windows_command(script: str) -> tuple[UpdateCommand | None, str]:
    shell = _which("powershell")
    if not shell:
        return None, tr("Windows PowerShell is required to install / update Qwen Code.",
                        "Qwen Code 설치 / 업데이트에는 Windows PowerShell이 필요합니다.")
    # Qwen이 내부에서 호출하는 PowerShell 5.1에 PowerShell 7 모듈이 상속되지 않도록 분리함.
    script = (
        "$ErrorActionPreference = 'Stop'; $global:LASTEXITCODE = 0; "
        '$env:PSModulePath = "$PSHOME\\Modules"; '
        f"{script}; exit $LASTEXITCODE"
    )
    return UpdateCommand((shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script), script), ""


def _qwen_windows_update(executable: Path, root: Path) -> tuple[UpdateCommand | None, str]:
    # 자체 updater의 종료 후 교체 대기를 피하고 공식 설치기로 기존 설치 경로를 갱신함.
    # 번들 내부 런처를 발견한 경우 외부 bin에 wrapper를 두어 자기 자신을 호출하지 않도록 함.
    bin_dir = root.parent / "bin" if executable.resolve().is_relative_to(root.resolve()) else executable.parent
    script = (
        "$version = (irm 'https://registry.npmjs.org/@qwen-code/qwen-code/latest' -TimeoutSec 30).version; "
        "if ($version -notmatch '^[0-9]+\\.[0-9]+\\.[0-9]+$') { throw 'Invalid Qwen Code release version' }; "
    )
    current = _json_string(root / "manifest.json", "version")
    if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", current):
        script += (
            f"if ([version]$version -le [version]'{current}') {{ "
            f"Write-Output 'Qwen Code {current} is up to date!'; exit 0 }}; "
        )
    for name, path in (("ROOT", root.parent), ("LIB_DIR", root), ("BIN_DIR", bin_dir)):
        script += f"$env:QWEN_INSTALL_{name} = '{str(path).replace(chr(39), chr(39) * 2)}'; "
    script += f"& ([scriptblock]::Create((irm {_QWEN_WINDOWS_INSTALLER}))) --method standalone --version $version --no-modify-path"
    return _qwen_windows_command(script)


_INSTALL_SCRIPTS = {
    "kimi": ("https://code.kimi.com/kimi-code/install.sh", "https://code.kimi.com/kimi-code/install.ps1"),
    "qwen": ("https://qwen-code-assets.oss-cn-hangzhou.aliyuncs.com/installation/install-qwen-standalone.sh",
             _QWEN_WINDOWS_INSTALLER),
    "qoder": ("https://qoder.com/install", "https://qoder.com/install.ps1"),
    "grok": ("https://x.ai/cli/install.sh", "https://x.ai/cli/install.ps1"),
    "droid": ("https://app.factory.ai/cli", "https://app.factory.ai/cli/windows"),
    "kiro": ("https://cli.kiro.dev/install", "https://cli.kiro.dev/install.ps1"),
    # Goose는 Windows용 한 줄 설치 주소가 없어 문서가 안내하는 저장소의 PowerShell 스크립트를 사용함.
    "goose": ("https://github.com/aaif-goose/goose/releases/download/stable/download_cli.sh",
              "https://raw.githubusercontent.com/aaif-goose/goose/main/download_cli.ps1"),
    "mimo": ("https://mimo.xiaomi.com/install", "https://mimo.xiaomi.com/install.ps1"),
    "prime-agent": ("https://app.primeintellect.ai/prime-agent/install.sh",
                    "https://app.primeintellect.ai/prime-agent/install.ps1"),
    "jcode": ("https://jcode.sh/install", "https://jcode.sh/install.ps1"),
    "ori": ("https://openrouter.ai/labs/ori/install.sh", "https://openrouter.ai/labs/ori/install.ps1"),
}
# 설치 스크립트를 실행할 셸 명령. Goose는 설치 후 대화형 goose configure를 실행하지 않도록 함.
_UNIX_INSTALL_SHELLS = {"droid": "sh", "goose": "CONFIGURE=false bash", "prime-agent": "sh"}
_WINDOWS_INSTALL_PREFIXES = {"goose": "$env:CONFIGURE = 'false'; "}


def install_command(status: AgentStatus) -> tuple[UpdateCommand | None, str]:
    if status.spec.key == "ante":
        if sys.platform == "win32":
            return None, tr("Ante does not support native Windows installation (use WSL).",
                            "Ante는 Windows 네이티브 설치를 지원하지 않습니다(WSL 사용).")
        if not _which("curl") or not (bash := _which("bash")):
            return None, tr("curl and bash are required to install Ante.", "Ante 설치에는 curl과 bash가 필요합니다.")
        script = "curl -fsSL https://ante.run/install.sh | bash"
        return UpdateCommand((bash, "-o", "pipefail", "-c", script), script), ""
    if status.spec.key in _INSTALL_SCRIPTS:
        unix, windows = _INSTALL_SCRIPTS[status.spec.key]
        if sys.platform == "win32":
            if status.spec.key == "qwen":
                return _qwen_windows_command(f"& ([scriptblock]::Create((irm {windows})))")
            shell = _which("pwsh") or _which("powershell")
            if not shell:
                return None, tr(f"PowerShell is required to install {status.spec.name}.", f"{status.spec.name} 설치에는 PowerShell이 필요합니다.")
            script = ("$ErrorActionPreference = 'Stop'; $global:LASTEXITCODE = 0; "
                      + _WINDOWS_INSTALL_PREFIXES.get(status.spec.key, "")
                      + f"& ([scriptblock]::Create((irm {windows}))); ")
            if status.spec.key == "qoder":
                # 공식 설치기의 2047자 제한으로 누락된 PATH를 .NET API로 보완함.
                script += (
                    "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }; "
                    "$userPath = [Environment]::GetEnvironmentVariable('Path', 'User'); "
                    "$updatedPath = $userPath; "
                    "foreach ($relative in @('.qoder\\bin\\qodercli\\qodercli.exe', '.qoder\\entry\\qoder.cmd')) { "
                    "$file = Join-Path $env:USERPROFILE $relative; "
                    "if (Test-Path -LiteralPath $file -PathType Leaf) { "
                    "$directory = Split-Path -Parent $file; "
                    "$entries = @($updatedPath -split ';' | ForEach-Object { "
                    "[Environment]::ExpandEnvironmentVariables($_).Trim().TrimEnd('\\') }); "
                    "if ($entries -notcontains $directory.TrimEnd('\\')) { "
                    "$updatedPath = if ([string]::IsNullOrEmpty($updatedPath)) { $directory } "
                    "else { $updatedPath.TrimEnd(';') + ';' + $directory } "
                    "} } }; "
                    "if ($updatedPath -ne $userPath) { "
                    "[Environment]::SetEnvironmentVariable('Path', $updatedPath, 'User'); "
                    "Write-Output 'Qoder PATH registered. Restart your terminal to use qoder/qodercli.' "
                    "}; "
                )
            script += "exit $LASTEXITCODE"
            return UpdateCommand((shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script), script), ""
        if not _which("curl") or not (bash := _which("bash")):
            return None, tr(f"curl and bash are required to install {status.spec.name}.", f"{status.spec.name} 설치에는 curl과 bash가 필요합니다.")
        script = f"curl -fsSL {unix} | {_UNIX_INSTALL_SHELLS.get(status.spec.key, 'bash')}"
        return UpdateCommand((bash, "-o", "pipefail", "-c", script), script), ""
    if status.spec.key == "vibe":
        if sys.platform == "win32":
            # Windows용 공식 설치 스크립트가 없으므로 문서가 안내하는 uv tool 설치를 사용함.
            if not (uv := _which("uv")):
                return None, tr("uv is required to install Mistral Vibe (https://docs.astral.sh/uv/).", "Mistral Vibe 설치에는 uv가 필요합니다(https://docs.astral.sh/uv/).")
            argv = (uv, "tool", "install", "--python", "3.14", VIBE_PACKAGE)
            return UpdateCommand(argv, " ".join(argv)), ""
        if not _which("curl") or not (bash := _which("bash")):
            return None, tr("curl and bash are required to install Mistral Vibe.", "Mistral Vibe 설치에는 curl과 bash가 필요합니다.")
        # 공식 스크립트는 uv가 없으면 설치한 뒤 uv tool install로 Vibe를 설치함.
        script = "curl -LsSf https://mistral.ai/vibe/install.sh | bash"
        return UpdateCommand((bash, "-o", "pipefail", "-c", script), script), ""
    if status.spec.key == "antigravity":
        if sys.platform == "win32":
            shell = _which("pwsh") or _which("powershell")
            if not shell:
                return None, tr("PowerShell is required to install Antigravity.", "Antigravity 설치에는 PowerShell이 필요합니다.")
            script = (
                "$ErrorActionPreference = 'Stop'; $global:LASTEXITCODE = 0; "
                "& ([scriptblock]::Create((irm https://antigravity.google/cli/install.ps1))); "
                "exit $LASTEXITCODE"
            )
            return UpdateCommand((shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script), script), ""
        if not _which("curl") or not (bash := _which("bash")):
            return None, tr("curl and bash are required to install Antigravity.", "Antigravity 설치에는 curl과 bash가 필요합니다.")
        script = "curl -fsSL https://antigravity.google/cli/install.sh | bash"
        return UpdateCommand((bash, "-o", "pipefail", "-c", script), script), ""
    if status.spec.key == "hermes":
        if sys.platform == "win32":
            # Windows 공식 설치는 install.ps1이며 %LOCALAPPDATA%\hermes에 설치하고 사용자 PATH·HERMES_HOME을 등록함.
            shell = _which("pwsh") or _which("powershell")
            if not shell:
                return None, tr("PowerShell is required to install Hermes.", "Hermes 설치에는 PowerShell이 필요합니다.")
            # 스크립트 블록 호출 시 설치기가 exit 대신 LASTEXITCODE로 실패를 보고하기도 함.
            script = (
                "$ErrorActionPreference = 'Stop'; $global:LASTEXITCODE = 0; "
                "& ([scriptblock]::Create((irm https://hermes-agent.nousresearch.com/install.ps1))) -NonInteractive; "
                "exit $LASTEXITCODE"
            )
            return UpdateCommand((shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script), script), ""
        if not _which("curl") or not (bash := _which("bash")):
            return None, tr("curl and bash are required to install Hermes.", "Hermes 설치에는 curl과 bash가 필요합니다.")
        script = "curl -fsSL https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh | bash -s -- --non-interactive"
        return UpdateCommand((bash, "-o", "pipefail", "-c", script), script), ""
    if status.spec.key == "omp":
        # npm 패키지는 실행에 Bun이 필요하므로 공식 설치 스크립트의 --binary 모드로 Bun이 필요 없는
        # 단일 바이너리를 설치함(Windows는 %LOCALAPPDATA%\omp와 사용자 PATH 등록, 그 외는 ~/.local/bin).
        if sys.platform == "win32":
            shell = _which("pwsh") or _which("powershell")
            if not shell:
                return None, tr("PowerShell is required to install OMP.", "OMP 설치에는 PowerShell이 필요합니다.")
            script = (
                "$ErrorActionPreference = 'Stop'; $global:LASTEXITCODE = 0; "
                "& ([scriptblock]::Create((irm https://omp.sh/install.ps1))) -Binary; "
                "exit $LASTEXITCODE"
            )
            return UpdateCommand((shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script), script), ""
        if not _which("curl") or not (bash := _which("bash")):
            return None, tr("curl and bash are required to install OMP.", "OMP 설치에는 curl과 bash가 필요합니다.")
        script = "curl -fsSL https://omp.sh/install | sh -s -- --binary"
        return UpdateCommand((bash, "-o", "pipefail", "-c", script), script), ""
    package = PACKAGES.get(status.spec.key)
    if package and (npm := _which("npm")):
        argv = (npm, "install", "--global", *_npm_install_options(package), f"{package}@latest")
        return UpdateCommand(argv, " ".join(argv)), ""
    if package:
        return None, tr("npm is required to install.", "설치하려면 npm이 필요합니다.")
    return None, tr(f"Automatic installation of {status.spec.name} is not supported.",
                    f"{status.spec.name} 자동 설치를 지원하지 않습니다.")


def config_paths(spec: AgentSpec, *, home: Path | None = None) -> tuple[Path, ...]:
    base = Path.home() if home is None else home
    paths = [_config_root(spec, base)]
    if spec.key == "claude":
        paths.append(base / ".claude.json")
    if spec.key in ("opencode", "kilo", "crush"):
        for variable, default in (("XDG_DATA_HOME", ".local/share"), ("XDG_STATE_HOME", ".local/state"), ("XDG_CACHE_HOME", ".cache")):
            paths.append(Path(os.environ.get(variable, str(base / default))) / spec.key)
    if spec.key in ("goose", "mimo"):
        paths = list((_goose_dirs if spec.key == "goose" else _mimo_dirs)(base, os.environ))
    local = Path(os.environ.get("LOCALAPPDATA") or str(base / "AppData/Local"))
    if spec.key == "kiro":
        if sys.platform == "win32":
            paths.append(local / "kiro-cli")
        elif sys.platform == "darwin":
            paths.append(base / "Library/Application Support/kiro-cli")
        else:
            paths.append(Path(os.environ.get("XDG_DATA_HOME") or str(base / ".local/share")) / "kiro-cli")
    if spec.key == "cline" and os.environ.get("CLINE_DATA_DIR"):
        paths.append(_cline_data_dir(base, os.environ))
    if spec.key == "ori" and (state := os.environ.get("ORI_STATE_DIR", "").strip()):
        state_path = (base / state[2:] if state != "~" else base) if state == "~" or state.startswith(("~/", "~\\")) else Path(state)
        if not state_path.resolve().is_relative_to(paths[0].resolve()):
            paths.append(state_path)
    if spec.key == "codebuddy":
        paths.append(local / "codebuddy/Data" if sys.platform == "win32"
                     else Path(os.environ.get("XDG_DATA_HOME") or str(base / ".local/share")) / "codebuddy")
    if spec.key == "ante":
        if sys.platform == "win32":
            paths.append(local / "ante")
        elif sys.platform == "darwin":
            paths.append(base / "Library/Caches/ante")
        else:
            xdg_cache = os.environ.get("XDG_CACHE_HOME", "")
            cache_base = Path(xdg_cache) if xdg_cache and Path(xdg_cache).is_absolute() else base / ".cache"
            paths.append(cache_base / "ante")
    if spec.key == "jcode" and not os.environ.get("JCODE_HOME"):
        if sys.platform == "win32":
            roaming = Path(os.environ.get("APPDATA") or str(base / "AppData/Roaming"))
            paths.extend((roaming / "jcode", local / "jcode"))
        elif sys.platform == "darwin":
            paths.extend((base / "Library/Application Support/jcode", base / "Library/Caches/jcode"))
        else:
            xdg_config = os.environ.get("XDG_CONFIG_HOME", "")
            xdg_cache = os.environ.get("XDG_CACHE_HOME", "")
            config_base = Path(xdg_config) if xdg_config and Path(xdg_config).is_absolute() else base / ".config"
            cache_base = Path(xdg_cache) if xdg_cache and Path(xdg_cache).is_absolute() else base / ".cache"
            paths.extend((config_base / "jcode", cache_base / "jcode"))
    return tuple(paths)


_UNIX_MAGIC = (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")
_PE_MAGIC = (b"MZ",)


def _is_native_binary(path: Path, magics: tuple[bytes, ...]) -> bool:
    try:
        with path.open("rb") as stream:
            head = stream.read(4)
    except OSError:
        return False
    return any(head.startswith(magic) for magic in magics)


def uninstall_plan(status: AgentStatus, *, home: Path | None = None) -> tuple[UninstallPlan | None, str]:
    if not status.executable:
        return UninstallPlan(), ""
    executable = status.executable
    names = _package_names(status.spec.key)
    command = _package_update(executable, names, uninstall=True)
    shims = _bun_shims(executable)
    if command:
        prepare = None
        if status.spec.key == "cline":
            # 패키지의 실행 파일로 동작하는 hub 데몬을 먼저 종료함. Windows에서는 실행 중인 파일이 잠겨 삭제가 실패함.
            prepare = UpdateCommand((str(executable), "hub", "stop"), "cline hub stop")
        if status.spec.key == "opencode":
            # 설치, 업데이트 때 만든 Desktop 연결 링크가 패키지를 가리키면 끊어진 링크로 남지 않게 함께 삭제함.
            link = _desktop_opencode_link(Path.home() if home is None else home)
            if link.is_symlink() and link.resolve() == _shim_target(executable):
                shims = (*shims, link)
        return UninstallPlan(command, paths=shims, prepare=prepare), ""
    if shims and (package := _bun_shim_package(executable)) and package[0] in names:
        # 패키지는 이미 지워지고 shim만 남은 경우(bun remove --global 이후).
        return UninstallPlan(paths=shims), ""
    base = Path.home() if home is None else home
    resolved = executable.resolve()
    # 상위 디렉터리 별칭만 정규화하고 삭제할 마지막 심볼릭 링크는 보존함.
    location = executable.parent.resolve() / executable.name
    plan, reason = _winget_uninstall(resolved, base)
    if plan:
        return plan, ""
    if reason:
        return None, reason
    if status.spec.key == "qwen" and (root := _qwen_standalone(executable)):
        paths = (root,) if location.is_relative_to(root.resolve()) else (executable, root)
        return UninstallPlan(paths=paths), ""
    if status.spec.key == "kimi" and executable.stem.lower() == "kimi":
        if "node_modules" not in resolved.parts and _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC):
            backup = executable.with_name(executable.name + ".bak")
            paths = (executable, backup) if backup.is_file() else (executable,)
            return UninstallPlan(paths=paths), ""
    if status.spec.key == "qoder":
        root = base / ".qoder/bin/qodercli"
        if (resolved.parent == root.resolve()
                and (resolved.name.startswith("qodercli-") or resolved.name == "qodercli.exe")
                and _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC)):
            links = (executable,) if not location.is_relative_to(root.resolve()) else ()
            return UninstallPlan(paths=(*links, root)), ""
        if (executable.stem.lower() == "qodercli" and not executable.is_symlink()
                and "node_modules" not in resolved.parts
                and _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC)):
            return UninstallPlan(paths=(executable,)), ""
    if status.spec.key == "claude":
        root = base / ".local/share/claude"
        # Windows 네이티브 설치는 Unix의 심볼릭 링크 대신 bin에 PE 실행 파일을 둠.
        windows_native = (
            location.parent == (base / ".local/bin").resolve()
            and executable.name.lower() == "claude.exe"
            and not executable.is_symlink()
            and _is_native_binary(executable, _PE_MAGIC)
        )
        if resolved.is_relative_to(root.resolve()) or windows_native:
            return UninstallPlan(paths=(executable, root)), ""
    if status.spec.key == "codex" and resolved.is_relative_to((_codex_packages(base) / "standalone").resolve()):
        # 공식 설치 스크립트는 ~/.local/bin/codex 링크(macOS는 codex-code-mode-host 링크 추가)와
        # ~/.codex/packages 아래 standalone·app-server-daemon 패키지를 설치함.
        packages = _codex_packages(base)
        paths = [executable]
        host = executable.parent / "codex-code-mode-host"
        if host.is_symlink() and host.resolve().is_relative_to((packages / "standalone").resolve()):
            paths.append(host)
        paths.extend(root for root in (packages / "standalone", packages / "app-server-daemon") if root.is_dir())
        # 데몬 상태 폴더(pid·로그·lock)가 남으면 재설치 후 daemon start가 기존 설치 손상으로 판단해 설치하지 않음.
        state = packages.parent / "app-server-daemon"
        if state.is_dir():
            paths.append(state)
        prepare = None
        if (packages / "app-server-daemon").is_dir():
            # 데몬 패키지를 지워도 실행 중인 데몬은 남아 지워진 경로의 codex-code-mode-host를 찾으므로 먼저 종료함.
            argv = (str(executable), "app-server", "daemon", "stop")
            prepare = UpdateCommand(argv, "codex app-server daemon stop")
        return UninstallPlan(paths=tuple(paths), prepare=prepare), ""
    if status.spec.key == "opencode" and location == (base / ".opencode/bin").resolve() / "opencode":
        return UninstallPlan(paths=(executable,)), ""
    if (
        status.spec.key == "kilo"
        and location.parent == (base / ".kilo/bin").resolve()
        and executable.stem.lower() == "kilo"
        and not executable.is_symlink()
        and "node_modules" not in resolved.parts
        and _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC)
    ):
        # 공식 설치 스크립트는 ~/.kilo/bin에 단일 바이너리와 tree-sitter 문법을 두므로 bin 디렉터리를 삭제함.
        return UninstallPlan(paths=(executable.parent,)), ""
    if (
        status.spec.key == "omp"
        and executable.stem.lower() == "omp"
        and not executable.is_symlink()
        and "node_modules" not in resolved.parts
        and _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC)
    ):
        # 공식 설치 스크립트의 단일 바이너리. Windows 기본 위치 %LOCALAPPDATA%\omp는 전용 디렉터리이므로
        # 디렉터리째 삭제하고, 그 외(~/.local/bin 등 공용 디렉터리)는 실행 파일만 삭제함.
        dedicated = Path(os.environ.get("LOCALAPPDATA", str(base / "AppData/Local"))) / "omp"
        if sys.platform == "win32" and resolved.parent == dedicated.resolve():
            return UninstallPlan(paths=(dedicated,)), ""
        return UninstallPlan(paths=(executable,)), ""
    if status.spec.key == "hermes":
        # 공식 설치 스크립트는 <설치 루트>/hermes-agent에 소스와 진입점(venv 또는 .hermes)을 둠.
        # (기본 루트는 $HERMES_HOME, root FHS 설치는 /usr/local/lib). Unix는 ~/.local/bin에 체크아웃의
        # 진입점을 exec하는 셸 shim hermes·hermes-agent·hermes-acp(구버전은 심볼릭 링크)를 두고,
        # Windows는 bin 런처 또는 venv 진입점을 등록함.
        root = _hermes_checkout(executable, resolved)
        if root:
            inside = location.is_relative_to(root.resolve())
            paths = (root,) if inside else (executable, root)
            if sys.platform == "win32" and location.parent == (root.parent / "bin").resolve():
                # bin의 uv 등 공용 도구는 보존하고 Hermes 및 ACP 런처만 함께 제거함.
                companions = tuple(
                    candidate for name in ("hermes.exe", "hermes.cmd", "hermes-acp.exe", "hermes-acp.cmd")
                    if (candidate := executable.parent / name).is_file()
                    and not (candidate.name.casefold() == executable.name.casefold() and candidate.samefile(executable))
                )
                paths = (executable, *companions, root)
            elif sys.platform != "win32" and not inside:
                # 같은 체크아웃을 가리키는 보조 shim만 함께 제거함.
                companions = tuple(
                    candidate for name in ("hermes-agent", "hermes-acp")
                    if (candidate := executable.parent / name) != executable
                    and (candidate.is_file() or candidate.is_symlink())
                    and (checkout := _hermes_checkout(candidate, candidate.resolve())) is not None
                    and checkout.resolve() == root.resolve()
                )
                paths = (executable, *companions, root)
            variables = ("HERMES_HOME",) if sys.platform == "win32" else ()
            return UninstallPlan(paths=paths, variables=variables), ""
    if status.spec.key == "antigravity" and executable.stem.lower() == "agy" and not executable.is_symlink():
        # 공식 설치 스크립트는 Windows에 %LOCALAPPDATA%\agy\bin\agy.exe, 그 외에는 ~/.local/bin/agy
        # (또는 --dir 지정 경로)로 단일 바이너리를 설치하며 agy update는 같은 폴더에 .old 백업을 남김.
        install_root = Path(os.environ.get("LOCALAPPDATA", str(base / "AppData/Local"))) / "agy"
        if "node_modules" not in resolved.parts and _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC):
            if resolved.parent == (install_root / "bin").resolve():
                return UninstallPlan(paths=(install_root,)), ""
            return UninstallPlan(paths=(executable,)), ""
    if status.spec.key == "grok" and (root := _grok_install_root(executable, resolved)):
        # 공식 설치기는 ~/.grok/downloads에 바이너리를 받고 ~/.grok/bin에 grok, agent 링크(Windows는 복사본과
        # grove 보조 실행 파일)를 두며, PATH에 있는 ~/.local/bin 등에도 링크를 추가함. 설정과 세션은 보존함.
        folders = dict.fromkeys(
            folder for folder in (executable.parent, base / ".local/bin")
            if folder.resolve() != (root / "bin").resolve()
        )
        links = tuple(
            link for folder in folders for name in ("grok", "agent")
            if (link := folder / name).is_symlink() and link.resolve() == resolved
        )
        directories = tuple(path for path in (root / "bin", root / "downloads") if path.is_dir())
        if sys.platform == "win32":
            # Windows 설치기가 내려받은 번들 MinGit도 Grok 전용이므로 함께 삭제함.
            git = Path(os.environ.get("LOCALAPPDATA", str(base / "AppData/Local"))) / "grok/git"
            directories += (git,) if git.is_dir() else ()
        return UninstallPlan(paths=(*links, *directories)), ""
    if status.spec.key == "vibe" and _uv_tool_receipt(executable, base):
        command, reason = _uv_tool_command(executable, "uninstall")
        return (UninstallPlan(command), "") if command else (None, reason)
    if status.spec.key == "kiro" and sys.platform == "win32":
        # MSI가 설치한 %LOCALAPPDATA%\Kiro-Cli는 데이터 디렉터리(kiro-cli)와 같은 폴더이므로(대소문자 무시), 설치된
        # 상태에서 설정을 삭제하면 프로그램 파일도 지워짐. MSI 삭제 후 남은 데이터는 설정만 남은 상태에서 삭제함.
        return None, tr("Kiro CLI for Windows is installed with an MSI, so this app does not delete it. Uninstall "
                        "Kiro CLI from the Windows Settings app list, then select Kiro CLI here again and delete (Y) "
                        "to remove its settings as well.",
                        "Windows용 Kiro CLI는 MSI로 설치되어 이 앱에서 삭제하지 않습니다. Windows 설정의 앱 목록에서 "
                        "Kiro CLI를 삭제한 뒤, 설정까지 지우려면 이 앱에서 Kiro CLI를 다시 선택해 삭제(Y)해 주세요.")
    if status.spec.key == "codebuddy" and (paths := _codebuddy_native(executable, resolved, base)):
        return UninstallPlan(paths=paths), ""
    if status.spec.key == "prime-agent" and (managed := _prime_agent_install(executable)):
        _, launchers, share_items = managed
        prepare = UpdateCommand((str(executable), "shutdown", "--force"), "prime-agent shutdown --force")
        return UninstallPlan(paths=tuple(dict.fromkeys((*launchers, *share_items))), prepare=prepare), ""
    if status.spec.key == "jcode" and (paths := _jcode_install(executable, resolved, base)):
        prepare = UpdateCommand((str(executable), "server", "stop", "--force"), "jcode server stop --force")
        return UninstallPlan(paths=paths, prepare=prepare), ""
    native = (
        not executable.is_symlink()
        and "node_modules" not in resolved.parts
        and _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC)
    )
    installed = {candidate.parent.resolve() for candidate in _installer_candidates(status.spec.key, base, os.environ)}
    if status.spec.key == "ante" and native and executable.stem.lower() == "ante":
        dedicated = base / ".ante/bin"
        if location.parent == dedicated.resolve():
            # 공식 설치기 전용 디렉터리이므로 디렉터리째 삭제하고 ~/.ante 설정은 보존함.
            return UninstallPlan(paths=(dedicated,)), ""
        if location.parent in installed:
            return UninstallPlan(paths=(executable,)), ""
    if status.spec.key == "droid" and sys.platform == "win32" and native and location.parent in installed:
        # Windows 설치기는 %USERPROFILE%\bin에 droid.exe를 두며, 공용 디렉터리이므로 사용자 PATH 항목은 보존함.
        return UninstallPlan(paths=(executable,)), ""
    if status.spec.key == "goose" and native and executable.stem.lower() == "goose" and location.parent in installed:
        # 설치 스크립트와 goose update가 남기는 .old 백업도 삭제함. 이전 Windows 설치기(gnu 빌드)가 복사한 MinGW
        # 런타임 DLL은 공용 디렉터리에서 다른 프로그램과 함께 쓸 수 있으므로 보존하고 안내만 표시함.
        backups = tuple(
            backup for backup in dict.fromkeys((executable.with_name(executable.name + ".old"), executable.with_name("goose.old")))
            if backup.is_file()
        )
        dlls = tuple(name for name in _GOOSE_RUNTIME_DLLS if (executable.parent / name).is_file()) if sys.platform == "win32" else ()
        notes = (
            tr(f"The MinGW runtime DLLs ({', '.join(dlls)}) copied by an older Goose installer may be shared with other "
               f"programs, so they are kept. If no other program uses them, delete them from {executable.parent} manually.",
               f"이전 Goose 설치기가 복사한 MinGW 런타임 DLL({', '.join(dlls)})은 다른 프로그램과 함께 쓸 수 있어 보존합니다. "
               f"다른 프로그램이 쓰지 않는다면 {executable.parent}에서 직접 삭제해 주세요."),
        ) if dlls else ()
        return UninstallPlan(paths=(executable, *backups), notes=notes), ""
    if status.spec.key == "mimo" and native and executable.stem.lower() == "mimo":
        root = base / ".mimocode/bin"
        if location.parent == root.resolve():
            # 공식 설치기 전용 디렉터리이므로 디렉터리째 삭제하며, Windows에서는 사용자 PATH 항목도 정리됨.
            return UninstallPlan(paths=(root,)), ""
        if location.parent in installed:
            return UninstallPlan(paths=(executable,)), ""
    if status.spec.key == "ori" and executable.stem.lower() == "ori" and "node_modules" not in resolved.parts:
        if _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC):
            if not executable.is_symlink() and location.parent in installed:
                stale = executable.with_name(executable.name + ".old")
                paths = (executable, stale) if stale.is_file() else (executable,)
                return UninstallPlan(paths=paths), ""
            if executable.is_symlink() and resolved.parent in installed:
                stale = resolved.with_name(resolved.name + ".old")
                paths = (executable, resolved, stale) if stale.is_file() else (executable, resolved)
                return UninstallPlan(paths=paths), ""
    if status.spec.key == "pi" and (managed := _pi_managed_install(executable, resolved)):
        # 공식 설치 스크립트의 Uninstall Pi와 같이 진입점 링크·런처·install 루트만 삭제하고, bin에 Pi가
        # 내려받은 fd 등 도구와 설정·세션은 보존함.
        root, entrypoint = managed
        launchers = tuple(
            launcher for name in ("pi", "pi.cmd", "pi.ps1", "pi-launcher.js")
            if (launcher := root.parent / "bin" / name).is_file() or launcher.is_symlink()
        )
        links = tuple(
            link for link in dict.fromkeys((entrypoint, executable))
            if link is not None and link not in launchers and link.is_symlink()
        )
        return UninstallPlan(paths=(*links, *launchers, root)), ""
    if status.spec.key == "pi-bolt" and "node_modules" not in resolved.parts:
        # 공식 설치는 플랫폼별 디렉터리에 바이너리와 부속 파일을 함께 둠.
        root = Path(os.environ.get("PIBOLT_INSTALL") or str(base / ".pi-bolt")).resolve()
        if (
            resolved.parent.parent == root
            and re.fullmatch(r"pi-bolt-(?:linux|darwin|win32)-(?:x64|x64-baseline|x64-jit|arm64|arm64-jit)", resolved.parent.name)
            and resolved.name in ("pi", "pi-bolt.exe")
            and _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC)
        ):
            links = (executable,) if executable.is_symlink() else ()
            return UninstallPlan(paths=(*links, resolved.parent)), ""
    if location.parent == (base / ".local/bin").resolve() and not executable.is_symlink() and "node_modules" not in resolved.parts:
        # 독립 실행 바이너리만 제거하며 스크립트 기반 설치는 별도 판별이 필요함.
        if _is_native_binary(executable, _UNIX_MAGIC):
            return UninstallPlan(paths=(executable,)), ""
    return None, tr(f"Could not determine a supported uninstall method (npm/Bun/Homebrew/standalone binary) "
                    f"for the {status.spec.name} install path ({resolved}).",
                    f"{status.spec.name} 설치 경로({resolved})에서 지원하는 삭제 방식(npm/Bun/Homebrew/독립 바이너리)을 판별하지 못했습니다.")


def _qwen_standalone(executable: Path) -> Path | None:
    """공식 standalone manifest와 번들 런타임을 확인하여 런처의 설치 루트를 판별함."""
    target = executable.resolve()
    if not _is_native_binary(target, _PE_MAGIC + _UNIX_MAGIC):
        text = _read(target)
        match = re.search(r'^exec\s+(.+)\s+"\$@"\s*$', text, re.MULTILINE)
        windows = re.search(r'^call\s+"([^"]+\\bin\\qwen\.cmd)"\s+%\*', text, re.MULTILINE | re.IGNORECASE)
        if match:
            try:
                parts = shlex.split(match.group(1))
                if len(parts) == 1:
                    target = Path(parts[0])
            except ValueError:
                return None
        elif windows:
            target = Path(windows.group(1))
    root = target.parent.parent
    if (target.parent.name == "bin" and target.name in ("qwen", "qwen.cmd")
            and _json_string(root / "manifest.json", "name") == "@qwen-code/qwen-code"
            and _json_string(root / "manifest.json", "runtime") == "node"
            and (root / ("node/node.exe" if target.suffix == ".cmd" else "node/bin/node")).is_file()):
        return root
    return None


# 이전 Goose Windows 설치 파일(gnu 빌드)에 포함된 런타임 DLL. 현재 msvc 빌드는 goose.exe만 포함함.
_GOOSE_RUNTIME_DLLS = ("libgcc_s_seh-1.dll", "libstdc++-6.dll", "libwinpthread-1.dll")


def _grok_install_root(executable: Path, resolved: Path) -> Path | None:
    """grok 실행 파일이 속한 공식 설치기의 루트(기본 ~/.grok).

    Unix 설치기는 <루트>/downloads/grok-<플랫폼> 바이너리를 <루트>/bin의 링크로 가리키고, Windows 설치기는
    <루트>/bin에 grok.exe 복사본을 두고 원본을 <루트>/downloads에 보관함.
    """
    if resolved.parent.name == "downloads" and resolved.name.startswith("grok-"):
        if _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC):
            return resolved.parent.parent
    if (
        executable.parent.name.lower() == "bin"
        and executable.name.lower() == "grok.exe"
        and not executable.is_symlink()
        and (executable.parent.parent / "downloads").is_dir()
        and _is_native_binary(executable, _PE_MAGIC)
    ):
        return executable.parent.parent
    return None


def _codebuddy_native(executable: Path, resolved: Path, home: Path) -> tuple[Path, ...]:
    """CodeBuddy 네이티브 설치기의 진입점과 버전 디렉터리. 네이티브 설치가 아니면 빈 튜플.

    Unix는 ~/.local/bin/codebuddy(심볼릭 링크, 실패 시 하드 링크나 복사본)가 <XDG 데이터>/codebuddy/versions/
    <버전>/codebuddy를 가리키고, Windows는 %LOCALAPPDATA%\\codebuddy\\bin과 Data\\versions를 사용함.
    """
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or str(home / "AppData/Local")) / "codebuddy"
        if (executable.parent.resolve() == (root / "bin").resolve()
                and executable.name.lower() == "codebuddy.exe" and (root / "Data/versions").is_dir()):
            return root / "bin", root / "Data/versions"
        return ()
    versions = Path(os.environ.get("XDG_DATA_HOME") or str(home / ".local/share")) / "codebuddy/versions"
    if resolved.name == "codebuddy" and resolved.parent.parent == versions.resolve():
        return (executable, versions) if executable.is_symlink() else (versions,)
    if (executable.parent.resolve() == (home / ".local/bin").resolve() and executable.name == "codebuddy"
            and not executable.is_symlink() and versions.is_dir() and _is_native_binary(executable, _UNIX_MAGIC)):
        return executable, versions
    return ()


def _prime_agent_install(executable: Path) -> tuple[Path, tuple[Path, ...], tuple[Path, ...]] | None:
    """Prime Agent 공식 설치기의 prefix, 런처, share 페이로드/롤백 경로. 공식 설치가 아니면 None.

    공식 설치기는 <prefix>/bin에 prime-agent(Windows는 prime-agent.cmd와 prime-agent) 런처 스크립트를,
    <prefix>/share/prime-agent에 실행 파일과 런타임/스킬/마커를 설치함.
    """
    resolved = executable.resolve()
    prefix: Path | None = None
    binary_name = "prime-agent.exe" if sys.platform == "win32" else "prime-agent"
    if (resolved.parent.name == "prime-agent" and resolved.parent.parent.name == "share"
            and resolved.stem.lower() == "prime-agent"):
        share_dir = resolved.parent
        if _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC) or (share_dir / ".prime-agent-install").is_file():
            prefix = share_dir.parent.parent
    elif executable.parent.name == "bin" and executable.stem.lower() == "prime-agent":
        candidate_prefix = executable.parent.parent
        share_dir = candidate_prefix / "share/prime-agent"
        binary = share_dir / binary_name
        text = _read(executable)
        if (("share/prime-agent/prime-agent" in text or "share\\prime-agent\\prime-agent.exe" in text)
                and binary.is_file()
                and (_is_native_binary(binary, _PE_MAGIC + _UNIX_MAGIC) or (share_dir / ".prime-agent-install").is_file())):
            prefix = candidate_prefix
    if prefix is None:
        return None
    bin_dir = prefix / "bin"
    launcher_names = ("prime-agent.cmd", "prime-agent") if sys.platform == "win32" else ("prime-agent",)
    launchers = tuple(
        item for name in launcher_names
        if (item := bin_dir / name).is_file() or item.is_symlink()
    )
    share_root = prefix / "share"
    share_items: list[Path] = []
    for name in (
        "prime-agent", "prime-agent.old", ".prime-agent-install-generations",
        ".prime-agent-install.lock", ".prime-agent-install.lock.d", "prime-agent-legacy",
    ):
        item = share_root / name
        if item.exists() or item.is_symlink():
            share_items.append(item)
    if share_root.is_dir():
        for entry in sorted(share_root.glob("prime-agent.old.*")):
            if entry not in share_items:
                share_items.append(entry)
    return prefix, launchers, tuple(share_items)


def _jcode_install(executable: Path, resolved: Path, base: Path) -> tuple[Path, ...]:
    """jcode 공식 설치기의 런처와 builds 디렉터리. 공식 설치가 아니면 빈 튜플."""
    builds = _jcode_builds_dir(base, os.environ)
    builds_resolved = builds.resolve()
    location = executable.parent.resolve() / executable.name
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or str(base / "AppData/Local"))
        default_bin = local / "jcode/bin"
        if executable.name.lower() == "jcode.exe" and not executable.is_symlink() and _is_native_binary(resolved, _PE_MAGIC):
            if location.parent == default_bin.resolve():
                return (default_bin, builds) if builds.is_dir() else (default_bin,)
            if resolved.is_relative_to(builds_resolved):
                return (builds,)
            if builds.is_dir():
                installed = {candidate.parent.resolve() for candidate in _installer_candidates("jcode", base, os.environ)}
                if location.parent in installed:
                    backups = tuple(sorted(
                        item for item in executable.parent.glob(".jcode-launcher-old-*.exe") if item.is_file()
                    ))
                    return (executable, *backups, builds)
        return ()
    if builds.is_dir() and resolved.is_relative_to(builds_resolved):
        return (builds,) if location.is_relative_to(builds_resolved) else (executable, builds)
    if (executable.name == "jcode" and not _is_native_binary(resolved, _UNIX_MAGIC)
            and builds.is_dir() and str(builds) in _read(resolved)):
        return executable, builds
    return ()


def _pi_managed_install(executable: Path, resolved: Path) -> tuple[Path, Path | None] | None:
    """pi 실행 파일이 속한 공식 설치 스크립트의 관리형 설치 루트와 marker에 기록된 진입점.

    공식 설치 스크립트(https://pi.dev/install.sh, install.ps1)는 <에이전트 디렉터리>/install(기본
    ~/.pi/agent/install)에 managed-install.json marker·current-version·releases를 두고, <에이전트 디렉터리>/bin에
    런처(Unix는 pi 셸 스크립트, Windows는 pi·pi.cmd·pi.ps1·pi-launcher.js)를 둠. Unix는 PATH의 bin 디렉터리
    (~/.local/bin 등)에 런처를 가리키는 심볼릭 링크를 진입점으로 두고, Windows는 bin 디렉터리를 사용자 PATH에
    등록함. 설치 스크립트와 같이 실행 파일 디렉터리와 실행 파일·실제 경로의 bin 상위에서 marker를 찾음.
    """
    if executable.stem.lower() != "pi" or executable.suffix.lower() not in ("", ".cmd", ".ps1"):
        return None
    candidates = [executable.parent]
    candidates.extend(path.parent.parent / "install" for path in (executable, resolved) if path.parent.name == "bin")
    for root in candidates:
        try:
            marker = json.loads(_read(root / "managed-install.json"))
        except json.JSONDecodeError:
            continue
        if (
            not isinstance(marker, dict)
            or marker.get("kind") != "pi-managed-install"
            or marker.get("schemaVersion") != 1
            or marker.get("layout") != "releases-v1"
        ):
            continue
        entrypoint = marker.get("entrypoint")
        path = entrypoint.get("path") if isinstance(entrypoint, dict) else None
        return root, Path(path) if isinstance(path, str) and path else None
    return None


def _hermes_checkout(executable: Path, resolved: Path) -> Path | None:
    """hermes 실행 파일이 가리키는 공식 설치 체크아웃(hermes-agent) 디렉터리."""
    if (
        sys.platform == "win32"
        and executable.parent.name.lower() == "bin"
        and executable.name.lower() in ("hermes.exe", "hermes.cmd")
        and not executable.is_symlink()
    ):
        # Windows 설치는 bin과 체크아웃의 .hermes/bin에 런처를 생성하며, 구버전은 venv를 사용함.
        root = executable.parent.parent / "hermes-agent"
        valid_launcher = executable.suffix.lower() == ".cmd" or _is_native_binary(executable, _PE_MAGIC)
        entrypoints = ("venv/Scripts/hermes.exe", ".hermes/bin/hermes.exe", ".hermes/bin/hermes.cmd")
        if valid_launcher and (root / "hermes_cli").is_dir() and any((root / path).is_file() for path in entrypoints):
            return root
    target = resolved
    if not executable.is_symlink() and not _is_native_binary(resolved, _PE_MAGIC + _UNIX_MAGIC):
        # shim은 exec "<경로>" 또는 exec <경로> 형식으로 체크아웃의 진입점을 호출함.
        match = re.search(r'^exec\s+(?:"([^"]+)"|(\S+))', _read(executable), re.MULTILINE)
        if match:
            target = Path(match.group(1) or match.group(2)).resolve()
    # 진입점은 <체크아웃>/venv/bin/hermes(구버전) 또는 <체크아웃>/.hermes/bin/hermes(최신)임.
    if target.parent.name not in ("bin", "Scripts"):
        return None
    root = target.parent.parent.parent
    return root if (root / "hermes_cli").is_dir() else None


def _remove_readonly(function: Callable[..., object], path: str, error: BaseException) -> None:
    """Windows에서 git 객체 등 읽기 전용 파일은 삭제가 거부되므로 쓰기 속성을 준 뒤 재시도함."""
    if not isinstance(error, PermissionError):
        raise error
    os.chmod(path, stat.S_IWRITE)
    function(path)


def _remove_paths(paths: Sequence[Path]) -> None:
    for path in paths:
        if path.is_symlink():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path, onexc=_remove_readonly)
        else:
            path.unlink(missing_ok=True)


_ENVIRONMENT_KEY = "Environment"


def _within(path: str, roots: Sequence[Path]) -> bool:
    try:
        candidate = Path(os.path.expandvars(path.strip().strip('"')))
    except (OSError, ValueError):
        return False
    return bool(candidate.parts) and any(candidate == root or candidate.is_relative_to(root) for root in roots)


def _broadcast_environment_change() -> None:
    """새로 시작하는 프로그램이 변경된 사용자 환경 변수를 읽도록 알림(Windows 전용)."""
    try:
        import ctypes

        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None)
    except (AttributeError, OSError):
        pass


def _clean_user_environment(removed: Sequence[Path], variables: Sequence[str]) -> list[str]:
    """삭제한 디렉터리를 가리키는 사용자 PATH 항목과 환경 변수를 레지스트리에서 제거함(Windows 전용).

    Hermes·Antigravity 공식 설치 스크립트는 설치 디렉터리를 사용자 PATH에 등록하므로 삭제 후 정리함.
    """
    if sys.platform != "win32" or not removed:
        return []
    import winreg

    roots = [Path(root) for root in removed]
    notes: list[str] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _ENVIRONMENT_KEY, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                value, kind = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                value, kind = "", winreg.REG_EXPAND_SZ
            entries = [entry for entry in str(value).split(";") if entry]
            kept = [entry for entry in entries if not _within(entry, roots)]
            if len(kept) != len(entries):
                winreg.SetValueEx(key, "Path", 0, kind, ";".join(kept))
                notes.extend(tr(f"Removed from user PATH: {entry}", f"사용자 PATH에서 제거: {entry}")
                             for entry in entries if entry not in kept)
            for name in variables:
                try:
                    value, _ = winreg.QueryValueEx(key, name)
                except FileNotFoundError:
                    continue
                if _within(str(value), roots):
                    winreg.DeleteValue(key, name)
                    notes.append(tr(f"Removed user environment variable: {name}={value}", f"사용자 환경 변수 제거: {name}={value}"))
    except OSError as error:
        notes.append(tr(f"Failed to clean up user environment variables: {error}", f"사용자 환경 변수 정리 실패: {error}"))
        return notes
    if notes:
        _broadcast_environment_change()
    return notes


async def run_uninstall(
    plan: UninstallPlan,
    settings: Sequence[Path] = (),
    on_output: Callable[[str], None] | None = None,
) -> CommandResult:
    if plan.prepare:
        result = await run_update(plan.prepare, timeout=60, on_output=on_output)
        if result.returncode and on_output is not None:
            on_output(tr(f"Pre-uninstall cleanup command failed (continuing uninstall): {plan.prepare.display}",
                         f"삭제 전 정리 명령 실패(삭제는 계속함): {plan.prepare.display}"))
    if plan.command:
        result = await run_update(plan.command, on_output=on_output)
        if result.returncode:
            return result
    removed = (*plan.paths, *settings)
    try:
        await asyncio.to_thread(_remove_paths, removed)
    except OSError as error:
        return CommandResult(1, tr(f"Uninstall failed: {error}", f"삭제 실패: {error}"))
    notes = await asyncio.to_thread(_clean_user_environment, removed, plan.variables)
    if on_output is not None:
        for note in notes:
            on_output(note)
    return CommandResult(0, tr("Uninstall completed.", "삭제를 완료했습니다."))


def _is_wsl() -> bool:
    return sys.platform == "linux" and "microsoft" in platform.release().lower()


def _desktop_opencode_link(base: Path) -> Path:
    """OpenCode Desktop의 WSL 서버 추가가 설치 여부를 확인하는 고정 경로."""
    return base / ".opencode/bin/opencode"


def link_opencode_for_desktop(*, home: Path | None = None, path: str | None = None) -> Path | None:
    """WSL에서 패키지 관리자로 설치한 OpenCode를 Desktop이 확인하는 경로에 심볼릭 링크로 연결함.

    공식 설치 파일이 있거나 연결할 네이티브 실행 파일이 없으면 건너뜀. 새로 연결한 대상을 반환함.
    """
    if not _is_wsl():
        return None
    link = _desktop_opencode_link(Path.home() if home is None else home)
    if link.exists() and not link.is_symlink():
        return None
    # 링크 디렉터리가 PATH에 먼저 있으면 기존 링크를 다시 찾으므로 검색 대상에서 제외함.
    search_path = os.environ.get("PATH", os.defpath) if path is None else path
    directories = [entry for entry in search_path.split(os.pathsep)
                   if entry and Path(entry).resolve() != link.parent.resolve()]
    found = _which("opencode", path=os.pathsep.join(directories))
    if found is None:
        return None
    target = Path(found)
    # Desktop은 로그인 셸(sh -lc)로 실행하여 nvm의 node가 PATH에 없을 수 있으므로 네이티브 실행 파일만 연결함.
    if not _is_native_binary(target.resolve(), _UNIX_MAGIC):
        return None
    if link.is_symlink() and Path(os.readlink(link)) == target:
        return None
    link.parent.mkdir(parents=True, exist_ok=True)
    temporary = link.with_name(f".{link.name}.{os.getpid()}.tmp")
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(target)
    try:
        os.replace(temporary, link)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise
    return target


def _unknown_update_method(name: str, path: Path, methods: str) -> str:
    return tr(f"Could not determine a supported update method ({methods}) for the {name} install path ({path}).",
              f"{name} 설치 경로({path})에서 지원하는 업데이트 방식({methods})을 판별하지 못했습니다.")


def update_command(status: AgentStatus, *, home: Path | None = None) -> tuple[UpdateCommand | None, str]:
    if not status.executable:
        return None, tr("Cannot update because the executable is missing.", "실행 파일이 없어 업데이트할 수 없습니다.")
    spec = status.spec
    if spec.key in ("kimi", "qwen", "qoder", "droid", "kiro", "goose", "vibe", "codebuddy", "mimo", "ante", "prime-agent", "jcode", "ori"):
        # npm/Bun/Homebrew 설치본은 해당 패키지 관리자로 갱신함. Goose/jcode 자체 업데이트는 Homebrew 설치본을 덮어쓰거나 중복 설치함.
        command = _package_update(status.executable, _package_names(spec.key))
        if command:
            if command.argv[1] == "install" and (options := _npm_install_options(command.argv[-1].removesuffix("@latest"))):
                argv = (*command.argv[:-1], *options, command.argv[-1])
                command = UpdateCommand(argv, " ".join(argv))
            return command, ""
    if spec.key == "prime-agent" and sys.platform == "win32" and (managed := _prime_agent_install(status.executable)):
        # Windows에서 prime-agent update는 하드코딩된 Git Bash를 요구하므로 공식 PowerShell 설치기로 기존 prefix를 갱신함.
        shell = _which("pwsh") or _which("powershell")
        if not shell:
            return None, tr("PowerShell is required to update Prime Agent.", "Prime Agent 업데이트에는 PowerShell이 필요합니다.")
        prefix = str(managed[0]).replace("'", "''")
        script = (
            "$ErrorActionPreference = 'Stop'; $global:LASTEXITCODE = 0; "
            f"$env:PRIME_AGENT_RUST_PREFIX = '{prefix}'; "
            f"& ([scriptblock]::Create((irm {_INSTALL_SCRIPTS['prime-agent'][1]}))); "
            "exit $LASTEXITCODE"
        )
        return UpdateCommand((shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script), script), ""
    if spec.key == "kiro" and sys.platform != "win32":
        base = Path.home() if home is None else home
        location = status.executable.parent.resolve() / status.executable.name
        if (location.parent == (base / ".local/bin").resolve() and not status.executable.is_symlink()
                and _is_native_binary(status.executable, _UNIX_MAGIC)):
            # 사용자 설치본은 공식 스크립트를 --force로 다시 실행하여 교체 확인 질문 없이 최신 버전을 설치함.
            if not _which("curl") or not (bash := _which("bash")):
                return None, tr("curl and bash are required to update Kiro CLI.", "Kiro CLI 업데이트에는 curl과 bash가 필요합니다.")
            script = f"curl -fsSL {_INSTALL_SCRIPTS['kiro'][0]} | bash -s -- --force"
            return UpdateCommand((bash, "-o", "pipefail", "-c", script), script), ""
    if spec.key == "vibe":
        # 내장 vibe update는 터미널에서 확인을 받아야 하므로 uv tool로 직접 갱신함.
        if _uv_tool_receipt(status.executable, Path.home() if home is None else home):
            return _uv_tool_command(status.executable, "upgrade")
        return None, _unknown_update_method(spec.name, status.executable.resolve(), "uv tool/Homebrew")
    if spec.key == "qwen" and sys.platform == "win32":
        if root := _qwen_standalone(status.executable):
            return _qwen_windows_update(status.executable, root)
        executable = str(status.executable).replace("'", "''")
        return _qwen_windows_command(f"& '{executable}' update")
    if spec.key in ("claude", "commandcode", "opencode", "pi-bolt", "openclaw", "cline"):
        # OpenClaw 자체 updater는 nvm의 상위 Git 저장소를 소스 설치로 오인하므로 npm 설치본은 npm으로 갱신함.
        names = _package_names(spec.key)
        command = _package_update(status.executable, names)
        # Command Code는 의존성 로딩 오류로 자체 update도 실패할 수 있으므로 기존 패키지 관리자로 갱신함.
        # Cline 자체 update는 실패 시 실행 파일이 사라질 수 있으므로 설치한 패키지 관리자로 직접 갱신함.
        if command and (spec.key in ("commandcode", "pi-bolt", "cline") or command.argv[1] == "install"):
            if command.argv[1] == "install":
                package = command.argv[-1].removesuffix("@latest")
                argv = (*command.argv[:-1], *_npm_install_options(package), command.argv[-1])
                command = UpdateCommand(argv, " ".join(argv))
            return command, ""
        if command is None and (
            "node_modules" in _shim_target(status.executable).parts
            or any((status.executable.parent / "node_modules" / package / "package.json").is_file() for package in names)
        ):
            return None, tr(f"Could not find the npm/Bun required to update the {spec.name} package install.",
                            f"{spec.name} 패키지 설치 경로에서 업데이트에 필요한 npm/Bun을 찾을 수 없습니다.")
    if spec.key == "grok" and "node_modules" in _shim_target(status.executable).parts:
        # 커뮤니티 grok-cli 등 npm 패키지도 grok 명령을 설치하므로 Grok Build의 자체 업데이트를 실행하지 않음.
        return None, tr("The grok command installed from an npm package is not Grok Build, so it is not updated.",
                        "npm 패키지로 설치된 grok 명령은 Grok Build가 아니므로 업데이트하지 않습니다.")
    if spec.key == "codex" and status.executable.resolve().is_relative_to((_codex_packages(home) / "standalone").resolve()):
        # 공식 설치 스크립트 설치는 codex update가 같은 스크립트를 비대화형으로 다시 실행하여 갱신함.
        argv = (str(status.executable), "update")
        return UpdateCommand(argv, "codex update"), ""
    if spec.update_args:
        argv = (str(status.executable), *spec.update_args)
        return UpdateCommand(argv, " ".join((status.executable.name, *spec.update_args))), ""
    if spec.key == "antigravity" and status.executable.stem.lower() == "agy":
        # Windows에서는 agy.EXE처럼 확장자가 붙으므로 stem으로 비교함.
        argv = (str(status.executable), "update")
        return UpdateCommand(argv, "agy update"), ""
    packages = {
        "codex": ("@openai/codex",),
        "crush": ("@charmland/crush",),
    }
    if spec.key in packages:
        command = _package_update(status.executable, packages[spec.key])
        if command:
            return command, ""
        return None, _unknown_update_method(spec.name, status.executable.resolve(), "npm/Bun/Homebrew")
    return None, tr("Automatic update is not supported because this tool updates differently per install method.",
                    "이 도구는 설치 방식별 업데이트가 달라 자동 업데이트를 지원하지 않습니다.")


async def _kill_update_tree(process: asyncio.subprocess.Process) -> None:
    """취소된 명령의 프로세스 트리를 정리함. 별도 세션으로 분리된 프로세스는 제외함."""
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.returncode is None:
        try:
            killer = await asyncio.create_subprocess_exec(
                "taskkill", "/PID", str(process.pid), "/T", "/F",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        except OSError:
            pass
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
    await process.wait()


async def run_update(
    command: UpdateCommand,
    timeout: float = 1800,
    on_output: Callable[[str], None] | None = None,
) -> CommandResult:
    process: asyncio.subprocess.Process | None = None
    scratch = _scratch_directory()
    try:
        process = await asyncio.create_subprocess_exec(
            *command.argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL,
            cwd=scratch.name,
            env={**os.environ, "NO_COLOR": "1", "PYTHONIOENCODING": "utf-8"},
            start_new_session=os.name == "posix",
        )

        async def consume_output() -> str:
            assert process is not None and process.stdout is not None
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            output_parts: list[str] = []
            pending = ""
            while chunk := await process.stdout.read(1024):
                text = decoder.decode(chunk)
                output_parts.append(text)
                pending += text.replace("\r", "\n")
                while "\n" in pending:
                    line, pending = pending.split("\n", 1)
                    if on_output is not None and line:
                        on_output(line)
            final = decoder.decode(b"", final=True)
            output_parts.append(final)
            pending += final
            if on_output is not None and pending:
                on_output(pending)
            await process.wait()
            return "".join(output_parts).strip()

        output = await asyncio.wait_for(consume_output(), timeout=timeout)
    except asyncio.CancelledError:
        if process is not None:
            await _kill_update_tree(process)
        raise
    except asyncio.TimeoutError:
        if process is not None:
            await _kill_update_tree(process)
        message = tr(f"Stopped after exceeding the command time limit ({timeout:g}s). Changes are not rolled back, "
                     "so check the installation state.",
                     f"명령 실행 제한 시간({timeout:g}초)을 초과하여 중단했습니다. 변경 사항은 롤백되지 않으므로 설치 상태를 확인해 주세요.")
        if on_output is not None:
            on_output(message)
        return CommandResult(124, message)
    except OSError as error:
        message = tr(f"Failed to run the command: {error}", f"명령을 실행하지 못했습니다: {error}")
        if on_output is not None:
            on_output(message)
        return CommandResult(127, message)
    finally:
        scratch.cleanup()
    return CommandResult(process.returncode or 0, output)
