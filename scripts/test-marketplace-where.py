#!/usr/bin/env python3
"""The Marketplace "Where" (where the RESULT RUNS): the chart's krateo.io/runs-on annotation read by the page's OWN jq.

One rule (cloudsOf, _operators.tpl: an operator's manages, a blueprint's runs-on) feeds the card line, the entry row and the ONE cloud filter the Operators tab uses. This runs the blueprints-catalog
filter, as rendered by helm template, over a planted catalog and checks:
  - two ids on one blueprint: it appears under both filters, and each chip counts it;
  - ids written with spaces and capitals are read; a repeated id is shown once;
  - CONTROLS: an unknown id shows nothing (not even as written), an entry with no annotation shows nothing, an entry with ONLY unknown
    ids shows nothing, and an unknown ?cloud= value filters nothing;
  - the chips offer only values that occur in the catalog (a value no outcome declares has no chip), counted under the other filters;
  - nothing is inferred: a chart whose name and keywords say "aws" but has no annotation shows no place.
Usage: test-marketplace-where.py. Exit code = failed checks."""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import importlib.util, json, os, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
HELM = os.path.join(HERE, '..', 'helm')
_s = importlib.util.spec_from_file_location('ler', os.path.join(HERE, 'lint-extras-read.py'))
L = importlib.util.module_from_spec(_s); _s.loader.exec_module(L)

def jq(prog, data):
    with tempfile.NamedTemporaryFile('w', suffix='.json') as f:
        json.dump(data, f); f.flush()
        p = subprocess.run(_jqprog.argv('jq', prog) + [f.name], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:400])
    return json.loads(p.stdout.splitlines()[0])

def entry(name, runs=None, outcome=True, cat='virtual-machine', keywords=()):
    ann = {}
    if outcome: ann.update({'krateo.io/kind': 'outcome', 'krateo.io/category': cat})
    if runs is not None: ann['krateo.io/runs-on'] = runs
    return [{'name': name, 'description': name, 'version': '1.0.0', 'created': '2026-01-01T00:00:00Z', 'keywords': list(keywords),
             'urls': ['https://ex/%s-1.0.0.tgz' % name], 'annotations': ann}]

CATALOG = {
  'vm-gcp': entry('vm-gcp', 'google-cloud'),
  'vm-both': entry('vm-both', ' AWS ,google-cloud, aws'),        # spaces, capitals and a duplicate
  'bucket-aws': entry('bucket-aws', 'aws', cat='storage'),
  'env-any': entry('env-any', 'any-cluster', cat='environment'),
  'db-unknown': entry('db-unknown', 'mars-cloud', cat='database'),          # control: unknown id only
  'db-mixed': entry('db-mixed', 'mars-cloud, azure', cat='database'),       # control: unknown dropped, known kept
  'net-missing': entry('net-missing', None, cat='network', keywords=['aws', 'google-cloud']),  # control: nothing inferred
  'net-empty': entry('net-empty', ' , ', cat='network'),                     # control: only separators
}
fails = []
def expect(what, got, want):
    if got != want: fails.append('%s: got %r, want %r' % (what, got, want))

def main():
    docs, err = L.render(os.path.join(HELM, 'marketplace-page'))
    if docs is None:
        print('FAIL helm template: %s' % err); return 1
    byname = {d['metadata']['name']: d for d in docs if d.get('kind') == 'RESTAction'}
    cat = byname['blueprints-catalog']['spec']['filter']
    det = byname['marketplace-detail']['spec']['filter']
    base = {'community': '1', 'catalog': {'entries': CATALOG}, 'operators': {'entries': {}}, 'compdefs': {'items': []}}
    out = jq(cat, base)
    cards = {c['name']: c for c in out['cards']}
    ids = lambda n: cards[n]['cloudIds']
    expect('one value', ids('vm-gcp'), ['google-cloud'])
    expect('two values, spaces/capitals, duplicate once', ids('vm-both'), ['aws', 'google-cloud'])
    expect('card line text', cards['vm-both']['versionLine'], 'v1.0.0 · AWS · Google Cloud')
    expect('any cluster is a value of its own', ids('env-any'), ['any-cluster'])
    expect('CONTROL unknown id only shows nothing', ids('db-unknown'), [])
    expect('CONTROL unknown id is not printed', cards['db-unknown']['versionLine'], 'v1.0.0')
    expect('CONTROL unknown dropped, known kept', ids('db-mixed'), ['azure'])
    expect('CONTROL no annotation shows nothing (not guessed from keywords)', ids('net-missing'), [])
    expect('CONTROL only separators shows nothing', ids('net-empty'), [])
    chips = {c['key']: c for c in out['cloudFacets']}
    expect('chip order: All first', [c['key'] for c in out['cloudFacets']][:1], ['all'])
    expect('chips offer only values that occur', sorted(k for k in chips if k != 'all'), ['any-cluster', 'aws', 'azure', 'google-cloud'])
    expect('CONTROL no chip for a value nobody declares', 'ovhcloud' in chips or 'mars-cloud' in chips, False)
    expect('aws counts both entries that run there', chips['aws']['count'], 2)
    expect('a two-value entry counts under both', (chips['google-cloud']['count'], chips['aws']['count']), (2, 2))
    expect('All counts all outcomes', chips['all']['count'], 8)
    expect('route keeps other filters', chips['aws']['route'], '/marketplace?community=1&cloud=aws')
    one = jq(cat, dict(base, catalog={'entries': {'a': CATALOG['vm-gcp'], 'b': CATALOG['vm-both'] and entry('b', 'google-cloud')}}))
    expect('CONTROL one value only: no filter is drawn', one['cloudFacets'], [])
    expect('CONTROL no chips on a catalog with no runs-on', jq(cat, dict(base, catalog={'entries': {'n': CATALOG['net-missing']}}))['cloudFacets'], [])
    # filtering
    sel = jq(cat, dict(base, cloud='AWS'))
    expect('?cloud=aws shows the two that run there', sorted(c['name'] for c in sel['cards']), ['bucket-aws', 'vm-both'])
    expect('?cloud=aws active chip', [k for k, c in {c['key']: c for c in sel['cloudFacets']}.items() if c['active']], ['aws'])
    both = jq(cat, dict(base, cloud='google-cloud'))
    expect('both-values entry appears under the second filter too', sorted(c['name'] for c in both['cards']), ['vm-both', 'vm-gcp'])
    junk = jq(cat, dict(base, cloud='mars-cloud'))
    expect('CONTROL unknown ?cloud= filters nothing', (junk['selectedCloud'], len(junk['cards'])), ('all', len(out['cards'])))
    # card text: brand names joined as one parameter, any-cluster as a yes/no parameter, the sentence is the text key's
    expect('card params: two brands', cards['vm-both']['whereParams'], {'version': 'v1.0.0', 'names': 'AWS, Google Cloud', 'any': 'false'})
    expect('card params: any cluster only', cards['env-any']['whereParams'], {'version': 'v1.0.0', 'names': 'none', 'any': 'true'})
    expect('CONTROL card params: unknown/missing give no names and no any', (cards['db-unknown']['whereParams']['names'], cards['db-unknown']['whereParams']['any'], cards['net-missing']['whereParams']['names']), ('none', 'false', 'none'))
    expect('card text key', cards['vm-gcp']['whereKey'], 'app.marketplace.card.version-where')
    expect('chip "all" uses the category row word', (chips['all']['label'], chips['all']['labelKey']), ('All', 'app.marketplace.grid.any'))
    # entry page: the row's value is the same two parameters as the card (the message builds the sentence in the viewer's language); the English text is the fallback
    def detail(name):
        return jq(det, {'name': name, 'catalog': {'entries': CATALOG}, 'operators': {'entries': {}}, 'compdefs': {'items': []}})
    d = detail('vm-both')
    expect('entry page: two brands, params', d['whereParams'], {'names': 'AWS, Google Cloud', 'any': 'false'})
    expect('entry page: any cluster only', detail('env-any')['whereParams'], {'names': 'none', 'any': 'true'})
    expect('CONTROL entry page: unknown only has no names and no any', detail('db-unknown')['whereParams'], {'names': 'none', 'any': 'false'})
    expect('CONTROL entry page: unknown only has no text', detail('db-unknown')['whereText'], '')
    expect('CONTROL entry page: missing annotation has no text', detail('net-missing')['whereText'], '')
    about = [x for x in docs if x.get('kind') == 'Descriptions' and x['metadata']['name'] == 'descriptions-marketplace-detail-about'][0]
    items_expr = [t['expression'].strip() for t in about['spec']['widgetDataTemplate'] if t['forPath'] == 'items'][0][2:-1]
    def rows(name):
        return [r for r in jq(items_expr, detail(name)) if r.get('labelKey') == 'app.marketplace.detail.about-where']
    r = rows('vm-both')
    expect('entry page: one row, key and params, English fallback', [(x['valueKey'], x['valueParams'], x['value']) for x in r],
           [('app.marketplace.detail.where-value', {'names': 'AWS, Google Cloud', 'any': 'false'}, 'AWS, Google Cloud')])
    expect('CONTROL entry page: unknown only has no row', rows('db-unknown'), [])
    expect('CONTROL entry page: no annotation has no row', rows('net-missing'), [])
    # the Registry row of the entry: the registry that stamped the entry, else the built-in one under its display name; the index's own date
    def rrows(inp):
        o = jq(det, inp)
        return o, [r for r in jq(items_expr, o) if r.get('labelKey') == 'app.marketplace.detail.label-registry']
    inp = {'name': 'vm-gcp', 'catalog': {'generated': '2026-12-14T04:26:00Z', 'entries': CATALOG}, 'operators': {'entries': {}}, 'compdefs': {'items': []}}
    o, r = rrows(inp)
    expect('Registry row: built-in name and its index date as milliseconds', [(x['value'], x['valueKey'], x['valueParams']) for x in r],
           [('krateo-blueprints, index of 2026-12-14', 'app.marketplace.detail.registry-value', {'name': 'krateo-blueprints', 'date': 1797222360000})])
    o, r = rrows(dict(inp, catalog={'entries': CATALOG}))
    expect('CONTROL Registry row: an index with no date says the name alone, with no date key', [(x['value'], 'valueKey' in x) for x in r], [('krateo-blueprints', False)])
    reg = {'_registries.json': json.dumps([{'name': 'partner-azure', 'enabled': True, 'ok': True}]),
           'partner-azure.json': json.dumps({'generated': '2026-12-02T11:08:00Z', 'entries': {'vm-gcp': entry('vm-gcp', 'azure')}})}
    o, r = rrows(dict(inp, name='vm-gcp~partner-azure', registryIndex=reg))
    expect('Registry row: another registry is named with ITS date', [(x['valueParams']['name'], x['value']) for x in r], [('partner-azure', 'partner-azure, index of 2026-12-02')])
    o, r = rrows(dict(inp, name='no-such-chart'))
    expect('CONTROL Registry row: an entry that does not exist has no row', r, [])
    # the header names the registry as a gray tag; the prerequisites say once how they were checked
    hdr = [x for x in docs if x.get('kind') == 'PageHeader' and x['metadata']['name'] == 'marketplace-detail-page-header'][0]
    tags_expr = [t['expression'] for t in hdr['spec']['widgetDataTemplate'] if t['forPath'] == 'tags'][0].strip()[2:-1]
    dd = dict(jq(det, {'name': 'vm-gcp', 'catalog': {'entries': CATALOG}, 'operators': {'entries': {}}, 'compdefs': {'items': []}}), found=True)
    tg = [t for t in jq(tags_expr, dd) if t.get('labelKey') == 'app.marketplace.detail.from-registry']
    expect('header: the registry is a gray tag with its name as a parameter', [(t['labelParams'], t['color'], t['label']) for t in tg], [({'name': 'krateo-blueprints'}, 'gray', 'from registry: krateo-blueprints')])
    expect('CONTROL header: no registry name, no tag', [t for t in jq(tags_expr, dict(dd, registryName='')) if t.get('labelKey') == 'app.marketplace.detail.from-registry'], [])
    card = [x for x in docs if x.get('kind') == 'Card' and x['metadata']['name'] == 'card-marketplace-detail-prereqs'][0]
    ex = [t['expression'] for t in card['spec']['widgetDataTemplate'] if t['forPath'] == 'items'][0].strip()[2:-1]
    expect('prerequisites: the how-checked sentence follows the list', [i['resourceRefId'] for i in jq(ex, {'prerequisites': [{'name': 'x'}]})][-1], 'paragraph-marketplace-detail-prereqs-how')
    expect('CONTROL prerequisites: no list, no how-checked sentence', [i['resourceRefId'] for i in jq(ex, {'prerequisites': []})], ['paragraph-marketplace-detail-prereqs'])
    small = jq(cat, dict(base, catalog={'entries': {k: v for k, v in CATALOG.items() if k in ('vm-gcp', 'vm-both', 'bucket-aws', 'env-any')}}))
    # NOT COVERED YET: a need with entries for some provider, a provider with entries for some other need, and no entry of its own
    expect('uncovered: the one gap, with the need word and the provider as keys', [(c['titleKey'], c['subKey'], c['detailKey']) for c in small['uncoveredCells'] if c['sub'] != 'Other providers'],
           [('app.marketplace.grid.need-storage', 'app.marketplace.where.google-cloud', 'app.marketplace.uncovered.detail')])
    expect('uncovered: a need that runs on any cluster is said not needed, once', [(c['titleKey'], c['subKey'], c['detailKey']) for c in small['uncoveredCells'] if c['sub'] == 'Other providers'],
           [('app.marketplace.grid.need-environment', 'app.marketplace.uncovered.other-providers', 'app.marketplace.uncovered.not-needed')])
    expect('uncovered: the head and both links come with the cells', ([h['key'] for h in small['uncoveredHead']], [a['key'] for a in small['uncoveredActions']]),
           (['app.marketplace.uncovered.title'], ['builder', 'registry']))
    cb = {'entries': {k: v for k, v in CATALOG.items() if k in ('vm-gcp', 'vm-both', 'bucket-aws', 'env-any')}}
    expect('Add a registry: an explicit no from the access stage is false (the button is greyed), an explicit yes is true, no answer is null (usable)',
           [jq(cat, dict(base, catalog=cb, mayRegistry=v))['mayAddRegistry'] for v in ([{'allowed': False}], [{'allowed': True}], None)], [False, True, None])
    acc = [st for st in byname['blueprints-catalog']['spec']['api'] if st.get('name') == 'mayRegistry'][0]['access']
    expect('Add a registry asks: create marketplaceregistries.marketplace.krateo.io, in the release namespace (the one the settings form writes to when both charts are installed together)',
           (acc['verb'], acc['group'], acc['resource'], acc['namespace']), ('create', 'marketplace.krateo.io', 'marketplaceregistries', 'krateo-system'))  # the namespace the render was given (helm template --namespace)
    btn = [x for x in docs if x.get('kind') == 'Button' and x['metadata']['name'] == 'marketplace-uncovered-add-registry'][0]
    dis = [t['expression'] for t in btn['spec']['widgetDataTemplate'] if t['forPath'] == 'disabled'][0].strip()[2:-1]
    expect('Add a registry: disabled only on an explicit false, with a reason on the button', ([jq(dis, {'mayAddRegistry': v}) for v in (False, True, None)], bool(btn['spec']['widgetData'].get('disabledReason'))), ([True, False, False], True))
    acts = [x for x in docs if x.get('kind') == 'Flex' and x['metadata']['name'] == 'marketplace-uncovered-actions'][0]
    aex = [t['expression'] for t in acts['spec']['widgetDataTemplate'] if t['forPath'] == 'items'][0].strip()[2:-1]
    expect('the two buttons are mounted only when there is a gap', ([i['resourceRefId'] for i in jq(aex, small)], jq(aex, {'uncoveredActions': []})), (['marketplace-uncovered-builder', 'marketplace-uncovered-add-registry'], []))
    full = {k: v for k, v in CATALOG.items() if k in ('vm-gcp', 'bucket-aws', 'env-any')}
    full['bucket-gcp'] = entry('bucket-gcp', 'google-cloud', cat='storage'); full['vm-aws'] = entry('vm-aws', 'aws')
    allc = jq(cat, dict(base, catalog={'entries': full}))
    expect('CONTROL uncovered: every need covered for every provider, no gap and no head or links (a need on any cluster is still said)', ([c['sub'] for c in allc['uncoveredCells']], allc['uncoveredHead'] != [], allc['uncoveredActions']), (['Other providers'], True, []))
    expect('CONTROL uncovered: an entry with no place or an unknown one makes no gap', [c['sub'] for c in jq(cat, dict(base, catalog={'entries': {k: v for k, v in CATALOG.items() if k in ('vm-gcp', 'vm-both', 'db-unknown', 'net-missing')}}))['uncoveredCells']], [])
    expect('CONTROL uncovered: the Operators tab has none', jq(cat, dict(base, section='operators'))['uncoveredCells'], [])
    ok = not fails
    print('[%s] marketplace Where: card, entry facts and chips read krateo.io/runs-on by one rule; unknown/missing show nothing' % ('PASS' if ok else 'FAIL'))
    for f in fails: print('        ' + f)
    return len(fails)

if __name__ == '__main__':
    sys.exit(main())
