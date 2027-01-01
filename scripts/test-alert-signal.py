#!/usr/bin/env python3
"""The alert page draws the alert's signal over the last 24 hours with its threshold, and only ever asks ClickHouse for a count (ALR-3).

alert-signal reads, as the caller, the alert and then the bucketed count it compares (one bucket per evaluation window, 24 hours back).
The alert's `where` is a SQL fragment its author wrote, so the read is strict:
  1. THE QUERY. A count alert with an empty or plain `where` (ServiceName/SeverityText/SpanName/StatusCode, = or !=, plain text, joined by
     AND) gets one query: the right table and time column, the bucket in seconds (at least 60), the `where` in parentheses. Anything
     else (OR, a comment, a semicolon, a quote, a function, a subquery, another column, a number comparison) gets NO query and a reason.
     A metric alert, or an interval outside 1 minute to 1 day, gets none either.
  2. THE DATA. Every bucket of the 24 hours is there, 0 for a quiet one, the one that holds now `partial`; the threshold is carried
     for the dashed line; a failed read is "failed", never an empty chart.
  3. THE WIDGETS. The card draws the chart only when `available`, else the note with its reason's key; the page draws the card.
ALERTS_CHART=<origin/main's chart> is the control: it fails there.

Uses `helm` and `jq`. Exit code = number of failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.environ.get('ALERTS_CHART') or os.path.join(os.path.dirname(HERE), 'helm', 'alerts-page')
RELEASE_NS = 'krateo-alerts-page'
# The caller may create alerts here (the mayCreate stage's answer): a signal is read for no one else (scripts/test-alerts-tenant.py holds that).
CREATOR = {'allowed': True}


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read().replace('version: CHART_VERSION', 'version: 0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--namespace', RELEASE_NS, '--set', 'namespace=krateo-alerts'],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip())
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def get(docs, kind, name):
    return next(d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name)


# ONE clock for the fixtures, the expectations and the filter's jq `now`: read once here and given to jq as its `now`, so no hour or day boundary
# falls between two readings. ALERT_SIGNAL_NOW (ISO 8601, e.g. 2026-12-22T23:59:59Z) pins it to test a boundary.
if os.environ.get('ALERT_SIGNAL_NOW'):
    CLOCK = int(__import__('datetime').datetime.fromisoformat(os.environ['ALERT_SIGNAL_NOW'].replace('Z', '+00:00')).timestamp())
else:
    CLOCK = int(time.time())


def jq(program, data):
    proc = subprocess.run(_jqprog.argv('jq', f'def now: {CLOCK};\n' + program), input=json.dumps(data), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f'jq failed: {proc.stderr.strip()}')
    return json.loads(proc.stdout)


def template(expr):
    expr = ' '.join(expr.split())
    assert expr.startswith('${') and expr.endswith('}'), expr
    return expr[2:-1]


def tmpl(button, path):
    for t in button['spec'].get('widgetDataTemplate') or []:
        if t['forPath'] == path:
            return template(t['expression'])
    return None


def run(button, path, data):
    """The value of a button's widgetDataTemplate at `path` over `data`; None when it has none."""
    expr = tmpl(button, path)
    return None if expr is None else jq(expr, data)


def probe(ra, name, item):
    """(verb, group, resource, namespace, name) a probe asks about, its payload rendered for `item`."""
    step = next((s for s in ra['spec']['api'] if s['name'] == name), None)
    if step is None:
        return None
    body = jq(template(step['payload']) + ' | fromjson', item)
    a = body['spec']['resourceAttributes']
    return (a['verb'], a['group'], a['resource'], a.get('namespace'), a.get('name'))






def main():
    docs = render()
    f = []
    ra = get(docs, 'RESTAction', 'alert-signal')['spec']
    steps = {s['name']: s for s in ra['api']}
    it = steps['series']['dependsOn']['iterator']

    def plan_query(spec):
        al = {'metadata': {'name': 'a1', 'namespace': 'team-a'}, 'spec': spec, 'status': {}}
        out = jq(it, {'name': 'a1', 'namespace': 'team-a', 'alert': al, 'mayCreate': CREATOR})
        return out[0]['q'] if out else None

    good = [({'threshold': 5, 'interval': '5m'}, 'otel_logs', 'TimestampTime', 300, None),
            ({'threshold': 5, 'interval': '5m', 'where': "ServiceName = 'snowplow'"}, 'otel_logs', 'TimestampTime', 300, "ServiceName = 'snowplow'"),
            ({'threshold': 1, 'interval': '30s', 'where': "ServiceName = 'a-b.c/d:e' AND SeverityText != 'INFO'"}, 'otel_logs', 'TimestampTime', 60,
             "ServiceName = 'a-b.c/d:e' AND SeverityText != 'INFO'"),
            ({'threshold': 2, 'interval': '1h', 'source': 'traces', 'where': "SpanName = 'GET /x'"}, 'otel_traces', 'Timestamp', 3600, "SpanName = 'GET /x'")]
    for spec, table, col, b, where in good:
        q = plan_query(spec)
        want_where = f' AND ({where})' if where else ''
        # otel_logs can be partitioned by either time column, so its query bounds both; otel_traces has one.
        also = ' AND Timestamp >= now() - INTERVAL 24 HOUR' if table == 'otel_logs' else ''
        want = (f'SELECT intDiv(toUnixTimestamp({col}), {b}) * {b} AS t, count() AS n FROM {table} WHERE {col} > now() - INTERVAL 24 HOUR{also}{want_where}'
                ' GROUP BY t ORDER BY t FORMAT JSON')
        if q != want:
            f.append(f'query for {spec}: {q!r}')
    evil = ["1=1", "ServiceName = 'x' OR 1=1", "ServiceName = 'x'; DROP TABLE otel_logs", "ServiceName = 'x' -- ", "ServiceName = 'x\\'",
            "ServiceName = ''' OR ''1''=''1'", "length(ServiceName) > 3", "ServiceName IN (SELECT 1)", "Body = 'x'", "SeverityNumber >= 17",
            "ServiceName = 'x' AND (1=1)", "ServiceName = 'x'/*", "ServiceName = 'x' UNION SELECT 1", 'ServiceName = "x"', "servicename = 'x'",
            "ServiceName = 'x'\n OR 1=1", "ServiceName = 'x' AND", "ServiceName like 'x%'"]
    for w in evil:
        q = plan_query({'threshold': 1, 'interval': '5m', 'where': w})
        if q is not None:
            f.append(f'a where of {w!r} reached a query: {q!r}')
    for label, spec in [('metric', {'metricRef': {'name': 'cpu'}, 'interval': '5m'}), ('value', {'value': 'x', 'interval': '5m'}),
                        ('interval over a day', {'interval': '2d'}), ('no interval', {}), ('odd interval', {'interval': 'soon'})]:
        if plan_query(spec) is not None:
            f.append(f'{label}: a query was built')

    prog = ra['filter']
    al = {'metadata': {'name': 'a1', 'namespace': 'team-a'}, 'spec': {'threshold': 5, 'interval': '5m'}, 'status': {}}
    now = CLOCK
    last = now // 300 * 300
    out = jq(prog, {'mayCreate': CREATOR, 'alert': al, 'series': {'data': [{'t': str(last - 600), 'n': '7'}, {'t': str(last), 'n': '2'}]}})
    d = out['data']
    if not (out['available'] and len(d) == 288 and d[-1]['t'] == last and d[-1]['slot'] == 'partial' and d[0]['t'] == last - 287 * 300):
        f.append(f'the grid: available {out["available"]}, {len(d)} points, last {d[-1:]!r}')
    if [x['v'] for x in d[-3:]] != [7, 0, 2] or sum(1 for x in d if x['slot'] == 'partial') != 1:
        f.append(f'the values: {[x["v"] for x in d[-3:]]}')
    if out['threshold'] != 5 or out['max'] < 7:
        f.append(f'threshold {out["threshold"]}, max {out["max"]}')
    quiet = jq(prog, {'mayCreate': CREATOR, 'alert': dict(al, spec={'threshold': 50, 'interval': '5m'}), 'series': {'data': []}})
    if not quiet['available'] or any(x['v'] for x in quiet['data']) or quiet['max'] < 50:
        f.append(f'a quiet alert: {quiet["available"]}, max {quiet["max"]}: the threshold line must be inside the axis')
    failed = jq(prog, {'mayCreate': CREATOR, 'alert': al, 'seriesError': [{'code': 500}]})
    if failed['available'] or failed['reason'] != 'failed' or failed['data']:
        f.append(f'a failed read: {failed["reason"]!r}')
    # NO ANSWER IS NOT A NO: a check that gave no answer is a signal that could not be read (the note with Retry), never `denied`; the series
    # is still not read for it (fails closed), and an explicit no stays `denied`. Controls: the explicit no, and the explicit yes.
    unanswered = jq(prog, {'alert': al, 'mayCreateError': [{'code': 500}]})
    no_key = jq(prog, {'alert': al})
    explicit_no = jq(prog, {'alert': al, 'mayCreate': [{'allowed': False}]})
    for label, o in (('the check failed', unanswered), ('no check result at all', no_key)):
        if o['available'] or o['data'] or o['reason'] != 'failed':
            f.append(f'{label}: reason {o["reason"]!r}, available {o["available"]} (want a failed read, nothing drawn)')
    if explicit_no['reason'] != 'denied' or explicit_no['available'] or explicit_no['data']:
        f.append(f'an explicit no: reason {explicit_no["reason"]!r} (want denied: the control must differ from no answer)')
    if jq(it, {'name': 'a1', 'namespace': 'team-a', 'alert': {'metadata': {'name': 'a1'}, 'spec': {'threshold': 5, 'interval': '5m'}}, 'mayCreateError': [{'code': 500}]}):
        f.append('the telemetry is queried although the check gave no answer (the gate must fail closed)')
    na = jq(prog, {'mayCreate': CREATOR, 'alert': dict(al, spec={'metricRef': {'name': 'cpu'}, 'interval': '5m'})})
    if na['available'] or na['reason'] != 'metric':
        f.append(f'a metric alert: {na["reason"]!r}')
    bad = jq(prog, {'mayCreate': CREATOR, 'alert': dict(al, spec={'threshold': 1, 'interval': '5m', 'where': '1=1'})})
    if bad['available'] or bad['reason'] != 'where':
        f.append(f'an unreadable where: {bad["reason"]!r}')

    card = get(docs, 'Card', 'card-alert-detail-signal')['spec']
    items = template(card['widgetDataTemplate'][0]['expression'])
    if [i['resourceRefId'] for i in jq(items, {'available': True})] != ['alert-detail-signal'] or [i['resourceRefId'] for i in jq(items, {'available': False})] != ['alert-detail-signal-note']:
        f.append('the card does not choose the chart or the note by `available`')
    note = get(docs, 'Alert', 'alert-detail-signal-note')['spec']
    # The note's words come from the RESTAction by its reason, each with its key; a failed read says so (it is not "no chart for this alert").
    cases = {'metric': dict(al, spec={'metricRef': {'name': 'cpu'}, 'interval': '5m'}), 'interval': dict(al, spec={'threshold': 1, 'interval': '2d'}),
             'where': dict(al, spec={'threshold': 1, 'interval': '5m', 'where': '1=1'}), 'failed': al}
    got = {r: jq(prog, dict({'alert': a, 'mayCreate': CREATOR}, **({'seriesError': [{'code': 500}]} if r == 'failed' else {}))) for r, a in cases.items()}
    keys = {r: (o['noteTitleKey'], o['noteTextKey']) for r, o in got.items()}
    if len({k[1] for k in keys.values()}) != 4 or not all(k[1].startswith('app.alerts.detail.signal-note-') for k in keys.values()):
        f.append(f'the note keys: {keys}')
    if keys['failed'][0] != 'app.alerts.detail.signal-note-failed-title' or any(keys[r][0] != 'app.alerts.detail.signal-note-title' for r in ('metric', 'interval', 'where')):
        f.append(f'the note titles: {keys}')
    if (got['failed']['noteTitle'], got['failed']['noteText']) != ('The chart can’t be shown right now', 'The signal could not be read.'):
        f.append(f'the failed note: {got["failed"]["noteTitle"]!r}, {got["failed"]["noteText"]!r}')
    # A failed read is ONE line with Retry beside it (no warning box inside the card); any other reason keeps the note. Retry reads the same RESTAction again (a GET).
    if [i['resourceRefId'] for i in jq(items, {'available': False, 'reason': 'failed'})] != ['alert-detail-signal-failed'] or \
            [i['resourceRefId'] for i in jq(items, {'available': False, 'reason': 'metric'})] != ['alert-detail-signal-note']:
        f.append('a failed read is not one line with Retry, or another reason lost its note')
    rt = get(docs, 'Button', 'alert-detail-signal-retry')['spec']
    act = rt['widgetData']['actions']['rest'][0]
    ref = next(r for r in rt['resourcesRefs']['items'] if r['id'] == act['resourceRefId'])
    if (ref['verb'], ref['resource'], ref['name']) != ('GET', 'restactions', 'alert-signal') or rt['apiRef']['name'] != 'alert-signal':
        f.append(f'the Retry does not read alert-signal again: {ref}')
    chart = get(docs, 'LineChart', 'alert-detail-signal')['spec']
    ann = jq(template(next(t['expression'] for t in chart['widgetDataTemplate'] if t['forPath'] == 'annotations')), {'threshold': 5})
    if ann[0]['type'] != 'lineY' or ann[0]['data'] != [{'v': 5}]:
        f.append(f'the threshold line: {ann}')
    page = template(get(docs, 'Flex', 'page-alert-detail')['spec']['widgetDataTemplate'][0]['expression'])
    ids = [i['resourceRefId'] for i in jq(page, {'sections': {'signal': True}})]
    if 'card-alert-detail-signal' not in ids or ids.index('card-alert-detail-signal') != ids.index('alert-detail-details-card') + 1:
        f.append(f'the page does not draw the signal card after Details: {ids}')
    # A chart that can never be drawn (a metric, an unreadable interval, a where the query cannot hold) leaves the card out altogether.
    if 'card-alert-detail-signal' in [i['resourceRefId'] for i in jq(page, {'sections': {'signal': False}})]:
        f.append('the signal card is drawn for an alert that can have no chart')

    for x in f:
        print(f'FAIL  {x}')
    print(f'{"PASS" if not f else "FAIL"}: the signal is read only for a count with a plain where; the chart, its threshold and its note ({len(f)} failure(s))')
    return min(len(f), 125)


if __name__ == '__main__':
    sys.exit(main())
