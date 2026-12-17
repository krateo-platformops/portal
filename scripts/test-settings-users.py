#!/usr/bin/env python3
"""
test-settings-users — Settings > Users, resolved without a Secret.

WHAT IT GUARDS. restaction.settings-users lists the users the cluster knows — basic-strategy User
CRs and the User subjects of portal-managed access grants — instead of the per-user clientconfig
Secrets it used to LIST (lint-ra-secrets.py says why no RESTAction may). Resolved on fixtures shaped
like krateo-057 (admin and cyberjoker User CRs; grants as form.access-grant writes them):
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
import os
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
    return obj


def grant(subject, ns, kind='User'):
    """A RoleBinding as form.access-grant writes it: slug label, RAW subject name."""
    slug = ''.join(c if (c.isascii() and (c.isalnum() or c == '-')) else '-' for c in subject.lower())
    return {'metadata': {'name': f'krateo-access-{slug}-{ns}', 'namespace': ns,
                         'labels': {'krateo.io/managed-by': 'portal-access', 'krateo.io/subject': slug}},
            'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': f'krateo-access-{slug}-{ns}'},
            'subjects': [{'apiGroup': 'rbac.authorization.k8s.io', 'kind': kind, 'name': subject}]}


USERS = {'items': [user('cyberjoker', ['devs']), user('admin', ['admins']), user('s6-harness')]}
GRANTS = {'items': [grant('cyberjoker', 'team-a'), grant('cyberjoker', 'team-b'),
                    grant('Jane.Doe@example.com', 'team-a'), grant('platform-ops', 'team-a', kind='Group')]}


def table(out, label):
    doc = tbi.resolved_widget(CHART, 'Table', RA, out, {}, f'{RA} ({label})')
    return [{c['valueKey']: c.get('stringValue') for c in row} for row in doc['spec']['widgetData']['dataSource']]


def check_who_is_listed():
    f = []
    out = tbi.resolve(CHART, RA, {'basicUsers': USERS, 'grantBindings': GRANTS}, {})
    expect(f, 'personas', out['personas'], [
        {'username': 'Jane.Doe@example.com', 'groups': [], 'grants': 1, 'source': 'Grant'},
        {'username': 'admin', 'groups': ['admins'], 'grants': 0, 'source': 'User CR'},
        {'username': 'cyberjoker', 'groups': ['devs'], 'grants': 2, 'source': 'User CR · Grant'},
        {'username': 's6-harness', 'groups': [], 'grants': 0, 'source': 'User CR'}])
    expect(f, 'table rows', table(out, 'both read'), [
        {'user': 'Jane.Doe@example.com', 'groups': '—', 'grants': '1', 'source': 'Grant'},
        {'user': 'admin', 'groups': 'admins', 'grants': '0', 'source': 'User CR'},
        {'user': 'cyberjoker', 'groups': 'devs', 'grants': '2', 'source': 'User CR · Grant'},
        {'user': 's6-harness', 'groups': '—', 'grants': '0', 'source': 'User CR'}])
    return f


def check_denied_reads_degrade():
    f = []
    cases = [('User CRs denied or absent (OIDC-only)', {'basicUsers': 'ERROR', 'grantBindings': GRANTS},
              [('Jane.Doe@example.com', 'Grant'), ('cyberjoker', 'Grant')]),
             ('grants denied', {'basicUsers': USERS, 'grantBindings': 'ERROR'},
              [('admin', 'User CR'), ('cyberjoker', 'User CR'), ('s6-harness', 'User CR')]),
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
    expect(f, 'columns', cols, ['user', 'groups', 'grants', 'source'])
    return f


NOTE = 'People who sign in through OIDC, LDAP or OAuth appear here once they hold a grant.'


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
    expect(f, 'note sits right above the table',
           items[items.index('settings-users-note') + 1:][:1] if 'settings-users-note' in items else [],
           ['settings-users'])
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
    expect(f, 'every option has a label and a catalog key, none says demo-system', [(o['value'], bool(o['label']), o['labelKey'].startswith('app.settings.user-fields.group-option-') and o['descriptionKey'] == o['labelKey'] + '-description' and bool(o['description']), 'demo' in o['label'] + o['description'] + w['schema']['properties']['group']['description']) for o in ol],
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
    expect(f, 'both write the same things', acts['submit']['ops'], acts['submit-admin']['ops'])
    expect(f, 'and both refs exist', sorted(o['resourceRefId'] for o in acts['submit-admin']['ops']), ['create-secret', 'create-user'])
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
        'bound': ('Make this person a cluster administrator?', 'The admins group is bound to cluster-admin.', 'Full cluster administrator, bound to ClusterRole cluster-admin.',
                  'app.settings.user-create.admin-confirm-title', 'app.settings.user-create.admin-confirm-message', 'app.settings.user-fields.group-option-admins-description', 'app.settings.user-fields.group-description'),
        'notBound': ('Make this person an administrator?', 'On this platform the admins group isn’t full administrator. Its members get only the rights the platform gives that group.',
                     'Not full administrator on this platform', 'app.settings.user-create.admin-confirm-title-platform', 'app.settings.user-create.admin-confirm-message-scoped',
                     'app.settings.user-fields.group-option-admins-description-scoped', 'app.settings.user-fields.group-description-scoped'),
        'unread': ('Make this person an administrator?', 'We couldn’t check how far it reaches', 'Administrator access. How far it reaches could not be checked', 'app.settings.user-create.admin-confirm-title-platform',
                   'app.settings.user-create.admin-confirm-message-unknown', 'app.settings.user-fields.group-option-admins-description-unknown', 'app.settings.user-fields.group-description-unknown')}
    for state, out in (cases[0], cases[1], cases[3]):
        w = form_for(out)['spec']['widgetData']
        c = {a['id']: a for a in w['actions']['rest']}['submit-admin']['confirmation']
        opt = {o['name']: o['options'] for o in w['optionLabels']}['group'][2]
        g = w['schema']['properties']['group']
        t, m, o, tk, mk, ok, hk = want[state]
        expect(f, f'{state}: the dialog title, message and keys', (c['title'], m in c['message'], c['titleKey'], c['messageKey']), (t, True, tk, mk))
        expect(f, f'{state}: the admins card keeps its name and its description follows the answer', (opt['label'], opt['description'].startswith(o), opt['descriptionKey']), ('Administrator (admins)', True, ok))
        expect(f, f'{state}: the Group help follows, and claims cluster-admin only when bound', (g['descriptionKey'], ('cluster-admin' in g['description'])), (hk, state == 'bound'))
        expect(f, f'{state}: the English says nothing the state does not', ('cluster-admin' in c['message'], 'cluster-admin' in opt['description']), (state == 'bound', state == 'bound'))
    return f


# The retired panel: its Card, its Table and the RESTAction both were named after.
RETIRED = ('settings-audit-log-card', 'audit-log', 'settings-audit-log')
LINK = 'settings-audit-trail-link'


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
                  or any(f'"{n}"' in json.dumps(d) for n in RETIRED)), [])
    # The page is the header over the tabs; the Users tab is today's content, unchanged: the Users panel,
    # then the audit link.
    expect(f, 'the page stacks the header, then the tabs',
           [i['resourceRefId'] for i in page['spec']['widgetData']['items']], ['settings-page-header', 'settings-tabs'])
    spec = CHART.get('Flex', 'settings-tab-users')['spec']
    items = [i['resourceRefId'] for i in spec['widgetData']['items']]
    expect(f, 'the Users tab stacks the Users panel, then the audit link', items, ['settings-users-card', LINK])
    ref = {r['id']: r for r in spec['resourcesRefs']['items']}.get(LINK) or {}
    expect(f, 'link ref', {k: ref.get(k) for k in ('name', 'namespace', 'resource', 'verb')},
           {'name': LINK, 'namespace': settings_ns, 'resource': 'markdowns', 'verb': 'GET'})
    if 'markdowns' not in spec['widgetData']['allowedResources']:
        f.append('the Users tab does not allow markdowns')
    # Looked up without raising, so every other finding above and below still reports.
    try:
        text = tbi.resolved_widget(CHART, 'Markdown', LINK, {}, {}, LINK)['spec']['widgetData']['markdown']
    except LookupError as exc:
        f.append(str(exc))
        text = ''
    expect(f, 'the line links to /audit and nowhere else', re.findall(r'\]\(([^)]*)\)', text), ['/audit'])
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
    expect(f, 'a readable user is found, by display name', (out['state'], out['name'], out['titleKey']), ('found', 'new-person', 'app.settings.user-created.title'))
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
           [sub(True, True), sub(False, True)], ['app.settings.user-created.next', 'app.settings.user-created.next-no-rights'])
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
    (`minWidth`) keeps a column readable and lets the others flex."""
    f = []
    cols = CHART.get('Table', 'settings-users')['spec']['widgetData']['columns']
    fixed = [c['valueKey'] for c in cols if 'width' in c]
    if fixed:
        f.append(f'columns with a fixed width, which does not shrink on a phone: {fixed}')
    low = [c['valueKey'] for c in cols if 'minWidth' not in c]
    if low:
        f.append(f'columns with no floor: {low}')
    total = sum(c.get('minWidth', 0) for c in cols)
    if total > 520:
        f.append(f'the floors add up to {total}px: more than a 390px phone can show beside the first column')
    return f


CHECKS = [check_columns_have_floors_not_fixed_widths, check_who_is_listed, check_denied_reads_degrade, check_no_secret_is_read, check_note_above_the_table,
          check_username_is_a_dns_label, check_audit_trail_is_on_audit_page, check_admins_group_asks_a_second_confirmation, check_result_page_after_add_user,
          check_admins_words_follow_the_cluster]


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
