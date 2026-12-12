"""IV Rank(隐含波动率排名，基于本地累积序列和可选的滚动 HV30 参考)。

对应 Futu: get_option_underlying_overview(IV_RANK 字段)

⚠️ Longbridge 不直接提供历史 IV / IV Rank。本脚本依赖 get_iv_history 的本地累积序列:
   - 本地可比恒定30日 IV ≥ min_points(默认 20)时:直接计算真实 IV Rank。
   - 样本不足且未传 --strict 时，使用最近 20 至 252 个滚动 HV30 样本提供参考
     (rank_basis="hv_52w_proxy"，iv_rank 保持 None)。

IV Rank = (当前IV - 最低IV) / (最高IV - 最低IV) × 100

用法:
    python calc_iv_rank.py AAPL.US
    python calc_iv_rank.py AAPL.US --json
    python calc_iv_rank.py AAPL.US --min-points 20 --strict  # 样本不足时硬报错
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


def calc_iv_rank(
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
                f"请多运行 get_iv_history.py 积累数据。当前已记录: "
                f"{hist.get('date_range', '无')}"
            )
        current = series[-1]["atm_iv_pct"]
        hv_proxy = calc_hv_proxy_metrics(symbol, current, kline_fn=get_kline_adjusted)
        if hv_proxy is None:
            raise ValueError(
                f"历史 IV 数据不足(仅 {len(series)} 点,需 ≥ {min_points})，"
                '且连续收盘价不足以构建 20 个有效的滚动 HV30 样本'
            )
        proxy_rank = hv_proxy["hv_proxy_rank"]
        level = '偏高' if proxy_rank > 70 else '偏低' if proxy_rank < 30 else '适中'
        interp = (f"相对最近 {hv_proxy['rolling_samples']} 个 HV30 样本{level}"
                  f"(区间位置 {proxy_rank}%，VRP {hv_proxy['vrp_pct']:+.2f}%)")
        result = {
            "symbol": symbol,
            "current_iv_pct": current,
            "observed_at": series[-1].get("observed_at"),
            'as_of': series[-1]['date'],
            'quote_freshness': series[-1].get('quote_freshness', 'unknown'),
            "iv_rank": None,
            "rank_basis": "hv_52w_proxy",
            "hv_proxy_rank": proxy_rank,
            "hv_proxy": hv_proxy,
            "data_points": len(series),
            "min_points": min_points,
            "date_range": f"{series[0]['date']} ~ {series[-1]['date']}",
            "iv_high_pct": None,
            "iv_low_pct": None,
            "coverage_warning": coverage_warning,
            "interpretation": interp,
            'method': '当前 30 日 ATM IV 在最近至多 252 个滚动 HV30 样本区间中的位置',
            "note": (
                f"冷启动过渡模式: 本地可比 IV 仅 {len(series)}/{min_points} 点，"
                f'滚动 HV30 仅供参考，积累满 {min_points} 个可比交易日后切换为 IV Rank。'
            ),
        }
        if output_json:
            print_json(result)
            return result

        print(f"{symbol} IV Rank [滚动 HV30 过渡参考](本地已采 {len(series)}/{min_points} 点)")
        print(f"  参考交易日 {result['as_of']}，观测时间 {result['observed_at'] or '未知'}")
        print(f"  当前30日 IV:  {current}%  (真 IV Rank: 暂缺,需再采 {min_points - len(series)} 天)")
        print(f"  当前 HV(30D): {hv_proxy['hv_current_pct']}%  |  VRP(IV-HV): {hv_proxy['vrp_pct']:+.2f}%")
        print(f"  HV30 区间: {hv_proxy['hv_low_pct']}% ~ {hv_proxy['hv_high_pct']}% (中位 {hv_proxy['hv_median_pct']}%)")
        print(f"  HV代理 Rank:  {proxy_rank}  → {interp}")
        if hv_proxy.get("above_hv_52w_high"):
            print('  当前 IV 高于最近 252 个 HV30 样本的最高值')
        elif hv_proxy.get("below_hv_52w_low"):
            print('  当前 IV 低于最近 252 个 HV30 样本的最低值')
        if coverage_warning:
            print(f"  ⚠️ 连续性提示: {coverage_warning}")
        return result

    ivs = [s["atm_iv_pct"] for s in series]
    current = ivs[-1]
    hi, lo = max(ivs), min(ivs)
    rank = ((current - lo) / (hi - lo) * 100) if hi > lo else 50.0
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
        "iv_rank": round(rank, 1),
        "rank_basis": "iv_history",
        "data_points": len(series),
        "min_points": min_points,
        "date_range": f"{series[0]['date']} ~ {series[-1]['date']}",
        "iv_high_pct": hi,
        "iv_low_pct": lo,
        "coverage_warning": coverage_warning,
        "interpretation": (
            "高位(>70): 接近样本上沿"
            if rank > 70 else
            "低位(<30): 接近样本下沿"
            if rank < 30 else
            "中位(30-70): IV 适中"
        ),
        "method": "(当前IV - 最低IV) / (最高IV - 最低IV) × 100",
        "note": "Longbridge 不直接提供 IV Rank,使用全部本地恒定30日样本，窗口随本地记录变化。观测时间为采集时间，行情新鲜度未知",
    }
    if hv_proxy is not None:
        result["hv_proxy"] = hv_proxy

    if output_json:
        print_json(result)
        return result

    print(f"{symbol} IV Rank(本地累积 {len(series)} 点,{result['date_range']})")
    print(f"  参考交易日 {result['as_of']}，观测时间 {result['observed_at'] or '未知'}")
    print(f"  当前 IV:   {current}%")
    print(f"  区间 IV:   {lo}% ~ {hi}%")
    print(f"  IV Rank:   {result['iv_rank']}  → {result['interpretation']}")
    if coverage_warning:
        print(f"  ⚠️ 连续性提示: {coverage_warning}")
        if hv_proxy is not None:
            print(f"  ↳ 交叉参考({hv_proxy['rolling_samples']} 个 HV30 样本): Rank {hv_proxy['hv_proxy_rank']}, VRP {hv_proxy['vrp_pct']:+.2f}%")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="IV Rank(基于本地累积 IV 序列)")
    parser.add_argument("symbol", help="正股代码,如 AAPL.US")
    parser.add_argument("--min-points", type=int, default=20, help="最少数据点数(默认 20)")
    parser.add_argument('--strict', action='store_true', help='样本不足时禁用滚动 HV30 参考，直接报错')
    parser.add_argument("--json", action="store_true", dest="output_json", help="输出 JSON 格式")
    args = parser.parse_args()
    try:
        calc_iv_rank(
            args.symbol,
            min_points=args.min_points,
            output_json=args.output_json,
            allow_proxy=not args.strict,
        )
    except Exception as e:
        print_error("IV Rank", str(e))
        sys.exit(1)
