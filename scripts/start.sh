#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -f requirements.txt ]; then cd ..; fi
if [ ! -x .venv/bin/python ]; then
    "${PYTHON:-python3}" -m venv .venv
fi
exec .venv/bin/python scripts/launch.py
