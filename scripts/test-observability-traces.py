#!/usr/bin/env python3
"""
test-observability-traces — the /observability Traces tab and the /observability/traces/{traceId}
page (installer#404), evaluated on span rows shaped like clickstack's otel_traces.

WHAT IT GUARDS. Three RESTActions (obs-traces, obs-trace-facets, obs-trace-detail) put request
text into ClickHouse SQL, and a dozen widgets turn their rows into a span list, filter chips, a
service diagram and a header. `helm template` evaluates none of that jq. This renders the chart,
resolves the RESTActions with test-ra-input-gates' model of snowplow's resolver (iterators,
dependsOn, step filters, continueOnError; each stage PATH rendered by snowplow's own code, see
snowplow-path.py), runs the widgets' own jq over the result, and checks what a reader would see:
  - the span list is newest first, bounded by a time window and LIMIT 200, and each filter reaches
    the SQL as exactly one predicate;
  - the request snowplow dials is encoded exactly once: decoded once it is that SQL (portal 1.8.99
    encoded its WHERE fragments twice, and ClickHouse refused every span-list query);
  - an Error span shows as a red "Error" pill, Ok as "OK", Unset as "Unset";
  - the trace page's Status column says which span failed: the span's HTTP code under any of the
    three keys producers write it (`http.response.status_code`, `http.status_code`, `http.status`),
    then "error" when StatusCode is Error — "403 · error" as a red tag on the failing span, "403" as
    plain text on spans that carried it back Unset, "—" where there is neither;
  - an Error span's red tag carries the span's OTel StatusMessage as its tooltip, cut to 1000
    characters with an ellipsis; no message, or a span that is not Error, means no tooltip;
  - a row opens /observability/traces/<its full trace id>;
  - the trace page's Spans card is a waterfall (visual audit OBS-4, approved charts mockup): each span
    a bar from its start, as long as it lasts, on the trace's scale (offset and width in percent of
    last end - first start, the header's length, which the ruler's end says), indented one level per
    span above it (parentId -> spanId, a loop bounded), red only for Error, its duration after the
    bar and its service as the name's second line; the header's start is a {moment:…} time token;
  - the trace page lists spans in start order with offsets from the first, and draws one node per
    service with an edge wherever a span's ParentSpanId belongs to another service, top to bottom
    in compact cards (it sits in a 9-of-24 column);
  - a TraceId or filter carrying a quote or an SQL fragment makes NO request at all, and every
    request that is made keeps each SQL string literal to the characters its filter allows;
  - the HyperDX link exists only when `observabilityConsoleUrl` is set, and opens /trace/<id>;
  - HyperDX's own spans (`tracesHiddenService`) are left out until chosen, and the bar says so;
  - 64-bit integers read the same whether the server quotes them in FORMAT JSON or not;
  - every new object lives in the chart's namespace, which only `admins` can read;
  - (the Reconciliation tab's last-reconcile dating, once "Last reconcile by composition", is
    obs-reconciliation's now and is guarded by test-observability-a4.py);
  - "Ask Agentiko →": ONE entry point on /observability, in the header, whose prompt is the error
    digest's (top errors, a clean window, or a read that FAILED — obs-error-log-digest's `failed`,
    never "no errors" on a failure) and whose link keeps the page's filters; the trace page's prompt
    (spans, services, wall clock, spans in error) and the component page's (readiness, restarts,
    pod states), each "" when there is nothing read to ask about.

With --crds DIR every widget, as rendered and as resolved, is validated against that frontend-crds
chart; --floor pulls the version observability-page declares as its floor (krateo.io/requires-frontend-crd,
the one lint-pinned-crds.py checks), the oldest frontend-crds the chart must work with. Widget CRDs are strict, so a field the CRD lacks is refused by the apiserver
(authored) or by snowplow (resolved).

Uses the `jq` binary; JQ=gojq runs the same checks on it. Needs `go` and `git` for snowplow's path
renderer (SNOWPLOW_SRC=<checkout> skips the clone of the pinned tag).
Usage: test-observability-traces.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import unquote

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(HERE, '..', 'helm', 'observability-page')


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gates = _load('gates', 'test-ra-input-gates.py')        # snowplow's resolver, modelled
tbi = gates.tbi                                           # render helpers + CRD validation
rownav = _load('rownav', 'test-rownavigateto-f8.py')      # Table.tsx buildRowPath, ported

NS = 'krateo-observability'          # the chart's default page namespace
RELEASE_NS = 'krateo-system'
CONSOLE = 'https://hdx.example.test/'

NEW_WIDGETS = [
    ('Col', 'obs-tab-traces'), ('Paragraph', 'obs-sec-traces-desc'), ('Flex', 'obs-traces-filters'),
    ('Flex', 'obs-traces-service-group'), ('Flex', 'obs-traces-user-group'),
    ('Paragraph', 'obs-traces-service-label'), ('Paragraph', 'obs-traces-user-label'),
    ('Listy', 'obs-traces-service-chips'),
    ('Listy', 'obs-traces-user-chips'), ('Listy', 'obs-traces-status-chips'), ('Listy', 'obs-traces-hidden-note'),
    ('Table', 'obs-traces'),
    ('Flex', 'page-trace-detail'), ('PageHeader', 'trace-detail-page-header'), ('Row', 'trace-detail-grid'),
    ('Flex', 'trace-detail-col-left'), ('Flex', 'trace-detail-col-right'),
    ('Card', 'card-trace-detail-spans'), ('Card', 'card-trace-detail-topology'),
    ('Table', 'trace-detail-spans'), ('FlowChart', 'trace-detail-topology'), ('Markdown', 'trace-detail-note'),
]
CONSOLE_WIDGETS = [('Flex', 'trace-detail-hyperdx'), ('Button', 'trace-detail-hyperdx-link'),
                   ('Paragraph', 'trace-detail-hyperdx-caption')]
NEW_RAS = ['obs-traces', 'obs-trace-facets', 'obs-trace-detail']


def render(console='', sets=(), values=None):
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(CHART, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(text.replace('CHART_VERSION', '0.0.0-dev'))
        cmd = ['helm', 'template', 'observability-page', staged, '--namespace', RELEASE_NS]
        if console:
            cmd += ['--set', f'observabilityConsoleUrl={console}']
        for value in sets:
            cmd += ['--set-string', value]
        if values is not None:      # a values file, so helm's --set parsing cannot alter the value
            vf = os.path.join(tmp, 'values.yaml')
            open(vf, 'w', encoding='utf-8').write(yaml.safe_dump(values))
            cmd += ['-f', vf]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode:
            raise SystemExit(f'helm template failed:\n{proc.stderr.strip()}')
        return tbi.Chart([d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)])


# ---------------------------------------------------------------------------------------------
# Fixtures: ClickHouse FORMAT JSON answers, shaped as the exporter writes otel_traces
# (krateo-platformops/otel-collector clickhouseexporter/exporter_traces.go: Timestamp = span
# start, Duration = End - Start in ns, StatusCode = pdata's "Unset" | "Ok" | "Error", ids as
# lowercase hex). 64-bit integers arrive as JSON strings.
# ---------------------------------------------------------------------------------------------

T0_MS = 1794171146004                      # 2026-11-08 20:52:26.004 UTC
TRACE_A = '4f1c9e2a7b3d4c5e8f9a0b1c2d3ea07e'     # the mockup's agentiko call
TRACE_B = '2a88d0e14b7c4f3a9e6d5c2b1a09c3f0'     # a snowplow call that failed


def ch(rows):
    return {'meta': [], 'data': rows, 'rows': len(rows), 'statistics': {'elapsed': 0.01}}


# Newest first, as `ORDER BY Timestamp DESC` returns them.
LIST_ROWS = [
    {'ts_ms': str(T0_MS), 'svc': 'agentgateway', 'span': 'POST /api/a2a/krateo-system/agentiko',
     'dur_ns': '5810000000', 'sub': 'admin', 'status': 'Unset', 'trace_id': TRACE_A},
    {'ts_ms': str(T0_MS - 92), 'svc': 'snowplow', 'span': 'GET /call restactions/compositions-list',
     'dur_ns': '212400000', 'sub': 'admin', 'status': 'Ok', 'trace_id': '9b30aa55c1d24e6f8a7b6c5d4e3f11c2'},
    {'ts_ms': str(T0_MS - 27574), 'svc': 'agentgateway', 'span': 'POST /llm/v1/chat/completions',
     'dur_ns': '2470000000', 'sub': '', 'status': 'Unset', 'trace_id': 'e7d24c1b9a8f4e3d2c1b0a9f8e7d5a19'},
    {'ts_ms': str(T0_MS - 133886), 'svc': 'snowplow', 'span': 'GET /call restactions/obs-log-stream',
     'dur_ns': '1940000000', 'sub': 'cyberjoker', 'status': 'Error', 'trace_id': TRACE_B},
    {'ts_ms': str(T0_MS - 166001), 'svc': 'agentgateway', 'span': 'POST /api/a2a/krateo-system/incident-agent',
     'dur_ns': '11230000000', 'sub': 'admin', 'status': 'Unset', 'trace_id': '71b5e2d3c4b5a69788776655443309de'},
    {'ts_ms': str(T0_MS - 170000), 'svc': 'snowplow', 'span': 'informer resync',
     'dur_ns': '840000', 'sub': '', 'status': 'Unset', 'trace_id': '0123456789abcdef0123456789abcdef'},
]

US = T0_MS * 1000                          # trace A's start, in microseconds


def span(start_us, sid, parent, svc, name, dur_ns, status='Unset', sub='', http='', msg=''):
    # `http` is the SQL's coalesce over the three HTTP status keys: '' when the span has none.
    # `msg` is StatusMessage: '' when the producer wrote none (every Unset and Ok span on the demo cluster).
    return {'start_us': str(start_us), 'span_id': sid, 'parent_id': parent, 'svc': svc, 'span': name,
            'dur_ns': str(dur_ns), 'status': status, 'msg': msg, 'http': http, 'sub': sub}


# The mockup's trace: the gateway receives the A2A call, agentiko calls the model and k8s-agent back
# out through the gateway. In start order, as `ORDER BY Timestamp ASC` returns them.
TRACE_A_SPANS = [
    span(US,             'a000000000000001', '',                 'agentgateway', 'POST /api/a2a/krateo-system/agentiko', 5810000000, sub='admin'),
    span(US + 4000,      'a000000000000002', 'a000000000000001', 'agentiko',     'message/send',                          5790000000, sub='admin'),
    span(US + 31000,     'a000000000000003', 'a000000000000002', 'agentgateway', 'POST /llm/v1/chat/completions',         2100000000),
    span(US + 2160000,   'a000000000000004', 'a000000000000002', 'agentgateway', 'POST / (x-kagent-host k8s-agent)',      1400000000),
    span(US + 2170000,   'a000000000000005', 'a000000000000004', 'k8s-agent',    'message/send',                          1380000000),
    span(US + 3600000,   'a000000000000006', 'a000000000000005', 'agentgateway', 'POST /llm/v1/chat/completions',         2180000000),
]
# Its root's parent (the portal's browser span) was never exported, so no span has parent_id "".
TRACE_B_SPANS = [
    span(US - 133886000, 'b000000000000001', 'ffffffffffffffff', 'snowplow', 'GET /call restactions/obs-log-stream', 1940000000, 'Error', 'cyberjoker', '500',
         'context deadline exceeded'),
    span(US - 133880000, 'b000000000000002', 'b000000000000001', 'snowplow', 'clickhouse query',                    1900000000, 'Error'),
    span(US - 133000000, 'b000000000000003', 'b000000000000001', 'snowplow', 'jq filter',                           820000),
]
# A widget fetch snowplow refused, as the demo cluster's ClickHouse answered the detail query for trace
# ff5a4879d0c68269b1139c9f397df304: only the browser span is Error; the gateway's two spans and
# snowplow's carry the same 403 with StatusCode Unset. The gateway writes it as `http.status`, the
# others as `http.response.status_code`; the SQL folds both into `http`. Unquoted 64-bit integers,
# as demo-cluster sends them.
TRACE_C = 'ff5a4879d0c68269b1139c9f397df304'
TRACE_C_SPANS = [
    {'start_us': 1794325039029000, 'span_id': '6d0efbb1933ac92e', 'parent_id': '', 'svc': 'krateo-frontend',
     'span': 'krateo.widget.fetch', 'dur_ns': 115000000, 'status': 'Error', 'msg': '', 'http': '403', 'sub': ''},
    {'start_us': 1794325039169499, 'span_id': 'c17089a8861ddd6f', 'parent_id': '6d0efbb1933ac92e',
     'svc': 'krateo-agent-gateway-platform', 'span': 'POST /content/*', 'dur_ns': 69155777, 'status': 'Unset', 'msg': '',
     'http': '403', 'sub': ''},
    {'start_us': 1794325039169950, 'span_id': '25c7e32e998d976e', 'parent_id': 'c17089a8861ddd6f',
     'svc': 'krateo-agent-gateway-platform', 'span': 'POST snowplow.krateo-system.svc.cluster.local:8081',
     'dur_ns': 68638957, 'status': 'Unset', 'msg': '', 'http': '403', 'sub': ''},
    {'start_us': 1794325039180670, 'span_id': 'd47b19fd2666d974', 'parent_id': '25c7e32e998d976e', 'svc': 'snowplow',
     'span': 'POST /call', 'dur_ns': 57521053, 'status': 'Unset', 'msg': '', 'http': '403', 'sub': ''},
]
# An alert reconcile ClickHouse's API throttled, as the demo cluster answered the detail query for trace
# c7cc78dab460075812911fc78b8da08d: the reconcile and observe spans say why (StatusMessage), the
# HTTP GET under them carries only the 429. All three are Error. Unquoted 64-bit integers.
TRACE_D = 'c7cc78dab460075812911fc78b8da08d'
TRACE_D_SPANS = [
    {'start_us': 1794252513790231, 'span_id': '665bc4cc7b3c76cc', 'parent_id': '', 'svc': 'krateo-alert-provider',
     'span': 'alert.reconcile', 'dur_ns': 26615078, 'status': 'Error',
     'msg': 'observe failed: 429 Client Error: Too Many Requests for url: http://krateo-clickstack-api.krateo-system.svc:8000/api/v2/alerts',
     'http': '', 'sub': ''},
    {'start_us': 1794252513790864, 'span_id': '6b005f3662c83ede', 'parent_id': '665bc4cc7b3c76cc', 'svc': 'krateo-alert-provider',
     'span': 'alert.observe', 'dur_ns': 2898398, 'status': 'Error',
     'msg': '429 Client Error: Too Many Requests for url: http://krateo-clickstack-api.krateo-system.svc:8000/api/v2/alerts',
     'http': '', 'sub': ''},
    {'start_us': 1794252513790951, 'span_id': 'b6fcae383f33b1ed', 'parent_id': '6b005f3662c83ede', 'svc': 'krateo-alert-provider',
     'span': 'HTTP GET', 'dur_ns': 2775583, 'status': 'Error', 'msg': '', 'http': '429', 'sub': ''},
]

FACETS = {'services': ch([{'svc': 'agentgateway', 'n': '4120'}, {'svc': 'snowplow', 'n': '2210'},
                          {'svc': 'composition-dynamic-controller', 'n': '310'}]),
          'users': ch([{'sub': 'admin', 'n': '3900'}, {'sub': 'cyberjoker', 'n': '120'}])}


# ---------------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------------

CH_PREFIX = '/?wait_end_of_query=1&query='


def sql_of(path):
    # The three Telemetry/Traces ClickHouse reads carry wait_end_of_query=1 (see the check below); the
    # others still dial a bare /?query=.
    for pre in (CH_PREFIX, '/?query='):
        if path.startswith(pre):
            return unquote(path[len(pre):])
    raise AssertionError(path)


def resolve(chart, name, extras, responses):
    return gates.resolve(chart.get('RESTAction', name), extras, responses)


def cells(row):
    return {c['valueKey']: c for c in row}


def expect(problems, label, got, want):
    if got != want:
        problems.append(f'{label}: got {got!r}, want {want!r}')


HIDE = " AND ServiceName != 'krateo-observability'"      # the default tracesHiddenService
LIST_SQL = ("SELECT toUnixTimestamp64Milli(Timestamp) AS ts_ms, ServiceName AS svc, SpanName AS span, "
            "Duration AS dur_ns, SpanAttributes['jwt.sub'] AS sub, StatusCode AS status, TraceId AS trace_id "
            "FROM otel_traces WHERE Timestamp > now() - INTERVAL {window}{cond} "
            "ORDER BY Timestamp DESC LIMIT 200 FORMAT JSON")
DETAIL_SQL = ("SELECT toUnixTimestamp64Micro(Timestamp) AS start_us, SpanId AS span_id, ParentSpanId AS parent_id, "
              "ServiceName AS svc, SpanName AS span, Duration AS dur_ns, StatusCode AS status, "
              "StatusMessage AS msg, coalesce(nullIf(SpanAttributes['http.response.status_code'], ''), "
              "nullIf(SpanAttributes['http.status_code'], ''), SpanAttributes['http.status']) AS http, "
              "SpanAttributes['jwt.sub'] AS sub FROM otel_traces WHERE TraceId = '{tid}' "
              "AND Timestamp > now() - INTERVAL 7 DAY ORDER BY Timestamp ASC, SpanId ASC LIMIT 1000 FORMAT JSON")


def literals_are_closed(sql):
    """Every single quote in the SQL opens or closes a literal, and each literal holds only the
    characters some filter allows. A value that escaped its literal shows up as an odd quote count,
    or as SQL inside one."""
    if sql.count("'") % 2:
        return False
    return all(re.fullmatch(r"[A-Za-z0-9._@:+=/-]*", lit) for lit in re.findall(r"'([^']*)'", sql))


# ---------------------------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------------------------

def check_span_list_is_newest_first_and_bounded(c):
    p = []
    reqs, _, out = resolve(c, 'obs-traces', {}, {'spans': ch(LIST_ROWS)})
    expect(p, 'no filters: one request', len(reqs), 1)
    expect(p, 'no filters: the SQL', sql_of(reqs[0][1]), LIST_SQL.format(window='24 HOUR', cond=HIDE))
    for rng, window in [('1h', '1 HOUR'), ('6h', '6 HOUR'), ('24h', '24 HOUR'), ('7d', '7 DAY'), ('30d', '24 HOUR')]:
        r, _, _ = resolve(c, 'obs-traces', {'range': rng}, {'spans': ch([])})
        expect(p, f'range={rng}: the window', sql_of(r[0][1]), LIST_SQL.format(window=window, cond=HIDE))
    rows = tbi.resolved_widget(c, 'Table', 'obs-traces', out, {}, 'obs-traces (6 spans)')['spec']['widgetData']['dataSource']
    times = [cells(r)['time']['stringValue'] for r in rows]
    expect(p, 'rows keep the newest-first order', times, sorted(times, reverse=True))
    first = cells(rows[0])
    expect(p, 'time is UTC with milliseconds', first['time']['stringValue'], '2026-11-08 20:52:26.004')
    expect(p, 'service', first['service']['stringValue'], 'agentgateway')
    expect(p, 'span name', first['span']['stringValue'], 'POST /api/a2a/krateo-system/agentiko')
    expect(p, 'user is jwt.sub', first['user']['stringValue'], 'admin')
    expect(p, 'trace column is shortened', first['trace']['stringValue'], '4f1c…a07e')
    expect(p, 'a span with no jwt.sub', cells(rows[2])['user']['stringValue'], '—')
    expect(p, 'durations', [cells(r)['duration']['stringValue'] for r in rows],
           ['5.81 s', '212 ms', '2.47 s', '1.94 s', '11.2 s', '840 µs'])
    table = c.get('Table', 'obs-traces')['spec']['widgetData']
    expect(p, 'row click target', rownav.build_row_path(table['rowNavigateTo'], rows[0]), f'/observability/traces/{TRACE_A}')
    expect(p, 'columns', [col['title'] for col in table['columns']],
           ['Time (UTC)', 'Service', 'Span', 'Duration', 'User (AI calls)', 'Status', 'Trace'])
    expect(p, 'pages of 25 over the bounded set', table.get('pagination'), {'pageSize': 25, 'hideOnSinglePage': True})
    return p


def check_error_status_shows_as_an_error(c):
    p = []
    _, _, out = resolve(c, 'obs-traces', {}, {'spans': ch(LIST_ROWS)})
    rows = tbi.widget(c, 'Table', 'obs-traces', 'dataSource', out, {})
    pills = {cells(r)['traceId']['stringValue']: (cells(r)['status']['kind'], cells(r)['status']['stringValue'],
                                                  cells(r)['status']['color']) for r in rows}
    expect(p, 'Error span', pills[TRACE_B], ('tag', 'Error', 'red'))
    expect(p, 'Ok span', pills['9b30aa55c1d24e6f8a7b6c5d4e3f11c2'], ('tag', 'OK', 'green'))
    expect(p, 'Unset span is not dressed as OK', pills[TRACE_A], ('tag', 'No status', 'gray'))
    _, _, det = resolve(c, 'obs-trace-detail', {'traceId': TRACE_B}, {'spans': ch(TRACE_B_SPANS)})
    tags = tbi.widget(c, 'PageHeader', 'trace-detail-page-header', 'tags', det, {'traceId': TRACE_B})
    expect(p, 'a trace with an Error span', tags, [{'label': 'Error', 'color': 'red'}])
    nodes = tbi.widget(c, 'FlowChart', 'trace-detail-topology', 'data', det, {'traceId': TRACE_B})
    expect(p, 'the service node counts its error spans', [n['detail'] for n in nodes], ['3 spans · 2 errors'])
    _, _, det = resolve(c, 'obs-trace-detail', {'traceId': TRACE_A}, {'spans': ch(TRACE_A_SPANS)})
    tags = tbi.widget(c, 'PageHeader', 'trace-detail-page-header', 'tags', det, {'traceId': TRACE_A})
    # OBS-4: the list drew this trace's span "Unset" and the trace page "OK". The page now says the
    # trace's status in the list's words, with the list's mapping.
    expect(p, 'a trace whose every span is Unset says Unset, as the list does', tags, [{'label': 'No status', 'labelKey': 'app.observability.trace.status-none', 'color': 'gray'}])
    ok = [dict(s, status='Ok') if s['span_id'] == 'a000000000000001' else s for s in TRACE_A_SPANS]
    _, _, det = resolve(c, 'obs-trace-detail', {'traceId': TRACE_A}, {'spans': ch(ok)})
    tags = tbi.widget(c, 'PageHeader', 'trace-detail-page-header', 'tags', det, {'traceId': TRACE_A})
    expect(p, 'a trace with an Ok span and no Error span', tags, [{'label': 'OK', 'color': 'green'}])
    return p


def check_span_status_says_which_span_failed(c):
    """The trace page's Status column: the HTTP code where the span has one, then "error" when its
    StatusCode is Error. Only the Error span is a red tag, so the failing span is the one that
    stands out; a span that only carried the 403 back reads "403", and one with neither "—"."""
    p = []

    def status(tid, spans):
        _, _, out = resolve(c, 'obs-trace-detail', {'traceId': tid}, {'spans': ch(spans)})
        rows = tbi.resolved_widget(c, 'Table', 'trace-detail-spans', out, {'traceId': tid},
                                   f'trace-detail-spans (status, {tid[:4]})')['spec']['widgetData']['dataSource']
        return [(cells(r)['span']['stringValue'],) + tuple(cells(r)['status'].get(k) for k in ('kind', 'stringValue', 'color'))
                for r in rows]

    expect(p, 'a widget fetch snowplow refused (demo-cluster trace ff5a…f304)', status(TRACE_C, TRACE_C_SPANS), [
        ('krateo.widget.fetch', 'tag', '403 · error', 'red'),
        ('POST /content/*', 'jsonSchemaType', '403', None),
        ('POST snowplow.krateo-system.svc.cluster.local:8081', 'jsonSchemaType', '403', None),
        ('POST /call', 'jsonSchemaType', '403', None)])
    expect(p, 'an Error span with no HTTP code still says error', status(TRACE_B, TRACE_B_SPANS), [
        ('GET /call restactions/obs-log-stream', 'tag', '500 · error', 'red'),
        ('clickhouse query', 'tag', 'error', 'red'),
        ('jq filter', 'jsonSchemaType', '—', None)])
    expect(p, 'Ok is not dressed as an error', status(TRACE_A, [span(US, 'a000000000000001', '', 'snowplow', 'GET /call', 1000, 'Ok', http='200')]),
           [('GET /call', 'jsonSchemaType', '200', None)])
    expect(p, 'a row from a ClickHouse without the http column', status(TRACE_A, [{k: v for k, v in TRACE_A_SPANS[0].items() if k != 'http'}]),
           [('POST /api/a2a/krateo-system/agentiko', 'jsonSchemaType', '—', None)])
    cols = [col['title'] for col in c.get('Table', 'trace-detail-spans')['spec']['widgetData']['columns']]
    expect(p, 'columns (no Service, Start or Duration: the waterfall says them)', cols, ['Span', 'Timeline', 'Status'])
    reqs, _, _ = resolve(c, 'obs-trace-detail', {'traceId': TRACE_C}, {'spans': ch(TRACE_C_SPANS)})
    expect(p, 'the SQL reads all three HTTP status keys', [sql_of(r[1]) for r in reqs], [DETAIL_SQL.format(tid=TRACE_C)])
    return p


TOOLTIP_CAP = 1000


def check_error_tag_tooltip_is_the_status_message(c):
    """An Error span's red Status tag carries the span's StatusMessage as its tooltip (frontend
    #681's cell `tooltip`), cut to 1000 characters with the last an ellipsis. No message means no
    tooltip key at all — not an empty one — and no other cell, nor a span that is not Error, ever
    gets the message, even when its producer wrote one. The waterfall bar's own tooltip is its timing
    ("starts at 4 ms, lasts 5.79 s", the mockup's hover), never the message."""
    p = []

    def view(tid, spans):
        _, _, out = resolve(c, 'obs-trace-detail', {'traceId': tid}, {'spans': ch(spans)})
        rows = tbi.resolved_widget(c, 'Table', 'trace-detail-spans', out, {'traceId': tid},
                                   f'trace-detail-spans (tooltip, {tid[:4]})')['spec']['widgetData']['dataSource']
        for r in rows:
            for cell in r:
                if cell['valueKey'] == 'timeline':
                    if not re.fullmatch(r'starts at \S+ \S+, lasts \S+ \S+', cell.get('tooltip', '')):
                        p.append(f'the bar\'s tooltip is not its timing: {cell.get("tooltip")!r}')
                elif cell['valueKey'] != 'status' and 'tooltip' in cell:
                    p.append(f'{cell["valueKey"]} cell has a tooltip: {cell["tooltip"]!r}')
        return [(cells(r)['span']['stringValue'], cells(r)['status']['kind'], cells(r)['status']['stringValue'],
                 cells(r)['status'].get('tooltip', 'NO TOOLTIP')) for r in rows]

    throttled = 'Too Many Requests for url: http://krateo-clickstack-api.krateo-system.svc:8000/api/v2/alerts'
    expect(p, 'an alert reconcile ClickHouse throttled (demo-cluster trace c7cc…08d)', view(TRACE_D, TRACE_D_SPANS), [
        ('alert.reconcile', 'tag', 'error', 'observe failed: 429 Client Error: ' + throttled),
        ('alert.observe', 'tag', 'error', '429 Client Error: ' + throttled),
        ('HTTP GET', 'tag', '429 · error', 'NO TOOLTIP')])
    expect(p, 'the message on the failing call, none on its silent Error child', view(TRACE_B, TRACE_B_SPANS), [
        ('GET /call restactions/obs-log-stream', 'tag', '500 · error', 'context deadline exceeded'),
        ('clickhouse query', 'tag', 'error', 'NO TOOLTIP'),
        ('jq filter', 'jsonSchemaType', '—', 'NO TOOLTIP')])
    expect(p, 'an Error span with no message (demo-cluster trace ff5a…f304)', [t[3] for t in view(TRACE_C, TRACE_C_SPANS)],
           ['NO TOOLTIP'] * 4)
    expect(p, 'a span that is not Error gets none, even with a message',
           view(TRACE_A, [span(US, 'a000000000000001', '', 'snowplow', 'GET /call', 1000, 'Unset', http='200', msg='retrying'),
                          span(US + 1, 'a000000000000002', '', 'snowplow', 'GET /call', 1000, 'Ok', msg='done')]),
           [('GET /call', 'jsonSchemaType', '200', 'NO TOOLTIP'), ('GET /call', 'jsonSchemaType', '—', 'NO TOOLTIP')])
    expect(p, 'a row from a ClickHouse without the msg column',
           view(TRACE_B, [{k: v for k, v in TRACE_B_SPANS[0].items() if k != 'msg'}])[0][3], 'NO TOOLTIP')
    # At the cap and past it. Multi-byte characters, so a byte-counting cut would show: the cap is
    # in characters, as the tooltip reads them.
    for n, label in [(TOOLTIP_CAP, 'exactly 1000 characters is kept whole'),
                     (TOOLTIP_CAP + 1, '1001 characters'), (1173, "1173 characters (the demo cluster's longest)"), (20000, '20000 characters')]:
        msg = ('é' * 7 + ' ') * (n // 8) + 'x' * (n % 8)
        assert len(msg) == n
        got = view(TRACE_B, [span(US, 'b000000000000001', '', 'snowplow', 'GET /call', 1000, 'Error', msg=msg)])[0][3]
        want = msg if n <= TOOLTIP_CAP else msg[:TOOLTIP_CAP - 1] + '…'
        expect(p, f'{label}: tooltip length', len(got), min(n, TOOLTIP_CAP))
        expect(p, f'{label}: tooltip text', got, want)
    _, _, out = resolve(c, 'obs-trace-detail', {'traceId': TRACE_D}, {'spans': ch(TRACE_D_SPANS)})
    expect(p, 'the RA carries the message on each span', [s.get('message') for s in out['spans']],
           [TRACE_D_SPANS[0]['msg'], TRACE_D_SPANS[1]['msg'], ''])
    reqs, _, _ = resolve(c, 'obs-trace-detail', {'traceId': TRACE_D}, {'spans': ch(TRACE_D_SPANS)})
    expect(p, 'the SQL reads StatusMessage', [sql_of(r[1]) for r in reqs], [DETAIL_SQL.format(tid=TRACE_D)])
    return p


def check_filters_reach_the_sql_as_one_predicate_each(c):
    p = []
    cases = [
        ({'traceService': 'composition-dynamic-controller'}, " AND ServiceName = 'composition-dynamic-controller'"),
        ({'traceUser': 'cyberjoker'}, HIDE + " AND SpanAttributes['jwt.sub'] = 'cyberjoker'"),
        ({'traceUser': 'system:serviceaccount:krateo-system:snowplow'},
         HIDE + " AND SpanAttributes['jwt.sub'] = 'system:serviceaccount:krateo-system:snowplow'"),
        ({'traceUser': 'CgVhZG1pbhIF+bG9j/YWw='}, HIDE + " AND SpanAttributes['jwt.sub'] = 'CgVhZG1pbhIF+bG9j/YWw='"),
        ({'traceUser': 'jordan.lee@example.com'}, HIDE + " AND SpanAttributes['jwt.sub'] = 'jordan.lee@example.com'"),
        ({'traceStatus': 'Error'}, HIDE + " AND StatusCode = 'Error'"),
        ({'traceService': 'snowplow', 'traceUser': 'admin', 'traceStatus': 'Ok', 'range': '1h'},
         " AND ServiceName = 'snowplow' AND SpanAttributes['jwt.sub'] = 'admin' AND StatusCode = 'Ok'"),
    ]
    for extras, cond in cases:
        reqs, _, out = resolve(c, 'obs-traces', extras, {'spans': ch([])})
        window = '1 HOUR' if extras.get('range') == '1h' else '24 HOUR'
        expect(p, f'{extras}', [sql_of(r[1]) for r in reqs], [LIST_SQL.format(window=window, cond=cond)])
        expect(p, f'{extras}: nothing rejected', out['rejected'], [])
        if reqs and '+' in reqs[0][1]:
            p.append(f'{extras}: a literal + reached the URL, where it reads as a space')
    return p


def check_requests_are_encoded_exactly_once(c):
    """What ClickHouse decodes is the SQL, once. snowplow escapes every value spliced into a path's
    query (snowplow#1123), `%` included, so a fragment that arrives already %-encoded is sent as
    `%2520`: portal 1.8.99 built its WHERE fragments in the iterator and ClickHouse received
    `INTERVAL 24%20HOUR%20AND%20ServiceName…`. The path here is snowplow's own rendering
    (snowplow-path.py), so this reads the request it actually dials: decoded once, it is exactly
    the intended SQL; decoded again, nothing changes (no escape survived the first decode); and it
    carries no `%25`, no space and no bare `+`, which ClickHouse would read as a space."""
    p = []
    user = 'CgVhZG1pbhIF+bG9j/YWw='          # an OIDC subject: base64 `+`, `/`, `=`
    cases = [
        ('obs-traces', {}, LIST_SQL.format(window='24 HOUR', cond=HIDE)),
        ('obs-traces', {'range': '7d'}, LIST_SQL.format(window='7 DAY', cond=HIDE)),
        ('obs-traces', {'traceService': 'snowplow'}, LIST_SQL.format(window='24 HOUR', cond=" AND ServiceName = 'snowplow'")),
        ('obs-traces', {'traceUser': user},
         LIST_SQL.format(window='24 HOUR', cond=HIDE + f" AND SpanAttributes['jwt.sub'] = '{user}'")),
        ('obs-traces', {'traceUser': 'x+y/z=@:.-_'},
         LIST_SQL.format(window='24 HOUR', cond=HIDE + " AND SpanAttributes['jwt.sub'] = 'x+y/z=@:.-_'")),
        ('obs-traces', {'traceStatus': 'Error'}, LIST_SQL.format(window='24 HOUR', cond=HIDE + " AND StatusCode = 'Error'")),
        ('obs-traces', {'traceService': 'snowplow', 'traceUser': user, 'traceStatus': 'Ok', 'range': '1h'},
         LIST_SQL.format(window='1 HOUR', cond=" AND ServiceName = 'snowplow'"
                                               f" AND SpanAttributes['jwt.sub'] = '{user}' AND StatusCode = 'Ok'")),
        ('obs-trace-detail', {'traceId': TRACE_A}, DETAIL_SQL.format(tid=TRACE_A)),
    ]
    for ra, extras, want in cases:
        reqs, _, _ = resolve(c, ra, extras, {'spans': ch([])})
        if len(reqs) != 1:
            p.append(f'{ra} {extras}: {len(reqs)} requests, want 1')
            continue
        raw = reqs[0][1]
        once = sql_of(raw)
        expect(p, f'{ra} {extras}: decoded once', once, want)
        if unquote(once) != once:
            p.append(f'{ra} {extras}: an escape survived one decode (encoded twice): {once!r}')
        for bad, why in [('%25', 'an escaped %'), (' ', 'a space'), ('+', 'a bare +')]:
            if bad in raw:
                p.append(f'{ra} {extras}: the request carries {why}: {raw!r}')
    for _, path, _ in resolve(c, 'obs-trace-facets', {'range': '6h'}, FACETS)[0]:
        if unquote(sql_of(path)) != sql_of(path) or '%25' in path:
            p.append(f'obs-trace-facets: encoded twice: {sql_of(path)!r}')
    return p


INJECTIONS = ["x' OR '1'='1", "a'b", "snow\\plow", "snow plow", "admin'--", "admin%27", "1; DROP TABLE otel_traces",
              "a'); SELECT * FROM system.users; --", "Error' OR StatusCode != '", "’quote", ""]


def check_injection_is_refused(c):
    p = []
    for bad in INJECTIONS[:-1]:
        for key, name in [('traceService', 'service'), ('traceUser', 'user'), ('traceStatus', 'status')]:
            reqs, _, out = resolve(c, 'obs-traces', {key: bad}, {'spans': ch(LIST_ROWS)})
            expect(p, f'{key}={bad!r}: requests', reqs, [])
            expect(p, f'{key}={bad!r}: rows', out['rows'], [])
            expect(p, f'{key}={bad!r}: rejected', out['rejected'], [name])
    for bad in INJECTIONS + ['4f1c9e2a7b3d4c5e8f9a0b1c2d3ea07', TRACE_A + '0', TRACE_A[:31] + 'g',
                             TRACE_A[:30] + "'#", f"{TRACE_A}' OR '1'='1"]:
        reqs, _, out = resolve(c, 'obs-trace-detail', {'traceId': bad}, {'spans': ch(TRACE_A_SPANS)})
        expect(p, f'traceId={bad!r}: requests', reqs, [])
        expect(p, f'traceId={bad!r}: valid', out['valid'], False)
        expect(p, f'traceId={bad!r}: echoed', out['traceId'], '')
        hdr = tbi.resolved_widget(c, 'PageHeader', 'trace-detail-page-header', out, {'traceId': bad},
                                  f'trace-detail-page-header (traceId={bad!r})')['spec']['widgetData']
        expect(p, f'traceId={bad!r}: header pill', hdr['tags'], [{'label': 'Not a trace id', 'labelKey': 'app.observability.trace.not-an-id', 'color': 'gray'}])
    reqs, _, out = resolve(c, 'obs-trace-detail', {'traceId': TRACE_A.upper()}, {'spans': ch(TRACE_A_SPANS)})
    expect(p, 'an upper-case id is the same trace', [sql_of(r[1]) for r in reqs], [DETAIL_SQL.format(tid=TRACE_A)])
    # Whatever IS requested keeps every literal closed, across every accepted value above.
    for extras in [{'traceService': 'a.b-c_d'}, {'traceUser': 'x+y/z=@:.-_'}, {'traceStatus': 'Unset'}, {}]:
        for _, path, _ in resolve(c, 'obs-traces', extras, {'spans': ch([])})[0]:
            if not literals_are_closed(sql_of(path)):
                p.append(f'{extras}: a literal is not closed in {sql_of(path)!r}')
    for _, path, _ in resolve(c, 'obs-trace-detail', {'traceId': TRACE_A}, {'spans': ch([])})[0]:
        if not literals_are_closed(sql_of(path)):
            p.append(f'detail: a literal is not closed in {sql_of(path)!r}')
    # The facets read only ?range, through a four-way match: request text never reaches their SQL.
    for rng in ["24h' OR 1=1", '7d', '']:
        for _, path, _ in resolve(c, 'obs-trace-facets', {'range': rng, 'traceService': "x'"}, FACETS)[0]:
            if "OR 1=1" in sql_of(path) or "x'" in sql_of(path) or not literals_are_closed(sql_of(path)):
                p.append(f'facets range={rng!r}: request text reached the SQL: {sql_of(path)!r}')
    return p


def check_trace_page_lists_spans_in_start_order(c):
    p = []
    reqs, _, out = resolve(c, 'obs-trace-detail', {'traceId': TRACE_A}, {'spans': ch(TRACE_A_SPANS)})
    expect(p, 'the SQL', [sql_of(r[1]) for r in reqs], [DETAIL_SQL.format(tid=TRACE_A)])
    ex = {'traceId': TRACE_A}
    rows = tbi.resolved_widget(c, 'Table', 'trace-detail-spans', out, ex, 'trace-detail-spans (trace A)')['spec']['widgetData']['dataSource']
    got = [(cells(r)['span']['secondaryText'], cells(r)['span']['stringValue'], cells(r)['timeline']['tooltip'],
            cells(r)['timeline']['stringValue']) for r in rows]
    expect(p, 'span list: service under the name; the start and the duration on the bar', got, [
        ('agentgateway', 'POST /api/a2a/krateo-system/agentiko', 'starts at 0 ms, lasts 5.81 s', '5.81 s'),
        ('agentiko', 'message/send', 'starts at 4 ms, lasts 5.79 s', '5.79 s'),
        ('agentgateway', 'POST /llm/v1/chat/completions', 'starts at 31 ms, lasts 2.10 s', '2.10 s'),
        ('agentgateway', 'POST / (x-kagent-host k8s-agent)', 'starts at 2.16 s, lasts 1.40 s', '1.40 s'),
        ('k8s-agent', 'message/send', 'starts at 2.17 s, lasts 1.38 s', '1.38 s'),
        ('agentgateway', 'POST /llm/v1/chat/completions', 'starts at 3.60 s, lasts 2.18 s', '2.18 s')])
    hdr = tbi.resolved_widget(c, 'PageHeader', 'trace-detail-page-header', out, ex, 'trace-detail-page-header (trace A)')['spec']['widgetData']
    expect(p, 'header title', hdr['title'], 'Trace 4f1c…a07e')
    # OBS-4: the start is a time token the browser writes in the viewer's zone (frontend #803), not UTC.
    expect(p, 'header subtitle', hdr['subtitle'], 'admin · {moment:2026-11-08T20:52:26.004Z} · 5.81 s · 6 spans')
    expect(p, 'the start is a token the frontend reads', [m.group(1) for m in TIME_TOKEN_RE.finditer(hdr['subtitle'])], ['moment'])
    _, _, out_b = resolve(c, 'obs-trace-detail', {'traceId': TRACE_B}, {'spans': ch(TRACE_B_SPANS)})
    hdr = tbi.widget(c, 'PageHeader', 'trace-detail-page-header', 'subtitle', out_b, {'traceId': TRACE_B})
    expect(p, 'root whose parent was not exported', hdr, 'cyberjoker · {moment:2026-11-08T20:50:12.118Z} · 1.94 s · 3 spans')
    _, _, none = resolve(c, 'obs-trace-detail', {'traceId': TRACE_A}, {'spans': ch([])})
    hdr = tbi.resolved_widget(c, 'PageHeader', 'trace-detail-page-header', none, ex, 'trace-detail-page-header (not found)')['spec']['widgetData']
    expect(p, 'not found', (hdr['tags'], hdr['subtitle']),
           ([{'label': 'Not found', 'labelKey': 'app.observability.trace.not-found', 'color': 'gray'}], 'No span with this trace id in the last 7 days.'))
    _, _, down = resolve(c, 'obs-trace-detail', {'traceId': TRACE_A}, {})
    hdr = tbi.widget(c, 'PageHeader', 'trace-detail-page-header', 'tags', down, ex)
    expect(p, 'ClickHouse down is not "not found"', hdr, [{'label': 'Unreadable', 'labelKey': 'app.observability.trace.unreadable', 'color': 'gray'}])
    for label, resolved in [('not found', none), ('down', down)]:
        tbi.resolved_widget(c, 'Table', 'trace-detail-spans', resolved, ex, f'trace-detail-spans ({label})')
        tbi.resolved_widget(c, 'FlowChart', 'trace-detail-topology', resolved, ex, f'trace-detail-topology ({label})')
    return p


# The frontend's time-token pattern (ui/src/utils/timeTokens.ts TIME_TOKEN_RE, frontend #803).
TIME_TOKEN_RE = re.compile(r'\{(age|ago|moment|date):(\d{4}-\d{2}-\d{2}(?:[T ][0-9:.]+(?:Z|[+-]\d{2}:?\d{2})?)?)\}', re.I)


def check_trace_page_waterfall(c):
    """OBS-4 (approved charts mockup, 2026-11-25): the Spans card is a waterfall. Each span is a bar
    that starts at its start and is as long as it lasts, on the trace's scale (length = last end - first
    start, the header's length, written at the ruler's end), indented one level per span above it
    (parentId -> spanId), red only for an Error span."""
    p = []

    def view(tid, spans):
        _, _, out = resolve(c, 'obs-trace-detail', {'traceId': tid}, {'spans': ch(spans)})
        w = tbi.resolved_widget(c, 'Table', 'trace-detail-spans', out, {'traceId': tid},
                                f'trace-detail-spans (waterfall, {tid[:4]})')['spec']['widgetData']
        bars = [(cells(r)['span']['stringValue'], cells(r)['span'].get('indent', 0), cells(r)['timeline']['kind'],
                 cells(r)['timeline']['offsetPercent'], cells(r)['timeline']['widthPercent'], cells(r)['timeline']['color'])
                for r in w['dataSource']]
        sub = tbi.widget(c, 'PageHeader', 'trace-detail-page-header', 'subtitle', out, {'traceId': tid})
        return w['columns'], bars, sub

    cols, bars, sub = view(TRACE_A, TRACE_A_SPANS)
    expect(p, 'the mockup trace: indented under its caller, offset and width of the trace length', bars, [
        ('POST /api/a2a/krateo-system/agentiko', 0, 'span', 0, 100, 'gray'),
        ('message/send', 1, 'span', 0.07, 99.66, 'gray'),
        ('POST /llm/v1/chat/completions', 2, 'span', 0.53, 36.14, 'gray'),
        ('POST / (x-kagent-host k8s-agent)', 2, 'span', 37.18, 24.1, 'gray'),
        ('message/send', 3, 'span', 37.35, 23.75, 'gray'),
        ('POST /llm/v1/chat/completions', 4, 'span', 61.96, 37.52, 'gray')])
    expect(p, 'the columns: Span, the timeline with its ruler, Status', cols, [
        {'valueKey': 'span', 'title': 'Span', 'titleKey': 'app.observability.columns.span'},
        {'valueKey': 'timeline', 'title': 'Timeline', 'titleKey': 'app.observability.trace-spans.timeline', 'minWidth': 240, 'rulerStart': '0', 'rulerEnd': '5.81 s'},
        {'valueKey': 'status', 'title': 'Status', 'titleKey': 'app.observability.columns.status'}])
    expect(p, "the ruler's end is the header's length", cols[1]['rulerEnd'], sub.split(' · ')[2])
    cols, bars, _ = view(TRACE_C, TRACE_C_SPANS)
    expect(p, 'demo-cluster trace ff5a…f304: only the failing span is red; two clocks drawn as recorded', bars, [
        ('krateo.widget.fetch', 0, 'span', 0, 54.85, 'red'),
        ('POST /content/*', 1, 'span', 67.01, 32.99, 'gray'),
        ('POST snowplow.krateo-system.svc.cluster.local:8081', 2, 'span', 67.23, 32.74, 'gray'),
        ('POST /call', 3, 'span', 72.34, 27.44, 'gray')])
    expect(p, 'its ruler', cols[1].get('rulerEnd'), '209 ms')
    _, bars, _ = view(TRACE_B, TRACE_B_SPANS)
    expect(p, 'a root whose parent was not exported starts at level 0', [b[:2] for b in bars],
           [('GET /call restactions/obs-log-stream', 0), ('clickhouse query', 1), ('jq filter', 1)])
    loop = [span(US, 'c1', 'c2', 'x', 'one', 1000), span(US + 1, 'c2', 'c1', 'x', 'two', 1000)]
    _, bars, _ = view(TRACE_A, loop)
    expect(p, 'parent ids that loop still render, bounded', [b[0] for b in bars], ['one', 'two'])
    _, bars, _ = view(TRACE_A, [span(US, 'a1', '', 'x', 'instant', 0)])
    expect(p, 'a trace of no length: one full bar', bars, [('instant', 0, 'span', 0, 100, 'gray')])
    for spans in (TRACE_A_SPANS, TRACE_B_SPANS, TRACE_C_SPANS, TRACE_D_SPANS):
        _, bars, _ = view(TRACE_A, spans)
        for b in bars:
            if not (0 <= b[3] <= 100 and 0 <= b[4] <= 100):
                p.append(f'{b[0]}: percent outside 0-100: {b[3]}, {b[4]}')
    cols, bars, _ = view(TRACE_A, [])
    expect(p, 'no spans: no rows and no ruler', (bars, 'rulerEnd' in cols[1]), ([], False))
    return p


def check_topology_follows_parent_span_ids(c):
    p = []
    ex = {'traceId': TRACE_A}
    _, _, out = resolve(c, 'obs-trace-detail', ex, {'spans': ch(TRACE_A_SPANS)})
    nodes = tbi.resolved_widget(c, 'FlowChart', 'trace-detail-topology', out, ex, 'trace-detail-topology (trace A)')['spec']['widgetData']['data']
    expect(p, 'one node per service, in order of first span', [n['name'] for n in nodes], ['agentgateway', 'agentiko', 'k8s-agent'])
    expect(p, 'node lines', [n['detail'] for n in nodes], ['4 spans', '1 span', '1 span'])
    edges = sorted((r['uid'].split(':', 1)[1], n['name']) for n in nodes for r in n['parentRefs'])
    expect(p, 'edges, parent service → child service', edges, sorted([
        ('agentgateway', 'agentiko'),       # the A2A call
        ('agentiko', 'agentgateway'),       # agentiko → gateway (model, k8s-agent)
        ('agentgateway', 'k8s-agent'),      # the gateway's hop to k8s-agent
        ('k8s-agent', 'agentgateway')]))    # k8s-agent → gateway (model)
    uids = {n['uid'] for n in nodes}
    for n in nodes:
        for r in n['parentRefs']:
            if r['uid'] not in uids:
                p.append(f'{n["name"]}: edge from a node that is not drawn ({r["uid"]})')
            if r['uid'] == n['uid']:
                p.append(f'{n["name"]}: a self-edge (a call inside one service)')
    _, _, out_b = resolve(c, 'obs-trace-detail', {'traceId': TRACE_B}, {'spans': ch(TRACE_B_SPANS)})
    nodes = tbi.widget(c, 'FlowChart', 'trace-detail-topology', 'data', out_b, {'traceId': TRACE_B})
    expect(p, 'a parent outside the trace draws no edge', [(n['name'], n['parentRefs']) for n in nodes], [('snowplow', [])])
    layout = c.get('FlowChart', 'trace-detail-topology')['spec']['widgetData']
    expect(p, 'the diagram runs top to bottom in compact cards (a 9-of-24 column)',
           (layout.get('variant'), layout.get('direction'), layout.get('density')), ('architecture', 'TB', 'compact'))
    note = c.get('Markdown', 'trace-detail-note')['spec']['widgetData']['markdown']
    expect(p, 'the note, with no HyperDX link configured', note,
           'This diagram shows which services the request passed through, not how long each took. '
           'For timing, read the span list.')
    return p


def check_filter_chips_keep_the_tab_and_the_other_filters(c):
    p = []
    ex = {'range': '6h', 'traceUser': 'admin', 'projects': 'team-a'}
    _, _, facets = resolve(c, 'obs-trace-facets', ex, FACETS)
    chips = tbi.resolved_widget(c, 'Listy', 'obs-traces-service-chips', facets, ex, 'service chips')['spec']['widgetData']['dataSource']
    expect(p, 'service chips', [(x['label'], x['active'], x.get('count')) for x in chips],
           [('All', True, None), ('agentgateway', False, 4120), ('snowplow', False, 2210),
            ('composition-dynamic-controller', False, 310)])
    expect(p, 'a service chip route', chips[2]['route'],
           '/observability?range=6h&traceService=snowplow&traceUser=admin&projects=team-a&tab=Traces')
    expect(p, '"All" clears only its own filter', chips[0]['route'],
           '/observability?range=6h&traceUser=admin&projects=team-a&tab=Traces')
    users = tbi.resolved_widget(c, 'Listy', 'obs-traces-user-chips', facets, ex, 'user chips')['spec']['widgetData']['dataSource']
    expect(p, 'user chips', [(x['label'], x['active']) for x in users], [('All', False), ('admin', True), ('cyberjoker', False)])
    expect(p, 'a user value with + / = is @uri-encoded in the route',
           tbi.widget(c, 'Listy', 'obs-traces-user-chips', 'dataSource', facets, {'traceUser': 'a+b/c='})[-1]['route'],
           '/observability?range=24h&traceUser=a%2Bb%2Fc%3D&tab=Traces')
    rare = tbi.widget(c, 'Listy', 'obs-traces-service-chips', 'dataSource', facets, {'traceService': 'krateo-bff'})
    expect(p, 'an active value outside the top 12 keeps its chip', (rare[-1]['label'], rare[-1]['active']), ('krateo-bff', True))
    bad = tbi.widget(c, 'Listy', 'obs-traces-service-chips', 'dataSource', facets, {'traceService': "x' OR 1=1"})
    expect(p, 'a refused value gets no chip', [x['label'] for x in bad], ['All', 'agentgateway', 'snowplow', 'composition-dynamic-controller'])
    # The time range is the page's (obs-range, a Segmented above the tabs): it writes only ?range=, so the Traces
    # filters stay on the address, and the Traces widgets are keyed on `range` to be re-read when it changes.
    rng = c.get('Segmented', 'obs-range')['spec']['widgetData']
    expect(p, 'range options', [o['value'] for o in rng['options']], ['1h', '6h', '24h', '7d'])
    expect(p, 'the range writes ?range=', (rng['queryParam'], rng['defaultValue']), ('range', '24h'))
    _, _, chip_out = resolve(c, 'obs-traces', {'traceStatus': 'Error'}, {'spans': ch(LIST_ROWS)})
    st = tbi.resolved_widget(c, 'Listy', 'obs-traces-status-chips', chip_out, {'traceStatus': 'Error'}, 'status chips')['spec']['widgetData']['dataSource']
    expect(p, 'status chips: a filter on reaches the SQL, so only the active chip has a count', [(x['label'], x['active'], x.get('count')) for x in st], [('All', False, None), ('Error', True, 1), ('OK', False, None), ('No status', False, None)])
    expect(p, 'a status chip route', st[2]['route'], '/observability?range=24h&traceStatus=Ok&tab=Traces')
    for kind, name in [('Listy', 'obs-traces-status-chips')]:
        tbi.resolved_widget(c, kind, name, resolve(c, 'obs-traces', {}, {'spans': ch(LIST_ROWS)})[2], {}, f'{name} (no extras)')
    _, _, empty = resolve(c, 'obs-trace-facets', {}, {})
    tbi.resolved_widget(c, 'Listy', 'obs-traces-service-chips', empty, {}, 'service chips (ClickHouse down)')
    _, _, down = resolve(c, 'obs-traces', {}, {})
    tbi.resolved_widget(c, 'Table', 'obs-traces', down, {}, 'obs-traces (ClickHouse down)')
    return p


def check_hyperdx_link_only_when_configured(c, with_console):
    p = []
    for kind, name in CONSOLE_WIDGETS:
        try:
            c.get(kind, name)
            p.append(f'{kind} {name} renders with no observabilityConsoleUrl')
        except LookupError:
            pass
    right = c.get('Flex', 'trace-detail-col-right')['spec']
    expect(p, 'no console: right column', [i['resourceRefId'] for i in right['widgetData']['items']], ['card-trace-detail-topology'])
    right = with_console.get('Flex', 'trace-detail-col-right')['spec']
    expect(p, 'console: right column', [i['resourceRefId'] for i in right['widgetData']['items']],
           ['card-trace-detail-topology', 'trace-detail-hyperdx'])
    btn = tbi.resolved_widget(with_console, 'Button', 'trace-detail-hyperdx-link', {}, {'traceId': TRACE_A}, 'hyperdx link')['spec']['widgetData']
    expect(p, 'the deep link', btn['actions']['navigate'][0]['path'], f'https://hdx.example.test/trace/{TRACE_A}')
    expect(p, 'it is the click action', btn['clickActionId'], btn['actions']['navigate'][0]['id'])
    btn = tbi.widget(with_console, 'Button', 'trace-detail-hyperdx-link', 'actions', {}, {'traceId': "x'/../"})
    expect(p, 'a malformed id links nowhere', btn['navigate'][0]['path'], '#')
    note = with_console.get('Markdown', 'trace-detail-note')['spec']['widgetData']['markdown']
    expect(p, 'the note, with the link', note,
           'This diagram shows which services the request passed through, not how long each took. '
           'For timing, read the span list.')
    return p


def check_tab_and_route_are_wired(c):
    p = []
    tabs = c.get('Tabs', 'obs-main')['spec']
    items = {i['label']: i['resourceRefId'] for i in tabs['widgetData']['items']}
    expect(p, 'the Traces tab', items.get('Traces'), 'obs-tab-traces')
    expect(p, 'its ref', [r for r in tabs['resourcesRefs']['items'] if r['id'] == 'obs-tab-traces'][0]['resource'], 'cols')
    root = c.get('Flex', 'page-trace-detail')
    ann = root['metadata']['annotations']
    expect(p, 'nav-path', ann.get('krateo.io/nav-path'), '/observability/traces/{traceId}')
    if 'krateo.io/nav-label' in ann:
        p.append('page-trace-detail has a nav-label: a sub-route must not earn a sidebar entry')
    # Every widget the route reaches declares the route param (snowplow's F6 put-guard).
    by_name = {d['metadata']['name']: d for d in c.docs if d.get('apiVersion', '').startswith('widgets.')}
    seen, todo = set(), ['page-trace-detail']
    while todo:
        name = todo.pop()
        if name in seen or name not in by_name:
            continue
        seen.add(name)
        doc = by_name[name]
        if 'traceId' not in (doc['spec'].get('keyExtras') or []):
            p.append(f'{doc["kind"]} {name} is on /observability/traces/{{traceId}} without keyExtras traceId')
        todo += [r['name'] for r in (doc['spec'].get('resourcesRefs') or {}).get('items') or []]
    # The ten drawn since installer#404, the header's "Ask Agentiko", and the six of the failed states (OBS-2: the
    # invalid, missing and unavailable Results, and the three buttons they offer; the breadcrumb is the way back).
    expect(p, 'widgets the trace route reaches', len(seen), 17)
    expect(p, 'the Ask button is one of them', 'trace-detail-ask-agentiko' in seen, True)
    for kind, name in NEW_WIDGETS:
        if name.startswith(('obs-traces-', 'obs-tab-traces', 'obs-sec-traces')):
            missing = {'range', 'tab', 'traceService', 'traceUser', 'traceStatus', 'projects'} - set(c.get(kind, name)['spec'].get('keyExtras') or [])
            if missing:
                p.append(f'{kind} {name}: keyExtras lacks {sorted(missing)}')
    return p


def check_hyperdx_internals_hidden_unless_chosen(c):
    p = []
    _, _, out = resolve(c, 'obs-traces', {}, {'spans': ch(LIST_ROWS)})
    expect(p, 'no Service filter: hidden names it', out['hidden'], 'krateo-observability')
    for svc in ('krateo-observability', 'snowplow'):
        reqs, _, out = resolve(c, 'obs-traces', {'traceService': svc}, {'spans': ch([])})
        expect(p, f'traceService={svc}: exactly that service, no exclusion', [sql_of(r[1]) for r in reqs],
               [LIST_SQL.format(window='24 HOUR', cond=f" AND ServiceName = '{svc}'")])
        expect(p, f'traceService={svc}: nothing hidden', out['hidden'], '')
    note = tbi.resolved_widget(c, 'Listy', 'obs-traces-hidden-note', {}, {'range': '1h'}, 'hidden note (default)')
    expect(p, 'the note', note['spec']['widgetData']['dataSource'],
           [{'label': 'HyperDX internals hidden', 'labelKey': 'app.observability.traces-hidden.internals',
             'labelParams': {'service': 'krateo-observability'},
             'route': '/observability?range=1h&traceService=krateo-observability&tab=Traces'}])
    expect(p, 'the note renders nothing when empty', note['spec']['widgetData'].get('hideWhenEmpty'), True)
    gone = tbi.resolved_widget(c, 'Listy', 'obs-traces-hidden-note', {}, {'traceService': 'snowplow'}, 'hidden note (service chosen)')
    expect(p, 'a chosen service: no note', gone['spec']['widgetData']['dataSource'], [])
    expect(p, 'the note is in the filter bar', 'obs-traces-hidden-note' in
           [i['resourceRefId'] for i in c.get('Flex', 'obs-traces-filters')['spec']['widgetData']['items']], True)
    _, _, facets = resolve(c, 'obs-trace-facets', {}, {'services': ch([{'svc': 'krateo-observability', 'n': '4838'},
                                                                          {'svc': 'agentgateway', 'n': '120'}]), 'users': ch([])})
    chips = tbi.widget(c, 'Listy', 'obs-traces-service-chips', 'dataSource', facets, {})
    expect(p, 'the service chips still offer it', [x['label'] for x in chips], ['All', 'krateo-observability', 'agentgateway'])
    for _, path, _ in resolve(c, 'obs-trace-facets', {}, FACETS)[0]:
        if 'krateo-observability' in sql_of(path):
            p.append(f'the facets query excludes it: {sql_of(path)!r}')
    # The value is the chart's: another service, or none.
    other = render(sets=['tracesHiddenService=snowplow'])
    reqs, _, _ = resolve(other, 'obs-traces', {}, {'spans': ch([])})
    expect(p, 'tracesHiddenService=snowplow', [sql_of(r[1]) for r in reqs],
           [LIST_SQL.format(window='24 HOUR', cond=" AND ServiceName != 'snowplow'")])
    expect(p, 'tracesHiddenService=snowplow: its note', tbi.widget(other, 'Listy', 'obs-traces-hidden-note', 'dataSource', {}, {})[0]['label'],
           'snowplow spans hidden')
    off = render(sets=['tracesHiddenService='])
    reqs, _, out = resolve(off, 'obs-traces', {}, {'spans': ch([])})
    expect(p, 'tracesHiddenService empty: nothing excluded', [sql_of(r[1]) for r in reqs], [LIST_SQL.format(window='24 HOUR', cond='')])
    expect(p, 'tracesHiddenService empty: no note', tbi.widget(off, 'Listy', 'obs-traces-hidden-note', 'dataSource', {}, {}), [])
    # It lands in an SQL literal, so a value outside the service class must not render at all.
    for bad in ["x' OR '1'='1", 'krateo observability', "a\\b"]:
        try:
            render(values={'tracesHiddenService': bad})
            p.append(f'tracesHiddenService={bad!r} rendered')
        except SystemExit as exc:
            if 'tracesHiddenService' not in str(exc):
                p.append(f'tracesHiddenService={bad!r} failed for another reason: {str(exc)[-200:]}')
    return p


def check_user_is_labelled_ai_calls(c):
    p = []
    cols = {col['valueKey']: col['title'] for col in c.get('Table', 'obs-traces')['spec']['widgetData']['columns']}
    expect(p, 'the column', cols['user'], 'User (AI calls)')
    expect(p, 'the filter label', c.get('Paragraph', 'obs-traces-user-label')['spec']['widgetData']['text'], 'User (AI calls)')
    _, _, out = resolve(c, 'obs-traces', {}, {'spans': ch(LIST_ROWS)})
    users = [cells(r)['user']['stringValue'] for r in tbi.widget(c, 'Table', 'obs-traces', 'dataSource', out, {})]
    expect(p, 'rows without jwt.sub show a dash', users, ['admin', 'admin', '—', 'cyberjoker', 'admin', '—'])
    return p


def unquoted(rows, keys):
    """The same rows as a server with output_format_json_quote_64bit_integers=0 sends them (the demo cluster)."""
    return [{k: (int(v) if k in keys else v) for k, v in r.items()} for r in rows]


def check_64bit_integers_quoted_or_not(c):
    """the demo cluster's ClickHouse sends Int64/UInt64 unquoted; the server default quotes them. Same view either way."""
    p = []
    seen = []
    for label, rows, spans_a, spans_b, facets in [
            ('quoted', LIST_ROWS, TRACE_A_SPANS, TRACE_B_SPANS, FACETS),
            ('unquoted', unquoted(LIST_ROWS, {'ts_ms', 'dur_ns'}), unquoted(TRACE_A_SPANS, {'start_us', 'dur_ns'}),
             unquoted(TRACE_B_SPANS, {'start_us', 'dur_ns'}),
             {k: ch(unquoted(v['data'], {'n'})) for k, v in FACETS.items()})]:
        if label == 'unquoted' and not isinstance(rows[0]['ts_ms'], int):
            p.append('the unquoted fixture is still quoted')
        view = {}
        _, _, out = resolve(c, 'obs-traces', {}, {'spans': ch(rows)})
        view['list'] = tbi.resolved_widget(c, 'Table', 'obs-traces', out, {}, f'obs-traces ({label} ints)')['spec']['widgetData']['dataSource']
        for name, tid, spans in (('a', TRACE_A, spans_a), ('b', TRACE_B, spans_b)):
            _, _, det = resolve(c, 'obs-trace-detail', {'traceId': tid}, {'spans': ch(spans)})
            ex = {'traceId': tid}
            view[f'spans-{name}'] = tbi.widget(c, 'Table', 'trace-detail-spans', 'dataSource', det, ex)
            view[f'graph-{name}'] = tbi.widget(c, 'FlowChart', 'trace-detail-topology', 'data', det, ex)
            view[f'subtitle-{name}'] = tbi.widget(c, 'PageHeader', 'trace-detail-page-header', 'subtitle', det, ex)
        _, _, fac = resolve(c, 'obs-trace-facets', {}, facets)
        view['service-chips'] = tbi.widget(c, 'Listy', 'obs-traces-service-chips', 'dataSource', fac, {})
        seen.append(view)
    for key in seen[0]:
        expect(p, f'{key}: unquoted == quoted', seen[1][key], seen[0][key])
    expect(p, 'quoted: the first row still reads right', cells(seen[0]['list'][0])['duration']['stringValue'], '5.81 s')
    return p


def check_admins_only(c, with_console):
    p = []
    for chart in (c, with_console):
        for kind, name in NEW_WIDGETS + [('RESTAction', n) for n in NEW_RAS]:
            expect(p, f'{kind} {name} namespace', chart.get(kind, name)['metadata']['namespace'], NS)
    for kind, name in CONSOLE_WIDGETS:
        expect(p, f'{kind} {name} namespace', with_console.get(kind, name)['metadata']['namespace'], NS)
    # S11: every ClickHouse read logs in as the read-only snowplow_reader, through the Secret
    # clickhouse-portal-endpoint. scripts/lint-clickhouse-reader.py holds that for every chart.
    for name in NEW_RAS:
        for step in c.get('RESTAction', name)['spec']['api']:
            expect(p, f'{name}/{step["name"]} endpoint', step.get('endpointRef'),
                   {'name': 'clickhouse-portal-endpoint', 'namespace': RELEASE_NS})
    rbac = [d for d in c.docs if d.get('apiVersion', '').startswith('rbac.authorization.k8s.io/')]
    cluster = [d['kind'] for d in rbac if d['kind'] in ('ClusterRole', 'ClusterRoleBinding')]
    expect(p, 'cluster-scoped grants', cluster, [])
    bindings = [d for d in rbac if d['kind'] == 'RoleBinding' and d['metadata']['namespace'] == NS]
    subjects = sorted((s['kind'], s['name']) for b in bindings for s in b.get('subjects') or [])
    expect(p, f'who is bound in {NS}', subjects, [('Group', 'admins')])
    roles = {d['metadata']['name']: d for d in rbac if d['kind'] == 'Role' and d['metadata']['namespace'] == NS}
    rules = {(g, r, tuple(sorted(rule['verbs']))) for b in bindings for rule in roles[b['roleRef']['name']]['rules']
             for g in rule['apiGroups'] for r in rule['resources']}
    expect(p, 'what admins may do there', rules, {('widgets.templates.krateo.io', '*', ('get', 'list')),
                                                  ('templates.krateo.io', 'restactions', ('get',))})
    return p


def check_authored_widgets_validate(c, with_console, crds_dir):
    """Every new widget AS RENDERED, against the CRDs — the apiserver's own admission question."""
    for chart, label in ((c, 'no console'), (with_console, 'console')):
        for kind, name in NEW_WIDGETS + (CONSOLE_WIDGETS if chart is with_console else []):
            tbi.RESOLVED.append((f'{kind} {name} as rendered ({label})', copy.deepcopy(chart.get(kind, name))))
    return []

# ---------------------------------------------------------------------------------------------
# Composition fixtures, shared with test-observability-a4.py (the Reconciliation tab)
# ---------------------------------------------------------------------------------------------

NOW_S = 1794319200            # 2026-11-10 14:00:00 UTC, ClickHouse's now()
SINCE_S = 1793714520          # 2026-11-03 14:02:00 UTC, the oldest reconcile span held


def cdef(name, ns, api, plural, kind):
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': name, 'namespace': ns},
            'status': {'apiVersion': api, 'resource': plural, 'kind': kind}}


# ---------------------------------------------------------------------------------------------
# "Ask Agentiko →": the page header (obs-error-log-digest), the trace page, the component page
# ---------------------------------------------------------------------------------------------

def ask_of(href):
    """(the path with the query params the link keeps, in order, ?ask removed; the decoded prompt)."""
    path, _, query = href.partition('?')
    kept, prompt = [], None
    for pair in query.split('&') if query else []:
        key, _, value = pair.partition('=')
        if key == 'ask':
            prompt = unquote(value)
        else:
            kept.append(pair)
    return (path + ('?' + '&'.join(kept) if kept else '')), prompt


def digest_rows(n):
    return [{'service': f'svc-{i}', 'msg': f'boom {i}', 'occurrences': str(100 - i), 'last_ts': '2026-11-10T13:00:00Z'}
            for i in range(n)]


def check_page_ask_agentiko_reads_the_digest(c, with_console):
    """L7 — one entry point, in the header; its prompt is the digest's, and a failed read says so."""
    p = []
    errors = {'digest': ch([{'service': 'snowplow', 'msg': 'x' * 150, 'occurrences': '120', 'last_ts': '2026-11-10T13:00:00Z'}]
                           + digest_rows(9)),
              'tot': ch([{'total': '1495', 'distinct_problems': '10'}])}
    ex = {'range': '7d', 'tab': 'Telemetry', 'serviceName': 'snowplow', 'projects': 'team-a'}
    _, _, out = resolve(c, 'obs-error-log-digest', ex, errors)
    expect(p, 'errors: not failed', out['failed'], False)
    href, prompt = ask_of(out['askHref'])
    # PO decision 2: the link keeps the filters on the page, so the rail opens over the same view.
    expect(p, 'errors: self page, filters kept', href, '/observability?range=7d&tab=Telemetry&serviceName=snowplow&projects=team-a')
    expect(p, 'errors: the headline', prompt.split(' the most frequent')[0],
           "Assess my platform's health from its telemetry over the last 7 days: 1495 error lines, 10 distinct problems;")
    expect(p, 'errors: a message is cut at 110', ('1. snowplow — "' + 'x' * 109 + '…" (x120)') in prompt, True)
    expect(p, 'errors: eight at most', ('8. svc-6 — "boom 6" (x94)' in prompt, '9. ' in prompt), (True, False))
    expect(p, 'errors: the ask', prompt.endswith('Explain the likely root causes and which ones matter, and give concrete, '
           'ordered recovery steps; where a fix is a safe Kubernetes change, propose it so I can confirm it.'), True)

    _, _, clean = resolve(c, 'obs-error-log-digest', {'range': '1h', 'tab': 'Telemetry'},
                          {'digest': ch([]), 'tot': ch([{'total': '0', 'distinct_problems': '0'}])})
    expect(p, 'clean: not failed', clean['failed'], False)
    expect(p, 'clean: the prompt', ask_of(clean['askHref']),
           ('/observability?range=1h&tab=Telemetry', 'My platform logged no errors in the last hour. Check reconciliation, performance and '
            'resource usage on this page and tell me whether anything needs attention.'))
    # The digest's SQL reads the 6h chip as 6 hours: the prompt names the window that was READ, and the link keeps the chip.
    _, _, six = resolve(c, 'obs-error-log-digest', {'range': '6h', 'tab': 'Telemetry'},
                        {'digest': ch([]), 'tot': ch([{'total': '0', 'distinct_problems': '0'}])})
    expect(p, '6h: the window read', ask_of(six['askHref'])[1].startswith('My platform logged no errors in the last 6 hours.'), True)
    expect(p, '6h: the chip kept', ask_of(six['askHref'])[0], '/observability?range=6h&tab=Telemetry')

    # A FAILED READ IS NOT A CLEAN ESTATE. Both steps unanswered, then each one alone.
    for label, responses in (('both steps', {}),
                             ('digest only', {'tot': ch([{'total': '0', 'distinct_problems': '0'}])}),
                             ('tot only', {'digest': ch([])}),
                             ('digest not an object', {'digest': 'Code: 241. DB::Exception: memory limit', 'tot': ch([])})):
        _, _, down = resolve(c, 'obs-error-log-digest', {'tab': 'Telemetry'}, responses)
        expect(p, f'failed ({label}): failed', down['failed'], True)
        href, prompt = ask_of(down['askHref'])
        expect(p, f'failed ({label}): no clean claim', 'no errors' in prompt, False)
        expect(p, f'failed ({label}): says the read failed',
               prompt.startswith('The telemetry for this page could not be read (') and
               prompt.endswith('). Explain what that means and what to check.'), True)
        expect(p, f'failed ({label}): the figures do not count zero',
               [s_['caption'] for s_ in tbi.widget(c, 'Listy', 'obs-tel-stats', 'dataSource', down, {})][:2], ['could not be read'] * 2)
    # The error's CLASS, never its text (a transport error carries the query URL), is named in the prompt.
    timed_out = tbi.jq(c.get('RESTAction', 'obs-error-log-digest')['spec']['filter'],
                       {'range': '24h', 'tab': 'Telemetry', 'digestError': 'context deadline exceeded', 'tot': ch([{'total': '0', 'distinct_problems': '0'}])})
    expect(p, 'failed: the error is named', ask_of(timed_out['askHref']),
           ('/observability?range=24h&tab=Telemetry', 'The telemetry for this page could not be read (the read timed out). '
            'Explain what that means and what to check.'))
    # And as snowplow ACTUALLY stores it: a list, one item per failure, each a message or a
    # Status-shaped object (resolve.go accumulateErrorKey). The message is quoted, not the list.
    for shape, value in (('[string]', ['context deadline exceeded']),
                         ('[Status]', [{'kind': 'Status', 'code': 500, 'message': 'context deadline exceeded'}])):
        listed = tbi.jq(c.get('RESTAction', 'obs-error-log-digest')['spec']['filter'],
                        {'range': '24h', 'tab': 'Telemetry', 'digestError': value, 'tot': ch([{'total': '0', 'distinct_problems': '0'}])})
        expect(p, f'failed: errorKey {shape} -> the class, not the list', ask_of(listed['askHref']), ask_of(timed_out['askHref']))
    _, _, down = resolve(c, 'obs-error-log-digest', {}, {})
    expect(p, 'figures: the healthy headline', [s_['value'] for s_ in tbi.widget(c, 'Listy', 'obs-tel-stats', 'dataSource', out, ex)][:2], ['10', '10'])

    # The Button: the digest's link, or the page — never a 404. Every param the link keeps is a key.
    btn = tbi.resolved_widget(c, 'Button', 'observability-ask-agentiko', out, ex, 'observability-ask-agentiko (errors)')
    nav = btn['spec']['widgetData']['actions']['navigate'][0]
    expect(p, 'button -> askHref', nav['path'], out['askHref'])
    expect(p, 'button, no data -> the page', tbi.widget(c, 'Button', 'observability-ask-agentiko', 'actions', {}, {})['navigate'][0]['path'], '/observability')
    tbi.resolved_widget(c, 'Button', 'observability-ask-agentiko', down, {}, 'observability-ask-agentiko (failed)')
    expect(p, 'button keyExtras: every page param', btn['spec']['keyExtras'],
           ['projects', 'range', 'tab', 'serviceName', 'limit', 'traceService', 'traceUser', 'traceStatus', 'latencyBy',
            'status', 'componentStatus', 'q', 'view'])
    wd = btn['spec']['widgetData']
    expect(p, 'button label and intent', (wd['label'], wd['intent']), ('Ask Agentiko to review platform health', 'agentiko'))

    # ONE entry point: in the header, first, beside "View in console" only when that exists; the
    # Errors card's own button is gone.
    for chart, want in ((c, ['observability-ask-agentiko']), (with_console, ['observability-ask-agentiko', 'obs-console-link'])):
        hdr = chart.get('PageHeader', 'observability-page-header')['spec']
        expect(p, f'header items ({len(want)})', [i['resourceRefId'] for i in hdr['widgetData']['items']], want)
        expect(p, f'header refs ({len(want)})', [r['id'] for r in hdr['resourcesRefs']['items']], want)
        tbi.RESOLVED.append((f'PageHeader observability-page-header ({len(want)})', copy.deepcopy(chart.get('PageHeader', 'observability-page-header'))))
        try:
            chart.get('Button', 'obs-errors-diagnose')
            p.append('obs-errors-diagnose still renders')
        except LookupError:
            pass
    card = c.get('Card', 'obs-errors-card')['spec']
    expect(p, 'card: the error cards, no button', [i['resourceRefId'] for i in card['widgetData']['items']], ['obs-error-log-list'])
    expect(p, 'card: no button among its refs', [r['id'] for r in card['resourcesRefs']['items'] if 'diagnose' in r['id'] or 'agentiko' in r['id']], [])
    tbi.resolved_widget(c, 'Card', 'obs-errors-card', down, {}, 'obs-errors-card (failed)')
    return p


def check_failed_reads_fail_and_are_not_cached(c):
    """A failed read must be a failed STAGE. snowplow knows a read failed only from transport or HTTP status and never
    caches a failed stage, but ClickHouse answers 200 with the exception INSIDE the body when it fails after it has
    started to stream. wait_end_of_query=1 makes it buffer the whole answer first, so a failure is an HTTP error; and
    a body that still carries an `exception` key is read as failed, never as a clean (or empty) estate."""
    p = []
    for name in ('obs-error-log-digest', 'obs-traces'):
        for step in c.get('RESTAction', name)['spec']['api']:
            if 'query=' in step.get('path', ''):
                expect(p, f'{name}/{step["name"]}: the request waits for the end of the query',
                       step['path'].startswith("${ ") and '/?wait_end_of_query=1&query=' in step['path'], True)
    boom = {'exception': 'Code: 241. DB::Exception: Memory limit (for query) exceeded', 'data': [], 'rows': 0}
    ok_tot = ch([{'total': '0', 'distinct_problems': '0'}])
    for label, resp in (('digest', {'digest': boom, 'tot': ok_tot}), ('tot', {'digest': ch([]), 'tot': boom})):
        _, _, out = resolve(c, 'obs-error-log-digest', {}, resp)
        expect(p, f'digest, exception in the {label} body: failed', out['failed'], True)
        expect(p, f'digest, exception in the {label} body: not a clean window', out['emptyKind'].startswith('failed-'), True)
    _, _, tr = resolve(c, 'obs-traces', {}, {'spans': boom})
    expect(p, 'traces, exception in the body: failed', tr['failed'], True)
    expect(p, 'traces, exception in the body: the cause class', tr['causeKind'], 'unexpected')
    _, _, fine = resolve(c, 'obs-traces', {}, {'spans': ch(LIST_ROWS)})
    expect(p, 'traces, healthy: not failed, no cause', (fine['failed'], fine['causeKind']), (False, ''))
    return p


def check_trace_ask_agentiko(c):
    """D1 — the trace page's prompt: spans, services, wall clock, spans in error; "" with nothing read."""
    p = []
    _, _, b = resolve(c, 'obs-trace-detail', {'traceId': TRACE_B}, {'spans': ch(TRACE_B_SPANS)})
    expect(p, 'errors', ask_of(b['askHref']),
           (f'/observability/traces/{TRACE_B}',
            f'Explain trace {TRACE_B}: 3 spans across 1 service (snowplow), 1.94 s end to end, 2 spans in error: '
            '1. snowplow · GET /call restactions/obs-log-stream (HTTP 500) 2. snowplow · clickhouse query. '
            'Where is the time going, what caused the errors, and what should I change?'))
    _, _, a = resolve(c, 'obs-trace-detail', {'traceId': TRACE_A}, {'spans': ch(TRACE_A_SPANS)})
    expect(p, 'no error', ask_of(a['askHref'])[1],
           f'Explain trace {TRACE_A}: 6 spans across 3 services (agentgateway, agentiko, k8s-agent), 5.81 s end to end, '
           'and no span in error. Where is the time going, and what should I change?')
    many = [span(US + i, f'{i:016x}', '', 'svc', 'op', 1000) for i in range(1000)]
    _, _, big = resolve(c, 'obs-trace-detail', {'traceId': TRACE_A}, {'spans': ch(many)})
    expect(p, 'truncated: said', '1000 spans (the first 1000; the trace has more) across' in ask_of(big['askHref'])[1], True)
    # Nothing to ask about: the button falls back rather than seed a prompt about an unread trace.
    _, _, none = resolve(c, 'obs-trace-detail', {'traceId': TRACE_A}, {'spans': ch([])})
    _, _, down = resolve(c, 'obs-trace-detail', {'traceId': TRACE_A}, {})
    _, _, bad = resolve(c, 'obs-trace-detail', {'traceId': "x' OR 1=1"}, {'spans': ch(TRACE_A_SPANS)})
    for label, out in (('not found', none), ('unreadable', down), ('not a trace id', bad)):
        expect(p, f'{label}: no askHref', out['askHref'], '')
        btn = tbi.resolved_widget(c, 'Button', 'trace-detail-ask-agentiko', out, {'traceId': TRACE_A}, f'trace-detail-ask-agentiko ({label})')
        expect(p, f'{label}: button falls back', btn['spec']['widgetData']['actions']['navigate'][0]['path'], '/observability?tab=Traces')
    btn = tbi.resolved_widget(c, 'Button', 'trace-detail-ask-agentiko', b, {'traceId': TRACE_B}, 'trace-detail-ask-agentiko (errors)')
    expect(p, 'button -> askHref', btn['spec']['widgetData']['actions']['navigate'][0]['path'], b['askHref'])
    expect(p, 'button keyExtras', btn['spec']['keyExtras'], ['traceId'])
    hdr = c.get('PageHeader', 'trace-detail-page-header')['spec']
    expect(p, 'header items', [i['resourceRefId'] for i in hdr['widgetData']['items']], ['trace-detail-ask-agentiko'])
    return p


def check_component_events_empty(c):
    """Audit finding 52 — the component page's Events card never draws the list's bare antd "No data".

    With events it lists them; with none it says why it is empty (a paragraph); when the events could not be
    read it says so as a warning, never as "no events"."""
    p = []
    dep = {'metadata': {'name': 'snowplow', 'namespace': RELEASE_NS},
           'spec': {'replicas': 1, 'selector': {'matchLabels': {'app': 'snowplow'}}, 'template': {'spec': {'containers': [{'image': 'x'}]}}},
           'status': {'readyReplicas': 1}}
    pods = {'items': []}
    ev = {'items': [{'type': 'Warning', 'reason': 'BackOff', 'message': 'Back-off restarting failed container',
                     'involvedObject': {'kind': 'Deployment', 'name': 'snowplow'}, 'lastTimestamp': '2026-12-13T10:00:00Z'}]}

    def card(out):
        wd = tbi.resolved_widget(c, 'Card', 'card-component-detail-events', out, {'name': 'snowplow'}, 'component events card')['spec']['widgetData']
        return [i['resourceRefId'] for i in wd['items']]

    def text(out):
        wd = tbi.resolved_widget(c, 'Paragraph', 'component-detail-events-empty', out, {'name': 'snowplow'}, 'component events empty')['spec']['widgetData']
        return wd['text'], wd['type']
    _, _, some = resolve(c, 'component-detail', {'name': 'snowplow'}, {'dep': dep, 'pods': pods, 'events': ev})
    expect(p, 'events: the list', card(some), ['list-component-detail-events'])
    expect(p, 'events: not flagged failed', some['eventsFailed'], False)
    _, _, none = resolve(c, 'component-detail', {'name': 'snowplow'}, {'dep': dep, 'pods': pods, 'events': {'items': []}})
    expect(p, 'none: the explained paragraph, not the list', card(none), ['component-detail-events-empty'])
    expect(p, 'none: it says why, plainly', text(none),
           ('No recent events for this component. Kubernetes keeps events for about an hour, so a component that has been quiet for a while shows none.',
            'secondary'))
    _, _, unread = resolve(c, 'component-detail', {'name': 'snowplow'}, {'dep': dep, 'pods': pods})
    expect(p, 'unread: the paragraph, flagged', (card(unread), unread['eventsFailed']), (['component-detail-events-empty'], True))
    expect(p, 'unread: a warning that says so, never "no events"', text(unread),
           ('The events could not be read, so none are listed here. Your account may not be allowed to list events in this namespace.', 'warning'))
    return p


def check_component_ask_agentiko(c):
    """D5 — the component page's prompt: readiness, restarts and pod states; "" when not found."""
    p = []
    dep = {'metadata': {'name': 'snowplow', 'namespace': RELEASE_NS},
           'spec': {'replicas': 2, 'selector': {'matchLabels': {'app': 'snowplow'}}, 'template': {'spec': {'containers': [{'image': 'x'}]}}},
           'status': {'readyReplicas': 1}}

    def pod(name, restarts, waiting=None, phase='Running'):
        cs = {'ready': waiting is None, 'restartCount': restarts, 'state': {'waiting': {'reason': waiting}} if waiting else {'running': {}}}
        return {'metadata': {'name': name, 'namespace': RELEASE_NS, 'labels': {'app': 'snowplow'}},
                'spec': {'containers': [{'image': 'x'}]}, 'status': {'phase': phase, 'containerStatuses': [cs]}}
    pods = {'items': [pod('snowplow-6d9f-aaaaa', 0), pod('snowplow-6d9f-bbbbb', 7, 'CrashLoopBackOff'),
                      {'metadata': {'name': 'other-1', 'namespace': RELEASE_NS, 'labels': {'app': 'other'}}, 'status': {}}]}
    ok = {'dep': dep, 'pods': pods, 'events': {'items': []}}
    _, _, out = resolve(c, 'component-detail', {'name': 'snowplow'}, ok)
    expect(p, 'found', ask_of(out['askHref']),
           ('/observability/components/snowplow',
            f'Diagnose the platform component "snowplow" (a Deployment in {RELEASE_NS}): 1/2 replicas ready, 7 container restarts '
            'across 2 pods (1. snowplow-6d9f-aaaaa — Running 2. snowplow-6d9f-bbbbb — CrashLoopBackOff). Is it healthy? If not, '
            'explain what is wrong from its pods and recent events, and how to fix it.'))
    # A pods read that failed is not "0 restarts across 0 pods".
    _, _, nopods = resolve(c, 'component-detail', {'name': 'snowplow'}, {'dep': dep, 'events': {'items': []}})
    prompt = ask_of(nopods['askHref'])[1]
    expect(p, 'pods unread: said', '1/2 replicas ready, and its pods could not be read. Is it healthy?' in prompt, True)
    expect(p, 'pods unread: no zero claim', '0 pods' in prompt, False)
    _, _, missing = resolve(c, 'component-detail', {'name': 'nope'}, {'pods': pods, 'events': {'items': []}})
    expect(p, 'not found: no askHref', missing['askHref'], '')
    for label, data in (('found', out), ('not found', missing)):
        btn = tbi.resolved_widget(c, 'Button', 'component-detail-ask-agentiko', data, {'name': 'snowplow'}, f'component-detail-ask-agentiko ({label})')
        want = out['askHref'] if label == 'found' else '/observability?tab=Components'
        expect(p, f'{label}: button path', btn['spec']['widgetData']['actions']['navigate'][0]['path'], want)
    hdr = c.get('PageHeader', 'component-detail-page-header')['spec']
    expect(p, 'header items', [i['resourceRefId'] for i in hdr['widgetData']['items']], ['component-detail-ask-agentiko'])
    tbi.RESOLVED.append(('PageHeader component-detail-page-header as rendered', copy.deepcopy(c.get('PageHeader', 'component-detail-page-header'))))
    tbi.RESOLVED.append(('PageHeader trace-detail-page-header as rendered', copy.deepcopy(c.get('PageHeader', 'trace-detail-page-header'))))
    return p



def main():
    args = sys.argv[1:]
    crds_dir, source = None, ''
    if '--crds' in args:
        crds_dir = args[args.index('--crds') + 1]
        source = crds_dir
    elif '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('observability-page')
        source = f'frontend-crds {version} (the floor observability-page declares)'
    c, with_console = render(), render(CONSOLE)
    checks = [
        ('span list is newest first and bounded', lambda: check_span_list_is_newest_first_and_bounded(c)),
        ('an Error span shows as an error', lambda: check_error_status_shows_as_an_error(c)),
        ('the trace page says which span failed, and with what HTTP code', lambda: check_span_status_says_which_span_failed(c)),
        ("an Error span's tag shows its StatusMessage on hover, cut at 1000", lambda: check_error_tag_tooltip_is_the_status_message(c)),
        ('each filter reaches the SQL as one predicate', lambda: check_filters_reach_the_sql_as_one_predicate_each(c)),
        ('each request is encoded exactly once, as snowplow dials it', lambda: check_requests_are_encoded_exactly_once(c)),
        ('a quote or SQL fragment in any input makes no request', lambda: check_injection_is_refused(c)),
        ('the trace page lists spans in start order', lambda: check_trace_page_lists_spans_in_start_order(c)),
        ('the trace page draws its spans as a waterfall', lambda: check_trace_page_waterfall(c)),
        ('the service diagram follows ParentSpanId', lambda: check_topology_follows_parent_span_ids(c)),
        ('filter chips keep the tab and the other filters', lambda: check_filter_chips_keep_the_tab_and_the_other_filters(c)),
        ('the HyperDX link exists only when configured', lambda: check_hyperdx_link_only_when_configured(c, with_console)),
        ('the tab and the trace route are wired', lambda: check_tab_and_route_are_wired(c)),
        ('HyperDX internals are hidden unless chosen', lambda: check_hyperdx_internals_hidden_unless_chosen(c)),
        ('the User column and filter say "AI calls"', lambda: check_user_is_labelled_ai_calls(c)),
        ('64-bit integers read the same quoted or not', lambda: check_64bit_integers_quoted_or_not(c)),
        ('admins only: new objects sit in the page namespace', lambda: check_admins_only(c, with_console)),
        ('Ask Agentiko: one entry point in the page header, from the digest; a failed read says so',
         lambda: check_page_ask_agentiko_reads_the_digest(c, with_console)),
        ('a failed ClickHouse read is a failure, even with a 2xx and an exception body', lambda: check_failed_reads_fail_and_are_not_cached(c)),
        ('Ask Agentiko: the trace page', lambda: check_trace_ask_agentiko(c)),
        ('Ask Agentiko: the component page', lambda: check_component_ask_agentiko(c)),
        ('The component page Events card says why it is empty', lambda: check_component_events_empty(c)),
    ]
    if crds_dir:
        checks.append(('(authored widgets queued for validation)', lambda: check_authored_widgets_validate(c, with_console, crds_dir)))
    failed = 0
    for label, run in checks:
        try:
            problems = run()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {label}')
        for prob in dict.fromkeys(problems):
            print(f'        {prob}')
        failed += bool(problems)
    total = len(checks)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} widgets (rendered and resolved) validate against {source}')
        for prob in dict.fromkeys(problems):
            print(f'        {prob}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}; paths rendered by snowplow '
          f'{gates.spath.renderer().source}'
          f'{"" if crds_dir else "; widgets NOT validated (no --crds / --floor)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
