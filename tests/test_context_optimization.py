"""Context policy: temporal isolation, equal cells and conservative fallback."""
import unittest
from copy import deepcopy
from datetime import date, timedelta
from unittest.mock import patch
from prove import benchmark as b
from settings.time import MarketCalendar, parse_as_of


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.calendar = MarketCalendar(date(2020, 1, 1), date(2026, 12, 31))
        start = date(2020, 1, 1)
        self.rows = [{'date': str(start+timedelta(days=i)), 'value': 100+i%17,
                      'available_at': str(start+timedelta(days=i+1))+'T00:00:00+09:00',
                      'close_confirmed': True} for i in range(2500)]

    def test_frozen_dates_avoid_old_selection_and_holdout(self):
        protocol = b.context_protocol()
        for dates in protocol['phases'].values():
            for text in dates:
                origin = date.fromisoformat(text)
                self.assertEqual(origin.weekday(), 5)
                self.assertLess(str(origin+timedelta(days=7)), b.CONTEXT_PROTECTED[0])
        self.assertNotEqual(b.context_windows('lightgbm', 'P1'), b.context_windows('lightgbm', 'P2'))

    def test_fixed_window_filters_future_and_preserves_weights_contract(self):
        calls = []
        def predict(model, values, horizon, product, options):
            calls.append((values, options.get('chronos_checkpoint')))
            return [values[-1]]*horizon
        with patch('prove.benchmark.bounded_predict', side_effect=predict):
            a = b.predict_candidate('chronos2', self.rows, 'P2', '2026-03-07T23:59:00+09:00',
                date(2026,3,8), date(2026,3,14), self.calendar, context_window=128, chronos_checkpoint='unchanged')
            mutated = deepcopy(self.rows)
            for r in mutated:
                if r['available_at'] > '2026-03-07T23:59:00+09:00': r['value'] = 999999
            c = b.predict_candidate('chronos2', mutated, 'P2', '2026-03-07T23:59:00+09:00',
                date(2026,3,8), date(2026,3,14), self.calendar, context_window=128, chronos_checkpoint='unchanged')
        self.assertEqual(a['forecast'], c['forecast'])
        self.assertEqual(a['input_hash'], c['input_hash'])
        self.assertEqual(len(calls[0][0]), 128)
        self.assertEqual(calls[0][1], 'unchanged')

    def test_selector_never_scores_unpublished_or_protected_labels(self):
        with patch('prove.benchmark._context_fold', side_effect=AssertionError('no inference for protected targets')):
            selection = b.select_context_window('lightgbm', self.rows, 'P2',
                '2026-10-31T23:59:00+09:00', self.calendar)
        self.assertEqual(selection['selected_window'], 1024)
        self.assertTrue(selection['failures'])
        cutoff = parse_as_of('2026-03-07T23:59:00+09:00')
        origin = date(2026,2,21)
        published = deepcopy(self.rows)
        for row in published:
            if row['date'] == '2026-02-24': row['available_at'] = '2026-03-08T00:00:00+09:00'
        self.assertIsNone(b._context_cells(published, 'P2', origin, self.calendar, cutoff))

    def test_inner_dates_identical_for_candidates_and_no_future_influence(self):
        seen = []
        def forecast(model, observations, product, origin, calendar, window, cache, options):
            seen.append((window, str(origin)))
            return {'selectable':True, 'anchor':100, 'forecast':
                    {str(origin+timedelta(days=i)):100 for i in range(1,8)}}
        with patch('prove.benchmark._context_fold', side_effect=forecast):
            first = b.select_context_window('wma3.recursive', self.rows, 'P2',
                                           '2026-03-07T23:59:00+09:00', self.calendar)
            mutated = deepcopy(self.rows)
            for r in mutated:
                if r['available_at'] > '2026-03-07T23:59:00+09:00': r['value'] = 88888
            second = b.select_context_window('wma3.recursive', mutated, 'P2',
                                            '2026-03-07T23:59:00+09:00', self.calendar)
        self.assertEqual(first['candidate_scores'], second['candidate_scores'])
        self.assertEqual(first['selected_window'], 1024)  # ties keep default
        dates = {w: [o for window,o in seen[:16] if window==w] for w in (3,20,60,1024)}
        self.assertTrue(all(v == dates[1024] for v in dates.values()))
        self.assertEqual(max(dates[1024]), '2026-02-21')

    def test_auto_context_applies_only_past_robust_winner(self):
        rows = [dict(r, value=100) for r in self.rows]
        def predict(model, values, horizon, product, options):
            return [100 if len(values) == 20 else 110]*horizon
        with patch('prove.benchmark.bounded_predict', side_effect=predict):
            result = b.predict_candidate('wma3.recursive', rows, 'P2',
                '2026-03-07T23:59:00+09:00', date(2026,3,8), date(2026,3,14),
                self.calendar, auto_context=True)
        self.assertEqual(result['context_window'], 20)
        self.assertEqual(result['training_count'], 20)
        self.assertEqual(result['context_selection']['winning_folds'], 4)
        self.assertEqual(len(result['forecast']), 7)

    def test_any_failed_candidate_keeps_default_without_changing_dates(self):
        def forecast(model, observations, product, origin, calendar, window, cache, options):
            if window == 3: return {'selectable':False, 'reason':'unavailable'}
            return {'selectable':True, 'anchor':100, 'forecast':
                    {str(origin+timedelta(days=i)):100 for i in range(1,8)}}
        with patch('prove.benchmark._context_fold', side_effect=forecast):
            choice = b.select_context_window('naive', self.rows, 'P2',
                '2026-03-07T23:59:00+09:00', self.calendar)
        self.assertEqual(choice['selected_window'], 1024)
        self.assertIsNone(choice['candidate_scores']['3'])
        self.assertEqual(len(choice['inner_origins']), 4)

    def test_secondary_metrics_block_mae_gain(self):
        base = dict(n=28, MAE=10, RMSE=11, WAPE=10, Bias=1, direction_accuracy=70)
        good = dict(base, MAE=8, WAPE=8)
        self.assertTrue(b._context_guard(good, base))
        self.assertFalse(b._context_guard(dict(good, Bias=2), base))
        self.assertFalse(b._context_guard(dict(good, direction_accuracy=60), base))
        self.assertFalse(b._context_guard(dict(good, WAPE=11), base))

    def test_short_training_or_failed_candidate_never_selectively_ranked(self):
        result = b.predict_candidate('naive', self.rows[-5:], 'P2',
            '2026-11-05T12:00:00+09:00',date(2026,11,6),date(2026,11,7), self.calendar,
            context_window=1024, require_full_context=True)
        self.assertFalse(result['selectable'])
        self.assertIsNone(b._context_score([{'selectable':False}], [[('2026-03-01',100)]]))


if __name__ == '__main__': unittest.main()
