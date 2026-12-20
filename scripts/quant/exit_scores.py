"""Build a research-only panel without overwriting the daily production caches."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
import os
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant import PROJECT_ROOT, db
from personal_quant.strategy.features import flatten_columns, read_feature_cache
from personal_quant.strategy.model import AlphaModel
from personal_quant.strategy.qlib_provider import CanonicalFeatureProvider, init_qlib_with_canonical
from personal_quant.strategy.rebalance import trading_days
from pipeline.signals import strategy_spec
from trade_plan.policy import MAIN

DEST = PROJECT_ROOT / "data/decision/replay/exit_study"
ANCHOR = "2025-12-31"
START = "2024-01-02"


class BatchWindow:
    """A bounded, read-only view of canonical data in a disposable Qlib worker."""

    def __init__(self, raw, start, end):
        from qlib.data.data import Cal
        calendar = pd.DatetimeIndex(Cal.calendar(freq="day"))
        self.left = calendar.get_loc(start) - 80
        right = calendar.get_loc(end) + 1
        self.dates = pd.RangeIndex(self.left, right)
        self.frame = {s: data.droplevel(0).reindex(calendar[self.left:right])
                      for s, data in raw.groupby(level=0, sort=False)}

    def feature(self, instrument, field, start_index, end_index, freq):
        if freq != "day" or start_index < self.left or end_index >= self.dates.stop:
            raise ValueError("Alpha158 请求超出已核对的时间窗口")
        data = self.frame[instrument][field.lstrip("$")].to_numpy()
        idx = slice(start_index - self.left, end_index + 1 - self.left)
        return pd.Series(data[idx], index=self.dates[idx], name=None)


def score_batch(args):
    # The CLI always uses spawned workers. Nothing is registered in a live process.
    start, end, raw, model_path = args
    from qlib.data import D
    from qlib.data.data import FeatureD
    from qlib.contrib.data.loader import Alpha158DL
    window = BatchWindow(raw, start, end)
    FeatureD.register(window)
    model = AlphaModel.load(model_path, {})
    fields, names = Alpha158DL.get_feature_config()
    expressions = {"feature_" + name: expr for name, expr in zip(names, fields)}
    used = [f for f, n in zip(model.feature_columns, model.model.feature_importance()) if n]
    columns = [expressions[f] for f in used]
    panel = D.features(sorted(window.frame), columns, start_time=start, end_time=end)
    if panel.empty:
        raise ValueError("Qlib 返回空行情")
    panel = panel.loc[:, columns].copy()
    panel.columns = used
    panel = panel.dropna(how="all")
    scores = model.predict(panel.reindex(columns=model.feature_columns))
    return pd.Series(scores, index=panel.index, name="score")


def validate(result, model):
    """Compare archived scores, then independently verify every difference on current data."""
    anchor = flatten_columns(read_feature_cache(pd.Timestamp(ANCHOR))).reindex(columns=model.feature_columns)
    actual = result[result.signal == pd.Timestamp(ANCHOR)].set_index("symbol").score
    overlap = actual.index.intersection(anchor.dropna(how="all").index)
    if len(overlap) < 1000:
        raise ValueError("完整缓存覆盖不足")
    delta = (actual.loc[overlap] - model.predict(anchor.loc[overlap])).abs()
    changed = delta[delta > 1e-10].index.tolist()
    print("cached", len(overlap), "different", len(changed), "max", delta.max(), flush=True)
    # A dated cache can pre-date vendor corrections. Require exact agreement
    # with the unmodified canonical provider and a full 158-column recomputation.
    init_qlib_with_canonical(kernels=1)
    from qlib.contrib.data.loader import Alpha158DL
    from qlib.data import D
    fields, names = Alpha158DL.get_feature_config()
    sample = sorted(set(changed + actual.nlargest(8).index.tolist() + overlap[::150].tolist()))
    raw = D.features(sample, fields, start_time=ANCHOR, end_time=ANCHOR)
    frame = raw.loc[:, fields].droplevel("datetime")
    frame.columns = ["feature_" + name for name in names]
    diff = (actual.loc[sample] - model.predict(frame.loc[sample])).abs()
    print("full canonical Alpha158", len(sample), "max", diff.max(), flush=True)
    if diff.isna().any() or diff.max() > 1e-10:
        raise ValueError("研究分数与当前完整 Alpha158 重算结果不一致")


def build(end, workers=2, dest=DEST):
    """Recompute scores for all main-board symbols. Eligibility is applied as of each signal."""
    spec = strategy_spec()
    model = AlphaModel.load(spec["model_path"], {})
    days = trading_days(START, end)
    symbols = sorted(s for (s,) in db.connect().execute(
        "SELECT DISTINCT symbol FROM daily_bars WHERE trade_date BETWEEN ? AND ?",
        [START, end]).fetchall() if MAIN.fullmatch(s))
    db.close()
    if not symbols or pd.Timestamp(ANCHOR) not in days or str(days[0].date()) != START:
        raise ValueError("日历或主板行情缺失")
    # Reuse canonical fields and Qlib's own operators. One read for all distinct
    # lookback lengths avoids retaining dozens of near-identical price frames.
    raw = CanonicalFeatureProvider()._load_raw(days[0], days[-1])
    raw = raw.loc[:, ["open", "high", "low", "close", "volume", "vwap"]]
    def batches():
        for i in range(0, len(symbols), 100):
            yield days[0], days[-1], raw.loc[symbols[i:i + 100]], spec["model_path"]
    chunks = []
    for key in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
        os.environ[key] = "1"
    with ProcessPoolExecutor(max_workers=workers, initializer=init_qlib_with_canonical,
                             initargs=(1,), mp_context=multiprocessing.get_context("spawn")) as pool:
        for i, scores in enumerate(pool.map(score_batch, batches()), 1):
            chunks.append(scores)
            print(min(i * 100, len(symbols)), "/", len(symbols), flush=True)
    del raw
    result = pd.concat(chunks).rename_axis(["symbol", "signal"]).reset_index()
    if result.duplicated(["symbol", "signal"]).any() or set(result.signal) != set(days):
        raise ValueError("评分重复或缺日")
    dest.mkdir(parents=True, exist_ok=True)
    result["model_sha256"] = spec["model_sha256"]
    draft = dest / "unchecked.parquet"
    result.to_parquet(draft, index=False)
    validate(result, model)
    draft.replace(dest / "scores.parquet")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="独立补算 2024 年起的退出研究信号")
    parser.add_argument("--end", default="2026-11-30")
    parser.add_argument("--workers", type=int, default=2, choices=range(1, 5))
    args = parser.parse_args()
    try:
        build(args.end, args.workers)
    finally:
        db.close()
