#!/usr/bin/env python3
"""The Compositions page's empty state actions and blueprint picker (CMP-2), over the chart's OWN jq.

With no composition in the scope the page shows the explained empty state and, under it, two next steps: Create composition (the blueprint
picker Drawer) and, when the Platform scope has some, Show platform components. The picker lists the blueprints createable-blueprints names, or ONE
sentence by the reason it has none. A control forces the Platform count on and requires the second action to appear.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'compositions-page')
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
    return [d for d in yaml.safe_load_all(out) if d]


def program(docs, kind, name, path):
    doc = next(d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name)
    expr = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == path)
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def run(prog, data):
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()}')
    return json.loads(proc.stdout)



def main():
    docs = render()
    bad = 0

    def check(what, got, want):
        nonlocal bad
        if got != want:
            bad += 1
            print(f'FAIL {what}: got {got!r}, want {want!r}')
    page = program(docs, 'Flex', 'page-compositions', 'items')
    empty = {'failed': False, 'counts': {'all': 0}, 'chips': []}
    ids = lambda data: [i['resourceRefId'] for i in run(page, data)]  # noqa: E731
    check('page: nothing in scope, the empty state then its actions', ids(empty), ['compositions-page-header', 'compositions-toolbar', 'compositions-empty-state', 'compositions-empty-actions'])
    check('page: something in scope, no empty actions', 'compositions-empty-actions' in ids(dict(empty, counts={'all': 3})), False)
    check('page: a failed read is never the empty state', 'compositions-empty-actions' in ids(dict(empty, failed=True)), False)
    acts = program(docs, 'Flex', 'compositions-empty-actions', 'items')
    names = lambda data: [i['resourceRefId'] for i in run(acts, data)]  # noqa: E731
    check('actions: Create alone when the Platform scope is empty', names(dict(empty, scopeCounts={'platform': 0})), ['compositions-create'])
    check('actions: Show platform components when it has some', names(dict(empty, scopeCounts={'platform': 4})), ['compositions-create', 'compositions-show-platform'])
    check('actions: not offered on the Platform scope itself', names(dict(empty, scope='platform', scopeCounts={'platform': 4})), ['compositions-create'])
    nav = lambda data: run(program(docs, 'Button', 'compositions-show-platform', 'actions'), data)['navigate'][0]['path']  # noqa: E731
    check('show platform: the Platform chip\'s own address, else the scope param', (nav({'scopeHrefs': {'platform': '/compositions?scope=platform&kind=X'}}), nav({})), ('/compositions?scope=platform&kind=X', '/compositions?scope=platform'))
    pick = program(docs, 'Flex', 'compositions-picker', 'items')
    pids = lambda data: [i['resourceRefId'] for i in run(pick, data)]  # noqa: E731
    check('picker: the intro, the search, the list (or the note), the Browse all footer; no intro when nothing can be created', (pids({'total': 1, 'blueprints': [{'name': 'a'}]}), pids({'total': 0, 'blueprints': []}), pids({'total': 3, 'blueprints': []})),
          (['compositions-picker-intro', 'compositions-picker-search', 'compositions-picker-list', 'compositions-picker-browse'],
           ['compositions-picker-search', 'compositions-picker-note', 'compositions-picker-browse'],
           ['compositions-picker-intro', 'compositions-picker-search', 'compositions-picker-note', 'compositions-picker-browse']))
    ip = next(d for d in docs if d.get('kind') == 'Paragraph' and d['metadata']['name'] == 'compositions-picker-intro')
    iw = lambda total: {t['forPath']: run(t['expression'].strip().removeprefix('${').removesuffix('}').strip(), {'total': total}) for t in ip['spec']['widgetDataTemplate']}  # noqa: E731
    check('intro: the count is the createable total, a number, beside the sentence key', (iw(5), iw(0), ip['spec']['widgetData']['textKey']), ({'textParams': {'count': 5}}, {'textParams': {'count': 0}}, 'app.compositions.picker.intro'))
    br = next(d for d in docs if d.get('kind') == 'Button' and d['metadata']['name'] == 'compositions-picker-browse')['spec']['widgetData']
    check('browse all: the full blueprints grid', (br['label'], br['actions']['navigate'][0]['path']), ('Browse all blueprints →', '/blueprints'))
    lst = next(d for d in docs if d.get('kind') == 'Listy' and d['metadata']['name'] == 'compositions-picker-list')['spec']['widgetData']
    check('a row: a tile, Kind · version, one Create button that opens the form', (lst['itemTemplate']['iconVariant'], lst['itemTemplate']['secondaryText'], [a['actionId'] for a in lst['itemTemplate']['rowActions']], lst['actions']['navigate'][0]['pathValueKey']),
          ('tile', '{kindVersion}', ['create'], 'createHref'))
    sr = next(d for d in docs if d.get('kind') == 'Input' and d['metadata']['name'] == 'compositions-picker-search')['spec']['widgetData']
    check('search: its own param (not the list\'s ?q=), as you type', (sr['queryParam'], sr['commitWhileTyping']), ('pick', True))
    ra = next(d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'createable-blueprints')['spec']['filter']
    cds = [{'name': 'shop', 'ns': 'x', 'kind': 'Shop', 'resource': 'shops', 'version': '1.0.0', 'repoBase': '', 'helmRepo': False, 'chart': ''},
           {'name': 'blog', 'ns': 'x', 'kind': 'Blog', 'resource': 'blogs', 'version': '2.0.0', 'repoBase': '', 'helmRepo': False, 'chart': ''}]
    def pick(q):
        d = {'compdefs': cds, 'namespaces': ['x'], 'clusterAccess': [{'resource': 'shops', 'allowed': True}, {'resource': 'blogs', 'allowed': True}], 'nsAccess': [], 'catalog': {}}
        if q is not None:
            d['pick'] = q
        o = subprocess.run(_jqprog.argv(JQ, ra), input=json.dumps(d), capture_output=True, text=True, check=True)
        return json.loads(o.stdout)
    check('RA: no search, every blueprint', ([b['name'] for b in pick(None)['blueprints']], pick(None)['noMatch']), (['blog', 'shop'], False))
    check('RA: the search narrows by name, any case, spaces trimmed', ([b['name'] for b in pick('  SHO ')['blueprints']], pick('sho')['noMatch']), (['shop'], False))
    check('RA: a search that matches nothing says so, and is not "none"', (pick('zzz')['blueprints'], pick('zzz')['noMatch'], pick('zzz')['none']), ([], True, False))
    note = lambda data: run(program(docs, 'Paragraph', 'compositions-picker-note', 'textKey'), data)  # noqa: E731
    check('picker note: one reason each, a failed read is never none', [note({'readFailed': True, 'none': True}), note({'noNamespace': True}), note({'pending': 2}), note({'none': True})],
          ['app.compositions.picker.read-failed', 'app.compositions.picker.no-namespace', 'app.compositions.picker.pending', 'app.compositions.picker.none'])
    check('picker note: a clear no on listing blueprints says so (its own key), and a failed read still comes first', [note({'denied': True}), note({'denied': True, 'readFailed': True})],
          ['app.compositions.picker.none-shared', 'app.compositions.picker.read-failed'])
    check('picker note: a search with no match', note({'noMatch': True}), 'app.compositions.picker.no-match')
    db = run(program(docs, 'Listy', 'compositions-picker-list', 'dataSource'), {'openedFrom': '/dashboard', 'blueprints': [{'name': 'shop', 'createHref': '/blueprints/x/shop/new'}]})
    check('opened on another page, the form is told that page, so Cancel returns there', [r['createHref'] for r in db], ['/blueprints/x/shop/new?from=%2Fdashboard'])
    rows = run(program(docs, 'Listy', 'compositions-picker-list', 'dataSource'), {'blueprints': [{'name': 'shop', 'ns': 'x', 'kind': 'Shop', 'version': '1.0.0', 'createHref': '/blueprints/x/shop/new'}, {'name': 'bare', 'ns': 'x', 'version': '', 'createHref': '/blueprints/x/bare/new'}]})
    check('picker list: a row opens the create form, naming this page in ?from so Cancel returns here; Kind · version, either alone when the other is absent', rows,
          [{'name': 'shop', 'description': '', 'version': '1.0.0', 'kindVersion': 'Shop · 1.0.0', 'createHref': '/blueprints/x/shop/new?from=%2Fcompositions'},
           {'name': 'bare', 'description': '', 'version': '', 'kindVersion': '', 'createHref': '/blueprints/x/bare/new?from=%2Fcompositions'}])
    check('RA: total is every blueprint the caller may create, whatever the search says', (pick('sho')['total'], pick(None)['total'], pick('zzz')['total']), (2, 2, 2))
    forced = names(dict(empty, scope='platform', scopeCounts={'platform': 4}))
    check('control: the platform scope is what suppresses the second action', 'compositions-show-platform' in names(dict(empty, scopeCounts={'platform': 4})) and 'compositions-show-platform' not in forced, True)
    print(f'compositions picker: {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
