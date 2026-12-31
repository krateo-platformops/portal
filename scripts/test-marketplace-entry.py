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
    expect('each composition says where it is; its version is added when its status has one', [r['place'] for r in out['compositionRows']], ['shop', 'shop'])
    expect('nothing to set up: no sentence about a provider', out['providerNotSetUp'], False)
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
    # THE PLATFORM'S OWN definitions offer no update, on the page or on the tile; with another definition of the chart, the update is that one's.
    def own(c, name=None, ns=None):
        c = copy.deepcopy(c)
        c['metadata'].setdefault('labels', {})['app.kubernetes.io/managed-by'] = 'krateo-installer'
        if name: c['metadata'].update(name=name, namespace=ns)
        return c
    tile = lambda cds: next(x for x in tbi.resolve(chart, 'blueprints-catalog', {'catalog': tbi.snapshot_catalog({'bp': [entry(v, {'krateo.io/kind': 'outcome'}) for v in ('1.4.0', '1.3.0')]}), 'compdefs': {'items': cds}}, {'community': '1'})['cards'] if x['name'] == 'bp')
    pf = detail(chart, ['1.4.0', '1.3.0'], [own(cd())], [])
    expect('platform: no update on the page', (pf['platform'], pf['updateTo'], pf['updateHref']), (True, '', ''))
    expect('platform: no update on the tile', (tile([own(cd())])['installedVersion'], tile([own(cd())])['offeredVersion']), ('1.3.0', '1.3.0'))
    theirs = cd()
    theirs['metadata'].update(name='mine', namespace='team-a')
    both = [own(cd(), 'bp', 'aaa'), theirs]
    mx = detail(chart, ['1.4.0', '1.3.0'], both, [])
    expect('platform and another: the update is the other one\'s', (mx['platform'], mx['updateTo'], mx['updateHref']), (False, '1.4.0', '/blueprints/team-a/mine'))
    expect('platform and another: the tile says the other one', (tile(both)['installedName'], tile(both)['installedVersion'], tile(both)['offeredVersion']), ('mine', '1.3.0', '1.4.0'))
    expect('a definition made from the Marketplace offers it', (detail(chart, ['1.4.0', '1.3.0'], [cd()], [])['platform'], tile([cd()])['offeredVersion']), (False, '1.4.0'))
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
    expect('CRD checks', [(p['name'], p['state']) for p in c['prerequisites']], [('CRDs', 'partial')])
    expect('CRD checks: no operator declares them, so one row of resource kinds from no source, saying how many are missing', [(p['title'], p['titleKey'], p['label'], p['labelParams'], p['why']) for p in c['prerequisites']], [('2 resource kinds', 'app.marketplace.detail.row-crds', '1 of 2 not found here', {'missing': 1, 'count': 2}, 'a, b (example.io)')])
    expect('summary key: only the counts above zero are named', c['prerequisitesKey'], 'app.marketplace.detail.prereq-counts')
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
    expect('certified from the catalog entry', k['certKrateoKey'], 'app.marketplace.detail.cert-krateo-value-yes')
    expect('approved here, all three at the digest', k['certApprovedKey'], 'app.marketplace.detail.cert-approved-yes')
    nok = detail(chart, ['1.3.0'], [cd()], [], ann={'krateo.io/certification': 'krateo-certified'})
    expect('an annotation does not certify', nok['certKrateoKey'], 'app.marketplace.detail.cert-krateo-value-no')
    # R8: Krateo certified is ONE criterion, the install test, read from the catalog entry (no support window). The evidence is the grouped panel
    # (evidence-panel.yaml); test-marketplace-evidence.py proves the panel's rows against the record. Here: the two statements about the ENTRY.
    kg, ng = k['evidence']['groups']['krateo'], nok['evidence']['groups']['krateo']
    expect('certified from the catalog entry: the Krateo group has its head and the one criterion, the install test', (kg['head']['titleKey'], kg['head']['params'], [(r['titleKey'], r['detailKey']) for r in kg['rows']]),
           ('app.blueprints.detail.evidence-head-krateo', {'met': 1, 'total': 1}, [('app.blueprints.detail.evidence-install-test', 'app.blueprints.detail.evidence-krateo-detail')]))
    expect('CONTROL an annotation alone never certifies: the group says Not Krateo certified and its criterion has no evidence', (ng['head']['titleKey'], [r['labelKey'] for r in ng['rows']]), ('app.blueprints.detail.evidence-head-krateo-not', ['app.blueprints.detail.evidence-none']))
    texts = ' '.join(str(r.get('detail', '')) for r in kg['rows']).lower()
    expect('no support window and no count beyond one criterion in the row', [w for w in ('support', ' of 3') if w in texts], [])
    card = chart.get('Card', 'card-marketplace-detail-evidence')['spec']['widgetData']['items']
    old_card = [d for d in chart.docs if d.get('kind') == 'Card' and (d.get('metadata') or {}).get('name') == 'card-marketplace-detail-cert']
    expect('the evidence is the one panel card; the one-row certification card is gone', ([i['resourceRefId'] for i in card], old_card), (['listy-marketplace-detail-evidence-approved'], []))
    for label, r, o, want in (('no record', [], ro, 'norecord'), ('approved at another digest', [dict(rec, data=dict(rec['data'], **{'chart.digest': 'sha256:other', 'approved.digest': 'sha256:other'}))], ro, 'incomplete'),
                              ('no approver', [dict(rec, data=dict(rec['data'], **{'approved.by': ''}))], ro, 'incomplete')):
        expect('not approved: ' + label, detail(chart, ['1.3.0'], [cd()], [], records=r, rollout=o)['certApprovedKey'], 'app.marketplace.detail.cert-approved-' + want)
    # APPROVED HERE is approved.digest = the entry's digest (chart.digest only says what was submitted; a new submission leaves approved.* untouched; the record guard
    # never lets anybody approve without validation, a passed sandbox test and a second person for exactly that digest).
    nv = {'chart.digest': 'sha256:newer', 'chart.by': 'ann', 'validated.digest': 'sha256:newer', 'approved.by': 'bo', 'approved.digest': dg}
    for label, data, o, want in (('a new version waits, the old one is still approved', nv, ro, 'yes'), ('...and the validation and the test now belong to the new one', nv, {'bp.last-test': 'Passed', 'bp.tested-digest': 'sha256:newer'}, 'yes'),
                                 ('the approval belongs to another digest', dict(nv, **{'approved.digest': 'sha256:x'}), ro, 'incomplete'), ('no approver', dict(nv, **{'approved.by': ''}), ro, 'incomplete'),
                                 ('a record from before the rule: no approved.digest', {k: v for k, v in nv.items() if k != 'approved.digest'}, ro, 'incomplete')):
        expect('approved here: ' + label, detail(chart, ['1.3.0'], [cd()], [], records=[{'metadata': {'name': 'blueprint-record-bp'}, 'data': data}], rollout=o)['certApprovedKey'], 'app.marketplace.detail.cert-approved-' + want)
    # unreadable: the reads failed and there is no record to say anything
    resp_err = tbi.resolve(chart, 'marketplace-detail', {'catalog': tbi.snapshot_catalog({'bp': [entry('1.3.0')]}), 'compdefs': {'items': [cd()]}, 'records': 'ERROR', 'rollout': 'ERROR'}, {'name': 'bp'})
    expect('not approved: unreadable', resp_err['certApprovedKey'], 'app.marketplace.detail.cert-approved-unreadable')
    both = detail(chart, ['1.3.0'], [], ann={'krateo.io/requires-crd': 'a.example.io', 'krateo.io/requires-x': '>= 1'}, crds=[])
    expect('ranges and CRDs together', (both['prerequisitesKey'], both['prerequisitesParams']), ('app.marketplace.detail.prereq-counts', {'met': 0, 'notmet': 0, 'notfound': 2, 'unreadable': 0, 'declared': 0, 'c2': 'no', 'c3': 'no', 'c4': 'no', 'c5': 'no'}))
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
    # An operator chart whose Deployment carries the VENDOR's own version in helm.sh/chart (the ACK EC2 operator: `ack-1.28.0`, name label `ec2-chart`).
    expect('a vendor chart label: ack-1.28.0 satisfies >= 1.25.0', st('>= 1.25.0', [dep('ec2-chart', 'ack-1.28.0')], name='ec2-chart'), ('met', ['1.28.0']))
    expect('a vendor chart label: ack-1.24.0 does not satisfy >= 1.25.0', st('>= 1.25.0', [dep('ec2-chart', 'ack-1.24.0')], name='ec2-chart'), ('notmet', ['1.24.0']))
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
    expect('not installed, no record: the way is explained', detail(chart, ['1.3.0'], [], records=[], rollout=ro)['certApprovedKey'], 'app.marketplace.detail.cert-approved-after-install')
    nin = detail(chart, ['1.3.0'], [], records=[rec], rollout=ro)
    expect('not installed, approved at this digest: the badge, the sentence and the evidence say the same (the approval belongs to the digest)', (nin['approved'], nin['certApprovedKey'], nin['evidence']['groups']['approved']['head']['titleKey']), (True, 'app.marketplace.detail.cert-approved-yes', 'app.blueprints.detail.evidence-head-approved'))
    nin2 = detail(chart, ['1.3.0'], [], records=[dict(rec, data=dict(rec['data'], **{'approved.digest': 'sha256:' + 'f' * 64}))], rollout=ro)
    expect('CONTROL not installed, approved at ANOTHER digest: not approved, and the sentence says the evidence is incomplete', (nin2['approved'], nin2['certApprovedKey']), (False, 'app.marketplace.detail.cert-approved-incomplete'))
    # CREATES: one line per kind, absent is unknown
    cr = detail(chart, ['1.3.0'], [], ann={'krateo.io/creates': '1 apps/Deployment\n2 core/ConfigMap\n'})
    expect('creates rows', (cr['createsKnown'], cr['createsRows']), (True, [{'name': 'apps/Deployment', 'count': '1'}, {'name': 'ConfigMap', 'count': '2'}]))
    expect('the core group is shown without its prefix, as Kubernetes and the composition page write it', [r['name'] for r in cr['createsRows']], ['apps/Deployment', 'ConfigMap'])
    expect('absent creates is unknown, never none', (new['createsKnown'], new['createsRows']), (False, []))
    expect('absent creates says nothing about unreadable lines', (new['createsUnreadable'], new['createsUnreadableKey']), (0, ''))
    expect('CONTROL: readable lines, none unreadable', (cr['createsUnreadable'], cr['createsUnreadableKey']), (0, ''))
    bad = detail(chart, ['1.3.0'], [], ann={'krateo.io/creates': 'nothing here'})
    expect('a creates annotation nothing in which can be read: its own sentence, not unknown', (bad['createsKnown'], bad['createsRows'], bad['createsUnreadable'], bad['createsUnreadableKey']),
           (False, [], 1, 'app.marketplace.detail.creates-unreadable'))
    part = detail(chart, ['1.3.0'], [], ann={'krateo.io/creates': '1 apps/Deployment\nnonsense\nx y/Z\n\n2 core/ConfigMap'})
    expect('some lines readable: shown, and the rest counted', (part['createsKnown'], len(part['createsRows']), part['createsUnreadableKey'], part['createsUnreadableParams']),
           (True, 2, 'app.marketplace.detail.creates-unreadable-some', {'count': 2}))
    expect('blank lines are not unreadable lines', detail(chart, ['1.3.0'], [], ann={'krateo.io/creates': '\n  \n1 apps/Deployment\n'})['createsUnreadable'], 0)
    def card_items(data):
        return [i['resourceRefId'] for i in tbi.widget(chart, 'Card', 'card-marketplace-detail-contents', 'items', data, {})]
    expect('the card names the mistake beside what it can show', ('paragraph-marketplace-detail-creates-unreadable' in card_items(part), 'paragraph-marketplace-detail-creates-unreadable' in card_items(bad)), (True, True))
    expect('nothing readable: only the warning, no heading and no body promising a list that will not come', card_items(bad), ['paragraph-marketplace-detail-creates-unreadable'])
    expect('some readable: the list, its footer, then the warning', card_items(part), ['list-marketplace-detail-creates', 'paragraph-marketplace-detail-creates-foot', 'paragraph-marketplace-detail-creates-unreadable'])
    expect('CONTROL: no mistake, no sentence', ('paragraph-marketplace-detail-creates-unreadable' in card_items(cr), 'paragraph-marketplace-detail-creates-unreadable' in card_items(new)), (False, False))
    # NAMESPACES and PROVIDER KINDS (requires-namespace, requires-provider): checked as the caller, never a Secret
    def kinds(ann, **reads):
        resp = {'catalog': tbi.snapshot_catalog({'bp': [entry('1.3.0', ann)]}), 'compdefs': {'items': []}}
        resp.update(reads)
        r = tbi.resolve(chart, 'marketplace-detail', resp, {'name': 'bp'})
        return r, [(p['name'], p['state']) for p in r['prerequisites']]
    ns = lambda n: {'kind': 'Namespace', 'metadata': {'name': n}}
    sar = lambda n, ok: {'verb': 'get', 'group': '', 'resource': 'namespaces', 'namespace': '', 'name': n, 'allowed': ok}
    expect('namespaces: met, and not found only when the caller may get it', kinds({'krateo.io/requires-namespace': 'a, b'}, reqNamespaces=[ns('a')], reqNamespaceAccess=[sar('a', True), sar('b', True)])[1], [('Namespace a', 'met'), ('Namespace b', 'notfound')])
    expect('namespaces: an unreadable one is NOT called missing', kinds({'krateo.io/requires-namespace': 'a, b'}, reqNamespaces=[ns('a')], reqNamespaceAccess=[sar('a', False), sar('b', False)])[1], [('Namespace a', 'met'), ('Namespace b', 'unchecked')])
    expect('namespaces: the review is per name', kinds({'krateo.io/requires-namespace': 'a, b'}, reqNamespaces=[], reqNamespaceAccess=[sar('a', True), sar('b', False)])[1], [('Namespace a', 'notfound'), ('Namespace b', 'unchecked')])
    expect('namespaces: nothing answered, no review: cannot be checked', kinds({'krateo.io/requires-namespace': 'a'}, reqNamespaces='ERROR', reqNamespaceAccess='ERROR')[1], [('Namespace a', 'unchecked')])
    expect('namespaces: a review of another name does not count', kinds({'krateo.io/requires-namespace': 'a'}, reqNamespaces=[], reqNamespaceAccess=[sar('zzz', True)])[1], [('Namespace a', 'unchecked')])
    expect('namespaces are not components', [p for p in kinds({'krateo.io/requires-namespace': 'a', 'krateo.io/requires-namespace-reason': 'why'}, reqNamespaces=[ns('a')])[1] if p[0] == 'namespace'], [])
    expect('a name that is not a namespace is SHOWN as not understood, never dropped', kinds({'krateo.io/requires-namespace': 'Bad_Name, ../x, ok'}, reqNamespaces=[ns('ok')])[1], [('Namespace ok', 'met'), ('Namespace Bad_Name', 'notunderstood'), ('Namespace ../x', 'notunderstood')])
    grp = {'kind': 'APIGroup', 'name': 'prov.example.io', 'preferredVersion': {'groupVersion': 'prov.example.io/v1', 'version': 'v1'}}
    res = {'kind': 'APIResourceList', 'groupVersion': 'prov.example.io/v1', 'resources': [{'name': 'widgets', 'kind': 'Widget'}, {'name': 'widgets/status', 'kind': 'Widget'}]}
    def lst(*conds, kind='WidgetsList', item='Widget'):
        # snowplow names a list from the PLURAL ("WidgetsList", listenvelope.KindFor), not from the kind the API server uses ("WidgetList"),
        # and it drops metadata.continue from every list
        items = [{'kind': item, 'metadata': {'name': f'w{i}'}, 'status': {'conditions': [{'type': 'Ready', 'status': c}]}} for i, c in enumerate(conds)]
        return {'apiVersion': 'prov.example.io/v1', 'kind': kind, 'metadata': {}, 'items': items}
    P = {'krateo.io/requires-provider': 'widgets.prov.example.io'}
    def prov(**reads): return kinds(P, **reads)[1]
    expect('provider: a Ready object is met', prov(providerGroups=[grp], providerKinds=[res], providers=[lst('False', 'True')]), [('Provider widgets.prov.example.io', 'met')])
    expect('provider: objects but none Ready is not met', prov(providerGroups=[grp], providerKinds=[res], providers=[lst('False')]), [('Provider widgets.prov.example.io', 'notmet')])
    expect('provider: an empty list is not met', prov(providerGroups=[grp], providerKinds=[res], providers=[lst()]), [('Provider widgets.prov.example.io', 'notmet')])
    expect('provider: a list refused to the caller CANNOT BE CHECKED, never missing', prov(providerGroups=[grp], providerKinds=[res], providers='ERROR'), [('Provider widgets.prov.example.io', 'unchecked')])
    rn = lambda *conds: kinds(P, providerGroups=[grp], providerKinds=[res], providers=[lst(*conds)])[0]['prerequisites'][0]
    expect('provider: objects but none Ready keeps "found, none Ready"', (rn('False')['labelKey'], rn('False')['label']), ('app.marketplace.detail.row-notready', 'found, none Ready'))
    expect('provider: an empty list says nothing is set up yet, still not met', (rn()['labelKey'], rn()['label'], rn()['state']), ('app.marketplace.detail.row-none-set-up', 'installed, but nothing is set up yet', 'notmet'))
    expect('provider: a Ready object keeps its own row', (rn('True')['labelKey'], rn('True')['state']), ('app.marketplace.detail.row-ready', 'met'))
    expect('provider: the API server own list name is recognised too', prov(providerGroups=[grp], providerKinds=[res], providers=[lst('True', kind='WidgetList')]), [('Provider widgets.prov.example.io', 'met')])
    expect('provider: the list name is read without regard to case', prov(providerGroups=[grp], providerKinds=[res], providers=[lst('True', kind='widgetslist')]), [('Provider widgets.prov.example.io', 'met')])
    # two required kinds in ONE group and version: each answer goes to its own row, in either order, and a list is never taken for the other
    res2 = dict(res, resources=res['resources'] + [{'name': 'gadgets', 'kind': 'Gadget'}])
    P2 = {'krateo.io/requires-provider': 'widgets.prov.example.io, gadgets.prov.example.io'}
    w, g = lst('True'), lst('False', kind='GadgetsList', item='Gadget')
    for order in ([w, g], [g, w]):
        expect('provider: two kinds of one group, each answered by its own list', kinds(P2, providerGroups=[grp], providerKinds=[res2], providers=order)[1],
               [('Provider widgets.prov.example.io', 'met'), ('Provider gadgets.prov.example.io', 'notmet')])
    expect('provider: a list that names neither the plural nor the kind is not taken for it', prov(providerGroups=[grp], providerKinds=[res], providers=[dict(lst('True'), kind='List')]), [('Provider widgets.prov.example.io', 'unchecked')])
    expect('provider: a group nobody serves is not found', prov(providerGroups='ERROR:404 not found'), [('Provider widgets.prov.example.io', 'notfound')])
    expect('provider: a kind the version does not serve is not found', prov(providerGroups=[grp], providerKinds=[dict(res, resources=[{'name': 'gadgets', 'kind': 'Gadget'}])], providers='ERROR'), [('Provider widgets.prov.example.io', 'notfound')])
    expect('provider: a list of another kind is not this one', prov(providerGroups=[grp], providerKinds=[res], providers=[dict(lst('True'), kind='GadgetList')]), [('Provider widgets.prov.example.io', 'unchecked')])
    r = kinds(P, providerGroups=[grp], providerKinds=[res], providers='ERROR')[0]
    expect('provider unchecked: its own row key and summary', ([p['labelKey'] for p in r['prerequisites']], r['prerequisitesKey'], r['prerequisitesParams']['unchecked']), (['app.marketplace.detail.row-unchecked'], 'app.marketplace.detail.prereq-summary-unchecked', 1))
    r = kinds(P, providerGroups=[grp], providerKinds=[res], providers=[lst('True')])[0]
    expect('provider met: the ordinary summary, no extra param', (r['prerequisitesKey'], 'unchecked' in r['prerequisitesParams'], r['prerequisitesParams']['met']), ('app.marketplace.detail.prereq-counts', False, 1))
    expect('an unknown requires- word stays a harmless component row', [(p['name'], p['state']) for p in detail(chart, ['1.3.0'], [], ann={'krateo.io/requires-flux': '>= 1'})['prerequisites']], [('flux', 'notfound')])
    expect('provider names that are not plural.group are SHOWN as not understood', kinds({'krateo.io/requires-provider': 'nogroup, Bad.Name, ../x.y'})[1], [('Provider nogroup', 'notunderstood'), ('Provider Bad.Name', 'notunderstood'), ('Provider ../x.y', 'notunderstood')])
    # the steps: one read each, as the caller, ordered after each other; no Secret anywhere
    steps = {x['name']: x for x in ra['spec']['api']} if False else {x['name']: x for x in chart.get('RESTAction', 'marketplace-detail')['spec']['api']}
    NS_PATH = '${ (if .g == "" then "/api/" + .v else "/apis/" + .g + "/" + .v end) + (if .ns == "" then "" else "/namespaces/" + .ns end) + (if .pl == "" then "" else "/" + .pl end) + (if .nm == "" then "" else "/" + .nm end) }'
    expect('provider reads chain', [(n, steps[n]['dependsOn']['name']) for n in ('reqNamespaces', 'reqNamespaceAccess', 'providerGroups', 'providerKinds', 'providers')], [('reqNamespaces', 'reqNamespaceAccess'), ('reqNamespaceAccess', 'compdefs'), ('providerGroups', 'compdefs'), ('providerKinds', 'providerGroups'), ('providers', 'providerKinds')])
    expect('provider reads paths', [steps[n]['path'] for n in ('reqNamespaces', 'providerGroups', 'providerKinds', 'providers')],
           [NS_PATH, '${ "/apis/" + .group }', '${ "/apis/" + .group + "/" + .version }', '${ "/apis/" + .group + "/" + .version + "/" + .plural }'])
    acc = steps['reqNamespaceAccess']
    expect('the namespace question is an access stage (RBAC, no call), per name, with nothing dialled', (acc['access'], [k for k in ('path', 'verb', 'payload', 'endpointRef', 'userAccessFilter') if k in acc]),
           ({'verb': 'get', 'group': '', 'resource': 'namespaces', 'name': '${ .ns }'}, []))
    import re as _re
    chart_yaml = open(os.path.join(REPO, 'helm', 'marketplace-page', 'Chart.yaml')).read()
    expect('the chart floor admits the access stage (snowplow 1.12.92)', (bool(_re.search(r'requires-snowplow: ">= 1\.12\.92"', chart_yaml)), bool(_re.search(r'requires-snowplow-crd: ">= 1\.12\.92"', chart_yaml))), (True, True))
    expect('no step reads a Secret', [n for n, x in steps.items() if 'secrets' in str(x.get('path', ''))], [])
    full = {'name': 'bp', 'catalog': {'entries': {'bp': [entry('1.3.0', dict(P, **{'krateo.io/requires-namespace': 'a,b'}))]}}, 'providerGroups': [grp], 'providerKinds': [res], 'reqNamespaceAccess': [sar('a', True), sar('b', False)]}
    expect('iterators: the namespace access reviews', tbi.jq(steps['reqNamespaceAccess']['dependsOn']['iterator'], full), [{'ns': 'a'}, {'ns': 'b'}])
    ns_items = tbi.jq(steps['reqNamespaces']['dependsOn']['iterator'], full)
    expect('iterators: namespaces are read from the reviews, guarded', [(i['pl'], i['nm']) for i in ns_items], [('namespaces', 'a'), ('namespaces', 'b')])
    # A whole path held in one value is refused by snowplow (one value is one segment): it is built from single values.
    expect('each namespace is read at its own path', [tbi.jq(steps['reqNamespaces']['path'][2:-1], i) for i in ns_items], ['/api/v1/namespaces/a', '/api/v1/namespaces/b'])
    expect('iterators: group', tbi.jq(steps['providerGroups']['dependsOn']['iterator'], full), [{'group': 'prov.example.io'}])
    expect('iterators: version comes from the group answer', tbi.jq(steps['providerKinds']['dependsOn']['iterator'], full), [{'group': 'prov.example.io', 'version': 'v1'}])
    expect('iterators: the list is named from the kinds answer', tbi.jq(steps['providers']['dependsOn']['iterator'], full), [{'group': 'prov.example.io', 'version': 'v1', 'plural': 'widgets'}])
    expect('iterators: no kinds answer, no list', tbi.jq(steps['providers']['dependsOn']['iterator'], dict(full, providerKinds=[])), [])
    # the same prerequisites on the install form, one row each, in the form's own states
    # NOT UNDERSTOOD (charts PUBLISHING.md rule 21): shown with the author's word, counted as could-not-be-checked, never as met
    r, rows = kinds({'krateo.io/requires-namespace': 'Bad_Name'})
    expect('invalid name: its own row key and the word as written', ([p['labelKey'] for p in r['prerequisites']], [p['name'] for p in r['prerequisites']]), (['app.marketplace.detail.row-notunderstood'], ['Namespace Bad_Name']))
    expect('invalid name: the summary says not understood, with the count, never "met"', (r['prerequisitesKey'], r['prerequisitesParams']['notunderstood'], r['prerequisitesParams']['met']), ('app.marketplace.detail.prereq-summary-notunderstood', 1, 0))
    expect('CONTROL: only valid names: no not-understood row, no extra param', ('notunderstood' in kinds({'krateo.io/requires-namespace': 'a'}, reqNamespaces=[ns('a')])[0]['prerequisitesParams']), False)
    expect('an invalid CRD name is shown, not looked up as missing', kinds({'krateo.io/requires-crd': 'nodot, widgets.prov.example.io'})[1], [('CRD nodot', 'notunderstood'), ('CRDs', 'missing')])
    NU = lambda a: [(p['name'], p['state'], p['labelKey'], (p.get('labelParams') or {}).get('hint')) for p in kinds(a)[0]['prerequisites']]
    for k, hint in (('requires-crds', 'requires-crd'), ('requires-namespaces', 'requires-namespace'), ('requires-providers', 'requires-provider'), ('requires-CRD', 'requires-crd'), ('requires_crd', 'requires-crd'), ('requires_Provider', 'requires-provider')):
        expect(f'near miss {k}: not understood, did you mean {hint}', NU({'krateo.io/' + k: 'x.y.z'}), [(k, 'didyoumean', 'app.marketplace.detail.row-didyoumean', hint)])
    expect('near miss is never read as a component named like it', [p for p in kinds({'krateo.io/requires-crds': '>= 1.0.0'})[0]['prerequisites'] if p['state'] in ('notfound', 'declared', 'unreadable')], [])
    expect('requires-target is reserved and has no checker: not understood, no hint', NU({'krateo.io/requires-target': 'x'}), [('requires-target', 'notunderstood', 'app.marketplace.detail.row-notunderstood', '')])
    expect('an invalid chart name is shown, not dropped or read as a component', NU({'krateo.io/requires-Foo': '>= 1'}), [('requires-Foo', 'notunderstood', 'app.marketplace.detail.row-notunderstood', '')])
    expect('CONTROL: the three valid forms and a plain chart name are none of that', [x for x in NU({'krateo.io/requires-crd': 'a.b', 'krateo.io/requires-namespace': 'a', 'krateo.io/requires-provider': 'w.p.io', 'krateo.io/requires-oasgen-provider-crd': '>= 1.0.0', 'krateo.io/requires-foo': '>= 1.0.0'}) if x[1] in ('notunderstood', 'didyoumean')], [])
    expect('a reason key is not a requirement', [x for x in NU({'krateo.io/requires-crd': 'a.b', 'krateo.io/requires-crd-reason': 'why'}) if x[1] in ('notunderstood', 'didyoumean')], [])
    # REASONS: crd, namespace and provider reasons are shown like a component's
    rr = kinds({'krateo.io/requires-crd': 'a.b', 'krateo.io/requires-crd-reason': 'because crd', 'krateo.io/requires-namespace': 'n', 'krateo.io/requires-namespace-reason': 'because ns',
                'krateo.io/requires-provider': 'w.p.io', 'krateo.io/requires-provider-reason': 'because prov'})[0]
    expect('reasons of crd, namespace and provider rows', {p['name']: p['why'] for p in rr['prerequisites']}, {'CRDs': 'a (b) · because crd', 'Namespace n': 'because ns', 'Provider w.p.io': 'because prov'})
    expect('CONTROL: no reason declared: empty, not another row\'s', {p['why'] for p in kinds({'krateo.io/requires-crd': 'a.b', 'krateo.io/requires-namespace': 'n', 'krateo.io/requires-namespace-reason': 'only ns'})[0]['prerequisites'] if p['name'] != 'Namespace n'}, {'a (b)'})
    # A read that FAILED is never "missing" (a refused one, a 5xx, a timeout): only a 404 says "not found here".
    crd = lambda n, ok=True: {'metadata': {'name': n}, 'status': {'conditions': [{'type': 'Established', 'status': 'True' if ok else 'False'}]}}
    CR = lambda **r: [(p['name'], p['state'], p['labelKey']) for p in kinds({'krateo.io/requires-crd': 'a.example.io, b.example.io'}, **r)[0]['prerequisites']]
    expect('crd: found, and absent with a 404 is not found here', CR(crds=[crd('a.example.io')]) and [x[1] for x in CR(crds='ERROR:404 not found')], ['missing'])
    expect('crd: 403 is not "not found here"', [x[1] for x in CR(crds='ERROR')], ['unchecked'])
    expect('crd: 503 is not "not found here"', [x[1] for x in CR(crds='ERROR:503 service unavailable')], ['unchecked'])
    expect('crd: a timeout is not "not found here"', [x[1] for x in CR(crds='ERROR:context deadline exceeded')], ['unchecked'])
    expect('crd: its row says it cannot be checked with this access, with the existing key', [x[2] for x in CR(crds='ERROR')], ['app.marketplace.detail.row-unchecked'])
    expect('CONTROL crd: nothing failed and nothing found is missing, the 404 row keeps its key', [(x[1], x[2]) for x in CR(crds=[])], [('missing', 'app.marketplace.detail.row-crd-missing')])
    expect('CONTROL crd: found beside a missing one', [x[1] for x in CR(crds=[crd('a.example.io')])], ['partial'])
    expect('crd: not Established and no error: still not found here (no text for it yet)', [x[1] for x in CR(crds=[crd('a.example.io', False), crd('b.example.io')])], ['partial'])
    cu = kinds({'krateo.io/requires-crd': 'a.example.io, b.example.io'}, crds='ERROR')[0]
    expect('crd: the summary says some could not be checked, not that they are missing', (cu['prerequisitesKey'], cu['prerequisitesParams'].get('unchecked'), cu['prerequisitesParams']['notfound']), ('app.marketplace.detail.prereq-summary-unchecked', 1, 0))
    # several errors in one read (one per name, a 404 beside a 403): the def itself, on the filter's own text
    flt = chart.get('RESTAction', 'marketplace-detail')['spec']['filter']
    defs = flt[flt.index('def readFailedBeyondNotFound'):flt.index('def kindRows')]
    RF = lambda err: tbi.jq(defs + ' ' + __import__('json').dumps(err) + ' | readFailedBeyondNotFound', {})
    expect('errors: only 404s: not beyond not found', [RF([{'code': 404}, {'code': 404, 'reason': 'NotFound'}]), RF([]), RF(None), RF([{'error': '404 not found'}])], [False, False, False, False])
    expect('errors: a 404 beside a 403, a 503 or a bare string: beyond not found', [RF([{'code': 404}, {'code': 403}]), RF([{'code': 404}, {'code': 503}]), RF([{'code': 404}, 'boom'])], [True, True, True])
    # provider: the group or kinds read FAILED: unchecked; served nowhere (a 404) is not found
    PS = lambda **r: [(p['name'], p['state']) for p in kinds(dict(P), **r)[0]['prerequisites']]
    expect('provider: the group read failed (503): cannot be checked, not "not found"', PS(providerGroups='ERROR:503 service unavailable'), [('Provider widgets.prov.example.io', 'unchecked')])
    expect('provider: the group read refused (403): cannot be checked', PS(providerGroups='ERROR'), [('Provider widgets.prov.example.io', 'unchecked')])
    expect('provider: the kinds read failed (timeout): cannot be checked', PS(providerGroups=[grp], providerKinds='ERROR:context deadline exceeded'), [('Provider widgets.prov.example.io', 'unchecked')])
    expect('provider: the group is not served (404): not found here', PS(providerGroups='ERROR:404 not found'), [('Provider widgets.prov.example.io', 'notfound')])
    expect('CONTROL provider: no error at all and no kind served: not found here', PS(providerGroups=[], providerKinds=[]), [('Provider widgets.prov.example.io', 'notfound')])
    expect('CONTROL provider: served, objects Ready: met', PS(providerGroups=[grp], providerKinds=[res], providers=[lst('True')]), [('Provider widgets.prov.example.io', 'met')])
    def formdef(ann, **reads):
        resp = dict(tbi.responses(tbi.prs('closed')), catalog=tbi.snapshot_catalog({'bp': [entry('1.3.0', ann)]}), operators=tbi.snapshot_catalog({}))
        resp.pop('catalogLive', None)
        resp.update(reads)
        return tbi.resolve(chart, 'blueprint-install-formdef', resp, {'name': 'bp'})
    fd = formdef(dict(P, **{'krateo.io/requires-namespace': 'a'}), reqNamespaces=[ns('a')], providerGroups=[grp], providerKinds=[res], providers='ERROR')
    expect('install form: rows and the worst state', ([(r['name'], r['state']) for r in (fd.get('prereq') or {}).get('rows', [])], (fd.get('prereq') or {}).get('state')), ([('Namespace a', 'met'), ('Provider widgets.prov.example.io', 'unchecked')], 'unchecked'))
    fd = formdef(dict(P, **{'krateo.io/requires-namespace': 'a'}), reqNamespaces=[ns('a')], providerGroups=[grp], providerKinds=[res], providers=[lst('True')])
    expect('install form: all met', (fd['prereq']['state'], fd['prereq']['count']), ('allmet', 0))
    fd = formdef(dict(P, **{'krateo.io/requires-namespace': 'a'}), reqNamespaces='ERROR', reqNamespaceAccess=[sar('a', True)], providerGroups=[grp], providerKinds=[res], providers='ERROR')
    expect('install form: not found outranks cannot be checked', (fd['prereq']['state'], fd['prereq']['count']), ('notfound', 1))
    fd = formdef({'krateo.io/requires-namespace': 'Bad_Name', 'krateo.io/requires-crds': 'x.y'})
    expect('install form: not understood rows, never met, the alert says so', ([(r['name'], r['state']) for r in fd['prereq']['rows']], fd['prereq']['state'], fd['prereq']['count'], fd['prereq']['retry']),
           ([('requires-crds', 'didyoumean'), ('Namespace Bad_Name', 'notunderstood')], 'notunderstood', 2, False))
    expect('install form: the near miss row carries the word it likely meant', [r['found'] for r in fd['prereq']['rows'] if r['state'] == 'didyoumean'], ['requires-crd'])
    expect('CONTROL: install form, valid declarations: no not-understood state', fd_state := formdef({'krateo.io/requires-namespace': 'a'}, reqNamespaces=[ns('a')])['prereq']['state'], 'allmet')
    fdc = lambda **r: [(x['name'], x['state']) for x in formdef({'krateo.io/requires-crd': 'a.example.io'}, **r)['prereq']['rows']]
    expect('install form: a CRD read that failed is cannot be checked, a 404 is not found, found is found', (fdc(crds='ERROR'), fdc(crds='ERROR:404 not found'), fdc(crds=[crd('a.example.io')])),
           ([('CRDs', 'unchecked')], [('CRDs', 'notfound')], [('CRDs', 'crdfound')]))
    fdp = lambda **r: [(x['name'], x['state']) for x in formdef(dict(P), **r)['prereq']['rows']]
    expect('install form: a provider group read that failed is cannot be checked, a 404 is not found', (fdp(providerGroups='ERROR:503 service unavailable'), fdp(providerGroups='ERROR:404 not found')),
           ([('Provider widgets.prov.example.io', 'unchecked')], [('Provider widgets.prov.example.io', 'notfound')]))
    fsteps = {x['name']: x for x in chart.get('RESTAction', 'blueprint-install-formdef')['spec']['api']}
    expect('install form reads the same four steps', [n for n in ('reqNamespaces', 'providerGroups', 'providerKinds', 'providers') if n in fsteps], ['reqNamespaces', 'providerGroups', 'providerKinds', 'providers'])
    # the step reads nothing when not installed
    ra = chart.get('RESTAction', 'marketplace-detail')
    it = [s for s in ra['spec']['api'] if s['name'] == 'comps'][0]['dependsOn']['iterator']
    expect('comps iterator empty when not installed', tbi.jq(it, {'name': 'bp', 'catalog': tbi.snapshot_catalog({'bp': [entry('1.3.0')]}) and {'entries': {'bp': [entry('1.3.0')]}}, 'compdefs': []}), [])
    inst = tbi.jq(it, {'name': 'bp', 'catalog': {'entries': {'bp': [entry('1.3.0')]}}, 'compdefs': [proj(cd())]})
    expect('comps iterator when installed', inst, [{'group': 'composition.krateo.io', 'version': 'v1-3-0', 'resource': 'bps'}])

def pill_checks(chart):
    """The install form's prerequisite pill: the version only when there is one, never a bare "found"."""
    def pill(st, found):
        row = tbi.widget(chart, 'Listy', 'blueprint-install-prereq-list', 'dataSource', {'prereq': {'rows': [{'name': 'x', 'state': st, 'found': found, 'tone': 'green'}]}}, {})[0]
        return (row['stateKey'], row['stateText'], row['stateParams'])
    P = 'app.marketplace.install.prereq-state-'
    expect('pill: met with a version', pill('met', '1.2.0'), (P + 'met-found', 'Met · {found}', {'found': '1.2.0', 'missing': 0, 'count': 0}))
    expect('pill: met without one', pill('met', '')[:2], (P + 'met-plain', 'Met'))
    expect('pill: not met with a version', pill('notmet', '1.2.0'), (P + 'notmet-found', 'Not met · {found}', {'found': '1.2.0', 'missing': 0, 'count': 0}))
    expect('pill: not met without one', pill('notmet', '')[:2], (P + 'notmet-plain', 'Not met'))
    expect('pill: another state keeps its own key', pill('notfound', '')[:2], (P + 'notfound', 'Not found here'))

chart = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page')))
try:
    checks(chart)
    pill_checks(chart)
except Exception as e:
    fails.append(f'{type(e).__name__}: {e}')
for f in fails: print('FAIL', f)
print(f'{"FAIL" if fails else "PASS"}: {len(fails)} problem(s)')
sys.exit(1 if fails else 0)
