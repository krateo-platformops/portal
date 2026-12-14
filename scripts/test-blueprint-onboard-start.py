#!/usr/bin/env python3
"""The start state of /blueprints/onboard (ONB-2, portal#847).

With no blueprint chosen (no ?name=, no ?url=), the page lists the installed blueprints that have no onboarding record, each with one Onboard
button that opens the page with its chart in the address, then the paste-a-URL form, then what onboarding gives. blueprint-onboard-state reads the
installed CompositionDefinitions and the records' names, as the caller, ONLY on that route; a failed read says so and is never "all onboarded".
A blueprint whose chart is not an OCI reference with a plain version is listed with the reason and no action. This runs the chart's own jq.
Uses `helm` and `jq`. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.environ.get('ONBOARD_CHART') or os.path.join(REPO, 'helm', 'blueprint-onboarding-page')
JQ = os.environ.get('JQ', 'jq')
bad = []


def check(label, got, want):
    if got != want:
        bad.append(label)
        print(f'FAIL {label}:\n  got  {got!r}\n  want {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c')
        shutil.copytree(CHART, dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.1')
        open(meta, 'w').write(text)
        done = subprocess.run(['helm', 'template', 'rel', dst], capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(done.stdout) if d}


def jq(program, data):
    p = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:500]}')
    return json.loads(p.stdout)


def expr(doc, path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


def main():
    docs = render()
    ra = docs[('RESTAction', 'blueprint-onboard-state')]
    stages = {s['name']: s for s in ra['spec']['api']}
    inst = lambda n, url='oci://ghcr.io/o/charts/x', v='1.0.0', ready='True': {'name': n, 'namespace': 'krateo-system', 'created': '2026-12-01T00:00:00Z', 'url': url, 'version': v, 'repo': '', 'ready': ready}

    def state(installed=None, records=None, extras=None, **err):
        d = dict(extras or {})
        d['username'] = 'admin-a'
        if installed is not None:
            d['startInstalled'] = installed
        if records is not None:
            d['startRecords'] = records
        d.update(err)
        return jq(ra['spec']['filter'], d)

    # the reads: literal paths, only on the start route
    gate = stages['startInstalled']['dependsOn']['iterator']
    check('the installed read is gated on no name and no url', (jq(gate, {}), jq(gate, {'name': 'a'}), jq(gate, {'url': 'oci://x'})), ([{'start': True}], [], []))
    check('the records read is gated the same', stages['startRecords']['dependsOn']['iterator'], gate)
    check('both reads are literal core paths, as the caller (no endpointRef)',
          (stages['startInstalled']['path'], stages['startRecords']['path'], 'endpointRef' in stages['startInstalled'], 'endpointRef' in stages['startRecords']),
          ('/apis/core.krateo.io/v1alpha1/compositiondefinitions', '/api/v1/namespaces/krateo-blueprint-records/configmaps', False, False))

    s = state([inst('a'), inst('b', ready='False'), inst('c')], ['c'])['start']
    check('start: shown, installed minus onboarded, sorted', (s['show'], [r['name'] for r in s['rows']], s['count']), (True, ['a', 'b'], 2))
    check('a row is Ready or Not ready and onboardable', [(r['state'], r['color'], r['onboardable']) for r in s['rows']], [('Ready', 'green', 'true'), ('Not ready', 'orange', 'true')])
    for url, v, why in (('https://charts.example/x', '1.0.0', 'a repo chart'), ('', '1.0.0', 'no chart url'), ('oci://ghcr.io/o/x', '1.0+b', 'a version with +')):
        r = state([inst('z', url, v)], [])['start']['rows'][0]
        check(f'{why}: listed with the reason and no action', (r['onboardable'], r['detailKey']), ('false', 'app.blueprint-onboarding.start.not-oci'))
    check('all onboarded: no rows, not "unread"', (state([inst('a')], ['a'])['start']['count'], state([inst('a')], ['a'])['start']['unread']), (0, False))
    check('installed list unreadable: unread, no rows', (state(None, ['a'], startInstalledError=[{'code': 403}])['start']['unread'], state(None, [], startInstalledError=[{'code': 403}])['start']['rows']), (True, []))
    check('records unreadable: unread, never everything "not onboarded"', (state([inst('a')], None, startRecordsError=[{'code': 403}])['start']['unread'], state([inst('a')], None, startRecordsError=[{'code': 403}])['start']['count']), (True, 0))
    check('three criteria, each with its field', [c['source'] for c in s['criteria']],
          ['blueprint-record-<name>: validated.*', 'blueprint-rollout: last-test, tested-digest', 'blueprint-record-<name>: approved.by'])
    check('not shown with a name or a url', (state([inst('a')], [], {'name': 'a'})['start']['show'], state([inst('a')], [], {'url': 'oci://x/y', 'version': '1'})['start']['show']), (False, False))

    page = docs[('Flex', 'page-blueprint-onboard')]
    items = lambda out: [i['resourceRefId'] for i in jq(expr(page, 'items'), out)]
    check('the start page: header, rail, installed, the form, what it gives', items(state([inst('a')], [])),
          ['blueprint-onboard-header', 'blueprint-onboard-rail', 'blueprint-start-installed', 'blueprint-start-register-label', 'blueprint-onboard-register', 'blueprint-start-gives'])
    check('with a name the page is as before', items(state([], [], {'name': 'a'}))[:3], ['blueprint-onboard-header', 'blueprint-onboard-rail', 'blueprint-onboard-register'])
    check('every mounted id is declared', all(i in [r['id'] for r in page['spec']['resourcesRefs']['items']] for i in items(state([inst('a')], []))), True)

    card = docs[('Card', 'blueprint-start-installed')]
    cm = lambda out: [i['resourceRefId'] for i in jq(expr(card, 'items'), out)]
    check('the card draws the list, the none sentence or the unread sentence', (cm(state([inst('a')], [])), cm(state([inst('a')], ['a'])), cm(state(None, [], startInstalledError=[{'code': 403}]))),
          (['blueprint-start-list'], ['blueprint-start-none'], ['blueprint-start-unread']))
    lst = docs[('Listy', 'blueprint-start-list')]['spec']['widgetData']
    check('Onboard opens the page with the chart in the address', (lst['actions']['navigate'][0]['path'], lst['itemTemplate']['rowActions'][0]['visibleWhenKey']),
          ('/blueprints/onboard?name=${name}&url=${url}&version=${version}', 'onboardable'))
    check('the rows show Onboard as a button, not a kebab', lst['itemTemplate'].get('rowActionsDisplay'), 'buttons')

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
