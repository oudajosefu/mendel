"""Bring your own AI provider: any OpenAI-compatible chat-completions API with tool calling, over the standard
library (no SDK). That covers OpenAI, Google Gemini, Mistral, OpenRouter, Groq and Together, and models on this
computer through Ollama, LM Studio, vLLM or llama.cpp. The model must support tool (function) calling; literature comes
from Mendel's own search_literature and read_article tools (Europe PMC). Prices differ by provider, so answers report
tokens rather than dollars. The key comes from data/ai/settings.json (or MENDEL_AI_API_KEY, used only for the address
in MENDEL_AI_BASE_URL) and is only ever sent to that address: redirects are refused. Plain http is allowed only for a
server on this computer.
"""
import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from http.client import HTTPResponse
from typing import Any

from . import ai

ID, LABEL = 'openai', ai.LABELS['openai']
PRESETS = [('OpenAI', 'https://api.openai.com/v1'),
           ('Google Gemini', 'https://generativelanguage.googleapis.com/v1beta/openai'),
           ('Mistral', 'https://api.mistral.ai/v1'), ('OpenRouter', 'https://openrouter.ai/api/v1'),
           ('Groq', 'https://api.groq.com/openai/v1'), ('Together', 'https://api.together.xyz/v1'),
           ('Ollama on this computer', 'http://localhost:11434/v1'), ('LM Studio on this computer', 'http://localhost:1234/v1')]
CONTEXT_LIMIT = 120_000  # prompt tokens after which the model must answer (windows vary: 8K local to 1M cloud)
LOCAL = re.compile(r'http://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?(/|$)')
LITERATURE_HOWTO = ('Gather the literature needed to interpret the evidence with search_literature (peer-reviewed '
                    'papers: PubMed / Europe PMC abstracts with PMIDs) and read_article (one paper, in full where it is '
                    'open access).')


class Rejected(Exception):
    """The provider answered with an HTTP error (or an error inside the stream)."""

    def __init__(self, code: int, body: str) -> None:
        super().__init__(f'{code}: {body[:300]}')
        self.code, self.body = code, body

    def detail(self) -> str:
        try:
            err = json.loads(self.body).get('error')
            return str(err.get('message') if isinstance(err, dict) else err)[:300]
        except (ValueError, AttributeError):
            return self.body[:300]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:  # a redirect would carry the key to another address
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


def _env(cfg: dict[str, Any]) -> str | None:
    """MENDEL_AI_API_KEY applies only to the address MENDEL_AI_BASE_URL names, never to another one."""
    base = (os.environ.get('MENDEL_AI_BASE_URL') or '').rstrip('/')
    return os.environ.get('MENDEL_AI_API_KEY') if base and cfg.get('base_url') == base else None


def _key(cfg: dict[str, Any]) -> str | None:
    return _env(cfg) or cfg.get('key')


def status(cfg: dict[str, Any]) -> dict[str, Any]:
    base, models, key = cfg.get('base_url'), cfg.get('models') or [], _key(cfg)
    problem = None if base and models else 'Set the API address and at least one model in AI settings.'
    return {'ready': not problem, 'problem': problem, 'base_url': base,
            'key': {'source': 'environment' if _env(cfg) else 'saved' if key else None,
                    'hint': ai.hint(key)},
            'models': [{'id': x, 'label': x, 'note': ''} for x in models], 'default_model': models[0] if models else None,
            'priced': False, 'web_search': False, 'presets': [{'label': a, 'base_url': b} for a, b in PRESETS]}


def _base(url: str | None) -> str:
    base = (url or '').strip().rstrip('/')
    if not re.fullmatch(r'https?://[\w.-]+(:\d{1,5})?(/[\w./~%-]*)?', base):
        raise ValueError('Give the API address, e.g. https://api.openai.com/v1')
    if base.startswith('http://') and not LOCAL.match(base):
        raise ValueError('Use https:// for a remote API: plain http is only allowed for a server on this computer.')
    return base


def configure(cfg: dict[str, Any], body: dict[str, Any]) -> tuple[dict[str, Any], str]:
    base = _base(body.get('base_url') or cfg.get('base_url'))
    key = (body.get('key') or '').strip() or (cfg.get('key') if base == cfg.get('base_url') else None)  # never re-send a key elsewhere
    models = body.get('models', cfg.get('models') or [])
    if isinstance(models, str):
        models = [m.strip() for m in models.split(',') if m.strip()]
    if not models or len(models) > 20 or not all(isinstance(m, str) and re.fullmatch(r'[\w.:/@+-]{1,120}', m) for m in models):
        raise ValueError("Name at least one model by the provider's model id (comma-separated), e.g. gpt-5 or llama3.3")
    new = {'base_url': base, 'key': key, 'models': models}
    try:
        offered = list_models(new)
        missing = [m for m in models if offered and m not in offered]
        note = 'Connected.' + (f" The provider does not list {', '.join(missing)}; check the spelling." if missing else '')
    except Rejected as e:
        if e.code in (401, 403):
            raise ValueError(f'The provider did not accept the key: {e.detail()}') from None
        note = f'Saved; the provider answered the check with {e.code}: {e.detail()}'
    except (OSError, ValueError) as e:
        note = f'Saved, but {base} could not be reached ({type(e).__name__}).'
    return new, note


def list_models(cfg: dict[str, Any], base_url: str = '') -> list[str]:
    """Model ids the endpoint offers. A different address than the saved one gets no key."""
    base = _base(base_url) if base_url else cfg.get('base_url')
    use = cfg if base == cfg.get('base_url') else {'base_url': base}
    with _request(use, '/models', timeout=15) as r:
        data = json.loads(r.read())
    return sorted(x.get('id') for x in data.get('data') or [] if isinstance(x, dict) and x.get('id'))


def _request(cfg: dict[str, Any], path: str, body: dict[str, Any] | None = None, timeout: float = 600) -> HTTPResponse:
    headers = {'Content-Type': 'application/json', 'User-Agent': ai.UA,
               'Accept': 'text/event-stream' if body and body.get('stream') else 'application/json'}
    if _key(cfg):
        headers['Authorization'] = f'Bearer {_key(cfg)}'
    req = urllib.request.Request(cfg['base_url'] + path, headers=headers, method='GET' if body is None else 'POST',
                                 data=None if body is None else json.dumps(body).encode())
    try:
        return OPENER.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise Rejected(e.code, e.read().decode('utf-8', 'replace')) from None


def _turn(cfg: dict[str, Any], body: dict[str, Any], emit: Callable[[dict[str, Any]], None],
          check: Callable[[], None] = lambda: None) -> tuple[str, list[dict[str, Any]], str | None, dict[str, Any]]:
    """One streamed chat completion -> (text, tool calls, finish reason, usage). check() raises ai.Interrupted once the
    viewer has gone: closing the stream ends the generation there."""
    text, calls, finish, usage = [], {}, None, {}
    with _request(cfg, '/chat/completions', body) as r:
        for raw in r:
            check()
            line = raw.decode('utf-8', 'replace').strip()
            if not line.startswith('data:'):
                continue
            data = line[5:].strip()
            if data == '[DONE]':
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if chunk.get('error'):
                raise Rejected(200, json.dumps(chunk))
            usage = chunk.get('usage') or usage
            for ch in chunk.get('choices') or []:
                delta = ch.get('delta') or {}
                if delta.get('content'):
                    text.append(delta['content'])
                    emit({'type': 'text', 'text': delta['content']})
                note = delta.get('reasoning_content') or delta.get('reasoning')  # DeepSeek / OpenRouter style
                if isinstance(note, str) and note:
                    emit({'type': 'note', 'text': note})
                for tc in delta.get('tool_calls') or []:
                    x = calls.setdefault(tc.get('index', len(calls)), {'id': None, 'name': '', 'arguments': ''})
                    f = tc.get('function') or {}
                    x['id'] = tc.get('id') or x['id']
                    x['name'] = x['name'] or f.get('name') or ''
                    x['arguments'] += f.get('arguments') or ''
                finish = ch.get('finish_reason') or finish
    for i, c in calls.items():
        c['id'] = c['id'] or f'call_{i}'
    return ''.join(text), [calls[i] for i in sorted(calls)], finish, usage


def reason(e: Exception) -> str:
    if isinstance(e, Rejected):
        if e.code in (401, 403):
            return f'The AI provider did not accept the API key or this model: {e.detail()}'
        if e.code == 404:
            return f'The provider has no such model or address: {e.detail()}'
        if e.code == 429:
            return 'The provider is limiting requests (or the account is out of credit). Wait and try again.'
        if e.code >= 500:
            return 'The AI provider had a problem. Try again in a minute.'
        return f'The AI provider rejected the request ({e.code}): {e.detail()}'
    if isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError)):
        return "Mendel couldn't reach the AI provider. Check the address in AI settings (and that a local server is running)."
    return f'Something went wrong while answering ({type(e).__name__}); see the server log.'


def run(job: ai.Job, emit: Callable[[dict[str, Any]], None]) -> None:
    d, cfg = job.depth, job.cfg
    tools = [{'type': 'function', 'function': {'name': t['name'], 'description': t['description'],
                                               'parameters': t['parameters']}} for t in job.tools]
    # The loop's state lives on the job, so a question that stopped (an error, a dropped connection, Stop) can go on
    # from its last completed step with everything it found (ai.resume): a turn joins the transcript with its results.
    s: dict[str, Any] | None = job.saved
    if s is None:
        messages = [{'role': 'system', 'content': ai.system(LITERATURE_HOWTO)}]
        for q, a in job.history_turns():
            messages += [{'role': 'user', 'content': q}, {'role': 'assistant', 'content': a}]
        messages.append({'role': 'user', 'content': job.prompt()})
        # usage_opt: stream_options.include_usage, which older local servers reject
        s = job.saved = {'messages': messages, 'phase': 0, 'turn': 0, 'review': False, 'pending': None, 'usage_opt': True}
    messages, full, phases = s['messages'], False, job.phases()
    if s['pending']:  # stopped during a turn's tool calls: the rest of them first
        _calls(job, s)
    while s['phase'] < len(phases):
        if phases[s['phase']] == 'review' and not s['review']:
            if full:  # no room left for a second pass: say so
                emit({'type': 'phase', 'phase': 'review_skipped',
                      'reason': 'The review pass was skipped: the context limit for this depth was reached.'})
                break
            messages.append({'role': 'user', 'content': ai.REVIEW})
            s['review'] = True
            emit({'type': 'phase', 'phase': 'review'})
        while s['turn'] < d['turns']:
            job.check()  # the viewer has gone: stop before the next request
            last = s['turn'] == d['turns'] - 1 or job.toolbox.used >= d['tools'] or full
            body = {'model': job.model, 'messages': messages, 'tools': tools, 'tool_choice': 'none' if last else 'auto',
                    'stream': True, **({'stream_options': {'include_usage': True}} if s['usage_opt'] else {})}
            try:
                text, calls, finish, usage = _turn(cfg, body, emit, job.check)
            except Rejected as e:
                if s['usage_opt'] and e.code == 400 and 'stream_options' in e.body:
                    s['usage_opt'] = False
                    continue
                raise
            s['turn'] += 1
            job.add_usage({'input': usage.get('prompt_tokens', 0), 'output': usage.get('completion_tokens', 0)})
            full = (usage.get('prompt_tokens') or 0) > CONTEXT_LIMIT
            if finish == 'content_filter':
                emit({'type': 'refusal', 'reason': "The provider's safety filter stopped this answer. Try rephrasing."})
                return emit(job.done(model=job.model))
            if calls:
                emit({'type': 'turn', 'kind': 'tools'})
                s['pending'] = {'assistant': {'role': 'assistant', 'content': text or None, 'tool_calls': [
                    {'id': c['id'], 'type': 'function', 'function': {'name': c['name'], 'arguments': c['arguments'] or '{}'}}
                    for c in calls]}, 'calls': calls, 'results': []}
                _calls(job, s)
                continue
            messages.append({'role': 'assistant', 'content': text})
            emit({'type': 'turn', 'kind': 'final', 'stop': finish})
            break
        else:
            emit({'type': 'turn', 'kind': 'final', 'stop': 'turn_limit'})
        s['phase'] += 1
        s['turn'] = 0
    emit(job.done(model=job.model))


def _calls(job: ai.Job, s: dict[str, Any]) -> None:
    """A turn's tool calls, from where an interruption left them; then the turn and all its results join the
    transcript together."""
    p = s['pending']
    for c in p['calls'][len(p['results']):]:
        job.check()  # Stop between calls: the results so far are kept for resume
        try:
            args = json.loads(c['arguments'] or '{}')
        except ValueError:  # cut off or malformed: the toolbox answers with INVALID_INPUT
            args = c['arguments']
        out, _ = job.toolbox.call(c['name'], args)
        p['results'].append({'role': 'tool', 'tool_call_id': c['id'], 'content': out})
    s['messages'] += [p['assistant'], *p['results']]
    s['pending'] = None
