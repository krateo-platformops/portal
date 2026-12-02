#!/usr/bin/env python3
"""The tenant's progress guide (S10 G1), over the chart's OWN jq.

The RESTAction dashboard-guide reads the CMP's onboarding steps and says, per step, whether the object its
doneWhen names is there. This renders helm/dashboard-page and runs the real programs (the guide stage's
filter, the iterator that names the reads, and the final filter), against the ConfigMap acmp generates
(fixtures/cmp-onboarding-guide.json) and every shape snowplow leaves an iterator stage in.

WHAT IT PINS, because each is a way the guide could lie:
  - The reads are the DISTINCT objects the checkable parent steps name, with `<user>` filled in; steps 5 and 6
    share one LIST. The manual step, the child step and sign-in are never read. Without a username, or with one
    that is not a DNS label, nothing is read.
  - An answer is matched to a step by its OWN coordinates (kind, namespace, name, labels, condition), never by
    position, whatever the stage's shape: unset (0 answers), one object, an array (N, in any order), an array of
    arrays, a List standing for its items. A partial answer ticks exactly the steps it holds.
  - Namespace needs its label. A RoleBinding of the same name in another namespace is not this tenant's.
  - Step 6 is Done only when Ready is True; Ready False for a converging reason is `progress` with the reason,
    for any other reason it is `attention` with the platform's message as it came, and the later steps wait.
  - The first checkable step that is not done is `progress`; the rest `wait`. Manual and child steps are
    `uncheckable`, with the reason, are never counted and never ticked, so "N of M" counts only the checkable.
  - An unreadable guide is `failed`, never an empty guide; sign-in is done only while a username resolved.

  - The "Get started" section is drawn only for a caller who has a tenant namespace (hasTenant) and a guide that could be
    read, says "N of M steps" in its header (M counts the checkable steps), is per caller (identityContext), and its
    steps are Steps items: done -> finish, progress -> process, attention -> error with the platform's message as it came,
    converging -> progress said as such, wait and uncheckable -> wait, the uncheckable ones saying why.

WHAT THIS CANNOT TEST: what snowplow really leaves in the dict (that is snowplow's contract, answered from its
code), and whether the apiserver lets a tenant read each object.
Usage: test-dashboard-guide.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=(), valued=())
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'dashboard-page')
        shutil.copytree(os.path.join(REPO, 'helm', 'dashboard-page'), dst)
        chart = os.path.join(dst, 'Chart.yaml')
        text = open(chart).read().replace('CHART_VERSION', '0.0.1')
        open(chart, 'w').write(text)
        done = subprocess.run(['helm', 'template', 'dashboard-page', dst, '-s', 'templates/restaction.dashboard-guide.yaml',
                               '-s', 'templates/collapse.dashboard-sections.yaml', '-s', 'templates/steps.dashboard-guide-steps.yaml'],
                              capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
        out = done.stdout
    return [d for d in yaml.safe_load_all(out) if d]


def jq(program, data):
    p = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    return [json.loads(line) for line in p.stdout.splitlines() if line.strip()]


DOCS = render()
RA = next(d for d in DOCS if d['kind'] == 'RESTAction')
STAGES = {s['name']: s for s in RA['spec']['api']}
GUIDE = json.load(open(os.path.join(HERE, 'fixtures', 'cmp-onboarding-guide.json')))
CM = {'data': {'onboarding.json': json.dumps(GUIDE)}}


def guide_stage(cm=CM):
    out = jq(STAGES['guide']['filter'], {'guide': cm})
    return out[0]


def reads(user, guide=None):
    d = {'username': user, 'guide': guide if guide is not None else guide_stage()}
    return jq(STAGES['checks']['dependsOn']['iterator'], d)[0]


def run(user, checks='UNSET', guide='DEFAULT'):
    d = {'username': user, 'guide': guide_stage() if guide == 'DEFAULT' else guide}
    if checks != 'UNSET':
        d['checks'] = checks
    return jq(RA['spec']['filter'], d)[0]


def ns(name, labelled=True):
    o = {'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': name}}
    if labelled:
        o['metadata']['labels'] = {'krateo.io/tenant': 'true'}
    return o


def rb(namespace, name):
    return {'apiVersion': 'rbac.authorization.k8s.io/v1', 'kind': 'RoleBinding', 'metadata': {'name': name, 'namespace': namespace}}


def sk(namespace, name, ready=None, reason='', message=''):
    o = {'apiVersion': 'composition.krateo.io/v0-1-12', 'kind': 'SelfserviceKrateo', 'metadata': {'name': name, 'namespace': namespace}}
    if ready is not None:
        o['status'] = {'conditions': [{'type': 'Ready', 'status': ready, 'reason': reason, 'message': message}]}
    return o


def sk_list(*items):
    return {'apiVersion': 'composition.krateo.io/v0-1-12', 'kind': 'SelfserviceKrateoList', 'items': list(items)}


def states(a):
    return [s['state'] for s in a['steps']]


U = 'acme-events'
# the sign-in step is always done for a caller who resolved; steps 7 and 8 are uncheckable
UNCHECKABLE = ['uncheckable', 'uncheckable']


def main():
    ids = [s['id'] for s in GUIDE['steps']]

    # --- the guide stage projects the steps and nothing it must not
    g = guide_stage()
    check('steps projected', [s['id'] for s in g['steps']], ids)
    check('unreadable guide is null', jq(STAGES['guide']['filter'], {'guide': {'data': {'onboarding.json': 'not json'}}}), [None])
    check('missing key is null', jq(STAGES['guide']['filter'], {'guide': {'data': {}}}), [None])

    # --- what is read
    r = reads(U)
    check('distinct reads', sorted((x['pl'], x['ns'], x['nm']) for x in r), sorted([
        ('namespaces', '', U),
        ('rolebindings', U, 'krateo-tenant-reader'),
        ('rolebindings', U, 'krateo-tenant-admin'),
        ('selfservicekrateoes', U, '')]))
    check('no read without a username', reads(''), [])
    check('no read for a username that is not a DNS label', reads('Acme_Events'), [])
    p = STAGES['checks']['path']
    paths = sorted(jq(p.strip()[2:-1].strip(), x)[0] for x in r)
    check('paths', paths, sorted(['/api/v1/namespaces/acme-events', '/apis/rbac.authorization.k8s.io/v1/namespaces/acme-events/rolebindings/krateo-tenant-reader',
                           '/apis/rbac.authorization.k8s.io/v1/namespaces/acme-events/rolebindings/krateo-tenant-admin',
                           '/apis/composition.krateo.io/v0-1-12/namespaces/acme-events/selfservicekrateoes']))
    check('checks never swallow a 404', STAGES['checks'].get('continueOnError'), True)

    # --- 0 answers: the stage key is UNSET
    a = run(U)
    check('0 answers', states(a), ['done', 'progress', 'wait', 'wait', 'wait', 'wait'] + UNCHECKABLE)
    check('0 counts', a['counts'], {'done': 1, 'checkable': 6})
    check('0 hasTenant', (a['hasTenant'], a['allDone'], a['failed']), (False, False, False))

    # --- 1 answer: a bare object
    a = run(U, ns(U))
    check('1 answer', states(a), ['done', 'done', 'progress', 'wait', 'wait', 'wait'] + UNCHECKABLE)
    check('1 hasTenant', a['hasTenant'], True)

    # --- N answers, in any order, with a List standing for its items
    n = [sk_list(sk(U, 'acme-krateo', 'True')), rb(U, 'krateo-tenant-admin'), ns(U), rb(U, 'krateo-tenant-reader')]
    a = run(U, n)
    check('N answers, any order', states(a), ['done'] * 6 + UNCHECKABLE)
    check('N counts', (a['counts'], a['allDone']), ({'done': 6, 'checkable': 6}, True))
    check('N checked from', [s['checkedFrom'] for s in a['steps']], [
        'you are signed in now', 'Namespace acme-events labelled krateo.io/tenant', 'RoleBinding krateo-tenant-reader in acme-events',
        'RoleBinding krateo-tenant-admin in acme-events', 'SelfserviceKrateo acme-krateo in acme-events',
        'SelfserviceKrateo acme-krateo, condition Ready is True', '', ''])
    check('array of arrays', states(run(U, [[ns(U)], [rb(U, 'krateo-tenant-reader')]]))[:4], ['done', 'done', 'done', 'progress'])

    # --- partial: the reader binding and the request, no admin binding, no namespace
    a = run(U, [rb(U, 'krateo-tenant-reader'), sk(U, 'acme-krateo', 'True')])
    check('partial', states(a)[:6], ['done', 'progress', 'done', 'wait', 'done', 'done'])

    # --- not this tenant's, or not labelled
    check('unlabelled namespace is not done', states(run(U, ns(U, labelled=False)))[1], 'progress')
    check('another namespace is not done', states(run(U, [rb('northwind', 'krateo-tenant-reader')]))[2], 'wait')

    # --- step 6, Ready
    base = [ns(U), rb(U, 'krateo-tenant-reader'), rb(U, 'krateo-tenant-admin')]
    a = run(U, base + [sk(U, 'acme-krateo', 'False', 'Creating', 'creating the helm release')])
    check('creating', states(a)[:6], ['done'] * 5 + ['progress'])
    check('creating reason', a['steps'][5]['rf'], {'reason': 'Creating', 'message': 'creating the helm release', 'converging': True})
    a = run(U, base + [sk(U, 'acme-krateo', 'False', 'InstallFailing', 'helm install failed: timed out waiting for the condition')])
    check('failing', states(a)[:6], ['done'] * 5 + ['attention'])
    check('failing message as it came', a['steps'][5]['rf'], {'reason': 'InstallFailing', 'message': 'helm install failed: timed out waiting for the condition', 'converging': False})
    check('failing not allDone', a['allDone'], False)
    a = run(U, base + [sk(U, 'acme-krateo')])
    check('no Ready condition yet', states(a)[5], 'progress')

    # --- the uncheckable steps say why and are never counted
    a = run(U, n)
    check('manual why', a['steps'][6]['why'], 'manual')
    check('child why', a['steps'][7]['why'], "child cluster; can't be checked from the parent")

    # --- sign-in, the guide unreadable
    a = run('', 'UNSET', None)
    check('unreadable guide', (a['failed'], a['steps'], a['allDone']), (True, [], False))
    check('no username: sign-in not done', states(run('', 'UNSET'))[0], 'progress')

    # --- the section and its steps
    def named(kind, name):
        return next(d for d in DOCS if d['kind'] == kind and d['metadata']['name'] == name)
    ids = {}
    for suffix, active in (('', ['guide']), ('-collapsed', [])):
        c = named('Collapse', f'dashboard-section-guide{suffix}')
        check(f'section{suffix}: per caller, takes the page filter keys, reads the guide', (c['spec'].get('identityContext'), c['spec']['keyExtras'], c['spec']['apiRef']['name']), (['username'], ['projects', 'source'], 'dashboard-guide'))
        check(f'section{suffix}: starts {"open" if active else "folded"}', c['spec']['widgetData']['defaultActiveKey'], active)
        e = c['spec']['widgetDataTemplate'][0]['expression'].strip()[2:-1]
        check(f'section{suffix}: the menu and the body are its refs', sorted(r['id'] for r in c['spec']['resourcesRefs']['items']), ['dashboard-guide-steps', 'dashboard-menu-guide'])
        ids[suffix] = e
    e = ids['']
    placed = jq(e, run(U, n))[0]
    check('section placed for a tenant, with the progress in the header', [(p['key'], p['label'], p['extra'], p['resourceRefId'], p['extraRefId']) for p in placed],
          [('guide', 'Get started', '6 of 6 steps', 'dashboard-guide-steps', 'dashboard-menu-guide')])
    check('progress counts the checkable steps only', [p['extra'] for p in jq(e, run(U, [ns(U)]))[0]], ['2 of 6 steps'])
    check('no tenant namespace: nothing is drawn at all', jq(e, run(U, 'UNSET'))[0], [])
    check('an unreadable guide: nothing is drawn', jq(e, run(U, 'UNSET', None))[0], [])
    steps = named('Steps', 'dashboard-guide-steps')
    check('steps: per caller, reads the guide', (steps['spec'].get('identityContext'), steps['spec']['apiRef']['name']), (['username'], 'dashboard-guide'))
    se = steps['spec']['widgetDataTemplate'][0]['expression'].strip()[2:-1]
    its = jq(se, run(U, base + [sk(U, 'acme-krateo', 'False', 'Creating', 'creating the helm release')]))[0]
    check('steps: status per state', [i['status'] for i in its], ['finish'] * 5 + ['process', 'wait', 'wait'])
    check('steps: who acts', [i['eyebrow'] for i in its][:2] + [its[4]['eyebrow']], ['Step 1 · You', 'Step 2 · The platform', 'Step 5 · You'])
    check('steps: checked from', 'Checked from: Namespace acme-events labelled krateo.io/tenant' in its[1]['description'], True)
    check('steps: converging is progress, not a failure', 'progress, not a failure' in its[5]['description'], True)
    check('steps: the uncheckable say so and are never drawn done', ["Can't be checked from here" in i['description'] for i in its[6:]], [True, True])
    its = jq(se, run(U, base + [sk(U, 'acme-krateo', 'False', 'InstallFailing', 'helm install failed: timed out')]))[0]
    check('steps: a failure is an error with the platform message as it came', (its[5]['status'], 'InstallFailing: helm install failed: timed out' in its[5]['description']), ('error', True))

    for f in failures:
        print('FAIL', f)
    print(f'test-dashboard-guide: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
