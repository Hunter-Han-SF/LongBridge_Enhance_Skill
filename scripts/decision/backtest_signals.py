"""收盘信号回测。技术模式逐日复算，仪表盘模式只回放当时留存的快照。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path
from statistics import mean, median

HERE = Path(__file__).resolve().parent
for folder in (HERE, HERE.parent, HERE.parent / 'technical'):
    sys.path.insert(0, str(folder))

import common  # noqa: E402
import signal_history  # noqa: E402
import signal_model  # noqa: E402
from calc_indicators import compute_from_bars  # noqa: E402
from calc_technical_score import score_indicators  # noqa: E402
from common import bar_market_date, print_error, print_json, to_float  # noqa: E402

WINDOW = 300


def _day(value: str) -> str:
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError('日期须为 YYYY-MM-DD')
    return value


def _price_bar(symbol: str, day: date, row: dict) -> dict:
    op, hi, lo, close = (to_float(row.get(k)) for k in ('open', 'high', 'low', 'close'))
    if (op is None or hi is None or lo is None or close is None or lo <= 0
            or not (lo <= op <= hi and lo <= close <= hi)):
        raise ValueError(f'{symbol} {day} OHLC 异常')
    return {'date': day.isoformat(), 'open': op, 'close': close, 'high': hi, 'low': lo,
            'volume': to_float(row.get('volume'))}


def _bars(symbol: str, rows: list[dict], end: str | None) -> list[dict]:
    """Never bridge a broken price series or use the unclosed daily candle."""
    if not isinstance(rows, list):
        raise ValueError(f'{symbol} 日 K 必须是数组')
    now = common.market_now(symbol)
    us = symbol.endswith('.US')
    out = []
    previous = None
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f'{symbol} 无效日 K')
        day = bar_market_date(row.get('time') or row.get('timestamp') or row.get('date'), symbol)
        if not day:
            raise ValueError(f'{symbol} 日 K 日期缺失')
        if end and day.isoformat() > end:
            continue
        if day > now.date():
            raise ValueError(f'{symbol} 日 K 日期在未来')
        if day == now.date() and not signal_history.closed(symbol, now):
            continue
        if previous and day <= previous:
            raise ValueError(f'{symbol} 日 K 重复或乱序 {day}')
        if day.weekday() >= 5:
            raise ValueError(f'{symbol} 周末日 K 异常 {day}')
        if us and (not common.us_trading_day(day) or (previous and common.previous_us_session(day) != previous)):
            raise ValueError(f'{symbol} 美股交易日断档或异常 {day}')
        out.append(_price_bar(symbol, day, row))
        previous = day
    return out


def _snapshots(symbol: str, snapshots: list[dict], dates: set[str]) -> dict:
    if not isinstance(snapshots, list):
        raise ValueError(f'{symbol} 快照必须是数组')
    selected: dict = {}
    for row in snapshots:
        if not isinstance(row, dict) or row.get('symbol') != symbol:
            raise ValueError(f'{symbol} 快照标的错误')
        day = _day(row.get('date', ''))
        if day not in dates:
            continue
        stamp = datetime.fromisoformat(str(row.get('observed_at')).replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError('快照必须包含时区')
        local = common.market_now(symbol, stamp)
        if (day in selected or local.date().isoformat() != day or not signal_history.closed(symbol, local)
                or local > common.market_now(symbol)):
            raise ValueError(f'{symbol} {day} 快照重复、跨日或非收盘观测')
        scores = row.get('scores')
        if not isinstance(scores, dict) or scores.keys() - signal_model.WEIGHTS.keys() or any(
                v is not None and ((n := to_float(v)) is None or not 0 <= n <= 100) for v in scores.values()):
            raise ValueError(f'{symbol} {day} 方向因子异常')
        penalty = to_float(row.get('penalty'))
        if row.get('penalty') is not None and (penalty is None or not 0 <= penalty <= 15):
            raise ValueError('无效事件扣分')
        if any(row.get(k) is not None and not isinstance(row[k], str) for k in ('industry', 'regime')):
            raise ValueError('行业和市场环境须为当时记录的文本')
        selected[day] = {'scores': scores, 'penalty': penalty, 'industry': row.get('industry'),
                         'regime': row.get('regime')}
    return selected


def _signals(symbol: str, bars: list[dict], mode: str, snapshots: list[dict], start: str | None,
             score_key: str) -> list[dict]:
    history = _snapshots(symbol, snapshots, {b['date'] for b in bars}) if mode == 'dashboard' else {}
    signals = []
    for i, bar in enumerate(bars):
        day = bar['date']
        if start and day < start:
            continue
        row = {'symbol': symbol, 'date': day, 'i': i}
        if mode == 'technical':
            if i + 1 < WINDOW:
                continue
            window = bars[i + 1 - WINDOW:i + 1]
            if any(r['volume'] is None or r['volume'] < 0 for r in window):
                raise ValueError(f'{symbol} {day} 技术窗口缺有效成交量')
            ind = compute_from_bars(symbol, window, closed=True)
            score = score_indicators(symbol, ind)['technical_score']
        else:
            if day not in history:
                continue
            row.update(history[day])
            score = signal_model.aggregate(symbol, row['scores'], row['penalty'])[score_key]
            if score is None:
                continue
        signals.append(dict(row, score=score))
    return signals


def _label(signals: list[dict], bars: list[dict], horizon: int, split: str) -> tuple[list, list, int, int]:
    train: list[dict] = []
    test: list[dict] = []
    purged = pending = 0
    for signal in signals:
        i = signal['i']
        if i + horizon >= len(bars):
            pending += 1
            continue
        entry, exit_bar = bars[i + 1], bars[i + horizon]
        if signal['date'] < split <= exit_bar['date']:
            purged += 1
            continue
        sample = dict(signal, entry_date=entry['date'], exit_date=exit_bar['date'],
                      entry=entry['open'], exit=exit_bar['close'],
                      return_pct=(exit_bar['close'] / entry['open'] - 1) * 100)
        (train if signal['date'] < split else test).append(sample)
    return train, test, purged, pending


def _non_overlapping(rows: list[dict]):
    last_exit = ''
    for row in rows:
        if row['entry_date'] > last_exit:
            yield row
            last_exit = row['exit_date']


def _side(score: float, high: float, low: float) -> int:
    return 1 if score >= high else -1 if score <= low else 0


def _stats(trades: list[dict]) -> dict:
    returns = [r['net_pct'] for r in trades]
    gains = [v for v in returns if v > 0]
    losses = [-v for v in returns if v < 0]
    return {'trades': len(trades), 'wins': len(gains), 'losses': len(losses),
            'win_rate_pct': round(100 * len(gains) / len(trades), 2) if trades else None,
            'mean_return_pct': round(mean(returns), 4) if trades else None,
            'median_return_pct': round(median(returns), 4) if trades else None,
            'payoff_ratio': round(mean(gains) / mean(losses), 4) if gains and losses else None,
            'profit_factor': round(sum(gains) / sum(losses), 4) if losses else None}


def _simulate(rows: list[dict], bars: list[dict], horizon: int, *, high: float, low: float,
              side: str, cost_bps: float, details: bool) -> dict:
    """One fully funded position per symbol. Mark at each close, including the exit cost."""
    fee = cost_bps / 10000
    sides = {'both': (1, -1), 'long': (1,), 'short': (-1,)}[side]
    buckets: dict[str, list] = {'bullish': [], 'neutral': [], 'bearish': []}
    candidates = []
    for row in rows:
        sign = _side(row['score'], high, low)
        buckets[{1: 'bullish', -1: 'bearish', 0: 'neutral'}[sign]].append(row['return_pct'])
        if sign in sides:
            candidates.append(dict(row, sign=sign))
    equity = peak = 1.0
    drawdown = 0.0
    trades = []
    for row in _non_overlapping(candidates):
        start = equity
        sign = row['sign']
        i = row['i']
        exit_bar = bars[i + horizon]
        for j in range(i + 1, i + horizon + 1):
            multiple = bars[j]['close'] / row['entry']
            net = sign * (multiple - 1) - fee - (fee * multiple if j == i + horizon else 0)
            equity = max(0.0, start * (1 + net))
            peak = max(peak, equity)
            drawdown = max(drawdown, 1 - equity / peak)
            if equity == 0:
                exit_bar = bars[j]
                break
        trades.append({'signal_date': row['date'], 'entry_date': row['entry_date'], 'exit_date': exit_bar['date'],
                       'side': 'long' if sign == 1 else 'short', 'score': row['score'],
                       'entry': row['entry'], 'exit': exit_bar['close'], 'net_pct': (equity / start - 1) * 100})
        if equity == 0:
            break
    hold = None
    if rows:
        ratio = rows[-1]['exit'] / rows[0]['entry']
        hold = round(100 * (ratio - 1 - fee * (1 + ratio)), 4)
    result = {**_stats(trades), 'observations': len(rows), 'eligible': len(candidates),
              'first_signal': rows[0]['date'] if rows else None, 'last_exit': rows[-1]['exit_date'] if rows else None,
              'total_return_pct': round((equity - 1) * 100, 4) if rows else None,
              'max_drawdown_pct': round(drawdown * 100, 4) if rows else None, 'buy_hold_pct': hold,
              'bankrupt': equity == 0, 'small_sample': len(trades) < 30,
              'by_side': {key: _stats([t for t in trades if t['side'] == key]) for key in ('long', 'short')},
              'forward_returns': {k: {'observations': len(v), 'mean_pct': round(mean(v), 4) if v else None}
                                  for k, v in buckets.items()}}
    if details:
        result['trades_detail'] = trades
    return result


def _rescore(rows: list[dict], model: dict, score_key: str) -> tuple[list[dict], int]:
    out = []
    matched = 0
    for row in rows:
        weights, info = signal_model.select_weights(row['symbol'], row.get('industry'), row.get('regime'),
                                                    row['date'], model)
        if any(row['scores'].get(name) is not None for name in info.get('factors', {})):
            matched += 1
        score = signal_model.aggregate(row['symbol'], row['scores'], row['penalty'], weights)[score_key]
        out.append(dict(row, score=score))
    return out, matched


def _validate_strategy(mode, calibrate, score_key, side, horizons, low, high, cost_bps) -> None:
    if mode not in ('technical', 'dashboard') or (calibrate and mode != 'dashboard'):
        raise ValueError('只有仪表盘历史快照支持分组权重校准')
    if mode == 'technical' and score_key == 'composite_score':
        raise ValueError('综合分回测需要 --mode dashboard')
    if score_key not in ('directional_score', 'composite_score') or side not in ('long', 'short', 'both'):
        raise ValueError('评分字段或模拟方向无效')
    if (not horizons or any(type(n) is not int or not 1 <= n <= 252 for n in horizons)
            or len(set(horizons)) != len(horizons)):
        raise ValueError('持有期必须为互不重复的 1 至 252 个交易日')
    if (any(type(x) not in (int, float) or to_float(x) is None for x in (low, high, cost_bps))
            or not 0 <= low < high <= 100 or not 0 <= cost_bps < 10000):
        raise ValueError('分数阈值或单边成本无效')


def backtest(data: dict, *, mode: str = 'technical', horizons=(1, 5, 10, 20), split_date: str | None = None,
             start: str | None = None, end: str | None = None, cost_bps: float = 5, side: str = 'long',
             high: float = 55, low: float = 45, details: bool = False, calibrate: bool = False,
             score_key: str = 'directional_score') -> dict:
    """All inputs are local. The holdout never contributes labels to weight fitting."""
    _validate_strategy(mode, calibrate, score_key, side, horizons, low, high, cost_bps)
    for arg in (start, end, split_date):
        if arg is not None:
            _day(arg)
    if start and end and start >= end:
        raise ValueError('开始日期须早于结束日期')
    if not isinstance(data, dict) or not data:
        raise ValueError('缺少标的和日 K 数据')
    series, signals, dates = {}, {}, set()
    for symbol, source in data.items():
        if not isinstance(source, dict) or not common.is_equity_symbol(symbol) or symbol != symbol.upper():
            raise ValueError(f'需要大写正股代码及对应数据 {symbol}')
        bars = _bars(symbol, source.get('bars', []), end)
        series[symbol] = bars
        samples = _signals(symbol, bars, mode, source.get('snapshots', []), start, score_key)
        if not samples:
            reason = '缺少有效收盘快照' if mode == 'dashboard' else '预热至少需要 300 根日 K'
            raise ValueError(f'{symbol} 无法回测，{reason}')
        signals[symbol] = samples
        dates.update(s['date'] for s in samples)
    ordered = sorted(dates)
    split = split_date or ordered[int(len(ordered) * .7)]
    if not ordered[0] < split <= ordered[-1]:
        raise ValueError('分割日期两侧都需要有效信号')
    config = {'high': high, 'low': low, 'side': side, 'cost_bps': cost_bps, 'details': details}
    result = {'mode': mode, 'score': 'technical_score' if mode == 'technical' else score_key,
              'split_date': split, 'warmup_bars': WINDOW if mode == 'technical' else 0,
              'execution': 'next_open_to_nth_close', 'config': config,
              'symbols': {s: {'bars': len(series[s]), 'signals': len(rows), 'horizons': {}}
                          for s, rows in signals.items()}, 'models': {},
              'note': '单标的独立复利，持仓不重叠。按收盘净值估计回撤。分组远期收益可重叠且未扣成本。'}
    for h in horizons:
        labeled = {sym: _label(rows, series[sym], h, split) for sym, rows in signals.items()}
        model = None
        if calibrate:
            fit = [row for train, _, _, _ in labeled.values() for row in _non_overlapping(train)]
            model = signal_model.fit_weights(fit, split, h)
            result['models'][str(h)] = model
        for sym, (train, test, purged, pending) in labeled.items():
            bars = series[sym]
            outcome = {'purged': purged, 'pending': pending, 'train': _simulate(train, bars, h, **config),
                       'test': _simulate(test, bars, h, **config)}
            if model:
                adjusted, matched = _rescore(test, model, score_key)
                outcome['calibration'] = {'matched': matched, 'fallback': len(test) - matched}
                if matched:
                    outcome['calibrated_test'] = _simulate(adjusted, bars, h, **config)
            result['symbols'][sym]['horizons'][str(h)] = outcome
    return result


def _show(report: dict) -> None:
    print(f"{report['score']}  样本外起始 {report['split_date']}  单边成本 {report['config']['cost_bps']} bp")
    print('标的  持有日  样本  笔数  胜率%  平均收益%  累计收益%  最大回撤%  盈亏比  持有基准%')
    for sym, series in report['symbols'].items():
        for h, row in series['horizons'].items():
            for key, label in [('train', '训练'), ('test', '样本外'), ('calibrated_test', '校准后样本外')]:
                if key not in row:
                    continue
                stats = row[key]
                fields = ('trades', 'win_rate_pct', 'mean_return_pct', 'total_return_pct',
                          'max_drawdown_pct', 'payoff_ratio', 'buy_hold_pct')
                print(sym, h, label, *(stats[k] if stats[k] is not None else '-' for k in fields),
                      '样本不足30笔' if stats['small_sample'] else '')
            if 'calibration' in row:
                counts = row['calibration']
                print(f"  {sym} {h} 日样本外，匹配校准因子 {counts['matched']} 条，沿用默认权重 {counts['fallback']} 条")
    print(report['note'])


def main() -> None:
    parser = argparse.ArgumentParser(description='按收盘时点回测方向信号，次日开盘入场')
    parser.add_argument('symbols', nargs='*', help='显式指定正股代码')
    parser.add_argument('--input', help='本地 JSON，完全离线，包含每只股票的 bars 和可选 snapshots')
    parser.add_argument('--mode', choices=['technical', 'dashboard'], default='technical')
    parser.add_argument('--score', choices=['directional', 'composite'], default='directional')
    parser.add_argument('--count', type=int, default=1000)
    parser.add_argument('--start', help='首个信号日，须另留预热数据')
    parser.add_argument('--end', help='最后一个可用收盘日')
    parser.add_argument('--split-date', help='样本外首个信号日，默认按日期前 70%% 训练')
    parser.add_argument('--horizons', default='1,5,10,20', help='逗号分隔的持有交易日')
    parser.add_argument('--cost-bps', type=float, default=5, help='单边交易成本，单位基点')
    parser.add_argument('--side', choices=['long', 'short', 'both'], default='long')
    parser.add_argument('--high', type=float, default=55)
    parser.add_argument('--low', type=float, default=45)
    parser.add_argument('--calibrate', action='store_true', help='用训练期快照拟合分组权重并与默认权重比较')
    parser.add_argument('--model-out', help='仅单持有期校准时导出权重，不覆盖现有文件')
    parser.add_argument('--trades', action='store_true', help='JSON 包含逐笔模拟结果')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    try:
        horizons = [int(n) for n in args.horizons.split(',')]
        if args.model_out and (len(horizons) != 1 or not args.calibrate):
            raise ValueError('--model-out 需要 --calibrate 和单一持有期')
        if args.input:
            if args.symbols:
                raise ValueError('使用 --input 时由文件提供标的')
            data = json.loads(Path(args.input).read_text(encoding='utf-8-sig'))
        else:
            if not args.symbols or args.count < 2:
                raise ValueError('请提供股票代码和有效的 --count，或使用 --input')
            data = {}
            for symbol in dict.fromkeys(s.upper() for s in args.symbols):
                if not common.is_equity_symbol(symbol):
                    raise ValueError(f'无效股票代码 {symbol}')
                snaps = signal_history.load_snapshots(symbol) if args.mode == 'dashboard' else []
                if args.mode == 'dashboard' and not snaps:
                    raise ValueError(f'{symbol} 暂无收盘快照，请在交易日收盘后使用 analyze_buy_sell.py --record')
                data[symbol] = {'bars': common.get_kline_adjusted(symbol, count=args.count), 'snapshots': snaps}
        report = backtest(data, mode=args.mode, horizons=horizons, split_date=args.split_date, start=args.start,
                          end=args.end, cost_bps=args.cost_bps, side=args.side, high=args.high, low=args.low,
                          details=args.trades, calibrate=args.calibrate, score_key=args.score + '_score')
        if args.model_out:
            model = report['models'][str(horizons[0])]
            if not model['profiles']:
                raise ValueError('没有达到训练门槛的分组，未导出权重')
            with Path(args.model_out).open('x', encoding='utf-8') as stream:
                json.dump(model, stream, ensure_ascii=False, indent=2, allow_nan=False)
        if args.json:
            print_json(report)
        else:
            _show(report)
    except (OSError, ValueError, TypeError, KeyError, common.LongbridgeCliError) as exc:
        print_error('信号回测', str(exc))
        sys.exit(1)


if __name__ == '__main__':
    main()
