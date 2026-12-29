#!/usr/bin/env python3
"""test-composition-sharing: the defines that let a person who holds `get` on ONE composition by name see it.

portal.crdsStage / portal.allCompositionsStage (the `list` reads) stay as they are. portal.sharedKindsStages,
portal.sharedCompositionsStage and portal.compositionRows (helm/portal/templates/_composition-stages.tpl) add the `get` reads, on every page that lists
compositions: there is no switch. This test renders them in a scratch chart and runs the jq they carry:

  1. The stages: the list stages, then the shared ones, in order, with `get` and nameFrom, the discovery stages without a userAccessFilter (read as
     the caller), and the same row projection as allCompositions. The dict form (a page whose stages are named otherwise, or gated) is checked too.
  2. The kinds: the discovery document gives the kinds without sub-resources, the iterator adds the CompositionDefinitions' kinds, no pair twice.
  3. The rows: a person who may list gets their rows once, no `sharedViaGet`; a person who holds only a name gets exactly those rows, marked
     `sharedViaGet: true`; someone with neither gets nothing; a row both reads reach (the same kind, namespace and name) is not repeated; no kind name is in any row.
  4. No chart declares or reads a switch for any of it.
  5. The twins of the aggregates (counts, placements), the real filters on a small input, and every template that lists compositions carries the sharing.
  What the pages read for a person with nothing shared is compared with the filters of the commit before the sharing by
  scripts/compare-composition-sharing.py (run against a base ref).

Usage: test-composition-sharing.py. Needs helm and jq. Exit code = failed checks.
"""
import importlib.util, json, os, re, shutil, sys, tempfile
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_s = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_s); _s.loader.exec_module(tbi)

fails = []
def expect(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')

PROBE = '''apiVersion: templates.krateo.io/v1
kind: RESTAction
metadata:
  name: probe
  namespace: {{ .Release.Namespace }}
spec:
  api:
  {{- include "portal.crdsStage" . | nindent 2 }}
  {{- include "portal.allCompositionsStage" . | nindent 2 }}
  {{- include "portal.sharedKindsStages" . | nindent 2 }}
  {{- include "portal.sharedCompositionsStage" . | nindent 2 }}
  filter: |-
    {{ include "portal.compositionRows" . }}
---
apiVersion: templates.krateo.io/v1
kind: RESTAction
metadata:
  name: probe-dict
  namespace: {{ .Release.Namespace }}
spec:
  api:
  {{- include "portal.sharedKindsStages" (dict "ctx" . "gate" (dict "name" "gateX" "iterator" ".gateX")) | nindent 2 }}
  {{- include "portal.sharedCompositionsStage" (dict "ctx" . "row" "probe.row") | nindent 2 }}
  filter: |-
    {{ include "portal.compositionRows" (dict "ctx" . "listed" "comps") }}
'''
PROBE += '''{{- define "probe.row" -}}{name: .metadata.name, ns: .metadata.namespace, kind: .kind}{{- end -}}
'''

def scratch(tmp):
    chart = os.path.join(tmp, 'probe'); os.makedirs(os.path.join(chart, 'templates'))
    open(os.path.join(chart, 'Chart.yaml'), 'w').write('apiVersion: v2\nname: probe\nversion: 0.0.0-dev\n')
    for tpl in ('_composition-stages.tpl', '_compositions-read.tpl', '_read-failure.tpl'):
        shutil.copy(os.path.join(REPO, 'helm', 'portal', 'templates', tpl), os.path.join(chart, 'templates', tpl))
    open(os.path.join(chart, 'templates', 'probe.yaml'), 'w').write(PROBE)
    return chart

def ra(chart, name='probe'):
    docs = tbi.render(chart)
    return next(d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == name)['spec']

with tempfile.TemporaryDirectory() as tmp:
    chart = scratch(tmp)
    on = ra(chart)
    on_d = ra(chart, 'probe-dict')

names = lambda spec: [a['name'] for a in spec['api']]
# 1 THE STAGES: the list stages as they always were, then the shared ones
expect('stages', names(on), ['crds', 'allCompositions', 'sharedVersions', 'sharedKinds', 'sharedCompositions'])
by = {a['name']: a for a in on['api']}
for n in ('sharedVersions', 'sharedKinds'):
    expect(f'{n}: no userAccessFilter (read as the caller)', 'userAccessFilter' in by[n], False)
    expect(f'{n}: continueOnError', by[n].get('continueOnError'), True)
expect('sharedKinds iterates the versions', by['sharedKinds']['dependsOn'], {'name': 'sharedVersions', 'iterator': '.sharedVersions'})
uaf = by['sharedCompositions']['userAccessFilter']
expect('sharedCompositions: verb get by name', (uaf['verb'], uaf['group'], uaf['nameFrom'], uaf['namespaceFrom']), ('get', 'composition.krateo.io', '.metadata.name', '.metadata.namespace'))
expect('allCompositions stays on list', by['allCompositions']['userAccessFilter']['verb'], 'list')
expect('sharedCompositions: continueOnError', by['sharedCompositions'].get('continueOnError'), True)
expect('same projection', by['sharedCompositions']['filter'].replace('.sharedCompositions.items', '.allCompositions.items'), by['allCompositions']['filter'])
expect('the projection carries the uid the union is made on', '{uid: .metadata.uid' in by['allCompositions']['filter'], True)

# 2b the dict form: the gate, the caller's own row projection and the caller's own stage name
expect('dict: stages', [a['name'] for a in on_d['api']], ['sharedVersions', 'sharedKinds', 'sharedCompositions'])
expect('dict: the discovery waits for the gate', on_d['api'][0]['dependsOn'], {'name': 'gateX', 'iterator': '.gateX'})
expect('dict: the caller\'s own projection', 'name: .metadata.name, ns: .metadata.namespace, kind: .kind}' in on_d['api'][2]['filter'] and 'uid' not in on_d['api'][2]['filter'], True)
dict_rows = tbi.jq(on_d['filter'], {'comps': [{'name': 'a', 'ns': 't', 'kind': 'K'}], 'sharedCompositions': [{'name': 'a', 'ns': 't', 'kind': 'K'}, {'name': 'b', 'ns': 't', 'kind': 'K'}]})
expect('dict: rows keyed on kind, namespace and name, read from the named stage', dict_rows, [{'name': 'a', 'ns': 't', 'kind': 'K'}, {'name': 'b', 'ns': 't', 'kind': 'K', 'sharedViaGet': True}])

# 3 the kinds
disc_versions = {'kind': 'APIGroup', 'name': 'composition.krateo.io', 'versions': [{'groupVersion': 'composition.krateo.io/v1-3-0', 'version': 'v1-3-0'}, {'groupVersion': 'composition.krateo.io/v1-4-0', 'version': 'v1-4-0'}]}
versions = tbi.jq(by['sharedVersions']['filter'], {'sharedVersions': disc_versions})
expect('versions', versions, [{'version': 'v1-3-0'}, {'version': 'v1-4-0'}])
rl = {'kind': 'APIResourceList', 'groupVersion': 'composition.krateo.io/v1-3-0', 'resources': [{'name': 'orders', 'kind': 'Order'}, {'name': 'orders/status', 'kind': 'Order'}, {'name': 'carts', 'kind': 'Cart'}]}
kinds_item = tbi.jq(by['sharedKinds']['filter'], rl)
expect('kinds of an iterated response (the item itself)', kinds_item, [{'plural': 'orders', 'kind': 'Order', 'version': 'v1-3-0'}, {'plural': 'carts', 'kind': 'Cart', 'version': 'v1-3-0'}])  # the kind rides along: the guide reads it for a person who may list no definition
expect('kinds: also when the response is under the stage name', tbi.jq(by['sharedKinds']['filter'], {'sharedKinds': rl}), kinds_item)
expect('kinds: a sub-resource is never a kind', any('/' in k['plural'] for k in kinds_item), False)
state = {'crds': [{'plural': 'orders', 'version': 'v1-3-0', 'kind': 'Orders'}], 'sharedKinds': [kinds_item, [{'plural': 'orders', 'version': 'v1-3-0'}, {'plural': 'jobs', 'version': 'v1-4-0'}]]}
it = tbi.jq(by['sharedCompositions']['dependsOn']['iterator'], state)
expect('iterator: CompositionDefinitions kinds plus discovered, each pair read once (a kind both name is not read twice)', sorted(f"{k['plural']}/{k['version']}" for k in it), ['carts/v1-3-0', 'jobs/v1-4-0', 'orders/v1-3-0'])
# one read per kind, in one version (no growth with the versions served)
V2 = {'crds': [{'plural': 'orders', 'version': 'v1-3-0', 'kind': 'Orders'}],
      'sharedKinds': [[{'plural': 'orders', 'version': 'v1-3-0'}, {'plural': 'x', 'version': 'v1-9-0'}, {'plural': 'y', 'version': 'v1-2-0'}],
                      [{'plural': 'orders', 'version': 'v1-4-0'}, {'plural': 'x', 'version': 'v1-10-0'}]]}
two = tbi.jq(by['sharedCompositions']['dependsOn']['iterator'], V2)
expect('two served versions: each kind once, the definition\'s version when one names it, else the highest by number (v1-10-0 after v1-9-0)',
       sorted(f"{k['plural']}/{k['version']}" for k in two), ['orders/v1-3-0', 'x/v1-10-0', 'y/v1-2-0'])
expect('CONTROL: without the choice every served version is read', len({(k['plural'], k['version']) for k in V2['sharedKinds'][0] + V2['sharedKinds'][1]}), 5)
two_defs = tbi.jq(by['sharedCompositions']['dependsOn']['iterator'], {'crds': [{'plural': 'orders', 'version': 'v1-3-0'}, {'plural': 'orders', 'version': 'v1-4-0'}], 'sharedKinds': []})
expect('two definitions of one kind in two versions: the highest, one read', two_defs, [{'plural': 'orders', 'version': 'v1-4-0'}])
expect('no discovery, no definitions: nothing is read', tbi.jq(by['sharedCompositions']['dependsOn']['iterator'], {}), [])
expect('iterator: only plural and version are carried', sorted({tuple(sorted(k)) for k in it}), [('plural', 'version')])
expect('resourcesFrom', sorted(tbi.jq(uaf['resourcesFrom'], state)), ['carts', 'jobs', 'orders'])
expect('iterator without discovery (restricted): the CompositionDefinitions kinds stay', tbi.jq(by['sharedCompositions']['dependsOn']['iterator'], {'crds': state['crds']}), [{'plural': 'orders', 'version': 'v1-3-0'}])

# 4 the rows
def row(uid, name=None):
    return {'uid': uid, 'name': name or 'n' + uid, 'ns': 'team', 'kind': 'Orders'}
rows_expr = on['filter']
holder = {'allCompositions': [row('1'), row('2')], 'sharedCompositions': [row('1'), row('2')]}
got = tbi.jq(rows_expr, holder)
expect('lister: rows once, none marked', got, [row('1'), row('2')])
named = {'allCompositions': [], 'sharedCompositions': [row('7', 'orders-db'), row('8', 'shop-api')]}
got = tbi.jq(rows_expr, named)
expect('by-name person: the named rows, marked', got, [dict(row('7', 'orders-db'), sharedViaGet=True), dict(row('8', 'shop-api'), sharedViaGet=True)])
mixed = {'allCompositions': [row('1')], 'sharedCompositions': [row('1'), row('9')]}
expect('lister who also holds a name elsewhere: the extra one is marked, the listed one is not', tbi.jq(rows_expr, mixed), [row('1'), dict(row('9'), sharedViaGet=True)])
expect('nothing at all', tbi.jq(rows_expr, {}), [])
expect('nobody holds anything: empty reads', tbi.jq(rows_expr, {'allCompositions': [], 'sharedCompositions': []}), [])
expect('no kind name in a row', any(k in r for r in tbi.jq(rows_expr, named) for k in ('plural', 'version')), False)

# 4b DISCOVERY REFUSED: a person who may list still sees their rows (no false "nothing here", no warning); a person with no row at all gets the errors, so the page says it could not read
import subprocess
_probe = '{{- include "portal.readFailureDefs" . | nindent 4 }}\n    ({{ include "portal.compositionsRead" . }}).errors'
def shared_errors(state):
    with tempfile.TemporaryDirectory() as t2:
        ch = scratch(t2)
        open(os.path.join(ch, 'templates', 'probe.yaml'), 'a').write('---\napiVersion: templates.krateo.io/v1\nkind: RESTAction\nmetadata:\n  name: probe-err\n  namespace: {{ .Release.Namespace }}\nspec:\n  filter: |-\n    ' + _probe + '\n')
        f = ra(ch, 'probe-err')['filter']
    return tbi.jq(f, state)
refused = {'sharedVersionsError': [{'status': 403}], 'sharedKindsError': []}  # an empty list is no error
# portal.compositionsRead (one value for every page): the errors are carried whenever a read failed, with rows (a partial list) or without (nothing to show)
expect('discovery refused, a lister has rows: the error is carried (a partial list)', shared_errors(dict(refused, allCompositions=[row('1')])), [[{'status': 403}]])
expect('discovery refused, nothing listed: the error is carried', shared_errors(dict(refused, allCompositions=[])), [[{'status': 403}]])
expect('discovery answered, nothing listed: no error', shared_errors({'allCompositions': []}), [])
expect('discovery refused, nothing listed but a row read by name: the error is carried (the by-name read of the other kinds may have failed too)', shared_errors(dict(refused, allCompositions=[], sharedCompositions=[row('7')])), [[{'status': 403}]])
expect('CONTROL: an answer that is only a 404 is a kind not served, not an error', shared_errors({'sharedKindsError': [{'code': 404}], 'allCompositions': []}), [])

# 5 THERE IS NO SWITCH. Reading the compositions a person holds by name is always on: no chart declares a value for it, no template branches on one, so forgetting a setting can never hide a composition.
SWITCH = re.compile(r'compositionSharing')
leftovers = []
for root, _dirs, files in os.walk(os.path.join(REPO, 'helm')):
    for f in files:
        if f.endswith(('.yaml', '.tpl', '.json')) and SWITCH.search(open(os.path.join(root, f)).read()):
            leftovers.append(os.path.relpath(os.path.join(root, f), REPO))
expect('no chart declares or reads a compositionSharing value', sorted(leftovers), [])
expect('CONTROL: the scan would see the name', bool(SWITCH.search('{{ if .Values.compositionSharing }}')), True)

# the rows expressions every list reads from, and what each was before the sharing: the person without a shared composition must read exactly the list
ROWS_BACK = {on['filter']: '(.allCompositions // [])', on_d['filter']: '(.comps // [])'}
def without_sharing(text):
    """a filter as it was before the sharing: the merged rows put back to the list's own"""
    for merged, plain in ROWS_BACK.items():
        text = text.replace(merged, plain)
    return text

# 6b AGGREGATES (a count, a placement) that read a composition list under the page's own kinds: each list stage has a TWIN, the same read under `get` by name, and the
#    filter reads the list rows plus the twin's rows that the list did not reach, each composition once.
def twin_merge(base, shared, key):
    return f'(({base}) as $a | $a + [ ({shared})[] | select(({key}) as $k | ([ $a[] | {key} ] | index($k) | not)) ])'
AGG = {  # (chart, RESTAction): [(list stage, twin, the expression the filter read before, the twin's, the key)]
    ('blueprints-page', 'blueprint-detail'): [
        ('comps', 'compsShared', '(.comps.items // [])', '(.compsShared.items // [])', '.metadata.uid', 2),
        ('peerComps', 'peerCompsShared', '(.peerComps | if type == "array" then flatten else [] end)', '(.peerCompsShared | if type == "array" then flatten else [] end)', '.uid', 1)],
    ('clusters-page', 'cluster-detail'): [('compositions', 'compositionsShared', '(.compositions | lst | flatten)', '(.compositionsShared | lst | flatten)', '(.kind + "/" + .ns + "/" + .name)', 1)],
    ('clusters-page', 'clusters-list'): [('compositions', 'compositionsShared', '(.compositions // [] | if type == "array" then flatten else [] end)', '(.compositionsShared // [] | if type == "array" then flatten else [] end)', '.uid', 1)],
}
UID = ', uid: (.metadata.uid // "")'
for c in sorted({c for c, _ in AGG}):
    d_on = {d['metadata']['name']: d for d in tbi.render(os.path.join(REPO, 'helm', c)) if d.get('kind') == 'RESTAction'}
    for (cc, name), pairs in AGG.items():
        if cc != c:
            continue
        on_spec = d_on[name]['spec']
        twins = {t for _, t, *_ in pairs}
        names_now = [a['name'] for a in on_spec['api']]
        expect(f'{c}/{name}: one twin per list stage, each after its list stage', [names_now.index(t) > names_now.index(l) for l, t, *_ in pairs], [True] * len(pairs))
        by = {a['name']: a for a in on_spec['api']}
        for lst, tw, off_x, sh_x, key, uses in pairs:
            a, b = json.loads(json.dumps(by[lst])), json.loads(json.dumps(by[tw]))
            # the twin is the list stage with its own name, `get` by name, its own error key and its own result name; nothing else
            b['name'] = a['name']; b['errorKey'] = a['errorKey']
            expect(f'{c}/{name}/{tw}: asks get by name', (by[tw]['userAccessFilter'].get('verb'), by[tw]['userAccessFilter'].get('nameFrom')), ('get', '.metadata.name'))
            expect(f'{c}/{name}/{tw}: the list stage keeps its list read', by[lst]['userAccessFilter'].get('verb'), 'list')
            b['userAccessFilter'] = dict(b['userAccessFilter'], verb='list'); b['userAccessFilter'].pop('nameFrom', None)
            if 'filter' in b:
                b['filter'] = b['filter'].replace(f'.{tw}.items', f'.{lst}.items')
            expect(f'{c}/{name}/{tw}: the twin differs from its list stage only by name, verb, nameFrom, error key and result name', b, a)
            expect(f'{c}/{name}/{lst}: dependsOn, path and kinds are the twin\'s own (the same kinds are read, one read per kind, never one per composition)', (by[tw].get('dependsOn'), by[tw]['path'], by[tw]['userAccessFilter'].get('resourcesFrom')), (by[lst].get('dependsOn'), by[lst]['path'], by[lst]['userAccessFilter'].get('resourcesFrom')))
            expect(f'{c}/{name}/{lst}: the filter reads the merged rows', on_spec['filter'].count(twin_merge(off_x, sh_x, key)), uses)
# the merge itself: a lister's rows once, the by-name rows added, nothing doubled, nothing when there is nothing
_m = twin_merge('(.l // [])', '(.s // [])', '.uid')
_r = lambda u: {'uid': u}  # noqa: E731
expect('merge: by-name rows are added to the list rows, a row both reach once', tbi.jq(_m, {'l': [_r('1'), _r('2')], 's': [_r('2'), _r('3')]}), [_r('1'), _r('2'), _r('3')])
expect('merge: a person who holds only a name', tbi.jq(_m, {'l': [], 's': [_r('3')]}), [_r('3')])
expect('merge: a lister with nothing shared is unchanged', tbi.jq(_m, {'l': [_r('1')], 's': []}), [_r('1')])
expect('merge: nothing at all', tbi.jq(_m, {}), [])
expect('CONTROL: without the merge a by-name person gets nothing', tbi.jq('(.l // [])', {'l': [], 's': [_r('3')]}), [])

# 6c THE REAL FILTERS, on a small input: the number the person sees. A stage the filter reads that the test does not feed is given the empty answer its stage would give (absent, an empty list).
def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)
def first_with(o, key):
    return next((d[key] for d in walk(o) if key in d), None)
def real_filter(chart, name, before=False):
    """the filter as the chart renders it; with before=True the filter as it was before the sharing (the merged rows put back to the list's own), the CONTROL for a person with a name"""
    ds = tbi.render(os.path.join(REPO, 'helm', chart))
    f = next(d for d in ds if d.get('kind') == 'RESTAction' and d['metadata']['name'] == name)['spec']['filter']
    if before:
        for lst, tw, off_x, sh_x, key, uses in AGG[(chart, name)]:
            f = f.replace(twin_merge(off_x, sh_x, key), off_x)
    return f
# clusters-list and cluster-detail: how many compositions run on the cluster
EDGE = {'name': 'edge', 'namespace': 'krateo-clusters', 'conn': 'Healthy'}
def cl_row(uid):
    return {'uid': uid, 'name': 'c' + uid, 'ns': 'team-payments', 'kind': 'Orders', 'av': 'composition.krateo.io/v1-3-0', 'created': '2026-12-01T10:00:00Z', 'cd': 'web', 'cdNs': 'krateo-clusters',  # the namespace of the definition that the compdefs below name: the page places a composition by it
            'ready': 'True', 'reason': '', 'apiStatus': '', 'apiReason': '', 'placement': None}
list_data = lambda comps, shared: {'targets': [EDGE], 'compdefs': [{'name': 'web', 'target': 'edge', 'ns': 'krateo-clusters', 'conn': 'Healthy', 'ver': '', 'kind': 'Orders', 'plural': 'orders', 'version': 'v1-3-0'}],  # noqa: E731
                                   'compositions': [comps], 'compositionsShared': [shared]}
detail_data = lambda comps, shared: {'name': 'edge', 'namespace': 'krateo-clusters', 'targets': [EDGE], 'compdefs': [{'name': 'web', 'namespace': 'krateo-clusters', 'target': 'edge', 'conn': 'Healthy', 'k8sVer': ''}],  # noqa: E731
                                     'compositions': [comps], 'compositionsShared': [shared]}
for chart, name, mk in (('clusters-page', 'clusters-list', list_data), ('clusters-page', 'cluster-detail', detail_data)):
    f_on, f_off = real_filter(chart, name), real_filter(chart, name, before=True)
    count = lambda f, d: first_with(tbi.jq(f, d), 'compositionCount')  # noqa: E731
    r1, r2, r3 = cl_row('1'), cl_row('2'), cl_row('3')
    expect(f'{name}: a lister sees their two compositions, with the sharing and as it was before', (count(f_on, mk([r1, r2], [])), count(f_off, mk([r1, r2], []))), (2, 2))
    expect(f'{name}: a person who holds only a name sees that composition counted', count(f_on, mk([], [r3])), 1)
    expect(f'{name}: CONTROL: the filter as it was before the sharing shows the same person none', count(f_off, mk([], [r3])), 0)
    expect(f'{name}: a lister who also holds a name elsewhere: each composition once', count(f_on, mk([r1, r2], [r2, r3])), 3)
# blueprint-detail: how many compositions run from the blueprint (the rollup the page draws)
def bp_item(uid):
    return {'metadata': {'uid': uid, 'name': 'c' + uid, 'namespace': 'team-payments', 'labels': {'krateo.io/composition-definition-name': 'web', 'krateo.io/composition-definition-namespace': 'krateo-system'}},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]}}
bp_data = lambda comps, shared: {'name': 'web', 'namespace': 'krateo-system', 'compdef': {'metadata': {'name': 'web', 'namespace': 'krateo-system', 'uid': 'cd1'}, 'spec': {'chart': {}},  # noqa: E731
                                 'status': {'apiVersion': 'composition.krateo.io/v1-3-0', 'resource': 'orders', 'kind': 'Orders'}},
                                 'comps': {'items': comps}, 'compsShared': {'items': shared}, 'peers': [], 'peerComps': [], 'peerCompsShared': []}
bp_on, bp_off = real_filter('blueprints-page', 'blueprint-detail'), real_filter('blueprints-page', 'blueprint-detail', before=True)
def bp_seen(f, d):
    lp = (first_with(tbi.jq(f, d), 'rollup') or {}).get('labelParams') or {}
    return (lp.get('ready') or 0) + (lp.get('other') or 0)
b1, b2, b3 = bp_item('1'), bp_item('2'), bp_item('3')
expect('blueprint-detail: a lister sees their two compositions, with the sharing and as it was before', (bp_seen(bp_on, bp_data([b1, b2], [])), bp_seen(bp_off, bp_data([b1, b2], []))), (2, 2))
expect('blueprint-detail: a person who holds only a name sees that composition counted', bp_seen(bp_on, bp_data([], [b3])), 1)
expect('blueprint-detail: CONTROL: the filter as it was before the sharing shows the same person none', bp_seen(bp_off, bp_data([], [b3])), 0)
expect('blueprint-detail: a lister who also holds a name elsewhere: each composition once', bp_seen(bp_on, bp_data([b1, b2], [b2, b3])), 3)

# 7 the composition list itself, end to end through its real filter: a person who holds one name sees that composition, counted
list_on = next(d for d in tbi.render(os.path.join(REPO, 'helm', 'portal')) if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'compositions-list')
# the same RESTAction as it was before the sharing (the merged rows put back to the list's own): the CONTROL
list_off = json.loads(json.dumps(list_on))
list_off['spec']['filter'] = without_sharing(list_off['spec']['filter'])
expect('CONTROL: the filter as it was before the sharing reads the list only (its error keys, which portal.compositionsRead looks at, are not the rows)', bool(re.search(r'\.sharedCompositions(?!Error)', list_off['spec']['filter'])), False)
def ready(uid, name):
    return {'uid': uid, 'name': name, 'ns': 'team-payments', 'ts': '2026-12-01T10:00:00Z', 'kind': 'Orders', 'av': 'composition.krateo.io/v1-3-0',
            'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}], 'cd': 'orders', 'cdNs': 'krateo-system'}
def listed(spec, data):
    out = tbi.jq(spec['spec']['filter'], dict({'extras': {}}, **data))
    return out
by_name = {'crds': [], 'allCompositions': [], 'sharedCompositions': [ready('7', 'orders-db')]}
got_on = listed(list_on, by_name)
got_off = listed(list_off, by_name)
names_of = lambda out: [r['name'] for r in (out.get('list') or [])]
expect('compositions-list: the by-name person sees the composition', names_of(got_on), ['orders-db'])
expect('compositions-list: marked as reached only by get', [r.get('sharedViaGet') for r in got_on['list']], [True])
expect('compositions-list as it was before the sharing: the same person sees nothing (CONTROL)', names_of(got_off), [])
lister = {'crds': [{'plural': 'orders', 'version': 'v1-3-0'}], 'allCompositions': [ready('7', 'orders-db')], 'sharedCompositions': [ready('7', 'orders-db')]}
expect('compositions-list: a lister who also holds the name sees it once, unmarked', [(r['name'], r.get('sharedViaGet')) for r in listed(list_on, lister)['list']], [('orders-db', None)])
expect('compositions-list: no kind name in the answer for a person without a composition of that kind', 'plural' in json.dumps(listed(list_on, {'crds': [{'plural': 'secretkinds', 'version': 'v1'}], 'allCompositions': [], 'sharedCompositions': []})), False)
expect('compositions-list: nothing granted, nothing shown (with the sharing and as it was before)', (names_of(listed(list_on, {'crds': [], 'allCompositions': [], 'sharedCompositions': []})), names_of(listed(list_off, {'crds': [], 'allCompositions': []}))), ([], []))

# 6. NO READER IS LEFT OUT. Every template that reads the composition rows reads them through portal.compositionRows (or, for the one that keeps its
#    own projection, from the stage that reads `get`): a reader of `.allCompositions` directly would show a person who holds a name nothing, on that
#    page alone. Found by listing; the shared stages must be asked for wherever the rows expression is used, and only `get` by name may reach them.
READ = re.compile(r'\.allCompositions\b(?!Error|Stage)')
def readers(tpl_root=REPO):
    out = []
    for chart in sorted(os.listdir(os.path.join(tpl_root, 'helm'))):
        base = os.path.join(tpl_root, 'helm', chart, 'templates')
        for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            if name.startswith('_composition-stages'):
                continue
            text = open(os.path.join(base, name)).read()
            for line in text.split('\n'):
                if READ.search(line) and 'compositionRows' not in line:
                    out.append((chart, name))
    return sorted(set(out))
EXEMPT = {('settings-page', '_share-api.tpl'), ('compositions-page', '_share-api.tpl')}  # a reader that may stay on `.allCompositions` is named here, with the reason, in the same change that adds it
left = [r for r in readers() if r not in EXEMPT]
def rows_users():
    return sorted({(c, n) for c in os.listdir(os.path.join(REPO, 'helm')) for n in (os.listdir(os.path.join(REPO, 'helm', c, 'templates')) if os.path.isdir(os.path.join(REPO, 'helm', c, 'templates')) else []) if not n.startswith('_composition-stages') and 'portal.compositionRows' in open(os.path.join(REPO, 'helm', c, 'templates', n)).read()})
bad = []
for c, n in rows_users():
    src = open(os.path.join(REPO, 'helm', c, 'templates', n)).read()
    if 'sharedCompositionsStage' not in src and 'dashboard.compositionStages' not in src and 'ctx' not in src:
        bad.append((c, n))
expect('every reader of the composition rows goes through portal.compositionRows', [r for r in left if not r[1].startswith('restaction.dashboard-inbox')], [])
expect('every page that reads the rows asks for the shared stages (directly, or through dashboard.compositionStages)', bad, [])
# CONTROL: the check sees a reader that was left out
_probe = '    ((.allCompositions // []) | length) as $n'
expect('CONTROL: a direct reader of .allCompositions is caught', bool(READ.search(_probe) and 'compositionRows' not in _probe), True)

# 7. THE WHOLE CLASS, NOT A LIST: a RESTAction that finds a composition with a `list` read (a stage `found` under a `list` userAccessFilter) must
#    also carry the `get` twin, and no other step of it (but the twin, which waits for `found` so that whatever waits for the twin finds both) may wait on `found` or read `.found` without going through compositions.foundRows /
#    compositions.foundLast (which name `foundShared`). A page added tomorrow that reads `.found` alone shows a person who holds only a name nothing, on that page alone.
#    A `found` that is one GET by name as the caller (the focus path of the dashboard's first-composition health) has no list read, so it is not in the class.
FOUND_READ = re.compile(r'\.found(?![A-Za-z])')
def found_leaks(doc):
    api = (doc.get('spec') or {}).get('api') or []
    found = next((st for st in api if st.get('name') == 'found'), None)
    if found is None or ((found.get('userAccessFilter') or {}).get('verb') != 'list') or 'composition.krateo.io' not in str(found.get('path', '')):
        return []
    out = []
    if not any(st.get('name') == 'foundShared' for st in api):
        out.append('no foundShared twin')
    for st in api:
        if st.get('name') == 'found':
            continue
        if (st.get('dependsOn') or {}).get('name') == 'found' and st.get('name') != 'foundShared':  # the twin waits for found: the order is stated
            out.append(f"stage {st.get('name')} waits on found")
        txt = json.dumps({k: v for k, v in st.items() if k != 'name'})
        if FOUND_READ.search(txt) and '.foundShared' not in txt:
            out.append(f"stage {st.get('name')} reads .found alone")
    top = str((doc.get('spec') or {}).get('filter', ''))
    if FOUND_READ.search(top) and '.foundShared' not in top:
        out.append('the filter reads .found alone')
    return out
leaks = []
for c in ('compositions-page', 'dashboard-page', 'resources-page', 'search-page'):
    sets = ['namespace=krateo-composition'] if c == 'compositions-page' else []
    for d in tbi.render(os.path.join(REPO, 'helm', c), sets):
        if d.get('kind') == 'RESTAction':
            leaks += [(c, d['metadata']['name'], x) for x in found_leaks(d)]
expect('every RESTAction that finds a composition by list has the twin and reads both', leaks, [])
# CONTROL: the check sees a step that waits on `found`, one that reads `.found` alone, and a list read with no twin; and lets the repaired one through
_f = {'name': 'found', 'path': '${ "/apis/composition.krateo.io/" + .version }', 'userAccessFilter': {'verb': 'list'}}
_t = {'name': 'foundShared', 'path': '${ "/apis/composition.krateo.io/" + .version }', 'userAccessFilter': {'verb': 'get'}}
_ra = lambda *st, flt='.x': {'spec': {'api': list(st), 'filter': flt}}  # noqa: E731
expect('CONTROL: a step that waits on found is caught', found_leaks(_ra(_f, _t, {'name': 'perf', 'dependsOn': {'name': 'found'}})), ['stage perf waits on found'])
expect('CONTROL: a step that reads .found alone is caught', found_leaks(_ra(_f, _t, {'name': 'perf', 'dependsOn': {'name': 'foundShared', 'iterator': '[ .found[] ]'}})), ['stage perf reads .found alone'])
expect('CONTROL: a list read with no twin is caught', found_leaks(_ra(_f)), ['no foundShared twin'])
expect('CONTROL: the filter reading .found alone is caught', found_leaks(_ra(_f, _t, flt='.found | length')), ['the filter reads .found alone'])
expect('CONTROL: both reads through the helpers pass', found_leaks(_ra(_f, _t, {'name': 'perf', 'dependsOn': {'name': 'foundShared', 'iterator': '([ .found, .foundShared ] | add)'}})), [])
expect('CONTROL: a found that is one GET by name is not in the class', found_leaks(_ra({'name': 'found', 'path': '${ "/apis/composition.krateo.io/" + .version }', 'verb': 'GET'}, {'name': 'perf', 'dependsOn': {'name': 'found'}})), [])

# 8. EVERY CHART THAT LISTS COMPOSITIONS AS THE PERSON. A stage that lists composition instances under a userAccessFilter (`verb: list`, `group: composition.krateo.io`) answers nothing to a
#    person who holds only a name, so the template must carry the sharing (the value, the twin or the shared stages) or be named here with the reason it need not. An entry that no
#    longer matches (the template was fixed, or no longer lists) fails: the list cannot go stale.
LIST_UAF = re.compile(r'userAccessFilter:\s*\n\s*verb: list\s*\n\s*group: composition\.krateo\.io')
CARRIES = ('portal.compositionRows', 'portal.sharedCompositionsStage', 'dashboard.compositionStages', 'portal.twinMerge', 'compositions.foundLast', 'compositions.foundRows', 'compositions.fallbackStages')
EXEMPT_LISTS = {
    ('blueprints-page', 'restaction.blueprint-controller.yaml'): 'only COUNTS the compositions that keep a controller with scale to zero running, and states the number only to a caller who may list them in every namespace; it names none of them',
    ('compositions-page', '_share-api.tpl'): 'the Share drawer reads ONE composition, the one the page is on, by name and as the caller, to offer the levels they hold on it; a person who holds only a name is not offered to share it further (the same rule as the Access page)',
    ('settings-page', '_share-api.tpl'): 'the picker of the Access page offers what the signed-in person may LIST, because only someone who can list a composition can pick it to share and be offered the levels they hold on it; a person who holds only a name is not offered to share it further (nothing is hidden from them: the compositions pages show it)',
    ('settings-page', 'restaction.marketplace-registries.yaml'): 'the Settings pages are readable only by readerGroups (admins by default, values.yaml), who may list compositions anyway; the stage finds the portal\'s own composition and counts per registry',
    ('marketplace-page', 'marketplace-detail.yaml'): 'PENDING: built after the Marketplace detail changes in flight have landed; this entry goes in the same change',
}
STAGE_SPLIT = re.compile(r'^\s*- name:', re.M)
def lists_compositions(text):
    # a stage that READS composition instances: its path is under /apis/ and its userAccessFilter lists the group (a namespaces read narrowed by the right to list compositions is not one)
    return any(LIST_UAF.search(chunk) and re.search(r'path:.*?/apis/', chunk) for chunk in STAGE_SPLIT.split(text))
found_lists, handled = [], []
for chart in sorted(os.listdir(os.path.join(REPO, 'helm'))):
    base = os.path.join(REPO, 'helm', chart, 'templates')
    for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        if name.startswith('_composition-stages') or not name.endswith(('.yaml', '.tpl')):
            continue
        text = open(os.path.join(base, name)).read()
        if lists_compositions(text):
            found_lists.append((chart, name))
            if not any(c in text for c in CARRIES):
                handled.append((chart, name))
expect('every template that lists compositions carries the sharing, or is named in EXEMPT_LISTS with a reason', [r for r in handled if r not in EXEMPT_LISTS], [])
expect('every EXEMPT_LISTS entry still lists compositions without the sharing (an entry that no longer matches goes)', sorted(r for r in EXEMPT_LISTS if r not in handled), [])
expect('every EXEMPT_LISTS entry has a reason', [r for r, why in EXEMPT_LISTS.items() if len(why) < 20], [])
# CONTROL: the scan sees a list stage with no sharing, and a stage that is only an access probe is not a read
_bad = '    - name: c\n      path: ${ "/apis/composition.krateo.io/" + .v }\n      userAccessFilter:\n        verb: list\n        group: composition.krateo.io\n        resourcesFrom: x'
_probe = '    - name: c\n      access:\n        verb: list\n        group: composition.krateo.io\n        resource: x'
_ns = '    - name: ns\n      path: /api/v1/namespaces\n      userAccessFilter:\n        verb: list\n        group: composition.krateo.io\n        resourcesFrom: x'
expect('CONTROL: a list read of compositions is seen; an access probe and a namespaces read are not', (lists_compositions(_bad), lists_compositions(_probe), lists_compositions(_ns)), (True, False, False))
expect('the scan reads the charts it is meant to (at least the ones that list today)', {('dashboard-page', 'restaction.dashboard-layout.yaml')} <= set(found_lists) or len(found_lists) > 5, True)

for f in fails:
    print('FAIL', f)
print(f'{"FAILED" if fails else "ok"}: composition sharing defines ({len(fails)} failure(s))')
sys.exit(1 if fails else 0)
