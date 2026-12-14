import asyncio
import logging
import os
import random
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("petek-tracker")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ACCOUNT_ID = os.getenv("DEADLOCK_ACCOUNT_ID", "1139961687").strip()
# Public match-history endpoint: do not use force_refetch; it has a strict Steam quota.
API_URL = f"https://api.deadlock-api.com/v1/players/{ACCOUNT_ID}/match-history"
POLL_SECONDS = max(360, int(os.getenv("POLL_SECONDS", "420")))
TIMEZONE_NAME = os.getenv("TIMEZONE", "Europe/Moscow").strip() or "UTC"
DB_PATH = os.getenv("DATABASE_PATH", "petek_tracker.sqlite3").strip()
STICKER_IDS = [s.strip() for s in os.getenv("STICKER_FILE_IDS", "").split(",") if s.strip()]

try:
    LOCAL_TZ = ZoneInfo(TIMEZONE_NAME)
except ZoneInfoNotFoundError:
    log.warning("Неизвестная временная зона %s; используем UTC", TIMEZONE_NAME)
    LOCAL_TZ = timezone.utc
    TIMEZONE_NAME = "UTC"


def connect_db():
    path = Path(DB_PATH)
    if str(path.parent) not in ("", "."):
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def init_db():
    with connect_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS matches (
                match_id INTEGER PRIMARY KEY,
                start_time INTEGER NOT NULL,
                outcome INTEGER NOT NULL,
                kills INTEGER NOT NULL,
                deaths INTEGER NOT NULL,
                assists INTEGER NOT NULL,
                hero_id INTEGER,
                duration INTEGER
            )
        """)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(matches)").fetchall()}
        if "notified" not in columns:
            conn.execute("ALTER TABLE matches ADD COLUMN notified INTEGER NOT NULL DEFAULT 0")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_matches_start_time ON matches(start_time)")
        conn.commit()


def get_setting(key):
    with connect_db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else None


def set_setting(key, value):
    with connect_db() as conn:
        conn.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
        conn.commit()


def insert_match(match):
    """Returns True only if this match was newly inserted."""
    match_id = int(match["match_id"])
    with connect_db() as conn:
        cur = conn.execute("""
            INSERT OR IGNORE INTO matches
            (match_id,start_time,outcome,kills,deaths,assists,hero_id,duration,notified)
            VALUES (?,?,?,?,?,?,?,?,0)
        """, (
            match_id,
            int(match.get("start_time", 0)),
            int(match.get("player_match_outcome", 0)),
            int(match.get("player_kills", 0)),
            int(match.get("player_deaths", 0)),
            int(match.get("player_assists", 0)),
            match.get("hero_id"),
            int(match.get("match_duration_s", 0)),
        ))
        conn.commit()
        return cur.rowcount == 1


def mark_match_notified(match_id):
    with connect_db() as conn:
        conn.execute("UPDATE matches SET notified=1 WHERE match_id=?", (int(match_id),))
        conn.commit()


def pending_notifications(limit=100):
    with connect_db() as conn:
        return conn.execute("""
            SELECT match_id,start_time,outcome,kills,deaths,assists,hero_id,duration
            FROM matches WHERE notified=0 AND outcome IN (1,2)
            ORDER BY start_time ASC LIMIT ?
        """, (limit,)).fetchall()


def fetch_matches_for_day(day):
    start = datetime.combine(day, time.min, tzinfo=LOCAL_TZ)
    end = start + timedelta(days=1)
    with connect_db() as conn:
        return conn.execute("""
            SELECT match_id,start_time,outcome,kills,deaths,assists,hero_id,duration
            FROM matches
            WHERE start_time >= ? AND start_time < ? AND outcome IN (1,2)
            ORDER BY start_time ASC
        """, (int(start.timestamp()), int(end.timestamp()))).fetchall()


def fetch_recent_matches(limit=10):
    with connect_db() as conn:
        return conn.execute("""
            SELECT match_id,start_time,outcome,kills,deaths,assists,hero_id,duration
            FROM matches WHERE outcome IN (1,2)
            ORDER BY start_time DESC LIMIT ?
        """, (limit,)).fetchall()


async def fetch_history(client):
    response = await client.get(API_URL, timeout=30)
    if response.status_code in (429, 503, 504):
        retry_after = response.headers.get("Retry-After", "")
        raise ApiTemporarilyUnavailable(
            f"Deadlock API HTTP {response.status_code}; Retry-After={retry_after or 'не указан'}",
            int(retry_after) if retry_after.isdigit() else None,
        )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise ValueError(f"Неожиданный формат истории матчей: {type(payload).__name__}")
    return sorted(payload, key=lambda item: int(item.get("start_time", 0)))


class ApiTemporarilyUnavailable(Exception):
    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def duration_text(seconds):
    seconds = max(0, int(seconds or 0))
    return f"{seconds // 60} мин."


def build_match_message(match):
    kills = int(match.get("player_kills", 0))
    deaths = int(match.get("player_deaths", 0))
    assists = int(match.get("player_assists", 0))
    outcome = int(match.get("player_match_outcome", 0))

    if outcome == 1:
        intro = random.choice([
            "ПЕТЕК ПОБЕДИЛ. ЗАПИШИТЕ ДАТУ В КАЛЕНДАРЬ 🏆",
            "НЕУЖЕЛИ ПЕТЕК ВСПОМНИЛ, КАК ИГРАТЬ? 😂",
            "ПОБЕДА! СЕГОДНЯ ПЕТЕК НЕ БЫЛ БЛАГОТВОРИТЕЛЬНОСТЬЮ ДЛЯ ВРАГОВ 😭",
        ])
        ending = "ЛАДНО, ЭТО БЫЛО НЕПЛОХО. НО НЕ ЗАЗНАВАЙСЯ."
    elif outcome == 2:
        intro = random.choice([
            "ПЕТЕЕЕК, ЭТО БЫЛ МАТЧ ИЛИ ПОДАРОК ПРОТИВНИКАМ? 💀",
            "ПЕТЕК СНОВА ЗАШЁЛ В ИГРУ, ЧТОБЫ ПРОКАЧАТЬ ВРАЖЕСКУЮ КОМАНДУ 😭",
            "СРОЧНО ВЫЗЫВАЙТЕ ТЕХПОДДЕРЖКУ. ПЕТЕК НАЖАЛ НА ПОИСК МАТЧА 😂",
        ])
        ending = "НЕ РАССТРАИВАЙСЯ. СЛЕДУЮЩИЙ МАТЧ МОЖНО ПРОИГРАТЬ ЕЩЁ КРАСИВЕЕ."
    else:
        return None

    if deaths >= 10:
        comment = "ДЕСЯТЬ СМЕРТЕЙ И БОЛЬШЕ. ПЕТЕК, ТЫ ТАМ ПРОПУСК ОФОРМИЛ?"
    elif deaths > kills + assists:
        comment = "СМЕРТЕЙ БОЛЬШЕ, ЧЕМ ПОЛЬЗЫ. ЭТО УЖЕ СТАБИЛЬНОСТЬ."
    elif kills >= 10 and deaths <= 5:
        comment = "ОПА, А ВОТ ЭТО УЖЕ ПОХОЖЕ НА ИГРУ. НЕПРИВЫЧНО."
    else:
        comment = "СТАТИСТИКА ПРИНЯТА. КОМИССИЯ ПО ПЕТЕКУ СОБИРАЕТСЯ."

    return (
        f"{intro}\n\n"
        f"📊 K/D/A: {kills}/{deaths}/{assists}\n"
        f"⏱ Длительность: {duration_text(match.get('match_duration_s'))}\n\n"
        f"{comment}\n{ending}"
    )


async def send_match(bot, chat_id, match):
    message = build_match_message(match)
    if not message:
        return
    await bot.send_message(chat_id=chat_id, text=message)
    if STICKER_IDS:
        try:
            await bot.send_sticker(chat_id=chat_id, sticker=random.choice(STICKER_IDS))
        except Exception:
            log.exception("Не удалось отправить стикер; проверь STICKER_FILE_IDS")


def day_summary(day):
    rows = fetch_matches_for_day(day)
    wins = sum(1 for row in rows if row[2] == 1)
    losses = sum(1 for row in rows if row[2] == 2)
    total = wins + losses
    wr = wins / total * 100 if total else 0.0
    return wins, losses, total, wr


def roast_for_wr(total, wr):
    if total == 0:
        return "ПЕТЕК СЕГОДНЯ НЕ ИГРАЛ. ВОЗМОЖНО, ЭТО БЫЛО ЕГО ЛУЧШЕЕ РЕШЕНИЕ."
    if wr < 40:
        return "ПЕТЕК, ЭТО УЖЕ НЕ ВИНРЕЙТ, А ЗАПРОС НА ТЕХПОДДЕРЖКУ 💀"
    if wr >= 60:
        return "НЕПЛОХО, ПЕТЕК. МЫ ПОЧТИ ПЕРЕСТАЛИ В ТЕБЯ СОМНЕВАТЬСЯ 😂"
    return "СРЕДНИЙ ДЕНЬ. СРЕДНИЙ ПЕТЕК. СТАБИЛЬНОСТЬ."


def format_wr(day, wins, losses, total, wr):
    label = day.strftime("%d.%m.%Y")
    return (
        f"📊 ВИНРЕЙТ ПЕТЕКА ЗА {label}\n\n"
        f"🏆 Победы: {wins}\n"
        f"💀 Поражения: {losses}\n"
        f"🎮 Матчи: {total}\n"
        f"📈 WINRATE: {wr:.1f}%\n\n"
        f"{roast_for_wr(total, wr)}\n"
        f"🕒 Часовой пояс: {TIMEZONE_NAME}"
    )


async def poll_loop(app: Application):
    initialized = get_setting("initialized") == "1"
    async with httpx.AsyncClient(headers={"User-Agent": "PetekTracker/1.1"}) as client:
        while True:
            wait_seconds = POLL_SECONDS
            try:
                history = await fetch_history(client)
                if history:
                    if not initialized:
                        # Initial import: seed database without posting old matches to the group.
                        inserted = sum(1 for match in history if insert_match(match))
                        with connect_db() as conn:
                            conn.execute("UPDATE matches SET notified=1")
                            conn.commit()
                        set_setting("initialized", "1")
                        initialized = True
                        log.info("Первичная синхронизация завершена; импортировано матчей: %s", inserted)
                    else:
                        new_count = sum(1 for match in history if insert_match(match))
                        if new_count:
                            log.info("Новых матчей обнаружено: %s", new_count)

                    # Failed Telegram sends remain pending and are retried on the next poll.
                    chat_id = get_setting("group_chat_id")
                    if chat_id:
                        for row in pending_notifications():
                            match_id, start_time, outcome, kills, deaths, assists, hero_id, duration = row
                            payload = {
                                "match_id": match_id,
                                "start_time": start_time,
                                "player_match_outcome": outcome,
                                "player_kills": kills,
                                "player_deaths": deaths,
                                "player_assists": assists,
                                "hero_id": hero_id,
                                "match_duration_s": duration,
                            }
                            try:
                                await send_match(app.bot, int(chat_id), payload)
                                mark_match_notified(match_id)
                            except Exception:
                                log.exception("Не удалось отправить уведомление о матче %s; повторим позже", match_id)
                                break
                else:
                    log.info("API вернул пустую историю; ждём следующей проверки")
            except ApiTemporarilyUnavailable as exc:
                log.warning("%s", exc)
                if exc.retry_after:
                    wait_seconds = max(POLL_SECONDS, min(exc.retry_after, 3600))
            except httpx.HTTPError:
                log.exception("Сетевая ошибка при запросе Deadlock API")
            except Exception:
                log.exception("Ошибка цикла отслеживания матчей")
            await asyncio.sleep(wait_seconds)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "💀 ПЕТЕК TRACKER НА СВЯЗИ.\n\n"
        "/setgroup — подключить эту группу\n"
        "/wr — винрейт за сегодня\n"
        "/wr YYYY-MM-DD — винрейт за дату\n"
        "/stats — последние 10 матчей\n"
        "/last — последний сохранённый матч\n"
        "/health — состояние трекера\n"
        "/help — все команды"
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "КОМАНДЫ ПЕТЕК TRACKER 💀\n\n"
        "/setgroup — назначить эту группу для игровых сообщений\n"
        "/wr — винрейт за сегодняшний день\n"
        "/wr 2026-12-14 — винрейт за выбранную дату\n"
        "/stats — сводка последних 10 засчитанных матчей\n"
        "/last — последний сохранённый матч\n"
        "/health — состояние подключения и последняя синхронизация\n"
        "/chatid — ID текущего чата\n\n"
        f"Часовой пояс статистики: {TIMEZONE_NAME}"
    )


async def cmd_chatid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"ID этого чата: `{update.effective_chat.id}`", parse_mode="Markdown")


async def cmd_setgroup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type not in ("group", "supergroup"):
        await update.message.reply_text("Команду /setgroup нужно выполнить в общей группе.")
        return
    set_setting("group_chat_id", update.effective_chat.id)
    await update.message.reply_text("💀 ГРУППА ПОДКЛЮЧЕНА. НОВЫЕ РЕЗУЛЬТАТЫ ПЕТЕКА БУДУТ ПОЯВЛЯТЬСЯ ЗДЕСЬ.")


async def cmd_wr(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) > 1:
        await update.message.reply_text("Формат: /wr или /wr 2026-12-14")
        return
    if context.args:
        try:
            selected_day = date.fromisoformat(context.args[0])
        except ValueError:
            await update.message.reply_text("Неверная дата. Используй формат YYYY-MM-DD, например /wr 2026-12-14")
            return
    else:
        selected_day = datetime.now(LOCAL_TZ).date()

    wins, losses, total, wr = day_summary(selected_day)
    await update.message.reply_text(format_wr(selected_day, wins, losses, total, wr))


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = fetch_recent_matches(10)
    if not rows:
        await update.message.reply_text("Пока нет сохранённых матчей. Дождись первой синхронизации API.")
        return
    wins = sum(1 for row in rows if row[2] == 1)
    losses = sum(1 for row in rows if row[2] == 2)
    kills = sum(row[3] for row in rows)
    deaths = sum(row[4] for row in rows)
    assists = sum(row[5] for row in rows)
    wr = wins / len(rows) * 100
    await update.message.reply_text(
        "📈 ПОСЛЕДНИЕ 10 МАТЧЕЙ ПЕТЕКА\n\n"
        f"🏆 Победы: {wins}\n💀 Поражения: {losses}\n"
        f"📊 Winrate: {wr:.1f}%\n"
        f"K/D/A суммарно: {kills}/{deaths}/{assists}\n\n"
        "ПЕТЕК, СТАТИСТИКА НЕ ВРЁТ. ОБЫЧНО."
    )


async def cmd_last(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = fetch_recent_matches(1)
    if not rows:
        await update.message.reply_text("Пока нет сохранённых матчей. Подожди первую синхронизацию.")
        return
    match_id, start_time, outcome, kills, deaths, assists, hero_id, duration = rows[0]
    result = "ПОБЕДА 🏆" if outcome == 1 else "ПОРАЖЕНИЕ 💀"
    local_time = datetime.fromtimestamp(start_time, LOCAL_TZ).strftime("%d.%m.%Y %H:%M")
    await update.message.reply_text(
        f"Последний матч Петека: {result}\n"
        f"K/D/A: {kills}/{deaths}/{assists}\n"
        f"Длительность: {duration_text(duration)}\n"
        f"Начало: {local_time}\nMatch ID: {match_id}"
    )


async def cmd_health(update: Update, context: ContextTypes.DEFAULT_TYPE):
    initialized = get_setting("initialized") == "1"
    chat_id = get_setting("group_chat_id")
    rows = fetch_recent_matches(1)
    last_match = "нет данных"
    if rows:
        last_match = datetime.fromtimestamp(rows[0][1], LOCAL_TZ).strftime("%d.%m.%Y %H:%M")
    await update.message.reply_text(
        "🩺 СОСТОЯНИЕ PETEK TRACKER\n\n"
        f"Первичная синхронизация: {'готова' if initialized else 'ещё не выполнена'}\n"
        f"Группа подключена: {'да' if chat_id else 'нет'}\n"
        f"Последний сохранённый матч: {last_match}\n"
        f"Интервал проверки: {POLL_SECONDS // 60} мин.\n"
        f"Часовой пояс: {TIMEZONE_NAME}"
    )


async def daily_report_loop(app: Application):
    # One report per previous local calendar day; retry if the group is not configured yet.
    while True:
        try:
            now = datetime.now(LOCAL_TZ)
            if now.hour > 0 or (now.hour == 0 and now.minute >= 10):
                report_day = now.date() - timedelta(days=1)
                key = report_day.isoformat()
                if get_setting("last_daily_report_date") != key:
                    chat_id = get_setting("group_chat_id")
                    if chat_id:
                        wins, losses, total, wr = day_summary(report_day)
                        await app.bot.send_message(
                            chat_id=int(chat_id),
                            text="🌙 ИТОГИ ПЕТЕКА ЗА ДЕНЬ\n\n" + format_wr(report_day, wins, losses, total, wr),
                        )
                        set_setting("last_daily_report_date", key)
                        log.info("Отправлен дневной отчёт за %s", key)
        except Exception:
            log.exception("Ошибка отправки дневного отчёта")
        await asyncio.sleep(30)


async def post_init(app: Application):
    init_db()
    app.bot_data["poll_task"] = asyncio.create_task(poll_loop(app))
    app.bot_data["daily_task"] = asyncio.create_task(daily_report_loop(app))


async def post_shutdown(app: Application):
    for name in ("poll_task", "daily_task"):
        task = app.bot_data.get(name)
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


def main():
    if not BOT_TOKEN:
        raise SystemExit("Не задан BOT_TOKEN. Добавь токен в Railway Variables.")
    if not ACCOUNT_ID.isdigit():
        raise SystemExit("DEADLOCK_ACCOUNT_ID должен содержать числовой Steam Account ID / SteamID3.")
    init_db()
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("chatid", cmd_chatid))
    app.add_handler(CommandHandler("setgroup", cmd_setgroup))
    app.add_handler(CommandHandler("wr", cmd_wr))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("last", cmd_last))
    app.add_handler(CommandHandler("health", cmd_health))
    log.info("Petek Tracker запускается; poll=%s сек.; timezone=%s", POLL_SECONDS, TIMEZONE_NAME)
    app.run_polling(drop_pending_updates=False)


if __name__ == "__main__":
    main()
