#!/usr/bin/env python3
"""The four observability-page stages that read krateo-portal-rollup's summary tables send the vendored
statement, VERBATIM, and nothing else.

  obs-error-log-digest / digest, tot   obs-resource-usage-series / usage
  obs-log-stream / stream               obs-reconcile-perf / phases

The statements are cut from observability's docs/portal-rollups.md at the tag in files/rollup/SOURCE
(scripts/vendor-portal-rollups.py --check says the files are that cut). This test renders the chart,
resolves each RESTAction through snowplow's own path renderer (test-ra-input-gates' resolver) for every
range the page offers and, for the log tail, every service / limit shape, decodes the query exactly once,
and requires it to be the vendored text with the stage's own values put in the placeholders: {iv}
(`24 HOUR`...), {bk} (the usage bucket), {lim} (the clamped limit), {svc_cond} / {svc} (the service
condition and the sanitised name). Nothing is retyped, so the statement ClickHouse runs is the one
observability tested against the original stage text.

What the RESTAction owns, and this checks: which ranges a stage accepts and the window each maps to (the
page's 6h chip is read as 24 hours by the log stages, as before), the usage bucket per range, the limit
clamp (default 40, cap 1000), the service name sanitiser. Every one of them as the stage had them before
the switch (the LOGS / PHASES / USAGE tables below).

A stage switches in its own pull request (its tables backfill on their own schedule), so a stage whose request reads no
krateo_portal_* table is left as it is. CONTROLS. A statement with one byte changed is refused; a switched stage that
still scans its source table is refused.

Usage: test-obs-rollup.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import re
import sys
from urllib.parse import unquote

HERE = os.path.dirname(os.path.abspath(__file__))
ROLLUP = os.path.join(os.path.dirname(HERE), 'helm', 'observability-page', 'files', 'rollup')


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


traces = _load('traces', 'test-observability-traces.py')   # its render() of observability-page
gates = traces.gates                                        # snowplow's resolver, modelled


def vendored(name):
    return open(os.path.join(ROLLUP, name + '.sql'), encoding='utf-8').read()


def sent(chart, ra_name, step, extras):
    ra = chart.get('RESTAction', ra_name)
    stub = {s['name']: {'data': []} for s in ra['spec']['api']}
    requests, _, _ = gates.resolve(ra, extras, stub)
    paths = [p for s, p, _ in requests if s == step]
    assert len(paths) == 1, f'{ra_name}/{step} {extras}: {len(paths)} requests'
    assert paths[0].startswith('/?query='), paths[0]
    return unquote(paths[0][len('/?query='):])


# The windows each stage accepted before the switch (the RESTAction's own jq, unchanged by it).
LOGS = {'1h': '1 HOUR', '24h': '24 HOUR', '7d': '7 DAY', '6h': '24 HOUR', 'bogus': '24 HOUR', None: '24 HOUR'}
PHASES = {'1h': '1 HOUR', '6h': '6 HOUR', '24h': '24 HOUR', '7d': '7 DAY', 'bogus': '24 HOUR', None: '24 HOUR'}
USAGE = {'1h': ('1 HOUR', '2 MINUTE'), '6h': ('6 HOUR', '15 MINUTE'), '24h': ('24 HOUR', '1 HOUR'), '7d': ('7 DAY', '6 HOUR'),
         'bogus': ('24 HOUR', '1 HOUR'), None: ('24 HOUR', '1 HOUR')}

# (service, limit as the page sends it, limit the stage clamps it to); the sanitiser keeps letters, digits, dot, hyphen.
STREAM_CASES = [('', None, 40), ('', '1000', 1000), ('', '1001', 1000), ('', '0', 40), ('', '-3', 40), ('', 'abc', 40), ('', '7', 7),
                ('installer', None, 40), ('foo-bar', '25', 25), ("a'b;c d", None, 40), ('x.y-z_1', '5', 5)]


def sanitised(svc):
    return re.sub(r'[^a-zA-Z0-9.-]', '', svc)


def expected(stage, **v):
    sql = vendored(stage)
    for k, val in v.items():
        sql = sql.replace('{' + k + '}', val)
    return sql


def cases(chart):
    """(label, ra, step, extras, the statement it must send)."""
    out = []
    for rng, iv in LOGS.items():
        ex = {} if rng is None else {'range': rng}
        out.append((f'digest {rng}', 'obs-error-log-digest', 'digest', ex, expected('digest', iv=iv)))
        out.append((f'tot {rng}', 'obs-error-log-digest', 'tot', ex, expected('tot', iv=iv)))
        for svc, lim, want_lim in STREAM_CASES:
            ex2 = dict(ex)
            if svc:
                ex2['serviceName'] = svc
            if lim is not None:
                ex2['limit'] = lim
            clean = sanitised(svc)
            cond = expected('stream-svc-cond', svc=clean).rstrip('\n') if clean else ''
            out.append((f'stream {rng} svc={svc!r} limit={lim}', 'obs-log-stream', 'stream', ex2,
                        expected('stream', iv=iv, lim=str(want_lim), svc_cond=cond)))
    for rng, iv in PHASES.items():
        out.append((f'phases {rng}', 'obs-reconcile-perf', 'phases', {} if rng is None else {'range': rng}, expected('phases', iv=iv)))
    for rng, (iv, bk) in USAGE.items():
        out.append((f'usage {rng}', 'obs-resource-usage-series', 'usage', {} if rng is None else {'range': rng}, expected('usage', iv=iv, bk=bk)))
    return out


def problems(label, got, want):
    out = []
    if got != want:
        out.append(f'{label}: the request is not the vendored statement\n  got  {got!r}\n  want {want!r}')
    left = re.findall(r'\{(?:iv|bk|lim|svc|svc_cond)\}', got)
    if left:
        out.append(f'{label}: placeholder left in the request: {left}')
    return out


# The tables each stage's statement reads (docs/portal-rollups.md): the gate of its own switch is those tables' backfill.
TABLES = {'digest': {'krateo_portal_error_1m', 'krateo_portal_log_stream'}, 'tot': {'krateo_portal_error_1m', 'krateo_portal_log_stream'},
          'usage': {'krateo_portal_usage_1m'}, 'stream': {'krateo_portal_log_stream', 'krateo_portal_log_services'},
          'phases': {'krateo_portal_hist_1m'}}
# A stage is SWITCHED when its request reads a krateo_portal_* table. Each stage switches in its own pull request (its tables
# are backfilled on their own schedule), so this test checks the stages that have switched and leaves the others as they are.


def main():
    chart = traces.render()
    failures = []
    n = 0
    switched = {}
    for label, ra, step, extras, want in cases(chart):
        got = sent(chart, ra, step, extras)
        on = 'krateo_portal_' in got
        switched[step] = switched.get(step, on) and on if step in switched else on
        if not on:
            continue
        n += 1
        failures += problems(label, got, want)
        reads = set(re.findall(r'krateo_portal_\w+', got))
        # the service condition adds log_services to a scoped stream; every other request reads exactly the stage's tables
        if not (TABLES[step] >= reads and reads):
            failures.append(f'{label}: reads {sorted(reads)}, the stage\'s tables are {sorted(TABLES[step])}')
    names = sorted(k for k, v in switched.items() if v)
    print(f'{"[FAIL]" if failures else "[PASS]"} {n} requests of the switched stages ({", ".join(names) or "none yet"}) are the vendored statements')

    # CONTROL 1: one changed byte in a vendored statement, or one added, is refused (the check run on the statement itself).
    stmt = expected('phases', iv='24 HOUR')
    ok = bool(problems('control', stmt, stmt.replace('MINUTE', 'MINUTf', 1)) and problems('control', stmt + ' ', stmt)
              and not problems('control', stmt, stmt))
    print(f'{"[PASS]" if ok else "[FAIL]"} control: a statement with one byte changed, or one byte added, is refused')
    if not ok:
        failures.append('control 1: a mutated statement was accepted')
    # CONTROL 2: a switched stage does not still scan its source table for the window.
    for ra, step, table in (('obs-error-log-digest', 'digest', 'otel_logs'), ('obs-error-log-digest', 'tot', 'otel_logs'),
                            ('obs-log-stream', 'stream', 'otel_logs'), ('obs-reconcile-perf', 'phases', 'otel_metrics_histogram'),
                            ('obs-resource-usage-series', 'usage', 'otel_metrics_gauge')):
        sql = sent(chart, ra, step, {'range': '1h'})
        if 'krateo_portal_' not in sql:
            continue
        raw = re.findall(r'FROM\s+(otel_\w+)', sql)
        # phases reads otel_metrics_histogram for the edge minute only: the rollup is the other FROM
        if not (table not in raw or step == 'phases'):
            failures.append(f'{ra}/{step}: still reads {table} for its window (FROM {raw})')
    print(f'{"[PASS]" if not failures else "[FAIL]"} no switched stage reads its source table for the window')
    for f in failures:
        print(f)
    print(f'{"FAILED" if failures else "ok"}: {len(failures)} failure(s)')
    return min(len(failures), 125)


if __name__ == '__main__':
    sys.exit(main())
