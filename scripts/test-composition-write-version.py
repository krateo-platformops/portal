#!/usr/bin/env python3
"""A write to a composition never changes the version it is on.

core-provider stamps krateo.io/composition-version on every write with the version of the endpoint the request came
through (a MutatingAdmissionPolicy: label = request.requestKind.version), and the controller of each version looks after
the instances that carry ITS label (core-provider docs/design/composition-version-management.md, section 2). A Pause sent
through the version a page happened to read (the definition's, or the one in an old link) therefore moves an instance
that is still on another version: under a Manual upgrade policy, or while a move runs, it would silently upgrade it.

The address of a write (compositions.writeTarget, _composition-pick.tpl) is, the first that holds:
  (a) the composition's own label, when that version is served for the kind;
  (b) the version its own definition reports (else the one version all the definitions of the kind report);
  (c) the version the link names, when it was read;
  (d) the highest version read, by NUMBERS (v0-2-170 after v0-2-99), never by text.

This runs the chart's own jq over: the detail page (gvr, which feeds Pause, Delete, Sync now, Retry), the edit definition
(gvr, the version of the form's schema and values), the discovery stage that tells whether the label's version is served,
the list's rows (Pause, Resume, Delete in the table and the cards), the dashboard guide's Delete, and the numeric order of
the pick (which version a page SHOWS). CHART_DIR variables override the charts, so a control runs the same cases over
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
JQ = os.environ.get('JQ', 'jq')
CHARTS = {c: os.environ.get(c.upper().replace('-', '_') + '_DIR', os.path.join(REPO, 'helm', c))
          for c in ('compositions-page', 'portal', 'dashboard-page')}

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHARTS[chart], copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-compositions'], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, name, kind='RESTAction'):
    for d in docs:
        if d.get('metadata', {}).get('name') == name and d.get('kind') == kind:
            return d
    raise AssertionError(f'{name} not in the rendered chart')


def jq(program, data):
    # the program goes to jq as a FILE: the detail filter is near Linux's 128 KiB limit on one argument
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()[:600]}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


GROUP = 'composition.krateo.io'
OLD, NEW = 'v0-2-99', 'v0-2-170'


def comp(version, label=None, kind='K', cd='bp', cdns='ns-bp', name='x', ns='a', extra_labels=None):
    labels = {'krateo.io/composition-definition-name': cd, 'krateo.io/composition-definition-namespace': cdns}
    if label is not None:
        labels['krateo.io/composition-version'] = label
    labels.update(extra_labels or {})
    return {'apiVersion': f'{GROUP}/{version}', 'kind': kind, 'metadata': {'name': name, 'namespace': ns, 'labels': labels},
            'spec': {}, 'status': {}}


def crd(version, cd='bp', cdns='ns-bp', kind='K', plural='ks'):
    return {'plural': plural, 'version': version, 'kind': kind, 'group': GROUP, 'cdName': cd, 'cdNamespace': cdns}


def served(*pairs):
    return [{'servedVersion': v, 'kind': k} for v, k in pairs]


def scene(found, crds, labelserved=None, link=None, **more):
    d = {'name': 'x', 'namespace': 'a', 'found': found, 'crds': crds, 'labelserved': labelserved if labelserved is not None else []}
    # the blueprint's values schema is readable here (a person who lists the definitions): the form's values are the copy's own, as the schema names them
    props = {k: {'type': 'integer'} for k in ('a', 'onlyNew', 'onlyOld')}
    props['size'] = {'type': 'string'}
    d['jsonschema'] = {'data': {'values.schema.json': json.dumps({'type': 'object', 'properties': props})}}
    if link:
        d['apiVersion'], d['kind'] = link
    d.update(more)
    return d


detail_docs = render('compositions-page')
DETAIL = named(detail_docs, 'composition-detail')['spec']
EDIT = named(detail_docs, 'composition-editdef')['spec']
detail_stage = {s['name']: s for s in DETAIL['api']}
edit_stage = {s['name']: s for s in EDIT['api']}


def gvr_detail(d):
    return jq(DETAIL['filter'], d)['gvr']['apiVersion']


def gvr_edit(d):
    return jq(EDIT['filter'], d)['gvr']['apiVersion']


def both(label, d, want):
    check('detail: ' + label, gvr_detail(d), f'{GROUP}/{want}')
    check('edit form: ' + label, gvr_edit(d), f'{GROUP}/{want}')


# ---------------------------------------------------------------------------------------------
# 1. The rule, case by case. The page reads the composition through the definition's version (NEW) unless said otherwise.
# the reported case: Manual policy, the composition stays on OLD, the definition is on NEW: Pause goes to OLD.
both('label OLD, definition NEW, read at both (the old link): the label wins',
     scene([comp(NEW, OLD), comp(OLD, OLD)], [crd(NEW)], link=(f'{GROUP}/{OLD}', 'K')), OLD)
both('label OLD, read at NEW only, OLD discovered as served: the label wins',
     scene([comp(NEW, OLD)], [crd(NEW)], served((OLD, 'K'))), OLD)
both('label OLD but OLD is no longer served for the kind: the definition\'s version',
     scene([comp(NEW, OLD)], [crd(NEW)], served()), NEW)
both('label OLD, OLD served for another kind only: the definition\'s version',
     scene([comp(NEW, OLD)], [crd(NEW)], served((OLD, 'Other'))), NEW)
both('no label at all (an older cluster): the definition\'s version',
     scene([comp(NEW)], [crd(NEW)]), NEW)
both('an old link on a composition with no label: the definition\'s version, not the link\'s',
     scene([comp(NEW), comp(OLD)], [crd(NEW)], link=(f'{GROUP}/{OLD}', 'K')), NEW)
both('label NEW = what was read: no discovery needed',
     scene([comp(NEW, NEW)], [crd(NEW)]), NEW)
both('label that is not one path segment is never trusted',
     scene([comp(NEW, 'v0-2-99/../x')], [crd(NEW)], served(('v0-2-99/../x', 'K'))), NEW)
# two definitions of one kind, different versions (design doc section 3): the composition's own definition decides
two_defs = [crd(OLD, cd='foo-99', cdns='ns-bp'), crd(NEW, cd='foo-170', cdns='ns-bp')]
both('two definitions of one kind, no label: the owner definition\'s version (170)',
     scene([comp(NEW, None, cd='foo-170'), comp(OLD, None, cd='foo-170')], two_defs), NEW)
both('two definitions of one kind, no label: the owner definition\'s version (99)',
     scene([comp(NEW, None, cd='foo-99'), comp(OLD, None, cd='foo-99')], two_defs), OLD)
both('two definitions, owner unknown, no link: the highest by NUMBERS (170, not 99 by text)',
     scene([comp(NEW, None, cd=''), comp(OLD, None, cd='')], two_defs), NEW)
both('two definitions, owner unknown, the link names 99: the link',
     scene([comp(NEW, None, cd=''), comp(OLD, None, cd='')], two_defs, link=(f'{GROUP}/{OLD}', 'K')), OLD)
both('two definitions, owner unknown, the link names a version never read: the highest by numbers',
     scene([comp(NEW, None, cd=''), comp(OLD, None, cd='')], two_defs, link=(f'{GROUP}/v0-2-5', 'K')), NEW)
# no definition readable by the caller (a tenant): only what was read
both('no definition readable, no label: the link\'s version, as before',
     scene([comp(OLD), comp(NEW)], [], link=(f'{GROUP}/{OLD}', 'K')), OLD)
both('no definition readable, no label, no link: the highest read by numbers',
     scene([comp(OLD), comp(NEW)], []), NEW)

# A FAILED discovery read is not "OLD is no longer served": the label's version was never checked, so the address above is a guess and the
# page's writes are off (writeUnknown), the edit form is off with its own notice. An empty answer WITHOUT an error still falls back, as above.
STATUS = [{'code': 503, 'message': 'unavailable'}]
def unknown_detail(d): return jq(DETAIL['filter'], d)['writeUnknown']
def unread_edit(d): return jq(EDIT['filter'], d)['submitDisabled']
failed = scene([comp(NEW, OLD)], [crd(NEW)], labelservedError=STATUS)
check('discovery read FAILED, label OLD not read: the writes are off (detail)', unknown_detail(failed), True)
check('discovery read FAILED, label OLD not read: Save is off (edit form)', unread_edit(failed), True)
check('control: the same read answered empty, no error: the writes stay on (the definition\'s version)', unknown_detail(scene([comp(NEW, OLD)], [crd(NEW)], served())), False)
check('control: the same read answered, label served: the writes stay on', unknown_detail(scene([comp(NEW, OLD)], [crd(NEW)], served((OLD, 'K')))), False)
check('control: an error on a composition whose label was read: nothing to guess, the writes stay on', unknown_detail(scene([comp(NEW, NEW)], [crd(NEW)], labelservedError=STATUS)), False)
check('control: an error on a composition with no label: the writes stay on', unknown_detail(scene([comp(NEW)], [crd(NEW)], labelservedError=STATUS)), False)
check('control: a label that is not one path segment is never a version to wait for', unknown_detail(scene([comp(NEW, 'v0-2-99/../x')], [crd(NEW)], labelservedError=STATUS)), False)
check('control: the label read at the other version too (old link): the writes stay on', unknown_detail(scene([comp(NEW, OLD), comp(OLD, OLD)], [crd(NEW)], labelservedError=STATUS)), False)
# each write control follows the flag, with the reason
KEY = 'app.compositions.write.version-unknown'
def widget_out(name, path, out):
    w = named(detail_docs, name, 'Button')['spec']['widgetDataTemplate']
    e = next(x['expression'] for x in w if x['forPath'] == path)
    return jq(e.strip()[2:-1].strip() if e.strip().startswith('${') else e, out)
o_failed, o_ok = jq(DETAIL['filter'], failed), jq(DETAIL['filter'], scene([comp(NEW, OLD)], [crd(NEW)], served((OLD, 'K'))))
for what, name, reason in (('Pause', 'composition-detail-pause', 'disabledReasonKey'), ('Delete', 'composition-detail-delete', 'disabledReasonKey'),
                           ('Sync now', 'composition-detail-sync-now', 'tooltipKey')):
    check(f'{what}: off when the version could not be checked', widget_out(name, 'disabled', o_failed), True)
    check(f'{what}: the reason is the version sentence', widget_out(name, reason, o_failed), KEY)
    check(f'control {what}: on when it was checked', widget_out(name, 'disabled', o_ok), False)

# a composition that is not there: no address (the page's not-found state)
check('detail: nothing found gives no address', gvr_detail(scene([], [crd(NEW)])), '')

# ---------------------------------------------------------------------------------------------
# 2. Which version a page SHOWS follows the NUMBERS too (v0-2-170 after v0-2-99).
shown = jq(DETAIL['filter'], scene([comp(OLD, None), comp(NEW, None)], [crd(OLD), crd(NEW)], link=None))['detail']['apiVersion']
check('detail shows the highest version by numbers when nothing names one', shown, f'{GROUP}/{NEW}')

# ---------------------------------------------------------------------------------------------
# 3. The discovery stage `labelserved`: reads only a label that differs from the versions read, one read per distinct version.
for name, stages in (('detail', detail_stage), ('editdef', edit_stage)):
    if 'labelserved' not in stages:
        failures.append(name + ': no labelserved stage')
        continue
    st = stages['labelserved']
    check(name + ': labelserved waits for both reads of the composition (found, foundShared)', st['dependsOn']['name'], 'foundShared')
    it = st['dependsOn']['iterator']
    check(name + ': no name and namespace, no read', jq(it, {'found': [comp(NEW, OLD)]}), [])
    check(name + ': label differs from the version read: one read of that version',
          jq(it, scene([comp(NEW, OLD)], [])), [{'version': OLD}])
    check(name + ': label equals the version read: no read', jq(it, scene([comp(NEW, NEW)], [])), [])
    check(name + ': label equals another row\'s version of the same kind: no read', jq(it, scene([comp(NEW, OLD), comp(OLD, OLD)], [])), [])
    check(name + ': no label: no read', jq(it, scene([comp(NEW)], [])), [])
    check(name + ': a label that is not one path segment: no read', jq(it, scene([comp(NEW, 'a/b')], [])), [])
    check(name + ': path', st['path'], '${ "/apis/composition.krateo.io/" + .version }')
    doc = {'kind': 'APIResourceList', 'groupVersion': f'{GROUP}/{OLD}', 'resources': [{'name': 'ks', 'kind': 'K'}, {'name': 'ks/status', 'kind': 'K'}]}
    check(name + ': the answer names the kinds the version serves', jq(st['filter'], {'labelserved': doc}), [{'servedVersion': OLD, 'kind': 'K'}])
    check(name + ': a failed read answers nothing', jq(st['filter'], {'labelserved': 'not found'}), [])

# ---------------------------------------------------------------------------------------------
# 4. The edit form's schema is the one of the version it writes.
js = edit_stage['jsonschema']
check('editdef: the schema waits for the discovery', js['dependsOn']['name'], 'labelserved')
sc = scene([comp(NEW, OLD)], [crd(NEW)], served((OLD, 'K')))
check('editdef: the schema of the version the form writes (the label\'s), one read',
      [(r['version'], r['cdNamespace'], r['plural']) for r in jq(js['dependsOn']['iterator'], sc)], [(OLD, 'ns-bp', 'ks')])
sc = scene([comp(NEW, OLD)], [crd(NEW)], served())
check('editdef: label not served: the definition\'s version',
      [r['version'] for r in jq(js['dependsOn']['iterator'], sc)], [NEW])
sc = scene([comp(NEW, None, cd='foo-99')], [crd(OLD, cd='foo-99'), crd(NEW, cd='foo-170')])
check('editdef: two definitions: one read, the owner\'s namespace and version',
      [(r['version'], r['cdName']) for r in jq(js['dependsOn']['iterator'], sc)], [(OLD, 'foo-99')])

# ---------------------------------------------------------------------------------------------
# 5. The list: the row's apiVersion is the address of Pause, Resume and Delete (the table's menu and the cards).
portal = render('portal')
LIST = named(portal, 'compositions-list')['spec']
ls = {s['name']: s for s in LIST['api']}
check('list: labelServed waits for the rows that only get reaches too (sharedCompositions)', (ls.get('labelServed') or {'dependsOn': {}})['dependsOn'].get('name'), 'sharedCompositions')
rows = lambda lv: [{'uid': 'u', 'name': 'x', 'ns': 'a', 'ts': '2026-11-04T10:00:00Z', 'kind': 'K', 'av': f'{GROUP}/{NEW}', 'lv': lv,
                    'cd': 'bp', 'cdNs': 'ns-bp', 'conditions': []}]
it = (ls.get('labelServed') or {'dependsOn': {'iterator': '[]'}})['dependsOn']['iterator']
check('list: a label that differs from the version read: one read', jq(it, {'allCompositions': rows(OLD)}), [{'version': OLD}])
check('list: the label is the version read: no read', jq(it, {'allCompositions': rows(NEW)}), [])
check('list: no label: no read', jq(it, {'allCompositions': rows('')}), [])
check('list: the same label on many rows: one read', jq(it, {'allCompositions': rows(OLD) + rows(OLD)}), [{'version': OLD}])


stage = ls['allCompositions']['filter']
item = lambda ver, label: {'metadata': {'uid': 'u', 'name': 'x', 'namespace': 'a', 'labels': ({'krateo.io/composition-version': label} if label else {})},
                           'kind': 'K', 'apiVersion': f'{GROUP}/{ver}', 'status': {}}
proj = lambda ver, label: jq(stage, {'allCompositions': {'items': [item(ver, label)]}})[0]
check('list rows: a label equal to the version read adds nothing to the row', 'lv' in proj(NEW, NEW), False)
check('list rows: no label adds nothing to the row', 'lv' in proj(NEW, ''), False)
check('list rows: a label that differs travels as lv', proj(NEW, OLD).get('lv'), OLD)


def list_av(lv, ls_rows):
    out = jq(LIST['filter'], {'allCompositions': rows(lv), 'labelServed': ls_rows, 'cds': [{'ns': 'ns-bp', 'name': 'bp', 'target': '', 'plural': 'ks'}], 'status': 'all'})
    return out['filtered'][0]['apiVersion']


check('list: label OLD served for the kind: the row writes through OLD', list_av(OLD, served((OLD, 'K'))), f'{GROUP}/{OLD}')
check('list: label OLD not served: the version read', list_av(OLD, served()), f'{GROUP}/{NEW}')
check('list: label OLD served for another kind: the version read', list_av(OLD, served((OLD, 'Other'))), f'{GROUP}/{NEW}')
check('list: no label: the version read', list_av('', []), f'{GROUP}/{NEW}')
check('list: label = the version read: that version', list_av(NEW, []), f'{GROUP}/{NEW}')

def list_flags(lv, ls_rows, **more):
    d = {'allCompositions': rows(lv), 'labelServed': ls_rows, 'cds': [{'ns': 'ns-bp', 'name': 'bp', 'target': '', 'plural': 'ks'}], 'status': 'all'}
    d.update(more)
    r = jq(LIST['filter'], d)['filtered'][0]
    return (r['canPause'], r['canResume'])


check('list: label OLD, discovery read FAILED: Pause and Resume are not offered', list_flags(OLD, [], labelServedError=STATUS), (False, False))
check('control list: label OLD, discovery answered empty (no error): Pause is offered, through the version read', list_flags(OLD, served()), (True, False))
check('control list: label OLD served: Pause is offered', list_flags(OLD, served((OLD, 'K')), labelServedError=STATUS), (True, False))
check('control list: an error and no label: Pause is offered', list_flags('', [], labelServedError=STATUS), (True, False))

# the table and the cards send their row's apiVersion, the link keeps the version read
comp_docs = detail_docs
for w in ('compositions-table', 'compositions-cards'):
    pass

# ---------------------------------------------------------------------------------------------
# 6. The dashboard's Delete on the first-composition card.
dash = render('dashboard-page')
GUIDE = named(dash, 'dashboard-guide')['spec']
gs = {s['name']: s for s in GUIDE['api']}
check('guide: labelServed waits for the rows that only get reaches too (sharedCompositions)', (gs.get('labelServed') or {'dependsOn': {}})['dependsOn'].get('name'), 'sharedCompositions')
fc = next(d for d in dash if d.get('metadata', {}).get('name') == 'dashboard-fc-delete')
refs = fc['spec']['resourcesRefsTemplate']
check('guide: the Delete card writes through writeAv', refs[0]['template']['apiVersion'], '${ .first.writeAv }')

# the card's Delete is off, with the reason, when the version could not be checked
fcw = fc['spec']['widgetDataTemplate']
fc_expr = lambda path: next(x['expression'] for x in fcw if x['forPath'] == path)
fc_eval = lambda path, first: jq(fc_expr(path).strip()[2:-1].strip(), {'first': first})
check('guide card: Delete off when writeUnknown', fc_eval('disabled', {'may': {'delete': True}, 'writeUnknown': True}), True)
check('guide card: ... with the version sentence', fc_eval('disabledReasonKey', {'may': {'delete': True}, 'writeUnknown': True}), 'app.compositions.write.version-unknown')
check('control guide card: Delete on when it was checked', fc_eval('disabled', {'may': {'delete': True}, 'writeUnknown': False}), False)
check('control guide card: a denied Delete keeps its own reason', fc_eval('disabledReasonKey', {'may': {'delete': False}, 'writeUnknown': True}), 'app.compositions.edit.denied')

# ---------------------------------------------------------------------------------------------
# 7. The edit form shows the values of the version it WRITES through. A read through another version leaves out the fields only
#    the newer version has, and the API server fills in the defaults of the address on a write: the form must never carry the
#    other version's copy. One extra read (stage wfound), none when the list already holds the copy at the write version.
def withspec(c, spec):
    c = json.loads(json.dumps(c))
    c['spec'] = spec
    return c


def form(d):
    return jq(EDIT['filter'], d)


wf = edit_stage.get('wfound')
check('editdef values: a stage reads the composition at the write version', wf is not None, True)
wfit = (wf or {'dependsOn': {'iterator': '[]'}})['dependsOn']['iterator']

# a field only the NEWER version has: the composition is on NEW, the link reads it through OLD
sc = scene([withspec(comp(OLD, NEW), {'a': 1})], [crd(NEW)], served((NEW, 'K')), link=(f'{GROUP}/{OLD}', 'K'),
           wfound=[withspec(comp(NEW, NEW), {'a': 1, 'onlyNew': 2})])
check('editdef values: a field only the newer version has is in the form', form(sc)['values'], {'a': 1, 'onlyNew': 2})
check('editdef values: ... and it is read once, at the write version', jq(wfit, sc), [{'version': NEW, 'plural': 'ks'}])

# a field only the OLDER version has: the composition is on OLD, the definition reads it through NEW
sc = scene([withspec(comp(NEW, OLD), {'a': 1})], [crd(NEW)], served((OLD, 'K')),
           wfound=[withspec(comp(OLD, OLD), {'a': 1, 'onlyOld': 3})])
check('editdef values: a field only the older version has is in the form', form(sc)['values'], {'a': 1, 'onlyOld': 3})

# a field with another default in each version: what the OTHER version holds for it never reaches the form
sc = scene([withspec(comp(NEW, OLD), {'a': 1, 'size': 'new-default'})], [crd(NEW)], served((OLD, 'K')),
           wfound=[withspec(comp(OLD, OLD), {'a': 1})])
check('editdef values: the other version\'s default is not in the form', form(sc)['values'], {'a': 1})
check('editdef values: ... and Save stays on', form(sc).get('submitDisabled'), False)

# the list already holds the copy at the write version: that copy, no extra read
sc = scene([withspec(comp(NEW, NEW), {'a': 1, 'onlyNew': 2}), withspec(comp(OLD, NEW), {'a': 1})], [crd(NEW)], served())
check('editdef values: the copy already read at the write version is the one shown', form(sc)['values'], {'a': 1, 'onlyNew': 2})
check('editdef values: ... and nothing more is read', jq(wfit, sc), [])
check('editdef values: no name and namespace, no read', jq(wfit, {'found': [comp(NEW, OLD)], 'crds': [crd(NEW)]}), [])

# no copy at the write version: no values, the sentence, and no Save
sc = scene([withspec(comp(NEW, OLD), {'a': 1})], [crd(NEW)], served((OLD, 'K')), wfound=[])
out = form(sc)
check('editdef values: unreadable: no values', out['values'], {})
check('editdef values: unreadable: no fields', out['schemaSpec'], {})
check('editdef values: unreadable: Save is off', out.get('submitDisabled'), True)
check('editdef values: unreadable: the sentence', [n.get('type') for n in out.get('notices', [])], ['warning'])
sc = scene([], [crd(NEW)], served())
check('editdef values: no such composition: not "unreadable"', form(sc).get('submitDisabled'), False)

# the stage's own answer: only this composition, only the list's items
if wf:
    items = {'items': [withspec(comp(OLD, OLD), {'a': 1}), withspec(comp(OLD, OLD, name='y'), {'a': 2})]}
    got = jq(wf['filter'], {'extras': {'name': 'x', 'namespace': 'a'}, 'wfound': items})
    check('editdef values: the stage keeps this composition only', [i['metadata']['name'] for i in got], ['x'])
    check('editdef values: a failed read answers nothing', jq(wf['filter'], {'extras': {'name': 'x', 'namespace': 'a'}, 'wfound': 'not found'}), [])
    check('editdef values: the stage path', wf['path'], '${ "/apis/composition.krateo.io/" + .version + "/" + .plural }')

# ---------------------------------------------------------------------------------------------
# 8. A person who holds `get` on ONE composition by name. The `list` reads answer them nothing (found, wfound are empty, the
#    CompositionDefinitions are not theirs to list: crds is empty); what they have is the by-name read (foundShared, the copy
#    at the write version in wfoundShared) and the kind from discovery (namedkind: plural, version, kind, group, no definition).
def kind_row(version, kind='K', plural='ks'):
    return {'plural': plural, 'version': version, 'kind': kind, 'group': GROUP, 'cdName': '', 'cdNamespace': ''}


def byname(found_shared, named=None, labelserved=None, link=None, **more):
    d = {'name': 'x', 'namespace': 'a', 'found': [], 'foundShared': found_shared, 'crds': [], 'namedkind': named if named is not None else [kind_row(NEW)],
         'labelserved': labelserved if labelserved is not None else []}
    # no ConfigMap for this person: the kind's schema comes from the cluster's OpenAPI document, one entry per served version, which names the same fields
    props = {k: {'type': 'integer'} for k in ('a', 'onlyNew', 'onlyOld')}
    props['size'] = {'type': 'string'}
    d['openapi'] = {'components': {'schemas': {f'v{i}': {'x-kubernetes-group-version-kind': [{'group': GROUP, 'version': v, 'kind': 'K'}],
                                                         'properties': {'spec': {'type': 'object', 'properties': props}}}
                                               for i, v in enumerate((NEW, OLD))}}}
    if link:
        d['apiVersion'], d['kind'] = link
    d.update(more)
    return d


both('by name: label OLD, read at NEW only, OLD served: the label wins',
     byname([comp(NEW, OLD)], labelserved=served((OLD, 'K'))), OLD)
both('by name: label OLD but not served any more: the version the discovery names',
     byname([comp(NEW, OLD)], labelserved=served()), NEW)
both('by name: no label: the version the discovery names',
     byname([comp(NEW)]), NEW)

# the discovery reads the label's version for a person who holds the composition by name only
for name, stages in (('detail', detail_stage), ('editdef', edit_stage)):
    it = stages['labelserved']['dependsOn']['iterator']
    check(name + ' by name: the label\'s version is read from foundShared', jq(it, byname([comp(NEW, OLD)])), [{'version': OLD}])

wfs = edit_stage.get('wfoundShared')
check('editdef by name: a stage reads the copy at the write version under get by name', wfs is not None, True)
if wfs:
    check('editdef by name: it waits for the discovery', wfs['dependsOn']['name'], 'labelserved')
    check('editdef by name: it is read under get, by name', (wfs.get('userAccessFilter') or {}).get('verb'), 'get')
    check('editdef by name: ... keyed on the item\'s own name', (wfs.get('userAccessFilter') or {}).get('nameFrom'), '.metadata.name')
    check('editdef by name: the list stage stays under list', (wf or {}).get('userAccessFilter', {}).get('verb'), 'list')
    check('editdef by name: both reads have the same iterator', wfs['dependsOn']['iterator'], (wf or {})['dependsOn']['iterator'])
    sc = byname([withspec(comp(OLD, NEW), {'a': 1})], labelserved=served((NEW, 'K')), link=(f'{GROUP}/{OLD}', 'K'))
    check('editdef by name: read once, at the write version, plural from the discovery', jq(wfs['dependsOn']['iterator'], sc), [{'version': NEW, 'plural': 'ks'}])
    sc = byname([withspec(comp(NEW, NEW), {'a': 1})], labelserved=served())
    check('editdef by name: the copy already read at the write version: nothing more is read', jq(wfs['dependsOn']['iterator'], sc), [])
    got = jq(wfs['filter'], {'extras': {'name': 'x', 'namespace': 'a'}, 'wfoundShared': {'items': [withspec(comp(NEW, NEW), {'a': 1}), withspec(comp(NEW, NEW, name='y'), {'a': 2})]}})
    check('editdef by name: the stage keeps this composition only', [i['metadata']['name'] for i in got], ['x'])

# the form shows the values of the write version, the same as for a person who can list
sc = byname([withspec(comp(OLD, NEW), {'a': 1})], labelserved=served((NEW, 'K')), link=(f'{GROUP}/{OLD}', 'K'),
            wfoundShared=[withspec(comp(NEW, NEW), {'a': 1, 'onlyNew': 2})])
check('editdef by name: a field only the newer version has is in the form', form(sc)['values'], {'a': 1, 'onlyNew': 2})
sc = byname([withspec(comp(NEW, OLD), {'a': 1, 'size': 'new-default'})], labelserved=served((OLD, 'K')),
            wfoundShared=[withspec(comp(OLD, OLD), {'a': 1})])
check('editdef by name: the other version\'s default is not in the form', form(sc)['values'], {'a': 1})
check('editdef by name: ... and Save stays on', form(sc).get('submitDisabled'), False)
sc = byname([withspec(comp(NEW, OLD), {'a': 1})], labelserved=served((OLD, 'K')), wfoundShared=[])
out = form(sc)
check('editdef by name: no copy at the write version: no values', out['values'], {})
check('editdef by name: ... Save is off', out.get('submitDisabled'), True)

if failures:
    print('FAIL: composition write version')
    for f in failures:
        print(' -', f)
    raise SystemExit(1)
print('ok: composition write version (0 failures)')
