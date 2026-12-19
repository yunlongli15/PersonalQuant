# -*- coding: utf-8 -*-
"""Signal / portfolio state snapshots (STEP 7C).

The GUI must be able to show today's candidates without re-running the
model on every page load, and the freshness panel must be able to say
when they were computed. So a signal refresh writes a snapshot to

    data/quant/signals_<as_of>.parquet     (per-symbol signal rows)
    data/quant/signals_latest.parquet      (copy of the newest)
    data/quant/forecast_state.json         (freshness stamp)

and the portfolio snapshot to

    data/quant/portfolio_state.json        (freshness stamp)

The default model is production_clean_v2. Training is a separate operation.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
QUANT_DIR = PROJECT_ROOT / "data" / "quant"
SIGNALS_LATEST = QUANT_DIR / "signals_latest.parquet"
SIGNALS_STATE = QUANT_DIR / "signals_state.json"
PORTFOLIO_STATE = QUANT_DIR / "portfolio_state.json"

MODEL_PATH = PROJECT_ROOT / "experiments" / "news" / "strategy" / "model.txt"
STEP4_PACK = (PROJECT_ROOT / "experiments" / "factors" / "factor_run_001"
              / "factor_pack_v1.json")
NEWS_PACKS = {
    "v1": (PROJECT_ROOT / "experiments" / "news" / "news_factor_run_001"
           / "factor_pack_news_v1.json"),
    "v2": (PROJECT_ROOT / "experiments" / "news" / "news_factor_run_002"
           / "factor_pack_news_v2.json"),
}
NEWS_PACK = NEWS_PACKS["v1"]        # 向后兼容的别名

#: 策略注册表。切换生产策略 = 改 PRODUCTION_STRATEGY 这一行，
#: 不要散落着改模型路径。
#:
#:   production_clean_v1 = 历史前瞻实验。Alpha158 only，无自定义特征、
#:                         **不使用任何新闻因子**（PHASE 7 选定）
#:   S3_v1               = 旧生产基线。新闻特征选自带残缺的语料，
#:                         标记 CONTAMINATED，仅作历史参照
#:   S3_v2               = 修复新闻后重训，回测严重退化，已否决
#:
#: `custom_features` 省略（None）= 按 news_version 从 factor_pack 推；
#: 显式给列表 = 以它为准。生产策略必须显式写死，不能靠推导 ——
#: 推导链一旦改动，生产特征集会跟着悄悄变。
STRATEGIES = {
    "production_clean_v2": {
        "model": "experiments/clean/clean_A_purged/model.txt",
        "custom_features": [], "news_version": "v1",
        "feature_version": "alpha158", "uses_news": False,
        "features_label": "Alpha158 · 训练和验证段均剔除未到期标签",
    },
    "production_clean_v1": {
        "model": "experiments/clean/clean_A/model.txt",
        "custom_features": [],
        "news_version": "v1",          # 不读新闻；取值只为让口径确定
        "feature_version": "alpha158",
        "uses_news": False,
        "features_label": "Alpha158",
    },
    "S3_v1": {
        "model": "experiments/news/strategy/model.txt",
        "custom_features": None,
        "news_version": "v1",
        "feature_version": "alpha158+factor_pack_v1+factor_pack_news_v1",
        "uses_news": True,
        "features_label": "Alpha158 + factor_pack_v1 + 新闻 v1",
    },
    "S3_v2": {
        "model": "experiments/news/strategy_s3_v2/model.txt",
        "custom_features": None,
        "news_version": "v2",
        "feature_version": "alpha158+factor_pack_v1+factor_pack_news_v2",
        "uses_news": True,
        "features_label": "Alpha158 + factor_pack_v1 + 新闻 v2",
    },
}

#: 生产默认策略（PHASE 7 §十二/§二十三）。
PRODUCTION_STRATEGY = "production_clean_v2"


def strategy_spec(name: Optional[str] = None) -> dict:
    name = name or PRODUCTION_STRATEGY
    if name not in STRATEGIES:
        raise ValueError(f"未知策略 {name!r}；可选 {sorted(STRATEGIES)}")
    spec = dict(STRATEGIES[name])
    spec["name"] = name
    spec["model_path"] = PROJECT_ROOT / spec["model"]
    if name == "production_clean_v2":
        from hashlib import sha256
        manifest = json.loads(spec["model_path"].with_name("manifest.json").read_text("utf-8"))
        if (manifest.get("label_window_checked") is not True or
                sha256(spec["model_path"].read_bytes()).hexdigest() != manifest["model_sha256"]):
            raise ValueError("模型文件与训练记录不符，暂停评分")
        spec["model_sha256"] = manifest["model_sha256"]
    return spec


def signal_path(as_of: str, strategy: Optional[str] = None) -> Path:
    """信号的**版本化**路径。

    钉版消费者（daily_exit_paper_v1）读这一份，所以生产策略切到 S3_v2
    时，正在跑的实验读到的信号逐位不变。
    """
    name = strategy or PRODUCTION_STRATEGY
    return QUANT_DIR / f"signals_{name}_{as_of}.parquet"


def _feature_names(strategy: Optional[str] = None) -> list:
    """该策略要算的自定义特征。

    - `custom_features` 显式给了列表 -> 用它（生产策略走这条）；
    - 给了空列表 -> 没有自定义特征（production_clean_v1 就是这种，
      只用 Alpha158）；
    - 为 None -> 按 news_version 从 STEP4 pack + 新闻 pack 推。

    **必须跟着 strategy 走**：写死 v1 的话，S3_v2 会在只有
    `regulatory_event_count_20d` 的模型上喂进 v1 的三个新闻因子，
    模型要么 KeyError，要么拿到错的列 —— 这正是"切换策略"最容易
    悄悄出错的地方。
    """
    spec = strategy_spec(strategy)
    explicit = spec.get("custom_features")
    if explicit is not None:
        return list(explicit)
    step4 = json.loads(STEP4_PACK.read_text(encoding="utf-8"))
    news = json.loads(NEWS_PACKS[spec["news_version"]].read_text(encoding="utf-8"))
    return step4["selected"] + news["selected"]


def _symbol_names() -> pd.Series:
    """symbol -> name from the canonical securities parquet (read-only,
    DB-free; the frozen universe query does not select names)."""
    import pyarrow.parquet as pq

    p = PROJECT_ROOT / "data" / "parquet" / "securities"
    if not p.exists():
        return pd.Series(dtype=object)
    try:
        df = pq.read_table(str(p), columns=["symbol", "name"]).to_pandas()
        return df.dropna(subset=["name"]).drop_duplicates("symbol") \
            .set_index("symbol")["name"]
    except Exception:
        return pd.Series(dtype=object)


def compute_signals(signal_date: str, top_k: int = 20,
                    universe_config: Optional[dict] = None,
                    strategy: Optional[str] = None) -> pd.DataFrame:
    """Strategy predictions for every universe symbol at `signal_date`.

    Columns: symbol, prediction, raw_rank, name.
    Strictly PIT: features/labels/factors only use data <= signal_date
    (the STEP 3-6 machinery guarantees it; this function adds no data).

    strategy 默认取 PRODUCTION_STRATEGY；同时决定读哪一版新闻数据。
    """
    import yaml

    from factors.base import load_factor_data, set_news_version

    set_news_version(strategy_spec(strategy)["news_version"])
    from personal_quant.strategy.features import (compute_features,
                                                  flatten_columns)
    from personal_quant.strategy.model import AlphaModel
    from personal_quant.strategy.universe import build_universe

    cfg = yaml.safe_load((PROJECT_ROOT / "config" / "strategy_v1.yaml")
                         .read_text(encoding="utf-8"))
    if universe_config:
        cfg.update(universe_config)
    from personal_quant.strategy.windows import validate_windows
    validate_windows(cfg)
    cfg["universe"]["st_filter"]["enabled"] = True     # live view only
    d = pd.Timestamp(signal_date)

    # NOTE: do NOT call init_qlib_with_canonical() in THIS process.
    # compute_features() below spawns per-quarter worker subprocesses that
    # initialise qlib themselves; if the parent has already brought qlib
    # (and its joblib pool) up on Windows, the worker deadlocks and the
    # run times out after 30 minutes with no error (reproduced 2026-09-17,
    # and the reason features.py uses subprocesses at all). The universe
    # comes from DuckDB and the model from LightGBM — neither needs qlib
    # here.
    universe = build_universe(d, cfg)
    symbols = universe["symbol"].tolist()
    feats = compute_features(symbols, [d], cache=False)
    f = feats.get(d)
    if f is None or f.empty:
        raise RuntimeError(f"no features for {signal_date}")
    f = flatten_columns(f)

    # 自定义特征。没有的话**不加载因子数据** —— load_factor_data 要把
    # 事件快照和行情面板全读进来（几十秒、数 GB），
    # production_clean_v1 只用 Alpha158，白读一遍纯属浪费。
    names = _feature_names(strategy)
    if names:
        from factors.normalization import fill_missing, normalize_panel
        from factors.registry import FACTOR_REGISTRY, FACTORS

        data = load_factor_data("2014-06-01", signal_date)
        for name in names:
            panel = FACTORS[name](data, dates=[d]).reindex(pd.DatetimeIndex([d]))
            if FACTOR_REGISTRY[name]["category"] == "news":
                panel = fill_missing(normalize_panel(panel, "rank"), "drop",
                                     data.industries)
            else:
                panel = fill_missing(normalize_panel(panel, "rank"),
                                     "sector_median", data.industries)
            f = f.join(panel.loc[d].rename(name), how="left")

    _spec = strategy_spec(strategy)
    if not _spec["model_path"].exists():
        raise FileNotFoundError(
            f"策略 {_spec['name']} 的模型不存在：{_spec['model']}")
    model = AlphaModel.load(_spec["model_path"], dict(cfg["model"]["params"]),
                            seed=cfg["model"]["seed"])
    m = f.loc[f.index.isin(symbols)].dropna(how="all")
    preds = pd.Series(model.predict(m[model.feature_columns]), index=m.index)
    out = preds.sort_values(ascending=False).rename("prediction").to_frame()
    out.index.name = "symbol"
    out = out.reset_index()
    out["signal_date"] = d
    out["raw_rank"] = range(1, len(out) + 1)
    names = universe.set_index("symbol")["name"] \
        if "name" in universe.columns else _symbol_names()
    out["name"] = out["symbol"].map(names)
    out["is_top"] = out["raw_rank"] <= top_k
    return out


def save_signals(df: pd.DataFrame, as_of: Optional[str] = None,
                 strategy: Optional[str] = None) -> Path:
    QUANT_DIR.mkdir(parents=True, exist_ok=True)
    spec = strategy_spec(strategy)
    d = str(as_of or pd.Timestamp(df["signal_date"].iloc[0]).date())
    p = QUANT_DIR / f"signals_{d}.parquet"
    df.to_parquet(p, index=False)
    df.to_parquet(SIGNALS_LATEST, index=False)
    # 版本化副本：钉版消费者（daily_exit_paper_v1）读它。
    # 没有这一份的话，生产策略一切换，正在跑的实验每天读到的信号就变了。
    df.to_parquet(signal_path(d, spec["name"]), index=False)
    # 数据来源自述：这份信号到底是用"上游快照"算的，还是叠加了当日
    # overlay 才算出来的。冻结的前瞻实验必须能看出链路换过没有
    #（§七：不得在同一实验名下无痕切换数据源），所以写进信号自己的元数据。
    import personal_quant.config as _cfg
    from personal_quant.strategy.qlib_provider import overlay_dates

    overlay = overlay_dates()
    f = _cfg.PARQUET_DIR / "overlay" / "overlay_manifest.json"
    overlay_sha = None
    if f.exists():
        try:
            for entry in json.loads(f.read_text(encoding="utf-8")):
                if entry.get("trade_date") == d:
                    overlay_sha = entry.get("bars_sha256")
        except Exception:                                       # noqa: BLE001
            overlay_sha = None

    state = {
        "as_of": d,
        "computed_at": datetime.now().isoformat(timespec="seconds"),
        "n_symbols": int(len(df)),
        "model": str(spec["model"]),
        "model_sha256": spec.get("model_sha256"),
        "bar_source": "canonical+overlay" if overlay else "canonical",
        "overlay_sessions": [str(x.date()) for x in overlay],
        "overlay_bars_sha256": overlay_sha,
        "model_version": f"strategy_v2/{spec['name']}",
        "feature_version": spec["feature_version"],
        "strategy": spec["name"],
        "news_version": spec["news_version"],
        "uses_news": spec.get("uses_news", True),
        "features_label": spec.get("features_label", spec["feature_version"]),
        "custom_features": list(_feature_names(spec["name"])),
    }
    SIGNALS_STATE.write_text(json.dumps(state, indent=2, ensure_ascii=False),
                             encoding="utf-8")
    return p


def load_signals() -> pd.DataFrame:
    if not SIGNALS_LATEST.exists():
        return pd.DataFrame(columns=["symbol", "prediction", "raw_rank",
                                     "signal_date", "name", "is_top"])
    return pd.read_parquet(SIGNALS_LATEST)


def signals_state() -> dict:
    if not SIGNALS_STATE.exists():
        return {}
    return json.loads(SIGNALS_STATE.read_text(encoding="utf-8"))


class StaleSignalError(RuntimeError):
    """信号日没有被真正的行情支撑 —— 拒绝产出一份"看起来是今天"的排名。"""


def latest_bar_date() -> Optional[str]:
    """最新一根 bar 的日期（canonical + 当日 overlay，即模型真正看得到的）。"""
    from personal_quant import db

    d = db.connect().execute(
        "SELECT MAX(trade_date) d FROM daily_bars").fetch_df()["d"].iloc[0]
    return str(pd.Timestamp(d).date()) if d is not None else None


def assert_signal_date_is_backed(signal_date: str,
                                 explicit: bool) -> None:
    """信号日必须真的有行情，且（默认路径下）就是最新的一天。

    这是一道**独立于 overlay 作业的**校验，两道各自成立才行（§四）：
    overlay 那边失败会抛错，但即使它被跳过、被 `--only` 排除，这里也
    不会让一份 T-1 的排名挂着 T 的日期发布出去。

    "最新的一天"这条只在**默认路径**下强制。显式传 `signal_date` 是
    回填/复现历史用的，那时只要求那一天有行情。
    """
    from personal_quant import db

    conn = db.connect()
    n = conn.execute(
        "SELECT COUNT(*) FROM daily_bars WHERE trade_date = ?",
        [signal_date]).fetchone()[0]
    if not n:
        raise StaleSignalError(
            f"{signal_date} 在 daily_bars 里一行行情都没有 —— 不能拿它当信号日"
            f"（当日日线还没补齐？先跑 "
            f"`python scripts/quant/update_daily_overlay.py`）")
    latest = latest_bar_date()
    if not explicit and latest != signal_date:
        raise StaleSignalError(
            f"信号日 {signal_date} 不是最新行情日 {latest} —— 拒绝发布旧排名"
            f"（§四：当日数据没到位时，宁可让本次刷新失败，也不能把 T-1 "
            f"的排名当成今天的信号）")


def refresh_signals(signal_date: Optional[str] = None,
                    top_k: int = 20,
                    strategy: Optional[str] = None) -> dict:
    """Job entry point: compute + persist the signal snapshot.

    strategy 默认 = PRODUCTION_STRATEGY。传别的名字只改这一次刷新的口径，
    **不改生产默认** —— 回退/对比实验（例如 `--strategy S3_v1`）不需要
    动代码，也不会让日常刷新跟着变。
    """
    explicit = signal_date is not None
    if signal_date is None:
        from pipeline.freshness import last_trading_day

        ltd = last_trading_day()
        if ltd is None:
            raise RuntimeError("trading calendar is empty")
        signal_date = str(ltd.date())
    assert_signal_date_is_backed(signal_date, explicit=explicit)
    df = compute_signals(signal_date, top_k=top_k, strategy=strategy)
    p = save_signals(df, signal_date, strategy=strategy)
    return {"as_of": signal_date, "n_symbols": len(df), "path": str(p),
            "strategy": strategy_spec(strategy)["name"],
            "latest_bar": latest_bar_date()}


def save_portfolio_state(as_of: str, plan: dict) -> Path:
    QUANT_DIR.mkdir(parents=True, exist_ok=True)
    # This legacy state file is tracked in Git. Keep personal balances,
    # symbols and manual reasons exclusively under data/decision/.
    public = ("version", "signal_version", "generated_at", "execution_day", "regime")
    state = {"as_of": as_of, "computed_at": datetime.now().isoformat(timespec="seconds"),
             **{k: plan[k] for k in public if k in plan}}
    PORTFOLIO_STATE.write_text(
        json.dumps(state, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8")
    return PORTFOLIO_STATE


def portfolio_state() -> dict:
    if not PORTFOLIO_STATE.exists():
        return {}
    return json.loads(PORTFOLIO_STATE.read_text(encoding="utf-8"))


def refresh_portfolio_state() -> dict:
    from scripts.quant.write_recommendation_note import generate
    plan = generate(online=False)
    return {"as_of": plan["as_of"], "n_positions": plan["n_positions"],
            "invested": plan["total_buy_value"]}
