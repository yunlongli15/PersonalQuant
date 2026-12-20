"""Paired exit diagnostics on the model's historical test months.

One lot per eligible entry, no portfolio accounting or reuse of proceeds.
The common evaluation horizon is independent of the live holding policy.
Requires dated Alpha158 caches and the local market database.
"""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant import PROJECT_ROOT, db
from personal_quant.strategy.features import flatten_columns, read_feature_cache
from personal_quant.strategy.model import AlphaModel
from personal_quant.strategy.rebalance import rebalance_dates, trading_days
from personal_quant.strategy.universe import build_universe
from personal_quant.strategy.windows import load_training_config
from pipeline.signals import strategy_spec
from trade_plan.desk import write
from trade_plan.execution import band, blocked, check_entry, limits, thresholds, tick
from trade_plan.policy import MAIN, Position, settings

# The extra 30 sessions allow a delayed exit after a blocked sale.
HORIZON = 20
FOLLOW_UP = HORIZON + 30
MODES = ("dual", "stop", "hold")


def valid_bar(bar):
    return bar is not None and all(math.isfinite(v) and v > 0 for v in
                                   (bar.open, bar.high, bar.low, bar.close, bar.factor, bar.volume))


def trigger(mode, bar, age, target, stop, stats):
    """Open first. On ambiguous intraday bars, use the adverse outcome."""
    price = tick(bar.open)
    if age >= HORIZON:
        return "horizon", price
    if mode == "hold":
        return None, price
    if price <= stop:
        return "loss", price
    if mode == "dual" and price >= target:
        return "win", price
    if tick(bar.low) <= stop:
        if mode == "dual" and tick(bar.high) >= target:
            stats["ambiguous"] += 1
        return "loss", stop
    if mode == "dual" and tick(bar.high) >= target:
        return "win", target
    return None, price


def entry_price(base, entry, policy, stats):
    if not valid_bar(base) or not valid_bar(entry):
        stats["no_entry_bar"] += 1
        return None
    close = tick(base.close)
    if tick(base.close * base.factor / entry.factor) != close:
        stats["reference_changed"] += 1
        return None
    price = tick(entry.open)
    low, high = band(close, policy)
    issue = check_entry(dict(entry_low=low, entry_high=high), price, price,
                        *limits(close), entry.volume, False)
    if issue:
        stats[issue] += 1
        return None
    stats["entered"] += 1
    return price


def compare_one(symbol, sessions, bars, policy, costs, stats):
    signal, buy = sessions[:2]
    entry = bars.get(buy)
    price = entry_price(bars.get(signal), entry, policy, stats)
    if price is None:
        return None
    total = 100 * price + tick(costs.buy_cost(100 * price))
    take, stop = thresholds(Position(100, total / 100, buy.date(), 100), policy, costs)
    outcomes, waiting = {}, {}
    prev = entry
    # Skip the entry bar entirely. The position cannot sell on its purchase day.
    for age, day in enumerate(sessions[2:], 1):
        bar = bars.get(day)
        if not valid_bar(bar):
            continue
        # Use the known relative adjustment factor as a total-return proxy.
        scale = bar.factor / entry.factor
        lower, upper = limits(tick(prev.close * prev.factor / bar.factor))
        prev = bar
        for mode in MODES:
            if mode in outcomes:
                continue
            if mode in waiting:
                hit, px = waiting[mode], tick(bar.open)
            else:
                hit, px = trigger(mode, bar, age, tick(take / scale), tick(stop / scale), stats)
            if not hit:
                continue
            if blocked("SELL", px, lower, upper, bar.volume, False):
                waiting[mode] = hit
                continue
            value = 100 * px * scale
            net = (value - tick(costs.sell_cost(value))) / total - 1
            outcomes[mode] = dict(net=net, age=age, reason=hit, day=str(day.date()), price=px)
        if len(outcomes) == len(MODES):
            return dict(symbol=symbol, signal=str(signal.date()), buy=str(buy.date()),
                        entry_price=price, outcomes=outcomes)
    stats["incomplete"] += 1
    return None


def rank_candidates(scores, prices, capital, policy):
    return [s for s in sorted(scores.index, key=lambda s: (-scores[s], s))
            if math.isfinite(scores[s]) and scores[s] > 0 and s in prices and
            band(prices[s], policy)[1] * 100 <= capital * policy.max_weight][:policy.top_k]


def run(capital):
    if not math.isfinite(capital) or capital <= 0:
        raise ValueError("资金必须为正数")
    policy, costs = settings()
    cfg = load_training_config(PROJECT_ROOT / "config/strategy_v1.yaml")
    spec = strategy_spec()
    path = spec["model_path"]
    manifest = json.loads(path.with_name("manifest.json").read_text("utf-8"))
    start, end = manifest["time_split"]["test"]
    model = AlphaModel.load(path, {})
    days = trading_days(start)
    results, stats = [], Counter()
    conn = db.connect()
    for day in rebalance_dates(start, end):
        sessions = days[days.get_loc(day):][:FOLLOW_UP + 2]
        if len(sessions) < HORIZON + 2:
            raise ValueError(f"{day.date()} 没有足够的后续行情")
        symbols = [s for s in build_universe(day, cfg).symbol if MAIN.fullmatch(s)]
        cached = read_feature_cache(day)
        if cached is None:
            raise ValueError(f"{day.date()} 缺少该日的 Alpha158 特征缓存")
        # Score the contemporaneous universe before observing any future labels.
        frame = flatten_columns(cached).reindex(symbols).dropna(how="all")
        scores = pd.Series(model.predict(frame), index=frame.index)
        prices = conn.execute("""
            SELECT symbol, close FROM daily_bars
            WHERE trade_date=? AND close>0 AND volume>0
        """, [day]).fetch_df().set_index("symbol").close.to_dict()
        ranked = rank_candidates(scores, prices, capital, policy)
        stats["candidates"] += len(ranked)
        if not ranked:
            continue
        bars = conn.execute("""
            SELECT symbol, trade_date, open, high, low, close, volume, factor
            FROM daily_bars WHERE trade_date BETWEEN ? AND ?
              AND symbol IN (SELECT unnest(?::VARCHAR[]))
        """, [day, sessions[-1], ranked]).fetch_df()
        for s in ranked:
            quotes = {r.trade_date: r for r in bars[bars.symbol == s].itertuples()}
            pair = compare_one(s, sessions, quotes, policy, costs, stats)
            if pair:
                results.append(pair)
    if not results:
        raise ValueError("没有可比较的完整样本")
    metrics = {}
    for mode in MODES:
        observations = [r["outcomes"][mode] for r in results]
        pnl = pd.Series([o["net"] for o in observations])
        metrics[mode] = dict(mean=float(pnl.mean()), median=float(pnl.median()),
                             positive=float((pnl > 0).mean()), worst=float(pnl.min()),
                             reasons=dict(Counter(o["reason"] for o in observations)))
    return dict(model=spec["name"], model_sha256=spec.get("model_sha256"),
                signal_period=[start, end], horizon=HORIZON, capital=capital,
                policy=vars(policy), costs=vars(costs), counts=dict(stats),
                pairs=len(results), metrics=metrics, observations=results)


def main():
    parser = argparse.ArgumentParser(description="同一批买入的三种退出方式，仅比较单笔净收益")
    parser.add_argument("--capital", required=True, type=float, help="只用于单股整手门槛")
    try:
        report = run(parser.parse_args().capital)
    finally:
        db.close()
    dest = PROJECT_ROOT / "data/decision/replay/exit_comparison.json"
    write(dest, report)
    print(report["counts"], "完整配对", report["pairs"])
    for mode, values in report["metrics"].items():
        print(mode, f"每笔均值 {values['mean']:.2%}，最差 {values['worst']:.2%}", values["reasons"])
    print("单笔对照，未还原历史 ST、新闻、组合换仓或资金占用。结果保存在", dest)


if __name__ == "__main__":
    main()
