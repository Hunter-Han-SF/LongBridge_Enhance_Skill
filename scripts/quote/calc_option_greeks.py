"""多腿组合期权 Greeks 加权(B 档·计算)。

对应 Futu: get_option_quote(多腿) / get_option_strategy_analysis(Greeks 部分)

输入: 多条期权腿 [{underlying, expiry, strike, type, action, quantity}, ...]
组合 Greeks = Σ (单股 Greeks × 方向符号 × 合约数量 × 100)
  - BUY 的腿用 +1,SELL 的腿用 -1
  - 支持正股腿(type=STOCK,delta=100 股/手,其余 Greeks 为 0),
    可直接分析 get_option_strategy.py 生成的 COLLAR / COVERED_CALL

Greeks 优先使用原生报价，缺失时由 BS 回退；只汇总同标的敞口。

用法:
    # Straddle: 买入 1 张 ATM Call + 1 张 ATM Put
    python calc_option_greeks.py '[{"underlying":"AAPL.US","expiry":"2026-08-14","strike":315,"type":"CALL","action":"BUY","quantity":1},{"underlying":"AAPL.US","expiry":"2026-08-14","strike":315,"type":"PUT","action":"BUY","quantity":1}]'
    python calc_option_greeks.py legs.json --json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from common import print_error, print_json, to_float  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from get_option_quote import get_quote  # noqa: E402


def _load_legs(source: str) -> list[dict]:
    """从 JSON 字符串或文件路径加载腿列表。"""
    try:
        if os.path.isfile(source):
            with open(source, encoding="utf-8") as f:
                return json.load(f)
        return json.loads(source)
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取组合腿 JSON，{exc}") from exc


def calc_portfolio_greeks(legs: list[dict], rate: float = 0.045) -> dict:
    if not legs:
        raise ValueError("腿列表为空")

    if len({str(leg["underlying"]).upper() for leg in legs}) != 1:
        raise ValueError("组合 Greeks 仅汇总同标的敞口")

    detail = []
    totals = {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0, "rho": 0.0}
    sign_map = {"BUY": 1, "SELL": -1}
    missing: dict[str, list[str]] = {}
    backfilled_count = 0

    for leg in legs:
        ul = leg["underlying"]
        expiry = leg["expiry"]
        ot = str(leg["type"]).upper()
        action = str(leg.get('action', 'BUY')).upper()
        qty = to_float(leg.get("quantity", 1))
        if action not in sign_map:
            raise ValueError("组合腿动作必须为 BUY 或 SELL")
        if qty is None or qty <= 0:
            raise ValueError("组合腿数量必须为有限正数")
        sign = sign_map[action]

        # 正股腿(COLLAR/COVERED_CALL 策略生成):delta = 100 股/手,其余 Greeks 恒为 0
        if ot in ("STOCK", "SHARE", "UNDERLYING"):
            weighted = {"delta": 100.0 * sign * qty, "gamma": 0.0,
                        "theta": 0.0, "vega": 0.0, "rho": 0.0}
            for k in totals:
                totals[k] += weighted[k]
            detail.append({
                "leg": f"{action} {qty}× {ul} 正股",
                "iv_pct": None,
                "delta": round(weighted["delta"], 4),
                "gamma": 0.0,
                "theta": 0.0,
                "theta_source": "n/a",
                "vega": 0.0, "rho": 0.0,
            })
            continue

        strike = to_float(leg.get("strike"))
        if ot not in ("C", "CALL", "P", "PUT") or strike is None or strike <= 0:
            raise ValueError("期权腿需要有效的类型和行权价")
        q = get_quote(ul, expiry, strike, ot, rate=rate, output_json=False, quiet=True)
        greeks = q.get('greeks') or {}

        leg_label = f"{action} {qty}× {ul} {expiry} {strike} {ot}"
        theta_source = q.get("theta_source")
        theta_invalid = theta_source in ("dead_zero", None)
        if theta_source == "bs_backfill":
            backfilled_count += 1

        contributions = {}
        for key in totals:
            value = to_float(greeks.get(key))
            if value is None or (key == 'theta' and theta_invalid):
                missing.setdefault(key, []).append(leg_label)
                contributions[key] = None
            else:
                weighted_value = value * sign * qty * 100
                totals[key] += weighted_value
                contributions[key] = round(weighted_value, 4)
        detail.append({
            "leg": leg_label,
            "iv_pct": q.get('iv_pct'),
            "theta_source": theta_source,
            "backfilled_greeks": q.get('backfilled_greeks', []),
            **contributions,
        })

    portfolio_greeks = {k: None if k in missing else round(v, 4) for k, v in totals.items()}
    invalid_theta_legs = missing.get('theta', [])

    result = {
        "legs": len(legs),
        "detail": detail,
        "portfolio_greeks": portfolio_greeks,
        "theta_valid": not invalid_theta_legs,
        "interpretation": _interpret(portfolio_greeks, len(invalid_theta_legs)),
        "missing_greeks": missing,
        "note": "逐项加权，任一腿缺值时该项合计为 N/A。theta 按日，vega 按 IV 每变化 1 个百分点计。",
    }
    if invalid_theta_legs:
        result["theta_invalid_legs"] = invalid_theta_legs
    if backfilled_count:
        result["theta_backfilled_legs"] = backfilled_count
    return result


def _interpret(g: dict, invalid_theta_count: int = 0) -> str:
    parts = []
    if g['delta'] is None:
        parts.append('Delta 无有效数据')
    elif abs(g["delta"]) < 0.1:
        parts.append("Delta 中性(方向风险小)")
    elif g["delta"] > 0:
        parts.append(f"看多敞口(delta={g['delta']:.2f})")
    else:
        parts.append(f"看空敞口(delta={g['delta']:.2f})")
    if g.get("theta") is None:
        parts.append(f"theta 无有效数据({invalid_theta_count} 条腿无法补算)")
    elif g['theta'] == 0:
        parts.append('theta 为零')
    elif g["theta"] > 0:
        parts.append(f"时间衰减有利(theta=+{g['theta']:.2f}/日)")
    else:
        parts.append(f"时间衰减不利(theta={g['theta']:.2f}/日)")
    if g['vega'] is None:
        parts.append('Vega 无有效数据')
    elif g['vega'] == 0:
        parts.append('vega 为零')
    elif g["vega"] > 0:
        parts.append(f"看多波动(vega=+{g['vega']:.2f})")
    else:
        parts.append(f"看空波动(vega={g['vega']:.2f})")
    return "; ".join(parts)


def main():
    parser = argparse.ArgumentParser(description="多腿组合期权 Greeks 加权")
    parser.add_argument("legs", help="腿列表:JSON 字符串或 .json 文件路径")
    parser.add_argument("--rate", type=float, default=0.045, help="无风险利率")
    parser.add_argument("--json", action="store_true", dest="output_json", help="输出 JSON 格式")
    args = parser.parse_args()
    try:
        legs = _load_legs(args.legs)
        result = calc_portfolio_greeks(legs, rate=args.rate)
        if args.output_json:
            print_json(result)
        else:
            print(f"组合 Greeks({result['legs']} 腿)")
            print("  各腿明细:")
            def display(value):
                return 'N/A' if value is None else str(value)

            for d in result["detail"]:
                iv_str = f"IV={d['iv_pct']}%" if d.get('iv_pct') is not None else (
                    '正股' if d['theta_source'] == 'n/a' else 'IV=N/A')
                print(f"    {d['leg']}  {iv_str}  delta={display(d['delta'])} "
                      f"theta={display(d['theta'])} vega={display(d['vega'])}")
            pg = result['portfolio_greeks']
            print("  组合计:")
            units = {'theta': ' /日', 'vega': ' /1%IV', 'rho': ' /1%rate'}
            for key, value in pg.items():
                print(f"    {key:<5} = {display(value)}{units.get(key, '')}")
            print(f"  解读: {result['interpretation']}")
    except Exception as e:
        print_error("组合 Greeks", str(e))
        sys.exit(1)


if __name__ == "__main__":
    main()
