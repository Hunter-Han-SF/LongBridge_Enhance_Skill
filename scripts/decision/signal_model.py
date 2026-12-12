"""Shared live and historical scoring. Only training observations may be used to fit weights."""
from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path
from statistics import mean

from common import parse_underlying, to_float

WEIGHTS = {'技术面': 30, '估值面': 15, '资金面': 20, '期权定位': 10, '分析师': 15}
MIN_COVERAGE_WEIGHT = 60
MAX_EVENT_PENALTY = 15
MIN_TRAIN_DAYS = 30
SCHEMA = 'longbridge.direction.v1'


def applicable(symbol: str) -> dict:
    us = parse_underlying(symbol)[1] == 'US'
    return {k: w for k, w in WEIGHTS.items() if us or k != '期权定位'}


def signal_label(value: float | None) -> str:
    if value is None:
        return '数据不足'
    if value >= 70:
        return '🟢🟢 看多'
    if value >= 55:
        return '🟢 偏多'
    if value > 45:
        return '⚪ 中性'
    return '🔴 偏空' if value > 30 else '🔴🔴 看空'


def aggregate(symbol: str, scores: dict, penalty: float | None, weights: dict | None = None) -> dict:
    """The coverage gate always uses the original weights, regardless of calibration."""
    base = applicable(symbol)
    active = weights or base
    values = {k: v for k in base if (v := to_float(scores.get(k))) is not None and 0 <= v <= 100}
    coverage = sum(base[k] for k in values)
    total = sum(active[k] for k in values)
    direction = composite = None
    applied = None
    if coverage >= MIN_COVERAGE_WEIGHT and '技术面' in values:
        raw = sum(v * active[k] for k, v in values.items()) / total
        applied = min(max(raw - 50, 0), max(0, penalty or 0), MAX_EVENT_PENALTY)
        direction, composite = round(raw, 1), round(raw - applied, 1)
    return {'directional_score': direction, 'directional_signal': signal_label(direction),
            'composite_score': composite, 'signal': signal_label(composite),
            'applied_penalty': round(applied, 2) if applied is not None else None,
            'coverage_weight': coverage, 'applicable_weight': sum(base.values()),
            'minimum_coverage_weight': MIN_COVERAGE_WEIGHT, 'required_dimensions': ['技术面'],
            'coverage_pct': round(100 * coverage / sum(base.values()), 1),
            'missing_dimensions': [k for k in base if k not in values]}


def _groups(market: str, industry: str | None, regime: str | None):
    if industry and regime:
        yield market, industry, regime
    if industry:
        yield market, industry, None
    if regime:
        yield market, None, regime
    yield market, None, None


def _correlation(pairs: list) -> float | None:
    xs = [x for x, _ in pairs]
    ys = [y for _, y in pairs]
    xbar, ybar = mean(xs), mean(ys)
    xx = sum((x - xbar) ** 2 for x in xs)
    yy = sum((y - ybar) ** 2 for y in ys)
    if not xx or not yy:
        return None
    return sum((x - xbar) * (y - ybar) for x, y in pairs) / math.sqrt(xx * yy)


def fit_weights(samples: list[dict], split: str, horizon: int) -> dict:
    """Shrink training correlations toward zero. Keep all multipliers in [0.75, 1.25]."""
    groups: dict = {}
    for row in samples:
        if not row['date'] < row['exit_date'] < split:
            continue
        market = parse_underlying(row['symbol'])[1]
        for key in _groups(market, row.get('industry'), row.get('regime')):
            groups.setdefault(key, []).append(row)
    profiles = []
    for (market, industry, regime), rows in groups.items():
        factors = {}
        for name in applicable(rows[0]['symbol']):
            points = [(row['date'], v, row['return_pct']) for row in rows
                      if (v := to_float(row['scores'].get(name))) is not None and 0 <= v <= 100]
            days = len({p[0] for p in points})
            if days < MIN_TRAIN_DAYS:
                continue
            corr = _correlation([(x, y) for _, x, y in points])
            if corr is not None:
                shift = max(-.25, min(.25, corr * days / (days + 60)))
                factors[name] = {'multiplier': round(1 + shift, 6), 'correlation': round(corr, 6),
                                 'samples': len(points), 'dates': days}
        if factors:
            profiles.append({'market': market, 'industry': industry, 'regime': regime, 'factors': factors})
    return {'schema': SCHEMA, 'valid_from': split, 'horizon': horizon, 'profiles': profiles,
            'minimum_dates': MIN_TRAIN_DAYS}


def load_model(path: str) -> dict:
    try:
        model = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as exc:
        raise ValueError(f'无法读取评分权重文件 {path}') from exc
    if not isinstance(model, dict) or model.get('schema') != SCHEMA or not isinstance(model.get('profiles'), list):
        raise ValueError('不支持的评分权重文件')
    if not model['profiles']:
        raise ValueError('权重文件没有达到训练门槛的分组')
    if (type(model.get('horizon')) is not int or not 1 <= model['horizon'] <= 252
            or date.fromisoformat(str(model.get('valid_from'))).isoformat() != model['valid_from']):
        raise ValueError('权重文件的生效日或持有期无效')
    seen = set()
    for profile in model['profiles']:
        key = _validate_profile(profile)
        if key in seen:
            raise ValueError('权重文件含重复分组')
        seen.add(key)
    return model


def _validate_profile(profile: dict) -> tuple:
    if not isinstance(profile, dict) or not isinstance(profile.get('factors'), dict) or not profile['factors']:
        raise ValueError('无效权重分组')
    market, industry, regime = (profile.get(k) for k in ('market', 'industry', 'regime'))
    if not isinstance(market, str) or not market or any(
            v is not None and not isinstance(v, str) for v in (industry, regime)):
        raise ValueError('无效权重分组')
    for name, item in profile['factors'].items():
        scale = to_float(item.get('multiplier')) if isinstance(item, dict) else None
        if (name not in WEIGHTS or scale is None or not .75 <= scale <= 1.25
                or type(item.get('dates')) is not int or item['dates'] < MIN_TRAIN_DAYS):
            raise ValueError('权重越界或有效训练日期不足')
        item['multiplier'] = scale
    return market, industry, regime


def select_weights(symbol: str, industry: str | None, regime: str | None, day: str,
                   model: dict | None = None) -> tuple[dict, dict]:
    """Resolve each dimension independently, falling back to a broader group or its prior."""
    base = applicable(symbol)
    if model is None or day < model['valid_from']:
        return base, {'source': 'default', 'reason': 'no_model' if model is None else 'before_valid_from'}
    market = parse_underlying(symbol)[1]
    index = {(p['market'], p.get('industry'), p.get('regime')): p['factors'] for p in model['profiles']}
    sources = {}
    weights = dict(base)
    for key in _groups(market, industry, regime):
        for name, factor in index.get(key, {}).items():
            if name in base and name not in sources:
                weights[name] *= factor['multiplier']
                sources[name] = {'industry': key[1], 'regime': key[2], 'market': market, **factor}
    scale = sum(base.values()) / sum(weights.values())
    return {k: v * scale for k, v in weights.items()}, {
        'source': 'calibrated' if sources else 'default', 'factors': sources,
        'valid_from': model['valid_from'], 'horizon': model['horizon']}
