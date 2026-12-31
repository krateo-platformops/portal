#!/usr/bin/env python3
"""The tenant's progress guide (S10 G1), over the chart's OWN jq.

The RESTAction dashboard-guide reads the CMP's onboarding steps and says, per step, whether the object its
doneWhen names is there. This renders helm/dashboard-page and runs the real programs (the guide stage's
filter, the iterator that names the reads, and the final filter), against the ConfigMap the platform generates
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
                               '-s', 'templates/card.dashboard-guide.yaml', '-s', 'templates/steps.dashboard-guide-steps.yaml'],
                              capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
        out = done.stdout
    return [d for d in yaml.safe_load_all(out) if d]


def jq(program, data):
    # The program goes in a file (-f), as the other tests do: a long filter on the command line hits the system's argument limit.
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        p = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True)
    finally:
        os.unlink(path)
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


GROUP = {'kind': 'APIGroup', 'name': 'composition.krateo.io', 'preferredVersion': {'groupVersion': 'composition.krateo.io/v0-3-46', 'version': 'v0-3-46'},
         'versions': [{'groupVersion': 'composition.krateo.io/v0-1-12', 'version': 'v0-1-12'}, {'groupVersion': 'composition.krateo.io/v0-3-46', 'version': 'v0-3-46'}]}
V0112 = {'kind': 'APIResourceList', 'groupVersion': 'composition.krateo.io/v0-1-12', 'resources': [{'name': 'selfservicekrateoes', 'kind': 'SelfserviceKrateo'}, {'name': 'selfservicekrateoes/status', 'kind': 'SelfserviceKrateo'}]}
V0346 = {'kind': 'APIResourceList', 'groupVersion': 'composition.krateo.io/v0-3-46', 'resources': [{'name': 'openstacks', 'kind': 'Openstack'}]}


def reads(user, guide=None, groups='DEFAULT', versions='DEFAULT'):
    """The distinct objects the checks stage would GET, given the discovery answers the earlier stages left."""
    d = {'username': user, 'guide': guide if guide is not None else guide_stage(),
         'groups': GROUP if groups == 'DEFAULT' else groups, 'versions': [V0112, V0346] if versions == 'DEFAULT' else versions}
    return jq(STAGES['checks']['dependsOn']['iterator'], d)[0]


def acc(verb, namespace, allowed=True, resource='selfservicekrateoes'):
    """One answer of an `access` stage (snowplow#1730): {verb, group, resource, namespace, name, allowed}."""
    return {'verb': verb, 'group': 'composition.krateo.io', 'resource': resource, 'namespace': namespace, 'name': '', 'allowed': allowed}


def run(user, checks='UNSET', guide='DEFAULT', access=None, admin=None, **errors):
    """`access`: the stepAccess stage's answer (a list, in iterator order, or one object). `admin`: the admin stage's answer."""
    d = {'username': user, 'guide': guide_stage() if guide == 'DEFAULT' else guide}
    if checks != 'UNSET':
        d['checks'] = checks
    if access is not None:
        d['stepAccess'] = access
    if admin is not None:
        d['admin'] = admin
    d.update(errors)
    return jq(RA['spec']['filter'], d)[0]


def sk(namespace, name, ready=None, reason='', message='', version='v0-1-12'):
    o = {'apiVersion': f'composition.krateo.io/{version}', 'kind': 'SelfserviceKrateo', 'metadata': {'name': name, 'namespace': namespace}}
    if ready is not None:
        o['status'] = {'conditions': [{'type': 'Ready', 'status': ready, 'reason': reason, 'message': message}]}
    return o


def sk_list(*items, version='v0-1-12'):
    return {'apiVersion': f'composition.krateo.io/{version}', 'kind': 'SelfserviceKrateoList', 'items': list(items)}


def states(a):
    return [s['state'] for s in a['steps']]


U = 'tenant-a'
FULL = [acc('get', U), acc('create', U)]
# sign-in is done for a caller who resolved; the manual and child steps are never checkable here.
TAIL = ['uncheckable', 'uncheckable']


def main():
    ids = [s['id'] for s in GUIDE['steps']]

    # --- the floors the access stage needs: the snowplow that evaluates it, and the CRD that declares it (else the field is silently pruned)
    meta = yaml.safe_load(open(os.path.join(REPO, 'helm', 'dashboard-page', 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.1'))['annotations']
    check('the access stage needs snowplow >= 1.12.92 and its CRD (snowplow-crd) >= 1.12.92, with a reason', (meta.get('krateo.io/requires-snowplow'), meta.get('krateo.io/requires-snowplow-crd'), bool(meta.get('krateo.io/requires-snowplow-crd-reason'))),
          ('>= 1.12.92', '>= 1.12.92', True))
    # --- the guide stage projects the steps and nothing it must not
    g = guide_stage()
    check('steps projected', [s['id'] for s in g['steps']], ids)
    check('unreadable guide is null', jq(STAGES['guide']['filter'], {'guide': {'data': {'onboarding.json': 'not json'}}}), [None])
    check('missing key is null', jq(STAGES['guide']['filter'], {'guide': {'data': {}}}), [None])

    # --- what is read: the served version is resolved, never pinned
    r = reads(U)
    check('one read, at the version that serves the resource', sorted((x['group'], x['version'], x['resource'], x['namespace'], x['name']) for x in r),
          [('composition.krateo.io', 'v0-1-12', 'selfservicekrateoes', U, '')])
    check('the preferred version is used when it serves the resource', [x['version'] for x in reads(U, versions=[V0112, {**V0346, 'resources': [{'name': 'selfservicekrateoes'}]}])], ['v0-3-46'])
    check('no version serves it: nothing is read', reads(U, versions=[V0346]), [])
    check('discovery answers in one object, not an array', [x['version'] for x in reads(U, groups=GROUP, versions=V0112)], ['v0-1-12'])
    check('no discovery, no read', reads(U, groups=None, versions=None), [])
    check('no read without a username', reads(''), [])
    check('no read for a username that is not a DNS label', reads('Tenant_A'), [])
    check('the groups to discover are the checkable steps\' own', jq(STAGES['groups']['dependsOn']['iterator'], {'username': U, 'guide': guide_stage()})[0], [{'group': 'composition.krateo.io'}])
    check('no discovery without a username', jq(STAGES['groups']['dependsOn']['iterator'], {'username': '', 'guide': guide_stage()})[0], [])
    check('versions to discover, from the group answer', jq(STAGES['versions']['dependsOn']['iterator'], {'groups': GROUP})[0],
          [{'group': 'composition.krateo.io', 'version': 'v0-1-12'}, {'group': 'composition.krateo.io', 'version': 'v0-3-46'}])
    for name, row, want in (('groups', {'group': 'composition.krateo.io'}, '/apis/composition.krateo.io'),
                            ('versions', {'group': 'composition.krateo.io', 'version': 'v0-1-12'}, '/apis/composition.krateo.io/v0-1-12'),
                            ('checks', {'group': 'composition.krateo.io', 'version': 'v0-1-12', 'resource': 'selfservicekrateoes', 'namespace': U, 'name': ''},
                             '/apis/composition.krateo.io/v0-1-12/namespaces/tenant-a/selfservicekrateoes')):
        check(f'{name}: path', jq(STAGES[name]['path'].strip()[2:-1].strip(), row)[0], want)
    check('every stage keeps going past a failed read', [STAGES[n].get('continueOnError') for n in ('groups', 'versions', 'checks')], [True, True, True])
    check('no path touches the core API (no Secret lives under /apis)', all(STAGES[n]['path'].strip().startswith('${ "/apis/"') for n in ('groups', 'versions', 'checks')), True)

    # --- 0 answers: the stage key is UNSET
    a = run(U)
    check('0 answers', states(a), ['done', 'progress', 'wait', 'wait', 'wait', 'wait'] + TAIL)
    check('0 counts', a['counts'], {'done': 1, 'checkable': 6, 'unread': 0})
    check('0 hasTenant', (a['hasTenant'], a['allDone'], a['failed']), (False, False, False))

    # --- the access steps and the admin gate: snowplow#1730's `access` stage kind (fixtures of its answer until it is released)
    check('stepAccess: one check per access step, <user> filled in, and not before there is a user', (sorted(jq(STAGES['stepAccess']['dependsOn']['iterator'], {'username': U, 'guide': guide_stage()})[0], key=lambda x: x['verb']),
          jq(STAGES['stepAccess']['dependsOn']['iterator'], {'username': '', 'guide': guide_stage()})[0]),
          ([{'verb': 'create', 'group': 'composition.krateo.io', 'resource': 'selfservicekrateoes', 'namespace': U},
            {'verb': 'get', 'group': 'composition.krateo.io', 'resource': 'selfservicekrateoes', 'namespace': U}], []))
    check('stepAccess is an access stage with templated fields, and no path, endpoint or payload', ({k: v for k, v in STAGES['stepAccess']['access'].items()}, [k for k in ('path', 'endpointRef', 'payload', 'verb') if k in STAGES['stepAccess']]),
          ({'verb': '${ .verb }', 'group': '${ .group }', 'resource': '${ .resource }', 'namespace': '${ .namespace }'}, []))
    check('admin: list compositions, anywhere', STAGES['admin']['access'], {'verb': 'list', 'group': 'composition.krateo.io', 'resource': '*', 'namespace': ''})
    a = run(U, access=[acc('get', U)])
    check('get only: tenant-namespace and tenant-reader done, tenant-admin is next', states(a), ['done', 'done', 'done', 'progress', 'wait', 'wait'] + TAIL)
    check('access checked from', [s['checkedFrom'] for s in a['steps']][1:4], ['you may get selfservicekrateoes in tenant-a', 'you may get selfservicekrateoes in tenant-a', 'you may create selfservicekrateoes in tenant-a'])
    check('create only: the namespace step is still next', states(run(U, access=[acc('create', U)]))[1:4], ['progress', 'wait', 'done'])
    check('rights in another namespace are not this tenant\'s', states(run(U, access=[acc('get', 'tenant-b'), acc('create', 'tenant-b')]))[1:4], ['progress', 'wait', 'wait'])
    check('an answer that says not allowed is not done', states(run(U, access=[acc('get', U, allowed=False), acc('create', U, allowed=False)]))[1:4], ['progress', 'wait', 'wait'])
    check('matched by coordinates, whatever the order or the shape', (states(run(U, access=[acc('create', U), acc('get', U)]))[1:4], states(run(U, access=acc('get', U)))[1:4]), (['done', 'done', 'done'], ['done', 'done', 'progress']))
    check('another resource is not the same check', states(run(U, access=[acc('get', U, resource='openstacks'), acc('create', U, resource='openstacks')]))[1:4], ['progress', 'wait', 'wait'])
    check('the stage not answered (not released, or prewarm): the access steps are not done, never ticked', states(run(U))[1:4], ['progress', 'wait', 'wait'])
    # the refinements snowplow's review asked for
    none = json.loads(json.dumps(GUIDE))
    for s in none['steps']:
        if 'access' in s['doneWhen']:
            s['doneWhen'] = {'manual': True}
    ng = guide_stage({'data': {'onboarding.json': json.dumps(none)}})
    check('a guide with no access steps: nothing to ask, nothing ticked, nothing broken', (jq(STAGES['stepAccess']['dependsOn']['iterator'], {'username': U, 'guide': ng})[0], run(U, guide=ng, access=[])['failed']), ([], False))
    check('an empty answer ticks nothing', states(run(U, access=[]))[1:4], ['progress', 'wait', 'wait'])
    check('stepAccess keeps going past a failure and names an errorKey', (STAGES['stepAccess'].get('continueOnError'), STAGES['stepAccess'].get('errorKey')), (True, 'stepAccessError'))
    check('the admin stage is the shared helper\'s (portal.adminAccessStage): the check, and it keeps going past a failure under adminError',
          (STAGES['admin']['access'], STAGES['admin'].get('continueOnError'), STAGES['admin'].get('errorKey')),
          ({'verb': 'list', 'group': 'composition.krateo.io', 'resource': '*', 'namespace': ''}, True, 'adminError'))
    failed = {'stepAccessError': [{'message': 'rbac evaluation failed'}]}
    d = {'username': U, 'guide': guide_stage(), **failed}
    out = jq(RA['spec']['filter'], d)[0]
    check('a failed stepAccess is unknown: the list is absent, no step is ticked, and it is not a "no" either: the steps are unread, not progress', (states(out)[1:4], out['failed']), (['unread'] * 3, False))
    out = jq(RA['spec']['filter'], {**d, 'adminError': [{'message': 'template render error'}]})[0]
    check('a failed admin stage is not-admin: the guide is shown', out['isAdmin'], False)
    check('an erroring admin stage (adminError, no list): the RA still answers, and the caller is not an admin',
          (lambda o: (o['failed'], o['isAdmin']))(jq(RA['spec']['filter'], {'username': U, 'guide': guide_stage(), 'adminError': [{'message': 'rbac evaluation failed'}]})[0]), (False, False))
    check('...and a stored allowed:false is also not-admin, not confused with a failure', run(U, admin=[{**acc('list', '', resource='*'), 'allowed': False}])['isAdmin'], False)
    check('hasTenant once an access step is seen', (run(U, access=[acc('get', U)])['hasTenant'], run(U)['hasTenant']), (True, False))
    check('admin gate: allowed is an admin, not allowed is not, unanswered is not', (run(U, admin=[acc('list', '', resource='*')])['isAdmin'], run(U, admin=[{**acc('list', '', resource='*'), 'allowed': False}])['isAdmin'], run(U)['isAdmin']), (True, False, False))

    # --- 1 answer: a bare object (the request, not Ready yet)
    a = run(U, sk(U, 'krateo-a'))
    check('1 answer', states(a), ['done', 'progress', 'wait', 'wait', 'done', 'wait'] + TAIL)
    check('1 hasTenant', a['hasTenant'], True)

    # --- N answers, in any order, with a List standing for its items
    n = [sk_list(sk(U, 'krateo-a', 'True'))]
    a = run(U, n, access=FULL)
    check('a List stands for its items', states(a), ['done'] * 6 + TAIL)
    check('counts', (a['counts'], a['allDone']), ({'done': 6, 'checkable': 6, 'unread': 0}, True))
    check('checked from', [s['checkedFrom'] for s in a['steps']][4:6], ['SelfserviceKrateo krateo-a in tenant-a', 'SelfserviceKrateo krateo-a, condition Ready is True'])
    check('array of arrays, and several answers in any order', states(run(U, [[sk('tenant-b', 'other')], [sk(U, 'krateo-a', 'True')]], access=FULL))[4:6], ['done', 'done'])

    # --- not this tenant's, and not another version of the same name
    check('another namespace is not done', states(run(U, [sk('tenant-b', 'krateo-a', 'True')], access=FULL))[4:6], ['progress', 'wait'])
    check('the version does not matter: the served one is whichever answered', states(run(U, [sk(U, 'krateo-a', 'True', version='v0-9-9')], access=FULL))[4:6], ['done', 'done'])
    check('another group is not done', states(run(U, [{**sk(U, 'x', 'True'), 'apiVersion': 'other.io/v1'}], access=FULL))[4:6], ['progress', 'wait'])

    # --- step 6, Ready
    a = run(U, sk(U, 'krateo-a', 'False', 'Creating', 'creating the helm release'), access=FULL)
    check('creating', states(a)[4:6], ['done', 'progress'])
    check('creating reason', a['steps'][5]['rf'], {'reason': 'Creating', 'message': 'creating the helm release', 'converging': True})
    a = run(U, sk(U, 'krateo-a', 'False', 'InstallFailing', 'helm install failed: timed out waiting for the condition'), access=FULL)
    check('failing', states(a)[4:6], ['done', 'attention'])
    check('failing message as it came', a['steps'][5]['rf'], {'reason': 'InstallFailing', 'message': 'helm install failed: timed out waiting for the condition', 'converging': False})
    check('failing not allDone', a['allDone'], False)
    check('no Ready condition yet', states(run(U, sk(U, 'krateo-a'), access=FULL))[5], 'progress')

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
    card = named('Card', 'dashboard-guide-card')
    w = card
    check('card: per caller, takes the page filter keys, reads the guide', (w['spec'].get('identityContext'), w['spec']['keyExtras'], w['spec']['apiRef']['name']), (['username'], ['projects', 'source', 'state', 'view'], 'dashboard-guide'))
    check('there is no Flex around the card: the card is `hidden` by itself (a round of the page less)', [d['metadata']['name'] for d in DOCS if d['kind'] == 'Flex'], [])
    check('card: titled; its body is the platform team\'s steps (the platform) or the default four, and the Hide button', (card['spec']['widgetData']['title'], [r['id'] for r in card['spec']['resourcesRefs']['items']]),
          ('Get started', ['dashboard-guide-hide', 'dashboard-guide-heading', 'dashboard-guide-intro', 'dashboard-guide-default-steps', 'dashboard-guide-steps']))
    e = next(t for t in card['spec']['widgetDataTemplate'] if t['forPath'] == 'hidden')['expression'].strip()[2:-1]
    xp = next(t for t in card['spec']['widgetDataTemplate'] if t['forPath'] == 'extraParams')['expression'].strip()[2:-1]
    x = '(' + xp + ') | (.done | tostring) + " of " + (.total | tostring) + " steps"'
    tenant = run(U, [sk_list(sk(U, 'krateo-a', 'True'))], access=FULL)
    check('card drawn for a tenant, with the progress in the card header', (jq(e, tenant)[0], jq(x, tenant)[0]),
          (False, '6 of 6 steps'))
    check('progress counts the checkable steps only (the manual and child steps are not)', jq(x, run(U, sk(U, 'krateo-a'), access=FULL))[0], '5 of 6 steps')
    adm = [acc('list', '', resource='*')]
    erroring = jq(RA['spec']['filter'], {'username': U, 'guide': guide_stage(), 'adminError': [{'message': 'rbac evaluation failed'}]})[0]
    shown = lambda out: jq(e, out)[0] is False
    check('an erroring admin stage still shows the guide', shown(erroring), True)
    check('a platform admin is not shown the guide (frame 6c): the card is hidden', jq(e, run(U, admin=adm))[0], True)
    check('a caller the admin check says is not an admin is', shown(run(U, admin=[{**adm[0], 'allowed': False}])), True)
    newbie = run(U, 'UNSET')
    check('a brand-new tenant sees it, with only sign-in done (the gate is not hasTenant)', (shown(newbie), jq(x, newbie)[0]), (True, '1 of 6 steps'))
    # ONE GUIDE PER PERSON (dashboard first visit): where the platform's guide is not configured or not readable, the DEFAULT FOUR are the guide, so the card is
    # placed; the only silence is a failed composition read, which would otherwise say "no composition yet" over a failed read.
    check('an unreadable platform guide: the default four are the guide', shown(run(U, 'UNSET', None)), True)
    check('a failed composition read: nothing is drawn rather than a false "no composition yet"', jq(e, {'isAdmin': False, 'source': 'default', 'compositionsFailed': True})[0], True)
    steps = named('Steps', 'dashboard-guide-steps')
    check('steps: per caller, reads the guide', (steps['spec'].get('identityContext'), steps['spec']['apiRef']['name']), (['username'], 'dashboard-guide'))
    se = steps['spec']['widgetDataTemplate'][0]['expression'].strip()[2:-1]
    its = jq(se, run(U, sk(U, 'krateo-a', 'False', 'Creating', 'creating the helm release'), access=FULL))[0]
    check('steps: status per state', [i['status'] for i in its], ['finish'] * 5 + ['process', 'wait', 'wait'])
    check('steps: who acts', [(i['who'], i['whoKey']) for i in its][:2] + [(its[4]['who'], its[4]['whoKey'])], [('You', 'app.shared.steps.who-you'), ('The platform', 'app.shared.steps.who-platform'), ('You', 'app.shared.steps.who-you')])
    check('steps: an access step says what it was checked from', ('Checked from: you may get selfservicekrateoes in tenant-a' in its[1]['description'], its[1]['status']), (True, 'finish'))
    check('steps: checked from', 'Checked from: SelfserviceKrateo krateo-a in tenant-a' in its[4]['description'], True)
    check('steps: an in-progress check says what is awaited and what is seen now, never the expected value as a fact', ('waiting for Ready to be True' in its[5]['description'], 'Ready is True' in its[5]['description'], 'Now: not ready (creating)' in its[5]['description']), (True, False, True))
    check('steps: the same as parameters', [its[5]['descriptionParams'][k] for k in ('awaited', 'ctype', 'cstatus')], ['yes', 'Ready', 'True'])
    check('steps: a finished check states what held', ('awaited' in its[4]['descriptionParams'], its[4]['descriptionParams']['awaited']), (True, 'no'))
    check('steps: converging is progress, not a failure', 'progress, not a failure' in its[5]['description'], True)
    pr = lambda i, *ks: [its[i]['descriptionParams'][k] for k in ks]
    check('steps: every description is keyed, with its parts as parameters', set(i['descriptionKey'] for i in its), {'app.dashboard.guide-steps.description-reason'})
    check('steps: an access step names its verb, resource and namespace', (pr(1, 'note', 'from', 'verb', 'resource', 'namespace')), ['checked', 'access', 'get', 'selfservicekrateoes', 'tenant-a'])
    check('steps: an object step names the object', pr(4, 'note', 'from', 'object'), ['checked', 'object', 'SelfserviceKrateo krateo-a in tenant-a'])
    check('steps: a converging reason is a part, not a sentence', pr(5, 'rf', 'reason', 'hasMessage', 'message'), ['converging', 'Creating', 'yes', 'creating the helm release'])
    check('steps: an uncheckable step carries only the parts it has (a manual one no reason, a child one its reason)', [pr(i, 'note', 'whyKind', 'rf') for i in (6, 7)], [['uncheckable', 'none', 'none'], ['uncheckable', 'reason', 'none']])
    # A guide step may name catalog keys for the operator's own wording; the written text stays the fallback.
    kg = json.loads(json.dumps(GUIDE))
    kg['steps'][0].update({'titleKey': 'app.guide.sign-in.title', 'titleParams': {'n': 3, 'who': 'GitHub'}, 'descriptionKey': 'app.guide.sign-in.description', 'descriptionParams': {'provider': 'GitHub'}})
    kg['steps'][6].update({'titleKey': 'app.guide.child-sign-in.title', 'descriptionKey': 'app.guide.child-sign-in.description'})
    kit = jq(se, run(U, sk(U, 'krateo-a', 'False', 'Creating', 'creating the helm release'), guide=guide_stage({'data': {'onboarding.json': json.dumps(kg)}}), access=FULL))[0]
    check('steps: a keyed title passes through, with its params as strings, beside the written title', (kit[0]['title'], kit[0]['titleKey'], kit[0]['titleParams']), ('Sign in', 'app.guide.sign-in.title', {'n': '3', 'who': 'GitHub'}))
    # The operator's own languages: `translations.it` beside the default text. The viewer's catalog picks the parameter (en.json {en}, it.json {it}).
    git = jq(se, run(U, sk(U, 'krateo-a', 'False', 'Creating', 'creating the helm release'), access=FULL))[0]
    check("steps: the platform's own guide carries its Italian on every step, sent beside the written text", [(i['titleParams']['text'] != i['titleParams']['text_it'] and i['descriptionParams']['text'] != i['descriptionParams']['text_it']) for i in git], [True] * 8)
    check("steps: the platform's own child step sends its Italian reason beside the written one", (git[7]['descriptionParams']['why'], git[7]['descriptionParams']['why_it']), ("child cluster; can't be checked from the parent", 'cluster figlio; non si può verificare dal cluster padre'))
    # the platform's guide now ships translations.it on every step; the untranslated cases use a copy without them.
    ng = json.loads(json.dumps(GUIDE))
    for st in ng['steps']: st.pop('translations', None)
    nit = jq(se, run(U, sk(U, 'krateo-a', 'False', 'Creating', 'creating the helm release'), guide=guide_stage({'data': {'onboarding.json': json.dumps(ng)}}), access=FULL))[0]
    check('steps: an unkeyed, untranslated step sends its written title as both (text, text_it)', (nit[1]['titleKey'], nit[1]['titleParams']), ('app.shared.operator-text.localized', {'text': GUIDE['steps'][1]['title'], 'text_it': GUIDE['steps'][1]['title']}))
    check('steps: an untranslated description gives the chart message the written text for both languages', (nit[1]['descriptionParams']['text'], nit[1]['descriptionParams']['text_it']), (GUIDE['steps'][1]['description'],) * 2)
    tg = json.loads(json.dumps(ng))
    tg['steps'][1]['translations'] = {'it': {'title': 'Titolo', 'description': 'Descrizione {con} graffe'}}
    tg['steps'][2]['translations'] = {'it': {'title': 'Solo titolo'}}
    tg['steps'][3]['translations'] = {'fr': {'title': 'Titre'}, 'it': 'not an object'}
    tit = jq(se, run(U, sk(U, 'krateo-a', 'False', 'Creating', 'creating the helm release'), guide=guide_stage({'data': {'onboarding.json': json.dumps(tg)}}), access=FULL))[0]
    check('steps: a translated title is the Italian value, the default stays the English one', (tit[1]['titleParams'], tit[1]['title']), ({'text': GUIDE['steps'][1]['title'], 'text_it': 'Titolo'}, GUIDE['steps'][1]['title']))
    check('steps: a translated description is plain text beside the default, braces and all', (tit[1]['descriptionParams']['text'], tit[1]['descriptionParams']['text_it']), (GUIDE['steps'][1]['description'], 'Descrizione {con} graffe'))
    check('steps: a step with only an Italian title keeps its default description', (tit[2]['titleParams']['text_it'], tit[2]['descriptionParams']['text_it']), ('Solo titolo', GUIDE['steps'][2]['description']))
    # A child step's reason is the operator's own text, in the same contract (translations.it.reason).
    rg = json.loads(json.dumps(ng))
    rg['steps'][7]['translations'] = {'it': {'reason': 'cluster figlio; non si può verificare dal padre'}}
    rit = jq(se, run(U, sk(U, 'krateo-a', 'False', 'Creating', 'creating the helm release'), guide=guide_stage({'data': {'onboarding.json': json.dumps(rg)}}), access=FULL))[0]
    check('steps: a translated reason is sent beside the written one (why, why_it)', (rit[7]['descriptionParams']['why'], rit[7]['descriptionParams']['why_it']), (GUIDE['steps'][7]['doneWhen']['reason'], 'cluster figlio; non si può verificare dal padre'))
    check('steps: with no translated reason the written one is sent for both', (nit[7]['descriptionParams']['why'], nit[7]['descriptionParams']['why_it']), (GUIDE['steps'][7]['doneWhen']['reason'],) * 2)
    check('steps: a step with no reason sends none', (nit[0]['descriptionParams']['why'], nit[0]['descriptionParams']['why_it']), ('', ''))
    check('steps: another language or a malformed translation is ignored', (tit[3]['titleParams'], tit[3]['descriptionParams']['text_it']), ({'text': GUIDE['steps'][3]['title'], 'text_it': GUIDE['steps'][3]['title']}, GUIDE['steps'][3]['description']))
    check('steps: a keyed description is not used yet (the chart sentences share the one description line; it needs the widget\'s second line)', [i['descriptionKey'] for i in kit], ['app.dashboard.guide-steps.description-reason'] * 8)
    check('steps: an unkeyed step keeps the chart message and its written text', (its[1]['descriptionKey'], its[1]['descriptionParams']['text']), ('app.dashboard.guide-steps.description-reason', GUIDE['steps'][1]['description']))
    check('steps: the uncheckable say so and are never drawn done', ["Can't be checked from here" in i['description'] for i in its[6:]], [True, True])
    its = jq(se, run(U, sk(U, 'krateo-a', 'False', 'InstallFailing', 'helm install failed: timed out'), access=FULL))[0]
    check('steps: a failure is an error with the platform message as it came', (its[5]['status'], 'Now: not ready (install failing): helm install failed: timed out' in its[5]['description']), ('error', True))

    # --- A READ THAT FAILED IS NOT A STEP THAT IS NOT DONE (dashboard errorKey list, item 9/10/11): a timeout or an unreachable apiserver leaves the
    # answer unset exactly as a missing object does, and the page used to say "not done". Each case has its really-empty control: a missing object (404)
    # and a forbidden one (403) are accepted as "not done", and a real "not allowed" answer is not a failed read.
    DOWN = [{'kind': 'Status', 'code': 503, 'reason': 'ServiceUnavailable', 'message': 'the server is currently unable to handle the request'}]
    TIMEOUT = ['Get "https://10.0.0.1:443/apis/composition.krateo.io/v0-1-12/namespaces/tenant-a/selfservicekrateoes/krateo-a": context deadline exceeded']
    NF = [{'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'message': 'selfservicekrateoes "krateo-a" not found'}]
    FB = [{'kind': 'Status', 'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}]
    base = run(U, 'UNSET', access=FULL)
    check('read failed: control, nothing read and no error: the parent steps are progress then wait (not unread)', (states(base)[4:6], base['counts']['unread']), (['progress', 'wait'], 0))
    for label, err in (('a 404 (the object is not there)', NF), ('a 403 (forbidden, accepted as not done)', FB)):
        r = run(U, 'UNSET', access=FULL, checksError=err)
        check(f'read failed: control, {label} stays "not done", never unread', (states(r)[4:6], r['counts']['unread']), (['progress', 'wait'], 0))
    for label, err in (('a 503', DOWN), ('a timeout string', TIMEOUT)):
        r = run(U, 'UNSET', access=FULL, checksError=err)
        check(f'read failed: {label} on the checks leaves the two parent steps unread, never progress', (states(r)[4:6], r['counts']['unread'], [x.get('unreadCause') for x in r['steps'][4:6]]), (['unread', 'unread'], 2, ['unreachable', 'unreachable']))
        check(f'read failed: {label}: the access steps that were answered stay done, sign-in too', states(r)[:4], ['done'] * 4)
    for name in ('groupsError', 'versionsError'):
        r = run(U, 'UNSET', access=FULL, **{name: DOWN})
        check(f'read failed: a 503 on {name} (which prepares the checks) is the same', states(r)[4:6], ['unread', 'unread'])
    r = run(U, 'UNSET', access=FULL, groupsError=NF)
    check('read failed: control, a group the platform does not serve (404) is "not done", not unread', states(r)[4:6], ['progress', 'wait'])
    # a step that WAS answered stays done even while another read failed
    r = run(U, sk(U, 'krateo-a', 'True', 'Available'), access=FULL, checksError=DOWN)
    check('read failed: an answered step is done, a failed read elsewhere does not unmake it', states(r)[4:6], ['done', 'done'])
    # the access stage: an error of it is never "not allowed"
    r = run(U, 'UNSET', stepAccessError=DOWN)
    check('read failed: the access stage failing leaves the three access steps unread, not progress', (states(r)[1:4], r['counts']['unread']), (['unread'] * 3, 3))
    r = run(U, 'UNSET', access=[acc('get', U, allowed=False), acc('create', U, allowed=False)])
    check('read failed: control, a real "not allowed" answer is progress, not unread', (states(r)[1:4], r['counts']['unread']), (['progress', 'wait', 'wait'], 0))
    se2 = named('Steps', 'dashboard-guide-steps')['spec']['widgetDataTemplate'][0]['expression'].strip()[2:-1]
    ux = jq(se2, run(U, 'UNSET', access=FULL, checksError=DOWN))[0]
    check('read failed: the Steps item for an unread step is waiting, says it could not be checked, and has its OWN key with the cause (description-reason is released: its parameters must not change)', (ux[4]['status'], ux[4]['descriptionKey'], ux[4]['descriptionParams']['cause'], sorted(ux[4]['descriptionParams']), 'Could not be checked' in ux[4]['description'], 'Checked from' in ux[4]['description']), ('wait', 'app.dashboard.guide-steps.description-unread', 'unreachable', ['cause', 'text', 'text_it'], True, False))
    RELEASED = ['awaited', 'cstatus', 'ctype', 'from', 'hasLabel', 'hasMessage', 'label', 'message', 'name', 'namespace', 'note', 'object', 'reason', 'resource', 'rf', 'text', 'text_it', 'verb', 'why', 'whyKind', 'why_it']
    check('description-reason keeps exactly the parameters it was released with (a new one breaks charts of an older frontend)', [sorted(i['descriptionParams']) for i in jq(se2, base)[0] if i['descriptionKey'] == 'app.dashboard.guide-steps.description-reason'][:1], [RELEASED])
    check('read failed: control, the Steps item of a step that is just not done keeps description-reason and says where it was checked', (jq(se2, base)[0][4]['descriptionKey'], jq(se2, base)[0][4]['descriptionParams']['note'], jq(se2, base)[0][4]['status']), ('app.dashboard.guide-steps.description-reason', 'checked', 'process'))

    # A STEP'S OWN BUTTON (`link`): under a step that is not done, a path of this portal only
    def linked(**link):
        g = json.loads(json.dumps(GUIDE))
        g['steps'][1]['link'] = link
        g['steps'][0]['link'] = {'to': '/dashboard', 'label': 'Home'}
        it = jq(se2, run('anna', guide=guide_stage({'data': {'onboarding.json': json.dumps(g)}})))[0]
        return it[0].get('link'), it[1].get('link')
    check('a step says where to do it, until it is done (the sign-in step is done, so it has no button)', linked(to='/blueprints?q=<user>', label='Browse'),
          (None, {'label': 'Browse', 'labelKey': 'app.shared.operator-text.localized', 'labelParams': {'text': 'Browse', 'text_it': 'Browse'}, 'navigateTo': '/blueprints?q=anna'}))
    check('an address outside the portal, or no words, is no button', [linked(to=x, label='L')[1] for x in ('https://x.example', '//x.example', 'blueprints', '/a b')] + [linked(to='/blueprints')[1]], [None] * 5)

    for f in failures:
        print('FAIL', f)
    print(f'test-dashboard-guide: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
