#!/usr/bin/env python3
"""
test-alerts-tenant: the Alerts and Incidents pages for a caller who may READ alerts but may not CREATE them (a tenant), and the
RBAC that keeps the creator-only RESTActions out of that caller's reach.

TWO DIFFERENT THINGS, kept apart.
  PRESENTATION (for clarity, not a security boundary: an alert's query is not secret from the tenant it belongs to):
  1. A caller whom the authorizer does not let create alerts in the alert's namespace (an explicit no, a failed review, or no review
     served at all: the probe fails closed) is drawn the rule in words (threshold, interval) and not the telemetry query: alert-detail
     returns no `spec.where` / `spec.value` in any field, the manifest keeps the rest of the spec, and incident-detail's Alert tab does
     the same. The same alert for a creator (control) does show them, so the check could fail.
  2. That caller is offered no console link, no console card, no signal card, no "see the Manifest for the error", and the /alerts
     empty state offers no create and no service list (obs-alerts `mayCreate`, closed on a failed read).
  3. The lists (obs-alerts, incidents-list) carry no `where` or `value` for anyone.
  SECURITY BOUNDARY (the platform's credential):
  4. alert-signal, alerts-services and alert-formdef read the telemetry store under the platform's credential: for a caller who may not
     create, their ClickHouse step has an empty iterator (no request is made), alert-signal's output says "not available", and
     alert-editdef does not hand out the current spec.
  5. RBAC. A group that is only a reader (the tenants' group, in `readerGroups`) may `get` the RESTActions obs-alerts and alert-detail and is
     REFUSED alert-signal, alert-formdef, alerts-services and alert-editdef; `creatorGroups` (admins) may get those four; every RESTAction
     of the chart is in exactly one list (a new one must be classified); no ClusterRole. The Roles are read from the RENDERED chart and
     evaluated the way the RBAC authorizer does (apiGroup, resource, resourceName, verb).
Usage: test-alerts-tenant.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
import importlib.util
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HELM = os.path.join(os.path.dirname(HERE), 'helm')


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tbi = _load('tbi', 'test-builder-install.py')
tit = _load('tit', 'test-incident-tenant.py')
WHERE = "ServiceName = 'SECRET-WHERE-MARK'"
VALUE = 'SECRET-VALUE-MARK'
MARKS = ('SECRET-WHERE-MARK', 'SECRET-VALUE-MARK')
EX = {'name': 'a1', 'namespace': 'team-a'}
CREATE = {'allowed': True}
NO = {'allowed': False}


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: {got!r} != {want!r}')


def has_mark(x):
    s = json.dumps(x, ensure_ascii=False)
    return [m for m in MARKS if m in s]


def alert_cr(**spec):
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Alert', 'metadata': {'name': 'a1', 'namespace': 'team-a'},
            'spec': dict({'displayName': 'Probe', 'description': 'a probe', 'where': WHERE, 'value': VALUE, 'threshold': 5, 'thresholdType': 'above',
                          'interval': '5m'}, **spec),
            'status': {'state': 'ALERT', 'type': 'Logs', 'hyperdxAlertId': 'hdx-1', 'hyperdxDashboardId': 'hdx-d', 'error': 'rejected: ' + WHERE}}


def incident_row():
    return {'metadata': {'name': 'i1', 'namespace': 'team-a', 'labels': {'observability.krateo.io/alert': 'a1'}},
            'spec': {'alertRef': {'name': 'a1'}, 'triggeredAt': '2026-12-18T10:00:00Z'}, 'status': {'state': 'Open', 'rootCause': {'statement': 'it broke'}}}


DETAIL_WIDGETS = None


def detail_docs(chart):
    """Every widget of the alert page that reads alert-detail, as (kind, name)."""
    return [(d['kind'], d['metadata']['name']) for d in chart.docs
            if (d.get('spec') or {}).get('apiRef', {}).get('name') == 'alert-detail']


def resolved_all(chart, names, out, extras):
    got = {}
    for kind, name in names:
        got[f'{kind} {name}'] = tbi.resolved_widget(chart, kind, name, out, extras, f'{kind} {name}')['spec'].get('widgetData', {})
    return got


def page(chart, probe, **more):
    resp = {'alert': alert_cr(), 'incidents': {'items': [incident_row()]}}
    if probe is not None:
        resp['mayCreate'] = probe
    resp.update(more)
    return tbi.resolve(chart, 'alert-detail', resp, EX)


def check_tenant_is_drawn_no_query(chart):
    f = []
    names = detail_docs(chart)
    expect(f, 'the detail page has widgets that read alert-detail', len(names) > 5, True)
    for label, probe in (('explicit no', NO), ('the review failed', 'ERROR:the review failed'), ('no review served', None)):
        out = page(chart, probe)
        expect(f, f'{label}: the query is not drawn: no where or value in the RESTAction output', has_mark(out), [])
        ws = resolved_all(chart, names, out, EX)
        expect(f, f'{label}: nor in any widget it feeds', {k: has_mark(v) for k, v in ws.items() if has_mark(v)}, {})
        s = out['sections']
        expect(f, f'{label}: no signal card, no console card', (s['signal'], s['console']), (False, False))
        expect(f, f'{label}: no HyperDX id, no console link, no console fallback text',
               (out['hyperdxAlertId'], out['hyperdxDashboardId'], out['alertLink'], out['dashboardLink'], out['hasConsole'], out['consoleNone']), ('', '', '', '', False, ''))
        man = json.loads(out['manifestJson'])
        expect(f, f'{label}: the manifest keeps the rest of the spec and drops where, value and the provider error',
               ('where' in man['spec'], 'value' in man['spec'], man['spec']['threshold'], 'error' in man['status'], 'hyperdxAlertId' in man['status']), (False, False, 5, False, False))
        expect(f, f'{label}: the threshold and interval are still shown (the rule in words)', [x['value'] for x in out['facts'] if x['label'] == 'Fires when'],
               ['the value of a value read from matching log lines over 5 minutes is at least 5'])
        expect(f, f'{label}: no Watches fact (it names the query)', [x for x in out['facts'] if x['label'] == 'Watches'], [])
        expect(f, f'{label}: the state is still said', (out['stateLabel'], out['state']), ('Firing', 'ALERT'))
    # a metric alert has no query: its Watches fact (the metric) stays
    out = page(chart, NO, alert=alert_cr(metricRef={'name': 'cpu'}, where=None, value=None))
    expect(f, 'a tenant, a metric alert: the metric is still named', [x['value'] for x in out['facts'] if x['label'] == 'Watches'], ['the metric cpu'])
    return f


def check_creator_still_sees_everything(chart):
    f = []
    out = page(chart, CREATE)
    expect(f, 'control, a creator: the where and the value are in the manifest', sorted(m for m in MARKS if m in out['manifestJson']), sorted(MARKS))
    watches = [x for x in out['facts'] if x['label'] == 'Watches']
    expect(f, 'control, a creator: the Watches fact names the query', [WHERE in x['value'] for x in watches], [True])
    expect(f, 'control, a creator: the signal card is drawn', out['sections']['signal'], False)   # a value-read alert has no chart (spec.value set)
    plain = page(chart, CREATE, alert=alert_cr(value=None))
    expect(f, 'control, a creator, a count alert with a plain where: the signal card is drawn', plain['sections']['signal'], True)
    expect(f, 'control, a creator: the console card is drawn with its ids when a console address is set', plain['sections']['console'], False)   # no address in the default values
    expect(f, 'control, a creator: the HyperDX ids are given', (plain['hyperdxAlertId'], plain['hyperdxDashboardId']), ('hdx-1', 'hdx-d'))
    expect(f, 'control, a creator: the provider error is pointed at', 'The Manifest tab shows the error.' in ((plain.get('runWarning') or {}).get('text') or '') or plain.get('runWarning') is None, True)
    return f


def check_console_for_a_creator_only(chart_with_console):
    f = []
    docs = chart_with_console
    out_t = page(docs, NO)
    out_c = page(docs, CREATE, alert=alert_cr(value=None))
    expect(f, 'with a console address: a tenant gets no console card, no links', (out_t['sections']['console'], out_t['alertLink'], out_t['dashboardLink']), (False, '', ''))
    expect(f, 'with a console address: a creator gets the card and both links', (out_c['sections']['console'], out_c['alertLink'], out_c['dashboardLink']),
           (True, 'https://console.example/alerts/hdx-1', 'https://console.example/dashboards/hdx-d'))
    flex = tbi.resolved_widget(docs, 'Flex', 'alert-detail-console', out_t, EX, 'tenant console flex')['spec']['widgetData']['items']
    expect(f, 'with a console address: even the console Flex, resolved for a tenant, holds no button and no fallback paragraph', flex, [])
    return f


def ra_steps(chart, name):
    return {s['name']: s for s in chart.get('RESTAction', name)['spec']['api']}


def jq(program, data):
    return tbi.jq(program, data)


def check_platform_reads_make_no_call(chart):
    f = []
    # alert-signal: the ClickHouse step's iterator
    it = ra_steps(chart, 'alert-signal')['series']['dependsOn']['iterator']
    base = {'name': 'a1', 'namespace': 'team-a', 'alert': alert_cr(value=None)}
    expect(f, 'alert-signal, a creator: one query', len(jq(it, dict(base, mayCreate={'allowed': True}))), 1)
    for label, probe in (('explicit no', {'allowed': False}), ('review failed (no answer)', None), ('empty answer', {})):
        data = dict(base) if probe is None else dict(base, mayCreate=probe)
        expect(f, f'alert-signal, {label}: the ClickHouse step has no iteration, so no request', jq(it, data), [])
    expect(f, 'alert-signal depends on the probe (so it is evaluated first)', ra_steps(chart, 'alert-signal')['series']['dependsOn']['name'], 'mayCreate')
    out = tbi.resolve(chart, 'alert-signal', {'alert': alert_cr(value=None), 'mayCreate': NO, 'series': {'data': [{'t': '0', 'n': '9'}]}}, EX)
    expect(f, 'alert-signal, a tenant: not available, no data, no where in the output', (out['available'], out['data'], has_mark(out)), (False, [], []))
    out = tbi.resolve(chart, 'alert-signal', {'alert': alert_cr(value=None), 'mayCreate': CREATE, 'series': {'data': [{'t': '0', 'n': '9'}]}}, EX)
    expect(f, 'control, alert-signal, a creator: available', out['available'], True)
    # alerts-services: the services step
    svc = ra_steps(chart, 'alerts-services')
    expect(f, 'alerts-services: its ClickHouse step reads the platform credential', svc['services'].get('endpointRef', {}).get('name'), 'clickhouse-portal-endpoint')
    it = svc['services']['dependsOn']['iterator']
    expect(f, 'alerts-services, a caller who may create in a namespace: one read', jq(it, {'createNamespaces': ['team-a']}), [{}])
    for label, data in (('no namespace', {'createNamespaces': []}), ('the probe failed', {})):
        expect(f, f'alerts-services, {label}: no iteration, so no request', jq(it, data), [])
    expect(f, 'alerts-services: the namespace probe is the create form\'s own',
           svc['createNamespaces']['userAccessFilter'], {'verb': 'create', 'group': 'observability.krateo.io', 'resourcesFrom': '["alerts"]', 'namespaceFrom': '.metadata.name'})
    expect(f, 'alerts-services, a tenant: the output is an empty list', tbi.resolve(chart, 'alerts-services', {'createNamespaces': {'items': []}}, {})['services'], [])
    # alert-formdef: the same gate on its services step
    fd = ra_steps(chart, 'alert-formdef')
    expect(f, 'alert-formdef: its ClickHouse step reads the platform credential', fd['services'].get('endpointRef', {}).get('name'), 'clickhouse-portal-endpoint')
    it = fd['services']['dependsOn']['iterator']
    expect(f, 'alert-formdef, a caller who may create: one read', jq(it, {'namespaces': ['team-a']}), [{}])
    expect(f, 'alert-formdef, a tenant (no namespace): no request', jq(it, {'namespaces': []}), [])
    expect(f, 'alert-formdef, the namespaces step failed: no request', jq(it, {}), [])
    # alert-editdef: the current spec only for one who may patch
    crd = {'spec': {'versions': [{'name': 'v1alpha1', 'schema': {'openAPIV3Schema': {'properties': {'spec': {'type': 'object', 'properties': {}}}}}}]}}
    edit = lambda probe: tbi.resolve(chart, 'alert-editdef', dict({'crd': crd, 'alert': alert_cr()}, **({} if probe is None else {'mayUpdate': probe})), EX)
    expect(f, 'alert-editdef, a tenant: the current spec is not handed out', (edit(NO)['values'], has_mark(edit(NO))), ({}, []))
    expect(f, 'alert-editdef, no review served: not handed out either', has_mark(edit(None)), [])
    expect(f, 'control, alert-editdef, one who may patch: the spec', has_mark(edit(CREATE)) != [], True)
    return f


def check_empty_state_and_lists(chart):
    f = []
    ra = lambda create, **kw: tbi.resolve(chart, 'obs-alerts', dict({'alerts': {'items': []}, 'incidents': {'items': []}}, **create, **kw), {})
    t = ra({'createNamespaces': {'items': []}})
    expect(f, 'obs-alerts, may create nowhere: mayCreate false', t['mayCreate'], False)
    expect(f, 'obs-alerts, the probe failed: mayCreate false (closed) while canCreate stays open', (ra({'createNamespaces': 'ERROR'})['mayCreate'], ra({'createNamespaces': 'ERROR'})['canCreate']), (False, True))
    expect(f, 'obs-alerts, may create in a namespace: mayCreate true', ra({'createNamespaces': {'items': [{'metadata': {'name': 'team-a'}}]}})['mayCreate'], True)
    items = tbi.Chart(chart.docs).expression('Card', 'alerts-list-card', 'items')
    ids = lambda out: [i['resourceRefId'] for i in jq(items, out)]
    expect(f, 'the empty card for a tenant: no intro, no service list, and no second New alert (the header has it, drawn disabled)', ids(dict(t, total=0, matched=0, failed=False, q='')), ['alerts-empty'])
    dis = tbi.Chart(chart.docs).expression('Button', 'alerts-empty-new', 'disabled')
    expect(f, 'the empty card\'s New alert: disabled for a tenant, enabled for a creator', (jq(dis, t), jq(dis, ra({'createNamespaces': {'items': [{'metadata': {'name': 'team-a'}}]}}))), (True, False))
    # the lists carry no where or value, for anyone
    a = alert_cr()
    for label, create in (('a tenant', {'createNamespaces': {'items': []}}), ('a creator', {'createNamespaces': {'items': [{'metadata': {'name': 'team-a'}}]}})):
        out = ra(create, alerts={'items': [a]}, incidents={'items': [incident_row()]})
        expect(f, f'obs-alerts rows, {label}: one row, no where or value', (len(out['rows']), has_mark(out)), (1, []))
    return f


def check_incident_side_draws_no_query(incidents_chart):
    f = []
    inc = tit.incident()
    inc['status']['rootCause'] = {'statement': 'it broke'}
    alert_obj = dict(alert_cr(), metadata={'name': 'sre-probe-failing', 'namespace': 'team-a'})
    # The Alert tab of the incident page shows the alert's manifest: the same rule as the alert page (closed on a failed or absent review).
    for label, access in (('explicit no', {'accessCreateAlert': {'allowed': False}}), ('review failed', {'accessCreateAlert': 'ERROR:the review failed'}), ('no review served', {})):
        out, w = tit.resolve(incidents_chart, inc, alert_obj=alert_obj, access=dict({'accessPatch': {'allowed': True}, 'accessDelete': {'allowed': True}, 'accessRun': {'allowed': True}}, **access), label=label)
        expect(f, f'incident-detail, {label}: the query is not drawn (no where, no value in its output)', has_mark(out), [])
        expect(f, f'incident-detail, {label}: nor in the widgets that show the page header', has_mark(w), [])
        man = json.loads(out['alertManifestJson'])
        expect(f, f'incident-detail, {label}: the Alert tab keeps the rest of the alert', (man['spec']['threshold'], 'where' in man['spec'], 'error' in man['status']), (5, False, False))
        expect(f, f'incident-detail, {label}: the tab is still offered', out['sections']['alertManifest'], True)
    out, _ = tit.resolve(incidents_chart, inc, alert_obj=alert_obj, access={'accessCreateAlert': {'allowed': True}}, label='creator')
    expect(f, 'control, incident-detail, a creator: the Alert tab holds the query', sorted(m for m in MARKS if m in out['alertManifestJson']), sorted(MARKS))
    lst = tbi.resolve(incidents_chart, 'incidents-list', {'incidents': {'items': [dict(inc)]}, 'alerts': {'items': [alert_cr()]}}, {})
    expect(f, 'incidents-list with that alert: no where, no value', has_mark(lst), [])
    return f


def rbac_docs(values=()):
    import shutil
    import tempfile
    import yaml
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(os.path.join(HELM, 'alerts-page'), staged)
        meta = os.path.join(staged, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(text.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        args = ['helm', 'template', 'c', staged, '--namespace', 'krateo-system', '--set', 'namespace=krateo-alerts'] + [a for v in values for a in ('--set', v)]
        proc = subprocess.run(args, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip())
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def may(docs, groups, api_group, resource, name, verb='get'):
    """The RBAC authorizer over the rendered Roles and RoleBindings of the page namespace: may a caller in `groups` do `verb` on this object?"""
    roles = {d['metadata']['name']: d for d in docs if d['kind'] == 'Role'}
    for b in (d for d in docs if d['kind'] == 'RoleBinding'):
        if not any(s['kind'] == 'Group' and s['name'] in groups for s in b.get('subjects') or []):
            continue
        for r in roles[b['roleRef']['name']]['rules']:
            if (api_group in r['apiGroups'] or '*' in r['apiGroups']) and (resource in r['resources'] or '*' in r['resources']) \
                    and (verb in r['verbs'] or '*' in r['verbs']) and (not r.get('resourceNames') or name in r['resourceNames']):
                return True
    return False


def check_restactions_are_refused_to_readers():
    f = []
    # the preset is [admins] only (the shell's readerGroups is empty by default, so a preset tenants would see nothing): the tenant cases set it
    docs = rbac_docs(['readerGroups={admins,tenants}'])
    ras = sorted(d['metadata']['name'] for d in docs if d['kind'] == 'RESTAction')
    reads = ('obs-alerts', 'alert-detail')
    platform = ('alert-signal', 'alert-formdef', 'alerts-services', 'alert-editdef')
    expect(f, 'every RESTAction of the chart is classified (a new one goes in a list of rbac.page-readers.yaml)', ras, sorted(reads + platform))
    values = [d for d in docs if d['kind'] == 'RoleBinding']
    expect(f, 'no ClusterRole, no ClusterRoleBinding', [d['kind'] for d in docs if d['kind'].startswith('Cluster')], [])
    TENANT = ['tenants']
    for name in reads:
        expect(f, f'tenants may get RESTAction {name}', may(docs, TENANT, 'templates.krateo.io', 'restactions', name), True)
    for name in platform:
        expect(f, f'tenants are REFUSED RESTAction {name} (it reads the telemetry store with the platform credential, or hands out the query)',
               may(docs, TENANT, 'templates.krateo.io', 'restactions', name), False)
    for name in reads + platform:
        expect(f, f'admins may get RESTAction {name}', may(docs, ['admins'], 'templates.krateo.io', 'restactions', name), True)
    expect(f, 'tenants read the page widgets', (may(docs, TENANT, 'widgets.templates.krateo.io', 'flexes', 'page-alerts'), may(docs, TENANT, 'widgets.templates.krateo.io', 'flexes', 'page-alerts', 'list')), (True, True))
    expect(f, 'tenants may not write a widget or a RESTAction', (may(docs, TENANT, 'widgets.templates.krateo.io', 'flexes', 'page-alerts', 'update'), may(docs, TENANT, 'templates.krateo.io', 'restactions', 'obs-alerts', 'update')), (False, False))
    expect(f, 'a group that is in neither list gets nothing', may(docs, ['devs'], 'templates.krateo.io', 'restactions', 'obs-alerts'), False)
    # the control of the preset: with the chart's own default, tenants get nothing (the shell grants them nothing either)
    plain_docs = rbac_docs()
    expect(f, 'by default tenants are not readers of the page (set the shell readerGroups AND this)', may(plain_docs, TENANT, 'widgets.templates.krateo.io', 'flexes', 'page-alerts'), False)
    expect(f, 'by default admins still are', may(plain_docs, ['admins'], 'widgets.templates.krateo.io', 'flexes', 'page-alerts'), True)
    # the control: put the tenants group in creatorGroups and it IS let through (the test can fail)
    wide = rbac_docs(['creatorGroups={admins,tenants}'])
    expect(f, 'control: a group in creatorGroups may get alert-signal', may(wide, TENANT, 'templates.krateo.io', 'restactions', 'alert-signal'), True)
    # incidents-page: tenants read the page; nothing there uses the platform credential
    inc = [d for d in tbi.render(os.path.join(HELM, 'incidents-page')) if d['kind'] == 'RESTAction']
    uses = [d['metadata']['name'] for d in inc if any('endpointRef' in s and (s['endpointRef'] or {}).get('name', '').startswith('clickhouse') for s in d['spec']['api'])]
    expect(f, 'incidents-page: no RESTAction reads the telemetry store with the platform credential', uses, [])
    return f


CHECKS = [check_tenant_is_drawn_no_query, check_creator_still_sees_everything, check_console_for_a_creator_only, check_platform_reads_make_no_call,
          check_empty_state_and_lists, check_incident_side_draws_no_query, check_restactions_are_refused_to_readers]


def main():
    plain = tbi.Chart(tbi.render(os.path.join(HELM, 'alerts-page')))
    with_console = tbi.Chart(tbi.render(os.path.join(HELM, 'alerts-page'), ['observabilityConsoleUrl=https://console.example']))
    incidents = tbi.Chart(tbi.render(os.path.join(HELM, 'incidents-page')))
    args = {check_tenant_is_drawn_no_query: (plain,), check_creator_still_sees_everything: (plain,), check_console_for_a_creator_only: (with_console,),
            check_platform_reads_make_no_call: (plain,), check_empty_state_and_lists: (plain,), check_incident_side_draws_no_query: (incidents,),
            check_restactions_are_refused_to_readers: ()}
    failed = 0
    for check in CHECKS:
        try:
            problems = check(*args[check])
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed')
    return failed


if __name__ == '__main__':
    sys.exit(main())
