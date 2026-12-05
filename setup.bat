@echo off
rem One-time setup: installs the Python packages the project needs.
cd /d "%~dp0"
python --version >nul 2>&1 && (set "PY=python") || (set "PY=py -3")
%PY% -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>&1 || (echo Python 3.12 or newer is required: https://www.python.org/downloads/ & pause & exit /b 1)
echo Installing packages with: %PY%
%PY% -m pip install -r requirements.txt
echo.
echo Done. Now double-click run_app.bat
pause
