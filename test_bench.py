import json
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