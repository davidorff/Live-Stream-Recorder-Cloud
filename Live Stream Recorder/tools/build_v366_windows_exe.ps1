$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$AppRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$BuildRoot = Join-Path $env:RUNNER_TEMP 'lsr-v366-windows-exe-build'
$DistRoot = Join-Path $BuildRoot 'pyinstaller-dist'
$WorkRoot = Join-Path $BuildRoot 'pyinstaller-work'
$PackageRoot = Join-Path $BuildRoot 'LiveStreamRecorder'
$ReportPath = Join-Path $BuildRoot 'exe-smoke-report.json'
$ZipName = 'LiveStream-Recorder-V366-Windows-x64-EXE-Overlay.zip'
$ZipPath = Join-Path $env:RUNNER_TEMP $ZipName
$ShaPath = "$ZipPath.sha256"
$BuildInfoName = 'Live-Stream-Recorder-V366-Windows-x64-BUILD_INFO.json'
$BuildInfoPath = Join-Path $PackageRoot $BuildInfoName

function Assert-File([string]$Path, [string]$Description) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Missing required file ($Description): $Path"
    }
}

if ([string]::IsNullOrWhiteSpace($env:RUNNER_TEMP)) {
    throw 'RUNNER_TEMP is required; build output must remain outside the repository workspace.'
}
if (Test-Path -LiteralPath $BuildRoot) {
    Remove-Item -LiteralPath $BuildRoot -Recurse -Force
}
New-Item -ItemType Directory -Path $BuildRoot, $DistRoot, $WorkRoot, $PackageRoot -Force | Out-Null

$AppPath = Join-Path $AppRoot 'app.py'
$SpecPath = Join-Path $AppRoot 'LiveStreamRecorder.spec'
$ManifestPath = Join-Path $AppRoot 'edge_extension\manifest.json'
$BackgroundPath = Join-Path $AppRoot 'edge_extension\background.js'
$VbsPath = Join-Path $AppRoot 'run_hidden.vbs'
$ExeFromBuild = Join-Path $DistRoot 'LiveStreamRecorder.exe'

foreach ($required in @(
    $AppPath, $SpecPath, $ManifestPath, $BackgroundPath, $VbsPath,
    (Join-Path $AppRoot 'certs\cacert.pem'),
    (Join-Path $AppRoot 'vendor\urllib3\__init__.py'),
    (Join-Path $AppRoot 'hls_engine\dist\remux_worker.bundle.js'),
    (Join-Path $AppRoot 'Install_RAM_NativeHost.bat'),
    (Join-Path $AppRoot 'Install_RAM_NativeHost.ps1'),
    (Join-Path $AppRoot 'RAMNativeHost.cs')
)) {
    Assert-File $required 'V366 EXE build input'
}

$appSource = [System.IO.File]::ReadAllText($AppPath)
if ($appSource -notmatch 'APP_VERSION\s*=\s*"V366"') { throw 'Application source is not V366.' }
foreach ($contract in @(
    'HLS_MSE_PAYLOAD_CAPTURE_DISABLED_V362',
    'HLS_WORKER_PAYLOAD_CAPTURE_DISABLED_V362',
    'recover_mse_track_payloads_v359',
    'MseCaptureLifecycleV360',
    'cleanup_expired_evidence_v366',
    'youtube_probe_retry_policy_v366'
)) {
    if (-not $appSource.Contains($contract)) { throw "V366 preservation contract is missing: $contract" }
}

$manifest = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
if ([string]$manifest.version -ne '0.53.0') { throw 'Expected Edge Bridge manifest 0.53.0.' }
if ([string]$manifest.name -ne 'LiveStream Recorder Bridge V365') { throw 'Expected Edge Bridge V365.' }
if (@($manifest.permissions) -contains 'debugger') { throw 'The Edge Bridge must not request CDP debugger permission.' }
$background = [System.IO.File]::ReadAllText($BackgroundPath)
if ($background.Contains('chrome.debugger')) { throw 'The Edge background script must not call chrome.debugger.' }

$pythonVersion = (& python --version 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $pythonVersion -notmatch '^Python 3\.12\.') {
    throw "Expected GitHub-hosted CPython 3.12 x64, found: $pythonVersion"
}
$pyinstallerVersion = (& python -m PyInstaller --version 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0 -or $pyinstallerVersion -ne '6.22.3') {
    throw "Expected pinned PyInstaller 6.22.3, found: $pyinstallerVersion"
}

Push-Location $AppRoot
try {
    & python -m PyInstaller --noconfirm --clean --distpath $DistRoot --workpath $WorkRoot $SpecPath
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE." }
} finally {
    Pop-Location
}
Assert-File $ExeFromBuild 'single-file LiveStreamRecorder.exe'
Copy-Item -LiteralPath $ExeFromBuild -Destination (Join-Path $PackageRoot 'LiveStreamRecorder.exe') -Force

# Preserve the current Edge extension identity and all Native Messaging source files.
Copy-Item -LiteralPath (Join-Path $AppRoot 'edge_extension') -Destination (Join-Path $PackageRoot 'edge_extension') -Recurse -Force
foreach ($name in @(
    'run.bat',
    'run_hidden.vbs',
    'Install_RAM_NativeHost.bat',
    'Install_RAM_NativeHost.ps1',
    'RAMNativeHost.cs'
)) {
    Copy-Item -LiteralPath (Join-Path $AppRoot $name) -Destination (Join-Path $PackageRoot $name) -Force
}

$toolsOutput = Join-Path $PackageRoot 'tools'
New-Item -ItemType Directory -Path $toolsOutput -Force | Out-Null
@'
This EXE overlay intentionally does not replace or include media tool binaries.
Keep the existing tools\ffmpeg.exe and all existing yt-dlp/Deno tools in place.
tools\ffmpeg.exe is required by the application before its main window can start.
'@ | Set-Content -LiteralPath (Join-Path $toolsOutput 'V366_EXE_OVERLAY_TOOL_REQUIREMENTS.txt') -Encoding utf8
Copy-Item -LiteralPath (Join-Path $AppRoot 'README_V366_WINDOWS_EXE_KO.txt') -Destination $PackageRoot -Force

# Verify the executable is a native 64-bit PE image before running its headless smoke mode.
$exeBytes = [System.IO.File]::ReadAllBytes((Join-Path $PackageRoot 'LiveStreamRecorder.exe'))
if ($exeBytes.Length -lt 256 -or $exeBytes[0] -ne 0x4D -or $exeBytes[1] -ne 0x5A) {
    throw 'LiveStreamRecorder.exe is not a valid Windows PE image.'
}
$peOffset = [BitConverter]::ToInt32($exeBytes, 0x3C)
if ($peOffset -lt 64 -or $peOffset + 6 -gt $exeBytes.Length) {
    throw 'PE header offset is outside the executable.'
}
if ($exeBytes[$peOffset] -ne 0x50 -or $exeBytes[$peOffset + 1] -ne 0x45) {
    throw 'PE signature is invalid.'
}
$machine = [BitConverter]::ToUInt16($exeBytes, $peOffset + 4)
if ($machine -ne 0x8664) { throw ('Expected AMD64 PE machine 0x8664, found 0x{0:X4}.' -f $machine) }

$env:LSR_PACKAGING_SMOKE_REPORT = $ReportPath
try {
    $exe = Join-Path $PackageRoot 'LiveStreamRecorder.exe'
    & $exe '--lsr-packaging-smoke-test'
    if ($LASTEXITCODE -ne 0) { throw "Frozen EXE smoke test returned exit code $LASTEXITCODE." }
} finally {
    Remove-Item Env:\LSR_PACKAGING_SMOKE_REPORT -ErrorAction SilentlyContinue
}
Assert-File $ReportPath 'frozen EXE smoke report'
$smoke = Get-Content -LiteralPath $ReportPath -Raw | ConvertFrom-Json
if ($smoke.version -ne 'V366' -or $smoke.passed -ne $true) {
    throw "Frozen EXE resource smoke test failed: $(Get-Content -LiteralPath $ReportPath -Raw)"
}
$failedChecks = @($smoke.checks.PSObject.Properties | Where-Object { $_.Value -ne $true } | ForEach-Object { $_.Name })
if ($failedChecks.Count -gt 0) { throw "Frozen EXE failed checks: $($failedChecks -join ', ')" }

$exePath = Join-Path $PackageRoot 'LiveStreamRecorder.exe'
$exeHash = (Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash.ToLowerInvariant()
$exeSize = (Get-Item -LiteralPath $exePath).Length
$buildInfo = [ordered]@{
    product = 'Live Stream Recorder'
    app_version = 'V366'
    edge_bridge = 'V365'
    edge_manifest = '0.53.0'
    artifact_kind = 'single-file Windows x64 EXE overlay'
    executable = 'LiveStreamRecorder.exe'
    executable_bytes = $exeSize
    executable_sha256 = $exeHash
    architecture = 'AMD64 / x64'
    python_runtime = 'CPython 3.12 x64 bundled by PyInstaller'
    pyinstaller_version = $pyinstallerVersion
    build_runner = 'GitHub-hosted windows-2025'
    source_commit = $env:GITHUB_SHA
    source_branch = $env:GITHUB_REF_NAME
    resource_layout = 'Immutable certs/vendor/HLS worker resources extracted to PyInstaller _MEIPASS; writable tools/state remain beside the EXE.'
    external_runtime_requirements = @(
        'Existing tools\ffmpeg.exe is required at application startup and is deliberately not bundled or overwritten.',
        'Retain the existing stable yt-dlp, YouTube yt-dlp-nightly and Deno tools; existing updater behavior is unchanged.',
        'The package overlays an existing V366 installation and is not a clean-install setup.'
    )
    preserved_contracts = @{
        raw_mse_payload_capture_v362 = 'DISABLED'
        cdp_debugger_permission = $false
        v360_mse_metadata_recovery = $true
        user_appdata_recordings_evidence_deleted = $false
    }
    validation = @{
        python_312_and_pyinstaller_pinned = 'PASS'
        py_compile_and_contract_tests = 'PASS'
        edge_bridge_identity_and_no_cdp = 'PASS'
        pe_amd64 = 'PASS'
        frozen_exe_resource_smoke = 'PASS'
        real_edge_recording_on_user_pc = 'NOT_TESTED'
    }
}
$buildInfo | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $BuildInfoPath -Encoding utf8

# Build a minimal overlay; do not copy tools, AppData, browser profiles, logs or recordings.
Add-Type -AssemblyName System.IO.Compression.FileSystem
if (Test-Path -LiteralPath $ZipPath) { Remove-Item -LiteralPath $ZipPath -Force }
[System.IO.Compression.ZipFile]::CreateFromDirectory(
    $PackageRoot,
    $ZipPath,
    [System.IO.Compression.CompressionLevel]::Optimal,
    $false
)

$sourceFiles = @(Get-ChildItem -LiteralPath $PackageRoot -File -Recurse)
$expectedNames = @($sourceFiles | ForEach-Object {
    $_.FullName.Substring($PackageRoot.Length + 1).Replace('\', '/')
} | Sort-Object)
$archive = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
try {
    $entries = @($archive.Entries | Where-Object { -not $_.FullName.EndsWith('/') })
    $actualNames = @($entries | ForEach-Object { $_.FullName } | Sort-Object)
    if (($expectedNames -join [char]10) -ne ($actualNames -join [char]10)) {
        throw "ZIP entry allowlist mismatch. Expected=$($expectedNames -join ',') Actual=$($actualNames -join ',')"
    }
    foreach ($entry in $entries) {
        $sourcePath = Join-Path $PackageRoot ($entry.FullName.Replace('/', '\'))
        if ((Get-Item -LiteralPath $sourcePath).Length -ne $entry.Length) {
            throw "ZIP size mismatch: $($entry.FullName)"
        }
        $stream = $entry.Open()
        try {
            $sha = [System.Security.Cryptography.SHA256]::Create()
            try {
                $entryHash = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
            } finally { $sha.Dispose() }
        } finally { $stream.Dispose() }
        $sourceHash = (Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($entryHash -ne $sourceHash) { throw "ZIP SHA-256 entry mismatch: $($entry.FullName)" }
    }
} finally {
    $archive.Dispose()
}

$zipHash = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
$zipBytes = (Get-Item -LiteralPath $ZipPath).Length
"$zipHash  $ZipName" | Set-Content -LiteralPath $ShaPath -Encoding ascii
$buildInfo.validation.zip_allowlist_crc_and_entry_sha256 = 'PASS'
$releaseBuildInfoPath = Join-Path $env:RUNNER_TEMP $BuildInfoName
$buildInfo | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $releaseBuildInfoPath -Encoding utf8
Copy-Item -LiteralPath $BuildInfoPath -Destination (Join-Path $env:RUNNER_TEMP $BuildInfoName) -Force

Write-Host "V366_WINDOWS_EXE=$exePath"
Write-Host "V366_WINDOWS_EXE_BYTES=$exeSize"
Write-Host "V366_WINDOWS_EXE_SHA256=$exeHash"
Write-Host "V366_WINDOWS_EXE_OVERLAY_ZIP=$ZipPath"
Write-Host "V366_WINDOWS_EXE_OVERLAY_ZIP_BYTES=$zipBytes"
Write-Host "V366_WINDOWS_EXE_OVERLAY_ZIP_SHA256=$zipHash"
Write-Host "V366_WINDOWS_EXE_SMOKE=PASS"
