#!/usr/bin/env bash
# Usage: read -rs GITHUB_TOKEN; export GITHUB_TOKEN; bash scripts/publish.sh
set -euo pipefail
cd "$(dirname "$0")/.."
: "${GITHUB_TOKEN:?set GITHUB_TOKEN}"
NAME=tg-claude-userbot
api() { curl -fsS -H "Authorization: Bearer $GITHUB_TOKEN" "$@"; }
OWNER=$(api https://api.github.com/user | python3 -c 'import sys,json;print(json.load(sys.stdin)["login"])')
api https://api.github.com/user/repos -d "{\"name\":\"$NAME\",\"private\":false,\"auto_init\":false,\"description\":\"Telegram bot with Claude brain + userbot executor: natural-language commands, scheduled commenting\"}" >/dev/null
git init -b main
git config user.name >/dev/null || git config user.name "$OWNER"
git config user.email >/dev/null || git config user.email "$OWNER@users.noreply.github.com"
git add .gitignore .dockerignore .env.example requirements.txt pyproject.toml Dockerfile docker-compose.yml
git commit -m "Project setup and Docker"
git add app tests
git commit -m "Bot, userbot executor, planner, scheduler and tests"
git add README.md scripts
git commit -m "Docs and publish script"
git remote add origin "https://github.com/$OWNER/$NAME.git"
AUTH=$(printf 'x-access-token:%s' "$GITHUB_TOKEN" | base64 | tr -d '\n')
git -c http.extraHeader="Authorization: Basic $AUTH" push -u origin main
git ls-files
echo "https://github.com/$OWNER/$NAME"
