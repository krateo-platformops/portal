#!/usr/bin/env python3
"""test-composition-reconcile-unread: "Reconcile activity" on a composition's page never shows 0 for a read that did not happen.

The three tiles (Reconciles, p95 duration, Last reconcile) read composition-reconcile-perf, which asks ClickHouse for the composition's reconcile
spans. ClickHouse missing, slow or refusing, or a composition the caller may not list (the stage then makes no call), used to give the same answer as
"no reconcile in the window": {n: 0, p95: null, last: ""}, drawn as "Reconciles 0". This renders compositions-page and checks, over the chart's own jq:

  1. A real answer with no row of spans: read, Reconciles 0, the other two tiles an em dash, no line under them.
  2. A real answer with spans: read, the count, the p95 and the time.
  3. The read failed (an entry in perfError): not read; the three tiles are an em dash (the count is not 0) and the card carries ONE line under them, the catalog sentence for the class of the failure.
  4. No entry at all (the stage made no call): the same as 3, with the "unexpected" sentence; a refused read names access, a 502 or a refused connection names the source.
  5. An entry in perfError next to a `data` list is still not read (an error wins).
  6. A real answer (zero or with spans) draws no such line.
  CONTROL: the filter as it was before (no `read`) gives the SAME output for a failed read as for a real zero, so the tiles could not tell them apart.

Usage: test-composition-reconcile-unread.py. Needs helm and jq. Exit code = failed checks.
"""
import importlib.util, os, re, sys

if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_s = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_s); _s.loader.exec_module(tbi)

fails = []
def expect(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')

docs = tbi.render(os.path.join(REPO, 'helm', 'compositions-page'), ['namespace=krateo-composition'])
CH = tbi.Chart(docs)
RA = next(d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'composition-reconcile-perf')['spec']

# The filter before this change, the control: it never looked at perfError.
OLD = '''(((.perf.data) // [])[0] // {}) as $r | (($r.reconciles // "0") | tonumber) as $n
         | { n: $n, p95: (if $n > 0 then ($r.p95_ms // null) else null end), last: (if $n > 0 then ($r.last_ts // "") else "" end) }'''

ERR = [{'code': 502, 'message': 'bad gateway'}]
ZERO = {'perf': {'data': [{'reconciles': '0', 'p95_ms': 'nan', 'last_ts': '1970-01-01T00:00:00Z'}]}}
SOME = {'perf': {'data': [{'reconciles': '12', 'p95_ms': '830', 'last_ts': '2026-12-24T10:00:00Z'}]}}
FAILED = {'perfError': ERR}
NOENTRY = {}
BOTH = {'perf': {'data': [{'reconciles': '3', 'p95_ms': '10', 'last_ts': '2026-12-24T10:00:00Z'}]}, 'perfError': ERR}

CARD = next(d for d in docs if d.get('kind') == 'Card' and d['metadata']['name'] == 'card-composition-detail-reconcile')
LINE = next(d for d in docs if d.get('kind') == 'Paragraph' and d['metadata']['name'] == 'composition-detail-reconcile-unread')

def tiles(data):
    out = tbi.jq(RA['filter'], data)
    row = {}
    for key, name in (('count', 'composition-reconcile-count'), ('p95', 'composition-reconcile-p95'), ('last', 'composition-reconcile-last')):
        wd = tbi.resolved_widget(CH, 'Statistic', name, out, {}, f'{name} {sorted(data)}')['spec']['widgetData']
        row[key] = wd.get('value')
    card = tbi.resolved_widget(CH, 'Card', 'card-composition-detail-reconcile', out, {}, f'card {sorted(data)}')['spec']['widgetData']
    line = tbi.resolved_widget(CH, 'Paragraph', 'composition-detail-reconcile-unread', out, {}, f'line {sorted(data)}')['spec']['widgetData']
    return out, row, [i['resourceRefId'] for i in card['items']], line.get('textKey')

ROW, UNREADLINE = 'composition-detail-reconcile-row', 'composition-detail-reconcile-unread'
out, t, items, _ = tiles(ZERO)
expect('a real answer with no spans: read', out['read'], True)
expect('a real answer with no spans: 0 and two dashes, no line under them', (t, items), ({'count': 0, 'p95': '—', 'last': '—'}, [ROW]))
out, t, items, _ = tiles(SOME)
expect('a real answer with spans: read, the count, the time, no line', (out['read'], t['count'], t['last'], items), (True, 12, '2026-12-24T10:00:00Z', [ROW]))
expect('a real answer with spans: the p95 is a duration label', t['p95'] not in ('—', '', None), True)
for label, data, slug in (('the read failed', FAILED, 'unreachable'), ('no entry at all', NOENTRY, 'unexpected'), ('an error beside a data list', BOTH, 'unreachable'), ('an unexpected error', {'perfError': [{'code': 500}]}, 'unexpected'),
                          ('access refused', {'perfError': [{'code': 403}]}, 'denied'), ('no answer', {'perfError': ['Get "http://clickhouse:8123/": dial tcp: connection refused']}, 'unreachable')):
    out, t, items, key = tiles(data)
    expect(f'{label}: not read', out['read'], False)
    expect(f'{label}: three dashes, the count is not 0, one line under them', (t, items), ({'count': '—', 'p95': '—', 'last': '—'}, [ROW, UNREADLINE]))
    expect(f'{label}: the sentence is the catalog one for the class', key, f'app.observability.latency-controller.message-failed-{slug}')

# THE CONTROL: before, a failed read and a real zero were the same answer.
a, b = tbi.jq(OLD, FAILED), tbi.jq(OLD, ZERO)
expect('CONTROL (old filter): a failed read gives the same output as a real zero', a == b == {'n': 0, 'p95': None, 'last': ''}, True)

for x in fails:
    print(f'FAIL  {x}')
print(f'{"PASS" if not fails else "FAIL"}: the reconcile tiles show a dash and one line says why for a read that did not happen, 0 only for a real answer ({len(fails)} failure(s))')
sys.exit(min(len(fails), 125))
