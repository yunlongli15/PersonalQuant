"""Separate append-only paper accounts. Run after each close before the next open."""
import argparse
from dataclasses import asdict, replace
from datetime import date, datetime, time
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import signals
from scripts.quant.exit_account import Account, prices
from scripts.quant.rebalance_inputs import ROOT
from trade_plan import snapshot
from trade_plan.decision import make_plan
from trade_plan.desk import check_clock, read
from trade_plan.exit_research import BY_NAME
from trade_plan.policy import Position, settings
from trade_plan.rebalance_research import BY_PROFILE, THREE

FOLDER = ROOT / "forward"
BOOKS = ("M/p12", "M/p12_four", "M/base", "daily/p8_four50", "daily/base")
FIELDS = ("open", "high", "low", "close", "factor", "volume")


def new_books(three=False):
    policy, costs = settings()
    result = {}
    for key in (("daily/three45",) if three else BOOKS):
        phase, name = key.split("/")
        p = THREE if three else BY_PROFILE[name]
        rule = BY_NAME[p.exit_rule]
        params = replace(policy, top_k=p.k, rank_buffer=p.rank-p.k, turnover=p.turnover,
                         take_profit=rule.take/100, stop_loss=rule.stop/100, max_sessions=None)
        result[key] = Account(66000., params, costs, rule, period=phase)
    return result


def contract(books):
    return dict(version=1, model=signals.strategy_spec()["model_sha256"],
                accounts={key: dict(capital=b.capital, policy=asdict(b.policy),
                                    costs=asdict(b.costs), rule=asdict(b.rule))
                          for key, b in books.items()})


def bars(data):
    day = pd.Timestamp(data["as_of"])
    return {s: SimpleNamespace(symbol=s, trade_date=day, **values)
            for s, values in data["bars"].items()}


def settle(books, previous, quotes, day, indices):
    if previous["execution_day"] != str(day.date()) or snapshot.next_session(
            date.fromisoformat(previous["as_of"])) != day.date():
        raise ValueError("前瞻记录缺日，禁止事后补选或跳日成交")
    last = bars(previous)
    for key, b in books.items():
        b.execute(previous["plans"][key], last, quotes, day, indices)
    return {key: dict(day=b.history[-1], fills=[e for e in b.events if e["day"] == str(day.date())],
                      skipped_total=dict(b.skipped)) for key, b in books.items()}


def restore(books, records, spec):
    previous, indices = None, {}
    for item in records:
        stamp = pd.Timestamp(item["as_of"])
        if not item.get("simulation") or item["contract"] != spec or stamp in indices:
            raise ValueError("前瞻账本参数或日期不一致")
        indices[stamp] = len(indices)
        if previous is not None:
            ledger = settle(books, previous, bars(item), stamp, indices)
            if ledger != item["settled"]:
                raise ValueError("历史模拟成交复算不一致")
        previous = item
    return previous, indices


def progress(records, key):
    """Count completed position cycles (a partial reduction is not a round trip)."""
    capital = records[0]["contract"]["accounts"][key]["capital"]
    equity = peak = capital
    drawdown = fees = 0.
    sessions = closed = 0
    positions = {}
    for record in records[1:]:
        ledger = record["settled"][key]
        sessions += 1
        for fill in ledger["fills"]:
            s = fill["symbol"]
            sign = 1 if fill["side"] == "buy" else -1
            positions[s] = positions.get(s, 0) + sign * fill["shares"]
            if positions[s] < 0:
                raise ValueError("模拟卖出超过持仓")
            if positions[s] == 0:
                closed += 1
        equity = ledger["day"]["equity"]
        peak = max(peak, equity)
        fees += ledger["day"]["fees"]
        drawdown = min(drawdown, equity / peak - 1)
    return dict(sessions=sessions, closed=closed, net=equity/capital-1, fees=fees,
                drawdown=drawdown, review_due=sessions >= 60 and closed >= 30)


def show(three):
    result = run(three)
    folder = FOLDER / "three" if three else FOLDER
    records = [read(p) for p in sorted(folder.glob("????-??-??.json"))]
    print(result["as_of"], "→", result["execution_day"], result["breadth"], result["source_issues"])
    for name, plan in result["plans"].items():
        status = progress(records, name)
        print(name, "选股" if plan["rotate"] else "只检查风险", plan["capital"],
              "模拟候选", sum(r["action"] == "WATCH" for r in plan["rows"]), plan["blockers"])
        print("  已结算 {sessions} 日，完整往返 {closed} 笔，净收益 {net:+.2%}，"
              "最大回撤 {drawdown:.2%}，总成本 {fees:,.2f} 元".format(**status),
              "到期复核，禁止自动启用" if status["review_due"] else "尚未达到复核样本量")


def preview(b, day, execution, df, inputs, media, issues, now):
    days, close, breadth, hits = inputs
    marks, positions, pending = close.copy(), {}, {}
    for s, lot in b.held.items():
        positions[s] = Position(lot.remaining, lot.cost, lot.entry.trade_date.date(), lot.remaining)
        if s in marks:
            marks[s] *= lot.last.factor / lot.entry.factor
        if lot.pending:
            pending[s] = {"take": "止盈", "stop": "止损"}.get(lot.pending[0], "待减仓")
    rotate = b.period == "daily" or (day.year, day.month) != (execution.year, execution.month)
    plan = make_plan(day, execution, df, (days, marks, breadth, hits), b.cash, positions,
                     b.policy, b.costs, cutoff=now, pending=pending, media=media,
                     source_issues=issues, rotate=rotate)
    keep = ("rows", "blockers", "regime", "cash", "capital", "exposure_cap")
    return dict(simulation=True, rotate=rotate, **{k: plan[k] for k in keep})


def run(three=False):
    state = signals.signals_state()
    day = date.fromisoformat(state["as_of"])
    books = new_books(three)
    folder = FOLDER / "three" if three else FOLDER
    spec = contract(books)
    now = snapshot.now_cn()
    if (state["strategy"] != signals.PRODUCTION_STRATEGY or spec["model"] != state["model_sha256"]
            or not datetime.combine(day, time(15)) <= datetime.fromisoformat(state["computed_at"]) <= now):
        raise ValueError("信号版本或生成时间异常")
    records = [read(p) for p in sorted(folder.glob("????-??-??.json"))]
    previous, indices = restore(books, records, spec)
    if previous and previous["as_of"] == str(day):
        return previous  # never rewrite a pre-open observation
    execution = snapshot.next_session(day)
    check_clock(day, execution, now)
    df = snapshot.read_signals(day)
    with snapshot.reader() as conn:
        if str(conn.execute("SELECT max(trade_date) FROM daily_bars").fetchone()[0])[:10] != str(day):
            raise ValueError("信号与行情日期不一致")
        inputs = snapshot.market(conn, day, now, next(iter(books.values())).policy)
        stamp, quotes = next(prices(pd.DatetimeIndex([day]), conn))
    indices[stamp] = len(indices)
    needed = set()
    ledger = {}
    if previous:
        needed.update(r["symbol"] for p in previous["plans"].values() for r in p["rows"])
        ledger = settle(books, previous, quotes, stamp, indices)
        for b in books.values():
            b.reconcile()
    media = read(snapshot.ROOT / "press" / f"{day}.json", {})
    issues = snapshot.source_issues(day)
    plans = {key: preview(b, day, execution, df, inputs, media, issues, now)
             for key, b in books.items()}
    needed.update(r["symbol"] for p in plans.values() for r in p["rows"])
    if any(r["symbol"] not in quotes for p in plans.values() for r in p["rows"]
           if r["action"] == "WATCH"):
        raise ValueError("待模拟买入股票缺少有效价格")
    check_clock(day, execution, snapshot.now_cn())
    record = dict(simulation=True, contract=spec, as_of=str(day), execution_day=str(execution),
                  observed_at=now.isoformat(), signal_at=state["computed_at"],
                  breadth=inputs[2], source_issues=issues, plans=plans, settled=ledger,
                  bars={s: {k: float(getattr(quotes[s], k)) for k in FIELDS}
                        for s in sorted(needed) if s in quotes})
    folder.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(record, allow_nan=False, ensure_ascii=False, indent=2)
    with (folder / f"{day}.json").open("x", encoding="utf-8") as f:
        f.write(payload)
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--three", action="store_true", help="只运行独立的三只持仓方案")
    group.add_argument("--all", action="store_true", help="运行三只组和全部对照账户")
    args = parser.parse_args()
    if args.all or args.three:
        show(True)
    if not args.three:
        show(False)
