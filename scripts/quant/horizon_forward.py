"""Compare 09:35 and 14:55 only on immutable three-stock paper watch lists."""
import argparse
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean
import sys

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.quant.exit_account import prices
from scripts.quant.horizon_minutes import ROOT, load, snapshot
from scripts.quant.rebalance_paper import FOLDER, contract, new_books, restore
from trade_plan.desk import read, write
from trade_plan.execution import blocked, check_entry, limits, tick
from trade_plan.snapshot import now_cn, reader

KEY = "daily/three45"


def opportunity(row, ref, entry, exit_bar, data, fees):
    if entry is None or exit_bar is None:
        return dict(group="缺行情或停牌")
    if (tick(ref["close"]*ref["factor"]/entry.factor) != tick(ref["close"]) or
            tick(entry.close*entry.factor/exit_bar.factor) != tick(entry.close)):
        return dict(group="公司行为待核对")
    points = snapshot(data, str(entry.trade_date.date()), entry.open, entry.close)
    if points is None:
        return dict(group="分时缺失或与日线不符")
    sale = tick(exit_bar.open)
    issue = blocked("SELL", sale, *limits(entry.close), float(exit_bar.volume), False)
    qty = row["shares"]
    values = {}
    for name, price in zip(("morning","late"),points):
        reason = check_entry(row, tick(entry.open), price, *limits(ref["close"]), float(entry.volume), False)
        net = None
        if not reason and not issue:
            gross = qty*sale
            paid = qty*price + tick(fees.buy_cost(qty*price))
            net = (gross-tick(fees.sell_cost(gross)))/paid-1
        values[name] = dict(price=price, reason=reason, net=net)
    group = {(True,True):"两边均合格",(True,False):"仅早盘",(False,True):"仅尾盘",(False,False):"均不合格"}
    return dict(group=group[not values["morning"]["reason"],not values["late"]["reason"]],
                opening=tick(entry.open), next_open=sale, exit_issue=issue, **values)


def watchlist(record):
    if not record["simulation"] or datetime.fromisoformat(record["observed_at"]) >= datetime.fromisoformat(
            record["execution_day"]+"T09:30:00"):
        raise ValueError("名单未在开盘前冻结")
    plan = record["plans"][KEY]
    for row in plan["rows"]:
        if row["action"] != "WATCH":
            continue
        if plan["blockers"] or record["source_issues"].get(row["symbol"][-2:]):
            raise ValueError("候选存在未处理的买入限制")
        yield row


def run(online=False):
    books = new_books(True)
    records = [read(p) for p in sorted((FOLDER/"three").glob("????-??-??.json"))]
    if not records:
        raise ValueError("请先建立三只持仓模拟账本")
    restore(books,records,contract(books))
    pending = sum(len(list(watchlist(r))) for r in records[-2:])
    results = []
    with requests.Session() as client:
        for sig, entry, sale in zip(records,records[1:],records[2:]):
            rows = list(watchlist(sig))
            if not rows:
                continue
            days = pd.DatetimeIndex([entry["as_of"],sale["as_of"]])
            if days[-1].date() > now_cn().date():
                raise ValueError("禁止提前检查未来交易日")
            with reader() as conn:
                market = dict(prices(days,conn))
            for row in rows:
                s = row["symbol"]
                b, e = [market.get(d,{}).get(s) for d in days]
                data = load(s,online,client,session_day=entry["as_of"]) if b and e else {}
                outcome = opportunity(row,sig["bars"][s],b,e,data,books[KEY].costs)
                results.append(dict(symbol=s,signal=sig["as_of"],entry=entry["as_of"],
                                    sale=sale["as_of"],**outcome))
    paired = [r for r in results if r["group"]=="两边均合格" and not r["exit_issue"]]
    stats = dict(last_signal=records[-1]["as_of"],frozen=len(records), pending=pending,
                 groups=dict(Counter(r["group"] for r in results)), paired=len(paired),
                 blocked_exits=sum(bool(r.get("exit_issue")) for r in results),
                 morning=mean(r["morning"]["net"] for r in paired) if paired else None,
                 late=mean(r["late"]["net"] for r in paired) if paired else None)
    write(ROOT/"forward_times.json",dict(stats=stats,rows=results))
    print(stats)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--fetch",action="store_true",help="补取已完成交易日的五分钟行情")
    run(parser.parse_args().fetch)
