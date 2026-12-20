"""Reconstruct eligible daily rankings and point-in-time breadth for the account experiment."""
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant import PROJECT_ROOT, db
from personal_quant.strategy.rebalance import trading_days
from personal_quant.strategy.windows import load_training_config
from pipeline.signals import strategy_spec
from scripts.quant.exit_scores import DEST, START
from scripts.quant.study_exits import get_scores, read_panel
from trade_plan.snapshot import market_prices

THROUGH = "2026-11-30"


def build_inputs():
    spec = strategy_spec()
    calendar = trading_days(START, THROUGH)
    panel = read_panel(DEST / "scores.parquet", spec, calendar)
    cfg = load_training_config(PROJECT_ROOT / "config/strategy_v1.yaml")
    if cfg["universe"]["st_filter"]["enabled"]:
        raise ValueError("禁止回填今天的 ST 状态")
    chunks = []
    conn = db.connect()
    for i, day in enumerate(calendar):
        score = get_scores(day, cfg, None, panel)
        _, close, breadth = market_prices(conn, day.date())
        if len(breadth) != 2 or len(score) < 500:
            raise ValueError(f"{day.date()} 行情或特征覆盖不足")
        ranked = score[score.index.isin(close) & (score > 0)].rename("prediction").reset_index()
        if ranked.empty:
            # A date with no positive scores must still be present to review holdings.
            ranked = pd.DataFrame(dict(symbol=[None], prediction=[0.]))
        chunks.append(ranked.assign(signal=day, sh=breadth["SH"], sz=breadth["SZ"]))
        if i % 50 == 0:
            print(i + 1, "/", len(calendar), day.date(), flush=True)
    result = pd.concat(chunks, ignore_index=True)
    result["model_sha256"] = spec["model_sha256"]
    result.to_parquet(DEST / "eligible.parquet", index=False)
    print("sessions", result.signal.nunique(), "eligible rows", len(result))


if __name__ == "__main__":
    try:
        build_inputs()
    finally:
        db.close()
