@echo off
setlocal
rem Rebuilds the work-window animations from characters\<who>\image\work whenever a sheet is saved.
"%~dp0tools\.venv\Scripts\python.exe" "%~dp0tools\work_art.py" all --watch %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
