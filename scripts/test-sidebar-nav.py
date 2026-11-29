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

`home` is the route `/` opens, resolved for the caller: the root annotated krateo.io/nav-home when the caller's
read holds it, else the first route of their navigation (link-only entries own none), else "". Held here: a
declared home that sorts late, one the caller cannot see, none declared, two claimants, a nav with no page.
The shipped charts carry exactly one (lint-nav-home); the Menu's `home` must be declared by the Menu CRD at the
floor, or, before the frontend that adds it is released, by the CRDs given as `--crds DIR`.

JQ=gojq runs the same checks on gojq. Exit code = failed checks.
"""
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
    page('page-reviews', 'krateo-reviews', path='/reviews', label='Platform review', order='14', group='Observability'),
    page('page-controller-builder', 'krateo-builders', path='/controller-builder', label='Controller Builder',
         order='23', alias='/kog-builder,/api-builder'),
    page('page-composition-detail', 'krateo-compositions', path='/compositions/{namespace}/{name}'),
    page('page-desk-team-a', 'team-a', path='/service-desk/team-a', label='Desk', link_only='true'),
]}


def run(expr):
    proc = subprocess.run([JQ, '-c', expr], input=json.dumps(PAGES), capture_output=True, text=True, check=False)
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
          {'path': '/service-desk/team-a', 'page': 'desk-team-a', 'order': 100, 'linkOnly': True, 'label': 'Desk'}],
      str([i for i in out['items'] if i.get('linkOnly')]))
stripped = expr.replace('namespace: $rootNs, ', '')
check('control: the filter without `namespace` is caught', stripped != expr and len(misplaced(run(stripped))) == 5,
      str(misplaced(run(stripped))))
[menu] = [d for d in docs if d.get('kind') == 'Menu' and d['metadata']['name'] == 'sidebar-nav']
check("the Menu's items and home are the filter's, as they are",
      [(t['forPath'], t['expression']) for t in menu['spec']['widgetDataTemplate']]
      == [('items', '${ .items }'), ('home', '${ .home }')],
      str(menu['spec']['widgetDataTemplate']))


# --- home: the route `/` opens, for this caller -------------------------------------------------------------
def home_of(roots, filter_expr=expr):
    return run_on({'pages': roots}, filter_expr)['home']


def run_on(pages, filter_expr):
    proc = subprocess.run([JQ, '-c', filter_expr], input=json.dumps(pages), capture_output=True, text=True, check=False)
    if proc.returncode:
        raise SystemExit(f'{JQ}: {proc.stderr}')
    return json.loads(proc.stdout)


DASH = page('page-dashboard', 'krateo-dashboard', path='/dashboard', label='Dashboard', order='50', home='true')
REVIEWS = PAGES['pages'][0]   # order 14: the first route once the dashboard is out of the way
BUILDER = PAGES['pages'][1]   # order 23
DESK = page('page-desk-team-a', 'team-a', path='/service-desk/team-a', label='Desk', order='1', link_only='true')

check('the declared home is the home, though it sorts after other pages',
      home_of([REVIEWS, BUILDER, DASH]) == '/dashboard', home_of([REVIEWS, BUILDER, DASH]))
check('a caller whose read does not hold the declared home gets the first page of their navigation',
      home_of([REVIEWS, BUILDER]) == '/reviews', home_of([REVIEWS, BUILDER]))
check('none declared: the first route, where `/` has always gone',
      home_of(PAGES['pages']) == '/reviews', home_of(PAGES['pages']))
check('a link-only entry owns no route, so it is never the first route',
      home_of([DESK, REVIEWS]) == '/reviews', home_of([DESK, REVIEWS]))
check('no page at all: no home, an empty string', home_of([]) == '', repr(home_of([])))
RIVAL = page('page-rival', 'krateo-a', path='/rival', label='Rival', order='20', home='true')
LATE = page('page-late', 'krateo-z', path='/late', label='Late', order='20', home='true')
check('two claimants: the lowest nav-order wins', home_of([DASH, RIVAL]) == '/rival', home_of([DASH, RIVAL]))
check('two claimants on one order: namespace/name decides, not list order',
      home_of([LATE, RIVAL]) == '/rival' and home_of([RIVAL, LATE]) == '/rival', f'{home_of([LATE, RIVAL])} {home_of([RIVAL, LATE])}')
check('a link-only entry cannot be the declared home',
      home_of([page('page-desk-x', 'x', path='/desk-x', label='D', link_only='true', home='true'), REVIEWS]) == '/reviews',
      home_of([page('page-desk-x', 'x', path='/desk-x', label='D', link_only='true', home='true'), REVIEWS]))
no_home = expr.replace('$declaredHome //', '')
check('control: a filter that ignores the declaration is caught',
      no_home != expr and home_of([REVIEWS, BUILDER, DASH], no_home) == '/reviews', home_of([REVIEWS, BUILDER, DASH], no_home))
no_skip = expr.replace('select(.linkOnly != true)', 'select(true)')
check('control: a first route that counts link-only entries is caught',
      no_skip != expr and home_of([DESK, REVIEWS], no_skip) == '/service-desk/team-a', home_of([DESK, REVIEWS], no_skip))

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
    return pinned.undeclared({'items': out['items'], 'home': out['home']}, spec['properties']['widgetData'])


floor, floor_error = pinned.floor_of('portal')
check('the chart declares a floor', bool(floor) and not floor_error, str(floor_error))
if '--crds' in sys.argv:
    # Before the frontend that adds `home` is released the floor names no published CRD: hold the Menu against the
    # CRDs of the frontend branch instead (the dir that holds templates/*.crd.yaml).
    crds = sys.argv[sys.argv.index('--crds') + 1]
    print(f'validating against {crds}, not the published floor ({floor})')
    check('the Menu CRD given declares every field the items and home carry', refused(crds_dir=crds) == [], str(refused(crds_dir=crds)))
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
    check(f'the Menu CRD at the floor ({floor}) declares every field the items and home carry', refused(floor) == [], str(refused(floor)))
    floor_layout = pinned.schemas(pinned.unpack(floor))['Layout'][shell['apiVersion'].split('/', 1)[1]]['properties']['widgetData']
    check(f'the Layout CRD at the floor ({floor}) declares what app-shell sets', pinned.undeclared(shell['spec']['widgetData'], floor_layout) == [],
          str(pinned.undeclared(shell['spec']['widgetData'], floor_layout)))
    for version, fields in (('1.8.86', {'linkOnly'}), ('1.8.76', {'namespace', 'linkOnly'})):
        check(f'control: {version} refuses {sorted(fields | {"home"})} and nothing else',
              {p.rsplit('.', 1)[-1] for p in refused(version)} == fields | {'home'}, str(refused(version)))
print(f'sidebar nav: {len(out["items"])} items, {failures} failure(s)')
sys.exit(failures)
