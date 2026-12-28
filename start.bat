@echo off
setlocal
chcp 65001 >nul
set "runtime=%LOCALAPPDATA%\GalLove\runtime-312"
if exist "%runtime%\Lib\site-packages\galgame_assistant\__main__.py" (
    cd /d "%runtime%" || exit /b 1
    start "" "%runtime%\Scripts\pythonw.exe" -I -m galgame_assistant --data-dir "%~dp0data"
    exit /b
)
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" run.py
) else if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" run.py
) else (
    python run.py
)
