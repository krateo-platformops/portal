#!/usr/bin/env python3
"""The Approvals page (/approvals) and the menu entry that leads to it.

Somebody who only approves blueprints had no menu entry that led to the Approve step. The page lists the submitted versions that wait for
approval, each with Check; the caller's own submission says someone else has to approve it and has no button. A list that could not be read
says so with Retry, and is never "nothing is waiting". The menu leaves the entry out only when the caller is explicitly refused the list of
onboarding records; with no answer it stays. This runs the charts' own jq.
Uses `helm` and `jq`. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ONBOARD = os.environ.get('ONBOARD_CHART') or os.path.join(REPO, 'helm', 'blueprint-onboarding-page')
PORTAL = os.environ.get('PORTAL_CHART') or os.path.join(REPO, 'helm', 'portal')
JQ = os.environ.get('JQ', 'jq')
bad = []


def check(label, got, want):
    if got != want:
        bad.append(label)
        print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')


def render(chart, *sets):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c')
        shutil.copytree(chart, dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.1')
        open(meta, 'w').write(text)
        done = subprocess.run(['helm', 'template', 'rel', dst] + [a for s in sets for a in ('--set', s)], capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(done.stdout) if d}


def jq(program, data):
    p = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:500]}')
    return json.loads(p.stdout)


def expr(doc, path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


D = 'sha256:' + 'aa' * 32


def rec(name, at, by='sam', **more):
    d = {'chart.version': '1.0.0', 'chart.digest': D, 'chart.by': by, 'chart.at': at, 'validated.version': '1.0.0', 'validated.digest': D}
    d.update(more)
    return {'name': name, 'data': d}


def passed(*names):
    data = {}
    for n in names:
        data[n + '.last-test'], data[n + '.tested-digest'] = 'Passed;r', D
    return {'kind': 'ConfigMap', 'data': data}


def approvals():
    docs = render(ONBOARD)
    if ('RESTAction', 'approvals-waiting') not in docs:
        check('the chart has the Approvals page', False, True)
        return
    ra = docs[('RESTAction', 'approvals-waiting')]
    stages = {s['name']: s for s in ra['spec']['api']}
    check('both reads are literal core paths, as the caller', [(stages[n]['path'], 'endpointRef' in stages[n]) for n in ('records', 'rollout')],
          [('/api/v1/namespaces/krateo-blueprint-records/configmaps', False), ('/api/v1/namespaces/krateo-system/configmaps/blueprint-rollout', False)])
    raw = {'records': {'items': [{'metadata': {'name': 'blueprint-record-pg'}, 'data': {'chart.version': '1', 'other': 'x'}}, {'metadata': {'name': 'else'}}]}}
    check('the records read keeps only records and the keys used', jq(stages['records']['filter'], raw), [{'name': 'pg', 'data': {'chart.version': '1'}}])

    def state(records=None, rollout=None, **err):
        d = {'username': 'me', **err}
        if records is not None:
            d['records'] = records
        if rollout is not None:
            d['rollout'] = rollout
        return jq(ra['spec']['filter'], d)

    records = [rec('old', '2026-12-01T00:00:00Z'), rec('own', '2026-12-09T00:00:00Z', by='me'), rec('new', '2026-12-05T00:00:00Z'),
               rec('untested', '2026-12-06T00:00:00Z'), rec('done', '2026-12-07T00:00:00Z', **{'approved.version': '1.0.0', 'approved.digest': D}),
               rec('refused', '2026-12-08T00:00:00Z', **{'rejected.by': 'x', 'rejected.at': 'x', 'rejected.version': '1.0.0', 'rejected.digest': D, 'rejected.reason': 'r'})]
    s = state(records, passed('old', 'own', 'new', 'done', 'refused'))
    check('only what waits for approval: other people\'s first, newest first, the caller\'s own last', ([r['name'] for r in s['rows']], s['count'], s['unread']), (['new', 'old', 'own'], 3, False))
    check('each row opens the Approve step; the caller\'s own has the note and no button', [(r['step'], r['checkable'], r['noteKey']) for r in s['rows']],
          [('approve', 'true', ''), ('approve', 'true', ''), ('approve', 'false', 'app.blueprint-onboarding.progress.state-approve-mine')])
    check('the second line is one line, the date a token for the browser', s['rows'][0]['line'], 'v1.0.0 · sam · {date:2026-12-05T00:00:00Z}')
    check('no date, no token; no name, no empty part', state([rec('a', '', by='')], passed('a'))['rows'][0]['line'], 'v1.0.0')
    lw = docs[('Listy', 'approvals-waiting-list')]['spec']['widgetData']['itemTemplate']
    check('the list draws that line', (lw['subPrimaryText'], 'subSecondaryText' in lw), ('{line}', False))
    check('nothing waiting is an empty list, read', (state([], passed())['unread'], state([], passed())['count']), (False, 0))
    check('no test component (404): nothing has passed, and that was read', (state(records, rolloutError=[{'code': 404}])['unread'], state(records, rolloutError=[{'code': 404}])['rows']), (False, []))
    for why, out in (('records refused', state(rollout=passed(), recordsError=[{'code': 403}])), ('records failed', state(rollout=passed(), recordsError=[{'code': 500}])),
                     ('test results refused', state(records, rolloutError=[{'code': 403}])), ('no records answer at all', state(rollout=passed()))):
        check(f'{why}: unread, never "nothing"', (out['unread'], out['rows']), (True, []))

    card = docs[('Card', 'approvals-waiting-card')]
    items = lambda o: [i['resourceRefId'] for i in jq(expr(card, 'items'), o)]
    check('the card: the list, or nothing waiting, or unread', (items(s), items(state([], passed())), items(state(rollout=passed(), recordsError=[{'code': 500}]))),
          (['approvals-waiting-list'], ['approvals-none'], ['approvals-unread']))
    check('a count only over a list that was read and holds something', [jq(expr(card, 'extraKey'), o) for o in (s, state([], passed()), state(rollout=passed(), recordsError=[{'code': 500}]))],
          ['app.blueprint-onboarding.start.installed-count', '', ''])
    check('the unread sentence has Retry', docs[('Alert', 'approvals-unread')]['spec']['widgetData']['actions'], [{'resourceRefId': 'approvals-retry'}])
    lst = docs[('Listy', 'approvals-waiting-list')]['spec']['widgetData']
    check('ten to a page; Check only where the row allows it, to the Approve step', (lst['pagination']['pageSize'], lst['itemTemplate']['rowActions'][0]['visibleWhenKey'], lst['actions']['navigate'][0]['path']),
          (10, 'checkable', '/blueprints/onboard?name=${name}&step=${step}'))
    ann = docs[('Flex', 'page-approvals')]['metadata']['annotations']
    check('the page is in the menu, for who passes the records check', (ann['krateo.io/nav-path'], ann['krateo.io/nav-label-key'], ann['krateo.io/nav-requires']),
          ('/approvals', 'app.blueprint-onboarding.nav.label', 'approval-records'))


def menu():
    ra = render(PORTAL)[('RESTAction', 'sidebar-nav')]
    stages = {s['name']: s for s in ra['spec']['api']}
    if 'navCheck_approval_records' not in stages:
        check('the menu asks the records check', False, True)
        return
    check('the check is the caller\'s own list of the records', stages['navCheck_approval_records']['access'],
          {'verb': 'list', 'group': '', 'resource': 'configmaps', 'namespace': 'krateo-blueprint-records'})
    root = lambda name, path, **a: {'metadata': {'name': name, 'namespace': 'ns', 'annotations': {'krateo.io/nav-path': path, 'krateo.io/nav-label': name, **a}}}
    pages = [root('page-approvals', '/approvals', **{'krateo.io/nav-requires': 'approval-records'}), root('page-other', '/other'),
             root('page-unknown', '/unknown', **{'krateo.io/nav-requires': 'not-configured'})]

    def paths(answer=None, **err):
        d = {'pages': pages, **err}
        if answer is not None:
            d['navCheck_approval_records'] = answer
        out = jq(ra['spec']['filter'], d)
        return (sorted(i['path'] for i in out['items']), sorted(r['id'] for r in out['refs']))

    every = (['/approvals', '/other', '/unknown'], ['page-approvals', 'page-other', 'page-unknown'])
    check('allowed: the entry is there', paths([{'allowed': True}]), every)
    check('refused: no entry and no ref', paths([{'allowed': False}]), (['/other', '/unknown'], ['page-other', 'page-unknown']))
    check('no answer (failed stage, or no result): the entry stays', (paths(navCheckError_approval_records=[{'code': 500}]), paths([])), (every, every))
    gate = stages['navCheck_approval_records']['dependsOn']
    check('the check is asked only when a listed page names it, once however many do', (gate['name'], jq(gate['iterator'], {'pages': pages}), jq(gate['iterator'], {'pages': [pages[0], pages[0]]}),
          jq(gate['iterator'], {'pages': pages[1:]}), jq(gate['iterator'], {})), ('pages', [{'ask': True}], [{'ask': True}], [], []))
    none = render(PORTAL, 'nav.accessChecks=null')[('RESTAction', 'sidebar-nav')]
    check('with no checks configured the menu asks none and keeps every entry',
          ([s['name'] for s in none['spec']['api'] if s['name'].startswith('navCheck')], len(jq(none['spec']['filter'], {'pages': pages})['items'])), ([], 3))


def main():
    approvals()
    menu()
    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
