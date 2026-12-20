"""Smoke test the decision desk without publishing plans, trading, or changing its press cache."""
import argparse
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from news.screening import evidence, fetch_press, media_coverage
from pipeline import signals
from scripts.news.update_news import load_state
from scripts.quant.horizon_train import ROOT
from trade_plan import snapshot
from trade_plan.decision import candidates, make_plan
from trade_plan.desk import check_clock, read, write
from trade_plan.policy import settings


def main(online):
    day = date.fromisoformat(signals.signals_state()["as_of"])
    nxt = snapshot.next_session(day)
    now = snapshot.now_cn()
    check_clock(day, nxt, now)
    policy, costs = settings()
    policy = replace(policy, top_k=3, rank_buffer=11, turnover=.45)
    df = snapshot.read_signals(day)
    progress = load_state().get("coverage_news_documents", {})
    with snapshot.reader() as conn:
        inputs = snapshot.market(conn, day, now, policy)
        totals = conn.execute("""
            SELECT source, count(*), count(distinct symbol), max(published_at)
            FROM news_documents WHERE status != 'failed' AND symbol IS NOT NULL
            AND published_at BETWEEN ? AND ? AND fetched_at <= ?
            AND (time_known OR CAST(published_at AS DATE) < ?)
            GROUP BY source ORDER BY 1
        """, [now-timedelta(days=policy.news_days), now, now, now.date()]).fetchall()
    _, close, _, hits = inputs
    pool, rejected = candidates(df, close, 66000., policy, {}, hits, policy.media_candidates)
    path = ROOT / f"press_check_{day}.json"
    if online:
        media = fetch_press(pool, clock=snapshot.now_cn, names={s: r.name for s,r in pool.items()})
        write(path, media)
    else:
        media = read(path, {})
    if set(media) != set(pool):
        raise ValueError("缺少本次候选新闻，请用 --fetch 联网核查")
    cutoff = snapshot.now_cn()
    check_clock(day, nxt, cutoff)
    issues = snapshot.source_issues(day)
    def preview(problems, press):
        return make_plan(day, nxt, df, inputs, 66000., {}, policy, costs,
                         source_issues=problems, media=press, cutoff=cutoff)
    def count(p):
        return sum(row["action"] == "WATCH" for row in p["rows"])
    plan = preview(issues, media)
    missing = count(preview({"SH":"缺公告","SZ":"缺公告"}, media))
    empty = count(preview(issues, {}))
    if missing or empty:
        raise ValueError("缺失公告或媒体时仍然产生了新候选")
    covered = [s for s in pool if not media_coverage(media[s], cutoff, policy.news_days, s)]
    press_hits = evidence((x for s in pool for x in media[s]["items"]), cutoff, policy.news_days)
    rejected_news = [r for r in rejected if r["symbol"] in hits and r["reason"] == hits[r["symbol"]][0]["title"]]
    details = dict(signal=day, execution=nxt, checked=cutoff, regime=plan["regime"],
                   coverage=progress, sources=totals, issues=issues, days=policy.news_days,
                   pool=len(pool), covered=len(covered), uncovered=sorted(set(pool)-set(covered)),
                   headlines=sum(len(x["items"]) for x in media.values()), press_hits=press_hits,
                   excluded_by_announcement=rejected_news, risk_symbols=len(hits),
                   with_news=count(plan), without_official=missing, without_media=empty,
                   blockers=plan["blockers"])
    write(ROOT / "coverage.json", details)
    print({k:v for k,v in details.items() if k not in ("coverage","press_hits","excluded_by_announcement")})
    print("official exclusions", len(rejected_news), "press exclusions",len(press_hits))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true", help="只查询模拟候选的公开媒体信息")
    main(parser.parse_args().fetch)
