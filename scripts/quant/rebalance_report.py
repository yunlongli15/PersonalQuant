"""Render account evidence without modifying live settings or any forward observation."""
from pathlib import Path
from statistics import median
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.quant.exit_report import table
from scripts.quant.rebalance_inputs import ROOT, END
from scripts.quant.rebalance_controls import PICKS
from trade_plan.desk import read
from trade_plan.rebalance_research import PHASES, THREE

NAMES = {
    "daily/base": "每日 8 只 · 3/4 · 30%",
    "daily/wait3": "每日 8 只 · 3/4 · 连续落榜 3 天",
    "daily/no_rank": "每日 8 只 · 3/4 · 取消排名卖出",
    "daily/four50": "每日 4 只 · 3/4 · 50%",
    "daily/p8_four50": "每日 4 只 · 8/4 · 50%",
    "daily/p12_four": "每日 4 只 · 12/6 · 30%",
    "daily/p8_wait3": "每日 8 只 · 8/4 · 连续落榜 3 天",
    "W-FRI/p12": "周末 8 只 · 12/6 · 30%",
    "M/base": "月末 8 只 · 3/4 · 30%",
    "M/p12": "月末 8 只 · 12/6 · 30%",
    "M/p12_four": "月末 4 只 · 12/6 · 30%",
    "three": "补测每日 3 只 · 3/4 · 45%",
}


def pct(x):
    return f"{x:+.2%}"


def render(screen, verify, controls, three):
    for d in (verify, controls, three):
        if d["capital"] != screen["capital"] or d["model_sha256"] != screen["model_sha256"]:
            raise ValueError("请使用相同模型和本金重新回放")
    if (screen["capital"] != 66000 or three["profile"] != vars(THREE)
            or screen["chosen"] != verify["choices"] or controls["draws"] != three["draws"]):
        raise ValueError("报告仅适用于本次固定的 6.6 万元实验与筛选结果")
    v, c, t = [d["results"] for d in (verify, controls, three)]
    for key, data in v.items():
        if key.endswith("/normal"):
            original = screen["results"][key[:-7]]["metrics"]["all"]
            if abs(original["end"] - data["december"]["start"]) > 1e-5:
                raise ValueError("延长样本改变了原有账户轨迹")
    primary = t["normal"]
    if primary["metrics"] != c["grid3/3/45/normal"]["metrics"]:
        raise ValueError("独立复算不一致")
    a = primary["metrics"]["all"]
    h = primary["history"]
    equity = np.array([a["start"]] + [day["equity"] for day in h])
    ret = equity[1:] / equity[:-1]
    ex5 = np.prod(np.sort(ret)[:-5])-1
    worst = np.min(equity[60:]/equity[:-60])-1
    regular = {key: v[key+"/normal"] for key in NAMES if key != "three"}
    regular["three"] = primary
    rows = []
    for key, item in regular.items():
        m = item["metrics"]
        all_ = m["all"]
        rows.append([NAMES[key], *[pct(m[y]["net"]) for y in ("2024", "2025", "2026", "all")],
                     pct(all_["max_drawdown"]), f'{all_["fees"]:,.0f}', f'{all_["exposure"]:.2%}',
                     all_["entry_dates"], all_["buys"], pct(item["december"]["net"]),
                     item["december"]["trades"]])
    stress = []
    for key in ("daily/base", "daily/four50", "daily/p8_four50", "W-FRI/p12",
                "M/base", "M/p12", "M/p12_four", "three"):
        if key == "three":
            data = [t[f"capital/{size}/{mult}"] for size in (30000, 50000, 66000) for mult in (1, 3)]
            data.append(t["open"])
            drops = [t[f"omit/{j}/1"] for j in range(5)]
        else:
            data = [v[key+"/"+k] for k in ("small", "small_cost", "medium", "medium_cost", "normal", "cost", "open")]
            drops = [v[key+f"/omit{j}"] for j in range(5)]
        stress.append([NAMES[key], *(pct(d["metrics"]["all"]["net"]) for d in data),
                       pct(min(d["metrics"]["all"]["net"] for d in drops))])
    ranking = []
    for key in (*PICKS, "three"):
        draw = [t[f"shuffle/{j}"] if key == "three" else c[f"{key}/{j}"] for j in range(three["draws"])]
        line = [NAMES[key]]
        for y in ("all", "2026"):
            shuffled = [d["metrics"][y]["net"] for d in draw]
            observed = regular[key]["metrics"][y]["net"]
            line.extend([pct(observed), pct(median(shuffled)), f"{sum(x < observed for x in shuffled)}/{len(draw)}"])
        ranking.append(line)
    phases = []
    for cycle, ps in PHASES.items():
        for name in ("base", "p12", "p12_four"):
            metrics = [v[p+"/"+name+"/normal"]["metrics"] for p in ps]
            item = next(x for x in screen["ranking"] if x["cycle"] == cycle and x["name"] == name)
            phases.append([("每周" if cycle == "week" else "每月") + " " + name,
                           *(pct(x) for x in item["annual"]), "通过" if item["acceptable"] else "未通过",
                           *(pct(m["2026"]["net"]) for m in metrics),
                           *(["—", "—"] if cycle == "week" else []),
                           pct(median(m["2026"]["net"] for m in metrics))])
    grid = []
    for prefix, take in (("grid3", 3), ("grid", 8)):
        for k in (3, 4, 5):
            for turnover in (40, 45, 50):
                base = f"{prefix}/{k}/{turnover}/"
                m = c[base+"normal"]["metrics"]
                grid.append([f"{take}% / 4%", k, f"{turnover}%",
                             *(pct(m[y]["net"]) for y in ("2024", "2025", "2026", "all")),
                             pct(m["all"]["max_drawdown"]), *(pct(c[base+tag]["metrics"]["all"]["net"])
                             for tag in ("cost", "medium", "medium_cost", "small", "small_cost"))])
    regime = []
    for label in ("双强", "分化", "双弱"):
        active = [i for i, row in enumerate(h) if row["regime"] == label]
        change = sum(equity[i+1]-equity[i] for i in active)
        count = sum(e["regime"] == label and e["side"] == "buy" for e in primary["events"])
        regime.append([label, len(active), count, f"{change:+,.2f}"])
    omit = [[j+1, *(pct(t[f"omit/{j}/{mult}"]["metrics"]["all"]["net"]) for mult in (1, 3))]
            for j in range(5)]
    profile = screen["costs"]
    lines = [
        "# 调仓决策研究 · 6.6 万元模拟账户",
        f"2024-01-02 收盘首次选股，按下一交易日开盘回放到 {END}，共 {len(h)} 个账户净值日。"
        "以下收益均按全部资金计，已扣成本，未年化。空闲现金收益按零计算，期末持仓按市值计价。",
        "## 结论与执行顺序",
        "**先用模拟盘验证每日最多 3 只、单只最多 15%、普通买卖合计最多 45%、净止盈 3%、净止损 4%。暂不启用实盘新开仓。** "
        "50% 换手上限在同一组补测中累计收益略高。选择 45% 是为了少换手，且与三只票各 15% 的总上限一致。"
        "这是看过历史数据后指定的待验证方案。若不能每天盘中复核，就保留月末组作低频对照，切勿按日线假设推断能成交。",
        "1. 收盘看沪深主板分别站上 20 日均线的占比。两边均达到 50% 时三只合计计划上限 45%，仅一边达到时 40%，"
        "都未达到时不买、安排减仓。上限不要求买满，整手取整和卖出受阻都可能延迟减仓。\n"
        "2. 已持股票仍在合格正分前 14 名时保留，跌出则优先安排减仓。新票只补原有空位，按分数分配，"
        "不加仓、不用未到账卖款。6.6 万元单只计划最多 9,900 元，普通买卖预算合计 29,700 元。\n"
        "3. 核对公告、新闻、风险警示和可交易状态。09:30–09:35 开盘与复核价均在前收 −2% 至 +1% 内才考虑，"
        "任何一次越界当日跳过，不按最低价补成交。\n"
        "4. 没有固定到期日。按含买入费用的成本和预计卖出费计算两条价格线。可卖时触线优先退出，"
        "价格退出可突破普通换手预算。买入当日不能卖，停牌、跳空、跌停可能使实际亏损超过 4%。",
        f"三只组最终权益 {a['end']:,.2f} 元，买入 {a['buys']} 笔，卖出 {a['sells']} 笔。"
        f"其中 {a['next_day_sells']} 笔卖出发生在买入后的首个交易日。{a['reasons']['rebalance']} 笔因组合调仓卖出，"
        f"{a['reasons']['take']} 笔止盈，{a['reasons']['stop']} 笔止损。最差连续 60 日收益 {pct(worst)}，"
        f"剔除最赚钱的 5 日后，剩余日收益连乘为 {pct(ex5)}。这项敏感性检查不重算后续仓位。",
        "## 账户对照",
        "规则名依次为选股周期、最多持仓数、净止盈/净止损、普通买卖合计上限。2026 年截至 12 月 18 日。"
        "12 月列包含在 2026 年及累计值中，只有 14 个交易日，零成交不能证明方案有效。",
        table(["方案", "2024", "2025", "2026", "累计", "最大回撤", "费用元", "平均仓位", "买入日", "买入笔", "12 月", "12 月买卖笔"], rows),
        "## 交易摩擦与资金规模",
        f"按单边滑点 {profile['slippage']:.2%} 和 {3*profile['slippage']:.2%}（压力）分别回放。"
        f"券商佣金 {profile['commission_rate']:.3%}，最低 {profile['min_commission']:g} 元，"
        f"过户费 {profile['transfer_fee']:.3%}，卖出印花税 {profile['stamp_duty']:.2%}，均按项目固定配置。"
        "开盘卖出对照仅在开盘判断可卖日价格，仍承接买入日收盘已触发的指令。漏单按日期和股票分为 5 份，每次去掉一份买入意向，"
        "保留全部卖单并重算后续净值。各列为全期累计收益。",
        table(["方案", "3 万", "3 万压力", "5 万", "5 万压力", "6.6 万", "6.6 万压力", "仅开盘卖", "漏买最差"], stress),
        "### 三只组叠加漏买和高滑点",
        table(["漏买分组", "普通滑点", "三倍滑点"], omit),
        "### 三只组按前一交易日市场状态归因",
        "损益为该状态下净值变化的合计，含既有持仓的隔夜盈亏。分化天数少，不能据此选择新阈值。",
        table(["状态", "交易日", "买入笔数", "净损益元"], regime),
        "## 换一个调仓日会怎样",
        f"首次筛选 {len(screen['results'])} 组，19 套参数分别覆盖每日、5 个周时点、7 个月时点。"
        "只用 2024–2025 年筛选周、月方案。两年各自跨时点的年度收益中位数都须为正，"
        "两年合计至少六成时点盈利，最差回撤不超过 10%，各时点至少有 8 个买入日。通过后按两年中较低的中位数排序。"
        "日调仓没有平移时点，单独比较。2026 年前 11 个月已在此前研究中使用。12 月用于短期检查，之后的三只组补测也看到了 12 月结果。",
        "下表第 1–7 列是 2026 年各时点收益。周组依次为截至周一至周五的最后交易日，月组为第 1、5、10、15 个交易日及倒数第 3、2、1 个交易日。"
        "base 对应 8 只 3/4，p12 对应 8 只 12/6，p12_four 对应 4 只 12/6。",
        table(["系列", "2024 中位", "2025 中位", "筛选", *range(1, 8), "2026 中位"], phases),
        "## 前 20 名的顺序有多少帮助",
        "每天在满足一手上限的前 20 名内随机交换标的，分数位置不变，价格区间跟随股票。每个方案固定 40 个随机序列。"
        "胜出数仅表示原顺序跑赢多少组随机顺序，不能当作未来盈利概率，也没有消除挑选多个参数的偏差。",
        table(["方案", "累计", "随机中位", "胜出数", "2026", "随机中位", "胜出数"], ranking),
        "## 补测的全部相邻参数",
        "本表属于事后探索。持仓数改变时，保留线始终为第 14 名，单股上限固定为 15%。"
        "年度、累计及回撤按 6.6 万元列示，其他列为相应条件下的累计收益。",
        table(["止盈 / 止损", "只数", "换手", "2024", "2025", "2026", "累计", "回撤", "压力", "5 万", "5 万压力", "3 万", "3 万压力"], grid),
        "## 何时重新评估",
        "先积累至少 60 个连续交易日和 30 笔完整模拟往返，以较晚者为准。此门槛仅用于安排复核，"
        "不代表样本已足够证明盈利。同步记录实际可买报价、漏买、卖出受阻和全部费用。若费用后亏损、"
        "在实际漏买和滑点下转亏、回撤超过 8% 或公告覆盖持续缺失，继续停用新开仓并定位原因。通过检查也不自动切换实盘。",
        "历史日线回放采用开盘价代替开盘后复核价，日内双触发先算止损。普通主板涨跌停按约 10% 估算，"
        "复权因子近似处理公司行为。未复原逐日 ST、完整新闻快照、盘口深度、排队、部分成交或人的反应速度。"
        "模型仍预测 20 个交易日收益，调仓却大量发生在次日，须另行检验短周期预测能力。"
        "历史筛选可能过拟合，参见[回测过拟合研究](https://www.davidhbailey.com/dhbpapers/backtest-prob.pdf)"
        "与[历史模拟收益局限](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins-47)。",
        "已修复买不起一手而剔除候选时，原已计划卖出的持仓被重新纳入保留名单的问题。这里所有基线均用修正后逻辑重算。"
        "研究不修改实盘参数，不下单。模拟账本只在运行命令时新增一日，不能替代实时监控。",
        "[首次筛选](screen.json) · [压力测试和成交](verification.json) · [随机排序与参数补测](controls.json) · "
        "[三只组独立复算](three.json) · [前瞻记录](forward/) · [复现步骤](../../../../README.md)",
    ]
    return "\n\n".join(lines) + "\n"


if __name__ == "__main__":
    output = ROOT / "调仓研究.md"
    output.write_text(render(*(read(ROOT / f"{name}.json") for name in
                               ("screen", "verification", "controls", "three"))), encoding="utf-8")
    print(output)
