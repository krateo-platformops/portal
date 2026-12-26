#!/usr/bin/env python3
"""
test-alerts-overview — /alerts as a dashboard (the incidents dashboard's layout, mockup A4), over the
chart's own jq.

WHAT IT GUARDS:
  - obs-alerts reads the Incidents too, through a stage filter that keeps only each incident's
    alert label, state and trigger time (an Incident is ~26 KB), for each alert's unresolved incidents and
    the incidents opened in the range;
  - the five figures over every alert: Firing (of N, red above 0), Not evaluated (gray above 0),
    Pending (blue above 0), OK (neutral), With unresolved incidents (red above 0, and how many
    incidents); the colour and the highlighted border are the data's (portal.tileDefs): a 0 is
    neutral and plain, a figure above 0 coloured and highlighted; with the incidents unread that
    figure is "—", never 0; with the alerts unread every figure is "—"; either orange and highlighted;
  - each figure opens the list filtered to what it counts, the route of its chip, every other param
    kept, zero or not; With unresolved incidents is ?status=open-incidents (a chip too): the alerts in any
    state with an unresolved incident, said when the incidents are unread; a failed read is not clickable;
  - ?range= (7d when absent): incidents opened per hour (24h) or per day (7d, 30d), ending now, and
    the five alerts that opened the most in the range, most first, each linking to its alert;
  - the donuts: by state (triage order) and by signal;
  - the layout: header (no subtitle; Ask Agentiko and New alert), range, figures, then the alerts
    card (state chips, cards or ?view=table the table, or a line when empty) on two thirds and the
    charts on one third, "Most incidents" only while there are any;
  - a card: the state as its tag ("Firing", gray while paused), the signal, "Firing since <time>" from
    status.stateSince (alert-provider 0.2.83), in UTC whatever its offset, "since: unknown" when it is
    absent or empty, never stateObservedAt and never now; a red triangle with the count of open
    incidents;
  - Ask Agentiko keeps every param and also offers to author a new alert; every widget declares the
    page's params.

Usage: test-alerts-overview.py [--crds DIR]. JQ=gojq runs the same on snowplow's engine.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import datetime
import importlib.util
import os
import sys
from urllib.parse import parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)
_spec = importlib.util.spec_from_file_location('counts', os.path.join(HERE, 'chart-counts.py'))
counts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(counts)

NOW = tbi.one_clock('ALERTS_OVERVIEW_NOW')   # ONE clock for the fixtures, the expectations and the filter's jq `now` (tbi.one_clock; the variable pins it)
KX = ['projects', 'status', 'range', 'view', 'q']


def ago(hours):
    return (NOW - datetime.timedelta(hours=hours)).strftime('%Y-%m-%dT%H:%M:%S.123456+00:00')


ABSENT = object()


def alert(name, state='OK', typ='Logs', ok_hours=None, synced=True, opens=None, since=ABSENT, observed=None, suppressed=None):
    st = {'state': state, 'type': typ}
    if since is not ABSENT:
        st['stateSince'] = since
    if observed:
        st['stateObservedAt'] = observed
    if synced:
        st['hyperdxAlertId'] = 'hdx-' + name
    if ok_hours is not None:
        st['okSince'] = ago(ok_hours)
    if opens:
        st['conditions'] = [{'type': 'OpensIncidents', 'status': opens[0], 'reason': opens[1], **({'message': opens[2]} if len(opens) > 2 else {})}]
    if suppressed:
        st['lastSuppressed'] = suppressed
    return {'metadata': {'name': name}, 'spec': {'displayName': name.replace('-', ' ').title(), 'description': 'watches ' + name,
                                                 'threshold': 1, 'thresholdType': 'above', 'interval': '5m'}, 'status': st}


def incident(name, alert_name, state, hours=1):
    return {'metadata': {'name': name, 'labels': {'observability.krateo.io/alert': alert_name}},
            'spec': {'alertRef': {'name': alert_name}, 'prompt': 'x' * 2000, 'triggeredAt': ago(hours)},
            'status': {'state': state, 'rootCause': {'statement': 'y' * 500}}}


# The firing alert as one already ALERT before alert-provider 0.2.83: no stateSince yet, but a
# stateObservedAt (the last observation), which must never stand in for it.
OBSERVED = (NOW - datetime.timedelta(minutes=3)).strftime('%Y-%m-%dT%H:%M:%S.123456+00:00')
ALERTS = [alert('reconcile-errors', 'ALERT', observed=OBSERVED), alert('orphan', 'OK', synced=False), alert('fresh', 'PENDING'),
          alert('cert-expiry', ok_hours=2), alert('job-failed', ok_hours=12), alert('old-recovery', ok_hours=40),
          alert('probe', ok_hours=900), alert('oom', ok_hours=900, typ='Metric', opens=('False', 'AggregatedValue')),
          alert('quiet-logs', ok_hours=900), alert('quiet-trace', ok_hours=900, typ='Traces')]
# Opened 1 h ago unless said: probe 5 (one 3 days ago), the rest one each; oom's second 20 days ago.
INCIDENTS = ([incident(f'p{i}', 'probe', 'Open', 72 if i == 4 else 1) for i in range(5)] + [incident('r1', 'reconcile-errors', 'Open'),
             incident('c1', 'cert-expiry', 'Open'), incident('o1', 'oom', 'Open'), incident('o2', 'oom', 'Resolved', 480),
             incident('q1', 'quiet-logs', 'Closed', 30)])


def resolve(extras, alerts=None, incidents=None, create=None, read=None, all_ns=False):
    r = {'alerts': {'items': ALERTS if alerts is None else alerts}}
    # the namespaces the caller may READ alerts in (the readNamespaces stage's raw answer); by default the namespaces the alerts are in
    if read is None:
        read = sorted({(a.get('metadata') or {}).get('namespace') for a in r['alerts']['items'] if (a.get('metadata') or {}).get('namespace')})
    r['listAll'] = {'allowed': bool(all_ns)}   # may the caller list alerts cluster-wide (the access stage's answer)
    if read != 'ERROR':
        r['readNamespaces'] = {'items': [{'metadata': {'name': n}} for n in read]}
    else:
        r['readNamespaces'] = 'ERROR'
    if create is not None:   # the namespaces the caller may create alerts in (the create probe's raw answer)
        r['createNamespaces'] = {'items': [{'metadata': {'name': n}} for n in create]}
    if incidents != 'ERROR':
        r['incidents'] = {'items': INCIDENTS if incidents is None else incidents}
    else:
        r['incidents'] = 'ERROR'
    return tbi.resolve(CH, 'obs-alerts', r, extras)


def w(kind, name, out, extras=None):
    return tbi.resolved_widget(CH, kind, name, out, extras or {}, f'{kind} {name}')['spec']['widgetData']


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def items(kind, name, out, extras=None):
    return [i['resourceRefId'] for i in w(kind, name, out, extras)['items']]


def check_incidents_read():
    f = []
    step = [s for s in CH.get('RESTAction', 'obs-alerts')['spec']['api'] if s['name'] == 'incidents'][0]
    kept = tbi.jq(step['filter'], {'incidents': {'items': INCIDENTS[:1]}})
    expect(f, 'the incidents stage keeps the alert, its namespace, the state and the trigger time only', kept,
           [{'alert': 'probe', 'ns': 'krateo-system', 'state': 'Open', 'at': INCIDENTS[0]['spec']['triggeredAt']}])
    expect(f, 'every namespace the caller may read (the cluster-wide list under a userAccessFilter), failures carried',
           (step['path'], step.get('userAccessFilter'), step.get('continueOnError'), step.get('errorKey')),
           ('/apis/observability.krateo.io/v1alpha1/incidents', {'verb': 'list', 'group': 'observability.krateo.io', 'resource': 'incidents', 'namespaceFrom': '.metadata.namespace'}, True, 'incidentsError'))
    astep = [s for s in CH.get('RESTAction', 'obs-alerts')['spec']['api'] if s['name'] == 'alerts'][0]
    expect(f, 'the alerts the same: no namespace in the path', (astep['path'], astep.get('userAccessFilter')),
           ('/apis/observability.krateo.io/v1alpha1/alerts', {'verb': 'list', 'group': 'observability.krateo.io', 'resource': 'alerts', 'namespaceFrom': '.metadata.namespace'}))
    out = resolve({'status': 'all'})
    open_by = {r['routeName']: r['openIncidents'] for r in out['rows']}
    expect(f, 'unresolved incidents per alert: Resolved and Closed do not count', {k: v for k, v in open_by.items() if v},
           {'probe': 5, 'reconcile-errors': 1, 'cert-expiry': 1, 'oom': 1})
    return f


def check_figures():
    f = []
    out = resolve({})
    expect(f, 'the five figures', [(s['title'], s['value'], s['caption'], s['tone']) for s in out['stats']],
           [('Firing', '1', 'of 10 alerts', 'alert'), ('Not evaluated', '1', 'no HyperDX alert linked', 'not-evaluated'),
            ('Pending', '1', 'not decided yet', 'pending'), ('OK', '7', 'of 10 alerts', 'ok'), ('With unresolved incidents', '4', '8 unresolved incidents', 'incident')])
    # A failed read leaves the list card holding one sentence: the card's heading would repeat the page's title, so it is empty; otherwise it is "Alerts".
    failed = tbi.resolve(CH, 'obs-alerts', {'alerts': 'ERROR', 'incidents': 'ERROR'}, {})
    card = lambda o: tbi.resolved_widget(CH, 'Card', 'alerts-list-card', o, {}, 'card')['spec']['widgetData']
    expect(f, 'the list card: no heading when the read failed, "Alerts" otherwise',
           ((card(failed).get('title'), card(failed).get('titleKey')), (card(out).get('title'), card(out).get('titleKey'))),
           (('', ''), ('Alerts', 'app.alerts.cards.list')))
    # One unresolved incident per alert: the figure and its second line would say the same number twice, so there is no second line.
    one = resolve({}, incidents=[incident('r1', 'reconcile-errors', 'Open'), incident('c1', 'cert-expiry', 'Open')])
    tile = next(x for x in one['stats'] if x['title'] == 'With unresolved incidents')
    expect(f, 'as many incidents as alerts: no second line', (tile['value'], tile['caption'], tile['detail'], tile.get('detailKey')), ('2', '', '', None))
    # The colour and the border are the data's (portal.tileDefs): the Listy reads `color` with no
    # map and `highlight`, so only a figure above 0 that counts something wrong stands out.
    tpl = w('Listy', 'alerts-stats', out)['itemTemplate']
    expect(f, 'the strip takes colour and border from the data', (tpl['color'], tpl.get('highlight')), ({'value': '{color}'}, '{highlight}'))
    cmap = w('Listy', 'alerts-cards', out)['itemTemplate']['color']['map']
    look = lambda o: [(s['title'], s['color'], s['highlight']) for s in o['stats']]
    expect(f, 'above 0, each alarm figure wears its card colour, highlighted; OK neutral', look(out),
           [('Firing', cmap['alert'], True), ('Not evaluated', cmap['not-evaluated'], True), ('Pending', cmap['pending'], True),
            ('OK', '', False), ('With unresolved incidents', 'red', True)])
    zero = resolve({}, [alert('a', 'OK')], incidents=[])
    expect(f, 'a quiet page: every 0 neutral and plain, never red or orange', [(s['value'], s['color'], s['highlight']) for s in zero['stats']],
           [('0', '', False)] * 3 + [('1', '', False), ('0', '', False)])
    three = resolve({}, [alert(f'f{i}', 'ALERT') for i in range(3)], incidents=[])
    expect(f, 'the same tile at 3: red and highlighted', look(three)[0], ('Firing', 'red', True))
    out = resolve({}, incidents='ERROR')
    expect(f, 'incidents unread: that figure is a dash, said, orange and highlighted', out['stats'][4],
           {'title': 'With unresolved incidents', 'titleKey': 'app.alerts.stats.title-open-incidents', 'value': '', 'caption': 'the incidents could not be read',
            'detail': 'the incidents could not be read', 'detailKey': 'app.alerts.stats.detail-incidents-unread', 'tone': 'unread', 'route': '',
            'color': 'orange', 'highlight': True})
    expect(f, 'incidents unread: no trend, no top list', (out['incidentTrend'], out['topIncidents']), ([], []))
    ra = CH.get('RESTAction', 'obs-alerts')
    failed = tbi.jq(ra['spec']['filter'], {'alertsError': ['dial tcp: i/o timeout'], 'incidents': []})
    expect(f, 'alerts unread: every figure a dash, orange and highlighted', {(s['value'], s['caption'], s['color'], s['highlight']) for s in failed['stats']},
           {('', 'could not be read', 'orange', True)})
    para = w('Paragraph', 'alerts-empty', failed)
    expect(f, 'alerts unread: said, as a warning', (para['textKey'], para['type']),
           ('app.alerts.empty.read-failed', 'warning'))
    return f


def check_charts():
    f = []
    for rng, unit, n, opened in (('24h', 'hour', 24, 7), ('7d', 'day', 7, 9), ('30d', 'day', 30, 10)):
        out = resolve({'range': rng})
        pts = out['incidentTrend']
        expect(f, f'{rng}: one point per {unit}, ending now', (len(pts), out['trendUnit'],
               pts[-1]['t'] <= NOW.timestamp() < pts[-1]['t'] + (3600 if unit == 'hour' else 86400)), (n, unit, True))
        expect(f, f'{rng}: the incidents opened in it', sum(p['v'] for p in pts), opened)
        bars = w('BarChart', 'alerts-incident-trend', out, {'range': rng})
        expect(f, f'{rng}: the chart labels {unit}s', bars['xTimeUnit'], unit)
        f += counts.problems(f'{rng}: Incidents opened', bars, title='incidents', colors={'Incidents opened': 'red'},
                             resolve_rows=lambda rows, out=out: w('BarChart', 'alerts-incident-trend', dict(out, incidentTrend=rows)))
    top = resolve({})['topIncidents']
    expect(f, '7d: most incidents, most first, linked, bars against the first', [(t['name'], t['count'], t['percent'], t['href']) for t in top],
           [('Probe', '5', 100, '/alerts/krateo-system/probe'), ('Cert Expiry', '1', 20, '/alerts/krateo-system/cert-expiry'),
            ('Oom', '1', 20, '/alerts/krateo-system/oom'), ('Quiet Logs', '1', 20, '/alerts/krateo-system/quiet-logs'),
            ('Reconcile Errors', '1', 20, '/alerts/krateo-system/reconcile-errors')])
    expect(f, '24h: what is older drops out', [t['name'] for t in resolve({'range': '24h'})['topIncidents']],
           ['Probe', 'Cert Expiry', 'Oom', 'Reconcile Errors'])
    out = resolve({})
    expect(f, 'by state, triage order', w('PieChart', 'alerts-by-state', out)['data'],
           [{'state': 'Firing', 'count': 1}, {'state': 'Not evaluated', 'count': 1}, {'state': 'Pending', 'count': 1}, {'state': 'OK', 'count': 7}])
    expect(f, 'by signal, most first', w('PieChart', 'alerts-by-signal', out)['data'],
           [{'signal': 'Logs', 'count': 8}, {'signal': 'Metric', 'count': 1}, {'signal': 'Traces', 'count': 1}])
    # A provider that writes the signal in lower case must not draw a slice the colorMap does not name.
    mixed = resolve({}, [alert('a', 'OK', typ='logs'), alert('b', 'OK', typ='Logs'), alert('c', 'OK', typ='METRIC'), alert('d', 'OK', typ='')], incidents=[])
    sig = w('PieChart', 'alerts-by-signal', mixed)['data']
    expect(f, 'by signal: one spelling per signal, whatever case the provider wrote', sig,
           [{'signal': 'Logs', 'count': 2}, {'signal': 'Metric', 'count': 1}, {'signal': 'Unknown', 'count': 1}])
    cmap = CH.get('PieChart', 'alerts-by-signal')['spec']['widgetData']['colorMap']
    expect(f, 'by signal: every slice has a colour', [x['signal'] for x in sig if x['signal'] not in cmap], [])
    # the words are the catalog's (rangeKey, ALR-2); the literal beside is the neutral English fallback
    expect(f, 'the range on the chart cards', (w('Card', 'alerts-incident-trend-card', out)['extraKey'], w('Card', 'alerts-top-incidents-card', out)['extraKey']),
           ('app.alerts.cards.range-7d', 'app.alerts.cards.range-7d'))
    return f


def check_search():
    f = []
    out = resolve({'status': 'all', 'q': ' PROBE '})
    expect(f, 'by name, case-insensitive, trimmed', (out['q'], [r['routeName'] for r in out['rows']], out['counts']['all']), ('PROBE', ['probe'], 1))
    expect(f, 'by signal type and description too',
           ([r['routeName'] for r in resolve({'status': 'all', 'q': 'traces'})['rows']], [r['routeName'] for r in resolve({'status': 'all', 'q': 'watches oom'})['rows']]),
           (['quiet-trace'], ['oom']))
    expect(f, 'the figures and the donut follow it', ([s['value'] for s in out['stats']], w('PieChart', 'alerts-by-state', out, {'status': 'all', 'q': 'PROBE'})['data']),
           (['0', '0', '0', '1', '1'], [{'state': 'OK', 'count': 1}]))
    expect(f, 'the incident charts are not searched', (out['incidentTrend'], out['topIncidents']),
           (resolve({'status': 'all'})['incidentTrend'], resolve({'status': 'all'})['topIncidents']))
    expect(f, 'every route keeps it', [c['route'] for c in out['chips']][:2],
           ['/alerts?status=all&q=PROBE', '/alerts?q=PROBE'])
    ex = {'status': 'ok', 'q': 'cert'}
    path = w('Button', 'alerts-ask-agentiko', resolve(ex), ex)['actions']['navigate'][0]['path']
    params = parse_qs(path.partition('?')[2])
    starts = 'Review my observability alerts in the view on screen (State: OK, Search: "cert"): 1 alert —'
    expect(f, 'Ask keeps it and the prompt names it', (params['q'], params['ask'][0][:len(starts)]), (['cert'], starts))
    none = resolve({'q': 'zzz'})
    expect(f, 'nothing matches: said', (w('Paragraph', 'alerts-empty', none, {'q': 'zzz'})['textKey'], w('Paragraph', 'alerts-empty', none, {'q': 'zzz'})['textParams']['q']), ('app.alerts.empty.no-match', 'zzz'))
    expect(f, 'no alert at all while the picked state is Firing: it says there are none, not "all 0 alerts are quiet"', w('Paragraph', 'alerts-empty', dict(none, q=''), {'status': 'alert'})['textKey'], 'app.alerts.empty.none')
    return f


def check_layout():
    f = []
    out = resolve({})
    expect(f, 'the page: the alerts directly under the figures, the charts below them', items('Flex', 'page-alerts', out), ['alerts-page-header', 'alerts-scope', 'alerts-toolbar', 'alerts-active-search', 'alerts-stats', 'alerts-list-card', 'alerts-charts'])
    expect(f, 'the header: Ask, drafts, New alert', items('PageHeader', 'alerts-page-header', out), ['alerts-ask-agentiko', 'alerts-drafts', 'alerts-new'])
    # A failed read: the header and the one card that says so; no figures, no time range, no charts, no New alert.
    unread = tbi.jq(CH.get('RESTAction', 'obs-alerts')['spec']['filter'], {'alertsError': ['dial tcp: i/o timeout'], 'incidents': []})
    expect(f, 'alerts unread: the page is the header and the alerts card', items('Flex', 'page-alerts', unread), ['alerts-page-header', 'alerts-list-card'])
    expect(f, 'alerts unread: the header offers Ask Agentiko only', items('PageHeader', 'alerts-page-header', unread), ['alerts-ask-agentiko'])
    expect(f, 'alerts unread: the card holds the sentence, no chips, no view switch',
           (items('Card', 'alerts-list-card', unread), w('Card', 'alerts-list-card', unread)['extraRefId']), (['alerts-empty'], ''))
    # No alert at all (not a filter that finds none): the header and the one card, with no figures, range, search, charts, chips, view switch or New alert.
    none = resolve({}, [], incidents=[], create=['krateo-system'], read=['krateo-system'])
    expect(f, 'no alert at all: the page is the header, the scope line and the one card', items('Flex', 'page-alerts', none), ['alerts-page-header', 'alerts-scope', 'alerts-list-card'])
    expect(f, 'no alert at all: the header keeps its actions, as the frame draws it', items('PageHeader', 'alerts-page-header', none), ['alerts-ask-agentiko', 'alerts-drafts', 'alerts-new'])
    nh = w('PageHeader', 'alerts-page-header', none)
    expect(f, 'no alert at all: the header says "0 alerts" (the count line)', (nh.get('subtitleKey'), nh.get('subtitleParams')), ('app.alerts.header.line', {'total': 0, 'firing': 0}))
    expect(f, 'no alert at all: the card has no chips and no view switch', (items('Card', 'alerts-list-card', none), w('Card', 'alerts-list-card', none)['extraRefId']),
           (['alerts-empty-intro', 'alerts-empty-actions', 'alerts-empty-services'], ''))
    bar = w('Row', 'alerts-toolbar', out)
    expect(f, 'the toolbar: the range left, the search in a quarter (as on /marketplace), stacked when narrow',
           [(i['resourceRefId'], i['size'], i['xs']) for i in bar['items']], [('alerts-range-group', 18, 24), ('alerts-search-wrap', 6, 24)])
    expect(f, 'the search wrap holds the search', items('Flex', 'alerts-search-wrap', out), ['alerts-search'])
    search = w('Input', 'alerts-search', out)
    expect(f, 'the search writes ?q= on Enter, at the standard size', (search['queryParam'], search['allowClear'], search['size']), ('q', True, 'middle'))
    card = w('Card', 'alerts-list-card', out)
    expect(f, 'the alerts card: chips then cards; Summary | Full list top right', ([i['resourceRefId'] for i in card['items']], card['extraRefId']),
           (['alerts-status-chips', 'alerts-cards'], 'alerts-view'))
    # The range and the view are URL-bound Segmented: the frontend writes the param and keeps every
    # other one, so the chart owns only the param, the options and the default (obs-alerts' own).
    rng = w('Segmented', 'alerts-range', out)
    expect(f, 'the range: ?range=, 24h 7d 30d, 7d when absent (as obs-alerts reads it)',
           (rng['queryParam'], [o['value'] for o in rng['options']], rng['defaultValue']), ('range', ['24h', '7d', '30d'], '7d'))
    view = w('Segmented', 'alerts-view', out)
    expect(f, 'the view: "Summary" and "Full list" on ?view=, Summary when absent',
           (view['queryParam'], [(o['value'], o['label']) for o in view['options']], view['defaultValue']),
           ('view', [('summary', 'Summary'), ('table', 'Full list')], 'summary'))
    expect(f, 'obs-alerts no longer builds view or range routes', ('viewChips' in out, 'rangeChips' in out), (False, False))
    expect(f, 'the charts, "Most incidents" while there are any', items('Row', 'alerts-charts', out),
           ['alerts-by-state-card', 'alerts-by-signal-card', 'alerts-incident-trend-card', 'alerts-top-incidents-card'])
    expect(f, 'no incident in the range: no "Most incidents"', items('Row', 'alerts-charts', resolve({}, incidents=[])),
           ['alerts-by-state-card', 'alerts-by-signal-card', 'alerts-incident-trend-card'])
    quiet = resolve({}, [a for a in ALERTS if a['status']['state'] == 'OK' and a['status'].get('hyperdxAlertId')], incidents=[])
    expect(f, 'nothing firing: the line in place of the cards', (items('Card', 'alerts-list-card', quiet), (w('Paragraph', 'alerts-empty', quiet)['textKey'], w('Paragraph', 'alerts-empty', quiet)['textParams']['total'])),
           (['alerts-status-chips', 'alerts-empty'], ('app.alerts.empty.quiet', 7)))
    ex = {'status': 'ok', 'view': 'table'}
    t = resolve(ex)
    expect(f, '?view=table: the table, in the picked state', (items('Card', 'alerts-list-card', t, ex),
           [{c['valueKey']: c['stringValue'] for c in r}['name'] for r in w('Table', 'obs-alerts', t, ex)['dataSource']][:2]),
           (['alerts-status-chips', 'obs-alerts'], ['Cert Expiry', 'Job Failed']))
    for kind, name in (('Flex', 'alerts-range-group'), ('Paragraph', 'alerts-range-label'), ('Segmented', 'alerts-range'),
                       ('Listy', 'alerts-stats'), ('Segmented', 'alerts-view'), ('Card', 'alerts-by-state-card'),
                       ('Card', 'alerts-by-signal-card'), ('Card', 'alerts-top-incidents-card'), ('Listy', 'alerts-top-incidents')):
        w(kind, name, out)
    return f


def card_foot(alerts):
    return w('Listy', 'alerts-cards', resolve({}, alerts, incidents=[]))['dataSource'][0]['foot']


def check_cards():
    f = []
    out = resolve({'status': 'all'})
    cards = w('Listy', 'alerts-cards', out, {'status': 'all'})
    tpl = cards['itemTemplate']
    # antd takes the value of the widest matching breakpoint even when it is unset, so every breakpoint is named: two columns from lg, one below.
    expect(f, 'the cards: two columns from lg, one below, every breakpoint named', {k: cards['grid'].get(k) for k in ('xs', 'sm', 'md', 'lg', 'xl', 'xxl')},
           {'xs': 1, 'sm': 1, 'md': 1, 'lg': 2, 'xl': 2, 'xxl': 2})
    expect(f, 'a card per alert, opening it', (tpl['rowVariant'], tpl['navigateTo'], tpl['secondaryText']),
           ('card', '/alerts/{routeNs}/{routeName}', '{tag}'))
    by = {c['routeName']: c for c in cards['dataSource']}
    expect(f, 'triage order', [c['routeName'] for c in cards['dataSource']][:3], ['reconcile-errors', 'orphan', 'fresh'])
    expect(f, 'labels and tones', [(by[n]['tag'], by[n]['tone']) for n in ('reconcile-errors', 'orphan', 'fresh', 'probe')],
           [('Firing', 'alert'), ('Not evaluated', 'not-evaluated'), ('Pending', 'pending'), ('OK', 'ok')])
    expect(f, 'a red triangle with the count of unresolved incidents', [(by[n]['incidentIcon'], by[n]['incidentTip']) for n in ('probe', 'oom', 'quiet-logs')],
           [('fa-triangle-exclamation', '5 unresolved incidents'), ('fa-triangle-exclamation', '1 unresolved incident'), ('', '')])
    paused = alert('p', 'ALERT')
    paused['metadata']['annotations'] = {'krateo.io/paused': 'true'}
    c = w('Listy', 'alerts-cards', resolve({'status': 'all'}, [paused], incidents=[]))['dataSource'][0]
    expect(f, 'paused: a state of its own, in gray, with its own word', (c['tag'], c['tone'], c['tagKey'], c['tagParams']), ('Paused', 'paused', 'app.alerts.detail.tag-paused', {}))
    # The signal tag is the chart's word for it (app.alerts.signal.*), so it reads "Log" in Italian as the chart does; with several namespaces the same words follow with the namespace.
    kinds = [alert('l', typ='Logs'), alert('m', typ='Metric'), alert('t', typ='Traces'), alert('v', typ='LogValue'), alert('u', typ='')]
    sig = {c['routeName']: (c['typeTagKey'], c['typeTagParams']) for c in w('Listy', 'alerts-cards', resolve({'status': 'all'}, kinds, incidents=[]))['dataSource']}
    expect(f, 'the signal tag is keyed like the chart', sig, {'l': ('app.alerts.signal.logs', {}), 'm': ('app.alerts.signal.metric', {}), 't': ('app.alerts.signal.traces', {}), 'v': ('app.alerts.signal.log-value', {}), 'u': ('', {})})
    other = alert('o', typ='Logs')
    other['metadata']['namespace'] = 'team-b'
    many = {c['routeName']: (c['typeTagKey'], c['typeTagParams']) for c in w('Listy', 'alerts-cards', resolve({'status': 'all'}, [alert('l', typ='Logs'), other], incidents=[]))['dataSource']}
    expect(f, 'with several namespaces the tag keeps the signal word and adds the namespace', many['o'], ('app.alerts.cards.signal-in', {'signal': 'logs', 'namespace': 'team-b'}))
    obs = '2026-11-14T08:22:39.886675+00:00'
    for label, since, want in (('fractional, +00:00', '2026-11-13T21:05:07.123456+00:00', 'Firing since {moment:2026-11-13T21:05:00Z}'),
                               ('Z', '2026-11-13T21:05:07Z', 'Firing since {moment:2026-11-13T21:05:00Z}'),
                               ('another offset, shown in UTC', '2026-11-13T23:05:07+02:00', 'Firing since {moment:2026-11-13T21:05:00Z}'),
                               ('empty', '', 'since: unknown'),
                               ('absent', ABSENT, 'since: unknown')):
        foot = card_foot([alert('a', 'ALERT', since=since, observed=obs)])
        expect(f, f'stateSince {label}', foot, want + '')
        expect(f, f'stateSince {label}: never the last observation', '08:22' in foot, False)
    row = resolve({}, [alert('a', 'ALERT', since='2026-11-13T21:05:07Z')], incidents=[])['rows'][0]
    expect(f, 'the RA keeps the raw value and its UTC form', (row['stateSince'], row['stateSinceUtc']), ('2026-11-13T21:05:07Z', '2026-11-13 21:05 UTC'))
    return f


def check_header_and_asks():
    f = []
    hdr = w('PageHeader', 'alerts-page-header', resolve({}))
    expect(f, 'header: Ask, Your drafts (ALR-3) and New (one Agentiko button, decided 2026-11-14)', [i['resourceRefId'] for i in hdr['items']],
           ['alerts-ask-agentiko', 'alerts-drafts', 'alerts-new'])
    base = resolve({})
    hl = base.get('headerLine')
    expect(f, 'header: the line is the catalog message with the total and the firing count', (hdr.get('subtitleKey', ''), hdr.get('subtitleParams', {})),
           ('', {}) if hl is None else ('app.alerts.header.line', {'total': hl['total'], 'firing': hl['firing']}))
    expect(f, 'header: a search or a state chip does not change it', resolve({'q': 'zzz-no-such-alert', 'status': 'ok'}).get('headerLine'), hl)
    ex = {'projects': 'krateo-system', 'status': 'ok', 'range': '30d', 'view': 'table'}
    out = resolve(ex)
    path = w('Button', 'alerts-ask-agentiko', out, ex)['actions']['navigate'][0]['path']
    params = parse_qs(path.partition('?')[2])
    expect(f, 'every param kept, in the page order', [k for k in params], ['projects', 'status', 'range', 'view', 'ask'])
    starts = 'Review my observability alerts in the view on screen (State: OK): 7 alerts — 0 firing,'
    expect(f, 'the prompt names the state', params['ask'][0][:len(starts)], starts)
    author = ' If I want a new alert instead, help me author it: what to watch (the telemetry query), the threshold and comparison, and the evaluation interval, then create it once I confirm.'
    expect(f, 'Ask also offers to author a new alert', params['ask'][0].endswith(author), True)
    path = w('Button', 'alerts-ask-agentiko', resolve({'status': 'all'}, incidents='ERROR'), {'status': 'all'})['actions']['navigate'][0]['path']
    prompt = parse_qs(path.partition('?')[2])['ask'][0]
    expect(f, 'incidents unread: the prompt says so, never "no unresolved incidents"',
           ('the incidents could not be read' in prompt, 'with unresolved incidents (' in prompt), (True, False))
    return f


def check_filter_keys():
    f = []
    expect(f, 'the root names them', CH.get('Flex', 'page-alerts')['metadata']['annotations'].get('krateo.io/filter-keys'), ','.join(KX))
    for d in CH.docs:
        n = d.get('metadata', {}).get('name', '')
        if d.get('apiVersion', '').startswith('widgets.templates.krateo.io/') and (n.startswith('alerts-') or n in ('page-alerts', 'obs-alerts')):
            expect(f, f'{d["kind"]} {n} declares every page param', d['spec'].get('keyExtras'), KX)
    return f


def check_full_list_shows_all():
    f = []
    act = lambda o: [c['label'] for c in o['chips'] if c['active']]
    out = resolve({'view': 'table'})
    expect(f, 'Full list with no ?status shows every alert', (out['status'], out['matched'], out['counts']['all']), ('all', 10, 10))
    expect(f, 'Full list with no ?status: All is the active chip', act(out), ['All'])
    out = resolve({})
    expect(f, 'Summary with no ?status still defaults to Firing', (out['status'], out['matched'], act(out)), ('alert', 1, ['Firing']))
    out = resolve({'view': 'table', 'status': 'ok'})
    expect(f, 'Full list with ?status=ok: the picked state applies and is active', (out['matched'], act(out)), (7, ['OK']))
    # The view Segmented keeps ?status across the switch: an explicit state applies on both views.
    expect(f, 'an explicit status applies on the Summary too', (resolve({'status': 'ok'})['matched'], act(resolve({'status': 'ok'}))), (7, ['OK']))
    out = resolve({'view': 'table', 'status': 'alert'})
    expect(f, 'Full list with ?status=alert: Firing applies and is active', (out['matched'], act(out)), (1, ['Firing']))
    expect(f, 'Full list -> Summary keeps ?status=alert: the Summary default, the same alerts',
           (resolve({'status': 'alert'})['matched'], resolve({})['matched']), (1, 1))
    chips = {c['label']: c['route'] for c in resolve({'view': 'table'})['chips']}
    expect(f, 'Full list: the Firing chip names its state, the All chip is the default and leaves it out',
           (chips['Firing'], chips['All']), ('/alerts?status=alert&view=table', '/alerts?view=table'))
    return f


def check_tile_routes():
    f = []
    ex = {'projects': 'krateo-system', 'status': 'ok', 'range': '30d', 'view': 'table', 'q': 'o'}
    out = resolve(ex)
    chip = {c['label']: c['route'] for c in out['chips']}
    expect(f, 'each figure routes as its chip (q, view, range, projects kept)', [(s['title'], s['route']) for s in out['stats']],
           [(t, chip[c]) for t, c in (('Firing', 'Firing'), ('Not evaluated', 'Not evaluated'), ('Pending', 'Pending'), ('OK', 'OK'), ('With unresolved incidents', 'With unresolved incidents'))])
    expect(f, 'Firing is the Summary default, not the Full list one: it is named in the table view; With unresolved incidents is a status value',
           (out['stats'][0]['route'], out['stats'][4]['route']),
           ('/alerts?projects=krateo-system&status=alert&range=30d&view=table&q=o', '/alerts?projects=krateo-system&status=open-incidents&range=30d&view=table&q=o'))
    zero = resolve({}, [alert('a', 'OK')], incidents=[])
    expect(f, 'a zero figure still routes', [(s['value'], s['route']) for s in zero['stats']],
           [('0', '/alerts'), ('0', '/alerts?status=not-evaluated'), ('0', '/alerts?status=pending'), ('1', '/alerts?status=ok'),
            ('0', '/alerts?status=open-incidents')])
    ex = {'status': 'Open-Incidents'}
    wi = resolve(ex)
    expect(f, 'open-incidents: the alerts with one, any state, in triage order; its chip active',
           ([r['routeName'] for r in wi['rows']], [c['label'] for c in wi['chips'] if c['active']], wi['counts']),
           (['reconcile-errors', 'cert-expiry', 'oom', 'probe'], ['With unresolved incidents'], resolve({})['counts']))
    path = w('Button', 'alerts-ask-agentiko', wi, ex)['actions']['navigate'][0]['path']
    starts = 'Review my observability alerts in the view on screen (With unresolved incidents): 4 alerts —'
    expect(f, 'open-incidents: the prompt names it', parse_qs(path.partition('?')[2])['ask'][0][:len(starts)], starts)
    none = resolve(ex, incidents=[])
    para = w('Paragraph', 'alerts-empty', none, ex)
    expect(f, 'open-incidents, none: said', (none['rows'], para['textKey'], para['type']), ([], 'app.alerts.empty.none-with-incident', 'secondary'))
    unread = resolve(ex, incidents='ERROR')
    para = w('Paragraph', 'alerts-empty', unread, ex)
    expect(f, 'open-incidents, incidents unread: said as a warning, no chip, no route',
           (unread['rows'], para['textKey'], para['type'], [c['label'] for c in unread['chips']][-1], unread['stats'][4]['route']),
           ([], 'app.alerts.empty.incidents-unread', 'warning', 'OK', ''))
    ra = CH.get('RESTAction', 'obs-alerts')
    failed = tbi.jq(ra['spec']['filter'], {'alertsError': ['dial tcp: i/o timeout'], 'incidents': []})
    expect(f, 'alerts unread: no figure is clickable', [s['route'] for s in failed['stats']], [''] * 5)
    tpl = w('Listy', 'alerts-stats', out, ex)['itemTemplate']
    expect(f, 'the figures navigate to their route', (tpl['rowVariant'], tpl['navigateTo']), ('statistic', '{route}'))
    return f



def in_ns(obj, ns):
    return dict(obj, metadata=dict(obj['metadata'], namespace=ns))


def check_tenant_and_admin_namespaces():
    f = []
    a_alerts = [in_ns(alert('probe', 'ALERT'), 'team-a')]
    b_alerts = [in_ns(alert('probe', 'ALERT'), 'team-b'), in_ns(alert('b-only', 'ALERT'), 'team-b')]
    a_inc = [in_ns(incident('a1', 'probe', 'Open'), 'team-a')]
    b_inc = [in_ns(incident('b1', 'probe', 'Open'), 'team-b'), in_ns(incident('b2', 'probe', 'Open'), 'team-b'), in_ns(incident('b3', 'b-only', 'Open'), 'team-b')]
    keep = lambda items, ns: [i for i in items if i['metadata']['namespace'] in ns]   # what the userAccessFilter does
    tenant = resolve({'status': 'all'}, alerts=keep(a_alerts + b_alerts, {'team-a'}), incidents=keep(a_inc + b_inc, {'team-a'}))
    expect(f, 'a tenant: only its own alert, with its own one open incident', [(r['routeNs'], r['routeName'], r['openIncidents']) for r in tenant['rows']], [('team-a', 'probe', 1)])
    expect(f, 'a tenant: the incident trend counts its own incident only', sum(p['v'] for p in tenant['incidentTrend']), 1)
    expect(f, 'a tenant: no other namespace anywhere in the output', 'team-b' in repr(tenant), False)
    admin = resolve({'status': 'all'}, alerts=a_alerts + b_alerts, incidents=a_inc + b_inc)
    expect(f, 'an administrator: every namespace; the same alert name in two namespaces keeps its own incidents',
           sorted((r['routeNs'], r['routeName'], r['openIncidents']) for r in admin['rows']), [('team-a', 'probe', 1), ('team-b', 'b-only', 1), ('team-b', 'probe', 2)])
    expect(f, 'Most incidents: per namespace and alert, linked to its own alert', [(t['name'], t['count'], t['href']) for t in admin['topIncidents']][:3],
           [('Probe', '2', '/alerts/team-b/probe'), ('Probe', '1', '/alerts/team-a/probe'), ('B Only', '1', '/alerts/team-b/b-only')])
    expect(f, 'a tenant: the page names its namespace (a catalog message) and the card carries no namespace tag',
           (tenant['scope'], w('Paragraph', 'alerts-scope', tenant)['textKey'], w('Paragraph', 'alerts-scope', tenant)['textParams'], w('Listy', 'alerts-cards', tenant)['dataSource'][0]['typeTag']),
           ({'kind': 'one', 'namespace': 'team-a', 'name': 'team-a', 'count': 1}, 'app.alerts.scope.one-named', {'namespace': 'team-a', 'name': 'team-a', 'count': 1}, 'Logs'))
    expect(f, 'an administrator: several namespaces are counted, and each card names its own',
           (admin['scope'], sorted(c['typeTag'] for c in w('Listy', 'alerts-cards', admin)['dataSource'])), ({'kind': 'many', 'namespace': '', 'count': 2}, ['Logs · team-a', 'Logs · team-b', 'Logs · team-b']))
    # the control: without the filter a tenant's page would hold the other namespace's alerts
    leak = resolve({'status': 'all'}, alerts=a_alerts + b_alerts, incidents=a_inc + b_inc)
    expect(f, 'control: unfiltered, the other namespace is there', any(r['routeNs'] == 'team-b' for r in leak['rows']), True)
    return f


def check_maintenance_and_unknown_reasons():
    f = []
    # The CURRENT window is status.suppressedBy (alert-provider 0.2.99); the condition's message is never parsed, lastSuppressed is history.
    MSG = 'suppressed for maintenance: from-the-message'
    MW = ('False', 'MaintenanceWindow', MSG)
    rows = lambda *al: {r['routeName']: r for r in resolve({'status': 'all'}, alerts=list(al), incidents=[])['rows']}
    def sup(name, by, msg=MSG):
        a = alert(name, 'ALERT', opens=('False', 'MaintenanceWindow', msg))
        if by is not None:
            a['status']['suppressedBy'] = by
        return a
    past = alert('past-only', 'ALERT', opens=MW, suppressed={'window': 'a-past-one', 'at': '2026-12-18T01:00:00Z'})
    r = rows(sup('in-window', {'window': 'nightly-scale-down'}),
             sup('with-until', {'window': 'nightly-scale-down', 'until': '2026-12-19T03:00:00Z'}),
             sup('no-field', None),
             sup('says-else', None, 'the provider says something else'),
             past,
             alert('after', 'OK', opens=('True', 'Available'), suppressed={'window': 'nightly-scale-down', 'at': '2026-12-18T01:00:00Z'}),
             alert('odd', 'ALERT', opens=('False', 'SomethingNew', 'because the provider says so')),
             alert('odd-bare', 'ALERT', opens=('False', 'SomethingNew')),
             alert('metric', 'ALERT', typ='Metric', opens=('False', 'AggregatedValue')),
             alert('held', 'ALERT', opens=('False', 'Paused')))
    expect(f, 'a window still open: "No · maintenance: <window>" from suppressedBy.window, no until', (r['in-window']['incidents'], r['in-window']['incidentsKey'], r['in-window']['incidentsParams']),
           ('No · maintenance: nightly-scale-down', 'app.alerts.incidents.no', {'why': 'maintenance', 'window': 'nightly-scale-down', 'until': '', 'message': MSG}))
    expect(f, 'a window with until: the until key and the instant as a moment token', (r['with-until']['incidentsKey'], r['with-until']['incidentsParams']),
           ('app.alerts.incidents.no-until', {'why': 'maintenance', 'window': 'nightly-scale-down', 'until': '{moment:2026-12-19T03:00:00Z}', 'message': MSG}))
    expect(f, 'MaintenanceWindow with no suppressedBy invents no window: a bare No', (r['no-field']['incidents'], r['no-field']['incidentsParams']['why'], r['no-field']['incidentsParams']['window']), ('No', 'none', ''))
    expect(f, 'a message that says something else is not parsed either', (r['says-else']['incidents'], r['says-else']['incidentsParams']['window']), ('No', ''))
    expect(f, 'lastSuppressed is history: it never names the current window', (r['past-only']['incidents'], r['past-only']['incidentsParams']['window']), ('No', ''))
    expect(f, 'after the window the condition is True again: Yes (the old suppression adds no word)', (r['after']['incidents'], r['after']['incidentsKey']), ('Yes', 'app.alerts.incidents.yes'))
    expect(f, 'a reason the chart does not know shows the condition\'s own message, never a bare "No"', (r['odd']['incidents'], r['odd']['incidentsParams']['why'], r['odd']['incidentsParams']['message']),
           ('No · because the provider says so', 'message', 'because the provider says so'))
    expect(f, 'an unknown reason with no message is a bare No (nothing to say)', (r['odd-bare']['incidents'], r['odd-bare']['incidentsParams']['why']), ('No', 'none'))
    expect(f, 'the known reasons keep their words', (r['metric']['incidents'], r['held']['incidents']), ('No · metric', 'No · paused'))
    return f


def check_maintenance_on_the_alert_page():
    f = []
    def page(by, msg='suppressed for maintenance: from-the-message', last=None):
        a = alert('w', 'ALERT', opens=('False', 'MaintenanceWindow', msg), suppressed=last)
        if by is not None:
            a['status']['suppressedBy'] = by
        return tbi.resolve(CH, 'alert-detail', {'alert': a, 'incidents': {'items': []}}, {'name': 'w', 'namespace': 'krateo-system'})
    def fact(out):
        def walk(n):
            if isinstance(n, dict):
                if n.get('labelKey') == 'app.alerts.detail.fact-opens-incidents':
                    yield n
                for v in n.values():
                    yield from walk(v)
            elif isinstance(n, list):
                for v in n:
                    yield from walk(v)
        return next(walk(out), {})
    o = fact(page({'window': 'nightly-scale-down'}))
    expect(f, 'the alert page names the open window from suppressedBy, with its key and params', (o.get('value'), o.get('valueKey'), o.get('valueParams')),
           ('No · maintenance: nightly-scale-down', 'app.alerts.incidents.no', {'why': 'maintenance', 'window': 'nightly-scale-down', 'until': '', 'message': 'suppressed for maintenance: from-the-message'}))
    o = fact(page({'window': 'nightly-scale-down', 'until': '2026-12-19T03:00:00Z'}, last={'window': 'a-past-one', 'at': '2026-12-18T01:00:00Z'}))
    expect(f, 'with until: the until key and a moment token; lastSuppressed does not name the current window', (o.get('valueKey'), o.get('valueParams', {}).get('until'), o.get('valueParams', {}).get('window')),
           ('app.alerts.incidents.no-until', '{moment:2026-12-19T03:00:00Z}', 'nightly-scale-down'))
    o = fact(page(None))
    expect(f, 'no suppressedBy: no window is invented from the message', (o.get('value'), o.get('valueParams', {}).get('why')), ('No', 'none'))
    o = fact(page(None, msg='the provider says something else'))
    expect(f, 'a message that says something else is not parsed', o.get('value'), 'No')
    odd = repr(tbi.resolve(CH, 'alert-detail', {'alert': alert('o', 'ALERT', opens=('False', 'SomethingNew', 'because the provider says so')), 'incidents': {'items': []}}, {'name': 'o', 'namespace': 'krateo-system'}))
    expect(f, 'an unknown reason is the condition\'s message there too', 'No · because the provider says so' in odd, True)
    return f

def check_scope_from_the_read_set():
    """The scope line says what the caller MAY READ (the readNamespaces stage), not what the rows span: it is drawn on an empty page too."""
    f = []
    def scope_of(read, alerts=None, all_ns=False):
        out = resolve({}, [] if alerts is None else alerts, incidents=[], create=[], read=read, all_ns=all_ns)
        return out['scope'], w('Paragraph', 'alerts-scope', out), items('Flex', 'page-alerts', out)
    k, p, page = scope_of(['tenant-c'])
    expect(f, 'one readable namespace, no alert: the line names it and is on the page', (k, p['textKey'], p['textParams']['namespace'], 'alerts-scope' in page), ({'kind': 'one', 'namespace': 'tenant-c', 'name': 'tenant-c', 'count': 1}, 'app.alerts.scope.one-named', 'tenant-c', True))
    k, p, page = scope_of(['a', 'b', 'c'], all_ns=True)
    expect(f, 'may list alerts cluster-wide: "every namespace", no count', (k, p['textKey'], 'alerts-scope' in page), ({'kind': 'all', 'namespace': '', 'count': 0}, 'app.alerts.scope.all', True))
    k, p, page = scope_of(['a', 'b', 'c'])
    expect(f, 'three readable namespaces, no alert: the count', (k, p['textKey'], p['textParams']['count'], 'alerts-scope' in page), ({'kind': 'many', 'namespace': '', 'count': 3}, 'app.alerts.scope.many', 3, True))
    k, p, page = scope_of([])
    expect(f, 'no readable namespace: the honest line, keyed', (k['kind'], p['textKey'], 'alerts-scope' in page), ('empty', 'app.alerts.scope.none', True))
    k, p, page = scope_of('ERROR', alerts=ALERTS, all_ns=True)
    expect(f, 'the read set unreadable but the cluster-wide yes stands: every namespace', k['kind'], 'all')
    k, p, page = scope_of('ERROR', alerts=ALERTS)
    expect(f, 'the read set unreadable: the scope falls back to the rows', (k['kind'], k['count']), ('one', 1))
    k, p, page = scope_of('ERROR')
    expect(f, 'the read set unreadable and no rows: no line', (k['kind'], 'alerts-scope' in page), ('none', False))
    # the page with alerts: the read set decides, so a namespace the caller may read but holds no alert is still counted
    out = resolve({}, ALERTS, incidents=[], read=['team-a', 'team-b', 'team-z'])
    expect(f, 'with alerts: the read set is counted, not the rows', out['scope'], {'kind': 'many', 'namespace': '', 'count': 3})
    return f

def check_incident_count():
    """The Incidents column is the count of unresolved incidents, gray at 0, "—" unread,
    with the reason an alert opens none in the tooltip."""
    f = []
    def cells(out, ex=None):
        rows = w('Table', 'obs-alerts', out, ex or {'status': 'all'})['dataSource']
        return {next(c for c in r if c['valueKey'] == 'name')['stringValue']: {c['valueKey']: c for c in r}['incidents'] for r in rows}
    got = cells(resolve({'status': 'all'}))
    expect(f, 'five unresolved incidents: "5", plain', (got['Probe']['stringValue'], got['Probe'].get('color')), ('5', None))
    expect(f, 'none: "0" in gray', (got['Quiet Trace']['stringValue'], got['Quiet Trace'].get('color')), ('0', 'gray'))
    expect(f, 'an alert that opens none says why in the tooltip, by key', (got['Oom']['stringValue'], got['Oom'].get('tooltip'), got['Oom'].get('tooltipKey')),
           ('1', 'No · metric', 'app.alerts.incidents.no'))
    expect(f, 'CONTROL: an alert that opens incidents has no tooltip', 'tooltip' in got['Probe'], False)
    unread = cells(resolve({'status': 'all'}, incidents='ERROR'))
    expect(f, 'incidents unread: a dash, never 0', {v['stringValue'] for v in unread.values()}, {'—'})
    return f


CHECKS = [check_scope_from_the_read_set, check_tenant_and_admin_namespaces, check_maintenance_on_the_alert_page, check_maintenance_and_unknown_reasons, check_incidents_read, check_figures, check_full_list_shows_all, check_tile_routes, check_charts, check_search, check_layout, check_cards, check_header_and_asks, check_incident_count, check_filter_keys]


def main():
    global CH
    args = sys.argv[1:]
    crds_dir = args[args.index('--crds') + 1] if '--crds' in args else None
    CH = tbi.Chart(tbi.render(os.path.join(HERE, '..', 'helm', 'alerts-page')))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
