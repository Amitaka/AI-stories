@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\update_art.ps1" -Character deepseek %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
