#!/usr/bin/env python3
"""The Dashboard's Tenants card (approved mockup C6, admins only), over the chart's OWN jq.

WHAT IT GUARDS.
  - WHO SEES IT. A permission, not a group: the `admin` access stage's `.admin[0].allowed` (snowplow#1730; the one stage and gate
    are portal.adminAccess*, _admin-access.tpl). Anything but an explicit true (false, an unanswered or absent
    check) is "not an admin": the RESTAction answers `{ admin: false }` and nothing else (no tenant name, no
    count, no quota), the Namespace and quota reads are NOT made (their iterators yield nothing), and the
    section and the inbox body's placement draw nothing, so a caller who is not an admin has today's dashboard.
    The fixtures set `.admin[0].allowed`, as the stage's answer; the chart needs the snowplow that has the stage kind.
  - WHAT A TENANT IS. A Namespace labelled krateo.io/tenant, named by its annotation krateo.io/display-name, else its krateo.io/tenant-user label (the
    namespace's own name where that is missing); Namespaces with one name are ONE tenant; unlabelled
    Namespaces are not tenants.
  - THE COUNTS are the Health card's states (Ready, Not ready, Drifting, Paused, and Creating, Degraded, Unknown
    while a tenant has some), one count each, from the same composition state; the tile definitions in dashboard-inbox
    and the counts here are held to the same mapping.
  - ORDER AND CAP. Not ready (most first), then Drifting, then Degraded, then name; ten rows, then a link "and N more tenants" to the dashboard scoped to those tenants.
  - QUOTA is the tightest ResourceQuota per resource in each Namespace of the tenant, SUMMED; it is flagged
    (orange) when ANY ONE Namespace has passed 90% of its limit (exactly 90% is not past it); no quota is
    said, a failed read is said on the cell and the rows stay.
  - THE STATES. Empty (no tenant-labelled Namespace) is one sentence; unreadable is one sentence with the
    reason, never "no tenants".
  - THE CLICK. A row's route is /dashboard?projects=<its namespaces, comma-joined>, the Namespace picker's
    own scoping; the Table navigates by that cell.
  - PLACEMENT. The section `tenants` is placed by the page root full width right under the stat cards (hideable in
    Customize, default on, also where personalization is not enabled); its Flex places the titled card, whose header
    says the summary, only for an admin.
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
        name: allCompositions
        iterator: '[ {{ include "portal.adminAccessGate" . }} | {admin: true} ]\'''',
     '''name: namespaces
      dependsOn:
        name: allCompositions
        iterator: '[ {admin: true} ]\'''', ['not an admin']),
    ('quotas read for everyone', 'restaction.dashboard-tenants.yaml',
     '''name: quotas
      dependsOn:
        name: allCompositions
        iterator: '[ {{ include "portal.adminAccessGate" . }} | {admin: true} ]\'''',
     '''name: quotas
      dependsOn:
        name: allCompositions
        iterator: '[ {admin: true} ]\'''', ['not an admin']),
    ('anything but false is admin', '_admin-access.tpl',
     'def isAdmin: ((((.admin // [])[0] // {}).allowed // false) == true);', 'def isAdmin: ((((.admin // [])[0] // {}).allowed // true) == true);', ['not an admin']),
    ('section drawn for everyone', 'card.dashboard-tenants.yaml',
     "expression: '${ (.show // false) != true }'", "expression: '${ false }'", ['not an admin']),
    ('paused counted as Drifting', 'restaction.dashboard-tenants.yaml', 'paused: "paused", pending:', 'paused: "drifting", pending:', ['counts', 'same states as the Health card']),
    ('Unknown counted as Ready', 'restaction.dashboard-tenants.yaml', 'unknown: "unknown"}[.]', 'unknown: "ready"}[.]', ['counts', 'same states as the Health card', 'click']),
    ('Creating counted as Ready', 'restaction.dashboard-tenants.yaml', 'pending: "creating"', 'pending: "ready"', ['counts', 'same states as the Health card', 'click']),
    ('sorted by name only', 'restaction.dashboard-tenants.yaml', 'sort_by(-.notReady, -.drifting, -.degraded, .name)', 'sort_by(.name)', ['sort']),
    ('no cap', 'restaction.dashboard-tenants.yaml', 'def cap: 10;', 'def cap: 1000;', ['cap']),
    ('quota is the largest, not the sum', 'restaction.dashboard-tenants.yaml', '([ $per[].hard ] | add) as $hard', '([ $per[].hard ] | max) as $hard', ['quota sum', 'quota flag']),
    ('flag on the sum, not any one namespace', 'restaction.dashboard-tenants.yaml',
     'hi: any($per[]; .used != null and .hard > 0 and (.used / .hard) > 0.9),', 'hi: ($hard > 0 and $used != null and ($used / $hard) > 0.9),', ['quota flag']),
    ('flag at exactly 90%', 'restaction.dashboard-tenants.yaml', '(.used / .hard) > 0.9)', '(.used / .hard) >= 0.9)', ['quota flag']),
    ('an unreadable tenant list reads as none', 'restaction.dashboard-tenants.yaml',
     'if $nsErr != "" or $cErr != "" or $nsList == null then', 'if false then', ['unreadable']),
    ('tenant-user label ignored', 'restaction.dashboard-tenants.yaml',
     'tenant: ((.metadata.labels // {})["krateo.io/tenant-user"] // "")', 'tenant: ""', ['tenant naming', 'counts', 'sort', 'quota sum', 'quota flag', 'click', 'cap', 'selected', 'tenant label', 'display name']),
    ('display name ignored', 'restaction.dashboard-tenants.yaml', 'shown: ({{ include "tenancy.displayAnnotation" . }})', 'shown: ""', ['display name', 'tenant naming']),
    ('unlabelled namespaces are tenants', 'restaction.dashboard-tenants.yaml',
     'select({{ include "tenancy.labelSelect" (dict "ctx" . "default" "krateo.io/tenant=true") }}) | ', '', ['tenant naming', 'empty', 'admin sees the card', 'tenant label']),
    ('the tenant label is ignored (always krateo.io/tenant=true)', 'restaction.dashboard-tenants.yaml',
     'select({{ include "tenancy.labelSelect" (dict "ctx" . "default" "krateo.io/tenant=true") }}) | ', 'select(((.metadata.labels // {})["krateo.io/tenant"] // "") != "") | ', ['tenant label']),
    ('the section is under the main row, not under the stat cards', 'flex.dashboard-flex.yaml',
     '{ resourceRefId: "dashboard-controls" }, { resourceRefId: "dashboard-main" } ] + (if $v.tenants and ((.isAdmin // false) or ((.available // false) | not)) then [ { resourceRefId: "dashboard-tenants-card" } ] else [] end) + [ { resourceRefId: "dashboard-footer" }',
     '{ resourceRefId: "dashboard-controls" } ] + (if $v.tenants and ((.isAdmin // false) or ((.available // false) | not)) then [ { resourceRefId: "dashboard-tenants-card" } ] else [] end) + [ { resourceRefId: "dashboard-main" }, { resourceRefId: "dashboard-footer" }', ['placement']),
    ('no visible link on a row', 'card.dashboard-tenants.yaml', '      inline: true\n', '', ['click']),
    ('the count columns lose their minimum width', 'card.dashboard-tenants.yaml', '. + { minWidth: (if .valueKey == "unknown" then 112 else 84 end), stackBelow: 520 }', '. + { }', ['click']),
    ('full is not red', 'card.dashboard-tenants.yaml', 'if $c.full then { color: "red" } elif', 'if false then { color: "red" } elif', ['quota flag']),
    ('no quota reads as zero used', 'restaction.dashboard-tenants.yaml', 'elif ($per | length) == 0 then {state: "none"', 'elif ($per | length) == 0 then {state: "zero"', ['quota sum', 'quota flag', 'click']),
    ('a zero quota is a used one', 'restaction.dashboard-tenants.yaml', '(if $used == 0 then "zero" else "used" end)', '"used"', ['quota sum']),
    ('the quota widths removed', 'card.dashboard-tenants.yaml', '"app.dashboard.tenants.column-cpu", width: 130 }', '"app.dashboard.tenants.column-cpu" }', ['click']),
    ('the chip repeats the name', 'card.dashboard-tenants.yaml', '(.namespaces | length) == 1 and .namespaces[0] == .name', 'false', ['tenant naming']),
    ('the namespace is no chip', 'card.dashboard-tenants.yaml', 'secondaryVariant: "chip" }', 'secondaryVariant: "line" }', ['tenant naming']),
    ('drifting is a plain number', 'card.dashboard-tenants.yaml', 'pill("drifting"; .drifting; "orange")', 'num("drifting"; .drifting; "orange")', ['counts']),
    ('Creating, Degraded and Unknown are always drawn', 'card.dashboard-tenants.yaml', '.valueKey == "paused" or some(.valueKey)', 'true', ['click']),
    ('a row is never selected', 'restaction.dashboard-tenants.yaml', 'selected: (($picked | length) > 0 and $picked == ($nss | sort)),', 'selected: false,', ['selected', 'tenant label']),
    ('a part of a tenant selects it', 'restaction.dashboard-tenants.yaml', '$picked == ($nss | sort)),', '($picked | length) > 0 and all($picked[]; . as $p | $nss | index($p) != null)),', ['selected']),
    ('the link goes to the first ten, not the rest', 'restaction.dashboard-tenants.yaml', '$all[cap:][].namespaces[]', '$all[0:cap][].namespaces[]', ['cap']),
    ('the bar fills past 100', 'restaction.dashboard-tenants.yaml', '[ ($used / $hard * 100 | round), 100 ] | min', '$used / $hard * 100 | round', ['quota flag']),
    ('route is not the picker scoping', 'restaction.dashboard-tenants.yaml', 'route: ("/dashboard?projects=" + ($nss', 'route: ("/dashboard?namespace=" + ($nss', ['click', 'tenant label']),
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


def render(chart, sets=()):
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
        proc = subprocess.run(['helm', 'template', 'd', copy_dir, '--namespace', NS] + [a for kv in sets for a in ('--set', kv)], capture_output=True, text=True, check=False)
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
BUCKET = {'healthy': 'ready', 'pending': 'creating', 'drift': 'drifting', 'degraded': 'degraded', 'failed': 'notReady',
          'forbidden': 'notReady', 'unknown': 'unknown', 'paused': 'paused'}


def comp(name, ns, state):
    conds, wh = STATE_CONDITIONS[state]
    status = {'conditions': conds}
    if wh is not None:
        status['workloadHealthy'] = wh
    return {'apiVersion': 'composition.krateo.io/v1', 'kind': 'Demo',
            'metadata': {'name': name, 'namespace': ns, 'uid': f'uid-{ns}-{name}', 'creationTimestamp': '2026-11-01T00:00:00Z'},
            'status': status}


def ns_obj(name, tenant=None, user=None, shown=None):
    labels = {}
    if tenant is not None:
        labels['krateo.io/tenant'] = tenant
    if user is not None:
        labels['krateo.io/tenant-user'] = user
    meta = {'name': name, 'labels': labels}
    if shown is not None:
        meta['annotations'] = {'krateo.io/display-name': shown}
    return {'metadata': meta}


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


def load(sets=()):
    DASH[:] = render('dashboard-page', sets)
    RA.clear()
    RA.update(named(DASH, 'RESTAction', 'dashboard-tenants')['spec'])
    STAGES.clear()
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
    """What the card holds: the table and the rest are the card's own items (there is no body Flex)."""
    return [i['resourceRefId'] for i in resolved('dashboard-tenants-card', 'Card', out)['items']]


def placed_card(out):
    """The card, when it is drawn: the card says for itself (`hidden`) whether it is, from the answer it reads."""
    return [] if resolved('dashboard-tenants-card', 'Card', out).get('hidden', False) else ['dashboard-tenants-card']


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
    ids = ('guide', 'stats', 'tenants', 'health', 'capacity', 'recent')
    default = {'available': True, 'hidden': 0, 'isAdmin': True, 'pinned': [], 'sections': [{'id': i, 'visible': True} for i in ids]}
    for label, layout in (('a person\'s layout', default), ('personalization not enabled', {'available': False})):
        items = [i['resourceRefId'] for i in jq(program, layout)]
        at = items.index('dashboard-main') if 'dashboard-main' in items else -1
        check(f'placement, {label}: Tenants is right under the main row (the list comes first), full width', items[at + 1:at + 2], ['dashboard-tenants-card'])
    hidden = copy.deepcopy(default)
    hidden['sections'][2]['visible'] = False
    check('placement: a section a person hid is not placed',
          'dashboard-tenants-card' in [i['resourceRefId'] for i in jq(program, hidden)], False)
    # A layout saved before the section existed has no entry for it: the layout RESTAction shows it.
    layout = named(DASH, 'RESTAction', 'dashboard-layout')['spec']['filter']
    saved = {'username': 'u', 'layoutCm': {'metadata': {'name': 'x'}, 'data': {'layout.json': json.dumps({'version': 1, 'sections': [
        {'id': i, 'visible': True, 'order': n} for n, i in enumerate(('guide', 'stats', 'health', 'capacity', 'recent'))]})}}}
    got = jq('def sha256: "0123456789abcdef"; ' + layout, saved)['sections']
    check('placement: a layout saved before the section existed shows it, in its place',
          ([s['id'] for s in got], [s['visible'] for s in got if s['id'] == 'tenants']), (list(ids), [True]))


@case('admin sees the card')
def _():
    out = tenants(GOOD_NS, GOOD_COMPS)
    check('admin: reads the Namespaces and the quotas', READS, ['namespaces', 'quotas'])
    check('admin: shown, with rows', (out['admin'], out['show'], out['state']), (True, True, 'rows'))
    check('admin: the card is drawn', placed_card(out), ['dashboard-tenants-card'])
    card = resolved('dashboard-tenants-card', 'Card', out)
    check('admin: the card is titled', (card['title'], [i['resourceRefId'] for i in card['items']]), ('Tenants', ['dashboard-tenants-table']))
    check('admin: the summary is a catalog message and the count is its parameter (a keyed field is never computed, so the literal beside it is the fallback)',
          (card['extraKey'], card['extraParams'], card['extra']), ('app.dashboard.tenants.summary', {'count': 2}, 'Tenants'))
    check('admin: the card holds the table alone: the footnote is no paragraph under it, and no Flex between the card and the table', (body_ids(out), [d['metadata']['name'] for d in DASH if d.get('kind') == 'Flex' and d['metadata']['name'].startswith('dashboard-tenants')]), (['dashboard-tenants-table'], []))
    check('admin: the footnote is the card\'s tooltip, a catalog message, with its English fallback beginning as it did',
          (card['tooltipKey'], card['tooltip'].startswith('Sorted by Not ready, then Drifting.')), ('app.dashboard.tenants.footnote-states', True))
    check('admin: no footnote Paragraph is left in the chart', [d['metadata']['name'] for d in DASH if d.get('kind') == 'Paragraph' and 'footnote' in d['metadata']['name']], [])
    empty = resolved('dashboard-tenants-card', 'Card', tenants([ns_obj('plain')], []))
    check('admin: with no tenants the summary says 0', empty['extraParams'], {'count': 0})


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
        check(f'{label}: the card is hidden, so nothing is drawn', placed_card(out), [])
        check(f'{label}: the body has nothing to place', body_ids(out), [])


@case('counts')
def _():
    ns = [ns_obj(f'tenant-{n}', 'true', n) for n in ('acme', 'globex')]
    every = [c for st in STATE_CONDITIONS for c in comps('tenant-acme', **{st: 2})] + comps('tenant-globex', healthy=1)
    out = tenants(ns, every)
    row = next(r for r in out['rows'] if r['name'] == 'acme')
    KEYS = ('ready', 'notReady', 'drifting', 'creating', 'degraded', 'unknown', 'paused')
    check('counts: Ready is healthy, Not ready failed (ChildrenForbidden included), Drifting drift, Creating pending, Degraded degraded, Unknown unknown, Paused paused',
          tuple(row[k] for k in KEYS), (2, 4, 2, 2, 2, 2, 2))
    check('counts: every composition is in exactly one count, so a tenant\'s counts add up to its compositions', sum(row[k] for k in KEYS), 2 * len(STATE_CONDITIONS))
    check('counts: one tenant\'s compositions are not another\'s', [r['ready'] for r in out['rows'] if r['name'] == 'globex'], [1])
    c = cells(out)
    acme = next(r for r in c if r['tenant']['stringValue'] == 'acme')
    check('counts: Not ready above 0 is a red tag, Drifting and Degraded orange tags, Ready, Creating, Unknown and Paused plain numbers',
          [(k, acme[k]['kind'], acme[k]['stringValue'], acme[k].get('color')) for k in KEYS],
          [('ready', 'jsonSchemaType', '2', None), ('notReady', 'tag', '4', 'red'), ('drifting', 'tag', '2', 'orange'), ('creating', 'jsonSchemaType', '2', None),
           ('degraded', 'tag', '2', 'orange'), ('unknown', 'jsonSchemaType', '2', None), ('paused', 'jsonSchemaType', '2', None)])
    globex = next(r for r in c if r['tenant']['stringValue'] == 'globex')
    zeros = KEYS[1:]
    check('counts: a zero is quiet (a plain faint 0), never a tag, red or orange', [(k, globex[k]['kind'], globex[k].get('color')) for k in zeros], [(k, 'jsonSchemaType', 'faint') for k in zeros])


@case('same states as the Health card')
def _():
    inbox = named(DASH, 'RESTAction', 'dashboard-inbox')['spec']['filter']
    # The Health card's tiles (restaction.dashboard-inbox): key -> the composition classes it counts. The table has one count per tile, under the same
    # word, so the two cards never disagree.
    flat = inbox.replace('\n', ' ')
    tiles = re.findall(r'\{ key: "([\w-]+)", title: "\w+(?: \w+)?", titleKey: "[\w.-]+", icon: "[\w-]+", classes: \[([^\]]*)\]', flat)
    check('health: the inbox defines the canvas legend and the three optional states', [t[0] for t in tiles], ['ready', 'not-ready', 'drifting', 'paused', 'creating', 'degraded', 'unknown'])
    KEY_OF = {'not-ready': 'notReady'}
    theirs = {}
    for key, classes in tiles:
        for state in re.findall(r'"(\w+)"', classes):
            theirs[state] = KEY_OF.get(key, key)
    # One composition per state, in one tenant: the tenant's counts must be the Health card's tiles.
    out = tenants([ns_obj('tenant-a', 'true', 'a')], [c for st in STATE_CONDITIONS if st != 'forbidden' for c in comps('tenant-a', **{st: 1})])  # ChildrenForbidden is failed: no state of its own on the card
    row = out['rows'][0]
    keys = ('ready', 'notReady', 'drifting', 'creating', 'degraded', 'unknown', 'paused')
    ours = {k: row[k] for k in keys}
    want = {k: sum(1 for st, b in theirs.items() if b == k) for k in keys}
    check('health: the tenant\'s counts are the Health card\'s tiles for the same compositions', ours, want)
    check('health: every state the Health card knows is one of ours, none falls out of a count', sorted(theirs), sorted(s for s in STATE_CONDITIONS if s != 'forbidden'))
    out = tenants([ns_obj('tenant-a', 'true', 'a')], comps('tenant-a', paused=3))
    check('health: three paused compositions are paused, and in no other count', [(out['rows'][0][k]) for k in keys], [0, 0, 0, 0, 0, 0, 3])


@case('tenant naming')
def _():
    ns = [ns_obj('tenant-a1', 'true', 'acme'), ns_obj('tenant-a2', 'true', 'acme'), ns_obj('tenant-bare', 'true'),
          ns_obj('plain-ns'), ns_obj('flag-false', '', 'ghost')]
    out = tenants(ns, comps('tenant-a1', healthy=2) + comps('tenant-a2', healthy=3, failed=1) + comps('tenant-bare', healthy=1) + comps('plain-ns', failed=9))
    check('naming: Namespaces with one tenant name are one tenant, summed; a Namespace with no name label is named by itself; unlabelled ones are not tenants',
          [(r['name'], r['namespaces'], r['ready'], r['notReady']) for r in out['rows']],
          [('acme', ['tenant-a1', 'tenant-a2'], 5, 1), ('tenant-bare', ['tenant-bare'], 1, 0)])
    first = cells(out)[0]
    check('naming: the tenant cell is the name with its first Namespace as a chip beside it, +N for the rest, the full list on hover',
          (first['tenant']['stringValue'], first['tenant']['secondaryText'], first['tenant']['secondaryVariant'], first['tenant']['tooltip']), ('acme', 'tenant-a1 +1', 'chip', 'tenant-a1, tenant-a2'))
    single = cells(out)[1]
    check('naming: a tenant whose only Namespace has the same name has no chip (the name is not said twice), and no +N and no tooltip',
          ('secondaryText' in single['tenant'], 'secondaryVariant' in single['tenant'], 'tooltip' in single['tenant']), (False, False, False))
    shown = tenants([ns_obj('team-x', 'true', None, 'Acme Payments')], comps('team-x', healthy=1))
    cell = cells(shown)[0]['tenant']
    check('naming: a tenant with a display name and one Namespace has that Namespace as the chip alone, with no +N and no tooltip',
          (cell['stringValue'], cell['secondaryText'], cell['secondaryVariant'], 'tooltip' in cell), ('Acme Payments', 'team-x', 'chip', False))
    four = tenants([ns_obj('team-a', 'true', None, 'Acme Payments'), ns_obj('team-b', 'true', 'bob'), ns_obj('team-c', 'true'), ns_obj('team-d', 'true', None, 'N' * 95)],
                   comps('team-a', healthy=1) + comps('team-b', healthy=1) + comps('team-c', healthy=1) + comps('team-d', healthy=1))
    check('naming: display name, owner label, neither and a very long name: the chip is on exactly the ones whose name is not the Namespace',
          {c['tenant']['stringValue']: c['tenant'].get('secondaryText') for c in cells(four)},
          {'Acme Payments': 'team-a', 'bob': 'team-b', 'team-c': None, 'N' * 95: 'team-d'})


@case('sort')
def _():
    ns = [ns_obj(f'tenant-{n}', 'true', n) for n in ('delta', 'alpha', 'bravo', 'charlie', 'echo')]
    cs = (comps('tenant-delta', failed=1) + comps('tenant-alpha', failed=3) + comps('tenant-bravo', drift=2) + comps('tenant-charlie', drift=2)
          + comps('tenant-echo', healthy=9))
    out = tenants(ns, cs)
    check('sort: Not ready (most first), then Drifting (most first), then name', [r['name'] for r in out['rows']], ['alpha', 'delta', 'bravo', 'charlie', 'echo'])
    cs = comps('tenant-delta', failed=1, drift=1) + comps('tenant-alpha', failed=1, drift=3)
    check('sort: at equal Not ready the one with more Drifting is first', [r['name'] for r in tenants(ns[:2], cs)['rows']], ['alpha', 'delta'])


@case('cap')
def _():
    names = [f't{i:02d}' for i in range(12)]
    ns = [ns_obj(f'tenant-{n}', 'true', n) for n in names]
    cs = [c for n in names for c in comps(f'tenant-{n}', healthy=1)]
    out = tenants(ns, cs)
    check('cap: ten rows of twelve, and the count of the rest', (len(out['rows']), out['total'], out['more']), (10, 12, 2))
    check('cap: the table has ten rows', len(cells(out)), 10)
    check('cap: the body places the link to the rest after the table', body_ids(out), ['dashboard-tenants-table', 'dashboard-tenants-more'])
    more = resolved('dashboard-tenants-more', 'Button', out)
    rest = sorted(r for r in names if f't{names.index(r):02d}' not in [row['name'] for row in out['rows']])
    check('cap: the link says how many are left and goes to the dashboard scoped to their Namespaces, comma-joined',
          (more['label'], more['actions']['navigate'][0]['path'], more['type']),
          ('and more tenants →', '/dashboard?projects=' + ','.join(f'tenant-{n}' for n in rest).replace(',', '%2C'), 'link'))
    check('cap: the link\'s words are a catalog message with the count (the literal beside it is the fallback)', (more['labelKey'], more['labelParams'], more['label']), ('app.dashboard.tenants.more', {'count': 2}, 'and more tenants →'))
    check('cap: the summary counts all twelve', resolved('dashboard-tenants-card', 'Card', out)['extraParams'], {'count': 12})
    out = tenants(ns[:10], cs[:10])
    check('cap: exactly ten is ten rows, no link, and no route to the rest', (len(out['rows']), out['more'], out['moreRoute'], body_ids(out)), (10, 0, '', ['dashboard-tenants-table']))
    out = tenants(ns[:11], cs[:11])
    check('cap: eleven leaves one', resolved('dashboard-tenants-more', 'Button', out)['labelParams'], {'count': 1})


@case('display name')
def _():
    # The name is the menu's: the annotation, else the owner label, else the namespace. A tenant with several namespaces takes it from the first
    # namespace by name that carries the annotation; `nameTarget` is that namespace (a rename writes there), else the first by name.
    ns = [ns_obj('t-b', 'true', 'acme', shown='Acme Corp'), ns_obj('t-a', 'true', 'acme'), ns_obj('t-c', 'true', 'acme', shown='Acme Old'),
          ns_obj('solo', 'true', 'globex'), ns_obj('bare', 'true')]
    out = tenants(ns, comps('t-a', healthy=1))
    rows = {r['nameTarget']: (r['name'], r['namespaces']) for r in out['rows']}
    check('display name: the annotation first, from the first namespace by name that carries it',
          rows['t-b'], ('Acme Corp', ['t-a', 't-b', 't-c']))
    check('display name: without the annotation, the owner label; without that, the namespace',
          (rows['solo'][0], rows['bare'][0]), ('globex', 'bare'))
    check('display name: nameTarget is the first namespace by name when none carries the annotation', sorted(rows), ['bare', 'solo', 't-b'])
    out = tenants([ns_obj('t-z', 'true', 'acme'), ns_obj('t-y', 'true', 'acme')], [])
    check('display name: a tenant none of whose namespaces is annotated is written to the first by name', [(r['name'], r['nameTarget']) for r in out['rows']], [('acme', 't-y')])


@case('quota sum')
def _():
    ns = [ns_obj('tenant-a1', 'true', 'acme'), ns_obj('tenant-a2', 'true', 'acme'), ns_obj('tenant-b', 'true', 'bare')]
    qs = [quota('tenant-a1', {'requests.cpu': '4', 'requests.memory': '8Gi'}, {'requests.cpu': '2', 'requests.memory': '3Gi'}),
          quota('tenant-a2', {'requests.cpu': '4', 'requests.memory': '8Gi'}, {'requests.cpu': '1500m', 'requests.memory': '4Gi'}),
          quota('tenant-b', {'pods': '5'}, {'pods': '1'})]
    out = tenants(ns, comps('tenant-a1', healthy=1) + comps('tenant-b', healthy=1), qs)
    acme = next(r for r in out['rows'] if r['name'] == 'acme')
    check('quota sum: used and limit are summed over the tenant\'s Namespaces, as numbers (cores, bytes)',
          (acme['cpu']['used'], acme['cpu']['hard'], acme['memory']['used'], acme['memory']['hard']), (3.5, 8, 7 * 1024 ** 3, 16 * 1024 ** 3))
    check('quota sum: the reading is words-free, in the unit the column header names (cores, GiB)', (acme['cpu']['reading'], acme['memory']['reading']), ('3.5 / 8', '7 / 16'))
    check('quota sum: the reading also reaches the widget as a catalog message with numbers (cores in millicores, GiB in tenths), so the decimal mark follows the language',
          [(acme[k]['readingKey'], acme[k]['readingParams']) for k in ('cpu', 'memory')],
          [('app.dashboard.tenants.quota-cores', {'hard': 8000, 'used': 3500}), ('app.dashboard.tenants.quota-gib', {'hard': 160, 'used': 70})])
    check('quota sum: no namespace past 90% is neither high nor full', (acme['cpu']['hi'], acme['cpu']['full'], acme['memory']['hi'], acme['memory']['full']), (False, False, False, False))
    bare = next(r for r in out['rows'] if r['name'] == 'bare')
    check('quota sum: a tenant whose quotas limit neither is `none`, with no reading and no numbers',
          (bare['cpu']['state'], bare['cpu']['reading'], bare['cpu']['used'], bare['cpu']['hard'], bare['memory']['state']), ('none', '', None, None, 'none'))
    # The tightest quota of a Namespace is the one counted, never both.
    qs2 = [quota('tenant-a1', {'requests.cpu': '8'}, {'requests.cpu': '1'}, 'wide'), quota('tenant-a1', {'requests.cpu': '2'}, {'requests.cpu': '1'}, 'tight')]
    out = tenants(ns[:1], comps('tenant-a1', healthy=1), qs2)
    check('quota sum: the tightest quota of a Namespace stands for it', out['rows'][0]['cpu']['reading'], '1 / 2')
    out = tenants(ns[:1], comps('tenant-a1', healthy=1), [quota('tenant-a1', {'requests.cpu': '1', 'requests.memory': '16Gi'}, {'requests.cpu': '500m', 'requests.memory': '0'})])
    row = out['rows'][0]
    check('quota sum: a quota with something used is `used`, one with nothing used is `zero` and reads 0 / 16', (row['cpu']['state'], row['cpu']['reading'], row['memory']['state'], row['memory']['reading']), ('used', '0.5 / 1', 'zero', '0 / 16'))
    out = tenants(ns[:1], comps('tenant-a1', healthy=1), [], errors={'quotasError': ERR403})
    check('quota sum: a failed quota read is `unreadable` on both cells and the row stays',
          (len(out['rows']), out['rows'][0]['cpu']['state'], out['rows'][0]['memory']['state']), (1, 'unreadable', 'unreadable'))
    # THE BRAGHETTOS CASE (demo, 12-12): no quota on CPU, a memory quota with nothing used. They are two different things and
    # read as two: a dash, and 0 / 16 with an empty bar. Never a blank beside a bare "0".
    out = tenants([ns_obj('tenant-braghettos', 'true', 'braghettos')], [], [quota('tenant-braghettos', {'requests.memory': '16Gi'}, {'requests.memory': '0'})])
    row = out['rows'][0]
    check('quota sum (braghettos): CPU has no quota, Memory has one with nothing used', (row['cpu']['state'], row['memory']['state'], row['memory']['used'], row['memory']['reading']), ('none', 'zero', 0, '0 / 16'))
    c = cells(out)[0]
    check('quota sum (braghettos): CPU is a quiet dash, Memory an empty meter reading 0 / 16 (the same words as every quota)',
          [(c['cpu']['kind'], c['cpu']['stringValue'], c['cpu'].get('color')), (c['memory']['kind'], c['memory']['stringValue'], c['memory']['label'], c['memory'].get('color'))],
          [('jsonSchemaType', '—', 'faint'), ('meter', '0', '0 / 16', None)])


@case('quota flag')
def _():
    ns = [ns_obj('tenant-a1', 'true', 'acme'), ns_obj('tenant-a2', 'true', 'acme'), ns_obj('tenant-z', 'true', 'zed')]
    qs = [quota('tenant-a1', {'requests.cpu': '4'}, {'requests.cpu': '3800m'}), quota('tenant-a2', {'requests.cpu': '40'}, {'requests.cpu': '1'}),
          quota('tenant-z', {'requests.cpu': '10', 'requests.memory': '10Gi'}, {'requests.cpu': '9', 'requests.memory': '9500Mi'})]
    out = tenants(ns, comps('tenant-a1', healthy=1), qs)
    acme = next(r for r in out['rows'] if r['name'] == 'acme')
    check('quota flag: ONE Namespace past 90% flags the tenant though the sum is at 11%', (acme['cpu']['hi'], acme['cpu']['reading']), (True, '4.8 / 44'))
    zed = next(r for r in out['rows'] if r['name'] == 'zed')
    check('quota flag: exactly 90% is not past it; 95% is', (zed['cpu']['hi'], zed['memory']['hi']), (False, True))
    c = {r['tenant']['stringValue']: r for r in cells(out)}
    check('quota flag: a quota cell is a meter, orange when flagged and neutral when not',
          [(c['acme']['cpu']['kind'], c['acme']['cpu'].get('color')), (c['zed']['cpu']['kind'], c['zed']['cpu'].get('color'))],
          [('meter', 'orange'), ('meter', None)])
    check('quota flag: the bar is filled to used/limit, summed (11%, 90%), the reading above it with no words, the tooltip the percent alone',
          [(c[t]['cpu']['stringValue'], c[t]['cpu']['label'], c[t]['cpu']['tooltip']) for t in ('acme', 'zed')],
          [('11', '4.8 / 44', '11%'), ('90', '9 / 10', '90%')])
    check('quota flag: the meter carries the reading by key and params beside the literal',
          [(c['acme']['cpu']['labelKey'], c['acme']['cpu']['labelParams']) for _ in (0,)], [('app.dashboard.tenants.quota-cores', {'hard': 44000, 'used': 4800})])
    # FULL: a namespace at its limit is red, ahead of orange, and a roomy namespace beside it does not hide it.
    qs = [quota('tenant-a1', {'requests.cpu': '4'}, {'requests.cpu': '4'}), quota('tenant-a2', {'requests.cpu': '40'}, {'requests.cpu': '1'}), quota('tenant-z', {'requests.cpu': '1'}, {'requests.cpu': '3'})]
    out = tenants(ns, comps('tenant-a1', healthy=1), qs)
    acme = next(r for r in out['rows'] if r['name'] == 'acme')
    zed = next(r for r in out['rows'] if r['name'] == 'zed')
    check('quota flag: a Namespace at its limit makes the tenant full (and high), though the sum is at 11%; over the limit is full', (acme['cpu']['full'], acme['cpu']['hi'], zed['cpu']['full']), (True, True, True))
    c = {r['tenant']['stringValue']: r for r in cells(out)}
    check('quota flag: full is red, not orange, and the bar never fills past 100%', [(c['acme']['cpu'].get('color'), c['zed']['cpu'].get('color'), c['zed']['cpu']['stringValue'])], [('red', 'red', '100')])
    out = tenants(ns[:1], comps('tenant-a1', healthy=1), [])
    check('quota flag: no quota is a quiet dash, not an empty bar and not words', (cells(out)[0]['cpu']['kind'], cells(out)[0]['cpu']['stringValue'], cells(out)[0]['cpu'].get('color')), ('jsonSchemaType', '—', 'faint'))
    out = tenants(ns[:1], comps('tenant-a1', healthy=1), [], errors={'quotasError': ERR403})
    cell = cells(out)[0]['cpu']
    check('quota flag: an unreadable quota says so, as a catalog message with its English fallback', (cell['stringValue'], cell['stringValueKey']), ('Quota could not be read', 'app.dashboard.tenants.quota-unreadable'))


@case('empty')
def _():
    out = tenants([ns_obj('krateo-system'), ns_obj('plain')], comps('plain', healthy=2))
    check('empty: shown to an admin, as none', (out['admin'], out['state'], out['rows'], out['total']), (True, 'empty', [], 0))
    check('empty: the body is the one sentence', body_ids(out), ['dashboard-tenants-note'])
    note = resolved('dashboard-tenants-note', 'Paragraph', out)
    check('empty: it names the label and says how a Namespace joins', (note['text'], note['type']),
          ('No tenants yet. No Namespace is labelled krateo.io/tenant=true. A Namespace joins this list when onboarding labels it.', 'secondary'))


def ns_labelled(name, labels):
    return {'metadata': {'name': name, 'labels': dict(labels)}}


@case('tenant label')
def _():
    """`tenancy.label` is the label that marks a Namespace as a tenant's: a key alone, or key=value; unset it is krateo.io/tenant=true (exactly "true", as in the sidebar and Expose).
    The same Namespaces and compositions, three settings (and the default), each must pick its own tenants, count their compositions,
    mark the picked one, and name the label in the empty sentence."""
    nss = [ns_labelled('t1', {'krateo.io/tenant': 'true', 'krateo.io/tenant-user': 'acme'}),
           ns_labelled('e1', {'app.kubernetes.io/name': 'team-environment'}),
           ns_labelled('e2', {'app.kubernetes.io/name': 'team-environment'}),
           ns_labelled('o1', {'app.kubernetes.io/name': 'other'}),
           ns_labelled('y1', {'krateo.io/tenant': 'yes'}),
           ns_labelled('plain', {})]
    cs = comps('t1', healthy=1) + comps('e1', healthy=2, failed=1) + comps('e2', healthy=1) + comps('o1', healthy=4)

    def rows(sets, projects=None):
        load(sets)
        out = tenants(nss, cs, [], projects=projects)
        return out, sorted((r['name'], r['ready'], r['notReady']) for r in out['rows'])
    try:
        check('label: unset, only krateo.io/tenant=true, named by their tenant-user label (a namespace labelled "yes" is not one)', rows(())[1], [('acme', 1, 0)])
        check('label: the same as set explicitly', rows(('tenancy.label=krateo.io/tenant=true',))[1], [('acme', 1, 0)])
        check('label: a key alone, any value', rows(('tenancy.label=krateo.io/tenant',))[1], [('acme', 1, 0), ('y1', 0, 0)])
        out, got = rows(('tenancy.label=app.kubernetes.io/name=team-environment',))
        check('label: key=value, only the namespaces whose label equals it, named by their own name, with their compositions', got, [('e1', 2, 1), ('e2', 1, 0)])
        out, got = rows(('tenancy.label=app.kubernetes.io/name=team-environment',), projects='e1')
        check('label: key=value, the picked tenant is marked selected', [(r['name'], r['selected']) for r in out['rows']], [('e1', True), ('e2', False)])
        check('label: key=value, a row routes the dashboard to its namespace', sorted(r['route'] for r in out['rows']), ['/dashboard?projects=e1', '/dashboard?projects=e2'])
        check('label: a key alone, any value', rows(('tenancy.label=app.kubernetes.io/name',))[1], [('e1', 2, 1), ('e2', 1, 0), ('o1', 4, 0)])
        out, got = rows(('tenancy.label=example.com/nothing-has-this',))
        note = resolved('dashboard-tenants-note', 'Paragraph', out)
        check('label: no namespace carries it, the sentence names the configured label', (out['state'], note['text']),
              ('empty', 'No tenants yet. No Namespace is labelled example.com/nothing-has-this. A Namespace joins this list when onboarding labels it.'))
        try:
            load(('tenancy.label=not a label',))
            failures.append('label: a value that is no label key or key=value must fail the render')
        except RuntimeError:
            pass
    finally:
        load()


@case('unreadable')
def _():
    out = tenants([], [], errors={'namespacesError': ERR403})
    check('unreadable: said, with its reason', (out['admin'], out['state'], out['error'], out['rows']), (True, 'unreadable', 'forbidden (HTTP 403)', []))
    check('unreadable: the body is the one sentence, as a warning, never "No tenants yet"', body_ids(out), ['dashboard-tenants-note'])
    note = resolved('dashboard-tenants-note', 'Paragraph', out)
    check('unreadable: its sentence is the catalog key with the reason as its argument, as a warning',
          (note['textKey'], note['textParams']['error'], note['type']), ('app.dashboard.tenants.unreadable', 'forbidden (HTTP 403)', 'warning'))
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
    check('click: each row also carries a visible link (an inline row action) to the same route', ([(r['actionId'], r.get('inline')) for r in table['rowActions']], table['actions']['navigate']),
          ([('open-tenant', True)], [{'id': 'open-tenant', 'type': 'navigate', 'pathValueKey': 'route'}]))
    check('click: a column in which every tenant has 0 is not drawn (Tenant, Ready, Not ready, Drifting and Paused stay), and with no quota anywhere neither are CPU and Memory', [c['valueKey'] for c in table['columns']], ['tenant', 'ready', 'notReady', 'drifting', 'paused'])
    check('click: every count column that is drawn leaves the table on a phone (stackBelow), so the tenant\'s name is not cut', [c.get('stackBelow') for c in table['columns'] if c['valueKey'] not in ('tenant', 'cpu', 'memory')], [520] * len([c for c in table['columns'] if c['valueKey'] not in ('tenant', 'cpu', 'memory')]))
    check('click: every count column that is drawn has a minimum width, so its title is not cut (Unknown has more: its Italian title, Sconosciuta, is the longest single word)', [(c['valueKey'], c.get('minWidth')) for c in table['columns'] if c['valueKey'] not in ('tenant', 'cpu', 'memory')], [(c['valueKey'], 112 if c['valueKey'] == 'unknown' else 84) for c in table['columns'] if c['valueKey'] not in ('tenant', 'cpu', 'memory')])
    qout = tenants(ns, comps('tenant-a1', healthy=1, failed=1, drift=1, unknown=1, paused=1), [quota('tenant-a1', {'requests.cpu': '1', 'requests.memory': '16Gi'}, {'requests.cpu': '500m', 'requests.memory': '0'})])
    table = resolved('dashboard-tenants-table', 'Table', qout)
    check('click: the columns, in the order of the mockup, with the quota columns once a tenant has a reading', [c['valueKey'] for c in table['columns']], ['tenant', 'ready', 'notReady', 'drifting', 'unknown', 'paused', 'cpu', 'memory'])
    sout = tenants(ns, comps('tenant-a1', healthy=1, pending=1, degraded=1))
    check('click: Creating and Degraded are drawn once a tenant has some, after Drifting and before Paused', [c['valueKey'] for c in resolved('dashboard-tenants-table', 'Table', sout)['columns']], ['tenant', 'ready', 'notReady', 'drifting', 'creating', 'degraded', 'paused'])
    cols = {c['valueKey']: c for c in table['columns']}
    check('columns: the Tenant column has a minimum of 160 and no fixed width, so its name wraps beside the buttons at a phone and is not cut', (cols['tenant'].get('minWidth'), 'width' in cols['tenant']), (160, False))
    check('columns: CPU and Memory have a width of their own, so the Tenant column cannot squeeze their readings', (cols['cpu'].get('width'), cols['memory'].get('width')), (130, 130))
    check('columns: the unit is in the header, the readings carry none', (cols['cpu']['title'], cols['memory']['title']), ('CPU (cores)', 'Memory (GiB)'))
    mout = tenants([ns_obj('tenant-b', 'true', 'braghettos')], [], [quota('tenant-b', {'requests.memory': '16Gi'}, {'requests.memory': '0'})])
    check('only the quota column that has a reading is drawn (after the counts that are not all 0)', [c['valueKey'] for c in resolved('dashboard-tenants-table', 'Table', mout)['columns']][-1:], ['memory'])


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

    mine = [d for d in DASH if d.get('apiVersion', '').startswith('widgets.templates.krateo.io') and d['metadata']['name'].startswith('dashboard-tenants')]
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
