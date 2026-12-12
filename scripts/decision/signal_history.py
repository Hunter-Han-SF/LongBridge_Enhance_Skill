"""Opt-in, point-in-time close snapshots. Never store account or position data."""
from __future__ import annotations

import json
import math
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

from common import (
    UTC,
    market_now,
    parse_underlying,
    to_float,
    us_early_close,
    us_trading_day,
)

MIN_HISTORY = 20
MAX_HISTORY = 252


def _file() -> Path:
    root = os.getenv('LBR_SIGNAL_HISTORY_DIR', '').strip() or '~/.lbr_signal_history'
    return Path(root).expanduser() / 'signals.sqlite3'


def closed(symbol: str, moment: datetime) -> bool:
    market = parse_underlying(symbol)[1]
    day = moment.date()
    if day.weekday() >= 5 or (market == 'US' and not us_trading_day(day)):
        return False
    hour = {'US': 13 if us_early_close(day) else 16, 'HK': 16, 'SH': 15, 'SZ': 15, 'CN': 15, 'SG': 17}.get(market)
    return hour is not None and moment.time() >= time(hour)


def _stamp(symbol: str, raw) -> datetime | None:
    try:
        ts = to_float(raw)
        if ts is not None:
            stamp = datetime.fromtimestamp(ts / 1000 if ts >= 1e11 else ts, UTC)
        else:
            stamp = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
        return market_now(symbol, stamp)
    except (ValueError, OverflowError, OSError):
        return None


def _prior(symbol: str, day: date) -> list[float]:
    path = _file()
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT ratio FROM observations WHERE symbol=? AND day<? AND day>=? '
                          'AND ratio BETWEEN -1 AND 1 ORDER BY day DESC LIMIT ?',
                          (symbol.upper(), day.isoformat(), (day - timedelta(days=400)).isoformat(), MAX_HISTORY))
        return [row[0] for row in rows]


def capital_signal(symbol: str, cap: dict, as_of: str | None = None) -> dict:
    """Use only prior closes for percentiles. Intraday observations use the continuous fallback."""
    result = {'score': None, 'ratio': None, 'percentile': None, 'samples': 0, 'basis': 'unavailable',
              'as_of': None, 'closed': False, 'unit_verified': bool(cap.get('unit_verified'))}
    incoming = to_float((cap.get('capital_in') or {}).get('large'))
    outgoing = to_float((cap.get('capital_out') or {}).get('large'))
    net = to_float((cap.get('net') or {}).get('large'))
    if (incoming is None or outgoing is None or min(incoming, outgoing) < 0
            or not 0 < incoming + outgoing < math.inf or net is None
            or not math.isclose(net, incoming - outgoing, rel_tol=1e-8, abs_tol=1e-8)
            or abs(net) > incoming + outgoing or str(cap.get('symbol') or symbol).upper() != symbol.upper()):
        result['reason'] = '大单数据缺失或不一致'
        return result
    ratio = net / (incoming + outgoing)
    result.update(ratio=ratio, net=net)
    stamp = _stamp(symbol, cap.get('timestamp'))
    if stamp is None and cap.get('timestamp') is not None:
        result['reason'] = '资金时间无效'
        return result
    prior = []
    if stamp is not None:
        day = stamp.date()
        result.update(as_of=day.isoformat(), timestamp=stamp.isoformat())
        if ((as_of and as_of != day.isoformat()) or stamp > market_now(symbol)
                or day.weekday() >= 5 or (parse_underlying(symbol)[1] == 'US' and not us_trading_day(day))):
            result['reason'] = '资金快照与交易日或采集时间不符'
            return result
        result['closed'] = closed(symbol, stamp)
        if result['closed']:
            try:
                prior = _prior(symbol, day)
            except (OSError, sqlite3.Error):
                result['warning'] = '资金历史读取失败'
    result['samples'] = len(prior)
    if len(prior) >= MIN_HISTORY:
        rank = sum(1 if value < ratio else .5 if value == ratio else 0 for value in prior)
        pct = 100 * rank / len(prior)
        result.update(score=pct, percentile=round(pct, 2), basis='historical_percentile')
    else:
        result.update(score=50 * (1 + ratio), basis='raw_ratio')
    return result


def record(result: dict, observed: datetime) -> str:
    """At most one usable signal per day. A later valid observation can fill a missing field."""
    symbol = result['symbol'].upper()
    day = observed.date().isoformat()
    if not closed(symbol, observed) or result.get('as_of') != day or result.get('intraday_bar'):
        return 'outside_close'
    capital = result['capital_flow']
    ratio = capital['ratio'] if (capital['closed'] and capital['as_of'] == day and capital['score'] is not None) else None
    payload = None
    if result.get('directional_score') is not None:
        snapshot = {'date': day, 'symbol': symbol, 'observed_at': observed.isoformat(),
                    'scores': result['factor_scores'], 'penalty': result['event_risk']['max_penalty'],
                    'regime': (result.get('market_regime') or {}).get('regime'), 'industry': result.get('industry'),
                    'directional_score': result['directional_score'], 'composite_score': result['composite_score'],
                    'capital_basis': capital['basis'], 'volatility_score': result['volatility']['score'],
                    'coverage_pct': result['coverage_pct']}
        payload = json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
    if ratio is None and payload is None:
        return 'insufficient_data'
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(path), timeout=10)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS observations ('
                   'symbol TEXT, day TEXT, ratio REAL, snapshot TEXT, PRIMARY KEY(symbol,day))')
        # The first write locks this transaction. Later runs may fill a missing field only.
        db.execute('INSERT OR IGNORE INTO observations(symbol,day) VALUES (?,?)', (symbol, day))
        status = 'already_recorded'
        if ratio is not None and db.execute(
                'UPDATE observations SET ratio=? WHERE symbol=? AND day=? AND ratio IS NULL',
                (ratio, symbol, day)).rowcount:
            status = 'capital_only'
        if payload is not None and db.execute(
                'UPDATE observations SET snapshot=? WHERE symbol=? AND day=? AND snapshot IS NULL',
                (payload, symbol, day)).rowcount:
            status = 'recorded'
    return status


def load_snapshots(symbol: str) -> list[dict]:
    path = _file()
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            rows = db.execute('SELECT snapshot FROM observations WHERE symbol=? AND snapshot IS NOT NULL '
                              'ORDER BY day', (symbol.upper(),))
            return [json.loads(row[0]) for row in rows]
    except (sqlite3.Error, ValueError) as exc:
        raise ValueError('无法读取本地收盘信号快照') from exc
