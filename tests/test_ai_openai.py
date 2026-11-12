"""The OpenAI-compatible provider, against a fake server on 127.0.0.1: a key goes only to its own address, redirects
are refused, plain http is only for this computer, and the streamed answer and tool calls are put together."""
import json
import os
import threading
import unittest
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, cast
from unittest import mock

from mendel import ai, ai_openai, core

assert 'mendel-test-data' in str(core.DATA), 'run the tests from the repository root: python3 -m unittest'

STREAM = [{'choices': [{'delta': {'content': 'Hel'}}]},
          {'choices': [{'delta': {'content': 'lo', 'reasoning_content': 'thinking'}}]},
          {'choices': [{'delta': {'tool_calls': [{'index': 0, 'id': 'c1', 'function': {'name': 'get_results', 'arguments': '{"per'}}]}}]},
          {'choices': [{'delta': {'tool_calls': [{'index': 0, 'function': {'arguments': 'son":"a"}'}},
                                                 {'index': 1, 'function': {'name': 'search_literature', 'arguments': '{}'}}]},
                        'finish_reason': 'tool_calls'}], 'usage': {'prompt_tokens': 5, 'completion_tokens': 2}}]


class Fake(BaseHTTPRequestHandler):
    seen = []  # (method, path, Authorization header)

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def reply(self, code: int, body: bytes, ctype: str = 'application/json', **headers: str) -> None:
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self.seen.append(('GET', self.path, self.headers.get('Authorization')))
        if self.path == '/moved/v1/models':
            assert isinstance(self.server, ThreadingHTTPServer)  # the test's server, on an (address, port)
            return self.reply(302, b'', Location=f'http://127.0.0.1:{self.server.server_address[1]}/v1/models')
        self.reply(200, json.dumps({'data': [{'id': 'model-b'}, {'id': 'model-a'}]}).encode())

    def do_POST(self) -> None:
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n))
        self.seen.append(('POST', self.path, self.headers.get('Authorization')))
        chunks = [{'error': {'message': 'quota'}}] if body.get('model') == 'fails' else STREAM
        events = ''.join(f'data: {json.dumps(c)}\n\n' for c in chunks) + 'data: [DONE]\n\n'
        self.reply(200, events.encode(), 'text/event-stream')


class OpenAICompatibleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
        cls.base = f'http://127.0.0.1:{cls.srv.server_address[1]}'
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self) -> None:
        Fake.seen.clear()

    def test_addresses(self) -> None:
        for ok in ('https://api.openai.com/v1', 'http://localhost:11434/v1', 'http://127.0.0.1:1234/v1'):
            self.assertEqual(ai_openai._base(ok + '/'), ok)
        for bad in ('http://api.example.com/v1', 'http://localhost.evil.example/v1', 'ftp://example.com',
                    'https://example.com/v1?key=x', 'https://user@example.com/v1', 'api.openai.com/v1', ''):
            with self.assertRaises(ValueError, msg=bad):
                ai_openai._base(bad)

    def test_key_goes_only_to_its_own_address(self) -> None:
        saved = {'base_url': 'https://api.example.invalid/v1', 'key': 'sk-secret'}
        self.assertEqual(ai_openai.list_models(saved, base_url=self.base + '/v1'), ['model-a', 'model-b'])
        self.assertEqual(Fake.seen, [('GET', '/v1/models', None)])
        ai_openai.list_models({'base_url': self.base + '/v1', 'key': 'sk-secret'})
        self.assertEqual(Fake.seen[-1], ('GET', '/v1/models', 'Bearer sk-secret'))

    def test_redirects_are_refused(self) -> None:
        with self.assertRaises(ai_openai.Rejected) as e:
            ai_openai.list_models({'base_url': self.base + '/moved/v1', 'key': 'sk-secret'})
        self.assertEqual(e.exception.code, 302)
        self.assertEqual([p for _, p, _ in Fake.seen], ['/moved/v1/models'])

    def test_environment_key_is_bound_to_its_address(self) -> None:
        env = {'MENDEL_AI_BASE_URL': 'https://a.example/v1/', 'MENDEL_AI_API_KEY': 'env-key'}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(ai_openai._key({'base_url': 'https://a.example/v1'}), 'env-key')
            self.assertIsNone(ai_openai._key({'base_url': 'https://b.example/v1'}))
            self.assertEqual(ai_openai._key({'base_url': 'https://b.example/v1', 'key': 'saved'}), 'saved')

    def test_streamed_answer_and_tool_calls(self) -> None:
        events = []
        text, calls, finish, usage = ai_openai._turn({'base_url': self.base + '/v1', 'key': 'k'},
                                                     {'model': 'm', 'stream': True}, events.append)
        self.assertEqual((text, finish, usage['prompt_tokens']), ('Hello', 'tool_calls', 5))
        self.assertEqual(calls, [{'id': 'c1', 'name': 'get_results', 'arguments': '{"person":"a"}'},
                                 {'id': 'call_1', 'name': 'search_literature', 'arguments': '{}'}])
        self.assertEqual([e['type'] for e in events], ['text', 'text', 'note'])

    def test_an_error_inside_the_stream_is_raised(self) -> None:
        with self.assertRaises(ai_openai.Rejected):
            ai_openai._turn({'base_url': self.base + '/v1'}, {'model': 'fails', 'stream': True}, lambda e: None)


class ResumeTest(unittest.TestCase):
    """A question that stops (Stop, a dropped stream) goes on from its last step: no tool call is run twice."""

    def play(self, script: list[Any], job: Any = None,
             stop_after: int | None = None) -> tuple[list[list[str]], list[Any], Any]:
        sent = []

        def fake(cfg: dict[str, Any], body: dict[str, Any], emit: Callable[[dict[str, Any]], None],
                 check: Callable[[], None] = lambda: None) -> tuple[str, list[dict[str, Any]], str | None, dict[str, Any]]:
            sent.append([m['role'] for m in body['messages']])
            step = script.pop(0)
            if isinstance(step, Exception):
                raise step
            return step

        class Job:  # the parts of ai.Job the loop uses
            model, cfg, tools, depth, saved, gone = 'm', {}, ai.TOOLS, ai.DEPTHS['standard'], None, False

            def __init__(self) -> None:
                self.ran, self.stop_at = [], stop_after
                self.toolbox = SimpleNamespace(used=0, call=self.call)

            def call(self, name: str, args: Any) -> tuple[str, bool]:
                self.ran.append(name)
                self.gone = self.gone or self.stop_at == len(self.ran)
                return '{}', False

            def check(self) -> None:
                if self.gone:
                    raise ai.Interrupted

            history_turns = lambda self: []  # noqa: E731
            prompt = lambda self: 'q'  # noqa: E731
            phases = lambda self: ('answer',)  # noqa: E731
            add_usage = lambda self, u: None  # noqa: E731
            done = lambda self, **k: {'type': 'done', **k}  # noqa: E731

        job, events = job or Job(), []
        job.gone = False
        with mock.patch.object(ai_openai, '_turn', fake):
            try:
                ai_openai.run(cast(ai.Job, job), events.append)  # a stand-in with the parts of ai.Job the loop uses
            except ai.Interrupted:
                events.append('interrupted')
        return sent, events, job

    def test_going_on_after_a_stop_repeats_nothing(self) -> None:
        call = lambda i: {'id': f'c{i}', 'name': 'get_results', 'arguments': '{}'}  # noqa: E731
        sent, events, job = self.play([('', [call(1), call(2), call(3)], 'tool_calls', {})], stop_after=1)
        self.assertEqual((events[-1], job.ran, len(job.saved['pending']['results'])), ('interrupted', ['get_results'], 1))
        job.stop_at = None
        sent, events, job = self.play([('done', [], 'stop', {})], job=job)
        self.assertEqual(job.ran, ['get_results'] * 3)
        self.assertEqual(sent, [['system', 'user', 'assistant', 'tool', 'tool', 'tool']])
        self.assertEqual(events[-2], {'type': 'turn', 'kind': 'final', 'stop': 'stop'})

    def test_a_dropped_stream_asks_only_that_turn_again(self) -> None:
        sent, events, job = self.play([('', [{'id': 'c1', 'name': 'get_results', 'arguments': '{}'}], 'tool_calls', {}),
                                       ai.Interrupted()])
        self.assertEqual((events[-1], job.saved['turn'], job.ran), ('interrupted', 1, ['get_results']))
        sent, events, job = self.play([('done', [], 'stop', {})], job=job)
        self.assertEqual((job.ran, sent[0][-2:], events[-1]['type']), (['get_results'], ['assistant', 'tool'], 'done'))


if __name__ == '__main__':
    unittest.main()
