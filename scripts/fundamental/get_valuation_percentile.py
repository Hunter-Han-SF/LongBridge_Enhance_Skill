"""估值分位分析(当前估值 vs 5 年历史 + 行业同行)。

数据源: longbridge valuation(实测返回 overview/history/peers 三块)。
回答"现在贵不贵":
  - 当前 PE/PB 处于近 5 年历史的百分位(便宜 = 低分位)
  - 与行业同行/中位数对比
  - 历史区间(最高/中位/最低)

估值分位解读:
  < 30%  历史低位(便宜区间)
  30-70% 合理区间
  > 70%  历史高位(偏贵)

用法:
    python get_valuation_percentile.py AAPL.US
    python get_valuation_percentile.py 0700.HK --json
"""
from __future__ import annotations

import argparse
import os
import sys
from statistics import median

sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")))

from common import (  # noqa: E402
    counter_id_to_symbol,
    get_industry_valuation_dist,
    get_valuation,
    parse_underlying,
    print_display_table,
    print_error,
    print_json,
    to_float,
    to_int,
)


def _pctl_label(p: float | None) -> str:
    if p is None:
        return ""
    if p < 30:
        return "🟢 历史低位(便宜区间)"
    if p <= 70:
        return "⚪ 合理区间"
    return "🔴 历史高位(偏贵)"


def _percentile_of(series: list[float], current: float) -> float:
    if not series:
        return 50.0
    below = sum(1 for v in series if v < current)
    return below / len(series) * 100


def _current_multiple(overview: dict, history: dict) -> tuple[float | None, str]:
    # overview.circle 是股价。旧版响应把当前倍数放在 history.circle。
    raw = overview.get("metric")
    if raw is not None:
        text = str(raw).strip()
        if text.endswith(("x", "X", "倍", "×")):
            text = text[:-1].strip()
        value = to_float(text)
        return value, "overview.metric" if value is not None else "unavailable"
    value = to_float(history.get("circle"))
    return value, "history.circle" if value is not None else "unavailable"


def analyze(symbol: str, output_json: bool = False, quiet: bool = False) -> dict:
    data = get_valuation(symbol)
    if not data:
        raise ValueError(f"无 {symbol} 估值数据")

    # 1. 历史:各 metric 的当前值/分位/区间
    metrics_out = []
    hist = ((data.get("history") or {}).get("metrics")) or {}
    overview = data.get("overview") or {}
    overview_metrics = overview.get("metrics") or {}
    for name, m in hist.items():
        series = [to_float(p.get("value")) for p in (m.get("list") or [])]
        series = [v for v in series if v and v > 0]
        if not series:
            continue
        current, source = _current_multiple(overview_metrics.get(name) or {}, m)
        pctl = _percentile_of(series, current) if current is not None and current > 0 else None
        label = (_pctl_label(pctl) if pctl is not None else
                 "当前倍数不可用，暂停估值评分" if current is None else "当前倍数非正，暂停估值评分")
        metrics_out.append({
            "metric": name.upper(),
            "current": current,
            "current_source": source,
            "as_of": overview.get("date") if source == "overview.metric" else None,
            "hist_high": max(series),
            "hist_median": median(series),
            "hist_low": min(series),
            "history_points": len(series),
            "percentile": round(pctl, 1) if pctl is not None else None,
            "label": label,
        })

    if not metrics_out:
        raise ValueError(f"{symbol} 无可用估值历史序列(valuation.history.metrics 为空)")

    # 2. 同行预览(valuation.peers 仅少量样例) + 完整行业排名(industry-valuation dist)
    main = next((m for m in metrics_out if m['metric'] == 'PE'), metrics_out[0])
    peers = (data.get("peers") or {}).get(main["metric"].lower()) or {}
    target_ticker, _ = parse_underlying(symbol)
    peer_rows = []
    for p in (peers.get("list") or []):
        cid = str(p.get("counter_id", ""))
        peer_sym = str(p.get("symbol") or counter_id_to_symbol(cid) or cid)
        peer_ticker = parse_underlying(peer_sym)[0] if "." in peer_sym else peer_sym.upper().split("/")[-1]
        peer_rows.append({
            "symbol": peer_sym,
            "name": p.get("name", ""),
            "value": to_float(p.get("value")),
            "is_target": peer_ticker == target_ticker,
        })

    try:
        dist = get_industry_valuation_dist(symbol) or {}
    except Exception:
        dist = {}
    d = dist.get(main["metric"].lower()) if isinstance(dist, dict) else None
    rank_idx = to_int(d.get("rank_index")) if isinstance(d, dict) else None
    rank_tot = to_int(d.get("rank_total")) if isinstance(d, dict) else None
    if isinstance(d, dict) and rank_idx and rank_tot and rank_tot > 0:
        dist_median = to_float(d.get("median"))
        industry_rank = {
            "metric": main["metric"],
            "rank_index": rank_idx,
            "rank_total": rank_tot,
            "ranking": to_float(d.get("ranking")),
            "median": dist_median,
            "low": to_float(d.get("low")),
            "high": to_float(d.get("high")),
            "order": "由低到高",
        }
        target_rank = rank_idx
        total_peers = rank_tot
        rank_basis = "industry-valuation dist(全行业)"
        industry_median = dist_median
    else:
        industry_rank = None
        target_rank = None
        total_peers = None
        rank_basis = "unavailable"
        industry_median = None

    result = {
        "symbol": symbol,
        "metrics": metrics_out,
        "peers": {
            "metric": main["metric"],
            "industry_median": industry_median,
            "preview_industry_median_raw": to_float(peers.get("industry_median")),
            "target_rank": target_rank,
            "total_peers": total_peers,
            "rank_basis": rank_basis,
            "industry_rank": industry_rank,
            "preview_count": len(peer_rows),
            "list": peer_rows,
        },
        "main": {"metric": main["metric"], "current": main["current"],
                 "current_source": main["current_source"], "as_of": main["as_of"],
                 "percentile": main["percentile"], "verdict": main["label"]},
        "note": ("分位按正数历史样本中低于当前倍数的比例计算。缺失或非正的倍数不评分。"
                 "同行对比 list 仅服务端返回的预览样本;完整行业排名与中位数取自 industry-valuation dist"
                 "(preview_industry_median_raw 与 dist 不一致时不采用)。"),
    }

    if output_json:
        print_json(result)
        return result
    if quiet:
        return result

    print(f"{symbol} 估值分位")
    for m in metrics_out:
        current_text = f"{m['current']:.2f}" if m['current'] is not None else "N/A"
        print(f"  {m['metric']}: 当前 {current_text} ({m['as_of'] or m['current_source']}) | 历史低 {m['hist_low']:.2f} / "
              f"中位 {m['hist_median']:.2f} / 高 {m['hist_high']:.2f}({m['history_points']} 点)")
        rank = f"历史 {m['percentile']}% 分位  " if m['percentile'] is not None else ""
        print(f"    → {rank}{m['label']}")
    if peer_rows:
        print()
        print(f"同行预览(服务端仅返回 {len(peer_rows)} 家,非完整行业,{main['metric']}):")
        rows = [{"同行": ("→ " if r["is_target"] else "") + f"{r['symbol']}",
                 "名称": r["name"], "值": r["value"]} for r in peer_rows]
        print_display_table(rows, columns=["同行", "名称", "值"])
    if industry_rank:
        pctl_txt = f"分位 {industry_rank['ranking']*100:.1f}%," if industry_rank["ranking"] is not None else ""
        med_txt = f"行业中位 {industry_rank['median']:.2f}" if industry_rank["median"] is not None else "行业中位 N/A"
        print(f"  {target_ticker} {main['metric']} 行业内由低到高第 {target_rank}/{total_peers}({pctl_txt}{med_txt})")
    elif peer_rows:
        print(f"  完整行业排名不可得;预览 {len(peer_rows)} 家不作排名")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="估值分位(当前 vs 5年历史 + 同行)")
    parser.add_argument("symbol", help="标的代码,如 AAPL.US")
    parser.add_argument("--json", action="store_true", dest="output_json", help="输出 JSON 格式")
    args = parser.parse_args()
    try:
        analyze(args.symbol, output_json=args.output_json)
    except Exception as e:
        print_error("估值分位", str(e))
        sys.exit(1)
