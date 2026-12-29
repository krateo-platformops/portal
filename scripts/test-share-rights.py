#!/usr/bin/env python3
"""test-share-rights: each write of sharing and granting is judged where the object is, and locked only on a clear no.

snowplow judges a widget's resourcesRefs item on the item's own namespace (none means the whole cluster) and the frontend does not send a write whose
item is refused. So for every button and four persons (rights only in the object's namespace, none, cluster administrator, rights only in another
namespace) this asks two things of the charts' own rendered objects and jq:

  1. THE REFERENCE. A person who holds the right where the object is gets every reference of the write; a person who does not, gets none of them.
  2. THE BUTTON. On a clear no it is locked or greyed with its reason; with no answer it stays usable.

And that the object is written into the namespace the person chose, whatever namespace the reference names (the frontend, 1.8.246 and later, takes
the namespace of the built payload over the reference's).

CONTROL per button: the references as they were written before (no namespace, or the release namespace) refuse the person who holds rights only where
the object is.

Usage: test-share-rights.py. Needs helm and jq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
import importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, fn))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = load('tbi', 'test-builder-install.py')
fails = []
checks = 0


def expect(what, got, want):
    global checks
    checks += 1
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


SETTINGS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'settings-page')))
COMPS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'compositions-page'), ['namespace=krateo-composition']))
GROUPS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'groups-page')))
OBJ, FOREIGN = 'team-a', 'team-b'
# the namespaces a person may create, patch and delete Roles and RoleBindings in; '*' is a cluster-wide binding
PERSONS = {'own namespace': {OBJ}, 'no right': set(), 'cluster administrator': {'*'}, 'foreign namespace': {FOREIGN}}
MAY = {'own namespace': True, 'no right': False, 'cluster administrator': True, 'foreign namespace': False}


def can(person, ns):
    held = PERSONS[person]
    return '*' in held or (ns != '' and ns in held)


def answers(person, verb, resource, ns=OBJ):
    return [{'verb': verb, 'group': 'rbac.authorization.k8s.io', 'resource': resource, 'namespace': ns, 'allowed': can(person, ns)}]


def refs(chart, kind, name, data):
    """The references of a widget as snowplow builds them: the written items, then each template over its iterator."""
    spec = chart.get(kind, name)['spec']
    out = list((spec.get('resourcesRefs') or {}).get('items') or [])
    for t in spec.get('resourcesRefsTemplate') or []:
        for item in tbi.jq(t['iterator'].strip()[2:-1], data):
            out.append({k: (tbi.jq(v.strip()[2:-1], item) if str(v).startswith('${') else v) for k, v in t['template'].items()})
    return out


def sent(person, references, ids):
    """The ids of `ids` that snowplow lets through for this person (a reference with no namespace is judged on the whole cluster)."""
    return [r['id'] for r in references if r['id'] in ids and can(person, r.get('namespace', ''))]


def button(label, person, chart, kind, name, data, ids, before_ns):
    got = refs(chart, kind, name, data)
    expect(f'{label}/{person}: the references the write gets', sorted(sent(person, got, ids)), sorted(ids) if MAY[person] else [])
    if person == 'own namespace':
        before = [{'id': i, 'namespace': before_ns} for i in ids]
        expect(f'CONTROL {label}: the references as they were written refuse the person who may write only where the object is', sent(person, before, ids), [])


# ---------------------------------------------------------------- the Share window of a composition (Share)
AV = 'composition.krateo.io/v1'
EXTRAS = {'name': 'alpha', 'namespace': OBJ, 'apiVersion': AV, 'kind': 'Widget'}
RAW = {'crds': {'items': []}, 'versions': {'versions': [{'groupVersion': AV, 'version': 'v1'}]},
       'kinds': {'groupVersion': AV, 'resources': [{'name': 'widgets', 'kind': 'Widget'}]},
       'allCompositions': {'items': [{'apiVersion': AV, 'kind': 'Widget', 'metadata': {'name': 'alpha', 'namespace': OBJ, 'uid': 'uid-a'}}]}}
CREATE = ['create-role', 'create-rolebinding']
for person in PERSONS:
    out = tbi.resolve(COMPS, 'composition-share', dict(RAW, mayCreateRole=answers(person, 'create', 'roles'), mayCreateRoleBinding=answers(person, 'create', 'rolebindings')), EXTRAS)
    button('share', person, COMPS, 'Form', 'composition-share', out, CREATE, '')
    wd = tbi.resolved_widget(COMPS, 'Form', 'composition-share', out, EXTRAS, 'share ' + person)['spec']['widgetData']
    expect(f'share/{person}: locked only on a clear no, with its reason', (wd['submitDisabled'], [n['titleKey'] for n in wd['notices']]),
           (not MAY[person], [] if MAY[person] else ['app.settings.access-share.cannot-share']))
out = tbi.resolve(COMPS, 'composition-share', RAW, EXTRAS)
expect('share/no answer: stays usable', tbi.resolved_widget(COMPS, 'Form', 'composition-share', out, EXTRAS, 'share none')['spec']['widgetData']['submitDisabled'], False)

# ---------------------------------------------------------------- the rows below it (Stop sharing, Finish sharing, Remove)
ROLE = {'name': 'r', 'namespace': OBJ, 'created': '2026-12-20T10:00:00Z', 'subject': 'grace', 'subjectKind': 'User', 'subjectName': 'grace', 'subjectNames': 'grace',
        'owner': {'kind': 'Widget', 'name': 'alpha', 'uid': 'u'}, 'scope': 'composition', 'scopeKind': '', 'verbs': ['get']}
BINDING = {'name': 'r', 'namespace': OBJ, 'roleName': 'r', 'names': ['grace']}
DELETE = ['delete-shared-binding', 'delete-shared-role']


def cells(chart, name, data):
    rows = tbi.jq(chart.expression('Table', name, 'dataSource'), data)
    return [{c['valueKey']: c.get('stringValue') for c in row} for row in rows]


WHO = COMPS.get('RESTAction', 'composition-share-who')['spec']
for person in PERSONS:
    for bound, label in (([BINDING], 'stop sharing'), ([], 'finish sharing')):
        data = dict(EXTRAS, sharedRoles=[ROLE], sharedBindings=bound, mayListRoles=[{'allowed': True}], mayListBindings=[{'allowed': True}],
                    mayRemove=answers(person, 'delete', 'roles'), mayRemoveBinding=answers(person, 'delete', 'rolebindings'),
                    mayCreateRole=answers(person, 'create', 'roles'), mayCreateRoleBinding=answers(person, 'create', 'rolebindings'))
        out = dict(EXTRAS, **tbi.jq(WHO['filter'], data))
        flag, ids = ('cannotRemove', DELETE) if bound else ('cannotFinish', ['create-shared-binding'])
        button(f'{label} (composition page)', person, COMPS, 'Table', 'composition-share-who', out, ids, 'krateo-system' if bound else '')
        expect(f'{label} (composition page)/{person}: greyed only on a clear no', cells(COMPS, 'composition-share-who', out)[0][flag], 'false' if MAY[person] else 'true')

# ---------------------------------------------------------------- shared access (the Access page's list)
for person in PERSONS:
    for bound, label in (([BINDING], 'stop sharing'), ([], 'finish sharing')):
        row = {'name': 'r', 'namespace': OBJ, 'scope': 'composition', 'kind': 'Widget', 'composition': 'alpha', 'subjectKind': 'User', 'subjectName': 'grace', 'subjectNames': 'grace',
               'subject': 'grace', 'rights': 'open', 'state': 'shared' if bound else 'unfinished', 'bindingElsewhere': False,
               'cannotRemove': not can(person, OBJ), 'cannotCreate': not can(person, OBJ)}
        flag, ids = ('cannotRemove', DELETE) if bound else ('cannotFinish', ['create-shared-binding'])
        button(f'{label} (Access page)', person, SETTINGS, 'Table', 'access-shared', {'shared': [row]}, ids, 'krateo-system' if bound else '')
        expect(f'{label} (Access page)/{person}: greyed only on a clear no', cells(SETTINGS, 'access-shared', {'shared': [row]})[0][flag], 'false' if MAY[person] else 'true')
# the Access page's read asks each right in the row's namespace, and no answer leaves the row usable
API = {s['name']: s for s in SETTINGS.get('RESTAction', 'access-share')['spec']['api']}
expect('Access page: finishing is asked as create rolebindings in the namespace of each pair',
       (API['mayFinish']['access']['verb'], API['mayFinish']['access']['resource'], API['mayFinish']['access']['namespace'], tbi.jq(API['mayFinish']['dependsOn']['iterator'], {'sharedRoles': [ROLE, ROLE]})),
       ('create', 'rolebindings', '${ .namespace }', [{'namespace': OBJ}]))
TWO = [dict(ROLE), dict(ROLE, name='s', namespace=FOREIGN)]
ASKED = [dict(a, namespace=n, allowed=ok) for n, ok in ((OBJ, True), (FOREIGN, False)) for a in answers('cluster administrator', 'create', 'rolebindings')]
ra = SETTINGS.get('RESTAction', 'access-share')['spec']['filter']
shared = tbi.jq(ra, {'ns': OBJ, 'sharedRoles': TWO, 'sharedBindings': [], 'mayFinish': ASKED, 'mayRemove': [], 'mayRemoveBinding': []})['shared']
expect('Access page: each row is judged in its own namespace; no answer on removing leaves it usable',
       [(r['namespace'], r['cannotCreate'], r['cannotRemove']) for r in shared], [(OBJ, False, False), (FOREIGN, True, False)])
mixed = refs(SETTINGS, 'Table', 'access-shared', {'shared': [dict(shared[1], cannotRemove=True), dict(shared[0], cannotRemove=False)]})
expect('Access page: the references name the namespace of a row that offers the write', sorted((r['id'], r['namespace']) for r in mixed),
       [('create-shared-binding', OBJ), ('delete-shared-binding', OBJ), ('delete-shared-role', OBJ)])

# ---------------------------------------------------------------- granting access (the Access page's form)
for person in PERSONS:
    out = tbi.resolve(SETTINGS, 'access-grants', {'bindings': {'items': []}, 'roles': {'items': []},
                                                   'mayGrantRole': answers(person, 'create', 'roles'), 'mayGrantBinding': answers(person, 'create', 'rolebindings')},
                      {'username': 'sam', 'ns': OBJ})
    button('grant access', person, SETTINGS, 'Form', 'access-grant', out, CREATE, '')
    wd = tbi.resolved_widget(SETTINGS, 'Form', 'access-grant', out, {'username': 'sam', 'ns': OBJ}, 'grant ' + person)['spec']['widgetData']
    expect(f'grant access/{person}: locked only on a clear no, with its reason', (wd['submitDisabled'], [n['titleKey'] for n in wd['notices']]),
           (not MAY[person], [] if MAY[person] else ['app.settings.user-created.give-access-denied']))
out = tbi.resolve(SETTINGS, 'access-grants', {'bindings': {'items': []}, 'roles': {'items': []}}, {'username': 'sam', 'ns': OBJ})
expect('grant access/no answer: stays usable', tbi.resolved_widget(SETTINGS, 'Form', 'access-grant', out, {}, 'grant none')['spec']['widgetData']['submitDisabled'], False)
ops = SETTINGS.get('Form', 'access-grant')['spec']['widgetData']['actions']['rest'][0]['ops']
typed = {'subjectKind': 'User', 'subjectName': 'grace', 'namespace': FOREIGN, 'preset': 'viewer'}
written = [tbi.jq(o['value'].strip()[2:-1], {'json': typed}) for op in ops for o in op['payloadToOverride'] if o['name'] == 'metadata.namespace']
expect('grant access: both objects are written into the namespace typed in the form, not the one the reference names', written, [FOREIGN, FOREIGN])

# ---------------------------------------------------------------- a group's "Take access away"
TAKE = ['delete-grant-binding', 'delete-grant-role']
for person in PERSONS:
    bound = [{'namespace': OBJ, 'removeBlocked': 'false' if can(person, OBJ) else 'true'}]
    button('take access away', person, GROUPS, 'Listy', 'group-bound', {'boundTo': bound}, TAKE, 'krateo-system')
mixed = refs(GROUPS, 'Listy', 'group-bound', {'boundTo': [{'namespace': FOREIGN, 'removeBlocked': 'true'}, {'namespace': OBJ, 'removeBlocked': 'false'}]})
expect('take access away: the reference names the namespace of a row that offers it', sorted({r['namespace'] for r in mixed}), [OBJ])

# ---------------------------------------------------------------- the Access page's own Share form (the second door, the same definition)
for person in PERSONS:
    out = {'ns': OBJ, 'deniedCreateRole': not can(person, OBJ)}
    button('share (Access page)', person, SETTINGS, 'Form', 'access-share', out, CREATE, '')
    expect(f'share (Access page)/{person}: locked only on a clear no', tbi.jq(SETTINGS.expression('Form', 'access-share', 'submitDisabled'), out), not MAY[person])
expect('share: both doors write their references from one definition',
       SETTINGS.get('Form', 'access-share')['spec']['resourcesRefsTemplate'], COMPS.get('Form', 'composition-share')['spec']['resourcesRefsTemplate'])

# ---------------------------------------------------------------- the role written and the binding refused: the form says so
def said(chart, form, op, status, message):
    """The key of the sentence a refused op shows: the first of its cases that applies."""
    ops = chart.get('Form', form)['spec']['widgetData']['actions']['rest'][0]['ops']
    cases = next(o for o in ops if o['resourceRefId'] == op).get('errorMessageCases') or []
    for c in cases:
        when = c.get('when')
        if c['status'] == str(status) and (not when or tbi.jq(when.strip()[2:-1], {'response': {'message': message}})):
            return c['key']
    return None


NO_BINDING = 'rolebindings.rbac.authorization.k8s.io is forbidden: User "sam" cannot create resource "rolebindings"'
NO_ROLE = 'roles.rbac.authorization.k8s.io is forbidden: User "sam" cannot create resource "roles"'
expect('group access: a refused binding says the role was created and is not bound', said(GROUPS, 'group-give-access', 'create-rolebinding', 403, NO_BINDING), 'app.groups.group-access.denied-rolebindings')
expect('group access: a refused role says nothing was changed', said(GROUPS, 'group-give-access', 'create-role', 403, NO_ROLE), 'app.groups.group-access.denied-roles')
op_words = [bool(o.get('errorMessageCases')) for o in GROUPS.get('Form', 'group-give-access')['spec']['widgetData']['actions']['rest'][0]['ops']]
expect('group access: every write of the set carries its own sentences (the action\'s are never read for a set)', op_words, [True, True, True, True])
expect('group access: pressing again finishes, a role already there is accepted', GROUPS.get('Form', 'group-give-access')['spec']['widgetData']['actions']['rest'][0]['ops'][0].get('okStatuses'), ['409'])
expect('grant access: a refused binding says the role was created and is not bound', said(SETTINGS, 'access-grant', 'create-rolebinding', 403, NO_BINDING), 'app.settings.access-grant.denied-rolebindings')
expect('CONTROL: the refusal of the role does not say a role was created', said(SETTINGS, 'access-grant', 'create-role', 403, NO_ROLE), 'app.settings.user-created.give-access-denied')

# ---------------------------------------------------------------- what a press sends and says (the frontend's set: writes in order, stop at the first refusal, the failed write's own words)
def press(chart, form, answers, answers_of=None, submitted=None):
    """(the ids sent, the key shown) for one press; `answers` maps a ref id to the status the server gives, 201 otherwise. `when` is taken as true for
    the writes named in `answers_of` only, when given (the group form picks one of three writes of the Role at press time)."""
    ops = chart.get('Form', form)['spec']['widgetData']['actions']['rest'][0]['ops']
    sent_ids = []
    for op in ops:
        rid = op['resourceRefId']
        if answers_of is not None and rid not in answers_of:
            continue
        sent_ids.append(rid)
        status, message = answers.get(rid, (201, ''))
        if status < 300 or str(status) in (op.get('okStatuses') or []):
            continue
        for c in op.get('errorMessageCases') or []:
            when = c.get('when')
            if c['status'] == str(status) and (not when or tbi.jq(when.strip()[2:-1], {'response': {'message': message}})):
                return sent_ids, c['key']
        return sent_ids, None
    return sent_ids, 'success'


GROUP_SET = ['create-role', 'create-rolebinding']
half = press(GROUPS, 'group-give-access', {'create-rolebinding': (403, NO_BINDING)}, GROUP_SET)
expect('group access, binding refused: both were sent and the sentence says the role is there and not bound', half, (GROUP_SET, 'app.groups.group-access.denied-rolebindings'))
again = press(GROUPS, 'group-give-access', {'create-role': (409, 'already exists')}, GROUP_SET)
expect('group access, pressed again: the role there is accepted and the binding is written', again, (GROUP_SET, 'success'))
expect('group access, first write refused: nothing else is sent, and it says nothing was changed',
       press(GROUPS, 'group-give-access', {'create-role': (403, NO_ROLE)}, GROUP_SET), (['create-role'], 'app.groups.group-access.denied-roles'))
expect('grant access, binding refused: the sentence says the role was created and is bound to nobody',
       press(SETTINGS, 'access-grant', {'create-rolebinding': (403, NO_BINDING)}), (CREATE, 'app.settings.access-grant.denied-rolebindings'))
expect('grant access, first write refused: nothing else is sent', press(SETTINGS, 'access-grant', {'create-role': (403, NO_ROLE)}),
       (['create-role'], 'app.settings.user-created.give-access-denied'))
# pressing Grant access again does NOT finish: a role that is there is never bound (it may carry other rights than the level chosen, and this form does not compare them)
expect('grant access, pressed again: the role there is refused, the binding is not written, and it does not claim there is access',
       press(SETTINGS, 'access-grant', {'create-role': (409, 'already exists')}), (['create-role'], 'app.settings.access-grant.role-exists'))

for f in fails:
    print('[FAIL]', f)
if not fails:
    print(f'[PASS] sharing and granting are judged where the object is, locked only on a clear no ({checks} checks)')
raise SystemExit(len(fails))
