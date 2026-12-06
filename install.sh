#!/bin/sh
# Python/uv 없이 사용자 영역에 설치함. 기존 버전은 롤백용으로 보존.
set -eu
umask 077
REPOSITORY=https://github.com/workingdad365/agentup-releases
version=
migrate=0
register_path=1
while [ "$#" -gt 0 ]; do
    case "$1" in
        --version) [ "$#" -ge 2 ] || { echo '--version requires a value' >&2; exit 1; }; version=$2; shift 2 ;;
        --migrate) migrate=1; shift ;;
        --no-path) register_path=0; shift ;;
        *) echo 'usage: sh install.sh [--version 1.0.12] [--migrate] [--no-path]' >&2; exit 1 ;;
    esac
done
fail() { printf '%s\n' "$*" >&2; exit 1; }
valid_version() { printf '%s\n' "$1" | LC_ALL=C grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$'; }
[ -z "$version" ] || valid_version "$version" || fail 'Only stable versions x.y.z are allowed'
case $(uname -s) in
    Linux) platform=linux; root=$HOME/.local/share/agentup; legacy_root=$HOME/.local/share/agents-status ;;
    Darwin) platform=macos; root=$HOME/Library/Application\ Support/agentup; legacy_root=$HOME/Library/Application\ Support/agents-status ;;
    *) fail 'Only Linux/WSL/macOS are supported. Use install.ps1 on Windows' ;;
esac
case $(uname -m) in
    x86_64|amd64) arch=x86_64 ;;
    arm64|aarch64) arch=aarch64 ;;
    *) fail 'Unsupported CPU architecture' ;;
esac
for utility in curl unzip zipinfo awk grep sort uniq mktemp; do
    command -v "$utility" >/dev/null 2>&1 || fail "$utility is required"
done
if command -v sha256sum >/dev/null 2>&1; then hash_command=sha256sum
elif command -v shasum >/dev/null 2>&1; then hash_command=shasum
else fail 'sha256sum or shasum is required'; fi
launcher=$HOME/.local/bin/agentup
legacy_launcher=$HOME/.local/bin/agents-status
existing=$(command -v agentup 2>/dev/null || true)
uv_tool=
remove_uv=0
if command -v uv >/dev/null 2>&1; then
    uv_tools=$(uv tool dir 2>/dev/null || true)
    [ -z "$uv_tools" ] || uv_tool=$uv_tools/agentup
fi
is_uv_launcher() {
    [ -n "$uv_tool" ] && [ ! -L "$uv_tool" ] &&
        [ -f "$uv_tool/uv-receipt.toml" ] &&
        [ "$1" -ef "$uv_tool/bin/agentup" ]
}
check_existing() {
    if is_uv_launcher "$1"; then
        remove_uv=1
    elif [ "$migrate" -ne 1 ]; then
        fail "Existing launcher found: $1. It is not a verified uv install, so it is not removed automatically. Use --migrate to switch explicitly."
    fi
}
if [ -n "$existing" ] && [ "$existing" != "$launcher" ]; then
    check_existing "$existing"
fi
if [ -e "$launcher" ] || [ -L "$launcher" ]; then
    if ! grep -q '^# agentup managed launcher$' "$launcher" 2>/dev/null; then
        check_existing "$launcher"
    fi
fi
[ ! -L "$root" ] || fail 'Refusing a symbolic link as the install root'
mkdir -p "$root/versions" "$HOME/.local/bin"
[ ! -L "$root/versions" ] || fail 'Refusing a symbolic link as the versions folder'
mkdir "$root/.update-lock" 2>/dev/null || fail "Another install/update is in progress. After all of them finish, remove only the leftover lock: $root/.update-lock"
stage=
activated=0
had_current=0
had_launcher=0
success=0
installed=0
restore_uv=0
uv_external=
cleanup() {
    result=$?
    trap - EXIT HUP INT TERM
    if [ "$success" -ne 1 ] && [ -n "$stage" ]; then
        if [ "$restore_uv" -eq 1 ]; then
            mkdir -p "$uv_tool"
            cp -RP "$stage/old-uv-tool/." "$uv_tool/"
            if [ -n "$uv_external" ]; then cp -P "$stage/old-uv-launcher" "$uv_external"; fi
        fi
        if [ "$activated" -eq 1 ]; then
            if [ "$had_current" -eq 1 ]; then mv -f "$stage/old-current.json" "$root/current.json"; else rm -f "$root/current.json"; fi
        fi
        if [ "$had_launcher" -eq 1 ]; then
            mv -f "$stage/old-launcher" "$launcher"
        elif [ -f "$stage/launcher-written" ]; then rm -f "$launcher"; fi
        if [ "$installed" -eq 1 ]; then rm -rf "$root/versions/$version"; fi
    fi
    [ -z "$stage" ] || rm -rf "$stage"
    rmdir "$root/.update-lock" 2>/dev/null || true
    exit "$result"
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM
stage=$(mktemp -d "$root/.install.XXXXXXXX")
fetch() { curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 2 --connect-timeout 20 --max-time 600 "$1" -o "$2"; }
if [ -z "$version" ]; then
    resolved=$(curl --fail --silent --show-error --head --location --proto '=https' --proto-redir '=https' --tlsv1.2 --connect-timeout 20 --max-time 60 -o /dev/null -w '%{url_effective}' "$REPOSITORY/releases/latest")
    case "$resolved" in "$REPOSITORY/releases/tag/v"*) version=${resolved#"$REPOSITORY/releases/tag/v"} ;; *) fail 'Failed to resolve the latest stable release URL' ;; esac
    valid_version "$version" || fail 'Invalid latest release version format'
fi
asset=agentup-$version-$platform-$arch.zip
base=$REPOSITORY/releases/download/v$version
fetch "$base/SHA256SUMS" "$stage/SHA256SUMS"
fetch "$base/$asset" "$stage/archive.zip"
expected=$(awk -v name="$asset" '$2 == name {print $1}' "$stage/SHA256SUMS")
[ "${#expected}" -eq 64 ] || fail 'Checksum entry missing or duplicated'
case "$expected" in *[!0-9a-fA-F]*) fail 'Invalid checksum' ;; esac
if [ "$hash_command" = sha256sum ]; then actual=$(sha256sum "$stage/archive.zip"); else actual=$(shasum -a 256 "$stage/archive.zip"); fi
actual=${actual%% *}
[ "$actual" = "$expected" ] || fail 'SHA256 mismatch'
zipinfo -1 "$stage/archive.zip" > "$stage/names"
[ -s "$stage/names" ] || fail 'Empty archive'
# 빌드가 허용하는 경로 문자만 허용하며 링크/장치/중복 경로는 거부.
LC_ALL=C awk '
    $0 !~ /^agentup\/[A-Za-z0-9_.\/+@-]+$/ {exit 1}
    /(^|\/)\.\.?($|\/)/ || /\/\// {exit 1}
    $0 != "agentup/agentup" && $0 !~ /^agentup\/_internal\// {exit 1}
' "$stage/names" || fail 'Unsafe archive path'
[ -z "$(LC_ALL=C sort "$stage/names" | uniq -d)" ] || fail 'Duplicate archive path'
zipinfo -l "$stage/archive.zip" > "$stage/details"
LC_ALL=C awk '/^[bcdlps-][rwxstST-]/ {if (substr($0,1,1) != "-") exit 1; count++} END {if (count == 0) exit 1}' "$stage/details" || fail 'Refusing archive entries that are not regular files'
# ZIP 목록의 줄 수와 중앙 디렉터리 항목 수를 비교해 개행 이름도 거부.
listed=$(wc -l < "$stage/names" | tr -d ' ')
entries=$(LC_ALL=C awk '/^Zip file size:/ {print $NF}' "$stage/details")
[ "$listed" = "$entries" ] || fail 'Archive entry count mismatch'
[ "$entries" -le 50000 ] || fail 'Too many archive entries'
LC_ALL=C awk '/^[0-9]+ files?,/ {if ($3 > 2147483648) exit 1; found=1} END {if (!found) exit 1}' "$stage/details" || fail 'Archive extracted size limit exceeded'
unzip -t -P '' "$stage/archive.zip" >/dev/null || fail 'Corrupt or encrypted archive'
mkdir "$stage/extracted"
unzip -q -P '' "$stage/archive.zip" -d "$stage/extracted"
payload=$stage/extracted/agentup
[ -f "$payload/agentup" ] && [ -d "$payload/_internal" ] || fail 'Invalid onedir layout'
chmod 755 "$payload/agentup"
reported=$("$payload/agentup" --version)
[ "$(printf '%s\n' "$reported" | awk '{print $NF}')" = "$version" ] || fail 'Executable version mismatch'
"$payload/agentup" --self-check
[ ! -e "$root/versions/$version" ] && [ ! -L "$root/versions/$version" ] || fail "Version already installed: $version (not overwritten)"
if [ -e "$root/current.json" ]; then cp "$root/current.json" "$stage/old-current.json"; had_current=1; fi
if [ -e "$launcher" ] || [ -L "$launcher" ]; then cp -P "$launcher" "$stage/old-launcher"; had_launcher=1; fi
if [ "$remove_uv" -eq 1 ]; then
    # 새 패키지 검증 후 제거하며, 전환 실패 시 uv 환경과 실행기를 복구함.
    cp -RP "$uv_tool" "$stage/old-uv-tool"
    if [ -n "$existing" ] && [ "$existing" != "$launcher" ] && is_uv_launcher "$existing"; then
        cp -P "$existing" "$stage/old-uv-launcher"
        uv_external=$existing
    fi
    restore_uv=1
    printf 'Removing the existing uv install and switching to the release install.\n'
    uv tool uninstall agentup || fail 'Failed to remove the existing uv install'
    [ ! -f "$uv_tool/uv-receipt.toml" ] || fail 'Stopped switching because the uv install registration remains'
    if [ -n "$uv_external" ] && { [ -e "$uv_external" ] || [ -L "$uv_external" ]; }; then
        fail 'Stopped switching because the existing uv launcher remains'
    fi
fi
mv "$payload" "$root/versions/$version"
installed=1
cat > "$stage/launcher" <<'LAUNCHER'
#!/bin/sh
# agentup managed launcher
set -eu
case $(uname -s) in
    Darwin) root=$HOME/Library/Application\ Support/agentup ;;
    Linux) root=$HOME/.local/share/agentup ;;
    *) echo 'Unsupported operating system' >&2; exit 1 ;;
esac
# 선택자는 실행 문자열이 아니라 숫자 버전만 추출함.
version=$(LC_ALL=C awk 'BEGIN {RS="\0"} /^[[:space:]]*\{[[:space:]]*"version"[[:space:]]*:[[:space:]]*"[0-9]+\.[0-9]+\.[0-9]+"[[:space:]]*\}[[:space:]]*$/ {gsub(/[^0-9.]/, ""); print}' "$root/current.json")
[ -n "$version" ] || { echo 'current.json error: reinstall required' >&2; exit 1; }
export AGENTUP_INSTALL_ROOT="$root"
exec "$root/versions/$version/agentup" "$@"
LAUNCHER
chmod 755 "$stage/launcher"
printf '{"version":"%s"}\n' "$version" > "$stage/current.json"
mv -f "$stage/launcher" "$launcher"
: > "$stage/launcher-written"
activated=1
mv -f "$stage/current.json" "$root/current.json"
reported=$("$launcher" --version)
[ "$(printf '%s\n' "$reported" | awk '{print $NF}')" = "$version" ] || fail 'Launcher version check failed'
"$launcher" --self-check
if [ "$migrate" -eq 1 ] && [ "$had_launcher" -eq 1 ] && [ "$remove_uv" -eq 0 ]; then
    backup=$root/legacy-launcher-$(date +%s)
    cp -P "$stage/old-launcher" "$backup"
    printf 'Kept the previous launcher: %s (the source/uv environment is unchanged)\n' "$backup"
fi
# 이전 이름(agents-status)이 등록한 PATH 블록은 표지만 바꿔 재사용하여 중복 등록을 막음.
for profile in "$HOME/.profile" "$HOME/.bashrc" "$HOME/.zprofile" "$HOME/.zshrc"; do
    if [ -f "$profile" ] && grep -q '^# agents-status PATH$' "$profile" 2>/dev/null; then
        LC_ALL=C awk '
            $0 == "# agents-status PATH" {print "# agentup PATH"; next}
            $0 == "# agents-status PATH end" {print "# agentup PATH end"; next}
            {print}
        ' "$profile" > "$stage/profile" && cat "$stage/profile" > "$profile" ||
            printf 'Failed to rename the previous PATH block markers: %s\n' "$profile" >&2
    fi
done
if [ "$register_path" -eq 1 ]; then
    for profile in "$HOME/.profile" "$HOME/.bashrc" "$HOME/.zprofile" "$HOME/.zshrc"; do
        if ! grep -q '^# agentup PATH$' "$profile" 2>/dev/null; then
            cat >> "$profile" <<'PROFILE'

# agentup PATH
case "$PATH" in
    "$HOME/.local/bin"|"$HOME/.local/bin":*) ;;
    *) export PATH="$HOME/.local/bin:$PATH" ;;
esac
# agentup PATH end
PROFILE
        fi
    done
fi
success=1
# 새 설치가 성공한 뒤에만 이전 이름(agents-status)의 관리형 설치를 정리하며, 실패해도 새 설치는 유지함.
if [ -f "$legacy_launcher" ] && [ ! -L "$legacy_launcher" ] && grep -q '^# agents-status managed launcher$' "$legacy_launcher" 2>/dev/null; then
    if rm -f "$legacy_launcher"; then printf 'Removed the previous launcher: %s\n' "$legacy_launcher"
    else printf 'Failed to remove the previous launcher: %s\n' "$legacy_launcher" >&2; fi
fi
if [ -d "$legacy_root" ] && [ ! -L "$legacy_root" ] && [ -f "$legacy_root/current.json" ] && [ -d "$legacy_root/versions" ]; then
    if [ -e "$legacy_root/.update-lock" ]; then
        printf 'Kept the previous install because it is busy. Quit agents-status and delete it manually: %s\n' "$legacy_root" >&2
    elif rm -rf "$legacy_root"; then printf 'Removed the previous install: %s\n' "$legacy_root"
    else printf 'Failed to remove the previous install: %s\n' "$legacy_root" >&2; fi
fi
if remaining=$(command -v agents-status 2>/dev/null) && [ -n "$remaining" ]; then
    printf 'The previous agents-status command remains: %s. Delete it manually if no longer needed.\n' "$remaining" >&2
fi
printf 'Installed: %s\nRun: "%s"\nUse agentup in a new terminal. For fish and other shells, add ~/.local/bin to PATH.\n' "$version" "$launcher"
if [ "$migrate" -eq 1 ] && [ "$remove_uv" -eq 0 ]; then printf 'Removing the old uv tool later may also delete the new launcher. Back up/restore the launcher first instead of rerunning the installer after removal.\n'; fi
