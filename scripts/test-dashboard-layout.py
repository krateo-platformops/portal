#!/usr/bin/env python3
"""Dashboard personalization (S7): a person's layout, over the chart's OWN jq.

WHAT IT GUARDS.
  - The layout is read AS THE CALLER, from the ConfigMap named by the SHA-256 of their username: the
    step has no endpointRef and no userAccessFilter (the apiserver's RBAC is the authorization), its path
    is exactly `/api/v1/namespaces/<layout.namespace>/configmaps/dashboard-<first 16 hex of sha256>`, and
    without a username it makes NO request (a prewarm has none: a half-built path is never dialled).
  - Three answers, and only these: 200 with layout.json is that layout; 200 without it is the default
    layout; 403 or 404 is "not enabled" (Customize disabled with the note, no section has a menu). Any
    other failure is `unreadable`, said apart: it says nothing about the installation. Everything but a
    layout is the default layout, never an error.
  - What comes out is always complete and safe: each chart section once, in the person's order; an id the
    chart does not have is dropped, a new chart section takes its default place, a value of the wrong kind
    is its default, a layout that does not parse is the default, a Namespace that is not a DNS label
    never reaches the address.
  - The page root places the person's sections in their order, minus the hidden, each folded or open as
    they chose; "Pinned" first and only when something is pinned; the note for hidden sections counts only
    sections that are always there; the default Namespace is the root's `queryDefaults`.
  - Hiding is presentation only: a hidden section's own widget is unchanged and still computes.
  - Every section menu item is a Button whose payload is the WHOLE new layout.json computed by the server
    (hide, move, collapse), whose Undo puts back the stored layout.json exactly, and whose confirmation
    (the words Agentiko's press asks with) names the change. Move up is not offered first, Move down last.
  - Agentiko and a person press the same control: `confirmAgentOnly` is on every write of the person's own
    layout, and nothing else in this chart sets it.
  - The Customize form: initial values from the layout, the submitted values produce the same layout the
    quick actions would (a round trip changes nothing), no field name is on screen (the identifiers are
    `hiddenFields`), and Reset removes the key (and can be undone).
  - Pinned compositions are the caller's own list: one that is gone or hidden from them is a row saying
    "Not available", never its details.
  - Every widget, as authored and as resolved in every case, validates against the frontend CRDs (with
    --crds DIR), closed the way the apiserver's strict field validation is.

HOW. The chart is rendered with helm. jq runs the chart's own programs; `sha256` (a snowplow builtin,
snowplow#1664, not in the jq binary) is supplied by a one-line shim that returns the SHA-256 of the case's
username, computed here with hashlib. Each case runs on its own, so a control reports every case it breaks.

Usage: test-dashboard-layout.py [--crds DIR]
"""
import argparse
import copy
import hashlib
import json
import os
import re
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
NS = 'krateo-system'
LAYOUT_NS = 'krateo-user-layouts'
IDS = ['guide', 'welcome', 'stats', 'health', 'tenants', 'capacity', 'needs', 'recent']
ALWAYS = ['stats', 'health', 'needs', 'recent']
LABELS = {'guide': 'Get started', 'welcome': 'Welcome cards', 'stats': 'Stat cards', 'health': 'Health of compositions', 'tenants': 'Tenants', 'capacity': 'Capacity in use',
          'needs': 'Needs you', 'recent': 'Recent changes'}
USER = 'dana'

failures = []
DASH = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def run(label, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - reported, counted, and the run goes on
        failures.append(f'{label}: {type(exc).__name__}: {str(exc).strip()[:400]}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy_dir = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), copy_dir], check=True)
        meta = os.path.join(copy_dir, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'd', copy_dir, '--namespace', NS], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template {chart} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    raise AssertionError(f'{kind}/{name} not in the rendered chart')


def sha16(user):
    return hashlib.sha256(user.encode()).hexdigest()[:16]


def jq(program, data, user=USER):
    """`program` over `data` with `sha256` supplied: the digest of `user`, as snowplow's builtin gives."""
    shim = f'def sha256: {json.dumps(hashlib.sha256(user.encode()).hexdigest())}; '
    proc = subprocess.run([JQ, '-c', shim + program], input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()[:400]}\n  program: {program[:200]}')
    outs = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    if len(outs) != 1:
        raise AssertionError(f'jq gave {len(outs)} values for {program[:120]}')
    return outs[0]


def query(text):
    """plumbing jqutil.MaybeQuery: the jq between `${` and its matching `}`, or None for a literal."""
    start = text.find('${') if isinstance(text, str) else -1
    if start < 0:
        return None
    depth, i = 1, start + 2
    while i < len(text):
        depth += {'{': 1, '}': -1}.get(text[i], 0)
        if depth == 0:
            return text[start + 2:i].strip()
        i += 1
    return None


def set_path(obj, path, value):
    """`a.b[0].c` set into obj, as snowplow's widgetDataTemplate forPath does."""
    keys = re.findall(r'[^.\[\]]+', path)
    for i, key in enumerate(keys):
        key = int(key) if key.isdigit() else key
        if i == len(keys) - 1:
            obj[key] = value
            return
        obj = obj[key]


def resolved(name, kind, ds, user=USER):
    """The widget as snowplow serves it: widgetData with each widgetDataTemplate entry applied to `ds`."""
    doc = named(DASH, kind, name)
    data = copy.deepcopy(doc['spec']['widgetData'])
    for entry in doc['spec'].get('widgetDataTemplate') or []:
        program = query(entry['expression'])
        set_path(data, entry['forPath'], jq(program, ds, user) if program else entry['expression'])
    return data


def refs_of(name, kind, ds, user=USER):
    """The resourcesRefs the widget serves: its static items, then its resourcesRefsTemplate over `ds`."""
    doc = named(DASH, kind, name)
    out = list(doc['spec'].get('resourcesRefs', {}).get('items') or [])
    for entry in doc['spec'].get('resourcesRefsTemplate') or []:
        it = query(entry['iterator']) if entry.get('iterator') else None
        elements = jq(it, ds, user) if it else [ds]
        for element in elements:
            ref = {}
            for k, v in entry['template'].items():
                program = query(v) if isinstance(v, str) else None
                ref[k] = jq(program, element, user) if program else v
            out.append(ref)
    return out


# --- fixtures ------------------------------------------------------------------------------------------
def cm(layout=None, raw=None, user=USER):
    data = {}
    if layout is not None:
        data['layout.json'] = json.dumps(layout)
    if raw is not None:
        data['layout.json'] = raw
    obj = {'metadata': {'name': f'dashboard-{sha16(user)}', 'namespace': LAYOUT_NS}}
    if data:
        obj['data'] = data
    return obj


def ra_in(layout=None, raw=None, error=None, user=USER, absent=False):
    d = {}
    if user is not None:
        d['username'] = user
    if error is not None:
        d['layoutError'] = error
    elif not absent and user:
        d['layoutCm'] = cm(layout, raw, user)
    return d


def sec(i, visible=True, collapsed=False, order=None):
    return {'id': i, 'visible': visible, 'collapsed': collapsed, 'order': IDS.index(i) if order is None else order}


def doc(sections=None, pinned=None, namespaces=None):
    return {'version': 1, 'sections': sections if sections is not None else [sec(i) for i in IDS],
            'pinned': pinned or [], 'scope': {'namespaces': namespaces or []}}


def layout_out(**kw):
    return jq(named(DASH, 'RESTAction', 'dashboard-layout')['spec']['filter'], ra_in(**kw), kw.get('user', USER) or USER)


def order_of(out):
    return [s['id'] for s in out['sections']]


STATUS = lambda code: [{'kind': 'Status', 'code': code, 'reason': 'x', 'message': 'a raw upstream message'}]  # noqa: E731


def load():
    DASH[:] = render('dashboard-page')


CASES = {}


def case(label):
    def wrap(fn):
        CASES[label] = fn
        return fn
    return wrap


# --- 1. the read ---------------------------------------------------------------------------------------
@case('the layout is read as the caller, from the hashed name, and not without a username')
def _():
    ra = named(DASH, 'RESTAction', 'dashboard-layout')
    stage = ra['spec']['api'][0]
    check('the step reads the layout ConfigMap and nothing else', [s['name'] for s in ra['spec']['api']], ['layoutCm'])
    check('dialled as the caller: no endpointRef, no userAccessFilter', ('endpointRef' in stage, 'userAccessFilter' in stage), (False, False))
    check('a failed read never stops the page', (stage.get('continueOnError'), stage.get('errorKey')), (True, 'layoutError'))
    it = stage['dependsOn']['iterator']
    check('with no username the iterator is empty, so no request is made', jq(it, {}), [])
    check('with an empty username too', jq(it, {'username': ''}), [])
    elements = jq(it, {'username': USER})
    check('with a username, exactly one request', len(elements), 1)
    path = jq(query(stage['path']), elements[0])
    check('the path', path, f'/api/v1/namespaces/{LAYOUT_NS}/configmaps/dashboard-{sha16(USER)}')
    check('the name is lowercase hex, 16 long', bool(re.fullmatch(r'dashboard-[0-9a-f]{16}', path.rsplit('/', 1)[1])), True)
    # The vectors acmp's provisioner publishes (sha256 of the UTF-8 bytes, first 16 hex), so the name the
    # chart reads is the name the provisioner made, byte for byte, mixed case and non-ASCII included.
    for user, want in (('alice', '2bd806c97f0e00af'), ('john.doe', '30f69670bba25e88'), ('Alice.Smith', '2ece82500f534e45'),
                       ('Zo\u00eb.M\u00fcller', 'a3de12a9387a4b55'), ('admin', '8c6976e5b5410415')):
        check(f'vector {user}', sha16(user), want)
        check(f'the path for {user}', jq(query(stage['path']), {'username': user}, user), f'/api/v1/namespaces/{LAYOUT_NS}/configmaps/dashboard-{want}')
    other = jq(query(stage['path']), {'username': 'x.y'}, 'x.y')
    third = jq(query(stage['path']), {'username': 'x-y'}, 'x-y')
    check('x.y and x-y do not collide', other != third, True)


# --- 2. the three answers --------------------------------------------------------------------------------
@case('the three answers: 200 with a layout, 200 without, 403 or 404')
def _():
    out = layout_out(layout=doc([sec('needs', order=0), sec('stats', visible=False, order=1)] + [sec(i, order=2 + n) for n, i in enumerate(['welcome', 'health', 'capacity', 'recent'])]))
    check('200 with a layout: ready', (out['state'], out['available']), ('ready', True))
    check('200 with a layout: that order', order_of(out), ['needs', 'guide', 'stats', 'welcome', 'health', 'capacity', 'tenants', 'recent'])
    out = layout_out()
    check('200 without layout.json: the default layout', (out['state'], out['available'], order_of(out), out['raw']), ('ready', True, IDS, ''))
    check('default: all visible, none collapsed', [(s['visible'], s['collapsed']) for s in out['sections']], [(True, False)] * 8)
    for code in (403, 404):
        out = layout_out(error=STATUS(code))
        check(f'{code}: disabled, and the default layout', (out['state'], out['available'], order_of(out)), ('disabled', False, IDS))
    check('a mix of 403 and 404 is still "not enabled"', layout_out(error=STATUS(403) + STATUS(404))['state'], 'disabled')
    for label, err in (('500', STATUS(500)), ('403 with a 500', STATUS(403) + STATUS(500)), ('a bare string', ['context deadline exceeded'])):
        out = layout_out(error=err)
        check(f'{label}: unreadable, not "not enabled"', (out['state'], out['available']), ('unreadable', False))
    out = layout_out(user=None)
    check('no username (prewarm): anonymous, the default, and no name', (out['state'], order_of(out), out['cmName']), ('anonymous', IDS, ''))
    check('the answer names the ConfigMap the writers patch', layout_out()['cmName'], f'dashboard-{sha16(USER)}')


@case('what comes out is always complete and safe')
def _():
    out = layout_out(layout=doc([sec('recent', order=0), {'id': 'nonsense', 'visible': False, 'order': 1}, sec('stats', order=2)]))
    check('an id the chart lacks is dropped; the rest keep the person\'s order, the new ones their default place',
          order_of(out), ['recent', 'guide', 'welcome', 'stats', 'health', 'tenants', 'capacity', 'needs'])
    check('every chart section exactly once', sorted(order_of(out)), sorted(IDS))
    out = layout_out(layout={'sections': [{'id': 'stats', 'visible': 'no', 'collapsed': 1, 'order': 'first'}]})
    check('a value of the wrong kind is its default', [(s['visible'], s['collapsed']) for s in out['sections'] if s['id'] == 'stats'], [(True, False)])
    check('and the order stays the default', order_of(out), IDS)
    out = layout_out(layout={'sections': [sec('stats'), sec('stats', visible=False)]})
    check('a repeated id: the first wins', [s['visible'] for s in out['sections'] if s['id'] == 'stats'], [True])
    for label, raw in (('not JSON', '{nope'), ('an array', '[1,2]'), ('a string', '"x"'), ('null', 'null'), ('empty', '')):
        out = layout_out(raw=raw)
        check(f'layout.json that is {label}: the default layout', (order_of(out), out['pinned'], out['scope']['namespaces']), (IDS, [], []))
    check('the raw text is kept for Undo', layout_out(raw='{nope')['raw'], '{nope')
    out = layout_out(layout={'sections': 'x', 'pinned': 'y', 'scope': 'z'})
    check('sections, pinned and scope of the wrong kind: defaults', (order_of(out), out['pinned'], out['scope']), (IDS, [], {'namespaces': [], 'projects': ''}))


@case('pinned and the default Namespace are read defensively')
def _():
    p = lambda k, n, m: {'kind': k, 'namespace': n, 'name': m}  # noqa: E731
    out = layout_out(layout=doc(pinned=[p('App', 'team-a', 'one'), p('App', 'team-a', 'one'), {'kind': 'App'}, 'x', p('App', 'team-b', 2), p('Db', 'team-b', 'two')]))
    check('pins: deduplicated, malformed dropped, order kept', out['pinned'], [p('App', 'team-a', 'one'), p('Db', 'team-b', 'two')])
    out = layout_out(layout=doc(pinned=[p('App', 'ns', f'c{i}') for i in range(30)]))
    check('at most 20 pins', len(out['pinned']), 20)
    out = layout_out(layout=doc(namespaces=['team-b', 'team-a', 'team-a', 'Team_A', 'a/b', '-x', 'x-', '', 'a' * 64, 5]))
    check('the default Namespaces: DNS labels only, sorted, once', out['scope'], {'namespaces': ['team-a', 'team-b'], 'projects': 'team-a,team-b'})
    out = layout_out(layout={'sections': [sec('stats')], 'scope': {'namespaces': 'team-a'}})
    check('scope.namespaces that is not a list: none', out['scope'], {'namespaces': [], 'projects': ''})
    check('a pin or a scope without a readable layout is not there', (layout_out(error=STATUS(403))['pinned'], layout_out(error=STATUS(403))['scope']['namespaces']), ([], []))


@case('hidden sections are counted only when they are always there')
def _():
    hide = lambda *ids: doc([sec(i, visible=i not in ids) for i in IDS])  # noqa: E731
    check('two always-there sections hidden', layout_out(layout=hide('stats', 'recent'))['hidden'], 2)
    check('capacity and welcome hide themselves for want of data: not counted', layout_out(layout=hide('capacity', 'welcome'))['hidden'], 0)
    check('nothing hidden', layout_out()['hidden'], 0)
    note = lambda n: resolved('dashboard-hidden-note', 'Paragraph', {'hidden': n})['text']  # noqa: E731
    check('the note says it', (note(0), note(1), note(2)), (
        '', '1 section is hidden. It is still kept up to date. Customize shows it again.',
        '2 sections are hidden. They are still kept up to date. Customize shows them again.'))


# --- 3. the page root -----------------------------------------------------------------------------------
def placed(layout=None, **kw):
    out = layout_out(layout=layout, **kw)
    root = resolved('page-dashboard', 'Flex', out)
    return [i['resourceRefId'] for i in root['items']], root, out


def placed_from(ds):
    root = resolved('page-dashboard', 'Flex', ds)
    return [i['resourceRefId'] for i in root['items']], root, ds


OPEN = {'guide': 'dashboard-section-guide', 'welcome': 'dashboard-section-welcome', 'stats': 'dashboard-section-stats', 'health': 'dashboard-section-health', 'tenants': 'dashboard-section-tenants',
        'capacity': 'dashboard-section-capacity', 'needs': 'dashboard-needs-you', 'recent': 'dashboard-recent-changes'}
FRAME = ['dashboard-page-header', 'dashboard-trial', 'dashboard-controls']


TODAY = ['dashboard-page-header', 'dashboard-trial', 'onboarding-empty', 'dashboard-inbox-body', 'dashboard-recent-changes']


@case('the root places today\'s dashboard when nothing is saved')
def _():
    items, root, _out = placed()
    check('enabled, nothing saved: header, trial, the sections in the default order with the filter bar above the first inbox section and the calm line after Needs you',
          items, ['dashboard-page-header', 'dashboard-trial', OPEN['guide'], OPEN['welcome'], 'dashboard-controls'] + [OPEN[i] for i in IDS[2:7]] + ['dashboard-footer', OPEN['recent']])
    check('no default Namespace', root['queryDefaults'], [{'name': 'projects', 'value': ''}])
    for state, err in (('not enabled (404)', STATUS(404)), ('forbidden (403)', STATUS(403)), ('unreadable', STATUS(500))):
        items, _root, _out = placed(error=err)
        check(f'{state}: exactly the dashboard as it was, item for item', items, TODAY)
    check('anonymous (prewarm): the same', placed(user=None)[0], TODAY)
    root_doc = named(DASH, 'Flex', 'page-dashboard')['spec']
    check('the root declares the identity its answer depends on, and the layout as its data', (root_doc.get('identityContext'), root_doc['apiRef']['name']), (['username'], 'dashboard-layout'))


def src(*keys, items=1):
    return [{'key': k, 'inView': True, 'failed': False, 'items': items} for k in keys]


# Inbox answers (the fields the placing conditions read) and compositions-list answers, per scenario.
SCENARIOS = {
    'everything': ({'sources': src('incidents', 'alerts', 'compositions'), 'facets': [{'show': True}], 'chips': [{'x': 1}], 'health': {'summary': 's'}, 'capacity': {'rows': []}}, {'list': [{'name': 'a'}]}),
    'quiet': ({'sources': src('compositions', items=0), 'facets': [{'show': False}], 'chips': [], 'health': {'summary': 's'}, 'capacity': None, 'compositions': {}}, {'list': [{'name': 'a'}]}),
    'one namespace': ({'sources': src('compositions'), 'facets': [{'show': False}], 'chips': [], 'health': {'summary': 's'}, 'capacity': {'rows': []}}, {'list': [{'name': 'a'}]}),
    'no source in view': ({'sources': [], 'facets': [], 'chips': [], 'health': None, 'capacity': None}, {'list': [{'name': 'a'}]}),
    'first run': ({'sources': src('incidents', 'alerts'), 'facets': [{'show': True}], 'chips': [], 'health': None, 'capacity': None}, {'list': []}),
    'first run, no sources': ({'sources': [], 'facets': [], 'chips': [], 'health': None, 'capacity': None}, {'list': []}),
}


def wrapper_inner(name, kind, ds):
    return [p['resourceRefId'] for p in resolved(name, kind, ds)['items']]


def flattened(items, inbox, comps):
    """The widgets a dashboard draws, in order, for a list of the root's items: a container opens into what it places,
    a section into the widget it wraps, a section with no panel into nothing."""
    out = []
    for ref in items:
        if ref in ('dashboard-controls', 'dashboard-footer', 'dashboard-inbox-body'):
            kind = 'Flex'
            sub = [i['resourceRefId'] for i in resolved(ref, kind, inbox)['items']]
            # `dashboard-tenants` is placed by the body always and draws nothing for a caller who is not an admin
            # (its own RESTAction's answer, test-dashboard-tenants.py), so it is not among what the dashboard draws.
            out.extend([i for i in sub if i != 'dashboard-tenants'])
        elif ref.startswith('dashboard-section-'):
            base = ref.replace('-collapsed', '')
            # The Tenants section reads its own RESTAction (dashboard-tenants), which answers a caller who is not an admin
            # with nothing (test-dashboard-tenants.py): the dashboard of everyone else is what it was.
            ds = comps if base.endswith('welcome') else ({} if base.endswith('tenants') else inbox)
            panels = resolved(ref, 'Collapse', ds)['items']
            out.extend([panels[0]['resourceRefId'].removesuffix('-body')] if panels else [])
        elif ref == 'dashboard-tenants':
            out.extend([])
        elif ref in ('dashboard-needs-you', 'dashboard-needs-you-collapsed'):
            # Its own jq builds a card per source with something for someone (tested by test-dashboard-inbox.py);
            # it draws exactly when one source is failed or has items, the condition the old body placed it by.
            out.extend(['dashboard-needs-you'] if any(s['inView'] and (s['failed'] or s['items'] > 0) for s in inbox['sources']) else [])
        elif ref == 'onboarding-empty':
            out.extend(['onboarding-empty'] if resolved(ref, 'Listy', comps)['dataSource'] else [])
        else:
            out.append(ref)
    return out


@case('where personalization is enabled and nothing is saved, the dashboard draws what it drew before, in the same order')
def _():
    for name, (inbox, comps) in SCENARIOS.items():
        before = flattened(TODAY, inbox, comps)
        after = flattened(placed()[0], inbox, comps)
        check(f'{name}: the same widgets in the same order', after, before)
        for state, err in (('not enabled', STATUS(404)), ('unreadable', STATUS(500))):
            check(f'{name}, {state}: the same widgets in the same order', flattened(placed(error=err)[0], inbox, comps), before)


@case('the root places their sections, their order, folded or open, minus the hidden')
def _():
    layout = doc([sec('needs', order=0), sec('recent', collapsed=True, order=1), sec('stats', visible=False, order=2),
                  sec('welcome', order=3), sec('health', collapsed=True, order=4), sec('capacity', order=5)])
    items, root, _out = placed(layout)
    check('order, folded variants, the hidden one absent, the note for it; the filter bar above the first inbox section, the calm line right after Needs you',
          items, ['dashboard-page-header', 'dashboard-trial', 'dashboard-controls', 'dashboard-needs-you', 'dashboard-footer', 'dashboard-section-guide', 'dashboard-recent-changes-collapsed',
                  'dashboard-section-welcome', 'dashboard-section-health-collapsed', 'dashboard-section-tenants', 'dashboard-section-capacity', 'dashboard-hidden-note'])
    items, _r, _o = placed(doc([sec('needs', visible=False, order=0)] + [sec(i, order=n + 1) for n, i in enumerate([x for x in IDS if x != 'needs'])]))
    check('Needs you hidden: the calm line stays at its place', items.index('dashboard-footer'), items.index('dashboard-section-guide') - 1)
    items, _r, _o = placed(doc([sec(i, visible=(i == 'welcome'), order=n) for n, i in enumerate(IDS)]))
    check('no inbox section shown: the filter bar still has a place', 'dashboard-controls' in items, True)
    items, _root, _out = placed(doc(pinned=[{'kind': 'App', 'namespace': 'a', 'name': 'b'}], namespaces=['team-a', 'team-b']))
    check('Pinned comes first, before every section', items[:4], ['dashboard-page-header', 'dashboard-trial', 'dashboard-pinned', OPEN['guide']])
    _items, root, _out = placed(doc(namespaces=['team-b', 'team-a']))
    check('the default Namespaces are the root\'s queryDefaults', root['queryDefaults'], [{'name': 'projects', 'value': 'team-a,team-b'}])
    allrefs = {r['id'] for r in named(DASH, 'Flex', 'page-dashboard')['spec']['resourcesRefs']['items']}
    for layout in (doc(), layout):
        got, _r, _o = placed(layout)
        check('every placed widget is a ref of the root', [i for i in got if i not in allrefs], [])


@case('every section id agrees across the chart')
def _():
    doc_ra = named(DASH, 'RESTAction', 'dashboard-layout')['spec']['filter']
    check('the layout RESTAction knows exactly the chart\'s sections', re.search(r'def ids: (\[.*?\]);', doc_ra).group(1), json.dumps(IDS).replace('", "', '", "'))
    for i in IDS:
        for suffix in ('', '-collapsed'):
            name = OPEN[i] + suffix
            named(DASH, 'Collapse', name)
        named(DASH, 'Dropdown', f'dashboard-menu-{i}')
        for a in ('hide', 'up', 'down', 'collapse'):
            named(DASH, 'Button', f'dashboard-act-{i}-{a}')
    check('the open and folded copies differ only in which panel starts open',
          [(named(DASH, 'Collapse', OPEN[i])['spec']['widgetData']['defaultActiveKey'] != [],
            named(DASH, 'Collapse', OPEN[i] + '-collapsed')['spec']['widgetData']['defaultActiveKey'])
           for i in IDS], [(True, [])] * 8)


# --- 4. the section menus -------------------------------------------------------------------------------
def menu(i, layout=None, **kw):
    out = layout_out(layout=layout, **kw)
    return [x['resourceRefId'].split(f'dashboard-act-{i}-')[1] for x in resolved(f'dashboard-menu-{i}', 'Dropdown', out)['items']]


@case('a section menu offers what can be done, and nothing where personalization is not enabled')
def _():
    check('a middle section', menu('health'), ['hide', 'up', 'down', 'collapse'])
    check('the first: no Move up', menu('guide'), ['hide', 'down', 'collapse'])
    check('the last: no Move down', menu('recent'), ['hide', 'up', 'collapse'])
    layout = doc([sec('stats', visible=False)] + [sec(i, order=n + 1) for n, i in enumerate([x for x in IDS if x != 'stats'])])
    check('the first VISIBLE one is first, a hidden one above it does not count', menu('guide', layout), ['hide', 'down', 'collapse'])
    check('a hidden section has no menu (it is not drawn)', menu('stats', layout), [])
    for label, kw in (('not enabled', {'error': STATUS(404)}), ('forbidden', {'error': STATUS(403)}), ('unreadable', {'error': STATUS(500)}), ('no identity', {'user': None})):
        check(f'{label}: no section has a menu', [menu(i, **kw) for i in IDS], [[] for _ in IDS])
    check('Pinned has Unpin all, only when something is pinned and the layout is usable',
          [[x['resourceRefId'] for x in resolved('dashboard-menu-pinned', 'Dropdown', layout_out(layout=lay, **kw))['items']]
           for lay, kw in ((doc(pinned=[{'kind': 'A', 'namespace': 'n', 'name': 'm'}]), {}), (doc(), {}), (None, {'error': STATUS(403)}))],
          [['dashboard-act-pinned-clear'], [], []])
    for i in IDS:
        w = named(DASH, 'Dropdown', f'dashboard-menu-{i}')['spec']
        check(f'{i}: the menu\'s Buttons are mounted before it opens (Agentiko presses them), and its data is the caller\'s',
              (w['widgetData']['keepMounted'], w.get('identityContext')), (True, ['username']))


# --- 5. the actions -------------------------------------------------------------------------------------
def button(i, a, layout=None, **kw):
    out = layout_out(layout=layout, **kw)
    data = resolved(f'dashboard-act-{i}-{a}', 'Button', out)
    return data, data['actions']['rest'][0], out


def stored_doc(action):
    return json.loads(action['payload']['data']['layout.json'])


@case('hide, move and collapse each compute the whole new layout')
def _():
    layout = doc([sec('stats', order=0), sec('health', collapsed=True, order=1), sec('welcome', visible=False, order=2),
                  sec('needs', order=3), sec('capacity', order=4), sec('recent', order=5), sec('guide', order=6)],
                 pinned=[{'kind': 'App', 'namespace': 'a', 'name': 'b'}], namespaces=['team-a'])
    _d, act, out = button('health', 'hide', layout)
    new = stored_doc(act)
    check('hide: that section is hidden, nothing else changes', [(s['id'], s['visible'], s['collapsed'], s['order']) for s in new['sections']],
          [('stats', True, False, 0), ('health', False, True, 1), ('welcome', False, False, 2), ('needs', True, False, 3), ('capacity', True, False, 4), ('tenants', True, False, 5), ('recent', True, False, 6), ('guide', True, False, 7)])
    check('hide: the pins and the default Namespace are carried', (new['pinned'], new['scope'], new['version']), ([{'kind': 'App', 'namespace': 'a', 'name': 'b'}], {'namespaces': ['team-a']}, 1))
    _d, act, _o = button('health', 'collapse', layout)
    check('collapse: a folded section is expanded', [s['collapsed'] for s in stored_doc(act)['sections'] if s['id'] == 'health'], [False])
    _d, act, _o = button('stats', 'collapse', layout)
    check('collapse: an open section is folded', [s['collapsed'] for s in stored_doc(act)['sections'] if s['id'] == 'stats'], [True])
    _d, act, _o = button('needs', 'up', layout)
    check('up: swaps with the visible neighbour, passing the hidden one (the hidden one keeps its place in the list)',
          [s['id'] for s in stored_doc(act)['sections']], ['stats', 'needs', 'welcome', 'health', 'capacity', 'tenants', 'recent', 'guide'])
    _d, act, _o = button('health', 'down', layout)
    new = stored_doc(act)
    check('down: swaps with the next visible one', [s['id'] for s in new['sections']], ['stats', 'needs', 'welcome', 'health', 'capacity', 'tenants', 'recent', 'guide'])
    check('the new document\'s order is the place in the array', [s['order'] for s in new['sections']], list(range(8)))
    _d, act, _o = button('guide', 'down', layout)
    check('a move with nowhere to go changes nothing', [s['id'] for s in stored_doc(act)['sections']], ['stats', 'health', 'welcome', 'needs', 'capacity', 'tenants', 'recent', 'guide'])
    new = stored_doc(button('stats', 'hide', None)[1])
    check('from the default layout (no key stored), each of them writes a complete document', sorted(s['id'] for s in new['sections']), sorted(IDS))


@case('every action is the person\'s own write: audited, undoable, and confirmed only when an agent presses it')
def _():
    layout = doc()
    for i in IDS:
        for a in ('hide', 'up', 'down', 'collapse'):
            data, act, out = button(i, a, layout)
            tag = f'{i}/{a}'
            check(f'{tag}: a merge PATCH target and the person\'s-own flag', (act['type'], act['resourceRefId'], act['confirmAgentOnly'], act['headers']), ('rest', 'layout-cm', True, []))
            check(f'{tag}: the payload is only data["layout.json"], a string', list(act['payload']), ['data'])
            check(f'{tag}: ...a JSON document', isinstance(json.loads(act['payload']['data']['layout.json']), dict), True)
            check(f'{tag}: Undo puts the stored layout.json back exactly', act['undo'], {'restore': [{'name': 'data["layout.json"]', 'value': out['raw']}]})
            conf = act['confirmation']
            check(f'{tag}: the words Agentiko\'s press asks with', (conf['title'], conf['okLabel']), ('Agentiko wants to change your dashboard', 'Allow'))
            check(f'{tag}: they name the change and where it is saved', (LABELS[i] in conf['message'], conf['message'].endswith('Saved to your account.')), (True, True))
            check(f'{tag}: the toast says what was saved', (LABELS[i] in act['successMessage'], act['successMessage'].endswith('Saved to your account.')), (True, True))
            check(f'{tag}: no field name on screen', [k for k in re.findall(r'layout\.json|\bvisible\b|data\[|\bsections\b|\bpayload\b|\bkind\b', conf['message'] + act['successMessage'] + data['label'])], [])
    stored = {'version': 1, 'sections': [sec('stats', collapsed=True)] + [sec(i, order=n + 1) for n, i in enumerate(IDS[:1] + IDS[2:])], 'pinned': [], 'scope': {'namespaces': []}}
    raw = json.dumps(stored)
    _d, act, out = button('stats', 'hide', raw=raw)
    check('Undo restores the stored text byte for byte, whatever it holds', act['undo']['restore'][0]['value'], raw)
    check('the collapse Button says which it will do', (button('stats', 'collapse', raw=raw)[0]['label'], button('health', 'collapse', raw=raw)[0]['label']),
          ('Expand by default', 'Collapse by default'))
    check('...and the toast says it', ('start expanded' in button('stats', 'collapse', raw=raw)[1]['successMessage'], 'start collapsed' in button('health', 'collapse', raw=raw)[1]['successMessage']), (True, True))


@case('the write goes to the caller\'s own ConfigMap, by name, and to nothing else')
def _():
    out = layout_out()
    for name, kind in [('dashboard-act-stats-hide', 'Button'), ('dashboard-customize-form', 'Form'), ('dashboard-customize-reset', 'Button'), ('dashboard-act-pinned-clear', 'Button')]:
        refs = [r for r in refs_of(name, kind, out) if r.get('id') == 'layout-cm']
        check(f'{name}: one ref, a PATCH of the caller\'s ConfigMap', refs, [{'id': 'layout-cm', 'apiVersion': 'v1', 'resource': 'configmaps', 'namespace': LAYOUT_NS, 'name': f'dashboard-{sha16(USER)}', 'verb': 'PATCH'}])
        check(f'{name}: no ref without an identity', [r for r in refs_of(name, kind, layout_out(user=None)) if r.get('id') == 'layout-cm'], [])
    for d in DASH:
        if d.get('kind') == 'Button' or d.get('kind') == 'Form':
            tpl = d['spec'].get('resourcesRefsTemplate') or []
            for t in tpl:
                check(f'{d["metadata"]["name"]}: only ever PATCHes', t['template']['verb'], 'PATCH')
    users = {'dana': sha16('dana'), 'sam': sha16('sam')}
    check('two people never share a ConfigMap name', len(set(users.values())), 2)


@case('only the person\'s own layout writes carry confirmAgentOnly')
def _():
    flagged = []
    for d in [d for d in DASH if 'spec' in d]:
        text = json.dumps(d['spec'])
        if 'confirmAgentOnly' in text:
            flagged.append(d['metadata']['name'])
    want = sorted([f'dashboard-act-{i}-{a}' for i in IDS for a in ('hide', 'up', 'down', 'collapse')] + ['dashboard-act-pinned-clear', 'dashboard-customize-form', 'dashboard-customize-reset'])
    check('exactly the layout writers', sorted(flagged), want)


# --- 6. Customize --------------------------------------------------------------------------------------
@case('Customize is disabled, with the reason, where it cannot work')
def _():
    def b(**kw):
        d = resolved('dashboard-customize', 'Button', layout_out(**kw))
        return d['disabled'], d['tooltip']
    check('usable', b(), (False, ''))
    check('not enabled: disabled, with the sentence', b(error=STATUS(404)), (True, "Personalization isn't enabled on this installation"))
    check('forbidden: the same', b(error=STATUS(403)), (True, "Personalization isn't enabled on this installation"))
    check('unreadable: disabled, and not said to be "not enabled"', b(error=STATUS(500)), (True, 'Your layout could not be read. Try again in a moment.'))
    act = named(DASH, 'Button', 'dashboard-customize')['spec']['widgetData']['actions']['openDrawer'][0]
    check('it opens the drawer', (act['type'], act['resourceRefId'], act['title']), ('openDrawer', 'dashboard-customize-body', 'Customize dashboard'))
    header = named(DASH, 'PageHeader', 'dashboard-page-header')['spec']['widgetData']['items']
    check('it is in the page header, before Ask Agentiko and New composition', [i['resourceRefId'] for i in header], ['dashboard-customize', 'dashboard-ask-agentiko', 'new-composition'])


# --- 6b. the layout cannot be computed at all ------------------------------------------------------------
# snowplow#1697: a widget annotated `krateo.io/api-ref-on-error: template` whose apiRef fails (the RESTAction
# does not compile, snowplow answers 5xx, a timeout) runs its widgetDataTemplate over
# { available: false, reason: <fixed class>, status: <HTTP code or 0> } instead of failing whole. The marker
# is told from the RESTAction's own answers by `state`: every answer of dashboard-layout carries one, the
# marker never does.
MARKERS = [{'available': False, 'reason': 'JQCompile', 'status': 0}, {'available': False, 'reason': 'Upstream5xx', 'status': 503},
           {'available': False, 'reason': 'Timeout', 'status': 0}, {'available': False, 'reason': 'Forbidden', 'status': 403}]
COULDNT = "Personalization couldn't be loaded"


@case('every widget that reads the layout survives its failure: it declares it, and the marker is not an answer of the RESTAction')
def _():
    readers = [d for d in DASH if d.get('apiVersion', '').startswith('widgets.templates.krateo.io')
               and d['spec'].get('apiRef', {}).get('name') == 'dashboard-layout']
    check('the readers are the root, the Customize button, the writers, the menus and the note',
          sorted({d['metadata']['name'] for d in readers if not d['metadata']['name'].startswith(('dashboard-act-', 'dashboard-menu-'))}),
          ['dashboard-customize', 'dashboard-customize-form', 'dashboard-customize-reset', 'dashboard-hidden-note', 'page-dashboard'])
    for d in readers:
        check(f'{d["kind"]} {d["metadata"]["name"]} asks for the template to run on a failed apiRef',
              d['metadata'].get('annotations', {}).get('krateo.io/api-ref-on-error'), 'template')
    for kw in (dict(), dict(layout=doc()), dict(error=STATUS(404)), dict(error=STATUS(403)), dict(error=STATUS(500)), dict(user=None)):
        check(f'the RESTAction always says its state ({kw})', 'state' in layout_out(**kw), True)
    meta = open(os.path.join(REPO, 'helm', 'dashboard-page', 'Chart.yaml'), encoding='utf-8').read()
    check('the chart needs a snowplow that has the annotation and the access stage kind', 'krateo.io/requires-snowplow: ">= 1.12.92"' in meta, True)
    check('and the snowplow CRDs that admit the access stage (applied before them, the field is pruned)', 'krateo.io/requires-snowplow-crd: ">= 1.12.92"' in meta, True)


@case('a layout that cannot be computed gives the default dashboard and a Customize that says why')
def _():
    for m in MARKERS:
        items, root, _out = placed_from(m)
        check(f'{m["reason"]}: today\'s dashboard, item for item', items, TODAY)
        check(f'{m["reason"]}: no default Namespace, as for any default', root['queryDefaults'], [{'name': 'projects', 'value': ''}])
        d = resolved('dashboard-customize', 'Button', m)
        check(f'{m["reason"]}: Customize disabled with the reason', (d['disabled'], d['tooltip']), (True, COULDNT))
    # the states of the RESTAction keep their own words, and none of them says "couldn't be loaded"
    def tip(**kw):
        return resolved('dashboard-customize', 'Button', layout_out(**kw))['tooltip']
    check('not enabled keeps its sentence', tip(error=STATUS(404)), "Personalization isn't enabled on this installation")
    check('unreadable keeps its sentence', tip(error=STATUS(500)), 'Your layout could not be read. Try again in a moment.')
    check('anonymous keeps its sentence', tip(user=None), "Personalization isn't enabled on this installation")
    check('usable: no reason', tip(), '')


@case('the other layout readers draw nothing, and say nothing false, when the layout cannot be computed')
def _():
    for m in MARKERS:
        for s in IDS:
            check(f'{m["reason"]}: the {s} menu has no item', resolved(f'dashboard-menu-{s}', 'Dropdown', m)['items'], [])
        check(f'{m["reason"]}: the Pinned menu has no item', resolved('dashboard-menu-pinned', 'Dropdown', m)['items'], [])
        check(f'{m["reason"]}: the hidden note is empty', resolved('dashboard-hidden-note', 'Paragraph', m)['text'], '')
        check(f'{m["reason"]}: no writer has anything to patch', refs_of('dashboard-customize-reset', 'Button', m), [])
        for s in IDS:
            for a in ('hide', 'up', 'down', 'collapse'):
                resolved(f'dashboard-act-{s}-{a}', 'Button', m)
                check(f'{m["reason"]}: act {s}/{a} patches nothing', [r for r in refs_of(f'dashboard-act-{s}-{a}', 'Button', m) if r.get('id') == 'layout-cm'], [])
        resolved('dashboard-act-pinned-clear', 'Button', m)
        resolved('dashboard-customize-reset', 'Button', m)
        form = resolved('dashboard-customize-form', 'Form', m)
        check(f'{m["reason"]}: the form opens empty', form['initialValues'], {'sections': [], 'pinned': [], 'scope': []})


def form_values(initial):
    """What the Form submits for `initial` left as it is: its values, as the form store holds them."""
    return json.loads(json.dumps(initial))


def payload_of(values):
    form = named(DASH, 'Form', 'dashboard-customize-form')
    ov = form['spec']['widgetData']['actions']['rest'][0]['payloadToOverride'][0]
    check('the override sets the layout.json key', ov['name'], 'data["layout.json"]')
    return json.loads(jq(query(ov['value']), {'json': values}))


@case('the Customize form: initial values, the payload, and a round trip that changes nothing')
def _():
    layout = doc([sec('needs', order=0), sec('recent', collapsed=True, order=1), sec('stats', visible=False, order=2),
                  sec('welcome', order=3), sec('tenants', order=4), sec('health', order=5), sec('capacity', order=6), sec('guide', order=7)],
                 pinned=[{'kind': 'App', 'namespace': 'team-a', 'name': 'one'}], namespaces=['team-a', 'team-b'])
    out = layout_out(layout=layout)
    form = resolved('dashboard-customize-form', 'Form', out)
    iv = form['initialValues']
    check('the sections, in the person\'s order, with names the person knows', [(s['label'], s['visible'], s['collapsed']) for s in iv['sections']],
          [('Needs you', True, False), ('Recent changes', True, True), ('Stat cards', False, False), ('Welcome cards', True, False), ('Tenants', True, False), ('Health of compositions', True, False), ('Capacity in use', True, False), ('Get started', True, False)])
    check('pins are `Kind/namespace/name`, the default Namespaces a list', (iv['pinned'], iv['scope']), (['App/team-a/one'], ['team-a', 'team-b']))
    sent = payload_of(form_values(iv))
    check('a round trip with no edit writes back what the layout holds', sent, {**layout, 'sections': layout['sections']})
    iv2 = form_values(iv)
    iv2['sections'][0], iv2['sections'][1] = iv2['sections'][1], iv2['sections'][0]
    iv2['sections'][2]['visible'] = True
    iv2['pinned'] = ['App/team-a/one', 'Db/team-b/two']
    iv2['scope'] = []
    sent = payload_of(iv2)
    check('an edit: the order is the rows\' order, the switches their values',
          [(s['id'], s['visible'], s['order']) for s in sent['sections']],
          [('recent', True, 0), ('needs', True, 1), ('stats', True, 2), ('welcome', True, 3), ('tenants', True, 4), ('health', True, 5), ('capacity', True, 6), ('guide', True, 7)])
    check('an edit: pins and scope', (sent['pinned'], sent['scope']), ([{'kind': 'App', 'namespace': 'team-a', 'name': 'one'}, {'kind': 'Db', 'namespace': 'team-b', 'name': 'two'}], {'namespaces': []}))
    check('a pin name containing a slash survives', payload_of({**iv, 'pinned': ['App/ns/a/b']})['pinned'], [{'kind': 'App', 'namespace': 'ns', 'name': 'a/b'}])
    action = form['actions']['rest'][0]
    check('Save is the person\'s own write, undoable', (action['confirmAgentOnly'], action['undo']), (True, {'restore': [{'name': 'data["layout.json"]', 'value': out['raw']}]}))
    check('the layout is saved by merge PATCH', action['headers'], ['Content-Type: application/merge-patch+json'])


@case('the Customize form shows no field name, and no section can be added or removed')
def _():
    form = named(DASH, 'Form', 'dashboard-customize-form')['spec']['widgetData']
    schema = json.loads(form['stringSchema'])
    rows = schema['properties']['sections']['items']['properties']
    check('the switches say what they do', (rows['visible']['title'], rows['collapsed']['title']), ('Show', 'Collapsed by default'))
    check('the section list is a fixed, reorderable list titled by the section name; its identifiers are not drawn',
          form['objectFields'], [{'path': 'sections', 'displayField': 'label', 'reorderable': True, 'fixedRows': True, 'hiddenFields': ['id', 'label']}])
    check('every drawn field has a title the person reads', [p.get('title') for k, p in schema['properties'].items()],
          ['Sections', 'Pinned compositions', 'Default Namespace'])
    check('the pins and the Namespaces are closed pick-lists from RESTActions the caller may read',
          [(a['name'], a['resourceRefId'], a['closed']) for a in form['autocomplete']], [('pinned', 'pin-options', True), ('scope', 'namespace-options', True)])
    check('Save is labelled, there is one notice, and it is plain', (form['buttonConfig']['primary']['label'], form['noticeVariant'],
                                                                      form['notice'].startswith('Saved to your account.')), ('Save', 'alert', True))
    opts = {r['id']: r for r in named(DASH, 'Form', 'dashboard-customize-form')['spec']['resourcesRefs']['items']}
    check('the option sources', (opts['pin-options']['name'], opts['namespace-options']['name']), ('dashboard-pin-options', 'form-options-namespaces'))
    check('Reset is in the drawer under the form', [i['resourceRefId'] for i in named(DASH, 'Flex', 'dashboard-customize-body')['spec']['widgetData']['items']],
          ['dashboard-customize-form', 'dashboard-customize-reset'])


@case('Reset removes the key, and can be undone')
def _():
    raw = json.dumps(doc())
    data = resolved('dashboard-customize-reset', 'Button', layout_out(raw=raw))
    act = data['actions']['rest'][0]
    check('the key is removed with a merge patch null, not rewritten with defaults', act['payload'], {'data': {'layout.json': None}})
    check('Undo puts the saved layout back', act['undo'], {'restore': [{'name': 'data["layout.json"]', 'value': raw}]})
    check('the person\'s own click writes at once', act['confirmAgentOnly'], True)
    check('Agentiko is asked first, in words', (act['confirmation']['title'], act['confirmation']['okLabel']), ('Agentiko wants to change your dashboard', 'Allow'))


# --- 7. Pinned ---------------------------------------------------------------------------------------------
def pinned_out(layout, compositions, error=None):
    ra = named(DASH, 'RESTAction', 'dashboard-pinned')['spec']
    d = {'username': USER, 'layoutCm': cm(layout), 'allCompositions': compositions}
    if error:
        d['allCompositionsError'] = error
    return jq(ra['filter'], d)


def comp(kind, ns, name, ready='True', reason='', synced=None, wh=None):
    conds = [{'type': 'Ready', 'status': ready, 'reason': reason}]
    if synced is not None:
        conds.append({'type': 'Synced', 'status': synced})
    return {'uid': name, 'name': name, 'ns': ns, 'kind': kind, 'conditions': conds, 'wh': wh}


@case('Pinned: the caller\'s own list, each row by its state, a gone one said so')
def _():
    layout = doc(pinned=[{'kind': 'App', 'namespace': 'team-a', 'name': 'ready'}, {'kind': 'App', 'namespace': 'team-a', 'name': 'broken'},
                         {'kind': 'App', 'namespace': 'team-a', 'name': 'gone'}, {'kind': 'Db', 'namespace': 'team-a', 'name': 'ready'}])
    comps = [comp('App', 'team-a', 'ready'), comp('App', 'team-a', 'broken', ready='False', reason='Failed'), comp('App', 'team-b', 'other')]
    out = pinned_out(layout, comps)
    rows = {(r['kind'], r['name']): r for r in out['rows']}
    check('a Ready one: its state, its page, no colour', (rows[('App', 'ready')]['state'], rows[('App', 'ready')]['href'], rows[('App', 'ready')]['tone']), ('Ready', '/compositions/team-a/ready', ''))
    check('one that needs attention is red', (rows[('App', 'broken')]['state'], rows[('App', 'broken')]['tone']), ('NotReady', 'bad'))
    check('one that is gone, or the caller cannot list: only its name, a warning, no link', (rows[('App', 'gone')]['state'], rows[('App', 'gone')]['tone'], rows[('App', 'gone')]['href']), ('Not available', 'warn', ''))
    check('the same name under another kind is another composition', rows[('Db', 'ready')]['state'], 'Not available')
    check('the pins keep the person\'s order', [(r['kind'], r['name']) for r in out['rows']], [('App', 'ready'), ('App', 'broken'), ('App', 'gone'), ('Db', 'ready')])
    check('nothing of a composition that is not pinned', 'other' in json.dumps(out), False)
    check('no layout, no pins: no rows', pinned_out(None, comps)['rows'], [])
    paused = pinned_out(doc(pinned=[{'kind': 'App', 'namespace': 'team-a', 'name': 'p'}]), [comp('App', 'team-a', 'p', reason='ReconcilePaused')])
    check('a paused one is Paused and not an exception', (paused['rows'][0]['state'], paused['rows'][0]['tone']), ('Paused', ''))
    section = resolved('dashboard-pinned', 'Collapse', out)
    check('the section: Pinned, counted, with its own menu, open', ([(p['key'], p['label'], p['count'], p['extraRefId']) for p in section['items']], section['defaultActiveKey']),
          ([('pinned', 'Pinned', 4, 'dashboard-menu-pinned')], ['pinned']))
    check('no rows, no section', resolved('dashboard-pinned', 'Collapse', {'rows': []})['items'], [])
    ra = named(DASH, 'RESTAction', 'dashboard-pinned')['spec']
    check('the compositions are listed under the caller\'s own access', [(s['name'], bool(s.get('userAccessFilter'))) for s in ra['api']], [('layoutCm', False), ('crds', True), ('allCompositions', True)])


@case('the compositions a person can pin are only those they may list')
def _():
    ra = named(DASH, 'RESTAction', 'dashboard-pin-options')['spec']
    out = jq(ra['filter'], {'allCompositions': [comp('App', 'team-b', 'b'), comp('App', 'team-a', 'a'), comp('Db', 'team-a', 'a')]})
    check('options: label, value Kind/ns/name, description; by name', out, [
        {'label': 'a', 'value': 'App/team-a/a', 'description': 'App · team-a'}, {'label': 'a', 'value': 'Db/team-a/a', 'description': 'Db · team-a'},
        {'label': 'b', 'value': 'App/team-b/b', 'description': 'App · team-b'}])
    check('none listed: an empty list, not an error', jq(ra['filter'], {}), [])
    check('the stages are the compositions list\'s, copied (so the stage cache serves one read)', [s['name'] for s in ra['api']], ['crds', 'allCompositions'])
    portal = named(render('portal'), 'RESTAction', 'compositions-list')['spec']['api']
    mine = {s['name']: s for s in named(DASH, 'RESTAction', 'dashboard-pinned')['spec']['api']}
    theirs = {s['name']: s for s in portal}
    for n in ('crds', 'allCompositions'):
        check(f'stage {n} is byte-for-byte compositions-list\'s', mine[n], theirs[n])


# --- 8. hiding is presentation only -----------------------------------------------------------------------
@case('a hidden section is not skipped: its widget has no layout to read')
def _():
    for i in IDS:
        w = named(DASH, 'Collapse', OPEN[i])['spec']
        # the guide is the one section drawn per caller (it reads the caller's own namespace); it still reads no layout
        check(f'{i}: the section widget declares no identity, so it is the same for everyone and the same hidden or not',
              ('identityContext' in w, 'dashboard-layout' in json.dumps(w.get('apiRef'))), (i == 'guide', False))
    for d in [d for d in DASH if 'spec' in d]:
        if d['kind'] in ('Collapse', 'Card', 'Listy', 'Descriptions', 'Paragraph') and 'identityContext' not in d['spec']:
            api = d['spec'].get('apiRef', {}).get('name')
            check(f'{d["metadata"]["name"]}: reads no layout without a declared identity', api in ('dashboard-layout', 'dashboard-pinned'), False)
    guide = ('dashboard-section-guide', 'dashboard-section-guide-collapsed', 'dashboard-guide-steps')
    declared = sorted(d['metadata']['name'] for d in DASH if d.get('spec', {}).get('identityContext') == ['username'] and d['metadata']['name'] not in guide)
    reads = sorted(d['metadata']['name'] for d in DASH if d.get('apiVersion', '').startswith('widgets') and d['spec'].get('apiRef', {}).get('name') in ('dashboard-layout', 'dashboard-pinned'))
    check('every widget that reads the layout declares identityContext: [username], and no other does', declared, reads)


@case('what each section shows is the inbox\'s decision, not the layout\'s')
def _():
    def items(name, ds):
        return resolved(name, 'Collapse', ds)['items']
    src = lambda *keys: [{'key': k, 'inView': True, 'failed': False, 'items': 0} for k in keys]  # noqa: E731
    check('stat cards: a panel when a source is in view, none when no source is', (len(items('dashboard-section-stats', {'sources': src('alerts')})), len(items('dashboard-section-stats', {'sources': []}))), (1, 0))
    check('health: needs the compositions source and its read', (len(items('dashboard-section-health', {'sources': src('compositions'), 'health': {'summary': '1 paused · 9 in all'}})),
                                                                 len(items('dashboard-section-health', {'sources': src('alerts'), 'health': {'summary': 'x'}})),
                                                                 len(items('dashboard-section-health', {'sources': src('compositions'), 'health': None}))), (1, 0, 0))
    check('health: the summary line is the panel\'s', items('dashboard-section-health', {'sources': src('compositions'), 'health': {'summary': '1 paused · 9 in all'}})[0]['extra'], '1 paused · 9 in all')
    check('capacity: only when the inbox has capacity (one Namespace)', (len(items('dashboard-section-capacity', {'sources': [], 'capacity': {'rows': []}})), len(items('dashboard-section-capacity', {'sources': [], 'capacity': None}))), (1, 0))
    check('welcome: only while the caller owns no composition', (len(items('dashboard-section-welcome', {'list': []})), len(items('dashboard-section-welcome', {'list': [{'name': 'x'}]}))), (1, 0))
    for i in ('stats', 'health', 'capacity', 'welcome'):
        panel = items(f'dashboard-section-{i}', {'sources': src('compositions'), 'health': {'summary': ''}, 'capacity': {'rows': []}, 'list': []})[0]
        check(f'{i}: the section carries its own menu and the widget it wraps', (panel['key'], panel['label'], panel['extraRefId']), (i, LABELS[i], f'dashboard-menu-{i}'))


# --- 9. every widget against the CRDs ------------------------------------------------------------------------
def strict(schema):
    if isinstance(schema, dict):
        schema = {k: strict(v) for k, v in schema.items()}
        if schema.get('type') == 'object' and 'properties' in schema \
                and not schema.get('x-kubernetes-preserve-unknown-fields') and 'additionalProperties' not in schema:
            schema['additionalProperties'] = False
        if schema.get('x-kubernetes-int-or-string'):
            schema.pop('type', None)
            schema['anyOf'] = [{'type': 'integer'}, {'type': 'string'}]
        return schema
    if isinstance(schema, list):
        return [strict(x) for x in schema]
    return schema


def crd_case(crds_dir):
    import glob
    import jsonschema
    crds = {}
    for path in glob.glob(os.path.join(crds_dir, '**', '*.yaml'), recursive=True):
        for d in yaml.safe_load_all(open(path, encoding='utf-8')):
            if isinstance(d, dict) and d.get('kind') == 'CustomResourceDefinition':
                crds[d['spec']['names']['kind']] = d
    counted = [0]

    def validate(label, d):
        counted[0] += 1
        crd = crds.get(d['kind'])
        if crd is None:
            failures.append(f'{label}: no CRD for kind {d["kind"]} in {crds_dir}')
            return
        served = [v for v in crd['spec']['versions'] if v['name'] == d['apiVersion'].split('/')[1]]
        schema = strict(copy.deepcopy(served[0]['schema']['openAPIV3Schema']))
        schema.setdefault('properties', {}).update({'metadata': {'type': 'object'}, 'apiVersion': {'type': 'string'}, 'kind': {'type': 'string'}})
        for err in sorted(jsonschema.Draft7Validator(schema).iter_errors(d), key=lambda e: list(e.path)):
            failures.append(f'{label}: {"/".join(map(str, err.path))}: {err.message[:200]}')

    mine = ('dashboard-layout', 'dashboard-pinned')
    widgets = [d for d in DASH if d.get('apiVersion', '').startswith('widgets.templates.krateo.io')]
    for d in widgets:
        validate(f'authored {d["kind"]} {d["metadata"]["name"]}', d)
    layouts = {
        'default': dict(),
        'personal': dict(layout=doc([sec('needs', order=0), sec('recent', collapsed=True, order=1), sec('stats', visible=False, order=2), sec('welcome', order=3), sec('health', order=4), sec('capacity', order=5)],
                                    pinned=[{'kind': 'App', 'namespace': 'team-a', 'name': 'one'}], namespaces=['team-a'])),
        'not enabled': dict(error=STATUS(404)),
        'unreadable': dict(error=STATUS(500)),
        'anonymous': dict(user=None),
    }
    for case_name, kw in layouts.items():
        out = layout_out(**kw)
        for d in widgets:
            if d['spec'].get('apiRef', {}).get('name') != 'dashboard-layout':
                continue
            doc_ = copy.deepcopy(d)
            doc_['spec']['widgetData'] = resolved(d['metadata']['name'], d['kind'], out)
            validate(f'resolved[{case_name}] {d["kind"]} {d["metadata"]["name"]}', doc_)
    pinned = pinned_out(layouts['personal']['layout'], [comp('App', 'team-a', 'one')])
    for name in ('dashboard-pinned',):
        d = copy.deepcopy(named(DASH, 'Collapse', name))
        d['spec']['widgetData'] = resolved(name, 'Collapse', pinned)
        validate(f'resolved Collapse {name}', d)
    del mine
    return counted[0]


parser = argparse.ArgumentParser()
parser.add_argument('--crds')
args = parser.parse_args()

run('render the chart', load)
for label, fn in CASES.items():
    run(label, fn)
crd_checks = 0
if args.crds:
    def _crds():
        global crd_checks
        crd_checks = crd_case(args.crds)
    run('widgets against the CRDs', _crds)

for line in failures:
    print(f'FAIL  {line}')
crd_note = f', {crd_checks} widget(s) validated against the CRDs' if args.crds else ', CRDs not checked (no --crds)'
print(f'{"FAILED" if failures else "ok"}: dashboard layout ({len(failures)} failure(s), {len(CASES)} case(s){crd_note}, JQ={JQ})')
raise SystemExit(1 if failures else 0)
