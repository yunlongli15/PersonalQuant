"""Point-in-time risk evidence independent of model features."""
from collections import defaultdict
from datetime import datetime, timedelta
from html import unescape
import json
import re
import unicodedata

from personal_quant import config
from news.providers.base import BaseNewsProvider, SourceBlockedError


LEGACY_DANGER = re.compile(
    r"风险警示|退市|终止上市|被实施\*?ST|立案(?:调查|告知|通知)|被立案|"
    r"行政处罚|无法表示意见|否定意见|非标准审计|持续经营.*(?:不确定|风险)|"
    r"资金占用|违规担保|重大违法|财务造假|虚假记载|破产|重整|债务逾期|"
    r"被留置|刑事拘留|业绩预亏|预计亏损|重大诉讼|银行账户.*冻结", re.I)

# Independent review flags, not a legal determination of ST status.
EARLY_WARNING = re.compile(
    r"(?:无法|未能|不能|未在|未按).{0,15}(?:披露|出具).{0,14}(?:年报|年度报告|定期报告|审计报告)|"
    r"(?:年报|年度报告|定期报告).{0,8}(?:延期披露|无法按期|无法披露)|"
    r"内(?:部控制|控).{0,12}(?:重大缺陷|非标|失效|不健全)|"
    r"(?:期末)?净资产.{0,8}(?:为负|负值|低于零)|"
    r"(?:前期|重大)会计差错更正|业绩(?:预告|快报).{0,5}(?:更正|修正)|"
    r"涉嫌(?:信披|信息披露).{0,6}(?:违法|违规)|"
    r"主要(?:银行)?账户.{0,6}冻结|主要业务.{0,6}停[滞产]|"
    r"债务违约|未能清偿到期债务|被申请(?:预)?破产|"
    r"主动撤回.{0,8}上市|连续停牌|(?:可能|面临|将|遭|戴帽|被).{0,6}(?:戴帽|\*?ST)(?![A-Z])|"
    r"^\*?ST[\u4e00-\u9fff]", re.I)


def risk_title(title):
    """Do not flag routine auditor checklists solely for mentioning occupancy."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", title))
    clean = re.sub(r"(?:非经营性)?资金占用(?:及|和|与)其他关联方?资金往来", "", text)
    clean = re.sub(r"关联方资金占用(?:情况的?)?(?:专项审计报告|专项说明|报告(?:\d{4})?$)", "", clean)
    clean = re.sub(r"防范[^，。]{0,30}资金占用(?:管理)?制度", "", clean)
    hit = LEGACY_DANGER.search(clean) or EARLY_WARNING.search(text)
    return hit.group() if hit else ""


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
        match = risk_title(title)
        if match:
            hits[item["symbol"]].append({
                "source": item["source"], "title": title, "url": item.get("source_url"),
                "published": pub.isoformat(), "seen": seen.isoformat(), "hit": match,
            })
    return dict(hits)


def media_coverage(result, cutoff, days, symbol=None):
    """A successful HTTP request alone cannot establish recent coverage."""
    if result.get("status") != "OK":
        return "新闻未覆盖 · " + result.get("status", "未检查")
    for entry in result.get("items", []):
        if symbol and entry.get("symbol") != symbol:
            continue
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


def issuer_mention(row, symbol, name=""):
    """Require an explicit identifier. A ticker in a multi-stock list is insufficient."""
    def clean(value):
        return re.sub(r"<[^>]+>", "", unescape(unicodedata.normalize("NFKC", str(value or ""))))
    title, content = clean(row.get("title")), clean(row.get("content"))
    codes = re.compile(r"(?<!\d)(?:[036]\d{5})(?!\d)")
    code = symbol[:6]
    name = clean(name).strip()
    if code in codes.findall(title) or (len(name) >= 3 and name in title):
        return "标题"
    mentions = set(codes.findall(content + " " + title))
    if mentions - {code}:
        return ""
    return "摘要" if code in mentions or (len(name) >= 3 and name in content) else ""


def fetch_press(symbols, provider=None, clock=datetime.now, *, names=None):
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
                match = issuer_mention(row, symbol, (names or {}).get(symbol))
                if title and pub <= seen and match:
                    items.append({"symbol": symbol, "title": title, "source": "东方财富",
                                  "matched_in": match,
                                  "source_url": f"https://finance.eastmoney.com/a/{row['code']}.html",
                                  "published_at": pub.isoformat(), "fetched_at": seen.isoformat()})
            results[symbol] = {"status": "OK" if items else "无有效结果", "items": items}
        except Exception as exc:
            # A malformed result for one ticker need not silence the whole list.
            # Stop immediately on blocking and on transport failures.
            stopped = isinstance(exc, (SourceBlockedError, RuntimeError, OSError))
            results[symbol] = {"status": type(exc).__name__, "items": []}
    return results
