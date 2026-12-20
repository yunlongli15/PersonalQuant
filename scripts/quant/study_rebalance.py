"""Rebalance study. Select on 2024/25 only, assess later dates separately."""
import argparse
from dataclasses import asdict, replace
from math import isfinite
from pathlib import Path
from statistics import median
import sys
from zlib import crc32

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant import db
from personal_quant.strategy.rebalance import trading_days
from pipeline.signals import strategy_spec
from scripts.quant.exit_account import Account, prices
from scripts.quant.exit_inputs import THROUGH
from scripts.quant.exit_scores import START, DEST
from scripts.quant.rebalance_inputs import END, ROOT
from trade_plan.desk import read, write
from trade_plan.execution import band, tick
from trade_plan.exit_research import BY_NAME
from trade_plan.policy import settings
from trade_plan.snapshot import next_session
from trade_plan.rebalance_research import (
    ANCHORS, BY_PROFILE, PHASES, PROFILES, decision, flags, orders,
)

TRAIN_YEARS = ("2024", "2025")


class Trial(Account):
    def __init__(self, capital, policy, costs, profile, phase, *, opening=False, omit=None):
        self.profile = profile
        self.omit = omit
        policy = replace(policy, top_k=profile.k, turnover=profile.turnover,
                         rank_buffer=profile.rank-profile.k)
        super().__init__(capital, policy, costs, BY_NAME[profile.exit_rule], opening, phase)
        self.misses = {}

    def execute(self, plan, last, quotes, day, day_indices):
        if self.omit is not None:
            rows = [r for r in plan["rows"] if r["action"] != "WATCH" or
                    crc32(f"{day.date()}/{r['symbol']}".encode()) % 5 != self.omit]
            self.skipped["模拟漏买"] += len(plan["rows"]) - len(rows)
            plan = dict(plan, rows=rows)
        super().execute(plan, last, quotes, day, day_indices)

    def next_plan(self, active, ranking, prior_top, breadth, quotes):
        if self.period not in active and not self.held:
            return {"rows": [], "regime": None}
        values = {s: lot.remaining*tick(lot.last.close)*lot.last.factor/lot.entry.factor
                  for s, lot in self.held.items()}
        plan, self.misses = decision(
            self.profile, self.policy, self.costs, self.cash, values, ranking, breadth, prior_top,
            self.misses, buy_day=self.period in active, week_end="W-FRI" in active,
            missing=any(s not in quotes for s in self.held))
        return orders(plan, {s: lot.remaining for s, lot in self.held.items()})

    def summary(self, detail=False):
        data = self.report()
        history = data["history"]
        if any(r["cash"] < -1e-6 or r["holdings"] > self.profile.k for r in history):
            raise ValueError("持仓或现金异常")
        if any(e["regime"] == "双弱" and e["side"] == "buy" for e in self.events):
            raise ValueError("双弱期间不允许买入")
        data["profile"] = self.profile.name
        for label, metrics in data["metrics"].items():
            buys = [e for e in self.events if e["side"] == "buy" and (
                label == "all" or e["day"][:4] == label or
                (label == "history" and e["day"][:4] in TRAIN_YEARS))]
            metrics["entry_dates"] = len({e["day"] for e in buys})
        dec = [r for r in history if r["day"] > THROUGH]
        if dec:
            start = history[-len(dec)-1]["equity"]
            data["december"] = dict(start=start, end=dec[-1]["equity"],
                                    net=dec[-1]["equity"]/start-1, days=len(dec),
                                    fees=sum(r["fees"] for r in dec),
                                    trades=sum(e["day"] > THROUGH for e in self.events))
        if not detail:
            del data["history"], data["events"]
        return data


def inputs(end, spec):
    path = ROOT if end > THROUGH else DEST
    days = trading_days(START, end)
    if str(days[-1].date()) != end or not days.is_unique or not days.is_monotonic_increasing:
        raise ValueError("交易日历终点或顺序错误")
    frame = pd.read_parquet(path / "eligible.parquet", filters=[("signal", "<=", pd.Timestamp(end))])
    if (set(frame.model_sha256) != {spec["model_sha256"]} or set(frame.signal) != set(days)
            or frame.duplicated(["signal", "symbol"]).any() or frame.prediction.isna().any()
            or not frame.sh.between(0, 1).all() or not frame.sz.between(0, 1).all()):
        raise ValueError("模型、交易日、排名或市场宽度异常")
    return days, frame.groupby("signal", sort=False)


def replay(accounts, end, *, detail=False):
    spec = strategy_spec()
    days, daily = inputs(end, spec)
    # Supply known sessions beyond the cutoff for month-end offsets only.
    # Neither new marks nor signals are used to set these flags.
    calendar = days
    for _ in range(3):
        calendar = calendar.append(pd.DatetimeIndex([next_session(calendar[-1].date())]))
    idx = {d: i for i, d in enumerate(days)}
    entry_policy, _ = settings()
    prior_top, last, plans = set(), {}, {}
    for i, (day, quotes) in enumerate(prices(days, db.connect())):
        if day != days[i]:
            raise ValueError("行情缺日")
        if i:
            for key, account in accounts.items():
                account.execute(plans[key], last, quotes, day, idx)
        if i == len(days)-1:
            break
        active = flags(calendar, i)
        cross = daily.get_group(day)
        breadth = {"SH": float(cross.sh.iloc[0]), "SZ": float(cross.sz.iloc[0])}
        ranked = cross[["symbol", "prediction"]].dropna().sort_values(
            ["prediction", "symbol"], ascending=[False, True])
        ranking = [(s, score, *band(quotes[s].close, entry_policy))
                   for s, score in ranked.itertuples(index=False, name=None)
                   if s in quotes and score > 0]
        plans = {k: a.next_plan(active, ranking, prior_top, breadth, quotes)
                 for k, a in accounts.items()}
        prior_top = {r[0] for r in ranking[:50]}
        last = quotes
        if i % 100 == 0:
            print(day.date(), len(accounts), "组", flush=True)
    if any(len(a.history) != len(days)-1 for a in accounts.values()):
        raise ValueError("回放缺失交易日")
    return {k: a.summary(detail) for k, a in accounts.items()}


def assess(results, cycle, name):
    """Prevent selection by the best weekday, or the later check year."""
    phase = [results[f"{p}/{name}"]["metrics"] for p in PHASES[cycle]]
    annual = [median(m[y]["net"] for m in phase) for y in TRAIN_YEARS]
    winning = sum(m["history"]["net"] > 0 for m in phase)
    n = len(phase)
    depth = min(m["history"]["max_drawdown"] for m in phase)
    sufficient = min(m["history"]["entry_dates"] for m in phase) >= 8
    return dict(name=name, cycle=cycle, annual=annual, score=min(annual), winning=winning,
                n=n, drawdown=depth, sufficient=sufficient,
                median_cost=median(m["history"]["fees"] for m in phase),
                acceptable=bool(sufficient and min(annual) > 0 and winning/n >= .6 and depth >= -.10))


def select(results):
    rows = [assess(results, cycle, p.name) for cycle in PHASES for p in PROFILES]
    rows.sort(key=lambda x: (-x["score"], x["median_cost"], x["name"]))
    chosen = {}
    for goal, allowed in [("preferred", ("p3_s4",)), ("alternative", ("p8_s4", "p12_s6", "trail5"))]:
        candidates = [r for r in rows if r["sufficient"] and BY_PROFILE[r["name"]].exit_rule in allowed]
        if candidates:
            winner = next((r for r in candidates if r["acceptable"]), candidates[0])
            chosen[goal] = winner
    return rows, chosen


def screen(capital):
    policy, costs = settings()
    cases = {f"{phase}/{p.name}": Trial(capital, policy, costs, p, phase)
             for phase in (*PHASES["week"], *PHASES["month"], "daily") for p in PROFILES}
    results = replay(cases, THROUGH)
    rows, chosen = select(results)
    output = dict(capital=capital, model_sha256=strategy_spec()["model_sha256"],
                  policy=asdict(policy), costs=asdict(costs),
                  profiles=[asdict(p) for p in PROFILES], results=results, ranking=rows, chosen=chosen)
    write(ROOT / "screen.json", output)
    for goal, choice in chosen.items():
        print(goal, choice)
    return output


def confirm(capital):
    screen_data = read(ROOT / "screen.json")
    policy, costs = settings()
    if (not screen_data or screen_data["capital"] != capital or
            screen_data["model_sha256"] != strategy_spec()["model_sha256"] or
            screen_data["profiles"] != [asdict(p) for p in PROFILES] or
            screen_data["policy"] != asdict(policy) or screen_data["costs"] != asdict(costs)):
        raise ValueError("筛选记录与本次设置不符")
    _, choices = select(screen_data["results"])
    if choices != screen_data["chosen"]:
        raise ValueError("候选规则与原筛选记录不符")
    cases = {}
    selected = {(r["cycle"], r["name"]) for r in choices.values()}
    # Apply the same stress tests to every family passing the original screen.
    selected.update((r["cycle"], r["name"]) for r in screen_data["ranking"] if r["acceptable"])
    selected.update([("week", "base"), ("month", "base"), ("month", "p12"), ("week", "p8")])
    # Daily decisions have no weekday phase. Test them separately, including
    # the original 3/4 controls and every profile positive in both earlier years.
    daily = {p.name for p in PROFILES if all(
        screen_data["results"]["daily/"+p.name]["metrics"][y]["net"] > 0 for y in TRAIN_YEARS)}
    daily.update(("base", "four", "four50", "wait3", "no_rank", "min3000", "p8_no_rank"))
    selected.update(("daily", k) for k in daily)
    for cycle, name in sorted(selected):
        for phase in PHASES.get(cycle, ("daily",)):
            for test, amount, fee, opening in (
                    ("normal", capital, costs, False),
                    ("cost", capital, replace(costs, slippage=3*costs.slippage), False),
                    ("open", capital, costs, True),
                    ("small", 30000., costs, False),
                    ("medium", 50000., costs, False)):
                cases[f"{phase}/{name}/{test}"] = Trial(amount, policy, fee, BY_PROFILE[name], phase,
                                                         opening=opening)
            if phase == "daily" or phase == ANCHORS.get(cycle):
                for tag, amount in (("small_cost", 30000.), ("medium_cost", 50000.)):
                    cases[f"{phase}/{name}/{tag}"] = Trial(
                        amount, policy, replace(costs, slippage=3*costs.slippage), BY_PROFILE[name], phase)
                for j in range(5):
                    cases[f"{phase}/{name}/omit{j}"] = Trial(
                        capital, policy, costs, BY_PROFILE[name], phase, omit=j)
    results = replay(cases, END, detail=True)
    write(ROOT / "verification.json", dict(capital=capital, choices=choices, results=results,
                                            model_sha256=screen_data["model_sha256"]))
    for r in choices.values():
        key = f"{ANCHORS[r['cycle']]}/{r['name']}/normal"
        print(key, results[key]["metrics"]["all"], results[key]["december"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="调仓规则和资金利用率对照")
    parser.add_argument("--capital", type=float, required=True)
    parser.add_argument("--confirm", action="store_true", help="锁定筛选结果后才使用 12 月数据")
    args = parser.parse_args()
    if not isfinite(args.capital) or args.capital <= 0:
        parser.error("资金必须为正数")
    try:
        (confirm if args.confirm else screen)(args.capital)
    finally:
        db.close()
