#!/usr/bin/env python3
"""
test-alerts-filter — /alerts' state filter, over the chart's own jq.

WHAT IT GUARDS. obs-alerts filters its rows by the ?status= chip (Firing when absent) and counts
every chip over the full set. The rules a reader would notice:
  - the state chips (alerts dashboard): Firing, Not evaluated, Pending, OK, All, in triage order,
    then With unresolved incidents (?status=open-incidents, any state; test-alerts-overview checks its
    rows), each with its count, the picked one active, every route keeping ?range, ?view and ?projects;
  - an alert with no HyperDX alert behind it is "Not evaluated", in the chip and in the table,
    whatever .status.state last said: nothing evaluates it;
  - a state is matched in any case; a ?status= that is no state shows no rows, and no chip is active;
  - the "Ask Agentiko →" link keeps the ?projects= scope and every param, so opening the rail does
    not reset the view;
  - ?view=table puts the table in the alerts card in place of the cards;
  - the alert page's state pill says "Not evaluated" too, in gray;
  - THE ALERT PAGE, FACTS FIRST (audit ALD-1): the header, an amber warning only while one holds,
    the Details card (the description, what it watches with the query as code, then when it fires,
    how often it is checked, since when it is in its state (status.stateSince, never stateObservedAt) as the browser's
    ages, and whether it opens incidents), then a Tabs card: "Incidents · N unresolved" (a table of #,
    started, root cause, state, each row opening its incident; # is the number the incident's own
    page gives it) while there are incidents, and the manifest;
  - the Incidents column is the count of the alert's unresolved incidents, gray at 0; an alert that opens none says why in the
    cell's tooltip, off alert-provider's OpensIncidents condition.
Every resolved widget is validated against its CRD with --crds.

Uses the `jq` binary; JQ=gojq runs the same checks on it.
Usage: test-alerts-filter.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import importlib.util
import json
import os
import sys
from urllib.parse import parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

CHART = os.path.join(HERE, '..', 'helm', 'alerts-page')


def alert(name, state, synced=True, paused=False, opens=None, typ=None):
    meta = {'name': name}
    if paused:
        meta['annotations'] = {'krateo.io/paused': 'true'}
    st = {} if state is None else {'state': state}
    if synced:
        st['hyperdxAlertId'] = 'hdx-' + name
    if typ:
        st['type'] = typ
    if opens:  # (status, reason): the OpensIncidents condition, after provider-runtime's Ready
        st['conditions'] = [{'type': 'Ready', 'status': 'True', 'reason': 'Available'},
                            {'type': 'OpensIncidents', 'status': opens[0], 'reason': opens[1]}]
    return {'metadata': meta, 'spec': {'displayName': name.title(), 'description': 'watches ' + name,
                                       'threshold': 1, 'thresholdType': 'above', 'interval': '5m'},
            'status': st}


ALERTS = [
    alert('latency', 'ALERT'),
    alert('disk', 'ALERT', paused=True),
    alert('crashloop', 'OK'),
    alert('restarts', 'OK'),
    alert('oom', 'OK'),
    alert('fresh', None),                    # synced, HyperDX has not decided yet: Pending
    alert('rejected', 'OK', synced=False),   # last said OK, but nothing evaluates it now
]


def resolve(extras, items=ALERTS, failed=False):
    ra = CH.get('RESTAction', 'obs-alerts')
    data = dict(extras)
    if failed:
        data[ra['spec']['api'][0]['errorKey']] = ['dial tcp: i/o timeout']
    else:
        data['alerts'] = {'items': items}
    return tbi.jq(ra['spec']['filter'], data)


def states(out, extras):
    """The state chips: label, count, active."""
    chips = tbi.resolved_widget(CH, 'Listy', 'alerts-status-chips', out, extras, 'state chips')['spec']['widgetData']['dataSource']
    return [(c['label'], c['count'], c['active']) for c in chips]


def table(out, extras):
    rows = tbi.resolved_widget(CH, 'Table', 'obs-alerts', out, extras, 'table')['spec']['widgetData']['dataSource']
    return [{c['valueKey']: (c['stringValue'], c.get('color')) for c in r} for r in rows]


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def check_counts_and_rows():
    f = []
    out = resolve({})
    expect(f, 'counts over the full set', out['counts'],
           {'all': 7, 'alert': 1, 'ok': 3, 'pending': 1, 'not-evaluated': 1, 'paused': 1})
    expect(f, 'no ?status: the firing ones (a paused alert is Paused, not Firing)', [r['routeName'] for r in out['rows']], ['latency'])
    expect(f, 'no ?status: Firing', out['status'], 'alert')
    for sel, want in (('alert', ['latency']), ('OK', ['crashloop', 'oom', 'restarts']),
                      ('pending', ['fresh']), ('not-evaluated', ['rejected']), ('paused', ['disk'])):
        got = [r['routeName'] for r in resolve({'status': sel})['rows']]
        expect(f, f'{sel} chip: its rows', got, want)
    expect(f, 'counts do not follow the chip', resolve({'status': 'ok'})['counts'], out['counts'])
    expect(f, 'not a chip: no rows', resolve({'status': 'firing'})['rows'], [])
    expect(f, 'explicit all: every row', len(resolve({'status': 'all'})['rows']), 7)
    out = resolve({}, failed=True)
    expect(f, 'unreadable alerts: zero, no crash', (out['rows'], out['counts']['all']), ([], 0))
    return f


def check_state_chips():
    f = []
    ex = {'projects': 'krateo-system,team a'}
    out = resolve(ex)
    expect(f, 'every state, in triage order, with its count, Firing active', states(out, ex),
           [('All', 7, False), ('Firing', 1, True), ('Not evaluated', 1, False), ('Pending', 1, False), ('OK', 3, False), ('Paused', 1, False),
            ('With unresolved incidents', 0, False)])
    expect(f, 'the routes keep the scope and leave the default out', [c['route'] for c in out['chips']],
           ['/alerts?projects=krateo-system%2Cteam%20a&status=all', '/alerts?projects=krateo-system%2Cteam%20a', '/alerts?projects=krateo-system%2Cteam%20a&status=not-evaluated', '/alerts?projects=krateo-system%2Cteam%20a&status=pending',
            '/alerts?projects=krateo-system%2Cteam%20a&status=ok', '/alerts?projects=krateo-system%2Cteam%20a&status=paused', '/alerts?projects=krateo-system%2Cteam%20a&status=open-incidents'])
    ex = {'status': 'firing'}
    expect(f, 'not a state: no chip active', [a for _, _, a in states(resolve(ex), ex)], [False] * 7)
    return f


def check_table():
    f = []
    rows = {r['name'][0]: r['state'] for r in table(resolve({'status': 'all'}), {'status': 'all'})}
    expect(f, 'firing', rows['Latency'], ('Firing', 'red'))
    expect(f, 'a paused alert is Paused, whatever it last said', rows['Disk'], ('Paused', 'gray'))
    expect(f, 'quiet', rows['Crashloop'], ('OK', 'green'))
    expect(f, 'synced, undecided', rows['Fresh'], ('Pending', 'orange'))
    expect(f, 'no HyperDX alert', rows['Rejected'], ('Not evaluated', 'gray'))
    ex = {'status': 'alert'}
    expect(f, 'filtered table', [r['name'][0] for r in table(resolve(ex), ex)], ['Latency'])
    return f


def check_incidents_column():
    f = []
    items = [alert('logs', 'OK', opens=('True', 'CountsRecords'), typ='Logs'),
             alert('spans', 'ALERT', opens=('True', 'CountsRecords'), typ='Traces'),
             alert('disk', 'ALERT', opens=('False', 'AggregatedValue'), typ='Metric'),
             alert('cost', 'OK', opens=('False', 'AggregatedValue'), typ='LogValue'),
             alert('latency', 'OK', opens=('False', 'AggregatedValue'), typ='TraceValue'),
             alert('muted', 'ALERT', paused=True, opens=('False', 'Paused'), typ='Logs'),
             alert('tenant', 'OK', opens=('False', 'OutsideHomeNamespace'), typ='Logs'),
             alert('unknown', 'OK', opens=('False', 'SomeNewReason'), typ='Logs'),
             alert('older', 'OK')]  # an alert-provider that writes no condition yet
    rows = {r['name'][0]: r['incidents'] for r in table(resolve({'status': 'all'}, items), {'status': 'all'})}
    # The column is the count of unresolved incidents (none read here, so 0, gray: whether the alert opens any is the tooltip's, in
    # check_incident_count of test-alerts-overview).
    expect(f, 'incidents column: a count, gray at 0, whatever the alert opens', rows, {n: ('0', 'gray') for n in
           ('Logs', 'Spans', 'Disk', 'Cost', 'Latency', 'Muted', 'Tenant', 'Unknown', 'Older')})
    cols = [c['valueKey'] for c in CH.get('Table', 'obs-alerts')['spec']['widgetData']['columns']]
    expect(f, 'Incidents is the last column, and State sits right after the name (a phone shows the first two)', (cols[:2], cols[-1]), (['name', 'state'], 'incidents'))
    return f


def check_button_and_page():
    f = []
    for ex, want in (({}, '/alerts'), ({'status': 'OK', 'projects': 'team-a', 'range': '30d'}, '/alerts?projects=team-a&status=ok&range=30d'),
                     ({'status': 'firing'}, '/alerts?status=firing')):
        out = resolve(ex)
        path = tbi.resolved_widget(CH, 'Button', 'alerts-ask-agentiko', out, ex, 'ask button')['spec']['widgetData']['actions']['navigate'][0]['path']
        base, _, query = path.partition('?')
        params = parse_qs(query, keep_blank_values=True)
        prompt = params.pop('ask', [''])[0]
        kept = '&'.join(f'{k}={v[0]}' for k, v in params.items())
        expect(f, f'ask link keeps the view ({ex})', base + ('?' + kept if kept else ''), want)
        expect(f, f'ask link also offers to author a new alert ({ex})', prompt.endswith(' If I want a new alert instead, help me author it: what to watch (the telemetry query), the threshold and comparison, and the evaluation interval, then create it once I confirm.'), True)
    expect(f, 'button, no data: the list',
           tbi.widget(CH, 'Button', 'alerts-ask-agentiko', 'actions', {}, {})['navigate'][0]['path'], '/alerts')
    expect(f, 'no second Agentiko button: the author button is gone', [d['metadata']['name'] for d in CH.docs if d['metadata'].get('name') == 'alerts-author-autopilot'], [])
    want = CH.get('Table', 'obs-alerts')['spec']['keyExtras']
    expect(f, 'one cache key for every reader of the filtered action',
           [CH.get(k, n)['spec'].get('keyExtras') for k, n in (('Listy', 'alerts-status-chips'), ('Button', 'alerts-ask-agentiko'))],
           [want, want])
    ex = {'view': 'table'}
    card = tbi.resolved_widget(CH, 'Card', 'alerts-list-card', resolve(ex), ex, 'alerts card')['spec']['widgetData']
    expect(f, 'the table view: the state chips, then the table', [i['resourceRefId'] for i in card['items']],
           ['alerts-status-chips', 'obs-alerts'])
    return f


def check_detail_pill():
    f = []
    ra = CH.get('RESTAction', 'alert-detail')
    ex = {'name': 'x', 'namespace': 'krateo-system'}
    for a, want in ((alert('x', 'OK'), [{'label': 'OK', 'color': 'green', 'labelKey': 'app.alerts.state.ok'}]),
                    (alert('x', 'ALERT', paused=True), [{'label': 'Firing', 'color': 'red', 'labelKey': 'app.alerts.state.firing'}, {'label': 'Paused', 'labelKey': 'app.alerts.detail.tag-paused', 'color': 'gray'}]),
                    (alert('x', 'OK', synced=False), [{'label': 'Not evaluated', 'color': 'gray', 'labelKey': 'app.alerts.state.not-evaluated-one'}])):
        out = tbi.jq(ra['spec']['filter'], dict(ex, alert=a, incidents={'items': []}))
        got = tbi.resolved_widget(CH, 'PageHeader', 'alert-detail-page-header', out, ex, 'detail header')['spec']['widgetData']['tags']
        expect(f, f'detail pill ({a["status"]})', got, want)
    return f


def detail(a, incidents=(), ex=None):
    ex = ex or {'name': a['metadata']['name'], 'namespace': 'krateo-system'}
    return tbi.jq(CH.get('RESTAction', 'alert-detail')['spec']['filter'], dict(ex, alert=a, incidents={'items': list(incidents)}, mayCreate={'allowed': True})), ex   # a creator (tenant mode: test-alerts-tenant.py)


def detail_widget(kind, name, out, ex, label):
    return tbi.resolved_widget(CH, kind, name, out, ex, f'{label}: {kind} {name}')['spec']['widgetData']


def incident(name, alert_name, at, state='Open', cause=None):
    st = {'state': state}
    if cause:
        st['rootCause'] = {'statement': cause}
    return {'metadata': {'name': name, 'namespace': 'krateo-system', 'creationTimestamp': at,
                         'labels': {'observability.krateo.io/alert': alert_name}},
            'spec': {'triggeredAt': at}, 'status': st}


WHERE = "ServiceName NOT IN ('snowplow') AND Body ILIKE '%certificate%'"


def cert_alert(**status):
    a = alert('cert', 'OK', typ='Logs', opens=('True', 'CountsRecords'))
    a['spec'].update({'interval': '1h', 'threshold': 1, 'where': WHERE, 'description': 'Something logged an expiring certificate.'})
    a['status'].update({'stateObservedAt': '2026-11-25T18:46:12.118402+00:00', 'stateSince': '2026-11-25T19:31:07+01:00'}, **status)
    return a


def check_detail_page():
    f = []
    incs = [incident('cert-1', 'cert', '2026-11-10T09:00:00Z', 'Resolved', 'old cause'),
            incident('cert-2', 'cert', '2026-11-20T09:00:00Z', 'Open', 'a long root cause ' * 20),
            incident('cert-3', 'cert', '2026-11-25T17:58:02Z', 'Analyzing'),
            incident('other-1', 'other', '2026-11-21T09:00:00Z', 'Open', 'not this alert')]
    out, ex = detail(cert_alert(), incs)
    page = detail_widget('Flex', 'page-alert-detail', out, ex, 'detail')
    expect(f, 'facts first: header, Details, then the tabs', [i['resourceRefId'] for i in page['items']],
           ['alert-detail-page-header', 'alert-detail-details-card', 'alert-detail-tabs-card'])
    card = detail_widget('Card', 'alert-detail-details-card', out, ex, 'detail')
    expect(f, 'the Details card: the text, then the facts', (card['title'], [i['resourceRefId'] for i in card['items']]),
           ('Details', ['alert-detail-about', 'alert-detail-facts']))
    expect(f, 'the text is the description alone (what it watches is a fact, below)',
           detail_widget('Markdown', 'alert-detail-about', out, ex, 'detail')['markdown'], 'Something logged an expiring certificate.')
    expect(f, 'the facts: the rule in words, how often, since when (ISO UTC for the browser, not stateObservedAt)',
           [(i['label'], i['value'], i.get('format')) for i in detail_widget('Descriptions', 'alert-detail-facts', out, ex, 'detail')['items']],
           [('Watches', 'logs where ' + WHERE, None),
            ('Fires when', 'the number of matching log lines over 1 hour is at least 1', None),
            ('Checked', 'every hour', None),
            ('OK since', '2026-11-25T18:31:07Z', 'ago'),
            ('Opens incidents', 'Yes', None)])
    expect(f, 'no "Last checked" fact (the provider writes no time per check), and no raw stateObservedAt output', ('Last checked' in [i['label'] for i in out['facts']], 'stateObservedAt' in out), (False, False))
    expect(f, 'no duplicated facts in the header: it has no subtitle', 'subtitle' in detail_widget('PageHeader', 'alert-detail-page-header', out, ex, 'detail'), False)
    tabs = detail_widget('Tabs', 'alert-detail-tabs', out, ex, 'detail')
    expect(f, 'the tabs: incidents, then the manifest', [(t['label'], t['resourceRefId']) for t in tabs['items']],
           [('Incidents · 2 unresolved', 'alert-detail-incidents-table'), ('Manifest', 'alert-detail-manifest')])
    table = detail_widget('Table', 'alert-detail-incidents-table', out, ex, 'detail')
    expect(f, 'the table: #, started, root cause, state', [(c['valueKey'], c['title']) for c in table['columns']],
           [('number', '#'), ('started', 'Started'), ('cause', 'Root cause'), ('state', 'State')])
    rows = [{c['valueKey']: c for c in r} for r in table['dataSource']]
    expect(f, 'open first, newest first; # among this alert\'s incidents only',
           [(r['number']['stringValue'], r['name']['stringValue'], r['state']['stringValue']) for r in rows],
           [('3', 'cert-3', 'Analyzing'), ('2', 'cert-2', 'Open'), ('1', 'cert-1', 'Resolved')])
    expect(f, 'started: a date (a table is compared and sorted)', (rows[0]['started']['stringValue'], rows[0]['started']['format']), ('2026-11-25T17:58:02Z', 'moment'))
    expect(f, 'the root cause whole (one line in the table, the full text on hover), or why there is none',
           ([r['cause']['stringValue'] for r in rows], table['fitContent']), (['analyzing', 'a long root cause ' * 20, 'old cause'], True))
    expect(f, 'a row opens its incident', table['rowNavigateTo'], '/incidents/{namespace}/{name}')
    # The number is the one the incident's own page gives it (portal.incidentOrdinalDefs, copied).
    expect(f, 'the number: incidents-page\'s rule', [r['number']['stringValue'] for r in rows], ['3', '2', '1'])
    # No incident: no Incidents tab; the manifest alone.
    out, ex = detail(cert_alert())
    expect(f, 'no incident: the manifest alone', [t['label'] for t in detail_widget('Tabs', 'alert-detail-tabs', out, ex, 'no incident')['items']], ['Manifest'])
    # A warning sits above Details, amber.
    out, ex = detail(alert('lost', 'PENDING', synced=False))
    page = detail_widget('Flex', 'page-alert-detail', out, ex, 'not running')
    expect(f, 'a warning: above Details', [i['resourceRefId'] for i in page['items']][:3],
           ['alert-detail-page-header', 'alert-detail-run-warning', 'alert-detail-details-card'])
    w = detail_widget('Alert', 'alert-detail-run-warning', out, ex, 'not running')
    expect(f, 'the warning is amber', (w['type'], w['title']), ('warning', 'Not running'))
    expect(f, 'not evaluated: no "since" fact', [i['label'] for i in out['facts']], ['Watches', 'Fires when', 'Checked'])
    # The words follow the alert.
    a = alert('lat', 'ALERT', opens=('True', 'CountsRecords'))
    a['spec'].update({'interval': '15m', 'threshold': 3, 'thresholdType': 'below'})
    a['status']['stateSince'] = '2026-11-25T10:00:00Z'
    out, _ = detail(a)
    expect(f, 'firing, fewer than, 15 minutes', [(i['label'], i['value']) for i in out['facts']],
           [('Watches', 'all logs'), ('Fires when', 'the number of log lines over 15 minutes is less than 3'), ('Checked', 'every 15 minutes'),
            ('Firing since', '2026-11-25T10:00:00Z'), ('Opens incidents', 'Yes')])
    m = alert('disk', 'PENDING', opens=('False', 'AggregatedValue'), typ='Metric')
    m['spec'].update({'metricRef': {'name': 'disk_free'}, 'threshold': 20, 'thresholdType': 'below', 'interval': '2h'})
    m['status']['stateSince'] = '2026-11-25T10:00:00Z'
    out, _ = detail(m)
    expect(f, 'a metric: its value, and opens none', [(i['label'], i['value']) for i in out['facts']],
           [('Watches', 'the metric disk_free'), ('Fires when', 'the value of disk_free over 2 hours is less than 20'), ('Checked', 'every 2 hours'), ('Pending since', '2026-11-25T10:00:00Z'),
             ('Opens incidents', 'No · metric')])
    return f


def check_create_form_offers_services():
    """The create form offers, on `where`, a predicate per service with telemetry in the last hour
    (portal#228), without closing the field; ClickHouse down leaves a plain field and a working form."""
    f = []
    crd = {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': {
        'type': 'object', 'required': ['interval'],
        'properties': {'where': {'type': 'string'}, 'interval': {'type': 'string'}}}}}}}]}}
    nss = {'items': [{'metadata': {'name': 'krateo-system'}}]}
    # ClickHouse FORMAT JSON: 64-bit counts arrive quoted.
    services = {'data': [{'svc': 'api', 'logs': '1200', 'spans': '0'},
                         {'svc': 'snowplow', 'logs': '1', 'spans': '35'},
                         {'svc': 'otel.collector-1', 'logs': '0', 'spans': '1'},
                         {'svc': "it's", 'logs': '3', 'spans': '0'},   # no SQL literal as it is: left out
                         {'svc': '', 'logs': '9', 'spans': '0'}]}

    def form(responses):
        out = tbi.resolve(CH, 'alert-formdef', responses, {})
        return out, tbi.resolved_widget(CH, 'Form', 'alert-create', out, {}, 'alert create form')['spec']['widgetData']

    out, wd = form({'crd': crd, 'namespaces': nss, 'services': services})
    group = 'Services with telemetry in the last hour'
    # The heading and the second line name a catalog message; the English literals stay beside them as the fallback.
    named = lambda shape, logs, spans: {'groupKey': 'app.alerts.create.where-services-group', 'descriptionKey': 'app.alerts.create.where-service-note',
                                        'descriptionParams': {'shape': shape, 'logs': logs, 'spans': spans}}
    expect(f, 'where: one predicate per populated service', wd.get('suggestions'), [{'name': 'where', 'options': [
        {'value': "ServiceName = 'api'", 'description': '1200 log lines in the last hour', 'group': group, **named('logs', 1200, 0)},
        {'value': "ServiceName = 'snowplow'", 'description': '1 log line · 35 spans in the last hour', 'group': group, **named('both', 1, 35)},
        {'value': "ServiceName = 'otel.collector-1'", 'description': '1 span in the last hour', 'group': group, **named('spans', 0, 1)}]}])
    schema = lambda w: json.loads(w['stringSchema'])
    expect(f, 'where stays an open text field (no enum)', 'enum' in schema(wd)['properties']['where'], False)
    expect(f, 'the services read is a static query',
           '${' in CH.get('RESTAction', 'alert-formdef')['spec']['api'][2]['path'], False)
    for label, resp in (('ClickHouse down', 'ERROR'), ('no telemetry', {'data': []})):
        out, wd = form({'crd': crd, 'namespaces': nss, 'services': resp})
        expect(f, f'{label}: no suggestions', wd.get('suggestions'), [])
        expect(f, f'{label}: the form still renders the spec', sorted(schema(wd)['properties']),
               ['__alert_name__', '__alert_namespace__', '__metric_name__', '__watch__', 'interval', 'where'])   # the CRD of this fixture has only where and interval: the form offers what the CRD has
    return f


def check_detail_facts_rule():
    """The Details card's "Fires when" says the rule in words, with HyperDX's semantics (`above` is
    value >= threshold: "at least", never "more than"), and "<State> since" is status.stateSince:
    never stateObservedAt, left out when paused, when HyperDX holds no alert, or when it is absent."""
    f = []

    def facts(spec=None, status=None, a=None):
        a = a if a is not None else alert('x', 'OK')
        a['spec'].update(spec or {})
        a['status'].update(status or {})
        out, ex = detail(a)
        items = detail_widget('Descriptions', 'alert-detail-facts', out, ex, 'facts')['items']
        return {i['label']: i['value'] for i in items}

    def fires(*args, **kw):
        return facts(*args, **kw)['Fires when']

    expect(f, 'log alert, every row', fires(), 'the number of log lines over 5 minutes is at least 1')
    expect(f, 'log alert with a where', fires({'where': "ServiceName = 'api'"}),
           'the number of matching log lines over 5 minutes is at least 1')
    expect(f, 'traces, strictly more than, 1 hour',
           fires({'source': 'traces', 'where': "StatusCode = 'Error'", 'thresholdType': 'above_exclusive', 'threshold': 10, 'interval': '1h'}),
           'the number of matching spans over 1 hour is more than 10')
    expect(f, 'grouped metric, consecutive intervals',
           fires({'metricRef': {'name': 'k8s-container-ready'}, 'aggregation': 'max', 'thresholdType': 'below',
                  'interval': '1m', 'groupBy': ['k8s.pod.name', 'k8s.container.name'], 'consecutiveWindows': 5}),
           'the maximum of k8s-container-ready per k8s.pod.name, k8s.container.name over 1 minute is less than 1, 5 intervals in a row')
    expect(f, 'ratio metric, a range',
           fires({'metricRef': {'name': 'http-requests'}, 'aggregation': 'sum', 'ratio': {'labels': {}},
                  'thresholdType': 'not_between', 'threshold': 0, 'thresholdMax': 0.01}),
           'the sum of http-requests as a share over 5 minutes is outside 0 to 0.01')
    expect(f, 'value read from log rows, at most',
           fires({'value': 'toFloat64OrZero(Body)', 'aggregation': 'p95', 'where': 'x', 'thresholdType': 'below_or_equal', 'threshold': 2.5}),
           'the 95th percentile of a value read from matching log lines over 5 minutes is at most 2.5')
    expect(f, 'between names both bounds', fires({'thresholdType': 'between', 'threshold': 1, 'thresholdMax': 3}),
           'the number of log lines over 5 minutes is between 1 and 3')
    expect(f, 'never "more than" for `above`', 'more than' in fires(), False)
    since = {'stateSince': '2026-11-28T14:02:31Z'}
    for state, word in (('ALERT', 'Firing'), ('PENDING', 'Pending'), ('OK', 'OK')):
        expect(f, f'{state} with stateSince', facts(status=dict(since, state=state)).get(word + ' since'), '2026-11-28T14:02:31Z')
    expect(f, 'an offset stamp is folded to UTC', facts(status={'stateSince': '2026-11-25T16:02:31.5+02:00'}).get('OK since'), '2026-11-25T14:02:31Z')
    for what, got in (('stateSince empty', facts(status={'stateSince': ''})),
                      ('stateSince unparseable', facts(status={'stateSince': 'yesterday'})),
                      ('never read', facts()),
                      ('only stateObservedAt: the old field is never used',
                       facts(status={'stateObservedAt': '2026-11-28T14:02:31Z', 'state': 'ALERT'})),
                      ('paused (no paused-since stamp)', facts(status=dict(since, state='ALERT'), a=alert('x', 'ALERT', paused=True))),
                      ('no HyperDX alert', facts(status=dict(since, state='ALERT'), a=alert('x', 'ALERT', synced=False)))):
        expect(f, f'{what}: no since fact', [k for k in got if k.endswith(' since')], [])
    return f


CHECKS = [check_counts_and_rows, check_state_chips, check_table, check_incidents_column, check_button_and_page, check_detail_pill,
          check_create_form_offers_services, check_detail_page, check_detail_facts_rule]


def main():
    global CH
    args = sys.argv[1:]
    crds_dir = args[args.index('--crds') + 1] if '--crds' in args else None
    CH = tbi.Chart(tbi.render(CHART))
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
