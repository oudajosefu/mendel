"""The local server's guards: loopback Host names only, no cross-site or header-less writes, nothing served from
outside web/dist/, genome ids checked before any route sees them, and API keys never sent to the browser."""
import http.client
import json
import shutil
import threading
import unittest
from collections.abc import Iterable, Mapping
from http.server import ThreadingHTTPServer

from mendel import api, core, couple, server  # noqa: F401  (api registers the feature routes)

assert 'mendel-test-data' in str(core.DATA), 'run the tests from the repository root: python3 -m unittest'


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.shutdown()
        cls.srv.server_close()

    def request(self, method: str, path: str, headers: Mapping[str, str] | Iterable[tuple[str, str]] = (),
                body: bytes | str | None = None) -> tuple[http.client.HTTPResponse, bytes]:
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            c.request(method, path, body=body, headers={'Host': f'127.0.0.1:{self.port}', **dict(headers)})
            r = c.getresponse()
            return r, r.read()
        finally:
            c.close()

    def test_serves_the_ui_with_security_headers(self) -> None:
        r, body = self.request('GET', '/')
        self.assertEqual(r.status, 200)
        self.assertEqual(body, (server.WEB / 'index.html').read_bytes())
        self.assertIn("default-src 'self'", r.getheader('Content-Security-Policy', ''))
        self.assertEqual(r.getheader('X-Frame-Options'), 'DENY')
        self.assertEqual(r.getheader('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(r.getheader('Referrer-Policy'), 'no-referrer')
        r, _ = self.request('GET', '/assets/index.js')
        self.assertEqual(r.getheader('Content-Type'), 'text/javascript')

    def test_nothing_outside_web_is_served(self) -> None:
        index = (server.WEB / 'index.html').read_bytes()
        for path in ('/../README.md', '/../mendel/core.py', '/%2e%2e/README.md', '/..%2fREADME.md', '/web/../../README.md'):
            r, body = self.request('GET', path)
            self.assertEqual((r.status, body), (200, index), path)

    def test_empty_genome_list(self) -> None:
        r, body = self.request('GET', '/api/genomes')
        self.assertEqual((r.status, json.loads(body)), (200, []))
        self.assertEqual(r.getheader('Cache-Control'), 'no-store')

    def test_foreign_host_names_are_refused(self) -> None:
        for host in ('evil.example', '127.0.0.1.evil.example', 'localhost.evil.example:80', ''):
            r, _ = self.request('GET', '/api/genomes', {'Host': host})
            self.assertEqual(r.status, 403, host)
        for host in ('localhost', f'localhost:{self.port}', '[::1]:8765'):
            r, _ = self.request('GET', '/api/genomes', {'Host': host})
            self.assertEqual(r.status, 200, host)

    def test_pages_move_to_one_address(self) -> None:  # opt-ins saved at localhost would not apply at 127.0.0.1
        for host in ('localhost', f'localhost:{self.port}', f'[::1]:{self.port}'):
            r, _ = self.request('GET', '/index.html?x=1', {'Host': host})
            self.assertEqual((r.status, r.getheader('Location')), (307, f'http://127.0.0.1:{self.port}/index.html?x=1'), host)
        r, _ = self.request('GET', '/')
        self.assertEqual(r.status, 200)

    def test_cross_site_requests_are_refused(self) -> None:
        r, _ = self.request('GET', '/api/genomes', {'Sec-Fetch-Site': 'cross-site'})
        self.assertEqual(r.status, 403)

    def test_writes_need_the_csrf_header(self) -> None:
        for method, path in (('POST', '/api/import'), ('DELETE', '/api/genomes/somebody'), ('POST', '/api/ai/ask')):
            r, body = self.request(method, path, body=b'{}')
            self.assertEqual(r.status, 403, path)
            self.assertIn('X-Mendel', json.loads(body)['error'])
        r, _ = self.request('DELETE', '/api/genomes/somebody', {'X-Mendel': '1'})
        self.assertNotEqual(r.status, 403)

    def test_genome_ids_are_checked_before_routes(self) -> None:
        for gid in ('../../etc', '/etc/passwd', 'Somebody', 'a.b', 'nobody'):
            r, body = self.request('GET', f'/api/gene/CFTR?genome={gid}')
            self.assertEqual(r.status, 404, gid)
            self.assertIn('no genome', json.loads(body)['error'])

    def test_the_chromosome_view_serves_the_bands_and_checks_its_window(self) -> None:
        r, body = self.request('GET', '/api/chromosomes')
        cs = json.loads(body)['chromosomes']
        self.assertEqual((r.status, [c['name'] for c in cs]), (200, core.CHROMS))
        self.assertEqual(cs[0]['bands'][0], [1, 2300000, 'p36.33', 'gneg'])
        r, body = self.request('GET', '/api/chromosomes/locate?q=7q31.2')
        self.assertEqual((r.status, json.loads(body)['start']), (200, 115000001))
        r, _ = self.request('GET', '/api/chromosomes/locate?q=7q99')
        self.assertEqual(r.status, 404)
        for path in ('/api/chromosomes/view', '/api/chromosomes/marks', '/api/chromosomes/view?genome=nobody&chrom=1&start=1&end=2',
                     '/api/chromosomes/marks?genome=../../etc'):
            r, _ = self.request('GET', path)
            self.assertIn(r.status, (400, 404), path)

    def test_api_keys_never_reach_the_browser(self) -> None:
        from mendel import ai
        key = 'sk-test-0123456789abcdefSECRET'
        ai.save_settings({'provider': 'openai', 'openai': {'base_url': 'https://api.example.invalid/v1', 'key': key,
                                                           'models': ['some-model']}})
        self.addCleanup(ai.SETTINGS.unlink)
        r, body = self.request('GET', '/api/ai/status')
        self.assertEqual(r.status, 200)
        self.assertNotIn(key.encode(), body)
        self.assertEqual(json.loads(body)['providers']['openai']['key']['hint'], '…CRET')

    def test_conversations_are_kept_until_deleted_or_their_genome_is(self) -> None:
        from mendel import ai
        (core.GENOMES / 'conv-test').mkdir(parents=True)
        self.addCleanup(shutil.rmtree, core.GENOMES / 'conv-test')
        (core.GENOMES / 'conv-test' / 'meta.json').write_text('{}')
        save = lambda cid, body: self.request('POST', f'/api/ai/conversations/{cid}', {'X-Mendel': '1'}, json.dumps(body))[0].status
        get = lambda path: self.request('GET', f'/api/ai/conversations{path}')
        turn = {'q': 'What does it mean?', 'answer': 'It means [[1 in 4|a chance per pregnancy]].'}
        for cid in ('conv-0001', 'conv-0002'):
            self.assertEqual(save(cid, {'who': ['conv-test'], 'needs': [['conv-test', 'health']], 'turns': [turn]}), 200)
        listed = json.loads(get('')[1])
        self.assertEqual([(c['id'], c['title'], c['questions'], c['needs']) for c in listed if c['id'] == 'conv-0001'],
                         [('conv-0001', 'What does it mean?', 1, [['conv-test', 'health']])])
        self.assertEqual(json.loads(get('/conv-0001')[1])['turns'], [turn])
        for cid, body in (('conv-0003', {'who': ['nobody'], 'turns': [turn]}), ('conv-0004', {'who': ['conv-test'], 'turns': []}),
                          ('conv-0005', {'who': ['conv-test'], 'turns': 'x'}), ('BAD.ID', {'who': ['conv-test'], 'turns': [turn]}),
                          ('short', {'who': ['conv-test'], 'turns': [turn]})):
            self.assertIn(save(cid, body), (400, 404), cid)
        self.assertEqual(self.request('DELETE', '/api/ai/conversations/conv-0002', {'X-Mendel': '1'})[0].status, 200)
        self.assertEqual(get('/conv-0002')[0].status, 404)
        ai.forget('conv-test')  # as deleting the genome does
        self.assertEqual((get('/conv-0001')[0].status, sorted(ai.CONVERSATIONS.iterdir())), (404, []))

    @unittest.skipIf(couple.SIMULATE, 'MENDEL_SIMULATE=1 forces the simulator on')
    def test_the_child_simulator_is_off_until_turned_on(self) -> None:
        self.addCleanup(core.SETTINGS.unlink, missing_ok=True)
        state = lambda: json.loads(self.request('GET', '/api/couple/simulator')[1])
        post = lambda body: self.request('POST', '/api/couple/simulator', {'X-Mendel': '1'}, json.dumps(body))[0].status

        def refused() -> None:  # no example child while off, before any genome is read
            with self.assertRaisesRegex(KeyError, 'simulator is off'):
                couple.examples_api(None, 'no-such-father', 'no-such-mother')
        self.assertEqual(state(), {'on': False, 'forced': False})
        refused()
        self.assertEqual(post({'on': 'yes'}), 400)
        self.assertEqual(post({'on': True}), 200)
        self.assertEqual((state(), core.settings()), ({'on': True, 'forced': False}, {'simulator': True}))
        self.assertEqual((post({'on': False}), state()['on']), (200, False))
        refused()
        for broken in ('[true]', '{"simulator": "yes"}', '{"simulator": tru'):  # only a saved true turns it on
            core.SETTINGS.write_text(broken)
            self.assertFalse(couple.simulator(), broken)


if __name__ == '__main__':
    unittest.main()
