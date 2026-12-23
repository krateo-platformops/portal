#!/usr/bin/env python3
"""The /alerts list reads in the person's language: tiles, chips, cards, range words and chart axis name catalog keys (ALR-2).

The Italian shots showed English tiles ("With unresolved incidents"), chips, "in the last 7 days"... obs-alerts now sends each text with its
catalog key (and ICU params) beside the English literal, as incidents-list does, and the widgets read those fields:
  1. every tile has a titleKey, and a detailKey (with params) when it has a detail, also the unread ones;
  2. every chip has a labelKey; every card row has tag/detail (state, footer) with keys and params, and a tooltip key when an incident is open;
  3. rangeKey names the range's words; the two cards' `extra` is a literal with that computed key (never a forPath of `extra`);
  4. the Listies read `{detail}`, `{tag}`, `{tooltip}`; the chart axis has its title key.
ALERTS_CHART=<origin/main's chart> is the control: it fails there.

Uses `helm` and `jq`. Exit code = number of failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import itertools
import re
import json
import os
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
    lst = get(docs, 'RESTAction', 'obs-alerts')['spec']['filter']

    def alert(name, state='ALERT', paused=False, interval='5m'):
        meta = {'name': name, 'namespace': 'krateo-alerts'}
        if paused:
            meta['annotations'] = {'krateo.io/paused': 'true'}
        return {'metadata': meta, 'spec': {'threshold': 1, 'interval': interval},
                'status': {'state': state, 'hyperdxAlertId': 'h', 'stateSince': '2026-12-01T10:00:00Z', 'okSince': '2026-12-01T10:00:00Z'}}

    nev = jq(lst, {'alerts': {'items': [{'metadata': {'name': 'n1', 'namespace': 'krateo-alerts'}, 'spec': {'threshold': 1}, 'status': {'state': 'OK'}}]}, 'incidents': [], 'status': 'all'})
    if nev['rows'][0]['tagParams'] != {'state': 'not_evaluated', 'paused': 'false'}:
        f.append(f'a not evaluated card: {nev["rows"][0]["tagParams"]}')
    inc = [{'alert': 'a1', 'ns': 'krateo-alerts', 'state': 'Open', 'at': '2026-12-14T10:00:00Z'}, {'alert': 'a1', 'ns': 'krateo-alerts', 'state': 'Open', 'at': '2026-12-14T11:00:00Z'}]
    out = jq(lst, {'alerts': {'items': [alert('a1'), alert('a2', 'OK'), alert('a3', 'PENDING', True, '1h')]}, 'incidents': inc, 'status': 'all'})
    for s in out['stats']:
        if not s.get('titleKey', '').startswith('app.alerts.'):
            f.append(f'tile {s["title"]!r} has no titleKey')
        if s.get('detail') and not s.get('detailKey'):
            f.append(f'tile {s["title"]!r}: a detail with no key: {s["detail"]!r}')
    by = {s['title']: s for s in out['stats']}
    if by['Firing'].get('detailKey') != 'app.alerts.stats.detail-of-total' or by['Firing'].get('detailParams') != {'count': 3}:
        f.append(f'Firing detail: {by["Firing"].get("detailKey")}, {by["Firing"].get("detailParams")}')
    if by['With unresolved incidents'].get('detailKey') != 'app.alerts.stats.detail-not-resolved' or by['With unresolved incidents']['detailParams'] != {'count': 2}:
        f.append(f'unresolved detail: {by["With unresolved incidents"]}')
    bad = jq(lst, {'alerts': {'items': [alert('a1')]}, 'incidents': None, 'incidentsError': [{'code': 500}], 'status': 'all'})
    unread = [s for s in bad['stats'] if s['title'] == 'With unresolved incidents']
    if not unread or unread[0].get('detailKey') != 'app.alerts.stats.detail-incidents-unread':
        f.append(f'unread incidents tile: {unread}')
    if any(not c.get('labelKey') for c in out['chips']):
        f.append(f'a chip without a key: {[c["label"] for c in out["chips"] if not c.get("labelKey")]}')
    r1 = next(r for r in out['rows'] if r['routeName'] == 'a1')
    r3 = next(r for r in out['rows'] if r['routeName'] == 'a3')
    # an ICU select key is an identifier: a hyphen makes the whole message unparseable and the literal shows (found in the Italian shots)
    if any('-' in str(v) for r in out['rows'] for v in r['tagParams'].values()):
        f.append('a tag param holds a hyphen: it is a select key')
    if (r1['tagKey'], r1['tagParams']) != ('app.alerts.cards.state', {'state': 'alert', 'paused': 'false'}) or (r3['tagKey'], r3['tagParams']) != ('app.alerts.detail.tag-paused', {}):
        f.append(f'card state: {r1["tagParams"]}, {r3["tagParams"]}')
    if r1['detailKey'] != 'app.alerts.cards.foot' or r1['detailParams']['since_kind'] != 'alert' or r1['detailParams']['interval'] != 'none' or r1['detailParams']['sep'] != 'no':
        f.append(f'card footer: {r1["detailParams"]}')
    # The date reaches the browser as a time token, so it is written as a date in the viewer's zone, never as the ISO string.
    if not re.fullmatch(r'\{moment:\d{4}-\d\d-\d\dT[0-9:]+Z\}', str(r1['detailParams'].get('since', ''))):
        f.append(f'the footer date is not a moment token: {r1["detailParams"].get("since")!r}')
    if r3['detailParams']['since_kind'] != 'none' or r3['detailParams']['sep'] != 'no' or r3['detailParams']['interval'] != 'none':
        f.append(f'a footer with no state time: {r3["detailParams"]}')
    if r1.get('tooltipKey') != 'app.alerts.cards.unresolved' or r1['tooltipParams'] != {'count': 2}:
        f.append(f'card tooltip: {r1.get("tooltipKey")}')
    for rng in ('24h', '7d', '30d'):
        k = jq(lst, {'alerts': {'items': []}, 'incidents': [], 'range': rng}).get('rangeKey')
        if k != f'app.alerts.cards.range-{rng}':
            f.append(f'rangeKey for {rng}: {k!r}')

    def tmpl(kind, name):
        return {t['forPath']: t['expression'] for t in get(docs, kind, name)['spec'].get('widgetDataTemplate') or []}
    for name in ('alerts-incident-trend-card', 'alerts-top-incidents-card'):
        t = tmpl('Card', name)
        spec = get(docs, 'Card', name)['spec']['widgetData']
        if 'extra' in t or 'extraKey' not in t or not isinstance(spec.get('extra'), str) or not spec['extra']:
            f.append(f'{name}: extra is not a literal with a computed extraKey: {sorted(t)}')
    it = get(docs, 'Listy', 'alerts-stats')['spec']['widgetData']['itemTemplate']
    if it.get('subPrimaryText') != '{detail}':
        f.append(f'alerts-stats reads {it.get("subPrimaryText")!r}')
    ct = get(docs, 'Listy', 'alerts-cards')['spec']['widgetData']['itemTemplate']
    if (ct.get('secondaryText'), ct.get('subSecondaryText'), ct.get('status', {}).get('tooltip')) != ('{tag}', '{detail}', '{tooltip}'):
        f.append(f'alerts-cards reads {ct.get("secondaryText")!r}, {ct.get("subSecondaryText")!r}, {ct.get("status", {}).get("tooltip")!r}')
    axis = get(docs, 'BarChart', 'alerts-incident-trend')['spec']['widgetData']['axis']['y']
    if not axis.get('titleKey'):
        f.append('the chart axis has no titleKey')

    for x in f:
        print(f'FAIL  {x}')
    print(f'{"PASS" if not f else "FAIL"}: the list texts carry their catalog keys and the widgets read them ({len(f)} failure(s))')
    return min(len(f), 125)


if __name__ == '__main__':
    sys.exit(main())
