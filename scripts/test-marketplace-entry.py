#!/usr/bin/env python3
"""The Marketplace entry page (MKT-3), over the chart's OWN jq: installed here (compositions with health, update,
Create composition), not installed, prerequisites as declared, versions as the registry lists them, and a refused
composition list said rather than shown as none. Usage: test-marketplace-entry.py. Exit code = failed checks."""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util, os, sys, copy
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_s = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_s); _s.loader.exec_module(tbi)

BASE = 'https://krateo-blueprints.github.io/charts/blueprints'
def entry(v, ann=None):
    return {'name': 'bp', 'version': v, 'digest': 'sha256:' + v.replace('.', '') * 8, 'urls': [f'{BASE}/bp-{v}.tgz'],
            'annotations': ann or {}, 'maintainers': [{'name': 'Team', 'email': 't@example.com'}]}
def cd(version='1.3.0', ns='krateo-system'):
    return {'metadata': {'name': 'bp', 'namespace': ns}, 'spec': {'chart': {'version': version, 'repo': 'bp', 'url': BASE}},
            'status': {'apiVersion': 'composition.krateo.io/v' + version.replace('.', '-'), 'resource': 'bps'}}
def proj(c):
    return {'name': c['metadata']['name'], 'ns': c['metadata']['namespace'], 'version': c['spec']['chart']['version'], 'repo': 'bp', 'url': BASE,
            'apiVersion': c['status']['apiVersion'], 'resource': 'bps'}
def comp(name, ns, status, reason):
    return {'apiVersion': 'composition.krateo.io/v1-3-0', 'kind': 'Bp', 'metadata': {'name': name, 'namespace': ns, 'creationTimestamp': '2026-01-0%dT00:00:00Z' % len(name)},
            'status': {'conditions': [{'type': 'Ready', 'status': status, 'reason': reason}]}}

def detail(chart, versions, compdefs, comps='NONE', ann=None, crds=None, records=None, rollout=None, certified=False, components=None):
    resp = {'catalog': tbi.snapshot_catalog({'bp': [dict(entry(v, ann), **({'certified': 'true'} if certified else {})) for v in versions]}), 'compdefs': {'items': compdefs}}
    if crds is not None: resp['crds'] = crds
    if components is not None: resp['components'] = components
    if records is not None: resp['records'] = {'items': records}
    if rollout is not None: resp['rollout'] = {'data': rollout}
    if comps == 'ERROR': resp['comps'] = 'ERROR'
    elif comps != 'NONE': resp['comps'] = {'items': comps}
    return tbi.resolve(chart, 'marketplace-detail', resp, {'name': 'bp'})

fails = []
def expect(what, got, want):
    if got != want: fails.append(f'{what}: got {got!r}, want {want!r}')

def checks(chart):
    out = detail(chart, ['1.4.0', '1.3.0'], [cd()], [comp('a', 'shop', 'True', 'Available'), comp('bb', 'shop', 'False', 'ReconcileFailed')],
                 {'krateo.io/requires-x': '>= 1', 'krateo.io/requires-x-reason': 'because'})
    expect('installed', out['installed'], True)
    expect('update offered', out['updateTo'], '1.4.0')
    expect('create href', out['createHref'], '/blueprints/krateo-system/bp/new')
    expect('compositions listed', (out['compositionsState'], out['compositionsCount']), ('listed', 2))
    expect('health words, with the shared catalog keys', sorted((r['readyLabel'], r['readyKey']) for r in out['compositionRows']), [('Not ready', 'app.shared.composition-state.failed'), ('Ready', 'app.shared.composition-state.healthy')])
    expect('prereqs', [(p['name'], p['range'], p['why']) for p in out['prerequisites']], [('x', '>= 1 · not found here', 'because')])
    expect('versions', [(v['version'], v['label']) for v in out['versionRows']], [('1.4.0', 'Latest in this registry'), ('1.3.0', 'Installed here')])
    expect('installed version not listed is still shown', [v['version'] for v in detail(chart, ['1.4.0'], [cd('1.2.0')], [])['versionRows']], ['1.4.0', '1.2.0'])
    expect('header badges: certified from the entry, approved only with the onboarding evidence, neither is community',
           [(detail(chart, ['1.4.0'], [], [], certified=c)['certified'], detail(chart, ['1.4.0'], [cd('1.4.0')], [], certified=c)['approved']) for c in (True, False)], [(True, False), (False, False)])
    nk = lambda vs, cds: (lambda o: (o['versionsNote'], o['versionsNoteParams']['version']))(detail(chart, vs, cds, []))
    expect('versions note: the installed version the index no longer lists is explained', nk(['1.4.0'], [cd('1.2.0')]), ('unlisted', '1.2.0'))
    expect('versions note: an index that lists a single version says so', nk(['1.1.2'], []), ('single', ''))
    expect('versions note: nothing to say when the index lists several', nk(['1.4.0', '1.3.0'], [cd('1.3.0')]), ('', ''))
    up = detail(chart, ['1.3.0'], [cd()], [])
    expect('no update when current', up['updateTo'], '')
    expect('installed, no compositions', up['compositionsState'], 'empty')
    err = detail(chart, ['1.3.0'], [cd()], 'ERROR')
    expect('refused list is said, not none', err['compositionsState'], 'failed')
    rich = copy.deepcopy(detail(chart, ['1.3.0'], []))
    resp_entry = entry('1.3.0'); resp_entry.update({'keywords': ['database', 'cache'], 'home': 'https://example.org/bp', 'sources': ['https://github.com/example/bp']})
    rd = tbi.resolve(chart, 'marketplace-detail', {'catalog': tbi.snapshot_catalog({'bp': [resp_entry]}), 'compdefs': {'items': []}}, {'name': 'bp'})
    expect('keywords, home and source are carried', (rd['keywordsText'], rd['home'], rd['sources']), ('database, cache', 'https://example.org/bp', ['https://github.com/example/bp']))
    about = chart.get('Descriptions', 'descriptions-marketplace-detail-about')
    rows = tbi.jq(about['spec']['widgetDataTemplate'][0]['expression'][2:-1] if about['spec']['widgetDataTemplate'][0]['forPath'] == 'items' else '.', rd)
    expect('the About card has Keywords, and Home and Source as links', ([r['value'] for r in rows if r['label'] == 'Keywords'], [(r['label'], r['href']) for r in rows if r['label'] in ('Home', 'Source')]),
           (['database, cache'], [('Home', 'https://example.org/bp'), ('Source', 'https://github.com/example/bp')]))
    def about_rows(sources):
        e2 = entry('1.3.0'); e2['sources'] = sources
        r2 = tbi.resolve(chart, 'marketplace-detail', {'catalog': tbi.snapshot_catalog({'bp': [e2]}), 'compdefs': {'items': []}}, {'name': 'bp'})
        return {r['label']: r for r in tbi.jq(about['spec']['widgetDataTemplate'][0]['expression'][2:-1], r2)}
    both = about_rows(['https://github.com/example/bp/tree/main/charts/x', 'https://github.com/example/bp'])
    expect('a source that sits inside another is the Directory, whatever the order; Source is the repository', ([both['Source']['value'], both['Source']['href']], [both['Directory']['value'], both['Directory']['href']]),
           (['https://github.com/example/bp', 'https://github.com/example/bp'], ['…/bp/tree/main/charts/x', 'https://github.com/example/bp/tree/main/charts/x']))
    expect('CONTROL: one source, or two unrelated ones, has no Directory and keeps the first as Source', [('Directory' in about_rows(s), about_rows(s)['Source']['value']) for s in (['https://github.com/example/bp'], ['https://github.com/a/x', 'https://github.com/b/y'])],
           [(False, 'https://github.com/example/bp'), (False, 'https://github.com/a/x')])
    # KUBERNETES VERSION AND DEPENDENCIES from the entry: a row each, "name version" per dependency, a nameless one left out; none when the entry has neither.
    def kd(extra):
        e3 = entry('1.3.0'); e3.update(extra)
        r3 = tbi.resolve(chart, 'marketplace-detail', {'catalog': tbi.snapshot_catalog({'bp': [e3]}), 'compdefs': {'items': []}}, {'name': 'bp'})
        return {r['label']: r for r in tbi.jq(about['spec']['widgetDataTemplate'][0]['expression'][2:-1], r3)}
    withkd = kd({'kubeVersion': '>=1.27.0-0', 'dependencies': [{'name': 'postgresql', 'version': '15.x.x', 'repository': 'oci://r'}, {'version': '1'}, {'name': 'redis'}]})
    expect('Kubernetes and Dependencies rows, with their keys', (withkd['Kubernetes']['value'], withkd['Kubernetes']['labelKey'], withkd['Dependencies']['lines'], withkd['Dependencies']['labelKey']),
           ('>=1.27.0-0', 'app.marketplace.detail.about-kubeversion', [{'text': 'postgresql 15.x.x'}, {'text': 'redis'}], 'app.marketplace.detail.about-dependencies'))
    expect('CONTROL: an entry with neither has neither row', [lbl in kd({}) for lbl in ('Kubernetes', 'Dependencies')], [False, False])
    new = detail(chart, ['1.3.0'], [])
    expect('not installed', (new['installed'], new['compositionsState'], new['updateTo'], new['createHref']), (False, 'none', '', ''))
    expect('no prereqs declared', new['prerequisitesKey'], 'app.marketplace.detail.prereq-none')
    c = detail(chart, ['1.3.0'], [], 'NONE', {'krateo.io/requires-crd': 'a.example.io, b.example.io'},
               [{'metadata': {'name': 'a.example.io'}, 'status': {'conditions': [{'type': 'Established', 'status': 'True'}]}},
                {'metadata': {'name': 'b.example.io'}, 'status': {'conditions': [{'type': 'Established', 'status': 'False'}]}}])
    expect('CRD checks', [(p['name'], p['state']) for p in c['prerequisites']], [('CRD a.example.io', 'found'), ('CRD b.example.io', 'missing')])
    expect('summary key', c['prerequisitesKey'], 'app.marketplace.detail.prereq-summary')
    ra0 = chart.get('RESTAction', 'marketplace-detail')
    cit = [s for s in ra0['spec']['api'] if s['name'] == 'crds'][0]['dependsOn']['iterator']
    cat = {'entries': {'bp': [entry('1.3.0', {'krateo.io/requires-crd': 'a.example.io, Bad Name;x, b.example.io'})]}}
    expect('crd iterator keeps valid names only', tbi.jq(cit, {'name': 'bp', 'catalog': cat}), [{'crd': 'a.example.io'}, {'crd': 'b.example.io'}])
    expect('no declaration, no call', tbi.jq(cit, {'name': 'bp', 'catalog': {'entries': {'bp': [entry('1.3.0')]}}}), [])
    # CERTIFICATION: certified is a field of the CATALOG ENTRY, never a chart annotation; Approved here needs all three at the entry's digest.
    dg = entry('1.3.0')['digest']
    rec = {'metadata': {'name': 'blueprint-record-bp'}, 'data': {'chart.digest': dg, 'chart.by': 'ann', 'validated.digest': dg, 'approved.by': 'bo', 'approved.digest': dg}}
    ro = {'bp.last-test': 'Passed', 'bp.tested-digest': dg}
    k = detail(chart, ['1.3.0'], [cd()], [], certified=True, records=[rec], rollout=ro)
    expect('certified from the catalog entry', k['certKrateoKey'], 'app.marketplace.detail.cert-krateo-yes')
    expect('approved here, all three at the digest', k['certApprovedKey'], 'app.marketplace.detail.cert-approved-yes')
    nok = detail(chart, ['1.3.0'], [cd()], [], ann={'krateo.io/certification': 'krateo-certified'})
    expect('an annotation does not certify', nok['certKrateoKey'], 'app.marketplace.detail.cert-krateo-no')
    for label, r, o, want in (('no record', [], ro, 'norecord'), ('another digest', [dict(rec, data=dict(rec['data'], **{'chart.digest': 'sha256:other'}))], ro, 'no'),
                              ('same person approved', [dict(rec, data=dict(rec['data'], **{'approved.by': 'ann'}))], ro, 'no'), ('sandbox failed', [rec], {'bp.last-test': 'Failed', 'bp.tested-digest': dg}, 'no'),
                              ('rollout not served', [rec], None, 'no')):
        expect('not approved: ' + label, detail(chart, ['1.3.0'], [cd()], [], records=r, rollout=o)['certApprovedKey'], 'app.marketplace.detail.cert-approved-' + want)
    # unreadable: the reads failed and there is no record to say anything
    resp_err = tbi.resolve(chart, 'marketplace-detail', {'catalog': tbi.snapshot_catalog({'bp': [entry('1.3.0')]}), 'compdefs': {'items': [cd()]}, 'records': 'ERROR', 'rollout': 'ERROR'}, {'name': 'bp'})
    expect('not approved: unreadable', resp_err['certApprovedKey'], 'app.marketplace.detail.cert-approved-unreadable')
    both = detail(chart, ['1.3.0'], [], ann={'krateo.io/requires-crd': 'a.example.io', 'krateo.io/requires-x': '>= 1'}, crds=[])
    expect('ranges and CRDs together', (both['prerequisitesKey'], both['prerequisitesParams']), ('app.marketplace.detail.prereq-summary', {'met': 0, 'notmet': 0, 'notfound': 2, 'unreadable': 0, 'declared': 0, 'ok': 0}))
    # COMPONENT RANGES, from the Deployments the caller may list (helm.sh/chart, app.kubernetes.io/name and version)
    def dep(name, chart_label=None, version=None):
        labels = {'app.kubernetes.io/name': name}
        if chart_label: labels['helm.sh/chart'] = chart_label
        if version: labels['app.kubernetes.io/version'] = version
        return {'metadata': {'name': name, 'namespace': 'krateo-system', 'labels': labels}}
    def comp_state(range_, deployments, failed=False, name='oasgen-provider'):
        resp = {'catalog': tbi.snapshot_catalog({'bp': [entry('1.3.0', {f'krateo.io/requires-{name}': range_})]}), 'compdefs': {'items': []}}
        resp['components'] = 'ERROR' if failed else [{'items': deployments}]
        r = tbi.resolve(chart, 'marketplace-detail', resp, {'name': 'bp'})
        row = [p for p in r['prerequisites'] if p['name'] == name][0]
        return row['state'], row.get('found'), row['range']
    st = lambda *a, **k: comp_state(*a, **k)[:2]
    expect('component met by helm.sh/chart', st('>= 0.67.0', [dep('oasgen-provider', 'oasgen-provider-0.70.1')]), ('met', ['0.70.1']))
    expect('component met by app.kubernetes.io/version', st('>= 0.67.0', [dep('oasgen-provider', None, 'v0.68.0')]), ('met', ['v0.68.0']))
    expect('component not met shows the found version', st('>= 0.67.0', [dep('oasgen-provider', 'oasgen-provider-0.62.0')]), ('notmet', ['0.62.0']))
    expect('a range with two bounds and an exclusion', st('>= 1.11.0, < 2.0.0', [dep('oasgen-provider', 'oasgen-provider-2.1.0')]), ('notmet', ['2.1.0']))
    expect('an exclusion is respected', st('>= 0.62.0, != 0.66.0', [dep('oasgen-provider', 'oasgen-provider-0.66.0')]), ('notmet', ['0.66.0']))
    expect('met by any of several versions', st('>= 0.67.0', [dep('oasgen-provider', 'oasgen-provider-0.60.0'), dep('oasgen-provider', 'oasgen-provider-0.70.0')])[0], 'met')
    expect('no Deployment of that name -> not found here', st('>= 0.67.0', [dep('something-else', 'x-1.0.0')]), ('notfound', []))
    expect('a refused list -> could not be read', st('>= 0.67.0', [], failed=True)[0], 'unreadable')
    expect('a refused list with a match elsewhere still reads the match', st('>= 0.67.0', [dep('oasgen-provider', 'oasgen-provider-0.70.1')], failed=False)[0], 'met')
    expect('a range this does not read', st('~> 1.2', [dep('oasgen-provider', 'oasgen-provider-0.70.1')])[0], 'unparsed')
    expect('a CRD-pack version is left as declared', [p['state'] for p in detail(chart, ['1.3.0'], [], ann={'krateo.io/requires-oasgen-provider-crd': '>= 1'})['prerequisites']], ['declared'])
    kk = [p for p in tbi.resolve(chart, 'marketplace-detail', {'catalog': tbi.snapshot_catalog({'bp': [entry('1.3.0', {'krateo.io/requires-x': '>= 1'})]}), 'compdefs': {'items': []}, 'components': [{'items': [dep('x', 'x-0.5.0')]}]}, {'name': 'bp'})['prerequisites'] if p['name'] == 'x'][0]
    expect('a row is a keyed label with its params', (kk['labelKey'], kk['labelParams']), ('app.marketplace.detail.row-notmet', {'range': '>= 1', 'found': '0.5.0'}))
    expect('the shown row says what was found', comp_state('>= 0.67.0', [dep('oasgen-provider', 'oasgen-provider-0.62.0')])[2], '>= 0.67.0 · not met, found 0.62.0')
    ra = chart.get('RESTAction', 'marketplace-detail')
    cit = [x for x in ra['spec']['api'] if x['name'] == 'components'][0]['dependsOn']['iterator']
    cat = {'entries': {'bp': [entry('1.3.0', {'krateo.io/requires-oasgen-provider': '>= 1', 'krateo.io/requires-oasgen-provider-crd': '>= 1', 'krateo.io/requires-crd': 'a.b', 'krateo.io/requires-Bad_Name': '1'})]}}
    expect('the component iterator keeps real components only', tbi.jq(cit, {'name': 'bp', 'catalog': cat}), [{'component': 'oasgen-provider'}])
    sr = detail(chart, ['1.3.0'], [], ann={'krateo.io/source-repo': 'krateo-blueprints/krateo-aws-blueprint'})
    expect('source repository link', (sr['sourceRepo'], sr['sourceRepoUrl']), ('krateo-blueprints/krateo-aws-blueprint', 'https://github.com/krateo-blueprints/krateo-aws-blueprint'))
    expect('not installed: the way is explained', detail(chart, ['1.3.0'], [], records=[rec], rollout=ro)['certApprovedKey'], 'app.marketplace.detail.cert-approved-new')
    # CREATES: one line per kind, absent is unknown
    cr = detail(chart, ['1.3.0'], [], ann={'krateo.io/creates': '1 apps/Deployment\n2 core/ConfigMap\n'})
    expect('creates rows', (cr['createsKnown'], cr['createsRows']), (True, [{'name': 'apps/Deployment', 'count': '1'}, {'name': 'core/ConfigMap', 'count': '2'}]))
    expect('absent creates is unknown, never none', (new['createsKnown'], new['createsRows']), (False, []))
    # the step reads nothing when not installed
    ra = chart.get('RESTAction', 'marketplace-detail')
    it = [s for s in ra['spec']['api'] if s['name'] == 'comps'][0]['dependsOn']['iterator']
    expect('comps iterator empty when not installed', tbi.jq(it, {'name': 'bp', 'catalog': tbi.snapshot_catalog({'bp': [entry('1.3.0')]}) and {'entries': {'bp': [entry('1.3.0')]}}, 'compdefs': []}), [])
    inst = tbi.jq(it, {'name': 'bp', 'catalog': {'entries': {'bp': [entry('1.3.0')]}}, 'compdefs': [proj(cd())]})
    expect('comps iterator when installed', inst, [{'group': 'composition.krateo.io', 'version': 'v1-3-0', 'resource': 'bps'}])

chart = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page')))
try:
    checks(chart)
except Exception as e:
    fails.append(f'{type(e).__name__}: {e}')
for f in fails: print('FAIL', f)
print(f'{"FAIL" if fails else "PASS"}: {len(fails)} problem(s)')
sys.exit(1 if fails else 0)
