# agentup

**English** | [한국어](README.ko.md)

![agentup screenshot](docs/images/screenshot-en.png)

A terminal app that shows the install status, version and LLM provider of AI coding agents, and installs, updates and deletes them and syncs global instructions to them.

## Installation

No Git, Python or uv is required. The commands below install the **latest stable version** without specifying a version.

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

`&&` runs the next command only when the previous step succeeds.

```powershell
Invoke-WebRequest -UseBasicParsing -ErrorAction Stop `
  https://github.com/workingdad365/agentup-releases/releases/latest/download/install.ps1 `
  -OutFile install-agentup.ps1 &&
powershell -NoProfile -ExecutionPolicy Bypass -File .\install-agentup.ps1 &&
& "$env:LOCALAPPDATA\agentup\bin\agentup.cmd"
```

#### Windows PowerShell 5.1

`&&` is not supported, so a script block and an exit code check stop on failure.

```powershell
& {
    Invoke-WebRequest -UseBasicParsing -ErrorAction Stop `
      https://github.com/workingdad365/agentup-releases/releases/latest/download/install.ps1 `
      -OutFile install-agentup.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File .\install-agentup.ps1
    if ($LASTEXITCODE -ne 0) { throw 'Installation failed; stopping' }
    & "$env:LOCALAPPDATA\agentup\bin\agentup.cmd"
}
```

After installation, run `agentup` in a new terminal. To skip automatic PATH registration, use `--no-path` / `-NoPath`. For shells other than bash and zsh, such as fish, add `~/.local/bin` to PATH yourself.

If an existing uv install is found, the installer runs `uv tool uninstall agentup` after verifying the new package and continues with the release install. If the switch fails, the previous uv environment and launcher are restored. Launchers not verified as owned by uv are never deleted automatically.

| Environment | Requirements |
|---|---|
| Linux / WSL2 | x86_64, ARM64: glibc 2.28 or later (including Rocky Linux 8, 9) |
| macOS | Intel or Apple Silicon |
| Windows | x64, PowerShell 5.1 or later. ARM64 uses x64 emulation |
| Linux / macOS install tools | curl, unzip/zipinfo, sha256sum or shasum |

Packages are available from the [public releases](https://github.com/workingdad365/agentup-releases/releases). The source code is public at [workingdad365/agentup](https://github.com/workingdad365/agentup). The release repository holds only packages, so the `Source code` archives that GitHub generates there do not contain the app source. OS code signing and notarization are not provided, so your security policy may require allowing the app to run.

Linux packages are built in a GLIBC 2.28 based manylinux container, and `--version` and `--self-check` are verified on Rocky Linux 8 and 9 after extracting the ZIP. `GLIBC_2.35` / `GLIBC_2.38` errors from older Ubuntu based packages require installing a release that includes the compatible build.

### Migrating from agents-status

This app was previously named `agents-status`. `agents-status` 1.0.63 and earlier cannot reach agentup through the in-app update, so run the install command above once.

The repositories have moved as follows. GitHub redirects the old source repository address to the new one. The previous release repository is kept unchanged for earlier versions, and new versions are published only to the new release repository.

| Purpose | Previous | Current |
|---|---|---|
| Source | `workingdad365/agents-status` | [`workingdad365/agentup`](https://github.com/workingdad365/agentup) |
| Releases | `workingdad365/agents-status-releases` | [`workingdad365/agentup-releases`](https://github.com/workingdad365/agentup-releases) |

- The previous managed install (Linux `~/.local/share/agents-status`, macOS `~/Library/Application Support/agents-status`, Windows `%LOCALAPPDATA%\agents-status`, and their launchers) is removed only after the new install succeeds. If the previous app is in the middle of an update, it is kept and a notice is shown.
- On Linux and macOS, the `# agents-status PATH` block in your shell profiles is reused by renaming it to `# agentup PATH`. On Windows, the previous `bin` entry is removed from the user PATH.
- On first launch, the previous settings directory (`agents-status`) is copied to the new settings directory (`agentup`), so global instructions you edited are kept. The previous directory is not deleted.
- An `agents-status` command installed in another way, such as with uv, is not deleted; only its location is reported.

## Controls

| Key / Button | Action |
|---|---|
| `↑` / `↓` | Select an agent |
| `L` / 한국어 | Switch the display language. The choice is kept for the next launch |
| Double-click an agent row | Open the agent's GitHub releases or official changelog page |
| `U` / Install, Update | Install or update the selected agent. Disabled for agents confirmed to be up to date |
| Update All | Update every agent with an available update, in list order |
| Delete | Delete the program and choose whether to keep its settings |
| Sync | Apply the global instructions to the selected agent |
| Edit Instructions | Open the global instructions source in an external editor |
| Sync All | Apply the global instructions to every supported agent |
| Overwrite edits with the bundled instructions when syncing | When checked, replace your edited copy with the bundled instructions before syncing |
| Apply Defaults | Add missing default settings to installed Command Code, Crush, OpenCode and OMP |
| Check for App Update / Update App | Check for and install agentup updates |
| `R` | Refresh install status and versions. Latest versions are also looked up again without the cache |
| Mouse drag / `Ctrl+C` | Select and copy text in the log at the bottom |
| `Q` | Quit. Asks for confirmation while a task is running |

- **Install / update:** installation starts immediately, and updates run after you confirm the command. Progress and errors are shown in the log at the bottom.
- **Delete:** in the confirmation dialog, `Y` deletes the program together with its settings, credentials and history, and `N` keeps the settings. Press `Esc` to cancel.
- **Copying the log:** releasing the mouse button after dragging copies the selection. In terminals without clipboard integration, hold `Shift` while dragging to use the terminal's own selection. In tmux, `set -g set-clipboard on` is required.
- **List and browser:** agents are listed alphabetically. Double-clicking a row opens the release page in the default browser; on WSL the Windows default browser is used. Text selection and automatic copying apply only to the log area.
- **Stopping tasks:** the quit confirmation lets you stop a running task. Installs, updates and deletions already applied are not rolled back.

## Display language

The default display language is English. Press the `한국어` button at the top right or the `L` key to switch to Korean; on the Korean screen, the `English` button in the same place switches back. The language cannot be switched while a task is running.

The chosen language is saved in `settings.json` in the settings directory and kept after restarting the app. The settings directory is `$XDG_CONFIG_HOME/agentup` on Linux (default `~/.config/agentup`), `~/Library/Application Support/agentup` on macOS, and `%APPDATA%\agentup` on Windows. If saving fails, the language is switched only for the current session and a notification is shown.

Switching updates the screen text and key descriptions immediately, and looks up the agents again so that text in the results, such as provider notes, uses the new language. Log lines already written are kept as they are. Install script messages are shown in English.

## App updates

When a new version is available, a notification is shown. Approving it with **Update App** downloads, verifies and restarts the app. If the new version fails to start, the previous version is restored.

The latest version is checked on GitHub every time the app starts, and the result is not cached. You can also check again with the button. App updates do not start while an agent task is running, and agent management keeps working even if the network check fails.

## Displayed information

| Column | Description |
|---|---|
| Status | `Installed`, `Update available`, `Updated`, `Config only`, `Not installed` |
| Agent | Tool name |
| Version | Version reported by the installed executable |
| Latest | Latest stable version from each agent's distribution source |
| Provider | Current LLM provider found in the settings |
| Executable | Detected executable path |

If the version command fails or does not respond, `Lookup failed` is shown.

Latest versions are looked up in parallel from the npm registry (dist-tags), GitHub releases (Hermes, Goose, Ante, Prime Agent, jcode), PyPI (Mistral Vibe), the Antigravity and Kiro CLI update manifests, and the Grok Build and Ori channel version files. For Claude, if `autoUpdatesChannel` in `~/.claude/settings.json` is `stable`, the stable release is used for comparison; for OpenCode, the package matching the installed major version is used. Grok Build is compared with the `[cli] channel` (default `stable`) in `~/.grok/config.toml`, and Ori follows `ORI_CHANNEL`, `~/.ori/config.json` (`channel` / `earlyAccess`), or the installed `-alpha` version (default `stable`). Results are cached for one hour and looked up again on `R` refresh. Corporate TLS inspection environments use the same certificate settings as the app update check.

If the installed version is older than the latest, the status column shows `Update available` in magenta. If the latest version lookup fails, `Check failed` is shown and only individual updates are allowed. If a version is still older than the latest after an update, the log says so. To turn off network lookups, set the `AGENTUP_OFFLINE=1` environment variable.

## Supported agents

Claude, Codex CLI, Command Code, Copilot CLI, OpenCode, Kilo, OMP, Pi, Pi-Bolt, Antigravity, Crush, Hermes, OpenClaw, Kimi Code, Qwen Code, Qoder CLI, Grok Build, Droid, Kiro CLI, Goose, Mistral Vibe, CodeBuddy Code, MiMo Code, Ante, Prime Agent, jcode, Cline CLI, Ori.

Each agent's official install and update commands, or the package manager it was installed with, are used. If the install method cannot be determined, the reason is shown instead of changing anything automatically. Some agents need separate tools such as npm to run or install.

Command Code package installs are updated with the existing npm/Bun/Homebrew, so they can be reinstalled even when the CLI does not start. npm keeps the existing install path.

OpenClaw npm installs are updated to `openclaw@latest` with the existing npm and global install path. This avoids the built-in updater mistaking a parent nvm Git repository for the OpenClaw source; if npm cannot be found, the built-in update is not used instead. Git/Bun/Homebrew installs keep using `openclaw update --yes`. The npm update does not stop/restart the Gateway or run `doctor`, so stop a running Gateway safely yourself and start it again after the update.

**Pi and Pi-Bolt share settings, credentials, sessions and global instructions. Choosing to delete settings from either one affects both.**

Update All runs immediately and sequentially only for agents confirmed as `Update available`. Agents that are not installed, already up to date, not comparable or without update support are skipped without running a command. The button is disabled when there is nothing to update. Individual failures do not stop the remaining agents, and the numbers of successes, failures and skips are shown with the latest status at the end. Other task buttons are disabled while it runs, and confirming quit stops the current update and the remaining ones.

After an individual update or Update All, agents whose version changed are shown as `Updated` in cyan. Agents whose version did not change, or whose version lookup failed before or after the update, are not marked. The mark is kept across refreshes and reset when the app restarts.

## Apply Defaults

Only installed agents get the following settings. Values of existing keys and other settings are kept, and items that already exist are skipped on later runs. Invalid JSON files are not changed and the failure is shown in the log.

| Agent | Settings file | Added items |
| --- | --- | --- |
| Command Code | `~/.commandcode/config.json` | `tasteLearning: false` |
| Crush | `~/.config/crush/crush.json` | `options.data_directory`: absolute path of `~/.local/share/crush/project-data` |
| OpenCode | `~/.config/opencode/cli.json` | `$schema: https://opencode.ai/v2/cli.json`, `terminal.copy: select` |
| OMP | `~/.omp/agent/config.yml` | `composer.predictions: false`, `spelling.autocomplete: off` |

`XDG_CONFIG_HOME`, `XDG_DATA_HOME` and `CRUSH_GLOBAL_CONFIG` are respected when set. Crush uses one common data path for all projects. Command Code's per-project Taste settings take precedence over the user default.

## Global instructions sync

The default source is the `GLOBAL_INSTRUCTIONS.md` bundled with the app, and the source path in use is shown on screen and in the log. `Edit Instructions` uses the first installed editor among nano and vi on Linux/macOS, and edit and notepad on Windows. After you save and close the editor, the app comes back; apply the changes with `Sync` or `Sync All`.

Editing the default source creates a user copy and a hash of the content at the time of copying (`GLOBAL_INSTRUCTIONS.base.sha256`). Only a copy whose content you actually changed keeps taking precedence on later runs. If you only open and close it, or save the same content, the new bundled instructions are selected automatically after an app update. Differences only in BOM or line endings also count as unchanged. Copies made by earlier versions also use the new bundled instructions if they match a past bundled text. Run a sync to apply them to the agents.

The user copy is kept at `$XDG_CONFIG_HOME/agentup/GLOBAL_INSTRUCTIONS.md` on Linux (default `~/.config`), `~/Library/Application Support/agentup/GLOBAL_INSTRUCTIONS.md` on macOS, and `%APPDATA%\agentup\GLOBAL_INSTRUCTIONS.md` on Windows. Your own edits are kept after app updates. A file given with `--instructions` is edited and synced directly. To use a separate file, pass it at launch.

```bash
agentup --instructions /path/to/GLOBAL_INSTRUCTIONS.md
```

```powershell
agentup --instructions C:\path\to\GLOBAL_INSTRUCTIONS.md
```

To return your edited copy to the bundled instructions, check `Overwrite edits with the bundled instructions when syncing` and run `Sync` or `Sync All`. The edited copy is overwritten with the current bundled instructions and the base hash is updated, so the next bundled instructions are selected automatically unless you edit it again. Checking the box alone does not change any file, and it is unchecked by default. The checkbox resets when the app quits, and while it stays checked every sync overwrites the copy again. The checkbox is disabled when a source is given with `--instructions`.

Pressing a sync button applies the instructions immediately. **If you wrote your own content in a file that gets overwritten, back it up first.**

| Agent | Default target file | Method |
|---|---|---|
| Claude | `~/.claude/CLAUDE.md` | Overwrite |
| Codex CLI | `~/.codex/AGENTS.md` | Overwrite |
| Command Code | `~/.commandcode/AGENTS.md` | Overwrite |
| Copilot CLI | `~/.copilot/copilot-instructions.md` | Overwrite |
| OpenCode | `~/.config/opencode/AGENTS.md` | Overwrite |
| Kilo | `~/.config/kilo/AGENTS.md` | Overwrite |
| OMP | `~/.omp/agent/AGENTS.md` | Overwrite |
| Pi / Pi-Bolt | `~/.pi/agent/AGENTS.md` | Overwrite |
| Antigravity | `~/.gemini/GEMINI.md` | Overwrite |
| Crush | `~/.config/crush/CRUSH.md` | Overwrite |
| Hermes | `~/.hermes/SOUL.md` | Replace the instructions block only |
| OpenClaw | `~/.openclaw/workspace/AGENTS.md` | Replace the instructions block only |
| Kimi Code | `~/.kimi-code/AGENTS.md` | Overwrite |
| Qwen Code | `~/.qwen/QWEN.md` | Overwrite |
| Qoder CLI | `~/.qoder/AGENTS.md` | Overwrite |
| Grok Build | `~/.grok/AGENTS.md` | Overwrite |
| Droid | `~/.factory/AGENTS.md` | Overwrite |
| Kiro CLI | `~/.kiro/steering/AGENTS.md` | Overwrite |
| Goose | `~/.config/goose/.goosehints` | Overwrite |
| Mistral Vibe | `~/.vibe/AGENTS.md` | Overwrite |
| CodeBuddy Code | `~/.codebuddy/CODEBUDDY.md` | Overwrite |
| MiMo Code | `~/.config/mimocode/AGENTS.md` | Overwrite |
| Ante | `~/.ante/AGENTS.md` | Overwrite |
| Prime Agent | `~/.prime/agent/AGENTS.md` | Overwrite |
| jcode | `~/.jcode/prompt-overlay.md` | Overwrite |
| Cline CLI | `~/.cline/rules/AGENTS.md` | Overwrite |
| Ori | Not supported (skipped) | - |

Hermes prefers `HERMES_HOME`, and its default path on Windows is `%LOCALAPPDATA%\hermes`. Crush respects `CRUSH_GLOBAL_CONFIG`, `CRUSH_GLOBAL_DATA` and the XDG path settings.

On WSL, after OpenCode is installed or updated through a package manager such as npm, `~/.opencode/bin/opencode` is linked to the installed executable, because the "Add WSL server" setting of OpenCode Desktop only checks that path. An official install already at that path is left as is, and the link is removed together when OpenCode is deleted.

Kimi Code, Qwen Code and Qoder CLI use their official install scripts and are updated with `kimi upgrade --yes`, `qwen update` and `qodercli update` respectively. When an npm/Bun/Homebrew install is detected, that package manager is used to update and delete. Settings and instructions paths respect `KIMI_CODE_HOME`, `QWEN_HOME` and `QODER_CONFIG_DIR` respectively. Qoder's provider is read from the provider prefix of `model.name` in `settings.json`, and the default service model is shown as `qoder`.

Grok Build, Droid, Kiro CLI, Goose, MiMo Code, Prime Agent, jcode and Ori are installed with their official install scripts, and Ante with its official install script on Linux/macOS (WSL on Windows). CodeBuddy Code and Cline CLI are installed as npm packages as officially documented. Mistral Vibe uses the official install script on Linux/macOS and `uv tool install --python 3.14 mistral-vibe` on Windows.

| Agent | Update | Settings/instructions path override | Provider shown |
|---|---|---|---|
| Grok Build | `grok update` | `GROK_HOME` | `openai compatible (URL)` if the default model has a custom `base_url`, otherwise `xai` |
| Droid | `droid update` | - | `provider` from `customModels` for BYOK models (`custom:`), otherwise `factory` |
| Kiro CLI | User installs rerun the official script with `--force`, otherwise `kiro-cli update` | `KIRO_HOME` | `kiro` |
| Goose | `goose update` | `GOOSE_PATH_ROOT`, XDG paths | `GOOSE_PROVIDER` environment variable, then `active_provider` |
| Mistral Vibe | `uv tool upgrade mistral-vibe` | `VIBE_HOME` | `provider` of the model matching `active_model`, otherwise `mistral` |
| CodeBuddy Code | `codebuddy update` | `CODEBUDDY_CONFIG_DIR` | `vendor` from `models.json` for custom models, otherwise `codebuddy` or `codebuddy (environment)` |
| MiMo Code | `mimo upgrade` | `MIMOCODE_HOME`, XDG paths | Provider prefix of `model`, otherwise the recently used model |
| Ante | `ante update` | `ANTE_HOME`, `ANTE_PROFILE` | `provider` in `settings.json` (or the profile), otherwise guessed from stored credentials |
| Prime Agent | `prime-agent update` on Unix; the official PowerShell script is rerun for official Windows installs | `PRIME_AGENT_CODING_AGENT_DIR` | `PRIME_AGENT_MODEL_PROVIDER`, `defaultProvider` in `settings.json`, then `auth.json` |
| jcode | `jcode update` | `JCODE_HOME` | `JCODE_PROVIDER`, `default_provider` in `config.toml`, `default_model` prefix, then stored credential files |
| Cline CLI | Updated with the existing npm/Bun/Homebrew; `cline update` if undetermined | `CLINE_DIR`, `CLINE_DATA_DIR` | `lastUsedProvider` in `data/settings/providers.json`, otherwise guessed from configured providers |
| Ori | `ori update` | `ORI_STATE_DIR` (state directory when deleting settings) | `openrouter`, or `openrouter (endpoint/region)` when a custom endpoint or non-global region is configured |

When an npm/Bun/Homebrew install is detected, it is updated and deleted with that package manager, as with Kimi Code, Qwen Code and Qoder CLI. Goose and jcode's built-in updates overwrite or duplicate Homebrew installs, so Homebrew installs use `brew upgrade`. Prime Agent's built-in update on Windows requires Git Bash at a fixed path, so official Windows installs rerun the official PowerShell script while keeping the existing `PRIME_AGENT_RUST_PREFIX`. The official Kiro CLI script asks before replacing an existing install, so `--force` is added when updating user installs (`~/.local/bin/kiro-cli`). The Goose install script runs with `CONFIGURE=false` so that the interactive `goose configure` does not start. Vibe's `vibe update` needs terminal confirmation, so it is updated directly with uv. Cline CLI's built-in update can remove the executable when it fails, so package installs are updated directly with the existing package manager and install path. Platform-specific executables come from optional dependencies and postinstall scripts, so npm updates add `--include=optional` and the options that allow scripts. The Cline settings directory (`~/.cline`) is shared with other Cline apps such as the Cline IDE extension, so deleting settings affects them as well. MiMo Code extracts its bundled libraries to the temporary directory on every run and leaves them there, so the version lookup runs with a dedicated temporary directory that is deleted afterwards.

So that agents can be found before you open a new terminal, official install locations not on PATH (`~/.grok/bin`, `~/.local/bin`, `~/.mimocode/bin`, `~/.ante/bin`, and on Windows `%USERPROFILE%\bin`, `%LOCALAPPDATA%\Kiro-Cli`, `%LOCALAPPDATA%\codebuddy\bin`, `%LOCALAPPDATA%\jcode\bin`, etc.) are checked directly. If the `grok` command comes from an npm package (such as the community grok-cli), it is not Grok Build and is not updated.

Deleting an official install removes the following. Unless you choose to delete settings, settings, credentials and sessions are kept.

- **Grok Build:** `~/.grok/bin`, `~/.grok/downloads` and the `grok` and `agent` links added to PATH. On Windows, the bundled MinGit (`%LOCALAPPDATA%\grok\git`) is also deleted
- **Droid, Kiro CLI:** only the executable is deleted. Kiro CLI for Windows is installed with a per-user MSI (`%LOCALAPPDATA%\Kiro-Cli`, registered in the user PATH), and that folder doubles as the data directory, so the app does not delete it. Uninstall it first from the Windows Settings app list, then choose Delete (Y) again in the app to remove its settings as well. Pressing Delete shows these steps in a notification and the log
- **Goose:** the executable and its `.old` backup. The current Windows package contains only `goose.exe`. MinGW runtime DLLs copied by an older installer (gnu build) may be shared with other programs, so they are kept; if present, the deletion dialog and the log after deletion mention them
- **Mistral Vibe:** `uv tool uninstall mistral-vibe`
- **CodeBuddy Code:** the entry point and the `versions` directory of native installs
- **MiMo Code:** `~/.mimocode/bin`
- **Ante:** the default install path `~/.ante/bin` (only the executable for custom install paths)
- **Prime Agent:** stops the daemon with `prime-agent shutdown --force` before deleting, then deletes the `<prefix>/bin/prime-agent` launcher (including `.cmd` on Windows), `<prefix>/share/prime-agent` and the rollback/lock files. `~/.prime/config.json` outside `~/.prime/agent` is kept
- **jcode:** stops the background server with `jcode server stop --force` before deleting, then deletes the launcher (`~/.local/bin/jcode`, or `%LOCALAPPDATA%\jcode\bin` on Windows) and the `builds` directory
- **Cline CLI:** stops the hub daemon with `cline hub stop` before deleting, then deletes it with the package manager
- **Ori:** deletes the standalone executable (`~/.local/bin/ori` or `$ORI_INSTALL_DIR/ori`, plus its `.old` backup or launcher symlink when present) without removing the shared `~/.local/bin` directory. Homebrew installs are removed with `brew uninstall`

On Windows, Qwen Code's official install / built-in update command runs in Windows PowerShell 5.1, and the child process's `PSModulePath` is limited to that shell's default module path. This prevents `ExtractToDirectory` errors caused by inheriting the PowerShell 7 archive module. Updating a standalone install looks up the latest version in the npm registry and passes the version and the existing install path to the official installer. This avoids the built-in updater waiting to replace files after it exits, and keeps the settings and the user PATH.

Block replacement updates only the content between the `GLOBAL_INSTRUCTIONS:BEGIN` and `GLOBAL_INSTRUCTIONS:END` markers and keeps everything else. If the source file is empty or cannot be read, nothing is synced.

## Uninstalling

After quitting the app, delete the install path and launcher below and remove the PATH registration. Agents themselves and their settings are kept.

| Environment | Install path | Launcher |
|---|---|---|
| Linux / WSL2 | `~/.local/share/agentup` | `~/.local/bin/agentup` |
| macOS | `~/Library/Application Support/agentup` | `~/.local/bin/agentup` |
| Windows | `%LOCALAPPDATA%\agentup` | `bin\agentup.cmd` in the install path |

On Linux and macOS, remove the lines from `# agentup PATH` to `# agentup PATH end` in your shell profiles. On Windows, remove that `bin` entry from the user PATH. The shared `~/.local/bin` directory itself is not deleted. To also remove the language setting and your edited instructions, delete the settings directory described in [Display language](#display-language).

## Development and testing

Requires Python 3.13.x and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run agentup
uv run python -m unittest -v
```

The launch scripts `./agentup.sh` and `.\agentup.ps1` can also be used. Installer tests require unzip/zipinfo. The test suite runs in Korean mode by default, and English mode is covered by `tests/test_i18n.py`.

## Publishing a release

### One-time setup

Git, uv, the GitHub CLI and Bash or PowerShell 5.1 or later are required; log in with `gh auth login`. Create a fine-grained token with **Contents: Read and write** permission only on the public distribution repository `workingdad365/agentup-releases`, and register it in the source repository `workingdad365/agentup`.

```bash
gh secret set RELEASE_TOKEN --repo workingdad365/agentup
```

You do not need to register it again for each release. Register it again only when the token expires, is revoked or is replaced.

### Every release

Commit the feature and documentation changes to `main` first. Nothing is released while there are uncommitted changes.

Run in Bash on Linux / WSL2 / macOS.

```bash
./release.sh
```

Run in Windows PowerShell 5.1 or PowerShell 7.

```powershell
.\release.ps1
```

Without an argument, the patch version is bumped. To raise the minor or major version, pass the version to release; only `x.y.z` versions higher than the current one are accepted.

```bash
./release.sh 1.1.0
```

```powershell
.\release.ps1 1.1.0
```

Both scripts automatically:

1. Check the login, the release token registration and the remote branch state.
2. Decide the version: the given version, or the next patch version (`1.0.14` → `1.0.15`) when omitted. You never type tag numbers.
3. Refresh the lock file, run all tests and check the CLI version and startup.
4. Commit the version change and create a tag for the same version.
5. Push `main` and the tag atomically.
6. Wait until CI tests, builds and automatic publishing finish on all 5 platforms.
7. Verify the public release with its 5 ZIPs, 2 install scripts and checksum file, then print the release URL.

**Pushing the tag alone does not count as a completed release.** The script succeeds only after public publishing and the release files are verified. Existing tags are never overwritten.

### On failure

- **Verification fails before the commit:** the version and lock files are restored to their state before the run. Fix the cause, commit, and run again.
- **Push fails after the commit:** the release commit and the created tag are kept. Check the tag in the error message and resume the push with `git push --atomic origin main <that tag>`. If creating the tag itself failed, create the tag on that commit first.
- **CI or publishing fails:** check the error of that run in [Release Actions](https://github.com/workingdad365/agentup/actions/workflows/release.yml). If you only fixed a permission problem, you can rerun the failed job. If code or tests need changes, commit the fix and release the next version with `./release.sh` or `.\release.ps1`. Rerunning the previous run uses the earlier code of the same tag, so new fixes are not included.

If something fails after the commit, rerunning the script blindly bumps the version once more, so check the current release state first. Creating tags manually or editing the version file is not needed in the normal release process.
