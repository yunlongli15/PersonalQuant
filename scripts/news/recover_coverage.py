"""Stage consecutive public archives first, then import once validated. No partial cursor."""
import argparse
from datetime import date, timedelta
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from news.providers import SSEProvider, SZSEProvider
from scripts.news.update_news import load_state, incremental
from personal_quant import db


def stage(start, end, source):
    client = {"sse": SSEProvider, "szse": SZSEProvider}[source]()
    for ts in pd.date_range(start, end + timedelta(days=int(source == "sse"))):
        day = str(ts.date())
        docs = client.fetch_announcements(day, day)
        print(source, day, len(docs), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--phase", choices=("sse", "szse", "import"), required=True)
    args = p.parse_args()
    if not args.start <= args.end <= date.today():
        p.error("日期范围无效")
    if args.phase == "import":
        try:
            raise SystemExit(incremental(load_state(), str(args.start), args.end, cached_recovery=True))
        finally:
            db.close()
    else:
        stage(args.start, args.end, args.phase)
