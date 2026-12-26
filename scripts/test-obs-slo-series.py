#!/usr/bin/env python3
"""The observability page's SLOs tab, TREND CHARTS (X5: the CMP performance SLOs in the portal, not only in
HyperDX; the approved mockup is the issue's artifact): the five charts under the tab's figures and the folded
Diagnostics group, over the chart as rendered and snowplow's own path renderer.

  - every stage sends its statement from files/slo/series/ VERBATIM (the 12 tiles of the HyperDX dashboard),
    with default_format=JSON, output_format_json_quote_denormals=1 and the range's window and step as the
    statement's own parameters: 1 h every 2 min (30 points), 6 h 10 min (36), 24 h 30 min (48), 7 d 4 h (42),
    from the first slot to the one that holds now, the window ending one step after it;
  - the filter, over the answers of a REAL ClickHouse 26.10 (scripts/fixtures/obs-slo-series, cut by
    scripts/gen-obs-slo-series-fixtures.py from the vendored statements over a day of span metrics, counters
    and traces), draws every slot: a slot with no row is {v: null, slot: "missing"} (the chart's "No data"),
    never a zero; the slot that holds now is "partial"; two rows for one slot (two histogram layouts) and a
    NULL p95 (the overflow bucket) are no value; a p95 is the statement's upper edge; a share is in percent;
  - a chart with no rows says "noSamples", a chart whose statement failed says "error", and neither draws a
    line; one chart failing leaves the others alone;
  - the widgets: the Card shows the chart or its Alert, the chart carries its target as a lineY annotation in
    the OBJECT form (a bare number under xTimeUnit is turned into a Date by the widget), its y axis ends where
    the data and the target do, and every Diagnostics figure is exception-only: "All quiet", or a warning when
    spans were dropped for their name;
  - nothing here reads krateo_slo_daily: the trends never depend on the daily rollup.
That the vendored statements equal the pinned source is scripts/vendor-sli-sql.py --check.

Usage: test-obs-slo-series.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import calendar
import copy
import importlib.util
import json
import os
import sys
import time
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, 'fixtures', 'obs-slo-series')
SQL = os.path.join(os.path.dirname(HERE), 'helm', 'observability-page', 'files', 'slo', 'series')


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


traces = _load('traces', 'test-observability-traces.py')   # render() of observability-page
gates = traces.gates
tbi = traces.tbi
tbi.one_clock('OBS_SLO_SERIES_NOW')
traces.gates.tbi.CLOCK = tbi.CLOCK      # the resolver model loads its own copy of the helper: one clock for it too

SERIES, DIAG = 'obs-slo-series', 'obs-slo-diagnostics'
STAGES = {SERIES: {'uiLoad': 'page-load-p95', 'uiOpen': 'composition-open-p95', 'uiSubmit': 'form-submit-p95', 'uiPublish': 'page-publish-p95',
                   'api': 'api-p95', 'apiFail': 'api-failure-share', 'wfFail': 'widget-fetch-failure-share', 'wf4xx': 'widget-fetch-4xx'},
          DIAG: {'spans': 'sli-spans-by-name', 'attrs': 'rum-attributes-dropped', 'names': 'rum-spans-dropped-name', 'abandoned': 'abandoned-share'}}
# range -> (step seconds, points)
WINDOWS = {'1h': (120, 30), '6h': (600, 36), '24h': (1800, 48), '7d': (14400, 42)}
FIXED_CUR = calendar.timegm((2026, 12, 2, 12, 0, 0))      # the slot that holds "now" in the fixtures (24 h, 30 min)
GAP = (calendar.timegm((2026, 12, 2, 3, 0, 0)), calendar.timegm((2026, 12, 2, 5, 0, 0)))   # no row, any series
UI = ['Page load', 'Open a composition', 'Submit a form', 'Publish a page']


def label(ms):
    """durationLabel, the portal's one wording of a duration (_duration.tpl): "830 ms", "1.5 s"."""
    ms = round(ms)
    return f'{ms} ms' if ms < 1000 else f'{int(ms / 100 + 0.5) / 10:.1f} s'


def fx(name):
    return json.load(open(os.path.join(FIX, name + '.json'), encoding='utf-8'))


def iso(t):
    return time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime(t))


def epoch(s):
    return calendar.timegm(time.strptime(s, '%Y-%m-%d %H:%M:%S'))


def ch(rows):
    return {'meta': [], 'data': rows, 'rows': len(rows)}


def shifted(name, delta):
    """A fixture's rows moved by `delta` seconds (a multiple of every step: the fixture's slot is on a 4 h boundary)."""
    out = fx(name)
    out['data'] = [dict(r, ts=iso(epoch(r['ts']) + delta)) for r in out['data']]
    return out


def day(ra, delta, **override):
    """The 24 h answers of the real ClickHouse, moved to the slot that holds now; `override` swaps a stage's answer."""
    r = {stage: shifted(tile, delta) for stage, tile in STAGES[ra].items()}
    r.update(override)
    return r


def now_slot(rng):
    step = WINDOWS[rng][0]
    return (int(tbi.one_clock('OBS_SLO_SERIES_NOW').timestamp()) // step) * step


def resolve(c, ra, rng, make):
    """(requests, output) with the answers `make(cur, step)` builds for the slot that holds now. The window is read from
    the clock twice (the path, then the filter): a read that falls across a slot boundary is repeated."""
    step = WINDOWS[rng or '24h'][0]
    for _ in range(5):
        cur = now_slot(rng or '24h')
        extras = {} if rng is None else {'range': rng}
        reqs, _, out = gates.resolve(c.get('RESTAction', ra), extras, copy.deepcopy(make(cur, step)))
        if out['window']['current'] == cur and now_slot(rng or '24h') == cur:
            return reqs, out
    raise RuntimeError('the clock crossed a slot boundary five times in a row')


def one(c, ra, rng, responses_for_24h=None, **override):
    """The real day, for the 24 h range (moved to now); `override` replaces stage answers."""
    return resolve(c, ra, rng, lambda cur, step: day(ra, cur - FIXED_CUR, **override))[1]


def expect(problems, label, got, want):
    if got != want:
        problems.append(f'{label}: got {got!r}, want {want!r}')


def slots_of(out):
    w = out['window']
    return list(range(w['from'], w['current'] + 1, w['step']))


def check_requests(c):
    p = []
    for ra in (SERIES, DIAG):
        for rng in ('1h', '6h', '24h', '7d', None):
            reqs, out = resolve(c, ra, rng, lambda cur, step: {})
            expect(p, f'{ra} {rng}: one request per tile', [r[0] for r in reqs], list(STAGES[ra]))
            step, n = WINDOWS[rng or '24h']
            for name, path, _ in reqs:
                q = parse_qs(urlsplit(path).query, keep_blank_values=True)
                stmt = open(os.path.join(SQL, STAGES[ra][name] + '.sql'), encoding='utf-8').read()
                expect(p, f'{ra} {rng} {name}: the statement, verbatim', q.get('query'), [stmt])
                expect(p, f'{ra} {rng} {name}: settings', (q.get('default_format'), q.get('output_format_json_quote_denormals')), (['JSON'], ['1']))
                expect(p, f'{ra} {rng} {name}: nothing else on the request', sorted(q),
                       ['default_format', 'output_format_json_quote_denormals', 'param_end', 'param_start', 'param_step', 'query'])
                expect(p, f'{ra} {rng} {name}: the step', q.get('param_step'), [str(step)])
                start, end = epoch(q['param_start'][0]), epoch(q['param_end'][0])
                expect(p, f'{ra} {rng} {name}: whole slots, [first, one step past the slot that holds now)', (start % step, end % step, end - start), (0, 0, n * step))
            w = out['window']
            expect(p, f'{ra} {rng}: the slots the chart walks', (len(slots_of(out)), w['step'], w['current'] - w['from']), (n, step, (n - 1) * step))
    expect(p, 'no stage reads the daily rollup', any('krateo_slo_daily' in open(os.path.join(SQL, f), encoding='utf-8').read() for f in os.listdir(SQL)), False)
    return p


def series_of(out, chart, name):
    return [r for r in out['charts'][chart]['data'] if r['series'] == name]


def check_day(c):
    """The 24 h answers of a real ClickHouse: the day the fixture generator describes."""
    p = []
    out = one(c, SERIES, '24h')
    cur = out['window']['current']
    slots = slots_of(out)
    shift = cur - FIXED_CUR
    gap = {t for t in slots if GAP[0] + shift <= t < GAP[1] + shift}
    expect(p, 'the gap is 4 slots', len(gap), 4)
    expect(p, 'the label names the window and the step', out['window']['label'], 'TRENDS · last 24 hours · one point per 30 minutes')
    expect(p, 'and says it by its key, with the range', (out['window']['labelKey'], out['window']['labelParams']), ('app.observability.slo-trend.window', {'range': '24h'}))
    for chart in ('uiP95', 'apiP95', 'apiFail', 'wfFail', 'wf4xx'):
        d = out['charts'][chart]
        expect(p, f'{chart}: ok', d['state'], 'ok')
        for name in {r['series'] for r in d['data']}:
            rows = series_of(out, chart, name)
            expect(p, f'{chart}/{name}: every slot of the window, once, in order', [r['t'] for r in rows], slots)
            expect(p, f'{chart}/{name}: the collector gap reads "No data" (no value, never a zero)',
                   {r['t'] for r in rows if r.get('slot') == 'missing'} >= gap, True)
            expect(p, f'{chart}/{name}: a missing slot has no value', all(r['v'] is None for r in rows if r.get('slot') == 'missing'), True)
            expect(p, f'{chart}/{name}: the slot that holds now is "so far" or has no data', rows[-1].get('slot') in ('partial', 'missing'), True)
            expect(p, f'{chart}/{name}: no other slot is marked "partial"', [r['t'] for r in rows if r.get('slot') == 'partial' and r['t'] != cur], [])
    ui = out['charts']['uiP95']['data']
    expect(p, 'UI p95: the four interactions', sorted({r['series'] for r in ui}), sorted(UI))
    load = {r['t']: r['v'] for r in series_of(out, 'uiP95', 'Page load') if r['v'] is not None}
    want = {epoch(r['ts']) + shift: r['p95_ms'] for r in fx('page-load-p95')['data']}
    expect(p, 'a p95 is the statement\'s upper edge, as it answered', load, want)
    # the tooltip's sentence, over the real answers: the interval and the calls, as the statement gave them
    tips = {r['t']: (r['interval'], r['calls'], r.get('note')) for r in series_of(out, 'uiP95', 'Page load') if r['v'] is not None}
    row = {epoch(r['ts']) + shift: r for r in fx('page-load-p95')['data']}
    expect(p, 'a page load\'s tooltip rows: between its two edges, how many calls, and no note', {t: tips[t] for t in sorted(tips)[:2]},
           {t: (f'between {label(row[t]["p95_lower_ms"])} and {label(row[t]["p95_ms"])}', f'{row[t]["samples"]:,} calls', None) for t in sorted(tips)[:2]})
    pub = {r['t'] for r in series_of(out, 'uiP95', 'Publish a page') if r['v'] is not None}
    expect(p, 'a slot where an interaction had no row has no value for it (publish: afternoons only)', 0 < len(pub) < len(load), True)
    expect(p, 'the y axis reaches the largest point (the overflow slot, drawn at 10 s) 15 % over, on a round number', out['charts']['uiP95']['max'], 15000)
    api = {r['v'] for r in out['charts']['apiP95']['data'] if r['v'] is not None}
    expect(p, 'snowplow p95: (100, 250] with a spike into (250, 500]; the axis 15 % above the larger of the data and the 500 ms target, on a round number',
           (sorted(api), out['charts']['apiP95']['max']), ([100, 250, 500], 600))
    # a share is in percent (to four decimals), and its tooltip says how many of how many
    share = {r['t']: r['v'] for r in out['charts']['apiFail']['data'] if r['v'] is not None}
    want = {epoch(r['ts']) + shift: round(r['failure_share'] * 100, 4) for r in fx('api-failure-share')['data']}
    expect(p, 'a failure share is drawn in percent', share, want)
    tips = {r['t']: r['failed'] for r in out['charts']['apiFail']['data'] if r['v'] is not None}
    want = {epoch(r['ts']) + shift: f'{round(r["failed"]):,} of {round(r["total"]):,} calls' for r in fx('api-failure-share')['data']}
    expect(p, 'a failure share\'s tooltip: the failures of the calls', tips, want)
    wfs = {r['t']: r['failed'] for r in out['charts']['wfFail']['data'] if r['v'] is not None}
    expect(p, 'widget fetch: the same, from its own statement', wfs == {epoch(r['ts']) + shift: f'{round(r["failed"]):,} of {round(r["total"]):,} calls' for r in fx('widget-fetch-failure-share')['data']}, True)
    # the two special slots of the latency fixtures: two bucket layouts, and the overflow bucket
    slot_layouts = epoch('2026-12-01 20:00:00') + shift
    rows_there = [r for r in fx('composition-open-p95')['data'] if epoch(r['ts']) + shift == slot_layouts]
    expect(p, 'the fixture has two rows (two bucket layouts) in the 20:00 slot, with different samples', (len(rows_there), len({r['samples'] for r in rows_there})), (2, 2))
    big = max(rows_there, key=lambda r: r['samples'])
    mine = [r for r in series_of(out, 'uiP95', 'Open a composition') if r['t'] == slot_layouts][0]
    expect(p, 'two layouts: the one with more samples is drawn', mine['v'], big['p95_ms'])
    expect(p, 'two layouts: the note says so, with both sample counts, and the calls are the drawn layout\'s',
           (mine['note'], mine['calls']), (f'larger of 2 layouts ({big["samples"]:,}/{sum(r["samples"] for r in rows_there):,})', f'{big["samples"]:,} calls'))
    over = epoch('2026-12-01 13:00:00') + shift
    orow = [r for r in fx('page-publish-p95')['data'] if epoch(r['ts']) + shift == over]
    expect(p, 'the fixture has an overflow slot (p95_ms NULL, the lower edge the last bound)', [(r['p95_ms'], r['p95_lower_ms']) for r in orow], [(None, 10000)])
    mine = [r for r in series_of(out, 'uiP95', 'Publish a page') if r['t'] == over][0]
    expect(p, 'overflow: drawn at the last bound, never dropped, and the tooltip says it is drawn there',
           (mine['v'], mine['interval'], mine['note']), (10000, 'at or above 10.0 s', 'drawn at 10.0 s'))
    codes = sorted({r['series'] for r in out['charts']['wf4xx']['data']})
    expect(p, 'one line per 4xx status code', codes, ['401', '404'])
    counts = {(r['series'], r['t']): r['v'] for r in out['charts']['wf4xx']['data'] if r['v'] is not None}
    want = {(r['status_code'], epoch(r['ts']) + shift): r['widget_fetch_4xx'] for r in fx('widget-fetch-4xx')['data']}
    expect(p, 'the 4xx counts, as answered', counts, want)
    return p


def check_rules(c):
    p = []
    ok = lambda out, chart, name: {r['t']: r for r in series_of(out, chart, name)}

    def with_rows(stage, rows, rng='24h', **more):
        step = WINDOWS[rng][0]

        def make(cur, _):
            r = day(SERIES, 0) if False else {s: ch([]) for s in STAGES[SERIES]}
            r[stage] = ch([dict(x, ts=iso(cur + x.pop('at') * step)) for x in copy.deepcopy(rows)])
            r.update(more)
            return r
        return resolve(c, SERIES, rng, make)[1]

    # the overflow bucket: p95_ms NULL, the lower edge the last bound: drawn at that bound, not dropped, not 0
    out = with_rows('api', [{'at': 0, 'p95_ms': 500, 'p95_lower_ms': 250, 'samples': 40}, {'at': -1, 'p95_ms': None, 'p95_lower_ms': 10000, 'samples': 3},
                            {'at': -2, 'p95_ms': 750, 'p95_lower_ms': 500, 'samples': 1}])
    rows = ok(out, 'apiP95', 'snowplow, every route')
    cur = out['window']['current']; step = out['window']['step']
    expect(p, 'a NULL p95 is drawn at the last bound, with its words', [rows[cur - step][k] for k in ('v', 'interval', 'note', 'calls')] + [rows[cur - step].get('slot')],
           [10000, 'at or above 10.0 s', 'drawn at 10.0 s', '3 calls', None])
    expect(p, 'the slot that holds now is "so far", with its interval and calls', [rows[cur][k] for k in ('v', 'slot', 'interval', 'calls')], [500, 'partial', 'between 250 ms and 500 ms', '40 calls'])
    expect(p, 'a slot with one call says "1 call"', rows[cur - 2 * step]['calls'], '1 call')
    expect(p, 'every slot with no row is "No data"', {r['slot'] for t, r in rows.items() if r['v'] is None}, {'missing'})
    expect(p, 'the axis ends past the data and the overflow point', out['charts']['apiP95']['max'], 15000)
    # two rows for one slot = two histogram layouts (2026-11-11): the one with more samples is drawn, and the tooltip says so
    out = with_rows('api', [{'at': 0, 'p95_ms': 500, 'p95_lower_ms': 250, 'samples': 10}, {'at': 0, 'p95_ms': 250, 'p95_lower_ms': 100, 'samples': 30},
                            {'at': -1, 'p95_ms': 250, 'p95_lower_ms': 100, 'samples': 7}, {'at': -1, 'p95_ms': 500, 'p95_lower_ms': 250, 'samples': 7},
                            {'at': -2, 'p95_ms': 250, 'p95_lower_ms': 100, 'samples': 5}])
    rows = ok(out, 'apiP95', 'snowplow, every route')
    expect(p, 'two layouts in one slot: the larger, and the words', (rows[cur]['v'], rows[cur]['interval'], rows[cur]['calls'], rows[cur]['note']),
           (250, 'between 100 ms and 250 ms', '30 calls', 'larger of 2 layouts (30/40)'))
    expect(p, 'a tie takes the first row, and says so too', (rows[cur - step]['v'], rows[cur - step]['note']), (250, 'larger of 2 layouts (7/14)'))
    expect(p, 'one layout: no note', 'note' in rows[cur - 2 * step], False)
    # one chart with no row at all
    out = with_rows('api', [])
    expect(p, 'no rows: noSamples, nothing drawn', (out['charts']['apiP95']['state'], out['charts']['apiP95']['data']), ('noSamples', []))
    expect(p, 'the other charts say the same of themselves', {k: v['state'] for k, v in out['charts'].items()}, {k: 'noSamples' for k in out['charts']})
    # a failed statement is not "no samples", and spares the others
    out = resolve(c, SERIES, '24h', lambda cur, step: dict(day(SERIES, cur - FIXED_CUR), api={'__status__': {'kind': 'Status', 'status': 'Failure', 'code': 500, 'message': 'Code: 241. Memory limit exceeded'}}))[1]
    expect(p, 'a failed statement: error, no line', (out['charts']['apiP95']['state'], out['charts']['apiP95']['data']), ('error', []))
    expect(p, 'the others still draw', {k: v['state'] for k, v in out['charts'].items() if k != 'apiP95'}, {k: 'ok' for k in out['charts'] if k != 'apiP95'})
    out = resolve(c, SERIES, '24h', lambda cur, step: {k: v for k, v in day(SERIES, cur - FIXED_CUR).items() if k != 'uiOpen'})[1]
    expect(p, 'one of the four UI statements failing fails the UI chart (a missing line would read as quiet)', out['charts']['uiP95']['state'], 'error')
    # a series with no row at all is left out, not drawn as a line of "No data"
    out = resolve(c, SERIES, '24h', lambda cur, step: dict(day(SERIES, cur - FIXED_CUR), uiPublish=ch([])))[1]
    expect(p, 'an interaction that has no row at all has no line', sorted({r['series'] for r in out['charts']['uiP95']['data']}), sorted(UI[:3]))
    # every range chip draws its own number of slots, from the same kind of answer
    for rng, (step, n) in WINDOWS.items():
        out = with_rows('api', [{'at': 0, 'p95_ms': 250, 'p95_lower_ms': 100, 'samples': 5}, {'at': -(n - 1), 'p95_ms': 250, 'p95_lower_ms': 100, 'samples': 5}], rng=rng)
        rows = series_of(out, 'apiP95', 'snowplow, every route')
        expect(p, f'{rng}: {n} slots', (len(rows), rows[0]['v'], rows[-1]['slot']), (n, 250, 'partial'))
    # abandon/zero: a real zero (a counter that did not move) is a value
    out = resolve(c, DIAG, '24h', lambda cur, step: day(DIAG, cur - FIXED_CUR))[1]
    names = {r['t']: r for r in out['charts']['names']['data']}
    expect(p, 'a counter that did not move is a measured zero, a slot with no row is not', sorted({r['v'] for r in names.values() if r.get('slot') != 'missing'}), [0])
    return p


def check_diagnostics(c):
    p = []
    out = one(c, DIAG, '24h')
    expect(p, 'diagnostics: the four tiles', sorted(out['charts']), ['abandoned', 'attrs', 'names', 'spans'])
    expect(p, 'quiet: all quiet, with its figures', (out['summary']['attention'], out['summary']['text'].split(' · ')[0:3]),
           (False, ['All quiet', '0 spans dropped for their name', out['summary']['text'].split(' · ')[2]]))
    expect(p, 'quiet: the attributes dropped are counted', ' attributes dropped' in out['summary']['text'] or ' attribute dropped' in out['summary']['text'], True)
    expect(p, 'quiet: the abandoned share is a range in percent', ' abandoned share 5–5 %' in (' ' + out['summary']['text']), True)
    expect(p, 'quiet: the traffic', out['summary']['text'].endswith(' SLI spans'), True)
    sp = out['summary']['textParams']
    expect(p, 'quiet: the summary by its key, each part a word for its state and the figures as numbers', (out['summary']['textKey'], sp['attention'], sp['names'], sp['dropped'], sp['attrs'], sp['abandoned'], sp['spans']),
           ('app.observability.slo-diag.summary', 'no', 'some', 0, 'some', 'range', 'some'))
    expect(p, 'quiet: the figures are numbers, not text', all(isinstance(sp[k], (int, float)) and not isinstance(sp[k], bool) for k in ('dropped', 'attrCount', 'low', 'high', 'spanCount')), True)
    codes = sorted({r['series'] for r in out['charts']['spans']['data']})
    expect(p, 'spans: one line per span name', codes, ['GET /call', 'krateo.composition.open', 'krateo.form.submit', 'krateo.page.load', 'krateo.widget.fetch'])
    expect(p, 'abandoned: per action, in percent', sorted({r['series'] for r in out['charts']['abandoned']['data']}), ['krateo.composition.open', 'krateo.form.submit'])
    hot = resolve(c, DIAG, '24h', lambda cur, step: {k: (shifted('rum-spans-dropped-name.dropped', cur - FIXED_CUR) if k == 'names' else v) for k, v in day(DIAG, cur - FIXED_CUR).items()})[1]
    expect(p, 'spans dropped for their name: attention, and the words the tile uses', (hot['summary']['attention'], hot['summary']['text'].split(' · ')[0],
           ' dropped for their name, a naming mistake' in hot['summary']['text']), (True, 'Needs a look', True))
    bad = resolve(c, DIAG, '24h', lambda cur, step: dict(day(DIAG, cur - FIXED_CUR), names={'__status__': {'kind': 'Status', 'status': 'Failure', 'code': 500, 'message': 'x'}}))[1]
    expect(p, 'an unreadable counter is attention, never zero', (bad['summary']['attention'], 'couldn’t read this' in bad['summary']['text'], bad['charts']['names']['state']),
           (True, True, 'error'))
    # THE ABANDONED-SHARE COLLAPSE (the tile's own warning: a sudden fall with steady traffic = the flag broke)
    def collapse(share_late=None, share_early=None, calls_late=None):
        """The day, with the abandoned share (and the calls) of the last third of the window changed."""
        def make(cur, step):
            frm = cur - 47 * step
            split = frm + ((cur - frm) * 2 // 3 // step) * step
            r = day(DIAG, cur - FIXED_CUR)
            for row in r['abandoned']['data']:
                late = epoch(row['ts']) >= split
                if late and share_late is not None:
                    row['abandoned'] = share_late
                if not late and share_early is not None:
                    row['abandoned'] = share_early
            for row in r['spans']['data']:
                if epoch(row['ts']) >= split and calls_late is not None and row['span_name'].startswith('krateo.'):
                    row['calls'] = row['calls'] * calls_late
            return r
        return resolve(c, DIAG, '24h', make)[1]
    broke = collapse(share_late=0.0)
    expect(p, 'the share fell to 0 and the calls held: attention, naming both actions and the figures',
           (broke['summary']['attention'], [x['action'] for x in broke['summary']['collapsed']], broke['summary']['text'].split(' · ')[0],
            'abandoned share fell on krateo.composition.open (5 % to 0 %), krateo.form.submit (5 % to 0 %) while its calls held, the flag may have broken' in broke['summary']['text']),
           (True, ['krateo.composition.open', 'krateo.form.submit'], 'Needs a look', True))
    expect(p, 'a fall of the calls with it is a quiet period, not a broken flag: not flagged', collapse(share_late=0.0, calls_late=0.2)['summary']['collapsed'], [])
    expect(p, 'a share that was under 1 % before has nothing to fall from: not flagged', collapse(share_early=0.005, share_late=0.0)['summary']['collapsed'], [])
    expect(p, 'a share that fell by less than half is not flagged', collapse(share_late=0.03)['summary']['collapsed'], [])
    expect(p, 'a steady share: not flagged, and the line says its range', (collapse()['summary']['attention'], ' abandoned share 5–5 %' in (' ' + collapse()['summary']['text'])), (False, True))
    nothing = resolve(c, DIAG, '24h', lambda cur, step: {s: ch([]) for s in STAGES[DIAG]})[1]
    expect(p, 'a failed counter says error by params, a dropped-span count is a number', ((bad['summary']['textParams']['names'], bad['summary']['textParams']['attention'])), ('error', 'yes'))
    expect(p, 'dropped for their name: the count is a number', (hot['summary']['textParams']['names'], hot['summary']['textParams']['dropped'] > 0), ('some', True))
    expect(p, 'a collapsed share: the actions are listed with their figures, no English word between them', (broke['summary']['textParams']['abandoned'], broke['summary']['textParams']['actions']),
           ('collapsed', 'krateo.composition.open (5 % → 0 %), krateo.form.submit (5 % → 0 %)'))
    expect(p, 'nothing counted: said so, not "0"', (nothing['summary']['attention'], 'no SLI spans in this window' in nothing['summary']['text'],
           'no dropped-span counter in this window' in nothing['summary']['text']), (False, True, True))
    return p


def check_widgets(c):
    p = []
    day_series = one(c, SERIES, '24h')
    day_diag = one(c, DIAG, '24h')
    week = resolve(c, SERIES, '7d', lambda cur, step: {'api': ch([{'ts': iso(cur), 'p95_ms': 250, 'p95_lower_ms': 100, 'samples': 5}]), **{s: ch([]) for s in STAGES[SERIES] if s != 'api'}})[1]
    rw = lambda kind, name, out, label: tbi.resolved_widget(c, kind, name, out, {'range': 'x'}, label)['spec']['widgetData']
    # the Card: the chart when there is one, its Alert when there is nothing to draw
    empty = copy.deepcopy(day_series)
    empty['charts']['uiP95'].update(state='noSamples', data=[])
    failed = copy.deepcopy(day_series)
    failed['charts']['uiP95'].update(state='error', data=[])
    items = lambda out: [i['resourceRefId'] for i in rw('Card', 'obs-slo-ui-p95-card', out, 'card')['items']]
    expect(p, 'a chart with data: the chart', items(day_series), ['obs-slo-ui-p95'])
    expect(p, 'no samples: the Alert', items(empty), ['obs-slo-ui-p95-empty'])
    expect(p, 'a failed read: the Alert', items(failed), ['obs-slo-ui-p95-empty'])
    alert = lambda out: rw('Alert', 'obs-slo-ui-p95-empty', out, 'alert')
    a, f = alert(empty), alert(failed)
    expect(p, 'no samples says what to look at', (a['type'], a['title'], 'OTEL_COLLECTOR_URL' in a['description']), ('info', 'No samples in this window', True))
    expect(p, 'a failed read says so, for this chart only (the catalog message carries the sentence; the literal stays the fallback)',
           (f['type'], f.get('titleKey'), f.get('descriptionKey')),
           ('warning', 'app.observability.slo-trend.read-failed-title', 'app.observability.slo-trend.read-failed-text'))
    expect(p, 'no samples reads its own title key, and no description key', (a.get('titleKey'), a.get('descriptionKey') or ''), ('app.observability.slo-trend.no-samples-title', ''))
    # Every chart's Alert, in the states the service level can be in over the real answers of its RESTAction: measured (the Card draws the
    # chart, the Alert is not shown), no data in the window, and not readable. The nine texts differ only in the chart they read, so each is
    # resolved over its own chart's state: a title and a description by catalog key, and the type that tells a failed read from a quiet one.
    charts = [('ui-p95', 'uiP95', day_series), ('api-p95', 'apiP95', day_series), ('api-fail', 'apiFail', day_series), ('wf-fail', 'wfFail', day_series),
              ('wf-4xx', 'wf4xx', day_series), ('spans', 'spans', day_diag), ('attrs', 'attrs', day_diag), ('names', 'names', day_diag), ('abandoned', 'abandoned', day_diag)]
    for name, key, base in charts:
        by_state = {}
        for state in ('ok', 'noSamples', 'error'):
            out = copy.deepcopy(base)
            out['charts'][key].update(state=state, **({} if state == 'ok' else {'data': []}))
            by_state[state] = out
        al = {s: rw('Alert', f'obs-slo-{name}-empty', o, f'{name} alert {s}') for s, o in by_state.items()}
        expect(p, f'{name}: no data in the window is information, titled by its catalog message, with no description message',
               (al['noSamples']['type'], al['noSamples'].get('titleKey'), al['noSamples'].get('descriptionKey') or '', bool(al['noSamples']['description'])),
               ('info', 'app.observability.slo-trend.no-samples-title', '', True))
        expect(p, f'{name}: a read that failed is a warning, titled and described by the catalog messages shared by every chart',
               (al['error']['type'], al['error'].get('titleKey'), al['error'].get('descriptionKey')),
               ('warning', 'app.observability.slo-trend.read-failed-title', 'app.observability.slo-trend.read-failed-text'))
        expect(p, f'{name}: a chart that was measured is not a failure (its Alert is not shown, and would not say one)',
               (al['ok']['type'], al['ok'].get('titleKey'), al['ok'].get('descriptionKey') or ''), ('info', 'app.observability.slo-trend.no-samples-title', ''))
        expect(p, f'{name}: the Alert reads its own chart, not another (one failed read leaves the others quiet)',
               [rw('Alert', f'obs-slo-{n}-empty', by_state['error'], f'{name} failed, {n} alert')['type'] for n, k, b in charts if b is base and k != key][:2], ['info', 'info'])
    # the chart: data, the target as a lineY in the object form, an axis that reaches both, days on a week
    for name, key, target, label in [('ui-p95', 'uiP95', 2000, 'target 2 s'), ('api-p95', 'apiP95', 500, 'target 500 ms'), ('api-fail', 'apiFail', 0.1, 'objective 0.1 %'), ('wf-fail', 'wfFail', 0.1, 'objective 0.1 %')]:
        wd = rw('LineChart', f'obs-slo-{name}', day_series, name)
        ann = (wd.get('annotations') or [{}])[0]
        expect(p, f'{name}: the target is a dashed lineY, as an object (a bare number is turned into a Date)',
               (ann.get('type'), ann.get('data'), ann.get('encode'), [l['text'] for l in ann.get('labels', [])]), ('lineY', [{'v': target}], {'y': 'v'}, [label]))
        expect(p, f'{name}: the data', wd['data'], day_series['charts'][key]['data'])
        expect(p, f'{name}: the axis reaches the data and the target', (wd['scale']['y']['domainMax'], wd['scale']['y']['domainMax'] >= target), (day_series['charts'][key]['max'], True))
        expect(p, f'{name}: the tooltip rows and the value format',
               (wd.get('valueFormat'), wd.get('tooltipFields')),
               (('{value} %' if name.endswith('-fail') else '{value} ms'),
                [{'field': 'failed', 'label': 'Failed', 'labelKey': 'app.observability.slo-trend.tip-failed'}] if name.endswith('-fail') else [{'field': 'interval', 'label': 'p95 in', 'labelKey': 'app.observability.slo-trend.tip-interval'}, {'field': 'calls', 'label': 'calls', 'labelKey': 'app.observability.slo-trend.tip-calls'}, {'field': 'note', 'label': 'note', 'labelKey': 'app.observability.slo-trend.tip-note'}]))
        expect(p, f'{name}: slots are drawn', (wd['xField'], wd['yField'], wd['slotField'], wd['colorField']), ('t', 'v', 'slot', 'series'))
    for name in ('wf-4xx',):
        wd = rw('LineChart', f'obs-slo-{name}', day_series, name)
        expect(p, f'{name}: no target (nothing to draw against)', 'annotations' in wd, False)
        expect(p, f'{name}: its tooltip', (wd.get('valueFormat'), [f['label'] for f in wd.get('tooltipFields', [])]), (None, []))
    titles = {n: rw('Card', f'obs-slo-{n}-card', day_series, n).get('title') for n in ('api-fail', 'wf-fail')}
    expect(p, 'both availability charts name the objective in the title',
           titles, {'api-fail': 'API · failure share · objective ≤ 0.1 %', 'wf-fail': 'UI · widget fetch failure share · objective ≤ 0.1 %'})
    expect(p, 'a week is drawn in days, a day in hours', (rw('LineChart', 'obs-slo-api-p95', week, 'week')['xTimeUnit'], rw('LineChart', 'obs-slo-api-p95', day_series, 'day')['xTimeUnit']), ('day', 'hour'))
    expect(p, 'the UI colours', rw('LineChart', 'obs-slo-ui-p95', day_series, 'ui')['colorMap'],
           {'Page load': 'cyan', 'Open a composition': 'magenta', 'Submit a form': 'violet', 'Publish a page': 'olive'})
    # every diagnostics widget resolves, and the Collapse header says the one line
    for name in ('spans', 'attrs', 'names', 'abandoned'):
        rw('Card', f'obs-slo-{name}-card', day_diag, name)
        rw('LineChart', f'obs-slo-{name}', day_diag, name)
        rw('Alert', f'obs-slo-{name}-empty', day_diag, name)
    col = rw('Collapse', 'obs-slo-diagnostics', day_diag, 'collapse')
    panel = col['items'][0]
    expect(p, 'diagnostics: folded, the header says all is quiet', (col['defaultActiveKey'], panel['label'], panel['extra'].split(' · ')[0], 'status' in panel, panel['resourceRefId']),
           ([], 'Diagnostics', 'All quiet', False, 'obs-slo-diag-body'))
    hot = copy.deepcopy(day_diag)
    hot['summary'] = {'attention': True, 'text': 'Needs a look · 3 spans dropped for their name, a naming mistake'}
    expect(p, 'diagnostics: a warning tint, and still folded', (rw('Collapse', 'obs-slo-diagnostics', hot, 'collapse hot')['items'][0].get('status'),
           rw('Collapse', 'obs-slo-diagnostics', hot, 'collapse hot')['defaultActiveKey']), ('warning', []))
    expect(p, 'the trend heading names the window', rw('Paragraph', 'obs-slo-trend-head', day_series, 'head')['text'], 'TRENDS · last 24 hours · one point per 30 minutes')
    for kind, name in [('Row', 'obs-slo-trend-cards'), ('Col', 'obs-slo-trends'), ('Paragraph', 'obs-slo-trend-none'), ('Row', 'obs-slo-diag-counters'), ('Row', 'obs-slo-diag-traffic'),
                       ('Col', 'obs-slo-diag-body')]:
        tbi.RESOLVED.append((f'authored {kind} {name}', c.get(kind, name)))
    # the tab, in order: the figures stay, the trends follow, Diagnostics last
    tab = [i['resourceRefId'] for i in c.get('Col', 'obs-tab-slos')['spec']['widgetData']['items']]
    expect(p, 'the SLOs tab', tab, ['obs-slos-state', 'obs-slo-desc', 'obs-slo-no-console', 'obs-slo-window', 'obs-slo-avail-card', 'obs-slo-latency-card', 'obs-slo-trend-head', 'obs-slo-trends', 'obs-slo-diagnostics'])
    return p


HDX = 'https://hdx.example.test'
HDX_TAIL = 'https://hdx.example.test/dashboards/list?tag=slo,cmp'


def check_hyperdx_link(c):
    """The SLOs tab links to the HyperDX dashboards list by tag, only when observabilityConsoleUrl is set."""
    p = []
    for console in (HDX, HDX + '/'):
        w = traces.render(console=console)
        tab = w.get('Col', 'obs-tab-slos')['spec']
        expect(p, f'{console!r}: the tab items, link right after the description', [i['resourceRefId'] for i in tab['widgetData']['items']][:3],
               ['obs-slos-state', 'obs-slo-desc', 'obs-slo-hyperdx-link'])
        expect(p, f'{console!r}: the ref', [r['id'] for r in tab['resourcesRefs']['items'] if r['name'] == 'obs-slo-hyperdx-link'], ['obs-slo-hyperdx-link'])
        expect(p, f'{console!r}: buttons are allowed in the tab', 'buttons' in tab['widgetData']['allowedResources'], True)
        btn = w.get('Button', 'obs-slo-hyperdx-link')['spec']['widgetData']
        nav = btn['actions']['navigate'][0]
        expect(p, f'{console!r}: the exact href', nav['path'], HDX_TAIL)
        expect(p, f'{console!r}: label, icon, click action', (btn['label'], btn['icon'], btn['clickActionId']), ('Open in HyperDX', 'fa-arrow-up-right-from-square', nav['id']))
    # nothing without a console: no Button, no item, no ref
    tab = c.get('Col', 'obs-tab-slos')['spec']
    try:
        c.get('Button', 'obs-slo-hyperdx-link')
        p.append('the Button renders with no observabilityConsoleUrl')
    except LookupError:
        pass
    expect(p, 'no console: no item', [i['resourceRefId'] for i in tab['widgetData']['items'] if 'hyperdx' in i['resourceRefId']], [])
    expect(p, 'no console: no ref', [r['name'] for r in tab['resourcesRefs']['items'] if 'hyperdx' in r['name']], [])
    return p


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
        ('every stage sends its statement verbatim, with the range\'s window and step as its parameters', lambda: check_requests(c)),
        ('a real ClickHouse day: every slot drawn, "No data" is no value, "so far" is the newest', lambda: check_day(c)),
        ('the rules: NULL, two layouts, no rows, a failed statement, every range', lambda: check_rules(c)),
        ('Diagnostics: all quiet, or a warning, never a zero for an unread counter', lambda: check_diagnostics(c)),
        ('the widgets: the chart or its Alert, the target as a lineY object, the folded group, the tab', lambda: check_widgets(c)),
        ('the SLOs tab links to HyperDX by tag, only when a console is configured', lambda: check_hyperdx_link(c)),
    ]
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
