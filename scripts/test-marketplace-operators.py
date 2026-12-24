#!/usr/bin/env python3
"""
test-marketplace-operators — the Marketplace's Operators tab (portal marketplace-page).

The same page lists the blueprints a person shops for, or, with ?section=operators, the operators a platform team installs once. This runs the
chart's OWN blueprints-catalog RESTAction and the widgets that read it, over fixtures:

  1. The tab lists ONLY the entries the chart itself marks `krateo.io/kind: operator` (the operators index also holds CRD packs and status
     pages); the blueprint tab lists none of them. Nothing is inferred from a name.
  2. The cloud filter: All, then each cloud the operators' own annotation names, with the operators each would show; ?cloud= narrows the cards.
     An operator naming no cloud is under All only. No operator names a cloud: no filter is drawn.
  3. "Needed by N blueprints": the outcome blueprints whose NEWEST version declares `krateo.io/requires-<component>`, the component being the
     operator's `krateo.io/provides-component` (commas for several; none: no line, nothing derived from the name). No need, no line (never "Needed by 0"). `-crd`, `-crds` and `-reason`
     requirements are not components, so an operator is never "needed" by the definitions range of another.
  4. Twelve cards at a time: "Show N more" (?show=) while there are more than are shown, and the count line says how many of how many.
  5. Honest empty states: no operator marked at all (the catalog has none yet), and a search that matches none.
  6. The grid row carries the footer line (needed-by for an operator, the certification word for a blueprint) and the pager size; the
     category chips and the community toggle are not drawn on the Operators tab.
  7. EVERY widget that reads the catalog declares `section` and `cloud` in keyExtras (a cache cell must not be shared between the tabs).
  8. CONTROL: the catalog with the operator mark taken away has no card on the tab, so check 1 can fail.
With --crds DIR (a frontend-crds chart, as `helm pull --untar` leaves it) every widget resolved here is validated against its CRD, strictly.

Usage: test-marketplace-operators.py [--crds DIR]. Needs helm and jq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import importlib.util, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_s = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_s); _s.loader.exec_module(tbi)

BASE = 'https://krateo-blueprints.github.io/charts'
fails = []
def expect(what, got, want):
    if got != want: fails.append(f'{what}: got {got!r}, want {want!r}')

def op(name, v='1.0.0', manages=None, provides=None, kind='operator', **ann):
    a = dict(ann)
    if kind: a['krateo.io/kind'] = kind
    if manages: a['krateo.io/manages'] = manages
    if provides: a['krateo.io/provides-component'] = provides
    return {'name': name, 'version': v, 'description': f'{name} operator', 'digest': 'sha256:' + name.encode().hex()[:8] * 8, 'urls': [f'{BASE}/operators/{name}-{v}.tgz'], 'annotations': a}

def bp(name, v='1.0.0', **ann):
    return {'name': name, 'version': v, 'description': f'{name} blueprint', 'digest': 'sha256:' + name.encode().hex()[:8] * 8, 'urls': [f'{BASE}/blueprints/{name}-{v}.tgz'],
            'annotations': dict({'krateo.io/kind': 'outcome'}, **ann)}

def grid(chart, blueprints, operators, extras=None):
    snap = tbi.snapshot_catalog(blueprints, operators)
    resp = {'catalog': snap, 'operators': snap, 'compdefs': {'items': []}}
    return tbi.resolve(chart, 'blueprints-catalog', resp, dict({'community': '1'}, **(extras or {}))), resp

def names(out): return [c['name'] for c in out['cards']]

def checks(chart):
    ops = {'ec2-chart': [op('ec2-chart', '1.28.0', manages='aws', provides='ec2-chart')],
           'rds-chart': [op('rds-chart', '1.4.0', manages='aws,ovhcloud', provides='rds,rds-extra')],
           'aso-chart': [op('aso-chart', '2.1.0', manages='azure', provides='azure-service-operator')],
           'gcp-chart': [op('gcp-chart', '1.0.0', manages='google-cloud')],
           'odd-chart': [op('odd-chart', '1.0.0', manages='ovh', provides='ec2-chart')],   # unknown id: never dropped; a second provider of one component
           'plain-chart': [op('plain-chart', '0.5.0')],
           'crd-pack': [op('crd-pack', '1.0.0', kind=None)],
           'status-page': [op('status-page', '1.0.0', kind='application')]}
    bps = {'web': [bp('web', '1.4.0', **{'krateo.io/requires-ec2-chart': '>=1.0.0', 'krateo.io/requires-rds': '>=1.0'})],
           'old-web': [bp('old-web', '1.0.0'), bp('old-web', '0.9.0', **{'krateo.io/requires-ec2-chart': '>=1.0.0'})],   # newest first, as a helm index lists them
           'defs-only': [bp('defs-only', '1.0.0', **{'krateo.io/requires-ec2-chart-crd': '>=1.28.0', 'krateo.io/requires-rds-reason': 'why'})],
           'azure-app': [bp('azure-app', '1.0.0', **{'krateo.io/requires-azure-service-operator': '>=2'})]}
    # 1. which entries are operators; the blueprint tab lists none of them
    out, _ = grid(chart, bps, ops, {'section': 'operators'})
    expect('the Operators tab lists the marked operators only, the ones blueprints need first, then by name', names(out), ['aso-chart', 'ec2-chart', 'odd-chart', 'rds-chart', 'gcp-chart', 'plain-chart'])
    expect('the section is reported', out['section'], 'operators')
    bt, _ = grid(chart, bps, ops)
    expect('the blueprint tab lists the outcomes and no operator', names(bt), ['azure-app', 'defs-only', 'old-web', 'web'])
    expect('the blueprint tab has no cloud filter and a 24-card pager', (bt['cloudFacets'], bt['pageSize']), ([], 24))
    # 2. cloud facets
    expect('All, then each cloud with what it shows', [(f['key'], f['count'], f['active']) for f in out['cloudFacets']], [('all', 6, True), ('aws', 2, False), ('google-cloud', 1, False), ('azure', 1, False), ('ovhcloud', 1, False)])
    expect('the chips are labelled as the clouds are called', [f['label'] for f in out['cloudFacets']], ['All', 'AWS', 'Google Cloud', 'Microsoft Azure', 'OVHcloud'])
    expect('a chip keeps the section in its route', out['cloudFacets'][1]['route'], '/marketplace?community=1&section=operators&cloud=aws')
    aws, _ = grid(chart, bps, ops, {'section': 'operators', 'cloud': 'aws'})
    expect('?cloud=aws narrows the cards, the other clouds keep their counts', (names(aws), [(f['key'], f['count'], f['active']) for f in aws['cloudFacets']]),
           (['ec2-chart', 'rds-chart'], [('all', 6, False), ('aws', 2, True), ('google-cloud', 1, False), ('azure', 1, False), ('ovhcloud', 1, False)]))
    nocloud, _ = grid(chart, bps, {'plain-chart': ops['plain-chart']}, {'section': 'operators'})
    expect('no operator names a cloud: no filter', nocloud['cloudFacets'], [])
    # 3. needed by
    by = {c['name']: (c['neededByCount'], [b['name'] for b in c['neededByList']], c['neededLabel'], c['neededKey'], c['neededParams']) for c in out['cards']}
    expect('ec2-chart is needed by web (newest version only), by its chart name', by['ec2-chart'], (1, ['web'], 'Needed by 1 blueprint', 'app.marketplace.operators.needed-by', {'count': 1}))
    expect('rds-chart provides rds', by['rds-chart'][:2], (1, ['web']))
    expect('aso-chart provides azure-service-operator', by['aso-chart'][:2], (1, ['azure-app']))
    expect('an operator nobody needs has no line, never "Needed by 0"', (by['gcp-chart'][0], by['gcp-chart'][2], by['gcp-chart'][3], by['gcp-chart'][4]), (0, '', '', {}))
    expect('a -crds or -reason requirement names no component', [n for n, v in by.items() if 'defs-only' in v[1]], [])
    two, _ = grid(chart, dict(bps, extra=[bp('extra', '1.0.0', **{'krateo.io/requires-ec2-chart': '>=1.0.0'})]), ops, {'section': 'operators'})
    expect('two blueprints, plural', [(c['neededByCount'], c['neededLabel']) for c in two['cards'] if c['name'] == 'ec2-chart'], [(2, 'Needed by 2 blueprints')])
    expect('a chip is labelled by the catalog key of the runs-on name', [f.get('labelKey') for f in out['cloudFacets']][1:3], ['app.marketplace.where.aws', 'app.marketplace.where.google-cloud'])
    odd = {c['name']: c for c in out['cards']}['odd-chart']
    expect('an unknown manages id is kept apart, never in a filter', (odd['managesIds'], odd['managesUnknown']), ([], ['ovh']))
    expect('two operators providing one component are both counted for it', sorted(c['name'] for c in out['cards'] if c['neededByCount'] and 'web' in [b['name'] for b in c['neededByList']]), ['ec2-chart', 'odd-chart', 'rds-chart'])
    miss, _ = grid(chart, bps, {'m': [op('m', '1.0.0', manages='aws')]}, {'section': 'operators'})
    expect('without provides-component there is no line, whatever the chart is called', (miss['cards'][0]['neededByCount'], miss['cards'][0]['neededLabel']), (0, ''))
    # display-name: the title on the card, the chart's name still found by search, a long or multi-line value cut visibly
    ops2 = dict(ops, **{'ec2-chart': [op('ec2-chart', '1.28.0', manages='aws', provides='ec2-chart', **{'krateo.io/display-name': 'Amazon EC2'})],
                        'rds-chart': [op('rds-chart', '1.4.0', manages='aws', provides='rds', **{'krateo.io/display-name': 'R' * 70 + chr(10) + 'second line'})]})
    d, _ = grid(chart, bps, ops2, {'section': 'operators'})
    ti = {c['name']: c['title'] for c in d['cards']}
    expect('display-name is the card title; without it the chart name', (ti['ec2-chart'], ti['aso-chart']), ('Amazon EC2', 'aso-chart'))
    expect('a long or two-line display-name is one line, cut at 60 with an ellipsis', ti['rds-chart'], 'R' * 59 + chr(0x2026))
    s1, _ = grid(chart, bps, ops2, {'section': 'operators', 'q': 'amazon'})
    s2, _ = grid(chart, bps, ops2, {'section': 'operators', 'q': 'ec2-chart'})
    expect('search finds the title and the chart name', (names(s1), names(s2)), (['ec2-chart'], ['ec2-chart']))
    bt2, _ = grid(chart, {'web': [bp('web', '1.4.0', **{'krateo.io/display-name': 'Web server'})]}, ops, {})
    expect('a blueprint card takes the title too', [c['title'] for c in bt2['cards'] if c['name'] == 'web'], ['Web server'])
    ti2 = {'b-chart': [op('b-chart', manages='aws', **{'krateo.io/display-name': 'Zeta'})], 'a-chart': [op('a-chart', manages='aws', **{'krateo.io/display-name': 'alpha'})],
           'c-chart': [op('c-chart', manages='aws', **{'krateo.io/display-name': 'Beta'})], 'd-chart': [op('d-chart', manages='aws')]}
    st, _ = grid(chart, {}, ti2, {'section': 'operators'})
    expect('cards sort by the visible title, case-insensitively, the chart name breaking ties', names(st), ['a-chart', 'c-chart', 'd-chart', 'b-chart'])
    bt3, _ = grid(chart, {'aws-store': [bp('aws-store', '1.0.0')], 'blob': [bp('blob', '1.0.0')], 'aws-web-server': [bp('aws-web-server', '1.0.0', **{'krateo.io/display-name': 'Web server on AWS'})]}, {}, {})
    expect('blueprints too: Web server on AWS sorts under W, not under aws-', names(bt3), ['aws-store', 'blob', 'aws-web-server'])
    # 4. twelve at a time
    many = {f'op{i:02d}': [op(f'op{i:02d}', manages='aws')] for i in range(30)}
    m1, _ = grid(chart, {}, many, {'section': 'operators'})
    expect('twelve cards, the count line, Show 12 more', (len(m1['cards']), m1['countKey'], m1['countParams'], [(s['label'], s['labelParams']) for s in m1['showMore']]),
           (12, 'app.marketplace.operators.count', {'shown': 12, 'total': 30, 'installed': 0}, [('Show 12 more', {'count': 12})]))
    expect('Show more keeps the section and the cloud and asks for the next twelve', 'show=2' in m1['showMore'][0]['route'] and 'section=operators' in m1['showMore'][0]['route'], True)
    m2, _ = grid(chart, {}, many, {'section': 'operators', 'show': '2'})
    expect('?show=2: twenty-four cards, the last six are offered', (len(m2['cards']), m2['countParams']['shown'], [s['label'] for s in m2['showMore']]), (24, 24, ['Show 6 more']))
    m3, _ = grid(chart, {}, many, {'section': 'operators', 'show': '3'})
    expect('?show=3: all thirty, nothing more to show', (len(m3['cards']), m3['countParams']['shown'], m3['showMore']), (30, 30, []))
    expect('an unreadable ?show= is the first page', len(grid(chart, {}, many, {'section': 'operators', 'show': 'x'})[0]['cards']), 12)
    # 5. empty states
    none, _ = grid(chart, bps, {'crd-pack': ops['crd-pack']}, {'section': 'operators'})
    expect('no operator marked: the honest empty state', (none['cards'], none['countKey']), ([], 'app.marketplace.operators.empty-none'))
    miss, _ = grid(chart, bps, ops, {'section': 'operators', 'q': 'zzz-nothing'})
    expect('a search with no match', (miss['cards'], miss['countKey']), ([], 'app.marketplace.operators.empty-filters'))
    find, _ = grid(chart, bps, ops, {'section': 'operators', 'q': 'rds'})
    expect('search works on the tab', names(find), ['rds-chart'])
    # 6. the widgets
    g = tbi.resolved_widget(chart, 'Listy', 'marketplace-grid', out, {'section': 'operators'}, 'operators grid')
    rows = {r['name']: r for r in g['spec']['widgetData']['dataSource']}
    expect('the operator row footer is the needed-by line, by key and params', (rows['ec2-chart']['footLabel'], rows['ec2-chart']['footKey'], rows['ec2-chart']['footParams']), ('Needed by 1 blueprint', 'app.marketplace.operators.needed-by', {'count': 1}))
    expect('an operator nobody needs has an empty footer', (rows['gcp-chart']['footLabel'], rows['gcp-chart']['footKey']), ('', ''))
    expect('the operators pager holds every card of the page', g['spec']['widgetData']['pagination']['pageSize'], 1000)
    gb = tbi.resolved_widget(chart, 'Listy', 'marketplace-grid', bt, {}, 'blueprints grid')
    brow = gb['spec']['widgetData']['dataSource'][0]
    expect('a blueprint row keeps the certification footer', (brow['footLabel'], brow['footKey'], gb['spec']['widgetData']['pagination']['pageSize']), ('Community', 'app.marketplace.grid.cert-community', 24))
    # THE FRONTEND TAKES A `<x>Key` AWAY when <x> is a translatable field and the row has no literal <x> beside it (it writes the text into <x> and drops the key and its params):
    # the tile template then finds nothing under its KeyField and shows the English literal. A row may carry `<x>Key` only beside its own `<x>` (or where <x> is not translatable).
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from _translatable_fields import TRANSLATABLE_FIELD_NAMES as TR
    taken = lambda row: sorted(k for k in row if k.endswith('Key') and k[:-3] in TR and k[:-3] not in row)
    expect('CONTROL the check itself sees the fault: a row with footerKey and no footer', taken({'footerKey': 'k', 'footerLabel': 'x'}), ['footerKey'])
    expect('CONTROL ... and lets a key beside its own literal through', taken({'titleKey': 'k', 'title': 'x'}), [])
    expect('no tile row of either tab carries a key the frontend would take away', (sorted({k for r in rows.values() for k in taken(r)}), taken(brow)), ([], []))
    expect('no category chips and no community toggle on the Operators tab', (out['categoryFacets'], out['communityToggle']), ([], []))
    cc = tbi.resolved_widget(chart, 'Listy', 'marketplace-cloud-chips', out, {'section': 'operators'}, 'cloud chips')
    expect('the cloud chips widget carries the facets', [r['key'] for r in cc['spec']['widgetData']['dataSource']], ['all', 'aws', 'google-cloud', 'azure', 'ovhcloud'])
    sm = tbi.resolved_widget(chart, 'Listy', 'marketplace-show-more', m1, {'section': 'operators'}, 'show more')
    expect('Show more is one chip, its count a parameter', [(r['labelKey'], r['labelParams']) for r in sm['spec']['widgetData']['dataSource']], [('app.marketplace.operators.show-more', {'count': 12})])
    tbi.resolved_widget(chart, 'Paragraph', 'marketplace-count', out, {'section': 'operators'}, 'operators count')
    tbi.resolved_widget(chart, 'Paragraph', 'marketplace-count', bt, {}, 'blueprints count')
    tbi.resolved_widget(chart, 'PageHeader', 'marketplace-page-header', out, {}, 'page header')
    RESOLVED_STATIC = [('Segmented', 'marketplace-section')]
    for kind, name in RESOLVED_STATIC:
        tbi.RESOLVED.append((f'{name}', chart.get(kind, name)))
    expect('the section switch writes ?section=, Blueprints is the default', (chart.get('Segmented', 'marketplace-section')['spec']['widgetData']['queryParam'], chart.get('Segmented', 'marketplace-section')['spec']['widgetData']['defaultValue']), ('section', 'blueprints'))
    # 7. every widget reading the catalog partitions its cache by section and cloud
    readers = [(d['kind'], d['metadata']['name'], d['spec'].get('keyExtras') or []) for d in chart.docs
               if d.get('kind') != 'RESTAction' and (d.get('spec', {}).get('apiRef') or {}).get('name') == 'blueprints-catalog'
               and d['metadata']['name'] != 'marketplace-registries']   # "From N registries" counts the registries read, which no tab changes
    expect('there are catalog readers', len(readers) >= 8, True)
    for kind, name, ke in readers:
        for k in ('section', 'cloud'):
            if k not in ke: fails.append(f'{kind}/{name} reads the catalog but keyExtras lacks {k}: {ke}')
    expect('the active-search chip (no apiRef) keeps section and cloud when it removes the search', all(k in chart.get('Listy', 'marketplace-active-search')['spec']['keyExtras'] for k in ('section', 'cloud')), True)
    ch = chart.get('Listy', 'marketplace-active-search')['spec']['widgetDataTemplate'][0]['expression']
    expect('and in the link it writes', '"cloud", "community", "section", "sort"' in ch, True)
    # 8. control: without the mark there is no card
    unmarked = {k: [dict(e, annotations={a: v for a, v in e['annotations'].items() if a != 'krateo.io/kind'}) for e in v] for k, v in ops.items()}
    ctl, _ = grid(chart, bps, unmarked, {'section': 'operators'})
    expect('CONTROL: the mark taken away, the tab is empty', names(ctl), [])
    # 9. THE INSTALL BUTTON of an operator card: the grid row carries installBlocked, which the Install action locks on (the text 'true'). An operator that CAN be installed has a
    # usable button; the lock is only for a kind that is taken, or for a platform whose served kinds could not be read (the first overview picture had no discovery: every Install grey).
    def served(kinds, groups=None):
        g = {'groups': [{'name': 'composition.krateo.io', 'versions': [{'version': 'v1-28-0'}]}]} if groups is None else groups
        return {'servedGroups': g, 'servedKinds': [{'groupVersion': 'composition.krateo.io/v1-28-0', 'resources': [r for k in kinds for r in ({'name': k.lower() + 's', 'kind': k}, {'name': k.lower() + 's/status', 'kind': k})]}]}
    def ins(extra):
        snap = tbi.snapshot_catalog(bps, ops)
        out = tbi.resolve(chart, 'blueprints-catalog', dict({'catalog': snap, 'operators': snap, 'compdefs': {'items': []}}, **extra), {'community': '1', 'section': 'operators'})
        return {c['name']: (c['installVisible'], c['installBlocked'], c['installBlockedKey']) for c in out['cards']}
    free = ins(served([]))
    expect('installable operators (discovery read, no kind taken): Install shown and NOT locked', set(free.values()), {('true', 'false', '')})
    expect('CONTROL: discovery that could not be read locks every Install, with the unchecked reason', {v[1:] for v in ins(served([], groups={})).values()}, {('true', 'app.marketplace.grid.install-kind-unchecked')})
    taken = ins(served(['Ec2Chart', 'Ec2ChartX', 'ec2chart']))
    expect('a kind already served by something else locks that one card, with its reason, and no other', {n: v[1] for n, v in taken.items() if v[1] == 'true'}, {'ec2-chart': 'true'})
    expect('the locked card says why by key', taken['ec2-chart'][2] in ('app.marketplace.grid.install-kind-in-use', 'app.marketplace.grid.install-kind-taken'), True)
    expect('the others stay usable', {n for n, v in taken.items() if v[1] == 'false'}, set(taken) - {'ec2-chart'})

    # 10. THE REAL OPERATORS INDEX (0.5.0, trimmed to four operators and their definitions): `requires-crd` names only each operator's OWN definitions, so on a platform that has none of them every
    # Install is usable, and with one operator's kind served only that card changes. The index is the fixture, not an invented one; nothing here may depend on its version number.
    real = json.load(open(os.path.join(HERE, 'fixtures', 'operators-index-real-0.5.0.json')))['entries']
    realops = sorted(n for n, v in real.items() if v[0]['annotations'].get('krateo.io/kind') == 'operator')
    def rins(extra):
        snap = tbi.snapshot_catalog({}, real)
        out = tbi.resolve(chart, 'blueprints-catalog', dict({'catalog': snap, 'operators': snap, 'compdefs': {'items': []}}, **extra), {'community': '1', 'section': 'operators'})
        return {c['name']: (c['installVisible'], c['installBlocked']) for c in out['cards']}
    kind_of = lambda n: ''.join(w.capitalize() for w in n.split('-'))
    expect('real index: the four operators are the cards, their definitions are not', sorted(rins(served([]))), realops)
    expect('real index, no kind served: every Install is usable', set(rins(served([])).values()), {('true', 'false')})
    one = rins(served([kind_of('krateo-aws-ack-s3')]))
    expect('real index, one operator kind served: only that card is locked', {n for n, v in one.items() if v[1] == 'true'}, {'krateo-aws-ack-s3'})
    expect('real index: another operator kind served locks only its own card', {n for n, v in rins(served([kind_of('krateo-aws-ack-eks')])).items() if v[1] == 'true'}, {'krateo-aws-ack-eks'})

chart = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page')))
checks(chart)
args = sys.argv[1:]
if '--crds' in args:
    problems = tbi.validate_resolved(args[args.index('--crds') + 1])
    for p in dict.fromkeys(problems): fails.append('CRD: ' + p)
    print(f'{len(tbi.RESOLVED)} resolved widgets checked against their CRDs')
for m in fails: print('FAIL:', m)
print(f'{len(fails)} failed')
sys.exit(1 if fails else 0)
