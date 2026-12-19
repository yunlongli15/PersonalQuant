"""Read local inputs only. Never advance any existing paper ledger."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from trade_plan.desk import ROOT, write
from trade_plan.plan import account_profile
from trade_plan.replay import run


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--capital", type=float, default=account_profile()["capital"])
    parser.add_argument("--archive", action="store_true", help="以新版模型重算已存档的 V1 股票池")
    parser.add_argument("--start")
    parser.add_argument("--end")
    args = parser.parse_args()
    for label, enabled in (("market", True), ("control", False)):
        report = run(args.capital, args.start, args.end, regime=enabled, archive=args.archive)
        path = ROOT / "replay" / f"{label}.json"
        write(path, report)
        print(f"{label} · {report['first_signal']} → {report['last_session']} · "
              f"{len(report['history'])} 个交易日 · 收益 {report['net_return']:.2%} · "
              f"费用 {report['fees']} · {report['counts']} · {path}")
    print(report["limitations"])


if __name__ == "__main__":
    main()
