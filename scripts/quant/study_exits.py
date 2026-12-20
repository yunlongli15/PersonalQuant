"""Matched exit rules, including size, timing and market-regime sensitivity."""
import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from math import isfinite
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant import PROJECT_ROOT, db
from personal_quant.strategy.features import flatten_columns, read_feature_cache
from personal_quant.strategy.model import AlphaModel
from personal_quant.strategy.rebalance import rebalance_dates, trading_days
from personal_quant.strategy.universe import build_universe
from personal_quant.strategy.windows import load_training_config
from pipeline.signals import strategy_spec
from scripts.quant.compare_exits import entry_price, rank_candidates
from scripts.quant.exit_scores import DEST
from trade_plan.desk import write
from trade_plan.execution import affordable, band
from trade_plan.exit_research import BASE, RULES, prepare_path, simulate, tradable_bar
from trade_plan.policy import MAIN, exposure, settings
from trade_plan.snapshot import market_prices

# Keep selection confined to 2024–25. 2026 is a later temporal check.
START = "2024-01-01"
END = "2025-12-31"
CHECK_END = "2026-10-31"
SCENARIOS = ("starter", "one_lot", "large", "open_only", "slippage", "long")


def read_panel(path, spec, expected):
    panel = pd.read_parquet(path)
    if (panel.empty or panel.model_sha256.isna().any()
            or set(panel.model_sha256) != {spec["model_sha256"]}
            or panel.duplicated(["symbol", "signal"]).any()
            or not np.isfinite(panel.score).all()
            or not set(expected).issubset(set(panel.signal))):
        raise ValueError("后续评分存在缺日、重复、无效值或模型不匹配")
    return panel.set_index(["signal", "symbol"]).score.sort_index()


def get_scores(day, cfg, model, panel):
    symbols = [s for s in build_universe(day, cfg).symbol if MAIN.fullmatch(s)]
    if panel is not None:
        return panel.loc[day].reindex(symbols).dropna()
    cached = read_feature_cache(day)
    if cached is None:
        raise ValueError(f"{day.date()} 缺少 Alpha158 缓存")
    frame = flatten_columns(cached).reindex(symbols).dropna(how="all")
    return pd.Series(model.predict(frame), index=frame.index)


def samples(capital, policy, spec, check, counts, contexts):
    """No future labels, no filtering by whether the stock eventually sells."""
    cfg = load_training_config(PROJECT_ROOT / "config/strategy_v1.yaml")
    if cfg["universe"]["st_filter"]["enabled"]:
        raise ValueError("禁止将当前 ST 快照用于历史筛选")
    dates = rebalance_dates(START, CHECK_END if check else END)
    model = AlphaModel.load(spec["model_path"], {})
    panel = read_panel(DEST / "scores.parquet", spec, dates) if check else None
    days = trading_days(START)
    conn = db.connect()
    for signal in dates:
        stats = counts[str(signal.year)]
        sessions = days[days.get_loc(signal):][:72]  # 40 sessions + 30 for blocked sales
        if len(sessions) < 22:
            raise ValueError(f"{signal.date()} 缺少完整 20 日观察区间")
        scores = get_scores(signal, cfg, model, panel)
        _, prices, breadth = market_prices(conn, signal.date())
        regime, cap = exposure(breadth, policy)
        if regime == "缺行情":
            raise ValueError(f"{signal.date()} 市场宽度不足")
        ranking = rank_candidates(scores, prices, capital, policy)
        stats["candidates"] += len(ranking)
        contexts[str(signal.date())] = dict(regime=regime, breadth=breadth, exposure_cap=cap,
                                           scored=len(scores), ranked=ranking)
        bars = conn.execute("""
            SELECT symbol, trade_date, open, high, low, close, volume, factor
            FROM daily_bars WHERE trade_date BETWEEN ? AND ?
            AND symbol IN (SELECT unnest(?::VARCHAR[]))
        """, [signal, sessions[-1], ranking]).fetch_df()
        if bars.duplicated(["symbol", "trade_date"]).any():
            raise ValueError("同日行情重复")
        for s in ranking:
            series = {r.trade_date: r for r in bars[bars.symbol == s].itertuples()}
            base, entry = series.get(signal), series.get(sessions[1])
            price = entry_price(base, entry, policy, stats)
            if price is None:
                continue
            if not tradable_bar(entry) or not tradable_bar(base):
                raise ValueError(f"{s} 买入日或信号日行情异常")
            upper = band(base.close, policy)[1]
            path = prepare_path(sessions[1:], series)
            yield dict(signal=str(signal.date()), symbol=s, entry_price=price,
                       buy=str(sessions[1].date()), regime=regime), upper, entry, path, len(sessions) - 2


def evaluate(sample, capital, policy, costs, stats):
    info, upper, entry, path, available = sample
    # Pre-size at the upper edge, reserve the stressed fee for matched sizes.
    stress = replace(costs, slippage=3 * costs.slippage)
    starter = affordable(capital * min(policy.turnover / policy.top_k, policy.max_weight), upper, stress)
    large = affordable(capital * min(1 / policy.top_k, policy.max_weight), upper, costs)
    for case in SCENARIOS:
        qty = {"one_lot": 100, "large": large}.get(case, starter)
        horizon = 40 if case == "long" else 20
        if available < horizon:
            stats[case + "_immature"] += 1
            continue
        if not qty:
            stats[case + "_unaffordable"] += 1
            continue
        fee = stress if case == "slippage" else costs
        outcomes = {r.name: simulate(r, entry, qty, path, policy, fee, horizon,
                                     open_only=case == "open_only") for r in RULES}
        if any(o is None for o in outcomes.values()):
            stats[case + "_unresolved"] += 1
            continue
        yield dict(**info, case=case, shares=qty, outcomes=outcomes)


def summarize(sample):
    """Month-cluster bootstrap of paired differences, recomputing trade weights."""
    if not sample:
        return None
    months = sorted({r["signal"] for r in sample})
    names = [r.name for r in RULES]
    x = np.array([[r["outcomes"][name]["net"] for name in names] for r in sample])
    diffs = x - x[:, [names.index(BASE)]]
    codes = np.array([months.index(r["signal"]) for r in sample])
    n = len(months)
    totals = np.zeros((n, len(names)))
    np.add.at(totals, codes, diffs)
    sizes = np.bincount(codes)
    ci = None
    if n >= 8:
        draws = np.random.default_rng(2048).multinomial(n, np.full(n, 1 / n), size=4000)
        boot = (draws @ totals) / (draws @ sizes[:, None])
        ci = np.quantile(boot, [.025, .975], axis=0)
    result = {}
    for j, name in enumerate(names):
        outcomes = [r["outcomes"][name] for r in sample]
        pnl = x[:, j]
        result[name] = dict(mean=float(pnl.mean()), median=float(np.median(pnl)),
                            win=float((pnl > 0).mean()), worst=float(pnl.min()),
                            tail=float(np.sort(pnl)[:int(np.ceil(.05 * len(pnl)))].mean()),
                            delta=float(diffs[:, j].mean()),
                            ci=ci[:, j].tolist() if ci is not None else None,
                            better_months=int((totals[:, j] > 1e-10).sum()),
                            age=float(np.mean([o["age"] for o in outcomes])),
                            fees=float(np.mean([o["fees"] for o in outcomes])),
                            partial=sum(len(o["sales"]) > 1 for o in outcomes),
                            ambiguous=sum(o["ambiguous"] for o in outcomes),
                            blocked=sum(o["blocked"] for o in outcomes),
                            final=dict(Counter(o["sales"][-1]["reason"] for o in outcomes)))
    return dict(n=len(sample), months=n, splittable=sum(r["shares"] >= 200 for r in sample),
                metrics=result)


def groups(records):
    results = {}
    for case in SCENARIOS:
        subset = [r for r in records if r["case"] == case]
        for label, years in [("history", ("2024", "2025")), ("2024", ("2024",)),
                             ("2025", ("2025",)), ("2026", ("2026",))]:
            rows = [r for r in subset if r["signal"][:4] in years]
            if not rows:
                continue
            for regime in ("全部", "双强", "分化", "双弱", "允许买入", "可拆单"):
                keep = [r for r in rows if regime in ("全部", r["regime"])
                        or (regime == "允许买入" and r["regime"] in ("双强", "分化"))
                        or (regime == "可拆单" and r["shares"] >= 200)]
                if keep:
                    results[f"{case}/{label}/{regime}"] = summarize(keep)
    return results


def run(capital, check):
    if not isfinite(capital) or capital <= 0:
        raise ValueError("资金须为正数")
    policy, costs = settings()
    spec = strategy_spec()
    counts, contexts, records = defaultdict(Counter), {}, []
    for sample in samples(capital, policy, spec, check, counts, contexts):
        records.extend(evaluate(sample, capital, policy, costs, counts[sample[0]["signal"][:4]]))
    if not records:
        raise ValueError("无配对样本")
    results = groups(records)
    initial = results["starter/history/全部"]["metrics"]
    fixed = [r.name for r in RULES if r.take and r.stop and not r.trail and not r.second]
    selection = max(fixed, key=lambda key: initial[key]["mean"])
    return dict(capital=capital, policy=asdict(policy), costs=asdict(costs),
                model=spec["name"], model_sha256=spec["model_sha256"],
                price_through=str(trading_days()[-1].date()), baseline=BASE,
                rules=[asdict(r) for r in RULES], counts=counts, signals=contexts,
                selected_by_history_mean=selection, groups=results), records


def main():
    parser = argparse.ArgumentParser(description="月末同笔退出对照，默认只看 2024–25")
    parser.add_argument("--capital", required=True, type=float)
    parser.add_argument("--check-2026", action="store_true", help="使用统一重算分数并加入 2026 年 1–10 月样本")
    args = parser.parse_args()
    try:
        report, records = run(args.capital, args.check_2026)
    finally:
        db.close()
    folder = DEST / ("combined" if args.check_2026 else "history")
    write(folder / "trades.json", records)
    write(folder / "summary.json", report)
    print("按历史均值选出的固定组合", report["selected_by_history_mean"], report["counts"])
    for key in ("one_lot/history/全部", "starter/history/全部", "starter/2026/全部"):
        item = report["groups"].get(key)
        if item:
            print(key, item["n"], item["months"], "个信号月")
            for name in dict.fromkeys([BASE, report["selected_by_history_mean"], "trail5",
                                       "split3_6", "hold"]):
                row = item["metrics"][name]
                print(name, f"均值 {row['mean']:.2%}，最差 {row['worst']:.2%}")
    print(folder)


if __name__ == "__main__":
    main()
