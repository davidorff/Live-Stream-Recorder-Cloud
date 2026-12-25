@echo off
setlocal EnableExtensions
title LiveStream Recorder - Remove Embedded Python Runtime

set "LSR_APP_DIR=%~dp0"
set "LSR_PY_DIR=%~dp0Runtime\Python315"

echo.
echo LiveStream Recorder - embedded Python runtime removal
echo Target:
echo "%LSR_PY_DIR%"
echo.

if not exist "%LSR_APP_DIR%app.py" (
  echo [STOP] app.py was not found beside this batch file.
  echo Place this batch file in the root of the Live Stream Recorder folder.
  pause
  exit /b 2
)

if not exist "%LSR_PY_DIR%\" (
  echo [INFO] Runtime\Python315 does not exist. Nothing to remove.
  exit /b 0
)

if not exist "%LSR_PY_DIR%\python.exe" if not exist "%LSR_PY_DIR%\pythonw.exe" if not exist "%LSR_PY_DIR%\python315.dll" (
  echo [STOP] Expected Python runtime marker files were not found.
  echo No files were deleted.
  pause
  exit /b 3
)

rem Safety validation: target must be a real child directory of this LSR folder, not a junction.
powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $root=[IO.Path]::GetFullPath($env:LSR_APP_DIR).TrimEnd('\')+'\'; $target=[IO.Path]::GetFullPath($env:LSR_PY_DIR).TrimEnd('\'); if(-not $target.StartsWith($root,[StringComparison]::OrdinalIgnoreCase)){Write-Error 'Target is outside the LSR folder'; exit 20}; $item=Get-Item -LiteralPath $target -Force; if(($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0){Write-Error 'Target is a reparse point/junction; refusing deletion'; exit 21}; if(-not (Test-Path -LiteralPath (Join-Path $target 'python.exe')) -and -not (Test-Path -LiteralPath (Join-Path $target 'pythonw.exe')) -and -not (Test-Path -LiteralPath (Join-Path $target 'python315.dll'))){Write-Error 'Runtime marker missing'; exit 22}; $prefix=$target.TrimEnd('\')+'\'; $running=Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase) }; if($running){$running | ForEach-Object {Write-Output ('RUNNING PID='+$_.ProcessId+' '+$_.ExecutablePath)}; exit 10}; exit 0"
if errorlevel 1 (
  echo.
  echo [STOP] Safety validation failed, a process is still running, or process inspection was unavailable.
  echo Close LiveStream Recorder and retry. Nothing was deleted.
  pause
  exit /b 10
)

if /I "%~1"=="/DRYRUN" (
  echo [DRY RUN] Target passed the safety checks. No files were deleted.
  exit /b 0
)

echo This operation deletes ONLY:
echo "%LSR_PY_DIR%"
echo.
echo It does not delete or modify:
echo   app.py, tools, FFmpeg/FFprobe, yt-dlp, Deno, RAMNativeHost
echo   HLS/WebRTC/YouTube code, Edge extension, vendor, user settings or AppData
echo.
choice /C YN /N /M "Delete the embedded Runtime\Python315 folder? [Y/N] "
if errorlevel 2 (
  echo [CANCEL] No files were deleted.
  exit /b 0
)

rmdir /S /Q "%LSR_PY_DIR%"
if exist "%LSR_PY_DIR%\" (
  echo [ERROR] The target folder could not be completely removed.
  echo Check whether files are locked or in use:
  echo "%LSR_PY_DIR%"
  pause
  exit /b 11
)

echo.
echo [DONE] Only Runtime\Python315 has been removed.
echo LSR will now discover an installed compatible Python when run.bat is started.
echo.
pause
exit /b 0
