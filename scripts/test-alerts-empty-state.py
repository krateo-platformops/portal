#!/usr/bin/env python3
"""The /alerts empty state offers the way out, and New alert follows the caller's access (ALR-2).

The Alerts audit: with no alert at all the page said "Use New alert, top right", a dead end, and New alert was drawn for a caller
who may create alerts in no namespace. Now the card shows what an alert is, then New alert and, beside it, Ask Agentiko to suggest
alerts (Button intent agentiko: locked when Agentiko is not licensed, disabled with a reason when unreachable). New alert, in the
header and in the empty state, is disabled with a reason when the namespaces the caller may create alerts in were read and are none.

Checked over the chart as rendered:
  1. THE CARD shows the intro and the actions only when there is no alert at all, no read failed and no search is active; any other
     empty case keeps the one-line paragraph; the state chips stay first.
  2. canCreate (obs-alerts) is false only on a read, empty list of namespaces; a read that failed leaves New alert enabled.
  3. BOTH New alert buttons disable on canCreate == false with the same reason; the Ask button is an agentiko intent whose href is
     the server's suggestAskHref; the intro is static text with its key; the paragraph no longer sends the person "top right".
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
    ra = get(docs, 'RESTAction', 'obs-alerts')
    prog = ra['spec']['filter']

    def page(**more):
        data = {'alerts': {'items': []}, 'incidents': []}
        data.update(more)
        return jq(prog, data)

    # 1. The card.
    card = get(docs, 'Card', 'alerts-list-card')
    expr = template(next(t['expression'] for t in card['spec']['widgetDataTemplate'] if t['forPath'] == 'items'))
    ids = lambda out: [i['resourceRefId'] for i in jq(expr, out)]
    chips = 'alerts-status-chips'
    cases = [
        ('no alert at all', dict(failed=False, total=0, matched=0, q='', mayCreate=True), ['alerts-empty-intro', 'alerts-empty-actions', 'alerts-empty-services']),
        ('no alert at all, a caller who may not create (a tenant): no intro or service list, and no second New alert (the header draws it, greyed, with its reason)', dict(failed=False, total=0, matched=0, q='', mayCreate=False), ['alerts-empty']),
        ('no alert at all, the create probe unanswered', dict(failed=False, total=0, matched=0, q=''), ['alerts-empty']),
        ('no alert matches the search', dict(failed=False, total=3, matched=0, q='zzz'), [chips, 'alerts-empty']),
        ('the read failed', dict(failed=True, total=0, matched=0, q=''), ['alerts-empty']),
        ('none in this state', dict(failed=False, total=4, matched=0, q=''), [chips, 'alerts-empty']),
        ('alerts to list', dict(failed=False, total=4, matched=2, q='', view=''), [chips, 'alerts-cards']),
    ]
    for label, out, want in cases:
        if ids(out) != want:
            f.append(f'card, {label}: {ids(out)} != {want}')
    if 'flexes' not in card['spec']['widgetData']['allowedResources']:
        f.append('the card does not allow flexes')
    refs = {r['id'] for r in card['spec']['resourcesRefs']['items']}
    for i in ('alerts-empty-intro', 'alerts-empty-actions', 'alerts-empty-services'):
        if i not in refs:
            f.append(f'the card has no resourcesRef {i}')

    # 2. canCreate.
    for label, extra, want in [('no namespace', dict(createNamespaces=[]), False), ('one namespace', dict(createNamespaces=['team-a']), True),
                               ('the read failed', dict(createNamespaces=[], createNamespacesError=[{'code': 403}]), True)]:
        got = page(**extra).get('canCreate')
        if got is not want:
            f.append(f'canCreate, {label}: {got!r} != {want}')
    out = page(createNamespaces=['team-a'])
    if not out.get('suggestAskHref', '').startswith('/alerts?ask='):
        f.append(f'suggestAskHref: {out.get("suggestAskHref")!r}')
    step = next((s for s in ra['spec']['api'] if s['name'] == 'createNamespaces'), None)
    want_uaf = {'verb': 'create', 'group': 'observability.krateo.io', 'resourcesFrom': '["alerts"]', 'namespaceFrom': '.metadata.name'}
    form_stage = next(s for s in get(docs, 'RESTAction', 'alert-formdef')['spec']['api'] if s['name'] == 'namespaces')
    if step is None or step.get('userAccessFilter') != form_stage.get('userAccessFilter') or step['userAccessFilter'] != want_uaf:
        f.append('createNamespaces is not the create form\'s own namespace list (alert-formdef)')

    # 3. The buttons.
    for name in ('alerts-new', 'alerts-empty-new'):
        b = get(docs, 'Button', name)
        t = {x['forPath']: template(x['expression']) for x in b['spec'].get('widgetDataTemplate') or []}
        if 'disabled' not in t:
            f.append(f'{name}: no `disabled` template')
            continue
        if b['spec'].get('apiRef', {}).get('name') != 'obs-alerts':
            f.append(f'{name}: apiRef is not obs-alerts')
        want_type = 'primary' if name == 'alerts-new' else 'default'
        if b['spec']['widgetData'].get('type') != want_type:
            f.append(f'{name}: type is {b["spec"]["widgetData"].get("type")}, want {want_type} (the page header keeps the one filled button)')
        for flag, want in [(False, True), (True, False), (None, False)]:
            got = jq(t['disabled'], {} if flag is None else {'canCreate': flag})
            if got is not want:
                f.append(f'{name}: canCreate={flag} gives disabled={got}')
        wd = b['spec']['widgetData']
        if not wd.get('disabledReason') or wd.get('disabledReasonKey') != 'app.alerts.header.new-denied':
            f.append(f'{name}: reason {wd.get("disabledReason")!r}, key {wd.get("disabledReasonKey")!r}')
    ask = get(docs, 'Button', 'alerts-empty-ask')['spec']
    if ask['widgetData'].get('intent') != 'agentiko' or ask['widgetData'].get('labelKey') != 'app.alerts.empty.ask':
        f.append(f'the Ask button: intent {ask["widgetData"].get("intent")!r}, key {ask["widgetData"].get("labelKey")!r}')
    path = jq(template(ask['widgetDataTemplate'][0]['expression']), {'suggestAskHref': '/alerts?ask=x'})['navigate'][0]['path']
    if path != '/alerts?ask=x':
        f.append(f'the Ask button goes to {path!r}, not suggestAskHref')
    row = [i['resourceRefId'] for i in get(docs, 'Flex', 'alerts-empty-actions')['spec']['widgetData']['items']]
    if row != ['alerts-empty-new', 'alerts-empty-ask']:
        f.append(f'actions: {row}')
    intro = get(docs, 'Paragraph', 'alerts-empty-intro')['spec']
    if intro.get('widgetDataTemplate') or intro['widgetData'].get('textKey') != 'app.alerts.empty.intro':
        f.append('the intro is not static text with app.alerts.empty.intro')
    para = template(get(docs, 'Paragraph', 'alerts-empty')['spec']['widgetDataTemplate'][0]['expression'])
    if 'top right' in para:
        f.append('the empty paragraph still says "top right"')

    # 4. The services with telemetry: the create form's own query, read only for the empty state, as the reader login.
    svc = get(docs, 'RESTAction', 'alerts-services')
    step = next(s for s in svc['spec']['api'] if s['name'] == 'services')
    form_step = next(s for s in get(docs, 'RESTAction', 'alert-formdef')['spec']['api'] if s['name'] == 'services')
    if (step.get('path'), step.get('endpointRef')) != (form_step.get('path'), form_step.get('endpointRef')) or step.get('continueOnError') is not True:
        f.append('alerts-services is not the create form\'s services read (same path, same endpointRef, continueOnError)')
    row = lambda svc_, logs, spans: {'svc': svc_, 'logs': logs, 'spans': spans}
    data = {'services': {'data': [row('frontend', '10', '5'), row('snowplow', '4210', '1980'), row("it's", '9', '9'), row('authn', '3', '0')]}}
    out = jq(svc['spec']['filter'], data)
    if [s['name'] for s in out['services']] != ['snowplow', 'frontend', 'authn'] or out['failed'] is not False:
        f.append(f'alerts-services: {out}')
    if jq(svc['spec']['filter'], {'servicesError': [{'code': 500}]}) != {'services': [], 'failed': True}:
        f.append('alerts-services on a failed read')
    flex = get(docs, 'Flex', 'alerts-empty-services')['spec']
    items = template(flex['widgetDataTemplate'][0]['expression'])
    if jq(items, {'services': []}) != [] or len(jq(items, out)) != 2:
        f.append('alerts-empty-services draws nothing only when there is no service')
    # A read that failed is not "no services": one line says so. Control: a read that answered with no service draws nothing; the old items expression drew nothing for both.
    unread = jq(items, {'services': [], 'failed': True})
    if [i['resourceRefId'] for i in unread] != ['alerts-empty-services-unread'] or jq(items, {'services': [], 'failed': False}) != []:
        f.append(f'alerts-empty-services: a failed read gives {unread}, a read with no service must give nothing')
    if [i['resourceRefId'] for i in jq(items, {'failed': True})] != ['alerts-empty-services-unread']:
        f.append('alerts-empty-services: a failed read with no services field is still the unread line')
    line = get(docs, 'Paragraph', 'alerts-empty-services-unread')['spec']['widgetData']
    if line.get('textKey') != 'app.alerts.empty.services-unread' or 'can’t be read' not in line.get('text', ''):
        f.append('the unread line is not keyed app.alerts.empty.services-unread with its English text')

    for x in f:
        print(f'FAIL  {x}')
    print(f'{"PASS" if not f else "FAIL"}: the empty state offers New alert and Ask Agentiko; New alert follows the caller\'s access ({len(f)} failure(s))')
    return min(len(f), 125)


if __name__ == '__main__':
    sys.exit(main())
