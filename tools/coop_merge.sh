#!/usr/bin/env bash
# Codex puts its finished work into main itself. Run in Mindful-codex:
#   git pull --no-rebase origin main      take in Claude's latest first
#   bash tools/coop_merge.sh              checks, tests everything, then updates main
#   bash tools/coop_merge.sh --check      the same without updating main
# It only moves main forward to a commit that passed, and stops if anything is off.
# It never touches Claude's uncommitted work: git refuses if the same file is involved.
set -u
stop() { echo "NOT MERGED: $*"; exit 1; }
cd "$(git rev-parse --show-toplevel)" || exit 2
[ "$(git branch --show-current)" = "codex/art" ] || stop "run this in Mindful-codex, on codex/art"
[ -z "$(git status --porcelain)" ] || stop "commit your work first"
git fetch -q origin || stop "cannot reach the main folder"
git merge-base --is-ancestor origin/main HEAD || stop "main has moved on. First: git pull --no-rebase origin main"
[ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ] || { echo "Nothing new to merge."; exit 0; }
bash tools/coop_check.sh origin/main HEAD || stop "ask for those files in docs/coop/from_codex.md"
tip="$(git rev-parse HEAD)"
bash tools/test.sh || stop "the tests must pass first"
[ "${1:-}" = "--check" ] && { echo "Ready: $tip"; exit 0; }
main="$(git remote get-url origin)"
[ "$(git -C "$main" branch --show-current)" = "main" ] || stop "the main folder is not on main"
git -C "$main" fetch -q codex || stop "main cannot reach this folder"
# Moves forward only: fails if Claude has committed since the tests began.
git -C "$main" merge --ff-only "$tip" || stop "main changed, or Claude is editing one of these files. Pull and try again"
git fetch -q origin; echo "MERGED: main is now $(git -C "$main" log -1 --format='%h %s')"
