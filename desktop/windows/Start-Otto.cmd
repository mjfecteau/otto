@echo off
setlocal
chcp 65001 >nul
set "OTTO_DATA_DIR=%LOCALAPPDATA%\914 Labs\Otto-Candidate"
set "PA_HOST=127.0.0.1"
set "PA_PORT=18767"
set "PYTHONIOENCODING=utf-8"
start "Otto Candidate engine - close this window to stop" /min "%~dp0otto-engine.exe" server
powershell -NoProfile -Command "Start-Sleep -Seconds 2"
start "" "http://127.0.0.1:18767/"
endlocal
