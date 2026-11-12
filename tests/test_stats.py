"""Ask AI's statistical tests (mendel/stats.py) against reference values from SciPy 1.14, so the hand-written
distribution functions and the exact tests stay right; and the checks on the arguments and charts the model sends."""
import json
import math
import unittest
from typing import Any

from mendel import stats


class DistributionTest(unittest.TestCase):
    def test_against_scipy(self) -> None:
        for mine, ref in ((stats.gamma_pq(5, 3)[0], 0.18473675547622787), (stats.gamma_pq(30, 45)[1], 0.0073371992977965626),
                          (stats.betainc(2.5, 3.5, 0.4), 0.4869041915261173), (stats.betainc(50, 0.5, 0.98), 0.15624350786681793),
                          (stats.t_two_tailed(2.3, 7), 0.05499109520437159), (stats.t_ppf(0.975, 4), 2.7764451051977934),
                          (stats.chi2_sf(20, 10), 0.0292526880769611), (stats.chi2_ppf(0.975, 10), 20.48317735080739)):
            self.assertAlmostEqual(mine / ref, 1, places=8)


class TestsTest(unittest.TestCase):
    def p(self, test: str, **args: Any) -> float:
        return stats.run(test, args)['p_value']

    def test_p_values_match_scipy(self) -> None:  # stats rounds p to 3 significant digits
        for mine, ref in ((self.p('binomial', successes=9, trials=12), 0.14599609375),
                          (self.p('binomial', successes=1, trials=40, p0=0.2), 0.0024531698153493577),
                          (self.p('binomial', successes=30, trials=100, p0=0.25, alternative='less'), 0.896212761043913),
                          (self.p('fisher_exact', table=[8, 2, 1, 5]), 0.034965034965034975),
                          (self.p('fisher_exact', table=[8, 2, 1, 5], alternative='greater'), 0.024475524475524483),
                          (self.p('fisher_exact', table=[3, 40, 0, 50]), 0.09510195274571151),
                          (self.p('chi_square', counts=[30, 50, 20], expected_proportions=[1, 2, 1]), 0.36787944117144245),
                          (self.p('chi_square', counts=[18, 22, 30, 10]), 0.015454827216857746),
                          (self.p('t_test', x=[5.1, 4.9, 5.6, 5.8, 6.0], y=[4.1, 4.5, 4.4, 4.0]), 0.0019988261424420273),
                          (self.p('t_test', x=[5.1, 4.9, 5.6, 5.8, 6.0], mean=5), 0.08256829674577398),
                          (self.p('mann_whitney', x=[1.1, 2.2, 3.1, 4.5], y=[5.0, 6.1, 7.2]), 0.05714285714285714),
                          (self.p('mann_whitney', x=[3, 8, 1, 9, 4], y=[6, 2, 7, 10, 5, 11]), 0.42857142857142855),
                          (self.p('correlation', x=[1, 2, 3, 4, 5], y=[2.1, 3.9, 6.2, 7.8, 10.1]), 5.94153911175593e-05),
                          (self.p('correlation', x=[1, 2, 3, 4, 5, 6, 7], y=[3, 1, 4, 1, 5, 9, 2], method='spearman'), 0.4778854797399309),
                          (self.p('z', value=2.1), 0.0357288411256331)):
            self.assertEqual(mine, float(f'{ref:.3g}'))

    def test_poisson_matches_the_exact_test(self) -> None:  # R's poisson.test: two-sided by the probabilities, Garwood interval
        r = stats.run('poisson', {'observed': 15, 'expected': 8.2})
        self.assertEqual(r['p_value'], 0.0327)
        self.assertEqual(r['effect']['ci95'], [1.024, 3.017])

    def test_benjamini_hochberg(self) -> None:
        self.assertEqual([round(x, 6) for x in stats.bh([0.01, 0.04, 0.03, 0.2])], [0.04, 0.053333, 0.053333, 0.2])

    def test_bad_arguments_say_what_to_fix(self) -> None:
        for test, args in (('anova', {}), ('binomial', {'successes': 3}), ('binomial', {'successes': 3, 'trials': 2}),
                           ('binomial', {'successes': 1.5, 'trials': 4}), ('z', {'value': 1, 'trials': 3}),
                           ('z', {'value': 1, 'sd': 0}), ('z', {'value': 1, 'alternative': 'both'}),
                           ('fisher_exact', {'table': [1, 2, 3]}), ('t_test', {'x': [1, 1, 1]}),
                           ('correlation', {'x': [1, 2, 3], 'y': [1, 2]}), ('adjust_p', {'p_values': [0.2, 1.5]})):
            with self.assertRaises(ValueError, msg=test):
                stats.run(test, args)

    def test_every_chart_is_drawable(self) -> None:
        cases = {'binomial': {'successes': 9, 'trials': 12}, 'poisson': {'observed': 480, 'expected': 400.5},
                 'chi_square': {'counts': [3, 9], 'labels': ['AA', 'Aa']}, 'fisher_exact': {'table': [0, 4, 3, 1]},
                 'z': {'value': -3.2, 'alternative': 'less'}, 't_test': {'x': [1, 2, 3], 'y': [2, 4, 9]},
                 'mann_whitney': {'x': [1, 2], 'y': [3, 4, 5]}, 'correlation': {'x': [1, 2, 3], 'y': [1, 3, 2]},
                 'adjust_p': {'p_values': [0.001, 0.2], 'labels': ['a', 'b']}}
        for test, args in cases.items():
            f = stats.run(test, args)['figure']
            json.dumps(f, allow_nan=False)  # no NaN or infinity reaches the page
            self.assertIn(f['kind'], ('bar', 'xy', 'strip', 'forest'), test)
            self.assertTrue(f['series'] and all(s['points'] for s in f['series']), test)
            ys = [p['y'] for s in f['series'] for p in s['points'] if p.get('y') is not None]
            self.assertTrue(ys and all(math.isfinite(y) for y in ys), test)


class AiFigureTest(unittest.TestCase):
    def test_forest_plot(self) -> None:
        f = stats.ai_figure('forest', 'Odds ratios', 'From the studies read', [{'name': 'OR', 'points': [
            {'x': 'Smith 2020', 'y': 1.4, 'lo': 1.1, 'hi': 1.8}]}], reference=1, log_scale=True)
        self.assertEqual((f['kind'], f['log'], f['refs'][0]['value']), ('forest', True, 1))

    def test_rejects_what_cannot_be_drawn(self) -> None:
        for kind, pts, log in (('scatter', [{'x': 'a', 'y': 1}], False), ('bar', [{'x': 'a', 'y': 'big'}], False),
                               ('bar', [{'x': 'a', 'y': float('nan')}], False), ('forest', [{'x': 'a', 'y': 0}], True),
                               ('bar', [], False)):
            with self.assertRaises(ValueError, msg=(kind, pts)):
                stats.ai_figure(kind, 't', 'c', [{'name': 's', 'points': pts}], log_scale=log)
