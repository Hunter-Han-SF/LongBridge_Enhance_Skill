"""入场纪律检查器(28 条军规: 下跌12不买 + 上涨6不买 + 候选买点形态10)。

把一套纪律清单变成可执行的判定引擎: 对单一标的逐条检查,
输出「触发/未触发/需人工」三态,并给出最终入场结论。

规则分组(编号固定,输出与文档一致):
  下跌过程 12 不买  D1-D12   (D5 与 U4 同引擎: 止损可判定性/承受力)
  上涨过程 6 不买   U1-U6
  候选买点形态 10 条  B0-B9    (B0 = 盈亏比闸门,最低 1:1)

可自动判定 vs 需人工:
  自动 — 收盘新低/新高、缩量、RSI、斐波那契、趋势线/颈线、支撑压力距离、
         K 线形态(吞没/锤子/W底/旗形)、均线回踩、背离、财报距离、
         盘前 30 分钟(9:00-9:30,时区推算+休市日历)、热度榜命中、
         小市值(static 总股本×现价)、板块当日涨幅(industry-rank,
         需 --sector 指名或该股为领涨股——CLI 无个股→行业映射,实测)
  人工 — 刚止损不久(D8)、是否熟悉(D9)、昨日板块内跌幅排名(D6)、
         盘前盘后消息面异动(D11)
  人工项均可通过 CLI 参数回答(--recent-stopout yes 等),回答后转为自动判定。

⚠️ 形态识别为算法近似(pivot/聚类/回归),非精确图形匹配;结论是纪律参考,
非投资建议。支撑压力聚类与"强"的判定阈值见 _cluster_levels 注释。

用法:
    python check_entry_rules.py AAPL.US
    python check_entry_rules.py 0700.HK --max-stop-pct 6 --lookback 60 --json
    python check_entry_rules.py TSLA.US --recent-stopout yes --familiar no
    python check_entry_rules.py --demo        # 离线合成数据自检,无需登录
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.normpath(os.path.join(_HERE, "..")), _HERE,
           os.path.normpath(os.path.join(_HERE, "..", "technical")),
           os.path.normpath(os.path.join(_HERE, "..", "market")),
           os.path.normpath(os.path.join(_HERE, "..", "calendar"))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import common  # noqa: E402
from calc_relative_strength import trading_date  # noqa: E402
from common import (  # noqa: E402
    counter_id_to_symbol,
    estimate_max_purchase_qty,
    get_account_assets,
    get_batch_quotes,
    get_finance_calendar,
    get_heat_rank,
    get_heat_rank_keys,
    get_industry_rank,
    get_institution_rating,
    get_kline_adjusted,
    get_symbol_news,
    get_underlying_price,
    get_underlying_price_info,
    get_valuation,
    is_empty,
    kline_last_bar_in_progress,
    normalize_records,
    parse_underlying,
    print_error,
    print_json,
    regular_session_price,
    run_cli,
    to_float,
)
from get_market_regime import assess_market_regime  # noqa: E402
from indicators import atr as _atr  # noqa: E402
from indicators import sma_series  # noqa: E402

PIVOT_K = 3          # pivot 确认窗口:左右各 3 根
NEAR_RES_PCT = 0.04  # D2「离强压力很近」: 上方压力距现价 ≤4%
BROKE_BARS = 3       # 「刚跌破/刚突破」= 最近 3 根内发生交叉
SHRINK_VOL = 0.8     # 缩量 = 成交量 < 0.8 × MA5量
EXPAND_VOL = 1.5     # 放量 = 成量 ≥ 1.5 × MA5量

# 规则名称(输出用,与用户纪律清单一一对应)
RULE_NAMES = {
    "D1": "收盘价创近期新低",
    "D2": "刚跌破强支撑且紧邻强压力",
    "D3": "刚跌破上行趋势线/斐波那契61.8%/结构颈线",
    "D4": "下跌途中缩量反弹",
    "D5": "止损无法确定或超出承受力",
    "D6": "昨日板块内跌幅居前(前10%)",
    "D7": "持续下跌+财报前跌幅异常放大",
    "D8": "刚刚止损不久",
    "D9": "不熟悉/累计跌幅过大",
    "D10": "大跌后社群热度飙升(小市值)",
    "D11": "盘前盘后非财报消息面异动",
    "D12": "盘前 30 分钟(9:00-9:30)不买",
    "U1": "缩量创新高",
    "U2": "回看区间新高但远离支撑",
    "U3": "突破压力后紧邻下一强压力",
    "U4": "止损超出承受力(支撑太宽)",
    "U5": "日线严重超买 RSI(6)>90",
    "U6": "RSI(6)>80 且顶背离",
    "B0": "盈亏比闸门(最低 1:1)",
    "B1": "放量突破压力/前高后缩量回踩",
    "B2": "下降趋势线放量突破后回踩不破",
    "B3": "上升旗形整理后放量突破旗面",
    "B4": "W底/头肩底放量突破颈线后回踩不破",
    "B5": "连续上涨首次回踩 5/10 日线不破",
    "B6": "缩量阴线后放量看涨吞没",
    "B7": "缩量创新低后放量标准锤子线",
    "B8": "板块突破日成分股放量实体大阳突破",
    "B9": "回撤不破斐波那契+超卖+底背离+止跌",
}


# ---------------------------------------------------------------------------
# 基础序列工具(纯函数,便于离线测试)
# ---------------------------------------------------------------------------

def rsi_series(closes: list[float], n: int = 14) -> list[float | None]:
    """Wilder RSI 序列(前 n 根为 None)。横盘无波动(gain=loss=0)返回中性 50,
    与 indicators.rsi 口径一致——否则停牌/横盘会被误判 RSI=100 严重超买。"""
    out: list[float | None] = [None] * len(closes)
    gain = loss = 0.0
    for i in range(1, len(closes)):
        ch = closes[i] - closes[i - 1]
        g, d = max(ch, 0.0), max(-ch, 0.0)
        if i <= n:
            gain += g
            loss += d
            if i == n:
                gain, loss = gain / n, loss / n
                out[i] = (100.0 if gain > 0 else 50.0) if loss == 0 \
                    else 100 - 100 / (1 + gain / loss)
        else:
            gain = (gain * (n - 1) + g) / n
            loss = (loss * (n - 1) + d) / n
            out[i] = (100.0 if gain > 0 else 50.0) if loss == 0 \
                else 100 - 100 / (1 + gain / loss)
    return out


def find_pivots(highs: list[float], lows: list[float], k: int = PIVOT_K) -> list[dict]:
    """分形 pivot: 左右各 k 根内最高的高点/最低的低点。"""
    pivots = []
    n = len(highs)
    for i in range(k, n - k):
        win_h = highs[i - k:i + k + 1]
        win_l = lows[i - k:i + k + 1]
        if highs[i] == max(win_h) and win_h.count(highs[i]) == 1:
            pivots.append({"idx": i, "price": highs[i], "kind": "high"})
        if lows[i] == min(win_l) and win_l.count(lows[i]) == 1:
            pivots.append({"idx": i, "price": lows[i], "kind": "low"})
    return pivots


def cluster_levels(pivots: list[dict], price: float, atr_val: float | None) -> list[dict]:
    """pivot 聚类成支撑/阻力区间(每个区间 = 一个簇)。

    容差 = max(1.5%, 0.8×ATR);「强」= touches ≥ 2(同一侧有两个以上枢轴点落在
    同一区间)。每个区间带 low/high(簇的下沿/上沿)与 price(簇内均值,仅供展示)。
    阈值为设计选择,输出会标明。

    ⚠️ 两处必须这样做,否则价位图会整体失真(2026-11-24 实盘复盘):
    - 高点与低点分开聚类。混在一起时,一个宽幅震荡区里的全部枢轴点会被并成
      一个均值毫无意义的巨型簇:TSLA 337~459 的 43 个点曾被并成 395.97 一个
      "价位",而 338~354 被测试过 3 次的支撑整段消失。
    - 新点只与簇内最低点比较,簇宽因此不超过容差。逐点链式比较(每一步都在
      容差内,首尾却相隔几十个百分点)会让簇一路吞下去。
    """
    if not pivots:
        return []
    tol = max(price * 0.015, (atr_val or 0) * 0.8)
    levels = []
    for kind in ("low", "high"):
        pts = sorted((p for p in pivots if p["kind"] == kind), key=lambda p: p["price"])
        clusters: list[list[dict]] = []
        for p in pts:
            if clusters and p["price"] - clusters[-1][0]["price"] <= tol:
                clusters[-1].append(p)
            else:
                clusters.append([p])
        for cl in clusters:
            levels.append({
                "price": sum(p["price"] for p in cl) / len(cl),
                "low": cl[0]["price"], "high": cl[-1]["price"],
                "touches": len(cl),
                "last_idx": max(p["idx"] for p in cl),
                "kind": kind,
            })
    return levels


def _zone_low(level: dict) -> float:
    """簇下沿。兼容只带 price 的旧式价位(视为一个点,下沿 = 上沿 = price)。"""
    low = level.get("low")
    return low if low is not None else level["price"]


def _zone_high(level: dict) -> float:
    """簇上沿(同上,兼容旧式价位)。"""
    high = level.get("high")
    return high if high is not None else level["price"]


def _zone_text(level: dict) -> str:
    """价位的展示文本: 单点簇给价格,多点簇给区间。"""
    low, high = _zone_low(level), _zone_high(level)
    return f"{low:.2f}" if abs(high - low) < 0.005 else f"{low:.2f}~{high:.2f}"


def cross_below_recently(closes: list[float], level: float, m: int = BROKE_BARS) -> bool:
    return any(closes[i - 1] >= level > closes[i]
               for i in range(max(1, len(closes) - m), len(closes)))


def cross_above_recently(closes: list[float], level: float, m: int = 5) -> bool:
    return any(closes[i - 1] <= level < closes[i]
               for i in range(max(1, len(closes) - m), len(closes)))


def cross_line_below_recently(closes: list[float], line, m: int = 3) -> bool:
    """对逐根变化的趋势线值做「近 m 根内自上而下穿越」检测(捕捉二次跌破)。"""
    n = len(closes)
    return any(closes[i - 1] >= line(i - 1) and closes[i] < line(i)
               for i in range(max(1, n - m), n))


def _line_through(i1: float, p1: float, i2: float, p2: float):
    slope = (p2 - p1) / (i2 - i1) if i2 != i1 else 0.0

    def value(i: float) -> float:
        return p1 + slope * (i - i1)
    return slope, value


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


# ---------------------------------------------------------------------------
# 特征提取(纯函数)
# ---------------------------------------------------------------------------

def build_features(bars: list[dict], symbol: str = "US") -> dict:
    """bars: 按时间升序的 [{open,close,high,low,volume}],至少 30 根。"""
    # 脏数据防线(与 analyze 入口同款):任一 OHLC 缺失/为 None 整根剔除
    bars = [b for b in bars
            if all(b.get(k) is not None for k in ("open", "close", "high", "low"))]
    c = [float(b["close"]) for b in bars]
    o = [float(b["open"]) for b in bars]
    h = [float(b["high"]) for b in bars]
    lows = [float(b["low"]) for b in bars]
    v = [to_float(b.get("volume")) for b in bars]
    v = [x if x is not None and math.isfinite(x) and x >= 0 else None for x in v]
    dates = [trading_date(b.get("time") or b.get("timestamp") or b.get("date"), symbol)
             for b in bars]
    n = len(c)
    last = c[-1]

    vol_ratio: list[float | None] = [None] * n
    for i in range(5, n):
        previous = [x for x in v[i - 5:i] if x is not None]
        current = v[i]
        if current is not None and len(previous) == 5:
            base = sum(previous) / 5
            if base > 0:
                vol_ratio[i] = current / base
    ma5, ma10 = sma_series(c, 5), sma_series(c, 10)
    ma20, ma60 = sma_series(c, 20), sma_series(c, 60)
    r6 = rsi_series(c, 6)
    atr14 = _atr(h, lows, c, 14) or max(last * 0.02, 1e-6)

    pivots = find_pivots(h, lows)
    levels = cluster_levels(pivots, last, atr14)
    # 剔除「最近 7 根内才首次出现的单一极值」——突破棒/破位棒自己刚创出的
    # 极值不是有效压力/支撑(B1 突破后的上方空间不应被突破棒自身高点封顶)。
    # 但被触碰 ≥2 次的结构位(含刚被回踩测试的历史强支撑)必须保留:
    # 回踩强支撑企稳正是 B1 类最优买点,不能因最近一次触碰把它整簇丢掉
    levels = [x for x in levels if x["touches"] >= 2 or x["last_idx"] <= n - 7]
    # 价位是区间不是一条线:只要簇下沿还在现价下方,它就是可以依托的支撑
    # (现价回落进支撑簇内 = 回踩,止损放在簇下沿之下);簇下沿已在现价上方的
    # 才是压力(簇内更高的部分只是同一道压力的上沿)。
    supports = sorted([x for x in levels if _zone_low(x) < last * 0.999],
                      key=lambda x: -_zone_low(x))
    resistances = sorted([x for x in levels if _zone_low(x) > last * 1.001],
                         key=lambda x: _zone_low(x))
    sup = supports[0] if supports else None
    res = resistances[0] if resistances else None

    # 止损/目标与盈亏比(B0/D5/U4 共用):风险量到支撑簇下沿(支撑要整段跌破才算
    # 失效),空间量到压力簇下沿(涨进压力区就开始遇到阻力),两边都取保守的一侧。
    stop = _zone_low(sup) if sup else None
    target = _zone_low(res) if res else None
    stop_dist, rr = _entry_risk(last, stop, target)

    # 趋势背景
    m20_now, m20_prev = ma20[-1], ma20[-8]
    if m20_now is None or m20_prev is None:
        context = "震荡"
    elif last > m20_now and m20_now >= m20_prev:
        context = "上涨过程"
    elif last < m20_now and m20_now <= m20_prev:
        context = "下跌过程"
    else:
        context = "震荡"

    # 主要上行波段 → 斐波那契回撤(D3/B9)
    win = min(n, 250)
    lo_i = min(range(n - win, n), key=lambda i: lows[i])
    hi_i = max(range(lo_i, n), key=lambda i: h[i])
    fib = None
    if hi_i > lo_i and (h[hi_i] - lows[lo_i]) / max(lows[lo_i], 1e-9) >= 0.15 and hi_i >= n - 120:
        rng = h[hi_i] - lows[lo_i]
        fib = {"low": lows[lo_i], "high": h[hi_i], "hi_idx": hi_i,
               "f382": h[hi_i] - 0.382 * rng, "f50": h[hi_i] - 0.5 * rng,
               "f618": h[hi_i] - 0.618 * rng}

    # 背离(基于 pivot 与 RSI6)。时效约束: 第二个 pivot 必须在近 25 根内
    # (陈年背离不作数),且两 pivot 跨度 ≤40 根(跨季度的 pivots 不构成背离)
    def _div(piv_kind: str, bearish: bool) -> dict | None:
        pts = [p for p in pivots if p["kind"] == piv_kind and r6[p["idx"]] is not None]
        if len(pts) < 2:
            return None
        a, b = pts[-2], pts[-1]
        if b["idx"] - a["idx"] < 4 or b["idx"] - a["idx"] > 40 or b["idx"] < n - 25:
            return None
        if bearish:
            ok = b["price"] > a["price"] and r6[b["idx"]] < r6[a["idx"]] - 2
        else:
            ok = b["price"] < a["price"] and r6[b["idx"]] > r6[a["idx"]] + 2
        if ok:
            return {"idx1": a["idx"], "p1": a["price"], "r1": r6[a["idx"]],
                    "idx2": b["idx"], "p2": b["price"], "r2": r6[b["idx"]]}
        return None

    dd250 = 1 - last / max(h) if max(h) > 0 else 0.0

    return {
        "n": n, "o": o, "c": c, "h": h, "l": lows, "v": v,
        "last": last, "dates": dates, "vol_ratio": vol_ratio, "ma5": ma5, "ma10": ma10,
        "ma20": ma20, "ma60": ma60, "rsi6": r6,
        "rsi6_last": r6[-1], "atr": atr14, "atr_pct": atr14 / last if last else 0.0,
        "pivots": pivots, "levels": levels, "supports": supports,
        "resistances": resistances, "support": sup, "resistance": res,
        "stop": stop, "target": target, "stop_dist": stop_dist, "rr": rr,
        "context": context, "fib": fib,
        "bearish_div": _div("high", True), "bullish_div": _div("low", False),
        "dd250": dd250, "piv_highs": [p for p in pivots if p["kind"] == "high"],
        "piv_lows": [p for p in pivots if p["kind"] == "low"],
    }


# ---------------------------------------------------------------------------
# 规则引擎:每条规则返回 {status, evidence}
#   不买规则 status: triggered / clear / manual / na
#   买点规则 status: matched / none / manual; B0: pass / fail / manual
# ---------------------------------------------------------------------------

def _r(status: str, evidence: str) -> dict:
    return {"status": status, "evidence": evidence}


def _entry_risk(price: float, stop: float | None, target: float | None) -> tuple:
    if stop is None or not 0 < stop < price:
        return None, None
    risk = price - stop
    rr = (target - price) / risk if target is not None else None
    return risk / price, rr


def check_rules(f: dict, opts: dict | None = None) -> dict:
    opts = opts or {}
    lb = int(opts.get("lookback", 60))
    max_stop = float(opts.get("max_stop_pct", 8.0))
    if lb <= 0:
        raise ValueError("lookback 必须为正数")
    if not math.isfinite(max_stop) or not 0 <= max_stop <= 100:
        raise ValueError("max-stop-pct 必须在 0 到 100 之间")
    n, c, v = f["n"], f["c"], f["v"]
    last = f["last"]
    ratios = f["vol_ratio"]
    R: dict[str, dict] = {}

    # ---- 下跌过程 12 不买 ----
    prior_min = min(c[max(0, n - lb - 1):-1]) if n > 5 else c[0]
    R["D1"] = _r("triggered" if last <= prior_min * 1.001 else "clear",
                 f"最新收盘 {last:.2f} vs 近{lb}日最低收盘 {prior_min:.2f}")

    # D2: 刚跌破强支撑 + 上方压力距离 ≤4%
    # 注意「被跌破的支撑」此刻位于现价上方(归入 levels/resistances 一侧),
    # 必须扫全量 levels,不能只扫 supports
    # 跌破 = 收盘价落到支撑簇下沿之下(收在簇内不算跌破)
    broken = [x for x in f["levels"]
              if _zone_low(x) > last and cross_below_recently(c, _zone_low(x))]
    broke_strong = [x for x in broken if x["touches"] >= 2]
    res = f["resistance"]
    if broke_strong and res is not None and (_zone_low(res) - last) / last <= NEAR_RES_PCT:
        R["D2"] = _r("triggered", f"近{BROKE_BARS}日跌破强支撑 "
                     f"{_zone_text(broke_strong[0])}(触及{broke_strong[0]['touches']}次),"
                     f"上方压力 {_zone_text(res)}(距现价 {pct((_zone_low(res) - last) / last)})")
    elif broke_strong:
        R["D2"] = _r("clear", "跌破强支撑但上方压力尚远")
    else:
        R["D2"] = _r("clear", "近几日未跌破强支撑")

    # D3: 刚跌破 上行趋势线 / 斐波那契61.8% / 结构颈线
    # (均用穿越式检测: 近 3 根内发生自上而下交叉即算,含「跌破→反抽→二次跌破」)
    breaks = []
    lows_p = f["piv_lows"]
    if len(lows_p) >= 2:
        a, b = lows_p[-2], lows_p[-1]
        if b["price"] > a["price"]:  # 上行趋势线(低点抬高;pivot 按 idx 升序生成)
            _, line = _line_through(a["idx"], a["price"], b["idx"], b["price"])
            if cross_line_below_recently(c, line):
                breaks.append(f"上行趋势线(现值 {line(n - 1):.2f})")
    if f["fib"] and cross_below_recently(c, f["fib"]["f618"]):
        breaks.append(f"斐波那契61.8%({f['fib']['f618']:.2f})")
    # 颈线/强支撑跌破: 同 D2,被跌破的位在现价上方,须扫全量 levels
    neck = [x for x in f["levels"]
            if _zone_low(x) > last and x["touches"] >= 2 and cross_below_recently(c, _zone_low(x))]
    if neck:
        breaks.append(f"结构颈线/强支撑 {_zone_text(neck[0])}")
    R["D3"] = _r("triggered" if breaks else "clear",
                 "、".join(breaks) if breaks else "未发生关键位跌破")

    # D4: 缩量反弹(反弹 + 仍处弱势区 + 缩量)
    weak_pos = (f["ma20"][-1] is not None and last < f["ma20"][-1]) or f["dd250"] >= 0.10
    shrink_now = ratios[-1] is not None and ratios[-1] < SHRINK_VOL
    ratio_text = (f"{ratios[-1]:.2f}" if ratios[-1] is not None
                  else "当日未收盘,待定" if opts.get("intraday_bar") else "不可用")
    rebound = last > c[-2]
    R["D4"] = _r("manual" if rebound and weak_pos and ratios[-1] is None else
                 "triggered" if rebound and weak_pos and shrink_now else "clear",
                 f"今日{'反弹' if rebound else '未反弹'},量比 "
                 f"{ratio_text},"
                 f"{'处弱势区' if weak_pos else '非弱势区'}")

    # D5(与 U4 同引擎): 止损可判定性 / 距离是否在承受力内
    price = opts.get("entry_price", last)
    min_stop = float(opts.get("min_stop_pct", 0.0) or 0.0)
    if not math.isfinite(min_stop) or not 0 <= min_stop <= 100 or min_stop > max_stop:
        raise ValueError("min-stop-pct 必须在 0 到 max-stop-pct 之间")
    stop, target = f["stop"], opts.get("target_price")
    if target is None:
        target = f["target"]
    stop_dist, rr = _entry_risk(price, stop, target)
    if stop is not None and stop_dist is None:
        stop_ev = f"入场参考价 {price:.2f} 已不高于原止损 {stop:.2f}"
        stop_status = "triggered"
    elif stop is None:
        stop_ev = "下方无明确支撑位,无法确定止损"
        stop_status = "triggered"
    else:
        d = stop_dist * 100
        stop_ev = f"建议止损 {stop:.2f}(距入场参考价 {d:.1f}%),承受力上限 {max_stop:g}%"
        if d > max_stop:
            stop_status = "triggered"
        elif min_stop > 0 and d < min_stop:
            stop_status = "triggered"
            stop_ev += f",低于最小止损下限 {min_stop:g}%"
        else:
            stop_status = "clear"
            if f["atr_pct"] > 0 and stop_dist < 0.5 * f["atr_pct"]:
                stop_ev += f"(⚠️ 小于 0.5×ATR {pct(0.5 * f['atr_pct'])},易受日内噪音扫损)"
    R["D5"] = _r(stop_status, stop_ev)
    R["U4"] = _r(stop_status, stop_ev)

    # D6: 昨日板块内跌幅排名(显式回答优先 → 自动行业/同行分诊 → 人工)
    ans = opts.get("sector_top_decline")
    d6_auto = opts.get("d6_auto")
    R["D6"] = (_r("triggered", "确认昨日板块内跌幅居前10%") if ans == "yes"
               else _r("clear", "确认昨日板块内跌幅未居前10%") if ans == "no"
               else _r(*d6_auto) if (isinstance(d6_auto, tuple) and len(d6_auto) == 2)
               else _r("manual", "昨日该股在所属板块内跌幅是否排前10%?(30只成分≈前3)"
                       " 用 --sector-top-decline yes/no 回答"))

    # D7: 持续下跌 + 财报前跌幅异常放大
    ed = opts.get("earnings_days")
    drop = (last - c[-2]) / c[-2] if n > 1 and c[-2] else 0.0
    abnormal = drop <= -0.04 or drop <= -(1.8 * f["atr_pct"])
    if ed is None:
        R["D7"] = _r("manual", "财报日期未知(可用 --earnings-days N 指定)"
                     f";今日涨跌 {pct(drop)}")
    elif f["context"] == "下跌过程" and ed <= 10 and abnormal:
        R["D7"] = _r("triggered", f"下跌趋势中,{ed} 天后财报,今日跌幅 {pct(drop)}"
                     f" 异常放大(ATR≈{pct(f['atr_pct'])})")
    else:
        R["D7"] = _r("clear", f"距财报 {ed} 天,今日涨跌 {pct(drop)}")

    # D8: 刚止损不久(人工,可答)
    ans = opts.get("recent_stopout")
    R["D8"] = (_r("triggered", "确认近期刚对该股(或同标的)止损过") if ans == "yes"
               else _r("clear", "确认近期未止损") if ans == "no"
               else _r("manual", "是否刚刚止损不久(同一标的或同一形态连续止损)?"
                       " 用 --recent-stopout yes/no 回答"))

    # D9: 不熟悉 / 累计跌幅过大(半自动: 跌幅可算,熟悉度人工)
    deep = f["dd250"] >= 0.45
    fam = opts.get("familiar")
    if deep or fam == "no":
        why = []
        if deep:
            why.append(f"距最高点累计回撤 {pct(f['dd250'])} ≥45%")
        if fam == "no":
            why.append("确认不熟悉该标的")
        R["D9"] = _r("triggered", ";".join(why))
    elif fam == "yes":
        R["D9"] = _r("clear", f"确认熟悉;累计回撤 {pct(f['dd250'])}")
    else:
        R["D9"] = _r("manual", f"累计回撤 {pct(f['dd250'])};是否熟悉该标的?"
                     " 用 --familiar yes/no 回答")

    # D10: 大跌后社群热度飙升的小市值(热度榜 + 市值自动;小市值是必要条件)
    in_heat = opts.get("in_heat")
    smallcap = opts.get("smallcap")  # True/False/None(查询失败)
    d5 = (last - c[-6]) / c[-6] if n > 6 and c[-6] else 0.0
    if d5 > -0.08:
        R["D10"] = _r("clear", f"近5日涨跌 {pct(d5)},未达到大跌阈值")
    elif in_heat is None:
        R["D10"] = _r("manual", "热度榜数据不可用;该股是否刚经历大跌且社群热度飙升?"
                      " 市值是否偏小?")
    elif in_heat and d5 <= -0.08 and smallcap is False:
        R["D10"] = _r("clear", f"热度榜命中且近5日跌幅 {pct(d5)},"
                      "但为大市值股,非小市值炒作形态")
    elif in_heat and d5 <= -0.08:
        ev = f"该股进入热度榜且近5日跌幅 {pct(d5)}"
        ev += ";小市值(总股本×现价 < 阈值)" if smallcap else \
            ";市值未知,请自行确认是否小市值"
        R["D10"] = _r("triggered", ev)
    else:
        R["D10"] = _r("clear", f"热度榜{'命中' if in_heat else '未命中'};"
                      f"近5日涨跌 {pct(d5)}")

    # D11: 盘前盘后非财报消息面异动(显式回答优先 → 延长时段振幅/新闻自动分诊 → 人工)
    ans = opts.get("prepost_move")
    d11_auto = opts.get("d11_auto")
    R["D11"] = (_r("triggered", "确认盘前/盘后因非财报消息大涨大跌") if ans == "yes"
                else _r("clear", "确认盘前/盘后无异动") if ans == "no"
                else _r(*d11_auto) if (isinstance(d11_auto, tuple) and len(d11_auto) == 2)
                else _r("manual", "盘前/盘后是否有非财报消息面的大涨大跌?"
                        " 用 --prepost-move yes/no 回答"))

    # D12: 按市场当地时间检查开盘前最后 30 分钟。
    R["D12"] = _check_open_window(opts)

    # ---- 上涨过程 6 不买 ----
    prior_max = max(c[max(0, n - lb - 1):-1]) if n > 5 else c[0]
    new_high_lb = last >= prior_max * 0.999
    R["U1"] = _r("manual" if new_high_lb and ratios[-1] is None else
                 "triggered" if new_high_lb and shrink_now else "clear",
                 f"近{lb}日新高: {'是' if new_high_lb else '否'},量比 "
                 f"{ratio_text}")

    new_high_all = last >= max(c[:-1]) * 0.999
    below = [_zone_low(x) for x in f["supports"]] + [m for m in (f["ma20"][-1], f["ma10"][-1])
                                                    if m and m < last]
    near_sup = max(below) if below else None
    sup_dist = (last - near_sup) / last if near_sup else 1.0
    R["U2"] = _r("triggered" if (new_high_all and sup_dist > 0.10) else "clear",
                 f"区间新高: {'是' if new_high_all else '否'};"
                 f"最近支撑 {near_sup:.2f} 距 {pct(sup_dist)}" if near_sup
                 else f"区间新高: {'是' if new_high_all else '否'};下方无参考支撑")

    # 突破 = 收盘价站到压力簇上沿之上(收在簇内不算突破)
    broke_up = any(cross_above_recently(c, _zone_high(x)) for x in f["levels"])
    strong_res = [x for x in f["resistances"] if x["touches"] >= 2]
    nxt = strong_res[0] if strong_res else None
    if broke_up and nxt and (_zone_low(nxt) - last) / last <= 0.03:
        R["U3"] = _r("triggered", f"近期刚突破压力,下一强压力 {_zone_text(nxt)}"
                     f" 距 {pct((_zone_low(nxt) - last) / last)}")
    else:
        R["U3"] = _r("clear", "未触发(或上方已无强压力)")

    r6 = f["rsi6_last"]
    R["U5"] = _r("triggered" if (r6 is not None and r6 > 90) else "clear",
                 f"RSI(6) = {r6:.1f}" if r6 is not None else "RSI 数据不足")

    div = f["bearish_div"]
    r6_txt = f"RSI(6) = {r6:.1f}" if r6 is not None else "RSI 数据不足"
    R["U6"] = _r("triggered" if (r6 is not None and r6 > 80 and div) else "clear",
                 f"{r6_txt};顶背离: {'有(价升RSI降)' if div else '无'}")

    # ---- 候选买点形态 ----
    # B0: 盈亏比闸门
    if rr is None:
        R["B0"] = _r("manual", "缺少有效止损或目标，无法核算最低 1:1 盈亏比"
                    "；可用 --target-price 指定目标")
    else:
        R["B0"] = _r("pass" if rr >= 1.0 else "fail",
                     f"目标 {target:.2f} / 入场 {price:.2f} / 止损 {stop:.2f}"
                     f" → 盈亏比 {rr:.4g}:1")

    R["B1"] = _check_b1(f)
    R["B2"] = _check_b2(f)
    R["B3"] = _check_b3(f)
    R["B4"] = _check_b4(f)
    R["B5"] = _check_b5(f)
    R["B6"] = _check_b6(f)
    R["B7"] = _check_b7(f)
    R["B8"] = _check_b8(f, opts)
    R["B9"] = _check_b9(f)

    if opts.get('latest_bar_valid') is False:
        for key in RULE_NAMES:
            if key.startswith('B'):
                R[key] = _r('manual', '最新日 K 不完整，暂停判断')

    # B0 与所有未确认的不买纪律阻断最终通过。
    triggered = [k for k in RULE_NAMES if R[k]["status"] == "triggered"]
    manual = [k for k in RULE_NAMES if R[k]["status"] == "manual" and k != "B0"]
    matched = [k for k in R if k.startswith("B") and k != "B0"
               and R[k]["status"] == "matched"]
    b_pending = [k for k in manual if k.startswith("B")]
    gate_fail = R["B0"]["status"] == "fail"
    required = [k for k in manual if not k.startswith("B")]
    if R["B0"]["status"] == "manual":
        required.insert(0, "B0")
    data_quality = {}
    if opts.get("quote_available") is False:
        data_quality["quote"] = "未取得有效实时参考价，当前止损及盈亏比仍待核实"
    if opts.get("intraday_bar"):
        data_quality["volume"] = ("最新 K 线为当日未收盘 bar,成交量未定:缩量/放量类条件"
                                 "(D4、U1 及各买点的量能确认)按未知处理,收盘后复核")
    elif ratios[-1] is None or v[-1] <= 0:
        data_quality["volume"] = "最新成交量或前五根均量不足，量能纪律仍待核实"
    if opts.get("latest_bar_valid") is False:
        data_quality["latest_bar"] = "最新日K价格数据不完整，形态仍待核实"
    required.extend(data_quality)

    reasons = [f"{k} {RULE_NAMES[k]}({R[k]['evidence'][:40]})" for k in triggered]
    if gate_fail:
        reasons.append(f"B0 {R['B0']['evidence']}")
    if opts.get("regime_block"):
        reasons.append(f"大盘过滤({str(opts['regime_block'])[:60]})")
    if 'latest_bar' in data_quality:
        verdict, v_reasons = '⏸️ 观望(日 K 不完整)', []
    elif reasons:
        verdict, v_reasons = "❌ 不买", reasons
    elif matched and required:
        verdict = "⏸️ 观望(结构符合，纪律待确认)"
        v_reasons = [f"已匹配结构: {','.join(matched)}", f"必要确认: {','.join(required)}"]
    elif matched:
        verdict = "✅ 结构符合(纪律通过)"
        v_reasons = [f"{k} {RULE_NAMES[k]}" for k in matched]
    elif b_pending:
        verdict = "⏸️ 观望(潜在买点待确认)"
        v_reasons = [f"潜在买点待确认: {','.join(b_pending)}"
                     "(回答对应 CLI 参数后复跑)"]
    else:
        verdict, v_reasons = "⏸️ 观望", ["未出现任何候选买点形态结构"]
    if data_quality:
        v_reasons.extend(data_quality.values())
    if manual and verdict != "❌ 不买":
        v_reasons = v_reasons + [f"待人工确认: {','.join(manual)}"]

    return {"context": f["context"], "rules": R, "triggered": triggered,
            "manual": manual, "required_confirmations": required, "data_quality": data_quality, "matched": matched, "gate": R["B0"],
            "levels": {"support": stop, "resistance": f["target"], "target": target, "rr": rr},
            "verdict": verdict, "verdict_reasons": v_reasons}


# ---------------------------------------------------------------------------
# 各买点结构检测(B1-B9)
# ---------------------------------------------------------------------------

def _check_b1(f: dict) -> dict:
    """放量突破前高/强压力 → 缩量回踩不破。"""
    n, c, v, h = f["n"], f["c"], f["v"], f["h"]
    ratios = f["vol_ratio"]
    ph = f["piv_highs"]
    for b in range(max(5, n - 12), n):
        prior = [p["price"] for p in ph if b - 60 <= p["idx"] < b]
        level = max(prior) if prior else max(h[max(0, b - 20):b])
        if not (ratios[b] is not None and ratios[b] >= EXPAND_VOL and c[b] > level):
            continue
        after = list(range(b + 1, n))
        if len(after) < 1:
            continue
        holds = all(c[i] >= level * 0.99 for i in after)
        pulled = min(c[i] for i in after) < c[b]
        shrink = all(v[i] is not None and v[i] < v[b] for i in after)
        near = level <= c[-1] <= c[b] * 1.05
        if holds and pulled and shrink and near:
            return _r("matched", f"第{b}根放量突破 {level:.2f} 后缩量回踩不破,"
                      "上方压力情况决定空间")
    return _r("none", "未检出「放量突破+缩量回踩」结构")


def _check_b2(f: dict) -> dict:
    """下降趋势线放量突破 → 缩量回踩收盘不跌回线下。"""
    n, c, v = f["n"], f["c"], f["v"]
    ratios = f["vol_ratio"]
    ph = f["piv_highs"]
    if len(ph) < 2:
        return _r("none", "pivot 不足,无法拟合下降趋势线")
    a, b = ph[-2], ph[-1]
    if not (a["idx"] < b["idx"] and b["price"] < a["price"] * 0.98):
        return _r("none", "近期高点未走低,无下降趋势线")
    slope, line = _line_through(a["idx"], a["price"], b["idx"], b["price"])
    # i ≤ n-2: 突破后至少要有一根回踩棒——突破当天不能自称「回踩不破」;
    # 且必须有真实回踩动作(突破后出现过低于突破收盘的高点回撤)与回踩缩量
    for i in range(max(1, n - 8), n - 1):
        if c[i] > line(i) and c[i - 1] <= line(i - 1) and ratios[i] is not None and ratios[i] >= 1.2:
            after = list(range(i + 1, n))
            if not after:
                continue
            holds = all(c[j] >= line(j) * 0.998 for j in after)
            pulled = min(c[j] for j in after) < c[i]  # 单边拉升不算「回踩」
            shrink = all(v[j] is not None and v[j] <= v[i] for j in after)  # 回踩段不超突破量
            if holds and pulled and shrink:
                return _r("matched", f"放量突破下降趋势线(斜率{slope:.3f})后缩量回踩,"
                          "收盘未跌回线下")
    return _r("none", "未检出趋势线突破回踩结构")


def _check_b3(f: dict) -> dict:
    """上升旗形: 旗杆(3根+连涨≥8%) → 旗面(3-8根缩量阴跌,不破杆顶) → 放量过旗面。"""
    n, c, v, h = f["n"], f["c"], f["v"], f["h"]
    ratios = f["vol_ratio"]
    for s in range(max(0, n - 20), n - 8):
        e = s
        # 旗杆允许杆内单日小幅洗盘(单根 ≥-0.2% 的小阴/十字不切断旗杆;
        # 容差再宽会把缓跌的旗面也吞进杆里),整体上推由 8% 门槛把关
        while e + 1 < n and c[e + 1] > c[e] * 0.998:
            e += 1
        pole_len = e - s + 1
        if pole_len < 3 or not c[s] or c[e] / c[s] - 1 < 0.08:
            continue
        flag = list(range(e + 1, n - 1))  # 旗面不含最后突破棒
        if not 3 <= len(flag) <= 8:
            continue
        if max(h[e + 1:n - 1]) > h[e] * 1.005:
            continue  # 旗面创了新高,不是旗形
        if c[n - 2] < c[e] - 0.4 * (c[e] - c[s]):
            continue  # 回撤过深
        if None in v[s:n - 1]:
            continue
        if sum(v[e + 1:n - 1]) / len(flag) >= 0.85 * sum(v[s:e + 1]) / pole_len:
            continue  # 旗面未缩量
        if c[-1] > max(h[e + 1:n - 1]) and ratios[-1] is not None and ratios[-1] >= 1.2:
            return _r("matched", f"旗杆{pole_len}根涨{pct(c[e] / c[s] - 1)},旗面"
                      f"{len(flag)}根缩量整理,今放量破旗面")
    return _r("none", "未检出上升旗形结构")


def _check_b4(f: dict) -> dict:
    """W底/双底: 颈线放量突破 → 回踩不破颈线。"""
    n, c, h = f["n"], f["c"], f["h"]
    ratios = f["vol_ratio"]
    pl = f["piv_lows"]
    pair = None
    for i in range(len(pl) - 1):
        a, b = pl[i], pl[i + 1]
        if (b["idx"] - a["idx"] >= 5 and b["idx"] >= n - 25
                and abs(b["price"] - a["price"]) / min(a["price"], b["price"]) <= 0.04):
            pair = (a, b)
    if not pair:
        return _r("none", "未检出双重底结构")
    a, b = pair
    neck = max(h[a["idx"] + 1:b["idx"]])
    for i in range(max(b["idx"] + 2, n - 10), n):
        if c[i] > neck and ratios[i] is not None and ratios[i] >= 1.4:
            after = list(range(i + 1, n))
            if not after:
                continue  # 突破棒就是最新一根,回踩尚未发生
            if all(c[j] >= neck * 0.99 for j in after) and \
               any(f["l"][j] <= neck * 1.03 for j in after):
                return _r("matched", f"双底 {a['price']:.2f}/{b['price']:.2f},颈线"
                          f" {neck:.2f} 放量突破后回踩不破")
    return _r("none", "有双底雏形但无有效颈线突破回踩")


def _check_b5(f: dict) -> dict:
    """连续上涨后第一次回踩 5/10 日线不破,买盘明显。"""
    n, c, o, lows = f["n"], f["c"], f["o"], f["l"]
    ma5, ma10, ma20 = f["ma5"], f["ma10"], f["ma20"]
    if not (ma5[-1] and ma10[-1] and ma20[-1]):
        return _r("na", "均线数据不足")
    if not (ma5[-1] > ma10[-1] > ma20[-1] and c[-1] > ma20[-1]):
        return _r("none", "非多头排列(5>10>20),不符合前提")
    if n <= 11 or c[n - 6] <= c[n - 11]:
        return _r("none", "前期非连续上涨")
    run = 0
    for i in range(n - 1, 0, -1):
        if c[i] < c[i - 1]:
            run += 1
        else:
            break
    if run > 2:
        return _r("none", f"已连续 {run} 根阴跌至均线(非首次回踩)")
    touched = [m for m in (ma5[-1], ma10[-1]) if lows[-1] <= m]
    if not touched:
        return _r("none", "未回踩到 5/10 日线")
    # 守住「触及的最深一根」均线即可: 经典 10 日线回踩会同时下穿 5 日线,
    # 若要求收在 5 日线上方,10 日线回踩结构永远无法成立
    deepest = touched[-1]
    held = c[-1] >= deepest
    body = abs(c[-1] - o[-1])
    lower = min(c[-1], o[-1]) - lows[-1]
    # max(body,ε) 守卫: 完全无实体且无下影的平十字星 0>=0 会误判「买盘明显」
    strong_buy = c[-1] > o[-1] or (lower > 0 and lower >= 0.5 * max(body, 1e-9))
    if held and strong_buy:
        which = "10日" if deepest == ma10[-1] else "5日"
        return _r("matched", f"多头排列首次回踩{which}线不破,"
                  f"{'收阳' if c[-1] > o[-1] else '下影抵抗'}")
    return _r("none", "回踩均线但收盘未守住")


def _check_b6(f: dict) -> dict:
    """缩量阴线创近期低点 → 放量看涨吞没大阳线(上影短)。"""
    c, o = f["c"], f["o"]
    n = f["n"]
    ratios = f["vol_ratio"]
    p = n - 2
    if p < 1:
        return _r("na", "数据不足")
    shrink = ratios[p] is not None and ratios[p] < SHRINK_VOL
    at_low = c[p] <= min(c[max(0, p - 10):p]) * 1.001
    down = c[p] < o[p]
    if not (shrink and at_low and down):
        return _r("none", "前一日非「缩量阴线创近期低点」")
    body = c[-1] - o[-1]
    avg_body = sum(abs(c[i] - o[i]) for i in range(max(0, n - 11), n - 1)) / 10
    upper = f["h"][-1] - max(c[-1], o[-1])
    engulf = o[-1] <= c[p] and c[-1] >= o[p]
    vol_ok = ratios[-1] is not None and ratios[-1] >= 1.2  # 「放量」落到实处
    if engulf and body >= 1.5 * max(avg_body, 1e-9) and \
       upper <= 0.3 * max(body, 1e-9) and vol_ok:
        return _r("matched", f"放量吞没大阳(实体约为均体 {body / max(avg_body, 1e-9):.1f} 倍,"
                  f"量比 {ratios[-1]:.1f},上影短)")
    return _r("none", "当日无有效放量看涨吞没")


def _check_b7(f: dict) -> dict:
    """缩量阴线创近期低点 → 标准放量锤子线(下影≥2倍实体,上影极短)。"""
    c, o, h, lows = f["c"], f["o"], f["h"], f["l"]
    n = f["n"]
    ratios = f["vol_ratio"]
    p = n - 2
    if p < 1:
        return _r("na", "数据不足")
    shrink = ratios[p] is not None and ratios[p] < SHRINK_VOL
    at_low = c[p] <= min(c[max(0, p - 10):p]) * 1.001
    down = c[p] < o[p]
    if not (shrink and at_low and down):
        return _r("none", "前一日非「缩量阴线创新低」")
    body = abs(c[-1] - o[-1])
    if body <= 0:
        return _r("none", "十字星,非标准锤子")
    lower = min(c[-1], o[-1]) - lows[-1]
    upper = h[-1] - max(c[-1], o[-1])
    rng = h[-1] - lows[-1]
    vol_ok = ratios[-1] is not None and ratios[-1] >= 1.2
    if lower >= 2 * body and upper <= 0.35 * body and rng > 0 and \
       (c[-1] - lows[-1]) / rng >= 0.6 and vol_ok:
        return _r("matched", f"标准锤子线(下影 {lower / body:.1f} 倍实体)且放量,"
                  "止跌形态有效性排序第一")
    return _r("none", "当日无标准放量锤子线")


def _check_b8(f: dict, opts: dict) -> dict:
    """板块突破日,成分股放量实体大阳突破最近压力(个股半边自动,板块半边人工)。"""
    c, o, h = f["c"], f["o"], f["h"]
    n = f["n"]
    ratios = f["vol_ratio"]
    breakout = None
    for b in (n - 1, n - 2):
        if b < 5:
            continue
        prior = [p["price"] for p in f["piv_highs"] if b - 40 <= p["idx"] < b]
        level = max(prior) if prior else max(h[max(0, b - 20):b])
        body = c[b] - o[b]
        upper = h[b] - max(c[b], o[b])
        if c[b] and ratios[b] is not None and ratios[b] >= EXPAND_VOL and body > 0 and \
           body / c[b] >= 0.03 and upper <= 0.3 * body and c[b] > level:
            breakout = b
            break
    if breakout is None:
        return _r("none", "近两日无「放量实体大阳突破最近压力」")
    ans = opts.get("sector_breakout")
    dates = f.get("dates") or [None] * n
    breakout_date = dates[breakout]
    if opts.get("sector_auto") and (
        breakout_date is None or breakout_date != opts.get("sector_date")
    ):
        return _r("manual", f"个股突破日期 {breakout_date or '未知'}，无同日板块证据"
                  "；可用 --sector-breakout yes/no 回答")
    detail = f"({opts['sector_detail']})" if opts.get("sector_detail") else ""
    if ans == "yes":
        return _r("matched", f"个股放量长阳突破成立,且确认所属板块当日突破{detail}")
    if ans == "no":
        return _r("none", f"个股突破成立但所属板块当日未突破{detail}")
    return _r("manual", "个股放量长阳突破成立;所属板块当日是否突破?"
              " 用 --sector-breakout yes/no 回答,或 --sector <行业名> 自动查")


def _check_b9(f: dict) -> dict:
    """回撤不破斐波那契 + RSI(6)<20 超卖 + 底背离 + 止跌形态,四者齐备。"""
    c, o, lows = f["c"], f["o"], f["l"]
    fib = f["fib"]
    parts = []
    ok_fib = fib is not None and c[-1] >= fib["f618"]
    parts.append(f"回撤守{round(fib['f618'], 2) if fib else 'N/A'}:"
                 f"{'✓' if ok_fib else '✗'}")
    r6 = f["rsi6_last"]
    ok_rsi = r6 is not None and r6 < 20
    parts.append(f"RSI6={r6 and round(r6, 1)}:{'✓' if ok_rsi else '✗'}")
    ok_div = f["bullish_div"] is not None
    parts.append(f"底背离:{'✓' if ok_div else '✗'}")
    body = abs(c[-1] - o[-1])
    lower = min(c[-1], o[-1]) - lows[-1]
    candle = (lower >= 1.5 * max(body, 1e-9)) or (c[-1] > o[-1] and c[-2] < o[-2]
                                                   and c[-1] >= o[-2])
    parts.append(f"止跌形态:{'✓' if candle else '✗'}")
    if ok_fib and ok_rsi and ok_div and candle:
        return _r("matched", "、".join(parts) + "(大结构上行未破)")
    return _r("none", "、".join(parts))


def _check_open_window(opts: dict) -> dict:
    """D12: 当前是否处于盘前 30 分钟(当地 9:00-9:30,开盘前最后一根半小时)。

    语义经用户确认:「开盘前半小时不买」= 盘前时段的 30 分钟(US 竞价前夜盘尾声
    9:00-9:30 ET / HK 竞价时段 9:00-9:30),不是开盘后的前 30 分钟。
    周末与 closed-calendar 休市日直接放行;港股台风临时停市不在日历内,自行留意。
    """
    now: datetime | None = opts.get("now")
    market = (opts.get("market") or "US").upper()
    if now is None:
        return _r("manual", "无法获取当前时间,盘前30分钟纪律请自行遵守")
    wd = now.weekday()
    if wd >= 5:
        return _r("clear", f"{'周六' if wd == 5 else '周日'}休市")
    if now.strftime("%Y-%m-%d") in (opts.get("closed_dates") or set()):
        return _r("clear", f"{now.strftime('%Y-%m-%d')} 为休市日")
    t = now.hour * 60 + now.minute
    if market in ("US", "HK"):
        if 9 * 60 <= t < 9 * 60 + 30:
            return _r("triggered", f"当前 {now.hour:02d}:{now.minute:02d}(当地),"
                     "处于盘前30分钟(9:00-9:30)")
        return _r("clear", f"当前 {now.hour:02d}:{now.minute:02d}(当地),"
                 "不在盘前30分钟(9:00-9:30)")
    return _r("manual", f"市场 {market} 开盘时段未内置,请自行判断")


def _et_utc_offset(d: datetime) -> int:
    """美东 UTC 偏移(纯算法,不依赖 zoneinfo/py3.9+): 夏令时 3月第二个周日
    2:00 起 -4,11月第一个周日 2:00 止回落 -5。"""
    def nth_weekday(year: int, month: int, weekday: int, n: int) -> int:
        # 该月第 n 个 weekday 的日期(weekday: 周一=0…周日=6)
        d0 = datetime(year, month, 1)
        first_wd = d0.weekday()
        return 1 + (weekday - first_wd) % 7 + 7 * (n - 1)

    y = d.year
    dst_start = datetime(y, 3, nth_weekday(y, 3, 6, 2), 2)   # 3月第2个周日
    dst_end = datetime(y, 11, nth_weekday(y, 11, 6, 1), 2)   # 11月第1个周日
    return -4 if dst_start <= d < dst_end else -5


# ---------------------------------------------------------------------------
# CLI 数据层
# ---------------------------------------------------------------------------

def _days_to_earnings(symbol: str, now: datetime | None = None) -> int | None:
    try:
        market = symbol.rsplit(".", 1)[-1] if "." in symbol else "US"
        buckets = get_finance_calendar(category="report", market=market,
                                       symbol=symbol, count=20)
        today = now.date() if now is not None else common.market_date(symbol)
        best = None
        for b in buckets or []:
            for info in b.get("infos", []):
                d = str(info.get("date", "")).replace(".", "-")[:10]
                try:
                    days = (datetime.strptime(d, "%Y-%m-%d").date() - today).days
                except ValueError:
                    continue
                if days >= 0 and (best is None or days < best):
                    best = days
        return best
    except Exception:
        return None


def _in_heat_rank(symbol: str) -> bool | None:
    try:
        market = "HK" if symbol.upper().endswith(".HK") else "US"
        keys = get_heat_rank_keys(market)
        if is_empty(keys):
            return None
        key = keys[0].get('key') if isinstance(keys[0], dict) else keys[0]
        if not key:
            return None
        data = get_heat_rank(str(key), count=20)
        # get_heat_rank 返回 {bmp, updated_at, lists:[...]}(键名是复数 lists)
        items = data.get("lists") or data.get("list") or data.get("items") or []
        target_ticker, _ = parse_underlying(symbol)
        for it in items:
            s = str(it.get("symbol") or counter_id_to_symbol(it.get("counter_id")) or it.get("counter_id") or "")
            if s and parse_underlying(s)[0] == target_ticker:
                return True
        return False
    except Exception:
        return None


def _is_half_day(info: dict) -> bool:
    """休市日历里的半日市条目:ext.holiday_type=half_day(或 date_type 标「半天」)。"""
    ext = info.get("ext") or {}
    kind = str(ext.get("holiday_type") or "").strip().lower()
    if kind:
        return kind == "half_day"
    return "半" in str(info.get("date_type") or "")


def _closed_dates(market: str) -> set[str]:
    """近端休市日(closed-calendar),D12 排除节假日。失败返回空集(仅剩周末规则)。

    ⚠️ 只收全日休市。日历里也有半日市条目(实测 2026-11-27、12-24 的
    holiday_type=half_day):那天市场照常 9:30 开盘、只是提前收盘,把它当休市日
    会让 D12 在半日市当天 9:00-9:30 误报「休市日放行」。
    """
    try:
        buckets = get_finance_calendar(category="closed", market=market, count=30)
        out: set[str] = set()
        for b in buckets or []:
            for info in b.get("infos", []):
                if not isinstance(info, dict) or _is_half_day(info):
                    continue
                ext = info.get("ext") or {}
                d = str(ext.get("holiday_date") or b.get("date") or "")[:10]
                d = d.replace(".", "-")
                if len(d) == 10:
                    out.add(d)
        return out
    except Exception:
        return set()


def _is_small_cap(symbol: str, threshold_usd: float,
                  price: float | None = None) -> bool | None:
    """static 的 total_shares × 现价;HK 按 7.8 折算美元。失败返回 None。"""
    try:
        rows = normalize_records(run_cli("static", symbol))
        if not rows:
            return None
        shares = to_float(rows[0].get("total_shares"))
        px = price or get_underlying_price(symbol)
        if not shares or not px:
            return None
        cap = shares * px
        if symbol.upper().endswith(".HK"):
            cap /= 7.8
        return cap < threshold_usd
    except Exception:
        return None


def _lookup_stock_industry_perf(symbol: str, market: str, sector: str | None = None) -> dict:
    """定位个股所属细分行业并读取 industry-rank 当日行业涨跌幅。

    解析优先级: ① 显式 --sector 指定; ② institution-rating 的 analyst.industry_name
    精确/模糊匹配 全量 industry-rank(140+ 细分行业); ③ leading_ticker 反查。
    """
    try:
        rows = get_industry_rank(market=market)
    except Exception:
        return {"matched": None, "industry_name": None, "chg": None, "error": "行业排行数据不可用"}

    cands = []
    for row in rows or []:
        cands.extend((row or {}).get("lists") or [])

    ind_name = ""
    hit = None
    if sector:
        key = sector.strip().lower()
        hit = next((i for i in cands if key in str((i or {}).get("name") or "").lower()), None)
    else:
        try:
            ir = get_institution_rating(symbol)
            ind_name = str(((ir or {}).get("analyst") or {}).get("industry_name") or "").strip()
        except Exception:
            ind_name = ""
        if ind_name:
            ind_low = ind_name.lower()
            hit = next((i for i in cands if str((i or {}).get("name") or "").strip().lower() == ind_low), None)
            if hit is None:
                hit = next(
                    (i for i in cands
                     for nm in [str((i or {}).get("name") or "").strip().lower()]
                     if nm and (ind_low in nm or nm in ind_low)),
                    None,
                )
        if hit is None:
            ticker, _ = parse_underlying(symbol)
            hit = next((i for i in cands
                        if str((i or {}).get("leading_ticker") or "").upper() == ticker), None)

    chg = to_float(hit.get("chg")) if isinstance(hit, dict) else None
    resolved_name = (hit.get("name") if isinstance(hit, dict) else None) or ind_name or None
    return {"matched": hit, "industry_name": resolved_name, "chg": chg, "error": None}


def _auto_sector_breakout(symbol: str, market: str, sector: str | None,
                          chg_pct: float, industry_info: dict | None = None) -> tuple[str | None, str]:
    """B8 板块半边自动化: 结合 institution-rating 行业归属与 industry-rank 当日板块涨幅榜。"""
    info = industry_info if industry_info is not None else _lookup_stock_industry_perf(symbol, market, sector)
    if info.get("error"):
        return None, info["error"]
    hit = info.get("matched")
    if not hit:
        if sector:
            return None, f"当日涨幅榜未见行业「{sector}」"
        if info.get("industry_name"):
            return None, f"当日涨幅榜未见所属行业「{info['industry_name']}」(可用 --sector <行业名> 指定)"
        return None, "无法定位该股所属行业(可用 --sector <行业名> 指定)"
    chg = info.get("chg")
    if chg is None:
        return None, f"行业「{hit.get('name')}」无当日涨幅数据"
    ok = chg >= chg_pct
    return ("yes" if ok else "no",
            f"行业「{hit.get('name')}」今日 {chg * 100:.1f}%,阈值 {chg_pct * 100:.0f}%")


def _auto_d11(symbol: str, price_info: dict | None, atr_pct: float,
              earnings_days: int | None) -> tuple[str, str] | None:
    """D11 自动分诊: 结合延长时段相对常规收盘的振幅 + 最新新闻标题 + 财报窗口。"""
    if not isinstance(price_info, dict) or not price_info:
        return None
    src = price_info.get("source")
    if src == "regular":
        return "clear", "当前处常规交易时段,无待消化盘前/盘后跳空"
    ext_px = to_float(price_info.get("price"))
    reg_px = to_float(price_info.get("regular_price"))
    if not (ext_px and reg_px and reg_px > 0):
        return None
    ext_chg = (ext_px - reg_px) / reg_px
    label = price_info.get("source_label") or "延长时段"
    eff_atr = atr_pct if (atr_pct and atr_pct > 0) else 0.02
    quiet_thr = min(0.015, max(0.008, 0.6 * eff_atr))
    shock_thr = max(0.03, 1.2 * eff_atr)

    if abs(ext_chg) <= quiet_thr:
        return "clear", f"{label}波动平稳({pct(ext_chg)},平稳阈值 ±{pct(quiet_thr)})"

    headline = ""
    try:
        news = get_symbol_news(symbol, count=2)
        for item in news or []:
            if isinstance(item, dict) and str(item.get("title") or "").strip():
                headline = str(item["title"]).strip()
                break
    except Exception:
        headline = ""

    news_note = f";最新新闻「{headline[:34]}」" if headline else ""
    earn_kw = ("earnings", "quarter", "q1 ", "q2 ", "q3 ", "q4 ", "财报", "业绩", "季报", "年报")
    near_earn = (earnings_days is not None and earnings_days <= 1) or any(
        k in headline.lower() for k in earn_kw
    )
    if abs(ext_chg) >= shock_thr and not near_earn:
        return ("triggered",
                f"{label}非财报窗口大幅异动 {pct(ext_chg)}(阈值 ±{pct(shock_thr)}){news_note}"
                ";若确属财报影响可用 --prepost-move no")
    tag = "(临近财报)" if near_earn else ""
    return ("manual",
            f"{label}波动 {pct(ext_chg)}{tag}{news_note}"
            ";请确认是否属非财报消息面异动(用 --prepost-move yes/no)")


def _auto_d6(symbol: str, f: dict, intraday_bar: bool,
             industry_info: dict | None = None) -> tuple[str, str] | None:
    """D6 自动排雷: 上一完整交易日未显著收跌、或跑赢所属行业/多数同行时自动放行。"""
    c = f.get("c") or []
    if intraday_bar:
        if len(c) < 3 or not c[-3]:
            return None
        day_ret = (c[-2] - c[-3]) / c[-3]
    else:
        if len(c) < 2 or not c[-2]:
            return None
        day_ret = (c[-1] - c[-2]) / c[-2]

    if day_ret >= -0.003:
        return "clear", f"上一完整交易日涨跌 {pct(day_ret)},未出现下跌领跌"

    if not intraday_bar and industry_info and industry_info.get("chg") is not None:
        ind_chg = industry_info["chg"]
        ind_name = industry_info.get("industry_name") or "所属行业"
        if day_ret >= ind_chg:
            return "clear", f"上一交易日 {pct(day_ret)},跑赢或持平「{ind_name}」({pct(ind_chg)}),非板块领跌"

    if not intraday_bar:
        try:
            val = get_valuation(symbol)
            peer_list = (((val or {}).get("peers") or {}).get("pe") or {}).get("list") or []
            target_sym = symbol.upper()
            peer_syms: list[str] = []
            for p in peer_list:
                if not isinstance(p, dict):
                    continue
                psym = str(p.get("symbol") or counter_id_to_symbol(p.get("counter_id") or "") or "").strip()
                if psym and psym.upper() != target_sym:
                    peer_syms.append(psym)
            if len(peer_syms) >= 4:
                p_quotes = get_batch_quotes(peer_syms[:12])
                peer_rets = [
                    chg / 100.0
                    for q in p_quotes.values()
                    for chg in [to_float((q or {}).get("change_percentage"))]
                    if chg is not None
                ]
                if len(peer_rets) >= 4:
                    worse = sum(1 for r in peer_rets if r < day_ret - 1e-6)
                    if worse / len(peer_rets) >= 0.30:
                        return ("clear",
                                f"上一交易日 {pct(day_ret)},表现优于 {worse}/{len(peer_rets)} 只抽样同行,非板块跌幅前10%")
                    return ("manual",
                            f"上一交易日 {pct(day_ret)},在 {len(peer_rets)} 只抽样同行中偏弱"
                            ";请确认是否居全板块跌幅前10%(用 --sector-top-decline yes/no)")
        except Exception:
            return None
    return None


# ---------------------------------------------------------------------------
# 风险定仓计算器 (Position Sizing)
# ---------------------------------------------------------------------------

MARKET_CURRENCY = {"US": "USD", "HK": "HKD", "CN": "CNY", "SH": "CNY", "SZ": "CNY", "SG": "SGD"}


def validate_sizing_inputs(capital: float | None, risk_pct: float, max_pos_pct: float) -> None:
    for name, value in (("risk-pct", risk_pct), ("max-pos-pct", max_pos_pct)):
        if not math.isfinite(value) or not 0 < value <= 100:
            raise ValueError(f"{name} 必须在 (0, 100] 之间")
    if capital is not None and (not math.isfinite(capital) or capital <= 0):
        raise ValueError("capital 必须为有限正数")


def unavailable_sizing(currency: str | None, source: str, reason: str) -> dict:
    return {"status": "unavailable", "currency": currency, "capital_source": source,
            "recommended_shares": 0, "reason": reason, "warnings": []}


def calc_position_sizing(
    entry_price: float | None,
    stop_price: float | None,
    capital: float | None,
    *,
    risk_pct: float = 1.0,
    max_pos_pct: float = 20.0,
    lot_size: int = 1,
    currency: str = "USD",
    buy_power: float | None = None,
    cash_max_qty: int | None = None,
    margin_max_qty: int | None = None,
    capital_source: str = "manual",
    ext_price: float | None = None,
) -> dict:
    """按单笔最大止损风险比例与单票仓位上限计算建议买入股数(含每手取整与账户可买核对)。"""
    validate_sizing_inputs(None, risk_pct, max_pos_pct)
    lot = common.nonnegative_count(lot_size)
    if not lot:
        return unavailable_sizing(currency, capital_source, "每手股数无效")
    if capital is None or not math.isfinite(capital) or capital <= 0:
        return unavailable_sizing(currency, capital_source, "未取得有效总资金")

    risk_budget = capital * (risk_pct / 100.0)
    max_notional = capital * (max_pos_pct / 100.0)
    if (entry_price is None or not math.isfinite(entry_price) or entry_price <= 0
            or stop_price is None or not math.isfinite(stop_price) or stop_price <= 0
            or stop_price >= entry_price):
        return {
            "status": "no_valid_stop", "capital": round(capital, 2),
            "currency": currency, "capital_source": capital_source,
            "risk_pct": risk_pct, "max_pos_pct": max_pos_pct, "lot_size": lot,
            "risk_budget": round(risk_budget, 2), "recommended_shares": 0,
            "reason": "缺少低于入场价的有效止损位,无法按风险定仓", "warnings": [],
        }

    risk_per_share = entry_price - stop_price
    by_risk = int(math.floor(risk_budget / risk_per_share))
    by_cap = int(math.floor(max_notional / entry_price))
    limiting = "risk_budget" if by_risk <= by_cap else "max_position_cap"
    raw_shares = max(0, min(by_risk, by_cap))
    rec_shares = (raw_shares // lot) * lot
    pos_val = round(rec_shares * entry_price, 2)
    pos_pct = round(pos_val / capital * 100.0, 2)
    max_loss = round(rec_shares * risk_per_share, 2)
    actual_risk_pct = round(max_loss / capital * 100.0, 2)

    warnings: list[str] = []
    if raw_shares > 0 and rec_shares == 0 and lot > 1:
        warnings.append(f"理论股数 {raw_shares} 不足 1 手({lot} 股)")
    if cash_max_qty is not None and cash_max_qty < rec_shares:
        m_txt = f",融资可买 {margin_max_qty} 股" if margin_max_qty is not None else ""
        warnings.append(f"当前账户现金可买上限 {cash_max_qty} 股{m_txt},低于模型建议 {rec_shares} 股")
    if ext_price is not None and ext_price <= stop_price:
        warnings.append(f"延长时段最新价 {ext_price} 已跌破止损 {stop_price:.2f},开盘前须重算止损与仓位")

    return {
        "status": "ok",
        "capital": round(capital, 2),
        "currency": currency,
        "capital_source": capital_source,
        "entry_price": round(entry_price, 4),
        "stop_price": round(stop_price, 4),
        "risk_per_share": round(risk_per_share, 4),
        "risk_pct": risk_pct,
        "max_pos_pct": max_pos_pct,
        "lot_size": lot,
        "risk_budget": round(risk_budget, 2),
        "shares_by_risk": by_risk,
        "shares_by_cap": by_cap,
        "limiting_factor": limiting,
        "recommended_shares": rec_shares,
        "position_value": pos_val,
        "position_pct": pos_pct,
        "max_loss_amount": max_loss,
        "actual_risk_pct": actual_risk_pct,
        "buy_power": buy_power,
        "cash_max_qty": cash_max_qty,
        "margin_max_qty": margin_max_qty,
        "warnings": warnings,
    }


def _resolve_sizing_for_symbol(
    symbol: str,
    market: str,
    entry_price: float | None,
    stop_price: float | None,
    ext_price: float | None,
    capital: float | None,
    use_account: bool,
    risk_pct: float,
    max_pos_pct: float,
    *,
    account_assets: dict | None = None,
) -> dict | None:
    if capital is None and not use_account:
        return None
    inst_ccy = MARKET_CURRENCY.get(market)
    cap_src = "manual" if capital is not None else "account_net_assets"
    if not inst_ccy:
        return unavailable_sizing(None, cap_src, "无法确定市场计价币种")
    lot = 1
    if market != "US":
        try:
            rows = normalize_records(run_cli("static", symbol))
        except common.LongbridgeCliError:
            rows = []
        row = next((r for r in rows if str(r.get('symbol') or symbol).upper() == symbol.upper()), {})
        lot = common.nonnegative_count(row.get('lot_size'))
        if not lot:
            return unavailable_sizing(inst_ccy, cap_src, "无法确认每手股数")
        if str(row.get('currency') or '').upper() != inst_ccy:
            return unavailable_sizing(inst_ccy, cap_src, "标的计价币种与资金币种不符或未知")

    cap = capital
    buy_power = cash_max_qty = margin_max_qty = None
    if cap is None and use_account:
        try:
            assets = get_account_assets(inst_ccy) if account_assets is None else account_assets
        except common.LongbridgeCliError:
            assets = {}
        if assets.get('currency') != inst_ccy:
            return unavailable_sizing(inst_ccy, cap_src, f"未取得 {inst_ccy} 账户资产")
        cap = to_float(assets.get("net_assets"))
        buy_power = to_float(assets.get("buy_power"))
        if account_assets is None and cap and cap > 0 and entry_price and entry_price > 0:
            try:
                mq = estimate_max_purchase_qty(symbol, entry_price)
                cash_max_qty = mq.get("cash_max_qty")
                margin_max_qty = mq.get("margin_max_qty")
            except Exception:
                cash_max_qty = margin_max_qty = None

    return calc_position_sizing(
        entry_price, stop_price, cap,
        risk_pct=risk_pct, max_pos_pct=max_pos_pct, lot_size=lot,
        currency=inst_ccy, buy_power=buy_power, cash_max_qty=cash_max_qty,
        margin_max_qty=margin_max_qty, capital_source=cap_src, ext_price=ext_price,
    )


# ---------------------------------------------------------------------------
# 输出渲染
# ---------------------------------------------------------------------------

_ICON = {"triggered": "❌", "clear": "✅", "manual": "❓", "matched": "🎯",
         "none": "—", "pass": "✅", "fail": "❌", "na": "—"}


def _price_note(info: dict | None, stop: float | None = None) -> str | None:
    """延长时段有更新的报价时,提示该报价未被日 K 规则采用;若已跌破建议止损则醒目告警。"""
    if not info or info.get("source") == "regular":
        return None
    clock = ""
    if info.get("time") is not None:
        clock = " 美东 " + info["time"].astimezone(common._market_tz("US", info["time"])).strftime("%H:%M")
    ext_px = to_float(info.get("price"))
    note = (f"参考价为最近常规时段价格;延长时段最新价 {info.get('price')}"
            f"({info.get('source_label')}价{clock})未用于日 K 规则")
    if stop is not None and ext_px is not None and ext_px <= stop:
        note += f"; ⚠️ 延长时段价已跌破建议止损 {stop:.2f},开盘须重新评估支撑"
    return note


def render(symbol: str, result: dict, price, generated: str) -> None:
    R = result["rules"]
    print(f"{'=' * 60}")
    # 参考价是常规时段的 last:常规时段内为实时价,盘前/盘后/夜盘为最近常规时段的收盘价
    source = "常规时段参考价" if result["price_source"] == "quote" else "最近日K收盘参考价"
    print(f"  {symbol} 入场纪律检查(28条军规)  {source} {price}  {generated}")
    if result.get("price_note"):
        print(f"  ℹ️ {result['price_note']}")
    reg = result.get("market_regime")
    if isinstance(reg, dict) and reg.get("regime") and reg.get("regime") != "unknown":
        print(f"  🧭 大盘环境: {reg.get('label', '')} — {reg.get('summary', '')}")
    if result.get("intraday_bar"):
        print("  ⚠️ 当日 K 线未收盘: 价格为盘中值,成交量未定 —— 量能类条件按未知处理,"
              "形态类判定为盘中暂定,收盘后复核")
    print(f"{'=' * 60}")
    print(f"\n  趋势背景: {result['context']}\n")
    print("  ◆ 下跌过程 12 不买:")
    for k in [f"D{i}" for i in range(1, 13)]:
        r = R[k]
        print(f"    {_ICON.get(r['status'], ' ')} [{k}] {RULE_NAMES[k]} — {r['evidence']}")
    print("  ◆ 上涨过程 6 不买:")
    for k in [f"U{i}" for i in range(1, 7)]:
        r = R[k]
        print(f"    {_ICON.get(r['status'], ' ')} [{k}] {RULE_NAMES[k]} — {r['evidence']}")
    print("  ◆ 候选买点形态:")
    for k in [f"B{i}" for i in range(10)]:
        r = R[k]
        print(f"    {_ICON.get(r['status'], ' ')} [{k}] {RULE_NAMES[k]} — {r['evidence']}")
    print(f"\n  {'─' * 56}")
    print(f"  结论: {result['verdict']}")
    for why in result["verdict_reasons"]:
        print(f"    · {why}")
    sz = result.get("position_sizing")
    if isinstance(sz, dict):
        print("\n  ◆ 风险定仓测算:")
        if sz.get("status") == "ok":
            lim = "单笔风险预算" if sz.get("limiting_factor") == "risk_budget" else "单票仓位上限"
            print(
                f"    建议股数: {sz['recommended_shares']} 股  |  "
                f"仓位金额: {sz['position_value']:,.2f} {sz['currency']} ({sz['position_pct']}%)"
            )
            print(
                f"    止损风险: -{sz['max_loss_amount']:,.2f} {sz['currency']} ({sz['actual_risk_pct']}%, 预算上限 {sz['risk_pct']}%)  |  "
                f"制约因素: {lim} (风控 {sz['shares_by_risk']} 股 / 仓限 {sz['shares_by_cap']} 股)"
            )
            if sz.get("cash_max_qty") is not None:
                print(f"    账户购买力上限: 现金可买 {sz['cash_max_qty']} 股 / 融资可买 {sz.get('margin_max_qty')}")
            for w in sz.get("warnings") or []:
                print(f"    ⚠️ {w}")
        else:
            print(f"    {sz.get('reason', '未生成定仓')}")
    print("\n  ⚠️ 形态识别为算法近似，请人工复核。")
    print("  人工项可用 --sector-top-decline/--recent-stopout/--familiar/")
    print("             --prepost-move/--sector-breakout yes|no 回答。")
    print("  B0 自定目标可用 --target-price。")
    print("  B8 板块可 --sector <行业名> 自动查当日涨幅(阈值 --sector-chg-pct)。")


def analyze(symbol: str, args) -> dict:
    market = symbol.rsplit(".", 1)[-1].upper() if "." in symbol else "US"
    cap_arg = getattr(args, "capital", None)
    use_acc = bool(getattr(args, "use_account", False))
    risk_pct = float(getattr(args, "risk_pct", 1.0))
    max_pos_pct = float(getattr(args, "max_pos_pct", 20.0))
    validate_sizing_inputs(cap_arg, risk_pct, max_pos_pct)
    if args.lookback <= 0 or not 0 <= args.max_stop_pct <= 100:
        raise ValueError("lookback 必须为正数，max-stop-pct 必须在 0 到 100 之间")
    if args.earnings_days is not None and args.earnings_days < 0:
        raise ValueError("earnings-days 不能为负数")
    min_stop_pct = float(getattr(args, "min_stop_pct", 0.0) or 0.0)
    if not math.isfinite(min_stop_pct) or not 0 <= min_stop_pct <= args.max_stop_pct:
        raise ValueError("min-stop-pct 必须在 0 到 max-stop-pct 之间")
    target = getattr(args, "target_price", None)
    if target is not None and (not math.isfinite(target) or target <= 0):
        raise ValueError("target-price 必须为有限正数")
    bars = get_kline_adjusted(symbol, count=260)
    latest_bar = bars[-1] if bars else None
    # 脏数据防线:任一 OHLC 缺失/为 None 的 K 线整根剔除(与 v0.5.3 对
    # calc_indicators 的处理同款),避免 float(None) 与指标错位
    bars = [b for b in bars if isinstance(b, dict)
            and all(to_float(b.get(k)) is not None for k in ("open", "close", "high", "low"))]
    if len(bars) < 30:
        raise RuntimeError(f"K线不足 30 根(实际 {len(bars)}),无法检查")
    latest_bar_valid = bars[-1] is latest_bar
    now = (datetime.strptime(args.now, "%Y-%m-%d %H:%M") if args.now
           else common.market_now(market))
    # 当日未收盘的 bar:价格照用(盘中实时值),成交量视为未定 —— 半天的量拿去算量比
    # 会一律判成「缩量」(2026-11-24 实测 09:31 ET 的量比 0.07),见 check_rules 的 data_quality
    intraday = kline_last_bar_in_progress(bars, symbol, now)
    if intraday:
        bars = bars[:-1] + [dict(bars[-1], volume=None)]
    f = build_features(bars, symbol)
    # 入场规则以日 K 为准:参考价取常规时段的 last(常规时段内即实时价)。盘前/盘后/夜盘
    # 的延长时段报价不用于日 K 规则 —— 支撑阻力、新低新高都是按常规时段收盘序列算的
    quote = to_float(regular_session_price(symbol, get_underlying_price(symbol)))
    price_info = get_underlying_price_info(symbol)
    live = quote is not None and math.isfinite(quote) and quote > 0
    price = quote if live else f["last"]
    opts = {
        "entry_price": price, "target_price": target, "quote_available": live,
        "latest_bar_valid": latest_bar_valid, "intraday_bar": intraday,
        "lookback": args.lookback, "max_stop_pct": args.max_stop_pct,
        "min_stop_pct": min_stop_pct,
        "sector_top_decline": args.sector_top_decline,
        "recent_stopout": args.recent_stopout,
        "familiar": args.familiar, "prepost_move": args.prepost_move,
        "sector_breakout": args.sector_breakout,
        "earnings_days": args.earnings_days,
        "in_heat": None if args.no_heat else _in_heat_rank(symbol),
        "smallcap": None if args.no_heat else _is_small_cap(symbol, args.smallcap_usd, price),
        "closed_dates": _closed_dates(market),
        "market": market,
    }
    opts["now"] = now
    if opts["earnings_days"] is None:
        opts["earnings_days"] = _days_to_earnings(symbol, opts["now"])
    industry_info = (
        _lookup_stock_industry_perf(symbol, market, args.sector)
        if (not args.sector_breakout or not args.sector_top_decline)
        else None
    )
    # B8 板块半边: 用户显式回答优先;否则结合 institution-rating 与 industry-rank 自动判定
    if not args.sector_breakout:
        ans, note = _auto_sector_breakout(symbol, market, args.sector,
                                          args.sector_chg_pct / 100.0,
                                          industry_info=industry_info)
        opts["sector_breakout"] = ans
        opts["sector_auto"] = True
        opts["sector_date"] = common.market_date(market)
        if note:
            opts["sector_detail"] = note
    if latest_bar_valid and not args.sector_top_decline:
        opts["d6_auto"] = _auto_d6(symbol, f, intraday, industry_info=industry_info)
    if not args.prepost_move and live:
        opts["d11_auto"] = _auto_d11(symbol, price_info, f["atr_pct"], opts["earnings_days"])

    regime_info = None
    if not getattr(args, "no_regime", True):
        try:
            regime_info = assess_market_regime(market, now=now)
        except Exception:
            regime_info = None
        if (getattr(args, "strict_regime", False) and isinstance(regime_info, dict)
                and (regime_info.get("regime") == "risk_off" or regime_info.get("tier1_24h"))):
            opts["regime_block"] = f"{regime_info.get('label', '')}: {regime_info.get('summary', '')}"

    result = check_rules(f, opts)
    ext_px = (to_float(price_info.get("price"))
              if isinstance(price_info, dict) and price_info.get("source") != "regular"
              else None)
    if not latest_bar_valid and (cap_arg is not None or use_acc):
        source = 'manual' if cap_arg is not None else 'account_net_assets'
        sizing = unavailable_sizing(MARKET_CURRENCY.get(market), source, '最新日 K 不完整，暂停定仓')
    else:
        sizing = _resolve_sizing_for_symbol(
            symbol, market, price, result["levels"]["support"], ext_px,
            cap_arg, use_acc, risk_pct, max_pos_pct,
        )
    result.update({"symbol": symbol, "price": price, "latest_bar_valid": latest_bar_valid,
                   "price_source": "quote" if live else "last_daily_close",
                   "price_note": _price_note(price_info, result["levels"]["support"]),
                   "underlying_price_info": price_info,
                   "market_regime": regime_info,
                   "position_sizing": sizing,
                   "intraday_bar": intraday,
                   "last_daily_close": f["last"],
                   "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                   "smallcap": opts["smallcap"],
                   "disclaimer": "纪律清单参考。候选形态为启发式，未校准样本外胜率。"})
    if args.output_json:
        print_json(result)
    else:
        render(symbol, result, price, result["generated_at"])
    return result


# ---------------------------------------------------------------------------
# 离线自检(--demo,无需登录)
# ---------------------------------------------------------------------------

def _bar(o, c, h=None, lo=None, vol=1_000_000):
    return {"open": o, "close": c,
            "high": h if h is not None else max(o, c) * 1.004,
            "low": lo if lo is not None else min(o, c) * 0.996,
            "volume": vol}


def _demo(output_json: bool = False) -> None:
    """三个合成场景: 阴跌新低 / 超买疯涨 / 突破回踩,验证引擎方向性。"""
    scenes = {}

    bars = [_bar(100, 99.8) for _ in range(80)]
    p = 99.0
    for i in range(6):
        bars.append(_bar(p, p - 0.9, vol=900_000 + i * 50_000))
        p -= 0.95
    scenes["阴跌创新低"] = bars

    bars = [_bar(50, 50.2) for _ in range(60)]
    p = 50.5
    for _ in range(25):
        bars.append(_bar(p, p * 1.03, vol=1_500_000))
        p *= 1.03
    scenes["急涨超买"] = bars

    bars = [_bar(99, 100) for _ in range(40)]
    bars[20] = _bar(101, 102, h=103.5, vol=1_200_000)
    bars += [_bar(99.5, 100.2) for _ in range(8)]
    bars.append(_bar(101.5, 105.5, h=106, vol=3_000_000))
    bars += [_bar(104.6, 104.9, vol=1_200_000), _bar(104.4, 104.8, vol=1_100_000),
             _bar(104.5, 105.0, vol=1_000_000)]
    scenes["放量突破后缩量回踩"] = bars

    results = {}
    for name, bs in scenes.items():
        r = check_rules(build_features(bs))
        results[name] = r
        if output_json:
            continue
        tri = ",".join(r["triggered"]) or "无"
        mat = ",".join(r["matched"]) or "无"
        print(f"  {name}: 背景={r['context']} 触发不买={tri} 买点={mat}"
              f" → {r['verdict']}")
    if output_json:
        print_json(results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="入场纪律检查器(28条军规: 12+6不买 与 10 买点)")
    parser.add_argument("symbol", nargs="?", help="标的代码,如 AAPL.US / 0700.HK")
    parser.add_argument("--json", action="store_true", dest="output_json")
    parser.add_argument("--lookback", type=int, default=60,
                        help="「近期」新低/新高回看天数(默认60)")
    parser.add_argument("--max-stop-pct", type=float, default=8.0,
                        help="止损距离承受力上限%%(默认8,超出判不买)")
    parser.add_argument("--min-stop-pct", type=float, default=0.0,
                        help="最小止损距离下限%%(默认0不启用;过窄止损易被日内噪音扫出)")
    parser.add_argument("--target-price", type=float, help="手动指定盈亏比闸门目标价")
    parser.add_argument("--sector-top-decline", choices=["yes", "no"],
                        help="D6: 昨日板块内跌幅是否前10%%")
    parser.add_argument("--recent-stopout", choices=["yes", "no"],
                        help="D8: 是否刚止损不久")
    parser.add_argument("--familiar", choices=["yes", "no"], help="D9: 是否熟悉该标的")
    parser.add_argument("--prepost-move", choices=["yes", "no"],
                        help="D11: 盘前盘后是否有非财报消息面异动")
    parser.add_argument("--sector-breakout", choices=["yes", "no"],
                        help="B8: 所属板块当日是否突破(显式回答,优先于自动判定)")
    parser.add_argument("--sector", help="B8: 指定行业名(如 半导体),自动查当日板块涨幅")
    parser.add_argument("--sector-chg-pct", type=float, default=3.0,
                        help="B8 板块突破阈值%%(默认3,当日板块涨幅≥此值视为突破日)")
    parser.add_argument("--smallcap-usd", type=float, default=2_000_000_000,
                        help="D10 小市值阈值,美元(默认20亿;HK按7.8折算)")
    parser.add_argument("--earnings-days", type=int,
                        help="手动指定距下次财报天数(跳过日历查询)")
    parser.add_argument("--no-heat", action="store_true",
                        help="跳过热度榜与市值查询(D10转人工)")
    parser.add_argument("--no-regime", action="store_true", default=False,
                        help="跳过大盘环境与 3 星宏观催化评估(加速)")
    parser.add_argument("--strict-regime", action="store_true", default=False,
                        help="严控模式: 当大盘处于 Risk-Off 或 24h 内有 Tier-1 宏观时直接阻断买入")
    parser.add_argument("--capital", type=float, default=None,
                        help="风险定仓: 指定账户总资金(按 --risk-pct 与止损距算建议股数)")
    parser.add_argument("--use-account", action="store_true", default=False,
                        help="风险定仓: 自动读取只读 Longbridge 账户净资产与 max-qty 可买上限")
    parser.add_argument("--risk-pct", type=float, default=1.0,
                        help="风险定仓: 单笔止损最多亏总资金百分比(默认 1.0%%)")
    parser.add_argument("--max-pos-pct", type=float, default=20.0,
                        help="风险定仓: 单票最大仓位占总资金百分比(默认 20.0%%)")
    parser.add_argument("--now", help="覆盖当前市场当地时间,格式 'YYYY-MM-DD HH:MM'")
    parser.add_argument("--demo", action="store_true", help="离线合成数据自检")
    args = parser.parse_args()

    if args.demo:
        _demo(output_json=args.output_json)
        sys.exit(0)
    if not args.symbol:
        parser.error("需要 symbol(或使用 --demo)")
    try:
        analyze(args.symbol, args)
    except Exception as e:
        print_error("入场纪律检查", str(e))
        sys.exit(1)
