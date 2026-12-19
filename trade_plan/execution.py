"""Shared decisions for manual checks and research fills, in raw CNY."""
from datetime import time
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from math import isfinite

from .policy import RISK_NAME

SELL_AT_LIMIT = "跌停不卖，保留退出意向"


def tick(price, mode=ROUND_HALF_UP):
    return float(Decimal(str(price)).quantize(Decimal("0.01"), rounding=mode))


def band(close, policy):
    base = Decimal(str(tick(close)))
    return (tick(base * (1 - Decimal(str(policy.gap_down))), ROUND_CEILING),
            tick(base * (1 + Decimal(str(policy.gap_up))), ROUND_FLOOR))


def limits(reference):
    base = Decimal(str(tick(reference)))
    return tick(base * Decimal("0.90")), tick(base * Decimal("1.10"))


def affordable(budget, high, costs):
    lots = max(0, int(budget / (100 * high)))
    while lots:
        amount = lots * 100 * high
        if amount + tick(costs.buy_cost(amount), ROUND_CEILING) <= budget:
            return lots * 100
        lots -= 1
    return 0


def thresholds(position, policy, costs):
    """Smallest tick achieving each after-fee return; stop rounded down."""
    def solve(rate, rounding):
        need = position.shares * position.cost * (1 + rate)
        # Piecewise linear commission, subject to a minimum.
        k = 1 - costs.stamp_duty - costs.transfer_fee - costs.slippage
        gross = max((need + costs.min_commission) / k, need / (k - costs.commission_rate))
        return tick(gross / position.shares, rounding)
    return solve(policy.take_profit, ROUND_CEILING), solve(-policy.stop_loss, ROUND_FLOOR)


def valid_price(x):
    return type(x) in (int, float) and isfinite(x) and x > 0


def blocked(side, price, lower, upper, volume, suspended):
    if side not in ("BUY", "SELL"):
        raise ValueError("无效的交易方向")
    if suspended is not False or not valid_price(volume):
        return "停牌、无成交或状态未知"
    if not all(map(valid_price, (price, lower, upper))) or not lower <= price <= upper or lower >= upper:
        return "价格或当日涨跌停价异常"
    if side == "BUY" and tick(price) >= tick(upper):
        return "涨停不买"
    if side == "SELL" and tick(price) <= tick(lower):
        return SELL_AT_LIMIT
    return None


def check_entry(row, opening, price, lower, upper, volume, suspended):
    # Opening outside the band cancels THE WHOLE DAY. Never infer a fill from low.
    for px in (opening, price):
        issue = blocked("BUY", px, lower, upper, volume, suspended)
        if issue:
            return issue
        if not row["entry_low"] <= tick(px) <= row["entry_high"]:
            return "开盘或当前报价越界，当日放弃"
    return None


def price_exit(price, target, stop):
    if valid_price(price):
        if price <= stop:
            return "止损"
        if price >= target:
            return "止盈"
    return None


def exit_signal(price, target, stop, age, policy):
    triggered = price_exit(price, target, stop)
    if triggered:
        return triggered
    if policy.max_sessions is not None and age >= policy.max_sessions:
        return "到期"
    return None


def intraday_exit(bar, target, stop):
    """Only after a non-triggering open. Ambiguous OHLC resolves stop first."""
    if bar["low"] <= stop:
        return "止损", stop
    if bar["high"] >= target:
        return "止盈", target
    return None


def review(row, quote, now, execution_day, confirmed, risk):
    """Manual review only. Returns a decision, never marks a fill."""
    from datetime import datetime
    if now.date().isoformat() != execution_day:
        return "跳过", "非指定执行日"
    try:
        stamp = datetime.fromisoformat(quote["time"])
        if stamp.date() != now.date() or not 0 <= (now - stamp).total_seconds() <= 90:
            return "跳过", "报价超过 90 秒或来自未来"
    except (KeyError, ValueError, TypeError):
        return "跳过", "缺少可核验的上海时间"
    if not (time(9, 30) <= now.time() <= time(11, 30) or time(13) <= now.time() < time(14, 57)):
        return "跳过", "不在复核时段"
    px = quote.get("price")
    args = [quote.get(k) for k in ("lower", "upper", "volume", "suspended")]
    if row["action"] == "WATCH":
        if now.time() > time(9, 35) or stamp.time() < time(9, 30):
            return "放弃", "只在 09:30–09:35 检查买入"
        if risk or not confirmed:
            return "放弃", risk or "未确认账户、隔夜公告及风险"
        if not str(quote.get("name") or "").strip() or RISK_NAME.search(quote["name"].strip()):
            return "放弃", "证券名称缺失或出现风险标识"
        if quote.get("prev_close") != row["current_price"]:
            return "放弃", "除权或前收口径不一致"
        issue = check_entry(row, quote.get("open"), px, *args)
        return ("放弃", issue) if issue else ("可复核买入", "仍需核对卖一、数量和费用")
    if not valid_price(row.get("current_price")) or quote.get("prev_close") != row["current_price"]:
        return "待核对", "除权或前收口径不一致，请核对持仓成本和股数"
    reason = row.get("exit_reason")
    if reason not in ("止盈", "止损"):
        reason = price_exit(px, row["target_price"], row["stop_loss"]) or reason
    if not reason:
        return "持有观察", risk or "未触发退出"
    if not row["sellable"]:
        return "待卖", "T+1 或无可卖余额"
    issue = blocked("SELL", px, *args)
    return ("待卖", issue) if issue else ("可复核卖出", reason)
