"""The OpenAI-compatible provider, against a fake server on 127.0.0.1: a key goes only to its own address, redirects
are refused, plain http is only for this computer, and the streamed answer and tool calls are put together."""
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from mendel import ai_openai, core

assert 'mendel-test-data' in str(core.DATA), 'run the tests from the repository root: python3 -m unittest'

STREAM = [{'choices': [{'delta': {'content': 'Hel'}}]},
          {'choices': [{'delta': {'content': 'lo', 'reasoning_content': 'thinking'}}]},
          {'choices': [{'delta': {'tool_calls': [{'index': 0, 'id': 'c1', 'function': {'name': 'get_results', 'arguments': '{"per'}}]}}]},
          {'choices': [{'delta': {'tool_calls': [{'index': 0, 'function': {'arguments': 'son":"a"}'}},
                                                 {'index': 1, 'function': {'name': 'search_literature', 'arguments': '{}'}}]},
                        'finish_reason': 'tool_calls'}], 'usage': {'prompt_tokens': 5, 'completion_tokens': 2}}]


class Fake(BaseHTTPRequestHandler):
    seen = []  # (method, path, Authorization header)

    def log_message(self, *args):
        pass

    def reply(self, code, body, ctype='application/json', **headers):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.seen.append(('GET', self.path, self.headers.get('Authorization')))
        if self.path == '/moved/v1/models':
            return self.reply(302, b'', Location=f'http://127.0.0.1:{self.server.server_address[1]}/v1/models')
        self.reply(200, json.dumps({'data': [{'id': 'model-b'}, {'id': 'model-a'}]}).encode())

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n))
        self.seen.append(('POST', self.path, self.headers.get('Authorization')))
        chunks = [{'error': {'message': 'quota'}}] if body.get('model') == 'fails' else STREAM
        events = ''.join(f'data: {json.dumps(c)}\n\n' for c in chunks) + 'data: [DONE]\n\n'
        self.reply(200, events.encode(), 'text/event-stream')


class OpenAICompatibleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        cls.base = f'http://127.0.0.1:{cls.srv.server_address[1]}'
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        Fake.seen.clear()

    def test_addresses(self):
        for ok in ('https://api.openai.com/v1', 'http://localhost:11434/v1', 'http://127.0.0.1:1234/v1'):
            self.assertEqual(ai_openai._base(ok + '/'), ok)
        for bad in ('http://api.example.com/v1', 'http://localhost.evil.example/v1', 'ftp://example.com',
                    'https://example.com/v1?key=x', 'https://user@example.com/v1', 'api.openai.com/v1', ''):
            with self.assertRaises(ValueError, msg=bad):
                ai_openai._base(bad)

    def test_key_goes_only_to_its_own_address(self):
        saved = {'base_url': 'https://api.example.invalid/v1', 'key': 'sk-secret'}
        self.assertEqual(ai_openai.list_models(saved, base_url=self.base + '/v1'), ['model-a', 'model-b'])
        self.assertEqual(Fake.seen, [('GET', '/v1/models', None)])
        ai_openai.list_models({'base_url': self.base + '/v1', 'key': 'sk-secret'})
        self.assertEqual(Fake.seen[-1], ('GET', '/v1/models', 'Bearer sk-secret'))

    def test_redirects_are_refused(self):
        with self.assertRaises(ai_openai.Rejected) as e:
            ai_openai.list_models({'base_url': self.base + '/moved/v1', 'key': 'sk-secret'})
        self.assertEqual(e.exception.code, 302)
        self.assertEqual([p for _, p, _ in Fake.seen], ['/moved/v1/models'])

    def test_environment_key_is_bound_to_its_address(self):
        env = {'MENDEL_AI_BASE_URL': 'https://a.example/v1/', 'MENDEL_AI_API_KEY': 'env-key'}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(ai_openai._key({'base_url': 'https://a.example/v1'}), 'env-key')
            self.assertIsNone(ai_openai._key({'base_url': 'https://b.example/v1'}))
            self.assertEqual(ai_openai._key({'base_url': 'https://b.example/v1', 'key': 'saved'}), 'saved')

    def test_streamed_answer_and_tool_calls(self):
        events = []
        text, calls, finish, usage = ai_openai._turn({'base_url': self.base + '/v1', 'key': 'k'},
                                                     {'model': 'm', 'stream': True}, events.append)
        self.assertEqual((text, finish, usage['prompt_tokens']), ('Hello', 'tool_calls', 5))
        self.assertEqual(calls, [{'id': 'c1', 'name': 'get_results', 'arguments': '{"person":"a"}'},
                                 {'id': 'call_1', 'name': 'search_literature', 'arguments': '{}'}])
        self.assertEqual([e['type'] for e in events], ['text', 'text', 'note'])

    def test_an_error_inside_the_stream_is_raised(self):
        with self.assertRaises(ai_openai.Rejected):
            ai_openai._turn({'base_url': self.base + '/v1'}, {'model': 'fails', 'stream': True}, lambda e: None)


if __name__ == '__main__':
    unittest.main()
