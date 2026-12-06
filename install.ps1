param(
    [string]$Version = '',
    [switch]$Migrate,
    [switch]$NoPath
)
# Windows PowerShell 5.1 지원. Python/uv 및 관리자 권한 불필요.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Repository = 'https://github.com/workingdad365/agentup-releases'
$Api = 'https://api.github.com/repos/workingdad365/agentup-releases'
$Root = Join-Path $env:LOCALAPPDATA 'agentup'
$Bin = Join-Path $Root 'bin'
$Launcher = Join-Path $Bin 'agentup.cmd'
$LegacyRoot = Join-Path $env:LOCALAPPDATA 'agents-status'
$LegacyBin = Join-Path $LegacyRoot 'bin'
$Utf8 = New-Object Text.UTF8Encoding($false)
if ($Version -and $Version -notmatch '^[0-9]+\.[0-9]+\.[0-9]+$') { throw 'Only stable versions x.y.z are allowed' }
$Architecture = $env:PROCESSOR_ARCHITECTURE
if ($env:PROCESSOR_ARCHITEW6432) { $Architecture = $env:PROCESSOR_ARCHITEW6432 }
if ($Architecture -eq 'ARM64') {
    Write-Warning 'Windows ARM64 runs the x64 build under emulation. No native ARM64 build is available.'
} elseif ($Architecture -ne 'AMD64') { throw '64-bit Windows is required' }
$Existing = Get-Command agentup -ErrorAction SilentlyContinue
$UvTool = $null
$UvCommand = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue
if ($Existing -and $Existing.Source -ne $Launcher) {
    if ($UvCommand) {
        $UvDirectory = & $UvCommand.Source tool dir
        if ($LASTEXITCODE -eq 0) {
            $Candidate = Join-Path (($UvDirectory -join "`n").Trim()) 'agentup'
            $Receipt = Join-Path $Candidate 'uv-receipt.toml'
            $Entry = Join-Path $Candidate 'Scripts\agentup.exe'
            $Listing = @(& $UvCommand.Source tool list --show-paths --color never)
            if ($LASTEXITCODE -eq 0 -and $Listing -contains "- agentup ($($Existing.Source))" -and
                (Test-Path -LiteralPath $Receipt) -and (Test-Path -LiteralPath $Entry) -and
                -not ((Get-Item -LiteralPath $Candidate).Attributes -band [IO.FileAttributes]::ReparsePoint) -and
                (Get-FileHash -LiteralPath $Entry).Hash -eq (Get-FileHash -LiteralPath $Existing.Source).Hash) {
                $UvTool = $Candidate
            }
        }
    }
    if (-not $UvTool -and -not $Migrate) {
        throw "Existing launcher found: $($Existing.Source). It is not a verified uv install, so it is not removed automatically. Use -Migrate to switch explicitly."
    }
}
if ((Test-Path -LiteralPath $Launcher) -and -not $Migrate -and -not (Select-String -LiteralPath $Launcher -Pattern '^rem agentup managed launcher$' -Quiet)) { throw '-Migrate is required to overwrite the existing launcher' }
if ((Test-Path -LiteralPath $Bin) -and ((Get-Item -LiteralPath $Bin).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Refusing a link as the launcher folder' }
if ((Test-Path -LiteralPath $Root) -and ((Get-Item -LiteralPath $Root).Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Refusing a link as the install root' }
[IO.Directory]::CreateDirectory($Root) | Out-Null
$Versions = Join-Path $Root 'versions'
[IO.Directory]::CreateDirectory($Versions) | Out-Null
if ((Get-Item -LiteralPath $Versions).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Refusing a link as the versions folder' }
$Lock = Join-Path $Root '.update-lock'
# New-Item은 기존 디렉터리가 있으면 실패하므로 상호 배제를 보장함.
try { New-Item -ItemType Directory -Path $Lock -ErrorAction Stop | Out-Null }
catch { throw "Another install/update is in progress. After all of them finish, remove only the leftover lock: $Lock" }
$Stage = Join-Path $Root ('.install.' + [Guid]::NewGuid().ToString('N'))
$Activated = $false
$Success = $false
$Installed = $false
$HadCurrent = $false
$HadBin = Test-Path -LiteralPath $Bin
$OldPath = [Environment]::GetEnvironmentVariable('Path', 'User')
$PathChanged = $false
$Current = Join-Path $Root 'current.json'
$Target = $null
$RestoreUv = $false
function Fetch([string]$Address, [string]$Destination) {
    $Uri = [Uri]$Address
    for ($Redirect = 0; $Redirect -lt 8; $Redirect++) {
        if ($Uri.Scheme -ne 'https' -or $Uri.Host -notin @('github.com', 'api.github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com')) { throw 'Download URL not allowed' }
        $Request = [Net.HttpWebRequest]::Create($Uri)
        $Request.AllowAutoRedirect = $false
        $Request.UserAgent = 'agentup-installer'
        $Request.Timeout = 60000
        $Request.ReadWriteTimeout = 600000
        $Response = $Request.GetResponse()
        try {
            $Status = [int]$Response.StatusCode
            if ($Status -in @(301, 302, 303, 307, 308)) {
                $Uri = New-Object Uri($Uri, $Response.Headers['Location'])
                continue
            }
            if ($Status -ne 200) { throw "Download failed: $Status" }
            $InputStream = $Response.GetResponseStream()
            $OutputStream = [IO.File]::Create($Destination)
            try { $InputStream.CopyTo($OutputStream) }
            finally { $OutputStream.Dispose(); $InputStream.Dispose() }
            return
        } finally { $Response.Dispose() }
    }
    throw 'Too many download redirects'
}
function Smoke([string]$Executable, [string]$Expected) {
    $Output = & $Executable --version
    if ($LASTEXITCODE -ne 0 -or (($Output -join "`n").Trim() -split '\s+')[-1] -ne $Expected) { throw 'Executable version mismatch' }
    & $Executable --self-check
    if ($LASTEXITCODE -ne 0) { throw 'Executable self-check failed' }
}
function Activate([string]$Source, [string]$Destination) {
    if (Test-Path -LiteralPath $Destination) { [IO.File]::Replace($Source, $Destination, $null) }
    else { [IO.File]::Move($Source, $Destination) }
}
# 새 설치가 성공한 뒤에만 이전 이름(agents-status)의 관리형 설치를 정리하며, 실패해도 새 설치는 유지함.
function Remove-LegacyInstall {
    $LegacyLauncher = Join-Path $LegacyBin 'agents-status.cmd'
    if (-not (Test-Path -LiteralPath $LegacyLauncher -PathType Leaf) -or
        -not (Select-String -LiteralPath $LegacyLauncher -Pattern '^rem agents-status managed launcher$' -Quiet) -or
        ((Get-Item -LiteralPath $LegacyRoot).Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        -not (Test-Path -LiteralPath (Join-Path $LegacyRoot 'current.json') -PathType Leaf)) { return }
    $UserPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    $Kept = @($UserPath -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ine $LegacyBin.TrimEnd('\') })
    if ($Kept.Count -ne @($UserPath -split ';' | Where-Object { $_ }).Count) {
        [Environment]::SetEnvironmentVariable('Path', ($Kept -join ';'), 'User')
        Write-Host "Removed the previous PATH entry: $LegacyBin"
    }
    if (Test-Path -LiteralPath (Join-Path $LegacyRoot '.update-lock')) {
        Write-Warning "Kept the previous install because it is busy. Quit agents-status and delete it manually: $LegacyRoot"
        return
    }
    try {
        Remove-Item -LiteralPath $LegacyRoot -Recurse -Force
        Write-Host "Removed the previous install: $LegacyRoot"
    } catch { Write-Warning "Failed to remove the previous install (if it is running, quit it and delete manually): $LegacyRoot" }
}
try {
    [IO.Directory]::CreateDirectory($Stage) | Out-Null
    if (-not $Version) {
        $Metadata = Join-Path $Stage 'release.json'
        Fetch "$Api/releases/latest" $Metadata
        $Release = Get-Content -LiteralPath $Metadata -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($Release.draft -or $Release.prerelease -or $Release.tag_name -notmatch '^v([0-9]+\.[0-9]+\.[0-9]+)$') { throw 'Failed to resolve the latest stable release' }
        $Version = $Matches[1]
    }
    $Asset = "agentup-$Version-windows-x86_64.zip"
    $Base = "$Repository/releases/download/v$Version"
    $Checksums = Join-Path $Stage 'SHA256SUMS'
    $ArchivePath = Join-Path $Stage 'archive.zip'
    Fetch "$Base/SHA256SUMS" $Checksums
    Fetch "$Base/$Asset" $ArchivePath
    $MatchesFound = @(Get-Content -LiteralPath $Checksums | Where-Object { $_ -match ('^([a-fA-F0-9]{64})  ' + [regex]::Escape($Asset) + '$') })
    if ($MatchesFound.Count -ne 1) { throw 'Checksum entry missing or duplicated' }
    $Expected = $MatchesFound[0].Substring(0, 64)
    if ((Get-FileHash -LiteralPath $ArchivePath -Algorithm SHA256).Hash -ne $Expected) { throw 'SHA256 mismatch' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $Archive = [IO.Compression.ZipFile]::OpenRead($ArchivePath)
    $Extracted = Join-Path $Stage 'extracted'
    [IO.Directory]::CreateDirectory($Extracted) | Out-Null
    try {
        $Names = New-Object 'Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
        $Total = [long]0
        if ($Archive.Entries.Count -eq 0 -or $Archive.Entries.Count -gt 50000) { throw 'Invalid archive size' }
        foreach ($Entry in $Archive.Entries) {
            $Name = $Entry.FullName
            if ($Name -notmatch '^agentup/[A-Za-z0-9_./+@-]+$' -or $Name -match '(^|/)\.{1,2}(/|$)|//|/$' -or ($Name -ne 'agentup/agentup.exe' -and -not $Name.StartsWith('agentup/_internal/'))) { throw "Unsafe archive path: $Name" }
            foreach ($Part in $Name.Split('/')) {
                if ($Part.EndsWith('.') -or $Part -match '^(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)') { throw 'Refusing a reserved Windows path' }
            }
            $Kind = ($Entry.ExternalAttributes -shr 16) -band 0xF000
            if ($Kind -ne 0 -and $Kind -ne 0x8000) { throw 'Refusing archive entries that are not regular files' }
            if (-not $Names.Add($Name)) { throw 'Duplicate archive path' }
            $Total += $Entry.Length
            if ($Total -gt 2147483648) { throw 'Archive extracted size limit exceeded' }
        }
        foreach ($Entry in $Archive.Entries) {
            $Destination = Join-Path $Extracted ($Entry.FullName.Replace('/', [IO.Path]::DirectorySeparatorChar))
            [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Destination)) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($Entry, $Destination, $false)
        }
    } finally { $Archive.Dispose() }
    $Payload = Join-Path $Extracted 'agentup'
    $Executable = Join-Path $Payload 'agentup.exe'
    if (-not (Test-Path -LiteralPath (Join-Path $Payload '_internal') -PathType Container)) { throw 'Invalid onedir layout' }
    Smoke $Executable $Version
    $Target = Join-Path $Versions $Version
    if (Test-Path -LiteralPath $Target) { throw "Version already installed: $Version (not overwritten)" }
    if ($UvTool) {
        Copy-Item -LiteralPath $UvTool -Destination (Join-Path $Stage 'old-uv-tool') -Recurse
        Copy-Item -LiteralPath $Existing.Source -Destination (Join-Path $Stage 'old-uv-launcher')
        $RestoreUv = $true
        Write-Host 'Removing the existing uv install and switching to the release install.'
        & $UvCommand.Source tool uninstall agentup
        if ($LASTEXITCODE -ne 0) { throw 'Failed to remove the existing uv install' }
        if ((Test-Path -LiteralPath (Join-Path $UvTool 'uv-receipt.toml')) -or (Test-Path -LiteralPath $Existing.Source)) {
            throw 'Stopped switching because the existing uv install remains'
        }
    }
    [IO.Directory]::Move($Payload, $Target)
    $Installed = $true
    if (Test-Path -LiteralPath $Current) { Copy-Item -LiteralPath $Current -Destination (Join-Path $Stage 'old-current.json'); $HadCurrent = $true }
    if ($HadBin) { Copy-Item -LiteralPath $Bin -Destination (Join-Path $Stage 'old-bin') -Recurse }
    [IO.Directory]::CreateDirectory($Bin) | Out-Null
    $LaunchScript = @'
# agentup managed launcher
$ErrorActionPreference = 'Stop'
try {
    $Root = Split-Path -Parent $PSScriptRoot
    $Selector = Get-Content -LiteralPath (Join-Path $Root 'current.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($Selector.version -notmatch '^[0-9]+\.[0-9]+\.[0-9]+$') { throw 'current.json error' }
    $env:AGENTUP_INSTALL_ROOT = $Root
    $Executable = Join-Path $Root ('versions\' + $Selector.version + '\agentup.exe')
    & $Executable @args
    exit $LASTEXITCODE
} catch { Write-Error $_; exit 1 }
'@
    $CommandScript = "@echo off`r`nrem agentup managed launcher`r`npowershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File `"%~dp0launch.ps1`" %*`r`nexit /b %errorlevel%`r`n"
    [IO.File]::WriteAllText((Join-Path $Bin 'launch.ps1'), $LaunchScript, (New-Object Text.UTF8Encoding($true)))
    [IO.File]::WriteAllText($Launcher, $CommandScript, [Text.Encoding]::ASCII)
    $Next = Join-Path $Stage 'current.json'
    [IO.File]::WriteAllText($Next, ('{"version":"' + $Version + '"}'), $Utf8)
    Activate $Next $Current
    $Activated = $true
    Smoke $Launcher $Version
    if (-not $NoPath) {
        $Parts = @($OldPath -split ';' | Where-Object { $_ -and $_.TrimEnd('\') -ine $Bin.TrimEnd('\') })
        $NewPath = (@($Bin) + $Parts) -join ';'
        [Environment]::SetEnvironmentVariable('Path', $NewPath, 'User')
        $PathChanged = $true
        $env:Path = $Bin + ';' + $env:Path
    }
    $Success = $true
    try { Remove-LegacyInstall } catch { Write-Warning "Failed to clean up the previous install: $_" }
    Write-Host "Installed: $Version`nRun: $Launcher`nUse agentup in a new terminal. Existing terminals must reload the user PATH."
    if ($Migrate -and -not $UvTool -and $Existing -and $Existing.Source -ne $Launcher) { Write-Warning "The existing install was kept: $($Existing.Source). Check the PATH order." }
} finally {
    if (-not $Success) {
        if ($RestoreUv) {
            [IO.Directory]::CreateDirectory($UvTool) | Out-Null
            Get-ChildItem -LiteralPath (Join-Path $Stage 'old-uv-tool') -Force | Copy-Item -Destination $UvTool -Recurse -Force
            Copy-Item -LiteralPath (Join-Path $Stage 'old-uv-launcher') -Destination $Existing.Source -Force
        }
        if ($Activated) {
            if ($HadCurrent) { Activate (Join-Path $Stage 'old-current.json') $Current }
            elseif (Test-Path -LiteralPath $Current) { Remove-Item -LiteralPath $Current -Force }
        }
        if (Test-Path -LiteralPath (Join-Path $Stage 'old-bin')) {
            Remove-Item -LiteralPath $Bin -Recurse -Force
            Move-Item -LiteralPath (Join-Path $Stage 'old-bin') -Destination $Bin
        } elseif (-not $HadBin -and (Test-Path -LiteralPath $Bin)) { Remove-Item -LiteralPath $Bin -Recurse -Force }
        if ($Installed -and $Target -and (Test-Path -LiteralPath $Target)) { Remove-Item -LiteralPath $Target -Recurse -Force }
        if ($PathChanged) { [Environment]::SetEnvironmentVariable('Path', $OldPath, 'User') }
    }
    if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
    Remove-Item -LiteralPath $Lock -Force
}
