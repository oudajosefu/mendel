"""The demo genome writer: reference blocks tile every segment around the calls, as in a provider's gVCF."""
import random
import unittest

from mendel import core, demo

assert 'mendel-test-data' in str(core.DATA), 'run the tests from the repository root: python3 -m unittest'


class DemoTest(unittest.TestCase):
    def test_blocks_tile_each_segment_around_the_calls(self) -> None:
        seq = b'ACGTACGTAC'
        calls = {3: ('G', 'A', '0/1'), 5: ('ACG', 'A', '1/1'), 6: ('C', 'T', '0/1'), 12: ('T', 'C', '1')}
        rows = [ln.split('\t') for ln in demo.contig_lines('1', seq, calls, [(1, 8, False), (9, 10, True)])]
        self.assertEqual([(r[1], r[3], r[4], r[7], r[9]) for r in rows], [
            ('1', 'A', '.', 'END=2', '0/0:.:32:99:30'),
            ('3', 'G', 'A', 'DP=32;DP4=8,8,8,8', '0/1:16,16:32:99:.'),
            ('4', 'T', '.', 'END=4', '0/0:.:32:99:30'),
            ('5', 'ACG', 'A', 'DP=32;DP4=0,0,16,16', '1/1:0,32:32:99:.'),  # the SNP at 6 inside this deletion is dropped
            ('8', 'T', '.', 'END=8', '0/0:.:32:99:30'),
            ('9', 'A', '.', 'END=10', '0:.:32:99:30'),  # a haploid segment; the call at 12 lies outside every segment
        ])

    def test_genotype_draws(self) -> None:
        rng = random.Random(1)
        self.assertEqual([demo._draw(rng, f) for f in ([0.0, 0.0], [1.0, 1.0], [1.0, 0.0], [1.0], [0.0])],
                         [None, '1/1', '0/1', '1', None])

    def test_segments(self) -> None:
        self.assertEqual(demo._segments('Y', 57227415, 'female'), [])
        self.assertEqual([h for *_, h in demo._segments('X', 156040895, 'male')], [False, True, False])
        self.assertEqual(demo._segments('X', 156040895, 'female'), [(1, 156040895, False)])


if __name__ == '__main__':
    unittest.main()
