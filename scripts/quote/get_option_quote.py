"""单合约期权报价 + Greeks(A 档原生 + B 档 BS 计算)。

对应 Futu: get_option_quote / get_snapshot(期权)

用长桥合约代码查询原生报价和 calc-index，链上报价可作补充。
优先采用有效的原生 Greeks，仅在参数齐备时用 Black-Scholes 补算缺失项。
theta 按日，vega 及 rho 分别按 IV 及利率每变化 1 个百分点计。
旧版 CLI 可能返回固定近零 theta，补算或失效状态见 theta_source。

用法:
    python get_option_quote.py AAPL.US 2026-08-14 315 CALL
    python get_option_quote.py AAPL.US 2026-08-14 315 CALL --json
    python get_option_quote.py AAPL.US 2026-08-14 315 CALL --rate 0.045
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from common import (  # noqa: E402
    LongbridgeCliError,
    bs_greeks,
    bs_price,
    build_lbr_option_symbol,
    build_occ_code,
    days_to_years,
    get_option_contract_metrics,
    get_underlying_price,
    get_underlying_price_info,
    nonnegative_count,
    parse_underlying,
    price_source_note,
    print_error,
    print_json,
    run_cli,
    to_float,
)
from common import get_option_chain_rows as get_option_chain  # noqa: E402

_GREEKS = ('delta', 'gamma', 'theta', 'vega', 'rho')


def _resolve_greeks(metrics: dict, price, strike, tenor, rate, iv, cp):
    values = {key: to_float(metrics.get(key)) for key in _GREEKS}
    native = any(v is not None for v in values.values())
    theta = values['theta']
    stale_theta = theta is not None and abs(theta) < 0.005
    missing = [k for k, v in values.items() if v is None or (k == 'theta' and stale_theta)]
    backfilled = []
    if missing and price and price > 0 and iv and iv > 0 and tenor > 0:
        try:
            model = bs_greeks(price, strike, tenor, rate, iv, cp)
        except ValueError:
            model = {}
        for key in missing:
            if model.get(key) is not None:
                values[key] = model[key]
                backfilled.append(key)
    if not native and not backfilled:
        return None, None, None, []
    source = 'native' if native else 'black_scholes'
    if 'theta' in backfilled:
        theta_source = 'bs_backfill' if native else source
    elif stale_theta:
        theta_source = 'dead_zero'
    else:
        theta_source = 'server' if theta is not None else None
    return values, source, theta_source, backfilled


def get_quote(
    underlying: str,
    expiry: str,
    strike: float,
    option_type: str,
    rate: float = 0.045,
    output_json: bool = False,
    quiet: bool = False,
) -> dict:
    cp = "C" if option_type.upper() in ("CALL", "C") else "P"
    ticker, _ = parse_underlying(underlying)
    occ = build_occ_code(ticker, expiry, strike, option_type)

    # 单腿只查原始档位，避免为一个合约补查全链。
    try:
        chain = get_option_chain(underlying, expiry)
    except LongbridgeCliError:
        chain = []
    chain_row = None
    for r in chain:
        s = to_float(r.get("strike"))
        if s is not None and abs(s - strike) < 0.001:
            # 同一 strike 可能返回重复行(实测 2026-11-10 出现"零值行+真实行"并存):
            # 先记首个匹配作兜底,再等一行本侧 IV 有效的真实数据,避免被零值行
            # 抢占导致 IV/价格丢失、theta 补算无原料。
            if chain_row is None:
                chain_row = r
            row_iv = to_float(r.get("call_iv" if cp == "C" else "put_iv"))
            if row_iv and row_iv > 0:
                chain_row = r
                break

    lbr_sym = build_lbr_option_symbol(ticker, expiry, strike, option_type, row=chain_row)
    try:
        data = run_cli('option', 'quote', lbr_sym)
    except LongbridgeCliError:
        data = []
    native = next((row for row in data if isinstance(row, dict) and row.get('symbol') == lbr_sym),
                  {}) if isinstance(data, list) else {}
    iv = None
    last = None
    if chain_row:
        iv_key = "call_iv" if cp == "C" else "put_iv"
        last_key = "call_last" if cp == "C" else "put_last"
        iv = to_float(chain_row.get(iv_key))
        last = to_float(chain_row.get(last_key))

    # 3. 正股现价 + Greeks(优先 calc-index 服务端原生值,回退 BS)
    price = get_underlying_price(underlying)
    T = days_to_years(expiry)
    try:
        m = get_option_contract_metrics([lbr_sym]).get(lbr_sym) or {}
    except LongbridgeCliError:
        m = {}
    if iv is None or iv <= 0:
        for raw in (m.get('iv'), native.get('implied_volatility')):
            candidate = to_float(raw)
            if candidate and candidate > 0:
                iv = candidate
                break
    if not last or last <= 0:
        last = to_float(native.get('last'), to_float(m.get('last_done'), last))
    oi = nonnegative_count(m.get('oi'))
    if oi is None:
        oi = nonnegative_count(native.get('open_interest'))
    greeks, greeks_source, theta_source, backfilled = _resolve_greeks(m, price, strike, T, rate, iv, cp)
    bs_price_val = bs_price(price, strike, T, rate, iv, cp) if price and iv and iv > 0 else None

    expired = T <= 0
    result = {
        "occ_symbol": occ,
        "lbr_symbol": lbr_sym,
        "underlying": underlying,
        "expiry": expiry,
        "strike": strike,
        "type": "CALL" if cp == "C" else "PUT",
        "underlying_price": price,
        "underlying_price_source": get_underlying_price_info(underlying),
        "implied_volatility": iv,
        "iv_pct": round(iv * 100, 2) if iv else None,
        "open_interest": oi,
        "last": last,
        "bs_theoretical_price": round(bs_price_val, 4) if bs_price_val is not None else None,
        "rate": rate,
        "days_to_expiry": round(T * 365),
        "greeks": greeks,
        "native_quote": bool(native),
        "backfilled_greeks": backfilled,
        "missing_greeks": [k for k in _GREEKS if not greeks or greeks[k] is None
                           or (k == 'theta' and theta_source == 'dead_zero')],
        "greeks_source": greeks_source,
        "theta_source": theta_source,
    }
    if expired:
        result["warning"] = "合约已到期，Greeks 不适用于当前风险评估"

    if output_json:
        print_json(result)
        return result

    if quiet:
        return result

    print(f"期权报价: {occ}")
    print(f"  类型: {'CALL' if cp == 'C' else 'PUT'}  行权价 {strike}  到期 {expiry}({result['days_to_expiry']:.0f}天)")
    if expired:
        print(f"  ⚠️ {result['warning']}")
    print(f"  正股现价:    {price}{price_source_note(underlying)}")
    print(f"  隐含波动率:  {result['iv_pct']}%")
    print(f"  未平仓量OI:  {oi if oi is not None else 'N/A'}")
    print(f"  最新成交价:  {last}")
    print(f"  BS 理论价:   {result['bs_theoretical_price']}")
    src = ("服务端原生 Greeks(calc-index)" if result["greeks_source"] == "native"
           else "Black-Scholes 计算" if result["greeks_source"] == "black_scholes"
           else "无")
    print(f"  Greeks 来源: {src}")
    if greeks:
        units = {'theta': ' /日', 'vega': ' /1%IV', 'rho': ' /1%rate'}
        for key, value in greeks.items():
            text = 'N/A' if key in result['missing_greeks'] else f'{value:.4f}'
            note = '  BS补算' if key in backfilled else ''
            if key == 'theta' and theta_source == 'dead_zero':
                note = '  ⚠️服务端死值,无有效数据'
            elif key == 'theta' and theta_source == 'bs_backfill' and to_float(m.get('theta')) is not None:
                note = '  ⚠️BS补算(服务端死值)'
            print(f"    {key:<5} = {text}{units.get(key, '')}{note}")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="单合约期权报价 + Greeks")
    parser.add_argument("underlying", help="正股代码,如 AAPL.US")
    parser.add_argument("expiry", help="到期日 YYYY-MM-DD")
    parser.add_argument("strike", type=float, help="行权价")
    parser.add_argument("option_type", help="CALL / PUT / C / P")
    parser.add_argument("--rate", type=float, default=0.045, help="无风险利率(默认 0.045)")
    parser.add_argument("--json", action="store_true", dest="output_json", help="输出 JSON 格式")
    args = parser.parse_args()
    try:
        get_quote(args.underlying, args.expiry, args.strike, args.option_type,
                  rate=args.rate, output_json=args.output_json)
    except Exception as e:
        print_error("期权报价", str(e))
        sys.exit(1)
