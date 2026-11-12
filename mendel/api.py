"""Feature routes. Each feature module registers its own routes with @server.route on import."""
import importlib
import json
from typing import Any

from . import core
from .server import Handler, route

for _name in ('explorer', 'chromosomes', 'couple', 'family_api', 'settings', 'ai'):
    try:
        importlib.import_module(f'.{_name}', __package__)
    except ModuleNotFoundError as e:
        if e.name != f'{__package__}.{_name}':
            raise


@route('GET', '/api/family')
def family(h: Handler) -> Any:
    try:
        return json.loads((core.DATA / 'family' / 'family.json').read_text())
    except (FileNotFoundError, ValueError):  # not run yet, or removed/half-written by a family run right now
        raise KeyError('family analysis has not been run yet (needs two or more genomes)') from None
