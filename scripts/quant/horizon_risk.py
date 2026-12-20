"""Use only as-of name changes and archived headlines, never today's ST flag in a backtest."""
import argparse
from datetime import timedelta
import json
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from news.providers.base import RAW_NEWS
from news.providers import CNINFOProvider
from news.screening import LEGACY_DANGER, risk_title
from personal_quant import config
from scripts.quant.horizon_train import ROOT, START, END
from trade_plan.desk import write
from trade_plan.policy import MAIN, risk_name
from trade_plan.snapshot import reader


def archive(fetch=False):
    path = ROOT / "sz_names.parquet"
    if fetch:
        config.require_online("深交所历史简称变更")
        from akshare.stock.stock_info import stock_info_sz_change_name
        stock_info_sz_change_name("简称变更").to_parquet(path, index=False)
    sz = pd.read_parquet(path)
    names = []
    for day, code, before, after in sz[["变更日期","证券代码","变更前简称","变更后简称"]].itertuples(index=False,name=None):
        s = code+".SZ"
        if MAIN.fullmatch(s) and str(day) <= END:
            names.append((s, pd.Timestamp(day), risk_name(after), risk_name(before), after))
    # Security names attached to SSE filings are only observations, not the
    # authoritative effective dates. Wait for both publication and archive day.
    samples = {}
    for p in sorted((RAW_NEWS / "sse").glob("bulletin_v2_*_sz1000_bp*.json")):
        _, _, start, end, *_ = p.name.split("_")
        if start != end or not "2023-01-01" <= start <= END:
            continue
        for item in json.loads(p.read_text("utf-8"))["rows"]:
            code = str(item.get("SECURITY_CODE") or "")+".SH"
            name = str(item.get("SECURITY_NAME") or "").strip()
            pub = str(item.get("ADDDATE") or "")[:10]
            if not MAIN.fullmatch(code) or not name or not pub:
                continue
            day = max(start, pub)
            if day <= END and ((code, day) not in samples or risk_name(name)):
                samples[code, day] = name
    prior = {}
    for (s, d), name in sorted(samples.items()):
        flag = risk_name(name)
        if s not in prior or prior[s] != flag:
            names.append((s,pd.Timestamp(d),flag,prior.get(s,True),name))
        prior[s] = flag
    result = pd.DataFrame(names, columns=["symbol","day","risk","before","name"])
    result = result.sort_values(["day","symbol","risk"]).drop_duplicates(["symbol","day"], keep="last")
    result.to_parquet(ROOT/"name_events.parquet",index=False)
    print("symbol transitions",len(result),flush=True)


def name_bans(events, days):
    """Carry the last observed state forward only from its effective session."""
    changes = iter(events.sort_values("day").itertuples())
    state, result = set(), {}
    row = next(changes,None)
    for day in days:
        while row and row.day <= day:
            (state.add if row.risk else state.discard)(row.symbol)
            row = next(changes,None)
        result[day] = frozenset(state)
    return result


def recover_examples():
    """Targeted case review only. Never use this outcome-selected data to place/filter trades."""
    events = pd.read_parquet(ROOT/"name_events.parquet")
    select = events.risk & ~events.before & (events.day>=START)
    targets = events[select].drop_duplicates("symbol").sort_values("day")
    # One out of every three warning dates gets a matched non-warning example.
    # Use the same venue and nearest prior trading price. This comparison is
    # descriptive only and cannot be used to estimate population precision.
    prices = pd.read_parquet(ROOT / "market.parquet")
    prices = prices[prices.eligible].pivot(index="signal",columns="symbol",values="close")
    active = name_bans(events,prices.index)
    negatives = []
    used = set(targets.symbol)
    for row in targets.iloc[::3].itertuples():
        i = prices.index.searchsorted(row.day)-1
        if i<0:
            continue
        day = prices.index[i]
        candidates = prices.iloc[i].dropna()
        level = candidates.get(row.symbol)
        if level is None:
            observed = prices.loc[:day,row.symbol].dropna() if row.symbol in prices else []
            level = observed.iloc[-1] if len(observed) else candidates.median()
        for key in (candidates-level).abs().sort_values().index:
            if key[-2:]==row.symbol[-2:] and key not in used and key not in active[day]:
                used.add(key)
                negatives.append(dict(symbol=key,day=row.day,name="control"))
                break
    cohort = pd.concat([targets[["symbol","day","name"]],pd.DataFrame(negatives)],ignore_index=True)
    client = CNINFOProvider()
    rows, absent = [], []
    config.require_online("风险警示样本历史公告核查")
    for row in cohort.itertuples():
        lo, hi = (row.day-pd.Timedelta(days=d) for d in (60,1))
        try:
            items = client.fetch_announcements(str(lo.date()),str(hi.date()),symbol=row.symbol)
        except LookupError:
            absent.append(row.symbol)
            continue
        print(row.symbol, len(items),flush=True)
        for doc in items:
            if doc.published_at is not None and lo.date() <= doc.published_at.date() <= hi.date():
                rows.append(dict(symbol=doc.symbol, pub=str(doc.published_at.date()),
                                 title=doc.title, url=doc.source_url))
    write(ROOT/"cninfo_cases.json",dict(rows=rows,unknown=absent,controls=negatives))


def audit():
    names = pd.read_parquet(ROOT/"name_events.parquet")
    starts = names[names.risk & ~names.before & (names.day>=START)]
    starts = starts.drop_duplicates("symbol")
    print("new warnings", len(starts), flush=True)
    cases = ROOT/"cninfo_cases.json"
    if cases.exists():
        from trade_plan.desk import read
        supplemental = read(cases)
        controls = pd.DataFrame(supplemental.get("controls",[]))
        if not controls.empty:
            controls["day"] = pd.to_datetime(controls.day)
            starts = pd.concat([starts,controls],ignore_index=True)
    with reader() as conn:
        # Publication-time diagnostics only. Fetched later, never injected into live history.
        df = conn.execute("""
          SELECT DISTINCT symbol, title, CAST(published_at AS DATE) AS pub
          FROM (SELECT symbol, title, published_at FROM news_documents_v2
                UNION ALL SELECT symbol, title, published_at FROM news_documents)
          WHERE published_at >= '2023-11-01' AND published_at < '2026-12-19'
            AND title IS NOT NULL AND symbol IN (SELECT unnest(?::VARCHAR[]))
        """, [starts.symbol.tolist()]).fetch_df()
    if cases.exists():
        frame = pd.DataFrame(supplemental["rows"])
        if not frame.empty:
            df = pd.concat([df, frame[["symbol","title","pub"]]],ignore_index=True)
    df["pub"] = pd.to_datetime(df.pub).astype("datetime64[ns]")
    df = df.drop_duplicates()
    rows = []
    for row in starts.itertuples():
        day = pd.Timestamp(row.day).to_pydatetime()
        cross = df[(df.symbol==row.symbol) & (df.pub < day) &
                   (df.pub >= day-timedelta(days=60))]
        clean = cross.title.str.replace(r"<[^>]+>|\s+", "", regex=True)
        # Sources have different timestamp resolution. Tie-break on title so
        # the example displayed for the earliest date is reproducible.
        new = cross[clean.map(risk_title).astype(bool)].sort_values(["pub","title"])
        early = new[new.pub <= day-timedelta(days=5)]
        prior = clean[cross.pub <= day-timedelta(days=5)]
        indirect = early[~early.title.str.contains(r"风险警示|退市|终止上市|\*?ST",case=False)]
        rows.append(dict(symbol=row.symbol, day=str(row.day.date()), name=row.name, articles=len(cross),
                         legacy=bool(clean.str.contains(LEGACY_DANGER).any()), warning=len(new)>0,
                         five_days=len(early)>0, legacy_early=bool(prior.str.contains(LEGACY_DANGER).any()),
                         indirect=len(indirect)>0,
                         lead=(row.day-new.pub.min()).days if len(new) else None,
                         first=new.title.iloc[0] if len(new) else None))
    write(ROOT/"warning_audit.json",rows)
    for e in (".SZ",".SH"):
        part = [r for r in rows if r["symbol"].endswith(e) and r["name"]!="control"]
        print(e,len(part),sum(r["articles"]>0 for r in part),
              [sum(r[k] for r in part) for k in ("legacy","warning","five_days")])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--fetch",action="store_true")
    p.add_argument("--audit-only",action="store_true")
    p.add_argument("--cases",action="store_true")
    args=p.parse_args()
    if not args.audit_only:
        archive(args.fetch)
    if args.cases:
        recover_examples()
    audit()
