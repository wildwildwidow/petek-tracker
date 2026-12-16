"""Dependency-light smoke tests for Petek Tracker core routing and ID parsing."""
import asyncio
import json
import os
import sqlite3
import importlib.util
import sys
import types
import pytest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]

# Telegram stubs let this smoke test run without contacting Telegram or installing PTB.
tg = types.ModuleType("telegram")
class _Dummy: pass
tg.Update = _Dummy
class _InlineButton:
    def __init__(self, text, callback_data=None, url=None):
        self.text, self.callback_data, self.url = text, callback_data, url
class _InlineMarkup:
    def __init__(self, inline_keyboard): self.inline_keyboard = inline_keyboard
tg.InlineKeyboardButton = _InlineButton
tg.InlineKeyboardMarkup = _InlineMarkup
tg.BotCommand = _Dummy
tg.InputMediaPhoto = _Dummy
err = types.ModuleType("telegram.error")
class BadRequest(Exception): pass
err.BadRequest = BadRequest
ext = types.ModuleType("telegram.ext")
ext.Application = _Dummy
ext.ApplicationHandlerStop = type("ApplicationHandlerStop", (Exception,), {})
ext.CallbackQueryHandler = _Dummy
ext.CommandHandler = _Dummy
ext.ContextTypes = SimpleNamespace(DEFAULT_TYPE=object)
ext.MessageHandler = _Dummy
ext.filters = SimpleNamespace(Sticker=SimpleNamespace(ALL=object()), PHOTO=object(), Document=SimpleNamespace(IMAGE=object()), StatusUpdate=SimpleNamespace(NEW_CHAT_MEMBERS=object()), TEXT=object(), COMMAND=object())
sys.modules.update({"telegram": tg, "telegram.error": err, "telegram.ext": ext})

spec = importlib.util.spec_from_file_location("petek_bot_smoke", ROOT / "bot.py")
bot = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = bot
spec.loader.exec_module(bot)
REAL_SYNC_OBSERVED_ACTIVITY_SESSIONS = bot.sync_observed_activity_sessions
REAL_CURRENT_ACTIVITY_SNAPSHOT = bot.current_activity_snapshot


@pytest.fixture(autouse=True)
def restore_monkeypatched_activity_snapshot():
    yield
    bot.current_activity_snapshot = REAL_CURRENT_ACTIVITY_SNAPSHOT

class FakeMessage:
    def __init__(self, text, chat, user):
        self.text = text
        self.caption = None
        self.entities = []
        self.caption_entities = []
        self.chat = chat
        self.from_user = user
        self.replies = []
    async def reply_text(self, text, **kwargs):
        self.replies.append(text)

class FakeBot:
    username = "PetekTrackerBot"
    id = 999
    async def send_chat_action(self, **kwargs): pass

assert bot.message_mentions_bot(SimpleNamespace(text="@PetekTrackerBot", caption=None, entities=[], caption_entities=[]), FakeBot())
assert bot.message_mentions_bot(SimpleNamespace(text="Эй, @petektrackerbot!", caption=None, entities=[], caption_entities=[]), FakeBot())
assert not bot.message_mentions_bot(SimpleNamespace(text="привет всем", caption=None, entities=[], caption_entities=[]), FakeBot())
assert bot.message_replies_to_bot(SimpleNamespace(reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=999))), FakeBot())
assert not bot.message_replies_to_bot(SimpleNamespace(reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=123))), FakeBot())
assert bot.message_is_directed_to_bot(SimpleNamespace(text="ответ", caption=None, entities=[], caption_entities=[], reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=999))), FakeBot())

# Join-notice cleanup only deletes Telegram service messages, not user messages.
class _DeleteBot:
    def __init__(self): self.deleted = []
    async def delete_message(self, **kwargs): self.deleted.append(kwargs)
async def _test_join_notice_cleanup():
    fake_bot = _DeleteBot()
    context = SimpleNamespace(bot=fake_bot)
    group = SimpleNamespace(id=-100123, type="supergroup")
    join_message = SimpleNamespace(message_id=55, new_chat_members=[SimpleNamespace(id=7)])
    await bot.cleanup_new_member_notice(SimpleNamespace(effective_message=join_message, effective_chat=group), context)
    assert fake_bot.deleted == [{"chat_id": -100123, "message_id": 55}]
    ordinary_message = SimpleNamespace(message_id=56, new_chat_members=[])
    await bot.cleanup_new_member_notice(SimpleNamespace(effective_message=ordinary_message, effective_chat=group), context)
    assert len(fake_bot.deleted) == 1
asyncio.run(_test_join_notice_cleanup())
assert bot.is_simplification_request("окей, а можешь понятнее писать") is True
assert bot.is_simplification_request("объясни человеческим языком") is True
assert bot.is_simplification_request("какой герой лучше на линии?") is False
entity_message = SimpleNamespace(text="позови бота", caption=None, entities=[SimpleNamespace(type="text_mention", user=SimpleNamespace(id=999))], caption_entities=[])
assert bot.message_mentions_bot(entity_message, FakeBot())
assert bot.HISTORY_MIN_INTERVAL_SECONDS >= 30
assert bot.AI_REPLY_COOLDOWN >= 0
assert bot.POLL_SECONDS >= 60
assert bot.steam_id_matches("1139961687")
assert bot.steam_id_matches("76561199100227415")
assert not bot.steam_id_matches("123")
assert bot.player_is_petek({"account_id": 1139961687})
assert bot.active_matches_from_payload({"matches": [{"match_id": 1}]}) == [{"match_id": 1}]
assert bot.recently_fetched_has_petek({"players": [{"account_id": 1139961687}]}) is True
assert bot.recently_fetched_has_petek({"account_ids": [1139961687]}) is True
assert bot.recently_fetched_has_petek({"players": [{"account_id": 123456}]}) is False
# Ingest signals wake a quota wait early, without bypassing the API quota.
async def _test_ingest_wakeup():
    bot.RECENT_MATCH_EVENT.clear()
    asyncio.get_running_loop().call_soon(bot.RECENT_MATCH_EVENT.set)
    woke = await bot.wait_for_history_window(30)
    assert woke is True
    assert not bot.RECENT_MATCH_EVENT.is_set()
    assert await bot.wait_for_history_window(0) is False
asyncio.run(_test_ingest_wakeup())
for key, asset in bot.PANEL_IMAGES.items():
    assert asset.is_file(), f"Missing panel image: {key} -> {asset}"
menu_callbacks = {button.callback_data for row in bot.panel_keyboard().inline_keyboard for button in row if button.callback_data}
assert "panel:home" in menu_callbacks and len(menu_callbacks)==2
assert "panel:health" in menu_callbacks
menu_callbacks = {button.callback_data for row in bot.panel_keyboard().inline_keyboard for button in row if button.callback_data}
assert "panel:home" in menu_callbacks and len(menu_callbacks)==2
assert "panel:health" in menu_callbacks

# Every command function must be registered; the help text names the actual command set.
source = (ROOT / "bot.py").read_text(encoding="utf-8")
import ast, re
module_ast = ast.parse(source)
defined_commands = {node.name[4:] for node in module_ast.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("cmd_")}
registered_commands = set(re.findall(r'CommandHandler\("([^"]+)"', source))
assert defined_commands == registered_commands, (defined_commands - registered_commands, registered_commands - defined_commands)
assert "filters.StatusUpdate.NEW_CHAT_MEMBERS, cleanup_new_member_notice" in source
for command in ("panel", "help", "setgroup", "ai", "forgetai", "matches", "stats", "career", "weekly", "wr", "activity", "last", "review", "poke", "roast", "radar", "discord", "health"):
    assert f'CommandHandler("{command}"' in source, f"Command not registered: /{command}"
help_source = source[source.index("async def cmd_help"):source.index("async def cmd_setgroup")]
for command in ("start", "matches", "status", "ai", "report", "setgroup"):
    assert f"/{command}" in help_source, f"Help text omits public command /{command}"
assert "старые команды сохранены" in help_source.lower()
for alias in ("last", "review", "stats", "career", "weekly", "wr", "activity", "radar", "discord", "health", "reports", "reportnow", "forgetai"):
    assert f'CommandHandler("{alias}"' in source, f"Legacy alias missing: /{alias}"

# Exercise SQLite initialization, insert, pending notification, and notification marking.
import tempfile
with tempfile.TemporaryDirectory() as tmp:
    bot.DB_PATH = str(Path(tmp) / "smoke.sqlite3")
    bot.init_db()
    sample = {"match_id": 987654321, "start_time": 1700000000, "player_match_outcome": 1,
              "player_kills": 8, "player_deaths": 4, "player_assists": 9,
              "match_duration_s": 1800, "net_worth": 22000, "last_hits": 120, "denies": 4}
    assert bot.insert_match(sample) is True
    assert bot.insert_match(sample) is False
    # Partial API refreshes must not wipe previously stored match facts.
    partial = {"match_id": 987654321, "start_time": 1700000000}
    assert bot.insert_match(partial) is False
    with bot.connect_db() as conn:
        preserved = conn.execute("SELECT kills,deaths,assists,net_worth,last_hits FROM matches WHERE match_id=?", (987654321,)).fetchone()
    assert preserved == (8, 4, 9, 22000, 120), preserved
    assert len(bot.pending_notifications()) == 1
    bot.mark_match_notified(987654321)
    assert bot.pending_notifications() == []
    assert bot.fetch_recent_matches(1)[0][0] == 987654321
    assert bot.save_ai_knowledge(12345, "ПЕТЕК предпочитает короткие сводки без технической воды.") is True
    assert bot.save_ai_knowledge(12345, "ПЕТЕК предпочитает короткие сводки без технической воды.") is False
    assert bot.get_ai_knowledge(12345)[0][1].startswith("ПЕТЕК предпочитает")
    assert bot.get_ai_knowledge(54321) == []
    digest = bot.build_daily_match_digest(bot.datetime.fromtimestamp(1700000000, bot.LOCAL_TZ).date())
    assert digest is not None and "Итоги Deadlock" in digest
    # The AI must calculate average match duration from stored real match rows.
    duration_answer = bot.answer_data_question("@PetekTrackerBot сколько в среднем идут игры?")
    assert "30 мин." in duration_answer and "1 завершённым матчам" in duration_answer
    assert bot.answer_data_question("в среднем сколько игры у Петька идут") is not None
    duration_context = bot.petek_data_context()
    assert "СРЕДНЯЯ ДЛИТЕЛЬНОСТЬ ЗАВЕРШЁННОГО МАТЧА" in duration_context
    fallback_review = bot.match_review_text()
    assert "Разбор последних 1 матчей" in fallback_review
    assert "Средний K/D/A" in fallback_review
    assert "Урон, Souls" in fallback_review
    for offset in range(2, 11):
        extra = dict(sample)
        extra.update({"match_id": 987654321 + offset, "start_time": 1700000000 + offset,
                      "player_kills": 5 + offset, "player_deaths": 3 + (offset % 4),
                      "player_assists": 4 + offset})
        assert bot.insert_match(extra) is True
    comparative_review = bot.match_review_text()
    assert "Разбор последних 10 матчей" in comparative_review
    assert "Убийства + ассисты: изменение" in comparative_review
    assert "\\n" not in comparative_review, "Review must contain real line breaks, not literal backslash-n"
    assert "\n" in comparative_review, "Review should be formatted into readable lines"
    assert "Средний финальный Net Worth" in comparative_review

    class _MetadataResponse:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return [{"match_id": 987654321, "players": [{"account_id": 1139961687,
                "final_stats": {"net_worth": 31000, "player_damage": 42000,
                                "player_damage_taken": 18000, "player_healing": 700}}]}]
    class _MetadataClient:
        def __init__(self): self.call = None
        async def get(self, url, **kwargs):
            self.call = (url, kwargs)
            return _MetadataResponse()
    metadata_client = _MetadataClient()
    enriched = asyncio.run(bot.refresh_recent_match_metadata(metadata_client, [987654321]))
    assert enriched == 1
    assert metadata_client.call[1]["params"]["include_player_final_stats"] == "true"
    # Successful metadata reads are cached to avoid repeated ClickHouse/API load.
    class _NeverCallClient:
        async def get(self, *args, **kwargs):
            raise AssertionError("metadata cache should suppress duplicate request")
    assert asyncio.run(bot.refresh_recent_match_metadata(_NeverCallClient(), [987654321])) == 0
    with bot.connect_db() as conn:
        stored = conn.execute("SELECT advanced_stats_json FROM matches WHERE match_id=?", (987654321,)).fetchone()[0]
    assert json.loads(stored)["player_damage"] == 42000
    enriched_review = bot.match_review_text()
    assert "Урон по героям" in enriched_review
    assert "Полученный урон по героям" in enriched_review
    assert "Средний урон по героям в минуту" in enriched_review
    assert "Средний net worth в минуту" not in enriched_review
    # A later partial metadata response merges with, rather than deletes, earlier facts.
    with bot.connect_db() as conn:
        conn.execute("UPDATE matches SET metadata_checked_at=0 WHERE match_id=?", (987654321,))
        conn.commit()
    class _SecondMetadataResponse:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return [{"match_id": 987654321, "players": [{"account_id": 1139961687,
                "final_stats": {"objective_damage": 9000}}]}]
    class _SecondMetadataClient:
        async def get(self, url, **kwargs): return _SecondMetadataResponse()
    assert asyncio.run(bot.refresh_recent_match_metadata(_SecondMetadataClient(), [987654321])) == 1
    with bot.connect_db() as conn:
        merged = json.loads(conn.execute("SELECT advanced_stats_json FROM matches WHERE match_id=?", (987654321,)).fetchone()[0])
    assert merged["player_damage"] == 42000 and merged["objective_damage"] == 9000
    assert bot.parse_sse_frame("end", []) == ("end", None)
    assert bot.parse_sse_frame("message", ['{"steam_id":1139961687}']) == ("message", {"steam_id":1139961687})

    # A pending Telegram result is retried even when the metadata API returns no new data.
    with bot.connect_db() as conn:
        conn.execute("UPDATE matches SET notified=1")
        conn.commit()
    pending_sample = dict(sample)
    pending_sample.update({"match_id": 987654399, "start_time": 1700000999,
                           "player_match_outcome": 2})
    assert bot.insert_match(pending_sample) is True
    class _EmptyMetadataResponse:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return []
    class _EmptyMetadataClient:
        async def get(self, url, **kwargs): return _EmptyMetadataResponse()
    class _RetryBot:
        def __init__(self): self.fail = True; self.sent = []
        async def send_message(self, **kwargs):
            if self.fail:
                self.fail = False
                raise RuntimeError("synthetic Telegram outage")
            self.sent.append(kwargs)
    retry_bot = _RetryBot()
    bot.log.disabled = True
    sent_count = asyncio.run(bot.flush_pending_notifications(retry_bot, _EmptyMetadataClient(), "-100123"))
    bot.log.disabled = False
    assert sent_count == 0 and any(row[0] == 987654399 for row in bot.pending_notifications())
    sent_count = asyncio.run(bot.flush_pending_notifications(retry_bot, _EmptyMetadataClient(), "-100123"))
    assert sent_count == 1 and not any(row[0] == 987654399 for row in bot.pending_notifications())

    # Old SQLite databases are upgraded in place without dropping existing match rows.
    old_db = Path(tmp) / "old.sqlite3"
    with sqlite3.connect(old_db) as conn:
        conn.execute("CREATE TABLE matches (match_id INTEGER PRIMARY KEY, start_time INTEGER NOT NULL, outcome INTEGER NOT NULL, kills INTEGER NOT NULL, deaths INTEGER NOT NULL, assists INTEGER NOT NULL, hero_id INTEGER, duration INTEGER, notified INTEGER NOT NULL DEFAULT 0)")
        conn.execute("INSERT INTO matches VALUES (1, 100, 1, 2, 3, 4, 5, 600, 1)")
    previous_db_path = bot.DB_PATH
    bot.DB_PATH = str(old_db)
    bot.init_db()
    with bot.connect_db() as conn:
        old_row = conn.execute("SELECT kills,advanced_stats_json,metadata_checked_at FROM matches WHERE match_id=1").fetchone()
        migrated_columns = {row[1] for row in conn.execute("PRAGMA table_info(matches)")}
    assert old_row == (2, None, 0)
    assert "advanced_stats_json" in migrated_columns and "metadata_checked_at" in migrated_columns
    bot.DB_PATH = previous_db_path

    # A match with absent optional metrics must not produce fabricated zero averages.
    empty_metrics_db = Path(tmp) / "empty_metrics.sqlite3"
    bot.DB_PATH = str(empty_metrics_db)
    bot.init_db()
    bot.insert_match({"match_id": 777001, "start_time": 1700002000, "player_match_outcome": 2,
                      "player_kills": 1, "player_deaths": 4, "player_assists": 0,
                      "match_duration_s": 1200, "net_worth": 0, "last_hits": 0, "denies": 0, "hero_level": 0})
    empty_review = bot.match_review_text()
    assert "Средний финальный Net Worth" not in empty_review
    assert "Средние last hits" not in empty_review and "Средние denies" not in empty_review
    bot.DB_PATH = previous_db_path

    # The API enrichment stores only numeric facts and never fabricates absent values.
    normalized = bot._numeric_stat_map({"final_stats": {
        "net_worth": 12345, "player_damage": 23456, "player_damage_taken": 12000,
        "player_healing": 450, "unknown_metric": 999,
    }})
    assert normalized == {"net_worth": 12345, "player_damage": 23456,
                       "player_damage_taken": 12000, "player_healing": 450}
    assert bot.normalize_live_player_row({"steam_id": 1139961687, "kills": 2}) == {
        "kills": 2, "deaths": None, "assists": None, "net_worth": None,
        "hero_damage": None, "last_hits": None, "hero_id": None,
    }
    assert bot.normalize_live_player_row({"steam_id": 123, "kills": 2}) is None
    live_text = bot.live_stat_line({"kills": 2, "deaths": None, "assists": 1}, 125)
    assert "K/D/A: 2/—/1" in live_text
    assert "Net worth" not in live_text and "Урон по героям" not in live_text
    assert "ПЕТЕК" not in live_text
    assert bot.dedupe_petek_name("ПЕТЕК в матче. ПЕТЕК, хорошая игра.") == "ПЕТЕК в матче. он, хорошая игра."
    assert bot.format_wr(bot.date(2026, 12, 14), 2, 3, 5, 40).count("ПЕТЕК") == 0
    assert bot.format_weekly_report(bot.date(2026, 12, 14), 2, 3, 5, 40, (5, 6, 7)).count("ПЕТЕК") == 1

def test_history_request_quota_guard():
    old_key, old_get, old_interval = bot.DEADLOCK_API_KEY, bot.get_setting, bot.HISTORY_MIN_INTERVAL_SECONDS
    try:
        bot.get_setting = lambda key: "1000" if key == "last_history_request_at" else None
        bot.HISTORY_MIN_INTERVAL_SECONDS = 60
        # Same safe gap whether the optional legacy Deadlock key is present or not.
        bot.DEADLOCK_API_KEY = ""
        assert bot.history_request_wait_seconds(1030) == 30
        assert bot.history_request_wait_seconds(1060) == 0
        bot.DEADLOCK_API_KEY = "api-key"
        assert bot.history_request_wait_seconds(1030) == 30
        assert bot.history_request_wait_seconds(1060) == 0
    finally:
        bot.DEADLOCK_API_KEY, bot.get_setting, bot.HISTORY_MIN_INTERVAL_SECONDS = old_key, old_get, old_interval


def test_activity_source_precedence_and_offline_confirmation():
    old_get_setting = bot.get_setting
    old_read_json = bot._read_json_setting
    old_steam_snapshot = bot.steam_presence_snapshot
    old_steam_key, old_discord_token = bot.STEAM_API_KEY, bot.DISCORD_BOT_TOKEN
    try:
        bot.STEAM_API_KEY = "steam-key"
        bot.DISCORD_BOT_TOKEN = "discord-token"
        bot.get_setting = lambda key: {"discord_connected": "1"}.get(key)
        bot._read_json_setting = lambda key: {
            "discord_presence_json": {"updated_at": int(bot.datetime.now(bot.timezone.utc).timestamp()),
                                      "status": "online", "activity_data": [{"name": "Deadlock", "type": "playing"}]}
        }.get(key, {})
        bot.steam_presence_snapshot = lambda max_age=120: {"age_seconds": 5, "game_id": "570", "game": "Dota 2"}
        state = bot.current_activity_snapshot()
        assert state["game"] == "Dota 2" and state["game_source"] == "Steam", state
        # One unavailable configured source means silence is not proof of inactivity.
        bot.steam_presence_snapshot = lambda max_age=120: None
        assert bot.activity_sources_confirm_inactive() is False
        # Both sources fresh and explicitly negative is enough to confirm inactivity.
        bot.steam_presence_snapshot = lambda max_age=120: {"age_seconds": 5, "game_id": "570", "game": "Dota 2"}
        bot._read_json_setting = lambda key: {
            "discord_presence_json": {"updated_at": int(bot.datetime.now(bot.timezone.utc).timestamp()), "status": "offline"}
        }.get(key, {})
        assert bot.activity_sources_confirm_inactive() is True
    finally:
        bot.get_setting = old_get_setting
        bot._read_json_setting = old_read_json
        bot.steam_presence_snapshot = old_steam_snapshot
        bot.STEAM_API_KEY, bot.DISCORD_BOT_TOKEN = old_steam_key, old_discord_token


async def test_active_match_lookup():
    saved = {}
    old_get, old_set = bot.get_setting, bot.set_setting
    bot.get_setting = lambda key: saved.get(key)
    bot.set_setting = lambda key, value: saved.__setitem__(key, str(value))
    class Response:
        status_code = 200
        headers = {}
        def raise_for_status(self): pass
        def json(self):
            return [{"match_id": 445566, "players": [{"account_id": 1139961687, "hero_id": 7}]}]
    class Client:
        async def get(self, url, **kwargs):
            assert url == bot.ACTIVE_MATCHES_URL
            assert kwargs["params"] == {"account_ids": [1139961687]}
            return Response()
    try:
        match = await bot.find_petek_active_match(Client())
        assert match["match_id"] == 445566
        assert match["_petek_player"]["hero_id"] == 7
        assert saved["active_match_last_mode"] == "filtered_account_ids"
    finally:
        bot.get_setting, bot.set_setting = old_get, old_set


async def test_match_result_message_name_once():
    old_key = bot.GROQ_API_KEY
    bot.GROQ_API_KEY = ""
    sent = []
    class Sender:
        async def send_message(self, **kwargs): sent.append(kwargs["text"])
    try:
        await bot.send_match(Sender(), -100123, {
            "match_id": 1234, "player_match_outcome": 1, "player_kills": 18,
            "player_deaths": 7, "player_assists": 12, "match_duration_s": 2100,
        })
        assert len(sent) == 2 and sum(x.count("ПЕТЕК") for x in sent) == 1, sent
        assert "18 / 7 / 12" in sent[0]
        empty_optional = bot.build_match_message({
            "player_match_outcome": 2, "player_kills": 1, "player_deaths": 2,
            "player_assists": 3, "match_duration_s": 900,
            "net_worth": 0, "last_hits": 0, "denies": 0, "hero_level": 0,
        })
        assert "Souls / net worth" not in empty_optional
        assert "добиваний" not in empty_optional and "Deny:" not in empty_optional
    finally:
        bot.GROQ_API_KEY = old_key


async def test_live_sse_stream_end_to_end():
    old_async_client = bot.httpx.AsyncClient
    old_get, old_set, old_key = bot.get_setting, bot.set_setting, bot.GROQ_API_KEY
    settings = {"group_chat_id": "-100123"}
    sent = []
    class Sender:
        async def send_message(self, **kwargs): sent.append(kwargs["text"])
    class Response:
        status_code = 200
        headers = {}
        def raise_for_status(self): pass
        async def aiter_lines(self):
            rows = [
                {"steam_id": 1139961687, "kills": 1, "deaths": 0, "assists": 0,
                 "net_worth": 10000, "hero_damage": 500, "last_hits": 20, "hero_id": 7, "game_time": 120},
                {"steam_id": 1139961687, "kills": 2, "deaths": 0, "assists": 1,
                 "net_worth": 12000, "hero_damage": 800, "last_hits": 24, "hero_id": 7, "game_time": 180},
            ]
            for row in rows:
                yield "event: message"
                yield "data: " + json.dumps(row)
                yield ""
            yield "event: end"
            yield ""
    class Stream:
        async def __aenter__(self): return Response()
        async def __aexit__(self, *args): pass
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        def stream(self, *args, **kwargs): return Stream()
    try:
        bot.httpx.AsyncClient = Client
        bot.get_setting = lambda key: settings.get(key)
        bot.set_setting = lambda key, value: settings.__setitem__(key, str(value))
        bot.GROQ_API_KEY = ""
        ended = await bot.watch_live_match(SimpleNamespace(bot=Sender()), None,
                                           {"match_id": 123456, "players": [{"account_id": 1139961687}]},
                                           announce=False)
        assert ended is True
        assert len(sent) == 1 and "K/D/A: 2/0/1" in sent[0], sent
        assert sent[0].count("ПЕТЕК") == 1 and "Время матча" in sent[0], sent
    finally:
        bot.httpx.AsyncClient = old_async_client
        bot.get_setting, bot.set_setting, bot.GROQ_API_KEY = old_get, old_set, old_key


async def test_panel_transitions():
    old_keyboard, old_media, old_set, old_home = bot.panel_keyboard, bot.InputMediaPhoto, bot.set_setting, bot.panel_home_text
    old_handlers = {name: getattr(bot, f"cmd_{name}") for name in ("activity", "matches", "stats", "review", "health", "status", "deadchaps")}
    saved = {}
    bot.panel_keyboard = lambda active="home": "keyboard"
    bot.set_setting = lambda key, value: saved.__setitem__(key, str(value))
    bot.panel_home_text = lambda: "HOME VIEW"
    class Media:
        def __init__(self, **kwargs): self.__dict__.update(kwargs)
    bot.InputMediaPhoto = Media
    async def fake_handler(name, update, context):
        await update.effective_message.reply_text(f"VIEW {name}")
    for name in old_handlers:
        async def handler(update, context, _name=name): await fake_handler(_name, update, context)
        setattr(bot, f"cmd_{name}", handler)
    class Message:
        chat_id = 123
        message_id = 456
        chat = SimpleNamespace(id=123, type="private")
    try:
        for action in ("home", "activity", "matches", "stats", "review", "health", "rating", "help"):
            captured = {}
            class Query:
                data = f"panel:{action}"
                message = Message()
                async def answer(self): pass
                async def edit_message_media(self, **kwargs): captured.update(kwargs)
            update = SimpleNamespace(callback_query=Query())
            await bot.panel_callback(update, SimpleNamespace(bot=FakeBot()))
            if action == "rating":
                markup = captured.get("reply_markup")
                callbacks = {b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data}
                assert "panel:ratingprofile" in callbacks and "panel:ratingmatches" in callbacks, callbacks
            else:
                assert captured.get("reply_markup") == "keyboard", (action, captured)
            assert captured.get("media") is not None, action
            assert saved.get("panel_message_id_123") == "456"
            assert "ИИ-чат" not in captured["media"].caption
            if action == "home": assert "HOME VIEW" in captured["media"].caption
            elif action == "help": assert "/matches" in captured["media"].caption and "/status" in captured["media"].caption
            elif action == "health": assert "VIEW status" in captured["media"].caption
            elif action == "rating": assert "РЕЙТИНГ" in captured["media"].caption
            else: assert f"VIEW {action}" in captured["media"].caption
    finally:
        bot.panel_keyboard, bot.InputMediaPhoto, bot.set_setting, bot.panel_home_text = old_keyboard, old_media, old_set, old_home
        for name, handler in old_handlers.items(): setattr(bot, f"cmd_{name}", handler)


async def test_group_routing():
    bot.GROQ_API_KEY = "smoke-test-key"
    bot.get_setting = lambda key: "-100123" if key == "group_chat_id" else None
    bot.get_ai_history = lambda chat_id: []
    bot.get_ai_knowledge = lambda chat_id: []
    bot.petek_data_context = lambda: "тестовый контекст"
    saved = []
    bot.save_ai_message = lambda *args: saved.append(args)
    calls = []
    async def fake_groq(messages, temperature=0.85):
        calls.append(messages)
        return "ПЕТЕК, я на связи."
    bot.groq_tracker_completion = fake_groq
    async def fake_reply(message, answer, telegram_bot):
        await message.reply_text(answer)
    bot.reply_formatted = fake_reply
    user = SimpleNamespace(is_bot=False, full_name="Тест", username="tester")
    chat = SimpleNamespace(id=-100123, type="supergroup")
    context = SimpleNamespace(bot=FakeBot(), bot_data={"bot_username": "PetekTrackerBot"})

    quiet = FakeMessage("привет", chat, user)
    await bot.ai_group_reply(SimpleNamespace(effective_message=quiet, effective_user=user, effective_chat=chat), context)
    assert quiet.replies == [] and calls == [], "Обычное сообщение не должно вызывать ИИ"

    tagged = FakeMessage("@PetekTrackerBot", chat, user)
    await bot.ai_group_reply(SimpleNamespace(effective_message=tagged, effective_user=user, effective_chat=chat), context)
    assert len(calls) == 1, "Одного @упоминания достаточно для вызова ИИ"
    assert tagged.replies and "на связи" in tagged.replies[0], "На голое @упоминание должен прийти ответ"
    assert "любой вопрос" in calls[0][-1]["content"], "Пустое упоминание должно получить нейтральное приглашение к любому вопросу"

    reply = FakeMessage("а поясни подробнее", chat, user)
    reply.reply_to_message = SimpleNamespace(from_user=SimpleNamespace(id=999))
    await bot.ai_group_reply(SimpleNamespace(effective_message=reply, effective_user=user, effective_chat=chat), context)
    assert len(calls) == 2 and reply.replies, "Прямой ответ на сообщение бота должен запускать ИИ"

    other_reply = FakeMessage("ответ другому участнику", chat, user)
    other_reply.reply_to_message = SimpleNamespace(from_user=SimpleNamespace(id=123))
    await bot.ai_group_reply(SimpleNamespace(effective_message=other_reply, effective_user=user, effective_chat=chat), context)
    assert len(calls) == 2 and not other_reply.replies, "Ответ на сообщение другого участника не должен запускать ИИ"


async def test_ai_no_response_fallback():
    assert bot.ai_answer_is_nonresponse("(No response)")
    assert bot.ai_answer_is_nonresponse("нет ответа")
    assert not bot.ai_answer_is_nonresponse("ПЕТЕК сейчас в Deadlock")
    bot.GROQ_API_KEY = "smoke-test-key"
    bot.get_setting = lambda key: "-100123" if key == "group_chat_id" else None
    bot.get_ai_history = lambda chat_id: []
    bot.petek_data_context = lambda: "Актуальный тестовый снимок: Deadlock запущен, матч не подтверждён."
    bot.save_ai_message = lambda *args: None
    bot.current_activity_snapshot = lambda: {"game": "Deadlock", "discord_online": True}
    bot.fetch_recent_matches = lambda limit: []
    calls = []
    async def empty_groq(messages, temperature=0.85):
        calls.append(messages)
        return "(No response)"
    bot.groq_tracker_completion = empty_groq
    async def fake_reply(message, answer, telegram_bot):
        await message.reply_text(answer)
    bot.reply_formatted = fake_reply
    user = SimpleNamespace(is_bot=False, full_name="Тест", username="tester")
    chat = SimpleNamespace(id=-100123, type="supergroup")
    context = SimpleNamespace(bot=FakeBot(), bot_data={"bot_username": "PetekTrackerBot"})
    tagged = FakeMessage("@PetekTrackerBot чё там петек", chat, user)
    await bot.ai_group_reply(SimpleNamespace(effective_message=tagged, effective_user=user, effective_chat=chat), context)
    assert len(calls) == 2, "На неответ модели должен последовать повторный запрос"
    assert tagged.replies and "Deadlock отображается как запущенный" in tagged.replies[0], tagged.replies
    assert "No response" not in tagged.replies[0]


async def test_activity_message_has_one_subject():
    sent = []
    bot.get_setting = lambda key: "-100123" if key == "group_chat_id" else None
    bot._read_json_setting = lambda key: {}
    bot.current_activity_snapshot = lambda: {
        "game": "Deadlock", "game_source": "Steam", "discord_online": True,
        "voice_channel": None, "self_stream": False,
        "signature": '{"game":"Deadlock","discord":true}',
    }
    bot._save_json_setting = lambda *args: None
    bot.sync_observed_activity_sessions = lambda *args, **kwargs: None
    class Sender:
        async def send_message(self, **kwargs): sent.append(kwargs["text"])
    await bot.notify_activity_state(SimpleNamespace(bot=Sender()), source_event="smoke")
    assert len(sent) == 1
    assert sent[0].count("ПЕТЕК") == 1, sent[0]
    assert "ПЕТЕК сейчас играет в Deadlock" in sent[0], sent[0]

test_activity_source_precedence_and_offline_confirmation()
async def test_activity_transition_has_one_subject():
    sent = []
    bot.get_setting = lambda key: "-100123" if key == "group_chat_id" else None
    bot._read_json_setting = lambda key: {"signature": "old", "game": "Dota 2", "discord_online": True,
                                          "voice_channel": None, "self_stream": False} if key == "activity_notified_state" else {}
    bot.current_activity_snapshot = lambda: {
        "game": "Deadlock", "discord_online": True, "voice_channel": None, "self_stream": False,
        "signature": '{"game":"Deadlock","discord":true}',
    }
    bot._save_json_setting = lambda *args: None
    bot.sync_observed_activity_sessions = lambda *args, **kwargs: None
    class Sender:
        async def send_message(self, **kwargs): sent.append(kwargs["text"])
    await bot.notify_activity_state(SimpleNamespace(bot=Sender()), source_event="transition")
    assert len(sent) == 1 and sent[0].count("ПЕТЕК") == 1, sent


asyncio.run(test_active_match_lookup())
asyncio.run(test_live_sse_stream_end_to_end())
asyncio.run(test_panel_transitions())
asyncio.run(test_match_result_message_name_once())
asyncio.run(test_group_routing())
asyncio.run(test_ai_no_response_fallback())
asyncio.run(test_activity_message_has_one_subject())
asyncio.run(test_activity_transition_has_one_subject())

# Premium panel navigation has no standalone AI-chat destination; AI remains mention-driven.
panel_source = source[source.index("def panel_keyboard("):source.index("def panel_image_for(")]
assert "panel:chat" not in panel_source
assert "ИИ-чат" not in panel_source
assert "chat" not in bot.PANEL_IMAGES
assert "music" not in bot.PANEL_IMAGES and "health" in bot.PANEL_IMAGES
assert "WHERE steam_id IN (" in source[source.index("async def watch_live_match"):source.index("async def recently_fetched_loop")]
home_source = source[source.index("def panel_home_text()"):source.index("def panel_image_for(")]
assert "личный диалог" in home_source

# /review fallback sends HTML as HTML, not as visible raw tags.
review_source = source[source.index("async def cmd_review"):source.index("async def cmd_poke")]
assert review_source.count('parse_mode="HTML"') >= 2


# General-purpose AI: direct mentions must not be restricted to Deadlock-only topics.
assert "полноценный универсальный ИИ-помощник" in bot.AI_SYSTEM_PROMPT
assert "практически любые повседневные и профессиональные темы" in bot.AI_SYSTEM_PROMPT
assert "ОСОБАЯ ЭКСПЕРТИЗА — DEADLOCK ОТ VALVE" in bot.AI_SYSTEM_PROMPT
assert "макро- и микро-решения" in bot.AI_SYSTEM_PROMPT
assert "не выдавай старые знания за сегодняшние" in bot.AI_SYSTEM_PROMPT
assert "не своди их к игре" in source
assert "ПОСЛЕДНИЕ СОХРАНЁННЫЕ МАТЧИ" in source

print("OK: Telegram routing, AI mention-only behavior and nonresponse fallback, Steam IDs, SQLite migration, metadata enrichment, pending notification retry, live parsing, panel navigation")

# Game-only activity journal records observed game sessions; music is never collected.
with tempfile.TemporaryDirectory() as tmp:
    bot.sync_observed_activity_sessions = REAL_SYNC_OBSERVED_ACTIVITY_SESSIONS
    bot.DB_PATH = str(Path(tmp) / "activity.sqlite3")
    bot.init_db()
    bot.sync_observed_activity_sessions({"game": "Deadlock", "music": "Artist — Track"}, "test")
    with bot.connect_db() as conn:
        conn.execute("UPDATE activity_sessions SET started_at=started_at-3600")
        conn.commit()
    bot.sync_observed_activity_sessions({"game": "Another Game", "music": "Artist — Track"}, "test")
    history = bot.observed_activity_history(30)
    assert any(item["kind"] == "game" and item["label"] == "Deadlock" and item["seconds"] >= 3590 for item in history), history
    assert all(item["kind"] == "game" for item in history), history
    state = {"game": "Deadlock", "discord_online": True, "voice_channel": None, "self_stream": False}
    rendered = bot.render_activity_summary(state)
    assert "играет в Deadlock" in rendered and "слушает" not in rendered
    with bot.connect_db() as conn:
        conn.execute("INSERT INTO activity_sessions(kind,label,started_at) VALUES('music','Legacy Track',1)")
        conn.commit()
    bot.init_db()
    with bot.connect_db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM activity_sessions WHERE kind='music'").fetchone()[0] == 0

# The private AI deep link starts a one-to-one chat; group AI remains mention-only.
async def test_ai_deep_link_welcome():
    old_panel = bot.cmd_panel
    calls = []
    async def fake_panel(update, context): calls.append("panel")
    class DMBot:
        async def send_message(self, **kwargs): calls.append(kwargs)
    bot.cmd_panel = fake_panel
    try:
        chat = SimpleNamespace(id=777, type="private")
        context = SimpleNamespace(args=["ai"], bot=DMBot())
        async def reply_text(text, **kwargs): calls.append({"text": text, **kwargs})
        update = SimpleNamespace(effective_chat=chat, effective_message=SimpleNamespace(reply_text=reply_text))
        await bot.cmd_start(update, context)
        assert "PETEK TRACKER" in calls[0]["text"] and calls[1]["chat_id"] == 777
        context.args = []
        await bot.cmd_start(update, context)
        assert "PETEK TRACKER" in calls[2]["text"]
        assert "ИИ на связи" in calls[1]["text"]
    finally:
        bot.cmd_panel = old_panel
asyncio.run(test_ai_deep_link_welcome())
keyboard = bot.panel_keyboard("home")
flat_buttons = [button for row in keyboard.inline_keyboard for button in row]
ai_button = next(button for button in flat_buttons if button.text == "✦ ИИ")
assert ai_button.url == "https://t.me/PetekTrackerBot?start=ai"
assert all("музык" not in button.text.lower() for button in flat_buttons)
assert "start=ai" in source and 'context.args[0].lower() == "ai"' in source
assert 'chat.type in ("group", "supergroup")' in source
assert "PETEK_EXTENDED_ACTIVITY_CONSENT" not in source
assert 'CommandHandler("music"' not in source


# Public match-history reads do not need a paid API key; Ingest wakeups use a
# conservative two-minute floor rather than the old self-imposed seven minutes.
old_key = bot.DEADLOCK_API_KEY
old_setting = bot.get_setting
old_interval = bot.HISTORY_MIN_INTERVAL_SECONDS
try:
    bot.DEADLOCK_API_KEY = ""
    bot.HISTORY_MIN_INTERVAL_SECONDS = 120
    bot.get_setting = lambda key: "1000" if key == "last_history_request_at" else None
    assert bot.history_request_wait_seconds(1060) == 60
    assert bot.history_request_wait_seconds(1120) == 0
finally:
    bot.DEADLOCK_API_KEY = old_key
    bot.get_setting = old_setting
    bot.HISTORY_MIN_INTERVAL_SECONDS = old_interval


def test_match_history_rows_use_end_time_for_display_and_period_filter(tmp_path, monkeypatch):
    """The visible date/time and date-period filter must both use match finish time."""
    from datetime import datetime, timedelta
    db_path = tmp_path / "history-end-time.sqlite3"
    monkeypatch.setattr(bot, "DB_PATH", str(db_path))
    bot.init_db()
    now = datetime.now(bot.LOCAL_TZ)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    # Starts before midnight, but ends today: it belongs in today's list.
    start = int((midnight - timedelta(minutes=20)).timestamp())
    duration = 30 * 60
    with bot.connect_db() as conn:
        conn.execute(
            "INSERT INTO matches(match_id,start_time,outcome,kills,deaths,assists,hero_id,duration) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (987654321, start, 1, 9, 2, 4, 1, duration),
        )
        conn.execute("INSERT INTO hero_cache(hero_id,name,raw_json,updated_at) VALUES(?,?,?,?)",
                     (1, "Abrams", "{}", int(now.timestamp())))
        conn.commit()
    rows, total, _, _ = bot.panel_match_rows(period="day")
    assert total == 1 and len(rows) == 1
    rendered, _, _ = bot.panel_matches_view(period="day")
    end_dt = datetime.fromtimestamp(start + duration, bot.LOCAL_TZ)
    label = bot.panel_match_button_label(rows[0])
    assert end_dt.strftime("%H:%M") in label
    assert "Сегодня" in label
    assert "Abrams" in label and "Победа" in label
    assert "KDA 9/2/4" in label
    assert "987654321" not in label
    assert "30 мин" not in label

# Rating section has real navigation destinations and period-specific win-rate view.
rating_markup = bot.rating_keyboard("home")
rating_callbacks = {b.callback_data for row in rating_markup.inline_keyboard for b in row if b.callback_data}
assert {"panel:ratingprofile", "panel:ratingmatches", "panel:ratingstats:all", "panel:ratingheroes", "panel:ratingrecords", "panel:rating"}.issubset(rating_callbacks)


def test_633_invalid_last_hits():
    assert bot.normalize_last_hits(float('nan')) is None
    assert bot.normalize_last_hits(float('inf')) is None
    assert bot.normalize_last_hits(0) == 0
    assert bot.normalize_last_hits(1500, 600, 1500) is None


async def test_633_rating_immutable_keyboard_and_caption(monkeypatch, tmp_path):
    monkeypatch.setattr(bot, 'DB_PATH', str(tmp_path / 'rating.sqlite'))
    bot.init_db()
    original = bot.InlineKeyboardMarkup
    class ImmutableMarkup:
        def __init__(self, rows): self.inline_keyboard = tuple(tuple(row) for row in rows)
    monkeypatch.setattr(bot, 'InlineKeyboardMarkup', ImmutableMarkup)
    monkeypatch.setattr(bot, 'InputMediaPhoto', lambda **kw: kw)
    settings = {}
    monkeypatch.setattr(bot, 'get_setting', settings.get)
    monkeypatch.setattr(bot, 'set_setting', lambda k,v: settings.__setitem__(k,v))
    calls = []
    class Query:
        data = 'panel:ratingmatches'
        message = SimpleNamespace(chat_id=1,message_id=2,photo=[object()])
        async def answer(self): pass
        async def edit_message_media(self, **kw): calls.append(('media',kw))
        async def edit_message_caption(self, **kw): calls.append(('caption',kw))
    query = Query()
    for _ in range(2):
        await bot.panel_callback(SimpleNamespace(callback_query=query), SimpleNamespace())
    assert [c[0] for c in calls] == ['media','caption']
    assert any(b.callback_data == 'panel:rating' for row in calls[0][1]['reply_markup'].inline_keyboard for b in row)
    assert 'Винрейт: <b>—</b>' in bot.rating_stats_text()
