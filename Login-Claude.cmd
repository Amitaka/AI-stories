@echo off
rem Opens Claude Code in this folder so you can sign in once (type /login, then /exit).
rem The player's chat box uses this same Claude Code login.
rem   Login-Claude.cmd --which   only prints which claude.exe would be used.
setlocal
cd /d "%~dp0"
set "PY=%~dp0Irodori-TTS\.venv\Scripts\python.exe"
set "CLAUDE="
set "FOUND=%TEMP%\ai-stories-claude-path.txt"
rem Same lookup as the server (app\server\chat.py find_claude), so both use the same copy.
"%PY%" -I tools\which_claude.py > "%FOUND%" 2>nul
set /p CLAUDE=<"%FOUND%"
del "%FOUND%" >nul 2>nul
if not defined CLAUDE (
  echo Claude Code was not found. Install it, or put its path in app\config.json as "claude_path".
  pause
  exit /b 1
)
if /i "%~1"=="--which" (
  echo %CLAUDE%
  exit /b 0
)
echo Signing in to Claude Code for the AI Stories chat box.
echo In the window below, type  /login  and follow the browser sign-in. Then type  /exit .
echo.
"%CLAUDE%"
endlocal
