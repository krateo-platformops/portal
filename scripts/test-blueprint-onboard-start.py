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
    p = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:500]}')
    return json.loads(p.stdout)


def expr(doc, path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == path).strip()
    assert e.startswith('${') and e.endswith('}'), e[:40]
    return e[2:-1]


def unfinished_checks(docs, stages, state, gate, inst):
    # NOT FINISHED YET: the records whose submitted version is not approved
    D = 'sha256:' + 'aa' * 32
    OLD = 'sha256:' + 'bb' * 32
    def rec_(name, at, by='sam', validated=True, **more):
        d = {'chart.version': '1.0.0', 'chart.digest': D, 'chart.by': by, 'chart.at': at}
        if validated:
            d.update({'validated.version': '1.0.0', 'validated.digest': D})
        d.update(more)
        return {'name': name, 'data': d}
    ok = {'approved.by': 'lee', 'approved.version': '1.0.0', 'approved.digest': D}
    no = {'rejected.by': 'lee', 'rejected.at': 'x', 'rejected.version': '1.0.0', 'rejected.digest': D, 'rejected.reason': 'no'}
    def ro(**tests):
        data = {}
        for n, (result, digest) in tests.items():
            data[n + '.last-test'], data[n + '.tested-digest'] = result, digest
        return {'kind': 'ConfigMap', 'data': data}
    records = [rec_('done', '2026-12-09T00:00:00Z', **ok), rec_('wait', '2026-12-01T00:00:00Z'), rec_('mine', '2026-12-02T00:00:00Z', by='admin-a'),
               rec_('broke', '2026-12-05T00:00:00Z'), rec_('todo', '2026-12-04T00:00:00Z'), rec_('fresh', '2026-12-03T00:00:00Z', validated=False),
               rec_('refused', '2026-12-06T00:00:00Z', **no), rec_('newer', '2026-12-07T00:00:00Z', **{**ok, 'approved.digest': OLD, 'approved.version': '0.9.0'}),
               rec_('stale', '2026-12-08T00:00:00Z', **{**no, 'rejected.digest': OLD})]
    tests = ro(wait=('Passed;r1', D), mine=('Passed;r2', D), broke=('Failed;r3', D), todo=('Passed;r0', OLD))
    u = state([], records, startRollout=tests)['start']['unfinished']
    check('not finished: waiting for approval first, then the newest submission first; an approved version is not listed',
          ([r['name'] for r in u['rows']], u['count'], u['testsUnread']), (['mine', 'wait', 'stale', 'newer', 'refused', 'broke', 'todo', 'fresh'], 8, False))
    check('the second line: version, who, and the date as a token the browser writes', next(r['line'] for r in u['rows'] if r['name'] == 'wait'), 'v1.0.0 · sam · {date:2026-12-01T00:00:00Z}')
    got = {r['name']: (r['stateKey'].rsplit('.', 1)[-1], r['step'], r['color'], [k for k in ('resumable', 'openable', 'explained') if r[k] == 'true']) for r in u['rows']}
    check('each row: its state, the step its button opens, and exactly one button', got, {
        'wait': ('state-approve', 'approve', 'orange', ['resumable']), 'mine': ('state-approve-mine', 'approve', 'gray', ['openable']),
        'broke': ('state-failed', 'sandbox', 'red', ['explained']), 'todo': ('state-sandbox', 'sandbox', 'gray', ['resumable']),
        'fresh': ('state-validate', 'validate', 'gray', ['resumable']), 'refused': ('state-rejected', 'approve', 'red', ['explained']),
        'newer': ('state-sandbox', 'sandbox', 'gray', ['resumable']), 'stale': ('state-sandbox', 'sandbox', 'gray', ['resumable'])})
    for k, v in (('approved.version', '0.9.0'), ('approved.digest', OLD), ('approved.metering', 'adapter'), ('approved.usage', 'u')):
        check(f'an approval that differs in {k} does not finish the version', state([], [rec_('a', '', **{**ok, k: v})], startRollout=ro())['start']['unfinished']['count'], 1)
    for k in ('rejected.by', 'rejected.at', 'rejected.version', 'rejected.digest', 'rejected.reason'):
        part = {kk: vv for kk, vv in no.items() if kk != k}
        check(f'a rejection missing {k} is no rejection', state([], [rec_('a', '', **part)], startRollout=ro())['start']['unfinished']['rows'][0]['stateKey'].rsplit('.', 1)[-1], 'state-sandbox')
    refused = state([], records, startRollout=None, startRolloutError=[{'code': 403}])['start']['unfinished']
    by = {r['name']: r for r in refused['rows']}
    check('test results unreadable: said, and a validated row carries no state and no claim, only Open',
          (refused['testsUnread'], by['wait']['state'], by['wait']['stateKey'], by['wait']['openable'], by['wait']['resumable'], by['wait']['step']), (True, '', '', 'true', 'false', 'sandbox'))
    check('test results unreadable: what the record alone says is still said', (by['refused']['stateKey'].rsplit('.', 1)[-1], by['fresh']['stateKey'].rsplit('.', 1)[-1]), ('state-rejected', 'state-validate'))
    absent = state([], [rec_('a', '')], startRolloutError=[{'code': 404}])['start']['unfinished']
    check('no test component (404) is not unread', (absent['testsUnread'], absent['rows'][0]['stateKey'].rsplit('.', 1)[-1]), (False, 'state-sandbox'))
    check('records unreadable: nothing listed here, the one warning says it', state([], None, startRecordsError=[{'code': 403}])['start']['unfinished'], {'rows': [], 'count': 0, 'testsUnread': False})
    raw = {'startRecords': {'items': [{'metadata': {'name': 'blueprint-record-pg'}, 'data': {'chart.version': '1', 'chart.gate': 'g', 'rejected.reason': 'r', 'other': 'x'}}, {'metadata': {'name': 'kube-root-ca.crt'}}]}}
    check('the records read keeps only records, and only the keys the list reads', jq(stages['startRecords']['filter'], raw), [{'name': 'pg', 'data': {'chart.version': '1', 'rejected.reason': 'r'}}])
    check('the test results are read on the start route only, as the caller', (stages['startRollout']['dependsOn']['iterator'], stages['startRollout']['path'], 'endpointRef' in stages['startRollout']),
          (gate, '/api/v1/namespaces/krateo-system/configmaps/blueprint-rollout', False))
    ucard = docs[('Card', 'blueprint-start-unfinished')]
    um = lambda out: [i['resourceRefId'] for i in jq(expr(ucard, 'items'), out)]
    check('the card draws the list; with unread test results, the warning above it', (um(state([], records, startRollout=tests)), um(state([], records, startRolloutError=[{'code': 500}]))),
          (['blueprint-start-unfinished-list'], ['blueprint-start-tests-unread', 'blueprint-start-unfinished-list']))
    ul = docs[('Listy', 'blueprint-start-unfinished-list')]['spec']['widgetData']
    check('rows: ten to a page, one second line with the date in it, three buttons each with its key and its field',
          (ul['pagination']['pageSize'], ul['itemTemplate']['subPrimaryText'], 'subSecondaryText' in ul['itemTemplate'], [(a['labelKey'].split('.', 2)[-1], a['visibleWhenKey']) for a in ul['itemTemplate']['rowActions']]),
          (10, '{line}', False, [('progress.continue', 'resumable'), ('approve-only.open', 'openable'), ('progress.why', 'explained')]))
    check('every button opens the record at its step', sorted({a['path'] for a in ul['actions']['navigate']}), ['/blueprints/onboard?name=${name}&step=${step}'])


def main():
    docs = render()
    ev = docs[('Paragraph', 'blueprint-start-gives-evidence')]['spec']['widgetData']
    check('the start page says where a test level comes from and that Krateo certified is only the platform\'s list to give: not earned by installing or testing here',
          ('earned automatically' in ev['text'], "platform's list of tested versions" in ev['text'], 'installing or testing here does not earn it' in ev['text'], ev['textKey']),
          (False, True, True, 'app.blueprint-onboarding.start.gives-evidence'))
    ra = docs[('RESTAction', 'blueprint-onboard-render')]   # the state with the render-service POSTs: the render answers these cases feed are read here (the GET-only one deletes them)
    stages = {s['name']: s for s in ra['spec']['api']}
    inst = lambda n, url='oci://ghcr.io/o/charts/x', v='1.0.0', ready='True': {'name': n, 'namespace': 'krateo-system', 'created': '2026-12-01T00:00:00Z', 'url': url, 'version': v, 'repo': '', 'ready': ready}

    def state(installed=None, records=None, extras=None, **err):
        d = dict(extras or {})
        d['username'] = 'admin-a'
        if installed is not None:
            d['startInstalled'] = installed
        if records is not None:
            d['startRecords'] = [r if isinstance(r, dict) else {'name': r, 'data': {}} for r in records]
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
        check(f'{why}: listed with the reason and no action (no pin)', (r['onboardable'], r['detailKey']), ('false', 'app.blueprint-onboarding.start.not-oci'))
    # a Helm-repo chart: chart.url = https://<host>/<path>/<chartName>, pinned by chart.archiveDigest = sha256:<lowercase hex>; the scheme decides, no repo field
    HEX = 'ab' * 32
    def repo_start(url, repo, version):
        d = {'startInstalled': [{'name': 'web', 'namespace': 'krateo-system', 'created': '', 'url': url, 'version': version, 'repo': repo, 'ready': 'True'}], 'startRecords': [], 'username': 'a'}
        return jq(ra['spec']['filter'], d)['start']['rows'][0]
    rr = repo_start('https://charts.example/blueprints', 'web', '1.0.0')
    check('a Helm-repo row is onboardable; its address carries the combined chart url (repo + chart name)', (rr['onboardable'], rr['url']), ('true', 'https://charts.example/blueprints/web'))
    for why, args in (('no chart name', ('https://charts.example/blueprints', '', '1.0.0')), ('a version with +', ('https://charts.example/blueprints', 'web', '1+b')), ('http (refused)', ('http://charts.example/blueprints', 'web', '1.0.0'))):
        r = repo_start(*args)
        check(f'a repo chart is not offered with {why}', (r['onboardable'], r['detailKey']), ('false', 'app.blueprint-onboarding.start.not-oci'))
    URL = 'https://charts.example/blueprints/web'
    ex = {'url': URL, 'version': '1.0.0'}
    def reg(digest, url=URL, **more):
        res = {'objects': [], 'values': {}}
        if digest is not None:
            res['archiveDigest'] = digest
        return jq(ra['spec']['filter'], dict(ex, url=url, username='a', resolve=res, **more))
    st = reg('sha256:' + HEX)
    check('registering a repo chart: named by the last segment, resolved, pinned by the archive digest, no repo in the pin', (st['state'], st['name'], st['pin']), ('resolved', 'web', {'url': URL, 'version': '1.0.0', 'digest': 'sha256:' + HEX, 'metering': '', 'usage': '', 'gate': '', 'resource': '', 'groups': ''}))
    check('index.yaml publishes bare hex: the portal adds sha256: and lowercases', (reg(HEX)['pin']['digest'], reg(HEX.upper())['pin']['digest'], reg('SHA256:' + HEX.upper())['pin']['digest']), ('sha256:' + HEX, 'sha256:' + HEX, 'sha256:' + HEX))
    for why, d in (('wrong length', 'sha256:' + 'ab' * 31), ('another algorithm', 'sha512:' + HEX), ('not hex', 'sha256:' + 'zz' * 32), ('absent', None)):
        bd = reg(d)
        check(f'a bad archive digest ({why}) is never pinned: failed', (bd['state'], bd['pin']), ('failed', None))
    for pu in ('https://charts.example:8443/blueprints', 'https://charts.example:80/blueprints'):
        pr = repo_start(pu, 'web', '1.0.0')
        check(f'a repo on another port than 443 gets no Onboard, with the keyed reason: {pu}', (pr['onboardable'], pr['detailKey']), ('false', 'app.blueprint-onboarding.start.port-443'))
    check('port 443 written out is fine', repo_start('https://charts.example:443/blueprints', 'web', '1.0.0')['onboardable'], 'true')
    pb = reg('sha256:' + HEX, url='https://charts.example:8443/blueprints/web')
    check('registering a chart on another port fails, never pins', (pb['state'], pb['pin'], pb['failure']['title']), ('failed', None, 'Onboarding reaches repositories on port 443 only'))
    check('the render service is not asked about another port', [len(jq(stages['resolve']['dependsOn']['iterator'], {'url': u, 'version': '1'})) for u in ('https://c.example:8443/b/w', 'https://c.example:443/b/w', 'https://c.example/b/w')], [0, 1, 1])
    check('http is refused: not resolved', reg('sha256:' + HEX, url='http://charts.example/blueprints/web')['state'], 'failed')
    rg = stages['resolve']['dependsOn']['iterator']
    check('resolve runs for oci:// and https://, never http:// or without a record-free chart', [len(jq(rg, d)) for d in ({'url': 'oci://x/y', 'version': '1'}, dict(ex), {'url': 'http://c.example/b/w', 'version': '1'}, dict(ex, record={'kind': 'ConfigMap'}))], [1, 1, 0, 0])
    pl = json.loads(jq(stages['resolve']['payload'][2:-1], dict(ex)))
    check('the render payload splits the url: repo base, chart name, version', pl, {'chart': {'url': 'https://charts.example/blueprints', 'repo': 'web', 'version': '1.0.0'}})
    check('an OCI chart is sent as is', json.loads(jq(stages['resolve']['payload'][2:-1], {'url': 'oci://r.example/c/x', 'version': '2'})), {'chart': {'url': 'oci://r.example/c/x', 'version': '2'}})
    rec = {'kind': 'ConfigMap', 'metadata': {'name': 'blueprint-record-web'}, 'data': {'chart.url': URL, 'chart.version': '1.0.0', 'chart.archiveDigest': 'sha256:' + HEX}}
    def validating(d):
        return jq(ra['spec']['filter'], {'name': 'web', 'step': 'validate', 'username': 'a', 'record': rec, 'validate': {'objects': [], 'archiveDigest': d}})['validation']['state']
    check('validate: the same archive digest is valid, a changed one is "moved"', (validating('sha256:' + HEX), validating('sha256:' + 'cd' * 32)), ('valid', 'moved'))
    reg_rec = jq(ra['spec']['filter'], {'name': 'web', 'username': 'a', 'record': rec})
    check('a registered repo record shows its archive digest where the OCI digest shows', reg_rec['pin'], {'url': URL, 'version': '1.0.0', 'digest': 'sha256:' + HEX})
    vi = stages['validateInspect']['dependsOn']['iterator']
    vs = stages['validate']['dependsOn']['iterator']
    base = {'step': 'validate', 'record': {'data': {'chart.url': URL, 'chart.version': '1.0.0'}}}
    repo_chart = {'url': 'https://charts.example/blueprints', 'repo': 'web', 'version': '1.0.0'}
    check('the pinned repo chart is inspected with its repo base and chart name for step 2', json.loads(jq(stages['validateInspect']['payload'][2:-1], jq(vi, base)[0])), {'chart': repo_chart})
    check('the pinned repo chart is rendered with its repo base and chart name, and the sandbox values, for step 2', json.loads(jq(stages['validate']['payload'][2:-1], jq(vs, {**base, 'validateInspect': {'sandboxValuesStatus': 'none'}})[0])), {'chart': repo_chart, 'values': {}})
    fm = docs[('Form', 'blueprint-register-form')]
    def record_data(pin):
        s = jq(expr(fm, 'actions.rest[0].payloadToOverride[0].value'), {'pin': pin, 'username': 'a'})
        return json.loads(s[len('${ '):s.index(' + (if .json.contractV2')])
    rep, oci = record_data({'url': URL, 'version': '1.0.0', 'digest': 'sha256:' + HEX}), record_data({'url': 'oci://x/y', 'version': '1', 'digest': 'sha256:' + HEX})
    check('a repo record carries chart.archiveDigest and NEVER chart.digest, chart.repo or chart.name (the rollout guard refuses the mixed shapes)', (sorted(k for k in rep if k.startswith('chart.')), 'chart.digest' in rep, 'chart.repo' in rep, 'chart.name' in rep),
          (['chart.archiveDigest', 'chart.by', 'chart.url', 'chart.version'], False, False, False))
    check('an OCI record carries chart.digest and never chart.archiveDigest', (oci.get('chart.digest'), 'chart.archiveDigest' in oci), ('sha256:' + HEX, False))
    check('all onboarded: no rows, not "unread"', (state([inst('a')], ['a'])['start']['count'], state([inst('a')], ['a'])['start']['unread']), (0, False))
    check('installed list unreadable: unread, no rows', (state(None, ['a'], startInstalledError=[{'code': 403}])['start']['unread'], state(None, [], startInstalledError=[{'code': 403}])['start']['rows']), (True, []))
    check('records unreadable: unread, never everything "not onboarded"', (state([inst('a')], None, startRecordsError=[{'code': 403}])['start']['unread'], state([inst('a')], None, startRecordsError=[{'code': 403}])['start']['count']), (True, 0))
    check('three criteria, each with a catalog key and no internal source name', [(c['titleKey'], 'source' in c) for c in s['criteria']],
          [('app.blueprint-onboarding.start.crit-validated', False), ('app.blueprint-onboarding.start.crit-sandbox', False), ('app.blueprint-onboarding.start.crit-second', False)])
    check('a row says Ready or Not ready by catalog key', sorted({(r['state'], r['stateKey']) for r in state([inst('a'), inst('b', ready='False')], [])['start']['rows']}), [('Not ready', 'app.blueprints.notready.label'), ('Ready', 'app.blueprints.ready.label')])
    check('denied only when the read was refused', [state(None, [], startInstalledError=[{'code': c}])['start']['denied'] for c in (403, 500)], [True, False])
    check('not shown with a name or a url', (state([inst('a')], [], {'name': 'a'})['start']['show'], state([inst('a')], [], {'url': 'oci://x/y', 'version': '1'})['start']['show']), (False, False))

    if 'startRollout' in stages:
        unfinished_checks(docs, stages, state, gate, inst)
    else:
        check('the chart lists what is not finished', False, True)

    page = docs[('Flex', 'page-blueprint-onboard')]
    items = lambda out: [i['resourceRefId'] for i in jq(expr(page, 'items'), out)]
    check('the start page: header, rail, installed, the form, what it gives', items(state([inst('a')], [])),
          ['blueprint-onboard-header', 'blueprint-onboard-rail-register', 'blueprint-start-installed', 'blueprint-start-register-label', 'blueprint-onboard-register', 'blueprint-start-gives'])
    check('with something unfinished, its card comes before the installed ones', items(state([inst('a')], ['z']))[2:4], ['blueprint-start-unfinished', 'blueprint-start-installed'])
    check('unreadable records: no unfinished card', 'blueprint-start-unfinished' in items(state([inst('a')], None, startRecordsError=[{'code': 403}])), False)
    check('with a name the page is as before', items(state([], [], {'name': 'a'}))[:3], ['blueprint-onboard-header', 'blueprint-onboard-rail-register', 'blueprint-onboard-register'])
    check('every mounted id is declared', all(i in [r['id'] for r in page['spec']['resourcesRefs']['items']] for i in items(state([inst('a')], []))), True)

    card = docs[('Card', 'blueprint-start-installed')]
    cm = lambda out: [i['resourceRefId'] for i in jq(expr(card, 'items'), out)]
    check('the card draws the list, the none sentence or the unread sentence', (cm(state([inst('a')], [])), cm(state([inst('a')], ['a'])), cm(state(None, [], startInstalledError=[{'code': 403}]))),
          (['blueprint-start-list'], ['blueprint-start-none'], ['blueprint-start-denied']))
    check('a failed read that was not a refusal is one line with Retry inside it, not "ask an administrator"', cm(state(None, [], startInstalledError=[{'code': 500}])), ['blueprint-start-read-failed'])
    rf = docs[('Alert', 'blueprint-start-read-failed')]['spec']['widgetData']
    dn = docs[('Alert', 'blueprint-start-denied')]['spec']['widgetData']
    nn = docs[('Alert', 'blueprint-start-none')]['spec']['widgetData']
    check('the three read cases are alerts with the small icon, the failed one with Retry beside the text, the refused one without', ((rf['showIcon'], rf['title'], rf['actions']), (dn['showIcon'], dn['title'], dn['description'], 'actions' in dn), (nn['showIcon'], nn['title'], 'description' in nn, 'actions' in nn)),
          ((True, "The installed blueprints can't be read right now.", [{'resourceRefId': 'blueprint-start-retry'}]), (True, "You can't list the installed blueprints", 'Ask an administrator for access.', False), (True, 'Every installed blueprint is onboarded', False, False)))
    instc = docs[('Card', 'blueprint-start-installed')]
    check('no read case shows a count in the heading (only the list does)', [jq(expr(instc, 'extraKey'), st) for st in (state([inst('a')], []), state([inst('a')], ['a']), state(None, [], startInstalledError=[{'code': 403}]), state(None, [], startInstalledError=[{'code': 500}]))], ['app.blueprint-onboarding.start.installed-count', '', '', ''])
    check('the three points of What onboarding gives you sit side by side (grid of 3, one column on a phone)', (docs[('Listy', 'blueprint-start-criteria')]['spec']['widgetData']['grid']['md'], docs[('Listy', 'blueprint-start-criteria')]['spec']['widgetData']['grid']['xs']), (3, 1))
    ex = lambda out: jq(expr(card, 'extraKey'), out)
    check('no count when nothing was read', (ex(state(None, [], startInstalledError=[{'code': 403}])), ex(state([inst('a')], []))), ('', 'app.blueprint-onboarding.start.installed-count'))
    lst = docs[('Listy', 'blueprint-start-list')]['spec']['widgetData']
    since = state([inst('a')], [])['start']['rows'][0]
    check('a row says since when the blueprint is installed here', (since['detailKey'], since['detailParams'], lst['itemTemplate']['subSecondaryTextParamsField']), ('app.blueprint-onboarding.start.installed-at', {'at': '{date:2026-12-01T00:00:00Z}'}, 'detailParams'))
    check('Onboard opens the page with the chart in the address', (lst['actions']['navigate'][0]['path'], lst['itemTemplate']['rowActions'][0]['visibleWhenKey']),
          ('/blueprints/onboard?name=${name}&url=${url}&version=${version}', 'onboardable'))
    check('the rows show Onboard as a button, not a kebab', lst['itemTemplate'].get('rowActionsDisplay'), 'buttons')

    # THE EVIDENCE SHOWN BEFORE ANYTHING IS ONBOARDED: a verdict line and a "No evidence" mark per criterion
    crit = docs[('Listy', 'blueprint-start-criteria')]['spec']
    marked = jq(expr({'spec': crit}, 'dataSource'), {'start': {'criteria': [{'titleKey': 'a'}, {'titleKey': 'b'}, {'titleKey': 'c'}]}})
    check('every criterion carries the "No evidence" mark and its key', [(c['evidence'], c['evidenceKey']) for c in marked], [('No evidence', 'app.blueprint-onboarding.start.crit-no-evidence')] * 3)
    check('the Listy reads that mark as a tag from the key field', (crit['widgetData']['itemTemplate']['secondaryText'], crit['widgetData']['itemTemplate']['secondaryTextAsTag'], crit['widgetData']['itemTemplate']['secondaryTextKeyField']), ('{evidence}', True, 'evidenceKey'))
    ver = docs[('Paragraph', 'blueprint-start-verdict')]['spec']
    check('the verdict says none of the criteria is met, counted from the criteria themselves', (ver['widgetData']['textKey'], jq(expr({'spec': ver}, 'textParams'), {'start': {'criteria': [1, 2, 3]}})), ('app.blueprint-onboarding.start.verdict', {'met': 0, 'total': 3}))
    check('CONTROL: the verdict total follows the criteria (it is not a typed 3)', jq(expr({'spec': ver}, 'textParams'), {'start': {'criteria': [1, 2]}})['total'], 2)
    check('the card lists the verdict before the criteria, and the sentence on what is not used for a badge last', [i['resourceRefId'] for i in docs[('Card', 'blueprint-start-gives')]['spec']['widgetData']['items']], ['blueprint-start-verdict', 'blueprint-start-criteria', 'blueprint-start-gives-note', 'blueprint-start-gives-evidence'])
    rform = docs[('Form', 'blueprint-resolve-form')]['spec']['widgetData']['stringSchema']
    check('the chart version says it is pinned with its digest', (json.loads(rform)['properties']['version']['description'], json.loads(rform)['properties']['version']['descriptionKey']), ('Pinned with its digest.', 'app.blueprint-onboarding.resolve-fields.version-description'))
    # THE HEADER NAMES THE BLUEPRINT once one is chosen
    hd = docs[('PageHeader', 'blueprint-onboard-header')]['spec']
    hk = lambda o: (jq(expr({'spec': hd}, 'subtitleKey'), o), jq(expr({'spec': hd}, 'subtitleParams'), o))
    check('a blueprint is chosen: the named subtitle with its name and version', hk({'state': 'registered', 'name': 'pg', 'version': '1.4.0'}), ('app.blueprint-onboarding.header.subtitle-named', {'name': 'pg', 'version': '1.4.0'}))
    check('CONTROL: the start page (no blueprint) keeps the plain subtitle', hk({'state': 'form', 'name': '', 'version': ''})[0], 'app.blueprint-onboarding.header.subtitle')
    check('CONTROL: a name without a version, or still the form, is not named', (hk({'state': 'registered', 'name': 'pg', 'version': ''})[0], hk({'state': 'form', 'name': 'pg', 'version': '1.0.0'})[0]), ('app.blueprint-onboarding.header.subtitle',) * 2)

    print('FAIL' if bad else 'ok', f'({len(bad)} failure(s))')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
