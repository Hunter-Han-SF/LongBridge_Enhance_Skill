"""计算 Gamma Exposure (GEX) 和 Gamma 翻转点。

权重口径(自动选择):
  ✅ 优先 **真实 OI**(calc-index 按合约查询,存量持仓口径,与主流 GEX 一致)
  ⬇️ OI 不可用时回退 **成交量代理**(输出已标注)

gamma 口径:优先用合约 IV / chain IV 按 BS 重算(服务端 calc-index 的 gamma 仅 3 位小数,有持仓的虚值腿会被舍入成 0),缺失 IV 时才以服务端 gamma 兜底。

GEX 含义:
  - Gamma 衡量 delta 对标的价格变化的敏感度
  - GEX = Σ(gamma × 权重 × 100 × spot² × 0.01),按 call(+)/put(-) 加权
    (符号来自模型对仓位方向的约定，不能从 OI 验证真实仓位方向)
  - GEX 使用 Call 正 / Put 负的仓位方向假设，OI 不含净做市商头寸
  - 成交量加权是备用代理，不能代表存量持仓
  - Gamma 翻转点(Zero Gamma Level): 该模型下 GEX 正负号发生变化的价位

用法:
    python calc_gex.py MSFT.US --date 2026-09-18
    python calc_gex.py MSFT.US --date 2026-09-18 --rate 0.045 --json
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from common import (  # noqa: E402
    bs_greeks,
    days_to_years,
    get_chain_oi,
    get_option_chain,
    get_underlying_price,
    get_underlying_price_info,
    is_empty,
    option_volume_weights,
    price_source_note,
    print_display_table,
    print_error,
    print_json,
    to_float,
)


def _leg_gamma(price, strike, tenor, rate, side, contract, quote):
    """只从同侧合约或链上取 IV。原生 gamma 可用于当前值，不能外推剖面。"""
    for source, data in (('bs_contract_iv', contract), ('bs_chain_iv', quote)):
        iv = to_float(data.get(f'{side}_iv'))
        if iv and iv > 0:
            gamma = bs_greeks(price, strike, tenor, rate, iv, side[0].upper())['gamma']
            return gamma, iv, source
    native = to_float(contract.get(f'{side}_gamma'))
    if native is not None and native >= 0:
        return native, None, 'native'
    return None, None, 'none'


def calc_gex(
    symbol: str,
    date: str,
    rate: float = 0.045,
    output_json: bool = False,
) -> dict:
    price = get_underlying_price(symbol)
    if not price:
        raise ValueError(f"无法获取 {symbol} 现价")
    chain = get_option_chain(symbol, date)
    if is_empty(chain):
        raise ValueError(f"{symbol} 在 {date} 无期权链数据")

    T = days_to_years(date)
    if T <= 0:
        raise ValueError(f"到期日 {date} 已过期或为今天,GEX 计算无意义")

    # 权重口径:优先真实 OI(calc-index),回退成交量代理
    # gamma 口径:优先 BS(合约 IV → chain IV),仅缺 IV 时以服务端 gamma 兜底(仅 3 位小数)
    oi_data = get_chain_oi(symbol, date)
    mode = "oi" if oi_data.get("oi_mode") else "volume"

    strikes = oi_data.get('strikes') or {}
    quotes = {to_float(r.get('strike')): r for r in chain if r.get('standard') is not False}
    weights = ([(s, v['call_oi'], v['put_oi']) for s, v in strikes.items()]
               if mode == 'oi' else option_volume_weights(chain))
    rows = []
    profile = {}
    gamma_sources = {'bs_contract_iv': 0, 'bs_chain_iv': 0, 'native': 0, 'none': 0}
    missing = []
    total = 0.0
    for strike, calls, puts in sorted(weights):
        if not calls and not puts:
            continue
        row: dict = {'strike': strike}
        profile[strike] = {'call_oi': calls, 'put_oi': puts}
        net = 0.0
        complete = True
        for side, weight, sign in (('call', calls, 1), ('put', puts, -1)):
            gamma, iv, source = _leg_gamma(price, strike, T, rate, side,
                                           strikes.get(strike, {}), quotes.get(strike, {}))
            gamma_sources[source] += 1
            profile[strike][f'{side}_iv'] = iv
            row[f'{side}_gamma'] = round(gamma, 6) if gamma is not None else None
            row[f'{side}_oi'] = weight if mode == 'oi' else None
            if mode == 'volume':
                row[f'{side}_vol'] = weight
            if weight and gamma is None:
                missing.append({'strike': strike, 'side': side})
                row[f'{side}_gex'] = None
                complete = False
                continue
            # 每张 100 股，按标的变化 1% 的口径计算。
            contribution = sign * gamma * weight * price ** 2 if gamma is not None else 0.0
            row[f'{side}_gex'] = round(contribution, 0)
            net += contribution
        row['net_gex'] = round(net, 0) if complete else None
        rows.append(row)
        total += net
    total_gex = None if missing else round(total, 0)
    label = '缺少有效 Gamma，暂停汇总' if missing else _gex_label(total)
    zero_gamma = _find_flip_profile(profile, price, T, rate) if mode == 'oi' else None

    weight_note = ('✅ 真实 OI 加权(calc-index)' if mode == 'oi'
                   else '⚠️ OI 不完整或无持仓，使用当日成交量代理')
    labels = {'bs_contract_iv': 'BS gamma(合约IV)', 'bs_chain_iv': 'chain IV',
              'native': '服务端 gamma(仅3位小数,仅作兜底)', 'none': '缺少 Gamma'}
    gamma_note = ' / '.join(f'{labels[k]} {count} 条' for k, count in gamma_sources.items() if count)

    result = {
        "symbol": symbol,
        "expiry": date,
        "underlying_price": price,
        "underlying_price_source": get_underlying_price_info(symbol),
        "rate": rate,
        "T_years": round(T, 4),
        "weight_mode": mode,
        "oi_coverage_pct": oi_data.get('oi_coverage_pct'),
        "oi_contracts_missing": oi_data.get('oi_contracts_missing'),
        "gamma_sources": gamma_sources,
        "missing_gamma_legs": missing,
        "total_gex": total_gex,
        "total_gex_label": label,
        "zero_gamma_level": zero_gamma,
        "volume_min_abs_contribution_strike": _find_zero_gamma(rows, price) if mode == 'volume' and not missing else None,
        "strikes_analyzed": len(rows),
        "per_strike": rows,
        "note": f"{weight_note};{gamma_note}。按 Call 正 / Put 负假设计算。OI 和成交量均不提供做市商净仓位。",
    }

    if output_json:
        print_json(result)
        return result

    print(f"{symbol} Gamma Exposure 分析(到期 {date},现价 {price}{price_source_note(symbol)})")
    print(f"  权重口径: {weight_note}")
    print(f"  gamma 来源: {gamma_note}")
    print(f"  剩余时间: {T*365:.0f} 天")
    total_text = f'{total_gex:,.0f}' if total_gex is not None else 'N/A'
    print(f"  总 GEX: {total_text}  → {label}")
    print(f"  Gamma 翻转点: {zero_gamma if zero_gamma else '数据不足或未检测到明确翻转'}")
    print()
    top = sorted((r for r in rows if r['net_gex'] is not None), key=lambda x: abs(x['net_gex']), reverse=True)[:8]
    top.sort(key=lambda x: x["strike"])
    print("Gamma 贡献最大的行权价(top 8 by |net_gex|):")
    print_display_table(
        [{"行权价": r["strike"], "call_γ": r["call_gamma"], "put_γ": r["put_gamma"],
          "call_w": r.get('call_vol', r['call_oi']), "put_w": r.get('put_vol', r['put_oi']),
          "net_GEX": f"{r['net_gex']:,.0f}"} for r in top],
        columns=["行权价", "call_γ", "put_γ", "call_w", "put_w", "net_GEX"])
    return result


def _gex_label(total_gex: float) -> str:
    """总 GEX 解读。"""
    if total_gex > 0:
        return "正 GEX（方向假设下）"
    if total_gex < 0:
        return "负 GEX（方向假设下）"
    return "中性"


def _find_zero_gamma(rows: list[dict], spot: float) -> float | None:
    """[已弃用的启发式] 找 net_gex 绝对值最小且接近现价的 strike。

    仅作为成交量回退模式(无 IV 无法重算剖面)时使用;OI 模式请用
    _find_flip_profile(基于 GEX 剖面插值)。
    """
    if not rows:
        return None
    near_spot = [r for r in rows if abs(r["strike"] - spot) / spot < 0.3]
    candidates = near_spot or rows
    closest = min(candidates, key=lambda x: abs(x["net_gex"]))
    return closest["strike"]


def _nearest_sign_crossing(xs, ys, spot):
    """确认两端异号后，保留采样零点或取零区间内离现价最近的位置。"""
    crossings = []
    previous = None
    first_zero = last_zero = None
    if len(xs) != len(ys):
        raise ValueError('GEX 采样价与计算值数量不一致')
    for index, x in enumerate(xs):
        y = ys[index]
        if y == 0:
            if first_zero is None:
                first_zero = x
            last_zero = x
            continue
        if previous is not None:
            x0, y0 = previous
            if (y0 < 0 < y) or (y0 > 0 > y):
                if first_zero is None or last_zero is None:
                    crossings.append(x0 - y0 * (x - x0) / (y - y0))
                else:
                    crossings.append(min(last_zero, max(first_zero, spot)))
        previous = x, y
        first_zero = last_zero = None
    return min(crossings, key=lambda x: abs(x - spot), default=None)


def _find_flip_profile(oi_strikes: dict, price: float, T: float,
                       rate: float, range_pct: float = 0.20,
                       steps: int = 120) -> float | None:
    """单到期日 GEX 剖面插值翻转点(sticky-strike IV + BS gamma 重算)。

    对 ±range_pct 的候选价位网格逐点算总 GEX,在符号变化处线性插值,
    取离现价最近的穿越点 —— 替代旧的"找 |net_gex| 最小行权价"启发式。
    """
    legs = []
    for s, v in oi_strikes.items():
        for side in ('call', 'put'):
            oi = v[f'{side}_oi']
            if oi:
                iv = to_float(v[f'{side}_iv'])
                if not iv or iv <= 0:
                    return None
                legs.append((s, iv, float(oi), side[0].upper()))
    if not legs:
        return None
    # 翻转点可能远离现价(深度价内持仓重的标的可达 -20% 以上),自动扩域重试
    best = None
    for rng in dict.fromkeys((range_pct, min(range_pct * 1.5, 0.40), 0.40)):
        lo, hi = price * (1 - rng), price * (1 + rng)
        dx = (hi - lo) / steps
        xs = [lo + i * dx for i in range(steps + 1)]
        ys = [
            sum((1 if side == "C" else -1)
                * bs_greeks(x, strike, T, rate, iv, side)["gamma"] * oi
                for strike, iv, oi, side in legs) * 100 * x * x * .01
            for x in xs
        ]
        best = _nearest_sign_crossing(xs, ys, price)
        if best is not None:
            break
    return round(best, 2) if best is not None else None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Gamma Exposure (GEX) 分析")
    parser.add_argument("symbol", help="正股代码,如 AAPL.US")
    parser.add_argument("--date", required=True, help="到期日 YYYY-MM-DD")
    parser.add_argument("--rate", type=float, default=0.045, help="无风险利率(默认 0.045)")
    parser.add_argument("--json", action="store_true", dest="output_json", help="输出 JSON 格式")
    args = parser.parse_args()
    try:
        calc_gex(args.symbol, args.date, rate=args.rate, output_json=args.output_json)
    except Exception as e:
        print_error("GEX 分析", str(e))
        sys.exit(1)
