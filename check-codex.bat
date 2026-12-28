@echo off
setlocal
chcp 65001 >nul
set "runtime=%LOCALAPPDATA%\GalLove\runtime-312"
if exist "%runtime%\Lib\site-packages\galgame_assistant\__main__.py" (
    cd /d "%runtime%" || exit /b 1
    "%runtime%\Scripts\python.exe" -I -B -X utf8 -u -m galgame_assistant --data-dir "%~dp0data" --check-codex-once
    goto finish
)
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Python environment missing. See README.md.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -B -X utf8 -u run.py --check-codex-once
:finish
set "result=%errorlevel%"
pause
exit /b %result%
