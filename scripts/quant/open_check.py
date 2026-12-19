"""Optional online quote check. Last trades are indicative, never recorded as fills."""
from datetime import datetime
from pathlib import Path
import argparse
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant.providers.batch_quote import BatchQuoteProvider
from trade_plan import desk, snapshot
from trade_plan.execution import limits, valid_price


def quote_input(raw):
    ref = raw["prev_close"]
    if not valid_price(ref):
        raise ValueError("无有效前收")
    lower, upper = limits(ref)
    stamp = datetime.strptime(str(raw["quote_time"]), "%Y%m%d%H%M%S")
    return dict(name=str(raw["name"]), prev_close=ref, open=raw["open"],
                price=raw["close"], lower=lower, upper=upper,
                volume=raw["volume_shares"], time=stamp.isoformat(),
                suspended=not valid_price(raw["volume_shares"]))


def main():
    parser = argparse.ArgumentParser(description="只复核计划，不记录成交")
    parser.add_argument("--news", action="store_true", help="只更新隔夜新闻，保留原候选和价格区间")
    parser.add_argument("--confirmed", action="store_true",
                        help="已人工核对最新公告、持仓、现金和未成交委托")
    args = parser.parse_args()
    plan = desk.current()
    symbols = [r["symbol"] for r in plan["rows"]]
    if not symbols:
        print("本期没有待复核标的。", *plan["blockers"])
        return 0
    if args.news:
        for s, status in desk.refresh_media(plan).items():
            print(s, status)
        return 0
    if plan["execution_day"] != str(snapshot.now_cn().date()):
        raise ValueError("今天不是执行日")
    raw = BatchQuoteProvider().fetch_quotes(symbols).quotes.to_dict("records")
    by_symbol = {r["symbol"]: r for r in raw}
    print("按最近成交价试算，涨跌停价按普通主板推算。以券商盘口和可卖余额为准。")
    for s in symbols:
        try:
            quote = quote_input(by_symbol[s])
            check = desk.check_quote(s, quote, args.confirmed, "批量行情复核")
            print(s, quote["time"], quote["price"], check["action"], check["reason"],
                  f"数量上限 {check['quantity']} 股")
        except (KeyError, TypeError, ValueError) as exc:
            print(s, "跳过 · 行情或复核失败", exc)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError) as exc:
        sys.exit(f"暂停复核 · {exc}")
