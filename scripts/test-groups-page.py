#!/usr/bin/env python3
"""The groups pages (/groups and /groups/{id}), over the chart's OWN jq.

The page lists and shows the groups of the platform's sign-in system, read from the groups service (contract
version 1.0 of the groups design) as the caller. It renders the chart and runs the real programs (the two
RESTActions and every widgetDataTemplate) rather than keeping copies here: a test holding its own copy of the
jq passes while the chart drifts.

WHAT IT PINS, because each is a way the page could lie:
  - The list shows the service's order and depth, the REAL name (an inner group /projects/orders-team/ops sits
    under its parent), a people count that is a faint dash, never 0, when the service could not count.
  - Why a group can't be changed (protected, set in settings) is a NOTE that explains; no button is drawn
    from it. The buttons come from `allows` and `can`.
  - A read that did not work is never an empty list: not set up / 501 is "managed elsewhere" (calm), a 401 or
    401 is "your session ended", 403 is denied, anything else is failed, said by class and never with the service's own words.
  - One banner for what is true of the whole list or group; the reasons are exclusive and ordered.
  - The group page: people with "a rule decides" before a removal, rules as sentences, what uses the group as the
    service lists it (role bindings first), the groups inside; a missing group has a sentence of its own.
  - Every read forwards the person's token (exportJwt) to the service, so snowplow never stores it, and the
    page reads no role binding, no Secret and no cluster object of its own.
  - The id in the route is opaque: a malformed id dials nothing.
  - No product name of the identity provider anywhere in the chart.

WHAT THIS CANNOT TEST: the service itself, or what snowplow does with exportJwt on a live cluster. This file
covers the chart's half: what the page SAYS about what it got back.

With --crds DIR or --floor, every widget resolved here is validated against its CRD.
Usage: test-groups-page.py [--crds DIR | --floor]. GROUPS_PAGE_CHART=<dir> renders another copy of the chart
(the control run against a broken one). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tbi = _load('tbi', 'test-builder-install.py')
CHART_DIR = os.environ.get('GROUPS_PAGE_CHART') or os.path.join(REPO, 'helm', 'groups-page')
SERVICE = ['service.endpointName=groups-service', 'service.endpointNamespace=krateo-groups']


class Err:
    """A failed step: snowplow appends it to the step's errorKey list (a Status object or a string)."""
    def __init__(self, value):
        self.value = value


def status(code, reason, message):
    return {'kind': 'Status', 'apiVersion': 'v1', 'metadata': {}, 'status': 'Failure', 'code': code, 'reason': reason, 'message': message}


DENIED = status(403, 'Forbidden', 'not_an_administrator: You may not look at groups.')
NOT_SIGNED_IN = status(401, 'Unauthorized', 'not_signed_in: Sign in again.')
NOT_CONFIGURED = status(501, 'NotImplemented', 'not_configured: Groups are managed elsewhere.')
UNAVAILABLE = status(503, 'ServiceUnavailable', 'provider_unavailable: The sign-in system did not answer.')
NOT_FOUND = status(404, 'NotFound', 'not_found: The group does not exist.')


def group(gid, name, parent='', people=3, bindings=0, protected=False, installation=False, **extra):
    allows = [] if protected else (['people', 'createInside'] if installation else ['people', 'describe', 'delete', 'createInside'])
    g = {'id': gid, 'name': name, 'parentId': parent, 'description': '', 'bindings': bindings,
         'protected': protected, 'fromInstallation': installation, 'allows': allows}
    if people is not None:
        g['people'] = people
    g.update(extra)
    return g


GROUPS = [
    group('g-admins', '/admins', people=4, bindings=2, protected=True),
    group('g-projects', '/projects', people=0),
    group('g-orders', '/projects/orders-team', parent='g-projects', people=14, bindings=2, description='Orders'),
    group('g-ops', '/projects/orders-team/ops', parent='g-orders', people=None),
    group('g-tenants', '/tenants', people=0),
    group('g-acme', '/tenants/acme', parent='g-tenants', people=2, bindings=3, installation=True),
]


def listing(items=GROUPS, change=True, create=True, more=False):
    return {'items': items, 'next': 'x' if more else '', 'can': {'change': change}, 'top': {'create': create}, 'nested': True,
            'nameRule': '^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$'}


def expr(s):
    s = (s or '').strip()
    return s[2:-1] if s.startswith('${') and s.endswith('}') else None


def resolve(chart, name, responses, extras):
    """snowplow's resolution of RESTAction `name`, with dependsOn iterators and errorKey lists.
    Returns (output, the (path, stage) pairs it dialled)."""
    ra = chart.get('RESTAction', name)
    data = copy.deepcopy(extras)
    dialled = []
    for step in ra['spec']['api']:
        sname, key = step['name'], step.get('errorKey', 'error')
        it = (step.get('dependsOn') or {}).get('iterator')
        items = [data]
        if it:
            items = tbi.jq(it, data)
            items = items if isinstance(items, list) else []
        collected = []
        for item in items:
            path = tbi.jq(expr(step['path']), item) if expr(step.get('path')) else step.get('path')
            dialled.append((sname, path))
            if sname not in responses:
                continue
            fn = responses[sname]
            raw = (fn(path, item) if fn.__code__.co_argcount == 2 else fn(path)) if callable(fn) else fn   # an access stage has no path: its callable takes (path, item)
            if isinstance(raw, Err):
                assert step.get('continueOnError'), f'{sname} fails without continueOnError'
                data.setdefault(key, []).append(raw.value)
                continue
            collected.append(raw)
        if it:
            if collected:
                data[sname] = collected
        elif collected:
            data[sname] = collected[0]
    return tbi.jq(ra['spec']['filter'], data), dialled


def wd(chart, kind, name, out, extras, label):
    return tbi.resolved_widget(chart, kind, name, out, extras, label)['spec']['widgetData']


def ids(items):
    return [i['resourceRefId'] for i in items]


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def listed(chart, **resp):
    out, _ = resolve(chart, 'groups-list', {'groups': listing(**resp) if not isinstance(resp.get('raw'), (dict, Err)) else resp['raw']}, {})
    return out


def listed_raw(chart, raw):
    return resolve(chart, 'groups-list', {'groups': raw}, {})[0]


def detail(chart, gid='g-orders', **resp):
    r = {'group': resp.get('group'), 'people': resp.get('people', {'items': [], 'next': ''}), 'all': resp.get('all', dict(listing(), effectiveWithinSeconds=3600))}
    if 'roles' in resp:
        r['accessRoles'] = resp['roles']
    r = {k: v for k, v in r.items() if v is not None}
    return resolve(chart, 'groups-detail', r, {'id': gid})


def full_group(**kw):
    g = group('g-orders', '/projects/orders-team', parent='g-projects', people=14, bindings=2, description='Orders', **kw)
    g['can'] = {'change': kw.pop('change', True)}
    g['rules'] = [{'provider': {'name': 'corporate', 'displayName': 'Corporate sign-in'}, 'conditions': [{'attribute': 'department', 'value': 'orders'}, {'attribute': 'cost-centre', 'value': 'cc-4410'}], 'match': 'exact', 'decides': True},
                  {'provider': {'name': 'partners', 'displayName': 'Partners'}, 'conditions': [], 'match': 'everyone', 'decides': False}]
    g['boundTo'] = [{'kind': 'ClusterRoleBinding', 'name': 'orders-viewers', 'namespace': ''}, {'kind': 'RoleBinding', 'name': 'orders-readers', 'namespace': 'orders'}]
    return g


# ---------------------------------------------------------------------------------------------
# The list

def check_list_rows(chart):
    f = []
    out = listed(chart)
    expect(f, 'names in the service order', [r['name'] for r in out['rows']], [g['name'] for g in GROUPS])
    expect(f, 'depth', [r['depth'] for r in out['rows']], [0, 0, 1, 2, 0, 1])
    ops = [r for r in out['rows'] if r['name'] == '/projects/orders-team/ops']
    expect(f, 'the inner group is listed', len(ops), 1)
    expect(f, 'a people count the service could not make is empty, never 0', ops[0]['people'] if ops else None, '')
    expect(f, 'a counted zero stays 0', [r['people'] for r in out['rows'] if r['name'] == '/projects'], ['0'])
    expect(f, 'ids ride along untouched', [r['id'] for r in out['rows']][:2], ['g-admins', 'g-projects'])
    w = wd(chart, 'Table', 'groups-table', out, {}, 'groups-table')
    cells = {c['valueKey']: c for c in w['dataSource'][3]}
    expect(f, 'the table shows the dash, not 0, for an uncounted people', (cells['people']['stringValue'], cells['people'].get('color')), ('—', 'faint'))
    expect(f, 'the table indents an inner group', w['dataSource'][3][0]['stringValue'], '\u00a0\u00a0\u00a0\u00a0\u00a0\u00a0/projects/orders-team/ops')
    expect(f, 'row opens the group by id', w['rowNavigateTo'], '/groups/{id}')
    expect(f, 'every row carries the id for the route', all(any(c['valueKey'] == 'id' for c in r) for r in w['dataSource']), True)
    # control: the dash is the only thing that stands for "not counted"
    expect(f, 'control: a counted group does not get the dash', [c for c in w['dataSource'][2] if c['valueKey'] == 'people'][0]['stringValue'], '14')
    return f


def check_list_notes_explain_and_do_not_decide(chart):
    f = []
    out = listed(chart)
    notes = {r['name']: r['note'] for r in out['rows']}
    expect(f, 'protected note', notes['/admins'], 'protected')
    expect(f, 'settings note', notes['/tenants/acme'], 'settings')
    expect(f, 'a plain group has no note', notes['/projects'], '')
    allows = {r['name']: r['allows'] for r in out['rows']}
    expect(f, 'allows rides along, it is what decides', allows['/admins'], [])
    # control: with the same note but a different allows, nothing about the note changes the create button
    b = wd(chart, 'Button', 'groups-create', out, {}, 'groups-create')
    expect(f, 'create is enabled when the service says this person may create at the top', b['disabled'], False)
    for label, kw, key in [('read-only', dict(change=False), 'app.groups.create.disabled-read-only'), ('no top-level create', dict(create=False), 'app.groups.create.disabled-top')]:
        o2 = listed(chart, **kw)
        b2 = wd(chart, 'Button', 'groups-create', o2, {}, 'groups-create-' + label)
        expect(f, f'create off, {label}: reason', (b2['disabled'], b2['disabledReasonKey']), (True, key))
    return f


def check_list_read_only_and_banner(chart):
    f = []
    rw = listed(chart)
    ro = listed(chart, change=False)
    expect(f, 'read-only comes from can.change', (rw['readOnly'], ro['readOnly']), (False, True))
    expect(f, 'no banner when the person may change', 'groups-read-only' in ids(wd(chart, 'Flex', 'page-groups', rw, {}, 'page-groups-rw')['items']), False)
    expect(f, 'one banner when read-only', ids(wd(chart, 'Flex', 'page-groups', ro, {}, 'page-groups-ro')['items']),
           ['groups-header', 'groups-read-only', 'groups-table'])
    expect(f, 'create button reason says read-only', wd(chart, 'Button', 'groups-create', ro, {}, 'groups-create-ro')['disabledReasonKey'], 'app.groups.create.disabled-read-only')
    expect(f, 'create button is never hidden', 'groups-create' in ids(wd(chart, 'PageHeader', 'groups-header', ro, {}, 'groups-header')['items']), True)
    expect(f, 'canCreate needs both top.create and can.change', (listed(chart, create=False)['canCreate'], listed(chart, change=False)['canCreate'], rw['canCreate']), (False, False, True))
    return f


def check_a_page_that_was_read_still_gives_its_result_widget_a_valid_status(chart):
    """The widget that stands in for a failed read is resolved on every page. On a good read its status falls back to the literal: the CRD's enum has no empty value."""
    f = []
    allowed = {'success', 'error', 'info', 'warning', '404', '403', '500'}
    lst = listed(chart)
    one, _ = detail(chart, group=full_group(), people={'items': [], 'next': '', 'total': 0}, all=listing(GROUPS))
    for name, out, extras in (('groups-unavailable', lst, {}), ('group-unavailable', one, ID)):
        expect(f, f'{name}: control, the read worked', (out.get('unavailable') or {}).get('status') or '', '')
        got = wd(chart, 'Result', name, out, extras, name + '-good-read')['status']
        expect(f, f'{name}: a status the CRD accepts', (got in allowed, got), (True, 'warning'))
    return f


def check_list_first_page(chart):
    f = []
    more = listed(chart, more=True)
    expect(f, 'more is said', more['more'], True)
    expect(f, 'the first-page banner is drawn', 'groups-first-page' in ids(wd(chart, 'Flex', 'page-groups', more, {}, 'page-groups-more')['items']), True)
    expect(f, 'control: a complete list does not say it', listed(chart)['more'], False)
    return f


def check_an_empty_list_says_what_a_group_is_for_and_a_failed_read_does_not_look_like_it(chart):
    """No groups at all: one sentence in place of the table (what a group is for; it points at the header's create button only for a person who may create). A read that
    failed, or a service that is not there, keeps its own sentence and never shows this one."""
    f = []
    for label, kw, key, create in (('may create', {}, 'app.groups.empty.body-create', True), ('may look, not create', {'change': False}, 'app.groups.empty.body-view', False),
                                   ('no create entry', {'create': False}, 'app.groups.empty.body-view', False)):
        out = listed(chart, items=[], **kw)
        expect(f, f'{label}: nothing failed, no rows', (out['failed'], out['rows']), (False, []))
        items = ids(wd(chart, 'Flex', 'page-groups', out, {}, 'page-groups-empty-' + label)['items'])
        expect(f, f'{label}: the sentence in place of the table and the effect line', [i for i in items if i != 'groups-read-only'], ['groups-header', 'groups-empty'])
        r = wd(chart, 'Result', 'groups-empty', out, {}, 'groups-empty-' + label)
        expect(f, f'{label}: its sentence', (r['status'], r['titleKey'], r['subTitleKey']), ('info', 'app.groups.empty.title', key))
        expect(f, f'{label}: the button is named only by the key (body-create); the literal fallback never promises one', 'button above' not in r['subTitle'], True)
        btn = wd(chart, 'Button', 'groups-create', out, {}, 'groups-create-empty-' + label)
        expect(f, f'{label}: the one create button stays in the header, usable only when allowed', btn['disabled'], not create)
    # a failed read or a missing service is not "no groups"
    for label, err in (('missing service', Err(NOT_CONFIGURED)), ('denied', Err(DENIED)), ('signed out', Err(NOT_SIGNED_IN)), ('unavailable', Err(UNAVAILABLE))):
        out, _ = resolve(chart, 'groups-list', {'groups': err}, {})
        expect(f, f'{label}: its own sentence, never the empty one', ids(wd(chart, 'Flex', 'page-groups', out, {}, 'page-groups-failed-' + label)['items']), ['groups-header', 'groups-unavailable'] + (['groups-retry'] if label == 'unavailable' else []))
    # control: groups that exist are the table
    expect(f, 'control: with groups the table is shown, not the empty sentence', ids(wd(chart, 'Flex', 'page-groups', listed(chart), {}, 'page-groups-full')['items']), ['groups-header', 'groups-table'])
    # control: a first page that is full but has more behind it is not "none"
    more = listed(chart, items=[], more=True)
    expect(f, 'control: an empty first page with more behind it is not "no groups"', 'groups-empty' in ids(wd(chart, 'Flex', 'page-groups', more, {}, 'page-groups-empty-more')['items']), False)
    return f


def check_list_failures_are_not_an_empty_list(chart):
    f = []
    cases = [('501', Err(NOT_CONFIGURED), 'not-configured', 'info'), ('403', Err(DENIED), 'denied', 'warning'), ('401', Err(NOT_SIGNED_IN), 'signed-out', 'warning'),
             ('503', Err(UNAVAILABLE), 'failed', 'warning')]
    for label, err, kind, st in cases:
        out, _ = resolve(chart, 'groups-list', {'groups': err}, {})
        expect(f, label + ' kind', (out['unavailable']['kind'], out['unavailable']['status']), (kind, st))
        expect(f, label + ' is a failure, not a list', (out['failed'], out['rows']), (True, []))
        items = ids(wd(chart, 'Flex', 'page-groups', out, {}, 'page-groups-' + label)['items'])
        expect(f, label + ' page says it instead of the table', items, ['groups-header', 'groups-unavailable'] + (['groups-retry'] if kind == 'failed' else []))
        r = wd(chart, 'Result', 'groups-unavailable', out, {}, 'groups-unavailable-' + label)
        expect(f, label + ' result status', r['status'], st)
        if kind == 'failed':
            expect(f, 'a failure says its class, not the service words', out['unavailableCause'], 'the source could not be reached')
            expect(f, 'the cause never carries the service sentence', 'sign-in system did not answer' in str(r), False)
    # a refusal inside a transport string is still the same class
    out, _ = resolve(chart, 'groups-list', {'groups': Err('Get "http://svc/identity/v1/groups": dial tcp: connection refused')}, {})
    expect(f, 'a transport error is failed, and its text is not kept', (out['unavailable']['kind'], 'svc' in str(out)), ('failed', False))
    # control: a good answer is none of it
    ok = listed(chart)
    expect(f, 'control: a good read is not unavailable', (ok['failed'], ok['unavailable']['kind']), (False, ''))
    return f


# The states a person can be in front of an empty-looking page, each on the list and on one group.
def _state(chart, groups):
    """(list, group): what both RESTActions return when the groups service answers `groups` (None: the call was never made)."""
    lst = resolve(chart, 'groups-list', {} if groups is None else {'groups': groups}, {})[0]
    if groups is None:
        one = resolve(chart, 'groups-detail', {}, {'id': 'g-orders'})[0]
    else:
        one = detail(chart, group=groups if isinstance(groups, Err) else full_group(), people=None, all=None)[0]
    return lst, one


def _pages(chart, lst, one, label):
    a = ids(wd(chart, 'Flex', 'page-groups', lst, {}, 'state-list-' + label)['items'])
    b = ids(wd(chart, 'Flex', 'page-group', one, {'id': 'g-orders'}, 'state-one-' + label)['items'])
    return a, b


def check_state_no_service_set_is_managed_elsewhere(chart):
    """"Switched off" is only the empty setting: no address is configured, so nothing is asked."""
    f = []
    bare = tbi.Chart(tbi.render(CHART_DIR))
    lst = resolve(bare, 'groups-list', {}, {})[0]
    one = resolve(bare, 'groups-detail', {}, {'id': 'g-orders'})[0]
    expect(f, 'setting empty: both say not configured', (lst['unavailable']['kind'], one['unavailable']['kind']), ('not-configured', 'not-configured'))
    expect(f, 'setting empty: the calm sentence, never Retry', _pages(bare, lst, one, 'unset'), (['groups-header', 'groups-unavailable'], ['group-header', 'group-unavailable']))
    r = wd(bare, 'Result', 'groups-unavailable', lst, {}, 'state-unset-result')
    expect(f, 'setting empty: its keys', (r['status'], r['titleKey'], r['subTitleKey']), ('info', 'app.groups.unavailable-not-configured.title-service', 'app.groups.unavailable-not-configured.body-service'))
    return f


def check_state_not_read_is_a_failed_read(chart):
    """The setting is filled and there is neither an answer nor an error: snowplow stopped the RESTAction before the call (the Secret with the address
    missing or unreadable, the API server away, an earlier step that could not start). It is a read that failed: never "off", never "none"."""
    f = []
    lst, one = _state(chart, None)
    expect(f, 'not read: both say the read failed', (lst['unavailable']['kind'], one['unavailable']['kind']), ('failed', 'failed'))
    expect(f, 'not read: each with Retry, no empty list, no missing group', _pages(chart, lst, one, 'notread'), (['groups-header', 'groups-unavailable', 'groups-retry'], ['group-header', 'group-unavailable', 'group-retry']))
    expect(f, 'not read: the cause is said by class', (lst['unavailableCause'], one['unavailableCause']), ('an unexpected error', 'an unexpected error'))
    # an id that is not one asks nothing, and that is not a failed read
    bad = resolve(chart, 'groups-detail', {}, {'id': '../x'})[0]
    expect(f, 'control: a malformed id is a missing group', bad['unavailable']['kind'], 'missing')
    return f


def check_state_unreachable_is_neither_off_nor_empty(chart):
    f = []
    for label, err in (('503', Err(UNAVAILABLE)), ('no answer', Err('Get "http://svc/identity/v1/groups": dial tcp: connection refused'))):
        lst, one = _state(chart, err)
        expect(f, label + ': both say the read failed', (lst['unavailable']['kind'], one['unavailable']['kind']), ('failed', 'failed'))
        expect(f, label + ': each with Retry', _pages(chart, lst, one, label), (['groups-header', 'groups-unavailable', 'groups-retry'], ['group-header', 'group-unavailable', 'group-retry']))
    for name, ra, extras in (('groups-retry', 'groups-list', {}), ('group-retry', 'groups-detail', ID)):
        d = chart.get('Button', name)
        ref = d['spec']['resourcesRefs']['items'][0]
        expect(f, name + ' reads ' + ra + ' again and writes nothing', (ref['name'], ref['verb'], d['spec']['widgetData']['labelKey'], _is_reread(d, d['spec']['widgetData']['actions']['rest'][0])), (ra, 'GET', 'app.common.action.retry', True))
    return f


def check_state_empty_is_no_groups_yet(chart):
    f = []
    lst, one = _state(chart, listing(items=[]))
    expect(f, 'empty: a good read with nothing in it', (lst['failed'], lst['unavailable']['kind']), (False, ''))
    expect(f, 'empty: "No groups yet", no Retry', [i for i in _pages(chart, lst, one, 'empty')[0] if i != 'groups-read-only'], ['groups-header', 'groups-empty'])
    expect(f, 'control: the group that is there is shown', one['unavailable']['kind'], '')
    return f


def check_state_no_right_is_said_as_that(chart):
    f = []
    lst, one = _state(chart, Err(DENIED))
    expect(f, 'no right: both say denied', (lst['unavailable']['kind'], one['unavailable']['kind']), ('denied', 'denied'))
    expect(f, 'no right: no Retry, no empty list', _pages(chart, lst, one, 'denied'), (['groups-header', 'groups-unavailable'], ['group-header', 'group-unavailable']))
    return f


def check_list_without_a_service(chart):
    f = []
    bare = tbi.Chart(tbi.render(CHART_DIR))
    ra = bare.get('RESTAction', 'groups-list')
    expect(f, 'no endpoint set: nothing is dialled', ra['spec']['api'], [])
    out, dialled = resolve(bare, 'groups-list', {}, {})
    expect(f, 'no endpoint set: managed elsewhere, calm', (out['failed'], out['unavailable']['kind'], out['unavailable']['status']), (True, 'not-configured', 'info'))
    expect(f, 'no endpoint set: no call', dialled, [])
    return f


# ---------------------------------------------------------------------------------------------
# The group page

def check_detail_reads_and_shape(chart):
    f = []
    out, dialled = detail(chart, group=full_group(), people={'items': [
        {'username': 'ana', 'displayName': 'Ana R.', 'atNextSignIn': 'ruleDecides', 'removable': True},
        {'username': 'bo', 'displayName': '', 'atNextSignIn': 'stays', 'removable': True},
        {'username': 'cy', 'displayName': 'Cy', 'atNextSignIn': 'stays', 'removable': False}], 'next': 'n', 'total': 14},
        all=listing(GROUPS))
    expect(f, 'three reads of the service, the group first, then the Roles the portal made for grants, then the three of Take access away (the role bindings, the right to delete them and Roles in the namespace of the one row)', [d[0] for d in dialled], ['group', 'people', 'all', 'accessRoles', 'grantBindings', 'mayDeleteBindings', 'mayDeleteRoles'])
    expect(f, 'the group path is its id', dialled[0][1], '/identity/v1/groups/g-orders')
    expect(f, 'the people path', dialled[1][1], '/identity/v1/groups/g-orders/people?limit=100')
    expect(f, 'the name is the real name', out['group']['name'], '/projects/orders-team')
    expect(f, 'people: rule decides, removable', [(p['username'], p['ruleDecides'], p['removable']) for p in out['people']], [('ana', True, True), ('bo', False, True), ('cy', False, False)])
    expect(f, 'a cut people list is said, and the count is the group\'s own', (out['peopleCut'], out['peopleMore'], out['group']['people'], out['peopleShown']), (True, False, '14', 3))
    expect(f, 'the next page size doubles', out['peopleNext'], 6)
    expect(f, 'rules are sentences', [r['text'] for r in out['rules']], ['Everyone who signs in through Corporate sign-in with department = orders and cost-centre = cc-4410', 'Everyone who signs in through Partners'])
    expect(f, 'a rule is one sentence key with its parts as params, never glued', [(r['key'], r['params']) for r in out['rules']],
           [('app.groups.group-rules.exact-two', {'provider': 'Corporate sign-in', 'first': 'department = orders', 'second': 'cost-centre = cc-4410'}), ('app.groups.group-rules.everyone', {'provider': 'Partners'})])
    expect(f, 'a rule that decides says so', [r['decides'] for r in out['rules']], [True, False])
    expect(f, 'role bindings come before cluster role bindings, as the service lists them', [b['kind'] for b in out['boundTo']], ['RoleBinding', 'ClusterRoleBinding'])
    expect(f, 'the group inside is listed, nothing else', [g['name'] for g in out['inside']], ['/projects/orders-team/ops'])
    w = wd(chart, 'Table', 'group-people', out, {'id': 'g-orders'}, 'group-people')
    tags = [[c for c in r if c['valueKey'] == 'signin'][0] for r in w['dataSource']]
    expect(f, 'the sign-in column', [(t['stringValue'], t.get('stringValueKey', '')) for t in tags],
           [('A rule decides', 'app.groups.group-people.rule-decides'), ('—', ''), ('Set in settings', 'app.groups.note.settings')])
    expect(f, 'a person with no display name shows the username', [[c for c in r if c['valueKey'] == 'person'][0]['stringValue'] for r in w['dataSource']], ['Ana R.', 'bo', 'Cy'])
    side = wd(chart, 'Flex', 'group-side', out, {'id': 'g-orders'}, 'group-side')
    expect(f, 'side cards (what uses the group is in the left column)', ids(side['items']), ['group-details-card', 'group-rules-card', 'group-inside-card'])
    left = wd(chart, 'Flex', 'group-left', out, {'id': 'g-orders'}, 'group-left')
    expect(f, 'left column: the people, then what uses the group', ids(left['items']), ['group-people-card', 'group-bound-card'])
    expect(f, 'the body row holds the two columns', ids(wd(chart, 'Row', 'group-main', out, {'id': 'g-orders'}, 'group-main')['items']), ['group-left', 'group-side'])
    bound = wd(chart, 'Card', 'group-bound-card', out, {'id': 'g-orders'}, 'group-bound-card')
    expect(f, 'what uses it, then Give access', ids(bound['items']), ['group-bound', 'group-give-access'])
    rows = wd(chart, 'Listy', 'group-bound', out, {'id': 'g-orders'}, 'group-bound')['dataSource']
    expect(f, 'each binding links to the resources page; a cluster-scoped one through "cluster"', [(r['primary'], r['href']) for r in rows],
           [('orders-readers', '/resources/orders/rbac.authorization.k8s.io/v1/rolebindings/orders-readers'), ('orders-viewers', '/resources/cluster/rbac.authorization.k8s.io/v1/clusterrolebindings/orders-viewers')])
    expect(f, 'the kind and the place are one keyed sentence each, not glued words', [r['secondaryKey'] for r in rows], ['app.groups.group-bound.in-namespace', 'app.groups.group-bound.cluster-wide'])
    # control: a group with nothing to say draws only the details
    bare, _ = detail(chart, group=group('g-x', '/x', people=1) | {'can': {'change': True}, 'rules': [], 'boundTo': []}, all=listing([]))
    expect(f, 'control: empty sections are not drawn (what uses the group is always drawn, in the left column)', ids(wd(chart, 'Flex', 'group-side', bare, {'id': 'g-x'}, 'group-side-bare')['items']), ['group-details-card', 'group-inside-card'])
    bb = wd(chart, 'Card', 'group-bound-card', bare, {'id': 'g-x'}, 'group-bound-card-none')
    expect(f, 'a group nothing names says so and offers Give access', ids(bb['items']), ['group-bound-none', 'group-give-access'])
    return f


def check_detail_details_and_description(chart):
    f = []
    out, _ = detail(chart, group=full_group())
    d = wd(chart, 'Descriptions', 'group-details', out, {'id': 'g-orders'}, 'group-details')
    expect(f, 'details', [(i['label'], i['value']) for i in d['items']], [('Name', '/projects/orders-team'), ('Description', 'Orders'), ('People', '14'), ('Role bindings', '2')])
    nodesc = full_group()
    del nodesc['description']
    out2, _ = detail(chart, group=nodesc)
    d2 = wd(chart, 'Descriptions', 'group-details', out2, {'id': 'g-orders'}, 'group-details-nodesc')
    expect(f, 'a provider with no descriptions drops the part', [i['label'] for i in d2['items']], ['Name', 'People', 'Role bindings'])
    empty = full_group()
    empty['description'] = ''
    out3, _ = detail(chart, group=empty)
    d3 = wd(chart, 'Descriptions', 'group-details', out3, {'id': 'g-orders'}, 'group-details-empty')
    expect(f, 'an empty description keeps the part, with a dash', [(i['label'], i['value']) for i in d3['items']][1], ('Description', '—'))
    return f


def check_detail_banner_is_one_and_ordered(chart):
    f = []
    cases = [('protected', full_group(protected=True), 'app.groups.group-banner-protected.title'),
             ('settings', full_group(installation=True), 'app.groups.group-banner-settings.title'),
             ('read-only', full_group(change=False), 'app.groups.group-banner-read-only.title'),
             ('protected AND read-only: protected wins', full_group(protected=True, change=False), 'app.groups.group-banner-protected.title')]
    for label, g, key in cases:
        out, _ = detail(chart, group=g)
        items = ids(wd(chart, 'Flex', 'page-group', out, {'id': 'g-orders'}, 'page-group-' + label)['items'])
        expect(f, label + ' draws one banner', items.count('group-banner'), 1)
        expect(f, label + ' key', wd(chart, 'Alert', 'group-banner', out, {'id': 'g-orders'}, 'group-banner-' + label)['titleKey'], key)
    out, _ = detail(chart, group=full_group())
    expect(f, 'control: a changeable group has no banner', 'group-banner' in ids(wd(chart, 'Flex', 'page-group', out, {'id': 'g-orders'}, 'page-group-plain')['items']), False)
    return f


def check_detail_delete_is_disabled_with_the_true_reason(chart):
    f = []
    for label, g, off, key in [('protected', full_group(protected=True), True, 'app.groups.group-delete.disabled-protected'),
                               ('settings', full_group(installation=True), True, 'app.groups.group-delete.disabled-settings'),
                               ('read-only', full_group(change=False), True, 'app.groups.group-action.disabled-read-only'),
                               ('allowed', full_group(), False, None)]:
        out, _ = detail(chart, group=g)
        b = wd(chart, 'Button', 'group-delete', out, {'id': 'g-orders'}, 'group-delete-' + label)
        expect(f, label + ' disabled', b['disabled'], off)
        if key:
            expect(f, label + ' reason key', b['disabledReasonKey'], key)
        expect(f, label + ' reason is a sentence beside its key', bool(b['disabledReason']), True)
    out, _ = detail(chart, group=full_group())
    expect(f, 'the delete button is always in the header', 'group-delete' in ids(wd(chart, 'PageHeader', 'group-header', out, {'id': 'g-orders'}, 'group-header')['items']), True)
    expect(f, 'the title is the real name', wd(chart, 'PageHeader', 'group-header', out, {'id': 'g-orders'}, 'group-header-t')['title'], '/projects/orders-team')
    return f


def check_detail_failures(chart):
    f = []
    for label, err, kind in [('missing', Err(NOT_FOUND), 'missing'), ('denied', Err(DENIED), 'denied'), ('signed out', Err(NOT_SIGNED_IN), 'signed-out'), ('unavailable', Err(UNAVAILABLE), 'failed'), ('not configured', Err(NOT_CONFIGURED), 'not-configured')]:
        out, _ = detail(chart, group=err, people=None, all=None)
        expect(f, label, out['unavailable']['kind'], kind)
        expect(f, label + ' draws a sentence, no people', ids(wd(chart, 'Flex', 'page-group', out, {'id': 'g-orders'}, 'page-group-' + label)['items']), ['group-header', 'group-unavailable'] + (['group-retry'] if kind == 'failed' else []))
        r = wd(chart, 'Result', 'group-unavailable', out, {'id': 'g-orders'}, 'group-unavailable-' + label)
        expect(f, label + ' has a key for title and body', bool(r['titleKey']) and bool(r['subTitleKey']), True)
        if kind == 'signed-out':
            expect(f, 'a 401 says the session ended, not that the right is missing', (r['titleKey'], r['subTitleKey']), ('app.groups.unavailable-signed-out.title', 'app.groups.unavailable-signed-out.body'))
    expect(f, 'a missing group is a calm info, not a warning', detail(chart, group=Err(NOT_FOUND), people=None, all=None)[0]['unavailable']['status'], 'info')
    return f


def check_people_that_were_not_read_are_not_an_empty_group(chart):
    """The group and its people are two reads. The group can be read (its count is on the page) while the people list is not: the card must then say it
    could not read, never "No one is in this group yet". Controls: a list that WAS read and is empty still says so; a list that was read shows the table."""
    f = []
    g = full_group()
    for label, err, key in (('unreachable', Err(UNAVAILABLE), 'app.groups.group-people.unread-body-unreachable'), ('denied', Err(DENIED), 'app.groups.group-people.unread-denied')):
        out, _ = detail(chart, group=g, people=err)
        expect(f, label + ': flagged unread', out['peopleUnread'], True)
        expect(f, label + ': the card draws the unread sentence, not the empty one and not the table', [i for i in ids(wd(chart, 'Card', 'group-people-card', out, {'id': 'g-orders'}, 'gp-' + label)['items']) if i in ('group-people-unread', 'group-people-empty', 'group-people')], ['group-people-unread'])
        r = wd(chart, 'Result', 'group-people-unread', out, {'id': 'g-orders'}, 'gpu-' + label)
        expect(f, label + ': title and body keys', (r['titleKey'], r['subTitleKey']), ('app.groups.group-people.unread-title', key))
    out, _ = detail(chart, group=g, people={'items': [], 'next': '', 'total': 0})
    expect(f, 'control: a list that was read and is empty is not unread', out['peopleUnread'], False)
    expect(f, 'control: it still says "No one is in this group yet"', [i for i in ids(wd(chart, 'Card', 'group-people-card', out, {'id': 'g-orders'}, 'gp-empty')['items']) if i in ('group-people-unread', 'group-people-empty', 'group-people')], ['group-people-empty'])
    out, _ = detail(chart, group=g, people={'items': [{'id': 'u1', 'username': 'maria', 'displayName': 'Maria'}], 'next': '', 'total': 1})
    expect(f, 'control: a list with people shows the table', [i for i in ids(wd(chart, 'Card', 'group-people-card', out, {'id': 'g-orders'}, 'gp-table')['items']) if i in ('group-people-unread', 'group-people-empty', 'group-people')], ['group-people'])
    out, _ = detail(chart, group=Err(UNAVAILABLE), people=Err(UNAVAILABLE), all=None)
    expect(f, 'when the group itself was not read the whole-page sentence rules (people unread is not added)', out['peopleUnread'], False)
    return f


def check_detail_malformed_id_dials_nothing(chart):
    f = []
    for bad in ['', '../x', 'a/b', 'a?b=c', 'a b', 'x' * 65, '%2e%2e', '.', '..', 'a.b', 'a_b', 'a~b']:
        out, dialled = resolve(chart, 'groups-detail', {'group': full_group()}, {'id': bad})
        expect(f, f'id {bad!r:.20} dials nothing', dialled, [])
    _, ok = resolve(chart, 'groups-detail', {'group': full_group()}, {'id': 'a1B2-c3d4-e'})
    expect(f, 'control: an id the service accepts (letters, digits, hyphens, at most 64) dials the three reads, the one of the Roles and the three of Take access away', len(ok), 7)
    _, none = resolve(chart, 'groups-detail', {}, {})
    expect(f, 'no id at all dials nothing', none, [])
    return f


def check_contract_1_6_shapes(chart):
    f = []
    # people in the list: exact up to 100, then 100 with peopleMore
    big = group('g-big', '/everyone', people=100, peopleMore=True)
    out = listed(chart, items=[big, group('g-s', '/small', people=7)])
    expect(f, 'list: peopleMore comes from the service', [(r['people'], r['peopleMore']) for r in out['rows']], [('100', True), ('7', False)])
    w = wd(chart, 'Table', 'groups-table', out, {}, 'groups-table-more')
    c = [x for x in w['dataSource'][0] if x['valueKey'] == 'people'][0]
    expect(f, 'list: more than 100, keyed with the count', (c['stringValue'], c['stringValueKey'], c['stringValueParams']), ('more than 100', 'app.groups.table.people-more', {'count': 100}))
    c2 = [x for x in w['dataSource'][1] if x['valueKey'] == 'people'][0]
    expect(f, 'control: an exact count is plain', (c2['stringValue'], 'stringValueKey' in c2), ('7', False))
    # a group's own page: exact up to 10,000, then 10000 with peopleMore
    g = full_group()
    g['people'] = 10000
    g['peopleMore'] = True
    o, _ = detail(chart, group=g, people={'items': [], 'next': 'n', 'total': 10000, 'peopleMore': True})
    d = wd(chart, 'Descriptions', 'group-details', o, {'id': 'g-orders'}, 'group-details-capped')
    pv = [i for i in d['items'] if i['label'] == 'People'][0]
    expect(f, 'group page: more than 10,000, keyed', (pv['value'], pv['valueKey'], pv['valueParams']), ('more than 10000', 'app.groups.table.people-more', {'count': 10000}))
    al = wd(chart, 'Alert', 'group-people-more', o, {'id': 'g-orders'}, 'group-people-more-capped')
    expect(f, 'the cut list says how many it shows of how many', al['descriptionKey'], 'app.groups.group-people.more-body-capped')
    # rules: every shape and count is one sentence key
    def rl(match, conds):
        gg = full_group()
        gg['rules'] = [{'provider': {'name': 'c', 'displayName': 'Corp'}, 'conditions': [{'attribute': a, 'value': v} for a, v in conds], 'match': match, 'decides': False}]
        return detail(chart, group=gg)[0]['rules'][0]
    expect(f, 'exact, one', rl('exact', [('a', '1')])['key'], 'app.groups.group-rules.exact-one')
    expect(f, 'pattern, one', rl('pattern', [('a', 'x.*')])['key'], 'app.groups.group-rules.pattern-one')
    expect(f, 'pattern, two', rl('pattern', [('a', 'x.*'), ('b', 'y')])['key'], 'app.groups.group-rules.pattern-two')
    many = rl('exact', [('a', '1'), ('b', '2'), ('c', '3')])
    expect(f, 'three conditions are listed in one param, not glued into a sentence', (many['key'], many['params']['count'], many['params']['conditions']), ('app.groups.group-rules.many-exact', 3, 'a: 1; b: 2; c: 3'))
    expect(f, 'everyone has no conditions in it', rl('everyone', [])['key'], 'app.groups.group-rules.everyone')
    expect(f, 'a rule with no condition at all reads as everyone, not as an empty sentence', rl('exact', [])['key'], 'app.groups.group-rules.everyone')
    return f


def check_when_a_change_takes_effect(chart):
    f = []
    for sec, key, count in [(3600, 'app.groups.effect.hours', 1), (7200, 'app.groups.effect.hours', 2), (90, 'app.groups.effect.minutes', 2), (0, 'app.groups.effect.unknown', None)]:
        raw = listing()
        if sec:
            raw['effectiveWithinSeconds'] = sec
        out = listed_raw(chart, raw)
        expect(f, f'list {sec}s: key', out['effect']['key'], key)
        expect(f, f'list {sec}s: count comes from the service', out['effect']['params'].get('count'), count)
        d, _ = detail(chart, group=full_group(), all=raw)
        expect(f, f'group {sec}s: same', d['effect']['key'], key)
    # the number is never a constant: 3600 and 7200 differ, and the sentence says the hour(s) from the answer
    one = listed_raw(chart, dict(listing(), effectiveWithinSeconds=3600))['effect']['text']
    two = listed_raw(chart, dict(listing(), effectiveWithinSeconds=7200))['effect']['text']
    expect(f, 'text 1 hour', one, 'Takes effect the next time this person signs in, and within 1 hour at the latest.')
    expect(f, 'text 2 hours', two, 'Takes effect the next time this person signs in, and within 2 hours at the latest.')
    expect(f, 'no number, no time named', listed_raw(chart, listing())['effect']['text'], 'Takes effect the next time this person signs in.')
    return f


def check_more_people_asks_for_a_bigger_page(chart):
    f = []
    people = {'items': [{'id': f'p{i}', 'username': f'u{i}'} for i in range(100)], 'next': 'x', 'total': 450}
    out, dialled = detail(chart, group=full_group(), people=people)
    expect(f, 'default page size is 100', dialled[1][1], '/identity/v1/groups/g-orders/people?limit=100')
    expect(f, 'the next size doubles', (out['peopleCut'], out['peopleNext']), (True, 200))
    b = wd(chart, 'Button', 'group-people-show-more', out, {'id': 'g-orders'}, 'group-people-show-more')
    expect(f, 'the button reopens the page with the bigger size', b['actions']['navigate'][0]['path'], '/groups/g-orders?pageSize=200')
    _, d2 = resolve(chart, 'groups-detail', {'group': full_group()}, {'id': 'g-orders', 'pageSize': '200'})
    expect(f, 'pageSize=200 is asked of the service', d2[1][1], '/identity/v1/groups/g-orders/people?limit=200')
    for bad, want in [('5000', 500), ('0', 100), ('abc', 100), ('-1', 100), ('9999999', 100)]:
        _, dd = resolve(chart, 'groups-detail', {'group': full_group()}, {'id': 'g-orders', 'pageSize': bad})
        expect(f, f'pageSize={bad} is clamped', dd[1][1], f'/identity/v1/groups/g-orders/people?limit={want}')
    full = {'items': [{'id': f'p{i}', 'username': f'u{i}'} for i in range(500)], 'next': 'x', 'total': 900}
    o2, _ = detail(chart, group=full_group(), people=full)
    expect(f, 'at 500 there is no bigger page, and the page still says it is cut', (o2['peopleCut'], o2['peopleNext']), (True, 0))
    o3, _ = detail(chart, group=full_group(), people={'items': [{'id': 'p', 'username': 'u'}], 'next': '', 'total': 1})
    expect(f, 'control: a complete list is not cut', (o3['peopleCut'], o3['peopleNext']), (False, 0))
    return f


def check_give_access_is_for_this_group_only(chart):
    f = []
    import json as _json
    for label, g in [('plain', full_group()), ('protected', full_group(protected=True)), ('settings', full_group(installation=True)), ('read-only', full_group(change=False))]:
        out, _ = detail(chart, group=g)
        bound = wd(chart, 'Card', 'group-bound-card', out, {'id': 'g-orders'}, 'group-bound-card-' + label)
        expect(f, f'{label}: Give access is drawn (giving rights is not a change to the group)', 'group-give-access' in ids(bound['items']), True)
    out, _ = detail(chart, group=full_group())
    form = tbi.resolved_widget(chart, 'Form', 'group-give-access', out, {'id': 'g-orders'}, 'group-give-access')['spec']['widgetData']
    schema = _json.loads(form['stringSchema'])
    expect(f, 'the form asks only the namespace and the preset: no subject field to edit', sorted(schema['properties']), ['preset', 'targetNamespace'])
    expect(f, 'presets', schema['properties']['preset']['enum'], ['viewer', 'operator', 'editor'])
    ops = form['actions']['rest'][0]['ops']
    name = out['group']['accessName']
    expect(f, 'names are DNS-safe, at most 63', bool(re.fullmatch(r'krateo-grant-group-[a-z0-9-]*[a-z0-9]', name)) and len(name) <= 63, True)
    RN = {'name': 'metadata.name', 'value': '${ "' + name + '-" + .json.preset }'}
    expect(f, 'four writes: the Role three ways (as is, different, unreadable) and the RoleBinding', [o['resourceRefId'] for o in ops], ['create-role', 'create-role-different', 'create-role-unreadable', 'create-rolebinding'])
    expect(f, 'the RoleBinding has the group name; every Role and the roleRef take it with -<preset>, written at submit from the form',
           ([o['payloadToOverride'][2] for o in ops[:3]], ops[3]['payload']['metadata']['name'], ops[3]['payloadToOverride'][1]),
           ([RN] * 3, name, {'name': 'roleRef.name', 'value': '${ "' + name + '-" + .json.preset }'}))
    expect(f, 'only the Role "as is" counts a 409 as done; the others and the binding never do', [o.get('okStatuses') for o in ops], [['409'], None, None, None])
    expect(f, 'the subject is the group, by its exact real name', ops[3]['payload']['subjects'], [{'apiGroup': 'rbac.authorization.k8s.io', 'kind': 'Group', 'name': '/projects/orders-team'}])
    expect(f, 'all four objects carry valid labels', [o['payload']['metadata']['labels'] for o in ops], [{'krateo.io/managed-by': 'portal-access', 'krateo.io/subject-kind': 'Group', 'krateo.io/subject': out['group']['accessLabels']['krateo.io/subject']}] * 4)
    expect(f, 'all four say in full whom they are for', [o['payload']['metadata']['annotations'] for o in ops], [{'krateo.io/subject-kind': 'Group', 'krateo.io/subject-name': '/projects/orders-team'}] * 4)
    expect(f, 'only the namespace and the rules come from the form', [[o['name'] for o in op['payloadToOverride']] for op in ops], [['metadata.namespace', 'rules', 'metadata.name']] * 3 + [['metadata.namespace', 'roleRef.name']])
    # names: no collision between names that differ only in punctuation, no leading hyphen
    a, _ = detail(chart, gid='ida111111', group=dict(full_group(), id='ida111111', name='/a/b'))
    b, _ = detail(chart, gid='idb222222', group=dict(full_group(), id='idb222222', name='/a-b'))
    expect(f, 'two groups differing only in punctuation get different names', a['group']['accessName'] != b['group']['accessName'], True)
    expect(f, 'no leading slash survives into the name', a['group']['accessName'].startswith('krateo-grant-group-a-b-'), True)
    long = detail(chart, gid='idc333333', group=dict(full_group(), id='idc333333', name='/' + '/'.join(['segment-' + str(i) for i in range(12)])))[0]['group']['accessName']
    expect(f, 'a long name is cut to a valid one', bool(re.fullmatch(r'krateo-grant-group-[a-z0-9-]+', long)) and len(long + '-operator') <= 63 and not long.endswith('-'), True)
    conf = form['actions']['rest'][0]['confirmation']
    expect(f, 'the confirmation names the group and says when it counts', (conf['titleParams'], conf['alert']['messageKey']), ({'name': '/projects/orders-team'}, 'app.groups.group-access.confirm-when'))
    # the refusals: which right is missing
    cases = form['actions']['rest'][0]['errorMessageCases']
    def pick(status, message):
        for c in cases:
            if c.get('status') not in (None, str(status)):
                continue
            if 'when' in c and not tbi.jq(c['when'][2:-1], {'response': {'message': message}}):
                continue
            return c['key']
    rb = 'rolebindings.rbac.authorization.k8s.io is forbidden: User \"u\" cannot create resource \"rolebindings\" in API group \"rbac.authorization.k8s.io\" in the namespace \"orders\"'
    ro = 'roles.rbac.authorization.k8s.io is forbidden: User \"u\" cannot create resource \"roles\" in API group \"rbac.authorization.k8s.io\" in the namespace \"orders\"'
    expect(f, '403 on role bindings says so', pick(403, rb), 'app.groups.group-access.denied-rolebindings')
    expect(f, '403 on roles says so', pick(403, ro), 'app.groups.group-access.refused-role')
    expect(f, '403 otherwise is general', pick(403, 'forbidden'), 'app.groups.group-access.denied')
    expect(f, '404 is a namespace that does not exist', pick(404, ''), 'app.groups.group-access.no-namespace')
    expect(f, '409 is a repeat', pick(409, ''), 'app.groups.group-access.exists')
    # F3: a Role left behind by a try whose binding was refused is not an error: the Role's create counts a 409 as done (okStatuses), so only the
    # binding's 409 is ever shown, and it alone says the group already has access
    expect(f, '409 says the group already has access (only the binding can get here)', pick(409, 'rolebindings.rbac.authorization.k8s.io \"krateo-access-x-1\" already exists'), 'app.groups.group-access.exists')
    expect(f, 'no case speaks of a left-over role any more', [c['key'] for c in cases if 'left-over' in c['key']], [])
    return f


ID = {'id': 'g-orders'}


def svc(chart, kind, name, out, extras=ID, label=None):
    w = tbi.resolved_widget(chart, kind, name, out, extras, label or name)['spec']['widgetData']
    return w, w['actions']['service']


def check_one_number_per_page(chart):
    """The group's own `people` and the people call's `total` are the same count read by two calls, and can differ by one. The page of ONE group shows `total` from the
    people call when it is there, else `people`: the header's number, the confirmation, the number DELETE confirms and the "last person" check all use that one number.
    Neither there: no number, never 0, and Delete is off."""
    f = []
    def num(out):
        d = wd(chart, 'Descriptions', 'group-details', out, ID, 'gd-number')
        row = [i for i in d['items'] if i.get('labelKey') == 'app.groups.group-details.people'][0]
        return row['value']
    g = full_group()          # people = 14
    for label, people, want in (('the people call says 13', {'items': [], 'next': '', 'total': 13}, '13'), ('the people call has no total', {'items': [], 'next': ''}, '14'), ('both say 14', {'items': [], 'next': '', 'total': 14}, '14')):
        out, _ = detail(chart, group=g, people=people)
        expect(f, label + ': the number on the page', out['group']['people'], want)
        expect(f, label + ': the header shows it', num(out), want)
        a = svc(chart, 'Button', 'group-delete', out, label='gd-' + label)[1][0]
        expect(f, label + ': the confirmation counts it and DELETE confirms it', (a['confirmation']['messageParams'], a['query']), ({'count': int(want)}, {'people': want}))
    # nothing: no number, never 0
    nog = full_group(); del nog['people']
    out, _ = detail(chart, group=nog, people={'items': [], 'next': ''})
    expect(f, 'neither number: no number on the page, count not known', (out['group']['people'], out['group']['countKnown']), ('', False))
    expect(f, 'neither number: the header shows a dash, not 0', num(out), '—')
    b = wd(chart, 'Button', 'group-delete', out, ID, 'gd-none')
    expect(f, 'neither number: Delete is off with its own reason', (b['disabled'], b['disabledReasonKey']), (True, 'app.groups.group-delete.disabled-no-count'))
    # only the people call has it
    out, _ = detail(chart, group=nog, people={'items': [], 'next': '', 'total': 5})
    expect(f, 'only the people call has the number: it is used', (out['group']['people'], out['group']['countKnown']), ('5', True))
    return f


def check_the_groups_below_that_could_not_be_read_are_said(chart):
    """`inside` (and what blocks a delete) come from the list of ALL groups. When that read failed the page names fewer obstacles than there are: it says so, and Delete is
    not offered as harmless. Control: a read that worked leaves Delete on."""
    f = []
    g = full_group()
    out, _ = detail(chart, group=g, all=Err(UNAVAILABLE))
    expect(f, 'a failed read of all groups: flagged', (out['insideUnread'], out['group']['insideUnread']), (True, True))
    b = wd(chart, 'Button', 'group-delete', out, ID, 'gd-inside-unread')
    expect(f, 'Delete is off, with its own sentence: the groups inside could not be read', (b['disabled'], b['disabledReasonKey']), (True, 'app.groups.group-delete.disabled-inside-unread'))
    fl = wd(chart, 'Flex', 'page-group', dict(out, refused='in_use'), dict(ID, refused='in_use@1'), 'pg-inside-unread')
    expect(f, 'after a refused delete the blocked banner is drawn even with nothing listed', 'group-delete-blocked' in ids(fl['items']), True)
    al = wd(chart, 'Alert', 'group-delete-blocked', dict(out, refused='in_use'), dict(ID, refused='in_use@1'), 'gdb-inside-unread')
    expect(f, 'and says it could not be read, after what it can list', [i.get('textKey') for i in al['rowItems']][-1], 'app.groups.unavailable-failed.body')
    out, _ = detail(chart, group=g, all=dict(listing(), effectiveWithinSeconds=3600))
    expect(f, 'control: all groups read: not flagged, Delete on', (out['insideUnread'], wd(chart, 'Button', 'group-delete', out, ID, 'gd-inside-read')['disabled']), (False, False))
    return f


def check_delete_sends_the_confirmed_number(chart):
    f = []
    g = full_group()
    out, _ = detail(chart, group=g)
    w, acts = svc(chart, 'Button', 'group-delete', out)
    a = acts[0]
    expect(f, 'DELETE on the group by its id, to the groups service', (a['service'], a['method'], a['path']), ('groups', 'DELETE', '/${id}'))
    expect(f, 'people = the number the person saw', (a['query'], a['confirmation']['messageParams']), ({'people': '14'}, {'count': 14}))
    expect(f, 'the confirmation says the effect, built from the service number', a['confirmation']['alert']['messageKey'], 'app.groups.effect-group.hours')
    expect(f, 'where it leads', a['onSuccessNavigateTo'], '/groups')
    expect(f, 'bindings that stand in the way link to the resources page, cluster-wide through "cluster"',
           [(c['reason'], c.get('split'), c.get('parts'), c['path']) for c in a['causeLinks']],
           [('RoleBinding', '/', ['namespace', 'name'], '/resources/${namespace}/rbac.authorization.k8s.io/v1/rolebindings/${name}'), ('ClusterRoleBinding', None, None, '/resources/cluster/rbac.authorization.k8s.io/v1/clusterrolebindings/${field}')])
    expect(f, 'a group inside (named by its real name) and a rule have no link: shown as text', [c['reason'] for c in a['causeLinks'] if c['reason'] in ('Group', 'Rule')], [])
    big = full_group()
    big['people'] = 10000
    big['peopleMore'] = True
    out2, _ = detail(chart, group=big)
    wl = wd(chart, 'Button', 'group-delete', out2, ID, 'group-delete-too-large')
    expect(f, 'a group with more than 10,000 people can\'t be deleted here: off, with its reason', (wl['disabled'], wl['disabledReasonKey']), (True, 'app.groups.group-delete.disabled-too-large'))
    expect(f, 'and the "more than" confirmation is gone', 'confirm-message-capped' in repr(out2['deleteConfirmation']), False)
    exact = full_group()
    exact['people'] = 10000
    exact['peopleMore'] = False
    oe, _ = detail(chart, group=exact)
    expect(f, 'control: exactly 10,000 (no peopleMore) can still be deleted, sending 10000', (wd(chart, 'Button', 'group-delete', oe, ID, 'group-delete-10000')['disabled'], svc(chart, 'Button', 'group-delete', oe, label='group-delete-10000b')[1][0]['query']), (False, {'people': '10000'}))
    one = full_group()
    one['people'] = 0
    out3, _ = detail(chart, group=one)
    expect(f, 'an empty group sends 0, not nothing', svc(chart, 'Button', 'group-delete', out3, label='group-delete-0')[1][0]['query'], {'people': '0'})
    nopeople = full_group()
    del nopeople['people']
    out4, _ = detail(chart, group=nopeople)
    wnc = wd(chart, 'Button', 'group-delete', out4, ID, 'group-delete-nocount')
    expect(f, 'no count from the service: nobody can confirm how many lose access, so Delete is off with its own reason', (wnc['disabled'], wnc['disabledReasonKey']), (True, 'app.groups.group-delete.disabled-no-count'))
    expect(f, 'control: a count of exactly 0 can be deleted', wd(chart, 'Button', 'group-delete', out3, ID, 'group-delete-zero-on')['disabled'], False)
    nopc = full_group(protected=True)
    del nopc['people']
    expect(f, 'control: the protected reason still comes first when there is no count', wd(chart, 'Button', 'group-delete', detail(chart, group=nopc)[0], ID, 'group-delete-nocount-protected')['disabledReasonKey'], 'app.groups.group-delete.disabled-protected')
    return f


def check_people_changes(chart):
    f = []
    people = {'items': [{'id': 'p-ana', 'username': 'ana', 'displayName': 'Ana', 'atNextSignIn': 'ruleDecides', 'removable': True},
                        {'id': 'p-bo', 'username': 'bo', 'displayName': '', 'atNextSignIn': 'stays', 'removable': True},
                        {'id': 'p-cy', 'username': 'cy', 'displayName': '', 'atNextSignIn': 'stays', 'removable': False}], 'next': '', 'total': 3}
    out, _ = detail(chart, group=full_group(), people=people)
    w, acts = svc(chart, 'Table', 'group-people', out)
    a = acts[0]
    expect(f, 'remove is DELETE on the person by the provider id: no username in the address', (a['method'], a['path']), ('DELETE', '/${id}/people/${personId}'))
    expect(f, 'the row says whether a rule decides, for one sentence with a select', a['confirmation']['messageParams'], {'name': '${username}', 'decides': '${decides}', 'self': '${self}', 'last': '${last}', 'group': '${groupName}'})
    expect(f, 'the effect is said in the confirmation', a['confirmation']['alert']['messageKey'], 'app.groups.effect.hours')
    cells = [{c['valueKey']: c['stringValue'] for c in r} for r in w['dataSource']]
    expect(f, 'each row carries the ids the action reads', [(c['personId'], c['decides'], c['locked'], c['lockKey']) for c in cells],
           [('p-ana', 'yes', 'false', ''), ('p-bo', 'no', 'false', ''), ('p-cy', 'no', 'true', 'app.groups.group-people.locked-settings')])
    expect(f, 'the row action is off by the row, with its own reason', [(r['disabledWhenKey'], r['disabledReasonKeyField']) for r in w['rowActions']], [('locked', 'lockKey')])
    # off for everyone: protected, read-only (the group's reason first, then the person's)
    for label, g, key in [('protected', full_group(protected=True), 'app.groups.group-people.locked-protected'), ('read-only', full_group(change=False), 'app.groups.group-people.locked-read-only')]:
        o, _ = detail(chart, group=g, people=people)
        ww = wd(chart, 'Table', 'group-people', o, ID, 'group-people-' + label)
        expect(f, label + ': every Remove is off, with the group\'s reason', sorted({[c for c in r if c['valueKey'] == 'lockKey'][0]['stringValue'] for r in ww['dataSource']}), [key])
    # a group the installation sets: people can be managed, only the put-back ones are off
    o, _ = detail(chart, group=full_group(installation=True), people=people)
    ww = wd(chart, 'Table', 'group-people', o, ID, 'group-people-settings')
    expect(f, 'settings group: people are manageable, the put-back person is not', [[c for c in r if c['valueKey'] == 'locked'][0]['stringValue'] for r in ww['dataSource']], ['false', 'false', 'true'])
    # add
    w2, acts2 = svc(chart, 'Form', 'group-add-person-form', out)
    b = acts2[0]
    expect(f, 'add is POST on the people of the group, the username in the BODY', (b['method'], b['path'], 'payload' in b, [(o['name'], o['value']) for o in b['payloadToOverride']]), ('POST', '/${id}/people', False, [('username', '${ .json.username }')]))
    conf = b['confirmation']
    expect(f, 'add: a rule that decides at every sign-in warns before the click', conf['alert']['messageKey'], 'app.groups.group-add.rule-warning')
    expect(f, 'add: and the effect is the message', conf['messageKey'], 'app.groups.effect.hours')
    plain = full_group()
    plain['rules'] = [dict(r, decides=False) for r in plain['rules']]
    o3, _ = detail(chart, group=plain)
    expect(f, 'control: no deciding rule, no warning', 'alert' in svc(chart, 'Form', 'group-add-person-form', o3, label='group-add-nodecide')[1][0]['confirmation'], False)
    for label, g, off in [('plain', full_group(), False), ('protected', full_group(protected=True), True), ('read-only', full_group(change=False), True), ('settings', full_group(installation=True), False)]:
        o, _ = detail(chart, group=g)
        expect(f, f'Add person, {label}: off={off}', wd(chart, 'Button', 'group-add-person', o, ID, 'group-add-person-' + label)['disabled'], off)
    return f


def check_create_and_describe(chart):
    f = []
    out, _ = listed(chart), None
    w, acts = svc(chart, 'Form', 'groups-create-form', out, {}, 'groups-create-form')
    a = acts[0]
    expect(f, 'create is POST on the collection, with no path', (a['method'], 'path' in a), ('POST', False))
    expect(f, 'create: top level, the name and the description come from the form', ('payload' in a, [o['name'] for o in a['payloadToOverride']]), (False, ['parentId', 'name', 'description']))
    expect(f, 'create opens the new group by the id the service answered', a['onSuccessNavigateTo'], '${ "/groups/" + .response.id }')
    d, _ = detail(chart, group=full_group())
    w2, a2 = svc(chart, 'Form', 'group-create-inside-form', d)
    expect(f, 'inside: the parent is THIS group, taken from the page, named in payloadToOverride (a service action has no payload)', ('payload' in a2[0], [(o['name'], o['value']) for o in a2[0]['payloadToOverride']][:1]), (False, [('parentId', 'g-orders')]))
    w3, a3 = svc(chart, 'Form', 'group-describe-form', d)
    expect(f, 'describe is PATCH on the group, the description and nothing else', (a3[0]['method'], a3[0]['path'], 'payload' in a3[0], [o['name'] for o in a3[0]['payloadToOverride']]), ('PATCH', '/${id}', False, ['description']))
    expect(f, 'describe prefills the current description', w3['initialValues'], {'description': 'Orders'})
    nod = full_group()
    del nod['description']
    d2, _ = detail(chart, group=nod)
    expect(f, 'a provider with no descriptions: no Edit description', 'group-describe' in ids(wd(chart, 'Card', 'group-details-card', d2, ID, 'group-details-card-nodesc')['items']), False)
    expect(f, 'control: with descriptions it is there', 'group-describe' in ids(wd(chart, 'Card', 'group-details-card', d, ID, 'group-details-card-desc')['items']), True)
    for label, g, off in [('plain', full_group(), False), ('settings', full_group(installation=True), True), ('protected', full_group(protected=True), True), ('read-only', full_group(change=False), True)]:
        o, _ = detail(chart, group=g)
        expect(f, f'Edit description, {label}: off={off}', wd(chart, 'Button', 'group-describe', o, ID, 'group-describe-' + label)['disabled'], off)
    for label, g, off in [('plain', full_group(), False), ('settings', full_group(installation=True), False), ('protected', full_group(protected=True), True)]:
        o, _ = detail(chart, group=g)
        expect(f, f'Create inside, {label}: off={off}', wd(chart, 'Button', 'group-create-inside', o, ID, 'group-create-inside-' + label)['disabled'], off)
    return f


def check_a_leftover_role_is_compared_before_it_is_reused(chart):
    """Give access reuses a Role of its name only when the Role holds exactly the level's rules. The page reads the Roles the portal made for grants (as the
    caller) and the form chooses, by namespace and level, between reusing (409 counts as done), refusing as different and refusing as unreadable. A Role with one verb
    too many must turn this red if the comparison is taken out; the control below is the same Role with the right verbs."""
    f = []
    out0, dialled = detail(chart, group=full_group(), roles=lambda path: {'items': []})
    name = out0['group']['accessName']
    form0 = tbi.resolved_widget(chart, 'Form', 'group-give-access', out0, ID, 'give-access-roles-0')['spec']['widgetData']
    rules_expr = [o for o in form0['actions']['rest'][0]['ops'][0]['payloadToOverride'] if o['name'] == 'rules'][0]['value'][2:-1]
    rules = {p: tbi.jq(rules_expr, {'json': {'preset': p}}) for p in ('viewer', 'operator', 'editor')}
    expect(f, 'the three levels have three different sets of rules', len({json.dumps(v, sort_keys=True) for v in rules.values()}), 3)
    expect(f, 'the page reads the Roles the portal made for grants, once, as the caller', sorted(p for n, p in dialled if n == 'accessRoles'),
           ['/apis/rbac.authorization.k8s.io/v1/roles?labelSelector=krateo.io%2Fmanaged-by%3Dportal-access'])
    expect(f, 'no group id, nothing dialled', [p for n, p in resolve(chart, 'groups-detail', {'group': dict(full_group(), id='')}, {'id': 'g-orders'})[1] if n == 'accessRoles'], [])

    def role(ns, preset, rl):
        return {'metadata': {'name': name + '-' + preset, 'namespace': ns}, 'rules': rl}

    def answer(*existing):
        return lambda path: {'items': list(existing)}

    def verdict(out, ns, preset):
        form = tbi.resolved_widget(chart, 'Form', 'group-give-access', out, ID, f'give-access-{ns}-{preset}')['spec']['widgetData']
        res = []
        for op in form['actions']['rest'][0]['ops'][:3]:
            res.append(bool(tbi.jq(op['when'][2:-1], {'json': {'targetNamespace': ns, 'preset': preset}})))
        return res          # [reuse, refuse as different, refuse as unreadable]

    def shuffled(rl):
        return [dict(r, verbs=list(reversed(r['verbs'])), resources=list(reversed(r['resources']))) for r in reversed(rl)]

    viewer = rules['viewer']
    out, _ = detail(chart, group=full_group(), roles=answer())
    expect(f, 'no Role there: the form creates it', (out['group']['access'], verdict(out, 'orders', 'viewer')), ({'unreadable': False, 'different': []}, [True, False, False]))
    out, _ = detail(chart, group=full_group(), roles=answer(role('orders', 'viewer', shuffled(viewer))))
    expect(f, 'CONTROL: the same rules in another order are the level\'s: reused', (out['group']['access']['different'], verdict(out, 'orders', 'viewer')), ([], [True, False, False]))
    wrong = [dict(viewer[0], verbs=viewer[0]['verbs'] + ['delete'])] + viewer[1:]
    out, _ = detail(chart, group=full_group(), roles=answer(role('orders', 'viewer', wrong)))
    expect(f, 'ONE VERB TOO MANY: different, and the set stops (the Role is sent without okStatuses, so its 409 is the answer)', ([d['key'] for d in out['group']['access']['different']], verdict(out, 'orders', 'viewer')), (['orders/viewer'], [False, True, False]))
    expect(f, 'the same Role does not touch another namespace or another level', (verdict(out, 'billing', 'viewer'), verdict(out, 'orders', 'operator')), ([True, False, False], [True, False, False]))
    for label, rl in (('a resource name', [dict(viewer[0], resourceNames=['x'])] + viewer[1:]), ('another level\'s rules', rules['editor']), ('no rules', []), ('a missing rule', viewer[:-1] if len(viewer) > 1 else [dict(viewer[0], resources=[])])):
        out, _ = detail(chart, group=full_group(), roles=answer(role('orders', 'viewer', rl)))
        expect(f, f'different: {label}', verdict(out, 'orders', 'viewer'), [False, True, False])
    out, _ = detail(chart, group=full_group(), roles=lambda path: Err({'code': 403, 'message': 'forbidden'}))
    expect(f, 'unreadable: nothing is reused (the Role is sent without okStatuses; a Role already there stops the set)', (out['group']['access']['unreadable'], verdict(out, 'orders', 'viewer')), (True, [False, False, True]))
    out, _ = detail(chart, group=full_group(), roles=lambda path: Err({'code': 500, 'message': 'x'}))
    expect(f, 'unreadable by any other error too', verdict(out, 'orders', 'viewer'), [False, False, True])
    # the two sentences that stop the set
    ops = form0['actions']['rest'][0]['ops']
    expect(f, 'the two refusals are on the Role\'s 409 and name the Role and the namespace', [(o['errorMessageCases'][0]['status'], o['errorMessageCases'][0]['key'], sorted(o['errorMessageCases'][0]['params'])) for o in ops[1:3]],
           [('409', 'app.groups.group-access.role-different', ['name', 'namespace']), ('409', 'app.groups.group-access.role-unreadable', ['name', 'namespace'])])
    expect(f, 'the Role in the sentence is the one the form makes', [o['errorMessageCases'][0]['params']['name'] for o in ops[1:3]], ['${ "' + name + '-" + .json.preset }'] * 2)
    return f


def check_every_refusal_has_its_sentence(chart):
    f = []
    forms = [('Form', 'groups-create-form', {}), ('Form', 'group-describe-form', ID), ('Form', 'group-add-person-form', ID), ('Button', 'group-delete', ID), ('Table', 'group-people', ID)]
    out_l, out_d = listed(chart), detail(chart, group=full_group())[0]
    lists = []
    for kind, name, ex in forms:
        a = chart.get(kind, name)['spec']['widgetData']['actions']['service'][0]
        lists.append(a['errorMessageCases'])
        expect(f, f'{name}: the service is the groups one, and only DELETE/POST/PATCH', (a['service'], a['method'] in ('POST', 'PATCH', 'DELETE')), ('groups', True))
        expect(f, f'{name}: no username in the address', 'username' in a.get('path', ''), False)
    expect(f, 'every action shares ONE list of refusals', all(c == lists[0] for c in lists), True)
    cases = lists[0]
    def pick(status, message, causes=()):
        for c in cases:
            if c.get('status') not in (None, str(status)):
                continue
            if 'when' in c and not tbi.jq(c['when'][2:-1], {'response': {'message': message, 'details': {'causes': list(causes)}}}):
                continue
            return c['key']
    T = [(409, 'in_use: x', [{'reason': 'RoleBinding'}], 'app.groups.refusal.in-use'), (409, 'in_use: x', [{'reason': 'Rule'}, {'reason': 'Group'}], 'app.groups.refusal.in-use'),
         (409, 'people_changed: x', [{'field': 'people', 'message': '9'}], 'app.groups.refusal.people-changed'), (409, 'already_exists: x', [], 'app.groups.refusal.already-exists'),
         (403, 'protected_group: x', [], 'app.groups.refusal.protected'), (403, 'from_installation_settings: x', [], 'app.groups.refusal.from-settings'),
         (403, 'wrong_origin: x', [], 'app.groups.refusal.wrong-origin'), (403, 'not_an_administrator: x', [], 'app.groups.refusal.not-admin'),
         (404, 'person_not_found: x', [], 'app.groups.refusal.person-not-found'), (404, 'not_found: x', [], 'app.groups.refusal.not-found'),
         (422, 'invalid_name: x', [], 'app.groups.refusal.invalid-name-or-depth'), (400, 'bad_request: x', [], 'app.groups.refusal.bad-request'),
         (401, 'not_signed_in: x', [], 'app.groups.refusal.not-signed-in'), (429, 'too_many_requests: x', [], 'app.groups.refusal.too-many'),
         (503, 'provider_unavailable: x', [], 'app.groups.refusal.unavailable'),
         (503, 'provider_unavailable: x', [{'reason': 'OutcomeUnknown'}], 'app.groups.refusal.outcome-unknown'),
         (409, 'too_many_people: x', [], 'app.groups.refusal.too-many-people'), (409, 'membership_changed: x', [], 'app.groups.refusal.membership-changed'),
         (403, 'krateo:step-up-required acr=gold capability=identity.groups.change; Changing groups needs a fresh second factor.', [], 'app.groups.refusal.step-up'),
         (403, 'second_factor_needed: x', [], 'app.groups.refusal.step-up'), (403, 'full_names_needed: x', [], 'app.groups.refusal.full-names'),
         (403, 'reserved_group: x', [], 'app.groups.refusal.reserved'), (403, '', [], 'app.groups.refusal.not-admin')]
    for status, msg, causes, key in T:
        expect(f, f'{status} {msg.split(":")[0]} says its sentence', pick(status, msg, causes), key)
    expect(f, 'control: a code the page has no sentence for matches nothing (the action then says a plain one)', pick(418, 'teapot: x'), None)
    # a 403 is not "only administrators" by default: an administrator who lacks the second factor, or any code this page does not know, must not be told so
    expect(f, 'an unknown 403 matches nothing (it is not read as "only administrators")', (pick(403, 'something_new: x'), pick(403, 'x not_an_administrator: y'), pick(403, 'krateo:other x')), (None, None, None))
    expect(f, 'control: not_an_administrator still says its own sentence, and the second factor is never that sentence', (pick(403, 'not_an_administrator: you may not change groups'), pick(403, 'second_factor_needed: x') != 'app.groups.refusal.not-admin'), ('app.groups.refusal.not-admin', True))
    # a 409 is not "already exists" by default: only the code says so, and a 409 with a code this page does not know (or none) falls to the action's own sentence
    expect(f, 'an unknown 409 code matches nothing (it is not read as "already exists")', (pick(409, 'something_new: x'), pick(409, ''), pick(409, 'x already_exists: y')), (None, None, None))
    expect(f, 'control: already_exists still says its own sentence, and so does membership_changed', (pick(409, 'already_exists: a group with that name already exists'), pick(409, 'membership_changed: the membership changed')),
           ('app.groups.refusal.already-exists', 'app.groups.refusal.membership-changed'))
    mc = [c for c in cases if c['key'] == 'app.groups.refusal.membership-changed']
    expect(f, 'membership_changed has one case, with the sentence that says nothing was changed', [(c['status'], c['fallback']) for c in mc], [('409', 'This person’s membership was changed in the meantime. Nothing was changed. Look at the group again.')])
    # the refusal of a person REMOVED (not added) makes the page read the group again: a refusal does not reread by itself, a success does
    a = chart.get('Table', 'group-people')['spec']['widgetData']['actions']['service'][0]
    got = [tbi.jq(a['onErrorSetExtras']['refused'][2:-1], {'response': {'message': m}}) for m in ('membership_changed: x', 'already_exists: x', '')]
    expect(f, 'group-people: only a changed membership hands the page a new "refused" (the moment makes a second one new)', [bool(g) and str(g).startswith('membership_changed@') for g in got], [True, False, False])
    # the add form has none: its refusal is shown inline, and the reread an extra causes remounts the form and wipes that sentence
    expect(f, 'group-add-person-form: no page extra on a refusal (it would wipe the form\'s own sentence)', 'onErrorSetExtras' in chart.get('Form', 'group-add-person-form')['spec']['widgetData']['actions']['service'][0], False)
    allt = ' '.join(c['fallback'] for c in cases)
    expect(f, 'an unknown outcome never says nothing changed', 'Nothing was changed' in [c['fallback'] for c in cases if c['key'] == 'app.groups.refusal.outcome-unknown'][0], False)
    expect(f, 'an unknown outcome says it is not clear and to look again', [c['fallback'] for c in cases if c['key'] == 'app.groups.refusal.outcome-unknown'], ['It’s not clear whether this was done. Look at the group again.'])
    # the two refusals the page explains from fresh data are one short sentence each: no list, no number, no second copy of what the page shows
    short = {c['key']: c['fallback'] for c in cases if c['key'] in ('app.groups.refusal.in-use', 'app.groups.refusal.people-changed')}
    expect(f, 'in_use and people_changed are one short sentence each', sorted(len(v.split('. ')) <= 3 for v in short.values()), [True, True])
    expect(f, 'neither says what blocks or how many (the page does)', [k for k, v in short.items() if 'RoleBinding' in v or 'rule' in v.lower()], [])
    return f


def check_a_refused_delete_is_explained_from_fresh_data(chart):
    f = []
    a = chart.get('Button', 'group-delete')['spec']['widgetData']['actions']['service'][0]
    expect(f, 'the delete sets a page extra when it is refused, with the moment so a repeat rereads', a['onErrorSetExtras'], {'refused': '${ ((.response.message // "") | split(":")[0]) + "@" + (now | tostring) }'})
    base = full_group()
    for given, want in [('in_use@2026-12-22T10:00:00Z', 'in_use'), ('people_changed@1', 'people_changed'), ('anything@1', ''), ('', '')]:
        out = resolve(chart, 'groups-detail', {'group': base, 'people': {'items': [], 'next': '', 'total': 0}, 'all': dict(listing(), effectiveWithinSeconds=3600)}, {'id': 'g-orders', 'refused': given})[0]
        expect(f, f'refused "{given}" is read as "{want}"', out['refused'], want)
    out, _ = detail(chart, group=base)
    flex_in_use = resolve(chart, 'groups-detail', {'group': base, 'people': {'items': [], 'next': '', 'total': 0}, 'all': dict(listing(), effectiveWithinSeconds=3600)}, {'id': 'g-orders', 'refused': 'in_use@1'})[0]
    shown = ids(wd(chart, 'Flex', 'page-group', flex_in_use, {'id': 'g-orders', 'refused': 'in_use@1'}, 'page-group-blocked')['items'])
    expect(f, 'after an in_use refusal the page shows what still uses the group', 'group-delete-blocked' in shown, True)
    expect(f, 'control: not before', 'group-delete-blocked' in ids(wd(chart, 'Flex', 'page-group', out, ID, 'page-group-plain')['items']), False)
    expect(f, 'control: after people_changed it is not the in-use banner', 'group-delete-blocked' in ids(wd(chart, 'Flex', 'page-group', resolve(chart, 'groups-detail', {'group': base, 'people': {'items': [], 'next': '', 'total': 0}, 'all': dict(listing(), effectiveWithinSeconds=3600)}, {'id': 'g-orders', 'refused': 'people_changed@1'})[0], {'id': 'g-orders', 'refused': 'people_changed@1'}, 'page-group-pc')['items']), False)
    w = wd(chart, 'Alert', 'group-delete-blocked', flex_in_use, {'id': 'g-orders', 'refused': 'in_use@1'}, 'group-delete-blocked')
    expect(f, 'the list is OPEN (rowItems, no disclosure): bindings and groups inside as links, the rules as text lines', [(i['text'], i.get('href')) for i in w['rowItems']],
           [('RoleBinding orders-readers', '/resources/orders/rbac.authorization.k8s.io/v1/rolebindings/orders-readers'), ('ClusterRoleBinding orders-viewers', '/resources/cluster/rbac.authorization.k8s.io/v1/clusterrolebindings/orders-viewers'), ('Group /projects/orders-team/ops', '/groups/g-ops')] + [(i['text'], None) for i in w['rowItems'][3:]])
    expect(f, 'two rules, as text', len(w['rowItems']) - 3, 2)
    expect(f, 'no folded list any more', ('detailsItems' in w, 'detailsLabel' in w), (False, False))
    expect(f, 'with a rule listed the body is the one that says why it matters (the catalog holds its words)', w['descriptionKey'], 'app.groups.group-blocked.body-rule')
    expect(f, 'control: with no rule it is the plain body', wd(chart, 'Alert', 'group-delete-blocked', resolve(chart, 'groups-detail', {'group': dict(base, rules=[]), 'people': {'items': [], 'next': '', 'total': 0}, 'all': dict(listing(), effectiveWithinSeconds=3600)}, {'id': 'g-orders', 'refused': 'in_use@1'})[0], {'id': 'g-orders', 'refused': 'in_use@1'}, 'group-delete-blocked-norule')['descriptionKey'], 'app.groups.group-blocked.body')
    gone = full_group()
    gone['boundTo'] = []
    gone['bindings'] = 0   # what the service counted is gone too: a count above the named list would still be said
    gone['rules'] = []
    o2 = resolve(chart, 'groups-detail', {'group': gone, 'people': {'items': [], 'next': '', 'total': 0}, 'all': dict(listing(), items=[], effectiveWithinSeconds=3600)}, {'id': 'g-orders', 'refused': 'in_use@1'})[0]
    expect(f, 'what has gone meanwhile is not shown: nothing left, no banner', 'group-delete-blocked' in ids(wd(chart, 'Flex', 'page-group', o2, {'id': 'g-orders', 'refused': 'in_use@1'}, 'page-group-gone')['items']), False)
    # deleting a group reaches EVERY person: its own effect line
    c = svc(chart, 'Button', 'group-delete', out)[1][0]['confirmation']['alert']
    expect(f, 'deleting says each person, and that they keep the access until then', (c['messageKey'], 'each person' in c['message'], 'keep this access' in c['message']), ('app.groups.effect-group.hours', True, True))
    return f


def check_give_access_per_row(chart):
    f = []
    g0 = group('g-new', '/projects/new', people=2, bindings=0)
    g1 = group('g-used', '/projects/used', people=2, bindings=3)
    out = listed(chart, items=[g0, g1])
    w = wd(chart, 'Table', 'groups-table', out, {}, 'groups-table-give-access')
    cells = [{c['valueKey']: c['stringValue'] for c in r} for r in w['dataSource']]
    expect(f, 'every row has its id, and no cell says whether to draw the action: a group that already has a binding can be given a second access', ([c['id'] for c in cells], any('noBinding' in c for c in cells)), (['g-new', 'g-used'], False))
    ra = w['rowActions'][0]
    expect(f, 'it is a row action that opens the give-access form for that row', (ra['actionId'], 'visibleWhenKey' in ra, w['actions']['openDrawer'][0]['resourceRefId'], w['actions']['openDrawer'][0]['extras']), ('give-access', False, 'give-access-form', {'id': 'id'}))
    expect(f, 'the form it opens is the one the group page opens', [i['name'] for i in tbi.resolved_widget(chart, 'Table', 'groups-table', out, {}, 'groups-table-ga2')['spec']['resourcesRefs']['items']], ['group-give-access'])
    expect(f, 'the row action is on for every row (a no for all namespaces is not a no for the one chosen): no probe, no disabled key, no visibility key', ('disabledWhenKey' in ra, 'visibleWhenKey' in ra), (False, False))
    expect(f, 'no authorizer review in the reads (a POSTed review would make the whole read uncacheable)', [st['name'] for n in ('groups-list', 'groups-detail') for st in chart.get('RESTAction', n)['spec']['api'] if st.get('verb') == 'POST'], [])
    d, _ = detail(chart, group=full_group(change=False))
    expect(f, 'the group page button stays on, whatever can.change says', wd(chart, 'Button', 'group-give-access', d, ID, 'group-give-access-ro').get('disabled', False), False)
    form = chart.get('Form', 'group-give-access')['spec']['widgetData']['actions']['rest'][0]['errorMessageCases']
    denied = [c for c in form if c['key'].startswith('app.groups.group-access.denied') or c['key'].endswith('refused-role') or c['key'].endswith('no-namespace') or c['key'].endswith('exists') or c['key'].endswith('role-left-over')]
    expect(f, 'the refusal sentences are given the namespace, so a 403 names the missing right and the namespace', all(c.get('params', {}).get('namespace') for c in denied) and len(denied) == 5, True)
    return f


def check_rule_of_another_kind(chart):
    f = []
    g = full_group()
    g['rules'] = [{'provider': {'name': 'x', 'displayName': 'X'}, 'conditions': [], 'match': 'other', 'decides': False}]
    people = {'items': [{'id': 'p1', 'username': 'ana', 'displayName': 'Ana', 'atNextSignIn': 'stays', 'removable': True},
                        {'id': 'p2', 'username': 'bo', 'displayName': '', 'atNextSignIn': 'ruleDecides', 'removable': True}], 'next': '', 'total': 2}
    out, _ = detail(chart, group=g, people=people)
    expect(f, 'a rule of another kind is said as it is, with no guess', [(r['text'], r['key']) for r in out['rules']], [('A rule of another kind, set in the sign-in system', 'app.groups.group-rules.other')])
    expect(f, 'it is listed in the blocking banner like the others', [i['text'] for i in wd(chart, 'Alert', 'group-delete-blocked', resolve(chart, 'groups-detail', {'group': g, 'people': people, 'all': dict(listing(), effectiveWithinSeconds=3600)}, {'id': 'g-orders', 'refused': 'in_use@1'})[0], {'id': 'g-orders', 'refused': 'in_use@1'}, 'blocked-other')['rowItems']][-1:], ['A rule of another kind, set in the sign-in system'])
    expect(f, 'knowing only that it exists, removing a person may be undone: maybe, and a certain rule still says yes', [p['decides'] for p in out['people']], ['maybe', 'yes'])
    expect(f, 'adding says a rule of another kind may take the person out again', svc(chart, 'Form', 'group-add-person-form', out)[1][0]['confirmation']['alert']['messageKey'], 'app.groups.group-add.rule-maybe')
    plain, _ = detail(chart, group=full_group(), people=people)
    expect(f, 'control: without such a rule nobody is "maybe"', [p['decides'] for p in plain['people']], ['no', 'yes'])
    return f


def check_presets_are_one_definition_with_settings_page(chart):
    f = []
    settings = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'settings-page')))
    def rules(ch, kind, name):
        form = ch.get(kind, name)['spec']['widgetData']['actions']['rest'][0]['ops'][0]['payloadToOverride']
        return [o['value'] for o in form if o['name'] == 'rules'][0]
    ours = rules(chart, 'Form', 'group-give-access')
    theirs = rules(settings, 'Form', 'access-grant')
    expect(f, 'the same preset expression in both forms', ours, theirs)
    for preset, verbs in [('viewer', ['get', 'list', 'watch']), ('editor', ['*'])]:
        r = tbi.jq(ours[2:-1], {'json': {'preset': preset}})
        expect(f, f'{preset} resolves to its rules', r[0]['verbs'], verbs)
    # settings-page without a group preselected still prefills a User, as before
    init = [e for e in settings.get('Form', 'access-grant')['spec']['widgetDataTemplate'] if e['forPath'] == 'initialValues'][0]['expression']
    expect(f, 'the person form still prefills subjectKind User', 'subjectKind: "User"' in init, True)
    # control: a drifted copy would differ
    expect(f, 'control: a changed expression is not equal', ours.replace('"get"', '"gett"') == theirs, False)
    return f


# ---------------------------------------------------------------------------------------------
# The chart

def check_reads_are_as_the_caller_and_only_the_service(chart):
    """Every read of the groups is the service's, with the person's own token. ONE other read exists, named: the Roles Give access would find (groups-detail/accessRoles),
    by the portal's label, as the caller (no endpoint: the person's own right; no token of the chart's, no Secret). The three stages of Take access away are the other exception and have their own check."""
    f = []
    OTHER = ('groups-detail', 'accessRoles')
    TAKE_AWAY = {('groups-detail', 'grantBindings'), ('groups-detail', 'mayDeleteBindings'), ('groups-detail', 'mayDeleteRoles')}   # checked by check_take_access_away
    for name in ('groups-list', 'groups-detail'):
        for step in chart.get('RESTAction', name)['spec']['api']:
            if (name, step['name']) == OTHER or (name, step['name']) in TAKE_AWAY:
                continue
            expect(f, f'{name}/{step["name"]} forwards the token', step.get('exportJwt'), True)
            expect(f, f'{name}/{step["name"]} names the service endpoint', step.get('endpointRef'), {'name': 'groups-service', 'namespace': 'krateo-groups'})
            expect(f, f'{name}/{step["name"]} is under the service prefix', step['path'].lstrip('${ "').startswith('/identity/v1/groups'), True)
            expect(f, f'{name}/{step["name"]} is a read', step.get('verb'), 'GET')
            expect(f, f'{name}/{step["name"]} has no userAccessFilter (the service decides)', 'userAccessFilter' in step, False)
    ar = [st for st in chart.get('RESTAction', 'groups-detail')['spec']['api'] if st['name'] == 'accessRoles'][0]
    expect(f, 'accessRoles reads Roles, GET only, by the portal\'s label, as the caller (no endpointRef, no exportJwt of the chart\'s)',
           (ar.get('verb'), 'endpointRef' in ar, ar['path'] == '/apis/rbac.authorization.k8s.io/v1/roles?labelSelector=krateo.io%2Fmanaged-by%3Dportal-access', 'userAccessFilter' in ar), ('GET', False, True, False))
    text = repr([[st.get('path', '') for st in d['spec']['api'] if (d['metadata']['name'], st['name']) != OTHER and (d['metadata']['name'], st['name']) not in TAKE_AWAY] for d in chart.docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] != 'group-grant-held'])   # group-grant-held is read as Give access is pressed (test-access-subject.py); what each stage DIALS (a link text in a filter is not a read)
    for bad in ('rolebindings', 'secrets', '/api/v1', 'rbac.authorization'):
        expect(f, f'no other read of {bad}', bad in text.lower(), False)
    # control: the check does see a read of a role binding when one is there
    probe = repr({'path': '/apis/rbac.authorization.k8s.io/v1/rolebindings'})
    expect(f, 'control: the probe would catch a role-binding read', 'rolebindings' in probe.lower(), True)
    return f


def check_take_access_away(chart):
    """Take access away, per row of "What uses this group": only what the portal made itself (label krateo.io/managed-by=portal-access, a Role, this group among the subjects) can be taken
    away; any other row is greyed "outside the portal"; a read that failed or was cut is "not checked", never "outside"; a refusal to delete in the row's namespace greys it with that reason; a Role
    that another binding still uses stays. The write is the binding first, then the Role, by the live names of the row, through the ONE shared define."""
    f = []
    g = full_group()
    G = g['name']
    pre = 'krateo-access-projects-orders-team-gorders-'

    def rb(name, ns, role, managed=True, groups=None, rk='Role'):
        return {'name': name, 'namespace': ns, 'managed': managed, 'roleKind': rk, 'roleName': role, 'groups': [G] if groups is None else groups}

    def raw(items, cont=''):
        return {'items': [{'metadata': {'name': i['name'], 'namespace': i['namespace'], 'labels': ({'krateo.io/managed-by': 'portal-access'} if i['managed'] else {})},
                           'roleRef': {'kind': i['roleKind'], 'name': i['roleName']}, 'subjects': [{'kind': 'Group', 'name': x} for x in i['groups']]} for i in items],
                'metadata': ({'continue': cont} if cont else {})}

    def answers(allowed):   # allowed: namespace -> bool; a namespace not named is not answered
        return lambda path, item: ({'verb': 'delete', 'namespace': item['namespace'], 'allowed': allowed[item['namespace']]} if item['namespace'] in allowed else None)

    def rows(bound, bindings, mayB=None, mayR=None, **kw):
        r = {'group': dict(g, boundTo=bound), 'people': {'items': [], 'next': '', 'total': 0}, 'all': dict(listing(), effectiveWithinSeconds=3600)}
        if bindings is not None:   # the step's OWN filter runs over the raw list, as snowplow does (this file's resolve keeps a response as it is)
            r['grantBindings'] = bindings if isinstance(bindings, Err) else tbi.jq(grant_filter, {'grantBindings': bindings})
        if mayB is not None:
            r['mayDeleteBindings'] = answers(mayB)
        if mayR is not None:
            r['mayDeleteRoles'] = answers(mayR)
        r.update(kw)
        out = resolve(chart, 'groups-detail', r, {'id': 'g-orders'})[0]
        return {x['name']: x for x in out['boundTo']}, out

    grant_filter = [st for st in chart.get('RESTAction', 'groups-detail')['spec']['api'] if st['name'] == 'grantBindings'][0]['filter']
    own, own2, outside, prod = pre + 'viewer', pre + 'editor', 'orders-readers', pre + 'operator'
    bound = [{'kind': 'RoleBinding', 'name': n, 'namespace': ns} for n, ns in ((own, 'shop'), (own2, 'staging'), (outside, 'billing'), (prod, 'prod'))] + [{'kind': 'ClusterRoleBinding', 'name': 'orders-viewers', 'namespace': ''}]
    items = [rb(own, 'shop', own), rb(own2, 'staging', own2), rb(outside, 'billing', 'orders-reader', managed=False), rb(prod, 'prod', prod)]
    ok = {'shop': True, 'staging': True, 'billing': True, 'prod': False}
    # the Roles of the grants, each with the rules of a level: the rules tell the level, never the name (`own` is called viewer and holds the editor's rules)
    form0 = tbi.resolved_widget(chart, 'Form', 'group-give-access', detail(chart, group=full_group())[0], ID, 'take-access-rules')['spec']['widgetData']
    rules_expr = [o for o in form0['actions']['rest'][0]['ops'][0]['payloadToOverride'] if o['name'] == 'rules'][0]['value'][2:-1]
    held = lambda name, ns, preset: {'metadata': {'name': name, 'namespace': ns}, 'rules': tbi.jq(rules_expr, {'json': {'preset': preset}})}  # noqa: E731
    r, _ = rows(bound, raw(items), ok, ok)
    expect(f, 'a Role that was not read has no level: the row says so', [(r[n]['grant'], r[n]['level'], r[n]['titleKey'], r[n]['title']) for n in (own, own2)],
           [('own', 'unread', 'app.groups.group-bound.own-title-unread', 'Access in ' + ns + ' · level not read') for ns in ('shop', 'staging')])
    r, _ = rows(bound, raw([rb(own, 'shop', own, groups=[G, '/other'])] + items[1:]), ok, ok)
    expect(f, 'a role binding for this group and another one is not this group\'s to take away', (r[own]['grant'], r[own]['removeBlocked']), ('outside', 'true'))
    changed = held(own, 'shop', 'editor')   # as Change on the Access page writes it: without the rule for audit records
    changed['rules'] = [x for x in changed['rules'] if x['apiGroups'] != ['audit.krateo.io']]
    more = held(own2, 'staging', 'viewer')
    more['rules'] = more['rules'] + [{'apiGroups': ['apps'], 'resources': ['deployments'], 'verbs': ['get']}]
    r, _ = rows(bound, raw(items), ok, ok, accessRoles={'items': [changed, more]})
    expect(f, 'a level changed on the Access page is told too; a Role that holds something more has no level of these', (len(changed['rules']), r[own]['level'], r[own2]['level']), (1, 'editor', ''))
    r, _ = rows(bound, raw(items), ok, ok, accessRoles={'items': [held(own, 'shop', 'editor'), held(own2, 'staging', 'operator')]})
    expect(f, 'what the portal made is its own, with the live names and the level', [(r[n]['grant'], r[n]['bindingName'], r[n]['roleName'], r[n]['level'], r[n]['removeBlocked']) for n in (own, own2)],
           [('own', own, own, 'editor', 'false'), ('own', own2, own2, 'operator', 'false')])
    expect(f, 'a binding the portal did not make is outside, greyed, with its reason', (r[outside]['grant'], r[outside]['removeBlocked'], r[outside]['removeReasonKey'], r[outside]['bindingName']), ('outside', 'true', 'app.groups.group-bound.remove-outside', ''))
    expect(f, 'a cluster role binding is always outside', (r['orders-viewers']['grant'], r['orders-viewers']['removeBlocked']), ('outside', 'true'))
    expect(f, 'no right to delete in the namespace greys it with that reason and the namespace', (r[prod]['grant'], r[prod]['removeBlocked'], r[prod]['removeReasonKey'], r[prod]['removeReasonParams']), ('own', 'true', 'app.groups.group-bound.remove-denied', {'namespace': 'prod'}))
    expect(f, 'the row says first its level and place for what the portal made, its name for the rest', [(r[n]['titleKey'], r[n]['title']) for n in (own, outside)], [('app.groups.group-bound.own-title', 'Access in shop'), ('', outside)])
    # a managed binding that names another group is not this group's to take away
    r2, _ = rows(bound, raw([rb(own, 'shop', own, groups=['/other'])] + items[1:]), ok, ok)
    expect(f, 'a portal-made binding for another group is outside', r2[own]['grant'], 'outside')
    # not read is never nothing
    r3, o3 = rows(bound, Err({'message': 'forbidden', 'code': 403}), ok, ok)
    expect(f, 'a failed read of the role bindings greys every row as not checked', sorted({(x['grant'], x['removeBlocked'], x['removeReasonKey']) for x in r3.values() if x['kind'] == 'RoleBinding'}), [('unchecked', 'true', 'app.groups.group-bound.remove-unchecked')])
    r4, _ = rows(bound, raw(items, cont='page2'), ok, ok)
    expect(f, 'a cut list (another page) is not checked either', sorted({x['grant'] for x in r4.values() if x['kind'] == 'RoleBinding'}), ['unchecked'])
    r5, _ = rows(bound, None, ok, ok)
    expect(f, 'no answer at all is not checked', sorted({x['grant'] for x in r5.values() if x['kind'] == 'RoleBinding'}), ['unchecked'])
    # no answer to the access check leaves the action usable: the apiserver decides
    r6, _ = rows(bound, raw(items), {}, {})
    expect(f, 'no answer to the right to delete leaves a made row usable', (r6[own]['grant'], r6[own]['removeBlocked']), ('own', 'false'))
    # a Role another binding still uses stays, and then the right to delete Roles is not asked of the row
    shared = items + [rb('analysts', 'shop', own, managed=False, groups=['analysts'])]
    r7, _ = rows(bound, raw(shared), {'shop': True, 'staging': True, 'billing': True, 'prod': True}, {'shop': False, 'staging': True, 'billing': True, 'prod': True})
    expect(f, 'a Role another binding uses is kept (and not asked for)', (r7[own]['roleShared'], r7[own]['removeBlocked'], r7[own2]['roleShared']), ('true', 'false', 'false'))
    # the stages: as the caller, reads and checks only, nothing dialled without a group id
    api = {st['name']: st for st in chart.get('RESTAction', 'groups-detail')['spec']['api']}
    gb = api['grantBindings']
    expect(f, 'grantBindings lists role bindings as the caller, one page, no endpoint, no token of the chart\'s', (gb.get('verb'), gb['path'], 'endpointRef' in gb, 'exportJwt' in gb, 'userAccessFilter' in gb, gb.get('continueOnError'), gb.get('errorKey')),
           ('GET', '/apis/rbac.authorization.k8s.io/v1/rolebindings?limit=500', False, False, False, True, 'grantBindingsError'))
    expect(f, 'the two right-to-delete stages ask `delete` of rolebindings and roles, per namespace', [(api[n]['access']['verb'], api[n]['access']['resource'], api[n]['access']['namespace']) for n in ('mayDeleteBindings', 'mayDeleteRoles')],
           [('delete', 'rolebindings', '${ .namespace }'), ('delete', 'roles', '${ .namespace }')])
    for n in ('grantBindings', 'mayDeleteBindings', 'mayDeleteRoles'):
        expect(f, f'{n} dials nothing without a group id', tbi.jq(api[n]['dependsOn']['iterator'], {'group': dict(g, id='')}), [])
        expect(f, f'{n} is dialled with one', len(tbi.jq(api[n]['dependsOn']['iterator'], {'group': g})) >= 1, True)
    expect(f, 'no secret is read', 'secrets' in repr(api).lower(), False)
    # the widget: the action greys by the row's own state and writes binding first, then Role, from the row's own names
    _, out = rows(bound, raw(items), ok, ok)
    w = wd(chart, 'Listy', 'group-bound', out, {'id': 'g-orders'}, 'group-bound-take-away')
    ra = w['itemTemplate']['rowActions']
    expect(f, 'the row action greys by removeBlocked with the row\'s own reason key and params', [(a['actionId'], a['disabledWhenKey'], a['disabledReasonKeyField'], a['disabledReasonParamsField']) for a in ra],
           [('take-access-away', 'removeBlocked', 'removeReasonKey', 'removeReasonParams')])
    act = w['actions']['rest'][0]
    expect(f, 'the write: the binding, then the Role', [o['resourceRefId'] for o in act['ops']], ['delete-grant-binding', 'delete-grant-role'])
    expect(f, 'the names are the row\'s, the Role op is conditional', ([(p['name'], p['value']) for p in act['ops'][0]['payloadToOverride']], 'when' in act['ops'][0], act['ops'][1].get('when')),
           ([('metadata.name', '${ .json.bindingName }'), ('metadata.namespace', '${ .json.namespace }')], False, '${ (.json.roleShared // "false") != "true" }'))
    expect(f, 'the confirmation names the group and the namespace of the clicked row', (act['confirmation']['titleParams'], act['confirmation']['messageParams']['level']), ({'group': '${groupName}', 'namespace': '${namespace}'}, '${level}'))
    row = ([x for x in w['dataSource'] if x['bindingName'] == own] or [{}])[0]
    expect(f, 'the row carries what the action fills from it', sorted(k for k in ('groupName', 'namespace', 'bindingName', 'roleName', 'level', 'roleShared', 'removeBlocked') if k in row), sorted(('groupName', 'namespace', 'bindingName', 'roleName', 'level', 'roleShared', 'removeBlocked')))
    # control: the check sees a row the portal did not make
    expect(f, 'control: the unmade row is not removable', [x['removeBlocked'] for x in w['dataSource'] if x['primary'] == outside], ['true'])
    return f


def check_take_access_away_and_revoke_share_one_define(chart):
    """The binding-then-Role order is ONE define (access.deletePairOps): settings-page's Revoke and the group page's row action both use it (the copy is byte-identical: test-copied-helpers)."""
    f = []
    here = open(os.path.join(CHART_DIR, 'templates', 'listy.group-bound.yaml'), encoding='utf-8').read()
    expect(f, 'the group page row action includes the shared define', 'include "access.deletePairOps"' in here, True)
    src = open(os.path.join(REPO, 'helm', 'settings-page', 'templates', 'table.access-grants.yaml'), encoding='utf-8').read()
    expect(f, 'settings-page Revoke includes the same define', 'include "access.deletePairOps"' in src, True)
    expect(f, 'neither writes the pair by hand', ('- resourceRefId: delete-grant-binding' in here, '- resourceRefId: delete-grant-binding' in src), (False, False))
    return f


def check_nothing_is_cached_by_extras_it_does_not_read(chart):
    f = []
    kinds = {}
    for d in chart.docs:
        if d.get('kind') in ('Flex', 'Table', 'Button', 'Alert', 'Result', 'Card', 'Row', 'PageHeader', 'Listy', 'Descriptions') and (d['metadata'].get('annotations') or {}).get('krateo.io/verbose'):
            kinds[d['metadata']['name']] = d['spec'].get('identityContext')
    ra_readers = [d for d in chart.docs if d.get('spec', {}).get('apiRef', {}).get('name') in ('groups-list', 'groups-detail')]
    missing = [d['metadata']['name'] for d in ra_readers if d['spec'].get('identityContext') != ['username']]
    expect(f, 'every reader of the groups carries the person (identityContext username)', missing, [])
    return f


def check_no_product_name(chart):
    f = []
    names = ('keycloak', 'scim', 'okta', 'azure', 'ldap', 'zendesk')
    for root, _, files in os.walk(CHART_DIR):
        for fn in files:
            text = open(os.path.join(root, fn), encoding='utf-8').read().lower()
            if text.lstrip().startswith('{{/* copied from'):
                continue   # a byte-identical copy of a portal helper (test-copied-helpers.py): its comment is not this page's text
            if fn in ('values.yaml', 'values.schema.json'):
                # the description of `declaredKinds` carries one provider's four kinds as an EXAMPLE (said not to be a default): that sentence is the only place a name may stand
                text = re.sub(r'example \(the kinds.*?no schema default', 'no schema default', text, flags=re.S)
            for n in names:
                if re.search(r'\b' + n + r'\b', text):
                    f.append(f'{os.path.relpath(os.path.join(root, fn), CHART_DIR)} names {n}')
    # control: the scan sees a name when one is there
    expect(f, 'control', bool(re.search(r'\bkeycloak\b', 'sign in with Keycloak'.lower())), True)
    return f


# ---------------------------------------------------------------------------------------------
# The service's own answers (scripts/fixtures/group-service-answers: recorded from a full run of the real service, one file per call, request + status + body,
# with its commit and contract version in VERSION). The folder is swapped as a whole when the service has a new set: a file is found by WHAT IT IS (its
# method, status and what its body says), never by its number, so a renumbered set does not break the test.

ANSWERS = os.path.join(HERE, 'fixtures', 'group-service-answers')
LIST_PATH = '/identity/v1/groups'


def _recorded():
    import glob
    out = []
    for name in sorted(glob.glob(os.path.join(ANSWERS, '[0-9][0-9][0-9]-*.json'))):
        a = json.load(open(name))
        a['n'] = int(os.path.basename(name)[:3])
        a['hdr'] = {k.lower(): v for k, v in (a.get('headers') or {}).items()}
        out.append(a)
    return out


RECORDED = _recorded()
BY_N = {a['n']: a for a in RECORDED}


def pick(method, status, where=lambda a: True, what=''):
    """The number of the first recorded call with this method and status whose answer satisfies `where` (a recorded call: request, status, body, hdr)."""
    for a in RECORDED:
        if a['request']['method'] == method and a['status'] == status and where(a):
            return a['n']
    raise AssertionError(f'no recorded {method} {status} answer that is: {what}')


def body_of(a):
    return a.get('body') if isinstance(a.get('body'), dict) else {}


def is_list(a):
    return a['request']['path'].split('?')[0] == LIST_PATH and 'items' in body_of(a) and 'nameRule' in body_of(a)


def is_group(a):
    return 'allows' in body_of(a) and 'rules' in body_of(a)


def is_people(a):
    return a['request']['path'].split('?')[0].endswith('/people') and 'items' in body_of(a)


def code_of(a):
    m = re.match(r'^([a-z_]+): ', body_of(a).get('message', ''))
    return m.group(1) if m else ''


def N_LIST():
    return pick('GET', 200, lambda a: is_list(a) and not any(g.get('peopleMore') for g in a['body']['items']) and not (a['body'].get('can') or {}).get('reason') and len(a['body']['items']) >= 2, 'a plain list')


def N_CAPPED():
    return pick('GET', 200, lambda a: is_list(a) and any(g.get('peopleMore') for g in a['body']['items']), 'a list with a capped number of people')


def N_FULLNAMES_LIST():
    return pick('GET', 200, lambda a: is_list(a) and (a['body'].get('can') or {}).get('reason') == 'full_names_needed', 'a list with can.reason full_names_needed')


def N_G120():
    return pick('GET', 200, lambda a: is_group(a) and a['body'].get('people') == 120, 'a group of 120 people')


def N_P120():
    return pick('GET', 200, lambda a: is_people(a) and a['body'].get('total') == 120 and len(a['body']['items']) == 100, 'the first hundred of 120 people')


def N_RULE2():
    return pick('GET', 200, lambda a: is_group(a) and any(len(r.get('conditions') or []) == 2 for r in a['body']['rules']), 'a group with a rule of two conditions')


def N_BOUND3():
    return pick('GET', 200, lambda a: is_group(a) and len(a['body'].get('boundTo') or []) == 3, 'a group three objects use')


def N_OTHER():
    return pick('GET', 200, lambda a: is_group(a) and any(r.get('match') == 'other' for r in a['body']['rules']), 'a group with a rule of match other')


def N_DECLARED2():
    return pick('GET', 200, lambda a: is_group(a) and len(a['body'].get('declaredBy') or []) == 2, 'a group two objects declare')


def N_REMOVEONLY():
    return pick('GET', 200, lambda a: is_group(a) and 'removePeople' in a['body']['allows'] and 'people' not in a['body']['allows'], 'a group whose allows has removePeople')


def N_CAUSES_BOUND():
    return pick('DELETE', 409, lambda a: code_of(a) == 'in_use' and {c['reason'] for c in a['body']['details']['causes']} >= {'RoleBinding', 'ClusterRoleBinding'}, 'a refused delete of a bound group')


def N_PEOPLE_CHANGED():
    return pick('DELETE', 409, lambda a: code_of(a) == 'people_changed', 'people_changed')


def N_DECLARED_MEMBERSHIP():
    return pick('DELETE', 403, lambda a: code_of(a) == 'from_installation_settings' and any(c['reason'] == 'GroupMembership' for c in a['body']['details']['causes']), 'a declared membership taken out, the object in causes[]')


def N_OUTCOME_UNKNOWN():
    return pick('PATCH', 503, lambda a: code_of(a) == 'outcome_unknown', 'a change that ends in outcome_unknown')


def N_UNAVAILABLE_WRITE():
    return pick('DELETE', 503, lambda a: code_of(a) == 'provider_unavailable', 'a change refused because the provider is down')


def N_STEP_UP():
    return pick('POST', 403, lambda a: body_of(a).get('message', '').startswith('krateo:step-up-required'), 'the second factor marker')


def answer(n):
    """(status, body, headers) of the recorded call number n."""
    a = BY_N[n]
    return a['status'], a.get('body'), a['hdr']


def served_answer(n):
    st, body, _ = answer(n)
    return body if st < 400 else Err(body)


def refusal_key(chart, n, causes=None, message=None):
    """The sentence key the page's refusal list picks for recorded call n (None: nothing matches, the action then says its plain sentence)."""
    st, body, _ = answer(n)
    cases = chart.get('Form', 'group-add-person-form')['spec']['widgetData']['actions']['service'][0]['errorMessageCases']
    resp = {'message': message if message is not None else (body or {}).get('message', ''), 'details': {'causes': causes if causes is not None else ((body or {}).get('details') or {}).get('causes', [])}}
    for c in cases:
        if c.get('status') not in (None, str(st)):
            continue
        if 'when' in c and not tbi.jq(c['when'][2:-1], {'response': resp}):
            continue
        return c['key']
    return None


def real_detail(chart, group_n, people_n=None, **extra):
    r = {'group': served_answer(group_n), 'all': served_answer(N_LIST())}
    if people_n:
        r['people'] = served_answer(people_n)
    return resolve(chart, 'groups-detail', r, dict({'id': 'x'}, **extra))[0]


def check_the_services_own_answers_read_as_a_person_would(chart):
    f = []
    # the list, with a group of more than 100 people: "more than 100", and what a change takes is the service's own number
    out = resolve(chart, 'groups-list', {'groups': served_answer(N_CAPPED())}, {})[0]
    big = [r for r in out['rows'] if r['people'] == '100' and r['peopleMore']]
    expect(f, 'list: a capped count is 100 with "more" said', len(big) >= 1, True)
    ix = [r['name'] for r in out['rows']].index(big[0]['name'])
    cell = [c for c in wd(chart, 'Table', 'groups-table', out, {}, 'groups-table')['dataSource'][ix] if c['valueKey'] == 'people'][0]
    expect(f, 'list: and the table says it in words', ('more' in cell['stringValue'].lower(), '100' in cell['stringValue']), (True, True))
    expect(f, 'list: the change takes effect in the service\'s own hours', (out['effect']['key'], out['effect']['params']), ('app.groups.effect.hours', {'count': 1}))
    expect(f, 'list: this person may create at the top', out['canCreate'], True)
    # a group of 120 people: the first 100 are read, the page says there are 120 and that more can be read
    d = real_detail(chart, N_G120(), N_P120())
    expect(f, 'detail: 120 people, 100 shown, a cut list', (d['group']['people'], d['peopleShown'], d['peopleCut'], d['peopleTotal'], d['group']['tooLarge'], d['group']['canDelete']), ('120', 100, True, '120', False, True))
    expect(f, 'detail: the next page size is asked for (bigger, at most 500)', d['peopleNext'], 200)
    expect(f, 'detail: deleting says 120 people lose it', (d['deleteConfirmation']['messageParams'], d['deleteConfirmation']['message']), ({'count': 120}, '120 people lose what this group gives them.'))
    # two conditions, a provider with a display name: the display name is what is shown
    d = real_detail(chart, N_RULE2())
    expect(f, 'a rule shows the provider\'s display name and both conditions', [(r['text'], r['decides']) for r in d['rules']], [('Everyone who signs in through Corporate with dept = orders and region = eu', True)])
    # three bindings, one a role binding in a namespace: links through the resources page
    d = real_detail(chart, N_BOUND3())
    expect(f, 'bindings: role binding first, each linked', [(b['kind'], b['name'], b['href']) for b in d['boundTo']],
           [('RoleBinding', 'e2e-holds-held', '/resources/default/rbac.authorization.k8s.io/v1/rolebindings/e2e-holds-held'),
            ('ClusterRoleBinding', 'e2e-holds-held', '/resources/cluster/rbac.authorization.k8s.io/v1/clusterrolebindings/e2e-holds-held'),
            ('ClusterRoleBinding', 'e2e-uses-e2e-orders', '/resources/cluster/rbac.authorization.k8s.io/v1/clusterrolebindings/e2e-uses-e2e-orders')])
    # a rule of another kind: said as it is, and it is the person's last word before adding
    d = real_detail(chart, N_OTHER())
    expect(f, 'a rule of another kind says only that it exists', [(r['text'], r['key']) for r in d['rules']], [('A rule of another kind, set in the sign-in system', 'app.groups.group-rules.other')])
    expect(f, 'and a person added here is warned a rule decides at every sign-in', d['addConfirmation']['alert']['messageKey'], 'app.groups.group-add.rule-warning')
    return f


def check_every_recorded_answer_is_read_or_said(chart):
    """EVERY file of the recorded set ends as rows, a page, or a sentence: never a raw code, never an empty page. What it covers, by kind:
    list reads (rows, or a denied/failed list), group reads (a page, or missing/failed), people pages (the rows of a group), and each refused change (a sentence key
    by its code). A change that succeeded has nothing to say here (the form's own success path). Returned as a failure: the files no rule above covers."""
    f = []
    uncovered = []
    CODE_KEY = {'not_signed_in': 'not-signed-in', 'not_an_administrator': 'not-admin', 'wrong_origin': 'wrong-origin', 'bad_request': 'bad-request', 'already_exists': 'already-exists',
                'invalid_name': 'invalid-name-or-depth', 'protected_group': 'protected', 'from_installation_settings': 'from-settings', 'not_found': 'not-found',
                'person_not_found': 'person-not-found', 'in_use': 'in-use', 'people_changed': 'people-changed', 'provider_unavailable': 'unavailable',
                'outcome_unknown': 'outcome-unknown', 'membership_changed': 'membership-changed', 'second_factor_needed': 'step-up', 'too_many_requests': 'too-many', 'reserved_group': 'reserved', 'full_names_needed': 'full-names'}
    all_n = served_answer(N_LIST())
    seen = {}
    for a in RECORDED:
        n, m, st, path = a['n'], a['request']['method'], a['status'], a['request']['path'].split('?')[0]
        if m == 'GET' and path == LIST_PATH:
            out = resolve(chart, 'groups-list', {'groups': served_answer(n)}, {})[0]
            if st == 200:
                seen['list'] = seen.get('list', 0) + 1
                expect(f, f'answer {n}: a list gives rows', len(out['rows']) > 0 and not out['failed'], True)
            else:
                seen['list-failed'] = seen.get('list-failed', 0) + 1
                expect(f, f'answer {n}: a refused list is said, not empty', (out['failed'], bool(out['unavailable']['kind'])), (True, True))
        elif m == 'GET' and path.endswith('/people'):
            if st == 200:
                seen['people'] = seen.get('people', 0) + 1
                expect(f, f'answer {n}: a people page has its rows', isinstance(a['body']['items'], list), True)
            else:
                seen['people-failed'] = seen.get('people-failed', 0) + 1
                d = resolve(chart, 'groups-detail', {'group': served_answer(N_G120()), 'people': served_answer(n), 'all': all_n}, {'id': 'x'})[0]
                expect(f, f'answer {n}: a refused people read leaves the group page up and says the people could not be read', (d['failed'], d['group']['name'] != ''), (False, True))
        elif m == 'GET':
            if st == 200 and is_group(a):
                d = resolve(chart, 'groups-detail', {'group': served_answer(n), 'all': all_n}, {'id': 'x'})[0]
                seen['group'] = seen.get('group', 0) + 1
                expect(f, f'answer {n}: a group is a page', (d['failed'], d['group']['name'] != ''), (False, True))
            elif st >= 400:
                d = resolve(chart, 'groups-detail', {'group': served_answer(n), 'all': all_n}, {'id': 'x'})[0]
                seen['group-failed'] = seen.get('group-failed', 0) + 1
                expect(f, f'answer {n}: a refused group read is said', (d['failed'], bool(d['unavailable']['kind'])), (True, True))
            else:
                uncovered.append((n, 'a GET that is neither a list, a people page nor a group'))
        elif st >= 400:
            if N_STEP_UP() == n:
                seen['step-up'] = seen.get('step-up', 0) + 1
                continue          # the portal's own window takes it (see the check of the marker)
            c = code_of(a)
            if c not in CODE_KEY:
                uncovered.append((n, f'a refusal with the code {c!r}: no sentence of its own'))
                if refusal_key(chart, n) is None:
                    f.append(f'answer {n} ({c}) falls to no sentence at all')
                continue
            got = refusal_key(chart, n)
            seen['refusal'] = seen.get('refusal', 0) + 1
            expect(f, f'answer {n} ({c}) says its sentence', got, 'app.groups.refusal.' + CODE_KEY[c])
        else:
            seen['change-ok'] = seen.get('change-ok', 0) + 1
    expect(f, 'every kind was met (a count, so an empty set cannot pass)', sorted(seen), ['change-ok', 'group', 'group-failed', 'list', 'list-failed', 'people', 'people-failed', 'refusal', 'step-up'])
    # a code the contract names and the set does not hold yet falls to the general sentence of its status: said, not blank
    for code, status in (('too_many_people', '409'),):
        general = [c for c in chart.get('Form', 'group-add-person-form')['spec']['widgetData']['actions']['service'][0]['errorMessageCases'] if c.get('status') in (None, status) and 'when' not in c]
        expect(f, f'{code} (no recorded answer yet) has no case of its own but the action says its plain sentence', bool(chart.get('Form', 'group-add-person-form')['spec']['widgetData']['actions']['service'][0].get('errorMessage') or general), True)
    for n, why in uncovered:
        print(f'  NOT COVERED answer {n}: {why}')
    return f


def check_every_refusal_the_service_sent_has_its_sentence(chart):
    f = []
    # the one that is NOT a code: the second factor's marker. The portal opens its own window for it before the case list is consulted; if it ever got here it
    # would fall to the 403 sentence for "not an administrator", which would be wrong, so it is named here as the one answer the cases do not own.
    st, body, _ = answer(N_STEP_UP())
    expect(f, 'the second factor\'s marker is not a "code: sentence" message, so no code-keyed case can take it', (st, bool(re.match(r'^[a-z_]+: ', body['message']))), (403, False))
    # an unknown outcome: the CAUSE decides, so the old form (provider_unavailable + a cause + Retry-After, the contract before 1.9) and the new one (outcome_unknown) read the same
    n = N_OUTCOME_UNKNOWN()
    st, body, hdr = answer(n)
    expect(f, 'recorded: outcome_unknown is a 503 with the cause OutcomeUnknown and NO Retry-After', (body['message'].startswith('outcome_unknown:'), body['details']['causes'][0]['reason'], 'retry-after' in hdr), (True, 'OutcomeUnknown', False))
    expect(f, 'the recorded form reads "not clear whether this was done"', refusal_key(chart, n), 'app.groups.refusal.outcome-unknown')
    expect(f, 'the old form (provider_unavailable with the same cause) reads the same', refusal_key(chart, n, message='provider_unavailable: the identity provider did not answer'), 'app.groups.refusal.outcome-unknown')
    cases = chart.get('Form', 'group-add-person-form')['spec']['widgetData']['actions']['service'][0]['errorMessageCases']
    ou = [c for c in cases if c['key'] == 'app.groups.refusal.outcome-unknown'][0]
    expect(f, 'and it promises no time (the answer has no Retry-After to promise)', bool(re.search(r'\d+ ?(second|minute|hour)|in a (moment|few)|shortly', ou['fallback'], re.I)), False)
    n = N_UNAVAILABLE_WRITE()
    expect(f, 'a plain provider_unavailable on a change (nothing was changed) is its own sentence', refusal_key(chart, n), 'app.groups.refusal.unavailable')
    unavailable = [c for c in cases if c['key'] == 'app.groups.refusal.unavailable'][0]
    expect(f, 'and it says nothing was changed, which is true now for every change', 'Nothing was changed' in unavailable['fallback'], True)
    # the lists of causes of a refused delete: a namespaced binding is "namespace/name", a cluster-wide one only the name; each is a link to its resources page
    links = chart.get('Button', 'group-delete')['spec']['widgetData']['actions']['service'][0]['causeLinks']
    st, body, _ = answer(N_CAUSES_BOUND())
    hrefs = []
    for c in body['details']['causes']:
        for l in links:
            if l['reason'] != c['reason']:
                continue
            vals = dict(zip(l['parts'], c['field'].split(l['split']))) if l.get('split') else {'field': c['field']}
            hrefs.append(re.sub(r'\$\{(\w+)\}', lambda m: vals[m.group(1)], l['path']))
    expect(f, 'a bound group: each cause links to its resources page, with and without a namespace', hrefs,
           ['/resources/default/rbac.authorization.k8s.io/v1/rolebindings/e2e-holds-held', '/resources/cluster/rbac.authorization.k8s.io/v1/clusterrolebindings/e2e-holds-held',
            '/resources/cluster/rbac.authorization.k8s.io/v1/clusterrolebindings/e2e-uses-e2e-orders'])
    # people_changed: the refusal's cause names the new number; the page rereads and the confirmation asks for it
    st, body, _ = answer(N_PEOPLE_CHANGED())
    expect(f, 'people_changed carries its cause on the field people', (body['message'].split(':')[0], body['details']['causes'][0]['field']), ('people_changed', 'people'))
    return f


def check_contract_1_9_and_1_10(chart):
    f = []
    # (2) a reserved name: removing people works, adding is off with its reason; creating inside is off too
    base = BY_N[N_REMOVEONLY()]['body']      # recorded: a reserved name, allows has removePeople
    out, _ = detail(chart, group=base, all=listing(GROUPS))
    expect(f, 'reserved: can remove, cannot add, cannot create inside', (out['group']['canRemove'], out['group']['canPeople'], out['group']['canCreateInside'], out['group']['removeOnly']), (True, False, False, True))
    expect(f, 'reserved: the rows can be removed', sorted({p['lockKey'] for p in detail(chart, group=base, people={'items': [{'id': 'p1', 'username': 'ana', 'displayName': '', 'atNextSignIn': 'stays', 'removable': True}], 'next': '', 'total': 1}, all=listing(GROUPS))[0]['people']}), [''])
    add = wd(chart, 'Button', 'group-add-person', out, ID, 'reserved add')
    expect(f, 'reserved: Add person is off, with the reason', (add['disabled'], add['disabledReasonKey']), (True, 'app.groups.group-action.disabled-reserved'))
    inside = wd(chart, 'Button', 'group-create-inside', out, ID, 'reserved inside')
    expect(f, 'reserved: Create inside is off, with its reason', (inside['disabled'], inside['disabledReasonKey']), (True, 'app.groups.group-action.disabled-reserved-inside'))
    expect(f, 'reserved: no banner says the group cannot be changed (it can, in one way)', out['group']['note'], '')
    lone = dict(full_group(), allows=[], protected=True)
    o2, _ = detail(chart, group=lone, people={'items': [{'id': 'p1', 'username': 'ana', 'displayName': '', 'atNextSignIn': 'stays', 'removable': True}], 'next': '', 'total': 1}, all=listing(GROUPS))
    expect(f, 'control: a protected group still locks its people', o2['people'][0]['lockKey'], 'app.groups.group-people.locked-protected')
    expect(f, 'reserved_group is a refusal with its own sentence, the same one', refusal_key(chart, pick('POST', 403, lambda a: code_of(a) == 'reserved_group', 'reserved_group')), 'app.groups.refusal.reserved')
    # (3) can.reason full_names_needed: one banner, every change off, a sentence for the refusal
    fn = BY_N[pick('GET', 200, lambda a: is_group(a) and (a['body'].get('can') or {}).get('reason') == 'full_names_needed', 'a group read with can.reason full_names_needed')]['body']
    out, _ = detail(chart, group=fn, all=BY_N[N_FULLNAMES_LIST()]['body'])
    expect(f, 'full names needed: read only and said', (out['readOnly'], out['fullNames'], out['group']['fullNames']), (True, True, True))
    b = wd(chart, 'Alert', 'group-banner', out, ID, 'full names banner')
    expect(f, 'full names needed: ONE banner with its own words', (b['titleKey'], b['descriptionKey']), ('app.groups.full-names.title', 'app.groups.full-names.body'))
    for kind, name in (('Button', 'group-add-person'), ('Button', 'group-create-inside'), ('Button', 'group-describe'), ('Button', 'group-delete')):
        w = wd(chart, kind, name, out, ID, f'{name} full names')
        expect(f, f'full names needed: {name} is off, with that reason', (w['disabled'], w['disabledReasonKey']), (True, 'app.groups.group-action.disabled-full-names'))
    expect(f, 'full names needed: Remove is off with that reason', {p['lockKey'] for p in detail(chart, group=fn, people={'items': [{'id': 'p1', 'username': 'ana', 'displayName': '', 'atNextSignIn': 'stays', 'removable': True}], 'next': '', 'total': 1}, all=listing(GROUPS))[0]['people']}, {'app.groups.group-action.disabled-full-names'})
    expect(f, 'full_names_needed is a refusal with its own sentence', refusal_key(chart, pick('POST', 403, lambda a: code_of(a) == 'full_names_needed', 'full_names_needed')), 'app.groups.refusal.full-names')
    lst = listed(chart, change=False)
    plain = wd(chart, 'Alert', 'groups-read-only', lst, {}, 'plain read-only')
    expect(f, 'control: without a reason, can.change false stays "you can look, not change"', (plain['titleKey'], plain['descriptionKey']), ('app.groups.read-only.title', 'app.groups.read-only.body'))
    raw = BY_N[N_FULLNAMES_LIST()]['body']
    lo = resolve(chart, 'groups-list', {'groups': raw}, {})[0]
    fl = wd(chart, 'Alert', 'groups-read-only', lo, {}, 'full names list')
    expect(f, 'the list says the same thing once', (lo['fullNames'], fl['titleKey'], fl['descriptionKey']), (True, 'app.groups.full-names.title', 'app.groups.full-names.body'))
    expect(f, 'and its Create is off with that reason', (wd(chart, 'Button', 'groups-create', lo, {}, 'create full names')['disabledReasonKey']), 'app.groups.group-action.disabled-full-names')
    # (1) declaredBy: named, one line each, linked where the installation says which kinds its objects are; without it, the older sentence
    KINDS = [('KeycloakGroup', 'keycloak.ogen.krateo.io/v1', 'keycloakgroups'), ('KeycloakSubGroup', 'keycloak.ogen.krateo.io/v1', 'keycloaksubgroups'),
             ('KeycloakUserGroupMembership', 'keycloak.ogen.krateo.io/v1', 'keycloakusergroupmemberships'), ('GroupMembership', 'identity.krateo.io/v1alpha1', 'groupmemberships')]
    sets = []
    for k, (kind, api, plural) in enumerate(KINDS):
        sets += [f'declaredKinds[{k}].kind={kind}', f'declaredKinds[{k}].apiVersion={api}', f'declaredKinds[{k}].plural={plural}']
    tmp = tbi.Chart(tbi.render(CHART_DIR, SERVICE + sets))
    real2 = BY_N[N_DECLARED2()]['body']
    out = resolve(tmp, 'groups-detail', {'group': real2, 'people': {'items': [], 'next': '', 'total': 0}, 'all': served_answer(N_LIST())}, {'id': 'x'})[0]
    hrefs = [f'/resources/{d["namespace"]}/keycloak.ogen.krateo.io/v1/keycloakgroups/{d["name"]}' for d in real2['declaredBy']]
    expect(f, 'declared by two objects (recorded): both named, each linked', [(o['name'], o['namespace'], o['href']) for o in out['group']['declaredBy']], [(d['name'], d['namespace'], h) for d, h in zip(real2['declaredBy'], hrefs)])
    bn = wd(tmp, 'Alert', 'group-banner', out, ID, 'declared banner')
    expect(f, 'the banner lists them, one line each, a link where there is one', (bn['descriptionKey'], [(i['text'], i.get('href')) for i in bn['rowItems']]),
           ('app.groups.group-banner-declared.body', [(f'Declared by {d["name"]} in {d["namespace"]}', h) for d, h in zip(real2['declaredBy'], hrefs)]))
    bare = resolve(chart, 'groups-detail', {'group': real2, 'all': served_answer(N_LIST())}, {'id': 'x'})[0]
    expect(f, 'control: with no declaredKinds the objects are named, not linked', [o['href'] for o in bare['group']['declaredBy']], ['', ''])
    old = dict(full_group(), fromInstallation=True, allows=['people', 'createInside'])
    o3, _ = detail(chart, group=old, all=listing(GROUPS))
    b3 = wd(chart, 'Alert', 'group-banner', o3, ID, 'settings banner no object')
    expect(f, 'declared by nothing the service names: the older sentence', (b3['titleKey'], b3['descriptionKey'], b3.get('rowItems')), ('app.groups.group-banner-settings.title', 'app.groups.group-banner-settings.body', []))
    # the refusal of a removal names the objects that declare the membership in its causes; the ACTION shows each as a link (causeLinks, frontend 1.8.232), from `declaredKinds`.
    # Nothing goes through the page's address: no extra, no banner of the page.
    rec = BY_N[N_DECLARED_MEMBERSHIP()]['body']
    causes = rec['details']['causes']
    ns_, nm_ = causes[0]['field'].split('/')
    rm = tmp.get('Table', 'group-people')['spec']['widgetData']['actions']['service'][0]
    expect(f, 'the remove action hands the page nothing for the refusal of a declared membership (its only extra is for a changed membership)',
           (sorted(rm.get('onErrorSetExtras', {})), tbi.jq(rm['onErrorSetExtras']['refused'][2:-1], {'response': {'message': rec['message'], 'details': rec['details']}})), (['refused'], None))
    link = {l['reason']: l for l in rm.get('causeLinks', [])}
    expect(f, 'one causeLinks entry per declared kind, the field cut on / into namespace and name', sorted(link), sorted(k[0] for k in KINDS))
    c0 = link[causes[0]['reason']]
    expect(f, 'the recorded cause (a GroupMembership, field namespace/name) links to its resources page', (c0['split'], c0['parts'], c0['path'].replace('${namespace}', ns_).replace('${name}', nm_)),
           ('/', ['namespace', 'name'], f'/resources/{ns_}/identity.krateo.io/v1alpha1/groupmemberships/{nm_}'))
    expect(f, 'each cause reads "Declared by NAME in NAMESPACE" by the released key, filled from the cause', [(l['label'], l['labelKey'], l['labelParams']) for l in rm['causeLinks']][:1],
           [('Declared by ${name} in ${namespace}', 'app.groups.group-banner-declared.item', {'name': '${name}', 'namespace': '${namespace}'})])
    expect(f, 'control: with no declaredKinds there is no causeLinks, so every cause is text', 'causeLinks' in chart.get('Table', 'group-people')['spec']['widgetData']['actions']['service'][0], False)
    expect(f, 'the delete lists them beside the bindings', sorted(l['reason'] for l in tmp.get('Button', 'group-delete')['spec']['widgetData']['actions']['service'][0]['causeLinks']), sorted(['RoleBinding', 'ClusterRoleBinding'] + [k[0] for k in KINDS]))
    expect(f, 'the sentence for the code stays', any(c.get('when', '').endswith('startswith("from_installation_settings:") }') for c in rm['errorMessageCases']), True)
    expect(f, 'the banner of a refused removal and its extras are gone', ([d for d in tmp.docs if d.get('metadata', {}).get('name') == 'group-refused-installation'], 'refusedBy' in tmp.get('Flex', 'page-group')['spec']['keyExtras'] if 'keyExtras' in tmp.get('Flex', 'page-group')['spec'] else False), ([], False))
    # (the service actions have no payload any more: every field of a body is named in payloadToOverride)
    for kind, name in (('Form', 'group-add-person-form'), ('Form', 'group-describe-form'), ('Form', 'groups-create-form'), ('Form', 'group-create-inside-form')):
        a = chart.get(kind, name)['spec']['widgetData']['actions']['service'][0]
        expect(f, f'{name}: no payload on a service action', 'payload' in a, False)
    return f


def check_list_page_phone_create_form_and_plain_missing_sentence(chart):
    f = []
    out = listed(chart)
    cols = wd(chart, 'Table', 'groups-table', out, {}, 'groups-table-phone')['columns']
    expect(f, 'on a phone people, role bindings and note fold under the name, the name never folds',
           [(c['valueKey'], c.get('stackBelow')) for c in cols], [('name', None), ('people', 600), ('bindings', 600), ('note', 600)])
    # control: a column that stays in the table has no stackBelow, so the check above does tell the two apart
    expect(f, 'control: the name column has no stackBelow', 'stackBelow' in cols[0], False)
    form = chart.get('Form', 'groups-create-form')['spec']['widgetData']
    props = json.loads(form['stringSchema'])['properties']
    expect(f, 'the create form has two fields and neither is called name (a root name is drawn as its own section)', sorted(props), ['description', 'groupName'])
    a = form['actions']['service'][0]
    expect(f, 'the body the service gets still says name, taken from groupName', [(o['name'], o['value']) for o in a['payloadToOverride']][1], ('name', '${ .json.groupName }'))
    out, _ = resolve(chart, 'groups-list', {'groups': Err(NOT_CONFIGURED)}, {})
    r = chart.get('Result', 'groups-unavailable')
    key = [t for t in r['spec']['widgetDataTemplate'] if t['forPath'] == 'subTitleKey'][0]['expression']
    expect(f, 'the missing service is said without a component name or a version for ordinary people', ('body-version' in key, 'body-service' in key), (False, True))
    return f


def check_the_page_is_its_own_chart_with_readers(chart):
    f = []
    ns = [d for d in chart.docs if d.get('kind') == 'Namespace']
    expect(f, 'own namespace', [n['metadata']['name'] for n in ns], ['krateo-groups'])
    rb = [d for d in chart.docs if d.get('kind') == 'RoleBinding']
    expect(f, 'admins read the pages', [(r['subjects'][0]['name'], r['metadata']['namespace']) for r in rb], [('admins', 'krateo-groups')])
    expect(f, 'no cluster role', [d for d in chart.docs if d.get('kind') in ('ClusterRole', 'ClusterRoleBinding')], [])
    roots = {d['metadata']['name']: d['metadata']['annotations'].get('krateo.io/nav-path') for d in chart.docs if d.get('kind') == 'Flex' and 'krateo.io/nav-path' in (d['metadata'].get('annotations') or {})}
    expect(f, 'two page roots', roots, {'page-groups': '/groups', 'page-group': '/groups/{id}'})
    # every filter key a page root names is one its own keyExtras declare (and none is a bare YAML 1.1 boolean such as n, y, yes, no, on, off)
    for d in chart.docs:
        if d.get('kind') == 'Flex' and 'krateo.io/filter-keys' in ((d['metadata'].get('annotations')) or {}):
            keys = [k.strip() for k in d['metadata']['annotations']['krateo.io/filter-keys'].split(',') if k.strip()]
            declared = d['spec'].get('keyExtras') or []
            expect(f, f"{d['metadata']['name']}: every filter key is declared in its keyExtras", [k for k in keys if k not in declared], [])
            expect(f, f"{d['metadata']['name']}: no filter key is a YAML 1.1 boolean word", [k for k in keys if k.lower() in ('y', 'n', 'yes', 'no', 'on', 'off', 'true', 'false')], [])
    return f


def _write_actions(node, where='', out=None):
    """Every action list a widget declares, at any depth (a Button, a Form, a Table's row actions): [(where, kind, action)]."""
    out = [] if out is None else out
    if isinstance(node, dict):
        acts = node.get('actions')
        if isinstance(acts, dict):
            for kind in ('service', 'rest'):
                for i, a in enumerate(acts.get(kind) or []):
                    out.append((f'{where}.actions.{kind}[{i}]', kind, a))
        for k, v in node.items():
            _write_actions(v, f'{where}.{k}', out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _write_actions(v, f'{where}[{i}]', out)
    return out


def _is_reread(d, a):
    """A "Retry": a rest action whose target is a GET of a RESTAction, with no operations of its own. It changes nothing."""
    ref = [r for r in (((d.get('spec') or {}).get('resourcesRefs') or {}).get('items') or []) if r.get('id') == a.get('resourceRefId')]
    return len(ref) == 1 and ref[0].get('verb') == 'GET' and ref[0].get('resource') == 'restactions' and not a.get('ops')


def write_problems(docs):
    """What every change the pages can make must be, as the chart declares it. A change to the groups goes to the groups service with the
    person's own token (the frontend sends it; there is no endpointRef, so no platform credential), confirmed first, and shows a waiting
    state while it is out so a second click is not a second change. Nothing here retries."""
    f = []
    seen = []
    for d in docs:
        if d.get('kind') == 'RESTAction':
            for st in d['spec'].get('api') or []:
                expect(f, f'{d["metadata"]["name"]}/{st.get("name")} is a read (the pages write only through actions)', st.get('verb', 'GET'), 'GET')
            continue
        wd_ = (d.get('spec') or {}).get('widgetData')
        for where, kind, a in _write_actions(wd_):
            if kind == 'rest' and _is_reread(d, a):
                continue
            who = f'{d["kind"]}/{d["metadata"]["name"]}{where}'
            seen.append(f'{d["kind"]}/{d["metadata"]["name"]}')
            if kind == 'service':
                expect(f, who + ' names the groups service by its config name, never an address', a.get('service'), 'groups')
                expect(f, who + ' is a change method', a.get('method') in ('POST', 'PUT', 'PATCH', 'DELETE'), True)
                expect(f, who + ' sends no free payload (every field is named in payloadToOverride)', 'payload' in a, False)
            else:
                expect(f, who + ' names no endpoint: it runs as the person through /call', any(('endpointRef' in op) for op in (a.get('ops') or [])), False)
            expect(f, who + ' shows a waiting state while it is out', (a.get('loading') or {}).get('display'), True)
            expect(f, who + ' has no retry of its own', any(k in a for k in ('retry', 'retries', 'repeat', 'autoRetry')), False)
    expect(f, 'the walk saw exactly the eight changes the pages can make (a change added or lost is a reviewed edit of this list)', sorted(seen),
           ['Button/group-delete', 'Form/group-add-person-form', 'Form/group-create-inside-form', 'Form/group-describe-form', 'Form/group-give-access', 'Form/groups-create-form', 'Listy/group-bound', 'Table/group-people'])
    return f


def check_every_change_is_the_persons_own_confirmed_and_not_repeated(chart):
    f = write_problems(chart.docs)
    # control: a change with no waiting state, one that names an endpoint and one with a free payload are each seen
    import copy
    bad = copy.deepcopy(chart.docs)
    done = set()
    for d in bad:
        for _, kind, a in _write_actions((d.get('spec') or {}).get('widgetData')):
            if kind == 'service' and 'service' not in done:
                a.pop('loading', None)
                a['payload'] = {'x': 1}
                done.add('service')
            if kind == 'rest' and 'rest' not in done and not _is_reread(d, a):
                a['ops'][0]['endpointRef'] = {'name': 'platform'}
                done.add('rest')
    got = write_problems(bad)
    expect(f, 'control: a missing waiting state, a free payload and an endpoint are all reported', len(got) >= 3, True)
    return f


def check_a_protected_or_read_only_group_is_changed_by_nothing(chart):
    f = []
    people = {'items': [{'id': 'p-ana', 'username': 'ana', 'displayName': 'Ana', 'atNextSignIn': 'stays', 'removable': True}], 'next': '', 'total': 1}
    for label, g in [('protected', full_group(protected=True)), ('read-only', full_group(change=False))]:
        out, _ = detail(chart, group=g, people=people)
        for name in ('group-add-person', 'group-describe', 'group-delete', 'group-create-inside'):
            expect(f, f'{label}: {name} is off', wd(chart, 'Button', name, out, ID, f'{name}-{label}2')['disabled'], True)
        ww = wd(chart, 'Table', 'group-people', out, ID, f'group-people-{label}2')
        expect(f, f'{label}: every Remove is off', [[c for c in r if c['valueKey'] == 'locked'][0]['stringValue'] for r in ww['dataSource']], ['true'])
    # control: a plain group the person may change has them on
    out, _ = detail(chart, group=full_group(), people=people)
    expect(f, 'control: a plain group can be changed', [wd(chart, 'Button', n, out, ID, n + '-plain2')['disabled'] for n in ('group-add-person', 'group-describe', 'group-delete')], [False, False, False])
    return f


def cells_of(chart, out, extras, label):
    w = wd(chart, 'Table', 'group-people', out, extras, label)
    return [{c['valueKey']: c['stringValue'] for c in r} for r in w['dataSource']], tbi.resolved_widget(chart, 'Table', 'group-people', out, extras, label)['spec']['widgetData']['actions']['service'][0]['confirmation']


def check_what_uses_the_group_is_decided_by_the_number_not_the_list(chart):
    f = []
    # bindings is the service's count; boundTo may hold fewer entries (names only for objects the caller may list) or none
    for label, n, listed_, want_items, want_hidden in [('3 counted, none named', 3, [], ['group-give-access', 'group-bound-hidden'], 3),
                                                       ('3 counted, 1 named', 3, [{'kind': 'RoleBinding', 'name': 'orders-readers', 'namespace': 'orders'}], ['group-bound', 'group-bound-hidden', 'group-give-access'], 2),
                                                       ('0 counted', 0, [], ['group-bound-none', 'group-give-access'], 0),
                                                       ('2 counted, 2 named', 2, [{'kind': 'RoleBinding', 'name': 'a', 'namespace': 'x'}, {'kind': 'RoleBinding', 'name': 'b', 'namespace': 'x'}], ['group-bound', 'group-give-access'], 0)]:
        g = full_group()
        g['bindings'] = n
        g['boundTo'] = listed_
        out, _ = detail(chart, group=g)
        card = wd(chart, 'Card', 'group-bound-card', out, ID, 'group-bound-card-' + label)
        expect(f, label + ': what the card draws', sorted(ids(card['items'])), sorted(want_items))
        expect(f, label + ': how many the person cannot see', out['boundHidden'], want_hidden)
        if want_hidden:
            p = wd(chart, 'Paragraph', 'group-bound-hidden', out, ID, 'group-bound-hidden-' + label)
            expect(f, label + ': the sentence carries the number', (p['textKey'], p['textParams']), ('app.groups.group-bound.hidden', {'count': want_hidden}))
        # an empty list is never "gives no access" while the service counted some
        expect(f, label + ': "gives no access" only for a count of zero', 'group-bound-none' in ids(card['items']), n == 0)
    # control: the old rule (empty list = none) would have said "no access" for the first case
    g = full_group(); g['bindings'] = 3; g['boundTo'] = []
    out, _ = detail(chart, group=g)
    expect(f, 'control: the list is empty and the page still does not say "no access"', (out['boundTo'], out['group']['bindings']), ([], 3))
    return f


def check_removing_yourself_or_the_last_person_is_warned_before(chart):
    f = []
    one = {'items': [{'id': 'p-ana', 'username': 'Ana', 'displayName': '', 'atNextSignIn': 'stays', 'removable': True},
                     {'id': 'p-bo', 'username': 'bo', 'displayName': '', 'atNextSignIn': 'stays', 'removable': True}], 'next': '', 'total': 2}
    only = {'items': [{'id': 'p-ana', 'username': 'ana', 'displayName': '', 'atNextSignIn': 'stays', 'removable': True}], 'next': '', 'total': 1}
    def flags(group, people, who):
        out, _ = detail(chart, group=group, people=people)
        ex = dict(ID, **({'username': who} if who is not None else {}))
        cells, conf = cells_of(chart, out, ex, 'warn-' + str(abs(hash((str(group.get('people')), group.get('bindings'), who, len(people['items']))))))
        return [(c['username'], c['self'], c['last']) for c in cells], conf
    gives = full_group(); gives['bindings'] = 2
    none_ = full_group(); none_['bindings'] = 0
    # yourself, ignoring case
    got, conf = flags(gives, one, 'ana')
    expect(f, 'the caller is warned, whatever the case of the username', got, [('Ana', 'yes', 'no'), ('bo', 'no', 'no')])
    expect(f, 'the confirmation names the warning key, the group and the two flags', (conf['messageKey'], conf['messageParams']['group'] if 'group' in conf['messageParams'] else None), ('app.groups.group-people.remove-message-warn', '${groupName}'))
    # the last person
    lone = full_group(); lone['bindings'] = 1; lone['people'] = 1
    got, _ = flags(lone, only, 'someone-else')
    expect(f, 'the last person is warned about, even when it is not the caller', got, [('ana', 'no', 'yes')])
    got, _ = flags(lone, only, 'ana')
    expect(f, 'the last person who is also the caller gets both', got, [('ana', 'yes', 'yes')])
    # counter-checks: each condition on its own removes its warning
    got, _ = flags(none_, one, 'ana')
    expect(f, 'control: a group that gives nothing counted (bindings 0) warns about nobody', got, [('Ana', 'no', 'no'), ('bo', 'no', 'no')])
    got, _ = flags(gives, one, None)
    expect(f, 'control: an unknown caller is warned about nobody (no warning, no block)', [x[1] for x in got], ['no', 'no'])
    unknown = full_group(); unknown['bindings'] = 1; unknown.pop('people', None)
    only_nt = {k: v for k, v in only.items() if k != 'total'}   # the people call gave no total: the group's own number (here none) is the one number
    got, _ = flags(unknown, only_nt, 'x')
    expect(f, 'control: with no people count the page never says "last"', got, [('ana', 'no', 'no')])
    many = full_group(); many['bindings'] = 1; many['people'] = 14
    got, _ = flags(many, only_nt, 'x')
    expect(f, 'control: a group of 14 has no last person', got, [('ana', 'no', 'no')])
    got, _ = flags(many, only, 'x')
    expect(f, 'the one number is the people call\'s total (1): the last person is warned about, whatever the group record says', got, [('ana', 'no', 'yes')])
    # the warning never blocks: Remove stays on for the caller
    out, _ = detail(chart, group=gives, people=one)
    w = wd(chart, 'Table', 'group-people', out, dict(ID, username='ana'), 'warn-block')
    expect(f, 'the caller can still remove themselves (a protected group is the service\'s refusal, not the page\'s)', [[c for c in r if c['valueKey'] == 'locked'][0]['stringValue'] for r in w['dataSource']], ['false', 'false'])
    return f


def check_who_can_see_the_names_follows_the_reader_groups(chart):
    f = []
    def sentence(*sets):
        c = tbi.Chart(tbi.render(CHART_DIR, list(SERVICE) + list(sets)))
        w = c.get('Paragraph', 'group-people-visible')['spec']['widgetData']
        return (w['textKey'], w.get('textParams'), w['text'])
    expect(f, 'the default is administrators only', sentence()[0], 'app.groups.group-people.visible-admins')
    expect(f, 'administrators and others name the others', sentence('readerGroups={admins,devs}')[:2], ('app.groups.group-people.visible-groups', {'groups': 'devs'}))
    expect(f, 'others without administrators do not say Administrators', sentence('readerGroups={ops}')[:2], ('app.groups.group-people.visible-only-groups', {'groups': 'ops'}))
    expect(f, 'the English fallback is the sentence', sentence('readerGroups={admins,devs}')[2], 'Administrators and devs can see who is in a group.')
    card = chart.get('Card', 'group-people-card')['spec']['widgetDataTemplate'][0]['expression']
    expect(f, 'the card draws it', 'group-people-visible' in card, True)
    return f


def check_the_second_factor_answer_is_recorded_and_left_to_the_frontend(chart):
    """A change that needs a fresh second factor is answered 403 with the marker `krateo:step-up-required acr=<level> capability=<name>;` in the message. The
    FRONTEND starts the step-up from that marker (docs/service-actions.md) and sends the change once after the verification; the chart must not answer it
    first. So: the answer is among the recorded ones, it carries the marker, and the chart's own cases do not name it (it would fall to the plain 403)."""
    f = []
    d = os.path.join(REPO, 'scripts', 'fixtures', 'group-service-answers')
    rec = [json.load(open(os.path.join(d, n))) for n in sorted(os.listdir(d)) if n.endswith('.json')]
    marked = [r for r in rec if str((r.get('body') or {}).get('message', '')).startswith('krateo:step-up-required')]
    expect(f, 'the recorded answers hold the step-up case', len(marked) >= 1, True)
    for r in marked:
        expect(f, 'the marker names the level and the capability', bool(re.match(r'krateo:step-up-required acr=\S+ capability=\S+;', r['body']['message'])), True)
        expect(f, 'it is a 403', r['status'], 403)
    cases = chart.get('Button', 'group-delete')['spec']['widgetData']['actions']['service'][0]['errorMessageCases']
    named = [c for c in cases if 'krateo:step-up-required' in json.dumps(c)]
    expect(f, 'ONE case names the marker, and it is the sentence for when the frontend did not take it (the person closed the window, or there is no gate)', [(c['status'], c['key']) for c in named], [('403', 'app.groups.refusal.step-up')])
    # control: a probe that does name it is seen
    expect(f, 'control: the probe would see a case that names the marker', bool([c for c in cases + [{'when': 'krateo:step-up-required'}] if 'krateo:step-up-required' in json.dumps(c)]), True)
    marker = marked[0]['body']['message']
    got = [c['key'] for c in cases if c.get('status') in (None, '403') and tbi.jq(c['when'][2:-1], {'response': {'message': marker}})] if all('when' in c for c in cases if c.get('status') in (None, '403')) else []
    expect(f, 'the recorded marker answer gets the step-up sentence (first matching 403 case), never the administrators one', got[:1], ['app.groups.refusal.step-up'])
    return f


def check_against_the_served_crds(chart):
    return []   # filled by main() with --crds / --floor


CHECKS = [check_one_number_per_page, check_the_groups_below_that_could_not_be_read_are_said, check_take_access_away, check_take_access_away_and_revoke_share_one_define, check_list_rows, check_list_notes_explain_and_do_not_decide, check_list_read_only_and_banner, check_list_first_page, check_a_page_that_was_read_still_gives_its_result_widget_a_valid_status, check_list_failures_are_not_an_empty_list, check_an_empty_list_says_what_a_group_is_for_and_a_failed_read_does_not_look_like_it,
          check_list_without_a_service, check_detail_reads_and_shape, check_detail_details_and_description, check_detail_banner_is_one_and_ordered,
          check_detail_delete_is_disabled_with_the_true_reason, check_detail_failures, check_people_that_were_not_read_are_not_an_empty_group, check_detail_malformed_id_dials_nothing, check_contract_1_6_shapes, check_give_access_is_for_this_group_only, check_delete_sends_the_confirmed_number, check_rule_of_another_kind, check_give_access_per_row, check_a_refused_delete_is_explained_from_fresh_data, check_people_changes, check_create_and_describe, check_every_refusal_has_its_sentence, check_a_leftover_role_is_compared_before_it_is_reused, check_the_services_own_answers_read_as_a_person_would, check_every_recorded_answer_is_read_or_said, check_every_refusal_the_service_sent_has_its_sentence, check_contract_1_9_and_1_10, check_presets_are_one_definition_with_settings_page, check_when_a_change_takes_effect, check_more_people_asks_for_a_bigger_page,
          check_reads_are_as_the_caller_and_only_the_service, check_every_change_is_the_persons_own_confirmed_and_not_repeated, check_the_second_factor_answer_is_recorded_and_left_to_the_frontend, check_what_uses_the_group_is_decided_by_the_number_not_the_list, check_removing_yourself_or_the_last_person_is_warned_before, check_who_can_see_the_names_follows_the_reader_groups, check_a_protected_or_read_only_group_is_changed_by_nothing, check_nothing_is_cached_by_extras_it_does_not_read, check_no_product_name, check_list_page_phone_create_form_and_plain_missing_sentence, check_the_page_is_its_own_chart_with_readers,
          check_state_no_service_set_is_managed_elsewhere, check_state_not_read_is_a_failed_read, check_state_unreachable_is_neither_off_nor_empty, check_state_empty_is_no_groups_yet, check_state_no_right_is_said_as_that]


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        crds_dir = args[args.index('--crds') + 1]
    elif '--floor' in args:
        pinned = _load('pinned', 'lint-pinned-crds.py')
        version, crds_dir = pinned.floor_crds('groups-page')
        print(f'validating against frontend-crds {version}, the floor groups-page declares')
    chart = tbi.Chart(tbi.render(CHART_DIR, SERVICE))
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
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
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds / --floor)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
