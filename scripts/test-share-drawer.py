#!/usr/bin/env python3
"""test-share-drawer: the Share drawer on a composition's own page writes exactly what the Access page's form writes.

The drawer (compositions-page: menu entry composition-detail-share, flex composition-share-panel, form composition-share) is NOT a second copy of the Access
page's form: both render ONE define (share.form / share.api, in settings-page/_share-*.tpl, copied byte-identical into compositions-page by
scripts/test-copied-helpers.py). What differs is only what the page fixes: the composition (from the address), no blueprint scope. This test holds that
line, over the charts' own rendered objects and jq:

  1. THE WRITES. For the same person, level and composition, the Role and RoleBinding the drawer would write are, object by object, the ones the Access
     page would write: the same ops, the same `when`, and every override of every op evaluated on the submitted values gives the same value. The
     drawer's submit has no `scope`, `kind` or `kindRights` (they are not drawn), and still writes the chosen-composition pair and never the blueprint pair.
  2. WHAT THE DRAWER OFFERS. The read lists the ONE composition the page names (a field selector on name and namespace, the kind found from the address);
     the same levels, the same groups, the same refusal (`deniedCreateRole`) as the Access page's read for the same answers; and none of the reads of the
     whole list of shares.
  3. THE MENU ENTRY. Greyed with its reason only on an explicit no (create on roles in the composition's namespace); no answer leaves it usable. It sits in the
     "⋯" menu between Pin and Pause and is declared.
  4. WHO ALREADY HAS ACCESS. Rows only for this composition (the Roles that name it, and the whole-kind Roles of its kind in its namespace), the level of each,
     "Not in effect" for a Role without its binding; the list is drawn only where the caller may list BOTH roles and role bindings there, otherwise one sentence
     and never an empty list that reads as "nobody".
CONTROLS: a drawer whose ops differ by one byte, a read that lists every composition, a gate that greys on no answer, and a list drawn without the right are
each reported.

Usage: test-share-drawer.py. Needs helm and jq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
import copy, importlib.util, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, fn))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = load('tbi', 'test-builder-install.py')
press = load('press', '_share_press.py')
fails = []


def expect(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


SETTINGS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'settings-page')))
COMPS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'compositions-page'), ['namespace=krateo-composition']))
GROUP = 'composition.krateo.io'
AV = f'{GROUP}/v1'
VALUE = f'{AV}|Widget|widgets|team-a|alpha|uid-a'


def ops(chart, form):
    return chart.get('Form', form)['spec']['widgetData']['actions']['rest'][0]['ops']


def drawer_ops(read):
    """The drawer's ops as the server serves them: the form's template writes the read's `ops` over the static, inert ones."""
    return tbi.jq(COMPS.expression('Form', 'composition-share', 'actions.rest[0].ops'), read)


def fresh_read(tokens):
    """What the form's readFirst reads again (the RESTAction's answer) when every composition it names is still there as the page carried it."""
    items = []
    for t in tokens:
        av, kind, _plural, ns, name, uid = t.split('|')
        items.append({'name': name, 'ns': ns, 'kind': kind, 'uid': uid, 'apiVersion': av})
    live = [{'apiVersion': i['apiVersion'], 'kind': i['kind'], 'metadata': {'name': i['name'], 'namespace': i['ns'], 'uid': i['uid']}} for i in items]
    return {'fresh': {'status': {'items': items}}, 'live': live[0] if len(live) == 1 else live}  # the window reads the composition itself (`live`), one object


def written(chart, form, submitted, given=None, tokens=None):
    """What the form writes for these answers: for each op that `when` lets through, one object per fan-out entry, every override evaluated.
    `.read` is the answer of the form's readFirst (the compositions named, read again); the drawer carries its composition in the ops, so it passes `tokens`."""
    out = []
    read = fresh_read(tokens if tokens is not None else (submitted.get('compositions') or []))
    for op in (given if given is not None else ops(chart, form)):
        when = op.get('when')
        if when and not tbi.jq(when.strip()[2:-1], {'json': submitted}):
            continue
        fan = op.get('fanOutPath')
        items = submitted.get(fan) if fan else [None]
        for item in items or []:
            data = dict(submitted, **({fan: item} if fan else {}))
            obj = {}
            for o in op.get('payloadToOverride', []):
                v = o['value']
                obj[o['name']] = tbi.jq(v.strip()[2:-1], {'json': data, 'read': read}) if isinstance(v, str) and v.strip().startswith('${') else v
            out.append((op['resourceRefId'], op.get('payload'), obj))
    return out


RA = COMPS.get('RESTAction', 'composition-share')['spec']
extras = {'name': 'alpha', 'namespace': 'team-a', 'apiVersion': AV, 'kind': 'Widget'}
ITEM = {'apiVersion': AV, 'kind': 'Widget', 'metadata': {'name': 'alpha', 'namespace': 'team-a', 'uid': 'uid-a'}}
RAW = {'crds': {'items': []}, 'versions': {'versions': [{'groupVersion': AV, 'version': 'v1'}]},
       'kinds': {'groupVersion': AV, 'resources': [{'name': 'widgets', 'kind': 'Widget'}]},
       'allCompositions': {'items': [ITEM]}}


def answers(verb, ok):
    return [{'verb': verb, 'group': GROUP, 'resource': 'widgets', 'namespace': 'team-a', 'name': 'alpha', 'allowed': ok}]


def drawer_read(patch=False, delete=False, create=None, bindings='same', **more):
    resp = dict(RAW, mayGet=answers('get', True), mayPatch=answers('patch', patch), mayDelete=answers('delete', delete))
    if create is not None:
        resp['mayCreateRole'] = [{'verb': 'create', 'group': 'rbac.authorization.k8s.io', 'resource': 'roles', 'namespace': 'team-a', 'allowed': create}]
    rb = create if bindings == 'same' else bindings
    if rb is not None:
        resp['mayCreateRoleBinding'] = [{'verb': 'create', 'group': 'rbac.authorization.k8s.io', 'resource': 'rolebindings', 'namespace': 'team-a', 'allowed': rb}]
    resp.update(more)
    return tbi.resolve(COMPS, 'composition-share', resp, extras)


# ---------------------------------------------------------------- 1. THE WRITES
READ = drawer_read(create=True)            # what the server reads for the page of composition alpha in team-a
SERVED = drawer_ops(READ)                  # the drawer's ops, as the form's template writes them from that read
RF = READ.get('readFirst') or {}
expect('the drawer reads the composition again: the RESTAction names its own chart\'s read, the composition of the page is in the checks', ('name=composition-fresh-read&' in RF['reads'][0]['path'], any('@@C@@' in json.dumps(x) for x in (RF['reads'], RF['mustHold'])), all(VALUE in c['that'] for c in RF['mustHold'] if c['messageKey'].endswith('.recreated'))), (True, False, True))
RAF = COMPS.get('RESTAction', 'composition-fresh-read')
OWNER = next(o['value'] for op in SERVED if op['resourceRefId'] == 'create-role' for o in op['payloadToOverride'] if o['name'] == 'metadata.ownerReferences')
C, HERE_ = press.Cluster, {('team-a', 'alpha'): ('uid-a', 'v1')}
AGAIN = {('team-a', 'alpha'): ('uid-other', 'v1')}


def pressed(at_fresh, at_live=None):
    """What one press of Share in the window ends in: why it stopped, or the reference the Role carries."""
    r = press.press(tbi.jq, RAF, RF, {'subjectKind': 'User', 'subjectName': 'grace', 'rights': 'open'}, at_fresh, at_live)
    return r['stopped'] or [(x['uid'], x['apiVersion'], x['name']) for x in tbi.jq(press.strip(OWNER), {'json': {'subjectKind': 'User', 'subjectName': 'grace', 'rights': 'open'}, 'read': r['read']})]


for what, clusters, want in (
        ('as the page carried it: the write goes, with the composition\'s reference', (C(['v1'], HERE_),), [('uid-a', AV, 'alpha')]),
        ('the version moved: the reference has the live version', (C(['v1', 'v2'], {('team-a', 'alpha'): ('uid-a', 'v2')}, ending=['v1']),), [('uid-a', f'{GROUP}/v2', 'alpha')]),
        ('created again: stopped', (C(['v1'], AGAIN),), 'recreated'),
        ('gone: stopped with the gone sentence', (C(['v1'], {}),), 'gone'),
        ('could not be read: stopped with the unread sentence', (C(['v1'], HERE_, denied=['alpha']),), 'unread'),
        ('the first read says one thing, the composition itself another (created again): stopped', (C(['v1'], HERE_), C(['v1'], AGAIN)), 'recreated'),
        ('the first read finds it, the read of the composition itself does not (deleted): stopped', (C(['v1'], HERE_), C(['v1'], {})), 'read-failed 404'),
        ('the first read finds it, the read of the composition itself is refused: stopped', (C(['v1'], HERE_), C(['v1'], HERE_, denied=['alpha'])), 'read-failed 403'),
        ('without the right to read CRDs or definitions: the write goes', (C(['v1'], HERE_, crds=False, defs=False),), [('uid-a', AV, 'alpha')]),
        ('without the right to read CRDs, the version moved and the old one is served: the live version', (C(['v1', 'v2'], {('team-a', 'alpha'): ('uid-a', 'v2')}, crds=False, defs=False),), [('uid-a', f'{GROUP}/v2', 'alpha')]),
        ('without the right to read CRDs, the page\'s version ended: stopped', (C(['v2'], {('team-a', 'alpha'): ('uid-a', 'v2')}, crds=False, defs=False),), 'unread')):
    expect('the drawer, ' + what, pressed(*clusters), want)
expect('the drawer: every reference it writes comes from the composition itself, none from the RESTAction\'s answer', ('.read.live' in OWNER, '.read.fresh' in json.dumps(SERVED)), (True, False))
for level in ('open', 'change', 'delete'):
    for person in ({'subjectKind': 'User', 'subjectName': 'grace'}, {'subjectKind': 'Group', 'group': json.dumps({'id': 'ops', 'names': ['ops-a', 'ops-b'], 'label': 'Operators'})}):
        page = dict(person, scope='chosen', rights=level, kindRights='open', kind='', compositions=[VALUE])
        drawer = dict(person, rights=level)  # the drawer submits only the person (or group) and the level: no composition, scope, kind or kindRights
        a, d = written(SETTINGS, 'access-share', page), written(COMPS, 'composition-share', drawer, SERVED, [VALUE])
        expect(f'{level}/{person["subjectKind"]}: the drawer writes a Role and a RoleBinding', [x[0] for x in d], ['create-role', 'create-rolebinding'])
        expect(f'{level}/{person["subjectKind"]}: the drawer writes, object by object, what the Access page writes', d, a)
        role = d[0][2]
        expect(f'{level}/{person["subjectKind"]}: the Role names the one composition', [r.get('resourceNames') for r in role['rules']], [['alpha']])
        expect(f'{level}/{person["subjectKind"]}: the Role is tied to the composition', [(o['name'], o['uid']) for o in role['metadata.ownerReferences']], [('alpha', 'uid-a')])
        expect(f'{level}/{person["subjectKind"]}: both objects are in the composition\'s namespace', {x[2]['metadata.namespace'] for x in d}, {'team-a'})
expect('the static ops of the drawer are inert: nothing is written if the read did not come', written(COMPS, 'composition-share', {'subjectKind': 'User', 'subjectName': 'grace', 'rights': 'open'}), [])
expect('no composition offered (the read found none): no op at all', drawer_ops(tbi.resolve(COMPS, 'composition-share', dict(RAW, allCompositions={'items': []}), extras)), [])
expect('the served ops carry no placeholder left', '@@C@@' in json.dumps(SERVED), False)
expect('the served ops never write the blueprint pair', [o['when'] for o in SERVED], ['${ .json.scope != "kind" }'] * 2)
# the words of a refusal and of the write are the Access page's own, op by op
strip = lambda lst: [{k: v for k, v in o.items() if k not in ('payloadToOverride', 'fanOutPath')} for o in lst]  # noqa: E731
def without403(lst):
    return [dict(o, errorMessageCases=[c for c in o.get('errorMessageCases') or [] if str(c['status']) != '403']) for o in strip(lst)]
expect('the drawer\'s ops carry the Access page\'s own words, but for the refusal of a level', without403(SERVED), without403(ops(SETTINGS, 'access-share'))[:2])
expect('the refusal of a level speaks of this one composition, by a key of its own (the Access page keeps its sentence)',
       ([[(c['key'], c['fallback']) for c in o.get('errorMessageCases') or [] if str(c['status']) == '403'] for o in SERVED], [[c['key'] for c in o.get('errorMessageCases') or [] if str(c['status']) == '403'] for o in ops(SETTINGS, 'access-share')[:2]]),
       ([[('app.compositions.share.refused-none', 'Nothing was changed. Either you may not create roles in this namespace, or you don’t have the level you chose for this composition. Choose a lower one, or ask an administrator.')], []], [['app.settings.access-share.refused-none'], []]))
# the confirmation names the composition
conf = tbi.jq(COMPS.expression('Form', 'composition-share', 'actions.rest[0].confirmation'), READ)
conf_set = tbi.jq(COMPS.expression('Form', 'composition-share', 'actions.rest[0].confirmation'), drawer_read(create=True, groupsCm={'data': {'groups': json.dumps([{'id': 'ops', 'label': 'Operators', 'names': ['ops-a']}])}}))
expect('confirmation: with no group named it has no kind of subject; with groups it has (another key)',
       (conf['messageKey'], [e['param'] for e in conf['fields']], conf_set['messageKey'], [e['param'] for e in conf_set['fields']]),
       ('app.settings.access-share.confirm-with-person-message-fixed', ['name', 'rights'],
        'app.settings.access-share.confirm-with-subject-message-fixed', ['name', 'subjectKind', 'group', 'rights']))
expect('confirmation: the composition is named in the sentence by a parameter the chart writes; the words say who and what level (scripts/test-share-confirmation.py holds the rest)',
       (conf['messageParams'], conf.get('titleParams'), 'alpha' in conf['message'], 'alpha' in conf['title']), ({'composition': 'alpha'}, None, True, True))
# CONTROL: one byte changed in a served op is seen, and a planted rule is seen
page_one = dict({'subjectKind': 'User', 'subjectName': 'grace'}, scope='chosen', rights='open', compositions=[VALUE])
drawer_one = {'subjectKind': 'User', 'subjectName': 'grace', 'rights': 'open'}
planted = copy.deepcopy(SERVED)
planted[0]['payloadToOverride'][-1]['value'] = '${ [{"apiGroups":["composition.krateo.io"],"resources":["widgets"],"resourceNames":["alpha"],"verbs":["get","list"]}] }'
expect('CONTROL: a rule with list in the drawer is not what the Access page writes', written(COMPS, 'composition-share', drawer_one, planted) == written(SETTINGS, 'access-share', page_one), False)
planted = copy.deepcopy(SERVED)
planted[0]['payloadToOverride'][0]['value'] += ' '
expect('CONTROL: an op that differs by one byte is not the same op', planted == SERVED, False)

# the form's own presentation: composition from the page, no blueprint scope, the person fields and the level
form = COMPS.get('Form', 'composition-share')['spec']
expect('form: keyed on the composition the page names', form['keyExtras'], ['name', 'namespace', 'apiVersion', 'kind'])
expect('form: reads its own RESTAction', form['apiRef']['name'], 'composition-share')
expect('form: the blueprint scope and the composition are not drawn', form['widgetData']['propertiesToHide'], ['scope', 'kind', 'kindRights', 'compositions'])
expect('form: the choice of person or group has a row of its own, then the name or group, then the level (the Form adds no "shown because" line to a field whose controlling field stands directly above it)', [r['fields'] for r in form['widgetData']['fieldLayout']], [['subjectKind'], ['subjectName', 'group'], ['rights']])
iv = tbi.jq(COMPS.expression('Form', 'composition-share', 'initialValues'), READ)
expect('form: starts with the lowest level and no composition field to unselect', (iv['rights'], iv['subjectName']), ('open', ''))
expect('form: the composition is not a rendered field (its value is never asked of the person)', [r['fields'] for r in form['widgetData']['fieldLayout']].count(['compositions']), 0)
expect('form: the Access page starts with no composition', tbi.jq(SETTINGS.expression('Form', 'access-share', 'initialValues'), {'username': 'ada'})['compositions'], [])

# ---------------------------------------------------------------- 2. WHAT THE DRAWER OFFERS
names = [s['name'] for s in RA['api']]
expect('read: no stage reads the whole list of shares', [n for n in names if n in ('sharedRoles', 'sharedBindings', 'mayRemove')], [])
expect('read: the stages that answer the form are there', [n for n in names if n in ('crds', 'versions', 'kinds', 'allCompositions', 'groupsCm', 'mayCreateRole', 'mayCreateRoleBinding', 'mayGet', 'mayPatch', 'mayDelete')],
       ['crds', 'versions', 'kinds', 'allCompositions', 'groupsCm', 'mayCreateRole', 'mayCreateRoleBinding', 'mayGet', 'mayPatch', 'mayDelete'])
stage = next(s for s in RA['api'] if s['name'] == 'allCompositions')
kinds = [[{'kind': 'Widget', 'plural': 'widgets', 'version': 'v1'}, {'kind': 'Gadget', 'plural': 'gadgets', 'version': 'v1'}], [{'kind': 'Widget', 'plural': 'widgets', 'version': 'v2'}]]
it = tbi.jq(stage['dependsOn']['iterator'], dict(extras, kinds=kinds))
expect('read: only the kind and version the page names is asked, with the name and namespace', it, [{'plural': 'widgets', 'version': 'v1', 'n': 'alpha', 'ns': 'team-a'}])
path = tbi.jq(stage['path'].strip()[2:-1], it[0])
expect('read: one composition, by a field selector on name and namespace', path, '/apis/composition.krateo.io/v1/widgets?fieldSelector=metadata.name%3Dalpha%2Cmetadata.namespace%3Dteam-a')
expect('read: the right is the caller\'s list right on that kind, namespace by namespace', (stage['userAccessFilter']['verb'], tbi.jq(stage['userAccessFilter']['resourcesFrom'], dict(extras, kinds=kinds)), stage['userAccessFilter']['namespaceFrom']),
       ('list', ['widgets'], '.metadata.namespace'))
expect('CONTROL: without the page\'s kind every kind would be asked', len(tbi.jq(stage['dependsOn']['iterator'].replace('select(.kind == $k and .version == $v)', 'select(true)'), dict(extras, kinds=kinds))), 3)
expect('read: the access question for creating roles is asked in the composition\'s own namespace', tbi.jq(next(s for s in RA['api'] if s['name'] == 'mayCreateRole')['dependsOn']['iterator'], extras), [{'namespace': 'team-a'}])

out = drawer_read(create=True)
expect('read: exactly the one composition is offered, in the value the writes read', [o['value'] for o in out['options']], [VALUE])
expect('read: only the level the caller holds is offered (get only)', out['levels'], ['open'])
expect('read: change when they hold patch', drawer_read(patch=True)['levels'], ['open', 'change'])
expect('read: delete when they hold patch and delete', drawer_read(patch=True, delete=True)['levels'], ['open', 'change', 'delete'])
expect('read: the refusal when they may not create roles', (drawer_read(create=False)['deniedCreateRole'], drawer_read(create=True)['deniedCreateRole'], drawer_read()['deniedCreateRole']), (True, False, False))
# THE DRAWER WRITES A ROLE AND A ROLEBINDING: a clear no on either is the refusal (a Role must never be left without its binding)
expect('read: roles yes, role bindings no: refused', drawer_read(create=True, bindings=False)['deniedCreateRole'], True)
expect('read: roles no, role bindings yes: refused', drawer_read(create=False, bindings=True)['deniedCreateRole'], True)
expect('read: roles yes, role bindings no answer: not refused (the apiserver decides)', drawer_read(create=True, bindings=None)['deniedCreateRole'], False)
expect('read: both yes: not refused', drawer_read(create=True, bindings=True)['deniedCreateRole'], False)
settings_out = tbi.resolve(SETTINGS, 'access-share', dict(RAW, mayGet=answers('get', True), mayPatch=answers('patch', True), mayDelete=answers('delete', False)), {'username': 'ada', 'ns': 'team-a'})
expect('read: the same levels as the Access page for the same answers', drawer_read(patch=True, delete=False)['levels'], settings_out['levels'])
expect('read: the same groups as the Access page', drawer_read()['groups'], settings_out['groups'])
expect('read: a composition the caller may not list is not offered (no list answer, nothing found)', tbi.resolve(COMPS, 'composition-share', dict(RAW, allCompositions={'items': []}), extras)['options'], [])

# The drawer draws no field that depends on a field it hides (the blueprint scope): no "shown because" line pointing at nothing, and no sentence about what was "picked above".
deps = COMPS.expression('Form', 'composition-share', 'displayingDependencies')
expect('form: no field depends on the hidden scope (free group names)', tbi.jq(deps, {'groups': {'mode': 'free'}}), [])
expect('form: only the group/person pair depends on a field when the groups are a list', sorted(d['name'] for d in tbi.jq(deps, {'groups': {'mode': 'set'}})), ['group', 'subjectName'])
schema_expr = COMPS.expression('Form', 'composition-share', 'stringSchema')
expect('form: the level is not explained by what was picked above', 'picked above' in schema_expr, False)
# CONTROL: the Access page keeps its scope-driven fields and its sentence
sdeps = SETTINGS.expression('Form', 'access-share', 'displayingDependencies')
expect('CONTROL: the Access page still has the scope dependencies and the sentence', ('"scope"' in sdeps, 'picked above' in SETTINGS.expression('Form', 'access-share', 'stringSchema')), (True, True))

# ---------------------------------------------------------------- 3. THE MENU ENTRY
GATE = COMPS.get('RESTAction', 'composition-share-gate')['spec']


def gate(answer, bindings='same'):
    resp = {} if answer is None else {'mayCreateRole': [{'verb': 'create', 'group': 'rbac.authorization.k8s.io', 'resource': 'roles', 'namespace': 'team-a', 'allowed': answer}]}
    rb = answer if bindings == 'same' else bindings
    if rb is not None:
        resp['mayCreateRoleBinding'] = [{'verb': 'create', 'group': 'rbac.authorization.k8s.io', 'resource': 'rolebindings', 'namespace': 'team-a', 'allowed': rb}]
    return tbi.resolve(COMPS, 'composition-share-gate', resp, {'name': 'alpha', 'namespace': 'team-a'})['may']


expect('gate: yes, no and no answer', (gate(True), gate(False), gate(None)), (True, False, None))
# the drawer writes a Role AND a RoleBinding: a clear no on either one greys the entry, whichever one it is
expect('gate: roles yes, role bindings no: greyed', gate(True, False), False)
expect('gate: roles no, role bindings yes: greyed', gate(False, True), False)
expect('gate: roles yes, role bindings no answer: usable', gate(True, None), True)
expect('gate: roles no answer, role bindings no: greyed', (tbi.resolve(COMPS, 'composition-share-gate', {'mayCreateRoleBinding': [{'verb': 'create', 'group': 'rbac.authorization.k8s.io', 'resource': 'rolebindings', 'namespace': 'team-a', 'allowed': False}]}, {'name': 'alpha', 'namespace': 'team-a'})['may']), False)
rbs = next(x for x in GATE['api'] if x['name'] == 'mayCreateRoleBinding')
_ans = lambda res, ok: [{'verb': 'create', 'group': 'rbac.authorization.k8s.io', 'resource': res, 'namespace': 'team-a', 'allowed': ok}]  # noqa: E731
_roles_only = GATE['filter'].replace('((.mayCreateRole // []), (.mayCreateRoleBinding // []))', '(.mayCreateRole // [])')
expect('CONTROL: a gate that asks about roles only would let a caller without role bindings through', (_roles_only != GATE['filter'], tbi.jq(_roles_only, {'mayCreateRole': _ans('roles', True), 'mayCreateRoleBinding': _ans('rolebindings', False)})['may']), (True, True))
expect('gate: asks create on role bindings in the composition\'s namespace', (rbs['access']['verb'], rbs['access']['group'], rbs['access']['resource'], rbs['access']['namespace']), ('create', 'rbac.authorization.k8s.io', 'rolebindings', '${ .namespace }'))
expect('gate: asks create on roles in the composition\'s namespace', (GATE['api'][0]['access']['verb'], GATE['api'][0]['access']['resource'], GATE['api'][0]['access']['namespace']), ('create', 'roles', '${ .namespace }'))
btn = COMPS.get('Button', 'composition-detail-share')['spec']
dis = COMPS.expression('Button', 'composition-detail-share', 'disabled')
expect('entry: greyed only on an explicit no', [tbi.jq(dis, {'may': v}) for v in (False, True, None)], [True, False, False])
reason = COMPS.expression('Button', 'composition-detail-share', 'disabledReasonKey')
expect('entry: the reason is named on a no and empty otherwise', [tbi.jq(reason, {'may': v}) for v in (False, True, None)], ['app.compositions.share.denied', '', ''])
expect('entry: opens the share panel in a drawer', (btn['widgetData']['actions']['openDrawer'][0]['resourceRefId'], btn['resourcesRefs']['items'][0]['name']), ('share-panel', 'composition-share-panel'))
dr = tbi.jq(COMPS.expression('Button', 'composition-detail-share', 'actions'), {'name': 'alpha'})['openDrawer'][0]
expect('entry: the drawer is titled with the composition', (dr['title'], dr['titleParams'], dr['resourceRefId']), ('Share alpha', {'name': 'alpha'}, 'share-panel'))
more = COMPS.get('Dropdown', 'composition-detail-more')['spec']
menu = tbi.jq(COMPS.expression('Dropdown', 'composition-detail-more', 'items'), {'cluster': {}, 'blueprintOpenable': True})
expect('menu: Share sits between Pin and the support request', [i['resourceRefId'] for i in menu], ['composition-detail-blueprint', 'composition-detail-pin', 'composition-detail-share', 'composition-detail-support', 'composition-detail-pause', 'composition-detail-delete'])
expect('menu: the entry is declared', 'composition-detail-share' in {r['id'] for r in more['resourcesRefs']['items']}, True)
def settings_gate(answer):
    resp = {} if answer is None else {'maySettings': [{'verb': 'list', 'group': 'widgets.templates.krateo.io', 'resource': 'flexes', 'namespace': 'krateo-settings', 'allowed': answer}]}
    return tbi.resolve(COMPS, 'composition-share-gate', resp, {'name': 'alpha', 'namespace': 'team-a'})['maySettings']


expect('manage: the gate answers yes, no and no answer', (settings_gate(True), settings_gate(False), settings_gate(None)), (True, False, None))
ms = next(x for x in GATE['api'] if x['name'] == 'maySettings')['access']
expect('manage: asks list on the page widgets in the settings chart namespace', (ms['verb'], ms['group'], ms['resource'], ms['namespace']), ('list', 'widgets.templates.krateo.io', 'flexes', 'krateo-settings'))
mdis = COMPS.expression('Button', 'composition-share-manage', 'disabled')
mrs = COMPS.expression('Button', 'composition-share-manage', 'disabledReasonKey')
expect('manage: greyed only on an explicit no', [tbi.jq(mdis, {'maySettings': v}) for v in (False, True, None)], [True, False, False])
expect('manage: the reason is named on a no and empty otherwise', [tbi.jq(mrs, {'maySettings': v}) for v in (False, True, None)], ['app.compositions.share.manage-denied', '', ''])
expect('manage: reads the same gate with the same extras', (COMPS.get('Button', 'composition-share-manage')['spec']['apiRef']['name'], COMPS.get('Button', 'composition-share-manage')['spec']['keyExtras']), ('composition-share-gate', ['name', 'namespace', 'apiVersion', 'kind']))
# CONTROL: a gate that greys on no answer would be caught
expect('CONTROL: an expression greying on no answer is seen', [tbi.jq('${ .may != true }'[2:-1], {'may': v}) for v in (None,)], [True])

# ---------------------------------------------------------------- 4. WHO ALREADY HAS ACCESS
expect('form: one sentence under the level choice says what the rights cover (the person may not see all of it)',
       [(h['name'], h.get('textKey')) for h in form['widgetData'].get('fieldHelp', []) if h['name'] != 'subjectName'], [('rights', 'app.settings.access-share.rights-scope-note')])
expect('form: beside the name, only people who have signed in can be named',
       [h.get('textKey') for h in form['widgetData'].get('fieldHelp', []) if h['name'] == 'subjectName'], ['app.settings.access-grant-fields.subject-name-signin-help'])
WHO = COMPS.get('RESTAction', 'composition-share-who')['spec']


def role(name, ns='team-a', scope='composition', owner='alpha', owner_kind='Widget', verbs=('get',), subject='grace', subject_kind='User', scope_kind=''):
    return {'name': name, 'namespace': ns, 'created': '2026-12-20T10:00:00Z', 'subject': subject, 'subjectKind': subject_kind, 'subjectName': subject, 'subjectNames': subject,
            'owner': ({'kind': owner_kind, 'name': owner, 'uid': 'u'} if scope == 'composition' else {}), 'scope': scope, 'scopeKind': scope_kind, 'verbs': list(verbs)}


def binding(role_name, ns='team-a'):
    return {'name': role_name, 'namespace': ns, 'roleName': role_name, 'names': ['x']}


def acc(resource, ok):
    return [{'verb': 'list', 'group': 'rbac.authorization.k8s.io', 'resource': resource, 'namespace': 'team-a', 'allowed': ok}]


def who(roles, bindings, roles_ok=True, bindings_ok=True):
    flt = lambda n: next(s for s in WHO['api'] if s['name'] == n)  # noqa: E731
    data = dict(extras, sharedRoles=roles, sharedBindings=bindings, mayListRoles=acc('roles', roles_ok), mayListBindings=acc('rolebindings', bindings_ok))
    return tbi.jq(WHO['filter'], data)


ROLES = [role('r-alpha', verbs=('get', 'patch')), role('r-beta', owner='beta', subject='mario'),
         role('r-kind', scope='kind', scope_kind='Widget', verbs=('get', 'list', 'watch', 'patch', 'delete'), subject='ops', subject_kind='Group'),
         role('r-other-kind', scope='kind', scope_kind='Gadget', subject='zed'), role('r-other-ns', ns='team-b', subject='yan')]
BINDS = [binding('r-alpha'), binding('r-beta'), binding('r-kind'), binding('r-other-kind'), binding('r-other-ns', 'team-b')]
out = who(ROLES, BINDS)
expect('who: only this composition and its whole kind here', sorted(r['subject'] for r in out['rows']), ['grace', 'ops'])
expect('who: the level of each', {r['subject']: r['rights'] for r in out['rows']}, {'grace': 'change', 'ops': 'delete'})
expect('who: the whole-blueprint share is marked', {r['subject']: r['scope'] for r in out['rows']}, {'grace': 'composition', 'ops': 'kind'})
expect('who: readable with both rights', out['readable'], True)
expect('who: a Role without its binding is not in effect', {r['subject']: r['state'] for r in who(ROLES, [binding('r-kind')])['rows']}, {'grace': 'unfinished', 'ops': 'shared'})
expect('who: the state of a share asks only whether a RoleBinding names the Role: one with no subjects reads as shared (as it does today)', {r['subject']: r['state'] for r in who(ROLES, [dict(binding('r-alpha'), names=[]), binding('r-kind')])['rows']}, {'grace': 'shared', 'ops': 'shared'})
expect('who: not readable without the right on role bindings, and without the right on roles', (who(ROLES, BINDS, bindings_ok=False)['readable'], who(ROLES, BINDS, roles_ok=False)['readable']), (False, False))
nores = tbi.jq(WHO['filter'], dict(extras, sharedRoles=ROLES, sharedBindings=BINDS))
expect('who: no answer is not readable either (never "nobody")', nores['readable'], False)
expect('who: nothing shared and readable is an empty list', who([], [])['rows'], [])
panel_expr = COMPS.expression('Flex', 'composition-share-panel', 'items')
expect('panel: the list is drawn when readable', [i['resourceRefId'] for i in tbi.jq(panel_expr, {'readable': True})], ['share-intro', 'share-form', 'share-who-title', 'share-who', 'share-manage-row'])
expect('panel: one sentence instead when it is not, and when no answer came', [[i['resourceRefId'] for i in tbi.jq(panel_expr, d)] for d in ({'readable': False}, {})],
       [['share-intro', 'share-form', 'share-who-unreadable', 'share-manage-row']] * 2)
expect('CONTROL: a panel that drew the list without the right would show it here', [i['resourceRefId'] for i in tbi.jq(panel_expr.replace('(.readable // false)', 'true'), {'readable': False})][3], 'share-who')
tbl = COMPS.expression('Table', 'composition-share-who', 'dataSource')
rows = tbi.jq(tbl, {'rows': who(ROLES, [binding('r-kind')])['rows'], 'namespace': 'team-a', 'kind': 'Widget'})
who_rows = who(ROLES, [binding('r-kind')])['rows']
subject_cells = {r['subject']: next(c for c in cells if c['valueKey'] == 'subjectCell') for r, cells in zip(who_rows, rows)}
expect('table: two columns, the person or group and what they can do', {tuple(c['valueKey'] for c in cells)[:2] for cells in rows}, {('subjectCell', 'rights')})
expect('table: a share that is not in effect says so under the name, with the Access page\'s wording and key', [(c.get('secondaryText'), c.get('secondaryTextKey'), c.get('secondaryVariant')) for n, c in subject_cells.items() if n == 'grace'], [('Not in effect', 'app.settings.access-shared.state-unfinished', 'tag')])
expect('table: a whole-blueprint share in effect says so under the name, by the Access page\'s key', [(c.get('secondaryTextKey'), c.get('secondaryTextParams')) for n, c in subject_cells.items() if n == 'ops'], [('app.settings.access-shared.all-of-kind', {'kind': 'Widget', 'namespace': 'team-a'})])
expect('table: a share whose binding is gone says it is for no one now and who it was for (key and params beside the English); one in effect keeps the plain name',
       {n: (c.get('stringValue'), c.get('stringValueKey'), c.get('stringValueParams')) for n, c in subject_cells.items()},
       {'grace': ('No one · was for grace', 'app.settings.access-shared.subject-not-in-effect', {'subject': 'grace'}), 'ops': ('ops', None, None)})
expect('table: the plain subject cell stays the name, for the confirmations', [next(c for c in cells if c['valueKey'] == 'subject')['stringValue'] for cells in rows], ['grace', 'ops'])
expect('table: no cell says "Shared"', [c for cells in rows for c in cells if 'Shared' in (c.get('stringValue') or '') or 'Shared' in (c.get('secondaryText') or '')], [])
tw = COMPS.get('Table', 'composition-share-who')['spec']['widgetData']
expect('table: the access stands under the name at phone width (never a column that scrolls out of sight)', [(c['valueKey'], c.get('stackBelow')) for c in COMPS.get('Table', 'composition-share-who')['spec']['widgetData']['columns']], [('subjectCell', None), ('rights', 640)])
expect('table: no sorting and no download for a handful of rows', (tw.get('exportable'), [c.get('sortable') for c in tw['columns']]), (False, [False, False]))
form_schema = COMPS.expression('Form', 'composition-share', 'stringSchema')
expect('form: every level carries its own description (the Form draws them as cards)', [form_schema.count(k) for k in ('level-open', 'level-change', 'level-delete')], [1, 1, 1])
expect('CONTROL: the Access page keeps its dropdown (no level carries a description there)', [('level-open' in SETTINGS.expression('Form', 'access-share', 'stringSchema'))], [False])
expect('intro: names the composition\'s namespace', tbi.jq(COMPS.expression('Paragraph', 'composition-share-intro', 'textParams'), {'namespace': 'team-a'}), {'namespace': 'team-a'})

# ---------------------------------------------------------------- 5. ROW ACTIONS (whoever gives a share takes it back in the same place)
ACC = SETTINGS.get('Table', 'access-shared')['spec']
DT = COMPS.get('Table', 'composition-share-who')['spec']


expect('rows: the same row actions as the Access page (id, label, key, when shown, when greyed, why)', DT['widgetData']['rowActions'], ACC['widgetData']['rowActions'])
# The two pages read again through their own RESTAction (one per chart, rendered from the same define): the name is the only difference allowed.
same_name = lambda x: re.sub(r'namespace=[a-z0-9-]*', 'namespace=NS', json.dumps(x, sort_keys=True).replace('composition-fresh-read', 'access-fresh-read'))
expect('rows: the same writes, words and confirmations as the Access page, action by action (the read-again names its own chart\'s RESTAction)', same_name(DT['widgetData']['actions']), same_name(ACC['widgetData']['actions']))
written_refs = lambda t: [(r['template']['id'], r['template']['verb'], r['template']['resource']) for r in t['resourcesRefsTemplate']]
expect('rows: the same three writes are declared', written_refs(DT), written_refs(ACC))
expect('rows: no reference without a namespace', (DT['resourcesRefs']['items'], ACC['resourcesRefs']['items']), ([], []))
expect('rows: three actions, stop, remove and finish', [a['actionId'] for a in DT['widgetData']['rowActions']], ['stop-sharing', 'remove-share', 'finish-sharing'])
expect('rows: the exemption of the delete and create writes is declared like the Access page\'s', {k: v for k, v in COMPS.get('Table', 'composition-share-who')['metadata']['annotations'].items() if k.startswith('krateo.io/admin-write')}, {k: v for k, v in SETTINGS.get('Table', 'access-shared')['metadata']['annotations'].items() if k.startswith('krateo.io/admin-write')})

# THE ORDER OF THE ACTIONS A ROW OFFERS, by what its cells say: a share in effect offers Stop sharing only; a share that is not in effect (its binding is gone, or the second write
# failed) offers Remove FIRST and Finish sharing after it. (The Access page's table has the same actions: asserted equal above.)
def offered(cells):
    flags = {c['valueKey']: c.get('stringValue') for c in cells}
    return [a['actionId'] for a in DT['widgetData']['rowActions'] if flags.get(a['visibleWhenKey']) == 'true']


for r, cells in zip(who_rows, rows):
    if r['subject'] == 'grace':
        expect('rows: a share that is not in effect offers Remove first, then Finish sharing', (r['state'], offered(cells)), ('unfinished', ['remove-share', 'finish-sharing']))
    elif r['state'] == 'shared':
        expect('rows: a share in effect offers only Stop sharing', offered(cells), ['stop-sharing'])
expect('CONTROL: the checker sees the order (reversing the declared actions would change it)', [a['actionId'] for a in reversed(DT['widgetData']['rowActions'])][:2], ['finish-sharing', 'remove-share'])


def who2(roles, bindings, **answers):
    """The read with the access answers named: rm (delete roles), rmb (delete role bindings), cr (create roles), crb (create role bindings); None = no answer."""
    def a(verb, res, ok):
        return None if ok is None else [{'verb': verb, 'group': 'rbac.authorization.k8s.io', 'resource': res, 'namespace': 'team-a', 'allowed': ok}]
    data = dict(extras, sharedRoles=roles, sharedBindings=bindings, mayListRoles=acc('roles', True), mayListBindings=acc('rolebindings', True))
    for key, verb, res in (('rm', 'delete', 'roles'), ('rmb', 'delete', 'rolebindings'), ('cr', 'create', 'roles'), ('crb', 'create', 'rolebindings')):
        v = a(verb, res, answers.get(key))
        if v is not None:
            data[{'rm': 'mayRemove', 'rmb': 'mayRemoveBinding', 'cr': 'mayCreateRole', 'crb': 'mayCreateRoleBinding'}[key]] = v
    return tbi.jq(WHO['filter'], data)


def cells_of(out):
    return [{c['valueKey']: c.get('stringValue') for c in cells} for cells in tbi.jq(tbl, {'rows': out['rows'], 'namespace': 'team-a', 'kind': 'Widget', 'deniedCreateRole': out['deniedCreateRole']})]


ONE = [role('r-alpha', verbs=('get', 'patch'))]
good = cells_of(who2(ONE, [binding('r-alpha')], rm=True, rmb=True, cr=True, crb=True))[0]
expect('rows: a share in effect: stoppable, not finishable, shows what the writes read', (good['isShared'], good['isFinishable'], good['isUnfinished'], good['cannotRemove'], good['cannotFinish'], good['name'], good['namespace'], good['slug'], good['subjectKind'], good['subjectNames'], good['composition'], good['kind'], good['ownerUid'], good['level']),
       ('true', 'false', 'false', 'false', 'false', 'r-alpha', 'team-a', 'grace', 'User', 'grace', 'alpha', 'Widget', 'u', 'change'))
half = cells_of(who2(ONE, [], rm=True, rmb=True, cr=True, crb=True))[0]
expect('rows: a half-written share: removable and finishable, not "shared"', (half['isShared'], half['isFinishable'], half['isUnfinished'], half['cannotRemove'], half['cannotFinish']), ('false', 'true', 'true', 'false', 'false'))
expect('rows: a clear no on deleting role bindings greys Stop and Remove', cells_of(who2(ONE, [binding('r-alpha')], rm=True, rmb=False, cr=True, crb=True))[0]['cannotRemove'], 'true')
expect('rows: a clear no on deleting roles greys Stop and Remove', cells_of(who2(ONE, [binding('r-alpha')], rm=False, rmb=True, cr=True, crb=True))[0]['cannotRemove'], 'true')
expect('rows: no answer leaves them usable', (cells_of(who2(ONE, [binding('r-alpha')]))[0]['cannotRemove'], cells_of(who2(ONE, [], ))[0]['cannotFinish']), ('false', 'false'))
expect('rows: finishing is greyed when the caller may not create role bindings (either one)', (cells_of(who2(ONE, [], rm=True, rmb=True, cr=True, crb=False))[0]['cannotFinish'], cells_of(who2(ONE, [], rm=True, rmb=True, cr=False, crb=True))[0]['cannotFinish']), ('true', 'true'))
kindrow = cells_of(who2([role('r-kind', scope='kind', scope_kind='Widget', verbs=('get', 'list', 'watch'), subject='ops', subject_kind='Group')], [binding('r-kind')], rm=True, rmb=True))[0]
expect('rows: a whole-blueprint share is stoppable and its row names the blueprint, never one composition', (kindrow['isShared'], kindrow['isFinishable'], kindrow['composition']), ('true', 'false', 'All compositions of Widget in team-a'))
kind_unfinished = cells_of(who2([role('r-kind', scope='kind', scope_kind='Widget', subject='ops', subject_kind='Group')], [], rm=True, rmb=True))[0]
expect('rows: a half-written whole-blueprint share can be removed, not finished', (kind_unfinished['isFinishable'], kind_unfinished['isUnfinished']), ('false', 'true'))
elsewhere = cells_of(who2(ONE, [{'name': 'r-alpha', 'namespace': 'team-a', 'roleName': 'some-other-role', 'names': ['x']}], rm=True, rmb=True, cr=True, crb=True))[0]
expect('rows: a binding of the same name that points elsewhere cannot be finished', (elsewhere['isUnfinished'], elsewhere['cannotFinish']), ('true', 'true'))
# CONTROL: a read that looked at roles only would leave Stop usable for a caller who may not delete role bindings
roles_only = WHO['filter'].replace('((.mayRemove // []), (.mayRemoveBinding // []))', '(.mayRemove // [])')
expect('CONTROL: a read that asked about roles only would let a caller without the role-binding right stop a share', (roles_only != WHO['filter'], [r['cannotRemove'] for r in tbi.jq(roles_only, dict(extras, sharedRoles=ONE, sharedBindings=[binding('r-alpha')], mayListRoles=acc('roles', True), mayListBindings=acc('rolebindings', True), mayRemove=[{'verb': 'delete', 'group': 'rbac.authorization.k8s.io', 'resource': 'roles', 'namespace': 'team-a', 'allowed': True}], mayRemoveBinding=[{'verb': 'delete', 'group': 'rbac.authorization.k8s.io', 'resource': 'rolebindings', 'namespace': 'team-a', 'allowed': False}]))['rows']]), (True, [False]))
# the stages ask the right verbs in the caller's namespace
st = {x['name']: (x['access']['verb'], x['access']['resource'], x['access']['namespace']) for x in WHO['api'] if x['name'] in ('mayRemove', 'mayRemoveBinding', 'mayCreateRole', 'mayCreateRoleBinding')}
expect('rows: the four access stages ask delete and create on roles and role bindings in the composition\'s namespace', st, {'mayRemove': ('delete', 'roles', '${ .namespace }'), 'mayRemoveBinding': ('delete', 'rolebindings', '${ .namespace }'),
       'mayCreateRole': ('create', 'roles', '${ .namespace }'), 'mayCreateRoleBinding': ('create', 'rolebindings', '${ .namespace }')})

# ---------------------------------------------------------------- THE ONE NEW VALUE: settingsPageNamespace may not be empty
# An empty namespace turns the "may you list the settings pages" question into the cluster-wide one: the link would be greyed for people who have the right, with a wrong reason.
def renders(*sets):
    try:
        tbi.render(os.path.join(REPO, 'helm', 'compositions-page'), list(sets))
        return True
    except SystemExit:
        return False


expect('settingsPageNamespace: the default and a set namespace render', (renders(), renders('settingsPageNamespace=my-settings')), (True, True))
expect('settingsPageNamespace: an empty value is refused at install', renders('settingsPageNamespace='), False)
# CONTROL: another key set to empty is not refused by this rule (the refusal is the schema's minLength on this key, not a general failure of an empty --set)
expect('CONTROL: the refusal is this key\'s minLength (no other key is refused for being empty here)', (json.load(open(os.path.join(REPO, 'helm', 'compositions-page', 'values.schema.json')))['properties']['settingsPageNamespace'].get('minLength'), renders('marketplace.configMapName=')), (1, True))


for f in fails:
    print('FAIL', f)
print(f'{"FAILED" if fails else "ok"}: share drawer ({len(fails)} failure(s))')
sys.exit(1 if fails else 0)
