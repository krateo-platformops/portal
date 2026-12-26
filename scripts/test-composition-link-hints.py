#!/usr/bin/env python3
"""A link into a composition's page may name only what it knows: the kind alone, or the plural (with the apiVersion).

The page already takes `?apiVersion=<group/version>&kind=<Kind>` (test-composition-link-kind.py). Some links know less:
the incident page's source reference names <group>/<version>/<plural>, the Reconciliation table names the Kind only. The
page now narrows its lookup by whatever the link brings:

  kind alone                  the compositions of that kind, whatever the group, version or plural;
  plural (with or without     the kind the plural belongs to, from the rows `crds` and `namedkind` already carry (no
    apiVersion)               further read); a plural no row knows picks none;
  apiVersion alone            as before: the outermost composition of the name (it names no kind).

Rules this runs (the chart's own jq, over two kinds sharing one name in one namespace):
  one match opens it; the same object listed in several versions is one object (the one the link's version names, else the
  last); a hint that matches nothing picks NONE (the not-found state, never another composition); a bare link is unchanged;
  both apiVersion and kind keep working; `namedkind` (the discovery read of the composition group, nothing else) also runs for
  apiVersion + plural, and not for a kind alone (no version to read).

CHART_DIR (compositions-page) overrides the chart, so a control runs the same cases over origin/main's.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import re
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
OUTER = ('composition.krateo.io/v0-1-0', 'SelfserviceKrateo', 'selfservicekrateos')
INNER = ('composition.krateo.io/v0-2-0', 'Vcluster', 'vclusters')
MID = 'composition.krateo.io/v0-1-1'
NONE_KIND = {'kind': 'NoSuchKind'}
NONE_PLURAL = {'apiVersion': INNER[0], 'plural': 'nosuchplurals'}
HINTS = {
    'kind alone, the nested Vcluster': ({'kind': INNER[1]}, 'inner'),
    'kind alone, the outer one': ({'kind': OUTER[1]}, 'outer'),
    'plural with apiVersion, the nested Vcluster': ({'apiVersion': INNER[0], 'plural': INNER[2]}, 'inner'),
    'plural with apiVersion, the outer one': ({'apiVersion': OUTER[0], 'plural': OUTER[2]}, 'outer'),
    'plural alone, the nested Vcluster': ({'plural': INNER[2]}, 'inner'),
    'apiVersion and kind, as before': ({'apiVersion': INNER[0], 'kind': INNER[1]}, 'inner'),
    'a version nothing carries any more, with the kind': ({'apiVersion': 'composition.krateo.io/v0-0-9', 'kind': INNER[1]}, 'inner'),
    'no hint': ({}, 'outer'),
    'apiVersion alone names no kind': ({'apiVersion': INNER[0]}, 'outer'),
}
MISSES = {'a kind that matches none': NONE_KIND, 'a plural that matches none': NONE_PLURAL,
          'a plural of a group that is not the link\'s': {'apiVersion': 'other.example/v1', 'plural': INNER[2]}}

# ---------------------------------------------------------------------------------------------
# 1. keyExtras: every widget whose data comes from a RESTAction that reads the hint declares `plural` beside the others (else snowplow serves one
# cached answer for every plural). The side cards (requests, share, pin) read the kind themselves, as before, and are not keyed by it.
by_ref = {(d['metadata']['name']): d for d in docs if d.get('apiVersion', '').startswith('widgets.templates.krateo.io')}


def reads_hint(action):
    text = json.dumps(action.get('spec'))
    return len(re.findall('hintKind', text)) > len(re.findall('def hintKind', text)) or 'extras.plural' in text or '(.plural // \\"\\") as $pl' in text


readers = {d['metadata']['name'] for d in docs if d.get('kind') == 'RESTAction' and reads_hint(d)}
check('the RESTActions that read the hint', sorted(readers),
      ['composition-detail', 'composition-detail-catalog', 'composition-editdef', 'composition-events', 'composition-reconcile-perf', 'composition-resources', 'composition-values'])
dependents = sorted(n for n, d in by_ref.items() if (d['spec'].get('apiRef') or {}).get('name') in readers)
check('widgets that read the hint were found', len(dependents) > 40, True)
lacking = sorted(n for n in dependents if not {'name', 'namespace', 'apiVersion', 'kind', 'plural'} <= set(by_ref[n]['spec'].get('keyExtras') or []))
check('every widget fed by those RESTActions declares keyExtras name, namespace, apiVersion, kind and plural', lacking, [])
check('CONTROL: a widget fed by another RESTAction (the requests card) is not keyed by plural',
      'plural' in (by_ref['composition-requests-card']['spec'].get('keyExtras') or []), False)

# ---------------------------------------------------------------------------------------------
# 2. the rows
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
CRDS = [{'plural': INNER[2], 'version': 'v0-2-0', 'kind': INNER[1], 'group': 'composition.krateo.io', 'cdName': 'a', 'cdNamespace': 'ns'},
        {'plural': OUTER[2], 'version': 'v0-1-0', 'kind': OUTER[1], 'group': 'composition.krateo.io', 'cdName': 'b', 'cdNamespace': 'ns'}]
APIRES = [{'group': 'composition.krateo.io', 'kind': 'Vcluster', 'plural': 'vclusters'}]
WANT_ROWS = {'inner': [('Deployment', 'redi'), ('Service', 'redi-svc')], 'outer': [('ConfigMap', 'redi-cm'), ('Vcluster', 'redi')]}

res = named(docs, 'composition-resources', 'RESTAction')['spec']
stages = {s['name']: s for s in res['api']}
base = {'found': inner_rows + outer_rows, 'resources': FETCHED, 'name': 'redi', 'namespace': 'ns', 'crds': CRDS, 'apiresources': APIRES}


def rows_of(extra, crds=CRDS, namedkind=None):
    inp = {**base, 'crds': crds, **({'namedkind': namedkind} if namedkind else {}), **extra}
    out = jq(res['filter'], inp)
    return sorted((r['kind'], r['name']) for r in out['resources'])


for label, (hint, which) in HINTS.items():
    check(f'resources, {label}', rows_of(hint), WANT_ROWS[which])
for label, hint in MISSES.items():
    check(f'resources, {label}: no rows (not-found), never another composition', rows_of(hint), [])
# a person who holds only a share: `crds` is empty, the discovery read (`namedkind`) names the kind and its plural
NAMED = [{'plural': INNER[2], 'version': 'v0-2-0', 'kind': INNER[1], 'group': 'composition.krateo.io', 'cdName': '', 'cdNamespace': '', 'target': ''}]
check('resources, plural with apiVersion, from namedkind alone (a share holder)', rows_of({'apiVersion': INNER[0], 'plural': INNER[2]}, crds=[], namedkind=NAMED), WANT_ROWS['inner'])
for step, key in (('resources', 'nm'), ('apiresources', 'g')):
    it = stages[step]['dependsOn']['iterator']
    inp = {'name': 'redi', 'namespace': 'ns', 'found': inner_rows + outer_rows, 'crds': CRDS}
    check(f'{step} iterator, plural with apiVersion: only the Vcluster composition', len(jq(it, {**inp, **HINTS['plural with apiVersion, the nested Vcluster'][0]})) > 0, True)
    check(f'{step} iterator, a plural that matches none fetches nothing', jq(it, {**inp, **NONE_PLURAL}), [])
    check(f'{step} iterator, a kind alone that matches none fetches nothing', jq(it, {**inp, **NONE_KIND}), [])

# ---------------------------------------------------------------------------------------------
# 3. detail, editdef, events: the one composition, from the objects.
UIDS = {'Vcluster': '11111111-1111-4111-8111-111111111111', 'SelfserviceKrateo': '22222222-2222-4222-8222-222222222222'}


def item(av, kind, managed=()):
    return {'apiVersion': av, 'kind': kind, 'metadata': {'name': 'redi', 'namespace': 'ns', 'uid': UIDS[kind],
            'labels': {'krateo.io/composition-id': UIDS[kind]}},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}], 'managed': [{'path': p} for p in managed]}}


ITEMS = [item(INNER[0], INNER[1], ['/api/v1/namespaces/ns/configmaps/x']),
         item(OUTER[0], OUTER[1], ['/apis/composition.krateo.io/v0-2-0/namespaces/ns/vclusters/redi'])]
KIND_OF = {'inner': INNER[1], 'outer': OUTER[1]}
det = named(docs, 'composition-detail', 'RESTAction')['spec']
MAY = [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': 'x', 'namespace': 'ns', 'allowed': True}]


def detail(extra, items=ITEMS, crds=CRDS):
    out = jq(det['filter'], {'crds': crds, 'found': items, 'name': 'redi', 'namespace': 'ns', 'mayGet': MAY, **extra})
    return out['detail'].get('kind'), out['gone']


for label, (hint, which) in HINTS.items():
    check(f'detail, {label}', detail(hint), (KIND_OF[which], False))
for label, hint in MISSES.items():
    check(f'detail, {label}: gone, never another composition', detail(hint), (None, True))
# The links the page builds name the composition it PICKED (full apiVersion and kind), not the hint it was opened with, so a page opened by a
# plural carries the kind in every link from then on (the tab and the Graph | List switch keep the whole query as they find it).
for label in ('plural with apiVersion, the nested Vcluster', 'plural alone, the nested Vcluster', 'kind alone, the nested Vcluster'):
    out = jq(det['filter'], {'crds': CRDS, 'found': ITEMS, 'name': 'redi', 'namespace': 'ns', 'mayGet': MAY, **HINTS[label][0]})
    check(f'detail, {label}: the diagnose link names the apiVersion and the kind of the composition it picked',
          out['diagnoseHref'].startswith('/compositions/ns/redi?apiVersion=composition.krateo.io%2Fv0-2-0&kind=Vcluster&ask='), True)
ITEMS2 = [item(INNER[0], INNER[1], ['/api/v1/namespaces/ns/configmaps/x']), item(MID, INNER[1], ['/api/v1/namespaces/ns/configmaps/x']), ITEMS[1]]
CRDS2 = CRDS + [dict(CRDS[0], version='v0-1-1')]
check('detail, kind alone over one object in two versions: ONE composition, the last version',
      (lambda o: (o['detail'].get('apiVersion'), o['gone']))(jq(det['filter'], {'crds': CRDS2, 'found': ITEMS2, 'name': 'redi', 'namespace': 'ns', 'mayGet': MAY, 'kind': INNER[1]})), (INNER[0], False))
check('detail, plural with the version the link names, over one object in two versions: that version',
      (lambda o: (o['detail'].get('apiVersion'), o['gone']))(jq(det['filter'], {'crds': CRDS2, 'found': ITEMS2, 'name': 'redi', 'namespace': 'ns', 'mayGet': MAY, 'apiVersion': MID, 'plural': INNER[2]})), (MID, False))

ed = named(docs, 'composition-editdef', 'RESTAction')['spec']
ed_steps = {s['name']: s for s in ed['api']}


def editdef_kind(extra):
    return [c['kind'] for c in jq(ed_steps['jsonschema']['dependsOn']['iterator'], {'crds': CRDS, 'found': ITEMS, 'name': 'redi', 'namespace': 'ns', **extra})]


for label, (hint, which) in HINTS.items():
    check(f'editdef, {label}', editdef_kind(hint), [KIND_OF[which]])
for label, hint in MISSES.items():
    check(f'editdef, {label}: no CRD', editdef_kind(hint), [])

ev = named(docs, 'composition-events', 'RESTAction')['spec']
ev_steps = {s['name']: s for s in ev['api']}
projected = jq(ev_steps['found']['filter'], {'found': {'items': ITEMS}, 'extras': {'name': 'redi', 'namespace': 'ns'}})


def event_uid(extra):
    return [o['uid'] for o in jq(ev_steps['getEvents']['dependsOn']['iterator'], {'found': projected, 'crds': CRDS, 'name': 'redi', 'namespace': 'ns', **extra})]


for label, (hint, which) in HINTS.items():
    check(f'events, {label}', event_uid(hint), [UIDS[KIND_OF[which]]])
for label, hint in MISSES.items():
    check(f'events, {label}: no events call', event_uid(hint), [])

# ---------------------------------------------------------------------------------------------
# 4. namedkind: the discovery read of the composition group (nothing else), for apiVersion + plural too; never for a kind alone.
nk = stages_nk = {s['name']: s for s in det['api']}['namedkind']
nk_iter = nk['dependsOn']['iterator']
DISC = {'namedkind': {'resources': [{'name': 'vclusters', 'kind': 'Vcluster'}, {'name': 'vclusters/status', 'kind': 'Vcluster'}, {'name': 'other', 'kind': 'Other'}]}}
EXTRAS = {'name': 'redi', 'namespace': 'ns'}
check('namedkind: apiVersion + kind reads that version, as before', jq(nk_iter, {**EXTRAS, 'apiVersion': INNER[0], 'kind': INNER[1]}), [{'version': 'v0-2-0'}])
check('namedkind: apiVersion + plural reads that version', jq(nk_iter, {**EXTRAS, 'apiVersion': INNER[0], 'plural': INNER[2]}), [{'version': 'v0-2-0'}])
check('namedkind: a kind alone makes no call (no version to read)', jq(nk_iter, {**EXTRAS, 'kind': INNER[1]}), [])
check('namedkind: a plural alone makes no call (no version to read)', jq(nk_iter, {**EXTRAS, 'plural': INNER[2]}), [])
check('namedkind: a group that is not the composition group makes no call', jq(nk_iter, {**EXTRAS, 'apiVersion': 'apps/v1', 'plural': 'deployments'}), [])
check('namedkind: a plural that is not one word of a path makes no call', jq(nk_iter, {**EXTRAS, 'apiVersion': INNER[0], 'plural': '../secrets'}), [])
rows = jq(nk['filter'], {**DISC, 'extras': {'apiVersion': INNER[0], 'plural': INNER[2]}})
check('namedkind filter: the row of the plural named (its kind learned), not its subresource', [(r['plural'], r['kind'], r['version']) for r in rows], [('vclusters', 'Vcluster', 'v0-2-0')])
rows = jq(nk['filter'], {**DISC, 'extras': {'apiVersion': INNER[0], 'kind': INNER[1]}})
check('namedkind filter: by kind as before', [(r['plural'], r['kind']) for r in rows], [('vclusters', 'Vcluster')])

# ---------------------------------------------------------------------------------------------
# 5. the links that bring the hints.
inc = named(render(os.path.join(REPO, 'helm', 'incidents-page')), 'incident-detail', 'RESTAction')['spec']
inc_filter = inc['filter']
m = re.search(r"def objroute:.*?else \(\"/resources/", inc_filter, re.S)
check('incident detail: the objroute def was found', m is not None, True)
if m:
    prog = inc_filter[inc_filter.index('def objref:'):inc_filter.index('# One payload leaf')] + ' {gvr: "composition.krateo.io/v0-2-0/vclusters", namespace: "ns", name: "redi"} | objroute'
    check('incident detail: a composition link carries the apiVersion and the plural', jq(prog, {}),
          '/compositions/ns/redi?apiVersion=composition.krateo.io%2Fv0-2-0&plural=vclusters')
    prog2 = prog.replace('"composition.krateo.io/v0-2-0/vclusters"', '"apps/v1/deployments"')
    check('incident detail: CONTROL a native object still goes to /resources', jq(prog2, {}), '/resources/ns/apps/v1/deployments/redi')

# the Latency card's reconcile table (observability): a row opens its composition by the kind its row names, as a precomputed route.
obs = named(render(os.path.join(REPO, 'helm', 'observability-page'), ('namespace=krateo-compositions', 'observability.reconcileTracing=true')), 'obs-reconcile-by-composition', 'Table')['spec']
wd_ = obs['widgetData']
expr = next(t_['expression'] for t_ in obs['widgetDataTemplate'] if t_['forPath'] == 'dataSource').strip()[2:-1]
rows_out = jq(expr, {'rows': [{'name': 'redi', 'ns': 'ns', 'kind': 'Vcluster', 'reconciles': 9, 'p95_ms': 100, 'avg_ms': 50},
                              {'name': 'plain', 'ns': 'ns', 'kind': '', 'reconciles': 9, 'p95_ms': 100, 'avg_ms': 50}]})
routes = [next((c_['stringValue'] for c_ in r if c_['valueKey'] == 'route'), None) for r in rows_out]
check('reconcile table: a row carries a route that names its kind', routes, ['/compositions/ns/redi?kind=Vcluster', '/compositions/ns/plain'])
check('reconcile table: the row click and the Open button both use the row\'s route',
      (wd_.get('rowNavigateTo'), [a['path'] for a in wd_['actions']['navigate'] if a['id'] == 'open-row']), ('{route}', ['${route}']))

# A link that names only the plural must never make the share drawer say "nobody else has access": without the kind the role scan matches nothing, so the list is not drawn.
_sw = open('helm/settings-page/templates/_share-api.tpl').read()
check('share.who: readable needs the kind, so "nobody" is never said for a plural-only link', 'yes(.mayListBindings) and $kind != ""' in _sw, True)

if __name__ == '__main__':
    for f in failures:
        print(f'FAIL  {f}')
    if failures:
        raise SystemExit(1)
    print('ok')
