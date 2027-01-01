#!/usr/bin/env python3
"""The onboarding rail ticks a step the page is NOT on only for evidence, whichever step the page is on.

It used to read the page's own step: on Expose (step 5) steps 2 to 4 were grey with a date under them, although all were done, because step 2 and 3 were
finished only "while the page is on Sandbox or Approve" and step 4 only when the Approve card had computed an approval (it does, on the Approve step only).
Now a step the page is not on is finished when the record and the rollout ConfigMap carry evidence for THIS digest (history.validated, history.tested,
history.approved), on every step: start, validate, expose, none. No evidence, a test of another digest, or a result that could not be read is NOT ticked.
The step the page is on keeps saying its own state (the sandbox run, the approval), unchanged; being on it is no evidence that Validate was done.
After a new version is submitted (a first registration, over an approved one, over a rejected one, submitted again) the person lands on the step this version still needs, an earlier version's
tick, person and time are not shown beside it, and Approve names a missing validation first and leads to Validate.

Usage: test-onboarding-rail-done.py (run from another tree's scripts/ it is the control). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('approve_test', os.path.join(HERE, 'test-blueprint-approve.py'))
A = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(A)
RAIL = A.DOCS[('Steps', 'blueprint-onboard-rail')]
N, D1 = A.NAME, A.D1
OTHER = 'sha256:' + '1' * 64
f = []
n = 0


def rail(step, **kw):
    s = A.state(step=step, **kw)
    return [i['status'] for i in A.tpl(RAIL, s, 'items')], A.tpl(RAIL, s, 'current')


def expect(label, got, want):
    global n
    n += 1
    if got != want:
        f.append(f'{label}: got {got!r}, want {want!r}')


APPROVED = {'approved.version': '1.4.2', 'approved.digest': D1, 'approved.by': 'dee', 'approved.at': '2026-12-06T10:00:00Z', 'approved.metering': 'host'}
FULL = A.rec(approved=APPROVED)
NOAPPR = A.rec()
FAILED = {f'{N}.last-test': 'Failed;run1;2026-12-05T09:41:00Z;install', f'{N}.tested-digest': D1}
OTHERD = {f'{N}.last-test': 'Passed;run1;2026-12-05T09:41:00Z', f'{N}.tested-digest': OTHER}
UNREAD = {'rolloutError': [{'code': 500, 'message': 'boom'}]}

# the case from the demo: step 5 with everything done
expect('expose, all done: steps 1 to 4 ticked, step 5 current', rail('expose', record=FULL), (['finish', 'finish', 'finish', 'finish', 'process'], 4))
# the other steps the page can be on, with a record that is done through approval
for step, cur in (('start', 0), ('', 0), ('validate', 1)):
    expect(f'{step or "no step"}, all done: ticked on evidence, step 5 not current', rail(step, record=FULL), (['finish', 'finish', 'finish', 'finish', 'wait'], cur))
# no approval yet: step 4 is not ticked
expect('expose, not approved: step 4 not ticked', rail('expose', record=NOAPPR)[0], ['finish', 'finish', 'finish', 'wait', 'process'])
expect('start, not approved: step 4 not ticked', rail('start', record=NOAPPR)[0], ['finish', 'finish', 'finish', 'wait', 'wait'])
# the test: none, of another digest, failed, unreadable: no tick, on a step the page is not on
for label, ro, err in (('no test', None, None), ('a test of another digest', OTHERD, None), ('a failed test', FAILED, None), ('a result that could not be read', None, UNREAD)):
    got = rail('expose', record=FULL, rollout=ro, errors=err)[0]
    expect(f'expose, {label}: step 3 not ticked (step 4 is the record\'s own evidence)', got[2], 'wait')
    got = rail('start', record=FULL, rollout=ro, errors=err)[0]
    expect(f'start, {label}: step 3 not ticked', got[2], 'wait')
# the validation: a record not validated for this digest
expect('expose, not validated: step 2 not ticked', rail('expose', record=A.rec(validated=None, approved=APPROVED))[0][1], 'wait')
expect('start, validated for another digest: step 2 not ticked', rail('start', record=A.rec(validated=('1.4.2', OTHER)))[0][1], 'wait')
# the Validate step: the page is on step 2, which is "process" until the record says it is validated
expect('validate, not validated: step 2 is the current one', rail('validate', record=A.rec(validated=None), rollout=None)[0][:3], ['finish', 'process', 'wait'])
# the steps the page IS on keep their own states (unchanged)
expect('sandbox, validated: step 2 finished, step 3 its own verdict', rail('sandbox', record=NOAPPR)[0][:2], ['finish', 'finish'])
expect('approve, passed test: steps 2 and 3 finished, step 4 current', rail('approve', record=NOAPPR)[0][:4], ['finish', 'finish', 'finish', 'process'])
expect('approve, no test: step 3 not ticked', rail('approve', record=NOAPPR, rollout=None)[0][2], 'wait')

# --- WHERE A NEW VERSION CONTINUES: from the record's version and digest, whatever step the address names. OLDV was approved; the record now holds NEWV.
import importlib.util as _u  # noqa: E402
_s = _u.spec_from_file_location('newversion_test', os.path.join(HERE, 'test-blueprint-new-version.py'))
V = _u.module_from_spec(_s)
_s.loader.exec_module(V)


def T(kind, name, st, path):
    """The template's value, or ABSENT where the widget computes no such path (then it is what the check says)."""
    try:
        return A.tpl(A.DOCS[(kind, name)], st, path)
    except KeyError:
        return 'ABSENT'


OLDV, NEWV, D2 = '0.1.0', '0.1.2', A.D2
OLDDONE = {'approved.version': OLDV, 'approved.digest': D1, 'approved.by': 'dee', 'approved.at': '2026-12-01T10:00:00Z', 'approved.metering': 'host'}
RAILTEXT = lambda st, i: str(A.tpl(RAIL, st, 'items')[i].get('description', ''))  # noqa: E731


def left(version=NEWV, digest=D2, by='ada', at='2026-12-31T17:10:00Z', validated=(OLDV, D1), approved=OLDDONE, extra=None):
    """The record as the write leaves it: submitted by `by` at `at`, still carrying an earlier version's validated.* and approved.*."""
    r = A.rec(version=version, digest=digest, by=by, validated=validated, approved=approved, extra=extra)
    r['data']['chart.at'] = at
    if validated:
        r['data'].update({'validated.by': 'vera', 'validated.at': '2026-12-01T09:00:00Z'})
    return r


def not_validated(label, record, me='grace'):
    """The page of a version nobody validated: no tick, no name, and Validate named first, on every step."""
    for step in ('', 'validate', 'sandbox', 'approve', 'expose'):
        st = A.state(record=record, step=step, username=me)
        expect(f'{label}, step {step or "none"}: Validate is not ticked', A.tpl(RAIL, st, 'items')[1]['status'], 'process' if step == 'validate' else 'wait')
        expect(f'{label}, step {step or "none"}: no person and time of another version beside Validate', 'vera' in RAILTEXT(st, 1), False)
        expect(f'{label}, step {step or "none"}: Approve is not ticked', A.tpl(RAIL, st, 'items')[3]['status'], 'process' if step == 'approve' else 'wait')
    st = A.state(record=record, username=me)
    ids = [i['resourceRefId'] for i in T('Card', 'blueprint-onboard-approve', st, 'items')]
    version = record['data']['chart.version']
    expect(f'{label}, Approve: what comes first is the alert that it is not validated', (ids[0], T('Alert', 'blueprint-approve-gate', st, 'descriptionKey'), T('Alert', 'blueprint-approve-gate', st, 'descriptionParams')), ('blueprint-approve-gate', 'app.blueprint-onboarding.approve.check-validated-reason', {'version': version}))
    expect(f'{label}, Approve: it is the first of the open points', (st['approval']['rows'][0]['labelKey'], st['approval']['rows'][0]['ok']), ('app.blueprint-onboarding.approve.check-validated-reason', False))
    B = ('Button', 'blueprint-approve-go-sandbox', st)
    expect(f'{label}, Approve: the main button leads to Validate', ('blueprint-approve-go-sandbox' in ids, T(*B, 'type'), T(*B, 'actions.navigate[0].path'), T(*B, 'labelKey')), (True, 'primary', f'/blueprints/onboard?name={N}&step=validate', 'app.blueprint-onboarding.register.continue'))
    fact = [i for i in T('Descriptions', 'blueprint-approve-facts', st, 'items') if i['label'] == 'Validated'][0]
    expect(f'{label}, Approve: Validated says Not checked, nobody\'s name', (fact['value'], fact.get('valueKey')), ('Not checked', 'app.blueprint-onboarding.validate.result-not-checked'))
    expect(f'{label}: Approve is not offered', st['approval']['can'], False)


def after_submit(record):
    """Where the Form of a new version sends the person, and the record its write leaves."""
    d = {'name': N, 'username': 'ada', 'groups': ['admins'], 'version': NEWV, 'record': record, 'rollout': A.CMAP(A.PASSED), 'approverSettings': A.CMAP({'approverGroups': '["admins"]'}),
         'resolveUpdate': V.inspect(digest=D2)}
    st = V.jq(V.RR['spec']['filter'], d)
    data = {k: v for k, v in {**record['data'], **st['update']['submit'], 'chart.at': '2026-12-31T17:10:00Z'}.items() if v is not None}
    return V.tpl(V.widget('Form', 'blueprint-newversion-form'), st, 'actions.rest[0].onSuccessNavigateTo'), dict(record, data=data)


REJECTED = {'rejected.by': 'rex', 'rejected.at': '2026-12-30T10:00:00Z', 'rejected.version': '0.1.1', 'rejected.digest': OTHER, 'rejected.reason': 'Not this one, please.'}
not_validated('first registration', left(version=OLDV, digest=D1, validated=None, approved=None))
to, rec2 = after_submit(left(version=OLDV, digest=D1))
expect('over an approved version: the submit leads to Validate', to, f'/blueprints/onboard?name={N}&step=validate')
not_validated('over an approved version', rec2)
to, rec2 = after_submit(left(version='0.1.1', digest=OTHER, validated=('0.1.1', OTHER), extra=REJECTED))
expect('over a rejected version: the submit leads to Validate', to, f'/blueprints/onboard?name={N}&step=validate')
expect('over a rejected version: the rejection is gone from the record', [k for k in rec2['data'] if k.startswith('rejected.')], [])
not_validated('over a rejected version', rec2)
# submitted again with the same digest: to the step this version still needs
RJ = {**REJECTED, 'rejected.version': NEWV, 'rejected.digest': D2}
AGAIN = lambda **kw: T('Button', 'blueprint-rejected-again', A.state(username='ada', **kw), 'actions.rest[0].onSuccessNavigateTo')  # noqa: E731
TESTED2 = {f'{N}.last-test': 'Passed;run2;2026-12-30T09:41:00Z', f'{N}.tested-digest': D2}
for label, validated, ro, step in (('not validated', (OLDV, D1), None, 'validate'), ('validated, not tested', (NEWV, D2), None, 'sandbox'), ('validated and tested', (NEWV, D2), TESTED2, 'approve')):
    expect(f'submitted again, {label}: leads to {step}', AGAIN(record=left(validated=validated, extra=RJ), rollout=ro), f'/blueprints/onboard?name={N}&step={step}')
not_validated('submitted again, not validated', left(), me='ada')
# validated and submitted now: ticked, with its own person and time; the same digest under another version is not evidence
st = A.state(record=left(validated=(NEWV, D2)), step='approve')
expect('this version validated: ticked, with who and when', (A.tpl(RAIL, st, 'items')[1]['status'], RAILTEXT(st, 1).startswith('vera')), ('finish', True))
expect('step 1 says who submitted this version and when, not who registered the first one', RAILTEXT(A.state(record=left(by='sam'), step='validate'), 0), 'sam · {moment:2026-12-31T17:10:00Z}')
expect('the same digest validated under another version: not ticked', rail('start', record=left(digest=D1, approved=None))[0][1], 'wait')
https = left(validated=(NEWV, D2))
https['data']['chart.archiveDigest'] = https['data'].pop('chart.digest')
expect('a chart pinned by its archive: ticked on the same evidence', rail('expose', record=https, rollout=TESTED2)[0][:3], ['finish', 'finish', 'finish'])

for line in f:
    print('FAIL', line)
print(('ok' if not f else 'FAILED') + f' ({n} checks, {len(f)} failure(s))')
sys.exit(len(f))
