import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from deadchaps_budget import DeadChapsBudget, BudgetExceeded


def test_soft_budget_preserves_critical_daily_reserve(tmp_path):
    now = [1_800_000_000]
    budget = DeadChapsBudget(str(tmp_path / "usage.sqlite"), daily_soft_limit=2,
                             daily_hard_limit=4, minute_soft_limit=3,
                             minute_hard_limit=4, clock=lambda: now[0])
    budget.reserve("history")
    budget.reserve("history")
    with pytest.raises(BudgetExceeded):
        budget.reserve("history")
    snap = budget.reserve("recovery", critical=True)
    assert snap.daily_used == 3
    snap = budget.reserve("recovery", critical=True)
    assert snap.daily_used == 4
    with pytest.raises(BudgetExceeded):
        budget.reserve("recovery", critical=True)


def test_minute_budget_and_retry_after(tmp_path):
    now = [1_800_000_000]
    budget = DeadChapsBudget(str(tmp_path / "usage.sqlite"), daily_soft_limit=20,
                             daily_hard_limit=30, minute_soft_limit=2,
                             minute_hard_limit=3, clock=lambda: now[0])
    budget.reserve()
    budget.reserve()
    with pytest.raises(BudgetExceeded) as error:
        budget.reserve()
    assert error.value.retry_after == 60
    now[0] += 61
    assert budget.reserve().minute_used == 1


def test_restart_persists_usage(tmp_path):
    path = str(tmp_path / "usage.sqlite")
    now = lambda: 1_800_000_000
    DeadChapsBudget(path, daily_soft_limit=2, daily_hard_limit=3, clock=now).reserve("profile")
    assert DeadChapsBudget(path, daily_soft_limit=2, daily_hard_limit=3, clock=now).snapshot().daily_used == 1
