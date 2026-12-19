from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

from news.screening import evidence, fetch_press
from personal_quant.strategy.windows import load_training_config, mature_dates, validate_windows
from trade_plan import desk, snapshot
from trade_plan.decision import make_plan
from trade_plan.execution import affordable, blocked, check_entry, exit_signal, review, thresholds
from trade_plan.policy import Position, exposure, generate_target_weight_position, settings
from trade_plan.replay import execute

P, C = settings()
D = date(2026, 9, 30)
T = date(2026, 10, 8)
A, B = "600000.SH", "000001.SZ"
NOW = datetime(2026, 10, 8, 9, 32)
Q = dict(name="示例", open=10., price=10., prev_close=10., lower=9., upper=11.,
         time=NOW.isoformat(), volume=500., suspended=False)
BAR = dict(open=10., low=9.2, high=10.8, close=10., volume=1000.)
SIGNALS = pd.DataFrame([
    ("688000.SH", "受限", 0.09, 1), ("600001.SH", "*ST示例", .08, 2),
    (A, "示例", .06, 3), (B, "示例乙", .04, 4)
], columns=["symbol", "name", "prediction", "raw_rank"])
INPUTS = ([D], {A: 10., B: 12.}, {"SH": .6, "SZ": .7}, {})


def make(positions=None, cash=30000., inputs=INPUTS, replay=True, **kw):
    return make_plan(D, T, SIGNALS, inputs, cash, positions or {}, P, C, replay=replay, **kw)


def test_session_and_expiry():
    assert snapshot.next_session(D) == T
    with pytest.raises(ValueError, match="休市表"):
        snapshot.next_session(date(2026, 12, 31))
    with pytest.raises(ValueError, match="过期"):
        desk.check_clock(D, T, datetime(2026, 10, 9))
    with pytest.raises(ValueError, match="重新选股"):
        desk.check_clock(D, T, NOW)
    with pytest.raises(ValueError, match="未收盘"):
        desk.check_clock(D, T, datetime(2026, 9, 30, 14))


def test_qlib_yaml_rejects_handler_or_processor_leak_before_fit():
    cfg = load_training_config(Path("config/workflow_config_lightgbm_Alpha158.yaml"))
    kw = cfg["task"]["dataset"]["kwargs"]
    kw["handler"]["kwargs"]["infer_processors"] = [
        {"class": "ZScoreNorm", "kwargs": {"fit_end_time": "2019-01-01"}}]
    with pytest.raises(ValueError, match="fit_end_time"):
        validate_windows(cfg)
    kw["handler"]["kwargs"]["infer_processors"] = []
    kw["handler"]["kwargs"]["fit_end_time"] = "2014-12-30"
    from personal_quant.strategy.qlib_dataset import CheckedDataset
    with pytest.raises(ValueError, match="fit_end_time"):
        CheckedDataset(**kw)


def test_future_return_uses_trading_sessions_not_calendar_days():
    days = [D, T, date(2026, 10, 9)]
    assert mature_dates(days, T, 1, days) == [D]
    assert mature_dates(days, T, 2, days) == []


def test_qlib_signal_baseline_embargoes_its_own_label(monkeypatch):
    from personal_quant.strategy import qlib_dataset
    from types import SimpleNamespace

    cfg = load_training_config(Path("config/workflow_config_lightgbm_Alpha158.yaml"))
    kw = cfg["task"]["dataset"]["kwargs"]
    days = pd.DatetimeIndex([D, T, date(2026, 10, 9)])
    monkeypatch.setattr(qlib_dataset, "D", SimpleNamespace(calendar=lambda **kw: days))
    safe = qlib_dataset.baseline_segments(**kw)
    assert safe["train"][1] == safe["valid"][1] == days[0]
    assert safe["test"] == kw["segments"]["test"]
    assert kw["segments"]["train"][1] == date(2014, 12, 31)
    kw["handler"]["kwargs"]["label"][0][0] = "Ref($close, -20)"
    with pytest.raises(ValueError, match="标签"):
        qlib_dataset.baseline_segments(**kw)


def test_signal_cache_rejects_mixed_dates(monkeypatch, tmp_path):
    path = tmp_path / "file.parquet"
    SIGNALS.assign(signal_date=[D, D, D, T]).to_parquet(path)
    monkeypatch.setattr(snapshot.signals, "signal_path", lambda d: path)
    with pytest.raises(ValueError, match="信号日"):
        snapshot.read_signals(D)


def test_weighting_continuity_and_gross_turnover():
    p = replace(P, top_k=2, rank_buffer=1, max_weight=.5)
    weights = generate_target_weight_position({A: 2., B: 1.}, {}, p, .8)
    assert weights[A] == pytest.approx(2 * weights[B])
    assert sum(weights.values()) == pytest.approx(.30)
    cur = {A: .12, "other": .22}
    weights = generate_target_weight_position({B: 3., "C": 2., A: 1.}, cur, p, .8)
    assert weights[A] == .12 and weights["other"] == 0
    assert sum(abs(weights[s] - cur.get(s, 0)) for s in weights) <= p.turnover + 1e-9


@pytest.mark.parametrize("breadth,cap", [
    ({"SH": .2, "SZ": .35}, 0.), ({"SH": .2, "SZ": .6}, .4),
    ({"SH": .5, "SZ": .9}, .85), ({}, 0.),
])
def test_market_cap(breadth, cap):
    assert exposure(breadth, P)[1] == cap


def test_board_st_veto_and_cash_including_minimum():
    plan = make(veto={B: "个人排除"})
    assert [r["symbol"] for r in plan["rows"]] == [A]
    r = plan["rows"][0]
    assert r["shares"] % 100 == 0
    assert r["shares"] * r["entry_high"] + r["fee"] <= plan["capital"] * P.max_weight
    assert plan["remaining_cash"] >= 0
    assert affordable(1015., 10.10, C) == 0
    assert affordable(1016., 10.10, C) == 100


def test_missing_news_never_means_clean():
    assert not make(replay=False)["rows"]
    assert not make(replay=False, media={A: {"status": "OK", "items": []}},
                    source_issues={"SH": "缺公告"})["rows"]


def test_news_pit_and_negative_title():
    now = datetime(2026, 9, 30, 21)
    item = dict(symbol=A, source="sse", published_at="2026-09-30T19:00",
                fetched_at="2026-09-30T19:01", title="关于可能被实施退市风险警示的公告")
    assert A in evidence([item], now, 7)
    assert not evidence([dict(item, fetched_at="2026-10-01")], now, 7)
    assert not evidence([dict(item, published_at="2026-10-01")], now, 7)
    assert not evidence([dict(item, time_known=False)], now, 7)
    media = {A: {"status": "OK", "items": [item]}}
    plan = make(replay=False, media=media)
    assert not plan["rows"] and A in plan["hits"]


def test_media_empty_is_unknown():
    class Fake:
        def fetch(self, symbol):
            return []
    assert fetch_press([A], Fake())[A]["status"] != "OK"


@pytest.mark.parametrize("op,price", [(10.11, 10.), (9.79, 10.), (10., 10.2)])
def test_no_intraday_catchup(op, price):
    row = make()["rows"][0]
    assert check_entry(row, op, price, 9., 11., 100, False)
    assert review(row, dict(Q, open=op, price=price), NOW, str(T), True, "")[0] == "放弃"


@pytest.mark.parametrize("side,price,vol,paused", [
    ("BUY", 11., 1., False), ("SELL", 9., 1., False),
    ("BUY", 10., 0, False), ("SELL", 10., 1., True),
    ("BUY", float("nan"), 500, False), ("SELL", 10., 500, None),
])
def test_no_trade(side, price, vol, paused):
    assert blocked(side, price, 9., 11., vol, paused)


def test_live_requires_manual_confirmation_fresh_quote_and_window():
    row = make()["rows"][0]
    def run(q=Q, now=NOW, confirmed=True):
        return review(row, q, now, str(T), confirmed, "")[0]
    assert run() == "可复核买入"
    assert run(confirmed=False) == "放弃"
    assert run(dict(Q, time="2026-10-08T09:30:00")) == "跳过"
    assert run(dict(Q, name="*ST示例")) == "放弃"
    assert run(dict(Q, prev_close=9.99)) == "放弃"
    later = NOW + timedelta(minutes=4)
    assert run(dict(Q, time=later.isoformat()), later) == "放弃"


def test_net_profit_threshold_and_time_exit():
    pos = Position(100, 10., D, 100)
    tp, sl = thresholds(pos, P, C)
    assert tp > 10.30
    assert tp * 100 - C.sell_cost(tp * 100) >= 1030
    assert sl * 100 - C.sell_cost(sl * 100) <= 960
    sessions = [D + timedelta(days=i - 9) for i in range(10)]
    plan = make_plan(D, T, SIGNALS, (sessions, *INPUTS[1:]), 30000.,
                     {A: replace(pos, bought=sessions[0])}, replace(P, max_sessions=10), C,
                     replay=True)
    assert plan["rows"][0]["exit_reason"] == "到期"


def test_optional_time_exit_is_independent_of_price():
    indefinite = replace(P, max_sessions=None)
    assert exit_signal(10., 10.4, 9.6, 200, indefinite) is None
    for p in (indefinite, replace(P, max_sessions=10)):
        assert exit_signal(10.4, 10.4, 9.6, 1, p) == "止盈"
        assert exit_signal(9.6, 10.4, 9.6, 1, p) == "止损"
    with pytest.raises(ValueError):
        replace(P, max_sessions=0)


@pytest.mark.parametrize("price,reason", [(9., "止损"), (10.5, "止盈")])
def test_live_trigger_survives_a_price_reversal_and_partial_fill(monkeypatch, tmp_path, price, reason):
    from contextlib import nullcontext
    from news import screening
    from pipeline import signals

    pos = Position(200, 10., D, 200)
    plan = make({A: pos})
    plan.update(replay=False, simulation=False, account={}, generated_at="2026-09-30T21:00",
                model_sha256="model", signal_at="signal")
    monkeypatch.setattr(desk, "ROOT", tmp_path)
    monkeypatch.setattr(snapshot, "now_cn", lambda: NOW)
    monkeypatch.setattr(snapshot, "reader", lambda: nullcontext(None))
    monkeypatch.setattr(snapshot, "source_issues", lambda d: {})
    monkeypatch.setattr(screening, "official", lambda *a: {})
    monkeypatch.setattr(signals, "save_portfolio_state", lambda *a: None)
    monkeypatch.setattr(signals, "strategy_spec", lambda: {"model_sha256": "model"})
    monkeypatch.setattr(signals, "signals_state", lambda: {
        "strategy": signals.PRODUCTION_STRATEGY, "as_of": str(D), "computed_at": "signal"})
    desk.publish(plan)
    for bad in [dict(Q, price=price, time="2026-10-08T09:00"),
                dict(Q, price=price, suspended=True), dict(Q, price=price, prev_close=8.)]:
        assert desk.check_quote(A, bad, True, "")["quantity"] == 0
        assert desk.pending_exits({A: pos}) == {}
    first = desk.check_quote(A, dict(Q, price=price), True, "")
    assert first["quantity"] == (0 if price == 9. else 200)
    assert desk.current()["rows"][0]["exit_reason"] == reason
    retry = desk.check_quote(A, Q, True, "")
    assert (retry["reason"], retry["quantity"]) == (reason, 200)
    rest = {A: replace(pos, shares=100, sellable=100)}
    row = make(rest, pending=desk.pending_exits(rest))["rows"][0]
    assert (row["shares"], row["exit_reason"]) == (100, reason)
    assert desk.pending_exits({A: replace(pos, bought=T)}) == {}


def test_replay_buy_locks_and_gap_does_not_fill_on_later_low():
    plan = make()
    cash, positions, _, events = execute(plan, {A: BAR, B: dict(BAR, open=12.3, high=13.)},
                                         30000, {}, {}, P, C)
    assert 0 < cash < 30000 and set(positions) == {A}
    assert positions[A].sellable == 0 and positions[A].cost > 10
    assert events[1]["status"] == "跳过"


def test_blocked_exit_stays_pending_and_stop_wins_ambiguous_bar():
    pos = {A: Position(100, 10., D, 100)}
    plan = make(pos, veto={B: "跳过"})
    _, left, pending, events = execute(plan, {A: dict(BAR, open=9., low=9.)}, 30000, pos, {}, P, C)
    assert left == pos and pending[A] == "止损" and events[0]["status"] == "跳过"
    _, left, _, events = execute(plan, {A: BAR}, 30000, pos, {}, P, C)
    assert not left and events[0]["reason"] == "止损"
    _, left, _, events = execute(plan, {A: BAR}, 30000, {A: replace(pos[A], bought=T)}, {}, P, C)
    assert A in left and events[0]["status"] == "跳过"


def test_render_and_quote_form_have_no_external_actions():
    from webapp.pages import trade_plan_page
    plan = make({A: Position(100, 10., D, 100)})
    html = trade_plan_page(dict(plan, available=True, generated_at="2026-09-30T20:00",
                                signal_date=str(D), signal_version="example"))
    assert "复核当日报价" in html and "先核对持仓" in html and "上限" in html
    assert 'action="http' not in html


def test_account_to_review_keeps_cancelled_name_out(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from news import screening
    from pipeline import signals
    from webapp import services
    from webapp.app import app
    from fastapi.testclient import TestClient

    class Query:
        def execute(self, *args):
            return self

        def fetchone(self):
            return (D,)

        def fetchall(self):
            return [(D,)]

    clock = [datetime(2026, 9, 30, 20)]
    monkeypatch.setattr(desk, "ROOT", tmp_path)
    monkeypatch.setattr(snapshot, "now_cn", lambda: clock[0])
    monkeypatch.setattr(snapshot, "reader", lambda: nullcontext(Query()))
    monkeypatch.setattr(snapshot, "source_issues", lambda d: {})
    monkeypatch.setattr(snapshot, "market", lambda *args: INPUTS)
    monkeypatch.setattr(snapshot, "read_signals", lambda d: SIGNALS)
    monkeypatch.setattr(screening, "official", lambda *args: {})
    monkeypatch.setattr(signals, "PORTFOLIO_STATE", tmp_path / "portfolio.json")
    monkeypatch.setattr(signals, "signals_state", lambda: {
        "strategy": signals.PRODUCTION_STRATEGY, "as_of": str(D),
        "computed_at": "2026-09-30T19:30", "model_sha256": signals.strategy_spec()["model_sha256"]})
    desk.write(tmp_path / "press" / f"{D}.json", {
        A: {"status": "OK", "items": [dict(symbol=A, source="媒体", title="公告",
             published_at="2026-09-30T12:00", fetched_at="2026-09-30T18:00")]}})
    assert not desk.build()["rows"]
    client = TestClient(app)
    response = client.post("/quant/trade-plan/account", data={"day": str(D), "cash": "30000"})
    assert response.status_code == 200 and "开盘候选" in response.text
    assert "cash" not in desk.read(signals.PORTFOLIO_STATE)
    assert services.trade_plan_view()["rows"][0]["symbol"] == A
    clock[0] = NOW
    assert desk.check_quote(A, dict(Q, price=10.2), True, "超价")["quantity"] == 0
    assert desk.check_quote(A, Q, True, "回落")["action"] == "放弃"
    with pytest.raises(ValueError, match="重新选股"):
        desk.confirm(str(D), 500., "", "")
    assert desk.account_data()["cash"] == 30000
    clock[0] += timedelta(days=1)
    assert not services.trade_plan_view()["available"]


def test_one_exchange_failure_does_not_advance_both_or_skip_weekend(monkeypatch, tmp_path):
    from scripts.news import update_news as update
    from news.schema import NewsDocument
    seen = []
    class Fake:
        def __init__(self, use_cache):
            assert not use_cache

        def fetch_announcements(self, start, end):
            seen.append(start)
            return [NewsDocument(document_id=start, symbol=A, source="sse", source_url="",
                                 title="公告", published_at=start + " 18:00", time_known=True)]

    class Blocked(Fake):
        def fetch_announcements(self, start, end):
            raise OSError("unavailable")

    monkeypatch.setattr(update, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(update, "upsert_documents", lambda *args, **kwargs: {})
    monkeypatch.setattr(update, "SSEProvider", Fake)
    monkeypatch.setattr(update, "SZSEProvider", Blocked)
    state = {"last_successful_date": "2026-10-09"}
    assert update.incremental(state, None, date(2026, 10, 12)) == 1
    assert "2026-10-10" in seen and "2026-10-11" in seen
    assert state["last_successful_date"] == "2026-10-09"
    assert state["coverage_news_documents"]["sse"]["through"] == "2026-10-12"
    monkeypatch.setattr(update, "SZSEProvider", Fake)
    assert update.incremental(state, None, date(2026, 10, 12)) == 0
    assert state["last_successful_date"] == "2026-10-12"


def test_sse_next_calendar_page_only_imports_already_published(monkeypatch, tmp_path):
    from scripts.news import update_news as update
    from news.schema import NewsDocument
    saved = []

    class Provider:
        def __init__(self, **kwargs):
            pass

        def fetch_announcements(self, start, end):
            if start != "2026-10-10":  # Saturday's archive
                return []
            return [NewsDocument(document_id=d, symbol=A, source="sse", source_url="",
                                 title="公告", published_at=d + " 18:00", time_known=True)
                    for d in ("2026-10-09", "2026-10-10")]

    monkeypatch.setattr(update, "SSEProvider", Provider)
    monkeypatch.setattr(update, "SZSEProvider", Provider)
    monkeypatch.setattr(update, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(update, "upsert_documents", lambda docs, **kw: saved.extend(docs))
    state = {}
    assert update.incremental(state, "2026-10-09", date(2026, 10, 9)) == 0
    assert [doc.document_id for doc in saved] == ["2026-10-09"]
    record = state["coverage_news_documents"]["sse"]
    assert record["through"] == "2026-10-09"
    assert record["latest_publication"] == "2026-10-09T18:00:00"


def test_open_check_no_automatic_fill():
    from scripts.quant.open_check import quote_input
    q = quote_input(dict(prev_close=10., quote_time="20261008093200", name="示例",
                         open=10., close=10., volume_shares=500.))
    assert q == Q
    assert review(make()["rows"][0], q, NOW, str(T), False, "")[0] == "放弃"


@pytest.mark.parametrize("published,seen", [
    ("2025-01-01", "2026-09-30"), ("2026-09-29", "2026-10-01"),
])
def test_old_or_unavailable_media_cannot_open_a_position(published, seen):
    media = {A: {"status": "OK", "items": [
        dict(symbol=A, title="普通新闻", source="媒体", published_at=published, fetched_at=seen)]}}
    assert not make(replay=False, media=media)["rows"]
