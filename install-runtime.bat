@echo off
setlocal
cd /d "%~dp0" || exit /b 1
set "runtime=%LOCALAPPDATA%\GalLove\runtime-312"
if not exist "%runtime%\pyvenv.cfg" (
    py -3.12 -I -m venv "%runtime%"
    if errorlevel 1 goto failed
)
"%runtime%\Scripts\python.exe" -I -m pip --isolated install --disable-pip-version-check --only-binary=:all: --no-cache-dir .
if errorlevel 1 goto failed
"%runtime%\Scripts\python.exe" -I -m pip --disable-pip-version-check check
if errorlevel 1 goto failed
echo GalLove installed. Close any older GalLove window and open start.bat.
exit /b 0

:failed
echo Installation failed. Check the messages above.
pause
exit /b 1
