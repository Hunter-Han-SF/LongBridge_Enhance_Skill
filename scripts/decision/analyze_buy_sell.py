"""买卖决策仪表盘(多维度聚合 → 多空对照 + 综合信号)。

旗舰脚本: 把全部模块的判断压缩成一页纸,回答"当下偏买还是偏卖"。
聚合五类方向输入，另外列出波动率相对定价及事件风险。
  ① 技术面(权重30): calc_technical_score 综合分
  ② 估值面(权重15): 估值历史百分位(便宜=高分)
  ③ 资金面(权重20): 大单净流比例的历史分位，样本不足时使用连续比例
  ④ 期权定位(权重10): 仅美股成交量 P/C。IV/HV 单独评价波动率
  ⑤ 分析师(权重15): 评级共识 + 目标价空间
  波动率相对定价只衡量 IV 相对 HV 的高低。
  事件风险只削弱偏多信号，财报及大盘环境合计最多扣 15 分。

输出:
  - 方向维度得分和覆盖权重，财报风险单列
  - 多头因素 vs 空头因素 对照清单
  - 综合信号: 看多/偏多/中性/偏空/看空

⚠️ 本工具是数据聚合参考,非投资建议;权重为设计选择。

用法:
    python analyze_buy_sell.py AAPL.US
    python analyze_buy_sell.py 0700.HK --json
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.normpath(os.path.join(_HERE, "..")), _HERE,
           os.path.normpath(os.path.join(_HERE, "..", "technical")),
           os.path.normpath(os.path.join(_HERE, "..", "fundamental")),
           os.path.normpath(os.path.join(_HERE, "..", "quote")),
           os.path.normpath(os.path.join(_HERE, "..", "market")),
           os.path.normpath(os.path.join(_HERE, "..", "calendar"))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import common  # noqa: E402
import signal_history  # noqa: E402
import signal_model  # noqa: E402
from calc_technical_score import score as tech_score  # noqa: E402
from common import (  # noqa: E402
    days_to_years,
    get_atm_iv,
    get_capital_flow_snapshot,
    get_finance_calendar,
    get_kline_adjusted,
    get_option_chain,
    get_option_expirations,
    get_option_volume_realtime,
    get_short_trades,
    get_underlying_price,
    get_underlying_price_info,
    hv_window,
    price_source_note,
    print_error,
    print_json,
    rank_tenor_expiries,
    regular_session_price,
    to_float,
)
from get_analyst_consensus import analyze as analyst_analyze  # noqa: E402
from get_iv_history import maybe_record_daily_iv  # noqa: E402
from get_market_regime import assess_market_regime  # noqa: E402
from get_valuation_percentile import analyze as val_analyze  # noqa: E402

WEIGHTS = signal_model.WEIGHTS
MIN_COVERAGE_WEIGHT = signal_model.MIN_COVERAGE_WEIGHT
EVENT_PENALTY = 7
MAX_EVENT_PENALTY = signal_model.MAX_EVENT_PENALTY


def _dim_technical(symbol: str, bulls: list, bears: list, meta: dict | None = None) -> tuple[float | None, str]:
    try:
        r = tech_score(symbol, quiet=True)
        if meta is not None:
            meta.update({k: r.get(k) for k in ('as_of', 'intraday_bar', 'score_basis', 'dropped_bars')})
        for s in (r.get("signals") or [])[:4]:
            if s.startswith("🟢"):
                bulls.append(f"技术: {s[2:]}")
            elif s.startswith("🔴"):
                bears.append(f"技术: {s[2:]}")
        return r["technical_score"], r["label"]
    except Exception as e:
        return None, f"数据失败({str(e)[:30]})"


def _dim_valuation(symbol: str, bulls: list, bears: list) -> tuple[float | None, str]:
    try:
        r = val_analyze(symbol, quiet=True)
        main = r.get("main") or {}
        p = main.get("percentile")
        if p is None:
            return None, main.get("verdict") or "无数据"
        # 便宜(低分位)= 高分
        score = 100 - p
        if p < 30:
            bulls.append(f"估值: {main.get('metric')} 处历史 {p:.0f}% 低分位(便宜)")
        elif p > 70:
            bears.append(f"估值: {main.get('metric')} 处历史 {p:.0f}% 高分位(偏贵)")
        return score, f"{main.get('metric')} {main.get('current')}(历史{p:.0f}%分位)"
    except Exception as e:
        return None, f"数据失败({str(e)[:30]})"


def _dim_capital(symbol: str, bulls: list, bears: list, meta: dict | None = None) -> tuple[float | None, str]:
    try:
        cap = get_capital_flow_snapshot(symbol)
        flow = signal_history.capital_signal(symbol, cap, (meta or {}).get('as_of'))
        if meta is not None:
            meta['capital_flow'] = flow
        s = flow['score']
        detail = []
        if s is not None:
            net, ratio = flow['net'], flow['ratio']
            unit = '按配置换算' if cap.get('unit_verified') else '源数值，货币单位未核实'
            amount = f'{net:+,.0f}({unit})' if abs(net) >= 100 else f'{net:+g}({unit})'
            detail.append(f'大单净额 {amount}，净流比例 {ratio:+.2%}')
            if flow['percentile'] is not None:
                detail.append(f"此前 {flow['samples']} 个收盘样本中处于 {flow['percentile']}% 分位")
                if s != 50:
                    (bulls if s > 50 else bears).append(f"资金: 大单净流比例 {ratio:+.2%}，历史分位 {s:.1f}%")
            else:
                detail.append(f"按原始比例计分，可比样本 {flow['samples']}")
                if ratio:
                    (bulls if ratio > 0 else bears).append(f'资金: 大单净额 {amount}，占大单总流量 {ratio:+.2%}')
        else:
            detail.append(flow.get('reason') or '无大单数据')
        # 沽空: 港股卖空成交占比按阈值计分。美股是 FINRA 空头成交量占比,含做市商对冲,
        # 各股常态水平不同(2026-11 实测 17%~58%),绝对值不反映看空情绪 —— 只展示、不计分
        try:
            st = get_short_trades(symbol, count=10)
            given = st.get("data") or []
            dated = [r for r in given if to_float(r.get("timestamp"))]
            rows = sorted(dated, key=lambda r: float(r["timestamp"])) if dated else list(given)
            latest = to_float(rows[-1].get("rate")) if rows else None
            if latest is not None and 0 <= latest <= 1:
                is_us = st.get("market") == "US" or (
                    st.get("market") is None and symbol.upper().endswith(".US"))
                if is_us:
                    earlier = [v for v in (to_float(r.get("rate")) for r in rows[:-1]) if v is not None]
                    text = f"空头成交占比 {latest:.0%}(FINRA,含做市对冲,不计分"
                    if len(earlier) >= 3:
                        text += f",此前均值 {sum(earlier) / len(earlier):.0%}"
                    detail.append(text + ")")
                elif symbol.upper().endswith('.HK'):
                    s = 50 if s is None else s
                    detail.append(f"沽空率 {latest:.0%}")
                    if latest >= 0.3:
                        s -= 10
                        bears.append(f"沽空: 最新沽空成交占比 {latest:.0%}")
                    elif latest <= 0.1:
                        s += 5
        except Exception:
            detail.append("沽空数据不可用")
        if s is not None:
            return max(min(s, 100), 0), ", ".join(detail)
        # 没有可计分的资金数据时仍带出已取得的明细(如美股空头成交占比,只展示不计分)
        return None, ", ".join(detail) or "无数据"
    except Exception as e:
        return None, f"数据失败({str(e)[:30]})"


def _volatility(symbol: str, price: float | None) -> dict:
    result = {'score': None, 'iv_hv_ratio': None, 'status': 'unavailable'}
    exps = get_option_expirations(symbol)
    spot = get_underlying_price(symbol) if price is None else price
    ref = regular_session_price(symbol, spot) if spot else None
    if not ref or not exps:
        return result
    for expiry in rank_tenor_expiries(exps, 30 * 365 / 252):
        iv = to_float(get_atm_iv(get_option_chain(symbol, expiry), ref))
        if not iv or iv <= 0:
            continue
        days = days_to_years(expiry) * 252
        if days <= 0:
            continue
        window = max(2, round(days))
        sample = hv_window(get_kline_adjusted(symbol, count=window + 2), symbol, window)
        result.update(sample, expiry=expiry, iv_pct=round(100 * iv, 2), hv_days=window)
        hv = sample['historical_volatility']
        if hv and hv > 0:
            result.update(score=round(100 * iv / (iv + hv), 1), iv_hv_ratio=round(iv / hv, 3),
                          status='premium' if iv / hv > 1.3 else 'discount' if iv / hv < .8 else 'aligned')
        elif hv == 0:
            result['status'] = 'zero_hv'
        return result
    return result


def _dim_options(symbol: str, bulls: list, bears: list, price: float | None = None,
                 meta: dict | None = None) -> tuple[float | None, str]:
    if not symbol.upper().endswith('.US'):
        return None, '非美股，期权维度不适用'
    parts = []
    try:
        pc = to_float(get_option_volume_realtime(symbol).get('pc_ratio'))
    except Exception:
        pc = None
    score = None
    if pc is not None and pc >= 0:
        parts.append(f'P/C {pc:.2f}')
        score = 35.0 if pc > 1 else 60.0 if pc < .7 else 50.0
        if score != 50:
            (bulls if score > 50 else bears).append(f'期权: 成交量 P/C {pc:.2f}，可能含对冲')
    else:
        parts.append('P/C 不可用，方向不计分')
    try:
        vol = _volatility(symbol, price)
    except Exception as exc:
        vol = {'score': None, 'iv_hv_ratio': None, 'status': 'unavailable', 'reason': str(exc)[:60]}
    if meta is not None:
        meta.update(volatility=vol, pc_ratio=pc)
    if vol['iv_hv_ratio'] is not None:
        parts.append(f"IV/HV {vol['iv_hv_ratio']:.2f}（独立展示）")
    maybe_record_daily_iv(symbol)
    return score, ', '.join(parts)


def _dim_analyst(symbol: str, bulls: list, bears: list, meta: dict | None = None) -> tuple[float | None, str]:
    try:
        r = analyst_analyze(symbol, quiet=True)
        rat = r.get('rating') or {}
        if meta is not None:
            meta['industry'] = (rat.get('industry') or {}).get('name')
        total = to_float(rat.get("total"), 0) or 0
        if total <= 0:
            return None, "无评级覆盖"
        bull = ((to_float(rat.get("buy"), 0) or 0) + (to_float(rat.get("over"), 0) or 0))
        bear = ((to_float(rat.get("sell"), 0) or 0) + (to_float(rat.get("under"), 0) or 0))
        s = 50 + (bull - bear) / total * 50
        raw_label = str(rat.get("label") or "")
        clean_label = raw_label.lstrip("🟢🔴⚪ ").strip() or raw_label
        if bull / total >= 0.6:
            bulls.append(f"分析师: {clean_label}({int(round(bull))}/{int(round(total))} 家看多)")
        if bear / total >= 0.3:
            bears.append(f"分析师: {int(round(bear))}/{int(round(total))} 家看空")
        t = r.get("target_price") or {}
        up = t.get("upside_to_mid_pct")
        if up is not None:
            if up > 15:
                s = min(s + 10, 100)
                bulls.append(f"目标价: 距共识目标还有 {up:+.1f}% 空间")
            elif up < -10:
                s = max(s - 10, 0)
                bears.append(f"目标价: 现价已高于共识目标 {abs(up):.1f}%")
        return max(min(s, 100), 0), f"{raw_label},共识目标空间 {up:+.1f}%" if up is not None else raw_label
    except Exception as e:
        return None, f"数据失败({str(e)[:30]})"


def _dim_event(
    symbol: str,
    bulls: list,
    bears: list,
    *,
    include_regime: bool = False,
    regime_out: dict | None = None,
    shared_regime: dict | None = None,
    meta: dict | None = None,
) -> tuple[float | None, str]:
    market = symbol.rsplit(".", 1)[-1].upper() if "." in symbol else "US"
    earn_pen: float | None = None
    earn_note: str = ""
    earn_err: str | None = None
    try:
        buckets = get_finance_calendar(category="report", market=market, symbol=symbol, count=20)
        today = common.market_date(market)
        # 取「最近一次」未来财报(日历返回乱序时不能只拿第一个命中的)
        best_days = None
        for b in buckets:
            for info in b.get("infos", []):
                d = str(info.get("date", "")).replace(".", "-")[:10]
                try:
                    days = (datetime.strptime(d, "%Y-%m-%d").date() - today).days
                except ValueError:
                    continue
                if days >= 0 and (best_days is None or days < best_days):
                    best_days = days
        if best_days is not None:
            if best_days <= 7:
                bears.append(f"事件: {best_days} 天后发财报(波动风险)")
                earn_pen, earn_note = float(EVENT_PENALTY), f"{best_days} 天后财报"
            else:
                earn_pen, earn_note = 0.0, f"下次财报还有 {best_days} 天"
        else:
            earn_note = "日历中无可核实的下次财报"
    except Exception as e:
        earn_err = f"数据失败({str(e)[:30]})"
        earn_note = earn_err

    if meta is not None:
        meta.update(earnings_penalty=earn_pen, regime_penalty=None)
    if not include_regime:
        if earn_err is not None:
            return None, earn_err
        return earn_pen, earn_note

    reg_pen = 0.0
    reg_note = ""
    try:
        reg = shared_regime if shared_regime is not None else assess_market_regime(market)
        if isinstance(reg, dict) and reg.get("regime") and reg.get("regime") != "unknown":
            if regime_out is not None:
                regime_out.update(reg)
            reg_pen = min(12.0, max(0.0, to_float(reg.get('max_bull_penalty')) or 0.0))
            if meta is not None:
                meta['regime_penalty'] = reg_pen
            summary = reg.get("summary") or ""
            label = reg.get("label") or reg.get("regime")
            if reg["regime"] in ("risk_off", "caution"):
                bears.append(f"大盘/宏观: {label}" + (f" — {summary}" if summary else ""))
            elif reg["regime"] == "risk_on":
                bulls.append(f"大盘环境: {label}" + (f"({summary})" if summary else ""))
            reg_note = f"{label}" + (f"({summary})" if summary else "")
    except Exception:
        earn_note += "，大盘数据不可用"

    if earn_pen is None and not reg_note:
        return None, earn_note
    total_pen = min(float(MAX_EVENT_PENALTY), (earn_pen or 0.0) + reg_pen)
    note = f"{earn_note}; 大盘 {reg_note}" if reg_note else earn_note
    return total_pen, note


def _quality(summary: dict, meta: dict, include_regime: bool) -> dict:
    warnings = [f'{k}缺失' for k in summary['missing_dimensions']]
    flow = meta['capital_flow']
    if flow.get('basis') == 'raw_ratio':
        warnings.append('大单历史不足或尚未收盘，采用原始比例' if flow.get('as_of') else '资金时间未知，采用原始比例')
    if flow.get('reason'):
        warnings.append(flow['reason'])
    if meta['volatility'].get('status') in ('unavailable', 'zero_hv'):
        warnings.append('IV/HV 相对定价不可用')
    if flow.get('warning'):
        warnings.append(flow['warning'])
    if meta.get('intraday_bar'):
        warnings.append('盘中日 K 尚未收盘')
    if not meta.get('as_of') or meta.get('dropped_bars') or (meta.get('score_basis') or 100) < 95:
        warnings.append('技术窗口或日期不完整')
    if meta.get('earnings_penalty') is None:
        warnings.append('财报日期未知')
    if include_regime and meta.get('regime_penalty') is None:
        warnings.append('市场环境未知')
    level = 'insufficient' if summary['directional_score'] is None else 'partial' if warnings else 'complete'
    return {'level': level, 'warnings': warnings, 'coverage_pct': summary['coverage_pct']}


def analyze(symbol: str, output_json: bool = False, include_regime: bool = True, *, quiet: bool = False,
            record: bool = False, model: dict | None = None, shared_regime: dict | None = None) -> dict:
    symbol = symbol.strip().upper()
    started = common.market_now(symbol)
    price = get_underlying_price(symbol)
    bulls: list[str] = []
    bears: list[str] = []
    meta: dict = {'capital_flow': {'basis': 'unavailable', 'closed': False},
                  'volatility': {'score': None, 'iv_hv_ratio': None, 'status': 'not_applicable'}}
    dims = {
        '技术面': _dim_technical(symbol, bulls, bears, meta),
        '估值面': _dim_valuation(symbol, bulls, bears),
        '资金面': _dim_capital(symbol, bulls, bears, meta),
        '期权定位': _dim_options(symbol, bulls, bears, price=price, meta=meta),
        '分析师': _dim_analyst(symbol, bulls, bears, meta),
    }
    regime_box: dict = {}
    risk_factors: list[str] = []
    event_penalty, event_note = _dim_event(
        symbol, risk_factors, risk_factors, include_regime=include_regime, regime_out=regime_box,
        shared_regime=shared_regime, meta=meta)
    day = meta.get('as_of') or started.date().isoformat()
    weights, calibration = signal_model.select_weights(symbol, meta.get('industry'), regime_box.get('regime'), day, model)
    scores = {k: v for k, (v, _) in dims.items()}
    summary = signal_model.aggregate(symbol, scores, event_penalty, weights)
    dim_out = {k: {'score': round(v, 1) if v is not None else None, 'weight': round(weights.get(k, 0), 3),
                   'detail': note} for k, (v, note) in dims.items()}
    risk_score = round(100 * event_penalty / MAX_EVENT_PENALTY, 1) if event_penalty is not None else None

    result = {
        "symbol": symbol,
        "price": price,
        "underlying_price_source": get_underlying_price_info(symbol),
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "dimensions": dim_out,
        **summary,
        'as_of': meta.get('as_of'), 'intraday_bar': meta.get('intraday_bar'),
        'industry': meta.get('industry'), 'calibration': calibration, 'factor_scores': scores,
        'capital_flow': meta['capital_flow'], 'pc_ratio': meta.get('pc_ratio'),
        'volatility': meta['volatility'], 'volatility_score': meta['volatility']['score'],
        'data_quality': _quality(summary, meta, include_regime), 'event_risk_score': risk_score,
        'event_risk': {'score': risk_score, 'max_penalty': event_penalty, 'detail': event_note,
                       'earnings_penalty': meta.get('earnings_penalty'), 'regime_penalty': meta.get('regime_penalty'),
                       'regime_enabled': include_regime, 'factors': risk_factors},
        'market_regime': regime_box or None,
        "bull_factors": bulls,
        "bear_factors": bears,
        "disclaimer": "数据聚合参考,非投资建议。权重为设计选择,请结合自身判断。",
    }

    observed = common.market_now(symbol)
    result.update(record_status='disabled', observed_at=observed.isoformat())
    if record:
        if started.date() != observed.date() or not signal_history.closed(symbol, started):
            result['record_status'] = 'outside_close'
        else:
            try:
                result['record_status'] = signal_history.record(result, observed)
            except (OSError, sqlite3.Error, ValueError) as exc:
                result.update(record_status='error', record_error=str(exc)[:100])
    if quiet:
        return result
    if output_json:
        print_json(result)
        return result

    print(f"{'='*56}")
    print(f"  {symbol} 买卖决策仪表盘  现价 {price}{price_source_note(symbol)}  {result['generated_at']}")
    print(f"{'='*56}")
    print(f"  综合信号 {result['signal']}  综合分 {result['composite_score']}  方向分 {result['directional_score']}")
    print(f"  波动率相对定价 {result['volatility_score']}  事件风险 {risk_score}  数据覆盖 {result['coverage_pct']}%")
    print(f"方向评分覆盖权重 {result['coverage_weight']}/{result['applicable_weight']}（至少 {MIN_COVERAGE_WEIGHT}，须含技术面）")
    if result['data_quality']['warnings']:
        print('  数据提示 ' + '，'.join(result['data_quality']['warnings']))
    if model:
        print('  方向权重', calibration['source'], '持有期', model['horizon'], '生效日', model['valid_from'])
    if record:
        print('  收盘快照', result['record_status'], result.get('record_error', ''))
    print("方向评分:")
    for name, d in dim_out.items():
        sc = f"{d['score']:.0f}/100" if d["score"] is not None else "N/A"
        print(f"  [{name}](权重{d['weight']}) {sc} — {d['detail']}")
    print(f"  事件风险：{event_note}")
    if regime_box:
        print(f"  大盘环境：{regime_box.get('label', '')} — {regime_box.get('summary', '')}")
    print(f"\n  多头因素({len(bulls)}):")
    for b in bulls or ["(无)"]:
        print(f"    🟢 {b}")
    print(f"  空头因素({len(bears)}):")
    for b in bears or ["(无)"]:
        print(f"    🔴 {b}")
    print(f"\n  ⚠️ {result['disclaimer']}")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='买卖决策仪表盘，分别报告方向、波动率相对定价和事件风险')
    parser.add_argument("symbol", help="标的代码,如 AAPL.US / 0700.HK")
    parser.add_argument("--no-regime", action="store_true", dest="no_regime",
                        help="跳过大盘环境与 3 星宏观催化评估(加速)")
    parser.add_argument('--record', action='store_true', help='仅当交易日收盘后记录当日信号快照和资金比例')
    parser.add_argument('--model', help='回测导出的权重 JSON，缺省使用默认权重')
    parser.add_argument("--json", action="store_true", dest="output_json", help="输出 JSON 格式")
    args = parser.parse_args()
    try:
        analyze(args.symbol, output_json=args.output_json, include_regime=not args.no_regime, record=args.record,
                model=signal_model.load_model(args.model) if args.model else None)
    except Exception as e:
        print_error("买卖仪表盘", str(e))
        sys.exit(1)
