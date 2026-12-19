"""Paired exit diagnostics keep identical entry prices and trading dates."""
from collections import Counter
from types import SimpleNamespace

import pandas as pd

from scripts.quant.compare_exits import compare_one
from trade_plan.policy import settings


def bar(opening=10., high=10., low=10., close=10.):
    return SimpleNamespace(open=opening, high=high, low=low, close=close,
                           factor=1., volume=1000.)


def compare(**changes):
    sessions = pd.bdate_range("2024-01-02", periods=22)
    bars = {day: changes.get(f"d{i}", bar()) for i, day in enumerate(sessions)}
    stats = Counter()
    result = compare_one("600000.SH", sessions, bars, *settings(), stats)
    return result, stats


def test_buy_day_extremes_are_not_executable():
    pair, stats = compare(d1=bar(high=10.8, low=9.1), d2=bar(high=10.8))
    outcomes = pair["outcomes"]
    assert outcomes["dual"]["age"] == 1
    assert outcomes["dual"]["reason"] == "win"
    assert outcomes["dual"]["net"] >= 0.03
    assert outcomes["stop"] == outcomes["hold"]
    assert outcomes["hold"]["age"] == 20
    assert outcomes["hold"]["net"] < 0  # unchanged price, round-trip costs
    assert stats["ambiguous"] == 0


def test_ambiguous_bar_uses_stop_first():
    pair, stats = compare(d2=bar(high=10.8, low=9.1))
    outcomes = pair["outcomes"]
    assert outcomes["dual"] == outcomes["stop"]
    assert outcomes["dual"]["reason"] == "loss"
    assert outcomes["dual"]["net"] <= -0.04
    assert stats["ambiguous"] == 1


def test_limit_down_defers_sale_even_if_price_recovers():
    pair, _ = compare(d2=bar(9., 9., 9., 9.), d3=bar(9.8, 9.8, 9.8, 9.8))
    outcome = pair["outcomes"]["dual"]
    assert (outcome["age"], outcome["price"], outcome["reason"]) == (2, 9.8, "loss")


def test_gap_cannot_be_filled_by_intraday_pullback():
    pair, stats = compare(d1=bar(10.2, 10.2))
    assert pair is None
    assert stats["entered"] == 0
    assert stats["开盘或当前报价越界，当日放弃"] == 1
