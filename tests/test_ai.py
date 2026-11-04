"""Ask AI's privacy rules that need no genome: what the viewer has not unlocked is dropped without a trace, tool
results always fit and stay valid JSON, tool arguments are checked, error messages carry no file paths, names never
reach a literature search, and links nothing retrieved are flagged."""
import json
import os
import shutil
import stat
import unittest

from mendel import ai, core

assert 'mendel-test-data' in str(core.DATA), 'run the tests from the repository root: python3 -m unittest'


class RedactTest(unittest.TestCase):
    ITEMS = [{'gene': 'BRCA1', 'sensitive': True}, {'gene': 'CFTR', 'sensitive': False},
             {'gene': 'APOE'}, {'trait': "Late-onset Alzheimer's disease"}, {'chrom': '19', 'pos': 44_908_684}]

    def test_locked_items_are_dropped_without_a_count(self):
        self.assertEqual(ai.redact(self.ITEMS, set()), [{'gene': 'CFTR', 'sensitive': False}])
        self.assertEqual([x.get('gene') for x in ai.redact(self.ITEMS, {'health'})], ['BRCA1', 'CFTR'])
        self.assertEqual(ai.redact(self.ITEMS, {'health', 'apoe'}), self.ITEMS)

    def test_apoe_needs_its_own_unlock(self):
        self.assertEqual(ai.redact(self.ITEMS[2:], {'health'}), [])

    def test_keyed_tables_keep_their_keys(self):  # the key is public (the panel), its result is not
        out = ai.redact({'genes': {'BRCA1': {'sensitive': True, 'status': 'finding'}, 'CFTR': {'status': 'none'}}}, set())
        self.assertEqual(out, {'genes': {'BRCA1': 'withheld: not unlocked by the viewer', 'CFTR': {'status': 'none'}}})

    def test_lock_note_depends_only_on_the_locks(self):
        self.assertEqual(ai._lock_note({'health', 'apoe'}), {})
        self.assertIn('health findings', ai._lock_note({'apoe'})['locked'])


class FitTest(unittest.TestCase):
    def test_small_results_are_unchanged(self):
        self.assertEqual(json.loads(ai.fit({'a': 1, 'b': [1, 2]}, 1000)), {'a': 1, 'b': [1, 2]})

    def test_large_results_fit_and_stay_valid_json(self):
        big = {'person': 'p1', 'summary': 'First sentence. Second sentence.',
               'items': [{'gene': f'G{i}', 'text': 'Long text. ' * 60} for i in range(3000)],
               'extra': {'table': ['x' * 900] * 400}}
        for limit in (4000, 20_000, 60_000):
            out = ai.fit(big, limit)
            self.assertLessEqual(len(out), limit)
            data = json.loads(out)
            self.assertIn('shortened', data)
            self.assertEqual(data['summary'], big['summary'])


class ArgsTest(unittest.TestCase):
    SPEC = {'parameters': {'properties': {'q': {'type': 'string', 'maxLength': 5}, 'n': {'type': 'integer'},
                                          'm': {'type': 'string', 'enum': ['a', 'b']},
                                          'v': {'type': 'array', 'maxItems': 2}},
                           'required': ['q']}}

    def test_valid(self):
        self.assertIsNone(ai._bad_args(self.SPEC, {'q': 'abc', 'n': 3, 'm': 'a', 'v': ['x']}))

    def test_invalid(self):
        for args in (['q'], {}, {'q': 'a', 'x': 1}, {'q': 'toolong'}, {'q': ''}, {'q': 'a', 'n': True},
                     {'q': 'a', 'n': '3'}, {'q': 'a', 'm': 'c'}, {'q': 'a', 'v': ['x', 'y', 'z']}, {'q': 'a', 'v': [1]}):
            self.assertTrue(ai._bad_args(self.SPEC, args), args)

    def test_every_tool_spec_is_checkable(self):
        for name, spec in ai.SPEC_BY_NAME.items():
            props = spec['parameters']['properties']
            self.assertTrue(set(spec['parameters'].get('required', [])) <= set(props), name)
            self.assertIn(name, ai.HANDLERS | {'add_to_planner': None}, name)


class OutboundTest(unittest.TestCase):
    def test_error_messages_carry_no_paths(self):
        self.assertEqual(ai._no_paths("No such file: '/home/someone/genomes/x/input.vcf.gz'"),
                         "No such file: '…/input.vcf.gz'")

    def test_names_never_reach_a_literature_search(self):
        d = core.GENOMES / 'ada-lovelace'
        d.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, d)
        (d / 'meta.json').write_text(json.dumps({'name': 'Ada Lovelace', 'created': '2026-01-01'}))
        self.assertEqual(ai._scrub(None, 'BRCA1 in Ada Lovelace, lovelace and ADA'), 'BRCA1 in , and')

    def test_links_nothing_retrieved_are_flagged(self):
        seen = ai._link_keys('{"pmid":"123","doi":"10.1000/ABC.1"} see https://www.ncbi.nlm.nih.gov/pmc/articles/PMC42/')
        answer = ('Shown in https://europepmc.org/abstract/MED/123 and https://doi.org/10.1000/abc.1, reviewed in '
                  'https://pmc.ncbi.nlm.nih.gov/articles/PMC42/; but https://example.org/made-up was not retrieved.')
        self.assertEqual(ai.unverified(answer, seen), ['https://example.org/made-up'])

    def test_settings_are_readable_by_this_user_only(self):
        ai.save_settings({'anthropic': {'key': 'sk-ant-test'}})
        self.addCleanup(ai.SETTINGS.unlink)
        self.assertEqual(stat.S_IMODE(os.stat(ai.SETTINGS).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(ai.AI_DIR).st_mode), 0o700)


if __name__ == '__main__':
    unittest.main()
