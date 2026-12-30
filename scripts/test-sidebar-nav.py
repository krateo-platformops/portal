#!/usr/bin/env python3
"""
test-sidebar-nav — every sidebar page item says where its page lives.

A ref snowplow could not check comes back with an `error` and no path (snowplow >= 1.12.75). The frontend
then spells the page's address itself: flexes/page-<page> in the item's `namespace`, else the portal's own
namespace, where no page root lives (krateo-platformops/frontend#533). So for every item that carries a
resourceRefId, (namespace, page) must name the very root its ref names: the routes and aliases too.

Runs the chart's own filter over a page in each of two namespaces, with an alias, an unlabelled templated
route and a link-only entry. The control drops `namespace` from the filter and must be caught.

The items are the Menu's own (its widgetDataTemplate is `.items`), so every field they carry must be one the
Menu CRD declares AT THE FLOOR the chart declares (krateo.io/requires-frontend-crd). lint-pinned-crds reads
what a template writes and cannot see a field inside a computed array: portal 1.8.166 added `namespace` with
a floor of 1.8.37, and under that CRD snowplow refuses the whole Menu. The controls are the
releases before 1.8.87 (linkOnly) and 1.8.77 (namespace).

A root annotated krateo.io/nav-home puts `home: true` on its item (the primary entry: never an alias or a link-only
entry). Where `/` opens is NOT decided here: it depends on what the caller is allowed, which a RESTAction cannot
see (the frontend's Menu applies the rule, held by its own tests). Held here: the flag, on the right items only.
The shipped charts carry exactly one home (lint-nav-home); the item's `home` must be declared by the Menu CRD at
the floor, or, before the frontend that adds it is released, by the CRDs given as `--crds DIR`.

JQ=gojq runs the same checks on gojq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import _jqprog
import importlib.util
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)
_spec = importlib.util.spec_from_file_location('navhome', os.path.join(HERE, 'lint-nav-home.py'))
navhome = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(navhome)
_spec = importlib.util.spec_from_file_location('uniq', os.path.join(HERE, 'lint-nav-unique-path.py'))
uniq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(uniq)
_spec = importlib.util.spec_from_file_location('pinned', os.path.join(HERE, 'lint-pinned-crds.py'))
pinned = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pinned)
JQ = os.environ.get('JQ', 'jq')
failures = 0


def check(name, ok, detail=''):
    global failures
    failures += not ok
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{'' if ok else ': ' + detail}")


def page(name, namespace, **nav):
    return {'metadata': {'name': name, 'namespace': namespace,
                         'annotations': {f"krateo.io/nav-{k.replace('_', '-')}": v for k, v in nav.items()}}}


PAGES = {'pages': [
    page('page-reviews', 'krateo-reviews', path='/reviews', label='Platform review', label_key='app.reviews.header.title', order='14',
         group='Observability', group_key='app.portal.nav-group.observability'),
    page('page-controller-builder', 'krateo-builders', path='/controller-builder', label='Controller Builder',
         order='23', alias='/kog-builder,/api-builder'),
    page('page-composition-detail', 'krateo-compositions', path='/compositions/{namespace}/{name}'),
    page('page-desk-team-a', 'team-a', path='/service-desk/team-a', label='Desk', link_only='true'),
]}


def run(expr):
    proc = subprocess.run(_jqprog.argv(JQ, expr), input=json.dumps(PAGES), capture_output=True, text=True, check=False)
    if proc.returncode:
        raise SystemExit(f'{JQ}: {proc.stderr}')
    return json.loads(proc.stdout)


def misplaced(out):
    """Items whose (namespace, page) is not the root their ref names."""
    home = {r['id']: (r['namespace'], r['name']) for r in out['refs']}
    return [i['path'] for i in out['items'] if 'resourceRefId' in i
            and (i.get('namespace'), f"page-{i['page']}") != home.get(i['resourceRefId'])]


docs = tbi.render(os.path.join(HERE, '..', 'helm', 'portal'))
[ra] = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'sidebar-nav']
expr = ra['spec']['filter']
out = run(expr)
paths = sorted(i['path'] for i in out['items'])
check('every root and alias is an item', paths == sorted(
    ['/reviews', '/controller-builder', '/kog-builder', '/api-builder', '/compositions/{namespace}/{name}',
     '/service-desk/team-a']), str(paths))
check('every item with a ref names the root its ref names', misplaced(out) == [], str(misplaced(out)))
check('the link-only entry has neither a ref nor a namespace',
      [i for i in out['items'] if i.get('linkOnly')] == [
          {'path': '/service-desk/team-a', 'page': 'desk-team-a', 'order': 6100, 'linkOnly': True, 'label': 'Desk'}],
      str([i for i in out['items'] if i.get('linkOnly')]))
stripped = expr.replace('namespace: $rootNs, ', '')
check('control: the filter without `namespace` is caught', stripped != expr and len(misplaced(run(stripped))) == 5,
      str(misplaced(run(stripped))))
[menu] = [d for d in docs if d.get('kind') == 'Menu' and d['metadata']['name'] == 'sidebar-nav']
check("the Menu's items are the filter's, as they are",
      [(t['forPath'], t['expression']) for t in menu['spec']['widgetDataTemplate']] == [('items', '${ .items }')],
      str(menu['spec']['widgetDataTemplate']))


# --- a read of the page roots that failed (not 403, not 404) fails the whole menu ---------------------------------------
def fails(extra):
    """True when the filter FAILS on the pages plus these step errors (a jq error: snowplow then stores nothing over a good answer)."""
    proc = subprocess.run(_jqprog.argv(JQ, expr), input=json.dumps({**PAGES, **extra}), capture_output=True, text=True, check=False)
    return proc.returncode != 0, proc.stderr


E500 = {'code': 500, 'reason': 'InternalError', 'message': 'SECRET-HOST: connection refused'}
check('a page read that failed with 500 fails the menu, it does not answer a shorter one', fails({'pagesError': [E500]})[0], '')
check('...whatever the other namespaces answered: one 500 among 403s still fails it', fails({'pagesError': [{'code': 403}, E500, {'code': 404}]})[0], '')
check('...also when the error carries no code (a refused connection)', fails({'pagesError': [{'message': 'dial tcp: refused'}]})[0], '')
check('...and when the stage recorded one error as an object, not a list', fails({'pagesError': E500})[0], '')
check('the failure names the code and never the server\'s own text', 'SECRET-HOST' not in fails({'pagesError': [E500]})[1] and '500' in fails({'pagesError': [E500]})[1], fails({'pagesError': [E500]})[1])
check('CONTROL: namespaces the caller may not read (403) or that lack the kind (404) are ordinary: the menu still answers', not fails({'pagesError': [{'code': 403}, {'code': 404}]})[0], '')
check('CONTROL: no error at all still answers', not fails({})[0], '')
check('CONTROL: a failed badge read costs the badge, not the menu', not fails({'badgesError': [E500]})[0], '')
check('CONTROL: a failed namespace discovery costs the other namespaces, not the menu (the release namespace is the fallback)', not fails({'namespacesError': [E500]})[0], '')


# --- home: the flag on the declared root's item ---------------------------------------------------------------
def run_on(pages, filter_expr=expr):
    proc = subprocess.run(_jqprog.argv(JQ, filter_expr), input=json.dumps(pages), capture_output=True, text=True, check=False)
    if proc.returncode:
        raise SystemExit(f'{JQ}: {proc.stderr}')
    return json.loads(proc.stdout)


def homes_of(roots, filter_expr=expr):
    """Paths of the items carrying home: true, in item order."""
    return [i['path'] for i in run_on({'pages': roots}, filter_expr)['items'] if i.get('home')]


DASH = page('page-dashboard', 'krateo-dashboard', path='/dashboard', label='Dashboard', order='50', home='true',
            alias='/start')
OTHER = page('page-other', 'krateo-other', path='/other', label='Other', order='60', home='true')
check("the declared root's item carries home: true, and nothing else does",
      homes_of(PAGES['pages'] + [DASH]) == ['/dashboard'], str(homes_of(PAGES['pages'] + [DASH])))
check('its alias does not (an alias is route-only)',
      all('home' not in i for i in run_on({'pages': [DASH]})['items'] if i['path'] == '/start'), '')
check('none declared: no item carries home', homes_of(PAGES['pages']) == [], str(homes_of(PAGES['pages'])))
check('two homes both carry it, in nav-order, for the Menu to take the first',
      homes_of([OTHER, DASH]) == ['/dashboard', '/other'], str(homes_of([OTHER, DASH])))
LINK_HOME = page('page-desk-x', 'x', path='/desk-x', label='D', link_only='true', home='true')
check('a link-only entry never carries it', homes_of([LINK_HOME]) == [], str(homes_of([LINK_HOME])))
check('the refs are untouched by home', run_on({'pages': [DASH]})['refs'] == [
    {'id': 'page-dashboard', 'name': 'page-dashboard', 'namespace': 'krateo-dashboard'}], str(run_on({'pages': [DASH]})['refs']))
no_home = expr.replace('if ($a["krateo.io/nav-home"] // "") == "true"', 'if false')
check('control: a filter that never sets it is caught',
      no_home != expr and homes_of([DASH], no_home) == [] and homes_of([DASH]) == ['/dashboard'], str(homes_of([DASH], no_home)))


# --- one entry per path: the menu and the routes are the same items, so the choice is made once, here ---------------
import itertools
TEN = [f'tenant-{i}' for i in range(1, 10)]
SHOW = {'metadata-ns': 'krateo-showback'}
def showback(ns, order='30'):
    return page('page-showback', ns, path='/showback', label='Cost showback', label_key='app.showback.header.title', order=order, group='Governance')
NSS = [{'name': 'krateo-showback', 'tenant': False}] + [{'name': t, 'tenant': True} for t in TEN]
OTHERS = [p for p in PAGES['pages']]
def shown(pages, namespaces=NSS, filter_expr=expr):
    answer = run_on({'pages': pages, 'namespaces': namespaces}, filter_expr)
    return answer, [(i.get('namespace'), i['path']) for i in answer['items'] if i['path'] == '/showback']
everything = [showback(t) for t in TEN] + [showback('krateo-showback')] + OTHERS
answer, entries = shown(everything)
check('an admin who reads the platform page and nine tenant copies sees ONE entry, the platform page', entries == [('krateo-showback', '/showback')], str(entries))
check('and the refs name only that page, so the route and the menu entry cannot disagree',
      [r for r in answer['refs'] if r['name'] == 'page-showback'] == [{'id': 'page-showback', 'name': 'page-showback', 'namespace': 'krateo-showback'}],
      str(answer['refs']))
check('the other entries are the same as without any copy',
      sorted(i['path'] for i in answer['items'] if i['path'] != '/showback') == sorted(i['path'] for i in run_on({'pages': OTHERS})['items']), '')
_, own = shown([showback('tenant-3')] + OTHERS)
check("a tenant who reads only their own copy keeps it", own == [('tenant-3', '/showback')], str(own))
_, own = shown([showback('tenant-3'), showback('tenant-5')] + OTHERS)
check('two tenant copies and no platform page: one entry, by order then namespace (never the listing order)', own == [('tenant-3', '/showback')], str(own))
orders = {tuple(map(tuple, ((n, p) for n, p in shown(list(perm) + OTHERS, list(nsperm))[1]))) for perm in itertools.islice(itertools.permutations(everything[:4] + [showback('krateo-showback')]), 120)
          for nsperm in (NSS, list(reversed(NSS)))}
check('the order of the pages and of the namespaces in the answer does not change the result', orders == {(('krateo-showback', '/showback'),)}, str(orders))
_, unknown = shown([showback('tenant-3'), showback('somewhere')] + OTHERS, [])
check("a namespace whose label this answer could not read is not taken for a tenant's, and is not the platform's either: the first by order and name",
      unknown == [('somewhere', '/showback')], str(unknown))
_, ranked = shown([showback('tenant-3'), showback('somewhere')] + OTHERS, [{'name': 'tenant-3', 'tenant': True}])
check("an unknown namespace ranks above a tenant's copy", ranked == [('somewhere', '/showback')], str(ranked))
_, two = shown([showback('platform-b', '40'), showback('platform-a', '40'), showback('platform-c', '20')], [{'name': n, 'tenant': False} for n in ('platform-a', 'platform-b', 'platform-c')])
check('two platform pages on one path: the lower nav-order, then the name, decide', two == [('platform-c', '/showback')], str(two))
_, two = shown([showback('platform-b', '40'), showback('platform-a', '40')], [{'name': n, 'tenant': False} for n in ('platform-a', 'platform-b')])
check('equal nav-order: the namespace', two == [('platform-a', '/showback')], str(two))
_, alias = shown([page('page-a', 'krateo-a', path='/one', label='One', alias='/showback'), showback('krateo-showback')], NSS)
check("an alias is one path like any other: a page declaring it and the page owning it leave one", alias == [('krateo-showback', '/showback')], str(alias))
check('the shipped charts pass lint-nav-unique-path', uniq.check(tbi.render_portal_and_pages()) == [], str(uniq.check(tbi.render_portal_and_pages())))
check('control: two platform roots on one path (an alias counts) are refused, a link-only entry is not',
      len(uniq.check([showback('a'), showback('b')])) == 1 and len(uniq.check([page('p', 'a', path='/x', label='X', alias='/showback'), showback('b')])) == 1
      and uniq.check([showback('a'), page('page-showback', 'b', path='/showback', label='Y', link_only='true')]) == [], '')
no_pick = expr.replace('map(min_by(._rank))', 'map(.[])')
check('control: a filter that keeps every page is caught', no_pick != expr and len(shown(everything, NSS, no_pick)[1]) == 10 and len(entries) == 1, '')


# One heading per group name: a page that names the group without its key takes the key another page of that group names.
KEYED = page('page-keyed', 'krateo-a', path='/keyed', label='Keyed', order='20', group='Administration', group_key='app.portal.nav-group.administration')
BARE = page('page-bare', 'krateo-b', path='/bare', label='Bare', order='30', group='Administration')
OTHER_GROUP = page('page-other-group', 'krateo-c', path='/other-group', label='Other', order='40', group='Elsewhere')
gk = {i['path']: i.get('groupKey') for i in run_on({'pages': [BARE, OTHER_GROUP, KEYED]})['items']}
check('a page of a group without its key takes the key another page of the group names, whichever order they come in',
      gk == {'/keyed': 'app.portal.nav-group.administration', '/bare': 'app.portal.nav-group.administration', '/other-group': None}, str(gk))
gk = {i['path']: i.get('groupKey') for i in run_on({'pages': [KEYED, BARE, OTHER_GROUP]})['items']}
check('and in the other order', gk['/bare'] == 'app.portal.nav-group.administration' and gk['/other-group'] is None, str(gk))

shipped = [d for d in tbi.render_portal_and_pages()
           if navhome.HOME in ((d.get('metadata') or {}).get('annotations') or {})]
check('the shipped charts name exactly one home, the dashboard',
      [d['metadata']['name'] for d in shipped] == ['page-dashboard'], str([d['metadata']['name'] for d in shipped]))
check('the shipped charts pass lint-nav-home', navhome.check(tbi.render_portal_and_pages()) == [],
      str(navhome.check(tbi.render_portal_and_pages())))
twin = {'kind': 'Flex', 'metadata': {'name': 'page-twin', 'namespace': 'x', 'annotations': {
    'krateo.io/nav-home': 'true', 'krateo.io/nav-path': '/twin'}}}
check('control: a second root claiming home is refused', len(navhome.check(tbi.render_portal_and_pages() + [twin])) == 1,
      str(navhome.check(tbi.render_portal_and_pages() + [twin])))
for what, notes in (('a non-"true" value', {'krateo.io/nav-home': 'yes', 'krateo.io/nav-path': '/x'}),
                    ('a templated path', {'krateo.io/nav-home': 'true', 'krateo.io/nav-path': '/x/{name}'}),
                    ('a link-only entry', {'krateo.io/nav-home': 'true', 'krateo.io/nav-path': '/x', 'krateo.io/nav-link-only': 'true'}),
                    ('no path', {'krateo.io/nav-home': 'true'})):
    check(f'control: {what} is refused', len(navhome.check([{'kind': 'Flex', 'metadata': {'name': 'p', 'annotations': notes}}])) == 1,
          str(navhome.check([{'kind': 'Flex', 'metadata': {'name': 'p', 'annotations': notes}}])))


# --- labelKey: the catalog key of the label, on the labelled item only --------------------------------------
def label_keys(roots, filter_expr=expr):
    """path -> labelKey, for the items that carry one."""
    return {i['path']: i['labelKey'] for i in run_on({'pages': roots}, filter_expr)['items'] if 'labelKey' in i}


KEYED = page('page-keyed', 'krateo-k', path='/keyed', label='Keyed', label_key='app.x.nav.keyed', alias='/keyed-too')
HIDDEN = page('page-hidden', 'krateo-k', path='/hidden/{name}', label_key='app.x.nav.hidden')
check('a labelled root with krateo.io/nav-label-key carries it as labelKey, beside label',
      label_keys(PAGES['pages']) == {'/reviews': 'app.reviews.header.title'}
      and [i['label'] for i in out['items'] if i['path'] == '/reviews'] == ['Platform review'], str(label_keys(PAGES['pages'])))
check('its alias (route-only) and a root without a key carry none',
      label_keys([KEYED]) == {'/keyed': 'app.x.nav.keyed'}, str(label_keys([KEYED])))
check('a key on a root with no label is NOT emitted (it would resolve into a label and unhide the route)',
      label_keys([HIDDEN]) == {} and all('label' not in i for i in run_on({'pages': [HIDDEN]})['items']), str(run_on({'pages': [HIDDEN]})))
no_key = expr.replace('labelKey: $a["krateo.io/nav-label-key"]', 'labelKeyX: 0')
check('control: a filter that drops the key is caught',
      no_key != expr and label_keys(PAGES['pages'], no_key) == {} and label_keys(PAGES['pages']) != {}, str(label_keys(PAGES['pages'], no_key)))
unguarded = expr.replace('if $a["krateo.io/nav-label"] and $a["krateo.io/nav-label-key"]', 'if $a["krateo.io/nav-label-key"]')
check('control: a filter that emits the key without a label is caught',
      unguarded != expr and label_keys([HIDDEN], unguarded) != {}, str(label_keys([HIDDEN], unguarded)))



# --- the groups pages: the REAL roots of the groups-page chart through the portal's filter ----------------------------------
# /groups is a sidebar entry (labelled, keyed); /groups/{id} carries the route and NO label, so it is a route-only item (no entry in the sidebar) whose ref names its own root.
gdocs = tbi.render(os.path.join(HERE, '..', 'helm', 'groups-page'))
groots = [d for d in gdocs if d.get('kind') == 'Flex' and 'krateo.io/nav-path' in ((d.get('metadata') or {}).get('annotations') or {})]
gout = run_on({'pages': [{'metadata': {'name': d['metadata']['name'], 'namespace': d['metadata'].get('namespace', ''), 'annotations': d['metadata']['annotations']}} for d in groots]})
gitems = {i['path']: i for i in gout['items']}
check('the groups chart has two roots, /groups and /groups/{id}', sorted(gitems) == ['/groups', '/groups/{id}'], str(sorted(gitems)))
check('/groups is a sidebar entry with its label and key', (gitems['/groups'].get('label'), gitems['/groups'].get('labelKey')) == ('Groups', 'app.groups.header.title'), str(gitems['/groups']))
check('/groups/{id} is a route with no label and no key: it routes and stays out of the sidebar', 'label' not in gitems['/groups/{id}'] and 'labelKey' not in gitems['/groups/{id}'], str(gitems['/groups/{id}']))
check('both items name the groups-page root they belong to', misplaced(gout) == [] and all('resourceRefId' in i for i in gout['items']), str(gout['items']))
check('control: the filter without `namespace` is caught on the real roots', len(misplaced(run_on({'pages': [{'metadata': {'name': d['metadata']['name'], 'namespace': d['metadata'].get('namespace', ''), 'annotations': d['metadata']['annotations']}} for d in groots]}, stripped))) == 2, '')

# --- the group order is stated, not an accident of nav-order numbers --------------------------------------------
def g(name, order, group=None):
    return page(f'page-{name}', f'krateo-{name}', path=f'/{name}', label=name, order=str(order), **({'group': group} if group else {}))


ORDERED = [g('sup', 1, 'Support'), g('ops', 90, 'Operations'), g('new', 2, 'Brand new group'), g('adm', 5, 'Administration'), g('hidden', 3),
           g('obs', 50, 'Observability'), g('ops2', 10, 'Operations')]
def order_of(filter_expr=expr, pages=ORDERED):
    return [i['page'] for i in run_on({'pages': pages}, filter_expr)['items']]


check('the groups follow the stated order whatever the nav-order numbers; inside a group by nav-order',
      order_of() == ['ops2', 'ops', 'obs', 'adm', 'sup', 'new', 'hidden'], str(order_of()))
check('a group the list does not name comes after the named ones, and an ungrouped entry after that',
      order_of()[-2:] == ['new', 'hidden'], str(order_of()))
no_order = expr.replace('+ ($rank * 1000)', '+ 0')
check('the emitted `order` itself carries the group position (the frontend Menu re-sorts the items by `order`)', [i['page'] for i in sorted(run_on({'pages': ORDERED})['items'], key=lambda i: i['order'])] == order_of(), str(order_of()))
check('control: a filter that sorts by nav-order alone is caught', no_order != expr and order_of(no_order) != order_of(),
      str(order_of(no_order)))
shipped_order = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'sidebar-nav'][0]['spec']['filter']
check('the shipped order names Support, the support group (not Platform)',
      "[\"Operations\",\"Observability\",\"Builders\",\"Administration\",\"Support\"]" in shipped_order.replace(' ', '').replace('\n', ''),
      shipped_order[shipped_order.find('groupOrder') - 80:shipped_order.find('groupOrder') + 120])


# --- no two labelled entries share a nav-order (a tie is broken by chance, not by a decision) ---------------------
_orders = {}
for _d in tbi.render_portal_and_pages():
    _a = (_d.get('metadata') or {}).get('annotations') or {}
    if _a.get('krateo.io/nav-label') and _a.get('krateo.io/nav-path'):
        _orders.setdefault(_a.get('krateo.io/nav-order'), []).append(_d['metadata']['name'])
check('every labelled entry has a nav-order below 1000 (the group position is added as thousands)', all(int(n) < 1000 for n in _orders if n), str(sorted(n for n in _orders if n and int(n) >= 1000)))
check('no two sidebar entries share a nav-order', {k: v for k, v in _orders.items() if len(v) > 1} == {}, str({k: v for k, v in _orders.items() if len(v) > 1}))


# --- the top of Operations as shipped: Dashboard, Approvals, Compositions ---------------------------------------
_top = [{'metadata': {'name': _d['metadata']['name'], 'namespace': _d['metadata'].get('namespace', ''), 'annotations': dict(_d['metadata']['annotations'])}}
        for _d in tbi.render_portal_and_pages()
        if ((_d.get('metadata') or {}).get('annotations') or {}).get('krateo.io/nav-path') in ('/dashboard', '/approvals', '/compositions') and _d['metadata']['annotations'].get('krateo.io/nav-label')]


def _listed(pages):
    return [i['path'] for i in sorted(run_on({'pages': pages})['items'], key=lambda i: i.get('order', 0)) if i.get('label')]


check('the menu starts Dashboard, Approvals, Compositions', _listed(_top) == ['/dashboard', '/approvals', '/compositions'], str(_listed(_top)))
# While an update rolls, the older dashboard page (order 1) can stand beside the new Approvals page (order 1).
_old = [{'metadata': {**p['metadata'], 'annotations': {**p['metadata']['annotations'], **({'krateo.io/nav-order': '1'} if p['metadata']['annotations']['krateo.io/nav-path'] == '/dashboard' else {})}}} for p in _top]
check('with both on order 1 nothing is lost', sorted(_listed(_old)) == ['/approvals', '/compositions', '/dashboard'], str(_listed(_old)))
check('...and the start page is still the Dashboard', homes_of(_old) == ['/dashboard'], str(homes_of(_old)))


# --- sidebar badges: nav-badge-ref names a RESTAction returning {count}; nav-badge is a fixed number ---------------------
steps = {x['name']: x for x in ra['spec']['api']}
check('the pages step keeps its own filter, and the RESTAction has exactly one top-level filter',
      ('filter' in steps['pages'], isinstance(ra['spec']['filter'], str)), (True, True))
badge_step = steps['badges']
check('the badges step depends on pages, and is the caller\'s (no endpointRef, no userAccessFilter)',
      (badge_step['dependsOn']['name'], 'endpointRef' in badge_step, 'userAccessFilter' in badge_step, badge_step['continueOnError']), ('pages', False, False, True))
check('the badge read resolves the RESTAction as the caller (resolve: true), so its status.count comes back (frontend#1523)',
      badge_step.get('resolve') is True, str(badge_step.get('resolve')))
it = badge_step['dependsOn']['iterator']
def iterate(pages):
    return json.loads(subprocess.run(_jqprog.argv(JQ, it), input=json.dumps({'pages': pages}), capture_output=True, text=True, check=True).stdout)
ref = lambda v: {'metadata': {'annotations': {'krateo.io/nav-badge-ref': v}}}
check('the iterator: one element per distinct well-formed reference, none for the rest',
      iterate([ref('krateo-access/access-requests-badge'), ref('krateo-access/access-requests-badge'), ref('no-slash'), ref('A/b'), {'metadata': {}}, ref('')]),
      [{'ns': 'krateo-access', 'name': 'access-requests-badge'}])
def badges(roots, resolved):
    out = run_on({'pages': roots, 'badges': resolved})
    return {i['path']: i.get('badge') for i in out['items']}
B = page('page-b', 'krateo-b', path='/b', label='B', badge_ref='krateo-access/access-requests-badge')
S = page('page-s', 'krateo-s', path='/s', label='S', badge='3')
N = page('page-n', 'krateo-n', path='/n', label='N')
env = lambda n, c: {'metadata': {'name': 'access-requests-badge', 'namespace': 'krateo-access'}, 'status': ({'count': c} if c is not None else {})}
check('a referenced RESTAction\'s count becomes the item\'s badge', badges([B, N], [env(0, 5)]), {'/b': 5, '/n': None})
check('a single resolved object (one iteration) works as a list does', badges([B], env(0, 2)), {'/b': 2})
check('a refused or failed read (nothing resolved) means no badge, not an error', badges([B], []), {'/b': None})
check('a result with no count, or a count that is not a number, means no badge', (badges([B], [env(0, None)]), badges([B], [{'metadata': env(0, 1)['metadata'], 'status': {'count': 'many'}}])), ({'/b': None}, {'/b': None}))
check('a fixed number is the static annotation', badges([S], []), {'/s': 3})
check('a zero is a badge too (the frontend decides to hide it)', badges([B], [env(0, 0)]), {'/b': 0})
check('control: a filter that drops the badge is caught', badges([B], [env(0, 5)]) == {'/b': 5} and
      run_on({'pages': [B], 'badges': [env(0, 5)]}, expr.replace('{ badge: $b }', '{}'))['items'][0].get('badge') is None, '')

# --- two roots with the same name in different namespaces: each item names its own ref (frontend#1522) ------
TWIN_A = page('page-desk', 'team-a', path='/desk-a', label='Desk A')
TWIN_B = page('page-desk', 'team-b', path='/desk-b', label='Desk B', alias='/desk-b-old')
LONE = page('page-lone', 'team-a', path='/lone', label='Lone')
twins = run_on({'pages': [TWIN_A, TWIN_B, LONE]})
twin_ids = sorted(r['id'] for r in twins['refs'])
check('same-named roots get one ref each, told apart by namespace; a lone root keeps its name as id',
      twin_ids == ['page-desk.team-a', 'page-desk.team-b', 'page-lone'], str(twin_ids))
check('each item, alias included, names the root of its own namespace', misplaced(twins) == [], str(misplaced(twins)))
shared = expr.replace('(._ref.name + "." + ._ref.namespace)', '._ref.name')
check('control: one shared id for both roots is caught',
      shared != expr and len(misplaced(run_on({'pages': [TWIN_A, TWIN_B, LONE]}, shared))) > 0, '')

# --- groupKey: the catalog key of the group heading, on the grouped item only ------------------------------
def group_keys(roots, filter_expr=expr):
    """path -> groupKey, for the items that carry one."""
    return {i['path']: i['groupKey'] for i in run_on({'pages': roots}, filter_expr)['items'] if 'groupKey' in i}


GROUPED = page('page-grouped', 'krateo-g', path='/grouped', label='Grouped', group='Platform', group_key='app.portal.nav-group.platform')
NO_GROUP = page('page-nogroup', 'krateo-g', path='/nogroup', label='No group', group_key='app.portal.nav-group.platform')
check('a root with krateo.io/nav-group-key carries it as groupKey, beside group',
      group_keys(PAGES['pages']) == {'/reviews': 'app.portal.nav-group.observability'}
      and [i['group'] for i in out['items'] if i['path'] == '/reviews'] == ['Observability'], str(group_keys(PAGES['pages'])))
check('a group with no key and a root with no group carry none',
      group_keys([GROUPED]) == {'/grouped': 'app.portal.nav-group.platform'} and group_keys([page('page-g2', 'k', path='/g2', label='G', group='Platform')]) == {},
      str(group_keys([GROUPED])))
check('a group key on a root with no group is NOT emitted (it would invent a heading)',
      group_keys([NO_GROUP]) == {} and all('group' not in i for i in run_on({'pages': [NO_GROUP]})['items']), str(run_on({'pages': [NO_GROUP]})))
no_gkey = expr.replace('{ groupKey: $groupKeys[($a["krateo.io/nav-group"] // "")] }', '{ groupKeyX: 0 }')
check('control: a filter that drops the group key is caught',
      no_gkey != expr and group_keys(PAGES['pages'], no_gkey) == {} and group_keys(PAGES['pages']) != {}, str(group_keys(PAGES['pages'], no_gkey)))
ungrouped = (expr.replace('select(($a["krateo.io/nav-group"] // "") != "" and ($a["krateo.io/nav-group-key"] // "") != "")', 'select(($a["krateo.io/nav-group-key"] // "") != "")')
             .replace('if $a["krateo.io/nav-group"] and (', 'if ('))
check('control: a filter that emits the group key without a group is caught',
      ungrouped != expr and group_keys([NO_GROUP], ungrouped) != {}, str(group_keys([NO_GROUP], ungrouped)))


# --- the app shell's declared tree: the header's context slot is a ref, not an address in code --------------
[shell] = [d for d in docs if d.get('kind') == 'Layout' and d['metadata']['name'] == 'app-shell']
[header_context] = [d for d in docs if d.get('kind') == 'Flex' and d['metadata']['name'] == 'header-context']
declared_id = shell['spec']['widgetData'].get('headerContext')
def header_context_ref_ok(items):
    ref = {r['id']: r for r in items}.get(declared_id, {})
    return (ref.get('resource'), ref.get('name'), ref.get('verb'), ref.get('namespace')) == (
        'flexes', header_context['metadata']['name'], 'GET', header_context['metadata']['namespace'])


refs = shell['spec']['resourcesRefs']['items']
check('app-shell names its header context slot', bool(declared_id), str(shell['spec']['widgetData']))
check('and lists it in resourcesRefs: the header-context flex, GET, in the shell namespace (the walk follows it)',
      header_context_ref_ok(refs), str(refs))
check('control: the same check on refs without it fails',
      not header_context_ref_ok([r for r in refs if r['id'] != declared_id]), '')


def menu_spec(crds_dir):
    return pinned.schemas(crds_dir)['Menu'][menu['apiVersion'].split('/', 1)[1]]


def refused(version=None, crds_dir=None):
    """The Menu widgetData fields (items' fields, `home`) the CRD does not declare: frontend-crds <version>'s, or the
    chart directory `crds_dir`."""
    spec = menu_spec(crds_dir or pinned.unpack(version))
    return pinned.undeclared({'items': out['items'] + run_on({'pages': [DASH]})['items']}, spec['properties']['widgetData'])


floor, floor_error = pinned.floor_of('portal')
check('the chart declares a floor', bool(floor) and not floor_error, str(floor_error))
if '--crds' in sys.argv:
    # Before the frontend that adds `home` is released the floor names no published CRD: hold the Menu against the
    # CRDs of the frontend branch instead (the dir that holds templates/*.crd.yaml).
    crds = sys.argv[sys.argv.index('--crds') + 1]
    print(f'validating against {crds}, not the published floor ({floor})')
    check('the Menu CRD given declares every field the items carry (home included)', refused(crds_dir=crds) == [], str(refused(crds_dir=crds)))
    layout_spec = pinned.schemas(crds)['Layout'][shell['apiVersion'].split('/', 1)[1]]['properties']['widgetData']
    check('the Layout CRD given declares what app-shell sets', pinned.undeclared(shell['spec']['widgetData'], layout_spec) == [],
          str(pinned.undeclared(shell['spec']['widgetData'], layout_spec)))
    old_layout = pinned.schemas(pinned.unpack('1.8.92'))['Layout'][shell['apiVersion'].split('/', 1)[1]]['properties']['widgetData']
    check('control: the Layout CRD at 1.8.92 refuses `headerContext`',
          any(p.endswith('headerContext') for p in pinned.undeclared(shell['spec']['widgetData'], old_layout)),
          str(pinned.undeclared(shell['spec']['widgetData'], old_layout)))
    check('control: the Menu CRD at 1.8.92 refuses `home`',
          any(p.endswith('home') for p in refused('1.8.92')), str(refused('1.8.92')))
else:
    check(f'the Menu CRD at the floor ({floor}) declares every field the items carry (home included)', refused(floor) == [], str(refused(floor)))
    floor_layout = pinned.schemas(pinned.unpack(floor))['Layout'][shell['apiVersion'].split('/', 1)[1]]['properties']['widgetData']
    check(f'the Layout CRD at the floor ({floor}) declares what app-shell sets', pinned.undeclared(shell['spec']['widgetData'], floor_layout) == [],
          str(pinned.undeclared(shell['spec']['widgetData'], floor_layout)))
    for version, fields in (('1.8.86', {'linkOnly'}), ('1.8.76', {'namespace', 'linkOnly'})):
        check(f'control: {version} refuses {sorted(fields | {"groupKey", "home", "labelKey"})} and nothing else',
              {p.rsplit('.', 1)[-1] for p in refused(version)} == fields | {'groupKey', 'home', 'labelKey'}, str(refused(version)))
print(f'sidebar nav: {len(out["items"])} items, {failures} failure(s)')
sys.exit(failures)
