#!/usr/bin/env bash
# One-command start for Mac / Linux.
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
pip install -q -r requirements.txt
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env. Open it, paste your GEMINI_API_KEY, then run ./run.sh again."
  exit 1
fi
python -m app.main
