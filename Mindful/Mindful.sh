#!/usr/bin/env bash
cd "$(dirname "$0")" || exit 1
PYTHONUTF8=1 exec .venv/bin/python app.py
