"""Separate the effect of the price band from the choice of entry time."""
from dataclasses import replace
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from personal_quant import db
from scripts.quant.study_horizons import ROOT, TimingAccount, run
from trade_plan.desk import read, write
from trade_plan.policy import settings


def interval(a, b, n=4000, block=20):
    """Descriptive paired circular bootstrap. Both arms use identical date blocks."""
    if [r["day"] for r in a["history"]] != [r["day"] for r in b["history"]]:
        raise ValueError("账户交易日期不同")
    def increments(x):
        return np.diff(np.log([x["metrics"]["all"]["start"]] + [r["equity"] for r in x["history"]]))
    left, right = increments(a), increments(b)
    size = len(left)
    seed = np.random.default_rng(20261218)
    start = seed.integers(size, size=(n, (size+block-1)//block))
    index = ((start[:,:,None]+np.arange(block)) % size).reshape(n,-1)[:,:size]
    spread = np.exp(left[index].sum(axis=1)) - np.exp(right[index].sum(axis=1))
    return np.quantile(spread, [.025, .975]).tolist()


def main():
    policy, fees = settings()
    accounts = {}
    for timing in ("open", "close_limit", "close_only", "close_band", "sell_close", "wide_open", "wide_close"):
        for rule in (("now", "two", "wide", "none") if timing=="open" else ("now",)):
            for key, cost in (("base",fees),("cost",replace(fees,slippage=3*fees.slippage))):
                accounts[f"{rule}/{timing}/{key}"] = TimingAccount("prod",rule,timing,66000.,policy,cost)
    results = run(accounts, save_details=True)
    main_results = read(ROOT/"screened.json")["results"]
    bands = {}
    for key, output in results.items():
        if "prod/"+key in main_results and output["metrics"] != main_results["prod/"+key]["metrics"]:
            raise ValueError("独立回放与原账户不一致")
        if not key.endswith("/base"):
            continue
        reference = "now/wide_open/base" if "wide_close" in key else "now/open/base"
        bands[key] = dict(reference=reference, interval=interval(output,results[reference]))
        print(key, round(output["metrics"]["all"]["net"]*100,2), bands[key], flush=True)
    write(ROOT/"timing.json",dict(results={k:r["metrics"] for k,r in results.items()}, comparisons=bands))


if __name__=="__main__":
    try:
        main()
    finally:
        db.close()
