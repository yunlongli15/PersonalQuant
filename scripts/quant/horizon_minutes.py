"""Recent time-of-day diagnostics. No live orders and no use of the account file."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from time import sleep

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from personal_quant import config
from scripts.quant.horizon_train import ROOT, PREVIOUS
from scripts.quant.horizon_risk import name_bans
from trade_plan.desk import read, write
from trade_plan.execution import band, limits, tick
from trade_plan.policy import settings
from trade_plan.rebalance_research import THREE, decision
from dataclasses import replace

URL = "https://quotes.sina.cn/cn/api/jsonp_v2.php/=/CN_MarketDataService.getKLineData"


def load(symbol, online, client, *, session_day=None):
    path = (ROOT / "minutes" / (symbol+".json") if session_day is None else
            ROOT / "forward_minutes" / session_day / (symbol+".json"))
    if path.exists():
        return read(path)
    if not online:
        raise ValueError("请先使用 --fetch 获取未缓存的五分钟 K 线")
    config.require_online("分时验证")
    sleep(1.1)
    response = client.get(URL, params=dict(symbol=symbol[-2:].lower()+symbol[:6],
                                           scale=5, ma="no", datalen=1970), timeout=20)
    response.raise_for_status()
    rows = json.loads(response.text.split("=(",1)[1].split(");")[0])
    data = {r["day"]: {k:float(r[k]) for k in ("open","close","volume")} for r in rows}
    if len(data) != len(rows) or not data:
        raise ValueError("分钟线重复或为空")
    if session_day is not None:
        data = {stamp: row for stamp,row in data.items() if stamp.startswith(session_day+" ")}
        if not data:
            return {}
    write(path, data)
    return data


def snapshot(data, day, opening, closing):
    stamps = [f"{day} {t}:00" for t in ("09:35", "14:55", "15:00")]
    if any(s not in data or not data[s]["volume"] > 0 for s in stamps):
        return None
    am, pm, last = [data[s] for s in stamps]
    if tick(am["open"]) != tick(opening) or tick(last["close"]) != tick(closing):
        return None
    return tick(am["close"]), tick(pm["close"])


def run(online=False, shadow=False):
    policy, fees = settings()
    policy = replace(policy, top_k=3, rank_buffer=11, turnover=.45)
    data = pd.read_parquet(ROOT / "market.parquet")
    available = data[data.signal >= "2026-10-22"].set_index(["signal","symbol"]).sort_index()
    scores = pd.read_parquet(ROOT / "predictions.parquet", columns=["signal","symbol","prod"])
    scores = scores[scores.signal >= "2026-10-22"].sort_values(["prod","symbol"],ascending=[False,True])
    days = sorted(scores.signal.unique())
    bans = name_bans(pd.read_parquet(ROOT/"name_events.parquet"),days)
    breadth = pd.read_parquet(PREVIOUS / "eligible.parquet",columns=["signal","sh","sz"])
    breadth = breadth.drop_duplicates().set_index("signal")
    report, skips = [], Counter()
    with requests.Session() as client:
        for date, day, sell in zip(days, days[1:], days[2:]):
            w = breadth.loc[date]
            weak = max(w.sh,w.sz)<.5
            if weak and not shadow:
                continue
            close = available.loc[date].close
            ranked = [(s,p,*band(close[s],policy)) for s,p in scores.loc[
                scores.signal==date,["symbol","prod"]].itertuples(index=False,name=None)
                if p>0 and s not in bans[date]]
            bw = dict(SH=1.,SZ=1.) if weak else dict(SH=w.sh,SZ=w.sz)
            plan,_ = decision(THREE,policy,fees,66000.,{},ranked,bw,
                              set(),{},buy_day=True,week_end=False)
            for row in plan["rows"]:
                symbol = row["symbol"]
                print(str(day.date()), symbol, flush=True)
                if (day,symbol) not in available.index or (sell,symbol) not in available.index:
                    skips["missing"]+=1
                    continue
                b, exit_ = available.loc[day,symbol],available.loc[sell,symbol]
                ref = available.loc[date,symbol]
                if not (b.volume>0 and exit_.volume>0 and b.factor>0 and exit_.factor>0 and
                        tick(ref.close*ref.factor/b.factor)==tick(ref.close) and
                        tick(b.close*b.factor/exit_.factor)==tick(b.close)):
                    skips["corporate_or_halt"]+=1
                    continue
                if tick(exit_.open) <= limits(b.close)[0]:
                    skips["blocked_exit"]+=1
                    continue
                data5 = load(symbol, online, client)
                result = snapshot(data5, str(day.date()), b.open, b.close)
                if result is None:
                    skips["unmatched"]+=1
                    continue
                qty = row["shares"]
                def estimate(price):
                    if not all(row["entry_low"] <= x <= row["entry_high"] for x in (tick(b.open),price)):
                        return None
                    cost = price*qty + tick(fees.buy_cost(price*qty))
                    gross = tick(exit_.open)*qty
                    return (gross-tick(fees.sell_cost(gross)))/cost-1
                am,pm = result
                report.append(dict(symbol=symbol, day=str(day.date()), am=am, pm=pm, opening=tick(b.open),
                                   market_allowed=bool(not weak), am_to_pm=pm/am-1, pm_to_open=tick(exit_.open)/pm-1,
                                   exit=tick(exit_.open), morning=estimate(am), late=estimate(pm)))
    write(ROOT / ("minute_shadow.json" if shadow else "minute_check.json"),dict(rows=report,skips=skips))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--fetch",action="store_true")
    parser.add_argument("--shadow",action="store_true",help="另外观察双弱日的影子样本，不视为可交易")
    args = parser.parse_args()
    run(args.fetch,args.shadow)
