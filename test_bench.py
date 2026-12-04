import json
import io
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen
from unittest.mock import patch

import server
import bench


class Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.headers.get('Authorization') != 'Bearer secret-value':
            return self.send_error(401)
        self.server.calls.append(req)
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for event in [{'choices':[{'delta':{'role':'assistant'}}]},
                      {'choices':[{'delta':{'content':'example answer'}}]},
                      {'choices':[], 'usage':{'completion_tokens':2} if req['model']=='first' else {}}]:
            self.wfile.write(b'data: '+json.dumps(event).encode()+b'\n\n')
            self.wfile.flush()
            time.sleep(.002)
        self.wfile.write(b'data: [DONE]\n\n')

    def log_message(self, *args):
        pass


@contextmanager
def serve(handler, tls=None):
    with ThreadingHTTPServer(('127.0.0.1',0), handler) as http:
        if tls:
            http.socket = tls.wrap_socket(http.socket, server_side=True)
        http.calls = []
        thread = threading.Thread(target=http.serve_forever)
        thread.start()
        try:
            yield http
        finally:
            http.shutdown()
            thread.join()


class WorkflowTest(unittest.TestCase):
    def test_unsaved_model_search_and_probe(self):
        class Catalog(Provider):
            def do_GET(self):
                if self.path!='/v1/models':return self.send_error(404)
                if self.headers.get('Authorization')!='Bearer secret-value':return self.send_error(401)
                self.send_response(200);self.end_headers()
                self.wfile.write(b'{"data":[{"id":"second"},{"id":"first"},{"id":"first"}]}')
        with serve(Catalog) as provider, serve(server.Handler) as app, patch.object(server,'db',side_effect=AssertionError('Draft must not touch database')):
            base=f'http://127.0.0.1:{provider.server_port}'
            def post(action,**fields):
                req=Request(f'http://127.0.0.1:{app.server_port}/api/models/{action}',json.dumps(fields).encode(),{'Content-Type':'application/json'})
                with urlopen(req,timeout=3) as res:return json.load(res)
            chat=base+'/v1/chat/completions'
            for url in (base,base+'/v1/',chat):
                self.assertEqual(post('search',url=url,key='secret-value'),dict(models=['first','second'],url=chat))
            self.assertEqual(post('test',url=base+'/v1',key='secret-value',name='second'),dict(url=chat))
            self.assertEqual([r['model'] for r in provider.calls],['second'])
            for action in ('test','search'):
                with self.assertRaises(HTTPError) as err:post(action,url=chat,key='wrong',name='first')
                self.assertEqual(json.load(err.exception),{'error':'Provider HTTP 401'})

    def test_stop_running_and_waiting(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server,'DB',Path(tmp)/'test.db'), serve(server.Handler) as app:
            server.init()
            with server.db() as c:
                server.save(c,dict(name='test',url='http://localhost/chat'))
            cfg=dict(models=[1],cases=['Chat','Multi-Agent Coding'],repeats=1)
            def rows():
                with server.db() as c:return [dict(r) for r in c.execute('SELECT r.*,s.batch FROM runs r LEFT JOIN slots s ON s.run=r.id ORDER BY r.id')]
            def stop(row):
                req=Request(f'http://127.0.0.1:{app.server_port}/api/runs/stop',json.dumps(row).encode(),{'Content-Type':'application/json'})
                with urlopen(req,timeout=2) as res:self.assertEqual(res.status,202)
            entered,release=threading.Event(),threading.Event()
            def stream(model,msgs,*,output_limit,cancel):
                if 'planner' in msgs[0]['content']:
                    entered.set();release.wait(3);bench.check_stop(cancel)
                return 'done',.01,.02,1
            def wait_idle():
                for _ in range(100):
                    if all(r['status'] not in ('Running','Scheduled','Stopping') for r in rows()):return
                    time.sleep(.01)
                self.fail('Benchmark slot was not released')
            with patch('bench.stream',side_effect=stream) as calls:
                server.launch(cfg);self.assertTrue(entered.wait(2));run=rows()[0]
                with self.assertRaises(HTTPError):stop(dict(run,started='stale'))
                stop(run);self.assertEqual(rows()[0]['status'],'Stopping')
                with self.assertRaises(ValueError):server.launch(cfg)
                release.set();wait_idle();self.assertEqual(rows()[0]['status'],'Stopped');self.assertEqual(calls.call_count,2)
                with server.db() as c:self.assertEqual(c.execute('SELECT count(*) FROM results').fetchone()[0],1)
                with patch.object(server.random,'random',return_value=.5):server.launch(dict(cfg,repeats=3,hours=1))
                stop(rows()[-1]);wait_idle();self.assertTrue(all(r['status']=='Stopped' for r in rows()));self.assertEqual(calls.call_count,2)
                server.launch(dict(cfg,cases=['Chat']));wait_idle();self.assertEqual(rows()[-1]['status'],'Complete')

    @unittest.skipUnless(shutil.which('openssl'), 'OpenSSL CLI needed for temporary HTTPS fixture')
    def test_scoped_tls_certificate(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server,'DB',Path(tmp)/'test.db'):
            server.init()
            key,cert=(Path(tmp)/filename for filename in ('key.pem','server.pem'))
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1',
                            '-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost',
                            '-keyout',str(key),'-out',str(cert)],capture_output=True,check=True)
            pem=cert.read_text()
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); tls.load_cert_chain(cert,key)
            class SecureCatalog(Provider):
                def do_GET(self):
                    if self.path!='/v1/models':return self.send_error(404)
                    if self.headers.get('Authorization')!='Bearer secret-value':return self.send_error(401)
                    self.send_response(200);self.end_headers();self.wfile.write(b'{"data":[{"id":"second"}]}')
            with serve(SecureCatalog,tls) as provider, serve(server.Handler) as app:
                url=f'https://localhost:{provider.server_port}/v1/chat/completions'
                data=dict(name='first',url=url,key='secret-value',trustedCert=pem)
                with server.db() as c:
                    server.save(c,data)
                    server.save(c,dict(id=1,name='first',url=url,keepKey=True))
                    model=dict(c.execute('SELECT * FROM models').fetchone())
                with urlopen(f'http://127.0.0.1:{app.server_port}/api/state') as r:
                    state=json.load(r); self.assertTrue(state['models'][0]['hasCert']); self.assertNotIn('BEGIN CERTIFICATE',json.dumps(state))
                clone=dict(source=1,benchmarkId='Second endpoint',name='second')
                def clone_request(payload, action='clone'):
                    return Request(f'http://127.0.0.1:{app.server_port}/api/models/{action}',json.dumps(payload).encode(),{'Content-Type':'application/json'})
                draft=dict(source=1,name='second',url='http://localhost:1',key='wrong',trustedCert='invalid')
                for action,expected in [('search',dict(url=url,models=['second'])),('test',dict(url=url))]:
                    with urlopen(clone_request(draft,action)) as r:self.assertEqual(json.load(r),expected)
                    with self.assertRaises(HTTPError) as err:urlopen(clone_request(dict(draft,source=999),action))
                    self.assertEqual(err.exception.code,400)
                self.assertEqual([r['model'] for r in provider.calls],['second'])
                with server.db() as c:
                    self.assertEqual([dict(r) for r in c.execute('SELECT * FROM models')],[model])
                    self.assertEqual(c.execute('SELECT COUNT(*) FROM runs').fetchone()[0],0)
                with urlopen(clone_request(clone)) as r:self.assertEqual(json.load(r),{'ok':True})
                for invalid in (clone,dict(clone,source=999),dict(clone,benchmarkId=''),dict(clone,name='')):
                    with self.assertRaises(HTTPError) as err:urlopen(clone_request(invalid))
                    self.assertEqual(err.exception.code,400)
                with server.db() as c:
                    copies=c.execute('SELECT m.*,i.benchmarkId FROM models m JOIN identities i ON i.model=m.id ORDER BY m.id').fetchall()
                    self.assertEqual([(r['name'],r['benchmarkId']) for r in copies],[('first','first'),('second','Second endpoint')])
                    self.assertEqual([(r['url'],r['trustedCert'],r['secret']) for r in copies],[(url,pem,'secret-value')]*2)
                self.assertEqual(bench.measure(model,'Chat',1)['ok'],1)
                # The same public certificate is not trusted globally, and still needs a matching SAN.
                for other in (dict(model,trustedCert=''), dict(model,url=url.replace('localhost','127.0.0.1'))):
                    self.assertIn('TLS certificate verification failed',bench.measure(other,'Chat',1)['errors'][0])
                for invalid in (pem+key.read_text(), 'not a PEM', 'a'*65537):
                    with self.assertRaises(ValueError), server.db() as c:
                        server.save(c,dict(data,id=1,trustedCert=invalid))
                with self.assertRaises(ValueError), server.db() as c:
                    server.save(c,dict(data,id=1,url=url.replace('https:', 'http:')))
                with server.db() as c:
                    server.save(c,dict(data,id=1,trustedCert=''))
                    self.assertEqual(c.execute('SELECT trustedCert FROM models').fetchone()[0],'')

    def test_model_identities(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server,'DB',Path(tmp)/'test.db'), serve(Provider) as provider:
            server.init()
            url=f'http://127.0.0.1:{provider.server_port}/chat'
            with server.db() as c:
                # Legacy rows, including a removed endpoint with historical measurements.
                c.executemany('INSERT INTO models(name,url,secret) VALUES(?,?,?)', [('first',url,'secret-value')]*2)
                c.execute("INSERT INTO results(model,name,metrics) VALUES(3,'archived','{}')")
                c.execute("UPDATE sqlite_sequence SET seq=3 WHERE name='models'")
            server.init();server.init()
            with server.db() as c:
                self.assertEqual([r[0] for r in c.execute('SELECT benchmarkId FROM identities ORDER BY model')],['first','first (2)','archived'])
                server.save(c,dict(name='first',benchmarkId='Another provider',url=url,key='secret-value'))
            with self.assertRaisesRegex(ValueError,'already in use'), server.db() as c:
                server.save(c,dict(name='first',benchmarkId='  FIRST ',url=url))
            with server.db() as c:
                self.assertEqual(c.execute('SELECT COUNT(*) FROM models').fetchone()[0],3)
                model=dict(c.execute('SELECT m.*,i.benchmarkId FROM models m JOIN identities i ON i.model=m.id WHERE m.id=4').fetchone())
            bench.measure(model,'Chat',1)
            self.assertEqual(provider.calls[0]['model'],'first')
            self.assertNotIn('benchmarkId',provider.calls[0])

    def test_schedule_reservation_and_execution(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server,'DB',Path(tmp)/'test.db'), serve(Provider) as provider:
            server.init()
            with server.db() as c:
                server.save(c,dict(name='first',url=f'http://127.0.0.1:{provider.server_port}/chat',key='secret-value'))
            config=dict(models=[1],cases=['Coding'],contextSizes=['Medium'],repeats=3)
            for hours in (None,0,-1,'1',True,169,float('nan')):
                with self.assertRaises(ValueError): server.launch(dict(config,hours=hours))
            # Capture the worker so the reservation can be tested before the first random start.
            with patch('server.threading.Thread') as thread:
                first=server.launch(dict(config,hours=2))
                batch,slots,deadline,models,variants,cancel=thread.call_args.kwargs['args']
                self.assertEqual(slots[0][0],first)
                for i,(_,planned) in enumerate(slots):
                    self.assertLessEqual(deadline-7200+i*2400,planned)
                    self.assertLess(planned,deadline-7200+(i+1)*2400)
                for new in (config,dict(config,hours=1)):
                    with self.assertRaisesRegex(ValueError,'already running or scheduled'):server.launch(new)
            def no_wait(_):
                with self.assertRaises(ValueError):server.launch(config)
            # Replace only the scheduler clock, not the mock HTTP provider's clock.
            with patch('server.time') as clock, patch.object(cancel,'wait',side_effect=no_wait):
                clock.time.return_value=deadline-1
                server.scheduled_worker(batch,slots,deadline,models,variants,cancel)
            self.assertEqual(len(provider.calls),3)
            with server.db() as c:
                self.assertEqual([tuple(r) for r in c.execute('SELECT status,total,repeats FROM runs')],[('Complete',1,1)]*3)
                self.assertEqual(c.execute('SELECT COUNT(DISTINCT run) FROM results').fetchone()[0],3)
            with patch('server.threading.Thread') as thread:
                server.launch(dict(config,hours=1))
                args=thread.call_args.kwargs['args']
            with patch('server.time') as clock:
                clock.time.return_value=args[2]+1
                server.scheduled_worker(*args)
            self.assertEqual(len(provider.calls),3)
            with server.db() as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM runs WHERE status='Missed'").fetchone()[0],3)
            with patch('server.threading.Thread'):
                server.launch(dict(config,hours=1))
            server.init()
            with server.db() as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM runs WHERE status='Interrupted'").fetchone()[0],3)

    def test_context_matrix(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server,'DB',Path(tmp)/'test.db'), serve(Provider) as provider:
            server.init()
            with server.db() as c:
                server.save(c,dict(name='first',url=f'http://127.0.0.1:{provider.server_port}/chat',key='secret-value'))
            config=dict(models=[1],cases=list(bench.CASES),repeats=1)
            for bad in ([], ['Huge'], ['Long','Long']):
                with self.assertRaises(ValueError):
                    server.launch(dict(config,contextSizes=bad))
            run=server.launch(dict(config,contextSizes=list(bench.CONTEXT_SIZES)))
            for _ in range(160):
                with server.db() as c:
                    status,total=c.execute('SELECT status,total FROM runs WHERE id=?',(run,)).fetchone()
                if status!='Running': break
                time.sleep(.025)
            self.assertEqual((status,total),('Complete',10))
            with server.db() as c:
                rows=[json.loads(r[0]) for r in c.execute('SELECT metrics FROM results ORDER BY id')]
            self.assertEqual(len(rows),10)
            self.assertEqual(len(provider.calls),16)
            offset=0
            for row in rows:
                case,size=row['case'],row['contextSize']
                prompts=bench.workload_prompts(case,size)
                n=len(prompts)
                self.assertEqual(row['initialChars'],len(prompts[0]))
                if size=='Short': self.assertEqual(prompts,bench.CASES[case])
                else:
                    self.assertNotEqual(case,'Chat')
                    self.assertTrue(bench.CONTEXT_SIZES[size]<=len(prompts[0])<bench.CONTEXT_SIZES[size]+500)
                for stage,call in enumerate(provider.calls[offset:offset+n]):
                    expected_limit = 2048 if case in ('Coding','Multi-Agent Coding') else 512
                    self.assertEqual(call['max_tokens'],expected_limit)
                    self.assertNotIn('max_completion_tokens',call)
                    self.assertEqual(row['outputLimit'],expected_limit)
                    self.assertEqual(call['messages'][0]['content'],prompts[0])
                    self.assertEqual(len(call['messages']),2*stage+1)
                offset+=n

    def test_openai_request_uses_completion_limit(self):
        messages = [{'role':'user','content':'test'}]
        with patch('bench.build_opener') as opener:
            opener.return_value.open.return_value = io.BytesIO(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
            model = dict(name='gpt-5-mini',url='https://api.openai.com/v1/chat/completions',secret='test')
            self.assertEqual(bench.stream(model, messages)[0], 'ok')
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual(json.loads(req.data), dict(model='gpt-5-mini',messages=messages,stream=True,
                             max_completion_tokens=512,reasoning_effort='minimal',stream_options={'include_usage':True}))
            opener.return_value.open.side_effect=lambda *a,**kw: io.BytesIO(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
            opener.return_value.open.reset_mock()
            for case in ('Coding','Multi-Agent Coding'):
                self.assertFalse(bench.measure(model,case,1)['errors'])
            calls=opener.return_value.open.call_args_list
            self.assertEqual(len(calls),4)
            for call in calls:
                body=json.loads(call.args[0].data)
                self.assertEqual(body['max_completion_tokens'],2048)
                self.assertNotIn('max_tokens',body)

    def test_stream_failures_remain_distinct_in_results(self):
        model = dict(name='gpt-5-mini',url='https://api.openai.com/v1/chat/completions',secret='test')
        cases = [('length', '', 'Token limit reached before any visible text'),
                 ('stop', '', 'Stream completed without visible text'),
                 ('content_filter', '', 'Provider filtered the response before any visible text'),
                 (None, 'partial', 'Stream ended before a completion marker')]
        for reason, content, expected in cases:
            with self.subTest(reason=reason), patch('bench.build_opener') as opener:
                event = dict(choices=[dict(finish_reason=reason,delta=dict(content=content))])
                data = b'data: '+json.dumps(event).encode()+b'\n\n'
                if reason:
                    data += b'data: {"choices":[],"usage":{"completion_tokens":512}}\n\ndata: [DONE]\n\n'
                opener.return_value.open.return_value = io.BytesIO(data)
                result = bench.measure(model,'Chat',1)
                self.assertEqual(result['errors'],[expected])
                self.assertIsNone(result['ttft'])
                self.assertEqual(result['ok'],0)

    def test_dashboard_to_provider_and_history(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(server,'DB',Path(tmp)/'test.db'), serve(Provider) as provider, serve(server.Handler) as app:
            server.init()
            def api(path, body=None):
                req = Request(f'http://127.0.0.1:{app.server_port}/api/{path}',
                              json.dumps(body).encode() if body else None, {'Content-Type':'application/json'})
                with urlopen(req, timeout=5) as res:
                    return json.load(res)

            url = f'http://127.0.0.1:{provider.server_port}/v1/chat/completions'
            for name in ('first','second','invalid-key'):
                api('models',dict(name=name,url=url,key='secret-value' if name!='invalid-key' else 'no'))
            state = api('state')
            self.assertNotIn('secret-value',json.dumps(state))
            api('runs',dict(models=[m['id'] for m in state['models']],cases=state['cases'],repeats=1))
            for _ in range(100):
                state = api('state')
                if state['runs'][0]['status']!='Running': break
                time.sleep(.025)
            self.assertEqual(state['runs'][0]['status'],'Completed with errors')
            self.assertEqual(len(state['results']),12)
            self.assertEqual(len(provider.calls),12)
            self.assertEqual([call['max_tokens'] for call in provider.calls],[512,512,2048,2048,2048,2048]*2)
            self.assertTrue(all('max_completion_tokens' not in call for call in provider.calls))
            self.assertTrue(all('reasoning_effort' not in call for call in provider.calls))
            self.assertEqual(provider.calls[5]['messages'][3],dict(role='assistant',content='example answer'))
            self.assertEqual(len(provider.calls[5]['messages']),5)
            for row in state['results']:
                if row['name']=='invalid-key':
                    self.assertEqual(row['errors'],['Provider HTTP 401'])
                    self.assertIsNone(row['ttft'])
                else:
                    self.assertGreater(row['ttft'],0)
                    self.assertGreater(row['rpm'],0)
                    self.assertEqual(row['tps'] is None,row['name']=='second')
            api('remove',dict(id=1))
            server.init()
            events = api('logs/1')
            self.assertEqual(sum(e['level']=='ERROR' for e in events),4)
            self.assertTrue(any('reviewer: Completed' in e['message'] for e in events))
            self.assertTrue(any('Provider HTTP 401' in e['message'] for e in events))
            for sensitive in ('secret-value', url, 'example answer', server.CASES['Chat'][0]):
                self.assertNotIn(sensitive,json.dumps(events))
            self.assertEqual(api('state')['results'],state['results'])
            run = state['runs'][0]
            with server.db() as c:
                c.execute("INSERT INTO runs(id,started,status,total,repeats) VALUES(2,'later','Running',1,1)")
            for body, code in [(dict(id=2,started='later'),409), (dict(id=1,started='stale'),404)]:
                with self.assertRaises(HTTPError) as err:
                    api('runs/delete',body)
                self.assertEqual(err.exception.code,code)
            models = api('state')['models']
            api('runs/delete',dict(id=run['id'],started=run['started']))
            after = api('state')
            self.assertEqual(after['results'],[])
            self.assertEqual(after['models'],models)
            self.assertEqual([r['id'] for r in after['runs']],[2])
            with server.db() as c:
                self.assertEqual(c.execute('SELECT COUNT(*) FROM events WHERE run=1').fetchone()[0],0)


if __name__ == '__main__':
    unittest.main()