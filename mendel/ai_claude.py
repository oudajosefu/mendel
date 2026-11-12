"""Claude through Anthropic's API, on the user's own key, with the official SDK (`anthropic`, the AI feature's one
optional dependency: `uv run --extra claude mendel serve`). Beyond Mendel's shared tools (mendel/ai.py),
Claude gets Anthropic's server-side web search and web fetch, limited to scholarly and clinical sites, for guidelines
and curated resources; effort levels per depth; progress notes between tool calls; and server-side refusal fallbacks.
The key comes from ANTHROPIC_API_KEY, else from data/ai/settings.json (saved from the AI settings), else the SDK's own
credential chain (ANTHROPIC_AUTH_TOKEN, an `ant auth login` profile). ANTHROPIC_BASE_URL is honoured (a gateway or proxy).
"""
import os
import re
import time
from collections.abc import Callable
from typing import Any, cast

import anthropic
from anthropic.types.beta import BetaContentBlock, BetaMessage, BetaMessageParam

try:  # the SDK's HTTP library: a connection that drops mid-answer surfaces as its error
    from httpx2 import TransportError
except ImportError:  # older SDKs
    from httpx import TransportError  # ty: ignore[import-not-found]  # not installed alongside a current SDK

from . import ai

ID, LABEL = 'anthropic', ai.LABELS['anthropic']
NEW_WEB, OLD_WEB = ('web_search_20260209', 'web_fetch_20260209'), ('web_search_20250305', 'web_fetch_20250910')
FALLBACK_BETA, UPDATES_BETA = 'server-side-fallback-2026-07-01', 'thinking-display-updates-2026-08-18'
# $ per million tokens: (input, output, cache read); 5-minute cache writes cost 1.25 x input. Haiku 5.5 bills 5x both
# rates when a prompt exceeds 100K tokens. Web search: $10 per 1,000 searches.
MODELS: dict[str, dict[str, Any]] = {
    'claude-opus-5-5': dict(label='Opus 5.5', note='Recommended: the most accurate per dollar', price=(4, 20, 0.20),
                            web=NEW_WEB, display='updates', fallback=True),
    'claude-sonnet-5-5': dict(label='Sonnet 5.5', note='Faster, about half the price of Opus', price=(2, 10, 0.20),
                              web=NEW_WEB, display='summarized', fallback=True),
    'claude-haiku-5-5': dict(label='Haiku 5.5', note='Fastest and cheapest; fine for simple look-ups', price=(0.10, 0.50, 0.01),
                             web=OLD_WEB, display='summarized', fallback=False),
    'claude-fable-5-1': dict(label='Fable 5.1', note="Anthropic's most capable model, 2.5x the price of Opus; needs 30-day "
                                                     'data retention on your API organization', price=(10, 50, 0.25),
                             web=NEW_WEB, display='updates', fallback=True),
}
DEFAULT = 'claude-opus-5-5'
FALLBACK_PRICES = {'claude-opus-4-8': (5, 25, 0.50), 'claude-opus-5': (5, 25, 0.50)}  # where Anthropic's fallbacks go
SEARCH_COST = 0.01
CONTEXT_LIMIT = 600_000  # prompt tokens (of 1M) after which the model must answer: results and output still need room
TRANSIENT = {'overloaded_error', 'api_error'}
# Where web search and fetch may go: literature databases, clinical and genetics resources, guideline bodies and
# journals (subdomains included). ponytail: a fixed list; make it a setting if users need other sources.
LITERATURE = ['nih.gov', 'medlineplus.gov', 'genome.gov', 'cdc.gov', 'fda.gov', 'europepmc.org', 'ebi.ac.uk',
              'ensembl.org', 'uniprot.org', 'clinicalgenome.org', 'thegencc.org', 'omim.org', 'orpha.net',
              'broadinstitute.org', 'cpicpgx.org', 'pharmgkb.org', 'clinpgx.org', 'pharmvar.org', 'pgscatalog.org',
              'gtexportal.org', 'acmg.net', 'gimjournal.org', 'nsgc.org', 'who.int', 'nice.org.uk', 'nature.com',
              'science.org', 'cell.com', 'thelancet.com', 'nejm.org', 'jamanetwork.com', 'bmj.com', 'oup.com',
              'wiley.com', 'springer.com', 'sciencedirect.com', 'frontiersin.org', 'plos.org', 'mdpi.com',
              'biomedcentral.com', 'pnas.org', 'ahajournals.org', 'aacrjournals.org', 'ashpublications.org',
              'karger.com', 'tandfonline.com', 'sagepub.com', 'biorxiv.org', 'medrxiv.org', 'annualreviews.org',
              'elifesciences.org', 'cshlp.org']
LITERATURE_HOWTO = ('Gather the literature needed to interpret the evidence: search_literature for peer-reviewed papers '
                    '(PubMed / Europe PMC abstracts with PMIDs) and read_article to read a paper; web_search and '
                    'web_fetch for guidelines and curated resources (GeneReviews, ClinGen, CPIC, MedlinePlus, OMIM, '
                    'journal pages). Both are limited to scholarly and clinical sites.')


def _key(cfg: dict[str, Any]) -> str | None:
    return os.environ.get('ANTHROPIC_API_KEY') or cfg.get('key')


def _client(cfg: dict[str, Any]) -> anthropic.Anthropic:
    key = _key(cfg)
    return anthropic.Anthropic(api_key=key, max_retries=3) if key else anthropic.Anthropic(max_retries=3)


def status(cfg: dict[str, Any]) -> dict[str, Any]:
    key = _key(cfg)
    chain = bool(os.environ.get('ANTHROPIC_AUTH_TOKEN'))
    return {'ready': bool(key or chain), 'problem': None if key or chain else 'Add your Anthropic API key in AI settings.',
            'key': {'source': 'environment' if os.environ.get('ANTHROPIC_API_KEY') else 'saved' if key else
                    'token' if chain else None, 'hint': ai.hint(key)},
            'models': [{'id': k, 'label': v['label'], 'note': v['note']} for k, v in MODELS.items()],
            'default_model': DEFAULT, 'priced': True, 'sdk': anthropic.__version__, 'web_search': True}


def configure(cfg: dict[str, Any], body: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    key = (body.get('key') or '').strip()
    if not key:
        if not _key(cfg):
            raise ValueError('Paste your Anthropic API key (Claude Console → API keys).')
        return cfg, None
    if not re.fullmatch(r'sk-ant-[\w-]{20,400}', key):
        raise ValueError("That doesn't look like an Anthropic API key (they start with sk-ant-).")
    try:
        anthropic.Anthropic(api_key=key, max_retries=1).models.list(limit=1)
        note = 'Key checked with Anthropic and saved.'
    except anthropic.AuthenticationError:
        raise ValueError('Anthropic did not accept this API key.') from None
    except anthropic.APIConnectionError:
        note = 'Saved, but Anthropic could not be reached to check the key.'
    except anthropic.APIStatusError as e:
        note = f'Saved; Anthropic answered the check with: {_msg(e)}'
    cfg['key'] = key
    if os.environ.get('ANTHROPIC_API_KEY'):
        note += ' Note: ANTHROPIC_API_KEY is set in the environment and takes precedence.'
    return cfg, note


def _msg(e: Exception) -> str:
    """The error's message, including the API's own message from the body when there is one."""
    body = getattr(e, 'body', None)
    inner = (body.get('error') or {}).get('message') if isinstance(body, dict) and isinstance(body.get('error'), dict) else None
    return ' '.join(dict.fromkeys(filter(None, [str(getattr(e, 'message', e)), inner])))[:300]


def _kind(e: Exception) -> str | None:
    """The API's error type: an error event mid-stream arrives with the stream's own HTTP status (200)."""
    b = getattr(e, 'body', None)
    b = b.get('error') if isinstance(b, dict) and isinstance(b.get('error'), dict) else b
    return b.get('type') if isinstance(b, dict) else None


def _retry(e: Exception) -> bool:
    """A failure worth retrying the same turn for: the SDK already retried errors before the stream started, but
    not an overload or server error reported mid-stream, nor a connection that dropped mid-stream."""
    return isinstance(e, TransportError) or (isinstance(e, anthropic.APIStatusError) and e.status_code == 200
                                             and _kind(e) in TRANSIENT)


def reason(e: Exception) -> str:
    """What a failed API call means for the person asking."""
    if isinstance(e, (anthropic.APIConnectionError, TransportError)):
        return "Mendel lost the connection to Anthropic's API. Check the internet connection and try again."
    if isinstance(e, anthropic.AuthenticationError):
        return 'Anthropic did not accept the API key. Check it in AI settings.'
    if isinstance(e, anthropic.RateLimitError) or _kind(e) == 'rate_limit_error':
        return 'Your API account hit a rate limit. Wait a minute and try again, or choose a lower depth.'
    if isinstance(e, anthropic.APIStatusError):
        m, k = _msg(e), _kind(e)
        if e.status_code == 529 or k == 'overloaded_error':
            return 'Claude is overloaded right now. Try again in a minute.'
        if e.status_code >= 500 or k == 'api_error':
            return "Claude ran into a problem on Anthropic's side. Try again in a minute."
        if 'credit balance' in m.lower():
            return 'Your Anthropic API credit has run out (or billing is not set up). Add credit in the Claude Console.'
        if 'retention' in m.lower():
            return ('Fable 5.1 needs 30-day data retention on your API organization (Claude Console settings). Choose '
                    'another model or change that setting.')
        return f'Anthropic rejected the request ({e.status_code}): {m}'
    return f'Something went wrong while answering ({type(e).__name__}); see the server log.'


def _tools(model: str, d: dict[str, Any], tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    search, fetch = MODELS[model]['web']
    return ([{'name': t['name'], 'description': t['description'], 'input_schema': t['parameters'],
              'eager_input_streaming': True} for t in tools] +  # inputs are validated by ai.Toolbox
            [{'type': search, 'name': 'web_search', 'max_uses': d['searches'], 'allowed_domains': LITERATURE},
             {'type': fetch, 'name': 'web_fetch', 'max_uses': d['fetches'], 'allowed_domains': LITERATURE,
              'max_content_tokens': 40000}])


def _usage(model: str, msg: BetaMessage) -> tuple[dict[str, float], int]:
    """(token counts and estimated $ for one request, the size of its last prompt). Every sampling attempt is priced at
    its own model's rates: a declined attempt before a fallback is billed too."""
    u, st = msg.usage, msg.usage.server_tool_use
    n = {'input': 0, 'output': 0, 'cache_read': 0, 'cache_write': 0, 'cost': 0.0,
         'searches': (getattr(st, 'web_search_requests', 0) or 0) if st else 0,
         'fetches': (getattr(st, 'web_fetch_requests', 0) or 0) if st else 0}
    parts = [x for x in (u.iterations or []) if getattr(x, 'type', '') in ('message', 'fallback_message')] or [u]
    for x in parts:
        m = getattr(x, 'model', None) or model
        inp, out, read = (MODELS.get(m) or {}).get('price') or FALLBACK_PRICES.get(m) or MODELS[model]['price']
        i, o = x.input_tokens or 0, x.output_tokens or 0
        r, w = x.cache_read_input_tokens or 0, x.cache_creation_input_tokens or 0
        k = 5 if m == 'claude-haiku-5-5' and i + r + w > 100_000 else 1
        n['cost'] += k * (i * inp + w * inp * 1.25 + r * read + o * out) / 1e6
        n.update(input=n['input'] + i, output=n['output'] + o, cache_read=n['cache_read'] + r, cache_write=n['cache_write'] + w)
    n['cost'] += n['searches'] * SEARCH_COST
    last = parts[-1]
    return n, (last.input_tokens or 0) + (last.cache_read_input_tokens or 0) + (last.cache_creation_input_tokens or 0)


def _echo(content: list[BetaContentBlock]) -> tuple[list[BetaContentBlock], list[BetaContentBlock]]:
    """(what to send back, the part that is live). After a mid-answer switch to a fallback model, the declined
    model's thinking, tool calls and unanswered server tool calls before the switch are left out, and its tool calls
    are not run (a refusal can cut a tool input short)."""
    cut = max((i for i, b in enumerate(content) if b.type == 'fallback'), default=None)
    if cut is None:
        return content, content
    answered = {getattr(b, 'tool_use_id', None) for b in content[:cut]}
    before = [b for b in content[:cut] if b.type not in ('thinking', 'redacted_thinking', 'tool_use')
              and not (b.type == 'server_tool_use' and b.id not in answered)]
    return before + content[cut:], content[cut:]


def _at(o: Any, *path: str) -> Any:
    for p in path:
        o = o.get(p) if isinstance(o, dict) else getattr(o, p, None)
        if o is None:
            return None
    return o


def _turn(client: anthropic.Anthropic, params: dict[str, Any], messages: list[BetaMessageParam],
          emit: Callable[[dict[str, Any]], None], check: Callable[[], None] = lambda: None) -> BetaMessage:
    """One streamed request: forward text, progress notes, web searches, sources and citations; return the message.
    check() raises ai.Interrupted once the viewer has gone: leaving the stream ends the generation, and its cost, there."""
    with client.beta.messages.stream(messages=messages, **params) as stream:
        for ev in stream:
            check()
            if ev.type == 'text':
                emit({'type': 'text', 'text': ev.text})
            elif ev.type == 'thinking' and ev.thinking:  # progress updates (Opus / Fable) or thinking summaries
                emit({'type': 'note', 'text': ev.thinking})
            elif ev.type == 'content_block_start' and ev.content_block.type == 'thinking':
                emit({'type': 'note_start'})
            elif ev.type == 'content_block_stop':
                b: Any = ev.content_block  # duck-typed below: getattr and _at check which fields a block has
                if b.type == 'server_tool_use':
                    emit({'type': 'web', 'name': b.name, 'input': b.input if isinstance(b.input, dict) else {}})
                elif b.type == 'web_search_tool_result' and isinstance(b.content, list):
                    emit({'type': 'sources', 'kind': 'search',
                          'items': [{'url': r.url, 'title': r.title} for r in b.content if getattr(r, 'url', None)]})
                elif b.type == 'web_fetch_tool_result' and _at(b, 'content', 'url'):
                    emit({'type': 'sources', 'kind': 'read',
                          'items': [{'url': b.content.url, 'title': _at(b, 'content', 'content', 'title') or b.content.url}]})
                elif b.type == 'text' and getattr(b, 'citations', None):
                    refs = [{'url': c.url, 'title': c.title} for c in b.citations if getattr(c, 'url', None)]
                    if refs:
                        emit({'type': 'cite', 'refs': refs})
        return stream.get_final_message()


def run(job: ai.Job, emit: Callable[[dict[str, Any]], None]) -> None:
    m, d = MODELS[job.model], job.depth
    client = _client(job.cfg)
    betas = [b for b, on in ((FALLBACK_BETA, m['fallback']), (UPDATES_BETA, m['display'] == 'updates')) if on]
    params = dict(model=job.model, max_tokens=d['max_tokens'], tools=_tools(job.model, d, job.tools),
                  system=[{'type': 'text', 'text': ai.system(LITERATURE_HOWTO)}],
                  thinking={'type': 'adaptive', 'display': m['display']}, output_config={'effort': d['effort']},
                  cache_control={'type': 'ephemeral'}, **({'betas': betas} if betas else {}),
                  **({'fallbacks': 'default'} if m['fallback'] else {}))
    # The loop's state lives on the job, so a question that stopped (an error, a dropped connection, Stop) can go on
    # from its last completed step with everything it found (ai.resume): a turn joins the transcript with its results.
    s: dict[str, Any] | None = job.saved
    if s is None:
        messages = [x for q, a in job.history_turns() for x in ({'role': 'user', 'content': q}, {'role': 'assistant', 'content': a})]
        messages.append({'role': 'user', 'content': job.prompt()})
        s = job.saved = {'messages': messages, 'phase': 0, 'turn': 0, 'paused': False, 'review': False, 'fell_back': False,
                         'model': None, 'pending': None}
    messages, full, phases = s['messages'], False, job.phases()
    if s['pending']:  # stopped during a turn's tool calls: the rest of them first
        _calls(job, s)
    while s['phase'] < len(phases):
        if phases[s['phase']] == 'review' and not s['review']:
            if job.over_budget() or full:  # no budget or room left for a second pass: say so
                emit({'type': 'phase', 'phase': 'review_skipped', 'reason': 'The review pass was skipped: the '
                      + ('cost cap' if job.over_budget() else 'context limit') + ' for this depth was reached.'})
                break
            messages.append({'role': 'user', 'content': ai.REVIEW})
            s['review'] = True
            emit({'type': 'phase', 'phase': 'review'})
        bad_json = retries = 0
        answered = False
        while s['turn'] < d['turns']:
            job.check()  # the viewer has gone: stop before the next request
            # a paused turn ends in a server tool that must still run, so it is never forced to answer
            last = not s['paused'] and (s['turn'] == d['turns'] - 1 or job.toolbox.used >= d['tools'] or job.over_budget() or full)
            try:
                msg = _turn(client, {**params, **({'tool_choice': {'type': 'none'}} if last else {})}, messages, emit, job.check)
            except ValueError:  # a streamed tool input the SDK could not parse at all: no tool_use id to answer
                bad_json += 1
                if bad_json > 2:
                    raise
                emit({'type': 'turn', 'kind': 'retry'})
                continue
            except Exception as e:  # an overload or dropped connection mid-answer: retry the same turn
                if not _retry(e) or retries >= 2:
                    raise
                retries += 1
                emit({'type': 'turn', 'kind': 'retry'})
                time.sleep(5 * retries)
                continue  # a retry is not a turn
            s['turn'] += 1
            usage, prompt = _usage(job.model, msg)
            job.add_usage(usage)
            full = prompt > CONTEXT_LIMIT
            s['fell_back'] |= any(getattr(x, 'type', None) == 'fallback_message' for x in (msg.usage.iterations or []))
            s['model'] = msg.model
            echo, live = _echo(msg.content)
            if msg.stop_reason == 'max_tokens':  # a server tool call cut off at the limit never ran: don't send it back
                done = {getattr(b, 'tool_use_id', None) for b in echo}
                while echo and echo[-1].type == 'server_tool_use' and echo[-1].id not in done:
                    echo = echo[:-1]
            s['paused'] = msg.stop_reason == 'pause_turn'
            if msg.stop_reason == 'refusal':
                cat = _at(msg, 'stop_details', 'category')
                emit({'type': 'refusal', 'category': cat,
                      'reason': 'Claude declined to answer this' + (f' (safety category: {cat})' if cat else '') + '. '
                                + ('Try rephrasing the question.' if m['fallback'] else
                                   'Haiku 5.5 has no fallback model: try Opus 5.5 or Sonnet 5.5, or rephrase.')})
                return emit(job.done(model=msg.model, fallback=s['fell_back']))
            calls = [b for b in live if b.type == 'tool_use']
            if s['paused'] or calls:
                emit({'type': 'turn', 'kind': 'tools'})
            if s['paused']:  # the server-side search loop paused: send the turn back as it is
                messages.append({'role': 'assistant', 'content': echo})
                continue
            if calls:  # a call cut off at max_tokens parses as a valid partial object: answered, never run
                cut = [{'type': 'tool_result', 'tool_use_id': b.id, 'is_error': True,
                        'content': 'This call was cut off at the output length limit, so it was not run. Call it again '
                                   'with shorter input, or write the answer now.'} for b in calls] if msg.stop_reason == 'max_tokens' else []
                s['pending'] = {'echo': echo, 'calls': calls, 'results': cut}
                _calls(job, s)
                continue
            messages.append({'role': 'assistant', 'content': echo})
            emit({'type': 'turn', 'kind': 'final', 'stop': msg.stop_reason})
            answered = True
            break
        if not answered:
            emit({'type': 'turn', 'kind': 'final', 'stop': 'turn_limit'})
        s['phase'] += 1
        s['turn'], s['paused'] = 0, False
    emit(job.done(model=s['model'] or job.model, fallback=s['fell_back']))


def _calls(job: ai.Job, s: dict[str, Any]) -> None:
    """A turn's tool calls, from where an interruption left them; then the turn and all its results join the
    transcript together (only tool results: a pending server tool resumes)."""
    p = s['pending']
    for b in p['calls'][len(p['results']):]:
        job.check()  # Stop between calls: the results so far are kept for resume
        text, err = job.toolbox.call(b.name, b.input)
        p['results'].append({'type': 'tool_result', 'tool_use_id': b.id, 'content': text, **({'is_error': True} if err else {})})
    s['messages'] += [{'role': 'assistant', 'content': p['echo']}, {'role': 'user', 'content': p['results']}]
    s['pending'] = None


if __name__ == '__main__':
    # self-check of the agent loop's edge cases against a scripted model (python3 -B -m mendel.ai_claude)
    import httpx2
    from types import SimpleNamespace as N
    B = lambda t, **k: N(type=t, **k)  # noqa: E731
    U = lambda **k: N(input_tokens=100, output_tokens=10, cache_read_input_tokens=0, cache_creation_input_tokens=0,  # noqa: E731
                      server_tool_use=None, iterations=None) if not k else N(**k)
    M = lambda stop, *content: N(content=list(content), stop_reason=stop, usage=U(), model=DEFAULT, stop_details=None)  # noqa: E731
    overload = anthropic.APIStatusError('o', response=httpx2.Response(200, request=httpx2.Request('POST', 'https://x')),
                                        body={'type': 'error', 'error': {'type': 'overloaded_error', 'message': 'Overloaded'}})

    def play(script: list[Any], depth: str = 'standard', job: Any = None, stop_after: int | None = None,
             **over: Any) -> tuple[list[dict[str, Any]], list[Any], Any]:
        """The loop on a scripted model (job: go on with a stopped one; stop_after: the viewer leaves after that many
        tool calls) -> (each request's params with the roles it sent, events, the job)."""
        calls, events = [], []

        def fake(client: anthropic.Anthropic, params: dict[str, Any], messages: list[BetaMessageParam],
                 emit: Callable[[dict[str, Any]], None], check: Callable[[], None] = lambda: None) -> BetaMessage:
            calls.append({**params, 'sent': [x['role'] for x in messages]})
            step = script.pop(0)
            if isinstance(step, Exception):
                raise step
            return step

        class Job:  # the parts of ai.Job the loop uses
            model, cfg, tools = DEFAULT, {'key': 'sk-ant-test'}, ai.TOOLS
            depth_ = dict(ai.DEPTHS[depth], **over)
            emit = events.append
            saved, gone = None, False
            def __init__(self) -> None:
                self.depth, self.usage, self.ran, self.stop_at = self.depth_, {'cost': 0.0}, [], stop_after
                self.toolbox = N(used=0, call=self.call)
            def call(self, name: str, args: Any) -> tuple[str, bool]:
                self.ran.append(name)
                self.gone = self.gone or self.stop_at == len(self.ran)
                return '{}', False
            def check(self) -> None:
                if self.gone:
                    raise ai.Interrupted
            def history_turns(self) -> list[tuple[str, str]]: return []
            def prompt(self) -> str: return 'q'
            def phases(self) -> tuple[str, ...]: return ('answer', 'review') if self.depth['review'] else ('answer',)
            def add_usage(self, u: dict[str, Any]) -> None: self.usage['cost'] += u['cost']
            def over_budget(self) -> bool: return self.usage['cost'] >= self.depth['cap']
            def done(self, **k: Any) -> dict[str, Any]: return {'type': 'done', **k}
        global _turn, time
        real, sleep = _turn, time.sleep
        _turn, time.sleep = fake, lambda s: None  # ty: ignore[invalid-assignment]  # stand-ins for the self-check
        job = job or Job()
        job.gone = False
        try:
            run(cast(ai.Job, job), events.append)  # a stand-in with the parts of ai.Job the loop uses
        except ai.Interrupted:
            events.append('interrupted')
        finally:
            _turn, time.sleep = real, sleep
        return calls, events, job

    # a paused server tool on the last turn is never forced to answer
    calls, ev, _ = play([M('pause_turn', B('server_tool_use', id='s1')), M('end_turn', B('text', text='a', citations=None))], turns=1)
    assert len(calls) == 1 and ev[-2] == {'type': 'turn', 'kind': 'final', 'stop': 'turn_limit'}
    calls, ev, _ = play([M('pause_turn', B('server_tool_use', id='s1')), M('end_turn', B('text', text='a', citations=None))], turns=2)
    assert 'tool_choice' not in calls[1], 'a paused turn was forced to answer'
    # a mid-stream overload is retried and does not use up a turn
    calls, ev, _ = play([overload, M('end_turn', B('text', text='a', citations=None))], turns=1)
    assert {'type': 'turn', 'kind': 'retry'} in ev and ev[-2]['stop'] == 'end_turn'
    # a client tool call cut off at max_tokens is answered with an error, not run, and the loop goes on
    calls, ev, _ = play([M('max_tokens', B('tool_use', id='t1', name='get_results', input={})), M('end_turn', B('text', text='a', citations=None))])
    assert ev[-2]['stop'] == 'end_turn' and len(calls) == 2
    # Expert's review is skipped, and says so, once the cost cap is reached
    calls, ev, _ = play([M('end_turn', B('text', text='a', citations=None))], depth='expert', cap=0)
    assert any(e.get('phase') == 'review_skipped' for e in ev) and len(calls) == 1
    # Stop during a turn's tool calls keeps the results so far: going on runs only the rest, then asks the model
    T = lambda i: B('tool_use', id=f't{i}', name='get_results', input={})  # noqa: E731
    calls, ev, job = play([M('tool_use', T(1), T(2), T(3))], stop_after=1)
    assert ev[-1] == 'interrupted' and job.ran == ['get_results'] and len(job.saved['pending']['results']) == 1
    job.stop_at = None
    calls, ev, job = play([M('end_turn', B('text', text='a', citations=None))], job=job)
    assert job.ran == ['get_results'] * 3, 'tool calls repeated or skipped when going on'
    assert calls[0]['sent'] == ['user', 'assistant', 'user'] and ev[-2]['stop'] == 'end_turn'
    # a stream dropped mid-turn: only that turn is asked again, with the transcript before it
    calls, ev, job = play([M('tool_use', T(1)), ai.Interrupted()])
    assert ev[-1] == 'interrupted' and job.saved['turn'] == 1 and job.saved['pending'] is None
    calls, ev, job = play([M('end_turn', B('text', text='a', citations=None))], job=job)
    assert job.ran == ['get_results'] and calls[0]['sent'] == ['user', 'assistant', 'user'] and ev[-1]['type'] == 'done'
    # Expert stopped in its review pass goes on with the review: the review request is not added twice
    calls, ev, job = play([M('end_turn', B('text', text='draft', citations=None)), ai.Interrupted()], depth='expert')
    assert ev[-1] == 'interrupted' and job.saved['phase'] == 1 and job.saved['review']
    calls, ev, job = play([M('end_turn', B('text', text='final', citations=None))], job=job)
    assert calls[0]['sent'] == ['user', 'assistant', 'user'] and [e.get('phase') for e in ev].count('review') == 0
    # after a mid-answer fallback, only the live part's tool calls run and the rest is echoed per the rules
    echo, live = _echo(cast(list[BetaContentBlock], [B('thinking'), B('tool_use', id='t0'), B('fallback'),
                                                     B('tool_use', id='t1')]))
    assert [b.type for b in echo] == ['fallback', 'tool_use'] and [b.id for b in live if b.type == 'tool_use'] == ['t1']
    # every attempt is priced at its own model's rates
    its = [N(type='message', model='claude-fable-5-1', input_tokens=1000, output_tokens=0, cache_read_input_tokens=0,
             cache_creation_input_tokens=0), N(type='fallback_message', model='claude-opus-4-8', input_tokens=1000,
                                                output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0)]
    n, _ = _usage('claude-fable-5-1', cast(BetaMessage, N(usage=U(
        input_tokens=1000, output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0,
        server_tool_use=None, iterations=its))))
    assert abs(n['cost'] - (1000 * 10 + 1000 * 5) / 1e6) < 1e-12
    assert reason(overload).startswith('Claude is overloaded') and _retry(overload)
    print('PASS agent loop: pause, retry, cut-off tools, review skip, going on after a stop, fallback echo, pricing')
