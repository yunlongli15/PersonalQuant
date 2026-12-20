from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import pandas as pd
import pytest

from scripts.quant.compare_exits import compare_one
from scripts.quant.exit_account import Account, schedule
from scripts.quant.study_exits import summarize, read_panel
from trade_plan.decision import make_plan
from trade_plan.execution import tick
from trade_plan.exit_research import BASE, BY_NAME, RULES, ExitLot, Rule, prepare_path, simulate
from trade_plan.policy import settings


POLICY, COSTS = settings()
DAYS = pd.bdate_range("2024-01-02", periods=23)
SYM = "600000.SH"


def bar(i, px=10., high=None, low=None, close=None, volume=1000., factor=1.):
    return SimpleNamespace(open=px, high=high or px, low=low or px, close=close or px,
                           volume=volume, factor=factor, trade_date=DAYS[i])


def path(*bars):
    quotes = {b.trade_date: b for b in bars}
    return prepare_path(DAYS[1:], quotes)


def outcome(rule, *bars, qty=200, open_only=False):
    entry = bar(1)
    return simulate(BY_NAME[rule], entry, qty, path(entry, *bars), POLICY, COSTS,
                    open_only=open_only)


def test_paired_legacy_outputs_match_exactly():
    quotes = {d: bar(i) for i, d in enumerate(DAYS)}
    quotes[DAYS[2]] = bar(2, low=9.2, high=10.9)
    old = compare_one(SYM, DAYS, quotes, POLICY, COSTS, Counter())
    for a, b in [("dual", BASE), ("stop", "stop4"), ("hold", "hold")]:
        result = simulate(BY_NAME[b], bar(1), 100, prepare_path(DAYS[1:], quotes), POLICY, COSTS)
        assert result["net"] == old["outcomes"][a]["net"]
        assert result["age"] == old["outcomes"][a]["age"]


def test_trailing_uses_previous_close_only_and_never_loosens():
    b2 = bar(2, high=10.9, low=9.98, close=10.5)
    b3 = bar(3, 10.3, high=10.5, low=10.21, close=10.3)
    b4 = bar(4, 10.4, low=10.1)
    result = outcome("trail3", b2, b3, b4)
    assert result["age"] == 3
    assert result["sales"][0]["reason"] == "trail"
    assert result["sales"][0]["price"] == tick(10.5 * .97)


@pytest.mark.parametrize("qty,parts", [(100, [100]), (200, [100, 100]), (300, [100, 200]),
                                      (400, [200, 200])])
def test_profit_tranches_recompute_min_commission(qty, parts):
    result = outcome("split3_6", bar(2, high=10.95), qty=qty)
    assert [s["shares"] for s in result["sales"]] == parts
    fees = tick(COSTS.buy_cost(10 * qty))
    for sale in result["sales"]:
        assert sale["fee"] == tick(COSTS.sell_cost(sale["gross"]))
        fees += sale["fee"]
    assert result["fees"] == pytest.approx(fees)
    if qty == 100:
        assert result == outcome(BASE, bar(2, high=10.95), qty=qty)


def test_open_and_double_touch_ordering():
    gap = outcome("split3_6", bar(2, 10.5, high=10.95, low=9.1))
    assert [s["reason"] for s in gap["sales"]] == ["take", "stop"]
    assert gap["sales"][0]["price"] == 10.5
    both = outcome("split3_6", bar(2, high=10.95, low=9.1))
    assert both["ambiguous"] == 1 and len(both["sales"]) == 1
    assert both["sales"][0]["shares"] == 200
    assert both["sales"][0]["reason"] == "stop"


def test_suspension_blocked_stop_and_recovery():
    result = outcome(BASE, bar(2, 9.), bar(3, volume=0.), bar(4, 9.85))
    assert result["blocked"] == 1
    assert result["age"] == 3 and result["sales"][0]["price"] == 9.85
    assert result["sales"][0]["reason"] == "stop"
    assert outcome(BASE, bar(2, 9.)) is None


def test_intraday_touches_do_not_count_in_open_only_case():
    assert outcome(BASE, bar(2, high=10.9), open_only=True) is None
    assert outcome(BASE, bar(2, high=10.9))["age"] == 1


def test_corporate_action_proxy_does_not_trigger_false_loss():
    result = outcome(BASE, bar(2, 5., factor=2.), bar(3, 5., high=5.4, factor=2.))
    assert result["age"] == 2 and result["net"] >= .03


def test_price_exit_never_implicitly_expires_or_sells_on_purchase():
    entry = bar(1)
    lot = ExitLot(BY_NAME[BASE], entry, 200, POLICY, COSTS)
    latest = path(entry, bar(22))[0]
    assert lot.advance(latest) == [] and lot.remaining == 200
    with pytest.raises(ValueError):
        lot.advance(replace(latest, age=0))
    with pytest.raises(ValueError):
        Rule("bad", 4, 3, second=2)
    with pytest.raises(ValueError):
        make_plan(None, None, None, None, None, None, POLICY, COSTS, rebalance_only=True)


def test_buy_close_waits_until_next_session_and_preserves_partial():
    entry = bar(1, high=10.5, close=10.5)
    lot = ExitLot(BY_NAME["split3_6"], entry, 300, POLICY, COSTS)
    lot.observe_buy_close()
    assert not lot.sales and lot.remaining == 300
    sale = lot.advance(path(entry, bar(2))[0])
    assert sale[0]["shares"] == 100 and lot.remaining == 200
    assert lot.advance(path(entry, bar(3, 10.5))[0]) == []


def test_month_cluster_bootstrap_handles_tiny_samples_and_stays_paired():
    records = []
    for day in pd.date_range("2024-01-01", periods=9, freq="MS"):
        rows = {r.name: dict(net=.01 if r.name == BASE else .02, age=1, fees=2,
                             blocked=0, ambiguous=0, sales=[dict(reason="take")]) for r in RULES}
        records.append(dict(signal=str(day.date()), shares=100, outcomes=rows))
    assert summarize(records[:2])["metrics"]["trail3"]["ci"] is None
    group = summarize(records + records[:3])
    assert (group["months"], group["n"]) == (9, 12)
    assert group["metrics"]["trail3"]["ci"] == pytest.approx([.01, .01])


def test_panel_rejects_incomplete_or_wrong_model(tmp_path):
    p = tmp_path / "research.parquet"
    frame = pd.DataFrame(dict(symbol=[SYM], signal=[DAYS[0]], score=[.1], model_sha256=["a"]))
    frame.to_parquet(p)
    assert len(read_panel(p, {"model_sha256": "a"}, DAYS[:1])) == 1
    for digest, days in [("a", DAYS), ("b", DAYS[:1])]:
        with pytest.raises(ValueError):
            read_panel(p, {"model_sha256": digest}, days)


def test_account_cannot_spend_sale_proceeds_at_same_open():
    account = Account(10., POLICY, COSTS, BY_NAME[BASE])
    account.held[SYM] = ExitLot(BY_NAME[BASE], bar(1), 100, POLICY, COSTS)
    other = "600001.SH"
    plan = dict(rows=[dict(symbol=SYM, shares=100, action="SELL"),
                      dict(symbol=other, shares=100, action="WATCH", entry_low=9.8, entry_high=10.1)],
                regime="双强")
    with pytest.raises(ValueError, match="前收可用现金"):
        account.execute(plan, {other: bar(1)}, {SYM: bar(2, 10.5), other: bar(2)},
                        DAYS[2], {d: i for i, d in enumerate(DAYS)})


def test_risk_only_day_holds_unranked_but_cuts_weak_market():
    a = Account(10000., POLICY, COSTS, BY_NAME[BASE])
    a.held[SYM] = ExitLot(BY_NAME[BASE], bar(1), 100, POLICY, COSTS)
    for breadth, quantity in [(.7, 0), (.2, 100)]:
        plan = a.plan([DAYS[1].date()], DAYS[2].date(),
                      pd.DataFrame({"symbol": ["600001.SH"]}), {SYM: 10.},
                      {"SH": breadth, "SZ": breadth}, False)
        assert len(plan["rows"]) == 1 and plan["rows"][0]["shares"] == quantity


def test_cash_reconciliation_detects_tampered_fee():
    a = Account(10000., POLICY, COSTS, BY_NAME[BASE])
    days = {d: i for i, d in enumerate(DAYS)}
    plan = dict(rows=[dict(symbol=SYM, shares=200, action="WATCH",
                           entry_low=9.8, entry_high=10.1)], regime="双强")
    a.execute(plan, {SYM: bar(0)}, {SYM: bar(1)}, DAYS[1], days)
    plan["rows"] = [dict(symbol=SYM, shares=0, action="HOLD")]
    a.execute(plan, {SYM: bar(1)}, {SYM: bar(2, 10.6)}, DAYS[2], days)
    a.reconcile()
    assert not a.held and a.cash > 10000.
    a.events[-1]["fee"] += .01
    with pytest.raises(ValueError, match="对账失败"):
        a.reconcile()


def test_schedule_does_not_use_partial_final_month():
    days = pd.bdate_range("2024-01-01", "2024-03-31")
    selected = {k: [day for i, day in enumerate(days[:-1]) if schedule(days, i)[k]]
                for k in ("M", "day1", "day5", "day10", "day15")}
    for dates in selected.values():
        assert [d.month for d in dates] == [1, 2]
    assert selected["day5"][0] == days[4]
    assert selected["M"][0] == pd.Timestamp("2024-01-31")
