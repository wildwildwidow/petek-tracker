"""Conservative async DeadChaps API client for Petek Tracker.

Only documented endpoints and scopes are used. The client keeps its own
SQLite rolling-window budget and never logs or persists the API key.
"""
from __future__ import annotations

import asyncio
import os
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
            daily_soft_limit=int(os.getenv("DEADCHAPS_DAILY_SOFT_LIMIT", "1500")),
            daily_hard_limit=int(os.getenv("DEADCHAPS_DAILY_HARD_LIMIT", "2000")),
            minute_soft_limit=int(os.getenv("DEADCHAPS_MINUTE_SOFT_LIMIT", "20")),
            minute_hard_limit=int(os.getenv("DEADCHAPS_MINUTE_HARD_LIMIT", "30")),
        )
        self.last_rate_limit: dict[str, int | None] = {}

    async def _request(self, method: str, path: str, *, params=None, json_body=None,
                       purpose: str = "general", critical: bool = False) -> dict[str, Any]:
        if not self.api_key:
            raise DeadChapsError("missing_key", "DEADCHAPS_API_KEY не задан.")
        self.budget.reserve(purpose, critical=critical)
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
        except ValueError:
            payload = {}
        if response.is_success:
            if not isinstance(payload, dict):
                raise DeadChapsError("invalid_response", "DeadChaps вернул неожиданный формат ответа.", response.status_code)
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
        return await self._request("GET", "/me", purpose="key_status")

    async def player(self, steam_id: str) -> dict[str, Any]:
        sid = quote(str(steam_id).strip(), safe="")
        return await self._request("GET", f"/players/{sid}", purpose="player_profile")

    async def player_matches(self, steam_id: str) -> dict[str, Any]:
        sid = quote(str(steam_id).strip(), safe="")
        return await self._request("GET", f"/players/{sid}/matches", purpose="player_matches")

    async def match(self, match_id: str) -> dict[str, Any]:
        mid = quote(str(match_id).strip(), safe="")
        return await self._request("GET", f"/matches/{mid}", purpose="match_detail")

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
