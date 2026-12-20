"""Local decision desk. Plans, external headlines and human review are separate."""
from dataclasses import replace
from datetime import date, datetime, time
import json
from uuid import uuid4

from news.screening import evidence, fetch_press, media_coverage
from personal_quant import config
from pipeline import signals
from . import snapshot
from .decision import candidates, make_plan
from .execution import SELL_AT_LIMIT, blocked, price_exit, review
from .policy import MAIN, settings

ROOT = snapshot.ROOT


def read(path, default=None):
    return json.loads(path.read_text("utf-8")) if path.exists() else default


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{uuid4().hex}.tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False,
                              default=str, indent=2), encoding="utf-8")
    tmp.replace(path)


def audit(day, kind, value):
    stamp = snapshot.now_cn().isoformat(timespec="seconds")
    write(ROOT / "audit" / str(day) / f"{kind}_{uuid4().hex}.json",
          {"at": stamp, "kind": kind, "data": value})


def account_data():
    return read(ROOT / "account.json", {})


def _exit_file(symbol, bought):
    # A different purchase of the same security starts a new holding.
    return ROOT / "pending" / symbol / f"{bought}.json"


def pending_exits(positions):
    result = {}
    for symbol, pos in positions.items():
        saved = read(_exit_file(symbol, pos.bought))
        if saved and saved["reason"] in ("止盈", "止损"):
            result[symbol] = saved["reason"]
    return result


def confirm(day, cash, holdings, excludes):
    positions = []
    for line in holdings.splitlines():
        if line.strip():
            symbol, qty, cost, bought, available = line.split()
            positions.append({"symbol": symbol.upper(), "shares": int(qty), "cost": float(cost),
                              "bought": bought, "sellable": int(available)})
    veto = {}
    for line in excludes.splitlines():
        if line.strip():
            symbol, reason = line.split(maxsplit=1)
            if not MAIN.fullmatch(symbol.upper()):
                raise ValueError("排除代码需含 .SH 或 .SZ")
            veto[symbol.upper()] = reason
    account = dict(as_of=day, cash=cash, positions=positions, veto=veto)
    if day != signals.signals_state().get("as_of"):
        raise ValueError("页面信号已变化，请刷新后再确认")
    d = date.fromisoformat(day)
    check_clock(d, snapshot.next_session(d), snapshot.now_cn())
    with snapshot.reader() as conn:
        days = [r[0] for r in conn.execute(
            "SELECT DISTINCT trade_date FROM trading_calendar WHERE is_open AND trade_date <= ?",
            [d]).fetchall()]
    snapshot.parse_account(account, d, days)
    audit(day, "account", account)
    write(ROOT / "account.json", account)


def check_clock(day, execution, now, require_evening=True):
    if now < datetime.combine(day, time(15, 5)):
        raise ValueError("尚未收盘或信号来自未来")
    if now >= datetime.combine(execution, time(15)):
        raise ValueError(f"信号 {day} 已过期，执行日为 {execution}。先更新行情与信号")
    if require_evening and now >= datetime.combine(execution, time(9, 30)):
        raise ValueError("开盘后禁止重新选股，请读取开盘前已保存的计划")


def build(*, online=False, capital=None, top_k=None):
    """Use a confirmed closing balance. An unconfirmed balance is preview-only."""
    from .plan import account_profile
    policy, costs = settings()
    if top_k is not None:
        policy = replace(policy, top_k=top_k)
    state = signals.signals_state()
    day = date.fromisoformat(state["as_of"])
    now = snapshot.now_cn()
    execution = snapshot.next_session(day)
    check_clock(day, execution, now)
    if (state.get("strategy") != signals.PRODUCTION_STRATEGY or
            state.get("model_sha256") != signals.strategy_spec().get("model_sha256")):
        raise ValueError("模型或版本已更新，请重新生成信号")
    computed = datetime.fromisoformat(state["computed_at"])
    if computed < datetime.combine(day, time(15)) or computed > now:
        raise ValueError("评分时间早于收盘或晚于当前时间")
    df = snapshot.read_signals(day)
    account = account_data()
    blockers = []
    if capital is not None:
        account = dict(as_of=str(day), cash=capital, positions=[], veto={})
    if account.get("as_of") != str(day):
        blockers.append("未核对本次信号日的现金、持仓和可卖股数")
        account = dict(cash=account_profile()["capital"], positions=[], veto={})
    with snapshot.reader() as conn:
        last = conn.execute("SELECT max(trade_date) FROM daily_bars").fetchone()[0]
        if not last or str(last)[:10] != str(day):
            raise ValueError("行情与信号日期不一致")
        inputs = snapshot.market(conn, day, now, policy)
        days, close, _, hits = inputs
        cash, positions = snapshot.parse_account(account, day, days)
    equity = cash + sum(p.shares * close.get(s, p.cost) for s, p in positions.items())
    pool, _ = candidates(df, close, equity, policy, account["veto"], hits, policy.media_candidates)
    path = ROOT / "press" / f"{day}.json"
    if online and not config.is_offline():
        symbols = list(dict.fromkeys([*positions, *pool]))
        media = fetch_press(symbols, clock=snapshot.now_cn, names=df.set_index("symbol").name.to_dict())
        write(path, media)
    else:
        media = read(path, {})
    now = snapshot.now_cn()
    check_clock(day, execution, now)
    plan = make_plan(day, execution, df, inputs, cash, positions, policy, costs,
                     veto=account["veto"], media=media, source_issues=snapshot.source_issues(day),
                     blockers=blockers, cutoff=now, pending=pending_exits(positions))
    plan.update(model_sha256=state["model_sha256"], signal_at=state["computed_at"],
                generated_at=now.isoformat(timespec="seconds"), account=account,
                simulation=capital is not None, top_k=policy.top_k,
                media_status={s: v["status"] for s, v in media.items()})
    return plan


def publish(plan):
    if plan.get("simulation") or plan.get("replay"):
        raise ValueError("研究模拟不得覆盖账户计划")
    day = plan["as_of"]
    if plan.get("version") != 2 or plan.get("signal_version") != signals.PRODUCTION_STRATEGY:
        raise ValueError("拒绝写入旧版本计划")
    for row in plan["rows"]:
        if row.get("bought") and row.get("exit_reason") in ("止盈", "止损"):
            path = _exit_file(row["symbol"], row["bought"])
            if not path.exists():
                write(path, {"reason": row["exit_reason"], "day": day, "source": "收盘"})
    audit(day, "plan", plan)
    write(ROOT / "plans" / f"{day}.json", plan)
    path = ROOT / "plans" / f"{day}.md"
    path.write_text(summary(plan), encoding="utf-8")
    signals.save_portfolio_state(day, plan)
    return plan


def current():
    state = signals.signals_state()
    day = date.fromisoformat(state["as_of"])
    execution = snapshot.next_session(day)
    check_clock(day, execution, snapshot.now_cn(), require_evening=False)
    plan = read(ROOT / "plans" / f"{day}.json")
    if not plan or plan.get("version") != 2 or plan.get("execution_day") != str(execution):
        raise ValueError("尚无本期计划，请先刷新数据并核对账户")
    if (state.get("strategy") != plan["signal_version"] or
            plan.get("model_sha256") != signals.strategy_spec().get("model_sha256") or
            state["computed_at"] != plan.get("signal_at")):
        raise ValueError("信号已更新，请重建计划")
    if plan["account"].get("as_of") and plan["account"] != account_data():
        raise ValueError("账户已变化，请重新生成计划")
    for row in plan["rows"]:
        if not row.get("bought"):
            continue
        saved = read(_exit_file(row["symbol"], row["bought"]))
        if saved:
            reason = saved["reason"]
            row.update(action="SELL", exit_reason=reason, shares=row["sellable"],
                       target_weight=0.0,
                       reasons=[f"{saved['day']} 已触发{reason}，请核对剩余持仓",
                                *row["reasons"][1:]])
    return plan


def refresh_media(plan):
    """Refresh headlines without selecting replacements or changing the band."""
    symbols = [r["symbol"] for r in plan["rows"]]
    latest = fetch_press(symbols, clock=snapshot.now_cn,
                         names={r["symbol"]:r.get("name") for r in plan["rows"]})
    write(ROOT / "overnight" / f"{plan['as_of']}.json", latest)
    audit(plan["as_of"], "overnight", latest)
    return {s: media_issue(latest, s, plan) or "未命中风险标题" for s in symbols}


def media_issue(latest, symbol, plan):
    item = latest.get(symbol, {})
    issue = media_coverage(item, snapshot.now_cn(), plan["policy"]["news_days"], symbol)
    if issue:
        return issue
    hits = evidence(item["items"], snapshot.now_cn(), plan["policy"]["news_days"])
    return hits[symbol][0]["title"] if symbol in hits else ""


def check_quote(symbol, quote, confirmed, note):
    plan = current()
    row = next((r for r in plan["rows"] if r["symbol"] == symbol), None)
    if not row:
        raise ValueError("标的不在本期计划")
    risk = "、".join(plan["blockers"])
    day = date.fromisoformat(plan["as_of"])
    risk = risk or snapshot.source_issues(day).get(symbol[-2:], "")
    latest = read(ROOT / "overnight" / f"{plan['as_of']}.json")
    if latest is not None:
        risk = risk or media_issue(latest, symbol, plan)
    with snapshot.reader() as conn:
        from news.screening import official
        now = snapshot.now_cn()
        hits = official(conn, now, plan["policy"]["news_days"])
        if symbol in hits:
            risk = hits[symbol][0]["title"]
    # A previously observed trigger stays active until the user reports a
    # different position. Never infer a fill from a quote or an audit entry.
    pending_file = _exit_file(symbol, row["bought"]) if row.get("bought") else None
    action, why = review(row, quote, snapshot.now_cn(), plan["execution_day"], confirmed, risk)
    if pending_file and not pending_file.exists() and action in ("可复核卖出", "待卖"):
        px = quote.get("price")
        cause = price_exit(px, row["target_price"], row["stop_loss"])
        issue = blocked("SELL", px, quote.get("lower"), quote.get("upper"),
                        quote.get("volume"), quote.get("suspended"))
        if cause and issue in (None, SELL_AT_LIMIT):
            write(pending_file, {"reason": cause, "day": plan["execution_day"],
                                 "source": "报价", "quote": quote})
    # A rejected price cannot become eligible again when it drifts back.
    cancelled = ROOT / "cancelled" / plan["execution_day"] / f"{symbol}.json"
    if row["action"] == "WATCH":
        if cancelled.exists():
            action, why = "放弃", read(cancelled)["reason"]
        elif action == "放弃" and confirmed and not risk:
            write(cancelled, {"reason": why, "quote": quote})
    quantity = row["shares"]
    if action == "可复核卖出" and why in ("止盈", "止损", "到期"):
        quantity = row["sellable"]
    if action not in ("可复核买入", "可复核卖出"):
        quantity = 0
    result = dict(symbol=symbol, action=action, reason=why, quantity=quantity, note=note,
                  confirmed=confirmed, quote=quote, plan_at=plan["generated_at"])
    audit(plan["as_of"], "review", result)
    return result


def summary(plan):
    lines = [f"# 次日复核 · {plan['as_of']} → {plan['execution_day']}",
             f"市场 {plan['regime']}，目标上限 {plan['exposure_cap']:.0%}。"
             f"可用现金 {plan['cash']:.2f}，预留买入费用 {plan['estimated_fees']:.2f} 元。",
             "仅作人工复核。先查持仓，开盘越界整日放弃。请在交易计划页检查最新状态。"]
    lines.extend(plan["blockers"])
    lines.extend(plan["source_issues"].values())
    for r in plan["rows"]:
        detail = (f"仅观察 {r['entry_low']:.2f}–{r['entry_high']:.2f}，最多 {r['shares']} 股"
                  if r["action"] == "WATCH" else
                  f"{r['exit_reason'] or '持有观察'}，可卖 {r['sellable']} 股，"
                  f"止盈 {r['target_price']:.2f}，止损 {r['stop_loss']:.2f}")
        lines.append(f"- {r['symbol']} {detail}")
    if not plan["rows"]:
        lines.append("本期无可复核标的。请查看公告、新闻和资金筛选记录。")
    lines.extend(f"- 跳过 {r['symbol']} · {r['reason']}" for r in plan["excluded"])
    for s, hits in plan["hits"].items():
        lines.extend(f"- {s} {h['published']} {h['source']} {h['title']}" for h in hits)
    return "\n\n".join(lines) + "\n"
