#!/usr/bin/env python3
"""
test-incident-next-step — the incident page's "Next step" line and the rule that decides Delete incident.

WHAT IT GUARDS. The header of /incidents/{ns}/{name} says the one thing to do in the incident's state
(incident-detail .nextStepKey, shown by flex.incident-detail-header-block as the Markdown widget
incident-next-step-<key>), and the "⋯" menu offers Delete incident (.canDiscard) except while the alert
still fires on an Open incident, where deleting it would only open the next one.

  - Analyzing: wait for the analysis · Open with a fix to apply: review and apply, with the link to How to fix ·
    a stale fix, a pending re-analysis, an applied fix awaiting verification: wait · Open with no fix, or by a
    person: close it when the problem is gone · Verifying: nothing to click · Resolved: close it to finish (Verified: Close) · Closed: no line.
  - Delete incident: shown for Open with the alert OK or gone, for Verifying, Resolved and Closed even while the
    alert fires; hidden for Open while the alert fires (state ALERT).
  - every key the line can name has a widget, and each widget's text is the catalog key's English.

HOW. As test-incident-reanalyze: helm/portal is rendered and incident-detail is resolved over fixtures.
Usage: test-incident-next-step.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',), positionals=1)
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tir = _load('tir', 'test-incident-reanalyze.py')
tpr, tbi, NS, expect = tir.tpr, tir.tbi, tir.NS, tir.expect
APPLY_ACTION = {'verb': 'patch', 'apiVersion': 'apps/v1', 'resource': 'deployments', 'name': 'snowplow',
                'namespace': 'krateo-system', 'payload': {'spec': {'replicas': 2}}}


def alert(state):
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Alert',
            'metadata': {'name': 'sre-probe-failing', 'namespace': NS}, 'status': {'state': state}}


def build(name, state='Open', alert_state=None, apply_action=None, script_apply=True, spec_reanalysis=None,
          applied=False, human=False, stale=False, error=None):
    inc = tir.incident(name, state=state, spec_reanalysis=spec_reanalysis)
    fix = inc['status']['howToFix']
    if apply_action:
        fix['applyAction'] = apply_action
    if not script_apply:
        fix.pop('apply')
    if applied:
        inc['spec']['applied'] = True
    if error:
        inc['status']['error'] = error
        for k in ('howToFix', 'rootCause'):
            inc['status'].pop(k, None)
    if human:
        inc['metadata']['labels']['observability.krateo.io/analysis'] = 'human'
    if stale:
        inc['status']['conditions'].append({'type': 'ApplyActionStale', 'status': 'True', 'message': 'gone'})
    return inc, (alert(alert_state) if alert_state else 'ERROR:alerts "sre-probe-failing" not found')


def run(chart, inc, al, label):
    ex = {'name': inc['metadata']['name'], 'namespace': NS}
    return tpr.resolved(chart, 'incident-detail', {'incident': inc, 'incidents': {'items': [inc]},
                                                    'incidentApplies': 'ERROR:the server could not find the requested resource',
                                                    'alert': al} | {'accessPatch': {'allowed': True}, 'accessDelete': {'allowed': True}, 'accessRun': {'allowed': True}, 'accessCreateAlert': {'allowed': True}}, ex)


# (label, builder kwargs, nextStepKey)
NEXT = [
    ('Analyzing', dict(state='Analyzing'), 'analyzing'),
    ('Open, a fix to apply as one write', dict(apply_action=APPLY_ACTION), 'apply'),
    ('Open, a fix that is only a script', dict(), 'apply'),
    ('Open, a stale fix', dict(apply_action=APPLY_ACTION, stale=True), 'stale'),
    ('Open, a re-analysis waits', dict(spec_reanalysis={'feedback': ''}), 'reanalysis'),
    ('Open, applied by hand', dict(applied=True), 'applied'),
    ('Open, no fix at all', dict(script_apply=False), 'no-fix'),
    ('Open, the analysis failed', dict(error='the model timed out'), 'analysis-failed'),  # nothing to read: re-run or close
    ('Closed by alert-provider after a failed analysis', dict(state='Closed', error='the model timed out'), ''),
    ('Open, for a person', dict(human=True, script_apply=False), 'by-person'),
    ('Verifying', dict(state='Verifying'), 'verifying'),
    ('Resolved', dict(state='Resolved'), 'resolved'),  # its text says: close it to finish
    ('Closed', dict(state='Closed'), ''),
]

DELETE = [
    ('Open, alert firing', dict(state='Open', alert_state='ALERT'), False),
    ('Open, alert OK', dict(state='Open', alert_state='OK'), True),
    ('Open, alert pending', dict(state='Open', alert_state='PENDING'), True),
    ('Open, alert gone', dict(state='Open'), True),
    ('Verifying, alert firing', dict(state='Verifying', alert_state='ALERT'), True),
    ('Resolved, alert firing', dict(state='Resolved', alert_state='ALERT'), True),
    ('Closed, alert firing', dict(state='Closed', alert_state='ALERT'), True),
]


def check_next_step_per_state(chart):
    f = []
    for label, kw, want in NEXT:
        inc, al = build('ns-1', **kw)
        out = run(chart, inc, al, label)
        expect(f, f'{label}: nextStepKey', out['nextStepKey'], want)
        ex = {'name': 'ns-1', 'namespace': NS}
        block = tbi.resolved_widget(chart, 'Flex', 'incident-detail-header-block', out, ex, f'{label}: header block')['spec']['widgetData']['items']
        ids = [i['resourceRefId'] for i in block]
        if want == 'apply':
            p = tbi.resolved_widget(chart, 'Markdown', 'incident-next-step-apply', out, {}, label)['spec']['widgetData']['markdownParams']
            expect(f, f'{label}: which step of how many, and what Apply does', p,
                   {'n': 2, 'total': 4, **({'word': 'update', 'obj': '`deployments/snowplow`', 'scope': 'namespaced', 'nsName': '`krateo-system`'} if kw.get('apply_action') else {'word': 'none', 'obj': '', 'scope': 'cluster', 'nsName': ''})})
        expect(f, f'{label}: the header shows its line, or none',
               [i for i in ids if i.startswith('incident-next-step-')], [f'incident-next-step-{want}'] if want else [])
    return f


def check_every_key_has_its_widget(chart):
    f = []
    keys = {k for _, _, k in NEXT if k}
    docs = {d['metadata']['name']: d for d in chart.docs if d['kind'] == 'Markdown' and d['metadata']['name'].startswith('incident-next-step-')}
    expect(f, 'one Markdown per key', sorted(docs), sorted(f'incident-next-step-{k}' for k in keys))
    for k in keys:
        wd = docs[f'incident-next-step-{k}']['spec']['widgetData']
        expect(f, f'{k}: catalog key', wd.get('markdownKey'), 'app.incidents.next.' + {'resolved': 'verified', 'apply': 'apply-step'}.get(k, k))
        expect(f, f'{k}: an English literal that opens with the label', wd.get('markdown', '').startswith('**Next step** · '), True)
    apply_md = docs['incident-next-step-apply']['spec']['widgetData']['markdown']
    expect(f, 'apply links to the How to fix card', '(#incident-how-to-fix)' in apply_md, True)
    card = next(d for d in chart.docs if d['kind'] == 'Card' and d['metadata']['name'] == 'incident-sec-remediation-card')
    expect(f, 'and the card carries that anchor', card['spec']['widgetData']['anchorId'], 'incident-how-to-fix')
    header = next(d for d in chart.docs if d['kind'] == 'Flex' and d['metadata']['name'] == 'incident-detail-header-block')
    refs = {r['id'] for r in header['spec']['resourcesRefs']['items']}
    expect(f, 'the header block can reach every one', sorted(r for r in refs if r.startswith('incident-next-step-')), sorted(docs))
    return f


def check_delete_not_while_the_alert_fires(chart):
    f = []
    for label, kw, want in DELETE:
        inc, al = build('del-1', **kw)
        out = run(chart, inc, al, label)
        expect(f, f'{label}: canDiscard', out['canDiscard'], want)
        ex = {'name': 'del-1', 'namespace': NS}
        menu = tbi.resolved_widget(chart, 'Dropdown', 'incident-detail-more', out, ex, f'{label}: menu')['spec']['widgetData']['items']
        # The menu also holds "Close without verifying" while the incident has not verified (Open, Verifying), so it is there for those.
        unverified = kw.get('state') in ('Open', 'Verifying')
        expect(f, f'{label}: the menu', [i['resourceRefId'] for i in menu], (['incident-detail-close'] if unverified else []) + (['incident-detail-discard'] if want else []))
        acts = tbi.resolved_widget(chart, 'Flex', 'incident-detail-actions', out, ex, f'{label}: actions')['spec']['widgetData']['items']
        expect(f, f'{label}: the "⋯" button', 'incident-detail-more' in [i['resourceRefId'] for i in acts], want or unverified)
    return f


def check_delete_says_what_it_does(chart):
    f = []
    b = next(d for d in chart.docs if d['kind'] == 'Button' and d['metadata']['name'] == 'incident-detail-discard')
    wd = b['spec']['widgetData']
    expect(f, 'the label', (wd['label'], wd['labelKey']), ('Delete incident', 'app.incidents.detail.delete'))
    act = wd['actions']['rest'][0]
    expect(f, 'it is a DELETE that asks first', (act.get('requireConfirmation'), 'confirmation' in act), (True, True))
    conf = act['confirmation']
    expect(f, 'the confirmation is keyed', sorted(k for k in conf if k.endswith('Key')), ['messageKey', 'okLabelKey', 'titleKey'])
    expect(f, 'and says the alert is not changed', 'alert is not changed' in conf['message'], True)
    # It names the incident, in the alert's item (data, not the translated sentence).
    inc, al = build('named-1', alert_state='OK')
    out = run(chart, inc, al, 'named')
    named = tbi.resolved_widget(chart, 'Button', 'incident-detail-discard', out, {'name': 'named-1', 'namespace': NS}, 'named: delete')['spec']['widgetData']
    alert_box = named['actions']['rest'][0]['confirmation']['alert']
    expect(f, 'the confirmation names this incident', (alert_box['type'], alert_box['messageKey'], alert_box['items']),
           ('warning', 'app.incidents.delete.confirm-alert', [{'label': f'named-1 · {NS}'}]))
    expect(f, 'the person types the incident\'s name before OK turns on', named['actions']['rest'][0]['confirmation'].get('typeToConfirm'), {'value': 'named-1'})
    return f


def check_close_is_a_step_of_its_own(chart):
    """Close is the step after Verify in How to fix, with its button once the verify script has passed (the incident is Resolved).
    An incident that never verified can still be closed, from the "⋯" menu, as "Close without verifying"; a Closed one cannot be
    closed again. Close is never in the header row."""
    f = []
    # (label, state, in the step, in the menu)
    for label, kw, in_step, in_menu in (('Open', dict(state='Open'), False, True), ('Verifying', dict(state='Verifying'), False, True),
                                        ('Resolved', dict(state='Resolved'), True, False), ('Closed', dict(state='Closed'), False, False)):
        inc, al = build('cl-1', **kw)
        out = run(chart, inc, al, label)
        ex = {'name': 'cl-1', 'namespace': NS}
        expect(f, f'{label}: canClose (applies unless Closed)', out['canClose'], kw['state'] != 'Closed')
        expect(f, f'{label}: verified closes in the step, unverified from the menu, never both', (out['canCloseVerified'], out['canCloseUnverified']), (in_step, in_menu))
        acts = tbi.resolved_widget(chart, 'Flex', 'incident-detail-actions', out, ex, f'{label}: actions')['spec']['widgetData']['items']
        expect(f, f'{label}: no Close in the header row', [i['resourceRefId'] for i in acts if i['resourceRefId'] in ('incident-detail-close', 'incident-rem-close')], [])
        menu = tbi.resolved_widget(chart, 'Dropdown', 'incident-detail-more', out, ex, f'{label}: menu')['spec']['widgetData']['items']
        expect(f, f'{label}: "Close without verifying" in the menu', 'incident-detail-close' in [i['resourceRefId'] for i in menu], in_menu)
        step = tbi.resolved_widget(chart, 'Flex', 'incident-rem-step-3', out, ex, f'{label}: close step')['spec']['widgetData']['items']
        expect(f, f'{label}: the Close step shows its sentence, and its button only once verified', [i['resourceRefId'] for i in step],
               ['incident-rem-step-md-3'] + (['incident-rem-close'] if in_step else []))
        md = tbi.resolved_widget(chart, 'Markdown', 'incident-rem-step-md-3', out, ex, f'{label}: close step text')['spec']['widgetData']
        expect(f, f'{label}: the step says where the incident is', (md['markdownKey'], md['markdownParams']),
               ('app.incidents.fix-step.close-body', {'state': {'Resolved': 'resolved', 'Closed': 'closed'}.get(kw['state'], 'other')}))
        expect(f, f'{label}: no claim of an automatic close in the sentence', 'on its own' in md['markdown'] or 'after 24' in md['markdown'], False)
    # The two buttons are the same write and the same role (dismiss: it closes, deletes nothing); only the label says whether it verified.
    step_btn = next(d for d in chart.docs if d['kind'] == 'Button' and d['metadata']['name'] == 'incident-rem-close')['spec']['widgetData']
    menu_btn = next(d for d in chart.docs if d['kind'] == 'Button' and d['metadata']['name'] == 'incident-detail-close')['spec']['widgetData']
    expect(f, 'the step\'s button is Close, a dismiss outline like the menu\'s, which says it closes without verifying',
           ((step_btn['label'], step_btn['labelKey'], step_btn.get('intent'), step_btn.get('type')), (menu_btn['label'], menu_btn['labelKey'], menu_btn.get('intent'), menu_btn.get('type'))),
           (('Close', 'app.incidents.detail.close', 'dismiss', None), ('Close without verifying', 'app.incidents.detail.close-unverified', 'dismiss', None)))
    expect(f, 'both write the same patch and ask first, in the same words', (step_btn['actions']['rest'][0]['payload'], step_btn['actions']['rest'][0]['confirmation']),
           (menu_btn['actions']['rest'][0]['payload'], menu_btn['actions']['rest'][0]['confirmation']))
    return f


def check_severity_in_the_header(chart):
    """The header says the incident's severity beside its state; an incident that carries none (or a word the
    portal does not know) shows no severity pill at all: never Low for an absent one, and no "Not set" pill."""
    f = []
    K = 'app.incidents.severity.'
    for label, sev, want in (('Critical', 'Critical', ('Critical', K + 'critical', 'red')), ('High', 'High', ('High', K + 'high', 'orange')),
                             ('Medium', 'Medium', ('Medium', K + 'medium', 'blue')), ('Low', 'Low', ('Low', K + 'low', 'gray')),
                             ('absent', None, None), ('an unknown word', 'Urgent', None)):
        inc, al = build('sev-1')
        if sev is not None:
            inc['status']['severity'] = sev
        out = run(chart, inc, al, label)
        tags = out['headerTags']
        expect(f, f'{label}: the state pill is first', [t['label'] for t in tags][0], 'Open')
        if want is None:
            expect(f, f'{label}: the state pill alone', len(tags), 1)
        else:
            expect(f, f'{label}: then the severity tag', (tags[1]['label'], tags[1]['labelKey'], tags[1]['color']), want)
            expect(f, f'{label}: exactly two tags', len(tags), 2)
    return f


CHECKS = [check_next_step_per_state, check_every_key_has_its_widget, check_delete_not_while_the_alert_fires,
          check_delete_says_what_it_does, check_close_is_a_step_of_its_own, check_severity_in_the_header]


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    chart = tbi.Chart(tbi.render(args[0]) if args else tbi.render_portal_and_pages())
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed (jq; resolved widgets {"validated" if crds_dir else "NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
