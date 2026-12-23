#!/usr/bin/env bash
# Every test, in parallel (about 20 s). Uses the virtual environment of the
# installed Mindful next to this folder; set MINDFUL_PYTHON to use another.
set -u
cd "$(git rev-parse --show-toplevel)" || exit 2
root="$PWD"
py="${MINDFUL_PYTHON:-$root/../Mindful/.venv/Scripts/python.exe}"
[ -x "$py" ] || py="$root/../Mindful/.venv/bin/python"
[ -x "$py" ] || { echo "No Python found: set MINDFUL_PYTHON"; exit 2; }
export PYTHONUTF8=1 HF_HUB_OFFLINE=1
logs="$(mktemp -d)"; pids=(); names=()
run() { names+=("$1"); ( cd "$2" && shift 2 && "$@" ) > "$logs/${#names[@]}" 2>&1 & pids+=($!); }
for t in MIND/mind/tests/test_*.py; do n="$(basename "$t" .py)"; run "MIND $n" MIND "$py" -m unittest "mind.tests.$n"; done
for t in Mindful/tests/test_*.py Mindful/test_*_boot.py; do run "Mindful $(basename "$t")" Mindful "$py" "${t#Mindful/}"; done
if command -v node >/dev/null; then
  for t in Mindful/frontend/*.js Mindful/frontend/sprites/*.js Mindful/frontend/visuals/*.js; do [ -f "$t" ] && run "syntax $t" . node --check "$t"; done
  [ -f tools/visual_test.js ] && run "visual contract" . node tools/visual_test.js
fi
bad=0
for i in "${!pids[@]}"; do wait "${pids[$i]}" || { bad=$((bad+1)); echo "FAIL ${names[$i]}"; tail -15 "$logs/$((i+1))"; }; done
echo "$(( ${#pids[@]} - bad )) of ${#pids[@]} test files passed"; [ $bad = 0 ]
