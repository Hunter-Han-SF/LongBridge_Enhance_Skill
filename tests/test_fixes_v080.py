"""v0.8.0 regression tests. All market data, timestamps and history files are isolated."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / 'scripts'
for folder in ('', 'decision', 'technical', 'market', 'fundamental', 'quote'):
    sys.path.insert(0, str(ROOT / folder))

import analyze_buy_sell as dashboard  # noqa: E402
import backtest_signals as bt  # noqa: E402
import calc_technical_score as technical  # noqa: E402
import common  # noqa: E402
import scan_watchlist as scanner  # noqa: E402
import signal_history as history  # noqa: E402
import signal_model as model  # noqa: E402

SYMBOL = 'XYZ.US'
DAY = '2026-12-11'
CLOSE = datetime.fromisoformat(DAY + 'T16:30:00-05:00')


def cap(inflow=60, outflow=40, stamp: str | None = DAY + 'T21:00:00Z'):
    return {'symbol': SYMBOL, 'capital_in': {'large': inflow}, 'capital_out': {'large': outflow},
            'net': {'large': inflow - outflow}, 'timestamp': stamp}


def factors(value=70):
    return dict.fromkeys(model.WEIGHTS, value)


def observation(day, value=70, **kwargs):
    return dict({'symbol': SYMBOL, 'date': day, 'observed_at': day + 'T17:00:00-05:00',
                 'scores': factors(value), 'penalty': 0, 'industry': 'Tech', 'regime': 'neutral'}, **kwargs)


def fixture(n=90, value=70):
    day = date(2024, 1, 2)
    bars, snapshots = [], []
    while len(bars) < n:
        if common.us_trading_day(day):
            bars.append({'date': day.isoformat(), 'open': 100, 'close': 100, 'high': 150, 'low': 50, 'volume': 100})
            snapshots.append(observation(day.isoformat(), value))
        day += timedelta(days=1)
    return {SYMBOL: {'bars': bars, 'snapshots': snapshots}}


def replay(data, **options):
    defaults = {'mode': 'dashboard', 'horizons': [1], 'details': True, 'cost_bps': 0}
    params = {**defaults, **options}
    result = bt.backtest(data, **params)
    return result['symbols'][SYMBOL]['horizons'][str(params['horizons'][0])]


class Isolated(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {'LBR_SIGNAL_HISTORY_DIR': directory.name,
                                                         'LBR_AUTO_IV_RECORD': '0'}))
        self.stack.enter_context(patch.object(common, 'run_cli', side_effect=AssertionError('offline only')))
        self.now = CLOSE
        convert = common.market_now

        def frozen(symbol_or_market='US', now=None):
            return convert(symbol_or_market, now if now is not None else self.now)

        self.stack.enter_context(patch.object(common, 'market_now', side_effect=frozen))
        self.stack.enter_context(patch.object(history, 'market_now', side_effect=frozen))


class TestCapital(Isolated):
    def save(self, day, ratio, symbol=SYMBOL):
        result = {'symbol': symbol, 'as_of': day, 'directional_score': None,
                  'capital_flow': {'closed': True, 'as_of': day, 'score': 50, 'ratio': ratio}}
        return history.record(result, datetime.fromisoformat(day + 'T16:30:00-05:00'))

    def series(self, values):
        day = date.fromisoformat(DAY)
        for value in values:
            day = common.previous_us_session(day)
            self.save(day.isoformat(), value)

    def test_raw_ratio_is_continuous_and_scale_free(self):
        for a, b, score in [(20, 80, 20), (30, 70, 30), (3, 7, 30), (50, 50, 50), (100, 0, 100), (0, 100, 0)]:
            result = history.capital_signal(SYMBOL, cap(a, b), DAY)
            self.assertEqual(result['basis'], 'raw_ratio')
            self.assertAlmostEqual(result['score'], score)
            self.assertIsNone(result['percentile'])
        self.assertFalse(history._file().exists())

    def test_rejects_zero_gross_and_inconsistent_net(self):
        for item in (cap(0, 0), cap(-1, 3), dict(cap(), net={'large': 99}), dict(cap(), symbol='BAD.US'), {}):
            self.assertIsNone(history.capital_signal(SYMBOL, item, DAY)['score'])

    def test_mismatched_stale_future_or_non_session_timestamp(self):
        for stamp in ('2026-12-10T21:00:00Z', '2026-12-11T22:00:00Z', 'bad', '2026-12-12T21:00:00Z'):
            self.assertIsNone(history.capital_signal(SYMBOL, cap(stamp=stamp), DAY)['score'])

    def test_minimum_samples_and_midrank_exclude_self_and_other_symbols(self):
        self.series([-.1] * 4 + [.2] * 10 + [.4] * 5)
        self.save(DAY, -.8)
        self.save('2026-12-01', -.9, symbol='OTHER.US')
        self.assertEqual(history.capital_signal(SYMBOL, cap(), DAY)['basis'], 'raw_ratio')
        self.save('2026-10-01', -.1)
        self.save('2024-04-01', -.1)
        self.save('2026-12-14', -.1)
        r = history.capital_signal(SYMBOL, cap(), DAY)
        self.assertEqual((r['samples'], r['basis'], r['percentile']), (20, 'historical_percentile', 50))

    def test_history_cap_and_no_intraday_comparison(self):
        with patch.object(history, '_prior', return_value=[.1] * 100) as prior:
            r = history.capital_signal(SYMBOL, cap(stamp=DAY + 'T19:00:00Z'), DAY)
        self.assertEqual(r['basis'], 'raw_ratio')
        prior.assert_not_called()
        self.assertFalse(r['closed'])
        self.assertTrue(history.closed(SYMBOL, datetime.fromisoformat('2026-11-27T13:00:00-05:00')))
        self.assertFalse(history.closed(SYMBOL, datetime.fromisoformat('2026-11-27T12:59:00-05:00')))

    def test_future_close_cannot_enter_intraday_history(self):
        self.now = CLOSE.replace(hour=15, minute=59)
        with patch.object(history, '_prior', side_effect=AssertionError('future close')):
            flow = history.capital_signal(SYMBOL, cap(), DAY)
        self.assertFalse(flow['closed'])
        self.assertIsNone(flow['score'])

    def test_no_timestamp_uses_raw_ratio_without_saving_a_close(self):
        r = history.capital_signal(SYMBOL, cap(stamp=None), DAY)
        self.assertEqual(r['score'], 60)
        self.assertFalse(r['closed'])
        self.assertEqual(history.record({'symbol': SYMBOL, 'as_of': DAY, 'capital_flow': r}, CLOSE),
                         'insufficient_data')
        self.assertFalse(history._file().exists())

    def test_history_uses_only_last_252_prior_closes(self):
        self.series([.25] * 252 + [-.3] * 4)
        current = history.capital_signal(SYMBOL, cap(), DAY)
        self.assertEqual((current['samples'], current['percentile']), (252, 0))

    def test_corrupt_history_preserved(self):
        history._file().write_bytes(b'bad history')
        flow = history.capital_signal(SYMBOL, cap(), DAY)
        self.assertEqual(flow['basis'], 'raw_ratio')
        self.assertIn('warning', flow)
        with self.assertRaises(ValueError):
            history.load_snapshots(SYMBOL)
        self.assertEqual(history._file().read_bytes(), b'bad history')

    def test_concurrent_close_record_and_idempotent_read(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            states = list(pool.map(lambda i: self.save(DAY, .1), range(8)))
        self.assertEqual(states.count('capital_only'), 1)
        self.assertEqual(states.count('already_recorded'), 7)
        self.assertEqual(history._prior(SYMBOL, date(2026, 12, 14)), [.1])
        self.assertEqual(history.load_snapshots(SYMBOL), [])


class TestDashboard(Isolated):
    def setUp(self):
        super().setUp()
        self.mocks = {}
        self.volatility = dashboard._volatility
        for name, value in {
            'get_underlying_price': 100, 'get_underlying_price_info': {},
            'tech_score': {'technical_score': 80, 'label': '强', 'as_of': DAY, 'intraday_bar': False},
            'val_analyze': {'main': {'percentile': 20}}, 'get_capital_flow_snapshot': cap(),
            'get_short_trades': {}, 'get_option_volume_realtime': {'pc_ratio': .6},
            '_volatility': {'score': 80, 'iv_hv_ratio': 4.0},
            'analyst_analyze': {'rating': {'total': 10, 'buy': 6, 'industry': {'name': 'Tech'}}},
            'get_finance_calendar': [{'infos': [{'date': DAY}]}],
            'assess_market_regime': {'regime': 'risk_off', 'max_bull_penalty': 12},
        }.items():
            self.mocks[name] = self.stack.enter_context(patch.object(dashboard, name, return_value=value))

    def run_dashboard(self, **kwargs):
        return dashboard.analyze(SYMBOL, quiet=True, **kwargs)

    def test_volatility_does_not_affect_direction_or_event_risk(self):
        premium = self.run_dashboard()
        self.mocks['_volatility'].return_value = {'score': 20, 'iv_hv_ratio': .25}
        discount = self.run_dashboard()
        self.assertEqual(premium['directional_score'], discount['directional_score'])
        self.assertEqual(premium['volatility_score'], 80)
        self.assertEqual(discount['event_risk_score'], 100)
        self.assertEqual(premium['event_risk']['max_penalty'], 15)
        self.assertNotIn('IV', str(premium['bull_factors']))
        self.assertNotIn('财报', str(premium['bear_factors']))
        self.assertEqual(premium['data_quality']['level'], 'partial')
        self.assertEqual(premium['coverage_pct'], 100)
        self.assertFalse(history._file().exists())

    def test_failed_pc_preserves_volatility_only(self):
        self.mocks['get_option_volume_realtime'].side_effect = ValueError('pc')
        result = self.run_dashboard()
        self.assertEqual(result['volatility_score'], 80)
        self.assertIsNone(result['dimensions']['期权定位']['score'])
        self.assertEqual(result['coverage_weight'], 80)

    def test_failed_iv_preserves_pc(self):
        self.mocks['_volatility'].side_effect = ValueError('iv')
        result = self.run_dashboard()
        self.assertIsNone(result['volatility_score'])
        self.assertEqual(result['dimensions']['期权定位']['score'], 60)

    def test_event_absent_is_not_zero(self):
        self.mocks['get_finance_calendar'].return_value = []
        result = self.run_dashboard(include_regime=False)
        self.assertIsNone(result['event_risk_score'])
        self.assertEqual(result['directional_score'], result['composite_score'])
        self.mocks['assess_market_regime'].assert_not_called()

    def test_shared_regime_and_bullish_floor(self):
        r = self.run_dashboard(shared_regime={'regime': 'caution', 'max_bull_penalty': 6})
        self.mocks['assess_market_regime'].assert_not_called()
        self.assertEqual(r['event_risk']['max_penalty'], 13)
        for value, expected in [(51, 50), (72, 57), (30, 30)]:
            self.assertEqual(model.aggregate(SYMBOL, factors(value), 15)['composite_score'], expected)

    def test_minimum_coverage_gate_uses_original_weights(self):
        r = model.aggregate(SYMBOL, {'技术面': 70, '资金面': 95}, 0, dict.fromkeys(model.WEIGHTS, 100))
        self.assertIsNone(r['directional_score'])
        self.assertEqual(r['coverage_weight'], 50)
        missing = factors()
        del missing['技术面']
        self.assertIsNone(model.aggregate(SYMBOL, missing, 0)['composite_score'])
        self.assertEqual(model.aggregate('700.HK', factors(), 0)['applicable_weight'], 80)

    def test_snapshot_exactly_once_and_no_broker_data(self):
        r = self.run_dashboard(record=True)
        self.assertEqual(r['record_status'], 'recorded')
        self.mocks['tech_score'].return_value['technical_score'] = 20
        self.assertEqual(self.run_dashboard(record=True)['record_status'], 'already_recorded')
        snapshot, = history.load_snapshots(SYMBOL)
        self.assertEqual(snapshot['scores']['技术面'], 80)
        self.assertEqual(snapshot['industry'], 'Tech')
        self.assertEqual(snapshot['regime'], 'risk_off')
        self.assertNotIn('price', snapshot)
        self.assertNotIn('position_qty', snapshot)
        self.assertEqual(snapshot['directional_score'], r['directional_score'])
        self.assertEqual(snapshot['observed_at'], r['observed_at'])

    def test_weekend_intraday_and_stale_technical_not_recorded(self):
        for moment in (CLOSE.replace(day=12), CLOSE.replace(hour=10), CLOSE.replace(day=14)):
            self.now = moment
            self.assertEqual(self.run_dashboard(record=True)['record_status'], 'outside_close')
        self.assertFalse(history._file().exists())

    def test_positive_flow_can_be_below_own_history(self):
        with patch.object(history, '_prior', return_value=[.3] * 20):
            result = self.run_dashboard()
        self.assertEqual(result['capital_flow']['score'], 0)
        self.assertTrue(any('历史分位' in text for text in result['bear_factors']))
        self.assertFalse(any('资金' in text for text in result['bull_factors']))

    def test_late_capital_fill_preserves_first_dashboard(self):
        self.mocks['get_capital_flow_snapshot'].return_value = {}
        early = self.run_dashboard(record=True)
        self.assertEqual(early['record_status'], 'recorded')
        self.mocks['get_capital_flow_snapshot'].return_value = cap()
        self.assertEqual(self.run_dashboard(record=True)['record_status'], 'capital_only')
        self.assertEqual(history._prior(SYMBOL, date(2026, 12, 14)), [.2])
        saved, = history.load_snapshots(SYMBOL)
        self.assertIsNone(saved['scores']['资金面'])
        self.assertEqual(saved['directional_score'], early['directional_score'])

    def test_volatility_uses_matched_hv_and_respects_zero(self):
        for name, value in {'get_option_expirations': ['2027-01-15'], 'regular_session_price': 100,
                            'rank_tenor_expiries': ['2027-01-15'], 'get_option_chain': [], 'get_atm_iv': .6,
                            'days_to_years': 30 / 252, 'get_kline_adjusted': []}.items():
            self.stack.enter_context(patch.object(dashboard, name, return_value=value))
        with patch.object(dashboard, 'hv_window', return_value={'historical_volatility': .2}) as window:
            vol = self.volatility(SYMBOL, 100)
            window.assert_called_once_with([], SYMBOL, 30)
        self.assertEqual((vol['score'], vol['iv_hv_ratio'], vol['status']), (75, 3, 'premium'))
        with patch.object(dashboard, 'hv_window', return_value={'historical_volatility': 0}):
            zero = self.volatility(SYMBOL, 100)
        self.assertEqual(zero['status'], 'zero_hv')
        self.assertIsNone(zero['score'])

    def test_snapshot_write_failure_keeps_dashboard(self):
        with patch.object(history, 'record', side_effect=OSError('disk full')):
            r = self.run_dashboard(record=True)
        self.assertEqual(r['record_status'], 'error')
        self.assertIsNotNone(r['directional_score'])

    def test_scanner_does_not_replace_missing_full_score(self):
        rows = [{'status': 'ok', 'technical_score': 95, 'symbol': 'missing'},
                {'status': 'ok', 'directional_score': 55, 'composite_score': 50, 'symbol': 'known'}]
        for field in ('direction', 'composite', 'actionable'):
            self.assertEqual(scanner._sort_items(rows, field, 'full')[0]['symbol'], 'known')
        with self.assertRaisesRegex(ValueError, 'full'):
            scanner.scan_watchlist([SYMBOL], record=True)


class TestReplay(Isolated):
    def test_next_open_entry_costs_and_daily_drawdown(self):
        data = fixture(10)
        bars = data[SYMBOL]['bars']
        bars[7]['close'] = 140
        bars[8]['close'] = 80
        bars[9]['close'] = 110
        out = replay(data, horizons=[2], cost_bps=10)['test']
        self.assertEqual(out['trades'], 1)
        self.assertEqual(out['total_return_pct'], 9.79)
        self.assertEqual(out['max_drawdown_pct'], 20.1)
        self.assertEqual(out['buy_hold_pct'], 9.79)
        trade, = out['trades_detail']
        self.assertEqual(trade['signal_date'], bars[7]['date'])
        self.assertEqual(trade['entry_date'], bars[8]['date'])
        self.assertEqual(trade['exit_date'], bars[9]['date'])

    def test_purged_dates_and_no_overlapping_positions(self):
        r = replay(fixture(100), horizons=[5])
        self.assertEqual((r['purged'], r['pending']), (5, 5))
        self.assertEqual(r['test']['trades'], 5)
        trades = r['test']['trades_detail']
        for i in range(1, len(trades)):
            self.assertGreater(trades[i]['entry_date'], trades[i-1]['exit_date'])
        self.assertLess(r['train']['last_exit'], r['test']['first_signal'])

    def test_short_simulation_and_flat_trades(self):
        data = fixture(10, value=10)
        data[SYMBOL]['bars'][-1]['close'] = 90
        self.assertEqual(replay(data)['test']['trades'], 0)
        r = replay(data, side='short')['test']
        self.assertEqual((r['trades'], r['wins'], r['win_rate_pct']), (2, 1, 50))
        self.assertEqual(r['total_return_pct'], 10)
        self.assertIsNone(r['payoff_ratio'])
        self.assertEqual(r['by_side']['short']['trades'], 2)

    def test_payoff_and_profit_factor_are_distinct(self):
        s = bt._stats([{'net_pct': r} for r in [5, 15, -5]])
        self.assertEqual(s['payoff_ratio'], 2)
        self.assertEqual(s['profit_factor'], 4)
        self.assertIsNone(bt._stats([])['win_rate_pct'])

    def test_snapshot_uses_no_live_fundamentals(self):
        data = fixture(12, value=60)
        for snap in data[SYMBOL]['snapshots']:
            snap['penalty'] = 12
        with patch.object(dashboard, 'analyze', side_effect=AssertionError('lookahead')):
            self.assertGreater(replay(data)['test']['trades'], 0)
            self.assertEqual(replay(data, score_key='composite_score')['test']['trades'], 0)

    def test_no_snapshots_no_invented_dashboard(self):
        data = fixture()
        data[SYMBOL].pop('snapshots')
        with self.assertRaisesRegex(ValueError, '快照'):
            replay(data)

    def test_snapshot_never_carried_forward(self):
        data = fixture(20)
        data[SYMBOL]['snapshots'] = data[SYMBOL]['snapshots'][::2]
        r = replay(data)
        self.assertEqual(r['test']['observations'], 3)
        self.assertEqual(r['test']['trades'], 3)

    def test_rejects_future_pre_close_and_other_symbol(self):
        for update in ({'observed_at': '2024-01-02T14:00:00-05:00'}, {'observed_at': '2024-01-03T18:00:00-05:00'},
                       {'symbol': 'Y.US'}, {'observed_at': '2024-01-02T19:00:00'}, {'scores': {'资金面': 102}},
                       {'penalty': -2}, {'regime': {}}):
            data = fixture(10)
            data[SYMBOL]['snapshots'][0].update(update)
            with self.assertRaises(ValueError):
                replay(data)

    def test_malformed_snapshot_inputs_are_rejected(self):
        for invalid in (None, {}, [dict(observation(DAY), date=None)],
                        [observation('2024-01-02', scores=dict(factors(), unknown=1))]):
            data = {SYMBOL: {'bars': fixture(10)[SYMBOL]['bars'], 'snapshots': invalid}}
            with self.assertRaises(ValueError):
                replay(data)

    def test_short_loss_stops_at_insolvency(self):
        data = fixture(10, value=20)
        data[SYMBOL]['bars'][8].update(high=250, close=230)
        result = replay(data, side='short', horizons=[2])['test']
        self.assertTrue(result['bankrupt'])
        self.assertEqual(result['max_drawdown_pct'], 100)
        self.assertEqual(result['total_return_pct'], -100)
        self.assertEqual(result['trades_detail'][0]['exit_date'], data[SYMBOL]['bars'][8]['date'])

    def test_duplicate_snapshot_fails(self):
        data = fixture(10)
        data[SYMBOL]['snapshots'].append(data[SYMBOL]['snapshots'][0])
        with self.assertRaisesRegex(ValueError, '重复'):
            replay(data)

    def test_invalid_price_and_dates_rejected(self):
        for changes in ({'close': None}, {'open': 0}, {'low': 101}, {'date': '2024-01-02'}, {'date': 'bad'}):
            data = fixture(10)
            data[SYMBOL]['bars'][1].update(changes)
            with self.assertRaises(ValueError):
                replay(data)
        data = fixture(10)
        data[SYMBOL]['bars'].pop(5)
        with self.assertRaisesRegex(ValueError, '断档'):
            replay(data)

    def test_drops_current_unclosed_and_honors_mourning_day(self):
        self.assertEqual(common.previous_us_session(date(2025, 1, 10)), date(2025, 1, 8))
        self.now = CLOSE.replace(hour=11)
        bars = [dict(fixture(1)[SYMBOL]['bars'][0], date=DAY)]
        self.assertEqual(bt._bars(SYMBOL, bars, None), [])
        self.now = CLOSE
        self.assertEqual(len(bt._bars(SYMBOL, bars, None)), 1)

    def test_signal_uses_same_technical_code_and_no_future_data(self):
        data = fixture(312)
        bars = data[SYMBOL]['bars']
        for i, row in enumerate(bars):
            row['close'] = 90 + i % 20
        ind = bt.compute_from_bars(SYMBOL, bars[:300], closed=True)
        expected = technical.score_indicators(SYMBOL, ind)['technical_score']
        signals = bt._signals(SYMBOL, bars, 'technical', [], None, 'technical_score')
        self.assertEqual(signals[0]['score'], expected)
        self.assertEqual(signals[0]['date'], bars[299]['date'])
        bars[305]['close'] = 130
        revised = bt._signals(SYMBOL, bars, 'technical', [], None, 'technical_score')
        self.assertEqual(signals[:6], revised[:6])

    def test_technical_window_requires_volume_and_warmup(self):
        with self.assertRaisesRegex(ValueError, '300'):
            bt.backtest(fixture(299))
        data = fixture(310)
        data[SYMBOL]['bars'][5]['volume'] = None
        with self.assertRaisesRegex(ValueError, '成交量'):
            bt.backtest(data)

    def test_empty_horizon_and_missing_observations(self):
        r = replay(fixture(10), horizons=[20])
        self.assertEqual(r['test']['observations'], 0)
        self.assertIsNone(r['test']['total_return_pct'])
        self.assertTrue(r['test']['small_sample'])

    def test_invalid_inputs_fail_before_computing_returns(self):
        cases: tuple[dict, ...] = ({'horizons': []}, {'horizons': [2, 2]}, {'horizons': [0]}, {'horizons': [True]},
                                  {'low': 60, 'high': 50}, {'cost_bps': float('nan')}, {'cost_bps': -1},
                                  {'split_date': '2020-01-01'}, {'mode': 'technical', 'calibrate': True},
                                  {'score_key': 'composite_score'}, {'low': False}, {'cost_bps': True})
        for options in cases:
            with self.assertRaises(ValueError):
                bt.backtest(fixture(10), **options)

    def test_offline_cli_and_json(self):
        source = self.root / 'bars.json'
        source.write_text(json.dumps(fixture(20)), encoding='utf8')
        with patch.object(sys, 'argv', ['backtest', '--input', str(source), '--mode', 'dashboard', '--json']), \
             contextlib.redirect_stdout(io.StringIO()) as stream:
            bt.main()
        self.assertEqual(json.loads(stream.getvalue())['mode'], 'dashboard')


class TestCalibration(Isolated):
    def training_data(self):
        data = fixture(110)
        for i, row in enumerate(data[SYMBOL]['snapshots'][:-1]):
            direction = 1 if i % 2 else -1
            row['scores']['技术面'] = 50 + 40 * direction
            row['scores']['资金面'] = 50 - 40 * direction
            data[SYMBOL]['bars'][i + 1]['close'] = 100 + 3 * direction
        return data

    def fit(self, data):
        return bt.backtest(data, mode='dashboard', calibrate=True, horizons=[1])['models']['1']

    def test_hierarchy_prior_and_weight_sum(self):
        fitted = self.fit(self.training_data())
        for industry, regime in [('Tech', 'neutral'), ('Tech', 'other'), ('Other', 'neutral'), ('Other', 'other')]:
            weights, meta = model.select_weights(SYMBOL, industry, regime, DAY, fitted)
            self.assertAlmostEqual(sum(weights.values()), 90)
            self.assertGreater(weights['技术面'], 30)
            self.assertLess(weights['资金面'], 20)
            self.assertEqual(meta['factors']['技术面']['industry'], 'Tech' if industry == 'Tech' else None)
            self.assertEqual(meta['factors']['技术面']['regime'], 'neutral' if regime == 'neutral' else None)
        self.assertEqual(model.select_weights('700.HK', 'Tech', 'neutral', DAY, fitted)[1]['source'], 'default')
        self.assertEqual(model.select_weights(SYMBOL, 'Tech', 'neutral', '2021-01-01', fitted)[0], model.WEIGHTS)

    def test_holdout_cannot_change_fitted_weights(self):
        data = self.training_data()
        fitted = self.fit(data)
        for bar in data[SYMBOL]['bars']:
            if bar['date'] >= fitted['valid_from']:
                bar['close'] = 149
        self.assertEqual(fitted, self.fit(data))

    def test_sparse_or_constant_inputs_do_not_fit(self):
        self.assertEqual(self.fit(fixture(110))['profiles'], [])
        self.assertEqual(self.fit(fixture(15))['profiles'], [])
        data = self.training_data()
        report = bt.backtest(data, mode='dashboard', calibrate=True, horizons=[5])
        self.assertFalse(report['models']['5']['profiles'])

    def test_calibration_reports_actual_matched_count(self):
        limited = replay(fixture(20), calibrate=True)
        self.assertNotIn('calibrated_test', limited)
        self.assertEqual(limited['calibration'], {'matched': 0, 'fallback': 5})
        result = replay(self.training_data(), calibrate=True)
        self.assertEqual(result['calibration'], {'matched': 32, 'fallback': 0})
        self.assertEqual(result['test']['observations'], result['calibrated_test']['observations'])

    def test_duplicate_groups_empty_factors_and_bad_horizons_fail(self):
        path = self.root / 'model.json'
        fitted = self.fit(self.training_data())
        profiles = fitted['profiles']
        for bad in (dict(fitted, profiles=profiles * 2), dict(fitted, profiles=[dict(profiles[0], factors={})]),
                    dict(fitted, horizon=True), dict(fitted, horizon=253)):
            path.write_text(json.dumps(bad), encoding='utf8')
            with self.assertRaises(ValueError):
                model.load_model(str(path))

    def test_cli_export_and_refuse_overwrite(self):
        source = self.root / 'source.json'
        target = self.root / 'weights.json'
        source.write_text(json.dumps(self.training_data()), encoding='utf8')
        argv = ['backtest', '--input', str(source), '--mode', 'dashboard', '--calibrate',
                '--horizons', '1', '--model-out', str(target), '--json']
        with patch.object(sys, 'argv', argv), contextlib.redirect_stdout(io.StringIO()) as stream:
            bt.main()
            self.assertEqual(json.loads(stream.getvalue())['models']['1'], model.load_model(str(target)))
            saved = target.read_bytes()
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                bt.main()
            self.assertEqual(error.exception.code, 1)
            self.assertEqual(saved, target.read_bytes())

    def test_file_validation_and_export_roundtrip(self):
        path = self.root / 'model.json'
        model_data = self.fit(self.training_data())
        path.write_text(json.dumps(model_data), encoding='utf8')
        self.assertEqual(model.load_model(str(path)), model_data)
        model_data['profiles'][0]['factors']['技术面']['multiplier'] = 3
        path.write_text(json.dumps(model_data), encoding='utf8')
        with self.assertRaises(ValueError):
            model.load_model(str(path))
        path.write_text('bad', encoding='utf8')
        with self.assertRaises(ValueError):
            model.load_model(str(path))
