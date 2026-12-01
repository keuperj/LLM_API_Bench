import json
import io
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
def serve(handler):
    with ThreadingHTTPServer(('127.0.0.1',0), handler) as http:
        http.calls = []
        thread = threading.Thread(target=http.serve_forever)
        thread.start()
        try:
            yield http
        finally:
            http.shutdown()
            thread.join()


class WorkflowTest(unittest.TestCase):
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
                batch,slots,deadline,models,variants=thread.call_args.kwargs['args']
                self.assertEqual(slots[0][0],first)
                for i,(_,planned) in enumerate(slots):
                    self.assertLessEqual(deadline-7200+i*2400,planned)
                    self.assertLess(planned,deadline-7200+(i+1)*2400)
                for new in (config,dict(config,hours=1)):
                    with self.assertRaisesRegex(ValueError,'already running or scheduled'):server.launch(new)
            def no_wait(_):
                with self.assertRaises(ValueError):server.launch(config)
            # Replace only the scheduler clock, not the mock HTTP provider's clock.
            with patch('server.time') as clock:
                clock.time.return_value=deadline-1
                clock.sleep.side_effect=no_wait
                server.scheduled_worker(batch,slots,deadline,models,variants)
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
            self.assertTrue(all(call.get('max_tokens')==512 and 'max_completion_tokens' not in call for call in provider.calls))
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