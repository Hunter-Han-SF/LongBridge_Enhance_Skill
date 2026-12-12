"""按行权价的未平仓量(OI)+ P/C OI 比率 + OI 墙(原生数据)。

数据源: longbridge calc-index 按合约批量查询(实测可一次多合约,静默跳过无数据合约)。
这是 chain 之外唯一的按行权价 OI 数据源:
  - P/C OI 比率(存量仓位口径,比成交量口径更反映真实持仓倾向)
  - OI 墙 = OI 最大的行权价(比成交量代理更接近真实支撑/阻力)
  - 原生 delta/gamma(服务端计算,非 BS 近似)

默认查询全链标准合约。可用 --range 或 --max-strikes 显式限制查询，结果会显示覆盖率。

用法:
    python get_option_oi.py MSFT.US                        # 最近到期日
    python get_option_oi.py MSFT.US --date 2026-09-18     # 指定到期日
    python get_option_oi.py MSFT.US --range 0.15 --max-strikes 40 --json
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from common import (  # noqa: E402
    get_chain_oi,
    get_option_expirations,
    get_underlying_price,
    get_underlying_price_info,
    price_source_note,
    print_display_table,
    print_error,
    print_json,
)


def analyze(symbol: str, date: str | None = None, near_atm_pct: float | None = None,
            max_strikes: int | None = None, output_json: bool = False) -> dict:
    price = get_underlying_price(symbol)
    if not price:
        raise ValueError(f"无法获取 {symbol} 现价")
    if date is None:
        exps = get_option_expirations(symbol)
        if not exps:
            raise ValueError(f"{symbol} 无可用到期日(仅美股支持)")
        date = exps[0]

    data = get_chain_oi(symbol, date, near_atm_pct=near_atm_pct, max_strikes=max_strikes)
    if not data.get("oi_mode") and not data.get("oi_contracts_valid"):
        raise ValueError(f"无有效 OI 数据，缺失 {data.get('oi_contracts_missing', 0)} 份合约")

    strikes = data["strikes"]
    rows = []
    for s in sorted(strikes):
        v = strikes[s]
        total = None if None in (v['call_oi'], v['put_oi']) else v['call_oi'] + v['put_oi']
        rows.append({
            "strike": s,
            "call_oi": v["call_oi"],
            "put_oi": v["put_oi"],
            "total_oi": total,
            "put_heavy": round(v["put_oi"] / total, 2) if total else None,
            "call_delta": v["call_delta"],
            "put_delta": v["put_delta"],
        })

    # OI 墙(优先价外持仓:Put 取 <=现价,Call 取 >=现价;该侧无数据时放宽到全部行权价)
    puts = [r for r in rows if r['put_oi']] if data.get('total_put_oi') else []
    calls = [r for r in rows if r['call_oi']] if data.get('total_call_oi') else []
    put_candidates = [r for r in puts if r["strike"] <= price] or puts
    call_candidates = [r for r in calls if r["strike"] >= price] or calls
    put_wall = max(put_candidates, key=lambda r: r["put_oi"]) if put_candidates else None
    call_wall = max(call_candidates, key=lambda r: r["call_oi"]) if call_candidates else None

    def _wall_pos(strike: float, side: str) -> str:
        if strike == price or not price:
            return "ATM"
        if side == "put":
            if strike < price:
                return "下方支撑"
            pct = (strike - price) / price * 100
            return f"位于现价上方 {pct:.1f}%,非下方支撑"
        if strike > price:
            return "上方阻力"
        pct = (price - strike) / price * 100
        return f"位于现价下方 {pct:.1f}%,非上方阻力"

    put_wall_pos = _wall_pos(put_wall["strike"], "put") if put_wall else None
    call_wall_pos = _wall_pos(call_wall["strike"], "call") if call_wall else None
    pc = data.get("pc_oi_ratio")

    if pc is None:
        pc_label = "N/A"
    elif pc > 1.0:
        pc_label = "偏空(put 持仓占优)"
    elif pc < 0.6:
        pc_label = "偏多(call 持仓占优)"
    else:
        pc_label = "中性"

    scope = "局部样本" if data.get('truncated') else "全部标准行权价"
    result = {
        **{k: data.get(k) for k in ('strikes_total', 'strike_range', 'truncated', 'oi_contracts_valid',
                                    'oi_contracts_missing', 'oi_coverage_pct')},
        "symbol": symbol,
        "expiry": date,
        "underlying_price": price,
        "underlying_price_source": get_underlying_price_info(symbol),
        "strikes_queried": data["strikes_queried"],
        "total_call_oi": data["total_call_oi"],
        "total_put_oi": data["total_put_oi"],
        "pc_oi_ratio": pc,
        "pc_oi_label": pc_label,
        "put_oi_wall": {"strike": put_wall["strike"], "oi": put_wall["put_oi"], "position": put_wall_pos} if put_wall else None,
        "call_oi_wall": {"strike": call_wall["strike"], "oi": call_wall["call_oi"], "position": call_wall_pos} if call_wall else None,
        "oi_table": rows,
        "note": f"{scope}。覆盖率按全部标准合约计算，缺侧不报持仓比。",
    }

    if output_json:
        print_json(result)
        return result

    print(f"{symbol} 期权 OI 分布(到期 {date},现价 {price}{price_source_note(symbol)},查询 {data['strikes_queried']} 档)")
    def count_text(value):
        return f"{value:,}" if value is not None else "N/A"

    print(f"  {scope} {data.get('strike_range')}，全链覆盖 {data.get('oi_coverage_pct')}%，"
          f"查询中缺失 {data.get('oi_contracts_missing')} 份")
    print(f"  Call OI 合计: {count_text(data['total_call_oi'])}   Put OI 合计: {count_text(data['total_put_oi'])}"
          f"   P/C OI 比率: {pc if pc is not None else 'N/A'} → {pc_label}")
    if put_wall:
        print(f"  🟢 Put OI 墙: {put_wall['strike']}(持仓 {put_wall['put_oi']:,},{put_wall_pos})")
    if call_wall:
        print(f"  🔴 Call OI 墙: {call_wall['strike']}(持仓 {call_wall['call_oi']:,},{call_wall_pos})")
    print()
    # 只显示 OI 最大的前 15 档
    top = sorted(rows, key=lambda r: r["total_oi"] or 0, reverse=True)[:15]
    top.sort(key=lambda r: r["strike"])
    print("OI 集中档(top 15 by total OI):")
    print_display_table(
        [{"行权价": r["strike"], "Call OI": count_text(r['call_oi']), "Put OI": count_text(r['put_oi']),
          "Put 占比": r["put_heavy"]} for r in top],
        columns=["行权价", "Call OI", "Put OI", "Put 占比"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="按行权价 OI + P/C OI 比率 + OI 墙(原生)")
    parser.add_argument("symbol", help="正股代码,如 MSFT.US")
    parser.add_argument("--date", default=None, help="到期日 YYYY-MM-DD(默认最近)")
    parser.add_argument("--range", type=float, dest="near_atm_pct", help="可选，现价上下比例")
    parser.add_argument("--max-strikes", type=int, help="可选，最多查询行权价数")
    parser.add_argument("--json", action="store_true", dest="output_json", help="输出 JSON 格式")
    args = parser.parse_args()
    try:
        analyze(args.symbol, date=args.date, near_atm_pct=args.near_atm_pct,
                max_strikes=args.max_strikes, output_json=args.output_json)
    except Exception as e:
        print_error("期权 OI", str(e))
        sys.exit(1)
