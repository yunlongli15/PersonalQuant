from collections import namedtuple
from datetime import date, datetime
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from news.providers import CNINFOProvider, SZSEProvider, SSEProvider
from news.screening import media_coverage, risk_title
from personal_quant.strategy import universe
from scripts.quant.horizon_market import decompose
from scripts.quant.horizon_minutes import snapshot
from scripts.quant.horizon_rank import bucket
from scripts.quant.horizon_risk import name_bans
from scripts.quant.horizon_train import labels, split_mask
from scripts.quant.study_horizons import change_entry, choose
from trade_plan import snapshot as inputs
from trade_plan.exit_research import ExitLot, BY_NAME, Session
from trade_plan.policy import settings

BAR = namedtuple("Bar", "open high low close volume factor trade_date")
DAYS = pd.DatetimeIndex(["2025-12-29", "2025-12-30", "2025-12-31", "2026-01-05"])
SYM = "000627.SZ"


def test_open_labels_require_two_future_sessions_and_no_suspension_fill():
    price = pd.DataFrame({"a":[1.,10.,11.,14.],"b":[1.,np.nan,2.,3.]},index=DAYS)
    y = labels(price,1)
    assert y.a.iloc[0] == pytest.approx(.1)
    assert np.isnan(y.b.iloc[0]) and y.iloc[2:].isna().all().all()
    assert labels(price,2).a.iloc[0] == pytest.approx(.4)
    assert split_mask(DAYS,DAYS,(DAYS[0],DAYS[2]),1).tolist() == [True,False,False,False]
    assert not split_mask(DAYS,DAYS,(DAYS[0],DAYS[2]),2).any()


def test_market_decomposition_uses_yesterdays_universe_and_paired_marks():
    op = pd.DataFrame([[10.,1.],[9.,10.],[10.,10.]],index=DAYS[:3])
    cl = pd.DataFrame([[10.,1.],[9.9,10.],[10.,11.]],index=DAYS[:3])
    mask = pd.DataFrame([[True,False],[False,True],[True,True]],index=DAYS[:3])
    d,_ = decompose(op,cl,mask)
    assert d.overnight.iloc[0] == pytest.approx(-.1)
    assert d.intraday.iloc[0] == pytest.approx(.1)
    assert d.total.iloc[0] == pytest.approx(-.01)
    assert d.n.tolist() == [1,1]


def test_price_band_does_not_look_back_after_close():
    order = dict(action="WATCH",symbol=SYM,entry_low=9.8,entry_high=10.1)
    plan = {"rows":[order,dict(action="HOLD",symbol="held",shares=0)]}
    quotes = {s:BAR(10.,10.2,9.4,9.5,1000,1.,DAYS[1]) for s in (SYM,"held")}
    later,bars = change_entry(plan,quotes,"close_limit")
    assert bars[SYM].open == 9.5 and bars["held"].open == 10.
    assert quotes[SYM].open == 10. and order["entry_low"] == 9.8
    assert later["rows"][0]["entry_low"] == 0
    assert change_entry(plan,quotes,"close_band")[0]["rows"][0]["entry_low"] == 9.8
    quotes[SYM] = quotes[SYM]._replace(open=10.2,close=10.)
    assert change_entry(plan,quotes,"close_limit")[0]["rows"] == plan["rows"][1:]


@pytest.mark.parametrize("low,reason", [(9.1,"stop"),(9.9,"rebalance")])
def test_rank_at_close_never_delays_price_risk(low,reason):
    lot = ExitLot(BY_NAME["p3_s4"],BAR(10.,10.,10.,10.,1000,1.,DAYS[0]),300,*settings())
    bar = Session("2025-12-30",1,1.,10.,10.2,low,10.1,9.,11.,1000.)
    trade = lot.advance(bar,close_trim=300)[0]
    assert trade["reason"] == reason
    if reason=="stop":
        assert trade["price"]<10
    else:
        assert trade["price"]==10.1


def test_minute_requires_cross_source_price_agreement_and_volume():
    bars = {f"2025-12-29 {t}:00":dict(open=10.,close=p,volume=1000.)
            for t,p in (("09:35",9.9),("14:55",10.1),("15:00",10.2))}
    assert snapshot(bars,"2025-12-29",10.,10.2)==(9.9,10.1)
    assert snapshot(bars,"2025-12-29",10.,10.3) is None
    bars["2025-12-29 09:35:00"]["volume"]=0
    assert snapshot(bars,"2025-12-29",10.,10.2) is None


def test_selection_never_reads_later_year_or_final_price_filter():
    m = {"2024":{"net":.05},"2025":{"net":.02},"history":dict(net=.07,fees=5.,max_drawdown=-.04,entry_dates=70)}
    r = {k:dict(metrics=m) for k in ("prod/now/open/base","prod/now/open/cost","prod/now/close_band/base")}
    assert len(choose(r))==1 and choose(r)[0]["eligible"]
    assert [bucket(i) for i in [14,15,31,51,101,None]]==["kept","15-30","31-50","51-100","101+","out"]


def test_historical_name_changes_have_no_retroactive_effect():
    changes = pd.DataFrame(dict(symbol=[SYM,SYM], day=[DAYS[1],DAYS[3]],risk=[True,False]))
    bans = name_bans(changes,DAYS)
    assert [SYM in bans[d] for d in DAYS]==[False,True,True,False]


def test_listing_proxy_joins_ticker_not_integer_row_id(monkeypatch):
    sec = pd.DataFrame(dict(symbol=[SYM,"000001.SZ"], exchange=["SZ","SZ"],
                            list_date=[pd.NaT,pd.NaT],delist_date=[pd.NaT,pd.NaT]),index=[55,23])
    def query(sql,params):
        if "MIN(" in sql:
            return pd.DataFrame(dict(symbol=sec.symbol.to_list(),d=[DAYS[0]-pd.Timedelta(days=360),DAYS[0]]))
        return pd.DataFrame(dict(symbol=[SYM],last_trade=[DAYS[0]]))
    monkeypatch.setattr(universe,"_q",query)
    cfg = {"universe":dict(exchanges=["SZ"],min_listing_days=180,suspension=dict(max_absent_days=10),
                           liquidity=dict(enabled=False),st_filter=dict(enabled=False))}
    assert universe.build_universe(DAYS[0],cfg,sec).symbol.tolist()==[SYM]


@pytest.mark.parametrize("title",["无法在规定期限内披露年度报告","关于业绩预告修正的公告",
                                  "期末净资产可能为负值","存在内部控制重大缺陷","涉嫌信息披露违法违规",
                                  "关于股票可能被实施退市风险警示的公告","＊ＳＴ天茂：公司股票停牌"])
def test_risk_titles(title):
    assert risk_title(title)


def test_audit_checklist_is_not_proof_of_misuse():
    assert not risk_title("关于年度非经营性资金占用及其他关联资金往来情况的专项说明")
    assert risk_title("控股股东资金占用尚未偿还")
    assert risk_title("非经营性资金占用及其他关联资金往来情况与违规担保")


def test_other_security_is_not_media_coverage():
    item = dict(symbol=SYM,published_at="2026-01-05T12:00",fetched_at="2026-01-05T12:01")
    result = dict(status="OK",items=[item])
    now = datetime(2026,1,5,13)
    assert not media_coverage(result,now,60,SYM)
    assert media_coverage(result,now,60,"000001.SZ")


def test_announcement_cursor_must_cover_lookback(tmp_path,monkeypatch):
    root = tmp_path/"data/derived/news"
    root.mkdir(parents=True)
    monkeypatch.setattr(inputs,"PROJECT_ROOT",tmp_path)
    latest=dict(checked_at="2026-12-20T10:00",through="2026-12-20",latest_publication="2026-12-18T20:00")
    state = dict(coverage_news_documents=dict(sse=dict(latest,since="2026-10-14"),szse=dict(latest,since="2026-12-10")))
    (root/"update_state.json").write_text(json.dumps(state),encoding="utf8")
    assert set(inputs.source_issues(date(2026,12,18),60))=={"SZ"}


@pytest.mark.parametrize("cls,method,payload",[
    (SSEProvider,"get",dict(pageHelp=dict(total=2,data=[]))),
    (SZSEProvider,"post",dict(announceCount=2,data=[dict(id="1")])),
    (SZSEProvider,"post",dict(announceCount=2,data=[dict(id="1"),dict(id="1")]))])
def test_bad_announcement_pages_refuse_coverage(monkeypatch,cls,method,payload):
    p=cls(use_cache=False)
    monkeypatch.setattr(p,"save_cache",lambda *args:None)
    monkeypatch.setattr(p,method,lambda *a,**kw:SimpleNamespace(json=lambda:payload))
    with pytest.raises(ValueError):
        p.fetch_announcements("2026-12-18","2026-12-18")


def test_cninfo_uses_published_org_id(monkeypatch):
    p=CNINFOProvider()
    monkeypatch.setattr(p,"load_cache",lambda key:{'000627':'gssz0000627'} if key=='issuer_directory' else None)
    monkeypatch.setattr(p,"save_cache",lambda *a:None)
    def post(url,**kw):
        assert kw["data"]["stock"]=="000627,gssz0000627"
        return SimpleNamespace(json=lambda:dict(announcements=None,totalAnnouncement=0))
    monkeypatch.setattr(p,"post",post)
    assert p.fetch_announcements("2025-08-01","2025-08-02",SYM)==[]


def test_previously_cached_cninfo_does_not_require_network_or_directory(monkeypatch):
    p = CNINFOProvider()
    p.cache_only = True
    monkeypatch.setattr(p, "load_cache", lambda key: {"anns":[], "total":0}
                        if key.startswith("ann_v2_") else None)
    assert not p.fetch_announcements("2025-03-01", "2025-03-02", SYM)


def test_same_second_same_title_different_company_keeps_both_and_existing_links():
    import duckdb
    from news.schema import NewsDocument
    from news.storage import _issuer_ids
    a,b = [NewsDocument(document_id="legacy",source="sse",symbol=s,source_url="",
                       title="关于收到立案告知书的公告",published_at="2026-12-18 18:00")
           for s in ("600001.SH","600002.SH")]
    with duckdb.connect(":memory:") as conn:
        conn.execute("CREATE TABLE docs(document_id VARCHAR, symbol VARCHAR)")
        first = _issuer_ids(conn,[a,b],"docs")
        assert first[0].document_id == "legacy" and first[1].document_id != "legacy"
        conn.executemany("INSERT INTO docs VALUES (?,?)",[(d.document_id,d.symbol) for d in first])
        assert _issuer_ids(conn,[b,a],"docs") == first[::-1]


def test_media_requires_a_relevant_source_and_continues_after_one_malformed_response():
    from news.screening import fetch_press
    class Provider:
        def fetch(self, symbol):
            if symbol == "600001.SH":
                raise ValueError("错误响应")
            return [dict(title=t,content=c,code="123",date="2026-01-01 09:00") for t,c in [
                ("行业排行","000627 天茂 600888 其他公司"),
                ("其他公司被立案","600888"),("天茂集团或被实施风险警示","交易所公告")]]
    media = fetch_press(["600001.SH",SYM], Provider(), lambda:datetime(2026,1,5), names={SYM:"天茂集团"})
    assert media["600001.SH"]["status"] != "OK"
    assert [item["matched_in"] for item in media[SYM]["items"]] == ["标题"]


def test_non_events_and_risk_names():
    from trade_plan.policy import risk_name
    assert risk_name("ＤＲ ＊Ｓ Ｔ天茂") and risk_name("退市某某") and not risk_name("普通股票")
    assert not risk_title("年度关联方资金占用专项审计报告")
    assert not risk_title("防范控股股东、实际控制人及关联方资金占用制度")
    assert risk_title("年度关联方资金占用专项审计报告涉及违规担保")


def test_close_only_does_not_condition_on_the_open_or_change_sale_prices():
    plan = dict(rows=[dict(action="WATCH",symbol=SYM,entry_low=9.8,entry_high=10.1)])
    quotes = {SYM:BAR(10.5,10.7,9.4,10.,1000,1.,DAYS[1])}
    assert change_entry(plan,quotes,"close_band")[0]["rows"] == []
    assert change_entry(plan,quotes,"close_only")[1][SYM].open == 10.
    assert change_entry(plan,quotes,"wide_open")[1][SYM].open == 10.5


def test_matched_interval_resamples_same_sessions():
    from scripts.quant.horizon_timing import interval
    a = dict(history=[dict(day=i,equity=100+i) for i in range(23)],metrics=dict(all=dict(start=100)))
    assert interval(a,a,n=50)==[0.,0.]
    with pytest.raises(ValueError):
        interval(a,dict(a,history=a["history"][1:]))


@pytest.mark.parametrize("opening,am,pm,expected", [
    (10.,10.05,9.95,"两边均合格"),(10.,10.15,9.9,"仅尾盘"),
    (10.,9.95,9.6,"仅早盘"),(10.3,10.,10.,"均不合格")])
def test_forward_times_include_missed_opportunities_and_blocked_exits(opening,am,pm,expected):
    from scripts.quant.horizon_forward import opportunity
    order = dict(shares=100,entry_low=9.8,entry_high=10.1)
    ref = dict(close=10.,factor=1.)
    b = BAR(opening,10.5,9.5,10.,1000.,1.,DAYS[1])
    e = BAR(10.,10.,9.5,10.,1000.,1.,DAYS[2])
    minute = {f"2025-12-30 {t}:00":dict(open=opening,close=p,volume=100.)
              for t,p in (("09:35",am),("14:55",pm),("15:00",10.))}
    r = opportunity(order,ref,b,e,minute,settings()[1])
    assert r["group"]==expected
    if expected=="两边均合格":
        assert r["late"]["net"] > r["morning"]["net"]
    blocked = opportunity(order,ref,b,e._replace(open=9.),minute,settings()[1])
    assert blocked["exit_issue"] and blocked["late"]["net"] is None
    assert opportunity(order,ref,b,None,minute,settings()[1])["group"]=="缺行情或停牌"


def test_forward_excludes_new_selections_after_open_and_failed_coverage():
    from scripts.quant.horizon_forward import watchlist, KEY
    item = dict(simulation=True,observed_at="2025-12-30T09:30:00",execution_day="2025-12-30",
                plans={KEY:dict(rows=[dict(action="WATCH",symbol=SYM)],blockers=[])},
                source_issues={})
    with pytest.raises(ValueError):
        list(watchlist(item))
    item.update(observed_at="2025-12-29T20:30:00",source_issues={"SZ":"缺档"})
    with pytest.raises(ValueError):
        list(watchlist(item))
