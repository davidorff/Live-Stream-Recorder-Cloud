@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install_RAM_NativeHost.ps1"
if errorlevel 1 (
  echo.
  echo Native host installation failed.
  pause
  exit /b 1
)
echo.
pause
