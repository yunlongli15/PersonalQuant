"""Offline exit experiments. No broker, account, signal or live policy writes."""
from dataclasses import dataclass, replace
from math import isfinite

from .execution import blocked, limits, thresholds, tick
from .policy import Position


@dataclass(frozen=True)
class Rule:
    name: str
    take: int | None = None         # net percent after costs
    stop: int | None = None
    trail: int | None = None        # drawdown from the highest prior close
    second: int | None = None       # two whole-lot tranches

    def __post_init__(self):
        for value in (self.take, self.stop, self.trail, self.second):
            if value is not None and (type(value) is not int or not 0 < value < 100):
                raise ValueError("退出比例需为 1 到 99 的整数")
        if self.second and (not self.take or self.second <= self.take):
            raise ValueError("第二档须高于第一档")
        if self.trail and not self.stop:
            raise ValueError("跟踪止损须设置初始止损")


# Fixed before the separate 2026 check. Never select by a validation-year outcome.
FIXED = tuple(Rule(f"p{p}_s{s}", p, s) for p in (2, 3, 5, 8, 12) for s in (2, 4, 6, 8))
RULES = FIXED + (
    Rule("hold"), Rule("stop4", stop=4),
    Rule("trail3", stop=4, trail=3), Rule("trail5", stop=4, trail=5),
    Rule("trail8", stop=4, trail=8), Rule("p3_trail3", 3, 4, 3),
    Rule("split3_6", 3, 4, second=6), Rule("split3_9", 3, 4, second=9),
    Rule("split3_6_trail3", 3, 4, 3, 6),
)
BASE = "p3_s4"
BY_NAME = {rule.name: rule for rule in RULES}


def tradable_bar(bar):
    return (bar is not None and all(isfinite(v) and v > 0 for v in
            (bar.open, bar.high, bar.low, bar.close, bar.volume, bar.factor))
            and tick(bar.low) <= min(tick(bar.open), tick(bar.close))
            and max(tick(bar.open), tick(bar.close)) <= tick(bar.high))


@dataclass(frozen=True)
class Session:
    day: str
    age: int
    scale: float
    opening: float
    high: float
    low: float
    closing: float
    lower: float
    upper: float
    volume: float


def prepare_path(sessions, bars):
    """One shared, immutable path for all rules. Buy day is sessions[0]."""
    entry = prev = bars[sessions[0]]
    path = []
    for age, day in enumerate(sessions[1:], 1):
        bar = bars.get(day)
        if not tradable_bar(bar):
            continue
        lower, upper = limits(tick(prev.close * prev.factor / bar.factor))
        path.append(Session(str(day.date()), age, bar.factor / entry.factor,
                            tick(bar.open), tick(bar.high), tick(bar.low), tick(bar.close),
                            lower, upper, float(bar.volume)))
        prev = bar
    return path


class ExitLot:
    """Shared state machine for a matched path and a cash-constrained account."""

    def __init__(self, rule, entry, shares, policy, costs):
        if shares < 100 or shares % 100 or not tradable_bar(entry):
            raise ValueError("无效的买入股数或行情")
        self.rule, self.entry, self.costs = rule, entry, costs
        self.params = replace(policy, take_profit=(rule.take or 1) / 100,
                              stop_loss=(rule.stop or 1) / 100)
        value = tick(entry.open) * shares
        self.buy_fee = tick(costs.buy_cost(value))
        self.total = value + self.buy_fee
        self.cost = self.total / shares
        self.remaining = shares
        self.peak = tick(entry.close)
        self.last = entry
        self.pending = None
        self.second = False
        self.ambiguous = self.blocked_days = 0
        self.sales = []

    def levels(self, scale):
        """The initial stop covers all shares. Each profit leg has its own fee."""
        rule, qty = self.rule, self.remaining
        part = (qty // 200) * 100 if rule.second and not self.second and qty >= 200 else qty
        pos = Position(qty, self.cost, self.entry.trade_date, qty)
        params = replace(self.params, take_profit=rule.second / 100) if self.second else self.params
        target = thresholds(replace(pos, shares=part, sellable=part), params, self.costs)[0]
        floor = thresholds(pos, params, self.costs)[1]
        trail = self.peak * (1 - rule.trail / 100) if rule.trail else 0
        stop = tick(max(floor, trail) / scale) if rule.stop else None
        take = tick(target / scale) if rule.take else None
        return take, part, stop, "trail" if trail > floor else "stop"

    def observe_buy_close(self):
        """The desk can observe a closing trigger on T. It cannot sell until T+1."""
        target, part, stop, reason = self.levels(1.)
        close = tick(self.entry.close)
        if stop and close <= stop:
            self.pending = reason, self.remaining
        elif target and close >= target:
            self.pending = "take", part

    def advance(self, bar, *, horizon=None, open_only=False, trim=0, close_trim=0):
        """Apply one sellable session. No fixed expiry for a portfolio position."""
        if (bar.age < 1 or not 0 <= trim <= self.remaining or not 0 <= close_trim <= self.remaining
                or (close_trim and (trim or open_only or self.rule.second))):
            raise ValueError("买入当天不可卖出，减仓量不得超过余额")
        at_open = True
        fills = []
        while self.remaining:
            take, tranche, stop, why = self.levels(bar.scale)
            px = bar.opening
            if self.pending and self.pending[1] == self.remaining:
                reason, qty = self.pending
            elif horizon is not None and bar.age >= horizon:
                reason, qty = "horizon", self.remaining
            elif at_open and stop and px <= stop:
                reason, qty = why, self.remaining
            elif self.pending:
                reason, qty = self.pending
            elif at_open and take and px >= take:
                reason, qty = "take", tranche
            elif trim:
                reason, qty = "rebalance", trim
            elif open_only:
                break
            elif stop and bar.low <= stop:
                if take and bar.high >= take:
                    self.ambiguous += 1
                reason, qty, px = why, self.remaining, stop
            elif take and bar.high >= take:
                reason, qty, px = "take", tranche, take
            elif close_trim:
                # Research only. The rank instruction was frozen the prior night.
                # Pending, gap and intraday risk exits always have priority.
                reason, qty, px = "rebalance", close_trim, bar.closing
                close_trim = 0
            else:
                break
            # A scheduled reduction can subsume a smaller profit order.
            if trim > qty:
                reason, qty = "rebalance", trim
            if blocked("SELL", px, bar.lower, bar.upper, bar.volume, False):
                if reason != "rebalance" or qty == self.remaining:
                    self.pending = (reason, qty)
                self.blocked_days += 1
                break
            self.pending = None
            gross = qty * px * bar.scale
            fee = tick(self.costs.sell_cost(gross))
            fill = dict(day=bar.day, age=bar.age, shares=qty, price=px, reason=reason,
                        gross=gross, fee=fee)
            self.sales.append(fill)
            fills.append(fill)
            self.remaining -= qty
            trim = 0
            if reason == "take" and self.remaining:
                self.second = True
            at_open = at_open and px == bar.opening
        self.peak = max(self.peak, bar.closing * bar.scale)
        return fills


def simulate(rule, entry, shares, path, policy, costs, horizon=20, *, open_only=False):
    """Gap at open, adverse intraday double touch first, no buy-day execution."""
    if horizon < 1:
        raise ValueError("观察期必须大于零")
    lot = ExitLot(rule, entry, shares, policy, costs)
    for bar in path:
        lot.advance(bar, horizon=horizon, open_only=open_only)
        if not lot.remaining:
            return dict(net=(sum(x["gross"] - x["fee"] for x in lot.sales) / lot.total - 1),
                        age=bar.age, fees=lot.buy_fee + sum(x["fee"] for x in lot.sales),
                        ambiguous=lot.ambiguous, blocked=lot.blocked_days, sales=lot.sales)
    return None  # Report unresolved exits outside the matched sample.
