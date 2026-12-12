"""全套技术指标计算(MA/MACD/RSI/BOLL/KDJ/ATR/OBV/MFI + 信号检测)。

基于前复权日 K 线(--adjust forward)本地计算,覆盖常用技术面分析需求:
  均线族: MA5/10/20/60/120/250 + EMA12/26
  动量族: MACD(12,26,9), RSI(14), KDJ(9,3,3), ROC(20), Williams %R, CCI(20)
  波动族: Bollinger(20,2), ATR(14)
  量能族: OBV(含20期斜率), MFI(14), 量比
  统计族: 52周位置, 最大回撤, 区间累计收益

信号检测(近几根K线内):
  - MA 多头/空头排列(MA5>MA20>MA60)
  - MA5/MA20 金叉/死叉
  - MACD 金叉/死叉 + 柱体收缩
  - KDJ 金叉/死叉 + 超买超卖(>80/<20)
  - 突破/跌破 20 日唐奇安通道
  - 价格站上/跌破 MA250(年线)

用法:
    python calc_indicators.py AAPL.US
    python calc_indicators.py AAPL.US --count 300 --json
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from common import (  # noqa: E402
    bar_market_date,
    get_kline_adjusted,
    kline_last_bar_in_progress,
    previous_us_session,
    print_display_table,
    print_error,
    print_json,
    to_float,
    us_trading_day,
)
from indicators import (  # noqa: E402
    atr,
    bollinger,
    cci,
    donchian,
    ema,
    kdj,
    macd,
    max_drawdown,
    mfi,
    obv,
    position_in_range,
    roc,
    rsi,
    sma,
    sma_series,
    total_return,
    volume_ratio,
    williams_r,
)

MA_PERIODS = (5, 10, 20, 60, 120, 250)


def _ma_position(price: float, ma: float | None) -> str:
    """均线相对位置标签。ma 为 None(历史不足算不出)时必须 N/A——
    裸 else 会把「算不出」误标成「价格在均线下方」。"""
    if ma is None:
        return "N/A"
    return "上方 🟢" if price > ma else "下方 🔴"


def _daily_rows(klines: list[dict], symbol: str) -> tuple[list, dict]:
    if not klines:
        raise ValueError(f'无 K 线数据({symbol})')
    # 缺量只影响量能指标。价格或日期无效时保留原始末行身份。
    rows = []
    dated = any(isinstance(k, dict) and any(f in k for f in ('time', 'date', 'timestamp')) for k in klines)
    day = previous_day = None
    for i, bar in enumerate(klines):
        k = bar if isinstance(bar, dict) else {}
        day = bar_market_date(k.get('time') or k.get('timestamp') or k.get('date'), symbol)
        if day and previous_day and day <= previous_day:
            raise ValueError(f'日 K 日期重复或乱序({day})')
        previous_day = day or previous_day
        close, high, low, opening = (to_float(k.get(key)) for key in ('close', 'high', 'low', 'open'))
        if (close is None or high is None or low is None or opening is None or low <= 0
                or not (low <= close <= high and low <= opening <= high) or (dated and not day)):
            continue
        rows.append((close, high, low, to_float(k.get('volume')), day, i))
    latest_valid = bool(rows and rows[-1][5] == len(klines) - 1)
    quality = {
        'symbol': symbol, 'bars_received': len(klines), 'bars': len(rows),
        'dropped_bars': len(klines) - len(rows), 'latest_bar_valid': latest_valid,
        'as_of': rows[-1][4].isoformat() if rows and rows[-1][4] else None,
        'latest_bar_date': day.isoformat() if day else None,
    }
    return rows, quality


def _full_year(rows: list, symbol: str, received: int) -> bool:
    if len(rows) < 252 or rows[-252][5] != received - 252:
        return False
    if not symbol.upper().endswith('.US'):
        return True
    dates = [r[4] for r in rows[-252:]]
    if not all(dates) or not us_trading_day(dates[-1]):
        return False
    return all(dates[i - 1] == previous_us_session(dates[i]) for i in range(1, len(dates)))


def compute_all(symbol: str, count: int = 300) -> dict:
    """拉取前复权 K 线并计算全套指标。返回结构化 dict(供其他脚本复用)。"""
    return compute_from_bars(symbol, get_kline_adjusted(symbol, count=count))


def compute_from_bars(symbol: str, klines: list[dict], *, closed: bool = False) -> dict:
    """实时分析和历史回放共享。回放调用方须只传截至信号日已收盘的 K 线。"""
    rows, quality = _daily_rows(klines, symbol)
    if not quality['latest_bar_valid']:
        unavailable = dict.fromkeys(('high', 'low', 'position', 'near_high', 'near_low'))
        return {**quality, 'price': None, 'signals': [], 'unavailable_reason': '最新日 K 价格或日期无效',
                'obv': dict.fromkeys(('obv', 'slope_20', 'rising_20')), 'position_52w': unavailable,
                'position_52w_complete': False, 'position_window_bars': 0, 'volume_ratio': None,
                'mfi14': None, 'rsi14': None, 'atr14': None, 'ma': dict.fromkeys(f'ma{p}' for p in MA_PERIODS)}
    closes = [r[0] for r in rows]
    highs = [r[1] for r in rows]
    lows = [r[2] for r in rows]
    vols = [r[3] if r[3] is not None and r[3] >= 0 else None for r in rows]
    if not closes or len(closes) < 30:
        raise ValueError(f"K 线数据不足,无法计算指标({symbol})")

    # 当日未收盘的 bar:价格照用(盘中值),成交量未定 —— 半天的量拿去算量比会一律
    # 判成「缩量」(2026-11-24 实测 09:30 ET 刚开盘时量比 0.07)。量比因此不可得;
    # 依赖成交量存量的 OBV / MFI 改按已收盘的 K 线算(截至上一根收盘)。
    intraday = not closed and kline_last_bar_in_progress(klines, symbol)
    if intraday:
        vols[-1] = None
    used = len(closes) - 1 if intraday else len(closes)
    closes_v, highs_v, lows_v, vols_v = (closes[:used], highs[:used], lows[:used], vols[:used])

    price = closes[-1]

    # 均线族
    mas = {f"ma{p}": sma(closes, p) for p in MA_PERIODS}
    emas = {"ema12": ema(closes, 12), "ema26": ema(closes, 26)}

    # 动量/波动/量能/统计
    m = macd(closes)
    k9 = kdj(highs, lows, closes)
    boll = bollinger(closes)
    a = atr(highs, lows, closes)
    valid_vols = [v for v in vols_v if v is not None]
    ob = (obv(closes_v, valid_vols) if len(valid_vols) == used and any(valid_vols[-20:])
          else {"obv": None, "slope_20": None, "rising_20": None})
    mfi_window = [v for v in vols_v[-14:] if v is not None]
    ratio_window = [v for v in vols[-6:] if v is not None]
    actual_range = position_in_range(highs, lows, closes)
    window = min(252, len(rows))
    complete = _full_year(rows, symbol, len(klines))
    pos = actual_range if complete else dict.fromkeys(actual_range)
    dc = donchian(highs, lows, 20)
    prior_dc = donchian(highs[:-1], lows[:-1], 20)

    indicators = {
        **quality,
        'price': price,
        'position_window_bars': window,
        'position_52w_complete': complete,
        'position_actual': actual_range,
        "ma": mas,
        "ema": emas,
        "macd": m,
        "rsi14": rsi(closes),
        "kdj": k9,
        "bollinger": boll,
        "atr14": a,
        "atr_pct": (a / price * 100) if a is not None and price > 0 else None,
        "obv": ob,
        # MFI 的第一根仅提供前一日典型价格，从第二根开始使用成交量。
        'mfi14': (mfi(highs_v[-15:], lows_v[-15:], closes_v[-15:], [0.0, *mfi_window])
                  if len(mfi_window) == 14 and any(mfi_window) else None),
        'volume_ratio': volume_ratio(ratio_window) if len(ratio_window) == 6 else None,
        "intraday_bar": intraday,
        "roc20": roc(closes, 20),
        "williams_r14": williams_r(highs, lows, closes),
        "cci20": cci(highs, lows, closes),
        "position_52w": pos,
        "donchian20": dc,
        "donchian20_prior": prior_dc,
        "max_drawdown": max_drawdown(closes),
        "total_return_pct": total_return(closes),
    }

    indicators["signals"] = _detect_signals(closes, mas, m, k9, prior_dc, pos)
    return indicators


def _detect_signals(closes: list[float], mas: dict, m: dict, k9: dict,
                    dc: dict, pos: dict) -> list[str]:
    """汇总技术信号(看多/看空),按强度排序。"""
    sig: list[str] = []
    price = closes[-1]
    ma5, ma20, ma60 = mas.get("ma5"), mas.get("ma20"), mas.get("ma60")
    ma250 = mas.get("ma250")

    # 均线排列
    if ma5 and ma20 and ma60:
        if ma5 > ma20 > ma60:
            sig.append("🟢 MA 多头排列(MA5>MA20>MA60)")
        elif ma5 < ma20 < ma60:
            sig.append("🔴 MA 空头排列(MA5<MA20<MA60)")
    # MA5/20 交叉(近 5 根)
    s5 = sma_series(closes, 5)
    s20 = sma_series(closes, 20)
    for i in range(max(1, len(closes) - 5), len(closes)):
        a0, b0 = s5[i - 1], s20[i - 1]
        a1, b1 = s5[i], s20[i]
        if a0 is not None and b0 is not None and a1 is not None and b1 is not None:
            if a0 <= b0 and a1 > b1:
                sig.append("🟢 MA5/MA20 金叉(近5根)")
            elif a0 >= b0 and a1 < b1:
                sig.append("🔴 MA5/MA20 死叉(近5根)")
    # 年线
    if ma250 and price:
        sig.append("🟢 价格站上 MA250 年线" if price > ma250 else "🔴 价格跌破 MA250 年线")
    # MACD
    if m.get("cross") == "golden":
        sig.append("🟢 MACD 金叉(近3根)")
    elif m.get("cross") == "death":
        sig.append("🔴 MACD 死叉(近3根)")
    if m.get("hist") is not None:
        if m["hist"] > 0 and m.get("hist_rising"):
            sig.append("🟢 MACD 红柱扩张")
        elif m["hist"] < 0 and m.get("hist_rising") is False:
            sig.append("🔴 MACD 绿柱扩张")
    # KDJ
    if k9.get("cross") == "golden":
        sig.append("🟢 KDJ 金叉")
    elif k9.get("cross") == "death":
        sig.append("🔴 KDJ 死叉")
    if k9.get("k") is not None:
        if k9["k"] > 80:
            sig.append("🟡 KDJ 超买(>80,注意回调)")
        elif k9["k"] < 20:
            sig.append("🟡 KDJ 超卖(<20,注意反弹)")
    # 通道突破
    if dc.get("upper") and closes[-1] > dc["upper"]:
        sig.append("🟢 突破 20 日新高")
    if dc.get("lower") and closes[-1] < dc["lower"]:
        sig.append("🔴 跌破 20 日新低")
    # 52 周位置
    p = pos.get("position")
    if p is not None:
        if pos.get("near_high"):
            sig.append("🟡 逼近 52 周新高(动量强,但注意追高风险)")
        elif pos.get("near_low"):
            sig.append("🟡 贴近 52 周新低(超跌,需确认反转)")
    return sig


def _format(value: float | None, spec: str) -> str:
    return format(value, spec) if value is not None else "N/A"


def show_indicators(symbol: str, count: int = 300, output_json: bool = False) -> dict:
    ind = compute_all(symbol, count=count)

    if output_json:
        print_json(ind)
        return ind

    if not ind['latest_bar_valid']:
        print(f"{symbol} {ind['unavailable_reason']}，指标 N/A，暂停信号，最近有效日 {ind['as_of'] or '未知'}")
        return ind
    print(f"{symbol} 技术指标全景(现价 {ind['price']},{ind['bars']} 根日K,前复权)")
    print(f"  截至 {ind['as_of'] or '日期未知'}，原始 {ind['bars_received']} 根，剔除 {ind['dropped_bars']} 根")
    if ind.get("intraday_bar"):
        print("  ⚠️ 最后一根为当日未收盘 K 线: 价格类指标为盘中值;成交量未定,量比不计算,"
              "OBV / MFI 按已收盘 K 线(截至上一根收盘)")
    print()
    print("【均线】")
    ma_rows = [{"均线": k.upper(), "值": round(v, 2) if v is not None else "N/A",
                "价格位置": _ma_position(ind["price"], v)}
               for k, v in ind["ma"].items()]
    print_display_table(ma_rows, columns=["均线", "值", "价格位置"])
    print()
    print("【动量】")
    m, k9, b = ind["macd"], ind["kdj"], ind["bollinger"]
    rows = [
        {"指标": "MACD(12,26,9)", "值": f"DIF={_format(m['dif'], '.3f')} DEA={_format(m['dea'], '.3f')} 柱={_format(m['hist'], '.3f')}"},
        {"指标": "RSI(14)", "值": f"{ind['rsi14']:.1f}" if ind["rsi14"] is not None else "N/A"},
        {"指标": "KDJ(9,3,3)", "值": f"K={_format(k9['k'], '.1f')} D={_format(k9['d'], '.1f')} J={_format(k9['j'], '.1f')}"},
        {"指标": "ROC(20)", "值": f"{ind['roc20']:.2f}%" if ind["roc20"] is not None else "N/A"},
        {"指标": "Williams %R", "值": f"{ind['williams_r14']:.1f}" if ind["williams_r14"] is not None else "N/A"},
        {"指标": "CCI(20)", "值": f"{ind['cci20']:.1f}" if ind["cci20"] is not None else "N/A"},
    ]
    print_display_table(rows, columns=["指标", "值"])
    print()
    print("【波动】")
    rows = [
        {"指标": "BOLL(20,2)", "值": f"上轨 {_format(b['upper'], '.2f')} / 中轨 {_format(b['mid'], '.2f')} / 下轨 {_format(b['lower'], '.2f')}"},
        {"指标": "BOLL 带宽", "值": f"{b['bandwidth']:.1f}%" if b["bandwidth"] is not None else "N/A"},
        {"指标": "%B(带内位置)", "值": f"{_format(b['percent_b'], '.2f')}(0=下轨,0.5=中轨,1=上轨)"},
        {"指标": "ATR(14)", "值": (f"{ind['atr14']:.2f}({ind['atr_pct']:.2f}%/日)"
                                  if ind["atr14"] is not None and ind["atr_pct"] is not None
                                  else "N/A")},
    ]
    print_display_table(rows, columns=["指标", "值"])
    print()
    print("【量能】")
    ob = ind["obv"]
    ob_text = _format(ob["obv"], ",.0f")
    slope = ob["slope_20"]
    if slope is not None:
        direction = "↑" if slope > 0 else "↓" if slope < 0 else "→"
        ob_text += f"(20期斜率{direction})"
    rows = [
        {"指标": "OBV", "值": ob_text},
        {"指标": "MFI(14)" + (",截至上根收盘" if ind.get("intraday_bar") else ""),
         "值": f"{ind['mfi14']:.1f}" if ind["mfi14"] is not None else "N/A"},
        {"指标": "量比(5日)",
         "值": (f"{ind['volume_ratio']:.2f}" if ind["volume_ratio"] is not None
                else "N/A(当日未收盘)" if ind.get("intraday_bar") else "N/A")},
    ]
    print_display_table(rows, columns=["指标", "值"])
    print()
    p52 = ind['position_actual']
    label = '52周' if ind['position_52w_complete'] else f"最近 {ind['position_window_bars']} 根有效日 K"
    print('【位置】')
    print(f"  {label}区间: {_format(p52['low'], '.2f')} ~ {_format(p52['high'], '.2f')},当前位于 {_format(p52['position'], '.1f')}% 分位")
    print(f"  区间最大回撤: {ind['max_drawdown']*100:.1f}%  累计收益: {ind['total_return_pct']:+.1f}%")
    print()
    print(f"【信号】(共 {len(ind['signals'])} 条)")
    for s in ind["signals"]:
        print(f"  {s}")
    return ind


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="全套技术指标(MA/MACD/RSI/BOLL/KDJ/ATR/OBV等)")
    parser.add_argument("symbol", help="标的代码,如 AAPL.US / 700.HK")
    parser.add_argument("--count", type=int, default=300, help="K 线根数(默认 300,覆盖年线)")
    parser.add_argument("--json", action="store_true", dest="output_json", help="输出 JSON 格式")
    args = parser.parse_args()
    try:
        show_indicators(args.symbol, count=args.count, output_json=args.output_json)
    except Exception as e:
        print_error("技术指标", str(e))
        sys.exit(1)
