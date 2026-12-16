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


@pytest.mark.asyncio
async def test_batch_players_and_matches_use_documented_payloads(tmp_path):
    seen = []
    def handler(request):
        seen.append((request.method, request.url.path, request.read()))
        return httpx.Response(200, json={"players": [], "matches": [], "errors": []})
    client = DeadChapsClient("key", str(tmp_path / "db.sqlite"), transport=httpx.MockTransport(handler))
    await client.players(["106448300", "106448300", "123"])
    await client.matches([12345, 12346])
    assert seen[0][0:2] == ("POST", "/api/v1/players")
    assert b'"steam_ids":["106448300","123"]' in seen[0][2]
    assert seen[1][0:2] == ("POST", "/api/v1/matches")
    assert b'"match_ids":["12345","12346"]' in seen[1][2]


@pytest.mark.asyncio
async def test_lobby_and_win_chance_contract(tmp_path):
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"mode":"ranked","players":[],"parties_available":True,
                                         "parties":[],"party_window_days":30,"generated_at":"2026-01-01T00:00:00Z"})
    client = DeadChapsClient("key", str(tmp_path / "db.sqlite"), transport=httpx.MockTransport(handler))
    await client.lobby(team0=[1, 2], team1=[3], mode="standard", match_id=123)
    assert seen[0].url.path == "/api/v1/lobby"
    assert seen[0].url.params["mode"] == "unranked"
    assert seen[0].url.params["team0"] == "1,2"
    assert seen[0].url.params["match"] == "123"
    await client.win_chance({"time_s": 120, "souls": [1000, 900]})
    assert seen[1].url.path == "/api/v1/win-chance"
    with pytest.raises(DeadChapsError):
        await client.win_chance({"time_s": 1})


@pytest.mark.asyncio
async def test_draft_create_read_and_finished_win_chance(tmp_path):
    seen = []
    def handler(request):
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"code":"AB12CD34","status":"waiting"})
    client = DeadChapsClient("key", str(tmp_path / "db.sqlite"), transport=httpx.MockTransport(handler))
    await client.create_draft({"lobby_size":"6v6"})
    await client.draft("AB12CD34")
    await client.match_win_chance(12345)
    assert seen == [
        ("POST", "/api/v1/drafts"),
        ("GET", "/api/v1/drafts/AB12CD34"),
        ("GET", "/api/v1/matches/12345/win-chance"),
    ]


@pytest.mark.asyncio
async def test_non_json_success_is_rejected(tmp_path):
    def handler(request):
        return httpx.Response(200, text="not-json")
    client = DeadChapsClient("key", str(tmp_path / "db.sqlite"), transport=httpx.MockTransport(handler))
    with pytest.raises(DeadChapsError) as err:
        await client.me()
    assert err.value.code == "invalid_json"


def test_invalid_batch_sizes_are_rejected_without_http(tmp_path):
    client = DeadChapsClient("key", str(tmp_path / "db.sqlite"), transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    import asyncio
    with pytest.raises(DeadChapsError):
        asyncio.run(client.players([]))
    with pytest.raises(DeadChapsError):
        asyncio.run(client.matches(list(range(11))))


def test_batch_costs_one_daily_unit_per_id(tmp_path):
    budget = DeadChapsBudget(str(tmp_path / "db.sqlite"), daily_soft_limit=3,
                             daily_hard_limit=5, minute_soft_limit=5,
                             minute_hard_limit=6)
    budget.reserve("single")
    with pytest.raises(BudgetExceeded):
        budget.reserve("batch", daily_units=3)
    snapshot = budget.snapshot()
    assert snapshot.daily_used == 1


@pytest.mark.asyncio
async def test_me_updates_budget_from_authoritative_tier_limits(tmp_path):
    budget = DeadChapsBudget(str(tmp_path / "db.sqlite"))
    def handler(request):
        return httpx.Response(200, json={"tier":"partner", "per_minute":120,
                                         "per_day":20000, "scopes":[],
                                         "remaining":100, "reset_in":30})
    client = DeadChapsClient("key", str(tmp_path / "db.sqlite"),
                             transport=httpx.MockTransport(handler), budget=budget)
    await client.me()
    assert budget.minute_hard_limit == 120
    assert budget.minute_soft_limit == 96
    assert budget.daily_hard_limit == 20000
    assert budget.daily_soft_limit == 16000


def test_response_cache_and_snapshot_are_durable(tmp_path):
    client = DeadChapsClient("key", str(tmp_path / "db.sqlite"))
    client._cache_write('["GET","/players/123",{},{}]', {"steam_id":123},
                        600, "/players/123", "123")
    assert client._cache_read('["GET","/players/123",{},{}]') == {"steam_id":123}
    with client._db() as conn:
        row = conn.execute("SELECT endpoint,entity_id FROM deadchaps_api_snapshots ORDER BY id DESC LIMIT 1").fetchone()
    assert tuple(row) == ("/players/123", "123")
