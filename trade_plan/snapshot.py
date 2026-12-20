"""Dated market inputs. Never forward-fill a tradable quote or a signal."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import json
from functools import lru_cache
from math import isfinite

import duckdb
import pandas as pd
import yaml

from news.screening import official
from personal_quant import PROJECT_ROOT, config, db
from pipeline import signals
from .policy import MAIN, Position

ROOT = PROJECT_ROOT / "data" / "decision"
SHANGHAI = timezone(timedelta(hours=8))


def now_cn():
    return datetime.now(SHANGHAI).replace(tzinfo=None)


@lru_cache
def holidays():
    return yaml.safe_load((PROJECT_ROOT / "config/sessions.yaml").read_text("utf-8"))


def next_session(day):
    def session(d):
        ranges = holidays().get(d.year)
        if ranges is None:
            raise ValueError(f"{d.year} 休市表缺失，禁止推测交易日")
        return d.weekday() < 5 and not any(a <= d <= b for a, b in ranges)
    if not session(day):
        raise ValueError("信号日不在交易日历内")
    while True:
        day += timedelta(days=1)
        if session(day):
            return day


@contextmanager
def reader():
    # During refresh the process already holds the write connection.
    if db._conn is not None:
        with db._conn.cursor() as conn:
            yield conn
    else:
        with duckdb.connect(str(config.DUCKDB_PATH), read_only=True) as conn:
            yield conn


def read_signals(day, strategy=None):
    path = signals.signal_path(str(day), strategy) if strategy else signals.signal_path(str(day))
    df = pd.read_parquet(path)
    if (df.empty or df.symbol.duplicated().any() or df.symbol.isna().any()
            or not pd.to_datetime(df.signal_date).eq(pd.Timestamp(day)).all()
            or not df.prediction.map(isfinite).all()):
        raise ValueError(f"{path.name} 信号日、股票唯一性或分数异常")
    return df.sort_values(["prediction", "symbol"], ascending=[False, True])


def market_prices(conn, day):
    """Close and market breadth observable at this signal, without news I/O."""
    days = [r[0] for r in conn.execute(
        "SELECT DISTINCT trade_date FROM trading_calendar WHERE is_open "
        "AND trade_date <= ? ORDER BY 1", [day]).fetchall()]
    if len(days) < 20 or days[-1] != day:
        raise ValueError("交易日历与信号不一致")
    frame = conn.execute("""
        SELECT symbol, trade_date, close, volume, factor
        FROM daily_bars WHERE trade_date BETWEEN ? AND ?
    """, [days[-20], day]).fetch_df()
    frame = frame[frame.symbol.str.fullmatch(MAIN)]
    today = frame[frame.trade_date == pd.Timestamp(day)]
    today = today[(today.volume > 0) & (today.close > 0) & today.close.map(isfinite)]
    close = today.set_index("symbol").close.round(2).to_dict()
    # The overlay frequently has no index bar. Use exchange-specific market
    # breadth for every date, with a coverage floor and no forward filling.
    adj = frame.assign(adj=frame.close * frame.factor).pivot(
        index="trade_date", columns="symbol", values="adj").reindex(pd.DatetimeIndex(days[-20:]))
    adj = adj.loc[:, adj.columns.isin(close) & (adj > 0).all()]
    breadth = {}
    for m in ("SH", "SZ"):
        panel = adj.loc[:, adj.columns.str.endswith("." + m)]
        if panel.shape[1] >= 500:
            breadth[m] = float((panel.iloc[-1] > panel.mean()).mean())
    return days, close, breadth


def market(conn, day, cutoff, policy):
    return (*market_prices(conn, day), official(conn, cutoff, policy.news_days))


def parse_account(account, day, days):
    cash = account["cash"]
    if type(cash) not in (int, float) or not isfinite(cash) or cash < 0:
        raise ValueError("可用现金无效")
    positions = {}
    for item in account["positions"]:
        symbol = item["symbol"].strip().upper()
        if not MAIN.fullmatch(symbol) or symbol in positions:
            raise ValueError(f"{symbol} 非沪深主板或重复持仓，请单独核对")
        pos = Position(item["shares"], item["cost"], date.fromisoformat(item["bought"]),
                       item["sellable"])
        if pos.bought not in days or pos.bought > day:
            raise ValueError(f"{symbol} 最近买入日不在历史交易日内")
        positions[symbol] = pos
    if not cash and not positions:
        raise ValueError("账户为空")
    return cash, positions


def source_issues(day, lookback=None):
    if lookback is None:
        from .policy import settings
        lookback = settings()[0].news_days
    state = PROJECT_ROOT / "data/derived/news/update_state.json"
    progress = json.loads(state.read_text("utf-8")).get("coverage_news_documents", {}) if state.exists() else {}
    issues = {}
    for exchange, source in (("SH", "sse"), ("SZ", "szse")):
        record = progress.get(source, {})
        checked = record.get("checked_at", "")
        if (record.get("error") or record.get("through", "") < str(day) or
                checked < f"{day}T15:00" or
                record.get("latest_publication", "") < f"{day}T15:00"):
            issues[exchange] = f"{source} 当日公告覆盖未确认"
        elif not record.get("since") or record["since"] > str(day - timedelta(days=lookback)):
            issues[exchange] = f"{source} 近 {lookback} 天公告存在覆盖缺口"
    return issues
