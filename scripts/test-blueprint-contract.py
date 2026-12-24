#!/usr/bin/env python3
"""/blueprints/onboard, the contract v2 opt-in, over the chart's OWN jq. The opt-in is ONE field of the blueprint's record, `contract.version: "v2"`; absent means not opted in.

WHAT IT PINS, because each is a way the page could opt a blueprint in that did not ask, fail to switch one off, or touch what it must not:
  - Register: the box is off by default; off, the key is ABSENT from the record (not empty, not "v1"); on, it is exactly "v2"; nothing else of the record changes.
  - The Contract row on the registered card and on the Approve facts says "v2" or "Not opted in", never blank.
  - Opt in is a merge PATCH of the record that sets the one key. It writes a shared record, so it confirms like every shared write: the platform's standard confirmation with a short text, never `confirmAgentOnly` (a person's own preferences only).
  - Switch off asks first, in the dialog's own words, and REMOVES the key: a JSON merge PATCH (RFC 7386) with null, which deletes the key; the test applies the patch and proves the key is gone, not null.
  - The value stays editable AFTER Approve with no re-approval: the request carries no approved.* key, and the control is offered on an approved record.
  - A viewer who is not an approver sees the control disabled with the reason, never hidden.
  - A refusal (rule 26: `blueprint-rollout: <name>: contract.version must be v2, or absent for a blueprint that has not opted in.`) is shown from its prefix on, never as a 400.
  - The page sets no label and touches no CompositionDefinition: no label, annotation or other kind anywhere in what it sends.
WHAT THIS CANNOT TEST: the apiserver, the record guard (blueprint-rollout >= 0.2.100), snowplow, and how the frontend draws a checkbox, a link button or the confirmation dialog.
Usage: test-blueprint-contract.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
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
O = load('onboard_t', 'test-blueprint-onboard.py')
DOCS, RA, STAGES, NAME, D1, jq, tpl, expr = A.DOCS, A.RA, A.STAGES, A.NAME, A.D1, A.jq, A.tpl, A.expr
failures = []
ADMIN = 'platform-admin@acme.example'
DEV = 'app-developer@acme.example'
URL = 'oci://ghcr.io/acme/charts/' + NAME
ROW_V2 = 'Opted in to v2 · not proven yet, the sandbox test proves it'
ROW_NOT = 'Not opted in'
HELP = ("Contract v2 means the blueprint declares what the platform needs to run it (identity, roles, usage, health, ticketing) in one descriptor. The descriptor comes from the chart's own "
        "blueprintContract values and is published by the platform when the blueprint is registered, so you write nothing extra.")
NOT_ALLOWED = f'Only approvers can change this. You are signed in as {DEV}.'
RULE26 = f'blueprint-rollout: {NAME}: contract.version must be v2, or absent for a blueprint that has not opted in.'


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def merge_patch(target, patch):
    """RFC 7386, as the apiserver applies a JSON merge patch: null deletes a key."""
    if not isinstance(patch, dict):
        return patch
    out = copy.deepcopy(target) if isinstance(target, dict) else {}
    for k, v in patch.items():
        if v is None:
            out.pop(k, None)
        else:
            out[k] = merge_patch(out.get(k), v)
    return out


def cstate(contract=None, approved=None, groups=('admins',), settings='DEFAULT', username=ADMIN, step='', rollout=None):
    extra = {'contract.version': contract} if contract is not None else None
    d = {'name': NAME, 'step': step, 'username': username, 'groups': list(groups), 'record': A.rec(extra=extra, approved=approved)}
    d['approverSettings'] = A.CMAP({'approverGroups': '["admins"]'} if settings == 'DEFAULT' else settings) if settings is not None else None
    if d['approverSettings'] is None:
        del d['approverSettings']
        d['approverSettingsError'] = [{'code': 403, 'message': 'forbidden'}]
    if rollout is not None:
        d['rollout'] = A.CMAP(rollout)
    return jq(RA['spec']['filter'], d)


def main():
    # --- R1, R2: Register
    rg = DOCS[('Form', 'blueprint-register-form')]
    rs = O.state({'url': O.URL, 'version': '0.3.1'}, resolve=O.OK, username=ADMIN)
    off, on = O.built_register(rg, rs, False), O.built_register(rg, rs, True)
    check('R1: the box off writes NO contract key (absent, not empty, not "v1")', [k for k in off['data'] if 'contract' in k], [])
    check('R2: the box on writes contract.version: "v2" exactly', on['data'].get('contract.version'), 'v2')
    nostamp = lambda d: {k: v for k, v in d.items() if k not in ('registered.at', 'chart.at')}  # noqa: E731  (the stamps are the click's second: compare without them)
    check('R2: and nothing else of the record changes', nostamp({k: v for k, v in on['data'].items() if k != 'contract.version'}), nostamp(off['data']))
    check('the box unticked in the form (false) is the same as absent', nostamp(O.built_register(rg, rs, None)['data']) == nostamp(off['data']), True)
    check('the record carries no label, annotation or owner: only name and namespace', (sorted(on['metadata']), sorted(on)), (['name', 'namespace'], ['apiVersion', 'data', 'kind', 'metadata']))
    wd = rg['spec']['widgetData']
    check('R1: one checkbox, off by default, titled as drawn', (wd['stringSchema'], wd['initialValues']), ('{"type":"object","properties":{"contractV2":{"type":"boolean","title":"Opt in to blueprint contract v2","titleKey":"app.blueprint-onboarding.register-fields.contract-v2-title"}}}', {'contractV2': False}))
    check('R1, R2: the help sentence, as drawn', wd['fieldHelp'], [{'name': 'contractV2', 'text': HELP, 'textKey': 'app.blueprint-onboarding.register.contract-help'}])

    # --- R3, R4: the Contract row
    pin = DOCS[('Descriptions', 'blueprint-onboard-pin')]
    row = lambda s: [(i['label'], i['value']) for i in tpl(pin, s, 'items') if i['label'] == 'Contract']  # noqa: E731
    check('R3: opted in: the row says v2', row(cstate('v2')), [('Contract', ROW_V2)])
    check('R4: absent: the row says Not opted in, never blank', row(cstate()), [('Contract', ROW_NOT)])
    check('a value that is not v2 is shown as recorded, not as opted in', row(cstate('v1')), [('Contract', 'Not opted in · the record says "v1"')])
    check('the Contract row closes the pin list (who registered and when is the rail step)', [i['label'] for i in tpl(pin, cstate('v2'), 'items')], ['Chart', 'Version', 'Digest', 'Contract'])
    facts = DOCS[('Descriptions', 'blueprint-approve-facts')]
    arow = lambda s: [i['value'] for i in tpl(facts, s, 'items') if i['label'] == 'Contract']  # noqa: E731
    check('the Approve facts show the Contract row too', (arow(A.state(record=A.rec(extra={'contract.version': 'v2'}))), arow(A.state())), (['v2 declared, not proven · Never tested with the contract.'], [ROW_NOT]))

    # --- opt in: ONE click, one key
    optin = DOCS[('Button', 'blueprint-contract-optin')]
    act = optin['spec']['widgetData']['actions']['rest'][0]
    s4 = cstate()
    body = tpl(optin, s4, 'actions.rest[0].payload')
    check('R4: opt in sets the one key, to "v2", and nothing else', body, {'data': {'contract.version': 'v2'}})
    check('R4: it is a merge PATCH of the record, and it CONFIRMS (standard write confirmation; never confirmAgentOnly)', (act['headers'], 'confirmAgentOnly' in act, 'confirmation' in act), (['Content-Type: application/merge-patch+json'], False, True))
    check('R4: the confirmation names the blueprint', (tpl(optin, s4, 'actions.rest[0].confirmation.title'), tpl(optin, s4, 'actions.rest[0].confirmation.message'), act['confirmation']['okLabel']),
          (f'Opt {NAME} in to contract v2?', f'This adds contract.version v2 to the record of {NAME}. The sandbox test then has to prove the contract for the digest before Approve is available.', 'Opt in'))
    ref = optin['spec']['resourcesRefsTemplate'][0]
    check('it patches the record of this blueprint, in the records namespace', (ref['template']['verb'], ref['template']['resource'], ref['template']['namespace'], jq(expr(ref['template']['name']), s4)),
          ('PATCH', 'configmaps', A.RECORDS, f'blueprint-record-{NAME}'))
    check('applied: the key is "v2" and the rest of the record is as it was', merge_patch(A.rec()['data'], body['data']) == {**A.rec()['data'], 'contract.version': 'v2'}, True)

    # --- switch off: asks first, REMOVES the key
    offb = DOCS[('Button', 'blueprint-contract-off')]
    oact = offb['spec']['widgetData']['actions']['rest'][0]
    s3 = cstate('v2')
    obody = tpl(offb, s3, 'actions.rest[0].payload')
    check('R3: switch off sends null for the one key (a merge patch delete), and nothing else', obody, {'data': {'contract.version': None}})
    check('it is a JSON merge patch (RFC 7386), the only content type that deletes by null', oact['headers'], ['Content-Type: application/merge-patch+json'])
    applied = merge_patch(A.rec(extra={'contract.version': 'v2'})['data'], obody['data'])
    check('applied: the key is GONE (not null, not empty) and every other key is untouched', ('contract.version' in applied, applied == A.rec()['data']), (False, True))
    check('R5: only switching off asks, in the drawn words', (oact.get('confirmation', {}).get('title'), oact.get('confirmation', {}).get('message') and tpl(offb, s3, 'actions.rest[0].confirmation.message'), oact.get('confirmation', {}).get('okLabel'), 'confirmAgentOnly' in oact),
          ('Switch off contract v2?', f'This removes contract.version from the record of {NAME}. The blueprint is then no longer opted in, and the platform stops treating it as a v2 blueprint. You can opt in again later.', 'Switch off', False))

    # --- editable after Approve, no re-approval
    ok = {'approved.by': 'grace', 'approved.at': '2026-12-05T10:02:00Z', 'approved.version': '1.4.2', 'approved.digest': D1, 'approved.metering': 'host'}
    sa = cstate('v2', approved=ok)
    box = DOCS[('Flex', 'blueprint-contract-box')]
    ids = lambda s: [i['resourceRefId'] for i in tpl(box, s, 'items')]  # noqa: E731
    check('on an approved blueprint the control is offered, enabled', (sa['contract']['can'], ids(sa)), (True, ['blueprint-contract-off']))
    check('opted out, approved: Opt in is offered, and the request carries no approved.* key', (ids(cstate(approved=ok)), [k for k in tpl(optin, cstate(approved=ok), 'actions.rest[0].payload')['data'] if k.startswith('approved')], [k for k in obody['data'] if k.startswith('approved')]),
          (['blueprint-contract-optin', 'blueprint-contract-requires'], [], []))
    req = DOCS[('Paragraph', 'blueprint-contract-requires')]['spec']['widgetData']
    check('91: the opt-in says in words what it requires, keyed; the disabled one keeps it out (its note is the reason)', (req['textKey'], 'sandbox test' in req['text'] and 'Approve' in req['text'], ids(cstate(groups=('developers',), username=DEV))), ('app.blueprint-onboarding.contract.opt-in-requires', True, ['blueprint-contract-disabled', 'blueprint-contract-note']))
    check('91: the label is words, never the internal term alone', (optin['spec']['widgetData']['label'], optin['spec']['widgetData']['labelKey']), ('Opt in to the platform contract (v2)', 'app.blueprint-onboarding.contract.opt-in-words'))
    check('opted out: Opt in; opted in: Switch off', (ids(cstate()), ids(cstate('v2'))), (['blueprint-contract-optin', 'blueprint-contract-requires'], ['blueprint-contract-off']))

    # --- R6: not an approver
    dev = dict(groups=('developers',), username=DEV)
    sd = cstate('v2', **dev)
    note = DOCS[('Paragraph', 'blueprint-contract-note')]
    check('R6: not an approver: disabled, with the reason, never hidden', (sd['contract']['can'], ids(sd), sd['contract']['note'], DOCS[('Button', 'blueprint-contract-disabled-off')]['spec']['widgetData']['disabled'], DOCS[('Button', 'blueprint-contract-disabled')]['spec']['widgetData']['disabled']),
          (False, ['blueprint-contract-disabled-off', 'blueprint-contract-note'], NOT_ALLOWED, True, True))
    check('R6: the reason is a message with the viewer as its value, and a literal for when the key is missing', (tpl(note, sd, 'textKey'), tpl(note, sd, 'textParams'), note['spec']['widgetData']['text'], tpl(note, cstate('v2', settings={}), 'textKey')),
          ('app.blueprint-onboarding.contract.note-other', {'user': DEV}, 'Only approvers can change this.', 'app.blueprint-onboarding.contract.note-generic'))
    check('R6: the disabled button is the live one\'s label, keyed', (DOCS[('Button', 'blueprint-contract-disabled-off')]['spec']['widgetData']['label'], DOCS[('Button', 'blueprint-contract-disabled')]['spec']['widgetData']['label'], ids(cstate(**dev))), ('Switch off', 'Opt in to the platform contract (v2)', ['blueprint-contract-disabled', 'blueprint-contract-note']))
    s403 = cstate('v2', groups=('developers',), settings=None, username=DEV)
    check('a 403 on the approver settings is "not an approver" (only approvers may read them)', (s403['contract']['can'], s403['contract']['note']), (False, NOT_ALLOWED))
    sx = cstate('v2', settings={})
    check('approver groups that cannot be read: disabled, with no claim about the viewer', (sx['contract']['can'], sx['contract']['note']), (False, 'Only approvers can change this.'))
    check('the write is offered only to an approver with a username', (len(jq(expr(ref['iterator']), s4)), jq(expr(ref['iterator']), cstate(**dev)), jq(expr(ref['iterator']), cstate(username=''))), (1, [], []))
    check('the settings are read on every step that has a record (the control is on the Register card)', (len(jq(STAGES['approverSettings']['dependsOn']['iterator'], {'step': '', 'record': A.rec()})), jq(STAGES['approverSettings']['dependsOn']['iterator'], {'step': ''})), (1, []))

    # --- the refusal, from its prefix on
    refuse = lambda b, body: jq(expr(b['spec']['widgetData']['actions']['rest'][0]['errorMessage']), {'response': body})  # noqa: E731
    raw = {'kind': 'Status', 'code': 400, 'message': 'admission webhook "vpol.validate.kyverno.svc-fail" denied the request: Policy krateo-blueprint-record failed: ' + RULE26}
    for label, b in (('opt in', optin), ('switch off', offb), ('Register', rg)):
        shown = refuse(b, raw)
        check(f'{label}: the refusal is shown from the blueprint-rollout: prefix on, verbatim, never a 400', (shown, 'Bad Request' in shown, 'admission webhook' in shown), (RULE26, False, False))
    check('any other failure is shown as it came', refuse(optin, {'message': 'configmaps is forbidden'}), 'configmaps is forbidden')

    # --- nothing but the record: no label, no CompositionDefinition
    for b, p in ((optin, body), (offb, obody)):
        check('what is sent is data of the record only (no metadata, labels, annotations or other kind)', sorted(p), ['data'])
    check('the page declares no write to compositiondefinitions', [k for k in DOCS if 'compositiondefinition' in str(DOCS[k].get('spec', {}).get('resourcesRefsTemplate', '')).lower()], [])

    for f in failures:
        print('FAIL', f)
    print(f'test-blueprint-contract: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
