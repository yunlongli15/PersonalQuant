"""Account plans use the decision desk. V1 band helpers support archived experiments."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np
import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[1]

LOT = 100
RISK_PROFILES = {
    # risk_mode -> (entry band half-width multiplier, target vol scaling,
    #               stop multiple)
    "conservative": {"entry_band": 0.6, "target_scale": 0.8,
                     "stop_sigma": 1.5},
    "balanced": {"entry_band": 1.0, "target_scale": 1.0,
                 "stop_sigma": 2.0},
    "aggressive": {"entry_band": 1.4, "target_scale": 1.3,
                   "stop_sigma": 2.5},
}


def _atr_like(close: pd.Series, window: int = 20) -> float:
    """Mean absolute daily return over `window` (no future data)."""
    r = close.pct_change().dropna().tail(window)
    return float(r.abs().mean()) if len(r) else 0.02


def load_price_history(symbols: Sequence[str], as_of: str,
                       lookback_days: int = 400) -> pd.DataFrame:
    """Raw closes up to `as_of` (canonical, read-only, PIT)."""
    from factors.base import load_factor_data

    start = pd.Timestamp(as_of) - pd.Timedelta(days=lookback_days)
    data = load_factor_data(start, as_of)
    cols = [s for s in symbols if s in data.close_raw.columns]
    out = data.close_raw.loc[:pd.Timestamp(as_of), cols].ffill()
    return out


def entry_band(price: float, vol: float, profile: str,
               max_width: float = 0.03) -> tuple:
    """Entry band + rationale (spec §12).

    Half-width = profile multiplier x daily vol, capped at `max_width`
    (3%) so the band stays actionable for low-volatility names and does
    not become a fantasy discount for high-volatility ones.
    """
    p = RISK_PROFILES[profile]
    half = min(p["entry_band"] * vol, max_width)
    low = price * (1.0 - half)
    high = price * (1.0 + half * 0.5)      # allow a small chase above
    plan = (low + high) / 2.0
    rationale = (f"band = ±{half*100:.2f}% of last close "
                 f"({vol*100:.2f}% daily vol x {p['entry_band']} profile "
                 f"multiplier, capped at {max_width*100:.0f}%)")
    return low, plan, high, rationale


def target_and_stop(price: float, plan_price: float, expected_return: float,
                    vol: float, profile: str, horizon: int = 20) -> dict:
    """Model target + stop levels (never 'guaranteed')."""
    p = RISK_PROFILES[profile]
    exp = expected_return if np.isfinite(expected_return) else 0.0
    target = plan_price * (1.0 + exp * p["target_scale"])
    stop = plan_price * (1.0 - p["stop_sigma"] * vol * np.sqrt(horizon / 20))
    stop = max(stop, plan_price * 0.70)          # never deeper than -30%
    return {
        "target_price": round(float(target), 3),
        "stop_loss": round(float(stop), 3),
        "time_stop_days": int(horizon * 2),      # 2x the forecast horizon
        "expected_holding_days": int(horizon),
    }


def _cost_rates(strategy_cfg: dict) -> tuple:  # noqa: D401
    """(buy unit rate, sell unit rate, round-trip rate) — used only for
    sizing and for the coarse ordering of candidates. Per-position fees
    that the user sees are computed with the full model (see
    `_position_fees`) because the unit rates ignore the minimum
    commission."""
    from personal_quant.strategy.costs import TransactionCostModel
    from portfolio.transaction_cost import round_trip_rate, unit_buy_rate, \
        unit_sell_rate

    model = TransactionCostModel.from_config(strategy_cfg)
    return (unit_buy_rate(model), unit_sell_rate(model),
            round_trip_rate(model))


def _position_fees(strategy_cfg: dict, buy_value: float,
                   exit_value: float) -> tuple:
    """(buy fee, sell fee) for one position using the REAL cost model.

    Why not value x unit_rate: the broker charges a minimum commission
    (5 CNY), which binds for every position a small account can afford
    (~9,500 CNY -> 2.4 CNY of commission, floored to 5). The unit rates
    ignore the floor, understating the round trip by ~0.055% of the
    position — small, but it is the user's money, so the plan reports the
    floored, real number.
    """
    from personal_quant.strategy.costs import TransactionCostModel

    m = TransactionCostModel.from_config(strategy_cfg)
    return m.buy_cost(buy_value), m.sell_cost(exit_value)


def account_profile() -> dict:
    """Account capital + board permissions (config/account_profile.yaml).

    Defaults to auto-detecting capital from the wealth database on top of
    the configured starting capital, so the permission flags follow the
    real account rather than a guess.
    """
    import yaml

    p = PROJECT_ROOT / "config" / "account_profile.yaml"
    cfg = {"capital": 100_000.0,
           "experience_months": None,     # None = unknown (warn, not block)
           "auto_detect_capital": True}
    if p.exists():
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        cfg.update(raw)
        # 配置现在把字段写在 `account:` 下面（旧版是平铺的）。不合并这一层
        # 的话 cfg["capital"] 会停在默认 10 万、auto_detect 停在 True ——
        # 用户手写的"可投资金 6.6 万 / 不做自动探测"被**静默忽略**，
        # 交易计划会按"财富库总资产"下单（2026-09-20 实际发生）。
        cfg.update(raw.get("account") or {})
    if cfg.get("auto_detect_capital"):
        try:
            from wealth import db as wdb
            from wealth import service

            s = service.latest_summary(wdb.connect())
            if s.get("net_worth"):
                cfg["capital"] = max(float(cfg["capital"]),
                                     float(s["net_worth"]))
        except Exception:                                    # noqa: BLE001
            pass
    return cfg


def _effective_max_weight(top_k: int, invest_target: float,
                          requested: float) -> float:
    """Smallest single-name cap that still allows the target to be met.

    K names each capped at `max_weight` can hold at most K x max_weight,
    so with few names a 10% cap makes the problem infeasible (K=5 ->
    50% < 95%). The cap therefore rises only when it must: the configured
    10% is kept for K>=20 (so the STEP 6 behaviour and its anchor are
    untouched) and lifted to invest_target/K x 1.05 for smaller books.
    """
    need = invest_target / max(top_k, 1) * 1.05
    return round(max(requested, need), 4)


def build_trade_plan(capital=None, top_k=None, *, holdings=None, online=False):
    """No balance overrides for published plans. Explicit capital is simulation only."""
    from .desk import build
    if holdings:
        raise ValueError("请在交易计划页提供持仓日期、成本与可卖余额")
    return build(capital=capital, top_k=top_k, online=online)


#: 小资金适配规则（先于结果写死，与 alpha 选择无关，纯粹是资金/手数可行性）
SMALL_CAPITAL_MIN_HOLDINGS = 5      # 分散底线
SMALL_CAPITAL_MIN_INVESTED = 0.60   # 最小投入率（其余是现金拖累）
SMALL_CAPITAL_K_CANDIDATES = (3, 4, 5, 6, 7, 8, 10)


def suggest_top_k(capital: float, risk_profile: str = "balanced",
                  candidates=SMALL_CAPITAL_K_CANDIDATES) -> dict:
    """Largest K whose plan still clears the small-capital floors.

    A 100-share lot is 4,750 CNY of a 100,000 CNY book at K=20, so most
    A-share names are simply unbuyable and the portfolio ends up half in
    cash. This rule picks K from the price/lot arithmetic ALONE — no
    return, IC or backtest number enters the decision, so it cannot
    snoop on results.

    Rule: the largest K with holdings >= 5 and invested >= 60%; if none
    qualifies, the K with the highest invested fraction among those with
    holdings >= 5.
    """
    scans = []
    for k in candidates:
        try:
            p = build_trade_plan(capital=capital, top_k=k)
        except Exception:                                    # noqa: BLE001
            continue
        inv = p["total_buy_value"] / p["capital"]
        scans.append({"top_k": k, "invested": inv,
                      "n_positions": p["n_positions"],
                      "expected_net_return_pct": p.get("expected_net_return_pct")})
    ok = [s for s in scans
          if s["n_positions"] >= SMALL_CAPITAL_MIN_HOLDINGS
          and s["invested"] >= SMALL_CAPITAL_MIN_INVESTED]
    if ok:
        chosen = max(ok, key=lambda s: s["top_k"])
        rule = (f"largest K with holdings>={SMALL_CAPITAL_MIN_HOLDINGS} and "
                f"invested>={SMALL_CAPITAL_MIN_INVESTED:.0%}")
    else:
        pool = [s for s in scans
                if s["n_positions"] >= SMALL_CAPITAL_MIN_HOLDINGS] or scans
        chosen = max(pool, key=lambda s: s["invested"]) if pool else None
        rule = "no K clears both floors -> highest invested fraction"
    return {"chosen_top_k": chosen["top_k"] if chosen else None,
            "rule": rule, "scans": scans, "capital": capital}


def plan_summary_by_board(plan: dict) -> List[dict]:
    """Per-board totals, split by whether the account can actually buy
    (spec ask: 科创板需 50 万，账户不具备 → 必须标注)."""
    rows = plan.get("rows", [])
    out: Dict[str, dict] = {}
    for r in rows:
        b = r.get("board", "UNKNOWN")
        d = out.setdefault(b, {
            "board": b, "board_name": r.get("board_name", b),
            "capital_required": r.get("capital_required", 0.0),
            "n": 0, "n_buyable": 0, "value": 0.0, "value_buyable": 0.0,
            "restricted_symbols": []})
        v = float(r.get("buy_value") or 0.0)
        d["n"] += 1
        d["value"] += v
        if r.get("can_buy"):
            d["n_buyable"] += 1
            d["value_buyable"] += v
        else:
            d["restricted_symbols"].append(r["symbol"])
    return sorted(out.values(), key=lambda d: -d["value"])


def _index_like() -> set:
    """Excluded pseudo-symbols (index quotes share the stock code space)."""
    return {"000300.SH", "000852.SH", "000905.SH", "000906.SH",
            "000985.SH", "399300.SZ"}


def sell_reasons(symbol: str, plan: dict, holding: Optional[dict] = None,
                 signal_rank: Optional[int] = None,
                 top_k: int = 20) -> List[str]:
    """Why SELL (spec §14) — never a bare 'SELL'."""
    reasons = []
    row = next((r for r in plan.get("rows", [])
                if r["symbol"] == symbol), None)
    if row is None:
        reasons.append("portfolio rebalance: not in the current target set")
    else:
        if row.get("target_price") and holding and \
                holding.get("last_price") and \
                holding["last_price"] >= row["target_price"]:
            reasons.append("forecast target reached")
    if signal_rank is not None and signal_rank > top_k:
        reasons.append(f"signal deterioration: rank {signal_rank} "
                       f"outside top {top_k}")
    if holding:
        if holding.get("stop_price") and holding.get("last_price") and \
                holding["last_price"] <= holding["stop_price"]:
            reasons.append("stop loss")
        if holding.get("days_held") and row and \
                holding["days_held"] > (row.get("time_stop_days") or 40):
            reasons.append("time stop")
        if holding.get("violates_risk_limit"):
            reasons.append("risk constraint violation")
    return reasons or ["portfolio rebalance"]


def save_plan(plan):
    from .desk import publish
    return publish(plan)


def load_plan(as_of=None):
    from .desk import current
    try:
        plan = current()
    except (ValueError, KeyError, OSError):
        return {}
    return plan if as_of is None or plan["as_of"] == as_of else {}
