"""Fixed workloads and timing for streaming chat-completions endpoints."""
import json
import socket
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, HTTPSHandler, Request


TASK = 'Implement a Python function that merges overlapping integer intervals. Include tests for empty input and touching endpoints.'
CASES = {
    'Chat': ['A friend has one afternoon to learn bread baking. Suggest a short plan and ask a follow-up question.'],
    'Text Comprehension': ['Read this dispatch: The north depot shipped 48 crates on Monday. Eight returned damaged. The south depot shipped 30 on Tuesday, all intact. Only undamaged crates earn a $5 credit. Summarize the events and calculate each depot’s credit, citing the relevant figures.'],
    'Coding': [TASK],
    'Multi-Agent Coding': ['As planner, outline a solution: ' + TASK, 'As implementer, write the code and tests using the plan.', 'As reviewer, inspect the implementation against the task and suggest corrections.'],
}


CONTEXT_SIZES = {'Short': 0, 'Medium': 16000, 'Long': 64000}


def workload_prompts(case, size):
    original = CASES[case]
    if size == 'Short':
        return original
    if case == 'Chat':
        raise ValueError('Chat only supports Short context')
    target = CONTEXT_SIZES[size]
    lines, chars, i = [], 0, 0
    while chars < target:
        i += 1
        if case == 'Text Comprehension':
            depot = ('north', 'south', 'west')[i % 3]
            line = f'Dispatch {i:04d}: {depot} depot shipped {32+i%41} crates; {i%7} returned damaged. Credit: $5 per undamaged crate.'
        else:
            a = (i * 37) % 500
            line = f'Batch {i:04d}: intervals=[({a+6}, {a+12}), ({a}, {a+6}), ({a+3}, {a+4}), ({a+20}, {a+24})]'
        lines.append(line)
        chars += len(line) + 1
    picks = ', '.join(f'{n:04d}' for n in (1, (i+1)//2, i))
    if case == 'Text Comprehension':
        task = f'Using only dispatches {picks}, summarize each shipment and calculate its credit. Cite the dispatch IDs and figures.'
    else:
        task = original[0] + f' Use batches {picks} from the fixture below as three additional test cases with expected outputs.'
    first = '\n'.join(lines) + '\n\n' + task
    return [first, *original[1:]]


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # Never forward a bearer credential to a redirect target.


class BenchmarkStopped(Exception):
    pass


def check_stop(cancel):
    if cancel is not None and cancel.is_set():
        raise BenchmarkStopped()


def provider_opener(model):
    handlers = [NoRedirect()]
    if model.get('trustedCert'):
        context = ssl.create_default_context()
        context.load_verify_locations(cadata=model['trustedCert'])
        handlers.append(HTTPSHandler(context=context))
    return build_opener(*handlers)


def stream(model, messages, *, output_limit=512, cancel=None):
    headers = {'Content-Type': 'application/json', 'Accept': 'text/event-stream'}
    if model['secret']:
        headers['Authorization'] = 'Bearer ' + model['secret']
    body = dict(model=model['name'], messages=messages, stream=True,
                stream_options={'include_usage': True})
    direct_openai = urlsplit(model['url']).hostname == 'api.openai.com'
    body['max_completion_tokens' if direct_openai else 'max_tokens'] = output_limit
    if direct_openai and model['name'] in ('gpt-5-mini', 'gpt-5-mini-2025-08-07'):
        body['reasoning_effort'] = 'minimal'
    req = Request(model['url'], json.dumps(body).encode(), headers)
    opener = provider_opener(model)
    pieces, size, tokens, first, finished = [], 0, None, None, False
    finish_reason = None
    start = time.perf_counter()
    try:
        check_stop(cancel)
        with opener.open(req, timeout=60) as response:
            while True:
                check_stop(cancel)
                line = response.readline(262145)
                if len(line) > 262144 or time.perf_counter() - start > 180:
                    raise ValueError('Stream exceeded safety limits')
                if not line:
                    break
                if not line.startswith(b'data:'):
                    continue
                data = line[5:].strip()
                if data == b'[DONE]':
                    finished = True
                    break
                event = json.loads(data)
                if 'error' in event:
                    raise ValueError('Provider returned a stream error')
                count = (event.get('usage') or {}).get('completion_tokens')
                if type(count) is int and count > 0:
                    tokens = count
                for choice in event.get('choices', []):
                    if choice.get('finish_reason') is not None:
                        finished = True
                        finish_reason = choice['finish_reason']
                    text = choice.get('delta', {}).get('content')
                    if text:
                        if first is None:
                            first = time.perf_counter()
                        size += len(text)
                        if size > 200000:
                            raise ValueError('Output too large')
                        pieces.append(text)
    except HTTPError as exc:
        raise ValueError(f'Provider HTTP {exc.code}') from None
    if not finished:
        raise ValueError('Stream ended before a completion marker')
    if first is None:
        if finish_reason == 'length':
            raise ValueError('Token limit reached before any visible text')
        if finish_reason == 'content_filter':
            raise ValueError('Provider filtered the response before any visible text')
        raise ValueError('Stream completed without visible text')
    return ''.join(pieces), first - start, time.perf_counter() - start, tokens


def failure(exc):
    # Only emit known messages, never provider text or raw exception details.
    safe = {'Stream exceeded safety limits', 'Provider returned a stream error',
            'Output too large', 'Stream ended before a completion marker',
            'Token limit reached before any visible text', 'Stream completed without visible text',
            'Provider filtered the response before any visible text'}
    msg = str(exc)
    if msg in safe or (msg.startswith('Provider HTTP ') and msg[14:].isdigit()):
        return msg
    reason = exc.reason if isinstance(exc, URLError) else exc
    for kind, hint in ((ssl.SSLCertVerificationError, 'TLS certificate verification failed; check the certificate and trusted CA.'),
                       (ssl.SSLError, 'TLS handshake failed; check HTTPS configuration.'),
                       (socket.gaierror, 'DNS lookup failed; check the endpoint hostname.'),
                       (TimeoutError, 'Request timed out waiting for the endpoint.'),
                       (ConnectionRefusedError, 'Connection refused; check the host, port and service.'),
                       (json.JSONDecodeError, 'Invalid JSON in the event stream; check endpoint compatibility.')):
        if isinstance(reason, kind):
            return hint
    return 'Connection or stream format error'


def measure(model, case, repeats, report=None, size='Short', cancel=None):
    prompts = workload_prompts(case, size)
    output_limit = 2048 if case in ('Coding', 'Multi-Agent Coding') else 512
    latencies, errors = [], []
    known_time = token_count = attempts = 0
    start = time.perf_counter()
    logging_time = 0
    for rep in range(1, repeats + 1):
        messages = []
        for stage, prompt in enumerate(prompts):
            check_stop(cancel)
            messages.append(dict(role='user', content=prompt))
            attempts += 1
            label = f'Repetition {rep}/{repeats}'
            if case == 'Multi-Agent Coding':
                label += ' · ' + ('planner', 'implementer', 'reviewer')[stage]
            call_start = time.perf_counter()
            try:
                text, ttft, elapsed, tokens = stream(model, messages, output_limit=output_limit, cancel=cancel)
            except BenchmarkStopped:
                raise
            except Exception as exc:
                check_stop(cancel)
                msg = failure(exc)
                errors.append(msg)
                level, detail = 'ERROR', f'{msg} ({1000*(time.perf_counter()-call_start):.0f} ms)'
            else:
                latencies.append(ttft)
                if tokens is not None:
                    token_count += tokens
                    known_time += elapsed
                messages.append(dict(role='assistant', content=text))
                level, detail = 'INFO', f'Completed in {1000*elapsed:.0f} ms; TTFT {1000*ttft:.0f} ms; completion tokens: {tokens if tokens is not None else "unavailable"}.'
            if report:
                before = time.perf_counter()
                report(level, f'{label}: {detail}')
                logging_time += time.perf_counter() - before
            if level == 'ERROR':
                break
    wall = time.perf_counter() - start - logging_time
    return dict(case=case, contextSize=size, outputLimit=output_limit, initialChars=len(prompts[0]), attempts=attempts, ok=len(latencies), errors=errors,
                ttft=1000 * sum(latencies) / len(latencies) if latencies else None,
                tps=token_count / known_time if known_time else None,
                rpm=60 * len(latencies) / wall)