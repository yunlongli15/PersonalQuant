"""The same close-to-next-session plan for the desk and historical replay."""
from dataclasses import asdict
from datetime import datetime, time
from math import isfinite

from news.screening import evidence, media_coverage
from pipeline.signals import PRODUCTION_STRATEGY
from .execution import affordable, band, exit_signal, thresholds, tick, ROUND_CEILING
from .policy import (MAIN, risk_name, exposure, generate_target_weight_position,
                     positive_ranking, retained_holdings)


def candidates(signals, close, equity, policy, veto, hits, limit):
    """Screen before top-k. Keep an auditable reason for each rejection."""
    pool, rejected = {}, []
    for row in signals.itertuples():
        s, name = row.symbol, str(row.name).strip()
        reason = None
        if not MAIN.fullmatch(s):
            reason = "非沪深主板普通 A 股"
        elif not name or name in ("nan", "None", "<NA>") or risk_name(name):
            reason = "名称异常或风险警示"
        elif s in veto:
            reason = f"人工排除 · {veto[s]}"
        elif s in hits:
            reason = hits[s][0]["title"]
        elif s not in close:
            reason = "无当日有效收盘价或成交量"
        elif not isfinite(row.prediction) or row.prediction <= 0:
            reason = "分数非正或缺失"
        elif 100 * band(close[s], policy)[1] > equity * policy.max_weight:
            reason = "一手超过单股上限"
        if reason:
            rejected.append(dict(symbol=s, name=name, raw_rank=row.raw_rank, reason=reason))
            continue
        pool[s] = row
        if len(pool) >= limit:
            break
    return pool, rejected


def make_plan(day, next_day, signals, inputs, cash, positions, policy, costs, *,
              veto=None, media=None, source_issues=None, replay=False, blockers=(),
              pending=None, cutoff=None, rebalance_only=False, rotate=True):
    if rebalance_only and not replay:
        raise ValueError("只有离线研究可单独模拟价格退出")
    sessions, close, breadth, hits = inputs
    veto, pending = veto or {}, pending or {}
    blockers = list(blockers)
    if any(s not in close for s in positions):
        blockers.append("持仓停牌或估值缺失，暂停新增仓位")
    value = {s: pos.shares * close.get(s, pos.cost) for s, pos in positions.items()}
    equity = cash + sum(value.values())
    if not isfinite(equity) or equity <= 0:
        raise ValueError("账户净值无效")
    regime, cap = exposure(breadth, policy)
    if regime == "缺行情":
        blockers.append("沪深行情覆盖不足")
    pool, excluded = candidates(signals, close, equity, policy, veto, hits,
                                max(policy.media_candidates, policy.top_k + policy.rank_buffer))
    media = media or {}
    cutoff = cutoff or datetime.combine(day, time.max)
    press = evidence((item for result in media.values() for item in result["items"]),
                     cutoff, policy.news_days)
    hits = {s: hits.get(s, []) + press.get(s, []) for s in hits.keys() | press.keys()}
    scores = {}
    for s, row in pool.items():
        reason = None
        if s in hits:
            reason = hits[s][0]["title"]
        elif not replay and s not in positions:
            reason = (source_issues or {}).get(s[-2:])
            result = media.get(s, {})
            reason = reason or media_coverage(result, cutoff, policy.news_days, s)
        if reason:
            excluded.append(dict(symbol=s, name=row.name, raw_rank=row.raw_rank, reason=reason))
        else:
            scores[s] = row.prediction
    weights = {s: v / equity for s, v in value.items()}
    # Missing information or a veto is never a mechanical instruction to sell.
    # Pause discretionary turnover when a holding needs a separate risk review.
    if any(s in hits or s in veto or s not in close for s in positions):
        blockers.append("持仓需单独复核，暂停换仓")
    # Rejecting an unaffordable new order must not promote an already planned
    # sale into the retention buffer and release its turnover budget a second time.
    if rotate:
        retained = retained_holdings(positive_ranking(scores), weights, policy)
    else:
        # Between selection dates, allow risk reductions but no new entries.
        scores = {s: score for s, score in scores.items() if s in weights}
        retained = list(weights)
    targets = dict(weights) if blockers else generate_target_weight_position(
        scores, weights, policy, cap, retained=retained)
    rows = []
    for s, pos in positions.items():
        target, stop = thresholds(pos, policy, costs)
        age = len(sessions) - sessions.index(pos.bought)
        reason = None if rebalance_only else (
            pending.get(s) or exit_signal(close.get(s), target, stop, age, policy))
        delta = max(0, weights[s] - targets[s])
        qty = pos.shares if reason or targets[s] <= 1e-10 else int(
            (delta * equity + 1e-7) / close.get(s, pos.cost) / 100) * 100
        if not reason and qty:
            reason = "减仓" if qty < pos.shares else "排名或市场仓位退出"
        sellable = pos.sellable if next_day > pos.bought else 0
        reasons = [reason or "持仓观察"] + [h["title"] for h in hits.get(s, [])]
        if not replay:
            coverage = media_coverage(media.get(s, {}), cutoff, policy.news_days, s)
            if coverage:
                reasons.append(coverage + "，请人工补查")
        rows.append(dict(symbol=s, name=pool[s].name if s in pool else "",
                         action="SELL" if reason else "HOLD", held=pos.shares,
                         shares=min(sellable, qty), sellable=sellable, cost=pos.cost,
                         bought=pos.bought.isoformat(),
                         current_price=close.get(s), weight=weights[s], age=age,
                         target_weight=0 if reason and qty == pos.shares else targets[s],
                         target_price=target, stop_loss=stop, exit_reason=reason,
                         reasons=reasons))
    remaining = cash
    # At the upper edge even a minimum commission must fit. A skipped
    # candidate never consumes a slot in the next sizing pass.
    while not blockers:
        targets = generate_target_weight_position(scores, weights, policy, cap, retained=retained)
        skip = []
        entries = []
        remaining = cash
        for s, w in targets.items():
            if s in positions or w <= 0:
                continue
            row = pool[s]
            lo, hi = band(close[s], policy)
            qty = affordable(min(remaining, w * equity), hi, costs)
            if not qty:
                skip.append(s)
                excluded.append(dict(symbol=s, name=row.name, raw_rank=row.raw_rank,
                                     reason="按区间上沿加费用不足一手"))
                continue
            amount = tick(qty * hi)
            fee = tick(costs.buy_cost(amount), ROUND_CEILING)
            remaining = tick(remaining - amount - fee)
            entries.append(dict(symbol=s, name=row.name, action="WATCH", shares=qty,
                                entry_low=lo, entry_high=hi, current_price=close[s],
                                raw_rank=row.raw_rank, signal_prediction=row.prediction,
                                target_weight=w, weight=0., buy_value=amount, fee=fee,
                                reasons=["开盘及复核价均须在区间内，超界当日放弃"]))
        if not skip:
            rows.extend(entries)
            break
        for s in skip:
            scores.pop(s)
    shown = {r["symbol"] for r in rows + excluded}
    return dict(version=2, as_of=str(day), execution_day=str(next_day),
                signal_version=PRODUCTION_STRATEGY, policy=asdict(policy),
                cost_model=asdict(costs), capital=tick(equity), cash=cash,
                breadth=breadth, regime=regime, exposure_cap=cap,
                blockers=blockers, rows=rows, excluded=excluded,
                hits={s: hits[s] for s in sorted(shown & hits.keys())},
                source_issues=source_issues or {}, replay=replay,
                n_positions=len(positions), remaining_cash=remaining,
                cash_residual_pct=remaining / equity,
                total_buy_value=tick(sum(r.get("buy_value", 0) for r in rows)),
                estimated_fees=tick(sum(r.get("fee", 0) for r in rows)))
