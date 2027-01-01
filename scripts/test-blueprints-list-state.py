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
import _jqprog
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
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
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
    proc = subprocess.run(_jqprog.argv(JQ, prog), input=json.dumps(data), capture_output=True, text=True, check=False)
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
    # An `access` stage answers a LIST, one entry per iterator element (here one): {verb, group, resource, namespace, name, allowed}. No entry = no answer.
    def ans(verb, allowed):
        return [{'verb': verb, 'group': 'core.krateo.io', 'resource': 'compositiondefinitions', 'namespace': 'krateo-system', 'name': '', 'allowed': allowed}]
    ALLOW = ans('create', True)
    DENY = ans('create', False)
    NOANSWER = []          # the stage failed or was pruned by an old RESTAction CRD: an errorKey entry and no result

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
    s = state([], mayList=ans('list', False))
    check('no list grant and an empty answer: refused (denied), not "none installed" (13)', (s['state'], s['cause']), ('refused', 'denied'))
    check('a list grant and an empty answer: really empty', state([], mayList=ans('list', True))['state'], 'empty')
    check('a review with no answer does not turn empty into refused', (state([], mayList=NOANSWER)['state'], state([], mayList=None)['state'], state([], mayList=[None])['state']), ('empty', 'empty', 'empty'))
    check('some read and no review grant: still the list', state(['a'], mayList=ans('list', False))['state'], 'list')
    check('some read, an error: still the list', state(['a'], [{'code': 500}])['state'], 'list')
    check('may install follows the caller\u0027s access review', (state([])['mayInstall'], state([], may=DENY)['mayInstall']), (True, False))
    # THE RULE: no answer leaves the control usable and only a clear "no" takes it away. A review that could not be read is not a "no": the Marketplace offer stays and the
    # server decides; "ask an administrator" is said only to somebody the review refused. (This pinned the opposite until 25 Dec 2026.)
    check('a review with no answer still offers the Marketplace (only a clear no takes it away)', (state([], may=NOANSWER)['mayInstall'], state([], may=None)['mayInstall'], state([], may=[None])['mayInstall']), (True, True, True))

    # SIDE BY SIDE with the review this replaced (a POST of a SelfSubjectAccessReview, whose stage filter made {allowed, evaluated} and whose RESTAction filter read it):
    # the same three callers, answered by the old filter and by the access stage, must reach the same state and the same may-install. OLD_* are the removed lines, verbatim.
    OLD_STAGE = '{allowed: (.r.status.allowed == true), evaluated: ((.r.status // null) != null)}'
    OLD_READ = ('(.mayInstall | if type == "array" then (.[0] // {}) else (. // {}) end) as $mi | (.mayList | if type == "array" then (.[0] // {}) else (. // {}) end) as $ml'
                ' | (($ml.evaluated == true) and ($ml.allowed != true)) as $listDenied | {listDenied: $listDenied, mayInstall: (($mi.allowed // false) == true)}')
    rev = lambda status: {'r': ({'status': status} if status is not None else {})}   # a review the apiserver did not answer has no status
    old = lambda create, lst: jq(OLD_READ, {'mayInstall': jq(OLD_STAGE, rev(create)), 'mayList': jq(OLD_STAGE, rev(lst))})
    new = lambda create, lst: (lambda s: {'listDenied': s['cause'] == 'denied' and s['state'] == 'refused', 'mayInstall': s['mayInstall']})(
        state([], may=ans('create', create), mayList=ans('list', lst)))
    for who, create, lst in (('an administrator', True, True), ('a tenant who may list but not install', False, True), ('somebody with no rights', False, False)):
        check(f'{who}: the access stages reach the answer the review did',
              new(create, lst), old({'allowed': create}, {'allowed': lst}))
    # CONTROL: the old filter, fed an unreadable review (no status), allowed nothing; the new one, fed no answer, refuses nothing and keeps the offer (only a clear no takes it away).
    check('control: an unreadable review: the old filter allowed nothing, the new one refuses nothing and keeps the offer',
          (old(None, None), (lambda s: {'listDenied': s['state'] == 'refused', 'mayInstall': s['mayInstall']})(state([], may=NOANSWER, mayList=NOANSWER))),
          ({'listDenied': False, 'mayInstall': False}, {'listDenied': False, 'mayInstall': True}))
    # the stage itself: no POST, no payload, an access block that asks the caller's own create and list on compositiondefinitions in the release namespace
    stages = {a['name']: a for a in docs[('RESTAction', 'blueprints-list-state')]['spec']['api']}
    check('the two reviews are access stages: no verb, path, payload or headers', [sorted(k for k in stages[n] if k in ('verb', 'path', 'payload', 'headers')) for n in ('mayInstall', 'mayList')], [[], []])
    check('they ask create and list on compositiondefinitions in the release namespace', [(stages[n]['access']['verb'], stages[n]['access']['group'], stages[n]['access']['resource'], bool(stages[n]['access']['namespace'])) for n in ('mayInstall', 'mayList')],
          [('create', 'core.krateo.io', 'compositiondefinitions', True), ('list', 'core.krateo.io', 'compositiondefinitions', True)])
    check('no stage of this RESTAction is a POST (so snowplow stores it)', [n for n, a in stages.items() if a.get('verb') == 'POST'], [])

    page = docs[('Flex', 'page-blueprints')]
    items = lambda s: [i['resourceRefId'] for i in jq(expr(page, 'items'), s)]
    chip = jq(expr(docs[('Listy', 'blueprints-active-search')], 'dataSource'), {'q': ' zzz '})
    check('the active-search chip is the catalog message (Search: {q}, Cerca: {q}), not a literal', [(c['label'], c['labelKey'], c['labelParams']) for c in chip], [('Search: zzz', 'app.shared.filters.search', {'q': 'zzz'})])
    check('CONTROL no search, no chip', jq(expr(docs[('Listy', 'blueprints-active-search')], 'dataSource'), {'q': ''}), [])
    check('list: the page as before', items(state(['a'])), ['blueprints-page-header', 'blueprints-onboard-banner', 'blueprints-filterbar', 'blueprints-active-search', 'blueprints-results'])
    check('empty for someone who may install: sentence and the Marketplace', items(state([])), ['blueprints-page-header', 'blueprints-empty-state', 'blueprints-empty-action'])
    check('empty for anyone else: the sentence only (the header already has Ask Agentiko)', items(state([], may=DENY)), ['blueprints-page-header', 'blueprints-empty-state'])
    empty = docs[('Result', 'blueprints-empty-state')]
    words = lambda s: jq(expr(empty, 'titleKey'), s)
    check('the title says it is not installed only to somebody who may install', words(state([])), 'app.blueprints.empty.title')
    check('anyone else reads that none is offered to them yet', words(state([], may=DENY)), 'app.blueprints.empty.title-user')
    check('refused: the sentence and Reload, no list', items(state([], [{'code': 403}])), ['blueprints-page-header', 'blueprints-refused-state', 'blueprints-refused-action'])
    check('every mounted id is declared', all(i in [r['id'] for r in page['spec']['resourcesRefs']['items']] for s in (state(['a']), state([]), state([], [{'code': 403}])) for i in items(s)), True)

    flexes = lambda n: [i['resourceRefId'] for i in docs[('Flex', n)]['spec']['widgetData']['items']]
    check('the admin empty state offers the Marketplace and the Blueprint Builder', flexes('blueprints-empty-action'), ['blueprints-empty-marketplace', 'blueprints-empty-builder'])
    builder = docs[('Button', 'blueprints-empty-builder')]['spec']['widgetData']
    check('the Builder button: label, key, route, and the Marketplace stays the one primary', (builder['label'], builder['labelKey'], builder['actions']['navigate'][0]['path'], builder['type']),
          ('Open the Blueprint Builder', 'app.blueprints.empty.open-builder', '/blueprint-builder', 'default'))
    check('the tenant empty state has no second Agentiko button', [k for k in docs if k[1].startswith('blueprints-empty-ask')], [])
    reload_ = docs[('Button', 'blueprints-refused-reload')]['spec']
    check('Reload re-reads the list state (a GET) and says so by key', (flexes('blueprints-refused-action'), reload_['widgetData']['labelKey'], reload_['widgetData']['actions']['rest'][0]['resourceRefId'], reload_['resourcesRefs']['items'][0]['name'], reload_['resourcesRefs']['items'][0]['verb']),
          (['blueprints-refused-reload'], 'app.blueprints.refused.reload', 'read', 'blueprints-list-state', 'GET'))
    empty = docs[('Result', 'blueprints-empty-state')]
    check('empty: admin and others read different sentences', (jq(expr(empty, 'subTitleKey'), state([])), jq(expr(empty, 'subTitleKey'), state([], may=DENY))),
          ('app.blueprints.empty.subtitle-admin-outcome', 'app.blueprints.empty.subtitle-user-stages'))
    check('empty: before the state is read, the title is the one for somebody who may not install', (empty['spec']['widgetData']['title'], empty['spec']['widgetData']['titleKey']),
          ('No blueprint is offered to you yet', 'app.blueprints.empty.title-user'))
    refused = docs[('Result', 'blueprints-refused-state')]
    check('refused: the sentence names the class', [jq(expr(refused, 'subTitleKey'), state([], [{'code': c}])) for c in (403, 503, 500)],
          ['app.blueprints.refused.denied-code', 'app.blueprints.refused.unreachable-code', 'app.blueprints.refused.unexpected-code'])
    check('and the code and what was read, for the administrator; no code when there was none', [jq(expr(refused, 'subTitleParams'), x) for x in (state([], [{'code': 403, 'message': 'secret text'}]), state([], mayList=ans('list', False)))],
          [{'hasCode': 'yes', 'code': '403', 'resource': 'compositiondefinitions.core.krateo.io'}, {'hasCode': 'no', 'code': '0', 'resource': 'compositiondefinitions.core.krateo.io'}])
    check('refused never prints the backend text', 'message' in json.dumps(jq(ra, {'compdefs': [], 'compdefsError': [{'code': 403, 'message': 'secret text'}]})), False)

    banner = docs[('Flex', 'blueprints-onboard-banner')]
    check('banner: drawn only when some added blueprint has no record', ([i['resourceRefId'] for i in jq(expr(banner, 'items'), {'notOnboarded': 2})], jq(expr(banner, 'items'), {'notOnboarded': 0}), jq(expr(banner, 'items'), {})),
          (['blueprints-onboard-alert', 'blueprints-onboard-review'], [], []))
    check('banner: the sentence says these are the blueprints the team added', docs[('Alert', 'blueprints-onboard-alert')]['spec']['widgetData']['titleKey'], 'app.blueprints.onboard.banner-added')
    unread = {'rolloutUnread': True, 'rolloutCause': 'denied', 'notOnboarded': 2}
    shown = lambda d: [i['resourceRefId'] for i in jq(expr(banner, 'items'), d)]
    check('banner: a failed rollout read shows its one sentence instead of the onboarding notice; a role that may not read the records sees neither',
          (shown(unread), shown(dict(unread, rolloutCause='unreachable')), shown(dict(unread, rolloutCause='unexpected'))),
          ([], ['blueprints-rollout-unread-failed'], ['blueprints-rollout-unread-failed']))
    check('banner: the sentence has its catalog key', docs[('Alert', 'blueprints-rollout-unread-failed')]['spec']['widgetData']['descriptionKey'], 'app.blueprints.rollout-unread.body-failed')
    check('banner: the count is a parameter of one catalog message', jq(expr(docs[('Alert', 'blueprints-onboard-alert')], 'titleParams'), {'notOnboarded': 2}), {'count': 2})

    # tiles
    grid = docs[('Listy', 'blueprints-grid')]
    rows = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'ok', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready'},
        {'metadata': {'name': 'bad', 'namespace': 'n'}, 'version': '1', 'readyState': 'failed', 'readyReason': 'x'},
        {'metadata': {'name': 'wait', 'namespace': 'n'}, 'version': '1', 'readyState': 'installing'}]})
    check('tiles: Create only when Ready', [(r['name'], r['creatable'], r['notCreatable']) for r in rows], [('ok', 'true', 'false'), ('bad', 'false', 'true'), ('wait', 'false', 'true')])
    wrows = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'wake', 'namespace': 'n'}, 'version': '1', 'readyState': 'installing', 'readyCode': 'Creating', 'readyCodeStatus': 'False', 'waking': True},
        {'metadata': {'name': 'wait', 'namespace': 'n'}, 'version': '1', 'readyState': 'installing', 'readyCode': 'Creating', 'readyCodeStatus': 'False', 'waking': False}]})
    flags_w = ['nrChart', 'nrController', 'nrInstalling', 'nrUnobserved', 'nrPaused', 'nrOther']
    check('tiles: a blueprint whose controller is waking up can be used (Create on, no Not-ready action); one that is still being set up stays Not ready',
          {r['name']: (r['creatable'], r['notCreatable'], [f for f in flags_w if r[f] == 'true']) for r in wrows},
          {'wake': ('true', 'false', []), 'wait': ('false', 'true', ['nrInstalling'])})
    vrows = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'v', 'namespace': 'n'}, 'version': '1.4.2', 'readyState': 'ready'},
        {'metadata': {'name': 'none', 'namespace': 'n'}, 'version': '', 'readyState': 'ready'},
        {'metadata': {'name': 'gone', 'namespace': 'n'}, 'readyState': 'ready'}]})
    check('tiles: the version badge is "v<version>", and nothing (not a bare "v") for a definition without a version',
          (grid['spec']['widgetData']['itemTemplate']['subPrimaryText'], [r['versionLine'] for r in vrows]), ('{versionLine}', ['v1.4.2', '', '']))
    acts = grid['spec']['widgetData']['itemTemplate']['rowActions']
    chip = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'a', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'origin': 'added', 'cert': 'approved', 'stage': 'Stage 3 · All tenants'},
        {'metadata': {'name': 'b', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'origin': 'added', 'cert': 'community', 'stage': 'Not onboarded'},
        {'metadata': {'name': 'c', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'origin': 'platform', 'cert': '', 'stage': ''}]})
    check('tiles carry their certification and, for an admin, the stage in the footer (BP-2)', [(r['name'], r['extraTag'], r['extraTagKey'], r['detail']) for r in chip],
          [('a', 'Approved here', 'app.blueprints.cert.approved', 'n · Stage 3 · All tenants'), ('b', 'Community', 'app.blueprints.cert.community', 'n · Not onboarded'), ('c', '', '', 'n')])
    out_rows = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'a', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'createsFirst': 'SQLInstance', 'createsMore': 9, 'stageKey': 'app.blueprints.stage.selected-line', 'stageCount': 3, 'stage': 'Stage 2 · 3 tenants'},
        {'metadata': {'name': 'b', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'createsFirst': 'Deployment', 'createsMore': 0, 'stageKey': '', 'stage': ''},
        {'metadata': {'name': 'c', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'createsFirst': '', 'createsMore': 0, 'provisions': 'Shop', 'stageKey': '', 'stage': ''}]})
    ct = jq(expr(grid, 'dataSource'), {'cards': [{'metadata': {'name': 'k', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'cert': 'certified'}]})
    check('a Krateo certified tile reads so (highest evidence first)', (ct[0]['extraTag'], ct[0]['extraTagKey']), ('Krateo certified', 'app.blueprints.cert.certified'))
    check('tile outcome sentence: first kind and how many more, keyed with params (BP-2)', [(r['description'], r['descriptionKey'], r['descriptionParams']) for r in out_rows],
          [('Creates SQLInstance + 9 more kinds', 'app.blueprints.tile.creates-more', {'kind': 'SQLInstance', 'count': 9}),
           ('Creates Deployment', 'app.blueprints.tile.creates-one', {'kind': 'Deployment', 'count': 0}),
           ('Creates Shop', 'app.blueprints.tile.creates-one', {'kind': 'Shop'})])
    sent = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'a', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'createsFirst': 'SQLInstance', 'createsMore': 9, 'catalogDescription': 'A managed PostgreSQL instance with a database.'},
        {'metadata': {'name': 'b', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'createsFirst': 'Deployment', 'createsMore': 0, 'catalogDescription': ''}]})
    check('tile sentence: the catalog entry\'s description, as plain text; CONTROL without one, the creates line as before', [(r['description'], r['descriptionKey']) for r in sent],
          [('A managed PostgreSQL instance with a database.', ''), ('Creates Deployment', 'app.blueprints.tile.creates-one')])
    check('tile second line: with the catalog sentence as description, "Creates ..." moves to the second line (keyed); CONTROL without a sentence the creates line stays the description and there is no second line',
          [(r['creates'], r['createsKey'], r['createsParams']) for r in sent],
          [('Creates SQLInstance + 9 more kinds', 'app.blueprints.tile.creates-more', {'kind': 'SQLInstance', 'count': 9}), ('', '', {'kind': 'Deployment', 'count': 0})])
    # A catalog sentence WINS over the provisions fallback: with the author's own sentence and no createsFirst the description is the sentence, its key is empty
    # (the sentence is the author's text, in the author's language) and there is no second line; "provisions <kind>" is the fallback only, without a sentence.
    own = jq(expr(grid, 'dataSource'), {'cards': [
        {'metadata': {'name': 'c', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'createsFirst': '', 'provisions': 'Shop', 'catalogDescription': 'Our own sentence.'},
        {'metadata': {'name': 'd', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'createsFirst': '', 'provisions': 'Shop', 'catalogDescription': ''}]})
    check('tile: a catalog sentence and no createsFirst: the sentence is the description, the key is empty, no second line; CONTROL without a sentence the provisions fallback is keyed',
          [(r['description'], r['descriptionKey'], r['creates']) for r in own],
          [('Our own sentence.', '', ''), ('Creates Shop', 'app.blueprints.tile.creates-one', '')])
    tpl = grid['spec']['widgetData']['itemTemplate']
    check('the template wires the second line and the keys of the description', (tpl.get('descriptionNote'), tpl.get('descriptionNoteKeyField'), tpl.get('descriptionNoteParamsField'), tpl.get('descriptionKeyField'), tpl.get('descriptionParamsField')),
          ('{creates}', 'createsKey', 'createsParams', 'descriptionKey', 'descriptionParams'))

    check('stage line is keyed with its numbers; no stage, only the namespace (BP-2)', [(r['detail'], r['detailKey'], r['detailParams']['count']) for r in out_rows],
          [('n · Stage 2 · 3 tenants', 'app.blueprints.stage.selected-line', 3), ('n', '', 0), ('n', '', 0)])
    check('tiles: a primary Create, its greyed twin, then a disabled Not ready per class', [(a['label'], a.get('visibleWhenKey') == a.get('disabledWhenKey')) for a in acts][:3], [('Create', False), ('Create', True), ('Being deleted', True)])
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
    keys = {a['visibleWhenKey']: a['disabledReasonKey'] for a in acts if a.get('visibleWhenKey', '').startswith('nr')}
    check('one disabled action per class, each with its own catalog key (Italian works); an unknown code keeps the general sentence', keys,
          {'nrDeleting': 'app.blueprints.deleting.reason', 'nrChart': 'app.blueprints.notready.reason-chart', 'nrController': 'app.blueprints.notready.reason-controller', 'nrInstalling': 'app.blueprints.notready.reason-installing',
           'nrUnobserved': 'app.blueprints.notready.reason-unobserved', 'nrPaused': 'app.blueprints.notready.reason-paused', 'nrOther': 'app.blueprints.notready.reason'})
    check('no action passes core-provider\u0027s English text as the reason', any('ValueKey' in k for a in acts for k in a), False)
    check('tiles: every disabled action says why, keyed', all(bool(a.get('disabledReason')) and bool(a.get('disabledReasonKey')) for a in acts[1:]), True)

    # WHERE THE CALLER MAY CREATE: the portal chart's blueprints-cards, over what its access reads answer.
    cards = render(os.path.join(ROOT, 'helm', 'portal'))[('RESTAction', 'blueprints-cards')]['spec']['filter']
    cds = [{'metadata': {'name': n, 'namespace': 'shared'}, 'readyState': 'ready', 'origin': 'added', 'resource': n} for n in ('db', 'web')]

    def reads(spaces, anywhere=(), may=(), unanswered=()):
        return {'compdefs': cds, 'namespaces': list(spaces),
                'clusterAccess': [{'resource': c['resource'], 'allowed': c['resource'] in anywhere} for c in cds],
                'nsAccess': [{'resource': c['resource'], 'namespace': n, 'allowed': (c['resource'], n) in may}
                             for c in cds if c['resource'] not in anywhere for n in spaces if (c['resource'], n) not in unanswered]}

    def view(data, projects=''):
        out = jq(cards, dict(data, projects=projects) if projects else data)
        return [(c['metadata']['name'], c['nowhere']) for c in out['cards']], out['chosenEmpty'], out['chosenPlatform']

    member = reads(['team-a'], may=[('web', 'team-a')])
    check('member: what can be created nowhere is marked', view(member)[0], [('db', True), ('web', False)])
    check('member, own namespace chosen: what can be created THERE, wherever it is defined', view(member, 'team-a'), ([('web', False)], False, False))
    check('member, another namespace chosen (the definitions\' own): nothing, and the page says so', view(member, 'shared'), ([], True, False))
    check('member, Platform chosen: nothing, the platform sentence', view(member, '~platform'), ([], True, True))
    check('rights nowhere', view(reads([]))[0], [('db', True), ('web', True)])
    admin = reads(['krateo-system', 'team-a'], anywhere=('db', 'web'))
    check('administrator: every blueprint in a chosen namespace and under Platform', [view(admin, p)[0] for p in ('team-a', '~platform')], [[('db', False), ('web', False)]] * 2)
    check('the answer carries no list of namespaces per card', [k for c in jq(cards, admin)['cards'] for k in c if k in ('createIn', 'may', 'resource')], [])
    silent = [('no access stage answered', {'compdefs': cds}),
              ('the namespaces could not be read', dict(member, namespacesError=[{'code': 500}])),
              ('one check unanswered', reads(['team-a'], unanswered=[('db', 'team-a'), ('web', 'team-a')]))]
    for label, data in silent:
        check(f'no answer greys and hides nothing: {label}', [view(data), view(data, 'team-a')[:2]], [([('db', False), ('web', False)], False, False), ([('db', False), ('web', False)], False)])
    check('a chosen namespace with a search that matches nothing keeps the search\'s own state', jq(cards, dict(member, projects='shared', q='zzz'))['chosenEmpty'], False)
    check('no blueprint read at all is not "nothing can be created"', jq(cards, {'compdefs': [], 'projects': 'team-a'})['chosenEmpty'], False)

    results = docs[('Flex', 'blueprints-results')]
    ids = lambda d: [i['resourceRefId'] for i in jq(expr(results, 'items'), d)]
    check('the empty view: sentence and way out; Platform has its own sentence', (ids({'chosenEmpty': True, 'chosenPlatform': False, 'cards': []}), ids({'chosenEmpty': True, 'chosenPlatform': True, 'cards': []})),
          (['blueprints-ns-empty', 'blueprints-ns-all-box'], ['blueprints-platform-empty', 'blueprints-ns-all-box']))
    check('the Platform sentence asks nobody for access', 'subTitle' in docs[('Result', 'blueprints-platform-empty')]['spec']['widgetData'], False)
    check('"Show all namespaces" names projects empty, so the menu\'s choice is not carried onto it', docs[('Button', 'blueprints-ns-all')]['spec']['widgetData']['actions']['navigate'][0]['path'], '/blueprints?projects=')
    tile = jq(expr(grid, 'dataSource'), {'cards': [{'metadata': {'name': 'db', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'nowhere': True},
                                                  {'metadata': {'name': 'web', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'nowhere': False}]})
    check('tiles: Create greyed with its reason where nothing can be created', [(r['creatable'], r['nowhere']) for r in tile], [('false', 'true'), ('true', 'false')])

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
