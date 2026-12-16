"""Тесты 6.21: отчёты 17:00/21:00/23:59, идемпотентность, восстановление матчей, миграция.

Это офлайн-тесты: Telegram, Deadlock API, Groq, Discord, Steam и Railway не вызываются.
"""
import asyncio
import importlib.util
import json
import shutil
import sqlite3
import sys
import tempfile
import types
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]

tg = types.ModuleType("telegram")


class _Dummy:
    pass


class _InlineButton:
    def __init__(self, text, callback_data=None, url=None):
        self.text, self.callback_data, self.url = text, callback_data, url


class _InlineMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = inline_keyboard


tg.Update = _Dummy
tg.InlineKeyboardButton = _InlineButton
tg.InlineKeyboardMarkup = _InlineMarkup
tg.BotCommand = _Dummy
tg.InputMediaPhoto = _Dummy
err = types.ModuleType("telegram.error")


class BadRequest(Exception):
    pass


err.BadRequest = BadRequest
ext = types.ModuleType("telegram.ext")
ext.Application = _Dummy
ext.ApplicationHandlerStop = type("ApplicationHandlerStop", (Exception,), {})
ext.CallbackQueryHandler = _Dummy
ext.CommandHandler = _Dummy
ext.ContextTypes = SimpleNamespace(DEFAULT_TYPE=object)
ext.MessageHandler = _Dummy
ext.filters = SimpleNamespace(
    Sticker=SimpleNamespace(ALL=object()), PHOTO=object(), Document=SimpleNamespace(IMAGE=object()),
    StatusUpdate=SimpleNamespace(NEW_CHAT_MEMBERS=object()), TEXT=object(), COMMAND=object(),
)
sys.modules.update({"telegram": tg, "telegram.error": err, "telegram.ext": ext})

spec = importlib.util.spec_from_file_location("petek_bot_621", ROOT / "bot.py")
bot = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = bot
spec.loader.exec_module(bot)


class RecordingBot:
    def __init__(self):
        self.sent = []
        self.fail_next = 0

    async def send_message(self, chat_id=None, text=None, **kwargs):
        if self.fail_next > 0:
            self.fail_next -= 1
            raise RuntimeError("synthetic Telegram outage")
        self.sent.append({"chat_id": chat_id, "text": text, "kwargs": kwargs})
        return SimpleNamespace(message_id=len(self.sent))


class EmptyMetadataClient:
    async def get(self, url, **kwargs):
        return SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: [])


TMP_ROOT = tempfile.mkdtemp(prefix="petek621-")
_db_counter = {"n": 0}


def fresh_db():
    _db_counter["n"] += 1
    path = Path(TMP_ROOT) / f"db{_db_counter['n']}.sqlite3"
    bot.DB_PATH = str(path)
    bot.init_db()
    bot.set_setting("group_chat_id", "-100500")
    return path


def add_match(match_id, start_ts, outcome, kills, deaths, assists, net_worth=None,
              advanced=None, duration=1800, notified=0, last_hits=None, denies=None):
    with bot.connect_db() as conn:
        conn.execute(
            "INSERT INTO matches(match_id,start_time,outcome,kills,deaths,assists,hero_id,duration,"
            "notified,net_worth,last_hits,denies,hero_level,advanced_stats_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (int(match_id), int(start_ts), int(outcome), int(kills), int(deaths), int(assists), 0,
             int(duration), int(notified), int(net_worth or 0), int(last_hits or 0), int(denies or 0), 0,
             json.dumps(advanced, ensure_ascii=False) if advanced else None),
        )
        conn.commit()


def msk(*args):
    return int(datetime(*args, tzinfo=bot.REPORT_TZ).timestamp())


def delivery_row(report_key):
    with bot.connect_db() as conn:
        return conn.execute(
            "SELECT status,attempts,next_attempt_at,payload FROM report_deliveries WHERE report_key=?",
            (report_key,),
        ).fetchone()


def delivery_count():
    with bot.connect_db() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM report_deliveries").fetchone()[0])


# --- 1. Расписание и зона ------------------------------------------------------
assert [slot["kind"] for slot in bot.REPORT_SLOTS] == ["mid_1", "mid_2", "final"]
assert [slot["time_label"] for slot in bot.REPORT_SLOTS] == ["17:00", "21:00", "23:59"]
assert bot.REPORT_TZ.key == "Europe/Moscow"
assert bot.REPORT_TIMEZONE_NAME == "Europe/Moscow"
custom = bot.parse_report_slots("мусор,25:00,07:30,10:00")
assert [slot["time_label"] for slot in custom] == ["07:30", "10:00"]
assert custom[-1]["kind"] == "final" and custom[0]["kind"] == "mid_1"
assert bot.parse_report_slots("")[0]["time_label"] == "17:00"

# --- 2. Факты за день считаются в Europe/Moscow, а не в зоне сервера ----------
fresh_db()
DAY = date(2026, 5, 1)
add_match(5001, msk(2026, 5, 1, 0, 30), 1, 10, 2, 5, net_worth=20000,
          advanced={"player_damage": 30000}, last_hits=100, denies=3)
add_match(5002, msk(2026, 5, 1, 23, 0), 2, 4, 6, 3, net_worth=15000)
add_match(5003, msk(2026, 4, 30, 23, 30), 2, 1, 1, 1, net_worth=9000)

facts = bot.day_report_facts(DAY)
assert facts["total"] == 2 and facts["wins"] == 1 and facts["losses"] == 1, facts
assert abs(facts["winrate"] - 50.0) < 1e-9
assert facts["match_ids"] == [5001, 5002]
assert abs(facts["avg_k"] - 7.0) < 1e-9 and abs(facts["avg_d"] - 4.0) < 1e-9
assert facts["souls_count"] == 2 and abs(facts["souls_avg"] - 17500) < 1e-9
assert facts["damage_count"] == 1 and abs(facts["damage_avg"] - 30000) < 1e-9
assert facts["best_match"] and facts["worst_match"]
assert facts["best_win_streak"] == 1 and facts["best_loss_streak"] == 1

saved_local_tz = bot.LOCAL_TZ
bot.LOCAL_TZ = timezone.utc  # сервер «в UTC» не должен влиять на границы дня
try:
    assert bot.day_report_facts(DAY)["total"] == 2
    assert bot.day_report_facts(date(2026, 4, 30))["total"] == 1
finally:
    bot.LOCAL_TZ = saved_local_tz

# Нет данных по показателю — None, а не ноль.
assert bot.day_report_facts(date(2026, 6, 1))["souls_avg"] is None

# --- 3. Пустая история: информативный отчёт отправляется --------------------
fresh_db()
empty_day = date(2026, 7, 1)
empty_facts = bot.day_report_facts(empty_day)
assert empty_facts["total"] == 0
empty_report = bot.format_day_report(empty_facts, "final", "23:59")
assert empty_report and "В сохранённой истории пока нет подтверждённых результатов" in empty_report
assert "синхронизация API могла задержаться" in empty_report
assert bot.enqueue_report_delivery("daily:final:2026-07-01", "daily_final", "2026-07-01", "23:59",
                                   empty_report, empty_facts) is True
assert delivery_row("daily:final:2026-07-01")[0] == "pending"
silent_bot = RecordingBot()
assert asyncio.run(bot.process_report_deliveries(SimpleNamespace(bot=silent_bot))) == 1
assert len(silent_bot.sent) == 1 and "синхронизация API могла задержаться" in silent_bot.sent[0]["text"]

# --- 4. Три отчёта за день, без повторов после «перезапуска» -------------------
fresh_db()
DAY2 = date(2026, 5, 2)
add_match(6001, msk(2026, 5, 2, 15, 0), 1, 9, 3, 7, net_worth=21000, advanced={"player_damage": 31000})
add_match(6002, msk(2026, 5, 2, 16, 30), 2, 5, 8, 4, net_worth=17000)
add_match(6003, msk(2026, 5, 2, 22, 0), 1, 12, 4, 9, net_worth=26000, advanced={"player_damage": 41000})

saved_catchup = bot.REPORT_SLOT_CATCHUP_MINUTES
bot.REPORT_SLOT_CATCHUP_MINUTES = 600
try:
    now_dt = datetime(2026, 5, 2, 23, 59, 30, tzinfo=bot.REPORT_TZ)
    created = asyncio.run(bot.plan_due_reports(now_dt))
    assert sorted(created) == ["daily:final:2026-05-02", "daily:mid_1:2026-05-02", "daily:mid_2:2026-05-02"], created
    assert delivery_count() == 3
    # Повторный запуск планировщика не создаёт дубликаты (ключ периода уникален).
    assert asyncio.run(bot.plan_due_reports(now_dt)) == []
    assert delivery_count() == 3

    reports_bot = RecordingBot()
    app = SimpleNamespace(bot=reports_bot)
    assert asyncio.run(bot.process_report_deliveries(app)) == 3
    assert len(reports_bot.sent) == 3
    mid1_text, mid2_text, final_text = [item["text"] for item in reports_bot.sent]
    assert "ПРОМЕЖУТОЧНАЯ СТАТИСТИКА" in mid1_text and "17:00" in mid1_text
    assert "ОБНОВЛЁННАЯ СТАТИСТИКА" in mid2_text and "Новых матчей после предыдущего отчёта нет." in mid2_text
    assert "ИТОГИ ДНЯ" in final_text and "Лучший матч" in final_text and "К предыдущему дню" in final_text
    assert all("Europe/Moscow" in item["text"] for item in reports_bot.sent)
    # Отправленные отчёты не уходят второй раз.
    assert asyncio.run(bot.process_report_deliveries(app)) == 0
    assert asyncio.run(bot.plan_due_reports(now_dt)) == []
    assert len(reports_bot.sent) == 3
    # Все три отчёта сохранены как отправленные.
    for key in ("daily:mid_1:2026-05-02", "daily:mid_2:2026-05-02", "daily:final:2026-05-02"):
        assert delivery_row(key)[0] == "sent", key
finally:
    bot.REPORT_SLOT_CATCHUP_MINUTES = saved_catchup

# --- 5. Недоступность Telegram: отчёт ждёт и уходит один раз ------------------
fresh_db()
DAY3 = date(2026, 5, 3)
add_match(7001, msk(2026, 5, 3, 20, 0), 1, 6, 5, 8, net_worth=19000)
saved_catchup = bot.REPORT_SLOT_CATCHUP_MINUTES
bot.REPORT_SLOT_CATCHUP_MINUTES = 0
try:
    now_dt = datetime(2026, 5, 3, 23, 59, 30, tzinfo=bot.REPORT_TZ)
    created = asyncio.run(bot.plan_due_reports(now_dt))
    assert created == ["daily:final:2026-05-03"], created
    flaky_bot = RecordingBot()
    flaky_bot.fail_next = 1
    app = SimpleNamespace(bot=flaky_bot)
    assert asyncio.run(bot.process_report_deliveries(app)) == 0
    status, attempts, next_attempt_at, _payload = delivery_row("daily:final:2026-05-03")
    assert status == "pending" and attempts == 1 and next_attempt_at > 0
    assert flaky_bot.sent == []
    # Повтор после паузы (тот же процесс ИЛИ новый после перезапуска Railway).
    assert asyncio.run(bot.process_report_deliveries(app, now_ts=next_attempt_at)) == 1
    assert delivery_row("daily:final:2026-05-03")[0] == "sent"
    assert sum(1 for item in flaky_bot.sent if "ИТОГИ ДНЯ" in item["text"]) == 1
    assert asyncio.run(bot.process_report_deliveries(app, now_ts=next_attempt_at + 10_000)) == 0
    assert len(flaky_bot.sent) == 1
finally:
    bot.REPORT_SLOT_CATCHUP_MINUTES = saved_catchup

# --- 6. Прерванная отправка помечается uncertain и не дублируется -------------
fresh_db()
with bot.connect_db() as conn:
    conn.execute(
        "INSERT INTO report_deliveries(report_key,report_type,period_key,slot_label,status,payload,"
        "created_at,updated_at,next_attempt_at) VALUES(?,?,?,?,?,?,?,?,?)",
        ("daily:final:2026-08-01", "daily_final", "2026-08-01", "23:59", "sending",
         json.dumps({"facts": {}, "text": "тестовый отчёт"}), bot._utc_now(),
         bot._utc_now() - 7200, 0),
    )
    conn.commit()
bot.mark_stale_sending_deliveries()
assert delivery_row("daily:final:2026-08-01")[0] == "uncertain"
uncertain_bot = RecordingBot()
assert asyncio.run(bot.process_report_deliveries(SimpleNamespace(bot=uncertain_bot), now_ts=bot._utc_now() + 86400)) == 0
assert uncertain_bot.sent == []

# --- 7. Поздний матч: одно дополнение к итогам, без переотправки --------------
fresh_db()
DAY4 = date(2026, 5, 4)
add_match(8001, msk(2026, 5, 4, 18, 0), 1, 7, 4, 6, net_worth=20000)
saved_catchup = bot.REPORT_SLOT_CATCHUP_MINUTES
bot.REPORT_SLOT_CATCHUP_MINUTES = 0
try:
    now_dt = datetime(2026, 5, 4, 23, 59, 30, tzinfo=bot.REPORT_TZ)
    asyncio.run(bot.plan_due_reports(now_dt))
    late_bot = RecordingBot()
    app = SimpleNamespace(bot=late_bot)
    assert asyncio.run(bot.process_report_deliveries(app)) == 1
    add_match(8002, msk(2026, 5, 4, 23, 40), 2, 3, 7, 2, net_worth=12000)
    next_morning = datetime(2026, 5, 5, 10, 0, tzinfo=bot.REPORT_TZ)
    supplements = asyncio.run(bot.plan_final_supplements(next_morning))
    assert supplements == ["daily:supplement:2026-05-04:2"], supplements
    assert asyncio.run(bot.process_report_deliveries(app)) == 1
    supplement_text = late_bot.sent[-1]["text"]
    assert "Дополнение к итогам 04.05.2026" in supplement_text
    assert "не переотправляется" in supplement_text
    assert asyncio.run(bot.plan_final_supplements(next_morning)) == []
    assert len(late_bot.sent) == 2
finally:
    bot.REPORT_SLOT_CATCHUP_MINUTES = saved_catchup

# --- 8. Пропущенные матчи: старые не спамят карточками, но не теряются --------
fresh_db()
now_ts = bot._utc_now()
old_match = {"match_id": 9001, "start_time": now_ts - 72 * 3600, "player_match_outcome": 1,
             "player_kills": 5, "player_deaths": 5, "player_assists": 5, "match_duration_s": 1800}
new_match = {"match_id": 9002, "start_time": now_ts - 60, "player_match_outcome": 2,
             "player_kills": 2, "player_deaths": 3, "player_assists": 4, "match_duration_s": 1800}
fresh, backfilled = bot.store_history_matches([old_match, new_match])
assert [item["match_id"] for item in fresh] == [9002], fresh
assert backfilled == [9001], backfilled
with bot.connect_db() as conn:
    old_notified = conn.execute("SELECT notified,first_seen_at FROM matches WHERE match_id=9001").fetchone()
assert old_notified[0] == 1 and old_notified[1] > 0
assert [row[0] for row in bot.pending_notifications()] == [9002]
notice_bot = RecordingBot()
assert asyncio.run(bot.send_backfill_notice(notice_bot, "-100500", [9001])) is True
assert "Восстановление истории" in notice_bot.sent[0]["text"]
assert asyncio.run(bot.send_backfill_notice(notice_bot, "-100500", [9001])) is False
assert len(notice_bot.sent) == 1

# --- 9. Кандидаты из Ingest: регистрация и сверка с историей -------------------
fresh_db()
assert bot.register_match_candidate(71001, "recent_index") is True
assert bot.register_match_candidate(71001, "recent_index") is True  # дубликат не плодит строки
with bot.connect_db() as conn:
    assert int(conn.execute("SELECT COUNT(*) FROM match_candidates").fetchone()[0]) == 1
stats = bot.candidate_recovery_stats()
assert stats["pending"] == 1 and stats["oldest_id"] == 71001
add_match(71001, bot._utc_now() - 600, 1, 1, 1, 1)
bot.resolve_match_candidates([71001])
assert bot.candidate_recovery_stats()["pending"] == 0
bot.register_match_candidate(71002, "recent_index")
with bot.connect_db() as conn:
    conn.execute("UPDATE match_candidates SET first_seen_at=? WHERE match_id=?",
                 (bot._utc_now() - (bot.CANDIDATE_MAX_AGE_HOURS + 1) * 3600, 71002))
    conn.commit()
stale_stats = bot.candidate_recovery_stats()
assert stale_stats["pending"] == 1 and stale_stats["stale"] == 1

# --- 10. Миграция базы 6.20: данные и старые поля сохраняются -----------------
legacy_path = Path(TMP_ROOT) / "legacy_620.sqlite3"
with sqlite3.connect(legacy_path) as conn:
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("""
        CREATE TABLE matches (
            match_id INTEGER PRIMARY KEY, start_time INTEGER, outcome INTEGER, kills INTEGER,
            deaths INTEGER, assists INTEGER, hero_id INTEGER, duration INTEGER,
            notified INTEGER DEFAULT 0, net_worth INTEGER, last_hits INTEGER, denies INTEGER,
            hero_level INTEGER, game_mode TEXT, match_mode TEXT, match_result TEXT,
            objectives_mask_team0 INTEGER, objectives_mask_team1 INTEGER,
            advanced_stats_json TEXT, metadata_checked_at INTEGER
        )
    """)
    conn.execute("CREATE TABLE ai_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, role TEXT, content TEXT, created_at INTEGER)")
    conn.execute("CREATE TABLE activity_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, started_at INTEGER)")
    conn.execute("CREATE TABLE sticker_bank (file_unique_id TEXT PRIMARY KEY, file_id TEXT, emoji TEXT, added_at INTEGER)")
    conn.execute("INSERT INTO matches(match_id,start_time,outcome,kills,deaths,assists,duration,notified) VALUES(777001,1700000000,1,8,4,9,1800,1)")
    conn.execute("INSERT INTO settings(key,value) VALUES('group_chat_id','-100777')")
    conn.commit()

bot.DB_PATH = str(legacy_path)
bot.init_db()
with bot.connect_db() as conn:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(matches)").fetchall()}
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    legacy_row = conn.execute("SELECT kills,deaths,assists,notified FROM matches WHERE match_id=777001").fetchone()
    schema_version = conn.execute("SELECT value FROM settings WHERE key='schema_version'").fetchone()[0]
    chat_kept = conn.execute("SELECT value FROM settings WHERE key='group_chat_id'").fetchone()[0]
assert {"first_seen_at", "notify_attempts", "notify_last_error"} <= columns
assert {"report_deliveries", "match_candidates", "milestone_log", "notice_log", "source_health", "game_knowledge", "ai_knowledge"} <= tables
assert legacy_row == (8, 4, 9, 1), legacy_row
assert schema_version == "6"
assert chat_kept == "-100777"
backups = list(Path(TMP_ROOT).glob(f"legacy_620.sqlite3.bak-{bot.BOT_VERSION}-*"))
assert backups, "перед миграцией должна создаваться резервная копия"
# Повторная инициализация на уже обновлённой базе новых копий не создаёт.
bot.init_db()
assert len(list(Path(TMP_ROOT).glob(f"legacy_620.sqlite3.bak-{bot.BOT_VERSION}-*"))) == len(backups)

# --- 11. Серии и личные рекорды: один раз на событие --------------------------
fresh_db()
base_ts = msk(2026, 9, 1, 12, 0)
for index in range(1, 4):
    add_match(88000 + index, base_ts + index * 3600, 1, 5, 5, 5)
streak_items = bot.evaluate_match_milestones(88003)
assert any("Серия из 3 побед" in text for _key, text in streak_items), streak_items
bot.mark_milestones([key for key, _text in streak_items])
assert not any("Серия из 3 побед" in text for _key, text in bot.evaluate_match_milestones(88003))

fresh_db()
records_ts = msk(2026, 9, 2, 12, 0)
for index in range(5):
    add_match(88100 + index, records_ts + index * 3600, 1 if index % 2 == 0 else 2, 5 + index, 4, 3)
add_match(88199, records_ts + 10 * 3600, 2, 20, 4, 3)
record_items = bot.evaluate_match_milestones(88199)
record_texts = [text for _key, text in record_items]
assert any("предыдущий максимум" in text and "20" in text for text in record_texts), record_texts
assert bot.evaluate_match_milestones(88100) == []

# --- 12. Комментарий ИИ не принимает числа, которых нет в фактах --------------
assert bot.comment_numbers_supported("Побед 1, матчей 2.", {"wins": 1, "total": 2}) is True
assert bot.comment_numbers_supported("Ты сделал 77 убийств.", {"wins": 1, "total": 2}) is False
assert bot.comment_numbers_supported("", {"wins": 1}) is False
fallback_comment = bot.deterministic_report_comment(facts, "final")
assert fallback_comment and "данных по душам" not in fallback_comment  # души в facts есть

# --- 13. Разбор матча: только сохранённые числа --------------------------------
fresh_db()
add_match(99001, msk(2026, 10, 1, 15, 0), 1, 9, 3, 6, net_worth=None)
detail_plain = bot.build_match_detail_text(99001)
assert "Разбор матча 99001" in detail_plain
assert "Расширенной статистики" in detail_plain
assert "Для сравнения нужен" in detail_plain
assert "не найден" in bot.build_match_detail_text(123456789)
add_match(99002, msk(2026, 10, 1, 16, 0), 2, 3, 9, 2, net_worth=14000)
detail_compare = bot.build_match_detail_text(99001)
assert "Сравнение с последними 1 матчами" in detail_compare
assert "Разница:" in detail_compare
assert "Причины смертей" in detail_compare

rows_for_stability = [(1, 0, 1, 5, 4, 5, None, 0), (2, 0, 2, 3, 9, 2, None, 0),
                       (3, 0, 1, 7, 3, 8, None, 0), (4, 0, 2, 2, 10, 1, None, 0)]
stability = bot.stability_note(rows_for_stability)
assert "Стабильность" in stability and "разброс" in stability
assert "четырёх" in bot.stability_note(rows_for_stability[:2])

# --- 14. Карточка матча получает кнопку разбора, callback безопасен -----------
keyboard = bot.match_detail_keyboard({"match_id": 99001})
assert keyboard is not None
assert keyboard.inline_keyboard[0][0].callback_data == "match:review:99001"
assert bot.match_detail_keyboard({}) is None
assert bot.match_detail_keyboard({"match_id": "abc"}) is None

# --- 15. Повторная неудача уведомления записывает причину и не дублирует ------
fresh_db()
add_match(66001, bot._utc_now() - 300, 2, 2, 3, 4, notified=0)
retry_bot = RecordingBot()
retry_bot.fail_next = 1
assert asyncio.run(bot.flush_pending_notifications(retry_bot, EmptyMetadataClient(), "-100500")) == 0
with bot.connect_db() as conn:
    attempts, last_error = conn.execute(
        "SELECT notify_attempts,notify_last_error FROM matches WHERE match_id=66001"
    ).fetchone()
assert attempts == 1 and last_error
assert any(row[0] == 66001 for row in bot.pending_notifications())
assert asyncio.run(bot.flush_pending_notifications(retry_bot, EmptyMetadataClient(), "-100500")) == 1
card_messages = [item for item in retry_bot.sent if "K/D/A" in (item["text"] or "")]
assert len(card_messages) == 1
assert "match:review:66001" in json.dumps([str(item["kwargs"].get("reply_markup")) for item in card_messages]) or \
    getattr(card_messages[0]["kwargs"].get("reply_markup"), "inline_keyboard", None)
assert asyncio.run(bot.flush_pending_notifications(retry_bot, EmptyMetadataClient(), "-100500")) == 0

# --- 16. Статусы источников раздельные ----------------------------------------
fresh_db()
sources = {item["key"]: item for item in bot.source_status_snapshot()}
assert {"telegram", "discord", "steam", "deadlock_api", "ingest"} <= set(sources)
assert sources["deadlock_api"]["state"] in {"неизвестно", "работает", "устарело", "ошибка"}
assert sources["discord"]["state"] == "отключён"  # токен не задан в тестах
bot.record_source_result("deadlock_api", True)
assert {item["key"]: item for item in bot.source_status_snapshot()}["deadlock_api"]["state"] == "работает"
bot.record_source_result("deadlock_api", False, "HTTP 503")
assert {item["key"]: item for item in bot.source_status_snapshot()}["deadlock_api"]["state"] == "ошибка"
lines = bot.format_source_status_lines()
assert len(lines) == 5 and any("Deadlock API" in line for line in lines)

# --- 17. Прежние отчёты не дублируют новые ------------------------------------
assert bot.REPORTS_ENABLED is True
assert asyncio.run(bot.daily_digest_loop(SimpleNamespace(bot=RecordingBot()))) is None
assert asyncio.run(bot.daily_report_loop(SimpleNamespace(bot=RecordingBot()))) is None

# --- 18. Совместимость: ключевые прежние функции на месте ---------------------
for name in ("cleanup_new_member_notice", "ai_group_reply", "ai_image_reply", "cmd_panel", "cmd_health",
             "insert_match", "pending_notifications", "flush_pending_notifications", "cmd_reports"):
    assert hasattr(bot, name), name
assert "music" not in bot.PANEL_IMAGES
assert bot.cmd_reports is not None

# --- 19. Пустой итог + поздние матчи: поздние итоги и дополнения без повторов --
fresh_db()
DAY5 = date(2026, 5, 5)
saved_catchup = bot.REPORT_SLOT_CATCHUP_MINUTES
bot.REPORT_SLOT_CATCHUP_MINUTES = 0
try:
    late_plan_time = datetime(2026, 5, 5, 23, 59, 30, tzinfo=bot.REPORT_TZ)
    asyncio.run(bot.plan_due_reports(late_plan_time))
    assert delivery_row("daily:final:2026-05-05")[0] == "pending"
    empty_bot = RecordingBot()
    empty_app = SimpleNamespace(bot=empty_bot)
    assert asyncio.run(bot.process_report_deliveries(empty_app)) == 1
    assert len(empty_bot.sent) == 1 and "синхронизация API могла задержаться" in empty_bot.sent[0]["text"]
    # После пустого отчёта поздний матч оформляется отдельным дополнением.
    add_match(8101, msk(2026, 5, 5, 23, 50), 1, 8, 3, 5, net_worth=22000)
    next_morning = datetime(2026, 5, 6, 10, 0, tzinfo=bot.REPORT_TZ)
    late_created = asyncio.run(bot.plan_final_supplements(next_morning))
    assert len(late_created) == 1, late_created
    assert asyncio.run(bot.plan_final_supplements(next_morning)) == []
    assert asyncio.run(bot.process_report_deliveries(empty_app)) == 1
    late_text = empty_bot.sent[-1]["text"]
    assert "Дополнение к итогам" in late_text and "новые матчи" in late_text
    assert delivery_row("daily:supplement:2026-05-05:1")[0] == "sent"
    # Дополнение перечисляет только матчи, которых не было в последней сводке.
    add_match(8102, msk(2026, 5, 5, 23, 55), 2, 2, 6, 1, net_worth=9000)
    assert asyncio.run(bot.plan_final_supplements(next_morning)) == ["daily:supplement:2026-05-05:2"]
    assert asyncio.run(bot.process_report_deliveries(empty_app)) == 1
    first_supplement = empty_bot.sent[-1]["text"]
    assert "новые матчи: <b>1</b>" in first_supplement, first_supplement
    add_match(8103, msk(2026, 5, 5, 23, 58), 1, 1, 1, 1, net_worth=7000)
    assert asyncio.run(bot.plan_final_supplements(next_morning)) == ["daily:supplement:2026-05-05:3"]
    assert asyncio.run(bot.process_report_deliveries(empty_app)) == 1
    second_supplement = empty_bot.sent[-1]["text"]
    assert "новые матчи: <b>1</b>" in second_supplement, second_supplement
    # Итоговый отчёт за день так и не переотправляется.
    assert delivery_row("daily:final:2026-05-05")[0] == "sent"
    assert asyncio.run(bot.plan_final_supplements(next_morning)) == []
finally:
    bot.REPORT_SLOT_CATCHUP_MINUTES = saved_catchup

# --- 20. Постоянная ошибка Telegram снимает отчёт с повторов --------------------
fresh_db()


class PermanentFailBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id=None, text=None, **kwargs):
        raise RuntimeError("Bad Request: message is too long")


bot.enqueue_report_delivery("daily:final:2026-09-01", "daily_final", "2026-09-01", "23:59",
                            "слишком длинный тестовый отчёт", {"total": 1})
permanent_bot = PermanentFailBot()
assert asyncio.run(bot.process_report_deliveries(SimpleNamespace(bot=permanent_bot))) == 0
status, attempts, _next_at, _payload = delivery_row("daily:final:2026-09-01")
assert status == "failed", status
assert permanent_bot.sent == []
assert asyncio.run(bot.process_report_deliveries(
    SimpleNamespace(bot=permanent_bot), now_ts=bot._utc_now() + 10_000_000)) == 0
assert delivery_row("daily:final:2026-09-01")[0] == "failed"
assert any("не отправлен" in line for line in bot.report_history_lines(5))
assert bot.report_error_is_permanent(RuntimeError("Bad Request: can't parse entities")) is True
assert bot.report_error_is_permanent(RuntimeError("synthetic Telegram outage")) is False

# --- 21. Ближайший отчёт показывается в зоне отчётов ---------------------------
afternoon = datetime(2026, 5, 2, 18, 0, tzinfo=bot.REPORT_TZ)
assert bot.next_report_moment(afternoon)[1]["time_label"] == "21:00"
assert "21:00" in bot.next_report_line(afternoon) and "сегодня" in bot.next_report_line(afternoon)
midnight = datetime(2026, 5, 2, 23, 59, 30, tzinfo=bot.REPORT_TZ)
assert bot.next_report_moment(midnight)[1]["time_label"] == "17:00"
assert "завтра" in bot.next_report_line(midnight)

# --- 22. Медленный ИИ не держит планировщик: локальный текст по таймауту --------
async def _slow_ai(facts, kind):
    await asyncio.sleep(0.05)
    return "слишком поздний ответ"


saved_ai = bot.ai_report_comment
saved_timeout = bot.REPORT_AI_TIMEOUT_SECONDS
sample_facts = {"total": 2, "winrate": 50.0, "current_streak_length": 1,
                "current_streak_outcome": 1, "souls_avg": None, "damage_avg": None}
try:
    bot.ai_report_comment = _slow_ai
    bot.REPORT_AI_TIMEOUT_SECONDS = 0.01
    timed_text = asyncio.run(bot.safe_ai_report_comment(sample_facts, "final"))
    assert timed_text == bot.deterministic_report_comment(sample_facts, "final"), timed_text
finally:
    bot.ai_report_comment = saved_ai
    bot.REPORT_AI_TIMEOUT_SECONDS = saved_timeout

# --- 23. Границы дня: ровно полночь относится к новому дню ---------------------
fresh_db()
add_match(8201, msk(2026, 6, 1, 23, 59, 59), 1, 4, 2, 3)
add_match(8202, msk(2026, 6, 2, 0, 0, 0), 2, 1, 5, 0)
day_one = bot.day_report_facts(date(2026, 6, 1))
day_two = bot.day_report_facts(date(2026, 6, 2))
assert day_one["match_ids"] == [8201], day_one["match_ids"]
assert day_two["match_ids"] == [8202], day_two["match_ids"]

shutil.rmtree(TMP_ROOT, ignore_errors=True)
print("OK: 6.21 отчёты по Europe/Moscow, идемпотентность, retry, uncertain, supplement, "
      "восстановление матчей, миграция 6.20, серии/рекорды, защита ИИ-комментария, разбор матча, статусы источников")


# --- 6.24 Premium: hero metadata cache and honest empty reports ----------------
fresh_db()
assert bot.hero_name(987654) == "неизвестный герой (ID 987654)"
class HeroResponse:
    def raise_for_status(self): pass
    def json(self):
        return [{"id": 4, "name": "Infernus"}, {"id": 7, "name": "Seven"}]
class HeroClient:
    async def get(self, url):
        assert url.endswith("/v1/assets/heroes")
        return HeroResponse()
assert asyncio.run(bot.refresh_hero_cache(HeroClient(), force=True)) == 2
assert bot.hero_name(4) == "Infernus"
assert bot.hero_name(7) == "Seven"
assert bot.hero_name(987654) == "неизвестный герой (ID 987654)"
assert bot.format_day_report(bot.day_report_facts(date(2026, 12, 1)), "final", "23:59")

# --- 6.24 Premium+: versioned game knowledge, safe AI tools and 10-match paging ---
# Knowledge records are stored as source payloads, and a failed category must not
# erase its last successful cache.
fresh_db()
records = bot._knowledge_records("items", [{"id": 101, "name": "Basic Magazine", "description": "sample"}])
assert records and records[0][0:3] == ("items", "101", "Basic Magazine")
class KnowledgeResponse:
    def __init__(self, payload=None, error=False): self.payload, self.error = payload, error
    def raise_for_status(self):
        if self.error: raise RuntimeError("synthetic API outage")
    def json(self): return self.payload
class KnowledgeClient:
    async def get(self, url):
        if url.endswith("/assets/items"):
            return KnowledgeResponse([{"id": 101, "name": "Basic Magazine", "description": "cached"}])
        if url.endswith("/assets/modifiers"):
            return KnowledgeResponse(error=True)
        return KnowledgeResponse([{"id": 1, "name": url.rsplit("/", 1)[-1]}])
knowledge_result = asyncio.run(bot.refresh_game_knowledge(KnowledgeClient(), force=True))
assert knowledge_result["updated"] > 0 and any(x["category"] == "modifiers" for x in knowledge_result["failed"])
found_knowledge = bot.search_game_knowledge("Basic Magazine")
assert found_knowledge and found_knowledge[0]["data"]["description"] == "cached"

# Read-only AI tools must return database-backed values, never fabricated metrics.
add_match(99001, msk(2026, 12, 15, 12, 0), 1, 7, 3, 11, net_worth=24000,
          advanced={"player_damage": 31000, "player_healing": 1200}, duration=2100)
with bot.connect_db() as conn:
    conn.execute("INSERT OR REPLACE INTO hero_cache(hero_id,name,raw_json,updated_at) VALUES(?,?,?,?)",
                 (4, "Infernus", "{}", bot._utc_now()))
    conn.execute("UPDATE matches SET hero_id=4,start_time=? WHERE match_id=99001", (msk(2026, 12, 15, 14, 0),))
    conn.commit()
recent_tool = bot.execute_tracker_tool("tracker_get_recent_matches", {"limit": 5})
assert recent_tool[0]["match_id"] == 99001 and recent_tool[0]["hero"] == "Infernus"
assert recent_tool[0]["advanced_stats"]["player_damage"] == 31000
compare_tool = bot.execute_tracker_tool("tracker_compare_matches", {"limit": 5})
assert compare_tool["total"] >= 1 and compare_tool["matches"][0]["hero"] == "Infernus"
assert bot.execute_tracker_tool("tracker_search_game_knowledge", {"query": "Basic Magazine"})

# 10-item pagination and result/hero filters.
for idx in range(2, 14):
    add_match(99000 + idx, msk(2026, 12, 15, 13, idx), 1 if idx % 2 else 2, idx, 2, 4, duration=1500)
rows0, total0, page0, max_page0 = bot.panel_match_rows(0, "all", "all", "all")
rows1, total1, page1, max_page1 = bot.panel_match_rows(1, "all", "all", "all")
assert len(rows0) == 10 and len(rows1) >= 3 and total0 == total1 >= 13
assert page0 == 0 and page1 == 1 and max_page0 == max_page1 >= 1
win_rows, win_total, _, _ = bot.panel_match_rows(0, "all", "all", "win")
assert win_total < total0 and all(row[2] == 1 for row in win_rows)
hero_rows, hero_total, _, _ = bot.panel_match_rows(0, "all", "4", "all")
assert hero_total == 1 and hero_rows[0][6] == 4
page_text, _, _ = bot.panel_matches_view(0, "all", "all", "all")
assert "Нажми на игру" in page_text and "ID" not in page_text
markup = bot.panel_matches_keyboard(0, 1, "all", "all", "all")
all_buttons = [button for row in markup.inline_keyboard for button in row]
assert any(button.callback_data.startswith("panel:matches:1:") for button in all_buttons)
assert any(button.callback_data.startswith("panel:hero_search:") for button in all_buttons)
match_buttons = [button for button in all_buttons if button.callback_data.startswith("panel:review:")]
assert match_buttons and any("Infernus" in button.text for button in match_buttons)
assert any("Победа" in button.text or "Поражение" in button.text for button in match_buttons)
assert any("KDA " in button.text and "/" in button.text for button in match_buttons)  # K/D/A visible before opening details
assert all(len(button.text) <= 64 for button in match_buttons)
assert all("Открыть подробности матча" not in button.text for button in match_buttons)
assert len(markup.inline_keyboard) < 18  # no giant grid of all cached heroes
hero_suggestions = bot.player_hero_suggestions("Infernus", limit=8)
assert hero_suggestions and hero_suggestions[0]["name"] == "Infernus" and hero_suggestions[0]["played"] is True

# Tool-call loop: the model requests a whitelisted read tool, receives its result,
# then produces a user-facing final answer. No arbitrary Python/SQL is executable.
class _FakeGroqResponse:
    status_code = 200
    def __init__(self, payload): self._payload = payload
    def raise_for_status(self): pass
    def json(self): return self._payload
class _FakeGroqClient:
    def __init__(self, *args, **kwargs): self.calls = 0
    async def __aenter__(self): return self
    async def __aexit__(self, *args): pass
    async def post(self, url, headers=None, json=None):
        self.calls += 1
        if self.calls == 1:
            return _FakeGroqResponse({"choices":[{"message":{"content":"","tool_calls":[{"id":"call_1","type":"function","function":{"name":"tracker_get_recent_matches","arguments":'{"limit":1}'}}]}}]})
        assert any(m.get("role") == "tool" and "99001" in m.get("content", "") for m in json["messages"])
        return _FakeGroqResponse({"choices":[{"message":{"content":"Последний сохранённый матч найден."}}]})
old_async_client = bot.httpx.AsyncClient
old_groq_key = bot.GROQ_API_KEY
bot.GROQ_API_KEY = "synthetic-test-key"
bot.httpx.AsyncClient = _FakeGroqClient
try:
    final_tool_answer = asyncio.run(bot.groq_tracker_completion([{"role":"user","content":"покажи последний матч"}]))
    assert final_tool_answer == "Последний сохранённый матч найден."
finally:
    bot.httpx.AsyncClient = old_async_client
    bot.GROQ_API_KEY = old_groq_key

print("OK: 6.22 game-knowledge cache, API category fallback, read-only AI tools, match pagination and Groq tool-call roundtrip")

# --- Discord transition journal: actual state changes only; gateway loss is not offline ---
fresh_db()
add_match(99111, msk(2026, 12, 16, 10, 0), 1, 9, 2, 7)
with bot.connect_db() as conn:
    conn.execute("INSERT INTO hero_cache(hero_id,name,raw_json,updated_at) VALUES(4,'Infernus','{}',?)", (bot._utc_now(),))
    conn.execute("UPDATE matches SET hero_id=4 WHERE match_id=99111")
    conn.commit()
assert bot.store_presence_event("discord", "online", [{"name":"Deadlock","type":"playing"}]) is True
assert bot.store_presence_event("discord", "online", [{"name":"Deadlock","type":"playing"}]) is False
assert bot.store_presence_event("discord", "dnd", [{"name":"Deadlock","type":"playing"}]) is True
assert bot.store_presence_event("voice", "dnd", [{"name":"Deadlock","type":"playing"}], "General", True, True) is True
presence_history = bot.execute_tracker_tool("tracker_get_presence_history", {"limit":10})
assert len(presence_history["events"]) == 3
assert presence_history["last_confirmed_online_event"]["status"] == "dnd"
assert presence_history["events"][0]["camera"] is True
assert "Потеря Gateway не считается выходом" in presence_history["warning"]
hero_stats_tool = bot.execute_tracker_tool("tracker_get_hero_stats", {})
assert hero_stats_tool and hero_stats_tool[0]["hero"] == "Infernus"
notification_status = bot.execute_tracker_tool("tracker_get_notification_status", {})
assert "pending_match_notifications" in notification_status and "recent_reports" in notification_status

print("OK: Discord transition journal, no duplicate presence events, camera/screen share, hero analytics and notification diagnostics")

# --- Live Deadlock API analytics tools: player hero stats and meta builds are on-demand/cached ---
fresh_db()
add_match(99001, msk(2026, 12, 15, 14, 0), 1, 7, 3, 11, net_worth=24000,
          advanced={"player_damage": 31000, "player_healing": 1200}, duration=2100)
with bot.connect_db() as conn:
    conn.execute("INSERT INTO hero_cache(hero_id,name,raw_json,updated_at) VALUES(4,'Infernus','{}',?)", (bot._utc_now(),))
    conn.execute("INSERT INTO hero_cache(hero_id,name,raw_json,updated_at) VALUES(7,'Seven','{}',?)", (bot._utc_now(),))
    conn.execute("UPDATE matches SET hero_id=4 WHERE match_id=99001")
    conn.commit()
class _ApiResponse:
    def __init__(self, payload): self.payload=payload
    def raise_for_status(self): pass
    def json(self): return self.payload
class _DeadlockAnalyticsClient:
    calls=[]
    def __init__(self,*args,**kwargs): pass
    async def __aenter__(self): return self
    async def __aexit__(self,*args): pass
    async def get(self,url,params=None):
        self.calls.append((url,params))
        if url.endswith("/v1/players/hero-stats"):
            return _ApiResponse([{"hero_id":4,"matches_played":20,"wins":13,"kills":150,"deaths":80,"assists":210,"damage_per_min":900,"networth_per_min":650,"denies_per_min":0.4}])
        if url.endswith("/v1/analytics/hero-build-stats"):
            return _ApiResponse([{"hero_id":4,"hero_build_id":555,"matches":25,"wins":16,"losses":9,"players":12,"total_kills":200,"total_net_worth":500000}])
        if url.endswith("/v1/builds/4/555"):
            return _ApiResponse({"hero_build":{"name":"Infernus test build","details":{"mod_categories":[]}}})
        if url.endswith("/v1/analytics/hero-counter-stats"):
            return _ApiResponse([{"hero_id":4,"enemy_hero_id":7,"matches_played":40,"wins":18,"kills":300,"deaths":350,"networth":25000,"obj_damage":9000}])
        if url.endswith("/v1/analytics/hero-synergy-stats"):
            return _ApiResponse([{"hero_id1":4,"hero_id2":7,"matches_played":30,"wins":20}])
        raise AssertionError(url)
old_api_client=bot.httpx.AsyncClient
bot.httpx.AsyncClient=_DeadlockAnalyticsClient
try:
    player_heroes=asyncio.run(bot.execute_tracker_tool_async("tracker_fetch_player_hero_stats",{}))
    assert player_heroes["heroes"][0]["hero"] == "Infernus"
    assert player_heroes["heroes"][0]["winrate"] == 65.0
    calls_after_first=len(_DeadlockAnalyticsClient.calls)
    cached_heroes=asyncio.run(bot.execute_tracker_tool_async("tracker_fetch_player_hero_stats",{}))
    assert cached_heroes["age_seconds"] >= 0 and len(_DeadlockAnalyticsClient.calls)==calls_after_first
    meta_builds=asyncio.run(bot.execute_tracker_tool_async("tracker_get_meta_builds",{"hero_id":4,"min_matches":10}))
    assert meta_builds["builds"][0]["winrate"] == 64.0
    assert meta_builds["builds"][0]["build_details"]["hero_build"]["name"] == "Infernus test build"
    counters=asyncio.run(bot.execute_tracker_tool_async("tracker_get_counter_stats",{"hero_id":4}))
    assert counters["results"][0]["enemy_hero"] == "Seven" and counters["results"][0]["winrate"] == 45.0
    synergies=asyncio.run(bot.execute_tracker_tool_async("tracker_get_synergy_stats",{"hero_id":4}))
    assert synergies["results"][0]["ally_hero"] == "Seven" and synergies["results"][0]["winrate"] == round(20/30*100,1)
finally:
    bot.httpx.AsyncClient=old_api_client

match_detail_tool=bot.execute_tracker_tool("tracker_get_match_details",{"match_id":99001})
assert match_detail_tool["hero"] == "Infernus" and match_detail_tool["advanced_stats"]["player_damage"] == 31000
assert any(button.callback_data.startswith("panel:review:") for row in markup.inline_keyboard for button in row)
print("OK: live player hero-stat API, meta-build endpoint, cache, build detail, match detail tool and panel drill-down actions")

# --- Telegram UX: /reportnow flushes immediately and temporary notices alone can be hidden ---
fresh_db()
manual_sent=[]
class _ManualReportBot:
    async def send_message(self, **kwargs):
        manual_sent.append(kwargs)
        return SimpleNamespace(message_id=len(manual_sent))
class _ManualReportMessage:
    def __init__(self): self.replies=[]
    async def reply_text(self,text,**kwargs): self.replies.append(text)
manual_message=_ManualReportMessage()
manual_chat=SimpleNamespace(id=-100500,type="supergroup")
manual_context=SimpleNamespace(bot=_ManualReportBot(),args=[])
asyncio.run(bot.cmd_reportnow(SimpleNamespace(effective_chat=manual_chat,effective_message=manual_message),manual_context))
assert manual_sent and "В сохранённой истории пока нет подтверждённых результатов" in manual_sent[0]["text"]
assert any("отправлен" in reply for reply in manual_message.replies)

hidden=[]
class _HideBot:
    async def delete_message(self,**kwargs): hidden.append(kwargs)
class _HideQuery:
    data="notice:hide"
    message=SimpleNamespace(chat_id=-100500,message_id=123)
    async def answer(self,*args,**kwargs): pass
asyncio.run(bot.hide_temporary_notice(SimpleNamespace(callback_query=_HideQuery()),SimpleNamespace(bot=_HideBot())))
assert hidden == [{"chat_id":-100500,"message_id":123}]
print("OK: /reportnow immediate delivery and hide-only temporary notification callback")

# Deadlock API load-shedding retry honors Retry-After and succeeds on the next attempt.
class _RetryResponse:
    def __init__(self,status): self.status_code=status; self.headers={"retry-after":"1"}
    def raise_for_status(self):
        if self.status_code >= 400: raise RuntimeError(f"HTTP {self.status_code}")
class _RetryClient:
    def __init__(self): self.calls=0
    async def get(self,url,params=None):
        self.calls+=1
        return _RetryResponse(503 if self.calls==1 else 200)
old_sleep=bot.asyncio.sleep
async def _no_wait(_): return None
bot.asyncio.sleep=_no_wait
try:
    retry_client=_RetryClient()
    retry_response=asyncio.run(bot.deadlock_api_get(retry_client,"https://api.deadlock-api.com/test"))
    assert retry_response.status_code==200 and retry_client.calls==2
finally:
    bot.asyncio.sleep=old_sleep
print("OK: Deadlock API 503 retry-after recovery")

# --- Actual 6.21 schema upgrade path: old match and AI history survive schema v5 ---
legacy_621_path=fresh_db()
add_match(99221,msk(2026,12,15,19,0),1,6,2,8,net_worth=22000)
with bot.connect_db() as conn:
    conn.execute("INSERT INTO ai_messages(chat_id,role,content,created_at) VALUES('private-1','user','legacy AI history',123456)")
    conn.execute("DROP TABLE IF EXISTS game_knowledge")
    conn.execute("DROP TABLE IF EXISTS presence_events")
    conn.execute("DROP TABLE IF EXISTS hero_cache")
    conn.execute("UPDATE settings SET value='2' WHERE key='schema_version'")
    conn.commit()
bot.init_db()
with bot.connect_db() as conn:
    assert conn.execute("SELECT kills,deaths,assists FROM matches WHERE match_id=99221").fetchone()==(6,2,8)
    assert conn.execute("SELECT content FROM ai_messages WHERE chat_id='private-1'").fetchone()[0]=="legacy AI history"
    assert {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} >= {"hero_cache","game_knowledge","presence_events"}
assert list(legacy_621_path.parent.glob(legacy_621_path.name+f".bak-{bot.BOT_VERSION}-*"))
print("OK: 6.21 schema v2 -> 6.22 schema v5 backup and history preservation")

# --- Last-hit / Souls separation regression -----------------------------------
assert bot.normalize_last_hits(401, 2400, 55192) == 401
assert bot.normalize_last_hits(55192, 2400, 55192) is None
assert bot.normalize_last_hits(55192, 2400, 0) is None
assert bot.normalize_last_hits(0, 2400, 55192) == 0
assert bot.normalize_last_hits(None, 2400, 55192) is None
assert bot.normalize_last_hits(True, 2400, 55192) is None
assert bot.normalize_last_hits(150, 2400, 55192) == 150
