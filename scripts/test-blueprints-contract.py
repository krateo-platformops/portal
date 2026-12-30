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


def render(chart, sets=()):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(REPO, 'helm', chart), copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy] + [a for x in sets for a in ('--set', x)], capture_output=True, text=True)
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
# With tenancy.tenantsBy=label the chart carries the two platform steps (platformCrds, platformNs); the filter reads their errors only then.
RA_LABEL = render('portal', ['tenancy.tenantsBy=label'])[('RESTAction', 'blueprints-cards')]
FINAL_LABEL = RA_LABEL['spec']['filter']


def cd(name, labels=None, ns='krateo-system'):
    return {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
            'metadata': {'name': name, 'namespace': ns, 'labels': labels or {}}, 'spec': {'chart': {'version': '1.0.0', 'url': f'oci://example/{name}'}},
            'status': {'kind': name.title(), 'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'}, {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]}}


def cards(*cds):
    return jq(STAGES['compdefs']['filter'], {'compdefs': {'items': list(cds)}})


def answer(cds, extras=None, records='UNSET', rollout=None, catalog=None, rolloutError=None, final=None, **more):
    d = dict(extras or {})
    d.update(more)
    if rolloutError is not None:
        d['rolloutError'] = rolloutError
    if catalog is not None:
        d['catalog'] = jq(STAGES['catalog']['filter'], {'catalog': {'data': {'blueprints-index.json': json.dumps({'entries': catalog})}}})
    d['compdefs'] = cards(*cds)
    if records != 'UNSET':
        d['records'] = jq(STAGES['records']['filter'], {'records': records})
    if rollout is not None:
        d['rollout'] = jq(STAGES['rollout']['filter'], {'rollout': {'data': rollout}})
    return jq(final or FINAL, d)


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
    # A ROLLOUT THAT COULD NOT BE READ IS NOT "NO ENTRY": every onboarded blueprint would read Stage 1 · Admins only. The card says the stage is not readable
    # (an onboarded one; a blueprint with no record is Not onboarded whatever the rollout says) and draws no certification badge.
    refused_ro = {'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}
    for label, err in (('refused', {'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}), ('failed', [{'code': 500, 'reason': 'InternalError', 'message': 'boom'}])):
        got = answer(CDS, records=recs, rolloutError=err)
        by = {c['metadata']['name']: (c['stage'], c['stageKey'], c['cert']) for c in got['cards']}
        check(f'the rollout read {label}: onboarded blueprints say the stage is not readable, the others stay Not onboarded, no badge',
              (by['blueprint-b'], by['blueprint-a']), (('Stage not readable', 'app.blueprints.stage.unread-line', ''), ('Not onboarded', 'app.blueprints.stage.none-line', '')))
    # THE LIST SAYS IT ONCE: a failed rollout read is a flag and a cause for the page-level sentence, a 404 (not served) is not.
    check('the rollout read refused / failed / not served / fine: the flag and the cause the sentence reads', [(lambda g: (g['rolloutUnread'], g['rolloutCause']))(answer(CDS, records=recs, **kw)) for kw in ({'rolloutError': refused_ro}, {'rolloutError': [{'code': 500, 'reason': 'InternalError', 'message': 'boom'}]}, {'rolloutError': {'code': 404, 'reason': 'NotFound', 'message': 'x'}}, {'rollout': ro})],
          [(True, 'denied'), (True, 'unexpected'), (False, ''), (False, '')])
    # NO TWO STATEMENTS CONTRADICT: with the rollout unread the cards carry no badge and say "Stage not readable", so the chips may not print "Approved here 0" / "Community 0" (a count of what was not read). Read: all four chips (control).
    chips_read = [c['labelKey'] for c in answer(CDS, records=recs, rollout=ro)['certChips']]
    chips_unread = [c['labelKey'] for c in answer(CDS, records=recs, rolloutError=refused_ro)['certChips']]
    check('certification chips: read = All, Krateo certified, Approved here, Community (control); rollout unread = only the two that do not depend on it', (chips_read, chips_unread), (['app.blueprints.cert.all', 'app.blueprints.cert.certified', 'app.blueprints.cert.approved', 'app.blueprints.cert.community'], ['app.blueprints.cert.all', 'app.blueprints.cert.certified']))
    check('the rollout is not served (404) and the records read: Stage 1, as before', {c['metadata']['name']: c['stage'] for c in answer(CDS, records=recs, rolloutError={'code': 404, 'reason': 'NotFound', 'message': 'x'})['cards']}['blueprint-b'], 'Stage 1 · Admins only')
    # ~platform with the platform's namespaces unread would silently narrow the view: it says so (readError), only when ~platform is asked for.
    refused = {'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}
    check('~platform and the platform namespaces could not be read (platform steps rendered): the cards say the list may be partial', (answer(CDS, extras={'projects': '~platform'}, platformNsError=refused, final=FINAL_LABEL)['readError'] != '', answer(CDS, extras={'projects': '~platform'}, platformCrdsError=refused, final=FINAL_LABEL)['readError'] != ''), (True, True))
    check('the platform namespaces unread, ~platform not asked for, and ~platform read fine: no error', (answer(CDS, platformNsError=refused, final=FINAL_LABEL)['readError'], answer(CDS, extras={'projects': '~platform'}, final=FINAL_LABEL)['readError']), ('', ''))
    # THE REFERENCE AND THE STEP COME TOGETHER: with the default values the platform steps are not rendered, so the filter must not read their errors either (a name in the address, `?platformNsError=...`, is a request value and must change nothing).
    check('default values: no platform step, and the filter names neither error', ([n for n in ('platformCrds', 'platformNs') if n in STAGES], [n for n in ('platformCrdsError', 'platformNsError') if n in FINAL]), ([], []))
    check('platform values: both steps and both references', ([n for n in ('platformCrds', 'platformNs') if n in {x['name'] for x in RA_LABEL['spec']['api']}], [n for n in ('platformCrdsError', 'platformNsError') if n in FINAL_LABEL]), (['platformCrds', 'platformNs'], ['platformCrdsError', 'platformNsError']))
    check('control: an extra of that name in the address changes nothing (default values)', (answer(CDS, extras={'projects': '~platform', 'platformNsError': refused})['readError'], answer(CDS, extras={'projects': '~platform', 'platformCrdsError': refused})['readError']), ('', ''))
    check('a caller who cannot read the records gets no stage, not "Not onboarded"', {c['stage'] for c in answer(CDS, rollout=ro)['cards']}, {''})
    check('the records stage keeps going past a refusal', (STAGES['records'].get('continueOnError'), STAGES['rollout'].get('continueOnError')), (True, True))
    check('the records are read in the configured namespace', STAGES['records']['path'], '/api/v1/namespaces/krateo-blueprint-records/configmaps')
    check('the rollout ConfigMap is the rollout chart\'s', STAGES['rollout']['path'], '/api/v1/namespaces/krateo-system/configmaps/blueprint-rollout')

    # --- the tile (BP-2): the tag is the certification, and the stage is the footer's second part; a caller who cannot read the records gets neither
    grid = page[('Listy', 'blueprints-grid')]
    expr = next(t['expression'] for t in grid['spec']['widgetDataTemplate'] if t['forPath'] == 'dataSource').strip()[2:-1]
    staged = answer(CDS, {'contract': '1'}, records=recs, rollout=ro)
    rows = {r['name']: r for r in jq(expr, staged)}
    check('filtered: the certification is the tag and the stage is in the footer', (rows['blueprint-b']['extraTag'], rows['blueprint-b']['detail'].endswith('Stage 2 · 2 tenants'), rows['blueprint-f']['detail'].endswith('Stage 1 · Admins only')),
          ('Community', True, True))
    plain = {r['name']: r['tag'] for r in jq(expr, answer(CDS, records=recs, rollout=ro))}
    check('not filtered: a platform blueprint carries no certification (no data for it)', plain['blueprint-f'], '')
    unknown = {r['name']: (r['tag'], r['detail']) for r in jq(expr, answer(CDS, {'contract': '1'}, rollout=ro))}
    check('filtered but the records unreadable: no certification and no stage', unknown['blueprint-b'][0] == '' and ' · ' not in unknown['blueprint-b'][1], True)

    # --- A1: a platform blueprint that is also certified says both (the tier's own pill beside the certification), and a search with no match says so
    tier_rows = {r['name']: r for r in jq(expr, {'cards': [
        {'metadata': {'name': 'p-cert', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'tier': 'platform', 'cert': 'certified'},
        {'metadata': {'name': 'p-plain', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'tier': 'platform', 'cert': ''},
        {'metadata': {'name': 'b-cert', 'namespace': 'n'}, 'version': '1', 'readyState': 'ready', 'tier': 'blueprint', 'cert': 'certified'}]})}
    check('a certified platform blueprint carries the Platform pill beside Krateo certified', (tier_rows['p-cert']['extraTag'], tier_rows['p-cert']['tag'], tier_rows['p-cert']['tagKey']),
          ('Krateo certified', 'platform', 'app.blueprints.origin.platform'))
    check('CONTROL: a platform blueprint with no certification has the tier as its tag and no second pill; an ordinary certified one has no tier pill',
          (tier_rows['p-plain']['tag'], tier_rows['p-plain']['extraTag'], tier_rows['b-cert']['tag']), ('platform', '', ''))
    et = page[('Listy', 'blueprints-grid')]['spec']['widgetData']['itemTemplate']['extraTag']
    check('the pill reads its words and key from the row', (et['text'], et['textKeyField']), ('{extraTag}', 'extraTagKey'))
    res = page[('Flex', 'blueprints-results')]
    res_items = lambda d: [i['resourceRefId'] for i in jq(next(t['expression'] for t in res['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip()[2:-1], d)]
    check('no card and a search typed: the sentence and the way back, not an empty grid', res_items({'cards': [], 'searched': 'zzz'}), ['blueprints-search-empty', 'blueprints-search-clear'])
    check('CONTROL: cards, or no search, keep the grid', (res_items({'cards': [{}], 'searched': 'zzz'}), res_items({'cards': [], 'searched': ''}), res_items({'cards': []})), (['blueprints-grid'],) * 3)
    check('every id the results flex mounts is declared', all(i in [r['id'] for r in res['spec']['resourcesRefs']['items']] for i in res_items({'cards': [], 'searched': 'z'}) + res_items({'cards': []})), True)
    got = answer(CDS, {'q': '  zzz  ', 'origin': 'platform', 'projects': 'a,b'})
    check('the answer carries the search as typed (trimmed) and the address without it, the other filters kept', (got['searched'], got['searchClearHref']), ('zzz', '/blueprints?origin=platform&projects=a%2Cb'))
    check('CONTROL: no search, no address change', (answer(CDS)['searched'], answer(CDS)['searchClearHref']), ('', '/blueprints'))
    sres = page[('Result', 'blueprints-search-empty')]
    check('the sentence is the Search page\u0027s, with the term', (sres['spec']['widgetData']['titleKey'], jq(next(t['expression'] for t in sres['spec']['widgetDataTemplate'] if t['forPath'] == 'titleParams').strip()[2:-1], {'searched': 'zzz'})),
          ('app.blueprints.search.empty-title', {'term': 'zzz'}))

    # --- Krateo certified and "creates" from the catalog (BP-2): certified:"true" on the entry, krateo.io/creates lines; absent means not certified / unknown
    def with_repo(name, repo):
        c = cd(name); c['spec']['chart'].update(repo=repo, url='https://charts.example/repo'); return c
    CAT = {'blueprint-b': [{'version': '1.0.0', 'description': 'A managed PostgreSQL instance with a database.', 'certified': 'true', 'annotations': {'krateo.io/creates': '1 sql.cnrm.cloud.google.com/SQLInstance\n9 iam.cnrm.cloud.google.com/IAMPolicyMember'}}, {'version': '0.9.0'}],
           'blueprint-c': [{'version': '1.0.0', 'certified': 'false'}], 'blueprint-d': [{'version': '2.0.0', 'certified': 'true'}]}
    cds = [with_repo('blueprint-b', 'blueprint-b'), with_repo('blueprint-c', 'blueprint-c'), with_repo('blueprint-d', 'blueprint-d'), cd('blueprint-x')]
    got = {c['metadata']['name']: c for c in answer(cds, catalog=CAT)['cards']}
    check('certified only when the entry of the INSTALLED version says "true"; absent or other is not', {n: c['cert'] for n, c in got.items()}, {'blueprint-b': 'certified', 'blueprint-c': '', 'blueprint-d': '', 'blueprint-x': ''})
    check('creates: the first kind and how many more, from the chart annotation', (got['blueprint-b']['createsFirst'], got['blueprint-b']['createsMore']), ('SQLInstance', 1))
    check('the tile sentence is the catalog entry\'s own description; an entry without one has none (CONTROL, nothing is invented)', (got['blueprint-b']['catalogDescription'], got['blueprint-c']['catalogDescription'], got['blueprint-x']['catalogDescription']), ('A managed PostgreSQL instance with a database.', '', ''))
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
    # A chart from an https repository: the record pins chart.archiveDigest (sha256:<hex>), the catalog index carries the bare hex
    HEX, OLD = '2cc393885dacd8c4217de71dcb33b73f0a2bc7ca05d6c989af92e0cfc61327a7', '8f4652ac81954540520b6cd0d66d9a296f936f638027e8866ccd1f222cf2e362'
    REPO = [with_repo('blueprint-b', 'blueprint-b')]
    def https(digest='sha256:' + HEX, tested=None, catalog='UNSET', cert=None, **over):
        data = {k: v for k, v in dict({'chart.archiveDigest': digest, 'validated.digest': digest, 'chart.by': 'ann', 'approved.by': 'bob', 'approved.digest': digest}, **over).items() if v is not None}
        cat = {'blueprint-b': [{'version': '1.0.0', 'digest': HEX}, {'version': '0.9.0', 'digest': OLD}]} if catalog == 'UNSET' else catalog
        return answer(REPO, {'cert': cert} if cert else None, records={'items': [rec('blueprint-b', data)]}, catalog=cat,
                      rollout={'blueprint-b.last-test': 'Passed;x', 'blueprint-b.tested-digest': digest if tested is None else tested})
    one = lambda o: o['cards'][0]['cert']
    check('https chart, approved at the installed version\'s digest, in either spelling: Approved here', (one(https()), one(https(HEX)), one(https('sha256:' + HEX.upper()))), ('approved',) * 3)
    check('https chart: its chip counts it and the filter keeps it', ([c['count'] for c in https()['certChips'] if c['label'] == 'Approved here'], len(https(cert='approved')['cards']), len(https(cert='community')['cards'])), ([1], 1, 0))
    check('https chart, a newer version submitted: the installed one stays Approved here', one(https(tested='sha256:' + OLD, **{'chart.archiveDigest': 'sha256:' + OLD, 'chart.by': 'cy', 'validated.digest': 'sha256:' + OLD})), 'approved')
    check('https chart, delisted or the catalog unread: the digest the record pins is the one compared', (one(https(catalog={})), one(https(catalog=None))), ('approved', 'approved'))
    check('CONTROL https chart, approved at another version\'s digest: Community', one(https('sha256:' + OLD)), 'community')
    check('CONTROL https chart, approved by the submitter: Community', one(https(**{'approved.by': 'ann'})), 'community')
    check('CONTROL https chart, submitted, validated and tested but not approved: Community', one(https(**{'approved.by': None, 'approved.digest': None})), 'community')
    # THE TILE AND THE BLUEPRINT PAGE say the same: every combination of what decides, one blueprint each, against approvedHere of the page's own reader
    import importlib.util, itertools
    spec = importlib.util.spec_from_file_location('tad', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'test-approved-digest.py'))
    tad = importlib.util.module_from_spec(spec); spec.loader.exec_module(tad)
    A, B = 'sha256:' + HEX, 'sha256:' + OLD
    combos = list(itertools.product((('chart.digest', 'oci'), ('chart.digest', 'pinned'), ('chart.archiveDigest', 'https')), (HEX, ''), ('', '1.0.0', '0.9.0'), (A, B), (A, B), ('ann', 'bob'), (('Passed;x', A), ('Failed;x', A), ('Passed;x', B), ('', ''))))
    cds_, recs_, ro_, cat_, page_ = [], [], {}, {}, []
    for i, ((key, how), ed, av, vd, ad, ab, (lt, td)) in enumerate(combos):
        n = 'combo-%03d' % i
        d = {key: A, 'chart.by': 'ann', 'validated.digest': vd, 'approved.by': ab, 'approved.digest': ad, 'approved.at': '2026-12-29T09:49:38Z', **({'approved.version': av, 'chart.version': av} if av else {})}
        c = with_repo(n, n) if how == 'https' else cd(n)
        if how == 'pinned': c['spec']['chart']['digest'] = A
        cds_.append(c); recs_.append(rec(n, d)); cat_[n] = [{'version': '1.0.0', 'digest': ed}]
        if lt: ro_.update({n + '.last-test': lt, n + '.tested-digest': td})
        page_.append({'name': n, 'chart': c['spec']['chart'], 'entry': {'digest': ed if how == 'https' else 'c' * 64}, 'data': {'record': {'kind': 'ConfigMap', 'data': d}, 'rollout': {k: v for k, v in ro_.items() if k.startswith(n + '.')}}})
    says = tad.jq('def errCause: if . == null then "" else tostring end;' + tad.define('blueprints-page', '_blueprint-evidence.tpl', 'portal.blueprintEvidenceDefs')
                  + tad.define('blueprints-page', '_approved.tpl', 'portal.installedDigestDefs')
                  + ' [ .[] | . as $c | installedDigest($c.chart; $c.entry.digest; "1.0.0"; $c.data.record.data) as $w | $c.data | blueprintEvidenceOf($c.name; ($c.entry + { digest: $w }); $w) | .approvedHere ]', page_)
    tiles = {c['metadata']['name']: c['cert'] == 'approved' for c in answer(cds_, records={'items': recs_}, catalog=cat_, rollout=ro_)['cards']}
    check('%d combinations: the tile says what the blueprint page says' % len(combos), [(combos[i], says[i]) for i in range(len(combos)) if tiles['combo-%03d' % i] != says[i]], [])
    check('CONTROL the combinations hold both answers', (len(combos), len(tiles), any(says), all(says)), (576, 576, True, False))
    # An OCI chart is approved at the digest of its OCI manifest, which is not the archive digest the catalog lists
    def oci(chart=None, read='', **over):
        d = {k: v for k, v in dict({'chart.digest': A, 'chart.version': '1.0.0', 'validated.digest': A, 'chart.by': 'ann', 'approved.by': 'bob', 'approved.digest': A, 'approved.version': '1.0.0'}, **over).items() if v is not None}
        c = cd('blueprint-b'); c['spec']['chart'].update(chart or {})
        if read: c['status']['chartImages'] = {'chartDigest': read, 'images': [], 'renderedWith': 'defaults'}
        return one(answer([c], records={'items': [rec('blueprint-b', d)]}, catalog={'blueprint-b': [{'version': '1.0.0', 'digest': 'c' * 64}]}, rollout={'blueprint-b.last-test': 'Passed;x', 'blueprint-b.tested-digest': A}))
    newer = {'chart.digest': B, 'chart.version': '1.1.0', 'validated.digest': B, 'chart.by': 'cy'}
    check('OCI chart: approved for the installed version, pinned or not, by digest or by address', (oci(), oci({'digest': A}), oci({'url': 'oci://example/blueprint-b@' + A})), ('approved',) * 3)
    check('OCI chart: a newer version submitted, the installed one stays approved, pinned or not', (oci(**newer), oci({'digest': A}, **newer)), ('approved', 'approved'))
    check('OCI chart: the digest that was read decides before the version (a moved tag is not the approved chart), and a pin before both',
          (oci(read=A), oci(read=A, **newer), oci(read=B), oci(read=B, **newer), oci({'digest': A}, read=B)), ('approved', 'approved', 'community', 'community', 'approved'))
    check('CONTROL OCI chart: another digest pinned, or the approval is for another version: Community',
          (oci({'digest': B}), oci({'url': 'oci://example/blueprint-b@' + B}), oci(**{'approved.version': '0.9.0', 'chart.version': '0.9.0'}), oci(**{'approved.version': '0.9.0', 'chart.version': '1.1.0'})), ('community',) * 4)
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
