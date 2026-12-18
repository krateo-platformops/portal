#!/usr/bin/env python3
""""Ask Agentiko →" on /compositions, /blueprints, /marketplace and the two detail pages,
over the charts' OWN jq.

Every entry point is a Button that navigates to an `…Href` its RESTAction builds, so what the
person gets is decided entirely by that jq: which set the prompt describes, which filter params the
link keeps, and what it says when the read behind it failed. This renders the charts and runs the
real programs on fixtures — a copy of the jq kept here would pass while the chart drifted.

THE RULES IT HOLDS THE CHARTS TO:
  * The prompt is about the view on screen. On a filtered list (a status chip, a search, a
    category, a namespace) it describes that filtered set, and the link keeps the same params.
  * A failed read is never described as an empty one. continueOnError turns a refused list into an
    empty array; the prompt then asks what the error means instead of saying there is nothing.
  * The Marketplace never says "newer" or "behind": nothing compares versions, so an installed chart
    is "not at the catalog's latest version" (a string inequality).
  * A detail page's link is "" when the object was not read, and its Button then falls back to the
    list — never a 404.

And the Marketplace tile's installed state and its action (UX audit MKT-2: "same name
counts"): a CD installed from oci://…/<name> is an install of catalog chart <name>, as is a
helm-repo CD from the card's repo; such a card offers Configure (its blueprint page), every other
Install, through the grid's {actionLabel} row action and its "/${actionPath}" route.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import tempfile
import urllib.parse

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template {chart} failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, kind, name):
    for d in docs:
        if d.get('kind') == kind and d.get('metadata', {}).get('name') == name:
            return d
    raise AssertionError(f'{kind}/{name} not in the rendered chart')


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data),
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def expr_of(doc, for_path):
    for e in doc['spec'].get('widgetDataTemplate') or []:
        if e['forPath'] == for_path:
            raw = e['expression'].strip()
            assert raw.startswith('${') and raw.endswith('}'), raw
            return raw[2:-1]
    raise AssertionError(f'no widgetDataTemplate for {for_path}')


def ask(href):
    """(the path and query the link opens with ?ask removed, the decoded prompt)."""
    path, _, query = href.partition('?')
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    prompt = [v for k, v in pairs if k == 'ask']
    kept = '&'.join(f'{k}={v}' for k, v in pairs if k != 'ask')
    return (path + ('?' + kept if kept else ''), prompt[0] if prompt else None)


def button_check(label, button, payload, field, fallback):
    """The Button navigates to the RA's link, and to its list when there is none."""
    prog = expr_of(button, 'actions')
    data = button['spec']['widgetData']
    check(f'{label}: label and intent', (data['label'], data['intent']), ('Ask Agentiko →', 'agentiko'))
    check(f'{label}: -> {field}', jq(prog, payload)['navigate'][0]['path'], payload[field])
    check(f'{label}: no link -> {fallback}', jq(prog, {})['navigate'][0]['path'], fallback)


def items_of(doc):
    return [i['resourceRefId'] for i in doc['spec']['widgetData']['items']]


ERR403 = [{'apiVersion': 'v1', 'kind': 'Status', 'code': 403, 'reason': 'Forbidden', 'status': 'Failure',
           'message': 'compositiondefinitions.core.krateo.io is forbidden: User "erin" cannot list resource'}]

# --- /compositions and /dashboard: the shell's compositions-list -----------------------------------
portal = render('portal')
comps_prog = named(portal, 'RESTAction', 'compositions-list')['spec']['filter']


def comp(name, ns, kind='WebApp', ready='True', reason='Available', synced='True', wh=None, platform=False):
    conds = [{'type': 'Ready', 'status': ready, 'reason': reason}, {'type': 'Synced', 'status': synced}]
    out = {'uid': name, 'name': name, 'ns': ns, 'ts': '2026-11-01T00:00:00Z', 'kind': kind,
           'av': 'composition.krateo.io/v1', 'conditions': conds, 'platform': platform}
    if wh is not None:
        out['wh'] = wh
    return out


COMPS = [comp('orders-api', 'team-alpha', ready='False', reason='ReconcileError'),
         comp('web', 'team-alpha', wh=False),
         comp('cache', 'team-beta', kind='Redis', synced='False'),
         comp('site', 'team-beta'),
         # A FAILING platform component: outside the default workloads view, inside the dashboard's
         # `.list`. It is what tells the two prompts' sets apart.
         comp('portal', 'krateo-system', kind='Portal', ready='False', reason='ReconcileError', platform=True)]


def run_comps(**extras):
    data = {'allCompositions': extras.pop('items', COMPS)}
    data.update(extras)
    return jq(comps_prog, data)


normal = run_comps()
check('compositions: a read with no error -> readError empty', normal['readError'], '')
href, prompt = ask(normal['askHref'])
check('compositions: unfiltered -> self page, no params', href, '/compositions')
check('compositions: unfiltered -> the workloads needing attention (the default state)', prompt.split(' The ones that need attention')[0],
      'Review my compositions (State: Needs attention): 3 in view — 0 healthy, 1 failed, 1 degraded, 1 drifted, 0 paused, 0 pending.')
check('compositions: ?status=all -> every workload, a drifted one not counted healthy',
      ask(run_comps(status='all')['askHref'])[1].split(' The ones that need attention')[0],
      'Review my compositions: 4 in view — 1 healthy, 1 failed, 1 degraded, 1 drifted, 0 paused, 0 pending.')
check('compositions: unfiltered -> the ones needing attention, failed first',
      prompt.split('The ones that need attention are: ')[1].split(' For each')[0],
      '1. WebApp/orders-api · team-alpha — failed 2. WebApp/web · team-alpha — degraded 3. Redis/cache · team-beta — drifted.')
check('compositions: unfiltered -> the ask', prompt.endswith(
    'For each, explain what is wrong from its conditions and managed resources, and what to fix first.'), True)

filt = run_comps(status='failed', q='ORD', projects='team-alpha')
href, prompt = ask(filt['askHref'])
check('compositions: filtered -> keeps status, q and projects (in the page\'s param order)', href, '/compositions?projects=team-alpha&status=failed&q=ORD')
check('compositions: filtered -> the filtered view', prompt.split(' The ones that need attention')[0],
      'Review my compositions (State: Not ready; workloads and platform components; namespace team-alpha; name or type matching "ORD"): '
      '1 in view — 0 healthy, 1 failed, 0 degraded, 0 drifted, 0 paused, 0 pending.')
check('compositions: filtered -> only the filtered rows listed', 'web' in prompt.split('The ones that need attention are: ')[1], False)
check('compositions: filtered -> the prompt counts what the table shows', len(filt['filtered']), 1)
href, prompt = ask(run_comps(scope='platform')['askHref'])
check('compositions: ?scope=platform -> kept', href, '/compositions?scope=platform')
check('compositions: ?scope=platform -> said', prompt.startswith('Review my compositions (State: Needs attention; platform components only): 1 in view — 0 healthy, 1 failed'), True)
check('compositions: ?scope=platform -> the platform component listed', '1. Portal/portal · krateo-system — failed.' in prompt, True)
_, prompt = ask(run_comps(q='site', status='all')['askHref'])
check('compositions: nothing unhealthy -> no empty list', 'The ones that need attention are' in prompt, False)
check('compositions: nothing unhealthy -> says so', 'None of them is failed, degraded or drifted.' in prompt, True)
check('compositions: ?status=all -> carried (Needs attention is the default)', ask(run_comps(status='all')['askHref'])[0], '/compositions?status=all')

href, prompt = ask(run_comps(status='pending')['askHref'])
check('compositions: a filter with no rows -> keeps it', href, '/compositions?status=pending')
check('compositions: a filter with no rows -> says so', prompt,
      'No composition is in view (State: Pending); 5 other compositions are outside it. '
      'Tell me whether that is expected, and whether anything in my other compositions needs attention.')
_, prompt = ask(run_comps(items=[])['askHref'])
check('compositions: none at all -> says so', prompt,
      'No composition is in view (State: Needs attention). Explain how a composition is created on this platform from an installed blueprint.')

# A FAILED READ IS NOT AN EMPTY PLATFORM.
refused = run_comps(items=[], crdsError=ERR403)
check('compositions: refused -> readError says the class, not the apiserver\'s sentence', refused['readError'], 'access was denied')
href, prompt = ask(refused['askHref'])
check('compositions: refused -> asks about the error', prompt,
      f'My compositions could not be read (access was denied). Explain what that error means and what to check.')
check('compositions: refused, filtered -> still keeps the filter',
      ask(run_comps(items=[], crdsError=ERR403, status='failed')['askHref'])[0], '/compositions?status=failed')
partial = run_comps(allCompositionsError=[{'message': 'the server could not find the requested resource'}])
_, prompt = ask(partial['askHref'])
check('compositions: part failed -> says the list may be incomplete', prompt.endswith(
    ' Part of the list could not be read (it was not found), so this may not be all of them.'), True)
check('compositions: the existing keys are unchanged by a read error',
      {k: partial[k] for k in ('list', 'filtered', 'counts')}, {k: normal[k] for k in ('list', 'filtered', 'counts')})
many = run_comps(items=[comp(f'c{i}', 'ns', ready='False', reason='X') for i in range(10)])
_, prompt = ask(many['askHref'])
check('compositions: eight at most', ('8. WebApp/c7' in prompt, '9. ' in prompt), (True, False))

# The Dashboard's Ask Agentiko no longer reads compositions-list: it is the platform inbox now, and
# scripts/test-dashboard-inbox.py holds its prompt (dashboard-inbox's askHref).
check('compositions-list no longer builds the Dashboard\'s link', 'dashboardAskHref' in normal, False)

cpage = render('compositions-page')
cbutton = named(cpage, 'Button', 'compositions-ask-agentiko')
button_check('compositions button', cbutton, normal, 'askHref', '/compositions')
check('compositions button: keyExtras = the table\'s', cbutton['spec']['keyExtras'],
      named(cpage, 'Table', 'compositions-table')['spec']['keyExtras'])
check('compositions header: Ask, then Create', items_of(named(cpage, 'PageHeader', 'compositions-page-header')),
      ['compositions-ask-agentiko', 'new-composition'])

# --- /blueprints: the shell's blueprints-cards ------------------------------------------------------
cards_prog = named(portal, 'RESTAction', 'blueprints-cards')['spec']['filter']


def card(name, ns, state, reason='', origin='added'):
    color = {'ready': '', 'failed': 'red', 'installing': 'orange', 'paused': 'gray', 'unobserved': 'gray'}[state]
    return {'metadata': {'name': name, 'namespace': ns}, 'provisions': name.title(), 'readyState': state,
            'readyColor': color, 'readyReason': reason, 'origin': origin,
            'originTag': 'Added' if origin == 'added' else '', 'version': '1.0.0'}


CARDS = [card('web-app', 'krateo-system', 'ready'), card('redis', 'team-alpha', 'failed', 'ReconcileError'),
         card('kafka', 'krateo-system', 'installing', origin='platform')]
out = jq(cards_prog, {'compdefs': CARDS})
check('blueprints: cards unchanged', [c['metadata']['name'] for c in out['cards']], ['kafka', 'redis', 'web-app'])
href, prompt = ask(out['askHref'])
check('blueprints: unfiltered -> self page', href, '/blueprints')
check('blueprints: unfiltered -> the prompt', prompt,
      'Review the blueprints installed on this platform: 3 blueprints — 1 ready, 1 failing to reconcile '
      '(redis · team-alpha — ReconcileError), 1 still installing. Explain what the failing ones are stuck on and how to fix them.')
_, prompt = ask(jq(cards_prog, {'compdefs': CARDS + [card('vault', 'krateo-system', 'paused', 'Paused'),
                                                     card('nats', 'krateo-system', 'unobserved', 'NotObserved')]})['askHref'])
check('blueprints: paused and not-observed are counted apart, never as installing or failing', prompt,
      'Review the blueprints installed on this platform: 5 blueprints — 1 ready, 1 failing to reconcile '
      '(redis · team-alpha — ReconcileError), 1 still installing, 1 paused, 1 not observed by core-provider. '
      'Explain what the failing ones are stuck on and how to fix them.')
href, prompt = ask(jq(cards_prog, {'compdefs': CARDS, 'origin': 'platform', 'q': 'kaf'})['askHref'])
check('blueprints: filtered -> keeps origin and q', href, '/blueprints?origin=platform&q=kaf')
check('blueprints: filtered -> the filtered view', prompt,
      'Review the blueprints installed on this platform (origin Platform; name or kind matching "kaf"): 1 blueprint — '
      '0 ready, 0 failing to reconcile, 1 still installing. None is failing to reconcile. Tell me whether any still '
      'installing looks stuck, and what each blueprint lets me create.')
_, prompt = ask(jq(cards_prog, {'compdefs': CARDS, 'projects': 'nowhere'})['askHref'])
check('blueprints: a filter with no cards -> says so', prompt,
      'No installed blueprint is in view (namespace nowhere); 3 are installed outside it. Tell me whether that is expected.')
_, prompt = ask(jq(cards_prog, {'compdefs': []})['askHref'])
check('blueprints: none installed -> says so', prompt.startswith('No blueprint is installed on this platform yet.'), True)
refused = jq(cards_prog, {'compdefsError': ERR403})
_, prompt = ask(refused['askHref'])
check('blueprints: refused -> asks about the error, not "none installed"', prompt,
      f'The blueprints on this platform could not be read (access was denied). Explain what that error means and what to check.')
bpage = render('blueprints-page')

# --- /blueprints: where each blueprint came from (UX audit BP-3, approved mockup) -------------------
# Platform: a composition created the definition (krateo.io/composition-kind), or its status.kind is
# a kind that created others among the definitions read (the installer's own). Added: the rest.
# Computed from labels and status, never from a list of names.
stage_prog = named(portal, 'RESTAction', 'blueprints-cards')['spec']['api'][0]['filter']
READY = [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}, {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]
FAILED = [{'type': 'Ready', 'status': 'False', 'reason': 'RemoteChartUnreachable', 'message': 'chart not found'},
          {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]


def cd(name, kind, labels=None, conditions=READY, ns='krateo-system'):
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': name, 'namespace': ns, 'labels': labels or {}},
            'spec': {'chart': {'url': f'oci://ghcr.io/x/{name}', 'version': '0.1.0'}},
            'status': {'kind': kind, 'conditions': conditions}}


CDS = {'items': [cd('frontend', 'Frontend', {'krateo.io/composition-kind': 'Installer', 'krateo.io/tier': 'platform'}),
                 cd('builder-publish', 'BuilderPublish', {'krateo.io/composition-kind': 'Portal'}),
                 # The installer's own definition: no composition created it, but its kind created others.
                 cd('installer', 'Installer', {'krateo.io/tier': 'platform'}),
                 cd('acme-feedback', 'AcmeFeedback', conditions=FAILED, ns='team-alpha'),
                 # A tier label alone is not an origin: nothing created it, and its kind created nothing.
                 cd('rds-chart', 'RdsChart', {'krateo.io/tier': 'blueprint'})]}
staged = {c['metadata']['name']: c for c in jq(stage_prog, {'compdefs': CDS})}
check('origin: composition-kind label -> platform', [staged[n].get('origin') for n in ('frontend', 'builder-publish')], ['platform', 'platform'])
check('origin: status.kind is a creator kind -> platform', staged['installer'].get('origin'), 'platform')
check('origin: neither -> added', [staged[n].get('origin') for n in ('acme-feedback', 'rds-chart')], ['added', 'added'])
check('tier: the krateo.io/tier label, or blueprint without one', {n: staged[n].get('tier') for n in staged},
      {n: ((c.get('metadata', {}).get('labels') or {}).get('krateo.io/tier') or 'blueprint') for n, c in staged.items()})
check('origin: the tag says Added, and nothing for a platform one',
      {n: c.get('originTag') for n, c in staged.items()},
      {'frontend': '', 'builder-publish': '', 'installer': '', 'acme-feedback': 'Added', 'rds-chart': 'Added'})
check('origin: no tier category left on the card', [k for k in ('category', 'tags') if k in staged['frontend']], [])
check('mark: a Ready blueprint has none', (staged['frontend'].get('readyIcon'), staged['frontend'].get('readyColor'), staged['frontend'].get('readyState')),
      ('', '', 'ready'))
check('mark: a failed one keeps its glyph, colour and reason',
      (staged['acme-feedback'].get('readyIcon'), staged['acme-feedback'].get('readyColor'), staged['acme-feedback'].get('readyReason')),
      ('fa-circle-xmark', 'red', 'RemoteChartUnreachable · chart not found'))
check('origin: a creator kind seen only on a definition the caller cannot list does not count',
      jq(stage_prog, {'compdefs': {'items': [cd('installer', 'Installer')]}})[0].get('origin'), 'added')

staged_list = list(staged.values())
def chips(**extras):
    return [(o['label'], o['count'], o['active'], o['route']) for o in jq(cards_prog, dict({'compdefs': staged_list}, **extras)).get('origins') or []]
check('chips: All, Platform, Added with their counts', chips(),
      [('Any', 5, True, '/blueprints'), ('Krateo platform', 3, False, '/blueprints?origin=platform'), ('Added by your team', 2, False, '/blueprints?origin=added')])
check('chips: ?origin=added -> active, counts unchanged', chips(origin='added'),
      [('Any', 5, False, '/blueprints'), ('Krateo platform', 3, False, '/blueprints?origin=platform'), ('Added by your team', 2, True, '/blueprints?origin=added')])
# q=a keeps installer, acme-feedback and rds-chart (name or kind); both namespaces are in scope.
check('chips: counts follow q and projects, routes keep them', chips(q='a', projects='team-alpha,krateo-system'),
      [('Any', 3, True, '/blueprints?q=a&projects=team-alpha%2Ckrateo-system'),
       ('Krateo platform', 1, False, '/blueprints?origin=platform&q=a&projects=team-alpha%2Ckrateo-system'),
       ('Added by your team', 2, False, '/blueprints?origin=added&q=a&projects=team-alpha%2Ckrateo-system')])
check('filter: ?origin=added -> the added cards', [c['metadata']['name'] for c in jq(cards_prog, {'compdefs': staged_list, 'origin': 'added'})['cards']],
      ['acme-feedback', 'rds-chart'])
check('filter: ?origin=platform -> the platform cards', [c['metadata']['name'] for c in jq(cards_prog, {'compdefs': staged_list, 'origin': 'Platform'})['cards']],
      ['builder-publish', 'frontend', 'installer'])
old_link = jq(cards_prog, {'compdefs': staged_list, 'category': 'platform'})
check('filter: an old ?category= link shows All', (len(old_link['cards']), [o['label'] for o in old_link.get('origins') or [] if o['active']]), (5, ['Any']))
check('filter: an unknown ?origin= shows All', len(jq(cards_prog, {'compdefs': staged_list, 'origin': 'observability'})['cards']), 5)
check('ask: ?origin=added -> kept and said',
      (ask(jq(cards_prog, {'compdefs': staged_list, 'origin': 'added'})['askHref'])[0],
       ask(jq(cards_prog, {'compdefs': staged_list, 'origin': 'added'})['askHref'])[1].startswith('Review the blueprints installed on this platform (origin Added): 2 blueprints')),
      ('/blueprints?origin=added', True))
button_check('blueprints button', named(bpage, 'Button', 'blueprints-ask-agentiko'), out, 'askHref', '/blueprints')
grid = [d for d in bpage if d.get('metadata', {}).get('name') == 'blueprints-grid' and d.get('kind') != 'RESTAction'][0]
check('blueprints button: keyExtras = the grid\'s', named(bpage, 'Button', 'blueprints-ask-agentiko')['spec']['keyExtras'],
      grid['spec']['keyExtras'])
check('blueprints header: Ask Agentiko, then Add new blueprint', items_of(named(bpage, 'PageHeader', 'blueprints-page-header')), ['blueprints-ask-agentiko', 'blueprints-add'])
check('blueprints header: Add new blueprint opens /blueprints/new', named(bpage, 'Button', 'blueprints-add')['spec']['widgetData']['actions']['navigate'][0]['path'], '/blueprints/new')
chipw = named(bpage, 'Listy', 'blueprints-source-chips')  # BP-2: the origin chips are the Source group
check('origin chips: read blueprints-cards', (chipw['spec'].get('apiRef', {}).get('name'), jq(expr_of(chipw, 'dataSource'), {'origins': [{'label': 'All', 'count': 2}]})),
      ('blueprints-cards', [{'label': 'All', 'count': 2}]))
check('origin chips: keyExtras = the grid\'s', chipw['spec']['keyExtras'], grid['spec']['keyExtras'])
check('grid: keyExtras carry origin, not the retired category', ('origin' in grid['spec']['keyExtras'], 'category' in grid['spec']['keyExtras']), (True, False))
tmpl = grid['spec']['widgetData']['itemTemplate']
check('grid: the tile is tinted by tier; an ordinary blueprint is neutral (audit #81)', tmpl['color'],
      {'value': '{tier}', 'map': {'platform': 'orange', 'observability': 'cyan', 'blueprint': 'gray'}, 'default': 'gray'})
check('grid: the tag is the tier (or the stage)', tmpl['secondaryText'], '{tag}')
row = jq(expr_of(grid, 'dataSource'), {'cards': [dict(staged['acme-feedback'], tier='blueprint'), dict(staged['frontend'], tier='platform')]})
check('grid: the row carries the tier, its tag and the mark', [(r.get('name'), r.get('tier'), r.get('tag'), r.get('readyIcon')) for r in row],
      [('acme-feedback', 'blueprint', '', 'fa-circle-xmark'), ('frontend', 'platform', 'platform', '')])
check('grid: a card from an older blueprints-cards (no tier) reads blueprint',
      [(r.get('tier'), r.get('tag')) for r in jq(expr_of(grid, 'dataSource'), {'cards': [{k: v for k, v in staged['frontend'].items() if k != 'tier'}]})], [('blueprint', '')])
# One filled button per page: the page header's Create is the filled one, so the cards' Create is the default style (it was
# primary on 2026-12-04); no card action is filled.
_acts = [(a['label'], a.get('type')) for a in grid['spec']['widgetData']['itemTemplate']['rowActions']]
check('blueprints grid: Create is a default button, none of the card actions is filled', _acts, [('Create', 'default')] + [('Not ready', 'default')] * 6)
check('blueprints grid: at most one filled action', sum(1 for _, t in _acts if t == 'primary') <= 1, True)  # BP-1: a disabled Not ready per reason class, on a tile that is not Ready

# --- /blueprints/{namespace}/{name} ----------------------------------------------------------------
detail_prog = named(bpage, 'RESTAction', 'blueprint-detail')['spec']['filter']
CD = {'metadata': {'name': 'web-app', 'namespace': 'krateo-system'},
      'spec': {'chart': {'repo': 'web-app', 'version': '1.4.2'}},
      'status': {'conditions': [{'type': 'Ready', 'status': 'True'}, {'type': 'Synced', 'status': 'True'}]}}
CATALOG = {'entries': {'web-app': [{'version': '1.5.0'}, {'version': '1.4.2'}]}}
ITEMS = [{'metadata': {'name': f'c{i}', 'namespace': 'team-alpha', 'creationTimestamp': f'2026-11-0{i + 1}T00:00:00Z'},
          'status': {'conditions': [{'type': 'Ready', 'status': 'False' if i == 0 else 'True'}]}} for i in range(3)]
d = jq(detail_prog, {'name': 'web-app', 'namespace': 'krateo-system', 'compdef': CD, 'catalog': CATALOG, 'comps': {'items': ITEMS}})
href, prompt = ask(d['askHref'])
check('blueprint detail: -> self page', href, '/blueprints/krateo-system/web-app')
check('blueprint detail: -> the prompt', prompt,
      'Explain blueprint "web-app" in namespace "krateo-system": it is at version 1.4.2 (latest 1.5.0), Ready=True, Synced=True, '
      'and 3 compositions run from it (1 not ready). Is it healthy, should I upgrade it, and what would an upgrade change for those compositions?')
_, prompt = ask(jq(detail_prog, {'name': 'web-app', 'namespace': 'krateo-system', 'compdef': CD,
                                 'catalog': {'entries': {'web-app': [{'version': '1.4.2'}]}}, 'compsError': ERR403})['askHref'])
check('blueprint detail: at latest, compositions refused -> says both', prompt.split(': it is at ')[1].split('. Is it')[0],
      f'version 1.4.2 (the catalog\'s latest), Ready=True, Synced=True, and the compositions running from it could not be listed (access was denied)')
missing = jq(detail_prog, {'name': 'gone', 'namespace': 'krateo-system'})
check('blueprint detail: not found -> no link', missing['askHref'], '')
dbtn = named(bpage, 'Button', 'blueprint-detail-ask-agentiko')
button_check('blueprint detail button', dbtn, d, 'askHref', '/blueprints')
check('blueprint detail button: not found -> the list', jq(expr_of(dbtn, 'actions'), missing)['navigate'][0]['path'], '/blueprints')
acts = items_of(named(bpage, 'Flex', 'blueprint-detail-actions'))
check('blueprint detail actions: Ask immediately left of Create', acts[acts.index('blueprint-detail-create') - 1], 'blueprint-detail-ask-agentiko')

# Running compositions (visual audit BP-1, STATE-1): each row prints the state the Compositions list
# prints for the same object, from the same conditions, and its colour is that state's. A paused
# composition reports the Ready=True it had before the pause; it read green "Ready" here.
def bp_comp(name, conds, wh=None):
    st = {'conditions': [{'type': t, 'status': v, 'reason': r} for t, v, r in conds]}
    if wh is not None:
        st['workloadHealthy'] = wh
    return {'kind': 'WebApp', 'apiVersion': 'composition.krateo.io/v1-4-2',
            'metadata': {'name': name, 'namespace': 'team-alpha', 'creationTimestamp': '2026-11-01T00:00:00Z', 'uid': name}, 'status': st}


STATES = [bp_comp('paused', [('Ready', 'True', 'ReconcilePaused'), ('Synced', 'False', 'ReconcilePaused')]),
          bp_comp('ready', [('Ready', 'True', 'Available'), ('Synced', 'True', 'ReconcileSuccess')]),
          bp_comp('drift', [('Ready', 'True', 'Available'), ('Synced', 'False', 'ReconcileError')]),
          bp_comp('down', [('Ready', 'False', 'Unavailable'), ('Synced', 'True', 'ReconcileSuccess')]),
          bp_comp('creating', [('Ready', 'False', 'Creating')]),
          bp_comp('silent', [('Ready', 'Unknown', 'ZeroEvidence'), ('Synced', 'True', 'ReconcileSuccess')]),
          bp_comp('locked', [('Ready', 'Unknown', 'ChildrenForbidden')]),
          bp_comp('sick', [('Ready', 'True', 'Available'), ('Synced', 'True', 'ReconcileSuccess')], wh=False)]
rows = {r['name']: r for r in jq(detail_prog, {'name': 'web-app', 'namespace': 'krateo-system', 'compdef': CD, 'catalog': CATALOG,
                                               'comps': {'items': STATES}})['compositions']}
listed = jq(named(portal, 'RESTAction', 'compositions-list')['spec']['filter'],
            {'status': 'all', 'allCompositions': jq(next(st for st in named(portal, 'RESTAction', 'compositions-list')['spec']['api'] if st['name'] == 'allCompositions')['filter'],
                                                    {'allCompositions': {'items': STATES}})})
cards = {r['name']: r for r in listed['rows']}
check('blueprint detail: the fixture reaches both pages', (len(rows), sorted(cards) == sorted(rows)), (8, True))
check('blueprint detail: a running composition reads as on /compositions (label)',
      {n: rows[n]['readyLabel'] for n in rows}, {n: cards[n]['stateLabel'] for n in rows})
check('blueprint detail: ChildrenForbidden reads NotReady/failed on both pages (portal#719)',
      (rows['locked']['readyLabel'], rows['locked']['readyColor'], cards['locked']['stateLabel']), ('Not ready', 'failed', 'Not ready'))
check('blueprint detail: the paused one is Paused and gray, not Ready',
      (rows['paused']['readyLabel'], rows['paused']['readyColor']), ('Paused', 'paused'))
bplist = named(bpage, 'Listy', 'blueprint-detail-compositions')['spec']['widgetData']['itemTemplate']['color']
cardmap = named(cpage, 'Listy', 'compositions-cards')['spec']['widgetData']['itemTemplate']['color']['map']
check('blueprint detail: every state has a colour, the cards\' one (pending keeps this page\'s orange)',
      {r['readyColor']: bplist['map'].get(r['readyColor']) for r in rows.values()},
      {r['readyColor']: (cardmap.get(r['readyColor']) if r['readyColor'] != 'pending' else 'orange') for r in rows.values()})

# --- /marketplace and /marketplace/{name} ----------------------------------------------------------
mpage = render('marketplace-page')
cat_prog = named(mpage, 'RESTAction', 'blueprints-catalog')['spec']['filter']
detail_prog = named(mpage, 'RESTAction', 'marketplace-detail')['spec']['filter']
BASE = 'https://charts.example/blueprints'
INDEX = {'entries': {
    'redis': [{'name': 'redis', 'version': '1.2.0', 'urls': [f'{BASE}/redis-1.2.0.tgz'], 'keywords': ['database'],
               'annotations': {'krateo.io/category': 'database', 'krateo.io/maturity': 'stable'}}],
    'web-app': [{'name': 'web-app', 'version': '2.0.0', 'urls': [f'{BASE}/web-app-2.0.0.tgz'], 'keywords': ['web']}],
    'kafka': [{'name': 'kafka', 'version': '3.0.0', 'urls': [f'{BASE}/kafka-3.0.0.tgz'], 'keywords': ['queue']}]}}
def mark(index, certified=()):
    """Every entry an OUTCOME (krateo.io/kind: outcome), as the Marketplace now lists only those; `certified` names the ones a
    krateo.io/certification annotation makes Krateo certified."""
    for name, versions in index['entries'].items():
        for v in versions:
            v.setdefault('annotations', {})['krateo.io/kind'] = 'outcome'
            if name in certified:
                v['certified'] = 'true'          # a field of the CATALOG ENTRY, never a chart annotation
    return index
mark(INDEX)
OPS = {'entries': {'cert-manager': [{'name': 'cert-manager', 'version': '1.0.0', 'urls': ['https://charts.example/operators/cm.tgz']}]}}
INSTALLED = [{'name': 'redis', 'ns': 'team-alpha', 'version': '1.1.0', 'repo': 'redis', 'url': BASE},
             # Installed at a version the catalog does not list as its latest, and above it as a
             # string. Nothing compares versions, so it is "not at the catalog's latest" too.
             {'name': 'web-app', 'ns': 'team-alpha', 'version': '2.1.0', 'repo': 'web-app', 'url': BASE}]


def run_cat(**extras):
    data = {'catalog': INDEX, 'operators': OPS, 'compdefs': INSTALLED, 'community': '1'}   # community on: these checks are about tiles, not the toggle
    data.update(extras)
    return jq(cat_prog, data)


out = run_cat(community='1')
href, prompt = ask(out['askHref'])
check('marketplace: unfiltered -> self page', href, '/marketplace?community=1')
check('marketplace: unfiltered -> the prompt', prompt,
      "Help me choose from the Marketplace: it shows 3 outcome blueprints; 1 other catalog entries are single resources or operators. "
      "2 shown here are installed. What should I install for this platform, and why?")
check('marketplace: never "newer" or "behind"', any(w in prompt for w in ('newer', 'behind')), False)
href, prompt = ask(run_cat(category='database', q='red is', sort='recent', community='1')['askHref'])
# qstr builds the query from an object, and jq and gojq order an object's keys differently, so the
# params are compared as a set: their order means nothing to the page.
check('marketplace: filtered -> keeps every facet', (href.split('?')[0], sorted(href.split('?')[1].split('&'))),
      ('/marketplace', ['category=database', 'community=1', 'q=red is', 'sort=recent']))
default = run_cat(community='')
check('marketplace: community hidden by default and counted', (default['count'], default['communityHidden'], default['countKey']),
      (0, 3, 'app.marketplace.grid.empty-community'))
_, prompt = ask(default['askHref'])
check('marketplace: the prompt says what is hidden', '(3 community ones are hidden)' in prompt, True)
_, prompt = ask(run_cat(catalog=None, operators=None, catalogError=[{'message': 'dial tcp: i/o timeout'}],
                        operatorsError='503 Service Unavailable')['askHref'])
check('marketplace: index unreadable -> asks about it, never "offers 0 charts"', prompt,
      'The Marketplace catalog could not be read: the blueprints index could not be read (the read timed out); '
      'the operators index could not be read (the source could not be reached). Explain what that means and what to check.')
_, prompt = ask(run_cat(compdefs=None, compdefsError=ERR403, community='1')['askHref'])
check('marketplace: installed list refused -> not "0 installed"', ('0 shown here are installed' in prompt, 'could not be read' in prompt), (False, True))
mbtn = named(mpage, 'Button', 'marketplace-ask-agentiko')
button_check('marketplace button', mbtn, out, 'askHref', '/marketplace')
check('marketplace button: keyExtras = the header\'s', mbtn['spec']['keyExtras'], named(mpage, 'PageHeader', 'marketplace-page-header')['spec']['keyExtras'])
check('marketplace header: Ask Agentiko, then Add new registry', items_of(named(mpage, 'PageHeader', 'marketplace-page-header')), ['marketplace-ask-agentiko', 'marketplace-add-registry'])
check('marketplace header: Add new registry opens /marketplace/registries/new', named(mpage, 'Button', 'marketplace-add-registry')['spec']['widgetData']['actions']['navigate'][0]['path'], '/marketplace/registries/new')
# Add new registry: step 1 picks the kind (a Helm repository), step 2 is its form, step 3 the form's Review.
check('registry wizard: step 1 route', named(mpage, 'Flex', 'page-registry-new')['metadata']['annotations']['krateo.io/nav-path'], '/marketplace/registries/new')
check('registry wizard: step 2 route', named(mpage, 'Flex', 'page-registry-new-helm')['metadata']['annotations']['krateo.io/nav-path'], '/marketplace/registries/new/helm')
check('registry wizard: Select opens the Helm form', named(mpage, 'Listy', 'registry-new-sources')['spec']['widgetData']['actions']['navigate'][0]['path'], '/marketplace/registries/new/${kind}')
for steps, current in (('registry-new-steps', 0), ('registry-new-helm-steps', 1)):
    sd = named(mpage, 'Steps', steps)['spec']['widgetData']
    check(f'registry wizard: {steps} are bars, step {current + 1} current', (sd['variant'], sd['current'], len(sd['items'])), ('bars', current, 3))
check('registry wizard: Change source goes back to step 1', named(mpage, 'Steps', 'registry-new-helm-steps')['spec']['widgetData']['items'][0]['link']['navigateTo'], '/marketplace/registries/new')
rf = named(mpage, 'Form', 'registry-new-helm')['spec']['widgetData']
# Saving is not decided yet: the Review opens, its send button stays disabled, and the notice says why.
check('registry wizard: review before submit, saving disabled', (rf['reviewBeforeSubmit'], rf['submitDisabled'], len(rf['notices'])), (True, True, 1))
check('registry wizard: Repository before Access (key order)', list(rf['schema']['properties']), ['repository', 'secret'])
check('registry wizard: name, URL, then blueprints or operators', list(rf['schema']['properties']['repository']['properties']), ['name', 'url', 'usage'])
# The Secret carries the key a snowplow endpointRef reads (server-url), never `url`.
reg_data = [o['value'] for o in rf['actions']['rest'][0]['payloadToOverride'] if o['name'] == 'stringData'][0]
check('registry wizard: the Secret keeps server-url', ('"server-url"' in reg_data, '{url:' in reg_data), (True, False))

# /blueprints/new, step 1 of Add new blueprint: the Marketplace's blueprints, over the same catalog.
nbtn = named(mpage, 'Button', 'blueprint-new-ask-agentiko')
# /blueprints/new carries no ?community (its only filter key is q), so the catalog reads it unset there.
nout = run_cat(community='')
check('blueprints/new button: reopens /blueprints/new with the Marketplace prompt',
      ask(jq(expr_of(nbtn, 'actions'), nout)['navigate'][0]['path']), ('/blueprints/new', ask(nout['askHref'])[1]))
check('blueprints/new button: keeps ?q', ask(jq(expr_of(nbtn, 'actions'), run_cat(q='redis', community=''))['navigate'][0]['path'])[0], '/blueprints/new?q=redis')
check('blueprints/new button: no link -> /blueprints/new', jq(expr_of(nbtn, 'actions'), {})['navigate'][0]['path'], '/blueprints/new')
ngrid = named(mpage, 'Listy', 'blueprint-new-grid')
rows = jq(expr_of(ngrid, 'dataSource'), out)
check('blueprints/new grid: the blueprints only', sorted(r['name'] for r in rows), sorted(c['name'] for c in out['cards'] if c['source'] == 'blueprint'))
check('blueprints/new grid: Select opens step 2 and comes back here',
      (ngrid['spec']['widgetData']['actions']['navigate'][0]['path'], ngrid['spec']['widgetData']['itemTemplate']['navigateTo']),
      ('/blueprints/new/${name}?from=%2Fblueprints%2Fnew', '/blueprints/new/{name}?from=%2Fblueprints%2Fnew'))
count = named(mpage, 'Paragraph', 'blueprint-new-count')
nbp = len([c for c in out['cards'] if c['source'] == 'blueprint'])
check('blueprints/new count', jq(expr_of(count, 'text'), out), f'{nbp} blueprints in the Marketplace.')
check('blueprints/new count: none match', jq(expr_of(count, 'text'), dict(run_cat(q='zzz'), q='zzz')), 'No blueprint matches "zzz".')
note = named(mpage, 'Paragraph', 'blueprint-new-marketplace-note')
# The catalog's cards are its outcome charts (MKT-1): an operator is counted when it is one.
check('blueprints/new note: the operators are on the Marketplace', jq(expr_of(note, 'text'), {'cards': [{'source': 'operator'}, {'source': 'blueprint'}]}),
      'Looking for an operator? The 1 operator is on the Marketplace.')
check('blueprints/new note: no outcome operator in the catalog', jq(expr_of(note, 'text'), out), "Each chart's details, versions and contents are on the Marketplace.")
check('blueprints/new note: no operator', jq(expr_of(note, 'text'), {'cards': []}), "Each chart's details, versions and contents are on the Marketplace.")
# Step 2, the install form: its new route, the old one an alias, Review before Install, and Cancel back.
ipage = named(mpage, 'Flex', 'page-blueprint-install')['metadata']['annotations']
check('install: /blueprints/new/{name}, /marketplace/{name}/install an alias',
      (ipage['krateo.io/nav-path'], ipage['krateo.io/nav-alias']), ('/blueprints/new/{name}', '/marketplace/{name}/install'))
iform = named(mpage, 'Form', 'blueprint-install')
check('install: Review before Install', iform['spec']['widgetData'].get('reviewBeforeSubmit'), True)
cancel = expr_of(iform, 'buttonConfig.secondary.navigateTo')
check('install: Cancel -> ?from under /blueprints or /marketplace, else the Marketplace',
      [jq(cancel, {'from': f}) for f in ('/blueprints/new', '/marketplace/redis', '/blueprints', 'https://evil.example', '//evil.example', '/compositions', None)],
      ['/blueprints/new', '/marketplace/redis', '/blueprints', '/marketplace', '/marketplace', '/marketplace', '/marketplace'])
isteps = named(mpage, 'Steps', 'blueprint-install-steps')
check('install steps: Blueprint is titled with the chart, Change blueprint back to step 1',
      jq(expr_of(isteps, 'items'), {'name': 'redis'})[0], {'title': 'redis', 'eyebrow': 'Step 1', 'link': {'label': 'Change blueprint', 'navigateTo': '/blueprints/new'}})
check('install steps: no chart -> Blueprint · Selected', jq(expr_of(isteps, 'items'), {})[0], {'title': 'Blueprint', 'eyebrow': 'Step 1', 'description': 'Selected'})
check('wizard steps: the bars header on both pages', [named(mpage, 'Steps', n)['spec']['widgetData'].get('variant') for n in ('blueprint-new-steps', 'blueprint-install-steps')], ['bars', 'bars'])
check('install steps: Configure current, Review while the Form reviews',
      (isteps['spec']['widgetData']['current'], isteps['spec']['widgetData']['reviewCurrent']), (1, 2))

d = jq(detail_prog, {'name': 'redis', 'catalog': INDEX, 'compdefs': [{'name': 'redis', 'ns': 'team-alpha', 'version': '1.1.0', 'repo': 'redis', 'url': BASE}]})
href, prompt = ask(d['askHref'])
check('marketplace detail: -> self page', href, '/marketplace/redis')
check('marketplace detail: installed -> the prompt', prompt,
      'Tell me about the "redis" chart in the Marketplace (v1.2.0, Database, stable; installed here at v1.1.0): what it provisions, '
      'what it has created in my namespace, and whether it fits this platform.')
_, prompt = ask(jq(detail_prog, {'name': 'kafka', 'catalog': INDEX, 'compdefs': []})['askHref'])
check('marketplace detail: not installed -> the prompt', prompt,
      'Tell me about the "kafka" chart in the Marketplace (v3.0.0; not installed here): what it provisions, '
      'what installing it would create in my namespace, and whether it fits this platform.')
_, prompt = ask(jq(detail_prog, {'name': 'kafka', 'catalog': INDEX, 'compdefsError': ERR403})['askHref'])
check('marketplace detail: installed list refused -> says so', '; whether it is installed here could not be read)' in prompt, True)
missing = jq(detail_prog, {'name': 'nope', 'catalog': INDEX})
check('marketplace detail: not in the catalog -> no link', missing['askHref'], '')
dbtn = named(mpage, 'Button', 'marketplace-detail-ask-agentiko')
button_check('marketplace detail button', dbtn, d, 'askHref', '/marketplace')
check('marketplace detail actions: Ask, then Install', items_of(named(mpage, 'Flex', 'marketplace-detail-actions')),
      ['marketplace-detail-ask-agentiko', 'marketplace-detail-action'])

# --- the Marketplace tile: installed, and the action it offers (UX audit MKT-2) --------------------
OCI = [{'name': 'kafka-events', 'ns': 'krateo-system', 'version': '3.0.0', 'repo': '', 'url': 'oci://ghcr.io/krateo-blueprints/charts/kafka'},
       # Another chart, whose name only starts with "kafka": not an install of kafka.
       {'name': 'kafka-ui', 'ns': 'krateo-system', 'version': '1.0.0', 'repo': '', 'url': 'oci://ghcr.io/krateo-blueprints/charts/kafka-ui:1.0.0'}]
cards = {c['name']: c for c in run_cat(compdefs=INSTALLED + OCI, community='1')['cards']}
def tile(name):
    c = cards[name]
    return tuple(c.get(k) for k in ('installed', 'installedNs', 'installedName', 'actionLabel', 'actionIcon', 'actionPath'))
check('tile, helm-repo install -> Open', tile('redis'), (True, 'team-alpha', 'redis', 'Open', 'fa-arrow-up-right-from-square', 'blueprints/team-alpha/redis'))
check('tile, OCI install of the same chart name -> installed, Configure its own CD',
      tile('kafka'), (True, 'krateo-system', 'kafka-events', 'Open', 'fa-arrow-up-right-from-square', 'blueprints/krateo-system/kafka-events'))
check('tile, OCI install of the same chart name -> the badge', (cards['kafka']['installedIcon'], cards['kafka']['installedTooltip']),
      ('fa-circle-check', 'Installed · v3.0.0'))
check('tile, not installed -> Install', tile('web-app'), (True, 'team-alpha', 'web-app', 'Open', 'fa-arrow-up-right-from-square', 'blueprints/team-alpha/web-app'))
check('tile, an operator is not shopped here', 'cert-manager' in cards, False)
tagged = {c['name']: c for c in run_cat(compdefs=[dict(OCI[0], url='oci://ghcr.io/krateo-blueprints/charts/kafka:3.0.0')], community='1')['cards']}
check('tile, OCI url with a tag -> its chart name', tagged['kafka']['installed'], True)
other = {c['name']: c for c in run_cat(compdefs=[OCI[1]], community='1')['cards']}
check('tile, an OCI chart of another name -> not installed', (other['kafka']['installed'], other['kafka'].get('actionLabel')), (False, 'Install'))
grid = named(mpage, 'Listy', 'marketplace-grid')['spec']
check('grid, the card has Install and Open, each by catalog key and shown row by row', [(a['actionId'], a['label'], a['labelKey'], a['visibleWhenKey']) for a in grid['widgetData']['itemTemplate']['rowActions']],
      [('install', 'Install', 'app.shared.action.install', 'installVisible'), ('open', 'Open', 'app.marketplace.grid.action-open', 'openVisible')])
check('grid, Install is the primary button and Open (installed) the outlined one', [(a['actionId'], a['type']) for a in grid['widgetData']['itemTemplate']['rowActions']], [('install', 'primary'), ('open', 'default')])
check('grid, the tag and the certification footer are named by key fields', [grid['widgetData']['itemTemplate'][k] for k in ('secondaryTextKeyField', 'subSecondaryTextKeyField')], ['needKey', 'certKey'])
check('grid, the route is the row\'s (a leading "${" would be jq over the widget)',
      [a['path'] for a in grid['widgetData']['actions']['navigate'] if a['id'] == 'install'], ['/${actionPath}'])
row = jq(expr_of(named(mpage, 'Listy', 'marketplace-grid'), 'dataSource'), {'cards': [cards['kafka']]})[0]
check('grid, the row carries the action fields', (row.get('actionLabel'), row.get('actionIcon'), row.get('actionPath')),
      ('Open', 'fa-arrow-up-right-from-square', 'blueprints/krateo-system/kafka-events'))

# --- ONE RULE for the tile and the detail page (portal.marketplaceInstalledDefs) ------------------
# Chart identity, never the CD's own name: the two cases where the tile (repo + chart) and the page
# (CD name) used to disagree now agree, and so does every card over one set of CDs.
def detail_of(name, cds):
    return jq(detail_prog, {'name': name, 'catalog': INDEX, 'operators': OPS, 'compdefs': cds})
def tile_of(name, cds):
    return {c['name']: c for c in run_cat(compdefs=cds)['cards']}[name]
detail_action = expr_of(named(mpage, 'Button', 'marketplace-detail-action'), 'actions')
# 1. Installed through the Install form under another name: both installed, both open that CD.
custom = [{'name': 'my-redis', 'ns': 'team-alpha', 'version': '1.2.0', 'repo': 'redis', 'url': BASE}]
t, d = tile_of('redis', custom), detail_of('redis', custom)
check('one rule, custom name: tile installed, Configure my-redis', (t['installed'], t.get('actionPath')), (True, 'blueprints/team-alpha/my-redis'))
check('one rule, custom name: page installed', (d['installed'], d['installedNamespace'], d.get('installedName'), d['installedVersion']),
      (True, 'team-alpha', 'my-redis', '1.2.0'))
check('one rule, custom name: the page Create composition opens my-redis', jq(detail_action, d)['navigate'][0]['path'], '/blueprints/team-alpha/my-redis/new')
# 2. A CD named like the chart, installed from a repo that is not the catalog's: neither installed.
foreign = [{'name': 'kafka', 'ns': 'team-alpha', 'version': '3.0.0', 'repo': 'kafka', 'url': 'https://other.example/charts'}]
t, d = tile_of('kafka', foreign), detail_of('kafka', foreign)
check('one rule, same-named CD from a foreign repo: tile not installed', (t['installed'], t.get('actionLabel')), (False, 'Install'))
check('one rule, same-named CD from a foreign repo: page not installed', d['installed'], False)
check('one rule, same-named CD from a foreign repo: page offers Install', jq(detail_action, d)['navigate'][0]['path'], '/marketplace/kafka/install')
# 3. An OCI install of the chart's name (acme-feedback's case): both installed.
oci = [{'name': 'kafka-events', 'ns': 'krateo-system', 'version': '3.0.0', 'repo': '', 'url': 'oci://ghcr.io/krateo-blueprints/charts/kafka@sha256:abc'}]
check('one rule, OCI install: tile and page installed', (tile_of('kafka', oci)['installed'], detail_of('kafka', oci).get('installedName')), (True, 'kafka-events'))
# 4. Over one set of CDs, every card and its page agree.
mixed = INSTALLED + custom + foreign + oci + [{'name': 'cert-manager', 'ns': 'x', 'version': '1.0.0', 'repo': 'cert-manager', 'url': 'https://charts.example/operators'}]
tiles = {c['name']: c for c in run_cat(compdefs=mixed)['cards']}
check('one rule, every card agrees with its page',
      {n: (c['installed'], c['installedName']) for n, c in tiles.items()},
      {n: (detail_of(n, mixed)['installed'], detail_of(n, mixed).get('installedName') if detail_of(n, mixed)['installed'] else '') for n in tiles})
check('an operator\'s page finds it in the operators index', (detail_of('cert-manager', [])['found'], detail_of('cert-manager', [])['version']), (True, '1.0.0'))
check('the rule is one definition, included by both', all('def installedOf(' in p for p in (cat_prog, detail_prog)), True)

# --- ONE RULE for a chart's category (portal.marketplaceCategoryDefs, UX audit MKT-4/MKT-5) ------
# The krateo.io/category annotation when it is one of the eight, else the first of the chart's own
# keywords the fixed table lists (whole tokens), else none. The tile's tag, the chips and the detail
# page's Category row all read it (decided 2026-11-25: the derived category shows everywhere).
def entry(name, keywords=None, category=None, version='1.0.0'):
    e = {'name': name, 'version': version, 'urls': [f'{BASE}/{name}-{version}.tgz'], 'keywords': keywords or []}
    if category is not None:
        e['annotations'] = {'krateo.io/category': category}
    return [e]
CAT_INDEX = {'entries': {
    'aws-rds-stack': entry('aws-rds-stack', ['aws', 'rds'], 'Database'),           # annotation, any case
    'rds-chart': entry('rds-chart', ['aws', 'ack', 'kubernetes', 'rds']),        # keyword rds, after three unlisted
    'acm-chart': entry('acm-chart', ['acm', 'iam']),                             # the FIRST listed keyword wins
    'autoscaling-chart': entry('autoscaling-chart', ['kubernetes', 'autoscaling']),
    'agentgateway': entry('agentgateway', ['agentgateway', 'gateway']),          # whole token, not its own name
    'kube-thing': entry('kube-thing', ['kubernetes', 'ec2-like']),               # substrings only: none
    'odd-annotation': entry('odd-annotation', ['S3'], 'krateo'),                 # not one of the eight: keyword, any case
    'acme-feedback': entry('acme-feedback')}}                                     # nothing: none
mark(CAT_INDEX)
CAT_OPS = {'entries': {'cert-manager': [{'name': 'cert-manager', 'version': '1.0.0', 'urls': ['https://charts.example/operators/cm.tgz'],
                                         'keywords': ['cert-manager', 'security']}]}}
WANT_CAT = {'aws-rds-stack': 'Database', 'rds-chart': 'Database', 'acm-chart': 'Security', 'autoscaling-chart': 'Compute',
            'agentgateway': 'Network', 'kube-thing': '', 'odd-annotation': 'Storage', 'acme-feedback': '', 'cert-manager': 'Security'}
cat_cards = {c['name']: c for c in jq(cat_prog, {'catalog': CAT_INDEX, 'operators': CAT_OPS, 'compdefs': [], 'community': '1'})['cards']}
check('category rule: each tile\'s tag', {n: c.get('category') for n, c in cat_cards.items()}, {n: v for n, v in WANT_CAT.items() if n != 'cert-manager'})
check('category rule: the key beside the word', {n: c.get('categoryKey') for n, c in cat_cards.items()}, {n: v.lower() for n, v in WANT_CAT.items() if n != 'cert-manager'})

# --- THE TILE (UX audit MKT-5, approved mockup 2026-11-25) -----------------------------------------
# The glyph is the category's (the same rule as the tag), else the type's; every tile has two title
# lines (the tag, and the version badge) so every icon is 48 px; the footer names the type in words;
# one neutral tint for every tile (decided 2026-11-25), colour staying for the installed check.
WANT_GLYPH = {'aws-rds-stack': 'fa-database', 'rds-chart': 'fa-database', 'acm-chart': 'fa-shield-halved',
              'autoscaling-chart': 'fa-server', 'agentgateway': 'fa-network-wired', 'kube-thing': 'fa-layer-group',
              'odd-annotation': 'fa-hard-drive', 'acme-feedback': 'fa-layer-group', 'cert-manager': 'fa-shield-halved'}
check('tile: the glyph is the category\'s, else the type\'s', {n: c.get('icon') for n, c in cat_cards.items()}, {n: v for n, v in WANT_GLYPH.items() if n != 'cert-manager'})
check('tile: an operator is not in the shopping view', 'cert-manager' in cat_cards, False)
check('tile: one glyph per category, so the icon and the tag agree',
      {c['category']: c['icon'] for c in cat_cards.values() if c['category']},
      {'Database': 'fa-database', 'Security': 'fa-shield-halved', 'Compute': 'fa-server', 'Network': 'fa-network-wired', 'Storage': 'fa-hard-drive'})
tmpl = named(mpage, 'Listy', 'marketplace-grid')['spec']['widgetData']['itemTemplate']
check('tile: two title lines, the tag and the version badge (every icon 48 px)', (tmpl.get('secondaryText'), tmpl.get('subPrimaryText')), ('{needLabel}', 'v{version}'))
check('tile: the footer names the certification level', tmpl.get('subSecondaryText'), '{certLabel}')
check('tile: tinted by category, not by type', tmpl.get('color', {}).get('value'), '{categoryKey}')
check('tile: the type tint is gone from the catalog', any('typeColor' in c for c in cat_cards.values()), False)
row = jq(expr_of(named(mpage, 'Listy', 'marketplace-grid'), 'dataSource'), {'cards': [cat_cards['acm-chart']]})[0]
check('tile: the row carries what the template reads', {k: row.get(k) for k in ('version', 'certLabel')},
      {'version': '1.0.0', 'certLabel': 'Community'})
check('tile: the installed check keeps its colour', tmpl.get('status', {}).get('color'), '{installedColor}')

cat_details = {n: jq(detail_prog, {'name': n, 'catalog': CAT_INDEX, 'operators': CAT_OPS, 'compdefs': []}) for n in WANT_CAT}
check('category rule: the detail page says what the tile says', {n: d['category'] for n, d in cat_details.items()}, WANT_CAT)
about = expr_of(named(mpage, 'Descriptions', 'descriptions-marketplace-detail-about'), 'items')
check('category rule: the Category row, derived or annotated, and no row for none',
      {n: [i['value'] for i in jq(about, d) if i['label'] == 'Category'] for n, d in cat_details.items()},
      {n: ([v] if v else []) for n, v in WANT_CAT.items()})
check('category rule: one definition, included by both', all('def marketplaceCategory:' in p for p in (cat_prog, detail_prog)), True)

# --- THE FILTERS (UX audit MKT-4, approved mockup 2026-11-25) --------------------------------------
# Type chips and category chips with counts, the keywords as one Select whose options merge the
# keywords that pick the same charts, the order as a Select; each count is what the choice shows
# under the OTHER filters; an old ?category=<keyword> link still filters by that keyword.
def fxentry(name, need='', cert=False, kind='outcome'):
    ann = {}
    if kind: ann['krateo.io/kind'] = kind
    if need: ann['krateo.io/category'] = need
    e = {'name': name, 'version': '1.0.0', 'digest': 'sha256:' + name, 'urls': [f'{BASE}/{name}-1.0.0.tgz'], 'keywords': ['x'], 'annotations': ann}
    if cert: e['certified'] = 'true'
    return [e]
FX = {'entries': {
    'gcp-vm': fxentry('gcp-vm', 'virtual-machine', True),
    'aws-vm': fxentry('aws-vm', 'virtual-machine', True),
    'azure-vm': fxentry('azure-vm', 'virtual-machine'),
    'gke': fxentry('gke', 'kubernetes-cluster', True),
    'pg': fxentry('pg', 'database'),
    'single': fxentry('single', 'compute', kind=''),          # a single-resource wrapper: not an outcome
    'plain': fxentry('plain', kind='')}}
FX_OPS = {'entries': {'rds-op': [{'name': 'rds-op', 'version': '1.0.0', 'urls': ['https://charts.example/operators/rds-op.tgz'], 'keywords': ['rds']}]}}
def fx(**extras):
    return jq(cat_prog, dict({'catalog': FX, 'operators': FX_OPS, 'compdefs': []}, **extras))
def chips(out, key):
    return [(c['label'], c.get('count'), c.get('active')) for c in out.get(key, [])]
def qs_of(route):
    path, _, q = route.partition('?')
    return path, sorted(q.split('&')) if q else []
def filters_checks():
    global out
    out = fx()
    check('filters: only outcomes, and Krateo certified ones by default', sorted(c['name'] for c in out['cards']), ['aws-vm', 'gcp-vm', 'gke'])
    check('filters: the count says what is hidden and where the rest went', (out['countKey'], out['countParams']),
          ('app.marketplace.grid.count', {'count': 3, 'hidden': 2, 'other': 3}))
    out = fx(community='1')
    check('filters: Include community shows the community outcomes too', sorted(c['name'] for c in out['cards']), ['aws-vm', 'azure-vm', 'gcp-vm', 'gke', 'pg'])
    check('filters: certification on every card', {c['name']: c['certLabel'] for c in out['cards']},
          {'aws-vm': 'Krateo certified', 'azure-vm': 'Community', 'gcp-vm': 'Krateo certified', 'gke': 'Krateo certified', 'pg': 'Community'})
    check('filters: what you need chips, counted under the other filters', chips(out, 'categoryFacets'),
          [('Any', None, True), ('Virtual machine', 3, False), ('Database', 1, False), ('Kubernetes cluster', 1, False)])
    check('filters: the toggle is on', [(c['label'], c['active'], qs_of(c['route'])) for c in out['communityToggle']], [('Include community', True, ('/marketplace', []))])
    out = fx(community='1', category='virtual-machine')
    # CERTIFICATION: certified is a field of the catalog entry; an annotation does not certify; Approved here needs the onboarding evidence at the entry's digest.
    ann_only = fxentry('ann-only', 'database'); ann_only[0]['annotations']['krateo.io/certification'] = 'krateo-certified'
    check('certification: an annotation does not certify', [c['certLabel'] for c in fx(catalog={'entries': {'ann-only': ann_only}}, community='1')['cards']], ['Community'])
    dg = 'sha256:azure-vm'
    rec = {'name': 'blueprint-record-azure-vm', 'data': {'chart.digest': dg, 'chart.by': 'ann', 'validated.digest': dg, 'approved.by': 'bo', 'approved.digest': dg}}
    ro = {'azure-vm.last-test': 'Passed', 'azure-vm.tested-digest': dg}
    inst = [{'name': 'azure-vm', 'ns': 'team', 'version': '1.0.0', 'repo': '', 'url': 'oci://ghcr.io/x/charts/azure-vm'}]
    lab = lambda **kw: {c['name']: c['certLabel'] for c in fx(community='1', **kw)['cards']}['azure-vm']
    check('certification: Approved here from the onboarding evidence, installed', lab(records=[rec], rollout=ro, compdefs=inst), 'Approved here')
    check('certification: not installed -> Community', lab(records=[rec], rollout=ro), 'Community')
    check('certification: evidence at another digest -> Community', lab(records=[dict(rec, data=dict(rec['data'], **{'chart.digest': 'x'}))], rollout=ro, compdefs=inst), 'Community')
    check('certification: the evidence unreadable -> Community', lab(compdefs=inst), 'Community')
    check('certification: Approved here is shown without Include community', 'azure-vm' in [c['name'] for c in fx(records=[rec], rollout=ro, compdefs=inst)['cards']], True)
    check('filters: need filters the cards', [c['name'] for c in out['cards']], ['aws-vm', 'azure-vm', 'gcp-vm'])
    check('filters: a chip route keeps the other filters', qs_of(next(c['route'] for c in out['categoryFacets'] if c['label'] == 'Database')),
          ('/marketplace', ['category=database', 'community=1']))
    check('filters: the toggle route keeps the filters and turns it off', qs_of(out['communityToggle'][0]['route']), ('/marketplace', ['category=virtual-machine']))
    check('filters: no outcome in the catalog -> the reason, not an empty page', (fx(catalog={'entries': {'plain': FX['entries']['plain']}})['countKey'],
          fx(catalog={'entries': {'plain': FX['entries']['plain']}})['countParams']), ('app.marketplace.grid.empty-no-outcome', {'other': 2}))
    check('filters: every outcome community and the toggle off -> says so', (fx(catalog={'entries': {'pg': FX['entries']['pg']}})['countKey'],
          fx(catalog={'entries': {'pg': FX['entries']['pg']}})['countParams']), ('app.marketplace.grid.empty-community', {'count': 1}))
    check('filters: no toggle when every outcome is certified', fx(catalog={'entries': {'gke': FX['entries']['gke']}})['communityToggle'], [])
    check('filters: no keyword filter, no keyword options', ('keywordOptions' in out, 'selectedKeyword' in out), (False, False))
    check('filters: ?keyword= is ignored', len(fx(keyword='nomatch', community='1')['cards']), len(fx(community='1')['cards']))
    old = fx(category='x', community='1')
    check('filters: an old ?category=<keyword> link is the search for it', (len(old['cards']), old['selectedCategory']), (len(fx(community='1')['cards']), 'all'))
    check('filters: and its links say q=', qs_of(old['communityToggle'][0]['route']) if old['communityToggle'] else None, qs_of(fx(q='x', community='1')['communityToggle'][0]['route']) if fx(q='x', community='1')['communityToggle'] else None)
    check('filters: an explicit ?q= wins over an old ?category=<keyword>', [c['name'] for c in fx(category='x', q='gke', community='1')['cards']], ['gke'])
    check('filters: ?category= in any case', fx(category='Virtual-Machine', community='1')['selectedCategory'], 'virtual-machine')
    # A category the page has no key for yet shows its own name, never an empty chip, so the next value in the rule does not break the page.
    nw = fx(catalog={'entries': {'a': fxentry('a', 'identity', True), 'b': fxentry('b', 'brand-new-thing', True)}})['categoryFacets']
    check('filters: a known category carries its key; an unknown one shows its own name, readable, and no key (never an empty chip)',
          [(c['label'], c.get('labelKey')) for c in nw if c['key'] != 'all'], [('Brand new thing', None), ('Identity', 'app.marketplace.grid.need-identity')])
    check('filters: no chip is empty', [c for c in nw if not c['label']], [])
    check('filters: no category at all -> no what-you-need row', fx(catalog={'entries': {'x': fxentry('x')}}, community='1')['categoryFacets'], [])
    check('filters: the orders the index supports', fx()['sorts'], [{'value': 'name', 'label': 'Name (A–Z)'}, {'value': 'recent', 'label': 'Recently updated'}])
    page_items = items_of(named(mpage, 'Flex', 'page-marketplace'))
    check('filters: page order', page_items, ['marketplace-page-header', 'marketplace-filters-row', 'marketplace-count', 'marketplace-active-search', 'marketplace-grid'])
    row = named(mpage, 'Row', 'marketplace-filters-row')['spec']['widgetData']['items']
    check('filters: the toolbar, filters left and search right',
          [(i['resourceRefId'], i['size'], i.get('xs')) for i in row], [('marketplace-facets', 18, 24), ('marketplace-search-wrap', 6, 24)])
    check('filters: the filters', items_of(named(mpage, 'Flex', 'marketplace-facets')), ['marketplace-category-chips', 'marketplace-community-toggle'])
    check('filters: no keyword select, no type chips', [d['metadata']['name'] for d in mpage if d['metadata']['name'] in ('marketplace-keyword', 'marketplace-source-toggle')], [])
    header = named(mpage, 'PageHeader', 'marketplace-page-header')['spec']
    check('filters: no count beside the title', [t['forPath'] for t in header.get('widgetDataTemplate') or [] if t['forPath'] in ('counter', 'counterLabel')], [])
    grid_t = named(mpage, 'Listy', 'marketplace-grid')['spec']['widgetData']['itemTemplate']
    check('grid: the tile is tinted by what you need, gray otherwise, never red',
          (grid_t['color']['value'], sorted(grid_t['color']['map']), grid_t['color']['default'], 'red' in grid_t['color']['map'].values()),
          ('{categoryKey}', ['database', 'environment', 'kubernetes-cluster', 'network', 'storage', 'virtual-machine'], 'gray', False))
    check('grid: one verb per card (Install or Open, never both), no Details button', [a['actionId'] for a in grid_t['rowActions']], ['install', 'open'])
    check('every card shows exactly one of them, and one certification key', all((r['installVisible'], r['openVisible']) in (('true', 'false'), ('false', 'true')) and r['certKey'] in ('app.marketplace.grid.cert-krateo', 'app.marketplace.grid.cert-approved', 'app.marketplace.grid.cert-community') for r in jq(expr_of(named(mpage, 'Listy', 'marketplace-grid'), 'dataSource'), out)), True)
    rows = jq(expr_of(named(mpage, 'Listy', 'marketplace-grid'), 'dataSource'), out)
    check('grid: each row carries its need as the tint key', all(r.get('categoryKey') == c.get('need', '') for r, c in zip(rows, out['cards'])) and len(rows) > 0, True)
    check('filters: the category chips read categoryFacets', jq(expr_of(named(mpage, 'Listy', 'marketplace-category-chips'), 'dataSource'), out), out['categoryFacets'])
    check('filters: every widget over the catalog partitions by every filter',
          {d['metadata']['name']: sorted(set(d['spec']['keyExtras']) - {'spotlight'}) for d in mpage
           if d.get('kind') != 'RESTAction' and (d.get('spec', {}).get('apiRef') or {}).get('name') == 'blueprints-catalog'},
          {n: ['category', 'community', 'q', 'sort'] for n in ('marketplace-grid', 'marketplace-category-chips',
                                                                         'marketplace-community-toggle', 'marketplace-count', 'marketplace-page-header', 'marketplace-ask-agentiko',
                                                                         # /blueprints/new reads the same catalog (its other filters unset).
                                                                         'blueprint-new-ask-agentiko', 'blueprint-new-grid', 'blueprint-new-count',
                                                                         'blueprint-new-marketplace-note')})


# Run as one unit: on code without the filters a missing key is one failure, not a traceback.
try:
    filters_checks()
except (KeyError, TypeError, StopIteration, AssertionError) as exc:
    failures.append(f'filters: the catalog\'s output lacks what the filters read ({type(exc).__name__}: {exc})')

for f in failures:
    print(f'FAIL  {f}')
print(f'{"FAILED" if failures else "ok"}: Ask Agentiko on compositions, blueprints and marketplace'
      f' ({len(failures)} failure(s))')
raise SystemExit(1 if failures else 0)
