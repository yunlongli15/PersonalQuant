"""Independent entry and rank-review schedules for offline A-share experiments."""
from dataclasses import dataclass
from math import isfinite

from .execution import ROUND_CEILING, affordable, tick
from .policy import exposure, generate_target_weight_position


@dataclass(frozen=True)
class Profile:
    name: str
    exit_rule: str = "p3_s4"
    k: int = 8
    turnover: float = .30
    rank: int = 14
    misses: int = 1                # consecutive closing ranks, observed at review
    rank_schedule: str = "entry"   # entry, none, daily, week
    confirm: bool = False         # also in the prior session's top 50
    min_ticket: float = 0.

    def __post_init__(self):
        if (self.k < 1 or not 0 < self.turnover <= 1 or self.rank < self.k or self.misses < 1
                or self.rank_schedule not in ("entry", "none", "daily", "week")
                or not isfinite(self.min_ticket) or self.min_ticket < 0):
            raise ValueError("调仓试验参数无效")


# Predefined profiles. Each is evaluated at every phase, not just at the best date.
PROFILES = (
    Profile("base"),
    Profile("rank50", rank=50),
    Profile("wait3", misses=3),
    Profile("no_rank", rank_schedule="none"),
    Profile("confirm", confirm=True),
    Profile("four", k=4),
    Profile("four50", k=4, turnover=.50),
    Profile("min3000", min_ticket=3000),
    Profile("daily_rank", rank_schedule="daily"),
    Profile("week_rank", rank_schedule="week"),
    Profile("p8", "p8_s4"),
    Profile("p8_wait3", "p8_s4", misses=3),
    Profile("p8_no_rank", "p8_s4", rank_schedule="none"),
    Profile("p8_four", "p8_s4", k=4),
    Profile("p8_four50", "p8_s4", k=4, turnover=.50),
    Profile("p8_confirm", "p8_s4", confirm=True),
    Profile("p12", "p12_s6"),
    Profile("p12_four", "p12_s6", k=4),
    Profile("trail", "trail5"),
)
BY_PROFILE = {p.name: p for p in PROFILES}
# Post-screen candidate. Keep it out of the original selection set.
THREE = Profile("three45", k=3, turnover=.45)
PHASES = {"week": ("W-MON", "W-TUE", "W-WED", "W-THU", "W-FRI"),
          "month": ("d1", "d5", "d10", "d15", "m-2", "m-1", "M")}
ANCHORS = {"week": "W-FRI", "month": "M"}


def flags(calendar, i):
    """Exchange sessions only. Last partial month has no inferred month-end.
    Calendar may extend beyond the return cutoff. No price is accessed here.
    """
    day, nxt = calendar[i:i + 2]
    result = {"daily"}
    for freq in PHASES["week"]:
        if day.to_period(freq) != nxt.to_period(freq):
            result.add(freq)
    month = day.to_period("M")
    left = calendar.searchsorted(month.start_time)
    ordinal = i - left + 1
    for n in (1, 5, 10, 15):
        if ordinal == n or (ordinal < n and month != nxt.to_period("M")):
            result.add(f"d{n}")
    if month < calendar[-1].to_period("M"):
        right = calendar.searchsorted((month + 1).start_time) - 1
        for offset, key in enumerate(("M", "m-1", "m-2")):
            if i == right - offset:
                result.add(key)
    return result


def decision(profile, policy, costs, cash, values, ranking, breadth, prior_top, misses,
             *, buy_day, week_end, missing=False):
    """ranking is ordered (symbol, positive score, buy band low, buy band high).
    values includes every incumbent, marked at the signal close. Returns a plan
    and a new miss streak, never guesses a fill or spends sale proceeds.
    """
    nav = cash + sum(values.values())
    if not isfinite(nav) or nav <= 0 or cash < -1e-6:
        raise ValueError("账户净值或现金无效")
    regime, cap = exposure(breadth, policy)
    if missing or regime == "缺行情":
        return dict(regime=regime, rows=[dict(action="HOLD", symbol=s, shares=0)
                                         for s in values]), {s: 0 for s in values}
    pool = {}
    limit = max(profile.rank, policy.media_candidates)
    if values or buy_day:
        for s, score, lo, hi in ranking:
            if score > 0 and 100 * hi <= nav * policy.max_weight:
                pool[s] = (score, lo, hi)
                if len(pool) == limit:
                    break
    good = set(list(pool)[:profile.rank])
    streak = {s: 0 if s in good else misses.get(s, 0) + 1 for s in values}
    review = {"entry": buy_day, "daily": True, "week": week_end,
              "none": False}[profile.rank_schedule]
    retained = {s for s in values if not review or streak[s] < profile.misses}
    scores = {s: x[0] for s, x in pool.items() if s in values or
              (buy_day and (not profile.confirm or s in prior_top))}
    weights = {s: v / nav for s, v in values.items()}
    targets = generate_target_weight_position(scores, weights, policy, cap, retained=retained)
    rows = []
    for s, value in values.items():
        fraction = max(0., 1. - targets[s] / weights[s])
        rows.append(dict(symbol=s, action="SELL" if fraction > 1e-10 else "HOLD",
                         fraction=fraction, rank_exit=s not in retained))
    while buy_day and cap > 0:
        skipped, purchases, left = [], [], cash
        for s, w in targets.items():
            if s in values or w <= 0:
                continue
            _, lo, hi = pool[s]
            qty = affordable(min(left, nav*w), hi, costs)
            if not qty or qty * lo < profile.min_ticket:
                skipped.append(s)
                continue
            left = tick(left - tick(qty * hi) - tick(costs.buy_cost(qty * hi), ROUND_CEILING))
            purchases.append(dict(symbol=s, action="WATCH", shares=qty, entry_low=lo, entry_high=hi))
        if not skipped:
            rows.extend(purchases)
            break
        for s in skipped:
            scores.pop(s)
        targets = generate_target_weight_position(scores, weights, policy, cap, retained=retained)
    return dict(regime=regime, rows=rows), streak


def orders(plan, quantities):
    for row in plan["rows"]:
        if "fraction" in row:
            held = quantities[row["symbol"]]
            row["shares"] = min(held, int((held * row["fraction"] + 1e-7) / 100) * 100)
    return plan
