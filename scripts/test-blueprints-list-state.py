#!/usr/bin/env python3
"""The /blueprints list says what is true when there is nothing to list (BP-1, portal#846).

blueprints-list-state reduces the list read to a state: `list` (there are blueprints), `empty` (the read succeeded and found none) and `refused`
(it failed: a count of zero is NOT "none installed"), with the failure's class (denied, unreachable, unexpected) and whether this caller may
install (their own access review). The page root draws, accordingly: the list as before; a real empty state ("No blueprint installed yet"), with
the Marketplace for someone who may install and "ask an administrator" for anyone else; or a plain refused-read sentence. A tile whose blueprint
is not Ready offers a disabled "Not ready" instead of a primary Create. This runs the chart's own jq. BLUEPRINTS_CHART=<dir> is the control.
Uses `helm` and `jq`. Exit code = failures.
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
ROOT = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(ROOT, 'helm', 'blueprints-page')
JQ = os.environ.get('JQ', 'jq')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict)}


def jq(prog, data):
    proc = subprocess.run([JQ, '-c', prog], input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip()[:600])
    return json.loads(proc.stdout)


def expr(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(ROOT, 'helm', 'blueprints-page')
JQ = os.environ.get('JQ', 'jq')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict)}


def jq(prog, data):
    proc = subprocess.run([JQ, '-c', prog], input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip()[:600])
    return json.loads(proc.stdout)


def expr(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


def main():
    docs = render(CHART)
    bad = []

    def check(label, got, want):
        if got != want:
            bad.append(label)
            print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')

    ra = docs[('RESTAction', 'blueprints-list-state')]['spec']['filter']
    ALLOW = {'allowed': True, 'evaluated': True}
    DENY = {'allowed': False, 'evaluated': True}

    def state(names, err=None, may=ALLOW, mayList=None):
        data = {'compdefs': names, 'mayInstall': may}
        if mayList is not None:
            data['mayList'] = mayList
        if err is not None:
            data['compdefsError'] = err
        return jq(ra, data)

    check('blueprints: the list', state(['a', 'b'])['state'], 'list')
    check('none, read fine: empty', (state([])['state'], state([])['count']), ('empty', 0))
    for code, slug in ((403, 'denied'), (401, 'denied'), (503, 'unreachable'), (500, 'unexpected')):
        s = state([], [{'code': code, 'message': 'x'}])
        check(f'a {code} is refused ({slug}), never "none installed"', (s['state'], s['cause']), ('refused', slug))
    s = state([], mayList={'allowed': False, 'evaluated': True})
    check('no list grant and an empty answer: refused (denied), not "none installed" (13)', (s['state'], s['cause']), ('refused', 'denied'))
    check('a list grant and an empty answer: really empty', state([], mayList={'allowed': True, 'evaluated': True})['state'], 'empty')
    check('an unevaluated review does not turn empty into refused', state([], mayList={'allowed': False, 'evaluated': False})['state'], 'empty')
    check('some read and no review grant: still the list', state(['a'], mayList={'allowed': False, 'evaluated': True})['state'], 'list')
    check('some read, an error: still the list', state(['a'], [{'code': 500}])['state'], 'list')
    check('may install follows the caller\u0027s access review', (state([])['mayInstall'], state([], may=DENY)['mayInstall']), (True, False))
    check('an unevaluated review does not offer the Marketplace', state([], may={'allowed': False, 'evaluated': False})['mayInstall'], False)

    page = docs[('Flex', 'page-blueprints')]
    items = lambda s: [i['resourceRefId'] for i in jq(expr(page, 'items'), s)]
    check('list: the page as before', items(state(['a'])), ['blueprints-page-header', 'blueprints-onboard-banner', 'blueprints-filterbar', 'blueprints-active-search', 'blueprints-grid'])
    check('empty for someone who may install: sentence and the Marketplace', items(state([])), ['blueprints-page-header', 'blueprints-empty-state', 'blueprints-empty-action'])
    check('empty for anyone else: the sentence and Ask Agentiko', items(state([], may=DENY)), ['blueprints-page-header', 'blueprints-empty-state', 'blueprints-empty-ask-row'])
    check('refused: the sentence and Reload, no list', items(state([], [{'code': 403}])), ['blueprints-page-header', 'blueprints-refused-state', 'blueprints-refused-action'])
    check('every mounted id is declared', all(i in [r['id'] for r in page['spec']['resourcesRefs']['items']] for s in (state(['a']), state([]), state([], [{'code': 403}])) for i in items(s)), True)

    flexes = lambda n: [i['resourceRefId'] for i in docs[('Flex', n)]['spec']['widgetData']['items']]
    check('the admin empty state offers the Marketplace and the Blueprint Builder', flexes('blueprints-empty-action'), ['blueprints-empty-marketplace', 'blueprints-empty-builder'])
    builder = docs[('Button', 'blueprints-empty-builder')]['spec']['widgetData']
    check('the Builder button: label, key, route, and the Marketplace stays the one primary', (builder['label'], builder['labelKey'], builder['actions']['navigate'][0]['path'], builder['type']),
          ('Open the Blueprint Builder', 'app.blueprints.empty.open-builder', '/blueprint-builder', 'default'))
    ask = docs[('Button', 'blueprints-empty-ask')]['spec']['widgetData']
    check('the tenant empty state: the one Agentiko entry', (flexes('blueprints-empty-ask-row'), ask['intent'], ask['labelKey']), (['blueprints-empty-ask'], 'agentiko', 'app.blueprints.header.ask-agentiko'))
    reload_ = docs[('Button', 'blueprints-refused-reload')]['spec']
    check('Reload re-reads the list state (a GET) and says so by key', (flexes('blueprints-refused-action'), reload_['widgetData']['labelKey'], reload_['widgetData']['actions']['rest'][0]['resourceRefId'], reload_['resourcesRefs']['items'][0]['name'], reload_['resourcesRefs']['items'][0]['verb']),
          (['blueprints-refused-reload'], 'app.blueprints.refused.reload', 'read', 'blueprints-list-state', 'GET'))
    empty = docs[('Result', 'blueprints-empty-state')]
    check('empty: admin and others read different sentences', (jq(expr(empty, 'subTitleKey'), state([])), jq(expr(empty, 'subTitleKey'), state([], may=DENY))),
          ('app.blueprints.empty.subtitle-admin', 'app.blueprints.empty.subtitle-user'))
    check('empty: the title', empty['spec']['widgetData']['title'], 'No blueprint installed yet')
    refused = docs[('Result', 'blueprints-refused-state')]
    check('refused: the sentence names the class', [jq(expr(refused, 'subTitleKey'), state([], [{'code': c}])) for c in (403, 503, 500)],
          ['app.blueprints.refused.denied', 'app.blueprints.refused.unreachable', 'app.blueprints.refused.unexpected'])
    check('refused never prints the backend text', 'message' in json.dumps(jq(ra, {'compdefs': [], 'compdefsError': [{'code': 403, 'message': 'secret text'}]})), False)

    banner = docs[('Flex', 'blueprints-onboard-banner')]
    check('banner: drawn only when some added blueprint has no record', ([i['resourceRefId'] for i in jq(expr(banner, 'items'), {'notOnboarded': 2})], jq(expr(banner, 'items'), {'notOnboarded': 0}), jq(expr(banner, 'items'), {})),
          (['blueprints-onboard-alert', 'blueprints-onboard-review'], [], []))
    check('banner: the count is a parameter of one catalog message', jq(expr(docs[('Alert', 'blueprints-onboard-alert')], 'titleParams'), {'notOnboarded': 2}), {'count': 2})

    # tiles
    grid = docs[('Listy', 'blueprints-grid')]
    rows = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'ok', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready'},
        {'metadata': {'name': 'bad', 'namespace': 'n'}, 'version': '1', 'readyState': 'failed', 'readyReason': 'x'},
        {'metadata': {'name': 'wait', 'namespace': 'n'}, 'version': '1', 'readyState': 'installing'}]})
    check('tiles: Create only when Ready', [(r['name'], r['creatable'], r['notCreatable']) for r in rows], [('ok', 'true', 'false'), ('bad', 'false', 'true'), ('wait', 'false', 'true')])
    acts = grid['spec']['widgetData']['itemTemplate']['rowActions']
    chip = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'a', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'origin': 'added', 'cert': 'approved', 'stage': 'Stage 3 · All tenants'},
        {'metadata': {'name': 'b', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'origin': 'added', 'cert': 'community', 'stage': 'Not onboarded'},
        {'metadata': {'name': 'c', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'origin': 'platform', 'cert': '', 'stage': ''}]})
    check('tiles carry their certification and, for an admin, the stage in the footer (BP-2)', [(r['name'], r['tag'], r['tagKey'], r['detail']) for r in chip],
          [('a', 'Approved here', 'app.blueprints.cert.approved', 'n · Stage 3 · All tenants'), ('b', 'Community', 'app.blueprints.cert.community', 'n · Not onboarded'), ('c', '', '', 'n')])
    out_rows = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'a', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'createsFirst': 'SQLInstance', 'createsMore': 9, 'stageKey': 'app.blueprints.stage.selected-line', 'stageCount': 3, 'stage': 'Stage 2 · 3 tenants'},
        {'metadata': {'name': 'b', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'createsFirst': 'Deployment', 'createsMore': 0, 'stageKey': '', 'stage': ''},
        {'metadata': {'name': 'c', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'createsFirst': '', 'createsMore': 0, 'provisions': 'Shop', 'stageKey': '', 'stage': ''}]})
    ct = jq(expr(grid, 'dataSource'), {'cards': [{'metadata': {'name': 'k', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'cert': 'certified'}]})
    check('a Krateo certified tile reads so (highest evidence first)', (ct[0]['tag'], ct[0]['tagKey']), ('Krateo certified', 'app.blueprints.cert.certified'))
    check('tile outcome sentence: first kind and how many more, keyed with params (BP-2)', [(r['description'], r['descriptionKey'], r['descriptionParams']) for r in out_rows],
          [('Creates SQLInstance + 9 more kinds', 'app.blueprints.tile.creates-more', {'kind': 'SQLInstance', 'count': 9}),
           ('Creates Deployment', 'app.blueprints.tile.creates-one', {'kind': 'Deployment', 'count': 0}),
           ('provisions · Shop', '', {'kind': '', 'count': 0})])
    check('stage line is keyed with its numbers; no stage, only the namespace (BP-2)', [(r['detail'], r['detailKey'], r['detailParams']['count']) for r in out_rows],
          [('n · Stage 2 · 3 tenants', 'app.blueprints.stage.selected-line', 3), ('n', '', 0), ('n', '', 0)])
    check('tiles: a primary Create, then a disabled Not ready per class', [(a['label'], a.get('visibleWhenKey') == a.get('disabledWhenKey')) for a in acts][:3], [('Create', False), ('Not ready', True), ('Not ready', True)])
    codes = {'chart': 'ChartUnreadable', 'controller': 'ControllerNotRunning', 'other': 'SomethingNew'}
    cls_rows = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'c', 'namespace': 'n'}, 'version': '1', 'readyState': 'failed', 'readyCode': 'ChartUnreadable', 'readyCodeStatus': 'False'},
        {'metadata': {'name': 'k', 'namespace': 'n'}, 'version': '1', 'readyState': 'failed', 'readyCode': 'ControllerNotRunning', 'readyCodeStatus': 'False'},
        {'metadata': {'name': 'i', 'namespace': 'n'}, 'version': '1', 'readyState': 'installing', 'readyCode': 'Creating'},
        {'metadata': {'name': 'u', 'namespace': 'n'}, 'version': '1', 'readyState': 'unobserved', 'readyCode': 'NotObserved'},
        {'metadata': {'name': 'p', 'namespace': 'n'}, 'version': '1', 'readyState': 'paused', 'readyCode': 'ReconcilePaused'},
        {'metadata': {'name': 'o', 'namespace': 'n'}, 'version': '1', 'readyState': 'failed', 'readyCode': 'SomethingNew2028'},
        {'metadata': {'name': 'r', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'readyCode': 'Available', 'readyCodeStatus': 'True'},
        {'metadata': {'name': 'x', 'namespace': 'n'}, 'version': '1', 'readyState': 'failed', 'readyCode': 'ChartUnreadable', 'readyCodeStatus': 'True'}]})
    flags = ['nrChart', 'nrController', 'nrInstalling', 'nrUnobserved', 'nrPaused', 'nrOther']
    check('each not-ready tile lands in exactly one reason class by its Ready reason code and status (a chart code under Ready/True is not a chart failure); Ready in none', {r['name']: [f for f in flags if r[f] == 'true'] for r in cls_rows},
          {'c': ['nrChart'], 'k': ['nrController'], 'i': ['nrInstalling'], 'u': ['nrUnobserved'], 'p': ['nrPaused'], 'o': ['nrOther'], 'r': [], 'x': ['nrOther']})
    keys = {a['visibleWhenKey']: a['disabledReasonKey'] for a in acts[1:]}
    check('one disabled action per class, each with its own catalog key (Italian works); an unknown code keeps the general sentence', keys,
          {'nrChart': 'app.blueprints.notready.reason-chart', 'nrController': 'app.blueprints.notready.reason-controller', 'nrInstalling': 'app.blueprints.notready.reason-installing',
           'nrUnobserved': 'app.blueprints.notready.reason-unobserved', 'nrPaused': 'app.blueprints.notready.reason-paused', 'nrOther': 'app.blueprints.notready.reason'})
    check('no action passes core-provider\u0027s English text as the reason', any('ValueKey' in k for a in acts for k in a), False)
    check('tiles: every disabled action says why, keyed', all(bool(a.get('disabledReason')) and bool(a.get('disabledReasonKey')) for a in acts[1:]), True)

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
