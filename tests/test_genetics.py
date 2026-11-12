"""Genetics rules that need no genome: parental origin of a child's variant, exact transmission from a parent's
haplotypes, sex-linked inheritance, and the bundled curated tables."""
import json
import random
import unittest

from mendel import core, couple, health

assert 'mendel-test-data' in str(core.DATA), 'run the tests from the repository root: python3 -m unittest'

A, R, F, N = {'state': 'alt'}, {'state': 'ref', 'filter': 'PASS'}, {'state': 'ref', 'filter': 'FAIL'}, {'state': 'nocall'}


def origin(zygosity: str, father: dict[str, str], mother: dict[str, str], chrom: str = '1') -> str:
    return health.origin({'zygosity': zygosity, 'chrom': chrom}, father, mother)


class OriginTest(unittest.TestCase):
    def test_heterozygous_child(self) -> None:
        self.assertEqual(origin('het', A, R), 'paternal')
        self.assertEqual(origin('het', R, A), 'maternal')
        self.assertEqual(origin('het', A, A), 'either parent')
        self.assertEqual(origin('het', A, N), 'seen in a parent')
        self.assertEqual(origin('het', R, R), 'not explained by parents')
        self.assertEqual(origin('het', R, N), 'parents not assessed')

    def test_a_failed_reference_call_proves_nothing(self) -> None:
        self.assertEqual(origin('het', A, F), 'seen in a parent')
        self.assertEqual(origin('het', F, F), 'parents not assessed')

    def test_homozygous_and_hemizygous_child(self) -> None:
        self.assertEqual(origin('hom', A, A), 'both parents')
        self.assertEqual(origin('hom', A, R), 'not explained by parents')
        self.assertEqual(origin('hemi', R, A, 'X'), 'maternal')  # a son's X comes from his mother
        self.assertEqual(origin('hemi', A, R, 'X'), 'not explained by parents')
        self.assertEqual(origin('hemi', A, R, 'Y'), 'paternal')
        self.assertEqual(origin('hemi', R, A, 'MT'), 'maternal')


class TransmissionTest(unittest.TestCase):
    def test_one_site(self) -> None:
        self.assertEqual(sorted(couple._gametes([(0, 1)]) or []), [((0,), 0.5), ((1,), 0.5)])
        self.assertEqual(couple._gametes([(1, 1)]), [((1,), 1.0)])
        self.assertIsNone(couple._gametes([(0, 1), None]))  # an uncalled site: no prediction

    def test_known_phase_keeps_haplotypes_whole(self) -> None:
        self.assertEqual(sorted(couple._gametes([(0, 1), (0, 1)]) or []), [((0, 0), 0.5), ((1, 1), 0.5)])
        self.assertEqual(sorted(couple._gametes([(0, 1), (1, 0)]) or []), [((0, 1), 0.5), ((1, 0), 0.5)])

    def test_unknown_phase_weighs_every_pairing(self) -> None:
        g = dict(couple._gametes(['het', 'het']) or [])
        self.assertEqual(g, {(0, 0): 0.25, (0, 1): 0.25, (1, 0): 0.25, (1, 1): 0.25})
        self.assertAlmostEqual(sum(p for _, p in couple._gametes(['het', (0, 1), 'het', (1, 1)]) or []), 1.0)

    def test_two_carriers_have_a_one_in_four_chance_of_an_affected_child(self) -> None:
        site = [('7', 117559590)]
        odds = {}
        for gf, pf in couple._gametes(['het']) or []:
            for gm, pm in couple._gametes(['het']) or []:
                d = couple._child_dosages(site, gf, gm, 'female')[site[0]]
                odds[d] = odds.get(d, 0) + pf * pm
        self.assertEqual(odds, {0: 0.25, 1: 0.5, 2: 0.25})

    def test_sons_get_no_paternal_x_outside_the_pseudo_autosomal_regions(self) -> None:
        x, par = ('X', 50_000_000), ('X', 1_000_000)
        self.assertEqual(couple._child_dosages([x, par], (1, 1), (0, 0), 'male'), {x: 0, par: 1})
        self.assertEqual(couple._child_dosages([x, par], (1, 1), (0, 0), 'female'), {x: 1, par: 1})
        self.assertEqual(couple._ploidy('male')('X', 50_000_000), 1)
        self.assertEqual(couple._ploidy('male')('X', 1_000_000), 2)
        self.assertEqual(couple._ploidy('female')('X', 50_000_000), 2)

    def test_crossover_counts_are_poisson(self) -> None:
        rng = random.Random(1)
        n = [couple._poisson(rng, 0.5) for _ in range(20000)]
        self.assertAlmostEqual(sum(n) / len(n), 0.5, delta=0.02)


class CuratedTablesTest(unittest.TestCase):
    def test_tables_load(self) -> None:
        for f in sorted((core.ROOT / 'mendel' / 'data').glob('*.json')):
            with self.subTest(f.name):
                self.assertTrue(json.loads(f.read_text()))

    def test_panels(self) -> None:
        sf = json.loads((core.ROOT / 'mendel' / 'data' / 'acmg_sf.json').read_text())
        self.assertEqual(len(sf['genes']), 84)  # ACMG SF v3.3
        genes = json.loads((core.ROOT / 'mendel' / 'data' / 'carrier_genes.json').read_text())['genes']
        tier3 = [g['inheritance'] for g in genes if g['panel'].startswith('ACMG 2021 Tier 3')]
        self.assertEqual((tier3.count('AR'), tier3.count('XL')), (97, 16))
        self.assertEqual(len({g['symbol'] for g in genes}), len(genes))


if __name__ == '__main__':
    unittest.main()
