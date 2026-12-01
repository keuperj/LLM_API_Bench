"""Optional documentation tool: run with Playwright and its Chromium installed."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from os import environ
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'docs' / 'screenshots'
CASES = ['Chat', 'Text Comprehension', 'Coding', 'Multi-Agent Coding']


def fixture():
    models = [dict(id=i, name=f'Demo {name}', url=f'https://{name.lower()}.example/v1/chat/completions')
              for i, name in enumerate(('Alpaca', 'Vicuna'), 1)]
    runs, rows = [], []
    for day, drift in enumerate((2, -3, 5, 1, 7), 1):
        started = f'2026-03-{day:02d}T12:00:00Z'
        runs.append(dict(id=day, started=started, total=8, repeats=1, status='Complete'))
        for model in models:
            for i, case in enumerate(CASES):
                tps = 65 - 6*i + 8*model['id'] + drift*(i+1)/2
                rows.append(dict(id=len(rows)+1, model=model['id'], name=model['name'], url=model['url'],
                                 run=day, case=case, started=started, ttft=300-2*tps, tps=tps, rpm=tps/3,
                                 ok=1, attempts=1, errors=[]))
    return dict(models=models, runs=runs[::-1], cases=CASES, results=rows[::-1])


def capture():
    OUT.mkdir(exist_ok=True)
    handler = partial(SimpleHTTPRequestHandler, directory=ROOT/'static')
    with ThreadingHTTPServer(('127.0.0.1', 0), handler) as http, sync_playwright() as pw:
        Thread(target=http.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(executable_path=environ.get('CHROMIUM_PATH'))
        page = browser.new_page(viewport={'width': 1280, 'height': 940}, timezone_id='UTC', locale='en-US')
        page.route('**/api/state', lambda route: route.fulfill(json=fixture()))
        page.goto(f'http://127.0.0.1:{http.server_port}/', wait_until='networkidle')
        assert page.locator('#inventory').inner_text() == '2'
        assert page.locator('footer img').evaluate_all('(imgs) => imgs.every(i => i.complete && i.naturalWidth > 0)')
        page.screenshot(path=OUT/'run-setup.png', full_page=True)
        page.get_by_role('button', name='Results & history').click()
        page.locator('#plot .chart-card').nth(1).screenshot(path=OUT/'comparison.png')
        page.select_option('#metric', 'tps')
        assert page.locator('.history circle').count() == 20
        page.locator('.history').screenshot(path=OUT/'history.png')
        browser.close()
        http.shutdown()


if __name__ == '__main__':
    capture()