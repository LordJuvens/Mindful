#!/usr/bin/env bash
# Did Codex's branch stay inside its own files (docs/coop/codex_owns.txt)?
#   bash tools/coop_check.sh                    in Mindful-codex: commits + uncommitted work
#   bash tools/coop_check.sh main codex/codex/art   in Mindful-github: before a merge
set -u
cd "$(git rev-parse --show-toplevel)" || exit 2
base="${1:-origin/main}"; tip="${2:-HEAD}"
from="$(git merge-base "$base" "$tip")" || { echo "FAIL no common history: $base $tip"; exit 2; }
# The list comes from the base, so a branch cannot widen its own permissions.
owns="$(git show "$base:docs/coop/codex_owns.txt")" || exit 2
files="$(git -c core.quotepath=off diff --no-renames --name-only "$from" "$tip")" || exit 2
if [ $# -lt 2 ]; then
  files="$files
$(git -c core.quotepath=off diff --no-renames --name-only HEAD)
$(git -c core.quotepath=off ls-files --others --exclude-standard)"
fi
bad=0; n=0
while IFS= read -r f; do
  [ -z "$f" ] && continue
  n=$((n + 1)); ok=0
  while IFS= read -r p; do
    p="${p%$'\r'}"
    case "$p" in ""|\#*) continue ;; esac
    # shellcheck disable=SC2254
    case "$f" in $p) ok=1; break ;; esac
  done <<< "$owns"
  [ $ok = 1 ] || { echo "NOT CODEX'S: $f"; bad=$((bad + 1)); }
done <<< "$(printf '%s\n' "$files" | sort -u)"
[ $bad = 0 ] && echo "OK: $n changed file(s), all Codex's" || { echo "FAIL: $bad of $n file(s) belong to Claude"; exit 1; }
