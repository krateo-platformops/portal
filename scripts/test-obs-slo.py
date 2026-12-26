#!/usr/bin/env python3
"""The observability page's SLOs tab (decided 2026-11-16: the approved mockup, a tab, admins only).

Over the chart as rendered, and through snowplow's own path renderer:
  - every stage sends its statement from files/slo/ VERBATIM as ClickHouse's `query`, with
    default_format=JSON and output_format_json_quote_denormals=1, and the range chip's window as the
    statement's own param_start / param_end ([now - range, now + 1 s));
  - the filter, over the real responses observability read on the demo cluster (scripts/fixtures/obs-slo,
    ClickHouse 26.10, the same settings), gives the figures the mockup shows: 99.9845 % / 100 %,
    114 failed of 736,961 calls, and NO percentile while the window spans the 11 Nov layout change;
  - the rules sli-span-metrics.sql states hold: one row per layout means "layout changed", no row or a
    NULL means "no samples" (never 0 or 100 %), `inf` is "> last bound", and an SLI is above its target
    only when its whole interval is;
  - a stage that could not be read says so, rather than reading as no traffic;
  - the latency card holds the explanation or the table, never both; the table and the tiles are
    exception-only (orange above target, nothing when met).
That the vendored statements equal the pinned source is scripts/vendor-sli-sql.py --check.

Usage: test-obs-slo.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import importlib.util
import json
import os
import sys
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, 'fixtures', 'obs-slo')
SLO = os.path.join(os.path.dirname(HERE), 'helm', 'observability-page', 'files', 'slo')


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


traces = _load('traces', 'test-observability-traces.py')   # render() of observability-page
gates = traces.gates
tbi = traces.tbi

RA = 'obs-slo'
STAGES = {'avail': 'maintenance-4-availability', 'apiLat': '2-api-latency', 'uiLat': '3-ui-latency', 'fetch': '4-widget-fetch', 'burn': 'maintenance-5-burn',
          'avail30': 'maintenance-6-availability-budget-30d', 'burn1h': 'maintenance-5-burn'}
FIXED = {'avail30': 2592000, 'burn1h': 3600}         # the SLO's own window and the burn line's, whatever the range
SECONDS = {'1h': 3600, '6h': 21600, '24h': 86400, '7d': 604800}


def fx(name):
    return json.load(open(os.path.join(FIX, name + '.json'), encoding='utf-8'))


# The demo cluster today: krateo_slo_daily does not exist, and ClickHouse answers 404 with this body (read by
# observability, 2026-11-16). snowplow records it as a Failure envelope under the errorKey.
UNKNOWN_TABLE = {'__status__': {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'code': 404,
                                'message': open(os.path.join(FIX, 'demo-unknown-table.body.txt'), encoding='utf-8').read()}}
WEEK = {'avail': fx('stmt1-7d'), 'apiLat': fx('stmt2-7d'), 'uiLat': fx('stmt3-7d'), 'fetch': fx('stmt4-7d'), 'burn': fx('stmt5-7d'),
        'avail30': UNKNOWN_TABLE, 'burn1h': fx('stmt5-7d')}


def ch(rows):
    return {'meta': [], 'data': rows, 'rows': len(rows)}


def resolve(c, extras=None, responses=None):
    reqs, _, out = gates.resolve(c.get('RESTAction', RA), extras or {}, copy.deepcopy(WEEK if responses is None else responses))
    return reqs, out


def expect(problems, label, got, want):
    if got != want:
        problems.append(f'{label}: got {got!r}, want {want!r}')


def check_requests(c):
    p = []
    for rng in ('1h', '6h', '24h', '7d', None):
        reqs, _ = resolve(c, {} if rng is None else {'range': rng})
        expect(p, f'{rng}: one request per statement', [r[0] for r in reqs], list(STAGES))
        for name, path, _ in reqs:
            q = parse_qs(urlsplit(path).query, keep_blank_values=True)
            stmt = open(os.path.join(SLO, STAGES[name] + '.sql'), encoding='utf-8').read()
            expect(p, f'{rng} {name}: the statement, verbatim', q.get('query'), [stmt])
            expect(p, f'{rng} {name}: settings', (q.get('default_format'), q.get('output_format_json_quote_denormals')), (['JSON'], ['1']))
            import datetime
            start, end = (datetime.datetime.strptime(q[k][0], '%Y-%m-%d %H:%M:%S') for k in ('param_start', 'param_end'))
            expect(p, f'{rng} {name}: window (end exclusive, +1 s)', int((end - start).total_seconds()), FIXED.get(name, SECONDS[rng or '24h']) + 1)
            expect(p, f'{rng} {name}: nothing else on the request', sorted(q), ['default_format', 'output_format_json_quote_denormals', 'param_end', 'param_start', 'query'])
    return p


def check_week(c):
    """The real 7-day responses from the demo cluster: the mockup's first board."""
    p = []
    _, out = resolve(c, {'range': '7d'})
    av = {a['key']: a for a in out['availability']}
    expect(p, 'API availability', (av['snowplow']['value'], av['snowplow']['below']), ('99.9845 %', False))
    # OBS-5: the figure says whether it meets its target, then the counts.
    expect(p, 'API detail: the verdict, then the counts', av['snowplow']['detail'].split(' · ')[0:2], ['Meets the 99.9 % target', '114 failed of 736,961 calls'])
    expect(p, 'the window, in range mode, governs every card', out['window']['label'].startswith('WINDOW · last 7 days · '), True)
    expect(p, 'UI availability', av['krateo-frontend']['value'], '100 %')
    expect(p, 'UI detail carries the widget fetches', av['krateo-frontend']['detail'].endswith('widget fetches: 0 failed of 59,835'), True)
    expect(p, 'the API window spans two layouts', out['layoutChanged'], True)
    rows = {r['objective']: r for r in out['latency']}
    expect(p, 'API row', (rows['API · every snowplow request']['state'], rows['API · every snowplow request']['n']), ('layoutChanged', 736961))
    expect(p, 'form.submit has samples in one layout only', (rows['UI · submit a form']['state'], rows['UI · submit a form']['p95'], rows['UI · submit a form']['n']), ('met', 'between 100 ms and 250 ms', 62))
    expect(p, 'page.publish has none', (rows['UI · publish a page']['state'], rows['UI · publish a page']['n']), ('noSamples', 0))
    expect(p, 'the note names the window', '7-day figures' in out['note'], True)
    return p


def check_one_layout(c):
    p = []
    _, out = resolve(c, {'range': '24h'}, dict(WEEK, apiLat=fx('stmt2-1layout')))
    api = out['latency'][0]
    expect(p, 'one layout: a percentile', (out['layoutChanged'], api['state'], api['p95'], api['n']), (False, 'met', 'between 100 ms and 250 ms', 1614))
    return p


def check_rules(c):
    p = []
    bounds = [25, 50, 100, 250, 500, 750, 1000, 1500, 2000, 2500, 5000, 10000]
    row = lambda lo, up, ok, n=100: {'bounds_ms': bounds, 'n': n, 'p95_lower_ms': lo, 'p95_upper_ms': up, 'p95_within_target': ok}
    for label, r, want in [
        # OBS-5: the interval in words, not "(2.5 s, 5.0 s]".
        ('overflow is "above the last bound"', row(10000, 'inf', 0), ('above', 'above 10.0 s')),
        ('a whole interval above the target', row(500, 750, 0), ('above', 'between 500 ms and 750 ms')),
        ('an interval that straddles the target', row(250, 1000, 0), ('atTarget', 'between 250 ms and 1.0 s')),
        ('upper equal to the target is met (le)', row(250, 500, 1), ('met', 'between 250 ms and 500 ms')),
        ('64-bit counts may arrive quoted', dict(row(0, 25, 1), n='307317'), ('met', 'between 0 ms and 25 ms')),
        # A p95 from fewer than 20 samples is no verdict (neutral, never above): the bucket edge of a handful of samples proves nothing.
        ('19 samples: too few, whatever the interval says', row(500, 750, 0, n=19), ('fewSamples', 'Too few samples: 19')),
        ('19 samples in a met interval: still too few', row(0, 25, 1, n=19), ('fewSamples', 'Too few samples: 19')),
        ('20 samples is enough', row(500, 750, 0, n=20), ('above', 'between 500 ms and 750 ms')),
    ]:
        _, out = resolve(c, {}, dict(WEEK, apiLat=ch([r])))
        expect(p, label, (out['latency'][0]['state'], out['latency'][0]['p95']), want)
        if want[0] == 'fewSamples':
            expect(p, label + ': the params carry the count', out['latency'][0]['p95Params'], {'kind': 'few', 'count': int(want[1].rsplit(' ', 1)[1])})
            continue
        words = want[1].split(' ')
        expect(p, label + ': the sentence by its params (the English is only the fallback)', out['latency'][0]['p95Params'],
               {'kind': 'above', 'hi': ' '.join(words[1:])} if words[0] == 'above' else {'kind': 'between', 'lo': ' '.join(words[1:3]), 'hi': ' '.join(words[4:])})
    _, out = resolve(c, {}, dict(WEEK, avail=ch([{'sli_service': 'snowplow', 'calls': 0, 'sli_errors': 0, 'availability': None}]), burn=ch([])))
    av = {a['key']: a for a in out['availability']}
    expect(p, 'no calls is no samples, not 100 %', (av['snowplow']['value'], av['snowplow']['detail']), ('—', 'No calls in this window.'))
    expect(p, 'a class with no row at all is no samples too', av['krateo-frontend']['value'], '—')
    _, out = resolve(c, {}, dict(WEEK, avail=ch([{'sli_service': 'snowplow', 'calls': 10000, 'sli_errors': 20, 'availability': 0.998}])))
    expect(p, 'below 99.9 % is flagged', [a['below'] for a in out['availability'] if a['key'] == 'snowplow'], [True])
    expect(p, 'below 99.9 % says it misses the target', [a['detail'].split(' · ')[0] for a in out['availability'] if a['key'] == 'snowplow'],
           ['Below the 99.9 % target'])
    _, out = resolve(c, {}, {k: v for k, v in WEEK.items() if k not in ('avail', 'apiLat')})
    expect(p, 'an unreadable statement says so', ([a['detail'] for a in out['availability']][0], out['latency'][0]['p95']),
           ('Couldn’t read this from the log and trace store.', 'Couldn’t read this from the log and trace store.'))
    expect(p, 'an unreadable API latency is not a layout change', out['layoutChanged'], False)
    expect(p, 'an unreadable statement says so by params', out['latency'][0]['p95Params'], {'kind': 'error'})
    expect(p, 'a read that failed has no sample count (never 0)', out['latency'][0]['n'], None)
    unread = tbi.resolved_widget(c, 'Table', 'obs-slo-latency', out, {'range': 'x'}, 'latency table (unread)')['spec']['widgetData']['dataSource']
    sc = {row[0]['stringValue']: {d['valueKey']: d for d in row} for row in unread}['API · every snowplow request']['samples']
    expect(p, 'its samples cell is a dash with no catalog key, not "0"', (sc['stringValue'], sc['stringValueKey'], sc['stringValueParams']), ('—', '', {}))
    return p


def check_30d(c):
    """Board 3, once krateo_slo_daily exists: observability's fixtures from the chart's real DDL."""
    p = []
    av = lambda out: {a['key']: a for a in out['availability']}
    # Two days of data: figures, no bar yet, and an overspent UI budget.
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, avail30=fx('30d-1-two-classes')))
    a = av(out)
    expect(p, '30d mode', (out['mode'], out['availTitle']), ('30d', 'Availability · target ≥ 99.9 % over 30 days'))
    expect(p, 'API over 30 days', (a['snowplow']['value'], a['snowplow']['below'], a['snowplow']['showBar']), ('99.9867 %', False, False))
    # The strip's tile reads the same figure with two decimals, rounded down, in this mode too (the picture of 24 Dec showed a dash).
    expect(p, '30d mode: the health tile has the figure, two decimals rounded down', (out['health']['value'], out['health']['detailKey']), ('99.98 %', 'app.observability.health.availability-detail'))
    expect(p, 'fewer than 30 days: the count, no bar', a['snowplow']['budget'], 'Budget from 30 days of data: 2 of 30 so far.')
    expect(p, 'an overspent budget says so, in red', (a['krateo-frontend']['budget'], a['krateo-frontend']['budgetColor'], a['krateo-frontend']['below']),
           ('Error budget spent: availability below 99.9 % over 30 days.', 'red', True))
    expect(p, 'the note names the days with data', '2 of them have data so far' in out['note'], True)
    # OBS-5: "WINDOW · LAST 24 HOURS" sat above the 30-day availability; in 30-day mode it is the latency's.
    expect(p, '30d mode: the range window is the latency\'s', out['window']['label'].startswith('LATENCY WINDOW · last 7 days · '), True)
    expect(p, '30d mode: the verdict over 30 days', (a['snowplow']['detail'].split(' · ')[0], a['krateo-frontend']['detail'].split(' · ')[0]),
           ('Meets the 99.9 % target', 'Below the 99.9 % target'))
    # A full month: the bar appears.
    full = fx('30d-1-two-classes')
    full['data'] = [dict(r, days_with_data=30) for r in full['data']]
    _, out = resolve(c, {}, dict(WEEK, avail30=full))
    a = av(out)
    expect(p, '30 days: the bar and the remaining budget', (a['snowplow']['showBar'], a['snowplow']['budgetPercent'], a['snowplow']['budget']),
           (True, 87, 'Error budget left 86.7 %'))
    # No calls, and a class with no row at all, are both "no samples", never 100 %.
    _, out = resolve(c, {}, dict(WEEK, avail30=fx('30d-1-calls-zero')))
    a = av(out)
    expect(p, 'calls = 0 is no samples', (a['krateo-frontend']['value'], a['krateo-frontend']['detail'], a['krateo-frontend']['budget']),
           ('—', 'No interactions in the last 30 days.', ''))
    expect(p, 'a class with no row is no samples', (a['snowplow']['value'], a['snowplow']['detail']), ('—', 'No calls in the last 30 days.'))
    _, out = resolve(c, {}, dict(WEEK, avail30=fx('30d-1-empty-window')))
    expect(p, 'an empty window', [x['value'] for x in out['availability']], ['—', '—'])
    # The last hour burning past the alerts' line.
    hot = {'meta': [], 'data': [{'sli_service': 'snowplow', 'calls': 1000, 'sli_errors': 16, 'burn_rate': 16.0}], 'rows': 1}
    _, out = resolve(c, {}, dict(WEEK, avail30=full, burn1h=hot))
    a = av(out)
    expect(p, 'fast burn is named', (a['snowplow']['burning'], a['snowplow']['detail'].endswith('above the 14.4× line the alerts page on')), (True, True))
    # The table missing falls back to the range's figures (board 1); any other failure says so.
    _, out = resolve(c, {'range': '7d'})
    expect(p, 'UNKNOWN_TABLE falls back to the range', (out['mode'], av(out)['snowplow']['value']), ('range', '99.9845 %'))
    other = {'__status__': {'kind': 'Status', 'status': 'Failure', 'code': 500, 'message': 'Code: 241. DB::Exception: Memory limit exceeded'}}
    _, out = resolve(c, {}, dict(WEEK, avail30=other))
    expect(p, 'another failure is reported, not hidden', (out['mode'], av(out)['snowplow']['detail']), ('error', 'Couldn’t read this from the log and trace store.'))
    return p


def check_maintenance(c):
    """Maintenance-aware statements: the columns after the original's, read when present, in whole minutes rounded up."""
    p = []
    note = lambda out, k: (out['maintenance'][k] or {}).get('text')
    withcol = lambda src, **cols: ch([dict(r, **cols) for r in src['data']])
    full = fx('30d-1-two-classes')
    full['data'] = [dict(r, days_with_data=30) for r in full['data']]
    # Today's statements have no such columns: no notes, no minutes anywhere.
    _, out = resolve(c, {'range': '7d'})
    expect(p, 'no columns (range): no notes', out['maintenance'], {'avail': None, 'notApplied': None, 'burn': None})
    expect(p, 'no columns (range): minutes absent', any('maintenanceMinutes' in a or 'burnMaintenanceMinutes' in a for a in out['availability']), False)
    _, out = resolve(c, {}, dict(WEEK, avail30=full))
    expect(p, 'no columns (30d): no notes', out['maintenance'], {'avail': None, 'notApplied': None, 'burn': None})
    expect(p, 'no columns (30d): minutes absent', any('maintenanceMinutes' in a or 'maintenanceNotAppliedMinutes' in a for a in out['availability']), False)
    # The range's figures: the avail statement's column, whole minutes rounded up.
    for secs, want in [(0, None), (1, 1), (59, 1), (60, 1), (61, 2), (3600, 60)]:
        _, out = resolve(c, {'range': '7d'}, dict(WEEK, avail=withcol(WEEK['avail'], maintenance_seconds=secs, window_seconds=604801)))
        expect(p, f'range, {secs} s', (note(out, 'avail'), out['availability'][0].get('maintenanceMinutes')),
               (None if want is None else f'Maintenance excluded: {want} min in this window', want if want is not None else 0))
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, avail=withcol(WEEK['avail'], maintenance_seconds='61')))
    expect(p, 'range: a 64-bit count arrives quoted', out['maintenance']['avail']['textParams'], {'minutes': 2})
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, avail=withcol(WEEK['avail'], maintenance_seconds=61), burn=withcol(WEEK['burn'], maintenance_seconds=120)))
    expect(p, 'range: the burn window has its own note', (out['maintenance']['burn']['textKey'], out['maintenance']['burn']['textParams']),
           ('app.observability.slo-maintenance.burn', {'minutes': 2}))
    expect(p, 'range: the key and the parameter', (out['maintenance']['avail']['textKey'], out['maintenance']['avail']['textParams']),
           ('app.observability.slo-maintenance.excluded', {'minutes': 2}))
    # The 30-day figure and what is not applied to it yet.
    for secs, pending, want, want_pending in [(0, 0, None, None), (1, 0, 'Maintenance excluded: 1 min in this window', None),
                                              (3600, 0, 'Maintenance excluded: 60 min in this window', None),
                                              (3600, 90, 'Maintenance excluded: 60 min in this window', '2 min of maintenance not yet applied to the 30-day figure'),
                                              (0, 1, None, '1 min of maintenance not yet applied to the 30-day figure')]:
        _, out = resolve(c, {}, dict(WEEK, avail30=withcol(full, maintenance_seconds=secs, maintenance_not_applied_seconds=pending, window_seconds=2592000)))
        expect(p, f'30d, {secs} s excluded, {pending} s not applied', (out['mode'], note(out, 'avail'), note(out, 'notApplied')), ('30d', want, want_pending))
    _, out = resolve(c, {}, dict(WEEK, avail30=withcol(full, maintenance_seconds=61, maintenance_not_applied_seconds=90), burn1h=withcol(WEEK['burn1h'], maintenance_seconds=3000)))
    expect(p, '30d: the keys and parameters', [(out['maintenance'][k]['textKey'], out['maintenance'][k]['textParams']) for k in ('avail', 'notApplied', 'burn')],
           [('app.observability.slo-maintenance.excluded', {'minutes': 2}), ('app.observability.slo-maintenance.not-applied', {'minutes': 2}),
            ('app.observability.slo-maintenance.burn', {'minutes': 50})])
    expect(p, '30d: per-figure minutes', [(a.get('maintenanceMinutes'), a.get('maintenanceNotAppliedMinutes')) for a in out['availability']], [(2, 2), (2, 2)])
    # WHERE the notes are drawn: inside the Availability card, under its title, because every one of them is about the availability figure (its range or
    # 30 days, what is not applied to the 30-day figure, the burn window). The latency statements are the original ones, which exclude nothing, so the
    # Latency card says nothing about maintenance. The card holds the notes only while one exists (no empty row).
    card = lambda out: [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Card', 'obs-slo-avail-card', out, {}, 'availability card')['spec']['widgetData']['items']]
    _, with_note = resolve(c, {}, dict(WEEK, avail30=withcol(full, maintenance_seconds=3600, maintenance_not_applied_seconds=0, window_seconds=2592000)))
    expect(p, 'a note: the Availability card holds the notes, then the figures', card(with_note), ['obs-slo-maintenance', 'obs-slo-avail-row'])
    _, none = resolve(c, {}, dict(WEEK, avail30=full))
    expect(p, 'CONTROL no note: the card holds the figures alone', card(none), ['obs-slo-avail-row'])
    tab = [i['resourceRefId'] for i in c.get('Col', 'obs-tab-slos')['spec']['widgetData']['items']]
    expect(p, 'the tab no longer draws the notes under the window line', 'obs-slo-maintenance' in tab, False)
    lat = [open(os.path.join(SLO, STAGES[k] + '.sql'), encoding='utf-8').read() for k in ('apiLat', 'uiLat')]
    expect(p, 'the latency statements exclude no maintenance (so the Latency card says nothing of it)', [('maintenance' in t) for t in lat], [False, False])
    expect(p, 'the notes are about the availability statement, the not-applied rows and the burn window only', sorted(out['maintenance']), ['avail', 'burn', 'notApplied'])
    # A column that is NULL reads as 0. No rows is "no samples", as before.
    _, out = resolve(c, {}, dict(WEEK, avail30=withcol(full, maintenance_seconds=None, maintenance_not_applied_seconds=None)))
    expect(p, 'NULL columns: no notes', out['maintenance'], {'avail': None, 'notApplied': None, 'burn': None})
    _, out = resolve(c, {}, dict(WEEK, avail30=ch([]), burn1h=ch([])))
    expect(p, 'empty rows: today\'s no-samples path', (out['mode'], [x['value'] for x in out['availability']], out['maintenance']), ('30d', ['—', '—'], {'avail': None, 'notApplied': None, 'burn': None}))
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, avail=ch([]), burn=ch([])))
    expect(p, 'empty rows (range): no samples', ([x['value'] for x in out['availability']], out['maintenance']['avail']), (['—', '—'], None))
    # A twin keeps the row of a class whose every point fell in maintenance: calls 0, availability / burn NULL. It is "no samples"
    # (the same "—" and wording as no row), never 0 % or 100 %, and the maintenance still shows.
    allm = lambda extra=None: ch([dict({'sli_service': k, 'calls': 0, 'sli_errors': 0, 'availability': None, 'window_seconds': 604801, 'maintenance_seconds': 604801}, **(extra or {}))
                                  for k in ('snowplow', 'krateo-frontend')])
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, avail=allm(), burn=ch([{'sli_service': k, 'calls': 0, 'sli_errors': 0, 'burn_rate': None, 'window_seconds': 604801, 'maintenance_seconds': 604801}
                                                                          for k in ('snowplow', 'krateo-frontend')])))
    a = {x['key']: x for x in out['availability']}
    expect(p, 'range, all in maintenance: no samples', [(a[k]['value'], a[k]['below'], a[k]['detail']) for k in a],
           [('—', False, 'No calls outside maintenance in this window.'), ('—', False, 'No interactions outside maintenance in this window.')])
    expect(p, 'range, all in maintenance: the key', {x['detailKey'] for x in a.values()}, {'app.observability.slo-maintenance.no-calls-range'})
    expect(p, 'range, all in maintenance: no burn in the line', any('burn' in x['detail'] for x in a.values()), False)
    expect(p, 'range, all in maintenance: the health tile reads no samples', (out['health']['value'], out['health']['detail']), ('—', 'no samples in this window'))
    expect(p, 'range, all in maintenance: the maintenance still shows', note(out, 'avail'), 'Maintenance excluded: 10081 min in this window')
    full_m = ch([{'sli_service': k, 'calls': 0, 'sli_errors': 0, 'availability': None, 'error_budget_calls': None, 'budget_remaining': None,
                  'first_day': '2026-11-01', 'last_day': '2026-11-30', 'days_with_data': 30, 'window_seconds': 2592001,
                  'maintenance_seconds': 2592001, 'maintenance_not_applied_seconds': 0} for k in ('snowplow', 'krateo-frontend')])
    _, out = resolve(c, {}, dict(WEEK, avail30=full_m, burn1h=ch([])))
    a = {x['key']: x for x in out['availability']}
    expect(p, '30d, all in maintenance: no samples, no bar, no budget', [(a[k]['value'], a[k]['below'], a[k]['showBar'], a[k]['budget'], a[k]['detail']) for k in a],
           [('—', False, False, '', 'No calls outside maintenance in the last 30 days.'), ('—', False, False, '', 'No interactions outside maintenance in the last 30 days.')])
    expect(p, '30d, all in maintenance: the key', {x['detailKey'] for x in a.values()}, {'app.observability.slo-maintenance.no-calls-30d'})
    expect(p, '30d, all in maintenance: the health tile reads no samples', (out['health']['value'], out['health']['detail']), ('—', 'no samples in this window'))
    expect(p, '30d, all in maintenance: the maintenance still shows, nothing pending', (note(out, 'avail'), note(out, 'notApplied')), ('Maintenance excluded: 43201 min in this window', None))
    # Calls 0 with NO maintenance, or no row at all, keep today's wording and keys (nothing was excluded).
    zero = ch([{'sli_service': k, 'calls': 0, 'sli_errors': 0, 'availability': None, 'window_seconds': 604801, 'maintenance_seconds': 0} for k in ('snowplow', 'krateo-frontend')])
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, avail=zero))
    expect(p, 'range, calls 0, no maintenance: the plain wording', [(x['detail'], x['detailKey']) for x in out['availability']],
           [('No calls in this window.', 'app.observability.slo-detail.none-range'), ('No interactions in this window.', 'app.observability.slo-detail.none-range')])
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, avail=ch([])))
    expect(p, 'range, no row: the plain wording', {x['detailKey'] for x in out['availability']}, {'app.observability.slo-detail.none-range'})
    _, out = resolve(c, {}, dict(WEEK, avail30=ch([dict(r, maintenance_seconds=0, maintenance_not_applied_seconds=0) for r in full_m['data']])))
    expect(p, '30d, calls 0, no maintenance: the plain wording', [(x['detail'], x['detailKey']) for x in out['availability']],
           [('No calls in the last 30 days.', 'app.observability.slo-detail.none-30d'), ('No interactions in the last 30 days.', 'app.observability.slo-detail.none-30d')])
    _, out = resolve(c, {}, dict(WEEK, avail30=ch([])))
    expect(p, '30d, no row: the plain wording', {x['detailKey'] for x in out['availability']}, {'app.observability.slo-detail.none-30d'})
    # Calls 0 with maintenance in only the OTHER window does not count: the range statement says what the range's own maintenance was.
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, avail=zero, burn=ch([{'sli_service': 'snowplow', 'calls': 0, 'burn_rate': None, 'maintenance_seconds': 600}])))
    expect(p, 'range: the burn window\'s maintenance does not word the availability line', {x['detailKey'] for x in out['availability']}, {'app.observability.slo-detail.none-range'})
    # One class all in maintenance, the other with calls: only the first reads as no samples.
    mixed = ch([{'sli_service': 'snowplow', 'calls': 0, 'sli_errors': 0, 'availability': None, 'window_seconds': 604801, 'maintenance_seconds': 600},
                {'sli_service': 'krateo-frontend', 'calls': 1000, 'sli_errors': 0, 'availability': 1, 'window_seconds': 604801, 'maintenance_seconds': 600}])
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, avail=mixed))
    expect(p, 'one class all in maintenance: its value only', [x['value'] for x in out['availability']], ['—', '100 %'])
    # The flex lists a note only when it has one.
    _, out = resolve(c, {}, dict(WEEK, avail30=withcol(full, maintenance_seconds=61, maintenance_not_applied_seconds=0)))
    expect(p, 'only the avail note is queued', (out['maintenance']['avail'] is not None, out['maintenance']['notApplied'], out['maintenance']['burn']), (True, None, None))
    return p


def check_not_read_vs_empty(c):
    """A stage that never started (time ran out) leaves NO key, neither its data nor its error; a read that worked and found nothing leaves []."""
    p = []
    ra = c.get('RESTAction', RA)

    def out_of(drop=(), empty=()):
        _, d, _ = gates.resolve(ra, {}, copy.deepcopy(WEEK))
        for k in drop:
            d.pop(k, None)
            d.pop(k + 'Error', None)
        for k in empty:
            d[k] = []
            d.pop(k + 'Error', None)
        return tbi.jq(ra['spec']['filter'], d)
    api = lambda out: (out['latency'][0]['state'], out['latency'][0]['p95Params'], out['latency'][0]['n'])
    expect(p, 'API latency: no key at all is NOT READ (never "no samples")', api(out_of(drop=('apiLat',))), ('error', {'kind': 'error'}, None))
    expect(p, 'API latency: an empty list is "no samples"', api(out_of(empty=('apiLat',))), ('noSamples', {'kind': 'none'}, 0))
    ui = lambda out: [(r['state'], r['n']) for r in out['latency'][1:]]
    expect(p, 'UI latency: no key at all is NOT READ on every row', set(ui(out_of(drop=('uiLat',)))), {('error', None)})
    expect(p, 'UI latency: an empty list is "no samples" on every row', set(ui(out_of(empty=('uiLat',)))), {('noSamples', 0)})
    av = lambda out: [(a['detail'], a['detailKey']) for a in out['availability']]
    expect(p, 'availability: no key at all says it could not be read, by the same sentence as a failed read', set(av(out_of(drop=('avail',)))), {('Couldn’t read this from the log and trace store.', 'app.observability.slo-detail.error')})
    expect(p, 'availability: an empty list says there are no samples', {k for _, k in av(out_of(empty=('avail',)))}, {'app.observability.slo-detail.none-range'})
    expect(p, 'the 30-day budget: no key at all is an error mode, an empty list is not', (out_of(drop=('avail30',))['mode'], out_of(empty=('avail30',))['mode']), ('error', '30d'))
    return p


def check_widgets(c):
    p = []
    _, week = resolve(c, {'range': '7d'})
    _, one = resolve(c, {'range': '24h'}, dict(WEEK, apiLat=fx('stmt2-1layout')))
    items = lambda out: [i['resourceRefId'] for i in tbi.resolved_widget(c, 'Card', 'obs-slo-latency-card', out, {'range': 'x'}, 'latency card')['spec']['widgetData']['items']]
    expect(p, 'layout changed: the explanation only', items(week), ['obs-slo-layout-changed'])
    expect(p, 'one layout: the table only', items(one), ['obs-slo-latency'])
    table = tbi.resolved_widget(c, 'Table', 'obs-slo-latency', one, {'range': 'x'}, 'latency table')['spec']['widgetData']['dataSource']
    cell = {row[0]['stringValue']: {d['valueKey']: d for d in row} for row in table}
    expect(p, 'a met row has no colour', 'color' in cell['API · every snowplow request']['p95'], False)
    expect(p, 'every row shows its samples', cell['API · every snowplow request']['samples']['stringValue'], '1614')
    expect(p, 'no samples is gray', cell['UI · publish a page']['p95'].get('color'), 'gray')
    pc = cell['UI · publish a page']
    expect(p, 'a row says its objective, its p95 and its samples by key, with the figures as params (the table is keyed cell by cell)',
           ((pc['objective']['stringValueKey'], pc['p95']['stringValueKey'], pc['p95']['stringValueParams'], pc['samples']['stringValueKey'], pc['samples']['stringValueParams'])),
           ('app.observability.slo-objective.page-publish', 'app.observability.slo-p95.cell', {'kind': 'none', 'state': 'noSamples'}, 'app.observability.slo-samples.count', {'n': 0}))
    api = cell['API · every snowplow request']
    expect(p, 'a figure row: the interval is {lo}/{hi}, the samples are a number the message formats',
           (api['p95']['stringValueParams'], api['samples']['stringValueParams']), ({'kind': 'between', 'lo': '100 ms', 'hi': '250 ms', 'state': 'met'}, {'n': 1614}))
    _, few = resolve(c, {'range': '24h'}, dict(WEEK, apiLat=ch([{'bounds_ms': [25, 50, 100, 250, 500], 'n': 7, 'p95_lower_ms': 250, 'p95_upper_ms': 500, 'p95_within_target': 1}])))
    fewcell = {d['valueKey']: d for d in next(r for r in tbi.resolved_widget(c, 'Table', 'obs-slo-latency', few, {'range': 'x'}, 'latency table (few)')['spec']['widgetData']['dataSource'] if r[0]['stringValue'] == 'API · every snowplow request')}
    expect(p, 'too few samples: the whole p95 cell is the catalog message with the count, gray, no verdict',
           (fewcell['p95']['stringValue'], fewcell['p95']['stringValueKey'], fewcell['p95']['stringValueParams'], fewcell['p95'].get('color')),
           ('Too few samples: 7', 'app.observability.samples.too-few', {'count': 7}, 'gray'))
    stat = tbi.resolved_widget(c, 'Statistic', 'obs-slo-avail-api-value', week, {'range': 'x'}, 'api value')['spec']['widgetData']
    expect(p, 'the tile value', (stat['value'], stat.get('valueStyle')), ('99.9845 %', {}))
    full = fx('30d-1-two-classes')
    full['data'] = [dict(r, days_with_data=30) for r in full['data']]
    _, month = resolve(c, {}, dict(WEEK, avail30=full))
    _, early = resolve(c, {}, dict(WEEK, avail30=fx('30d-1-two-classes')))
    tile = lambda out: [i['resourceRefId'].removeprefix('obs-slo-avail-api-') for i in
                        tbi.resolved_widget(c, 'Card', 'obs-slo-avail-api', out, {'range': 'x'}, 'api tile')['spec']['widgetData']['items']]
    expect(p, 'range mode: value and detail only', tile(week), ['value', 'detail'])
    expect(p, 'under 30 days: the budget line, no bar', tile(early), ['value', 'budget', 'detail'])
    expect(p, '30 days: the bar and the budget line', tile(month), ['value', 'budget-bar', 'budget', 'detail'])
    title = lambda out: tbi.resolved_widget(c, 'Card', 'obs-slo-avail-card', out, {'range': 'x'}, 'avail card')['spec']['widgetData']['title']
    expect(p, 'the card title follows the window', (title(week), title(month)), ('Availability · target ≥ 99.9 %', 'Availability · target ≥ 99.9 % over 30 days'))
    bar = tbi.resolved_widget(c, 'Progress', 'obs-slo-avail-api-budget-bar', month, {'range': 'x'}, 'bar')['spec']['widgetData']
    expect(p, 'the bar', (bar['percent'], bar['strokeColor']), (87, 'gray'))
    for kind, name in [('Paragraph', 'obs-slo-avail-api-budget'), ('Paragraph', 'obs-slo-avail-ui-budget'), ('Progress', 'obs-slo-avail-ui-budget-bar'), ('Card', 'obs-slo-avail-ui')]:
        tbi.resolved_widget(c, kind, name, month, {'range': 'x'}, name)
    for kind, name in [('Paragraph', 'obs-slo-window'), ('Paragraph', 'obs-slo-avail-api-detail'),
                       ('Paragraph', 'obs-slo-avail-ui-detail'), ('Statistic', 'obs-slo-avail-ui-value')]:
        tbi.resolved_widget(c, kind, name, week, {'range': 'x'}, name)
    tabs = c.get('Tabs', 'obs-main')['spec']['widgetData']['items']
    expect(p, 'SLOs follows Traces', [t['label'] for t in tabs][[t['label'] for t in tabs].index('Traces') + 1], 'SLOs')
    return p


def check_authored(c):
    for kind, name in [('Col', 'obs-tab-slos'), ('Paragraph', 'obs-slo-desc'), ('Card', 'obs-slo-avail-card'), ('Row', 'obs-slo-avail-row'),
                       ('Card', 'obs-slo-avail-api'), ('Card', 'obs-slo-avail-ui'), ('Flex', 'obs-slo-maintenance'), ('Paragraph', 'obs-slo-maintenance-avail'), ('Paragraph', 'obs-slo-maintenance-not-applied'), ('Paragraph', 'obs-slo-maintenance-burn'), ('Alert', 'obs-slo-layout-changed'), ('Tabs', 'obs-main')]:
        tbi.RESOLVED.append((f'authored {kind} {name}', c.get(kind, name)))
    return []


def check_failed_reads_say_so(c):
    """A burn rate or widget-fetch read that failed is not "none": the line says it could not be read (its own keyed message), and the control, the same
    read answering with no rows, still says nothing. A read that worked and found no burn is the calm case; a read that failed is not."""
    p = []
    av = lambda out: {a['key']: a for a in out['availability']}
    down = {'__status__': {'kind': 'Status', 'status': 'Failure', 'code': 500, 'message': 'Code: 241. DB::Exception: Memory limit exceeded'}}
    full = fx('30d-1-two-classes')
    full['data'] = [dict(r, days_with_data=30) for r in full['data']]
    # 30 days: the last hour's burn.
    _, out = resolve(c, {}, dict(WEEK, avail30=full, burn1h=down))
    a = av(out)['snowplow']
    expect(p, '30d, burn read failed: its own message', (a['detailKey'], a['detailParams']['burn'], a['detail'].endswith('last hour’s burn rate could not be read')),
           ('app.observability.slo-line.30d-unread', 'unread', True))
    expect(p, '30d, burn read failed: the availability itself is still said', a['value'], '99.9867 %')
    _, out = resolve(c, {}, dict(WEEK, avail30=full, burn1h=ch([])))
    a = av(out)['snowplow']
    expect(p, '30d, control: no burn rows is "none", the plain message', (a['detailKey'], a['detailParams']['burn'], 'could not be read' in a['detail']),
           ('app.observability.slo-line.30d', 'none', False))
    # The range: the window's burn, and the widget fetches of the UI class only.
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, burn=down))
    a = av(out)
    expect(p, 'range, burn read failed: both classes say so', [(a[k]['detailKey'], a[k]['detailParams']['burn']) for k in ('snowplow', 'krateo-frontend')],
           [('app.observability.slo-line.range-unread', 'unread')] * 2)
    expect(p, 'range, burn read failed: the English line names the window', 'the 7-day burn rate could not be read' in a['snowplow']['detail'], True)
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, burn=ch([])))
    a = av(out)
    expect(p, 'range, control: no burn rows is "none"', [(a[k]['detailKey'], a[k]['detailParams']['burn']) for k in ('snowplow', 'krateo-frontend')],
           [('app.observability.slo-line.range', 'none')] * 2)
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, fetch=down))
    a = av(out)
    expect(p, 'range, fetch read failed: only the UI class says so', [(a[k]['detailKey'], a[k]['detailParams']['fetch']) for k in ('snowplow', 'krateo-frontend')],
           [('app.observability.slo-line.range', 'none'), ('app.observability.slo-line.range-unread', 'unread')])
    expect(p, 'range, fetch read failed: the English line says so', 'widget fetches could not be read' in a['krateo-frontend']['detail'], True)
    _, out = resolve(c, {'range': '7d'}, dict(WEEK, fetch=ch([])))
    a = av(out)
    expect(p, 'range, control: no fetch rows is "none", the plain message', [(a[k]['detailKey'], a[k]['detailParams']['fetch']) for k in ('snowplow', 'krateo-frontend')],
           [('app.observability.slo-line.range', 'none')] * 2)
    return p


def check_health_tile(c):
    """The page's health strip reads this RESTAction's `health`: the API availability against its target, opening the SLOs tab;
    a failed read is an orange "could not be read", never a figure."""
    p = []
    _, out = resolve(c, {'range': '7d'})
    h = out['health']
    # The strip's tile is narrow: two decimals, ROUNDED DOWN (never up over the target); the SLOs tab keeps its four.
    expect(p, 'week: the figure, two decimals, meeting the target, plain', (h['value'], h['color'], h['highlight']), ('99.98 %', '', False))
    expect(p, 'week: the SLOs tab keeps four decimals', next(a['value'] for a in out['availability'] if a['key'] == 'snowplow'), '99.9845 %')
    for label, got, want in (('0.99999', 0.99999, '99.99 %'), ('0.998999', 0.998999, '99.89 %'), ('1', 1, '100 %')):
        edge = copy.deepcopy(WEEK)
        for r in edge['avail']['data']:
            if r.get('sli_service') == 'snowplow':
                r['availability'] = got
        _, o = resolve(c, {'range': '7d'}, edge)
        expect(p, f'availability {label}: the tile rounds down, never up', o['health']['value'], want)
    expect(p, 'week: the title, detail and route', (h['titleKey'], h['detailKey'], h['route']),
           ('app.observability.health.availability-title', 'app.observability.health.availability-detail', '/observability?tab=SLOs'))
    down = copy.deepcopy(WEEK)
    for k in ('avail', 'avail30'):
        down[k] = UNKNOWN_TABLE
    _, bad = resolve(c, {'range': '7d'}, down)
    h = bad['health']
    expect(p, 'unreadable: not a figure, orange and highlighted', (h['value'], h['color'], h['highlight'], h['detailKey']),
           ('—', 'orange', True, 'app.observability.health.unread'))
    return p


def check_console_link_or_the_line_that_says_why(c):
    """With observabilityConsoleUrl the tab links the console; without it, one line says why there is none (never a silently missing button)."""
    problems = []
    ids = lambda chart: [i['resourceRefId'] for i in chart.get('Col', 'obs-tab-slos')['spec']['widgetData']['items']]
    refs = lambda chart: [r['id'] for r in chart.get('Col', 'obs-tab-slos')['spec']['resourcesRefs']['items']]
    linked = traces.render(console='https://logs.example.org')
    expect(problems, 'a console is set: the link, not the line', ('obs-slo-hyperdx-link' in ids(linked), 'obs-slo-no-console' in ids(linked)), (True, False))
    expect(problems, 'no console: the line, not the link, and the ref is declared', ('obs-slo-hyperdx-link' in ids(c), 'obs-slo-no-console' in ids(c), 'obs-slo-no-console' in refs(c)), (False, True, True))
    wd = c.get('Paragraph', 'obs-slo-no-console')['spec']['widgetData']
    expect(problems, 'it is said by the released key', wd['textKey'], 'app.observability.slo.no-console')
    expect(problems, 'its sentence names no chart value', 'observabilityConsoleUrl' in wd['text'], False)
    expect(problems, 'its sentence is the one of the alert page', wd['text'], 'No HyperDX console address is set for this portal, so there are no console links.')
    return problems


def main():
    args = sys.argv[1:]
    crds_dir, source = None, ''
    if '--crds' in args:
        crds_dir = source = args[args.index('--crds') + 1]
    elif '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('observability-page')
        source = f'frontend-crds {version} (the floor observability-page declares)'
    c = traces.render(values={})
    checks = [
        ('every stage sends its statement verbatim, with the range as its parameters', lambda: check_requests(c)),
        ('the real 7-day responses from the demo cluster give the mockup\'s figures', lambda: check_week(c)),
        ('the health strip tile: the availability, or an unreadable one', lambda: check_health_tile(c)),
        ('a burn or fetch read that failed says so, and a read with no rows does not', lambda: check_failed_reads_say_so(c)),
        ('a one-layout window gives a percentile', lambda: check_one_layout(c)),
        ('the SQL file\'s rules: overflow, straddle, le, no samples, unreadable', lambda: check_rules(c)),
        ('board 3: 30 days and the error budget, or the range while the rollup table is missing', lambda: check_30d(c)),
        ('maintenance-aware statements: whole minutes rounded up, one note per window, nothing without it', lambda: check_maintenance(c)),
        ('not read (no key) is not "no samples" (an empty list)', lambda: check_not_read_vs_empty(c)),
        ('the widgets: explanation or table, exception-only colour, the tab', lambda: check_widgets(c)),
        ('the console link, or the line that says why there is none', lambda: check_console_link_or_the_line_that_says_why(c)),
    ]
    if crds_dir:
        checks.append(('(authored widgets queued for validation)', lambda: check_authored(c)))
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
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} widgets (authored and resolved) validate against {source}')
        for prob in dict.fromkeys(problems):
            print(f'        {prob}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}; paths rendered by snowplow {gates.spath.renderer().source}'
          f'{"" if crds_dir else "; widgets NOT validated (no --crds / --floor)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
