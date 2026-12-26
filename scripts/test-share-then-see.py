#!/usr/bin/env python3
"""test-share-then-see: what the Access page WRITES when someone shares a composition is what the composition pages READ.

Two changes meet here. The Access page (helm/settings-page, form access-share) writes a Role per composition, or one per kind in a namespace, at one of three
levels. The composition pages read by name too (portal.sharedCompositionsStage, portal.compositionRows, the foundShared twins): a person who holds `get` on a
named composition finds it. This test takes the rules the share form's own jq writes, evaluates them the way the apiserver does for the recipient, feeds the
answers to the stages of the pages (the list stage answers only where `list` is held; the shared stage only where `get` is held on that name; the access
reviews with the verb asked) and runs the pages' own jq over them:

  open (view)   found in the list, the count, the search rows, the dashboard rows and the detail page; Edit and Pause greyed; Delete greyed
  change        the same; Edit and Pause usable; Delete greyed
  delete        the same; Delete usable
  ended         the Role is gone: the composition is in none of them
  one kind      every composition of that kind in that namespace, one created later too; none of another namespace or kind
  nothing else  a composition nobody shared, or one with another name, is in none of them

The recipient holds no CompositionDefinition right, so the list stage (which iterates the definitions they may list) answers nothing for them: every row
reaches them through the by-name read and is marked `sharedViaGet`.

Usage: test-share-then-see.py. Needs helm and jq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
import importlib.util, json, os, shutil, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def load(name, fn):
    s = importlib.util.spec_from_file_location(name, os.path.join(HERE, fn))
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


tbi = load('tbi', 'test-builder-install.py')
tas = load('tas', 'test-access-share.py')
tas.CHART = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'settings-page')))
fails = []


def expect(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


GROUP = 'composition.krateo.io'
VER = 'v1-3-0'
NS = 'team-payments'
PLURAL = 'orders'
KIND = 'Orders'
AV = f'{GROUP}/{VER}'

# ---------------------------------------------------------------- the rules the share form writes
def role_of(scope, form):
    """(namespace, rules) of the Role the form's own jq writes for this input."""
    return (tbi.jq(tas.op_expr(scope, 'create-role', 'metadata.namespace'), {'json': form}),
            tbi.jq(tas.op_expr(scope, 'create-role', 'rules'), {'json': form}))


def chosen(level, names):
    comps = ' '.join(f'{AV}|{KIND}|{PLURAL}|{NS}|{n}|uid-{n}' for n in names)
    return role_of('chosen', {'subjectKind': 'User', 'subjectName': 'grace', 'rights': level, 'compositions': comps})


def whole_kind(level, ns=NS):
    return role_of('kind', {'scope': 'kind', 'subjectKind': 'User', 'subjectName': 'grace', 'kindRights': level, 'kind': f'{AV}|{KIND}|{PLURAL}|{ns}'})


def allowed(roles, verb, ns, name):
    """The apiserver's answer for the recipient: some rule of a Role in that namespace names the verb, the group, the resource and (when it names any) the object."""
    for role_ns, rules in roles:
        if role_ns != ns:
            continue
        for r in rules:
            if GROUP in r.get('apiGroups', []) and PLURAL in r.get('resources', []) and verb in r.get('verbs', []) \
               and (not r.get('resourceNames') or name in r['resourceNames']):
                return True
    return False


def comp(name, ns=NS, uid=None):
    return {'kind': KIND, 'apiVersion': AV, 'metadata': {'name': name, 'namespace': ns, 'uid': uid or f'uid-{name}', 'creationTimestamp': '2026-12-01T10:00:00Z',
            'labels': {'krateo.io/composition-definition-name': 'orders', 'krateo.io/composition-definition-namespace': 'krateo-system'}},
            'spec': {'name': name}, 'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}], 'managed': []}}


def row(c):
    m = c['metadata']
    return {'uid': m['uid'], 'name': m['name'], 'ns': m['namespace'], 'ts': m['creationTimestamp'], 'kind': c['kind'], 'av': c['apiVersion'],
            'conditions': c['status']['conditions'], 'cd': 'orders', 'cdNs': 'krateo-system'}


ALL = [comp('orders-db'), comp('shop-api'), comp('orders-db', 'team-other', 'uid-other-ns'), comp('later-one')]


def shared_rows(roles, universe):
    """The by-name stage: every item the caller may `get` by name (a read as the caller, kept per item)."""
    return [c for c in universe if allowed(roles, 'get', c['metadata']['namespace'], c['metadata']['name'])]


# ---------------------------------------------------------------- the pages' own filters
PORTAL = tbi.render(os.path.join(REPO, 'helm', 'portal'))
COMPS = tbi.render(os.path.join(REPO, 'helm', 'compositions-page'), ['namespace=krateo-composition'])
CLUSTERS = tbi.render(os.path.join(REPO, 'helm', 'clusters-page'))
SEARCH = tbi.render(os.path.join(REPO, 'helm', 'search-page'))
DASH = tbi.render(os.path.join(REPO, 'helm', 'dashboard-page'))


def ra(ds, name):
    return next(d for d in ds if d.get('kind') == 'RESTAction' and d['metadata']['name'] == name)['spec']


ROWS_PROBE = '''apiVersion: templates.krateo.io/v1
kind: RESTAction
metadata:
  name: probe
  namespace: {{ .Release.Namespace }}
spec:
  api: []
  filter: |-
    {{ include "portal.compositionRows" . }}
'''


def rows_expression(chart):
    """portal.compositionRows as that chart carries it (portal, search-page and dashboard-page each hold their own byte-identical copy)."""
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, 'probe'); os.makedirs(os.path.join(d, 'templates'))
        open(os.path.join(d, 'Chart.yaml'), 'w').write('apiVersion: v2\nname: probe\nversion: 0.0.0-dev\n')
        shutil.copy(os.path.join(REPO, 'helm', chart, 'templates', '_composition-stages.tpl'), os.path.join(d, 'templates', '_composition-stages.tpl'))
        open(os.path.join(d, 'templates', 'probe.yaml'), 'w').write(ROWS_PROBE + '{{- define "portal.compositionRow" -}}{uid: .metadata.uid, name: .metadata.name, ns: .metadata.namespace, kind: .kind}{{- end -}}\n')
        return ra(tbi.render(d), 'probe')['filter']


ROWS = {c: rows_expression(c) for c in ('portal', 'search-page', 'dashboard-page')}


def seen_in_pages(roles, universe=ALL):
    """For every composition of the universe: where it appears for the recipient. A dict name/namespace -> set of pages."""
    shared = shared_rows(roles, universe)
    rs = [row(c) for c in shared]
    out = {}
    def mark(c, page):
        out.setdefault((c['name'], c['ns']), set()).add(page)
    # the compositions list (the portal's own filter, with the real stage answers: the list stage is empty for a person with no CompositionDefinition right)
    lst = tbi.jq(ra(PORTAL, 'compositions-list')['filter'], {'extras': {}, 'crds': [], 'allCompositions': [], 'sharedCompositions': rs})
    for r in lst.get('list') or []:
        mark(r, 'list')
        expect(f'list: {r["name"]} reached by name is marked', r.get('sharedViaGet'), True)
    # the search page's own filter (the typeahead and the /search page): the composition is a hit, with a link, for a term that matches its name
    srows = [dict(r, labels=[], wh=None) for r in rs]
    hits = tbi.jq(ra(SEARCH, 'global-search')['filter'], {'gateCompositions': True, 'q': 'o', 'extras': {'q': 'o'}, 'crds': [], 'comps': [], 'sharedCompositions': srows, 'compdefs': [], 'catalog': [], 'clusters': [], 'incidents': []})
    for it in (hits.get('items') or hits.get('list') or []) if isinstance(hits, dict) else []:
        if it.get('type') == 'composition':
            mark({'name': it['title'], 'ns': it['place']}, 'search')
            expect(f'search: {it["title"]} has a link to its page', it.get('link', '').startswith(f'/compositions/{it["place"]}/{it["title"]}'), True)
    # the dashboard's own layout filter: what the person owns decides the first visit
    dash = tbi.jq('def sha256: .; ' + ra(DASH, 'dashboard-layout')['filter'], {'username': 'grace', 'layoutCm': None, 'crds': [], 'allCompositions': [], 'sharedCompositions': rs, 'admin': [{'allowed': False}]})
    out['dashboard_owned'] = dash.get('owned')
    out['dashboard_first_visit'] = dash.get('firstVisit')
    for r in tbi.jq(ROWS['dashboard-page'], {'allCompositions': [], 'sharedCompositions': rs}) or []:
        mark(r, 'dashboard')
    # the count a cluster card and a cluster page show
    edge = {'name': 'edge', 'namespace': 'krateo-clusters', 'conn': 'Healthy'}
    def cl_row(r):
        return dict(r, cdNs='krateo-clusters', av=AV, apiStatus='', apiReason='', reason='', ready='True', placement=None)
    data = {'targets': [edge], 'compdefs': [{'name': 'orders', 'target': 'edge', 'ns': 'krateo-clusters', 'conn': 'Healthy', 'ver': '', 'kind': KIND, 'plural': PLURAL, 'version': VER}],
            'compositions': [[]], 'compositionsShared': [[cl_row(r) for r in rs]]}
    cnt = tbi.jq(ra(CLUSTERS, 'clusters-list')['filter'], data)
    def first(o):
        if isinstance(o, dict):
            if 'compositionCount' in o:
                return o['compositionCount']
            for v in o.values():
                x = first(v)
                if x is not None:
                    return x
        elif isinstance(o, list):
            for v in o:
                x = first(v)
                if x is not None:
                    return x
        return None
    out['count'] = first(cnt) or 0
    return out


def detail(roles, c):
    """The detail page for the recipient: the composition read by name, the two access reviews with the verbs asked."""
    m = c['metadata']
    ans = lambda verb: [{'verb': verb, 'group': GROUP, 'resource': PLURAL, 'namespace': m['namespace'], 'name': m['name'], 'allowed': allowed(roles, verb, m['namespace'], m['name'])}]
    found = allowed(roles, 'get', m['namespace'], m['name'])
    data = {'name': m['name'], 'namespace': m['namespace'], 'crds': [], 'found': [],
            'namedkind': [{'plural': PLURAL, 'version': VER, 'kind': KIND, 'group': GROUP}],
            'foundShared': [c] if found else [], 'maySync': ans('patch') if found else [], 'mayDelete': ans('delete') if found else []}
    out = tbi.jq(ra(COMPS, 'composition-detail')['filter'], data)
    return {'found': not (out.get('gone') or out.get('unreadable')) and out.get('notKnown') is False and ((out.get('detail') or {}).get('metadata') or {}).get('name') == m['name'],
            'edit_pause': (out.get('sync') or {}).get('state') != 'denied' and (out.get('may') or {}).get('pause') is not False,
            'delete': (out.get('may') or {}).get('delete') is not False, 'raw': out}


def names(seen, page):
    return sorted({k[0] for k, v in seen.items() if isinstance(k, tuple) and page in v})


# ---------------------------------------------------------------- the cases
PAGES = ('list', 'search', 'dashboard')
for level, edit_pause, delete in (('open', False, False), ('change', True, False), ('delete', True, True)):
    roles = [chosen(level, ['orders-db'])]
    seen = seen_in_pages(roles)
    for page in PAGES:
        expect(f'{level}: {page} shows exactly the one shared composition', names(seen, page), ['orders-db'])
        expect(f'{level}: {page} does not show the namesake in another namespace', page in seen.get(('orders-db', 'team-other'), set()), False)
    expect(f'{level}: the count is one', seen['count'], 1)
    expect(f'{level}: the dashboard counts one owned composition and is not a first visit', (seen['dashboard_owned'], seen['dashboard_first_visit']), (1, False))
    d = detail(roles, ALL[0])
    expect(f'{level}: the detail page opens', d['found'], True)
    expect(f'{level}: Edit and Pause usable' if edit_pause else f'{level}: Edit and Pause greyed', d['edit_pause'], edit_pause)
    expect(f'{level}: Delete usable' if delete else f'{level}: Delete greyed', d['delete'], delete)
    o = detail(roles, ALL[1])
    expect(f'{level}: a composition nobody shared does not open', o['found'], False)
    n = detail(roles, ALL[2])
    expect(f'{level}: the namesake in another namespace does not open', n['found'], False)

# two compositions in one share (one Role each in the product; the same rules here)
roles = [chosen('change', ['orders-db']), chosen('open', ['shop-api'])]
seen = seen_in_pages(roles)
expect('two shares: both are in the list', names(seen, 'list'), ['orders-db', 'shop-api'])
expect('two shares: the count is two', seen['count'], 2)
expect('two shares: levels are per composition (shop-api: Edit greyed, orders-db: Edit usable)', (detail(roles, ALL[1])['edit_pause'], detail(roles, ALL[0])['edit_pause']), (False, True))

# ended: the Role is gone
seen = seen_in_pages([])
for page in PAGES:
    expect(f'ended: {page} shows nothing', names(seen, page), [])
expect('ended: the count is zero', seen['count'], 0)
expect('ended: the dashboard owns nothing and is a first visit again', (seen['dashboard_owned'], seen['dashboard_first_visit']), (0, True))
expect('ended: the detail page does not open', detail([], ALL[0])['found'], False)

# the whole kind in one namespace, at each level; one created later is covered without a new share
for level, edit_pause, delete in (('open', False, False), ('change', True, False), ('delete', True, True)):
    roles = [whole_kind(level)]
    seen = seen_in_pages(roles)
    for page in PAGES:
        expect(f'kind/{level}: {page} shows every composition of the kind in the namespace, the later one too', names(seen, page), ['later-one', 'orders-db', 'shop-api'])
        expect(f'kind/{level}: {page} shows none of another namespace', page in seen.get(('orders-db', 'team-other'), set()), False)
    expect(f'kind/{level}: the count is three', seen['count'], 3)
    for c in (ALL[0], ALL[3]):
        d = detail(roles, c)
        expect(f'kind/{level}: {c["metadata"]["name"]} opens', d['found'], True)
        expect(f'kind/{level}: {c["metadata"]["name"]} Edit and Pause {"usable" if edit_pause else "greyed"}', d['edit_pause'], edit_pause)
        expect(f'kind/{level}: {c["metadata"]["name"]} Delete {"usable" if delete else "greyed"}', d['delete'], delete)
    expect(f'kind/{level}: another namespace does not open', detail(roles, ALL[2])['found'], False)

# CONTROL: the same recipient, with the pages as they were before reading by name, sees nothing: the test sees the difference
before = tbi.jq(ra(PORTAL, 'compositions-list')['filter'].replace('sharedCompositions', 'sharedCompositionsOff'), {'extras': {}, 'crds': [], 'allCompositions': [], 'sharedCompositions': [row(ALL[0])]})
expect('CONTROL: without the by-name rows the recipient sees nothing in the list', [r['name'] for r in before.get('list') or []], [])
# CONTROL: a share that stops at `get` cannot make Delete usable (the planted rules say delete; the form never writes them at the open level)
expect('CONTROL: the open level writes no patch and no delete', [r['verbs'] for r in chosen('open', ['orders-db'])[1]], [['get']])

for f in fails:
    print('FAIL', f)
print(f'{"FAILED" if fails else "ok"}: share then see ({len(fails)} failure(s))')
sys.exit(1 if fails else 0)
