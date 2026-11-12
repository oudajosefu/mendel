"""Run analysis modules and cache their JSON results.

A per-genome module exposes run(genome) -> dict; a family module exposes run_family(genomes) -> dict.
Either may expose kb_step(db) to add tables to the knowledge base during `setup`.
"""
import importlib
import time
import traceback
from collections.abc import Callable, Collection
from types import ModuleType
from typing import Any

from . import core, kb

PER_GENOME = ['health', 'carrier', 'pgx', 'traits', 'haplogroups', 'ancestry', 'prs', 'roh']
FAMILY = ['family']


def _mod(name: str) -> ModuleType | None:
    """Import a feature module; a missing or broken module must not block the others."""
    try:
        return importlib.import_module(f'.{name}', __package__)
    except ModuleNotFoundError as e:
        if e.name != f'{__package__}.{name}':
            traceback.print_exc()
        return None
    except Exception:
        traceback.print_exc()
        return None


for _n in PER_GENOME + FAMILY + ['explorer']:  # explorer has KB tables but no per-genome run
    _m = _mod(_n)
    if _m and hasattr(_m, 'kb_step'):
        kb.EXTRA_STEPS.append((_n, _m.kb_step))


def _timed(fn: Callable[..., dict[str, Any]], *args: Any) -> dict[str, Any]:
    t = time.time()
    try:
        out = fn(*args)
    except Exception as e:
        traceback.print_exc()
        out = {'error': f'{type(e).__name__}: {e}'}
    out['_meta'] = {'seconds': round(time.time() - t, 1), 'at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    return out


def run_all(g: core.Genome, only: Collection[str] | None = None) -> None:
    if not only:  # partial re-runs leave the status alone (several may run at once)
        g.meta['status'] = 'analysing'
        g.save()
    for name in PER_GENOME:
        m = _mod(name)
        if m and (not only or name in only):
            print(f'[{g.name}] {name}')
            g.save_result(name, _timed(m.run, g))
    if not only:
        g.meta = core.Genome(g.id).meta  # pick up concurrent edits before saving
        g.meta['status'] = 'ready'
        g.save()


def run_family(only: Collection[str] | None = None) -> None:
    import fcntl
    import json
    (core.DATA / 'family').mkdir(parents=True, exist_ok=True)
    with open(core.DATA / 'family' / '.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # the CLI and the server may both start family runs
        gs = [g for g in core.genomes() if g.meta.get('status') == 'ready']
        for name in FAMILY:
            m = _mod(name)
            if m and (not only or name in only) and len(gs) > 1:
                print(f'[family] {name}')
                out = _timed(m.run_family, gs)
                p = core.DATA / 'family' / f'{name}.json'
                tmp = p.with_suffix('.tmp')
                tmp.write_text(json.dumps(out, separators=(',', ':')))
                tmp.replace(p)
