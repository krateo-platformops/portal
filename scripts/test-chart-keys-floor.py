#!/usr/bin/env python3
"""Controls for lint-chart-keys-floor.py, over an in-memory release history (no network)."""
import importlib.util, os, sys
if __name__ == "__main__":
    import _args
    _args.check()
here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('floor', os.path.join(here, 'lint-chart-keys-floor.py'))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

A, B, NEW = 'app.demo.header.title', 'app.demo.row.open', 'app.demo.header.subtitle'
HIST = {'1.8.214': ({A}, {A}), '1.8.215': ({A, B}, {A, B}), '1.8.216': ({A, B, NEW}, {A, B})}   # NEW has no Italian text until 1.8.217
HIST['1.8.217'] = ({A, B, NEW}, {A, B, NEW})
D = 'app.demo.row.dropped'
HIST['1.8.214'][0].add(D); HIST['1.8.214'][1].add(D); HIST['1.8.215'][0].add(D); HIST['1.8.215'][1].add(D)   # present at 1.8.214 and 1.8.215, gone from 1.8.216
REL = sorted(HIST, key=m.vkey)
cat = lambda v: HIST[v]
fail = []


def expect(label, got, want):
    if got != want:
        fail.append(f'{label}: got {got!r}, want {want!r}')


expect('a key in both languages passes', m.check('c', {A}, '1.8.214', REL, cat), [])
p = m.check('c', {A, B}, '1.8.214', REL, cat)
expect('floor too low: names chart, key, floor, first release', [(B in x, '1.8.214' in x, 'first release that has it: 1.8.215' in x) for x in p], [(True, True, True)])
p = m.check('c', {NEW}, '1.8.216', REL, cat)
expect('English only is missing in it.json, first release is the one with both', [('it.json' in x and 'en.json' not in x, 'first release that has it: 1.8.217' in x) for x in p], [(True, True)])
p = m.check('c', {'app.demo.never.there'}, '1.8.217', REL, cat)
expect('a key no release has', [('not released yet' in x) for x in p], [True])
expect('keys come from fixture values, not prefixes', sorted(m.fixture_keys({'keyPrefix': 'app.demo.', 'fields': {'W/x': {'title': A}}, 'emitted': {'R/y': [B]}})), sorted([A, B]))
p = m.check('c', {D}, '1.8.214', REL, cat)
expect('a key at the floor and dropped later names the release that dropped it', [('DROPPED in 1.8.216' in y, 'newest release 1.8.217' in y) for y in p], [(True, True)])
expect('a key still in the newest release passes', m.check('c', {A}, '1.8.214', REL, cat), [])
import tempfile, urllib.error
m.CACHE = tempfile.mkdtemp(); m.RETRY_SECONDS = 0
calls = []
def fake404(url, timeout=0):
    calls.append(url)
    raise urllib.error.HTTPError(url, 404, 'Not Found', None, None)
m.urllib.request.urlopen = fake404
expect('a release before the first catalog holds no keys and is not fetched', (m.catalog('1.8.132'), calls), ((set(), set()), []))
try:
    m.catalog('1.8.218'); stopped = 'no stop'
except SystemExit as e:
    stopped = '1.8.218' in str(e)
expect('a tagged release that answers 404 stops the run naming the release, with no empty catalog (so no DROPPED)', stopped, True)
expect('that 404 was retried', len(calls), 4)
expect('that 404 was never cached', os.listdir(m.CACHE), [])
print('FAIL ' + '\nFAIL '.join(fail) if fail else 'chart-keys-floor controls: 11 of 11 passed')
sys.exit(1 if fail else 0)
