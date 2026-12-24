#!/usr/bin/env python3
"""The Operators tab against the fixtures publishing keeps for the operator annotations (scripts/fixtures/operators-samples, the Chart.yaml of
every chart in krateo-blueprints/charts test/operators, see SOURCE.md), read the way the helm index hands them to the page.

For each fixture the README of that folder says what the portal should show; the checks here are that table:
  - kind operator: a card; kind definitions or no kind or an unknown kind: no card (a definitions pack has no entry of its own).
  - manages: the ids in the order written, spaces trimmed, a repeated id once; an id the table does not know is kept apart (managesUnknown),
    in no filter and never dropped.
  - provides-component: a blueprint requiring a component is met by the operator that provides it, by plain equality, among several;
    the operator that provides nothing is needed by nobody, whatever it is called.
Usage: test-marketplace-operator-samples.py. Needs helm and jq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util, os, sys
import yaml
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_s = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_s); _s.loader.exec_module(tbi)
FX = os.path.join(HERE, 'fixtures', 'operators-samples')
BASE = 'https://krateo-blueprints.github.io/charts'
fails = []
def expect(what, got, want):
    if got != want: fails.append(f'{what}: got {got!r}, want {want!r}')

entries = {}
for group in ('right', 'wrong', 'control'):
    for d in sorted(os.listdir(os.path.join(FX, group))):
        c = yaml.safe_load(open(os.path.join(FX, group, d, 'Chart.yaml')))
        n = f'{group}-{d}'
        entries[n] = [{'name': n, 'version': str(c['version']), 'description': f'{n} sample', 'digest': 'sha256:' + n.encode().hex()[:8] * 8,
                       'urls': [f'{BASE}/operators/{n}-{c["version"]}.tgz'], 'annotations': {k: str(v) for k, v in (c.get('annotations') or {}).items()}}]
def bp(name, comp):
    return {'name': name, 'version': '1.0.0', 'description': name, 'digest': 'sha256:' + name.encode().hex()[:8] * 8, 'urls': [f'{BASE}/blueprints/{name}-1.0.0.tgz'],
            'annotations': {'krateo.io/kind': 'outcome', f'krateo.io/requires-{comp}': '>=1.0.0'}}

def main():
    chart = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'marketplace-page')))
    bps = {'uses-main': [bp('uses-main', 'example-operator')], 'uses-hook': [bp('uses-hook', 'example-operator-webhook')]}
    snap = tbi.snapshot_catalog(bps, entries)
    out = tbi.resolve(chart, 'blueprints-catalog', {'catalog': snap, 'operators': snap, 'compdefs': {'items': []}}, {'community': '1', 'section': 'operators', 'show': '5'})
    cards = {c['name']: c for c in out['cards']}
    listed = {n for n, v in entries.items() if v[0]['annotations'].get('krateo.io/kind') == 'operator'}
    expect('exactly the charts of kind operator are cards', set(cards), listed)
    expect('the control chart (no annotation at all) is no card', 'control-old-crds-chart' in cards, False)
    expect('kind definitions is no card', [n for n in cards if n.startswith(('right-pack', 'wrong-pack', 'wrong-definitions-no-crd', 'wrong-definitions-with-deployment'))], [])
    expect('an unknown kind (operators) is no card', 'wrong-kind-unknown' in cards, False)
    m = lambda n: cards[n]['managesIds']
    expect('manages-two: both ids, in the order written', m('right-manages-two'), ['ovhcloud', 'openstack'])
    expect('a space after the comma is trimmed', m('wrong-manages-space'), ['ovhcloud', 'openstack'])
    expect('a repeated id counts once', m('wrong-manages-twice'), ['ovhcloud'])
    expect('an unknown id is shown as written, apart, and filters nothing', (m('wrong-manages-unknown'), cards['wrong-manages-unknown']['managesUnknown']), ([], ['ovh']))
    expect('no manages at all: no id, no unknown id', (m('right-minimal'), cards['right-minimal']['managesUnknown']), ([], []))
    need = lambda n: [b['name'] for b in cards[n]['neededByList']]
    expect('full provides two components: blueprints needing either are counted, once each', sorted(need('right-full')), ['uses-hook', 'uses-main'])
    expect('provides-missing: needed by nobody', cards['right-provides-missing']['neededByCount'], 0)
    expect('minimal: needed by nobody', cards['right-minimal']['neededByCount'], 0)
    expect('a provider of example-operator is needed by uses-main only', need('right-manages-two'), ['uses-main'])
    expect('a component nobody provides under that exact name is not matched', cards['wrong-provides-wrong-name']['neededByCount'], 0)
    expect('a name with a space or a bang is matched by nobody', cards['wrong-provides-malformed']['neededByCount'], 0)
    expect('a second wrong name among several does not hide the first', need('wrong-provides-second-wrong'), ['uses-main'])
    for f in fails: print('FAIL:', f)
    print(f'{len(fails)} failed')
    sys.exit(len(fails))
main()
