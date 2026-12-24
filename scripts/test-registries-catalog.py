#!/usr/bin/env python3
"""
test-registries-catalog — the catalog readers' multi-registry read (D4): portal.registriesSteps and portal.registriesDefs.

WHAT IT GUARDS. A registry an admin adds in Settings > Marketplace reaches the catalog through two api steps and one jq def
(helm/portal/templates/_catalog.tpl, copied into marketplace-page). Rendered for real with helm and run with jq on fixtures:
  1. Every enabled registry's charts are added under `<chart>~<registry>`, every version stamped with the registry and its
     address (no trailing slash), newest version first.
  2. A chart the catalog already carries, or another registry carries, is listed ONCE PER REGISTRY, labelled by registry
     (decided: show both); the catalog's own entry keeps its plain key and is untouched.
  3. A disabled registry, one never fetched (no index key), and one whose last fetch failed but left an index each report
     their own state in `.registries`; only enabled registries add charts.
  4. `.registries` says, per registry, how many charts its index has, how many the Marketplace lists (newest version carries
     the listed annotation), how many it added, and the registry's own last result.
  5. No registry steps (disabled, or unreadable): the input is unchanged and `.registries` is [].
  6. The steps are rendered only where the live index is read: not with liveIndex=false (air-gapped), not with source=external,
     and not with marketplace.registries.enabled=false. Neither step reads a Secret.

Usage: test-registries-catalog.py. Needs helm and jq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
TPL = os.path.join(os.path.dirname(HERE), 'helm', 'portal', 'templates', '_catalog.tpl')
VALUES = os.path.join(os.path.dirname(HERE), 'helm', 'portal', 'values.yaml')


def render(sets=()):
    """The two defines, rendered by helm from a one-template chart that includes the real _catalog.tpl."""
    with tempfile.TemporaryDirectory() as tmp:
        chart = os.path.join(tmp, 'c')
        os.makedirs(os.path.join(chart, 'templates'))
        open(os.path.join(chart, 'Chart.yaml'), 'w').write('apiVersion: v2\nname: c\nversion: 0.0.0\n')
        shutil.copy(TPL, os.path.join(chart, 'templates', '_catalog.tpl'))
        shutil.copy(VALUES, os.path.join(chart, 'values.yaml'))
        open(os.path.join(chart, 'templates', 'out.yaml'), 'w').write(
            'steps: |\n{{ include "portal.registriesSteps" . | indent 2 }}\n'
            'defs: |\n{{ include "portal.registriesDefs" . | indent 2 }}\n'
            'live: |\n{{ include "portal.catalogLiveDefs" . | indent 2 }}\n')
        cmd = ['helm', 'template', 'r', chart, '-n', 'krateo-system'] + [a for s in sets for a in ('--set', s)]
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode:
            raise SystemExit(p.stderr)
        return yaml.safe_load(p.stdout)


def jq(doc, program):
    p = subprocess.run(_jqprog.argv('jq', program), input=json.dumps(doc), capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError(p.stderr)
    return json.loads(p.stdout)


ANN = 'krateo.io/kind'


def ch(name, version='1.0.0', listed=False):
    c = {'name': name, 'version': version}
    if listed:
        c['annotations'] = {ANN: 'outcome'}
    return c


def reg(name, url, enabled=True, ok=True, result='OK'):
    """One record of the fetcher's `_registries.json`: the five facts and the address, nothing else."""
    return {'name': name, 'enabled': enabled, 'ok': ok, 'result': result, 'lastFetch': '2026-12-14T04:30:00Z', 'url': url}


def index(**charts):
    return json.dumps({'entries': {k: v for k, v in charts.items()}})


def main():
    fails = []

    def expect(ok, what):
        print(('ok   ' if ok else 'FAIL ') + what)
        if not ok:
            fails.append(what)

    out = render()
    prog = out['live'] + out['defs'] + ' withRegistries'
    doc = {
        'catalog': {'entries': {'builtin-chart': [ch('builtin-chart')], 'aws-rds': [ch('aws-rds', '2.0.0')]}},
        'registryIndex': {
            '_registries.json': json.dumps([
                reg('acme', 'https://charts.acme.example/helm/'),
                reg('other', 'https://other.example'),
                reg('parked', 'https://parked.example', enabled=False, ok=False, result='Disabled'),
                reg('fresh', 'https://fresh.example', ok=False, result=''),
                reg('flaky', 'https://flaky.example', ok=False, result='Unreachable'),
            ]),
            'acme.json': index(**{'aws-rds': [ch('aws-rds', '1.0.0', True)], 'redis-cache': [ch('redis-cache', '0.1.0', True), ch('redis-cache', '0.2.0', True)], 'plain': [ch('plain')]}),
            'other.json': index(**{'redis-cache': [ch('redis-cache', '9.9.9')], 'only-other': [ch('only-other')]}),
            'parked.json': index(**{'ghost': [ch('ghost')]}),
            'flaky.json': index(**{'stale-but-there': [ch('stale-but-there')]}),
        },
    }
    r = jq(doc, prog)
    e = r['catalog']['entries']
    want = {'builtin-chart', 'aws-rds', 'aws-rds~acme', 'redis-cache~acme', 'plain~acme', 'redis-cache~other', 'only-other~other', 'stale-but-there~flaky'}
    expect(set(e) == want, f'1. every enabled registry\'s charts are added under <chart>~<registry>: {sorted(set(e) ^ want)}')
    expect([v['version'] for v in e['redis-cache~acme']] == ['0.2.0', '0.1.0'] and all(v['registry'] == 'acme' and v['repoBase'] == 'https://charts.acme.example/helm' for v in e['redis-cache~acme']),
           '1. versions stamped with the registry and its address (no trailing slash), newest first')
    expect(e['aws-rds'] == [ch('aws-rds', '2.0.0')] and e['aws-rds~acme'][0]['registry'] == 'acme', '2. the catalog\'s own chart and the registry\'s chart of the same name are BOTH listed')
    expect(e['redis-cache~acme'][0]['version'] == '0.2.0' and e['redis-cache~other'][0]['version'] == '9.9.9', '2. a name two registries carry is listed once per registry')
    expect(not any(k.startswith('ghost') for k in e), '2. a disabled registry adds nothing')
    byname = {x['name']: x for x in r['registries']}
    expect(list(byname) == ['acme', 'other', 'parked', 'fresh', 'flaky'], '3. every registry reports, in order')
    expect(byname['acme'] == {'name': 'acme', 'enabled': True, 'ok': True, 'result': 'OK', 'lastFetch': '2026-12-14T04:30:00Z', 'generated': '', 'total': 3, 'listed': 2, 'added': 3, 'clashes': ['aws-rds']},
           f'4. acme: total 3, listed 2, added 3, one clash ({byname["acme"]})')
    expect(byname['other']['clashes'] == [] and byname['other']['added'] == 2 and byname['other']['listed'] == 0, '4. other: two charts, none clashing with the catalog')
    expect(byname['parked']['enabled'] is False and byname['parked']['added'] == 0 and byname['parked']['result'] == 'Disabled', '3. parked: reported, adds nothing')
    expect(byname['fresh']['total'] == 0 and byname['fresh']['ok'] is False, '3. fresh: never fetched, no charts, not ok')
    expect(byname['flaky']['ok'] is False and byname['flaky']['added'] == 1 and byname['flaky']['result'] == 'Unreachable',
           '3. flaky: the last fetch failed but left an index; its result says so')
    bare = {'catalog': {'entries': {'a': [ch('a')]}}}
    r2 = jq(bare, prog)
    expect(r2['catalog'] == bare['catalog'] and r2['registries'] == [], '5. no registry steps: the catalog is unchanged, registries is []')
    expect(r['registriesUnreadable'] is False and r2['registriesUnreadable'] is False, '5. readable (or not asked for): registriesUnreadable is false')
    r3 = jq({'catalog': bare['catalog'], 'registryIndexError': {'code': 403}}, prog)
    expect(r3['catalog'] == bare['catalog'] and r3['registries'] == [] and r3['registriesUnreadable'] is True,
           '5. an unreadable index leaves the catalog as it was and SAYS so, so a page can tell it from "no registries"')
    r4 = jq({'catalog': bare['catalog'], 'registryIndex': {'_registries.json': 'not json'}}, prog)
    expect(r4['catalog'] == bare['catalog'] and r4['registries'] == [], '5. a status key that is not JSON adds nothing')
    leak = json.dumps(r)
    expect('createdBy' not in leak and 'credentials' not in leak.lower() and 'created-by' not in leak, '7. nothing about credentials or who added a registry reaches the catalog')
    steps = yaml.safe_load(out['steps'])
    expect([s['name'] for s in steps] == ['registryIndex'] and not any('secret' in s['path'] or 'marketplaceregistries' in s['path'] for s in steps), '6. one step: the index ConfigMap; no Secret and no registry object is read')
    for sets, why in ((['marketplace.liveIndex=false'], 'liveIndex=false'), (['marketplace.source=external'], 'source=external'), (['marketplace.registries.enabled=false'], 'registries.enabled=false')):
        expect(not (render(sets)['steps'] or '').strip(), f'6. no steps with {why}')
    print(f'\n{len(fails)} failed')
    return len(fails)


if __name__ == '__main__':
    sys.exit(main())
