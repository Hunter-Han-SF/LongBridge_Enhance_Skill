---
name: longbridge-pro
description: |
  长桥(Longbridge)数据增强 skill,只读无交易。十大模块:
  ①期权分析(链/Greeks/IV/HV/微笑/P-C比率/损益/策略/Wall/GEX/IV Crush/EM/风险逆转/期限结构/Max Pain,美股OPRA;港股涡轮)
  ②异动追踪 ③主力资金流(大中小单/分钟流/港股经纪商持仓/沽空/经纪商队列)
  ④事件日历(财报/除权除息/拆股/IPO/宏观/休市/新股档案) ⑤市场情绪(温度/热度榜/简报/宏观指标)
  ⑥技术面(MA/MACD/RSI/KDJ/BOLL/ATR/OBV/量比/52周/信号/评分/相对强度/Beta/服务端quant)
  ⑦基本面(估值分位/分析师评级/目标价/EPS预测/财务健康/股息/多股对比/业务分部/行业排行/共识/公司行动/经营回顾/公司档案)
  ⑧日内微观(VWAP/盘口压力/逐笔价格方向/量价分布Volume Profile)
  ⑨买卖决策仪表盘/资金分位/信号回测/权重校准 ⑩选股器(预设策略/自定义指标条件筛选)。
  信号源:内部人交易(SEC Form 4)/13F机构持仓/基金持仓/机构股东/指数成分/AH溢价。
  Triggers: 期权策略,straddle,spread,butterfly,collar,iron condor,credit spread,option chain,put call ratio,capital flow,order flow,short sale,
  earnings calendar,market temperature,expected move,risk reversal,screener,warrant,insider,POC,
  隐含波动率,做空,均线,金叉,死叉,超买超卖,支撑阻力,52周新高,技术分析,市盈率,ROE,毛利率,净利率,
  负债率,自由现金流,股息率,收息,筹码分布,买卖盘,选股,筛选,低估值选股,权证,认购证,认沽证,
  高管买卖,股东变动,成分股,板块轮动,同行对比,营收拆分,分红日历,合股,IPO申购,暗盘,基石投资者,
  CPI,PMI,该买吗,该卖吗,买卖信号,多空对照,backtest,样本外,最大回撤,盈亏比
license: MIT
metadata:
  author: community
  version: "0.8.0"
  risk_level: read_only
  requires_login: true
  default_install: true
  requires_mcp: false
  tier: read
---

# Longbridge Pro

长桥多维度数据增强 skill。在官方 longbridge 系列基础上加工原始接口,提供更深的分析能力。
覆盖十大模块:① 期权分析(含港股涡轮) ② 异动追踪 ③ 主力资金流 ④ 事件日历 ⑤ 市场情绪
⑥ 技术面 ⑦ 基本面 ⑧ 日内微观 ⑨ 买卖决策(仪表盘+入场纪律28条军规) ⑩ 选股器。

> **语言规则**:根据用户输入语言自动回复。
> **安全提示**:本 skill 只读,无任何交易功能。

## 触发词全表(维护参考)

> description 字段受 ZCode **1024 字符上限**约束(超限会导致 skill 加载失败),只保留了模块概览未覆盖的高频词与英文别名。
> 完整词汇表如下,调整 description 时据此增删,改完务必校验总长 < 1024。

```
期权,期权链,Greeks,IV,隐含波动率,波动率微笑,P/C比率,损益,期权策略,
straddle,spread,butterfly,collar,异动,大单,资金流,主力,经纪商持仓,沽空,做空,
财报日历,分红日历,除权除息,市场温度,热度榜,Put Wall,GEX,IV Crush,
技术指标,技术分析,均线,MACD,RSI,KDJ,布林,ATR,OBV,量比,金叉,死叉,超买超卖,
52周新高,支撑阻力,Beta,相对强度,估值分位,市盈率,分析师,评级,目标价,EPS预测,
ROE,毛利率,净利率,负债率,自由现金流,财务健康,股息,股息率,收息,VWAP,盘口,买卖盘,
主动买卖,逐笔,隐含波动幅度,风险逆转,Max Pain,期限结构,该买吗,该卖吗,买卖信号,
多空对照,仪表盘,option chain,put call ratio,capital flow,short sale,
earnings calendar,market temperature,expected move,risk reversal,order flow,
选股,筛选,选股器,screener,策略选股,低估值选股,涡轮,权证,warrant,认购证,认沽证,
内部人交易,insider,高管买卖,13F,机构持仓,基金持仓,机构股东,股东变动,
指数成分,成分股,板块轮动,AH溢价,量价分布,筹码分布,volume profile,POC,
宏观指标,CPI,PMI,拆股,合股,休市,新股,IPO申购,暗盘,基石投资者,
经纪商队列,多股对比,同行对比,业务分部,营收拆分,行业排行,公司行动,经营回顾,
入场纪律,入场检查,不买,买点,军规,能不能买,盈亏比,止损承受,顶背离,底背离,
锤子线,吞没,W底,双底,旗形,颈线,缩量,放量突破,回踩
```

## 能力边界(重要)

本版用法及长桥实测见 [0.8.0 评分与样本外回测](docs/feat-2026-12-12-v080.md)。
历史记录见 [0.7.2 数据质量](docs/fixes-2026-12-12-v072.md) 和 [0.7.1 风险与计算](docs/fixes-2026-12-12-v071.md)。

- **期权部分**:实现 A 档(原生)+ B 档(计算),不实现 C 档(期权逐笔异动/0DTE —— Longbridge 无数据源)。
  详见 [references/capability-map.md](references/capability-map.md)。
- **新增模块**(异动/资金流/日历/情绪/技术/基本面/日内/决策/选股):加工 Longbridge CLI 原生数据 + 跨模块融合分析。
  详见 [references/new-modules-map.md](references/new-modules-map.md)。

### 已知限制（历史接口观测与当前实现）

0.6.0 已按离线回归验证本地计算；历史 CLI 样本不证明当前服务端契约。全部修复及升级注意事项见 [审计修复记录](docs/audit-fixes-2026-11-03.md)。0.6.1 修复 calc-index theta 死值（自动 BS 补算 + `theta_source` 溯源）及 chain 同行权价重复行，实证与设计见 [theta 死字段修复记录](docs/fixes-2026-11-10-theta-dead-field.md)。0.6.2 修复五项实盘验证的高优先级问题：chain 重复行权价改在 `get_option_chain` 入口统一合并(此前仅 get_option_quote 自保，其余按行权价取首个匹配行的脚本会随机拿到零值/垃圾值)、入场规则支撑阻力聚类(高低点分开、簇宽受限、按区间取止损与目标)、财务健康科目名的币种后缀匹配、IV/HV 期限对齐、分析师共识取最新快照与共识目标价，见 [0.6.2 修复记录](docs/fixes-2026-11-24-high-priority.md)。0.6.3 修复六项中优先级问题:盘中未收盘 K 线的成交量不再用于量比(技术指标、技术评分、入场规则)、期权到期损益的零成交腿不再按零成本、常规时段之外的现价取延长时段最新价并标注来源、半日市不再被 D12 当作休市日、美股空头成交占比不再套用港股阈值或参与仪表盘计分、盘口可见档位不足时不下结论,见 [0.6.3 修复记录](docs/fixes-2026-11-25-medium-priority.md)。0.6.4 修复低优先级审计项:GEX 改用合约 IV 的 BS gamma 优先(避免服务端 3 位小数把虚值腿舍入成 0)、组合 Greeks 传导 `theta_source` 拒绝 `dead_zero` 伪有利衰减、A/H 溢价日期改用港股时区、估值同行排名改取 `industry-valuation dist` 全行业数据、Put/Call 墙与剖面自适应间距、美股规则半日市 T 按 13:00 ET 收盘、温度档位统一为 70/50/30、异动榜涨跌幅百分比格式化,见 [0.6.4 修复记录](docs/fixes-2026-11-25-low-priority.md)。0.6.5 修复美股盘前实盘抽检（`AAPL.US`/`MSFT.US`/`BRK.B.US`）发现的四组问题:`get_trade_stats` 服务端 50 档截断防护与全样本买卖比、`get_option_volatility`/`analyze_buy_sell` 跳过尚无 IV 的新挂牌周链并统一前复权 HV、美股节假日与延长时段边界（`VWAP --session all`、异动打分延长时段涨跌幅、Expected Move/期限结构常规时段 ATM 对齐）、多点号代码与窄止损告警及选股器 `--count`,见 [0.6.5 实盘抽检修复记录](docs/fixes-2026-11-25-us-live-spotcheck.md)。0.6.6 新增大盘环境引擎 `get_market_regime.py`（`.VIX.US`+`SPY`/`QQQ`+3星Tier-1宏观）并接入买卖仪表盘/简报/入场军规，修复 `get_macro_calendar` 星级与日期，打通 `check_entry_rules` 的 `B8`/`D11`/`D6` 自动分诊及 `longbridge 0.32.0` 批量容错,见 [0.6.6 开发记录](docs/feat-2026-11-25-v066-regime-macro-autorules.md)。0.6.7 新增进程内只读 CLI TTL 缓存（默认 15s，`LBR_CACHE_TTL=0` 可关闭）与并发锁节流、批量自选股/持仓扫描器 `scan_watchlist.py`（`--fast`/`--full`），并为 `check_entry_rules.py` 与扫描器接入按单笔风险%与仓位上限算股数的风险定仓计算器（支持 `--capital` 与只读 `--use-account`）,见 [0.6.7 开发记录](docs/feat-2026-11-25-v067-scanner-cache-sizing.md)。0.7.0 新增期权卖方三策略（`BULL_PUT_SPREAD`/`BEAR_CALL_SPREAD`/`IRON_CONDOR`）、目标 Delta 选腿（`--delta`/`--width`）、批量 OI 流动性检视（`--check-liquidity`）与内联损益/胜率评估（`--with-pnl`），并接入问股每日静默自动记录 30D IV、`get_iv_history.py` 自选/持仓批量采集及 `calc_iv_rank`/`calc_iv_percentile` 1 年滚动 `HV30` 冷启动过渡与断档提示（`--strict` 可关）,见 [0.7.0 开发记录](docs/feat-2026-11-25-v070-option-sellers-iv-coldstart.md)。
1. `option quote` 可用长桥合约代码查询。返回字段因权限、到期日和 CLI 版本而异。单合约脚本会结合 `calc-index`、链上数据和 BS 补算结果。
2. **`option chain` 无法查历史**。IV Rank 和 Percentile 使用本地美股交易日样本。可比样本不足 20 个时默认提供滚动 `HV30` 参考，`--strict` 可关闭。
3. **仅支持美股 OPRA** → 港股/A 股期权数据可能为空(港股衍生品用 `warrant` 涡轮)
4. **P/C 比率仅美股** → `option volume daily` 不支持港股
5. `calc-index` 可按合约查询 OI 和原生 Greeks。Wall、单到期日 GEX 和 Max Pain 回退到成交量时，要求每档标准合约双侧成交量完整且全链有成交。持仓 P/C 只按 OI 计算。
6. **broker-holding/brokers 仅港股** → 美股调用会优雅报错
7. **short 数据 US/HK 字段不同** → 脚本按字段存在性自动识别市场;美股 `rate` 是 FINRA 空头成交量占比,含做市商对冲、各股常态水平不同(实测 17%~58%),只与自身此前均值比较,不套港股 40/25/10 阈值,也不参与仪表盘计分;空头持仓看 `--position`
8. **盘口/逐笔为瞬时快照** → 休市时为最后快照,逐笔价格方向样本取决于时段;美股默认行情为 LV1,盘口只有买一/卖一(港股 LV2 为 10 档),买卖两侧不足 5 档时盘口脚本不给失衡结论、挂单墙和加权中枢
9. **估值历史美股常见只有 PE** → 部分标的才有 PB/PS,脚本按实际返回处理;`valuation.peers` 只返回少量预览,完整行业排名由 `industry-valuation dist` 提供
10. **技术面打分权重/灯号阈值为设计选择** → 可按风格调整,输出已标注;市场温度两脚本统一使用 70/50/30 档位
11. ~~`quant run` 服务端故障~~ → **已解决(pine 方案)**:Navi 路径服务端 500(实测 2026-08-21,
    官方示例同挂),PineScript 路径正常 —— 内置预设全部改用 pine;指标序列值只在 pretty 表
    (JSON 模式的 events_json 不含 plot 值,CLI 0.27.1 缺口),脚本已自动解析;回测走 report_json
12. **warrant list 的 type 字段不可信** → 真实方向以 quote 的 type 为准(Call/Bull=认购,Bear/Put=认沽),
    `get_warrant.py --enrich` 已按此处理
13. **常规时段之外 quote 的 `last` 是昨收** → 盘前/盘后/夜盘的最新价在 `pre_market` / `post_market` / `overnight`
    块里。各脚本的「现价」取最新时段的价格并在文本里标注来源(JSON `underlying_price_source`);
    需要与期权链 IV、日 K 处在同一时点的场合(IV 历史选 ATM、入场规则参考价)用常规时段价

## 前提条件

1. **longbridge CLI** 已安装并登录(`longbridge auth login`)
2. **Python 3.8+**，仅需标准库，无需 longport SDK。
   0.8.0 在 Windows Python 3.8.10 和 3.13.15 上均通过 583 项离线测试。
3. 期权模块需账户开通 **OPRA 期权行情权限**(其余模块不需要;基本面/日内/技术面仅需股票行情)

环境检查:
```bash
python scripts/check_env.py
```

## 脚本路径查找

本 skill 脚本按模块分目录:
```bash
{SKILL_BASE_DIR}/scripts/
├── quote/       # ① 期权模块(原 derivatives-pro + EM/RR/期限结构/MaxPain + 港股涡轮)
├── market/      # ② 异动追踪(含指数成分/AH溢价)
├── flow/        # ③ 资金流/主力(含经纪商队列)
├── calendar/    # ④ 事件日历(财报/分红/拆股/IPO/宏观/休市/新股档案)
├── sentiment/   # ⑤ 市场情绪(含宏观指标)
├── technical/   # ⑥ 技术面(指标库/综合评分/相对强度/服务端quant)
├── fundamental/ # ⑦ 基本面(估值/评级/财务/股息/对比/分部/行业/共识/公司档案/信号源)
├── intraday/    # ⑧ 日内微观(VWAP/盘口/逐笔/量价分布)
├── decision/    # ⑨ 买卖决策(仪表盘、收盘快照、信号回测、批量扫描和入场纪律)
└── screener/    # ⑩ 选股器(预设策略/自定义条件)
```
运行示例:
```bash
python scripts/market/get_anomaly.py --market US
python scripts/flow/get_capital_flow.py AAPL.US
python scripts/decision/analyze_buy_sell.py AAPL.US
python scripts/decision/check_entry_rules.py AAPL.US
```

## 命令速查

显式日期、行权价和合约代码仅演示格式。真实查询先从到期日列表与期权链选取挂牌合约；省略可选 `--date`/`--expiry` 时使用脚本默认存续到期日。默认美股到期时间按纽约 16:00 计算，规则半日市(感恩节次日、周一至周四的 07-03 与 12-24)按 13:00 ET 计算，交易所临时调整或特殊结算以日历为准。

### 🟢 A 档:原生数据

#### 获取期权到期日
```bash
python scripts/quote/get_option_expiration.py AAPL.US [--limit 10] [--json]
```

#### 期权持仓量(OI)分布 + P/C OI 比率 + OI 墙
```bash
python scripts/quote/get_option_oi.py MSFT.US [--date 2026-09-18] [--range 0.25] [--max-strikes 60] [--json]
```
- 真实 OI 口径(calc-index 按合约批量查询):P/C OI 比率(存量持仓)、Put/Call OI 墙、原生 delta
- 默认查该到期日的全部标准合约，调用次数随链长度增加。`--range` 或 `--max-strikes` 可限制查询。`strike_range`、`truncated`、`oi_coverage_pct` 分别给出行权价范围、是否省略档位、有效 OI 占全链合约的比例。`oi_contracts_missing` 只计算已查询合约的缺失数。任一侧缺失时持仓比为 `null`。

#### 获取期权链(某到期日的所有行权价 + IV)
```bash
python scripts/quote/get_option_chain.py AAPL.US --date 2026-09-18 [--near-atm 313] [--json]
```
- 链上有代码且报价不全时按代码分批补查 `option quote`。`coverage` 汇总缺值，`call_quote_fields`、`put_quote_fields` 标记补入字段。缺少有效 IV 的合约不参与目标 Delta 选腿。
- `--near-atm 313` 只显示现价 ±20% 范围

#### 获取期权成交量与 P/C 比率
```bash
# 实时 Call/Put 成交量 + P/C 比率
python scripts/quote/get_option_volume.py AAPL.US [--json]
# 每日 P/C 比率时间序列(含持仓量)
python scripts/quote/get_option_volume.py AAPL.US --daily --count 60 [--json]
```
- 实时成交量 P/C 要求 Call 成交量大于零，Put 成交量可为零。缺任一侧时不计算比率。仅支持美股。

#### 解析/构造 OCC 期权代码
```bash
python scripts/quote/resolve_option_code.py --underlying AAPL.US --expiry 2026-09-18 --strike 315 --type CALL [--json]
```
- Longbridge chain 不返回 OCC 代码,本脚本构造并验证

### 🟡 B 档:计算

#### 单合约报价 + Greeks(原生优先,BS 回退)
```bash
python scripts/quote/get_option_quote.py AAPL.US 2026-08-14 315 CALL [--rate 0.045] [--json]
```
- Greeks 优先取 calc-index 服务端原生值(含该合约 OI),取不到时 Black-Scholes 计算
- theta=/日, vega=/1%IV, rho=/1%rate
- `backfilled_greeks` 列出 BS 补算项，`missing_greeks` 标明不可用项。旧版 CLI 曾返回固定近零 Theta。`theta_source` 为 `dead_zero` 时原始值无效，组合汇总中该项为空。

#### IV vs HV 波动率分析
```bash
python scripts/quote/get_option_volatility.py AAPL.US [--expiry 2026-09-18] [--hv-days 30] [--json]
```
- IV 取自 chain,HV 用 K 线自算(年化)。**期限对齐**:默认取剩余期限最接近 HV 窗口的到期日(30 个交易日收益 ≈ 43.5 个自然日),不取最近到期日;指定 `--expiry` 而不给 `--hv-days` 时 HV 窗口自动对齐该到期日
- HV30 需要 31 个连续有效收盘价，跳过尚未收盘的日 K。查看 `hv_returns`、`hv_complete`、`hv_as_of` 和 `hv_dates_verified`。样本不足或 HV 为零时暂停 IV/HV 比率和贵贱判断。期限差异见 `tenor_warning`。

#### 波动率微笑/偏度
```bash
python scripts/quote/get_vol_smile.py AAPL.US --expiry 2026-09-18 [--json]
```
- 各 strike 的 IV 曲线 + Put 偏度(OTM put - ATM)

#### IV 历史(本地累积 + 问股自动补录 + 批量自选采集)
```bash
# 单标追加今天 + 显示历史
python scripts/quote/get_iv_history.py AAPL.US [--json]
# 多标的 / 自选股 / 当前持仓一键批量采集美股 30D ATM IV
python scripts/quote/get_iv_history.py AAPL.US MSFT.US NVDA.US
python scripts/quote/get_iv_history.py --watchlist [--group 核心池]
python scripts/quote/get_iv_history.py --positions
# 只读不追加
python scripts/quote/get_iv_history.py AAPL.US --no-append
```
- 长桥不提供历史 IV，数据保存在 `~/.lbr_iv_history/<symbol>.json`，可用 `LBR_IV_HISTORY_DIR` 定制目录。美股盘前、周末和规则休市日不写入。交易日盘中首次自动采集，收盘后再次查询可更新同日记录。`LBR_AUTO_IV_RECORD=0` 关闭自动采集。`capture_status` 报告手动采集结果。
- 选 ATM 行权价用常规时段的 last(chain 的 IV 是上一常规时段的),盘前/盘后/夜盘运行时不拿延长时段价去配

#### IV Rank
```bash
python scripts/quote/calc_iv_rank.py AAPL.US [--min-points 20] [--strict] [--json]
```
- 以总方差插值得到恒定 30 日 ATM IV。每个交易日保留一个可比观测，收盘后样本优先。休市和盘前只允许使用最近应有交易日的有效样本，查看 `as_of`。缺少该日记录时暂停分位。
- 默认至少需要 20 个可比交易日。不足时用最近 20 至 252 个滚动 HV30 样本提供 `hv_52w_proxy` 和 `VRP = IV - HV`。实际样本数见 `rolling_samples`。真实分位字段保留为空，`--strict` 禁用代理。

#### IV Percentile
```bash
python scripts/quote/calc_iv_percentile.py AAPL.US [--min-points 20] [--strict] [--json]
```

#### 行权概率
```bash
python scripts/quote/calc_exercise_prob.py AAPL.US 2026-08-14 315 CALL [--json]
```
- BS 闭式解 N(d2) + |delta| 近似,两种都给

#### 组合 Greeks 加权
```bash
python scripts/quote/calc_option_greeks.py '<JSON腿列表>' [--json]
# 或文件
python scripts/quote/calc_option_greeks.py legs.json
```
腿 JSON 格式:
```json
[
  {"underlying":"AAPL.US","expiry":"2026-08-14","strike":315,"type":"CALL","action":"BUY","quantity":1},
  {"underlying":"AAPL.US","expiry":"2026-08-14","strike":315,"type":"PUT","action":"BUY","quantity":1}
]
```

#### 到期损益分析
```bash
python scripts/quote/calc_option_pnl.py '<JSON腿列表>' [--json]
```
- 同标的、同到期日组合；按零价、行权价拐点和右尾斜率解析最大盈亏与盈亏平衡，扫描仅用于绘图。STOCK 数量1代表100股
- 正股和期权均优先使用腿内每股 `price`。未指定时，正股按现价起算，期权按有效成交价或链上 IV 的 BS 理论价起算。`legs_detail[].price_source` 标注 `manual`、`last` 或 `bs_from_iv`。`manual_legs` 和 `estimated_legs` 分别统计手动定价和模型估算。

#### 生成标准策略腿(11 种 · 含卖方策略 / Delta 选腿 / 内联损益)
```bash
python scripts/quote/get_option_strategy.py AAPL.US 2026-12-18 STRADDLE [--json]
python scripts/quote/get_option_strategy.py AAPL.US 2026-12-18 BULL_PUT_SPREAD --delta 0.20 --width 5 --with-pnl --check-liquidity
python scripts/quote/get_option_strategy.py AAPL.US 2026-12-18 IRON_CONDOR --delta 0.20 --width 5 --with-pnl [--json]
```
支持策略:`STRADDLE` / `STRANGLE` / `BULL_CALL_SPREAD` / `BEAR_PUT_SPREAD` /
`BUTTERFLY` / `COLLAR` / `COVERED_CALL` / `CASH_SECURED_PUT` /
`BULL_PUT_SPREAD` / `BEAR_CALL_SPREAD` / `IRON_CONDOR`
- `--delta <0.02~0.49>` 按 BS 绝对 Delta 选核心腿。显式 `--width` 要求实际价差精确匹配，无法满足时会报错。省略时按目标距离就近选择。各翼实际宽度见 `actual_widths`。
- `--check-liquidity` 要求每条期权腿 OI 至少 100 张并且成交量大于零。零成交与成交量缺失分列。此检查无法验证买卖价差和可成交数量。
- `--with-pnl` 内联输出净权利金、最大盈亏、盈亏平衡点、ROR%、BS 理论胜率（POP%）与 BS 组合 Greeks。
- 方向与行权价严格受约束，标准蝶式要求等宽；无有效组合时直接报错。输出的 `legs` JSON 保持纯结构，仍可直接传给 `calc_option_greeks.py` 或 `calc_option_pnl.py`。

#### Put/Call Wall(关键支撑/阻力,真实 OI 优先)
```bash
python scripts/quote/get_put_call_wall.py AAPL.US --date 2026-09-18 [--walls 3] [--json]
```
- 找持仓量(OI)最大的价外 Put 行权价(支撑)/ Call 行权价(阻力)
- ✅ 真实 OI 口径(calc-index),不可用时回退成交量并标注

#### Gamma Exposure (GEX,真实 OI + BS gamma 优先)
```bash
python scripts/quote/calc_gex.py AAPL.US --date 2026-09-18 [--rate 0.045] [--json]
```
- 按各档的 Gamma 和持仓加权，优先采用同侧合约或链上的 IV 计算 BS Gamma，缺少 IV 时尝试原生 Gamma。`gamma_sources` 记录来源。有效权重腿的 Gamma 无法取得时，`total_gex` 为空。翻转点还要求每条持仓腿有可用的同侧 IV。

#### Gamma Profile(跨到期日聚合剖面,旗舰)
```bash
python scripts/quote/calc_gamma_profile.py NVDA.US [--window 60] [--range 0.20] [--max-strikes N] [--json]
```
- 聚合未来 N 天所有到期日的 GEX 剖面(sticky-strike IV + BS gamma 重算)
- **Gamma Flip(插值)**:剖面过零线性插值,自动扩域(翻转点最深可至 -40%);扩域或大范围扫描时同步外扩行权价采样窗与每链档位上限(±20%→±25%/60 档, ±40%→±50%/120 档,可用 `--max-strikes` 覆盖),超高密度链(如 SPY)被截断导致边缘覆盖不足时输出警告
- **细粒度支撑/阻力**:call/put OI 高斯核密度峰 + 抛物线插值(输出非整数价位,如 220.52)
- 成本:每个到期日约 12 次 calc-index 调用,60 天窗口约 12 秒(带进程缓存)
- GEX 采用 Call 正、Put 负的仓位方向假设。OI 和成交量均不能观测真实做市商净仓位，过零点为模型结果

#### 财报 IV Crush 分析
```bash
python scripts/quote/analyze_iv_crush.py AAPL.US [--json]
```
- 分列当前恒定30日 IV、可用财报日历和相邻自然日 IV 跌幅超过20%的样例；历史样例未关联财报，不能据此断定财报导致急降
- 依赖 `get_iv_history.py` 累积数据

---

### 🔵 异动追踪(模块②)

#### 异动信号(大单/封板/放量)
```bash
python scripts/market/get_anomaly.py [--market US|HK|CN|SG] [--symbol 700.HK] [--count 50] [--json]
```
- 返回大单买卖/封涨跌停等信号,含情绪方向(利多/利空)

#### 涨跌异动榜(含新闻解读)
```bash
python scripts/market/get_top_movers.py [--market US] [--sort hot|time|change] [--count 20] [--json]
```
- 波动超 20 日均值的个股,自动关联新闻摘要

#### 指数/ETF 成分股(板块轮动)
```bash
python scripts/market/get_constituent.py HSI.HK [--limit 20] [--sort change|inflow|turnover|market-cap] [--json]
python scripts/market/get_constituent.py .SPX.US --sort inflow      # 美股指数前缀点
python scripts/market/get_constituent.py IVV.US                    # ETF(美股默认 SEC 全持仓)
```
- 成分按涨跌/资金流入/成交额排序,涨跌广度一目了然

#### A/H 溢价监控(仅 A+H 两地上市)
```bash
python scripts/market/get_ah_premium.py 939.HK [--count 60] [--kline-type day] [--intraday] [--json]
```
- 当前溢价 vs 均值/极值/z-score + 收窄/走阔趋势(如 -25% = H股折价25%)

#### 大盘环境评估(Market Regime + 3 星宏观催化)
```bash
python scripts/market/get_market_regime.py [--market US|HK|CN|SG] [--json]
```
- 美股聚合 `.VIX.US` + `SPY.US`/`QQQ.US`（含盘前/盘后/夜盘跳空与 MA20/50/200）+ 未来 24-48h 3星 Tier-1 核心宏观（FOMC/CPI/PCE/非农/GDP），输出 `risk_on` / `neutral` / `caution` / `risk_off` 四档环境状态

---

### 💰 主力资金流(模块③)

#### 资金流向(大中小单分布 + 分钟流)
```bash
python scripts/flow/get_capital_flow.py AAPL.US [--flow] [--json]
```
- 默认展示大/中/小单流入流出及净额。默认保留源数值，货币单位和分钟流语义未核实。仅在确认数据口径后设置 `LBR_CAPITAL_SCALE`（有限正数换算倍数）及 `LBR_CAPITAL_FLOW_MODE`（`cumulative` 或 `incremental`，默认 `unknown`）。
- `--flow`：当日分钟观测(时间统一标注 `HH:MM UTC`,无时区来源注明未标明时区)。只有配置已核实的流语义才导出单段流量

#### 港股经纪商持仓(⚠️仅港股)
```bash
python scripts/flow/get_broker_holding.py 700.HK [--period rct_1|5|20|60] [--detail] [--daily --broker B01274] [--json]
```
- top10 买卖经纪商 / 全量明细 / 单经纪商历史曲线
- 港股特色数据(富途无),反映机构在哪个经纪商加减仓

#### 沽空数据
```bash
python scripts/flow/get_short_sale.py AAPL.US [--position] [--count 20] [--json]
```
- 默认:日沽空成交量比率(趋势判断)。港股(HKEX 卖空成交占比)按 40% / 25% / 10% 分档解读;美股是 FINRA 每日空头成交量占比,含做市商对冲、各股常态水平不同(实测 17%~58%),只报数值并与此前均值比较(偏离 20% 以上才记高/低),不代表看空情绪
- `--position`:未平仓持仓(美股 days_to_cover / 港股 cost)。美股空头持仓看这里(FINRA 双周 short interest);仪表盘资金面对美股空头成交占比只展示、不计分

#### 港股经纪商买卖队列(⚠️仅HK)
```bash
python scripts/flow/get_broker_queue.py 700.HK [--levels 10] [--json]
```
- 每档价位的经纪商队列(participants 解析名称):哪家机构在哪一档挂单
- 统计买/卖盘出现最多的经纪商(潜在托单/压单),与 broker-holding 联动判断护盘意图

---

### 📅 事件日历(模块④)

#### 财报日历
```bash
python scripts/calendar/get_earnings_calendar.py [--market US] [--symbol AAPL.US] [--watchlist] [--count 30] [--json]
```
- 预测/实际 EPS,标"已公布"vs"待公布"

#### 除权除息日历
```bash
python scripts/calendar/get_dividend_calendar.py [--market US] [--symbol AAPL.US] [--count 50] [--json]
```
- 每股分红金额、类型(常规/特别)、派息日

#### 拆股/合股日历
```bash
python scripts/calendar/get_split_calendar.py [--market US] [--symbol AAPL.US] [--count 50] [--json]
```
- 拆合股比例自动解析(如"5 股合并为 1 股" → 5→1 合股)

#### IPO 上市日历 + 按阶段列表 + 新股档案
```bash
python scripts/calendar/get_ipo_calendar.py [--market US] [--count 50] [--json]        # 按日期
python scripts/calendar/get_ipo_listings.py --stage subscriptions|wait-listing|listed  # 按阶段(暗盘/认购)
python scripts/calendar/get_ipo_detail.py 3223.HK [--json]                            # 招股档案/基石投资者/申购额度
```
- `us-subscriptions`/`us-wait-listing`/`us-listed` 查美股阶段

#### 宏观数据发布日历
```bash
python scripts/calendar/get_macro_calendar.py [--market US] [--star 3] [--tier1] [--count 50] [--json]
```
- 利率/CPI/PCE/非农/GDP 等发布时间表，含星级(1-3星)、Tier-1 核心催化标识与前值/预测/实际

#### 休市日历
```bash
python scripts/calendar/get_closed_calendar.py [--market US] [--json]
```
- 各交易所节假日(全日/半日休市)

---

### 🌡️ 市场情绪(模块⑤)

#### 市场温度指数
```bash
python scripts/sentiment/get_market_temp.py [US|HK|CN|SG] [--history --start DATE --end DATE] [--json]
```
- 0-100 温度(>70 偏热,<30 偏冷)+ 估值/情绪分项

#### 热度排行榜
```bash
python scripts/sentiment/get_heat_rank.py [--market US]                           # 列所有 tab
python scripts/sentiment/get_heat_rank.py --key hot_all-us [--count 20] [--json]  # 拉具体榜
```
- 综合热度/热度上升/热门交易/热议/关注度,各市场(US/HK/CN/SG)

#### 宏观经济指标(发现 + 历史 + 高于/低于预期统计)
```bash
python scripts/sentiment/get_macro_data.py --keyword CPI --country US             # 找指标
python scripts/sentiment/get_macro_data.py --code 30771936 --count 12 [--json]    # 查历史
```
- 历史模式每期算 actual vs forecast 偏差,统计高于/低于预期率
- 与 get_macro_calendar.py 互补:那个按日期看即将发布,本脚本按指标看历史

---

### 📈 技术面(模块⑥)

#### 全套技术指标 + 信号
```bash
python scripts/technical/calc_indicators.py AAPL.US [--count 300] [--json]
```
- MA5/10/20/60/120/250、EMA、MACD、RSI、KDJ、BOLL、ATR、OBV、MFI、量比、ROC、Williams %R、CCI、52周位置、最大回撤(前复权 K 线计算)。量比以最新量除以前五根均量，基准排除最新一根；缺量保留不可用。盘中运行时最后一根是当日未收盘的 K 线:价格类指标为盘中值,成交量未定,量比不计算(JSON `volume_ratio: null`、`intraday_bar: true`),OBV / MFI 按已收盘的 K 线计算
- 查看 `as_of`、`latest_bar_valid`、`dropped_bars` 和 `position_window_bars`。末根日 K 无效时暂停信号和评分。52 周窗口不足时只展示 `position_actual`，不生成 52 周高低点信号。

#### 技术面综合评分(0-100)
```bash
python scripts/technical/calc_technical_score.py AAPL.US [--json]
```
- 评分包括趋势 30、动量 25、量能 20、位置 25。总分按可得满分 `score_basis` 折算。盘中量比未定时扣除 5 分的满分，52 周窗口不足时另扣除 10 分的满分。评级阈值为 70、50、30。

#### 相对强度 + Beta(vs 大盘)
```bash
python scripts/technical/calc_relative_strength.py AAPL.US [--benchmark QQQ.US] [--json]
```
- 1周~1年各窗口跑赢/跑输基准 + Beta 弹性;默认基准 US=SPY / HK=2800 / A股=510300

#### 服务端量化指标/回测(quant run,pine)
```bash
python scripts/technical/run_quant_indicator.py AAPL.US ema|rsi|macd --start 2026-01-01 [--cross-check] [--json]
python scripts/technical/run_quant_indicator.py AAPL.US backtest --start 2025-01-01     # EMA交叉策略回测
python scripts/technical/run_quant_indicator.py AAPL.US custom --start 2026-01-01 --script '<Pine代码>'
```
- 内置 EMA/RSI/MACD 指标预设和 EMA 交叉回测预设（PineScript）。服务端汇总缺少可核实的逐根时间、复权与预热数据，`--cross-check` 在文本和 JSON 中均明确跳过，避免比较异口径末值。
- ⚠️ 用 pine(Navi 路径服务端故障);指标序列值取自 pretty 表解析,回测取自 report_json

---

### 🏦 基本面(模块⑦)

#### 估值分位(当前 vs 5年历史 + 同行)
```bash
python scripts/fundamental/get_valuation_percentile.py AAPL.US [--json]
```
- 当前倍数优先取 `overview.metrics` 对应的 `metric`，来源和日期见 `current_source`、`as_of`。分位按低于当前倍数的正数历史样本占比计算。缺失或非正时暂停该项评分。行业排名取自 `industry-valuation dist`。

#### 分析师共识 + 目标价 + EPS 预测
```bash
python scripts/fundamental/get_analyst_consensus.py AAPL.US [--json]
```
- 买入/跑赢/持有/跑输/卖出分布、目标价区间 vs 现价空间、EPS 预测分歧度
- 目标价「中值」(`target_price.mid`)优先取服务端共识目标价(`instratings.target`,`mid_source=consensus`),服务端未给出时才退回 (最高+最低)/2
- EPS 预测是**截至最新日期的共识快照**(`as_of`;`forecast-eps` 返回的是按日期升序的历史快照序列,不是未来各报告期)

#### 财务健康(三大报表)
```bash
python scripts/fundamental/get_financial_health.py AAPL.US [--json]
```
- 支持 `Gross Profit Margin`、`Liabilities(USD)` 等中英文精确科目。跨科目计算时核对报告期、期末日期和币种，无法匹配则暂停相关比率。
- 科目按 `ranking_code` 或去掉币种后缀的名称匹配(实盘科目名形如 `营业收入(USD)`、`总资产(HKD)`;0.6.2 之前按裸名匹配,美股/港股均只剩毛利率、净利率、ROE 三项)

#### 股息质量
```bash
python scripts/fundamental/get_dividend_quality.py AAPL.US [--json]
```
- TTM 按标的市场日期向前一年至当日的除权记录计算。股息与报价币种一致才计算收益率，混合币种单列；年度增长比较最近两个已结束自然年内收到的同币种记录；不保证数据源已收齐各年记录

#### 多股估值横向对比(≤5只)
```bash
python scripts/fundamental/compare_stocks.py AAPL.US MSFT.US NVDA.US [--currency USD] [--json]
```
- PE/PB/PS/ROE/净利率/股息率等横向对比 + 同组内各维度排名(估值类越低越好/质量类越高越好)
- 单只时自动对比行业同行(服务端选择)

#### 业务分部营收拆分
```bash
python scripts/fundamental/get_business_segments.py AAPL.US [--json]
```
- 地区/产品分部占比与同比 + 集中度(CR1/CR2,>70% 单一依赖风险)

#### 行业板块排行 + 层级树 + 行业估值分布
```bash
python scripts/fundamental/get_industry_rank.py --market US [--count 10] [--json]
python scripts/fundamental/get_industry_rank.py --peers BK/US/IN00362 [--json]
python scripts/fundamental/get_industry_rank.py --valuation AAPL.US [--json]
```
- 各分类下行业涨跌幅+领涨股;`--peers` 查行业在层级树的位置与子行业
- `--valuation` 当前 PE/PB/PS vs 行业中位数/区间/排名分位(>70% 行业内偏贵)

#### 财务共识明细(预测 vs 实际)
```bash
python scripts/fundamental/get_consensus.py AAPL.US [--count 6] [--json]
```
- 按报告期的营收/EPS 等科目共识,已公布期标注超/逊预期与偏离幅度

#### 公司行动事件流
```bash
python scripts/fundamental/get_corp_actions.py AAPL.US [--count 20] [--json]
```
- 分红/拆合股/配股/业绩披露事件流,类型分布统计

#### 港股经营回顾(⚠️仅HK)
```bash
python scripts/fundamental/get_operating.py 700.HK [--count 2] [--json]
```
- 按报告期的营收/净利/EPS + 同比

#### 公司档案(概况 + 高管)
```bash
python scripts/fundamental/get_company_profile.py AAPL.US [--execs 10] [--json]
```
- 成立/员工/地址/管理层 + 高管团队(职务/背景),一次聚合

#### 内部人交易(SEC Form 4,⚠️仅US)
```bash
python scripts/fundamental/get_insider_trades.py TSLA.US [--count 20] [--json]
```
- P/S 普通买卖统计及净额；A 授予、M 行权/转换、D 向发行人处置单列。净额不直接作为交易动机或多空结论

#### 13F 机构持仓(排名/持仓/变动)
```bash
python scripts/fundamental/get_institutional_holdings.py [--count 20] [--json]          # AUM 排名
python scripts/fundamental/get_institutional_holdings.py --cik 0001422848 [--count 20]  # 单机构持仓
python scripts/fundamental/get_institutional_holdings.py --cik 0001422848 --changes     # 两期变动(新建/加仓/减仓/清仓)
```
- 季度披露(延迟45天),最大新建仓位一眼可见

#### 基金/ETF 持仓(谁重仓这只股)
```bash
python scripts/fundamental/get_fund_holders.py AAPL.US [--count 15] [--json]
```
- 占基金净值比例排序(比例越高,基金申赎对股价影响越大)

#### 机构股东列表(含变动)
```bash
python scripts/fundamental/get_shareholders.py AAPL.US [--count 15] [--json]
```
- 合计持股比例、增减持家数统计 + 方向判断

---

### ⚡ 日内微观(模块⑧)

#### VWAP 分析
```bash
python scripts/intraday/get_vwap_analysis.py AAPL.US [--date 20260819] [--session intraday|all] [--json]
```
- 指定历史日期时优先使用分时均价。分时为空、日期不符或末值无效时，用同日分钟 K 累计成交额除以累计成交量，标记 `source=kline_history_1m`。30 分钟趋势需要精确时间匹配。
- `coverage_pct` 是价格和均价的配对率，`time_coverage_pct` 是美股常规时段分钟完整率，`volume_coverage_pct` 是分钟量与日线量之比。时间完整仍可能遗漏成交。配对或时间覆盖低于 80% 时暂停强弱判断。延长时段请用 `--session all`。

#### 盘口买卖压力
```bash
python scripts/intraday/get_orderbook_pressure.py AAPL.US [--json]
```
- L2 深度失衡率、买卖盘量比、最大挂单墙(隐形支撑/阻力)、加权中枢。买卖两侧可见档位不足 5 档时(美股默认行情仅买一/卖一)不给失衡结论、挂单墙和加权中枢,只保留价差与可见挂量(JSON `depth_sufficient: false`)

#### 逐笔价格方向比(Order Flow)
```bash
python scripts/intraday/get_trade_flow.py AAPL.US [--count 300] [--big 1000] [--json]
```
- Up/Down 是相对前笔成交价的上跳/下跳，用于估计成交压力，无法确定主动成交方。平价或未知方向单列，方向占比以可分类样本为分母。 金额占比另要求有效成交价。

#### 量价分布 Volume Profile(近5日)
```bash
python scripts/intraday/get_trade_stats.py 700.HK [--json]
```
- POC（成交量最大的价位）、Value Area 70% 区间(VAH/VAL)、近5日全样本主动买/卖量比
- 服务端 `trades` 最多返回 50 个高价位档，覆盖不足总成交量 80%（美股常见 <1%）时不输出全区间 POC/VA 与强弱结论

---

### 🧮 期权补充(模块①扩展)

#### 隐含波动幅度(Expected Move)
```bash
python scripts/quote/calc_expected_move.py AAPL.US [--date 2026-09-18] [--all] [--json]
```
- 分别展示现价 ± ATM 跨式权利金、行权价 ± 权利金的到期盈亏平衡，以及独立的 IV 标准差尺度 `S × IV × √T`。跨式成本区间不代表 1σ 或固定概率覆盖。

#### IV 期限结构
```bash
python scripts/quote/get_iv_term_structure.py AAPL.US [--count 8] [--json]
```
- 各到期日 ATM IV 连线:Contango/Backwardation + 事件溢价到期日检测

#### 25-Delta 风险逆转
```bash
python scripts/quote/calc_risk_reversal.py AAPL.US [--date 2026-09-18] [--delta 0.25] [--json]
```
- IV(25Δ Call) - IV(25Δ Put):负值=下行保护占优(恐慌),正值=上行需求

#### Max Pain(最大痛点,真实 OI 优先)
```bash
python scripts/quote/calc_max_pain.py AAPL.US [--date 2026-09-18] [--json]
```
- 默认使用该到期日完整标准链的 OI 计算最低赔付价位。OI 不完整时会标明成交量代理或报告数据不足。此结果不预测价格收敛。

#### 港股涡轮/权证(⚠️仅HK,模块①补位)
```bash
python scripts/quote/get_warrant.py 700.HK [--sort leverage|expiry|price] [--count 20] [--enrich 20] [--json]
python scripts/quote/get_warrant.py 700.HK --quote 61304.HK 53472.HK   # 单合约报价
python scripts/quote/get_warrant.py --issuers                          # 发行商列表
```
- list 模式附统计(数量/到期年份分布/杠杆分布);`--enrich N` 用 quote 批量补全真实方向
- ⚠️ list 的 type 字段不可信(实测 61304 标 Call、quote 返回 Bear),方向以 quote 为准

---

### 🎯 跨模块旗舰

#### 买卖决策仪表盘

```bash
python scripts/decision/analyze_buy_sell.py AAPL.US --json
python scripts/decision/analyze_buy_sell.py AAPL.US --no-regime --record
```

- `directional_score` 按技术 30、估值 15、资金 20、美股成交量 P/C 10、分析师 15 加权。
  技术面必需，且有效基础权重须达到 60。`coverage_pct` 表示方向数据覆盖率，`data_quality` 列明缺项及限制。
- 大单净流比例按该股此前 400 自然日内最多 252 个收盘样本排名。盘中或不足 20 个样本时按 `50 × (1 + 净流比例)` 计分。
- `volatility_score` 越高代表 IV 相对同期限 HV 越贵，不推断涨跌。`event_risk_score` 衡量已知财报和大盘风险。
  财报在 7 天内扣 7 分，大盘 `caution` 扣 6 分、`risk_off` 扣 12 分，合计封顶 15 分。
  `composite_score` 仅削弱偏多方向，最多降至 50。`--no-regime` 跳过大盘。
- 资金面的沽空部分只对港股计分(卖空成交占比 ≥30% 扣 10、≤10% 加 5);美股空头成交占比含做市对冲、不代表看空情绪,只展示并标明「不计分」
- 现价为最新时段的价格:盘前/盘后/夜盘运行时取延长时段最新价,并标注来源和常规时段收盘价(JSON `underlying_price_source`)
- 信号补充:内部人交易/13F变动/基金持仓可作额外独立参考(get_insider_trades 等)

#### 收盘信号回测与权重校准

```bash
python scripts/decision/backtest_signals.py NVDA.US TSM.US MSFT.US \
  --count 1000 --horizons 1,5,10,20
python scripts/decision/backtest_signals.py --input bars.json --trades --json
python scripts/decision/scan_watchlist.py NVDA.US TSM.US MSFT.US \
  --full --sort direction --record
python scripts/decision/backtest_signals.py NVDA.US --mode dashboard \
  --horizons 5 --calibrate --model-out weights.json
python scripts/decision/analyze_buy_sell.py NVDA.US --model weights.json
```

- 默认 `technical` 用截至信号日的 300 根前复权日 K 复算技术分。`--input` 只读本地 JSON，可完全离线。
- `dashboard` 使用当时保存的因子，缺失日期跳过。只有用户要求留存信号时才加 `--record`，在交易日收盘后执行。
  数据库默认为 `~/.lbr_signal_history/signals.sqlite3`。
  可用 `LBR_SIGNAL_HISTORY_DIR` 改目录。此开关与 IV 记录相互独立。
- 默认按信号日期前 70% 训练，`--split-date` 指定样本外起点。次日开盘入场，第 N 日收盘退出，单边成本默认 5 bp。
  说明结果时同时报告持有期、笔数、累计收益、胜率、最大回撤、盈亏比与持有基准。少于 30 笔须提示样本不足。
- `--calibrate` 仅用于仪表盘。每因子至少 30 个不同训练日期才参与校准。`--model-out` 要求单一持有期且目标文件不存在。
  单票或完整扫描显式使用 `--model` 才加载。三股实测只验证技术信号，完整仪表盘和入场形态的收益仍待验证。

#### 入场纪律检查器(28条军规) + 风险定仓计算器
```bash
python scripts/decision/check_entry_rules.py AAPL.US [--strict-regime] [--no-regime] [--json]
python scripts/decision/check_entry_rules.py AAPL.US --capital 50000 --risk-pct 1.0 --max-pos-pct 20.0
python scripts/decision/check_entry_rules.py 0700.HK --use-account --max-stop-pct 6 --lookback 60
python scripts/decision/check_entry_rules.py TSLA.US --recent-stopout yes --familiar no \
    --sector-top-decline no --prepost-move no --sector-breakout yes
python scripts/decision/check_entry_rules.py --demo     # 离线自检,无需登录
```
- `--risk-pct` 和 `--max-pos-pct` 均以百分数表示，范围为 `(0, 100]`，默认分别为 1 和 20。风险预算与仓位上限分别换算为股数，取较小值后向下取整至整手。以 `--capital` 提供手动资金，或用 `--use-account` 只读查询净资产。单票账户模式还会查询可买上限。

#### 自选股 / 持仓批量扫描器
```bash
python scripts/decision/scan_watchlist.py [--group 核心池] [--capital 50000] [--json]
python scripts/decision/scan_watchlist.py --positions --full --use-account
python scripts/decision/scan_watchlist.py AAPL.US MSFT.US NVDA.US --only-setups
```

- `--full` 支持 `--record`、`--model`、`--sort direction` 和 `--sort composite`。缺失综合分时保留空值。
- `--fast` 扫描技术分、买点、止损盈亏比和财报。`--full` 增加仪表盘评分。并发扫描支持 `--json`，`--market CN` 包括 `.SH` 和 `.SZ`。`LBR_CACHE_TTL=0` 可关闭进程内行情缓存。
- 手动资金按单一币种使用。扫描包含多个币种时，请分币种运行 `--capital`。`--use-account` 按币种分别查询净资产。资金或每手股数无法确认时，保留分析并在 `position_sizing.reason` 说明暂停原因。各标的建议独立计算，不能直接相加作为组合仓位。
- 把纪律清单变成可执行判定:**下跌12不买(D1-D12) + 上涨6不买(U1-U6) +
  候选买点检查10条(B0-B9,含盈亏比闸门 B0 最低 1:1)**
- 每条规则给出状态和证据；汇总区分不买、必要条件待确认、纪律通过和观望。形态匹配不能绕过未确认闸门
- 自动判定与分诊:收盘新低/新高、缩量、RSI(6)、斐波那契61.8%、趋势线/颈线、支撑压力
  聚类(高点、低点分开聚成区间,强=同侧触及≥2次)、吞没/锤子/W底/旗形/均线回踩、顶底背离、财报距离、
  盘前30分钟(9:00-9:30,时区+休市日历)、热度榜命中、小市值(static 总股本×现价)、
  **B8 行业精确匹配**(经 `institution-rating` 关联全量 `industry-rank`)、**D11 盘前盘后消息异动分诊**（结合延长时段振幅+最新新闻+财报窗口）、**D6 昨日板块排雷**（平/涨、跑赢行业或优于同行自动放行）、止损距离 vs 承受力(--max-stop-pct,默认8%/--min-stop-pct)；默认展示大盘环境，`--strict-regime` 可在 `Risk-Off` 或 24h 内 Tier-1 宏观时直接阻断买点。
- 需人工(可用参数消解): D8刚止损 / D9熟悉度，以及未能自动排雷或处争议区间的 D6 / D11 / B8 证据;
  B8 自动仅配对同一市场日期的个股突破与板块涨幅；证据不齐时可用 --sector-breakout 手动确认对应日期
- 止损距离和盈亏比使用同一入场参考价。缺实时参考价、量能或最新日 K 有效价格，以及 B0 或必要人工项待确认时，候选形态不能判为纪律通过。可用 `--target-price` 指定 B0 目标。 形态识别和方向分为启发式，未经样本外收益验证
- 支撑/压力是**区间**:止损取最近支撑区间的下沿,目标取最近压力区间的下沿(两边都取保守一侧);现价回落进支撑区间内仍算该区间为支撑,收盘跌破区间下沿才算「跌破」,收盘站上压力区间上沿才算「突破」。0.6.2 之前高低点混在一个聚类里且逐点链式合并,一年 K 线常被并成 2~5 个巨型价位
- 盘中运行时最后一根是当日未收盘的 K 线:价格为盘中值、成交量按未定处理 —— 量比显示「当日未收盘,待定」,缩量/放量类条件(D4、U1 及各买点的量能确认)按未知处理,收盘后复核。参考价取常规时段的 last(常规时段内即实时价),盘前/盘后/夜盘运行时会提示延长时段价未被日 K 规则采用。休市日历里的半日市(如感恩节翌日)不算休市日,D12 照常适用

#### 单标的异动综合打分
```bash
python scripts/market/calc_anomaly_score.py AAPL.US [--market US] [--json]
```
- 四维上限40/30/20/10直接相加，总上限100；缺失维度保留未知并给出可评估上限，不输出完整强度等级

#### 每日市场简报
```bash
python scripts/sentiment/daily_briefing.py [--market US] [--no-pc] [--no-regime] [--json]
```
- 一键聚合:温度 + 大盘环境(Market Regime/VIX/3星宏观) + 热度榜 top5 + 异动榜 top5 + 异动统计 + 大盘 P/C 比率

---

### 🔍 选股器(模块⑩)

#### 预设策略 / 自定义条件 / 指标发现
```bash
python scripts/screener/run_screener.py                                  # 预设策略列表
python scripts/screener/run_screener.py --run 27                         # 执行策略(如"低估值")
python scripts/screener/run_screener.py --filter pettm:10:50 --filter roe:5: --market HK [--json]
python scripts/screener/run_screener.py --indicators                     # 全部可用指标 key
```
- 条件语法 `KEY:MIN:MAX`(可省一侧),常用 key:pettm/pbmrq/roe/roa/netmargin/
  salesgrowthyoy/divyld/marketcap/leverage/epsttm
- 筛出的股票可直接送 `decision/analyze_buy_sell.py` 方向打分(见工作流 9)

---


## 典型工作流

### 工作流 1:分析某标的期权情绪
```bash
# 1. 看 P/C 比率趋势
python scripts/quote/get_option_volume.py AAPL.US --daily --count 20
# 2. 看 IV 贵贱
python scripts/quote/get_option_volatility.py AAPL.US
# 3. 看波动率微笑(判断市场对下行担忧)
python scripts/quote/get_vol_smile.py AAPL.US
```

### 工作流 2:评估一个期权策略（买方 / 卖方收租一站式）
```bash
# 1. 目标 Delta 选腿 + 翼宽 + 流动性校验 + 内联损益/BS胜率（卖方信用价差/铁鹰推荐）
python scripts/quote/get_option_strategy.py AAPL.US 2026-12-18 IRON_CONDOR --delta 0.20 --width 5 --with-pnl --check-liquidity
# 2. 若需进一步以服务端原生 Greeks 复核，可将输出的 legs JSON 传给：
python scripts/quote/calc_option_greeks.py '<复制的 legs JSON>'
```

### 工作流 3:跟踪 IV 与评估高/低波动（问股自动补录 + 批量自选 + 冷启动代理）
```bash
# 美股交易日开盘后，日常查询可自动采集 30D IV，收盘后可再更新
# 方式B：一键补齐整个美股自选池或持仓（可配合 cron / /schedule 在收盘后定时跑）
0 22 * * 1-5 python scripts/quote/get_iv_history.py --watchlist
# 少于 20 个可比交易日时尝试使用滚动 HV30 参考，满 20 个后使用实际 IV Rank
python scripts/quote/calc_iv_rank.py AAPL.US
```

### 工作流 4:每日开盘前看市场全景
```bash
# 一键生成简报(温度 + 热度榜 + 异动 + P/C)
python scripts/sentiment/daily_briefing.py --market US
```

### 工作流 5:深度分析某只异动股
```bash
# 1. 看异动综合打分(融合多数据源)
python scripts/market/calc_anomaly_score.py TSLA.US
# 2. 看主力资金流向
python scripts/flow/get_capital_flow.py TSLA.US --flow
# 3. 港股还要看经纪商持仓(南向/外资态度)
python scripts/flow/get_broker_holding.py 700.HK --detail
# 4. 看是否在沽空压力下
python scripts/flow/get_short_sale.py TSLA.US --position
```

### 工作流 6:期权持仓密度与 GEX 假设分析
```bash
# 1. 找 Put/Call Wall(支撑阻力)
python scripts/quote/get_put_call_wall.py AAPL.US --date 2026-09-18
# 2. 看 GEX(仓位方向假设下的 GEX)
python scripts/quote/calc_gex.py AAPL.US --date 2026-09-18
# 3. 财报前看 IV Crush 风险
python scripts/quote/analyze_iv_crush.py AAPL.US
```

### 工作流 7:判断"该不该买"(一站式)
```bash
# 1. 方向评分与事件风险仪表盘(技术+估值+资金+期权+分析师；事件风险单列)
python scripts/decision/analyze_buy_sell.py AAPL.US
# 2. 深挖:估值贵不贵
python scripts/fundamental/get_valuation_percentile.py AAPL.US
# 3. 深挖:技术面信号明细
python scripts/technical/calc_indicators.py AAPL.US
# 4. 深挖:是否跑赢大盘
python scripts/technical/calc_relative_strength.py AAPL.US
```

### 工作流 8:财报前后的期权决策
```bash
# 1. 查看跨式成本、到期盈亏平衡与 IV 模型尺度
python scripts/quote/calc_expected_move.py AAPL.US --all
# 2. 近月是否含事件溢价(期限结构)
python scripts/quote/get_iv_term_structure.py AAPL.US
# 3. 下行担忧程度(风险逆转)
python scripts/quote/calc_risk_reversal.py AAPL.US --date 2026-09-18
```

### 工作流 9:选股 → 打分(从发现到决策)
```bash
# 1. 条件选股(如 低估值+高ROE 的港股)
python scripts/screener/run_screener.py --filter pettm:5:30 --filter roe:10: --market HK
# 2. 候选逐个方向打分
python scripts/decision/analyze_buy_sell.py 2291.HK
# 3. 候选间横向对比(谁最便宜/质量最高)
python scripts/fundamental/compare_stocks.py 2291.HK 6693.HK 9973.HK --currency HKD
```

### 工作流 10:机构与内部人信号(独立补充视角)
```bash
# 1. 内部人在买还是在卖
python scripts/fundamental/get_insider_trades.py TSLA.US
# 2. 头部机构最新 13F 在建什么仓
python scripts/fundamental/get_institutional_holdings.py --cik 0001422848 --changes
# 3. 谁在重仓(基金申赎敏感度)
python scripts/fundamental/get_fund_holders.py AAPL.US
```

### 工作流 11:港股深度(涡轮 + 经纪商 + 量价分布)
```bash
# 1. 正股的涡轮全景(杠杆/到期分布)
python scripts/quote/get_warrant.py 700.HK --enrich 20
# 2. 买卖盘各档是谁在挂单
python scripts/flow/get_broker_queue.py 700.HK
# 3. 近5日筹码分布(POC/Value Area)
python scripts/intraday/get_trade_stats.py 700.HK
```

### 工作流 12:入场前纪律检查(该不该买,先过军规)
```bash
# 1. 28条军规逐条检查:哪些"不买"被触发、哪些买点结构成立
python scripts/decision/check_entry_rules.py AAPL.US
# 2. 按个人风险参数收紧止损承受力/回看窗口
python scripts/decision/check_entry_rules.py AAPL.US --max-stop-pct 5 --lookback 40
# 3. 人工项确认后复跑(板块排名/止损史/熟悉度/盘前盘后/板块突破)
python scripts/decision/check_entry_rules.py AAPL.US --sector-top-decline no \
    --recent-stopout no --familiar yes --prepost-move no --sector-breakout yes
# 4. 与方向评分与事件风险仪表盘互补:军规定"能不能买",仪表盘看"偏多还是偏空"
python scripts/decision/analyze_buy_sell.py AAPL.US
```

## 与官方 skill 的关系

- **官方 `longbridge` 系列**(derivatives/fundamentals/market-data 等):prompt-only,基础查询
- **本 skill `longbridge-pro`**:加工增强,在原生数据上做 Greeks/HV/IV Rank/异动打分/资金流分析/简报等深度计算
- 两者可并存,原生查询仍可用官方 skill,深度分析用本 skill

## 文件布局

```
longbridge-pro/
├── SKILL.md
├── tests/                   # 单元测试(mock CLI,python -m unittest discover -s tests)
│   ├── fixtures.py                  # 真实 CLI 探测数据做夹具
│   ├── test_common_v04.py           # 38 个新封装函数测试
│   └── test_scripts_v04.py          # 39 个新脚本价值加工逻辑测试
├── references/
│   ├── capability-map.md      # 期权部分:Futu↔Longbridge 能力映射(含 C 档缺失)
│   ├── new-modules-map.md     # 各模块:CLI 字段映射 + 已知限制
│   └── calc-formulas.md       # 数学公式参考
└── scripts/
    ├── common.py              # 公共模块(CLI 封装/BS/HV/异动/资金流/估值/盘口等)
    ├── check_env.py           # 环境预检
    ├── quote/                 # ① 期权模块(17 脚本 + 6 个补充 + 港股涡轮)
    │   ├── ...                #   (见上方命令速查)
    │   ├── get_option_oi.py            # 补充:按行权价OI/P-C OI比率/OI墙(calc-index)
    │   ├── calc_gamma_profile.py       # 补充:聚合GEX剖面+插值Flip+核密度S/R(旗舰)
    │   ├── calc_expected_move.py      # 补充:隐含波动幅度(ATM straddle)
    │   ├── get_iv_term_structure.py   # 补充:IV 期限结构 + 事件溢价
    │   ├── calc_risk_reversal.py      # 补充:25Δ 风险逆转
    │   ├── calc_max_pain.py           # 补充:Max Pain(真实OI优先)
    │   └── get_warrant.py             # 补充:港股涡轮(list/quote/issuers)
    ├── market/                # ② 异动追踪 + 大盘环境 + 指数成分 + AH溢价
    │   ├── get_anomaly.py / get_top_movers.py / calc_anomaly_score.py
    │   ├── get_market_regime.py        # 大盘环境(VIX+宽基均线/盘前跳空+3星宏观)
    │   ├── get_constituent.py          # 指数/ETF 成分(板块轮动)
    │   └── get_ah_premium.py           # A/H 溢价(K线/分时+统计)
    ├── flow/                  # ③ 主力资金流
    │   ├── get_capital_flow.py / get_broker_holding.py / get_short_sale.py
    │   └── get_broker_queue.py         # 港股经纪商买卖队列(名称解析)
    ├── calendar/              # ④ 事件日历(7 个日历 + IPO 档案)
    │   ├── get_earnings_calendar.py / get_dividend_calendar.py
    │   ├── get_split_calendar.py / get_ipo_calendar.py
    │   ├── get_macro_calendar.py / get_closed_calendar.py
    │   ├── get_ipo_listings.py / get_ipo_detail.py
    ├── sentiment/             # ⑤ 市场情绪
    │   ├── get_market_temp.py / get_heat_rank.py / daily_briefing.py
    │   └── get_macro_data.py           # 宏观指标(发现+历史+高于/低于预期)
    ├── technical/             # ⑥ 技术面
    │   ├── indicators.py               # 指标数学库(纯函数,可复用)
    │   ├── calc_indicators.py          # 全套指标 + 信号检测
    │   ├── calc_technical_score.py     # 技术面综合评分(0-100)
    │   ├── calc_relative_strength.py   # 相对强度 + Beta(vs 大盘)
    │   └── run_quant_indicator.py      # 服务端 quant run(预设+交叉验证)
    ├── fundamental/           # ⑦ 基本面(4 原有 + 11 新增)
    │   ├── get_valuation_percentile.py / get_analyst_consensus.py
    │   ├── get_financial_health.py / get_dividend_quality.py
    │   ├── compare_stocks.py           # 多股对比+排名
    │   ├── get_business_segments.py    # 业务分部+集中度
    │   ├── get_industry_rank.py        # 行业排行+层级树
    │   ├── get_consensus.py            # 财务共识(超/逊预期)
    │   ├── get_corp_actions.py         # 公司行动事件流
    │   ├── get_operating.py            # 港股经营回顾
    │   ├── get_company_profile.py      # 公司档案+高管
    │   ├── get_insider_trades.py       # 内部人交易(信号)
    │   ├── get_institutional_holdings.py # 13F(排名/持仓/变动)
    │   ├── get_fund_holders.py         # 基金/ETF 持仓
    │   └── get_shareholders.py         # 机构股东+变动
    ├── intraday/              # ⑧ 日内微观
    │   ├── get_vwap_analysis.py        # VWAP 偏离 + 日内强弱
    │   ├── get_orderbook_pressure.py   # L2 盘口失衡 + 挂单墙
    │   ├── get_trade_flow.py           # 逐笔价格方向比 + 大单
    │   └── get_trade_stats.py          # 量价分布(POC/Value Area)
    ├── decision/              # ⑨ 买卖决策
    │   ├── analyze_buy_sell.py         # 方向、波动率相对定价与事件风险
    │   ├── backtest_signals.py         # 技术回测与仪表盘回放
    │   ├── signal_history.py           # 本地收盘快照和资金分位
    │   ├── signal_model.py             # 方向评分与训练期权重校准
    │   ├── check_entry_rules.py        # 入场纪律检查器(28条军规+风险定仓)
    │   └── scan_watchlist.py           # 自选股/持仓批量扫描器(--fast/--full)
    └── screener/              # ⑩ 选股器
        └── run_screener.py             # 预设策略/自定义条件/指标发现
```

## 错误处理

| 错误 | 原因 | 解决 |
|---|---|---|
| `找不到 longbridge CLI` | 未安装 | 从 longbridge.com 下载安装 |
| `Token 失效` | token 过期 | `longbridge auth login` |
| `无可用到期日` | 非美股或无期权 | 确认标的支持 OPRA 期权 |
| `历史 IV 数据不足` | iv_history 未积累 | 多次运行 get_iv_history.py |
| `chain 中无有效 IV` | 该行权价无成交 | 换流动性更好的到期日/行权价 |
| `无经纪商数据` | broker-holding 传了非港股 | 仅港股支持,确认 symbol 是 .HK |
| `无资金流数据` | 标的当日无交易 | 确认是交易日且标的有流动性 |
| `K 线数据不足` | 新股/退市/停牌 | 换 --count 更小或确认标的状态 |
| `无估值/评级数据` | 覆盖不足(小票/新股) | 该维度标 N/A；覆盖不足则无方向信号 |
| `无逐笔/盘口数据` | 休市时段 | 盘中运行,或接受最后快照 |
| `internal server error`(quant/navi) | Navi 路径服务端故障 | 用 pine(脚本默认已切换);指标值经 pretty 表解析 |
| `无 A/H 溢价数据` | 非 A+H 两地上市 | 用 939.HK/1398.HK 等双市场标的 |
| `无涡轮数据` | 非港股或无发行 | 确认是港股且发行过涡轮 |
| `code 不存在`(macrodata) | 用了文档示例代码 | 先 `get_macro_data.py --keyword` 拿真实 code |
