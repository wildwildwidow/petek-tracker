"""Conservative async DeadChaps API client for Petek Tracker.

Only documented endpoints and scopes are used. The client keeps its own
SQLite rolling-window budget and never logs or persists the API key.
"""
from __future__ import annotations

import asyncio
import os
import json
import sqlite3
import time
from typing import Any
from urllib.parse import quote

import httpx

from deadchaps_budget import DeadChapsBudget, BudgetExceeded

BASE_URL = "https://www.deadchaps.gg/api/v1"


class DeadChapsError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int | None = None,
                 retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.retry_after = retry_after


class DeadChapsClient:
    def __init__(self, api_key: str, database_path: str, *,
                 base_url: str = BASE_URL, timeout: float = 12.0,
                 transport: httpx.AsyncBaseTransport | None = None,
                 budget: DeadChapsBudget | None = None):
        self.api_key = (api_key or "").strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.transport = transport
        self.budget = budget or DeadChapsBudget(
            database_path,
            daily_soft_limit=min(1600, int(os.getenv("DEADCHAPS_DAILY_SOFT_LIMIT", "1600"))),
            daily_hard_limit=min(2000, int(os.getenv("DEADCHAPS_DAILY_HARD_LIMIT", "2000"))),
            minute_soft_limit=min(24, int(os.getenv("DEADCHAPS_MINUTE_SOFT_LIMIT", "24"))),
            minute_hard_limit=min(30, int(os.getenv("DEADCHAPS_MINUTE_HARD_LIMIT", "30"))),
        )
        self.last_rate_limit: dict[str, int | None] = {}
        self._init_storage()

    def _db(self):
        conn = sqlite3.connect(self.budget.database_path, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _init_storage(self):
        with self._db() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS deadchaps_response_cache (
                cache_key TEXT PRIMARY KEY, payload_json TEXT NOT NULL,
                saved_at INTEGER NOT NULL, expires_at INTEGER NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS deadchaps_api_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT, endpoint TEXT NOT NULL,
                entity_id TEXT, payload_json TEXT NOT NULL, saved_at INTEGER NOT NULL)""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_dc_snapshots_entity ON deadchaps_api_snapshots(endpoint, entity_id, saved_at)")

    @staticmethod
    def _cache_ttl(method: str, path: str) -> int:
        if method != "GET":
            return 0
        if path == "/me": return 60
        if path.endswith("/win-chance"): return 86400
        if path.startswith("/drafts/"): return 15
        if path == "/lobby": return 60
        if "/matches/" in path: return 900
        if path.endswith("/matches"): return 180
        if path.startswith("/players/"): return 600
        return 0

    def _cache_read(self, key: str):
        now = int(time.time())
        with self._db() as conn:
            row = conn.execute("SELECT payload_json FROM deadchaps_response_cache WHERE cache_key=? AND expires_at>?", (key, now)).fetchone()
        if not row:
            return None
        try:
            value = json.loads(row[0])
            return value if isinstance(value, dict) else None
        except (TypeError, ValueError):
            return None

    def _cache_write(self, key: str, payload: dict[str, Any], ttl: int, endpoint: str, entity_id: str | None):
        now = int(time.time())
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with self._db() as conn:
            conn.execute("INSERT OR REPLACE INTO deadchaps_response_cache(cache_key,payload_json,saved_at,expires_at) VALUES(?,?,?,?)",
                         (key, encoded, now, now + ttl))
            conn.execute("INSERT INTO deadchaps_api_snapshots(endpoint,entity_id,payload_json,saved_at) VALUES(?,?,?,?)",
                         (endpoint, entity_id, encoded, now))
            conn.execute("DELETE FROM deadchaps_response_cache WHERE expires_at<?", (now,))

    async def _request(self, method: str, path: str, *, params=None, json_body=None,
                       purpose: str = "general", critical: bool = False,
                       daily_units: int = 1) -> dict[str, Any]:
        if not self.api_key:
            raise DeadChapsError("missing_key", "DEADCHAPS_API_KEY не задан.")
        # Keep injected mock transports deterministic; production requests use the durable cache.
        ttl = self._cache_ttl(method, path) if self.transport is None else 0
        cache_key = json.dumps([method.upper(), path, params or {}, json_body or {}], sort_keys=True, separators=(",", ":"))
        if ttl:
            cached = self._cache_read(cache_key)
            if cached is not None:
                self.last_rate_limit["cache_hit"] = 1
                return cached
        self.budget.reserve(purpose, critical=critical, daily_units=daily_units)
        headers = {"X-API-Key": self.api_key, "Accept": "application/json"}
        url = f"{self.base_url}/{path.lstrip('/')}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
                response = await client.request(method, url, headers=headers,
                                                params=params, json=json_body)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise DeadChapsError("network_error", "DeadChaps временно недоступен.") from exc

        limit = response.headers.get("X-RateLimit-Limit")
        remaining = response.headers.get("X-RateLimit-Remaining")
        reset = response.headers.get("X-RateLimit-Reset")
        self.last_rate_limit = {
            "limit": int(limit) if limit and limit.isdigit() else None,
            "remaining": int(remaining) if remaining and remaining.isdigit() else None,
            "reset_in": int(reset) if reset and reset.isdigit() else None,
        }
        try:
            payload = response.json() if response.content else {}
        except ValueError as exc:
            raise DeadChapsError("invalid_json", "DeadChaps вернул некорректный JSON.", response.status_code) from exc
        if response.is_success:
            if not isinstance(payload, dict):
                raise DeadChapsError("invalid_response", "DeadChaps вернул неожиданный формат ответа.", response.status_code)
            entity = path.rsplit("/", 1)[-1] if path.startswith(("/players/", "/matches/", "/drafts/")) else None
            if ttl:
                self._cache_write(cache_key, payload, ttl, path, entity)
            else:
                encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                now = int(time.time())
                with self._db() as conn:
                    conn.execute("INSERT INTO deadchaps_api_snapshots(endpoint,entity_id,payload_json,saved_at) VALUES(?,?,?,?)",
                                 (path, entity, encoded, now))
                    if path == "/matches":
                        for item in payload.get("matches") or []:
                            if isinstance(item, dict) and item.get("match_id") is not None:
                                conn.execute("INSERT INTO deadchaps_api_snapshots(endpoint,entity_id,payload_json,saved_at) VALUES(?,?,?,?)",
                                             (f"/matches/{item['match_id']}", str(item["match_id"]),
                                              json.dumps(item, ensure_ascii=False, separators=(",", ":")), now))
                    elif path == "/players":
                        for item in payload.get("players") or []:
                            if isinstance(item, dict) and item.get("steam_id") is not None:
                                conn.execute("INSERT INTO deadchaps_api_snapshots(endpoint,entity_id,payload_json,saved_at) VALUES(?,?,?,?)",
                                             (f"/players/{item['steam_id']}", str(item["steam_id"]),
                                              json.dumps(item, ensure_ascii=False, separators=(",", ":")), now))
            return payload

        detail = payload.get("detail", {}) if isinstance(payload, dict) else {}
        if isinstance(detail, str):
            detail = {"code": "api_error", "message": detail}
        if not isinstance(detail, dict):
            detail = {}
        code = str(detail.get("code") or ("rate_limited" if response.status_code == 429 else "api_error"))
        message = str(detail.get("message") or f"DeadChaps HTTP {response.status_code}")
        retry_raw = response.headers.get("Retry-After")
        try:
            retry_after = max(1, int(retry_raw)) if retry_raw else None
        except ValueError:
            retry_after = None
        raise DeadChapsError(code, message, response.status_code, retry_after)

    async def me(self) -> dict[str, Any]:
        payload = await self._request("GET", "/me", purpose="key_status", critical=True)
        try:
            self.budget.configure_from_me(
                per_minute=int(payload["per_minute"]),
                per_day=(int(payload["per_day"]) if payload.get("per_day") is not None else None),
            )
        except (KeyError, TypeError, ValueError):
            pass
        return payload

    async def player(self, steam_id: str) -> dict[str, Any]:
        sid = self._positive_id(steam_id, "steam_id")
        return await self._request("GET", f"/players/{quote(sid, safe='')}", purpose="player_profile")

    async def match(self, match_id: str) -> dict[str, Any]:
        mid = self._positive_id(match_id, "match_id")
        return await self._request("GET", f"/matches/{quote(mid, safe='')}", purpose="match_detail")

    @staticmethod
    def _positive_id(value: Any, label: str) -> str:
        raw = str(value).strip()
        if not raw.isdigit() or int(raw) <= 0:
            raise DeadChapsError(f"invalid_{label}", f"Некорректный {label}.")
        return raw

    async def players(self, steam_ids: list[str | int]) -> dict[str, Any]:
        ids = list(dict.fromkeys(str(x).strip() for x in steam_ids if str(x).strip()))
        if not 1 <= len(ids) <= 100:
            raise DeadChapsError("invalid_batch", "POST /players принимает от 1 до 100 Steam ID.")
        if any(not x.isdigit() for x in ids):
            raise DeadChapsError("invalid_steam_id", "Steam ID должен быть числовым.")
        return await self._request("POST", "/players", json_body={"steam_ids": ids},
                                   purpose="players_batch", daily_units=len(ids))

    async def matches(self, match_ids: list[str | int]) -> dict[str, Any]:
        ids = list(dict.fromkeys(str(x).strip() for x in match_ids if str(x).strip()))
        if not 1 <= len(ids) <= 10:
            raise DeadChapsError("invalid_batch", "POST /matches принимает от 1 до 10 match_id.")
        if any(not x.isdigit() or int(x) <= 0 for x in ids):
            raise DeadChapsError("invalid_match_id", "match_id должен быть положительным числом.")
        return await self._request("POST", "/matches", json_body={"match_ids": ids},
                                   purpose="matches_batch", daily_units=len(ids))

    async def player_matches(self, steam_id: str, *, limit: int = 20,
                             mode: str = "all", fields: str = "full") -> dict[str, Any]:
        sid = self._positive_id(steam_id, "steam_id")
        if not 1 <= int(limit) <= 50:
            raise DeadChapsError("invalid_limit", "limit должен быть от 1 до 50.")
        if mode not in {"all", "ranked", "unranked", "brawl", "customs"}:
            raise DeadChapsError("unknown_mode", "Неизвестный режим матчей.")
        if fields not in {"full", "ids"}:
            raise DeadChapsError("unknown_fields", "fields должен быть full или ids.")
        return await self._request("GET", f"/players/{quote(sid, safe='')}/matches",
                                   params={"limit": int(limit), "mode": mode, "fields": fields},
                                   purpose="player_matches")

    async def lobby(self, *, team0: list[str | int] | None = None,
                    team1: list[str | int] | None = None, mode: str = "ranked",
                    match_id: str | int | None = None) -> dict[str, Any]:
        sides = []
        for side in (team0 or [], team1 or []):
            clean = [str(x).strip() for x in side]
            if len(clean) > 6 or any(not x.isdigit() for x in clean):
                raise DeadChapsError("invalid_team", "В каждой команде допускается до 6 числовых Steam ID.")
            sides.append(clean)
        if not any(sides):
            raise DeadChapsError("empty_lobby", "Нужно передать хотя бы одного игрока.")
        if set(sides[0]) & set(sides[1]):
            raise DeadChapsError("player_on_both_teams", "Игрок не может находиться в обеих командах.")
        if mode == "standard":
            mode = "unranked"
        if mode not in {"ranked", "unranked"}:
            raise DeadChapsError("unknown_mode", "Режим lobby должен быть ranked или unranked.")
        params = {"team0": ",".join(sides[0]), "team1": ",".join(sides[1]), "mode": mode}
        if match_id is not None:
            params["match"] = self._positive_id(match_id, "match_id")
        return await self._request("GET", "/lobby", params=params, purpose="lobby")

    async def win_chance(self, state: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(state, dict) or "time_s" not in state or "souls" not in state:
            raise DeadChapsError("invalid_state", "Для Win Chance обязательны time_s и souls.")
        if not isinstance(state["time_s"], (int, float)) or not 0 <= state["time_s"] <= 14400:
            raise DeadChapsError("invalid_state", "time_s должен быть числом от 0 до 14400.")
        if not isinstance(state["souls"], list) or len(state["souls"]) != 2 or any(not isinstance(x, (int, float)) for x in state["souls"]):
            raise DeadChapsError("invalid_state", "souls должен содержать два числовых значения [team0, team1].")
        if "buildings_lost" in state and "objectives_mask" in state:
            raise DeadChapsError("invalid_state", "Передавайте buildings_lost или objectives_mask, но не оба поля.")
        allowed = {"time_s", "souls", "kills", "heroes", "buildings_lost", "objectives_mask"}
        if set(state) - allowed:
            raise DeadChapsError("invalid_state", "Переданы неизвестные поля Win Chance.")
        if state.get("kills") is not None and (not isinstance(state["kills"], list) or len(state["kills"]) != 2 or any(not isinstance(x, (int, float)) or x < 0 or x > 500 for x in state["kills"])):
            raise DeadChapsError("invalid_state", "kills должен содержать два числа от 0 до 500.")
        if state.get("heroes") is not None:
            heroes = state["heroes"]
            if not isinstance(heroes, list) or len(heroes) != 2 or any(not isinstance(side, list) or len(side) > 6 or any(not isinstance(h, int) for h in side) for side in heroes):
                raise DeadChapsError("invalid_state", "heroes должен содержать два списка до 6 целых hero_id.")
        if state.get("objectives_mask") is not None and (not isinstance(state["objectives_mask"], list) or len(state["objectives_mask"]) != 2 or any(not isinstance(x, int) for x in state["objectives_mask"])):
            raise DeadChapsError("invalid_state", "objectives_mask должен содержать два целых значения.")
        buildings = state.get("buildings_lost")
        if buildings is not None:
            if not isinstance(buildings, dict) or set(buildings) - {"guardians", "walkers", "shrines", "patron"}:
                raise DeadChapsError("invalid_state", "Некорректный buildings_lost.")
            for key, maximum in (("guardians", 3), ("walkers", 3), ("shrines", 2), ("patron", 1)):
                values = buildings.get(key)
                if values is not None and (not isinstance(values, list) or len(values) != 2 or any(not isinstance(x, int) or x < 0 or x > maximum for x in values)):
                    raise DeadChapsError("invalid_state", f"buildings_lost.{key} должен содержать два значения от 0 до {maximum}.")
        return await self._request("POST", "/win-chance", json_body=state, purpose="win_chance")

    async def match_win_chance(self, match_id: str | int) -> dict[str, Any]:
        mid = self._positive_id(match_id, "match_id")
        return await self._request("GET", f"/matches/{quote(mid, safe='')}/win-chance",
                                   purpose="match_win_chance")

    async def create_draft(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if payload is not None and not isinstance(payload, dict):
            raise DeadChapsError("invalid_draft", "Параметры драфта должны быть объектом.")
        payload = payload or {}
        allowed = {"team0", "team1", "lobby_size", "time_per_pick", "reserve_time",
                   "bans_per_team", "draft_view", "private", "callback_url"}
        if set(payload) - allowed:
            raise DeadChapsError("invalid_draft", "Переданы неизвестные параметры драфта.")
        for side in ("team0", "team1"):
            team = payload.get(side)
            if team is None:
                continue
            if not isinstance(team, dict) or set(team) - {"name", "steam_ids"}:
                raise DeadChapsError("invalid_draft", f"Некорректные параметры {side}.")
            ids = team.get("steam_ids") or []
            if not isinstance(ids, list) or len(ids) > 6 or any(not str(x).isdigit() for x in ids):
                raise DeadChapsError("invalid_draft", f"{side}.steam_ids: максимум 6 числовых Steam ID.")
            if team.get("name") is not None and (not isinstance(team["name"], str) or len(team["name"]) > 32):
                raise DeadChapsError("invalid_draft", f"{side}.name должен быть строкой до 32 символов.")
        ids0 = {str(x) for x in (payload.get("team0") or {}).get("steam_ids", [])}
        ids1 = {str(x) for x in (payload.get("team1") or {}).get("steam_ids", [])}
        if ids0 & ids1:
            raise DeadChapsError("player_on_both_teams", "Один Steam ID указан в обеих командах.")
        if payload.get("lobby_size") not in (None, "2v2", "3v3", "4v4", "5v5", "6v6"):
            raise DeadChapsError("invalid_draft", "Недопустимый lobby_size.")
        for key, low, high in (("time_per_pick", 10, 300), ("reserve_time", 0, 600), ("bans_per_team", 0, 3)):
            value = payload.get(key)
            if value is not None and (not isinstance(value, int) or not low <= value <= high):
                raise DeadChapsError("invalid_draft", f"{key} должен быть целым числом от {low} до {high}.")
        if payload.get("private") is not None and not isinstance(payload["private"], bool):
            raise DeadChapsError("invalid_draft", "private должен быть boolean.")
        callback = payload.get("callback_url")
        if callback is not None and (not isinstance(callback, str) or not callback.startswith("https://") or len(callback) > 500):
            raise DeadChapsError("invalid_draft", "callback_url должен быть HTTPS URL длиной до 500 символов.")
        if payload.get("draft_view") not in (None, "competitive", "cinematic"):
            raise DeadChapsError("invalid_draft", "Недопустимый draft_view.")
        return await self._request("POST", "/drafts", json_body=payload,
                                   purpose="draft_create", critical=True)

    async def draft(self, code: str) -> dict[str, Any]:
        clean = str(code).strip()
        if not clean or len(clean) > 64 or "/" in clean:
            raise DeadChapsError("invalid_draft_code", "Некорректный код драфта.")
        return await self._request("GET", f"/drafts/{quote(clean, safe='')}",
                                   purpose="draft_read")

    @staticmethod
    def has_scope(me: dict[str, Any], scope: str) -> bool:
        return scope in (me.get("scopes") or [])


def format_player_summary(player: dict[str, Any]) -> str:
    protected = bool(player.get("protected"))
    lines = [f"🎮 <b>{_esc(player.get('username') or 'Игрок')}</b>"]
    if protected:
        lines.append("🔒 Внутриигровые ранг, ладдер и статистика скрыты настройками приватности.")
    else:
        rank = player.get("rank") or {}
        if rank.get("name"):
            lines.append(f"Ранг: <b>{_esc(rank['name'])}</b>")
        ladder = player.get("ladder") or {}
        if ladder.get("region"):
            rp, rt = ladder.get("region_position"), ladder.get("region_total")
            wp, wt = ladder.get("world_position"), ladder.get("world_total")
            lines.append(f"Ладдер: {_esc(ladder['region'])} · регион {rp or '—'}/{rt or '—'} · мир {wp or '—'}/{wt or '—'}")
    modes = player.get("modes") or {}
    mode_order = ("customs",) if protected else ("ranked", "unranked", "brawl", "customs")
    for key in mode_order:
        mode = modes.get(key) or {}
        if mode.get("status") == "ok":
            lines.append(f"{key.title()}: {mode.get('games', 0)} игр · {mode.get('wins', 0)}–{mode.get('losses', 0)} · {mode.get('win_rate', 0):.1f}% WR")
        elif mode.get("status") == "unavailable":
            lines.append(f"{key.title()}: временно недоступно")
    return "\n".join(lines)


def _esc(value: Any) -> str:
    import html
    return html.escape(str(value))


def format_recent_matches(payload: dict[str, Any], *, tz) -> str:
    protected = bool(payload.get("protected"))
    matches = payload.get("matches") or []
    if not matches:
        return "🔒 Игрок отключил отслеживание; доступных custom-матчей пока нет." if protected else "В DeadChaps пока нет доступных матчей для этого игрока."
    lines = ["<b>Последние матчи DeadChaps</b>"]
    if protected:
        lines.append("🔒 Отслеживание отключено: показываются только доступные custom-матчи.")
    for match in matches[:8]:
        stamp = match.get("ended_at") or match.get("start_time")
        when = __import__("datetime").datetime.fromtimestamp(int(stamp), tz).strftime("%d.%m %H:%M") if stamp else "время неизвестно"
        result = "🏆 Победа" if match.get("won") else "💀 Поражение"
        hero = f"герой #{match['hero_id']}" if match.get("hero_id") is not None else "герой —"
        lines.append(f"{when} · {result}\n{_esc(match.get('mode') or 'режим —')} · {hero} · {match.get('kills', '—')}/{match.get('deaths', '—')}/{match.get('assists', '—')}")
    return "\n".join(lines)
