#!/usr/bin/env python3
"""/blueprints/onboard: the contract PROOF, over the chart's OWN jq. A blueprint that opted in to contract v2 (record `contract.version: "v2"`) is tested by the sandbox with the contract; the platform
records the result in the rollout ConfigMap key `<bp>.tested-contract` (absent: never tested with the contract; "": the latest stamped run failed; "v2": proven for `<bp>.tested-digest`).

WHAT IT PINS, because each is a way the page could say the contract is proven when it is not, or hand out an Approve the guard (rule 18) refuses:
  - "Proven" is `tested-contract` v2 AND `tested-digest` equal to the digest asked about. v2 next to another digest is not proven; an absent key is "never tested"; an empty key is "the last contract test failed".
  - Sandbox card: C1 (a pass that proved the contract), C8 (a pass that did not: key absent, or for another digest; Run again is primary), C2 (a contract failure: the raw reason verbatim and the platform's sentence
    verbatim, labelled), C3 (all eleven reasons; a reason the platform has no sentence for shows the raw reason only). A blueprint that has not opted in shows no Contract row and nothing changes for it.
  - Approve gate: for an opted-in record, a pass alone does not open Approve (C5), a failed contract test says so with its reason (C5b), and a proven pass opens it (C4). Not-opted-in records are unchanged.
    The guard's refusal is shown from its `blueprint-rollout:` prefix on.
  - Opting in AFTER Approve blocks nothing (C6, C7): the approval stays, the Contract row says what is true, and "Re-run test" is the sandbox Run on the same approved digest (one create of the request, no approved.* anywhere).
WHAT THIS CANNOT TEST: the platform's write-back and transitions, the guard, the apiserver, snowplow, and how the frontend draws a tag or a disabled button.
Usage: test-blueprint-contract-proof.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


A = load('approve_t', 'test-blueprint-approve.py')
B = load('sandbox_t', 'test-blueprint-sandbox.py')
C = load('contract_t', 'test-blueprint-contract.py')
DOCS, NAME, D1, D2, jq, tpl, expr = A.DOCS, A.NAME, A.D1, A.D2, A.jq, A.tpl, A.expr
failures = []
RUN, FIN, UID = B.RUN, B.FINISHED, B.UID
OPT = {'contract.version': 'v2'}
SAYS = {'parse': 'blueprintContract.yaml must be present and be one YAML mapping.', 'version-v2': 'The contract version must be v2.',
        'sections-missing': 'Every contract section must be present: version, blueprint, identity, roleMapping, capabilities, sso, usage, health, tagging, ticketing.',
        'rolemapping': 'roleMapping needs at least one entry; each maps a nativeRole to a predefined role or a declared capability.',
        'capabilities': 'capabilities needs at least one entry; aggregateTo may name only the predefined roles.',
        'ticketing-queue': 'ticketing.routing.queue is required, so no ticket lands unrouted.',
        'usage-metrics': 'usage.metrics needs at least one metric, each with a unique lowercase name, a unit and a kind (gauge, counter or capacity).',
        'health-https': 'A health endpoint must use https://.', 'descriptor-missing': 'The chart ships no contract descriptor.', 'descriptor-count': 'The chart ships more than one contract descriptor.',
        'unknown': "The contract was refused for a reason the platform could not classify. A platform operator can read the reason in the test run's log."}
PROVEN, NEVER, FAILED = 'v2 proven · for this digest', 'v2 declared, not proven · Never tested with the contract.', 'v2 not proven · The last contract test failed.'
TOAST = f'blueprint-rollout: {NAME}: this blueprint has opted in to the blueprint contract (contract.version v2) and the sandbox test did not prove it for this digest (tested-contract v2 is required).'


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def ro(last='Passed', tc=None, td=D1, reason=None, run=RUN):
    d = {f'{NAME}.last-test': f'{last};{run};{FIN}' + (f';{reason}' if reason is not None else ''), f'{NAME}.tested-digest': td}
    if tc is not None:
        d[f'{NAME}.tested-contract'] = tc
    return d


def sb(rollout, opted=True, **kw):
    rec = A.rec(extra=OPT if opted else None)
    return B.sstate(req=B.request(), jb=B.job(), rollout=rollout, record=rec, **kw)['sandbox']


def ap(rollout, opted=True, approved=None, **kw):
    return A.state(record=A.rec(extra=OPT if opted else None, approved=approved), rollout=rollout, **kw)['approval']


def main():
    # --- C1, C8, C2, C3: the sandbox card
    p = sb(ro(tc='v2'))
    check('C1: a pass with tested-contract v2 for this digest: the alert and the Contract row', (p['alert'], p['facts']['items'][-1]), (
        {'type': 'success', 'text': 'openstack-vm 1.4.2 passed its sandbox test, and the test proved contract v2 for this digest.'}, {'label': 'Contract', 'value': PROVEN}))
    check('C1: Run again is the default button and Continue to Approve is primary', (p['run']['primary'], p['contractUnproven']), (False, False))
    for label, rollout in (('key absent', ro()), ('v2 for ANOTHER digest', ro(tc='v2', td=D2)), ('an empty key next to a pass', ro(tc=''))):
        q = sb(rollout)
        check(f'C8 ({label}): the pass says the contract is not proven, with the Contract row', (q['alert'], q['facts']['items'][-1]['value'] if q['facts']['items'][-1]['label'] == 'Contract' else None),
              ({'type': 'warning', 'text': 'openstack-vm 1.4.2 passed its sandbox test. Contract v2 not proven by the last test; run the test again.'}, NEVER))
        check(f'C8 ({label}): Run again is primary, Continue to Approve is not', (q['run']['label'], q['run']['primary'], q['contractUnproven']), ('Run again', True, True))
    check('C8: Continue to Approve is the default button there, the primary one otherwise', (tpl(DOCS[('Button', 'blueprint-onboard-continue-approve')], {'sandbox': sb(ro())}, 'type'), tpl(DOCS[('Button', 'blueprint-onboard-continue-approve')], {'sandbox': p}, 'type')), ('default', 'primary'))
    n = sb(ro(), opted=False)
    check('not opted in: a pass is the plain pass, no Contract row, nothing unproven', (n['alert']['text'], [i['label'] for i in n['facts']['items']], n['contractUnproven'], n['run']['primary']),
          ('openstack-vm 1.4.2 passed its sandbox test. The sandbox namespace was deleted when the result was written.', ['Result', 'Run', 'Finished at', 'Tested digest'], False, False))
    check('not opted in, a stale tested-contract key changes nothing', [i['label'] for i in sb(ro(tc='v2'), opted=False)['facts']['items']], ['Result', 'Run', 'Finished at', 'Tested digest'])
    f = sb(ro('Failed', tc='', reason='install:contract:usage-metrics'))
    check('C2: the raw reason verbatim, the platform sentence verbatim and labelled, the Contract row', (f['reason'], f['gloss'], f['facts']['items'][-1]),
          ('install:contract:usage-metrics', "Platform's explanation: " + SAYS['usage-metrics'], {'label': 'Contract', 'value': 'Not proven · the last contract test failed (tested-contract is empty)'}))
    for k, v in SAYS.items():
        check(f'C3: install:contract:{k}: the platform sentence, verbatim', sb(ro('Failed', tc='', reason=f'install:contract:{k}'))['gloss'], "Platform's explanation: " + v)
    u = sb(ro('Failed', tc='', reason='install:contract:brand-new-rule'))
    check('a contract id the platform has no sentence for: the raw reason only', (u['reason'], u['gloss']), ('install:contract:brand-new-rule', ''))
    check('the explanation sits under the failed alert, then the facts', [i['resourceRefId'] for i in tpl(DOCS[('Card', 'blueprint-onboard-sandbox')], {'sandbox': f}, 'items')], ['blueprint-sandbox-failed', 'blueprint-sandbox-gloss', 'blueprint-sandbox-facts'])

    # --- C4, C5, C5b: the Approve gate
    a4 = ap(ro(tc='v2'))
    gate = DOCS[('Alert', 'blueprint-approve-gate')]
    st = lambda **kw: A.state(record=A.rec(extra=OPT), **kw)  # noqa: E731
    check('C4: opted in, passed, proven for this digest: Approve is available, and the alert says it proved contract v2', (a4['can'], a4['gate']['state'], tpl(gate, st(rollout=ro(tc='v2')), 'description')),
          (True, 'open', 'Approve is available. The last sandbox test passed on this digest and proved contract v2.'))
    check('C4: the facts say v2 proven for this digest', a4['contract'], PROVEN)
    a5 = ap(ro())
    check('C5: opted in, a plain pass: Approve is NOT available', (a5['can'], a5['gate']['state']), (False, 'contractNever'))
    check('C5: the alert, the line under Approve, Go to Sandbox test is primary, the facts row', (tpl(gate, st(rollout=ro()), 'description'), a5['gate']['beside'], a5['gate']['primary'], a5['contract']),
          ('Approve is not available. This blueprint has opted in to contract v2 and has never been tested with the contract. The last sandbox test passed without it. Run the sandbox test again.', 'The contract is not proven for this digest.', True, NEVER))
    check('C5: an install-only pass is the same', ap(ro('Passed (install-only)'))['gate']['state'], 'contractNever')
    check('v2 next to ANOTHER digest is not proven: the older-digest message applies first', (ap(ro(tc='v2', td=D2))['gate']['state'], ap(ro(tc='v2', td=D2))['can']), ('older', False))
    a5b = ap(ro('Failed', tc='', reason='install:contract:usage-metrics'))
    check('C5b: opted in, the last contract test failed: Approve is NOT available, and the gate says so', (a5b['can'], a5b['gate']['state'], a5b['gate']['beside'], a5b['gate']['primary']), (False, 'contractFailed', 'The last test did not pass.', True))
    check('C5b: the sentence, the reason as recorded, the platform explanation', ((a5b['contractFail'] or {}).get('text'), (a5b['contractFail'] or {}).get('reason'), (a5b['contractFail'] or {}).get('explain')),
          ('Approve is not available. This blueprint has opted in to contract v2 and the last contract test failed. Fix the contract in a new version, then run the sandbox test again.', 'install:contract:usage-metrics', "Platform's explanation: " + SAYS['usage-metrics']))
    check('C5b: the facts say v2 not proven, and the last test Failed at the time, on the digest', (a5b['contract'], a5b['test']), (FAILED, f'Failed at {{moment:{FIN}}}, on sha256:7f3c…7f3c'))
    card = DOCS[('Card', 'blueprint-onboard-approve')]
    ids = lambda s: [i['resourceRefId'] for i in tpl(card, {'approval': s}, 'items')]  # noqa: E731
    check('C5b: the card shows the failure alert and the explanation instead of the gate alert', [i for i in ids(a5b) if i in ('blueprint-approve-gate', 'blueprint-approve-contract-failed', 'blueprint-approve-explain')], ['blueprint-approve-contract-failed', 'blueprint-approve-explain'])
    check('C5: the card shows the gate alert and Go to Sandbox test', [i for i in ids(a5) if i in ('blueprint-approve-gate', 'blueprint-approve-contract-failed', 'blueprint-approve-go-sandbox', 'blueprint-approve-disabled')], ['blueprint-approve-gate', 'blueprint-approve-disabled', 'blueprint-approve-go-sandbox'])
    check('C5b with a reason the platform has no sentence for: the raw reason only (no explanation widget)', (ids(ap(ro('Failed', tc='', reason='install:contract:brand-new-rule'))).count('blueprint-approve-explain'), (ap(ro('Failed', tc='', reason='install:contract:brand-new-rule'))['contractFail'] or {}).get('reason')), (0, 'install:contract:brand-new-rule'))
    ex = ap(ro('Failed', reason='install:helm-failed'))
    check('opted in, Failed with the key absent (no contract test): the plain "no passing test" case', (ex['gate']['state'], ex['contractFail']), ('none', None))
    # not opted in: unchanged
    check('not opted in: a plain pass opens Approve, whatever the key says (absent, empty or v2)', [ap(ro(tc=tc), opted=False)['can'] for tc in (None, '', 'v2')], [True, True, True])
    check('not opted in: the alert is the one it was', tpl(gate, A.state(rollout=ro()), 'description'), 'Approve is available. The last sandbox test passed on the digest you are approving.')
    check('not opted in, Failed: unchanged (no passing test)', (ap(ro('Failed', tc='', reason='x'), opted=False)['gate']['state'], ap(ro('Failed', tc='', reason='x'), opted=False)['contractFail']), ('none', None))
    # the guard's refusals are shown from the prefix
    form = DOCS[('Form', 'blueprint-approve-form')]
    refuse = lambda m: jq(expr(form['spec']['widgetData']['actions']['rest'][0]['errorMessage']), {'response': {'message': m}})  # noqa: E731
    wrap = 'admission webhook "vpol.validate.kyverno.svc-fail" denied the request: Policy krateo-blueprint-record failed: '
    platform = f'blueprint-rollout: {NAME}: last-test, tested-digest and tested-contract are written by the platform only.'
    check('the contract refusal is shown from its prefix, verbatim, never a 400', (refuse(wrap + TOAST), refuse(wrap + platform)), (TOAST, platform))

    # --- C6, C7: opting in after Approve blocks nothing
    ok = {'approved.by': 'grace', 'approved.at': '2026-12-05T10:02:00Z', 'approved.version': '1.4.2', 'approved.digest': D1, 'approved.metering': 'host'}
    c6 = ap(ro(tc=None), approved=ok, username='lin', groups=())
    check('C6: approved, opted in afterwards, never tested with the contract: still approved, the way on to Expose is there', (c6['view'], c6['approved'], c6['proof']), ('approved', True, 'never'))
    check('C6: the info says nothing changes and a re-test needs no new approval', (c6['contractInfo'] or {}).get('text'), 'openstack-vm 1.4.2 is approved. Opting in to contract v2 changes nothing about that. A re-test on the same digest can prove the contract; it needs no new approval.')
    check('C6: the Contract row says declared, not proven', c6['contract'], NEVER)
    acard = DOCS[('Card', 'blueprint-onboard-approved')]
    aid = lambda s: [i['resourceRefId'] for i in tpl(acard, {'approval': s}, 'items')]  # noqa: E731
    check('C6: the approved card: the sentence, the info, the summary, Re-run test, the way on', aid(c6), ['blueprint-approve-done', 'blueprint-approve-contract-info', 'blueprint-approve-summary', 'blueprint-contract-rerun-box', 'blueprint-approve-continue-expose'])
    c7 = ap(ro('Failed', tc='', reason='install:contract:usage-metrics'), approved=ok)
    check('C7: a failed re-test: still approved, the Contract row says not proven, the reason and the sentence', (c7['view'], c7['contract'], (c7['contractFail'] or {}).get('text'), (c7['contractFail'] or {}).get('reason'), (c7['contractFail'] or {}).get('explain')),
          ('approved', FAILED, 'openstack-vm 1.4.2 is still approved. The re-test failed on the contract; this does not change the approval or what tenants can use.', 'install:contract:usage-metrics', "Platform's explanation: " + SAYS['usage-metrics']))
    check('C7: the last sandbox test row is Failed, at the time, on the digest', c7['test'], f'Failed at {{moment:{FIN}}}, on sha256:7f3c…7f3c')
    check('C7: the card has the failure alert, the explanation, the summary and Re-run test', aid(c7), ['blueprint-approve-done', 'blueprint-approve-contract-failed', 'blueprint-approve-explain', 'blueprint-approve-summary', 'blueprint-contract-rerun-box', 'blueprint-approve-continue-expose'])
    c4 = ap(ro(tc='v2'), approved=ok)
    check('an approved blueprint whose contract is proven (or that has not opted in) shows no contract alert and no Re-run test', (aid(c4), aid(ap(ro(), opted=False, approved=ok))), ([i for i in aid(c4) if 'contract' not in i], [i for i in aid(ap(ro(), opted=False, approved=ok))]))
    check('  (exactly the plain approved card)', (aid(c4), aid(ap(ro(), opted=False, approved=ok))), (['blueprint-approve-done', 'blueprint-approve-summary', 'blueprint-approve-continue-expose'],) * 2)
    summ = DOCS[('Descriptions', 'blueprint-approve-summary')]
    check('the approved summary carries the Contract and Last sandbox test rows', [(i['label'], i['value']) for i in tpl(summ, {'approval': c6}, 'items')][-2:], [('Contract', NEVER), ('Last sandbox test', 'Passed on sha256:7f3c…7f3c at {moment:2026-12-09T14:47:00Z}')])

    # --- Re-run test: the sandbox Run on the approved digest
    rr = DOCS[('Button', 'blueprint-contract-rerun')]
    s6 = C.cstate('v2', approved=ok, rollout={})
    body = tpl(rr, s6, 'actions.rest[0].payload')
    check('Re-run test creates the request: one data key, no label, no annotation, nothing of approved.*', (body['kind'], body['metadata'], body['data'], sorted(body)),
          ('ConfigMap', {'name': f'run-{NAME}', 'namespace': 'krateo-sandbox'}, {'blueprint': NAME}, ['apiVersion', 'data', 'kind', 'metadata']))
    ref = rr['spec']['resourcesRefsTemplate'][0]
    check('it is a POST of a ConfigMap into the sandbox namespace, named run-<blueprint>', (ref['template']['verb'], ref['template']['resource'], ref['template']['namespace'], jq(expr(ref['template']['name']), s6)), ('POST', 'configmaps', 'krateo-sandbox', f'run-{NAME}'))
    offered = lambda s: jq(expr(ref['iterator']), s)  # noqa: E731
    check('it is offered to an approver with a username, and never to anyone else', (len(offered(s6)), offered(C.cstate('v2', groups=('developers',), username=C.DEV)), offered(C.cstate('v2', username=''))), (1, [], []))
    check('after it the page shows the run on step 3', jq(expr(tpl(rr, s6, 'actions.rest[0].onSuccessNavigateTo')), {'response': {'metadata': {'uid': UID}}}), f'/blueprints/onboard?name={NAME}&step=sandbox&run={RUN}')
    box = DOCS[('Flex', 'blueprint-contract-rerun-box')]
    bid = lambda s: [i['resourceRefId'] for i in tpl(box, s, 'items')]  # noqa: E731
    check('a viewer who is not an approver sees it disabled with the reason, never hidden', (bid(s6), bid(C.cstate('v2', groups=('developers',), username=C.DEV))), (['blueprint-contract-rerun'], ['blueprint-contract-rerun-off', 'blueprint-contract-note']))
    check('the refusal of a re-run is the toast, from its prefix', jq(expr(rr['spec']['widgetData']['actions']['rest'][0]['errorMessage']), {'response': {'reason': 'AlreadyExists', 'message': 'x'}}), 'A run is already requested for this blueprint.')

    # --- the Register card row follows the proof
    pin = DOCS[('Descriptions', 'blueprint-onboard-pin')]
    row = lambda rollout, opted=True: [i['value'] for i in tpl(pin, C.cstate('v2' if opted else None, rollout=rollout), 'items') if i['label'] == 'Contract']  # noqa: E731
    check('R3: opted in and never tested: declared, not proven yet', row({}), ['v2 · contract.version: "v2" · Declared, not proven yet: the sandbox test proves it.'])
    check('opted in and proven: the plain row (the proof is shown on steps 3 and 4)', row(ro(tc='v2')), ['v2 · contract.version: "v2"'])
    check('R4: not opted in: unchanged', row({}, opted=False), ['Not opted in · no contract.version key on the record'])

    for fl in failures:
        print('FAIL', fl)
    print(f'test-blueprint-contract-proof: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
