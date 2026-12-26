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
  - What comes out is always complete and safe: each chart section once, in the chart's order (a section
    has a fixed place); an id the chart does not have is dropped (the retired `needs`), a saved order or
    `collapsed` is read past, a value of the wrong kind is its default, a layout that does not parse is the
    default, a Namespace that is not a DNS label never reaches the address.
  - The page is laid out as every root page: header, toolbar, stat cards, then one row with "Open issues" on
    the left two thirds and the side column on the right; no Collapse anywhere. The root places the top
    sections the person shows, the side column the side ones; "Pinned" only when something is pinned; the
    note for hidden sections counts only sections that are always there; the default Namespace is the
    root's `queryDefaults`. Where personalization is not enabled every section is shown.
  - Hiding is presentation only: a hidden section's own widget is unchanged and still computes.
  - Agentiko and a person press the same control: `confirmAgentOnly` is on every write of the person's own
    layout (the Customize form and Reset), and nothing else in this chart sets it.
  - The Customize form: initial values from the layout, a round trip changes nothing, no field name is on
    screen (the identifiers are `hiddenFields`), sections are only shown or hidden (no reorder, no fold),
    and Reset removes the key (and can be undone).
  - Pinned compositions are the caller's own list: one that is gone or hidden from them is a row saying
    "Not available", never its details.
  - Every widget, as authored and as resolved in every case, validates against the frontend CRDs (with
    --crds DIR), closed the way the apiserver's strict field validation is.

HOW. The chart is rendered with helm. jq runs the chart's own programs; `sha256` (a snowplow builtin,
snowplow#1664, not in the jq binary) is supplied by a one-line shim that returns the SHA-256 of the case's
username, computed here with hashlib. Each case runs on its own, so a control reports every case it breaks.

Usage: test-dashboard-layout.py [--crds DIR]
"""
import _jqprog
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
IDS = ['guide', 'stats', 'tenants', 'health', 'capacity', 'recent']
ALWAYS = ['stats', 'health', 'recent']
LABELS = {'guide': 'Get started', 'tenants': 'Tenants', 'stats': 'Stat cards', 'health': 'Health of compositions', 'capacity': 'Capacity in use',
          'recent': 'Recent changes'}
# Where each section is placed, and by which widget: the root places the top ones and names the main row; the main row's columns place the cards.
TOP = {'guide': 'dashboard-guide-card', 'stats': 'dashboard-strip', 'tenants': 'dashboard-tenants-card'}
SIDE = {'health': 'dashboard-health', 'capacity': 'dashboard-capacity'}
MAIN = {'recent': 'dashboard-recent'}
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
    # The shim only where the program calls the builtin: any other program runs as the chart wrote it, which is
    # also what lint-pinned-crds matches a recorded value by (a program that carries a prefix is not the chart's text).
    shim = f'def sha256: {json.dumps(hashlib.sha256(user.encode()).hexdigest())}; ' if 'sha256' in program else ''
    proc = subprocess.run(_jqprog.argv(JQ, shim + program), input=json.dumps(data), capture_output=True, text=True, check=False)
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


OWNED = [{'name': 'web', 'ns': 'team', 'uid': 'u1'}]


def ra_in(layout=None, raw=None, error=None, user=USER, absent=False, owned=None, readfail=False, admin=True, admin_failed=False):
    # an admin by default: these cases are the operator dashboard's; the returning page is for everyone else (test-dashboard-returning.py)
    d = {'allCompositions': OWNED if owned is None else owned, 'admin': [{'allowed': admin}]}
    if admin_failed:
        d.pop('admin'); d['adminError'] = [{'code': 500, 'reason': 'InternalError'}]
    if readfail:
        d['allCompositionsError'] = [{'code': 500}]
    if user is not None:
        d['username'] = user
    if error is not None:
        d['layoutError'] = error
    elif not absent and user:
        d['layoutCm'] = cm(layout, raw, user)
    return d


def sec(i, visible=True, order=None):
    return {'id': i, 'visible': visible, 'order': IDS.index(i) if order is None else order}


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
    check('the steps read the layout ConfigMap and the compositions the caller may list or hold by name (for the first visit) and whether they are an admin, nothing else', [s['name'] for s in ra['spec']['api']], ['layoutCm', 'crds', 'allCompositions', 'sharedVersions', 'sharedKinds', 'sharedCompositions', 'admin'])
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
    # The vectors the platform's provisioner publishes (sha256 of the UTF-8 bytes, first 16 hex), so the name the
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
    out = layout_out(layout=doc([sec('recent', order=0), sec('stats', visible=False, order=1)] + [sec(i, order=2 + n) for n, i in enumerate(['health', 'capacity'])]))
    check('200 with a layout: ready', (out['state'], out['available']), ('ready', True))
    check('200 with a layout: the chart\'s order whatever the saved one (a section has a fixed place)', order_of(out), IDS)
    check('200 with a layout: its choices', [(s['id'], s['visible']) for s in out['sections']], [(i, i != 'stats') for i in IDS])
    out = layout_out()
    check('200 without layout.json: the default layout', (out['state'], out['available'], order_of(out), out['raw']), ('ready', True, IDS, ''))
    check('default: all visible, and a section is only its id and whether it shows', out['sections'], [{'id': i, 'visible': True} for i in IDS])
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
    out = layout_out(layout=doc([sec('recent', order=0), {'id': 'nonsense', 'visible': False, 'order': 1}, {'id': 'needs', 'visible': False, 'order': 2}, sec('stats', order=3)]))
    check('an id the chart lacks is dropped (the retired `needs` too); the rest in the chart\'s order', order_of(out), IDS)
    check('every chart section exactly once', sorted(order_of(out)), sorted(IDS))
    out = layout_out(layout={'sections': [{'id': 'health', 'visible': False, 'collapsed': True, 'order': 0}]})
    check('a layout saved when sections folded: `collapsed` is read past, `visible` kept', out['sections'][IDS.index('health')], {'id': 'health', 'visible': False})
    out = layout_out(layout={'sections': [{'id': 'stats', 'visible': 'no', 'collapsed': 1, 'order': 'first'}]})
    check('a value of the wrong kind is its default', [s['visible'] for s in out['sections'] if s['id'] == 'stats'], [True])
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
    check('capacity hides itself for want of data: not counted', layout_out(layout=hide('capacity'))['hidden'], 0)
    check('nothing hidden', layout_out()['hidden'], 0)
    note = lambda n: (lambda w: (w['textKey'], w['textParams']['hidden']))(resolved('dashboard-hidden-note', 'Paragraph', {'hidden': n}))  # noqa: E731
    check('the note says it (a catalog message with the count; nothing when none is hidden)', (note(0), note(1), note(2)), (
        ('', 0), ('app.dashboard.hidden-note.text', 1), ('app.dashboard.hidden-note.text', 2)))
    # The same note over what the layout step answers (not a hand-written count): nothing hidden, one section, several, and the
    # layouts that say nothing about a hidden section (not enabled, unreadable). The count is the step's, the sentence the catalog's.
    served = lambda **kw: (lambda w: (w['textKey'], w['textParams']))(resolved('dashboard-hidden-note', 'Paragraph', layout_out(**kw)))  # noqa: E731
    check('over the layout step\'s answer: nothing hidden, one, several', (served(), served(layout=hide('stats')), served(layout=hide('stats', 'recent', 'health'))), (
        ('', {'hidden': 0}), ('app.dashboard.hidden-note.text', {'hidden': 1}), ('app.dashboard.hidden-note.text', {'hidden': 3})))
    check('a layout that is not enabled or not readable says nothing is hidden', (served(error=STATUS(404)), served(error=STATUS(403)), served(error=STATUS(500))), (
        ('', {'hidden': 0}),) * 3)
    check('a section that hides itself for want of data is no hidden section', served(layout=hide('capacity')), ('', {'hidden': 0}))
    flex_hidden = lambda n: [i['resourceRefId'] for i in resolved('dashboard-hidden', 'Flex', {'hidden': n})['items']]  # noqa: E731
    check('the line links to Customize: note and link when something is hidden, nothing when not', (flex_hidden(0), flex_hidden(2)),
          ([], ['dashboard-hidden-note', 'dashboard-hidden-customize']))
    link = resolved('dashboard-hidden-customize', 'Button', {'available': True})
    check('the link opens the Customize drawer, the same one as the header button',
          (link['clickActionId'], link['actions']['openDrawer'][0]['resourceRefId'], link['disabled']), ('customize', 'dashboard-customize-body', False))


# --- 3. the page root -----------------------------------------------------------------------------------
def placed(layout=None, **kw):
    out = layout_out(layout=layout, **kw)
    root = resolved('page-dashboard', 'Flex', out)
    return [i['resourceRefId'] for i in root['items']], root, out


def placed_from(ds):
    root = resolved('page-dashboard', 'Flex', ds)
    return [i['resourceRefId'] for i in root['items']], root, ds


# When the layout cannot be read the guide is on (nobody has hidden it): the guide and the first-composition card are placed, and each draws nothing when it has nothing to say.
DEFAULT_UNREAD = ['dashboard-page-header', 'dashboard-trial', 'dashboard-ai-budget-slot', 'dashboard-since', 'dashboard-guide-card', 'dashboard-fc-card', 'dashboard-strip', 'dashboard-controls', 'dashboard-main', 'dashboard-tenants-card', 'dashboard-footer']
DEFAULT = ['dashboard-page-header', 'dashboard-trial', 'dashboard-ai-budget-slot', 'dashboard-since', 'dashboard-strip', 'dashboard-controls', 'dashboard-main', 'dashboard-tenants-card', 'dashboard-footer']
SIDE_ALL = ['dashboard-needs-by-source-card', 'dashboard-health', 'dashboard-capacity']
MAIN_ALL = ['dashboard-needs-list', 'dashboard-needs-calm', 'dashboard-recent']
# What the inbox says when every card has something to draw.
SRC = [{'key': 'compositions', 'inView': True, 'failed': False, 'items': 0}]
INBOX = {'sources': SRC, 'needs': {'count': 3, 'bySource': [{'source': 'Alerts', 'count': 2}, {'source': 'Agents', 'count': 1}]}, 'health': {'summary': 'x'}, 'capacity': {'rows': []}}


def side(layout=None, **kw):
    """The cards the side column lists for this person: it reads their layout, and every card decides for itself (`hidden`) from the inbox."""
    return [i['resourceRefId'] for i in resolved('dashboard-side', 'Flex', layout_out(layout=layout, **kw))['items']]


def main_left(layout=None, **kw):
    return [i['resourceRefId'] for i in resolved('dashboard-main-left', 'Flex', layout_out(layout=layout, **kw))['items']]


def hidden_of(name, **ds):
    """The `hidden` the card serves for this inbox answer (a card with none is always drawn)."""
    return resolved(name, 'Card', dict(INBOX, **ds)).get('hidden', False)


@case('the root places the dashboard as every root page: header, toolbar, stat cards, the main row, the calm line')
def _():
    items, root, _out = placed()
    check('enabled, nothing saved', items, DEFAULT)
    check('the side column: by source, health, capacity', side(), SIDE_ALL)
    check('the main column: Open issues, its calm line, then Recent changes (each card says for itself whether it is drawn)', main_left(), MAIN_ALL)
    check('a layout that cannot be read shows every section: both columns list every card',
          [(side(error=e), main_left(error=e)) for e in (STATUS(404), STATUS(403), STATUS(500))] + [(side(user=None), main_left(user=None))], [(SIDE_ALL, MAIN_ALL)] * 4)
    check('no default Namespace', root['queryDefaults'], [{'name': 'projects', 'value': ''}])
    # Who is offered what is the layout answer's (isAdmin): the guide and the first composition are for a person who is not an administrator, Tenants for an administrator
    # (or when the answer cannot say). An item that is usually absent waits quietly (`skeleton: false`); one that is normally there shows its skeleton.
    ds = {'available': True, 'firstVisit': False, 'isAdmin': False, 'owned': 0, 'sections': [{'id': i, 'visible': True} for i in IDS]}
    plain = resolved('page-dashboard', 'Flex', ds)['items']
    check('not an administrator: the guide and the first-composition card are listed, Tenants is not', [i['resourceRefId'] for i in plain if i['resourceRefId'] in ('dashboard-guide-card', 'dashboard-fc-card', 'dashboard-tenants-card')], ['dashboard-guide-card', 'dashboard-fc-card'])
    check('the first-composition card waits quietly, the guide shows its skeleton', {i['resourceRefId']: i.get('skeleton', True) for i in plain if i['resourceRefId'] in ('dashboard-guide-card', 'dashboard-fc-card')}, {'dashboard-guide-card': True, 'dashboard-fc-card': False})
    check('an administrator is offered Tenants, with a skeleton, and neither the guide nor the first composition',
          [(i['resourceRefId'], i.get('skeleton', True)) for i in resolved('page-dashboard', 'Flex', dict(ds, isAdmin=True))['items'] if i['resourceRefId'] in ('dashboard-guide-card', 'dashboard-fc-card', 'dashboard-tenants-card')], [('dashboard-tenants-card', True)])
    # NO ANSWER IS NOT A NO: an administrator whose check failed is not given the first visit, and not told to ask their platform team
    nobody = {'owned': []}
    check('an administrator check that FAILED, owning nothing: no first visit (it used to be one), isAdmin stays false, adminUnread says so',
          (lambda o: (o['firstVisit'], o['isAdmin'], o.get('adminUnread')))(layout_out(owned=[], admin_failed=True)), (False, False, True))
    check('CONTROL: an explicit no, owning nothing, is still the first visit', (lambda o: (o['firstVisit'], o['isAdmin'], o.get('adminUnread')))(layout_out(owned=[], admin=False)), (True, False, False))
    check('CONTROL: an explicit yes owns the operator page', (lambda o: (o['firstVisit'], o['isAdmin'], o.get('adminUnread')))(layout_out(owned=[], admin=True)), (False, True, False))
    check('the guide is not offered on the operator page while the administrator check has no answer; it is, with an explicit no',
          ([i['resourceRefId'] for i in resolved('page-dashboard', 'Flex', dict(ds, adminUnread=True))['items'] if i['resourceRefId'] in ('dashboard-guide-card', 'dashboard-fc-card')],
           [i['resourceRefId'] for i in resolved('page-dashboard', 'Flex', dict(ds, adminUnread=False))['items'] if i['resourceRefId'] in ('dashboard-guide-card', 'dashboard-fc-card')]),
          ([], ['dashboard-guide-card', 'dashboard-fc-card']))
    check('the cards that are usually absent wait quietly in the columns (calm line, by source, capacity); the others do not',
          ({i['resourceRefId']: i.get('skeleton', True) for i in resolved('dashboard-main-left', 'Flex', layout_out())['items']}, {i['resourceRefId']: i.get('skeleton', True) for i in resolved('dashboard-side', 'Flex', layout_out())['items']}),
          ({'dashboard-needs-list': True, 'dashboard-needs-calm': False, 'dashboard-recent': True}, {'dashboard-needs-by-source-card': False, 'dashboard-health': True, 'dashboard-capacity': False}))
    for state, err in (('not enabled (404)', STATUS(404)), ('forbidden (403)', STATUS(403)), ('unreadable', STATUS(500))):
        check(f'{state}: every section shown', placed(error=err)[0], DEFAULT)
    check('anonymous (prewarm): the same', placed(user=None)[0], DEFAULT)
    w = named(DASH, 'Flex', 'page-dashboard')['spec']
    check('page-dashboard declares the identity its answer depends on, and the layout as its data', (w.get('identityContext'), w['apiRef']['name']), (['username'], 'dashboard-layout'))
    # The columns read the person's layout, the main row (its widths) and every card the inbox, which is shared.
    for name in ('dashboard-side', 'dashboard-main-left'):
        w = named(DASH, 'Flex', name)['spec']
        check(f'{name} reads the layout, as the person\'s own', (w.get('identityContext'), w['apiRef']['name']), (['username'], 'dashboard-layout'))
    check('the main row reads the inbox alone: no identity, one cache cell for everyone', (named(DASH, 'Row', 'dashboard-main')['spec'].get('identityContext'), named(DASH, 'Row', 'dashboard-main')['spec']['apiRef']['name']), (None, 'dashboard-inbox'))
    main = named(DASH, 'Row', 'dashboard-main')['spec']['widgetData']['items']
    check('the main row: the main column on two thirds, the side column on one, full width when narrow',
          [(i['resourceRefId'], i['size'], i['xs'], i['lg']) for i in main], [('dashboard-main-left', 16, 24, 16), ('dashboard-side', 8, 24, 8)])
    check('no folding panel anywhere on the page', sorted({d['kind'] for d in DASH if d.get('kind') in ('Collapse', 'Dropdown')}), [])


@case('every page the root can choose opens on a PageHeader (the root carries krateo.io/no-page-header because lint P25 cannot follow the choice)')
def _():
    def kind_of(name):
        return next(d['kind'] for d in DASH if d.get('metadata', {}).get('name') == name and d['kind'] in ('PageHeader', 'Flex'))
    root = next(d for d in DASH if d.get('metadata', {}).get('name') == 'page-dashboard' and d['kind'] == 'Flex')
    check('the root says why it opts out', 'krateo.io/no-page-header' in root['metadata']['annotations'], True)
    check('the operator dashboard: the first static child is a PageHeader', (root['spec']['widgetData']['items'][0]['resourceRefId'], kind_of('dashboard-page-header')), ('dashboard-page-header', 'PageHeader'))
    # The first visit and the returning page are branches of the root's own items (not Flexes of their own: a round saved).
    template = next(t['expression'] for t in root['spec'].get('widgetDataTemplate', []) if t['forPath'] == 'items')
    branch = lambda cond: re.search(re.escape(cond) + r'[^\[]*\[ \{ resourceRefId: "([^"]+)"', template).group(1)
    check('the first visit: its first child is a PageHeader', kind_of(branch('(.firstVisit // false) then')), 'PageHeader')
    # The returning page opens on the first composition's header while the guide shows its one composition, else on the returning header: both are PageHeaders.
    returning_heads = re.search(re.escape('((.isAdmin // false) | not) and ((.owned // 0) > 0) then') + r'[^\[]*\[ \{ resourceRefId: \(if [^"]*"([^"]+)" else "([^"]+)" end\)', template).groups()
    check('the returning page: it opens on a PageHeader, whichever of the two it chooses', (sorted(returning_heads), sorted({kind_of(h) for h in returning_heads})), (['dashboard-first-composition-header', 'dashboard-returning-header'], ['PageHeader']))
    check('there is no first-visit or returning Flex of its own', [d['metadata']['name'] for d in DASH if d.get('kind') == 'Flex' and d['metadata']['name'] in ('dashboard-first-visit', 'dashboard-returning')], [])


@case('the root and the side column place the sections the person shows, and nothing else')
def _():
    layout = doc([sec('stats', visible=False), sec('health'), sec('capacity', visible=False), sec('recent', visible=False)])
    items, _root, _out = placed(layout)
    check('stat cards hidden: not placed; the hidden note for it and recent changes',
          items, ['dashboard-page-header', 'dashboard-trial', 'dashboard-ai-budget-slot', 'dashboard-since', 'dashboard-controls', 'dashboard-main', 'dashboard-tenants-card', 'dashboard-footer', 'dashboard-hidden'])
    check('the side column without capacity; by source is not a section', side(layout), ['dashboard-needs-by-source-card', 'dashboard-health'])
    check('the main column without recent changes', main_left(layout), ['dashboard-needs-list', 'dashboard-needs-calm'])
    every = doc([sec(i, visible=False) for i in IDS])
    items, _r, _o = placed(every)
    check('everything hidden: the toolbar, Open issues and the calm line stay', [i for i in items if i in ('dashboard-controls', 'dashboard-main', 'dashboard-footer')], ['dashboard-controls', 'dashboard-main', 'dashboard-footer'])
    check('and what the columns still list: Open issues and its calm line, by source, and no card of a hidden section', (main_left(every), side(every)), (['dashboard-needs-list', 'dashboard-needs-calm'], ['dashboard-needs-by-source-card']))
    items, _root, _out = placed(doc(pinned=[{'kind': 'App', 'namespace': 'a', 'name': 'b'}], namespaces=['team-a', 'team-b']))
    check('Pinned under the guide, above the stat cards, only when something is pinned', items[:6],
          ['dashboard-page-header', 'dashboard-trial', 'dashboard-ai-budget-slot', 'dashboard-since', 'dashboard-pinned', 'dashboard-strip'])
    check('no pins, no Pinned', 'dashboard-pinned' in placed()[0], False)
    card = resolved('dashboard-pinned', 'Card', {'rows': [{'name': 'x'}]})
    check('Pinned ends with Manage pins', [i['resourceRefId'] for i in card['items']], ['dashboard-pinned-list', 'dashboard-pinned-manage'])
    manage = resolved('dashboard-pinned-manage', 'Button', {'available': True})
    check('Manage pins opens the Customize drawer, where the pinned list is edited', (manage['label'], manage['labelKey'], manage['actions']['openDrawer'][0]['resourceRefId'], manage['disabled']),
          ('Manage pins', 'app.dashboard.pinned.manage', 'dashboard-customize-body', False))
    _items, root, _out = placed(doc(namespaces=['team-b', 'team-a']))
    check('the default Namespaces are the root\'s queryDefaults', root['queryDefaults'], [{'name': 'projects', 'value': 'team-a,team-b'}])
    for wname, layout_ in (('page-dashboard', doc()), ('page-dashboard', layout)):
        allrefs = {r['id'] for r in named(DASH, 'Flex', wname)['spec']['resourcesRefs']['items']}
        got = [i['resourceRefId'] for i in resolved(wname, 'Flex', layout_out(layout=layout_))['items']]
        check(f'{wname}: every placed widget is one of its refs', [i for i in got if i not in allrefs], [])
    # Every set of hidden sections: each column lists exactly the cards of the sections the person shows, in the chart's order.
    import itertools
    cols = [i for i in IDS if i in SIDE or i in MAIN]
    for n in range(len(cols) + 1):
        for hidden in itertools.combinations(cols, n):
            lay = doc([sec(k, visible=False) for k in hidden]) if hidden else doc()
            check(f'hidden {list(hidden)}: the side column lists the cards of the sections shown', side(lay), ['dashboard-needs-by-source-card'] + [SIDE[k] for k in SIDE if k not in hidden])
            check(f'hidden {list(hidden)}: the main column lists Open issues, its calm line and the sections shown', main_left(lay), ['dashboard-needs-list', 'dashboard-needs-calm'] + [MAIN[k] for k in MAIN if k not in hidden])
            check(f'hidden {list(hidden)}: the root lists one main row, whatever is hidden', [i for i in placed(lay)[0] if i.startswith('dashboard-main')], ['dashboard-main'])


@case('each card of the main row says for itself whether it is drawn, from the inbox it reads: hidden, computed')
def _():
    one_source = {'sources': SRC, 'needs': {'count': 3, 'bySource': [{'source': 'Alerts', 'count': 3}]}, 'health': {'summary': 'x'}, 'capacity': None}
    check('everything to show: only the open-issues card is drawn of the two (the calm line is for when nothing is open), none of the others hidden',
          [hidden_of(n) for n in ('dashboard-needs-list', 'dashboard-needs-calm', 'dashboard-needs-by-source-card', 'dashboard-health', 'dashboard-capacity')], [False, True, False, False, False])
    quiet = {'needs': {'count': 0, 'bySource': []}}
    check('nothing open, every source read: neither card (the stat cards show the zeros)', (hidden_of('dashboard-needs-list', **quiet), hidden_of('dashboard-needs-calm', **quiet)), (True, True))
    check('nothing open but a source was not checked: the calm line, which says so', (hidden_of('dashboard-needs-list', sources=[{'key': 'incidents', 'inView': True, 'failed': True}], **quiet), hidden_of('dashboard-needs-calm', sources=[{'key': 'incidents', 'inView': True, 'failed': True}], **quiet)), (True, False))
    check('no page the caller can open (no sources): neither Open issues nor a calm sentence', (hidden_of('dashboard-needs-list', sources=[]), hidden_of('dashboard-needs-calm', sources=[], needs={'count': 0})), (True, True))
    check('by source: hidden below two pages (the card is checked in full in "what each section shows")', (hidden_of('dashboard-needs-by-source-card', **one_source), hidden_of('dashboard-needs-by-source-card')), (True, False))
    named_ = named(DASH, 'Row', 'dashboard-main')['spec']
    # The row's widths follow the same facts: the main column takes the whole row while nothing is drawn on the right.
    wide = lambda **ds: [(i['resourceRefId'], i['size']) for i in resolved('dashboard-main', 'Row', dict(INBOX, **ds))['items']]  # noqa: E731
    check('the main row: two thirds and one third while the right column draws, the whole row when not', (wide(), wide(needs={'count': 3, 'bySource': []}, health=None, capacity=None)), ([('dashboard-main-left', 16), ('dashboard-side', 8)], [('dashboard-main-left', 24)]))
    check('the row declares the cards it lists', named_['widgetData']['allowedResources'], ['flexes'])


@case('every section id agrees across the chart')
def _():
    doc_ra = named(DASH, 'RESTAction', 'dashboard-layout')['spec']['filter']
    check('the layout RESTAction knows exactly the chart\'s sections', re.search(r'def ids: (\[.*?\]);', doc_ra).group(1), json.dumps(IDS))
    check('every section has its place, top, main or side', sorted(list(TOP) + list(SIDE) + list(MAIN)), sorted(IDS))
    root_refs = {r['id']: r for r in named(DASH, 'Flex', 'page-dashboard')['spec']['resourcesRefs']['items']}
    side_refs = {r['id']: r for r in named(DASH, 'Flex', 'dashboard-side')['spec']['resourcesRefs']['items']}
    main_refs = {r['id']: r for r in named(DASH, 'Flex', 'dashboard-main-left')['spec']['resourcesRefs']['items']}
    check('the top sections are the root\'s refs', [w in root_refs for w in TOP.values()], [True] * len(TOP))
    check('the side sections are the side column\'s refs', [w in side_refs for w in SIDE.values()], [True] * len(SIDE))
    check('and the root has a ref for the main row', sorted(r for r in root_refs if r.startswith('dashboard-main')), ['dashboard-main'])
    check('the main sections are the main column\'s refs', [w in main_refs for w in MAIN.values()], [True] * len(MAIN))
    for w in list(TOP.values()) + list(SIDE.values()) + list(MAIN.values()):
        ref = root_refs.get(w) or side_refs.get(w) or main_refs.get(w)
        kind = {'listies': 'Listy', 'flexes': 'Flex', 'cards': 'Card'}[ref['resource']]
        named(DASH, kind, w)


@case('only the person\'s own layout writes carry confirmAgentOnly')
def _():
    flagged = []
    for d in [d for d in DASH if 'spec' in d]:
        text = json.dumps(d['spec'])
        if 'confirmAgentOnly' in text:
            flagged.append(d['metadata']['name'])
    check('exactly the layout writers', sorted(flagged), ['dashboard-customize-form', 'dashboard-customize-reset', 'dashboard-guide-hide'])


@case('the write goes to the caller\'s own ConfigMap, by name, and to nothing else')
def _():
    out = layout_out()
    for name, kind in [('dashboard-customize-form', 'Form'), ('dashboard-customize-reset', 'Button')]:
        refs = [r for r in refs_of(name, kind, out) if r.get('id') == 'layout-cm']
        check(f'{name}: one ref, a PATCH of the caller\'s ConfigMap', refs, [{'id': 'layout-cm', 'apiVersion': 'v1', 'resource': 'configmaps', 'namespace': LAYOUT_NS, 'name': f'dashboard-{sha16(USER)}', 'verb': 'PATCH'}])
        check(f'{name}: no ref without an identity', [r for r in refs_of(name, kind, layout_out(user=None)) if r.get('id') == 'layout-cm'], [])
    for d in DASH:
        # the first-composition card's Delete is the one other write on this page: it deletes that composition (its own test says how)
        if (d.get('kind') == 'Button' or d.get('kind') == 'Form') and not d['metadata']['name'].startswith('dashboard-fc-'):
            for t in d['spec'].get('resourcesRefsTemplate') or []:
                check(f'{d["metadata"]["name"]}: only ever PATCHes', t['template']['verb'], 'PATCH')
    users = {'dana': sha16('dana'), 'sam': sha16('sam')}
    check('two people never share a ConfigMap name', len(set(users.values())), 2)


# --- 6. Customize --------------------------------------------------------------------------------------
@case('Customize is disabled, with the reason, where it cannot work')
def _():
    def b(**kw):
        d = resolved('dashboard-customize', 'Button', layout_out(**kw))
        return d['disabled'], (d['disabledReasonKey'] if d['disabled'] else '')
    check('usable', b(), (False, ''))
    check('not enabled: disabled, with its reason', b(error=STATUS(404)), (True, 'app.dashboard.customize.reason-not-enabled'))
    check('forbidden: disabled, and the reason is the person\'s access (not "not enabled")', b(error=STATUS(403)), (True, 'app.dashboard.customize.reason-no-access'))
    check('unreadable: disabled, and not said to be "not enabled"', b(error=STATUS(500)), (True, 'app.dashboard.customize.reason-unreadable'))
    check('the English beside the key is the sentence of the commonest cause', named(DASH, 'Button', 'dashboard-customize')['spec']['widgetData']['disabledReason'], "Personalization isn't enabled on this installation")
    act = named(DASH, 'Button', 'dashboard-customize')['spec']['widgetData']['actions']['openDrawer'][0]
    check('it opens the drawer', (act['type'], act['resourceRefId'], act['title']), ('openDrawer', 'dashboard-customize-body', 'Customize dashboard'))
    header = named(DASH, 'PageHeader', 'dashboard-page-header')['spec']['widgetData']['items']
    check('it is in the page header, before Ask Agentiko and New composition', [i['resourceRefId'] for i in header], ['dashboard-customize', 'dashboard-ask-agentiko', 'dashboard-new-composition'])



@case('Create composition is greyed, with the reason, only when the caller may create in no namespace; with no answer it stays usable')
def _():
    def b(out):
        d = resolved('dashboard-new-composition', 'Button', out)
        return d['disabled']
    check('a namespace to create in', b({'blueprints': [{'name': 'a'}], 'noNamespace': False}), False)
    check('blueprints ready but no namespace to create in: greyed', b({'blueprints': [], 'noNamespace': True}), True)
    check('no blueprint at all (not the same answer): usable', b({'blueprints': [], 'none': True, 'noNamespace': False}), False)
    check('the blueprint list could not be read: usable, the picker says what it finds', b({'readFailed': True}), False)
    check('no answer at all: usable', b({}), False)
    for m in MARKERS:
        check(f'{m["reason"]}: the marker of a failed apiRef is no answer: usable', b(m), False)
    w = named(DASH, 'Button', 'dashboard-new-composition')['spec']['widgetData']
    check('the reason is by key, with its English beside it', (w['disabledReason'], w['disabledReasonKey']), ('Not available with your access', 'app.dashboard.new-composition.no-namespace'))
    check('it opens the same picker as the shell\'s button', (w['actions']['openDrawer'][0]['resourceRefId'], w['clickActionId']), ('compositions-picker', 'new-composition-open'))
    refs = {r['id']: r for r in named(DASH, 'Button', 'dashboard-new-composition')['spec']['resourcesRefs']['items']}
    check('the picker ref points at the compositions page namespace', (refs['compositions-picker']['namespace'], refs['compositions-picker']['name']), ('krateo-compositions', 'compositions-picker'))
    check('it reads the dashboard\'s own createable-blueprints', named(DASH, 'Button', 'dashboard-new-composition')['spec']['apiRef']['name'], 'createable-blueprints')

# --- 6b. the layout cannot be computed at all ------------------------------------------------------------
# snowplow#1697: a widget annotated `krateo.io/api-ref-on-error: template` whose apiRef fails (the RESTAction
# does not compile, snowplow answers 5xx, a timeout) runs its widgetDataTemplate over
# { available: false, reason: <fixed class>, status: <HTTP code or 0> } instead of failing whole. The marker
# is told from the RESTAction's own answers by `state`: every answer of dashboard-layout carries one, the
# marker never does.
MARKERS = [{'available': False, 'reason': 'JQCompile', 'status': 0}, {'available': False, 'reason': 'Upstream5xx', 'status': 503},
           {'available': False, 'reason': 'Timeout', 'status': 0}, {'available': False, 'reason': 'Forbidden', 'status': 403}]


@case('every widget that reads the layout survives its failure: it declares it, and the marker is not an answer of the RESTAction')
def _():
    readers = [d for d in DASH if d.get('apiVersion', '').startswith('widgets.templates.krateo.io')
               and d['spec'].get('apiRef', {}).get('name') == 'dashboard-layout']
    check('the readers are the root, the two columns, the Customize button, the writers and the note',
          sorted(d['metadata']['name'] for d in readers),
          ['dashboard-customize', 'dashboard-customize-form', 'dashboard-customize-reset', 'dashboard-guide-hide', 'dashboard-hidden', 'dashboard-hidden-customize', 'dashboard-hidden-note', 'dashboard-main-left', 'dashboard-pinned-manage', 'dashboard-side', 'page-dashboard'])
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
        check(f'{m["reason"]}: every section shown', items, DEFAULT_UNREAD)
        check(f'{m["reason"]}: no default Namespace, as for any default', root['queryDefaults'], [{'name': 'projects', 'value': ''}])
        d = resolved('dashboard-customize', 'Button', m)
        check(f'{m["reason"]}: Customize disabled with the reason', (d['disabled'], d['disabledReasonKey']), (True, 'app.dashboard.customize.reason-not-loaded'))
    # the states of the RESTAction keep their own words, and none of them says "couldn't be loaded"
    def tip(**kw):
        d = resolved('dashboard-customize', 'Button', layout_out(**kw))
        return d['disabledReasonKey'] if d['disabled'] else ''
    check('not enabled keeps its reason', tip(error=STATUS(404)), 'app.dashboard.customize.reason-not-enabled')
    check('unreadable keeps its reason', tip(error=STATUS(500)), 'app.dashboard.customize.reason-unreadable')
    check('anonymous keeps its reason', tip(user=None), 'app.dashboard.customize.reason-not-enabled')
    check('usable: no reason', tip(), '')


@case('the other layout readers draw nothing, and say nothing false, when the layout cannot be computed')
def _():
    for m in MARKERS:
        check(f'{m["reason"]}: the hidden note is empty', resolved('dashboard-hidden-note', 'Paragraph', m)['text'], '')
        check(f'{m["reason"]}: no writer has anything to patch', refs_of('dashboard-customize-reset', 'Button', m), [])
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
    layout = doc([sec('guide'), sec('stats', visible=False), sec('tenants'), sec('health'), sec('capacity'), sec('recent')],
                 pinned=[{'kind': 'App', 'namespace': 'team-a', 'name': 'one'}], namespaces=['team-a', 'team-b'])
    out = layout_out(layout=layout)
    form = resolved('dashboard-customize-form', 'Form', out)
    iv = form['initialValues']
    check('the sections, in the page\'s order, with names the person knows', [(s['label'], s['visible']) for s in iv['sections']],
          [('Get started', True), ('Stat cards', False), ('Tenants', True), ('Health of compositions', True), ('Capacity in use', True), ('Recent changes', True)])
    check('pins are `Kind/namespace/name`, the default Namespaces a list', (iv['pinned'], iv['scope']), (['App/team-a/one'], ['team-a', 'team-b']))
    sent = payload_of(form_values(iv))
    check('a round trip with no edit writes back what the layout holds', sent, {**layout, 'sections': layout['sections']})
    iv2 = form_values(iv)
    iv2['sections'][1]['visible'] = True
    iv2['sections'][5]['visible'] = False
    iv2['pinned'] = ['App/team-a/one', 'Db/team-b/two']
    iv2['scope'] = []
    sent = payload_of(iv2)
    check('an edit: the switches are their values',
          [(s['id'], s['visible'], s['order']) for s in sent['sections']],
          [('guide', True, 0), ('stats', True, 1), ('tenants', True, 2), ('health', True, 3), ('capacity', True, 4), ('recent', False, 5)])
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
    check('one switch per section, and it says what it does', {k: v.get('title') for k, v in rows.items() if k not in ('id', 'label')}, {'visible': 'Show'})
    check('the section list is a fixed list, not reorderable (a section has its place), titled by the section name; its identifiers are not drawn',
          form['objectFields'], [{'path': 'sections', 'displayField': 'label', 'fixedRows': True, 'hiddenFields': ['id', 'label']}])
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
def pinned_out(layout, compositions, error=None, **more):
    ra = named(DASH, 'RESTAction', 'dashboard-pinned')['spec']
    d = {'username': USER, 'layoutCm': cm(layout), 'allCompositions': compositions}
    if error:
        d['allCompositionsError'] = error
    d.update(more)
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
    check('one that needs attention is red', (rows[('App', 'broken')]['state'], rows[('App', 'broken')]['tone']), ('Not ready', 'bad'))
    check('one that is gone, or the caller cannot list: only its name, a warning, no link', (rows[('App', 'gone')]['state'], rows[('App', 'gone')]['tone'], rows[('App', 'gone')]['href']), ('Not available', 'warn', ''))
    check('a gone pin says so in the catalog\'s words, and what to do about it (Manage pins is where the list is edited); the others carry no hint',
          [(k[1], rows[k].get('stateKey'), rows[k].get('subKey')) for k in (('App', 'ready'), ('App', 'broken'), ('App', 'gone'))],
          [('ready', 'app.shared.composition-state.healthy', None), ('broken', 'app.shared.composition-state.failed', None), ('gone', 'app.dashboard.pinned.unavailable', 'app.dashboard.pinned.unavailable-hint')])
    check('the same name under another kind is another composition', rows[('Db', 'ready')]['state'], 'Not available')
    check('the pins keep the person\'s order', [(r['kind'], r['name']) for r in out['rows']], [('App', 'ready'), ('App', 'broken'), ('App', 'gone'), ('Db', 'ready')])
    check('nothing of a composition that is not pinned', 'other' in json.dumps(out), False)
    check('no layout, no pins: no rows', pinned_out(None, comps)['rows'], [])
    paused = pinned_out(doc(pinned=[{'kind': 'App', 'namespace': 'team-a', 'name': 'p'}]), [comp('App', 'team-a', 'p', reason='ReconcilePaused')])
    check('a paused one is Paused and not an exception', (paused['rows'][0]['state'], paused['rows'][0]['tone']), ('Paused', ''))
    card = resolved('dashboard-pinned', 'Card', out)
    check('the card: Pinned, as every card of the page', (card['title'], card['variant'], [i['resourceRefId'] for i in card['items']]), ('Pinned', 'outlined', ['dashboard-pinned-list', 'dashboard-pinned-manage']))
    check('its list is the rows', resolved('dashboard-pinned-list', 'Listy', out)['dataSource'], out['rows'])
    ra = named(DASH, 'RESTAction', 'dashboard-pinned')['spec']
    check('the compositions are listed under the caller\'s own access', [(s['name'], bool(s.get('userAccessFilter'))) for s in ra['api']], [('layoutCm', False), ('crds', True), ('allCompositions', True), ('sharedVersions', False), ('sharedKinds', False), ('sharedCompositions', True)])  # the discovery is read as the caller: it names kinds, no object


@case('Pinned: a pin that was not found while a read FAILED is not "Not available" (which tells the person to remove it)')
def _():
    layout = doc(pinned=[{'kind': 'App', 'namespace': 'team-a', 'name': 'ready'}, {'kind': 'App', 'namespace': 'team-a', 'name': 'gone'}])
    comps = [comp('App', 'team-a', 'ready')]
    status = [{'code': 503, 'message': 'unavailable'}]
    control = {(r['name']): r for r in pinned_out(layout, comps)['rows']}
    check('CONTROL: every read worked, so the pin that is not there is "Not available" and says to remove it', (control['gone']['stateKey'], control['gone']['subKey']), ('app.dashboard.pinned.unavailable', 'app.dashboard.pinned.unavailable-hint'))
    for key in ('crdsError', 'allCompositionsError', 'sharedVersionsError', 'sharedKindsError', 'sharedCompositionsError'):
        rows = {r['name']: r for r in pinned_out(layout, comps, **{} if key == 'allCompositionsError' else {key: status}, error=status if key == 'allCompositionsError' else None)['rows']}
        check(f'{key}: the pin not found is "could not be read" and is kept, with no advice to remove it',
              (rows['gone']['state'], rows['gone']['stateKey'], rows['gone']['subKey'], rows['gone']['tone'], 'Remove' in rows['gone']['sub']),
              ('Couldn’t be read', 'app.dashboard.pinned.unread', 'app.dashboard.pinned.unread-hint', 'warn', False))
        check(f'{key}: a pin that was found keeps its state', (rows['ready']['stateKey'], rows['ready']['href']), ('app.shared.composition-state.healthy', '/compositions/team-a/ready'))
    check('an empty error leaves "Not available"', pinned_out(layout, comps, sharedKindsError=[])['rows'][1]['stateKey'], 'app.dashboard.pinned.unavailable')


@case('the compositions a person can pin are only those they may list')
def _():
    ra = named(DASH, 'RESTAction', 'dashboard-pin-options')['spec']
    out = jq(ra['filter'], {'allCompositions': [comp('App', 'team-b', 'b'), comp('App', 'team-a', 'a'), comp('Db', 'team-a', 'a')]})
    check('options: label, value Kind/ns/name, description; by name', out, [
        {'label': 'a', 'value': 'App/team-a/a', 'description': 'App · team-a'}, {'label': 'a', 'value': 'Db/team-a/a', 'description': 'Db · team-a'},
        {'label': 'b', 'value': 'App/team-b/b', 'description': 'App · team-b'}])
    check('none listed: an empty list, not an error', jq(ra['filter'], {}), [])
    check('the stages are the compositions list\'s, copied (so the stage cache serves one read)', [s['name'] for s in ra['api']], ['crds', 'allCompositions', 'sharedVersions', 'sharedKinds', 'sharedCompositions'])
    portal = named(render('portal'), 'RESTAction', 'compositions-list')['spec']['api']
    mine = {s['name']: s for s in named(DASH, 'RESTAction', 'dashboard-pinned')['spec']['api']}
    theirs = {s['name']: s for s in portal}
    for n in ('crds', 'allCompositions'):
        check(f'stage {n} is byte-for-byte compositions-list\'s', mine[n], theirs[n])


# --- 8. hiding is presentation only -----------------------------------------------------------------------
@case('a hidden section is not skipped: its widget has no layout to read')
def _():
    for i in IDS:
        name = TOP.get(i) or SIDE.get(i) or MAIN[i]
        w = next(d for d in DASH if d.get('metadata', {}).get('name') == name and d.get('apiVersion', '').startswith('widgets'))['spec']
        check(f'{i}: the section widget declares no identity, so it is the same for everyone and the same hidden or not',
              ('identityContext' in w, 'dashboard-layout' in json.dumps(w.get('apiRef'))), (i == 'guide', False))
    for d in [d for d in DASH if 'spec' in d]:
        if d['kind'] in ('Flex', 'Card', 'Listy', 'Descriptions', 'Paragraph') and 'identityContext' not in d['spec']:
            api = d['spec'].get('apiRef', {}).get('name')
            check(f'{d["metadata"]["name"]}: reads no layout without a declared identity', api in ('dashboard-layout', 'dashboard-pinned', 'createable-blueprints'), False)
    FC = ('dashboard-fc-stages', 'dashboard-fc-lagging', 'dashboard-fc-lagging-slot', 'dashboard-fc-note', 'dashboard-fc-failure', 'dashboard-fc-refused', 'dashboard-fc-foot', 'dashboard-fc-failure-fallback', 'dashboard-fc-said-title', 'dashboard-fc-said', 'dashboard-fc-retry', 'dashboard-fc-address', 'dashboard-fc-actions', 'dashboard-fc-open', 'dashboard-fc-create-another', 'dashboard-fc-meta', 'dashboard-fc-address-row', 'dashboard-fc-address-open', 'dashboard-fc-address-open-default', 'dashboard-fc-ask-creating', 'dashboard-fc-ask-failed', 'dashboard-fc-edit', 'dashboard-fc-delete', 'dashboard-fc-creates-slot', 'dashboard-fc-creates')
    guide = ('dashboard-guide', 'dashboard-guide-card', 'dashboard-guide-steps', 'dashboard-guide-default-steps', 'dashboard-guide-heading', 'dashboard-guide-intro', 'dashboard-first-composition', 'dashboard-fc-card', 'dashboard-returning-below') + tuple(n for n in FC) + ('dashboard-returning-all', 'dashboard-returning-ask', 'dashboard-returning-attention', 'dashboard-returning-attention-card', 'dashboard-returning-attention-sentence', 'dashboard-returning-header', 'dashboard-first-composition-header', 'dashboard-returning-below', 'dashboard-next-steps', 'dashboard-first-visit-empty-ask', 'dashboard-first-composition-header', 'dashboard-returning-attention-detail', 'dashboard-returning-open', 'dashboard-returning-recent', 'dashboard-returning-recent-list', 'dashboard-returning-list')
    declared = sorted(d['metadata']['name'] for d in DASH if d.get('spec', {}).get('identityContext') == ['username'] and d['metadata']['name'] not in guide)
    reads = sorted(d['metadata']['name'] for d in DASH if d.get('apiVersion', '').startswith('widgets') and d['spec'].get('apiRef', {}).get('name') in ('dashboard-layout', 'dashboard-pinned', 'dashboard-since', 'createable-blueprints'))
    check('every widget that reads the layout declares identityContext: [username], and no other does', declared, reads)


@case('what each section shows is the inbox\'s decision, not the layout\'s')
def _():
    def items(name, ds):
        return [i['resourceRefId'] for i in resolved(name, 'Flex', ds)['items']]
    src = lambda *keys: [{'key': k, 'inView': True, 'failed': False, 'items': 0} for k in keys]  # noqa: E731
    strip = named(DASH, 'Listy', 'dashboard-strip')['spec']['widgetData']
    check('stat cards: nothing drawn when no source is in view', (strip['hideWhenEmpty'], resolved('dashboard-strip', 'Listy', {'sources': []})['dataSource']), (True, []))
    only = lambda ds, keep: [n for n in keep if not resolved(n, 'Card', ds).get('hidden', False)]  # noqa: E731  (each card decides by its own condition: `hidden`)
    check('health: needs the compositions source and its read', (only({'sources': src('compositions'), 'health': {'summary': '1 paused · 9 in all'}}, ['dashboard-health']),
                                                                 only({'sources': src('alerts'), 'health': {'summary': 'x'}}, ['dashboard-health']),
                                                                 only({'sources': src('compositions'), 'health': None}, ['dashboard-health'])), (['dashboard-health'], [], []))
    check('capacity: only when the inbox has capacity (one Namespace)', (only({'capacity': {'rows': []}}, ['dashboard-capacity']), only({'capacity': None}, ['dashboard-capacity'])), (['dashboard-capacity'], []))
    check('by source: only when issues come from two or more pages (one page: the donut shows nothing the card does not)', (only({'needs': {'count': 3, 'bySource': [{'source': 'Alerts', 'count': 2}, {'source': 'Agents', 'count': 1}]}}, ['dashboard-needs-by-source-card']), only({'needs': {'count': 2, 'bySource': [{'source': 'Alerts', 'count': 2}]}}, ['dashboard-needs-by-source-card']), only({'needs': {'count': 0, 'bySource': []}}, ['dashboard-needs-by-source-card']), only({}, ['dashboard-needs-by-source-card'])),
          (['dashboard-needs-by-source-card'], [], [], []))
    check('the first visit replaces the inbox only while a person who is not an administrator owns no composition (an administrator keeps the operator page; a failed read is not a first visit)',
          (placed(owned=[], admin=False)[0][:1], placed()[0][:1], placed(owned=[], readfail=True, admin=False)[0][:1], placed(owned=[])[0][:1]),
          (['dashboard-first-visit-header'], ['dashboard-page-header'], ['dashboard-page-header'], ['dashboard-page-header']))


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
        'personal': dict(layout=doc([sec('stats', visible=False), sec('health'), sec('capacity'), sec('recent', visible=False)],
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
    for name, kind in (('dashboard-pinned', 'Card'), ('dashboard-pinned-list', 'Listy')):
        d = copy.deepcopy(named(DASH, kind, name))
        d['spec']['widgetData'] = resolved(name, kind, pinned)
        validate(f'resolved {kind} {name}', d)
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
