"""The chromosome view's logic that needs no genome and no reference data: the bundled bands, finding a chromosome,
band or region, reading codons on either strand, joining the stretches a gVCF read, tracing a variant to a parent, and
keeping a person's result marks behind the sections the viewer unlocked."""
import json
import shutil
import unittest

from mendel import chromosomes as ch
from mendel import core

assert 'mendel-test-data' in str(core.DATA), 'run the tests from the repository root: python3 -m unittest'


class IdeogramTest(unittest.TestCase):
    def test_bands_tile_every_chromosome(self) -> None:
        bands = ch.ideogram()
        self.assertEqual(list(bands), core.AUTOSOMES + ['X', 'Y'])
        for c, b in bands.items():
            self.assertEqual(b[0][0], 1, c)
            self.assertTrue(all(x[1] + 1 == y[0] for x, y in zip(b, b[1:])), c)
            self.assertEqual([x[3] for x in b].count('acen'), 2, c)  # the two bands that meet at the centromere
            self.assertTrue(b[0][2].startswith('p') and b[-1][2].startswith('q'), c)
        self.assertEqual((ch.lengths()['1'], ch.lengths()['Y'], ch.lengths()['MT']), (248956422, 57227415, 16569))

    def test_band_at_a_position(self) -> None:
        self.assertEqual([ch.band('7', p) for p in (1, 117559590, 159345973)], ['p22.3', 'q31.2', 'q36.3'])
        self.assertIsNone(ch.band('MT', 100))

    def test_chromosomes_carry_their_centromere(self) -> None:
        cs = {c['name']: c for c in ch.chromosomes()}
        self.assertEqual(list(cs), core.CHROMS)
        self.assertEqual(cs['1']['centromere'], [121700001, 125100000])
        self.assertEqual((cs['MT']['bands'], cs['MT']['centromere'], cs['MT']['length']), ([], None, 16569))


class LocateTest(unittest.TestCase):
    def where(self, q: str) -> tuple[str, str, int, int]:
        r = ch.locate(q)
        return r['kind'], r['chrom'], r['start'], r['end']

    def test_chromosomes_bands_and_regions(self) -> None:
        self.assertEqual(self.where('chr7'), ('chromosome', '7', 1, 159345973))
        self.assertEqual(self.where('Chromosome x'), ('chromosome', 'X', 1, 156040895))
        self.assertEqual(self.where('chrM'), ('chromosome', 'MT', 1, 16569))
        self.assertEqual(self.where('7q31.2'), ('band', '7', 115000001, 117700000))
        self.assertEqual(self.where('20p11'), ('band', '20', 17900001, 28100000))  # every band that starts with p11
        self.assertEqual(self.where('1p')[2:], (1, 123400000))  # a whole arm, up to the middle of the centromere
        self.assertEqual(self.where('chr7:117,559,000-117,560,000'), ('region', '7', 117559000, 117560000))
        self.assertEqual(ch.locate('7q31.2')['frame'], [114662501, 118037500])  # the band with a margin

    def test_what_is_not_there(self) -> None:
        for q in ('7q99', '7:999,999,999-1,000,000,000'):
            self.assertRaises(KeyError, ch.locate, q)
        for q in ('', ' ', 'x' * 101):
            self.assertRaises(ValueError, ch.locate, q)

    def test_unlocks_are_taken_from_the_known_ones(self) -> None:
        self.assertEqual(ch._gates('health,roh,ai,nonsense'), {'health', 'roh'})
        self.assertEqual(ch._gates(''), frozenset())
        self.assertEqual(ch._gates({'family', 'x'}), {'family'})


class CodonTest(unittest.TestCase):
    #             1234567890123456
    SEQ = dict(enumerate('ATGGCCTTTAAATAGC', 1))  # ATG GCC TTT AAA TAG + C

    def bases(self, ps: set[int]) -> dict[int, str]:
        return {p: self.SEQ[p] for p in ps}

    def test_forward_strand(self) -> None:
        out = ch.codons([[1, 15]], '+', self.bases, 1, 16)
        self.assertEqual([(n, aa) for n, aa, _ in out], [(1, 'M'), (2, 'A'), (3, 'F'), (4, 'K'), (5, '*')])
        self.assertEqual(out[1][2], [4, 5, 6])

    def test_only_the_codons_that_touch_the_window(self) -> None:
        self.assertEqual([n for n, *_ in ch.codons([[1, 15]], '+', self.bases, 6, 7)], [2, 3])
        self.assertEqual(ch.codons([[1, 15]], '+', self.bases, 16, 20), [])

    def test_a_codon_split_by_an_intron_keeps_its_three_positions(self) -> None:
        seq = dict(enumerate('ATGGCnnnnCTTTTAG', 1))  # ATG GC|C TTT TAG with an intron at 6-9
        out = ch.codons([[10, 16], [1, 5]], '+', lambda ps: {p: seq[p] for p in ps}, 4, 5)
        self.assertEqual(out, [[2, 'A', [4, 5, 10]]])

    def test_reverse_strand_reads_right_to_left(self) -> None:
        seq = dict(enumerate('GCTAAAAGGCCAT', 1))  # the reverse complement of ATG GCC TTT TAG, after a G
        out = ch.codons([[2, 13]], '-', lambda ps: {p: seq[p] for p in ps}, 1, 13)
        self.assertEqual([(n, aa, ps) for n, aa, ps in out],
                         [(1, 'M', [13, 12, 11]), (2, 'A', [10, 9, 8]), (3, 'F', [7, 6, 5]), (4, '*', [4, 3, 2])])

    def test_a_coding_sequence_cut_short_drops_its_last_letters(self) -> None:
        self.assertEqual([aa for _, aa, _ in ch.codons([[1, 8]], '+', self.bases, 1, 8)], ['M', 'A'])

    def test_the_mitochondrial_code(self) -> None:
        seq = dict(enumerate('ATAAGATGA', 1))
        read = lambda mito: ''.join(aa for _, aa, _ in ch.codons([[1, 9]], '+', lambda ps: {p: seq[p] for p in ps}, 1, 9, mito))
        self.assertEqual((read(False), read(True)), ('IR*', 'M*W'))


class ReadsTest(unittest.TestCase):
    def test_neighbours_in_the_same_state_are_joined(self) -> None:
        self.assertEqual(ch.merge([(1, 10, 'ref', 30), (11, 20, 'ref', 12), (21, 30, 'low', 3)], 1, 30),
                         [[1, 20, 'ref', 12], [21, 30, 'low', 3]])

    def test_a_gap_stays_a_gap(self) -> None:
        self.assertEqual(ch.merge([(1, 10, 'ref', 30), (15, 20, 'ref', 30)], 1, 30), [[1, 10, 'ref', 30], [15, 20, 'ref', 30]])

    def test_the_window_clips(self) -> None:
        self.assertEqual(ch.merge([(1, 100, 'ref', 9)], 40, 60), [[40, 60, 'ref', 9]])
        self.assertEqual(ch.merge([(1, 10, 'ref', 9)], 40, 60), [])

    def test_the_more_certain_state_wins_an_overlap(self) -> None:
        # a variant inside a reference block splits it; a low-confidence record never covers a surer one
        self.assertEqual(ch.merge([(1, 20, 'ref', 30), (8, 9, 'var', 25)], 1, 20),
                         [[1, 7, 'ref', 30], [8, 9, 'var', 25], [10, 20, 'ref', 30]])
        self.assertEqual(ch.merge([(1, 10, 'ref', 30), (5, 15, 'low', 2)], 1, 20), [[1, 10, 'ref', 30], [11, 15, 'low', 2]])
        self.assertEqual(ch.merge([(1, 10, 'low', 2), (5, 15, 'ref', 30)], 1, 20), [[1, 4, 'low', 2], [5, 15, 'ref', 30]])
        self.assertEqual(ch.merge([(6, 8, 'var', 20), (9, 10, 'low', 1), (7, 12, 'ref', 30)], 1, 20),
                         [[6, 8, 'var', 20], [9, 12, 'ref', 30]])


class VariantTest(unittest.TestCase):
    def test_kinds(self) -> None:
        self.assertEqual([ch.kind(*x) for x in (('A', 'G'), ('A', 'ATT'), ('ATCT', 'A'), ('AT', 'GC'), ('AT', 'G'))],
                         ['snv', 'ins', 'del', 'mnv', 'mnv'])

    def test_impact(self) -> None:
        for csq, want in (('missense', 'protein'), ('*missense', 'protein'), ('inframe_deletion', 'protein'),
                          ('stop_gained', 'lof'), ('frameshift&stop_retained', 'lof'), ('splice_donor', 'lof'),
                          ('synonymous', 'silent'), ('intron', 'other'), ('splice_region&intron', 'other'), (None, 'other')):
            self.assertEqual(ch.impact(csq), want, csq)

    def test_a_heterozygous_variant_is_traced_to_the_parent_who_must_have_passed_it_on(self) -> None:
        call = lambda d, n=2: {'dosage': d, 'ploidy': n}  # noqa: E731
        self.assertEqual(ch.origin(call(1), call(0)), 0)  # only the father carries it: the copy from him
        self.assertEqual(ch.origin(call(0), call(2)), 1)
        self.assertEqual(ch.origin(call(2), call(1)), 0)  # the father passes it for certain, so the mother passed the other
        self.assertEqual(ch.origin(call(2), call(None)), 0)  # he passes it for certain, whatever she has
        self.assertEqual(ch.origin(call(1, 1), call(1)), 0)  # a daughter's X from her father is his only one
        self.assertEqual(ch.origin(call(0, 1), call(1)), 1)
        for f, m in ((call(1), call(1)), (call(None), call(None)), (call(None), call(1)), (call(0), call(0)),
                     (call(2), call(2)), (call(None), call(0))):  # both could have, the parent it would come from was
            # not read (ruling the other out is not seeing it), or the genotypes do not fit
            self.assertIsNone(ch.origin(f, m), (f, m))


class MarksTest(unittest.TestCase):
    RESULTS = {
        'health': {'items': [{'gene': 'LDLR', 'condition': 'Familial hypercholesterolaemia', 'variants': [
            {'chrom': '19', 'pos': 11102732, 'ref': 'T', 'alt': 'G', 'gene': 'LDLR', 'hgvs_p': 'p.Asp227Glu', 'zygosity': 'het'}]}],
            'risk_alleles': [
                {'id': 'apoe', 'name': 'APOE genotype', 'gene': 'APOE', 'sensitive': True,
                 'sites': [{'chrom': '19', 'pos': 44908684, 'ref': 'T', 'alt': 'C', 'rsid': 'rs429358'}]},
                {'id': 'f5', 'name': 'Factor V Leiden', 'gene': 'F5', 'sensitive': False,
                 'sites': [{'chrom': '1', 'pos': 169549811, 'ref': 'C', 'alt': 'T', 'rsid': 'rs6025'}]}]},
        'carrier': {'items': [
            {'chrom': '7', 'pos': 117559590, 'ref': 'ATCT', 'alt': 'A', 'gene': 'CFTR', 'condition': 'Cystic fibrosis',
             'hgvs_p': 'p.Phe508del', 'zygosity': 'het', 'sensitive': False},
            {'chrom': '1', 'pos': 155235843, 'ref': 'T', 'alt': 'C', 'gene': 'GBA1', 'condition': 'Gaucher disease',
             'zygosity': 'het', 'sensitive': True}]},
        'traits': {'items': [{'key': 'lactase', 'label': 'Lactase persistence', 'value': 'Likely persistent', 'genotypes': [
            {'chrom': '2', 'pos': 135851076, 'ref': 'G', 'alt': 'A', 'rsid': 'rs4988235', 'gene': 'MCM6', 'genotype': 'G/A'},
            {'chrom': '2', 'pos': 135859184, 'ref': 'C', 'alt': 'G', 'rsid': 'rs41380347', 'gene': 'MCM6', 'genotype': 'C/C'}]}]},
        'roh': {'segments': [{'chrom': '4', 'start': 1000000, 'end': 3500000, 'length_mb': 2.5}]},
        'haplogroups': {'mt': {'haplogroup': 'H1a'}, 'y': {'haplogroup': 'E-V13'}},
    }

    @classmethod
    def setUpClass(cls) -> None:
        cls.dir = core.GENOMES / 'marks-test'
        (cls.dir / 'results').mkdir(parents=True)
        (cls.dir / 'meta.json').write_text(json.dumps({'name': 'Test Person', 'sex': {'call': 'female'}}))
        for k, r in cls.RESULTS.items():
            (cls.dir / 'results' / f'{k}.json').write_text(json.dumps(r))
        cls.g = core.Genome('marks-test')

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.dir)

    def labels(self, unlocked: str) -> list[str]:
        return sorted(m['label'] for m in ch.marks(self.g, unlocked))

    def test_only_open_results_without_an_unlock(self) -> None:
        self.assertEqual(self.labels(''), ['Cystic fibrosis', 'Lactase persistence', 'Maternal line: haplogroup H1a'])

    def test_each_section_shows_with_its_own_unlock(self) -> None:
        self.assertEqual(set(self.labels('health')) - set(self.labels('')),
                         {'Familial hypercholesterolaemia', 'Factor V Leiden', 'Gaucher disease'})
        self.assertEqual(set(self.labels('roh')) - set(self.labels('')), {'Both copies identical here'})
        self.assertEqual(self.labels('apoe'), self.labels(''))  # APOE needs the health section and its own opt-in
        self.assertIn('APOE genotype', self.labels('health,apoe'))

    def test_a_mark_says_where_and_what(self) -> None:
        cf = next(m for m in ch.marks(self.g) if m['label'] == 'Cystic fibrosis')
        self.assertEqual({k: cf[k] for k in ('module', 'kind', 'gene', 'chrom', 'start', 'end', 'pin', 'detail')},
                         {'module': 'carrier', 'kind': 'carrier', 'gene': 'CFTR', 'chrom': '7', 'start': 117559590,
                          'end': 117559593, 'pin': True, 'detail': 'CFTR p.Phe508del one copy'})
        self.assertEqual(len([m for m in ch.marks(self.g) if m['module'] == 'traits']), 1)  # one pin per neighbourhood

    def test_nothing_is_pinned_on_a_chromosome_that_is_not_there(self) -> None:
        self.assertEqual(ch.copies(self.g)['Y'], 0)
        self.assertNotIn('Y', {m['chrom'] for m in ch.marks(self.g, 'health,apoe,roh,family')})

    def test_a_reanalysis_is_picked_up(self) -> None:
        before = self.labels('')
        p = self.dir / 'results' / 'traits.json'
        p.write_text(json.dumps({'items': []}))
        self.addCleanup(p.write_text, json.dumps(self.RESULTS['traits']))
        self.assertEqual(set(before) - set(self.labels('')), {'Lactase persistence'})


if __name__ == '__main__':
    unittest.main()
