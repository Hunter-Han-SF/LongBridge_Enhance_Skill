"""IV Percentile(隐含波动率百分位，基于本地累积序列和可选的滚动 HV30 参考)。

对应 Futu: get_option_underlying_overview(IV_PERCENTILE 字段)

⚠️ Longbridge 不直接提供。依赖 get_iv_history 本地累积序列(建议 ≥ 20 点):
   - 样本不足且未传 --strict 时，使用最近 20 至 252 个滚动 HV30 样本提供参考
     (rank_basis="hv_52w_proxy"，iv_percentile 保持 None)。

IV Percentile = 历史中 IV 低于当前 IV 的天数占比 × 100
与 IV Rank 区别:Percentile 对异常值不敏感(用占比),Rank 对极端值敏感(用极差)。

用法:
    python calc_iv_percentile.py AAPL.US
    python calc_iv_percentile.py AAPL.US --json
    python calc_iv_percentile.py AAPL.US --strict
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from common import (  # noqa: E402
    get_kline_adjusted,
    print_error,
    print_json,
)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from get_iv_history import (  # noqa: E402
    calc_hv_proxy_metrics,
    check_series_continuity,
    current_iv_series,
)
from get_iv_history import iv_history as _build_series


def calc_iv_percentile(
    symbol: str,
    min_points: int = 20,
    output_json: bool = False,
    allow_proxy: bool = True,
) -> dict:
    if min_points < 2:
        raise ValueError('至少需要两个可比 IV 样本')
    hist = _build_series(symbol, append=True, output_json=False, quiet=True)
    series, observed_day = current_iv_series(hist)

    coverage_warning = check_series_continuity(series, observed_day=observed_day, min_points=min_points)

    if len(series) < min_points:
        if not allow_proxy or not series:
            raise ValueError(
                f"历史 IV 数据不足(仅 {len(series)} 点,需 ≥ {min_points})。"
                f"请多运行 get_iv_history.py 积累数据。"
            )
        current = series[-1]["atm_iv_pct"]
        hv_proxy = calc_hv_proxy_metrics(symbol, current, kline_fn=get_kline_adjusted)
        if hv_proxy is None:
            raise ValueError(
                f"历史 IV 数据不足(仅 {len(series)} 点,需 ≥ {min_points})，"
                '且连续收盘价不足以构建 20 个有效的滚动 HV30 样本'
            )
        proxy_pct = hv_proxy["hv_proxy_percentile"]
        level = '偏高' if proxy_pct > 70 else '偏低' if proxy_pct < 30 else '适中'
        interp = (f"相对最近 {hv_proxy['rolling_samples']} 个 HV30 样本分位{level}"
                  f"({proxy_pct}%，VRP {hv_proxy['vrp_pct']:+.2f}%)")
        result = {
            "symbol": symbol,
            "current_iv_pct": current,
            "observed_at": series[-1].get("observed_at"),
            'as_of': series[-1]['date'],
            'quote_freshness': series[-1].get('quote_freshness', 'unknown'),
            "iv_percentile": None,
            "rank_basis": "hv_52w_proxy",
            "hv_proxy_percentile": proxy_pct,
            "hv_proxy": hv_proxy,
            "data_points": len(series),
            "min_points": min_points,
            "date_range": f"{series[0]['date']} ~ {series[-1]['date']}",
            "median_iv_pct": None,
            "coverage_warning": coverage_warning,
            "interpretation": interp,
            'method': '当前 30 日 ATM IV 在最近至多 252 个滚动 HV30 样本中的百分位',
            "note": (
                f"冷启动过渡模式: 本地可比 IV 仅 {len(series)}/{min_points} 点，"
                f'滚动 HV30 仅供参考，积累满 {min_points} 个可比交易日后切换为 IV Percentile。'
            ),
        }
        if output_json:
            print_json(result)
            return result

        print(f"{symbol} IV Percentile [滚动 HV30 过渡参考](本地已采 {len(series)}/{min_points} 点)")
        print(f"  参考交易日 {result['as_of']}，观测时间 {result['observed_at'] or '未知'}")
        print(f"  当前30日 IV:     {current}%  (真 IV Percentile: 暂缺,需再采 {min_points - len(series)} 天)")
        print(f"  当前 HV(30D):    {hv_proxy['hv_current_pct']}%  |  VRP(IV-HV): {hv_proxy['vrp_pct']:+.2f}%")
        print(f"  HV30 中位:   {hv_proxy['hv_median_pct']}% (区间 {hv_proxy['hv_low_pct']}% ~ {hv_proxy['hv_high_pct']}%)")
        print(f"  HV代理百分位:    {proxy_pct}%  → {interp}")
        if coverage_warning:
            print(f"  ⚠️ 连续性提示: {coverage_warning}")
        return result

    ivs = [s["atm_iv_pct"] for s in series]
    current = ivs[-1]
    below = sum(1 for v in ivs[:-1] if v < current)
    total = len(ivs) - 1
    percentile = (below / total * 100) if total > 0 else 50.0

    # 中位数(偶数长度取中间两值平均)
    sv = sorted(ivs)
    n = len(sv)
    median = sv[n // 2] if n % 2 == 1 else (sv[n // 2 - 1] + sv[n // 2]) / 2
    hv_proxy = None
    if coverage_warning:
        try:
            hv_proxy = calc_hv_proxy_metrics(symbol, current, kline_fn=get_kline_adjusted)
        except Exception:
            hv_proxy = None

    result = {
        "symbol": symbol,
        "current_iv_pct": current,
        "observed_at": series[-1].get("observed_at"),
        'as_of': series[-1]['date'],
        'quote_freshness': series[-1].get('quote_freshness', 'unknown'),
        "iv_percentile": round(percentile, 1),
        "rank_basis": "iv_history",
        "data_points": len(series),
        "min_points": min_points,
        "date_range": f"{series[0]['date']} ~ {series[-1]['date']}",
        "median_iv_pct": round(median, 2),
        "coverage_warning": coverage_warning,
        "interpretation": (
            "高位(>70): 样本分位较高"
            if percentile > 70 else
            "低位(<30): 样本分位较低"
            if percentile < 30 else
            "中位(30-70)"
        ),
        'method': '此前可比交易日中 IV 严格低于当前 IV 的天数 / 此前可比交易日数 × 100',
        "note": "Longbridge 不直接提供 IV Percentile,基于本地累积序列计算",
    }
    if hv_proxy is not None:
        result["hv_proxy"] = hv_proxy

    if output_json:
        print_json(result)
        return result

    print(f"{symbol} IV Percentile(本地累积 {len(series)} 点,{result['date_range']})")
    print(f"  参考交易日 {result['as_of']}，观测时间 {result['observed_at'] or '未知'}")
    print(f"  当前 IV:        {current}%")
    print(f"  中位 IV:        {result['median_iv_pct']}%")
    print(f"  IV Percentile:  {result['iv_percentile']}  → {result['interpretation']}")
    if coverage_warning:
        print(f"  ⚠️ 连续性提示: {coverage_warning}")
        if hv_proxy is not None:
            print(f"  ↳ 交叉参考({hv_proxy['rolling_samples']} 个 HV30 样本): 百分位 {hv_proxy['hv_proxy_percentile']}%, VRP {hv_proxy['vrp_pct']:+.2f}%")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="IV Percentile(基于本地累积 IV 序列)")
    parser.add_argument("symbol", help="正股代码,如 AAPL.US")
    parser.add_argument("--min-points", type=int, default=20, help="最少数据点数(默认 20)")
    parser.add_argument('--strict', action='store_true', help='样本不足时禁用滚动 HV30 参考，直接报错')
    parser.add_argument("--json", action="store_true", dest="output_json", help="输出 JSON 格式")
    args = parser.parse_args()
    try:
        calc_iv_percentile(
            args.symbol,
            min_points=args.min_points,
            output_json=args.output_json,
            allow_proxy=not args.strict,
        )
    except Exception as e:
        print_error("IV Percentile", str(e))
        sys.exit(1)
