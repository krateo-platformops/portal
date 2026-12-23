#!/usr/bin/env python3
"""/blueprints: the "Has a blueprint contract" filter and each blueprint's stage (S10), over the charts' OWN jq.

WHAT IT PINS, because each is a way the page could mislead:
  - A blueprint carries a contract when its CompositionDefinition has `krateo.io/blueprint-contract: "true"` (v2) OR the legacy
    `krateo.io/cmp-service` label with any value (v1), during the migration window. The v2 label with another value is not one.
  - ?contract=1 is a second filter, INDEPENDENT of the origin chips: it narrows the cards, the origin counts follow it, the chip
    itself counts the cards that would show under the origin chosen, and every route keeps the other filters (origin, q, projects)
    and the contract flag. Toggling it off drops it from the route. The Ask Agentiko link keeps it and says so.
  - The stage of a blueprint comes from the onboarding records and `blueprint-rollout`: a record and no rollout entry is Stage 1,
    selected is Stage 2 with the tenant count, all is Stage 3, no record is "Not onboarded". A caller who cannot read the records
    gets NO stage, never "Not onboarded" for everything. The stage replaces the origin tag only on the contract-filtered view.
  - Every widget of the page declares the `contract` extra (snowplow does not cache a widget that receives one it does not).
Usage: test-blueprints-contract.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import subprocess
import sys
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
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy], capture_output=True, text=True)
        if proc.returncode != 0:
            raise SystemExit(f'helm template {chart} failed: {proc.stderr.strip()[:400]}')
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(proc.stdout) if d}


def jq(program, data):
    p = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    return json.loads(p.stdout)


portal = render('portal')
page = render('blueprints-page')
RA = portal[('RESTAction', 'blueprints-cards')]
STAGES = {s['name']: s for s in RA['spec']['api']}
FINAL = RA['spec']['filter']


def cd(name, labels=None, ns='krateo-system'):
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': name, 'namespace': ns, 'labels': labels or {}}, 'spec': {'chart': {'version': '1.0.0', 'url': f'oci://example/{name}'}},
            'status': {'kind': name.title(), 'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}, {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]}}


def cards(*cds):
    return jq(STAGES['compdefs']['filter'], {'compdefs': {'items': list(cds)}})


def answer(cds, extras=None, records='UNSET', rollout=None, catalog=None):
    d = dict(extras or {})
    if catalog is not None:
        d['catalog'] = jq(STAGES['catalog']['filter'], {'catalog': {'data': {'blueprints-index.json': json.dumps({'entries': catalog})}}})
    d['compdefs'] = cards(*cds)
    if records != 'UNSET':
        d['records'] = jq(STAGES['records']['filter'], {'records': records})
    if rollout is not None:
        d['rollout'] = jq(STAGES['rollout']['filter'], {'rollout': {'data': rollout}})
    return jq(FINAL, d)


V2 = {'krateo.io/blueprint-contract': 'true'}
V1 = {'krateo.io/cmp-service': 'true'}
V1NAMED = {'krateo.io/cmp-service': 'blueprint-b'}
CDS = [cd('blueprint-a'), cd('blueprint-b', V2), cd('blueprint-c', V1), cd('blueprint-d', V1NAMED), cd('blueprint-e', {'krateo.io/blueprint-contract': 'false'}),
       cd('blueprint-f', {'krateo.io/composition-kind': 'Installer', **V2})]


def main():
    # --- which blueprints carry a contract
    out = answer(CDS)
    by = {c['metadata']['name']: c['contract'] for c in out['cards']}
    check('v2 label "true", the legacy label with any value, in either place', by,
          {'blueprint-a': False, 'blueprint-b': True, 'blueprint-c': True, 'blueprint-d': True, 'blueprint-e': False, 'blueprint-f': True})
    check('no filter: every blueprint is shown', len(out['cards']), 6)

    # --- the filter
    out = answer(CDS, {'contract': '1'})
    check('?contract=1 narrows the cards', sorted(c['metadata']['name'] for c in out['cards']), ['blueprint-b', 'blueprint-c', 'blueprint-d', 'blueprint-f'])
    check('?contract=true is the same', len(answer(CDS, {'contract': 'true'})['cards']), 4)
    check('any other value is no filter', len(answer(CDS, {'contract': 'yes'})['cards']), 6)
    check('the chip says what it would show and that it is on', (out['contractChip']['count'], out['contractChip']['active'], out['contractActive']), (4, True, True))
    off = answer(CDS)
    check('the chip off: the count, and a route that turns it on', (off['contractChip']['count'], off['contractChip']['active'], off['contractChip']['route']), (4, False, '/blueprints?contract=1'))
    check('on: the chip route turns it off', out['contractChip']['route'], '/blueprints')

    # --- independent of the origin chips, and the routes keep everything
    both = answer(CDS, {'contract': '1', 'origin': 'platform', 'q': 'blue', 'projects': 'krateo-system'})
    check('contract and origin together', [c['metadata']['name'] for c in both['cards']], ['blueprint-f'])
    check('the chip counts the cards under the chosen origin', both['contractChip']['count'], 1)
    check('its route keeps origin, q and projects', both['contractChip']['route'], '/blueprints?origin=platform&q=blue&projects=krateo-system')
    rts = {o['label']: o['route'] for o in out['origins']}
    check('the origin chips keep the contract flag', rts, {'Any': '/blueprints?contract=1', 'Krateo platform': '/blueprints?origin=platform&contract=1', 'Added by your team': '/blueprints?origin=added&contract=1'})
    check('the origin counts follow the contract filter', {o['label']: o['count'] for o in out['origins']}, {'Any': 4, 'Krateo platform': 1, 'Added by your team': 3})
    check('without the filter the origin counts are the whole set', {o['label']: o['count'] for o in answer(CDS)['origins']}, {'Any': 6, 'Krateo platform': 1, 'Added by your team': 5})
    ask = urllib.parse.urlparse(out['askHref'])
    q = urllib.parse.parse_qs(ask.query)
    check('Ask Agentiko keeps the contract filter and says it', (q.get('contract'), 'has a blueprint contract' in q['ask'][0]), (['1'], True))

    # --- the stage
    ro = {'blueprint-b.stage': 'selected', 'blueprint-b.tenants': 'owner-a,owner-b', 'blueprint-c.stage': 'all', 'blueprint-d.stage': 'selected', 'blueprint-d.tenants': 'owner-a'}
    recs = {'items': [{'metadata': {'name': f'blueprint-record-{n}'}} for n in ('blueprint-b', 'blueprint-c', 'blueprint-d', 'blueprint-f')] + [{'metadata': {'name': 'unrelated'}}]}
    st = {c['metadata']['name']: c['stage'] for c in answer(CDS, records=recs, rollout=ro)['cards']}
    check('stage per blueprint', st, {'blueprint-a': 'Not onboarded', 'blueprint-b': 'Stage 2 · 2 tenants', 'blueprint-c': 'Stage 3 · All tenants', 'blueprint-d': 'Stage 2 · 1 tenant',
                                       'blueprint-e': 'Not onboarded', 'blueprint-f': 'Stage 1 · Admins only'})
    st = {c['metadata']['name']: c['stage'] for c in answer(CDS, records=recs)['cards']}
    check('no rollout ConfigMap yet (a 404): onboarded blueprints are Stage 1', st['blueprint-b'], 'Stage 1 · Admins only')
    check('a caller who cannot read the records gets no stage, not "Not onboarded"', {c['stage'] for c in answer(CDS, rollout=ro)['cards']}, {''})
    check('the records stage keeps going past a refusal', (STAGES['records'].get('continueOnError'), STAGES['rollout'].get('continueOnError')), (True, True))
    check('the records are read in the configured namespace', STAGES['records']['path'], '/api/v1/namespaces/krateo-blueprint-records/configmaps')
    check('the rollout ConfigMap is acmp\'s', STAGES['rollout']['path'], '/api/v1/namespaces/krateo-system/configmaps/blueprint-rollout')

    # --- the tile (BP-2): the tag is the certification, and the stage is the footer's second part; a caller who cannot read the records gets neither
    grid = page[('Listy', 'blueprints-grid')]
    expr = next(t['expression'] for t in grid['spec']['widgetDataTemplate'] if t['forPath'] == 'dataSource').strip()[2:-1]
    staged = answer(CDS, {'contract': '1'}, records=recs, rollout=ro)
    rows = {r['name']: r for r in jq(expr, staged)}
    check('filtered: the certification is the tag and the stage is in the footer', (rows['blueprint-b']['tag'], rows['blueprint-b']['detail'].endswith('Stage 2 · 2 tenants'), rows['blueprint-f']['detail'].endswith('Stage 1 · Admins only')),
          ('Community', True, True))
    plain = {r['name']: r['tag'] for r in jq(expr, answer(CDS, records=recs, rollout=ro))}
    check('not filtered: a platform blueprint carries no certification (no data for it)', plain['blueprint-f'], '')
    unknown = {r['name']: (r['tag'], r['detail']) for r in jq(expr, answer(CDS, {'contract': '1'}, rollout=ro))}
    check('filtered but the records unreadable: no certification and no stage', unknown['blueprint-b'][0] == '' and ' · ' not in unknown['blueprint-b'][1], True)

    # --- Krateo certified and "creates" from the catalog (BP-2): certified:"true" on the entry, krateo.io/creates lines; absent means not certified / unknown
    def with_repo(name, repo):
        c = cd(name); c['spec']['chart']['repo'] = repo; return c
    CAT = {'blueprint-b': [{'version': '1.0.0', 'certified': 'true', 'annotations': {'krateo.io/creates': '1 sql.cnrm.cloud.google.com/SQLInstance\n9 iam.cnrm.cloud.google.com/IAMPolicyMember'}}, {'version': '0.9.0'}],
           'blueprint-c': [{'version': '1.0.0', 'certified': 'false'}], 'blueprint-d': [{'version': '2.0.0', 'certified': 'true'}]}
    cds = [with_repo('blueprint-b', 'blueprint-b'), with_repo('blueprint-c', 'blueprint-c'), with_repo('blueprint-d', 'blueprint-d'), cd('blueprint-x')]
    got = {c['metadata']['name']: c for c in answer(cds, catalog=CAT)['cards']}
    check('certified only when the entry of the INSTALLED version says "true"; absent or other is not', {n: c['cert'] for n, c in got.items()}, {'blueprint-b': 'certified', 'blueprint-c': '', 'blueprint-d': '', 'blueprint-x': ''})
    check('creates: the first kind and how many more, from the chart annotation', (got['blueprint-b']['createsFirst'], got['blueprint-b']['createsMore']), ('SQLInstance', 1))
    check('creates absent: unknown, never "nothing"', (got['blueprint-c']['createsFirst'], got['blueprint-c']['createsMore']), ('', 0))
    cc = answer(cds, catalog=CAT)['certChips']
    check('the chips offer Krateo certified with its count, for a caller who cannot read the records too', [(c['label'], c['count']) for c in cc], [('All', 4), ('Krateo certified', 1), ('Approved here', 0), ('Community', 0)])
    check('the filter keeps the certified', [c['metadata']['name'] for c in answer(cds, {'cert': 'certified'}, catalog=CAT)['cards']], ['blueprint-b'])
    check('no catalog and no records: no chips', answer(cds)['certChips'], [])

    # --- certification: Approved here needs all three criteria on the record and the rollout ConfigMap
    D = 'sha256:aaa'
    good = {'chart.digest': D, 'validated.digest': D, 'chart.by': 'ann', 'approved.by': 'bob', 'approved.digest': D}
    def rec(name, data):
        return {'metadata': {'name': f'blueprint-record-{name}'}, 'data': data}
    ros = {'blueprint-b.last-test': 'Passed;x', 'blueprint-b.tested-digest': D}
    def certs(items, rollout):
        return {c['metadata']['name']: c['cert'] for c in answer(CDS, records={'items': items}, rollout=rollout)['cards']}
    check('all three criteria met: Approved here (a platform blueprint has none)', certs([rec('blueprint-b', good)], ros)['blueprint-b'], 'approved')
    check('not sandbox-tested at the digest: Community', certs([rec('blueprint-b', good)], {'blueprint-b.last-test': 'Passed;x', 'blueprint-b.tested-digest': 'sha256:other'})['blueprint-b'], 'community')
    check('approved by the submitter: Community', certs([rec('blueprint-b', dict(good, **{'approved.by': 'ann'}))], ros)['blueprint-b'], 'community')
    check('validated at another digest: Community', certs([rec('blueprint-b', dict(good, **{'validated.digest': 'sha256:x'}))], ros)['blueprint-b'], 'community')
    check('no record: Community; records unreadable: no badge', (certs([], ros)['blueprint-b'], {c['cert'] for c in answer(CDS, rollout=ros)['cards']}), ('community', {''}))
    cc = answer(CDS, records={'items': [rec('blueprint-b', good)]}, rollout=ros)
    check('the certification chips count the cards the other filters show', [(c['label'], c['count'], c['active']) for c in cc['certChips']], [('All', 6, True), ('Krateo certified', 0, False), ('Approved here', 1, False), ('Community', 4, False)])
    check('the filter keeps only that level, and its chip is on, its route off', (sorted(c['metadata']['name'] for c in answer(CDS, {'cert': 'approved'}, records={'items': [rec('blueprint-b', good)]}, rollout=ros)['cards']),
          [c['route'] for c in answer(CDS, {'cert': 'approved'}, records={'items': [rec('blueprint-b', good)]}, rollout=ros)['certChips']][0]), (['blueprint-b'], '/blueprints'))
    check('no chips for a caller who cannot read the records', answer(CDS)['certChips'], [])
    check('the not-onboarded count is the added blueprints with no record', answer(CDS, records={'items': [rec('blueprint-b', good)]})['notOnboarded'], 4)

    # --- every widget of the page declares the extra
    for kind, name in (('Listy', 'blueprints-grid'), ('Listy', 'blueprints-category-chips'), ('Button', 'blueprints-ask-agentiko')):
        check(f'{kind} {name} declares contract', 'contract' in page[(kind, name)]['spec']['keyExtras'], True)
    def dsrc(name):
        w = page[('Listy', name)]
        return next(t['expression'] for t in w['spec']['widgetDataTemplate'] if t['forPath'] == 'dataSource').strip()[2:-1]
    check('the groups: certification, Source, Optional (the contract chip alone)', ([c['label'] for c in jq(dsrc('blueprints-source-chips'), out)], [c['label'] for c in jq(dsrc('blueprints-contract-chip'), out)]),
          (['Any', 'Krateo platform', 'Added by your team'], ['Follows the platform contract']))
    check('the certification group is empty for a caller who cannot read the records', jq(dsrc('blueprints-category-chips'), out), [])

    for f in failures:
        print('FAIL', f)
    print(f'test-blueprints-contract: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
