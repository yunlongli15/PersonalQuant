from dataclasses import replace
from datetime import date

import pandas as pd
import pytest

from scripts.quant.study_rebalance import Trial, assess
from scripts.quant.rebalance_controls import permute
from scripts.quant.rebalance_paper import bars, new_books, progress, restore, settle
from trade_plan.decision import make_plan
from trade_plan.policy import Position, generate_target_weight_position, settings
from trade_plan.rebalance_research import BY_PROFILE, PHASES, Profile, decision, flags, orders

POLICY, COSTS = settings()
STRONG = {"SH": .6, "SZ": .8}
SYMS = [f"60000{i}.SH" for i in range(4)]


def test_rejection_does_not_refund_a_scheduled_sale():
    day = date(2026, 12, 17)
    policy = replace(POLICY, top_k=3, rank_buffer=0, max_weight=.25)
    positions = {SYMS[-1]: Position(300, 10., day, 300)}
    prices = dict.fromkeys(SYMS, 10.)
    prices[SYMS[0]] = 40.
    signals = pd.DataFrame(dict(symbol=SYMS, name=SYMS, prediction=[1.] * 4,
                                raw_rank=range(1, 5)))
    plan = make_plan(day, date(2026, 12, 18), signals, ([day], prices, STRONG, {}),
                     27000., positions, policy, COSTS, replay=True, rebalance_only=True)
    assert [(r["symbol"], r["action"], r["shares"]) for r in plan["rows"]] == [
        (SYMS[-1], "SELL", 300), (SYMS[1], "WATCH", 200), (SYMS[2], "WATCH", 200)]
    assert plan["total_buy_value"] + 3000 <= plan["capital"] * policy.turnover
    assert plan["excluded"][0]["symbol"] == SYMS[0]


def test_keep_override_does_not_supersede_caps():
    with pytest.raises(ValueError):
        generate_target_weight_position({}, {}, POLICY, .8, retained={"missing"})
    targets = generate_target_weight_position({}, {"a": .1}, POLICY, 0, retained={"a"})
    assert targets == {"a": 0}


def test_streak_reset_and_market_controls_between_reviews():
    s = SYMS[0]
    def call(n, *, present=False, active=True, market=STRONG):
        return decision(BY_PROFILE["wait3"], POLICY, COSTS, 9000., {s: 1000.},
                        [(s, 1., 9.8, 10.1)] if present else [], market, set(), {s: n},
                        buy_day=active, week_end=False)
    assert call(1)[0]["rows"][0]["action"] == "HOLD"
    assert call(2, present=True)[1] == {s: 0}
    assert call(2, active=False)[0]["rows"][0]["action"] == "HOLD"
    assert call(2)[0]["rows"][0]["action"] == "SELL"
    weak = call(0, active=False, market={"SH": .2, "SZ": .1})[0]
    assert orders(weak, {s: 100})["rows"][0]["shares"] == 100


def test_positive_score_confirmation_and_minimum_order():
    ranking = [(s, 1., 9.8, 10.1) for s in SYMS]
    plan, _ = decision(BY_PROFILE["confirm"], POLICY, COSTS, 30000., {}, ranking,
                       STRONG, {SYMS[1]}, {}, buy_day=True, week_end=False)
    assert [r["symbol"] for r in plan["rows"]] == [SYMS[1]]
    plan, _ = decision(Profile("x", min_ticket=5000), POLICY, COSTS, 30000., {}, ranking,
                       STRONG, set(), {}, buy_day=True, week_end=False)
    assert not plan["rows"]


def test_calendar_uses_sessions_and_does_not_fake_month_end():
    dates = pd.DatetimeIndex(["2026-09-28", "2026-09-29", "2026-09-30",
                              "2026-10-08", "2026-10-09", "2026-10-12"])
    assert "m-2" in flags(dates, 0)
    assert {"M", "W-FRI", "d15"} <= flags(dates, 2)
    assert "d1" in flags(dates, 3)
    assert not {"M", "m-1", "m-2"} & flags(dates, 4)


def test_later_gains_cannot_rescue_screen():
    results = {p + "/base": {"metrics": {
        "2024": {"net": .01}, "2025": {"net": -.01}, "2026": {"net": 1.},
        "history": {"net": .01, "max_drawdown": -.02, "entry_dates": 10},
    }} for p in PHASES["week"]}
    for t in results.values():
        t["metrics"]["history"]["fees"] = 5.
    assert not assess(results, "week", "base")["acceptable"]


def test_omission_only_removes_new_entries(monkeypatch):
    from scripts.quant.exit_account import Account
    day = pd.Timestamp("2026-12-18")
    plan = {"rows": [{"action": "SELL", "symbol": "old"}] +
                    [{"action": "WATCH", "symbol": s} for s in SYMS]}
    seen = []
    monkeypatch.setattr(Account, "execute", lambda self, p, *_: seen.extend(p["rows"]))
    for j in range(5):
        Trial(66000, POLICY, COSTS, BY_PROFILE["base"], "daily", omit=j).execute(
            plan, {}, {}, day, {})
    assert [r["symbol"] for r in seen].count("old") == 5
    assert all([r["symbol"] for r in seen].count(s) == 4 for s in SYMS)
    assert len(plan["rows"]) == 5


def test_random_control_keeps_bands_with_their_own_names():
    rows = [(s, 10-i, 9+i, 10+i) for i, s in enumerate(SYMS)]
    shuffled = permute(rows, 1200, "test", 20)
    assert [r[1] for r in shuffled] == [10, 9, 8]
    assert {r[0]: r[2:] for r in shuffled} == {r[0]: r[2:] for r in rows[:3]}
    assert shuffled == permute(rows, 1200, "test", 20)


def test_monthly_plan_between_dates_has_no_discretionary_sales_or_entries():
    day = date(2026, 12, 17)
    marks = dict.fromkeys(SYMS, 10.)
    positions = {SYMS[-1]: Position(300, 10., day, 300)}
    signals = pd.DataFrame(dict(symbol=SYMS[:3], name=SYMS[:3], prediction=[1.] * 3,
                                raw_rank=range(1, 4)))
    def actions(market, price):
        marks[SYMS[-1]] = price
        plan = make_plan(day, date(2026, 12, 18), signals, ([day], marks, market, {}),
                         27000., positions, POLICY, COSTS, replay=True, rotate=False)
        return [(r["action"], r["exit_reason"]) for r in plan["rows"]]
    assert actions(STRONG, 10.) == [("HOLD", None)]
    assert actions(STRONG, 9.) == [("SELL", "止损")]
    assert actions({"SH": .1, "SZ": .1}, 10.) == [("SELL", "排名或市场仓位退出")]


def test_forward_records_reproduce_cash_and_reject_gaps_or_rewrites():
    books = new_books(three=True)
    symbol = SYMS[0]
    plan = dict(regime="双强", rows=[dict(action="WATCH", symbol=symbol, shares=300,
                                        entry_low=9.8, entry_high=10.1)])
    record = dict(as_of="2026-12-18", execution_day="2026-12-21", contract={},
                  plans={"daily/three45": plan}, simulation=True,
                  bars={symbol: dict(open=10., high=10., low=10., close=10., factor=1., volume=1000.)})
    second = dict(record, as_of="2026-12-21", execution_day="2026-12-22")
    indices = {pd.Timestamp(r["as_of"]): i for i, r in enumerate((record, second))}
    day = pd.Timestamp(second["as_of"])
    second["settled"] = settle(books, record, bars(second), day, indices)
    restored = new_books(three=True)
    restore(restored, [record, second], {})
    assert restored["daily/three45"].held[symbol].remaining == 300
    assert restored["daily/three45"].cash < 63000
    with pytest.raises(ValueError, match="缺日"):
        restore(new_books(True), [record, dict(second, as_of="2026-12-22")], {})
    with pytest.raises(ValueError, match="复算"):
        restore(new_books(True), [record, dict(second, settled={})], {})


def test_progress_counts_completed_positions_only_and_includes_initial_cash():
    def observation(qty, side, equity):
        return {"settled": {"k": {"day": dict(equity=equity, fees=5.),
                                   "fills": [dict(side=side, symbol="s", shares=qty)]}}}
    rows = [{"contract": {"accounts": {"k": {"capital": 10000.}}}},
            observation(300, "buy", 9900), observation(100, "sell", 10100)]
    assert progress(rows, "k")["closed"] == 0
    stats = progress(rows + [observation(200, "sell", 10200)], "k")
    assert stats["closed"] == 1 and stats["sessions"] == 3 and not stats["review_due"]
    assert stats["drawdown"] == pytest.approx(-.01)
    assert stats["net"] == pytest.approx(.02)
    assert stats["fees"] == 15
