"""Costed daily portfolios. The same signal and account must precede every timing choice."""
import argparse
from collections import ChainMap
from dataclasses import replace
from itertools import islice
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant import db
from scripts.quant.horizon_train import ROOT, HORIZONS, PREVIOUS, START, END
from scripts.quant.horizon_risk import name_bans
from scripts.quant.exit_account import prices
from scripts.quant.study_rebalance import Trial
from trade_plan.desk import read, write
from trade_plan.execution import band, limits, tick
from trade_plan.policy import exposure, settings
from trade_plan.rebalance_research import THREE

MODELS = ("prod", *(f"h{h}" for h in HORIZONS), *(f"rel{h}" for h in HORIZONS))
RULES = {
    "now": THREE,
    "wide": replace(THREE, rank=30),
    "two": replace(THREE, misses=2),
    "three": replace(THREE, misses=3),
    "cliff": replace(THREE, misses=2),
    "none": replace(THREE, rank_schedule="none"),
}
TIMES = ("open", "close_limit", "close_band", "sell_close")


def change_entry(plan, quotes, timing):
    """A previous-night watch list only. Force the same opening band in both arms.
    close_limit uses a precommitted upper limit even on an adverse afternoon drop.
    close_band is an idealised final-price screen, not a guaranteed auction fill.
    """
    if timing not in ("close_limit", "close_band", "close_only", "wide_close"):
        return plan, quotes
    rows, overrides = [], {}
    for row in plan["rows"]:
        s = row["symbol"]
        if row["action"] == "WATCH" and s in quotes:
            bar = quotes[s]
            if timing in ("close_limit", "close_band") and not row["entry_low"] <= tick(bar.open) <= row["entry_high"]:
                continue
            if timing == "close_limit":
                row = dict(row, entry_low=0.)
            overrides[s] = bar._replace(open=bar.close)
        rows.append(row)
    return dict(plan, rows=rows), ChainMap(overrides, quotes)


class TimingAccount(Trial):
    def __init__(self, model, rule, timing, capital, policy, fees, omit=None):
        super().__init__(capital, policy, fees, RULES[rule], "daily", omit=omit)
        self.model, self.variant, self.timing = model, rule, timing

    def next_plan(self, active, ranking, prior_top, breadth, quotes):
        if self.timing in ("wide_open", "wide_close"):
            # Size both arms before the session at the upper price limit. No morning
            # filter, no sizing with a closing price that was not yet observable.
            ranking = [(s, score, *limits(quotes[s].close)) for s, score, _, _ in ranking]
        values = {s: x.remaining*tick(x.last.close)*x.last.factor/x.entry.factor for s,x in self.held.items()}
        nav = self.cash + sum(values.values())
        if self.variant == "cliff" and values:
            ceiling = nav*self.policy.max_weight
            top = set(islice((s for s, _, _, hi in ranking if hi * 100 <= ceiling), 50))
            # Outside the first 50 eligible positives, exit immediately.
            # Ranks 15 through 50 get one additional daily observation.
            for s in values.keys() - top:
                self.misses[s] = max(1, self.misses.get(s, 0))
        plan = super().next_plan(active, ranking, prior_top, breadth, quotes)
        cap = exposure(breadth, self.policy)[1]
        if self.timing == "sell_close" and sum(values.values()) <= cap * nav:
            for row in plan["rows"]:
                if (row.get("rank_exit") and row["shares"] and
                        values[row["symbol"]] <= nav*self.policy.max_weight):
                    row["rank_at_close"] = True
        return plan

    def execute(self, plan, last, quotes, day, day_indices):
        revised, market = change_entry(plan, quotes, self.timing)
        self.skipped["尾盘组开盘越界"] += len(plan["rows"]) - len(revised["rows"])
        super().execute(revised, last, market, day, day_indices)


def tests():
    policy, fees = settings()
    if policy.max_sessions is not None or (policy.take_profit, policy.stop_loss) != (.03, .04):
        raise ValueError("请核对候选止盈止损及到期设置")
    stress = replace(fees, slippage=3*fees.slippage)
    for model in MODELS:
        for rule in RULES:
            for timing in TIMES:
                for tag, costs in (("base", fees), ("cost", stress)):
                    yield "/".join([model, rule, timing, tag]), TimingAccount(
                        model, rule, timing, 66000., policy, costs)


def choose(results):
    # Never pick by 2026, nor the untradeable exact-close screen.
    rows = []
    for key, result in results.items():
        if not key.endswith("/base") or "close_band" in key:
            continue
        stressed = results[key[:-4]+"cost"]["metrics"]
        normal = result["metrics"]
        m = normal["history"]
        lower = min(normal[y]["net"] for y in ("2024", "2025"))
        eligible = (lower > 0 and stressed["history"]["net"] > 0 and
                    m["max_drawdown"] >= -.10 and m["entry_dates"] >= 40)
        rows.append(dict(key=key, eligible=eligible, weaker_year=lower,
                         pressure=stressed["history"]["net"], fees=m["fees"]))
    return sorted(rows, key=lambda r: (not r["eligible"], -r["weaker_year"], -r["pressure"], r["fees"]))


def run(accounts, save_details=False, *, screened=True, extra_bans=None):
    meta = read(ROOT / "fit.json")
    scores = pd.read_parquet(ROOT / "predictions.parquet")
    if (meta["rows"] != len(scores) or meta["data"]["every"] != 1 or
            not np.isfinite(scores[list(MODELS)]).all().all() or scores.duplicated(["signal", "symbol"]).any()):
        raise ValueError("每日评分未就绪")
    breadth = pd.read_parquet(PREVIOUS / "eligible.parquet", columns=["signal", "sh", "sz"])
    breadth = breadth.drop_duplicates().set_index("signal").sort_index()
    days = pd.DatetimeIndex(breadth.index)
    if (not days.is_unique or set(scores.signal) != set(days) or
            str(days[-1].date()) != END or str(days[0].date()) != START):
        raise ValueError("复核日期不一致")
    daily = scores.groupby("signal", sort=False)
    banned = name_bans(pd.read_parquet(ROOT/"name_events.parquet"), days) if screened else {}
    models = set(a.model for a in accounts.values())
    policy, _ = settings()
    idx, last, plans = {day:i for i,day in enumerate(days)}, {}, {}
    for i, (day, quotes) in enumerate(prices(days, db.connect())):
        if day != days[i]:
            raise ValueError("行情缺日")
        if i:
            for key, account in accounts.items():
                account.execute(plans[key], last, quotes, day, idx)
        if i+1 == len(days):
            break
        cross = daily.get_group(day)
        blocked = banned.get(day, set()) | (extra_bans or {}).get(day, set())
        if blocked:
            cross = cross[~cross.symbol.isin(blocked)]
        symbol = cross.symbol.to_numpy()
        bands = {s: band(quotes[s].close, policy) for s in symbol if s in quotes}
        ranking = {}
        for name in models:
            sc = cross[name].to_numpy()
            order = np.lexsort((symbol, -sc))
            ranking[name] = [(symbol[j], float(sc[j]), *bands[symbol[j]]) for j in order
                             if sc[j] > 0 and symbol[j] in bands]
        bw = dict(SH=float(breadth.sh.iloc[i]), SZ=float(breadth.sz.iloc[i]))
        plans = {key: a.next_plan({"daily"}, ranking[a.model], set(), bw, quotes)
                 for key, a in accounts.items()}
        last = quotes
        if not i % 100:
            print(day, len(accounts), flush=True)
    if any(len(a.history) != len(days)-1 for a in accounts.values()):
        raise ValueError("账户回放缺日")
    results = {}
    for key, account in accounts.items():
        data = account.summary(save_details or (key.endswith("/base") and "/now/" in key))
        data["stale_days"] = sum(row["stale"] > 0 for row in account.history)
        data["unpriced_end"] = account.history[-1]["stale"]
        results[key] = data
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-screen", action="store_true")
    screen = not parser.parse_args().no_screen
    result = run(dict(tests()), screened=screen)
    selection = choose(result)
    path = "screened.json" if screen else "accounts.json"
    write(ROOT / path, dict(results=result, selection=selection, screened=screen))
    print("selected", selection[:3])


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close()
