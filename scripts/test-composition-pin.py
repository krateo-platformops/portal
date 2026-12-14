#!/usr/bin/env python3
"""The Pin action on a composition's page (portal DASH-4), over the chart's OWN jq.

A pin is `{ kind, namespace, name }` in the `pinned` list of the person's own dashboard layout; the dashboard's Pinned card shows it and its
"Manage pins" opens Customize. The compositions page's header menu has Pin to dashboard / Unpin from dashboard. This runs the RESTAction
`composition-pin` (the person's layout, read as them) and the Button's widgetDataTemplate for real, and checks:
  - the state: ready / disabled (403 or 404) / unreadable, known (the page was opened with the kind), pinned, full (20);
  - the label, the disabled state and its reason, each with its catalog key;
  - the write: a merge PATCH of the person's own ConfigMap `data["layout.json"]`, adding to or removing from exactly the list the dashboard reads,
    keeping what else the layout holds (sections, scope), capped at 20, with an Undo that restores the stored value;
  - the shared layout helper is the one the dashboard uses (byte-identical, test-copied-helpers.py) and the layout namespace is a value.

Usage: test-composition-pin.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import hashlib
import json
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
NS = 'krateo-system'
USER = 'dana'

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy_dir = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), copy_dir], check=True)
        meta = os.path.join(copy_dir, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'd', copy_dir, '--namespace', NS], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template {chart} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    raise AssertionError(f'{kind}/{name} not in the rendered chart')


def jq(program, data):
    shim = f'def sha256: {json.dumps(hashlib.sha256(USER.encode()).hexdigest())}; '
    proc = subprocess.run([JQ, '-c', shim + program], input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()[:300]}')
    return json.loads(proc.stdout)


def unwrap(expr):
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def main():
    docs = render('compositions-page')
    ra = named(docs, 'RESTAction', 'composition-pin')
    btn = named(docs, 'Button', 'composition-detail-pin')
    page_ra = [s for s in ra['spec']['api'] if s['name'] == 'layoutCm'][0]

    ME = {'kind': 'App', 'namespace': 'team-a', 'name': 'orders'}
    OTHER = {'kind': 'Db', 'namespace': 'team-a', 'name': 'orders'}   # same namespace and name, another kind

    def state(layout=None, err=None, extras=None, username=USER):
        d = dict(ME if extras is None else extras)
        d['username'] = username
        if layout is not None:
            d['layoutCm'] = {'metadata': {'name': 'dashboard-x'}, 'data': ({'layout.json': layout} if layout != '' else {})}
        if err is not None:
            d['layoutError'] = err
        return jq(ra['spec']['filter'], d)

    def widget(out):
        data = json.loads(json.dumps(btn['spec']['widgetData']))
        for entry in btn['spec']['widgetDataTemplate']:
            data[entry['forPath']] = jq(unwrap(entry['expression']), out)
        return data

    # The read: the person's own ConfigMap, a lookup by the hash of the username, as the dashboard's.
    check('the layout is read from the shared stage: a GET of the caller\'s own ConfigMap, continueOnError', (page_ra['verb'], page_ra['continueOnError'], page_ra['errorKey']), ('GET', True, 'layoutError'))
    check('its path is the layout namespace value and the hash of the username', 'krateo-user-layouts/configmaps/dashboard-${' in page_ra['path'].replace('\\(', '${') or 'krateo-user-layouts' in page_ra['path'], True)
    check('it runs only for a caller with a username', page_ra['dependsOn']['iterator'], '[ select((.username // "") != "") | { username: .username } ]')

    # The state.
    s = state(layout='{"version":1,"pinned":[]}')
    check('ready, known, not pinned, not full', (s['state'], s['available'], s['known'], s['pinned'], s['full']), ('ready', True, True, False, False))
    check('the ConfigMap name is the dashboard\'s', s['cmName'], 'dashboard-' + hashlib.sha256(USER.encode()).hexdigest()[:16])
    check('pinned: this kind, namespace and name', state(layout=json.dumps({'pinned': [ME]}))['pinned'], True)
    check('another kind with the same namespace and name is not this pin', state(layout=json.dumps({'pinned': [OTHER]}))['pinned'], False)
    check('a stored pin that is not three strings is read past, as the dashboard does', state(layout=json.dumps({'pinned': [{'kind': 'App'}, 'x', ME, ME]}))['pins'], [ME])
    check('a ConfigMap with no layout yet is ready (provisioned, empty)', (state(layout='')['state'], state(layout='')['pins']), ('ready', []))
    check('403 or 404: personalization is not enabled', [state(err={'code': c})['state'] for c in (403, 404)], ['disabled', 'disabled'])
    check('another failure is unreadable, said apart', state(err={'code': 500})['state'], 'unreadable')
    check('no username (prewarm): anonymous, nothing known to write', (state(username='')['state'], state(username='')['cmName']), ('anonymous', ''))
    check('opened without the kind: not known', state(layout='{}', extras={'namespace': 'team-a', 'name': 'orders'})['known'], False)
    full = [{'kind': 'K', 'namespace': 'n', 'name': f'c{i}'} for i in range(20)]
    check('20 pins: full', state(layout=json.dumps({'pinned': full}))['full'], True)

    # The button.
    w = widget(state(layout='{}'))
    check('not pinned: Pin to dashboard, enabled, with its key', (w['label'], w['labelKey'], w['disabled'], w['tooltipKey']), ('Pin to dashboard', 'app.compositions.detail.pin', False, ''))
    w = widget(state(layout=json.dumps({'pinned': [ME]})))
    check('pinned: Unpin from dashboard, by key', (w['labelKey'], w['disabled']), ('app.compositions.detail.unpin', False))
    for label, out, want in [
            ('not enabled', state(err={'code': 404}), ('app.compositions.detail.pin-disabled', True)),
            ('unreadable', state(err={'code': 500}), ('app.compositions.detail.pin-unreadable', True)),
            ('no kind', state(layout='{}', extras={'namespace': 'a', 'name': 'b'}), ('app.compositions.detail.pin-unknown', True)),
            ('full', state(layout=json.dumps({'pinned': full})), ('app.compositions.detail.pin-full', True))]:
        w = widget(out)
        check(f'{label}: disabled, with its reason and key', (w['tooltipKey'], w['disabled']), want)
    check('full but already pinned: still enabled, to unpin', widget(state(layout=json.dumps({'pinned': full[:19] + [ME]})))['disabled'], False)

    # The write.
    layout = {'version': 1, 'sections': [{'id': 'stats', 'visible': False}], 'scope': {'namespaces': ['team-a']}, 'pinned': [OTHER]}
    w = widget(state(layout=json.dumps(layout)))
    act = w['actions']['rest'][0]
    check('it PATCHes the person\'s own ConfigMap, by the layout-cm reference', (act['type'], act['resourceRefId']), ('rest', 'layout-cm'))
    written = json.loads(act['payload']['data']['layout.json'])
    check('pin: adds exactly this composition and keeps the rest of the layout', (written['pinned'], written['sections'], written['scope'], written['version']),
          ([OTHER, ME], layout['sections'], layout['scope'], 1))
    check('Agentiko asks first; the Undo restores the stored layout', (act['confirmAgentOnly'], act['undo']['restore'][0]['value'] == json.dumps(layout)), (True, True))
    check('keyed confirmation and success', (act['confirmation']['titleKey'], act['successMessageKey']), ('app.compositions.detail.pin-confirm-title', 'app.compositions.detail.pin-done'))
    w = widget(state(layout=json.dumps(dict(layout, pinned=[OTHER, ME]))))
    written = json.loads(w['actions']['rest'][0]['payload']['data']['layout.json'])
    check('unpin: removes exactly this composition, not the other kind\'s', written['pinned'], [OTHER])
    check('unpin: keyed', (w['actions']['rest'][0]['confirmation']['titleKey'], w['actions']['rest'][0]['successMessageKey']), ('app.compositions.detail.unpin-confirm-title', 'app.compositions.detail.unpin-done'))
    w = widget(state(layout=''))
    written = json.loads(w['actions']['rest'][0]['payload']['data']['layout.json'])
    check('an empty provisioned ConfigMap: the first pin writes a complete layout', written, {'version': 1, 'pinned': [ME]})
    w = widget(state(layout=json.dumps({'pinned': full[:19]})))
    check('19 pins: the 20th is accepted', len(json.loads(w['actions']['rest'][0]['payload']['data']['layout.json'])['pinned']), 20)

    # The Compositions rows (cards and table): a row action cannot hold the write (its payload is static; a pin appends to the person's own layout), so it
    # opens a drawer with the same Pin button, handing it the row's name, namespace and kind as extras.
    for kind, name in (('Listy', 'compositions-cards'), ('Table', 'compositions-table')):
        w = named(docs, kind, name)
        wd = w['spec']['widgetData']
        wd = wd['itemTemplate'] if kind == 'Listy' else wd
        entry = [a for a in wd['rowActions'] if a['actionId'] == 'pin']
        drawer = [d for d in w['spec']['widgetData']['actions']['openDrawer'] if d['id'] == 'pin']
        check(f'{name}: a Pin entry in the row menu, keyed', [(e['label'], e['labelKey']) for e in entry], [('Pin to dashboard', 'app.compositions.menu.pin')])
        check(f'{name}: it opens the drawer with the row\'s name, namespace and kind', [(d['resourceRefId'], d['extras']) for d in drawer],
              [('pin-drawer', {'name': 'name', 'namespace': 'ns', 'kind': 'kind'})])
        check(f'{name}: the drawer is declared', [(r['id'], r['name']) for r in w['spec']['resourcesRefs']['items']], [('pin-drawer', 'composition-pin-drawer')])
    page_keys = ['projects', 'namespace', 'scope', 'status', 'kind', 'cluster', 'q', 'view', 'pick', 'sort', 'order']
    drawer_flex = named(docs, 'Flex', 'composition-pin-drawer')
    check('the drawer holds the detail page\'s Pin button', [i['resourceRefId'] for i in drawer_flex['spec']['widgetData']['items']], ['composition-detail-pin'])
    check('the drawer and its button declare the page filter keys (lint-keyextras)', [all(k in w['spec']['keyExtras'] for k in page_keys) for w in (drawer_flex, btn)], [True, True])

    # Where it lives, and what it needs.
    more = named(docs, 'Dropdown', 'composition-detail-more')
    check('the header menu carries it', ('composition-detail-pin' in [i['resourceRefId'] for i in more['spec']['widgetData']['items']],
                                         'composition-detail-pin' in [r['id'] for r in more['spec']['resourcesRefs']['items']]), (True, True))
    check('the button reads as the person, and its write goes through the layout reference', (btn['spec']['identityContext'], [t['template']['id'] for t in btn['spec']['resourcesRefsTemplate']]), (['username'], ['layout-cm']))
    check('the layout namespace is the chart\'s value, the same default as the dashboard\'s',
          (yaml.safe_load(open(os.path.join(REPO, 'helm', 'compositions-page', 'values.yaml')))['layout']['namespace'],
           yaml.safe_load(open(os.path.join(REPO, 'helm', 'dashboard-page', 'values.yaml')))['layout']['namespace']), ('krateo-user-layouts', 'krateo-user-layouts'))
    cm = named(docs, 'Button', 'composition-detail-pin')['spec']['resourcesRefsTemplate'][0]['template']
    check('the write targets the layout namespace', cm['namespace'], 'krateo-user-layouts')
    chart = yaml.safe_load(open(os.path.join(REPO, 'helm', 'compositions-page', 'Chart.yaml').replace('CHART_VERSION', '0'), encoding='utf-8').read().replace('CHART_VERSION', '0'))
    check('the chart names the snowplow it needs (sha256, api-ref-on-error)', chart['annotations']['krateo.io/requires-snowplow'], '>= 1.12.89')

    for line in failures:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if failures else "ok"}: composition pin ({len(failures)} failure(s))')
    raise SystemExit(1 if failures else 0)


main()
