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

# --- 3. Нет матчей — отчёт не отправляется ------------------------------------
fresh_db()
empty_day = date(2026, 7, 1)
empty_facts = bot.day_report_facts(empty_day)
assert empty_facts["total"] == 0
assert bot.format_day_report(empty_facts, "final", "23:59") is None
assert bot.enqueue_report_delivery("daily:final:2026-07-01", "daily_final", "2026-07-01", "23:59",
                                   None, empty_facts) is True
assert delivery_row("daily:final:2026-07-01")[0] == "empty"
silent_bot = RecordingBot()
assert asyncio.run(bot.process_report_deliveries(SimpleNamespace(bot=silent_bot))) == 0
assert silent_bot.sent == []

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
assert {"report_deliveries", "match_candidates", "milestone_log", "notice_log", "source_health"} <= tables
assert legacy_row == (8, 4, 9, 1), legacy_row
assert schema_version == "2"
assert chat_kept == "-100777"
backups = list(Path(TMP_ROOT).glob("legacy_620.sqlite3.bak-6.21-*"))
assert backups, "перед миграцией должна создаваться резервная копия"
# Повторная инициализация на уже обновлённой базе новых копий не создаёт.
bot.init_db()
assert len(list(Path(TMP_ROOT).glob("legacy_620.sqlite3.bak-6.21-*"))) == len(backups)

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
    assert delivery_row("daily:final:2026-05-05")[0] == "empty"
    empty_bot = RecordingBot()
    empty_app = SimpleNamespace(bot=empty_bot)
    assert asyncio.run(bot.process_report_deliveries(empty_app)) == 0
    assert empty_bot.sent == []
    # Итог был пустым, матч появился после полуночи — уходит один поздний итог.
    add_match(8101, msk(2026, 5, 5, 23, 50), 1, 8, 3, 5, net_worth=22000)
    next_morning = datetime(2026, 5, 6, 10, 0, tzinfo=bot.REPORT_TZ)
    late_created = asyncio.run(bot.plan_late_finals(next_morning))
    assert late_created == ["daily:final_late:2026-05-05"], late_created
    assert asyncio.run(bot.plan_late_finals(next_morning)) == []
    assert asyncio.run(bot.process_report_deliveries(empty_app)) == 1
    late_text = empty_bot.sent[-1]["text"]
    assert "ИТОГИ ДНЯ" in late_text and "поздний итог" in late_text
    assert delivery_row("daily:final_late:2026-05-05")[0] == "sent"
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
    assert delivery_row("daily:final:2026-05-05")[0] == "empty"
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
