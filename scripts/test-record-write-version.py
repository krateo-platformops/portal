#!/usr/bin/env python3
"""Every write on the onboarding record `blueprint-record-<name>` carries the resourceVersion the page READ, so the apiserver refuses a write over a record that changed since
(409) instead of letting the last writer win, and the page says so in the reader's language and reads again.

WHAT IT PINS, for the seven writers (Approve, Reject, Validate, Submit a new version, contract on, contract off, Rejected -> submit again):
  - the state carries `recordRv`, the record's metadata.resourceVersion, "" when the record has none (or no record);
  - each writer's payload holds `metadata.resourceVersion` equal to it, and NO `metadata` at all when the state has none (no answer never blocks: that is the write as it was);
  - each writer names a 409 case by catalog key (errorMessageCases, status 409 and the apiserver's own words) and sets the page extra lostRace so every widget reads again.
The rollout ConfigMap (one object for every blueprint, written by the platform after each test run) is NOT covered here: it waits for the frontend's onConflict option.
Usage: test-record-write-version.py. Exit code = failed checks.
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

RV = '48213'
KEY409 = 'app.blueprint-onboarding.record.changed'
f = []


def expect(what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


# the state carries the version the record was read at
r = A.rec()
r['metadata']['resourceVersion'] = RV
expect('state: recordRv is the record\'s resourceVersion', A.state(record=r).get('recordRv'), RV)
expect('CONTROL state: a record with no resourceVersion gives ""', A.state(record=A.rec()).get('recordRv'), '')
expect('CONTROL state: no record gives ""', A.state(record=None).get('recordRv'), '')

approve_state = A.state(record=r)
WRITERS = [
    ('Form', 'blueprint-approve-form', approve_state, 'actions.rest[0].payload', True),
    ('Form', 'blueprint-reject-form', {'approval': {'rejectBase': {'rejected.by': 'x'}}, 'recordRv': RV}, 'actions.rest[0].payload', True),
    ('Form', 'blueprint-validate-form', {'pin': {'version': '1.0.0'}, 'validation': {'digest': 'sha256:aa'}, 'username': 'u', 'recordRv': RV}, 'actions.rest[0].payload', False),
    ('Form', 'blueprint-newversion-form', {'update': {'submit': {'chart.version': '1.1.0'}}, 'recordRv': RV}, 'actions.rest[0].payload', False),
    ('Button', 'blueprint-contract-optin', {'contract': {'optInPatch': {'data': {'contract.version': 'v2'}}}, 'recordRv': RV}, 'actions.rest[0].payload', False),
    ('Button', 'blueprint-contract-off', {'contract': {'offPatch': {'data': {'contract.version': None}}}, 'recordRv': RV}, 'actions.rest[0].payload', False),
    ('Button', 'blueprint-rejected-again', {'username': 'u', 'recordRv': RV}, 'actions.rest[0].payload', False),
]
for kind, name, data, path, _ in WRITERS:
    doc = A.DOCS[(kind, name)]
    got = A.tpl(doc, data, path)
    expect(f'{name}: the payload carries the resourceVersion the page read', (got.get('metadata') or {}).get('resourceVersion'), RV)
    expect(f'{name}: the data of the payload is still there', 'data' in got, True)
    bare = {k: v for k, v in data.items() if k != 'recordRv'}
    if name == 'blueprint-approve-form':
        bare = A.state(record=A.rec())
    expect(f'CONTROL {name}: no recordRv, no metadata in the payload (the write as it was)', 'metadata' in A.tpl(doc, bare, path), False)
    rest = doc['spec']['widgetData']['actions']['rest'][0]
    cases = rest.get('errorMessageCases') or []
    expect(f'{name}: a 409 case names the catalog key', [(c.get('status'), c.get('key')) for c in cases if c.get('status') == '409'], [('409', KEY409)])
    expect(f'{name}: the refusal sets lostRace, so every widget reads again', (rest.get('onErrorSetExtras') or {}).get('lostRace') in ('approve', 'reject', 'changed'), True)

for line in f:
    print('FAIL', line)
print(f'{len(WRITERS)} writers checked; {len(f)} failures')
sys.exit(1 if f else 0)
