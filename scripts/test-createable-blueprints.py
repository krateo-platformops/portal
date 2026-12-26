#!/usr/bin/env python3
"""The blueprints a caller can create a composition from (P4), over the chart's OWN jq.

The RESTAction createable-blueprints (chart dashboard-page) answers, AS THE CALLER, which blueprints the person may
create a composition from, plus the two empty states. This renders the chart and runs the real programs (each stage's
filter, the two access iterators and the final filter) over fixtures, with a small stand-in for the three things
snowplow does that jq cannot: the userAccessFilter on the namespaces read, the `access` stage answers, and the order of
the stages. The stand-in is a table of RBAC grants per caller: (resource, namespace) pairs, namespace "" meaning
cluster scope, as snowplow's access stage reads it.

WHAT IT PINS, because each is a way the grid could lie:
  - A platform admin (cluster-scope create) sees every blueprint with a generated kind, and is answered by the
    cluster-scope check alone: no per-namespace check is asked for them.
  - A basic user sees ONLY the blueprints whose kind they may create in some namespace, each with a namespace where
    they may; the blueprint's own namespace is preferred when allowed, else the first allowed one.
  - A blueprint the caller can see (list) but not create is excluded; one with no generated kind yet is never offered
    and is counted as `pending`.
  - `none` is true only when the blueprint list was READ and is empty; a failed read is `readFailed`, never `none`.
  - `noNamespace` is true when blueprints are visible and the caller may create none of them anywhere.
  - description comes from the catalog index when present, is omitted when absent (never invented), and a catalog that
    could not be read leaves every description off.
  - Every question asked of the access stage is `create` on composition.krateo.io, and the per-namespace questions
    are only the kinds the cluster-scope check did not answer, over the namespaces the caller can create in.

WHAT THIS CANNOT TEST: that snowplow evaluates the access stage and the userAccessFilter as the table says (that is
snowplow's contract: access_stage.go, refilter.go), and what the apiserver's RBAC holds for a real person.
The same checks run over the picker's copy (chart compositions-page, which also narrows by ?pick=) with CREATEABLE_CHART=compositions-page: the
dashboard-only parts (the layout stage, guideHidden, the `?from=` href) are skipped there.
Usage: test-createable-blueprints.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=(), valued=())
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
JQ = os.environ.get('JQ', 'jq')
CHART = os.environ.get('CREATEABLE_CHART', 'dashboard-page')
DASH = CHART == 'dashboard-page'
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, CHART)
        shutil.copytree(os.path.join(REPO, 'helm', CHART), dst)
        chart = os.path.join(dst, 'Chart.yaml')
        text = open(chart).read().replace('CHART_VERSION', '0.0.1')
        open(chart, 'w').write(text)
        done = subprocess.run(['helm', 'template', CHART, dst, '-s',
                               'templates/restaction.createable-blueprints.yaml'], capture_output=True, text=True)
        if done.returncode != 0:
            return None, done.stderr.strip()[:500]
    return [d for d in yaml.safe_load_all(done.stdout) if d], ''


def jq(program, data):
    p = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    return [json.loads(line) for line in p.stdout.splitlines() if line.strip()]


DOCS, ERR = render()
if not DOCS:
    print(f'[FAIL] the createable-blueprints RESTAction is not in the chart: {ERR.splitlines()[-1] if ERR else "no output"}')
    sys.exit(1)
RA = next(d for d in DOCS if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'createable-blueprints')
STAGES = {s['name']: s for s in RA['spec']['api']}
ORDER = [s['name'] for s in RA['spec']['api']]
check('stage order', ORDER, (['catalog', 'layoutCm'] if DASH else ['catalog']) + ['compdefs', 'namespaces', 'clusterAccess', 'nsAccess'] + ([] if DASH else ['mayList']))
for n in ('clusterAccess', 'nsAccess'):
    a = STAGES[n]['access']
    check(f'{n} asks create on composition.krateo.io', [a['verb'], a['group']], ['create', 'composition.krateo.io'])
    check(f'{n} never reads the apiserver', [k for k in ('path', 'endpointRef', 'userAccessFilter') if k in STAGES[n]], [])
check('no stage uses an endpointRef for the permission decision', [n for n in ORDER if n != 'catalog' and 'endpointRef' in STAGES[n]], [])
check('namespaces read is an OR over the generated kinds', STAGES['namespaces']['userAccessFilter']['verb'], 'create')

POSTFILTER = STAGES['catalog']['filter']


def cd(name, resource='', ns='blueprints', repo=None, url='https://charts.example/', version='1.0.0'):
    status = {'kind': name.title().replace('-', ''), 'resource': resource} if resource else {}
    return {'metadata': {'name': name, 'namespace': ns},
            'spec': {'chart': {'repo': name if repo is None else repo, 'url': url, 'version': version}}, 'status': status}


def run(cds, namespaces, grants, catalog=None, compdefs_error=False, catalog_error=False, layout=None, access_error=None, may_list=None):
    """Plays the stages in order. grants: set of (resource, namespace); namespace '' is cluster scope."""
    asked = []
    dict_ = {}
    if compdefs_error:
        dict_['compdefsError'] = {'message': 'forbidden'}
    else:
        dict_['compdefs'] = jq(STAGES['compdefs']['filter'], {'compdefs': {'items': cds}})[0]
    if catalog is not None and not catalog_error:
        cm = {'catalog': {'data': {'blueprints-index.json': json.dumps({'entries': catalog})}}}
        # the configmap branch of the catalog step: fromjson, re-wrapped under the step name, then the post filter
        step = POSTFILTER
        dict_['catalog'] = jq(step, cm)[0]
    elif catalog_error:
        dict_['catalogError'] = {'message': 'not found'}
    if layout is not None:
        dict_['layoutCm'] = layout
    kinds = sorted({c['resource'] for c in dict_.get('compdefs', []) if c['resource']})
    can_create_in = lambda ns: any((k, ns) in grants or (k, '') in grants for k in kinds)
    dict_['namespaces'] = [n for n in namespaces if can_create_in(n)]

    def answer(stage, rows):
        out = []
        for r in rows:
            asked.append((stage, r['resource'], r.get('namespace', '')))
            ns = r.get('namespace', '')
            out.append({'verb': 'create', 'group': 'composition.krateo.io', 'resource': r['resource'], 'namespace': ns,
                        'name': '', 'allowed': (r['resource'], ns) in grants if ns == '' else ((r['resource'], ns) in grants or (r['resource'], '') in grants)})
        return out

    err = {'message': 'rbac evaluation failed'}
    if access_error == 'namespaces':
        dict_['namespacesError'] = [err]
        dict_['namespaces'] = []
    # access_error: 'cluster' / 'ns' / 'both' / 'namespaces': that stage FAILED (an errorKey entry and no answer: snowplow's access stage never answers "no" with an error)
    it = jq(STAGES['clusterAccess']['dependsOn']['iterator'], dict_)[0]
    if access_error in ('cluster', 'both'):
        dict_['clusterAccessError'] = [err]
    else:
        dict_['clusterAccess'] = answer('clusterAccess', it)
    it = jq(STAGES['nsAccess']['dependsOn']['iterator'], dict_)[0]
    if access_error in ('ns', 'both'):
        dict_['nsAccessError'] = [err]
    else:
        dict_['nsAccess'] = answer('nsAccess', it)
    # may_list: the caller's own review of `list` on blueprints in the release namespace ('allowed' / 'denied' / 'failed'); None = the stage is not in this chart's RESTAction
    if may_list in ('allowed', 'denied'):
        dict_['mayList'] = [{'verb': 'list', 'group': 'core.krateo.io', 'resource': 'compositiondefinitions', 'namespace': 'krateo-system', 'name': '', 'allowed': may_list == 'allowed'}]
    elif may_list == 'failed':
        dict_['mayListError'] = [err]
    return jq(RA['spec']['filter'], dict_)[0], asked


BASE = 'https://charts.example'
CATALOG = {'web': [{'description': 'A web app on a managed runtime', 'urls': [BASE + '/web-1.0.0.tgz']}],
           'db': [{'description': 'A database', 'urls': [BASE + '/db-1.0.0.tgz']}],
           'nodesc': [{'name': 'nodesc', 'urls': [BASE + '/nodesc-1.0.0.tgz']}]}
CDS = [cd('web', 'webs'), cd('db', 'dbs'), cd('queue', 'queues'), cd('nodesc', 'nodescs'), cd('fresh', '')]
NSS = ['team-a', 'team-b', 'blueprints', 'kube-system']
ALL_KINDS = {'webs', 'dbs', 'queues', 'nodescs'}

# admin: cluster-scope create on every kind
res, asked = run(CDS, NSS, {(k, '') for k in ALL_KINDS}, CATALOG)
check('admin sees every blueprint with a kind', [b['name'] for b in res['blueprints']], ['db', 'nodesc', 'queue', 'web'])
check('admin is answered at cluster scope only', sorted({a[0] for a in asked}), ['clusterAccess'])
check('admin: own namespace preferred', {b['name']: b['createNs'] for b in res['blueprints']}, {'db': 'blueprints', 'nodesc': 'blueprints', 'queue': 'blueprints', 'web': 'blueprints'})
check('admin: pending counts the kindless one', res['pending'], 1)
check('admin flags', [res['none'], res['noNamespace'], res['readFailed']], [False, False, False])
check('admin: href is the create route', res['blueprints'][3]['createHref'], '/blueprints/blueprints/web/new' + ('?from=%2Fdashboard' if DASH else ''))
check('admin: shape', sorted(res['blueprints'][3]), ['createHref', 'createNs', 'description', 'kind', 'name', 'ns', 'version'])

# basic user: may create webs in team-a and dbs in team-b; sees queue but may not create it
res, asked = run(CDS, NSS, {('webs', 'team-a'), ('dbs', 'team-b')}, CATALOG)
check('basic sees only createable', [(b['name'], b['createNs']) for b in res['blueprints']], [('db', 'team-b'), ('web', 'team-a')])
check('basic: visible-not-createable excluded', 'queue' in [b['name'] for b in res['blueprints']], False)
check('basic: no cluster grants, so namespace checks asked', 'nsAccess' in {a[0] for a in asked}, True)
check('basic: namespace checks only over their namespaces', sorted({a[2] for a in asked if a[0] == 'nsAccess'}), ['team-a', 'team-b'])
check('basic flags', [res['none'], res['noNamespace']], [False, False])

# a kind allowed in the blueprint's own namespace uses it
res, _ = run(CDS, NSS, {('webs', 'team-a'), ('webs', 'blueprints')}, CATALOG)
check('own namespace preferred when allowed', res['blueprints'][0]['createNs'], 'blueprints')

# noNamespace: blueprints visible, nothing creatable anywhere
res, asked = run(CDS, NSS, set(), CATALOG)
check('noNamespace: nothing offered', res['blueprints'], [])
check('noNamespace: flags', [res['none'], res['noNamespace'], res['readFailed']], [False, True, False])
check('noNamespace: no per-namespace question when there is no namespace', [a for a in asked if a[0] == 'nsAccess'], [])

# none: the list was read and is empty
res, _ = run([], NSS, set(), CATALOG)
check('none: flags', [res['none'], res['noNamespace'], res['readFailed'], res['blueprints']], [True, False, False, []])

# an EMPTY list is not always "none" (the compdefs read is a userAccessFilter stage: a person who may list no blueprint gets 200 and an empty list, no error)
if not DASH:
    check('mayList asks list on compositiondefinitions in the release namespace (the default one under helm template), as the caller (an access stage)', [STAGES['mayList']['access']['verb'], STAGES['mayList']['access']['group'], STAGES['mayList']['access']['resource'], STAGES['mayList']['access']['namespace'], 'path' in STAGES['mayList']], ['list', 'core.krateo.io', 'compositiondefinitions', 'default', False])
    res, _ = run([], NSS, set(), CATALOG, may_list='denied')
    check('empty list + a clear no on list: denied, not none, not a failed read', [res['denied'], res['none'], res['readFailed'], res['noNamespace'], res['blueprints']], [True, False, False, False, []])
    res, _ = run([], NSS, set(), CATALOG, may_list='allowed')
    check('control: empty list + may list (nothing installed): none, not denied', [res['denied'], res['none']], [False, True])
    res, _ = run([], NSS, set(), CATALOG, may_list='failed')
    check('control: empty list + the review itself failed: not known, so none as before and nothing claimed', [res['denied'], res['none']], [False, True])
    res, _ = run(CDS, NSS, {('webs', 'team-a')}, CATALOG, may_list='denied')
    check('control: blueprints visible through a grant in another namespace, the release-namespace review says no: offered, not denied', ([b['name'] for b in res['blueprints']], res['denied'], res['none']), (['web'], False, False))
    res, _ = run([], NSS, set(), CATALOG, compdefs_error=True, may_list='denied')
    check('control: a failed list read stays readFailed whatever the review says', [res['readFailed'], res['denied'], res['none']], [True, False, False])

# a failed read is not "none"
res, _ = run([], NSS, set(), CATALOG, compdefs_error=True)
check('failed read: flags', [res['none'], res['noNamespace'], res['readFailed']], [False, False, True])

# AN ACCESS READ THAT FAILED IS NOT "NO ACCESS" (errorKey list, items 7 and 8): the page said "you can create in no namespace" over an answer that never came.
# Each failed case has its really-empty control above (noNamespace: the checks answered "no" -> noNamespace true, readFailed false).
res, _ = run(CDS, NSS, {(k, '') for k in ALL_KINDS}, CATALOG, access_error='both')
check('failed clusterAccess and nsAccess (an admin): nothing is offered, and the page says it could not read, not "nowhere to create"', (res['blueprints'], res['readFailed'], res['noNamespace'], res['none']), ([], True, False, False))
res, _ = run(CDS, NSS, {('webs', 'team-a')}, CATALOG, access_error='ns')
check('failed nsAccess (a namespace user): same', (res['blueprints'], res['readFailed'], res['noNamespace'], res['none']), ([], True, False, False))
res, _ = run(CDS, NSS, {('webs', 'team-a')}, CATALOG, access_error='namespaces')
check('failed namespaces list: same', (res['blueprints'], res['readFailed'], res['noNamespace'], res['none']), ([], True, False, False))
res, _ = run(CDS, NSS, {('webs', 'team-a')}, CATALOG)
check('control: the same user with every read answered is offered the blueprint and nothing is failed', ([b['name'] for b in res['blueprints']], res['readFailed'], res['noNamespace']), (['web'], False, False))
res, _ = run(CDS, NSS, {(k, '') for k in ALL_KINDS}, CATALOG, access_error='cluster')
check('control: a clusterAccess failure alone is covered by the per-namespace checks: the list is still offered and nothing is claimed', ([b['name'] for b in res['blueprints']], res['readFailed'], res['noNamespace']), (['db', 'nodesc', 'queue', 'web'], False, False))
res, _ = run(CDS, NSS, {(k, '') for k in ALL_KINDS}, CATALOG, access_error='ns')
check('a nsAccess failure that did not matter (an admin is answered at cluster scope) hides nothing: the list is still offered', ([b['name'] for b in res['blueprints']], res['readFailed']), (['db', 'nodesc', 'queue', 'web'], False))

# only kindless blueprints: nothing to offer, and not "nowhere to create"
res, _ = run([cd('fresh', '')], NSS, set(), CATALOG)
check('only pending: flags', [res['none'], res['noNamespace'], res['pending']], [False, False, 1])

# description present / absent / catalog unreadable
res, _ = run(CDS, NSS, {(k, '') for k in ALL_KINDS}, CATALOG)
by = {b['name']: b for b in res['blueprints']}
check('description present', by['web'].get('description'), 'A web app on a managed runtime')
check('description absent (entry without one)', 'description' in by['nodesc'], False)
check('description absent (not in the catalog)', 'description' in by['queue'], False)
res, _ = run(CDS, NSS, {(k, '') for k in ALL_KINDS}, CATALOG, catalog_error=True)
check('catalog unreadable: blueprints still listed', len(res['blueprints']), 4)
check('catalog unreadable: no description invented', [b for b in res['blueprints'] if 'description' in b], [])

# the catalog name is the chart: an oci url's last segment, tag dropped
res, _ = run([cd('shop', 'shops', repo='', url='oci://ghcr.io/org/charts/web:1.2.3')], NSS, {('shops', '')}, CATALOG)
check('oci chart name joins the catalog', res['blueprints'][0].get('description'), 'A web app on a managed runtime')

# same name, different repo: no description borrowed
res, _ = run([cd('web', 'webs', url='https://other.example/')], NSS, {('webs', '')}, CATALOG)
check('same name, different repo: no description', 'description' in res['blueprints'][0], False)
res, _ = run([cd('web', 'webs', url='https://charts.example')], NSS, {('webs', '')}, CATALOG)
check('same name, same repo (trailing slash ignored): description', res['blueprints'][0].get('description'), 'A web app on a managed runtime')

# sorted by name whatever the order read
res, _ = run(list(reversed(CDS)), NSS, {(k, '') for k in ALL_KINDS}, CATALOG)
check('sorted by name', [b['name'] for b in res['blueprints']], ['db', 'nodesc', 'queue', 'web'])

# the guide: hidden only when the caller's own layout says so (the first-visit body decides with it)
def lay(sections=None, raw=None, name='dashboard-x'):
    doc = raw if raw is not None else json.dumps({'version': 1, 'sections': sections})
    return {'metadata': {'name': name}, 'data': {'layout.json': doc}}
ADMIN = {(k, '') for k in ALL_KINDS}
for label, kw, want in (() if not DASH else (('no layout read: not hidden', {}, False),
                        ('a layout with the guide hidden: hidden', {'layout': lay([{'id': 'guide', 'visible': False}])}, True),
                        ('a layout with the guide visible: not hidden', {'layout': lay([{'id': 'guide', 'visible': True}])}, False),
                        ('a layout that says nothing of the guide: not hidden', {'layout': lay([{'id': 'stats', 'visible': False}])}, False),
                        ('an unreadable layout document: not hidden', {'layout': lay(raw='{not json')}, False),
                        ('a layout object without a name (not a real read): not hidden', {'layout': lay([{'id': 'guide', 'visible': False}], name='')}, False))):
    res, _ = run(CDS, NSS, ADMIN, CATALOG, **kw)
    check(f'guideHidden: {label}', res['guideHidden'], want)

if failures:
    for f in failures:
        print('[FAIL]', f)
    print(f'{len(failures)} check(s) failed')
    sys.exit(len(failures))
print('[PASS] createable-blueprints: admin, basic user, visible-not-createable, none, noNamespace, readFailed, descriptions')
