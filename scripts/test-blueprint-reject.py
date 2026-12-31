#!/usr/bin/env python3
"""/blueprints/onboard, step 4: REJECT beside Approve, and what a rejection looks like afterwards, over the chart's OWN jq. Admin-only; the record guard (blueprint-rollout 0.2.171) is the authority.

WHAT IT PINS
  - Reject is offered to an approver (not the submitter) as `open` only when the platform's settings ConfigMap says it enforces rejecting (key `decide.reject` = "true"; the key is the blueprint-rollout chart's own
    statement and nobody sets it by hand). Without it (missing, anything else, or the settings unreadable) there is NO button and no error. The submitter's own view, while the platform enforces, greys it with a reason (`self`). A viewer who is not an approver gets no
    button at all, and neither does an approved version or a version already rejected. The ConfigMap's name is the chart value `settingsName` (default blueprint-rollout-settings).
  - The write is ONE merge PATCH of the record: rejected.by (the caller byte for byte), rejected.version and rejected.digest (the record's), rejected.at (stamped at click time), rejected.reason (the
    person's text, trimmed), always all five. The reason is 10 to 500 characters in the Form; the guard is the authority.
  - A rejection shows only when all five keys are present and rejected.digest is the digest the record carries now (chart.digest, or chart.archiveDigest). A stale or partial one shows nothing.
  - Submit again (same digest): ONE patch removing all five rejected.* keys (null), chart.by = the caller, chart.at stamped; never chart.version or chart.digest.
  - The rail's step 4 is grey with who and when while rejected; the header says which version was rejected; the approved version stays approved and in use (a line, only when one is approved).
WHAT THIS CANNOT TEST: the apiserver, the guard, the step-up popup (the frontend's rest action takes krateo:step-up-required, hooks/actionStepUp.ts), how the drawer is drawn.
Usage: test-blueprint-reject.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_src = open(os.path.join(HERE, 'test-blueprint-approve.py')).read()
_ns = {'__name__': 'approve_helpers', '__file__': os.path.join(HERE, 'test-blueprint-approve.py')}
exec(compile(_src[:_src.index('def main():')].replace("if __name__ == '__main__':\n    import _args\n    _args.check()", ''), 'approve-helpers', 'exec'), _ns)
for _k in ('DOCS', 'RA', 'STAGES', 'rec', 'state', 'jq', 'expr', 'tpl', 'render', 'NAME', 'D1', 'D2', 'SUBMITTER', 'VIEWER', 'failures', 'check', 'PASSED', 'CMAP'):
    globals()[_k] = _ns[_k]

REJ = {'rejected.by': 'grace', 'rejected.at': '2026-12-23T09:12:00Z', 'rejected.version': '1.4.2', 'rejected.digest': D1, 'rejected.reason': 'The ingress is open to the world.'}
ENF = {'approverGroups': '["admins"]', 'decide.reject': 'true'}
APPROVED_OLD = {'approved.by': 'alan', 'approved.at': '2026-12-01T10:00:00Z', 'approved.version': '1.4.0', 'approved.digest': D2, 'approved.metering': 'host'}


def mode(**kw):
    return state(**kw)['approval']['reject']


# --- who is offered what
check('an approver, not the submitter, the platform enforces rejecting: open', mode(settings=ENF), 'open')
check('the platform does not say it enforces rejecting (no decide.reject): no button, no error', mode(), 'none')
check('decide.reject other than "true": no button', (mode(settings={**ENF, 'decide.reject': 'false'}), mode(settings={**ENF, 'decide.reject': ''})), ('none', 'none'))
check('settings object unreadable (the read failed): no button', mode(settings=None), 'none')
check('the submitter, the platform enforces rejecting: greyed (self); not enforcing: no button', (mode(settings=ENF, username=SUBMITTER), mode(username=SUBMITTER)), ('self', 'none'))
check('not an approver: no button', mode(settings=ENF, groups=('devs',)), 'none')
check('approver groups unknown: no button', mode(settings={'decide.reject': 'true'}), 'none')
check('an approved version: no button', mode(settings=ENF, record=rec(approved={'approved.by': 'alan', 'approved.at': 't', 'approved.version': '1.4.2', 'approved.digest': D1, 'approved.metering': 'host'})), 'none')
check('an already rejected version: no button', mode(settings=ENF, record=rec(extra=REJ)), 'none')
check('a version waiting while another is approved: Reject is offered', mode(settings=ENF, record=rec(approved=APPROVED_OLD)), 'open')

# --- the Form
rf = DOCS[('Form', 'blueprint-reject-form')]
st = state(settings=ENF)
fd = rf['spec']['widgetData']
sch = fd['schema']['properties']['reason']
check('the reason is required, 10 to 500 characters, a textarea', (fd['schema']['required'], sch['minLength'], sch['maxLength'], [t['name'] for t in fd['textareas']]), (['reason'], 10, 500, ['reason']))
check('the write is one merge patch', fd['actions']['rest'][0]['headers'], ['Content-Type: application/merge-patch+json'])
check('the base carries the caller, the record\'s version and digest', tpl(rf, st, 'actions.rest[0].payload'), {'data': {'rejected.by': 'grace', 'rejected.version': '1.4.2', 'rejected.digest': D1}})
ov = {o['name']: o['value'] for o in fd['actions']['rest'][0]['payloadToOverride']}
check('the other two keys are overrides: the trimmed reason and the click-time stamp', sorted(ov), ['data["rejected.at"]', 'data["rejected.reason"]'])
check('the reason is trimmed', jq(expr(ov['data["rejected.reason"]']), {'json': {'reason': '  too open to the world \n'}}), 'too open to the world')
tm = rf['spec']['resourcesRefsTemplate'][0]
check('the target is the record, PATCH, offered only when open', (tm['template']['verb'], tm['template']['name'], jq(expr(tm['iterator']), st) != [], jq(expr(tm['iterator']), state()) != []), ('PATCH', '${ "blueprint-record-" + .name }', True, False))
check('five keys in all: three in the base, two overrides', len(tpl(rf, st, 'actions.rest[0].payload')['data']) + len(ov), 5)

# --- the approve form places at most one of the two buttons
af = DOCS[('Form', 'blueprint-approve-form')]
ids = lambda s: [t['template']['id'] for t in af['spec']['resourcesRefsTemplate'][1:] if jq(expr(t['iterator']), s) != []]  # noqa: E731
check('open / self each place exactly their own button, none places none (not enforcing: none)',
      (ids(st), ids(state(settings=ENF, username=SUBMITTER)), ids(state()), ids(state(settings=ENF, groups=('devs',)))), (['blueprint-reject-open'], ['blueprint-reject-self'], [], []))
check('Reject sits between Check again and Approve', af['spec']['widgetData']['buttonConfig']['extraRefIds'][:2], ['blueprint-approve-again', 'blueprint-reject-open'])
check('the greyed button says why, by key', [(DOCS[('Button', 'blueprint-reject-' + n)]['spec']['widgetData']['disabled'], DOCS[('Button', 'blueprint-reject-' + n)]['spec']['widgetData']['disabledReasonKey'].rsplit('.', 1)[1]) for n in ('self',)], [(True, 'reason-self')])
check('there is no greyed button for a platform that cannot enforce a rejection', ('Button', 'blueprint-reject-old') in DOCS, False)
check('the greyed buttons carry an empty `actions` (the Button reads it unconditionally)', [DOCS[('Button', 'blueprint-reject-' + n)]['spec']['widgetData'].get('actions') for n in ('self',)], [{}])
check('the open button opens the form in a drawer', DOCS[('Button', 'blueprint-reject-open')]['spec']['widgetData']['actions']['openDrawer'][0]['resourceRefId'], 'reject-form')

# --- what a rejection looks like
def rj(**kw):
    return state(step=kw.pop('step', 'approve'), **kw)['rejection']
check('all five and the record\'s digest: shown', rj(record=rec(extra=REJ)), {'by': 'grace', 'at': '2026-12-23T09:12:00Z', 'version': '1.4.2', 'digest': D1, 'reason': 'The ingress is open to the world.', 'approvedVersion': '', 'nextStep': 'approve'})
check('shown on any step, it is the record\'s', rj(record=rec(extra=REJ), step='sandbox') is not None, True)
check('a rejection of another digest is not shown (a new version was submitted)', rj(record=rec(digest=D2, extra=REJ)), None)
check('a partial set is not shown', [rj(record=rec(extra={k: v for k, v in REJ.items() if k != drop})) for drop in REJ], [None] * 5)
check('the approved version is named for the "stays approved" line', rj(record=rec(approved=APPROVED_OLD, extra=REJ))['approvedVersion'], '1.4.0')
check('no record, no rejection', rj(record=None), None)
httpsrec = rec(extra=REJ); httpsrec['data'].pop('chart.digest'); httpsrec['data']['chart.archiveDigest'] = D1; httpsrec['data']['chart.url'] = 'https://charts.example.com/repo/app'
check('an https chart is compared by archiveDigest', rj(record=httpsrec) is not None, True)

# --- the widgets of the rejected view
flex = DOCS[('Flex', 'page-blueprint-onboard')]
def placed(s):
    return [i['resourceRefId'] for i in tpl(flex, s, 'items')]
rs = state(settings=ENF, record=rec(approved=APPROVED_OLD, extra=REJ))
check('rejected, step 4: its header, the rail, the strip (Submit again is inside it), the approved-stays line; no Approve card', placed(rs),
      ['blueprint-rejected-header', 'blueprint-onboard-rail', 'blueprint-rejected', 'blueprint-rejected-stays'])
check('nothing approved: no stays line', 'blueprint-rejected-stays' in placed(state(settings=ENF, record=rec(extra=REJ))), False)
check('not rejected: the Approve card and the usual header', (placed(st)[0], placed(st)[2]), ('blueprint-onboard-header', 'blueprint-onboard-approve'))
check('rejected but on another step: the usual header', placed(state(step='sandbox', record=rec(extra=REJ)))[0], 'blueprint-onboard-header')
hd = DOCS[('PageHeader', 'blueprint-rejected-header')]
check('header: approved version arrow rejected version, subtitle params', (tpl(hd, rs, 'title'), tpl(hd, rs, 'subtitleParams')), (NAME + ' 1.4.0 → 1.4.2', {'approved': '1.4.0', 'version': '1.4.2'}))
check('header with nothing approved: says none', tpl(hd, state(settings=ENF, record=rec(extra=REJ)), 'subtitleParams')['approved'], 'none')
al = DOCS[('Alert', 'blueprint-rejected')]
check('the strip: who and which version in the title, the time and the reason word for word (one keyed line)', (tpl(al, rs, 'titleParams'), tpl(al, rs, 'descriptionKey'), tpl(al, rs, 'descriptionParams')),
      ({'version': '1.4.2', 'by': 'grace'}, 'app.blueprint-onboarding.reject.rejected-detail', {'at': '{moment:2026-12-23T09:12:00Z}', 'reason': 'The ingress is open to the world.'}))
rail = DOCS[('Steps', 'blueprint-onboard-rail')]
items = tpl(rail, rs, 'items')
check('rail: step 4 is grey with who and when', (items[3]['status'], items[3]['description']), ('wait', 'Rejected by grace · {moment:2026-12-23T09:12:00Z}'))
check('rail: step 4 of an unrejected version is as before', tpl(rail, st, 'items')[3]['status'], 'process')


# --- WHO REJECTED: only a caller who may patch the records (the mayDecide access stage) sees the name; everyone else sees that, when and why
mem = state(settings=ENF, record=rec(approved=APPROVED_OLD, extra={**REJ, 'rejected.by': 'zed.zed'}), step='approve', may=False)
check('without the right: the rejection is there, its name is not (not in the answer at all)', (mem['rejection']['version'], mem['rejection']['reason'], mem['rejection']['by'], 'zed.zed' in json.dumps(mem)), ('1.4.2', 'The ingress is open to the world.', '', False))
for lbl, m in (('no answer', None), ('a refused stage', {'allowed': False, 'evaluated': False}), ('an answer that is not an object', 'x')):
    check('the same with ' + lbl + ': no name', state(settings=ENF, record=rec(extra=REJ), step='approve', may=m)['rejection']['by'], '')
check('with the right: the name, as before', state(settings=ENF, record=rec(extra=REJ), step='approve', may=True)['rejection']['by'], 'grace')
check('the strip without the right: the title without the name, the date and the reason as one keyed sentence', (tpl(al, mem, 'titleKey'), al['spec']['widgetData']['description'], tpl(al, mem, 'descriptionKey'), tpl(al, mem, 'descriptionParams')),
      ('app.blueprint-onboarding.reject.rejected-title-anon', '', 'app.blueprint-onboarding.reject.rejected-why', {'date': '{date:2026-12-23T09:12:00Z}', 'reason': 'The ingress is open to the world.'}))
check('the strip with the right: unchanged', (tpl(al, rs, 'titleKey'), tpl(al, rs, 'descriptionKey')), ('app.blueprint-onboarding.reject.rejected-title', 'app.blueprint-onboarding.reject.rejected-detail'))
check('the rail without the right names nobody', 'by' in json.dumps(tpl(rail, mem, 'items')[3]) and 'grace' in json.dumps(tpl(rail, mem, 'items')[3]), False)

# --- Submit again
ag = DOCS[('Button', 'blueprint-rejected-again')]
pl = tpl(ag, rs, 'actions.rest[0].payload')['data']
check('Submit again: the five rejected keys removed, chart.by the caller, nothing about version or digest', pl,
      {'rejected.by': None, 'rejected.at': None, 'rejected.version': None, 'rejected.digest': None, 'rejected.reason': None, 'chart.by': 'grace'})
check('Submit again stamps chart.at at click time', [o['name'] for o in ag['spec']['widgetData']['actions']['rest'][0]['payloadToOverride']], ['data["chart.at"]'])
check('Submit again is offered only for a rejection and a caller with a name', (jq(expr(ag['spec']['resourcesRefsTemplate'][0]['iterator']), rs) != [], jq(expr(ag['spec']['resourcesRefsTemplate'][0]['iterator']), st) != []), (True, False))

check('Submit again sits inside the strip, at its end', (DOCS[('Alert', 'blueprint-rejected')]['spec']['widgetData']['actions'], [r['id'] for r in DOCS[('Alert', 'blueprint-rejected')]['spec']['resourcesRefs']['items']]), ([{'resourceRefId': 'blueprint-rejected-again'}], ['blueprint-rejected-again']))

# --- the other person was faster (picture 5): a refused Approve or Reject sets the page extra, and the page reads again
def lostst(extra, **kw):
    st_ = dict(kw)
    return jq(RA['spec']['filter'], {**_raw(**st_), 'lostRace': extra} if extra is not None else _raw(**st_))['lost']
def _raw(record='DEFAULT', settings='DEFAULT', username=VIEWER):
    d = {'name': NAME, 'step': 'approve', 'username': username, 'groups': ['admins'], 'record': rec() if record == 'DEFAULT' else record, 'rollout': CMAP(PASSED), 'approverSettings': CMAP(ENF if settings == 'DEFAULT' else settings), 'mayDecide': {'allowed': True, 'evaluated': True}}
    return d
check('Reject refused, the other person approved it first: who, which version and when', lostst('reject', record=rec(approved={'approved.by': 'alan.turing', 'approved.at': '2026-12-23T09:11:00Z', 'approved.version': '1.4.2', 'approved.digest': D1, 'approved.metering': 'host'})),
      {'which': 'ra', 'by': 'alan.turing', 'at': '2026-12-23T09:11:00Z', 'version': '1.4.2'})
check('Reject refused, the other person rejected it first', lostst('reject', record=rec(extra={**REJ, 'rejected.by': 'alan.turing'}))['which'] + lostst('reject', record=rec(extra={**REJ, 'rejected.by': 'alan.turing'}))['by'], 'rralan.turing')
check('Approve refused, the other person rejected it first', lostst('approve', record=rec(extra=REJ))['which'], 'ar')
check('Approve refused, the other person approved it first', lostst('approve', record=rec(approved={'approved.by': 'alan', 'approved.at': 't', 'approved.version': '1.4.2', 'approved.digest': D1, 'approved.metering': 'host'}))['which'], 'aa')
check('a refusal with no decision on the record says nothing of the kind (the Form\'s own error stands)', lostst('reject'), None)
check('no refusal (no extra), nothing is said, even when a decision exists', lostst(None, record=rec(extra=REJ)), None)
check('an extra of another value is ignored', lostst('x', record=rec(extra=REJ)), None)
check('an approval of an OLDER digest is not a decision on this one', lostst('reject', record=rec(approved=APPROVED_OLD)), None)
LA = DOCS[('Alert', 'blueprint-reject-lost')]
lst = _raw(record=rec(extra=REJ))
check('the line carries the four texts by one key and names who, which version and when', (tpl(LA, jq(RA['spec']['filter'], {**lst, 'lostRace': 'reject'}), 'titleParams'), LA['spec']['widgetData']['titleKey'].rsplit('.', 1)[1]),
      ({'which': 'rr', 'version': '1.4.2', 'by': 'grace', 'at': '{moment:2026-12-23T09:12:00Z}'}, 'lost'))
APP = {'approved.by': 'alan', 'approved.at': '2026-12-23T09:12:00Z', 'approved.version': '1.4.2', 'approved.digest': D1, 'approved.metering': 'host'}
lt = lambda approved: (lambda ans: (tpl(LA, ans, 'titleKey'), tpl(LA, ans, 'titleParams')))(jq(RA['spec']['filter'], {**_raw(record=rec(approved=approved)), 'lostRace': 'approve'}))  # noqa: E731
check('a decision with a time uses the message with the time', lt(APP)[0], 'app.blueprint-onboarding.reject.lost')
# A rejection is only read with all five of its keys, so its time is never empty; an approval is read without one (an older record).
check('an approval whose time the record does not hold uses the message without one, and carries no `at` (never a raw {moment:})',
      (lt({**APP, 'approved.at': ''})[0], 'at' in lt({**APP, 'approved.at': ''})[1], lt({**APP, 'approved.at': ''})[1]['by']), ('app.blueprint-onboarding.reject.lost-no-time', False, 'alan'))
check('the English literal of the line reads "on {at}" in all four variants', LA['spec']['widgetData']['title'].count(', on {at}.'), 4)
fl = lambda extra, **kw: [i['resourceRefId'] for i in tpl(flex, jq(RA['spec']['filter'], {**_raw(**kw), **({'lostRace': extra} if extra else {})}), 'items')]  # noqa: E731
check('the line stands under the rail, above the view of the decision, only after a refusal that found one',
      (fl('reject', record=rec(extra=REJ))[:3], 'blueprint-reject-lost' in fl(None, record=rec(extra=REJ)), 'blueprint-reject-lost' in fl('reject')), (['blueprint-rejected-header', 'blueprint-onboard-rail', 'blueprint-reject-lost'], False, False))
check('both Forms set the extra when the write fails; the Flex and the line read it as a key extra',
      ([DOCS[('Form', n)]['spec']['widgetData']['actions']['rest'][0]['onErrorSetExtras'] for n in ('blueprint-approve-form', 'blueprint-reject-form')], 'lostRace' in flex['spec']['keyExtras'], 'lostRace' in LA['spec']['keyExtras']),
      ([{'lostRace': 'approve'}, {'lostRace': 'reject'}], True, True))

# --- what the person reads when the write is refused (the action's `errorMessage`, over the response's message), for Reject and for Approve
# The step-up dialog is the frontend's: it opens only on a 403 whose message starts `krateo:step-up-required`, and the rest action takes that by itself, never reaching `errorMessage`.
# What reaches it is a refusal that came AFTER the level was met (or without one): the guard's own words from its `blueprint-rollout:` prefix on, never the admission wrapper's.
REFUSALS = (
    ('a refusal without the level, wrapped by the admission policy',
     'admission webhook "krateo-blueprint-rollout.krateo.io" denied the request: blueprint-rollout: only rollout approvers can decide on a blueprint version.',
     'blueprint-rollout: only rollout approvers can decide on a blueprint version.'),
    ('somebody was faster, a refusal naming the decision already on the record',
     'admission webhook "krateo-blueprint-rollout.krateo.io" denied the request: blueprint-rollout: my-bp: this version already has a decision.',
     'blueprint-rollout: my-bp: this version already has a decision.'),
    ('somebody was faster, the apiserver\'s own conflict (a 409), kept as it is',
     'Operation cannot be fulfilled on configmaps "blueprint-record-my-bp": the object has been modified; please apply your changes to the latest version and try again',
     'Operation cannot be fulfilled on configmaps "blueprint-record-my-bp": the object has been modified; please apply your changes to the latest version and try again'),
    ('a 403 from somewhere else (no guard prefix): kept as it is, nothing invented',
     'forbidden: User "grace" cannot patch resource "configmaps"', 'forbidden: User "grace" cannot patch resource "configmaps"'),
    ('a message that only mentions the guard inside a longer name is not cut there',
     'my-blueprint-rollout: not the guard', 'my-blueprint-rollout: not the guard'),
    ('the step-up request itself (the frontend takes it before this text): never rewritten into something else',
     'krateo:step-up-required capability=blueprint.record.decide', 'krateo:step-up-required capability=blueprint.record.decide'),
    ('no message at all', None, ''),
)
for form in ('blueprint-reject-form', 'blueprint-approve-form'):
    em = DOCS[('Form', form)]['spec']['widgetData']['actions']['rest'][0]['errorMessage']
    for label, msg, want in REFUSALS:
        got = jq(expr(em), {'response': ({'message': msg} if msg is not None else {})})
        check(f'{form}: {label}', got, want)
check('both Forms are refused as a 409 and as a guard refusal alike: one extra tells the page to read again and say who',
      [DOCS[('Form', n)]['spec']['widgetData']['actions']['rest'][0]['onErrorSetExtras']['lostRace'] for n in ('blueprint-approve-form', 'blueprint-reject-form')], ['approve', 'reject'])

# --- the settings name is a chart value
alt = render('settingsName=platform-rollout-settings')
check('the settings ConfigMap is named by the chart value settingsName', ({s['name']: s for s in alt[('RESTAction', 'blueprint-onboard-state')]['spec']['api']}['approverSettings']['path'].rsplit('/', 1)[1], STAGES['approverSettings']['path'].rsplit('/', 1)[1]),
      ('platform-rollout-settings', 'blueprint-rollout-settings'))

if failures:
    print('FAILED: blueprint reject -', len(failures), 'failure(s)')
    for f in failures:
        print(' ', f)
    sys.exit(1)
print('ok: blueprint reject (0 failure(s))')
