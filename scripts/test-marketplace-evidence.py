#!/usr/bin/env python3
"""The Marketplace entry says a blueprint's certification evidence with the SAME reader and the SAME eight widgets as the blueprint page.

One source (helm/portal/templates/_blueprint-evidence.tpl: blueprintEvidenceOf and the panel's widgets), copied into both charts. Checked here on the entry page:
  - a record whose digests are those of the entry shown: Approved here, three of three criteria met, whether or not the chart is installed;
  - CONTROL: a record pinned at ANOTHER digest than the entry's is not evidence for this version (validated "moved", approval "not"), never Met;
  - CONTROL: an entry that carries no digest matches nothing;
  - no record: every Approved-here criterion says no evidence; a record list the caller may not read: the panel is not drawn unless Krateo certified;
  - Krateo certified comes from the catalog entry alone;
  - the widgets of the panel are named <prefix>-evidence-* in BOTH charts, and the entry's panel reads marketplace-detail.
Usage: test-marketplace-evidence.py. Exit code = failed checks."""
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

DIG = 'sha256:' + 'a' * 64
def entry(digest=DIG, certified=None):
    e = {'name': 'shop', 'version': '1.3.0', 'description': 'd', 'urls': ['https://ex/shop-1.3.0.tgz'], 'annotations': {'krateo.io/kind': 'outcome'}}
    if digest is not None: e['digest'] = digest
    if certified: e['certified'] = 'true'
    return e
def rec(digest=DIG, by='ann', approver='bob'):
    return {'name': 'blueprint-record-shop', 'data': {'chart.digest': digest, 'chart.by': by, 'validated.digest': digest, 'validated.by': by, 'validated.at': '2026-12-05T10:00:00Z',
                                                    'approved.by': approver, 'approved.digest': digest}}
RO = {'shop.last-test': 'Passed;x', 'shop.tested-digest': DIG}
fails = []
def expect(what, got, want):
    if got != want: fails.append('%s: got %r, want %r' % (what, got, want))

def main():
    docs, err = L.render(os.path.join(HELM, 'marketplace-page'))
    if docs is None:
        print('FAIL helm template: %s' % err); return 1
    det = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'marketplace-detail'][0]['spec']['filter']
    def run(e=None, records=None, **extra):
        data = {'name': 'shop', 'catalog': {'entries': {'shop': [e or entry()]}}, 'operators': {'entries': {}}, 'compdefs': {'items': []}, 'rollout': RO}
        if records is not None: data['records'] = records
        data.update(extra)
        return jq(det, data)
    def grp(o): return o['evidence']['groups']
    # A MISSING TIME / AUTHOR never leaves a sentence with a hole ("Approved by bob, ."): the sentence without it, or no detail at all.
    def rows_of(o): return {r['titleKey']: r for r in grp(o)['approved']['rows']}
    notime = rec(); notime['data'].pop('validated.at')
    o = run(records=[notime])
    expect('validated with no time: no detail', (rows_of(o)['app.blueprints.detail.evidence-validated']['detailKey'], rows_of(o)['app.blueprints.detail.evidence-validated']['detail']), ('', ''))
    o = run(records=[rec()])
    expect('CONTROL validated with its author and time keeps its sentence', rows_of(o)['app.blueprints.detail.evidence-validated']['detailKey'], 'app.blueprints.detail.evidence-validated-met')
    expect('approved with the submitter known and no time: "Approved by X, submitted by Y."', rows_of(o)['app.blueprints.detail.evidence-second']['detailKey'], 'app.blueprints.detail.evidence-second-met')
    withat = rec(); withat['data']['approved.at'] = '2026-12-06T10:00:00Z'
    o = run(records=[withat])
    expect('CONTROL approved with a time says it', rows_of(o)['app.blueprints.detail.evidence-second']['detailKey'], 'app.blueprints.detail.evidence-second-approved')
    nosub = rec(); nosub['data'].pop('chart.by')
    o = run(records=[nosub])
    expect('approved with neither submitter nor time: no detail', (rows_of(o)['app.blueprints.detail.evidence-second']['detailKey'], rows_of(o)['app.blueprints.detail.evidence-second']['detail']), ('', ''))
    # AN APPROVAL THAT IS NOT THERE FOR THIS DIGEST IS NEVER SHOWN AS APPROVED: cleared, or only a rejection of ANOTHER digest beside it (the approved version stays approved).
    gone = rec(); gone['data'].pop('approved.by'); gone['data'].pop('approved.digest')
    o = run(records=[gone])
    expect('CONTROL an approval cleared from the record: not approved, the second-person criterion has no evidence', (o['approved'], rows_of(o)['app.blueprints.detail.evidence-second']['color']), (False, 'gray'))
    other = rec(); other['data'].update({'rejected.by': 'grace', 'rejected.at': '2026-12-23T09:12:00Z', 'rejected.version': '1.4.2', 'rejected.digest': 'sha256:' + 'd' * 64, 'rejected.reason': 'The ingress is open to the world.'})
    o = run(records=[other])
    expect('a rejection of ANOTHER digest does not undo the approval of this one', [r['color'] for r in grp(o)['approved']['rows']], ['green', 'green', 'green'])
    o = run(records=[rec()])
    a = grp(o)['approved']
    expect('Approved here: three of three met, not installed here', (a['head']['titleKey'], a['head']['params'], [r['color'] for r in a['rows']]),
           ('app.blueprints.detail.evidence-head-approved', {'met': 3, 'total': 3}, ['green', 'green', 'green']))
    o = run(records=[rec(digest='sha256:' + 'b' * 64)])
    expect('CONTROL a record pinned at another digest is not evidence for this version (the sandbox test, made at the entry\'s own digest, still is)', [(r['titleKey'], r['color']) for r in grp(o)['approved']['rows']],
           [('app.blueprints.detail.evidence-validated', 'red'), ('app.blueprints.detail.evidence-sandbox', 'green'), ('app.blueprints.detail.evidence-second', 'red')])
    # WHY it is not met says the truth: a test or an approval that exists but was made at ANOTHER digest is "made/approved at another digest", never "did not pass" / "not by a second person"
    o = run(e=entry(digest='sha256:' + 'c' * 64), records=[rec()])
    expect('CONTROL the same record read against ANOTHER entry digest: every row names the other digest as the reason',
           [(r['titleKey'], r['detailKey']) for r in grp(o)['approved']['rows']],
           [('app.blueprints.detail.evidence-validated', 'app.blueprints.detail.evidence-validated-moved'), ('app.blueprints.detail.evidence-sandbox', 'app.blueprints.detail.evidence-sandbox-moved'), ('app.blueprints.detail.evidence-second', 'app.blueprints.detail.evidence-second-moved')])
    o = run(records=[rec(approver='ann')], rollout={'shop.last-test': 'Failed;x', 'shop.tested-digest': DIG})
    expect('CONTROL a failed sandbox test and a self-approval keep their own reasons', [r['detailKey'] for r in grp(o)['approved']['rows']][1:],
           ['app.blueprints.detail.evidence-sandbox-not', 'app.blueprints.detail.evidence-second-not'])
    o = run(e=entry(digest=None), records=[rec()])
    expect('CONTROL an entry with no digest matches nothing', [r['color'] for r in grp(o)['approved']['rows']], ['red', 'red', 'red'])
    o = run(records=[])
    expect('no record: every criterion says no evidence', [r['color'] for r in grp(o)['approved']['rows']], ['gray', 'gray', 'gray'])
    o = run(records=[], recordsError=[{'code': 403}])
    expect('records refused (403): the panel says it could not be read, with the grid words; no row says missing', (o['evidence']['show'], grp(o)['approved']['head']['titleKey'], grp(o)['approved']['rows']), (True, 'app.marketplace.grid.approved-denied', []))
    o = run(e=entry(certified=True), records=[], recordsError=[{'code': 403}])
    expect('Krateo certified is the entry alone and still shows the panel', (o['evidence']['show'], grp(o)['krateo']['head']['titleKey']), (True, 'app.blueprints.detail.evidence-head-krateo'))
    names = lambda ds: sorted(d['metadata']['name'] for d in ds if d.get('kind') in ('Card', 'Paragraph', 'Listy') and '-evidence' in d['metadata']['name'])
    mk = names(docs)
    expect('the entry has the ten panel widgets (the tested group is the two new ones) under its own prefix', mk, sorted(['card-marketplace-detail-evidence'] + ['marketplace-detail-evidence-' + x for x in ('head-tested', 'tested', 'head-krateo', 'krateo', 'head-approved', 'approved', 'contract-head', 'contract', 'rule')]))
    bdocs, berr = L.render(os.path.join(HELM, 'blueprints-page'))
    expect('the blueprint page has the same ten under its prefix', names(bdocs or []), sorted(['card-blueprint-detail-evidence'] + ['blueprint-detail-evidence-' + x for x in ('head-tested', 'tested', 'head-krateo', 'krateo', 'head-approved', 'approved', 'contract-head', 'contract', 'rule')]))
    card = [d for d in docs if d['metadata']['name'] == 'card-marketplace-detail-evidence'][0]
    expect('the entry card reads marketplace-detail by the chart name', (card['spec']['apiRef']['name'], card['spec']['keyExtras']), ('marketplace-detail', ['name']))
    items_expr = [t['expression'] for t in card['spec']['widgetDataTemplate'] if t['forPath'] == 'items'][0]
    has_note = lambda o: 'marketplace-detail-cert-approved' in [i['resourceRefId'] for i in jq(items_expr[2:-1] if items_expr.startswith('${') else items_expr, o)]
    gone2 = rec(); gone2['data'].pop('approved.by'); gone2['data'].pop('approved.digest')
    expect('the approval sentence is drawn when it adds something (no record: after install; a record at another digest; an approval cleared)',
           (has_note(run(records=[])), has_note(run(records=[rec(digest='sha256:' + 'b' * 64)])), has_note(run(records=[gone2]))), (True, True, True))
    expect('CONTROL approved: the sentence is left out, the three criteria already say it', (run(records=[rec()])['certApprovedKey'], has_note(run(records=[rec()]))), ('app.marketplace.detail.cert-approved-yes', False))
    # The sentence for a record that is not approved here no longer sends the person to the blueprint page: this page has its own evidence list. The key is the new one in
    # every state that reaches it: a record with no approval, an approval at another digest, and a rollout the caller may not read (the list then says "Not shown to you").
    other = rec(digest=DIG); other['data']['approved.digest'] = 'sha256:' + 'c' * 64
    hidden = run(records=[gone2], rollout={}, rolloutError=[{'code': 403}])
    expect('no approval / approval of another digest / rollout not readable: the new key, never the old one that names the blueprint page',
           (run(records=[gone2])['certApprovedKey'], run(records=[other])['certApprovedKey'], hidden['certApprovedKey']), ('app.marketplace.detail.cert-approved-incomplete',) * 3)
    expect('rollout not readable and no approval: the head says what is known (not approved yet) with no count, the second-person row says so, and the sentence stays', (grp(hidden)['approved']['head'], rows_of(hidden)['app.blueprints.detail.evidence-second']['detailKey'], has_note(hidden)), ({'titleKey': 'app.blueprints.detail.evidence-head-approved-not-known', 'params': {}, 'color': 'gray'}, 'app.blueprints.detail.evidence-second-none', True))
    appr_h = run(records=[rec()], rollout={}, rolloutError=[{'code': 403}])
    expect('CONTROL approved at this digest and the rollout not readable: Approved here, the sentence left out (the badge, the head and the sentence agree)', (appr_h['approved'], grp(appr_h)['approved']['head']['titleKey'], appr_h['certApprovedKey'], has_note(appr_h)), (True, 'app.blueprints.detail.evidence-head-approved', 'app.marketplace.detail.cert-approved-yes', False))
    expect('CONTROL the old key is not emitted by any of them', [k for k in (run(records=[gone2])['certApprovedKey'], run(records=[other])['certApprovedKey'], hidden['certApprovedKey']) if k == 'app.marketplace.detail.cert-approved-no'], [])
    # A version REJECTED at this digest: the second-person row says Not met with the date (no name, no reason); the sentence below the list is left out (nothing is missing, somebody said no).
    rjd = rec(); [rjd['data'].pop(k) for k in ('approved.by', 'approved.digest')]
    rjd['data'].update({'rejected.by': 'cy', 'rejected.at': '2026-12-07T09:00:00Z', 'rejected.version': '1.3.0', 'rejected.digest': DIG, 'rejected.reason': 'secret reason text'})
    orj = run(records=[rjd])
    sr = rows_of(orj)['app.blueprints.detail.evidence-second']
    expect('rejected at this digest, a caller without the right (no answer): the row says that, when and why, never who', (sr['label'], sr['detailKey'], sr['detailParams'], 'cy' in json.dumps(orj)),
           ('Not met', 'app.blueprints.detail.evidence-second-rejected-why', {'date': '{date:2026-12-07T09:00:00Z}', 'reason': 'secret reason text'}, False))
    for lbl, may in (('a refused stage', {'allowed': False, 'evaluated': False}), ('not an object', 'x')):
        expect('the same with ' + lbl, rows_of(run(records=[rjd], mayDecide=may))['app.blueprints.detail.evidence-second']['detailParams'].get('reason'), 'secret reason text')
    oap = run(records=[rjd], mayDecide={'allowed': True, 'evaluated': True})
    sa = rows_of(oap)['app.blueprints.detail.evidence-second']
    expect('rejected at this digest, a caller who may patch the records: the row as it was (the date, no reason)', (sa['label'], sa['detailKey'], sa['detailParams'], 'secret' in json.dumps(sa)),
           ('Not met', 'app.blueprints.detail.evidence-second-rejected', {'date': '{date:2026-12-07T09:00:00Z}'}, False))
    expect('rejected at this digest: no sentence (nothing is missing, somebody said no; the row above says when)', (orj['evidence']['rejected'], has_note(orj)), (True, False))
    expect('CONTROL not approved and not rejected: the sentence is drawn', (run(records=[gone2])['evidence']['rejected'], has_note(run(records=[gone2]))), (False, True))
    expect('CONTROL rollout not readable and not approved: the sentence is drawn', (hidden['evidence']['rejected'], has_note(hidden)), (False, True))
    rjd['data']['rejected.digest'] = 'sha256:' + 'd' * 64
    expect('CONTROL rejected at another digest: no rejection row', rows_of(run(records=[rjd]))['app.blueprints.detail.evidence-second']['detailKey'], 'app.blueprints.detail.evidence-second-none')
    expect('CONTROL rejected at another digest: the sentence is drawn', has_note(run(records=[rjd])), True)
    ps = [d for d in docs if d.get('kind') == 'Paragraph' and d['metadata']['name'] == 'marketplace-detail-cert-approved'][0]
    expect('the sentence is in the small secondary style of the rule line under it', (ps['spec']['widgetData'].get('type'), ps['spec']['widgetData'].get('size')), ('secondary', 'small'))
    refs = [r['id'] for r in card['spec']['resourcesRefs']['items']]
    expect('the card draws the sentence about approval before install (the one the earlier one-row card carried), and its widget exists', ('marketplace-detail-cert-approved' in refs, [d['metadata']['name'] for d in docs if d.get('kind') == 'Paragraph' and d['metadata']['name'] == 'marketplace-detail-cert-approved']), (True, ['marketplace-detail-cert-approved']))
    bcard = [d for d in bdocs if d['metadata']['name'] == 'card-blueprint-detail-evidence'][0]
    expect('CONTROL the blueprint page does not draw it', 'marketplace-detail-cert-approved' in [r['id'] for r in bcard['spec']['resourcesRefs']['items']], False)
    ok = not fails
    print('[%s] marketplace entry: certification evidence from the one reader, judged against the digest shown' % ('PASS' if ok else 'FAIL'))
    for f in fails: print('        ' + f)
    return len(fails)

if __name__ == '__main__':
    sys.exit(main())
