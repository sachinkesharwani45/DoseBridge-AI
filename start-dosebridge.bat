@echo off
title DoseBridge AI - Local Server
cd /d "%~dp0backend"
echo Starting DoseBridge AI on http://127.0.0.1:8080 ...
start "" "http://127.0.0.1:8080"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8080
pause
