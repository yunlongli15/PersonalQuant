"""Publish a local next-session review plan. Capital overrides are previews only."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def generate(online=True, capital=None, top_k=None):
    from trade_plan import desk

    plan = desk.build(online=online, capital=capital, top_k=top_k)
    note = desk.summary(plan)
    if not plan["simulation"]:
        desk.publish(plan)
        path = desk.ROOT / "plans" / f"{plan['as_of']}.md"
        print(f"复核记录 {path}")
    else:
        print("仅模拟，不写入账户计划")
    print(note)
    return plan


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--capital", type=float, help="只做空仓模拟，不覆盖账户计划")
    ap.add_argument("--top-k", type=int)
    ap.add_argument("--offline", action="store_true")
    args = ap.parse_args()
    try:
        generate(not args.offline, args.capital, args.top_k)
    except (ValueError, OSError, KeyError) as exc:
        print(f"暂停生成 · {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
