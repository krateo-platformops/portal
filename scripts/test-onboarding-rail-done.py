#!/usr/bin/env python3
"""The onboarding rail ticks a step the page is NOT on only for evidence, whichever step the page is on.

It used to read the page's own step: on Expose (step 5) steps 2 to 4 were grey with a date under them, although all were done, because step 2 and 3 were
finished only "while the page is on Sandbox or Approve" and step 4 only when the Approve card had computed an approval (it does, on the Approve step only).
Now a step the page is not on is finished when the record and the rollout ConfigMap carry evidence for THIS digest (history.validated, history.tested,
history.approved), on every step: start, validate, expose, none. No evidence, a test of another digest, or a result that could not be read is NOT ticked.
The step the page is on keeps saying its own state (the sandbox run, the approval), unchanged.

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
expect('sandbox: step 2 finished by position, step 3 its own verdict', rail('sandbox', record=NOAPPR)[0][:2], ['finish', 'finish'])
expect('approve, passed test: steps 2 and 3 finished, step 4 current', rail('approve', record=NOAPPR)[0][:4], ['finish', 'finish', 'finish', 'process'])
expect('approve, no test: step 3 not ticked', rail('approve', record=NOAPPR, rollout=None)[0][2], 'wait')

for line in f:
    print('FAIL', line)
print(('ok' if not f else 'FAILED') + f' ({n} checks, {len(f)} failure(s))')
sys.exit(len(f))
