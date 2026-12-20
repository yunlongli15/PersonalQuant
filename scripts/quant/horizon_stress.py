"""Stress the old rule and the strongest historical alternatives. No parameter changes."""
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from personal_quant import db
from scripts.quant.study_horizons import ROOT, TimingAccount, run
from trade_plan.desk import write
from trade_plan.policy import settings

CASES = ("prod/now/open", "prod/none/open", "prod/now/sell_close", "prod/two/open",
         "prod/now/close_limit", "prod/now/close_band", "h5/none/open",
         "h10/now/open", "h3/none/open", "rel3/none/open")


def main():
    policy, fees = settings()
    cases = {}
    for key in CASES:
        for multiple in (1, 3):
            costs = replace(fees, slippage=fees.slippage*multiple)
            for amount in (30000, 50000, 66000):
                cases[f"{key}/{multiple}/{amount}"] = TimingAccount(
                    *key.split("/"), amount, policy, costs)
            for j in range(5):
                cases[f"{key}/{multiple}/miss{j}"] = TimingAccount(
                    *key.split("/"), 66000., policy, costs, omit=j)
    summary = run(cases)
    write(ROOT/"stress.json",summary)


if __name__ == "__main__":
    try:
        main()
    finally:
        db.close()
