#!/usr/bin/env python3
"""
test-observability-a4 — /observability laid out as the A4 dashboard, tab by tab, over the chart's own jq.

WHAT IT GUARDS.
THE PAGE: the header (no subtitle), the toolbar (the time range left, the search in a quarter right,
stacked when narrow), the tabs; krateo.io/filter-keys on the root, and every widget the root reaches
(every flag on) declaring exactly those keys (F6).
EACH LISTING TAB (Reconciliation, Telemetry, Components, Traces):
  - the figures: titles, values, captions and tones; the colour and the highlighted border are the
    data's (portal.tileDefs): a figure that counts something wrong wears the palette colour its
    cards give that state and is highlighted above 0 only, a 0 and every other figure neutral and
    plain; a failed read is "", "could not be read", orange and highlighted — never a 0;
  - the layout: figures, then the main row (list card 16 | charts 8, stacked when narrow); the list
    card's items (state chips, then the cards, ?view=table the full list, or the empty line) and its
    "Summary | Full list" chips (extraRefId); the side cards, a card with no data left out;
  - the search (?q=, case-insensitive, trimmed): the rows, the counts and the figures follow it;
    every route the tab builds carries it; nothing matching is said, "No <thing> matches "<q>"."
RECONCILIATION (obs-reconciliation): the state is compositions-list's railState; Needs attention is
NotReady, Degraded and Drift (compositionNeedsAttention), never Paused; with reconcile tracing, a composition is
dated from its reconcile spans (kind|ns|name, trace-only rows dropped) and Overdue when it has none
in the window or none for 5 min; unreadable or empty traces date nothing and flag nothing; the
full list's columns follow the data.
TELEMETRY (obs-error-log-digest, obs-log-stream, obs-resource-usage): the grouped errors as cards,
the stream as the full list, errors by service and the pods with the most memory beside them.
RESOURCE USAGE (charts mockup, CHART-4): CPU (cores) and Memory (GiB) are two charts in one card, one
series and one unit each; a bucket's total is the mean of the per-scrape totals, so a pod replaced
inside the bucket is counted once (obs-resource-usage-series EXECUTED in a sqlite stand-in against a
roll; main's query, run on the same rows, counts it twice); the window starts on a bucket boundary and
the bucket holding now is partial. AXES: every chart on the page names its unit on the y axis.
COMPONENTS (obs-components): Ready, Not ready, Scaled to zero; the runtime table and the declared
pins as the full list.
TRACES (obs-traces): spans, errors, services, users; the status chips in the list card.
STATE TILES: a figure that counts a state (Reconciliation Healthy, Needs attention, Pending, Overdue;
Components Ready, Not ready, Scaled to zero; Traces Errors) routes exactly as its state chip, every
other param kept; totals, metrics (every Telemetry figure) and failed reads route "" (plain tiles).

SLOs and the snowplow SLI tabs keep their own layout (charts and cards only): test-obs-slo.py.
TIME SLOTS (charts mockup, CHART-1): Reconcile throughput draws every 10-minute slot of the window,
from a slot boundary: a slot with no spans at all is no data (null, `missing`), 0 reconciles among
spans a measured zero, the slot holding now `partial`; a failed read draws nothing. Every SP chart
marks the bucket holding now `partial`, and only it. The buckets themselves are ClickHouse's.

THE FLOOR: --floor validates every widget (rendered and resolved, every flag on) against
frontend-crds AT the version observability-page declares in krateo.io/requires-frontend-crd, pulled
as lint-pinned-crds.py pulls it. That gate checks only undeclared fields, so an enum value an older
release refuses (the Telemetry and Traces figures' `rowVariant: statistic`, which frontend-crds
admits from 1.8.43) passed it at a floor of 1.8.35 that would not have admitted the chart.

Uses the `jq` binary; JQ=gojq runs the same checks on it.
Usage: test-observability-a4.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import importlib.util
import json
import os
import re
import sqlite3
import sys
import time
from urllib.parse import unquote

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


traces = _load('traces', 'test-observability-traces.py')
gates, tbi = traces.gates, traces.tbi
tbi.one_clock('OBSERVABILITY_A4_NOW')
gates.tbi.CLOCK = tbi.CLOCK       # the resolver model loads its own copy of the helper: one clock for it too

KX = ['projects', 'range', 'tab', 'serviceName', 'limit', 'traceService', 'traceUser', 'traceStatus', 'latencyBy',
      'status', 'componentStatus', 'q', 'view']
NOW_S = traces.NOW_S
SINCE_S = traces.SINCE_S


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def looks(out):
    """Each figure's computed colour and border (portal.tileDefs)."""
    return [(s['color'], s['highlight']) for s in out['stats']]


def wd(c, kind, name, out, extras=None, label=None):
    return tbi.resolved_widget(c, kind, name, out, extras or {}, label or f'{kind} {name}')['spec']['widgetData']


def items(c, kind, name, out, extras=None):
    return [i['resourceRefId'] for i in wd(c, kind, name, out, extras)['items']]


def static_actions(c, t):
    return [i['resourceRefId'] for i in c.get('Alert', f'obs-{t}-unavailable')['spec']['widgetData']['actions']]


def static_items(c, kind, name):
    return [i['resourceRefId'] for i in c.get(kind, name)['spec']['widgetData']['items']]


def ch(rows):
    return traces.ch(rows)


# ---------------------------------------------------------------------------------------------
# Fixtures: compositions in every state
# ---------------------------------------------------------------------------------------------

def cond(t, status, reason='', message=''):
    return {'type': t, 'status': status, 'reason': reason, 'message': message}


def comp(kind, ns, name, created, conds, wh=None):
    st = {'conditions': conds}
    if wh is not None:
        st['workloadHealthy'] = wh
    return {'apiVersion': 'composition.krateo.io/v0-3-0', 'kind': kind,
            'metadata': {'name': name, 'namespace': ns, 'creationTimestamp': created}, 'status': st}


READY = [cond('Ready', 'True', 'Available'), cond('Synced', 'True')]
CDS = {'items': [traces.cdef('fireworks', 'krateo-blueprints', 'composition.krateo.io/v0-3-0', 'fireworksapps', 'FireworksApp'),
                 traces.cdef('portal', 'krateo-system', 'composition.krateo.io/v1-8-106', 'portals', 'Portal')]}
FW = '/apis/composition.krateo.io/v0-3-0/fireworksapps'
PT = '/apis/composition.krateo.io/v1-8-106/portals'
LISTS = {
    FW: {'items': [
        comp('FireworksApp', 'team-a', 'ok-1', '2026-11-01T09:00:00Z', READY),
        comp('FireworksApp', 'team-a', 'broken', '2026-11-02T09:00:00Z',
             [cond('Ready', 'False', 'Unavailable', 'deployment orders-api has 0 of 2 ready'), cond('Synced', 'True')]),
        comp('FireworksApp', 'team-b', 'drifted', '2026-11-03T09:00:00Z', [cond('Ready', 'True', 'Available'),
                                                                            cond('Synced', 'False', 'ReconcileError', 'values rejected')]),
        comp('FireworksApp', 'team-b', 'creating', '2026-11-10T13:50:00Z', [cond('Ready', 'False', 'Creating')]),
        comp('FireworksApp', 'team-b', 'sick', '2026-11-04T09:00:00Z', READY, wh=False)]},
    PT: {'items': [comp('Portal', 'krateo-system', 'portal', '2026-08-25T10:00:00Z', READY)]},
}


def recon(kind, ns, name, last, p95=None, n=0):
    r = {'kind': kind, 'ns': ns, 'name': name, 'last': last, 'first': SINCE_S, 'now': NOW_S}
    if p95 is not None:
        r.update({'p95_ms': p95, 'n': n})
    return r


SPANS = [recon('Portal', 'krateo-system', 'portal', NOW_S - 70, 1189, 40),
         recon('FireworksApp', 'team-a', 'ok-1', NOW_S - 30, 830, 12),
         recon('FireworksApp', 'team-a', 'broken', NOW_S - 7200, 41234, 3),
         recon('FireworksApp', 'team-b', 'drifted', NOW_S - 20),
         recon('FireworksApp', 'team-b', 'sick', NOW_S - 40),
         recon('FireworksApp', 'team-z', 'deleted', NOW_S - 50)]          # no live composition


# The compositions are read twice (portal.compositionsRead): the list as the caller (crds, comps) and by name what only `get` reaches
# (sharedVersions: the group's discovery; sharedKinds: each served version's resources; sharedCompositions: each kind read by name). A quiet
# platform answers all of them, and the by-name read finds the same rows the list did. A step the fixture leaves unanswered is a failed
# read (resolve: "a request with no response fails"), and the page then says it could not read everything: a read that failed, not a quiet list.
GROUP = 'composition.krateo.io'
SHARED_VERSIONS = {'kind': 'APIGroup', 'name': GROUP,
                   'versions': [{'groupVersion': GROUP + '/v0-3-0', 'version': 'v0-3-0'}, {'groupVersion': GROUP + '/v1-8-106', 'version': 'v1-8-106'}]}
SHARED_KINDS = {'/apis/%s/v0-3-0' % GROUP: {'kind': 'APIResourceList', 'groupVersion': GROUP + '/v0-3-0', 'resources': [{'name': 'fireworksapps'}]},
                '/apis/%s/v1-8-106' % GROUP: {'kind': 'APIResourceList', 'groupVersion': GROUP + '/v1-8-106', 'resources': [{'name': 'portals'}]}}


def recon_out(c, extras=None, spans=SPANS, lists=None, ch_down=False, crds=CDS, shared=True, more=None):
    resp = dict({'crds': crds, 'comps': LISTS if lists is None else lists}, **(more or {}))
    if shared:
        resp.update({'sharedVersions': SHARED_VERSIONS, 'sharedKinds': SHARED_KINDS, 'sharedCompositions': resp['comps']})
        if isinstance(shared, dict):
            resp.update(shared)
    if not ch_down and spans is not None:
        resp['last'] = ch(spans)
    return gates.resolve(c.get('RESTAction', 'obs-reconciliation'), extras or {}, resp)


CARD_MAP = {'failed': 'red', 'degraded': 'orange', 'drift': 'orange', 'paused': 'gray',
            'unknown': 'gray', 'pending': 'blue', 'healthy': 'green'}


# ---------------------------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------------------------

def check_page(c, on):
    f = []
    expect(f, 'the page', static_items(c, 'Flex', 'page-observability'), ['observability-page-header', 'obs-toolbar', 'obs-active-search', 'obs-health-strip', 'obs-main'])
    bar = c.get('Row', 'obs-toolbar')['spec']['widgetData']
    expect(f, 'the toolbar: the range left, the search in a quarter, stacked when narrow',
           [(i['resourceRefId'], i['size'], i['xs'], i['lg']) for i in bar['items']],
           [('obs-range-group', 16, 24, 16), ('obs-search-wrap', 8, 24, 8)])
    expect(f, 'the search wrap holds the search', static_items(c, 'Flex', 'obs-search-wrap'), ['obs-search'])
    search = c.get('Input', 'obs-search')['spec']['widgetData']
    expect(f, 'the search writes ?q= on Enter', (search['queryParam'], search['allowClear'], search['size'], search['placeholder']),
           ('q', True, 'middle', 'Search this page · press Enter'))
    hdr = c.get('PageHeader', 'observability-page-header')['spec']['widgetData']
    expect(f, 'the header: no subtitle', 'subtitle' in hdr, False)
    tabs = [i['label'] for i in on.get('Tabs', 'obs-main')['spec']['widgetData']['items']]
    its = on.get('Tabs', 'obs-main')['spec']['widgetData']['items']
    expect(f, 'each tab has a stable `key`, its English label in lower case (a link with ?tab=Traces opens the same tab in every language)', [i.get('key') for i in its], [i['label'].lower() for i in its])
    expect(f, 'the keys are distinct', len({i.get('key') for i in its}), len(its))
    expect(f, 'the tabs', tabs, ['Reconciliation', 'Telemetry', 'Components', 'Traces', 'SLOs',
                                 'SP · Cache', 'SP · Invalidation', 'SP · Informers', 'SP · HTTP & logs'])
    # The range is the same Segmented /alerts, /incidents, /audit and /reviews draw, not a Listy of chips: it writes
    # only ?range= (so the search, the view, the state and the scope stay on the address), 24h is the default and
    # picking it removes the param, and it is keyed on every param the page's address holds.
    rng = c.get('Segmented', 'obs-range')['spec']
    expect(f, 'the range is a Segmented on ?range=', (rng['widgetData']['queryParam'], rng['widgetData']['defaultValue']), ('range', '24h'))
    expect(f, 'the range offers 1h, 6h, 24h, 7d', [o['value'] for o in rng['widgetData']['options']], ['1h', '6h', '24h', '7d'])
    expect(f, 'the range is disabled, with its reason, on Components alone: nothing there is read over a window',
           (rng['widgetData']['disabledOnTabs'], rng['widgetData']['disabledOnTabsReasonKey']), (['components'], 'app.observability.range.not-components'))
    expect(f, 'the range is keyed on the search, the view, the state and the scope',
           [k in rng['keyExtras'] for k in ('q', 'view', 'status', 'projects')], [True] * 4)
    return f


def check_filter_keys(c, on):
    f = []
    for chart in (c, on):
        root = chart.get('Flex', 'page-observability')
        expect(f, 'the root names the page params', root['metadata']['annotations'].get('krateo.io/filter-keys'), ','.join(KX))
        by = {d['metadata']['name']: d for d in chart.docs if d.get('apiVersion', '').startswith('widgets.')}
        seen, todo = set(), ['page-observability']
        while todo:
            n = todo.pop()
            if n in seen:
                continue
            if n not in by:
                f.append(f'{n} is referenced and does not render')
                continue
            seen.add(n)
            if by[n]['spec'].get('keyExtras') != KX:
                f.append(f'{by[n]["kind"]} {n}: keyExtras {by[n]["spec"].get("keyExtras")}')
            # a ref that is not a page widget is not followed: a RESTAction a button re-reads, the PATCH target a row action names (a sentinel), and the
            # scale form a row action opens in a modal (it receives only the extras the row passes, so it declares [name])
            todo += [r['name'] for r in (by[n]['spec'].get('resourcesRefs') or {}).get('items') or [] if r.get('resource') != 'restactions' and r.get('id') != 'scale-form' and r.get('apiVersion', '').startswith('widgets.')]
        if chart is on and len(seen) < 170:
            f.append(f'only {len(seen)} widgets reached with every flag on')
    # The failed state's way forward, one Flex per tab (the frontend does not send `tab` to a widget, so a widget cannot
    # choose by the open tab): Retry re-reads THIS tab's RESTAction; Components leaves out its own tab's link; a tab
    # that is merely empty has nothing to retry.
    ras = {'telemetry': 'obs-error-log-digest', 'reconciliation': 'obs-reconciliation', 'components': 'obs-components', 'traces': 'obs-traces'}
    for t, ra in ras.items():
        want = [f'obs-state-retry-{t}', 'obs-state-incidents'] + ([] if t == 'components' else ['obs-state-components']) + ['observability-ask-agentiko-secondary']
        # Retry, the pages that still work and Ask Agentiko (as the approved frame draws it: its outlined twin, because Retry is the one filled button of the row; the frontend locks it when Agentiko is off).
        expect(f, f'failed actions on {t}', static_actions(c, t), want)
        rb = c.get('Button', f'obs-state-retry-{t}')['spec']
        expect(f, f'retry on {t} re-reads {ra}', (rb['apiRef']['name'], rb['resourcesRefs']['items'][0]['name'], rb['resourcesRefs']['items'][0]['verb']), (ra, ra, 'GET'))
    expect(f, 'empty actions', static_items(c, 'Flex', 'obs-state-actions-empty'), ['obs-state-incidents', 'obs-state-components', 'observability-ask-agentiko'])
    # A search that matched nothing: the only way out is to clear it, on that tab (no Incidents, no Agentiko).
    for t, tab in (('components', 'Components'), ('reconciliation', 'Reconciliation'), ('telemetry', 'Telemetry'), ('traces', 'Traces')):
        expect(f, f'search-empty actions on {t}', static_items(c, 'Flex', f'obs-state-actions-search-{t}'), [f'obs-state-clear-search-{t}'])
        nb = c.get('Button', f'obs-state-clear-search-{t}')['spec']['widgetData']
        expect(f, f'clear the search on {t} stays on its tab', (nb['labelKey'], nb['actions']['navigate'][0]['path']), ('app.observability.state.clear-search', f'/observability?tab={tab}'))
    expect(f, 'empty actions on Components', static_items(c, 'Flex', 'obs-state-actions-empty-components'), ['obs-state-incidents', 'observability-ask-agentiko'])
    expect(f, 'no state widget reads `tab`', [d['metadata']['name'] for d in c.docs if d['metadata']['name'].startswith('obs-state-') and '.tab' in str(d['spec'])], [])
    return f


# ---------------------------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------------------------

def check_recon_figures(c, on):
    f = []
    _, _, out = recon_out(on)
    expect(f, 'the five figures, with tracing',
           [(s['title'], s['value'], s['caption'], s['tone']) for s in out['stats']],
           [('Compositions', '6', '2 kinds', 'total'), ('Healthy', '2', 'Ready and in sync', 'healthy'),
            ('Needs attention', '3', '1 NotReady · 1 Degraded · 1 Drift', 'attention'),
            ('Pending', '1', 'converging, no verdict yet', 'pending'),
            ('Reconcile overdue', '2', '1 with none in the trace window', 'overdue')])
    _, _, off = recon_out(c, spans=None)
    expect(f, 'without tracing: four figures, no overdue', [s['title'] for s in off['stats']],
           ['Compositions', 'Healthy', 'Needs attention', 'Pending'])
    stats = wd(on, 'Listy', 'obs-recon-stats', out)
    cmap = wd(on, 'Listy', 'obs-recon-cards', out)['itemTemplate']['color']['map']
    expect(f, 'the cards colour each state as /compositions does', cmap, CARD_MAP)
    expect(f, 'the strip takes colour and border from the data (portal.tileDefs)',
           (stats['itemTemplate']['color'], stats['itemTemplate'].get('highlight')), ({'value': '{color}'}, '{highlight}'))
    expect(f, 'above 0, Needs attention, Pending and Overdue wear their card colour, highlighted; Compositions and Healthy neutral',
           looks(out), [('', False), ('', False), (cmap['failed'], True), (cmap['pending'], True),
                        ('orange', True)])
    calm = {FW: {'items': [LISTS[FW]['items'][0]]}, PT: LISTS[PT]}
    _, _, quiet = recon_out(on, spans=SPANS[:2], lists=calm)
    expect(f, 'a quiet scope: every 0 neutral and plain, never red or orange; Healthy too',
           [(s['value'],) + l for s, l in zip(quiet['stats'], looks(quiet))], [('2', '', False), ('2', '', False)] + [('0', '', False)] * 3)
    broken = LISTS[FW]['items'][1]
    three = {FW: {'items': [dict(broken, metadata=dict(broken['metadata'], name=f'broken-{i}')) for i in range(3)]}, PT: LISTS[PT]}
    _, _, o3 = recon_out(on, spans=SPANS[:1], lists=three)
    expect(f, 'Needs attention at 3: red and highlighted', (o3['stats'][2]['value'],) + looks(o3)[2], ('3', 'red', True))
    for label, kw, want in (('ClickHouse down', {'ch_down': True}, ('', 'traces could not be read', 'unread')),
                            ('no reconcile span', {'spans': []}, ('', 'no reconcile traces in 24 hours', 'overdue'))):
        _, _, o = recon_out(on, **kw)
        s = o['stats'][4]
        expect(f, f'{label}: the overdue figure says why', (s['value'], s['caption'], s['tone']), want)
        expect(f, f'{label}: with no count to show, the overdue figure stays orange and highlighted', looks(o)[4], ('orange', True))
        expect(f, f'{label}: nothing dated, nothing overdue', o['counts']['overdue'], 0)
        expect(f, f'{label}: the note says it', ('themselves are not affected.' in o['note'] or 'themselves aren’t affected.' in o['note']), True)
        expect(f, f'{label}: the note shows', 'obs-recon-note' in items(on, 'Card', 'obs-recon-list-card', o), True)
    # The sentence is said by its key (request 456) where it stands alone; English as the key's own literal.
    _, _, down = recon_out(on, ch_down=True)
    expect(f, 'ClickHouse down: the note is the keyed sentence', (down['note'], down.get('noteKey')),
           ('The reconcile traces couldn’t be read, so last-reconcile times can’t be shown right now. The compositions themselves aren’t affected.', 'app.observability.recon.traces-unread'))
    expect(f, 'the note paragraph reads the key', wd(on, 'Paragraph', 'obs-recon-note', down).get('textKey'), 'app.observability.recon.traces-unread')
    # The other two sentences are keyed the same way; the window is a parameter, the preposition inside each branch of the message.
    _, _, empty = recon_out(on, spans=[])
    expect(f, 'no reconcile span: the note is the keyed sentence, the window a parameter',
           (empty['note'], empty.get('noteKey'), empty.get('noteParams')),
           ('No reconcile traces from the last 24 hours were found, so last-reconcile times can’t be shown right now. Reconcile tracing may be off on this cluster. The compositions themselves are not affected.',
            'app.observability.recon.traces-none-found', {'range': '24h'}))
    _, _, empty1h = recon_out(on, spans=[], extras={'range': '1h'})
    expect(f, 'no reconcile span, 1 hour: the English literal is the message\'s own branch', (empty1h['note'].startswith('No reconcile traces from the last hour were found'), empty1h['noteParams']), (True, {'range': '1h'}))
    expect(f, 'the note paragraph passes the parameters', wd(on, 'Paragraph', 'obs-recon-note', empty).get('textParams'), {'range': '24h'})
    _, _, calm_note = recon_out(on, spans=SPANS)
    expect(f, 'no note, no key', (calm_note.get('note'), calm_note.get('noteKey') or ''), ('', ''))
    _, _, bad = recon_out(on, crds={'__status__': {'kind': 'Status', 'code': 403, 'message': 'compositiondefinitions is forbidden'}}, lists={})
    expect(f, 'a failed read: every figure "could not be read", never 0',
           {(s['value'], s['caption'], s['tone']) for s in bad['stats']}, {('', 'could not be read', 'unread')})
    expect(f, 'a failed read: every figure orange and highlighted', set(looks(bad)), {('orange', True)})
    expect(f, 'a failed read: the line, as a warning', (items(on, 'Card', 'obs-recon-list-card', bad)[-1:],
                                                         wd(on, 'Alert', 'obs-reconciliation-unavailable', bad)['type']),
           (['obs-reconciliation-unavailable'], 'warning'))
    expect(f, 'a failed read: no chart', (bad['byKind'], bad['byNamespace']), ([], []))
    _, _, part = recon_out(on, lists={PT: LISTS[PT]})
    expect(f, 'a list unread: what was read is shown, and the note says some may be missing',
           (part['failed'], part['live'], 'may be missing' in part['note']), (False, 1, True))
    return f


def check_recon_layout(c, on):
    f = []
    expect(f, 'the tab, without tracing', static_items(c, 'Col', 'obs-tab-reconciliation'),
           ['obs-sec-reconciliation-desc', 'obs-recon-stats', 'obs-recon-main', 'obs-recon-side'])
    expect(f, 'the tab, with tracing: the tracing cards have their own row, the latency card closes it', static_items(on, 'Col', 'obs-tab-reconciliation'),
           ['obs-sec-reconciliation-desc', 'obs-recon-stats', 'obs-recon-main', 'obs-recon-trend', 'obs-recon-side', 'obs-latency-row'])
    _, _, tab_out = recon_out(on)
    expect(f, 'the tab as drawn (the template list, with tracing): the charts row is in it, between the list and the latency card',
           items(on, 'Col', 'obs-tab-reconciliation', tab_out),
           ['obs-sec-reconciliation-desc', 'obs-recon-stats', 'obs-recon-main', 'obs-recon-trend', 'obs-recon-side', 'obs-latency-row'])
    expect(f, 'the tab as drawn, without tracing: the charts row closes it',
           items(c, 'Col', 'obs-tab-reconciliation', recon_out(c)[2]),
           ['obs-sec-reconciliation-desc', 'obs-recon-stats', 'obs-recon-main', 'obs-recon-side'])
    row = c.get('Row', 'obs-recon-main')['spec']['widgetData']
    expect(f, 'the list over the full width, the charts in a row of their own', [(i['resourceRefId'], i['size'], i['xs']) for i in row['items']],
           [('obs-recon-list-card', 24, 24)])
    _, _, out = recon_out(on)
    card = wd(on, 'Card', 'obs-recon-list-card', out)
    expect(f, 'the list card: chips, then the cards; Summary | Full list top right',
           ([i['resourceRefId'] for i in card['items']], card['extraRefId'], card['title'], card['titleVariant']),
           (['obs-recon-state-chips', 'obs-recon-cards'], 'obs-recon-view', 'Compositions', 'eyebrow'))
    _, _, tbl = recon_out(on, {'view': 'table'})
    expect(f, '?view=table: the full list', items(on, 'Card', 'obs-recon-list-card', tbl, {'view': 'table'}),
           ['obs-recon-state-chips', 'obs-recon-table'])
    # The by-name read is part of what "quiet" means. All answered, or the discovery naming no version (the by-name steps have nothing to
    # iterate: no key, no error): no note. A by-name step that was asked and not answered is a read that failed: the note, with the page still listing.
    _, _, nothing = recon_out(on, shared={'sharedVersions': {'kind': 'APIGroup', 'name': GROUP, 'versions': []}, 'sharedKinds': None})
    expect(f, 'the by-name read has nothing to iterate: no note, the same list',
           (nothing.get('note') or '', len(items(on, 'Card', 'obs-recon-list-card', nothing)) > 0, nothing['failed']),
           ('', True, False))
    _, _, unread = recon_out(on, shared=False)
    expect(f, 'CONTROL: the by-name read unanswered: the note says so and the list stays',
           (unread['failed'], 'could not be read' in (unread.get('note') or ''), 'obs-recon-note' in items(on, 'Card', 'obs-recon-list-card', unread)),
           (False, True, True))
    expect(f, 'the charts: the tracing cards in their own row, kind and namespace in the side row (no "by state": it repeats the figures above)',
           (items(on, 'Row', 'obs-recon-trend', out), items(on, 'Row', 'obs-recon-side', out)),
           (['obs-throughput-card', 'obs-phases-card'], ['obs-by-kind-card', 'obs-by-namespace-card']))
    expect(f, 'the charts: two by two on a desktop, one under the other on a phone', sorted({(i['size'], i['lg'], i['xs']) for r_ in ('obs-recon-trend', 'obs-recon-side') for i in wd(on, 'Row', r_, out)['items']}),
           [(12, 12, 24)])
    # No useless empty space: the throughput chart is as tall as the time card with its four phases; where the phases are missing the time card is
    # shorter and keeps its own height (alignment top), so neither card has a gap at its bottom.
    expect(f, 'the tracing row: aligned to the top, the chart tall enough to fill the card beside the phases', (wd(on, 'Row', 'obs-recon-trend', out)['alignment'], on.get('LineChart', 'obs-reconcile-throughput')['spec']['widgetData']['height']), ('top', 258))
    expect(f, 'nothing draws a "by state" card or donut on this tab any more', [n for k, n in (('Card', 'obs-recon-by-state-card'), ('PieChart', 'obs-recon-by-state')) if any(d.get('kind') == k and d['metadata']['name'] == n for d in on.docs)], [])
    expect(f, 'the side: the cards of a line are as tall as the tallest (no gap beside the shorter one)', wd(on, 'Row', 'obs-recon-side', out)['alignment'], 'stretch')
    _, _, off = recon_out(c, spans=None)
    expect(f, 'the side, without tracing', items(c, 'Row', 'obs-recon-side', off), ['obs-by-kind-card', 'obs-by-namespace-card'])
    expect(f, 'without tracing there is no tracing row', [d['metadata']['name'] for d in c.docs if d.get('kind') == 'Row' and d['metadata']['name'] == 'obs-recon-trend'], [])
    expect(f, 'where reconcile time goes: p50/p95/p99 over the phases', static_items(on, 'Card', 'obs-phases-card'),
           ['obs-perf-stats', 'obs-reconcile-phases'])
    expect(f, 'the time card with phases: the percentiles, then the phases', items(on, 'Card', 'obs-phases-card', {'n': 40, 'phases': [{'metric': 'x.get.duration_seconds', 'mean_ms': '12.5'}]}),
           ['obs-perf-stats', 'obs-reconcile-phases'])
    expect(f, 'the time card with no phase: one sentence, not an empty list', items(on, 'Card', 'obs-phases-card', {'n': 40, 'phases': []}),
           ['obs-perf-stats', 'obs-phases-empty'])
    expect(f, 'the empty-phases sentence is a keyed paragraph', (wd(on, 'Paragraph', 'obs-phases-empty', {})['text'], wd(on, 'Paragraph', 'obs-phases-empty', {})['textKey']),
           ('The controller sent no step timings (queue wait, fetching the object, RBAC generate and apply) in this window.', 'app.observability.phases.empty'))
    # The strip's tile counts the whole platform, NotReady only; on the Reconciliation tab it links nowhere (it would open the page you are on).
    _, _, here = recon_out(on, extras={'tab': 'Reconciliation'})
    _, _, first = recon_out(on)
    _, _, elsewhere = recon_out(on, extras={'tab': 'Telemetry'})
    expect(f, 'the health tile links to Reconciliation from other tabs only',
           (here['health']['route'], first['health']['route'], here['health']['detailKey'], elsewhere['health']['route'] != '', elsewhere['health']['detailKey']),
           ('', '', 'app.observability.health.compositions-detail-here', True, 'app.observability.health.compositions-detail'))
    kinds = wd(on, 'Listy', 'obs-by-kind-list', out)['dataSource']
    expect(f, 'by kind: largest first, attention counted, a row searches for it',
           [(k['name'], k['count'] + ' · ' + k['note'], k['tone'], k['route']) for k in kinds],
           [('FireworksApp', '5 · 3 need attention', 'bad', '/observability?q=FireworksApp&tab=Reconciliation'),
            ('Portal', '1 · ', 'ok', '/observability?q=Portal&tab=Reconciliation')])
    expect(f, 'by namespace', [(k['name'], k['percent']) for k in wd(on, 'Listy', 'obs-by-namespace-list', out)['dataSource']],
           [('team-b', 100), ('team-a', 66), ('krateo-system', 33)])
    many = {FW: {'items': [comp('FireworksApp', 'team-a', f'c{i:02d}', '2026-11-01T09:00:00Z', READY) for i in range(30)]}, PT: {'items': []}}
    _, _, big = recon_out(c, lists=many, spans=None)
    expect(f, 'more than 24: the cards and the line under them',
           (len(big['rows']), items(c, 'Card', 'obs-recon-list-card', big)[-2:], (lambda w: (w['textKey'], w['textParams']))(wd(c, 'Paragraph', 'obs-recon-more', big))),
           (24, ['obs-recon-cards', 'obs-recon-more'], ('app.observability.more.all', {'cap': 24, 'total': 30})))
    for kind, name in (('Row', 'obs-recon-trend'), ('Card', 'obs-by-kind-card'), ('Card', 'obs-by-namespace-card'),
                       ('Paragraph', 'obs-sec-reconciliation-desc'), ('Row', 'obs-recon-main'), ('Col', 'obs-tab-reconciliation')):
        wd(on, kind, name, out)
    return f


def check_recon_cards_and_table(c, on):
    f = []
    _, _, out = recon_out(on)
    expect(f, 'attention first (triage order), then overdue, then pending, then healthy',
           [r['name'] for r in out['rows']], ['broken', 'sick', 'drifted', 'creating', 'portal', 'ok-1'])
    rows = {r['name']: r for r in wd(on, 'Listy', 'obs-recon-cards', out)['dataSource']}
    expect(f, 'a NotReady card: the reason, the reconcile health',
           (rows['broken']['stateLabel'], rows['broken']['description'], rows['broken']['foot']),
           ('NotReady', 'deployment orders-api has 0 of 2 ready', 'team-a · reconciled {ago:2026-11-10T12:00:00Z} · too few samples: 3'))
    expect(f, 'a card with 3 samples: the foot is the catalog message with the count, no p95', (rows['broken']['footKey'], rows['broken']['footParams']['count'], 'p95' in rows['broken']['footParams']), ('app.observability.recon-card.foot-reconciled-too-few', 3, False))
    expect(f, 'a card with 40 samples keeps its p95', rows['portal']['footKey'], 'app.observability.recon-card.foot-reconciled-p95')
    expect(f, 'a composition with no span in the window', rows['creating']['foot'], 'team-b · no reconcile in the trace window')
    expect(f, 'a healthy one', (rows['portal']['foot'], rows['portal']['description']),
           ('krateo-system · reconciled {ago:2026-11-10T13:58:50Z} · p95 1.2 s', 'Ready and in sync'))
    tpl = wd(on, 'Listy', 'obs-recon-cards', out)['itemTemplate']
    expect(f, 'a card opens the composition', (tpl['rowVariant'], tpl['navigateTo']), ('card', '{route}'))
    _, _, off = recon_out(c, spans=None)
    expect(f, 'without tracing: when it was created', {r['name']: r['foot'] for r in off['rows']}['ok-1'], 'team-a · created 2026-11-01')
    t = wd(on, 'Table', 'obs-recon-table', out, {'view': 'table'})
    expect(f, 'the full list, with tracing', [c_['title'] for c_ in t['columns']],
           ['Composition', 'Kind', 'State', 'Last reconcile', 'p95', 'Created'])
    first = {x['valueKey']: x for x in t['dataSource'][0]}
    expect(f, 'its first row', (first['composition']['stringValue'], first['state']['stringValue'], first['state']['color'],
                                first['last']['stringValue'], first['p95']['stringValue']),
           ('team-a/broken', 'NotReady', 'red', '2026-11-10T12:00:00Z', 'Too few samples: 3'))
    expect(f, 'its p95 cell is the catalog message, gray', (first['p95']['stringValueKey'], first['p95']['stringValueParams'], first['p95']['color']), ('app.observability.samples.too-few', {'count': 3}, 'gray'))
    for row in t['dataSource']:
        # Two cells are not columns: the namespace and name (hidden) and, since the link names the kind, the row's whole route.
        if len(row) - 3 != len(t['columns']):
            f.append(f'a row has {len(row) - 3} visible cells for {len(t["columns"])} columns')
    t0 = wd(c, 'Table', 'obs-recon-table', off, {'view': 'table'})
    expect(f, 'the full list, without tracing: no column of dashes', [c_['title'] for c_ in t0['columns']],
           ['Composition', 'Kind', 'State', 'Created'])
    expect(f, 'the composition name is a link to the composition (the row\'s own route)', (first['composition'].get('href'), first['route']['stringValue']), (first['route']['stringValue'], first['route']['stringValue']))
    expect(f, 'every row\'s link is an in-app route', [r[0].get('href', '')[:1] for r in t['dataSource']], ['/'] * len(t['dataSource']))
    expect(f, 'a row opens the composition', traces.rownav.build_row_path(t['rowNavigateTo'], t['dataSource'][0]), '/compositions/team-a/broken?apiVersion=composition.krateo.io%2Fv0-3-0&kind=FireworksApp')
    expect(f, 'trace-only rows are dropped', 'deleted' in [r['name'] for r in out['table']], False)
    return f


def check_recon_chips_and_search(c, on):
    f = []
    _, _, out = recon_out(on, {'projects': 'team-a,team-b,krateo-system'})
    expect(f, 'the chips: All, Needs attention, Overdue, then the states some composition is in',
           [(x['label'], x['count'], x['active']) for x in out['chips']],
           [('All', 6, True), ('Needs attention', 3, False), ('Overdue', 2, False), ('NotReady', 1, False),
            ('Degraded', 1, False), ('Drift', 1, False), ('Pending', 1, False), ('Ready', 2, False)])
    expect(f, 'a chip keeps the scope', out['chips'][1]['route'],
           '/observability?projects=team-a%2Cteam-b%2Ckrateo-system&status=attention&tab=Reconciliation')
    _, _, att = recon_out(on, {'status': 'Attention'})
    expect(f, '?status= in any case', [r['name'] for r in att['rows']], ['broken', 'sick', 'drifted'])
    _, _, od = recon_out(on, {'status': 'overdue'})
    expect(f, 'overdue: none in the window, or the last over 5 min ago', [r['name'] for r in od['rows']], ['broken', 'creating'])
    _, _, foo = recon_out(on, {'status': 'foo'})
    expect(f, 'not a state: nothing, the chips still drawn, said',
           (foo['rows'], len(foo['chips']), (foo)['emptyText']),
           ([], 8, 'No composition is in this state.'))
    _, _, scoped = recon_out(on, {'projects': 'team-a'})
    expect(f, '?projects= scopes the tab', scoped['live'], 2)
    _, _, q = recon_out(on, {'q': ' TEAM-B ', 'status': 'attention'})
    expect(f, 'the search: case-insensitive, trimmed, over the namespace too', (q['q'], [r['name'] for r in q['rows']]), ('TEAM-B', ['sick', 'drifted']))
    expect(f, 'the chips follow the search, the figures count the platform', (q['counts']['all'], [s['value'] for s in q['stats'][:4]]), (3, ['6', '2', '3', '1']))
    expect(f, 'every route keeps it', (q['chips'][0]['route'], 'viewChips' in q),
           ('/observability?q=TEAM-B&tab=Reconciliation', False))
    _, _, why = recon_out(on, {'q': 'values rejected'})
    expect(f, 'the search reads the reason', [r['name'] for r in why['rows']], ['drifted'])
    _, _, none = recon_out(on, {'q': 'zzz'})
    expect(f, 'nothing matches: said', (items(on, 'Card', 'obs-recon-list-card', none)[-2:], (none)['emptyText']),
           (['obs-recon-empty', 'obs-state-actions-search-reconciliation'], 'No composition matches "zzz".'))
    expect(f, 'nothing matches: the tracing cards stay, kind and namespace are left out', (items(on, 'Row', 'obs-recon-trend', none), items(on, 'Row', 'obs-recon-side', none)), (['obs-throughput-card', 'obs-phases-card'], []))
    return f


SEARCH_SAYS = {'': 'reconciliation', 'reconciliation': 'reconciliation', 'Reconciliation': 'reconciliation', 'TELEMETRY': 'telemetry', 'components': 'components', 'Traces': 'traces'}


def check_search_says_what_the_tab_searches(c):
    """The one search above the tabs names, for the tab shown, what that tab searches: a catalog key per tab, the English literal beside
    it the general text. A tab the search does not apply to (SLOs, the snowplow SLI tabs) keeps the general key."""
    f = []
    inp = c.get('Input', 'obs-search')
    expect(f, 'the search reads the hint', inp['spec'].get('apiRef', {}).get('name'), 'obs-search-hint')
    expect(f, 'the literal beside the key is the general text', inp['spec']['widgetData']['placeholder'], 'Search this page · press Enter')
    keys = {}
    for tab, tab_name in SEARCH_SAYS.items():
        ex = {'tab': tab} if tab else {}
        out = tbi.resolve(c, 'obs-search-hint', {}, ex)
        w = wd(c, 'Input', 'obs-search', out, ex, f'search on {tab or "no tab"}')
        keys[tab_name] = w['placeholderKey']
        expect(f, f'{tab or "no tab"}: its key', w['placeholderKey'], f'app.observability.search.placeholder-{tab_name}')
    expect(f, 'four different keys', len(set(keys.values())), 4)
    for tab in ('SLOs', 'slos', 'SP · Cache', 'sp · http & logs', 'nonsense'):
        ex = {'tab': tab}
        w = wd(c, 'Input', 'obs-search', tbi.resolve(c, 'obs-search-hint', {}, ex), ex, f'search on {tab}')
        expect(f, f'{tab}: the general key', w['placeholderKey'], 'app.observability.search.placeholder')
    return f


def check_search_hint_has_teeth(c):
    """The check fails on a hint that says the same on every tab."""
    import copy
    docs = copy.deepcopy(c.docs)
    ra = next(d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'obs-search-hint')
    ra['spec']['filter'] = '{ tab: "other" }'
    try:
        got = check_search_says_what_the_tab_searches(tbi.Chart(docs))
    except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
        got = [str(exc)]
    return [] if got else ['control: a hint that says the same on every tab passed, the check is not looking']


def check_rows_have_a_real_open_link(c):
    """Every list that opens a row on click also has an explicit Open in the row (a button, so keyboard reachable), going where the
    click goes: the Reconciliation full list opens the composition, the Traces list the trace, Components in its row menu."""
    f = []
    for name, label, want_path, click in (('obs-recon-table', 'app.observability.open.composition-row', '{route}', '{route}'),
                                         ('obs-traces', 'app.observability.open.trace-row', '/observability/traces/${traceId}', '/observability/traces/{traceId}')):
        w = c.get('Table', name)['spec']['widgetData']
        expect(f, f'{name}: Open is a visible row button', (w.get('rowActionsDisplay'), [(a['actionId'], a['label'], a['labelKey']) for a in w.get('rowActions', [])]),
               ('buttons', [('open-row', 'Open', label)]))
        expect(f, f'{name}: Open goes where the row click goes', ([a['path'] if 'path' in a else '{' + a['pathValueKey'] + '}' for a in w['actions']['navigate'] if a['id'] == 'open-row'], w.get('rowNavigateTo')), ([want_path], click))
    # On a narrow table the secondary columns are written under the name, so no name or span is cut: the column that holds the name stays.
    tcols = c.get('Table', 'obs-traces')['spec']['widgetData']['columns']
    expect(f, 'Traces list: what stacks below 520px', [x['valueKey'] for x in tcols if x.get('stackBelow') == 520], ['time', 'service', 'duration', 'user', 'trace'])
    expect(f, 'Traces list: the span wraps, so no span name is cut', [x['valueKey'] for x in tcols if x.get('wrap')], ['span'])
    expect(f, 'Traces list: the span and the status stay', [x['valueKey'] for x in tcols if 'stackBelow' not in x], ['span', 'status'])
    for tel in (True, False):
        out = {'telemetry': 'ok' if tel else 'none', 'table': []}
        rcols = wd(c, 'Table', 'obs-recon-table', out, {}, 'recon list columns')['columns']
        expect(f, f'Reconciliation list (telemetry {"read" if tel else "off"}): what stacks', [x['valueKey'] for x in rcols if x.get('stackBelow') == 520],
               ['kind', 'last', 'p95', 'age'] if tel else ['kind', 'age'])
        expect(f, f'Reconciliation list (telemetry {"read" if tel else "off"}): the name and the state stay', [x['valueKey'] for x in rcols if 'stackBelow' not in x], ['composition', 'state'])
    return f


def check_rows_open_check_has_teeth(c):
    import copy
    docs = copy.deepcopy(c.docs)
    t = next(d for d in docs if d.get('kind') == 'Table' and d['metadata']['name'] == 'obs-traces')
    t['spec']['widgetData'].pop('rowActions')
    try:
        got = check_rows_have_a_real_open_link(tbi.Chart(docs))
    except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
        got = [str(exc)]
    miss = [] if got else ['control: a Traces list with no Open button passed, the check is not looking']
    docs = copy.deepcopy(c.docs)
    t = next(d for d in docs if d.get('kind') == 'Table' and d['metadata']['name'] == 'obs-traces')
    for col in t['spec']['widgetData']['columns']:
        col.pop('stackBelow', None)
    try:
        got = check_rows_have_a_real_open_link(tbi.Chart(docs))
    except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
        got = [str(exc)]
    return miss + ([] if got else ['control: a Traces list that stacks nothing passed, the check is not looking'])


def asks_with_the_callers_rights_only(step, steps):
    """A stage needs no userAccessFilter when nothing is read with more than the caller's rights.
    (1) An `access` stage reads nothing: it answers a verdict.
    (2) A list dialled as the caller (no endpointRef) is fine ONLY if an `access` stage before it asks the same verb (list), resource and
        namespace, and the list's iterator depends on that answer: it runs only after a yes (`select(<def over that stage>)`)."""
    if step.get('endpointRef'):
        return False
    if step.get('access'):
        return True
    m = re.match(r'/api/v1/namespaces/([^/?]+)/([^/?]+)', step.get('path') or '')
    dep = step.get('dependsOn') or {}
    acc = next((x for x in steps if x['name'] == dep.get('name') and x.get('access')), None)
    if not m or not acc or step.get('verb', 'GET') != 'GET':
        return False
    a = acc['access']
    if (a.get('verb'), a.get('group', ''), a.get('resource'), a.get('namespace')) != ('list', '', m.group(2), m.group(1)):
        return False
    it = dep.get('iterator') or ''
    defs = [d for d, body in re.findall(r'def (\w+): ([^;]*);', it) if '.' + acc['name'] in body]
    return any(re.search(r'select\(\s*' + d + r'\b', it) for d in defs)


def check_asks_with_the_callers_rights_has_teeth(on):
    f = []
    steps = on.get('RESTAction', 'obs-reconciliation')['spec']['api']
    by = {x['name']: x for x in steps}
    if 'telemetryStoreMay' not in by:
        return ['the reconciliation action has no telemetryStoreMay stage: nothing to check']
    for n in ('telemetryStoreMay', 'telemetryStore'):
        if not asks_with_the_callers_rights_only(by[n], steps):
            f.append(f'{n}: needs no userAccessFilter by its property, and was refused')
    tele = by['telemetryStore']

    def mutated(**kw):
        t = copy.deepcopy(tele)
        for k, v in kw.items():
            if k == 'iterator':
                t['dependsOn']['iterator'] = v
            elif k == 'dependsOn':
                t['dependsOn'] = v
            else:
                t[k] = v
        return t
    it = tele['dependsOn']['iterator']
    for name, st in (('the iterator without the select over the access answer', mutated(iterator=it.replace('select(telemetryStoreMayList)', 'select(true)'))),
                     ('no iterator', mutated(iterator='')),
                     ('waiting on a stage that is not an access stage', mutated(dependsOn={'name': 'sharedKinds', 'iterator': it})),
                     ('another namespace', mutated(path=tele['path'].replace('/namespaces/', '/namespaces/other-'))),
                     ('another resource', mutated(path=tele['path'].replace('/services', '/secrets'))),
                     ('an endpointRef', mutated(endpointRef={'name': 'e'}))):
        if asks_with_the_callers_rights_only(st, steps):
            f.append(f'control: {name} passed, the check is not looking')
    other = copy.deepcopy(steps)
    next(x for x in other if x['name'] == 'telemetryStoreMay')['access']['verb'] = 'get'
    if asks_with_the_callers_rights_only(tele, other):
        f.append('control: an access stage asking another verb passed, the check is not looking')
    return f


def check_recon_query(on):
    f = []
    reqs, _, _ = recon_out(on)
    by = {}
    for name, path, _ in reqs:
        by.setdefault(name, []).append(path)
    expect(f, 'one CompositionDefinition list', by.get('crds'), ['/apis/core.krateo.io/v1alpha1/compositiondefinitions'])
    expect(f, 'one list per kind', sorted(by.get('comps') or []), sorted([FW, PT]))
    sql = unquote(by['last'][0][len('/?query='):])
    expect(f, 'one bounded ClickHouse aggregate, with the p95, over the default range (24h)', sql,
           "SELECT SpanAttributes['k8s.object.kind'] AS kind, SpanAttributes['k8s.object.namespace'] AS ns, "
           "SpanAttributes['k8s.object.name'] AS name, toUnixTimestamp(max(Timestamp)) AS last, "
           "toUnixTimestamp(min(Timestamp)) AS first, toUnixTimestamp(now()) AS now, "
           "round(quantile(0.95)(Duration)/1e6, 0) AS p95_ms, count() AS n FROM otel_traces "
           "WHERE ServiceName = 'composition-dynamic-controller' AND SpanName = 'reconcile' "
           "AND Timestamp > now() - INTERVAL 24 HOUR GROUP BY kind, ns, name FORMAT JSON")
    for step in on.get('RESTAction', 'obs-reconciliation')['spec']['api']:
        # the two discovery stages name the kinds the caller may find a composition of; they are read as the caller and carry no object
        if not step.get('endpointRef') and not step.get('userAccessFilter') and step['name'] not in ('sharedVersions', 'sharedKinds') \
                and not asks_with_the_callers_rights_only(step, on.get('RESTAction', 'obs-reconciliation')['spec']['api']):
            f.append(f'{step["name"]}: an apiserver stage with no userAccessFilter')
        if not step.get('continueOnError') or not step.get('errorKey'):
            f.append(f'{step["name"]}: needs continueOnError and an errorKey')
    _, _, quoted = recon_out(on, spans=[{k: (str(v) if isinstance(v, int) else v) for k, v in r.items()} for r in SPANS])
    _, _, plain = recon_out(on)
    expect(f, 'quoted 64-bit integers read the same', quoted['rows'], plain['rows'])
    expect(f, 'the trace window, in the caption', plain['extra'], 'trace window: since 3 Nov, 14:02 (24 hours)')
    expect(f, 'the intro does not carry the window: the overdue tile names it', wd(on, 'Paragraph', 'obs-sec-reconciliation-desc', plain)['text'], 'Every composition and whether it matches what was asked for.')
    # OBS-1: the caption named a 7-day window while the 24h chip was on and every other card on the
    # tab read 24 hours. The spans are read over the range the chip names, and the caption says it.
    PHRASE = {'1 hour': 'the last hour', '6 hours': 'the last 6 hours', '24 hours': 'the last 24 hours', '7 days': 'the last 7 days'}  # the message's branches
    for rng, iv, words in (('1h', '1 HOUR', '1 hour'), ('6h', '6 HOUR', '6 hours'), ('24h', '24 HOUR', '24 hours'),
                           ('7d', '7 DAY', '7 days'), ('x', '24 HOUR', '24 hours')):
        reqs, _, out = recon_out(on, {'range': rng})
        sql = unquote([p for n, p, _ in reqs if n == 'last'][0][len('/?query='):])
        expect(f, f'range={rng}: the spans are read over it', sql.split(' GROUP BY ')[0].split(' AND Timestamp > ')[-1],
               f'now() - INTERVAL {iv}')
        expect(f, f'range={rng}: the caption names it', out['extra'], f'trace window: since 3 Nov, 14:02 ({words})')
        _, _, empty = recon_out(on, {'range': rng}, spans=[])
        expect(f, f'range={rng}: no span in it, said of it', (empty['stats'][4]['caption'], f'from {PHRASE[words]} were found' in empty['note']),
               (f'no reconcile traces in {words}', True))
    return f


# The window each range chip names, as every query on the page must read it (`now() - INTERVAL <iv>`).
WINDOWS = {'1h': '1 HOUR', '6h': '6 HOUR', '24h': '24 HOUR', '7d': '7 DAY'}
# The SLOs tab sends its window as
# param_start/param_end and has its own test (test-obs-slo.py; its trend charts, test-obs-slo-series.py).
WINDOW_EXEMPT = {'obs-log-stream', 'obs-slo', 'obs-slo-series', 'obs-slo-diagnostics'}


def check_range_windows(on):
    """Every ClickHouse query a range chip drives reads the window the chip names. The 6h chip used to
    read 24 hours on the four snowplow tabs and the reconcile throughput: each path mapped 1h, 24h and
    7d, and 6h fell through to the default."""
    f = []
    norm = lambda sql: ' '.join(sql.replace('now()-INTERVAL', 'now() - INTERVAL').split())
    for ra in on.docs:
        if ra.get('kind') != 'RESTAction' or ra['metadata']['name'] in WINDOW_EXEMPT:
            continue
        steps = [st for st in ra['spec'].get('api') or [] if st.get('endpointRef') and '.range' in (st.get('path') or '')]
        if not steps:
            continue
        # an access stage answers a list of verdicts, not a ClickHouse object
        stub = {st['name']: ([{'allowed': True}] if st.get('access') else ch([])) for st in ra['spec']['api']}
        # the window is read when the store is THERE: a list that holds the store's Service. (An empty list is the "not installed"
        # answer, and then the ClickHouse stage rightly asks for nothing; test-telemetry-order covers that.)
        if 'telemetryStore' in stub:
            stub['telemetryStore'] = {'items': [{'metadata': {'name': 'krateo-clickstack-api'}}]}
        for rng, iv in WINDOWS.items():
            reqs, _, _ = gates.resolve(ra, {'range': rng}, stub)
            for st in steps:
                paths = [p for n, p, _ in reqs if n == st['name']]
                if not paths:
                    f.append(f'{ra["metadata"]["name"]}/{st["name"]} range={rng}: no request')
                    continue
                sql = norm(unquote(paths[0].split('query=', 1)[-1]))
                if f'now() - INTERVAL {iv}' not in sql:
                    f.append(f'{ra["metadata"]["name"]}/{st["name"]} range={rng}: does not read the last {iv}')
                for other in set(WINDOWS.values()) - {iv}:
                    if f'now() - INTERVAL {other}' in sql:
                        f.append(f'{ra["metadata"]["name"]}/{st["name"]} range={rng}: reads the last {other}')
    return f


# ---------------------------------------------------------------------------------------------
# Telemetry
# ---------------------------------------------------------------------------------------------

DIGEST = [{'service': 'snowplow', 'msg': 'context deadline exceeded', 'occurrences': '120', 'last_ts': '2026-11-10T13:00:00Z'},
          {'service': 'core-provider', 'msg': 'reconcile failed: forbidden', 'occurrences': '40', 'last_ts': '2026-11-10T12:00:00Z'},
          {'service': 'snowplow', 'msg': 'informer resync slow', 'occurrences': '10', 'last_ts': '2026-11-10T11:00:00Z'},
          {'service': '', 'msg': 'unlabeled error', 'occurrences': '5', 'last_ts': '2026-11-10T10:00:00Z'}]
TOT = {'total': '1495', 'distinct_problems': '15'}


def counted(rows, tot):
    """The digest's answer: the window's totals on every row. No rows carry no totals."""
    return ch([dict(r, **tot) for r in rows])


def digest(c, extras=None, rows=DIGEST, tot=TOT):
    resp = {} if rows is None else {'digest': counted(rows, tot or {})}
    return gates.resolve(c.get('RESTAction', 'obs-error-log-digest'), extras or {}, resp)[2]


def check_telemetry(c, on):
    f = []
    # ONE READ OF THE LOG. The cards, the total and the number of problems come from one query: a second step that
    # reads and parses the same window doubles the work.
    reads = [unquote(s['path']) for s in c.get('RESTAction', 'obs-error-log-digest')['spec']['api'] if 'otel_logs' in s['path']]
    expect(f, 'the log is read once', len(reads), 1)
    # Both totals are window functions, which count before LIMIT: over every group, not over the 40 shown.
    expect(f, 'the totals are counted over all groups, before the limit',
           [x in reads[0].split(' ORDER BY ')[0] for x in ('sum(count()) OVER () AS total', 'count() OVER () AS distinct_problems')], [True, True])
    many = digest(c, rows=DIGEST)
    expect(f, 'the totals are the first row\'s, not the sum of the rows shown', (many['total'], many['distinct']), ('1495', '15'))
    expect(f, 'no row carries the totals on', [k for r in many['rows'] for k in ('total', 'distinct_problems') if k in r], [])
    expect(f, 'the tab', static_items(on, 'Col', 'obs-tab-telemetry'), ['obs-sec-logs-desc', 'obs-tel-stats', 'obs-tel-main', 'obs-tel-side'])
    row = c.get('Row', 'obs-tel-main')['spec']['widgetData']
    expect(f, 'the list over the full width', [(i['resourceRefId'], i['size'], i['xs']) for i in row['items']],
           [('obs-errors-card', 24, 24)])
    out = digest(c, {'range': '7d'})
    expect(f, 'the figures', [(s['title'], s['value'], s['caption'], s['tone']) for s in out['stats']],
           [('Distinct problems', '15', 'grouped by service and message', 'error'),
            ('Services erroring', '2', 'among the 40 most frequent problems', 'error')])
    tpl = wd(c, 'Listy', 'obs-tel-stats', out)['itemTemplate']
    cmap = wd(c, 'Listy', 'obs-error-log-list', out)['itemTemplate']['color']['map']
    expect(f, 'the strip takes colour and border from the data (portal.tileDefs)', (tpl['color'], tpl.get('highlight')),
           ({'value': '{color}'}, '{highlight}'))
    expect(f, 'above 0, an error figure wears the error cards\' colour, highlighted; the window is neutral', looks(out),
           [(cmap['ERROR'], True)] * 2)
    none = digest(c, rows=[])
    expect(f, 'no error logged: every 0 neutral and plain, never red', [(s['value'],) + l for s, l in zip(none['stats'], looks(none))][:3],
           [('0', '', False)] * 2)
    down = digest(c, rows=None, tot=None)
    expect(f, 'a failed read: "could not be read", never 0',
           [(s['value'], s['tone']) for s in down['stats']], [('', 'unread')] * 2)
    expect(f, 'a failed read: orange and highlighted', looks(down), [('orange', True)] * 2)
    expect(f, 'a failed read: the line, as a warning', (items(c, 'Card', 'obs-errors-card', down), wd(c, 'Paragraph', 'obs-tel-empty', down)['type']),
           (['obs-telemetry-unavailable'], 'warning'))
    expect(f, 'a failed read: no side charts (an empty chart would read as no data)', items(c, 'Row', 'obs-tel-side', down), [])
    expect(f, 'a failed read: the line is a catalog key of its class, the literal beside it is the state-neutral fallback, never the error text',
           (wd(c, 'Paragraph', 'obs-tel-empty', down)['textKey'].startswith('app.observability.tel-empty.failed-'), 'text' in wd(c, 'Paragraph', 'obs-tel-empty', down) and wd(c, 'Paragraph', 'obs-tel-empty', down)['text']),
           (True, "Telemetry isn’t available on this tab."))
    card = wd(c, 'Card', 'obs-errors-card', out)
    expect(f, 'the list card: the error cards; Summary | Full list top right',
           ([i['resourceRefId'] for i in card['items']], card['extraRefId'], card['title']),
           (['obs-error-log-list'], 'obs-tel-view', 'Recurring errors'))
    tbl = digest(c, {'view': 'table'})
    card = wd(c, 'Card', 'obs-errors-card', tbl, {'view': 'table'})
    expect(f, '?view=table: the chronological stream, its service filter and row limit, titled by its key',
           ([i['resourceRefId'] for i in card['items']], card['titleKey']),
           (['obs-svc-filter-note', 'obs-limit-group', 'obs-log-stream'], 'app.observability.errors-card.title-stream'))
    cards = wd(c, 'Listy', 'obs-error-log-list', out)
    first = cards['dataSource'][0]
    expect(f, 'an error card: service, count, last seen, message; it opens the stream for its service',
           (first['title'], first['occ'], first['seen'].startswith('last seen '), first['msg'], first['route'], cards['itemTemplate']['rowVariant']),
           ('snowplow', '×120', True, 'context deadline exceeded', '/observability?range=7d&serviceName=snowplow&view=table&tab=Telemetry', 'card'))
    expect(f, 'a group with no service: named so, inert', (cards['dataSource'][3]['title'], cards['dataSource'][3]['route']), ('unknown service', ''))
    expect(f, 'errors by service', [(s['name'], s['count'], s['percent']) for s in out['byService']],
           [('snowplow', '130 lines', 100), ('core-provider', '40 lines', 30), ('unknown service', '5 lines', 3)])
    expect(f, 'the side', items(c, 'Row', 'obs-tel-side', out), ['obs-errors-by-service-card', 'obs-tel-usage'])
    clean = digest(c, rows=[])
    expect(f, 'no error: the line, no by-service card', ((clean)['emptyText'], items(c, 'Row', 'obs-tel-side', clean)),
           ('No error was logged in the last 24 hours.', ['obs-tel-usage']))
    # The search.
    q = digest(c, {'q': ' SNOWPLOW ', 'tab': 'Telemetry'})
    expect(f, 'the search: the matching groups', [r['msg'] for r in q['rows']], ['context deadline exceeded', 'informer resync slow'])
    expect(f, 'the figures count the platform, not the search', [(s['value'], s['caption']) for s in q['stats'][:2]],
           [('15', 'grouped by service and message'), ('2', 'among the 40 most frequent problems')])
    expect(f, 'the routes keep it', ('viewChips' in q, q['rows'][0]['route']),
           (False, '/observability?serviceName=snowplow&q=SNOWPLOW&view=table&tab=Telemetry'))
    href, prompt = traces.ask_of(q['askHref'])
    expect(f, 'Ask Agentiko keeps it and says so', (href, prompt.endswith('these are only the errors that match it, among the 40 most frequent.')),
           ('/observability?tab=Telemetry&q=%20SNOWPLOW%20', True))
    none = digest(c, {'q': 'zzz', 'tab': 'Telemetry'})
    expect(f, 'nothing matches: said', (none)['emptyText'], 'No error matches "zzz".')
    expect(f, 'nothing matches: the prompt does not claim no errors', traces.ask_of(none['askHref'])[1].startswith('No error my platform logged'), True)
    # Ask Agentiko asks about the tab the person is on.
    for tab, starts in (('Traces', 'Review the traces of my platform'), ('SLOs', 'Review the service level objectives'),
                        ('Components', 'Review the components of my platform'), ('Reconciliation', 'Review the reconciliation'), ('', 'Review the reconciliation')):
        expect(f, f'Ask Agentiko on the {tab or "default"} tab asks about that tab', traces.ask_of(digest(c, {'tab': tab})['askHref'])[1].startswith(starts), True)
    expect(f, 'Ask Agentiko on Traces names the service filter', 'for the service checkout' in traces.ask_of(digest(c, {'tab': 'Traces', 'traceService': 'checkout'})['askHref'])[1], True)
    stream = gates.resolve(c.get('RESTAction', 'obs-log-stream'), {'q': 'warn'},
                           {'stream': ch([{'ts': 't', 'svc': 'a', 'lvl': 'WARN', 'msg': 'x'}, {'ts': 't', 'svc': 'b', 'lvl': 'ERROR', 'msg': 'y'}])})[2]
    expect(f, 'the stream follows the search', ([r['svc'] for r in stream['rows']], stream['read']), (['a'], 2))
    pods = gates.resolve(c.get('RESTAction', 'obs-resource-usage'), {},
                         {'pods': ch([{'ns': 'krateo-system', 'pod': 'snowplow-1', 'cpu_m': 120, 'mem_mib': 1500},
                                      {'ns': 'krateo-system', 'pod': 'frontend-1', 'cpu_m': 5, 'mem_mib': 600},
                                      {'ns': 'other', 'pod': 'x-1', 'cpu_m': 1, 'mem_mib': '150'}]),
                          'totals': ch([{'cpu_cores': 1.2, 'mem_gib': 2.2, 'pods': 3}])})[2]
    top = wd(c, 'Listy', 'obs-top-pods', pods)['dataSource']
    expect(f, 'the pods with the most memory: bars tinted by size, each opening its logs',
           [(p['name'], p['count'], p['percent'], p['tone']) for p in top] + [top[0]['route']],
           [('snowplow-1', '1500 MiB · 120 m CPU', 100, 'high'), ('frontend-1', '600 MiB · 5 m CPU', 40, 'mid'),
            ('x-1', '150 MiB · 1 m CPU', 10, 'low'), '/observability?serviceName=snowplow-1&view=table&tab=Telemetry'])
    expect(f, 'its card names the totals', wd(c, 'Card', 'obs-resource-card', pods)['extra'], '1.2 cores · 2.2 GiB · 3 pods')
    narrowed = gates.resolve(c.get('RESTAction', 'obs-resource-usage'), {'q': 'other'}, {'pods': ch([{'ns': 'other', 'pod': 'x-1', 'cpu_m': 1, 'mem_mib': 1},
                                                                                                    {'ns': 'k', 'pod': 'y', 'cpu_m': 1, 'mem_mib': 1}])})[2]
    expect(f, 'the pods follow the search', [p['name'] for p in narrowed['top']], ['x-1'])
    # Every range the chip offers is a window the digest knows: the errors tile, its empty line and the prompt name the window the SQL read.
    # The tile counts LOG LINES, so its title says so (the failed calls beside it are a different count).
    tile = digest(c, {'range': '6h'})['health']
    expect(f, 'the errors tile is titled as a count of log lines, with the key', (tile['title'], tile['titleKey'], tile['titleParams']),
           ('Error lines in the logs · 6 h', 'app.observability.health.error-lines-title', {'range': '6 h'}))
    nodata6 = wd(c, 'Listy', 'obs-health-errors', {}, {'range': '6h'}, 'obs-health-errors (no answer)')['dataSource'][0]
    expect(f, 'the errors tile with no answer is titled the same', (nodata6['title'], nodata6['titleKey']), ('Error lines in the logs · 6 h', 'app.observability.health.error-lines-title'))
    for rng, short, kind in (('1h', '1 h', 'none-1h'), ('6h', '6 h', 'none-6h'), ('24h', '24 h', 'none-24h'), ('7d', '7 d', 'none-7d')):
        quiet = digest(c, {'range': rng}, rows=[])
        expect(f, f'range={rng}: the errors tile and the empty line name the window the chip names', (quiet['health']['titleParams'], quiet['emptyKind']), ({'range': short}, kind))
        expect(f, f'range={rng}: the empty line is the catalog message of that window', wd(c, 'Paragraph', 'obs-tel-empty', quiet)['textKey'], f'app.observability.tel-empty.{kind}')
        nodata = wd(c, 'Listy', 'obs-health-errors', {}, {'range': rng}, f'obs-health-errors range={rng} (no answer)')['dataSource']
        expect(f, f'range={rng}: the errors tile with no answer still names the window', [x['titleParams'] for x in nodata], [{'range': short}])
    for kind, name in (('Card', 'obs-errors-by-service-card'), ('Listy', 'obs-errors-by-service'), ('Segmented', 'obs-tel-view'),
                       ('Paragraph', 'obs-sec-logs-desc'), ('Col', 'obs-tab-telemetry')):
        wd(c, kind, name, out)
    return f


# ---------------------------------------------------------------------------------------------
# Components
# ---------------------------------------------------------------------------------------------

def dep(name, want, ready, image='ghcr.io/krateoplatformops/x:1.0', cond_msg=None):
    st = {'readyReplicas': ready}
    if cond_msg:
        st['conditions'] = [{'type': 'Available', 'status': 'False', 'message': cond_msg}]
    return {'metadata': {'name': name, 'namespace': 'krateo-system', 'managedFields': [{}]},
            'spec': {'replicas': want, 'template': {'spec': {'containers': [{'image': image}]}}}, 'status': st}


DEPS = {'items': [dep('snowplow', 2, 2, 'ghcr.io/krateoplatformops/snowplow:1.12.74'), dep('frontend', 1, 0, cond_msg='Deployment does not have minimum availability.'),
                  dep('core-provider', 1, 1), dep('old-thing', 0, 0)]}


def comps(c, extras=None, deps=DEPS):
    resp = {} if deps is None else {'deployments': deps}
    return gates.resolve(c.get('RESTAction', 'obs-components'), extras or {}, resp)[2]


def check_refused_is_not_zero(c, on):
    """A caller who may list none of what a tab counts gets an EMPTY list with no error from a userAccessFilter stage. That read "0 / 0" and "0 kind", a quiet platform, over something the person
    cannot see. An access answer of "no" with nothing listed is a refused read: every figure "could not be read". A "yes" (really nothing there) or no answer stays a 0."""
    f = []
    no, yes = [{'allowed': False}], [{'allowed': True}]
    empty = {'items': []}
    for label, kw, want in (('refused', {'mayListDefinitions': no}, True), ('allowed, really empty', {'mayListDefinitions': yes}, False), ('no answer', {}, False)):
        out = recon_out(on, lists=empty, crds=empty, spans=None, more=kw)[2]
        expect(f, f'reconciliation, nothing listed, {label}: failed', out['failed'], want)
        if want:
            expect(f, 'reconciliation, refused: every figure says it could not be read, none is a 0', [(s['value'], s['caption']) for s in out['stats']], [('', 'could not be read')] * len(out['stats']))
    seen = recon_out(on)[2]
    expect(f, 'reconciliation, compositions listed: a refused answer beside rows changes nothing', recon_out(on, more={'mayListDefinitions': no})[2]['failed'], seen['failed'])
    for label, kw, want in (('refused', {'mayListDeployments': no}, True), ('allowed, really empty', {'mayListDeployments': yes}, False), ('no answer', {}, False)):
        out = gates.resolve(c.get('RESTAction', 'obs-components'), {}, dict({'deployments': empty}, **kw))[2]
        expect(f, f'components, nothing listed, {label}: failed', out['failed'], want)
    return f


def check_components(c):
    f = []
    expect(f, 'the tab', static_items(c, 'Col', 'obs-tab-components'), ['obs-sec-components-desc', 'obs-components-stats', 'obs-components-main'])
    row = c.get('Row', 'obs-components-main')['spec']['widgetData']
    expect(f, 'two thirds and one third', [(i['resourceRefId'], i['size'], i['xs']) for i in row['items']],
           [('obs-components-list-card', 16, 24), ('obs-components-side', 8, 24)])
    out = comps(c)
    expect(f, 'the figures', [(s['title'], s['value'], s['tone']) for s in out['stats']],
           [('Deployments', '4', 'total'), ('Ready', '2', 'ready'), ('Not ready', '1', 'notready'), ('Scaled to zero', '1', 'scaled')])
    tpl = wd(c, 'Listy', 'obs-components-stats', out)['itemTemplate']
    cmap = wd(c, 'Listy', 'obs-components-cards', out)['itemTemplate']['color']['map']
    expect(f, 'the strip takes colour and border from the data (portal.tileDefs)', (tpl['color'], tpl.get('highlight')),
           ({'value': '{color}'}, '{highlight}'))
    expect(f, 'above 0, Not ready wears its card colour, highlighted; the rest neutral', looks(out),
           [('', False), ('', False), (cmap['notready'], True), ('', False)])
    calm = comps(c, deps={'items': [dep('snowplow', 2, 2), dep('core-provider', 1, 1)]})
    expect(f, 'every Deployment ready: Not ready at 0 neutral and plain', (calm['stats'][2]['value'],) + looks(calm)[2], ('0', '', False))
    sick = comps(c, deps={'items': [dep(f'down-{i}', 1, 0) for i in range(3)]})
    expect(f, 'Not ready at 3: red and highlighted', (sick['stats'][2]['value'],) + looks(sick)[2], ('3', 'red', True))
    expect(f, 'the donut colours the states as the cards', wd(c, 'PieChart', 'obs-components-by-state', out)['colorMap'],
           {'Ready': cmap['ready'], 'Not ready': cmap['notready'], 'Scaled to zero': cmap['scaled']})
    down = comps(c, deps=None)
    expect(f, 'a failed read: "could not be read", orange and highlighted', ({(s['value'], s['tone']) for s in down['stats']}, set(looks(down))),
           ({('', 'unread')}, {('orange', True)}))
    card = wd(c, 'Card', 'obs-components-list-card', out)
    expect(f, 'the list card', ([i['resourceRefId'] for i in card['items']], card['extraRefId']),
           (['obs-components-state-chips', 'obs-components-cards'], 'obs-components-view'))
    expect(f, '?view=table: the one table (and, with no Installer claim in this read, the unread-pins note)', items(c, 'Card', 'obs-components-list-card', comps(c, {'view': 'table'}), {'view': 'table'}),
           ['obs-components-state-chips', 'obs-components', 'obs-pins-unread'])
    cards = wd(c, 'Listy', 'obs-components-cards', out)
    expect(f, 'Not ready first; each card its state, image, replicas, reason',
           [(x['name'], x['stateLabel'], x['image'], x['foot']) for x in cards['dataSource']],
           [('frontend', 'Not ready', 'x:1.0', '0/1 ready'), ('core-provider', 'Ready', 'x:1.0', '1/1 ready'),
            ('snowplow', 'Ready', 'snowplow:1.12.74', '2/2 ready'), ('old-thing', 'Scaled to zero', 'x:1.0', '0/0 ready')])
    expect(f, 'the reason is the condition\'s message', cards['dataSource'][0]['description'], 'Deployment does not have minimum availability.')
    expect(f, 'a card opens the component', cards['itemTemplate']['navigateTo'], '/observability/components/{name}')
    expect(f, 'the chips', [(x['label'], x['count'], x['active']) for x in out['chips']],
           [('All', 4, True), ('Not ready', 1, False), ('Ready', 2, False), ('Scaled to zero', 1, False)])
    nr = comps(c, {'componentStatus': 'notready', 'q': 'f'})
    expect(f, 'a state and a search together, and the table follows', ([x['name'] for x in nr['cards']], [d['metadata']['name'] for d in nr['list']]),
           (['frontend'], ['frontend']))
    expect(f, 'routes keep both', (nr['chips'][0]['route'], 'viewChips' in nr),
           ('/observability?q=f&tab=Components', False))
    expect(f, 'the table rows follow the picked state', [r[0]['stringValue'] for r in wd(c, 'Table', 'obs-components', nr)['dataSource']], ['frontend'])
    expect(f, 'a component\'s name is a link to its page, the name encoded', [r[0].get('href') for r in wd(c, 'Table', 'obs-components', nr)['dataSource']], ['/observability/components/frontend'])
    expect(f, 'nothing matches: said', (comps(c, {'q': 'zzz'}))['emptyText'], 'No component matches "zzz".')
    # The tiles and the health tile describe the platform, not the search: a search that matches nothing leaves their numbers alone.
    zz = comps(c, {'q': 'zzz'})
    expect(f, 'a search does not change the tiles or the health tile', ([(x['title'], x['value']) for x in zz['stats']], zz['health']['value'], zz['health']['detail']),
           ([(x['title'], x['value']) for x in out['stats']], out['health']['value'], out['health']['detail']))
    nm = wd(c, 'Paragraph', 'obs-components-empty', comps(c, {'q': 'zzz'}))
    expect(f, 'nothing matches: the same line as a catalog key with its search', (nm['textKey'], nm['textParams']['q']), ('app.observability.components-empty.no-match', 'zzz'))
    expect(f, 'the side', items(c, 'Flex', 'obs-components-side', out), ['obs-components-by-state-card', 'obs-components-readiness-card'])
    # One table of the runtime (Declared, Running, Drift); the pins' tier, feature and custom values are a card of their own, not columns (ruling R13);
    # the sentence about changing versions is the card title's tooltip; a pins read that failed is said once.
    ot = c.get('Table', 'obs-components')['spec']['widgetData']
    expect(f, 'one table: the runtime columns, no pin columns', [x['valueKey'] for x in ot['columns']], ['name', 'ready', 'declared', 'running', 'drift'])
    expect(f, 'no second pins table', [n for n in ('platform-pins', 'obs-sec-pins-label', 'obs-sec-pins-desc') if any(d['metadata']['name'] == n for d in c.docs)], [])
    expect(f, 'the card title explains how versions change', c.get('Card', 'obs-components-list-card')['spec']['widgetData']['tooltipKey'], 'app.observability.pins.how-to-change')
    claim = {'spec': {'components': [{'name': 'snowplow', 'version': '1.12.74', 'tier': 'core', 'feature': 'portal'}, {'name': 'frontend', 'version': '1.8.0', 'tier': 'core', 'feature': 'portal'},
                                     {'name': 'core-provider', 'version': '0.43.2', 'tier': 'core', 'feature': 'platform'}], 'componentValues': {'frontend': {'a': 1}}}}
    withpins = gates.resolve(c.get('RESTAction', 'obs-components'), {}, {'deployments': DEPS, 'cd': {'status': {'apiVersion': 'composition.krateo.io/v1-2-3', 'resource': 'installers'}}, 'installer': claim})[2]
    expect(f, 'the table carries no pin cell', {x['valueKey'] for r in wd(c, 'Table', 'obs-components', withpins)['dataSource'] for x in r} & {'tier', 'feature', 'tuned'}, set())
    pins = wd(c, 'Listy', 'obs-components-pins', withpins)['dataSource']
    expect(f, 'the pins card lists the name with its declared version, then tier and feature from the pin, and says Custom values only where the Installer holds some; a component with no pin is not in it',
           {p['name']: (p['title'], p['pin'], p['custom'], p['customKey']) for p in pins},
           {'snowplow': ('snowplow · 1.12.74', 'core · portal', '', ''), 'frontend': ('frontend · 1.8.0', 'core · portal', 'Custom values', 'app.observability.columns.custom-values'), 'core-provider': ('core-provider · 0.43.2', 'core · platform', '', '')})
    nopin_side = items(c, 'Flex', 'obs-components-side', comps(c, {}))
    expect(f, 'no pins read: no pins card', 'obs-components-pins-card' in nopin_side, False)
    # "Declared by the Installer": the drift sentence says how many Deployments run another version than declared, only when the pins were read.
    expect(f, 'pins read: the side also holds "Declared by the Installer" and the pins card', items(c, 'Flex', 'obs-components-side', withpins),
           ['obs-components-by-state-card', 'obs-components-readiness-card', 'obs-components-declared-card', 'obs-components-pins-card'])
    dp = wd(c, 'Paragraph', 'obs-components-drift', withpins)
    expect(f, 'the drift sentence: the count of the Drift column, as one catalog message with its numbers',
           (dp['textKey'], dp['textParams']), ('app.observability.declared.drift', {'drift': withpins['driftCount'], 'total': withpins['total']}))
    expect(f, 'a drift is there to be said', withpins['driftCount'] > 0, True)
    expect(f, 'Open is drawn as a visible link beside the menu, the other verbs stay in it',
           [(a['actionId'], a.get('inline', False)) for a in c.get('Table', 'obs-components')['spec']['widgetData']['rowActions'] if a['actionId'] in ('open-component', 'restart-component')][:2],
           [('open-component', True), ('restart-component', False)])
    nopins = comps(c, {})  # no Installer claim read
    expect(f, 'pins not read: said once, and the columns dash', (nopins['pinsRead'], [x['tier'] for x in nopins['rows']]), (False, [''] * len(nopins['rows'])))
    expect(f, 'the unread sentence names what it leaves out, by its own key', wd(c, 'Paragraph', 'obs-pins-unread', nopins)['textKey'], 'app.observability.pins.unread-card')
    card = wd(c, 'Card', 'obs-components-list-card', dict(nopins, view='table'))
    expect(f, 'the unread note is one widget under the table', [x['resourceRefId'] for x in card['items'] if 'unread' in x['resourceRefId']], ['obs-pins-unread'])
    expect(f, 'replicas ready: the ones short of replicas first, then the bigger ones',
           [(x['name'], x['count'], x['percent'], x['tone']) for x in out['readiness']],
           [('frontend', '0/1', 0, 'notready'), ('snowplow', '2/2', 100, 'ready'), ('core-provider', '1/1', 100, 'ready')])
    for kind, name in (('Card', 'obs-components-by-state-card'), ('Card', 'obs-components-readiness-card'), ('Listy', 'obs-components-readiness'),
                       ('Listy', 'obs-components-state-chips'), ('Segmented', 'obs-components-view'), ('Paragraph', 'obs-sec-components-desc')):
        wd(c, kind, name, out)
    return f


# ---------------------------------------------------------------------------------------------
# Traces
# ---------------------------------------------------------------------------------------------

def spans(c, extras=None, rows=None):
    resp = {} if rows is False else {'spans': ch(traces.LIST_ROWS if rows is None else rows)}
    return gates.resolve(c.get('RESTAction', 'obs-traces'), extras or {}, resp)[2]


def check_traces(c):
    f = []
    expect(f, 'the tab', static_items(c, 'Col', 'obs-tab-traces'), ['obs-sec-traces-desc', 'obs-traces-filters', 'obs-traces-stats', 'obs-traces-main', 'obs-traces-side'])
    expect(f, 'the filter bar: service, user, the hidden note (the range is the page\'s, the status chips the card\'s)',
           static_items(c, 'Flex', 'obs-traces-filters'), ['obs-traces-service-group', 'obs-traces-user-group', 'obs-traces-hidden-note'])
    row = c.get('Row', 'obs-traces-main')['spec']['widgetData']
    expect(f, 'the list over the full width', [(i['resourceRefId'], i['size'], i['xs']) for i in row['items']],
           [('obs-traces-list-card', 24, 24)])
    out = spans(c)
    expect(f, 'the figures', [(s['title'], s['value'], s['caption'], s['tone']) for s in out['stats']],
           [('Errors', '1', 'spans that failed', 'error'),
            ('Services', '2', 'most: agentgateway', 'services'), ('Users', '2', 'who made AI calls', 'users')])
    trace_cells = {x['valueKey']: x for x in wd(c, 'Table', 'obs-traces', out)['dataSource'][0]}
    expect(f, 'the trace id is a link to the trace, the id encoded', (trace_cells['trace'].get('href'), trace_cells['traceId']['stringValue']), ('/observability/traces/' + trace_cells['traceId']['stringValue'], trace_cells['traceId']['stringValue']))
    tpl = wd(c, 'Listy', 'obs-traces-stats', out)['itemTemplate']
    cmap = wd(c, 'Listy', 'obs-traces-cards', out)['itemTemplate']['color']['map']
    expect(f, 'the strip takes colour and border from the data (portal.tileDefs)', (tpl['color'], tpl.get('highlight')),
           ({'value': '{color}'}, '{highlight}'))
    expect(f, 'above 0, Errors wears the Error cards\' colour, highlighted; the rest neutral', looks(out),
           [(cmap['Error'], True), ('', False), ('', False)])
    clean = spans(c, rows=[r for r in traces.LIST_ROWS if r['status'] != 'Error'])
    expect(f, 'no error span: Errors at 0 neutral and plain, never red', (clean['stats'][0]['value'],) + looks(clean)[0], ('0', '', False))
    errs = [dict(r, status='Error') for r in traces.LIST_ROWS[:3]]
    three = spans(c, rows=errs)
    expect(f, 'Errors at 3: red and highlighted', (three['stats'][0]['value'],) + looks(three)[0], ('3', 'red', True))
    expect(f, 'the donut colours the statuses as the cards', wd(c, 'PieChart', 'obs-traces-by-status', out)['colorMap'],
           {'Error': cmap['Error'], 'OK': cmap['Ok'], 'Unset': cmap['Unset']})
    down = spans(c, rows=False)
    expect(f, 'a failed read', ({(s['value'], s['caption'], s['tone']) for s in down['stats']}, items(c, 'Card', 'obs-traces-list-card', down)),
           ({('', 'could not be read', 'unread')}, ['obs-traces-unavailable']))
    expect(f, 'a failed read: orange and highlighted', set(looks(down)), {('orange', True)})
    bad = spans(c, {'traceUser': "x' OR 1=1"}, rows=[])
    expect(f, 'a refused filter: said, not counted', (bad['stats'][0]['caption'], wd(c, 'Paragraph', 'obs-traces-empty', bad)['text']),
           ('a filter was refused', 'The user filter holds a character it may not, so no span was read.'))
    card = wd(c, 'Card', 'obs-traces-list-card', out)
    expect(f, 'the list card: the status chips, then the cards',
           ([i['resourceRefId'] for i in card['items']], card['extraRefId'], card['title']),
           (['obs-traces-status-chips', 'obs-traces-cards'], 'obs-traces-view', 'Spans'))
    expect(f, '?view=table: the span table', items(c, 'Card', 'obs-traces-list-card', spans(c, {'view': 'table'}), {'view': 'table'}),
           ['obs-traces-status-chips', 'obs-traces'])
    cards = wd(c, 'Listy', 'obs-traces-cards', out)
    first = cards['dataSource'][3]
    expect(f, 'a span card', (first['span'], first['stateLabel'], first['tone'], first['service'], first['foot'], first['description']),
           ('GET /call restactions/obs-log-stream', 'Error', 'Error', 'snowplow', '{moment:2026-11-08T20:50:12Z} · 1.94 s',
            'User cyberjoker · trace 2a88…c3f0'))
    expect(f, 'a card opens the trace', cards['itemTemplate']['navigateTo'], '/observability/traces/{traceId}')
    expect(f, 'the side', items(c, 'Row', 'obs-traces-side', out), ['obs-traces-by-status-card', 'obs-traces-by-service-card', 'obs-traces-slowest-card'])
    expect(f, 'by service: a row sets the Service filter', [(s['name'], s['count'], s['tone'], s['route']) for s in out['byService']],
           [('agentgateway', '3', 'ok', '/observability?range=24h&traceService=agentgateway&tab=Traces'),
            ('snowplow', '3 · 1 in error', 'bad', '/observability?range=24h&traceService=snowplow&tab=Traces')])
    expect(f, 'the slowest, each opening its trace', [(s['count'], s['route'].split('/')[-1][:4]) for s in out['slowest']][:2],
           [('11.2 s', '71b5'), ('5.81 s', '4f1c')])
    q = spans(c, {'q': ' CYBERJOKER '})
    expect(f, 'the search: over user, and the figures follow', ([r['traceId'][:4] for r in q['rows']], q['stats'][0]['caption'], q['stats'][0]['value']),
           (['2a88'], 'spans that failed', '1'))
    expect(f, 'the routes keep it', ('viewChips' in q, q['byService'][0]['route']),
           (False, '/observability?range=24h&traceService=snowplow&q=CYBERJOKER&tab=Traces'))
    st = wd(c, 'Listy', 'obs-traces-status-chips', spans(c, {'q': 'x', 'view': 'table'}), {'q': 'x', 'view': 'table'})['dataSource']
    expect(f, 'the status chips keep the search and the view', st[1]['route'], '/observability?range=24h&traceStatus=Error&q=x&view=table&tab=Traces')
    none = spans(c, {'q': 'zzz'})
    expect(f, 'nothing matches: said', wd(c, 'Paragraph', 'obs-traces-empty', none)['text'], 'No span matches "zzz".')
    many = [dict(traces.LIST_ROWS[0], trace_id=f'{i:032x}') for i in range(30)]
    big = spans(c, rows=many)
    expect(f, 'more than 24', (len(big['cards']), items(c, 'Card', 'obs-traces-list-card', big)[-1], (lambda w: (w['textKey'], w['textParams']))(wd(c, 'Paragraph', 'obs-traces-more', big))),
           (24, 'obs-traces-more', ('app.observability.more.all', {'cap': 24, 'total': 30})))
    for kind, name in (('Card', 'obs-traces-by-status-card'), ('Card', 'obs-traces-by-service-card'), ('Card', 'obs-traces-slowest-card'),
                       ('Listy', 'obs-traces-by-service'), ('Listy', 'obs-traces-slowest'), ('Segmented', 'obs-traces-view')):
        wd(c, kind, name, out)
    return f


# ---------------------------------------------------------------------------------------------
# State tiles: a figure that counts a state opens the list filtered to it
# ---------------------------------------------------------------------------------------------

def check_recon_paused(on):
    """A paused composition (visual audit CMP-9): Paused, as on /compositions; never overdue, since
    Krateo is not reconciling it on purpose; named apart in the bars ("1 paused"), neutral; never
    one that needs attention (decided 2026-11-25), in the count, the figure or the chip."""
    f = []
    paused = comp('Portal', 'krateo-system', 'held', '2026-09-01T10:00:00Z',
                  [cond('Ready', 'True', 'ReconcilePaused'), cond('Synced', 'False', 'ReconcilePaused')])
    lists = {FW: LISTS[FW], PT: {'items': LISTS[PT]['items'] + [paused]}}
    _, _, out = recon_out(on, lists=lists)
    row = next(r for r in out['table'] if r['name'] == 'held')
    expect(f, 'Paused, and not overdue although it has no reconcile in the window', (row['state'], row['overdue']), ('Paused', False))
    expect(f, 'the overdue count leaves it out', out['counts']['overdue'], 2)
    kinds = wd(on, 'Listy', 'obs-by-kind-list', out)['dataSource']
    expect(f, 'by kind: named apart, neutral', [(k['name'], k['count'] + ' · ' + k['note'], k['tone']) for k in kinds if k['name'] == 'Portal'],
           [('Portal', '2 · 1 paused', 'ok')])
    expect(f, 'not one that needs attention: the count, the figure and its caption are as without it',
           (out['counts']['attention'], out['counts']['paused'], [(s['value'], s['caption']) for s in out['stats'] if s['title'] == 'Needs attention']),
           (3, 1, [('3', '1 NotReady · 1 Degraded · 1 Drift')]))
    _, _, att = recon_out(on, {'status': 'attention'}, lists=lists)
    expect(f, 'the Needs attention chip does not hold it', 'held' in [r['name'] for r in att['table']], False)
    only = {FW: {'items': []}, PT: {'items': [paused]}}
    _, _, out = recon_out(on, {'status': 'attention'}, lists=only)
    expect(f, 'paused only: Needs attention 0, Paused 1, the chip empty and said calmly',
           (out['counts']['attention'], out['counts']['paused'], out['matched'], out['emptyText'],
            [s['caption'] for s in out['stats'] if s['title'] == 'Needs attention']),
           (0, 1, 0, 'No composition needs attention. 1 paused composition is under the Paused chip.',
            ['nothing NotReady, degraded or drifted']))
    expect(f, 'paused only: the Paused chip is there to point to', [(c['label'], c['count']) for c in out['chips'] if c['key'] == 'paused'], [('Paused', 1)])
    held2 = comp('Portal', 'krateo-system', 'held-2', '2026-09-01T10:00:00Z',
                 [cond('Ready', 'True', 'ReconcileGracefullyPaused'), cond('Synced', 'True', 'ReconcileSuccess')])
    _, _, out = recon_out(on, {'status': 'attention'}, lists={FW: {'items': []}, PT: {'items': [paused, held2]}})
    expect(f, 'two paused: counted in the empty text', out['emptyText'], 'No composition needs attention. 2 paused compositions are under the Paused chip.')
    fine = comp('Portal', 'krateo-system', 'fine', '2026-09-01T10:00:00Z',
                [cond('Ready', 'True', 'Available'), cond('Synced', 'True', 'ReconcileSuccess')])
    _, _, out = recon_out(on, {'status': 'attention'}, lists={FW: {'items': []}, PT: {'items': [fine]}})
    expect(f, 'none paused, none needing attention: the sentence alone', out['emptyText'], 'No composition needs attention.')
    return f


def check_state_tiles(c, on):
    """A state tile's route is its state chip's, the other page params kept (q, view, range); a total,
    a metric and a failed read have route "" (a plain tile); every figures Listy wires navigateTo."""
    f = []
    kx = {'q': 'FireworksApp', 'view': 'table', 'range': '6h'}
    for chart, name, out in ((on, 'obs-recon-stats', recon_out(on, kx)[2]), (c, 'obs-tel-stats', digest(c, kx)),
                             (c, 'obs-components-stats', comps(c, kx)), (c, 'obs-traces-stats', spans(c, kx))):
        expect(f, f'{name}: a tile navigates to its route', wd(chart, 'Listy', name, out)['itemTemplate'].get('navigateTo'), '{route}')
    # Reconciliation (?status=)
    out = recon_out(on, kx)[2]
    chips = {k['key']: k['route'] for k in out['chips']}
    expect(f, 'Reconciliation: each state tile opens its chip, q, view and range kept',
           [(s['title'], s['route']) for s in out['stats']],
           [('Compositions', ''), ('Healthy', chips['healthy']), ('Needs attention', chips['attention']),
            ('Pending', chips['pending']), ('Reconcile overdue', chips['overdue'])])
    expect(f, 'Reconciliation: the route keeps the other params', chips['attention'],
           '/observability?range=6h&status=attention&q=FireworksApp&view=table&tab=Reconciliation')
    sel = recon_out(on, dict(kx, status='healthy'))[2]
    expect(f, 'Reconciliation: no toggle, the active state still routes to itself', sel['stats'][1]['route'], chips['healthy'])
    for label, kw in (('ClickHouse down', {'ch_down': True}), ('no reconcile span', {'spans': []})):
        o = recon_out(on, kx, **kw)[2]
        expect(f, f'Reconciliation, {label}: overdue is a plain tile', (o['stats'][4]['value'], o['stats'][4]['route']), ('', ''))
    off = recon_out(c, kx, spans=None)[2]
    expect(f, 'Reconciliation without tracing: the same routes', [s['route'] for s in off['stats']],
           ['', chips['healthy'], chips['attention'], chips['pending']])
    bad = recon_out(on, kx, crds={'__status__': {'kind': 'Status', 'code': 403, 'message': 'forbidden'}}, lists={})[2]
    expect(f, 'Reconciliation, a failed read: no tile routes', {s['route'] for s in bad['stats']}, {''})
    # Telemetry: metrics of an error-only tab, none clickable
    expect(f, 'Telemetry: every tile is a metric', [s['route'] for s in digest(c, kx)['stats']], [''] * 2)
    expect(f, 'Telemetry, a failed read: no tile routes', {s['route'] for s in digest(c, kx, rows=None, tot=None)['stats']}, {''})
    # Components (?componentStatus=)
    kc = dict(kx, q='x')
    out = comps(c, kc)
    chips = {k['key']: k['route'] for k in out['chips']}
    expect(f, 'Components: each state tile opens its chip, q, view and range kept',
           [(s['title'], s['route']) for s in out['stats']],
           [('Deployments', ''), ('Ready', chips['ready']), ('Not ready', chips['notready']), ('Scaled to zero', chips['scaled'])])
    expect(f, 'Components: the route keeps the other params', chips['notready'],
           '/observability?range=6h&componentStatus=notready&q=x&view=table&tab=Components')
    expect(f, 'Components, a failed read: no tile routes', {s['route'] for s in comps(c, kc, deps=None)['stats']}, {''})
    # Traces (?traceStatus=): Errors is the Error chip; spans, services, users are metrics
    st = wd(c, 'Listy', 'obs-traces-status-chips', spans(c, kx), kx)['dataSource']
    expect(f, 'Traces: Errors opens the Error chip, q, view and range kept; the rest are metrics',
           [(s['title'], s['route']) for s in spans(c, kx)['stats']],
           [('Errors', st[1]['route']), ('Services', ''), ('Users', '')])
    expect(f, 'Traces: the Error chip', (st[1]['label'], st[1]['route']), ('Error', '/observability?range=6h&traceStatus=Error&q=FireworksApp&view=table&tab=Traces'))
    expect(f, 'Traces, a failed read: no tile routes', {s['route'] for s in spans(c, kx, rows=False)['stats']}, {''})
    expect(f, 'Traces, a refused filter: no tile routes', {s['route'] for s in spans(c, dict(kx, traceUser="x' OR 1=1"), rows=[])['stats']}, {''})
    return f


def check_view_switches(c):
    """Summary | Full list is the Segmented the other pages have, on each of the four tabs: it writes ?view, Summary the default, and every page
    key is declared (the cache guard); the card mounts it as its extra, and the RESTActions no longer build routes for it."""
    f = []
    keys = ['projects', 'range', 'tab', 'serviceName', 'limit', 'traceService', 'traceUser', 'traceStatus', 'latencyBy', 'status', 'componentStatus', 'q', 'view']
    for k, card in (('recon', 'obs-recon-list-card'), ('tel', 'obs-errors-card'), ('components', 'obs-components-list-card'), ('traces', 'obs-traces-list-card')):
        seg = c.get('Segmented', f'obs-{k}-view')['spec']
        w = seg['widgetData']
        expect(f, f'{k}: writes ?view, Summary is the default', (w['queryParam'], w['defaultValue'], [(o['value'], o['labelKey']) for o in w['options']]),
               ('view', 'summary', [('summary', 'app.observability.view.summary'), ('table', 'app.observability.view.full-list')]))
        expect(f, f'{k}: declares every page key', seg['keyExtras'], keys)
        cw = c.get('Card', card)['spec']['widgetData']
        expect(f, f'{k}: the card mounts it as its extra', (cw['extraRefId'], 'segmenteds' in cw['allowedResources'],
                                                          [(r['name'], r['resource']) for r in c.get('Card', card)['spec']['resourcesRefs']['items'] if r['id'] == f'obs-{k}-view']),
               (f'obs-{k}-view', True, [(f'obs-{k}-view', 'segmenteds')]))
    return f


def check_version_verdicts(c, on):
    """Declared against running, compared AS VERSIONS: older, newer, in sync or unknown (a tag that is not a version has no order, so it is never
    "older"). Only the older ones are counted in "N of M run an older version than declared" and only they get the stalled-rollout sentence; a newer
    one is a Drift tag with the plain readiness sentence, and with only newer ones the Declared card says the neutral how-to-change sentence."""
    f = []

    def run(pairs):
        names = [f'c{i}' for i in range(len(pairs))]
        claim = {'spec': {'components': [{'name': n, 'version': d, 'tier': 'core', 'feature': 'portal'} for n, (d, _) in zip(names, pairs)]}}
        deps = {'items': [dep(n, 1, 1, f'ghcr.io/x/{n}:{r}' if not r.startswith('sha256:') else f'ghcr.io/x/{n}@{r}') for n, (_, r) in zip(names, pairs)]}
        cd = {'status': {'apiVersion': 'composition.krateo.io/v1-2-3', 'resource': 'installers'}}
        out = gates.resolve(c.get('RESTAction', 'obs-components'), {}, {'deployments': deps, 'cd': cd, 'installer': claim})[2]
        return out, {r['name']: r['drift'] for r in out['rows']}
    cases = [('0.22.0', '0.22.3', 'newer'), ('0.22.3', '0.22.0', 'older'), ('1.8.0', '1.8.0', 'sync'), ('v1.8.0', '1.8.0', 'sync'),
             ('1.9.0', '1.10.0', 'newer'), ('1.10.0', '1.9.0', 'older'),       # the trap of comparing as text: "1.10.0" < "1.9.0" there
             ('1.8.0', '1.8.0-rc.1', 'older'), ('1.8.0-rc.1', '1.8.0', 'newer'), ('1.8.0-rc.2', '1.8.0-rc.10', 'newer'), ('1.8.0-alpha', '1.8.0-1', 'older'), ('1.8.0-1', '1.8.0-alpha', 'newer'),   # a number sorts before a word
             ('1.8.0', '1.8.0+build5', 'sync'), ('1.8', '1.8.0', 'sync'),
             ('1.8.0', 'latest', 'unknown'), ('latest', '1.8.0', 'unknown'), ('1.8.0', 'sha256:abc', 'unknown'), ('1.8.0', 'main', 'unknown'), ('latest', 'latest', 'sync')]
    out, got = run([(d, r) for d, r, _ in cases])
    for i, (d, r, want) in enumerate(cases):
        expect(f, f'declared {d!r}, running {r!r}', out['rows'][[x['name'] for x in out['rows']].index(f'c{i}')]['drift'], want if not r.startswith('sha256:') else 'unknown')
    # the counts and the sentences
    older_n = sum(1 for _, _, w in cases if w == 'older')
    expect(f, 'the drift count is the older ones only', (out['driftCount'], out['newerCount']), (older_n, sum(1 for _, _, w in cases if w == 'newer')))
    o = wd(c, 'Paragraph', 'obs-components-drift', out)
    expect(f, 'with older ones: the drift sentence with their number', (o['textKey'], o['textParams']['drift']), ('app.observability.declared.drift', older_n))
    only_newer, _ = run([('1.8.0', '1.8.1'), ('0.1.0', '0.1.0')])
    o = wd(c, 'Paragraph', 'obs-components-drift', only_newer)
    expect(f, 'only newer ones: neither "older" nor "every component runs the declared version", the neutral sentence', o['textKey'], 'app.observability.pins.how-to-change')
    same, _ = run([('1.8.0', '1.8.0')])
    expect(f, 'all equal: every component runs the declared version', wd(c, 'Paragraph', 'obs-components-drift', same)['textKey'], 'app.observability.declared.in-sync')
    unk, _ = run([('1.8.0', 'latest')])
    expect(f, 'unknown is not older: no drift sentence', (unk['driftCount'], wd(c, 'Paragraph', 'obs-components-drift', unk)['textKey']), (0, 'app.observability.declared.in-sync'))
    # the cards: the stalled-rollout sentence only for older
    two, _ = run([('0.22.0', '0.22.3'), ('0.22.3', '0.22.0')])
    cards = {x['name']: x for x in two['cards']}
    expect(f, 'older: the rollout sentence; newer: the readiness one', (cards['c1']['descriptionKey'], cards['c0']['descriptionKey']),
           ('app.observability.components-card.drift', 'app.observability.components-card.ready'))
    # the Drift column: older and newer are both the orange Drift tag
    tbl = wd(c, 'Table', 'obs-components', two)
    cells = {r[0]['stringValue']: {x['valueKey']: x for x in r} for r in tbl['dataSource']}
    expect(f, 'older and newer: the orange Drift tag', (cells['c0']['drift']['color'], cells['c1']['drift']['color'], cells['c0']['drift']['stringValue']), ('orange', 'orange', 'Drift'))
    # a row with no declared version shows only the rest, one with it shows it first
    claim = {'spec': {'components': [{'name': 'a', 'version': '2.0.0', 'tier': 'core', 'feature': 'portal'}, {'name': 'b', 'tier': 'extra', 'feature': 'observability'}]}}
    cd = {'status': {'apiVersion': 'composition.krateo.io/v1-2-3', 'resource': 'installers'}}
    o2 = gates.resolve(c.get('RESTAction', 'obs-components'), {}, {'deployments': {'items': [dep('a', 1, 1), dep('b', 1, 1)]}, 'cd': cd, 'installer': claim})[2]
    expect(f, 'the pins card: the name with its declared version; none declared, the name alone', {p['name']: (p['title'], p['pin']) for p in wd(c, 'Listy', 'obs-components-pins', o2)['dataSource']},
           {'a': ('a · 2.0.0', 'core · portal'), 'b': ('b', 'extra · observability')})
    return f


def check_health_strip_and_drift(c, on):
    """The health strip's four tiles read `health` from the RESTActions the page already calls, and the Components list shows
    Declared vs Running with a Drift verdict (pin matched by name; no pin or no tag is unknown, never in sync)."""
    f = []
    expect(f, 'the strip: four tiles, a quarter each', [(i['resourceRefId'], i['size']) for i in c.get('Row', 'obs-health-strip')['spec']['widgetData']['items']],
           [('obs-health-components', 6), ('obs-health-compositions', 6), ('obs-health-errors', 6), ('obs-health-availability', 6)])
    pins = {'spec': {'components': [{'name': 'snowplow', 'version': '1.12.74'}, {'name': 'frontend', 'version': 'v1.8.0'}, {'name': 'core-provider', 'version': '0.43.2'}]}}
    deps = {'items': [dep('snowplow', 2, 2, 'ghcr.io/krateoplatformops/snowplow:v1.12.74'), dep('frontend', 1, 0, 'ghcr.io/krateoplatformops/frontend:1.8.1'),
                      dep('core-provider', 1, 1, 'ghcr.io/krateoplatformops/core-provider@sha256:abc'), dep('chart-inspector', 1, 1, 'ghcr.io/krateoplatformops/ci:0.6.0')]}
    # the claim is found through its CompositionDefinition (the served version changes with every installer release): `cd` names it, `installer` is read there
    cd = {'status': {'apiVersion': 'composition.krateo.io/v1-2-3', 'resource': 'installers'}}
    out = gates.resolve(c.get('RESTAction', 'obs-components'), {}, {'deployments': deps, 'cd': cd, 'installer': pins})[2]
    expect(f, 'drift verdicts: in sync (v stripped), running newer than declared, no tag (digest), no pin',
           {r['name']: (r['declared'], r['running'], r['drift']) for r in out['rows']},
           {'frontend': ('1.8.0', '1.8.1', 'newer'), 'snowplow': ('1.12.74', '1.12.74', 'sync'),
            'core-provider': ('0.43.2', '', 'unknown'), 'chart-inspector': ('', '0.6.0', 'unknown')})
    h = out['health']
    expect(f, 'components tile: ready of the running, red when one is not', (h['value'], h['detail'], h['color'], h['highlight'], h['route']),
           ('3 / 4', 'frontend is not ready', 'red', True, '/observability?componentStatus=notready&tab=Components'))
    tbl = wd(c, 'Table', 'obs-components', out)
    expect(f, 'the table has Declared, Running and Drift columns', [col['valueKey'] for col in tbl['columns']][:5], ['name', 'ready', 'declared', 'running', 'drift'])
    cells = {r[0]['stringValue']: {x['valueKey']: x for x in r} for r in tbl['dataSource']}
    expect(f, 'a newer or older version is an orange Drift tag, in sync a green one, unknown a dash',
           (cells['frontend']['drift']['color'], cells['snowplow']['drift']['color'], cells['chart-inspector']['drift']['stringValue']), ('orange', 'green', '—'))
    expect(f, 'the link: the first row action is Open, navigating to the component', (tbl['rowActions'][0]['actionId'], tbl['actions']['navigate'][0]['path']),
           ('open-component', '/observability/components/${name}'))
    ok = gates.resolve(c.get('RESTAction', 'obs-components'), {}, {'deployments': {'items': [dep('a', 1, 1)]}})[2]['health']
    expect(f, 'all ready: neutral and plain', (ok['value'], ok['color'], ok['highlight']), ('1 / 1', '', False))
    bad = gates.resolve(c.get('RESTAction', 'obs-components'), {}, {})[2]['health']
    expect(f, 'unread components: orange, never 0 / 0', (bad['value'], bad['color'], bad['highlight']), ('', 'orange', True))
    r = recon_out(on, extras={'tab': 'Telemetry'})[2]['health']
    expect(f, 'compositions tile: NotReady of all, opening that state', (r['value'], r['route'], r['color']), ('1', '/observability?status=failed&tab=Reconciliation', 'red'))
    rb = recon_out(on, crds={'__status__': {'kind': 'Status', 'code': 403, 'message': 'forbidden'}}, lists={})[2]['health']
    expect(f, 'unread compositions: orange, no figure', (rb['value'], rb['color']), ('', 'orange'))
    e = gates.resolve(c.get('RESTAction', 'obs-error-log-digest'), {'range': '1h'}, {'digest': ch([{'service': 'snowplow', 'msg': 'x', 'occurrences': '9', 'last_ts': '2026-11-10T13:00:00Z', 'total': '9', 'distinct_problems': '1'}])})[2]['health']
    expect(f, 'errors tile: the count in the window, the top service, red', (e['value'], e['titleParams'], e['detailParams'], e['color']), ('9', {'range': '1 h'}, {'service': 'snowplow'}, 'red'))
    z = gates.resolve(c.get('RESTAction', 'obs-error-log-digest'), {}, {'digest': ch([])})[2]['health']
    expect(f, 'no errors: neutral', (z['value'], z['color'], z['highlight']), ('0', '', False))
    eb = gates.resolve(c.get('RESTAction', 'obs-error-log-digest'), {}, {})[2]['health']
    expect(f, 'unread errors: orange, never 0', (eb['value'], eb['color']), ('', 'orange'))
    for t in ('components', 'compositions', 'errors', 'availability'):
        tpl = c.get('Listy', f'obs-health-{t}')['spec']['widgetData']['itemTemplate']
        expect(f, f'{t} tile is a statistic that navigates and colours from its data', (tpl['rowVariant'], tpl['navigateTo'], tpl['color']), ('statistic', '{route}', {'value': '{color}'}))

    return f


def check_surface_states(c, docs):
    """A failed or missing read on the SLOs tab, the component page and the trace page says what happened, by class (never the backend's
    words), with Retry (that surface's own RESTAction), a way back, Incidents and Ask Agentiko; a healthy read says nothing."""
    f = []
    # SLOs
    ok = {'avail': ch([{'sli_service': 'snowplow', 'availability': '0.9999', 'calls': '10', 'sli_errors': '0'}]), 'apiLat': ch([])}
    _, _, healthy = gates.resolve(c.get('RESTAction', 'obs-slo'), {'range': '1h'}, ok)
    expect(f, 'slos: a healthy read says nothing', (healthy['failed'], healthy['state'], items(c, 'Flex', 'obs-slos-state', healthy)), (False, '', []))
    denied = {'avail': {'__status__': {'kind': 'Status', 'code': 403, 'message': 'forbidden'}}, 'apiLat': ch([])}
    _, _, bad = gates.resolve(c.get('RESTAction', 'obs-slo'), {'range': '1h'}, denied)
    expect(f, 'slos: a refused read', (bad['failed'], bad['state'], items(c, 'Flex', 'obs-slos-state', bad)), (True, 'failed-denied', ['obs-slos-unavailable', 'obs-state-actions-slos']))
    expect(f, 'slos: the Result names the cause by key, as a warning', (wd(c, 'Result', 'obs-slos-unavailable', bad)['subTitleKey'], wd(c, 'Result', 'obs-slos-unavailable', bad)['status']),
           ('app.observability.slos-state.denied', 'warning'))
    expect(f, 'slos: the tab opens with the state', static_items(c, 'Col', 'obs-tab-slos')[0], 'obs-slos-state')
    # the component page
    dep_ok = {'name': 'snowplow', 'dep': dep('snowplow', 1, 1), 'pods': {'items': []}, 'events': {'items': []}}
    _, _, found = gates.resolve(c.get('RESTAction', 'component-detail'), {'name': 'snowplow'}, dep_ok)
    expect(f, 'component: found says nothing, the page is the page', (found['state'], items(c, 'Flex', 'page-component-detail', found, {'name': 'snowplow'})),
           ('', ['component-detail-page-header', 'component-detail-actions', 'component-detail-grid']))
    # the header's subtitle names the creation time only when it is known: never a "?" beside "created"
    for created, want in (('2026-11-01T09:00:00Z', 'created {ago:2026-11-01T09:00:00Z}'), ('', None)):
        dd = dep('snowplow', 1, 1)
        if created:
            dd['metadata']['creationTimestamp'] = created
        _, _, dc = gates.resolve(c.get('RESTAction', 'component-detail'), {'name': 'snowplow'}, {'name': 'snowplow', 'dep': dd, 'pods': {'items': []}, 'events': {'items': []}})
        sub = wd(c, 'PageHeader', 'component-detail-page-header', dc, {'name': 'snowplow'})['subtitle']
        expect(f, f'component header subtitle (created {created or "unknown"})', (sub.startswith('Deployment · '), ('created' in sub, '?' in sub) if want is None else sub.endswith(want)),
               (True, (False, False) if want is None else True))
        hd = wd(c, 'PageHeader', 'component-detail-page-header', dc, {'name': 'snowplow'})
        expect(f, f'component header subtitle key (created {created or "unknown"})', (hd['subtitleKey'], sorted(hd['subtitleParams'])),
               ('app.observability.component.subtitle', ['created', 'namespace']) if created else ('app.observability.component.subtitle-no-created', ['namespace']))
    _, _, gone = gates.resolve(c.get('RESTAction', 'component-detail'), {'name': 'nope'}, {'dep': {}, 'pods': {'items': []}, 'events': {'items': []}})
    expect(f, 'component: a Deployment that does not exist', (gone['state'], items(c, 'Flex', 'page-component-detail', gone, {'name': 'nope'}),
                                                             wd(c, 'Result', 'obs-component-missing', gone)['title'], wd(c, 'Result', 'obs-component-missing', gone)['status']),
           ('missing', ['obs-component-missing', 'obs-state-actions-component'], "This component doesn’t exist", 'info'))
    _, _, nf = gates.resolve(c.get('RESTAction', 'component-detail'), {'name': 'nope'}, {'dep': {'__status__': {'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'message': 'deployments.apps "nope" not found'}}, 'pods': {'items': []}, 'events': {'items': []}})
    expect(f, 'component: the apiserver answering 404 is a Deployment that does not exist, not a failed read', nf['state'], 'missing')
    _, _, nope = gates.resolve(c.get('RESTAction', 'component-detail'), {'name': 'snowplow'}, {'dep': {'__status__': {'kind': 'Status', 'code': 503, 'message': 'x'}}, 'pods': {'items': []}, 'events': {'items': []}})
    expect(f, 'component: a read that failed', (nope['state'], wd(c, 'Result', 'obs-component-unavailable', nope)['titleKey']), ('failed-unreachable', 'app.observability.component-state.title'))
    # the trace page
    tid = '4f1c' + '0' * 28
    _, _, good = gates.resolve(c.get('RESTAction', 'obs-trace-detail'), {'traceId': tid}, {'spans': ch(traces.LIST_ROWS[:1] and [{'start_us': '1', 'span_id': 'a', 'parent_id': '', 'svc': 'x', 'span': 's', 'dur_ns': '1', 'status': 'Ok', 'http': '', 'sub': '', 'msg': ''}])})
    expect(f, 'trace: a trace with spans says nothing', good['state'], '')
    _, _, none = gates.resolve(c.get('RESTAction', 'obs-trace-detail'), {'traceId': tid}, {'spans': ch([])})
    _, _, badid = gates.resolve(c.get('RESTAction', 'obs-trace-detail'), {'traceId': 'not-a-trace'}, {})
    _, _, down = gates.resolve(c.get('RESTAction', 'obs-trace-detail'), {'traceId': tid}, {'spans': {'__status__': {'kind': 'Status', 'code': 503, 'message': 'x'}}})
    expect(f, 'trace: no span, not an id, a failed read', (none['state'], badid['state'], down['state']), ('missing', 'invalid', 'failed-unreachable'))
    expect(f, 'trace: the page shows the state instead of the grid', (items(c, 'Flex', 'page-trace-detail', none, {'traceId': tid}), items(c, 'Flex', 'page-trace-detail', badid, {'traceId': 'x'}), items(c, 'Flex', 'page-trace-detail', down, {'traceId': tid})), (['obs-trace-missing', 'obs-state-actions-trace'], ['obs-trace-invalid', 'obs-state-actions-trace'], ['obs-trace-unavailable', 'obs-state-actions-trace']))
    # the actions rows
    sec = c.get('Button', 'observability-ask-agentiko-secondary')['spec']['widgetData']
    expect(f, 'the outlined Ask Agentiko of a box carries the short label, so it fits beside Retry on a phone', (sec['label'], sec['labelKey'], sec['type']), ('Ask Agentiko →', 'app.observability.ask-agentiko.label', 'default'))
    expect(f, 'slos actions', static_items(c, 'Flex', 'obs-state-actions-slos'), ['obs-state-retry-slos', 'obs-state-incidents-slos', 'observability-ask-agentiko-secondary'])
    expect(f, 'component actions', static_items(c, 'Flex', 'obs-state-actions-component'), ['obs-state-retry-component', 'obs-state-incidents-component', 'component-detail-ask-agentiko'])
    expect(f, 'trace actions', static_items(c, 'Flex', 'obs-state-actions-trace'), ['obs-state-retry-trace', 'obs-state-incidents-trace', 'trace-detail-ask-agentiko'])
    for k, ra in (('slos', 'obs-slo'), ('component', 'component-detail'), ('trace', 'obs-trace-detail')):
        rb = c.get('Button', f'obs-state-retry-{k}')['spec']
        expect(f, f'retry on {k} re-reads {ra}', (rb['apiRef']['name'], rb['resourcesRefs']['items'][0]['name'], rb['resourcesRefs']['items'][0]['verb']), (ra, ra, 'GET'))
    # the telemetry docs link only when the install names one
    expect(f, 'no docs link without telemetryDocsUrl', [i for i in static_actions(c, 'telemetry') if i == 'obs-state-docs'], [])
    expect(f, 'docs link on Telemetry and Traces when set', [(t, 'obs-state-docs' in static_actions(docs, t)) for t in ('telemetry', 'traces', 'reconciliation')],
           [('telemetry', True), ('traces', True), ('reconciliation', False)])
    expect(f, 'the docs link is the installer\'s value', docs.get('Button', 'obs-state-docs')['spec']['widgetData']['actions']['navigate'][0]['path'], 'https://docs.example/telemetry')
    # The fourth tile tells "nothing to count" from "could not be read": a platform without traces has no samples, a failed read could not be read.
    none = gates.resolve(c.get('RESTAction', 'obs-slo'), {'range': '1h'}, dict({k: ch([]) for k in ('avail', 'apiLat', 'uiLat', 'fetch', 'burn', 'avail30', 'burn1h')}))[2]['health']
    expect(f, 'availability, no samples: said as no data, not as unread', (none['value'], none['detail'], none['detailKey'], none['color'], none['highlight']),
           ('—', 'no samples in this window', 'app.observability.health.availability-none', '', False))
    broke = gates.resolve(c.get('RESTAction', 'obs-slo'), {'range': '1h'}, dict({k: ch([]) for k in ('apiLat', 'uiLat', 'fetch', 'burn', 'avail30', 'burn1h')}, avail={'__status__': {'kind': 'Status', 'code': 503, 'message': 'unavailable'}}))[2]['health']
    expect(f, 'availability, read failed: could not be read, orange', (broke['value'], broke['detailKey'], broke['color'], broke['highlight']),
           ('—', 'app.observability.health.unread', 'orange', True))
    hs = c.get('Row', 'obs-health-strip')['spec']['widgetData']['items']
    expect(f, 'the four health tiles are two per row on a phone, four on a wide screen', {(i['xs'], i['lg']) for i in hs}, {(12, 6)})
    # A health tile whose RESTAction gave nothing at all is still a tile, with its title and "could not be read", never a loose empty drawing.
    for name, title in (('obs-health-components', 'Components ready'), ('obs-health-compositions', 'Compositions not ready'),
                        ('obs-health-availability', 'API availability'), ('obs-health-errors', 'Error lines in the logs · 24 h')):
        ds = wd(c, 'Listy', name, {}, {}, f'{name} (no answer)')['dataSource']
        expect(f, f'{name}: no answer still draws its tile', [(x['title'], x['value'], x['detail'], x['detailKey'], x['color']) for x in ds],
               [(title, '—', 'could not be read', 'app.observability.health.unread', 'orange')])
    return f


def check_row_menu_access(c):
    """OBS-1: Restart and Scale are in each row's menu, drawn DISABLED with a reason where the caller may not patch the Deployment
    (an access review as the caller, failing closed), and scale-to-zero asks for the name. The detail page follows the same review."""
    f = []
    deps = {'items': [dep('snowplow', 2, 2), dep('frontend', 1, 1), dep('authn', 1, 1)]}
    review = lambda **allowed: [{'verb': 'patch', 'group': 'apps', 'resource': 'deployments', 'namespace': 'krateo-system', 'name': n, 'allowed': a} for n, a in allowed.items()]
    reqs, _, out = gates.resolve(c.get('RESTAction', 'obs-components'), {}, {'deployments': deps, 'patchAccess': review(snowplow=True, frontend=False)})
    stage = c.get('RESTAction', 'obs-components')['spec']['api']
    pa = next(s_ for s_ in stage if s_['name'] == 'patchAccess')
    expect(f, 'the review asks patch on apps/deployments, per Deployment, as the caller',
           ({k: pa['access'][k] for k in ('verb', 'group', 'resource')}, 'name' in pa['access'], 'path' in pa, 'endpointRef' in pa), ({'verb': 'patch', 'group': 'apps', 'resource': 'deployments'}, True, False, False))
    expect(f, 'allowed: enabled; refused: denied; not asked (no answer): unknown, which also disables (fail closed)',
           {r['name']: r['patch'] for r in out['rows']}, {'snowplow': 'allowed', 'frontend': 'denied', 'authn': 'unknown'})
    _, _, none = gates.resolve(c.get('RESTAction', 'obs-components'), {}, {'deployments': deps})
    expect(f, 'no review answered at all: every row is unknown, never allowed', {r['patch'] for r in none['rows']}, {'unknown'})
    tbl = wd(c, 'Table', 'obs-components', out)
    acts = {a['actionId']: a for a in tbl['rowActions']}
    expect(f, 'the row menu', (tbl['rowActionsDisplay'], list(acts)), ('menu', ['open-component', 'restart-component', 'scale-component', 'scale-component-zero']))
    for a in ('restart-component', 'scale-component', 'scale-component-zero'):
        # One entry per case, shown by the row's cell: allowed is enabled; a refusal and an unanswered review each say their own reason.
        cases = [e for e in tbl['rowActions'] if e['actionId'] == a]
        expect(f, f'{a}: allowed / refused / not answered are three entries with their own reason',
               [(e['visibleWhenKey'], e.get('disabledWhenKey'), e.get('disabledReasonKey')) for e in cases],
               [('mayPatch', None, None), ('deniedPatch', 'deniedPatch', 'app.observability.components.no-patch-denied'), ('unknownPatch', 'unknownPatch', 'app.observability.components.no-patch-unknown')])
        expect(f, f'{a}: the two reasons differ and have text', len({e.get('disabledReason') for e in cases[1:]}) == 2 and all(e.get('disabledReason') for e in cases[1:]), True)
    expect(f, 'Open is never disabled', 'disabledWhenKey' in acts['open-component'], False)
    cells = {r[0]['stringValue']: {x['valueKey']: x['stringValue'] for x in r if 'stringValue' in x} for r in tbl['dataSource']}
    expect(f, 'the row carries which case it is as cells', {n: (v['mayPatch'], v['deniedPatch'], v['unknownPatch']) for n, v in cells.items()},
           {'snowplow': ('true', 'false', 'false'), 'frontend': ('false', 'true', 'false'), 'authn': ('false', 'false', 'true')})
    rest = {a['id']: a for a in tbl['actions']['rest']}
    zero, restart = rest['scale-component-zero'], rest['restart-component']
    expect(f, 'scale to zero asks for the name and patches replicas to 0', (zero['confirmation']['typeToConfirm']['value'], zero['payload']), ('${name}', {'spec': {'replicas': 0}}))
    restarted = 'spec.template.metadata.annotations["kubectl.kubernetes.io/restartedAt"]'
    expect(f, 'restart states its impact and writes the restart annotation AT THE CLICK ({now}), not a time stored with the widget',
           (bool(restart['confirmation']['message']), [o for o in restart['payloadToOverride'] if o['name'] == restarted], 'payload' in restart and restart['payload'] != {}),
           (True, [{'name': restarted, 'value': '{now}'}], False))
    for a in rest.values():
        want = ['metadata.name', 'metadata.namespace'] + ([restarted] if a['id'] == 'restart-component' else [])
        expect(f, f'{a["id"]}: the target is a sentinel the row\'s name replaces',
               ([o['name'] for o in a['payloadToOverride']], [r['name'] for r in c.get('Table', 'obs-components')['spec']['resourcesRefs']['items'] if r['id'] == a['resourceRefId']]),
               (want, ['select-a-deployment']))
    expect(f, 'Scale… opens the existing scale form with the row\'s name', (tbl['actions']['openModal'][0]['resourceRefId'], tbl['actions']['openModal'][0]['extras']), ('scale-form', {'name': 'name'}))
    # the detail page
    dep1 = dep('snowplow', 2, 2)
    dep1['metadata']['creationTimestamp'] = '2026-11-01T09:00:00Z'
    _, _, d1 = gates.resolve(c.get('RESTAction', 'component-detail'), {'name': 'snowplow'}, {'dep': dep1, 'pods': {'items': []}, 'events': {'items': []}, 'patchAccess': review(snowplow=True)})
    # the component page's words are catalog messages (1.8.238): the overview facts, the header's subtitle and state word, the scale form's field, the events note
    K = 'app.observability.component.'
    ov = wd(c, 'Descriptions', 'descriptions-component-detail-overview', d1, {'name': 'snowplow'})['items']
    expect(f, 'overview: each fact, the Images section and each image carry their key', [(i['label'], i.get('labelKey'), i.get('sectionKey')) for i in ov],
           [('Ready', K + 'fact-ready', None), ('Updated', K + 'fact-updated', None), ('Available', K + 'fact-available', None), ('Strategy', K + 'fact-strategy', None),
            ('Created', K + 'fact-created', None)] + [('Image', K + 'fact-image', K + 'fact-images')] * len([i for i in ov if i.get('section') == 'images']))
    expect(f, 'overview: the creation time is a date token the browser writes in the viewer\'s language, never the raw ISO text', [i['value'] for i in ov if i['label'] == 'Created'], ['{date:2026-11-01T09:00:00Z}'])
    hd = wd(c, 'PageHeader', 'component-detail-page-header', d1, {'name': 'snowplow'})
    expect(f, 'header: the subtitle is a catalog message with the namespace and the creation time', (hd['subtitleKey'], hd['subtitleParams']['namespace']), (K + 'subtitle', 'krateo-system'))
    expect(f, 'header: the state word is the Components tab\'s own', hd['tags'][0].get('labelKey'), 'app.observability.components-state.ready')
    _, _, dn = gates.resolve(c.get('RESTAction', 'component-detail'), {'name': 'nope'}, {'dep': {'__status__': {'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'message': 'not found'}}, 'pods': {'items': []}, 'events': {'items': []}})
    hn = wd(c, 'PageHeader', 'component-detail-page-header', dn, {'name': 'nope'})
    expect(f, 'header: a missing Deployment says so by key', (hn['subtitleKey'], hn['tags'][0].get('labelKey')), (K + 'subtitle-missing', K + 'state-not-found'))
    expect(f, 'scale form: the field and its help are catalog messages', (lambda p: (p['titleKey'], p['descriptionKey']))(wd(c, 'Form', 'component-detail-scale', d1, {'name': 'snowplow'})['schema']['properties']['replicas']),
           (K + 'scale-replicas', K + 'scale-replicas-help-2'))
    sa = wd(c, 'Form', 'component-detail-scale', d1, {'name': 'snowplow'})['actions']['rest'][0]
    expect(f, 'scale form: the confirmation names the component, says what 0 means, and does not state old and new counts',
           (sa['requireConfirmation'], sa['confirmation']['titleKey'], sa['confirmation']['titleParams'], sa['confirmation']['messageKey'], sa['confirmation']['messageParams'], sa['payloadToOverride'][0]['name'], 'from' in sa['confirmation']['message']),
           (True, K + 'scale-confirm-title', {'name': 'snowplow'}, K + 'scale-confirm-message', {'name': 'snowplow'}, 'spec', False))
    expect(f, 'scale form: 0 stops the component, so for 0 the name is asked', sa['confirmation'].get('typeToConfirm'), {'value': 'snowplow', 'when': {'field': 'replicas', 'values': ['0']}})
    expect(f, 'events note: empty and failed each name their message', (wd(c, 'Paragraph', 'component-detail-events-empty', d1, {'name': 'snowplow'})['textKey'], d1['eventsNoteKey']), (K + 'events-empty', K + 'events-empty'))
    _, _, de = gates.resolve(c.get('RESTAction', 'component-detail'), {'name': 'snowplow'}, {'dep': dep('snowplow', 2, 2), 'pods': {'items': []}, 'events': {'__status__': {'kind': 'Status', 'code': 403, 'message': 'forbidden'}}, 'patchAccess': review(snowplow=True)})
    expect(f, 'events note: a failed read names its own message', (de['eventsFailed'], wd(c, 'Paragraph', 'component-detail-events-empty', de, {'name': 'snowplow'})['textKey']), (True, K + 'events-failed'))
    one = {'name': 'snowplow', 'dep': dep('snowplow', 2, 2), 'pods': {'items': []}, 'events': {'items': []}}
    for allowed in (True, False):
        _, _, d = gates.resolve(c.get('RESTAction', 'component-detail'), {'name': 'snowplow'}, {'dep': dep('snowplow', 2, 2), 'pods': {'items': []}, 'events': {'items': []}, 'patchAccess': review(snowplow=allowed)})
        expect(f, f'detail: canPatch is the review ({allowed})', d['canPatch'], allowed)
        expect(f, f'detail: the actions row ({allowed})', items(c, 'Flex', 'component-detail-actions', d, {'name': 'snowplow'}),
               ['component-detail-scale-open' if allowed else 'component-detail-scale-denied', 'component-detail-restart'])
        b = wd(c, 'Button', 'component-detail-restart', d, {'name': 'snowplow'})
        if allowed:
            so = wd(c, 'Button', 'component-detail-scale-open', d, {'name': 'snowplow'})
            dr = so['actions']['openDrawer'][0]
            form_ref = [r for r in c.get('Button', 'component-detail-scale-open')['spec']['resourcesRefs']['items'] if r['id'] == dr['resourceRefId']]
            expect(f, 'detail: Scale opens the scale form in a drawer, beside Restart, with the Scale word', (so.get('labelKey'), so.get('clickActionId'), dr['type'], dr['resourceRefId'], [(r['resource'], r['name']) for r in form_ref], bool(dr.get('titleKey'))),
                   ('app.observability.component.scale', dr['id'], 'openDrawer', 'scale-form', [('forms', 'component-detail-scale')], True))
            expect(f, 'detail: the drawer title names the component, by parameter', (dr['title'], dr['titleKey'], dr['titleParams']), ('Scale {name}', 'app.observability.component.scale-drawer-title', {'name': 'snowplow'}))
            fo = wd(c, 'Form', 'component-detail-scale', d, {'name': 'snowplow'})
            cf = fo['actions']['rest'][0]['confirmation']
            expect(f, 'detail: the Scale confirmation names the component and says what 0 does, by parameter', (cf['titleKey'], cf['titleParams'], cf['messageKey'], cf['messageParams'], 'stops until you scale it up again' in cf['message']),
                   ('app.observability.component.scale-confirm-title', {'name': 'snowplow'}, 'app.observability.component.scale-confirm-message', {'name': 'snowplow'}, True))
            expect(f, 'detail: the Scale confirmation lists the replica count old to new, with the catalog\'s word', [(x['name'], x['labelKey']) for x in cf['changes']], [('replicas', 'app.observability.components.replicas')])
            expect(f, 'detail: the open Scale button is never drawn disabled (the denied button is the one that is)', so.get('disabled'), None)
        expect(f, f'detail: Restart disabled without access, the reason always carried ({allowed})', (b.get('disabled'), bool(b.get('disabledReason'))), (not allowed, True))
        act = b['actions']['rest'][0]
        expect(f, f'detail: Restart writes its time AT THE CLICK ({{now}}), not a time stored with the widget ({allowed})',
               (act.get('payloadToOverride'), 'payload' in act), ([{'name': 'spec.template.metadata.annotations["kubectl.kubernetes.io/restartedAt"]', 'value': '{now}'}], False))
        if not allowed:
            sd = wd(c, 'Button', 'component-detail-scale-denied', d, {'name': 'snowplow'})
            expect(f, 'detail: Scale without access is drawn disabled, with Restart\'s reason and the Scale word', (sd.get('disabled'), sd.get('disabledReason'), sd.get('labelKey')), (True, b.get('disabledReason'), 'app.observability.component.scale'))
    return f


def check_traces_clear_all(c):
    """The Traces filter bar draws "Clear all" only while a Service, User or Status filter is set, and its route keeps the range and the search and drops the three filters."""
    f = []
    base = ['obs-traces-service-group', 'obs-traces-user-group', 'obs-traces-hidden-note']
    expect(f, 'no filter: no Clear all', items(c, 'Flex', 'obs-traces-filters', {}, {'range': '24h'}), base)
    for k, v in (('traceService', 'snowplow'), ('traceUser', 'alex'), ('traceStatus', 'Error')):
        expect(f, f'{k} set: Clear all is the last item', items(c, 'Flex', 'obs-traces-filters', {}, {'range': '24h', k: v}), base + ['obs-traces-clear-all'])
    b = wd(c, 'Button', 'obs-traces-clear-all', {}, {'range': '7d', 'q': 'a b', 'traceService': 'snowplow', 'traceUser': 'alex', 'traceStatus': 'Error', 'tab': 'Traces'})
    expect(f, 'Clear all keeps the range and the search, drops the three filters', b['actions']['navigate'][0]['path'], '/observability?range=7d&q=a%20b&tab=Traces')
    expect(f, 'Clear all says the catalog\'s shared word', b.get('labelKey'), 'app.shared.filters.clear-all')
    return f


def check_unchanged_tabs(c, on):
    """SLOs and the SP tabs keep their layout: charts and cards, no list to summarise (the SLOs tab gains its trends: test-obs-slo-series.py, and its maintenance notes under the window chip: test-obs-slo.py)."""
    f = []
    expect(f, 'SLOs', static_items(c, 'Col', 'obs-tab-slos'),
           ['obs-slos-state', 'obs-slo-desc', 'obs-slo-no-console', 'obs-slo-window', 'obs-slo-avail-card', 'obs-slo-latency-card', 'obs-slo-trend-head', 'obs-slo-trends', 'obs-slo-diagnostics'])
    for name in ('sp-tab-cache', 'sp-tab-invalidation', 'sp-tab-informers', 'sp-tab-http'):
        kinds = {r['resource'] for r in on.get('Col', name)['spec']['resourcesRefs']['items']}
        expect(f, f'{name}: cards only', kinds, {'cards'})
    return f


# ---------------------------------------------------------------------------------------------
# Resource usage (charts mockup, CHART-4): CPU and Memory, each its own chart, each pod counted once
# ---------------------------------------------------------------------------------------------

UNIT_S = {'MINUTE': 60, 'HOUR': 3600, 'DAY': 86400}


def gauge_sql_to_sqlite(sql, now):
    """The ClickHouse spellings obs-resource-usage-series uses, in sqlite (TimeUnix in seconds).
    Anything else is sent as written, so a query this cannot translate fails here rather than passing
    on a guess."""
    assert sql.endswith(' FORMAT JSON'), sql
    q = sql[:-len(' FORMAT JSON')]
    q = re.sub(r'now\(\) - INTERVAL (\d+) (MINUTE|HOUR|DAY)', lambda m: f'({now} - {int(m.group(1)) * UNIT_S[m.group(2)]})', q)
    q = re.sub(r'now\(\)-INTERVAL (\d+) (MINUTE|HOUR|DAY)', lambda m: f'({now} - {int(m.group(1)) * UNIT_S[m.group(2)]})', q)
    for _ in range(2):      # toStartOfInterval(x, INTERVAL n U), the inner one first
        q = re.sub(r'toStartOfInterval\(([^()]*(?:\([^()]*\))?[^()]*), INTERVAL (\d+) (MINUTE|HOUR|DAY)\)',
                   lambda m: f'(({m.group(1)}) / {int(m.group(2)) * UNIT_S[m.group(3)]} * {int(m.group(2)) * UNIT_S[m.group(3)]})', q)
    q = q.replace('toStartOfMinute(TimeUnix)', '(TimeUnix / 60 * 60)')
    q = re.sub(r'toUnixTimestamp\((\w+)\)', r'\1', q)
    q = re.sub(r"ResourceAttributes\['([^']*)'\]", r"""json_extract(ResourceAttributes, '$."\1"')""", q)
    q = q.replace("multiIf(MetricName='k8s.pod.cpu.usage','cpu','mem')", "CASE WHEN MetricName='k8s.pod.cpu.usage' THEN 'cpu' ELSE 'mem' END")
    q = re.sub(r"(sum|avg)If\(v, m='(cpu|mem)'\)", r"\1(CASE WHEN m='\2' THEN v END)", q)
    return q


def gauge_db(points):
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE otel_metrics_gauge (TimeUnix INTEGER, MetricName TEXT, ResourceAttributes TEXT, Value REAL)')
    db.executemany('INSERT INTO otel_metrics_gauge VALUES (?, ?, ?, ?)',
                   [(t, m, json.dumps({'k8s.namespace.name': ns, 'k8s.pod.name': pod}), v) for t, m, ns, pod, v in points])
    return db


def run_usage(db, path, now):
    cur = db.execute(gauge_sql_to_sqlite(unquote(path[len('/?query='):]), now))
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


# The 10:00 hour of the audit, shaped as kubeletstats writes it: one scrape round a minute per node, each
# node at its own second. Node A runs `web` (1 core, 4 GiB), REPLACED at 10:30 by a new pod of the same
# Deployment; node B runs `db` (2 cores, 8 GiB) all hour. The cluster used 3 cores and 12 GiB all hour.
H10 = 1795600800          # an hour boundary
GIB = 1073741824


def roll_points():
    pts = []
    for minute in range(60):
        web = 'web-7d9f-aaaa' if minute < 30 else 'web-7d9f-bbbb'
        a, b = H10 + minute * 60 + 7, H10 + minute * 60 + 41
        pts += [(a, 'k8s.pod.cpu.usage', 'team-a', web, 1.0), (a, 'k8s.pod.memory.working_set', 'team-a', web, 4.0 * GIB),
                (b, 'k8s.pod.cpu.usage', 'team-a', 'db-0', 2.0), (b, 'k8s.pod.memory.working_set', 'team-a', 'db-0', 8.0 * GIB)]
    return pts


# The query on main before CHART-4: each pod averaged over the whole bucket, the averages summed.
OLD_USAGE = ("/?query=SELECT toUnixTimestamp(t) AS ts, round(sumIf(v, m='cpu'), 2) AS cpu_cores, round(sumIf(v, m='mem')/1073741824, 2) AS mem_gib "
             "FROM ( SELECT toStartOfInterval(TimeUnix, INTERVAL 1 HOUR) AS t, ResourceAttributes['k8s.pod.name'] AS pod, "
             "multiIf(MetricName='k8s.pod.cpu.usage','cpu','mem') AS m, avg(Value) AS v FROM otel_metrics_gauge WHERE MetricName IN "
             "('k8s.pod.cpu.usage','k8s.pod.memory.working_set') AND TimeUnix > now() - INTERVAL 24 HOUR GROUP BY t, pod, m ) GROUP BY ts ORDER BY ts FORMAT JSON")


def check_resource_usage(c):
    """A pod replaced inside a bucket is counted once: each bucket's total is the mean of the totals at each
    scrape round, not the sum of each pod's average (which counted the old and the new pod). CPU and Memory
    are two charts in one card, one series and one unit each; the window starts on a bucket boundary and the
    bucket holding now is partial."""
    f = []
    ra = c.get('RESTAction', 'obs-resource-usage-series')
    now = H10 + 3 * 3600 + 120
    reqs, _, _ = gates.resolve(ra, {}, {'usage': ch([])})
    path = [p for n, p, _ in reqs if n == 'usage'][0]
    db = gauge_db(roll_points())
    old = [r for r in run_usage(db, OLD_USAGE.replace('%', '%25'), now) if r['ts'] == H10]
    expect(f, 'the fixture reproduces the double count on the old query (a control)', [(r['cpu_cores'], r['mem_gib']) for r in old], [(4.0, 16.0)])
    new = [r for r in run_usage(db, path, now) if r['ts'] == H10]
    expect(f, 'the 10:00 hour: 3 cores and 12 GiB, the replaced pod counted once', [(r['cpu_cores'], r['mem_gib']) for r in new], [(3.0, 12.0)])
    steady = gauge_db([(H10 + m * 60 + 7, 'k8s.pod.cpu.usage', 'team-a', 'web', 1.5) for m in range(60)]
                      + [(H10 + m * 60 + 41, 'k8s.pod.cpu.usage', 'team-b', 'web', 0.5) for m in range(60)])
    expect(f, 'pods of one name in two namespaces are two pods', [r['cpu_cores'] for r in run_usage(steady, path, now) if r['ts'] == H10], [2.0])
    for rng, (iv, bk) in {'1h': ('1 HOUR', '2 MINUTE'), '6h': ('6 HOUR', '15 MINUTE'), '24h': ('24 HOUR', '1 HOUR'), '7d': ('7 DAY', '6 HOUR')}.items():
        reqs, _, out = gates.resolve(ra, {'range': rng}, {'usage': ch([])})
        sql = unquote([p for n, p, _ in reqs if n == 'usage'][0][len('/?query='):])
        want = f'TimeUnix >= toStartOfInterval(now() - INTERVAL {iv}, INTERVAL {bk})'
        if want not in sql:
            f.append(f'range={rng}: the window does not start on a bucket boundary (missing {want!r})')
        size = {'2 MINUTE': 120, '15 MINUTE': 900, '1 HOUR': 3600, '6 HOUR': 21600}[bk]
        cur = int(tbi.one_clock('OBSERVABILITY_A4_NOW').timestamp()) // size * size
        if out.get('current') not in (cur, cur + size):
            f.append(f'range={rng}: current {out.get("current")!r}, want the bucket holding now ({cur})')
    card = c.get('Card', 'obs-resource-trend-card')['spec']['widgetData']
    expect(f, 'one card, CPU above Memory', (card['title'], [i['resourceRefId'] for i in card['items']]),
           ('Resource usage trend', ['obs-resource-usage-cpu', 'obs-resource-usage-mem']))
    cur = gates.resolve(ra, {}, {'usage': ch([])})[2].get('current')      # 24h: the hour holding now
    if cur is None:
        return f + ['obs-resource-usage-series names no current bucket']
    _, _, out = gates.resolve(ra, {}, {'usage': ch([{'ts': cur - 3600, 'cpu_cores': 5.31, 'mem_gib': 18.2},
                                                      {'ts': cur, 'cpu_cores': 5.02, 'mem_gib': 18.4}])})
    for name, series, unit, v in (('obs-resource-usage-cpu', 'CPU', 'cores', 5.31), ('obs-resource-usage-mem', 'Memory', 'GiB', 18.2)):
        w = wd(c, 'LineChart', name, out)
        expect(f, f'{name}: one series, titled, its unit on the y axis, no legend',
               (w['title'], {d['series'] for d in w['data']}, w['axis']['y']['title'], w['legend'], w['colorMap']),
               (series, {series}, unit, False, {series: 'cyan' if series == 'CPU' else 'blue'}))
        expect(f, f'{name}: the values, the bucket holding now partial', [(d['v'], d.get('slot')) for d in w['data']],
               [(v, None), (5.02 if series == 'CPU' else 18.4, 'partial')])
        expect(f, f'{name}: unsmoothed, no point per bucket', [k for k in ('shapeField', 'point', 'area') if w.get(k)], [])
    return f


# Every chart on the page names its unit on the y axis (the mockup's table): the slot length stays in the
# card's corner ("per 10 min"), never on the axis.
Y_TITLES = {
    'obs-reconcile-throughput': 'reconciles', 'obs-resource-usage-cpu': 'cores', 'obs-resource-usage-mem': 'GiB',
    'sp-authz-memo': 'checks', 'sp-cache-evictions': 'entries', 'sp-cache-size': 'entries', 'sp-dep-evictions': 'entries',
    'sp-dep-marks': 'marks', 'sp-dep-records': 'records', 'sp-fallthrough': 'requests', 'sp-http-mean': 'seconds', 'sp-http-status': 'responses',
    'sp-informer-freshness': 'seconds', 'sp-informer-stale': 'GVRs', 'sp-l1-lookups': 'lookups', 'sp-log-levels': 'lines', 'sp-queue-depth': 'items',
    'sp-refresher-outcomes': 'refreshes', 'sp-uaf-declines': 'requests',
    # The SLOs tab's trend charts (test-obs-slo-series.py): a p95 in ms, a share in percent, a count of calls.
    'obs-slo-ui-p95': 'ms', 'obs-slo-api-p95': 'ms', 'obs-slo-api-fail': '%', 'obs-slo-wf-fail': '%', 'obs-slo-wf-4xx': 'calls',
    'obs-slo-spans': 'calls', 'obs-slo-attrs': 'attributes', 'obs-slo-names': 'spans', 'obs-slo-abandoned': '%',
}


def check_axis_units(on):
    f = []
    charts = {d['metadata']['name']: d for d in on.docs if d.get('kind') in ('LineChart', 'BarChart')}
    expect(f, 'every chart on the page is in the table', sorted(charts), sorted(Y_TITLES))
    for name, want in Y_TITLES.items():
        if name in charts:
            got = ((charts[name]['spec']['widgetData'].get('axis') or {}).get('y') or {}).get('title')
            expect(f, f'{name}: the unit on the y axis', got, want)
    return f


# CHART-4: a legend read "snowplow_cache_diagnostic_total". Each SP chart's raw series keys (the SQL's)
# and the name it draws each under.
SP_SERIES = {
    'sp-authz-memo': ('series', {'snowplow_authz_memo_hits': 'Memo hits', 'snowplow_authz_memo_misses': 'Memo misses',
                                 'snowplow_authz_memo_deny_uncached_total': 'Uncached denials'}),
    'sp-cache-evictions': ('stat', {'evict_ttl_total': 'Expired (TTL)', 'evict_lru_total': 'Evicted (LRU)', 'evict_delete_total': 'Deleted'}),
    'sp-cache-size': ('stat', {'entries': 'Entries', 'resident_entries': 'Resident entries'}),
    'sp-dep-evictions': ('stat', {'evict_delete_total': 'On delete', 'evict_self_gone_total': 'Object gone (404)',
                                  'self_notfound_evict_total': 'Refresher 404'}),
    'sp-dep-marks': ('stat', {'dirty_mark_total': 'Dirty marks'}),
    'sp-dep-records': ('stat', {'records': 'Dep records'}),
    'sp-fallthrough': ('series', {'snowplow_apiserver_fallthrough_total': 'Fell through to the apiserver',
                                  'snowplow_cache_diagnostic_total': 'Diagnostic hits'}),
    'sp-informer-freshness': ('stat', {'max_event_age_seconds': 'Oldest event age'}),
    'sp-informer-stale': ('stat', {'gvrs_stale_over_hour': 'GVRs stale over 1 h'}),
    'sp-l1-lookups': ('outcome', {'hit': 'Hit', 'miss': 'Miss', 'seed_hit': 'Seed hit'}),
    'sp-queue-depth': ('series', {'snowplow_refresher_queue_depth': 'Refresher queue', 'snowplow_prewarm_engine_pending_depth': 'Prewarm pending'}),
    'sp-refresher-outcomes': ('stat', {'completed': 'Completed', 'failed': 'Failed', 'dropped': 'Dropped', 'retried': 'Retried',
                                       'skipped_stage_error': 'Skipped (stage error)'}),
    'sp-uaf-declines': ('series', {'snowplow_restactions_uaf_put_declined_total': 'RESTAction Put declined',
                                   'snowplow_widgets_uaf_put_declined_total': 'Widget Put declined',
                                   'snowplow_ra_full_list_uaf_bypass_total': 'Full-list bypass'}),
}


# Charts split in two, one unit per axis (decided 2026-11-26): the chart that stays -> the one split out of it,
# which reads the same RESTAction.
SP_SPLIT = {'sp-dep-marks': 'sp-dep-records', 'sp-informer-freshness': 'sp-informer-stale'}
RA_OF = {moved: kept for kept, moved in SP_SPLIT.items()}


def check_sp_series_names(on):
    """Every SP line chart draws its series under a plain name, in the colour its map gives it, and the
    SQL still selects each raw key the map names; a key the map does not know is drawn as itself. A chart
    split out of another (one unit per axis, CHART-4) draws its own stat and nothing else, from its card's
    RESTAction, in the same card."""
    f = []
    for chart, (field, names) in SP_SERIES.items():
        cmap = on.get('LineChart', chart)['spec']['widgetData']['colorMap']
        rows = [{'t': '1700000000', field: raw, 'd': '1', 'v': '1'} for raw in names] + [{'t': '1700000000', field: 'new_key', 'd': '1', 'v': '1'}]
        drawn = [d['series'] for d in wd(on, 'LineChart', chart, {'rows': rows})['data']]
        split = chart in SP_SPLIT or chart in SP_SPLIT.values()
        expect(f, f'{chart}: the series, named', drawn, list(names.values()) + ([] if split else ['new_key']))
        expect(f, f'{chart}: each name has its colour', sorted(cmap), sorted(names.values()))
        if split:
            others = [r for c, (fl, n) in SP_SERIES.items() if c != chart and RA_OF.get(c, c) == RA_OF.get(chart, chart) for r in n]
            expect(f, f'{chart}: not the other chart\'s stat', wd(on, 'LineChart', chart, {'rows': [{'t': '1700000000', field: r, 'v': '1'} for r in others]})['data'], [])
        ra = on.get('RESTAction', RA_OF.get(chart, chart))
        expect(f, f'{chart}: reads its card\'s RESTAction', on.get('LineChart', chart)['spec']['apiRef']['name'], ra['metadata']['name'])
        sql = unquote(ra['spec']['api'][0]['path'])
        for raw in names:
            if raw not in sql and raw not in {'hit', 'miss', 'seed_hit', 'completed', 'failed', 'dropped', 'retried'}:
                f.append(f'{chart}: the SQL no longer names {raw}')
    for kept, moved in SP_SPLIT.items():
        card = next(d for d in on.docs if d.get('kind') == 'Card' and any(i['resourceRefId'] == kept for i in d['spec']['widgetData'].get('items') or []))
        expect(f, f'{kept}: the card holds both charts, the split one after', [i['resourceRefId'] for i in card['spec']['widgetData']['items']], [kept, moved])
        # obs-unread is what the card shows instead of both when the read failed
        expect(f, f'{kept}: the card references both', [r['name'] for r in card['spec']['resourcesRefs']['items']], ['obs-unread', kept, moved])
        for name in (kept, moved):
            spec = on.get('LineChart', name)['spec']['widgetData']
            expect(f, f'{name}: one series, titled, no legend', (spec.get('legend'), spec.get('title'), len(spec['colorMap'])),
                   (False, next(iter(SP_SERIES[name][1].values())), 1))
    return f


# ---------------------------------------------------------------------------------------------
# Time slots (charts mockup, CHART-1): no data, a measured zero, and the slot still filling
# ---------------------------------------------------------------------------------------------

RANGE_S = {'1h': 3600, '6h': 21600, '24h': 86400, '7d': 604800}


CH_DOWN = {'__status__': {'code': 500, 'message': 'Code: 241. DB::Exception: Memory limit exceeded'}}


def recon_metrics(on, rng, series, failed=False):
    ra = on.get('RESTAction', 'obs-reconcile-metrics')
    responses = {'recon': CH_DOWN if failed else ch(series), 'fail': ch([])}
    reqs, _, out = gates.resolve(ra, {'range': rng}, responses)
    return reqs, out


def check_failed_reads_are_not_numbers(on):
    """A read that failed is never a 0, a "none" or a "no ... was read": each widget below says it could not be read, and its control, the same read
    answering with a real zero or no rows, says what it always said."""
    f = []
    UNREAD = 'app.observability.health.unread'
    ra = lambda name, extras, responses: gates.resolve(on.get('RESTAction', name), extras, responses)[2]
    # Reconcile throughput: either counter read failing is "could not be read", not "0 failures".
    out = ra('obs-reconcile-metrics', {'range': '24h'}, {'recon': ch([]), 'fail': CH_DOWN})
    expect(f, 'throughput, the failure read down', (out['failed'], wd(on, 'Card', 'obs-throughput-card', out)['extraKey']), (True, UNREAD))
    out = ra('obs-reconcile-metrics', {'range': '24h'}, {'recon': ch([]), 'fail': ch([])})
    expect(f, 'throughput, control: no counter rows', (out['failed'], wd(on, 'Card', 'obs-throughput-card', out)['extraKey']),
           (False, 'app.observability.throughput-extra.none'))
    # Reconcile time: the percentiles and the phases.
    for label, resp in (('percentiles down', {'pctl': CH_DOWN, 'phases': ch([])}), ('phases down', {'pctl': ch([]), 'phases': CH_DOWN})):
        out = ra('obs-reconcile-perf', {'range': '24h'}, resp)
        expect(f, f'reconcile time, {label}', (out['failed'], wd(on, 'Card', 'obs-phases-card', out)['extraKey'],
                                              [t['value'] for t in wd(on, 'Listy', 'obs-perf-stats', out)['dataSource']]), (True, UNREAD, ['—', '—', '—']))
    out = ra('obs-reconcile-perf', {'range': '24h'}, {'pctl': ch([]), 'phases': ch([])})
    expect(f, 'reconcile time, control: no rows', (out['failed'], wd(on, 'Card', 'obs-phases-card', out)['extraKey']), (False, 'app.observability.phases-extra.avg'))
    # Too few samples: p50, p95 and p99 alike have no figure and no colour, "—" with the reason in small text below, by key.
    for n, few in ((19, True), (20, False)):
        out = ra('obs-reconcile-perf', {'range': '24h'}, {'pctl': ch([{'p50_ms': 100, 'p95_ms': 800, 'p99_ms': 900, 'avg_ms': 150, 'n': n}]), 'phases': ch([])})
        tiles = wd(on, 'Listy', 'obs-perf-stats', out)['dataSource']
        expect(f, f'reconcile p50/p95/p99 from {n} samples', [(t['titleKey'], t['value'], t.get('color', ''), t.get('detail', ''), t.get('detailKey', ''), t.get('detailParams', {})) for t in tiles],
               [(k, '—', '', f'Too few samples: {n}', 'app.observability.samples.too-few', {'count': n}) for k in ('app.observability.perf.p50', 'app.observability.perf.p95', 'app.observability.perf.p99')] if few
               else [('app.observability.perf.p50', '100 ms', 'cyan', '', '', {}), ('app.observability.perf.p95', '800 ms', 'orange', '', '', {}), ('app.observability.perf.p99', '900 ms', 'red', '', '', {})])
    out = ra('obs-reconcile-perf', {'range': '24h'}, {'pctl': ch([{'p50_ms': 0, 'p95_ms': 0, 'p99_ms': 0, 'avg_ms': 0, 'n': 0}]), 'phases': ch([])})
    expect(f, 'reconcile percentiles from no sample: a dash, no reason line', [(t['value'], t.get('detail', '')) for t in wd(on, 'Listy', 'obs-perf-stats', out)['dataSource']], [('—', '')] * 3)
    # Resource usage: the totals and the pods.
    zero = ch([{'cpu_cores': 0, 'mem_gib': 0, 'pods': 0}])
    for label, resp in (('totals down', {'pods': ch([]), 'totals': CH_DOWN}), ('pods down', {'pods': CH_DOWN, 'totals': zero})):
        out = ra('obs-resource-usage', {'range': '24h'}, resp)
        expect(f, f'resource usage, {label}', (out['failed'], wd(on, 'Card', 'obs-resource-card', out)['extraKey'],
                                              wd(on, 'Paragraph', 'obs-resource-none', out)['textKey']), (True, UNREAD, 'app.observability.resource-none.unread'))
    out = ra('obs-resource-usage', {'range': '24h'}, {'pods': ch([]), 'totals': zero})
    expect(f, 'resource usage, control: a real zero', (out['failed'], wd(on, 'Card', 'obs-resource-card', out)['extraKey'], wd(on, 'Card', 'obs-resource-card', out)['extra'],
                                                      wd(on, 'Paragraph', 'obs-resource-none', out)['textKey']),
           (False, '', '0 cores · 0 GiB · 0 pods', 'app.observability.resource-none.text'))
    # The trend's two charts.
    out = ra('obs-resource-usage-series', {'range': '24h'}, {'usage': CH_DOWN})
    expect(f, 'resource trend, read down', (out['failed'], wd(on, 'Card', 'obs-resource-trend-card', out)['extraKey']), (True, UNREAD))
    out = ra('obs-resource-usage-series', {'range': '24h'}, {'usage': ch([])})
    expect(f, 'resource trend, control: no rows', (out['failed'], wd(on, 'Card', 'obs-resource-trend-card', out)['extraKey']), (False, 'app.observability.resource-trend.extra'))
    # The two tables: an empty table says why only when the read failed.
    for ra_name, step, table in (('obs-reconcile-by-composition', 'byc', 'obs-reconcile-by-composition'), ('obs-log-stream', 'stream', 'obs-log-stream')):
        out = ra(ra_name, {'range': '24h'}, {step: CH_DOWN})
        w = wd(on, 'Table', table, out)
        expect(f, f'{table}, read down', (out['failed'], w.get('emptyTextKey'), w.get('emptyText')), (True, 'app.observability.table.unread', 'These rows could not be read.'))
        out = ra(ra_name, {'range': '24h'}, {step: ch([])})
        w = wd(on, 'Table', table, out)
        expect(f, f'{table}, control: no rows', (out['failed'], w.get('emptyTextKey') or '', w.get('emptyText') or ''), (False, '', ''))
    return f


def check_reconcile_slots(on):
    """Reconcile throughput draws EVERY 10-minute slot of the window: a slot with no spans at all is no
    data (v null, slot missing, a break over a "No data" band), 0 reconciles among spans is a measured
    zero, and the slot that holds now is partial ("so far"). The window starts on a slot boundary, so the
    first slot is whole. Unsmoothed, no point per slot, a unit on the y axis."""
    f = []
    cond = "ServiceName='composition-dynamic-controller' AND SpanName='reconcile'"
    for rng, iv in WINDOWS.items():
        reqs, out = recon_metrics(on, rng, [])
        sql = unquote([p for n, p, _ in reqs if n == 'recon'][0][len('/?query='):])
        for label, want in (('reconciles counted among every span', f'countIf({cond}) AS reconciles'),
                            ('every span the slot stored', 'count() AS spans'),
                            ('from a slot boundary', f'WHERE Timestamp >= toStartOfInterval(now() - INTERVAL {iv}, INTERVAL 10 MINUTE)'),
                            ('per 10-minute slot', 'toUnixTimestamp(toStartOfInterval(Timestamp, INTERVAL 10 MINUTE)) AS ts')):
            if want not in sql:
                f.append(f'range={rng}: {label} (missing {want!r} in {sql!r})')
        if 'SpanName' in sql.split(' WHERE ')[-1]:
            f.append(f'range={rng}: the WHERE keeps only reconcile spans, so an empty slot reads as a zero')
        now = int(tbi.one_clock('OBSERVABILITY_A4_NOW').timestamp())
        w = out.get('window') or {}
        cur = now // 600 * 600
        if w.get('current') not in (cur, cur + 600):
            f.append(f'range={rng}: window.current {w.get("current")!r}, want the slot holding now ({cur})')
            continue
        expect(f, f'range={rng}: the window, slot-aligned', (w.get('step'), w.get('from')),
               (600, (w['current'] + (now - cur) - RANGE_S[rng]) // 600 * 600))
    # 24h, as ClickHouse answers (UInt64 quoted): slots 3..5 hold no span at all, slot 7 holds spans but
    # no reconcile, the current slot is still filling.
    _, out = recon_metrics(on, '24h', [])
    w = out.get('window')
    if not w:
        return f + ['obs-reconcile-metrics names no window of slots for the chart']
    slots = list(range(w['from'], w['current'] + 1, 600))
    rows = [{'ts': t, 'reconciles': '0' if i == 7 else str(900 + i % 7), 'spans': '41' if i == 7 else str(5000 + i)}
            for i, t in enumerate(slots) if i not in (3, 4, 5)]
    _, out = recon_metrics(on, '24h', rows)
    out['window'] = w
    data = wd(on, 'LineChart', 'obs-reconcile-throughput', out)['data']
    expect(f, 'every slot of the window, in order', [d['t'] for d in data], slots)
    expect(f, '145 slots over 24 hours', len(slots), 145)
    expect(f, 'no spans at all: no data, never a zero', [(d['v'], d.get('slot')) for d in data[3:6]], [(None, 'missing')] * 3)
    expect(f, 'reconciles 0 among spans: a measured zero', (data[7]['v'], 'slot' in data[7]), (0, False))
    expect(f, 'the slot that holds now: partial', (data[-1].get('slot'), data[-1]['v']), ('partial', 900 + (len(slots) - 1) % 7))
    expect(f, 'every other slot: whole', [d.get('slot') for i, d in enumerate(data) if i not in (3, 4, 5, len(slots) - 1)],
           [None] * (len(slots) - 4))
    expect(f, 'one series, named', {d['series'] for d in data}, {'reconciles'})
    expect(f, 'a current slot with no span yet: no data', wd(on, 'LineChart', 'obs-reconcile-throughput', dict(out, series=rows[:-1]))['data'][-1],
           {'t': w['current'], 'series': 'reconciles', 'v': None, 'slot': 'missing'})
    _, failed = recon_metrics(on, '24h', rows, failed=True)
    expect(f, 'the read failing is said', failed.get('failed'), True)
    expect(f, 'a failed read draws nothing (not a window of "No data")', wd(on, 'LineChart', 'obs-reconcile-throughput', failed)['data'], [])
    spec = on.get('LineChart', 'obs-reconcile-throughput')['spec']['widgetData']
    expect(f, 'unsmoothed, no point per slot, no area', [k for k in ('shapeField', 'point', 'area') if spec.get(k)], [])
    expect(f, 'the slot field', spec.get('slotField'), 'slot')
    expect(f, 'the unit on the y axis', spec['axis']['y'].get('title'), 'reconciles')
    return f


SP_BUCKET = {'1h': 120, '6h': 900, '24h': 3600, '7d': 21600, 'x': 3600}


def check_sp_current_slot(on):
    """Every SP chart marks the bucket that holds now partial (it is still filling, so it dips), and only
    it; each is unsmoothed and names its slot field."""
    f = []
    charts = dict(SP_SERIES, **{'sp-http-mean': ('route', {'/call': '/call'}), 'sp-http-status': ('code', {'200': '200'}),
                                'sp-log-levels': ('level', {'ERROR': 'ERROR'})})
    every = sorted(d['metadata']['name'] for d in on.docs if d.get('kind') == 'LineChart' and d['metadata']['name'].startswith('sp-'))
    expect(f, 'every SP line chart is checked', sorted(charts), every)
    for chart, (field, names) in charts.items():
        spec = on.get('LineChart', chart)['spec']['widgetData']
        expect(f, f'{chart}: unsmoothed', spec.get('shapeField'), None)
        expect(f, f'{chart}: the slot field', spec.get('slotField'), 'slot')
        # a chart split off its sibling (SP_SPLIT) reads the same RESTAction: the chart names it, not its own name
        ra = on.get('RESTAction', on.get('LineChart', chart)['spec']['apiRef']['name'])
        for rng, bk in SP_BUCKET.items():
            _, _, out = gates.resolve(ra, {'range': rng}, {st['name']: ch([]) for st in ra['spec']['api']})
            cur = int(tbi.one_clock('OBSERVABILITY_A4_NOW').timestamp()) // bk * bk
            if out.get('current') not in (cur, cur + bk):
                f.append(f'{chart} range={rng}: current {out.get("current")!r}, want the bucket holding now ({cur})')
                continue
            cur = out['current']
            raw = next(iter(names))
            rows = [{'t': str(t), field: raw, 'd': str(n), 'v': str(n), 'n': str(n), 'mean_s': str(n)}
                    for t, n in ((cur - 2 * bk, 3), (cur - bk, 2), (cur, 1))]
            data = wd(on, 'LineChart', chart, dict(out, rows=rows))['data']
            expect(f, f'{chart} range={rng}: only the bucket holding now is partial', [d.get('slot') for d in data], [None, None, 'partial'])
    return f


def check_failed_read_draws_no_filters(c, on):
    """A failed read counted nothing: the state chips would say "All 0" and the Summary | Full list switch has nothing to switch, so a
    failed tab draws neither, and a good read keeps both."""
    f = []
    bad403 = {'__status__': {'kind': 'Status', 'code': 403, 'message': 'forbidden'}}
    cases = (('obs-recon-list-card', lambda: recon_out(on, crds=bad403, lists={})[2], on),
             ('obs-components-list-card', lambda: gates.resolve(on.get('RESTAction', 'obs-components'), {}, {'deployments': bad403})[2], on),
             ('obs-errors-card', lambda: digest(c, rows=None, tot=None), c))
    for card, bad, chart in cases:
        w = wd(chart, 'Card', card, bad())
        ids = [i['resourceRefId'] for i in w['items']]
        expect(f, f'{card}: a failed read draws no filter chips', [i for i in ids if i.endswith('-chips')], [])
        expect(f, f'{card}: a failed read draws no view switch', w.get('extraRefId'), '')
    ok = wd(on, 'Card', 'obs-recon-list-card', recon_out(on)[2])
    expect(f, 'a good read keeps the chips and the switch', ([i['resourceRefId'] for i in ok['items']][0], ok.get('extraRefId')), ('obs-recon-state-chips', 'obs-recon-view'))
    return f


def check_failed_tab_shape(c, on):
    """A failed tab is one compact Alert across the full width, with no row of figures and no side column. A refused read draws no Retry (it
    would fail again) and says to ask an administrator; any other failure keeps Retry and the way on."""
    f = []
    s403 = {'__status__': {'kind': 'Status', 'code': 403, 'message': 'forbidden'}}
    s503 = {'__status__': {'kind': 'Status', 'code': 503, 'message': 'unavailable'}}
    good = gates.resolve(c.get('RESTAction', 'obs-components'), {}, {'deployments': DEPS})[2]
    for kind, resp, denied in (('refused', s403, True), ('unreachable', s503, False)):
        bad = gates.resolve(c.get('RESTAction', 'obs-components'), {}, {'deployments': resp})[2]
        a = wd(c, 'Alert', 'obs-components-unavailable', bad)
        expect(f, f'components {kind}: Retry only when it can help', [x['resourceRefId'] for x in a['actions']],
               [] if denied else ['obs-state-retry-components', 'obs-state-incidents', 'observability-ask-agentiko-secondary'])
        expect(f, f'components {kind}: a refused read names its own title key (not visible with the person\'s access), any other failure keeps the old one',
               a['titleKey'],
               'app.observability.components-state.title-denied' if denied else 'app.observability.components-state.title')
        r = wd(on, 'Alert', 'obs-reconciliation-unavailable', recon_out(on, crds=s403 if denied else s503, lists={})[2])
        expect(f, f'reconciliation {kind}: the same two titles',
               r['titleKey'],
               'app.observability.reconciliation-state.title-denied' if denied else 'app.observability.reconciliation-state.title')
        expect(f, f'components {kind}: the administrator line only when refused', [x['textKey'] for x in a['rowItems']], ['app.observability.state.ask-admin'] if denied else [])
        expect(f, f'components {kind}: no row of figures, the card has the whole row',
               ([x['resourceRefId'] for x in wd(c, 'Col', 'obs-tab-components', bad)['items']], [(x['resourceRefId'], x['size']) for x in wd(c, 'Row', 'obs-components-main', bad)['items']]),
               (['obs-sec-components-desc', 'obs-components-main'], [('obs-components-list-card', 24)]))
    expect(f, 'components read: the row of figures and the side column are back',
           ([x['resourceRefId'] for x in wd(c, 'Col', 'obs-tab-components', good)['items']], [(x['resourceRefId'], x['size']) for x in wd(c, 'Row', 'obs-components-main', good)['items']]),
           (['obs-sec-components-desc', 'obs-components-stats', 'obs-components-main'], [('obs-components-list-card', 16), ('obs-components-side', 8)]))
    return f


def check_slo_keys(c, on):
    """The SLO tab's computed sentences (window, note, detail, budget) name a catalog key and its params beside the English they fall back to."""
    f = []
    row = lambda svc, a, errs, calls, left: {'sli_service': svc, 'availability': str(a), 'sli_errors': str(errs), 'calls': str(calls), 'budget_remaining': str(left), 'days_with_data': '30'}
    resp = {'avail30': ch([row('snowplow', 0.9995, 5, 10000, 0.5), row('krateo-frontend', 0.99, 100, 10000, -1)]), 'burn1h': ch([{'sli_service': 'snowplow', 'burn_rate': '15'}])}
    _, _, out = gates.resolve(c.get('RESTAction', 'obs-slo'), {'range': '7d'}, resp)
    av = {a['key']: a for a in out['availability']}
    expect(f, '30 days: window, note and title by key', (out['window']['labelKey'], out['window']['labelParams']['range'], out['noteKey'], out['availTitleKey']),
           ('app.observability.slo-window.latency', '7d', 'app.observability.slo-note.30d', 'app.observability.slo-avail.title-30d'))
    expect(f, '30 days: the detail, with the burn above the paging line', (av['snowplow']['detailKey'], av['snowplow']['detailParams']['verdict'], av['snowplow']['detailParams']['hot'], av['snowplow']['detailParams']['burn'], av['snowplow']['detailParams']['unit']),
           ('app.observability.slo-line.30d', 'meets', 'yes', '15', 'calls'))
    expect(f, '30 days: the budget, left and spent', (av['snowplow']['budgetKey'], av['snowplow']['budgetParams']['left'], av['krateo-frontend']['budgetKey'], av['krateo-frontend']['detailParams']['burn']),
           ('app.observability.slo-budget.left', '50', 'app.observability.slo-budget.spent', 'none'))
    return f


def check_slo_trends(c, on):
    """The trend charts: only those with data, and one line for the rest (none, some, or a failed read)."""
    f = []
    def one(states):
        out = {'charts': {k: {'state': v} for k, v in zip(['uiP95', 'apiP95', 'apiFail', 'wfFail', 'wf4xx'], states)}}
        return out
    for label, states, ids, key in [
            ('none has data', ['noSamples'] * 5, [], 'app.observability.slo-trend.none'),
            ('some have', ['ok', 'noSamples', 'ok', 'noSamples', 'noSamples'], ['obs-slo-ui-p95-card', 'obs-slo-api-fail-card'], 'app.observability.slo-trend.some-none'),
            ('a read failed', ['ok', 'error', 'ok', 'noSamples', 'ok'], ['obs-slo-ui-p95-card', 'obs-slo-api-fail-card', 'obs-slo-wf-4xx-card'], 'app.observability.slo-trend.none-error')]:
        out = one(states)
        expect(f, f'{label}: the charts shown', items(on, 'Row', 'obs-slo-trend-cards', out), ids)
        expect(f, f'{label}: the line', wd(on, 'Paragraph', 'obs-slo-trend-none', out)['textKey'], key)
    expect(f, 'every chart has data: no line', items(on, 'Col', 'obs-slo-trends', one(['ok'] * 5)), ['obs-slo-trend-cards'])
    expect(f, 'no chart has data: only the line', items(on, 'Col', 'obs-slo-trends', one(['noSamples'] * 5)), ['obs-slo-trend-none'])
    return f


def check_traces_keys(c, on):
    f = []
    out = spans(c)
    st = {x['title']: x for x in out['stats']}
    expect(f, 'the tiles keep their captions keyed', (st['Errors']['detailKey'], st['Users']['detailKey']),
           ('app.observability.traces-tile.errors-detail', 'app.observability.traces-tile.users-detail'))
    return f


def check_wired_keys(c, on):
    """Computed text on the Reconciliation, Telemetry and Traces tabs names its catalog key and params next to the English it falls back to."""
    f = []
    _, _, rec = recon_out(on)
    st = {x['title']: x for x in rec['stats']}
    expect(f, 'tiles: kinds (plural) and the attention breakdown by key', (st['Compositions']['detailKey'], st['Compositions']['detailParams'], st['Needs attention']['detailKey'], st['Needs attention']['detailParams']),
           ('app.observability.recon-tile.kinds', {'count': 2}, 'app.observability.recon-tile.attention-failed-degraded-drift', {'failed': 1, 'degraded': 1, 'drift': 1}))
    expect(f, 'tiles: overdue with none in the window', (st['Reconcile overdue']['detailKey'], st['Reconcile overdue']['detailParams']), ('app.observability.recon-tile.overdue-never', {'count': 1}))
    foots = {r['name']: r['footKey'] for r in rec['rows']}
    expect(f, 'cards: footers by key (reconciled with p95, never)', (foots['portal'], foots['creating']),
           ('app.observability.recon-card.foot-reconciled-p95', 'app.observability.recon-card.foot-never'))
    expect(f, 'cards: the healthy sentence and a reason with no message are keyed', {r['name']: r['descriptionKey'] for r in rec['rows'] if r['name'] in ('portal', 'creating')},
           {'portal': 'app.observability.recon-card.healthy', 'creating': 'app.observability.recon-reason.creating'})
    return f


def check_authored(c, on):
    for chart, label in ((c, 'default'), (on, 'every flag')):
        for d in chart.docs:
            if d.get('apiVersion', '').startswith('widgets.') and d['metadata']['name'].startswith(('obs-', 'page-observability')):
                tbi.RESOLVED.append((f'{d["kind"]} {d["metadata"]["name"]} as rendered ({label})', copy.deepcopy(d)))
    return []


def check_latency_tables_stack(on):
    """At a phone's width the main figure of the three latency tables (p95, and with it "Too few samples") stays in view: the first column
    and p95 are never stacked, every other column stacks below 520 under the name, as the traces table does."""
    f = []
    for name, first in (('obs-reconcile-by-composition', 'name'), ('obs-reconcile-by-controller', 'controller'), ('obs-slo-latency', 'objective')):
        cols = on.get('Table', name)['spec']['widgetData']['columns']
        expect(f, f'{name}: the first column is the name', cols[0]['valueKey'], first)
        got = {c_['valueKey']: c_.get('stackBelow') for c_ in cols}
        want = {k: (None if k in (first, 'p95') else 520) for k in got}
        expect(f, f'{name}: stacking', got, want)
        # The spare width belongs to the first column (the name); p95 takes only what it needs. The two reconcile tables measure it (sizeToContent);
        # the SLO table's p95 also holds the longest empty-state sentence, which measured would leave the name 90 px on a phone, so it has a
        # width of its own and wraps. The stacked figures take only theirs.
        slo = name == 'obs-slo-latency'
        p95 = next(c_ for c_ in cols if c_['valueKey'] == 'p95')
        expect(f, f'{name}: p95 is sized to its text, or (SLO table) has its own width and wraps',
               (bool(p95.get('sizeToContent')), p95.get('width'), bool(p95.get('wrap'))), (False, 190, True) if slo else (True, None, False))
        others = {c_['valueKey']: bool(c_.get('sizeToContent')) for c_ in cols if c_['valueKey'] not in (first, 'p95')}
        expect(f, f'{name}: the stacked figures are sized to content', others, {k: True for k in others})
        expect(f, f'{name}: the name column takes the spare width (not sized, no fixed width)', (bool(cols[0].get('sizeToContent')), cols[0].get('width')), (False, None))
        if slo:
            expect(f, f'{name}: the name keeps a floor of its own', cols[0].get('minWidth'), 100)
    return f


def main():
    args = sys.argv[1:]
    crds_dir = args[args.index('--crds') + 1] if '--crds' in args else None
    if '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        floor, why = pinned.floor_of('observability-page')
        if floor is None:
            print(f'observability-page declares no usable frontend-crds floor: {why}')
            return 1
        print(f'validating against frontend-crds {floor}, the floor observability-page declares')
        crds_dir = os.path.join(pinned.unpack(floor), 'templates')
    c = traces.render()
    on = traces.render(values={'observability': {'reconcileTracing': True, 'snowplowSli': True}})
    docs = traces.render(values={'telemetryDocsUrl': 'https://docs.example/telemetry'})
    checks = [
        ('the page: header, toolbar (range | search), tabs', lambda: check_page(c, on)),
        ('the latency tables stack their secondary columns on a phone, p95 stays', lambda: check_latency_tables_stack(on)),
        ('filter-keys: every widget the root reaches declares them', lambda: check_filter_keys(c, on)),
        ('Reconciliation: the figures and their colours; failed and partial reads', lambda: check_recon_figures(c, on)),
        ('Reconciliation: the layout, the side, the cap', lambda: check_recon_layout(c, on)),
        ('Reconciliation: the cards and the full list', lambda: check_recon_cards_and_table(c, on)),
        ('Reconciliation: the chips, the scope and the search', lambda: check_recon_chips_and_search(c, on)),
        ('the search says what the tab shown searches', lambda: check_search_says_what_the_tab_searches(c)),
        ('the search check fails on a hint that says the same everywhere', lambda: check_search_hint_has_teeth(c)),
        ('Reconciliation and Traces rows have a real Open link', lambda: check_rows_have_a_real_open_link(c)),
        ('the Open link check fails on a list without it', lambda: check_rows_open_check_has_teeth(c)),
        ('Reconciliation: the reads', lambda: check_recon_query(on)),
        ('a stage that needs no userAccessFilter says why', lambda: check_asks_with_the_callers_rights_has_teeth(on)),
        ('every query a range chip drives reads the window the chip names', lambda: check_range_windows(on)),
        ('Telemetry: figures, errors as cards, the stream as the full list, the side, the search', lambda: check_telemetry(c, on)),
        ('Components: figures, chips, cards, the full list, the side, the search', lambda: check_components(c)),
        ('A caller who may list nothing gets "could not be read", not 0 (reconciliation and components)', lambda: check_refused_is_not_zero(c, on)),
        ('Traces: figures, status chips, cards, the full list, the side, the search', lambda: check_traces(c)),
        ('State tiles open their state chip\'s route; totals, metrics and failed reads do not', lambda: check_state_tiles(c, on)),
        ('Summary | Full list is the Segmented on each tab', lambda: check_view_switches(c)),
        ('Health strip: four tiles from the page\'s own reads; Declared vs Running with Drift; the Open link', lambda: check_health_strip_and_drift(c, on)),
        ('Declared against running as versions: older, newer, equal, pre-release, latest, digest, 1.10.0 against 1.9.0', lambda: check_version_verdicts(c, on)),
        ('A failed tab: one Alert across the card, no figures row, no side; refused = no Retry', lambda: check_failed_tab_shape(c, on)),
        ('A failed read draws no filter chips and no view switch', lambda: check_failed_read_draws_no_filters(c, on)),
        ('Failed or missing reads on the SLOs tab, the component page and the trace page say so, with a way forward', lambda: check_surface_states(c, docs)),
        ('Row menu: Restart and Scale disabled with a reason without patch access; scale-to-zero asks for the name', lambda: check_row_menu_access(c)),
        ('The Traces filter bar: Clear all only while a filter is set, keeping range and search', lambda: check_traces_clear_all(c)),
        ('The SLO trend charts: only those with data, one line for the rest', lambda: check_slo_trends(c, on)),
        ('The Traces tiles keep their keys', lambda: check_traces_keys(c, on)),
        ('The SLO sentences name their catalog keys and params', lambda: check_slo_keys(c, on)),
        ('Computed text names its catalog key and params (Reconciliation tiles, bars, cards)', lambda: check_wired_keys(c, on)),
        ('Reconciliation: a paused composition is neutral and never overdue', lambda: check_recon_paused(on)),
        ('SLOs and the SP tabs keep their layout', lambda: check_unchanged_tabs(c, on)),
        ('Resource usage: CPU and Memory apart, a replaced pod counted once, the window aligned', lambda: check_resource_usage(c)),
        ('Every chart names its unit on the y axis', lambda: check_axis_units(on)),
        ('SP charts draw their series under plain names', lambda: check_sp_series_names(on)),
        ('Reconcile throughput: every slot, no data apart from zero, the slot still filling', lambda: check_reconcile_slots(on)),
        ('A read that failed is not a zero, a none or a no-data line, and its control still is', lambda: check_failed_reads_are_not_numbers(on)),
        ('SP charts: the bucket holding now is partial, unsmoothed', lambda: check_sp_current_slot(on)),
    ]
    if crds_dir:
        checks.append(('(authored widgets queued for validation)', lambda: check_authored(c, on)))
    failed = 0
    for label, run in checks:
        try:
            problems = run()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {label}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(checks)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} widgets (rendered and resolved) validate against the CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
