#!/usr/bin/env python3
"""The composition detail header's actions (approved redesign, step 2), over the rendered chart.

  - the row holds only Ask Agentiko and "Edit values" (the ONE primary action), then the menu;
  - View blueprint (a secondary button), View cluster (a remote composition only), Refresh, Pause and
    Delete live under the "More actions" Dropdown, in that order;
  - the re-read button is labelled "Refresh", not "Sync": it only GETs the composition again for the
    page (the controller does not reconcile), so it keeps its icon and its GET.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        chart = os.path.join(copy, 'Chart.yaml')
        with open(chart, encoding='utf-8') as handle:
            text = handle.read().replace('CHART_VERSION', '0.0.0')
        with open(chart, 'w', encoding='utf-8') as handle:
            handle.write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if d}


def main():
    docs = render()
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')

    row = docs[('Flex', 'composition-detail-actions')]['spec']['widgetData']['items']
    check('row order', [i['resourceRefId'] for i in row],
          ['composition-detail-diagnose', 'composition-detail-edit', 'composition-detail-more'])
    more = docs[('Dropdown', 'composition-detail-more')]
    menu = more['spec']['widgetData']
    check('menu items', [i['resourceRefId'] for i in menu['items']],
          ['composition-detail-blueprint', 'composition-detail-sync', 'composition-detail-pause', 'composition-detail-delete'])
    check('menu name', menu['ariaLabel'], 'More actions')
    expr = next(t['expression'] for t in more['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip().removeprefix('${').removesuffix('}').strip()
    for label, cluster, want in [
        ('this platform', {'name': 'This platform', 'hub': True}, []),
        ('no cluster', {}, []),
        ('a remote cluster', {'name': 'prod-eu', 'hub': False}, ['composition-detail-cluster']),
    ]:
        got = json.loads(subprocess.run([JQ, '-c', expr], input=json.dumps({'cluster': dict(cluster, openable=True), 'blueprintOpenable': True}), capture_output=True, text=True, check=True).stdout)
        check(f'menu, {label}', [i['resourceRefId'] for i in got],
              ['composition-detail-blueprint'] + want + ['composition-detail-sync', 'composition-detail-pause', 'composition-detail-delete'])
    # DET-1: a caller who cannot open the blueprint or the cluster page gets no entry for it (their name is plain text in the Metadata card).
    got = json.loads(subprocess.run([JQ, '-c', expr], input=json.dumps({'cluster': {'name': 'prod-eu', 'hub': False, 'openable': False}, 'blueprintOpenable': False}), capture_output=True, text=True, check=True).stdout)
    check('menu, nothing the caller can open', [i['resourceRefId'] for i in got], ['composition-detail-sync', 'composition-detail-pause', 'composition-detail-delete'])
    declared = {r['id'] for r in more['spec']['resourcesRefs']['items']}
    check('every menu item is declared', declared >= {'composition-detail-blueprint', 'composition-detail-cluster', 'composition-detail-sync',
                                                       'composition-detail-pause', 'composition-detail-delete'}, True)

    buttons = {name: docs[('Button', name)]['spec']['widgetData'] for name in
               ['composition-detail-blueprint', 'composition-detail-diagnose', 'composition-detail-sync', 'composition-detail-edit']}
    check('one primary, and it is Edit values', [(n, b['label']) for n, b in buttons.items() if b.get('type') == 'primary'],
          [('composition-detail-edit', 'Edit values')])
    check('View blueprint is a secondary button', (buttons['composition-detail-blueprint']['label'], buttons['composition-detail-blueprint']['type']), ('View blueprint', 'default'))
    cluster = docs[('Button', 'composition-detail-cluster')]['spec']['widgetData']
    check('View cluster is a secondary button', (cluster['label'], cluster['type']), ('View cluster', 'default'))
    refresh = buttons['composition-detail-sync']
    check('the re-read button says Refresh', (refresh['label'], refresh['icon']), ('Refresh', 'fa-arrows-rotate'))
    action = next(a for a in refresh['actions']['rest'] if a['id'] == refresh['clickActionId'])
    ref = next(r for r in docs[('Button', 'composition-detail-sync')]['spec']['resourcesRefsTemplate']
               if r['template']['id'] == action['resourceRefId'])['template']
    check('Refresh only re-reads the composition', (ref['verb'], action['successMessage']), ('GET', 'Composition refreshed'))

    check('the blueprint label is static', [t['forPath'] for t in docs[('Button', 'composition-detail-blueprint')]['spec']['widgetDataTemplate']], ['actions'])

    tmpl = docs[('Descriptions', 'descriptions-composition-detail-metadata')]['spec']['widgetDataTemplate']
    expr = next(t['expression'] for t in tmpl if t['forPath'] == 'items').strip().removeprefix('${').removesuffix('}').strip()
    data = {'detail': {'metadata': {'uid': 'u', 'labels': {'krateo.io/composition-installed-version': 'v0-3-706'}}, 'status': {'helmChartVersion': '1.8.83'}}}
    got = json.loads(subprocess.run([JQ, '-c', expr], input=json.dumps(data), capture_output=True, text=True, check=True).stdout)
    check('the metadata tab says the same version', [i['value'] for i in got if i['label'] == 'Installed version'], ['1.8.83'])

    print(f'composition header actions: {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
