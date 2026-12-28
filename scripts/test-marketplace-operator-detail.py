#!/usr/bin/env python3
"""The operator half of the Marketplace entry page, over the chart's own jq and the publishing fixtures (scripts/fixtures/operators-samples/right/full).

  - not installed: Install, no tag, no notice; installed with no Composition: "Set it up" to the existing create form, a tag and the chart's setup sentence
    (plain, cut at 200 with an ellipsis, the whole text on the About card); a Composition not Ready: its message word for word, nothing invented; Ready:
    the tag Ready, Open to the Composition. Status comes from the Composition, never the CompositionDefinition; an unreadable Composition list is
    "could not be read", never "not installed" nor "not set up".
  - the definitions: the LOWEST definitions-version among the CRDs of requires-crd counts; below the range of requires-<component>-crd: "older than the
    operator" (tag Update needed, a notice); no annotation: "version unknown", never "older"; a CRD not found: "not installed"; a 403: "could not be read".
  - "Blueprints that need it": the outcome blueprints whose newest version requires a component the operator provides; none: nothing.
  - the CRD step keeps only the name, the Established condition and the definitions-version annotation (a CRD is megabytes).
  - not an operator: none of this appears.
With --crds DIR every widget resolved here is validated against its CRD, strictly.
Usage: test-marketplace-operator-detail.py [--crds DIR]. Needs helm and jq. Exit code = failed checks."""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import importlib.util, os, sys, yaml
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_s = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_s); _s.loader.exec_module(tbi)
BASE = 'https://krateo-blueprints.github.io/charts'
FULL = yaml.safe_load(open(os.path.join(HERE, 'fixtures', 'operators-samples', 'right', 'full', 'Chart.yaml')))['annotations']
fails = []
def expect(what, got, want):
    if got != want: fails.append(f'{what}: got {got!r}, want {want!r}')

def entry(name, v='1.28.0', ann=None, kind='operator'):
    a = dict(FULL if ann is None else ann)
    if kind: a['krateo.io/kind'] = kind
    return {'name': name, 'version': v, 'description': 'd', 'digest': 'sha256:' + name.encode().hex()[:8] * 8, 'urls': [f'{BASE}/operators/{name}-{v}.tgz'], 'annotations': a}
def bp(name, comp, v='1.0.0'):
    return {'name': name, 'version': v, 'description': name, 'digest': 'sha256:' + name.encode().hex()[:8] * 8, 'urls': [f'{BASE}/blueprints/{name}-{v}.tgz'],
            'annotations': {'krateo.io/kind': 'outcome', 'krateo.io/category': 'virtual-machine', f'krateo.io/requires-{comp}': '>=1.0.0', 'krateo.io/display-name': 'Web ' + name}}
def cd(name='op', v='1.28.0'):
    return {'metadata': {'name': name, 'namespace': 'krateo-system'}, 'spec': {'chart': {'version': v, 'repo': name, 'url': BASE + '/operators'}},
            'status': {'apiVersion': 'composition.krateo.io/v1-28-0', 'resource': 'ops'}}
def comp(name, status, reason, message=''):
    return {'apiVersion': 'composition.krateo.io/v1-28-0', 'kind': 'Op', 'metadata': {'name': name, 'namespace': 'ack-system', 'creationTimestamp': '2026-01-01T00:00:00Z'},
            'status': {'conditions': [{'type': 'Ready', 'status': status, 'reason': reason, 'message': message}]}}
def crd(name, ver=None, pack=None):
    ann = ({'krateo.io/definitions-version': ver} if ver else {}) | ({'krateo.io/definitions-chart': pack} if pack else {})
    return {'apiVersion': 'apiextensions.k8s.io/v1', 'kind': 'CustomResourceDefinition', 'metadata': {'name': name, 'annotations': dict(ann, big='x' * 500)},
            'spec': {'versions': [{'schema': 'big' * 100}]}, 'status': {'conditions': [{'type': 'Established', 'status': 'True'}, {'type': 'NamesAccepted', 'status': 'True'}]}}

def page(chart, ann=None, compdefs=(), comps='NONE', crds='NONE', kind='operator', bps=None, name='op', extra=None):
    snap = tbi.snapshot_catalog(bps if bps is not None else {'web': [bp('web', 'example-operator')], 'other': [bp('other', 'unrelated')]}, {name: [entry(name, ann=ann, kind=kind)]})
    resp = {'catalog': snap, 'operators': snap, 'compdefs': {'items': list(compdefs)}}
    if comps == 'ERROR': resp['comps'] = 'ERROR'
    elif comps != 'NONE': resp['comps'] = {'items': comps}
    if crds != 'NONE': resp['crds'] = crds
    resp.update(extra or {})
    return tbi.resolve(chart, 'marketplace-detail', resp, {'name': name})

def parts(out): return [(p['part'], p['stateLabel'], p['detail']) for p in out['opParts']]

def checks(chart):
    o = page(chart)
    expect('an operator entry is an operator, titled by its chart name', (o['operator'], o['title']), (True, 'op'))
    expect('not installed: Install, no tag, no notice', (o['opState'], o['operatorAction'], o['opTag'], o['opNotice']), ('notinstalled', 'install', [], None))
    expect('what it manages, by the runs-on names', (o['opManagesText'], o['opManagesUnknown']), ('OVHcloud, OpenStack', []))
    expect('needed by: only blueprints requiring a component it provides, by their titles, the need word by its shared key, the version under it', [(b['title'], b['navHref'], b['need'], b['needKey'], b['versionLine']) for b in o['opNeededBy']], [('Web web', '/marketplace/web', 'Virtual machine', 'app.marketplace.grid.need-virtual-machine', 'v1.0.0')])
    expect('the Operator part says not installed, the definitions part is not installed', parts(o), [('Definitions', 'Not installed', 'example-definitions'), ('Operator', 'Not installed', 'op')])
    o = page(chart, compdefs=[cd()], comps=[])
    expect('registered without a Composition: set it up, tagged, the setup sentence', (o['opState'], o['operatorAction'], [t['label'] for t in o['opTag']], o['opNotice']['title'], o['opNotice']['description']),
           ('notsetup', 'setup', ['Not set up yet'], 'Installed, not set up yet', FULL['krateo.io/setup']))
    expect('Set it up opens the existing create form', o['createHref'], '/blueprints/krateo-system/op/new')
    o = page(chart, compdefs=[cd()], comps='ERROR')
    expect('an unreadable Composition list is neither not installed nor not set up', (o['opState'], o['operatorAction'], o['opTag'], o['opNotice']), ('unreadable', '', [], None))
    msg = 'the ACK EC2 controller cannot reach the cluster: connection refused'
    o = page(chart, compdefs=[cd()], comps=[comp('c', 'False', 'ReconcileFailed', msg)])
    expect('not ready: its message word for word, nothing added', (o['opState'], o['opNotice']['type'], o['opNotice']['title'], o['opNotice']['description'], [t['label'] for t in o['opTag']], o['operatorAction']), ('failed', 'error', 'Not ready', msg, ['Not ready'], 'open'))
    o = page(chart, compdefs=[cd()], comps=[comp('c', 'True', 'Available')])
    expect('ready: tag Ready, no notice, Open to the Composition', (o['opState'], [t['label'] for t in o['opTag']], o['opNotice'], o['operatorAction'], o['operatorOpenHref'].split('?')[0]), ('healthy', ['Ready'], None, 'open', '/compositions/ack-system/c'))
    o = page(chart, compdefs=[cd()], comps=[comp('a', 'True', 'Available'), comp('b', 'False', 'ReconcileFailed', 'm')])
    expect('several Compositions: the one that is not ready decides, nothing is guessed', (o['opState'], o['opNotice']['description'], o['operatorOpenHref']), ('failed', 'm', '/blueprints/krateo-system/op'))
    # definitions
    ann = dict(FULL, **{'krateo.io/requires-crd': 'a.example.io, b.example.io'})
    names = lambda *v: [crd('a.example.io', v[0]), crd('b.example.io', v[1])]
    o = page(chart, ann=ann, compdefs=[cd()], comps=[comp('c', 'True', 'Available')], crds=names('1.2.0', '1.1.0'))
    d = o['opParts'][0]
    expect('the lowest definitions-version counts; below the range it is older', (d['version'], d['stateLabel'], [t['label'] for t in o['opTag']], o['opNotice']['title']), ('1.1.0', 'Older than the operator', ['Update needed'], 'The definitions are older than the operator'))
    expect('the older notice names both versions', (o['opNotice']['params'], 'needs definitions >= 1.2.0, < 2.0.0, this cluster has 1.1.0' in o['opNotice']['description']), ({'range': '>= 1.2.0, < 2.0.0', 'version': '1.1.0'}, True))
    o = page(chart, ann=ann, compdefs=[cd()], comps=[comp('c', 'True', 'Available')], crds=names('1.2.0', '1.3.0'))
    expect('in range: installed, no notice', (o['opParts'][0]['stateLabel'], o['opNotice']), ('Installed', None))
    o = page(chart, ann=ann, compdefs=[cd()], comps=[comp('c', 'True', 'Available')], crds=names('1.2.0', None))
    expect('one CRD with the annotation is enough to judge', o['opParts'][0]['version'], '1.2.0')
    o = page(chart, ann=ann, compdefs=[cd()], comps=[comp('c', 'True', 'Available')], crds=names(None, None))
    expect('no version annotation anywhere: version unknown, never older, no notice', (o['opParts'][0]['stateLabel'], o['opNotice'], [t['label'] for t in o['opTag']]), ('Version unknown', None, ['Ready']))
    # a list of packs: one line each, trimmed, a name once; older is per pack
    lann = dict(ann, **{'krateo.io/definitions-chart': ' pack-a, pack-b ,pack-a,'})
    lcrds = [crd('a.example.io', '1.3.0', 'pack-a'), crd('b.example.io', '1.1.0', 'pack-b')]
    o = page(chart, ann=lann, compdefs=[cd()], comps=[comp('c', 'True', 'Available')], crds=lcrds)
    expect('three names with blanks and a repeat: two lines, each with its own version and verdict', [(p['name'], p['version'], p['stateLabel']) for p in o['opParts'] if p['part'] == 'Definitions'],
           [('pack-a', '1.3.0', 'Installed'), ('pack-b', '1.1.0', 'Older than the operator')])
    expect('one pack older: the tag and the notice say so, naming that pack version', ([t['label'] for t in o['opTag']], o['opNotice']['params']), (['Update needed'], {'range': '>= 1.2.0, < 2.0.0', 'version': '1.1.0'}))
    o = page(chart, ann=lann, compdefs=[cd()], comps=[comp('c', 'True', 'Available')], crds=[crd('a.example.io', '1.0.0'), crd('b.example.io', '1.0.0')])
    expect('several packs and CRDs that name none: unknown for each, never older', [(p['name'], p['stateLabel']) for p in o['opParts'] if p['part'] == 'Definitions'], [('pack-a', 'Version unknown'), ('pack-b', 'Version unknown')])
    o = page(chart, ann=dict(ann, **{'krateo.io/definitions-chart': 'pack-a'}), compdefs=[cd()], comps=[comp('c', 'True', 'Available')], crds=names('1.2.0', '1.3.0'))
    expect('one pack: CRDs that name none count for it, as before', [(p['name'], p['version']) for p in o['opParts'] if p['part'] == 'Definitions'], [('pack-a', '1.2.0')])
    o = page(chart, ann=ann, compdefs=[cd()], comps=[comp('c', 'True', 'Available')], crds='ERROR:404 not found')
    expect('a CRD that is not there: not installed', o['opParts'][0]['stateLabel'], 'Not installed')
    o = page(chart, ann=ann, compdefs=[cd()], comps=[comp('c', 'True', 'Available')], crds='ERROR')
    expect('a CRD that cannot be read (403): could not be read, not not installed', o['opParts'][0]['stateLabel'], 'Could not be read')
    # setup text
    long = 'x' * 250
    o = page(chart, ann=dict(FULL, **{'krateo.io/setup': long}), compdefs=[cd()], comps=[])
    expect('a setup over 200 characters is cut visibly on the notice and whole on the page', (o['opNotice']['description'], o['opSetup']), ('x' * 199 + chr(0x2026), long))
    # not an operator
    o = page(chart, kind='definitions')
    expect('not an operator: nothing of this', (o['operator'], o['opParts'], o['opNeededBy'], o['opNotice'], o['operatorAction']), (False, [], [], None, ''))
    o = page(chart, kind=None, ann={})
    expect('no kind at all: nothing of this either', (o['operator'], o['operatorAction']), (False, ''))
    # the way there: a blueprint's component row opens the operator that provides it
    def bpage(ops, comps_dep=None, comp='example-operator', sts=None):
        sn = tbi.snapshot_catalog({'web': [bp('web', comp)]}, ops)
        resp = {'catalog': sn, 'operators': sn, 'compdefs': {'items': []}}
        if comps_dep is not None: resp['components'] = comps_dep
        if sts is not None: resp['statefulsets'] = sts
        return tbi.resolve(chart, 'marketplace-detail', resp, {'name': 'web'})
    row = lambda o: [(p['name'], p['openVisible'], p['actionPath']) for p in o['prerequisites']]
    expect('a component no one has installed, provided by an operator: Open, to that operator', row(bpage({'op': [entry('op')]})), [('example-operator', 'true', 'marketplace/op')])
    expect('no operator provides it (provides-component missing): no Open, whatever the chart is called', row(bpage({'example-operator': [entry('example-operator', ann={'krateo.io/kind': 'operator'})]})), [('example-operator', 'false', '')])
    dep = [{'items': [{'metadata': {'labels': {'app.kubernetes.io/name': 'example-operator', 'app.kubernetes.io/version': '1.5.0'}}}]}]
    expect('met: the row says so, no link needed', row(bpage({'op': [entry('op')]}, dep)), [('example-operator', 'false', 'marketplace/op')])
    expect('a component that runs as a StatefulSet is found too: met', row(bpage({'op': [entry('op')]}, None, sts=dep)), [('example-operator', 'false', 'marketplace/op')])
    expect('a StatefulSet read that failed is not "not found"', [p['range'] for p in bpage({'op': [entry('op')]}, None, sts='ERROR')['prerequisites']], ['>=1.0.0 · could not be read'])
    expect('a definitions pack (kind definitions) is never the provider', row(bpage({'op': [entry('op', kind='definitions')]})), [('example-operator', 'false', '')])
    expect('two providers: the first by name, nothing else guessed', row(bpage({'zz': [entry('zz')], 'aa': [entry('aa')]})), [('example-operator', 'true', 'marketplace/aa')])
    ttl = lambda o: [(p['title'], p['why']) for p in o['prerequisites']]
    expect('the requirement row shows the provider title with the component name beside it', ttl(bpage({'op': [entry('op', ann=dict(FULL, **{'krateo.io/display-name': 'Amazon EC2'}))]})), [('Amazon EC2', 'example-operator')])
    expect('a provider without a display name: its chart name, the component beside it', ttl(bpage({'op': [entry('op')]})), [('op', 'example-operator')])
    expect('no provider known: the row is as before (component name, no title field)', ttl(bpage({'example-operator': [entry('example-operator', ann={'krateo.io/kind': 'operator'})]})), [('example-operator', '')])
    # ONE ROW PER SOURCE: the resource kinds a blueprint needs are grouped by the operator that declares them (its requires-crd), one row with a count, the names beside it
    # and, when the catalog holds that operator's definitions chart, one button to its install page. Kinds no operator declares are one row of their own, never guessed.
    ack = entry('ack', ann={'krateo.io/kind': 'operator', 'krateo.io/definitions-chart': 'ack-crds', 'krateo.io/provides-component': 'ack-chart',
                            'krateo.io/requires-crd': 'instances.ec2.example.io, vpcs.ec2.example.io'})
    packs = {'ack': [ack], 'ack-crds': [entry('ack-crds', kind='definitions', ann={})]}
    est = lambda n: {'metadata': {'name': n}, 'status': {'conditions': [{'type': 'Established', 'status': 'True'}]}}
    def srcpage(ops, crds, crdnames='instances.ec2.example.io, vpcs.ec2.example.io, tasks.other.io', comp=None):
        b = bp('web', 'ack-chart' if comp else 'none'); b['annotations'] = dict(b['annotations'], **{'krateo.io/requires-crd': crdnames})
        if not comp: b['annotations'] = {k: v for k, v in b['annotations'].items() if k != 'krateo.io/requires-none'}
        sn = tbi.snapshot_catalog({'web': [b]}, ops)
        return tbi.resolve(chart, 'marketplace-detail', {'catalog': sn, 'operators': sn, 'compdefs': {'items': []}, 'crds': crds}, {'name': 'web'})
    g = lambda o: [(p['title'], p['titleKey'], p['titleParams'], p['state'], p['label'], p['why'], p['defsVisible'], p['actionPath']) for p in o['prerequisites'] if p['name'].startswith('CRDs')]
    o = srcpage(packs, [])
    expect('resource kinds from one source: one row, its count, its chart, its names, and the one button to that chart', g(o),
           [('2 resource kinds, from ack-crds', 'app.marketplace.detail.row-crds-from', {'count': 2, 'chart': 'ack-crds'}, 'missing', 'not found here', 'instances, vpcs (ec2.example.io)', 'true', 'marketplace/ack-crds/install'),
            ('1 resource kind', 'app.marketplace.detail.row-crds', {'count': 1, 'chart': ''}, 'missing', 'not found here', 'tasks (other.io)', 'false', '')])
    expect('the sentence counts rows, not kinds, and names only what is above zero (no "0 met")', (o['prerequisitesKey'], o['prerequisitesParams']),
           ('app.marketplace.detail.prereq-counts', {'met': 0, 'notmet': 0, 'notfound': 2, 'unreadable': 0, 'declared': 0, 'c2': 'no', 'c3': 'no', 'c4': 'no', 'c5': 'no'}))
    o = srcpage(packs, [est('instances.ec2.example.io')])
    expect('one of two found: partial, saying how many are missing, the button stays', [(r[3], r[4], r[6]) for r in g(o)][:1], [('partial', '1 of 2 not found here', 'true')])
    o = srcpage(packs, [est('instances.ec2.example.io'), est('vpcs.ec2.example.io'), est('tasks.other.io')])
    expect('all found: found, no button, counted as met', ([(r[3], r[6]) for r in g(o)], o['prerequisitesParams']['met'], o['prerequisitesParams']['notfound']), ([('found', 'false'), ('found', 'false')], 2, 0))
    o = srcpage({'ack': [ack]}, [])
    expect('the catalog holds no definitions chart for that source: the row says where, no button', [(r[0], r[6], r[7]) for r in g(o)][:1], [('2 resource kinds, from ack-crds', 'false', '')])
    o = srcpage(packs, 'ERROR')
    expect('a read that failed: unchecked, never missing, and no button', ([(r[3], r[6]) for r in g(o)], o['prerequisitesKey']), ([('unchecked', 'false'), ('unchecked', 'false')], 'app.marketplace.detail.prereq-summary-unchecked'))
    o = srcpage(packs, [], comp=True)
    expect('the sentence separates only the parts that are there: a component and a source both not found, nothing else', (o['prerequisitesParams']['notfound'], o['prerequisitesParams']['c2'], o['prerequisitesParams']['c4']), (3, 'no', 'no'))
    o = srcpage(packs, [est('instances.ec2.example.io'), est('vpcs.ec2.example.io'), est('tasks.other.io')], comp=True)
    expect('a part that has a later one carries the comma (1 met, 1 not found here)', (o['prerequisitesParams']['met'], o['prerequisitesParams']['notfound'], o['prerequisitesParams']['c2']), (2, 1, 'yes'))
    # the header subtitle is one catalog message with parameters (so its words are in the viewer's language)
    hp = lambda o: tbi.widget(chart, 'PageHeader', 'marketplace-detail-page-header', 'subtitleParams', o, {})
    o = page(chart, ann=dict(FULL, **{'krateo.io/category': 'x'}))
    p1 = hp(dict(o, created='2026-12-01T10:00:00Z', category='virtual-machine', version='1.2.0', maturity='', title='Amazon EC2', name='ec2-chart'))
    expect('the subtitle parameters: parts, a separator, the time token', p1, {'info': 'ec2-chart  ·  v1.2.0', 'hasInfo': 'yes', 'hasAgo': 'yes', 'ago': '{ago:2026-12-01T10:00:00Z}'})
    p2 = hp(dict(o, created='', category='', version='', maturity='', title='', name='x'))
    expect('nothing to say: no separator, no time', (p2['hasInfo'], p2['hasAgo'], p2['info']), ('no', 'no', ''))
    p3 = hp(dict(o, created='2026-12-01T10:00:00Z', category='', version='', maturity='', title='', name='x'))
    expect('only the time: no separator', (p3['hasInfo'], p3['hasAgo']), ('no', 'yes'))
    # the install form: an operator is installed once per platform
    def form(ops, cds, name='op'):
        sn = tbi.snapshot_catalog({}, ops)
        return tbi.resolve(chart, 'blueprint-install-formdef', dict(tbi.CLOSED, catalog=sn, operators=sn, compdefs={'items': cds}, servedGroups={'groups': [{'name': 'composition.krateo.io', 'versions': [{'version': 'v1-28-0'}]}]},
                                                                   servedKinds=[{'groupVersion': 'composition.krateo.io/v1-28-0', 'resources': []}]), {'name': name})
    f0 = form({'op': [entry('op')]}, [])
    props = f0['schemaSpec']['properties']
    expect('an operator\'s form says operator in its two field descriptions, by key', (props['name']['descriptionKey'], props['namespace']['descriptionKey'], props['name']['description'], props['namespace']['description']),
           ('app.marketplace.install.field-name-operator', 'app.marketplace.install.field-namespace-operator', 'Name for the installed operator', 'Namespace to install the operator into'))
    # What blocks the operator's Install: the kind check and "already installed", never a CRD row (the three shared CRDs stay "not found here" in 0.4.0 although the operator brings them).
    def crd_form(found):
        sn = tbi.snapshot_catalog({}, {'op': [entry('op', ann=dict(FULL, **{'krateo.io/requires-crd': 'a.x.io, b.x.io, c.x.io'}))]})
        crds = [{'metadata': {'name': n}, 'status': {'conditions': [{'type': 'Established', 'status': 'True'}]}} for n in found]
        return tbi.resolve(chart, 'blueprint-install-formdef', dict(tbi.CLOSED, catalog=sn, operators=sn, compdefs={'items': []}, crds=crds, servedGroups={'read': True, 'versions': ['v1-28-0'], 'groups': []},
                                                                    servedKinds=[{'groupVersion': 'composition.krateo.io/v1-28-0', 'resources': []}]), {'name': 'op'})
    # CONTROL: what DOES switch Install off is the kind check when the platform's discovery could not be read (the first picture's fixture had none): then the same form is off.
    sn_c = tbi.snapshot_catalog({}, {'op': [entry('op')]})
    unread = tbi.resolve(chart, 'blueprint-install-formdef', dict(tbi.CLOSED, catalog=sn_c, operators=sn_c, compdefs={'items': []}), {'name': 'op'})
    expect('CONTROL: discovery unreadable switches Install off, with the kind-check sentence', (unread['submitDisabled'], 'app.marketplace.install.kind-check-unreadable' in [n['titleKey'] for n in unread['notices']]), (True, True))
    for label, found in (('(a) its own definitions present, one shared CRD missing', ['a.x.io', 'b.x.io']), ('(b) everything present', ['a.x.io', 'b.x.io', 'c.x.io']), ('(c) the operator\'s own definitions missing', [])):
        cf2 = crd_form(found)
        expect(f'a CRD row never switches Install off: {label}', (cf2['submitDisabled'], cf2['prereq']['state'] if found != ['a.x.io', 'b.x.io', 'c.x.io'] else 'ok'), (False, 'notfound' if found != ['a.x.io', 'b.x.io', 'c.x.io'] else 'ok'))
    f = form({'op': [entry('op')]}, [cd()])
    expect('already installed: the sentence names the chart and the version, the submit is off', (f['submitDisabled'], [(n['titleKey'], n['titleParams'], n['title']) for n in f['notices'] if n['titleKey'] == 'app.marketplace.install.operator-already']),
           (True, [('app.marketplace.install.operator-already', {'name': 'op', 'version': '1.28.0'}, 'op is already installed here (1.28.0). An operator is installed once per platform. Open it, or update it.')]))
    f = form({'op': [entry('op')]}, [])
    expect('an operator\'s form says operator: sentence and noun', ([n['titleKey'] for n in f['notices'] if n['titleKey'].startswith('app.marketplace.install.summary')], f['noun']), (['app.marketplace.install.summary-operator'], 'operator'))
    expect('not installed: the form is as before', (f['submitDisabled'], [n['titleKey'] for n in f['notices'] if n['titleKey'] == 'app.marketplace.install.operator-already']), (False, []))
    f = form({'op': [entry('op', kind='definitions')]}, [cd()])
    expect('only operators are held to once per platform (a blueprint is not)', [n['titleKey'] for n in f['notices'] if n['titleKey'] == 'app.marketplace.install.operator-already'], [])
    # the confirmation is words by key, in the catalog's languages
    o = page(chart, compdefs=[cd()], comps=[])
    cf = o['opDeleteConfirmation']
    expect('the Delete confirmation carries keys for title, message, ok and the plural alert', (cf['titleKey'], cf['messageKey'], cf['okLabelKey'], cf['alert']['messageKey'], cf['alert']['messageParams']),
           ('app.marketplace.operator.delete-title', 'app.marketplace.operator.delete-message', 'app.marketplace.operator.delete', 'app.marketplace.operator.delete-needed', {'count': 1}))
    # Delete: in the menu for an installed operator the caller may delete; off, with the reason, while a Composition exists; the confirmation names what stays and who needs it
    o = page(chart, compdefs=[cd()], comps=[])
    expect('installed, no Composition: Delete is on, its target is the CompositionDefinition, the confirmation says what stays and lists the blueprints that need it',
           (o['opMayDelete'], o['opDeleteBlocked'], o['opGvr'], o['opDeleteConfirmation']['message'], o['opDeleteConfirmation']['alert']['items'][0]['label']),
           (True, False, {'apiVersion': 'core.krateo.io/v1alpha1', 'resource': 'compositiondefinitions', 'name': 'op', 'namespace': 'krateo-system'}, 'The definitions and the objects made with them stay in this cluster.', 'Web web'))
    # The Delete BUTTON itself, on the page of an installed operator: pressable, with the whole confirmation and its name in it.
    button = lambda data: (tbi.widget(chart, 'Button', 'marketplace-operator-delete', 'disabled', data, {}),
                           tbi.widget(chart, 'Button', 'marketplace-operator-delete', 'actions.rest[0].confirmation', data, {}))
    for who, probe, offered in (('may delete', True, True), ('may not delete', False, False)):
        o = page(chart, compdefs=[cd()], comps=[], extra={'mayDelete': [{'allowed': probe}]})
        disabled, confirmation = button(o)
        expect(f'installed operator, {who}: the button is not locked and its confirmation is the page\'s own, whole',
               (disabled, confirmation == o['opDeleteConfirmation'], confirmation['titleParams']['name'] in confirmation['title'], bool(confirmation['message'] and confirmation['okLabel'])),
               (False, True, True, True))
        items = tbi.widget(chart, 'Dropdown', 'marketplace-operator-more', 'items', o, {})
        expect(f'installed operator, {who}: the menu', (o['opMayDelete'], items), (offered, [{'resourceRefId': 'marketplace-operator-delete'}]))
    o = page(chart, compdefs=[cd()], comps=[comp('c', 'True', 'Available')])
    expect('with a Composition Delete is off (blocked), not hidden', (o['opMayDelete'], o['opDeleteBlocked']), (True, True))
    expect('not installed: no Delete', (page(chart)['opMayDelete'], page(chart)['opGvr']), (False, {}))
    expect('the authorizer says no: no Delete in the menu', page(chart, compdefs=[cd()], comps=[], extra={'mayDelete': [{'allowed': False}]})['opMayDelete'], False)
    expect('the probe has no answer: Delete stays (the apiserver still refuses a write the caller may not make)', page(chart, compdefs=[cd()], comps=[], extra={'mayDeleteError': 'x'})['opMayDelete'], True)
    expect('the authorizer says yes: Delete', page(chart, compdefs=[cd()], comps=[], extra={'mayDelete': [{'allowed': True}]})['opMayDelete'], True)
    # the operator's fixed namespace (krateo.io/install-namespace), checked before the form
    nsann = lambda v: dict(FULL, **{'krateo.io/install-namespace': v})
    ok_ns = {'nsRead': {'metadata': {'name': 'ack-system'}}}
    gone = {'nsRead': 'ERROR:404 not found', 'nsReadError': 'namespaces "ack-system" not found'}
    yes, no = [{'allowed': True}], [{'allowed': False}]
    def ns(ann_v, extra):
        o = page(chart, ann=nsann(ann_v), compdefs=[cd()], comps=[], extra=extra)
        return (o['opNs']['state'], o['opSetupBlocked'])
    expect('no annotation: nothing said, nothing blocked', ns('', {}), ('none', False))
    expect('it exists and the person may create there: the sentence, Set it up usable', ns('ack-system', dict(ok_ns, mayCreateComp=yes, mayCreateNs=no)), ('ok', False))
    expect('it exists, no answer from the checks: usable', ns('ack-system', ok_ns), ('ok', False))
    expect('it exists but the person may not create the composition there: greyed', ns('ack-system', dict(ok_ns, mayCreateComp=no)), ('nocomp', True))
    expect('missing and the person may create namespaces: the hint and the button, Set it up greyed', ns('ack-system', dict(gone, mayCreateNs=yes)), ('missingcreate', True))
    expect('missing and the person may not: ask an administrator, greyed', ns('ack-system', dict(gone, mayCreateNs=no)), ('missingask', True))
    expect('missing, no answer on namespaces: usable (the apiserver decides)', ns('ack-system', gone), ('ok', False))
    expect('the list was refused (403): not treated as missing', ns('ack-system', {'nsRead': 'ERROR:403 forbidden', 'nsReadError': 'forbidden', 'mayCreateNs': yes}), ('ok', False))
    expect('an invalid value counts as missing for everybody but an administrator sees the note', (ns('Not Valid', {'mayCreateNs': no}), ns('Not Valid', {'mayCreateNs': yes}), ns('-bad', {'mayCreateNs': yes}), ns('a' * 64, {'mayCreateNs': yes})), (('none', False), ('invalid', False), ('invalid', False), ('invalid', False)))
    expect('the invalid value is quoted as written', page(chart, ann=nsann('Not Valid'), compdefs=[cd()], comps=[], extra={'mayCreateNs': yes})['opNs']['params'], {'namespace': '', 'value': 'Not Valid'})
    # the Installed here card: only a registration until it is set up, then where it really runs
    o = page(chart, compdefs=[cd()], comps=[])
    expect('not set up: Installed in the registration namespace (the banner says Installed too), no composition note', (o['installedKey'], o['installedParams'], o['compositionsState']), ('app.marketplace.operator.installed-notsetup', {'namespace': 'krateo-system', 'version': '1.28.0'}, 'empty'))
    o = page(chart, ann=nsann('ack-system'), compdefs=[cd()], comps=[])
    expect('not set up, with a fixed installation namespace: Registered in the registration namespace, never "Installed in" it (the operator is installed in its own namespace)', (o['installedKey'], o['installedParams']), ('app.marketplace.operator.installed-registered', {'namespace': 'krateo-system', 'version': '1.28.0'}))
    o = page(chart, compdefs=[cd()], comps=[comp('c', 'True', 'Available'), comp('d', 'True', 'Available')])
    expect('set up: Running in the namespace of its composition (comp helper puts it in ack-system)', (o['installedKey'], o['installedParams']['namespace']), ('app.marketplace.operator.installed-running', 'ack-system'))
    card = lambda o: [r['resourceRefId'] for r in tbi.widget(chart, 'Card', 'card-marketplace-detail-installed', 'items', o, {})]
    expect('not set up: the card holds the sentence only (no "No composition has been created")', card(page(chart, compdefs=[cd()], comps=[])), ['paragraph-marketplace-detail-installed'])
    # one notice, one filled button
    def left(extra):
        o = page(chart, ann=nsann('ack-system'), compdefs=[cd()], comps=[], extra=extra)
        ids = [r['resourceRefId'] for r in tbi.widget(chart, 'Flex', 'marketplace-detail-col-left', 'items', o, {})]
        return ([i for i in ids if i.startswith('alert-')], tbi.widget(chart, 'Button', 'marketplace-detail-action', 'type', o, {}))
    expect('missing, creatable: ONE notice (the missing namespace), no setup sentence, Set it up plain, Create namespace is the filled one', left(dict(gone, mayCreateNs=yes)), (['alert-marketplace-operator-ns-create'], 'default'))
    expect('missing, ask: ONE notice, nothing filled but the grey button stays the primary look', left(dict(gone, mayCreateNs=no)), (['alert-marketplace-operator-ns-ask'], 'primary'))
    expect('the namespace is there: the setup sentence only, no fixed-namespace notice on the page', left(dict(ok_ns, mayCreateComp=yes)), (['alert-marketplace-operator-notsetup'], 'primary'))
    # What Create namespace makes: a plain Namespace, named as the operator asks, with NO labels. A namespace without the tenant label counts as the platform's, which is what an operator's namespace is;
    # and the right it needs is `create` on namespaces and nothing else (granted to administrators by the portal chart's admins-create-namespaces role, behind adminCreateNamespaces, derived from this button).
    cn = chart.get('Button', 'marketplace-operator-create-ns')['spec']
    body = tbi.widget(chart, 'Button', 'marketplace-operator-create-ns', 'actions.rest[0].payload', {'opNs': {'name': 'ack-system'}}, {})
    # The way to the definitions: a Definitions part that is not installed offers its own install page (definitions are not cards); an installed one and the operator row offer nothing.
    miss = page(chart)['opParts']
    expect('definitions missing: Install the definitions, to its own install page; the operator row has none', [(p['part'], p['installVisible'], p['actionPath']) for p in miss],
           [('Definitions', 'true', 'marketplace/' + miss[0]['name'] + '/install'), ('Operator', 'false', '')])
    # The frontend shows a row action only when the row's visibleWhenKey reads the TEXT 'true' (RowActions.tsx): a boolean would hide the button for ever (the first picture showed none).
    expect('the row action reads that key, and the values are the text the frontend compares with', (chart.get('Listy', 'list-marketplace-operator-parts')['spec']['widgetData']['itemTemplate']['rowActions'][0]['visibleWhenKey'], all(isinstance(p['installVisible'], str) for p in miss)), ('installVisible', True))
    expect('the install page of a definitions chart says definitions, by key', (lambda f: (f['noun'], [n['titleKey'] for n in f['notices'] if n['titleKey'].endswith('summary-definitions')],
           f['schemaSpec']['properties']['name']['descriptionKey']))(form({'op': [entry('op', kind='definitions')]}, [])), ('definitions', ['app.marketplace.install.summary-definitions'], 'app.marketplace.install.field-name-definitions'))
    # The install page of the definitions says whose they are, by the operator beside them (same name without -crds); alone, the chart name as before.
    ann = dict(FULL, **{'krateo.io/display-name': 'Amazon EC2'})
    sn_d = tbi.snapshot_catalog({}, {'ec2': [entry('ec2', ann=ann)], 'ec2-crds': [entry('ec2-crds', kind='definitions')]})
    t = tbi.resolve(chart, 'blueprint-install-origin', dict(tbi.CLOSED, catalog=sn_d, operators=sn_d, compdefs={'items': []}), {'name': 'ec2-crds'})
    expect('definitions page: titled by the operator it belongs to, by key', (t['titleKey'], t['titleParams']['name'], t['title']), ('app.marketplace.install.title-install-definitions', 'Amazon EC2', 'Install the definitions of Amazon EC2'))
    sn_e = tbi.snapshot_catalog({}, {'ec2-crds': [entry('ec2-crds', kind='definitions')]})
    t = tbi.resolve(chart, 'blueprint-install-origin', dict(tbi.CLOSED, catalog=sn_e, operators=sn_e, compdefs={'items': []}), {'name': 'ec2-crds'})
    expect('definitions with no operator beside them: the chart name, the plain title', (t['titleKey'], t['titleParams']['name']), ('app.marketplace.install.title-install', 'ec2-crds'))
    # Not installed: an operator's page does not say "registers the blueprint" (the real operators index showed it); a blueprint's keeps its own sentence.
    expect('not installed: the operator sentence', page(chart)['installedKey'], 'app.marketplace.operator.installed-none')
    expect('not installed: a blueprint keeps the blueprint sentence', page(chart, kind='outcome', name='web2')['installedKey'], 'app.marketplace.detail.installed-none')
    expect('Create namespace sends a bare Namespace: name only, no labels, so no tenant', body, {'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': 'ack-system'}})
    expect('Create namespace is one POST of namespaces (create only)', [(r['resource'], r['verb']) for r in (cn.get('resourcesRefsTemplate') or [])[0:1] and [cn['resourcesRefsTemplate'][0]['template']]], [('namespaces', 'POST')])
    expect('Create namespace is the filled button', chart.get('Button', 'marketplace-operator-create-ns')['spec']['widgetData']['type'], 'primary')
    # the install page of an operator that is already installed: the sentence and Open, no form
    sn2 = tbi.snapshot_catalog({}, {'op': [entry('op', ann=dict(FULL, **{'krateo.io/display-name': 'Amazon EC2'}))]})
    def origin(cds):
        return tbi.resolve(chart, 'blueprint-install-origin', dict(tbi.CLOSED, catalog=sn2, operators=sn2, compdefs={'items': cds}), {'name': 'op'})
    h = origin([cd()])
    expect('installed operator: the page says so with its display name, not the chart name', (h['operatorHere'], h['titleParams']), ({'title': 'Amazon EC2', 'version': '1.28.0'}, {'name': 'Amazon EC2'}))
    h = origin([])
    expect('not installed: the form as before, titled by the display name', (h['operatorHere'], h['titleParams']), (None, {'name': 'Amazon EC2'}))
    pg = lambda o: [r['resourceRefId'] for r in tbi.widget(chart, 'Flex', 'page-blueprint-install', 'items', o, {})]
    expect('the page: header, sentence, Open; no form', pg(origin([cd()])), ['blueprint-install-page-header', 'blueprint-install-operator-here', 'blueprint-install-operator-open'])
    expect('the page, not installed: header, prerequisites, form', pg(origin([])), ['blueprint-install-page-header', 'blueprint-install-prereq-block', 'blueprint-install-form'])
    expect('Open goes to the operator page', tbi.widget(chart, 'Button', 'blueprint-install-operator-open', 'actions.navigate[0].path', origin([cd()]), {'name': 'op'}), '/marketplace/op')
    # the page assembles: every resourceRefId a widget names (in its items or in an items expression) is one of its resourcesRefs
    import re
    for d in chart.docs:
        sp = d.get('spec') or {}
        if 'resourcesRefs' not in sp: continue
        ids = {r.get('id') for r in (sp['resourcesRefs'].get('items') or [])}
        named = set(re.findall(r'resourceRefId: "?([A-Za-z0-9_.-]+)', yaml.safe_dump(sp.get('widgetDataTemplate') or [])))
        named |= {i.get('resourceRefId') for i in ((sp.get('widgetData') or {}).get('items') or []) if isinstance(i, dict)}
        named.discard(None)
        for n in sorted(named - ids): fails.append(f"{d['kind']}/{d['metadata']['name']} names {n} but has no resourcesRefs entry for it")
    for fl, want in (('marketplace-detail-col-left', ('card-marketplace-operator-parts', 'alert-marketplace-operator-older')), ('marketplace-detail-col-right', ('card-marketplace-operator-needed-by',))):
        sp = chart.get('Flex', fl)['spec']
        tpl = ' '.join(t['expression'] for t in sp.get('widgetDataTemplate') or [])
        expect(f'{fl} chooses its operator cards by .operator and reads the entry', (all(w in tpl for w in want), (sp.get('apiRef') or {}).get('name')), (True, 'marketplace-detail'))
        expect(f'{fl} lists its operator cards in ITS OWN resourcesRefs', all(w in {r['id'] for r in sp['resourcesRefs']['items']} for w in want), True)
    # the CRD step keeps little
    step = chart.get('RESTAction', 'marketplace-detail')['spec']['api']
    crdstep = [s for s in step if s['name'] == 'crds'][0]
    big = tbi.jq(crdstep['filter'], {'crds': [crd('a.example.io', '1.2.0')]})
    expect('the CRD step keeps the name, Established and the version only', (sorted(big[0]), sorted(big[0]['metadata']), [c['type'] for c in big[0]['status']['conditions']]), (['metadata', 'status'], ['annotations', 'name'], ['Established']))
    expect('...and no other annotation or schema', ('big' in big[0]['metadata']['annotations'], 'spec' in big[0]), (False, False))

chart = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page')))
checks(chart)
if '--crds' in sys.argv:
    crds_dir = sys.argv[sys.argv.index('--crds') + 1]
    tbi.RESOLVED.clear()
    sn = tbi.snapshot_catalog({'web': [bp('web', 'example-operator')]}, {'op': [entry('op')]})
    snap = {'catalog': sn, 'operators': sn, 'compdefs': {'items': [cd()]}, 'comps': {'items': [comp('c', 'False', 'ReconcileFailed', 'm')]}}
    out = tbi.resolve(chart, 'marketplace-detail', snap, {'name': 'op'})
    for kind, name in (('Alert', 'marketplace-operator-notice'), ('Alert', 'marketplace-operator-older'), ('Alert', 'marketplace-operator-notsetup'), ('Card', 'card-marketplace-operator-parts'), ('Listy', 'list-marketplace-operator-parts'),
                       ('Card', 'card-marketplace-operator-needed-by'), ('Listy', 'list-marketplace-operator-needed-by'), ('Flex', 'marketplace-detail-col-left'),
                       ('Flex', 'marketplace-detail-col-right'), ('Button', 'marketplace-detail-action'), ('PageHeader', 'marketplace-detail-page-header'),
                       ('Descriptions', 'descriptions-marketplace-detail-about'), ('Dropdown', 'marketplace-operator-more'), ('Alert', 'marketplace-operator-ns-create'), ('Alert', 'marketplace-operator-ns-ask'), ('Alert', 'marketplace-operator-ns-nocomp'), ('Alert', 'marketplace-operator-ns-invalid'), ('Button', 'marketplace-operator-create-ns'), ('Button', 'marketplace-operator-delete'), ('Button', 'marketplace-operator-delete-blocked'), ('Flex', 'marketplace-detail-actions'), ('Listy', 'list-marketplace-detail-prereqs')):
        tbi.resolved_widget(chart, kind, name, out, {'name': 'op'}, name)
    sn3 = tbi.snapshot_catalog({}, {'op': [entry('op')]})
    org_out = tbi.resolve(chart, 'blueprint-install-origin', dict(tbi.CLOSED, catalog=sn3, operators=sn3, compdefs={'items': [cd()]}), {'name': 'op'})
    for kind, name in (('Alert', 'blueprint-install-operator-here'), ('Button', 'blueprint-install-operator-open'), ('Flex', 'page-blueprint-install'), ('PageHeader', 'blueprint-install-page-header')):
        tbi.resolved_widget(chart, kind, name, org_out, {'name': 'op'}, name)
    bad = tbi.validate_resolved(crds_dir)
    print(f'{len(tbi.RESOLVED)} resolved widgets checked against their CRDs'); 
    for b in bad: fails.append(b)
for f in fails: print('FAIL:', f)
print(f'{len(fails)} failed')
sys.exit(len(fails))
