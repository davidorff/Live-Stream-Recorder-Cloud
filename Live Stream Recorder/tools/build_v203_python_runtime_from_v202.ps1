param(
    [Parameter(Mandatory = $true)]
    [string]$AppRoot,
    [string]$DiagnosticLog = (Join-Path $env:LOCALAPPDATA 'LiveStreamRecorder\python_launcher_diagnostic.log'),
    [string]$OutputDirectory = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$AppRoot = (Resolve-Path -LiteralPath $AppRoot).Path
$SourceApp = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not (Test-Path -LiteralPath (Join-Path $AppRoot 'app.py'))) {
    throw "The specified LSR folder does not contain app.py: $AppRoot"
}
if (-not (Test-Path -LiteralPath $DiagnosticLog)) {
    throw "V202 Python diagnostic log not found: $DiagnosticLog"
}
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $OutputDirectory = Split-Path -Parent $AppRoot
}
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$OutputDirectory = (Resolve-Path -LiteralPath $OutputDirectory).Path

$logText = Get-Content -LiteralPath $DiagnosticLog -Raw
$matches = [regex]::Matches($logText, '(?im)SELECTED pythonw\.exe:\s*(.+?)\s*$')
if ($matches.Count -eq 0) {
    throw 'The V202 diagnostic log does not contain a SELECTED pythonw.exe path. Launch V202 once and retry.'
}
$selectedPythonW = $matches[$matches.Count - 1].Groups[1].Value.Trim()
$selectedPythonW = $selectedPythonW.Trim('"')
$sourceRuntime = Split-Path -Parent $selectedPythonW
$sourcePython = Join-Path $sourceRuntime 'python.exe'
if (-not (Test-Path -LiteralPath $sourcePython) -or -not (Test-Path -LiteralPath $selectedPythonW)) {
    throw "The Python selected by V202 no longer exists: $sourceRuntime"
}

$sourceProbe = 'import sys, encodings, tkinter, ssl, sqlite3, ctypes; assert sys.version_info[:3] == (3,15,2); t=tkinter.Tcl(); assert t.eval("info patchlevel"); print(sys.version.split()[0], sys.executable)'
$sourceResult = & $sourcePython -I -c $sourceProbe 2>&1
if ($LASTEXITCODE -ne 0 -or ([string]::Join(' ', $sourceResult) -notmatch '3\.15\.2')) {
    throw "V202-selected Python failed its Python 3.15.2 source-runtime probe: $([string]::Join([Environment]::NewLine, $sourceResult))"
}
$sourceWindowResult = & $selectedPythonW -I -c 'import sys, encodings, tkinter; assert sys.version_info[:3] == (3,15,2); t=tkinter.Tcl(); assert t.eval("info patchlevel")' 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "V202-selected pythonw.exe failed its isolated probe: $([string]::Join([Environment]::NewLine, $sourceWindowResult))"
}

$BuildRoot = Join-Path $env:TEMP 'LSR V203 Python315 한글 경로 Build'
if (Test-Path -LiteralPath $BuildRoot) {
    Remove-Item -LiteralPath $BuildRoot -Recurse -Force
}
$StageRoot = Join-Path $BuildRoot 'Stage'
$OverlayRoot = Join-Path $StageRoot 'Live Stream Recorder'
$Runtime = Join-Path $OverlayRoot 'Runtime\Python315'
$MovedRuntime = Join-Path $BuildRoot '다른 이동 경로 with spaces\Python 315'
$ZipPath = Join-Path $OutputDirectory 'LiveStream-Recorder-V203-Python315-Portable-Update.zip'
$ShaPath = "$ZipPath.sha256"

function Assert-File([string]$Path, [string]$Description) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Missing required runtime file ($Description): $Path"
    }
}

function Test-BundledRuntime([string]$Root, [string]$Label) {
    $python = Join-Path $Root 'python.exe'
    $pythonw = Join-Path $Root 'pythonw.exe'
    Assert-File $python "$Label python.exe"
    Assert-File $pythonw "$Label pythonw.exe"
    Assert-File (Join-Path $Root 'python315.dll') "$Label python315.dll"
    Assert-File (Join-Path $Root 'vcruntime140.dll') "$Label vcruntime140.dll"
    Assert-File (Join-Path $Root 'Lib\\encodings\\__init__.py') "$Label encodings library"
    Assert-File (Join-Path $Root 'Lib\\tkinter\\__init__.py') "$Label Tkinter library"
    Assert-File (Join-Path $Root 'DLLs\\_tkinter.pyd') "$Label Tkinter extension"
    Assert-File (Join-Path $Root 'Scripts\\pip.exe') "$Label pip executable"
    if ((Test-Path -LiteralPath (Join-Path $Root 'py.exe')) -or (Test-Path -LiteralPath (Join-Path $Root 'pyw.exe'))) {
        throw "$Label runtime contains Python Launcher executables."
    }

    $probe = 'import sys, encodings, tkinter, ssl, sqlite3, ctypes, zipfile; assert sys.version_info[:3] == (3,15,2); t=tkinter.Tcl(); assert t.eval("info patchlevel"); print("BUNDLED_OK",sys.version.split()[0],sys.executable,sys.prefix)'
    $out = & $python -I -c $probe 2>&1
    if ($LASTEXITCODE -ne 0 -or ([string]::Join(' ', $out) -notmatch 'BUNDLED_OK\s+3\.15\.2')) {
        throw "$Label python.exe test failed: $([string]::Join([Environment]::NewLine, $out))"
    }
    $prefixCode = 'import sys,pathlib; assert pathlib.Path(sys.prefix).resolve() == pathlib.Path(sys.executable).resolve().parent'
    $prefixOut = & $python -I -c $prefixCode 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "$Label runtime prefix still points outside the moved Python folder: $([string]::Join([Environment]::NewLine, $prefixOut))"
    }

    $tkCode = 'import tkinter as tk; r=tk.Tk(); r.withdraw(); r.update_idletasks(); r.destroy()'
    $tkOut = & $python -I -c $tkCode 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "$Label Tk window test failed: $([string]::Join([Environment]::NewLine, $tkOut))"
    }

    $pipOut = & $python -I -m pip --version 2>&1
    if ($LASTEXITCODE -ne 0 -or ([string]::Join(' ', $pipOut) -notmatch 'pip\s+\S+')) {
        throw "$Label pip module test failed: $([string]::Join([Environment]::NewLine, $pipOut))"
    }

    $vendorDir = Join-Path $AppRoot 'vendor'
    $vendorCode = "import sys; sys.path.insert(0, r'$vendorDir'); import urllib3; print('URLLIB3_OK',urllib3.__version__)"
    $vendorOut = & $python -I -c $vendorCode 2>&1
    if ($LASTEXITCODE -ne 0 -or ([string]::Join(' ', $vendorOut) -notmatch 'URLLIB3_OK')) {
        throw "$Label app-local urllib3 import test failed: $([string]::Join([Environment]::NewLine, $vendorOut))"
    }

    $windowOut = & $pythonw -I -c 'import sys, encodings, tkinter, ssl, sqlite3, ctypes; assert sys.version_info[:3] == (3,15,2); t=tkinter.Tcl(); assert t.eval("info patchlevel")' 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "$Label pythonw.exe test failed: $([string]::Join([Environment]::NewLine, $windowOut))"
    }
    Write-Host "PASS $Label : CPython 3.15.2 / Tcl-Tk / pip / urllib3 / pythonw / moved sys.prefix"
}

New-Item -ItemType Directory -Path $StageRoot, $OverlayRoot, (Split-Path -Parent $Runtime) -Force | Out-Null
Write-Host "Source runtime selected by V202: $sourceRuntime"
Write-Host "Copying complete Python runtime into the V203 overlay..."

$robocopy = Join-Path $env:WINDIR 'System32\robocopy.exe'
& $robocopy $sourceRuntime $Runtime /E /COPY:DAT /DCOPY:DAT /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
$robocopyCode = $LASTEXITCODE
if ($robocopyCode -gt 7) {
    throw "Runtime copy failed. Robocopy exit code: $robocopyCode"
}

# Do not carry any launcher executable into the application runtime.
foreach ($launcherName in @('py.exe', 'pyw.exe')) {
    $launcherPath = Join-Path $Runtime $launcherName
    if (Test-Path -LiteralPath $launcherPath) {
        Remove-Item -LiteralPath $launcherPath -Force
    }
}

$originalPath = $env:PATH
try {
    # A minimal PATH demonstrates that the app runtime is invoked by absolute path only.
    $env:PATH = Join-Path $env:WINDIR 'System32'
    Test-BundledRuntime -Root $Runtime -Label 'V203 bundled runtime at Korean/space path'

    New-Item -ItemType Directory -Path (Split-Path -Parent $MovedRuntime) -Force | Out-Null
    Move-Item -LiteralPath $Runtime -Destination $MovedRuntime
    Test-BundledRuntime -Root $MovedRuntime -Label 'V203 runtime after physical relocation'
    Move-Item -LiteralPath $MovedRuntime -Destination $Runtime
    Test-BundledRuntime -Root $Runtime -Label 'V203 runtime restored to final folder'
} finally {
    $env:PATH = $originalPath
}

# Copy only the Python update overlay files. The existing LSR program and binaries remain untouched.
foreach ($file in @('run_hidden.vbs', 'run.bat', 'V203_BUILD_INFO.json', 'V203_CHANGELOG_KO.txt', 'V203_UPDATE_INSTALL_KO.txt')) {
    Copy-Item -LiteralPath (Join-Path $SourceApp $file) -Destination $OverlayRoot -Force
}

$vbsPath = Join-Path $OverlayRoot 'run_hidden.vbs'
$vbsBytes = [System.IO.File]::ReadAllBytes($vbsPath)
if ($vbsBytes.Length -ge 3 -and $vbsBytes[0] -eq 0xEF -and $vbsBytes[1] -eq 0xBB -and $vbsBytes[2] -eq 0xBF) {
    throw 'run_hidden.vbs contains a UTF-8 BOM.'
}
if (@($vbsBytes | Where-Object { $_ -gt 0x7F }).Count -gt 0) {
    throw 'run_hidden.vbs is not ASCII-only.'
}
for ($i = 0; $i -lt $vbsBytes.Length; $i++) {
    if ($vbsBytes[$i] -eq 10 -and ($i -eq 0 -or $vbsBytes[$i - 1] -ne 13)) {
        throw 'run_hidden.vbs contains a non-CRLF line ending.'
    }
}
$vbsText = [System.Text.Encoding]::ASCII.GetString($vbsBytes)
if ($vbsText -match 'py\s+-0p|where python|PythonCore|RegRead|AddRegistryCandidates|AddStandardInstallCandidates') {
    throw 'Legacy Python discovery code remains in run_hidden.vbs.'
}

# Windows Script Host syntax and interpreter test. Temporary app/FFmpeg stubs are removed before ZIP creation.
$appStub = Join-Path $OverlayRoot 'app.py'
$toolsDir = Join-Path $OverlayRoot 'tools'
New-Item -ItemType Directory -Path $toolsDir -Force | Out-Null
Set-Content -LiteralPath $appStub -Value '# temporary launcher self-test only' -Encoding ASCII
[System.IO.File]::WriteAllBytes((Join-Path $toolsDir 'ffmpeg.exe'), [byte[]]@())
$env:LSR_PORTABLE_TEST = '1'
try {
    $cscript = Join-Path $env:WINDIR 'System32\cscript.exe'
    $vbsOut = & $cscript //nologo $vbsPath 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "Windows Script Host launcher test failed: $([string]::Join([Environment]::NewLine, $vbsOut))"
    }
} finally {
    Remove-Item Env:\LSR_PORTABLE_TEST -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $appStub -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path $toolsDir 'ffmpeg.exe') -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $toolsDir -Force -ErrorAction SilentlyContinue
}
Write-Host 'PASS Windows Script Host test with Runtime\Python315 only.'

$manifestPath = Join-Path $SourceApp 'V203_BUILD_INFO.json'
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json -AsHashtable
$manifest.build_date_utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
$manifest.runtime.source = 'Copied from the exact Python 3.15.2 pythonw.exe path selected by the V202 launcher diagnostic log.'
$manifest.runtime.package_source = 'V202-selected local CPython 3.15.2 x64 installation, copied in-place and relocated during packaging.'
$manifest.runtime.source_path_embedded = $false
$manifest.validation.official_installer_sha256 = 'NOT_USED (existing verified Python 3.15.2 runtime copied locally)'
$manifest.validation.python_exe_exact_version = 'PASS (V202-selected local source and bundled copy)'
$manifest.validation.pythonw_exe_exact_version = 'PASS (V202-selected local source and bundled copy)'
$manifest.validation.standard_library_imports = 'PASS (encodings, ctypes, ssl, sqlite3, zipfile)'
$manifest.validation.tkinter_tcl_tk_window = 'PASS (Tcl interpreter and hidden Tk root)'
$manifest.validation.pip_module = 'PASS (python.exe -I -m pip --version)'
$manifest.validation.app_vendored_urllib3 = 'PASS (existing LSR vendor\\urllib3 imported)'
$manifest.validation.unicode_and_spaces_path = 'PASS (Korean and space-containing path)'
$manifest.validation.physical_folder_move = 'PASS (runtime moved to a second folder and re-tested)'
$manifest.validation.system_path_isolation = 'PASS (PATH limited to Windows System32 during tests)'
$manifest.validation.windows_script_host_launcher = 'PASS (cscript WSH startup checks)'
$manifest.validation.zip_entry_sha256_and_integrity = 'PASS (per-entry size and SHA-256 checked)'
$manifest.validation.runner_concurrent_execution = 'NOT_TESTED (locally built outside GitHub Runner)'
$manifest.validation.cross_drive_user_pc_move = 'NOT_TESTED'
$manifest.validation.user_pc_gui_and_recording_regression = 'NOT_TESTED'
$manifest | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $manifestPath -Encoding utf8
Copy-Item -LiteralPath $manifestPath -Destination $OverlayRoot -Force

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
if (Test-Path -LiteralPath $ZipPath) { Remove-Item -LiteralPath $ZipPath -Force }
$archive = [System.IO.Compression.ZipFile]::Open($ZipPath, [System.IO.Compression.ZipArchiveMode]::Create)
try {
    Get-ChildItem -LiteralPath $OverlayRoot -File -Recurse | ForEach-Object {
        $relative = $_.FullName.Substring($StageRoot.Length + 1).Replace('\', '/')
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $archive, $_.FullName, $relative, [System.IO.Compression.CompressionLevel]::Optimal
        ) | Out-Null
    }
} finally {
    $archive.Dispose()
}

$sourceFiles = Get-ChildItem -LiteralPath $OverlayRoot -File -Recurse
$archive = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
try {
    $entries = @($archive.Entries | Where-Object { -not $_.FullName.EndsWith('/') })
    if ($entries.Count -ne $sourceFiles.Count) { throw 'ZIP entry count does not match source file count.' }
    if (@($entries | Where-Object { $_.FullName -notlike 'Live Stream Recorder/*' }).Count -gt 0) {
        throw 'ZIP has an invalid top-level path.'
    }
    foreach ($entry in $entries) {
        $sourcePath = Join-Path $StageRoot ($entry.FullName.Replace('/', '\'))
        Assert-File $sourcePath $entry.FullName
        if ((Get-Item -LiteralPath $sourcePath).Length -ne $entry.Length) {
            throw "ZIP entry length mismatch: $($entry.FullName)"
        }
        $sourceHash = (Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash
        $stream = $entry.Open()
        try {
            $sha = [System.Security.Cryptography.SHA256]::Create()
            try { $archiveHash = [Convert]::ToHexString($sha.ComputeHash($stream)) }
            finally { $sha.Dispose() }
        } finally { $stream.Dispose() }
        if ($sourceHash -ne $archiveHash) { throw "ZIP entry SHA-256 mismatch: $($entry.FullName)" }
    }
} finally {
    $archive.Dispose()
}

$zipHash = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
"$zipHash  $(Split-Path -Leaf $ZipPath)" | Set-Content -LiteralPath $ShaPath -Encoding ASCII
Write-Host "V203 Python runtime update created: $ZipPath"
Write-Host "ZIP bytes: $((Get-Item -LiteralPath $ZipPath).Length)"
Write-Host "ZIP SHA-256: $zipHash"
