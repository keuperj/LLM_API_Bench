"""Single-user, loopback-only benchmark dashboard."""
import argparse
import json
import os
import random
import sqlite3
import ssl
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.error import HTTPError
from urllib.request import Request

from bench import CASES, CONTEXT_SIZES, BenchmarkStopped, check_stop, failure, measure, provider_opener, stream

ROOT = Path(__file__).resolve().parent
DB = ROOT / '.bench' / 'history.sqlite3'
guard = threading.Lock()
active_cancel = None  # One worker/schedule per server; assigned under guard before launch.


def now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec='milliseconds')


def schedule_times(start, hours, repeats):
    width = hours * 3600 / repeats
    return [start + (i + random.random()) * width for i in range(repeats)]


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
        CREATE TABLE IF NOT EXISTS identities(model INTEGER PRIMARY KEY,benchmarkId TEXT NOT NULL UNIQUE COLLATE NOCASE);
        CREATE TABLE IF NOT EXISTS slots(run INTEGER PRIMARY KEY,batch TEXT,position INTEGER,planned TEXT,deadline TEXT);
        CREATE INDEX IF NOT EXISTS events_by_run ON events(run,id);''')
        if 'trustedCert' not in {r['name'] for r in c.execute('PRAGMA table_info(models)')}:
            c.execute("ALTER TABLE models ADD COLUMN trustedCert TEXT NOT NULL DEFAULT ''")
        c.execute("UPDATE runs SET status='Interrupted' WHERE status IN ('Running','Scheduled','Stopping')")
        # Existing configurations get first choice; also backfill deleted models with saved results.
        legacy = list(c.execute('SELECT id,name FROM models WHERE id NOT IN (SELECT model FROM identities) ORDER BY id'))
        legacy += list(c.execute('''SELECT model,name FROM results WHERE id IN (SELECT MAX(id) FROM results GROUP BY model)
            AND model NOT IN (SELECT id FROM models UNION SELECT model FROM identities) ORDER BY model'''))
        reserved = {name.casefold() for _,name in legacy}
        used = {r[0].casefold() for r in c.execute('SELECT benchmarkId FROM identities')}
        for model,name in legacy:
            label,number = name,2
            while label.casefold() in used or (number > 2 and label.casefold() in reserved):
                label = f'{name} ({number})'
                number += 1
            c.execute('INSERT INTO identities VALUES(?,?)',(model,label))
            used.add(label.casefold())


def worker(run, models, cases, repeats, cancel):
    status = 'Complete'
    context = 'Runner'

    def report(level, message):
        with db() as c:
            c.execute('INSERT INTO events(run,at,level,context,message) VALUES(?,?,?,?,?)',
                      (run, now(), level, context, message))

    try:
        for model in models:
            for case, size in cases:
                check_stop(cancel)
                started = now()
                context = f"{model['benchmarkId']} · {case} · {size}"
                report('INFO', 'Starting workload.')
                result = measure(model, case, repeats, report, size, cancel)
                if result['errors']:
                    status = 'Completed with errors'
                with db() as c:
                    c.execute('INSERT INTO results(run,model,name,url,started,metrics) VALUES(?,?,?,?,?,?)',
                              (run, model['id'], model['name'], model['url'], started, json.dumps(result)))
    except BenchmarkStopped:
        status = 'Stopped'
    except Exception:
        status = 'Failed'
        report('ERROR', 'Unexpected runner failure outside the provider request.')
    finally:
        with db() as c:
            c.execute("UPDATE runs SET status=CASE WHEN status='Stopping' THEN 'Stopped' ELSE ? END WHERE id=?", (status, run))


def require(test, message):
    if not test:
        raise ValueError(message)


def validate_cert(pem):
    require(isinstance(pem,str) and len(pem)<=65536 and (not pem or pem.isascii()), 'Use a PEM certificate file up to 64 KiB')
    if not pem:
        return
    begin,end = '-----BEGIN CERTIFICATE-----','-----END CERTIFICATE-----'
    blocks = pem.strip().split(end)
    require(len(blocks)>1 and not blocks[-1], 'Expected only PEM certificates, not private keys or other data')
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    for block in blocks[:-1]:
        lines = block.strip().splitlines()
        require(len(lines)>1 and lines[0]==begin and all(line and not line.startswith('-') for line in lines[1:]),
                'Expected only PEM certificates, not private keys or other data')
        try:
            ctx.load_verify_locations(cadata='\n'.join(lines+[end]))
        except (ssl.SSLError, ValueError):
            raise ValueError('Invalid PEM certificate') from None


def endpoint_fields(data):
    name, url, key = [data.get(k, '') for k in ('name', 'url', 'key')]
    require(all(isinstance(x, str) and x.isprintable() for x in (name, url)) and
            isinstance(key, str) and (not key or key.isascii() and key.isprintable()), 'Invalid model fields')
    name, url = name.strip(), url.strip()
    u = urlsplit(url)
    require(0 < len(name) <= 200 and len(url) <= 2048 and len(key) <= 4096 and u.hostname and
            not (u.username or u.password or u.query or u.fragment) and (u.scheme == 'https' or
            u.scheme == 'http' and u.hostname in ('localhost', '127.0.0.1', '::1')), 'Use an HTTPS endpoint without embedded credentials (HTTP is allowed on localhost).')
    pem = data.get('trustedCert', '')
    validate_cert(pem)
    require(not pem or u.scheme=='https', 'Trusted certificates require an HTTPS endpoint')
    return name,url,key,pem


def clone_fields(c, data):
    source = data.get('source')
    require(type(source) is int and 0 < source < 2**63, 'Invalid source model')
    row = c.execute('SELECT url,secret AS key,trustedCert FROM models WHERE id=?',(source,)).fetchone()
    require(row is not None, 'Source model no longer exists')
    return dict(row, name=data.get('name'), benchmarkId=data.get('benchmarkId'))


def probe(data, discover, *, saved_url=False):
    name,url,key,pem = endpoint_fields(dict(data,name='discovery') if discover else data)
    parts = urlsplit(url)
    path = parts.path.rstrip('/')
    if discover:
        base = path.removesuffix('/chat/completions').removesuffix('/models') if path else '/v1'
        catalog = parts._replace(path=base+'/models').geturl()
        url = parts._replace(path=base+'/chat/completions').geturl()
    elif not saved_url and (not path or path.endswith('/v1')):
        url = parts._replace(path=(path or '/v1')+'/chat/completions').geturl()
    model = dict(name=name,url=url,secret=key,trustedCert=pem)
    try:
        if not discover:
            stream(model,[dict(role='user',content='Reply with OK.')],output_limit=128)
            return dict(url=url)
        headers = {'Accept':'application/json'}
        if key: headers['Authorization'] = 'Bearer '+key
        with provider_opener(model).open(Request(catalog,headers=headers),timeout=15) as response:
            raw = response.read(2**20+1)
    except HTTPError as exc:
        raise ValueError(f'Provider HTTP {exc.code}') from None
    except Exception as exc:
        raise ValueError(failure(exc)) from None
    require(len(raw)<=2**20,'Model list exceeds 1 MiB')
    try:
        listing = json.loads(raw)
    except (ValueError,RecursionError):
        raise ValueError('Provider returned an invalid JSON model list') from None
    require(isinstance(listing,dict) and isinstance(listing.get('data'),list),'Expected a model list with a data array')
    ids = {item['id'] for item in listing['data'] if isinstance(item,dict) and isinstance(item.get('id'),str)
           and item['id'].isprintable() and item['id'].strip() and len(item['id'])<=200}
    return dict(models=sorted(ids),url=url)


def save(c, data):
    name,url,key,pem = endpoint_fields(data)
    u = urlsplit(url)
    if data.get('id'):
        if 'trustedCert' not in data:
            existing = c.execute('SELECT url,trustedCert FROM models WHERE id=?',(data['id'],)).fetchone()
            if existing and existing['trustedCert']:
                old = urlsplit(existing['url'])
                require((old.scheme,old.netloc)==(u.scheme,u.netloc), 'Remove or reselect the certificate when changing endpoint host or port')
                pem = existing['trustedCert']
        if 'benchmarkId' in data:
            require(c.execute('SELECT 1 FROM identities WHERE model=? AND benchmarkId=? COLLATE BINARY',
                              (data['id'], data['benchmarkId'])).fetchone(), 'Benchmark ID cannot be changed after creation')
        require(c.execute('UPDATE models SET name=?, url=?, trustedCert=?, secret=CASE WHEN ? THEN secret ELSE ? END WHERE id=?',
                          (name, url, pem, data.get('keepKey') is True, key, data['id'])).rowcount, 'Unknown model')
    else:
        label = data.get('benchmarkId',name)
        require(isinstance(label,str) and label.isprintable() and 0<len(label.strip())<=200, 'Enter a benchmark ID (1–200 characters)')
        model = c.execute('INSERT INTO models(name,url,secret,trustedCert) VALUES(?,?,?,?)', (name, url, key, pem)).lastrowid
        try:
            c.execute('INSERT INTO identities VALUES(?,?)',(model,label.strip()))
        except sqlite3.IntegrityError:
            raise ValueError('Benchmark ID already in use; choose a different ID') from None


def scheduled_worker(batch, slots, deadline, models, variants, cancel):
    try:
        for run, planned in slots:
            if cancel.wait(max(0, planned - time.time())):
                break
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                if cancel.is_set():
                    break
                if time.time() >= deadline:
                    c.execute("UPDATE runs SET status='Missed' WHERE id=?", (run,))
                    continue
                c.execute("UPDATE runs SET started=?,status='Running' WHERE id=?", (now(), run))
            worker(run, models, variants, 1, cancel)
    finally:
        # A scheduler failure must not leave the workspace permanently reserved.
        with db() as c:
            c.execute("UPDATE runs SET status=? WHERE id IN (SELECT run FROM slots WHERE batch=?) AND status IN ('Running','Scheduled','Stopping')", ('Stopped' if cancel.is_set() else 'Failed',batch))


def stop(data):
    run, started, batch = data.get('id'), data.get('started'), data.get('batch')
    require(type(run) is int and 0<run<2**63 and isinstance(started,str) and (batch is None or isinstance(batch,str)), 'Invalid stop request')
    with guard, db() as c:
        c.execute('BEGIN IMMEDIATE')
        if batch:
            # Slot start timestamps change when execution begins. The batch UUID is stable.
            require(c.execute('SELECT 1 FROM slots WHERE batch=? AND run=?',(batch,run)).fetchone(), 'Unknown schedule')
            changed=c.execute("UPDATE runs SET status='Stopping' WHERE id IN (SELECT run FROM slots WHERE batch=?) AND status IN ('Running','Scheduled','Stopping')",(batch,)).rowcount
        else:
            changed=c.execute("UPDATE runs SET status='Stopping' WHERE id=? AND started=? AND status IN ('Running','Stopping') AND id NOT IN (SELECT run FROM slots)",(run,started)).rowcount
        require(changed and active_cancel is not None, 'Benchmark is no longer active')
        active_cancel.set()


def launch(data):
    global active_cancel
    ids, cases, repeats = [data.get(k) for k in ('models', 'cases', 'repeats')]
    require(isinstance(ids, list) and 0 < len(ids) <= 32 and all(type(i) is int for i in ids) and len(ids) == len(set(ids)), 'Select 1–32 different models')
    require(isinstance(cases, list) and cases and all(isinstance(s, str) and s in CASES for s in cases) and len(cases) == len(set(cases)), 'Select valid workloads')
    require(type(repeats) is int and 1 <= repeats <= 10, 'Use 1–10 repetitions')
    hours = data.get('hours')
    if 'hours' in data:
        require(type(hours) in (float, int) and 0.001 <= hours <= 168, 'Schedule window must be 0.001–168 hours')
    sizes = data.get('contextSizes', ['Short'])
    require(isinstance(sizes, list) and all(isinstance(s, str) and s in CONTEXT_SIZES for s in sizes)
            and len(set(sizes)) == len(sizes) and (sizes or cases == ['Chat']), 'Select valid context sizes')
    variants = [(case, size) for case in cases for size in (['Short'] if case == 'Chat' else sizes)]
    with guard:
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            require(not c.execute("SELECT 1 FROM runs WHERE status IN ('Running','Scheduled','Stopping')").fetchone(), 'A benchmark is already running or scheduled')
            models = [dict(r) for r in c.execute('SELECT m.*,i.benchmarkId FROM models m JOIN identities i ON i.model=m.id') if r['id'] in ids]
            require(len(models) == len(ids), 'Unknown model')
            insert = 'INSERT INTO runs(started,status,total,repeats) VALUES(?,?,?,?)'
            total = len(models)*len(variants)
            if hours is None:
                run = c.execute(insert, (now(), 'Running', total, repeats)).lastrowid
                target,args = worker,(run, models, variants, repeats)
                ids_created = [run]
            else:
                start = time.time()
                deadline = start + hours*3600
                batch = uuid.uuid4().hex
                slots = []
                for position, planned in enumerate(schedule_times(start, hours, repeats), 1):
                    slot = c.execute(insert, (iso(planned), 'Scheduled', total, 1)).lastrowid
                    c.execute('INSERT INTO slots VALUES(?,?,?,?,?)', (slot,batch,position,iso(planned),iso(deadline)))
                    slots.append((slot, planned))
                ids_created = [slot for slot, _ in slots]
                run = ids_created[0]
                target,args = scheduled_worker,(batch, slots, deadline, models, variants)
        try:
            active_cancel = threading.Event()
            threading.Thread(target=target, args=(*args,active_cancel), daemon=True).start()
        except RuntimeError:
            with db() as c:
                c.executemany("UPDATE runs SET status='Failed' WHERE id=?", [(i,) for i in ids_created])
            raise ValueError('Unable to start benchmark worker') from None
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
                return self.reply(dict(cases=list(CASES), models=[dict(r) for r in c.execute("SELECT id,name,url,benchmarkId,secret != '' AS hasKey,trustedCert != '' AS hasCert FROM models JOIN identities ON model=id")],
                    runs=[dict(r) for r in c.execute('SELECT runs.*,batch,position,planned,deadline FROM runs LEFT JOIN slots ON slots.run=runs.id ORDER BY runs.id DESC')],
                    results=[{**dict(r), 'contextSize':'Short', **json.loads(r['metrics'])} for r in c.execute('SELECT r.*,i.benchmarkId FROM results r JOIN identities i ON i.model=r.model ORDER BY r.id DESC')]))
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
            probes = ('/api/models/search','/api/models/test')
            require(0 < length <= (131072 if self.path in ('/api/models',*probes) else 32768), 'Invalid request size')
            data = json.loads(self.rfile.read(length))
            require(isinstance(data, dict), 'Expected JSON object')
            if self.path in probes:
                if 'source' in data:
                    with db() as c:
                        fields = clone_fields(c,data)
                    return self.reply(probe(fields,self.path=='/api/models/search',saved_url=True))
                return self.reply(probe(data,self.path=='/api/models/search'))
            if self.path == '/api/runs':
                return self.reply({'id':launch(data)}, status=202)
            if self.path == '/api/runs/stop':
                stop(data)
                return self.reply({'ok':True}, status=202)
            with db() as c:
                if self.path == '/api/models':
                    save(c, data)
                elif self.path == '/api/models/clone':
                    c.execute('BEGIN IMMEDIATE')
                    save(c, clone_fields(c,data))
                elif self.path == '/api/runs/delete':
                    run, started = data.get('id'), data.get('started')
                    require(type(run) is int and 0 < run < 2**63 and isinstance(started, str), 'Invalid run')
                    # Check the snapshot too: SQLite can reuse a deleted run ID.
                    c.execute('BEGIN IMMEDIATE')
                    row = c.execute('SELECT status FROM runs WHERE id=? AND started=?', (run, started)).fetchone()
                    if not row:
                        return self.reply({'error':'Run no longer exists'}, status=404)
                    if row['status'] in ('Running','Scheduled','Stopping') or c.execute('''SELECT 1 FROM slots s JOIN runs r ON r.id=s.run
                            WHERE s.batch=(SELECT batch FROM slots WHERE run=?) AND r.status IN ('Running','Scheduled','Stopping')''',(run,)).fetchone():
                        return self.reply({'error':'An active benchmark or schedule cannot be deleted'}, status=409)
                    c.execute('DELETE FROM slots WHERE run=?', (run,))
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