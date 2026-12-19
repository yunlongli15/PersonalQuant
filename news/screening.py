"""Point-in-time risk evidence independent of model features."""
from collections import defaultdict
from datetime import datetime, timedelta
from html import unescape
import json
import re

from personal_quant import config
from news.providers.base import BaseNewsProvider, SourceBlockedError


DANGER = re.compile(
    r"风险警示|退市|终止上市|被实施\*?ST|立案(?:调查|告知|通知)|被立案|"
    r"行政处罚|无法表示意见|否定意见|非标准审计|持续经营.*(?:不确定|风险)|"
    r"资金占用|违规担保|重大违法|财务造假|虚假记载|破产|重整|债务逾期|"
    r"被留置|刑事拘留|业绩预亏|预计亏损|重大诉讼|银行账户.*冻结", re.I)


def evidence(items, cutoff, days):
    """Both publication and first observation must precede the decision."""
    hits = defaultdict(list)
    for item in items:
        pub, seen = (datetime.fromisoformat(str(item[k])) for k in ("published_at", "fetched_at"))
        if not cutoff - timedelta(days=days) <= pub <= cutoff or seen > cutoff:
            continue
        if not item.get("time_known", True) and pub.date() >= cutoff.date():
            continue
        title = re.sub(r"<[^>]+>", "", unescape(item["title"]))
        match = DANGER.search(re.sub(r"\s+", "", title))
        if match:
            hits[item["symbol"]].append({
                "source": item["source"], "title": title, "url": item.get("source_url"),
                "published": pub.isoformat(), "seen": seen.isoformat(), "hit": match.group(),
            })
    return dict(hits)


def media_coverage(result, cutoff, days):
    """A successful HTTP request alone cannot establish recent coverage."""
    if result.get("status") != "OK":
        return "新闻未覆盖 · " + result.get("status", "未检查")
    for entry in result.get("items", []):
        pub = datetime.fromisoformat(entry["published_at"])
        seen = datetime.fromisoformat(entry["fetched_at"])
        if cutoff - timedelta(days=days) <= pub <= seen <= cutoff:
            return ""
    return "缺少观察期内的有效新闻"


def official(conn, cutoff, days):
    rows = conn.execute("""
        SELECT symbol, source, title, source_url, published_at, fetched_at, time_known
        FROM news_documents
        WHERE status != 'failed' AND title IS NOT NULL AND symbol IS NOT NULL
        AND published_at BETWEEN ? AND ? AND fetched_at <= ?
        ORDER BY published_at DESC
    """, [cutoff - timedelta(days=days), cutoff, cutoff]).fetch_df().to_dict("records")
    return evidence(rows, cutoff, days)


class StockPress(BaseNewsProvider):
    """Recent public media headlines. Keep these outside the model's corpus."""
    name = "eastmoney_press"

    def fetch_announcements(self, start, end, symbol=None):
        raise NotImplementedError("媒体新闻不得写入交易所公告库")

    def fetch(self, symbol):
        config.require_online("个股新闻")
        callback = "stockNews"
        query = {"uid": "", "keyword": symbol[:6], "type": ["cmsArticleWebOld"],
                 "client": "web", "clientType": "web", "clientVersion": "curr",
                 "param": {"cmsArticleWebOld": {"searchScope": "default", "sort": "time",
                            "pageIndex": 1, "pageSize": 50, "preTag": "", "postTag": ""}}}
        response = self.get("https://search-api-web.eastmoney.com/search/jsonp",
                            params={"cb": callback, "param": json.dumps(query)},
                            headers={"Referer": "https://so.eastmoney.com/"},
                            timeout=8, retries=1)
        data = response.text.strip().rstrip(";")
        if not data.startswith(callback + "(") or not data.endswith(")"):
            raise ValueError("无法识别新闻响应")
        return json.loads(data[len(callback)+1:-1])["result"]["cmsArticleWebOld"]


def fetch_press(symbols, provider=None, clock=datetime.now):
    """Empty result, parse error and blocking all mean UNKNOWN coverage."""
    provider = provider or StockPress()
    results = {}
    stopped = False
    for symbol in dict.fromkeys(symbols):
        if stopped:
            results[symbol] = {"status": "来源暂停", "items": []}
            continue
        try:
            rows = provider.fetch(symbol)
            seen = clock()
            items = []
            for row in rows:
                pub = datetime.fromisoformat(row["date"])
                title = str(row.get("title") or "").strip()
                if title and pub <= seen:
                    items.append({"symbol": symbol, "title": title, "source": "东方财富",
                                  "source_url": f"https://finance.eastmoney.com/a/{row['code']}.html",
                                  "published_at": pub.isoformat(), "fetched_at": seen.isoformat()})
            results[symbol] = {"status": "OK" if items else "无有效结果", "items": items}
        except Exception as exc:
            stopped = isinstance(exc, SourceBlockedError) or not results
            results[symbol] = {"status": type(exc).__name__, "items": []}
    return results
