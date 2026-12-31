#!/usr/bin/env python3
"""A new version is refused by the record guard (rule 62) while a version submitted by somebody ELSE has not been decided yet: only its submitter may change the chart.* keys.
The page says so BEFORE the click, in one line beside the button, and says the same if the guard refuses anyway.

WHAT IT PINS:
  - the state's update.pending {version, by} exists exactly when the record names a submitter (chart.by) who is not the viewer, and the submitted digest is neither approved nor rejected;
    no submitter on record, the viewer being the submitter, an approved digest and a rejected digest each give none (no line: no answer never blocks);
  - the Submit button is NOT disabled by it (the guard decides; the line only says what will happen);
  - the card places the line (paragraph blueprint-newversion-pending) only while update.pending exists, and the line is a catalog message with {version} and {by};
  - the form names the guard's own refusal [rule 62] by catalog key (the sentence without names, the refusal carries none), after the 409 case and before nothing else.
Usage: test-newversion-pending.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('onboard_test', os.path.join(HERE, 'test-blueprint-onboard.py'))
O = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(O)

K = 'app.blueprint-onboarding.newversion.'
f = []


def expect(what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def upd(data=None, user='admin-a'):
    r = O.record()
    r['data'].update({'chart.by': 'admin-b'})
    r['data'].update(data or {})
    for k in [k for k, v in (data or {}).items() if v is None]:
        del r['data'][k]
    return O.state({'name': 'blueprint-a', 'version': '0.4.0', 'resolveUpdate': {**O.OK, 'digest': 'sha256:' + '77' * 32, 'metadata': {'name': 'blueprint-a', 'version': '0.4.0', 'annotations': {}}}}, record=r, username=user)


def pending(**kw):
    return upd(**kw)['update'].get('pending')


expect('submitted by somebody else, undecided: pending names the version and the submitter', pending(), {'version': '0.3.1', 'by': 'admin-b'})
expect('CONTROL the viewer is the submitter: none', pending(user='admin-b'), None)
expect('no submitter on record: none', pending(data={'chart.by': None}), None)
expect('the submitted digest is approved: none', pending(data={'approved.digest': O.DIGEST, 'approved.version': '0.3.1', 'approved.by': 'x', 'approved.at': '2026-12-01T10:00:00Z'}), None)
expect('the submitted digest is rejected: none', pending(data={'rejected.digest': O.DIGEST, 'rejected.version': '0.3.1', 'rejected.by': 'x', 'rejected.at': '2026-12-01T10:00:00Z', 'rejected.reason': 'no'}), None)
expect('an approval of an OLDER digest does not decide the submitted one', (pending(data={'approved.digest': 'sha256:' + '99' * 32, 'approved.version': '0.2.0', 'approved.by': 'x', 'approved.at': '2026-12-01T10:00:00Z'}) or {}).get('by'), 'admin-b')

s = upd()
FORM = O.DOCS[('Form', 'blueprint-newversion-form')]
expect('the Submit button is not disabled by the pending line', O.tpl(FORM, s, 'submitDisabled'), False)
CARD = O.DOCS[('Card', 'blueprint-onboard-newversion')]
ids = lambda st: [x['resourceRefId'] for x in O.tpl(CARD, st, 'items')]  # noqa: E731
expect('the card places the line after the form while a version is pending', ids(s)[-2:], ['blueprint-newversion-form', 'blueprint-newversion-pending'])
expect('CONTROL no line when nothing is pending', 'blueprint-newversion-pending' in ids(upd(user='admin-b')), False)
LINE = O.DOCS[('Paragraph', 'blueprint-newversion-pending')]
expect('the line is a catalog message with the version and the submitter', (O.tpl(LINE, s, 'textKey') if any(t['forPath'] == 'textKey' for t in LINE['spec']['widgetDataTemplate']) else LINE['spec']['widgetData'].get('textKey'), O.tpl(LINE, s, 'textParams')), (K + 'pending-other', {'version': '0.3.1', 'by': 'admin-b'}))
cases = FORM['spec']['widgetData']['actions']['rest'][0]['errorMessageCases']
expect('the form names the 409 case first and [rule 62] second, by key', [c['key'] for c in cases], ['app.blueprint-onboarding.record.changed', K + 'pending-refused'])
when = cases[1]['when']
expect('the [rule 62] case matches the guard text that ends in the rule number', (O.jq(O.expr(when), {'response': {'message': 'admission webhook denied the request: blueprint-rollout: only the submitter may change a submitted version [rule 62]'}}), O.jq(O.expr(when), {'response': {'message': 'blueprint-rollout: something else [rule 61]'}}), O.jq(O.expr(when), {'response': {'message': 'blueprint-rollout: no number'}})), (True, False, False))
OTHER_REFUSAL = 'blueprint-rollout: web-app: Any other reason of the platform, in full. What to do about it.'
ctx = {'response': {'message': 'admission webhook "x.example.io" denied the request: Policy x failed: ' + OTHER_REFUSAL}}
expect('any other refusal of the guard: no sentence of the page takes its place', [O.jq(O.expr(c['when']), ctx) for c in cases], [False, False])
expect('any other refusal of the guard: the form says its reason, from its prefix on', O.jq(O.expr(FORM['spec']['widgetData']['actions']['rest'][0]['errorMessage']), ctx), OTHER_REFUSAL)
print(f'{"FAILED" if f else "ok"}: new version while a version of another person is undecided ({len(f)} failure(s))')
for x in f:
    print('  ' + x)
sys.exit(1 if f else 0)
