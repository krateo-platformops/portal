#!/usr/bin/env python3
"""The Dashboard "needs you" inbox (root-pages UX, build plan §3.1), over the chart's OWN jq.

WHAT IT GUARDS.
  - A source is in the inbox only when the caller may open its page (the gate stages). A source
    whose page is not theirs is ABSENT everywhere: no strip tile, no card, no facet value, no
    "fine" clause, nothing in the Agentiko prompt. A userAccessFilter read returns [] to a caller
    without the grant, so without the gate "nothing waiting" would be a claim nobody checked.
  - A feature that is NOT INSTALLED (its list read is answered 404 by the apiserver, which snowplow
    keeps as Status.code on the errorKey entry) is absent like a source whose page is not the
    caller's: no tile, no card, no facet value, no clause. A tenant Platform has no agentgateway or
    platform-review CRDs, so it shows no "Agent gateway gaps: not checked" and no review card. Only a
    404 on EVERY entry counts; a 403, a 5xx, a bare string, or a 404 mixed with a failure is a failed
    read and says so, as below.
  - A gated-in source whose read FAILS (refused, broken) is never quiet: its tile is
    a muted "—" captioned "could not be read", it gets a "… could not be read" card carrying the
    error, it adds nothing to the calm line, and the prompt asks about it first.
  - An agent gateway that could not be checked (no route or no Allow policy visible) is said, as a
    tile and a card, never as "all registered" (portal.agentsGateway).
  - Not Ready leaves out Ready=Unknown/ZeroEvidence; a paused composition is paused, not not Ready.
  - A paused composition needs no one (decided 2026-11-25): it is never in Open issues, the strip, the
    facet's count or the prompt's list, and never counted Ready; the calm line names it apart. A
    composition's class is portal.compositionStateDefs' state, and what needs someone is its
    compositionNeedsAttention (copied byte-identical from helm/portal); a composition still being created is
    not one of them, so every count on the page is the Compositions list's Not ready.
    (This carries over test-dashboard-assessable.py's rule, which the removed stat cards held.)
  - ?source= drives the strip, the cards, the calm line and the prompt; the facet counts stay over
    the other filters; the facet is hidden with fewer than two sources (decision Q2); the chips
    remove themselves and keep ?projects.
  - The cap: a card lists at most three names, then "and N more"; Recent changes reads fifty,
    draws six as cards (Summary) or all fifty as a table (?changes=table, Full list), and
    "See all N →" to /audit on the same 7 days when the week holds more than is drawn.
  - Open issues is drawn as every overview page's list: state chips (?state=), "Summary | Full list"
    (?view=table), cards or a table, and a donut by source; every route keeps the page's params.
  - All quiet: with nothing waiting there is no "Open issues", and the calm line opens "All quiet:".
  - The copies other charts own are byte-identical: _agents-gateway.tpl (portal-agents) and
    _audit.tpl (audit-page).
  - Recent changes asks ClickHouse for the latest five changes of 7 days, narrowed to the caller's
    namespaces (none for a cluster-wide reader), as snowplow's OWN path renderer dials it
    (snowplow-path.py: needs git and go), decoded once.
  - Capacity in use (mockup C6, "One tenant chosen"): only with ?projects naming exactly one
    namespace, that namespace's ResourceQuotas as "<used> of <limit>" rows in human units (the
    tightest limit per resource across quotas, a resource no quota limits left out, quantities
    read by snowplow's own `quantity` jq module, every suffix checked), one sentence for no quota or a failed read (its reason, never the body),
    and the fixed "Use over time" sentence. Zero or several namespaces: no card.
  - With --crds DIR, every widget, as authored and as resolved in every case, validates against the
    frontend CRDs, closed the way the apiserver's strict field validation is.

HOW. The chart is rendered with helm. jq runs with snowplow's built-in modules on its search path
(-L, from the snowplow the installer pins, via snowplow-path.py; SNOWPLOW_SRC=<checkout> skips the
clone), so dashboard-inbox's `include "quantity";` loads the module the cluster runs. Raw objects go through each stage's OWN filter (as snowplow
runs it), then the RESTAction's filter, then each widget's widgetDataTemplate, and Listy/Collapse
rows are resolved the way the frontend's itemTemplate.ts does, so the checks read what a person
sees. JQ=<gojq> runs the same on snowplow's engine. Each case is run on its own, so the control on
main's templates reports every case it breaks rather than stopping at the first.

Usage: test-dashboard-inbox.py [--crds DIR]
"""
import argparse
import copy
import glob
import importlib.util
import json
import os
import re
import subprocess
import tempfile
import urllib.parse
from datetime import datetime, timedelta, timezone

import yaml


# A namespace as the access stage hands it on: its name and its creation time; a namespace with no creation time is left out (see
# audit.access).
NS_CREATED = '2026-12-22T10:00:00Z'
NS_SINCE = 1797933595  # NS_CREATED minus 5 seconds


def nsl(names, created=NS_CREATED):
    return [{'name': n, 'created': created} for n in names]

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
_ts = importlib.util.spec_from_file_location('timeswitch', os.path.join(os.path.dirname(os.path.abspath(__file__)), '_timeswitch.py'))
timeswitch = importlib.util.module_from_spec(_ts)
_ts.loader.exec_module(timeswitch)
NS = 'krateo-system'
FIXTURE = os.path.join(HERE, 'fixtures', 'dashboard-compositions-demo.json')
SHARED = [('_agents-gateway.tpl', 'portal-agents'), ('_audit.tpl', 'audit-page')]
GATES = ['Incidents', 'Alerts', 'Agents', 'Reviews', 'Compositions']
ALL_GATES = GATES + ['Clusters']
# The browser's clock for what a person sees: FIXED, so a test reads the same result on any day (the RESTAction no
# longer reads `now`: it sends instants and the browser decides, frontend 1.8.176). CLOCK is what a case changes.
CLOCK = {'now': datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc), 'tz': 'UTC'}
TODAY = CLOCK['now'].strftime('%Y-%m-%d')

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def run(label, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - reported, counted, and the run goes on
        failures.append(f'{label}: {type(exc).__name__}: {str(exc).strip()[:400]}')


def render(chart, *sets):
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
        proc = subprocess.run(['helm', 'template', 'd', copy_dir, '--namespace', NS] + [a for kv in sets for a in ('--set', kv)],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template {chart} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    raise AssertionError(f'{kind}/{name} not in the rendered chart')


# snowplow's own path renderer and jq modules, from the snowplow the installer pins (snowplow-path.py).
_spec = importlib.util.spec_from_file_location('spath', os.path.join(HERE, 'snowplow-path.py'))
spath = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(spath)


def jq(program, data):
    """`program` over `data`, with snowplow's built-in modules on the search path, as its ModuleLoader
    has them: dashboard-inbox's filter starts `include "quantity";`."""
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-L', spath.jq_modules(), '-f', path], input=json.dumps(data),
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()[:300]}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def query(text):
    """plumbing jqutil.MaybeQuery: the jq between `${` and its matching `}`, or None for a literal."""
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


# --- the frontend's row resolution (ui/src/widgets/List/itemTemplate.ts) ---------------------------
def resolve_path(item, path):
    for key in path.split('.'):
        item = item.get(key) if isinstance(item, dict) else None
    return item


def interpolate(template, item):
    if not template:
        return ''

    def one(match):
        for path in match.group(1).split('|'):
            value = resolve_path(item, path.strip())
            if value is not None and value != '':
                if isinstance(value, bool):
                    return 'true' if value else 'false'
                return value if isinstance(value, str) else json.dumps(value)
        return ''
    return re.sub(r'\{([^}]+)\}', one, template)


def accent(spec, item):
    """The statistic/card colour, as resolveAccent does: through the map when there is one (no
    fallback); with no map (frontend >= 1.8.93) the value is the palette name itself, "" none."""
    if not spec:
        return None
    got = interpolate(spec.get('value'), item)
    if 'map' not in spec:
        return got or None
    return (spec.get('map') or {}).get(got, spec.get('default'))


def border(template, item, colour):
    """Whether a statistic tile's border is highlighted (frontend >= 1.8.93): `highlight` is a
    {dot.path} to a boolean and only true highlights; without it the border follows the colour."""
    if 'highlight' not in template:
        return colour is not None
    return interpolate(template['highlight'], item) == 'true'


def rows(template, data_source):
    out = []
    for item in data_source:
        row = {k: interpolate(template.get(k), item) for k in
               ('primaryText', 'secondaryText', 'subPrimaryText', 'subSecondaryText', 'description', 'cardCta', 'navigateTo')}
        row['color'] = accent(template.get('color'), item)
        row['highlight'] = border(template, item, row['color'])
        row['removable'] = item.get('removable') is True
        out.append(row)
    return out


# --- fixtures: raw objects as the apiserver returns them --------------------------------------------
def incident(name, state, alert, at, ns=None):
    return {'metadata': dict({'name': name, 'labels': {'observability.krateo.io/alert': alert}}, **({'namespace': ns} if ns else {})),
            'spec': {'triggeredAt': at}, 'status': {'state': state, 'rootCause': {'statement': 'x' * 400}}}


def alert(name, state, display='', description='', ns=None, evaluated=True, paused=False):
    # `evaluated`: HyperDX holds an alert for it (status.hyperdxAlertId); `paused`: krateo.io/paused. The Alerts page says Not evaluated and Paused for the others.
    md = dict({'name': name}, **({'namespace': ns} if ns else {}), **({'annotations': {'krateo.io/paused': 'true'}} if paused else {}))
    return {'metadata': md, 'spec': {'displayName': display, 'description': description}, 'status': dict({'state': state}, **({'hyperdxAlertId': 'hdx-' + name} if evaluated else {}))}


def proposal(name, phase=None, created='2026-11-01T10:00:00Z', decision=None):
    p = {'metadata': {'name': name, 'namespace': NS, 'creationTimestamp': created}, 'spec': {'title': name}, 'status': {}}
    if phase:
        p['status']['phase'] = phase
    if decision:
        p['spec']['decision'] = {'phase': decision}
    return p


def agent(name):
    return {'metadata': {'name': name, 'namespace': NS}, 'spec': {},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True'}, {'type': 'Accepted', 'status': 'True'}]}}


def server(name, accepted='True', reason='Accepted'):
    return {'metadata': {'name': name, 'namespace': NS},
            'status': {'conditions': [{'type': 'Accepted', 'status': accepted, 'reason': reason}]}}


def route(*hosts):
    return {'metadata': {'name': 'r', 'namespace': NS},
            'spec': {'rules': [{'matches': [{'headers': [{'name': 'X-Kagent-Host', 'value': h}]}]} for h in hosts]}}


def policy(*hosts):
    exprs = []
    for h in hosts:
        exprs.append(f"request.headers['x-kagent-host'] == '{h}' && request.path.endsWith('/.well-known/agent-card.json')")
        exprs.append(f"request.headers['x-kagent-host'] == '{h}'")
    return {'metadata': {'name': 'p', 'namespace': NS},
            'spec': {'traffic': {'authorization': {'action': 'Allow', 'policy': {'matchExpressions': exprs}}}}}


def definition(name, ready):
    return {'metadata': {'name': name, 'namespace': NS}, 'status': {'conditions': [{'type': 'Ready', 'status': ready}]}}


def unknown(name, reason, status='Unknown'):
    return {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'Synthetic',
            'metadata': {'name': name, 'namespace': NS, 'uid': f'uid-{name}', 'creationTimestamp': '2026-11-01T00:00:00Z'},
            'status': {'conditions': [{'type': 'Ready', 'status': status, 'reason': reason, 'message': ''},
                                      {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]}}


with open(FIXTURE, encoding='utf-8') as fh:
    COMPS_DEMO = json.load(fh)

AGENTS = [agent('autopilot'), agent('sre-agent'), agent('nightly-review-agent')]
BASE_RAW = {
    'incidents': {'items': [incident('i1', 'Open', 'probe', '2026-10-02T21:00:09Z'), incident('i2', 'Open', 'probe', '2026-11-01T00:00:00Z'),
                            incident('i3', 'Open', 'probe', '2026-11-02T00:00:00Z'), incident('i4', 'Open', 'latency', '2026-11-03T00:00:00Z'),
                            incident('i5', 'Open', 'latency', '2026-11-04T00:00:00Z'), incident('i6', 'Resolved', 'probe', '2026-09-01T00:00:00Z'),
                            incident('i7', 'Analyzing', 'disk', '2026-11-05T00:00:00Z')]},
    'alerts': {'items': [alert('probe', 'ALERT', 'Probe failing'), alert('latency', 'OK'), alert('disk', 'OK')]},
    'proposals': {'items': [proposal('p1'), proposal('p2', 'Proposed'), proposal('p3', 'Proposed', created=TODAY + 'T01:00:00Z'),
                            proposal('p4', 'PrOpen'), proposal('p5', 'Proposed'), proposal('p6', 'Merged'),
                            proposal('p7', 'Superseded'), proposal('p8', 'Refused'), proposal('p9', 'Proposed', decision='Rejected')]},
    'agents': {'items': AGENTS},
    'servers': {'items': [server('docs'), server('cujbench-evidence', 'False', 'ReconcileFailed')]},
    'routes': {'items': [route(f'autopilot.{NS}', f'sre-agent.{NS}')]},
    'policies': {'items': [policy(f'autopilot.{NS}', f'sre-agent.{NS}')]},
    'crds': {'items': []},
    'definitions': {'items': [definition('a', 'True'), definition('b', 'True'), definition('c', 'False')]},
    'allCompositions': {'items': COMPS_DEMO},
}
ERROR_KEYS = {'incidents': ['incidentsError'], 'alerts': ['alertsError'], 'agents': ['agentsError'],
              'reviews': ['proposalsError'], 'compositions': ['allCompositionsError']}
STAGE_OF = {'incidents': 'incidents', 'alerts': 'alerts', 'agents': 'agents', 'reviews': 'proposals',
            'compositions': 'allCompositions'}

# --- the chart ----------------------------------------------------------------------------------------
DASH = []
CLUSTERS = []
RA = {}
STAGES = {}


def load():
    DASH[:] = render('dashboard-page')
    CLUSTERS[:] = render('clusters-page')
    RA.update(named(DASH, 'RESTAction', 'dashboard-inbox')['spec'])
    STAGES.update({s['name']: s for s in RA['api']})


SKIPPED = []
ISSUED = []     # the stages the last inbox() resolve would have called (snowplow skips a stage whose iterator has no item)


def inbox(extras=None, gates=None, raw=None, errors=None):
    """One resolve, as snowplow runs it: each gate stage's filter over the page's root Flex (or its refusal), then each stage in
    order: a stage whose dependsOn.iterator has no item is NOT called (no value, no error); otherwise its own filter runs over raw."""
    raw = dict(BASE_RAW, **(raw or {}))
    d = dict(extras or {})
    ISSUED[:] = []
    SKIPPED[:] = []
    for g in ALL_GATES:
        if (gates or {}).get(g, True) is True:
            d['gate' + g] = jq(STAGES['gate' + g]['filter'], {'gate' + g: {'metadata': {'name': 'page-' + g.lower()}}})
        elif isinstance(gates[g], dict):      # the gate's read FAILED (not a refusal): its own error entry
            d['gate' + g + 'Error'] = [gates[g]]
        else:
            d['gate' + g + 'Error'] = [{'message': f'flexes.widgets.templates.krateo.io "page-{g.lower()}" is forbidden'}]
    for name, st in STAGES.items():
        if name.startswith('gate'):
            continue
        dep = st.get('dependsOn') or {}
        # Only the gate iterators are run here: the fixtures feed the compositions' stage without a discovered kind (crds is []).
        if dep.get('name', '').startswith('gate') and not jq(dep['iterator'], d):
            SKIPPED.append(name)
            continue
        if dep.get('name') in SKIPPED:       # iterates over a stage that was not called: its value is unset, so no item
            SKIPPED.append(name)
            continue
        ISSUED.append(name)
        if name not in raw or raw[name] is None:
            continue
        d[name] = jq(st['filter'], {name: raw[name]}) if st.get('filter') else raw[name]
    for key, value in (errors or {}).items():
        d[key] = value
    return jq(RA['filter'], d)


def resolved(name, kind, out):
    doc = named(DASH, kind, name)
    data = copy.deepcopy(doc['spec']['widgetData'])
    for entry in doc['spec'].get('widgetDataTemplate') or []:
        program = query(entry['expression'])
        data[entry['forPath']] = jq(program, out) if program else entry['expression']
    # The browser writes the time switches of what it was handed, on its own clock and in its own zone (WidgetRenderer).
    return timeswitch.resolve_tree(data, CLOCK['now'], CLOCK['tz'])


def slot(out):
    """The "Open issues" slot of the main column: the card (or the calm line) that is not `hidden` for this inbox answer, nothing when both are."""
    return [n for n in ('dashboard-needs-list', 'dashboard-needs-calm') if not resolved(n, 'Card', out).get('hidden', False)]


def page(out):
    """What /dashboard shows for one dashboard-inbox output."""
    def kids(name):
        return [i['resourceRefId'] for i in resolved(name, 'Flex', out)['items']]
    strip_w = resolved('dashboard-strip', 'Listy', out)
    count = ((out.get('needs') or {}).get('count') or 0)
    # What the page draws from this answer, top to bottom: the toolbar, the stat cards (a Listy with no
    # tile draws nothing), the side column's health and capacity, "Open issues" when it has an item, the calm line.
    body = ((['dashboard-strip'] if strip_w['dataSource'] else []) + kids('dashboard-controls')
            + [c for c in ('dashboard-health', 'dashboard-capacity') if not resolved(c, 'Card', out).get('hidden', False)]
            + (['dashboard-needs-list'] if count > 0 else []) + kids('dashboard-footer'))
    strip_rows = rows(strip_w['itemTemplate'], strip_w['dataSource'])
    strip = [(r['primaryText'], r['secondaryText'], r['subPrimaryText'], r['color']) for r in strip_rows]
    cards_w = resolved('dashboard-needs-cards', 'Listy', out)
    cards = rows(cards_w['itemTemplate'], cards_w['dataSource']) if count > 0 else []
    chips_w = resolved('dashboard-active-filters', 'Listy', out)
    ask = resolved('dashboard-ask-agentiko', 'Button', out)['actions']['navigate'][0]['path']
    href, _, q = ask.partition('?')
    params = dict(urllib.parse.parse_qsl(q))
    return {
        'body': body,
        'strip': strip,
        'strip_hl': [r['highlight'] for r in strip_rows],
        'strip_tpl': (strip_w['itemTemplate'].get('color'), strip_w['itemTemplate'].get('highlight')),
        'panel': {'count': count, 'status': out['needs']['status']} if count > 0 else None,
        'cards': cards,
        'titles': [c['primaryText'] for c in cards],
        'quiet': resolved('dashboard-quiet', 'Paragraph', out)['text'],
        'chips': [(r['primaryText'], r['navigateTo'], r['removable']) for r in rows(chips_w['itemTemplate'], chips_w['dataSource'])],
        'options': [(o['label'], o['value'], o['count']) for o in out['facets'][0]['values']],
        'ask': (href, params.get('ask', ''), {k: v for k, v in params.items() if k != 'ask'}),
    }


CASES = {}


def case(label):
    def wrap(fn):
        CASES[label] = fn
        return fn
    return wrap


# --- 0. the shared copies ---------------------------------------------------------------------------
@case('shared copies are byte-identical')
def _():
    for tpl, owner in SHARED:
        mine = os.path.join(REPO, 'helm', 'dashboard-page', 'templates', tpl)
        theirs = os.path.join(REPO, 'helm', owner, 'templates', tpl)
        check(f'dashboard-page carries {tpl}', os.path.exists(mine), True)
        if os.path.exists(mine) and os.path.exists(theirs):
            check(f'{tpl} is byte-for-byte {owner}\'s', open(mine, 'rb').read() == open(theirs, 'rb').read(), True)
    agents_list = named(render('portal-agents'), 'RESTAction', 'agents-list')['spec']['filter']
    check('portal-agents agents-list includes the same gateway defs', 'def agw_gap($host; $hosts; $exprs; $known):' in agents_list, True)


# --- 1. every source present ------------------------------------------------------------------------
@case('every source present')
def _():
    out = inbox()
    got = page(out)
    check('present: the body', got['body'], ['dashboard-strip', 'dashboard-health', 'dashboard-needs-list', 'dashboard-quiet'])
    # Health of compositions (the canvas's legend): Ready, Not ready, Drifting, Paused; Creating, Degraded and Unknown only while some composition is in them.
    health = out['health']
    states = {t['key']: (t['value'], t['color'], t['highlight']) for t in health['tiles']}
    check('health: the four states of the canvas come first, in its order', [t['key'] for t in health['tiles']][:4], ['ready', 'not-ready', 'drifting', 'paused'])
    check('health: every tile counts the data and together they add up to all', sum(int(v[0]) for v in states.values()), health['total'])
    check('health: Ready is every Ready one, and only those', states['ready'][0], str(out['compositions']['ready']))
    check('health: Paused is a tile of its own, as many as the data says (not apart in the header)', (int(states['paused'][0]) >= 1, health['summary']), (True, f"{health['total']} in all"))
    check('health: Ready and Paused are neutral; a zero alarm is neutral too',
          [(k, c, h) for k, (v, c, h) in states.items() if k in ('ready', 'paused', 'creating', 'unknown') or v == '0'],
          [(k, '', False) for k, (v, _c, _h) in states.items() if k in ('ready', 'paused', 'creating', 'unknown') or v == '0'])
    check('health: each state opens the list filtered to it, every scope',
          {t['key']: t['route'] for t in health['tiles']},
          {k: f'/compositions?scope=all&status={st}' for k, st in {'ready': 'healthy', 'not-ready': 'failed', 'drifting': 'drift', 'paused': 'paused', 'creating': 'pending', 'degraded': 'degraded', 'unknown': 'unknown'}.items() if k in states})
    check('health: the words are the list\'s own catalog messages (Ready, Not ready, Paused) and the one new word (Drifting)',
          {t['key']: t['titleKey'] for t in health['tiles'] if t['key'] in ('ready', 'not-ready', 'drifting', 'paused')},
          {'ready': 'app.compositions.rollout.ready', 'not-ready': 'app.compositions.rollout.not-ready', 'drifting': 'app.dashboard.health.title-drifting', 'paused': 'app.compositions.rollout.paused'})
    check('health: an optional tile (Creating, Degraded, Unknown) is drawn only above 0; the four of the canvas are drawn even at 0',
          [k for k, (v, _c, _h) in states.items() if k in ('creating', 'degraded', 'unknown') and v == '0'], [])
    tiles = resolved('dashboard-health-tiles', 'Listy', out)
    check('health: plain rows (title, the number at the right) with the data\'s colour and icon, and no detail line: no frame of their own inside the card',
          {k: tiles['itemTemplate'].get(k) for k in ('rowVariant', 'icon', 'primaryText', 'secondaryText', 'subPrimaryText')} | {'color': tiles['itemTemplate']['color']},
          {'rowVariant': None, 'icon': '{icon}', 'primaryText': '{title}', 'secondaryText': '{value}', 'subPrimaryText': None, 'color': {'value': '{color}'}})
    check('present: the strip, in the canvas order (incidents, alerts, agents, proposals, compositions, clusters), red only for a fault', got['strip'], [
        ('Open incidents', '5', 'from 2 alerts', 'red'),
        ('Alerts firing', '1', 'of 3', 'red'),
        ('Agent gateway gaps', '1', 'of 3 agents', 'red'),
        ('Waiting for a decision', '4', 'review proposals', None),
        ('Compositions not Ready', '0', 'of 82', None)])
    check('present: colour and border are the data\'s (portal.tileDefs)', got['strip_tpl'], ({'value': '{color}'}, '{highlight}'))
    check('present: only a fault above 0 is highlighted; a 0 and the proposals waiting are plain', got['strip_hl'],
          [True, True, True, False, False])
    check('present: Open issues counts its cards, a fault among them', got['panel'], {'count': 4, 'status': 'error'})
    check('present: each card opens its own page', [c['navigateTo'] for c in got['cards']],
          ['/incidents?status=open', '/alerts?status=alert', '/agents', '/reviews'])
    check('present: faults first, then work, in source order; the paused composition needs no one', got['titles'], [
        '5 open incidents', '1 alert firing', '1 agent not reachable through the gateway',
        '4 proposals waiting for a decision'])
    inc = got['cards'][0]
    check('present: the incidents card', (inc['secondaryText'], inc['subPrimaryText'], inc['description'], inc['subSecondaryText'], inc['cardCta'], inc['navigateTo'], inc['color']),
          ('Open', 'from 2 alerts · oldest opened {moment:2026-10-02T21:00:09Z}', '3 of them come from one alert, probe.', 'Incidents', 'Open 5 incidents', '/incidents?status=open', 'red'))
    agt = got['cards'][2]
    check('present: the agents card names the gap and the tool servers', (agt['subPrimaryText'], agt['description'], agt['navigateTo']),
          ('nightly-review-agent', 'Gateway: not routed · no Allow rule. Also 1 tool server not accepted.', '/agents'))
    rev = got['cards'][3]
    check('present: the review card is work, not a fault', (rev['subPrimaryText'], rev['description'], rev['color']),
          ('1 new today · 1 with a change request', '2 proposals decided so far.', None))
    check('present: the calm line lists what is fine, beside Open issues; paused apart, never Ready', got['quiet'],
          'The rest is fine: 2 alerts OK · 2 blueprints Ready · 2 of 3 agents registered at the gateway.')
    check('present: the source facet, largest first, counted in items', got['options'], [
        ('Incidents', 'incidents', 5), ('Platform review', 'reviews', 4), ('Agents', 'agents', 2),
        ('Alerts', 'alerts', 1)])
    check('present: no chips without a filter', got['chips'], [])
    href, prompt, params = got['ask']
    check('present: Ask Agentiko -> this page, no params', (href, params), ('/dashboard', {}))
    check('present: the prompt covers every source', prompt,
          'Brief me on what needs me on my platform: 5 open incidents from 2 alerts, 3 of them from probe; '
          '1 alert firing (Probe failing); 1 agent not reachable through the gateway (nightly-review-agent: not routed · no Allow rule), '
          '1 tool server not Accepted (cujbench-evidence); 4 review proposals waiting for a decision and 1 with a change request open; '
          'no composition needing attention (79 of 82 Ready). Tell me what to look at first and why, grounded in the evidence on those pages.')


# --- 1b. "new today" is the viewer's day, decided by the browser ---------------------------------------
@case('the inbox reads no clock: new today is counted in the browser')
def _():
    # 1. No jq `now` in any program of the chart's RESTAction (the lint's own scanner, so the two cannot disagree).
    lint = importlib.util.spec_from_file_location('lintjq', os.path.join(HERE, 'lint-jq-time.py'))
    mod = importlib.util.module_from_spec(lint)
    lint.loader.exec_module(mod)
    ra = named(DASH, 'RESTAction', 'dashboard-inbox')
    reads = [where for where, program in mod.programs(ra) if mod.scan(program)[1]]
    check('the RESTAction reads no jq `now`', reads, [])
    # 2. What it sends: the creation times of the proposals waiting for a decision, and no count.
    out = inbox()
    check('it sends when each waiting proposal was created, not how many are new', (out['reviews'].get('createdAt'), 'newToday' in out['reviews']),
          (','.join(['2026-11-01T10:00:00Z'] * 2 + [TODAY + 'T01:00:00Z'] + ['2026-11-01T10:00:00Z']), False))
    # 3. The card carries the token, and the browser writes the count for ITS day: the same cached data, before and after midnight.
    card = lambda: page(out)['cards'][3]['subPrimaryText']  # noqa: E731
    seen = {}
    for label, now, tz in [('UTC 23:59:59 on the day', '2026-12-02T23:59:59+00:00', 'UTC'), ('UTC 00:00:01 the next day', '2026-12-03T00:00:01+00:00', 'UTC'),
                           ('Rome 23:59:59 on the day', '2026-12-02T22:59:59+00:00', 'Europe/Rome'), ('Rome 00:00:01 the next day', '2026-12-02T23:00:01+00:00', 'Europe/Rome'),
                           ('Los Angeles 23:59:59 on the 1st', '2026-12-02T07:59:59+00:00', 'America/Los_Angeles'),
                           ('Los Angeles 00:00:01 on the 2nd', '2026-12-02T08:00:01+00:00', 'America/Los_Angeles')]:
        CLOCK.update(now=datetime.fromisoformat(now), tz=tz)
        seen[label] = card().split(' · ')[0]
    CLOCK.update(now=datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc), tz='UTC')
    # The proposal was created at 01:00Z on the 2nd: that is the 2nd in UTC and Rome, but 17:00 on the 1st in Los Angeles.
    check('new today flips at the VIEWER\'s midnight, from the one cached result', seen, {
        'UTC 23:59:59 on the day': '1 new today', 'UTC 00:00:01 the next day': '0 new today',
        'Rome 23:59:59 on the day': '1 new today', 'Rome 00:00:01 the next day': '0 new today',
        'Los Angeles 23:59:59 on the 1st': '1 new today', 'Los Angeles 00:00:01 on the 2nd': '0 new today'})
    # 4. A proposal created at 23:30Z on the 1st is the 2nd in Rome and the 1st in UTC: the viewer's day, not the server's.
    edge = {'proposals': {'items': [proposal('late', 'Proposed', created='2026-12-01T23:30:00Z')]}}
    out2 = inbox(raw=edge)
    CLOCK.update(tz='Europe/Rome')
    rome = page(out2)['cards'][-1]['subPrimaryText'].split(' · ')[0]
    CLOCK.update(tz='UTC')
    utc = page(out2)['cards'][-1]['subPrimaryText'].split(' · ')[0]
    CLOCK.update(tz='UTC')
    check('the same proposal is new today in Rome and not in UTC', (rome, utc), ('1 new today', '0 new today'))
    # 5. The Ask Agentiko prompt goes to an agent, not through the browser's token writer: it carries no token and no count.
    prompt = page(out)['ask'][1]
    check('the prompt carries no token and no "new today"', ('{count' in prompt, 'new today' in prompt, '{until' in prompt), (False, False, False))


@case('the time switches port matches the frontend (its own vectors)')
def _():
    ts = timeswitch
    at = lambda iso: datetime.fromisoformat(iso.replace('Z', '+00:00'))  # noqa: E731
    end = '2026-12-02T12:00:00Z'
    token = f'plan {{until:{end}|trial}}{{from:{end}|ended}}'
    got = [ts.resolve_text(token, at(t)) for t in ('2026-12-02T11:59:59.999Z', end, '2026-12-02T12:00:00.001Z')]
    check('until/from flip exactly at the instant', got, ['plan trial', 'plan ended', 'plan ended'])
    nested = f'{{until:{end}|Ends {{ago:{end}}}}}{{from:{end}|Ended}}'
    check('nested: an {ago:} stays for the text widget', ts.resolve_text(nested, at('2026-12-02T11:00:00Z')), f'Ends {{ago:{end}}}')
    check('escapes inside a switch only', (ts.resolve_text(f'{{from:{end}|a \\{{b\\}} c}}', at('2026-12-03T00:00:00Z')), ts.resolve_text('x \\{ y', at(end))),
          ('a {b} c', 'x \\{ y'))
    check('unreadable stays as written', ts.resolve_text('{until:2026-13-45T99:99:99Z|x}', at(end)), '{until:2026-13-45T99:99:99Z|x}')
    now = at('2026-12-02T10:00:00Z')
    check('today in Rome / UTC / Los Angeles', [ts.resolve_text('{count:today:2026-12-01T23:30:00Z}', now, tz) for tz in ('Europe/Rome', 'UTC', 'America/Los_Angeles')], ['1', '0', '0'])
    check('a date alone is that day; garbage is not counted; empty is 0', [ts.resolve_text(t, now) for t in (
        '{count:today:2026-12-02,2026-12-01}', '{count:today:soon,5,,2026-13-45}', '{count:today:}')], ['1', '0', '0'])
    tree = {'items': [{'resourceRefId': 'open', 'showUntil': end}, {'resourceRefId': 'ended', 'showFrom': end}, {'resourceRefId': 'always'}]}
    check('showFrom / showUntil', [[i['resourceRefId'] for i in ts.resolve_tree(tree, at(t))['items']] for t in ('2026-12-02T11:59:59Z', end)],
          [['open', 'always'], ['ended', 'always']])


# --- 2. Not Ready: ZeroEvidence out, other Unknowns and ChildrenForbidden (failed) in --------------------------
@case('not Ready leaves out ZeroEvidence')
def _():
    out = inbox()
    check('the demo cluster: two ZeroEvidence are not counted not Ready', (out['compositions']['notReady'], out['compositions']['notAssessable']), (0, 2))
    extra = [unknown('inventory-not-recorded', 'InventoryNotRecorded'), unknown('children-forbidden', 'ChildrenForbidden'),
             unknown('broken', 'ApplyFailed', 'False'), unknown('creating', 'Creating', 'False'),
             unknown('helm-pending', 'PendingHelmOperation', 'False'),
             unknown('helm-running', 'HelmOperationInProgress', 'False'), unknown('deleting', 'Deleting', 'False')]
    out = inbox(raw={'allCompositions': {'items': COMPS_DEMO + extra}})
    c = out['compositions']
    check('defects: ChildrenForbidden and a failure are not Ready; InventoryNotRecorded and the four converging reasons are being created, not counted', c['notReady'], 2)
    check('defects: ZeroEvidence still set aside', c['notAssessable'], 2)
    check('defects: each problem is classed, the paused one and the ones being created are none', sorted((p['name'], p['class']) for p in c['problems']), [
        ('broken', 'failed'), ('children-forbidden', 'failed')])
    got = page(out)
    check('defects: the tile goes red', got['strip'][4], ('Compositions not Ready', '2', 'of 89', 'red'))
    check('defects: and is highlighted (at 0 it is plain, see every source present)', got['strip_hl'][4], True)
    card = next(c for c in got['cards'] if c['subSecondaryText'] == 'Compositions')
    check('defects: one card, a fault, names capped at three', (card['primaryText'], card['subPrimaryText'], card['description'], card['color']),
          ('2 compositions not Ready', 'children-forbidden, broken',
           '2 not Ready', 'red'))
    zero = [i for i in COMPS_DEMO if i['status']['conditions'][0]['reason'] == 'ZeroEvidence']
    out = inbox(raw={'allCompositions': {'items': zero}})
    check('only ZeroEvidence: nothing not Ready, nothing needs anyone', (out['compositions']['notReady'], out['sources'][4]['items']), (0, 0))
    # An unrecognised Unknown whose reconcile fails (Synced=False) is failed, not pending (decided
    # 2026-11-14): alerts-page on the demo cluster read Unknown/ObserveFailed + Synced=False/ReconcileError.
    def failing(item):
        item['status']['conditions'][1].update(status='False', reason='ReconcileError')
        return item
    out = inbox(raw={'allCompositions': {'items': COMPS_DEMO + [failing(unknown('alerts-page', 'ObserveFailed')),
                                                              unknown('first-observe', 'ObserveFailed'),
                                                              failing(unknown('children-forbidden', 'ChildrenForbidden'))]}})
    check('Unknown/ObserveFailed + Synced=False: failed; with Synced=True: pending; ChildrenForbidden is failed (portal#719)',
          sorted((p['name'], p['class']) for p in out['compositions']['problems']),
          [('alerts-page', 'failed'), ('children-forbidden', 'failed')])
    states = {t['key']: (t['value'], t['color'], t['highlight']) for t in out['health']['tiles']}
    check('health: a failed one is Not ready, red and standing out; a drifting one is orange; a converging one is Creating, neutral; ZeroEvidence is Unknown; ChildrenForbidden is Not ready',
          (states['not-ready'], states['drifting'][1:], states.get('creating', ('0', '', False))[1:], int(states['unknown'][0]) >= 1, states['unknown'][1:]),
          (('2', 'red', True), ('orange', True) if int(states['drifting'][0]) > 0 else ('', False), ('', False), True, ('', False)))
    scoped = inbox(extras={'projects': 'krateo-system'}, raw={'allCompositions': {'items': COMPS_DEMO}})
    check('health: a namespace scope narrows the counts and rides the links',
          (scoped['health']['total'] <= out['health']['total'] - 3, scoped['health']['tiles'][0]['route']),
          (True, '/compositions?projects=krateo-system&scope=all&status=healthy'))
    failed = inbox(raw={'allCompositions': None}, errors={'allCompositionsError': ['forbidden']})
    check('health: a failed read of the compositions shows no health card', (failed['health'], 'dashboard-health' in page(failed)['body']), (None, False))


# --- 2b. a paused composition needs no one (decided 2026-11-25) --------------------------------------
@case('a paused composition needs no one')
def _():
    paused = [i for i in COMPS_DEMO if i['metadata']['name'] == 'acme-feedback-controller']
    check('the fixture holds one paused composition', [c['reason'] for c in paused[0]['status']['conditions'] if c['type'] == 'Ready'],
          ['ReconcilePaused'])
    quiet = dict(QUIET_RAW, allCompositions={'items': paused})
    out = inbox(raw=quiet)
    got = page(out)
    c = out['compositions']
    check('paused only: counted paused, not Ready, not not Ready, nothing needs anyone',
          (c['paused'], c['ready'], c['notReady'], c['drift'], c['problems'], out['sources'][4]['items']), (1, 0, 0, 0, [], 0))
    check('paused only: no Open issues, the strip tile neutral at 0', (got['panel'], got['strip'][4]),
          (None, ('Compositions not Ready', '0', 'of 1', None)))
    check('paused only: the calm line opens All quiet and names it paused', got['quiet'],
          'All quiet: 2 alerts OK · 2 blueprints Ready · 2 of 2 agents registered at the gateway · '
          'no open incident · no proposal waiting for a decision.')
    check('paused only: the prompt lists nothing needing attention', 'no composition needing attention (0 of 1 Ready)' in got['ask'][1], True)
    mixed = paused + [unknown('broken', 'ApplyFailed', 'False'), unknown('creating', 'Creating', 'False')]
    out = inbox(raw=dict(QUIET_RAW, allCompositions={'items': mixed}))
    got = page(out)
    card = next(x for x in got['cards'] if x['subSecondaryText'] == 'Compositions')
    check('mixed: the card counts the failed one, never the paused one nor the one being created',
          (out['sources'][4]['items'], card['primaryText'], card['subPrimaryText']),
          (1, '1 composition not Ready', 'broken'))


# --- 2c. a drifting composition is not Ready (decided 2026-11-25) ----------------------------------
def drifting(name):
    item = unknown(name, 'Available', 'True')
    item['status']['conditions'][1].update(status='False', reason='ReconcileError')
    return item


@case('a drifting composition is not Ready')
def _():
    out = inbox(raw=dict(QUIET_RAW, allCompositions={'items': QUIET_RAW['allCompositions']['items'] + [drifting('drifted')]}))
    got = page(out)
    c = out['compositions']
    check('drift: not counted Ready, counted drifting, not not Ready', (c['ready'], c['drift'], c['notReady']), (79, 1, 0))
    check('drift: the calm line names it apart from the Ready ones', got['quiet'],
          'The rest is fine: 2 alerts OK · 2 blueprints Ready · 2 of 2 agents registered at the gateway · '
          'no open incident · no proposal waiting for a decision.')
    card = next(x for x in got['cards'] if x['subSecondaryText'] == 'Compositions')
    check('drift: it is in Open issues, the shared attention set', (card['primaryText'], card['subPrimaryText']), ('1 composition drifted', 'drifted'))
    check('drift: the prompt names it drifted', '; 1 drifted composition (drifted).' in got['ask'][1], True)
    raw = next(r for r in out['needs']['rows'] if r['source'] == 'compositions')
    check('drift only: no Ask Agentiko why (nothing is Not ready)', (raw.get('canAsk'), raw.get('askHref')), (None, None))


@case('a Not ready composition card offers Ask Agentiko why, seeded with the names behind it')
def _():
    import urllib.parse as up
    out = inbox(raw=dict(QUIET_RAW, allCompositions={'items': QUIET_RAW['allCompositions']['items'] + [unknown('broken', 'ApplyFailed', 'False'), unknown('creating', 'Creating', 'False')]}))
    raw = next(r for r in out['needs']['rows'] if r['source'] == 'compositions')
    check('the label by key, and the action shown', (raw['label'], raw['labelKey'], raw['canAsk']), ('Ask Agentiko why', 'app.dashboard.returning.ask-why', 'true'))
    href, _, q = raw['askHref'].partition('?')
    prompt = dict(up.parse_qsl(q))['ask']
    check('it asks on the dashboard, about these compositions by name', (href, prompt.startswith('Why are these compositions not Ready'), all(p['name'] in prompt for p in out['compositions']['problems'][:5])), ('/dashboard', True, True))
    tpl = named(DASH, 'Listy', 'dashboard-needs-cards')['spec']['widgetData']
    acts = {a['actionId']: a for a in tpl['itemTemplate']['rowActions']}
    check('the action is the Agentiko entry point and has its own visibility; Edit credentials keeps its own',
          (acts['ask-why'].get('intent'), acts['ask-why'].get('visibleWhenKey'), acts['edit-credentials'].get('visibleWhenKey'), [n['pathValueKey'] for n in tpl['actions']['navigate']]),
          ('agentiko', 'canAsk', 'canEdit', ['askHref']))
    cl = remote([target('prod-us', conn='Down', ready='False', reason='Unreachable')], [])
    crow = next(r for r in cl['needs']['rows'] if r['source'] == 'clusters')
    check('a Down cluster card shows Edit credentials and not Ask', (crow.get('canEdit'), crow.get('canAsk')), ('true', None))


# --- 2d. the not Ready tile's colour, computed by dashboard-inbox (decided 2026-11-25) --------------
@case('the not Ready tile is red for a failure, never lit by a composition being created')
def _():
    base = QUIET_RAW['allCompositions']['items']
    def tile(extra):
        out = inbox(raw=dict(QUIET_RAW, allCompositions={'items': base + extra}))
        return out['compositions'].get('notReadyTone'), page(out)['strip'][4]
    check('none not Ready: no colour', tile([]), ('', ('Compositions not Ready', '0', 'of 81', None)))
    check('only converging (Creating, Deleting): being created, not a problem, no colour', tile([unknown('creating', 'Creating', 'False'), unknown('deleting', 'Deleting', 'False')]),
          ('', ('Compositions not Ready', '0', 'of 83', None)))
    check('one failed among converging: red, and counts the failed one only', tile([unknown('creating', 'Creating', 'False'), unknown('broken', 'ApplyFailed', 'False')]),
          ('bad', ('Compositions not Ready', '1', 'of 83', 'red')))
    check('ChildrenForbidden is failed: red', tile([unknown('locked', 'ChildrenForbidden')])[0], 'bad')
    degraded = unknown('web', 'Available', 'True')
    degraded['status']['workloadHealthy'] = False
    check('Degraded (workload): orange, not red', tile([degraded])[0], 'warn')
    chart_degraded = unknown('chart', 'Degraded', 'False')
    check('Degraded (chart, Ready=False/Degraded): orange, not red', tile([chart_degraded])[0], 'warn')
    check('Degraded beside a failed one: red', tile([degraded, unknown('broken', 'ApplyFailed', 'False')])[0], 'bad')
    check('drift alone is not not Ready: no colour', tile([drifting('drifted')]), ('', ('Compositions not Ready', '0', 'of 82', None)))
    check('a paused one: no colour', tile([i for i in COMPS_DEMO if i['metadata']['name'] == 'acme-feedback-controller']),
          ('', ('Compositions not Ready', '0', 'of 82', None)))


# --- 2e. one rule everywhere: a composition being created is not a problem (portal walk, 28 Dec) ---------
@case('mixed states: the tile, the card, its names, the health tiles and the prompt all count the list\'s Not ready')
def _():
    base = QUIET_RAW['allCompositions']['items']
    paused = [i for i in COMPS_DEMO if i['metadata']['name'] == 'acme-feedback-controller']
    creating = [unknown('creating-%02d' % n, 'Creating', 'False') for n in range(35)]
    out = inbox(raw=dict(QUIET_RAW, allCompositions={'items': base + [unknown('broken', 'ApplyFailed', 'False'), drifting('drifted')] + creating + paused}))
    got = page(out)
    c = out['compositions']
    tiles = {t['key']: t['value'] for t in out['health']['tiles']}
    check('the health card counts the list\'s states', (tiles['not-ready'], tiles['creating'], tiles['drifting'], tiles['paused']), ('1', '35', '1', '1'))
    check('the tile counts the health card\'s Not ready, not the ones being created', (c['notReady'], got['strip'][4][1]), (1, tiles['not-ready']))
    check('the problems name the failed and the drifting one only', sorted(p['name'] for p in c['problems']), ['broken', 'drifted'])
    card = next(x for x in got['cards'] if x['subSecondaryText'] == 'Compositions')
    check('the card counts the same two and names them', (out['sources'][4]['items'], card['primaryText'], card['subPrimaryText']),
          (2, '2 compositions need attention', 'broken, drifted'))
    check('the prompt counts the same', 'composition' in got['ask'][1] and '36' not in got['ask'][1] and 'creating-' not in got['ask'][1], True)
    only = inbox(raw=dict(QUIET_RAW, allCompositions={'items': base + creating}))
    gotq = page(only)
    check('only ones being created: no tile count, no card, the calm line holds', (only['compositions']['notReady'], only['sources'][4]['items'], gotq['strip'][4][1], gotq['panel']), (0, 0, '0', None))


# --- 3. each source absent (its page is not the caller's) -------------------------------------------
@case('a source whose page gate could not be read is shown as not read, not left out')
def _():
    titles = {'Incidents': 'Open incidents', 'Alerts': 'Alerts firing', 'Agents': 'Agent gateway gaps',
              'Reviews': 'Waiting for a decision', 'Compositions': 'Compositions not Ready'}
    labels = {'Incidents': 'Incidents', 'Alerts': 'Alerts', 'Agents': 'Agents', 'Reviews': 'Platform review', 'Compositions': 'Compositions'}
    for g in GATES:
        for why, err in (('500', {'code': 500, 'message': 'internal error'}), ('timeout', {'message': 'context deadline exceeded'})):
            got = page(inbox(gates={g: err}))
            tile = next((t for t in got['strip'] if t[0] == titles[g]), None)
            check(f'gate {g} {why}: the tile is "-", could not be read', tile and tile[2], 'could not be read')
            check(f'gate {g} {why}: a card says it could not be read', labels[g] + ' could not be read' in [c['primaryText'] for c in got['cards']], True)
    # A 404 of the gate (the page is not installed) is absent, like a refusal.
    got = page(inbox(gates={'Incidents': {'code': 404, 'message': 'not found'}}))
    check('gate 404: no tile', titles['Incidents'] in [t[0] for t in got['strip']], False)


@case('a source whose page is not the caller\'s is absent')
def _():
    titles = {'Incidents': 'Open incidents', 'Alerts': 'Alerts firing', 'Agents': 'Agent gateway gaps',
              'Reviews': 'Waiting for a decision', 'Compositions': 'Compositions not Ready'}
    labels = {'Incidents': 'Incidents', 'Alerts': 'Alerts', 'Agents': 'Agents', 'Reviews': 'Platform review', 'Compositions': 'Compositions'}
    for g in GATES:
        out = inbox(gates={g: False})
        got = page(out)
        check(f'gate {g} denied: no tile', titles[g] in [t[0] for t in got['strip']], False)
        check(f'gate {g} denied: no card', labels[g] in [c['subSecondaryText'] for c in got['cards']], False)
        check(f'gate {g} denied: no facet value', labels[g] in [o[0] for o in got['options']], False)
        check(f'gate {g} denied: not in the prompt', MARKER[g] in got['ask'][1], False)
        check(f'gate {g} denied: the source is not listed', [s['key'] for s in out['sources']].count(STAGE_KEY[g]), 0)
    out = inbox(gates={g: False for g in GATES})
    got = page(out)
    check('no page open: nothing under the row (nobody knows whether something needs them, so no calm line)', got['body'], [])
    check('no page open: no card and no sentence, and with nothing in the side column either the main column takes the row', ([(i['resourceRefId'], i['lg']) for i in resolved('dashboard-main', 'Row', out)['items']], slot(out)), ([('dashboard-main-left', 24)], []))
    check('a page open: the main column and the side column; the slot holds the card', ([(i['resourceRefId'], i['lg']) for i in resolved('dashboard-main', 'Row', inbox())['items']], slot(inbox())), ([('dashboard-main-left', 16), ('dashboard-side', 8)], ['dashboard-needs-list']))
    check('no page open: the sentence', got['quiet'],
          'None of the pages this inbox reads (Incidents, Alerts, Agents, Platform review, Compositions) is open to you.')
    check('no page open: the prompt asks about access', got['ask'][1].startswith('None of the pages behind my Dashboard inbox'), True)
    # A proposal whose change request is open waits for its merge, not for a decision (as /reviews counts).
    out = inbox(raw={'proposals': {'items': [proposal('m1', 'PrOpen'), proposal('m2', 'PrOpen')]}})
    check('only open change requests: nothing waits for a decision',
          (out['reviews']['waiting'], out['reviews']['prOpen'], [t for t in page(out)['titles'] if 'decision' in t]), (0, 2, []))
    # A UAF read serves [] to a caller without the grant: with the gate closed it says nothing.
    out = inbox(gates={'Reviews': False}, raw={'proposals': {'items': []}})
    check('gate closed, empty UAF read: no "no proposal waiting" claim', 'proposal' in page(out)['quiet'], False)


# --- 3b. a stage whose page is not the caller's is never called ---------------------------------------------
# The gates are arrays ([true] / []) that the data stages iterate over: snowplow skips a stage whose iterator has no item (no
# request, no token read), so an API group the cluster does not serve (kagent, review, agentgateway, the gateway API) is not
# dialled, and not answered 404, for a caller whose page for it is not installed.
STAGES_OF_GATE = {'Incidents': ['incidents', 'incidentNamespaces'], 'Alerts': ['alerts', 'alertNamespaces'], 'Reviews': ['proposals'],
                  'Agents': ['agents', 'servers', 'routes', 'policies']}
SHARED_STAGES = ['crds', 'definitions', 'targets']


@case('a stage whose gate is closed is not called; with the gate open the output is unchanged')
def _():
    opened = page(inbox())
    inbox()
    every = list(ISSUED)
    for g, stages in STAGES_OF_GATE.items():
        out = inbox(gates={g: False})
        check(f'gate {g} closed: its stages are not issued', [s for s in stages if s in ISSUED], [])
        check(f'gate {g} closed: every other stage still is', sorted(set(every) - set(ISSUED)), sorted(stages))
        check(f'gate {g} closed: no error is recorded for the stage it did not call', [k for k in out if k.endswith('Error')], [])
    # The compositions and clusters sources share crds, definitions, targets and the compositions: called while either page is open.
    inbox(gates={'Compositions': False})
    check('compositions page closed, clusters open: the shared stages are issued', [s for s in SHARED_STAGES + ['allCompositions'] if s not in ISSUED], [])
    inbox(gates={'Clusters': False})
    check('clusters page closed, compositions open: the shared stages are issued', [s for s in SHARED_STAGES + ['allCompositions'] if s not in ISSUED], [])
    inbox(gates={'Compositions': False, 'Clusters': False})
    check('both closed: none of the shared stages is issued', [s for s in SHARED_STAGES + ['allCompositions'] if s in ISSUED], [])
    inbox(gates={g: False for g in ALL_GATES})
    check('every page closed: no data stage is issued', [s for s in ISSUED if s != 'quotas'], [])
    check('every gate open: every stage is issued', sorted(every), sorted(n for n in STAGES if not n.startswith('gate')))
    check('gate open: the same page as always', page(inbox()), opened)
    check('the gates are arrays the stages iterate over (a boolean would not skip anything)',
          sorted((n, (st.get('dependsOn') or {}).get('name')) for n, st in STAGES.items() if (st.get('dependsOn') or {}).get('iterator', '').startswith('.gate')),
          sorted([('incidents', 'gateIncidents'), ('incidentNamespaces', 'gateIncidents'), ('alerts', 'gateAlerts'), ('alertNamespaces', 'gateAlerts'), ('proposals', 'gateReviews'), ('agents', 'gateAgents'), ('servers', 'gateAgents'),
                  ('routes', 'gateAgents'), ('policies', 'gateAgents')]))


@case('a source the caller may list in no namespace is left out, not counted as 0 (walk, 28 Dec)')
def _():
    titles = lambda out: [t[0] for t in page(out)['strip']]  # noqa: E731
    full = titles(inbox())
    check('control: with no answer about the namespaces both tiles are drawn', ('Open incidents' in full, 'Alerts firing' in full), (True, True))
    out = inbox(raw={'incidentNamespaces': {'items': []}, 'alertNamespaces': {'items': []}})
    got = titles(out)
    check('the caller may list incidents and alerts in no namespace: neither tile claims a 0', ('Open incidents' in got, 'Alerts firing' in got), (False, False))
    check('their cards and the prompt do not name them either', [s['key'] for s in out['sources']] and [k for k in [s['key'] for s in out['sources']] if k in ('incidents', 'alerts')], [])
    some = titles(inbox(raw={'incidentNamespaces': {'items': [{'metadata': {'name': 'a'}}]}, 'alertNamespaces': {'items': [{'metadata': {'name': 'a'}}]}}))
    check('a namespace where they may list: both drawn, even at 0', ('Open incidents' in some, 'Alerts firing' in some), (True, True))
    failed = titles(inbox(raw={'incidentNamespaces': None}, errors={'incidentNamespacesError': [{'message': 'boom'}]}))
    check('the namespaces could not be read: still counted as before', 'Open incidents' in failed, True)
    # NO ANSWER IS NOT "NONE": the namespaces could not be read and nothing came back = a failed read ("could not be read"), never a 0 ("all fine"); rows that came back prove the caller can list.
    src = lambda out, k: [s for s in out['sources'] if s['key'] == k][0]['failed']  # noqa: E731
    out = inbox(raw={'incidents': {'items': []}, 'alerts': {'items': []}, 'incidentNamespaces': None, 'alertNamespaces': None}, errors={'incidentNamespacesError': [{'message': 'boom'}], 'alertNamespacesError': [{'message': 'boom'}]})
    check('namespaces unread and nothing came back: both sources are failed reads, not 0', (src(out, 'incidents'), src(out, 'alerts')), (True, True))
    with_rows = inbox(raw={'incidentNamespaces': None, 'alertNamespaces': None}, errors={'incidentNamespacesError': [{'message': 'boom'}], 'alertNamespacesError': [{'message': 'boom'}]})
    check('CONTROL namespaces unread but rows came back: the rows, not failed reads', (src(with_rows, 'incidents'), src(with_rows, 'alerts')), (False, False))


@case('the strip is left out when the Compositions tile would be alone in it')
def _():
    titles = lambda out: [t[0] for t in page(out)['strip']]  # noqa: E731
    only = inbox(gates={'Incidents': False, 'Alerts': False, 'Agents': False, 'Reviews': False, 'Clusters': False})
    check('only the Compositions source: no strip (the health card beside it shows the same figures)', titles(only), [])
    two = inbox(gates={'Alerts': False, 'Agents': False, 'Reviews': False, 'Clusters': False})
    check('two sources: both tiles stay', titles(two), ['Open incidents', 'Compositions not Ready'])
    none_but_one = inbox(gates={'Compositions': False, 'Agents': False, 'Reviews': False, 'Clusters': False, 'Alerts': False})
    check('a single tile that is not Compositions stays', titles(none_but_one), ['Open incidents'])


# What each source's clause in the prompt always says, and no other clause does.
MARKER = {'Incidents': 'open incident', 'Alerts': 'firing (', 'Agents': 'gateway', 'Reviews': 'waiting for a decision',
          'Compositions': 'composition'}
STAGE_KEY = {'Incidents': 'incidents', 'Alerts': 'alerts', 'Agents': 'agents', 'Reviews': 'reviews', 'Compositions': 'compositions'}


# --- 4. each source's read denied or missing ----------------------------------------------------------
@case('a failed read is never quiet')
def _():
    titles = {'incidents': 'Open incidents', 'alerts': 'Alerts firing', 'agents': 'Agent gateway gaps',
              'reviews': 'Waiting for a decision', 'compositions': 'Compositions not Ready'}
    labels = {'incidents': 'Incidents', 'alerts': 'Alerts', 'agents': 'Agents', 'reviews': 'Platform review', 'compositions': 'Compositions'}
    for key, (msg, why) in {'incidents': ('incidents.observability.krateo.io is forbidden: User "dev" cannot list', 'denied'),
                            'alerts': ('the server could not find the requested resource', 'unreadable, no status code'),
                            'agents': ('agents.kagent.dev is forbidden', 'denied'),
                            'reviews': ('the server could not find the requested resource (get proposals.review.krateo.io)', 'unreadable, no status code'),
                            'compositions': ('context deadline exceeded', 'failed')}.items():
        # The card and the prompt say the failure's class, never the apiserver's sentence.
        said = {'denied': 'access was denied', 'unreadable, no status code': 'it was not found', 'failed': 'the read timed out'}[why]
        errs = {k: [{'message': msg}] for k in ERROR_KEYS[key]}
        out = inbox(raw={STAGE_OF[key]: None}, errors=errs)
        got = page(out)
        tile = next((t for t in got['strip'] if t[0] == titles[key]), None)
        check(f'{key} {why}: the tile is "—", not 0', tile, (titles[key], '', 'could not be read', 'orange'))
        check(f'{key} {why}: the tile is highlighted', got['strip_hl'][[t[0] for t in got['strip']].index(titles[key])] if tile else None, True)
        card = next((c for c in got['cards'] if c['subSecondaryText'] == labels[key]), None)
        check(f'{key} {why}: a card says it could not be read, with the error',
              card and (card['primaryText'], card['secondaryText'], card['description'], card['color']),
              (labels[key] + ' could not be read', 'Not read', said, 'orange'))
        check(f'{key} {why}: the prompt asks about it first', got['ask'][1].startswith(
            f'Brief me on what needs me on my platform: {labels[key]} could not be read ({said})'), True)
        check(f'{key} {why}: the facet keeps it, as one item', dict((o[1], o[2]) for o in got['options']).get(key), 1)
    # With nothing else to say, a failed read still never reads as all quiet.
    quiet_raw = {'incidents': {'items': []}, 'alerts': {'items': [alert('a', 'OK')]}, 'proposals': {'items': []},
                 'servers': {'items': []}, 'agents': {'items': [agent('autopilot')]}, 'allCompositions': {'items': []}}
    out = inbox(raw=dict(quiet_raw, incidents=None), errors={'incidentsError': ['forbidden']})
    got = page(out)
    check('only a failed read: Open issues holds it', got['titles'], ['Incidents could not be read'])
    check('only a failed read: the calm line does not say All quiet', got['quiet'].startswith('All quiet'), False)
    check('only a failed read: and does not mention incidents', 'incident' in got['quiet'], False)


# --- an alert is firing in the words the Alerts page says it in --------------------------------------
@case('an alert with no HyperDX alert behind it is not firing, as the Alerts page says; a paused one neither')
def _():
    base = [alert('probe', 'ALERT', 'Probe failing'), alert('latency', 'OK'), alert('disk', 'OK')]
    def counts(items):
        out = inbox(raw={'alerts': {'items': items}})
        return (out['alerts']['firing'], out['alerts']['ok'], out['alerts']['total'])
    check('every alert evaluated: one firing, two OK', counts(base), (1, 2, 3))
    check('the firing one has no HyperDX alert (status.state still says ALERT): not firing, as the Alerts page says "Not evaluated"',
          counts([alert('probe', 'ALERT', 'Probe failing', evaluated=False)] + base[1:]), (0, 2, 3))
    check('the firing one is paused: not firing', counts([alert('probe', 'ALERT', 'Probe failing', paused=True)] + base[1:]), (0, 2, 3))
    check('an OK one that is not evaluated is not counted OK either', counts(base[:2] + [alert('disk', 'OK', evaluated=False)]), (1, 1, 3))


# --- 5. the agent gateway, unchecked ------------------------------------------------------------------
@case('an unchecked gateway is said')
def _():
    out = inbox(raw={'routes': {'items': []}})
    got = page(out)
    check('no route visible: the tile says not checked', got['strip'][2], ('Agent gateway gaps', '', 'not checked', 'orange'))
    check('no route visible: and is highlighted', got['strip_hl'][2], True)
    caveat = next(c for c in got['cards'] if c['primaryText'] == 'Gateway registration not checked')
    check('no route visible: the card says why', caveat['description'],
          'Whether the gateway can reach your agents could not be checked: no HTTPRoute is visible to you.')
    unk = [r for r in out['needs']['rows'] if r['source'] == 'agents' and r['title'] == 'Gateway registration not checked'][0]
    check('no route visible: the reason is codes the catalog words (a read error stays the error text)', (unk['bodyKey'], unk['bodyParams']),
          ('app.dashboard.needs.agents-unchecked-reason', {'routes': 'none', 'routeErr': '', 'both': 'no', 'policies': '', 'policyErr': ''}))
    check('no route visible: nobody is flagged', [c['primaryText'] for c in got['cards'] if 'reachable' in c['primaryText']], [])
    check('no route visible: no "registered" claim', 'registered' in got['quiet'], False)
    out = inbox(raw={'policies': None}, errors={'policiesError': ['boom']})
    check('policies failed: the reason', out['agents']['gatewayUnknownWhy'], 'the AgentgatewayPolicy read failed — an unexpected error')


# --- 5b. a feature that is not installed is not a failure ----------------------------------------------
def not_served(group):
    """What snowplow keeps on the errorKey for a list the apiserver does not serve (no CRD)."""
    return [{'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'reason': 'NotFound', 'code': 404,
             'message': '404 page not found'}]


def failed_status(code, reason, message):
    return [{'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'reason': reason, 'code': code, 'message': message}]


@case('a tenant Platform without the gateway and review CRDs shows neither card')
def _():
    out = inbox(raw={'routes': None, 'policies': None, 'proposals': None},
                errors={'routesError': not_served('gateway'), 'policiesError': not_served('agentgateway'),
                        'proposalsError': not_served('review')})
    got = page(out)
    names = [t[0] for t in got['strip']]
    check('not installed: no gateway tile (not "not checked")', 'Agent gateway gaps' in names, False)
    check('not installed: no review tile (not "could not be read")', 'Waiting for a decision' in names, False)
    check('not installed: the other tiles stay', names, ['Open incidents', 'Alerts firing', 'Compositions not Ready'])
    check('not installed: no gateway card', [t for t in got['titles'] if 'Gateway' in t], [])
    check('not installed: no review card', [t for t in got['titles'] if 'Platform review' in t or 'decision' in t], [])
    check('not installed: the review source is out of the facet', 'reviews' in dict((o[1], o[2]) for o in got['options']), False)
    check('not installed: the review source is not a source', [s['key'] for s in out['sources']], ['incidents', 'alerts', 'agents', 'compositions'])
    check('not installed: the gateway is said not installed, not unchecked', (out['agents']['gatewayInstalled'], out['agents']['gatewayKnown']), (False, False))
    check('not installed: the prompt names neither', ('Platform review' in got['ask'][1], 'gateway registration' in got['ask'][1]), (False, False))
    check('not installed: no gateway or review wording anywhere', 'gateway' in got['quiet'] or 'proposal' in got['quiet'], False)
    # Either gateway CRD missing is no gateway; the agents and tool servers are still judged.
    out = inbox(raw={'policies': None}, errors={'policiesError': not_served('agentgateway')})
    check('one gateway CRD missing: no gateway tile', 'Agent gateway gaps' in [t[0] for t in page(out)['strip']], False)
    # Tool servers not installed: no "could not be read" card for them either.
    out = inbox(raw={'servers': None}, errors={'serversError': not_served('kagent')})
    check('tool servers not installed: no card', [t for t in page(out)['titles'] if 'Tool servers' in t], [])
    check('tool servers not installed: nothing counted', out['agents']['serversError'], '')
    # Every other source behaves the same when its type is not served.
    for key, stage, err in (('incidents', 'incidents', 'incidentsError'), ('alerts', 'alerts', 'alertsError'),
                            ('agents', 'agents', 'agentsError'), ('compositions', 'crds', 'crdsError')):
        out = inbox(raw={stage: None}, errors={err: not_served(key)})
        got = page(out)
        check(f'{key} not installed: not a source', key in [s['key'] for s in out['sources']], False)
        check(f'{key} not installed: no "could not be read" card', [t for t in got['titles'] if 'could not be read' in t], [])
        check(f'{key} not installed: not in the facet', key in dict((o[1], o[2]) for o in got['options']), False)


@case('an installed feature keeps its content')
def _():
    got = page(inbox())
    check('installed: the gateway tile reads its count', got['strip'][2][:3], ('Agent gateway gaps', '1', 'of 3 agents'))
    check('installed: the review tile reads its count', got['strip'][3][:3], ('Waiting for a decision', '4', 'review proposals'))
    check('installed: the review card', [t for t in got['titles'] if 'decision' in t], ['4 proposals waiting for a decision'])
    out = inbox()
    check('installed: the gateway is installed', out['agents']['gatewayInstalled'], True)


@case('an installed feature whose read failed still says so')
def _():
    forbidden = failed_status(403, 'Forbidden', 'httproutes.gateway.networking.k8s.io is forbidden')
    broken = failed_status(500, 'InternalError', 'etcdserver: request timed out')
    out = inbox(raw={'routes': None, 'proposals': None}, errors={'routesError': forbidden, 'proposalsError': broken})
    got = page(out)
    names = [t[0] for t in got['strip']]
    check('failed (403/500): the gateway tile is "not checked"', got['strip'][2], ('Agent gateway gaps', '', 'not checked', 'orange'))
    check('failed (403/500): the review tile is "could not be read"', got['strip'][3], ('Waiting for a decision', '', 'could not be read', 'orange'))
    check('failed (403/500): the gateway card says why', next(c['description'] for c in got['cards'] if c['primaryText'] == 'Gateway registration not checked'),
          'Whether the gateway can reach your agents could not be checked: the HTTPRoute read failed — access was denied.')
    check('failed (403/500): the review card', [c['primaryText'] for c in got['cards'] if 'could not be read' in c['primaryText']], ['Platform review could not be read'])
    check('failed (403/500): the gateway is installed', out['agents']['gatewayInstalled'], True)
    # A 404 beside another failure is not proof the type is absent.
    out = inbox(raw={'proposals': None}, errors={'proposalsError': not_served('review') + broken})
    check('404 mixed with a 500: the review read is still failed', page(out)['strip'][3], ('Waiting for a decision', '', 'could not be read', 'orange'))
    # A bare string carries no code: never read as "not installed".
    out = inbox(raw={'proposals': None}, errors={'proposalsError': ['404 page not found']})
    check('a bare string: still failed', page(out)['strip'][3], ('Waiting for a decision', '', 'could not be read', 'orange'))


# --- 6. ?source= and ?projects -------------------------------------------------------------------------
@case('the filter params')
def _():
    out = inbox(extras={'source': 'incidents'})
    got = page(out)
    check('?source=incidents: every tile stays, so each is a toggle (a tile filters in place)', [t[0] for t in got['strip']],
          ['Open incidents', 'Alerts firing', 'Agent gateway gaps', 'Waiting for a decision', 'Compositions not Ready'])
    check('?source=incidents: its card only', got['titles'], ['5 open incidents'])
    check('?source=incidents: nothing else is called fine', got['quiet'], '')
    check('?source=incidents: no calm line in the body', 'dashboard-quiet' in got['body'], False)
    check('?source=incidents: the facet still counts every source', dict((o[1], o[2]) for o in got['options']),
          {'reviews': 4, 'incidents': 5, 'agents': 2, 'alerts': 1})
    check('?source=incidents: one removable chip, then Clear all', got['chips'],
          [('Source: Incidents', '/dashboard', True), ('Clear all', '/dashboard', False)])
    check('?source=incidents: the chips are in the body', 'dashboard-active-filters' in got['body'], True)
    href, prompt, params = got['ask']
    check('?source=incidents: Ask keeps the filter', params, {'source': 'incidents'})
    check('?source=incidents: the prompt says what is in view', prompt.startswith(
        'Brief me on what needs me on my platform (only Incidents): 5 open incidents'), True)
    check('?source=incidents: and nothing else', 'proposal' in prompt, False)
    out = inbox(extras={'source': 'alerts,compositions', 'projects': 'krateo-system'},
                raw={'allCompositions': {'items': COMPS_DEMO + [unknown('broken', 'ApplyFailed', 'False')]}})
    got = page(out)
    check('two sources: every tile stays', len(got['strip']), 5)
    check('two sources: a chip each, removing only itself, keeping ?projects', got['chips'], [
        ('Source: Alerts', '/dashboard?projects=krateo-system&source=compositions', True),
        ('Source: Compositions', '/dashboard?projects=krateo-system&source=alerts', True),
        ('Clear all', '/dashboard?projects=krateo-system', False)])
    check('two sources: the card links keep ?projects', [c['navigateTo'] for c in got['cards']],
          ['/alerts?status=alert&projects=krateo-system', '/compositions?projects=krateo-system'])
    check('two sources: Ask keeps both params', got['ask'][2], {'projects': 'krateo-system', 'source': 'alerts,compositions'})
    out = inbox(extras={'projects': 'team-a'})
    check('?projects=team-a: the compositions narrow to it', (out['compositions']['total'], out['compositions']['blueprints']), (0, 0))
    check('?projects=team-a: the incidents narrow to it too (the fixture ones live in the platform namespace)', out['incidents']['open'], 0)
    out = inbox(extras={'source': 'nonsense'})
    got = page(out)
    check('?source=nonsense: nothing in view, said', (got['body'], got['quiet']),
          (['dashboard-strip', 'dashboard-active-filters', 'dashboard-quiet'], 'No source in this filter is in your inbox.'))
    check('?source=nonsense: the value is offered at 0 so it can be removed', ('nonsense', 'nonsense', 0) in got['options'], True)


# --- 7. facet counts and hiding --------------------------------------------------------------------------
QUIET_RAW = {'incidents': {'items': []}, 'alerts': {'items': [alert('a', 'OK'), alert('b', 'OK')]},
             'proposals': {'items': [proposal('m', 'Merged')]}, 'servers': {'items': [server('docs')]},
             'agents': {'items': AGENTS[:2]}, 'allCompositions': {'items': [i for i in COMPS_DEMO if i['metadata']['name'] != 'acme-feedback-controller']}}


@case('facet counts and hiding')
def _():
    out = inbox(raw=dict(QUIET_RAW, proposals={'items': [proposal('w1'), proposal('w2')]}))
    got = page(out)
    check('one source with items: counted over the base set', (out['facets'][0]['show'], out['facets'][0]['distinct']), (False, 1))
    check('the Select is gone: no Source control anywhere in the chart', [d['metadata']['name'] for d in DASH if d.get('kind') == 'Select' and d['metadata']['name'] == 'dashboard-source'], [])
    out = inbox(raw=dict(QUIET_RAW, proposals={'items': [proposal('w1')]}, incidents={'items': [incident('i', 'Open', 'a', '2026-11-01T00:00:00Z')]}))
    got = page(out)
    check('two sources with items: one option each, with its count', got['options'], [('Incidents', 'incidents', 1), ('Platform review', 'reviews', 1)])
    # A STAT TILE FILTERS IN PLACE: its link is this page with ?source= the tile's own source; the toggle clears it.
    src = {s['key']: s for s in out['sources']}
    check('a tile filters in place: its link is /dashboard?source=<key>', (src['incidents']['filterHref'], src['reviews']['filterHref']),
          ('/dashboard?source=incidents', '/dashboard?source=reviews'))
    check('no tile is active until picked', [s['active'] for s in out['sources']], [False] * len(out['sources']))
    picked = inbox(raw=dict(QUIET_RAW, proposals={'items': [proposal('w1')]}, incidents={'items': [incident('i', 'Open', 'a', '2026-11-01T00:00:00Z')]}), extras={'source': 'incidents'})
    psrc = {s['key']: s for s in picked['sources']}
    check('the picked tile is active and its link clears the filter; the other still picks itself', (psrc['incidents']['active'], psrc['incidents']['filterHref'], psrc['reviews']['filterHref']),
          (True, '/dashboard', '/dashboard?source=reviews'))
    keep = inbox(raw=dict(QUIET_RAW, proposals={'items': [proposal('w1')]}, incidents={'items': [incident('i', 'Open', 'a', '2026-11-01T00:00:00Z')]}), extras={'source': 'incidents', 'projects': 'team-a'})
    check('another filter on the page is kept', {s['key']: s['filterHref'] for s in keep['sources']}['reviews'], '/dashboard?projects=team-a&source=reviews')
    ra = named(DASH, 'RESTAction', 'dashboard-inbox')
    strip = resolved('dashboard-strip', 'Listy', out)['dataSource']
    check('the stat cards open the filtered page, not the source page', [c['href'] for c in strip if c['title'] in ('Open incidents', 'Waiting for a decision')],
          ['/dashboard?source=incidents', '/dashboard?source=reviews'])


# --- 8. the cap --------------------------------------------------------------------------------------------
@case('the cap')
def _():
    many = [agent(f'agent-{i}') for i in range(6)]
    out = inbox(raw={'agents': {'items': many}, 'servers': {'items': []}})
    card = next(c for c in page(out)['cards'] if c['subSecondaryText'] == 'Agents')
    check('six unreachable agents: three names, then the rest counted', (card['primaryText'], card['subPrimaryText']),
          ('6 agents not reachable through the gateway', 'agent-0, agent-1, agent-2 and 3 more'))
    check('six unreachable agents: the body names three gaps', card['description'],
          'Gateway: agent-0 not routed · no Allow rule; agent-1 not routed · no Allow rule; agent-2 not routed · no Allow rule.')
    rows_ = {r['source']: r for r in out['needs']['rows']}
    check('six unreachable agents: the many-message with the three names and their gap codes, a third present', (rows_['agents']['bodyKey'], rows_['agents']['bodyParams']),
          ('app.dashboard.needs.agents-gaps-body-many', {'name1': 'agent-0', 'gap1': 'unroutedNoAllow', 'name2': 'agent-1', 'gap2': 'unroutedNoAllow', 'hasThird': 'yes', 'name3': 'agent-2', 'gap3': 'unroutedNoAllow', 'hasNa': 'no', 'na': 0}))
    out = inbox(raw={'alerts': {'items': [alert(f'a{i}', 'ALERT') for i in range(4)]}})
    card = next(c for c in page(out)['cards'] if c['subSecondaryText'] == 'Alerts')
    check('four firing alerts: three names and 1 more', card['subPrimaryText'], 'a0, a1, a2 and 1 more')
    check('four firing alerts: the line is the first and how many more', (card['description'], card['descriptionParams'] if 'descriptionParams' in card else None), ('a0 and 3 more', None))
    out = inbox(raw={'alerts': {'items': [alert('checkout-errors', 'ALERT', description='error log lines from checkout-api'), alert('b', 'OK')]}})
    card = next(c for c in page(out)['cards'] if c['subSecondaryText'] == 'Alerts')
    check('one firing alert with a description: only what it watches (the chip has the name)', card['description'], 'error log lines from checkout-api')


# --- 8b'. the Open issues cards and the closing line speak by catalog key ----------------------------------
@case('open issues: every card text is a key with its arguments, beside its English literal')
def _():
    out = inbox()
    rows_ = {r['source']: r for r in out['needs']['rows']}
    inc, alr, agt, rev = rows_['incidents'], rows_['alerts'], rows_['agents'], rows_['reviews']
    check('incidents: title, tag, detail, body', [(inc[f], inc.get(f + 'Key'), inc.get(f + 'Params')) for f in ('title', 'tag', 'detail', 'body')], [
        ('5 open incidents', 'app.dashboard.needs.incidents-title', {'count': 5}),
        ('Open', 'app.dashboard.needs.tag-open', {}),
        ('from 2 alerts · oldest opened {moment:2026-10-02T21:00:09Z}', 'app.dashboard.needs.incidents-detail',
         {'alerts': 2, 'hasOldest': 'yes', 'oldest': '{moment:2026-10-02T21:00:09Z}'}),
        ('3 of them come from one alert, probe.', 'app.dashboard.needs.incidents-body-most', {'count': 3, 'alert': 'probe'})])
    check('the source name is a message of its own, taking the source as its argument',
          [(r['text'], r['textKey'], r['textParams']) for r in (inc, alr, agt, rev)],
          [('Incidents', 'app.dashboard.needs.section', {'source': 'incidents'}), ('Alerts', 'app.dashboard.needs.section', {'source': 'alerts'}),
           ('Agents', 'app.dashboard.needs.section', {'source': 'agents'}), ('Platform review', 'app.dashboard.needs.section', {'source': 'reviews'})])
    check('alerts: the card line says what the stat card cannot: what the one alert watches (the chip names it), never "1 of 3" again', (alr['body'], alr['bodyKey'], alr['bodyParams']), ('', 'app.dashboard.needs.alerts-firing-body', {'name': 'Probe failing', 'hasMore': 'no', 'more': 0, 'what': ''}))
    check('alerts: the names are a message (three, then how many more)', (alr['detail'], alr['detailKey'], alr['detailParams']),
          (alr['detail'], 'app.dashboard.needs.names', {'names': alr['detail'], 'more': 0}))
    check('agents: the gap text, and the tool servers beside it, are the arguments',
          (agt['titleKey'], agt['bodyKey'], agt['bodyParams']['hasNa'], agt['bodyParams']['na']),
          ('app.dashboard.needs.agents-gaps-title', 'app.dashboard.needs.agents-gaps-body-one', 'yes', 1))
    check('agents: one gap is a CODE the catalog words (never English as an argument)', agt['bodyParams']['gap'], 'unroutedNoAllow')
    check('reviews: the count of those decided is the body\'s argument, the open change requests the detail\'s',
          (rev['titleKey'], rev['bodyKey'], rev['bodyParams'], rev['detailKey'], rev['detailParams']['hasPr'], rev['detailParams']['pr']),
          ('app.dashboard.needs.reviews-title', 'app.dashboard.needs.reviews-body', {'decided': 2}, 'app.dashboard.needs.reviews-detail', 'yes', 1))
    pie = resolved('dashboard-needs-by-source', 'PieChart', out)
    check('the donut\'s legend words each source that is in it by the same message as the card footers (the data keeps the raw name)',
          [(l['value'], l['label'], l['labelKey'], l['labelParams']['source']) for l in pie['legendLabels']],
          [e for e in [('Incidents', 'Incidents', 'app.dashboard.needs.section', 'incidents'), ('Alerts', 'Alerts', 'app.dashboard.needs.section', 'alerts'),
           ('Agents', 'Agents', 'app.dashboard.needs.section', 'agents'), ('Platform review', 'Platform review', 'app.dashboard.needs.section', 'reviews'),
           ('Compositions', 'Compositions', 'app.dashboard.needs.section', 'compositions'), ('Clusters', 'Clusters', 'app.dashboard.needs.section', 'clusters')] if e[0] in {d['source'] for d in pie['data']}])
    check('the colours (what the legend is drawn from) are only for the sources in the donut', sorted(pie['colorMap']), sorted(d['source'] for d in pie['data']))
    check('the legend lists only the sources that exist (six words for one source made the legend page)', len(pie['legendLabels']), len(pie['data']))
    check('...and every source name in the data has an entry', sorted(set(d['source'] for d in pie['data']) - {l['value'] for l in pie['legendLabels']}), [])
    tiles = resolved('dashboard-strip', 'Listy', out)['dataSource']
    check('the tiles\' captions are messages with their numbers', [(t['detail'], t.get('detailKey'), t.get('detailParams')) for t in tiles][:5], [
        ('from 2 alerts', 'app.dashboard.strip.detail-incident-alerts', {'count': 2}),
        ('of 3', 'app.dashboard.strip.detail-of', {'total': 3}),
        ('of 3 agents', 'app.dashboard.strip.detail-of-agents', {'total': 3}),
        ('review proposals', 'app.dashboard.strip.detail-reviews', None),
        ('of 82', 'app.dashboard.strip.detail-of', {'total': 82})])
    check('the health summary is a message: how many in all (paused is a tile of its own, so the header no longer says it)',
          (out['health']['summary'], out['health']['summaryKey'], out['health']['summaryParams']),
          ('82 in all', 'app.dashboard.health.summary', {'hasPaused': 'no', 'paused': 1, 'total': 82}))
    q = out['quiet']
    check('the closing line says nothing the Health card beside it says (Ready, drifting, paused): the English literal, then the one message with a flag and a number per clause',
          (q['text'].startswith('The rest is fine: 2 alerts OK'), q['textKey'], q['textParams']['lead'], q['textParams']['hasReady'], q['textParams']['hasPaused'], q['textParams']['hasDrift'], q['textParams']['hasNoComps']),
          (True, 'app.dashboard.quiet.line', 'rest', 'no', 'no', 'no', 'no'))
    check('no pages open to the caller: that sentence has its own key', inbox(gates={g: False for g in ALL_GATES})['quiet']['textKey'], 'app.dashboard.quiet.no-pages')
    # a failed read says it could not be read, naming its source as an argument
    failed = inbox(errors={'incidentsError': [{'code': 500, 'message': 'boom'}]})
    row = next(r for r in failed['needs']['rows'] if r['source'] == 'incidents')
    check('a failed read: the source is the argument, the tag is Not read', (row['titleKey'], row['titleParams'], row['tagKey']),
          ('app.dashboard.needs.unread-title', {'source': 'incidents'}, 'app.dashboard.needs.tag-not-read'))


# --- 8c. Open issues as every overview page's list ------------------------------------------------------
def needs_list(out):
    card = resolved('dashboard-needs-list', 'Card', out)
    chips = resolved('dashboard-needs-state-chips', 'Listy', out)['dataSource']
    cards_w = resolved('dashboard-needs-cards', 'Listy', out)
    return {'kids': [i['resourceRefId'] for i in card['items']],
            'chips': [(c['label'], c['count'], c['active'], c['route']) for c in chips],
            'titles': [r['primaryText'] for r in rows(cards_w['itemTemplate'], cards_w['dataSource'])],
            'table': [[c['stringValue'] for c in r] for r in resolved('dashboard-needs-table', 'Table', out)['dataSource']],
            'by_source': [(d['source'], d['count']) for d in resolved('dashboard-needs-by-source', 'PieChart', out)['data']],
            'empty': resolved('dashboard-needs-empty', 'Paragraph', out)['text'],
            'count': out['needs']['count']}


@case('Open issues: chips, Summary and Full list')
def _():
    got = needs_list(inbox())
    check('All by default, then each state an item is in, counting items', got['chips'], [
        ('All', 4, True, '/dashboard'), ('Faults', 3, False, '/dashboard?state=fault'), ('To do', 1, False, '/dashboard?state=todo')])
    check('Summary by default: the state chips, then the cards', got['kids'], ['dashboard-needs-state-chips', 'dashboard-needs-cards'])
    card = named(DASH, 'Card', 'dashboard-needs-list')['spec']['widgetData']
    seg = named(DASH, 'Segmented', 'dashboard-needs-view')['spec']['widgetData']
    check('Summary | Full list is the Segmented every overview page has, top right of the card',
          (card['title'], card['extraRefId'], seg['queryParam'], seg['defaultValue'], [(o['value'], o['label']) for o in seg['options']]),
          ('Open issues', 'dashboard-needs-view', 'view', 'summary', [('summary', 'Summary'), ('table', 'Full list')]))
    alerts_seg = named(render('alerts-page'), 'Segmented', 'alerts-view')['spec']['widgetData']
    check('...the same options as /alerts\'', [(o['value'], o['label']) for o in seg['options']],
          [(o['value'], o['label']) for o in alerts_seg['options']])
    check('every option of both views names its label by a key of its own chart',
          ([o.get('labelKey', '').startswith('app.dashboard.') for o in seg['options']],
           [o.get('labelKey', '').startswith('app.alerts.') for o in alerts_seg['options']]),
          ([True, True], [True, True]))
    check('the donut counts the things behind the items, by source (the agents item is a gap and a tool server)', got['by_source'],
          [('Incidents', 5), ('Platform review', 4), ('Agents', 2), ('Alerts', 1)])
    got = needs_list(inbox(extras={'state': 'todo', 'projects': 'team-a'}))
    check('?state=todo: only the work, chip active, routes keep the scope', (got['titles'], got['chips']), (
        ['4 proposals waiting for a decision'],
        # The incidents and the alerts of this fixture are in the platform's namespace, so team-a counts the agents and the reviews.
        [('All', 2, False, '/dashboard?projects=team-a'), ('Faults', 1, False, '/dashboard?projects=team-a&state=fault'),
         ('To do', 1, True, '/dashboard?projects=team-a&state=todo')]))
    check('?state= chooses how the list is drawn, not what is counted', got['count'], 2)
    got = needs_list(inbox(extras={'state': 'fault', 'view': 'table'}))
    check('?view=table: the table, same items, a row opens the page', (got['kids'], [(r[0], r[1], r[2], r[4]) for r in got['table']]), (
        ['dashboard-needs-state-chips', 'dashboard-needs-table'],
        [('5 open incidents', 'Fault', 'Incidents', '/incidents?status=open'), ('1 alert firing', 'Fault', 'Alerts', '/alerts?status=alert'),
         ('1 agent not reachable through the gateway', 'Fault', 'Agents', '/agents')]))
    check('?view=table: the chips keep it', got['chips'][1][3], '/dashboard?state=fault&view=table')
    got = needs_list(inbox(extras={'state': 'warning'}))
    check('a picked state with no item: listed at 0 so it can be left, and said (the literal is the generic sentence, each state has its own catalog key)', ([c for c in got['chips'] if c[0] == 'Warnings'][0], got['titles'], got['kids'], got['empty']),
          (('Warnings', 0, True, '/dashboard?state=warning'), [], ['dashboard-needs-state-chips', 'dashboard-needs-empty'], 'Nothing in this state right now.'))
    got = needs_list(inbox(extras={'state': 'bogus'}))
    check('an unknown state is All', got['chips'][0][2], True)
    got = needs_list(inbox(errors={'incidentsError': [{'message': 'forbidden', 'code': 403}]}))
    check('a failed read is a Warning item', [c for c in got['chips'] if c[0] == 'Warnings'], [('Warnings', 1, False, '/dashboard?state=warning')])


# --- 9. all quiet -----------------------------------------------------------------------------------------
@case('all quiet')
def _():
    out = inbox(raw=QUIET_RAW)
    got = page(out)
    check('all quiet: no Open issues item, no facet', got['body'], ['dashboard-strip', 'dashboard-health'])
    check('all quiet: nothing counted', got['panel'], None)
    check('all quiet with every source read: no sentence (the stat cards say 0), Recent changes under it, the side column beside it', ([(i['resourceRefId'], i['lg']) for i in resolved('dashboard-main', 'Row', out)['items']], slot(out)), ([('dashboard-main-left', 16), ('dashboard-side', 8)], []))
    calm = resolved('dashboard-needs-calm', 'Card', out)
    check('all quiet: the card is the one line, no title, no chips, no view switch', ([i['resourceRefId'] for i in calm['items']], 'title' in calm, 'extraRefId' in calm), (['dashboard-needs-calm-text'], False, False))
    check('all quiet: the line is a catalog message, the English beside it', (lambda w: (w['text'], w['textKey']))(resolved('dashboard-needs-calm-text', 'Paragraph', out)), ('Nothing needs you right now.', 'app.dashboard.needs.calm'))
    check('all quiet with every source read: no "not checked" sentence, and no closing "All quiet" line (Health has the numbers)', ([i['resourceRefId'] for i in resolved('dashboard-needs-calm', 'Card', out)['items']], got['body']), (['dashboard-needs-calm-text'], ['dashboard-strip', 'dashboard-health']))
    # THE LINE IS TRUE ONLY WHEN EVERY SOURCE WAS READ: an agent gateway that was not checked, or a failed read, is named.
    nc = copy.deepcopy(out)
    nc['agents']['gatewayKnown'] = False
    check('the calm line is placed ONLY when something was not checked (every source read: it would repeat the 0s of the stat cards)', (slot(out), slot(nc)), ([], ['dashboard-needs-calm']))
    check('all quiet but the gateway was not checked: "in what could be checked", and the sentence naming it', ([i['resourceRefId'] for i in resolved('dashboard-needs-calm', 'Card', nc)['items']], resolved('dashboard-needs-calm-text', 'Paragraph', nc)['textKey'], resolved('dashboard-needs-calm-unchecked', 'Paragraph', nc)['textParams']),
          (['dashboard-needs-calm-text', 'dashboard-needs-calm-unchecked'], 'app.dashboard.needs.calm-partial', {'incidents': 'no', 'alerts': 'no', 'gateway': 'yes', 'reviews': 'no', 'compositions': 'no', 'clusters': 'no'}))
    check('all quiet: no donut (its card is hidden)', resolved('dashboard-needs-by-source-card', 'Card', out)['hidden'], True)
    check('all quiet: the strip is neutral', [t[3] for t in got['strip']], [None] * 5)
    check('all quiet: nothing is highlighted', got['strip_hl'], [False] * 5)
    check('all quiet: the calm line', got['quiet'],
          'All quiet: 2 alerts OK · 2 blueprints Ready · 2 of 2 agents registered at the gateway · '
          'no open incident · no proposal waiting for a decision.')
    check('all quiet: the prompt says so per source', 'no open incident; no alert firing (2 of 2 OK)' in got['ask'][1], True)


# --- 10. Recent changes -------------------------------------------------------------------------------------
def recent_changes(dict_):
    spec = named(DASH, 'RESTAction', 'dashboard-recent-changes')['spec']
    st = next(s for s in spec['api'] if s['name'] == 'recent')
    iterations = jq(st['dependsOn']['iterator'], dict_)
    out = jq(spec['filter'], dict_)
    return iterations, out, recent_card(out)


def recent_card(out):
    """The side card: its header, what it holds, the lines, the link and the sentence."""
    card = resolved('dashboard-recent', 'Card', out)
    lst = resolved('dashboard-recent-list', 'Listy', out)
    return {'extra': card['extraKey'], 'kids': [i['resourceRefId'] for i in card['items']],
            'lines': [(r['description'], r['who']) for r in lst['dataSource']],
            'keys': [(r['descriptionKey'], r['descriptionParams']) for r in lst['dataSource']],
            'hrefs': [r['href'] for r in lst['dataSource']], 'navigateTo': lst['itemTemplate'].get('navigateTo'),
            'footer': (lst['footer'], lst['footerNavigateTo'], lst['footerKey'], lst['footerParams']),
            'note': (resolved('dashboard-recent-note', 'Paragraph', out)['textKey'], resolved('dashboard-recent-note', 'Paragraph', out)['type'])}


def ch_rows(n, total):
    return {'meta': [], 'rows': n, 'data': [
        {'ts_ms': str(1762990000000 + i * 60000), 'scope': 'github.com/krateo-platformops/snowplow/audit', 'usr': 'admin',
         'act': 'call', 'method': 'PATCH', 'res': 'compositions', 'kind': '', 'grp': 'composition.krateo.io',
         'name': f'c{i}', 'ns': NS, 'outcome': 'success', 'server': '', 'matched': total} for i in range(n)]}


@case('Recent changes')
def _():
    it, out, c = recent_changes({'namespaces': nsl([]), 'allNamespaces': False})
    check('no audit access: no ClickHouse call', it, [])
    check('no audit access: one sentence saying so, in the header too', (c['kids'], c['extra'], c['note'][0]),
          (['dashboard-recent-note'], 'app.dashboard.recent.extra-not-shared', 'app.dashboard.recent.note-not-shared'))
    # NO ANSWER IS NOT A NO: the access stages FAILED is not "not shared with you". It is the failed note (a warning), and no call is made.
    # Controls: an explicit no from the apiserver (a 403 or 404 on a stage) is still "not shared", so the case does tell the two apart.
    for label, extra in (('the namespaces stage failed', {'namespaces': None, 'allNamespaces': False, 'namespacesError': [{'code': 500}]}),
                         ('the cluster-scope check failed', {'namespaces': [], 'allNamespaces': None, 'allNamespacesError': [{'code': 500}]}),
                         ('both stages gave nothing and no error', {})):
        extra = {k: v for k, v in extra.items() if v is not None}
        it, out, c = recent_changes(extra)
        check(f'{label}: no call, the failed note, never "not shared"', (it, c['extra'], c['note'][0], c['note'][1]),
              ([], 'app.dashboard.recent.extra-failed', 'app.dashboard.recent.note-failed', 'warning'))
    for label, extra in (('a 403 on the namespaces stage', {'namespaces': [], 'allNamespaces': False, 'namespacesError': [{'code': 403}]}),
                         ('a 404 on the cluster-scope check', {'namespaces': [], 'allNamespacesError': [{'code': 404}], 'namespacesError': None})):
        extra = {k: v for k, v in extra.items() if v is not None}
        it, out, c = recent_changes(extra)
        check(f'{label} is an answer: still "not shared"', (c['extra'], c['note'][0]), ('app.dashboard.recent.extra-not-shared', 'app.dashboard.recent.note-not-shared'))
    it, out, c = recent_changes({'namespaces': nsl([NS]), 'allNamespaces': False, 'recent': ch_rows(8, 12)})
    check('namespace access: one call, narrowed, successful writes only', [(i['all'], i['acc'], i['r'], i['oc']) for i in it], [(False, [NS], '7d', 'success')])
    check('twelve this week, eight read: the eight lines, then See all to /audit', (c['extra'], c['kids'], len(c['lines']), c['footer']),
          ('app.dashboard.recent.extra-window', ['dashboard-recent-list'], 8, ('All changes →', '/audit?range=7d', 'app.dashboard.recent.footer-count', {'count': 12})))
    check('the sentence is the catalog\'s: key, then who, verb and target as arguments (never a pre-rendered English sentence alone)', c['keys'][0],
          ('app.dashboard.recent.change', {'actor': 'user', 'user': 'admin', 'verb': 'update', 'target': 'compositions/c0'}))
    what, who = c['lines'][0]
    check('a line names who did it first, then the action and target; then where and when (a {moment:} token, the reader\'s own time)', (what, who[:len(f'{NS} · ')], (lambda t: re.fullmatch(r'\{moment:\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\}', t) is not None)(who[len(f'{NS} · '):])),
          ('admin Update compositions/c0', f'{NS} · ', True))
    it, out, c = recent_changes({'namespaces': nsl([]), 'allNamespaces': True, 'recent': ch_rows(3, 3)})
    check('cluster-wide: no namespace predicate', [i['all'] for i in it], [True])
    check('three this week: the list still ends with All changes', (c['footer'][0], c['footer'][2]), ('All changes →', 'app.dashboard.recent.footer-all'))
    it, out, c = recent_changes({'namespaces': nsl([NS]), 'allNamespaces': False, 'recentError': ['connection refused']})
    check('ClickHouse failed: said, as a warning, not an empty week', (c['extra'], c['kids'], c['note']),
          ('app.dashboard.recent.extra-failed', ['dashboard-recent-note'], ('app.dashboard.recent.note-failed', 'warning')))
    it, out, c = recent_changes({'namespaces': nsl([NS]), 'allNamespaces': False, 'recent': ch_rows(0, 0)})
    check('an empty week: said', (c['kids'], c['note']), (['dashboard-recent-note'], ('app.dashboard.recent.note-empty', 'secondary')))
    # Called and nothing came back, with no error either (no Secret clickhouse-portal-endpoint on the
    # cluster, kind 2026-12-03): a failed read, never an empty week.
    it, out, c = recent_changes({'namespaces': nsl([NS]), 'allNamespaces': False})
    check('called, no answer and no error: could not be read, not an empty week', (c['extra'], c['note'][1]), ('app.dashboard.recent.extra-failed', 'warning'))
    # The producer records `-` as the name when the request path has none (every create): the line
    # reads the resource alone, never "tickets/-" (live check on the demo cluster, 2026-11-14).
    created = ch_rows(2, 2)
    created['data'][0].update({'method': 'POST', 'res': 'tickets', 'grp': 'servicedesk.krateo.io', 'name': '-'})
    created['data'][1].update({'method': 'POST', 'res': 'tickets', 'grp': 'servicedesk.krateo.io', 'name': ''})
    _, out, c = recent_changes({'namespaces': nsl([NS]), 'allNamespaces': False, 'recent': created})
    check('a create with no name: the resource alone, no "/-"', [w for w, _ in c['lines']], ['admin Create tickets', 'admin Create tickets'])
    # A line opens /audit on the same 7 days, narrowed to that change (portal review, 2026-12-03: the
    # lines were not clickable). With no name, the search is the resource; a controller's write is
    # /audit's "(none)" user; a name with a space or a slash is encoded.
    check('a create with no name: its line searches /audit for the resource', c['hrefs'][0],
          f'/audit?range=7d&auditOutcome=success&auditNamespace={NS}&auditUser=admin&q=tickets')
    it, out, c = recent_changes({'namespaces': nsl([NS]), 'allNamespaces': False, 'recent': ch_rows(8, 12)})
    check('every line is a link', c['navigateTo'], '{href}')
    check('a line opens /audit narrowed to its change', c['hrefs'][0],
          f'/audit?range=7d&auditOutcome=success&auditNamespace={NS}&auditUser=admin&q=c0')
    odd = ch_rows(1, 1)
    odd['data'][0].update({'usr': '', 'ns': '', 'name': 'a b/c'})
    _, out, c = recent_changes({'namespaces': nsl([]), 'allNamespaces': True, 'recent': odd})
    check('a controller\'s cluster-scoped write: "(none)" user, no namespace, the name encoded', c['hrefs'][0],
          '/audit?range=7d&auditOutcome=success&auditUser=%28none%29&q=a%20b%2Fc')
    # A selection with nothing valid in it makes no call on purpose: an empty week, never "could not be read".
    _, out, c = recent_changes({'namespaces': nsl([NS]), 'allNamespaces': False, 'projects': 'Bad Name'})
    check('a selection with nothing valid: the empty note, not the failed one', (c['extra'], c['kids'], c['note']),
          ('app.dashboard.recent.extra-window', ['dashboard-recent-note'], ('app.dashboard.recent.note-empty', 'secondary')))
    # THE TENANT RIDES THE LINK: See all opens /audit on the same tenant (one plain Namespace also narrows the page's own filter).
    for label, projects, want in [('no tenant', None, '/audit?range=7d'), ('one tenant', 'shop', '/audit?range=7d&projects=shop&auditNamespace=shop'),
                                  ('two tenants', 'shop,team-a', '/audit?range=7d&projects=shop%2Cteam-a'), ('the platform', '~platform', '/audit?range=7d&projects=~platform')]:
        d = {'namespaces': nsl([NS]), 'allNamespaces': False, 'recent': ch_rows(8, 12)}
        if projects is not None:
            d['projects'] = projects
        _, out, c = recent_changes(d)
        check(f'{label}: the footer link', c['footer'][1], want)
    column = resolved('dashboard-main-left', 'Flex', {'available': False})['items']
    check('Recent changes is the card of the main column after Open issues and its calm line', [i['resourceRefId'] for i in column][2:3], ['dashboard-recent'])


# --- 10b. the ClickHouse request, as snowplow dials it ---------------------------------------------
# The SQL, written out independently of _audit.tpl's defines (test-audit-page.py's POP and DRY).
POP = ("(ScopeName IN ('github.com/krateo-platformops/snowplow/audit', 'rest-dynamic-controller/audit', "
       "'github.com/krateo-platformops/rest-dynamic-controller/audit', "
       "'github.com/krateo-platformops/identity-lifecycle/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/access-review/audit', "
       "'github.com/krateo-agentiko/agentgateway-policies/cert-replay-hop/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/idp', 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit') OR "
       "(ScopeName = 'github.com/krateo-platformops/authn/audit' AND LogAttributes['krateo.action'] IN "
       "('authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc', 'grant.exchange')))")
_RID = "LogAttributes['krateo.audit.request_id']"
_PH = "LogAttributes['krateo.audit.record_phase']"
_AK = "if(LogAttributes['krateo.audit.affected_user.uid'] != '', LogAttributes['krateo.audit.affected_user.uid'], LogAttributes['krateo.audit.affected_user.name'])"
# Which records count (portal#1058), written out here independently of the chart's define.
_EV = "LogAttributes['krateo.audit.source_event.id']"
# The identity provider's sign-in the platform's own sign-in already shows, written out independently of the chart (test-audit-page.py's IDP_SHOWN).
_IDP = 'github.com/krateo-platformops/identity-lifecycle/audit/idp'
_H, _C = "LogAttributes['krateo.audit.identity_provider.session_sha256']", "LogAttributes['krateo.audit.identity_provider.client_id']"
_R, _T = "LogAttributes['krateo.audit.identity_provider.realm']", 'toUnixTimestamp64Milli(Timestamp)'
_WRITTEN = ("if(LogAttributes['krateo.audit.record_phase'] = 'intent', 'started', "
            "if(LogAttributes['krateo.audit.outcome'] != '', LogAttributes['krateo.audit.outcome'], LogAttributes['outcome']))")
# A refused emergency request is written as a success of the refusal: it reads as no outcome (test-audit-page.py's OUTCOME).
_DECISION = ("if(LogAttributes['krateo.action'] != 'accessrequest.decision', '', if(LogAttributes['krateo.audit.decision'] != '', LogAttributes['krateo.audit.decision'], "
             "if(Body = 'access request approved', 'approved', if(Body = 'access request rejected', 'rejected', ''))))")
_OC = f"if(((ScopeName = 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit' AND LogAttributes['krateo.action'] = 'grant.deny') OR (ScopeName = 'github.com/krateo-platformops/identity-lifecycle/audit' AND {_DECISION} = 'rejected')) AND {_WRITTEN} = 'success', 'none', {_WRITTEN})"
_ACT = "LogAttributes['krateo.action']"
_AUTHN_ACTS = "'authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc'"
_AUTHN = 'github.com/krateo-platformops/authn/audit'
# ONE PASS reads both lookups (the results and group intents of an id, the sign-ins the platform already shows) in one scalar of three arrays, written out here
# independently of the chart (audit.sql.links, as test-audit-page.py's LINKS).
_PAIRED = "'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/identity-lifecycle/audit'"
# what names one change: in the controllers' scope the id AND the action (an expiry and the deletion after it share an id), else the id alone (audit.attr.changeId)
_CHANGE = f"if(ScopeName = 'github.com/krateo-platformops/identity-lifecycle/audit', concat({_RID}, '|', LogAttributes['krateo.action']), {_RID})"
_LINKS = ("(SELECT arrayConcat(a, arrayMap(x -> concat(x.1, '|', toString(x.2)), arrayFilter((x, i) -> s[i + 1].1 = x.1, s, arrayEnumerate(s)))), g, h FROM (SELECT groupArrayArray(res_ids) AS a, arraySort(arrayDistinct(groupArrayArray(res_at))) AS s, groupArrayArray(gint_ids) AS g, groupArrayArray(hidden) AS h FROM (SELECT hh, cc, groupArrayIf(rid, is_res) AS res_ids, groupArrayIf(tuple(rid, tns), is_res AND sc = 'github.com/krateo-platformops/identity-lifecycle/audit') AS res_at, groupArrayIf(rid, is_gint) AS gint_ids, groupArrayIf(tuple(tms, rr, ee), is_idp) AS idps, groupArrayIf(tms, is_authn) AS atimes, "
          "arrayMap(i -> sipHash128(i.1, hh, cc, i.2, i.3), arrayFilter(i -> arrayExists(x -> x >= i.1 - 60000 AND x <= i.1 + 600000, atimes), idps)) AS hidden FROM (SELECT tms, tns, sc, hh, cc, rr, ee, rid, "
          f"(sc = '{_IDP}' AND act = 'idp.signin' AND oc = 'success') AS is_idp, (sc = '{_AUTHN}' AND act IN ({_AUTHN_ACTS}) AND oc = 'success') AS is_authn, (sc IN ({_PAIRED}) AND ph = 'result') AS is_res, "
          f"(sc IN ({_PAIRED}) AND ph = 'intent' AND startsWith(act, 'group.')) AS is_gint FROM (SELECT {_T} AS tms, toUnixTimestamp64Nano(Timestamp) AS tns, ScopeName AS sc, {_ACT} AS act, {_OC} AS oc, {_H} AS hh, {_C} AS cc, {_R} AS rr, {_EV} AS ee, {_CHANGE} AS rid, {_PH} AS ph "
          f"FROM krateo_audit WHERE Timestamp > now() - INTERVAL 7 DAY - INTERVAL 1 MINUTE AND ((ScopeName IN ('{_IDP}', '{_AUTHN}') AND {_ACT} IN ('idp.signin', {_AUTHN_ACTS}) AND {_H} != '' AND {_C} != '') "
          f"OR (ScopeName IN ({_PAIRED}) AND {_RID} != '' AND Timestamp > now() - INTERVAL 7 DAY AND ({_PH} = 'result' OR ({_PH} = 'intent' AND startsWith({_ACT}, 'group.'))))))) GROUP BY hh, cc)))")
# Which records count (portal#1058) and the sign-in the platform already shows (test-audit-page.py's COUNTED and IDP_SHOWN).
POP = POP + (f" AND (ScopeName NOT IN ({_PAIRED}) OR {_RID} = '' OR {_PH} NOT IN ('intent', 'result') OR (if({_PH} = 'intent', {_CHANGE}, concat({_CHANGE}, '|', toString(toUnixTimestamp64Nano(Timestamp)))) NOT IN (SELECT arrayJoin(tupleElement({_LINKS}, 1))) "
             f"AND ({_PH} = 'result' OR startsWith(LogAttributes['krateo.action'], 'group.') OR {_RID} NOT IN (SELECT arrayJoin(tupleElement({_LINKS}, 2))))))")
_IDP_SHOWN = (f"(ScopeName != '{_IDP}' OR {_ACT} != 'idp.signin' OR {_OC} != 'success' OR {_H} = '' OR {_C} = '' OR "
              f"sipHash128({_T}, {_H}, {_C}, {_R}, {_EV}) NOT IN (SELECT arrayJoin(tupleElement({_LINKS}, 3))))")
POP = POP + " AND " + _IDP_SHOWN
_DK = (f"if({_RID} != '', concat({_RID}, '|', {_PH}, '|', LogAttributes['krateo.action'], '|', {_AK}), "
       f"if({_EV} != '', concat('idp|', {_R}, '|', {_EV}, '|', LogAttributes['krateo.action']), '')), if({_RID} != '' OR {_EV} != '', 0, _part_index), if({_RID} != '' OR {_EV} != '', 0, _part_offset)")
DRY = "(LogAttributes['krateo.audit.dry_run'] = 'true' OR endsWith(LogAttributes['krateo.action'], '.dryRun'))"
SELECT = ("SELECT toUnixTimestamp64Milli(Timestamp) AS ts_ms, ScopeName AS scope, LogAttributes['user.name'] AS usr, "
          "LogAttributes['krateo.action'] AS act, LogAttributes['http.request.method'] AS method, LogAttributes['krateo.audit.verb'] AS verb, "
          "LogAttributes['k8s.resource.resource'] AS res, LogAttributes['k8s.resource.kind'] AS kind, "
          "LogAttributes['k8s.resource.group'] AS grp, LogAttributes['k8s.resource.name'] AS name, "
          "LogAttributes['k8s.namespace.name'] AS ns, LogAttributes['outcome'] AS outcome, "
          "LogAttributes['server.address'] AS server, count() OVER () AS matched FROM krateo_audit WHERE ")


# Only writes that happened, and not Agentiko's own AuditRecord of a write (live check, 2026-11-14).
OUTCOME = _OC      # audit-page's audit.attr.outcome: pam writes only the new key
SUCCESS = f" AND {OUTCOME} = 'success'"
NOT_AUDIT = (" AND NOT (LogAttributes['k8s.resource.group'] = 'audit.krateo.io'"
             " AND LogAttributes['k8s.resource.resource'] = 'auditrecords')")
# Nor an access review, which asks a question and stores nothing (portal UX review, 2026-11-21: most of a
# week's "changes" were the portal's own permission checks). Kubernetes' six review resources, by name.
NOT_REVIEWS = (" AND LogAttributes['k8s.resource.resource'] NOT IN ('selfsubjectaccessreviews', 'subjectaccessreviews',"
               " 'localsubjectaccessreviews', 'selfsubjectrulesreviews', 'tokenreviews', 'selfsubjectreviews')")
# A read is not a change: GET and HEAD are left out of the strip (/audit keeps them).
NOT_READS = " AND LogAttributes['http.request.method'] NOT IN ('GET', 'HEAD')"
# A record the page's own lookups leave (krateo.action `restaction`: a POST snowplow records as a Create with no Kubernetes object) is not a change to
# anything; a restaction record that names an object stays, and a real write through /call (action `call`, even one by generateName: a resource and no name) too.
RES = "if(LogAttributes['krateo.audit.object_ref.resource'] != '', LogAttributes['krateo.audit.object_ref.resource'], LogAttributes['k8s.resource.resource'])"
KIND = "if(LogAttributes['krateo.audit.object_ref.kind'] != '', LogAttributes['krateo.audit.object_ref.kind'], LogAttributes['k8s.resource.kind'])"
NOT_LOOKUPS = f" AND NOT (LogAttributes['krateo.action'] = 'restaction' AND {RES} = '' AND {KIND} = '')"


@case('Recent changes: the request snowplow dials')
def _():
    st = next(s for s in named(DASH, 'RESTAction', 'dashboard-recent-changes')['spec']['api'] if s['name'] == 'recent')
    # The offboarding, access-review, authn, privileged-access and emergency-access trails are on /audit, not in this strip of the latest changes (the population holds them; this list takes them out).
    tail = NOT_LOOKUPS + " AND ScopeName NOT IN ('github.com/krateo-platformops/identity-lifecycle/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/access-review/audit', 'github.com/krateo-platformops/authn/audit', 'github.com/krateo-agentiko/agentgateway-policies/cert-replay-hop/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/idp', 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit') ORDER BY Timestamp DESC LIMIT 1 BY " + _DK + " LIMIT 8 FORMAT JSON"
    for label, item, access in [
            ('two namespaces', {'namespaces': nsl(['team-a', NS]), 'allNamespaces': False}, " AND ScopeName != 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit' AND LogAttributes['k8s.namespace.name'] IN ('%s', 'team-a') AND Timestamp >= toDateTime64(%d, 9) AND arrayExists((n, s) -> LogAttributes['k8s.namespace.name'] = n AND Timestamp >= toDateTime64(s, 9), ['%s','team-a'], [%d,%d])" % (NS, NS_SINCE, NS, NS_SINCE, NS_SINCE)),
            ('cluster-wide', {'namespaces': nsl([]), 'allNamespaces': True}, '')]:
        elems = jq(st['dependsOn']['iterator'], item)
        check(f'{label}: one iteration', len(elems), 1)
        path = spath.render(st['path'], elems[0])
        check(f'{label}: a ClickHouse query', path.startswith('/?query='), True)
        once = urllib.parse.unquote(path[len('/?query='):])
        check(f'{label}: no escape survives one decode (not encoded twice)', re.search(r'%[0-9A-Fa-f]{2}', once), None)
        check(f'{label}: the SQL', once, SELECT + POP + ' AND Timestamp > now() - INTERVAL 7 DAY AND NOT ' + DRY + access + SUCCESS + NOT_AUDIT + NOT_REVIEWS + NOT_READS + tail)
    # THE TENANT THE PAGE IS ON: ?projects= narrows the SQL beside the access predicate, never instead of it.
    cluster = {'namespaces': nsl([]), 'allNamespaces': True}
    NSQ = "LogAttributes['k8s.namespace.name']"
    for label, extra, want in [
            ('one tenant, an administrator (cluster-wide access)', {'projects': 'shop'}, f" AND ({NSQ} IN ('shop'))"),
            ('two tenants', {'projects': 'shop,team-a'}, f" AND ({NSQ} IN ('shop', 'team-a'))"),
            ('the platform: its names and its prefixes', {'projects': '~platform'},
             f" AND ({NSQ} IN ('kube-node-lease', 'kube-public', 'kube-system') OR arrayExists(p -> startsWith({NSQ}, p), ['krateo-']))"),
            ('a tenant and the platform', {'projects': 'shop,~platform'},
             f" AND ({NSQ} IN ('kube-node-lease', 'kube-public', 'kube-system', 'shop') OR arrayExists(p -> startsWith({NSQ}, p), ['krateo-']))"),
            ('nothing chosen: as before', {'projects': ''}, '')]:
        elems = jq(st['dependsOn']['iterator'], {**cluster, **extra})
        check(f'{label}: one iteration', len(elems), 1)
        once = urllib.parse.unquote(spath.render(st['path'], elems[0])[len('/?query='):])
        check(f'{label}: the SQL', once, SELECT + POP + ' AND Timestamp > now() - INTERVAL 7 DAY AND NOT ' + DRY + want + SUCCESS + NOT_AUDIT + NOT_REVIEWS + NOT_READS + tail)
    elems = jq(st['dependsOn']['iterator'], {'namespaces': nsl([NS]), 'allNamespaces': False, 'projects': 'shop'})
    once = urllib.parse.unquote(spath.render(st['path'], elems[0])[len('/?query='):])
    check('a person with namespace access: the tenant is added to the access predicate, not in place of it',
          (f" AND {NSQ} IN ('{NS}')" in once, f" AND ({NSQ} IN ('shop'))" in once), (True, True))
    # THE SECURITY RULE OF THIS CARD: the choice never widens what a person may read. A member of team-a who chooses team-b gets a query
    # that holds the access predicate for team-a AND the choice of team-b (an AND of the two, so no row of team-b can come back); a person
    # with no right at all gets no request, whatever they chose.
    elems = jq(st['dependsOn']['iterator'], {'namespaces': nsl(['team-a']), 'allNamespaces': False, 'projects': 'team-b'})
    once = urllib.parse.unquote(spath.render(st['path'], elems[0])[len('/?query='):])
    check('a member of team-a chooses team-b: the SQL holds the access predicate for team-a AND the choice of team-b',
          (f" AND {NSQ} IN ('team-a')" in once, f" AND ({NSQ} IN ('team-b'))" in once, once.count('IN (\'team-b\')'), once.count('IN (\'team-a\')')), (True, True, 1, 1))
    check('a person with no right at all who chooses a tenant: no request', jq(st['dependsOn']['iterator'], {'namespaces': nsl([]), 'allNamespaces': False, 'projects': 'team-b'}), [])
    check('a selection with nothing valid in it makes no call', jq(st['dependsOn']['iterator'], {**cluster, 'projects': 'Bad Name,x_y'}), [])
    check('a name that is not a Namespace name never reaches the SQL', [e['sel'] for e in jq(st['dependsOn']['iterator'], {**cluster, 'projects': "shop,a'b"})], [['shop']])
    # The label way: the Namespaces without the label are the platform's, and a step of the RESTAction lists them. The default has no such
    # step, so there the name is nobody's and a value from the address (?platformNs=) changes nothing. With the label the preset list of
    # names does not apply (tenancy.platformPatterns): the step finds those Namespaces too, as they carry no label.
    asked = {**cluster, 'projects': '~platform', 'platformNs': ['ops']}
    names = ['kube-node-lease', 'kube-public', 'kube-system']
    check('by default platformNs is not read, whatever the address says', [e['sel'] for e in jq(st['dependsOn']['iterator'], asked)], [names])
    steps = named(render('dashboard-page', 'tenancy.tenantsBy=label'), 'RESTAction', 'dashboard-recent-changes')['spec']['api']
    check('with tenantsBy=label a step lists the unlabelled Namespaces', 'platformNs' in [s['name'] for s in steps], True)
    by_label = next(s for s in steps if s['name'] == 'recent')
    check('with tenantsBy=label the platform includes what the step found', [e['sel'] for e in jq(by_label['dependsOn']['iterator'], asked)], [['ops']])


# --- 10c. capacity in use (mockup C6, "One tenant chosen") ---------------------------------------
def quota(name, hard, used=None, ns='team-a'):
    """A ResourceQuota as the apiserver returns it: status.hard mirrors spec.hard once admitted."""
    q = {'metadata': {'name': name, 'namespace': ns}, 'spec': {'hard': dict(hard)}, 'status': {'hard': dict(hard)}}
    if used is not None:
        q['status']['used'] = dict(used)
    return q


OVER_TIME = 'Not measured on this install. The usage collector is off, so there are no figures for an hour, a day or a week.'


def capacity(out):
    """What the capacity card shows for one dashboard-inbox output, or None when it is not placed."""
    if 'dashboard-capacity' not in page(out)['body']:
        return None
    card = resolved('dashboard-capacity', 'Card', out)
    items = [i['resourceRefId'] for i in card['items']]
    note = resolved('dashboard-capacity-note', 'Paragraph', out)
    return {
        'head': (card['title'], card['titleVariant'], card['extra']),
        'items': items,
        'rows': [(i['label'], i['value']) for i in resolved('dashboard-capacity-rows', 'Descriptions', out)['items']]
                if 'dashboard-capacity-rows' in items else None,
        'note': (note['textKey'], note['type']) if 'dashboard-capacity-note' in items else None,
        'over': (named(DASH, 'Paragraph', 'dashboard-capacity-over-time-label')['spec']['widgetData'],
                 named(DASH, 'Paragraph', 'dashboard-capacity-over-time')['spec']['widgetData']['text']),
    }


def cap_out(quotas=None, ns='team-a', errors=None):
    """One resolve scoped to `ns`, its quotas stage served `quotas` (a list of ResourceQuotas)."""
    raw = {'quotas': None if quotas is None else {'items': quotas}}
    return inbox(extras={'projects': ns}, raw=raw, errors=errors)


def ra_defs():
    """The RESTAction filter's own defs (everything before the program's first binding)."""
    f = RA['filter']
    return f[:f.index('((.projects // "") | tostring) as $projects')]


@case('capacity: a used count in the limit\'s unit reaches the widget as a number and a unit, so its decimal mark follows the language')
def _():
    out = cap_out([quota('big', {'pods': '10k', 'persistentvolumeclaims': '1G'}, {'pods': '1500', 'persistentvolumeclaims': '30'})])
    items = {i['labelKey']: i for i in resolved('dashboard-capacity-rows', 'Descriptions', out)['items']}
    pods = items['app.dashboard.capacity.row-pods']
    check('capacity count: 1500 of 10k is 1.5 + k beside the quota\'s own limit text', (pods['value'], pods['valueKey'], pods['valueParams']),
          ('1.5k of 10k', 'app.dashboard.capacity.value-count-scaled', {'limit': '10k', 'used': 1.5, 'usedUnit': 'k'}))
    pvc = items['app.dashboard.capacity.row-volumes']
    check('capacity count: 30 of 1G stays text (it does not reach the unit)', (pvc['value'], pvc['valueKey'], pvc['valueParams']),
          ('30 of 1G', 'app.dashboard.capacity.value-count-text', {'limit': '1G', 'used': '30'}))


@case('capacity: one namespace with a quota')
def _():
    out = cap_out([quota('compute', {'pods': '10', 'requests.cpu': '4', 'requests.memory': '8Gi', 'persistentvolumeclaims': '5'},
                         {'pods': '3', 'requests.cpu': '1500m', 'requests.memory': '3276Mi', 'persistentvolumeclaims': '2'})])
    got = capacity(out)
    check('capacity: placed under the health card', page(out)['body'][page(out)['body'].index('dashboard-health') + 1], 'dashboard-capacity')
    check('capacity: the title, eyebrow, and the extra', got['head'], ('Capacity in use', 'eyebrow', "from the namespace's quota, now"))
    check('capacity: the rows, then Use over time', got['items'],
          ['dashboard-capacity-rows', 'dashboard-capacity-over-time-label', 'dashboard-capacity-over-time'])
    check('capacity: each resource, used of limit, in human units', got['rows'],
          [('Pods', '3 of 10'), ('CPU', '1.5 of 4 cores'), ('Memory', '3.2 GiB of 8 GiB'), ('Volumes (PVCs)', '2 of 5')])
    # Every row carries its catalog keys beside the English literal (the keys of request 363, and the count text of request 443).
    check('capacity: each row reaches the widget with its label key, value key and the figures as params',
          [(i['labelKey'], i['valueKey'], i['valueParams']) for i in resolved('dashboard-capacity-rows', 'Descriptions', out)['items']],
          [('app.dashboard.capacity.row-pods', 'app.dashboard.capacity.value-count-text', {'limit': '10', 'used': '3'}),
           ('app.dashboard.capacity.row-cpu', 'app.dashboard.capacity.value-cores', {'hard': 4000, 'used': 1500}),
           ('app.dashboard.capacity.row-memory', 'app.dashboard.capacity.value-bytes', {'hard': 80, 'hardUnit': 'GiB', 'used': 32, 'usedUnit': 'GiB'}),
           ('app.dashboard.capacity.row-volumes', 'app.dashboard.capacity.value-count-text', {'limit': '5', 'used': '2'})])
    check('capacity: each row leads to the quota it is measured against', {i.get('href') for i in resolved('dashboard-capacity-rows', 'Descriptions', out)['items']}, {f"/resources/{out['capacity']['namespace']}/core/v1/resourcequotas/{out['capacity']['rows'][0]['quota']}"})
    check('capacity: Use over time is the fixed sentence, under an eyebrow', got['over'],
          ({'text': 'Use over time', 'textKey': 'app.dashboard.capacity.over-time-label', 'variant': 'eyebrow'}, OVER_TIME))
    check('capacity: the data keeps the numbers in base units', [(r['key'], r['used'], r['hard']) for r in out['capacity']['rows']],
          [('pods', 3, 10), ('cpu', 1.5, 4), ('memory', 3276 * 2**20, 8 * 2**30), ('volumes', 2, 5)])
    # Each resource on its own: a resource no quota limits is left out.
    for key, label, want in (('pods', 'Pods', '0 of 20'), ('requests.cpu', 'CPU', '0 of 1 core'),
                             ('requests.memory', 'Memory', '0 GiB of 2 GiB'), ('persistentvolumeclaims', 'Volumes (PVCs)', '0 of 1')):
        hard = {'pods': '20', 'requests.cpu': '1', 'requests.memory': '2Gi', 'persistentvolumeclaims': '1'}[key]
        one = capacity(cap_out([quota('only', {key: hard, 'services': '4'}, {key: '0', 'services': '1'})]))
        check(f'capacity: only {key} is limited, only its row', one['rows'], [(label, want)])
    # The bare synonyms: `cpu` and `memory` are requests.cpu and requests.memory.
    bare = capacity(cap_out([quota('bare', {'cpu': '2', 'memory': '1G'}, {'cpu': '250m', 'memory': '500M'})]))
    check('capacity: cpu and memory as bare names; decimal G and M read as bytes', bare['rows'],
          [('CPU', '0.25 of 2 cores'), ('Memory', '476.8 MiB of 953.7 MiB')])
    # Several quotas: per resource the tightest hard limit and its own used figure; another
    # namespace's quota (snowplow's cluster-list collapse serves every namespace's) is not this one's.
    several = cap_out([quota('team', {'requests.cpu': '8', 'requests.memory': '4Gi', 'pods': '50'},
                             {'requests.cpu': '3', 'requests.memory': '1Gi', 'pods': '12'}),
                       quota('burst', {'cpu': '2', 'requests.cpu': '3', 'memory': '16Gi'}, {'cpu': '1', 'requests.cpu': '1', 'memory': '1Gi'}),
                       quota('pvc', {'persistentvolumeclaims': '10'}, {'persistentvolumeclaims': '4'}),
                       quota('elsewhere', {'requests.cpu': '1', 'pods': '1'}, {'requests.cpu': '0', 'pods': '0'}, ns='team-b')])
    check('capacity: several quotas, the tightest wins per resource', capacity(several)['rows'],
          [('Pods', '12 of 50'), ('CPU', '1 of 2 cores'), ('Memory', '1 GiB of 4 GiB'), ('Volumes (PVCs)', '4 of 10')])
    check('capacity: each row names the quota it came from', [r['quota'] for r in several['capacity']['rows']], ['team', 'burst', 'team', 'pvc'])
    tie = cap_out([quota('a', {'pods': '10'}, {'pods': '2'}), quota('b', {'pods': '10'}, {'pods': '7'})])
    check('capacity: two quotas with the same limit: the fuller one', capacity(tie)['rows'], [('Pods', '7 of 10')])
    # Units through the whole path.
    units = capacity(cap_out([quota('u', {'requests.cpu': '4000m', 'requests.memory': '1Ti', 'pods': '1k'},
                                    {'requests.cpu': '5m', 'requests.memory': '512Gi', 'pods': '1e2'})]))
    check('capacity: millicores, Ti and Gi, k (a limit of 1k prints 1k) and an exponent', units['rows'],
          [('Pods', '100 of 1k'), ('CPU', '0.005 of 4 cores'), ('Memory', '512 GiB of 1 TiB')])
    # A count in the quota's own short form (portal#605): the limit picks the unit, the used figure follows it.
    big = capacity(cap_out([quota('huge', {'pods': '1G', 'persistentvolumeclaims': '10k', 'requests.cpu': '500m', 'requests.memory': '2Gi'},
                                  {'pods': '30', 'persistentvolumeclaims': '1500', 'requests.cpu': '250m', 'requests.memory': '1Gi'})]))
    check('capacity: 1G pods prints 1G, not 1000000000; 10k volumes; 500m CPU; 2Gi memory', big['rows'],
          [('Pods', '30 of 1G'), ('CPU', '0.25 of 0.5 cores'), ('Memory', '1 GiB of 2 GiB'), ('Volumes (PVCs)', '1.5k of 10k')])
    plain = capacity(cap_out([quota('p', {'pods': '30', 'persistentvolumeclaims': '1234'}, {'pods': '4', 'persistentvolumeclaims': '1000'})]))
    check('capacity: 30 stays 30, 1234 is not rounded to 1.2k', plain['rows'], [('Pods', '4 of 30'), ('Volumes (PVCs)', '1000 of 1234')])
    # One case each: a limit WRITTEN plain stays plain (a person who wrote 1000 never sees a suffix they did not write);
    # one written with a suffix keeps it; one written as an exponent is the only one put in the short form.
    check('capacity: a limit written 1000 stays 1000', capacity(cap_out([quota('w', {'pods': '1000'}, {'pods': '30'})]))['rows'], [('Pods', '30 of 1000')])
    check('capacity: a limit written 1k stays 1k', capacity(cap_out([quota('w', {'pods': '1k'}, {'pods': '30'})]))['rows'], [('Pods', '30 of 1k')])
    check('capacity: a limit written as an exponent is put in the short form', capacity(cap_out([quota('w', {'pods': '1e3'}, {'pods': '30'})]))['rows'], [('Pods', '30 of 1k')])
    reach = capacity(cap_out([quota('r', {'pods': '2G'}, {'pods': '1500M'})]))
    check('capacity: a used figure that reaches the unit is written in it', reach['rows'], [('Pods', '1.5G of 2G')])
    counting = capacity(cap_out([quota('fresh', {'pods': '10'})]))
    check('capacity: a limit not counted yet is said as unknown, never 0', counting['rows'], [('Pods', '— of 10')])


@case('capacity: Kubernetes quantities')
def _():
    # The filter's `include "quantity";` is snowplow's built-in module (the pinned snowplow's copy, on
    # jq's -L): these hold what the card relies on from it. Not here: "1 Gi" (a space before the
    # suffix), which the module reads as 1Gi under jq 1.7 (its tonumber accepts "1 ") and as null under
    # gojq, snowplow's engine; the apiserver never emits it.
    defs = ra_defs()
    cases = [('0', 0), ('7', 7), ('1.5', 1.5), ('.5', 0.5), ('1.', 1), ('+2', 2), ('-1', -1),
             ('100n', 1e-7), ('5u', 5e-6), ('500m', 0.5), ('1500m', 1.5),
             ('1k', 1000), ('2M', 2e6), ('3G', 3e9), ('4T', 4e12), ('5P', 5e15), ('6E', 6e18),
             ('1Ki', 1024), ('1Mi', 2**20), ('2Gi', 2 * 2**30), ('1.5Gi', 1.5 * 2**30), ('1Ti', 2**40), ('1Pi', 2**50), ('1Ei', 2**60),
             ('1e3', 1000), ('1E3', 1000), ('2e-3', 0.002), ('1E', 1e18),
             ('100M', 1e8), ('100m', 0.1),          # case is load-bearing
             ('1K', 1000),                           # the module's one hand-written variant
             (' 2Gi ', 2 * 2**30), ('1KiB', None), ('Gi', None), ('abc', None), ('', None), (None, None), (True, None), (12, 12)]
    got = jq(defs + ' [ .[] | quantity ]', [c[0] for c in cases])
    for (text, want), value in zip(cases, got):
        ok = value == want if want is None or value is None else abs(value - want) <= abs(want) * 1e-12
        check(f'qty {text!r}', value if not ok else want, want)
    counts = jq(defs + ' [ .[] | (countUnit) as $u | countIn($u) ]', [0, 30, 999, 1000, 1234, 10000, 1500000, 1e9, 2.5e9, 3e12])
    check('counts: the largest SI suffix the number is an exact whole of, else plain', counts,
          ['0', '30', '999', '1k', '1234', '10k', '1.5M', '1G', '2.5G', '3T'])
    cores = jq(defs + ' [ .[] | coresText ]', [0, 0.0004, 0.005, 0.05, 0.25, 1.5, 4, 1.234])
    check('cores: two decimals, three under a tenth, never a false 0', cores,
          ['0', '< 0.001', '0.005', '0.05', '0.25', '1.5', '4', '1.23'])
    sizes = jq(defs + ' [ .[] | bytesIn(bytesUnit) ]',
               [500, 1024, 1536, 512 * 2**20, 3276 * 2**20, 8 * 2**30, 1023.96 * 2**20, 3 * 2**40])
    check('bytes: the largest binary unit that reads as 1 or more, one decimal', sizes,
          ['500 B', '1 KiB', '1.5 KiB', '512 MiB', '3.2 GiB', '8 GiB', '1 GiB', '3 TiB'])


@case('capacity: no quota')
def _():
    for label, quotas in (('no ResourceQuota', []),
                          ("only another namespace's (the cluster-list collapse)", [quota('x', {'pods': '1'}, {'pods': '0'}, ns='team-b')])):
        got = capacity(cap_out(quotas))
        check(f'no quota, {label}: one sentence, no rows', (got['items'], got['rows'], got['note']),
              (['dashboard-capacity-note', 'dashboard-capacity-over-time-label', 'dashboard-capacity-over-time'], None,
               ('app.dashboard.capacity.note-none', 'secondary')))
        check(f'no quota, {label}: Use over time still said', got['over'][1], OVER_TIME)
    other = capacity(cap_out([quota('objects', {'services': '10', 'configmaps': '50'}, {'services': '2', 'configmaps': '9'})]))
    check('a quota on none of the four: said, not "no quota"', other['note'],
          ('app.dashboard.capacity.note-unlimited', 'secondary'))


@case('capacity: a failed read')
def _():
    status = {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'reason': 'Forbidden', 'code': 403,
              'message': 'resourcequotas is forbidden: User "cyberjoker" cannot list resource "resourcequotas" in API group "" in the namespace "team-a"'}
    BARE = 'Get "https://10.0.0.1/api/v1/namespaces/team-a/resourcequotas": dial tcp 10.0.0.1:443: i/o timeout'
    for label, err, want in (
            ('refused (the apiserver Status)', [status], 'forbidden (HTTP 403)'),
            ('a non-2xx envelope: the code, never the body', [{'code': 502, 'message': '<html><body>Bad gateway ' + 'x' * 2000}],
             'HTTP 502'),
            ('a bare message: its first line, short', [BARE + '\n' + 'y' * 500],
             BARE[:79] + '…')):
        out = cap_out(None, errors={'quotasError': err})
        got = capacity(out)
        check(f'failed, {label}: the reason, as a warning, no rows', (got['note'], got['rows']), (('app.dashboard.capacity.note-failed', 'warning'), None))
        check(f'failed, {label}: never "no quota"', out['capacity']['state'], 'failed')
    # A read that recorded an error AND served a list (an iterator that half-failed) is still failed.
    half = cap_out([quota('compute', {'pods': '10'}, {'pods': '1'})], errors={'quotasError': [status]})
    got = capacity(half)
    check('failed with a partial answer: still failed, no rows', (got['note'], got['rows']),
          (('app.dashboard.capacity.note-failed', 'warning'), None))


@case('capacity: zero or several namespaces, no card')
def _():
    for label, extras in (('no scope', {}), ('an empty scope', {'projects': ''}), ('two namespaces', {'projects': 'team-a,team-b'}),
                          ('one namespace and a trailing comma', {'projects': 'team-a,'}), ('not a namespace name', {'projects': 'Team_A'})):
        out = inbox(extras=extras, raw={'quotas': {'items': [quota('compute', {'pods': '10'}, {'pods': '1'})]}})
        check(f'{label}: no capacity, no card', (out['capacity'], 'dashboard-capacity' in page(out)['body']), (None, False))


# --- 10d. remote deploy: the clusters and the compositions placed on them -------------------------------
def target(name, ns=NS, conn='Healthy', ready='True', reason='Available', msg='', since='2026-11-30T10:00:00Z', version='v1.36.1'):
    status = {'conditions': [{'type': 'Ready', 'status': ready, 'reason': reason, 'message': msg, 'lastTransitionTime': since}]} if ready else {'conditions': []}
    if conn:
        status['connectionStatus'] = conn
    if version:
        status['version'] = version
    return {'metadata': {'name': name, 'namespace': ns}, 'status': status}


def placed(name, tgt, state, ns=NS, message='', mirrored='2026-11-30T09:00:00Z'):
    c = unknown(name, 'Available', 'True')
    c['metadata']['namespace'] = ns
    if state is not None:
        c['status']['placement'] = {'mode': 'Remote', 'target': tgt, 'state': state, 'message': message, 'lastMirroredAt': mirrored}
    return c


def remote(targets, comps, **kw):
    """The inbox over exactly these targets and compositions (the other sources stay as in BASE_RAW)."""
    raw = {'targets': {'items': targets}, 'allCompositions': {'items': comps}}
    return inbox(raw=raw, **kw)


def cluster_cards(out):
    # Over every card the inbox holds: the Summary draws only the first 6 (the Full list has them all).
    w = resolved('dashboard-needs-cards', 'Listy', out)
    return [c for c in rows(w['itemTemplate'], out['needs']['rows']) if c['subSecondaryText'] == 'Clusters']


@case('remote deploy: a Down cluster is one row, with the compositions on it folded in')
def _():
    def owned(c, cd):
        c['metadata']['labels'] = {'krateo.io/composition-definition-name': cd, 'krateo.io/composition-definition-namespace': NS}
        return c
    out = with_defs([blueprint('bp-us', 'prod-us', ready='True', reason='Available', msg=''), blueprint('bp-eu', 'prod-eu', ready='True', reason='Available', msg='')],
                    targets=[target('prod-us', conn='Down', ready='False', reason='Unreachable', msg='target discovery failed: dial tcp'), target('prod-eu'), target('edge-1')],
                    comps=[owned(placed('ledger', 'prod-us', 'TargetUnreachable'), 'bp-us'), owned(placed('checkout', 'prod-us', 'TargetUnreachable'), 'bp-us'), owned(placed('ok-one', 'prod-eu', 'Placed'), 'bp-eu')])
    cl = out['clusters']
    check('down: one row, no row per composition', [(r['title'], r['tag'], r['tone']) for r in cl['rows']],
          [('prod-us is Down: Unreachable', 'Down', 'bad')])
    check('down: the reason is the shared map\'s, the message after it, the time is a browser token',
          [(r['meta'], r['body'], r['href'], r['cta']) for r in cl['rows']],
          [('2 compositions on it · Went down {ago:2026-11-30T10:00:00Z}', 'target discovery failed: dial tcp', f'/clusters/{NS}/prod-us', 'Open cluster')])
    check('down: counts', (cl['total'], cl['down'], cl['attention'], cl['groups'], cl['tone']), (3, 1, 1, 0, 'bad'))
    cards = cluster_cards(out)
    check('down: the card names the key of its title, its tag and its button, so the three are said in the viewer\'s language',
          [(r.get('titleKey'), r.get('titleParams', {}).get('name'), r.get('tagKey'), r.get('cardCtaKey')) for r in out['needs']['rows'] if r['source'] == 'clusters'],
          [('app.shared.target-health.why-down', 'prod-us', 'app.clusters.pill.down', 'app.clusters.overview.open-cluster')])
    check('down: one red card to the cluster, listed among the others', [(c['primaryText'], c['navigateTo'], c['color'], c['cardCta']) for c in cards],
          [('prod-us is Down: Unreachable', f'/clusters/{NS}/prod-us', 'red', 'Open cluster')])
    check('down: the card offers Edit credentials for the target the row names, in the cluster page\'s own form',
          ([(r.get('label'), r.get('editNs'), r.get('editName'), r.get('labelKey')) for r in out['needs']['rows'] if r['source'] == 'clusters']),
          [('Edit credentials', NS, 'prod-us', 'app.dashboard.needs.edit-credentials')])
    check('only the Down cluster\'s card carries Edit credentials: every other row has no label (the frontend resolves a *Key beside a translatable name, so a static labelKey on the action would draw it on every card)',
          sorted(r['source'] for r in out['needs']['rows'] if r.get('label')), ['clusters'])
    check('the action has no static labelKey', 'labelKey' in named(DASH, 'Listy', 'dashboard-needs-cards')['spec']['widgetData']['itemTemplate']['rowActions'][0], False)
    nc = resolved('dashboard-needs-cards', 'Listy', out)
    drawer = nc['actions']['openDrawer'][0]
    check('down: the action opens the cluster form with the row\'s namespace and name as extras',
          (nc['itemTemplate']['rowActions'][0]['actionId'], nc['itemTemplate']['rowActions'][0]['label'], drawer['id'], drawer['extras'],
           [(r['id'], r['name'], r['namespace'], r['resource']) for r in named(DASH, 'Listy', 'dashboard-needs-cards')['spec']['resourcesRefs']['items']]),
          ('edit-credentials', '{label}', 'edit-credentials', {'namespace': 'editNs', 'name': 'editName'}, [('edit-credentials-form', 'cluster-detail-edit-form', 'krateo-clusters', 'forms')]))
    # The form also declares the /clusters filter params (health, q, view), so a card on that page opens it with them (CLU-2); the two that name the cluster come first.
    check('the form it opens exists in the clusters-page chart, bound to namespace and name',
          (named(CLUSTERS, 'Form', 'cluster-detail-edit-form')['spec']['keyExtras'][:2], named(CLUSTERS, 'Form', 'cluster-detail-edit-form')['metadata']['namespace']), (['namespace', 'name'], 'krateo-clusters'))
    tile = [t for t in page(out)['strip'] if t[0] == 'Clusters needing attention']
    check('down: the tile', tile, [('Clusters needing attention', '1', 'of 3 clusters', 'red')])
    canon = ['Open incidents', 'Alerts firing', 'Agent gateway gaps', 'Waiting for a decision', 'Compositions not Ready', 'Clusters needing attention']
    names6 = [t[0] for t in page(out)['strip']]
    check('down: the clusters tile is the last, and every tile present keeps the canvas order (the order the sources are listed in does not decide it)', (names6[-1], names6 == [c for c in canon if c in names6]), ('Clusters needing attention', True))
    check('control (fails on the old listing order): agents come before compositions, which the old order had the other way round', ('Agent gateway gaps' in names6, (names6.index('Agent gateway gaps') < names6.index('Compositions not Ready')) if 'Agent gateway gaps' in names6 else None), (True, True))
    check('down: the prompt names it', 'prod-us is Down' in page(out)['ask'][1], True)
    # NO CLOCK: nothing the clusters block computes reads `now` (the result is cached with now frozen).
    ra = open(os.path.join(REPO, 'helm', 'dashboard-page', 'templates', 'restaction.dashboard-inbox.yaml'), encoding='utf-8').read()
    section = ra[ra.index('# ── clusters:'):ra.index('| { total: ($tg')]
    check('no clock: the clusters block never reads now', re.search(r'\bnow\b', re.sub(r'#[^\n]*', '', section)), None)
    check('no clock: its times are browser tokens', section.count('{ago:') >= 3, True)


@case('remote deploy: a placement problem on a healthy cluster, and several compositions grouped per cluster')
def _():
    one = remote([target('prod-eu')], [placed('ledger', 'prod-eu', 'MirrorFailing', message='forbidden')])
    check('one composition: a row that opens it', [(r['title'], r['tag'], r['href'], r['cta']) for r in one['clusters']['rows']],
          [('1 composition on prod-eu: copy to cluster failing', 'Copy to cluster failing', f'/compositions/{NS}/ledger?apiVersion=composition.krateo.io%2Fv0-1-0&kind=Synthetic', 'Open composition')])
    check('one composition: the sentence and the message, the last good copy as a token',
          [(r['body'], r['meta']) for r in one['clusters']['rows']],
          [('This platform cannot copy the composition to prod-eu, so this status may be out of date. forbidden', 'ledger · last copied {ago:2026-11-30T09:00:00Z}')])
    many = remote([target('prod-eu'), target('prod-us')],
                  [placed('a', 'prod-eu', 'TargetNotSeeded'), placed('b', 'prod-eu', 'TargetNotSeeded'), placed('c', 'prod-eu', 'TargetNotSeeded'),
                   placed('d', 'prod-eu', 'TargetNotSeeded'), placed('e', 'prod-us', 'MirrorFailing')])
    check('several on one cluster: ONE row for it, one for the other', [(r['title'], r['tone'], r['href']) for r in many['clusters']['rows']],
          [('4 compositions on prod-eu: blueprint not on cluster', 'warn', f'/clusters/{NS}/prod-eu'),
           ('1 composition on prod-us: copy to cluster failing', 'bad', f'/compositions/{NS}/e?apiVersion=composition.krateo.io%2Fv0-1-0&kind=Synthetic')])
    check('several on one cluster: the names are capped', many['clusters']['rows'][0]['meta'].startswith('a, b, c and 1 more'), True)
    mixed = remote([target('prod-eu')], [placed('a', 'prod-eu', 'TargetNotSeeded'), placed('b', 'prod-eu', 'MirrorFailing')])
    check('mixed states on one cluster: one row naming that they differ', [(r['title'], r['tag'], r['body']) for r in mixed['clusters']['rows']],
          [('2 compositions on prod-eu: placement problems', 'Placement', 'States: MirrorFailing, TargetNotSeeded.')])
    gone = remote([], [placed('a', 'ghost', 'TargetNotFound'), placed('b', 'ghost', 'TargetNotFound')])
    check('a cluster that is not registered (no target at all): the row stays, it opens the list filtered to it',
          [(r['title'], r['href'], r['cta']) for r in gone['clusters']['rows']],
          [('2 compositions on ghost: cluster not found', '/compositions?cluster=ghost', 'Open compositions')])
    check('a cluster that is not registered: the source is on though no cluster is', [s['key'] for s in gone['sources']].count('clusters'), 1)
    scoped = remote([target('prod-eu')], [placed('a', 'prod-eu', 'MirrorFailing', ns='team-a'), placed('b', 'prod-eu', 'MirrorFailing', ns='team-b')],
                    extras={'projects': 'team-a'})
    check('?projects narrows the compositions, as the compositions source does', [r['href'] for r in scoped['clusters']['rows']], ['/compositions/team-a/a?apiVersion=composition.krateo.io%2Fv0-1-0&kind=Synthetic'])
    check('the scope is carried to the cluster tile\'s page', [s['href'] for s in scoped['sources'] if s['key'] == 'clusters'], ['/clusters?projects=team-a'])


@case('a card names its action')
def _():
    out = inbox(raw={'incidents': {'items': [incident('i1', 'Open', 'a', '2026-11-01T00:00:00Z'), incident('i2', 'Open', 'b', '2026-11-02T00:00:00Z')]},
                     'alerts': {'items': [alert('a1', 'ALERT')]}, 'proposals': {'items': [proposal('w1'), proposal('w2'), proposal('w3')]}})
    rows_ = {r['source']: r for r in out['needs']['rows']}
    check('the cards say what the button opens, with a count', [(k, rows_[k]['cardCta'], rows_[k]['cardCtaKey'], rows_[k]['cardCtaParams']) for k in ('incidents', 'alerts', 'reviews')],
          [('incidents', 'Open 2 incidents', 'app.dashboard.needs.cta-incidents', {'count': 2}),
           ('alerts', 'Open 1 alert', 'app.dashboard.needs.cta-alerts', {'count': 1}),
           ('reviews', 'Review 3 proposals', 'app.dashboard.needs.cta-reviews', {'count': 3})])
    check('a card whose read failed keeps the plain Open', [(r['cardCta'], r['cardCtaKey']) for r in inbox(raw={'incidents': {'items': []}}, errors={'alertsError': {'code': 500}})['needs']['rows'] if r['source'] == 'alerts'],
          [('Open', 'app.dashboard.needs.cta-open')])


@case('remote deploy: healthy says nothing')
def _():
    out = remote([target('prod-eu'), target('prod-us'), target('fresh', conn='', ready='', version='')],
                 [placed('a', 'prod-eu', 'Placed', mirrored='2026-01-01T00:00:00Z'), placed('b', 'prod-us', 'Placed'), placed('local', None, None)])
    check('healthy: no row (Placed is quiet however old its copy; a never-probed cluster is not a fault)', out['clusters']['rows'], [])
    check('healthy: no card', cluster_cards(out), [])
    check('healthy: no clause in the calm line, no word in the prompt', ('cluster' in page(out)['quiet'].lower(), 'Cluster' in page(out)['ask'][1]), (False, False))
    check('healthy: the tile is neutral and plain', [(t, c) for *t, c in page(out)['strip'] if t[0] == 'Clusters needing attention'] if False else
          [r for r in page(out)['strip'] if r[0] == 'Clusters needing attention'], [('Clusters needing attention', '0', 'of 3 clusters', None)])
    check('healthy: the facet does not count the source', 'Clusters' in [o[0] for o in page(out)['options']], False)
    # Not ready, below the floor and a probe that says Ready=False are exceptions; Ready=Unknown is not.
    bad = remote([target('a', ready='False', reason='VersionTooOld', version='v1.35.2'), target('b', ready='False', reason='AuthFailed'),
                  target('c', ready='Unknown', reason='Probing')], [])
    check('below the floor and not ready are rows; Ready=Unknown is not',
          [(r['title'], r['tag'], r['tone'], r['meta']) for r in bad['clusters']['rows']],
          [('a runs v1.35.2, below the 1.36 floor', 'Below 1.36', 'warn', ''), ('b is not ready: Credential rejected', 'Not ready', 'warn', 'Became not ready {ago:2026-11-30T10:00:00Z}')])


@case('remote deploy: CredentialsNotExplicit is named, an unknown reason is the message, a healthy cluster is no row')
def _():
    bad = remote([target('e', conn='Down', ready='False', reason='CredentialsNotExplicit', msg='kubeconfig user gets its credential from exec'),
                  target('f', conn='Down', ready='False', reason='SomeFutureReason', msg='a reason from the future'),
                  target('ok')], [])
    check('the row names the reason with its own words; an unknown reason says its message; the healthy one has no row',
          sorted((r['title'], r['tag']) for r in bad['clusters']['rows']),
          [('e is Down: Credential not in the Secret', 'Down'), ('f is Down: a reason from the future', 'Down')])


@case('remote deploy: no KubernetesTargets, an older core-provider, a failed read, a closed gate')
def _():
    none = remote([], [placed('a', None, None)])
    check('no targets, nothing placed: the source is absent, no card, no tile, no error', (none['clusters'], [s['key'] for s in none['sources']].count('clusters'),
          cluster_cards(none), [t[0] for t in page(none)['strip']].count('Clusters needing attention')), (None, 0, [], 0))
    check('no targets: nothing in the prompt says a cluster could not be read', 'could not be read' in page(none)['ask'][1] and 'Clusters' in page(none)['ask'][1], False)
    absent = inbox(raw={'allCompositions': {'items': []}}, errors={'targetsError': [{'code': 404, 'reason': 'NotFound', 'message': 'the server could not find the requested resource'}]})
    check('the kind is not served (404): not installed, absent, never "could not be read"', ([s['key'] for s in absent['sources']].count('clusters'), absent['clusters']), (0, None))
    old = remote([target('prod-us', conn='Down', ready='False', reason='Unreachable')], [placed('a', 'prod-us', None), placed('b', None, None)])
    check('older core-provider (no placement): the cluster row stands, with no count it cannot know',
          [(r['title'], r['meta']) for r in old['clusters']['rows']], [('prod-us is Down: Unreachable', 'Went down {ago:2026-11-30T10:00:00Z}')])
    broken = remote([], [], errors={'targetsError': [{'code': 403, 'reason': 'Forbidden', 'message': 'kubernetestargets is forbidden'}]})
    check('a failed read is never quiet: its own card, its tile is "—", nothing claims the clusters are fine',
          ([(c['primaryText'], c['secondaryText'], c['color']) for c in cluster_cards(broken)],
           [r for r in page(broken)['strip'] if r[0] == 'Clusters needing attention'], page(broken)['quiet'].lower().count('cluster')),
          ([('Clusters could not be read', 'Not read', 'orange')], [('Clusters needing attention', '', 'could not be read', 'orange')], 0))
    closed = remote([target('prod-us', conn='Down', ready='False', reason='Unreachable')], [], gates={'Clusters': False})
    check('the clusters page is not the caller\'s: absent everywhere', (closed['clusters'], cluster_cards(closed), 'Cluster' in page(closed)['ask'][1]), (None, [], False))
    check('the gate is the clusters page\'s root Flex', STAGES['gateClusters']['path'], '/apis/widgets.templates.krateo.io/v1beta1/namespaces/krateo-clusters/flexes/page-clusters')
    check('the targets are read through the caller\'s own list grant', STAGES['targets'].get('userAccessFilter', {}).get('resource'), 'kubernetestargets')


def blueprint(name, target='', ready='False', reason='RemoteChartUnreachable', ns=NS, msg='chart URL is cluster-local', since='2026-11-30T08:00:00Z'):
    spec = {'deploy': {'targetRef': {'name': target}}} if target else {}
    return {'metadata': {'name': name, 'namespace': ns}, 'spec': spec,
            'status': {'conditions': [{'type': 'Ready', 'status': ready, 'reason': reason, 'message': msg, 'lastTransitionTime': since}]}}


def with_defs(defs, targets=None, comps=None, **kw):
    return inbox(raw={'targets': {'items': targets or []}, 'allCompositions': {'items': comps or []}, 'definitions': {'items': defs}}, **kw)


@case('remote deploy: a blueprint whose chart a cluster cannot pull (RemoteChartUnreachable)')
def _():
    out = with_defs([blueprint('payments-api', 'prod-eu')], targets=[target('prod-eu')])
    check('present: one row, the reason verbatim, the blueprint and its cluster, opening the blueprint',
          [(r['title'], r['tag'], r['tone'], r['meta'], r['body'], r['href'], r['cta']) for r in out['clusters']['rows']],
          [('payments-api cannot be pulled by prod-eu', 'RemoteChartUnreachable', 'bad', 'blueprint · failed {ago:2026-11-30T08:00:00Z}',
            'chart URL is cluster-local', f'/blueprints/{NS}/payments-api', 'Open blueprint')])
    check('present: a card with the reason as its tag', [(c['primaryText'], c['secondaryText'], c['navigateTo'], c['color']) for c in cluster_cards(out)],
          [('payments-api cannot be pulled by prod-eu', 'RemoteChartUnreachable', f'/blueprints/{NS}/payments-api', 'red')])
    check('present: the tile counts the cluster, not the blueprint rows', [r for r in page(out)['strip'] if r[0] == 'Clusters needing attention'],
          [('Clusters needing attention', '1', 'of 1 cluster', 'red')])
    two = with_defs([blueprint('a', 'prod-eu'), blueprint('b', 'prod-eu'), blueprint('c', 'prod-us')], targets=[target('prod-eu'), target('prod-us')])
    check('several on one cluster: one row for it (opens the cluster), a single one opens its blueprint',
          [(r['title'], r['href'], r['meta'].split(' · ')[0]) for r in two['clusters']['rows']],
          [('2 blueprints cannot be pulled by prod-eu', f'/clusters/{NS}/prod-eu', 'a, b'), ('c cannot be pulled by prod-us', f'/blueprints/{NS}/c', 'blueprint')])
    check('two clusters: the tile says 2', two['clusters']['clusters'], 2)
    both = with_defs([blueprint('a', 'prod-us')], targets=[target('prod-us', conn='Down', ready='False', reason='Unreachable')])
    check('a Down cluster and its blueprint: two rows, one cluster', (len(both['clusters']['rows']), both['clusters']['clusters']), (2, 1))


@case('remote deploy: no blueprint row without the reason (a local blueprint, a healthy one, another reason)')
def _():
    out = with_defs([blueprint('local-app', '', ready='True', reason='Available', msg=''), blueprint('remote-ok', 'prod-eu', ready='True', reason='Available', msg=''),
                     blueprint('other', 'prod-eu', reason='ReconcileError'), blueprint('local-bad', '', reason='ReconcileError')],
                    targets=[target('prod-eu')])
    check('absent: no row, no card', (out['clusters']['rows'], cluster_cards(out)), ([], []))
    none = with_defs([blueprint('local-app', '', ready='True', reason='Available', msg='')])
    check('a local blueprint and no cluster at all: the source is absent', none['clusters'], None)
    scoped = with_defs([blueprint('a', 'prod-eu', ns='team-a'), blueprint('b', 'prod-eu', ns='team-b')], targets=[target('prod-eu', ns='team-a')], extras={'projects': 'team-a'})
    check('?projects narrows the blueprints as it does the compositions', [r['href'] for r in scoped['clusters']['rows']], ['/blueprints/team-a/a'])


@case('remote deploy: a composition whose cluster is Down is Unknown in the health tiles, as /compositions reads it, and counts on its own cluster')
def _():
    def labelled(name, cd, state=None, tgt=None):
        c = placed(name, tgt, state) if state else unknown(name, 'Available', 'True')
        c['metadata']['labels'] = {'krateo.io/composition-definition-name': cd, 'krateo.io/composition-definition-namespace': NS}
        return c
    # Two definitions serving ONE kind (cluster-a Healthy, cluster-b Down), an instance each, and one applied by hand (no labels) on cluster-b.
    targets = [target('cluster-a'), target('cluster-b', conn='Down', ready='False', reason='Unreachable', msg='target discovery failed')]
    defs = [blueprint('def-a', 'cluster-a', ready='True', reason='Available', msg=''), blueprint('def-b', 'cluster-b', ready='True', reason='Available', msg='')]
    hand = placed('comp-c', 'cluster-b', 'TargetUnreachable')
    out = with_defs(defs, targets=targets, comps=[labelled('comp-a', 'def-a'), labelled('comp-b', 'def-b', 'TargetUnreachable', 'cluster-b'), hand])
    tiles = {t['key']: t['value'] for t in out['health']['tiles']}
    check('health: the ones whose status is not a current reading are Unknown (placement says so, owner or not), the one on the Healthy cluster is Ready',
          (tiles['ready'], tiles.get('unknown', '0')), ('1', '2'))
    check('not Ready is left alone: Unknown is not a failure', out['compositions']['notReady'], 0)
    check('on it: the Down cluster row counts the one its owner puts there; the unlabelled one is on no cluster, the other cluster\'s is not counted',
          [(r['title'], r['meta']) for r in out['clusters']['rows']],
          [('cluster-b is Down: Unreachable', '1 composition on it · Went down {ago:2026-11-30T10:00:00Z}')])
    # Labels only (an older core-provider writes no placement): the definition's cluster, read as the list reads it.
    out = with_defs(defs, targets=targets, comps=[labelled('comp-a', 'def-a'), labelled('comp-b', 'def-b')])
    tiles = {t['key']: t['value'] for t in out['health']['tiles']}
    check('labels only: the one on the Down cluster is Unknown', (tiles['ready'], tiles.get('unknown', '0')), ('1', '1'))
    check('labels only: it counts on cluster-b, one', [r['meta'].split(' · ')[0] for r in out['clusters']['rows']], ['1 composition on it'])
    # A healthy cluster leaves the tiles as they were.
    out = with_defs(defs, targets=[target('cluster-a'), target('cluster-b')], comps=[labelled('comp-a', 'def-a'), labelled('comp-b', 'def-b')])
    tiles = {t['key']: t['value'] for t in out['health']['tiles']}
    check('both clusters Healthy: both Ready', (tiles['ready'], tiles.get('unknown', '0')), ('2', '0'))


@case('the Summary draws six cards and says how many there are; the Full list has them all')
def _():
    seven = remote([target(f'c{i}', conn='Down', ready='False', reason='Unreachable') for i in range(7)], [])
    kids = lambda o: [i['resourceRefId'] for i in resolved('dashboard-needs-list', 'Card', o)['items']]
    n = len(seven['needs']['rows'])
    foot = lambda o: [i['resourceRefId'] for i in resolved('dashboard-needs-list', 'Card', o)['footer']]
    check('more than six items: the cards, and "Showing 6 of N" with the Full list link in the card\'s footer', (n > 6, kids(seven)[-1], foot(seven)), (True, 'dashboard-needs-cards', ['dashboard-needs-more', 'dashboard-needs-more-link']))
    check('the Summary holds six cards, not all', len(page(seven)['cards']), 6)
    more = resolved('dashboard-needs-more', 'Paragraph', seven)
    check('the count line, by key, with the real numbers', (more['textKey'], more['textParams']), ('app.dashboard.needs.showing', {'shown': 6, 'total': n}))
    link = resolved('dashboard-needs-more-link', 'Button', seven)
    check('the link opens this state as a table', (link['labelKey'], link['actions']['navigate'][0]['path']), ('app.dashboard.needs.view-full-list', seven['needs']['chips'][0]['route'].split('?')[0] + '?view=table'))
    one = remote([target('c0', conn='Down', ready='False', reason='Unreachable')], [])
    check('six or fewer: no count line', (kids(one)[-1], foot(one)), ('dashboard-needs-cards', []))


@case('remote deploy: the cap, and the cards stay bounded')
def _():
    out = remote([target(f'c{i}', conn='Down', ready='False', reason='Unreachable') for i in range(7)], [])
    cards = cluster_cards(out)
    check('seven Down clusters: five cards and one that says how many more', [(c['primaryText'], c['navigateTo']) for c in cards][-2:],
          [('c4 is Down: Unreachable', f'/clusters/{NS}/c4'), ('2 more remote-deploy problems', '/clusters')])
    check('seven Down clusters: the tile counts all seven', [r for r in page(out)['strip'] if r[0] == 'Clusters needing attention'],
          [('Clusters needing attention', '7', 'of 7 clusters', 'red')])


TENANT_RAW = {
    'incidents': {'items': [incident('probe-1', 'Open', 'probe', '2026-11-01T00:00:00Z', ns='team-a'),
                            incident('probe-2', 'Open', 'probe', '2026-11-02T00:00:00Z', ns='team-a'),
                            incident('probe-1', 'Open', 'latency', '2026-11-03T00:00:00Z', ns='team-b'),
                            incident('old', 'Resolved', 'probe', '2026-09-01T00:00:00Z', ns='team-b'),
                            incident('plat-1', 'Open', 'disk', '2026-11-04T00:00:00Z', ns=NS),
                            incident('plat-2', 'Open', 'disk', '2026-11-05T00:00:00Z', ns=NS),
                            incident('plat-3', 'Open', 'disk', '2026-11-06T00:00:00Z')]},
    'alerts': {'items': [alert('probe', 'ALERT', 'Probe failing', ns='team-a'), alert('lat', 'OK', ns='team-a'),
                         alert('probe', 'OK', ns='team-b'),
                         alert('disk', 'ALERT', 'Disk full', ns=NS), alert('mem', 'ALERT', 'Memory', ns=NS)]},
}


def tenant_inbox(projects=None):
    return inbox(extras={'projects': projects} if projects is not None else None, raw=TENANT_RAW)


@case('?projects= narrows the open incidents and the alerts firing, as it narrows the compositions')
def _():
    def figures(out):
        return (out['incidents']['open'], out['incidents']['alerts'], out['alerts']['firing'], out['alerts']['total'], out['alerts']['ok'])
    check('no selection: everything the caller may read (a 2, b 1, platform 3 open; 3 of 5 alerts firing)', figures(tenant_inbox()), (6, 3, 3, 5, 2))
    check('an empty selection is no selection', figures(tenant_inbox('')), (6, 3, 3, 5, 2))
    check('team-a: its two incidents, one firing alert of its two', figures(tenant_inbox('team-a')), (2, 1, 1, 2, 1))
    check('team-b: one open incident (the resolved one is not open), no alert firing', figures(tenant_inbox('team-b')), (1, 1, 0, 1, 1))
    check('team-a,team-b: both tenants, never the platform namespace', figures(tenant_inbox('team-a,team-b')), (3, 2, 1, 3, 2))
    check('the platform namespace chosen alone: its own', figures(tenant_inbox(NS)), (3, 1, 2, 2, 0))
    check('a tenant with none of either reads 0, not the platform\'s', figures(tenant_inbox('team-c')), (0, 0, 0, 0, 0))
    check('the same incident name in two namespaces counts once in each', (tenant_inbox('team-a')['incidents']['open'], tenant_inbox('team-b')['incidents']['open']), (2, 1))


@case('?projects=: the strip, the cards, the facet counts and the calm lines say the narrowed figures, and every link carries ?projects')
def _():
    got = page(tenant_inbox('team-a'))
    strip = {t[0]: t[1] for t in got['strip']}
    check('team-a: the tiles', (strip['Open incidents'], strip['Alerts firing']), ('2', '1'))
    check('team-a: the facet counts', dict((o[1], o[2]) for o in got['options'] if o[1] in ('incidents', 'alerts')), {'incidents': 2, 'alerts': 1})
    check('team-a: the cards are the tenant\'s', [t for t in got['titles'] if 'incident' in t or 'alert' in t],
          ['2 open incidents', '1 alert firing'])
    hrefs = [c['navigateTo'] for c in got['cards'] if c['navigateTo'].startswith(('/incidents', '/alerts'))]
    check('team-a: the incidents and alerts cards keep the selection, so the number and the list agree', sorted(hrefs),
          ['/alerts?status=alert&projects=team-a', '/incidents?status=open&projects=team-a'])
    check('team-a,team-b: the selection is carried whole', sorted(c['navigateTo'] for c in page(tenant_inbox('team-a,team-b'))['cards']
                                                                  if c['navigateTo'].startswith(('/incidents', '/alerts'))),
          ['/alerts?status=alert&projects=team-a%2Cteam-b', '/incidents?status=open&projects=team-a%2Cteam-b'])
    quiet = page(tenant_inbox('team-c'))
    check('a tenant with none: no incident card, no alert card', [t for t in quiet['titles'] if 'incident' in t or 'alert' in t], [])
    check('a tenant with none: the tiles read 0', {t[0]: t[1] for t in quiet['strip']}['Open incidents'], '0')
    check('no selection: the platform\'s whole figure, as before', {t[0]: t[1] for t in page(tenant_inbox())['strip']}['Open incidents'], '6')


# --- 11. the widgets against the CRDs ------------------------------------------------------------------------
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
    import jsonschema
    crds = {}
    for path in glob.glob(os.path.join(crds_dir, '**', '*.yaml'), recursive=True):
        for doc in yaml.safe_load_all(open(path, encoding='utf-8')):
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

    widgets = [d for d in DASH if d.get('apiVersion', '').startswith('widgets.templates.krateo.io')]
    for d in widgets:
        validate(f'authored {d["kind"]} {d["metadata"]["name"]}', d)
    outs = {'present': inbox(), 'quiet': inbox(raw=QUIET_RAW), 'filtered': inbox(extras={'source': 'incidents,nonsense'}),
            'failed': inbox(raw={'incidents': None}, errors={'incidentsError': ['forbidden']}),
            'no gateway': inbox(raw={'routes': {'items': []}}), 'no pages': inbox(gates={g: False for g in GATES}),
            'capacity rows': cap_out([quota('compute', {'pods': '10', 'requests.cpu': '4', 'requests.memory': '8Gi', 'persistentvolumeclaims': '5'},
                                            {'pods': '3', 'requests.cpu': '1500m', 'requests.memory': '3Gi', 'persistentvolumeclaims': '2'})]),
            'capacity none': cap_out([]),
            'capacity failed': cap_out(None, errors={'quotasError': [{'kind': 'Status', 'reason': 'Forbidden', 'code': 403}]})}
    for case_name, out in outs.items():
        for d in widgets:
            if d['spec'].get('apiRef', {}).get('name') != 'dashboard-inbox':
                continue
            doc = copy.deepcopy(d)
            doc['spec']['widgetData'] = resolved(d['metadata']['name'], d['kind'], out)
            validate(f'resolved[{case_name}] {d["kind"]} {d["metadata"]["name"]}', doc)
    for label, dict_ in {'none': {'namespaces': nsl([]), 'allNamespaces': False},
                         'rows': {'namespaces': nsl([NS]), 'allNamespaces': False, 'recent': ch_rows(8, 12)},
                         'failed': {'namespaces': nsl([NS]), 'allNamespaces': False, 'recentError': ['x']}}.items():
        _, out, _ = recent_changes(dict_)
        for d in widgets:
            if d['spec'].get('apiRef', {}).get('name') != 'dashboard-recent-changes':
                continue
            doc = copy.deepcopy(d)
            doc['spec']['widgetData'] = resolved(d['metadata']['name'], d['kind'], out)
            validate(f'resolved[{label}] {d["kind"]} {d["metadata"]["name"]}', doc)
    return counted[0]


parser = argparse.ArgumentParser()
parser.add_argument('--crds')
parser.add_argument('--only', action='append', help='run only the cases whose label contains this text (repeatable); CI runs them all')
args = parser.parse_args()

run('render the chart', load)
for label, fn in CASES.items():
    if args.only and not any(o in label for o in args.only):
        continue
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
print(f'{"FAILED" if failures else "ok"}: dashboard inbox ({len(failures)} failure(s){crd_note}, JQ={JQ})')
raise SystemExit(1 if failures else 0)
