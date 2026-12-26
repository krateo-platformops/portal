#!/usr/bin/env python3
"""Update and Install of a version that is WAITING for approval here: the platform does not refuse it (the contract policy only matches the record's version to the definition's), so the
confirmation says it, in one sentence, and only when a record exists and exactly this version is its (unapproved) submission. No record, nothing: a platform without approvals is not told about it.

WHAT IT PINS
  - the one rule, `waitingApproval($rd; $version)`, stands byte for byte in marketplace-page (_approved.tpl) and blueprints-page (_approved.tpl, a COPIED FROM copy of the marketplace file);
  - the rule over the cases: no record, another version, approved at this digest (oci and https), approved at an older digest, never approved;
  - Update: the Versions card and the header place the WAITING variant of the button (with the confirmation, by key, with the version) only when state `latestWaiting` is true, the plain one otherwise (which has none);
  - Install: the form picks `submit-waiting` (the plain write plus the confirmation) only for a plain install of a waiting version; a projected one keeps its own.
WHAT THIS CANNOT TEST: the apiserver or Kyverno, and how the dialog is drawn. Usage: test-blueprint-waiting-confirm.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json, os, re, shutil, subprocess, sys, tempfile
import yaml

HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)
failures = []
def check(label, got, want):
    if got != want: failures.append(f'{label}: {got!r} != {want!r}')

def define(chart, f):
    s = open(os.path.join(REPO, 'helm', chart, 'templates', f)).read()
    m = re.search(r'\{\{- define "portal\.waitingApprovalDefs" -\}\}(.*?)\{\{- end -\}\}', s, re.S)
    return m.group(1)
A, B = define('marketplace-page', '_approved.tpl'), define('blueprints-page', '_approved.tpl')
check('the rule is the same text in both charts', A, B)

def jq(program, data):
    p = subprocess.run(['jq', '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if p.returncode: raise RuntimeError(p.stderr[:300])
    return json.loads(p.stdout)
def waits(rd, v): return jq(A + ' waitingApproval(.; "%s")' % v, rd)
D1, D2 = 'sha256:' + 'a' * 64, 'sha256:' + 'b' * 64
rec = lambda **k: dict({'chart.version': '1.4.0', 'chart.digest': D1}, **k)  # noqa: E731
check('no record: not waiting (nothing is said)', waits({}, '1.4.0'), False)
check('the record holds another version: not waiting for this one', waits(rec(), '1.3.0'), False)
check('submitted, never approved: waiting', waits(rec(), '1.4.0'), True)
check('approved at this digest: not waiting', waits(rec(**{'approved.by': 'alan', 'approved.digest': D1}), '1.4.0'), False)
check('approved at an older digest: waiting', waits(rec(**{'approved.by': 'alan', 'approved.digest': D2}), '1.4.0'), True)
check('approved.digest without approved.by is no approval: waiting', waits(rec(**{'approved.digest': D1}), '1.4.0'), True)
check('an https chart is compared by archiveDigest', (waits({'chart.version': '1.4.0', 'chart.archiveDigest': D1, 'approved.by': 'a', 'approved.digest': D1}, '1.4.0'), waits({'chart.version': '1.4.0', 'chart.archiveDigest': D1, 'approved.by': 'a', 'approved.digest': D2}, '1.4.0')), (False, True))

def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c'); shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
        meta = os.path.join(dst, 'Chart.yaml'); text = open(meta).read().replace('CHART_VERSION', '0.0.1'); open(meta, 'w').write(text)
        d = subprocess.run(['helm', 'template', 'rel', dst], capture_output=True, text=True)
        if d.returncode: raise SystemExit('helm template failed: ' + d.stderr[:400])
    return {(x['kind'], x['metadata']['name']): x for x in yaml.safe_load_all(d.stdout) if x}
BP, MP = render('blueprints-page'), render('marketplace-page')
def tpl(doc, state, path):
    for t in doc['spec'].get('widgetDataTemplate', []):
        if t['forPath'] == path: return jq(t['expression'].strip()[2:-1], state)
    raise KeyError(path)

for base in ('latest', 'header'):
    plain, wait = BP[('Button', f'blueprint-detail-update-{base}')], BP[('Button', f'blueprint-detail-update-{base}-waiting')]
    pa, wa = plain['spec']['widgetData']['actions']['rest'][0], wait['spec']['widgetData']['actions']['rest'][0]
    check(f'update {base}: the plain button has no confirmation of its own', 'confirmation' not in pa, True)
    check(f'update {base}: the waiting one says it, by key', (wa['confirmation']['messageKey'], wa['confirmation']['okLabelKey'], wa['confirmation']['titleKey']), ('app.blueprints.update.waiting-message', 'app.blueprints.update.waiting-ok', 'app.blueprints.update.waiting-title'))
    check(f'update {base}: the waiting one is otherwise the same write', ({k: v for k, v in wa.items() if k != 'confirmation'}, wait['spec']['widgetData']['label']), ({k: v for k, v in pa.items()}, plain['spec']['widgetData']['label']))
    check(f'update {base}: the version rides in the confirmation', (tpl(wait, {'latestVersion': '1.4.0'}, 'actions.rest[0].confirmation.messageParams'), tpl(wait, {'latestVersion': '1.4.0'}, 'actions.rest[0].confirmation.titleParams')), ({'version': '1.4.0'}, {'version': '1.4.0'}))
hdr = BP[('Flex', 'blueprint-detail-actions')]
st = {'updateAvailable': True, 'may': {'update': True}, 'definitionAlert': None}
pick = lambda s: [i['resourceRefId'] for i in tpl(hdr, s, 'items') if 'update' in i['resourceRefId']]  # noqa: E731
check('header: the waiting variant only when the newest version waits', (pick(dict(st, latestWaiting=True)), pick(dict(st, latestWaiting=False)), pick(st)), (['blueprint-detail-update-header-waiting'], ['blueprint-detail-update-header'], ['blueprint-detail-update-header']))
card = BP[('Flex', 'blueprint-detail-update-actions')]
cp = lambda s: [i['resourceRefId'] for i in tpl(card, s, 'items')]  # noqa: E731
check('Versions card: the same', (cp({'latestWaiting': True}), cp({})), (['blueprint-detail-update-latest-waiting', 'blueprint-detail-update-preview'], ['blueprint-detail-update-latest', 'blueprint-detail-update-preview']))
check('both variants are declared where they are placed', ({r['id'] for r in hdr['spec']['resourcesRefs']['items']} >= {'blueprint-detail-update-header', 'blueprint-detail-update-header-waiting'}, {r['id'] for r in card['spec']['resourcesRefs']['items']} >= {'blueprint-detail-update-latest', 'blueprint-detail-update-latest-waiting'}), (True, True))

# Install
form = MP[('Form', 'blueprint-install')]
acts = {a['id']: a for a in form['spec']['widgetData']['actions']['rest']}
check('install: submit has no confirmation, submit-waiting has it, by key', ('confirmation' in acts['submit'], acts['submit-waiting']['confirmation']['messageKey']), (False, 'app.marketplace.install.waiting-message'))
check('install: submit-waiting is the plain write', ({k: v for k, v in acts['submit-waiting'].items() if k not in ('id', 'confirmation')}, ), ({k: v for k, v in acts['submit'].items() if k != 'id'}, ))
sub = lambda s: tpl(form, s, 'submitActionId')  # noqa: E731
check('install: the action is picked from `waiting` and `projection`', (sub({'projection': None, 'waiting': {'version': '1.4.0'}}), sub({'projection': None, 'waiting': None}), sub({'projection': {'x': 1}, 'waiting': {'version': '1.4.0'}})), ('submit-waiting', 'submit', 'submit-projected'))
fp = {t['forPath'] for t in form['spec']['widgetDataTemplate']}
check('install: the waiting action gets the same two fills as submit, and its version', {'actions.rest[2].successMessageKey', 'actions.rest[2].payloadToOverride[2].value', 'actions.rest[2].confirmation.messageParams'} <= fp, True)
ra = MP[('RESTAction', 'blueprint-install-formdef')]['spec']
check('install: the records are read as the caller, tolerating a refusal', [(s['name'], s.get('continueOnError')) for s in ra['api'] if s['name'] == 'records'], [('records', True)])
check('install: the answer carries `waiting`', 'waiting:' in ra['filter'] and 'waitingApproval(' in ra['filter'], True)
dd = BP[('RESTAction', 'blueprint-detail')]['spec']['filter']
check('blueprint-detail: the state carries latestWaiting, only for a record that was read', 'latestWaiting: ($recState == "found"' in dd, True)

if failures:
    print('FAILED: blueprint waiting confirm -', len(failures), 'failure(s)')
    for f in failures: print(' ', f)
    sys.exit(1)
print('ok: blueprint waiting confirm (0 failure(s))')
