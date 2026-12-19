# -*- coding: utf-8 -*-
"""HTML rendering (STEP 7F). Formatting only — all values arrive from
webapp/services.py. No external assets, so the UI works offline."""

from __future__ import annotations

from typing import Dict, List, Optional

from . import svg

CSS = """
:root{--bg:#0f1419;--panel:#161c23;--ink:#e6edf3;--muted:#8b98a5;
--line:#242c36;--ok:#3fb950;--warn:#d29922;--bad:#f85149;--accent:#58a6ff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:14px/1.5 "Segoe UI",system-ui,-apple-system,sans-serif}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
header{display:flex;align-items:center;gap:18px;padding:12px 20px;
background:var(--panel);border-bottom:1px solid var(--line);
position:sticky;top:0;z-index:10;flex-wrap:wrap}
header .brand{font-weight:600;letter-spacing:.3px}
nav{display:flex;gap:14px;flex-wrap:wrap}
nav a{color:var(--muted)}
nav a.active{color:var(--ink);font-weight:600}
main{padding:20px;max-width:1400px;margin:0 auto}
.grid{display:grid;gap:16px}
.cols-4{grid-template-columns:repeat(auto-fit,minmax(210px,1fr))}
.cols-2{grid-template-columns:repeat(auto-fit,minmax(420px,1fr))}
.card{background:var(--panel);border:1px solid var(--line);
border-radius:10px;padding:16px}
.card h2{margin:0 0 12px;font-size:15px;color:var(--muted);
font-weight:600;text-transform:uppercase;letter-spacing:.6px}
.kpi{font-size:26px;font-weight:600;margin:4px 0}
.kpi.small{font-size:19px}
.pos{color:var(--ok)}.neg{color:var(--bad)}.muted{color:var(--muted)}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:7px 8px;text-align:right;border-bottom:1px solid var(--line)}
th:first-child,td:first-child,th.l,td.l{text-align:left}
th{color:var(--muted);font-weight:500;position:sticky;top:56px;
background:var(--panel)}
tr:hover td{background:#1b232c}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;
font-size:12px;border:1px solid var(--line)}
.badge.ok{color:var(--ok);border-color:#1f4d29}
.badge.warn{color:var(--warn);border-color:#5c4512}
.badge.bad{color:var(--bad);border-color:#5c1f1c}
.chart{width:100%;height:auto;background:transparent}
.chart-title{fill:var(--muted);font-size:12px}
.axis{fill:var(--muted);font-size:10px}
.grid{stroke:var(--line);stroke-width:1}
.donut-center{fill:var(--ink);font-size:16px;font-weight:600}
form.stack{display:grid;gap:10px;max-width:560px}
label{display:grid;gap:4px;font-size:13px;color:var(--muted)}
textarea,input,select,button{padding:8px 10px;border-radius:6px;
border:1px solid var(--line);background:#0d1117;color:var(--ink);
font-size:14px}
button{background:var(--accent);color:#06121f;font-weight:600;
border:none;cursor:pointer;padding:10px 16px}
button.secondary{background:#21262d;color:var(--ink)}
.note{color:var(--muted);font-size:12px;margin-top:8px}
.banner{padding:10px 14px;border-radius:8px;margin-bottom:14px;
border:1px solid var(--line);background:var(--panel)}
.banner.warn{border-color:#5c4512;color:var(--warn)}
.banner.bad{border-color:#5c1f1c;color:var(--bad)}
footer{color:var(--muted);font-size:12px;padding:22px 20px;
text-align:center}
"""

#: 界面中文名（内部枚举值保持不变，只影响显示）
PRODUCT_TYPE_CN = {
    "cash": "现金", "money_fund": "货币基金", "bond_fund": "债券基金",
    "index_fund": "指数基金", "qdii": "QDII 基金", "stock": "股票",
    "etf": "ETF", "gold": "黄金", "other": "其他",
}
PLATFORM_KIND_CN = {
    "fund_platform": "基金平台", "bank": "银行", "broker": "券商",
    "cash": "现金", "other": "其他",
}
#: 股票类：录入口径与基金不同（股数 × 现价 + 成本价 → 浮盈）
STOCK_TYPES = ("stock", "etf")

NAV = [
    ("/", "总览"),
    ("/wealth/overview", "资产总览"),
    ("/wealth/daily-update", "每日录入"),
    ("/wealth/positions", "持仓明细"),
    ("/wealth/transactions", "交易流水"),
    ("/wealth/performance", "收益表现"),
    ("/wealth/accounts", "账户总览"),
    ("/quant/signals", "今日信号"),
    ("/quant/forecasts", "价格预测"),
    ("/quant/trade-plan", "交易计划"),
    ("/quant/paper-live", "模拟盘"),
    ("/quant/research", "研究状态"),
    ("/data/status", "数据状态"),
    ("/settings", "设置"),
]


def esc(s) -> str:
    return (str("" if s is None else s).replace("&", "&amp;")
            .replace("<", "&lt;").replace(">", "&gt;"))


def money(v, digits: int = 2) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):,.{digits}f}"
    except (TypeError, ValueError):
        return esc(v)


def pct(v, digits: int = 2) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v)*100:.{digits}f}%"
    except (TypeError, ValueError):
        return esc(v)


def signed_class(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "muted"
    return "pos" if f > 0 else ("neg" if f < 0 else "muted")


def layout(title: str, active: str, body: str) -> str:
    nav = "".join(
        f'<a href="{href}" class="{"active" if href == active else ""}">'
        f'{esc(label)}</a>' for href, label in NAV)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} · PersonalQuant</title><style>{CSS}</style></head>
<body><header><span class="brand">PersonalQuant</span>
<nav>{nav}</nav></header><main>{body}</main>
<footer>本地运行 · 仅研究用途 · 不构成投资建议 · 无自动下单</footer>
</body></html>"""


def kpi(label: str, value: str, sub: str = "", cls: str = "") -> str:
    return (f'<div class="card"><h2>{esc(label)}</h2>'
            f'<div class="kpi {cls}">{value}</div>'
            f'<div class="note">{esc(sub)}</div></div>')


def table(headers: List[str], rows: List[List[str]],
          left_cols: Optional[List[int]] = None) -> str:
    left = set(left_cols or [0])
    head = "".join(
        f'<th class="{"l" if i in left else ""}">{esc(h)}</th>'
        for i, h in enumerate(headers))
    body = "".join(
        "<tr>" + "".join(
            f'<td class="{"l" if i in left else ""}">{c}</td>'
            for i, c in enumerate(r)) + "</tr>" for r in rows)
    if not rows:
        body = (f'<tr><td class="l muted" colspan="{len(headers)}">'
                f'暂无数据</td></tr>')
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def not_available(vm: Dict) -> str:
    return (f'<div class="banner warn">{esc(vm.get("reason", "暂无数据"))}'
            f'</div>')


# ---------------------------------------------------------------------------
# pages
# ---------------------------------------------------------------------------

def dashboard(wealth: dict, signals: dict, data: dict) -> str:
    body = []
    if not wealth.get("available"):
        body.append(f'<div class="banner warn">财富数据库：'
                    f'{esc(wealth.get("reason"))}</div>')
    else:
        body.append('<div class="grid cols-4">'
                    + kpi("总资产", money(wealth["net_worth"]),
                          f'数据日期 {esc(wealth.get("as_of") or "—")}')
                    + kpi("今日盈亏", money(wealth["day_pnl"]),
                          "投资收益（已剔除本金进出）",
                          signed_class(wealth["day_pnl"]))
                    + kpi("今年盈亏", money(wealth["year_pnl"]),
                          "年初至今", signed_class(wealth["year_pnl"]))
                    + kpi("累计收益率", pct(wealth.get("twr")),
                          f'TWR · XIRR {pct(wealth.get("mwr_xirr"))}')
                    + "</div>")
        body.append('<div class="grid cols-2" style="margin-top:16px">')
        body.append('<div class="card"><h2>资产净值</h2>'
                    + svg.line_chart([{"name": "资产净值",
                                       "points": wealth["curve_points"]}],
                                     title="资产净值（元）")
                    + "</div>")
        body.append('<div class="card"><h2>资产配置</h2>'
                    + svg.donut(list(wealth["by_category"].items()),
                                title="按资产类别")
                    + "</div></div>")
        body.append('<div class="grid cols-2" style="margin-top:16px">'
                    '<div class="card"><h2>累计投资收益</h2>'
                    + svg.line_chart([{"name": "P&L",
                                       "points": wealth["pnl_points"]}],
                                     title="累计投资收益（元）")
                    + "</div>")
        body.append('<div class="card"><h2>按平台分布</h2>'
                    + svg.bar_chart([k for k, _ in
                                     sorted(wealth["by_platform"].items(),
                                            key=lambda kv: -kv[1])],
                                    [v for _, v in
                                     sorted(wealth["by_platform"].items(),
                                            key=lambda kv: -kv[1])],
                                    title="各平台市值（元）")
                    + "</div></div>")

    # quant signals
    body.append('<div class="card" style="margin-top:16px">'
                '<h2>模型排名 · 未经过账户、市场和新闻筛选</h2>')
    if not signals.get("available"):
        body.append(not_available(signals))
    else:
        rows = [[f'{r.get("raw_rank")}', esc(r.get("symbol")),
                 esc(r.get("name")), f'{r.get("prediction"):+.4f}']
                for r in signals["rows"][:10]]
        body.append(table(["#", "代码", "名称", "信号分"], rows,
                          left_cols=[0, 1, 2]))
        body.append(f'<div class="note">数据日期 {esc(signals.get("as_of"))} · '
                    f'{signals.get("n_symbols")} 只已评分 · '
                    f'<a href="/quant/signals">查看原始信号</a></div>')
    body.append("</div>")

    # data status
    body.append('<div class="card" style="margin-top:16px">'
                '<h2>数据状态</h2>')
    if not data.get("available"):
        body.append(not_available(data))
    else:
        rows = []
        for r in data["rows"]:
            badge = {"OK": '<span class="badge ok">✓ OK</span>',
                     "STALE": '<span class="badge warn">⚠ DATA STALE</span>',
                     "MISSING": '<span class="badge bad">✗ missing</span>',
                     "UNKNOWN": '<span class="badge">— not computed</span>'} \
                .get(r["status"], esc(r["status"]))
            rows.append([esc(r["domain"]), esc(r["latest"] or "—"),
                         esc(r["expected"] or "—"), badge,
                         esc(r.get("detail") or "")])
        body.append(table(["数据域", "最新", "应有", "状态", "说明"], rows, left_cols=[0, 1, 2, 4]))
    body.append("</div>")
    return layout("总览", "/", "".join(body))


def wealth_overview(vm: dict) -> str:
    body = ['<h2 style="margin-top:0">资产总览</h2>']
    if not vm.get("available"):
        body.append(f'<div class="banner warn">{esc(vm.get("reason"))}'
                    f'<div class="note">Add products and today\'s amounts '
                    f'in <a href="/wealth/daily-update">Daily Update</a>.'
                    f'</div></div>')
        return layout("资产总览", "/wealth/overview", "".join(body))
    body.append('<div class="grid cols-4">'
                + kpi("净资产", money(vm["net_worth"]),
                      f'数据日期 {esc(vm.get("as_of") or "—")}')
                + kpi("累计投入本金", money(vm["invested_capital"]))
                + kpi("累计盈亏", money(vm["total_pnl"]), "已剔除本金进出",
                      signed_class(vm["total_pnl"]))
                + kpi("分红收入 / 费用", f'{money(vm["income"])} / '
                      f'{money(vm["fees"])}')
                + "</div>")
    body.append('<div class="grid cols-2" style="margin-top:16px">'
                '<div class="card"><h2>资产净值曲线</h2>'
                + svg.line_chart([{"name": "net worth",
                                   "points": vm["curve_points"]}],
                                 title="资产净值（元）")
                + "</div><div class=\"card\"><h2>资产配置</h2>"
                + svg.donut(list(vm["by_category"].items()),
                            title="按资产类别") + "</div></div>")
    rows = [[esc(h["name"]), esc(h["product_type"]),
             money(h["units"], 2), money(h["nav"], 4),
             money(h["market_value"]), pct(h["weight"])]
            for h in vm["holdings"]]
    body.append('<div class="card" style="margin-top:16px">'
                '<h2>持仓明细</h2>'
                + table(["名称", "类型", "份额", "净值", "市值", "占比"],
                        rows, left_cols=[0, 1]) + "</div>")
    return layout("资产总览", "/wealth/overview", "".join(body))


def daily_update_page(products: List[dict], platforms: List[dict],
                      product_types: List[str], as_of: str,
                      result: Optional[dict] = None,
                      pending: Optional[List[dict]] = None) -> str:
    """每日录入：日期 + 渠道 + 今日金额 + 今日收益。

    用户只做两件事：选渠道（已有的选，没有的当场新建）、抄平台上显示的
    两个数字。收益/万份收益/份额/持仓由系统推导，并与用户填的收益对账。
    """
    body = ['<h2 style="margin-top:0">每日录入</h2>']
    if result:
        if result.get("ok"):
            body.append(
                f'<div class="banner">已保存 {esc(result.get("n"))} 条'
                f'（{esc(result.get("as_of"))}）'
                + "".join(f'<div class="note">· {esc(w)}</div>'
                          for w in (result.get("warnings") or []))
                + "</div>")
        else:
            body.append(f'<div class="banner bad">'
                        f'{esc(result.get("error"))}</div>')
    if pending:
        # 流水记了、金额还没更新的那段空档：不列出来的话，用户看到"上次金额"
        # 是旧的会以为数据没刷新（2026-09-21 实际反馈）。
        rows = "".join(
            f'<div class="note">· {esc(str(p["txn_date"]))} '
            f'{esc(p["name"])} {esc(p.get("label") or p["txn_type"])} '
            f'<b>{p["cash_flow"]:+,.2f}</b> 元</div>' for p in pending)
        body.append(
            f'<div class="banner warn">{len(pending)} 笔资金流还没有反映到'
            f'「金额」里（流水只记"发生了什么"，不改变"账户里有多少钱"）：'
            f'{rows}'
            f'<div class="note">请按平台 App 上显示的<b>实际金额</b>填写下面的'
            f'「今日金额」—— 系统不会替你推算余额。</div></div>')
    body.append('<div class="note">只需填两个数字：<b>今日金额</b>'
                '（账户里现在有多少钱）和 <b>今日收益</b>（平台 App 上显示的'
                '当日收益，选填）。收益、万份收益、份额、持仓由系统推导。<br>'
                '<b>从银行卡转入 / 转出到银行卡</b>、<b>产品之间互转</b>'
                '这类资金进出，请到 '
                '<a href="/wealth/transactions">交易流水</a> 记一笔'
                '（记了才会从该产品的收益里剔除，否则转出会被当成亏损）；'
                '记完流水记得回到本页填今日金额 —— 流水不改变余额。'
                '股票请用下面的股票表单独填。</div>')

    form = ['<form method="post" action="/wealth/daily-update">',
            '<div class="card" style="margin-top:12px">',
            '<h2>① 今日账户</h2>',
            f'<label style="max-width:240px">日期'
            f'<input type="date" name="as_of" value="{esc(as_of)}"></label>']
    funds = [p for p in products if p["product_type"] not in STOCK_TYPES]
    stocks = [p for p in products if p["product_type"] in STOCK_TYPES]
    if not products:
        form.append('<div class="note">还没有任何产品 —— 用下面的'
                    '「③ 新建产品」添加第一个。</div>')
    elif funds:
        form.append('<table><thead><tr>'
                    '<th class="l">渠道</th><th class="l">产品</th>'
                    '<th class="l">类型</th><th>上次金额</th>'
                    '<th>今日金额</th><th>今日收益(元)</th>'
                    '</tr></thead><tbody>')
        for p in funds:
            ptype = PRODUCT_TYPE_CN.get(p["product_type"],
                                        p["product_type"])
            form.append(
                f'<tr><td class="l">{esc(p["platform"])}</td>'
                f'<td class="l">{esc(p["name"])}</td>'
                f'<td class="l">{esc(ptype)}</td>'
                f'<td>{esc(p.get("last_value") or "—")}</td>'
                f'<td><input name="amount_{p["product_id"]}" '
                f'inputmode="decimal" placeholder="今日金额" '
                f'style="width:130px"></td>'
                f'<td><input name="income_{p["product_id"]}" '
                f'inputmode="decimal" placeholder="选填" '
                f'style="width:110px"></td></tr>')
        form.append('</tbody></table>')
    if stocks:
        form.append(
            '<h2 style="margin-top:18px">股票 / ETF 持仓</h2>'
            '<div class="note">股票不用填「金额」，填<b>今日现价</b>即可；'
            '股数、成本价、买入日期在首次建仓时录入，之后自动沿用。'
            '浮盈 = (现价 − 成本价) × 股数。</div>'
            '<table><thead><tr><th class="l">渠道</th>'
            '<th class="l">名称</th><th class="l">代码</th>'
            '<th>股数</th><th>成本价</th><th class="l">买入日期</th>'
            '<th>现价（今日）</th><th>市值</th><th>浮盈</th>'
            '</tr></thead><tbody>')
        for p in stocks:
            cost = p.get("cost_price")
            pl = p.get("unrealized")
            cost_txt = f"{float(cost):.3f}" if cost else "—"
            pl_txt = money(pl) if pl is not None else "—"
            form.append(
                f'<tr><td class="l">{esc(p["platform"])}</td>'
                f'<td class="l">{esc(p["name"])}</td>'
                f'<td class="l">{esc(p.get("ticker") or "—")}</td>'
                f'<td>{esc(p.get("shares") or 0)}</td>'
                f'<td>{cost_txt}</td>'
                f'<td class="l">{esc(p.get("buy_date") or "—")}</td>'
                f'<td><input name="stock_price_{p["product_id"]}" '
                f'inputmode="decimal" placeholder="今日现价" '
                f'style="width:110px"></td>'
                f'<td>{esc(p.get("last_value") or "—")}</td>'
                f'<td class="{signed_class(pl)}">{pl_txt}</td></tr>')
        form.append('</tbody></table>')
    form.append('<div style="margin-top:14px">'
                '<button type="submit">保存今日数据</button></div>'
                '</div>')

    opts = "".join(
        f'<option value="{esc(x["name"])}">{esc(x["name"])}'
        f'（{esc(PLATFORM_KIND_CN.get(x["kind"], x["kind"]))}）</option>'
        for x in platforms)
    type_opts = "".join(
        f'<option value="{t}">{esc(PRODUCT_TYPE_CN.get(t, t))}</option>'
        for t in product_types)
    form.append(
        '<div class="card" style="margin-top:16px">'
        '<h2>③ 新建产品（首次录入时用）</h2>'
        '<table><thead><tr><th class="l">渠道（已有）</th>'
        '<th class="l">或新建渠道</th><th class="l">产品名称</th>'
        '<th class="l">类型</th><th>金额</th><th>今日收益</th>'
        '</tr></thead><tbody><tr>'
        f'<td class="l"><select name="new_platform">{opts}</select></td>'
        '<td class="l"><input name="new_platform_name" '
        'placeholder="新渠道名"></td>'
        '<td class="l"><input name="new_product_name" '
        'placeholder="如：债券基金A"></td>'
        f'<td class="l"><select name="new_product_type">{type_opts}</select>'
        '</td>'
        '<td><input name="new_amount" inputmode="decimal" '
        'placeholder="基金填金额" style="width:110px"></td>'
        '<td><input name="new_income" inputmode="decimal" '
        'placeholder="选填" style="width:90px"></td>'
        '</tr></tbody></table>'
        '<div class="note">渠道：下拉里选已有的；若要新建，填右边的框'
        '（会自动创建该渠道）。</div>'
        '<h2 style="margin-top:16px">若类型选「股票 / ETF」'
        '（只填下面这行）</h2>'
        '<table><thead><tr><th class="l">股票代码</th>'
        '<th class="l">买入日期</th><th>买入成本价</th><th>股数</th>'
        '<th>现价</th></tr></thead><tbody><tr>'
        '<td class="l"><input name="new_ticker" '
        'placeholder="600519.SH"></td>'
        '<td class="l"><input type="date" name="new_buy_date"></td>'
        '<td><input name="new_cost_price" inputmode="decimal" '
        'placeholder="成本价" style="width:100px"></td>'
        '<td><input name="new_shares" inputmode="decimal" '
        'placeholder="股数" style="width:90px"></td>'
        '<td><input name="new_price" inputmode="decimal" '
        'placeholder="现价" style="width:90px"></td>'
        '</tr></tbody></table>'
        '<div class="note">股票不用填「金额」：市值 = 股数 × 现价，'
        '浮盈 = (现价 − 成本价) × 股数，由系统算。填了成本价，'
        '建仓金额会自动记为本金投入（不会把本金算成收益）。</div>'
        '<div style="margin-top:14px">'
        '<button type="submit">保存今日数据</button></div>'
        '</div></form>')
    body.append("".join(form))
    return layout("每日录入", "/wealth/daily-update", "".join(body))


def positions_page(rows: List[dict]) -> str:
    body = ['<h2 style="margin-top:0">持仓明细</h2>',
            '<div class="card">']
    body.append(table(
        ["名称", "类型", "数据日期", "份额", "净值", "市值", "成本", "浮动盈亏"],
        [[esc(r["name"]), esc(r["product_type"]), esc(r["as_of"]),
          money(r["units"]), money(r["nav"], 4), money(r["market_value"]),
          money(r["avg_cost"], 4), money(r["unrealized_pnl"])]
         for r in rows], left_cols=[0, 1, 2]))
    body.append("</div>")
    return layout("持仓明细", "/wealth/positions", "".join(body))


TXN_TYPE_CN = {
    "deposit": "转入（外部资金流入）",
    "withdrawal": "转出（外部资金流出）",
    "transfer_in": "内部转入",
    "transfer_out": "内部转出",
    "dividend": "分红",
    "fee": "费用",
    "buy": "买入（股票/ETF 加仓）",
    "sell": "卖出（股票/ETF 减仓）",
}


def transactions_page(rows: List[dict], products: List[dict],
                      as_of: str, result: Optional[dict] = None) -> str:
    body = ['<h2 style="margin-top:0">交易流水</h2>']
    if result:
        if result.get("ok"):
            body.append(f'<div class="banner">{esc(result.get("msg"))}'
                        + "".join(f'<div class="note">· {esc(w)}</div>'
                                  for w in (result.get("warnings") or []))
                        + "</div>")
        else:
            body.append(f'<div class="banner bad">'
                        f'{esc(result.get("error"))}</div>')

    # 记账表单：转入/转出是「外部资金流」，绝不计入收益
    prods = "".join(
        f'<option value="{p["product_id"]}">'
        f'{esc(p["platform"])} · {esc(p["name"])}</option>' for p in products)
    types = "".join(f'<option value="{k}">{esc(v)}</option>'
                    for k, v in TXN_TYPE_CN.items())
    body.append(
        '<div class="card" style="margin-bottom:16px">'
        '<h2>记一笔</h2>'
        '<div class="note"><b>转入 / 转出</b>指的是「从银行卡转到平台」或'
        '「转出到银行卡」这类<b>外部资金进出</b>，系统会自动把它从收益里'
        '剔除（否则会被当成赚了钱）。<b>分红、费用</b>按实际填。'
        '<b>买入 / 卖出</b>是账户内部的钱变股票，不是外部资金流。</div>'
        '<form method="post" action="/wealth/transaction">'
        '<table><thead><tr><th class="l">日期</th>'
        '<th class="l">渠道 · 产品</th><th class="l">类型</th>'
        '<th>金额(元)</th><th>股数</th><th>价格</th>'
        '<th class="l">备注</th><th></th></tr></thead><tbody><tr>'
        f'<td class="l"><input type="date" name="txn_date" '
        f'value="{esc(as_of)}"></td>'
        f'<td class="l"><select name="product_id">{prods}</select></td>'
        f'<td class="l"><select name="txn_type">{types}</select></td>'
        '<td><input name="amount" inputmode="decimal" placeholder="金额" '
        'style="width:110px"></td>'
        '<td><input name="units" inputmode="decimal" placeholder="买卖才填" '
        'style="width:100px"></td>'
        '<td><input name="price" inputmode="decimal" placeholder="买卖才填" '
        'style="width:100px"></td>'
        '<td class="l"><input name="note" placeholder="备注（选填）" '
        'style="width:150px"></td>'
        '<td><button type="submit">记账</button></td>'
        '</tr></tbody></table></form>'
        '<div class="note">金额填正数即可：类型选「转出」时系统自动按负数'
        '记账。</div></div>')

    body.append('<div class="card"><h2>全部流水</h2>')
    body.append(table(
        ["日期", "产品", "类型", "份额", "价格", "金额", "费用", "资金流"],
        [[esc(r["txn_date"]), esc(r["product_name"]),
          esc(TXN_TYPE_CN.get(r["txn_type"], r["txn_type"])),
          money(r["units"]), money(r["price"], 4), money(r["amount"]),
          money(r["fee"]),
          f'<span class="{signed_class(r["cash_flow"])}">'
          f'{money(r["cash_flow"])}</span>' if r["cash_flow"] else "—"]
         for r in rows],
        left_cols=[0, 1, 2]))
    body.append('<div class="note">「资金流」列 = 外部资金进出（转入为正、'
                '转出为负）；买卖/分红/费用是内部变动，此列为 —。'
                '收益计算永远扣掉这一列。</div></div>')
    return layout("交易流水", "/wealth/transactions", "".join(body))


def performance_page(vm: dict, income: List[dict],
                     decomposition: Optional[dict] = None) -> str:
    body = ['<h2 style="margin-top:0">收益表现</h2>']
    if not vm.get("available"):
        body.append(not_available(vm))
        return layout("收益表现", "/wealth/performance", "".join(body))
    body.append('<div class="grid cols-4">'
                + kpi("当日收益率", pct(vm.get("daily_return")))
                + kpi("本月盈亏", money(vm.get("month_pnl")),
                      "", signed_class(vm.get("month_pnl")))
                + kpi("今年盈亏", money(vm.get("year_pnl")),
                      "", signed_class(vm.get("year_pnl")))
                + kpi("时间加权 / 资金加权收益率",
                      f'{pct(vm.get("twr"))} / {pct(vm.get("mwr_xirr"))}')
                + "</div>")
    if decomposition:
        body.append('<div class="card" style="margin-top:16px">'
                    '<h2>资产变动拆解</h2>')
        rows = [[esc(k), money(v)] for k, v in
                [("External Contributions", decomposition["external_contributions"]),
                 ("Investment P&L", decomposition["investment_pnl"]),
                 ("Dividends", decomposition["dividends"]),
                 ("Fees", -decomposition["fees"]),
                 ("Withdrawals", -decomposition["withdrawals"]),
                 ("Net Change", decomposition["net_change"])]]
        body.append(table([f'{esc(decomposition["start"])} → '
                           f'{esc(decomposition["end"])}', "amount"], rows))
        body.append(f'<div class="note">reconciliation error '
                    f'{money(decomposition["reconciliation_error"], 6)} '
                    f'(must be 0)</div></div>')
    body.append('<div class="card" style="margin-top:16px">'
                '<h2>万份收益 (money-market income)</h2>')
    body.append(table(
        ["日期", "产品", "当日收益", "万份收益", "年化", "口径"],
        [[esc(r["income_date"]), esc(r["product_name"]),
          money(r["daily_income"]), money(r["income_per_10000"], 4),
          pct(r["annualized_yield"]), esc(r["calculation_method"])]
         for r in income], left_cols=[0, 1]))
    body.append("</div>")
    return layout("收益表现", "/wealth/performance", "".join(body))


def accounts_page(rows: List[dict]) -> str:
    body = ['<h2 style="margin-top:0">账户总览</h2>', '<div class="card">',
            table(["平台", "类型", "账户", "产品数", "市值"],
                  [[esc(r["platform"]), esc(r["kind"]), esc(r["account"]),
                    str(r["n_products"]), money(r["value"])] for r in rows],
                  left_cols=[0, 1, 2]), "</div>"]
    return layout("账户总览", "/wealth/accounts", "".join(body))


def signals_page(vm: dict) -> str:
    body = ['<h2 style="margin-top:0">模型原始信号</h2>']
    if not vm.get("available"):
        body.append(not_available(vm))
    else:
        body.append(f'<div class="note">数据日期 {esc(vm.get("as_of"))} · '
                    f'model {esc(vm.get("model_version"))} · '
                    f'{vm.get("n_symbols")} 只 · 原始排名未经过交易约束，'
                    f'请前往交易计划核对账户、市场和新闻风险</div>')
        body.append('<div class="card" style="margin-top:12px">')
        body.append(table(
            ["排名", "代码", "名称", "信号分"],
            [[str(r["raw_rank"]), esc(r["symbol"]), esc(r.get("name")),
              f'{r["prediction"]:+.4f}'] for r in vm["rows"]],
            left_cols=[0, 1, 2]))
        body.append("</div>")
    return layout("今日信号", "/quant/signals", "".join(body))


def forecasts_page(vm: dict) -> str:
    body = ['<h2 style="margin-top:0">价格预测</h2>']
    if not vm.get("available"):
        body.append(not_available(vm))
        return layout("价格预测", "/quant/forecasts", "".join(body))
    model = vm.get("model", {})
    body.append(f'<div class="note">{esc(model.get("method", ""))} · '
                f'{esc(model.get("base_model", ""))} · horizons '
                f'{esc(model.get("horizons"))} · 数据日期 '
                f'{esc(vm.get("as_of"))}</div>')
    rows = vm["rows"]
    by_symbol: Dict[str, dict] = {}
    for r in rows:
        by_symbol.setdefault(r["symbol"], {"name": r.get("name")})[
            f'h{r["horizon"]}'] = r
    table_rows = []
    for sym, d in by_symbol.items():
        cells = [esc(sym), esc(d.get("name"))]
        for h in (1, 5, 20):
            r = d.get(f"h{h}")
            cells.append(f'{pct(r["expected_return"])} / '
                         f'{pct(r["p_up"], 0)}' if r else "—")
        table_rows.append(cells)
    body.append('<div class="card" style="margin-top:12px">')
    body.append(table(["代码", "名称", "1日 预期/上涨概率", "5日 预期/上涨概率", "20日 预期/上涨概率"], table_rows, left_cols=[0, 1]))
    body.append('<div class="note">estimates from the conditional '
                'distribution of realized returns — not promises</div>'
                "</div>")
    return layout("价格预测", "/quant/forecasts", "".join(body))


def symbol_page(vm: dict) -> str:
    body = [f'<h2 style="margin-top:0">{esc(vm.get("symbol"))} '
            f'{esc(vm.get("name") or "")}</h2>']
    if not vm.get("available"):
        body.append(f'<div class="banner warn">no forecast for '
                    f'{esc(vm.get("symbol"))} yet</div>')
        return layout("个股详情", "/quant/signals", "".join(body))
    hist = vm.get("history", [])
    if hist:
        body.append('<div class="card"><h2>历史价格</h2>'
                    + svg.line_chart([{"name": "close", "points": hist}],
                                     title="历史收盘价（元）—— 仅历史数据")
                    + "</div>")
    rows = [[str(h["horizon"]) + "D", pct(h["expected_return"]),
             pct(h["q05"]) + " … " + pct(h["q95"]),
             pct(h["p_up"], 0), esc(h["trend"]), str(h["n_obs"])]
            for h in sorted(vm["horizons"], key=lambda x: x["horizon"])]
    body.append('<div class="card" style="margin-top:16px">'
                '<h2>分周期预测</h2>'
                + table(["周期", "预期收益", "5–95%区间", "上涨概率", "趋势", "样本数"], rows) + "</div>")
    return layout("个股详情", "/quant/signals", "".join(body))


def trade_plan_page(vm: dict, message="") -> str:
    from html import escape
    title = "交易计划"
    day = escape(str(vm.get("signal_date") or ""))
    account = vm.get("profile") or {}
    held = "\n".join(" ".join(str(r[k]) for k in
                     ("symbol", "shares", "cost", "bought", "sellable"))
                     for r in account.get("positions", []))
    veto = "\n".join(f"{s} {why}" for s, why in account.get("veto", {}).items())
    body = [f'<h2>交易计划 <span class="muted">· 收盘信号 {day or "缺失"}</span></h2>']
    if message:
        body.append(f'<div class="banner warn">{esc(message)}</div>')
    if not vm.get("available"):
        body.append(not_available(vm))
        body.append('<p>收盘后运行 <code>.\\pq.ps1 scripts/quant/refresh_all.py</code>。'
                    '信号更新后，在下方核对账户。过期计划不显示买卖清单。</p>')
    else:
        body.append('<div class="grid cols-4">'
                    + kpi("复核日", esc(vm["execution_day"]), "买入窗口 09:30–09:35")
                    + kpi("市场状态", esc(vm["regime"]), "目标仓位上限 " + pct(vm["exposure_cap"]))
                    + kpi("可用现金", money(vm["cash"]), "不预支卖出款")
                    + kpi("买入金额上限", money(vm["total_buy_value"]),
                          "另预留费用 " + money(vm["estimated_fees"])) + "</div>")
        body.append(f'<p class="note">{esc(vm["signal_version"])} · 生成于 {esc(vm["generated_at"])}'
                    f' · 站上 20 日均线的主板股票占比，沪 {pct(vm["breadth"].get("SH"))}'
                    f' / 深 {pct(vm["breadth"].get("SZ"))} · 市场减仓受换手额度限制</p>')
        for reason in vm["blockers"] + list(vm["source_issues"].values()):
            body.append(f'<div class="banner warn">{esc(reason)}</div>')
        if vm["regime"] == "双弱" and vm["exposure_cap"] == 0:
            body.append('<div class="banner warn">沪深主板同时偏弱，本期不新开仓。'
                        '已有持仓按换手额度分批减仓，触发退出时优先复核。</div>')
        holdings = [r for r in vm["rows"] if r["action"] != "WATCH"]
        watch = [r for r in vm["rows"] if r["action"] == "WATCH"]
        body.append('<div class="card" style="overflow:auto"><h2>先核对持仓</h2>'
                    + table(["代码", "持有", "可卖", "含费成本", "复核日持有天数", "止盈", "止损", "拟卖股数", "原因"],
                            [[esc(r["symbol"]), str(r["held"]), str(r["sellable"]), money(r["cost"]),
                              str(r["age"]), money(r["target_price"]), money(r["stop_loss"]),
                              str(r["shares"]), esc(" / ".join(r["reasons"]))] for r in holdings])
                    + '<p class="note">按预计净收益触发。止损和止盈可突破普通换手上限。'
                    + (f'第 {vm["policy"]["max_sessions"]} 个后续交易日到期。'
                       if vm["policy"]["max_sessions"] else '不设固定到期日。')
                    + '跌停、停牌及当日新买股可能无法卖出。待卖提示会保留，'
                      '请先核对实际成交、未成交委托及剩余可卖股数。</p></div>')
        body.append('<div class="card" style="margin:14px 0;overflow:auto"><h2>再看开盘候选</h2>'
                    + table(["代码", "名称", "信号排名", "收盘价", "开盘及现价区间", "股数上限", "占用金额上限", "费用"],
                            [[esc(r["symbol"]), esc(r["name"]), str(r["raw_rank"]), money(r["current_price"]),
                              f'{money(r["entry_low"])} – {money(r["entry_high"])}', str(r["shares"]),
                              money(r["buy_value"]), money(r["fee"])] for r in watch])
                    + '<p class="note">开盘越界全天放弃，不等回落补买。实际成交后用含费成本重算退出价。'
                      '未成交不计入持仓。仅供人工复核。</p></div>')
        body.append('<details class="card"><summary>公告与媒体风险 · 跳过记录</summary>')
        for sym, hits in vm["hits"].items():
            for hit in hits:
                body.append(f'<p>{esc(sym)} · {esc(hit["source"])} · {esc(hit["published"])}'
                            f' · {esc(hit["title"])}<br><small>{esc(hit["url"])}</small></p>')
        body.append(table(["代码", "名称", "原排名", "跳过原因"],
                          [[esc(r["symbol"]), esc(r["name"]), str(r["raw_rank"]), esc(r["reason"])]
                           for r in vm["excluded"]], left_cols=[0, 1, 3]) + "</details>")
        if vm["rows"]:
            options = "".join(f'<option>{escape(r["symbol"])}</option>' for r in vm["rows"])
            body.append(f"""<details class="card" style="margin:14px 0" open>
                <summary>复核当日报价 · 先核对券商行情</summary>
                <form class="stack" method="post" action="/quant/trade-plan/check">
                <label>证券<select name="symbol">{options}</select></label>
                <label>券商当日名称<input name="name" required></label>
                <label>行情时间（上海时间，90 秒内）<input name="stamp" type="datetime-local" step="1" required></label>
                <div class="grid cols-4">""")
            for k, label in [("prev_close", "前收参考价"), ("opening", "开盘价"), ("price", "当前可成交报价"),
                             ("lower", "跌停价"), ("upper", "涨停价"), ("volume", "累计成交量")]:
                body.append(f'<label>{label}<input type="number" step="any" name="{k}" required></label>')
            body.append("""</div><div><input type="checkbox" name="trading"> 当前正常交易</div>
                <div><input type="checkbox" name="confirmed"> 已核对最新公告、股名、持仓、现金及未成交委托</div>
                <label>复核或跳过理由<input name="note"></label>
                <button>检查并记入本地日志</button></form></details>""")
    opened = "" if vm.get("available") and not vm["blockers"] else "open"
    balance = escape(str(account.get("cash", "")))
    body.append(f"""<details class="card" style="margin:14px 0" {opened}>
        <summary>收盘后核对账户 · 上次确认 {esc(account.get("as_of") or "无")}</summary>
        <p class="note">只填本策略的沪深主板持仓和可用现金，空仓留空。独立保存，不修改财富流水。</p>
        <form class="stack" method="post" action="/quant/trade-plan/account">
        <input type="hidden" name="day" value="{day}">
        <label>可用现金（元）<input name="cash" type="number" min="0" step="0.01" value="{balance}" required></label>
        <label>每行依次填代码、股数、含费成本、最近买入日、次日可卖股数
        <textarea name="holdings" rows="4" placeholder="600000.SH 200 10.05 2026-09-30 200">{esc(held)}</textarea></label>
        <label>人工排除 · 每行填代码和理由
        <textarea name="excludes" rows="2" placeholder="600000.SH 公告待查">{esc(veto)}</textarea></label>
        <div><input type="checkbox" name="refresh_media" checked> 联网重查持仓和候选新闻，向东方财富查询股票代码。
        取消勾选时仅使用本期缓存，未覆盖的标的禁止新买。</div>
        <button>确认 {day} 账户并重新计算</button></form></details>""")
    if vm.get("replays"):
        runs = vm["replays"]
        body.append('<div class="card" style="overflow:auto"><h2>历史回放 · 与账户计划分开记录</h2>'
                    + table(["市场规则", "版本", "信号起点", "末次执行", "天数", "初始资金", "买入", "越界", "费用", "模拟净收益"],
                            [[esc(r["label"]), esc(r["model"]), esc(r["start"]), esc(r["end"]),
                              str(r["n"]), money(r["capital"]), str(r["buys"]), str(r["skips"]),
                              money(r["fees"]), pct(r["net"])] for r in runs])
                    + f'<p class="note">{esc(runs[0]["limitations"])} 短期结果不做年化，不能证明策略有效。</p></div>')
    return layout(title, "/quant/trade-plan", "".join(body))


def research_page(vm: dict) -> str:
    body = ['<h2 style="margin-top:0">研究状态</h2>',
            '<div class="banner">status: <b>RESEARCH CANDIDATE</b> — '
            'not a live strategy. Selection used research 2018-2021 + '
            'validation 2022-2023 only; the frozen test was evaluated '
            'once and never used for selection.</div>']
    m = vm.get("test_metrics", {})
    body.append('<div class="grid cols-4">'
                + kpi("冻结检验 Sharpe", f'{m.get("sharpe", float("nan")):.3f}'
                      if m else "—", "2024-2025")
                + kpi("冻结检验 年化", pct(m.get("annualized_return"))
                      if m else "—")
                + kpi("冻结检验 最大回撤", pct(m.get("max_drawdown"))
                      if m else "—")
                + kpi("候选门槛",
                      f'{sum(1 for v in vm.get("gates", {}).values() if v)}'
                      f'/{len(vm.get("gates", {}))}'
                      if vm.get("gates") else "—",
                      "gates are recorded, never rewritten")
                + "</div>")
    if vm.get("gates"):
        rows = [[esc(k), '<span class="badge ok">PASS</span>' if v else
                 '<span class="badge bad">FAIL</span>']
                for k, v in vm["gates"].items()]
        body.append('<div class="card" style="margin-top:16px">'
                    '<h2>候选门槛</h2>'
                    + table(["门槛", "结果"], rows) + "</div>")
    body.append('<div class="card" style="margin-top:16px">'
                '<h2>冻结流程</h2>'
                '<div class="note">signal: strategy_v2 / S3 '
                '(Alpha158 + factor_pack_v1 + news) · allocation: '
                'equal weight · top_k 20 · cash 5% · monthly · '
                'max weight 10% · industry cap 20% · '
                'strategy_v1 and all frozen packs are unmodified.</div>'
                "</div>")
    return layout("研究状态", "/quant/research", "".join(body))


def paper_live_page(vm: dict) -> str:
    body = ['<h2 style="margin-top:0">模拟盘</h2>',
            '<div class="note">research simulation only — no broker '
            'connection, no orders</div>']
    if not vm.get("available"):
        body.append(not_available(vm))
    else:
        body.append('<div class="card" style="margin-top:12px">')
        rows = [[esc(r.get("symbol")), esc(r.get("action")),
                 money(r.get("shares")), money(r.get("target_weight"), 4),
                 money(r.get("price")), esc(r.get("industry"))]
                for r in vm["rows"]]
        body.append(table(["代码", "操作", "股数", "目标权重", "价格", "行业"], rows, left_cols=[0, 1, 5]))
        body.append(f'<div class="note">{esc(vm.get("path"))}</div></div>')
    return layout("模拟盘", "/quant/paper-live", "".join(body))


def data_page(vm: dict) -> str:
    body = ['<h2 style="margin-top:0">数据状态</h2>']
    if not vm.get("available"):
        body.append(not_available(vm))
    else:
        if vm["stale"]:
            body.append('<div class="banner warn">⚠ DATA STALE — '
                        + esc(", ".join(r["domain"] for r in vm["stale"]))
                        + '</div>')
        rows = []
        for r in vm["rows"]:
            badge = {"OK": '<span class="badge ok">✓ OK</span>',
                     "STALE": '<span class="badge warn">⚠ DATA STALE</span>',
                     "MISSING": '<span class="badge bad">✗ missing</span>',
                     "UNKNOWN": '<span class="badge">— not computed</span>'} \
                .get(r["status"], esc(r["status"]))
            rows.append([esc(r["domain"]), esc(r["latest"] or "—"),
                         esc(r["expected"] or "—"), badge,
                         esc(r.get("detail") or "")])
        body.append('<div class="card">'
                    + table(["数据域", "最新", "应有", "状态", "说明"], rows, left_cols=[0, 1, 2, 4])
                    + "</div>")
        job_rows = [[esc(j.get("job_name")), esc(j.get("status")),
                     esc(j.get("finished_at")),
                     f'{j.get("duration_s"):.1f}s'
                     if j.get("duration_s") is not None else "—",
                     esc((j.get("error") or j.get("detail") or "")[:160])]
                    for j in vm.get("jobs", [])]
        body.append('<div class="card" style="margin-top:16px">'
                    '<h2>最近任务运行</h2>'
                    + table(["任务", "状态", "完成时间", "耗时", "说明"],
                            job_rows, left_cols=[0, 1, 2, 4]) + "</div>")
        body.append('<div class="note">Refresh with '
                    '<code>python scripts/quant/refresh_all.py</code>. '
                    'Offline runs are recorded SKIPPED, never as success.'
                    "</div>")
    return layout("数据状态", "/data/status", "".join(body))


def settings_page(vm: dict) -> str:
    body = ['<h2 style="margin-top:0">设置</h2>']
    cost = vm.get("cost_model", {})
    body.append('<div class="card"><h2>交易成本模型（全局共用）</h2>'
                + table(["项目", "取值"],
                        [[esc(k), money(v, 6)] for k, v in cost.items()])
                + '<div class="note">one model for backtests, trade plans '
                  'and wealth accounting — rate changes live in '
                  'config/strategy_v1.yaml</div></div>')
    p = vm.get("portfolio", {})
    body.append('<div class="card" style="margin-top:16px">'
                '<h2>组合配置 / strategy_v2</h2>'
                + table(["项目", "取值"],
                        [[esc(k), esc(v)] for k, v in
                         list(p.get("constraints", {}).items())])
                + f'<div class="note">allocation method: '
                  f'{esc(vm.get("strategy_v2", {}).get("allocation_method"))}'
                  f' · top_k {esc(vm.get("strategy_v2", {}).get("top_k"))}'
                  f'</div></div>')
    body.append('<div class="card" style="margin-top:16px">'
                '<h2>平台</h2>'
                + table(["平台", "类型", "状态"],
                        [[esc(r["name"]), esc(r["kind"]), esc(r["status"])]
                         for r in vm.get("platforms", [])], left_cols=[0, 1, 2])
                + "</div>")
    body.append('<div class="card" style="margin-top:16px">'
                '<h2>备份</h2><form method="post" action="/settings/backup">'
                '<button type="submit">Back up wealth database</button>'
                '</form><div class="note">writes backup/wealth_*.db and '
                'never uploads anything</div></div>')
    return layout("设置", "/settings", "".join(body))
