#!/usr/bin/env python3
"""The Dashboard's Tenants card (approved mockup C6, admins only), over the chart's OWN jq.

WHAT IT GUARDS.
  - WHO SEES IT. A permission, not a group: the `admin` access stage's `.admin[0].allowed` (snowplow#1730; the one stage and gate
    are portal.adminAccess*, _admin-access.tpl). Anything but an explicit true (false, an unanswered or absent
    check) is "not an admin": the RESTAction answers `{ admin: false }` and nothing else (no tenant name, no
    count, no quota), the Namespace and quota reads are NOT made (their iterators yield nothing), and the
    section and the inbox body's placement draw nothing, so a caller who is not an admin has today's dashboard.
    The fixtures set `.admin[0].allowed`, as the stage's answer; the chart needs the snowplow that has the stage kind.
  - WHAT A TENANT IS. A Namespace labelled krateo.io/tenant, named by its krateo.io/tenant-user label (the
    namespace's own name where that is missing); Namespaces with one name are ONE tenant; unlabelled
    Namespaces are not tenants.
  - THE COUNTS are the Health card's states (OK, Warning, Critical, Unknown) from the same composition state,
    paused apart; the tile definitions in dashboard-inbox and the buckets here are held to the same mapping.
  - ORDER AND CAP. Critical (most first), then Warning, then name; ten rows, then a link "and N more tenants" to the dashboard scoped to those tenants.
  - QUOTA is the tightest ResourceQuota per resource in each Namespace of the tenant, SUMMED; it is flagged
    (orange) when ANY ONE Namespace has passed 90% of its limit (exactly 90% is not past it); no quota is
    said, a failed read is said on the cell and the rows stay.
  - THE STATES. Empty (no tenant-labelled Namespace) is one sentence; unreadable is one sentence with the
    reason, never "no tenants".
  - THE CLICK. A row's route is /dashboard?projects=<its namespaces, comma-joined>, the Namespace picker's
    own scoping; the Table navigates by that cell.
  - PLACEMENT. The section `tenants` follows Health of compositions in a person's layout (hideable, foldable,
    default on), and the inbox body places the same Collapse after the Health card where personalization is
    not enabled.
  - With --crds DIR, every widget, as authored and as resolved, validates against the frontend CRDs.

HOW. The chart is rendered with helm; each stage's own filter runs over the objects the apiserver would
return (and a stage whose `dependsOn.iterator` yields nothing makes no read, as snowplow does), then the
RESTAction's filter, then each widget's widgetDataTemplate. snowplow's jq modules are on the search path
(snowplow-path.py; SNOWPLOW_SRC=<checkout> skips the clone).

--controls runs the same cases against copies of the chart with ONE rule deliberately broken each, and
fails unless the case that guards that rule fails (and fails ONLY on its own rule's cases being broken):
a case that passes with its rule gone guards nothing.

Usage: test-dashboard-tenants.py [--crds DIR] [--controls]
"""
import argparse
import copy
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
NS = 'krateo-system'
MUTATION = os.environ.get('TENANTS_MUTATION', '')
TEMPLATES = 'helm/dashboard-page/templates'

# (name, file, old, new, the cases that must fail when the rule is gone)
MUTATIONS = [
    ('a failed access stage fails the RESTAction', '_admin-access.tpl', '  continueOnError: true\n  errorKey: adminError\n', '', ['not an admin']),
    ('admin gate removed', 'restaction.dashboard-tenants.yaml', 'isAdmin as $admin', 'true as $admin', ['not an admin']),
    ('namespaces read for everyone', 'restaction.dashboard-tenants.yaml',
     '''name: namespaces
      dependsOn:
        name: ""
        iterator: '[ {{ include "portal.adminAccessGate" . }} | {admin: true} ]\'''',
     '''name: namespaces
      dependsOn:
        name: ""
        iterator: '[ {admin: true} ]\'''', ['not an admin']),
    ('quotas read for everyone', 'restaction.dashboard-tenants.yaml',
     '''name: quotas
      dependsOn:
        name: ""
        iterator: '[ {{ include "portal.adminAccessGate" . }} | {admin: true} ]\'''',
     '''name: quotas
      dependsOn:
        name: ""
        iterator: '[ {admin: true} ]\'''', ['not an admin']),
    ('anything but false is admin', '_admin-access.tpl',
     'def isAdmin: ((((.admin // [])[0] // {}).allowed // false) == true);', 'def isAdmin: ((((.admin // [])[0] // {}).allowed // true) == true);', ['not an admin']),
    ('section drawn for everyone', 'collapse.dashboard-sections.yaml',
     '"cond" "($r.show // false) == true"', '"cond" "true"', ['not an admin']),
    ('plain section drawn for everyone', 'card.dashboard-tenants.yaml',
     'if (.show // false) == true then [ { key: "tenants"', 'if true then [ { key: "tenants"', ['not an admin']),
    ('paused counted as Warning', 'restaction.dashboard-tenants.yaml', 'paused: "paused"}[.]', 'paused: "warning"}[.]', ['counts', 'same states as the Health card']),
    ('Unknown counted as OK', 'restaction.dashboard-tenants.yaml', 'unknown: "unknown", paused: "paused"', 'unknown: "ok", paused: "paused"', ['counts', 'same states as the Health card']),
    ('sorted by name only', 'restaction.dashboard-tenants.yaml', 'sort_by(-.critical, -.warning, .name)', 'sort_by(.name)', ['sort']),
    ('no cap', 'restaction.dashboard-tenants.yaml', 'def cap: 10;', 'def cap: 1000;', ['cap']),
    ('quota is the largest, not the sum', 'restaction.dashboard-tenants.yaml', '([ $per[].hard ] | add) as $hard', '([ $per[].hard ] | max) as $hard', ['quota sum', 'quota flag']),
    ('flag on the sum, not any one namespace', 'restaction.dashboard-tenants.yaml',
     'hi: any($per[]; .used != null and .hard > 0 and (.used / .hard) > 0.9),', 'hi: ($hard > 0 and $used != null and ($used / $hard) > 0.9),', ['quota flag']),
    ('flag at exactly 90%', 'restaction.dashboard-tenants.yaml', '(.used / .hard) > 0.9)', '(.used / .hard) >= 0.9)', ['quota flag']),
    ('an unreadable tenant list reads as none', 'restaction.dashboard-tenants.yaml',
     'if $nsErr != "" or $cErr != "" or $nsList == null then', 'if false then', ['unreadable']),
    ('tenant-user label ignored', 'restaction.dashboard-tenants.yaml',
     'tenant: ((.metadata.labels // {})["krateo.io/tenant-user"] // "")', 'tenant: ""', ['tenant naming', 'counts', 'sort', 'quota sum', 'quota flag', 'click', 'cap', 'selected']),
    ('unlabelled namespaces are tenants', 'restaction.dashboard-tenants.yaml',
     'select(((.metadata.labels // {})["krateo.io/tenant"] // "") != "") | ', '', ['tenant naming', 'empty', 'admin sees the card']),
    ('the section is after Capacity, not Health', '_layout.tpl',
     '''  {"id": "tenants",  "label": "Tenants",               "open": "dashboard-section-tenants",  "collapsed": "dashboard-section-tenants-collapsed",  "always": false},
  {"id": "capacity", "label": "Capacity in use",       "open": "dashboard-section-capacity", "collapsed": "dashboard-section-capacity-collapsed", "always": false},
''', '''  {"id": "capacity", "label": "Capacity in use",       "open": "dashboard-section-capacity", "collapsed": "dashboard-section-capacity-collapsed", "always": false},
  {"id": "tenants",  "label": "Tenants",               "open": "dashboard-section-tenants",  "collapsed": "dashboard-section-tenants-collapsed",  "always": false},
''', ['placement']),
    ('a row is never selected', 'restaction.dashboard-tenants.yaml', 'selected: (($picked | length) > 0 and $picked == ($nss | sort)),', 'selected: false,', ['selected']),
    ('a part of a tenant selects it', 'restaction.dashboard-tenants.yaml', '$picked == ($nss | sort)),', '($picked | length) > 0 and all($picked[]; . as $p | $nss | index($p) != null)),', ['selected']),
    ('the link goes to the first ten, not the rest', 'restaction.dashboard-tenants.yaml', '$all[cap:][].namespaces[]', '$all[0:cap][].namespaces[]', ['cap']),
    ('the bar fills past 100', 'restaction.dashboard-tenants.yaml', '[ ($used / $hard * 100 | round), 100 ] | min', '$used / $hard * 100 | round', ['quota flag']),
    ('route is not the picker scoping', 'restaction.dashboard-tenants.yaml', 'route: ("/dashboard?projects=" + ($nss', 'route: ("/dashboard?namespace=" + ($nss', ['click']),
]

failures = []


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
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        if MUTATION:
            name, fname, old, new, _expect = next(m for m in MUTATIONS if m[0] == MUTATION)
            path = os.path.join(copy_dir, 'templates', fname)
            with open(path, encoding='utf-8') as fh:
                src = fh.read()
            if src.count(old) != 1:
                raise RuntimeError(f'mutation {name!r}: the text to break occurs {src.count(old)} times in {fname}, not once')
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(src.replace(old, new))
        proc = subprocess.run(['helm', 'template', 'd', copy_dir, '--namespace', NS], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template {chart} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    raise AssertionError(f'{kind}/{name} not in the rendered chart')


_spec = importlib.util.spec_from_file_location('spath', os.path.join(HERE, 'snowplow-path.py'))
spath = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(spath)


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-L', spath.jq_modules(), '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()[:300]}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def query(text):
    start = text.find('${')
    if start < 0:
        return None
    depth, i = 1, start + 2
    while i < len(text):
        depth += {'{': 1, '}': -1}.get(text[i], 0)
        if depth == 0:
            return text[start + 2:i].strip()
        i += 1
    return None


# --- fixtures: raw objects as the apiserver returns them ----------------------------------------------
def condition(kind, status, reason='', message=''):
    return {'type': kind, 'status': status, 'reason': reason, 'message': message}


STATE_CONDITIONS = {
    'healthy': ([condition('Ready', 'True', 'Available'), condition('Synced', 'True', 'ReconcileSuccess')], True),
    'pending': ([condition('Ready', 'False', 'Creating')], None),
    'drift': ([condition('Ready', 'True', 'Available'), condition('Synced', 'False', 'ReconcileError')], True),
    'degraded': ([condition('Ready', 'True', 'Available'), condition('Synced', 'True', 'ReconcileSuccess')], False),
    'failed': ([condition('Ready', 'False', 'InstallFailing')], None),
    'unknown': ([condition('Ready', 'Unknown', 'ZeroEvidence')], None),
    'forbidden': ([condition('Ready', 'Unknown', 'ChildrenForbidden')], None),  # failed (portal#719), so Critical
    'paused': ([condition('Ready', 'True', 'ReconcilePaused')], True),
}
BUCKET = {'healthy': 'ok', 'pending': 'warning', 'drift': 'warning', 'degraded': 'warning', 'failed': 'critical',
          'forbidden': 'critical', 'unknown': 'unknown', 'paused': 'paused'}


def comp(name, ns, state):
    conds, wh = STATE_CONDITIONS[state]
    status = {'conditions': conds}
    if wh is not None:
        status['workloadHealthy'] = wh
    return {'apiVersion': 'composition.krateo.io/v1', 'kind': 'Demo',
            'metadata': {'name': name, 'namespace': ns, 'uid': f'uid-{ns}-{name}', 'creationTimestamp': '2026-11-01T00:00:00Z'},
            'status': status}


def ns_obj(name, tenant=None, user=None):
    labels = {}
    if tenant is not None:
        labels['krateo.io/tenant'] = tenant
    if user is not None:
        labels['krateo.io/tenant-user'] = user
    return {'metadata': {'name': name, 'labels': labels}}


def quota(ns, hard, used, name='q'):
    return {'metadata': {'name': name, 'namespace': ns}, 'status': {'hard': hard, 'used': used}}


def comps(ns, **counts):
    return [comp(f'{state}-{i}', ns, state) for state, n in counts.items() for i in range(n)]


CRDS = [{'metadata': {'name': 'demos', 'namespace': NS}, 'status': {'resource': 'demos', 'apiVersion': 'composition.krateo.io/v1'}}]
ERR403 = [{'kind': 'Status', 'reason': 'Forbidden', 'code': 403, 'message': 'forbidden'}]

DASH = []
RA = {}
STAGES = {}
READS = []


def load():
    DASH[:] = render('dashboard-page')
    RA.update(named(DASH, 'RESTAction', 'dashboard-tenants')['spec'])
    STAGES.update({s['name']: s for s in RA['api']})


def tenants(namespaces=(), compositions=(), quotas=(), admin=True, errors=None, projects=None):
    """One resolve of dashboard-tenants: each stage's own filter over the raw objects, a stage whose
    iterator yields nothing making no read (READS records the ones that were made). `admin` is what snowplow's
    access stage would put at .admin[0].allowed: True, False, or None for no answer at all."""
    READS.clear()
    d = {}
    if projects is not None:
        d['projects'] = projects
    d['crds'] = jq(STAGES['crds']['filter'], {'crds': {'items': CRDS}})
    d['allCompositions'] = jq(STAGES['allCompositions']['filter'], {'allCompositions': {'items': list(compositions)}})
    if admin == 'empty':
        d['admin'] = []
    elif admin is not None:
        d['admin'] = [{'verb': 'list', 'group': 'composition.krateo.io', 'resource': '*', 'namespace': '', 'name': '', 'allowed': admin}]
    for name, raw in (('namespaces', {'items': list(namespaces)}), ('quotas', {'items': list(quotas)})):
        elements = jq(STAGES[name]['dependsOn']['iterator'], d)
        if elements:
            READS.append(name)
            d[name] = jq(STAGES[name]['filter'], {name: raw})
    for key, value in (errors or {}).items():
        d[key] = value
    return jq(RA['filter'], d)


def resolved(name, kind, out):
    doc = named(DASH, kind, name)
    data = copy.deepcopy(doc['spec']['widgetData'])
    for entry in doc['spec'].get('widgetDataTemplate') or []:
        program = query(entry['expression'])
        data[entry['forPath']] = jq(program, out) if program else entry['expression']
    return data


def cells(out):
    """The Table's rows as {valueKey: cell}."""
    return [{c['valueKey']: c for c in row} for row in resolved('dashboard-tenants-table', 'Table', out)['dataSource']]


def body_ids(out):
    return [i['resourceRefId'] for i in resolved('dashboard-tenants-body', 'Card', out)['items']]


def section_panels(out, name):
    return resolved(name, 'Collapse', out)['items']


GOOD_NS = [ns_obj('tenant-acme', 'true', 'acme'), ns_obj('tenant-globex', 'true', 'globex'), ns_obj('krateo-system')]
GOOD_COMPS = (comps('tenant-acme', healthy=12, drift=1) + comps('tenant-globex', healthy=7, failed=2, unknown=1, paused=1)
              + comps('krateo-system', healthy=3))

CASES = {}


def case(label):
    def wrap(fn):
        CASES[label] = fn
        return fn
    return wrap


@case('placement')
def _():
    root = named(DASH, 'Flex', 'page-dashboard')['spec']
    program = query(next(e for e in root['widgetDataTemplate'] if e['forPath'] == 'items')['expression'])
    default = {'available': True, 'hidden': 0, 'pinned': [],
               'sections': [{'id': i, 'visible': True, 'collapsed': False} for i in ('welcome', 'stats', 'health', 'tenants', 'capacity', 'needs', 'recent')]}
    items = [i['resourceRefId'] for i in jq(program, default)]
    at = items.index('dashboard-section-health') if 'dashboard-section-health' in items else -1
    check('placement: the Tenants section is the one after Health of compositions',
          items[at + 1:at + 2], ['dashboard-section-tenants'])
    hidden = copy.deepcopy(default)
    hidden['sections'][3]['visible'] = False
    hidden['hidden'] = 0
    check('placement: a section a person hid is not placed',
          'dashboard-section-tenants' in [i['resourceRefId'] for i in jq(program, hidden)], False)
    folded = copy.deepcopy(default)
    folded['sections'][3]['collapsed'] = True
    check('placement: a folded one is the folded copy',
          [i['resourceRefId'] for i in jq(program, folded) if 'tenants' in i['resourceRefId']], ['dashboard-section-tenants-collapsed'])
    # A layout saved before the section existed has no entry for it: the layout RESTAction gives it its default place.
    layout = named(DASH, 'RESTAction', 'dashboard-layout')['spec']['filter']
    saved = {'username': 'u', 'layoutCm': {'metadata': {'name': 'x'}, 'data': {'layout.json': json.dumps({'version': 1, 'sections': [
        {'id': i, 'visible': True, 'order': n, 'collapsed': False} for n, i in enumerate(('guide', 'welcome', 'stats', 'health', 'capacity', 'needs', 'recent'))]})}}}
    got = jq('def sha256: "0123456789abcdef"; ' + layout, saved)['sections']
    ids = [s['id'] for s in got]
    # A saved layout numbers its sections by position, so the new one ties with the one that held its default index, and a
    # tie goes to the section the person saved (the layout RESTAction's rule for every new section): it lands after Capacity.
    check('placement: a layout saved before the section existed shows it, on, between Health and Needs you',
          (ids.index('health') < ids.index('tenants') < ids.index('needs'), [s['visible'] for s in got if s['id'] == 'tenants']), (True, [True]))
    # Where personalization is not enabled, the inbox body places the same Collapse after the Health card.
    body = named(DASH, 'Flex', 'dashboard-inbox-body')['spec']
    program = query(next(e for e in body['widgetDataTemplate'] if e['forPath'] == 'items')['expression'])
    inbox_out = {'sources': [{'key': 'compositions', 'inView': True, 'failed': False, 'items': 0}], 'health': {'tiles': []}, 'capacity': None, 'facets': [{'show': False}], 'chips': [],
                 'alerts': {}, 'agents': {}, 'incidents': {}, 'reviews': {}}
    placed = [i['resourceRefId'] for i in jq(program, inbox_out)]
    check('placement: where personalization is not enabled the inbox body places it right after the Health card',
          placed[placed.index('dashboard-health') + 1:placed.index('dashboard-health') + 2], ['dashboard-tenants'])


@case('admin sees the card')
def _():
    out = tenants(GOOD_NS, GOOD_COMPS)
    check('admin: reads the Namespaces and the quotas', READS, ['namespaces', 'quotas'])
    check('admin: shown, with rows', (out['admin'], out['show'], out['state']), (True, True, 'rows'))
    for name in ('dashboard-section-tenants', 'dashboard-section-tenants-collapsed', 'dashboard-tenants'):
        panels = section_panels(out, name)
        check(f'admin: {name} holds one panel', [(p['key'], p['label'], p['resourceRefId']) for p in panels], [('tenants' if name == 'dashboard-tenants' else 'tenants', 'Tenants', 'dashboard-tenants-body')])
        check(f'admin: {name} says how many tenants', panels[0].get('extra'), '2 tenants · quota now, not over time')
    check('admin: the body is the table and its footnote', body_ids(out), ['dashboard-tenants-table', 'dashboard-tenants-footnote'])
    check('admin: the section menu is only in a person\'s layout',
          ['extraRefId' in p for p in section_panels(out, 'dashboard-section-tenants')] + ['extraRefId' in p for p in section_panels(out, 'dashboard-tenants')], [True, False])


@case('not an admin')
def _():
    check('a FAILED access stage does not fail the RESTAction: it continues on error and keeps its error under adminError',
          (STAGES['admin'].get('continueOnError'), STAGES['admin'].get('errorKey')), (True, 'adminError'))
    for label, kwargs in (('the check says no', {'admin': False}), ('the check has no answer', {'admin': None}), ('the check answers an empty list', {'admin': 'empty'}), ('the check FAILED (an errorKey entry, no result)', {'admin': None, 'errors': {'adminError': [{'message': 'evaluation failed'}]}})):
        out = tenants(GOOD_NS, GOOD_COMPS, quotas=[quota('tenant-acme', {'pods': '10'}, {'pods': '1'})], **kwargs)
        check(f'{label}: nothing but the refusal is returned', out, {'admin': False, 'show': False, 'state': 'hidden', 'error': '', 'total': 0, 'more': 0, 'moreRoute': '', 'summary': '', 'rows': []})
        text = json.dumps(out)
        check(f'{label}: no tenant name or count is in the answer', [w for w in ('acme', 'globex', 'tenant-') if w in text], [])
        check(f'{label}: the Namespaces and the quotas are not read', READS, [])
        for name in ('dashboard-section-tenants', 'dashboard-section-tenants-collapsed', 'dashboard-tenants'):
            check(f'{label}: {name} draws nothing', section_panels(out, name), [])
        check(f'{label}: the body has nothing to place', body_ids(out), [])


@case('counts')
def _():
    ns = [ns_obj(f'tenant-{n}', 'true', n) for n in ('acme', 'globex')]
    every = [c for st in STATE_CONDITIONS for c in comps('tenant-acme', **{st: 2})] + comps('tenant-globex', healthy=1)
    out = tenants(ns, every)
    row = next(r for r in out['rows'] if r['name'] == 'acme')
    check('counts: OK is healthy, Warning pending, drift and degraded, Critical failed (ChildrenForbidden included), Unknown unknown, paused apart',
          (row['ok'], row['warning'], row['critical'], row['unknown'], row['paused']), (2, 6, 4, 2, 2))
    check('counts: one tenant\'s compositions are not another\'s', [r['ok'] for r in out['rows'] if r['name'] == 'globex'], [1])
    c = cells(out)
    acme = next(r for r in c if r['tenant']['stringValue'] == 'acme')
    check('counts: Warning above 0 is orange, Critical red, Unknown and Paused neutral, OK neutral',
          [(k, acme[k]['stringValue'], acme[k].get('color')) for k in ('ok', 'warning', 'critical', 'unknown', 'paused')],
          [('ok', '2', None), ('warning', '6', 'orange'), ('critical', '4', 'red'), ('unknown', '2', None), ('paused', '2', None)])
    globex = next(r for r in c if r['tenant']['stringValue'] == 'globex')
    check('counts: a zero is quiet (faint), never red or orange', [(k, globex[k].get('color')) for k in ('warning', 'critical', 'unknown', 'paused')], [(k, 'faint') for k in ('warning', 'critical', 'unknown', 'paused')])


@case('same states as the Health card')
def _():
    inbox = named(DASH, 'RESTAction', 'dashboard-inbox')['spec']['filter']
    tiles = re.findall(r'\{ key: "(\w+)", title: "\w+", icon: "[\w-]+", classes: \[([^\]]*)\]', inbox.replace('\n', ' '))
    check('health: the inbox still defines four states', [t[0] for t in tiles], ['ok', 'warning', 'critical', 'unknown'])
    theirs = {}
    for key, classes in tiles:
        for state in re.findall(r'"(\w+)"', classes):
            theirs[state] = key
    # One composition per state, in one tenant: the tenant's counts must be the Health card's tiles.
    out = tenants([ns_obj('tenant-a', 'true', 'a')], [c for st in STATE_CONDITIONS if st not in ('paused', 'forbidden') for c in comps('tenant-a', **{st: 1})])  # ChildrenForbidden is failed: no state of its own on the card
    row = out['rows'][0]
    ours = {k: row[k] for k in ('ok', 'warning', 'critical', 'unknown')}
    want = {k: sum(1 for st, b in theirs.items() if b == k) for k in ours}
    check('health: the tenant\'s four counts are the Health card\'s tiles for the same compositions', ours, want)
    check('health: every state the Health card knows is one of ours (no state falls out of a count)', sorted(theirs), sorted(s for s in STATE_CONDITIONS if s not in ('paused', 'forbidden')))
    check('health: paused is in no tile of the Health card, and apart here', (row['paused'], 'paused' in theirs), (0, False))
    out = tenants([ns_obj('tenant-a', 'true', 'a')], comps('tenant-a', paused=3))
    check('health: three paused compositions are paused, and in no health count', [(out['rows'][0][k]) for k in ('paused', 'ok', 'warning', 'critical', 'unknown')], [3, 0, 0, 0, 0])


@case('tenant naming')
def _():
    ns = [ns_obj('tenant-a1', 'true', 'acme'), ns_obj('tenant-a2', 'true', 'acme'), ns_obj('tenant-bare', 'true'),
          ns_obj('plain-ns'), ns_obj('flag-false', '', 'ghost')]
    out = tenants(ns, comps('tenant-a1', healthy=2) + comps('tenant-a2', healthy=3, failed=1) + comps('tenant-bare', healthy=1) + comps('plain-ns', failed=9))
    check('naming: Namespaces with one tenant name are one tenant, summed; a Namespace with no name label is named by itself; unlabelled ones are not tenants',
          [(r['name'], r['namespaces'], r['ok'], r['critical']) for r in out['rows']],
          [('acme', ['tenant-a1', 'tenant-a2'], 5, 1), ('tenant-bare', ['tenant-bare'], 1, 0)])
    first = cells(out)[0]
    check('naming: the tenant cell carries its Namespaces beneath', (first['tenant']['stringValue'], first['tenant']['secondaryText']), ('acme', 'tenant-a1, tenant-a2'))


@case('sort')
def _():
    ns = [ns_obj(f'tenant-{n}', 'true', n) for n in ('delta', 'alpha', 'bravo', 'charlie', 'echo')]
    cs = (comps('tenant-delta', failed=1) + comps('tenant-alpha', failed=3) + comps('tenant-bravo', pending=2) + comps('tenant-charlie', pending=2)
          + comps('tenant-echo', healthy=9))
    out = tenants(ns, cs)
    check('sort: Critical (most first), then Warning (most first), then name', [r['name'] for r in out['rows']], ['alpha', 'delta', 'bravo', 'charlie', 'echo'])
    cs = comps('tenant-delta', failed=1, pending=1) + comps('tenant-alpha', failed=1, pending=3)
    check('sort: at equal Critical the one with more Warning is first', [r['name'] for r in tenants(ns[:2], cs)['rows']], ['alpha', 'delta'])


@case('cap')
def _():
    names = [f't{i:02d}' for i in range(12)]
    ns = [ns_obj(f'tenant-{n}', 'true', n) for n in names]
    cs = [c for n in names for c in comps(f'tenant-{n}', healthy=1)]
    out = tenants(ns, cs)
    check('cap: ten rows of twelve, and the count of the rest', (len(out['rows']), out['total'], out['more']), (10, 12, 2))
    check('cap: the table has ten rows', len(cells(out)), 10)
    check('cap: the body places the link to the rest between the table and the footnote', body_ids(out), ['dashboard-tenants-table', 'dashboard-tenants-more', 'dashboard-tenants-footnote'])
    more = resolved('dashboard-tenants-more', 'Button', out)
    rest = sorted(r for r in names if f't{names.index(r):02d}' not in [row['name'] for row in out['rows']])
    check('cap: the link says how many are left and goes to the dashboard scoped to their Namespaces, comma-joined',
          (more['label'], more['actions']['navigate'][0]['path'], more['type']),
          ('and 2 more tenants →', '/dashboard?projects=' + ','.join(f'tenant-{n}' for n in rest).replace(',', '%2C'), 'link'))
    check('cap: the summary counts all twelve', section_panels(out, 'dashboard-tenants')[0]['extra'], '12 tenants · quota now, not over time')
    out = tenants(ns[:10], cs[:10])
    check('cap: exactly ten is ten rows, no link, and no route to the rest', (len(out['rows']), out['more'], out['moreRoute'], body_ids(out)), (10, 0, '', ['dashboard-tenants-table', 'dashboard-tenants-footnote']))
    out = tenants(ns[:11], cs[:11])
    check('cap: eleven leaves one, singular', resolved('dashboard-tenants-more', 'Button', out)['label'], 'and 1 more tenant →')


@case('quota sum')
def _():
    ns = [ns_obj('tenant-a1', 'true', 'acme'), ns_obj('tenant-a2', 'true', 'acme'), ns_obj('tenant-b', 'true', 'bare')]
    qs = [quota('tenant-a1', {'requests.cpu': '4', 'requests.memory': '8Gi'}, {'requests.cpu': '2', 'requests.memory': '3Gi'}),
          quota('tenant-a2', {'requests.cpu': '4', 'requests.memory': '8Gi'}, {'requests.cpu': '1500m', 'requests.memory': '4Gi'}),
          quota('tenant-b', {'pods': '5'}, {'pods': '1'})]
    out = tenants(ns, comps('tenant-a1', healthy=1) + comps('tenant-b', healthy=1), qs)
    acme = next(r for r in out['rows'] if r['name'] == 'acme')
    check('quota sum: used and limit are summed over the tenant\'s Namespaces', (acme['cpu']['text'], acme['memory']['text']), ('3.5 of 8 cores', '7 of 16 GiB'))
    check('quota sum: no namespace past 90% is not flagged', (acme['cpu']['hi'], acme['memory']['hi']), (False, False))
    bare = next(r for r in out['rows'] if r['name'] == 'bare')
    check('quota sum: a tenant whose quotas limit neither says "No quota"', (bare['cpu']['text'], bare['memory']['text'], bare['cpu']['state']), ('No quota', 'No quota', 'none'))
    # The tightest quota of a Namespace is the one counted, never both.
    qs2 = [quota('tenant-a1', {'requests.cpu': '8'}, {'requests.cpu': '1'}, 'wide'), quota('tenant-a1', {'requests.cpu': '2'}, {'requests.cpu': '1'}, 'tight')]
    out = tenants(ns[:1], comps('tenant-a1', healthy=1), qs2)
    check('quota sum: the tightest quota of a Namespace stands for it', out['rows'][0]['cpu']['text'], '1 of 2 cores')
    out = tenants(ns[:1], comps('tenant-a1', healthy=1), [quota('tenant-a1', {'requests.cpu': '1', 'requests.memory': '16Gi'}, {'requests.cpu': '500m', 'requests.memory': '0'})])
    check('quota sum: a core is singular; none used is 0', (out['rows'][0]['cpu']['text'], out['rows'][0]['memory']['text']), ('0.5 of 1 core', '0 of 16 GiB'))
    out = tenants(ns[:1], comps('tenant-a1', healthy=1), [], errors={'quotasError': ERR403})
    check('quota sum: a failed quota read is said on the cell and the row stays',
          (len(out['rows']), out['rows'][0]['cpu']['text'], out['rows'][0]['memory']['state']), (1, 'Quota could not be read', 'unreadable'))


@case('quota flag')
def _():
    ns = [ns_obj('tenant-a1', 'true', 'acme'), ns_obj('tenant-a2', 'true', 'acme'), ns_obj('tenant-z', 'true', 'zed')]
    qs = [quota('tenant-a1', {'requests.cpu': '4'}, {'requests.cpu': '3800m'}), quota('tenant-a2', {'requests.cpu': '40'}, {'requests.cpu': '1'}),
          quota('tenant-z', {'requests.cpu': '10', 'requests.memory': '10Gi'}, {'requests.cpu': '9', 'requests.memory': '9500Mi'})]
    out = tenants(ns, comps('tenant-a1', healthy=1), qs)
    acme = next(r for r in out['rows'] if r['name'] == 'acme')
    check('quota flag: ONE Namespace past 90% flags the tenant though the sum is at 11%', (acme['cpu']['hi'], acme['cpu']['text']), (True, '4.8 of 44 cores'))
    zed = next(r for r in out['rows'] if r['name'] == 'zed')
    check('quota flag: exactly 90% is not past it; 95% is', (zed['cpu']['hi'], zed['memory']['hi']), (False, True))
    c = {r['tenant']['stringValue']: r for r in cells(out)}
    check('quota flag: a quota cell is a meter, orange when flagged and neutral when not',
          [(c['acme']['cpu']['kind'], c['acme']['cpu'].get('color')), (c['zed']['cpu']['kind'], c['zed']['cpu'].get('color'))],
          [('meter', 'orange'), ('meter', None)])
    check('quota flag: the bar is filled to used/limit, summed (11%, 90%), the reading above it, the tooltip saying why it is orange',
          [(c[t]['cpu']['stringValue'], c[t]['cpu']['label'], c[t]['cpu']['tooltip']) for t in ('acme', 'zed')],
          [('11', '4.8 of 44 cores', '11% of the limit; one of its Namespaces has passed 90%'), ('90', '9 of 10 cores', '90% of the limit')])
    out = tenants(ns[:1], comps('tenant-a1', healthy=1), [quota('tenant-a1', {'requests.cpu': '1'}, {'requests.cpu': '3'})])
    check('quota flag: a bar never fills past 100%', cells(out)[0]['cpu']['stringValue'], '100')
    out = tenants(ns[:1], comps('tenant-a1', healthy=1), [])
    check('quota flag: no quota is muted text, not an empty bar', (cells(out)[0]['cpu']['kind'], cells(out)[0]['cpu']['stringValue'], cells(out)[0]['cpu'].get('color')), ('jsonSchemaType', 'No quota', 'faint'))


@case('empty')
def _():
    out = tenants([ns_obj('krateo-system'), ns_obj('plain')], comps('plain', healthy=2))
    check('empty: shown to an admin, as none', (out['admin'], out['state'], out['rows'], out['total']), (True, 'empty', [], 0))
    check('empty: the body is the one sentence', body_ids(out), ['dashboard-tenants-note'])
    note = resolved('dashboard-tenants-note', 'Paragraph', out)
    check('empty: it names the label and says how a Namespace joins', (note['text'], note['type']),
          ('No tenants yet. No Namespace is labelled krateo.io/tenant. A Namespace joins this list when onboarding labels it.', 'secondary'))


@case('unreadable')
def _():
    out = tenants([], [], errors={'namespacesError': ERR403})
    check('unreadable: said, with its reason', (out['admin'], out['state'], out['error'], out['rows']), (True, 'unreadable', 'forbidden (HTTP 403)', []))
    check('unreadable: the body is the one sentence, as a warning, never "No tenants yet"', body_ids(out), ['dashboard-tenants-note'])
    note = resolved('dashboard-tenants-note', 'Paragraph', out)
    check('unreadable: its wording', (note['text'], note['type']), ('The tenants could not be read: forbidden (HTTP 403).', 'warning'))
    out = tenants(GOOD_NS, GOOD_COMPS, errors={'allCompositionsError': ERR403})
    check('unreadable: compositions that could not be read are not counted as zero', (out['state'], out['rows']), ('unreadable', []))


@case('click')
def _():
    ns = [ns_obj('tenant-a1', 'true', 'acme'), ns_obj('tenant-a2', 'true', 'acme'), ns_obj('tenant-g', 'true', 'globex')]
    out = tenants(ns, comps('tenant-a1', healthy=1))
    table = resolved('dashboard-tenants-table', 'Table', out)
    check('click: the Table navigates by the row\'s route cell, used as built', table['rowNavigateTo'], '{route}')
    check('click: a tenant\'s route is the dashboard scoped to its Namespaces, comma-joined', {r['tenant']['stringValue']: r['route']['stringValue'] for r in cells(out)},
          {'acme': '/dashboard?projects=tenant-a1%2Ctenant-a2', 'globex': '/dashboard?projects=tenant-g'})
    check('click: the Table marks the selected row by its `selected` cell', table['rowSelectedKey'], 'selected')
    check('click: the columns, in the order of the mockup', [c['valueKey'] for c in table['columns']], ['tenant', 'ok', 'warning', 'critical', 'unknown', 'paused', 'cpu', 'memory'])


def strict(schema):
    """The apiserver's strict field validation: an object schema with properties admits nothing else."""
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


@case('selected')
def _():
    ns = [ns_obj('tenant-a1', 'true', 'acme'), ns_obj('tenant-a2', 'true', 'acme'), ns_obj('tenant-g', 'true', 'globex')]
    cs = comps('tenant-a1', healthy=1)

    def marks(projects):
        return {r['tenant']['stringValue']: r['selected']['stringValue'] for r in cells(tenants(ns, cs, projects=projects))}
    check('selected: nothing picked, nothing selected', marks(None), {'acme': 'false', 'globex': 'false'})
    check('selected: the picker at one tenant\'s Namespace selects it, and only it', marks('tenant-g'), {'acme': 'false', 'globex': 'true'})
    check('selected: a tenant with two Namespaces is selected by both, in any order', (marks('tenant-a1,tenant-a2'), marks('tenant-a2,tenant-a1')),
          ({'acme': 'true', 'globex': 'false'}, {'acme': 'true', 'globex': 'false'}))
    check('selected: a part of a tenant\'s Namespaces, or more than a tenant\'s, selects none', (marks('tenant-a1'), marks('tenant-g,tenant-a1')),
          ({'acme': 'false', 'globex': 'false'}, {'acme': 'false', 'globex': 'false'}))
    check('selected: all Namespaces is no selection', marks(''), {'acme': 'false', 'globex': 'false'})


def crd_case(crds_dir):
    import glob
    import jsonschema
    crds = {}
    for path in glob.glob(os.path.join(crds_dir, '**', '*.yaml'), recursive=True):
        with open(path, encoding='utf-8') as fh:
            for doc in yaml.safe_load_all(fh):
                if isinstance(doc, dict) and doc.get('kind') == 'CustomResourceDefinition':
                    crds[doc['spec']['names']['kind']] = doc
    counted = [0]

    def validate(label, doc):
        counted[0] += 1
        crd = crds.get(doc['kind'])
        if crd is None:
            failures.append(f'{label}: no CRD for kind {doc["kind"]} in {crds_dir}')
            return
        served = [v for v in crd['spec']['versions'] if v['name'] == doc['apiVersion'].split('/')[1]]
        schema = strict(copy.deepcopy(served[0]['schema']['openAPIV3Schema']))
        schema.setdefault('properties', {}).update({'metadata': {'type': 'object'}, 'apiVersion': {'type': 'string'}, 'kind': {'type': 'string'}})
        for err in sorted(jsonschema.Draft7Validator(schema).iter_errors(doc), key=lambda e: list(e.path)):
            failures.append(f'{label}: {"/".join(map(str, err.path))}: {err.message[:200]}')

    mine = [d for d in DASH if d.get('apiVersion', '').startswith('widgets.templates.krateo.io') and d['metadata']['name'].startswith('dashboard-tenants')
            or (d.get('kind') == 'Collapse' and d['metadata']['name'].startswith('dashboard-section-tenants'))]
    ns = [ns_obj(f'tenant-{n}', 'true', n) for n in ('a', 'b')]
    outs = {'rows': tenants(ns, comps('tenant-a', healthy=1, failed=1), [quota('tenant-a', {'requests.cpu': '4'}, {'requests.cpu': '4'})]),
            'empty': tenants([], []), 'unreadable': tenants([], [], errors={'namespacesError': ERR403}),
            'not an admin': tenants(ns, [], admin=False)}
    for d in mine:
        validate(f'authored {d["kind"]} {d["metadata"]["name"]}', d)
        for label, out in outs.items():
            doc = copy.deepcopy(d)
            doc['spec']['widgetData'] = resolved(d['metadata']['name'], d['kind'], out)
            validate(f'resolved[{label}] {d["kind"]} {d["metadata"]["name"]}', doc)
    return counted[0]


def run_cases(crds=None):
    failures.clear()
    run('render the chart', load)
    if failures:
        return {'render the chart': failures[:]}
    by_case = {}
    for label, fn in CASES.items():
        before = len(failures)
        run(label, fn)
        by_case[label] = failures[before:]
    if crds:
        before = len(failures)
        run('widgets against the CRDs', lambda: print(f'{crd_case(crds)} widget(s) validated against the CRDs'))
        by_case['crds'] = failures[before:]
    return by_case


def controls():
    base = run_cases()
    broken = {k: v for k, v in base.items() if v}
    if broken:
        for k, v in broken.items():
            for line in v:
                print(f'FAIL  [unmutated] {k}: {line}')
        return 1
    bad = []
    for name, _f, _o, _n, expect in MUTATIONS:
        env = dict(os.environ, TENANTS_MUTATION=name)
        proc = subprocess.run([sys.executable, __file__, '--json'], env=env, capture_output=True, text=True, check=False)
        try:
            got = json.loads(proc.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            bad.append(f'{name}: the mutated run produced no result: {proc.stderr.strip()[:300] or proc.stdout.strip()[:300]}')
            continue
        failed = sorted(k for k, v in got.items() if v)
        missing = [e for e in expect if e not in failed]
        extra = [k for k in failed if k not in expect]
        status = 'ok' if not missing and not extra else 'BAD'
        print(f'  control {status}: "{name}" -> fails {failed}')
        if missing:
            bad.append(f'{name}: the guarding case(s) {missing} still PASS with the rule broken')
        if extra:
            bad.append(f'{name}: broke {extra}, which do not guard it (the control is not isolated)')
    for line in bad:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if bad else "ok"}: dashboard tenants controls ({len(MUTATIONS)} rule(s) broken one at a time, {len(bad)} problem(s))')
    return 1 if bad else 0


parser = argparse.ArgumentParser()
parser.add_argument('--crds')
parser.add_argument('--controls', action='store_true')
parser.add_argument('--json', action='store_true')
args = parser.parse_args()

if args.controls:
    raise SystemExit(controls())
result = run_cases(args.crds)
if args.json:
    print(json.dumps(result))
    raise SystemExit(0)
for k, v in result.items():
    for line in v:
        print(f'FAIL  {line}')
crd_note = ', CRDs not checked (no --crds)' if not args.crds else ''
print(f'{"FAILED" if any(result.values()) else "ok"}: dashboard tenants ({sum(len(v) for v in result.values())} failure(s) in {len(result)} case(s){crd_note}, JQ={JQ})')
raise SystemExit(1 if any(result.values()) else 0)
