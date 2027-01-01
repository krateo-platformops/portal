#!/usr/bin/env python3
"""
test-access-subject: the name and the label of a grant are valid for every user and group name (helm/settings-page/templates/_access-subject.tpl).

Every expression is the one the charts render, evaluated by snowplow's own jq (the real `sha256`). Objects that are there already are written in this form and in
the earlier one (fixtures/grants-earlier-form.json).
  1. GIVING: for each name the Role, the RoleBinding, the label and the roleRef of the grant form are valid for the apiserver, no two people or groups share a name or a label, and the
     subject and the annotation carry the exact, full name.
  2. SHARING: the same for the share form, one composition and a whole kind; no two different shares have one name; a group of the platform's list keeps every name as it is, and a typed group
     and an entry of the list have one share only when their names are the same.
  3. FINDING: a grant is listed for exactly the person or group its RoleBinding names, whatever name and label it has, also one made on the page of a group. The Users table counts a
     person's grants and not those of a group of that name.
  4. CHANGING: the grant of the row that was clicked is the one that is changed; a page opened without one never takes a group's, nor one of several.
  5. ONE GRANT: who has a grant gets no second one, from whichever page; what stands in the way is named with the one it is for; a role is called left over only when no role binding of the
     namespace points to it; what could not be read stops the write.
  6. BESIDE EXISTING OBJECTS: a new grant or share is written beside every existing one of somebody else, in one go, and no existing object changes hands.
  7. REFUSALS: every sentence says what was written and what was not.
  8. WHOM A SHARE IS FOR: a share is found again only when it is for the same set of names; the lists compare the names of a share with those the platform's list has now, and name them where they differ.
  9. TAKING AWAY: the confirmation names the kind and the name of the row; a role another role binding points to stays; a role binding for several is not changed or revoked from a row.
CONTROLS: each rule is also asked with an input where it has to say no.
Usage: test-access-subject.py. Needs helm and go (snowplow's jq). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import hashlib
import importlib.util
import json
import os
import re
import sys
from urllib.parse import parse_qs, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, fn))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = load('tbi', 'test-builder-install.py')
scale = load('scale', 'test-share-scale.py')
runner = scale.Runner()


def ev(program, value):
    p = program.strip()
    if p.startswith('${') and p.endswith('}'):
        p = p[2:-1]
    out = runner.run(p, value)
    if 'error' in out:
        raise RuntimeError(out['error'])
    return out['outputs'][0] if len(out['outputs']) == 1 else out['outputs']


gp = load('gp', 'test-groups-page.py')
gp.tbi.jq = tbi.jq = lambda program, data, empty_ok=False: ev(program, data)
SETTINGS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'settings-page')))
COMPS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'compositions-page')))
GROUPS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'groups-page'), gp.SERVICE))
BEFORE = json.load(open(os.path.join(HERE, 'fixtures', 'grants-earlier-form.json'), encoding='utf-8'))
fails, checks = [], 0


def expect(what, got, want):
    global checks
    checks += 1
    if got != want:
        fails.append(what)
        print(f'FAIL {what}: got {got!r}, want {want!r}', flush=True)


NS = 'team-a'
LONG = 'a-group-with-a-name-of-exactly-seventy-characters-which-is-a-long-name'
assert len(LONG) == 70
NAMES = ['/a', '/a/b', '/a-b', 'a/b', 'a.b', 'a-b', 'a_b', 'A-B', 'a--b', 'a', '-a', 'a-', LONG, LONG[:-1] + 'f', '/' + LONG, 'group-a', 'group-a-b', 'Équipe été', '研发', '/', 'a-b-12345678', 'ada@example.com', 'devs', 'team/a', 'team-a', 'cn=ops,ou=acme', 'a~b', 'x' * 63, 'x' * 64]
WHO = [(k, n) for k in ('User', 'Group') for n in NAMES]
LABEL = re.compile(r'^[A-Za-z0-9]([A-Za-z0-9_.-]*[A-Za-z0-9])?$')
GRANT = SETTINGS.get('Form', 'access-grant')['spec']['widgetData']['actions']['rest'][0]


def built(op, value):
    out = {}
    for o in op['payloadToOverride']:
        tbi.set_path(out, o['name'], ev(o['value'], value))
    return out


def label_ok(x):
    return len(x) <= 63 and bool(LABEL.match(x))


# ---------------------------------------------------------------- 1. giving
seen_names, seen_labels, pairs = {}, {}, {}
for kind, name in WHO:
    form = {'subjectKind': kind, 'subjectName': name, 'namespace': NS, 'preset': 'viewer'}
    role, binding = (built(op, {'json': form}) for op in GRANT['ops'])
    who = f'{kind} {name[:20]}'
    m = role['metadata']
    expect(f'{who}: the label is valid', label_ok(m['labels']['krateo.io/subject']), True)
    expect(f'{who}: the name is valid and has at most 63 characters', label_ok(m['name']) and m['name'] == m['name'].lower(), True)
    expect(f'{who}: Role and RoleBinding carry the same name, labels and annotations', binding['metadata'], m)
    expect(f'{who}: the RoleBinding points at that Role', binding['roleRef'], {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': m['name']})
    expect(f'{who}: the subject is the exact name', binding['subjects'], [{'apiGroup': 'rbac.authorization.k8s.io', 'kind': kind, 'name': name}])
    expect(f'{who}: the full name stands in the annotations', m.get('annotations'), {'krateo.io/subject-kind': kind, 'krateo.io/subject-name': name})
    seen_names.setdefault(m['name'], []).append((kind, name))
    seen_labels.setdefault(m['labels']['krateo.io/subject'], []).append((kind, name))
    pairs[(kind, name)] = (role, binding)
expect('no two people or groups share a name', [v for v in seen_names.values() if len(v) > 1], [])
expect('no two people or groups share a label', [v for v in seen_labels.values() if len(v) > 1], [])
expect('a name says what it is, for a person or a group, and a readable part', [re.sub('[0-9a-f]{16}$', '<digits>', pairs[w][0]['metadata']['name']) for w in (('User', 'a-b'), ('Group', '/a/b'), ('User', '研发'))],
       ['krateo-grant-user-a-b-<digits>', 'krateo-grant-group-a-b-<digits>', 'krateo-grant-user-<digits>'])
expect('a plain group name has "group-" before it', pairs[('Group', 'a-b')][0]['metadata']['labels']['krateo.io/subject'], 'group-a-b')
digits = hashlib.sha256(b'["Group","/a/b"]').hexdigest()[:8]
expect('any other name ends in the digits of the whole name', pairs[('Group', '/a/b')][0]['metadata']['labels']['krateo.io/subject'], 'group-a-b-' + digits)
expect('the name is the same in every namespace', len({built(GRANT['ops'][0], {'json': {'subjectKind': 'User', 'subjectName': 'ada', 'namespace': ns, 'preset': 'viewer'}})['metadata']['name'] for ns in ('n', 'n' * 63)}), 1)
old = lambda n: re.sub('[^a-z0-9-]', '-', n.lower())  # noqa: E731  a name made by replacing characters only
expect('CONTROL: names made by replacing characters only are refused or shared', (label_ok(old('/a')), label_ok(old(LONG)), old('a.b') == old('a-b')), (False, False, True))

# ---------------------------------------------------------------- 2. sharing
GROUP = 'composition.krateo.io'
VALUE = f'{GROUP}/v1|Widget|widgets|{NS}|alpha|uid-a'
READ = {'fresh': {'status': {'items': []}}, 'live': []}
share_ops = SETTINGS.get('Form', 'access-share')['spec']['widgetData']['actions']['rest'][0]['ops']
for scope, extra in (('chosen', {'compositions': VALUE}), ('kind', {'kind': f'{GROUP}/v1|Widget|widgets|{NS}'})):
    ops = [o for o in share_ops if ev(o['when'], {'json': {'scope': scope}})]
    names, labels = {}, {}
    for kind, name in WHO:
        role, binding = (built(op, {'json': {'subjectKind': kind, 'subjectName': name, 'scope': scope, 'rights': 'open', 'kindRights': 'open', **extra}, 'read': READ}) for op in ops)
        m = role['metadata']
        who = f'share {scope}, {kind} {name[:20]}'
        expect(f'{who}: valid label, the pair fits together', (label_ok(m['labels']['krateo.io/subject']), binding['metadata']['name'], binding['roleRef']['name']), (True, m['name'], m['name']))
        expect(f'{who}: the full name', (m['annotations']['krateo.io/subject-name'], binding['subjects'][0]['name'], binding['subjects'][0]['kind']), (name, name, kind))
        names.setdefault(m['name'], []).append(name)
        labels.setdefault(m['labels']['krateo.io/subject'], []).append(name)
    expect(f'share {scope}: no two share a name or a label', [v for d in (names, labels) for v in d.values() if len(v) > 1], [])
# two parts never run into each other: (composition, person or group)
def share(kind, name, composition, plural='widgets', scope='chosen', ns=NS, source=None, group=None):
    """The Role and the RoleBinding of a share, as the form writes them (`source`: the writes of another version)."""
    token = f'{GROUP}/v1|Widget|{plural}|{ns}'
    form = {'subjectKind': kind, 'subjectName': name, 'scope': scope, 'rights': 'open', 'kindRights': 'open', **({'compositions': f'{token}|{composition}|uid-{composition}'} if scope == 'chosen' else {'kind': token}), **({'group': group} if group else {})}
    every = source or share_ops
    return tuple(built(op, {'json': form, 'read': READ}) for op in every if ev(op['when'], {'json': {'scope': scope}}))


near = [('User', 'a-b', 'app'), ('User', 'b', 'app-a'), ('Group', 'x', 'app'), ('User', 'x', 'app-group'), ('User', 'group-x', 'app'), ('User', 'app-x', 'kind')]
expect('shares whose parts read alike have names of their own', len({share(*n)[0]['metadata']['name'] for n in near}), len(near))
expect('a share of the whole kind and one of a composition called like it do too', share('User', 'x', '', scope='kind')[0]['metadata']['name'] != share('User', 'x', 'kind')[0]['metadata']['name'], True)
expect('CONTROL: the check finds names that are shared: in the earlier form there are some', len({share(*n, source=BEFORE['share'])[0]['metadata']['name'] for n in near}) < len(near), True)


def window(**more):
    """What the composition's window is served with."""
    return tbi.resolve(COMPS, 'composition-share', {'crds': {'items': []}, 'versions': {'versions': [{'version': 'v1'}]}, 'kinds': {'groupVersion': f'{GROUP}/v1', 'resources': [{'name': 'widgets', 'kind': 'Widget'}]},
                                                    'allCompositions': {'items': [{'apiVersion': f'{GROUP}/v1', 'kind': 'Widget', 'metadata': {'name': 'alpha', 'namespace': NS, 'uid': 'uid-a'}}]}, **more},
                       {'name': 'alpha', 'namespace': NS, 'kind': 'Widget', 'apiVersion': f'{GROUP}/v1'})


PLATFORM = [{'id': 'Ops Team', 'label': 'Operators', 'names': ['/ops', '/ops/night']}, {'id': 'ldap', 'label': 'From the directory', 'names': ['cn=ops,ou=acme', 'cn=dev,ou=acme']},
            {'id': 'a~b', 'label': 'With ~ and , in it', 'names': ['a~b']}, {'id': 'x,y', 'label': 'One', 'names': ['x,y']}]
served = json.loads(tbi.jq(COMPS.expression('Form', 'composition-share', 'stringSchema'), window(groupsCm={'data': {'groups': json.dumps(PLATFORM)}})))
OPTIONS = (served.get('properties', {}).get('group') or {}).get('enum') or []
expect('every group of the platform is offered', len(OPTIONS), len(PLATFORM))
for option, want in zip(OPTIONS, PLATFORM):
    role, b = share('Group', '', 'alpha', group=option)
    expect(f'the group {want["id"]} of the platform: a valid label, its names as subjects, each whole', (label_ok(b['metadata']['labels']['krateo.io/subject']), [x['name'] for x in b['subjects']]), (True, want['names']))
    expect(f'the group {want["id"]} of the platform: the names stand in the annotation as a list', json.loads(role['metadata']['annotations']['krateo.io/subject-names']), want['names'])
b = share('Group', '', 'alpha', group='ldap~cn=ops,ou=acme~From the directory', source=BEFORE['share'])[1]
expect('CONTROL: the check compares whole names: in the earlier form the subjects are others', 'cn=ops,ou=acme' in [x['name'] for x in b['subjects']], False)

# ---------------------------------------------------------------- 3. finding
OLD_LABELLED = [('User', 'a.b'), ('User', 'a-b'), ('Group', 'a-b'), ('User', 'ada@example.com')]


def stored(kind, name, label=None, obj_name=None, preset='viewer', ns=NS):
    """A grant as the apiserver holds it: as the form writes it, or with a name and a label of another rule."""
    role, binding = (built(op, {'json': {'subjectKind': kind, 'subjectName': name, 'namespace': ns, 'preset': preset}}) for op in GRANT['ops'])
    if label is not None:
        for o in (role, binding):
            o['metadata']['name'] = obj_name
            o['metadata']['labels']['krateo.io/subject'] = label
            o['metadata'].pop('annotations', None)
        binding['roleRef']['name'] = obj_name
    return role, binding


def before(kind, name, preset='viewer', ns=NS):
    """The same grant in the earlier form."""
    return tuple(built(op, {'json': {'subjectKind': kind, 'subjectName': name, 'namespace': ns, 'preset': preset}}) for op in BEFORE['grant'])


def by_group_page(name, preset='viewer', gid='ida111111', ns=NS, earlier=False):
    """A grant made on the page of a group: in this form or in the earlier one."""
    if earlier:
        n = ev(BEFORE['groupName'], {'id': gid, 'name': name})
        meta = {'labels': {'krateo.io/managed-by': 'portal-access', 'krateo.io/subject-kind': 'Group'}}
        role = {'metadata': {**meta, 'name': f'{n}-{preset}', 'namespace': ns}, 'rules': stored('Group', name, preset=preset)[0]['rules']}
        return role, {'metadata': {**meta, 'name': n, 'namespace': ns}, 'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': f'{n}-{preset}'}, 'subjects': [{'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Group', 'name': name}]}
    out = group_form(name, gid)
    made = []
    for op in (out['ops'][0], out['ops'][-1]):
        o = json.loads(json.dumps(op['payload']))
        for v in op['payloadToOverride']:
            tbi.set_path(o, v['name'], ev(v['value'], {'json': {'targetNamespace': ns, 'preset': preset}}))
        made.append(o)
    return tuple(made)


def group_form(name, gid='ida111111'):
    """The form "Give access" of that group's page, as it is served."""
    out = gp.detail(GROUPS, gid=gid, group=dict(gp.full_group(), id=gid, name=name))[0]
    return tbi.resolved_widget(GROUPS, 'Form', 'group-give-access', out, {'id': gid}, 'group-give-access')['spec']['widgetData']['actions']['rest'][0]


def page(grants, **extras):
    return tbi.resolve(SETTINGS, 'access-grants', {'roles': {'items': [r for r, _ in grants]}, 'bindings': {'items': [b for _, b in grants]}}, {'ns': NS, **extras})


new = [stored(k, n) for k, n in WHO]
older = [before(k, n) for k, n in OLD_LABELLED]
expect('CONTROL: the pair of names below shares one object name in the earlier form', before('User', 'a.b')[0]['metadata']['name'] == before('User', 'a-b')[0]['metadata']['name'], True)
expect('no existing name is the name a new grant needs', sorted({r['metadata']['name'] for r, _ in new} & {before(k, n, ns=ns)[0]['metadata']['name'] for k, n in WHO for ns in (NS, 'b', 'user', 'group')}), [])
grouped = [by_group_page('/a/b', 'operator', ns='team-b'), by_group_page('/a', 'editor', earlier=True), by_group_page('a.b', earlier=True)]
everything = new + older + grouped
for name in NAMES:
    got = sorted((g['subjectKind'], g['subjectName'], g['bindingName']) for g in page(everything, username=name)['grants'])
    want = sorted((b['subjects'][0]['kind'], name, b['metadata']['name']) for _, b in everything if b['subjects'][0]['name'] == name)
    expect(f'the page of {name[:20]}: exactly the grants of that name', (len(got) > 0, got), (True, want))
bare = stored('User', 'a.b', 'a-b', 'krateo-access-a-b-bare')
bare[1]['subjects'] = []
expect('a binding without subjects is found by its label', [g['bindingName'] for g in page([bare], username='a.b')['grants']], ['krateo-access-a-b-bare'])
foreign = stored('User', 'a')
foreign[1]['metadata']['labels'].pop('krateo.io/subject')
expect('a grant without the label is listed like any other: its subjects say whom it is for', len(page([foreign], username='a')['grants']), 1)
expect('CONTROL: the two have one label in the earlier form, so only the subjects tell them apart', old('a.b') == older[1][1]['metadata']['labels']['krateo.io/subject'], True)
users = tbi.resolve(SETTINGS, 'settings-users', {'basicUsers': {'items': []}, 'grantBindings': {'items': [b for _, b in everything]}, 'grantRoles': {'items': [r for r, _ in everything]}}, {})
expect('the Users table counts a person\'s grants, and none of a group of that name', {p['username']: p['grants'] for p in users['personas']}, {n: len([1 for g in page(everything, username=n)['grants'] if g['subjectKind'] == 'User']) for n in NAMES})

# ---------------------------------------------------------------- 4. changing
both = [stored('User', 'a-b', preset='viewer'), stored('Group', 'a-b', preset='editor'), stored('User', 'a-b', 'a-b', 'krateo-access-a-b-older', preset='operator')]
for role, binding in both:
    out = page(both, username='a-b', grant=binding['metadata']['name'])
    expect(f'change {binding["metadata"]["name"]}: that grant, its own level', (out['current']['roleName'], out['currentPreset'], out['unread']),
           (role['metadata']['name'], 'viewer' if role is both[0][0] else 'editor' if role is both[1][0] else 'operator', False))
gone = page(both, username='a-b', grant='krateo-access-not-there')
expect('the clicked grant is gone: none stands in for it, nothing can be saved', (gone['current'], gone['unread'], gone['currentPreset']), (None, True, ''))
one_each = [both[0], both[1]]
expect('without a clicked row: the one grant of the person, not the group\'s', (page(one_each, username='a-b')['current'] or {}).get('roleName'), both[0][0]['metadata']['name'])
expect('without a clicked row and with the group\'s grant only: none', (page([both[1]], username='a-b')['current'], page([both[1]], username='a-b')['currentPreset']), (None, ''))
expect('without a clicked row and with two grants of the person: none', page(both, username='a-b')['current'], None)
table = SETTINGS.get('Table', 'access-grants')
row = {c['valueKey']: c['stringValue'] for c in tbi.widget(SETTINGS, 'Table', 'access-grants', 'dataSource', page(new, username='/a/b'), {'username': '/a/b'})[0]}
path = re.sub(r'\$\{(\w+)\}', lambda m: row[m.group(1)], table['spec']['widgetData']['actions']['navigate'][0]['path'])
expect('Change opens the page of the whole name', (urlsplit(path).path, parse_qs(urlsplit(path).query).get('grant'), row['subject'].split(' ', 1)[1]), ('/settings/access/%2Fa%2Fb/change', [row['bindingName']], '/a/b'))
for kind, name in (('Form', 'access-change'), ('Flex', 'page-access-change'), ('PageHeader', 'access-change-page-header')):
    expect(f'{name} is stored per grant', 'grant' in SETTINGS.get(kind, name)['spec']['keyExtras'], True)


# ---------------------------------------------------------------- 5. one grant
def held(chart, name, roles, bindings, extras, code=403):
    """The answer of an access.heldRead RESTAction over the stored objects; None for roles or bindings = that read fails with `code`."""
    ra = chart.get('RESTAction', name)
    data = dict(extras)
    for step, objects in zip(ra['spec']['api'], (bindings, roles)):
        what = 'rolebindings' if step['name'] == 'bound' else 'roles'
        for item in ev(step['dependsOn']['iterator'], extras):
            expect(f'{name}: {step["name"]} asks for every {what} of one namespace', ev(step['path'], item), f'/apis/rbac.authorization.k8s.io/v1/namespaces/{item["ns"]}/{what}')
            if objects is None:
                data.setdefault(step['errorKey'], []).append({'kind': 'Status', 'code': code})
            else:
                data.setdefault(step['name'], []).append(ev(step['filter'], {step['name']: {'items': [o for o in objects if o['metadata']['namespace'] == item['ns']]}}))
    return {'status': ev(ra['spec']['filter'], data)}


def ask(read_first, chart, form, objects, code=403):
    """('', {}) when the write may go, else the key of the check that stops it and its values (only the read of what is held, and its checks)."""
    entry = next(r for r in read_first['reads'] if r['name'] == 'held')
    q = {k: v[0] for k, v in parse_qs(urlsplit(ev(entry['path'], {'json': form, 'read': {}})).query).items()}
    roles, bindings = objects if objects is not None else (None, None)
    read = {'held': held(chart, q['name'], roles, bindings, json.loads(q['extras']), code)}
    for check in [c for c in read_first['mustHold'] if '.read.held' in c['that']]:
        if ev(check['that'], {'json': form, 'read': read}) is not True:
            return check['messageKey'].split('.', 1)[1], {k: ev(v, {'json': form, 'read': read}) for k, v in (check.get('messageParams') or {}).items()}
    return '', {}


def objects(*given):
    return [r for r, _ in given if r], [b for _, b in given if b]


def grant_form(kind, name, ns=NS):
    return {'subjectKind': kind, 'subjectName': name, 'namespace': ns, 'preset': 'viewer'}


RF = GRANT['readFirst']
for kind, name in OLD_LABELLED + [('Group', '/a/b'), ('User', '/a/b'), ('Group', 'cn=ops,ou=acme')]:
    form, who = grant_form(kind, name), f'{kind} {name}'
    expect(f'{who}: nothing there, the write goes', ask(RF, SETTINGS, form, ([], [])), ('', {}))
    for version, make in (('the earlier form', before), ('this form', stored)):
        mine = make(kind, name)
        key, params = ask(RF, SETTINGS, form, objects(mine))
        expect(f'{who}: the grant of {version} stops it, by its name', (key, params.get('binding'), params.get('name'), params.get('subjectKind')), ('settings.access-grant.held', mine[1]['metadata']['name'], name, kind))
        expect(f'{who}: the same grant of {version} in another namespace does not', ask(RF, SETTINGS, form, objects(make(kind, name, ns='team-b'))), ('', {}))
    others = [g for g in everything if (g[1]['subjects'][0]['kind'], g[1]['subjects'][0]['name']) != (kind, name)]
    expect(f'{who}: the grants of {len(others)} others do not', (len(others) > 40, ask(RF, SETTINGS, form, objects(*others))), (True, ('', {})))
form = grant_form('User', 'a-b')
mine = stored('User', 'a-b')
somebody = json.loads(json.dumps(mine[1]))
somebody['subjects'] = [{'kind': 'User', 'name': 'eve'}, {'kind': 'Group', 'name': '/ops'}]
elsewhere = json.loads(json.dumps(somebody))
elsewhere['metadata']['name'] = 'made-by-hand'
elsewhere['metadata']['labels'] = {}
expect('a role binding of that name for somebody else: refused, with whom it is for', ask(RF, SETTINGS, form, ([mine[0]], [somebody])), ('settings.access-grant.taken', {'binding': mine[1]['metadata']['name'], 'namespace': NS, 'holder': 'User eve, Group /ops'}))
expect('a role of that name that another role binding points to is not called left over', ask(RF, SETTINGS, form, ([mine[0]], [elsewhere])), ('settings.access-grant.taken', {'binding': 'made-by-hand', 'namespace': NS, 'holder': 'User eve, Group /ops'}))
expect('a role of that name that nothing points to is named', ask(RF, SETTINGS, form, ([mine[0]], [before('User', 'a.b')[1]])), ('settings.access-grant.left', {'role': mine[0]['metadata']['name'], 'namespace': NS}))
for code in (403, 500):
    expect(f'nothing could be read ({code}): nothing is written', ask(RF, SETTINGS, form, None, code)[0], 'common.read-first.unread')
    expect(f'the role bindings could not be read ({code}): a role is not called left over', ask(RF, SETTINGS, form, ([mine[0]], None), code)[0], 'common.read-first.unread')
expect('every read of what is there is a plain read', [(n, s['name']) for c, n in ((SETTINGS, 'access-grant-held'), (GROUPS, 'group-grant-held'), (SETTINGS, 'access-share-held'), (COMPS, 'composition-share-held'))
                                                       for s in c.get('RESTAction', n)['spec']['api'] if s['verb'] != 'GET' or 'payload' in s], [])
# the two pages that give a group access see each other's grants
for name in ('/a/b', 'a.b', '研发', 'brace } ${ x "quoted"'):
    rf = group_form(name)['readFirst']
    press = {'targetNamespace': NS, 'preset': 'editor'}
    expect(f'page of the group {name}: nothing there, the write goes', ask(rf, GROUPS, press, ([], [])), ('', {}))
    role = {'metadata': {'name': f'{stored("Group", name)[1]["metadata"]["name"]}-editor', 'namespace': NS}, 'rules': built(group_form(name)['ops'][0], {'json': press})['rules']}
    expect(f'page of the group {name}: a role left over that holds this level is used', ask(rf, GROUPS, press, ([role], [])), ('', {}))
    more = {**role, 'rules': role['rules'] + [{'apiGroups': ['apps'], 'resources': ['deployments'], 'verbs': ['get']}]}
    expect(f'page of the group {name}: its rules were changed since the page was opened: it is not bound', ask(rf, GROUPS, press, ([more], [])), ('groups.group-access.role-different', {'namespace': NS, 'name': role['metadata']['name']}))
    expect(f'page of the group {name}: the role of another level or namespace does not matter', (ask(rf, GROUPS, {**press, 'preset': 'viewer'}, ([more], [])), ask(rf, GROUPS, {**press, 'targetNamespace': 'team-b'}, ([more], []))), (('', {}), ('', {})))
    expect(f'page of the group {name}: the grants of others do not stop it', ask(rf, GROUPS, press, objects(stored('User', name), before('Group', name + 'x'))), ('', {}))
    for what, g in (('the Access page, this form', stored('Group', name)), ('the Access page, the earlier form', before('Group', name)), ('this page, this form', by_group_page(name)), ('this page, the earlier form', by_group_page(name, earlier=True))):
        expect(f'page of the group {name}: a grant by {what} stops it', ask(rf, GROUPS, press, objects(g)), ('groups.group-access.held', {'namespace': NS, 'binding': g[1]['metadata']['name']}))
        expect(f'Access page, {name}: a grant by {what} stops it and is listed', (ask(RF, SETTINGS, grant_form('Group', name), objects(g))[0], [x['bindingName'] for x in page([g], username=name)['grants']]), ('settings.access-grant.held', [g[1]['metadata']['name']]))
    a, b = by_group_page(name), stored('Group', name)
    same = lambda m: (m['name'], m['namespace'], m['annotations'], m['labels']['krateo.io/managed-by'], m['labels']['krateo.io/subject'])  # noqa: E731
    expect(f'{name}: both pages give the role binding one name, label and annotations', same(a[1]['metadata']), same(b[1]['metadata']))
    expect(f'{name}: the role of the page of a group is a valid name', label_ok(a[0]['metadata']['name']) and a[1]['roleRef']['name'] == a[0]['metadata']['name'], True)

# the shares, at both doors
SHARE_RF = SETTINGS.get('Form', 'access-share')['spec']['widgetData']['actions']['rest'][0]['readFirst']
for door, rf, chart, form in (('the Access page', SHARE_RF, SETTINGS, {'scope': 'chosen', 'compositions': [VALUE]}), ('the window', window()['readFirst'], COMPS, {})):
    asked = {'subjectKind': 'User', 'subjectName': 'a.b', 'rights': 'open', **form}
    for version, source in (('the earlier form', BEFORE['share']), ('this form', None)):
        mk = lambda *a, **k: share(*a, source=source, **k)  # noqa: E731,B023
        mine = mk('User', 'a.b', 'alpha')
        name = mine[0]['metadata']['name']
        for what, given, want in (('nothing there', ([], []), ('', {})), ('a share of it', objects(mine), ('settings.access-share.held', {'subject': 'a.b', 'composition': 'alpha'})),
                                  ('its role, never bound', ([mine[0]], []), ('settings.access-share.held-unfinished', {'subject': 'a.b', 'composition': 'alpha'})),
                                  ('the share of a-b', objects(mk('User', 'a-b', 'alpha')), ('', {})), ('the share of the group a.b', objects(mk('Group', 'a.b', 'alpha')), ('', {})),
                                  ('a share of another composition', objects(mk('User', 'a.b', 'beta')), ('', {})), ('a share of the whole kind', objects(mk('User', 'a.b', '', scope='kind')), ('', {}))):
            expect(f'{door}, {version}: {what}', ask(rf, chart, asked, given), want)
    mine = share('User', 'a.b', 'alpha')
    other = json.loads(json.dumps(mine[1]))
    other['subjects'] = [{'kind': 'User', 'name': 'eve'}]
    expect(f'{door}: a role binding of that name for somebody else', ask(rf, chart, asked, ([], [other])), ('settings.access-share.taken', {'name': mine[1]['metadata']['name'], 'namespace': NS, 'holder': 'User eve'}))
    expect(f'{door}: who may share but not list goes on (the page says the list can\'t be seen)', ask(rf, chart, asked, None, 403), ('', {}))
    expect(f'{door}: any other failed read stops it', ask(rf, chart, asked, None, 500)[0], 'common.read-first.unread')
whole = {'subjectKind': 'User', 'subjectName': 'a.b', 'scope': 'kind', 'kind': f'{GROUP}/v1|Widget|widgets|{NS}', 'kindRights': 'open'}
expect('a whole kind: a share of it stops it, a share of one composition does not', [ask(SHARE_RF, SETTINGS, whole, objects(g)) for g in (share('User', 'a.b', '', scope='kind', source=BEFORE['share']), share('User', 'a.b', 'alpha', source=BEFORE['share']))],
       [('settings.access-share.held', {'subject': 'a.b', 'composition': 'Widget'}), ('', {})])


# ---------------------------------------------------------------- 8. whom a share is for
def entry(gid, *names, label=None):
    """The value of a group of the platform's list, as the form offers it."""
    return json.dumps({'id': gid, 'names': list(names), 'label': label or gid})


def who_has(*shares):
    return sorted({s['name'] for _, b in shares for s in b['subjects']})


def choose(option=None, typed=''):
    return {'subjectKind': 'Group', **({'group': option} if option else {'subjectName': typed})}


OPS, NIGHT, BOTH = entry('Ops', '/ops', '/ops/night'), entry('Night', '/ops/night'), entry('Both', '/ops/night', '/ops')
DOORS = (('the Access page', SHARE_RF, SETTINGS, {'scope': 'chosen', 'rights': 'open', 'compositions': [VALUE]}), ('the window', window()['readFirst'], COMPS, {'rights': 'open'}))
for door, rf, chart, more in DOORS:
    for what, there, comes, want in (
            ('the same entry', share('Group', '', 'alpha', group=OPS), choose(OPS), 'held'),
            ('another entry with the same names in another order', share('Group', '', 'alpha', group=OPS), choose(BOTH), 'held'),
            ('an entry with one of its names', share('Group', '', 'alpha', group=OPS), choose(NIGHT), ''),
            ('an entry with one name more', share('Group', '', 'alpha', group=NIGHT), choose(OPS), ''),
            ('a typed group that is one of its names', share('Group', '', 'alpha', group=OPS), choose(typed='/ops'), ''),
            ('a typed group with the same single name', share('Group', '', 'alpha', group=NIGHT), choose(typed='/ops/night'), 'held'),
            ('the same entry with other names now', share('Group', '', 'alpha', group=entry('Ops', '/old')), choose(entry('Ops', '/new')), ''),
            ('a typed group called like the entry', share('Group', '', 'alpha', group=entry('ops', '/x')), choose(typed='ops'), ''),
            ('an entry called like a typed group', share('Group', 'ops', 'alpha'), choose(entry('ops', '/x')), ''),
            ('a person called like a name of the entry', share('User', '/ops/night', 'alpha'), choose(NIGHT), '')):
        for bound in (True, False):
            key = ask(rf, chart, {**comes, **more}, ([there[0]], [there[1]] if bound else []))[0]
            expect(f'{door}: shared, {"in effect" if bound else "without a role binding"}; now {what}', key.rsplit('.', 1)[-1], {'held': 'held' if bound else 'held-unfinished', '': ''}[want])
for what, x, y in (('an entry and a typed group of one word', share('Group', '', 'alpha', group=entry('ops', '/x')), share('Group', 'ops', 'alpha')), ('an entry before and after its names changed', share('Group', '', 'alpha', group=entry('ops', '/old')), share('Group', '', 'alpha', group=entry('ops', '/new'))),
                   ('two entries that have one name in common', share('Group', '', 'alpha', group=entry('ops', '/a', '/b')), share('Group', '', 'alpha', group=entry('ops', '/b')))):
    expect(f'{what}: two object names', x[0]['metadata']['name'] != y[0]['metadata']['name'], True)
expect('an entry of one name and that name typed: one object name', share('Group', '', 'alpha', group=entry('ops', 'ops'))[0]['metadata']['name'], share('Group', 'ops', 'alpha')[0]['metadata']['name'])
expect('the order of an entry\'s names is not part of the object name', share('Group', '', 'alpha', group=entry('ops', '/a', '/b'))[0]['metadata']['name'], share('Group', '', 'alpha', group=entry('ops', '/b', '/a'))[0]['metadata']['name'])
first, second = share('Group', '', 'alpha', group=OPS), share('Group', '', 'alpha', group=NIGHT)
expect('two shares with a name in common stand beside each other, and stopping the second leaves the first whole', (first[0]['metadata']['name'] != second[0]['metadata']['name'], who_has(first)), (True, ['/ops', '/ops/night']))


def lists(shares, groups):
    """{door: the rows of its list} over these shares, with the platform's list as it is now (None: it can't be read)."""
    kin = {'sharedRoles': {'items': [r for r, _ in shares]}, 'sharedBindings': {'items': [b for _, b in shares if b]}, **({'groupsCm': {'data': {'groups': json.dumps(groups)}}} if groups is not None else {})}
    yes = {'allowed': True, 'namespace': NS}
    for r in kin['sharedRoles']['items']:
        r['metadata'].setdefault('ownerReferences', [{'apiVersion': f'{GROUP}/v1', 'kind': 'Widget', 'name': 'alpha', 'uid': 'uid-a'}])
    settings = tbi.resolve(SETTINGS, 'access-share', kin, {'ns': NS})
    window_rows = tbi.resolve(COMPS, 'composition-share-who', {**kin, 'mayListRoles': yes, 'mayListBindings': yes}, {'name': 'alpha', 'namespace': NS, 'kind': 'Widget', 'apiVersion': f'{GROUP}/v1'})
    out = {}
    for door, chart, table, data, key in (('the Access page', SETTINGS, 'access-shared', settings, 'shared'), ('the window', COMPS, 'composition-share-who', window_rows, 'rows')):
        cells = tbi.widget(chart, 'Table', table, 'dataSource', {**data, 'namespace': NS, 'kind': 'Widget'}, {})
        out[door] = [{'row': row, **{c['valueKey']: c for c in line}} for row, line in zip(data[key], cells)]
    return out


def mark(line):
    c = line['subjectCell']
    return c.get('secondaryTextKey', '').rsplit('.', 1)[-1], (c.get('secondaryTextParams') or {}).get('names'), line['cannotFinish']['stringValue']


earlier = lambda value, name='': share('Group', name, 'alpha', group=value, source=BEFORE['share'])  # noqa: E731
LIST = [{'id': 'Ops', 'label': 'Ops', 'names': ['/ops', '/ops/night']}, {'id': 'ldap', 'label': 'From the directory', 'names': ['cn=ops,ou=acme']}, {'id': 'night', 'label': 'Night', 'names': ['ops~1']}, {'id': 'one', 'label': 'One', 'names': '/one'}]
for what, pair, groups, bound_mark, open_mark in (
        ('the names of the list', share('Group', '', 'alpha', group=OPS), LIST, ('subject-kind-group', None, 'false'), ('subject-kind-group', None, 'false')),
        ('the names of the list, the earlier form', earlier('Ops~/ops,/ops/night~Ops'), LIST, ('subject-kind-group', None, 'false'), (None, None, 'true')),
        ('an entry whose names changed', share('Group', '', 'alpha', group=entry('Ops', '/old')), LIST, ('other-names', '“/old”', 'true'), ('other-names', '“/old”', 'true')),
        ('one name fewer than the list has', share('Group', '', 'alpha', group=entry('Ops', '/ops')), LIST, ('other-names', '“/ops”', 'true'), ('other-names', '“/ops”', 'true')),
        ('a name with a comma, the earlier form', earlier('ldap~cn=ops,ou=acme~From the directory'), LIST, ('other-names', '“cn=ops”, “ou=acme”', 'true'), (None, None, 'true')),
        ('a name with "~", the earlier form', earlier('night~ops~1~Night'), LIST, ('other-names', '“ops”', 'true'), ('other-names', '“ops”', 'true')),
        ('an entry the list does not have any more', share('Group', '', 'alpha', group=entry('gone', '/gone')), LIST, ('other-names', '“/gone”', 'true'), ('other-names', '“/gone”', 'true')),
        ('a typed group, and a list without it', share('Group', 'typed', 'alpha'), LIST, ('subject-kind-group', None, 'false'), ('subject-kind-group', None, 'false')),
        ('an entry with its one name as plain text', share('Group', '', 'alpha', group=entry('one', '/one')), LIST, ('subject-kind-group', None, 'false'), ('subject-kind-group', None, 'false')),
        ('a list that was not read: the names stand there', share('Group', '', 'alpha', group=OPS), None, ('group-names', '“/ops”, “/ops/night”', 'false'), ('group-names', '“/ops”, “/ops/night”', 'false')),
        ('a list that was not read, a typed group', share('Group', 'typed', 'alpha'), None, ('subject-kind-group', None, 'false'), ('subject-kind-group', None, 'false')),
        ('a list that was not read, one name in the earlier form', earlier('night~ops~1~Night'), None, ('group-names', '“ops”', 'true'), ('group-names', '“ops”', 'true')),
        ('a person', share('User', 'ada', 'alpha'), LIST, ('', None, 'false'), ('', None, 'false'))):
    for bound, want in ((True, bound_mark), (False, open_mark)):
        for door, lines in lists([(pair[0], pair[1] if bound else None)], groups).items():
            line, got = lines[0], mark(lines[0])
            if not bound and door == 'the window':
                expect(f'{door}: {what}, not in effect: says so, finishing', (got[0], got[2]), ('state-unfinished', want[2]))
                continue
            if want[0] is None:
                want = (got[0], got[1], want[2])
            expect(f'{door}: {what}, {"in effect" if bound else "not in effect"}: mark, names, finishing locked', got, want)
            if bound and got[0] == 'other-names':
                expect(f'{door}: {what}: stopping it names who has the access', line['subject']['stringValue'], got[1])
                if door == 'the Access page':
                    expect(f'{door}: {what}: not shown like a share that is right', (line['state'].get('kind'), line['state'].get('color')), ('tag', 'orange'))

# finishing a share whose binding was never written
for chart, table in ((SETTINGS, 'access-shared'), (COMPS, 'composition-share-who')):
    action = next(a for a in chart.get('Table', table)['spec']['widgetData']['actions']['rest'] if a['id'] == 'finish-sharing')
    over = {o['name']: o['value'] for o in action['payloadToOverride']}
    for text, display, want in ((json.dumps(['cn=ops,ou=acme', 'a~b']), 'ldap', ['cn=ops,ou=acme', 'a~b']), ('', 'x,y', ['x,y']), ('x,y', 'x,y', ['x,y']), ('/ops', 'Ops', ['/ops']), ('a,b', 'g', None)):
        row = {'subjectNames': text, 'subjectName': display, 'subjectKind': 'Group', 'name': 'n', 'namespace': NS}
        expect(f'{table}: finishing with the names {text!r} of {display}', [x['name'] for x in ev(over['subjects'], {'json': row})], want or [])
        full = {**row, 'state': 'unfinished', 'namesUnsure': want is None, 'rights': 'open', 'scope': 'composition', 'subjectLabel': display, 'subject': display}
        cells = {c.get('valueKey'): c.get('stringValue') for c in tbi.widget(chart, 'Table', table, 'dataSource', {'shared': [full], 'rows': [full], 'namespace': NS, 'kind': 'Widget'}, {})[0]}
        expect(f'{table}: it is offered only where the names are certain ({text!r})', cells['cannotFinish'], 'true' if want is None else 'false')
state = tbi.resolve(SETTINGS, 'access-share', {'sharedRoles': {'items': [share('Group', '', c, group=g, source=BEFORE['share'])[0] for c, g in (('alpha', 'ldap~cn=ops,ou=acme~L'), ('beta', 'ops~/ops~L'))]}, 'sharedBindings': {'items': []}}, {})
expect('without the list of groups nothing is finished from names in the earlier form', {x['composition']: x.get('namesUnsure') for x in state['shared']}, {'alpha': True, 'beta': True})


# ---------------------------------------------------------------- 6. beside existing objects
class Store:
    """The names of a namespace as the apiserver keeps them: a create on a name that is there is a 409."""
    def __init__(self, *given):
        self.roles = {r['metadata']['name']: r for r, _ in given}
        self.bindings = {b['metadata']['name']: b for _, b in given}

    def create(self, made):
        for kind, at, obj in zip(('role', 'binding'), (self.roles, self.bindings), made):
            if obj['metadata']['name'] in at:
                return f'409 on the {kind}'
            at[obj['metadata']['name']] = obj
        return 'created'

    def rights(self):
        """{(kind, name): the rules each subject has through the bindings}"""
        out = {}
        for b in self.bindings.values():
            for s in b['subjects']:
                out.setdefault((s['kind'], s['name']), []).append(json.dumps(self.roles[b['roleRef']['name']]['rules'], sort_keys=True))
        return out


PAIRS = [(('User', 'a.b'), ('User', 'a-b')), (('User', 'a-b'), ('User', 'a.b')), (('Group', 'devs'), ('User', 'devs')), (('User', 'devs'), ('Group', 'devs')), (('Group', 'team/a'), ('Group', 'team-a')), (('Group', 'team-a'), ('Group', 'team/a')),
         (('User', 'a_b'), ('User', 'a.b')), (('User', 'A-B'), ('User', 'a-b'))]
for there, comes in PAIRS:
    label = f'{" ".join(there)} has a grant, {" ".join(comes)} gets one'
    for version, make in (('the earlier form', before), ('this form', stored)):
        store = Store(make(*there, preset='viewer'))
        had = store.rights()
        new_one = stored(*comes, preset='editor')
        expect(f'{label} ({version}): the page lets it go, both writes are taken, the other one keeps exactly what it had, the new one has the level chosen',
               (ask(RF, SETTINGS, grant_form(*comes), (list(store.roles.values()), list(store.bindings.values())))[0], store.create(new_one), {k: v for k, v in store.rights().items() if k != comes} == had, store.rights().get(comes)),
               ('', 'created', True, [json.dumps(new_one[0]['rules'], sort_keys=True)]))
    for scope, composition in (('chosen', 'alpha'), ('kind', '')):
        for version, source in (('the earlier form', BEFORE['share']), ('this form', None)):
            store = Store(share(*there, composition, scope=scope, source=source))
            expect(f'{label}, a share ({scope}, {version}): both writes are taken', (store.create(share(*comes, composition, scope=scope)), len(store.rights())), ('created', 2))
store = Store(before('User', 'a.b'))
expect('CONTROL: one name for two grants is refused by the store', store.create(before('User', 'a-b', preset='editor')), '409 on the role')

# ---------------------------------------------------------------- 7. refusals
NOTHING = re.compile(r'^(Nothing was changed|No (new )?access was given)')


def sentences(op):
    return {c['status']: (c['key'], c['fallback']) for c in op.get('errorMessageCases') or []}


def told(op, status):
    """The key a failed write shows, as the frontend chooses it (refusalCases.ts, runRestSet.ts): the first case of that status or class, else the op's own general sentence; with neither, and with
    no answer (0) or a server error, the frontend's own "it isn't known whether the change was made" - which it says only for an op that has cases."""
    if status:
        for c in op.get('errorMessageCases') or []:
            if 'when' not in c and c['status'] in (str(status), f'{status // 100}xx'):
                return c['key'].rsplit('.', 1)[1]
        if op.get('errorMessage'):
            return 'own'
    return 'not known' if op.get('errorMessageCases') else 'the general sentence'


for where, role_op, binding_op in (('a grant', *GRANT['ops']), ('a grant on the page of a group', group_form('/a')['ops'][0], group_form('/a')['ops'][-1])):
    for status, (key, text) in sentences(role_op).items():
        expect(f'{where}, the role refused ({status}): says that nothing was changed ({key})', 'Nothing was changed' in text, True)
    for status, (key, text) in sentences(binding_op).items():
        if status != '404':   # the namespace is gone, and the role with it
            expect(f'{where}, the role binding refused ({status}): says that the role is there ({key})', bool(re.search(r'[Tt]he role( \{role\})? (was created|is there)', text)) and 'Nothing was changed' not in text, True)
expect('a grant: a role binding of that name has a sentence of its own', sentences(GRANT['ops'][1])['409'][0], 'app.settings.access-grant.binding-exists')
for door, ops in (('the Access page', share_ops), ('the window', window()['ops'] if isinstance(window().get('ops'), list) else tbi.jq(COMPS.expression('Form', 'composition-share', 'actions.rest[0].ops'), window()))):
    for op in ops:
        for status, (key, text) in sentences(op).items():
            if op['resourceRefId'] == 'create-role':
                expect(f'{door}, a share, the role refused ({status}): says that nobody was given access ({key})', bool(NOTHING.match(text)), True)
            else:
                expect(f'{door}, a share, the role binding refused ({status}): says that part of it may be written ({key})', 'Part of it may be written' in text, True)
    expect(f'{door}, a share: a role created in between has a sentence of its own', [sentences(o)['409'][0] for o in ops if o['resourceRefId'] == 'create-role'], ['app.settings.access-share.raced'] * len([o for o in ops if o['resourceRefId'] == 'create-role']))
served = window()['ops'] if isinstance(window().get('ops'), list) else tbi.jq(COMPS.expression('Form', 'composition-share', 'actions.rest[0].ops'), window())
for form, ops in (('a grant', GRANT['ops']), ('a grant on the page of a group', group_form('/a')['ops']), ('a share on the Access page', share_ops), ('a share in the window', served)):
    for n, op in enumerate(ops):
        expect(f'{form}, write {n + 1} ({op["resourceRefId"]}): with no answer or a server error no sentence says what was made', [told(op, x) for x in (0, 500, 502, 503, 504)], ['not known'] * 5)
        expect(f'{form}, write {n + 1} ({op["resourceRefId"]}): a refusal has its sentence', [told(op, x) in ('not known', 'own', 'the general sentence') for x in (400, 409, 422, 429)], [False] * 4)
expect('CONTROL: a general sentence on the write would answer a server error too', told({**GRANT['ops'][0], 'errorMessage': 'Nothing was changed.'}, 503), 'own')
for name, rf in (('a grant', RF), ('a share', SHARE_RF), ('the page of a group', group_form('/a')['readFirst'])):
    stops = [c for c in rf['mustHold'] if '.read.held' in c['that']]
    expect(f'{name}: every sentence that stops a write says that nothing was changed', [c['messageKey'] for c in stops if not re.search(r'^Nothing was changed|\. Nothing was given\.', c['message'])], [])
    expect(f'{name}: deleting is advised only for a role that no role binding points to', [c['messageKey'] for c in stops if re.search('[Dd]elete', c['message']) and not c['messageKey'].endswith('.left')], [])

# ---------------------------------------------------------------- 9. taking away
def grants_page(grants, others=(), failed=False, **extras):
    data = {'roles': {'items': [r for r, _ in grants]}, 'bindings': {'items': [b for _, b in grants]}, 'others': 'ERROR' if failed else {'items': [b for _, b in grants] + list(others)}}
    out = tbi.resolve(SETTINGS, 'access-grants', data, {'ns': NS, **extras})
    return out, [{c['valueKey']: c['stringValue'] for c in line} for line in tbi.widget(SETTINGS, 'Table', 'access-grants', 'dataSource', out, {'username': extras.get('username', '')})]


def locks(row):
    """The reason that locks each button of a row, by key ('' = open)."""
    return {a['actionId']: row.get(a.get('disabledReasonKeyField', ''), 'no such field') for a in SETTINGS.get('Table', 'access-grants')['spec']['widgetData']['rowActions']}


def questions(node):
    """Every object of a widget that has a message key, at any depth."""
    if isinstance(node, dict):
        return ([node] if 'messageKey' in node else []) + [q for v in node.values() for q in questions(v)]
    return [q for v in node for q in questions(v)] if isinstance(node, list) else []


def change_form(out, **extras):
    """The Change form over the page's read: (Save off, every field off, the reasons by key, the Roles it may write)."""
    ex = {'username': 'devs', 'ns': NS, **extras}
    wd = tbi.resolved_widget(SETTINGS, 'Form', 'access-change', out, ex, 'change')['spec']['widgetData']
    refs = [ev(t['template']['name'], i) for t in SETTINGS.get('Form', 'access-change')['spec']['resourcesRefsTemplate'] for i in ev(t['iterator'], {**ex, **out})]
    return wd.get('submitDisabled'), wd.get('disabled'), [n.get('titleKey') for n in wd.get('notices') or []], refs


conf = table['spec']['widgetData']['actions']['rest'][0]['confirmation'] if table.__class__ is dict else SETTINGS.get('Table', 'access-grants')['spec']['widgetData']['actions']['rest'][0]['confirmation']
fill = lambda o, row: {k: re.sub(r'\$\{(\w+)\}', lambda m: row[m.group(1)], v) for k, v in o.items()}  # noqa: E731
pair = [stored('User', 'devs'), stored('Group', 'devs', preset='editor')]
_, rows = grants_page(pair, username='devs')
expect('the page of devs lists the person\'s grant and the group\'s, and each confirmation names its own', sorted((r['bindingName'], fill(conf['titleParams'], r)['subjectKind'], fill(conf['messageParams'], r)['subjectKind'], fill(conf['messageParams'], r)['name']) for r in rows),
       sorted((b['metadata']['name'], b['subjects'][0]['kind'], b['subjects'][0]['kind'], 'devs') for _, b in pair))
expect('the keys of the confirmation', (conf['titleKey'], conf['messageKey']), ('app.settings.access-revoke.confirm-title-subject', 'app.settings.access-revoke.confirm-message-subject'))
expect('each row writes its own two objects', sorted((r['bindingName'], r['roleName'], r['roleShared']) for r in rows), sorted((b['metadata']['name'], b['metadata']['name'], 'false') for _, b in pair))
hand = {'metadata': {'name': 'made-by-hand', 'namespace': NS}, 'roleRef': {'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Role', 'name': pair[0][0]['metadata']['name']}, 'subjects': [{'kind': 'User', 'name': 'eve'}]}
_, rows = grants_page(pair, [hand], username='devs')
expect('a role that a role binding made elsewhere points to stays; the other one goes', {r['subjectKind']: r['roleShared'] for r in rows}, {'User': 'true', 'Group': 'false'})
SHARED, UNSURE = 'app.settings.access-grants.role-shared', 'app.settings.access-grants.role-use-unread'
expect('changing that role would change what the other one may do: Change is locked with this reason, for that grant only; Revoke stays', {r['subjectKind']: locks(r) for r in rows}, {'User': {'change': SHARED, 'revoke': ''}, 'Group': {'change': '', 'revoke': ''}})
expect('the question before Revoke says that the role stays, for that grant only', {r['subjectKind']: fill(conf['messageParams'], r).get('role') for r in rows}, {'User': 'kept', 'Group': 'removed'})
asks = [(c, d['kind'], d['metadata']['name'], sorted(q.get('messageParams') or {})) for c, chart in (('settings', SETTINGS), ('compositions', COMPS), ('groups', GROUPS)) for d in chart.docs
        for q in questions(d) if q.get('messageKey') == 'app.settings.access-revoke.confirm-message-subject']
expect('every question with that key gives every value its text needs: with one missing the whole question would be in English', (len(asks) > 0, [a for a in asks if a[3] != ['known', 'name', 'namespace', 'rights', 'role', 'subjectKind']]), (True, []))
own_role = {r['subjectKind']: r['bindingName'] for r in rows}
out, _ = grants_page(pair, [hand], username='devs', grant=own_role['User'])
expect('the Change page of that grant, opened by its address: Save off, the reason, no address to write to', change_form(out), (True, True, [SHARED], []))
out, _ = grants_page(pair, [hand], username='devs', grant=own_role['Group'])
expect('CONTROL: the Change page of the other grant is open', change_form(out), (False, False, [], [pair[1][0]['metadata']['name']]))
far = {**hand, 'metadata': {'name': 'made-by-hand', 'namespace': 'team-b'}}
expect('a role of the same name in another namespace is another role: Change is open', [locks(r)['change'] for r in grants_page([pair[0]], [far], username='devs')[1]], [''])
out, rows = grants_page([pair[0]], failed=True, username='devs')
expect('the other role bindings could not be read: Change is locked and says so', (locks(rows[0]), change_form(out)), ({'change': UNSURE, 'revoke': ''}, (True, True, [UNSURE], [])))
change_op = SETTINGS.get('Form', 'access-change')['spec']['widgetData']['actions']['rest'][0]['ops'][0]
expect('a change that is refused: a level that is not the caller\'s to give has its own sentence, a grant that is gone another', [told(change_op, x) for x in (403, 404, 409, 500, 0)], ['refused', 'error', 'error', 'not known', 'not known'])
expect('the sentence of a refused change names the namespace of the role', ev(change_op['errorMessageCases'][0].get('params', {}).get('namespace', '""'), {'json': {'roleNamespace': NS}}), NS)
expect('no sentence of Change speaks of a person: the grant may be a group\'s', re.findall('person', json.dumps(SETTINGS.get('Form', 'access-change')['spec']['widgetData']['actions'])), [])
_, rows = grants_page(pair, failed=True, username='devs')
expect('the other role bindings could not be read: no role goes', {r['roleShared'] for r in rows}, {'true'})
many = stored('User', 'devs')
many[1]['subjects'].append({'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Group', 'name': '/ops'})
out, rows = grants_page([many], username='devs')
expect('a role binding for two: both are named, Change and Revoke are locked with their reason', (rows[0]['subject'], locks(rows[0])), ('User devs, Group /ops', {'change': 'app.settings.access-grants.several-subjects', 'revoke': 'app.settings.access-grants.several-subjects'}))
expect('the Change page does not open it either', (out['current'], out['unread']), (None, True))
expect('CONTROL: a role binding for one has no such reason', locks(grants_page([stored('User', 'devs')], username='devs')[1][0]), {'change': '', 'revoke': ''})

print(f'test-access-subject: {checks - len(fails)} of {checks} checks passed')
sys.exit(min(len(fails), 125))
