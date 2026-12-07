@echo off
setlocal
chcp 65001 >nul
set "who=%AI_CHARACTER%"
if "%who%"=="" set /p "who=要錄哪位人物？（claude / deepseek / gemini / gpt / grok，直接 Enter 是 claude）："
if "%who%"=="" set "who=claude"
set "script="
if "%~1"=="" set /p "ver=字幕要哪一版？（1 跟播放器一樣／2 繁體／3 简体／4 兩版都錄，直接 Enter 是 1）："
if "%ver%"=="2" set "script=--script hant"
if "%ver%"=="3" set "script=--script hans"
if "%ver%"=="4" set "script=--script both"
node "%~dp0tools\story_video\make.mjs" -c %who% %script% %*
set "result=%errorlevel%"
pause
exit /b %result%
