"""VWAP 分析(现价 vs 当日成交量加权均价)。

数据源为分时累计均价。指定日期缺数据时按同日分钟 K 的累计成交额和成交量重算。

比较日内价格与数据源均价的位置，计算有效分钟中高于均价的比例。

用法:
    python get_vwap_analysis.py AAPL.US
    python get_vwap_analysis.py AAPL.US --date 20260819   # 查历史某日
    python get_vwap_analysis.py AAPL.US --json
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import date as trading_date
from datetime import datetime

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

import common  # noqa: E402
from common import (  # noqa: E402
    UTC,
    get_history_bars,
    get_intraday,
    print_error,
    print_json,
    to_float,
)


def _bar_time(row: dict, symbol: str) -> float | None:
    value = row.get("timestamp") or row.get("time")
    numeric = to_float(value)
    if numeric is not None:
        return numeric / 1000 if abs(numeric) >= 1e12 else numeric
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    try:
        return (parsed if parsed.tzinfo else common.market_now(symbol, parsed)).timestamp()
    except (OSError, OverflowError, ValueError):
        return None


def _ordered(rows: list[dict], symbol: str, day: trading_date | None, session: str) -> list[dict]:
    """按分钟去重并校验目标交易日，避免错日数据参与累计。"""
    if day is None and all(row.get('time') is None and row.get('timestamp') is None for row in rows):
        return rows  # 无时间戳的旧响应仅支持行内指标。
    regular_us = session == 'intraday' and symbol.upper().endswith('.US')
    ordered = {}
    for row in rows:
        stamp = _bar_time(row, symbol)
        if stamp is None:
            continue
        try:
            local = common.market_now(symbol, datetime.fromtimestamp(stamp, tz=UTC))
        except (OverflowError, OSError, ValueError):
            continue
        if day and local.date() != day:
            continue
        if regular_us:
            close_minute = 13 * 60 if common.us_early_close(local.date()) else 16 * 60
            if not 570 <= local.hour * 60 + local.minute < close_minute or not common.us_trading_day(local.date()):
                continue
        ordered[int(stamp // 60)] = (local.date(), row)
    if not day and ordered and session == 'intraday':
        day = ordered[max(ordered)][0]
    return [row for _, (local_day, row) in sorted(ordered.items()) if not day or local_day == day]


def _rebuild(symbol: str, day: trading_date, session: str) -> list[dict]:
    bars = _ordered(get_history_bars(symbol, day, '1m', session), symbol, day, session)
    rows = []
    amount = volume = 0.0
    for bar in bars:
        size = to_float(bar.get('volume'))
        turnover = to_float(bar.get('turnover'))
        if (size is None or turnover is None or size < 0 or turnover < 0
                or (size == 0) != (turnover == 0)):
            raise ValueError('分钟 K 成交额或成交量无效，无法重算累计 VWAP')
        volume += size
        amount += turnover
        rows.append({**bar, 'price': bar.get('close'), 'avg_price': amount / volume if volume else None})
    return rows


def _coverage(rows: list[dict], symbol: str, day: trading_date | None, session: str) -> dict:
    """时间完整率与成交量对账独立于价格、均价两列的配对率。"""
    stats: dict[str, float | None] = {
        'expected_minutes': None, 'missing_minutes': None, 'time_coverage_pct': None,
        'minute_volume': None, 'daily_volume': None, 'volume_coverage_pct': None,
    }
    if not day or session != 'intraday':
        return stats
    if symbol.upper().endswith('.US') and common.us_trading_day(day):
        minutes = 210 if common.us_early_close(day) else 390
        now = common.market_now(symbol)
        if day == now.date():
            minutes = min(minutes, max(0, now.hour * 60 + now.minute - 570 + 1))
        slots = set()
        for row in rows:
            stamp = _bar_time(row, symbol)
            if stamp is not None:
                local = common.market_now(symbol, datetime.fromtimestamp(stamp, tz=UTC))
                slot = local.hour * 60 + local.minute - 570
                if local.date() == day and 0 <= slot < minutes:
                    slots.add(slot)
        if minutes:
            stats.update(expected_minutes=minutes, missing_minutes=minutes - len(slots),
                         time_coverage_pct=round(100 * len(slots) / minutes, 2))
    volumes = [to_float(r.get('volume')) for r in rows]
    valid = [v for v in volumes if v is not None and v >= 0]
    if len(valid) != len(rows):
        return stats
    stats['minute_volume'] = sum(valid)
    try:
        daily = get_history_bars(symbol, day, 'day')
    except common.LongbridgeCliError:
        return stats
    total = to_float(daily[0].get('volume')) if len(daily) == 1 else None
    if total is not None and total >= 0:
        stats['daily_volume'] = total
        if total:
            stats['volume_coverage_pct'] = round(sum(valid) / total * 100, 2)
    return stats


def analyze(symbol: str, date: str | None = None, output_json: bool = False,
            session: str = "intraday") -> dict:
    if session not in ("intraday", "all"):
        raise ValueError("session 必须为 intraday 或 all")
    target_day = None
    if date is not None:
        try:
            target_day = datetime.strptime(date, '%Y%m%d' if len(date) == 8 else '%Y-%m-%d').date()
        except ValueError as exc:
            raise ValueError('日期须为 YYYYMMDD 或 YYYY-MM-DD') from exc
    arg = target_day.strftime('%Y%m%d') if target_day else None
    source = 'intraday'
    rows = (get_intraday(symbol, date=arg) if session == 'intraday'
            else get_intraday(symbol, date=arg, session=session))
    rows = _ordered(rows, symbol, target_day, session)
    if target_day and (not rows or (to_float(rows[-1].get('avg_price')) or 0) <= 0
                       or (to_float(rows[-1].get('price')) or 0) <= 0):
        rows = _rebuild(symbol, target_day, session)
        source = 'kline_history_1m'
    if not rows:
        raise ValueError(f'无匹配交易日的分钟线数据({symbol}, {date or "当日"})')
    last_ts = _bar_time(rows[-1], symbol)
    bar_date = (common.market_date(symbol, datetime.fromtimestamp(last_ts, tz=UTC))
                if last_ts is not None else None)
    today_mkt = common.market_date(symbol)
    is_prior_session = bool(date is None and bar_date is not None and bar_date < today_mkt)
    resolved_date = date or (bar_date.isoformat() if bar_date is not None else "today")

    stats = _coverage(rows, symbol, bar_date, session)
    last = rows[-1]
    price = to_float(last.get("price"))
    vwap = to_float(last.get("avg_price"))
    if price is None or vwap is None or min(price, vwap) <= 0:
        raise ValueError("最新分钟线缺少有效的 price/avg_price 字段")

    dev_pct = (price / vwap - 1) * 100
    vwap_trend = None
    if last_ts is not None:
        target = last_ts - 30 * 60
        prior = next((r for r in reversed(rows) if _bar_time(r, symbol) == target), None)
        vwap_30m_ago = to_float(prior.get("avg_price")) if prior is not None else None
        if vwap_30m_ago is not None and vwap_30m_ago > 0:
            vwap_trend = "上行" if vwap > vwap_30m_ago else ("下行" if vwap < vwap_30m_ago else "走平")

    pairs = [(to_float(r.get("price")), to_float(r.get("avg_price"))) for r in rows]
    valid_pairs = [(p, avg) for p, avg in pairs if p is not None and avg is not None and min(p, avg) > 0]
    above_ratio = sum(p > avg for p, avg in valid_pairs) / len(valid_pairs) * 100
    below_ratio = sum(p < avg for p, avg in valid_pairs) / len(valid_pairs) * 100
    coverage = len(valid_pairs) / len(rows)

    # 仅为分时采样价范围，不能替代完整盘中最高/最低成交价。
    prices = [p for p, _ in pairs if p is not None and p > 0]
    day_high, day_low = max(prices), min(prices)
    vwap_pos = (vwap - day_low) / (day_high - day_low) * 100 if day_high > day_low else None

    if coverage < 0.8 or len(valid_pairs) < 2 or (stats['time_coverage_pct'] is not None
                                                 and stats['time_coverage_pct'] < 80):
        verdict = "⚪ 有效分钟不足，无法判断日内强弱"
    elif dev_pct > 0.15 and above_ratio >= 60:
        verdict = "🟢 价格持续位于 VWAP 上方"
    elif dev_pct < -0.15 and below_ratio >= 60:
        verdict = "🔴 价格持续位于 VWAP 下方"
    else:
        verdict = "⚪ VWAP 附近拉锯或方向不明确"

    result = {
        "symbol": symbol,
        "date": resolved_date,
        "session": session,
        "is_prior_session": is_prior_session,
        "points": len(rows),
        "price": price,
        "vwap": round(vwap, 3),
        "deviation_pct": round(dev_pct, 2),
        "above_vwap_ratio_pct": round(above_ratio, 1),
        "valid_points": len(valid_pairs),
        "coverage_pct": round(coverage * 100, 1),
        "vwap_trend_30m": vwap_trend,
        "day_high": day_high,
        "day_low": day_low,
        "vwap_pos_in_day_range_pct": round(vwap_pos, 1) if vwap_pos is not None else None,
        "verdict": verdict,
        'source': source,
        'trading_date': bar_date.isoformat() if bar_date else None,
        **stats,
        'note': ('按同日分钟 K 累计成交额除以累计成交量重算。' if source == 'kline_history_1m'
                 else '采用分时接口累计均价。') + '配对率、时间完整率和分钟量与日线量之比分开列示，成交量口径可能不同。',
    }

    if output_json:
        print_json(result)
        return result

    session_tag = ",上一交易日常规时段" if is_prior_session else ""
    if session == "all":
        session_tag += ",含延长时段"
    print(f"{symbol} VWAP 分析({resolved_date}{session_tag},{len(rows)} 分钟)")
    if is_prior_session:
        print(f"  ⚠️ 当前常规时段尚未开盘,以上为 {resolved_date} 常规时段数据;查看盘前/盘后/夜盘实时分时请加 --session all")
    px_label = "分时末价" if (is_prior_session or date) else "现价"
    print(f"  {px_label}: {price}   VWAP: {round(vwap, 3)}   偏离: {dev_pct:+.2f}%")
    position = f"{vwap_pos:.0f}%" if vwap_pos is not None else "N/A"
    print(f"  分时采样价区间: {day_low} ~ {day_high}(VWAP 相对位置 {position})")
    print(f"  有效分钟中价格在 VWAP 上方: {above_ratio:.0f}%(覆盖 {coverage:.0%})"
          f"   VWAP 近30分钟: {vwap_trend or 'N/A'}")
    time_pct, volume_pct = stats['time_coverage_pct'], stats['volume_coverage_pct']
    time_text = 'N/A' if time_pct is None else f'{time_pct:.2f}%'
    volume_text = 'N/A' if volume_pct is None else f'{volume_pct:.2f}%'
    print(f'  数据来源 {source}，时间完整率 {time_text}，分钟量/日线量 {volume_text}')
    print(f"  判断: {verdict}")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="VWAP 分析(现价 vs 当日均价)")
    parser.add_argument("symbol", help="标的代码,如 AAPL.US")
    parser.add_argument('--date', default=None, help='历史日期 YYYYMMDD 或 YYYY-MM-DD')
    parser.add_argument("--session", default="intraday", choices=["intraday", "all"],
                        help="交易时段: intraday(仅常规,默认) | all(含盘前盘后夜盘)")
    parser.add_argument("--json", action="store_true", dest="output_json", help="输出 JSON 格式")
    args = parser.parse_args()
    try:
        analyze(args.symbol, date=args.date, output_json=args.output_json, session=args.session)
    except Exception as e:
        print_error("VWAP 分析", str(e))
        sys.exit(1)
