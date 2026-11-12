"""Command line: python -m mendel <command>"""
import argparse
import json

from . import core


def main() -> None:
    if not (core.ROOT / 'web').is_dir():  # a regular install has no web UI, and data/ would land in site-packages
        raise SystemExit('Mendel runs from a clone of its repository: clone it, then run uv run mendel there (see README.md)')
    ap = argparse.ArgumentParser(prog='mendel', description='Private, local whole-genome insights.')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('setup', help='download reference data and build the knowledge base')
    p = sub.add_parser('import', help='import a genome from a provider folder or a VCF (sources are read-only)')
    p.add_argument('path')
    p.add_argument('--name', required=True)
    p = sub.add_parser('analyze', help='(re)run analyses for one genome or all')
    p.add_argument('genome', nargs='?')
    p.add_argument('--only', help='comma-separated module names')
    p = sub.add_parser('serve', help='start the local web app')
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--no-browser', action='store_true')
    sub.add_parser('list', help='list imported genomes')
    sub.add_parser('demo', help='import a made-up demo couple to try Mendel without a genome (needs setup)')
    a = ap.parse_args()

    if a.cmd == 'setup':
        from . import kb, analyze  # noqa: F401  (analyze registers module KB steps)
        kb.setup()
    elif a.cmd == 'import':
        from pathlib import Path
        from . import ingest, analyze
        src = Path(a.path).expanduser()
        g = ingest.import_folder(src, a.name) if src.is_dir() else ingest.import_genome(a.name, src)
        analyze.run_all(g)
        analyze.run_family()
    elif a.cmd == 'analyze':
        from . import analyze
        only = a.only.split(',') if a.only else None
        for g in ([core.find(a.genome)] if a.genome else core.genomes()):
            analyze.run_all(g, only)
        if not a.genome:
            analyze.run_family(only)
    elif a.cmd == 'serve':
        from . import server
        server.serve(a.port, not a.no_browser)
    elif a.cmd == 'demo':
        from . import demo
        demo.run()
    elif a.cmd == 'list':
        for g in core.genomes():
            print(json.dumps({k: g.meta.get(k) for k in ('id', 'name', 'status')}, ensure_ascii=False),
                  g.meta.get('sex', {}).get('call'))


if __name__ == '__main__':
    main()
