#!/usr/bin/env python3
"""The onboarding rail's Step 3 (Sandbox test) while the page is on Approve: green ONLY for a passed test of exactly the digest being approved. And the sentences of the Approve card that were plain English:
each is written by catalog key with its parameters (the gate alert, the line beside the button, the waiting alert, the "stays approved" line).

A passed test of the submitted digest is finished. A failed test of it is an error. No test, a test of another digest, or a result that cannot be read is NOT finished: the rail says "Not run"
or "Not readable" (catalog keys) under it, never a green tick. The rail used to be green whenever the page was on Approve, whatever the test said.
Usage: test-onboarding-rail-test.py. Exit code = failed checks.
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

K = 'app.blueprint-onboarding.rail.'
RAIL = A.DOCS[('Steps', 'blueprint-onboard-rail')]
f = []


def step3(s):
    it = A.tpl(RAIL, s, 'items')[2]
    return it['status'], it.get('descriptionKey', '')


def expect(label, got, want):
    if got != want:
        f.append(f'{label}: got {got!r}, want {want!r}')


N = A.NAME
OTHER = 'sha256:' + '1' * 64
expect('passed for this digest: finished', step3(A.state()), ('finish', ''))
expect('failed on this digest: error', step3(A.state(rollout={f'{N}.last-test': 'Failed;run1;2026-12-05T09:41:00Z;install', f'{N}.tested-digest': A.D1})), ('error', K + 'sandbox-description'))
expect('passed on another digest: not finished, and the rail says so (Passed on another digest)', step3(A.state(rollout={f'{N}.last-test': 'Passed;run1;2026-12-05T09:41:00Z', f'{N}.tested-digest': OTHER})), ('wait', K + 'test-other'))
expect('failed on another digest: not finished, and the rail says so (Failed on another digest)', step3(A.state(rollout={f'{N}.last-test': 'Failed;run1;2026-12-05T09:41:00Z;install', f'{N}.tested-digest': OTHER})), ('wait', K + 'test-other-failed'))
expect('no test at all: not finished, Not run', step3(A.state(rollout=None)), ('wait', K + 'test-not-run'))
expect('the result cannot be read: not finished, Not readable', step3(A.state(rollout=None, errors={'rolloutError': [{'code': 500, 'message': 'boom'}]})), ('wait', K + 'test-unread'))
expect('the platform component is absent (404): not readable, not green', step3(A.state(rollout=None, errors={'rolloutError': [{'code': 404, 'message': 'not found'}]}))[0], 'wait')
expect('the sandbox step is unchanged (its own verdict)', A.tpl(RAIL, A.state(step='sandbox'), 'items')[2]['status'] in ('process', 'finish', 'error'), True)

# --- the sentences of the Approve card, by key
AK = 'app.blueprint-onboarding.approve.'
GATE = A.DOCS[('Alert', 'blueprint-approve-gate')]
BESIDE = A.DOCS[('Paragraph', 'blueprint-approve-beside')]
WAIT = A.DOCS[('Alert', 'blueprint-approve-waiting')]
CHECKS = A.DOCS[('Listy', 'blueprint-approve-checks')] if ('Listy', 'blueprint-approve-checks') in A.DOCS else None


def gate_of(**kw):
    s = A.state(**kw)
    return (A.tpl(GATE, s, "descriptionKey"), A.tpl(GATE, s, 'descriptionParams'), A.tpl(BESIDE, s, 'textKey'))


expect('no test: the gate sentence and the line beside the button are keyed', gate_of(rollout=None), (AK + 'test-none', {}, AK + 'beside-none'))
expect('a test of another digest: keyed, with both digests as params', gate_of(rollout={f'{N}.last-test': 'Passed;run1;2026-12-05T09:41:00Z', f'{N}.tested-digest': OTHER}), (AK + 'test-older', {'tested': 'sha256:1111…1111', 'current': 'sha256:7f3c…7f3c'}, AK + 'beside-older'))
expect('the result cannot be read: keyed', gate_of(rollout=None, errors={'rolloutError': [{'code': 500, 'message': 'boom'}]})[0], AK + 'test-unread')
expect('the platform component is absent: keyed', gate_of(rollout=None, errors={'rolloutError': [{'code': 404, 'message': 'nf'}]})[0], AK + 'test-unavailable')
expect('all met: no gate sentence', gate_of()[0], '')
w = A.state(groups=('devs',))
expect('waiting for an approver: keyed with the version and the groups', (A.tpl(WAIT, w, 'descriptionKey'), A.tpl(WAIT, w, 'descriptionParams')['groups'], A.tpl(WAIT, w, 'descriptionParams')['stays']), (AK + 'waiting', 'admins', 'none'))
expect('groups unreadable: keyed', A.tpl(WAIT, A.state(groups=('devs',), settings=None, errors={'approverSettingsError': [{'code': 404}]}), 'descriptionKey'), AK + 'waiting-unknown')
ap = {'approved.version': '1.4.0', 'approved.digest': 'sha256:' + '9a' * 32, 'approved.by': 'x', 'approved.at': '2026-12-01T10:00:00Z', 'approved.metering': 'host'}
sw = A.state(groups=('devs',), record=A.rec(approved=ap))
expect('a newer version is waiting: the stays sentence travels with the waiting key as params', (A.tpl(WAIT, sw, 'descriptionParams')['stays'], A.tpl(WAIT, sw, 'descriptionParams')['current'], A.tpl(WAIT, sw, 'descriptionParams')['next']), ('later', '1.4.0', '1.4.2'))
sa = A.state(record=A.rec(approved=ap))
expect('the stays line of the checks is keyed (later: current and next)', (sa['approval']['staysKey'], sa['approval']['staysKeyParams']['current'], sa['approval']['staysKeyParams']['next']), ('app.blueprint-onboarding.newversion.stays-until', '1.4.0', '1.4.2'))
expect('the stays English literal reads like the keyed text', sa['approval']['stays'], 'Version 1.4.0 stays approved until 1.4.2 is approved.')

# Rail captions: a step with no history and nothing else to say gets its one-line caption; with history it says by and when; and no caption stands in a rail that says "Not run", "Not readable" or "Not registered".
def rail(s):
    return A.tpl(RAIL, s, 'items')


def caps(s):
    return [(i.get('descriptionKey', ''), i.get('description', '')) for i in rail(s)]


HIST = {'registered': {'by': 'ada', 'at': '2026-12-05T09:00:00Z'}, 'validated': {'by': 'ada', 'at': '2026-12-05T09:10:00Z'}, 'tested': {'by': 'ada', 'at': '2026-12-05T09:41:00Z'}, 'approved': {'by': 'bob', 'at': '2026-12-05T10:00:00Z'}}
CAPS = [K + 'register-description', K + 'validate-description', K + 'sandbox-description', K + 'approve-description', K + 'expose-description']
sn = A.state()
sn['history'] = {}
expect('no history: the five captions', [k for k, _ in caps(sn)], CAPS)
expect('no history: the captions say what each step is', [d for _, d in caps(sn)], ['Pinned', 'Render and values schema', 'Fresh namespace', 'Who and when', 'Three stages'])
sh = A.state()
sh['history'] = HIST
got = caps(sh)
expect('with history: steps 1 to 4 say by and when, no caption key', [k for k, _ in got[:4]], ['', '', '', ''])
expect('with history: step 1 reads by · when', got[0][1].startswith('ada'), True)
expect('with history: step 5 keeps its caption', got[4][0], K + 'expose-description')
for label, s in (('no test run', A.state(rollout=None)), ('test unreadable', A.state(rollout=None, errors={'rolloutError': [{'code': 500, 'message': 'boom'}]}))):
    s['history'] = {}
    expect(f'{label}: no step of the rail carries a caption', [k for k, _ in caps(s) if k.endswith("-description")], [])
sf = A.state()
sf['state'] = 'failed'
sf['history'] = {}
expect('not registered: no caption in the rail', [k for k, _ in caps(sf) if k.endswith('-description')], [])
expect('not registered: step 1 says so', caps(sf)[0][0], K + 'register-failed')


# The last test in the facts: not readable is not "none yet"; only a successful read with no test says none yet.
def lastTest(s):
    a = s['approval']
    return a['test'], a['testKey']


expect('the result cannot be read: the last test says Not readable, never none yet', lastTest(A.state(rollout=None, errors={'rolloutError': [{'code': 500, 'message': 'boom'}]})), ('Not readable', K + 'test-unread'))
expect('the platform component is absent: Not readable too', lastTest(A.state(rollout=None, errors={'rolloutError': [{'code': 404, 'message': 'not found'}]}))[1], K + 'test-unread')
expect('CONTROL a successful read with no test: none yet', lastTest(A.state(rollout={}))[0], 'none yet')
expect('no test yet: Go to the sandbox test is the primary button (the next step), Approve stays locked', (A.state(rollout={})['approval']['gate']['primary'], A.state(rollout={})['approval']['can']), (True, False))


# The list "Before it can be approved" holds every condition the button depends on: the sandbox test has its own row, red with the reason when it did not pass
def rows_of(s):
    return [(r['ok'], r['labelKey']) for r in s['approval']['rows']]


APK = 'app.blueprint-onboarding.approve.'
expect('a passed test of this digest: the sandbox row is green', rows_of(A.state())[-1], (True, APK + 'check-ok-test'))
expect('failed on this digest: the row is red with the failure, and the button is not offered', (rows_of(A.state(rollout={f'{N}.last-test': 'Failed;run1;2026-12-05T09:41:00Z;install', f'{N}.tested-digest': A.D1}))[-1], A.state(rollout={f'{N}.last-test': 'Failed;run1;2026-12-05T09:41:00Z;install', f'{N}.tested-digest': A.D1})['approval']['can']), ((False, APK + 'beside-failed'), False))
expect('no test: the row is red, Run a sandbox test first', (rows_of(A.state(rollout={}))[-1], A.state(rollout={})['approval']['can']), ((False, APK + 'beside-none'), False))
expect('a test of another digest: the row is red', rows_of(A.state(rollout={f'{N}.last-test': 'Passed;run1;2026-12-05T09:41:00Z', f'{N}.tested-digest': OTHER}))[-1], (False, APK + 'beside-older'))
expect('unreadable: the row says so', rows_of(A.state(rollout=None, errors={'rolloutError': [{'code': 500, 'message': 'boom'}]}))[-1], (False, APK + 'test-unread'))
expect('CONTROL the row is green exactly when the button is offered (same rule)', [(rows_of(x)[-1][0], x['approval']['can']) for x in (A.state(), A.state(rollout={}))], [(True, True), (False, False)])

print(f'{"FAILED" if f else "ok"}: onboarding rail, step 3 ({len(f)} failure(s))')
for x in f:
    print('  ' + x)
sys.exit(1 if f else 0)
