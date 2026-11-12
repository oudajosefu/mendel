"""Local web server: JSON API + static UI. Binds to 127.0.0.1 only; genomes never leave the machine."""
import inspect
import json
import mimetypes
import os
import re
import shutil
import sys
import tempfile
import threading
import traceback
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from typing import Any, TypeVar, cast
from urllib.parse import parse_qs, unquote

from . import core

# a route: fn(handler, *path groups, **query parameters) -> JSON, or ... when it has sent its own response
Route = TypeVar('Route', bound=Callable[..., Any])

WEB = core.ROOT / 'web' / 'dist'  # the UI, built from web/src and committed: running Mendel needs no Node.js
ROUTES: list[tuple[str, re.Pattern[str], Callable[..., Any]]] = []
HOST = re.compile(r'(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?')  # DNS-rebinding guard: loopback names only
GENOME_PARAMS = ('a', 'b', 'genome')  # query parameters naming a genome; feature modules build file paths from them
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
TYPES = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css'}  # not guessed: nosniff + bad guess = no app
MAX_JSON = 1 << 16
RESERVE = 2 << 30  # free disk space an upload must leave
_LOCK = threading.Lock()  # guards _ACTIVE
_ACTIVE: set[str] = set()  # ids of genomes this process is importing or analysing
_JOBS = threading.Lock()  # one import/analysis/family run at a time: they share data/family (and the CPU)


def route(method: str, pattern: str) -> Callable[[Route], Route]:
    def deco(fn: Route) -> Route:
        ROUTES.append((method, re.compile(f'^{pattern}$'), fn))
        return fn
    return deco


def is_genome(gid: str) -> bool:  # ids are ingest.slug()s: no '.', '/' or upper case (an alias on case-insensitive disks)
    return bool(re.fullmatch(r'[a-z0-9-]+', gid or '')) and (core.GENOMES / gid / 'meta.json').exists()


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = 'Mendel', ''
    timeout = 300  # a stalled client (e.g. mid-upload) gives back its thread, temp file and claimed id

    def log_message(self, format: str, *args: Any) -> None:  # quiet
        pass

    def do_GET(self) -> None:
        self.dispatch('GET')

    def do_POST(self) -> None:
        self.dispatch('POST')

    def do_DELETE(self) -> None:
        self.dispatch('DELETE')

    def dispatch(self, method: str) -> None:
        host = self.headers.get('Host') or ''
        if not HOST.fullmatch(host):  # DNS-rebinding guard
            return self.send(403, {'error': 'forbidden host'})
        path, _, qs = self.path.partition('?')
        if not path.startswith('/api/'):
            if method == 'GET' and not host.startswith('127.0.0.1'):  # the browser keeps opt-ins per address, so the
                return self.moved(f'http://127.0.0.1:{cast(HTTPServer, self.server).server_port}{self.path}')  # UI has only one
            return self.static(path) if method == 'GET' else self.send(405, {'error': 'method not allowed'})
        if self.headers.get('Sec-Fetch-Site', 'same-origin') not in ('same-origin', 'none'):  # another site's page
            return self.send(403, {'error': 'cross-site request'})
        if method != 'GET' and self.headers.get('X-Mendel') != '1':  # CSRF guard: needs a custom header
            return self.send(403, {'error': 'missing X-Mendel header'})
        query = {k: v[-1] for k, v in parse_qs(qs).items()}
        bad = next((query[k] for k in GENOME_PARAMS if query.get(k) and not is_genome(query[k])), None)
        if bad:  # e.g. ../ or an absolute path: never let it reach a route
            return self.send(404, {'error': f'no genome {bad}'})
        for m, rx, fn in ROUTES:
            hit = rx.match(path)
            if m == method and hit:
                try:
                    args = inspect.signature(fn).bind(self, *map(unquote, hit.groups()), **query)
                except TypeError as e:
                    return self.send(400, {'error': f'bad parameters: {e}'})
                try:
                    out = fn(*args.args, **args.kwargs)
                except KeyError as e:
                    return self.send(404, {'error': str(e).strip("'\"")})
                except (ValueError, FileExistsError) as e:
                    return self.send(400, {'error': str(e)})
                except Exception as e:  # report, never crash the server; details (paths) stay in the server log
                    traceback.print_exc()
                    return self.send(500, {'error': f'internal error ({type(e).__name__}); see the server log'})
                return None if out is ... else self.send(200, out)
        self.send(404, {'error': 'no such endpoint'})

    def end_headers(self) -> None:  # every response, including the stdlib's own error pages
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')  # link-outs don't tell sites what was being viewed
        super().end_headers()

    def moved(self, url: str) -> None:
        self.send_response(307)
        self.send_header('Location', url)
        self.send_header('Content-Length', '0')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()

    def send(self, code: int, obj: Any) -> None:
        body = json.dumps(obj, separators=(',', ':'), default=str).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.end_headers()
        self.wfile.write(body)

    def static(self, path: str) -> None:
        try:
            f = (WEB / path.lstrip('/')).resolve()
            if not f.is_relative_to(WEB.resolve()) or not f.is_file():
                f = WEB / 'index.html'
        except (OSError, ValueError):  # NUL byte, over-long name
            f = WEB / 'index.html'
        data = f.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', TYPES.get(f.suffix) or mimetypes.guess_type(f.name)[0] or 'text/plain')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Content-Security-Policy', CSP)
        self.send_header('X-Frame-Options', 'DENY')
        self.end_headers()
        self.wfile.write(data)

    def body_json(self, limit: int = MAX_JSON) -> dict[str, Any]:
        n = int(self.headers.get('Content-Length') or 0)
        if not 0 <= n <= limit:
            raise ValueError('bad request body size')
        b = json.loads(self.rfile.read(n) or b'{}')
        if not isinstance(b, dict):
            raise ValueError('expected a JSON object')
        return b


# ---------------------------------------------------------------- genomes

def _summary(g: core.Genome) -> dict[str, Any]:
    return {k: g.meta.get(k) for k in ('id', 'name', 'status', 'sex', 'qc', 'created', 'caller', 'build', 'error')}


@route('GET', '/api/genomes')
def list_genomes(h: Handler) -> list[dict[str, Any]]:
    return [_summary(g) for g in core.genomes()]


@route('GET', r'/api/genomes/([\w-]+)')
def get_genome(h: Handler, gid: str) -> dict[str, Any]:
    return Genome(gid).meta


@route('DELETE', r'/api/genomes/([\w-]+)')
def delete_genome(h: Handler, gid: str) -> dict[str, str]:
    """Remove everything derived from this person: their folder, an upload left by an older version, the family and
    couple comparisons (recomputed for everyone else in the background) and the Ask AI conversations about them."""
    g = Genome(gid)
    with _LOCK:
        if gid in _ACTIVE:
            raise ValueError(f'{gid} is still being imported or analysed; delete it once that has finished')
    up = (g.meta.get('source') or {}).get('vcf') or ''
    shutil.rmtree(g.dir)
    if up and os.path.dirname(os.path.abspath(up)) == os.path.abspath(core.DATA / 'uploads'):  # never a source file
        Path(up).unlink(missing_ok=True)
    for f in (core.block_depth, getattr(sys.modules.get(f'{__package__}.explorer'), '_cn_field', None)):
        if f:
            f.cache_clear()  # keyed by file path, and a later genome may reuse this id
    for derived in ('family', 'couples'):  # comparisons that included this person
        shutil.rmtree(core.DATA / derived, ignore_errors=True)
    from . import ai
    ai.forget(gid)  # the Ask AI conversations about them
    threading.Thread(target=_refamily, args=(gid,), daemon=True).start()
    return {'deleted': gid}


def _refamily(gid: str) -> None:
    """After a delete: once no import or family run is under way (one started earlier could write the deleted person
    back), drop the comparisons again, recompute them for the others, and redo relatives' results that drew on the
    deleted genome (a parent's transmitted_to, a child's trio checks)."""
    with _JOBS:
        for derived in ('family', 'couples'):
            shutil.rmtree(core.DATA / derived, ignore_errors=True)
        from . import analyze
        analyze.run_family()
        for g in core.genomes():
            try:
                stale = [p.stem for p in g.dir.glob('results/*.json') if _mentions(json.loads(p.read_text()), gid)]
                if stale:
                    analyze.run_all(g, stale)
            except OSError:  # this genome was deleted meanwhile
                pass


def _mentions(x: Any, gid: str) -> bool:
    if isinstance(x, dict):
        return any(_mentions(v, gid) for v in x.values())
    return any(_mentions(v, gid) for v in x) if isinstance(x, list) else x == gid


@route('GET', r'/api/genomes/([\w-]+)/results/(\w+)')
def get_result(h: Handler, gid: str, key: str) -> Any:
    r = Genome(gid).result(key)
    if r is None:
        raise KeyError(f'no {key} result yet for {gid}')
    return r


def Genome(gid: str) -> core.Genome:
    if not is_genome(gid):
        raise KeyError(f'no genome {gid}')
    return core.Genome(gid)


def _claim(name: object) -> str:
    """Reserve the id a new genome called `name` gets; refuse while it exists or another import is using it."""
    from .ingest import slug
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 100:
        raise ValueError('a name of 1-100 characters is required')
    gid = slug(name)
    with _LOCK:
        if gid in _ACTIVE or (core.GENOMES / gid).exists():
            raise FileExistsError(f'A genome with id {gid!r} already exists or is being imported.')
        _ACTIVE.add(gid)
    return gid


def _release(gid: str) -> None:
    with _LOCK:
        _ACTIVE.discard(gid)


def _background(gid: str, fn: Callable[[], core.Genome], upload: Path | None = None) -> None:
    """Import, analyse and redo the family comparisons in a worker thread, one job at a time."""
    def wrap() -> None:
        try:
            with _JOBS:
                try:
                    g = fn()
                finally:
                    if upload:  # copied into data/genomes/<id>/ or rejected: no second copy stays in data/uploads
                        upload.unlink(missing_ok=True)
                from . import analyze
                analyze.run_all(g)
                analyze.run_family()
        except (Exception, SystemExit) as e:
            traceback.print_exc()
            if (core.GENOMES / gid / 'meta.json').exists():  # made by this job: the id was free when claimed
                g = core.Genome(gid)
                g.meta.update(status='failed', error=str(e)[:500])
                g.save()
        finally:
            _release(gid)
    threading.Thread(target=wrap, daemon=True).start()


@route('POST', '/api/import')
def import_path(h: Handler) -> dict[str, str]:
    """Import from a local folder or file path (read-only), e.g. an external drive."""
    from . import ingest
    b = h.body_json()
    path, name = b.get('path'), b.get('name', '')
    src = Path(path.strip()).expanduser() if isinstance(path, str) and path.strip() else None
    if not src or not src.exists():
        raise ValueError('name and an existing path are required')
    gid, name = _claim(name), name.strip()
    _background(gid, (lambda: ingest.import_folder(src, name)) if src.is_dir() else (lambda: ingest.import_genome(name, src)))
    return {'started': gid}


@route('POST', '/api/upload')
def upload(h: Handler, name: str = '', filename: str = '') -> dict[str, str]:
    """Browser upload of a VCF/gVCF: the raw file is the request body, streamed to a private file in data/uploads that
    is deleted as soon as the import has copied (or rejected) it."""
    from . import ingest
    safe = re.sub(r'[^\w.-]', '_', Path(filename).name)[-100:]
    if not re.search(r'\.vcf(\.gz|\.bgz)?$', safe.lower()):
        raise ValueError('choose a .vcf, .vcf.gz or .vcf.bgz file')
    left = int(h.headers.get('Content-Length') or 0)
    up = core.DATA / 'uploads'
    up.mkdir(parents=True, exist_ok=True)
    if left <= 0:
        raise ValueError('empty upload')
    if shutil.disk_usage(up).free < 3 * left + RESERVE:  # the import keeps a copy plus the annotated variants
        raise ValueError(f'not enough free disk space to import a {left / 1e9:.1f} GB file')
    gid, dest = _claim(name), None
    try:
        fd, dest = tempfile.mkstemp(suffix='-' + safe, dir=up)  # private (0600) and unique: parallel uploads never mix
        with os.fdopen(fd, 'wb') as f:
            while left:
                chunk = h.rfile.read(min(left, 1 << 20))
                if not chunk or shutil.disk_usage(up).free < RESERVE:
                    raise ValueError('the disk is almost full' if chunk else 'the upload was interrupted')
                f.write(chunk)
                left -= len(chunk)
    except BaseException:
        if dest:
            Path(dest).unlink(missing_ok=True)
        _release(gid)
        raise
    dest = Path(dest)
    _background(gid, lambda: ingest.import_genome(name.strip(), dest), dest)
    return {'started': gid}


def serve(port: int = 8765, open_browser: bool = True) -> None:
    from . import api  # noqa: F401  (registers feature routes)
    os.umask(0o077)  # files this process creates (uploads, imports, results) are readable by this user only
    srv = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    shutil.rmtree(core.DATA / 'uploads', ignore_errors=True)  # left by an interrupted upload or import
    url = f'http://127.0.0.1:{port}/'
    print(f'Mendel running at {url}  (Ctrl+C to stop)')
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
