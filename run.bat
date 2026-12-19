@echo off
cd /d "%~dp0"
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
if not exist .env (
  copy .env.example .env >nul
  echo Created .env - paste your bot token into it, then run run.bat again.
  pause
  exit /b 1
)
python bot.py
pause
