@echo off
rem Starts the app and opens it in the browser. Close this window to stop it.
cd /d "%~dp0"
python --version >nul 2>&1 && (set "PY=python") || (set "PY=py -3")
start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep 4; Start-Process 'http://127.0.0.1:5000'"
echo Main page (learner view + researcher panel): http://127.0.0.1:5000
echo All sessions and reports:                   http://127.0.0.1:5000/monitor
echo Close this window to stop the app.
%PY% -m eeg_learning.app
pause
