#!/usr/bin/env python3
"""/blueprints/onboard, step 4 (Approve), over the chart's OWN jq. Admin-only; the record's guard (acmp blueprint-rollout >= 0.2.91) is the authority.

WHAT IT PINS, because each is a way the page could hand out a button the guard refuses, or write an approval the guard cannot trust:
  - Approve is ONE UPDATE of the record `blueprint-record-<name>` that writes approved.by, approved.at, approved.version, approved.digest and approved.metering
    together, and nothing else: by is the caller's username byte for byte (as Register stamps chart.by), version and digest are the validated ones,
    metering is the record's chart.metering and `host` when the record has none, always written explicitly, at is stamped at click time.
  - The button is enabled only when every check the guard makes (rules 16 to 18) holds: the viewer is not chart.by (and chart.by exists), the validated
    version and digest are the chart's, the sandbox test passed for THIS digest (last-test starts with Passed and tested-digest is chart.digest). The first
    unmet check, in the guard's order, is what the page says.
  - A viewer who is not in the approver groups gets no button, only a line naming the groups. The groups come from the settings ConfigMap acmp publishes,
    never from the page; when they cannot be read (absent, not JSON, empty) nothing is offered and the page says so.
  - The viewer's username AND groups come from snowplow (a widget that declares identityContext [username, groups]), never from the browser.
  - The guard's refusal is shown from its `blueprint-rollout:` prefix on, verbatim.
  - Approved: a quiet summary of what was approved, and the way on to Expose. A newer, unapproved version is a new approval, and the page says the old one stays.
WHAT THIS CANNOT TEST: snowplow's injection of the groups, the apiserver, acmp's record guard, and how the frontend draws a disabled button.
Usage: test-blueprint-approve.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(*sets):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c')
        shutil.copytree(os.path.join(REPO, 'helm', 'blueprint-onboarding-page'), dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.1')
        open(meta, 'w').write(text)
        done = subprocess.run(['helm', 'template', 'rel', dst] + [a for s in sets for a in (('--set-json', s[5:]) if s.startswith('json:') else ('--set', s))], capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(done.stdout) if d}


def jq(program, data):
    p = subprocess.run([JQ, '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f'jq failed: {p.stderr.strip()[:400]}')
    return json.loads(p.stdout)


def expr(e):
    e = e.strip()
    assert e.startswith('${') and e.endswith('}'), e
    return e[2:-1]


def tpl(doc, data, path):
    for t in doc['spec'].get('widgetDataTemplate', []):
        if t['forPath'] == path:
            return jq(expr(t['expression']), data)
    raise KeyError(path)


DOCS = render()
RA = DOCS[('RESTAction', 'blueprint-onboard-state')]
STAGES = {s['name']: s for s in RA['spec']['api']}
RECORDS = 'krateo-blueprint-records'
NAME = 'openstack-vm'
D1 = 'sha256:' + '7f3c' * 16
D2 = 'sha256:' + 'a91e' * 16
SUBMITTER, VIEWER = 'ada', 'grace'
PASSED = {f'{NAME}.last-test': 'Passed;run1;2026-12-05T09:41:00Z', f'{NAME}.tested-digest': D1}
CMAP = lambda data: {'apiVersion': 'v1', 'kind': 'ConfigMap', 'data': data}  # noqa: E731


def rec(version='1.4.2', digest=D1, by=SUBMITTER, metering=None, validated='SAME', approved=None, extra=None):
    """The record. `validated` is (version, digest) or 'SAME' (the chart's) or None (not validated); `approved` is a dict of approved.* or None."""
    d = {'chart.url': 'oci://ghcr.io/example/charts/' + NAME, 'chart.version': version, 'chart.digest': digest, 'chart.at': '2026-12-05T09:12:00Z',
         'registered.by': SUBMITTER, 'registered.at': '2026-12-05T09:12:00Z'}
    if by is not None:
        d['chart.by'] = by
    if metering is not None:
        d['chart.metering'] = metering
    if validated == 'SAME':
        validated = (version, digest)
    if validated:
        d.update({'validated.version': validated[0], 'validated.digest': validated[1], 'validated.by': SUBMITTER, 'validated.at': '2026-12-05T09:20:00Z'})
    d.update(approved or {})
    d.update(extra or {})
    return {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': f'blueprint-record-{NAME}', 'namespace': RECORDS}, 'data': d}


def state(record='DEFAULT', rollout='DEFAULT', settings='DEFAULT', username=VIEWER, groups=('admins',), errors=None, step='approve', name=NAME):
    d = dict(errors or {})
    d['name'] = name
    d['step'] = step
    if username is not None:
        d['username'] = username
    if groups is not None:
        d['groups'] = list(groups)
    r = rec() if record == 'DEFAULT' else record
    if r is not None:
        d['record'] = r
    ro = PASSED if rollout == 'DEFAULT' else rollout
    if ro is not None:
        d['rollout'] = CMAP(ro)
    st = {'approverGroups': '["admins"]'} if settings == 'DEFAULT' else settings
    if st is not None:
        d['approverSettings'] = CMAP(st)
    return jq(RA['spec']['filter'], d)


LONG = ['The validated version and digest are the submitted ones', 'The sandbox test passed for this digest', "You're a rollout approver, and you didn't submit this version"]


def view(s):
    a = s['approval']
    return (a['view'], a['can'], a['reason'])


def main():
    # --- every precondition state, in the guard's order (rules 16, 17, 18)
    s = state()
    check('all pass: the approve view, enabled, nothing to say', view(s), ('approve', True, ''))
    check('all pass: the three checks the mockup draws, all met', [(r['label'], r['ok']) for r in s['approval']['rows']], [(t, True) for t in LONG])
    check('all pass: what is being approved', (s['approval']['version'], s['approval']['digest'], s['approval']['meteringText'], s['approval']['test']),
          ('1.4.2', D1, 'Host: Krateo meters its containers', 'Passed on sha256:7f3c…7f3c at {moment:2026-12-05T09:41:00Z}'))

    s = state(username=SUBMITTER)
    check('viewer = chart.by: disabled, "You submitted this version."', view(s), ('approve', False, 'You submitted this version. A second admin approves it.'))
    check('  the rows stop at the first unmet check', [(r['label'], r['ok']) for r in s['approval']['rows']], [('You submitted this version. A second admin approves it.', False)])
    check('the comparison is exact: another case of the same name is another person', view(state(username='Ada'))[1], True)

    s = state(record=rec(by=None))
    check('no chart.by: it cannot be approved (the guard says so too)', view(s), ('approve', False, 'This version has no submitter on record, so it cannot be approved.'))
    check('chart.by present but empty is no chart.by', view(state(record=rec(by='')))[1:], (False, 'This version has no submitter on record, so it cannot be approved.'))

    s = state(record=rec(version='1.4.3', digest=D2, validated=('1.4.2', D1)))
    check('validated != chart (another version): disabled, names the version', view(s), ('approve', False, "1.4.3 hasn't been validated yet. Validate it, run the test, then approve."))
    check('  the checks above it are met, this is the first unmet', [r['ok'] for r in s['approval']['rows']], [True, False])
    check('validated != chart (same version, another digest: the tag moved)', view(state(record=rec(validated=('1.4.2', D2))))[1:], (False, "1.4.2 hasn't been validated yet. Validate it, run the test, then approve."))
    check('validated.digest = chart.digest but the version differs', view(state(record=rec(validated=('1.4.1', D1))))[1], False)
    check('never validated', view(state(record=rec(validated=None)))[1], False)

    NOTEST = "The sandbox test hasn't passed for this digest yet. Run the test, then approve."
    s = state(rollout={f'{NAME}.last-test': 'Failed;run1;2026-12-05T09:41:00Z', f'{NAME}.tested-digest': D1})
    check('test not passed (Failed): disabled', view(s), ('approve', False, NOTEST))
    check('  validated and submitter are met above it', [r['ok'] for r in s['approval']['rows']], [True, True, False])
    check('test never run (no rollout ConfigMap, a 404)', view(state(rollout=None, errors={'rolloutError': [{'code': 404, 'message': 'not found'}]}))[1:], (False, NOTEST))
    check('last-test must START with Passed', view(state(rollout={**PASSED, f'{NAME}.last-test': 'NotPassed;run1;x'}))[1], False)
    check('a Pass with no tested-digest is not a Pass of this digest', view(state(rollout={f'{NAME}.last-test': 'Passed;run1;x'}))[1], False)
    check('tested-digest != chart.digest: another digest was tested', view(state(rollout={**PASSED, f'{NAME}.tested-digest': D2}))[1:], (False, NOTEST))
    check('the test of ANOTHER blueprint is not this one', view(state(rollout={'other.last-test': 'Passed;run1;x', 'other.tested-digest': D1}))[1], False)
    check('rollout unreadable (not a 404): disabled, and says it could not be read, not that it failed',
          view(state(rollout=None, errors={'rolloutError': [{'code': 500, 'message': 'boom'}]}))[1:], (False, 'The sandbox test result could not be read. Check again in a moment.'))

    # --- the guard's order: the FIRST unmet is the one said
    both = state(username=SUBMITTER, rollout={})
    check('submitter and test both unmet: the submitter first (rule 16 before 18)', view(both)[2], 'You submitted this version. A second admin approves it.')
    check('validated and test both unmet: validated first (rule 17 before 18)', view(state(record=rec(validated=None), rollout={}))[2], "1.4.2 hasn't been validated yet. Validate it, run the test, then approve.")
    check('submitter and validated both unmet: submitter first (rule 16 before 17)', view(state(username=SUBMITTER, record=rec(validated=None)))[2], 'You submitted this version. A second admin approves it.')

    # --- who may approve: the groups come from the settings, and the viewer's from snowplow
    s = state(groups=('devs',))
    check('not an approver: no button, a line naming the groups', (s['approval']['view'], s['approval']['approvers']), ('waiting', ['admins']))
    check('  a non-approver gets the info line even when every check holds', s['approval']['can'], True)
    check('a viewer with no groups at all is not an approver', state(groups=None)['approval']['view'], 'waiting')
    check('any one of several groups is enough', state(settings={'approverGroups': '["platform","admins"]'}, groups=('devs', 'platform'))['approval']['view'], 'approve')
    check('the groups are the settings\', not a constant: "admins" is no approver when the settings say otherwise', state(settings={'approverGroups': '["release-managers"]'}, groups=('admins',))['approval']['view'], 'waiting')
    check('group names are compared exactly', state(settings={'approverGroups': '["admins"]'}, groups=('Admins',))['approval']['view'], 'waiting')
    for label, st, errs in (('absent', None, {'approverSettingsError': [{'code': 404, 'message': 'not found'}]}), ('no key', {}, None), ('not JSON', {'approverGroups': 'admins'}, None),
                            ('not an array', {'approverGroups': '"admins"'}, None), ('empty', {'approverGroups': '[]'}, None), ('forbidden', None, {'approverSettingsError': [{'code': 403, 'message': 'forbidden'}]})):
        check(f'approver groups {label}: nothing is offered, whoever the viewer is', state(settings=st, errors=errs)['approval']['view'], 'unknown')
    check('an approver who submitted it is still refused by rule 16', view(state(username=SUBMITTER, groups=('admins',)))[:2], ('approve', False))

    # --- the widgets per view
    card = DOCS[('Card', 'blueprint-onboard-approve')]
    ids = lambda st: [i['resourceRefId'] for i in tpl(card, st, 'items')]  # noqa: E731
    check('card, all met: the gate (A1), facts, checks, the form, Check again', ids(state()), ['blueprint-approve-gate', 'blueprint-approve-facts', 'blueprint-approve-checks', 'blueprint-approve-form', 'blueprint-approve-again'])
    check('card, a check unmet but the gate open: no "Approve is available"; the disabled button, with that check\'s reason under it', ids(state(username=SUBMITTER)),
          ['blueprint-approve-facts', 'blueprint-approve-checks', 'blueprint-approve-disabled', 'blueprint-approve-beside', 'blueprint-approve-again'])
    check('card, not an approver: the one line, no button of any kind', ids(state(groups=())), ['blueprint-approve-waiting'])
    check('card, groups unreadable: the one line', ids(state(settings=None, errors={'approverSettingsError': [{'code': 404}]})), ['blueprint-approve-waiting'])
    check('card titles', [tpl(card, st, 'title') for st in (state(), state(groups=()), state(settings=None))], ['Step 4 · Approve', 'Approval', 'Approval'])
    wait = DOCS[('Alert', 'blueprint-approve-waiting')]
    check('the line, as the mockup says it', (tpl(wait, state(groups=('devs',)), 'description'), tpl(wait, state(groups=('devs',), settings={'approverGroups': '["admins","platform"]'}), 'description')),
          ('Version 1.4.2 is waiting for a rollout approver. Only members of admins can approve it.', 'Version 1.4.2 is waiting for a rollout approver. Only members of admins, platform can approve it.'))
    check('the line when the groups are unknown', tpl(wait, state(settings={}), 'description'), 'The groups that can approve could not be read, so approving is not offered here.')
    facts = DOCS[('Descriptions', 'blueprint-approve-facts')]
    check('the facts: blueprint, version, digest as the mockup writes it, metering, who submitted and validated, the last sandbox test', [(i['label'], i['value']) for i in tpl(facts, state(record=rec(metering='adapter')), 'items')],
          [('Blueprint', 'openstack-vm'), ('Version', '1.4.2'), ('Digest', 'sha256:7f3c…7f3c'), ('Metering', 'Blueprint reports its own usage'), ('Usage', 'None declared'), ('Submitted', 'by ada, {moment:2026-12-05T09:12:00Z}'),
           ('Validated', 'by ada, {moment:2026-12-05T09:20:00Z}'), ('Last sandbox test', 'Passed on sha256:7f3c…7f3c at {moment:2026-12-05T09:41:00Z}')])
    check('the facts say what you are approving', facts['spec']['widgetData']['title'], 'What you are approving')
    chk = DOCS[('Descriptions', 'blueprint-approve-checks')]
    check('the checks draw a mark per row, and say what stays approved', [(i['label'], i['value']) for i in tpl(chk, state(record=rec(version='1.4.3', digest=D2, validated=None, approved={'approved.by': 'x', 'approved.at': 't', 'approved.version': '1.4.2', 'approved.digest': D1, 'approved.metering': 'host'})), 'items')],
          [("You didn't submit this version", '✓'), ("1.4.3 hasn't been validated yet. Validate it, run the test, then approve.", '✕'), ('Until then', '1.4.2 stays approved until 1.4.3 is.')])
    again = DOCS[('Button', 'blueprint-approve-again')]
    aref = again['spec']['resourcesRefs']['items'][0]
    check('Check again re-reads the state and writes nothing', (aref['verb'], aref['name'], aref['resource']), ('GET', 'blueprint-onboard-state', 'restactions'))
    dis = DOCS[('Button', 'blueprint-approve-disabled')]
    check('the disabled button is labelled Approve, as drawn, and is disabled', (dis['spec']['widgetData']['label'], dis['spec']['widgetData']['disabled']), ('Approve', True))

    # --- the payload: exactly five keys, the right values
    form = DOCS[('Form', 'blueprint-approve-form')]
    act = form['spec']['widgetData']['actions']['rest'][0]
    over = {o['name']: o['value'] for o in act.get('payloadToOverride') or []}

    def written(st):
        base = tpl(form, st, 'actions.rest[0].payload')
        stamp = jq(expr(over['data["approved.at"]']), {'json': {}})
        return {**base['data'], 'approved.at': stamp}, base

    w, base = written(state(record=rec(metering='adapter')))
    check('the payload: exactly the five approved.* keys', sorted(w), ['approved.at', 'approved.by', 'approved.digest', 'approved.metering', 'approved.version'])
    check('the payload carries nothing but data (no other key of the record)', list(base), ['data'])
    check('by is the caller, version and digest the validated ones, metering the chart\'s', {k: v for k, v in w.items() if k != 'approved.at'},
          {'approved.by': VIEWER, 'approved.version': '1.4.2', 'approved.digest': D1, 'approved.metering': 'adapter'})
    check('approved.at is stamped at click time, as a timestamp', re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', w['approved.at']) is not None, True)
    w, _ = written(state())
    check('absent chart.metering: approved.metering is written, and is host', w['approved.metering'], 'host')
    w, _ = written(state(record=rec(metering='')))
    check('an empty chart.metering counts as absent: host', w['approved.metering'], 'host')
    w, _ = written(state(record=rec(metering='host')))
    check('chart.metering host stays host', w['approved.metering'], 'host')
    w, _ = written(state(username='Mixed.Case@Example Org'))
    check('by is the username byte for byte: no trim, no case change', w['approved.by'], 'Mixed.Case@Example Org')
    w, _ = written(state(record=rec(version='1.4.3', digest=D2, validated=('1.4.3', D2), extra={'chart.by': SUBMITTER})))
    check('version and digest follow the validated ones', (w['approved.version'], w['approved.digest']), ('1.4.3', D2))
    check('the five keys are written in ONE request, a merge patch (an UPDATE for the guard)', (act['headers'], len([a for a in form['spec']['widgetData']['actions']['rest']])), (['Content-Type: application/merge-patch+json'], 1))
    ref = form['spec']['resourcesRefsTemplate'][0]
    check('it patches the one record of this blueprint, in the records namespace', (ref['template']['verb'], ref['template']['resource'], ref['template']['namespace'], jq(expr(ref['template']['name']), state())),
          ('PATCH', 'configmaps', RECORDS, f'blueprint-record-{NAME}'))
    offer = lambda s: len(jq(expr(ref['iterator']), s))  # noqa: E731
    check('the write is offered only when every check holds, to an approver with a username',
          (offer(state()), offer(state(username=SUBMITTER)), offer(state(groups=())), offer(state(rollout={})), offer(state(settings=None)), offer(state(username=''))), (1, 0, 0, 0, 0, 0))
    check('the button is labelled Approve, as drawn; after it the page shows the record', (form['spec']['widgetData']['buttonConfig']['primary']['label'], tpl(form, state(), 'actions.rest[0].onSuccessNavigateTo')), ('Approve', '/blueprints/onboard?name=openstack-vm&step=approve'))

    # --- the refusal: from the prefix on, verbatim; any other failure as it came
    refuse = lambda msg: jq(expr(act['errorMessage']), {'response': {'message': msg}})  # noqa: E731
    text = "blueprint-rollout: openstack-vm: the sandbox test has not passed for this digest (last-test Passed and tested-digest equal to the approved digest are required)."
    check('Kyverno\'s prefix is stripped, the rest is verbatim', refuse('admission webhook "validate.kyverno.svc-fail" denied the request: Policy krateo-blueprint-record failed: ' + text), text)
    check('the policy name that CONTAINS the prefix is not mistaken for it', refuse('Policy krateo-blueprint-rollout failed: ' + text), text)
    check('a message that is only the text', refuse(text), text)
    check('any other failure is shown as it came', refuse('the server could not find the requested resource'), 'the server could not find the requested resource')
    check('a refusal of rule 16 is shown whole', refuse('Policy krateo-blueprint-record failed: blueprint-rollout: openstack-vm: a version must be approved by a second admin, not the one who submitted it.'),
          'blueprint-rollout: openstack-vm: a version must be approved by a second admin, not the one who submitted it.')

    # --- approved
    ok = {'approved.by': VIEWER, 'approved.at': '2026-12-05T10:02:00Z', 'approved.version': '1.4.2', 'approved.digest': D1, 'approved.metering': 'host'}
    s = state(record=rec(approved=ok), username='lin', groups=())
    acard = DOCS[('Card', 'blueprint-onboard-approved')]
    flexd = DOCS[('Flex', 'page-blueprint-onboard')]
    mounted = lambda st: [i['resourceRefId'] for i in tpl(flexd, st, 'items')][-1]  # noqa: E731
    check('approved: the page mounts the approved card, whoever looks (an approver or not)', (s['approval']['view'], mounted(s)), ('approved', 'blueprint-onboard-approved'))
    check('  the approved card: the sentence, the summary, the way on', ([i['resourceRefId'] for i in acard['spec']['widgetData']['items']], acard['spec']['widgetData']['title']),
          (['blueprint-approve-done', 'blueprint-approve-summary', 'blueprint-approve-continue-expose'], 'Approved'))
    check('  not approved: the approve card is mounted instead', mounted(state()), 'blueprint-onboard-approve')
    check('  each card names one primary button (P6): the approved card Continue to Expose, the approve card the disabled Approve, never both',
          ([DOCS[('Button', i['resourceRefId'])]['spec']['widgetData'].get('type') for i in acard['spec']['widgetData']['items'] if i['resourceRefId'].startswith('blueprint-approve-continue')],
           [i for i in ('blueprint-approve-continue-expose', 'blueprint-approve-done', 'blueprint-approve-summary') if any(r['id'] == i for r in card['spec']['resourcesRefs']['items'])]),
          (['primary'], []))
    done = DOCS[('Alert', 'blueprint-approve-done')]
    check('  the sentence', (tpl(done, s, 'description'), done['spec']['widgetData']['title']), (f'Approved by grace: version 1.4.2, {D1}, metering: host. Next: expose it to tenants.', 'Approved'))
    summ = DOCS[('Descriptions', 'blueprint-approve-summary')]
    check('  by, at, version, digest, metering', [(i['label'], i['value']) for i in tpl(summ, s, 'items')],
          [('Approved by', VIEWER), ('Approved at', '{moment:2026-12-05T10:02:00Z}'), ('Version', '1.4.2'), ('Digest', D1), ('Metering', 'host')])
    check('  Continue to Expose opens step 5', tpl(DOCS[('Button', 'blueprint-approve-continue-expose')], s, 'actions.navigate[0].path'), '/blueprints/onboard?name=openstack-vm&step=expose')
    check('approved at another version: this version is a new approval, and the old one stays', (lambda a: (a['view'], a['stays']))(state(record=rec(version='1.4.3', digest=D2, validated=('1.4.3', D2), approved=ok))['approval']), ('approve', '1.4.2 stays approved until 1.4.3 is.'))
    check('approved at this version but another digest: not approved', state(record=rec(approved={**ok, 'approved.digest': D2}))['approval']['approved'], False)
    check('approved with another metering than the chart\'s now: not approved (billing follows what was approved)', state(record=rec(metering='adapter', approved=ok))['approval']['approved'], False)
    check('approved.metering absent counts as host on both sides', state(record=rec(approved={k: v for k, v in ok.items() if k != 'approved.metering'}))['approval']['approved'], True)
    rail = DOCS[('Steps', 'blueprint-onboard-rail')]
    check('rail: step 4 is in progress on ?step=approve, finished when approved, waiting otherwise', [tpl(rail, st, 'items')[3]['status'] for st in (state(), state(record=rec(approved=ok)), state(step=''))], ['process', 'finish', 'wait'])

    # --- reachable: Continue to Approve is on the validated chart whose test passed for the pinned digest
    vcard = DOCS[('Card', 'blueprint-onboard-validate')]
    vids = lambda st: [i['resourceRefId'] for i in tpl(vcard, st, 'items')]  # noqa: E731
    vok = {'objects': [{'kind': 'ConfigMap'}], 'digest': D1}
    vst = lambda **k: state(step='validate', **k)  # noqa: E731
    base = lambda s: s  # noqa: E731
    d = dict(record=rec(), rollout=PASSED)
    s = jq(RA['spec']['filter'], {'name': NAME, 'step': 'validate', 'username': VIEWER, 'record': rec(), 'rollout': CMAP(PASSED), 'validate': vok})
    check('validated and tested for the pinned digest: the validate card carries Continue to Approve', (s['validation']['state'], s['validation']['tested'], vids(s)[-1]),
          ('validated', True, 'blueprint-onboard-continue-approve'))
    check('  it goes to ?step=approve', tpl(DOCS[('Button', 'blueprint-onboard-continue-approve')], s, 'actions.navigate[0].path'), '/blueprints/onboard?name=openstack-vm&step=approve')
    for label, ro in (('no test result', {}), ('a failed test', {f'{NAME}.last-test': 'Failed;r;t', f'{NAME}.tested-digest': D1}), ('another digest tested', {**PASSED, f'{NAME}.tested-digest': D2})):
        s = jq(RA['spec']['filter'], {'name': NAME, 'step': 'validate', 'username': VIEWER, 'record': rec(), 'rollout': CMAP(ro), 'validate': vok})
        check(f'validated, but {label}: no way on to Approve', (s['validation']['tested'], 'blueprint-onboard-continue-approve' in vids(s)), (False, False))
    check('the rollout is read on ?step=validate too', len(jq(STAGES['rollout']['dependsOn']['iterator'], {'step': 'validate', 'record': rec()})), 1)

    # --- the page, the reads, and nothing hard-coded
    flex = DOCS[('Flex', 'page-blueprint-onboard')]
    last = lambda st: [i['resourceRefId'] for i in tpl(flex, st, 'items')][-1]  # noqa: E731
    check('the page shows step 4 on ?step=approve, and only for a registered blueprint', (last(state()), last(state(record=None))), ('blueprint-onboard-approve', 'blueprint-onboard-register'))
    check('the card is one the page can mount', ('blueprint-onboard-approve' in [r['id'] for r in flex['spec']['resourcesRefs']['items']], 'cards' in flex['spec']['widgetData']['allowedResources']), (True, True))
    check('the rollout and the approver groups are read by LITERAL core paths (the read role is derived from them)',
          (STAGES['rollout']['path'], STAGES['approverSettings']['path'], STAGES['rollout']['verb'], STAGES['approverSettings']['verb']),
          ('/api/v1/namespaces/krateo-system/configmaps/blueprint-rollout', '/api/v1/namespaces/krateo-system/configmaps/blueprint-rollout-settings', 'GET', 'GET'))
    for n in ('rollout', 'approverSettings'):
        it = STAGES[n]['dependsOn']['iterator']
        check(f'{n} is read only on its steps, with a record', (len(jq(it, {'step': 'approve', 'record': rec()})), len(jq(it, {'step': 'validate', 'record': rec()})), jq(it, {'step': 'expose', 'record': rec()}), jq(it, {'step': 'approve'}), jq(it, {})), (1, 1 if n == 'rollout' else 0, [], [], []))
        check(f'{n} keeps going past a failure', (STAGES[n].get('continueOnError'), STAGES[n].get('errorKey')), (True, n + 'Error'))
    check('the approval is null off ?step=approve and with no record', (state(step='')['approval'], state(record=None)['approval']), (None, None))
    read = [k for k in DOCS if k[0] in ('Card', 'Form', 'Button', 'Alert', 'Descriptions', 'Steps') and k[1].startswith('blueprint-approve') or k == ('Card', 'blueprint-onboard-approve')]
    users = [k for k in read if '.approval' in json.dumps(DOCS[k]['spec'].get('widgetDataTemplate', [])) or k in (('Form', 'blueprint-approve-form'),)]
    check('every widget that reads `approval` declares username AND groups (snowplow injects them, the browser never sends them)',
          sorted(k[1] for k in users if sorted(DOCS[k]['spec'].get('identityContext') or []) != ['groups', 'username']), [])
    check('and there are such widgets', len(users) >= 8, True)
    check('no approve widget reads the viewer from anywhere but the dict', [k[1] for k in read if re.search(r'userinfo|jwt|token|localStorage', json.dumps(DOCS[k]), re.I)], [])
    check('"admins" is not written in any approve widget or in the state filter\'s approval (the groups are read)', [k[1] for k in read if 'admins' in json.dumps(DOCS[k])] + (['state'] if '"admins"' in RA['spec']['filter'] else []), [])
    chart_meta = yaml.safe_load(open(os.path.join(REPO, 'helm', 'blueprint-onboarding-page', 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.1'))['annotations']
    check('the blueprint-rollout floor is the first release whose guard checks chart.usage and approved.usage (0.2.98; the 0.2.97 guard has no unknown-key refusal, so it would store them unchecked)', chart_meta.get('krateo.io/requires-blueprint-rollout'), '>= 0.2.98')
    other = {s['name']: s for s in render('settingsNamespace=platform-settings')[('RESTAction', 'blueprint-onboard-state')]['spec']['api']}
    check('settingsNamespace overrides where the approver groups are read, and only that read', (other['approverSettings']['path'], other['rollout']['path'], other['record']['path'][:48]),
          ('/api/v1/namespaces/platform-settings/configmaps/blueprint-rollout-settings', STAGES['rollout']['path'], STAGES['record']['path'][:48]))
    check('the default is krateo-system, in values.yaml and not in the schema (an install must be able to override it)',
          (yaml.safe_load(open(os.path.join(REPO, 'helm', 'blueprint-onboarding-page', 'values.yaml')))['settingsNamespace'],
           'default' in json.load(open(os.path.join(REPO, 'helm', 'blueprint-onboarding-page', 'values.schema.json')))['properties']['settingsNamespace']), ('krateo-system', False))

    # --- why a test failed: one sentence per reason code, on the Approve card, for a Failed result of THIS digest only
    why = DOCS[('Alert', 'blueprint-approve-why')]
    FALLBACK = "The test failed for a reason this page doesn't describe yet. The reason code below is what the sandbox reported."
    failed = lambda code, digest=D1: state(rollout={f'{NAME}.last-test': 'Failed;run1;2026-12-05T09:41:00Z;' + code, f'{NAME}.tested-digest': digest})  # noqa: E731
    CODES = {
        'deadline-exceeded': 'The test ran out of time before it finished. Check that the blueprint becomes ready quickly in a sandbox, then test again.',
        'runner-failed': 'The test stopped without giving a reason. Test again. If it stops again, ask a platform admin to look at the run.',
        'reason-malformed': "The test failed, and the reason it reported can't be shown. Test again.",
        'verdict:fail': "The blueprint installed, but the test's verdict was a failure. Check how it behaves once it runs, then test again.",
        'verdict-unavailable': 'The blueprint installed, but the test reached no verdict. Test again.',
        'install:helm-failed': "The sandbox couldn't install the blueprint. Check that it installs with its default values, or with a sandbox-values.yaml, then publish a new version.",
        'install:not-ready:deployment/web': 'The blueprint installed, but deployment web never became ready. Check its image and settings, then publish a new version.',
        'preflight:name-mismatch': "The chart's name or version differs from what was registered. Register the version that matches the chart's Chart.yaml.",
        'preflight:not-a-chart': "The registered artifact isn't an application Helm chart: it's a library chart, or not a single Helm chart. Register an application chart.",
        'preflight:cluster-scoped:clusterrole/web-reader': "The chart contains an object that isn't limited to one namespace (clusterrole web-reader), or a CRD. The sandbox installs only namespaced objects. Remove it from the chart.",
        'preflight:foreign-namespace:configmap/kube-system/settings': 'The chart puts configmap settings in the namespace kube-system. The sandbox installs only into its own namespace. Remove the namespace from that object.',
        'preflight:networkpolicy:allow-all': "The blueprint ships a NetworkPolicy (allow-all); the sandbox doesn't install those. A blueprint that needs one can't be tested yet.",
        'preflight:sandbox-values:not-yaml': "The chart's sandbox-values.yaml isn't valid YAML. Fix it and publish a new version.",
        'preflight:sandbox-values:not-a-map': "The chart's sandbox-values.yaml must be a YAML map of keys to values, not a single value or a list. Fix it and publish a new version.",
        'preflight:sandbox-values:oversize': "The chart's sandbox-values.yaml is larger than 64 KiB. Make it smaller and publish a new version.",
        'preflight:sandbox-values:schema': "The values the sandbox uses don't match the chart's values.schema.json. Fix sandbox-values.yaml, or the chart's defaults if it has none, then publish a new version.",
        'preflight:pull:digest-not-found': 'The sandbox couldn\'t download the chart by its digest: it is missing, or it is private. Charts must be public to be tested.',
        'preflight:digest-moved': "This version now points to a different chart than the one registered, so the test can't vouch for what tenants would install. Publish the change as a new version and register it.",
        'verdict:cpu-limit,no-telemetry': "The blueprint installed, but the test's verdict was a failure: cpu-limit, no-telemetry.",
    }
    for code, sentence in CODES.items():
        r = failed(code)['approval']['testReason']
        check(f'reason {code}: its sentence, and the code as reported', (r or {}).get('sentence'), sentence)
        check(f'reason {code}: the code is carried as written', (r or {}).get('code'), code)
    check('every reason of the closed list has a sentence (the list of the doc, less the variable ones)', len(CODES), 19)
    for label, code in (('a missing part', 'install:not-ready:deployment'), ('an empty part', 'install:not-ready:/web'), ('an extra part', 'install:not-ready:deployment/web/x'),
                        ('a part that is not a name', 'preflight:cluster-scoped:Cluster Role/web'), ('foreign-namespace with two parts', 'preflight:foreign-namespace:configmap/settings'),
                        ('an empty networkpolicy name', 'preflight:networkpolicy:'), ('verdict with no words', 'verdict:'),
                        ('a code nobody knows', 'something-new:web')):
        r = failed(code)['approval']['testReason']
        check(f'{label} ({code}): the fallback sentence and the raw code', (r or {}).get('sentence'), FALLBACK)
        check(f'  the code is still shown', (r or {}).get('code'), code)
    markup = '<script>alert(1)</script> Please fix; now <b>bold</b>'
    r = failed(markup)['approval']['testReason']
    check('markup or free text: the fallback, and the text verbatim (it is drawn as text; a ";" inside it is kept)', (r['sentence'], r['code']), (FALLBACK, markup))
    check('the sentence never contains the reported text (nothing is pasted into it that the table does not name)', '<script>' in r['sentence'], False)
    long = 'x' * 500
    check('a long reason is cut to 200 characters', len(failed(long)['approval']['testReason']['code']), 200)
    check('a part of a name is filled in from the code, lowercase as written', failed('install:not-ready:statefulset/db-0')['approval']['testReason']['sentence'],
          'The blueprint installed, but statefulset db-0 never became ready. Check its image and settings, then publish a new version.')

    # only on Failed, and only for this digest
    check('Passed carries no reason', state()['approval']['testReason'], None)
    check('never tested carries no reason', state(rollout={})['approval']['testReason'], None)
    check('Failed with no reason field says nothing (nothing to say)', state(rollout={f'{NAME}.last-test': 'Failed;run1;2026-12-05T09:41:00Z', f'{NAME}.tested-digest': D1})['approval']['testReason'], None)
    check('Failed for ANOTHER digest says nothing (it is not this version\'s failure)', failed('runner-failed', digest=D2)['approval']['testReason'], None)
    check('Failed with an empty reason says nothing', failed('')['approval']['testReason'], None)
    check('Approve\'s checks are unchanged by a reason (a Failed test still blocks)', view(failed('runner-failed'))[1:], (False, "The sandbox test hasn't passed for this digest yet. Run the test, then approve."))
    s = failed('preflight:networkpolicy:allow-all')
    check('the card shows the box, after the facts and before the checks, on Failed only',
          ([i['resourceRefId'] for i in tpl(card, s, 'items')][:3], 'blueprint-approve-why' in ids(state())), (['blueprint-approve-gate', 'blueprint-approve-facts', 'blueprint-approve-why'], False))
    check('the box: a sentence and the reason code as a row of plain text', (tpl(why, s, 'description'), tpl(why, s, 'rows'), why['spec']['widgetData']['title'], why['spec']['widgetData']['type']),
          ("The blueprint ships a NetworkPolicy (allow-all); the sandbox doesn't install those. A blueprint that needs one can't be tested yet.", [{'label': 'Reason code', 'value': 'preflight:networkpolicy:allow-all'}], 'Why it failed', 'error'))
    check('the box shows markup as text: the row is the code, unchanged', tpl(why, failed(markup), 'rows'), [{'label': 'Reason code', 'value': markup}])
    check('Passed: the box is empty', (tpl(why, state(), 'description'), tpl(why, state(), 'rows')), ('', []))
    check('the box is a widget the card can mount', ('blueprint-approve-why' in [r['id'] for r in card['spec']['resourcesRefs']['items']], 'alerts' in card['spec']['widgetData']['allowedResources']), (True, True))

    # --- who may open the page: readerGroups and approverGroups, one Role, one binding, each group once
    def readers(*sets):
        d = render(*sets)
        roles = [k for k in d if k[0] == 'Role']
        binds = [d[k] for k in d if k[0] == 'RoleBinding']
        return roles, [[s['name'] for s in b['subjects']] for b in binds], [b['roleRef']['name'] for b in binds], [d[k]['rules'] for k in roles]

    roles, subj, refs, rules = readers()
    check('the defaults (readerGroups [admins] and approverGroups [admins]): admins bound exactly once', (len(roles), subj), (1, [['admins']]))
    check('the one Role is the page read: widgets get/list, restactions get', rules, [[{'apiGroups': ['widgets.templates.krateo.io'], 'resources': ['*'], 'verbs': ['get', 'list']}, {'apiGroups': ['templates.krateo.io'], 'resources': ['restactions'], 'verbs': ['get']}]])
    roles, subj, refs, _ = readers('json:readerGroups=[]', 'approverGroups={release-managers}')
    check('approverGroups only: they open the page, in the same Role', (len(roles), subj, refs), (1, [['release-managers']], ['read-blueprint-onboarding-pages']))
    roles, subj, refs, _ = readers('readerGroups={admins,ops}', 'json:approverGroups=[]')
    check('readerGroups only: unchanged', (len(roles), subj), (1, [['admins', 'ops']]))
    roles, subj, refs, _ = readers('readerGroups={admins}', 'approverGroups={release-managers}')
    check('both: the union, neither list replaces the other', (len(roles), sorted(sum(subj, []))), (1, ['admins', 'release-managers']))
    roles, subj, refs, _ = readers('readerGroups={admins,ops}', 'approverGroups={ops,admins,release-managers}')
    check('a group in both lists is bound once', sorted(sum(subj, [])), ['admins', 'ops', 'release-managers'])
    roles, subj, refs, _ = readers('json:readerGroups=[]', 'json:approverGroups=[]')
    check('both lists empty: no Role and no binding rather than a binding with no subjects', (roles, subj), ([], []))
    check('approverGroups has no schema default (an install must be able to override it), and values.yaml carries the default of blueprint-rollout, [admins]',
          ('default' in json.load(open(os.path.join(REPO, 'helm', 'blueprint-onboarding-page', 'values.schema.json')))['properties']['approverGroups'],
           yaml.safe_load(open(os.path.join(REPO, 'helm', 'blueprint-onboarding-page', 'values.yaml')))['approverGroups']), (False, ['admins']))

    for f in failures:
        print('FAIL', f)
    print(f'test-blueprint-approve: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
