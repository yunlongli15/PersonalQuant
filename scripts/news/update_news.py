# -*- coding: utf-8 -*-
"""News/announcement ingestion (official exchanges first).

    python scripts/news/update_news.py --dry-run
    python scripts/news/update_news.py                    # incremental
    python scripts/news/update_news.py --backfill-sse --start 2018-01-01
    python scripts/news/update_news.py --backfill-szse --max-stocks 800

- incremental: refresh calendar days, including late and weekend filings
- backfill-sse: whole-market per-day queries (the SSE bulletin API
  ignores per-stock filters; locally filtered by SECURITY_CODE)
- backfill-szse: per-stock queries (cap-ranked from daily_valuation),
  resumable via the raw cache
- polite: single connection, random 1-3s delay, retry/backoff, raw JSON
  cache under data/raw/news/<source>/; a blocked source raises
  SOURCE_BLOCKED and the run records it (never bypasses)
"""

import argparse
import json
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pandas as pd

from news.providers import CNINFOProvider, SSEProvider, SZSEProvider
from news.storage import ensure_tables, upsert_documents

PROJECT_ROOT = Path(__file__).resolve().parents[2]
STATE_PATH = PROJECT_ROOT / "data" / "derived" / "news" / "update_state.json"


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            pass
    return {"last_successful_date": None, "sources_blocked": []}


def save_state(state: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = STATE_PATH.with_suffix(".json.tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(STATE_PATH)


def trading_days_between(start, end) -> list:
    cal = pd.read_parquet(PROJECT_ROOT / "data" / "derived" / "factors"
                          / "calendar.parquet")["trade_date"]
    cal = pd.DatetimeIndex(pd.to_datetime(cal))
    return [d.date() for d in cal if pd.Timestamp(start).date() <= d.date()
            <= pd.Timestamp(end).date()]


def sz_stock_priority(max_stocks: int) -> list:
    from personal_quant import db

    conn = db.connect()
    df = conn.execute(
        "SELECT symbol FROM daily_valuation WHERE trade_date = "
        "(SELECT MAX(trade_date) FROM daily_valuation) "
        "AND symbol IN (SELECT symbol FROM securities WHERE exchange='SZ') "
        "ORDER BY total_market_cap DESC LIMIT ?", [max_stocks]
    ).fetch_df()
    return df["symbol"].tolist()


def fetch_day(sse: SSEProvider, szse: SZSEProvider, d, state,
              which=("sse", "szse")) -> tuple:
    """Fetch one trading day from the selected official exchanges."""
    s = d.strftime("%Y-%m-%d")
    docs = []
    blocked = state.setdefault("sources_blocked", [])
    for prov, name in ((sse, "sse"), (szse, "szse")):
        if name not in which or name in blocked:
            continue
        try:
            docs += prov.fetch_announcements(s, s)
        except Exception as e:
            print(f"[update] {name} failed for {s}: {type(e).__name__}: "
                  f"{str(e)[:100]}", flush=True)
            blocked.append(name)
            save_state(state)
    return docs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--backfill-sse", action="store_true")
    ap.add_argument("--backfill-szse", action="store_true")
    ap.add_argument("--repair-truncated", action="store_true",
                    help="re-fetch SSE days whose first-pass caches show "
                         "total > 100 (the old broken pagination truncated "
                         "them at 100 rows/day)")
    ap.add_argument("--max-stocks", type=int, default=0,
                    help="SZ backfill cap (0 = all)")
    ap.add_argument("--table", default="news_documents",
                    help="写入哪张表（默认 canonical；版本化重建用 "
                         "news_documents_v2）")
    args = ap.parse_args()

    state = load_state()
    sse = SSEProvider()
    szse = SZSEProvider()
    ensure_tables(extra_table=None if args.table == "news_documents"
                  else args.table)

    if args.dry_run:
        print("=== DRY RUN: provider reachability ===")
        # ONE settled trading day (not a recent window — the official
        # indexes lag a few days, so fresh windows are legitimately empty)
        probe = (pd.Timestamp.now().normalize()
                 - pd.Timedelta(days=8)).strftime("%Y-%m-%d")
        for prov in (sse, szse):
            try:
                docs = prov.fetch_announcements(probe, probe)
                print(f"  {prov.name}: reachable, sample {len(docs)} docs "
                      f"({probe})")
            except Exception as e:
                print(f"  {prov.name}: BLOCKED/FAILED — "
                      f"{type(e).__name__}: {str(e)[:80]}")
        from news.storage import document_count

        print(f"  stored documents: {document_count()}")
        print("  last successful date:", state["last_successful_date"])
        print("  (no fetch persisted)")
        return 0

    end = pd.Timestamp(args.end or datetime.now().date())
    # the official bulletin indexes lag ~5 days: cap backfills below the
    # unsettled tail (incremental mode picks those days up later)
    settled_end = min(end, pd.Timestamp.now().normalize()
                      - pd.Timedelta(days=7))
    if settled_end < pd.Timestamp(args.start or "2018-01-01"):
        settled_end = end
    if args.backfill_sse:
        start = pd.Timestamp(args.start or "2018-01-01")
        days = trading_days_between(start, settled_end)
        # 断点续跑：把已完成的日期记进 state，重跑时跳过。没有这一层的话，
        # 一次两小时的回补中途断掉就得从 2015 年重来。
        resume_key = f"sse_done_{args.table}"
        done = set(state.get(resume_key) or [])
        # trading_days_between 返回的是 datetime.date（不是 Timestamp）
        todo = [d for d in days if str(d)[:10] not in done]
        print(f"[backfill-sse] {len(days)} trading days "
              f"{days[0]}..{days[-1]}；其中已完成 {len(days)-len(todo)}，"
              f"本次待抓 {len(todo)}（表={args.table}）")
        n_new = 0
        for i, d in enumerate(todo):
            # SZSE per-day pagination is too heavy (30/page); SZ coverage
            # comes from the per-stock backfill mode instead
            docs = fetch_day(sse, szse, d, state, which=("sse",))
            if docs:
                stats = upsert_documents(docs, table=args.table, bulk=True)
                n_new += stats["inserted"]
            done.add(str(d)[:10])
            state[resume_key] = sorted(done)
            state["last_successful_date"] = str(d)
            if (i + 1) % 20 == 0:
                save_state(state)
                print(f"[backfill-sse] {i+1}/{len(todo)}  {d}  "
                      f"新增 {n_new} 条", flush=True)
        save_state(state)
        print(f"[backfill-sse] 完成：新增 {n_new} 条，"
              f"已完成 {len(done)} 天（表={args.table}）")
        return 0

    if args.repair_truncated:
        # find days whose first-pass cache (pageSize=100) reported >100
        # announcements and re-fetch them with the fixed pagination
        import glob

        sse_cache = Path("data/raw/news/sse")
        truncated = []
        for f in sorted(sse_cache.glob("bulletin_*_*_p1.json")):
            if "_sz" in f.name:  # already a fixed-size cache
                continue
            payload = json.loads(f.read_text(encoding="utf-8"))
            if (payload.get("total") or 0) > 100:
                d = f.name.replace("bulletin_", "").replace("_p1.json", "")
                truncated.append(d)
        print(f"[repair-truncated] {len(truncated)} days with >100 "
              f"announcements (old pagination truncated them)")
        for d in truncated:
            lo, hi = d.split("_")[0], d.split("_")[1]
            docs = sse.fetch_announcements(lo, hi)
            if docs:
                stats = upsert_documents(docs)
                print(f"[repair] {lo}: {stats['inserted']} new, "
                      f"{stats['duplicates']} dup", flush=True)
        state["last_successful_date"] = str(end.date())
        save_state(state)
        return 0

    if args.backfill_szse:
        stocks = sz_stock_priority(args.max_stocks or 50000)
        print(f"[backfill-szse] {len(stocks)} stocks (cap-ranked)")
        start_s, end_s = (args.start or "2018-01-01"), str(end.date())
        done = new = 0
        for i, sym in enumerate(stocks):
            try:
                docs = szse.fetch_announcements(start_s, end_s, symbol=sym)
                stats = upsert_documents(docs)
                new += stats["inserted"]
            except Exception as e:
                print(f"[backfill-szse] {sym} failed: "
                      f"{type(e).__name__}: {str(e)[:80]}", flush=True)
                time.sleep(random.uniform(1.0, 3.0))
            done += 1
            if done % 25 == 0:
                print(f"[backfill-szse] {done}/{len(stocks)}, "
                      f"{new} new docs", flush=True)
        state["last_successful_date"] = str(end.date())
        save_state(state)
        print(f"[backfill-szse] done: {done} stocks, {new} new docs")
        return 0

    # The derived factor calendar is built AFTER this job and may still
    # end yesterday. Include weekends and refresh the unsettled tail.
    return incremental(state, args.start, end.date(), args.table)


def _published(doc):
    if not doc.time_known or pd.isna(doc.published_at):
        return None
    ts = pd.Timestamp(doc.published_at)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("Asia/Shanghai").tz_localize(None)
    return ts


def incremental(state, start, end, table="news_documents", *, cached_recovery=False):
    progress = state.setdefault("coverage_" + table, {})
    failures = []
    for source, provider in (("sse", SSEProvider), ("szse", SZSEProvider)):
        source_state = progress.setdefault(source, {})
        last = source_state.get("through") or state.get("last_successful_date") or "2026-09-05"
        first = pd.Timestamp(start or last).date()
        if not start:
            # Legacy cursors did not prove that both markets had continuous
            # coverage. Seed an entire review window on first verified sync.
            window = 7
            if not source_state.get("since"):
                from trade_plan.policy import settings
                window = max(window, settings()[0].news_days + 3)
            first = min(first, end - timedelta(days=window))
        client = provider(use_cache=cached_recovery)
        client.cache_only = cached_recovery
        old_end = source_state.get("through")
        if first > end or (old_end and end < pd.Timestamp(old_end).date()):
            raise ValueError("公告日期范围有误或会使已验证进度倒退")
        if old_end and first > pd.Timestamp(old_end).date() + timedelta(days=1):
            raise ValueError("公告更新不能跨过未核查的日期")
        since = min(source_state.get("since") or str(first), str(first))
        source_state["error"] = "更新尚未完成"
        latest = None
        for day in pd.date_range(first, end):
            d = str(day.date())
            try:
                docs = client.fetch_announcements(d, d)
                # SSE labels a Friday evening release with Saturday's date.
                # Only count already public, timestamped filings. Do not move
                # the ingestion cursor one day ahead or skip the next refresh.
                if source == "sse" and day.date() == end:
                    following = str(end + timedelta(days=1))
                    extra = client.fetch_announcements(following, following)
                    now = pd.Timestamp.now(tz="Asia/Shanghai").tz_localize(None)
                    docs.extend(doc for doc in extra if (ts := _published(doc)) is not None
                                and ts.date() <= end and ts <= now)
                if docs:
                    docs = list({(doc.symbol, doc.document_id): doc for doc in docs}.values())
                    upsert_documents(docs, table=table, bulk=True)
                    source_state["last_nonempty"] = d
                    now = pd.Timestamp.now(tz="Asia/Shanghai").tz_localize(None)
                    for doc in docs:
                        stamp = _published(doc)
                        if stamp is not None and stamp <= now and stamp.date() <= end:
                            latest = max(stamp, latest) if latest is not None else stamp
                source_state.update(through=max(old_end or d, d), since=since, checked_at=datetime.now().isoformat(),
                                    latest_publication=latest.isoformat() if latest is not None else "",
                                    count=len(docs))
                if day.date() == end:
                    source_state["error"] = None
                print(f"[{source}] {d} {len(docs)} 份")
            except Exception as exc:
                source_state["error"] = f"{d} {type(exc).__name__}"
                failures.append(source)
                print(f"[{source}] {d} 未完成，保留上次进度 {type(exc).__name__} {str(exc)[:180]}")
                break
            finally:
                save_state(state)
    dates = [progress[x].get("through") for x in ("sse", "szse")]
    if all(dates) and table == "news_documents":
        state["last_successful_date"] = min(dates)
    state["sources_blocked"] = failures
    save_state(state)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
