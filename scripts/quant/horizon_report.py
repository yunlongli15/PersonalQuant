"""Render the research results, including the rejected alternatives and data caveats."""
from pathlib import Path
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.quant.exit_report import table
from scripts.quant.study_horizons import MODELS, RULES, TIMES, START, END, ROOT, choose
from trade_plan.desk import read


def load(name):
    result = read(ROOT / (name + ".json"))
    if not result:
        raise ValueError("缺少研究输入 " + name)
    return result


def pct(x):
    return f"{x:+.2%}"


def render():
    fit, ic, daily = load("fit"), load("ic"), load("daynight")
    data, timing, stress = load("screened"), load("timing"), load("stress")
    delay, cases, live = load("rank_delay"), load("warning_audit"), load("coverage")
    res = data["results"]
    if (not data["screened"] or fit["data"]["every"] != 1 or fit["data"]["end"] != END
            or len(res) != len(MODELS)*len(RULES)*len(TIMES)*2 or data["selection"] != choose(res)):
        raise ValueError("样本、回放数量或筛选结果不一致")
    for s in fit["statistics"].values():
        if s["train"]["last_exit"] >= "2022" or s["valid"]["last_exit"] >= "2024":
            raise ValueError("标签越过拟合区间")
    base = "prod/now/open"
    def metrics(key, tag="base"):
        return res[key+"/"+tag]["metrics"]
    anchor = metrics(base)["all"]
    if timing["results"]["now/open/base"] != metrics(base):
        raise ValueError("独立时点回放与主账户不一致")
    unfiltered = load("accounts")["results"][base+"/base"]["metrics"]["all"]
    def account(title, key):
        a = metrics(key)
        return [title, *(pct(a[y]["net"]) for y in ("2024","2025","2026","all")),
                pct(a["all"]["max_drawdown"]), a["all"]["buys"], f'{a["all"]["fees"]:,.0f}',
                pct(metrics(key,"cost")["all"]["net"])]
    head = ["规则","2024","2025","2026 至 12/18","累计净收益","最大回撤","买入笔数","总成本/元","3 倍滑点累计"]
    names = {"prod":"原 V2"}
    for name in MODELS[1:]:
        names[name] = name[3:]+" 日相对" if name.startswith("rel") else name[1:]+" 日绝对"
    first = data["selection"][0]["key"].removesuffix("/base")
    finalists = [r["key"] for r in data["selection"] if r["eligible"]]
    positive = sum(res[k]["metrics"]["2026"]["net"] > 0 for k in finalists)
    sections = ["# 预测周期、调仓、成交时点与风险筛选",
        f"研究期 {START} 至 {END}。2026 年只算至 12 月 18 日。下文账户收益均为持有现金在内的累计净收益，未年化。"
        "模拟账户初始 66,000 元。没有下单、替换正式模型或覆盖已冻结的模拟计划。",
        "## 结论与执行边界",
        f"保留原 V2 模型和三只持仓模拟组，继续验证早盘复核。该组本期累计 {pct(anchor['net'])}，"
        f"最大回撤 {pct(anchor['max_drawdown'])}，平均仓位 {anchor['exposure']:.1%}，"
        f"累计交易成本 {anchor['fees']:,.2f} 元。经手的 {anchor['sells']} 笔卖出中，"
        f"{anchor['next_day_sells']} 笔发生在买入后下一交易日。持仓期由触价和组合规则决定。",
        "1. 收盘后用已公布且已抓取的数据生成次日观察名单。公告、个股报道或行情无法核实时，不新增相关仓位。\n"
        "2. 每只计划最多 15%，最多三只，常规买卖金额合计上限为上日净值的 45%。两市分别统计高于 20 日均线的主板股票占比，半数为界。双弱不买，分化时总仓位上限 40%，双强时三只合计至多 45%。\n"
        "3. 09:30–09:35 复核。开盘价、复核价都需在前收的 −2% 至 +1% 之间。开盘越界当天放弃，盘中回到区间也不补买。未成交单不追价。\n"
        "4. 继续使用费后 +3% 止盈、−4% 止损，不设到期。以真实可卖数为准，触发后遇到 T+1、跌停或停牌可能无法立即卖出。排名按合格正分且一手买得起的股票计算，保留前 14，收盘掉出后进入次日减仓流程，组合风控优先。",
        "## 开盘、尾盘和隔夜",
        "下表按前一交易日股票池，在同一批有效复权价格上配对。先算个股收益再对股票等权，最后对交易日等权。上涨比例是当日等权组合收益为正的天数占比。未扣交易费，未对逐日 ST 再筛选。",
        table(["年份","天数","股票日数","开盘至收盘均值","日内上涨日","前收到开盘均值","隔夜上涨日","收盘至收盘均值"],
              [[y if y!="all" else "全段", x["days"],f'{x["pairs"]:,}',f'{x["intraday"]["mean"]:+.4%}',
                f'{x["intraday"]["positive"]:.2%}',f'{x["overnight"]["mean"]:+.4%}',
                f'{x["overnight"]["positive"]:.2%}', f'{x["total"]["mean"]:+.4%}']
               for y,x in daily.items()]),
        "样本中日内均值为正，隔夜为负，两个时段都有亏损日。[隔夜折价研究](https://www.sciencedirect.com/science/article/pii/S1386418120300033)"
        "讨论了 T+1 与开盘折价的关系。[另一项研究](https://www.sciencedirect.com/science/article/pii/S0264999319307023)"
        "观察到最后 15 分钟的日内强势。收盘才建仓就错过了这段涨幅。普通 A 股当日新买份额受 T+1 限制，不能照搬同日开买收卖。"
        "参见[上交所规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)与[深交所规则第 3.1.4 条](https://docs.static.szse.cn/www/lawrules/rule/trade/current/W020260424690713155663.pdf)。",
        "### 同一套前夜信号，改变委托时间",
        "仅使用前夜的选股信号。日线以次日开盘或收盘报价代替成交，无法还原排队和撤单。收盘限价组仍要求开盘合格，买入限价为前收 +1%，午后下跌不设下限。按最终收盘价检查双边区间属于理想化诊断，不能预知集合竞价结果。"
        "最后两组去掉 −2% 至 +1% 区间，统一用前收推算的涨停价计算可买整手数，因此只宜互相比。",
    ]
    timing_titles = {"open":"开盘代理","sell_close":"仅将排名卖出移到收盘","close_limit":"收盘限价",
                    "close_band":"开盘和收盘都在区间","close_only":"仅收盘在区间",
                    "wide_open":"无窄区间，开盘买","wide_close":"无窄区间，收盘买"}
    rows = []
    for tag,title in timing_titles.items():
        key = "now/"+tag+"/"
        m = timing["results"][key+"base"]["all"]
        lo,hi = timing["comparisons"][key+"base"]["interval"]
        rows.append([title,pct(m["net"]),pct(m["max_drawdown"]),m["buys"],
                     pct(timing["results"][key+"cost"]["all"]["net"]),
                     "参照" if tag in ("open","wide_open") else f"{lo*100:+.1f} 至 {hi*100:+.1f}"])
    sections += [table(["时点假设","累计净收益","最大回撤","买入笔数","3 倍滑点累计","与相应开盘组差值区间/百分点"],rows),
        "差值区间来自成对抽取相同交易日的环形区块自助法。连续 20 日为一块，4,000 次抽样，取第 2.5 和第 97.5 百分位。仅反映已实现路径的波动，未对多重比较校正。仅延后排名卖出时维持止盈止损优先。"]
    shadow = load("minute_shadow")["rows"]
    allowed = load("minute_check")["rows"]
    if allowed != [r for r in shadow if r["market_allowed"]]:
        raise ValueError("分时对照股票与主组不一致")
    paired = [r for r in allowed if r["morning"] is not None and r["late"] is not None]
    sections += [f"五分钟行情从 {min(r['day'] for r in shadow)} 到 {max(r['day'] for r in shadow)}。"
        f"逐日按空仓选股并核对日线开收盘价，含双弱观察组共 {len(shadow)} 个股票日，剔除公司行为或停牌 {load('minute_shadow')['skips'].get('corporate_or_halt',0)} 个。"
        f"符合市场条件的有 {len(allowed)} 个，09:35 和 14:55 分别有 {sum(r['morning'] is not None for r in allowed)} 和 "
        f"{sum(r['late'] is not None for r in allowed)} 个符合价格条件。两个时点都合格的仅 {len(paired)} 个，"
        f"同样持有至次日开盘的平均净收益分别为 {pct(mean(r['morning'] for r in paired))} 和 {pct(mean(r['late'] for r in paired))}。"
        "两个时点的五分钟收盘价都只是报价近似，样本不足以确定最佳分钟。前瞻记录应在名单冻结后同时留存两个时间的可成交报价、未成交原因和次日退出价。",
        "## 模型与预测周期",
        f"用 Qlib Alpha158 和相同 LightGBM 配置训练 10 个模型。2015–2021 年训练，2022–2023 年验证和早停，"
        f"每个模型对研究期生成 {fit['rows']:,} 条预测。剔除进出场跨越分段边界的标签，停牌端点不填价。"
        "信号日 t 收盘后，目标为 t+1+h 开盘复权价除以 t+1 开盘复权价减一。相对收益只在标签中减去同日股票池平均收益。"
        "原 V2 是已有的 20 日模型，沿用原来目标和参数，在每日截面重新打分，不能将它与新 20 日开盘到开盘模型视为同一模型。",
        table(head,[account(names[k], k+"/now/open") for k in MODELS]),
        "下表的 Rank IC 是逐日截面排名相关系数的均值。不同周期的目标有重叠，共同 1 日列更便于比较。模型诊断用打分股票池，组合另加历史简称、资金、仓位和价格约束。",
        table(["模型","训练样本数","最后训练信号","验证标签最晚日","早停轮数","对应周期 Rank IC","共同 1 日 Rank IC"],
              [[names[k],f"{x['train']['n']:,}",x["train"]["last_signal"],x["valid"]["last_exit"],x["fit"]["best_iteration"],
                f"{ic[k.lstrip('hrel')][k]['rank_ic']:.4f}",f"{ic['1'][k]['rank_ic']:.4f}"]
               for k,x in fit["statistics"].items()]),
        f"原 V2 的共同 1 日 Rank IC 为 {ic['1']['prod']['rank_ic']:.4f}。3 日相对收益模型的同项指标更高，但按相同规则实际组合为 {pct(metrics('rel3/now/open')['all']['net'])}。"
        "分数的量纲和正值比例也会改变可选股票及持仓暴露，未为每个模型另调选股门槛。",
        "## 排名下降与调仓成本",
        table(head,[account(name,"prod/"+key+"/open") for key,name in [
            ("now","首次掉出前 14"),("wide","首次掉出前 30"),("two","连续两天掉出前 14"),
            ("three","连续三天掉出前 14"),("cliff","掉出前 50 立即处理，其余等两天"),("none","取消排名卖出")]]),
        f"从排名与组合减仓中排除 {sum(delay['omitted'].values())} 笔风险减仓或部分卖出等情况，留下 {len(delay['events'])} 笔单独对照。"
        "推迟一个交易日仍保留价格退出，比较扣费后的卖出款，未算腾出资金换股的机会。回到前 14 指原卖出日收盘时的排名。",
        table(["掉出后排名","样本数","回到前 14","延迟更有利","平均卖出款差异","合计差额/元"],
              [[k,x["n"],f"{x['recovered']:.1%}",f"{x['wait_won']:.1%}",f"{x['mean']:+.4%}",f"{x['delta']:+,.0f}"]
               for k in ("15-30","31-50","51-100","101+","out") for x in [delay["results"][k]]]),
        "out 指退出可负担的正分排名。各档差异不单调，且单笔收益和资金加权金额的方向可能不同。暂时没有足够依据延迟排名退出。"]
    rows = []
    for venue, group in (("深市变更",[x for x in cases if x["name"]!="control" and x["symbol"].endswith(".SZ")]),
                         ("沪市观察",[x for x in cases if x["name"]!="control" and x["symbol"].endswith(".SH")]),
                         ("风险合计",[x for x in cases if x["name"]!="control"]),
                         ("对照",[x for x in cases if x["name"]=="control"])):
        rows.append([venue,len(group),*(sum(bool(r[k]) for r in group) for k in
                    ("articles","legacy","warning","legacy_early","five_days","indirect"))])
    sections += ["## 公告、媒体与风险警示",
        "### 最新模拟筛选",
        f"信号日 {live['signal']}，复核于 {live['checked'][:19]}，拟执行日 {live['execution']}。"
        "独立空仓模拟，仅核对流程，不重发或改写已记录的候选。公告同时核对发布时间与入库时间，只有日期的当日公告暂不使用。",
        table(["来源","已查起点","已查终点","最近可核实的精确发布时间","近 60 天有效条数","涉及证券数"],
              [[src,live["coverage"][src]["since"],live["coverage"][src]["through"],
                live["coverage"][src]["latest_publication"].replace("T"," "),f"{n:,}",count]
               for src,n,count,_ in live["sources"]]),
        f"在选满 {live['pool']} 个媒体复核对象之前，交易所公告已拦下 {len(live['excluded_by_announcement'])} 个候选。"
        f"媒体按代码检索最近 50 条，再核对标题或摘要，排除只有多股榜单提及的结果。近 60 天有有效报道的为 {live['covered']}/{live['pool']}，"
        f"其中命中风险标题 {len(live['press_hits'])} 个。未覆盖的代码为 {'、'.join(live['uncovered']) or '无'}。"
        f"按两类来源共同筛选后有 {live['with_news']} 个可观察名额，移除公告为 {live['without_official']} 个，移除媒体为 {live['without_media']} 个。"
        "交易所分页完整不代表所有事件均已公开。媒体检索可能返回错误类别或缺少近期报道，缺失时暂停新增。",
        table(["候选代码","名称","触发复核的公告标题"],
              [[x["symbol"],x["name"],x["reason"]] for x in live["excluded_by_announcement"]]),
        "标题涉及股东或事项已解决时也可能命中，需打开公告核实主体、进度和影响。持仓命中会暂停自主换仓，仍需单独决定退出，原价格风险规则保留。",
        "### 历史诊断",
        "以首次观察到的新增风险警示为锚点，回看之前 60 个自然日，排除当天。深市来自[深交所简称变更](https://www.szse.cn/www/market/stock/changename/index.html)，"
        "沪市使用公告存档里的证券简称，最早取发布日与归档日中较晚者，可能晚于真正变更日。每三个样本选择一只同市场、尽量临近前收价格的对照。"
        "两组都查询交易所归档和巨潮历史公告。仅用历史发布日期作诊断，未将事后补采结果注入收益回放。",
        table(["样本","数量","有公告","旧规则命中","新规则命中","旧规则提前≥5天","新规则提前≥5天","排除直接警示词后提前≥5天"],rows),
        "最后一列进一步排除含 ST、风险警示、退市或终止上市的标题。新规则识别定期报告逾期、内控重大缺陷、负净资产等风险，"
        "同时排除仅描述例行关联资金审计和防范制度的标题。对照组有一只缺公告，对照命中也可能有实际风险。"
        "规则已参考这批样本修改，不能由表中比例推断未来命中率、误报率或预测 ST 的能力。提前提示较旧规则有损失，未命中仍需查原文。",
        "例如，000627.SZ 的巨潮机构编号不能直接用股票代码拼接。修正后，在 2025-07-08 前 60 个自然日可查到 7 条公告，"
        "最早的风险标题距该日 49 天。[实际风险警示公告](https://static.cninfo.com.cn/finalpage/2025-07-07/1224085763.PDF)和"
        "[后续停牌公告](https://static.cninfo.com.cn/finalpage/2025-08-29/1224614580.PDF)可分别核对。",
        "## 稳健性与局限",
        f"只用 2024、2025 两年筛选，要求两年均为正、三倍滑点两年合计为正、回撤不超过 10% 且至少 40 个买入日。"
        "剔除按最终收盘价判断区间的方案，按较弱年份的收益、压力收益和费用排序。"
        f"通过 {len(finalists)} 组，其中 {positive} 组在 2026 年为正。部分规则无排名卖出时结果重复，各组不独立。",
        table(head,[account("历史筛选首位 "+first,first),account("原模型对照",base)]),
        "历史筛选首位在后段亏损。此前已经查看过 2026 年，三只持仓组也是历史补测。交易时点和参数经过多次比较，"
        "全期排名第一不能视为未来最优解。当前研究的首要目标是验证能否实际成交。",
    ]
    rows=[]
    for scale in (1,3):
        def rate(key):
            return stress[f"{base}/{scale}/{key}"]["metrics"]["all"]["net"]
        missed = [rate(f"miss{i}") for i in range(5)]
        rows.append([f"{scale} 倍",*(pct(rate(n)) for n in (30000,50000,66000)),
                     pct(min(missed)),pct(max(missed)),sum(x < 0 for x in missed)])
    sections += [table(["滑点","3 万元","5 万元","6.6 万元","漏买最差","漏买最好","亏损组数/5"],rows),
        "按日期和股票代码固定分成五组，每次移除其中一组买入机会，约漏掉 20%，让账户路径重新演化。漏买测试使用 6.6 万元。"
        "成本按佣金万分之 2.5、每笔最低 5 元、卖出印花税万分之 5、过户费万分之 0.1、单边滑点万分之 5 估计。三倍压力只放大滑点。",
        f"历史风险简称过滤前，同一原模型对照的累计净收益为 {pct(unfiltered['net'])}，过滤后为 {pct(anchor['net'])}。"
        "只按可观察到的历史简称剔除，未用今天的 ST 名单倒推。缺失上市日以同一证券最早行情近似。沪市简称、历史退市样本、复权和停牌数据均可能不完整。"
        "历史账户未复原完整的逐时公告和媒体报道，二者作为当前交易前的风险筛选使用，未用来训练新模型。收益差不能归因于新闻。"
        "日线按普通主板 10% 估算涨跌停，遇涨停不买、跌停不卖，停牌无模拟成交。开盘后日内两条退出线都触及时采用保守次序，跳空、部分成交、封单与实际佣金仍会带来差异。",
        "下一轮沿用原有独立模拟账本，至少观察 60 个结算日和 30 笔完整往返后复核，记录被拒绝或未成交的单子。"
        "早盘和尾盘使用相同的前夜名单和统一退出基准，单列两边均可成交、只有一边可成交和均不能成交的机会。未验证之前不自动扩大投入。",
        "## 可复核文件",
        "[拟合边界](fit.json) · [预测相关性](ic.json) · [日内与隔夜](daynight.json) · [账户明细](screened.json) · "
        "[时点对照](timing.json) · [延迟卖出](rank_delay.json) · [压力情景](stress.json) · "
        "[分时核对](minute_shadow.json) · [风险样本](warning_audit.json) · [最新筛选核验](coverage.json) · [复现命令](../../../../README.md)"]
    forward = read(ROOT / "forward_times.json")
    if forward:
        f = forward["stats"]
        sections.insert(-2, f"[冻结名单早晚对照](forward_times.json) 截至 {f['last_signal']} 已记录 {f['frozen']} 期，"
                        f"待结算观察机会 {f['pending']} 个，早晚均合格并可按次日开盘估算退出的样本 {f['paired']} 个。"
                        "此处没有使用补采新闻后重新筛选的名单。零样本不记作零收益。")
    return "\n\n".join(sections)+"\n"


if __name__ == "__main__":
    path = ROOT / "研究报告.md"
    path.write_text(render(), encoding="utf-8")
    print(path)
