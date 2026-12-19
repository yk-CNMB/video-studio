@echo off
setlocal
cd /d "%~dp0"
if not exist requirements.txt cd ..
set PYTHONUTF8=1
if exist ".venv\Scripts\python.exe" goto ready
where python >nul 2>nul || goto missing
python -c "import sys; sys.exit(sys.version_info < (3,13))" || goto missing
python -m venv .venv || goto failed
:ready
".venv\Scripts\python.exe" scripts\launch.py
if errorlevel 1 goto failed
exit /b 0
:missing
echo Please install Python 3.13 or 3.14 and enable Add Python to PATH.
:failed
pause
exit /b 1
