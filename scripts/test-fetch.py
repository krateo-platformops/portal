#!/usr/bin/env python3
"""
test-fetch — controls of scripts/_fetch.py, against a server on this machine (no network needed).

Each case starts a tiny HTTP server whose answers are scripted per path, and counts the requests it got:
  a reset twice, then 200            -> the bytes, 3 requests
  a 503 then a 429 then 200          -> the bytes, 3 requests
  always reset                       -> FetchError naming the address and "gave up after 4 attempts", 4 requests
  a 404                              -> FetchError saying it was not retried, exactly 1 request
  a 403                              -> 1 request too
  a Request object (headers kept)    -> the header reaches the server
  the pauses grow                    -> the sleeps are 2, 4, 8 (the real ones, with sleep replaced by a recorder)
  a FetchError is an OSError         -> callers that catch OSError keep catching it
Usage: test-fetch.py. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import http.server
import os
import socket
import sys
import threading
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _fetch

fail = []
checks = [0]


def expect(name, got, want):
    checks[0] += 1
    if got != want:
        fail.append(f'{name}: got {got!r}, want {want!r}')


class Handler(http.server.BaseHTTPRequestHandler):
    script = {}          # path -> list of answers, used in order, the last one repeats
    seen = {}            # path -> number of requests
    headers_seen = {}

    def do_GET(self):
        p = self.path
        Handler.seen[p] = Handler.seen.get(p, 0) + 1
        Handler.headers_seen[p] = self.headers.get('X-Probe')
        steps = Handler.script[p]
        step = steps[min(Handler.seen[p], len(steps)) - 1]
        if step == 'reset':
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        self.send_response(step)
        body = b'payload' if step == 200 else b'no'
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
srv.handle_error = lambda *a: None      # a reset on purpose is not an error worth a traceback
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f'http://127.0.0.1:{srv.server_address[1]}'
slept = []
_fetch._sleep = slept.append


def run(path, steps, target=None):
    Handler.script[path] = steps
    Handler.seen.pop(path, None)
    del slept[:]
    try:
        out = _fetch.fetch(target or base + path, timeout=5)
        return out, None
    except _fetch.FetchError as exc:
        return None, str(exc)


out, err = run('/a', ['reset', 'reset', 200])
expect('reset twice then 200 passes', (out, err, Handler.seen['/a']), (b'payload', None, 3))
expect('the pauses before attempts 2 and 3 are 2 then 4', slept, [2, 4])

out, err = run('/b', [503, 429, 200])
expect('a 503 and a 429 are retried', (out, err, Handler.seen['/b']), (b'payload', None, 3))

out, err = run('/c', ['reset'])
expect('always reset fails after 4 requests', (out, Handler.seen['/c']), (None, 4))
expect('that failure names the address, the attempts and the error', [base + '/c' in err, 'gave up after 4 attempts' in err, 'last error' in err], [True, True, True])
expect('the three pauses are 2, 4, 8', slept, [2, 4, 8])

out, err = run('/d', [404])
expect('a 404 is exactly one request', (out, Handler.seen['/d']), (None, 1))
expect('and says it was not retried and what the answer was', [base + '/d' in err, 'not retried' in err, '404' in err], [True, True, True])
expect('and does not pause', slept, [])

out, err = run('/e', [403])
expect('a 403 is exactly one request', (out, Handler.seen['/e']), (None, 1))

out, err = run('/f', [500])
expect('a 500 that never goes away fails after 4 requests, naming it', (out, Handler.seen['/f'], 'HTTP Error 500' in err), (None, 4, True))

req = urllib.request.Request(base + '/g', headers={'X-Probe': 'kept'})
out, err = run('/g', [200], target=req)
expect('a Request keeps its headers', (out, Handler.headers_seen['/g']), (b'payload', 'kept'))

expect('a FetchError is an OSError', issubclass(_fetch.FetchError, OSError), True)
srv.shutdown()
print('FAIL ' + '\nFAIL '.join(fail) if fail else f'fetch controls: {checks[0]} of {checks[0]} passed')
sys.exit(1 if fail else 0)
