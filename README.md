# PersonalQuant · A 股账户决策与研究

本机使用，人工复核，无券商接口。**日常入口是「交易计划」**。模型排名、历史月度回测、旧版前瞻账本和这套账户规则各自独立。新计划不读取旧版建议价，也不会把模拟成交写入财富流水。

[架构与运行流程图](docs/架构与运行流程.md) · [操作手册](docs/使用说明.md) · [数据与模型清单](数据与模型清单.md) · [研究进度](路线图.md)

## 当前结论 · 2026-12-20

**继续用原 V2 模型做早盘复核，三只持仓方案留在独立模拟账户。** 十个新模型、延迟排名卖出和改到收盘买入均未提高同口径的全期净收益。历史筛选首位在 2026 年亏损 14.00%，现有结果不足以证明未来稳定盈利。

| 计划 | 最多持仓 | 普通买卖合计上限 | 双强 / 分化 / 双弱时的计划仓位上限 |
|---|---:|---:|---|
| [默认交易计划](config/decision.yaml) | 8 只 | 30% | 85% / 40% / 0% |
| [独立模拟组](trade_plan/rebalance_research.py) | 3 只 | 45% | 45% / 40% / 0% |

两组均按单股最多 15%、合格正分前 14 名优先保留、费后 +3% 止盈和 −4% 止损执行，无固定到期。双强时三只组的上限由持仓数和单股限额共同决定。参数只约束计划，停牌、跌停、T+1 等可能阻碍实际减仓。

### 三轮研究如何衔接

以下是 66,000 元模拟账户扣费后的累计结果，均从 2024-01-02 收盘信号开始，未年化。报告可直接在 GitHub 阅读。

| 研究与截止日 | 实验结果 | 如何理解 |
|---|---|---|
| [① 止盈止损、跟踪和分批退出](reports/research-2026-12-20/exits.md) · 11 月 30 日 | 默认八只组每日 −18.54%，周末 −1.86%，月末 +2.85% | 相同价格线下，频率和成本显著改变账户结果。逐笔实验另列不同市场环境 |
| [② 调仓与持仓数量](reports/research-2026-12-20/rebalance.md) · 12 月 18 日 | 八只组每日 −19.16%，三只组每日 +18.00% | 当轮尚未恢复逐日风险简称。三只组由观察历史后补测得到 |
| [③ 周期、时点和风险过滤](reports/research-2026-12-20/horizons.md) · 12 月 18 日 | 重建股票池后三只组 +18.35%，再过滤历史风险简称后 **+24.54%**，最大回撤 −6.42% | 后两者使用同一套重算评分。收益变化不能归因于补采新闻，历史账户没有完整逐时媒体数据 |

- **预测周期**。新增 1、3、5、10、20 日绝对和相对收益各五个模型，使用次日开盘到未来开盘的标签。相同调仓下，绝对收益组累计依次为 −9.12%、+6.07%、+1.27%、+8.89%、−14.12%。[模型与训练清单](experiments/horizons_20261218/manifest.json)
- **排名和时点**。三只组跌出前 14 名即安排减仓，若连续两日才处理，累计降至 +12.56%。收盘限价买入为 −11.84%。取消窄区间并统一按涨停价预留资金后，开盘组 +9.40%，收盘组 −18.05%。717 日等权日内均值 +0.122%，隔夜 −0.114%，均为未扣费的价格变化。日线并不能证明 09:35 最好，历史五分钟数据仅有 4 个早晚均合格样本。
- **新闻核验**。沪深公告已检查 2026-10-14 至 12-20，按证券、标题和发布时间核对 83,989 条记录。246 个风险样本中有 215 个提前至少 5 个自然日命中，旧规则为 217 个。82 个对照样本中命中数由 61 降至 3。规则参考过这批样本，命中不等于能预判 ST。
- **成交风险**。三倍滑点时三只组累计 +13.75%，再漏买约两成机会，五组中三组亏损，最差 −7.80%。先积累至少 60 个结算日和 30 笔完整往返再复核，届时仍需人工评估。[时点对照](reports/research-2026-12-20/timing.json) · [压力测试](reports/research-2026-12-20/stress.json)

12 月 18 日的模拟名单在公告恢复前已冻结，新增候选为零。12 月 20 日独立复查时，公告拦截 6 个靠前候选，20 个媒体复核对象中 19 个有近期报道，最终 3 个可观察。去掉公告或媒体任一来源时均为零。复查没有回写原名单，也没有产生真实委托。

## 每天怎么用

在项目根目录打开 PowerShell。以下命令使用项目虚拟环境。若复制过项目、虚拟环境丢失基础解释器，`pq.ps1` 会尝试本机 Codex 自带的 Python 3.12 和已有依赖。

1. **收盘后**关闭占用 DuckDB 的页面服务，执行 `.\pq.ps1 scripts/quant/refresh_all.py`。它会刷新行情、公告、模型信号、预测和复核计划。可用 `--status` 检查日期。日历或信号落后、模型版本不符、缺少当日行情时，计划会拒绝更新。首次更新可能需要回补很多天。
2. **核对账户**时执行 `.\pq.ps1 scripts/webapp/serve.py`，进入[本地交易计划](http://127.0.0.1:8765/quant/trade-plan)。填本策略的可用现金和持仓，空仓留空。每行例如 `600000.SH 200 10.05 2026-09-30 200`，依次为代码、股数、含买入费的单位成本、最近买入日、次日可卖股数。若当天有多笔买入，使用最后买入日。只支持沪深普通主板 A 股，其他资产与对应资金请分开管理。账户数据独立保存在 `data/decision/`，不会自动与财富流水或券商账户同步。每日都要核对，旧资金配置只用于预览。
3. **决定是否参与**。先看持仓退出、市场仓位、新闻标题和跳过原因。排除某只股票时记录具体理由，保存后会重新计算。确认账户时默认联网重查持仓和候选新闻，取消勾选后只读本期缓存。没有合适候选时可空仓。确认最迟在执行日 09:30 前完成。
4. **执行日盘前**可运行 `.\pq.ps1 scripts/quant/open_check.py --news`，重查原候选和持仓的媒体标题，不重新选股。官方公告由 `refresh_all.py --only news_update` 更新。另核对券商和交易所最新披露，尤其是停牌、除权和风险警示。新闻与行情查询会向公开数据源发送标的代码，不发送持仓数量、资金或成本。
5. **09:30–09:35** 在页面输入券商报价，或运行 `.\pq.ps1 scripts/quant/open_check.py` 批量检查。只有核对过隔夜消息、账户、委托和余额后才加 `--confirmed`。批量行情是最新成交价，不能证明盘口有足够数量。开盘越界后整日放弃，不追涨、不等回落。人工委托未成交，应核对并撤掉不再符合条件的挂单。程序不能替你撤单。
6. **持仓期间**可在连续竞价时再次复核。无后台监控，提醒只在运行时计算。触发后须自行核对可卖数量和实际成交，跳空、跌停或停牌都可能使亏损超过止损线。成交后用真实股数、成本与余额更新账户，并按需在财富流水记账。

## 可审阅的规则

- [训练边界](personal_quant/strategy/windows.py)要求 Qlib 拟合结束日等于训练段结束日。训练、验证与滚动训练剔除各段末尾尚未到期的标签。默认 `production_clean_v2` 复用 Qlib Alpha158 与 LightGBM，预测目标仍是 20 个交易日收益。持有期限由退出与组合规则独立决定。旧 `production_clean_v1` 工件和实验不改写。
- [参数](config/decision.yaml)与[组合函数](trade_plan/policy.py)控制仓位。按沪深主板各自站上 20 日均线的股票比例判断，达到 50% 算强。双强、分化、双弱的目标股票仓位上限分别为 85%、40%、0%。行情缺失暂停换仓。市场减仓也受普通换手限制，实际持仓可能暂时超限。
- 默认最多 8 只，单股目标不超过 15%。正分数按比例分配，已有持仓在合格前 14 名内优先保留，不主动补仓。普通减仓优先，买卖计划合计按前收净值 30% 限制。风险退出可以突破此额度。卖出款到账并重新确认前不用于买入。买入按区间上沿、100 股整手、最低佣金及预计费用核算。
- [复核与退出](trade_plan/execution.py)要求开盘和复核价格都在前收 −2% 到 +1% 内。按实际含费成本和预计卖出费用计算，默认净收益 +3% 止盈、−4% 止损。达到任一条件且有可卖股数即可复核。默认 `max_sessions: null` 关闭固定到期，设为正整数可启用，买入日记 0。排名变化、单股上限和市场仓位仍可触发减仓。参数尚未经实盘验证。
- 本地只记录在收盘计划或有效报价复核时实际观察到的触发。止盈止损触发后，即使报价回到区间内，仍按股票代码和最近买入日保留待卖提示。部分成交后更新剩余股数，全部卖出后在下次核对时移除持仓。重新买入请填写新的买入日。系统不连接券商，不能替你确认成交，重复复核前请检查未成交委托。报价之间短暂触及阈值可能漏报。
- [公告和媒体检查](news/screening.py)独立于模型。官方披露按发布时间和首次入库时间过滤。另取前 20 个合格候选及已知持仓的东方财富近期标题，每股最多 50 条。60 天内命中风险词暂停新买，撤销警示等标题也可能误报。缺少来源覆盖会拦截对应新买。标题检查不能保证预测 ST，也不涵盖全部新闻、正文和财务附注。
- 沪深公告分别记录更新进度，重复检查近一周，以补上迟到的披露。上交所的归档日有时晚于实际发布时间，因此额外读取下一自然日名下已经发布的公告。某市场没有可核验的信号日收盘后公告时，该市场暂停新买。公告库与媒体缓存均以本地实际采集时间为准。
- [交易日历](config/sessions.yaml)目前按[上交所 2026 年休市通知](https://www.sse.com.cn/disclosure/announcement/general/c/c_20251222_10802507.shtml)配置。跨年须更新，未知日期不会推算。涨停不买、跌停不卖是保守成交假设。规则核对见[上交所交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)和[深交所交易规则](https://www.szse.cn/lawrules/rule/trade/current/t20260424_620190.html)。

## 复核策略和模型

例如前收 10 元，默认复核区间为 9.80–10.10 元。若次日开盘 10.15 元，即使 09:32 回到 10 元，本次也放弃。若开盘 10.05 元、复核时 10.03 元，还要检查委托数量、卖一报价、资金和风险。等待盘中回落会改变成交样本，需要另做回放。

人工筛选只记录有理由的排除。复盘时分别保留原始候选、排除依据和实际成交，避免把个人选择带来的盈亏归到模型名下。逐笔对账以券商成交单为准。

```powershell
.\pq.ps1 scripts/quant/replay_decisions.py --archive
.\pq.ps1 scripts/quant/replay_decisions.py --start 2026-10-15 --end 2026-12-18
.\pq.ps1 -m pytest tests/trade_plan -q
.\pq.ps1 scripts/quant/train_clean_model.py --features alpha158 --out-dir data/decision/training/candidate
```

第一条用 V2 模型重算旧版存档股票池，需要本机按日 Alpha158 缓存。第二条为日期示例，需先积累连续 V2 信号。结果在 `data/decision/replay/`，比较同一组信号在开启和关闭市场过滤下的成交、费用、净值与未成交原因。回放只使用当时已入库的公告，缺少历史媒体快照与人工决定。日线以开盘价模拟、同日双触发止损优先，普通主板涨跌停按前收及 10% 推算，未模拟除权分红、排队与部分成交。不能将回放视作实际收益。

单独验证退出规则可运行 `.\pq.ps1 scripts/quant/compare_exits.py --capital 50000`，金额仅作一手的单股上限筛选。脚本需要测试期各月末的 Alpha158 缓存和后续行情。每笔模拟买入 100 股，从次一交易日起比较止盈止损、仅止损和持有三种规则。三组都以买入后第 20 个交易日开盘为观察终点，无法成交时顺延。日内双触发按止损优先，复权因子近似处理公司行为。结果写入 `data/decision/replay/exit_comparison.json`。比较以相同买入为前提，不还原历史 ST、新闻、组合调仓、资金占用或盘中报价检查频率。单笔净收益不代表账户收益，观察期也不规定真实持仓期限。

账户与复核记录在 `data/decision/account.json`、`plans/`、`audit/`。重训时使用独立目录。运行新模型要同步部署模型、训练清单和校准预测，不能只替换 model.txt。旧 `scripts/run_daily.py` 用于原有研究监控，生成次日计划无需执行它。

### 退出策略实验

以下命令依次执行。先退出占用 DuckDB 的服务。资金参数仅用于模拟，按[本轮报告](reports/research-2026-12-20/exits.md)统一为 66,000 元。研究目录在 `data/decision/replay/exit_study/`，不读取个人账户，不改写日常模型、特征缓存、候选名单或持仓规则。

```powershell
.\pq.ps1 scripts/quant/study_exits.py --capital 66000
.\pq.ps1 scripts/quant/exit_scores.py --workers 2
.\pq.ps1 scripts/quant/study_exits.py --capital 66000 --check-2026
.\pq.ps1 scripts/quant/exit_inputs.py
.\pq.ps1 scripts/quant/exit_account.py --capital 66000
.\pq.ps1 scripts/quant/exit_report.py
```

- 第一步重做 2024–2025 年月末配对实验，依赖已缓存的各月末 Alpha158。第二步以项目复权行情和 Qlib 表达式分批重算 2024 年初至 2026 年 11 月末的主板分数。要求本地有完整的行情、日历和 2025 年末校验缓存。模型只计算实际使用的特征，旧缓存存在分数差异的股票、排名靠前的股票和抽样股票均须通过原数据提供器完整计算 158 列的交叉核验。
- 第三步用同一套重算分数重跑历史，并加入 2026 年 1–10 月后续信号。按相同买入对照 20 组固定比例、移动止损、分批卖出和其他基准。报告中的小额预算为首批换手额度均分，另测一手、较大单股预算、只在开盘检查、三倍滑点和 40 日观察期。较长期限只计已经完整到期的样本。逐笔实验在观察期末模拟卖出，独立账户不设到期日。
- 第四、五步逐日重建主板股票池与沪深各自市场宽度，比较每日、每周末、每月末选股和月内不同日期。每次均按前收现金分配，卖出款隔次计划再使用。非选股日仍检查价格、单股仓位和市场减仓。仅在离线回放中将组合调仓与实验价格退出分开，防止现有止盈止损覆盖对照组。分批优先以整手分配，参考[深交所主板申报数量说明](https://investor.szse.cn/knowledge/t20230308_599142.html)。
- 最后一步从逐笔统计和账户流水生成 `研究结果.md`。对照 [退出状态与成交计算](trade_plan/exit_research.py)、[样本和按月重抽样](scripts/quant/study_exits.py)、[账户回放与对账](scripts/quant/exit_account.py) 核查假设。结果没有复原历史 ST、新闻覆盖、委托排队、盘口容量或精确的除权分红。研究结果不自动部署。

---

## 调仓研究和独立模拟账户

**本轮仅用于模拟。** [调仓研究报告](reports/research-2026-12-20/rebalance.md)记录第二轮对照。三只持仓组来自观察历史后的补测，单只计划不超过 15%，普通买卖合计不超过前收净值的 45%，保留合格正分前 14 名的持仓，净止盈 3%、净止损 4%，无固定到期。仍需检查组合风险、行情、新闻和可卖数量。默认交易计划参数没有切换。

### 每天记录一次模拟计划

收盘更新数据、信号和候选新闻后，下一交易日 09:30 前在项目根目录运行以下命令。脚本只读当天已保存的公告及新闻，不会向券商下单，也不会自动定时运行。

```powershell
.\pq.ps1 scripts/quant/rebalance_paper.py --all
```

- `daily/three45` 是主要观察组，`daily/base` 为原参数。另有每日 4 只和三个月末方案作对照。所有模拟账户从 66,000 元现金开始，不使用个人账户。单跑主组可改用 `--three`。
- 记录在 `data/decision/replay/rebalance_study/forward/`，主组在其 `three/` 子目录。当天首次记录后不改选，下一次运行按真实交易日日线模拟结算，打印已结算日、完整往返、成本、收益与回撤。先前报价、账目、规则和模型不一致或缺日时会中止，不回填已错过的计划。跨年须先按[上交所休市公告](https://www.sse.com.cn/disclosure/dealinstruc/closed/list/)补齐并核对 `config/sessions.yaml`。
- 模拟成交仍用开盘价代替 09:30–09:35 的实际复核和委托。请另外记录同一时间能看到的买卖报价、未成交和实际费用。累计至少 60 个结算日且有 30 笔完整往返后再评估。此为研究复核点，不会自动切换实盘。

### 复现历史对照

先完成上节的 `exit_scores.py` 和 `exit_inputs.py`，确保本机有 2024-01-02 至 2026-12-18 的主板行情、交易日历、对应 V2 模型和 Qlib 环境。使用下列固定顺序，避免覆盖其他资金口径的结果。

```powershell
.\pq.ps1 scripts/quant/rebalance_inputs.py
.\pq.ps1 scripts/quant/study_rebalance.py --capital 66000
.\pq.ps1 scripts/quant/study_rebalance.py --capital 66000 --confirm
.\pq.ps1 scripts/quant/rebalance_controls.py
.\pq.ps1 scripts/quant/rebalance_controls.py --three
.\pq.ps1 scripts/quant/rebalance_report.py
```

原评分重合区间必须逐条一致。2024–2025 年筛选，2026 年复核。12 月新增的 14 个交易日只作短期检查。后续三只组和邻近参数补测已经用到全段数据，不能当独立样本。历史回放未重建逐日 ST、完整的公告和媒体信息或盘口成交。详见[调仓规则](trade_plan/rebalance_research.py)、[账户回放](scripts/quant/study_rebalance.py)、[随机排序和补测](scripts/quant/rebalance_controls.py)和[独立模拟账本](scripts/quant/rebalance_paper.py)。

---

## 预测周期、排名退出与成交时点研究

[第三轮研究报告](reports/research-2026-12-20/horizons.md)列出原 V2 与十个新模型、六种排名退出方式、开盘和收盘买入的对照。日线开盘价只能近似早盘成交。五分钟对照另外核查 09:35、14:55 和次日开盘价。账户只用当时可观察的历史风险简称，事后查到的风险公告仅用于样本诊断。没有修改默认持仓数量、模型或买入时间。

### 继续积累早晚对照

每次完成上面的三只持仓模拟记账后，可运行 `.\pq.ps1 scripts/quant/horizon_forward.py --fetch`。脚本只读取开盘前已冻结的名单，等买入日与随后一个交易日的收盘记录都到齐后，再核查五分钟行情。保留开盘越界当日放弃的约束，分别记录 09:35 和 14:55 的合格机会、分时缺口、次日跌停等情况。两边均符合且次日开盘可退出时，才计算相同股数的扣费收益对照。结果保存在 `data/decision/replay/horizon_study/forward_times.json`，另见[发布时的对照进度](reports/research-2026-12-20/forward_times.json)。这项核对没有委托排队数据，不会改动原模拟计划或自动运行。

### 复现历史研究

先备好上节的评分和行情文件、2015 年以前的指标预热数据、沪市历史公告缓存与深市简称变更表。所有新实验保存在 data/decision/replay/horizon_study 下。特征提取和十个模型的训练需要较多内存和磁盘空间。首次在完成模型训练后给 horizon_risk.py 加上 --fetch --cases，联网下载深市简称变更及样本公告。首次生成报告前还需按下节做独立核验。已有缓存时可按下列顺序离线复算。

~~~powershell
.\pq.ps1 scripts/quant/horizon_features.py
.\pq.ps1 scripts/quant/horizon_train.py
.\pq.ps1 scripts/quant/horizon_market.py
.\pq.ps1 scripts/quant/horizon_risk.py
.\pq.ps1 scripts/quant/study_horizons.py --no-screen
.\pq.ps1 scripts/quant/study_horizons.py
.\pq.ps1 scripts/quant/horizon_rank.py
.\pq.ps1 scripts/quant/horizon_stress.py
.\pq.ps1 scripts/quant/horizon_timing.py
.\pq.ps1 scripts/quant/horizon_minutes.py --shadow
.\pq.ps1 scripts/quant/horizon_minutes.py
.\pq.ps1 scripts/quant/horizon_report.py
~~~

第一次运行分时核对时需在 --shadow 后加 --fetch，使用项目已保存的近 40 个交易日窗口。外部接口只能返回近期五分钟线，错过原窗口后需保留本机缓存。报告同时读取下面生成的 coverage.json，复现历史报告时保留原核验文件。旧的抽样试验不参与统计。

### 日常公告更新与隔离核验

日常更新会向前重查近期公告。首次缺少连续覆盖记录时，自动回查整个风险观察期。若已停更较久，可先用 [recover_coverage.py](scripts/news/recover_coverage.py) 按实际起止日分开执行 --phase sse 和 --phase szse，再用相同日期执行 --phase import。导入阶段只读缓存。覆盖不足、缺页、缺少个股报道时不能新增相应仓位。

~~~powershell
.\pq.ps1 scripts/news/update_news.py
.\pq.ps1 scripts/quant/horizon_news_check.py --fetch
~~~

核验使用最新收盘信号，须在下一交易日开盘前执行，只写隔离研究目录。它按 66,000 元空仓重新筛查，并分别模拟移除公告和媒体的结果，不会写入账户和已冻结的模拟计划。新闻用于交易前复核，标题命中须核实事件主体与原文。历史对照中的新规则已参考样本修改，不能作为未来准确率。

## 旧版研究档案

以下保留原有研究历程和历史命令，交易计划及日常操作以上文为准。

### V1 历史状态

**STEP 1 ✅ / STEP 2 ✅ / STEP 3 ✅ / STEP 4 ✅ / STEP 5 ✅ / STEP 6 ✅ /
STEP 7 ✅ / STEP 9 ✅ / STEP 10 ✅ / STEP 11 ✅ / STEP 12 ✅**
— **V1.1.0**（`cat VERSION`）。
📄 发布说明 [docs/V1.0发布说明.md](docs/V1.0发布说明.md) ｜
🔒 冻结规则 [docs/V1.0冻结规则.md](docs/V1.0冻结规则.md)

> 🧪 **`daily_exit_paper_v1` —— 独立前瞻实验**（V1.1.0 新增）：
> 与 monthly paper_live 完全独立的 forward 模拟盘，S3 信号 + T+1 限价入场 +
> target / stop / time-stop 出场。**交易规则已冻结**，见
> [使用说明第 10 节](docs/使用说明.md#10-daily_exit_paper_v1-前瞻实验)。
> 状态：**已启动**（2026-10-04）—— 初始本金 **100,000 元**，首个信号日
> 2026-09-30，当日 20 笔挂单全部 PENDING，**首批成交在 2026-10-08**
> （10-01~10-07 国庆休市）。账本
> [experiments/daily_exit_paper_v1/ledger.jsonl](experiments/daily_exit_paper_v1/ledger.jsonl)，
> 日报 [reports/daily_exit_paper_v1/](reports/daily_exit_paper_v1/)。
> **本金一旦锁定不得更改**；规则变更 = 新建 v1.1，绝不改完继续叫 v1。

> 📖 **使用说明书：[docs/使用说明.md](docs/使用说明.md)** —— 怎么用、
> 面板每个数字什么意思、板块交易权限、常见问题、系统边界。
>
> 📦 **数据与模型清单：[数据与模型清单.md](数据与模型清单.md)** —— 仓库里包含哪些数据、
> 哪些需要重新生成、怎么生成。
>
> 🚀 **五分钟上手**（下面「快速开始」一节）。
>
> ⚠️ 当前数据快照（2026-10-05）：行情 / 估值 / 信号 / 新闻 / 预测 / 交易计划
> 均为 **2026-09-30**（国庆休市，10-01~10-07 无新行情）。
> 数据日期以界面 Data Status 与实际文件为准 —— 这行字会过期，以系统显示为准。
> **本系统仅用于研究，不构成投资建议，永不自动下单。**

### V1 历史运行流程

```bash
source .venv/Scripts/activate

# ---- 每天就这两条，顺序不能反 ----
python scripts/quant/refresh_all.py            # ① 更新数据与信号（5~7 分钟）
                                               #    产出「交易计划」「今日信号」「价格预测」
python scripts/run_daily.py                    # ② 每日流水线（约 5 秒）
                                               #    前瞻记录 + 日报 + 告警

python scripts/run_daily.py --dry-run          # 只想先看检查，用这个
python scripts/system_health.py                # 系统健康
python scripts/webapp/serve.py                 # 打开界面 127.0.0.1:8765

# 其它常用
python scripts/quant/refresh_all.py --status   # 看数据新鲜度
python scripts/quant/write_recommendation_note.py --capital 66000
                                               # 单独重出建议（改资金时用）
```

**为什么要两条、为什么先 ① 后 ②**：`refresh_all.py` 更新数据与信号，
`run_daily.py` 读这些数据做记录与报告。先跑 ② 的话，
它会对着旧的一天做记录（这就是"日期怎么没更新"的原因）。
（注意：`run_daily.py` **不是**纯只读 —— 本地行情落后超过 5 个交易日时它会
自己下载整份快照，且每天都会抓公告。详见使用说明第 1 节。）
分工与产出详见 **[docs/使用说明.md](docs/使用说明.md) 第 1 节**（唯一权威说法）。

两者都别在开着界面时跑（DuckDB 单进程独占）。

界面里最常用的两个页面：

- **每日录入**：填「今日金额 + 今日收益」（基金）或「今日现价」（股票），
  其余（收益、万份收益、份额、持仓、浮盈）全部由系统推导；
- **交易计划**：明日买卖清单，含建议买入价 / 可接受区间 / 目标价 / 止损 /
  股数 / 预估费用，并自动**排除当前买不了的板块**（科创板需 50 万等）。

- STEP 1：Qlib 0.9.7 研究环境 + 官方 LightGBM/Alpha158 workflow 完整回测
  （基线报告 `reports/步骤1-Qlib基线.md`）
- STEP 2：本地 A 股数据基础设施 —— DuckDB + Parquet canonical 层
  （日线 17.9M 行 / 证券主表 6,148 / SSE 年报 metadata 63k+）、
  按需 PDF 财务提取管线（PIT + 审计）、质量体系 18/18、
  交叉验证与 bootstrap/verify 脚本
- STEP 3：第一个低频 Alpha 策略 strategy_v1 —— 月度调仓、Alpha158+LightGBM、
  Top-20 等权、T+1 执行、严格 PIT（测试期年化 24.8%、IC 0.036、
  显著胜动量基线；报告 reports/步骤3-策略v1.md）
- STEP 4：因子研究与 Alpha Mining 平台 —— 市场数据缩放审计与逐股校准、
  31 因子研究（IC/衰减/分位/稳定性/相关性）、PIT 财务因子管线
  （lazy 年报提取 + 覆盖率报告）、factor_pack_v1、浅层表达式挖掘
  （snooping 记录）、Model A/B/C/D 消融。诚实结论：自定义技术因子与
  财务因子第一轮未能稳定超越 Alpha158 基线（报告
  reports/步骤4-因子研究.md / 步骤4-模型消融.md）
- STEP 5：新闻/公告因子系统 —— 官方交易所优先的 Provider 抽象层
  （SSE 按日全量 / SZSE 按股 / CNINFO / AkShare）、canonical 公告库
  （186,003 条 2018-2026）、严格 PIT（盘后→次日）、规则事件分类（25 类）
  + LLM 层（DeepSeek 自动检测、cache、预算）、27 个新闻因子评估、
  factor_pack_news_v1、A/B/C/D/E 消融（锚点 drift 0.0000）、
  strategy_v1_news（E：0.2812/1.022 vs A：0.2475/0.943）。
  诚实结论：公告强度+风险事件与 pack_v1 组合提供边际增量；
  LLM 对比留待 API（报告 reports/步骤5-新闻因子评估.md /
  步骤5-新闻消融.md）
- STEP 6：组合优化与高级策略研究 —— portfolio/ 引擎（P0-P6 分配方法、
  PIT 协方差 + sanity gate、约束/回退链、T+1 执行、风险贡献、
  allocation audit）、STEP 5 增量检查（D vs B 确认新闻增量）、
  research 期 OOS walk-forward 预测、6 阶段研究（选择协议先于结果写死）、
  frozen test 单次评估、压力测试、strategy_v2 + 9 项 candidate gates +
  paper live（500k）。诚实结论：**组合优化没有带来增量，最终候选退回
  P0 等权**（research 期无任何优化器超过等权；引擎锚点 drift 0.0000）；
  strategy_v2 因 2 项 gate 未通过保持研究候选状态
  （报告 reports/步骤6-组合优化.md /
  步骤6-最终候选.md）
- STEP 7：个人财富管理 + 本地 GUI —— 财富库（SQLite，与研究会话严格
  分离）、收益引擎（P&L 剔除外部资金流、万份收益、TWR/XIRR、净资产
  变动分解）、数据刷新管线（job store + 新鲜度面板，离线记 SKIPPED）、
  预测引擎（1D/5D/20D 条件分布，PIT）、交易计划（入场区间/目标/止损/
  手数/费用/卖出原因）、本地 Web GUI（127.0.0.1、零外部资源）、
  决策链（推荐→接受/修改/拒绝→实际成交滑点）、闭环脚本（9/9 步）
- **STEP 7 之后**（2026-09-13 起）：
  - **数据刷新到 2026-09-30** + 可复现快照更新脚本；修复上游快照引入的
    复权因子重定基准缺陷（7 只标的、23,026 行）
  - **界面中文**（14 个页面；导航与正文全中文，**数据状态徽标仍是英文**
    `✓ OK / ⚠ DATA STALE / ✗ missing / — not computed`），零 CDN、仅绑定 127.0.0.1
  - **板块交易权限**：科创板 50 万 / 创业板 10 万 / 北交所 50 万，
    交易计划**先按权限过滤再选股**，被排除标的完整列出
  - **股票专用录入**：名称/代码/买入成本价/买入日期/股数/现价 → 市值与浮盈
    （与基金「账户里有多少钱」的口径分开）
  - **交易流水记账**：转入/转出（外部资金流，从收益中剔除）、分红、费用、
    买入/卖出
  - **修掉 4 个真实 bug**：特征计算死锁（父进程先初始化 qlib → worker 挂起）、
    预测日期口径错乱（用旧信号冒充当日）、**部分产品未录入时净资产假暴跌**
    （forward-fill 修复）、费用低估（最小佣金 5 元未计）
  - **新因子挖掘（16 个微结构因子）**：涨停次数、彩票效应、偏度、
    Parkinson 波动、量能趋势等——**frozen test 中预测力延续**（与 STEP 4
    财务因子"出样本即反转"形成对比），但**加入组合未提升策略**（诚实记录，
    research candidate，未进入 strategy_v2）。报告
    `reports/步骤8-微结构因子.md`
  - **STEP 10：Clean Forward Holdout + Paper Live Monitoring**
    - **2024-2025 正式降级为 `HISTORICAL_TEST_OBSERVED`**（已被评估 3 次：
      STEP 6 终评、step8、step9），不再声称是 untouched test。
    - **clean forward holdout 起点 2026-09-18**，`record_only`：只记录 /
      观察 / 评估，绝不用于选因子、选模型、调参数、调阈值、调成本、
      调 top_k、调调仓频率、调优化器、调风险限制。
    - **paper live 引擎**：同一条代码路径既跑历史验证、也跑未来实盘观察。
      T 日收盘信号 → T+1 开盘成交；100 股手数；涨跌停/停牌 NO_TRADE；
      挂单机制（T+1 未开盘时挂起，下次运行按 T+1 开盘价成交）；
      **按日幂等**（重跑不重复交易）。
    - **append-only + revision_id**：已写下的观测永远不覆盖；确实遇到数据源
      bug 时必须给理由、写新 revision、保留旧版本。
    - **冻结可证明**：config / model / feature pack 的 sha256 逐日校验，
      不一致即 `DRIFT_DETECTED`；config 哈希排除 freeze 块以免自指。
    - **只监控不反馈**：strategy / model / news / data 漂移与 10 类告警
      只产生 WARNING，绝不自动修复、绝不自动减仓。
    - 历史引擎验证：24 个调仓日跑通全部 §46 检查项（T+1、手数、成本、
      无未来数据、停牌/涨跌停）。报告
      `reports/步骤10-前瞻留出样本.md` /
      `reports/模拟盘-引擎验证.md`
  - **STEP 9：Incremental IC 因子选择协议**（两段，第二段是对第一段的修正）
    - **(9.1 发现)** 把候选因子对「Alpha158 + 冻结 pack」做横截面正交投影，
      残差 IC 才是它新增的信息：75 个候选里只有 4 个通过，最强的
      `limit_up_count_20` raw ICIR −0.733 → **残差 +0.001**（既有信息的
      重新包装）。同时发现 **"加入因子反而变差"统计上不成立**——S3/I/R/M/N
      五个变体在 24 个月上无法区分（p = 0.15~0.83，年化 CI 全部跨零），
      该样本能可靠检出的最小年化差异是 **41%**。报告
      `reports/步骤9-独立信息研究.md`
    - **(9.2 修正)** 残差方法有偏（R² 越高、残差越像噪声、看起来越"独立"），
      改成**直接配对比较两个模型**：`M0 = Alpha158 + pack_v1 + news`，
      `M1 = M0 + F`，评价量是逐日配对的 `ΔIC = IC1 − IC0`。4 折 walk-forward
      （train 2018-19/20/21/22 → valid 2020/21/22/23）、标签越界保护、
      关闭早停与子采样、block bootstrap 置信区间、冗余主判据改为**原始因子
      秩相关**。**诚实结果：0/20 个候选的 ΔIC 置信区间排除 0；置换重要性
      ≈ 0（模型几乎没用到这些列）；修正后的判据推翻了 9.1 的波动率结论。**
      最终 5 个候选是"待观察清单"，不是"已证明有效清单"。报告
      `reports/增量IC因子筛选协议v2.md`

  - **STEP 11：个人投资终端（Streamlit）** —— 先审计既有资产代码
    （`docs/步骤11-既有资产系统审计.md`），确认 `wealth/engine.py`
    已实现 TWR/XIRR/P&L/持仓重建，于是**扩展而非重写**。
    新增：`services/`（10 个服务模块，GUI 唯一接触面）、`app/`（12 个页面的
    Streamlit 终端）、CSV 导入（幂等、不猜值、自动审计）、拆股处理、
    现金余额与对账、演示账户、备份/恢复 CLI。
    修掉 4 个真实 bug（详见 `reports/步骤11-投资终端.md`），
    其中最隐蔽的是**页面文件名遮蔽同名包**——`app/pages/paper_live.py`
    会挡住 `paper_live/` 包，Streamlit 把页面目录放进 sys.path 后
    整个 Paper Live 功能失效。
    验收 `verify_step11.py` 27/27 PASS；`pytest` 922 passed。

## 环境要求

- Windows 10/11 x64（Linux/macOS 亦可，命令略有差异）
- Python 3.12（pyqlib 0.9.7 官方 wheel 支持 cp38–cp312，**不支持 3.13**）
- git
- 磁盘空间 ≥ 10 GB（Qlib cn 数据约 850 MB，duckdb 约 174 MB）

## 安装方法

```bash
# 1. 创建虚拟环境（如 .venv 不存在）
py -3.12 -m venv .venv        # 或: python3.12 -m venv .venv
source .venv/Scripts/activate  # Windows Git Bash
# Linux/macOS: source .venv/bin/activate

# 2. 安装依赖（使用官方 PyPI 索引，清华镜像缺 pyqlib）
python -m pip install --upgrade pip
python -m pip install -i https://pypi.org/simple pyqlib==0.9.7 lightgbm matplotlib mlflow fire

# 3. 下载中国市场示例数据（qlib 官方 README 推荐的数据源）
#    注意：qlib 官方 CLI 数据集已暂停（详见 docs/环境检查.md），
#    官方 README 指引使用 chenditc/investment_data 社区数据源：
curl -L -o /tmp/qlib_bin.tar.gz https://github.com/chenditc/investment_data/releases/latest/download/qlib_bin.tar.gz
tar -xzf /tmp/qlib_bin.tar.gz -C qlib_data --strip-components=1
rm /tmp/qlib_bin.tar.gz
```

## 运行方法

```bash
source .venv/Scripts/activate   # 激活虚拟环境

# --- STEP 1：Qlib 环境 ---
python scripts/verify_step1.py              # 一键验证 STEP 1 环境
PYTHONIOENCODING=utf-8 MPLBACKEND=Agg MLFLOW_DISABLE_AGENT_HINT=1 MLFLOW_ALLOW_FILE_STORE=true \
    qrun config/workflow_config_lightgbm_Alpha158.yaml   # 官方 workflow（约 2 分钟）

# --- STEP 3：策略 ---
python scripts/backtest_strategy.py --strategy strategy_v1 --start 2024-01-01 --end 2025-12-31 --run-id run_001
python scripts/generate_recommendation.py --date 2026-09-04 --capital 500000   # paper live（仅研究）
python scripts/verify_step3.py              # 19 项验收

# --- STEP 2：数据基础设施 ---
python scripts/bootstrap_data.py --skip-bars # 一键重建（11 步，含质量检查与 catalog）
python scripts/verify_step2.py              # 19 项验收检查（PASS/FAIL）
python scripts/demo_financial_extraction.py # 按需年报提取 demo
python scripts/crosscheck_qlib.py           # Qlib 交叉验证

# --- STEP 4：因子研究 ---
python scripts/research_factor.py --factor roe   # 单因子研究
python scripts/research_all_factors.py           # 全因子研究 -> factor_pack_v1
python scripts/run_alpha_mining.py               # 浅层 Alpha Mining（research candidate）
python scripts/backtest_ablation.py              # Model A/B/C/D 消融
python scripts/verify_step4.py                   # 21 项验收

# --- STEP 5：新闻因子 ---
python scripts/news/update_news.py --dry-run     # provider 检查
python scripts/news/update_news.py               # 公告增量更新
python scripts/news/build_events.py              # 文档 -> 规则事件（--llm 可选）
python scripts/news/build_news_factors.py        # 评估 -> factor_pack_news_v1
python scripts/news/run_news_ablation.py         # A/B/C/D/E 消融
python scripts/news/run_news_strategy.py         # strategy_v1_news
python scripts/verify_step5.py                   # 22 项验收

# --- STEP 6：组合优化 ---
python scripts/research_portfolio.py --method gmv --period test --check-anchor
python scripts/portfolio/run_portfolio_study.py --stage all     # 6 阶段研究
python scripts/portfolio/run_stress_test.py                     # 压力测试
python scripts/portfolio/run_strategy_v2.py                     # strategy_v2 + gates
python scripts/portfolio/generate_v2_recommendation.py --capital 500000
python scripts/verify_step6.py                   # 25 项验收

# --- STEP 7：个人财富管理 + GUI ---
python scripts/wealth/init_wealth_db.py          # 初始化财富库（SQLite）
python scripts/quant/refresh_all.py --status     # 数据新鲜度面板
python scripts/quant/run_full_loop.py --demo-wealth   # 闭环端到端
python scripts/webapp/serve.py                   # GUI -> http://127.0.0.1:8765
python scripts/verify_step7.py                   # 29 项验收

# --- STEP 7 之后：数据刷新 / 建议 / 因子 ---
python scripts/quant/update_market_snapshot.py --check   # 查上游有无新快照
python scripts/quant/update_market_snapshot.py --years 2026   # 更新并重新导入
python scripts/quant/repair_factor_rebase.py     # 修复复权因子重定基准（如需要）
python scripts/quant/write_recommendation_note.py --horizon 20 --capital 66000
                                                 # 生成交易建议（含真实费用）
python scripts/quant/refresh_live_prices.py --top 30   # 当日实时价（快照未发布时）
python scripts/research_all_factors.py --run-id micro_run_001   # 75 因子研究
python scripts/portfolio/run_micro_ablation.py --variants S3,M,N  # 因子消融回测
python scripts/research_independent_info.py      # 独立信息度量（残差 IC / R²，9.1）
python scripts/run_incremental_factor_selection.py   # STEP 9 主协议（两阶段 + walk-forward）
python scripts/run_incremental_secondary.py          # ADD/REPLACE + 重要性（不参与选择）
MPLBACKEND=Agg python scripts/make_incremental_figures.py   # 8 张图
python scripts/verify_incremental_factor_selection.py        # 12 项验收
python scripts/monitor_forward_holdout.py            # 前瞻 holdout（只记录，不选择）

# --- STEP 11：个人投资终端 ---
python scripts/run_app.py                            # 终端 http://127.0.0.1:8501
python scripts/make_demo_account.py                  # 生成演示账户（独立库）
PQ_WEALTH_DB=data/wealth/demo.db python scripts/run_app.py   # 用演示库看界面
python scripts/import_portfolio.py trades.csv        # 导入成交（默认 dry-run）
python scripts/backup_portfolio.py                   # 备份个人资产数据
python scripts/verify_step11.py                      # 27 项验收

# --- STEP 12：每日自动化 ---
python scripts/run_daily.py --dry-run                # 只做检查
python scripts/run_daily.py                          # 每日流水线（14 步）
python scripts/run_daily.py --history                # 运行历史
python scripts/system_health.py                      # 15 项系统健康
python scripts/check_daily_alerts.py                 # 最近一次运行的告警
python scripts/freeze_production.py --check          # 生产冻结校验
python scripts/quarterly_review.py --quarter 2026-Q3 # 季度评审（只出报告）
python scripts/verify_step12.py                      # 24 项验收

# --- STEP 10：forward holdout + paper live ---
python scripts/paper_live/freeze.py                  # 冻结策略（只做一次）
python scripts/paper_live/freeze.py --check          # 校验冻结未被改动
# 注意：下面是 STEP 10 的**底层**引擎，日常不要直接跑 ——
# scripts/run_daily.py（STEP 12）已经把它 + 另外 13 步一起跑了
python scripts/paper_live/run_daily.py --dry-run     # 只跑 paper live 引擎（不落盘）
python scripts/paper_live/run_daily.py               # 只跑 paper live 引擎（写 forward 记录）
python scripts/paper_live/run_rebalance.py --date 2026-09-30   # 调仓日 + 买卖清单
python scripts/paper_live/audit.py                   # PIT / 数据完整性审计
python scripts/paper_live/check_alerts.py            # 告警（只报警）
python scripts/paper_live/monthly_report.py --month 2026-10    # 月度复盘
python scripts/paper_live/build_dashboard.py         # dashboard 数据层
python scripts/paper_live/validate_engine.py --n 24  # 历史引擎验证
python scripts/verify_step10.py                      # 21 项验收
python scripts/portfolio/run_micro_ablation.py --variants S3,I,R \
    --variants-file experiments/factors/independent_info/variants.json \
    --out-dir experiments/factors/independent_ablation   # 独立信息消融
python -m pytest tests/ -q                       # 全部测试（1200+ 条）

# 运行模式：PQ_MODE=offline 只读缓存（历史回测必须用）；PQ_PDF_CACHE=1 开启 PDF 缓存
```

STEP 1 基线结果见 `reports/步骤1-Qlib基线.md`；
STEP 2 数据目录见 `reports/步骤2-数据目录.md`。

## 目录结构

```
PersonalQuant/
├── README.md            # 本文件
├── CLAUDE.md            # AI 协作开发规范
├── 路线图.md           # 阶段路线图与进度
├── pyproject.toml       # 项目元信息与依赖声明
├── personal_quant/      # 数据基础设施包（STEP 2）
│   ├── symbols.py       #   统一股票代码 600519.SH
│   ├── db.py            #   DuckDB + canonical schema
│   ├── providers/       #   Qlib baseline / SSE 年报 / AkShare+腾讯
│   ├── financial/       #   按需 PDF 提取 + PIT + 查询 API
│   ├── ingest/          #   各数据源 → canonical 导入
│   ├── storage/         #   Parquet + 审计 + 数据源注册
│   ├── repair/          #   canonical 修复管线（STEP 4 市场缩放校准）
│   ├── strategy/        #   strategy_v1（STEP 3，冻结基线）+ 特征/回测/执行引擎
│   └── quality/         #   质量检查
├── factors/             # 因子研究平台（STEP 4/5：注册/评估/选择/挖掘/报告）
│   └── microstructure.py#   微结构因子（新一批：涨停/彩票/偏度/量价…）
├── news/                # 新闻系统（STEP 5：providers/事件/PIT/LLM/聚合）
├── portfolio/           # 组合优化（STEP 6：分配/协方差/约束/风险/回测引擎）
├── wealth/              # 个人财富（STEP 7：SQLite 财富库/收益引擎/决策链）
├── services/            # 应用服务层（STEP 11：GUI 唯一接触面，10 个模块）
├── app/                 # 个人投资终端（STEP 11：Streamlit，12 个页面）
├── pipeline/            # 数据刷新管线 + 每日流水线（daily/freeze/告警/日报）
├── trade_plan/          # 交易计划引擎（入场区间/目标/止损/手数/板块权限）
├── webapp/              # 本地 Web GUI（FastAPI，仅 127.0.0.1，零 CDN）
├── config/              # 策略/组合/账户档案等运行配置
├── scripts/             # bootstrap / verify / refresh / research / demo
├── tests/               # 1200+ 条测试
├── docs/                # 使用说明书 + schema/数据源/PIT/执行模型文档
├── data/                # canonical parquet + derived（部分入库，见 数据与模型清单.md）
├── qlib_data/           # Qlib 基线数据（git 忽略，可脚本重新下载）
├── reports/             # 实验报告
├── logs/                # 运行日志
└── .venv/               # 项目虚拟环境（git 忽略）
```

## 重要约定

- **严禁实盘交易、券商 API、自动下单**。系统只输出建议，下单全部由用户手动完成。
- 数据与模型结果仅用于研究，**不构成投资建议**；目标价/止损是模型估计，不是承诺。
- **时间口径铁律**：因子/信号/回测只用 signal date 之前的数据。
  **2024-2025 = HISTORICAL TEST**（已被评估 3 次：STEP 6 终评、step8、
  step9），不再是 untouched test，**禁止**用于选因子/调参/排序/选阈值，
  代码层面有守卫（`incremental/windows.py`）与静态扫描测试。
  因子选择只能用 **2018-2023**；干净的样本外证据来自 **2026-09-18 起**的
  forward holdout（只记录、不选择）。
- **因子选择只看增量信息**：判据是 `ΔIC = IC1 − IC0`（配对），
  不是 `IC1`，更不是组合 Sharpe。优先级 incremental IC > stability >
  independence > 可复现 > portfolio 收益；权重全部在
  `config/factor_selection_v2.yaml`。
- **DISCOVERY / SELECTION / OBSERVATION 不得混淆**：历史研究负责发现，
  validation（2018-2023）负责选择，**forward holdout（2026-09-18 起）
  只负责观察**。三者在代码层面各有一条守卫拦截越界
  （`incremental/windows.py`、`incremental/holdout.py`、
  `paper_live/config.py::FORWARD_HOLDOUT_READ_ONLY`）。
  观察结果**不反馈**到任何决策：表现差不改，表现好也不加强。
- **统计显著性铁律**：任何"某变体更好/更差"的结论都必须给出**样本量与
  可检出效应**。24 个月组合回测的年化分辨力约 ±41pp（月度超额标准差 5%），
  低于此量级的差异一律只能说"无法区分"，不得写成"更好"或"更差"。
  因子层（约 1500 只 × 72 个信号日）才有足够样本支撑结论。
- **费用口径唯一**：回测、交易计划、财富记账共用同一个成本模型
  （含 5 元最低佣金）。
- 个人财富数据（`data/wealth/`）按设计**只在本机**，不入库、不上传。
