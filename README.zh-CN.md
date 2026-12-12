# LongBridge Enhance Skill (longbridge-pro) · 0.8.0

[English](README.md) | **[中文](README.zh-CN.md)**

> 基于 [Longbridge OpenAPI](https://open.longbridge.com) 的社区多维度分析增强工具。
> 十大模块:① 期权分析(原生 Greeks、IV/HV、波动率微笑、P/C 比率、损益、Put/Call Wall、GEX、IV Crush、
> Expected Move、风险逆转、IV 期限结构、Max Pain、OI 分布、Gamma Profile + 港股涡轮)
> ② 异动追踪(+大盘环境 Market Regime/指数成分/板块轮动/AH溢价) ③ 主力资金流(+经纪商队列) ④ 事件日历(财报/分红/拆股/IPO/宏观/休市/新股档案)
> ⑤ 市场情绪(+宏观指标历史) ⑥ 技术面(MA/MACD/RSI/KDJ/BOLL/ATR/OBV + 综合评分 + 相对强度/Beta + 服务端quant)
> ⑦ 基本面(估值分位/分析师共识/财务健康/股息质量/多股对比/业务分部/行业排行/财务共识/公司行动/经营回顾/公司档案
> 以及内部人交易/13F机构持仓/基金持仓/机构股东)
> ⑧ 日内微观(VWAP/盘口失衡/逐笔价格方向估计/量价分布Volume Profile) ⑨ 买卖决策(仪表盘+入场纪律28条军规+自选股扫描+风险定仓) ⑩ 选股器(预设策略/自定义条件)
> —— 全部基于 Longbridge CLI 数据本地计算,提供离线回归测试。

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

## 这是什么

官方的 `longbridge` skill 系列通过 Longbridge CLI 提供**原始数据**(期权链、行情、基本面)。本增强 skill 在其之上叠加了**计算与融合层** —— Black-Scholes 定价、希腊值、波动率分析、策略损益、异动打分、资金流分析、一键市场简报等 CLI 本身不提供的能力。

## 0.8.0 更新

仪表盘分别展示正股方向、波动率相对定价和事件风险。大单净流比例按个股自身的历史分位计分。
此前收盘样本不足 20 个时，使用连续比例，保留不同净流强度之间的差异。

```bash
python scripts/decision/scan_watchlist.py NVDA.US TSM.US MSFT.US --full --sort direction
python scripts/decision/backtest_signals.py NVDA.US TSM.US MSFT.US --horizons 1,5,10,20
```

默认回测用前复权日 K 逐日复算技术分。完整仪表盘回放需要在每个交易日收盘后，
对单票仪表盘或完整扫描显式使用 `--record`。快照默认保存在 `~/.lbr_signal_history`，
缺失日期跳过。详见 [0.8.0 使用说明与三股样本外结果](docs/feat-2026-12-12-v080.md)。

## 0.7.2 更新

IV 按美股交易日采集，收盘后可更新当天盘中样本。HV30 需要 31 个连续收盘价。期权链仅有代码时按批补报价，财务健康支持英文毛利率和负债科目。

指定日期的分时数据缺失时，VWAP 可由同日分钟 K 重算。输出分别标明字段有效率、时间完整率和成交量对账比。
最新日 K 无效时暂停技术信号和评分，52 周数据不足时只展示实际区间。
详见 [0.7.2 数据质量与验证记录](docs/fixes-2026-12-12-v072.md)。

## 0.7.1 更新

风险定仓拒绝零额度，建议股数向下取整至整手。手动资金 `--capital` 请按币种分别扫描。`--use-account` 按币种查询净资产。无法确认资金或每手股数时，保留分析并暂停对应定仓。`--full --json` 并行扫描输出一份 JSON。

估值分位使用当前倍数，缺失或非正值不计分。最大痛点和持仓分布默认查询全部标准合约。无法补算的 Greeks 在组合中逐项留空。各腿手动价格优先，支持按正股持仓成本计算到期损益。详见 [0.7.1 修复与验证记录](docs/fixes-2026-12-12-v071.md)。

## 功能

### 🟢 模块①:期权分析(美股 OPRA)

- **期权链 / 到期日 / P-C 比率 / OCC 代码** — 原生数据封装
- **单合约报价** — 服务端原生 Greeks 优先(calc-index,含 OI),Black-Scholes 回退
- **IV vs HV** — 隐含波动率(期权链)对比历史波动率(K 线自算)
- **波动率微笑与偏度** — 各行权价 IV 曲线 + Put 偏度
- **IV Rank 与 IV Percentile** — 恒定 30 日 ATM IV 采用总方差插值。
  支持 `--watchlist`、`--positions` 和 `LBR_IV_HISTORY_DIR`。
  默认至少 20 个可比交易日，不足时提供最多 252 个滚动 HV30 样本的代理参考和 VRP。
  `--strict` 可禁用代理。
- **行权概率 / 组合希腊值 / 到期损益 / 11 种标准策略** — `--delta` 选核心腿，显式 `--width` 要求精确匹配。`--check-liquidity` 要求每条期权腿 OI 至少 100 张且成交量大于零。`--with-pnl` 提供损益和模型胜率。
- **Put/Call Wall** — 真实 OI 墙(calc-index,成交量回退),判断支撑/阻力
- **Expected Move** — 分列现价 ± 跨式权利金、行权价 ± 权利金的到期盈亏平衡、`S × IV × √T` 的模型波动尺度。
- **Max Pain** — 最小化模型到期内在价值总额的候选结算价，优先使用 OI，成交量回退会标明。该结果不预测价格收敛。
- **Gamma Exposure (GEX)** — 按 Call 正、Put 负的仓位假设对 gamma 加权并计算过零点，OI 不提供真实做市商净仓位
- **Gamma Profile(旗舰)** — 跨到期日(默认60天)聚合 GEX 剖面 + 插值 Gamma Flip + OI 核密度细粒度支撑/阻力
- **期权 OI 分布** — 按行权价真实 OI + P/C OI 比率(存量口径)+ OI 墙
- **IV 急降与财报背景** — 显示当前恒定30日 IV、可用财报日历和相邻自然日跌幅超过20%的历史样例；样例未关联财报事件
- **港股涡轮**(仅HK) — 正股涡轮全景(杠杆/到期分布)+ 单合约报价 + 发行商;方向以 quote 为准

### 🔵 模块②:异动追踪

- **异动信号** — 大单买卖、封涨跌停,含利多/利空情绪标记
- **涨跌异动榜** — 波动超 20 日均值的个股 + 关联新闻
- **异动综合打分** — 单标的 0-100 综合分(融合信号 + 资金流 + 涨跌幅 + 异动榜)
- **指数/ETF 成分股** — 按涨跌/资金流入/成交额排序,板块轮动监控
- **A/H 溢价** — 双市场标的溢价 K 线/分时 + z-score + 收窄/走阔趋势

### 💰 模块③:主力资金流

- **资金分布** — 大/中/小单流入流出、净额和分钟观测。默认保留源数值，货币单位和分钟流语义未核实。仅在确认数据口径后设置 `LBR_CAPITAL_SCALE`（有限正数换算倍数）及 `LBR_CAPITAL_FLOW_MODE`（`cumulative` 或 `incremental`，默认 `unknown`）。
- **港股经纪商持仓** — top10 买卖、全量明细、单经纪商历史(⚠️仅港股)
- **经纪商买卖队列** — 每档价位是哪家机构挂单(名称解析,潜在托单/压单,仅HK)
- **沽空数据** — 日沽空成交量比率 + 未平仓持仓(美股 days_to_cover / 港股 cost)

### 📅 模块④:事件日历

- **财报日历** — 预测/实际 EPS,标"已公布"vs"待公布"
- **除权除息日历** — 每股分红金额、类型(常规/特别)、派息日
- **拆股/合股日历** — 比例自动解析("5 股合并为 1 股" → 5→1 合股)
- **IPO 全景** — 上市日历 / 认购中/暗盘/已上市阶段列表 / 新股档案(基石投资者+申购额度)
- **宏观数据发布日历 + 休市日历**

### 🌡️ 模块⑤:市场情绪

- **市场温度** — 0-100 指数 + 估值/情绪分项 + 历史
- **热度排行榜** — 总热度/热度上升/热门交易/热议/关注度,各市场
- **每日简报** — 一键聚合(温度 + 热度榜 top5 + 异动榜 top5 + 异动统计 + SPY P/C 比率)
- **宏观指标** — CPI/PMI/利率等历史 + 超预期/逊预期统计

### 📈 模块⑥:技术面

- **全套指标** — MA/EMA/MACD/RSI/KDJ/BOLL/ATR/OBV/MFI/量比/ROC/Williams %R/CCI/52周位置/最大回撤(前复权计算)
- **信号检测** — 均线多空排列、MA/MACD/KDJ 金叉死叉、超买超卖、20日新高新低、年线
- **综合评分** — 趋势/动量/量能/位置四维 0-100 打分
- **相对强度 + Beta** — 1周~1年跑赢/跑输大盘,默认基准 SPY/2800/510300
- **量比** — 最新成交量除以前五根均量，缺量保留不可用。
- **服务端 quant 指标/回测** — pine 预设(EMA/RSI/MACD + EMA交叉回测)。服务端汇总缺少可核实的逐根时间、复权与预热数据，`--cross-check` 在文本和 JSON 中均明确跳过，避免比较异口径末值。

### 🏦 模块⑦:基本面

- **估值分位** — PE/PB 当前值 vs 5 年历史百分位 + 行业同行对比
- **分析师共识** — 评级分布、目标价空间、EPS 预测分歧度
- **财务健康** — 按匹配报告期计算三大报表比率，关键指标不足时不判稳健
- **股息质量** — 按市场日期过滤近一年已除权记录。股息与报价币种一致才计算收益率，年度增长比较最近两个已结束自然年内收到的同币种记录，年份结束不等于已确认数据收齐
- **多股对比** — ≤5 只横向估值/质量对比 + 组内排名(估值低好/质量高好)
- **业务分部** — 营收拆分 + 集中度(CR1/CR2)
- **行业排行 + 层级树 + 行业估值分布** — 板块涨跌幅 + 领涨股 + 子行业 + 当前估值行业内分位
- **财务共识明细** — 科目级预测 vs 实际(超/逊预期标注)
- **公司行动 / 港股经营回顾 / 公司档案+高管**

### 🧠 模块⑦信号源(机构与内部人)

- **内部人交易**(SEC Form 4,仅US) — P/S 普通买卖净额和统计，授予/行权/向发行人处置单列，不由净额推断交易动机
- **13F 机构持仓** — AUM 排名 / 单机构持仓 / 两期变动(新建/加仓/减仓/清仓)
- **基金持仓 / 机构股东** — 谁在重仓、增减持方向

### ⚡ 模块⑧:日内微观

- **VWAP 分析** — 现价 vs 当日均价偏离、有效观测中位于上方的占比及覆盖率；30分钟趋势需匹配时间戳
- **盘口压力** — L2 深度失衡、买卖量比、最大挂单墙
- **逐笔价格方向估计** — Up/Down 是相对前笔成交价的上跳/下跳，用于估计成交压力，无法确定主动成交方。平价或未知方向单列，方向占比以可分类样本为分母。
- **量价分布 Volume Profile**(近5日) — POC（成交量最大的价位）+ Value Area 70% 区间

### 🎯 模块⑨:买卖决策仪表盘 + 入场纪律检查器

- **方向分** 使用技术 30、估值 15、资金 20、美股期权成交量 P/C 10、分析师 15。
  使用自定义模型后仍要求技术面可用，且有效基础权重至少为 60。
- **波动率相对定价** 比较 IV 与期限匹配的 HV，分数越高表示 IV 相对越贵，不参与方向计算。
- **事件风险** 综合财报与大盘环境，最多将偏多分扣减 15 分，最低降至 50。
- **信号回测** 支持离线 JSON、次日开盘入场、双边成本、单标的不重叠持仓、
  训练期与样本外对照。可选模型只用训练期数据校准权重。
- 输出多空因素对照 + 综合信号(看多/偏多/中性/偏空/看空)
- **入场纪律检查器(28条军规)** — `check_entry_rules.py` 把纪律清单变成可执行判定:
  下跌12不买(D1-D12) + 上涨6不买(U1-U6) + 候选买点检查10条(B0-B9,B0 为最低
  1:1 盈亏比闸门)。每条规则输出「触发/未触发/需人工」+ 证据(新低新高、缩量、
  RSI(6) 极值与背离、斐波那契61.8%、趋势线/颈线、支撑压力聚类、吞没/锤子/W底/
  旗形、5/10日线首次回踩、财报距离、盘前30分钟(含休市日历)、热度榜+小市值、
  板块当日涨幅(--sector)、止损距离vs承受力);
  人工项(刚止损/熟悉度/板块排名等)可用 CLI 参数回答。止损距离和盈亏比使用同一入场参考价。缺实时参考价、量能或最新日 K 有效价格，以及 B0 或必要人工项待确认时，候选形态不能判为纪律通过。可用 `--target-price` 指定 B0 目标。

### 🔍 模块⑩:选股器

- **预设策略** — 低估值/高盈利高成长/今日大涨等 17 个官方策略一键执行
- **自定义条件** — `pettm:10:50 roe:5:` 式指标筛选(25+ 个指标 key)
- **选股→打分工作流** — 筛出的股票直接送方向评分与独立事件风险仪表盘

## 环境要求

- **Longbridge CLI** 已安装并登录(`longbridge auth login`)
- **Python 3.8+**，仅需标准库。0.8.0 已在 Windows Python 3.8.10 和 3.13.15 上通过离线测试。
- 期权模块需开通 **OPRA 美股期权行情**权限(模块②–⑤不需要)

## 安装

### 方式 A:作为 ZCode / Claude Code skill

复制或软链接本文件夹到你的 skills 目录:

```bash
# ZCode(推荐软链接,改代码立即生效)
mklink /D %USERPROFILE%\.zcode\skills\longbridge-pro F:\path\to\LongBridge_Enhance_Skill

# Claude Code
cp -r LongBridge_Enhance_Skill ~/.claude/skills/longbridge-pro
```

验证环境:

```bash
python scripts/check_env.py
```

### 方式 B:OpenClaw(一条命令安装)

```bash
openclaw skills install git:Hunter-Han-SF/LongBridge_Enhance_Skill
```

### 方式 C:独立脚本

直接 clone 使用 —— 脚本在任何有 Python + Longbridge CLI 的地方都能跑:

```bash
git clone https://github.com/Hunter-Han-SF/LongBridge_Enhance_Skill.git
cd LongBridge_Enhance_Skill
python scripts/check_env.py
```

## 快速上手

文档中显式的到期日、行权价和合约代码是格式示例，请先通过 `get_option_expiration.py` 和当前期权链选择实际挂牌合约。下列速用命令省略可选到期日，自动选取仍存续的到期日。

```bash
# === 期权 ===
python scripts/quote/get_option_volatility.py AAPL.US          # IV vs HV
python scripts/quote/get_option_strategy.py AAPL.US <EXPIRY> IRON_CONDOR --delta 0.20 --width 5 --with-pnl
python scripts/quote/get_iv_history.py --watchlist              # 批量采集自选股30日IV
python scripts/quote/get_put_call_wall.py AAPL.US             # OI 集中价位
python scripts/quote/get_warrant.py 700.HK --enrich 20         # 港股涡轮

# === 异动 & 资金流 ===
python scripts/market/get_top_movers.py --market US            # 异动榜+新闻
python scripts/market/get_constituent.py HSI.HK --sort inflow  # 指数成分(板块轮动)
python scripts/flow/get_capital_flow.py AAPL.US --flow         # 分钟资金流
python scripts/flow/get_broker_holding.py 700.HK --detail      # 港股经纪商
python scripts/flow/get_broker_queue.py 700.HK                 # 经纪商买卖队列

# === 选股 ===
python scripts/screener/run_screener.py --filter pettm:5:30 --filter roe:10: --market HK

# === 日历 & 情绪 ===
python scripts/calendar/get_earnings_calendar.py --market US
python scripts/sentiment/get_market_temp.py US
python scripts/sentiment/get_macro_data.py --keyword CPI --country US   # 宏观指标

# === 技术面 & 基本面 & 日内 ===
python scripts/technical/calc_indicators.py AAPL.US        # 全套技术指标+信号
python scripts/fundamental/get_valuation_percentile.py AAPL.US  # 估值分位
python scripts/fundamental/compare_stocks.py AAPL.US MSFT.US NVDA.US  # 多股对比
python scripts/fundamental/get_insider_trades.py TSLA.US  # 内部人交易
python scripts/intraday/get_vwap_analysis.py AAPL.US       # VWAP
python scripts/intraday/get_trade_stats.py 700.HK          # 量价分布(POC/VA)

# === 一键每日简报 / 买卖仪表盘 / 入场纪律 ===
python scripts/sentiment/daily_briefing.py --market US
python scripts/market/get_market_regime.py --market US      # 大盘环境 + 3星宏观催化
python scripts/decision/analyze_buy_sell.py AAPL.US        # 方向维度与独立事件/大盘风险
python scripts/decision/check_entry_rules.py AAPL.US --capital 50000  # 28条军规+风险定仓
python scripts/decision/scan_watchlist.py --market US --capital 50000 # 批量扫描自选股
```

运行离线回归测试（模拟 CLI）：

```bash
python -m unittest discover -s tests -v
```

完整命令参考见 [`SKILL.md`](SKILL.md)；全部27项映射、兼容性变化和验证记录见 [0.6.0 审计修复记录](docs/audit-fixes-2026-11-03.md)。0.6.2 修复五项经实盘验证的高优先级问题(chain 重复行权价、入场规则支撑阻力聚类、财务健康科目匹配、IV/HV 期限对齐、分析师共识),见 [0.6.2 修复记录](docs/fixes-2026-11-24-high-priority.md)。0.6.3 修复六项经实盘验证的中优先级问题(盘中量比用了未收盘的当日 K 线、零成交腿被当成免费期权、盘前盘后现价为昨收且无标注、半日市被 D12 误放行、美股沽空占比套用港股阈值、美股盘口只有一档却给出结论),见 [0.6.3 修复记录](docs/fixes-2026-11-25-medium-priority.md)。0.6.4 修复低优先级审计项(GEX 改用合约 IV 的 BS gamma 优先、组合 Greeks 传导 `theta_source`、A/H 溢价日期改用港股时区、估值同行改用 `industry-valuation dist` 全行业排名、Put/Call 墙位置与剖面自适应去重、规则半日市 T、统一 70/50/30 温度档位、异动榜涨跌幅百分比格式化),见 [0.6.4 修复记录](docs/fixes-2026-11-25-low-priority.md)。0.6.5 修复美股盘前实盘抽检(`AAPL.US`/`MSFT.US`/`BRK.B.US`)发现的四组问题(`trade-stats` 50 档截断防护、空 IV 新周链回退、美股节假日与延长时段边界、`VWAP --session all`、异动延长时段涨跌幅、多点号代码/窄止损告警/选股器 `--count`),见 [0.6.5 修复记录](docs/fixes-2026-11-25-us-live-spotcheck.md)。0.6.6 新增大盘环境引擎 `get_market_regime.py`（VIX+宽基均线/盘前跳空+3星Tier-1宏观）并接入仪表盘/简报/入场军规，修复宏观日历星级与日期，打通 `B8`/`D11`/`D6` 自动分诊及 CLI `0.32.0` 批量容错，见 [0.6.6 开发记录](docs/feat-2026-11-25-v066-regime-macro-autorules.md)。0.6.7 新增进程内只读 CLI TTL 缓存与并发节流、自选股/持仓批量扫描器 `scan_watchlist.py` 及 `check_entry_rules.py` 风险定仓计算器（`--capital`/`--use-account`），见 [0.6.7 开发记录](docs/feat-2026-11-25-v067-scanner-cache-sizing.md)。0.7.0 新增期权卖方三策略（`BULL_PUT_SPREAD`/`BEAR_CALL_SPREAD`/`IRON_CONDOR`）、目标 Delta 选腿（`--delta`/`--width`）、流动性检查（`--check-liquidity`）与内联损益/BS胜率（`--with-pnl`），并新增问股静默自动记录 IV、`--watchlist`/`--positions` 批量采集及 `calc_iv_rank`/`calc_iv_percentile` 的 1 年滚动 `HV30` 冷启动过渡与断档提示（`--strict` 可关），见 [0.7.0 开发记录](docs/feat-2026-11-25-v070-option-sellers-iv-coldstart.md)。

## 已知限制

以下包含历史接口观测与模型边界。0.6.0 审计使用离线夹具，没有确认当前服务端实时契约。

1. **单合约报价** — `option quote` 支持长桥合约代码，如 `NVDA261218C128000.US`。返回字段因到期日和权限而异。脚本优先使用 `calc-index` 的原生 Greeks，参数齐备时用 Black-Scholes 逐项补算。
2. **无历史 IV** — IV Rank/Percentile 采用**本地累积**模式(每日运行 `get_iv_history.py`)。
3. **仅支持美股期权(OPRA)** — 港股/A 股期权数据返回空(港股衍生品用 `warrant` 涡轮)。
4. **按行权价的持仓量** — `calc-index` 可按合约查询 OI。Wall、GEX、Max Pain 仅在每档标准合约的双侧成交量完整且有成交时才可改用成交量代理。持仓 P/C 要求所选合约持仓数据完整且 Call 总持仓大于零。
5. **经纪商持仓/队列仅港股** — 美股调用返回空。
6. **沽空数据 US/HK 字段不同** — 按字段存在性自动识别市场。
7. **warrant list 的 type 字段不可信** — 真实方向以 quote 的 type 为准(Call/Bull=认购,Bear/Put=认沽)。
8. **~~`quant run` 服务端故障~~(已解决,pine 方案)** — Navi 路径服务端 500(实测 2026-08-21,官方示例同挂),PineScript 正常,内置预设已全部改用 pine;指标序列值经 pretty 表解析(JSON 模式不含 plot 值),回测走 report_json。
9. **macrodata 文档示例 code 已失效** — 必须从列表模式(`--keyword`)拿真实 indicator_code。

完整的 富途↔Longbridge 期权能力映射见 [`references/capability-map.md`](references/capability-map.md),
新模块 CLI 字段映射与限制见 [`references/new-modules-map.md`](references/new-modules-map.md)。

## 计算验证

0.8.0 在两个 Python 版本上分别通过全部 583 项离线测试，含本版新增的 48 项回归。
三股样本外研究仅覆盖技术信号。仪表盘校准流程已通过模拟快照验证，
真实历史表现及入场形态的有效性仍待检验。

- Black-Scholes：测试中的正值输入满足浮点容差内的看涨看跌平价及有限差分约束；确定性极限和不可微折点有独立回归
- 历史波动率:与 `statistics.stdev` 一致到浮点精度
- 损益盈亏平衡:分段线性到期损益与解析盈亏平衡点

详见 [`references/calc-formulas.md`](references/calc-formulas.md)。

## 商标声明

**Longbridge** 是 Longbridge Securities 的商标。**富途(Futu)** 是富途控股的商标。本项目是独立的社区工具,与两者无隶属或背书关系,仅调用公开文档的 Longbridge OpenAPI。详见 [LICENSE](LICENSE)。

## 许可证

[MIT](LICENSE)
