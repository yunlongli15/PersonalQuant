"""Matched day/night decomposition and cross-sectional ranking diagnostics."""
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.quant.horizon_train import ROOT, HORIZONS, labels
from trade_plan.desk import write


def panels(df):
    good = (df.volume > 0) & (df.open > 0) & (df.close > 0) & (df.factor > 0)
    valid = df.loc[good]
    ds = pd.DatetimeIndex(df.signal.unique()).sort_values()
    def panel(x):
        return valid.assign(val=x).pivot(index="signal", columns="symbol", values="val").reindex(ds)
    return panel(valid.open*valid.factor), panel(valid.close*valid.factor), panel(valid.eligible).eq(True)


def decompose(opens, closes, eligible):
    # Same previous-close universe and same paired, valid marks on both legs.
    mask = eligible.shift(1, fill_value=False) & opens.notna() & closes.notna() & closes.shift(1).notna()
    overnight = (opens/closes.shift(1)-1).where(mask)
    intraday = (closes/opens-1).where(mask)
    back = (closes/closes.shift(1)-1).where(mask)
    if not np.allclose((1+overnight)*(1+intraday)-1, back, equal_nan=True):
        raise ValueError("日内、隔夜和全天收益不一致")
    daily = pd.DataFrame(dict(n=mask.sum(axis=1), overnight=overnight.mean(axis=1),
                              intraday=intraday.mean(axis=1), total=back.mean(axis=1))).dropna()
    def describe(sample):
        return dict(days=len(sample), pairs=int(sample.n.sum()),
                    **{k: dict(mean=float(sample[k].mean()), positive=float((sample[k] > 0).mean()),
                               median=float(sample[k].median()), min=float(sample[k].min()),
                               max=float(sample[k].max())) for k in ("intraday", "overnight", "total")})
    return daily, {"all": describe(daily), **{str(y): describe(x) for y, x in daily.groupby(daily.index.year)}}


def diagnostics(opens, scores):
    out = {}
    ds = pd.DatetimeIndex(scores.signal)
    i = opens.index.get_indexer(ds)
    j = opens.columns.get_indexer(scores.symbol)
    if min(i.min(), j.min()) < 0:
        raise ValueError("预测标的缺少市场日期或代码")
    for h in HORIZONS:
        target = labels(opens, h).to_numpy()[i, j]
        names = ["prod", f"h{h}", f"rel{h}"]
        # Every prediction can also be evaluated against the same next open-to-open move.
        if h == 1:
            names = [col for col in scores if col not in ("signal", "symbol")]
        data = scores[names].assign(label=target, date=ds).dropna()
        ranks = data.groupby("date")[names+["label"]].rank()
        grouped = ranks.groupby(data.date)
        z = (ranks-grouped.transform("mean"))/grouped.transform("std")
        ic = z[names].mul(z.label, axis=0).groupby(data.date).sum(min_count=1)
        ic = ic.div(grouped.size()-1, axis=0)
        out[h] = {k: dict(rank_ic=float(ic[k].mean()), sessions=int(ic[k].count()),
                          positive=float((ic[k].dropna()>0).mean())) for k in names}
    return out


def main():
    op, cl, eligible = panels(pd.read_parquet(ROOT / "market.parquet"))
    daily, summary = decompose(op, cl, eligible)
    daily.to_parquet(ROOT / "daynight.parquet")
    write(ROOT / "daynight.json", summary)
    print(summary, flush=True)
    scores = pd.read_parquet(ROOT / "predictions.parquet")
    expected = {"prod", *(f"{m}{h}" for m in ("h", "rel") for h in HORIZONS)}
    if not expected.issubset(scores.columns) or not np.isfinite(scores[sorted(expected)]).all().all():
        raise ValueError("模型评分不完整")
    write(ROOT / "ic.json", diagnostics(op, scores))


if __name__ == "__main__":
    main()
