"""에이전트별 최신 릴리스 버전 조회 및 설치 버전 비교."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import os
from pathlib import Path
import platform
import re
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from typing import Mapping, Sequence

from . import __version__
from .core import PACKAGES, VIBE_PACKAGE, AgentStatus, StatusKind, _config_root
from .i18n import tr
from .self_update import _ssl_context

LATEST_TIMEOUT = 10
CACHE_SECONDS = 3600
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
OFFLINE_VARIABLE = "AGENTUP_OFFLINE"

# 문장 끝 마침표("Copilot CLI 1.0.117.")는 허용하고 네 번째 숫자 마디나 해시 접미사는 제외함.
_SEMVER = re.compile(
    r"(?<![\w.-])v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)(?![\w+-]|\.\w)"
)
_PI_BOLT = re.compile(r"Pi-Bolt\s+v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)(?![\w+-]|\.\w)")
_GITHUB_SOURCES = {
    "hermes": ("NousResearch/hermes-agent", "v"),
    "goose": ("aaif-goose/goose", "v"),
    "ante": ("AntigmaLabs/ante", "v"),
    "prime-agent": ("PrimeIntellect-ai/prime-agent", "v"),
    "jcode": ("1jehuang/jcode", "v"),
}


class LatestError(Exception):
    """최신 버전 조회 실패."""


@dataclass(frozen=True, slots=True)
class ReleaseSource:
    kind: str
    name: str
    tag: str = "latest"
    prefix: str = ""


def parse_version(key: str, text: str) -> str | None:
    """--version 출력에서 비교용 semver 추출. Pi-Bolt는 앞쪽 Pi 코어 버전 대신 자체 버전 사용."""
    match = (_PI_BOLT if key == "pi-bolt" else _SEMVER).search(text or "")
    return match.group(1) if match else None


def _identifiers(version: str) -> tuple[list[str], list[str]] | None:
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?", version.strip())
    if not match:
        return None
    return list(match.group(1, 2, 3)), match.group(4).split(".") if match.group(4) else []


def _compare_identifier(left: str, right: str) -> int:
    if left.isdigit() and right.isdigit():
        return (int(left) > int(right)) - (int(left) < int(right))
    if left.isdigit() != right.isdigit():
        return -1 if left.isdigit() else 1
    return (left > right) - (left < right)


def compare_versions(left: str, right: str) -> int:
    """semver 순서 비교. 형식이 올바르지 않으면 같은 버전으로 간주함."""
    parsed_left, parsed_right = _identifiers(left), _identifiers(right)
    if parsed_left is None or parsed_right is None:
        return 0
    for a, b in zip(parsed_left[0], parsed_right[0]):
        if result := _compare_identifier(a, b):
            return result
    pre_left, pre_right = parsed_left[1], parsed_right[1]
    if not pre_left or not pre_right:
        return (not pre_left) - (not pre_right)
    for a, b in zip(pre_left, pre_right):
        if result := _compare_identifier(a, b):
            return result
    return (len(pre_left) > len(pre_right)) - (len(pre_left) < len(pre_right))


def _agy_platform() -> str | None:
    systems = {"Linux": "linux", "Darwin": "darwin", "Windows": "windows"}
    machines = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
    system = systems.get(platform.system())
    machine = machines.get(platform.machine().lower())
    return f"{system}_{machine}" if system and machine else None


def _ori_channel(status: AgentStatus, home: Path) -> str:
    """Ori 업데이트 채널 결정(ORI_CHANNEL, config.json, earlyAccess, 설치 버전 순)."""
    if (channel := os.environ.get("ORI_CHANNEL", "").strip()) in ("stable", "alpha"):
        return channel
    config: dict = {}
    try:
        loaded = json.loads((home / ".ori/config.json").read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            config = loaded
    except (OSError, UnicodeError, ValueError):
        pass
    config_env = config.get("env") if isinstance(config.get("env"), dict) else {}
    for candidate in (config_env.get("ORI_CHANNEL"), config.get("channel")):
        if isinstance(candidate, str) and (value := candidate.strip()) in ("stable", "alpha"):
            return value
    early_access = config.get("earlyAccess")
    if isinstance(early_access, bool):
        if early_access:
            return "alpha"
    elif isinstance(early_access, (int, float)) and early_access != 0:
        return "alpha"
    elif isinstance(early_access, str) and early_access.strip().lower() not in ("", "0", "false"):
        return "alpha"
    installed = parse_version("ori", status.version)
    if installed and "-alpha" in installed:
        return "alpha"
    return "stable"


def release_source(status: AgentStatus, *, home: Path | None = None) -> ReleaseSource | None:
    """에이전트의 자체 업데이트 명령이 설치하는 릴리스 출처."""
    key = status.spec.key
    if key in _GITHUB_SOURCES:
        repository, prefix = _GITHUB_SOURCES[key]
        return ReleaseSource("github", repository, prefix=prefix)
    if key == "antigravity":
        target = _agy_platform()
        return ReleaseSource("agy", target) if target else None
    if key == "grok":
        # grok update는 config.toml의 [cli] channel(기본 stable) 채널 버전을 설치함.
        base = Path(os.environ.get("HOME", Path.home())) if home is None else home
        try:
            config = tomllib.loads((_config_root(status.spec, base) / "config.toml").read_text(encoding="utf-8"))
        except (OSError, UnicodeError, tomllib.TOMLDecodeError):
            config = {}
        cli = config.get("cli")
        channel = cli.get("channel") if isinstance(cli, dict) else None
        return ReleaseSource("grok", channel if channel in ("alpha", "enterprise") else "stable")
    if key == "ori":
        base = Path(os.environ.get("HOME", Path.home())) if home is None else home
        return ReleaseSource("ori", _ori_channel(status, base))
    if key == "kiro":
        # 공식 설치 스크립트와 같은 stable 채널 매니페스트를 조회함.
        return ReleaseSource("kiro", "stable")
    if key == "vibe":
        return ReleaseSource("pypi", VIBE_PACKAGE)
    if key == "opencode":
        # 1.x는 opencode-ai, 2.x 이상은 @opencode/cli 패키지로 배포됨.
        installed = parse_version(key, status.version)
        major = int(installed.split(".")[0]) if installed else 2
        return ReleaseSource("npm", PACKAGES[key] if major >= 2 else "opencode-ai")
    if key == "claude":
        # 사용자가 stable 채널을 선택하면 자체 업데이트도 stable 배포만 설치함.
        base = Path(os.environ.get("HOME", Path.home())) if home is None else home
        try:
            settings = json.loads((base / ".claude/settings.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            settings = {}
        channel = settings.get("autoUpdatesChannel") if isinstance(settings, dict) else None
        return ReleaseSource("npm", PACKAGES[key], tag="stable" if channel == "stable" else "latest")
    if key in PACKAGES:
        return ReleaseSource("npm", PACKAGES[key])
    return None


def _source_url(source: ReleaseSource) -> str:
    if source.kind == "npm":
        return f"https://registry.npmjs.org/-/package/{urllib.parse.quote(source.name, safe='@')}/dist-tags"
    if source.kind == "github":
        return f"https://api.github.com/repos/{source.name}/releases/latest"
    if source.kind == "agy":
        return f"https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/{source.name}.json"
    if source.kind == "grok":
        return f"https://x.ai/cli/{source.name}"
    if source.kind == "ori":
        if source.name == "alpha":
            return "https://raw.githubusercontent.com/OpenRouterLabs/ori-releases/main/version-alpha"
        return "https://openrouter.ai/labs/ori/version"
    if source.kind == "pypi":
        return f"https://pypi.org/pypi/{urllib.parse.quote(source.name)}/json"
    if source.kind == "kiro":
        return f"https://prod.download.cli.kiro.dev/{source.name}/latest/manifest.json"
    raise LatestError(tr(f"Unsupported release source: {source.kind}", f"지원하지 않는 릴리스 출처: {source.kind}"))


def _fetch(url: str, accept: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": f"agentup/{__version__}", "Accept": accept})
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_ssl_context()))
    try:
        with opener.open(request, timeout=LATEST_TIMEOUT) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        raise LatestError(f"{url}: {error}") from error
    if len(body) > MAX_RESPONSE_BYTES:
        raise LatestError(tr(f"{url}: response size limit exceeded", f"{url}: 응답 크기 제한 초과"))
    return body


def _fetch_json(url: str) -> object:
    accept = "application/vnd.github+json" if url.startswith("https://api.github.com/") else "application/json"
    body = _fetch(url, accept)
    try:
        return json.loads(body)
    except (ValueError, UnicodeError) as error:
        raise LatestError(tr(f"{url}: not JSON", f"{url}: JSON 형식이 아님")) from error


def _fetch_text(url: str) -> str:
    """버전 한 줄만 담은 텍스트 응답(Grok 채널 포인터 등)의 첫 줄."""
    try:
        lines = _fetch(url, "text/plain").decode("utf-8").splitlines()
    except UnicodeError as error:
        raise LatestError(tr(f"{url}: not text", f"{url}: 텍스트 형식이 아님")) from error
    return lines[0].strip() if lines else ""


def fetch_latest(source: ReleaseSource) -> str:
    """출처에서 최신 안정 버전을 조회함. 실패 시 LatestError 발생."""
    if source.kind in ("grok", "ori"):
        value = _fetch_text(_source_url(source))
        if _identifiers(value) is None or value.startswith("v"):
            raise LatestError(tr(f"{source.name}: invalid version format ({value!r})", f"{source.name}: 버전 형식 오류 ({value!r})"))
        return value
    data = _fetch_json(_source_url(source))
    if not isinstance(data, dict):
        raise LatestError(tr(f"{source.name}: invalid response format", f"{source.name}: 응답 형식 오류"))
    if source.kind == "npm":
        value = data.get(source.tag)
    elif source.kind == "github":
        tag = data.get("tag_name")
        value = tag[len(source.prefix):] if isinstance(tag, str) and tag.startswith(source.prefix) else None
    elif source.kind == "pypi":
        info = data.get("info")
        value = info.get("version") if isinstance(info, dict) else None
    else:
        value = data.get("version")
    if not isinstance(value, str) or _identifiers(value) is None or value.startswith("v"):
        raise LatestError(tr(f"{source.name}: invalid version format ({value!r})", f"{source.name}: 버전 형식 오류 ({value!r})"))
    return value


_cache: dict[ReleaseSource, tuple[float, str | None]] = {}
_cache_lock = threading.Lock()


def _cached_latest(source: ReleaseSource, refresh: bool) -> tuple[str | None, str]:
    """실패도 캐시하여 오프라인 환경에서 새로고침마다 제한 시간을 기다리지 않도록 함."""
    now = time.monotonic()
    with _cache_lock:
        entry = _cache.get(source)
    if entry and not refresh and now - entry[0] < CACHE_SECONDS:
        return entry[1], ""
    try:
        value, error = fetch_latest(source), ""
    except LatestError as failure:
        value, error = None, str(failure)
    with _cache_lock:
        _cache[source] = (now, value)
    return value, error


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def latest_versions(
    statuses: Sequence[AgentStatus],
    *,
    refresh: bool = False,
    env: Mapping[str, str] | None = None,
) -> tuple[dict[str, str | None], list[str]]:
    """설치된 에이전트별 최신 버전과 조회 오류 목록. 조회 실패한 에이전트 값은 None."""
    if (os.environ if env is None else env).get(OFFLINE_VARIABLE):
        return {}, []
    sources = {status.spec.key: source for status in statuses
               if status.status == StatusKind.INSTALLED and (source := release_source(status))}
    unique = list(dict.fromkeys(sources.values()))
    if not unique:
        return {}, []
    with ThreadPoolExecutor(max_workers=min(8, len(unique))) as pool:
        results = dict(zip(unique, pool.map(lambda source: _cached_latest(source, refresh), unique)))
    errors = list(dict.fromkeys(error for _, error in results.values() if error))
    return {key: results[source][0] for key, source in sources.items()}, errors


def is_outdated(status: AgentStatus, latest: str | None) -> bool | None:
    """설치 버전이 최신보다 낮으면 True, 같거나 높으면 False, 판단할 수 없으면 None."""
    if status.status != StatusKind.INSTALLED or not latest:
        return None
    installed = parse_version(status.spec.key, status.version)
    if installed is None:
        return None
    return compare_versions(installed, latest) < 0
