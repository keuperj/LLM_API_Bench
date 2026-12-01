"""Single-user, loopback-only benchmark dashboard."""
import argparse
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from bench import CASES, CONTEXT_SIZES, measure

ROOT = Path(__file__).resolve().parent
DB = ROOT / '.bench' / 'history.sqlite3'
guard = threading.Lock()


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


@contextmanager
def db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    os.umask(0o077)
    DB.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with db() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS models(id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT,url TEXT,secret TEXT);
        CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY,started TEXT,status TEXT,total INTEGER,repeats INTEGER);
        CREATE TABLE IF NOT EXISTS results(id INTEGER PRIMARY KEY,run INTEGER,model INTEGER,name TEXT,url TEXT,started TEXT,metrics TEXT);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,run INTEGER,at TEXT,level TEXT,context TEXT,message TEXT);
        CREATE INDEX IF NOT EXISTS events_by_run ON events(run,id);''')
        c.execute("UPDATE runs SET status='Interrupted' WHERE status='Running'")


def worker(run, models, cases, repeats):
    status = 'Complete'
    context = 'Runner'

    def report(level, message):
        with db() as c:
            c.execute('INSERT INTO events(run,at,level,context,message) VALUES(?,?,?,?,?)',
                      (run, now(), level, context, message))

    try:
        for model in models:
            for case, size in cases:
                started = now()
                context = f"{model['name']} · {case} · {size}"
                report('INFO', 'Starting workload.')
                result = measure(model, case, repeats, report, size)
                if result['errors']:
                    status = 'Completed with errors'
                with db() as c:
                    c.execute('INSERT INTO results(run,model,name,url,started,metrics) VALUES(?,?,?,?,?,?)',
                              (run, model['id'], model['name'], model['url'], started, json.dumps(result)))
    except Exception:
        status = 'Failed'
        report('ERROR', 'Unexpected runner failure outside the provider request.')
    finally:
        with db() as c:
            c.execute('UPDATE runs SET status=? WHERE id=?', (status, run))


def require(test, message):
    if not test:
        raise ValueError(message)


def save(c, data):
    name, url, key = [data.get(k, '') for k in ('name', 'url', 'key')]
    require(all(isinstance(x, str) and x.isprintable() for x in (name, url)) and
            isinstance(key, str) and (not key or key.isascii() and key.isprintable()), 'Invalid model fields')
    name, url = name.strip(), url.strip()
    u = urlsplit(url)
    require(0 < len(name) <= 200 and len(url) <= 2048 and len(key) <= 4096 and u.hostname and
            not (u.username or u.password or u.query or u.fragment) and (u.scheme == 'https' or
            u.scheme == 'http' and u.hostname in ('localhost', '127.0.0.1', '::1')), 'Use an HTTPS endpoint without embedded credentials (HTTP is allowed on localhost).')
    if data.get('id'):
        require(c.execute('UPDATE models SET name=?, url=?, secret=CASE WHEN ? THEN secret ELSE ? END WHERE id=?',
                          (name, url, data.get('keepKey') is True, key, data['id'])).rowcount, 'Unknown model')
    else:
        c.execute('INSERT INTO models(name,url,secret) VALUES(?,?,?)', (name, url, key))


def launch(data):
    ids, cases, repeats = [data.get(k) for k in ('models', 'cases', 'repeats')]
    require(isinstance(ids, list) and 0 < len(ids) <= 32 and all(type(i) is int for i in ids) and len(ids) == len(set(ids)), 'Select 1–32 different models')
    require(isinstance(cases, list) and cases and all(isinstance(s, str) and s in CASES for s in cases) and len(cases) == len(set(cases)), 'Select valid workloads')
    require(type(repeats) is int and 1 <= repeats <= 10, 'Use 1–10 repetitions')
    sizes = data.get('contextSizes', ['Short'])
    require(isinstance(sizes, list) and all(isinstance(s, str) and s in CONTEXT_SIZES for s in sizes)
            and len(set(sizes)) == len(sizes) and (sizes or cases == ['Chat']), 'Select valid context sizes')
    variants = [(case, size) for case in cases for size in (['Short'] if case == 'Chat' else sizes)]
    with guard:
        with db() as c:
            require(not c.execute("SELECT 1 FROM runs WHERE status='Running'").fetchone(), 'A benchmark is already running')
            models = [dict(r) for r in c.execute('SELECT * FROM models') if r['id'] in ids]
            require(len(models) == len(ids), 'Unknown model')
            run = c.execute('INSERT INTO runs(started,status,total,repeats) VALUES(?,?,?,?)',
                            (now(), 'Running', len(models)*len(variants), repeats)).lastrowid
        threading.Thread(target=worker, args=(run, models, variants, repeats), daemon=True).start()
    return run


class Handler(BaseHTTPRequestHandler):
    def reply(self, body, mime='application/json', status=200):
        if mime == 'application/json':
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(body)

    def local(self):
        host = self.headers.get('Host', '')
        return host in {f'{h}:{self.server.server_port}' for h in ('127.0.0.1', 'localhost')} and self.headers.get('Origin', 'http://' + host) == 'http://' + host

    def do_GET(self):
        if not self.local():
            return self.reply({'error':'Local access only'}, status=403)
        if self.path.startswith('/api/logs/'):
            run = self.path.removeprefix('/api/logs/')
            if not run.isascii() or not run.isdigit() or len(run) > 18:
                return self.reply({'error':'Invalid run ID'}, status=400)
            with db() as c:
                if not c.execute('SELECT 1 FROM runs WHERE id=?', (run,)).fetchone():
                    return self.reply({'error':'Unknown run'}, status=404)
                events = c.execute('SELECT at,level,context,message FROM events WHERE run=? ORDER BY id', (run,))
                return self.reply([dict(event) for event in events])
        if self.path == '/api/state':
            with db() as c:
                return self.reply(dict(cases=list(CASES), models=[dict(r) for r in c.execute('SELECT id,name,url,secret != \'\' AS hasKey FROM models')],
                    runs=[dict(r) for r in c.execute('SELECT * FROM runs ORDER BY id DESC')],
                    results=[{**dict(r), 'contextSize':'Short', **json.loads(r['metrics'])} for r in c.execute('SELECT * FROM results ORDER BY id DESC')]))
        files = {'/': ('index.html','text/html; charset=utf-8'), '/app.js': ('app.js','text/javascript'), '/style.css': ('style.css','text/css'), '/logo.svg': ('logo.svg','image/svg+xml')}
        files.update({f'/{name}': (name, 'image/png') for name in ('bmftr.png', 'forschung-an-haw.png')})
        if self.path not in files:
            return self.reply({'error':'Not found'}, status=404)
        file, mime = files[self.path]
        self.reply((ROOT / 'static' / file).read_bytes(), mime)

    def do_POST(self):
        if not self.local() or self.headers.get_content_type() != 'application/json':
            return self.reply({'error':'Local JSON requests only'}, status=403)
        try:
            length = int(self.headers.get('Content-Length', '0'))
            require(0 < length <= 32768, 'Invalid request size')
            data = json.loads(self.rfile.read(length))
            require(isinstance(data, dict), 'Expected JSON object')
            if self.path == '/api/runs':
                return self.reply({'id':launch(data)}, status=202)
            with db() as c:
                if self.path == '/api/models':
                    save(c, data)
                elif self.path == '/api/runs/delete':
                    run, started = data.get('id'), data.get('started')
                    require(type(run) is int and 0 < run < 2**63 and isinstance(started, str), 'Invalid run')
                    # Check the snapshot too: SQLite can reuse a deleted run ID.
                    c.execute('BEGIN IMMEDIATE')
                    row = c.execute('SELECT status FROM runs WHERE id=? AND started=?', (run, started)).fetchone()
                    if not row:
                        return self.reply({'error':'Run no longer exists'}, status=404)
                    if row['status'] == 'Running':
                        return self.reply({'error':'A running benchmark cannot be deleted'}, status=409)
                    c.execute('DELETE FROM events WHERE run=?', (run,))
                    c.execute('DELETE FROM results WHERE run=?', (run,))
                    c.execute('DELETE FROM runs WHERE id=?', (run,))
                elif self.path == '/api/remove':
                    require(type(data.get('id')) is int, 'Invalid model')
                    c.execute('DELETE FROM models WHERE id=?', (data['id'],))
                else:
                    return self.reply({'error':'Not found'}, status=404)
            self.reply({'ok':True})
        except (ValueError, TypeError, sqlite3.ProgrammingError) as exc:
            self.reply({'error':str(exc)}, status=400)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    init()
    print(f'Open http://127.0.0.1:{server.server_port}', flush=True)
    server.serve_forever()