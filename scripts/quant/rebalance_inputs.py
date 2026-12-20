"""Extend research inputs without replacing any production signal or the original experiment."""
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant import db, PROJECT_ROOT
from personal_quant.strategy.rebalance import trading_days
from personal_quant.strategy.windows import load_training_config
from pipeline.signals import strategy_spec
from scripts.quant.exit_scores import START, DEST, build
from scripts.quant.exit_inputs import THROUGH
from scripts.quant.study_exits import read_panel, get_scores
from trade_plan.snapshot import market_prices

ROOT = DEST.parent / "rebalance_study"
END = "2026-12-18"


def prepare():
    build(END, workers=3, dest=ROOT)
    spec = strategy_spec()
    calendar = trading_days(START, END)
    old_days = calendar[calendar <= pd.Timestamp(THROUGH)]
    if str(calendar[-1].date()) != END or not calendar.is_unique:
        raise ValueError("交易日历不完整")
    before = read_panel(DEST / "scores.parquet", spec, old_days)
    panel = read_panel(ROOT / "scores.parquet", spec, calendar)
    overlap = panel.loc[:pd.Timestamp(THROUGH)]
    if not before.index.equals(overlap.index) or not before.equals(overlap):
        raise ValueError("扩展到新日期后旧评分发生变化，拒绝拼接")
    print("matched scores", len(before), flush=True)
    cfg = load_training_config(PROJECT_ROOT / "config/strategy_v1.yaml")
    if cfg["universe"]["st_filter"]["enabled"]:
        raise ValueError("禁止使用当前 ST 快照回填过去")
    pieces = [pd.read_parquet(DEST / "eligible.parquet")]
    for day in calendar[len(old_days):]:
        scores = get_scores(day, cfg, None, panel)
        _, close, breadth = market_prices(db.connect(), day.date())
        if len(breadth) != 2 or len(scores) < 500:
            raise ValueError("市场数据不完整")
        keep = scores[scores.index.isin(close) & (scores > 0)].rename("prediction").reset_index()
        if keep.empty:
            keep = pd.DataFrame({"symbol": [None], "prediction": [0.]})
        pieces.append(keep.assign(signal=day, sh=breadth["SH"], sz=breadth["SZ"],
                                  model_sha256=spec["model_sha256"]))
    full = pd.concat(pieces, ignore_index=True)
    if set(full.signal) != set(calendar) or set(full.model_sha256) != {spec["model_sha256"]}:
        raise ValueError("评分缺日或模型版本不一致")
    full.to_parquet(ROOT / "eligible.parquet", index=False)
    print("Added sessions", len(pieces) - 1)


if __name__ == "__main__":
    try:
        prepare()
    finally:
        db.close()
