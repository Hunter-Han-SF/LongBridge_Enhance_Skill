# 新增模块 CLI 字段映射 & 已知限制

本文档记录各增强模块(异动/资金流/日历/情绪/技术面/基本面/日内微观/决策)对 Longbridge CLI 的
封装细节、字段映射和实测限制。对标 [capability-map.md](capability-map.md)(期权部分)。

本文包含历史 CLI 样例，字段可能随版本及行情权限变化。参考 [0.6.0 审计记录](../docs/audit-fixes-2026-11-03.md) 和 [0.7.2 数据质量与验证记录](../docs/fixes-2026-12-12-v072.md)。

---

## 模块⑥ 技术面(本地计算,无新增 CLI 命令)

数据源:`kline --period day --adjust forward`(前复权,避免除权跳空污染均线)。
全部指标本地实现(`scripts/technical/indicators.py`,纯函数):
SMA/EMA/MACD(12,26,9)/RSI(Wilder)/KDJ(9,3,3)/BOLL(20,2,总体标准差)/ATR(Wilder)/
OBV(20期回归斜率)/MFI/量比/ROC/Williams %R/CCI/唐奇安/52周位置/最大回撤/Beta。

实现约定:
- EMA 种子 = 前 n 个的 SMA;KDJ 种子 K=D=50;BOLL 用总体方差(ddof=0)
- Beta 基于与基准按真实市场日期对齐后的日收益(US 默认 SPY / HK 2800 / A股 510300)；缺日期拒绝对齐，Beta=0保留。
- `latest_bar_valid=false` 时暂停指标和评分。`as_of`、`latest_bar_date`、`bars_received` 和 `dropped_bars` 说明计算日期和剔除范围。缺少完整 252 根日 K 时，保留 `position_actual`，暂停 52 周信号。
- 量比基准为之前5根(不含当日)，缺量不会制造缩量；唐奇安突破阈值只含前20根。
- 当日未收盘的 K 线(0.6.3):常规时段内 `kline --period day` 会带上当日未完成的 bar
  (实测 2026-11-24 TSLA 09:31 ET 的成交量 214 万,约为全天的 4.5%)。其成交量视为未定:
  量比不计算(JSON `volume_ratio: null`、`intraday_bar: true`),OBV / MFI 用已收盘的 K 线,
  盘中 `score_basis` 为 95，52 周窗口不足时再减 10。脚本不外推全天成交量。
  0.6.3 之前半天的量直接算量比,一律判成「缩量」(同一份实盘数据 0700.HK 11:00 HKT:
  修复前量比 0.23、MFI 11.7;修复后量比不可得、MFI 24.3 截至上一根收盘)。
- 单元测试:单边涨跌边界值、Wilder RSI 对称序列=50、BOLL 与 statistics.pstdev 一致、
  Beta(2×市场)=2 等约束全部通过

---

## 模块⑦ 基本面

### `valuation` — 估值分析(5年历史 + 同行)

接口返回 `overview`、`history`、`layouts`、`peers` 和 `stocks`。

- 当前倍数优先取 `overview.metrics.<指标>.metric`，如 `22.90x`。2026-12-11 的实测中，`overview.metrics.pe.circle` 为股价。兼容旧响应时，仅在 `metric` 缺省时使用 `history.metrics.<指标>.circle`。
- `history.metrics.<指标>.list` 提供 `timestamp` 和 `value`。本次三只美股均返回 60 个月度样本。按实际正数样本计算分位和中位数。
- `peers.pe.list` 提供同行预览，标的优先按 `symbol` 识别，兼容 `counter_id`。全行业排名和中位数取 `industry-valuation dist`。

⚠️ 美股常见只有 `pe` 一个 metric;部分标的才有 pb/ps。分位脚本按实际返回的 metric 处理。

### `institution-rating` — 机构评级

- `analyst.evaluate`: `{buy, over, hold, under, sell, no_opinion, total}`
  (over/under = 跑赢/跑输;buy+over 视为看多,sell+under 视为看空)
- `analyst.target`: `{highest_price, lowest_price, prev_close}`(无中值,需自算)
- `analyst.industry_name/industry_rank/industry_total`:行业归属与排名

### `forecast-eps` — EPS 预测

`items[]: {forecast_eps_mean/highest/lowest/median, forecast_start_date/end_date(Unix秒),
institution_up/down/total}`。分歧度 = (highest-lowest)/mean。

### `financial-report` — 三大报表

`list.{IS,BS,CF}.indicators[].accounts[]`,每个 account:
`{name(中文名), ranking_code(不总存在), ratio, values[]}`;
`values[]` **最新期在前**:`{period:"Q3 2026", year, fp_end, value, yoy}`。

精确匹配中英文科目。`Gross Profit Margin` 对应毛利率，`Liabilities(USD)` 对应总负债，`Current Liabilities` 不计入总负债。负债率和自由现金流与净利润比率核对报告期、年份、报告类型、`fp_end` 和币种。名称后缀和币种字段冲突时暂停该项计算。两侧均未标币种时保留同源计算，不执行汇率换算。
实测可用科目:每股收益/ROE/营业收入/净利润/毛利率/净利率/总资产/总负债/权益乘数/
每股净资产/净债务/经营现金流/自由现金流/资本支出。

### `dividend` — 分红历史

`list[]: {desc:"每股派息 0.27 USD", ex_date:"2026.08.10"(点分格式), record_date, payment_date}`。
优先取结构化金额和币种，兼容 desc 中 `0.27 USD` 与 `USD 0.27/share`。TTM 以市场估值日为锚，按除息日期排除未来记录；年度增长只比较最近两个已结束自然年的已收到记录，且两年均有可比币种；不据此证明数据源已收齐记录。币种不一致或未知时不直接计算相对现价的股息率。

---

## 模块⑧ 日内微观

### `intraday` — 分钟线(自带 VWAP)

支持分钟记录列表及 `timeshares` 对象。`--date` 接受 `YYYYMMDD` 或 `YYYY-MM-DD`。按市场当地日期核对并按分钟去重。指定日期无可用分时末值时，使用同日 `kline history --period 1m` 的累计成交额与成交量重算，输出 `source=kline_history_1m`。

- `coverage_pct` 统计价格与均价的有效配对比例。`time_coverage_pct` 按美股常规时段应有的分钟数计算，含半日市和盘中进度。
- `volume_coverage_pct` 将分钟成交量之和除以同日未复权日线量。`--session all` 不与常规日线对账。缺少分母或分钟成交量时该字段为空。

### `depth` — L2 盘口

`{asks:[{position, price, volume, order_num}], bids:[...]}`,CLI 说明为最多 10 档。

⚠️ **档位随行情权限而变**(2026-11-24/25 实测):美股默认行情为 LV1,只有买一/卖一各 1 档
(AAPL、TSLA、SPY、NVDA 均如此,`order_num` 为 0),多档需美股 LV2 行情卡;港股 LV2 为 10 档。
只有买卖一时,「最大挂单墙」恒等于买一/卖一,失衡率只是这两档挂量的对比——
`get_orderbook_pressure.py` 在买卖两侧不足 5 档时(JSON `depth_sufficient: false`)不给失衡
结论、挂单墙和加权中枢,只保留价差与可见挂量。0.6.3 之前把「1 档」归因于休市快照,
并照常给出「买盘/卖盘显著占优」的结论。

### `trades` — 逐笔成交

`[{direction: "Up"|"Down", price, time, volume}]`,**最新在前**(`--count ≤1000`)。
Up/Down 表示相对前笔成交价的涨跌方向，仅用于估计成交压力，不证明真实主买/主卖。脚本按可解析时间排序，最近30笔不称尾盘；输出未分类比例，大单阈值按股数。

---

## 关键认知:CLI 是扁平命令

Longbridge 文档用 REST 路径(如 `/docs/cli/market-data/anomaly.md`),但 **CLI 实际是扁平命令**
(直接 `longbridge anomaly`,不是 `longbridge market-data anomaly`)。本文档统一用真实 CLI 命令名。

所有命令通用选项:`--format json` / `--schema`(查返回字段) / `--lang zh-CN|en` / `-v`(verbose)。

---

## 模块② 异动追踪

### `anomaly` — 异动信号

```bash
longbridge anomaly --market <HK|US|CN|SG> [--symbol <SYM>] [--count N]
```

返回结构:
```
{all_off: bool, changes: [...]}
```

| 字段 | 含义 | 实测值示例 |
|---|---|---|
| `alert_name` | 异动类型(中文) | 大笔买入/大笔卖出/封涨停/竞价异动 |
| `alert_type` | 类型编号 | 5=大笔买入, 6=大笔卖出, 11=波动异动, 13=竞价, 27/28=封涨跌停 |
| `emotion` | 情绪方向 | **1=利多, 2=利空** |
| `counter_id` | 标的内部 ID | `ST/US/DASH`(用 `counter_id_to_symbol()` 转) |
| `name` | 标的中文名 | Doordash |
| `change_values` | 异动描述 | `["800 股"]` |
| `alert_time` | Unix 时间戳(秒) | 1786132199 |
| `all_off` | 全市场无信号标记 | true 时 changes 为空 |

### `top-movers` — 涨跌异动榜(含新闻)

```bash
longbridge top-movers [--market <M>] [--sort hot|time|change] [--count N]
```

返回结构:
```
{events: [...], next_params, updated_at}
```

| 字段 | 含义 | 说明 |
|---|---|---|
| `events[].alert_reason` | 异动原因 | "波动超 20 日均值" |
| `events[].stock` | **标的信息(注意:不在顶层 counter_id)** | {symbol, name, last_done, change, ...} |
| `events[].post` | 关联新闻对象 | `desc_locale.original` 是中文摘要 |

⚠️ **关键坑**:`top-movers` 的标的信息在 `event.stock` 里(含 `symbol/name/last_done/change`),
**不是** `event.counter_id`(此字段不存在)。`post.counter_ids` 是相关标的列表。

---

## 模块③ 主力资金流

### `capital` — 资金分布 / 分钟流

```bash
longbridge capital <SYMBOL>           # 快照
longbridge capital <SYMBOL> --flow    # 分钟级时序
```

**快照**返回:
```
{capital_in: {large, medium, small}, capital_out: {large, medium, small}, symbol, timestamp}
```
**口径需按实际 CLI 版本核实**：历史样本推断与接口文档对单位及累计/增量的定义存在冲突，不能将一次合理性对比当成通用契约。
- 默认保留来源值，`amount_unit=source_unit`、`unit_verified=false`，不再静默乘 10000。
- 核实后可配置环境变量 `LBR_CAPITAL_SCALE` 为转换到当地货币的正倍率；`unit_source=operator_config` 仅表示操作者已指定，不是程序已验证接口。
- `LBR_CAPITAL_FLOW_MODE` 可设 `cumulative` 或 `incremental`；未设置为 `unknown`，不计算累计额或分钟峰值。
- 累计模式只对严格相邻60秒观测产生 `minute_delta`；较长间隔通过 `interval_delta`/`interval_seconds` 保留，首点、缺值及无可信时间不能当作一分钟增量。
- 增量模式将原值当作该分钟增量，`observed_sum` 仅为已收到样本合计，不冒充全天总额。
- 快照缺失分项保留 `None`，全部分项有效时才计算总净额。

### `broker-holding` — 港股经纪商持仓 ⚠️仅HK

```bash
longbridge broker-holding <SYM> [--period rct_1|5|20|60]   # top10 买卖
longbridge broker-holding detail <SYM>                      # 全量明细
longbridge broker-holding daily <SYM> --broker <ID>         # 单经纪商历史
```

**top 模式**:`{buy: [{name, parti_number, chg, strong}], sell: [...], updated_at}`
- `chg`: 该周期持仓变动股数(正=增持,负=减持)
- `parti_number`: 经纪商稳定 ID(如 `B01274`=摩根士丹利,`A00004`=港股通深)

**detail 模式**:`{list: [{name, parti_number, strong, ratio: {value, chg_1, chg_5, chg_20, chg_60}}]}`
- `ratio.value`: 占流通股比例(%),各 chg_N 是近 N 日变动

### `short-trades` / `short-positions` — 沽空数据

⚠️ **US / HK 字段不同**,本 skill 按 `nus_amount`(US)vs `balance`(HK)存在性自动识别市场。

| 命令 | 美股字段(FINRA) | 港股字段(HKEX) |
|---|---|---|
| `short-trades` | nus_amount, ny_amount, total_amount, rate, close | amount, balance, total_amount, rate, close |
| `short-positions` | **current_shares_short**, days_to_cover, rate, close | amount, balance, cost, rate, close |

⚠️ **字段名陷阱**:`short-positions` 美股文档说 `short_interest`,**实际返回字段是 `current_shares_short`**。
- US `days_to_cover` ≥5 提示逼空风险
- HK `cost` 是平均沽空成本价
- **两个市场 `rate` 的含义不同**(0.6.3):实测美股 `rate = (nus_amount + ny_amount) / total_amount`,
  是 FINRA 每日空头成交报告里带空头标记的成交量占比,包含做市商对冲和提供流动性的空头成交,
  各股常态水平不同(2026-11 实测 MSFT 23%~31%、GOOG 17%~29%、XOM 41%~49%,JNJ 八个交易日
  里 18%~61%),高低不代表看空情绪。`get_short_sale.py` 对美股只报数值、与此前均值比较
  (偏离 20% 以上才记高/低;JSON `ratio_basis`、每行 `prior_mean_rate`),港股才按
  40% / 25% / 10% 分档;仪表盘资金面对美股空头成交占比只展示、不计分。美股空头持仓看
  `short-positions`(FINRA 双周 short interest、`days_to_cover`)。实测 AAPL、JNJ 的
  `ny_amount` 均为 0

---

## 模块④ 事件日历

### `finance-calendar` — 子命令式

```bash
longbridge finance-calendar <report|dividend|split|ipo|macrodata|closed> \
  [--market M] [--symbol SYM] [--filter watchlist|positions] \
  [--start DATE] [--end DATE] [--count N]
```

返回结构(所有子命令一致):
```
{date, list: [{date, count, infos: [...]}], next_date, result}
```

`infos[]` 关键字段:
| 字段 | 含义 |
|---|---|
| `counter_id` / `counter_name` | 标的 |
| `date` / `date_type` | 事件时间 + "盘前"/"盘后" + 时区 |
| `content` | 人类可读摘要 |
| `data_kv[]` | **结构化数据**:`{type, value, value_raw}`,value_raw 空=待公布 |
| `ext` | 分类扩展(report 有 industry,dividend 有 dividend_amount/payment_date 等) |

**report 的 data_kv.type**:`estimate_eps` / `actual_eps` / `estimate_revenue` / `actual_revenue`
**dividend 的 ext**:`dividend_amount` / `dividend_type`(regular/special) / `payment_date` / `record_date`

⚠️ **日历锚定日期**:默认返回的 `date` 是 API 的参考锚点(可能是历史日期),
需用 `--start/--end` 拉目标范围。

---

## 模块⑤ 市场情绪

### `market-temp` — 温度指数

```bash
longbridge market-temp <HK|US|CN|SG>              # 快照
longbridge market-temp <M> --history [--start --end]  # 时序
```

⚠️ **返回是键值对数组**,不是普通对象:
```
[{field: "Temperature", value: "72"}, {field: "Valuation", value: "82"}, ...]
```
本 skill 的 `get_market_temp()` 把它展平成 `{temperature, valuation, sentiment, description}`。

### `rank` — 热度榜(两步式)

```bash
longbridge rank [--market M]                    # 第一步:列 tab(key 列表)
longbridge rank --key <KEY> [--count N]         # 第二步:拉具体榜
```

**tab 列表**:`[{key, market, name}]`,如 `{key: "hot_all-us", name: "总热度"}`
- 可用 tab:hot_all / hot_up / trade_heat / discuss_heat / watchlist_heat × {us,hk,cn,sg}

**具体榜**:`{bmp, updated_at, lists: [...]}`
- `lists[]` 是**完整 quote+heat 对象**,字段极多(symbol/name/last_done/chg/inflow/balance/volume_rate/five_day_chg 等)
- ⚠️ 无独立 heat `score` 字段,排名由数组顺序隐含

---

## 模块①扩展 期权现货联动

### 关键突破:按行权价的真实 OI(calc-index)

chain 本身仍无按行权价的 OI,但实测 **`calc-index` 可按单个期权合约查询 OI 与原生 Greeks**:

```bash
longbridge calc-index MSFT260821C485000.US --fields oi,iv,delta,gamma,theta,vega,rho --format json
# → {symbol, oi:"3741", iv:"22.40%", delta:"0.479", gamma:"0.046", theta:"-0.054", vega:"0.154", rho:"0.014", strike, exp, last_done}
```

要点(实测 2026-08,CLI 0.26.0):
- **合约代码格式与 OCC 不同**:行权价×1000 后**不补零**(`C485000`,OCC 是 `C00485000`),
  尾缀 `.US`。`common.build_lbr_option_symbol()` 已封装
- **支持一次传多个合约**(实测 ≥6 个),不存在的合约静默跳过(返回行数变少)
- **iv 是百分比字符串**("22.40%"),`get_option_contract_metrics()` 已归一化为小数

从 0.7.1 起，`get_chain_oi()` 默认查询所选到期日的所有标准行权价，每批最多 10 份合约。限定 `near_atm_pct` 或 `max_strikes` 时，`truncated` 标明是否省略档位，`oi_coverage_pct` 的分母仍为全链合约数。相同批次及字段复用短时缓存，`LBR_CACHE_TTL=0` 可关闭。

Max Pain、单到期日 GEX 与 Put/Call Wall 的 `weight_mode` 标明权重来源。成交量代理要求每档标准合约的 Call 和 Put 成交量均有效且全链有成交。缺失与零值分开处理。

- **get_option_oi.py**:按行权价 OI 表 + P/C OI 比率(存量口径)+ OI 墙
- **calc_max_pain.py**:真实 OI 加权
- **calc_gex.py**:OI 加权 + 优先合约 IV / chain IV 按 BS 重算 gamma(服务端 calc-index 的 gamma 仅 3 位小数,仅在无 IV 时作兜底)
- **get_put_call_wall.py**:OI 墙(约定:Call Wall 只在 ≥现价、Put Wall 只在 ≤现价 中找)
- **get_option_quote.py**:原生 Greeks 优先(greeks_source="native"),BS 回退,附带 OI

Gamma Profile 方法论(calc_gamma_profile.py,2026-08-20):
- **跨到期日聚合**:窗口内(默认60天)所有到期日的 (strike, IV, OI, T) 腿求和;
  sticky-strike 近似(IV 固定当前值),gamma 随假设价位用 BS 重算
- **Flip 插值**:±range 网格算 GEX(S),符号变化处线性插值,取离现价最近者;
  无过零时自动扩域(×1.5、上限0.40),扩域同步外扩行权价采样窗(±range×1.25,至少+5%)与每链档位上限(±20%→60 档、±30%→90 档、±40%→120 档,可用 `--max-strikes` 覆盖),截断导致扫描边缘覆盖不足时告警;单链翻转点同样升级(calc_gex.py 的
  `_find_flip_profile`),旧启发式已弃用
- **细粒度 S/R**:call/put OI 高斯核密度(带宽=行权价间距)局部极大值 + 抛物线
  插值 → 非整数价位;注意与第三方的"隐含波动分位 S/R"定义不同(我们=OI 密度墙)
- 实测:1DTE 深度价内 Call 重仓的链(如 MSFT 08-21)可能全区间无过零 —— 这是
  数学正确的结果(1DTE gamma 极度局域化),旧启发式在此类链上会给假翻转点

历史第三方快照对照使用过不同交易日或到期日，不能据此验证当前算法精度；旧的百分比差异不作为验收证据。当前回归以可构造的 GEX 符号、过零方向、赔付闭式结果为准，真实行情契约仍需版本固定后另行对账。

### chain 无按行权价的 OI(旧限制,已由 calc-index 解决)

`longbridge option chain <SYM> --date <DATE>` 返回字段:
```
strike, call_iv, put_iv, call_last, put_last, call_vol, put_vol, standard
```

⚠️ chain 本身只有成交量(call_vol/put_vol),`option volume daily` 只有全市场汇总 OI。
**此限制已由 calc-index 按合约查询解决**(见上节);Wall/GEX/MaxPain 现为真实 OI 口径,
成交量仅作 calc-index 不可用时的回退(脚本输出标注 weight_mode)。

### GEX 计算约定(v0.3.2 起真实 OI 口径)

每 strike 的 GEX:
```
call_gex = gamma_call × call_oi × 100 × S² × 0.01    (正)
put_gex  = -gamma_put × put_oi × 100 × S² × 0.01     (假设负仓位方向)
net_gex(K) = call_gex + put_gex
```
(gamma 优先用合约 IV / chain IV 按 BS 重算,服务端 3 位小数原生值仅作无 IV 兜底;OI 不可用时回退 call_vol/put_vol 并标注)
跨到期日聚合剖面与插值 Flip 见 calc_gamma_profile.py(公式见 calc-formulas.md §11)。
- Call 正 / Put 负是代理仓位假设；OI 不包含做市商净头寸，不能据此断定真实对冲行为。
- 当前状态直接使用当前 net_gex 的符号；过零需两侧异号，排除相切与零尾部。
- Gamma 翻转点:在该模型和采样域内 net_gex 跨越零的插值价位，非价格预测。

---

## 通用注意事项

1. **所有数值字段都是字符串**:CLI 返回的数字都是 quote-wrapped,`normalize_records()` / `to_float()` 处理
2. **timestamp 是 Unix 秒(UTC 字符串)**:用 `datetime.fromtimestamp(n, tz=timezone.utc)` 转
3. **broker-holding 仅港股**:美股调用会返回空,脚本会优雅报错
4. **short 数据 US/HK 字段不同**:按 `nus_amount` 存在与否自动识别
5. **finance-calendar 锚定日期行为**:
   - 不传参数 → 返回 API 内部锚点(通常是最近一个有事件的日期)
   - 传 `--symbol` 单标的过滤 → 默认返回该标的**最近一次已发布**财报(历史),不返回未来待发布
   - 传 `--start/--end` → 按范围过滤,但单标的+start 组合可能返回空(实测)
   - 建议:查个股最近财报时不传 start;查全市场某段时间事件时传 start/end
6. **market-temp 是键值对数组**:返回 `[{field, value}, ...]`,不是普通对象,`get_market_temp()` 已展平
7. **rank 两步式**:先列 key 再拉榜,不能直接拉
8. **quote 的涨跌幅字段名**:实测是 `change_percentage`(百分比形式,"0.29"=0.29%),**不是** `change_pct`/`chg`/`change1m`
9. **auth 误判规避**:`_looks_like_auth_error()` 用带上下文的短语匹配,避免数据值里的 "401"(如 `turnover:"30617440165"`)、合法字段 `"status":"Normal"` 等被误判为 token 失效;且**仅在 CLI 报错(非零退出码)或输出整体不是 JSON 时才检测**,成功返回的数据内容(如新闻标题含 "access denied")不会触发
10. **"invalid" 包含子串 "valid"**:所有基于子串的 valid/invalid 判断(auth status、Token Status)必须**先判失效信号**再判 valid,否则失效 token 会被误判为有效
11. **期权到期日列表含过期日期**:chain 返回的到期日列表头部会带最近已到期的合约,`get_option_expirations()` 已按标的市场日期过滤过期日期，并按标准美股纽约16:00规则排除当天已结束的合约(默认取 `expirations[0]` 的脚本依赖此行为)
12. **时间戳按 UTC 解析**:anomaly/capital --flow/trades/short-trades/option volume daily 的时间戳均按 UTC 转换,输出已标注(UTC 后缀或 `date_utc`/`alert_time UTC`;无时区来源注明未标明时区),与市场当地时间可能不同

## 计算正确性验证

以下列出离线校验方法；数值容差适用于测试样本，不是对所有参数的全域误差保证：

| 计算 | 验证方法 | 误差 |
|---|---|---|
| Black-Scholes 定价 | Put-Call Parity: C - P = S - K·e^(-rT) | < 3e-10 |
| BS Greeks | Gamma/Vega 的 Call=Put 对称性;Delta(Call) - Delta(Put) = 1 | 精确(浮点极限) |
| 历史波动率 HV | 与 `statistics.stdev(ln returns)` 对比 | < 1e-17 |
| IV Rank/Percentile | 恒定30日同口径序列；Percentile历史分母排除本次观测 | 见 calc-formulas.md |

以下为**近似值**(数据源限制,非计算错误,脚本输出已标注):

| 计算 | 近似原因 | 备注 |
|---|---|---|
| Put/Call Wall / GEX / Max Pain | 使用可用 OI(calc-index)，成交量仅回退 | GEX 仓位方向是假设；密度峰与最低赔付点不保证实际价格行为 |
| 异动综合打分 | 权重(异动40/资金30/涨跌20/榜10)与阈值为设计选择 | 可按需调整 |
| IV 急降样例 | 只比较相邻自然日的恒定30日 IV；未与财报事件建立对应 | 不作为历史财报效应，跨周末/节假日跳过 |

---

# v0.4.0 新增模块字段映射(实测 2026-08-21,CLI 0.26.0;quant 修复复核于 0.27.1)

对应 common.py 的 v0.4.0 封装段与 25 个新脚本。单测见 `tests/`(夹具即本节真实输出)。

## 模块⑩ 选股器(screener)

```bash
longbridge screener strategies                 # [{id, name, type('platform')}]
longbridge screener run <ID>                   # {items: [...]}
longbridge screener filter KEY:MIN:MAX ... --market HK
longbridge screener indicators                 # [{id, key, name, unit, min, max}]
```

- `run`/`filter` 的 items: `{symbol, name, industry, marketcap, pettm, pbmrq,
  prevchg, prevclose, salesgrowthyoy}`(空值是**空字符串**,不是 null)
- 常用 key(实测 25+):marketcap/circulating_marketcap/assets/liabilities/la/leverage/
  bpsmrq/bpsgrowthyoy/sales/netincome/epsttm/roe/netmargin/roa/asset_turnover/
  netincomegrowthyoy/salesgrowthyoy/epsgrowthyoy/assetgrowthyoy/divyld/dpseps/
  fiveyearavgdps;维度 key:market/industry/tag
- `prevchg` 直接是百分数(16.25=+16.25%),与 industry-rank 的分数形式不同

## 模块①补充:港股涡轮(warrant,仅HK)

| 命令 | 返回 | 坑 |
|---|---|---|
| `warrant 700.HK` | `[{symbol, name, type, expiry, last, leverage_ratio}]` | **list 的 type 不可信**(实测 61304 标 Call,quote 却返回 Bear;700.HK 712 条几乎全 Call) |
| `warrant quote <SYM...>` | `[{symbol, type, expiry, last, prev_close, implied_vol}]` | **type 词汇混用**:'Call'/'Bull'=认购,'Bear'/'Put'=认沽(同一命令两种都见过);implied_vol 常见 0.000(无数据) |
| `warrant issuers` | `[{id, name_cn, name_en}]` | — |

`get_warrant.py` 的方向判断以 quote 为准(`--enrich` 批量补全,每批 10 只)。

## 模块③补充:经纪商队列(brokers / participants,仅HK)

- `brokers 700.HK` → `{asks/bids: [{position, broker_ids: [int]}]}`
  ⚠️ **无价格字段**(position=1 即卖一/买一,价格需用 depth 对齐)
- `participants` → `[{broker_id, name_cn, name_en}]`
  ⚠️ broker_id 是**字符串**,且有多值条目 `'7707, 7708, 7709'`(需拆分登记);
  `get_participants()` 已拆分为逐 id 行

## 模块④补充:日历新类别 + IPO

finance-calendar 六类别同构(`{date, list:[{date, count, infos[]}]}`):
- `split`: infos[].content 为"5 股合并为 1 股"中文(脚本正则解析比例)
- `ipo`: 与 `ipo` 命令的 calendar 子命令数据同源
- `macrodata`: data_kv 的 type= previous/estimate/actual
- `closed`: ext.holiday_date/holiday_type(full_day/half_day)

`ipo` 命令(阶段列表/详情):
- `ipo subscriptions|wait-listing|listed` → `{hk: [...], us: [...]}` 双市场合并返回;
  `us-*` 变体只含 us 键
- 条目: `{symbol, name, description, ipo_date(Unix秒), issue_price, currency,
  mart_begin/mart_end(暗盘RFC3339), result_date, sub_state, tags, win_qty}`
- `ipo detail <SYM>` → `{profile: {hk: {industry, investors:[基石], issue_price,
  prospectus, profile}}, holdings: {ipo_max_purchase, finance_fee_rate},
  eligibility: {can_subscribe}}`
  ⚠️ profile 里的日期字段是 Unix 秒原始值(mart_begin 等),展示时需自行转换

## 模块⑤补充:宏观指标(macrodata)

- 列表: `macrodata [--keyword] [--country]` → `{count, has_more, limit,
  list: [{indicator_code, name, country, importance('1'-'3'), periodicity, describe}]}`
- 历史: `macrodata <CODE>` → `{count, data: [{period, actual_value,
  forecast_value, previous_value, release_at(Unix秒), unit}]}`
- ⚠️ **文档示例 code 'US00175' 已失效**(报 not found),真实 code 是纯数字如 '30771936',
  必须从列表模式拿
- `finance-calendar macrodata`(按日期)与 `macrodata <CODE>`(按指标)是同一数据的两个维度

## 模块⑥补充:quant run(pine 可用,navi 服务端故障)

- 语法(PineScript):`indicator("标题","副题",precision=N)` / `strategy("名")`;
  `x1=input(20,"fast")`;`ta.ema(close,n)`/`ta.rsi(close,n)`/`[a,b,c]=ta.macd(close,12,26,9)`;
  `plot(序列,"名")`;回测用 `ta.crossover/crossunder` + `strategy.entry/close`
- **实测(2026-08-21,CLI 0.27.1)**:
  - navi 路径:internal server error(官方文档 Navi 原版示例同样失败)→ 不要用
  - pine 路径:正常
  - **JSON 模式缺口**:events_json 只含 K 线(barStart/barEnd)+sessionInfo,
    **不含 plot 序列值**;chart_json 为空串,indicator 的 report_json 为 "null"
  - 指标值取法:pretty 输出有 Series 表(名称/Bars/First/Last/Min/Max+sparkline),
    `run_quant_indicator.py` 以 `fmt=raw` 抓取并解析(ANSI 剥离 + 按 │ 分列)
  - 回测取法:JSON 模式的 report_json 是嵌套 JSON 字符串,
    含 config(initialCapital/commission)+ performanceAll(netProfit/maxDrawdown/
    sharpeRatio/profitFactor/winRate/numberOfWining/LosingTrades/buyHoldReturn...)
- `--input '[14]'` 覆盖 input.*() 默认值;`--language pine` 必须显式传(默认 navi 会 500)
- `--cross-check` 在 JSON 与文本均明确返回跳过原因：当前服务端摘要不能证明与本地数据的周期、bar时间、复权和预热窗口一致。旧的单次近似值记录不作为当前验证证据。历史请求默认 start 从 end 向前推算；外部 Pine 文件按内容识别 strategy。

## 模块⑦补充:基本面新命令

| 命令 | 返回结构 | 要点 |
|---|---|---|
| `compare A B --currency` | `{list: [{counter_id, pe, pb, ps, roe, roa, net_margin, div_yld, market_value, history:[{date,pe,pb,ps}], ...}]}` | ≤5 只;单只自动对比同行;脚本做组内排名(估值低好/质量高好) |
| `business-segments` | `{bus_ids, business: [{id, name, percent, value, yoy}]}` | value 是当地货币原始值;脚本算 CR1/CR2 |
| `industry-rank --market` | `{items: [{name, lists: [{counter_id(BK/US/INxxx), chg, leading_ticker, leading_chg, ...}]}]}` | ⚠️ **chg 是分数**(0.1544=+15.44%,与 pretty 输出对照确认);BK id 在 lists[].counter_id |
| `industry-peers <BK_ID>` | `{chain: {name, level, stock_num, next:[子行业]}, top: {name}}` | BK id 来自 industry-rank |
| `industry-valuation dist <SYM>` | `{pe/pb/ps: {value, median, high, low, rank_index, rank_total, ranking(0-1)}}` | ranking>0.7=行业内偏贵;部分标的只有 pe;getter 按实际 metric 处理 |
| `consensus` | `{currency, list: [{period_text('Q2 2027'), fiscal_year, fiscal_period, details: [{key, name, estimate, actual, is_released}]}]}` | 报告期标签在 period_text;脚本算超/逊预期 |
| `corp-action` | `{items: [{action('DividendExDate'), act_type, act_desc, date('20260813'), date_type, date_zone}]}` | date 是 YYYYMMDD 无分隔符 |
| `operating`(仅HK) | `{list: [{financial: {currency, indicators: [{indicator_name, indicator_value('4589 亿'), yoy}]}}]}` | 指标值是带单位的中文串 |
| `company` | 扁平 dict(company_name/founded/employees/address/manager/...) | 大多数字段按标的覆盖度可能为空 |
| `executive` | `{professional_list: [{professionals: [{name, title, biography}]}]}` | biography 是长文 |

## 模块⑦信号源(内部人/机构)

| 命令 | 返回结构 | 要点 |
|---|---|---|
| `insider-trades`(仅US) | `[{owner, title, date, filing_date, type('EXERCISE'/'SELL'...), code('A'/'D'/'M'), shares, price, value, shares_after}]` | 数值字段已是原生数值(非字符串);代码优先：P/S 为普通买卖，A/M/D 为授予/行权转换/向发行人处置；无代码才回退到明确 type |
| `investors` | `[{cik, name, aum_usd, rank, period}]` | ⚠️ **cik 必须保留字符串**(前导零有意义);`get_investor_rankings()` 已特殊处理(绕过数值化) |
| `investors <CIK>` | `{cik, firm, filing_date, holdings: [{cusip, name, shares, value_usd, weight_pct}]}` | cusip 含字母不会数值化 |
| `investors changes <CIK>` | `{added, changes: [{action(NEW/ADDED/REDUCED/EXITED), shares, prev_shares, delta_usd, delta_pct}]}` | delta_pct 新建时是字符串 'NEW' |
| `fund-holder` | `{lists: [{counter_id, code, name, position_ratio, report_date}]}` | position_ratio=占基金净值% |
| `shareholder` | `{shareholder_list: [{shareholder_name, percent_of_shares, shares_changed, report_date, stocks:[{code, chg}]}]}` | shares_changed 正=增持;⚠️ 个别条目 shareholder_name 为空 |

## 模块②/⑧补充:成分股 / 量价分布 / AH溢价

- `constituent HSI.HK --sort inflow` → `{rise_num, fall_num, flat_num, stocks: [...]}`
  - ⚠️ **chg 是分数**(0.0731=+7.31%,由 28.18→30.24 验证)
  - ⚠️ HSI 的 rise/fall/flat 实测全 0(不回填),美股指数需前缀点(.SPX.US)
  - 美股 ETF 默认 SEC N-PORT 全持仓(--limit 0 全量)
- `trade-stats 700.HK` → `{statistics: {avgprice, preclose, buy, sell, neutral,
  total_amount, trades_count, trade_date[]}, trades: [{price, buy_amount,
  sell_amount, neutral_amount}]}`(近5日)
  - Volume Profile 口径:vol(K) = buy+sell+neutral;POC=最大量价位;
    Value Area 从 POC 向更厚一侧贪心扩展至 70%
  - ⚠️ 服务端 `trades` 最多返回 50 个高价位档，美股按 `$0.01` 分档通常仅覆盖 5 日总成交 `<1%`（0.6.5 起覆盖低于 80% 时置空 `poc`/`vah`/`val` 并不下结论，主动买/卖量比优先采用 `statistics` 全样本）
- `ah-premium 939.HK [--kline-type]` / `ah-premium intraday` → `{klines: [{ahpremium_rate,
  aprice, hprice, currency_rate, timestamp}]}`
  - **ahpremium_rate<0 = H股折价**(如 -0.266 = H 比 A 便宜 26.6%)
  - 仅 A+H 双市场标的;非双市场返回空 klines

## 模块⑨ 收盘信号、评分与回测（0.8.0）

| 数据 | 来源与限制 | 输出 |
| --- | --- | --- |
| 方向 | 五类方向因子 | `factor_scores`、`directional_score`、`directional_signal` |
| 数据质量 | 覆盖和缺项 | `coverage_pct`、`data_quality.level`、`data_quality.warnings` |
| 资金 | 大单流入和流出 | `capital_flow.ratio`、`samples`、`percentile`、`basis` |
| 波动率 | ATM IV 与同期限 HV | `volatility_score`、`volatility.iv_hv_ratio` |
| 风险扣分 | 财报与大盘 | `event_risk_score`、`applied_penalty` |
| 综合信号 | 方向分减去实际扣分 | `composite_score`、`signal` |
| 校准 | 训练期因子与随后标的收益的分组相关性 | `calibration`、模型文件内的 `valid_from` 和 `profiles` |

`analyze_buy_sell.py` 与 `scan_watchlist.py --full` 可用 `--record` 保留当天收盘观测。
`signal_history.py` 按股票和交易日去重，`signal_model.py` 负责共用的方向分及权重选择。
完整扫描的 `score_quality` 对应单票的 `data_quality`，`dashboard_error_count` 与扫描失败数分别统计。

`backtest_signals.py` 默认从 `kline --period day --adjust forward` 逐日复算技术分。
`--mode dashboard` 读取本地 SQLite 中当日保存的因子，`--input` 可从 JSON 完全离线运行。
`capital --flow` 只提供日内序列，不能恢复过往每天的收盘资金快照。无历史时不回填当前值。
`--calibrate` 在样本外与基础权重做对照。详见 [输入结构、验证结果与限制](../docs/feat-2026-12-12-v080.md)。

## 模块⑨:入场纪律检查器 check_entry_rules.py（28条军规，0.6.0口径）

数据源:`kline --adjust forward`(260根) + finance-calendar(财报距离) +
heat-rank(D10,**返回键名是 `lists` 复数**)。规则引擎为纯函数(合成K线可离线测试)。

设计约定(阈值为设计选择,输出已标注):
- **pivot**:分形窗口 k=3,要求窗口内唯一极值(相邻高低完全相等不算,真实行情罕见)
- **支撑/压力**(0.6.2):pivot **高点、低点分开**聚类成区间,容差 = max(1.5%, 0.8×ATR),
  新点只与簇内最低点比较(簇宽 ≤ 容差);「强」= 同侧触及 ≥2 次。0.6.2 之前高低点混在
  一个聚类里且逐点链式合并,实盘一年 K 线常被并成 2~5 个巨型价位(TSLA 337~459 的
  43 个点曾并成 395.97 一个价位,338~354 被测试 3 次的支撑整段消失);
  剔除「最近 7 根内才首次出现的单一极值」(突破棒自身高点不是有效压力),
  **但 touches≥2 的结构位永远保留**(刚被回踩测试的历史强支撑有效——v0.5.1)
- **「刚跌破/刚突破」**:最近 3 根内收盘穿越(D3 用穿越式检测,含二次跌破);
  0.6.2 起价位按区间判定——跌破 = 收盘低于区间下沿,突破 = 收盘高于区间上沿;
  「离强压力很近」= 距离 ≤4%。被跌破的支撑此刻在现价上方,D2/D3-颈线
  须扫全量 levels 而非只扫 supports(v0.5.1)
- **缩量/放量**:vol < 0.8×之前5根均量 / vol ≥ 1.5×之前5根均量；排除当前根，缺量不可判定。B6 吞没日也校验量 ≥1.2×
- **斐波那契**:250 日窗内最低点→其后的最高点构成主上行波段(涨幅≥15%、
  高点在近 120 根内),61.8% 回撤位用于 D3(刚跌破)与 B9(守住)
- **背离**:最近两个同类 pivot,价创新高(新低)而 RSI(6) 反向 ≥2 个点;
  时效约束 = 第二 pivot 在近 25 根内且跨度 ≤40 根(v0.5.1,陈年背离不作数)
- **RSI**:Wilder;横盘无波动(gain=loss=0)= 中性 50,与 indicators.rsi 一致(v0.5.1)
- **止损/盈亏比**:以显示的入场参考价核算；止损=最近支撑区间的下沿(0.6.2 之前取簇均值;区间下沿仍在现价下方即算支撑,含回踩进区间内的情况),目标=最近压力区间的下沿或 --target-price。用未舍入 rr 判断1:1闸门；止损不低于入场价直接阻断。
  止损距离 > --max-stop-pct(默认8%，显式0有效)触发 D5/U4
- **B5 回踩**:守住「触及的最深一根」均线即可——经典 10 日线回踩会同时下穿
  5 日线,若要求收在 5 日线上方则该结构永远无法成立(v0.5.1)
- **B2**:突破棒之后至少要有一根回踩棒,突破当天不能自称「回踩不破」(v0.5.1);
  v0.5.3 进一步收紧:必须有真实回踩动作(突破后出现过低于突破收盘的回撤)+
  回踩段量不超突破量——单边拉升不再误匹配「缩量回踩」
- **B3 旗杆**:允许杆内单日 ≥-0.2% 的小幅洗盘不切断旗杆(容差再宽会把缓跌的
  旗面吞进杆里),整体上推由 8% 门槛把关(v0.5.3)
- **US 时区回退**:zoneinfo 不可用(py<3.9 或缺 tzdata)时退**纯算法夏令时规则**
  (3月第2个周日~11月第1个周日),不再固定 UTC-5 导致夏令时期间窗口错 1 小时(v0.5.3)
- **结论汇总**:必要D/U人工项、B0或关键价格/成交量证据未确认时，匹配形态仍不能判纪律通过；JSON明确列出 required_confirmations 和 data_quality。B8等候选条件待确认时区分于完全没有买点。
- **D12 时区与语义**:HK 按 UTC+8,US 尝试 zoneinfo(America/New_York),失败退
  纯算法夏令时;**周末与 closed-calendar 休市日直接 clear**(港股台风临时停市
  不在日历内);**语义经用户确认(2026-09-29):「开盘前半小时不买」= 盘前
  30 分钟(当地 9:00-9:30),不是开盘后的前 30 分钟**。休市日历里的半日市条目
  (`date_type: 半天`、`ext.holiday_type: half_day`,如 2026-11-27 感恩节翌日、12-24)
  不算休市日(0.6.3):那天 9:30 照常开盘、只是提前 13:00 收盘,此前 D12 会在当天
  9:00-9:30 误报「为休市日」放行
- **入场参考价**(0.6.3):取常规时段的 last(常规时段内即实时价)。常规时段之外
  quote 的 `last` 是上一个常规时段的收盘价,延长时段最新价在 `pre_market` / `post_market` /
  `overnight` 块里;`get_underlying_price` 返回的是延长时段最新价,不用于日 K 规则,
  输出以 `price_note` 提示
- **盘中运行**(0.6.3):最后一根是当日未收盘的 bar 时,价格照用、成交量按未定处理——
  量比显示「当日未收盘,待定」,缩量/放量类条件(D4、U1 及各买点的量能确认)按未知处理,
  `data_quality.volume` 说明原因,收盘后复核
- **D10 小市值**(v0.5.2):static 的 total_shares × 现价,阈值 --smallcap-usd
  默认 20 亿美元(HK 按 7.8 折算);小市值是该规则必要条件,大市值+热度+大跌
  判 clear;市值查询失败退回「触发+提示自行确认」
- **B8 板块半边**(v0.5.2/0.6.6):industry-rank(0.6.6 起默认 `--count 200` 拉全美股 140 个细分行业)当日板块涨幅 ≥ --sector-chg-pct(默认 3%)视为板块突破日。优先 `--sector <行业名>` 指定，其次经 `institution-rating` 的 `analyst.industry_name` 精确/模糊匹配行业，再其次按 `leading_ticker` 反查。
- **D6 / D11 自动分诊**(0.6.6):D11 结合延长时段振幅、最新 `news` 标题与财报窗口三区自动分诊(平稳放行 `clear`、非财报大异动 `triggered`、中间区 `manual`);D6 在上一完整日 K 未显著收跌、跑赢所属行业或优于 ≥30% 抽样 `valuation` 同行时自动 `clear`。无法自动排雷的 D6/D8/D9/D11 及 B8 证据仍可通过对应 CLI 参数确认;
  D7 财报距离可被 --earnings-days 覆盖(日历查询失败时)
- 离线自检:`python scripts/decision/check_entry_rules.py --demo`；加 `--json` 输出三个合成场景的严格JSON，无需登录
- 风险定仓(0.6.7):`check_entry_rules.py --capital/--use-account` 与 `scan_watchlist.py` 复用 `calc_position_sizing()`，只读调用 `assets` / `max-qty` 校验可买上限(无下单调用);`common.run_cli()` 默认启用 15s 进程内只读 TTL 缓存(`LBR_CACHE_TTL=0` 可关闭)。

## v0.5.3 历史修复摘要（后续口径以0.6.0为准）

以下记录历史变更，不替代当前公式或验证记录。

- **calc_option_greeks**: 期权腿加权补合约乘数 ×100(与正股腿口径一致;外来
  补丁方向正确,经回归测试确认后收编)
- **calc_indicators**: 当时以OHLCV同位过滤修复错位；0.6.0进一步保留有效OHLC，缺成交量单独使量能指标不可用，ATR=0仍有效
- **calc_exercise_prob**: T≤0时按价内外判定；0.6.0的T按纽约常规收市时刻计算，同日盘中仍可大于0
- **get_constituent**: 还原外来补丁误删的分数→百分数换算(constituent 的 chg
  实测是分数,已知坑 #14 与单测双重印证;审查假设的"API 返回 -5.0"场景不存在)
- **compare_stocks**: 负 PE/PB/PS 不参与「谁最便宜」排名与最优标记
- **get_warrant**: --sort expiry 改日期字典序(to_float 会把日期归零使排序失效)
- **analyze_buy_sell**: 财报选择最近一次未来事件；0.6.0将事件改为独立风险扣分，不参与方向权重
- **get_orderbook_pressure**: 补卖档表格渲染(原来只打买档)
- **calc_option_pnl**: 旧版使用扫描及端点标签；0.6.0已改为解析全局极值与零点，扫描只负责绘图
- **get_financial_health**: 零值科目用 is not None 判存在(总负债=0 不再当缺失)

历史审查的结论以当时样本为限。0.6.0对股息估值日、未来记录、币种和缺失数据另作修正；外层异常捕获不能代替计算语义验证。

## v0.4.0 新增已知坑汇总

13. **screener 的空值是空字符串**("",不是 null),to_float 处理无碍但判断存在性时注意
14. **industry-rank / constituent 的 chg 是分数**(×100 才是百分数;与 trade-stats 的
    prevchg(直接百分数)和 compare 的 pe(直接倍数)口径均不同)
15. **macrodata 文档示例 code 失效**:必须从列表模式拿真实 indicator_code
16. **quant run 的 navi 路径服务端 500**(2026-08-21 实测,官方示例同挂)→ pine 可用,脚本已切换
17. **CIK 前导零**:investors 的 cik 是 '0001422848' 形态,数值化会丢零;
    `get_investor_rankings()` 已保留原始字符串
18. **consensus 报告期标签在 period_text**(fiscal_year/fiscal_period 是拆开的字段)
