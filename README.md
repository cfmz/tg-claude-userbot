# tg-claude-userbot

Бот принимает команды на русском, LLM строит JSON-план, ваш аккаунт (юзербот) выполняет его. Один процесс, Telethon, SQLite.

## Быстрый старт
```bash
cp .env.example .env    # заполнить всё, кроме TG_SESSION и OWNER_ID
docker compose run --rm --build bot python -m app.login   # вписать TG_SESSION и OWNER_ID в .env
docker compose up -d --build
```
Перед этим на Linux: `mkdir -p data && sudo chown 1000 data`.

Сессия юзербота создаётся один раз (код из Telegram + 2FA), дальше сервер живёт на `TG_SESSION`. Боту сессия не нужна.
`TG_SESSION` = полный доступ к аккаунту: храните как пароль.

## Примеры фраз
- `напиши 3 любых слова в комментарии под https://t.me/channel/123 через 5 минут, каждые 10 минут, всего 50 раз`
- `отправь в @chatname «всем привет»`
- `прочитай последние сообщения @chatname`
- `покажи мои чаты`, `что за чат @chatname`, `найди в @chat слово X`
- `поставь ❤️ на https://t.me/channel/123`, `удали/перешли/закрепи сообщение …`, `создай опрос …`
- ответом на отчёт: `а теперь каждые 5 минут`, `отмени`
- переслать боту пост, затем написать, что сделать

## Команды и кнопки
`/help /list /status <id> /cancel <id> /pause <id> /resume <id> /dryrun on|off [id] /notify on|off|errors /ping`.
Под задачами кнопки ⏸ ▶️ ❌ ℹ️ (тот же код, что у команд).

## Деплой
**VPS (основной):** установить Docker (`curl -fsSL https://get.docker.com | sh`), клонировать репозиторий, выполнить быстрый старт. Логи: `docker compose logs -f`.

**Render (бесплатно, 24/7):** в дашборде Render → **New → Blueprint** → подключить репозиторий → Render сам прочитает `render.yaml` и создаст web-сервис на плане Free (регион Frankfurt). В форме создания он попросит секреты (у них `sync: false`): `TG_BOT_TOKEN`, `TG_API_HASH`, `TG_SESSION`, `LLM_API_KEY`, `STATE_TOKEN` (тот же GitHub-токен с правом на `cfmz/tg-claude-userbot-state`). Остальное уже прописано в `render.yaml`.

Что делает сервис сам:
- **Пинг от засыпания.** Бесплатный web-сервис Render засыпает после 15 минут без входящих запросов. Процесс поднимает HTTP-сервер (`/`, `/health`) на `PORT` и сам пингует `RENDER_EXTERNAL_URL/health` каждые 10 минут (`KEEPALIVE_INTERVAL=600`), поэтому сервис не засыпает. 750 бесплатных часов в месяц хватает на круглосуточную работу.
- **Сохранение состояния.** Диск у Render эфемерный: при рестарте/редеплое `bot.sqlite3` пропадает. `STATE_REPO`/`STATE_TOKEN` синхронизируют базу с приватным репозиторием (pull при старте, push каждые 5 минут и при остановке).
- **Один экземпляр.** При редеплое Render поднимает новый инстанс, не останавливая старый. `STARTUP_DELAY=45` держит паузу до подключения юзербота, чтобы сессия не использовалась с двух машин одновременно (иначе Telegram её аннулирует).
- **Внешний пинг.** `render-keepalive` (`.github/workflows/ping.yml`) раз в 10 минут дергает `/health`, если переменная репозитория `PING_URL` не задана — используется `https://tg-claude-userbot.onrender.com`. Это страховка на случай, если внутренний пинг почему-то не сработал.

Перед первым деплоем на Render уберите другие инстансы: отмените идущий job GitHub Actions и не запускайте `bot.yml` вручную (в workflow убран `schedule` — сам он больше не стартует).

**Fly.io** (без публичных портов):
```bash
fly launch --no-deploy --name <уникальное-имя>   # удалить из fly.toml секцию [http_service]
fly volumes create data --size 1
printf '\n[[mounts]]\n  source="data"\n  destination="/data"\n' >> fly.toml
fly secrets import < .env
fly deploy --ha=false
```
Если процесс не может писать в том: `fly ssh console -u root -C "chown bot /data"`.

**Railway:** `railway init`, `railway up`; в панели добавить Volume `/data`, переменные из `.env` и `RAILWAY_RUN_UID=0`. Это worker: домен и порт не нужны.

**GitHub Actions (резервный вариант без своего сервера):** `bot.yml` держит бота почти 6 часов за запуск и запускается вручную (`gh workflow run bot.yml`); очередь `concurrency` не даёт двум процессам работать одновременно. Автозапуска по расписанию больше нет — чтобы не пересекаться с Render и не делить одну сессию.
```bash
gh repo create tg-claude-userbot-state --private   # приватный репозиторий для bot.sqlite3
for k in TG_BOT_TOKEN TG_API_HASH TG_SESSION OWNER_ID LLM_API_KEY; do gh secret set $k; done
gh secret set STATE_TOKEN --body "$(gh auth token)"  # доступ к state-репо
gh workflow run bot.yml                              # ручной запуск; вход minutes задаёт длительность
```
Состояние (задачи, история) сохраняется в приватный репозиторий `tg-claude-userbot-state` шагом «Save state» при каждом завершении/отмене job. Ограничения: job не дольше 6 часов (cron может задержаться), в секретах лежит `TG_SESSION` — пользователь с правами на репозиторий имеет доступ к аккаунту.

Всегда запускайте ровно один экземпляр: два процесса с одной сессией могут её аннулировать и дублировать сообщения.

## Решения
- Комментарий: `GetDiscussionMessageRequest`, затем `send_message(группа, text, reply_to=корень)`. `comment_to` не используется: он принимает id поста **канала** вместе с самим каналом, а не id корня в группе.
- HTTP health-сервер (`app/health.py`) поднимается только при заданном `PORT`; в остальных деплоях не мешает.
- `STATE_REPO`/`STATE_TOKEN` включает синхронизацию SQLite с приватным GitHub-репо (нужна там, где диск эфемерный).
- Добавлены действия `update_task/cancel_task/pause_task/resume_task` для ответов на отчёты.
- `max_runs` считает только успешные запуски; 3 ошибки подряд → `failed`.
- FloodWait до 120 с ждём на месте, дольше переносим задачу с тем же текстом.
- Ограничений нет: `max_runs=0` означает «без ограничений» (∞), интервал и число запусков — как попросили; часовых лимитов действий нет.
- Действия: комментарии, сообщения, ответы, чтение/поиск, список чатов, инфо о чате, реакции, удаление/изменение/пересылка/закрепление, опросы, файлы по URL, «прочитано», вход/выход из чата, вопрос-ответ.
- Пока бот думает, в чате виден статус «печатает…».
- Без `OWNER_ID` владельцем становится первый написавший, поэтому задайте его сразу.

## Риски
Автоматизация личного аккаунта и повторяющиеся комментарии могут считаться спамом: возможны жалобы, бан в чате, ограничение или блокировка аккаунта. Лимиты риск не убирают. Начинайте с `DRY_RUN=true` и своего канала.
Все команды и тексты проходят через `LLM_BASE_URL`: используйте только провайдера, которому доверяете.

## Troubleshooting
- **FloodWait:** подождать, увеличить интервал.
- **Комментарии отключены:** у поста нет привязанной группы. В некоторых группах для комментария нужно вступить.
- **Сессия протухла:** Telegram → Настройки → Устройства: завершить старую, снова `app.login`.
- **Бот не отвечает:** `docker compose logs`, проверить токен и `OWNER_ID`, нажать Start у бота.

## Проверки
`pip install -r requirements.txt && ruff check . && pytest -q`

## Публикация на GitHub
Положите токен (classic с правом `repo` или fine-grained с `Contents: read/write` и `Administration: read/write`) в файл `.github-token` в папке проекта или на уровень выше — он в `.gitignore` и в коммит не попадёт. Затем:
```powershell
powershell -ExecutionPolicy Bypass -File scripts/publish.ps1   # Windows
```
```bash
bash scripts/publish.sh      # Linux / macOS / Git Bash
```
Скрипт создаст репозиторий `tg-claude-userbot`, закоммитит изменения и запушит `main`.
