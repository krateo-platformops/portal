#!/usr/bin/env python3
"""test-composition-shared-detail: a person who holds `get` on ONE composition by name can open its page.

The detail page's reads (composition-detail, -catalog, -editdef, -events, -values and the resources steps) find the composition with a `list`
read. Each carries a twin stage `foundShared` under `get` by name and reads both, on every install (there is no switch). This renders
compositions-page and checks, over the charts' own jq:

  1. foundShared is `get` by name over the same kinds as `found`, and the dependents wait on it.
  2. The person with one name (no CompositionDefinition of their own, the kind only from the link): list -> open -> a page with content.
     The page is neither gone nor unreadable, the header names the composition, the values card has its rows, the edit form resolves the
     composition (so Edit values is the form's own PATCH by name: offered only where the caller may patch it).
  3. The same person with the filter as it was before the sharing (its `found` read only) gets "unreadable" (CONTROL: the test sees the difference).
  4. A person who may list is unchanged: the composition is found once, by either read.

Usage: test-composition-shared-detail.py. Needs helm and jq. Exit code = failed checks.
"""
import importlib.util, json, os, re, sys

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

CHART = os.path.join(REPO, 'helm', 'compositions-page')
on = tbi.render(CHART, ['namespace=krateo-composition'])
# THE CONTROL: the same charts as they were before the sharing. The rows expression goes back to `.found`, the twin stage is dropped and what waited on it waits on `found`.
_pick = open(os.path.join(REPO, 'helm', 'compositions-page', 'templates', '_composition-pick.tpl')).read()
FOUND_ROWS = re.search(r'define "compositions.foundRows" -}}\n(.*?)\n\{\{- end -\}\}', _pick, re.S).group(1)
def before_sharing(docs):
    def walk(o):
        if isinstance(o, str):
            return o.replace(FOUND_ROWS, '.found')
        if isinstance(o, list):
            return [walk(x) for x in o if not (isinstance(x, dict) and x.get('name') == 'foundShared')]
        if isinstance(o, dict):
            d = {k: walk(v) for k, v in o.items()}
            if d.get('name') == 'foundShared' and 'path' not in d:
                d['name'] = 'found'
            return d
        return o
    return walk(docs)
off = before_sharing(on)
def ra(ds, name):
    return next(d for d in ds if d.get('kind') == 'RESTAction' and d['metadata']['name'] == name)['spec']
RAS = ['composition-detail', 'composition-detail-catalog', 'composition-editdef', 'composition-events', 'composition-values']

for name in RAS:
    a_on = ra(on, name)
    n_on = [s['name'] for s in a_on['api']]
    expect(f'{name} on: foundShared follows found', n_on.index('foundShared'), n_on.index('found') + 1)
    f_on = next(s for s in a_on['api'] if s['name'] == 'foundShared'); f_list = next(s for s in a_on['api'] if s['name'] == 'found')
    uaf = f_on['userAccessFilter']
    expect(f'{name}: foundShared is get by name', (uaf['verb'], uaf['nameFrom'], uaf['namespaceFrom'], uaf['group']), ('get', '.metadata.name', '.metadata.namespace', 'composition.krateo.io'))
    expect(f'{name}: found stays a list read', f_list['userAccessFilter']['verb'], 'list')
    expect(f'{name}: foundShared searches the same kinds as found, after it', (f_on['dependsOn'], f_on['path'], uaf['resourcesFrom']), ({'name': 'found', 'iterator': f_list['dependsOn']['iterator']}, f_list['path'], f_list['userAccessFilter']['resourcesFrom']))
    expect(f'{name}: foundShared keeps only the named composition, from its own answer', '.foundShared' in f_on['filter'] and '.found.items' not in f_on['filter'], True)
    waits = [s['dependsOn']['name'] for s in a_on['api'] if s['name'] != 'foundShared' and s.get('dependsOn', {}).get('name') in ('found', 'foundShared')]
    expect(f'{name} on: every dependent of the composition waits on foundShared', set(waits) <= {'foundShared'}, True)

live = {'kind': 'Orders', 'apiVersion': 'composition.krateo.io/v1-3-0', 'metadata': {'name': 'orders-db', 'namespace': 'team-payments', 'uid': 'u1', 'creationTimestamp': '2026-12-01T10:00:00Z',
        'labels': {'krateo.io/composition-definition-name': 'orders', 'krateo.io/composition-definition-namespace': 'krateo-system'}},
        'spec': {'name': 'orders-db', 'tier': 'large'}, 'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}], 'managed': []}}
named_kind = [{'plural': 'orders', 'version': 'v1-3-0'}]
ASKED = {'name': 'orders-db', 'namespace': 'team-payments'}

def run(ds, name, data):
    return tbi.jq(ra(ds, name)['filter'], dict(ASKED, **data))

# 3 the person with one name: no CompositionDefinition of their own (crds empty), the kind from the link (namedkind), found empty, foundShared has it
by_name = {'crds': [], 'namedkind': named_kind, 'found': [], 'foundShared': [live]}
out = run(on, 'composition-detail', by_name)
expect('by name: the page is not gone', (out.get('gone'), out.get('unreadable')), (False, False))
expect('by name: the page names the composition', 'orders-db' in json.dumps(out), True)
expect('by name: the composition is in the answer (its Ready condition reaches the page)', 'Available' in json.dumps(out) or 'Ready' in json.dumps(out), True)
# 4 the same person with the filter as it was before the sharing: unreadable
# the access stage answered no: before the sharing the by-name person had no list right on the kind, so the page said it could not read it
refused = [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': 'orders', 'namespace': 'team-payments', 'allowed': False}]
out_off = run(off, 'composition-detail', {'crds': [], 'namedkind': named_kind, 'found': [], 'mayGet': refused})
expect('by name, before the sharing: unreadable (CONTROL)', (out_off.get('gone'), out_off.get('unreadable')), (False, True))
# 5 a lister: found once, whichever read answers
for label, data in (('list read only', {'crds': [{'plural': 'orders', 'version': 'v1-3-0', 'group': 'composition.krateo.io', 'kind': 'Orders'}], 'found': [live], 'foundShared': []}),
                    ('both reads', {'crds': [{'plural': 'orders', 'version': 'v1-3-0', 'group': 'composition.krateo.io', 'kind': 'Orders'}], 'found': [live], 'foundShared': [live]})):
    o = run(on, 'composition-detail', data)
    expect(f'lister, {label}: not gone, not unreadable', (o.get('gone'), o.get('unreadable')), (False, False))
expect('lister, both reads: the same page as with the list read only', run(on, 'composition-detail', {'crds': [{'plural': 'orders', 'version': 'v1-3-0', 'group': 'composition.krateo.io', 'kind': 'Orders'}], 'found': [live], 'foundShared': [live]}),
       run(on, 'composition-detail', {'crds': [{'plural': 'orders', 'version': 'v1-3-0', 'group': 'composition.krateo.io', 'kind': 'Orders'}], 'found': [live], 'foundShared': []}))

# the values and the edit form resolve the composition for the person with one name
vals_in = dict(by_name, jsonschema={'data': {'values.schema.json': json.dumps({'type': 'object', 'properties': {'name': {'type': 'string'}, 'tier': {'type': 'string'}}})}})
vals = run(on, 'composition-values', vals_in)
expect('by name: the values card has rows', len(vals.get('rows') or []) > 0, True)
vals_off = run(off, 'composition-values', dict(by_name, found=[]))
expect('by name, before the sharing: no rows (CONTROL)', len(vals_off.get('rows') or []), 0)
edit = run(on, 'composition-editdef', dict(vals_in, crds=[{'plural': 'orders', 'version': 'v1-3-0', 'group': 'composition.krateo.io', 'kind': 'Orders'}]))
expect('by name: the edit form resolves the composition (its name reaches the form)', 'orders-db' in json.dumps(edit), True)
expect('by name: the form is given the composition to PATCH (gvr)', (edit.get('gvr') or {}).get('name'), 'orders-db')
form = next(d for d in on if d.get('kind') == 'Form' and d['metadata']['name'] == 'composition-edit')
patch = [r['template'] for r in form['spec']['resourcesRefsTemplate'] if r.get('template', {}).get('verb') == 'PATCH']
expect('Edit values: the form PATCHes the one composition by its own name (the apiserver and snowplow allow it only where the caller may patch it)', [(r.get('name'), r.get('namespace'), r.get('verb')) for r in patch], [('${ .gvr.name }', '${ .gvr.namespace }', 'PATCH')])


# THE PERFORMANCE READ AND "SYNC NOW" FOR THE PERSON WITH ONE NAME. Both gate on the composition having been found: they wait on the last composition read
# and read both, so a person who holds only a name gets them; the list-only reader gets exactly what it got before; the control is the filter as it was before.
def stage(ds, rname, sname):
    return next((s for s in ra(ds, rname)['api'] if s['name'] == sname), None)
perf_on, perf_off = stage(on, 'composition-reconcile-perf', 'perf'), stage(off, 'composition-reconcile-perf', 'perf')  # perf_off: the control, as it was before the sharing
expect('perf on: waits on foundShared', perf_on['dependsOn']['name'], 'foundShared')
expect('perf on: the twin is get by name', (stage(on, 'composition-reconcile-perf', 'foundShared') or {}).get('userAccessFilter', {}).get('verb'), 'get')
shared_row = [{'name': 'orders-db', 'namespace': 'team-payments'}]
expect('perf by name: asks for the one composition', tbi.jq(perf_on['dependsOn']['iterator'], {'found': [], 'foundShared': shared_row}), [{'n': 'orders-db', 'ns': 'team-payments'}])
expect('perf lister: the same ask from the list read only, and once when both reads reach it', (tbi.jq(perf_on['dependsOn']['iterator'], {'found': shared_row, 'foundShared': []}), tbi.jq(perf_on['dependsOn']['iterator'], {'found': shared_row, 'foundShared': shared_row})), ([{'n': 'orders-db', 'ns': 'team-payments'}],) * 2)
expect('perf by name, as it was before the sharing: nothing asked (CONTROL)', tbi.jq(perf_off['dependsOn']['iterator'], {'found': [], 'foundShared': shared_row}), [])
may_on, may_off = stage(on, 'composition-detail', 'maySync'), stage(off, 'composition-detail', 'maySync')
expect('maySync: waits on foundShared', may_on['dependsOn']['name'], 'foundShared')
sync_in = {'name': 'orders-db', 'namespace': 'team-payments', 'crds': [], 'namedkind': [{'plural': 'orders', 'version': 'v1-3-0', 'group': 'composition.krateo.io', 'kind': 'Orders'}]}
want_sync = [{'plural': 'orders', 'namespace': 'team-payments', 'name': 'orders-db'}]
expect('maySync by name: asks about the one composition', tbi.jq(may_on['dependsOn']['iterator'], dict(sync_in, found=[], foundShared=[live])), want_sync)
expect('maySync lister: the same from the list read only', tbi.jq(may_on['dependsOn']['iterator'], dict(sync_in, found=[live], foundShared=[])), want_sync)
expect('maySync by name, as it was before the sharing: nothing asked (CONTROL)', tbi.jq(may_off['dependsOn']['iterator'], dict(sync_in, found=[], foundShared=[live])), [])


# THE EDIT FORM'S SCHEMA FOR THE PERSON WITH ONE NAME. They cannot list CompositionDefinitions, so the ConfigMap stage never ran for them. The schema is then read from
# the apiserver's own OpenAPI document of the version (every signed-in caller may read it), only when no ConfigMap schema came.
SPEC = {'type': 'object', 'properties': {'name': {'type': 'string', 'title': 'Name'}, 'replicas': {'type': 'integer', 'minimum': 1, 'default': 2, 'description': 'How many.'},
        'global': {'type': 'object', 'properties': {'compositionName': {'type': 'string'}, 'imageRegistry': {'type': 'string'}}}}, 'required': ['name']}
GVK = lambda kind: [{'group': 'composition.krateo.io', 'version': 'v1-3-0', 'kind': kind}]
OPENAPI = {'openapi': '3.0.0', 'components': {'schemas': {
    'io.krateo.composition.v1-3-0.Orders': {'type': 'object', 'x-kubernetes-group-version-kind': GVK('Orders'), 'properties': {'apiVersion': {'type': 'string'}, 'spec': SPEC, 'status': {'type': 'object'}}},
    'io.krateo.composition.v1-3-0.OrdersList': {'type': 'object', 'x-kubernetes-group-version-kind': GVK('OrdersList'), 'properties': {'items': {'type': 'array'}}},
    'io.krateo.composition.v1-3-0.Other': {'type': 'object', 'x-kubernetes-group-version-kind': GVK('Other'), 'properties': {'spec': {'type': 'object', 'properties': {'zzz': {'type': 'string'}}}}}}}}
NAMED = [{'plural': 'orders', 'version': 'v1-3-0', 'kind': 'Orders', 'group': 'composition.krateo.io'}]
by_name_edit = {'crds': [], 'namedkind': NAMED, 'found': [], 'foundShared': [live], 'openapi': OPENAPI}
oe = run(on, 'composition-editdef', by_name_edit)
props = (oe.get('schemaSpec') or {}).get('properties') or {}
expect('by name, no ConfigMap: the form has the blueprint fields from the apiserver OpenAPI', sorted(props), ['global', 'name', 'replicas'])
expect('by name, no ConfigMap: titles, defaults and bounds come across; a text that has a value is no longer required (left empty it keeps its value)', ((props.get('name') or {}).get('title'), (props.get('replicas') or {}).get('default'), (props.get('replicas') or {}).get('minimum'), (oe.get('schemaSpec') or {}).get('required')), ('Name', 2, 1, None))
expect('by name, no ConfigMap: a free text is writeOnly (unknown counts as secret)', (props.get('name') or {}).get('writeOnly'), True)
expect('by name, no ConfigMap: the controller\'s own global keys are still removed, the user\'s stay', sorted(((props.get('global') or {}).get('properties') or {})), ['imageRegistry'])
expect('by name, no ConfigMap: another kind\'s schema is not used', 'zzz' in json.dumps(oe.get('schemaSpec')), False)
expect('by name, no ConfigMap: the form is given the plural to PATCH (from the kind the link names)', (oe.get('gvr') or {}).get('resource'), 'orders')
expect('by name, no ConfigMap: the text values are NOT in the answer (unknown counts as secret)', ('orders-db' in json.dumps(oe.get('values')), 'large' in json.dumps(oe.get('values'))), (False, False))
step = next(x for x in ra(on, 'composition-editdef')['api'] if x['name'] == 'openapi')
expect('the openapi step waits on the ConfigMap step and dials the version\'s own document', (step['dependsOn']['name'], step['path'], step.get('continueOnError')), ('jsonschema', '${ "/openapi/v3/apis/" + .group + "/" + .version }', True))
asked = dict(ASKED, crds=[], namedkind=NAMED, found=[], foundShared=[live])
expect('the openapi step reads the version of the composition found, when no ConfigMap schema came', tbi.jq(step['dependsOn']['iterator'], asked), [{'group': 'composition.krateo.io', 'version': 'v1-3-0'}])
expect('the openapi step makes no call when the ConfigMap gave the schema', tbi.jq(step['dependsOn']['iterator'], dict(asked, jsonschema={'data': {'values.schema.json': '{}'}})), [])
expect('the openapi step makes no call when no composition was found', tbi.jq(step['dependsOn']['iterator'], dict(asked, foundShared=[])), [])
expect('the openapi step reads only a composition.krateo.io version', tbi.jq(step['dependsOn']['iterator'], dict(asked, foundShared=[dict(live, apiVersion='apps/v1')])), [])
# the ConfigMap wins when it came
cm = run(on, 'composition-editdef', dict(by_name_edit, jsonschema={'data': {'values.schema.json': json.dumps({'type': 'object', 'properties': {'fromcm': {'type': 'string'}}})}}))
expect('a ConfigMap schema wins over the OpenAPI one', sorted(((cm.get('schemaSpec') or {}).get('properties') or {})), ['fromcm'])
# a lister who also gets the OpenAPI document keeps reading the ConfigMap's schema; the plural still comes from their own definitions
lister = run(on, 'composition-editdef', dict(vals_in, crds=[{'plural': 'orders', 'version': 'v1-3-0', 'group': 'composition.krateo.io', 'kind': 'Orders'}], openapi=OPENAPI))
expect('a lister with a ConfigMap schema: the ConfigMap\'s fields', sorted(((lister.get('schemaSpec') or {}).get('properties') or {})), ['name', 'tier'])
# CONTROL: a filter without the fallback leaves the by-name form empty
bad = ra(on, 'composition-editdef')['filter'].replace('elif $fromOpenapi != null then', 'elif false then')
expect('CONTROL: without the fallback the by-name form has no fields', len((tbi.jq(bad, dict(ASKED, **by_name_edit)).get('schemaSpec') or {}).get('properties') or {}), 0)

# the resources steps (the Resources card and graph read the composition's children through them)
r_off, r_on = ra(off, 'composition-resources'), ra(on, 'composition-resources')
rn_on = [x['name'] for x in r_on['api']]
expect('resources on: foundShared follows found, get by name', (rn_on[rn_on.index('found') + 1], next(x for x in r_on['api'] if x['name'] == 'foundShared')['userAccessFilter']['verb'], next(x for x in r_on['api'] if x['name'] == 'foundShared')['userAccessFilter']['nameFrom']), ('foundShared', 'get', '.metadata.name'))
expect('resources on: the later steps wait on foundShared', [x['dependsOn']['name'] for x in r_on['api'] if x['name'] in ('apiresources', 'resources')], ['foundShared', 'foundShared'])
row = {'_cn': 'orders-db', '_cns': 'team-payments', '_rns': 'team-payments', '_name': 'cm', '_kind': 'configmaps', '_grp': 'core', '_ver': 'v1', '_cluster': False, '_getpath': '/api/v1/namespaces/team-payments/configmaps/cm', '_wh': True, '_whMsg': '',
       '_capi': 'composition.krateo.io/v1-3-0', '_ckind': 'Orders'}
res_step = next(x for x in r_on['api'] if x['name'] == 'resources')
it = res_step['dependsOn']['iterator']
via_shared = tbi.jq(it, dict(ASKED, found=[], foundShared=[row]))
expect('resources on: the children of a composition found only through get are fetched', len(via_shared), 1)
expect('resources on: the same children when the list read found it', tbi.jq(it, dict(ASKED, found=[row], foundShared=[])), via_shared)

expect('resources on: a composition both reads found is fetched once, not twice', len(tbi.jq(it, dict(ASKED, found=[row], foundShared=[row]))), 1)

for f in fails:
    print('FAIL', f)
print(f'{"FAILED" if fails else "ok"}: composition detail shared ({len(fails)} failure(s))')
sys.exit(1 if fails else 0)
