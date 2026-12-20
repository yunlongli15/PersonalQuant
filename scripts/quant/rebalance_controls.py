"""Post-screen diagnostics, never used to re-fit or automatically deploy a strategy."""
import argparse
from dataclasses import replace
from pathlib import Path
from random import Random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant import db
from pipeline.signals import strategy_spec
from scripts.quant.study_rebalance import END, ROOT, Trial, replay
from trade_plan.desk import read, write
from trade_plan.execution import tick
from trade_plan.policy import settings
from trade_plan.rebalance_research import BY_PROFILE, THREE

PICKS = ("daily/p8_four50", "daily/four50", "daily/p12_four", "M/p12_four", "M/p12", "W-FRI/p12")
DRAWS = 40


def permute(ranking, ceiling, seed, limit):
    """Keep the score slots, randomly reassign the eligible names and their own bands."""
    pool = []
    for item in ranking:
        if 100 * item[3] <= ceiling:
            pool.append(item)
            if len(pool) == limit:
                break
    shuffled = pool.copy()
    Random(seed).shuffle(shuffled)
    return [(row[0], slot[1], row[2], row[3]) for row, slot in zip(shuffled, pool)]


class Permutation(Trial):
    def __init__(self, *args, seed):
        super().__init__(*args)
        self.seed = seed

    def next_plan(self, active, ranking, prior_top, breadth, quotes):
        if self.period in active or self.held:
            value = sum(lot.remaining * tick(lot.last.close) * lot.last.factor / lot.entry.factor
                        for lot in self.held.values())
            ranking = permute(ranking, (self.cash + value) * self.policy.max_weight,
                              f"{self.seed}/{len(self.history)}", self.policy.media_candidates)
        return super().next_plan(active, ranking, prior_top, breadth, quotes)


def check_three(amount, policy, fees):
    cases = {}
    for size in (30000, 40000, 50000, 55000, 60000, 63000, 66000, 69000, 72000, 75000, 80000):
        for multiple in (1, 3):
            costs = replace(fees, slippage=multiple*fees.slippage)
            cases[f"capital/{size}/{multiple}"] = Trial(size, policy, costs, THREE, "daily")
    for seed in range(DRAWS):
        cases[f"shuffle/{seed}"] = Permutation(amount, policy, fees, THREE, "daily", seed=seed)
    for j in range(5):
        for multiple in (1, 3):
            costs = replace(fees, slippage=multiple*fees.slippage)
            cases[f"omit/{j}/{multiple}"] = Trial(amount, policy, costs, THREE, "daily", omit=j)
    cases["open"] = Trial(amount, policy, fees, THREE, "daily", opening=True)
    cases["normal"] = Trial(amount, policy, fees, THREE, "daily")
    results = replay(cases, END, detail=True)
    for k, data in results.items():
        if k != "normal":
            del data["events"], data["history"]
    write(ROOT / "three.json", dict(results=results, capital=amount, draws=DRAWS,
                                    profile=vars(THREE), model_sha256=strategy_spec()["model_sha256"]))


def run(three=False):
    screen = read(ROOT / "screen.json")
    policy, fees = settings()
    amount = screen["capital"]
    if (screen["model_sha256"] != strategy_spec()["model_sha256"] or
            vars(policy) != screen["policy"] or vars(fees) != screen["costs"]):
        raise ValueError("请先使用同一模型、费率及参数完成筛选")
    if three:
        return check_three(amount, policy, fees)
    cases = {}
    for key in PICKS:
        phase, name = key.split("/")
        profile = BY_PROFILE[name]
        for seed in range(DRAWS):
            cases[f"{key}/{seed}"] = Permutation(amount, policy, fees, profile, phase, seed=seed)
    expensive = replace(fees, slippage=3*fees.slippage)
    for grid, base in (("grid", "p8_four50"), ("grid3", "four50")):
        for k in (3, 4, 5):
            for pct in (40, 45, 50):
                profile = replace(BY_PROFILE[base], k=k, turnover=pct/100)
                for tag, size, costs in (("normal", amount, fees), ("small", 30000., fees),
                                         ("medium", 50000., fees), ("cost", amount, expensive),
                                         ("small_cost", 30000., expensive), ("medium_cost", 50000., expensive)):
                    cases[f"{grid}/{k}/{pct}/{tag}"] = Trial(size, policy, costs, profile, "daily")
    results = replay(cases, END)
    write(ROOT / "controls.json", dict(results=results, capital=amount, draws=DRAWS,
                                        model_sha256=screen["model_sha256"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--three", action="store_true", help="单独复核事后发现的三只持仓候选")
    try:
        run(parser.parse_args().three)
    finally:
        db.close()
