"""Pure portfolio policy. No I/O, quote requests or broker calls."""
from dataclasses import asdict, dataclass
from datetime import date
from math import isfinite
from pathlib import Path
import re
import unicodedata

import yaml

from personal_quant import PROJECT_ROOT
from personal_quant.strategy.costs import TransactionCostModel

# This policy only sizes ordinary main-board A shares. An asset balance
# cannot establish trading permission for the other boards.
MAIN = re.compile(r"(?:(?:600|601|603|605)\d{3}\.SH|(?:000|001|002|003)\d{3}\.SZ)")
RISK_NAME = re.compile(r"^(?:XD|XR|DR)?(?:S|N|C)?\*?ST|退市|退$", re.I)


def risk_name(name):
    text = unicodedata.normalize("NFKC", str(name))
    return bool(RISK_NAME.search(re.sub(r"\s+", "", text)))


@dataclass(frozen=True)
class Policy:
    top_k: int
    rank_buffer: int
    max_weight: float
    turnover: float
    exposure_strong: float
    exposure_mixed: float
    exposure_weak: float
    breadth_threshold: float
    gap_down: float
    gap_up: float
    take_profit: float
    stop_loss: float
    max_sessions: int | None
    news_days: int
    media_candidates: int

    def __post_init__(self):
        for key, value in asdict(self).items():
            if key == "max_sessions" and value is None:
                continue
            if key in ("top_k", "rank_buffer", "max_sessions", "news_days", "media_candidates"):
                if type(value) is not int or value < (0 if key == "rank_buffer" else 1):
                    raise ValueError(f"无效的交易参数 {key}")
            elif type(value) not in (int, float) or not 0 <= value <= 1:
                raise ValueError(f"无效的比例 {key}")
        if not self.exposure_weak <= self.exposure_mixed <= self.exposure_strong:
            raise ValueError("弱市仓位不得高于震荡或强市")
        if not (0 < self.take_profit and 0 < self.stop_loss < 1 and
                self.gap_down < 1 and self.media_candidates >= self.top_k):
            raise ValueError("止盈止损、开盘容差或新闻覆盖范围无效")


def settings(folder: Path = PROJECT_ROOT / "config"):
    policy = Policy(**yaml.safe_load((folder / "decision.yaml").read_text("utf-8")))
    costs = TransactionCostModel.from_config(yaml.safe_load(
        (folder / "strategy_v1.yaml").read_text("utf-8")))
    return policy, costs


@dataclass(frozen=True)
class Position:
    shares: int
    cost: float  # per share, including entry fees
    bought: date  # latest buy, conservative for a mixed lot
    sellable: int

    def __post_init__(self):
        if (type(self.shares) is not int or type(self.sellable) is not int or
                not 0 <= self.sellable <= self.shares or not self.shares or
                not isfinite(self.cost) or self.cost <= 0):
            raise ValueError("核对持股数量、可卖数量与含费单位成本")


def exposure(breadth, policy):
    if any(not 0 <= breadth.get(m, -1) <= 1 for m in ("SH", "SZ")):
        return "缺行情", 0.0
    n = sum(breadth[m] >= policy.breadth_threshold for m in ("SH", "SZ"))
    return [("双弱", policy.exposure_weak), ("分化", policy.exposure_mixed),
            ("双强", policy.exposure_strong)][n]


def positive_ranking(scores):
    return sorted((s for s, score in scores.items() if isfinite(score) and score > 0),
                  key=lambda s: (-scores[s], s))


def retained_holdings(ranked, current, policy):
    return [s for s in ranked[:policy.top_k + policy.rank_buffer] if s in current][:policy.top_k]


def generate_target_weight_position(scores, current, policy, cap, *, retained=None):
    """Higher positive scores get more weight. No averaging up or down.

    current contains even unranked positions. Retain incumbents inside
    the rank buffer. Spend the gross turnover allowance on reductions
    first, then on entries. Do not recycle proceeds until a later plan.
    """
    if not 0 <= cap <= 1 or any(not isfinite(w) or w < 0 for w in current.values()):
        raise ValueError("无效的仓位")
    ranked = positive_ranking(scores)
    keep = retained_holdings(ranked, current, policy)
    if retained is not None:
        # An explicit retention decision only affects rank exits. Risk reductions
        # below still apply even when every incumbent is retained.
        keep = set(retained)
        if not keep.issubset(current) or len(keep) > policy.top_k:
            raise ValueError("保留名单必须是持仓子集，且不得超过持仓上限")
    target = dict(current)
    budget = policy.turnover
    # Trim lowest ranks first, including holdings that fell out of the pool.
    ranks = {s: i for i, s in enumerate(ranked)}
    excess = max(0., sum(current.values()) - cap)
    for s in sorted(current, key=lambda x: (ranks.get(x, len(ranked)), x), reverse=True):
        w = current[s]
        reduction = min(budget, w, max(excess, w - policy.max_weight if s in keep else w))
        target[s] -= reduction
        budget -= reduction
        excess = max(0., excess - reduction)
    slots = max(0, policy.top_k - len(current))
    new = [s for s in ranked if s not in current][:slots]
    room = min(budget, max(0., cap - sum(current.values())))
    total = sum(scores[s] for s in new)
    for s in new:
        target[s] = min(policy.max_weight, room * scores[s] / total)
    return target
