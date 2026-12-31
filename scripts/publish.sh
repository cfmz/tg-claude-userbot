#!/usr/bin/env bash
# Publishes this repository to GitHub.
# Token: GITHUB_TOKEN env var, or .github-token file in the repo (or one level above).
set -euo pipefail
cd "$(dirname "$0")/.."
NAME=tg-claude-userbot

if [ -z "${GITHUB_TOKEN:-}" ]; then
  for f in .github-token ../.github-token; do
    if [ -f "$f" ]; then GITHUB_TOKEN=$(tr -d '[:space:]' < "$f"); break; fi
  done
fi
: "${GITHUB_TOKEN:?set GITHUB_TOKEN or put the token into .github-token}"

api() { curl -fsS -H "Authorization: Bearer $GITHUB_TOKEN" -H "User-Agent: tg-claude-userbot" "$@"; }
OWNER=$(api https://api.github.com/user | python3 -c 'import sys,json;print(json.load(sys.stdin)["login"])')
STATUS=$(curl -sS -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $GITHUB_TOKEN" -H "User-Agent: tg-claude-userbot" "https://api.github.com/repos/$OWNER/$NAME")
if [ "$STATUS" = "404" ]; then
  api https://api.github.com/user/repos -d "{\"name\":\"$NAME\",\"private\":false,\"auto_init\":false,\"description\":\"Telegram bot with Claude brain + userbot executor: natural-language commands, scheduled commenting\"}" >/dev/null
fi

[ -d .git ] || git init -b main
git config user.name >/dev/null 2>&1 || git config user.name "$OWNER"
git config user.email >/dev/null 2>&1 || git config user.email "$OWNER@users.noreply.github.com"
git add -A
git diff --cached --quiet || git commit -m "tg-claude-userbot: bot + userbot executor, planner, scheduler, tests"
git remote remove origin >/dev/null 2>&1 || true
git remote add origin "https://github.com/$OWNER/$NAME.git"
AUTH=$(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 | tr -d '\n')
git -c http.extraHeader="Authorization: Basic $AUTH" push -u origin main
git ls-files
echo "https://github.com/$OWNER/$NAME"
