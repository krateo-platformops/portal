#!/usr/bin/env python3
"""
test-marketplace-registries — the registries an admin adds in Settings > Marketplace REACH the Marketplace.

The read path (portal.registriesSteps / portal.registriesDefs) was defined and tested, but no RESTAction used it: a second
registry's charts never appeared. This runs the marketplace-page chart's OWN RESTActions over fixtures and checks, for each:

  1. The grid: a chart a second registry carries is its own tile, with its own id (`<chart>~<registry>`), route and Install
     route, and is labelled with its registry when the same chart name appears twice; a chart only one place carries has no label.
  2. "From N registries": N is the built-in catalog plus the enabled registries that were READ (ok); hidden with none.
  3. A registry that could not be read, or the index that could not be read at all, is said on the page (never left out
     silently) and is not counted in N. A disabled registry adds nothing.
  4. The Details page and the Install page (form pre-fill and header) open THE REGISTRY'S entry: its version and its repo address,
     under the chart's own name, and the prerequisite checks read that entry too.
  5. CONTROLS: with marketplace.registries.enabled=false the chart renders no registryIndex step and the grid is the built-in catalog.

Usage: test-marketplace-registries.py. Needs helm and jq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_s = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_s); _s.loader.exec_module(tbi)

OUTCOME = {'krateo.io/kind': 'outcome'}
BUILTIN = 'https://krateo-blueprints.github.io/charts/blueprints'
ACME = 'https://charts.acme.example/blueprints'
fails = []
def expect(what, got, want):
    if got != want: fails.append(f'{what}: got {got!r}, want {want!r}')

def entry(name, v, base, ann=None):
    return {'name': name, 'version': v, 'digest': 'sha256:' + v.replace('.', '') * 8, 'urls': [f'{base}/{name}-{v}.tgz'],
            'annotations': dict(OUTCOME, **(ann or {}))}

def reg_index(regs, entries):
    """The fetcher's ConfigMap data: _registries.json plus one `<name>.json` per registry that left an index."""
    data = {'_registries.json': json.dumps([dict(name=n, enabled=e, ok=ok, result='ok' if ok else 'unreachable', lastFetch='2026-12-20T00:00:00Z', url=u)
                                            for n, e, ok, u in regs])}
    for n, ents in entries.items():
        data[n + '.json'] = json.dumps({'entries': ents})
    return {'data': data}

def catalog(entries):
    return tbi.snapshot_catalog(entries)

def grid(chart, resp):
    return tbi.resolve(chart, 'blueprints-catalog', dict({'compdefs': {'items': []}}, **resp), {'community': '1'})

def lines(out):
    return [(l['key'], l['params']) for l in out['registriesLines']]

def checks(chart):
    builtin = {'bp': [entry('bp', '1.0.0', BUILTIN)]}
    acme_entries = {'bp': [entry('bp', '2.0.0', ACME)], 'only-acme': [entry('only-acme', '1.0.0', ACME)]}
    two = reg_index([('acme', True, True, ACME)], {'acme': acme_entries})
    out = grid(chart, {'catalog': catalog(builtin), 'registryIndex': two})
    cards = {c['id']: c for c in out['cards']}
    expect('one tile per registry entry, the built-in under its plain id', sorted(cards), ['bp', 'bp~acme', 'only-acme~acme'])
    expect('the same chart in two places: each labelled, the built-in as the chart', (cards['bp']['title'], cards['bp~acme']['title']), ('bp', 'bp · acme'))
    expect('a chart only one registry carries has no label', cards['only-acme~acme']['title'], 'only-acme')
    expect('Install opens THAT registry\'s entry', (cards['bp']['actionPath'], cards['bp~acme']['actionPath']), ('marketplace/bp/install', 'marketplace/bp~acme/install'))
    expect('the version and repo each tile carries are its own', (cards['bp']['version'], cards['bp~acme']['version'], cards['bp~acme']['repoUrl']), ('1.0.0', '2.0.0', ACME))
    expect('From N registries: the catalog and the one that was read', lines(out), [('app.marketplace.grid.from-registries', {'count': 2})])
    # the grid row: id, title and registry reach the widget
    wd = tbi.widget(chart, 'Listy', 'marketplace-grid', 'dataSource', out, {})
    expect('the grid rows carry id and title', sorted((r['id'], r['title']) for r in wd), [('bp', 'bp'), ('bp~acme', 'bp · acme'), ('only-acme~acme', 'only-acme')])
    ln = tbi.widget(chart, 'Listy', 'marketplace-registries', 'dataSource', out, {})
    expect('the registries line widget shows the line', [r['key'] for r in ln], ['app.marketplace.grid.from-registries'])

    # hidden at 1, and a disabled registry adds nothing
    none = grid(chart, {'catalog': catalog(builtin)})
    expect('no registries: no line, the built-in tiles only', (none['registriesLines'], sorted(c['id'] for c in none['cards'])), ([], ['bp']))
    off = grid(chart, {'catalog': catalog(builtin), 'registryIndex': reg_index([('acme', False, True, ACME)], {'acme': acme_entries})})
    expect('a disabled registry adds no tile and is not counted', (sorted(c['id'] for c in off['cards']), off['registriesLines']), (['bp'], []))

    # a registry that could not be read is said, and not counted
    bad = grid(chart, {'catalog': catalog(builtin), 'registryIndex': reg_index([('acme', True, True, ACME), ('down', True, False, 'https://down.example/x')], {'acme': acme_entries})})
    expect('an unreadable registry is named, and N counts only what was read',
           lines(bad), [('app.marketplace.grid.from-registries', {'count': 2}), ('app.marketplace.grid.registries-failed', {'count': 1, 'names': 'down'})])
    only_bad = grid(chart, {'catalog': catalog(builtin), 'registryIndex': reg_index([('down', True, False, 'https://down.example/x')], {})})
    expect('with the only added registry unreadable there is no "From N", and the failure is said', lines(only_bad), [('app.marketplace.grid.registries-failed', {'count': 1, 'names': 'down'})])
    gone = grid(chart, {'catalog': catalog(builtin), 'registryIndex': 'ERROR'})
    expect('the index unreadable (a refusal): said, and the built-in catalog still shown', (lines(gone), sorted(c['id'] for c in gone['cards'])), ([('app.marketplace.grid.registries-unreadable', {})], ['bp']))

    # Details
    d = tbi.resolve(chart, 'marketplace-detail', {'catalog': catalog(builtin), 'registryIndex': two, 'compdefs': {'items': []}}, {'name': 'bp~acme'})
    expect('Details opens the registry\'s entry under the chart\'s name', (d['found'], d['name'], d['version'], d['chartUrl']), (True, 'bp', '2.0.0', f'{ACME}/bp-2.0.0.tgz'))
    d0 = tbi.resolve(chart, 'marketplace-detail', {'catalog': catalog(builtin), 'registryIndex': two, 'compdefs': {'items': []}}, {'name': 'bp'})
    expect('Details of the plain id is still the built-in entry', (d0['version'], d0['chartUrl']), ('1.0.0', f'{BUILTIN}/bp-1.0.0.tgz'))
    d2 = tbi.resolve(chart, 'marketplace-detail', {'catalog': catalog(builtin), 'registryIndex': two, 'compdefs': {'items': []}}, {'name': 'only-acme~acme'})
    expect('a chart only a registry carries has a Details page', (d2['found'], d2['name'], d2['version']), (True, 'only-acme', '1.0.0'))
    gone_d = tbi.resolve(chart, 'marketplace-detail', {'catalog': catalog(builtin), 'compdefs': {'items': []}}, {'name': 'bp~acme'})
    expect('CONTROL: without the registry index the route finds nothing, as an unknown chart', gone_d['found'], False)

    # THE SAME CHART IN TWO REGISTRIES: "installed" is the SOURCE (url + repo), not the name
    def cdoc(name, base, ns='krateo-system', version='1.0.0'):
        return {'metadata': {'name': name, 'namespace': ns}, 'spec': {'chart': {'version': version, 'repo': 'bp', 'url': base}},
                'status': {'apiVersion': 'composition.krateo.io/v1-0-0', 'resource': 'bps'}}
    def tiles(cds, regs=two):
        o = grid(chart, {'catalog': catalog(builtin), 'registryIndex': regs, 'compdefs': {'items': cds}})
        return {c['id']: c['installed'] for c in o['cards']}
    expect('installed from the first place: only ITS tile says installed', tiles([cdoc('bp', BUILTIN)]), {'bp': True, 'bp~acme': False, 'only-acme~acme': False})
    expect('installed from the second place: only ITS tile says installed', tiles([cdoc('bp', ACME)]), {'bp': False, 'bp~acme': True, 'only-acme~acme': False})
    expect('installed from both: both say installed', tiles([cdoc('bp', BUILTIN), cdoc('bp-acme', ACME)]), {'bp': True, 'bp~acme': True, 'only-acme~acme': False})
    expect('CONTROL: a name alone is not an install (a foreign repo under the same name)', tiles([cdoc('bp', 'https://elsewhere.example/x')]), {'bp': False, 'bp~acme': False, 'only-acme~acme': False})
    dd = lambda i, cds: tbi.resolve(chart, 'marketplace-detail', {'catalog': catalog(builtin), 'registryIndex': two, 'compdefs': {'items': cds}}, {'name': i})
    d_first, d_second = dd('bp~acme', [cdoc('bp', BUILTIN)]), dd('bp', [cdoc('bp', BUILTIN)])
    expect('the second place\'s page is NOT the installed one when only the first is installed (no Open to the wrong blueprint)',
           (d_first['installed'], d_first['blueprintHref'], d_second['installed'], d_second['blueprintHref']), (False, '', True, '/blueprints/krateo-system/bp'))
    d_inst = dd('bp~acme', [cdoc('bp', BUILTIN), cdoc('bp-acme', ACME)])
    expect('installed from the second place: its page opens THAT definition', (d_inst['installed'], d_inst['blueprintHref']), (True, '/blueprints/krateo-system/bp-acme'))

    # Install form + grid: the KIND is named after the chart (core-provider), so the same chart from another source is the same cluster-wide kind
    def kcd(name, base, ns='krateo-system', repo='bp', kind='Bp'):
        d = cdoc(name, base, ns=ns); d['spec']['chart']['repo'] = repo; d['status']['kind'] = kind
        return d
    def disc(kinds, groups=None):
        g = {'groups': [{'name': 'composition.krateo.io', 'versions': [{'version': 'v1-0-0'}]}]} if groups is None else groups
        return {'servedGroups': g, 'servedKinds': [{'groupVersion': 'composition.krateo.io/v1-0-0', 'resources': [r for k in kinds for r in ({'name': k.lower() + 's', 'kind': k}, {'name': k.lower() + 's/status', 'kind': k})]}]}
    def served_of(cds):
        return [c['status']['kind'] for c in cds if c.get('status', {}).get('kind')]
    def form(i, cds, served=None, digests=None, **extra):
        reg = two if digests is None else digests
        return tbi.resolve(chart, 'blueprint-install-formdef', dict(tbi.CLOSED, catalog=catalog(builtin), registryIndex=reg, compdefs={'items': cds}, **(disc(served_of(cds) if served is None else served) if 'servedGroups' not in extra else {}), **extra), {'name': i})
    def note(fd):
        return [(n['titleKey'], n['titleParams']) for n in fd['notices'] if n['titleKey'].startswith('app.marketplace.install.kind-')]
    f2 = form('bp~acme', [kcd('bp', BUILTIN)])
    expect('second place while the first creates the kind: button off, says which', (f2['submitDisabled'], note(f2)), (True, [('app.marketplace.install.kind-taken-builtin', {'kind': 'Bp', 'other': 'false', 'namespace': 'krateo-system'})]))
    expect('the sentence', [n['title'] for n in f2['notices']][0], 'This would create the same kind, Bp, as the blueprint from the built-in catalog. A platform can have only one of them.')
    f1 = form('bp', [kcd('anything', ACME)])
    expect('first place while the second creates the kind, whatever its definition is called: button off, names the registry', (f1['submitDisabled'], note(f1)), (True, [('app.marketplace.install.kind-taken-from', {'kind': 'Bp', 'other': 'false', 'namespace': 'krateo-system', 'registry': 'acme'})]))
    f3 = form('bp~acme', [kcd('bp', 'https://elsewhere.example/x')])
    expect('created by a source that is no entry: button off, source unnamed', (f3['submitDisabled'], [k for k, _ in note(f3)]), (True, ['app.marketplace.install.kind-taken-other']))
    fo = form('bp~acme', [kcd('bp', BUILTIN, ns='team-b')])
    expect('ANOTHER namespace blocks too, and the sentence says where', (fo['submitDisabled'], note(fo)[0][1]['other'], fo['notices'][0]['title'].endswith('It is installed in team-b.')), (True, 'true', True))
    expect('CONTROL: the kind from the entry\'s OWN source is not a clash (same source, any name)', (form('bp~acme', [kcd('mine', ACME)])['submitDisabled'], note(form('bp~acme', [kcd('mine', ACME)]))), (False, []))
    expect('CONTROL: a different chart (another kind), even with the same definition name: button on', form('bp~acme', [kcd('bp', BUILTIN, repo='other', kind='Other')])['submitDisabled'], False)
    expect('CONTROL: nothing creates the kind: button on', (form('bp~acme', [])['submitDisabled'], note(form('bp~acme', []))), (False, []))
    unr = tbi.resolve(chart, 'blueprint-install-formdef', dict(tbi.CLOSED, catalog=catalog(builtin), registryIndex=two, compdefs='ERROR', **disc(['Bp'])), {'name': 'bp~acme'})
    expect('definitions unreadable, kind served: nothing is proven, so off and said as could not be checked', (unr['submitDisabled'], [n['titleKey'] for n in unr['notices'] if 'kind-' in n['titleKey']]), (True, ['app.marketplace.install.kind-check-unreadable']))
    # WHAT THE PLATFORM SERVES (discovery of composition.krateo.io): the page is the only guard, the platform refuses nothing
    def titles(fd): return [(n['titleKey'], n.get('titleParams')) for n in fd['notices'] if n['titleKey'].startswith(('app.marketplace.install.kind-', 'app.marketplace.install.same-'))]
    fu = form('bp~acme', [], served=['Bp'])
    expect('served, and no visible definition explains it: off, "already in use ... ask an administrator"', (fu['submitDisabled'], titles(fu), fu['notices'][0]['title']),
           (True, [('app.marketplace.install.kind-in-use', {'kind': 'bp'})], "The kind bp is already in use on this platform. The blueprint may be installed already, where you can't see it. Ask an administrator."))
    expect('served: any name casing of the chart reaches the same kind (acronyms and separators do not matter)', form('bp~acme', [], served=['BP'])['submitDisabled'], True)
    expect('CONTROL: another kind is served, this one is free: button on', (form('bp~acme', [], served=['Other'])['submitDisabled'], titles(form('bp~acme', [], served=['Other']))), (False, []))
    expect('CONTROL: the group is not served at all (no composition yet): button on, nothing said', (form('bp~acme', [], served=[], servedGroups={'groups': [{'name': 'other.example', 'versions': [{'version': 'v1'}]}]}, servedKinds=[])['submitDisabled']), False)
    expect('CONTROL: served, and an install of THIS source explains it: button on', (form('bp~acme', [kcd('mine', ACME)])['submitDisabled'], titles(form('bp~acme', [kcd('mine', ACME)]))), (False, []))
    expect('a visible definition from another source wins over "in use": it names the registry', titles(form('bp', [kcd('anything', ACME)])), [('app.marketplace.install.kind-taken-from', {'kind': 'Bp', 'other': 'false', 'namespace': 'krateo-system', 'registry': 'acme'})])
    for what, extra in (('the group list could not be read', {'servedGroups': 'ERROR', 'servedKinds': []}),
                        ('a served version\'s document could not be read', {'servedKinds': []})):
        fx = form('bp~acme', [], served=['Bp'], **dict(disc(['Bp']), **extra))
        expect(f'{what}: off, "could not be checked"', (fx['submitDisabled'], [k for k, _ in titles(fx)]), (True, ['app.marketplace.install.kind-check-unreadable']))
    # the same blueprint (equal digests) is said so; different digests (a repackaged chart) say nothing about sameness
    sameidx = reg_index([('acme', True, True, ACME)], {'acme': {'bp': [entry('bp', '1.0.0', ACME)]}})
    fs = form('bp~acme', [kcd('bp', BUILTIN)], digests=sameidx)
    expect('equal digests: "the same blueprint as the one already installed from ..."', (fs['submitDisabled'], fs['notices'][0]['title'], fs['notices'][0]['titleKey']),
           (True, 'This is the same blueprint as the one already installed from the built-in catalog.', 'app.marketplace.install.same-blueprint-builtin'))
    fs2 = form('bp', [kcd('anything', ACME)], digests=sameidx)
    expect('equal digests, installed from a registry: names it', (fs2['notices'][0]['title'], fs2['notices'][0]['titleParams']), ('This is the same blueprint as the one already installed from acme.', {'kind': 'Bp', 'registry': 'acme'}))
    expect('CONTROL: different digests say nothing about sameness', [t[0] for t in titles(form('bp~acme', [kcd('bp', BUILTIN)]))], ['app.marketplace.install.kind-taken-builtin'])
    expect('CONTROL: no digest on either side (an https repo): nothing about sameness',
           [t[0] for t in titles(form('bp~acme', [kcd('bp', BUILTIN)], digests=reg_index([('acme', True, True, ACME)], {'acme': {'bp': [dict(entry('bp', '1.0.0', ACME), digest='')]}})))], ['app.marketplace.install.kind-taken-builtin'])
    gd = lambda extra, cds=(): {c['id']: (c['installBlocked'], c['installBlockedKey']) for c in grid(chart, dict({'catalog': catalog(builtin), 'registryIndex': two, 'compdefs': {'items': list(cds)}}, **extra))['cards']}
    expect('grid: served, no visible owner: both tiles off, "in use"', gd(disc(['Bp'])), {'bp': ('true', 'app.marketplace.grid.install-kind-in-use'), 'bp~acme': ('true', 'app.marketplace.grid.install-kind-in-use'), 'only-acme~acme': ('false', '')})
    expect('grid: discovery unreadable: every tile off, "could not be checked"', {k: v for k, v in gd({'servedGroups': 'ERROR', 'servedKinds': []}).items()},
           {k: ('true', 'app.marketplace.grid.install-kind-unchecked') for k in ('bp', 'bp~acme', 'only-acme~acme')})
    expect('CONTROL: grid with nothing served: no tile is blocked', gd(disc([])), {'bp': ('false', ''), 'bp~acme': ('false', ''), 'only-acme~acme': ('false', '')})
    expect('CONTROL: grid, the installed tile stays Open (not blocked) while served', gd(disc(['Bp']), [kcd('bp', BUILTIN)])['bp'], ('false', ''))
    # the grid keeps both tiles (R5) and switches the second one's Install off with the same reason
    gb = {c['id']: (c['installBlocked'], c['installBlockedKey'], c['installBlockedParams']) for c in grid(chart, {'catalog': catalog(builtin), 'registryIndex': two, 'compdefs': {'items': [kcd('bp', BUILTIN)]}, **disc(['Bp'])})['cards']}
    expect('grid: the first is installed (not blocked); the second tile stays, blocked with the reason; others untouched', gb,
           {'bp': ('false', '', {}), 'bp~acme': ('true', 'app.marketplace.grid.install-kind-taken', {'kind': 'Bp'}), 'only-acme~acme': ('false', '', {})})
    expect('CONTROL: nothing installed: no tile is blocked', {c['id']: c['installBlocked'] for c in grid(chart, {'catalog': catalog(builtin), 'registryIndex': two, **disc([])})['cards']}, {'bp': 'false', 'bp~acme': 'false', 'only-acme~acme': 'false'})
    gw = tbi.widget(chart, 'Listy', 'marketplace-grid', 'dataSource', grid(chart, {'catalog': catalog(builtin), 'registryIndex': two, 'compdefs': {'items': [kcd('bp', BUILTIN)]}, **disc(['Bp'])}), {})
    expect('the grid row carries the reason fields the Install action reads', {r['id']: (r['installBlockedKey'], r['installBlockedParams']) for r in gw if r['id'] == 'bp~acme'}, {'bp~acme': ('app.marketplace.grid.install-kind-taken', {'kind': 'Bp'})})
    # the reason text and its params are read from the row's fields; a static key beside them is looked up with no {kind} (a console warning for every tile)
    expect('the Install action has no static disabledReasonKey beside the key field', [ln.strip() for ln in open(os.path.join(REPO, 'helm', 'marketplace-page', 'templates', 'list.marketplace-grid.yaml')) if ln.strip().startswith('disabledReasonKey')], ['disabledReasonKeyField: installBlockedKey'])
    fw = tbi.widget(chart, 'Form', 'blueprint-install', 'submitDisabled', f2, {'name': 'bp~acme'})
    expect('the Form widget carries it', fw, True)

    # Install: form pre-fill and header
    resp = dict(tbi.CLOSED, catalog=catalog(builtin), registryIndex=two)
    f = tbi.resolve(chart, 'blueprint-install-formdef', resp, {'name': 'bp~acme'})
    expect('Install pre-fills the registry\'s repo address, chart name and version', f['initialValues']['chart'], {'url': ACME, 'repo': 'bp', 'version': '2.0.0'})
    f0 = tbi.resolve(chart, 'blueprint-install-formdef', resp, {'name': 'bp'})
    expect('Install of the plain id is the built-in entry', f0['initialValues']['chart'], {'url': BUILTIN, 'repo': 'bp', 'version': '1.0.0'})
    o = tbi.resolve(chart, 'blueprint-install-origin', resp, {'name': 'bp~acme'})
    expect('the install header names the chart, not the id', 'bp~acme' in json.dumps(o), False)

def controls():
    off = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page'), ['marketplace.registries.enabled=false']))
    for ra in ('blueprints-catalog', 'marketplace-detail', 'blueprint-install-formdef', 'blueprint-install-origin'):
        expect(f'CONTROL: registries off, {ra} has no registryIndex step', [s['name'] for s in off.get('RESTAction', ra)['spec']['api'] if s['name'] == 'registryIndex'], [])
    out = tbi.resolve(off, 'blueprints-catalog', {'catalog': catalog({'bp': [entry('bp', '1.0.0', BUILTIN)]}), 'compdefs': {'items': []}}, {'community': '1'})
    expect('CONTROL: registries off, the grid is the built-in catalog', (sorted(c['id'] for c in out['cards']), out['registriesLines']), (['bp'], []))

on = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page')))
for ra in ('blueprints-catalog', 'marketplace-detail', 'blueprint-install-formdef', 'blueprint-install-origin'):
    expect(f'{ra} reads the registries as the caller', [s['name'] for s in on.get('RESTAction', ra)['spec']['api'] if s['name'] == 'registryIndex'], ['registryIndex'])
checks(on)
controls()
for m in fails: print('FAIL:', m)
print(f'{len(fails)} failed')
sys.exit(1 if fails else 0)
