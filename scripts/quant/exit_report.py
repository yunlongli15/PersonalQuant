"""Render the local research ledger into the project's Markdown report format."""
import json
from pathlib import Path
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.quant.exit_scores import DEST

BASE = "p3_s4"
NAMES = {
    BASE: "止盈 3% / 止损 4%", "p5_s4": "止盈 5% / 止损 4%", "p8_s4": "止盈 8% / 止损 4%",
    "p12_s6": "止盈 12% / 止损 6%", "p3_trail3": "止盈 3% / 跟踪 3%",
    "trail3": "跟踪 3%", "trail5": "跟踪 5%", "trail8": "跟踪 8%",
    "split3_6": "分批 3% / 6%", "split3_9": "分批 3% / 9%",
    "split3_6_trail3": "分批 3% / 6% + 跟踪 3%", "stop4": "只设 4% 止损",
    "hold": "无价格退出", "constant_cap": "基准，取消市场过滤",
    "open_only": "基准，只在开盘执行卖出", "slippage": "基准，三倍滑点",
}
PERIODS = {"": "每日", "weekly/": "每周末", "monthly/": "每月末"}
KEYS = [BASE, "p8_s4", "p12_s6", "trail5", "split3_6"]


def table(headers, rows):
    return "\n".join("| " + " | ".join(str(x) for x in row) + " |"
                     for row in [headers, ["---"] + ["---:"] * (len(headers)-1), *rows])


def render(report, paired, records):
    if any(report[k] != paired[k] for k in ("capital", "model_sha256", "policy", "costs")):
        raise ValueError("两份实验的资金、模型或配置不同，请重算")
    accounts = report["accounts"]
    groups = paired["groups"]
    def metrics(key, year="all"):
        return accounts[key]["metrics"][year]
    def account_row(key, title):
        aggregate = metrics(key)
        return [title, *(f"{metrics(key, y)['net']:+.2%}" for y in ("2024", "2025", "2026", "all")),
                f"{aggregate['max_drawdown']:.2%}", f"{aggregate['fees']:,.2f}",
                f"{aggregate['exposure']:.2%}", aggregate["buys"], aggregate["sells"]]
    heads = ["规则", "2024", "2025", "2026 至 11 月", "累计", "最大回撤", "成本（元）",
             "平均仓位", "买入笔数", "卖出笔数"]
    base = metrics(BASE)
    selected = paired["selected_by_history_mean"]
    cap = report["capital"]
    costs = report["costs"]
    policy = report["policy"]
    fraction = min(policy["turnover"] / policy["top_k"], policy["max_weight"])
    gross = base["end"] - cap + base["fees"]
    last = accounts["monthly/" + selected]
    signaldays = len({e["day"] for e in last["events"] if e["side"] == "buy"})
    sections = [
        "# A 股退出策略研究 · 账户与逐笔对照",
        f"模型 `{paired['model']}` · 模拟本金 {cap:,.0f} 元 · 账户从 2024-01-02 至 {report['through']}，"
        f"共 {report['sessions']} 个交易日。所有收益均扣除模拟成本。2026 年为后续历史检验，"
        "换仓频率与日期敏感性是在观察结果后追加的探索，尚未接受新的前瞻验证。",
        "## 1　账户资金去了哪里",
        f"每日换仓、止盈 3% 和止损 4% 时，期末权益 {base['end']:,.2f} 元。"
        f"同一批成交的价格盈亏为 {gross:+,.2f} 元，交易成本为 {base['fees']:,.2f} 元，"
        f"净盈亏为 {base['end']-cap:+,.2f} 元。把费用加回只用于解释盈亏，未重新模拟免佣后的下单数量。",
        f"共 {base['sells']} 笔卖出，其中 {base['next_day_sells']} 笔在买入后第一个交易日发生。"
        f"按执行原因计，组合调仓 {base['reasons'].get('rebalance',0)} 笔，止盈 {base['reasons'].get('take',0)} 笔，"
        f"止损 {base['reasons'].get('stop',0)} 笔。调仓同时包含排名变化和市场仓位调整。",
        table(heads, [account_row(prefix + BASE, label) for prefix, label in PERIODS.items()]),
        "每日、每周末、每月末指重新选股和按排名调仓的频率。价格退出、单股仓位和市场减仓每天检查。"
        "账户没有固定到期日，未卖出的持仓按收盘价计入权益。平均仓位按各日收盘持仓市值占净值的比例取平均。"
        "闲置现金收益按零计算。年度收益使用连续账户各年期初净值，累计为整个区间收益，未经年化。",
        "## 2　改变每月选股日期",
        "月末指每月最后一个交易日，其他列为从月初起算的交易日序号。各组使用相同的完整信号月份，"
        "遇到当月交易日不足时取月末。表中为全期账户累计净收益。",
        table(["规则", "第 1 日", "第 5 日", "第 10 日", "第 15 日", "月末"],
              [[NAMES[k], *(f"{metrics(f'{t}/{k}')['net']:+.2%}" for t in
                           ("day1", "day5", "day10", "day15", "monthly"))] for k in KEYS]),
        f"按 2024–2025 年小额逐笔平均收益选出的固定组合为 {NAMES.get(selected, selected)}。"
        f"其月末账户仅在 {signaldays} 个不同日期买入，平均仓位 {metrics('monthly/' + selected)['exposure']:.2%}。"
        "买入日期集中、仓位不同和多组参数筛选都会影响结论。不要按表中最大值直接调整实盘。",
        "## 3　不同市场环境下的同笔比较",
        "信号收盘时，沪、深两个市场分别计算主板股票站上 20 日均线的比例。"
        "达到 50% 算强。下表对同一批能按开盘约束买入的样本逐笔等权统计，刻意保留双弱样本。"
        "实际带市场过滤的账户在双弱时暂停开仓。分化样本尤其少。",
    ]
    for year, title in (("history", "2024–2025 年"), ("2026", "2026 年 1–10 月")):
        sections.append(f"### {title} · 单笔净收益均值")
        rows = []
        for regime in ("全部", "双强", "分化", "双弱"):
            g = groups.get(f"starter/{year}/{regime}")
            if g:
                rows.append([regime, g["n"], g["months"], *(f"{g['metrics'][k]['mean']:+.2%}" for k in KEYS)])
        sections.append(table(["市场", "笔数", "月份", *[NAMES[k] for k in KEYS]], rows))
    sections.extend(["## 4　固定止盈止损的 20 组参数",
                     "每格分别列出 2024–2025 年、2026 年的单笔净收益均值。全部使用相同入场条件和小额预算。"])
    grid = []
    for p in (2, 3, 5, 8, 12):
        row = [f"+{p}%"]
        for s in (2, 4, 6, 8):
            row.append(" / ".join(f"{groups['starter/'+y+'/全部']['metrics'][f'p{p}_s{s}']['mean']:+.2%}"
                                  for y in ("history", "2026")))
        grid.append(row)
    sections.append(table(["止盈 ↓ / 止损 →", "−2%", "−4%", "−6%", "−8%"], grid))
    sections.extend(["## 5　止损、分批与执行条件",
                     "跟踪规则先设净亏 4% 的底线，按买入以来最高的已完成收盘价回撤指定比例，只能向上收紧。"
                     "分批方案第一档卖出约一半，向下取整至 100 股，第二档卖出剩余数量。只有一手时在第一档全部卖出。"
                     "每次卖出单独扣费。各批按对应数量反推扣费后目标价。盘中若同时触及止盈止损且无法判断先后，采用止损优先。",
                     "下表的区间以信号月份为单位进行 4,000 次配对重抽样，估计相对 3% / 4% 的平均收益差，单位为百分点。"
                     "同月标的一起抽样。区间未作多重比较调整，也未消除跨月相关性。跨过零时，样本不足以确认提升。"])
    for y in ("history", "2026"):
        g = groups[f"starter/{y}/全部"]
        sections.append(f"### {'2024–2025' if y=='history' else '2026'} · {g['n']} 笔，其中 {g['splittable']} 笔至少两手")
        rows = []
        for k in list(NAMES)[:13]:
            m = g["metrics"][k]
            ci = " 至 ".join(f"{100*x:+.2f}" for x in m["ci"]) if m["ci"] else "样本不足"
            rows.append([NAMES[k], f"{m['mean']:+.2%}", f"{m['median']:+.2%}", f"{m['win']:.1%}",
                         f"{m['worst']:.2%}", f"{m['age']:.1f}", m["partial"], f"{m['fees']:.2f}", ci])
        sections.append(table(["规则", "均值", "中位数", "胜率", "最差单笔", "平均天数", "分两次卖出", "每笔成本（元）", "差值 95% 区间"], rows))
    sections.extend(["### 改变资金与执行假设",
                     "每格为单笔净收益均值。一手、大额及 40 日观察期的样本可能不同。为避免误判，"
                     "比较不同资金档时请同时查看笔数。40 日试验只纳入行情已完整覆盖的信号。"])
    cases = {"one_lot": "每笔一手", "starter": "首批等额预算", "large": "总资金等分",
             "slippage": "三倍滑点", "open_only": "仅开盘复核", "long": "40 日观察期"}
    rows = []
    for y in ("history", "2026"):
        for case, name in cases.items():
            g = groups.get(f"{case}/{y}/全部")
            if g:
                rows.append(["2024–25" if y == "history" else "2026", name, g["n"],
                             *(f"{g['metrics'][k]['mean']:+.2%}" for k in KEYS)])
    sections.append(table(["时期", "场景", "笔数", *[NAMES[k] for k in KEYS]], rows))
    matched = []
    for label, years in (("2024–25", ("2024", "2025")), ("2026", ("2026",))):
        modes = ("one_lot", "starter", "large", "open_only", "slippage")
        by_case = {c: {(r["signal"], r["symbol"]): r["outcomes"][BASE]["net"]
                       for r in records if r["case"] == c and r["signal"][:4] in years} for c in modes}
        shared = set.intersection(*(set(v) for v in by_case.values()))
        if shared:
            matched.append([label, len(shared), *[f"{mean(by_case[c][key] for key in sorted(shared)):+.2%}"
                                                  for c in modes]])
    sections.extend(["### 固定为同一批买入再看资金影响",
                     "只保留日期和股票均相同、五种场景均可买入的样本，统一使用 3% 止盈和 4% 止损。"
                     "最低佣金会随下单金额改变每股成本，也可能改变首次触价日期。",
                     table(["时期", "共同样本", "每笔一手", "首批等额预算", "总资金等分", "仅开盘复核", "三倍滑点"], matched)])
    sections.extend(["## 6　账户逐年明细", "全程对账覆盖现金、持股、T+1、整手和费用。"
                     "下表的无价格退出仍执行排名和仓位风控。开盘执行组保留买入当日收盘可观察的待卖信号。"])
    for prefix, title in PERIODS.items():
        sections.extend([f"### {title}选股", table(heads, [account_row(prefix + k, label) for k, label in NAMES.items()])])
    sections.extend(["### 月末候选的执行压力测试",
                     table(["规则", "盘中触价", "只在开盘卖出", "三倍滑点"], [[NAMES[k], *[
                         f"{metrics('monthly/' + key)['net']:+.2%}" for key in
                         (k, "open_only" if k == BASE else "open_" + k, "slippage" if k == BASE else "stress_" + k)]]
                         for k in KEYS]),
                     "## 7　复现与限制",
                     f"小额逐笔预算为模拟本金的 {fraction:.2%}，即 {cap*fraction:,.2f} 元，按开盘区间上沿预留三倍滑点费用。"
                     "只比较相同买入。研究观察期在买入后第 20 个交易日开盘结束，受阻顺延，另测 40 日。"
                     "独立单笔实验跳过买入日，账户实验会记住买入当日收盘时的触发，最早次日执行。"
                     "单笔收益没有组合换仓和现金占用，不能与账户净值直接相加。",
                     f"单边佣金 {costs['commission_rate']:.3%}、最低 {costs['min_commission']:.2f} 元，"
                     f"双向过户费各 {costs['transfer_fee']:.3%}，卖出印花税 {costs['stamp_duty']:.3%}，"
                     f"单边滑点 {costs['slippage']:.3%}。交易成本采用项目假设。",
                     "行情按日线近似。开盘越界放弃，跌停卖出受阻时保留退出意向。普通主板以 10% 推算涨跌停，"
                     "未恢复逐日 ST、历史新闻、委托排队、盘口容量、部分成交与精确公司行为，复权因子近似处理分红送转。"
                     "行情供应商可能更新历史数据，日内触价只代表模拟机会。需用之后积累的逐日记录另做验证。",
                     "输入与结果可在同目录核查。[账户和成交](accounts.json) · [参数统计](combined/summary.json) · "
                     "[配对交易](combined/trades.json) · [复现说明](../../../../README.md)"])
    return "\n\n".join(sections) + "\n"


if __name__ == "__main__":
    def read(name):
        return json.loads((DEST / name).read_text("utf-8"))
    path = DEST / "研究结果.md"
    path.write_text(render(read("accounts.json"), read("combined/summary.json"),
                           read("combined/trades.json")), encoding="utf-8")
    print(path)
