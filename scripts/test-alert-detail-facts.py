#!/usr/bin/env python3
"""The alert detail and list say the rule in the same words, say since when it is in its state, say why the Console has no link, and ask on the alert's page (ALR-3).

  1. ONE SENTENCE. The list's Fires when column and the detail's Fires when fact come from one definition (_fires-when.tpl): for
     every shape of alert here, the row's `firesWhen` equals the detail's fact, and the table has the column in place of Threshold.
  2. THE FACTS carry their catalog keys (so the labels read in the person's language), and "OK since" follows the provider's
     stateSince. There is no "last checked": status.stateObservedAt moves only when the state changes, so it is not a check's time.
  3. THE CONSOLE CARD is always drawn: with a link its buttons, otherwise a sentence saying why (no console address, or no HyperDX
     alert), never an empty card or none.
  4. ASK AGENTIKO on the detail asks on the alert's own page (?ask= on /alerts/<ns>/<name>), not on /incidents.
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

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.environ.get('ALERTS_CHART') or os.path.join(os.path.dirname(HERE), 'helm', 'alerts-page')
RELEASE_NS = 'krateo-alerts-page'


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


def jq(program, data):
    proc = subprocess.run(_jqprog.argv('jq', program), input=json.dumps(data), capture_output=True, text=True)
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
    detail = get(docs, 'RESTAction', 'alert-detail')['spec']['filter']
    lst = get(docs, 'RESTAction', 'obs-alerts')['spec']['filter']

    def alert(spec, status=None, name='a1', annotations=None):
        meta = {'name': name, 'namespace': 'team-a'}
        if annotations:
            meta['annotations'] = annotations
        return {'metadata': meta, 'spec': spec, 'status': dict({'state': 'OK', 'hyperdxAlertId': 'h1', 'hyperdxDashboardId': 'd1'}, **(status or {}))}

    def page(al, **more):
        return jq(detail, dict({'name': al['metadata']['name'], 'namespace': 'team-a', 'alert': al, 'incidents': {'items': []}, 'mayCreate': {'allowed': True}}, **more))   # a creator: tenant mode is scripts/test-alerts-tenant.py

    def row(al):
        out = jq(lst, {'alerts': {'items': [al]}, 'incidents': [], 'status': 'all'})
        return out['rows'][0] if out['rows'] else None

    # 1. One sentence.
    specs = [{'threshold': 5, 'interval': '5m', 'where': "ServiceName = 'snowplow'"}, {'threshold': 1, 'interval': '1h'},
             {'threshold': 3, 'thresholdType': 'below', 'interval': '30s', 'source': 'traces'},
             {'threshold': 2, 'thresholdType': 'between', 'thresholdMax': 9, 'interval': '1d', 'consecutiveWindows': 3},
             {'metricRef': {'name': 'cpu'}, 'aggregation': 'p95', 'threshold': 80, 'thresholdType': 'above_exclusive', 'groupBy': ['pod'], 'interval': '15m'}]
    for sp in specs:
        al = alert(sp)
        fact = next((x['value'] for x in page(al).get('facts', []) if x['label'] == 'Fires when'), None)
        r = row(al)
        if not fact or r is None or r.get('firesWhen') != fact:
            f.append(f'the list says {r and r.get("firesWhen")!r}, the detail says {fact!r}, for {sp}')
    cols = [c['valueKey'] for c in get(docs, 'Table', 'obs-alerts')['spec']['widgetData']['columns']]
    if 'firesWhen' not in cols or 'threshold' in cols:
        f.append(f'table columns: {cols}')

    # The incidents table compares and sorts rows: its Started column is a date ("16 Dec, 11:00"), not "2 days ago".
    tx = get(docs, 'Table', 'alert-detail-incidents-table')['spec']['widgetDataTemplate'][0]['expression']
    if 'valueKey:"started"' not in tx or 'format:"moment"' not in tx or 'format:"ago"' in tx:
        f.append('the incidents table Started column is not a moment')

    # 2. The facts.
    ok = alert(specs[0], {'stateSince': '2026-12-01T10:00:00+00:00', 'stateObservedAt': '2026-12-14T09:58:00+00:00'})
    facts = page(ok).get('facts', [])
    if [x for x in facts if not x.get('labelKey', '').startswith('app.alerts.detail.fact-')]:
        f.append(f'a fact without its catalog key: {facts}')
    since = [x for x in facts if x['label'] == 'OK since']
    if len(since) != 1 or since[0].get('format') != 'ago' or not since[0]['value'].startswith('2026-12-01T10:00:00'):
        f.append(f'OK since: {since}')
    if any(str(x.get('value', '')).startswith('2026-12-14T09:58') or x['label'] == 'Last checked' for x in facts):
        f.append(f'the last change of state is shown as a check: {facts}')

    # 3. The Console card.
    flex = get(docs, 'Flex', 'alert-detail-console')['spec']
    items = template(flex['widgetDataTemplate'][0]['expression'])
    ids = lambda out: [i['resourceRefId'] for i in jq(items, out)]
    # the console address is the chart's value: render twice
    base = page(ok)
    if base.get('consoleNone') != 'url':
        f.append(f'no console address: consoleNone {base.get("consoleNone")!r}')
    if ids(base) != ['alert-detail-console-no-url']:
        f.append(f'no console address: {ids(base)}')
    if ids(dict(base, consoleNone='id')) != ['alert-detail-console-no-id']:
        f.append('no HyperDX alert: not said')
    linked = dict(base, consoleNone='', alertLink='https://hdx/alerts/h1', dashboardLink='https://hdx/dashboards/d1')
    if ids(linked) != ['alert-detail-hyperdx-alert', 'alert-detail-hyperdx-dashboard']:
        f.append(f'linked: {ids(linked)}')
    # The Console card is left out while no console address is set (it would only say there is none).
    if page(alert(specs[0], {'hyperdxAlertId': '', 'hyperdxDashboardId': ''})).get('sections', {}).get('console') is not False:
        f.append('the Console card is drawn with no console address')
    for n in ('alert-detail-console-no-url', 'alert-detail-console-no-id'):
        w = get(docs, 'Paragraph', n)['spec']['widgetData']
        if not w.get('textKey', '').startswith('app.alerts.detail.console-no-'):
            f.append(f'{n}: no key')

    # 4. Ask on the alert's page.
    href = page(ok).get('askHref', '')
    if not href.startswith('/alerts/team-a/a1?ask='):
        f.append(f'askHref: {href[:60]!r}')

    # 5. Severity (the CRD's optional spec.severity, mirrored by alert-provider in status.severity): a pill in the list, a fact on the detail.
    sev = alert(dict(specs[0], severity='Low'), {'severity': 'High'})
    if row(sev).get('severity') != 'High' or row(alert(dict(specs[0], severity='Critical'))).get('severity') != 'Critical' or row(alert(specs[0])).get('severity') != '':
        f.append('the row\'s severity is not status.severity, else spec.severity, else empty')
    if [x['value'] for x in page(sev).get('facts', []) if x['label'] == 'Severity'] != ['High'] or any(x['label'] == 'Severity' for x in page(alert(specs[0])).get('facts', [])):
        f.append('the Severity fact')
    table = get(docs, 'Table', 'obs-alerts')['spec']
    if 'severity' not in [c['valueKey'] for c in table['widgetData']['columns']]:
        f.append('no Severity column')
    cells = jq(template(next(t for t in table['widgetDataTemplate'] if t['forPath'] == 'dataSource')['expression']), {'rows': [dict(row(sev), name='a', routeNs='n', routeName='a'), dict(row(alert(specs[0])), name='b', routeNs='n', routeName='b')]})
    got = [next(c for c in r if c['valueKey'] == 'severity') for r in cells]
    if (got[0].get('kind'), got[0].get('stringValue'), got[0].get('color')) != ('tag', 'High', 'orange') or got[1].get('stringValue') != '—':
        f.append(f'the severity cells: {got}')
    # Severity is a rarely used setting: the form's own schema carries it (a select, with its own title), and the layout leaves it to the collapse.
    layout = [x for r in get(docs, 'Form', 'alert-create')['spec']['widgetData']['fieldLayout'] for x in r['fields']]
    if 'severity' in layout:
        f.append(f'severity is placed among the everyday rows: {layout}')

    # 6. What it watches is a fact with a keyed label (not words inside the markdown), and the tabs carry keys.
    wf = [x for x in page(alert(specs[0])).get('facts', []) if x['label'] == 'Watches']
    if len(wf) != 1 or wf[0].get('labelKey') != 'app.alerts.detail.fact-watches' or wf[0]['value'] != "logs where ServiceName = 'snowplow'":
        f.append(f'the Watches fact: {wf}')
    if 'Watches' in page(alert(specs[0])).get('detailsMd', ''):
        f.append('the markdown still says Watches')
    tabs = template(get(docs, 'Tabs', 'alert-detail-tabs')['spec']['widgetDataTemplate'][0]['expression'])
    for n_open, key in [(0, 'app.alerts.detail.tab-incidents'), (2, 'app.alerts.detail.tab-incidents-open')]:
        items = jq(tabs, {'sections': {'incident': True}, 'incidentsTab': 'Incidents', 'incidentsOpen': n_open})
        if items[0].get('labelKey') != key or items[0].get('labelParams') != {'count': n_open} or items[-1].get('labelKey') != 'app.alerts.detail.tab-manifest':
            f.append(f'tabs with {n_open} open: {items}')
    if page(alert(specs[0])).get('incidentsOpen') != 0:
        f.append('incidentsOpen')

    # 7. The header's state pill and Paused pill carry catalog keys.
    tags = template(next(x['expression'] for x in get(docs, 'PageHeader', 'alert-detail-page-header')['spec']['widgetDataTemplate'] if x['forPath'] == 'tags'))
    for label, color, want in [('Firing', 'red', 'app.alerts.state.firing'), ('Pending', 'orange', 'app.alerts.state.pending'), ('OK', 'green', 'app.alerts.state.ok'), ('Not evaluated', 'gray', 'app.alerts.state.not-evaluated-one')]:
        got = jq(tags, {'stateLabel': label, 'stateColor': color})
        if got[0].get('labelKey') != want or got[0]['label'] != label:
            f.append(f'the {label} pill: {got}')
    got = jq(tags, {'stateLabel': 'OK', 'stateColor': 'green', 'paused': True})
    if len(got) != 2 or got[1].get('labelKey') != 'app.alerts.detail.tag-paused':
        f.append(f'the Paused pill: {got}')

    # A person who may not read the alert gets no state pill and no Edit, Pause or Delete; one who may keeps them.
    for who, probe, shown in [('refused', {'mayGet': {'allowed': False}}, False), ('allowed', {'mayGet': {'allowed': True}}, True)]:
        refused_page = jq(detail, {'name': 'a1', 'namespace': 'team-a', 'alert': {} if not shown else alert({'threshold': 5, 'interval': '5m'}), 'incidents': {'items': []},
                                   'mayCreate': {'allowed': True}, 'mayUpdate': {'allowed': True}, 'mayDelete': {'allowed': True}, **probe})
        pills = jq(tags, refused_page)
        if bool(pills) != shown or refused_page.get('canUpdate') != shown or refused_page.get('canDelete') != shown:
            f.append(f'a caller who is {who} on the alert: pills {pills}, canUpdate {refused_page.get("canUpdate")}, canDelete {refused_page.get("canDelete")}')
    # The severity word is a catalog key, as in the alerts list.
    sev_page = page(alert({'threshold': 5, 'interval': '5m', 'severity': 'High'}))
    sev = next((x for x in sev_page.get('facts', []) if x['label'] == 'Severity'), {})
    if sev.get('valueKey') != 'app.incidents.severity.high' or sev.get('value') != 'High':
        f.append(f'the Severity fact: {sev}')
    sev_row = row(alert({'threshold': 5, 'interval': '5m', 'severity': 'High'}))
    cell_expr = get(docs, 'Table', 'obs-alerts')['spec']['widgetDataTemplate']
    if 'app.incidents.severity.high' not in json.dumps(cell_expr):
        f.append('the alerts list severity tag has no stringValueKey')

    # Firing with no incident opened: what to do next follows what the caller may read (the provider's logs are an administrator's), each in its own widget.
    firing = alert({'threshold': 5, 'interval': '5m'}, {'state': 'ALERT', 'conditions': [{'type': 'OpensIncidents', 'status': 'True'}]})
    got = (page(firing)['sections']['noIncident'], page(firing, mayCreate={'allowed': False})['sections']['noIncident'], page(alert({'threshold': 5, 'interval': '5m'}))['sections']['noIncident'])
    if got != ('logs', 'ask', ''):
        f.append(f'no incident opened: a creator is told to check the logs, anyone else to ask an administrator, a quiet alert nothing: {got}')
    flex = get(docs, 'Flex', 'page-alert-detail')['spec']['widgetDataTemplate'][0]['expression']
    words = {n: get(docs, 'Alert', n)['spec']['widgetData'] for n in ('alert-detail-no-incident-logs', 'alert-detail-no-incident-ask')}
    if [(w['titleKey'], w['descriptionKey']) for w in words.values()] != [('app.alerts.detail.no-incident-title', 'app.alerts.detail.no-incident-check-logs'), ('app.alerts.detail.no-incident-title', 'app.alerts.detail.no-incident-ask-admin')] or 'administrator' in words['alert-detail-no-incident-logs']['description'] or 'logs' in words['alert-detail-no-incident-ask']['description'] or 'alert-detail-no-incident-ask' not in flex:
        f.append(f'the two warnings, each with its own words and keys: {words}')

    for x in f:
        print(f'FAIL  {x}')
    print(f'{"PASS" if not f else "FAIL"}: one sentence in the list and the detail; since when; the Console says why; Ask stays on the alert ({len(f)} failure(s))')
    return min(len(f), 125)


if __name__ == '__main__':
    sys.exit(main())
