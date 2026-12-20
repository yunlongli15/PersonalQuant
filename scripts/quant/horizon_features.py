"""Build isolated daily Alpha158 panels for training and forward evaluation."""
from concurrent.futures import ProcessPoolExecutor
import multiprocessing
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from personal_quant import db
from personal_quant.strategy.qlib_provider import CanonicalFeatureProvider, init_qlib_with_canonical
from personal_quant.strategy.rebalance import trading_days
from scripts.quant.exit_scores import BatchWindow, START
from scripts.quant.rebalance_inputs import ROOT as PREVIOUS, END
from trade_plan.policy import MAIN
from trade_plan.desk import write

ROOT = PREVIOUS.parent / "horizon_study"
FIRST = "2015-01-01"
EVERY = 1


def extract(args):
    number, days, raw = args
    from qlib.data import D
    from qlib.data.data import FeatureD, Cal
    from qlib.contrib.data.loader import Alpha158DL
    cal = pd.DatetimeIndex(Cal.calendar(freq="day"))
    if not days.as_unit("ns").equals(cal[(cal >= days[0]) & (cal <= days[-1])].as_unit("ns")) or cal.get_loc(days[0]) < 80:
        raise ValueError("Qlib 日历与交易日历不一致")
    window = BatchWindow(raw, days[0], days[-1])
    FeatureD.register(window)
    fields, names = Alpha158DL.get_feature_config()
    frame = D.features(sorted(window.frame), fields, start_time=days[0], end_time=days[-1])
    frame = frame.loc[:, fields]
    frame.columns = ["feature_" + n for n in names]
    frame.index.names = ["symbol", "signal"]
    if len(frame.columns) != 158 or frame.index.has_duplicates:
        raise ValueError("Alpha158 列数或主键异常")
    frame = frame.dropna(how="all")
    ds = frame.index.get_level_values("signal")
    for phase, mask in (("fit", ds.isin(days[days < START][::EVERY])), ("check", ds >= START)):
        data = frame.loc[mask].astype("float32").reset_index()
        data.to_parquet(ROOT / phase / f"{number:03}.parquet", index=False)
    return number, len(frame)


def main():
    days = trading_days(FIRST, END)
    db.close()
    for phase in ("fit", "check"):
        (ROOT / phase).mkdir(parents=True, exist_ok=True)
    raw = CanonicalFeatureProvider()._load_raw(days[0], days[-1])
    raw = raw[["open", "high", "low", "close", "volume", "vwap"]]
    symbols = sorted(s for s in raw.index.get_level_values(0).unique() if MAIN.fullmatch(s))
    print(len(days), len(symbols), flush=True)
    batches = (symbols[i:i+60] for i in range(0, len(symbols), 60))
    with ProcessPoolExecutor(max_workers=4, initializer=init_qlib_with_canonical,
                             initargs=(1,), mp_context=multiprocessing.get_context("spawn")) as pool:
        tasks = ((i, days, raw.loc[group]) for i, group in enumerate(batches))
        done = []
        for n, lines in pool.map(extract, tasks):
            done.append(n)
            print(n, lines, flush=True)
    write(ROOT / "features.json", dict(batches=done, symbols=len(symbols), every=EVERY,
                                       start=str(days[0].date()), end=str(days[-1].date())))


if __name__ == "__main__":
    main()
