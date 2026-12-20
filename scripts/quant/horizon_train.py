"""Five open-to-open labels, trained with the same purged time boundaries and Alpha158."""
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from personal_quant import db, PROJECT_ROOT
from personal_quant.strategy.model import AlphaModel
from personal_quant.strategy.rebalance import trading_days
from personal_quant.strategy.universe import build_universe
from personal_quant.strategy.windows import load_training_config
from pipeline.signals import strategy_spec
from scripts.quant.horizon_features import FIRST, START, END, ROOT, PREVIOUS, EVERY
from trade_plan.desk import read, write
from trade_plan.policy import MAIN

HORIZONS = (1, 3, 5, 10, 20)


def universe(conn, days, cfg):
    """Bulk equivalent of build_universe plus valid price/volume at the close."""
    u = cfg["universe"]
    liq = u["liquidity"]
    if not liq["enabled"] or u["st_filter"]["enabled"] or set(u["exchanges"]) != {"SH", "SZ"}:
        raise ValueError("股票池配置已变化")
    sql = f"""
    WITH raw AS (
      SELECT symbol, trade_date, close, volume, open, factor,
             avg(amount) OVER (PARTITION BY symbol ORDER BY trade_date
                RANGE BETWEEN INTERVAL {2*int(liq['window_days'])} DAYS PRECEDING AND CURRENT ROW) AS avg_amount,
             min(trade_date) OVER (PARTITION BY symbol) AS first_day
      FROM daily_bars WHERE regexp_full_match(symbol, ?)
    )
    SELECT r.symbol, r.trade_date AS signal, r.open, r.close, r.factor, r.volume,
           coalesce(r.avg_amount >= ? AND s.exchange IN ('SH', 'SZ')
            AND (s.delist_date IS NULL OR s.delist_date > r.trade_date)
            AND coalesce(s.list_date, r.first_day) <= r.trade_date - INTERVAL {int(u['min_listing_days']*1.5)} DAYS
            AND r.close > 0 AND r.volume > 0 AND isfinite(r.close), false) AS eligible
    FROM raw r LEFT JOIN securities s ON s.symbol=r.symbol
    WHERE r.trade_date BETWEEN ? AND ?
    """
    df = conn.execute(sql, [MAIN.pattern, liq["min_amount"], days[0], days[-1]]).fetch_df()
    df["signal"] = df.signal.astype("datetime64[ns]")
    df["symbol"] = df.symbol.astype("category")
    if df.duplicated(["symbol", "signal"]).any() or set(df.signal) != set(days):
        raise ValueError("行情主键或日历错误")
    for d in (days[0], days[1150], days[-1]):
        base = set(build_universe(d, cfg).symbol)
        cross = df[df.signal == d]
        expected = set(cross[(cross.volume > 0) & (cross.close > 0)].symbol) & base
        if set(cross[cross.eligible].symbol) != expected:
            raise ValueError(f"{d} 批量股票池不一致")
    return df


def labels(opens, h):
    """Rows are full exchange sessions. No filling suspended entries/exits."""
    if h < 1:
        raise ValueError("持有期不能小于一天")
    return opens.shift(-1-h).div(opens.shift(-1)) - 1


def split_mask(dates, calendar, bounds, h):
    start, end = map(pd.Timestamp, bounds)
    pos = calendar.get_indexer(dates)
    if (pos < 0).any():
        raise ValueError("信号日不在交易日历内")
    return ((dates >= start) & (pos + 1 + h < calendar.searchsorted(end, side="right")))


def train():
    cfg = load_training_config(PROJECT_ROOT / "config/strategy_v1.yaml")
    meta = read(ROOT / "features.json")
    days = trading_days(FIRST, END).as_unit("ns")
    if (meta["end"] != END or meta["every"] != EVERY or not days.is_unique or
            not days.is_monotonic_increasing or cfg["time_split"]["test"][0] > pd.Timestamp(START).date()):
        raise ValueError("样本或训练日期错误")
    df = universe(db.connect(), days, cfg)
    db.close()
    df[df.signal >= START].to_parquet(ROOT / "market.parquet", index=False)
    print("universe", len(df), df.eligible.sum(), flush=True)
    raw = df.assign(adj=(df.open*df.factor).where((df.volume>0) & (df.factor>0) & (df.open>0)))
    opens = raw.pivot(index="signal", columns="symbol", values="adj").reindex(days)
    del raw
    selected = days[days < START][::EVERY]
    keys = df[df.eligible & df.signal.isin(selected)][["symbol", "signal"]].copy()
    keys["symbol"] = keys.symbol.astype(str)
    checks = df[(df.signal >= START) & df.eligible][["symbol", "signal"]].copy()
    checks["symbol"] = checks.symbol.astype(str)
    del df
    def matching():
        for n in meta["batches"]:
            x = pd.read_parquet(ROOT / "fit" / f"{n:03}.parquet")
            active = keys[keys.symbol.isin(x.symbol.unique())]
            yield active.merge(x, on=["symbol", "signal"], validate="1:1")
    train_data = pd.concat(matching(), ignore_index=True)
    features = [s for s in train_data if s.startswith("feature_")]
    if len(features) != 158 or not set(features) == set(AlphaModel.load(strategy_spec()["model_path"], {}).feature_columns):
        raise ValueError("特征列不一致")
    del keys
    if set(train_data.signal) != set(selected):
        raise ValueError("训练样本缺日")
    signals = pd.DatetimeIndex(train_data.signal)
    i, j = days.get_indexer(signals), opens.columns.get_indexer(train_data.symbol)
    if (j < 0).any():
        raise ValueError("缺少标签行情")
    models, stats = {}, {}
    for mode, h in [(m, h) for m in ("h", "rel") for h in HORIZONS]:
        tag = f"{mode}{h}"
        y = labels(opens, h).to_numpy()[i, j]
        if mode == "rel":
            # Cross-sectional target only. This mean is never used as a feature.
            y = y - pd.Series(y).groupby(i).transform("mean").to_numpy()
        parts = {}
        info = {}
        for group in ("train", "valid"):
            bounds = cfg["time_split"][group]
            mask = split_mask(signals, days, bounds, h) & np.isfinite(y)
            info[group] = dict(n=int(mask.sum()), dates=signals[mask].nunique(),
                               last_signal=str(signals[mask].max().date()),
                               last_exit=str(days[i[mask].max()+h+1].date()))
            parts[group] = (train_data.loc[mask, features], pd.Series(y[mask], index=train_data.index[mask]))
        model = AlphaModel(dict(cfg["model"]["params"], num_threads=6), cfg["model"]["seed"])
        info["fit"] = model.fit(*parts["train"], *parts["valid"])
        model.save(ROOT / f"open_{tag}.txt")
        stats[tag] = info
        models[tag] = model
        print(tag, info, flush=True)
        del parts
    del train_data, opens
    check_index = pd.MultiIndex.from_frame(checks)
    prod = AlphaModel.load(strategy_spec()["model_path"], {})
    reference = pd.read_parquet(PREVIOUS / "scores.parquet").set_index(["symbol", "signal"]).score
    chunks = []
    for n in meta["batches"]:
        x = pd.read_parquet(ROOT / "check" / f"{n:03}.parquet").set_index(["symbol", "signal"])
        x = x.loc[x.index.isin(check_index)]
        values = prod.predict(x)
        if not np.allclose(values, reference.reindex(x.index).values, rtol=0, atol=1e-9):
            raise ValueError("独立生产模型评分复算不一致")
        scores = pd.DataFrame({name: model.predict(x) for name, model in models.items()}, index=x.index)
        scores["prod"] = values
        chunks.append(scores.reset_index())
        if n % 10 == 0:
            print("score", n, flush=True)
    out = pd.concat(chunks, ignore_index=True)
    if out.duplicated(["symbol", "signal"]).any() or set(out.signal) != set(days[days >= START]):
        raise ValueError("测试集缺日或重复")
    out.to_parquet(ROOT / "predictions.parquet", index=False)
    write(ROOT / "fit.json", dict(data=meta, statistics=stats, rows=len(out), label="open[t+1+h]/open[t+1]-1",
                                  params=dict(cfg["model"]["params"], num_threads=6), seed=cfg["model"]["seed"],
                                  prod_sha256=strategy_spec()["model_sha256"]))


if __name__ == "__main__":
    try:
        train()
    finally:
        db.close()
