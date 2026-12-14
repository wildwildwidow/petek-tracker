PETEK TRACKER + AI — ОБНОВЛЕНИЕ

ЧТО УМЕЕТ
- Отвечает на обычные текстовые сообщения в подключённой Telegram-группе через Groq.
- Помнит последние сообщения группы (SQLite на Railway Volume) и учитывает контекст.
- Может обсуждать Deadlock, спорить по аргументам, признавать ошибки и менять мнение.
- Генерирует более разнообразные комментарии к событиям live-матча; если ИИ недоступен, использует запасные реплики.
- Сохраняет поиск активных матчей, live-поток, итоги матчей и статистические команды.
- /ai проверяет наличие ключа; /forgetai очищает контекст переписки группы.

ОБЯЗАТЕЛЬНЫЕ ПЕРЕМЕННЫЕ RAILWAY
BOT_TOKEN=существующий токен Telegram
GROQ_API_KEY=новый секретный ключ Groq (никогда не публиковать)
DEADLOCK_ACCOUNT_ID=1139961687
POLL_SECONDS=420
LIVE_POLL_SECONDS=25
LIVE_QUERY_TABLE=player_controller
TIMEZONE=Europe/Moscow
DATABASE_PATH=/data/petek_tracker.sqlite3
GROQ_MODEL=llama-3.1-8b-instant
AI_HISTORY_LIMIT=12
AI_MAX_REPLY_TOKENS=320
AI_REPLY_COOLDOWN=5
LOG_LEVEL=INFO

ВАЖНО: TELEGRAM PRIVACY MODE
Чтобы бот видел обычные сообщения группы, открой @BotFather → /setprivacy → выбери бота → Disable. Затем удали бота из группы и добавь обратно (или проверь, что он администратор). Telegram по умолчанию скрывает от бота большинство обычных сообщений в группе. См. https://core.telegram.org/bots/faq

ОБНОВЛЕНИЕ
1. Распакуй архив.
2. В GitHub открой репозиторий бота → Add file → Upload files.
3. Замени bot.py, requirements.txt, README_RU.txt, RAILWAY_VARIABLES.txt и .env.example.
4. Commit changes. Railway должен автоматически задеплоить изменения.
5. В Railway → Variables добавь GROQ_API_KEY и проверь GROQ_MODEL. Не загружай .env в GitHub.
6. В Telegram-группе отправь /setgroup, затем /ai и /health.

КОМАНДЫ
/start, /help, /setgroup, /ai, /forgetai, /health, /wr, /stats, /last

КАК РАБОТАЕТ ПАМЯТЬ
История последних сообщений хранится в SQLite на Volume /data. /forgetai очищает её для текущего чата. Не отправляй боту пароли, API-ключи и другую секретную информацию.

ОГРАНИЧЕНИЯ
- Groq имеет тарифные и скоростные лимиты; бесплатность/доступность конкретной модели зависит от текущего плана и аккаунта. При HTTP 429 бот временно не сможет получить ИИ-ответ.
- Для чтения обычных сообщений в группе обязательно отключить Telegram Privacy Mode и повторно добавить бота.
- Live-данные Deadlock зависят от доступности трансляции и внешнего API. Нельзя обещать мгновенную реакцию на каждое игровое событие.
- Бот не играет за Петека и не меняет игру; он анализирует только доступные данные.

БЕЗОПАСНОСТЬ
Никогда не помещай BOT_TOKEN или GROQ_API_KEY в GitHub, код, скриншоты или чат. Если ключ уже публиковался, отзови его в консоли провайдера и создай новый.
