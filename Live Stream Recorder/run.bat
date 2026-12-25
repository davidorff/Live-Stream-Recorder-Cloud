@echo off
rem LiveStream Recorder V210 - automatic compatible Python discovery
setlocal
cd /d "%~dp0"
echo.
echo LiveStream Recorder V210 - automatic Python discovery
echo Searching registered Python, Python Launcher, PATH, standard folders and Runner Tool Cache.
echo A candidate is selected only after Python version, x64, pythonw, standard library and Tcl/Tk tests.
echo No PATH or registry settings are modified.
echo Existing recording engines, tools, settings and AppData are preserved.
echo.
wscript.exe //nologo "%~dp0run_hidden.vbs"
exit /b %errorlevel%
