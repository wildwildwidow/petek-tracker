"""Dependency-light smoke tests for Petek Tracker core routing and ID parsing."""
import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]

# Telegram stubs let this smoke test run without contacting Telegram or installing PTB.
tg = types.ModuleType("telegram")
class _Dummy: pass
tg.Update = _Dummy
tg.InlineKeyboardButton = _Dummy
tg.InlineKeyboardMarkup = _Dummy
tg.BotCommand = _Dummy
tg.InputMediaPhoto = _Dummy
err = types.ModuleType("telegram.error")
class BadRequest(Exception): pass
err.BadRequest = BadRequest
ext = types.ModuleType("telegram.ext")
ext.Application = _Dummy
ext.CallbackQueryHandler = _Dummy
ext.CommandHandler = _Dummy
ext.ContextTypes = SimpleNamespace(DEFAULT_TYPE=object)
ext.MessageHandler = _Dummy
ext.filters = SimpleNamespace(Sticker=SimpleNamespace(ALL=object()), PHOTO=object(), Document=SimpleNamespace(IMAGE=object()), TEXT=object(), COMMAND=object())
sys.modules.update({"telegram": tg, "telegram.error": err, "telegram.ext": ext})

spec = importlib.util.spec_from_file_location("petek_bot_smoke", ROOT / "bot.py")
bot = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = bot
spec.loader.exec_module(bot)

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
entity_message = SimpleNamespace(text="позови бота", caption=None, entities=[SimpleNamespace(type="text_mention", user=SimpleNamespace(id=999))], caption_entities=[])
assert bot.message_mentions_bot(entity_message, FakeBot())
assert bot.steam_id_matches("1139961687")
assert bot.steam_id_matches("76561199100227415")
assert not bot.steam_id_matches("123")
assert bot.player_is_petek({"account_id": 1139961687})
assert bot.active_matches_from_payload({"matches": [{"match_id": 1}]}) == [{"match_id": 1}]
for key, asset in bot.PANEL_IMAGES.items():
    assert asset.is_file(), f"Missing panel image: {key} -> {asset}"

# The commands exposed in help must exist in the application registration code.
source = (ROOT / "bot.py").read_text(encoding="utf-8")
for command in ("panel", "help", "setgroup", "ai", "forgetai", "matches", "stats", "career", "weekly", "wr", "activity", "last", "review", "poke", "roast", "radar", "discord", "health"):
    assert f'CommandHandler("{command}"' in source, f"Command not registered: /{command}"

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
    assert len(bot.pending_notifications()) == 1
    bot.mark_match_notified(987654321)
    assert bot.pending_notifications() == []
    assert bot.fetch_recent_matches(1)[0][0] == 987654321

async def test_group_routing():
    bot.GROQ_API_KEY = "smoke-test-key"
    bot.get_setting = lambda key: "-100123" if key == "group_chat_id" else None
    bot.get_ai_history = lambda chat_id: []
    bot.petek_data_context = lambda: "тестовый контекст"
    saved = []
    bot.save_ai_message = lambda *args: saved.append(args)
    calls = []
    async def fake_groq(messages, temperature=0.85):
        calls.append(messages)
        return "ПЕТЕК, я на связи."
    bot.groq_completion = fake_groq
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
    assert "помоги с Deadlock" in calls[0][-1]["content"], "Пустое сообщение после удаления @ должно получить fallback-запрос"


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
    class Sender:
        async def send_message(self, **kwargs): sent.append(kwargs["text"])
    await bot.notify_activity_state(SimpleNamespace(bot=Sender()), source_event="smoke")
    assert len(sent) == 1
    assert sent[0].count("ПЕТЕК") == 1, sent[0]
    assert "ПЕТЕК сейчас играет в Deadlock" in sent[0], sent[0]

asyncio.run(test_group_routing())
asyncio.run(test_activity_message_has_one_subject())
print("OK: mention routing, entity mention, no-mention silence, bare mention response, Steam IDs, active-match payload parsing, one-subject activity notification")
