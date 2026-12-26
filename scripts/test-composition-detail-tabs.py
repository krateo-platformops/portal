#!/usr/bin/env python3
"""The composition detail page's structure (the approved canvas: one page, a right column), over the rendered chart.

Walks the page from its root and asserts what a later edit could silently break:
  - the order: header, then ONE body of two columns; no Tabs widget anywhere;
  - the left column: Status, Values, Resources; the right: (Access when shown), Built from, Conditions, Recent events, Details;
  - NO CARD IS LOST: every card the page had before is still reachable from the root (the activity and the manifest through the drawers of two links).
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
PLURAL_KIND = {'cards': 'Card', 'flexes': 'Flex', 'rows': 'Row', 'pageheaders': 'PageHeader', 'listies': 'Listy', 'buttons': 'Button'}

CARDS = {
    'card-composition-detail-status', 'card-composition-detail-architecture', 'card-composition-detail-relations',
    'card-composition-detail-spec', 'card-composition-detail-manifest', 'card-composition-detail-events',
    'card-composition-detail-reconcile', 'card-composition-detail-health', 'card-composition-detail-details',
    'card-composition-detail-audit', 'card-composition-detail-built-from', 'card-composition-detail-upgrade',
}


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
    for p in check_events_empty(docs):
        bad += 1
        print(f'FAIL {p}')

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')

    root = docs[('Flex', 'page-composition-detail')]
    check('page order', [i['resourceRefId'] for i in root['spec']['widgetData']['items']], ['composition-detail-page-header', 'composition-detail-body'])
    check('no Tabs widget on the page', sorted(k for k in docs if k[0] == 'Tabs'), [])
    body = docs[('Row', 'composition-detail-body')]['spec']['widgetData']['items']
    check('the body is two columns, 15 : 9', [(i['resourceRefId'], i['size']) for i in body], [('composition-detail-main', 15), ('composition-detail-side', 9)])
    check('left column', [i['resourceRefId'] for i in docs[('Flex', 'composition-detail-main')]['spec']['widgetData']['items']],
          ['composition-detail-status-slot', 'card-composition-detail-spec', 'composition-detail-resources'])
    # Values and Resources never wait for the read of the managed resources (composition-resources), which takes longer the more a composition has: nothing from the page
    # down to them is bound to it, and the left column lists its three parts as written, with no read of its own.
    path = [('Flex', 'page-composition-detail'), ('Row', 'composition-detail-body'), ('Flex', 'composition-detail-main'), ('Card', 'card-composition-detail-spec'), ('Flex', 'composition-detail-resources')]
    check('nothing from the page down to Values and Resources reads the managed resources', [n for k, n in path if (docs[(k, n)]['spec'].get('apiRef') or {}).get('name') == 'composition-resources'], [])
    check('the left column has no read of its own', sorted(k for k in ('apiRef', 'widgetDataTemplate', 'resourcesRefsTemplate') if docs[('Flex', 'composition-detail-main')]['spec'].get(k)), [])
    side = docs[('Flex', 'composition-detail-side')]
    check('right column', [i['resourceRefId'] for i in side['spec']['widgetData']['items']],
          ['card-composition-detail-built-from', 'card-composition-detail-health', 'card-composition-detail-events', 'card-composition-detail-details', 'composition-requests-slot'])  # the last is the service desk requests slot: a flex that draws nothing without its card
    expr = next(t['expression'] for t in side['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip().removeprefix('${').removesuffix('}').strip()

    def column(data):
        return [i['resourceRefId'] for i in json.loads(subprocess.run([os.environ.get('JQ', 'jq'), '-c', expr], input=json.dumps(data), capture_output=True, text=True, check=True).stdout)]
    check('right column: no address, no Access card', 'composition-detail-access' in column({'access': {'visible': False}}), False)
    check('right column: an address puts the Access card first', column({'access': {'visible': True}})[0], 'composition-detail-access')
    built = docs[('Card', 'card-composition-detail-built-from')]
    bexpr = next(t['expression'] for t in built['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip().removeprefix('${').removesuffix('}').strip()
    bitems = lambda data: [i['resourceRefId'] for i in json.loads(subprocess.run([os.environ.get('JQ', 'jq'), '-c', bexpr], input=json.dumps(data), capture_output=True, text=True, check=True).stdout)]  # noqa: E731
    check('Built from: the upgrade approval leads while the composition is behind', bitems({'upgrade': {'behind': True}}), ['composition-detail-upgrade', 'descriptions-composition-detail-built-from'])
    check('Built from: not behind, rows only', bitems({'upgrade': {'behind': False}}), ['descriptions-composition-detail-built-from'])

    reached, seen = set(), set()
    stack = [('Flex', 'page-composition-detail')]
    while stack:
        key = stack.pop()
        if key in seen or key not in docs:
            continue
        seen.add(key)
        if key[0] == 'Card':
            reached.add(key[1])
        for ref in (docs[key]['spec'].get('resourcesRefs') or {}).get('items') or []:
            kind = PLURAL_KIND.get(ref.get('resource', ''))
            if kind:
                stack.append((kind, ref['name']))
    check('every card still reachable from the page', sorted(CARDS - reached), [])

    print(f'composition detail page: {bad} failure(s)')
    return 1 if bad else 0


def check_events_empty(docs):
    """Visual audit ACT-1: the events feed's empty state said "No streamed events for this composition
    — check kubectl events -n <ns>", sending the reader out of the portal. It says what is so."""
    import json
    lst = docs[('Listy', 'list-composition-detail-events')]
    expr = next(t['expression'] for t in lst['spec']['widgetDataTemplate'] if t['forPath'] == 'dataSource')
    prog = expr.strip().removeprefix('${').removesuffix('}').strip()
    out = subprocess.run([os.environ.get('JQ', 'jq'), '-c', prog], capture_output=True, text=True, check=True,
                         input=json.dumps({'list': [], 'compositionId': '3f1c2a9e-0000-4000-8000-000000000001', 'namespace': 'krateo-system'}))
    rows = json.loads(out.stdout)
    problems = []
    if [r['title'] for r in rows] != ['No events recorded for this composition']:
        problems.append(f'empty feed: got {[r["title"] for r in rows]!r}, want [\'No events recorded for this composition\']')
    if any('kubectl' in r['title'] for r in rows):
        problems.append('empty feed: it still sends the reader to kubectl')
    return problems


if __name__ == '__main__':
    sys.exit(main())
