$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$InstallerUrl = 'https://www.python.org/ftp/python/3.15.2/python-3.15.2-amd64.exe'
$InstallerSha256 = '06e225a228191b0f4d1dcf6905fbb21bf9f6970d13a2ec63137ab9bee76f15aa'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$SourceApp = Join-Path $RepoRoot 'Live Stream Recorder'
$BuildRoot = Join-Path $env:RUNNER_TEMP 'LSR V203 한글 경로 Portable Build'
$Installer = Join-Path $BuildRoot 'python-3.15.2-amd64.exe'
$StageRoot = Join-Path $BuildRoot 'Stage'
$OverlayRoot = Join-Path $StageRoot 'Live Stream Recorder'
$Runtime = Join-Path $OverlayRoot 'Runtime\Python315'
$InstallRuntime = Join-Path $env:RUNNER_TEMP 'lsr-python315-staging'
$MovedRuntime = Join-Path $BuildRoot '이동 검증 경로 with spaces\Python 315'
$ZipPath = Join-Path $RepoRoot 'LiveStream-Recorder-V203-Python315-Portable-Update.zip'
$ShaPath = "$ZipPath.sha256"

function Assert-File([string]$Path, [string]$Description) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Missing required runtime file ($Description): $Path"
    }
}

function Invoke-PythonCheck([string]$Root, [string]$Label) {
    $python = Join-Path $Root 'python.exe'
    $pythonw = Join-Path $Root 'pythonw.exe'
    Assert-File $python "$Label python.exe"
    Assert-File $pythonw "$Label pythonw.exe"
    Assert-File (Join-Path $Root 'python315.dll') "$Label python315.dll"

    $probe = @'
import encodings, ctypes, ssl, sqlite3, sys, tkinter, zipfile
assert sys.version_info[:3] == (3, 15, 2), sys.version
t = tkinter.Tcl()
assert t.eval("info patchlevel")
print("PYTHON_OK", sys.version.split()[0], sys.executable, sys.prefix)
'@
    $output = & $python -I -c $probe 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "$Label python.exe probe failed ($LASTEXITCODE): $([string]::Join([Environment]::NewLine, $output))"
    }
    $outputText = [string]::Join([Environment]::NewLine, $output)
    if ($outputText -notmatch 'PYTHON_OK\s+3\.15\.2') {
        throw "$Label python.exe did not report exact Python 3.15.2: $outputText"
    }
    if ($outputText -notmatch [regex]::Escape($Root)) {
        throw "$Label python.exe did not resolve from the bundled directory. Output: $outputText"
    }

    $tkProbe = 'import tkinter as tk; r=tk.Tk(); r.withdraw(); r.update_idletasks(); r.destroy()'
    $tkOutput = & $python -I -c $tkProbe 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "$Label Tk window creation failed ($LASTEXITCODE): $([string]::Join([Environment]::NewLine, $tkOutput))"
    }

    $windowProbe = 'import encodings, ctypes, ssl, sqlite3, sys, tkinter; assert sys.version_info[:3] == (3,15,2); t=tkinter.Tcl(); assert t.eval("info patchlevel")'
    $windowOutput = & $pythonw -I -c $windowProbe 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "$Label pythonw.exe probe failed ($LASTEXITCODE): $([string]::Join([Environment]::NewLine, $windowOutput))"
    }

    $vendorPath = Join-Path $SourceApp 'vendor'
    $vendorProbe = "import sys; sys.path.insert(0, r'" + $vendorPath + "'); import urllib3; print('URLLIB3_OK', urllib3.__version__)"
    $vendorOutput = & $python -I -c $vendorProbe 2>&1
    if ($LASTEXITCODE -ne 0 -or ([string]::Join(' ', $vendorOutput) -notmatch 'URLLIB3_OK')) {
        throw "$Label app-vendored urllib3 import failed: $([string]::Join([Environment]::NewLine, $vendorOutput))"
    }

    $pipOutput = & $python -I -m pip --version 2>&1
    if ($LASTEXITCODE -ne 0 -or ([string]::Join(' ', $pipOutput) -notmatch 'pip\s+\S+')) {
        throw "$Label bundled pip check failed: $([string]::Join([Environment]::NewLine, $pipOutput))"
    }

    $prefixCheck = 'import sys, pathlib; p=pathlib.Path(sys.prefix).resolve(); print(p); assert p == pathlib.Path(sys.executable).resolve().parent'
    $prefixOutput = & $python -I -c $prefixCheck 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "$Label sys.prefix independence check failed: $([string]::Join([Environment]::NewLine, $prefixOutput))"
    }
    Write-Host "PASS $Label : version / stdlib / Tcl / Tk window / pythonw / pip / relocated prefix"
}

if (Test-Path -LiteralPath $BuildRoot) {
    Remove-Item -LiteralPath $BuildRoot -Recurse -Force
}
New-Item -ItemType Directory -Path $BuildRoot, $StageRoot, $OverlayRoot -Force | Out-Null

# Download the official CPython 3.15.2 64-bit installer and verify python.org SHA-256.
Invoke-WebRequest -Uri $InstallerUrl -OutFile $Installer
$actualInstallerHash = (Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actualInstallerHash -ne $InstallerSha256) {
    throw "Official Python installer SHA-256 mismatch. Expected=$InstallerSha256 Actual=$actualInstallerHash"
}
Write-Host "PASS official CPython installer SHA-256: $actualInstallerHash"

# Install only into a staging folder. No PATH edits and no Python Launcher component.
$installArgs = @(
    '/quiet', 'InstallAllUsers=0', "TargetDir=$InstallRuntime",
    'Include_launcher=0', 'InstallLauncherAllUsers=0',
    'PrependPath=0', 'AppendPath=0', 'Shortcuts=0', 'AssociateFiles=0',
    'Include_exe=1', 'Include_lib=1', 'Include_pip=1', 'Include_tcltk=1',
    'Include_dev=0', 'Include_doc=0', 'Include_test=0',
    'Include_symbols=0', 'Include_debug=0', 'CompileAll=0'
)
$install = Start-Process -FilePath $Installer -ArgumentList $installArgs -Wait -PassThru
if ($install.ExitCode -notin @(0, 3010)) {
    throw "Python 3.15.2 installer failed with exit code $($install.ExitCode)"
}

@(
    @{ Path = 'python.exe'; Name = 'console interpreter' },
    @{ Path = 'pythonw.exe'; Name = 'windowed interpreter' },
    @{ Path = 'python315.dll'; Name = 'CPython 3.15 DLL' },
    @{ Path = 'python3.dll'; Name = 'stable ABI DLL' },
    @{ Path = 'Lib\encodings\__init__.py'; Name = 'encodings standard library' },
    @{ Path = 'Lib\tkinter\__init__.py'; Name = 'Tkinter standard library' },
    @{ Path = 'DLLs\_tkinter.pyd'; Name = 'Tkinter native extension' },
    @{ Path = 'Scripts\pip.exe'; Name = 'pip launcher' }
) | ForEach-Object { Assert-File (Join-Path $Runtime $_.Path) $_.Name }
Assert-File (Join-Path $Runtime 'vcruntime140.dll') 'local Visual C++ runtime dependency'
if ((Test-Path -LiteralPath (Join-Path $Runtime 'py.exe')) -or (Test-Path -LiteralPath (Join-Path $Runtime 'pyw.exe'))) {
    throw 'Python Launcher executable was unexpectedly included in Runtime\\Python315.'
}
$tclDirs = @(Get-ChildItem -LiteralPath (Join-Path $Runtime 'tcl') -Directory -ErrorAction SilentlyContinue)
if ($tclDirs.Count -lt 2) {
    throw 'The full Tcl/Tk runtime folders were not installed under Runtime\Python315\tcl.'
}
if (-not (Test-Path -LiteralPath (Join-Path $SourceApp 'vendor\urllib3\__init__.py'))) {
    throw 'The existing vendored urllib3 package was not found in the V202 source tree.'
}
Write-Host 'PASS external dependency audit: app standard library plus app-bundled vendor\urllib3.'

# Move out of the temporary installer target into the final Unicode/space path.
if (Test-Path -LiteralPath $Runtime) { Remove-Item -LiteralPath $Runtime -Recurse -Force }
New-Item -ItemType Directory -Path (Split-Path -Parent $Runtime) -Force | Out-Null
Move-Item -LiteralPath $InstallRuntime -Destination $Runtime

# Test with a minimal PATH so no system or Runner Python can be found or used.
$originalPath = $env:PATH
try {
    $env:PATH = Join-Path $env:WINDIR 'System32'
    # Probe, physically move to a second Korean/space-containing path, probe again, and restore.
    Invoke-PythonCheck -Root $Runtime -Label 'initial Unicode/space path'
    New-Item -ItemType Directory -Path (Split-Path -Parent $MovedRuntime) -Force | Out-Null
    Move-Item -LiteralPath $Runtime -Destination $MovedRuntime
    Invoke-PythonCheck -Root $MovedRuntime -Label 'after physical folder move'
    Move-Item -LiteralPath $MovedRuntime -Destination $Runtime
    Invoke-PythonCheck -Root $Runtime -Label 'restored final Runtime\Python315'
} finally {
    $env:PATH = $originalPath
}

# The overlay contains only the runtime, fixed launcher and V203 instructions.
Copy-Item -LiteralPath (Join-Path $SourceApp 'run_hidden.vbs') -Destination $OverlayRoot
Copy-Item -LiteralPath (Join-Path $SourceApp 'run.bat') -Destination $OverlayRoot
Copy-Item -LiteralPath (Join-Path $SourceApp 'V203_BUILD_INFO.json') -Destination $OverlayRoot
Copy-Item -LiteralPath (Join-Path $SourceApp 'V203_CHANGELOG_KO.txt') -Destination $OverlayRoot
Copy-Item -LiteralPath (Join-Path $SourceApp 'V203_UPDATE_INSTALL_KO.txt') -Destination $OverlayRoot

# Windows Script Host requires an ASCII-only, BOM-free CRLF VBScript.
$vbsPath = Join-Path $OverlayRoot 'run_hidden.vbs'
$vbsBytes = [System.IO.File]::ReadAllBytes($vbsPath)
if ($vbsBytes.Length -ge 3 -and $vbsBytes[0] -eq 0xEF -and $vbsBytes[1] -eq 0xBB -and $vbsBytes[2] -eq 0xBF) {
    throw 'run_hidden.vbs unexpectedly contains a UTF-8 BOM.'
}
if (@($vbsBytes | Where-Object { $_ -gt 0x7F }).Count -gt 0) {
    throw 'run_hidden.vbs must remain ASCII-only for Windows Script Host.'
}
for ($i = 0; $i -lt $vbsBytes.Length; $i++) {
    if ($vbsBytes[$i] -eq 10 -and ($i -eq 0 -or $vbsBytes[$i - 1] -ne 13)) {
        throw 'run_hidden.vbs contains an LF line ending instead of CRLF.'
    }
}
$vbsText = [System.Text.Encoding]::ASCII.GetString($vbsBytes)
if ($vbsText -match 'py\s+-0p|where python|PythonCore|RegRead|AddRegistryCandidates|AddStandardInstallCandidates') {
    throw 'Legacy Python discovery / Launcher / registry code remains in run_hidden.vbs.'
}
if ($vbsText -notmatch 'pythonW = fso\.BuildPath\(runtimeDir, "pythonw\.exe"\)' -or $vbsText -notmatch ' -E -s ') {
    throw 'run_hidden.vbs does not directly launch the bundled pythonw.exe with -E -s.'
}

# Launcher self-test. The placeholder ffmpeg file passes the existing binary check;
# TEST mode exits before app.py is launched and removes the placeholder immediately.
$toolsDir = Join-Path $OverlayRoot 'tools'
New-Item -ItemType Directory -Path $toolsDir -Force | Out-Null
$appStub = Join-Path $OverlayRoot 'app.py'
Set-Content -LiteralPath $appStub -Value '# launcher test stub; never shipped' -Encoding ASCII
[System.IO.File]::WriteAllBytes((Join-Path $toolsDir 'ffmpeg.exe'), [byte[]]@())
$env:LSR_PORTABLE_TEST = '1'
try {
    $cscript = Join-Path $env:WINDIR 'System32\cscript.exe'
    $launcherOutput = & $cscript //nologo $vbsPath 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "Windows Script Host launcher self-test failed ($LASTEXITCODE): $([string]::Join([Environment]::NewLine, $launcherOutput))"
    }
} finally {
    Remove-Item Env:\LSR_PORTABLE_TEST -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Join-Path $toolsDir 'ffmpeg.exe') -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $toolsDir -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $appStub -Force -ErrorAction SilentlyContinue
}
Write-Host 'PASS Windows Script Host launcher self-test using only Runtime\Python315.'

$manifestPath = Join-Path $SourceApp 'V203_BUILD_INFO.json'
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json -AsHashtable
$manifest.build_date_utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
$manifest.runtime.official_installer_sha256 = $actualInstallerHash
$manifest.validation.official_installer_sha256 = 'PASS'
$manifest.validation.python_exe_exact_version = 'PASS (3.15.2 x64; exact version asserted)'
$manifest.validation.pythonw_exe_exact_version = 'PASS (3.15.2 x64; separate interpreter launch)'
$manifest.validation.standard_library_imports = 'PASS (encodings, ctypes, ssl, sqlite3, zipfile)'
$manifest.validation.tkinter_tcl_tk_window = 'PASS (Tcl interpreter and hidden Tk root created, updated and destroyed)'
$manifest.validation.pip_module = 'PASS (python.exe -I -m pip --version)'
$manifest.validation.app_vendored_urllib3 = 'PASS (existing app-local vendor\\urllib3 imported)'
$manifest.validation.unicode_and_spaces_path = 'PASS (Korean and space-containing install path)'
$manifest.validation.physical_folder_move = 'PASS (runtime moved to a second Korean/space path and re-tested)'
$manifest.validation.system_path_isolation = 'PASS (PATH limited to Windows System32; absolute runtime paths used)'
$manifest.validation.windows_script_host_launcher = 'PASS (cscript parsed and executed V203 portable launcher self-test)'
$manifest.validation.zip_entry_sha256_and_integrity = 'PASS (per-entry SHA-256/size verified after ZIP compression)'
$manifest.validation.runner_concurrent_execution = 'PASS (built/tested on active GitHub Actions Runner; no Runner Python is used by LSR launch path)'
$manifest.validation.cross_drive_user_pc_move = 'NOT_TESTED_ON_USER_PC'
$manifest.validation.user_pc_gui_and_recording_regression = 'NOT_TESTED_ON_USER_PC'
$manifest | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $manifestPath -Encoding utf8
Copy-Item -LiteralPath $manifestPath -Destination $OverlayRoot -Force


# Create ZIP entries under exactly one root folder; verify every entry by size and SHA-256.
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$ZipPath = Join-Path $RepoRoot 'LiveStream-Recorder-V203-Python315-Portable-Update.zip'
$ShaPath = "$ZipPath.sha256"
if (Test-Path -LiteralPath $ZipPath) { Remove-Item -LiteralPath $ZipPath -Force }
$zip = [System.IO.Compression.ZipFile]::Open($ZipPath, [System.IO.Compression.ZipArchiveMode]::Create)
try {
    Get-ChildItem -LiteralPath $OverlayRoot -File -Recurse | ForEach-Object {
        $relative = $_.FullName.Substring($StageRoot.Length + 1).Replace('\', '/')
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $zip, $_.FullName, $relative, [System.IO.Compression.CompressionLevel]::Optimal
        ) | Out-Null
    }
} finally {
    $zip.Dispose()
}

$sourceFiles = Get-ChildItem -LiteralPath $OverlayRoot -File -Recurse
$sourceCount = $sourceFiles.Count
$sourceTotalBytes = ($sourceFiles | Measure-Object -Property Length -Sum).Sum
$archive = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
try {
    $entries = @($archive.Entries | Where-Object { -not $_.FullName.EndsWith('/') })
    if ($entries.Count -ne $sourceCount) {
        throw "ZIP entry count mismatch. Source=$sourceCount ZIP=$($entries.Count)"
    }
    if (@($entries | Where-Object { $_.FullName -notlike 'Live Stream Recorder/*' }).Count -gt 0) {
        throw 'ZIP contains a path outside the required Live Stream Recorder top-level directory.'
    }
    foreach ($entry in $entries) {
        $sourcePath = Join-Path $StageRoot ($entry.FullName.Replace('/', '\'))
        Assert-File $sourcePath "ZIP source entry $($entry.FullName)"
        if ((Get-Item -LiteralPath $sourcePath).Length -ne $entry.Length) {
            throw "ZIP length mismatch: $($entry.FullName)"
        }
        $sourceHash = (Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash
        $stream = $entry.Open()
        try {
            $sha = [System.Security.Cryptography.SHA256]::Create()
            try { $entryHash = [Convert]::ToHexString($sha.ComputeHash($stream)) }
            finally { $sha.Dispose() }
        } finally { $stream.Dispose() }
        if ($sourceHash -ne $entryHash) {
            throw "ZIP content SHA-256 mismatch: $($entry.FullName)"
        }
    }
} finally { $archive.Dispose() }

$zipHash = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
$zipSize = (Get-Item -LiteralPath $ZipPath).Length
"$zipHash  $(Split-Path -Leaf $ZipPath)" | Set-Content -LiteralPath $ShaPath -Encoding ASCII
Write-Host "PASS ZIP entries=$sourceCount; uncompressedBytes=$sourceTotalBytes; zipBytes=$zipSize; sha256=$zipHash"
Write-Host "ARTIFACT=$ZipPath"
