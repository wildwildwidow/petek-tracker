import sys
from pathlib import Path
import pytest
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deadchaps_client import DeadChapsClient, DeadChapsError, format_player_summary
from deadchaps_budget import DeadChapsBudget, BudgetExceeded


@pytest.mark.asyncio
async def test_me_uses_documented_header_and_path(tmp_path):
    seen = {}
    def handler(request):
        seen['path'] = request.url.path
        seen['key'] = request.headers.get('X-API-Key')
        return httpx.Response(200, json={"tier":"basic", "scopes":["players.profile"], "remaining":10, "reset_in":20})
    client = DeadChapsClient("secret-value", str(tmp_path / "db.sqlite"), transport=httpx.MockTransport(handler))
    result = await client.me()
    assert seen == {"path":"/api/v1/me", "key":"secret-value"}
    assert result["tier"] == "basic"
    assert client.has_scope(result, "players.profile")


@pytest.mark.asyncio
async def test_scope_error_is_machine_readable(tmp_path):
    def handler(request):
        return httpx.Response(403, json={"detail":{"code":"scope_denied", "message":"missing scope"}})
    client = DeadChapsClient("key", str(tmp_path / "db.sqlite"), transport=httpx.MockTransport(handler))
    with pytest.raises(DeadChapsError) as err:
        await client.player("106448300")
    assert err.value.code == "scope_denied"
    assert err.value.status_code == 403


@pytest.mark.asyncio
async def test_rate_limit_retry_after_is_exposed(tmp_path):
    def handler(request):
        return httpx.Response(429, headers={"Retry-After":"17"}, json={"detail":{"code":"rate_limited", "message":"slow down"}})
    client = DeadChapsClient("key", str(tmp_path / "db.sqlite"), transport=httpx.MockTransport(handler))
    with pytest.raises(DeadChapsError) as err:
        await client.me()
    assert err.value.code == "rate_limited"
    assert err.value.retry_after == 17


def test_protected_player_does_not_expose_in_game_data():
    text = format_player_summary({"protected": True, "username":"Petek", "rank":None, "ladder":None, "modes":{}})
    assert "скрыты" in text
    assert "Petek" in text
    assert "Ранг:" not in text


def test_budget_is_applied_before_each_request(tmp_path):
    now = [1_800_000_000]
    budget = DeadChapsBudget(str(tmp_path / "db.sqlite"), daily_soft_limit=1,
                             daily_hard_limit=2, minute_soft_limit=1,
                             minute_hard_limit=2, clock=lambda: now[0])
    def handler(request):
        return httpx.Response(200, json={"tier":"basic", "scopes":[]})
    client = DeadChapsClient("key", str(tmp_path / "db.sqlite"), transport=httpx.MockTransport(handler), budget=budget)
    # First request succeeds; second is stopped locally before transport.
    import asyncio
    asyncio.run(client.player("106448300"))
    with pytest.raises(BudgetExceeded):
        asyncio.run(client.player("106448300"))


def test_protected_player_keeps_customs_stats_visible():
    from deadchaps_client import format_player_summary
    text = format_player_summary({"protected": True, "username":"Petek", "modes": {
        "customs": {"status":"ok", "games":3, "wins":2, "losses":1, "win_rate":66.7},
        "ranked": {"status":"protected"}
    }})
    assert "Customs: 3 игр" in text
    assert "Ranked:" not in text
