"""What if a pure ranking sale were deferred by exactly one sellable session?"""
from collections import Counter, defaultdict
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant.providers.qlib_baseline import read_daily_bars
from scripts.quant.horizon_train import ROOT, START, END
from scripts.quant.horizon_risk import name_bans
from trade_plan.desk import read, write
from trade_plan.execution import band, tick, limits
from trade_plan.exit_research import ExitLot, BY_NAME, Session, tradable_bar
from trade_plan.policy import settings


def bucket(rank):
    if rank is None:
        return "out"
    if rank <= 14:
        return "kept"
    return "15-30" if rank <= 30 else "31-50" if rank <= 50 else "51-100" if rank<=100 else "101+"


def main():
    policy, fees = settings()
    record = read(ROOT/"screened.json")["results"]["prod/now/open/base"]
    ledger = {pd.Timestamp(r["day"]):r for r in record["history"]}
    prices = read_daily_bars(START, END, columns=["symbol","trade_date","open","high","low","close","volume","factor"])
    data = pd.read_parquet(ROOT/"predictions.parquet",columns=["symbol","signal","prod"])
    data = data[data["prod"]>0].sort_values(["signal","prod","symbol"],ascending=[True,False,True])
    days = pd.DatetimeIndex([pd.Timestamp(START),*ledger.keys()])
    bans = name_bans(pd.read_parquet(ROOT/"name_events.parquet"),days)
    close = prices.pivot(index="trade_date",columns="symbol",values="close")
    days_data = data.groupby("signal")
    held_names = {x["symbol"] for x in record["events"]}
    bars = {(r.trade_date,r.symbol):r for r in prices[prices.symbol.isin(held_names)].itertuples()}
    dropped, compare = Counter(), []
    def rank(day, symbol):
        ceiling = ledger[day]["equity"] * policy.max_weight
        marks = close.loc[day]
        order = 0
        for s in days_data.get_group(day).symbol:
            if s in bans[day] or band(marks[s],policy)[1]*100>ceiling:
                continue
            order += 1
            if s==symbol:
                return order
        return None
    bought = {}
    for e in record["events"]:
        s = e["symbol"]
        if e["side"]=="buy":
            bought[s] = e
            continue
        buy = bought[s]
        if e["reason"]!="rebalance":
            continue
        d = pd.Timestamp(e["day"])
        i = days.get_loc(d)
        prev = days[i-1]
        nav = ledger[prev]["equity"]
        cap = {"双强":policy.exposure_strong,"分化":policy.exposure_mixed,"双弱":0.}[e["regime"]]
        initial = bars[pd.Timestamp(buy["day"]),s]
        old = bars[prev,s]
        value = e["shares"]*tick(old.close)*old.factor/initial.factor
        if (value > nav*policy.max_weight or nav-ledger[prev]["cash"]>nav*cap or
                e["shares"]!=buy["shares"]):
            dropped["risk_or_partial"]+=1
            continue
        original = rank(prev,s)
        if bucket(original)=="kept":
            dropped["other"]+=1
            continue
        lot = ExitLot(BY_NAME["p3_s4"],initial,e["shares"],policy,fees)
        lot.last = old
        for j in (i,i+1):
            if j>=len(days):
                break
            b = bars.get((days[j],s))
            if not tradable_bar(b):
                break
            ref = tick(lot.last.close*lot.last.factor/b.factor)
            session = Session(str(days[j].date()),e["age"]+(j-i),b.factor/initial.factor,tick(b.open),
                              tick(b.high),tick(b.low),tick(b.close),*limits(ref),float(b.volume))
            lot.advance(session,trim=0 if j==i else lot.remaining)
            lot.last = b
            if not lot.remaining or lot.pending:
                break
        if lot.remaining:
            dropped["blocked_or_unresolved"]+=1
            continue
        sale = lot.sales[0]
        change = sale["gross"]-sale["fee"]-e["gross"]+e["fee"]
        compare.append(dict(symbol=s,day=e["day"],rank=original,group=bucket(original),
                            returned=bucket(rank(d,s))=="kept",delta=change,
                            relative=change/(e["gross"]-e["fee"]),exit=sale["reason"]))
    out = {}
    frame = pd.DataFrame(compare)
    for group, values in frame.groupby("group"):
        out[group]=dict(n=len(values),recovered=float(values.returned.mean()),
                        wait_won=float((values.delta>0).mean()),mean=float(values.relative.mean()),
                        delta=float(values.delta.sum()))
    write(ROOT/"rank_delay.json",dict(omitted=dropped,results=out,events=compare))
    print(dropped,out)


if __name__=="__main__":
    main()
