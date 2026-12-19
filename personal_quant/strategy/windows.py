"""Check preprocessing and label windows before loading any training data."""
from pathlib import Path

import pandas as pd
import yaml


def validate_windows(config: dict) -> dict:
    dataset = config.get("task", {}).get("dataset", {}).get("kwargs", {})
    split = dataset.get("segments", config.get("time_split", {}))
    previous = None
    for part in ("train", "valid", "test"):
        bounds = split.get(part)
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
            raise ValueError(f"缺少完整的 {part} 时间段")
        start, end = pd.to_datetime(bounds, errors="raise")
        if pd.isna(start) or pd.isna(end) or start > end or (previous is not None and start <= previous):
            raise ValueError(f"{part} 日期无效或与前段重叠")
        previous = end
    first, last = map(pd.Timestamp, split["train"])
    handler = dataset.get("handler", {}).get("kwargs", {})
    if dataset and ("fit_end_time" not in handler or "fit_start_time" not in handler):
        raise ValueError("Qlib handler 必须显式指定 fit_start_time / fit_end_time")

    def check(node):
        if isinstance(node, list):
            for item in node:
                check(item)
        elif isinstance(node, dict):
            if "fit_end_time" in node and pd.Timestamp(node["fit_end_time"]) != last:
                raise ValueError(f"fit_end_time 必须等于训练截止日 {last.date()}")
            if "fit_start_time" in node and not first <= pd.Timestamp(node["fit_start_time"]) <= last:
                raise ValueError("fit_start_time 必须在训练段内")
            if node.get("class") in ("ZScoreNorm", "RobustZScoreNorm") and not handler:
                if "fit_end_time" not in node.get("kwargs", {}):
                    raise ValueError("归一化器缺少受约束的 fit_end_time")
            for item in node.values():
                check(item)

    check(config)
    return config


def load_training_config(path: Path) -> dict:
    return validate_windows(yaml.safe_load(path.read_text(encoding="utf-8")))


def mature_dates(dates, end, horizon: int, calendar=None):
    """Keep t only when its t+h label is observable by the segment's end."""
    if type(horizon) is not int or horizon <= 0:
        raise ValueError("标签周期必须为正整数")
    if calendar is None:
        from .rebalance import trading_days
        calendar = trading_days()
    sessions = pd.DatetimeIndex(calendar).unique().sort_values()
    eligible = set(sessions[sessions <= pd.Timestamp(end)][:-horizon])
    return [d for d in dates if pd.Timestamp(d) in eligible]
