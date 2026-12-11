# agentup

[English](README.md) | **한국어**

![agentup 실행 화면](docs/images/screenshot-ko.png)

AI 코딩 에이전트의 설치 상태·버전·LLM 프로바이더를 확인하고, 설치·업데이트·삭제와 글로벌 지침 동기화를 수행하는 터미널 앱.

## 설치

Git·Python·uv 없이 설치 가능. 아래 명령은 버전 지정 없이 **최신 안정 버전**을 설치함.

### Linux / WSL2 / macOS

```bash
curl --fail --location --proto '=https' --proto-redir '=https' \
  https://github.com/workingdad365/agentup-releases/releases/latest/download/install.sh \
  -o install-agentup.sh &&
sh install-agentup.sh &&
"$HOME/.local/bin/agentup"
```

### Windows PowerShell

#### PowerShell 7.x

`&&`로 앞 단계가 성공했을 때만 다음 명령 실행.

```powershell
Invoke-WebRequest -UseBasicParsing -ErrorAction Stop `
  https://github.com/workingdad365/agentup-releases/releases/latest/download/install.ps1 `
  -OutFile install-agentup.ps1 &&
powershell -NoProfile -ExecutionPolicy Bypass -File .\install-agentup.ps1 &&
& "$env:LOCALAPPDATA\agentup\bin\agentup.cmd"
```

#### Windows PowerShell 5.1

`&&`를 지원하지 않으므로 스크립트 블록과 종료 코드 검사로 실패 시 중단.

```powershell
& {
    Invoke-WebRequest -UseBasicParsing -ErrorAction Stop `
      https://github.com/workingdad365/agentup-releases/releases/latest/download/install.ps1 `
      -OutFile install-agentup.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File .\install-agentup.ps1
    if ($LASTEXITCODE -ne 0) { throw '설치 실패로 실행 중단' }
    & "$env:LOCALAPPDATA\agentup\bin\agentup.cmd"
}
```

설치 후 새 터미널에서는 `agentup`으로 실행 가능. PATH 자동 등록을 원하지 않으면 `--no-path` / `-NoPath` 사용. fish 등 bash·zsh 이외의 셸에서는 `~/.local/bin`을 PATH에 직접 추가함.

기존 uv 설치를 확인하면 새 패키지 검증 후 자동으로 `uv tool uninstall agentup`을 실행하고 릴리스 설치를 계속함. 전환 실패 시 기존 uv 환경과 실행기를 복구함. uv 소유로 확인되지 않은 실행기는 자동 삭제하지 않음.

| 환경 | 요구 사항 |
|---|---|
| Linux / WSL2 | x86_64·ARM64: glibc 2.28 이상(Rocky Linux 8·9 포함) |
| macOS | Intel 또는 Apple Silicon |
| Windows | x64, PowerShell 5.1 이상. ARM64는 x64 에뮬레이션 사용 |
| Linux / macOS 설치 도구 | curl, unzip/zipinfo, sha256sum 또는 shasum |

실행 패키지는 [공개 릴리스](https://github.com/workingdad365/agentup-releases/releases)에서 다운로드 가능. 소스 코드는 [workingdad365/agentup](https://github.com/workingdad365/agentup)에 공개되어 있음. 배포 저장소에는 실행 패키지만 올리므로, 배포 저장소에서 GitHub가 자동 생성하는 `Source code` 압축 파일에는 앱 소스가 포함되지 않음. OS 코드 서명·공증은 제공하지 않으므로 보안 정책에 따라 실행 허용이 필요할 수 있음.

Linux 배포본은 GLIBC 2.28 기반 manylinux 컨테이너에서 생성하고, Rocky Linux 8·9에서 ZIP 추출 후 `--version`·`--self-check` 실행을 검증함. 기존 Ubuntu 기반 배포본의 `GLIBC_2.35`·`GLIBC_2.38` 오류는 호환 빌드가 반영된 릴리스 설치가 필요함.

### agents-status에서 이전

이 앱의 이전 이름은 `agents-status`임. `agents-status` 1.0.63 이하 버전은 앱 업데이트로 agentup에 도달할 수 없으므로 위 설치 명령을 한 번 실행함.

저장소는 다음과 같이 이전함. 이전 소스 저장소 주소는 GitHub가 새 주소로 자동 연결함. 이전 배포 저장소는 기존 버전을 위해 그대로 보존하며, 새 버전은 새 배포 저장소에만 게시함.

| 용도 | 이전 | 현재 |
|---|---|---|
| 소스 | `workingdad365/agents-status` | [`workingdad365/agentup`](https://github.com/workingdad365/agentup) |
| 배포 | `workingdad365/agents-status-releases` | [`workingdad365/agentup-releases`](https://github.com/workingdad365/agentup-releases) |

- 새 설치가 성공한 뒤에만 이전 관리형 설치(Linux `~/.local/share/agents-status`, macOS `~/Library/Application Support/agents-status`, Windows `%LOCALAPPDATA%\agents-status`와 각 실행기)를 삭제함. 이전 앱이 업데이트 작업 중이면 삭제하지 않고 안내만 표시함.
- Linux·macOS 셸 설정의 `# agents-status PATH` 블록은 `# agentup PATH`로 이름만 바꿔 재사용함. Windows는 사용자 PATH에서 이전 `bin` 항목을 제거함.
- 처음 실행할 때 이전 설정 디렉터리(`agents-status`)를 새 설정 디렉터리(`agentup`)로 복사하므로 직접 편집한 글로벌 지침이 유지됨. 이전 디렉터리는 삭제하지 않음.
- uv 등 관리형이 아닌 방식으로 설치한 `agents-status` 명령은 삭제하지 않고 위치만 안내함.

## 조작

| 키 / 버튼 | 기능 |
|---|---|
| `↑` / `↓` | 에이전트 선택 |
| `L` / English | 표시 언어 전환. 선택한 언어는 다음 실행에도 유지 |
| 에이전트 행 더블클릭 | 해당 에이전트의 GitHub 릴리스 또는 공식 변경 내역 페이지 열기 |
| `U` / 설치·업데이트 | 선택한 에이전트 설치 또는 업데이트. 최신 버전이 확인된 에이전트는 비활성화 |
| 전체 업데이트 | 업데이트 가능한 에이전트를 목록 순서대로 업데이트 |
| 삭제 | 프로그램 삭제 및 설정 보존 여부 선택 |
| 지침 동기화 | 선택한 에이전트에 글로벌 지침 반영 |
| 지침 편집 | 글로벌 지침 원본을 외부 편집기로 열기 |
| 전체 동기화 | 지원하는 모든 에이전트에 글로벌 지침 반영 |
| 동기화 시 배포 지침으로 편집본 덮어쓰기 | 체크 시 배포 지침으로 사용자 편집본을 갱신한 뒤 동기화 |
| 기본 설정 적용 | 설치된 Command Code·Crush·OpenCode·OMP에 누락된 기본 설정 추가 |
| 앱 업데이트 확인 / 앱 업데이트 | agentup 자체 업데이트 확인 및 설치 |
| `R` | 설치 상태와 버전 새로고침. 최신 버전도 캐시 없이 다시 조회 |
| 마우스 드래그 / `Ctrl+C` | 하단 로그 선택 및 복사 |
| `Q` | 종료. 작업 중에는 중단 여부 확인 |

- **설치·업데이트:** 설치는 즉시 시작하며, 업데이트는 실행할 명령을 확인한 뒤 진행함. 진행 상황과 오류는 하단 로그에 표시함.
- **삭제:** 확인 창에서 `Y`는 프로그램과 설정·인증·사용 기록을 함께 삭제하고, `N`은 설정을 보존함. `Esc`로 취소 가능.
- **로그 복사:** 드래그 후 버튼을 놓으면 선택한 내용을 복사함. 클립보드 연동을 지원하지 않는 터미널에서는 `Shift`를 누른 채 드래그하여 터미널 자체 선택 기능 사용. tmux에서는 `set -g set-clipboard on` 설정 필요.
- **목록과 브라우저:** 에이전트 이름의 ABC 순으로 표시함. 행 더블클릭은 기본 브라우저로 릴리스 페이지를 열며, WSL에서는 Windows의 기본 브라우저를 사용함. 앱의 텍스트 선택·자동 복사는 하단 로그 영역에만 적용함.
- **작업 중단:** 종료 확인 창에서 중단 여부 선택 가능. 중단하더라도 이미 적용된 설치·업데이트·삭제 내용은 되돌리지 않음.

## 표시 언어

기본 표시 언어는 영어임. 오른쪽 위의 `한국어` 버튼이나 `L` 키를 누르면 한국어로 전환하며, 한국어 화면에서는 같은 위치의 `English` 버튼으로 되돌림. 작업 중에는 전환할 수 없음.

선택한 언어는 설정 디렉터리의 `settings.json`에 저장하여 앱을 다시 시작해도 유지함. 설정 디렉터리는 Linux의 `$XDG_CONFIG_HOME/agentup`(기본 `~/.config/agentup`), macOS의 `~/Library/Application Support/agentup`, Windows의 `%APPDATA%\agentup`임. 저장에 실패하면 현재 실행에서만 전환하고 알림을 표시함.

전환하면 화면 문구와 단축키 설명을 즉시 바꾸고, 프로바이더 표시 등 조회 결과의 문구를 새 언어로 다시 조회함. 이미 기록된 로그는 그대로 유지함. 설치 스크립트의 메시지는 영어로 표시함.

## 앱 업데이트

새 버전이 있으면 알림을 표시하며, **앱 업데이트**에서 승인하면 다운로드·검증 후 재시작함. 새 버전 시작에 실패하면 이전 버전으로 복구함.

앱을 시작할 때마다 GitHub에서 최신 버전을 직접 확인하며 조회 결과를 캐시하지 않음. 버튼으로도 재확인 가능. 에이전트 작업 중에는 앱 업데이트를 시작하지 않으며, 네트워크 연결 실패 시에도 에이전트 관리 기능은 계속 사용 가능.

## 표시 정보

| 항목 | 설명 |
|---|---|
| 상태 | `설치됨`, `업데이트 가능`, `갱신됨`, `설정만`, `미설치` (영어 화면은 `Installed`, `Update available`, `Updated`, `Config only`, `Not installed`) |
| 에이전트 | 도구 이름 |
| 버전 | 설치된 실행 파일에서 조회한 버전 |
| 최신 | 각 에이전트의 배포처에서 조회한 최신 안정 버전 |
| 프로바이더 | 설정에서 확인한 현재 LLM 프로바이더 |
| 실행 파일 | 감지한 실행 파일 경로 |

버전 명령 실행에 실패하거나 응답이 없으면 `조회 실패`로 표시함.

최신 버전은 npm 레지스트리(dist-tags), GitHub 릴리스(Hermes, Goose, Ante, Prime Agent, jcode), PyPI(Mistral Vibe), Antigravity, Kiro CLI 업데이트 매니페스트, Grok Build 및 Ori 채널 버전 파일에서 병렬 조회함. Claude는 `~/.claude/settings.json`의 `autoUpdatesChannel`이 `stable`이면 stable 배포를 기준으로 비교하고, OpenCode는 설치된 주 버전에 맞는 패키지를 사용함. Grok Build는 `~/.grok/config.toml`의 `[cli] channel`(기본 `stable`) 채널과 비교하고, Ori는 `ORI_CHANNEL`, `~/.ori/config.json`(`channel` / `earlyAccess`), 설치된 `-alpha` 버전 순으로 채널(기본 `stable`)을 선택해 비교함. 조회 결과는 1시간 동안 캐시하고 `R` 새로고침 시 다시 조회함. 사내 TLS 검사 환경에서도 앱 업데이트 확인과 같은 인증서 설정을 사용함.

설치 버전이 최신보다 낮으면 상태 열에 자홍색 `업데이트 가능`으로 표시함. 최신 버전 조회에 실패하면 `확인 실패`로 표시하고 개별 업데이트만 허용함. 업데이트 후에도 최신 버전보다 낮으면 로그에 안내함. 네트워크 조회를 끄려면 `AGENTUP_OFFLINE=1` 환경 변수를 설정함.

## 지원 에이전트

Claude, Codex CLI, Command Code, Copilot CLI, OpenCode, Kilo, OMP, Pi, Pi-Bolt, Antigravity, Crush, Hermes, OpenClaw, Kimi Code, Qwen Code, Qoder CLI, Grok Build, Droid, Kiro CLI, Goose, Mistral Vibe, CodeBuddy Code, MiMo Code, Ante, Prime Agent, jcode, Cline CLI, Ori 지원.

에이전트별 공식 설치·업데이트 명령 또는 기존 패키지 관리자를 사용함. 설치 방식을 판별할 수 없으면 자동 변경 대신 사유를 표시함. 에이전트에 따라 npm 등 별도의 실행·설치 도구가 필요할 수 있음.

Command Code의 패키지 설치본은 기존 npm/Bun/Homebrew로 업데이트하여 CLI가 실행되지 않는 상태에서도 재설치 가능함. npm은 기존 설치 경로를 유지함.

OpenClaw의 npm 설치본은 기존 npm과 전역 설치 경로를 유지한 채 `openclaw@latest`로 갱신함. 자체 updater가 상위 nvm Git 저장소를 OpenClaw 소스로 오인하는 문제를 피하며, npm을 찾지 못하면 자체 업데이트로 대체하지 않음. Git/Bun/Homebrew 설치본은 기존 `openclaw update --yes`를 유지함. npm 갱신은 Gateway 중지/재시작이나 `doctor`를 실행하지 않으므로 실행 중인 Gateway는 별도로 안전하게 중지하고 갱신 후 다시 시작해야 함.

**Pi와 Pi-Bolt는 설정·인증·세션·글로벌 지침을 공유함. 어느 쪽에서든 설정 삭제를 선택하면 양쪽에 영향을 줌.**

전체 업데이트는 `업데이트 가능`으로 확인된 에이전트만 클릭 즉시 순차 실행함. 미설치, 최신 버전 사용 중, 버전 비교 불가 또는 업데이트 미지원 에이전트는 명령을 실행하지 않고 건너뜀. 대상이 없으면 버튼을 비활성화함. 개별 실패가 발생해도 다음 에이전트를 계속 처리하며, 완료 후 성공, 실패, 건너뜀 개수와 최신 상태를 표시함. 실행 중에는 다른 작업 버튼을 비활성화하며, 종료 확인 시 현재 업데이트와 남은 작업을 중단함.

개별 또는 전체 업데이트 후 버전 변경이 확인된 에이전트는 상태 열에 청록색 `갱신됨`으로 표시함. 버전이 같거나 전후 버전 조회에 실패하면 새로 표시하지 않음. 표시는 새로고침 후에도 유지하며 앱을 재시작하면 초기화함.

## 기본 설정 적용

설치된 에이전트만 대상으로 다음 설정을 추가함. 기존 키의 값과 다른 설정은 보존하며, 재실행 시 이미 있는 항목은 건너뜀. 잘못된 JSON 파일은 수정하지 않고 로그에 실패를 표시함.

| 에이전트 | 설정 파일 | 추가 항목 |
| --- | --- | --- |
| Command Code | `~/.commandcode/config.json` | `tasteLearning: false` |
| Crush | `~/.config/crush/crush.json` | `options.data_directory: ~/.local/share/crush/project-data`의 절대 경로 |
| OpenCode | `~/.config/opencode/cli.json` | `$schema: https://opencode.ai/v2/cli.json`, `terminal.copy: select` |
| OMP | `~/.omp/agent/config.yml` | `composer.predictions: false`, `spelling.autocomplete: off` |

`XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `CRUSH_GLOBAL_CONFIG` 지정 시 해당 경로를 사용함. Crush는 모든 프로젝트에 공통 데이터 경로를 적용함. Command Code의 프로젝트별 Taste 설정은 사용자 기본값보다 우선함.

## 글로벌 지침 동기화

기본 원본은 앱에 포함된 `GLOBAL_INSTRUCTIONS.md`이며, 사용 중인 원본 경로는 화면과 로그에 표시함. `지침 편집`은 Linux·macOS에서 nano, vi 순으로, Windows에서 edit, notepad 순으로 설치된 편집기를 사용함. 저장 후 편집기를 종료하면 앱으로 돌아오며, `지침 동기화` 또는 `지침 전체 동기화`로 반영함.

기본 원본을 편집할 때 사용자 사본과 복사 당시의 내용 해시(`GLOBAL_INSTRUCTIONS.base.sha256`)를 생성함. 실제로 내용을 수정한 편집본만 이후 실행에서도 우선 사용함. 단순히 열었다 닫거나 같은 내용으로 저장한 경우에는 앱 업데이트 후에도 새 배포 지침을 자동 선택함. BOM과 줄바꿈 형식만 달라진 경우도 미수정으로 취급함. 이전 버전에서 만든 사본도 과거 배포 원문과 내용이 일치하면 새 배포 지침을 사용함. 에이전트에 적용하려면 지침 동기화를 실행해야 함.

사용자 편집본은 Linux의 `$XDG_CONFIG_HOME/agentup/GLOBAL_INSTRUCTIONS.md`(기본 `~/.config`), macOS의 `~/Library/Application Support/agentup/GLOBAL_INSTRUCTIONS.md`, Windows의 `%APPDATA%\agentup\GLOBAL_INSTRUCTIONS.md`에 보관함. 직접 수정한 내용은 앱 업데이트 후에도 유지함. `--instructions`로 지정한 파일은 해당 파일을 직접 편집하고 동기화함. 별도 파일을 사용하려면 실행 시 지정함.

```bash
agentup --instructions /path/to/GLOBAL_INSTRUCTIONS.md
```

```powershell
agentup --instructions C:\path\to\GLOBAL_INSTRUCTIONS.md
```

사용자 수정본을 배포 지침으로 되돌리려면 `동기화 시 배포 지침으로 편집본 덮어쓰기`를 체크한 뒤 `지침 동기화` 또는 `지침 전체 동기화`를 실행함. 편집본을 현재 배포 지침으로 덮어쓰고 기준 해시도 갱신하므로, 이후 직접 수정하지 않으면 다음 배포 지침도 자동 선택함. 체크만으로는 파일을 변경하지 않으며 기본값은 해제 상태임. 체크 상태는 앱 종료 시 초기화되고, 체크를 유지하면 동기화할 때마다 배포 지침으로 다시 덮어씀. `--instructions`로 원본을 지정한 경우 체크박스는 비활성화됨.

동기화 버튼을 누르면 즉시 반영함. **덮어쓰기 대상 파일에 별도 내용을 작성했다면 먼저 백업 필요.**

| 에이전트 | 기본 대상 파일 | 방식 |
|---|---|---|
| Claude | `~/.claude/CLAUDE.md` | 덮어쓰기 |
| Codex CLI | `~/.codex/AGENTS.md` | 덮어쓰기 |
| Command Code | `~/.commandcode/AGENTS.md` | 덮어쓰기 |
| Copilot CLI | `~/.copilot/copilot-instructions.md` | 덮어쓰기 |
| OpenCode | `~/.config/opencode/AGENTS.md` | 덮어쓰기 |
| Kilo | `~/.config/kilo/AGENTS.md` | 덮어쓰기 |
| OMP | `~/.omp/agent/AGENTS.md` | 덮어쓰기 |
| Pi / Pi-Bolt | `~/.pi/agent/AGENTS.md` | 덮어쓰기 |
| Antigravity | `~/.gemini/GEMINI.md` | 덮어쓰기 |
| Crush | `~/.config/crush/CRUSH.md` | 덮어쓰기 |
| Hermes | `~/.hermes/SOUL.md` | 지침 블록만 교체 |
| OpenClaw | `~/.openclaw/workspace/AGENTS.md` | 지침 블록만 교체 |
| Kimi Code | `~/.kimi-code/AGENTS.md` | 덮어쓰기 |
| Qwen Code | `~/.qwen/QWEN.md` | 덮어쓰기 |
| Qoder CLI | `~/.qoder/AGENTS.md` | 덮어쓰기 |
| Grok Build | `~/.grok/AGENTS.md` | 덮어쓰기 |
| Droid | `~/.factory/AGENTS.md` | 덮어쓰기 |
| Kiro CLI | `~/.kiro/steering/AGENTS.md` | 덮어쓰기 |
| Goose | `~/.config/goose/.goosehints` | 덮어쓰기 |
| Mistral Vibe | `~/.vibe/AGENTS.md` | 덮어쓰기 |
| CodeBuddy Code | `~/.codebuddy/CODEBUDDY.md` | 덮어쓰기 |
| MiMo Code | `~/.config/mimocode/AGENTS.md` | 덮어쓰기 |
| Ante | `~/.ante/AGENTS.md` | 덮어쓰기 |
| Prime Agent | `~/.prime/agent/AGENTS.md` | 덮어쓰기 |
| jcode | `~/.jcode/prompt-overlay.md` | 덮어쓰기 |
| Cline CLI | `~/.cline/rules/AGENTS.md` | 덮어쓰기 |
| Ori | 미지원(건너뜀) | - |

Hermes는 `HERMES_HOME`을 우선하며 Windows 기본 경로는 `%LOCALAPPDATA%\hermes`. Crush는 `CRUSH_GLOBAL_CONFIG`·`CRUSH_GLOBAL_DATA`와 XDG 경로 설정을 반영함.

WSL에서 npm 등 패키지 관리자로 OpenCode를 설치하거나 업데이트하면 설치된 실행 파일을 `~/.opencode/bin/opencode`에 심볼릭 링크로 연결함. OpenCode Desktop의 WSL 서버 추가가 이 경로만 확인하기 때문임. 이 경로에 공식 설치본이 있으면 그대로 두고, OpenCode 삭제 시 연결 링크도 함께 삭제함.

Kimi Code·Qwen Code·Qoder CLI는 공식 설치 스크립트를 사용하며 각각 `kimi upgrade --yes`, `qwen update`, `qodercli update`로 갱신함. npm/Bun/Homebrew 설치가 확인되면 해당 패키지 관리자로 갱신·삭제함. 설정과 지침 경로는 각각 `KIMI_CODE_HOME`, `QWEN_HOME`, `QODER_CONFIG_DIR`을 반영함. Qoder의 프로바이더는 `settings.json`의 `model.name`에서 제공자 접두사를 읽으며, 기본 서비스 모델은 `qoder`로 표시함.

Grok Build, Droid, Kiro CLI, Goose, MiMo Code, Prime Agent, jcode, Ori는 공식 설치 스크립트로 설치하고, Ante는 Linux/macOS(Windows는 WSL)에서 공식 설치 스크립트로 설치함. CodeBuddy Code와 Cline CLI는 공식 안내에 따라 npm 패키지로 설치함. Mistral Vibe는 Linux/macOS에서 공식 설치 스크립트를, Windows에서는 `uv tool install --python 3.14 mistral-vibe`를 사용함.

| 에이전트 | 업데이트 | 설정/지침 경로 변경 | 프로바이더 표시 |
|---|---|---|---|
| Grok Build | `grok update` | `GROK_HOME` | 기본 모델에 사용자 정의 `base_url`이 있으면 `openai 호환 (주소)`, 그 외 `xai` |
| Droid | `droid update` | - | BYOK 모델(`custom:`)은 `customModels`의 `provider`, 그 외 `factory` |
| Kiro CLI | 사용자 설치본은 공식 스크립트 `--force` 재실행, 그 외 `kiro-cli update` | `KIRO_HOME` | `kiro` |
| Goose | `goose update` | `GOOSE_PATH_ROOT`, XDG 경로 | `GOOSE_PROVIDER` 환경 변수, `active_provider` 순 |
| Mistral Vibe | `uv tool upgrade mistral-vibe` | `VIBE_HOME` | `active_model`과 일치하는 모델의 `provider`, 그 외 `mistral` |
| CodeBuddy Code | `codebuddy update` | `CODEBUDDY_CONFIG_DIR` | 사용자 정의 모델은 `models.json`의 `vendor`, 그 외 `codebuddy` 또는 `codebuddy (접속 환경)` |
| MiMo Code | `mimo upgrade` | `MIMOCODE_HOME`, XDG 경로 | `model`의 제공자 접두사, 없으면 최근 사용 모델 |
| Ante | `ante update` | `ANTE_HOME`, `ANTE_PROFILE` | `settings.json`(또는 프로필)의 `provider`, 없으면 저장된 자격 증명 기반 추정 |
| Prime Agent | Unix는 `prime-agent update`, Windows 공식 설치본은 공식 PowerShell 스크립트 재실행 | `PRIME_AGENT_CODING_AGENT_DIR` | `PRIME_AGENT_MODEL_PROVIDER`, `settings.json`의 `defaultProvider`, `auth.json` 순 |
| jcode | `jcode update` | `JCODE_HOME` | `JCODE_PROVIDER`, `config.toml`의 `default_provider`, `default_model` 접두사, 저장된 인증 파일 순 |
| Cline CLI | 기존 npm/Bun/Homebrew로 갱신, 판별 불가 시 `cline update` | `CLINE_DIR`, `CLINE_DATA_DIR` | `data/settings/providers.json`의 `lastUsedProvider`, 없으면 설정된 프로바이더 기반 추정 |
| Ori | `ori update` | `ORI_STATE_DIR`(설정 삭제 시 상태 디렉터리 포함) | `openrouter`, 사용자 정의 엔드포인트나 비-글로벌 리전 설정 시 `openrouter (엔드포인트/리전)` |

npm/Bun/Homebrew 설치가 확인되면 Kimi Code, Qwen Code, Qoder CLI와 같이 해당 패키지 관리자로 갱신하고 삭제함. Goose와 jcode의 자체 업데이트는 Homebrew 설치본을 덮어쓰거나 중복 설치하므로 Homebrew 설치는 `brew upgrade`를 사용함. Prime Agent의 Windows 자체 업데이트는 고정 경로의 Git Bash를 요구하므로 Windows 공식 설치본은 기존 `PRIME_AGENT_RUST_PREFIX`를 유지한 채 공식 PowerShell 스크립트를 재실행함. Kiro CLI 공식 스크립트는 기존 설치가 있으면 교체 여부를 묻기 때문에 사용자 설치본(`~/.local/bin/kiro-cli`)의 업데이트에는 `--force`를 붙임. Goose 설치 스크립트는 대화형 `goose configure`를 실행하지 않도록 `CONFIGURE=false`로 실행함. Vibe의 `vibe update`는 터미널 확인이 필요하므로 uv로 직접 갱신함. Cline CLI의 자체 업데이트는 실패하면 실행 파일이 사라질 수 있어 패키지 설치본은 기존 패키지 관리자와 설치 경로로 직접 갱신함. 플랫폼별 실행 파일을 optional 의존성과 postinstall 스크립트로 받으므로 npm 갱신에는 `--include=optional`과 스크립트 허용 옵션을 붙임. Cline 설정 디렉터리(`~/.cline`)는 Cline IDE 확장 등 다른 Cline 앱과 공유하므로 설정 삭제 시 함께 영향을 받음. MiMo Code는 실행할 때마다 내장 라이브러리를 임시 디렉터리에 풀고 남기므로, 버전 조회는 전용 임시 디렉터리를 지정해 실행하고 조회 후 삭제함.

새 터미널을 열기 전에도 확인할 수 있도록 PATH에 없으면 공식 설치 위치(`~/.grok/bin`, `~/.local/bin`, `~/.mimocode/bin`, `~/.ante/bin`, Windows의 `%USERPROFILE%\bin`, `%LOCALAPPDATA%\Kiro-Cli`, `%LOCALAPPDATA%\codebuddy\bin`, `%LOCALAPPDATA%\jcode\bin` 등)를 직접 확인함. `grok` 명령이 npm 패키지(커뮤니티 grok-cli 등)이면 Grok Build가 아니므로 업데이트하지 않음.

공식 설치본의 삭제 범위는 다음과 같음. 설정 삭제를 선택하지 않으면 설정, 인증, 세션은 보존함.

- **Grok Build:** `~/.grok/bin`, `~/.grok/downloads`와 PATH에 추가된 `grok`, `agent` 링크. Windows는 번들 MinGit(`%LOCALAPPDATA%\grok\git`)도 삭제함
- **Droid, Kiro CLI:** 실행 파일만 삭제함. Windows용 Kiro CLI는 사용자 단위 MSI(`%LOCALAPPDATA%\Kiro-Cli`, 사용자 PATH 등록)로 설치되며, 이 폴더가 데이터 디렉터리를 겸하므로 앱에서 삭제하지 않음. Windows 설정의 앱 목록에서 먼저 삭제한 뒤 설정까지 지우려면 앱에서 다시 삭제(Y)를 선택함. 삭제를 누르면 이 절차를 알림과 로그로 안내함
- **Goose:** 실행 파일과 `.old` 백업. 현재 Windows 설치 파일은 `goose.exe`만 포함함. 이전 설치기(gnu 빌드)가 복사한 MinGW 런타임 DLL은 다른 프로그램과 함께 쓸 수 있어 보존하고, 남아 있으면 삭제 확인 창과 삭제 완료 후 로그에 안내함
- **Mistral Vibe:** `uv tool uninstall mistral-vibe`
- **CodeBuddy Code:** 네이티브 설치본은 진입점과 `versions` 디렉터리
- **MiMo Code:** `~/.mimocode/bin`
- **Ante:** 기본 설치 경로인 `~/.ante/bin`(커스텀 설치 경로는 실행 파일만 삭제)
- **Prime Agent:** 삭제 전 `prime-agent shutdown --force`로 데몬을 중지한 뒤 `<prefix>/bin/prime-agent`(Windows는 `.cmd` 포함) 런처와 `<prefix>/share/prime-agent` 및 롤백/락 파일 삭제. `~/.prime/agent` 외의 `~/.prime/config.json`은 보존함
- **jcode:** 삭제 전 `jcode server stop --force`로 백그라운드 서버를 중지한 뒤 런처(`~/.local/bin/jcode`, Windows는 `%LOCALAPPDATA%\jcode\bin`)와 `builds` 디렉터리 삭제
- **Cline CLI:** 삭제 전 `cline hub stop`으로 hub 데몬을 중지한 뒤 패키지 관리자로 삭제
- **Ori:** 공용 `~/.local/bin` 디렉터리는 유지하고 단일 실행 파일(`~/.local/bin/ori` 또는 `$ORI_INSTALL_DIR/ori`, 존재하는 경우 `.old` 백업 및 실행 심볼릭 링크 포함)만 삭제. Homebrew 설치본은 `brew uninstall`로 삭제

Windows에서 Qwen Code의 공식 설치 / 자체 업데이트 명령은 Windows PowerShell 5.1로 실행하고, 자식 프로세스의 `PSModulePath`를 해당 셸의 기본 모듈 경로로 제한함. PowerShell 7용 압축 모듈이 상속되어 발생하는 `ExtractToDirectory` 오류를 방지함. standalone 설치의 업데이트는 npm 레지스트리에서 최신 버전을 조회한 뒤 공식 설치기에 버전과 기존 설치 경로를 전달함. 자체 updater의 종료 후 교체 대기를 피하며 설정과 사용자 PATH를 보존함.

블록 교체는 `GLOBAL_INSTRUCTIONS:BEGIN`과 `GLOBAL_INSTRUCTIONS:END` 마커 사이만 갱신하며 나머지 내용을 보존함. 원본 파일이 비어 있거나 읽을 수 없으면 동기화하지 않음.

## 제거

앱 종료 후 아래 설치 경로와 실행기를 삭제하고 PATH 등록을 제거함. 에이전트 자체 설치와 설정은 별도로 유지됨.

| 환경 | 설치 경로 | 실행기 |
|---|---|---|
| Linux / WSL2 | `~/.local/share/agentup` | `~/.local/bin/agentup` |
| macOS | `~/Library/Application Support/agentup` | `~/.local/bin/agentup` |
| Windows | `%LOCALAPPDATA%\agentup` | 설치 경로의 `bin\agentup.cmd` |

Linux·macOS는 셸 설정의 `# agentup PATH`부터 `# agentup PATH end`까지 제거함. Windows는 사용자 PATH에서 해당 `bin` 항목을 제거함. 공용 `~/.local/bin` 디렉터리 자체는 삭제하지 않음. 언어 설정과 편집한 지침까지 지우려면 [표시 언어](#표시-언어)에 적은 설정 디렉터리를 삭제함.

## 개발 및 테스트

Python 3.13.x와 [uv](https://docs.astral.sh/uv/) 필요.

```bash
uv sync
uv run agentup
uv run python -m unittest -v
```

실행 스크립트 `./agentup.sh` 또는 `.\agentup.ps1`도 사용 가능. 설치 테스트에는 unzip/zipinfo 필요. 테스트는 기본적으로 한국어 모드로 실행하며, 영어 모드는 `tests/test_i18n.py`에서 검증함.

## 릴리스 게시

### 최초 1회 설정

Git, uv, GitHub CLI와 Bash 또는 PowerShell 5.1 이상이 필요하며, `gh auth login`으로 로그인함. 공개 배포 저장소 `workingdad365/agentup-releases`에만 **Contents: Read and write** 권한을 가진 fine-grained 토큰을 발급하고 소스 저장소 `workingdad365/agentup`에 등록함.

```bash
gh secret set RELEASE_TOKEN --repo workingdad365/agentup
```

매 배포 시 재등록할 필요 없음. 토큰 만료·폐기·교체 시에만 다시 등록함.

### 매 릴리스

`main`에서 배포할 기능·문서 변경을 먼저 커밋한 뒤 실행함. 미커밋 변경이 있으면 배포하지 않음.

Linux / WSL2 / macOS의 Bash에서 실행함.

```bash
./release.sh
```

Windows PowerShell 5.1 또는 PowerShell 7에서 실행함.

```powershell
.\release.ps1
```

인자 없이 실행하면 패치 버전을 올림. minor 또는 major 버전을 올리려면 배포할 버전을 인자로 지정하며, 현재보다 높은 `x.y.z` 형식만 허용함.

```bash
./release.sh 1.1.0
```

```powershell
.\release.ps1 1.1.0
```

두 스크립트는 다음 절차를 자동 수행함.

1. 로그인·배포 토큰 등록·원격 브랜치 상태 확인.
2. 버전 결정: 지정한 버전 또는 생략 시 다음 패치 버전(`1.0.14` → `1.0.15`). 태그 번호를 직접 입력할 필요 없음.
3. 잠금 파일 갱신, 전체 테스트, CLI 버전 및 실행 점검.
4. 버전 변경 커밋 및 같은 버전의 태그 생성.
5. `main`과 태그를 원자적으로 푸시.
6. 5개 플랫폼의 CI 테스트·빌드·자동 게시가 끝날 때까지 대기.
7. 공개 릴리스와 ZIP 5개·설치 스크립트 2개·체크섬 파일을 확인한 뒤 완료 URL 출력.

**태그 푸시만으로 배포 완료를 표시하지 않음.** 공개 게시와 배포 파일 확인까지 성공해야 스크립트가 성공 종료함. 기존 태그는 덮어쓰지 않음.

### 실패 시

- **커밋 전 검증 실패:** 버전·잠금 파일을 실행 전 상태로 복구함. 원인을 수정하고 커밋한 뒤 다시 실행함.
- **커밋 후 푸시 실패:** 릴리스 커밋과 생성된 태그를 보존함. 오류 안내의 태그를 확인하고 `git push --atomic origin main <해당 태그>`로 푸시를 재개함. 태그 생성 자체가 실패했다면 먼저 해당 커밋에 태그를 생성함.
- **CI 또는 게시 실패:** [Release Actions](https://github.com/workingdad365/agentup/actions/workflows/release.yml)에서 해당 실행의 오류 확인. 권한 문제만 수정했다면 실패 작업을 재실행할 수 있음. 코드나 테스트 수정이 필요하면 수정 후 커밋하고 `./release.sh` 또는 `.\release.ps1`로 다음 버전을 배포함. 기존 실행을 재시도하면 같은 태그의 이전 코드를 사용하므로 새 수정 사항은 반영되지 않음.

커밋 후 실패했을 때 무작정 스크립트를 다시 실행하면 버전이 한 번 더 증가하므로 기존 배포 상태를 먼저 확인함. 수동 태그 생성이나 버전 파일 수정은 일반 배포 절차에 필요 없음.
