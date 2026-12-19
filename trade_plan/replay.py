"""Offline counterfactual replay of consecutive archived close signals."""
from collections import Counter
from dataclasses import asdict, replace
from datetime import date, datetime, time

from pipeline.signals import PRODUCTION_STRATEGY, QUANT_DIR, strategy_spec
from . import snapshot
from .decision import make_plan
from .execution import (blocked, check_entry, exit_signal, intraday_exit,
                        limits, tick, valid_price)
from .policy import Position, settings


def bars(conn, day):
    rows = conn.execute("""
        SELECT symbol, open, high, low, close, volume
        FROM daily_bars WHERE trade_date = ?
    """, [day]).fetch_df().to_dict("records")
    return {r["symbol"]: r for r in rows}


def execute(plan, quotes, cash, positions, pending, policy, costs):
    """Apply a single session. Never re-sell a new fill or reuse unfilled cash."""
    day = date.fromisoformat(plan["execution_day"])
    if day != snapshot.next_session(date.fromisoformat(plan["as_of"])):
        raise ValueError("执行日必须为下一交易日")
    positions, pending = positions.copy(), pending.copy()
    events = []
    for row in sorted(plan["rows"], key=lambda r: r["action"] == "WATCH"):
        s = row["symbol"]
        buy = row["action"] == "WATCH"
        side = "BUY" if buy else "SELL"
        event = {"symbol": s, "date": str(day), "side": side, "status": "跳过"}
        bar = quotes.get(s)
        prev = row["current_price"]
        reason = row.get("exit_reason")
        if not buy and reason and reason != "减仓":
            pending[s] = reason
        if (not bar or not valid_price(prev) or not all(valid_price(bar.get(k))
                for k in ("open", "high", "low", "close", "volume"))
                or not bar["low"] <= bar["open"] <= bar["high"]):
            events.append(dict(event, reason="停牌或数据不足"))
            continue
        low, high = limits(prev)
        # Prefer supplied exchange limits to the ordinary-share approximation.
        lower, upper = bar.get("lower", low), bar.get("upper", high)
        px = tick(bar["open"])
        args = (lower, upper, bar["volume"], bar.get("suspended", False))
        qty = row["shares"]
        if buy:
            issue = check_entry(row, px, px, *args)
            if s in positions or qty <= 0 or qty % 100:
                issue = "不可重复买入或非整手"
            if issue:
                events.append(dict(event, reason=issue))
                continue
            value = tick(px * qty)
            fee = tick(costs.buy_cost(value))
            if value + fee > cash + 1e-8:
                events.append(dict(event, reason="余额不足"))
                continue
            positions[s] = Position(qty, (value + fee) / qty, day, 0)
            cash = tick(cash - value - fee)
            reason = "开盘区间内"
        else:
            pos = positions[s]
            trigger = exit_signal(px, row["target_price"], row["stop_loss"], row["age"], policy)
            if trigger and reason not in ("止盈", "止损"):
                qty, reason = pos.shares, trigger
            if not reason:
                hit = intraday_exit(bar, row["target_price"], row["stop_loss"])
                if not hit:
                    continue
                reason, px = hit
                qty = pos.shares
            if reason != "减仓":
                pending[s] = reason
            issue = blocked(side, px, *args)
            if day <= pos.bought or not pos.sellable:
                issue = "T+1 或无可卖余额"
            if issue:
                events.append(dict(event, reason=issue, trigger=reason))
                continue
            qty = min(qty, pos.sellable)
            if not qty:
                events.append(dict(event, reason="无可卖股数"))
                continue
            value = tick(px * qty)
            fee = tick(costs.sell_cost(value))
            cash = tick(cash + value - fee)
            if qty == pos.shares:
                del positions[s]
                pending.pop(s, None)
            else:
                positions[s] = replace(pos, shares=pos.shares-qty, sellable=pos.sellable-qty)
        events.append(dict(event, status="模拟成交", reason=reason, shares=qty, price=px, fee=fee))
    return cash, positions, pending, events


def rescore(day, model):
    """Reconstruct a V2 cross-section on the exact archived V1 universe."""
    from personal_quant.strategy.features import read_feature_cache, flatten_columns
    source = snapshot.read_signals(day, "production_clean_v1")
    frame = read_feature_cache(day)
    if frame is None:
        raise ValueError(f"{day} 无独立日期特征缓存")
    f = flatten_columns(frame).reindex(source.symbol)
    if f.isna().all(axis=1).any():
        raise ValueError(f"{day} 缓存与原信号股票池不一致")
    source["prediction"] = model.predict(f[model.feature_columns])
    source = source.sort_values(["prediction", "symbol"], ascending=[False, True])
    source["raw_rank"] = range(1, len(source) + 1)
    return source


def run(capital, start=None, end=None, *, regime=True, archive=False):
    policy, costs = settings()
    if not regime:
        policy = replace(policy, exposure_weak=policy.exposure_strong,
                         exposure_mixed=policy.exposure_strong)
    from personal_quant.strategy.model import AlphaModel
    model = AlphaModel.load(strategy_spec()["model_path"], {})
    strategy = "production_clean_v1" if archive else PRODUCTION_STRATEGY
    dates = sorted(date.fromisoformat(p.stem[-10:]) for p in
                   QUANT_DIR.glob(f"signals_{strategy}_????-??-??.parquet")
                   if (not start or p.stem[-10:] >= start) and (not end or p.stem[-10:] <= end))
    if len(dates) < 2:
        raise ValueError("回放至少需要两个连续的信号日")
    cash, positions, pending, marks = capital, {}, {}, {}
    history, events = [], []
    with snapshot.reader() as conn:
        for day, following in zip(dates, dates[1:]):
            if snapshot.next_session(day) != following:
                raise ValueError(f"{day} 后有信号缺口，拒绝跨日跳过持仓检查")
            cutoff = datetime.combine(day, time.max)
            inputs = snapshot.market(conn, day, cutoff, policy)
            positions = {s: replace(p, sellable=p.shares) for s, p in positions.items()}
            df = rescore(day, model) if archive else snapshot.read_signals(day)
            plan = make_plan(day, following, df, inputs, cash,
                             positions, policy, costs, replay=True, pending=pending)
            quotes = bars(conn, following)
            cash, positions, pending, trades = execute(plan, quotes, cash, positions,
                                                       pending, policy, costs)
            events.extend(trades)
            for s in positions:
                px = quotes.get(s, {}).get("close")
                if valid_price(px):
                    marks[s] = tick(px)
            nav = cash + sum(p.shares * marks[s] for s, p in positions.items())
            history.append(dict(day=str(following), signal=str(day), breadth=plan["breadth"],
                                regime=plan["regime"], cap=plan["exposure_cap"], cash=cash,
                                equity=tick(nav), holdings=len(positions), news_flags=len(plan["hits"]),
                                pending=pending.copy()))
    return dict(signal_version=PRODUCTION_STRATEGY, rescored=archive, first_signal=str(dates[0]), last_session=str(dates[-1]), policy=asdict(policy),
                capital=capital, net_return=history[-1]["equity"] / capital - 1,
                fees=tick(sum(e.get("fee", 0) for e in events)), history=history,
                counts=dict(Counter(e["reason"] for e in events)), events=events,
                limitations="仅用当时已入库公告，无历史媒体覆盖。普通主板推算涨跌停，"
                            "未处理除权分红、排队和部分成交。日线开盘价为模拟假设。")
