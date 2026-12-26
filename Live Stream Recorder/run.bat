@echo off
rem LiveStream Recorder V366 - packaged EXE first, CPython launcher fallback
setlocal
cd /d "%~dp0"
echo.
echo LiveStream Recorder V366
echo Launching LiveStreamRecorder.exe when present; otherwise using the legacy Python launcher.
echo Existing tools, Edge extension, settings and recordings are preserved.
echo.
wscript.exe //nologo "%~dp0run_hidden.vbs"
exit /b %errorlevel%
