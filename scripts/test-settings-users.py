#!/usr/bin/env python3
"""
test-settings-users — Settings > Users, resolved without a Secret.

WHAT IT GUARDS. restaction.settings-users lists the users the cluster knows — basic-strategy User
CRs and the User subjects of portal-managed access grants — instead of the per-user clientconfig
Secrets it used to LIST (lint-ra-secrets.py says why no RESTAction may). Resolved on fixtures shaped
like the demo cluster (admin and cyberjoker User CRs; grants as form.access-grant writes them):
  1. Who is listed: the union, once each, sorted; an OIDC identity once it holds a grant; groups
     from the User CR; the grant count joined on the slugified subject label; a Group subject is
     not a user. Source names the set that listed each user: "User CR", "Grant" (a raw User
     subject of a managed grant) or "User CR · Grant".
  2. Each read denied or absent (an OIDC-only cluster has no User CRD) degrades to what remains;
     the prewarm (nothing served) is an empty table, never an error.
  3. No step touches secrets, and the table has no column the Secret alone could fill.
  4. The one-line note on who is listed sits right above the table, as a secondary Paragraph.
  5. The create form's username is a DNS-1123 label of at most 63 characters, as authn's User CRD
     requires (authn#142): checked by validating names against the form's own schema.
  6. Settings has no audit view of its own any more: nothing it renders reads AuditRecords or names
     the retired audit-log objects, and in their place one Markdown line links to /audit, a page
     the rendered set actually routes. Its old panel read one namespace's records; /audit reads the
     whole trail, so two views would disagree.
  Every resolved Table is validated against its CRD with --crds.

Usage: test-settings-users.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',), positionals=1)
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi', 'test-builder-install.py')
NS = tbi.NS
expect = tbi.expect
RA = 'settings-users'
CHART = None


def user(name, groups=None):
    obj = {'apiVersion': 'basic.authn.krateo.io/v1alpha1', 'kind': 'User',
           'metadata': {'name': name, 'namespace': NS}, 'spec': {'displayName': name}}
    if groups is not None:
        obj['spec']['groups'] = groups
    obj['spec']['passwordRef'] = {'name': f'{name}-password', 'namespace': NS, 'key': 'password'}
    return obj


def grant(subject, ns, kind='User'):
    """A RoleBinding as form.access-grant writes it: slug label, RAW subject name."""
    slug = ''.join(c if (c.isascii() and (c.isalnum() or c == '-')) else '-' for c in subject.lower())
    return {'metadata': {'name': f'krateo-access-{slug}-{ns}', 'namespace': ns,
                         'labels': {'krateo.io/managed-by': 'portal-access', 'krateo.io/subject': slug}},
            'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': f'krateo-access-{slug}-{ns}'},
            'subjects': [{'apiGroup': 'rbac.authorization.k8s.io', 'kind': kind, 'name': subject}]}


DELETION_KEYS = ('deleteBindings', 'deleteRoles', 'grantsRemoved', 'grantsKept', 'deleteBlocked')
USERS = {'items': [user('cyberjoker', ['devs']), user('admin', ['admins']), user('s6-harness')]}
GRANTS = {'items': [grant('cyberjoker', 'team-a'), grant('cyberjoker', 'team-b'),
                    grant('Jane.Doe@example.com', 'team-a'), grant('platform-ops', 'team-a', kind='Group')]}


def table(out, label):
    doc = tbi.resolved_widget(CHART, 'Table', RA, out, {}, f'{RA} ({label})')
    return [{c['valueKey']: c.get('stringValue') for c in row} for row in doc['spec']['widgetData']['dataSource']]


def check_who_is_listed():
    f = []
    out = tbi.resolve(CHART, RA, {'basicUsers': USERS, 'grantBindings': GRANTS}, {})
    out['personas'] = [{k: v for k, v in p.items() if k not in DELETION_KEYS} for p in out['personas']]
    expect(f, 'personas', out['personas'], [
        {'username': 's6-harness', 'groups': [], 'displayName': 's6-harness', 'secret': 's6-harness-password', 'disabled': False, 'lastSignin': 'hidden', 'signInMethod': 'unknown', 'grants': 0, 'source': 'User CR', 'needsAttention': True},
        {'username': 'Jane.Doe@example.com', 'groups': [], 'displayName': '', 'secret': '', 'disabled': False, 'lastSignin': 'hidden', 'signInMethod': 'unknown', 'grants': 1, 'source': 'Grant', 'needsAttention': False},
        {'username': 'admin', 'groups': ['admins'], 'displayName': 'admin', 'secret': 'admin-password', 'disabled': False, 'lastSignin': 'hidden', 'signInMethod': 'unknown', 'grants': 0, 'source': 'User CR', 'needsAttention': False},
        {'username': 'cyberjoker', 'groups': ['devs'], 'displayName': 'cyberjoker', 'secret': 'cyberjoker-password', 'disabled': False, 'lastSignin': 'hidden', 'signInMethod': 'unknown', 'grants': 2, 'source': 'User CR · Grant', 'needsAttention': False}])
    shown = ('user', 'person', 'grants', 'signin')
    rows = [{k: r[k] for k in shown} | {'groups': r['groups']} for r in table(out, 'both read')]
    expect(f, 'table rows', rows, [
        {'user': 's6-harness', 'person': 's6-harness', 'grants': '0', 'signin': 'Can only sign in', 'groups': '—'},
        {'user': 'Jane.Doe@example.com', 'person': 'Jane.Doe@example.com', 'grants': '1', 'signin': 'Not known', 'groups': '—'},
        {'user': 'admin', 'person': 'admin', 'grants': '0', 'signin': 'Local account', 'groups': '[{"type":"admins","status":"True","color":"default"}]'},
        {'user': 'cyberjoker', 'person': 'cyberjoker', 'grants': '2', 'signin': 'Local account', 'groups': '[{"type":"devs","status":"True","color":"default"}]'}])
    return f


def check_denied_reads_degrade():
    f = []
    cases = [('User CRs denied or absent (OIDC-only)', {'basicUsers': 'ERROR', 'grantBindings': GRANTS},
              [('Jane.Doe@example.com', 'Grant'), ('cyberjoker', 'Grant')]),
             ('grants denied', {'basicUsers': USERS, 'grantBindings': 'ERROR'},
              [('s6-harness', 'User CR'), ('admin', 'User CR'), ('cyberjoker', 'User CR')]),
             ('both denied', {'basicUsers': 'ERROR', 'grantBindings': 'ERROR'}, []),
             ('prewarm, nothing served', {}, [])]
    for label, resp, want in cases:
        out = tbi.resolve(CHART, RA, resp, {})
        expect(f, f'{label}: users and sources', [(p['username'], p['source']) for p in out['personas']], want)
        table(out, label)
    return f


def check_no_secret_is_read():
    f = []
    ra = CHART.get('RESTAction', RA)
    expect(f, 'no step path or access filter names secrets',
           [st['name'] for st in ra['spec']['api'] if 'secrets' in (st.get('path') or '')
            or (st.get('userAccessFilter') or {}).get('resource') == 'secrets'], [])
    cols = [c['valueKey'] for c in CHART.get('Table', RA)['spec']['widgetData']['columns']]
    expect(f, 'columns', cols, ['person', 'groups', 'signin', 'lastSignin', 'grants'])  # user, secret, hasAccount ... are cells, not columns
    return f


NOTE = 'People who sign in through OIDC, LDAP or OAuth appear here once they have been given access with “Give access” in this portal. Access given in any other way isn’t shown.'


def check_note_above_the_table():
    f = []
    note = tbi.resolved_widget(CHART, 'Paragraph', 'settings-users-note', {}, {}, 'settings-users-note')
    expect(f, 'note', {k: note['spec']['widgetData'].get(k) for k in ('text', 'type')},
           {'text': NOTE, 'type': 'secondary'})
    # The note and the table are the Users panel's, which the Users tab shows.
    tab = CHART.get('Flex', 'settings-tab-users')['spec']
    if 'settings-users-card' not in [i['resourceRefId'] for i in tab['widgetData']['items']]:
        f.append('the Users tab does not show the Users panel')
    card = CHART.get('Card', 'settings-users-card')['spec']
    refs = {r['id']: r for r in card['resourcesRefs']['items']}
    items = [i['resourceRefId'] for i in card['widgetData']['items']]
    # The note, then the unread-list slot (empty unless a read failed), then the table.
    expect(f, 'note sits above the table, the unread-list slot between them',
           items[items.index('settings-users-note') + 1:][:2] if 'settings-users-note' in items else [],
           ['settings-users-unread-slot', 'settings-users'])
    expect(f, 'note ref', {k: (refs.get('settings-users-note') or {}).get(k) for k in ('name', 'resource')},
           {'name': 'settings-users-note', 'resource': 'paragraphs'})
    if 'paragraphs' not in card['widgetData']['allowedResources']:
        f.append('settings-users-card does not allow paragraphs')
    return f


def check_username_is_a_dns_label():
    """The create form admits exactly what authn's User CRD admits (authn#142): a lowercase
    DNS-1123 label of at most 63 characters. A longer name that passed the form would create the
    <username>-password Secret, then have its User refused, and a retry would read as 409."""
    import jsonschema
    f = []
    username = CHART.get('Form', 'settings-user-create')['spec']['widgetData']['schema']['properties']['username']
    expect(f, 'maxLength', username.get('maxLength'), 63)
    ok = ['a', 'jane-doe', 'a1', 'x' * 63, 'a' + '-' * 61 + 'b']
    bad = ['x' * 64, 'Jane', '-a', 'a-', 'a_b', 'a.b', '']
    valid = lambda v: jsonschema.Draft7Validator(username).is_valid(v)
    expect(f, 'accepted', [v for v in ok if not valid(v)], [])
    expect(f, 'refused', [v for v in bad if valid(v)], [])
    return f


def check_admins_group_asks_a_second_confirmation():
    """Choosing the admins group submits through `submit-admin`, the same two writes behind a confirmation
    that states the consequence; every other option keeps `submit`, which carries no confirmation."""
    f = []
    w = form_for(bindings_of(CRB_BOUND))['spec']['widgetData']
    options = w['schema']['properties']['group']['enum']
    admins = [o for o in options if o == 'admins']
    expect(f, 'the enum holds bare group names', options, ['none', 'devs', 'admins'])
    ol = {o['name']: o['options'] for o in w['optionLabels']}['group']
    expect(f, 'the password field offers Generate and a confirm field', [x for x in w.get('fieldInputs', []) if x['name'] == 'password'], [{'name': 'password', 'generate': True, 'confirm': True}])
    expect(f, 'Portal access only is the card chosen first', w['initialValues']['group'] if 'initialValues' in w else 'none', 'none')
    expect(f, 'the Developer card claims no cluster-wide read (devs holds no ClusterRole)', [bool(re.search(r'namespaces|CRD', o['description'])) for o in ol if o['value'] == 'devs'], [False])
    expect(f, 'every option has a label and a catalog key, none says demo-system', [(o['value'], bool(o['label']), o['labelKey'].startswith('app.settings.user-fields.group-card-') and o['labelKey'].endswith('-label') and o['descriptionKey'] == o['labelKey'][:-len('-label')] + '-description' and bool(o['description']), 'demo' in o['label'] + o['description'] + w['schema']['properties']['group']['description']) for o in ol],
           [(v, True, True, False) for v in options])
    expect(f, 'None is a card of its own and the initial value, so the group is required (an empty group would be a fourth state nobody can name; it posts the same as none)', ('group' in w['schema']['required'], w['initialValues']['group']), (True, 'none'))
    sel = w['submitActionSelector']
    expect(f, 'selector reads the group field', (sel['field'], sel['default']), ('group', 'submit'))
    expect(f, 'only the admins option is routed away', sel['map'], {admins[0]: 'submit-admin'})
    acts = {a['id']: a for a in w['actions']['rest']}
    expect(f, 'both actions exist', sorted(acts), ['submit', 'submit-admin'])
    expect(f, 'the ordinary one asks nothing extra', 'confirmation' in acts['submit'], False)
    conf = acts['submit-admin'].get('confirmation') or {}
    expect(f, 'the admin one is keyed', sorted(k for k in conf if k.endswith('Key')), ['messageKey', 'okLabelKey', 'titleKey'])
    expect(f, 'it states the consequence', 'cluster-admin' in conf.get('message', ''), True)
    expect(f, 'it asks for the new account\'s username typed, filled from the form at submit', conf.get('typeToConfirm'), {'value': '${username}'})
    expect(f, 'the ordinary create does not', 'typeToConfirm' in (acts['submit'].get('confirmation') or {}), False)
    expect(f, 'both write the same things', acts['submit']['ops'], acts['submit-admin']['ops'])
    expect(f, 'and both refs exist', sorted(o['resourceRefId'] for o in acts['submit-admin']['ops']), ['create-secret', 'create-user'])
    return f


def check_user_row_actions():
    """SET-1: each Users row offers Manage access, Change group, Reset password and Delete. The three that change an
    account show only for a person with a User CR (an SSO identity known by a grant has nothing to change here); Delete asks
    for the person's name to be typed, names the grants that stay, removes the User then the Secret it points at, and the
    two pages the other actions open are routed."""
    f = []
    wd = CHART.get('Table', RA)['spec']['widgetData']
    acts = {a['actionId']: a for a in wd['rowActions']}
    expect(f, 'row actions', list(acts), ['manage-access', 'change-group', 'reset-password', 'disable-user', 'enable-user', 'delete-user'])
    expect(f, 'Manage access is always offered', acts['manage-access'].get('visibleWhenKey'), None)
    expect(f, 'Manage access is the one visible link beside the menu (inline), the others stay in it', [n for n, a in acts.items() if a.get('inline')], ['manage-access'])
    expect(f, 'account-changing actions gated on', [acts[a].get('visibleWhenKey') for a in ('change-group', 'reset-password', 'delete-user', 'disable-user', 'enable-user')], ['hasAccount'] * 3 + ['canDisable', 'isDisabled'])
    nav = {a['id']: a['path'] for a in wd['actions']['navigate']}
    expect(f, 'navigate paths', nav, {'manage-access': '/settings/access/${user}', 'change-group': '/settings/users/${user}/group',
                                      'reset-password': '/settings/users/${user}/password'})
    delete = [a for a in wd['actions']['rest'] if a['id'] == 'delete-user'][0]
    conf = delete.get('confirmation') or {}
    expect(f, 'delete types the name', (conf.get('typeToConfirm') or {}).get('value'), '${user}')
    if not all(k in str(conf.get('alert', {}).get('messageParams')) for k in ('${grantsRemoved}', '${grantsKept}')):
        f.append('the delete confirmation does not list the grants that go and the ones that stay')
    refs = {r['id']: (r['resource'], r['verb']) for r in CHART.get('Table', RA)['spec']['resourcesRefs']['items']}
    expect(f, 'delete writes', [(o['resourceRefId'], refs[o['resourceRefId']]) for o in delete['ops']],
           [('delete-grant-role', ('roles', 'DELETE')), ('delete-grant-binding', ('rolebindings', 'DELETE')),
            ('delete-user', ('users', 'DELETE')), ('delete-user-secret', ('secrets', 'DELETE'))])
    for path in ('group', 'password'):
        page = CHART.get('Flex', f'page-settings-user-{path}')
        expect(f, f'{path} page route', page['metadata']['annotations']['krateo.io/nav-path'], f'/settings/users/{{username}}/{path}')
    return f


def check_disable_and_gates():
    """Disable / Enable sign-in patch `spec.disabled` and say that open sessions run until they expire; a control the caller's
    access answer refuses is drawn disabled with a reason, and only on an explicit no (a stage that gave no answer
    leaves it enabled)."""
    f = []
    wd = CHART.get('Table', RA)['spec']['widgetData']
    rest = {a['id']: a for a in wd['actions']['rest']}
    for aid, want in (('disable-user', True), ('enable-user', False)):
        if rest[aid]['payload']['spec'] != {'disabled': want}:
            f.append(f'{aid} does not patch spec.disabled to {want}')
    if 'until they expire' not in rest['disable-user']['confirmation']['message']:
        f.append('the disable confirmation does not say open sessions run until they expire')
    gated = {a['actionId']: (a.get('disabledWhenKey'), bool(a.get('disabledReason')), bool(a.get('disabledReasonKey'))) for a in wd['rowActions'] if a.get('disabledWhenKey')}
    expect(f, 'gated actions carry a reason and a key', gated, {a: (k, True, True) for a, k in (('change-group', 'cannotPatch'), ('reset-password', 'cannotReset'),
           ('disable-user', 'cannotPatch'), ('enable-user', 'cannotPatch'), ('delete-user', 'cannotDelete'))})
    # The three permission questions are `access` stages (the caller's own RBAC, no POST), so the RESTAction can be stored and pushed.
    stages = {s['name']: s for s in CHART.get('RESTAction', RA)['spec']['api']}
    expect(f, 'the permission stages are access stages', {n: sorted(k for k in stages[n] if k in ('access', 'verb', 'path', 'payload')) for n in ('mayPatchUser', 'mayDeleteUser', 'maySetPassword')},
           {n: ['access'] for n in ('mayPatchUser', 'mayDeleteUser', 'maySetPassword')})
    expect(f, 'no stage of the page POSTs', sorted(n for n, s in stages.items() if s.get('verb') == 'POST'), [])
    expect(f, 'what each stage asks', {n: (stages[n]['access']['verb'], stages[n]['access']['group'], stages[n]['access']['resource']) for n in ('mayPatchUser', 'mayDeleteUser', 'maySetPassword')},
           {'mayPatchUser': ('patch', 'basic.authn.krateo.io', 'users'), 'mayDeleteUser': ('delete', 'basic.authn.krateo.io', 'users'), 'maySetPassword': ('patch', '', 'secrets')})
    users = {'items': [user('a', ['devs'])]}
    users['items'][0]['spec']['disabled'] = True
    allow = [{'verb': 'patch', 'allowed': True}]   # an `access` stage answers a LIST of entries, one per iterator element
    deny = [{'verb': 'patch', 'allowed': False}]
    for label, probes, want in (('all allowed', dict(mayPatchUser=allow, mayDeleteUser=allow, maySetPassword=allow), ('false', 'false', 'false')),
                                ('delete denied', dict(mayPatchUser=allow, mayDeleteUser=deny, maySetPassword=allow), ('false', 'true', 'false')),
                                ('probe not evaluated', dict(mayPatchUser='ERROR', mayDeleteUser='ERROR', maySetPassword='ERROR'), ('false', 'false', 'false')),
                                ('empty answers', dict(mayPatchUser=[], mayDeleteUser=[], maySetPassword=[]), ('false', 'false', 'false')),
                                ('no answers at all', {}, ('false', 'false', 'false')),
                                ('all denied', dict(mayPatchUser=deny, mayDeleteUser=deny, maySetPassword=deny), ('true', 'true', 'true'))):
        out = tbi.resolve(CHART, RA, dict({'basicUsers': users, 'grantBindings': {'items': []}}, **probes), {})
        cells = {c['valueKey']: c.get('stringValue') for c in table_cells(out)[0]}
        expect(f, f'{label}: cannotPatch, cannotDelete, cannotReset', (cells['cannotPatch'], cells['cannotDelete'], cells['cannotReset']), want)
    cells = {c['valueKey']: c.get('stringValue') for c in table_cells(out)[0]}
    expect(f, 'a disabled account offers Enable, not Disable', (cells['isDisabled'], cells['canDisable'], cells['signin']), ('true', 'false', 'Sign-in disabled'))
    return f


def role_names(*pairs):
    return {'items': [{'metadata': {'name': f'krateo-access-{n}-{ns}', 'namespace': ns, 'labels': {'krateo.io/managed-by': 'portal-access'}}} for n, ns in pairs]}


def persona(out, name):
    return [p for p in out['personas'] if p['username'] == name][0]


def check_delete_takes_the_grants():
    """deleting a person takes their access grants with them, grants FIRST and the account last, so a set that
    stops halfway leaves the person with fewer rights, never more. A RoleBinding goes only when the person is its ONLY subject
    (another person or a group, even one of the same name, keeps it); the managed Role of a removed binding goes with it unless
    another binding uses it; the confirmation lists what goes and what stays, five names and then "+N"; grants that could not
    be read, or that the caller may not delete, switch the action off with the reason instead of deleting the user alone."""
    f = []
    def answers(allowed, *nss):
        # an `access` stage's result: one answer per namespace the stage was asked for
        return [{'verb': 'delete', 'group': 'rbac.authorization.k8s.io', 'resource': 'rolebindings', 'namespace': n, 'allowed': allowed} for n in nss]
    allow = answers(True, 'team-a', 'team-b', 'team-c', 'team-d')
    roles = role_names(('cyberjoker', 'team-a'), ('cyberjoker', 'team-b'), ('cyberjoker', 'team-c'), ('cyberjoker', 'team-d'), ('shared', 'team-a'))
    def run(grants, extra=None, role_items=roles):
        base = {'basicUsers': USERS, 'grantBindings': {'items': grants}, 'grantRoles': role_items, 'mayDeleteBinding': allow, 'mayDeleteRole': allow}
        return tbi.resolve(CHART, RA, dict(base, **(extra or {})), {})
    # 1. two own bindings, each with its own Role
    p = persona(run([grant('cyberjoker', 'team-a'), grant('cyberjoker', 'team-b')]), 'cyberjoker')
    expect(f, 'own bindings and their Roles go', (p['deleteBindings'], p['deleteRoles']),
           (['team-a/krateo-access-cyberjoker-team-a', 'team-b/krateo-access-cyberjoker-team-b'], ['team-a/krateo-access-cyberjoker-team-a', 'team-b/krateo-access-cyberjoker-team-b']))
    expect(f, 'nothing kept, nothing blocked', (p['grantsKept'], p['deleteBlocked']), ('—', ''))
    # 2. a binding with a second subject stays, and says who else is in it, and its Role stays
    shared = grant('cyberjoker', 'team-c'); shared['subjects'].append({'kind': 'User', 'name': 'bob', 'apiGroup': 'rbac.authorization.k8s.io'})
    p = persona(run([grant('cyberjoker', 'team-a'), shared]), 'cyberjoker')
    expect(f, 'a binding another person is in is kept, with its Role', (p['deleteBindings'], p['deleteRoles'], p['grantsKept']),
           (['team-a/krateo-access-cyberjoker-team-a'], ['team-a/krateo-access-cyberjoker-team-a'], 'krateo-access-cyberjoker-team-c · User bob'))
    # 3. a Group of the same name is not the person: its binding is neither theirs to delete nor counted; one holding both stays
    group_only = grant('cyberjoker', 'team-d', kind='Group')
    both = grant('cyberjoker', 'team-c'); both['subjects'].append({'kind': 'Group', 'name': 'cyberjoker', 'apiGroup': 'rbac.authorization.k8s.io'})
    p = persona(run([group_only, both]), 'cyberjoker')
    expect(f, 'a group of the same name: its own binding is not deleted, one that holds both stays', (p['deleteBindings'], p['deleteRoles'], p['grantsKept']),
           ([], [], 'krateo-access-cyberjoker-team-c · Group cyberjoker'))
    # 4. a Role another binding uses is not deleted; a Role the Access page did not create is not deleted
    other = grant('shared', 'team-a'); other['roleRef']['name'] = 'krateo-access-cyberjoker-team-a'
    p = persona(run([grant('cyberjoker', 'team-a'), other]), 'cyberjoker')
    expect(f, 'a Role another binding uses stays', (p['deleteBindings'], p['deleteRoles']), (['team-a/krateo-access-cyberjoker-team-a'], []))
    p = persona(run([grant('cyberjoker', 'team-a')], role_items=role_names()), 'cyberjoker')
    expect(f, 'a Role the Access page did not create is not deleted', (p['deleteBindings'], p['deleteRoles']), (['team-a/krateo-access-cyberjoker-team-a'], []))
    # 5. a long list is cut: five names, then +N
    many = [grant('cyberjoker', f'ns{i}') for i in range(7)]
    p = persona(run(many, role_items=role_names()), 'cyberjoker')
    expect(f, 'the confirmation lists five and then "+N"', p['grantsRemoved'], ', '.join(f'krateo-access-cyberjoker-ns{i}' for i in range(5)) + ' +2')
    expect(f, 'all seven are still deleted', len(p['deleteBindings']), 7)
    # 6. grants unread (bindings or Roles): the action is off with its reason, never the account alone
    for label, extra in (('bindings unread', {'grantBindings': 'ERROR'}), ('Roles unread', {'grantRoles': 'ERROR'})):
        out = run([grant('cyberjoker', 'team-a')], extra)
        expect(f, f'{label}: every account row is blocked with the reason', sorted({p['deleteBlocked'] for p in out['personas']}), ['app.settings.users.delete-blocked-unread'])
    # 7. the caller may not delete grants IN A NAMESPACE THE DELETION TOUCHES: the row that has grants there is blocked; a refusal for a
    # namespace the person has no grant in blocks nothing; a probe that gave no answer (the stage failed) blocks nothing.
    out = run([grant('cyberjoker', 'team-a')], {'mayDeleteBinding': answers(False, 'team-a')})
    expect(f, 'a refused delete right blocks the row that has grants there', (persona(out, 'cyberjoker')['deleteBlocked'], persona(out, 'admin')['deleteBlocked']), ('app.settings.users.delete-blocked-denied', ''))
    out = run([grant('cyberjoker', 'team-a')], {'mayDeleteBinding': answers(True, 'team-a') + answers(False, 'team-z')})
    expect(f, 'a refusal in a namespace the person has no grant in blocks nothing', persona(out, 'cyberjoker')['deleteBlocked'], '')
    out = run([grant('cyberjoker', 'team-a')], {'mayDeleteRole': answers(False, 'team-a')})
    expect(f, 'the Role right counts too', persona(out, 'cyberjoker')['deleteBlocked'], 'app.settings.users.delete-blocked-denied')
    out = run([grant('cyberjoker', 'team-a')], {'mayDeleteBinding': 'ERROR', 'mayDeleteRole': 'ERROR'})
    expect(f, 'an access stage that failed blocks nothing', persona(out, 'cyberjoker')['deleteBlocked'], '')
    out = run([grant('cyberjoker', 'team-a')], {'mayDeleteBinding': []})
    expect(f, 'no answer blocks nothing', persona(out, 'cyberjoker')['deleteBlocked'], '')
    # only a row with an account (a User CR) carries a deletion: a person who is only a grant subject (an identity provider's) has none
    out = run([grant('Jane.Doe@example.com', 'team-a')])
    expect(f, 'a person known only by a grant carries no deletion', sorted(set(DELETION_KEYS) & set(persona(out, 'Jane.Doe@example.com'))), [])
    # 8. the table: array cells, the reason key field, the order of the writes, and the paths
    out = run([grant('cyberjoker', 'team-a'), shared])
    row = {c['valueKey']: c for c in table_cells(out)[[r['stringValue'] for r in [[c for c in row if c['valueKey'] == 'user'][0] for row in table_cells(out)]].index('cyberjoker')]}
    expect(f, 'the row carries the lists as array cells', (row['deleteBindings']['arrayValue'], row['deleteBindings']['type']), (['team-a/krateo-access-cyberjoker-team-a'], 'array'))
    wd = CHART.get('Table', RA)['spec']['widgetData']
    delete = [a for a in wd['actions']['rest'] if a['id'] == 'delete-user'][0]
    expect(f, 'grants first (each Role before its binding), then the account, then its password', [o['resourceRefId'] for o in delete['ops']], ['delete-grant-role', 'delete-grant-binding', 'delete-user', 'delete-user-secret'])
    expect(f, 'the first two fan out over the row\'s lists', [o.get('fanOutPath') for o in delete['ops']], ['deleteRoles', 'deleteBindings', None, None])
    for op, key in zip(delete['ops'][:2], ('deleteRoles', 'deleteBindings')):
        vals = {o['name']: o['value'] for o in op['payloadToOverride']}
        for field, idx in (('metadata.name', '1'), ('metadata.namespace', '0')):
            got = tbi.jq(vals[field][2:-1], {'json': {key: 'team-a/krateo-access-x-team-a'}})
            expect(f, f'{key}: {field} is read from "<namespace>/<name>"', got, 'team-a/krateo-access-x-team-a'.split('/')[int(idx)])
    # 9. a deletion that stops after step 1, 2 or 3 and is run again leaves nothing behind. The steps are the table's own ops, in its own order, applied to
    # a state of bindings, Roles and the account; each run reads the RESTAction answer for the state that is left. (The Roles are listed from the live Roles and
    # the bindings from the live bindings, as the RESTAction's stages do.)
    def simulate(order, stop_after):
        grants_now = [grant('cyberjoker', 'team-a'), grant('cyberjoker', 'team-b')]
        roles_now = [('cyberjoker', 'team-a'), ('cyberjoker', 'team-b')]
        account = [True]
        def apply(step, p):
            if step == 'delete-grant-role':
                for r in p['deleteRoles']:
                    ns, name = r.split('/')
                    roles_now[:] = [(n, x) for n, x in roles_now if not (x == ns and f'krateo-access-{n}-{x}' == name)]
            elif step == 'delete-grant-binding':
                for r in p['deleteBindings']:
                    ns, name = r.split('/')
                    grants_now[:] = [g for g in grants_now if not (g['metadata']['namespace'] == ns and g['metadata']['name'] == name)]
            elif step == 'delete-user':
                account[0] = False
        def one_run(limit):
            out = tbi.resolve(CHART, RA, {'basicUsers': USERS, 'grantBindings': {'items': list(grants_now)}, 'grantRoles': role_names(*roles_now),
                                         'mayDeleteBinding': allow, 'mayDeleteRole': allow}, {})
            p = persona(out, 'cyberjoker')
            for i, step in enumerate(order):
                if limit is not None and i >= limit:
                    return
                apply(step, p)
        one_run(stop_after)
        one_run(None)
        return ([g['metadata']['name'] for g in grants_now], roles_now, account[0])
    real = [o['resourceRefId'] for o in delete['ops']][:3]
    for stop in (1, 2, 3):
        expect(f, f'stopped after step {stop} and run again: no binding, no Role, no account is left', simulate(real, stop), ([], [], False))
    old_order = ['delete-grant-binding', 'delete-grant-role', 'delete-user']
    expect(f, 'CONTROL: with the bindings first, a run stopped after step 1 leaves the Roles behind for good', simulate(old_order, 1)[:2], ([], [('cyberjoker', 'team-a'), ('cyberjoker', 'team-b')]))
    delete_row = [a for a in wd['rowActions'] if a['actionId'] == 'delete-user'][0]
    expect(f, 'the reason comes from the row', delete_row.get('disabledReasonKeyField'), 'deleteBlocked')
    return f


def check_add_user_local_is_greyed_only_on_a_clear_no():
    """Add user on a platform with local accounts writes a password Secret and then the User, so it needs create on both. The button is greyed out, with
    a reason that fits local accounts (never the invitations one), only on an explicit NO to either; no answer, a failed stage and an allowed answer leave it usable."""
    f = []
    ra = CHART.get('RESTAction', 'settings-user-local-rights')
    stages = {st['name']: st['access'] for st in ra['spec']['api']}
    expect(f, 'two access stages in the release namespace, no POST', {n: (a['verb'], a['group'], a['resource'], a['namespace']) for n, a in stages.items()},
           {'mayCreateUser': ('create', 'basic.authn.krateo.io', 'users', NS), 'mayCreateSecret': ('create', '', 'secrets', NS)})
    yes, no = [{'verb': 'create', 'allowed': True}], [{'verb': 'create', 'allowed': False}]
    def button(user, secret):
        d = {}
        if user is not None: d['mayCreateUser'] = user
        if secret is not None: d['mayCreateSecret'] = secret
        out = tbi.jq(ra['spec']['filter'], d)
        w = tbi.resolved_widget(CHART, 'Button', 'settings-user-create-cta', out, {}, 'add user (rights)')['spec']['widgetData']
        return w['disabled']
    expect(f, 'greyed only on an explicit no (user, secret, both); allowed, unanswered and a failed stage leave it on',
           [button(yes, yes), button(no, yes), button(yes, no), button(no, no), button(None, None), button(yes, None), button([], [])], [False, True, True, True, False, False, False])
    w = CHART.get('Button', 'settings-user-create-cta')['spec']['widgetData']
    expect(f, 'the reason is the local one, by key', (w['disabledReasonKey'], 'invitation' in w['disabledReason']), ('app.settings.user-create.denied-description', False))
    return f


def table_cells(out):
    doc = tbi.resolved_widget(CHART, 'Table', RA, out, {}, f'{RA} (cells)')
    return doc['spec']['widgetData']['dataSource']


def check_reset_password_never_leaks():
    """The new password a person types is sent in ONE place: the stringData of the Secret PATCH. It is masked as typed and in
    the confirmation (format password, writeOnly), is not an initial value, and appears in no message, confirmation text,
    navigation path or template expression, so it cannot reach a toast, a refusal's Details, a URL or a log line."""
    import json as _json
    f = []
    form = CHART.get('Form', 'settings-user-password')['spec']
    wd = form['widgetData']
    pw = wd['schema']['properties']['password']
    expect(f, 'masked and write-only', (pw.get('format'), pw.get('writeOnly')), ('password', True))
    expect(f, 'at least 12 characters, and it says so before it refuses', (pw.get('minLength'), pw['description'].startswith('At least 12 characters.')), (12, True))
    act = wd['actions']['rest'][0]
    ops = act['ops']
    expect(f, 'one write, to the Secret', [(o['resourceRefId'], o['payload']['kind']) for o in ops], [('patch-password', 'Secret')])
    where = [o['name'] for o in ops[0]['payloadToOverride'] if 'password' in _json.dumps(o['value'])]
    expect(f, 'the password is read by stringData only', where, ['stringData'])
    outside_ops = _json.dumps({k: v for k, v in act.items() if k != 'ops'})
    if '.json.password' in outside_ops:
        f.append('a message or confirmation reads the typed password')
    for key, text in (('successMessage', act['successMessage']), ('refusal', ops[0]['errorMessageCases'][0]['fallback'])):
        if '${' in text:
            f.append(f'{key} is computed: it could carry the typed value')
    if any(k in _json.dumps(form.get('widgetDataTemplate')) for k in ('.password', 'password:')):
        f.append('a template expression reads the password')
    if (wd.get('initialValues') or {}).get('password') is not None:
        f.append('the password has an initial value')
    for nav in (wd['buttonConfig'].get('secondary') or {}).get('navigateTo', ''), :
        if '${' in nav or '{' in nav:
            f.append('the Cancel path takes a value from the form')
    return f


def check_last_signin():
    """Last sign-in (portal#875, authn#203): the latest successful `authn.login.*` record per username, read by ONE fixed query,
    for platform admins only. Anyone else, a failed read and an audit pipeline that is off give an empty cell (the page still
    works); a person with no record in the window reads "No sign-in recorded" (the record is only kept for a year and was only written since authn 0.42), never "never"."""
    import urllib.parse
    f = []
    ra = CHART.get('RESTAction', RA)
    steps = {s['name']: s for s in ra['spec']['api']}
    step = steps['lastSignin']
    expect(f, 'reads through the portal reader', (step['endpointRef']['name'], step['verb']), ('clickhouse-portal-endpoint', 'GET'))
    expect(f, 'the admin stage comes first', ra['spec']['api'][0].get('access', {}).get('resource'), '*')
    if 'allowed' not in step['dependsOn']['iterator']:
        f.append('the read is not gated on the admin stage')
    expect(f, 'the read is optional', (step.get('continueOnError'), step.get('errorKey')), (True, 'lastSigninError'))
    sql = urllib.parse.unquote(step['path'])
    if '${' in step['path'] or '.extras' in sql or '.json' in sql:
        f.append('the query takes a value from the caller')
    for part in ("FROM default.krateo_audit", "ScopeName = 'github.com/krateo-platformops/authn/audit'", "startsWith(LogAttributes['krateo.action'], 'authn.login.')",
                 "LogAttributes['krateo.audit.outcome'] = 'success'", "GROUP BY username"):
        if part not in sql:
            f.append(f'the query lacks {part}')
    if 'stepup' in sql or 'OR ' in sql:
        f.append('the query counts more than the sign-in records')
    admin = [{'allowed': True}]
    ms = lambda iso: int(__import__('datetime').datetime.fromisoformat(iso.replace('Z', '+00:00')).timestamp() * 1000)
    rows = {'data': [{'username': 'admin', 'ts_ms': str(ms('2026-12-10T08:00:00Z')), 'action': 'authn.login.basic'}, {'username': 'Jane.Doe@example.com', 'ts_ms': ms('2026-11-02T09:30:00Z'), 'action': 'authn.login.ldap'}]}
    base = {'basicUsers': USERS, 'grantBindings': GRANTS}
    def cells(responses):
        out = tbi.resolve(CHART, RA, dict(base, **responses), {})
        doc = tbi.resolved_widget(CHART, 'Table', RA, out, {}, f'{RA} (last sign-in)')
        return {r[0]['stringValue']: next(c for c in r if c['valueKey'] == 'lastSignin') for r in doc['spec']['widgetData']['dataSource']}
    got = cells({'admin': admin, 'lastSignin': rows})
    expect(f, 'a time per person, none for the rest', {u: (c.get('stringValue'), c.get('format'), c.get('stringValueKey')) for u, c in got.items()}, {
        'Jane.Doe@example.com': ('2026-11-02T09:30:00Z', 'ago', None), 'admin': ('2026-12-10T08:00:00Z', 'ago', None),
        'cyberjoker': ('No sign-in recorded', None, 'app.settings.users.last-signin-none'),
        's6-harness': ('No sign-in recorded', None, 'app.settings.users.last-signin-none')})
    def signin(responses):
        out = tbi.resolve(CHART, RA, dict(base, **responses), {})
        doc = tbi.resolved_widget(CHART, 'Table', RA, out, {}, f'{RA} (sign-in method)')
        return {r[0]['stringValue']: next(c for c in r if c['valueKey'] == 'signin')['stringValue'] for r in doc['spec']['widgetData']['dataSource']}
    for action, want in (('authn.login.ldap', 'LDAP'), ('authn.login.oidc', 'Single sign-on'), ('authn.login.oauth', 'Single sign-on'), ('authn.login.other', 'External identity')):
        r = {'data': [{'username': 'Jane.Doe@example.com', 'ts_ms': ms('2026-11-02T09:30:00Z'), 'action': action}]}
        expect(f, f'a person with only a Grant is labelled from the latest record ({action})', signin({'admin': admin, 'lastSignin': r})['Jane.Doe@example.com'], want)
    expect(f, 'no record: External identity; no read (not an admin, a failed or a missing read): Not known, never a guess', (signin({'admin': admin, 'lastSignin': {'data': []}})['Jane.Doe@example.com'], signin({})['Jane.Doe@example.com']),
           ('External identity', 'Not known'))
    expect(f, 'the query asks for the latest record\'s action', "argMax(LogAttributes['krateo.action'], Timestamp) AS action" in sql, True)
    twice = {'data': rows['data'] + [{'username': 'admin', 'ts_ms': ms('2026-12-12T08:00:00Z')}]}
    expect(f, 'the latest of several rows', cells({'admin': admin, 'lastSignin': twice})['admin']['stringValue'], '2026-12-12T08:00:00Z')
    for label, resp in (('not an admin', {'admin': [{'allowed': False}], 'lastSignin': rows}),
                        ('no admin answer', {'lastSignin': rows}),
                        ('read failed', {'admin': admin, 'lastSignin': 'ERROR'}),
                        ('the stage ran and left NO key and NO error key (snowplow 1.12.98 on an endpoint Secret that is not there)', {'admin': admin}),
                        ('no object came back (pipeline off)', {'admin': admin, 'lastSignin': 'not an object'})):
        cs = cells(resp)
        expect(f, f'{label}: every cell is empty', sorted({c.get('stringValue') for c in cs.values()}), [''])
    expect(f, 'an admin whose trail is empty: none, not blank', sorted({c['stringValue'] for c in cells({'admin': admin, 'lastSignin': {'data': []}}).values()}), ['No sign-in recorded'])
    return f


def check_user_account_and_forms():
    """The pages behind Change group and Reset password: the account RA keeps the one person asked for (their current group
    and the Secret their User CR names, never a guess), the group form offers the add-user form's own options and routes
    admins to its own confirmation, and the password form writes the Secret the CR points at."""
    f = []
    out = tbi.resolve(CHART, 'settings-user-account', {'basicUsers': USERS}, {'username': 'cyberjoker'})
    expect(f, 'account', {k: v for k, v in out.items() if k not in ('state', 'titleKey', 'dialogKey', 'cardKey', 'accountState', 'submitDisabled', 'notices')}, {'username': 'cyberjoker', 'found': True, 'displayName': 'cyberjoker', 'group': 'devs', 'otherGroups': [],
                               'secretName': 'cyberjoker-password', 'secretKey': 'password'})
    many = {'items': [user('multi', ['tenants', 'devs'])]}
    out = tbi.resolve(CHART, 'settings-user-account', {'basicUsers': many}, {'username': 'multi'})
    expect(f, 'a group the form does not offer is carried, not dropped', (out['group'], out['otherGroups']), ('devs', ['tenants']))
    out = tbi.resolve(CHART, 'settings-user-account', {'basicUsers': USERS}, {'username': 'nobody'})
    expect(f, 'an unknown person is not found', out['found'], False)
    # THE ACCOUNT NOT READ IS NOT "NO GROUP": the forms open with Save off and nothing preselected, and say why. Saving the group
    # writes the groups array whole, so "none" with no other groups would drop the person's real groups.
    ok = tbi.resolve(CHART, 'settings-user-account', {'basicUsers': USERS}, {'username': 'cyberjoker'})
    read = lambda acct, form: tbi.resolved_widget(CHART, 'Form', form, acct, {'username': 'cyberjoker'}, form)['spec']['widgetData']
    for form in ('settings-user-group', 'settings-user-password'):
        w = read(ok, form)
        expect(f, f'CONTROL {form}: the account is read, so Save is not switched off and there is no notice', (ok['accountState'], w.get('submitDisabled'), w.get('notices')), ('ok', False, []))
    expect(f, 'CONTROL: the account is read, the group is preselected', read(ok, 'settings-user-group')['initialValues'], {'username': 'cyberjoker', 'otherGroups': [], 'group': 'devs'})
    for label, ins, state, key in (('the Users read was refused', {'basicUsers': 'ERROR'}, 'unread', 'app.shared.edit.values-unread'),
                                   ('the Users read timed out', {'basicUsers': 'ERROR:context deadline exceeded'}, 'unread', 'app.shared.edit.values-unread'),
                                   ('the stage left nothing', {}, 'unread', 'app.shared.edit.values-unread'),
                                   ('the Users were read and the person is not in them', {'basicUsers': {'items': [user('someone-else', ['devs'])]}}, 'missing', 'app.settings.user-created.missing')):
        acct = tbi.resolve(CHART, 'settings-user-account', ins, {'username': 'cyberjoker'})
        expect(f, f'{label}: the state', acct['accountState'], state)
        for form in ('settings-user-group', 'settings-user-password'):
            w = read(acct, form)
            expect(f, f'{label}, {form}: Save is off and the notice names its reason by key', (w['submitDisabled'], [n['titleKey'] for n in w['notices']]), (True, [key]))
        expect(f, f'{label}: no group is preselected and no group is claimed', ('group' in read(acct, 'settings-user-group')['initialValues'], acct['otherGroups']), (False, []))
    create = CHART.get('Form', 'settings-user-create')['spec']['widgetData']
    group = CHART.get('Form', 'settings-user-group')['spec']['widgetData']
    expect(f, 'group options are the add-user form\'s', group['schema']['properties']['group']['enum'], create['schema']['properties']['group']['enum'])
    expect(f, 'group form selector', group['submitActionSelector'], create['submitActionSelector'])
    expect(f, 'group form words (labels) are the add-user form\'s', group['optionLabels'], create['optionLabels'])
    # the Change group form says what the admins group means from the cluster, exactly as the Add user form does
    for st, bnd in (('bound', {'items': CRB_BOUND}), ('notBound', {'items': CRB_OTHER}), ('unread', None)):
        ins = {'basicUsers': USERS}
        if bnd is not None:
            ins['bindings'] = bnd
        acct = tbi.resolve(CHART, 'settings-user-account', ins, {'username': 'cyberjoker'})
        gw = tbi.resolved_widget(CHART, 'Form', 'settings-user-group', acct, {'username': 'cyberjoker'}, 'settings-user-group')['spec']['widgetData']
        cm = {a['id']: a for a in gw['actions']['rest']}['submit-admin']['confirmation']
        expect(f, f'group form ({st}): the words follow the cluster, claiming cluster-admin only when bound',
               (acct['state'], 'cluster-admin' in cm['message'], gw['schema']['properties']['group']['descriptionKey'], cm['messageKey']),
               (st, st == 'bound', 'app.settings.user-fields.group-description',
                {'bound': 'app.settings.user-group.admin-confirm-message', 'notBound': 'app.settings.user-group.admin-confirm-message-scoped', 'unread': 'app.settings.user-group.admin-confirm-message-unknown'}[st]))
    expect(f, 'the admins confirmation has no alert box; the reassurance is a plain sentence of the message', ('alert' in {a['id']: a for a in group['actions']['rest']}['submit-admin']['confirmation'], 'take the access back later' in {a['id']: a for a in group['actions']['rest']}['submit-admin']['confirmation']['message']), (False, True))
    acts = {a['id']: a for a in group['actions']['rest']}
    expect(f, 'both group submits patch the same ops', acts['submit']['ops'], acts['submit-admin']['ops'])
    for a in acts.values():
        if 'confirmation' not in a:
            f.append(f'{a["id"]} carries no confirmation')
    pw = CHART.get('Form', 'settings-user-password')['spec']['widgetData']
    p = pw['schema']['properties']['password']
    expect(f, 'password is masked', (p.get('format'), p.get('writeOnly')), ('password', True))
    expect(f, 'the reset form offers Generate and a confirm field, like Add user: a typing error must not lock the person out', [x for x in pw.get('fieldInputs', []) if x['name'] == 'password'], [{'name': 'password', 'generate': True, 'confirm': True}])
    if 'confirmation' not in pw['actions']['rest'][0]:
        f.append('reset password carries no confirmation')
    return f


def widget_doc(kind, name, out, extras=None):
    return tbi.resolved_widget(CHART, kind, name, out, extras or {}, name)


def check_unread_lists_are_said():
    """SET-3: a read the RESTAction could not make is said in one line above the Users table (the slot is empty when both
    reads worked), and an account with a User CR but no group and no grant is flagged, in its Sign-in cell, as one that can only sign in."""
    f = []
    cases = [('both read', {'basicUsers': USERS, 'grantBindings': GRANTS}, [], None),
             ('accounts denied', {'basicUsers': 'ERROR', 'grantBindings': GRANTS}, ['settings-users-unread'], 'app.settings.users.unread-accounts'),
             ('grants denied', {'basicUsers': USERS, 'grantBindings': 'ERROR'}, ['settings-users-unread'], 'app.settings.users.unread-grants'),
             ('both denied', {'basicUsers': 'ERROR', 'grantBindings': 'ERROR'}, ['settings-users-unread'], 'app.settings.users.unread-both')]
    for label, resp, want_items, want_key in cases:
        out = tbi.resolve(CHART, RA, resp, {})
        slot = widget_doc('Flex', 'settings-users-unread-slot', out)
        expect(f, f'{label}: slot items', [i['resourceRefId'] for i in slot['spec']['widgetData']['items']], want_items)
        if want_key:
            para = widget_doc('Paragraph', 'settings-users-unread', out)
            expect(f, f'{label}: line', para['spec']['widgetData']['textKey'], want_key)
    out = tbi.resolve(CHART, RA, {'basicUsers': USERS, 'grantBindings': GRANTS}, {})
    doc = widget_doc('Table', RA, out)
    cells = {row[0]['stringValue'] if row[0]['valueKey'] == 'user' else None: {c['valueKey']: c for c in row} for row in doc['spec']['widgetData']['dataSource']}
    flagged = [u for u, c in cells.items() if c['signin'].get('stringValue') == 'Can only sign in']
    expect(f, 'accounts flagged as can-only-sign-in', flagged, ['s6-harness'])
    return f


def grant_responses(role):
    """The two raw reads access-grants makes, for one managed grant of user x in team-a whose Role is `role`."""
    binding = {'metadata': {'name': role['name'], 'namespace': 'team-a', 'labels': {'krateo.io/subject': 'x'}},
               'roleRef': {'kind': 'Role', 'name': role['name']}, 'subjects': [{'kind': 'User', 'name': 'x'}]}
    raw_role = {'metadata': {'name': role['name'], 'namespace': 'team-a'}, 'rules': role['rules']}
    return {'bindings': {'items': [binding]}, 'roles': {'items': [raw_role]}}


def grant_row(out):
    """The one row of the grants table: its cells by name."""
    rows = widget_doc('Table', 'access-grants', out, {'username': 'x', 'ns': 'team-a'})['spec']['widgetData']['dataSource']
    return {c['valueKey']: c.get('stringValue') for c in rows[0]}


def check_revoke_names_who_where_and_what():
    """Every grant row has Change and Revoke. Revoking is confirmed in words that name the person, the namespace and what they
    lose (the grant's own rules, from the clicked row), and that it is recorded; the writes name the row's own objects."""
    f = []
    role = {'name': 'krateo-access-x-team-a', 'namespace': 'team-a', 'rules': [{'apiGroups': ['composition.krateo.io'], 'resources': ['*'], 'verbs': ['get', 'list']}]}
    page = {'username': 'x', 'ns': 'another'}
    out = tbi.resolve(CHART, 'access-grants', grant_responses(role), page)
    table = CHART.get('Table', 'access-grants')['spec']['widgetData']
    expect(f, 'the two actions of a row', [(a['actionId'], a['disabledWhenKey'], bool(a.get('disabledReasonKey'))) for a in table['rowActions']], [('change', 'cannotChange', True), ('revoke', 'cannotRevoke', True)])
    expect(f, 'Change opens the form of the row\'s namespace', table['actions']['navigate'][0]['path'], '/settings/access/${pageUserPath}/change?ns=${namespace}&grant=${bindingPath}')
    action = table['actions']['rest'][0]
    conf = action['confirmation']
    expect(f, 'the dialog is keyed, and takes its words from the row', (conf['titleKey'], conf['messageKey'], conf['okLabelKey'], conf['titleParams'], conf['messageParams']),
           ('app.settings.access-revoke.confirm-title-subject', 'app.settings.access-revoke.confirm-message-subject', 'app.settings.access-revoke.confirm-ok', {'subjectKind': '${subjectKind}', 'name': '${subjectName}', 'namespace': '${namespace}'},
            {'subjectKind': '${subjectKind}', 'name': '${subjectName}', 'namespace': '${namespace}', 'known': '${rightsKnown}', 'rights': '${rights}', 'role': '${roleAfter}'}))
    expect(f, 'the audit trail is named', 'recorded in the audit trail' in conf['message'], True)
    expect(f, 'the binding goes first, then the role, each by the name in the row', [(o['resourceRefId'], o['payloadToOverride'][0]['value']) for o in action['ops']],
           [('delete-grant-binding', '${ .json.bindingName }'), ('delete-grant-role', '${ .json.roleName }')])
    row = grant_row(out)
    expect(f, 'the row, whatever namespace the page is on', {k: row[k] for k in ('namespace', 'pageUser', 'bindingName', 'roleName', 'roleShared', 'rights', 'rightsKnown', 'cannotChange', 'cannotRevoke')},
           {'namespace': 'team-a', 'pageUser': 'x', 'bindingName': role['name'], 'roleName': role['name'], 'roleShared': 'false', 'rights': 'get/list on * (composition.krateo.io)', 'rightsKnown': 'yes', 'cannotChange': 'false', 'cannotRevoke': 'false'})
    expect(f, 'a role without rules: the message has its other arm', grant_row(tbi.resolve(CHART, 'access-grants', grant_responses({**role, 'rules': []}), page))['rightsKnown'], 'no')
    two = grant_responses(role)
    two['bindings']['items'].append({**two['bindings']['items'][0], 'metadata': {'name': 'other', 'namespace': 'team-a', 'labels': {'krateo.io/subject': 'y'}}})
    expect(f, 'a role another binding still uses is kept', grant_row(tbi.resolve(CHART, 'access-grants', two, page))['roleShared'], 'true')
    no = lambda resource, verb: [{'verb': verb, 'group': 'rbac.authorization.k8s.io', 'resource': resource, 'namespace': 'team-a', 'name': role['name'], 'allowed': False}]  # noqa: E731
    for label, extra, want in (('may not patch the role', {'rowPatchRole': no('roles', 'patch')}, ('true', 'false')), ('may not delete the binding', {'rowDeleteBinding': no('rolebindings', 'delete')}, ('false', 'true')),
                               ('may not delete the role', {'rowDeleteRole': no('roles', 'delete')}, ('false', 'true')), ('no answer is not a no', {'rowPatchRole': None, 'rowDeleteBinding': None, 'rowDeleteRole': None}, ('false', 'false'))):
        got = grant_row(tbi.resolve(CHART, 'access-grants', {**grant_responses(role), **extra}, page))
        expect(f, label, (got['cannotChange'], got['cannotRevoke']), want)
    return f


def check_access_page_is_navigable():
    """SET-3: the Access page has a way back to Users, a title that names the person, the capability preview in keyed plain
    words, a Change action for the grant in the active namespace, and a page that patches that grant's Role."""
    f = []
    stack = CHART.get('Flex', 'access-detail-title-stack')['spec']['widgetData']['items']
    expect(f, 'title stack', [i['resourceRefId'] for i in stack][:2], ['access-back', 'access-detail-title'])
    back = CHART.get('Markdown', 'access-back')['spec']['widgetData']
    if '](/settings)' not in back['markdown'] or not back.get('markdownKey'):
        f.append('the back link does not go to /settings or is not keyed')
    prev = tbi.resolve(CHART, 'access-preview', {'userinfo': USERS, **{f'sar_{k}': {'status': {'allowed': True}} for k in (
        'viewCompositions', 'createCompositions', 'deleteCompositions', 'viewBlueprints', 'installBlueprints', 'viewSecrets', 'viewEvents',
        'registerClusters', 'viewRbac', 'grantAccess')}}, {'username': 'cyberjoker', 'ns': 'team-a'})
    expect(f, 'preview names the person', prev['displayName'], 'cyberjoker')
    keys = [r['capabilityKey'] for r in prev['rows']]
    expect(f, 'every capability is keyed', [k for k in keys if not k.startswith('app.settings.preview.cap-')], [])
    title = widget_doc('Paragraph', 'access-detail-title', prev, {'username': 'cyberjoker'})['spec']['widgetData']
    expect(f, 'title', (title['textKey'], title['textParams']), ('app.settings.access.title', {'user': 'cyberjoker'}))
    expect(f, 'the title stack names the kind of account under the name', [i['resourceRefId'] for i in stack][:3], ['access-back', 'access-detail-title', 'access-account-kind'])
    sars = {f'sar_{k}': {'status': {'allowed': True}} for k in (
        'viewCompositions', 'createCompositions', 'deleteCompositions', 'viewBlueprints', 'installBlueprints', 'viewSecrets', 'viewEvents',
        'registerClusters', 'viewRbac', 'grantAccess')}
    # The RESTAction's own fold: a refused read of the local accounts is "unread", a served one is not.
    expect(f, 'a refused read of the local accounts is carried as unread, a served one is not',
           (tbi.resolve(CHART, 'access-preview', {'userinfo': 'ERROR', **sars}, {'username': 'x'})['userinfoUnread'], tbi.resolve(CHART, 'access-preview', {'userinfo': USERS, **sars}, {'username': 'x'})['userinfoUnread']), (True, False))
    for label, fold, want in (
            ('a local account in a group', {'strategy': 'basic', 'groups': ['devs'], 'userinfoUnread': False}, ('app.settings.access.kind-local-groups', {'groups': 'devs'})),
            ('a local account in no group', {'strategy': 'basic', 'groups': [], 'userinfoUnread': False}, ('app.settings.access.kind-local', {'groups': ''})),
            ('someone who is not a local account', {'strategy': 'unknown', 'groups': [], 'userinfoUnread': False}, ('app.settings.access.kind-sso', {'groups': ''})),
            ('the local accounts could not be read', {'strategy': 'unknown', 'groups': [], 'userinfoUnread': True}, ('app.settings.access.kind-unread', {'groups': ''}))):
        kind = widget_doc('Paragraph', 'access-account-kind', fold, {'username': 'cyberjoker'})['spec']['widgetData']
        expect(f, f'kind of account: {label}', (kind['textKey'], kind['textParams']), want)
    role = {'name': 'krateo-access-x-team-a', 'namespace': 'team-a', 'rules': [{'apiGroups': ['composition.krateo.io'], 'resources': ['*'], 'verbs': []}]}
    for verbs, want in ((['get', 'list', 'watch'], 'viewer'), (['get', 'list', 'watch', 'create', 'update', 'patch'], 'operator'), (['*'], 'editor'), (['get', 'delete'], 'custom')):
        role['rules'][0]['verbs'] = verbs
        resp = grant_responses(role)
        out = tbi.resolve(CHART, 'access-grants', resp, {'username': 'x', 'ns': 'team-a'})
        expect(f, f'preset of {verbs}', out['currentPreset'], want)
    form = CHART.get('Form', 'access-change')['spec']['widgetData']
    op = form['actions']['rest'][0]
    expect(f, 'change patches the Role', (op['resourceRefId'], [t['template']['verb'] for t in CHART.get('Form', 'access-change')['spec']['resourcesRefsTemplate']]), ('patch-role', ['PATCH']))
    if 'confirmation' not in op:
        f.append('Change carries no confirmation')
    return f


CRB_BOUND = [{'metadata': {'name': 'x'}, 'roleRef': {'kind': 'ClusterRole', 'name': 'cluster-admin'}, 'subjects': [{'kind': 'User', 'name': 'admin'}, {'kind': 'Group', 'name': 'admins'}]}]
CRB_OTHER = [{'metadata': {'name': 'a'}, 'roleRef': {'kind': 'ClusterRole', 'name': 'view'}, 'subjects': [{'kind': 'Group', 'name': 'admins'}]},
             {'metadata': {'name': 'b'}, 'roleRef': {'kind': 'ClusterRole', 'name': 'cluster-admin'}, 'subjects': [{'kind': 'Group', 'name': 'devs'}, {'kind': 'User', 'name': 'admins'}]},
             {'metadata': {'name': 'c'}, 'roleRef': {'kind': 'Role', 'name': 'cluster-admin'}, 'subjects': [{'kind': 'Group', 'name': 'admins'}]}]
ADMINS_RA = 'settings-admins-binding'


def bindings_of(items):
    return tbi.resolve(CHART, ADMINS_RA, {'bindings': {'items': items}}, {})


def form_for(out):
    return tbi.resolved_widget(CHART, 'Form', 'settings-user-create', out, {}, 'settings-user-create (admins binding)')


def check_admins_words_follow_the_cluster():
    """What the admins group means is READ from the cluster: bound to ClusterRole cluster-admin (today's words), not bound (what the
    platform grants it: the page says only that it is not full administrator, never what it can read) or could not be read
    (neutral). The dialog, the Group help and the option label all follow; the decision is on roleRef and a Group subject, not on a name."""
    f = []
    unread = tbi.resolve(CHART, ADMINS_RA, {'bindingsError': {'code': 403}}, {})
    odd = tbi.resolve(CHART, ADMINS_RA, {'bindings': {'items': 'nope'}}, {})
    cases = (('bound', bindings_of(CRB_BOUND)), ('notBound', bindings_of(CRB_OTHER)), ('notBound', bindings_of([])), ('unread', unread), ('unread', odd))
    expect(f, 'the state from the bindings: bound; not bound (wrong role, wrong subject, a Role); empty list; denied; odd shape', [c[1]['state'] for c in cases],
           ['bound', 'notBound', 'notBound', 'unread', 'unread'])
    want = {
        'bound': ('Make this person a cluster administrator?', 'The admins group is bound to cluster-admin.', 'Full cluster administrator. Can do everything on the cluster',
                  'app.settings.user-create.admin-confirm-title', 'app.settings.user-create.admin-confirm-body', 'app.settings.user-fields.group-card-admins-description'),
        'notBound': ('Make this person an administrator?', 'On this platform the admins group isn’t full administrator. Its members get only the rights the platform gives that group.',
                     'Not full administrator on this platform', 'app.settings.user-create.admin-confirm-title-platform', 'app.settings.user-create.admin-confirm-body-scoped',
                     'app.settings.user-fields.group-option-admins-description-scoped'),
        'unread': ('Make this person an administrator?', 'We couldn’t check how far it reaches', 'Administrator access. How far it reaches could not be checked', 'app.settings.user-create.admin-confirm-title-platform',
                   'app.settings.user-create.admin-confirm-body-unknown', 'app.settings.user-fields.group-option-admins-description-unknown')}
    for state, out in (cases[0], cases[1], cases[3]):
        w = form_for(out)['spec']['widgetData']
        c = {a['id']: a for a in w['actions']['rest']}['submit-admin']['confirmation']
        opt = {o['name']: o['options'] for o in w['optionLabels']}['group'][2]
        g = w['schema']['properties']['group']
        t, m, o, tk, mk, ok = want[state]
        expect(f, f'{state}: the dialog title, message and keys', (c['title'], m in c['message'], c['titleKey'], c['messageKey']), (t, True, tk, mk))
        expect(f, f'{state}: the reassurance is a plain sentence of the message, no alert box', ('alert' in c, 'take the access back later' in c['message']), (False, True))
        expect(f, f'{state}: the admins card keeps its name and its description follows the answer', (opt['label'], opt['description'].startswith(o), opt['descriptionKey']), ('Administrator', True, ok))
        expect(f, f'{state}: the Group help is one sentence and no more; the cards say the rest', (g['descriptionKey'], g['description']), ('app.settings.user-fields.group-description', 'Groups decide what this person can do.'))
        expect(f, f'{state}: the English says nothing the state does not', ('cluster-admin' in c['message'], opt['description'].startswith('Full cluster administrator')), (state == 'bound', state == 'bound'))
    return f


# The retired panel: its Card, its Table and the RESTAction both were named after.
RETIRED = ('settings-audit-log-card', 'audit-log', 'settings-audit-log')
LINK = 'settings-audit-trail-link'
# SET-6: the one-record reads behind the Theme and Language cards' "Last changed by" line (restaction.settings-audit.yaml).
LAST_CHANGED = ('settings-brand-audit', 'settings-language-audit', 'settings-theme-audit')


def check_audit_trail_is_on_audit_page():
    import json
    import re
    f = []
    page = CHART.get('Flex', 'page-settings')
    settings_ns = page['metadata']['namespace']
    mine = [d for d in CHART.docs if (d.get('metadata') or {}).get('namespace') == settings_ns]
    # Every object the settings chart renders, whole — names, refs, apiRefs, RESTAction paths, RBAC.
    expect(f, 'settings objects that read AuditRecords or name the retired panel',
           sorted(f"{d['kind']}/{d['metadata']['name']}" for d in mine
                  if 'auditrecords' in json.dumps(d) or 'audit.krateo.io' in json.dumps(d)
                  or any(f'"{n}"' in json.dumps(d) for n in RETIRED)),
           # Form/access-grant is an allowed name: its operator and editor presets GRANT `get` and `list` on auditrecords (the dashboard's Recent
           # changes for a person who owns compositions reads the audit trail of their namespaces). It grants a read to someone else; it reads nothing.
           # The two settings-*-audit RESTActions are the other allowed names (SET-6): each reads ONE record, the latest write to the Theme or to the
           # language ConfigMap, for the card's "Last changed by" line. The trail itself, the list of records, stays on /audit: the retired panel
           # was a table of them, and the check below holds each of these two to a single record.
           ['Form/access-grant'] + [f'RESTAction/{n}' for n in LAST_CHANGED])
    # A "Last changed by" read is one record, never a list: its only ClickHouse query ends in LIMIT 1, and no Settings table, list or card
    # other than the two header links reads it. A second query, a larger limit or a table over it would be the retired panel again.
    import urllib.parse
    for name in LAST_CHANGED:
        ra = CHART.get('RESTAction', name)
        queries = [urllib.parse.unquote(st['path']) for st in ra['spec']['api'] if 'endpointRef' in st]
        expect(f, f'{name}: one ClickHouse query, of one record', (len(queries), [bool(re.search(r'LIMIT 1 FORMAT JSON', q)) for q in queries]), (1, [True]))
    readers = sorted(f"{d['kind']}/{d['metadata']['name']}" for d in mine
                     if ((d.get('spec') or {}).get('apiRef') or {}).get('name') in LAST_CHANGED)
    expect(f, 'only the two cards\' header links read them', readers, ['Markdown/settings-brand-audit-link', 'Markdown/settings-language-audit-link', 'Markdown/settings-theme-audit-link'])
    # The page is the header over the tabs; the Users tab is today's content, unchanged: the Users panel,
    # then the audit link.
    expect(f, 'the page stacks the header, then the tabs',
           [i['resourceRefId'] for i in page['spec']['widgetData']['items']], ['settings-page-header', 'settings-tabs'])
    spec = CHART.get('Flex', 'settings-tab-users')['spec']
    expect(f, 'the Users tab is the Users panel alone', [i['resourceRefId'] for i in spec['widgetData']['items']], ['settings-users-card'])
    card = CHART.get('Card', 'settings-users-card')['spec']
    expect(f, 'the audit link is the last line inside the panel, aligned with its content', [i['resourceRefId'] for i in card['widgetData']['items']][-1], LINK)
    ref = {r['id']: r for r in card['resourcesRefs']['items']}.get(LINK) or {}
    expect(f, 'link ref', {k: ref.get(k) for k in ('name', 'namespace', 'resource', 'verb')},
           {'name': LINK, 'namespace': settings_ns, 'resource': 'markdowns', 'verb': 'GET'})
    if 'markdowns' not in card['widgetData']['allowedResources']:
        f.append('the Users panel does not allow markdowns')
    # Looked up without raising, so every other finding above and below still reports.
    try:
        text = tbi.resolved_widget(CHART, 'Markdown', LINK, {}, {}, LINK)['spec']['widgetData']['markdown']
    except LookupError as exc:
        f.append(str(exc))
        text = ''
    expect(f, 'the line links to the changes to users on /audit and nowhere else', re.findall(r'\]\(([^)]*)\)', text), ['/audit?auditKind=users'])
    link = CHART.get('Markdown', LINK)['spec']['widgetData']
    expect(f, 'its message gets the same address', (link['markdownKey'], link['markdownParams']), ('app.settings.users.audit-link', {'url': '/audit?auditKind=users'}))
    # The referent, not just the reference: some page root in the rendered set routes /audit.
    routed = [d['metadata']['name'] for d in CHART.docs if d.get('kind') == 'Flex'
              and ((d['metadata'].get('annotations') or {}).get('krateo.io/nav-path')) == '/audit']
    expect(f, 'page roots routing /audit', routed, ['page-audit'])
    return f


def check_result_page_after_add_user():
    """After a successful Add user the form navigates to /settings/users/created/{username}: a page that reads the User AS THE CALLER (so it
    survives a reload), says only what it can see, shows no password, and says plainly when the caller may not read the User."""
    f = []
    out = tbi.resolve(CHART, 'settings-user-created', {'user': user('new-person')}, {'username': 'new-person'})
    expect(f, 'a readable user is found, by display name', (out['state'], out['name'], out['titleKey']), ('found', 'new-person', 'app.settings.user-created.title-added'))
    named = user('new-person'); named['spec']['displayName'] = 'New Person'
    expect(f, 'with their display name', tbi.resolve(CHART, 'settings-user-created', {'user': named}, {'username': 'new-person'})['name'], 'New Person')
    ra = CHART.get('RESTAction', 'settings-user-created')
    for label, err, want in (('forbidden', {'code': 403, 'reason': 'Forbidden', 'message': 'users is forbidden: SECRET-TEXT'}, 'forbidden'),
                             ('missing', {'code': 404, 'reason': 'NotFound'}, 'missing'), ('anything else', {'code': 500}, 'unread'), ('no code at all', 'oops', 'unread')):
        got = tbi.jq(ra['spec']['filter'], {'username': 'new-person', 'userError': err})
        expect(f, f'{label}: {want}, and the error text never leaves the RESTAction', (got['state'], 'SECRET-TEXT' in str(got)), (want, False))
    keys = {st: tbi.jq(ra['spec']['filter'], {'username': 'new-person', 'userError': e}) for st, e in (('forbidden', {'code': 403}), ('missing', {'code': 404}), ('unread', {'code': 500}))}
    expect(f, 'forbidden, reached by direct address or reload, does not say the user was created: its title is the neutral "could not read", the sentence under it says why',
           {st: (k['titleKey'], k['subtitleKey']) for st, k in keys.items()},
           {'forbidden': ('app.settings.user-created.title-unread', 'app.settings.user-created.forbidden'), 'missing': ('app.settings.user-created.title-missing', 'app.settings.user-created.missing'),
            'unread': ('app.settings.user-created.title-unread', 'app.settings.user-created.unread')})
    made = {st: tbi.jq(ra['spec']['filter'], {'username': 'new-person', 'created': '1', 'userError': e}) for st, e in (('forbidden', {'code': 403}), ('missing', {'code': 404}), ('unread', {'code': 500}))}
    expect(f, 'coming from the form (created=1) a page that cannot read the user says it WAS created, then why it cannot say more',
           {st: (k['titleKey'], k['subtitleKey']) for st, k in made.items()},
           {'forbidden': ('app.settings.user-created.title-forbidden', 'app.settings.user-created.forbidden'), 'missing': ('app.settings.user-created.title-missing', 'app.settings.user-created.missing'),
            'unread': ('app.settings.user-created.title-forbidden', 'app.settings.user-created.unread')})
    expect(f, 'created is only the form\'s own flag: anything but 1 is not it', [tbi.jq(ra['spec']['filter'], {'username': 'a', 'created': c, 'userError': {'code': 403}})['created'] for c in ('1', 'true', '0', '')], [True, False, False, False])
    # Give access: only for someone who may create Roles AND RoleBindings (the access stages), never a button that ends in a refusal
    stages = {st['name']: st['access'] for st in ra['spec']['api'] if 'access' in st}
    expect(f, 'two access stages: create roles and create rolebindings, cluster scope', stages,
           {'mayRole': {'verb': 'create', 'group': 'rbac.authorization.k8s.io', 'resource': 'roles', 'namespace': ''}, 'mayBinding': {'verb': 'create', 'group': 'rbac.authorization.k8s.io', 'resource': 'rolebindings', 'namespace': ''}})
    def grant(r, b):
        d = {'username': 'new-person'}
        if r is not None: d['mayRole'] = [{'verb': 'create', 'resource': 'roles', 'allowed': r}]
        if b is not None: d['mayBinding'] = [{'verb': 'create', 'resource': 'rolebindings', 'allowed': b}]
        o = tbi.jq(ra['spec']['filter'], d)
        w = tbi.resolved_widget(CHART, 'Button', 'settings-user-created-give-access', o, {'username': 'new-person'}, 'give access (rights)')['spec']['widgetData']
        return (w['disabled'], w.get('disabledReasonKey'), w.get('disabledReason'))
    expect(f, 'Give access is on only when both are explicitly allowed; denied says so, a check that did not answer says that',
           [grant(True, True), grant(True, False), grant(False, True), grant(None, True), grant(None, None)],
           [(False, '', ''), (True, 'app.settings.user-created.give-access-denied', 'Giving access needs permission to create roles and role bindings, which you don’t have.'),
            (True, 'app.settings.user-created.give-access-denied', 'Giving access needs permission to create roles and role bindings, which you don’t have.'),
            (True, 'app.settings.user-created.give-access-unchecked', 'We couldn’t check whether you may give access.'), (True, 'app.settings.user-created.give-access-unchecked', 'We couldn’t check whether you may give access.')])
    sub = lambda r, b: tbi.jq(ra['spec']['filter'], {'username': 'n', 'user': user('n'), 'mayRole': [{'allowed': r}], 'mayBinding': [{'allowed': b}]})['subtitleKey']
    expect(f, 'a person who may not give access is told so under the title (the disabled button alone shows its reason only on hover)',
           [sub(True, True), sub(False, True)], ['app.settings.user-created.next-added', 'app.settings.user-created.next-no-rights'])
    subf = lambda m: tbi.jq(ra['spec']['filter'], dict({'username': 'n', 'userError': {'code': 403}}, **m))['subtitleKey']
    expect(f, 'when the page cannot read the user AND the person may not give access, the sentence adds "ask an administrator"; allowed or not checked keeps the plain one',
           [subf({'mayRole': [{'allowed': False}], 'mayBinding': [{'allowed': True}]}), subf({'mayRole': [{'allowed': True}], 'mayBinding': [{'allowed': True}]}), subf({})],
           ['app.settings.user-created.forbidden-ask', 'app.settings.user-created.forbidden', 'app.settings.user-created.forbidden'])
    expect(f, 'a user the list returns under another name is not the one asked for', tbi.jq(ra['spec']['filter'], {'username': 'a', 'user': user('b')})['state'], 'unread')
    path = ra['spec']['api'][0]['path'].strip()[2:-1]   # the jq inside ${ ... }
    expect(f, 'the name goes into the path only if it is a Kubernetes name', [tbi.jq(path, {'username': n}) for n in ('ok-name', 'a/../b', 'X', '')],
           [f'/apis/basic.authn.krateo.io/v1alpha1/namespaces/{NS}/users/{n}' for n in ('ok-name', 'invalid-name', 'invalid-name', 'invalid-name')])
    expect(f, 'nothing here reads a Secret', 'secret' in str(ra['spec']['api']).lower(), False)
    # Redirect only after BOTH writes (Secret, then User): the frontend runs a set in order, stops at the first failure, navigates only when
    # every write applied and says what was already applied: ui/src/hooks/runRestOps.test.ts "stop-on-first-error ... no navigate" and
    # "only when ALL ops applied" (frontend, not testable from a chart); here, both actions are `ops` sets, never a single write.
    form = CHART.get('Form', 'settings-user-create')['spec']['widgetData']['actions']['rest']
    expect(f, 'both create actions are two-write sets, the Secret first', [[o['resourceRefId'] for o in a['ops']] for a in form], [['create-secret', 'create-user']] * 2)
    cases = lambda act, n: [(c.get('status'), c['key']) for c in act['ops'][n].get('errorMessageCases', [])]
    expect(f, 'each create error is said by which write failed and its status, never by the server words (both actions)',
           [(cases(a, 0), cases(a, 1)) for a in form],
           [([('409', 'app.settings.user-create.error-taken'), ('403', 'app.settings.user-create.error-denied'), ('4xx', 'app.settings.user-create.error-password')],
             [('409', 'app.settings.user-create.error-user-taken'), ('403', 'app.settings.user-create.error-user-denied'), ('4xx', 'app.settings.user-create.error-stored')])] * 2)
    # Two attempts, one after the other: the first stops after the Secret (the last case of the second write), and the second then meets that very
    # Secret (409 on the first write). Each message must lead the person out of the other: the first says to delete the Secret BEFORE trying
    # again, and the second explains the 409 may be that halfway attempt and names the same Secret.
    stored = form[0]['ops'][1]['errorMessageCases'][-1]['fallback']
    taken = form[0]['ops'][0]['errorMessageCases'][0]['fallback']
    expect(f, 'the first attempt says to delete the Secret before trying again; the second, meeting it, names it and the halfway attempt',
           (stored.index('Delete the Secret {username}-password') < stored.index('try again'), 'try again' in taken and '{username}-password' in taken and 'stopped halfway' in taken, 'already taken' in taken),
           (True, True, False))
    expect(f, 'both create actions navigate to the result page by the form\'s username', [a.get('onSuccessNavigateTo') for a in form], ['/settings/users/created/${username}?created=1'] * 2)
    page = CHART.get('Flex', 'page-settings-user-created')
    expect(f, 'the page is routed by the username', page['metadata']['annotations']['krateo.io/nav-path'], '/settings/users/created/{username}')
    for state, items, give in (('found', ['settings-user-created-give-access', 'settings-user-created-add-another'], True), ('forbidden', ['settings-user-created-give-access', 'settings-user-created-add-another'], True),
                               ('missing', ['settings-user-created-add-another'], False)):
        o = {'username': 'new-person', 'state': state, 'name': 'New Person', 'titleKey': 'app.settings.user-created.title', 'subtitleKey': 'app.settings.user-created.next'}
        w = tbi.resolved_widget(CHART, 'Flex', 'settings-user-created-actions', o, {'username': 'new-person'}, f'created actions ({state})')['spec']['widgetData']
        expect(f, f'{state}: the actions offered', [i['resourceRefId'] for i in w['items']], items)
        tbi.resolved_widget(CHART, 'PageHeader', 'settings-user-created-header', o, {'username': 'new-person'}, f'created header ({state})')
    b = tbi.resolved_widget(CHART, 'Button', 'settings-user-created-give-access', {'username': 'new-person', 'mayGrant': True, 'grantChecked': True}, {'username': 'new-person'}, 'give access')['spec']['widgetData']
    expect(f, 'Give access is the one primary and goes to the person\'s access page', (b['type'], b['actions']['navigate'][0]['path']), ('primary', '/settings/access/new-person'))
    expect(f, 'Add another is not primary (one primary per page)', CHART.get('Button', 'settings-user-created-add-another')['spec']['widgetData']['type'], 'default')
    return f


def check_columns_have_floors_not_fixed_widths():
    """Fixed pixel widths (320/180/190, 690px together) pushed every column but User out of sight on a phone. A floor
    (`minWidth`), or a measured width (`sizeToContent`), keeps a column readable and lets the others flex."""
    f = []
    cols = CHART.get('Table', 'settings-users')['spec']['widgetData']['columns']
    fixed = [c['valueKey'] for c in cols if 'width' in c]
    if fixed:
        f.append(f'columns with a fixed width, which does not shrink on a phone: {fixed}')
    low = [c['valueKey'] for c in cols if 'minWidth' not in c and not c.get('sizeToContent')]
    if low:
        f.append(f'columns with no floor: {low}')
    total = sum(c.get('minWidth', 0) for c in cols)
    if total > 520:
        f.append(f'the floors add up to {total}px: more than a 390px phone can show beside the first column')
    return f


def check_access_grant_names_the_signin_rule():
    """A role given to a name that has never signed in makes that person's first sign-in refused (authn). The form says so beside the name and
    puts Group first, without changing the released default (User)."""
    f = []
    w = CHART.get('Form', 'access-grant')['spec']['widgetData']
    sch = json.loads(w['stringSchema'])['properties']['subjectKind']
    expect(f, 'Group comes before User; the default is still User', (sch['enum'], sch['default']), (['Group', 'User'], 'User'))
    help_ = [h for h in w.get('fieldHelp', []) if h['name'] == 'subjectName']
    expect(f, 'the name field carries the sign-in sentence, by key, and it says a group is not affected',
           [(h['textKey'], 'signed in at least once' in h['text'], 'A group works at any time' in h['text']) for h in help_],
           [('app.settings.access-grant-fields.subject-name-signin-help', True, True)])
    expect(f, 'CONTROL: no other field carries it', [h['name'] for h in w.get('fieldHelp', [])], ['subjectName'])
    return f


CHECKS = [check_access_grant_names_the_signin_rule, check_columns_have_floors_not_fixed_widths, check_who_is_listed, check_denied_reads_degrade, check_no_secret_is_read, check_note_above_the_table,
          check_username_is_a_dns_label, check_audit_trail_is_on_audit_page, check_admins_group_asks_a_second_confirmation,
          check_user_row_actions, check_user_account_and_forms, check_reset_password_never_leaks, check_disable_and_gates, check_delete_takes_the_grants, check_add_user_local_is_greyed_only_on_a_clear_no, check_result_page_after_add_user,
          check_last_signin,
          check_unread_lists_are_said, check_revoke_names_who_where_and_what, check_access_page_is_navigable, check_admins_words_follow_the_cluster]


def main():
    global CHART
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    CHART = tbi.Chart(tbi.render(args[0]) if args else tbi.render_portal_and_pages())
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
