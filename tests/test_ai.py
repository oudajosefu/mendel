"""Ask AI's privacy rules that need no genome: what the viewer has not unlocked is dropped without a trace, tool
results always fit and stay valid JSON, tool arguments are checked, error messages carry no file paths, names never
reach a literature search, and links nothing retrieved are flagged."""
import json
import os
import shutil
import stat
import unittest
from types import SimpleNamespace
from typing import Any, cast
from unittest import mock

from mendel import ai, core

assert 'mendel-test-data' in str(core.DATA), 'run the tests from the repository root: python3 -m unittest'


class RedactTest(unittest.TestCase):
    ITEMS = [{'gene': 'BRCA1', 'sensitive': True}, {'gene': 'CFTR', 'sensitive': False},
             {'gene': 'APOE'}, {'trait': "Late-onset Alzheimer's disease"}, {'chrom': '19', 'pos': 44_908_684}]

    def test_locked_items_are_dropped_without_a_count(self) -> None:
        self.assertEqual(ai.redact(self.ITEMS, set()), [{'gene': 'CFTR', 'sensitive': False}])
        self.assertEqual([x.get('gene') for x in ai.redact(self.ITEMS, {'health'})], ['BRCA1', 'CFTR'])
        self.assertEqual(ai.redact(self.ITEMS, {'health', 'apoe'}), self.ITEMS)

    def test_apoe_needs_its_own_unlock(self) -> None:
        self.assertEqual(ai.redact(self.ITEMS[2:], {'health'}), [])

    def test_keyed_tables_keep_their_keys(self) -> None:  # the key is public (the panel), its result is not
        out = ai.redact({'genes': {'BRCA1': {'sensitive': True, 'status': 'finding'}, 'CFTR': {'status': 'none'}}}, set())
        self.assertEqual(out, {'genes': {'BRCA1': 'withheld: not unlocked by the viewer', 'CFTR': {'status': 'none'}}})

    def test_lock_note_depends_only_on_the_locks(self) -> None:
        self.assertEqual(ai._lock_note({'health', 'apoe'}), {})
        self.assertIn('health findings', ai._lock_note({'apoe'})['locked'])


class FitTest(unittest.TestCase):
    def test_small_results_are_unchanged(self) -> None:
        self.assertEqual(json.loads(ai.fit({'a': 1, 'b': [1, 2]}, 1000)), {'a': 1, 'b': [1, 2]})

    def test_large_results_fit_and_stay_valid_json(self) -> None:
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

    def test_valid(self) -> None:
        self.assertIsNone(ai._bad_args(self.SPEC, {'q': 'abc', 'n': 3, 'm': 'a', 'v': ['x']}))

    def test_invalid(self) -> None:
        for args in (['q'], {}, {'q': 'a', 'x': 1}, {'q': 'toolong'}, {'q': ''}, {'q': 'a', 'n': True},
                     {'q': 'a', 'n': '3'}, {'q': 'a', 'm': 'c'}, {'q': 'a', 'v': ['x', 'y', 'z']}, {'q': 'a', 'v': [1]}):
            self.assertTrue(ai._bad_args(self.SPEC, args), args)

    def test_every_tool_spec_is_checkable(self) -> None:
        for name, spec in ai.SPEC_BY_NAME.items():
            props = spec['parameters']['properties']
            self.assertTrue(set(spec['parameters'].get('required', [])) <= set(props), name)
            self.assertIn(name, ai.HANDLERS | {'add_to_planner': None}, name)

    def test_numbers_and_charts(self) -> None:  # the exploratory mode's statistical tests and charts
        spec = {'parameters': {'properties': {'x': {'type': 'array', 'items': {'type': 'number'}}, 'n': {'type': 'number'},
                                              'b': {'type': 'boolean'}, 's': {'type': 'array', 'items': {'type': 'object'}}}}}
        self.assertIsNone(ai._bad_args(spec, {'x': [1, 2.5], 'n': -3, 'b': False, 's': [{'name': 'a'}]}))
        for args in ({'x': [1, 'two']}, {'x': [float('nan')]}, {'x': [True]}, {'n': float('inf')}, {'n': '3'},
                     {'b': 'yes'}, {'s': ['a']}):
            self.assertTrue(ai._bad_args(spec, args), args)


class ResumeScopeTest(unittest.TestCase):
    def scope(self, **k: Any) -> Any:
        return SimpleNamespace(**{'people': {'a': {'ai', 'prs'}}, 'family': False, 'couple': False, 'couple_gates': set(),
                                  'couple_prs': False, **k})

    def test_going_on_needs_all_it_was_asked_with(self) -> None:  # more unlocked is fine; it keeps its own scope
        was = self.scope(family=True, couple_gates={'prs'})
        self.assertFalse(ai._narrowed(was, self.scope(family=True, couple_gates={'prs'})))
        self.assertFalse(ai._narrowed(was, self.scope(people={'a': {'ai', 'prs', 'health'}}, family=True, couple=True,
                                                      couple_gates={'prs', 'apoe'})))
        for now in (self.scope(people={'a': {'ai'}}, family=True, couple_gates={'prs'}), self.scope(couple_gates={'prs'}),
                    self.scope(family=True), self.scope(people={'a': {'ai', 'prs'}, 'b': {'ai'}}, family=True, couple_gates={'prs'})):
            self.assertTrue(ai._narrowed(was, now), now)


class ToolboxTest(unittest.TestCase):
    def job(self, tools: list[dict[str, Any]]) -> tuple[ai.Toolbox, list[dict[str, Any]]]:
        events = []
        j = SimpleNamespace(depth=ai.DEPTHS['quick'], emit=events.append, seen=set(), figures=0, tools=tools,
                            over_budget=lambda: False, scope=SimpleNamespace(name=str))
        return ai.Toolbox(cast(ai.Job, j)), events

    def test_only_the_tools_of_this_question_run(self) -> None:  # planner and exploratory tools stay with their modes
        box, _ = self.job(ai.TOOLS)
        for name in ('add_to_planner', 'run_statistical_test', 'plot_figure'):
            self.assertEqual(box.call(name, {}), (f'Unknown tool {name!r}.', True))

    def test_a_chart_goes_to_the_page_and_its_number_to_the_model(self) -> None:
        box, events = self.job(ai.TOOLS + ai.EXPLORE_TOOLS)
        text, err = box.call('run_statistical_test', {'test': 'binomial', 'hypothesis': 'h', 'successes': 9, 'trials': 12})
        self.assertFalse(err)
        figs = [e for e in events if e['type'] == 'figure']
        self.assertEqual([(e['n'], e['figure']['by']) for e in figs], [(1, 'mendel')])
        result = json.loads(text.rsplit('\n[budget', 1)[0])
        self.assertEqual(result['p_value'], 0.146)
        self.assertEqual(result['figures_shown'], [f"Figure 1: {figs[0]['figure']['title']}"])
        self.assertNotIn('series', text)  # the chart's data are not sent back to the model
        text, err = box.call('run_statistical_test', {'test': 'binomial', 'hypothesis': 'h', 'successes': 9})
        self.assertTrue(err and 'needs trials' in text)


class LociTest(unittest.TestCase):
    RESULT = {'gene': {'symbol': 'CFTR', 'chrom': '7', 'start': 117287120, 'end': 117715971},
              'person': {'listed_variants': [{'chrom': '7', 'pos': 117559590, 'ref': 'ATCT', 'alt': 'A', 'gene': 'CFTR',
                                              'rsid': 'rs113993960', 'hgvs_p': 'p.Phe508del'}]},
              'results': [{'variant': 'rs4988235', 'grch38': '2:135851076:G:A', 'genes': ['MCM6']},
                          {'variant': '19:44908684', 'grch38': '19:44908684', 'genotypes': 'Withheld'}],
              'note': 'see 7:117559590', 'items': [{'chrom': 'KI270728.1', 'pos': 5}, {'chrom': '1', 'pos': True}]}

    def test_a_result_says_where_its_genes_and_variants_are(self) -> None:
        places = {x['label']: x for x in ai.loci(self.RESULT)}
        self.assertEqual(set(places), {'CFTR', 'rs113993960', 'p.Phe508del', 'rs4988235', '19:44908684'})
        self.assertEqual(places['CFTR'], {'label': 'CFTR', 'kind': 'gene', 'chrom': '7', 'start': 117287120,
                                          'end': 117715971, 'band': 'q31.2', 'gene': 'CFTR'})
        self.assertEqual({k: places['rs113993960'][k] for k in ('kind', 'chrom', 'start', 'end', 'band', 'gene')},
                         {'kind': 'variant', 'chrom': '7', 'start': 117559590, 'end': 117559593, 'band': 'q31.2', 'gene': 'CFTR'})
        self.assertEqual(places['p.Phe508del']['start'], 117559590)  # the same place under its protein change
        self.assertEqual((places['rs4988235']['chrom'], places['rs4988235']['start']), ('2', 135851076))

    def call(self) -> tuple[str, list[list[str]]]:
        """-> (the text for the model, the places sent to the page) of one tool call that finds a variant."""
        events = []
        job = SimpleNamespace(depth=ai.DEPTHS['quick'], emit=events.append, seen=set(), figures=0, tools=ai.TOOLS,
                              over_budget=lambda: False, scope=SimpleNamespace(name=str))
        self.addCleanup(ai.HANDLERS.__setitem__, 'search_knowledge', ai.HANDLERS['search_knowledge'])
        ai.HANDLERS['search_knowledge'] = lambda s, d, query: {'hits': [{'chrom': '7', 'pos': 117559590, 'rsid': 'rs113993960'}]}
        text, err = ai.Toolbox(cast(ai.Job, job)).call('search_knowledge', {'query': 'x'})
        self.assertFalse(err)
        return text, [[x['label'] for x in e['items']] for e in events if e['type'] == 'loci']

    def test_the_places_go_to_the_page_not_to_the_model(self) -> None:
        text, places = self.call()
        self.assertEqual(places, [['rs113993960']])
        self.assertNotIn('loci', text)

    def test_a_result_that_cannot_be_placed_still_reaches_the_model(self) -> None:  # the map is an extra to the answer
        with mock.patch.object(ai, 'loci', side_effect=RuntimeError('no such table')), mock.patch('traceback.print_exc') as logged:
            text, places = self.call()
        self.assertEqual((places, 'rs113993960' in text, logged.called), ([], True, True))


class OutboundTest(unittest.TestCase):
    def test_error_messages_carry_no_paths(self) -> None:
        self.assertEqual(ai._no_paths("No such file: '/home/someone/genomes/x/input.vcf.gz'"),
                         "No such file: '…/input.vcf.gz'")

    def test_names_never_reach_a_literature_search(self) -> None:
        d = core.GENOMES / 'ada-lovelace'
        d.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, d)
        (d / 'meta.json').write_text(json.dumps({'name': 'Ada Lovelace', 'created': '2026-01-01'}))
        self.assertEqual(ai._scrub(None, 'BRCA1 in Ada Lovelace, lovelace and ADA'), 'BRCA1 in , and')

    def test_links_nothing_retrieved_are_flagged(self) -> None:
        seen = ai._link_keys('{"pmid":"123","doi":"10.1000/ABC.1"} see https://www.ncbi.nlm.nih.gov/pmc/articles/PMC42/')
        answer = ('Shown in https://europepmc.org/abstract/MED/123 and https://doi.org/10.1000/abc.1, reviewed in '
                  'https://pmc.ncbi.nlm.nih.gov/articles/PMC42/; but https://example.org/made-up was not retrieved.')
        self.assertEqual(ai.unverified(answer, seen), ['https://example.org/made-up'])

    def test_settings_are_readable_by_this_user_only(self) -> None:
        ai.save_settings({'anthropic': {'key': 'sk-ant-test'}})
        self.addCleanup(ai.SETTINGS.unlink)
        self.assertEqual(stat.S_IMODE(os.stat(ai.SETTINGS).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(ai.AI_DIR).st_mode), 0o700)


if __name__ == '__main__':
    unittest.main()
