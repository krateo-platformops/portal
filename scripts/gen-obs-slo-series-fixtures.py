#!/usr/bin/env python3
"""Cut the fixtures of scripts/test-obs-slo-series.py from a REAL ClickHouse.

The fixtures are what ClickHouse answers, not what we think it answers: this script starts a throwaway
ClickHouse (the version the demo cluster runs), creates the three OTel tables the statements read (the exporter's
columns, the ones the statements use), inserts a day of span metrics, counters and traces that exercise each
rule, runs every vendored statement in helm/observability-page/files/slo/series/ with the same query
settings the RESTAction sends (default_format=JSON, output_format_json_quote_denormals=1, param_start,
param_end, param_step) and writes each answer to scripts/fixtures/obs-slo-series/<tile>.json.

THE DAY. Window [2026-12-01 12:30, 2026-12-02 12:30) UTC in 30-minute steps: 48 slots, the last one (12:00)
the slot still filling. Every series has no row for the slots 03:00-05:00 (the collector stored nothing:
"No data"). Page load p95 sits in (500, 1000] ms; composition open has a spike into (2000, 2500], and in the slot 20:00 two
bucket layouts (the older exporter's rows beside the newer's, fewer of them); form submit
is quick; page publish has samples only in the afternoon, and every one of the 13:00 slot is in the overflow bucket; snowplow p95 sits in (100, 250] with a spike into
(500, 750]; snowplow fails 0.03 % with a burst of 0.3 %; widget fetch fails 0.6 % with a burst of 4 %, and
has 401s and 404s. Two RUM counters are CUMULATIVE with a pod restart in the middle. 5 % of the sampled
composition opens / form submits are abandoned. A second answer, `rum-spans-dropped-name.dropped.json`,
has spans dropped for their name.

Not run by CI (it needs docker and the 26.10 image); the answers it wrote are committed, and
scripts/test-obs-slo-series.py reads them. Run it again, with `--check`, to see that the committed answers
are what the pinned statements give.

Usage: gen-obs-slo-series-fixtures.py [--check]
"""
import datetime as dt
import json
import os
import random
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SQL = os.path.join(os.path.dirname(HERE), 'helm', 'observability-page', 'files', 'slo', 'series')
OUT = os.path.join(HERE, 'fixtures', 'obs-slo-series')
IMAGE = 'clickhouse/clickhouse-server:26.10.3.7'
STEP = 1800
CUR = dt.datetime(2026, 12, 2, 12, 0, tzinfo=dt.timezone.utc)       # the slot that holds "now"
FROM = CUR - dt.timedelta(seconds=47 * STEP)
END = CUR + dt.timedelta(seconds=STEP)
GAP = (dt.datetime(2026, 12, 2, 3, 0, tzinfo=dt.timezone.utc), dt.datetime(2026, 12, 2, 5, 0, tzinfo=dt.timezone.utc))
BOUNDS = [25, 50, 100, 250, 500, 750, 1000, 1500, 2000, 2500, 5000, 10000]
DDL = [
    """CREATE TABLE otel_metrics_sum (ResourceAttributes Map(LowCardinality(String), String), ScopeName String,
       ServiceName LowCardinality(String), MetricName String, Attributes Map(LowCardinality(String), String),
       StartTimeUnix DateTime64(9), TimeUnix DateTime64(9), Value Float64, AggregationTemporality Int32, IsMonotonic Bool)
       ENGINE = MergeTree ORDER BY (ServiceName, MetricName, TimeUnix)""",
    """CREATE TABLE otel_metrics_histogram (ResourceAttributes Map(LowCardinality(String), String), ScopeName String,
       ServiceName LowCardinality(String), MetricName String, Attributes Map(LowCardinality(String), String),
       StartTimeUnix DateTime64(9), TimeUnix DateTime64(9), Count UInt64, Sum Float64, BucketCounts Array(UInt64),
       ExplicitBounds Array(Float64), AggregationTemporality Int32)
       ENGINE = MergeTree ORDER BY (ServiceName, MetricName, TimeUnix)""",
    """CREATE TABLE otel_traces (Timestamp DateTime64(9), TraceId String, SpanId String, SpanName LowCardinality(String),
       ServiceName LowCardinality(String), ScopeName String, SpanAttributes Map(LowCardinality(String), String))
       ENGINE = MergeTree ORDER BY (ServiceName, SpanName, Timestamp)""",
]
STAGES = {  # fixture name -> tile
    'page-load-p95': 'page-load-p95', 'composition-open-p95': 'composition-open-p95', 'form-submit-p95': 'form-submit-p95',
    'page-publish-p95': 'page-publish-p95', 'api-p95': 'api-p95', 'api-failure-share': 'api-failure-share',
    'widget-fetch-failure-share': 'widget-fetch-failure-share', 'widget-fetch-4xx': 'widget-fetch-4xx',
    'sli-spans-by-name': 'sli-spans-by-name', 'rum-attributes-dropped': 'rum-attributes-dropped',
    'rum-spans-dropped-name': 'rum-spans-dropped-name', 'abandoned-share': 'abandoned-share',
}


def http(port, query, body=None, **params):
    qs = urllib.parse.urlencode(dict(params, **({'query': query} if body is not None else {})))
    url = f'http://127.0.0.1:{port}/?{qs}' if body is not None else f'http://127.0.0.1:{port}/?{urllib.parse.urlencode(params)}'
    data = (body if body is not None else query).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=60) as r:
        return r.read().decode()


def ts(t):
    return t.strftime('%Y-%m-%d %H:%M:%S')


def minutes():
    t = FROM
    now = CUR + dt.timedelta(minutes=17)             # the slot still filling holds 17 minutes so far
    while t < now:
        if not (GAP[0] <= t < GAP[1]):
            yield t
        t += dt.timedelta(minutes=1)


OLD_BOUNDS = [25, 50, 100, 250, 500, 750, 1000, 1500, 2500, 5000, 10000]      # the layout before 2026-11-11 (no 2000)


def hist(rng, t, service, span, bucket, n=20, err='false', bounds=BOUNDS):
    bc = [0] * (len(bounds) + 1)
    bc[max(bucket - 1, 0)] = n - 2
    bc[bucket] += 2                       # rank 0.95 * n falls in `bucket`
    return {'ResourceAttributes': {'service.name': service}, 'ScopeName': 'spanmetricsconnector', 'ServiceName': service,
            'MetricName': 'traces.span.metrics.duration',
            'Attributes': {'service.name': service, 'span.name': span, 'krateo.sli.error': err},
            'StartTimeUnix': ts(t - dt.timedelta(seconds=60)), 'TimeUnix': ts(t), 'Count': n, 'Sum': float(n * 100),
            'BucketCounts': bc, 'ExplicitBounds': bounds, 'AggregationTemporality': 1}


def calls(t, service, span, n, err, code=None):
    a = {'service.name': service, 'span.name': span, 'krateo.sli.error': err}
    if code:
        a['http.response.status_code'] = code
    return {'ResourceAttributes': {'service.name': service}, 'ScopeName': 'spanmetricsconnector', 'ServiceName': service,
            'MetricName': 'traces.span.metrics.calls', 'Attributes': a,
            'StartTimeUnix': ts(t - dt.timedelta(seconds=60)), 'TimeUnix': ts(t), 'Value': float(n), 'AggregationTemporality': 1, 'IsMonotonic': True}


def build(dropped_name):
    rng = random.Random(7)
    sums, hists, traces = [], [], []
    spike_ui = (dt.datetime(2026, 12, 2, 7, 0, tzinfo=dt.timezone.utc), dt.datetime(2026, 12, 2, 8, 30, tzinfo=dt.timezone.utc))
    spike_api = (dt.datetime(2026, 12, 1, 20, 0, tzinfo=dt.timezone.utc), dt.datetime(2026, 12, 1, 21, 0, tzinfo=dt.timezone.utc))
    burst = (dt.datetime(2026, 12, 2, 1, 0, tzinfo=dt.timezone.utc), dt.datetime(2026, 12, 2, 1, 30, tzinfo=dt.timezone.utc))
    for t in minutes():
        e = t + dt.timedelta(seconds=30)
        in_ = lambda w: w[0] <= t < w[1]
        hists.append(hist(rng, e, 'krateo-frontend', 'krateo.page.load', 6 + (rng.random() < 0.1)))
        hists.append(hist(rng, e, 'krateo-frontend', 'krateo.composition.open', 9 if in_(spike_ui) else 7 + (rng.random() < 0.15)))
        hists.append(hist(rng, e, 'krateo-frontend', 'krateo.form.submit', 4))
        # two bucket layouts in the same slot (20:00-20:30): the older exporter's rows beside the newer's, fewer of them
        if dt.datetime(2026, 12, 1, 20, 0, tzinfo=dt.timezone.utc) <= t < dt.datetime(2026, 12, 1, 20, 30, tzinfo=dt.timezone.utc):
            hists.append(hist(rng, e, 'krateo-frontend', 'krateo.composition.open', 7, n=8, bounds=OLD_BOUNDS))
        # the overflow bucket: every page publish of 13:00-13:30 took longer than the last bound
        if dt.datetime(2026, 12, 1, 13, 0, tzinfo=dt.timezone.utc) <= t < dt.datetime(2026, 12, 1, 13, 30, tzinfo=dt.timezone.utc):
            hists.append(hist(rng, e, 'krateo-frontend', 'krateo.page.publish', len(BOUNDS), n=4))
        if (t.day == 1 and t.hour >= 14) or (t.day == 2 and t.hour < 3):
            hists.append(hist(rng, e, 'krateo-frontend', 'krateo.page.publish', 5, n=4))
        hists.append(hist(rng, e, 'snowplow', 'GET /call', 5 if in_(spike_api) else 3 + (rng.random() < 0.1), n=300))
        api = 300
        sums.append(calls(e, 'snowplow', 'GET /call', api - (1 if rng.random() < 0.1 else 0), 'false'))
        sums.append(calls(e, 'snowplow', 'GET /call', 3 if in_(burst) else (1 if rng.random() < 0.1 else 0), 'true'))
        for code, n in (('200', 120), ('401', 2), ('404', 3 if rng.random() < 0.8 else 0)):
            if n:
                sums.append(calls(e, 'krateo-frontend', 'krateo.widget.fetch', n, 'false', code))
        sums.append(calls(e, 'krateo-frontend', 'krateo.widget.fetch', 12 if in_(spike_ui) else (1 if rng.random() < 0.15 else 0), 'true', '503'))
        for span, n in (('krateo.page.load', 20), ('krateo.composition.open', 9), ('krateo.form.submit', 5)):
            sums.append(calls(e, 'krateo-frontend', span, n, 'false'))
        # the RUM counters: cumulative, one series per snowplow pod; the pod restarts at 22:00
        restart = dt.datetime(2026, 12, 1, 22, 0, tzinfo=dt.timezone.utc)
        start = restart if t >= restart else FROM - dt.timedelta(days=2)
        k = int((t - start).total_seconds() // 60)
        attrs = (k // 40) + 1                       # one attribute dropped about every 40 minutes
        for metric, a, v in (('snowplow_rum_ingest_attributes_dropped_total', {}, attrs),
                             ('snowplow_rum_ingest_spans_total', {'outcome': 'accepted'}, k * 20),
                             ('snowplow_rum_ingest_spans_total', {'outcome': 'dropped_name'}, (k // 25 if dropped_name else 0))):
            sums.append({'ResourceAttributes': {'service.name': 'snowplow'}, 'ScopeName': 'snowplow', 'ServiceName': 'snowplow', 'MetricName': metric,
                         'Attributes': a, 'StartTimeUnix': ts(start), 'TimeUnix': ts(e), 'Value': float(v), 'AggregationTemporality': 2, 'IsMonotonic': True})
        if t.minute % 5 == 0:
            for span in ('krateo.composition.open', 'krateo.form.submit'):
                for i in range(20):
                    traces.append({'Timestamp': ts(e) + '.000000000', 'TraceId': f'{len(traces):032x}', 'SpanId': f'{len(traces):016x}', 'SpanName': span,
                                   'ServiceName': 'krateo-frontend', 'ScopeName': 'snowplow/rum-ingest',
                                   'SpanAttributes': {'krateo.interaction.abandoned': 'true'} if i == 0 else {}})
    return sums, hists, traces


def run(dropped_name):
    s = socket.socket(); s.bind(('127.0.0.1', 0)); port = s.getsockname()[1]; s.close()
    name = f'obs-slo-series-fixtures-{port}'
    subprocess.run(['docker', 'run', '-d', '--name', name, '-p', f'127.0.0.1:{port}:8123', '-e', 'CLICKHOUSE_SKIP_USER_SETUP=1', IMAGE],
                   check=True, capture_output=True)
    try:
        for _ in range(90):
            try:
                if http(port, 'SELECT 1').strip() == '1':
                    break
            except Exception:
                time.sleep(1)
        else:
            raise SystemExit('ClickHouse never answered')
        version = http(port, 'SELECT version()').strip()
        for stmt in DDL:
            http(port, stmt, body='')
        sums, hists, traces = build(dropped_name)
        for table, rows in (('otel_metrics_sum', sums), ('otel_metrics_histogram', hists), ('otel_traces', traces)):
            http(port, f'INSERT INTO {table} FORMAT JSONEachRow', body='\n'.join(json.dumps(r) for r in rows), date_time_input_format='best_effort')
        out = {}
        for fixture, tile in STAGES.items():
            sql = open(os.path.join(SQL, tile + '.sql'), encoding='utf-8').read()
            raw = http(port, sql, body='', default_format='JSON', output_format_json_quote_denormals='1',
                       param_start=ts(FROM), param_end=ts(END), param_step=str(STEP))
            out[fixture] = json.loads(raw)
        return version, out
    finally:
        subprocess.run(['docker', 'rm', '-f', name], capture_output=True)


def main():
    check = '--check' in sys.argv
    os.makedirs(OUT, exist_ok=True)
    version, quiet = run(False)
    _, dropped = run(True)
    files = {f'{k}.json': v for k, v in quiet.items()}
    files['rum-spans-dropped-name.dropped.json'] = dropped['rum-spans-dropped-name']
    bad = 0
    for fname, body in files.items():
        body = {'data': body['data'], 'meta': body['meta'], 'rows': body['rows']}   # the answer, not its timings
        text = json.dumps(body, indent=1, sort_keys=True) + '\n'
        path = os.path.join(OUT, fname)
        if check:
            have = open(path, encoding='utf-8').read() if os.path.exists(path) else None
            if have != text:
                print(f'[FAIL] {fname} differs from what ClickHouse {version} answers'); bad += 1
        else:
            open(path, 'w', encoding='utf-8').write(text)
    print(f'[{"FAIL" if bad else "PASS"}] {len(files)} answers from ClickHouse {version}' + (' (checked)' if check else ' (written)'))
    return bad


if __name__ == '__main__':
    sys.exit(main())
