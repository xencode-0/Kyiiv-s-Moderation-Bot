#!/usr/bin/env bash
# Creates a virtualenv on first run, installs dependencies and starts the bot.
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install -q -r requirements.txt
[ -f .env ] || { cp .env.example .env; echo "Created .env - paste your bot token into it, then run ./run.sh again."; exit 1; }
exec python bot.py
