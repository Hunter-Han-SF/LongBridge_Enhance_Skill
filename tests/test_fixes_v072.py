"""Offline regressions for v0.7.2 data quality and trading sessions."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
for folder in ('', 'decision', 'quote', 'technical', 'fundamental', 'intraday'):
    sys.path.insert(0, str(SCRIPTS / folder))

import analyze_buy_sell as dashboard  # noqa: E402
import calc_indicators as indicators  # noqa: E402
import calc_iv_percentile as percentile  # noqa: E402
import calc_iv_rank as rank  # noqa: E402
import calc_technical_score as score  # noqa: E402
import common  # noqa: E402
import get_financial_health as health  # noqa: E402
import get_iv_history as history  # noqa: E402
import get_option_chain as chain  # noqa: E402
import get_option_quote as quote  # noqa: E402
import get_option_strategy as strategy  # noqa: E402
import get_option_volatility as volatility  # noqa: E402
import get_vwap_analysis as vwap  # noqa: E402

SYMBOL = 'X.US'
EXPIRY = '2030-01-18'
EST = timezone(timedelta(hours=-5))
FRIDAY = datetime(2026, 12, 11, 10, tzinfo=EST)


def bars(n, end=None):
    rows = []
    day = end or FRIDAY.date()
    for i in range(n):
        px = 100 + i % 7
        rows.append({'open': px, 'high': px + 1, 'low': px - 1, 'close': px,
                     'time': day.isoformat(), 'volume': 100 + i})
        day = common.previous_us_session(day)
    return rows[::-1]


def capture(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


def observation(day, value, hour=16):
    return {'date': day, 'tenor_days': 30, 'atm_iv_pct': value,
            'observed_at': f'{day}T{hour:02d}:00:00-05:00'}


class ClosedMarketCase(unittest.TestCase):
    """固定当前市场时钟，历史时间戳仍按实际时区转换。"""

    def setUp(self):
        market_now = common.market_now

        def frozen(symbol_or_market='US', now=None):
            return market_now(symbol_or_market, now if now is not None else FRIDAY.replace(day=12))

        clock = patch.object(common, 'market_now', side_effect=frozen)
        clock.start()
        self.addCleanup(clock.stop)


class TestIVTradingDay(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'X_US.json'
        env = patch.dict(os.environ, {'LBR_IV_HISTORY_DIR': directory.name, 'LBR_AUTO_IV_RECORD': '1'})
        env.start()
        self.addCleanup(env.stop)
        clock = patch.object(history, 'market_now', return_value=FRIDAY)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        data = patch.object(history, 'get_current_atm_iv', return_value=(.25, {'tenor_days': 30, 'source_expiries': []}))
        self.data = data.start()
        self.addCleanup(data.stop)

    def test_non_sessions_skip_manual_and_automatic_capture(self):
        for stamp in (FRIDAY.replace(hour=8), FRIDAY.replace(day=12), FRIDAY.replace(day=13),
                      FRIDAY.replace(day=25), FRIDAY.replace(month=11, day=26)):
            self.clock.return_value = stamp
            self.assertFalse(history.maybe_record_daily_iv(SYMBOL))
            r = history.iv_history(SYMBOL, quiet=True)
            self.assertFalse(r['appended_today'])
            self.assertIn(r['capture_status'], ('pre_open', 'non_trading_day'))
        self.data.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_after_close_updates_once_and_uses_same_file(self):
        self.assertTrue(history.maybe_record_daily_iv('x.us'))
        self.assertFalse(history.maybe_record_daily_iv(SYMBOL))
        self.clock.return_value = FRIDAY.replace(hour=16)
        self.data.return_value = (.30, {'tenor_days': 30, 'source_expiries': [
            {'quote_times': ['2026-12-11T21:00:00Z']}]})
        self.assertTrue(history.maybe_record_daily_iv(SYMBOL))
        self.assertFalse(history.maybe_record_daily_iv(SYMBOL))
        self.assertEqual(self.data.call_count, 2)
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]['session'], 'after_close')
        self.assertEqual(saved[0]['quote_freshness'], 'same_day')
        self.assertEqual(saved[0]['atm_iv_pct'], 30)

    def test_half_day_close_updates_at_one_pm(self):
        self.clock.return_value = FRIDAY.replace(month=11, day=27, hour=12)
        self.assertTrue(history.maybe_record_daily_iv(SYMBOL))
        self.clock.return_value = self.clock.return_value.replace(hour=13)
        self.assertTrue(history.maybe_record_daily_iv(SYMBOL))
        self.assertEqual(history._load_history(SYMBOL)[0]['session'], 'after_close')

    def test_batch_on_weekend_skips_quote_warmup(self):
        self.clock.return_value = FRIDAY.replace(day=12)
        with patch.object(history, 'get_batch_quotes') as quote_fetch:
            result = capture(history.batch_iv_history, ['X.US', 'x.us', 'Y.US'])
        self.assertEqual(result['total'], 2)
        self.assertFalse(result['appended'])
        quote_fetch.assert_not_called()
        self.data.assert_not_called()

    def test_stale_quote_does_not_overwrite_history(self):
        original = [observation('2026-12-10', 30)]
        history._save_history(SYMBOL, original)
        self.data.return_value = (.20, {'tenor_days': 30, 'source_expiries': [
            {'quote_times': ['2026-12-10T21:00:00Z']}]})
        self.assertEqual(history.iv_history(SYMBOL, quiet=True)['capture_status'], 'quote_date_mismatch')
        self.assertEqual(history._load_history(SYMBOL), original)

    def test_saved_quote_dates_are_revalidated(self):
        bad = dict(observation('2026-12-11', 50), source_expiries=[{'quote_times': ['2026-12-10T21:00:00Z']}])
        self.assertFalse(history.comparable_iv_series([bad]))
        self.data.return_value = (.25, {'tenor_days': 30, 'source_expiries': [
            {'quote_times': ['2026-12-11T21:00:00Z']}, {'quote_times': []}]})
        result = history.iv_history(SYMBOL, quiet=True)
        self.assertEqual(result['quote_freshness'], 'unknown')
        self.assertEqual(result['comparable_points'], 1)

    def test_legacy_history_filters_and_prioritizes_close(self):
        raw = [observation('2026-12-11', 30), observation('2026-12-11', 28, 11),
               observation('2026-12-12', 44), observation('2026-12-14', 32, 8),
               observation('2026-12-25', 57), None]
        self.assertEqual(history.comparable_iv_series(raw), raw[:1])

    def test_weekend_rank_uses_friday_only(self):
        self.clock.return_value = FRIDAY.replace(day=12)
        history._save_history(SYMBOL, [observation('2026-12-10', 20), observation('2026-12-11', 25),
                                       observation('2026-12-12', 99), observation('2026-12-14', 19)])
        for func, field in [(rank.calc_iv_rank, 'iv_rank'), (percentile.calc_iv_percentile, 'iv_percentile')]:
            r = capture(func, SYMBOL, min_points=2, allow_proxy=False)
            self.assertEqual((r['as_of'], r[field], r['data_points']), ('2026-12-11', 100, 2))
        self.data.assert_not_called()

    def test_weekend_rejects_older_sample(self):
        self.clock.return_value = FRIDAY.replace(day=12)
        history._save_history(SYMBOL, [observation('2026-12-10', 20)])
        with self.assertRaisesRegex(ValueError, '2026-12-11'):
            rank.calc_iv_rank(SYMBOL)

    def test_bad_local_file_preserved(self):
        self.path.write_text('[invalid', encoding='utf-8')
        self.assertFalse(history.maybe_record_daily_iv(SYMBOL))
        with self.assertRaises(ValueError):
            history.iv_history(SYMBOL, quiet=True)
        self.assertEqual(self.path.read_text(encoding='utf-8'), '[invalid')

    def test_manual_refresh_keeps_legacy_tenor(self):
        history._save_history(SYMBOL, [{'date': '2026-12-11', 'atm_iv_pct': 21}])
        self.assertTrue(history.iv_history(SYMBOL, quiet=True)['appended_today'])
        self.assertEqual(history.iv_history(SYMBOL, quiet=True)['data_points'], 2)
        self.assertEqual(history.iv_history(SYMBOL, append=False, quiet=True)['comparable_points'], 1)


class TestHVSamples(ClosedMarketCase):
    def analyze(self, rows):
        with patch.object(volatility, 'get_underlying_price', return_value=100), \
             patch.object(volatility, 'get_option_chain', return_value=[{'strike': 100, 'call_iv': .35}]), \
             patch.object(volatility, 'days_to_years', return_value=30 / 252), \
             patch.object(volatility, 'get_kline_adjusted', return_value=rows), \
             patch.object(volatility, 'maybe_record_daily_iv'):
            return capture(volatility.analyze, SYMBOL, expiry=EXPIRY, hv_days=30)

    def test_short_window_no_valuation(self):
        r = self.analyze(bars(4))
        self.assertEqual(r['hv_returns'], 3)
        for key in ('historical_volatility', 'hv_pct', 'iv_hv_ratio', 'valuation'):
            self.assertIsNone(r[key])

    def test_bad_close_duplicate_and_gap_do_not_bridge(self):
        for error in ('bad', 'duplicate', 'gap', 'bad_date'):
            rows = bars(40)
            if error == 'gap':
                rows.pop(-6)
            elif error == 'duplicate':
                rows[-6]['time'] = rows[-5]['time']
            elif error == 'bad_date':
                rows[-6]['time'] = 'invalid'
            else:
                rows[-6]['close'] = None
            self.assertFalse(self.analyze(rows)['hv_complete'], error)

    def test_zero_volatility_is_real(self):
        r = self.analyze([dict(row, close=100) for row in bars(31)])
        self.assertEqual((r['hv_pct'], r['hv_complete']), (0, True))
        self.assertIsNone(r['iv_hv_ratio'])
        self.assertIsNone(r['valuation'])

    def test_excludes_unfinished_bar(self):
        rows = bars(32)
        with patch.object(common, 'kline_last_bar_in_progress', return_value=True):
            r = self.analyze(rows)
        self.assertEqual(r['hv_as_of'], '2026-12-10')
        self.assertAlmostEqual(r['historical_volatility'], common.calc_hv([b['close'] for b in rows[:-1]]))

    def test_hv_crosses_holiday_without_requiring_holiday_bar(self):
        r = self.analyze(bars(31))
        self.assertTrue(r['hv_complete'])
        self.assertEqual(r['hv_returns'], 30)
        self.assertEqual(r['hv_as_of'], '2026-12-11')

    def test_proxy_preserves_latest_zero_and_caps_at_252(self):
        rows = bars(300)
        for row in rows[-35:]:
            row['close'] = 100
        p = history.calc_hv_proxy_metrics(SYMBOL, 25, kline_fn=lambda *a, **kw: rows)
        assert p is not None
        self.assertEqual((p['hv_current_pct'], p['rolling_samples'], p['vrp_pct']), (0, 252, 25))
        self.assertIsNone(p['iv_hv_ratio'])
        rows[-1]['close'] = None
        self.assertIsNone(history.calc_hv_proxy_metrics(SYMBOL, 25, kline_fn=lambda *a, **kw: rows))

    def test_proxy_reports_a_partial_year(self):
        proxy = history.calc_hv_proxy_metrics(SYMBOL, 33, kline_fn=lambda *a, **kw: bars(55))
        assert proxy is not None
        self.assertFalse(proxy['full_year'])
        self.assertEqual(proxy['rolling_samples'], 25)
        self.assertIsNone(proxy['above_hv_52w_high'])
        self.assertIsNone(proxy['below_hv_52w_low'])

    def test_dashboard_does_not_score_short_hv(self):
        with patch.object(dashboard, 'get_option_volume_realtime', return_value={'pc_ratio': None}), \
             patch.object(dashboard, 'get_option_expirations', return_value=[EXPIRY]), \
             patch.object(dashboard, 'get_option_chain', return_value=[{'strike': 100, 'call_iv': .35}]), \
             patch.object(dashboard, 'days_to_years', return_value=30 / 252), \
             patch.object(dashboard, 'get_kline_adjusted', return_value=bars(4)), \
             patch.object(dashboard, 'maybe_record_daily_iv'):
            self.assertIsNone(dashboard._dim_options(SYMBOL, [], [], price=100)[0])


class TestVWAP(ClosedMarketCase):
    rows = [{'time': '2026-12-11T14:30:00Z', 'volume': 2, 'turnover': 200, 'close': 99},
            {'time': '2026-12-11T14:31:00Z', 'volume': 3, 'turnover': 315, 'close': 104}]

    def test_timeshares_and_wrong_day_exclusion(self):
        rows: list[dict] = [dict(row, price=101, avg_price=100) for row in self.rows]
        rows.append(dict(rows[-1], time='2026-12-10T14:31:00Z', price=999))
        with patch.object(common, 'run_cli', side_effect=[{'timeshares': rows}, bars(1)]):
            r = capture(vwap.analyze, SYMBOL, '20261211')
        self.assertEqual((r['source'], r['points'], r['vwap']), ('intraday', 2, 100))
        self.assertEqual(r['coverage_pct'], 100)
        self.assertEqual(r['missing_minutes'], 388)
        self.assertEqual(r['volume_coverage_pct'], 5)
        self.assertIn('不足', r['verdict'])

    def test_empty_history_rebuild_by_turnover_sorted_and_deduplicated(self):
        rows = [self.rows[1], self.rows[0], self.rows[1],
                dict(self.rows[0], time='2026-12-12T04:00:00+00:00', volume=9, turnover=1800)]
        with patch.object(common, 'run_cli', side_effect=[{'timeshares': []}, rows, bars(1)]) as cli:
            r = capture(vwap.analyze, SYMBOL, '2026-12-11')
        self.assertEqual(cli.call_args_list[0].args[-1], '20261211')
        self.assertEqual(r['source'], 'kline_history_1m')
        self.assertEqual(r['vwap'], 103)
        self.assertEqual(r['minute_volume'], 5)
        self.assertEqual(r['trading_date'], '2026-12-11')

    def test_regular_session_excludes_after_hours_and_accepts_zero_volume(self):
        rows = [*self.rows, dict(self.rows[0], time='2026-12-11T14:32:00Z', volume=0, turnover=0),
                dict(self.rows[0], time='2026-12-11T21:01:00Z', turnover=900)]
        with patch.object(common, 'run_cli', side_effect=[[], rows, []]):
            r = capture(vwap.analyze, SYMBOL, '20261211')
        self.assertEqual((r['points'], r['vwap']), (3, 103))
        self.assertIsNone(r['daily_volume'])

    def test_default_session_excludes_extended_rows_before_resolving_date(self):
        rows = [{'time': stamp, 'avg_price': px, 'price': px, 'volume': 1} for stamp, px in (
            ('2026-12-10T14:30:00Z', 90), ('2026-12-11T15:59:00', 103),
            ('2026-12-11T21:04:00Z', 999), ('2026-12-14T13:10:00Z', 990))]
        with patch.object(common, 'run_cli', side_effect=[rows, bars(1)]):
            r = capture(vwap.analyze, SYMBOL)
        self.assertEqual((r['trading_date'], r['vwap'], r['points']), ('2026-12-11', 103, 1))
        self.assertEqual(r['minute_volume'], 1)

    def test_only_wrong_date_is_unavailable(self):
        with patch.object(common, 'run_cli', side_effect=[self.rows, self.rows]), self.assertRaises(ValueError):
            vwap.analyze(SYMBOL, '20261210')

    def test_bad_turnover_rejects_fallback(self):
        rows = [self.rows[0], dict(self.rows[-1], turnover=None)]
        with patch.object(common, 'run_cli', side_effect=[[], rows]), self.assertRaisesRegex(ValueError, '成交额'):
            vwap.analyze(SYMBOL, '20261211')

    def test_half_day_and_missing_volume(self):
        rows = [{'time': '2026-11-27T14:30:00Z', 'price': 101, 'avg_price': 100}]
        with patch.object(common, 'run_cli', return_value=rows) as cli:
            r = capture(vwap.analyze, SYMBOL, '20261127')
        self.assertEqual((r['expected_minutes'], r['missing_minutes']), (210, 209))
        self.assertIsNone(r['volume_coverage_pct'])
        self.assertEqual(cli.call_count, 1)

    def test_all_session_does_not_compare_regular_daily_volume(self):
        with patch.object(common, 'run_cli', side_effect=[[], self.rows]) as cli:
            r = capture(vwap.analyze, SYMBOL, '20261211', session='all')
        self.assertIn('all', cli.call_args.args)
        self.assertIsNone(r['time_coverage_pct'])
        self.assertIsNone(r['volume_coverage_pct'])


class TestTechnicalAndReports(ClosedMarketCase):
    def test_invalid_last_bar_suppresses_signal_and_score(self):
        rows = bars(70)
        rows[-1]['high'] = None
        with patch.object(indicators, 'get_kline_adjusted', return_value=rows):
            r = indicators.compute_all(SYMBOL)
            self.assertFalse(r['latest_bar_valid'])
            self.assertEqual((r['price'], r['signals'], r['dropped_bars']), (None, [], 1))
            self.assertEqual((r['as_of'], r['latest_bar_date']), ('2026-12-10', '2026-12-11'))
            with self.assertRaisesRegex(ValueError, '暂停'):
                score.score(SYMBOL, quiet=True)

    def test_short_range_not_used_as_52_week_position(self):
        with patch.object(indicators, 'get_kline_adjusted', return_value=bars(60)):
            r = indicators.compute_all(SYMBOL)
            self.assertIsNone(r['position_52w']['position'])
            self.assertIsNotNone(r['position_actual']['position'])
            self.assertEqual(r['position_window_bars'], 60)
            self.assertFalse(any('52 周' in item for item in r['signals']))
            self.assertEqual(score.score(SYMBOL, quiet=True)['score_basis'], 90)

    def test_full_window_and_hole(self):
        rows = bars(260)
        with patch.object(indicators, 'get_kline_adjusted', return_value=rows):
            self.assertTrue(indicators.compute_all(SYMBOL)['position_52w_complete'])
            rows[-40]['close'] = None
            self.assertFalse(indicators.compute_all(SYMBOL)['position_52w_complete'])

    def test_missing_trading_date_keeps_actual_range_only(self):
        rows = bars(270)
        rows.pop(-25)
        with patch.object(indicators, 'get_kline_adjusted', return_value=rows):
            r = indicators.compute_all(SYMBOL)
        self.assertEqual(r['position_window_bars'], 252)
        self.assertFalse(r['position_52w_complete'])

    def test_duplicate_dates_rejected(self):
        rows = bars(60)
        rows[-1]['time'] = rows[-2]['time']
        with patch.object(indicators, 'get_kline_adjusted', return_value=rows), self.assertRaisesRegex(ValueError, '重复'):
            indicators.compute_all(SYMBOL)

    def report(self, name='Liabilities(USD)', **fields):
        sample = {'period': 'Q3 2026', 'year': 2026, 'fp_end': '123'}
        accounts = [
            {'name': 'Gross Profit Margin', 'values': [dict(sample, value='65.1')]},
            {'name': 'Total Assets（USD）', 'values': [dict(sample, value=200)]},
            {'name': name, 'values': [dict(sample, value=60, **fields)]},
        ]
        data = {'list': {'BS': {'indicators': [{'accounts': accounts}]}}}
        with patch.object(health, 'get_financial_report', return_value=data):
            return health.analyze(SYMBOL, quiet=True)

    def test_english_aliases(self):
        r = self.report()
        self.assertEqual(r['items']['gross_margin']['value'], 65.1)
        self.assertEqual(r['computed']['debt_ratio_pct'], 30)
        self.assertIsNone(self.report('Current Liabilities(USD)')['computed']['debt_ratio_pct'])

    def test_period_end_and_currency_mismatch(self):
        for kwargs in ({'fp_end': '321'}, {'period': 'Q2 2026'}, {'currency': 'HKD'}, {'name': 'Liabilities(HKD)'}):
            self.assertIsNone(self.report(**kwargs)['computed']['debt_ratio_pct'])


class TestChainQuotes(unittest.TestCase):
    def test_listed_codes_and_partial_batch(self):
        rows = [{'strike': '100', 'call_symbol': 'ALT_CALL', 'put_symbol': 'ALT_PUT', 'call_vol': 0},
                {'strike': 110, 'put_symbol': 'OTHER', 'standard': 'false'}]
        quotes = [{'symbol': 'ALT_PUT', 'last': 2, 'volume': 6, 'implied_volatility': '30%'},
                  {'symbol': 'ALT_CALL', 'last': '3.5', 'volume': 10, 'implied_volatility': '.25'}]
        with patch.object(common, 'run_cli', side_effect=[rows, quotes]) as cli:
            out = capture(chain.get_chain, SYMBOL, EXPIRY)
        self.assertEqual(cli.call_args.args, ('option', 'quote', 'ALT_CALL', 'ALT_PUT'))
        self.assertEqual((out[0]['call_vol'], out[0]['call_last'], out[0]['put_iv']), (0, 3.5, .3))
        self.assertEqual(out[0]['call_quote_fields'], ['last', 'iv'])
        self.assertEqual(len(out), 1)

    def test_duplicate_strike_keeps_quote_and_code_together(self):
        rows = [{'strike': 100, 'call_symbol': 'STALE', 'call_vol': 999, 'put_symbol': 'P'},
                {'strike': 100, 'call_symbol': 'C', 'call_iv': .33, 'call_last': 3, 'call_vol': 7}]
        for raw in (rows, rows[::-1]):
            with patch.object(common, 'run_cli', side_effect=[raw, [{'symbol': 'P', 'last': 2}]]) as cli:
                merged, = common.get_option_chain(SYMBOL, EXPIRY)
            self.assertEqual(cli.call_args.args, ('option', 'quote', 'P'))
            self.assertEqual((merged['call_symbol'], merged['call_vol'], merged['call_iv']), ('C', 7, .33))
            self.assertEqual((merged['put_symbol'], merged['put_last']), ('P', 2))

    def test_ambiguous_codes_fail_before_batch_quote(self):
        for rows in ([{'strike': 100, 'call_symbol': 'C'}, {'strike': 100, 'call_symbol': 'OTHER'}],
                     [{'strike': 100, 'call_symbol': name, 'call_iv': .33} for name in ('C', 'OTHER')],
                     [{'strike': 100, 'call_symbol': 'C'}, {'strike': 101, 'call_symbol': 'C'}],
                     [{'strike': 100, 'call_symbol': 'C', 'put_symbol': 'C'}]):
            with patch.object(common, 'run_cli', return_value=rows) as cli, self.assertRaisesRegex(ValueError, '代码'):
                common.get_option_chain(SYMBOL, EXPIRY)
            self.assertEqual(cli.call_count, 1)

    def test_chunks_and_omitted_contract(self):
        rows = [{'strike': i + 1, 'call_symbol': f'X{i}'} for i in range(51)]
        with patch.object(common, 'run_cli', side_effect=[rows, [], [{'symbol': 'X50', 'last': 3}]]) as cli:
            result = common.get_option_chain(SYMBOL, EXPIRY)
        self.assertEqual(len(cli.call_args_list[1].args), 52)
        self.assertNotIn('call_last', result[0])
        self.assertEqual(result[-1]['call_last'], 3)

    def test_optional_quote_failure_keeps_original_chain(self):
        rows = [{'strike': 100, 'call_symbol': 'C', 'call_last': 3}]
        with patch.object(common, 'run_cli', side_effect=[rows, common.LongbridgeCliError('rate limit')]):
            self.assertEqual(common.get_option_chain(SYMBOL, EXPIRY), rows)

    def test_no_request_when_complete(self):
        row = {'strike': 100, 'call_symbol': 'C', 'call_iv': .2, 'call_vol': 0, 'call_last': 4}
        with patch.object(common, 'run_cli', return_value=[row]) as cli:
            self.assertEqual(common.get_option_chain(SYMBOL, EXPIRY), [row])
        self.assertEqual(cli.call_count, 1)

    def test_mismatched_contract_not_filled(self):
        rows = [{'strike': 100, 'call_symbol': 'C', 'put_symbol': 'P'}]
        result = [{'symbol': 'C', 'direction': 'Put', 'last': 1}, {'symbol': 'P', 'strike_price': 99, 'last': 1}]
        with patch.object(common, 'run_cli', side_effect=[rows, result]):
            self.assertEqual(common.get_option_chain(SYMBOL, EXPIRY), rows)

    def test_oi_and_single_quote_reuse_listed_code(self):
        rows = [{'strike': 100, 'call_symbol': 'ALT_CALL', 'put_symbol': 'ALT_PUT'}]
        metrics = {'ALT_CALL': {'oi': 30}, 'ALT_PUT': {'oi': 15}}
        with patch.object(common, 'run_cli', return_value=rows) as cli, \
             patch.object(common, 'get_option_contract_metrics', return_value=metrics):
            self.assertEqual(common.get_chain_oi(SYMBOL, EXPIRY)['pc_oi_ratio'], .5)
        self.assertEqual(cli.call_count, 1)
        with patch.object(quote, 'get_option_chain', return_value=rows), \
             patch.object(quote, 'run_cli', return_value=[]) as native, \
             patch.object(quote, 'get_option_contract_metrics', return_value=metrics), \
             patch.object(quote, 'get_underlying_price', return_value=100):
            r = quote.get_quote(SYMBOL, EXPIRY, 100, 'CALL', quiet=True)
        native.assert_called_once_with('option', 'quote', 'ALT_CALL')
        self.assertEqual(r['open_interest'], 30)

    def test_strategy_delta_and_liquidity_after_backfill(self):
        rows = [{'strike': k, 'put_symbol': f'ALT{k}'} for k in (90, 95, 100, 105)]
        quotes = [{'symbol': f'ALT{k}', 'implied_volatility': .3, 'volume': 10, 'last': 2} for k in (90, 95)]
        metrics = {r['symbol']: {'oi': 110} for r in quotes}
        with patch.object(common, 'run_cli', side_effect=[rows, quotes]), \
             patch.object(strategy, 'get_option_contract_metrics', return_value=metrics), \
             patch.object(strategy, 'get_underlying_price', return_value=100), \
             patch.object(strategy, 'days_to_years', return_value=.1), patch.object(strategy, 'maybe_record_daily_iv'):
            s = capture(strategy.build_strategy, SYMBOL, EXPIRY, 'BULL_PUT_SPREAD', target_delta=.3,
                        width=5, check_liquidity=True)
        self.assertTrue(s['liquidity']['passed'])
        self.assertEqual([leg['lbr_symbol'] for leg in s['legs_meta']], ['ALT95', 'ALT90'])
