@echo off
cd /d "%~dp0"
if not exist .env (
  echo First create a .env file by copying .env.example and entering your own secrets.
  pause
  exit /b 1
)
py -3 server.py
if errorlevel 1 python server.py
pause
