@echo off
cd /d "%~dp0"
if not exist .env (
  echo Missing .env - copy .env.example to .env and fill it in first.
  pause
  exit /b
)
.venv\Scripts\python bot.py
pause
