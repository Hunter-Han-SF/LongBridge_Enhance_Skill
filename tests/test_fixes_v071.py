"""v0.7.1 regression cases. All market and account inputs are offline fixtures."""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
for sub in ('', 'decision', 'quote', 'fundamental', 'market', 'technical', 'calendar'):
    sys.path.insert(0, str(SCRIPTS / sub))

import analyze_buy_sell as dashboard  # noqa: E402
import calc_expected_move as move  # noqa: E402
import calc_gex as gex  # noqa: E402
import calc_max_pain as pain  # noqa: E402
import calc_option_greeks as portfolio  # noqa: E402
import calc_option_pnl as pnl  # noqa: E402
import check_entry_rules as entry  # noqa: E402
import common  # noqa: E402
import get_option_oi as oi  # noqa: E402
import get_option_quote as quote  # noqa: E402
import get_option_strategy as strategy  # noqa: E402
import get_put_call_wall as wall  # noqa: E402
import get_valuation_percentile as valuation  # noqa: E402
import scan_watchlist as scanner  # noqa: E402

from tests import test_entry_rules_v050 as fixtures  # noqa: E402

EXPIRY = '2030-01-18'


class TestValuation(unittest.TestCase):
    def analyze(self, metric, historical=None):
        hist = {'list': [{'value': x} for x in (21, 24, 25, 30)], 'circle': historical}
        data = {'history': {'metrics': {'pe': hist}},
                'overview': {'date': 'Dec 11, 2026', 'metrics': {'pe': {'circle': '439.91', 'metric': metric}}},
                'peers': {'pe': {'list': [{'symbol': 'MSFT.US'}]}}}
        with patch.object(valuation, 'get_valuation', return_value=data), \
             patch.object(valuation, 'get_industry_valuation_dist', return_value={}):
            return valuation.analyze('MSFT.US', quiet=True)

    def test_current_multiple_has_priority_over_share_price_and_history(self):
        r = self.analyze('22.90x', 24.76)
        self.assertEqual(r['main']['current'], 22.9)
        self.assertEqual(r['main']['percentile'], 25)
        self.assertEqual(r['main']['as_of'], 'Dec 11, 2026')
        self.assertEqual(r['metrics'][0]['hist_median'], 24.5)
        self.assertTrue(r['peers']['list'][0]['is_target'])

    def test_unavailable_and_nonpositive_pe_never_get_a_cheap_score(self):
        for value in ('-3x', '0', None, '--'):
            with self.subTest(value=value):
                r = self.analyze(value)
                self.assertIsNone(r['main']['percentile'])
                self.assertNotIn('便宜', r['main']['verdict'])
                with patch.object(dashboard, 'val_analyze', return_value=r):
                    self.assertIsNone(dashboard._dim_valuation('X.US', [], [])[0])
        self.assertEqual(self.analyze(None, '20')['main']['current'], 20)


class TestOptionInputs(unittest.TestCase):
    def test_cache_distinguishes_fields_ttl_and_explicit_bypass(self):
        key = 'X300118C100000.US'
        def cli(cmd, **kwargs):
            row = {'symbol': key, 'oi': '10'}
            if 'vega' in cmd[-3]:
                row['vega'] = '0.072'
            return subprocess.CompletedProcess(cmd, 0, json.dumps([row]), '')
        common.clear_cli_cache()
        self.addCleanup(common.clear_cli_cache)
        with patch.object(common, 'find_longbridge_cli', return_value='longbridge'), \
             patch.object(common, '_throttle'), patch('subprocess.run', side_effect=cli) as run, \
             patch.dict(os.environ, {'LBR_CACHE_TTL': '15'}), patch('time.monotonic', return_value=100) as clock:
            fetch = common.get_option_contract_metrics
            fetch([key], fields='oi')
            full = fetch([key])
            self.assertEqual(full[key]['vega'], .072)
            full[key]['vega'] = 0
            self.assertEqual(fetch([key])[key]['vega'], .072)
            self.assertEqual(run.call_count, 2)
            clock.return_value = 116
            fetch([key])
            fetch([key], use_cache=False)
            common.clear_cli_cache()
            fetch([key])
            with patch.dict(os.environ, {'LBR_CACHE_TTL': '0'}):
                fetch([key])
            self.assertEqual(run.call_count, 6)

    def test_partial_cli_quote_fields_do_not_trigger_rate_limit_or_cache(self):
        rows = [{'symbol': 'X.US', 'change_rate': '0.01', 'last': '429'}]
        partial = subprocess.CompletedProcess([], 1, json.dumps(rows), 'unknown symbol BAD.US')
        with patch.object(common, 'find_longbridge_cli', return_value='longbridge'), \
             patch.object(common, '_throttle'), patch('time.sleep') as sleep, \
             patch('subprocess.run', return_value=partial) as run:
            args = ('quote', 'X.US', 'BAD.US')
            self.assertEqual(common.run_cli(*args, allow_partial=True), rows)
            with self.assertRaises(common.LongbridgeCliError):
                common.run_cli(*args)
            self.assertEqual(run.call_count, 2)
            sleep.assert_not_called()

    def test_cli_retries_actual_rate_limit_errors(self):
        for error in ('HTTP 429', 'rate limit exceeded', 'Too Many Requests'):
            attempts = [subprocess.CompletedProcess([], 1, '', error), subprocess.CompletedProcess([], 0, '[]', '')]
            with self.subTest(error=error), patch.object(common, 'find_longbridge_cli', return_value='longbridge'), \
                 patch.object(common, '_throttle'), patch('time.sleep') as sleep, \
                 patch('subprocess.run', side_effect=attempts):
                self.assertEqual(common.run_cli('quote', 'X.US', use_cache=False), [])
                sleep.assert_called_once()

    def test_unavailable_contract_preserves_stock_detail_and_invalidates_totals(self):
        legs = [{'underlying': 'X.US', 'expiry': EXPIRY, 'type': 'STOCK'},
                {'underlying': 'X.US', 'expiry': EXPIRY, 'strike': 105, 'type': 'CALL', 'action': 'SELL'}]
        with patch.object(portfolio, 'get_quote', return_value={'greeks': None}):
            result = portfolio.calc_portfolio_greeks(legs)
        self.assertEqual(result['detail'][0]['delta'], 100)
        self.assertTrue(all(v is None for v in result['portfolio_greeks'].values()))
        self.assertEqual(set(result['missing_greeks']), {'delta', 'gamma', 'theta', 'vega', 'rho'})
        self.assertNotIn('中性', result['interpretation'])

    def test_partial_greeks_are_backfilled_or_explicitly_missing(self):
        native = {'delta': .5, 'gamma': 0., 'theta': -.01, 'iv': .25}
        with patch.object(quote, 'run_cli', return_value=[]), patch.object(quote, 'get_option_chain', return_value=[]), \
             patch.object(quote, 'get_underlying_price', return_value=100), patch.object(quote, 'days_to_years', return_value=.2), \
             patch.object(quote, 'get_option_contract_metrics', side_effect=lambda syms: {syms[0]: native}):
            q = quote.get_quote('X.US', EXPIRY, 100, 'CALL', quiet=True)
            self.assertGreater(q['greeks']['vega'], 0)
            self.assertEqual(q['greeks']['gamma'], 0)
            self.assertIn('vega', q['backfilled_greeks'])
            native.pop('iv')
            q = quote.get_quote('X.US', EXPIRY, 100, 'CALL', quiet=True)
            self.assertIsNone(q['greeks']['vega'])
            leg = {'underlying': 'X.US', 'expiry': EXPIRY, 'strike': 100, 'type': 'CALL'}
            p = portfolio.calc_portfolio_greeks([leg])
            self.assertIsNone(p['portfolio_greeks']['vega'])
            self.assertEqual(p['portfolio_greeks']['delta'], 50)
            self.assertNotIn('看空波动', p['interpretation'])

    def test_full_chain_includes_far_strikes_and_exceeds_sixty(self):
        chain = [{'strike': k} for k in range(60, 141)]
        def metrics(keys, **kwargs):
            return {k: {'oi': 1000 if k == 'X300118P140000.US' else 1} for k in keys}
        with patch.object(common, 'get_option_chain', return_value=chain), \
             patch.object(common, 'get_option_contract_metrics', side_effect=metrics), \
             patch.object(common, 'get_underlying_price', return_value=100), \
             patch.object(pain, 'get_underlying_price', return_value=100), contextlib.redirect_stdout(io.StringIO()):
            r = pain.analyze('X.US', EXPIRY)
            self.assertEqual(r['max_pain'], 140)
            self.assertEqual(r['strikes_used'], 81)
            self.assertEqual(r['weight_mode'], 'oi')
            self.assertEqual(r['oi_contracts_valid'], 162)

    def test_local_oi_range_excludes_strikes_even_without_hitting_count_limit(self):
        chain = [{'strike': k} for k in (50, 95, 100, 105, 150)]
        with patch.object(common, 'get_underlying_price', return_value=100), \
             patch.object(common, 'get_option_chain', return_value=chain), \
             patch.object(common, 'get_option_contract_metrics', side_effect=lambda syms, **kw: {
                 k: {'oi': 0 if 'P' in k else 10} for k in syms}):
            r = common.get_chain_oi('X.US', EXPIRY, near_atm_pct=.1, max_strikes=60)
        self.assertTrue(r['truncated'])
        self.assertEqual(r['strike_range'], [95, 105])
        self.assertEqual(r['oi_coverage_pct'], 60)
        self.assertEqual(r['oi_contracts_missing'], 0)
        self.assertEqual(r['pc_oi_ratio'], 0)

    def test_one_sided_volume_does_not_produce_a_dashboard_score(self):
        with patch.object(common, 'run_cli', return_value={'c': 200}), \
             patch.object(dashboard, 'get_option_expirations', return_value=[]), \
             patch.object(dashboard, 'maybe_record_daily_iv'):
            bulls, bears = [], []
            score, _ = dashboard._dim_options('X.US', bulls, bears)
        self.assertIsNone(score)
        self.assertEqual((bulls, bears), ([], []))

    def test_native_quote_fills_strike_only_chain(self):
        key = 'X300118C100000.US'
        row = {'symbol': key, 'last': '4.55', 'implied_volatility': '.3'}
        with patch.object(quote, 'run_cli', return_value=[row]) as cli, \
             patch.object(quote, 'get_option_chain', return_value=[{'strike': 100}]), \
             patch.object(quote, 'days_to_years', return_value=.2), \
             patch.object(quote, 'get_underlying_price', return_value=100), \
             patch.object(quote, 'get_option_contract_metrics', return_value={}):
            q = quote.get_quote('X.US', EXPIRY, 100, 'CALL', quiet=True)
        cli.assert_called_once_with('option', 'quote', key)
        self.assertEqual(q['last'], 4.55)
        self.assertEqual(q['implied_volatility'], .3)
        self.assertEqual(q['greeks_source'], 'black_scholes')

    def test_missing_put_is_not_zero(self):
        with patch.object(common, 'get_option_chain', return_value=[{'strike': 100}]), \
             patch.object(common, 'get_option_contract_metrics', return_value={'X300118C100000.US': {'oi': 10}}), \
             patch.object(common, 'get_underlying_price', return_value=100):
            r = common.get_chain_oi('X.US', EXPIRY)
            self.assertFalse(r['oi_mode'])
            self.assertIsNone(r['pc_oi_ratio'])
            self.assertIsNone(r['strikes'][100]['put_oi'])
        with patch.object(oi, 'get_underlying_price', return_value=100), \
             patch.object(oi, 'get_chain_oi', return_value=r), contextlib.redirect_stdout(io.StringIO()):
            partial = oi.analyze('X.US', EXPIRY)
            self.assertIsNone(partial['put_oi_wall'])
            self.assertIsNone(partial['total_put_oi'])
            self.assertEqual(partial['call_oi_wall']['oi'], 10)
            self.assertEqual(partial['oi_coverage_pct'], 50)
        with patch.object(common, 'run_cli', return_value={'c': 200, 'p': '--'}):
            self.assertIsNone(common.get_option_volume_realtime('X.US')['pc_ratio'])
        with patch.object(common, 'run_cli', return_value={'c': 200, 'p': 0}):
            self.assertEqual(common.get_option_volume_realtime('X.US')['pc_ratio'], 0)

    def test_partial_oi_needs_complete_volume_for_fallback(self):
        chain = [{'strike': 95, 'call_vol': 0, 'put_vol': 0},
                 {'strike': 100, 'call_vol': 10, 'call_iv': .25}]
        for mod, analyze in ((pain, pain.analyze), (wall, wall.analyze_walls), (gex, gex.calc_gex)):
            with self.subTest(module=mod.__name__), patch.object(mod, 'get_option_chain', return_value=chain), \
                 patch.object(mod, 'get_underlying_price', return_value=100), \
                 patch.object(mod, 'get_chain_oi', return_value={'oi_mode': False, 'oi_contracts_missing': 1}), \
                 patch.object(gex, 'days_to_years', return_value=.2), contextlib.redirect_stdout(io.StringIO()):
                for invalid in (None, '--', -1, .5):
                    chain[1]['put_vol'] = invalid
                    with self.assertRaisesRegex(ValueError, '成交量不完整'):
                        analyze('X.US', EXPIRY)
                chain[1]['put_vol'] = 0
                result = analyze('X.US', EXPIRY)
                self.assertEqual(result['weight_mode'], 'volume')
                self.assertEqual(result['oi_contracts_missing'], 1)
                if mod is pain:
                    self.assertEqual(result['strikes_used'], 2)
                elif mod is gex:
                    self.assertGreater(result['total_gex'], 0)
                    self.assertIsNone(result['per_strike'][0]['call_oi'])
                    self.assertEqual(result['per_strike'][0]['call_vol'], 10)
                else:
                    self.assertIsNone(result['primary_put_wall'])

    def test_profile_requires_same_side_iv_for_every_active_leg(self):
        strikes = {95: {'call_oi': 10, 'put_oi': 0, 'call_iv': .2, 'put_iv': None},
                   105: {'call_oi': 0, 'put_oi': 10, 'put_iv': .2, 'call_iv': None}}
        self.assertIsNotNone(gex._find_flip_profile(strikes, 100, .2, .045))
        strikes[95]['put_oi'] = 1
        self.assertIsNone(gex._find_flip_profile(strikes, 100, .2, .045))

    def test_expected_move_requires_both_prices_and_uses_fixed_premium(self):
        chain = [{'strike': 100, 'call_last': 0, 'put_last': 4}]
        self.assertIsNone(move._straddle_cost(chain, 100))
        chain[0]['call_last'] = 2
        with patch.object(move, 'get_option_chain', return_value=chain), \
             patch.object(move, 'days_to_years', return_value=.1):
            r = move._one_expiry('X.US', 120, EXPIRY, 100)
            if r is None:
                self.fail('两腿成交价有效时应返回跨式区间')
            self.assertEqual([r['range_low'], r['range_high']], [114, 126])
            self.assertEqual(r['expected_move_pct'], 5)
            self.assertEqual(r['chain_reference_move_pct'], 6)

    def test_stock_cost_basis_and_current_price_fallback(self):
        base = {'underlying': 'X.US', 'expiry': EXPIRY}
        stock: dict = dict(base, type='STOCK', strike=100, price=80)
        short = dict(base, type='CALL', strike=105, action='SELL', price=2)
        def run():
            return pnl.analyze_pnl([stock, short], quiet=True, underlying_price=100, chain=[])
        r = run()
        self.assertEqual(r['total_cost'], 7800)
        self.assertEqual(r['break_even_points'], [78])
        self.assertEqual(r['max_profit'], '2700.0 (有限)')
        self.assertEqual(r['legs_detail'][0]['price_source'], 'manual')
        self.assertEqual(r['estimated_legs'], 0)
        for invalid in (-1, float('nan'), 'bad'):
            stock['price'] = invalid
            with self.assertRaises(ValueError):
                run()
        stock.pop('price')
        self.assertEqual(run()['break_even_points'], [98])

    def test_manual_price_requires_valid_legs_and_skips_chain(self):
        leg = {'underlying': 'X.US', 'expiry': EXPIRY, 'type': 'CALL', 'strike': 100, 'price': 4}
        with patch.object(pnl, 'get_option_chain') as get_chain:
            result = pnl.analyze_pnl([leg], quiet=True, underlying_price=100)
            self.assertEqual(result['manual_legs'], 1)
            for key, value in (('quantity', True), ('quantity', -1), ('action', 'SEL'), ('strike', None)):
                with self.subTest(field=key), self.assertRaises(ValueError):
                    pnl.analyze_pnl([{**leg, key: value}], quiet=True, underlying_price=100)
            get_chain.assert_not_called()

    def test_liquidity_requires_volume_as_well_as_oi(self):
        def metrics(symbols, **kwargs):
            return {s: {'oi': 200} for s in symbols}
        for vol, field in ((0, 'zero_volume_legs'), (None, 'missing_volume_legs')):
            chain = [{'strike': k, 'put_vol': vol} for k in (90, 95, 100, 105)]
            with self.subTest(vol=vol), patch.object(strategy, 'get_option_chain', return_value=chain), \
                 patch.object(strategy, 'get_underlying_price', return_value=100), \
                 patch.object(strategy, 'get_option_contract_metrics', side_effect=metrics), \
                 patch.object(strategy, 'maybe_record_daily_iv'), contextlib.redirect_stdout(io.StringIO()):
                r = strategy.build_strategy('X.US', EXPIRY, 'BULL_PUT_SPREAD', width=5, check_liquidity=True)
                self.assertTrue(r['liquidity']['oi_passed'])
                self.assertFalse(r['liquidity']['passed'])
                self.assertEqual(len(r['liquidity'][field]), 2)

    def test_no_silent_width_change_in_sparse_chain(self):
        chain = [{'strike': k} for k in (80, 95, 100, 105, 120)]
        with patch.object(strategy, 'get_option_chain', return_value=chain), \
             patch.object(strategy, 'get_underlying_price', return_value=100), \
             patch.object(strategy, 'maybe_record_daily_iv'), contextlib.redirect_stdout(io.StringIO()):
            for name in ('BULL_PUT_SPREAD', 'BEAR_CALL_SPREAD', 'IRON_CONDOR', 'BUTTERFLY',
                         'BULL_CALL_SPREAD', 'BEAR_PUT_SPREAD'):
                width = 5 if name in ('BULL_PUT_SPREAD', 'BEAR_CALL_SPREAD', 'IRON_CONDOR') else 3
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'width'):
                    strategy.build_strategy('X.US', EXPIRY, name, width=width)
            r = strategy.build_strategy('X.US', EXPIRY, 'IRON_CONDOR', width=15)
            self.assertEqual(r['actual_widths'], {'put': 15, 'call': 15})


class TestSizingAndScanner(unittest.TestCase):
    def test_zero_limits_rejected_before_fetch(self):
        for key in ('risk_pct', 'max_pos_pct'):
            with self.subTest(key=key), patch.object(entry, 'get_kline_adjusted', return_value=[]), \
                 patch.object(scanner, 'get_batch_quotes', side_effect=AssertionError('unexpected quote')):
                args = SimpleNamespace(lookback=60, max_stop_pct=8, earnings_days=5, capital=50000, **{key: 0})
                with self.assertRaisesRegex(ValueError, key.replace('_', '-')):
                    entry.analyze('X.US', args)
                with self.assertRaisesRegex(ValueError, key.replace('_', '-')):
                    scanner.scan_watchlist(['X.US'], capital=50000, risk_pct=getattr(args, 'risk_pct', 1),
                                           max_pos_pct=getattr(args, 'max_pos_pct', 20))

    def test_reject_mismatched_account_currency(self):
        for data in ([{'currency': 'HKD', 'net_assets': 78000}], {'currency': 'HKD', 'net_assets': 78000},
                     {'net_assets': 78000}, [{'net_assets': 78000}]):
            with patch.object(common, 'run_cli', return_value=data):
                self.assertEqual(common.get_account_assets('USD'), {})

    def scan(self, symbols, *, dirty_tail=False, **kwargs):
        bars = fixtures.TestBuySetups()._b1_bars()
        if dirty_tail:
            bars.append({'close': 80, 'high': None})
        quotes = {s: {'symbol': s, 'regular_price': 105., 'extended': []} for s in symbols}
        output = io.StringIO()
        with patch.object(scanner, 'get_batch_quotes', return_value=quotes), \
             patch.object(scanner, '_closed_dates', return_value=set()), \
             patch.object(scanner, '_auto_d6', return_value=None) as d6, \
             patch.object(scanner, '_auto_d11', return_value=None), \
             patch.object(scanner, 'get_kline_adjusted', return_value=bars), \
             patch.object(scanner, 'get_finance_calendar', return_value=[]), \
             patch.object(scanner, 'tech_score', return_value={}), \
             patch.object(entry, 'run_cli', return_value=[{'currency': 'HKD', 'lot_size': '100'}]), \
             contextlib.redirect_stdout(output):
            scanner.scan_watchlist(symbols, market='ALL', include_regime=False, output_json=True, **kwargs)
        result = json.loads(output.getvalue())
        if dirty_tail:
            d6.assert_not_called()
        else:
            for call in d6.call_args_list:
                self.assertEqual(call.kwargs['intraday_bar'], False)
        self.assertEqual(result['error_count'], 0, result)
        return {r['symbol']: r for r in result['items']}

    def test_static_must_confirm_lot_and_currency(self):
        for static in ([], [{'currency': 'USD', 'lot_size': 100}], [{'currency': 'HKD', 'lot_size': 0}],
                       [{'currency': 'HKD', 'lot_size': 1.5}], [{'lot_size': 100}]):
            with self.subTest(static=static), patch.object(entry, 'run_cli', return_value=static):
                sizing = entry._resolve_sizing_for_symbol('700.HK', 'HK', 100, 95, None, 50000, False, 1, 20)
                if sizing is None:
                    self.fail('定仓应当明确给出暂停原因')
                self.assertEqual(sizing['status'], 'unavailable')
                self.assertEqual(sizing['recommended_shares'], 0)

    def test_only_missing_account_currency_is_suspended(self):
        assets = {'currency': 'USD', 'net_assets': 50000}
        with patch.object(scanner, 'get_account_assets', return_value=assets):
            items = self.scan(['700.HK', 'X.US'], use_account=True)
        self.assertEqual(items['700.HK']['position_sizing']['status'], 'unavailable')
        self.assertEqual(items['X.US']['position_sizing']['status'], 'ok')

    def test_bad_tail_suspends_sizing_and_setup(self):
        item = self.scan(['X.US'], dirty_tail=True, capital=50000)['X.US']
        self.assertIn('latest_bar', item['data_quality'])
        self.assertFalse(item['matched'])
        self.assertEqual(item['position_sizing']['status'], 'unavailable')

    def test_single_bad_tail_cannot_reuse_previous_setup_or_request_assets(self):
        bars = fixtures.TestBuySetups()._b1_bars() + [{'close': 80, 'high': None}]
        args = SimpleNamespace(lookback=60, max_stop_pct=8, earnings_days=10, use_account=True,
                               no_heat=True, sector_top_decline='no', sector_breakout='no',
                               recent_stopout='no', familiar='yes', prepost_move='no', now=None,
                               output_json=True)
        with patch.object(entry, 'get_kline_adjusted', return_value=bars), \
             patch.object(entry, 'get_underlying_price', return_value=105), \
             patch.object(entry, '_closed_dates', return_value=set()), \
             patch.object(entry, 'get_account_assets') as assets, contextlib.redirect_stdout(io.StringIO()):
            result = entry.analyze('X.US', args)
        assets.assert_not_called()
        self.assertFalse(result['latest_bar_valid'])
        self.assertFalse(result['matched'])
        self.assertEqual(result['position_sizing']['status'], 'unavailable')
        self.assertNotIn('结构符合', result['verdict'])

    def test_cn_filter_includes_both_exchanges(self):
        items = scanner._resolve_universe(['600519.SH', '000001.SZ', 'X.US'], market='CN')
        self.assertEqual([i['symbol'] for i in items], ['600519.SH', '000001.SZ'])

    def test_mixed_manual_without_currency_keeps_analysis(self):
        for symbols in (['X.US', '700.HK'], ['700.HK', 'X.US']):
            result = self.scan(symbols, capital=50000)
            for item in result.values():
                self.assertEqual(item['position_sizing']['status'], 'unavailable')
                self.assertFalse(item['recommended_shares'])

    def test_lot_rounding_and_per_currency_account(self):
        hk = self.scan(['700.HK'], capital=50000)['700.HK']
        self.assertEqual(hk['position_sizing']['lot_size'], 100)
        self.assertEqual(hk['recommended_shares'], 0)
        def assets(ccy):
            return {'currency': ccy, 'net_assets': {'USD': 50000, 'HKD': 390000}[ccy]}
        with patch.object(scanner, 'get_account_assets', side_effect=assets) as query:
            items = self.scan(['X.US', 'Y.US', '700.HK'], use_account=True)
            self.assertEqual(query.call_count, 2)
            self.assertEqual(items['X.US']['position_sizing']['capital'], 50000)
            self.assertEqual(items['700.HK']['position_sizing']['capital'], 390000)
            self.assertGreater(items['700.HK']['recommended_shares'], 0)
            self.assertEqual(items['700.HK']['recommended_shares'] % 100, 0)

    def test_parallel_scan_never_redirects_global_stdout(self):
        barrier = threading.Barrier(2)
        def dashboard_result(symbol, **kwargs):
            barrier.wait(timeout=5)
            return {'composite_score': 65 if kwargs.get('quiet') else -1}
        with patch.object(scanner, 'dashboard_analyze', side_effect=dashboard_result):
            results = self.scan(['X.US', 'Y.US'], mode='full', workers=2)
        self.assertEqual([r['composite_score'] for r in results.values()], [65, 65])


if __name__ == '__main__':
    unittest.main()
