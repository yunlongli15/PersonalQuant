"""Daily cash-account stress test. No expiry, no history of personal positions."""
import argparse
from collections import Counter
from dataclasses import replace
from math import isfinite
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant import db
from personal_quant.strategy.rebalance import trading_days
from pipeline.signals import strategy_spec
from scripts.quant.exit_inputs import THROUGH
from scripts.quant.exit_scores import DEST, START
from trade_plan.decision import make_plan
from trade_plan.desk import write
from trade_plan.execution import check_entry, limits, tick
from trade_plan.exit_research import BASE, BY_NAME, ExitLot, Session, tradable_bar
from trade_plan.policy import MAIN, Position, exposure, generate_target_weight_position, settings

# Include the historical fixed-grid candidate alongside predeclared alternatives.
CASES = (BASE, "p5_s4", "p8_s4", "p12_s6", "trail3", "trail5", "trail8", "p3_trail3",
         "split3_6", "split3_9", "split3_6_trail3", "stop4", "hold")
SHIFT_RULES = (BASE, "p8_s4", "p12_s6", "trail5", "split3_6")
MONTH_DAYS = (1, 5, 10, 15)


def schedule(days, i):
    """Predetermined calendar only, no prices. Use the same complete signal months."""
    day, nxt = days[i:i + 2]
    flags = {p: day.to_period(p) != nxt.to_period(p) for p in ("W-FRI", "M")}
    month = day.to_period("M")
    ordinal = i - int(days.searchsorted(month.start_time)) + 1
    for n in MONTH_DAYS:
        flags[f"day{n}"] = (month < days[-1].to_period("M") and
                            (ordinal == n or (ordinal < n and flags["M"])))
    return flags


def prices(calendar, conn):
    """Stream one session at a time, retaining no future quotes in an account."""
    for i in range(0, len(calendar), 20):
        span = calendar[i:i + 20]
        bars = conn.execute("""
            SELECT symbol, trade_date, open, high, low, close, factor, volume
            FROM daily_bars WHERE trade_date BETWEEN ? AND ?
        """, [span[0], span[-1]]).fetch_df()
        bars = bars[bars.symbol.str.fullmatch(MAIN)]
        if bars.duplicated(["symbol", "trade_date"]).any():
            raise ValueError("每日行情存在重复标的")
        for day, frame in bars.groupby("trade_date", sort=True):
            yield day, {r.symbol: r for r in frame.itertuples() if tradable_bar(r)}


class Account:
    def __init__(self, capital, policy, costs, rule, open_only=False, period=None):
        self.capital = self.cash = capital
        self.policy, self.costs, self.rule = policy, costs, rule
        self.open_only = open_only
        self.period = period
        self.held = {}
        self.events, self.history = [], []
        self.skipped = Counter()

    def plan(self, sessions, nxt, ranking, close, breadth, rebalance=True):
        positions = {}
        marks = close.copy()
        for s, lot in self.held.items():
            positions[s] = Position(lot.remaining, lot.cost, lot.entry.trade_date.date(), lot.remaining)
            if s in marks:
                marks[s] *= lot.last.factor / lot.entry.factor
        if not rebalance:
            # Between scheduled reviews, disable new entries and rank exits.
            # Preserve daily position caps and market reductions, weakest first.
            regime, cap = exposure(breadth, self.policy)
            values = {s: pos.shares * marks.get(s, pos.cost) for s, pos in positions.items()}
            nav = self.cash + sum(values.values())
            weights = {s: v / nav for s, v in values.items()}
            ranks = {s: i for i, s in enumerate(ranking.symbol) if s in positions} if positions else {}
            keep = {s: 1 / (1 + ranks.get(s, len(ranking))) for s in positions}
            targets = (generate_target_weight_position(keep, weights, self.policy, cap)
                       if all(s in close for s in positions) else weights)
            rows = []
            for s, pos in positions.items():
                delta = max(0., weights[s] - targets[s])
                qty = pos.shares if targets[s] <= 1e-10 else int(
                    (delta * nav + 1e-7) / marks.get(s, pos.cost) / 100) * 100
                rows.append(dict(symbol=s, shares=min(qty, pos.shares), action="SELL" if qty else "HOLD"))
            return dict(regime=regime, rows=rows)
        # Reuse actual scores, rank buffer, cap, turnover, cash checks and lot sizing.
        # The experiment owns price exits so no default stop or timeout can leak in.
        return make_plan(sessions[-1], nxt, ranking, (sessions, marks, breadth, {}), self.cash,
                         positions, self.policy, self.costs, replay=True, rebalance_only=True)

    def execute(self, plan, last, quotes, day, day_indices):
        starting_cash = self.cash
        spent = fees = turnover = 0.
        for row in sorted(plan["rows"], key=lambda r: r["action"] == "WATCH"):
            symbol = row["symbol"]
            bar = quotes.get(symbol)
            if bar is None:
                self.skipped["无可交易行情"] += 1
                continue
            if row["action"] == "WATCH":
                prev = last[symbol]
                px = tick(bar.open)
                ref = tick(prev.close * prev.factor / bar.factor)
                issue = check_entry(row, px, px, *limits(ref), float(bar.volume), False)
                if ref != tick(prev.close):
                    issue = "参考价变更"
                if issue:
                    self.skipped[issue] += 1
                    continue
                if symbol in self.held:
                    raise ValueError("不允许重复买入")
                lot = ExitLot(self.rule, bar, row["shares"], self.policy, self.costs)
                if lot.total + spent > starting_cash + 1e-6:
                    raise ValueError("买入超出前收可用现金")
                lot.observe_buy_close()
                self.held[symbol] = lot
                spent += lot.total
                fees += lot.buy_fee
                turnover += lot.total - lot.buy_fee
                self.events.append(dict(day=str(day.date()), symbol=symbol, side="buy",
                                        price=px, shares=lot.remaining, fee=lot.buy_fee,
                                        gross=lot.total - lot.buy_fee, regime=plan["regime"]))
            else:
                lot = self.held[symbol]
                ref = tick(lot.last.close * lot.last.factor / bar.factor)
                age = day_indices[day] - day_indices[lot.entry.trade_date]
                session = Session(str(day.date()), age, bar.factor / lot.entry.factor, tick(bar.open),
                                  tick(bar.high), tick(bar.low), tick(bar.close), *limits(ref), float(bar.volume))
                before = lot.blocked_days
                at_close = row.get("rank_at_close", False)
                fills = lot.advance(session, trim=0 if at_close else row["shares"],
                                    close_trim=row["shares"] if at_close else 0, open_only=self.open_only)
                self.skipped["卖出受限"] += lot.blocked_days - before
                for fill in fills:
                    self.cash += fill["gross"] - fill["fee"]
                    fees += fill["fee"]
                    turnover += fill["gross"]
                    self.events.append(dict(**fill, symbol=symbol, side="sell", regime=plan["regime"]))
                lot.last = bar
                if not lot.remaining:
                    del self.held[symbol]
        self.cash -= spent
        if self.cash < -1e-6:
            raise ValueError("账户透支")
        invested = sum(lot.remaining * tick(lot.last.close) * lot.last.factor / lot.entry.factor
                       for lot in self.held.values())
        self.history.append(dict(day=str(day.date()), cash=self.cash, equity=self.cash + invested,
                                 holdings=len(self.held), turnover=turnover, fees=fees,
                                 regime=plan["regime"], stale=sum(s not in quotes for s in self.held)))

    def reconcile(self):
        """Independently reconstruct cash and share balances from emitted fills."""
        cash, held = self.capital, Counter()
        moves = iter(self.events)
        event = next(moves, None)
        for row in self.history:
            fees = 0.
            while event and event["day"] == row["day"]:
                sign = 1 if event["side"] == "buy" else -1
                held[event["symbol"]] += sign * event["shares"]
                cash -= sign * event["gross"] + event["fee"]
                fees += event["fee"]
                if (held[event["symbol"]] < 0 or event["shares"] % 100 or
                        (sign == -1 and event["age"] < 1)):
                    raise ValueError("股数或卖出时间对账失败")
                event = next(moves, None)
            if (abs(cash - row["cash"]) > 1e-5 or abs(fees - row["fees"]) > 1e-5
                    or sum(q > 0 for q in held.values()) != row["holdings"]):
                raise ValueError("现金、手续费或持仓对账失败")
        if event or +held != Counter({s: lot.remaining for s, lot in self.held.items()}):
            raise ValueError("期末股数与成交记录不一致")

    def report(self):
        self.reconcile()
        result = {}
        for key in ("history", "2024", "2025", "2026", "all"):
            def inside(day):
                return key == "all" or (key == "history" and day[:4] < "2026") or day.startswith(key)
            rows = [r for r in self.history if inside(r["day"])]
            if not rows:
                continue
            trades = [r for r in self.events if inside(r["day"])]
            idx = self.history.index(rows[0])
            start = self.history[idx-1]["equity"] if idx else self.capital
            nav = np.array([start] + [r["equity"] for r in rows])
            sells = [e for e in trades if e["side"] == "sell"]
            fees = sum(r["fees"] for r in rows)
            result[key] = dict(start=start, end=float(nav[-1]), net=float(nav[-1]/start - 1),
                               max_drawdown=float((nav / np.maximum.accumulate(nav) - 1).min()),
                               fees=fees, buys=len(trades) - len(sells), sells=len(sells),
                               next_day_sells=sum(e["age"] == 1 for e in sells),
                               reasons=dict(Counter(e["reason"] for e in sells)),
                               median_age=float(np.median([s["age"] for s in sells])) if sells else None,
                               turnover=sum(r["turnover"] for r in rows) / start,
                               exposure=float(np.mean([1 - r["cash"]/r["equity"] for r in rows])),
                               held_at_end=rows[-1]["holdings"])
        return dict(rule=self.rule.name, period=self.period or "daily", open_only=self.open_only,
                    metrics=result, skipped=self.skipped, history=self.history, events=self.events)


def run(capital):
    if not isfinite(capital) or capital <= 0:
        raise ValueError("初始资金须为正数")
    policy, costs = settings()
    spec = strategy_spec()
    daily = pd.read_parquet(DEST / "eligible.parquet")
    days = trading_days(START, THROUGH)
    if (set(daily.model_sha256) != {spec["model_sha256"]} or set(daily.signal) != set(days)
            or daily.duplicated(["signal", "symbol"]).any() or not days.is_unique):
        raise ValueError("评分版本、日期或标的异常")
    day_indices = {d: i for i, d in enumerate(days)}
    daily = daily.groupby("signal", sort=False)
    accounts = {k: Account(capital, policy, costs, BY_NAME[k]) for k in CASES}
    constant = replace(policy, exposure_mixed=policy.exposure_strong,
                       exposure_weak=policy.exposure_strong)
    accounts["constant_cap"] = Account(capital, constant, costs, BY_NAME[BASE])
    accounts["open_only"] = Account(capital, policy, costs, BY_NAME[BASE], True)
    accounts["slippage"] = Account(capital, policy, replace(costs, slippage=costs.slippage*3), BY_NAME[BASE])
    daily_cases = list(accounts.items())
    for label, period in (("weekly", "W-FRI"), ("monthly", "M")):
        for name, original in daily_cases:
            accounts[f"{label}/{name}"] = Account(capital, original.policy, original.costs,
                                                 original.rule, original.open_only, period)
    for rule in SHIFT_RULES:
        for n in MONTH_DAYS:
            accounts[f"day{n}/{rule}"] = Account(capital, policy, costs, BY_NAME[rule], period=f"day{n}")
        if rule != BASE:
            accounts[f"monthly/open_{rule}"] = Account(capital, policy, costs, BY_NAME[rule], True, "M")
            accounts[f"monthly/stress_{rule}"] = Account(
                capital, policy, replace(costs, slippage=costs.slippage*3), BY_NAME[rule], period="M")
    sessions, plans = [], {}
    stream = prices(days, db.connect())
    last = {}
    for i, (day, quotes) in enumerate(stream):
        if day != days[i]:
            raise ValueError("行情与交易日历不一致")
        if i:
            for key, account in accounts.items():
                account.execute(plans[key], last, quotes, day, day_indices)
        if i + 1 == len(days):
            break
        sessions.append(day.date())
        cross = daily.get_group(day)
        breadth = {"SH": float(cross.sh.iloc[0]), "SZ": float(cross.sz.iloc[0])}
        # No backfilled present-day ST/name data. Use identifiers for the research universe.
        ranked = cross[["symbol", "prediction"]].dropna().sort_values(
            ["prediction", "symbol"], ascending=[False, True])
        ranked = ranked.assign(name=ranked.symbol, raw_rank=range(1, len(ranked) + 1))
        close = {s: tick(b.close) for s, b in quotes.items()}
        scheduled = schedule(days, i)
        plans = {key: a.plan(sessions, days[i+1].date(), ranked, close, breadth,
                             scheduled.get(a.period, True))
                 for key, a in accounts.items()}
        last = quotes
        if i % 100 == 0:
            print(day.date(), len(accounts), "组", flush=True)
    if len(accounts[BASE].history) != len(days) - 1:
        raise ValueError("末端缺失行情")
    return dict(capital=capital, through=THROUGH, model_sha256=spec["model_sha256"],
                policy=vars(policy), costs=vars(costs), sessions=len(days),
                accounts={k: a.report() for k, a in accounts.items()})


def main():
    parser = argparse.ArgumentParser(description="日频账户压力测试，不设置到期日")
    parser.add_argument("--capital", required=True, type=float)
    try:
        report = run(parser.parse_args().capital)
    finally:
        db.close()
    write(DEST / "accounts.json", report)
    for key, value in report["accounts"].items():
        m = value["metrics"]
        print(key, "历史 {:.2%}，2026 {:.2%}，全期回撤 {:.2%}，费用 {:.2f}".format(
            m["history"]["net"], m["2026"]["net"], m["all"]["max_drawdown"], m["all"]["fees"]))


if __name__ == "__main__":
    main()
