#!/usr/bin/env python3
"""A link into a composition's page names the composition's kind, and the page loads exactly that composition.

The route is /compositions/{namespace}/{name}: it carries neither group nor kind, and two compositions of
different kinds may share both (a SelfserviceKrateo `redi` and the Vcluster `redi` it manages). Before, the
page showed the outermost one whatever the link meant, so the Vcluster's own page could not be reached.

A link now carries `?apiVersion=<group/version>&kind=<Kind>` (URL-encoded); the query params reach the
RESTActions as extras. This runs the chart's own jq over:

  1. every widget under the detail page declares the two keys in keyExtras (else snowplow never caches it);
  2. the page's RESTActions (resources, detail, edit definition, events) pick the composition the extras name,
     fall back to the outermost one when they are absent (old links and bookmarks), and pick NONE for a kind that
     matches no composition (the page's not-found state, never another composition of that name);
  3. the links that open a composition's page carry its kind: a composition child's row, the list's cards and
     table, the overview's longest list, and the other pages that link to one.

CHART_DIR (compositions-page) and PORTAL_DIR (portal) override the charts, so a control runs the same cases over
origin/main's.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.environ.get('CHART_DIR', os.path.join(REPO, 'helm', 'compositions-page'))
JQ = os.environ.get('JQ', 'jq')

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def render(chart, values=('namespace=krateo-compositions',)):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        args = ['helm', 'template', 'c', copy]
        for v in values:
            args += ['--set', v]
        proc = subprocess.run(args, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, name, kind=None):
    for d in docs:
        if d.get('metadata', {}).get('name') == name and (kind is None or d.get('kind') == kind):
            return d
    raise AssertionError(f'{name} not in the rendered chart')


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


docs = render(CHART)
OUTER = ('composition.krateo.io/v0-1-0', 'SelfserviceKrateo')
INNER = ('composition.krateo.io/v0-2-0', 'Vcluster')
Q_INNER = {'apiVersion': INNER[0], 'kind': INNER[1]}
BOGUS = {'apiVersion': INNER[0], 'kind': 'NoSuchKind'}

# ---------------------------------------------------------------------------------------------
# 1. keyExtras: every widget reachable from the detail page declares apiVersion and kind.
by_ref = {(d['metadata']['name']): d for d in docs if d.get('apiVersion', '').startswith('widgets.templates.krateo.io')}
seen, todo = set(), ['page-composition-detail']
while todo:
    n = todo.pop()
    if n in seen or n not in by_ref:
        continue
    seen.add(n)
    for ref in (by_ref[n].get('spec', {}).get('resourcesRefs') or {}).get('items') or []:
        if str(ref.get('apiVersion', '')).startswith('widgets.templates.krateo.io') and isinstance(ref.get('name'), str):
            todo.append(ref['name'])
check('the detail page widget tree was walked', len(seen) > 20, True)
lacking = sorted(n for n in seen if not {'name', 'namespace', 'apiVersion', 'kind'} <= set(by_ref[n]['spec'].get('keyExtras') or []))
check('every widget under the detail page declares keyExtras name, namespace, apiVersion and kind', lacking, [])

# ---------------------------------------------------------------------------------------------
# 2a. composition-resources: the rows of the composition the extras name.
res = named(docs, 'composition-resources', 'RESTAction')['spec']
final = res['filter']
stages = {s['name']: s for s in res['api']}


def child(name, kind, grp, ver='v1', comp='redi', capi='', ckind=''):
    path = f'/api/{ver}/namespaces/ns/{kind}/{name}' if grp == 'core' else f'/apis/{grp}/{ver}/namespaces/ns/{kind}/{name}'
    return {'_cn': comp, '_cns': 'ns', '_capi': capi, '_ckind': ckind, '_rns': 'ns', '_name': name, '_kind': kind, '_grp': grp,
            '_ver': ver, '_getpath': path, '_wh': True, '_whMsg': '', '_conds': [],
            '_gvpath': '' if grp == 'core' else f'/apis/{grp}/{ver}'}


def live(name, kind, api, **more):
    return {'rname': name, 'rns': 'ns', 'rkind': kind, 'rapi': api, 'conditions': [], 'phase': '', **more}


outer_rows = [child('redi', 'vclusters', 'composition.krateo.io', 'v0-2-0', capi=OUTER[0], ckind=OUTER[1]),
              child('redi-cm', 'configmaps', 'core', capi=OUTER[0], ckind=OUTER[1])]
inner_rows = [child('redi', 'deployments', 'apps', capi=INNER[0], ckind=INNER[1]),
              child('redi-svc', 'services', 'core', capi=INNER[0], ckind=INNER[1])]
FETCHED = [live('redi', 'Vcluster', INNER[0], conditions=[{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]),
           live('redi-cm', 'ConfigMap', 'v1'), live('redi', 'Deployment', 'apps/v1', counts={'replicas': 1, 'readyReplicas': 1}),
           live('redi-svc', 'Service', 'v1')]
base = {'found': inner_rows + outer_rows, 'resources': FETCHED, 'name': 'redi', 'namespace': 'ns',
        'apiresources': [{'group': 'composition.krateo.io', 'kind': 'Vcluster', 'plural': 'vclusters'}]}


def rows_of(extra):
    out = jq(final, {**base, **extra})
    return sorted((r['kind'], r['name']) for r in out['resources']), out


# The nested Vcluster's row, in the SelfserviceKrateo's page, links to the Vcluster's page WITH its kind.
_, out = rows_of({})
link = {r['name']: r['navHref'] for r in out['resources']}
check('the nested Vcluster row links with its apiVersion and kind (URL-encoded)', link.get('redi'),
      '/compositions/ns/redi?apiVersion=composition.krateo.io%2Fv0-2-0&kind=Vcluster')
# A child whose kind cannot be told still links as before; a non-composition child is untouched.
_, out = rows_of({'resources': [r for r in FETCHED if r['rname'] != 'redi' or r['rkind'] != 'Vcluster'], 'apiresources': []})
check('a composition child of unknown kind links without a query',
      {r['name']: r['navHref'] for r in out['resources']}.get('redi'), '/compositions/ns/redi')
check('a native child still links to /resources', link.get('redi-cm'), '/resources/ns/core/v1/configmaps/redi-cm')

got, _ = rows_of({})
check('no extras: the outermost composition (the SelfserviceKrateo)', got, [('ConfigMap', 'redi-cm'), ('Vcluster', 'redi')])
got, _ = rows_of(Q_INNER)
check('kind extras: the nested Vcluster composition', got, [('Deployment', 'redi'), ('Service', 'redi-svc')])
got, _ = rows_of({'apiVersion': OUTER[0], 'kind': OUTER[1]})
check('kind extras naming the outer one: the outer composition', got, [('ConfigMap', 'redi-cm'), ('Vcluster', 'redi')])
got, out = rows_of(BOGUS)
check('a kind that matches no composition: no rows (not-found), never another composition', (got, out['total']), ([], 0))
got, _ = rows_of({'apiVersion': INNER[0]})
check('only one of the two extras: the outermost, as without them', got, [('ConfigMap', 'redi-cm'), ('Vcluster', 'redi')])
for step, key in (('resources', 'nm'), ('apiresources', 'g')):
    it = stages[step]['dependsOn']['iterator']
    inp = {'name': 'redi', 'namespace': 'ns', 'found': inner_rows + outer_rows}
    n_no = len(jq(it, inp))
    n_inner = jq(it, {**inp, **Q_INNER})
    n_bogus = jq(it, {**inp, **BOGUS})
    check(f'{step}: a bogus kind fetches nothing', n_bogus, [])
    check(f'{step}: kind extras fetch only the Vcluster composition\'s children',
          (len(n_inner) > 0, (sorted(t[key] for t in n_inner) if step == 'resources' else None)),
          (True, ['redi', 'redi-svc'] if step == 'resources' else None))

# ---------------------------------------------------------------------------------------------
# 2b. composition-detail, composition-editdef, composition-events: the one composition, from the objects.
UIDS = {'Vcluster': '11111111-1111-4111-8111-111111111111', 'SelfserviceKrateo': '22222222-2222-4222-8222-222222222222'}


def item(av, kind, managed=()):
    return {'apiVersion': av, 'kind': kind, 'metadata': {'name': 'redi', 'namespace': 'ns', 'uid': UIDS[kind],
            'labels': {'krateo.io/composition-id': UIDS[kind]}},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}], 'managed': [{'path': p} for p in managed]}}


# The SelfserviceKrateo manages the Vcluster of the same name; the Vcluster is listed FIRST.
ITEMS = [item(INNER[0], INNER[1], ['/api/v1/namespaces/ns/configmaps/x']),
         item(OUTER[0], OUTER[1], ['/apis/composition.krateo.io/v0-2-0/namespaces/ns/vclusters/redi'])]
CRDS = [{'plural': 'vclusters', 'version': 'v0-2-0', 'kind': 'Vcluster', 'group': 'composition.krateo.io', 'cdName': 'a', 'cdNamespace': 'ns'},
        {'plural': 'selfservicekrateos', 'version': 'v0-1-0', 'kind': 'SelfserviceKrateo', 'group': 'composition.krateo.io', 'cdName': 'b', 'cdNamespace': 'ns'}]

det = named(docs, 'composition-detail', 'RESTAction')['spec']


def detail(extra):
    # mayGet: the access stage's answer (the caller may list the kinds searched), which `gone` needs: nothing found is gone only for a caller who may read it
    out = jq(det['filter'], {'crds': CRDS, 'found': ITEMS, 'name': 'redi', 'namespace': 'ns', 'mayGet': [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': 'x', 'namespace': 'ns', 'allowed': True}], **extra})
    return out['detail'].get('kind'), out['gone']


check('detail, no extras: the outermost (SelfserviceKrateo), whichever is listed first', detail({}), (OUTER[1], False))
check('detail, kind extras: the nested Vcluster', detail(Q_INNER), (INNER[1], False))
check('detail, a kind that matches none: gone, not another composition', detail(BOGUS), (None, True))
# NO ANSWER from the access stage (an older snowplow, a failed stage): only a clear no locks anything. The composition that IS there still resolves and nothing
# claims it is gone; one that is not found says "doesn't exist, or you can't read it" (not known), never "gone".
def detail_no_answer(extra):
    out = jq(det['filter'], {'crds': CRDS, 'found': ITEMS, 'name': 'redi', 'namespace': 'ns', **extra})
    return out['detail'].get('kind'), out['gone'], out['unreadable'], out['notKnown']


check('detail, no access answer: the composition that is there still resolves, not gone', detail_no_answer(Q_INNER), (INNER[1], False, False, False))
check('detail, no access answer, a kind that matches none: not known, never gone', detail_no_answer(BOGUS), (None, False, False, True))
out = jq(det['filter'], {'crds': CRDS, 'found': ITEMS, 'name': 'redi', 'namespace': 'ns', **Q_INNER})
check('detail: the diagnose link carries apiVersion and kind', out['diagnoseHref'].startswith('/compositions/ns/redi?apiVersion=composition.krateo.io%2Fv0-2-0&kind=Vcluster&ask='), True)

ed = named(docs, 'composition-editdef', 'RESTAction')['spec']
ed_steps = {s['name']: s for s in ed['api']}


def editdef_kind(extra):
    inp = {'crds': CRDS, 'found': ITEMS, 'name': 'redi', 'namespace': 'ns', **extra}
    return ([c['kind'] for c in jq(ed_steps['jsonschema']['dependsOn']['iterator'], inp)],
            jq(ed['filter'], {**inp, 'jsonschema': None}).get('apiVersion', ''))


try:
    check('editdef, no extras: the outermost composition\'s CRD', editdef_kind({})[0], [OUTER[1]])
    check('editdef, kind extras: the nested Vcluster\'s CRD', editdef_kind(Q_INNER)[0], [INNER[1]])
    check('editdef, a kind that matches none: no CRD', editdef_kind(BOGUS)[0], [])
except AssertionError as e:
    failures.append(f'editdef: {e}')

ev = named(docs, 'composition-events', 'RESTAction')['spec']
ev_steps = {s['name']: s for s in ev['api']}
ev_found = lambda extra: jq(ev_steps['found']['filter'], {'found': {'items': ITEMS}, 'extras': {'name': 'redi', 'namespace': 'ns', **extra}})
check('events: the found step names each composition\'s apiVersion and kind', sorted(f.get('kind') or '' for f in ev_found({})), sorted([INNER[1], OUTER[1]]))
projected = ev_found({})


def event_uid(extra):
    out = jq(ev_steps['getEvents']['dependsOn']['iterator'], {'found': projected, 'name': 'redi', 'namespace': 'ns', **extra})
    return [o['uid'] for o in out]


check('events, no extras: the outermost composition\'s uid', event_uid({}), [UIDS[OUTER[1]]])
check('events, kind extras: the nested Vcluster\'s uid', event_uid(Q_INNER), [UIDS[INNER[1]]])
check('events, a kind that matches none: no events call', event_uid(BOGUS), [])

# ---------------------------------------------------------------------------------------------
# 2c. The VERSION is not part of an object's identity (group, kind, namespace and name are). A link or bookmark with a version the blueprint
# no longer serves still finds the composition, and the same object listed in two versions is ONE composition (never rows twice).
OLD = 'composition.krateo.io/v0-0-9'      # a version no row carries any more
MID = 'composition.krateo.io/v0-1-1'
two_versions = [dict(r, _capi=MID) for r in inner_rows] + inner_rows       # the Vcluster composition's rows, once per version that lists it
for step in ('resources', 'apiresources'):
    it = stages[step]['dependsOn']['iterator']
    inp = {'name': 'redi', 'namespace': 'ns', 'found': two_versions + outer_rows}
    key = 'nm' if step == 'resources' else 'g'
    names = lambda extra: sorted(t[key] for t in jq(it, {**inp, **extra}))
    if step == 'resources':
        check(f'{step}: a link with a version no row carries still finds the composition by group and kind', names({'apiVersion': OLD, 'kind': INNER[1]}), ['redi', 'redi-svc'])
        check(f'{step}: the same object in two versions is fetched once, not twice', names(Q_INNER), ['redi', 'redi-svc'])
        check(f'{step}: and with no extras, the outermost composition is still picked', names({}), ['redi', 'redi-cm'])
    check(f'{step}: CONTROL a kind that matches none still picks none, whatever the version', jq(it, {**inp, 'apiVersion': OLD, 'kind': 'NoSuchKind'}), [])
rows_two = lambda extra: jq(final, {**base, 'found': two_versions + outer_rows, **extra})
out = rows_two({'apiVersion': OLD, 'kind': INNER[1]})
check('resources: an old version in the link, the Vcluster composition\'s rows, once', (sorted((r['kind'], r['name']) for r in out['resources']), out['total']), ([('Deployment', 'redi'), ('Service', 'redi-svc')], 2))
out = rows_two(Q_INNER)
check('resources: the same object in two versions: its rows are not doubled', (sorted((r['kind'], r['name']) for r in out['resources']), out['total']), ([('Deployment', 'redi'), ('Service', 'redi-svc')], 2))
CRDS2 = CRDS + [dict(CRDS[0], version='v0-1-1')]
ITEMS2 = [item(INNER[0], INNER[1], ['/api/v1/namespaces/ns/configmaps/x']), item(MID, INNER[1], ['/api/v1/namespaces/ns/configmaps/x']), ITEMS[1]]
check('detail, an old version in the link: the composition, not gone', detail({'apiVersion': OLD, 'kind': INNER[1]}), (INNER[1], False))


def detail_av(extra, items):
    out = jq(det['filter'], {'crds': CRDS2, 'found': items, 'name': 'redi', 'namespace': 'ns', 'mayGet': [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': 'x', 'namespace': 'ns', 'allowed': True}], **extra})
    return out['detail'].get('apiVersion'), out['gone']


check('detail, the same object in two versions: the version the link names', detail_av({'apiVersion': MID, 'kind': INNER[1]}, ITEMS2), (MID, False))
check('detail, the same object in two versions, an old one named: the last', detail_av({'apiVersion': OLD, 'kind': INNER[1]}, ITEMS2), (INNER[0], False))
check('detail, two kinds of the one name: the right one still', (detail_av({'apiVersion': OLD, 'kind': OUTER[1]}, ITEMS2)[0], detail_av({'apiVersion': OLD, 'kind': 'NoSuchKind'}, ITEMS2)), (OUTER[0], (None, True)))

# ---------------------------------------------------------------------------------------------
# 3. the links that open a composition's page.
ROUTE_INNER = '/compositions/ns/redi?apiVersion=composition.krateo.io%2Fv0-2-0&kind=Vcluster'
evo = jq(ev['filter'], {'name': 'redi', 'namespace': 'ns', 'found': projected, **Q_INNER,
                        'getEvents': [{'metadata': {'name': 'e'}, 'compositionId': UIDS[INNER[1]], 'involvedObject': {'apiVersion': INNER[0], 'kind': 'Vcluster', 'name': 'redi', 'namespace': 'ns'},
                                       'type': 'Warning', 'reason': 'R', 'message': 'm'}],
                        'apiresources': [{'group': 'composition.krateo.io', 'kind': 'Vcluster', 'plural': 'vclusters'}]})
check('events: an event on a composition links to that composition\'s kind',
      [e['route'] for e in evo['list']], [ROUTE_INNER])

# The other pages' links to a composition, over the same two kinds.
def other(chart_dir, doc_kind, name, values=('namespace=krateo-compositions',)):
    return named(render(os.path.join(REPO, 'helm', chart_dir), values), name, doc_kind)['spec']


ROUTE_Q = '?apiVersion=composition.krateo.io%2Fv0-2-0&kind=Vcluster'
vc = {'apiVersion': INNER[0], 'kind': INNER[1], 'metadata': {'name': 'redi', 'namespace': 'ns', 'creationTimestamp': '2026-11-01T10:00:00Z'},
      'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]}}

# search: a composition result opens its own kind.
gs = other('search-page', 'RESTAction', 'global-search')
cstep = next(st for st in gs['api'] if st['name'] == 'comps')
comps_ = jq(cstep['filter'], {'comps': {'items': [vc]}})
check('search: the comps step carries apiVersion and kind', [(c.get('av'), c.get('kind')) for c in comps_], [(INNER[0], INNER[1])])
found = jq(gs['filter'], {'comps': comps_, 'compdefs': [], 'q': 'redi', 'gateCompositions': True})
check('search: a composition result links with its kind', [i['link'] for i in found['items'] if i['type'] == 'composition'], ['/compositions/ns/redi' + ROUTE_Q])

# dashboard pinned: a pinned composition opens its own kind.
pn = other('dashboard-page', 'RESTAction', 'dashboard-pinned')
pinned = jq(pn['filter'], {'layoutCm': {'data': {'layout.json': json.dumps({'pinned': [{'kind': 'Vcluster', 'namespace': 'ns', 'name': 'redi'}]})}},
                           'allCompositions': [{'name': 'redi', 'ns': 'ns', 'kind': 'Vcluster', 'av': INNER[0], 'conditions': [], 'wh': None}]})
check('dashboard pinned: a row links with its kind', [r['href'] for r in pinned['rows']], ['/compositions/ns/redi' + ROUTE_Q])

# create form: after create, the redirect names the kind when the built body carries it, and is the plain route when it does not.
cf = other('blueprints-page', 'Form', 'blueprint-create')
nav = cf['widgetData']['actions']['rest'][0]['onSuccessNavigateTo'].strip()[2:-1]
check('create form: the redirect carries the new composition\'s kind', jq(nav, {'json': {'apiVersion': INNER[0], 'kind': INNER[1], 'metadata': {'name': 'redi', 'namespace': 'ns'}}}),
      '/compositions/ns/redi' + ROUTE_Q)
check('create form: with no kind in the body, the plain route', jq(nav, {'json': {'metadata': {'name': 'redi', 'namespace': 'ns'}}}), '/compositions/ns/redi')

# blueprint detail: the compositions list opens each by its kind.
bd = other('blueprints-page', 'RESTAction', 'blueprint-detail')
cd = {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition', 'metadata': {'name': 'bp', 'namespace': 'krateo-system', 'creationTimestamp': '2026-11-23T00:00:00Z'},
      'spec': {'chart': {'repo': 'bp', 'version': '1.0.0'}}, 'status': {'conditions': []}}
bdo = jq(bd['filter'], {'name': 'bp', 'namespace': 'krateo-system', 'compdef': cd, 'catalog': {'entries': {}}, 'comps': {'items': [vc]}})
check('blueprint detail: a composition row links with its kind', [c['navHref'] for c in bdo['compositions']], ['/compositions/ns/redi' + ROUTE_Q])

if __name__ == '__main__':
    for f in failures:
        print(f'FAIL  {f}')
    print(f'{"FAILED" if failures else "ok"}: composition links carry the kind ({len(failures)} failure(s))')
    raise SystemExit(1 if failures else 0)
