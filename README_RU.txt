PETEK TRACKER 4.1 — DEADLOCK + STEAM + DISCORD RADAR

ЧТО ДОБАВЛЕНО
- Discord Gateway подключается отдельным официальным bot account и принимает Presence Update для указанного Discord User ID.
- Видит отображаемые Discord-статус и Rich Presence: игры, стримы, прослушивание/просмотр — только если Discord передаёт их боту.
- В Telegram пишет о заметном запуске/завершении игры или стрима и о смене online/offline статуса; музыкальные и прочие мелкие изменения сохраняет для контекста ИИ без спама.
- Steam Radar опрашивает публичный Steam-профиль раз в 60 секунд: online/offline и запущенная игра, если Steam показывает эти данные.
- ИИ получает снапшоты Steam/Discord с отметкой свежести и обязан отличать подтверждённые данные от догадок.
- Добавлена команда /discord для диагностики Discord-соединения.
- Существующие Telegram, Groq, Deadlock, SQLite, команды и Railway Volume сохранены.

ВАЖНЫЕ ОГРАНИЧЕНИЯ
- Discord Presence требует включённый Presence Intent в Developer Portal и доступного события от общего сервера. Discord может скрывать активность; отсутствие события не означает, что Петек офлайн.
- В коде используется Discord raw presence update: для него достаточно Presence Intent; Message Content и чтение переписок не включаются.
- Бот отслеживает только один заданный Discord User ID, а не всех участников.
- Steam API показывает только доступные публичные поля. Если профиль или игровая активность скрыты настройками приватности, бот не сможет их восстановить.
- Steam опрашивается раз в минуту; это не «секунда в секунду». Deadlock live-данные по-прежнему зависят от API и наличия доступного live-потока.
- Название игры не означает, что известны действия внутри неё. Матчевые действия, покупки и решения можно утверждать только при наличии соответствующих live-данных.
- Используй мониторинг с ведома Петека; не пытайся обходить его настройки приватности. Бот не читает личные сообщения Discord и не устанавливается на компьютер Петека.

ЧТО ДОБАВИТЬ В RAILWAY → VARIABLES
Обязательное для Discord Radar:
DISCORD_BOT_TOKEN=токен Discord-бота (держи в секрете)
DISCORD_USER_ID=634943723062558730

Обязательное для Steam Radar:
STEAM_API_KEY=ключ Steam Web API
STEAM_ID64=76561199100227415

Необязательное:
DISCORD_GUILD_ID=ID общего сервера (если задан, события принимаются только с него)
DISCORD_NOTIFY_STATUS=true
STEAM_POLL_SECONDS=60

Остальные значения см. RAILWAY_VARIABLES.txt. Не меняй существующие BOT_TOKEN и GROQ_API_KEY, если Telegram-бот уже работает. Не загружай .env или секреты в GitHub. Сохрани Railway Volume с Mount Path /data.

КАК ПОЛУЧИТЬ STEAM API KEY
1. Открой https://steamcommunity.com/dev/apikey.
2. Войди в Steam под своим аккаунтом.
3. Зарегистрируй Web API Key (для домена можно указать localhost, если форма требует значение).
4. Добавь полученный ключ только в Railway → Variables как STEAM_API_KEY. Не отправляй его в чат и не добавляй в GitHub.

ОБНОВЛЕНИЕ НА GITHUB / RAILWAY
1. Распакуй архив.
2. В GitHub открой репозиторий бота.
3. Замени bot.py, requirements.txt, README_RU.txt, RAILWAY_VARIABLES.txt и .env.example файлами из архива.
4. Commit changes. Дождись нового Deploy в Railway.
5. В Railway → Variables добавь DISCORD_BOT_TOKEN, DISCORD_USER_ID, STEAM_API_KEY и STEAM_ID64. Существующие переменные не удаляй.
6. Проверь, что Volume /data остался подключён.
7. В Telegram-группе выполни /setgroup (если группа уже подключена, повторная команда безопасна), затем /health и /discord.
8. Для проверки Discord попроси Петека сменить игру/статус или запустить игру заново, чтобы Discord отправил новое событие. Для проверки Steam дождись первого опроса (до 60 секунд), затем используй /health.

КОМАНДЫ
/start, /help, /setgroup, /ai, /forgetai, /health, /discord, /wr, /stats, /last, /career, /activity, /review, /poke, /stickers

БЕЗОПАСНОСТЬ
Никогда не помещай BOT_TOKEN, GROQ_API_KEY, DISCORD_BOT_TOKEN или STEAM_API_KEY в GitHub, код, скриншоты или чат. Если секрет публиковался, отзови его и создай новый.
