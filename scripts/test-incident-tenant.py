#!/usr/bin/env python3
"""
test-incident-tenant: the incident page for a person who may only VIEW it, and the link to the composition it is about.

WHAT IT GUARDS.
  - WHAT THE CALLER MAY DO is an access review as the caller per verb (patch, delete on the incident, create incidentapplies), never a
    role name: a viewer sees Ask Agentiko and nothing that changes the incident (no Re-analyse, Close, Discard, Run apply); an owner sees
    them; an unanswered review leaves them out (fail closed);
  - THE COMPOSITION LINK comes from the incident's own krateo.io/composition-{namespace,name,kind,group,resource} labels (all or none),
    else from the Alert the incident names, in the same namespace; with neither there is no link at all, and `-apigroup` is never read;
    it links only to a composition in the incident's own namespace; its route names the kind and the group/version the API's discovery
    document served for that group.
Usage: test-incident-tenant.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tre = _load('tre', 'test-incident-reanalyze.py')
tpr, tbi, NS, expect = tre.tpr, tre.tbi, tre.NS, tre.expect
TENANT = 'team-a'
LABELS = {'krateo.io/composition-namespace': TENANT, 'krateo.io/composition-name': 'web-app', 'krateo.io/composition-kind': 'WebApp',
          'krateo.io/composition-group': 'composition.krateo.io', 'krateo.io/composition-resource': 'webapps'}
DISCOVERY = {'kind': 'APIGroup', 'name': 'composition.krateo.io', 'preferredVersion': {'groupVersion': 'composition.krateo.io/v1-2-3', 'version': 'v1-2-3'},
             'versions': [{'groupVersion': 'composition.krateo.io/v1-2-3', 'version': 'v1-2-3'}]}
WIDGETS = (('Flex', 'incident-detail-actions'), ('Dropdown', 'incident-detail-more'), ('Flex', 'incident-detail-chips'),
           ('Button', 'incident-composition-link'))


def incident(labels=None, ns=TENANT):
    inc = tre.incident('ten-1', state='Open')
    inc['metadata']['namespace'] = ns
    inc['spec']['alertRef']['namespace'] = ns
    inc['metadata']['labels'] = dict(inc['metadata']['labels'], **(labels or {}))
    return inc


def alert(labels=None, ns=TENANT):
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Alert',
            'metadata': {'name': 'sre-probe-failing', 'namespace': ns, 'labels': dict(labels or {})}, 'spec': {'displayName': 'Probe failing'}, 'status': {'state': 'ALERT'}}


def resolve(chart, inc, alert_obj=None, access=None, discovery=DISCOVERY, label=''):
    ex = {'name': inc['metadata']['name'], 'namespace': inc['metadata']['namespace']}
    resp = {'incident': inc, 'incidents': {'items': [inc]}, 'incidentApplies': 'ERROR:the server could not find the requested resource',
            'alert': alert_obj if alert_obj is not None else 'ERROR:alerts "sre-probe-failing" not found'}
    if discovery is not None:
        resp['compgroup'] = discovery
    resp.update(access if access is not None else tre.OWNER)
    out = tpr.resolved(chart, 'incident-detail', resp, ex)
    w = {n: tbi.resolved_widget(chart, k, n, out, ex, f'{label}: {k} {n}')['spec'].get('widgetData', {}) for k, n in WIDGETS}
    return out, w


def buttons(w):
    return [m for i in w['incident-detail-actions']['items']
            for m in ([j['resourceRefId'] for j in w['incident-detail-more']['items']] if i['resourceRefId'] == 'incident-detail-more' else [i['resourceRefId']])]


def check_viewer_sees_no_action(chart):
    f = []
    VIEWER = {'accessPatch': {'allowed': False}, 'accessDelete': {'allowed': False}, 'accessRun': {'allowed': False}}
    out, w = resolve(chart, incident(), access=VIEWER, label='viewer')
    expect(f, 'a viewer: Ask Agentiko only (no Re-analyse, Close, Discard)', buttons(w), ['incident-detail-diagnose'])
    expect(f, 'a viewer: no Run apply', out['canRunApply'], False)
    out, w = resolve(chart, incident(), label='owner')
    expect(f, 'an owner: the whole set', buttons(w), ['incident-detail-diagnose', 'incident-detail-reanalyze', 'incident-detail-close', 'incident-detail-discard'])
    out, w = resolve(chart, incident(), access={'accessPatch': {'allowed': True}, 'accessDelete': {'allowed': False}, 'accessRun': {'allowed': False}}, label='patch only')
    expect(f, 'it follows each verb: may patch, may not delete: Re-analyse and Close, no Discard', buttons(w), ['incident-detail-diagnose', 'incident-detail-reanalyze', 'incident-detail-close'])
    out, w = resolve(chart, incident(), access={'accessPatch': 'ERROR:the review failed', 'accessDelete': 'ERROR:the review failed', 'accessRun': 'ERROR:the review failed'}, label='unanswered')
    expect(f, 'an unanswered review fails closed: nothing offered', buttons(w), ['incident-detail-diagnose'])
    out, w = resolve(chart, incident(), access={}, label='no review served')
    expect(f, 'a review that is not served at all fails closed too', buttons(w), ['incident-detail-diagnose'])
    return f


def check_composition_link(chart):
    f = []
    route = '/compositions/team-a/web-app?apiVersion=composition.krateo.io%2Fv1-2-3&kind=WebApp'
    out, w = resolve(chart, incident(LABELS), label='own labels')
    expect(f, 'the incident\'s own labels: a link, to the composition by group/version and kind', (out['compRoute'], out['compLabel']), (route, 'WebApp web-app'))
    expect(f, 'the chips draw it', 'incident-composition-link' in [i['resourceRefId'] for i in w['incident-detail-chips']['items']], True)
    expect(f, 'its button opens that route', w['incident-composition-link']['actions']['navigate'][0]['path'], route)
    out, w = resolve(chart, incident(), alert_obj=alert(LABELS), label='alert labels')
    expect(f, 'no labels on the incident (opened before alert-provider 0.2.96): the alert\'s, the same five', out['compRoute'], route)
    out, w = resolve(chart, incident(), alert_obj=alert(), label='neither')
    expect(f, 'neither has them: no link at all, not a broken one', (out['compRoute'], 'incident-composition-link' in [i['resourceRefId'] for i in w['incident-detail-chips']['items']]), ('', False))
    part = {k: v for k, v in LABELS.items() if not k.endswith('-resource')}
    out, _ = resolve(chart, incident(part), label='partial')
    expect(f, 'all or none: four of the five is none', out['compRoute'], '')
    three = {k: v for k, v in LABELS.items() if k.rsplit('-', 1)[1] in ('namespace', 'name', 'kind')}
    out, _ = resolve(chart, incident(three), label='3 of 5, no alert labels')
    expect(f, 'an incident opened by 0.2.95 carries only -namespace, -name and -kind: that is not enough, and with no alert labels there is no link', out['compRoute'], '')
    out, _ = resolve(chart, incident(three), alert_obj=alert(LABELS), label='3 of 5, alert labels')
    expect(f, 'a 3-of-5 incident falls back to its alert (same namespace) and links from the alert\'s five', out['compRoute'], route)
    old = {k.replace('-group', '-apigroup'): v for k, v in LABELS.items()}
    out, _ = resolve(chart, incident(old), label='apigroup')
    expect(f, '-apigroup is never read', out['compRoute'], '')
    other = dict(LABELS, **{'krateo.io/composition-namespace': 'team-b'})
    out, _ = resolve(chart, incident(other), label='cross namespace')
    expect(f, 'a composition in another namespace: no link (a tenant\'s incident links only into its own)', out['compRoute'], '')
    out, _ = resolve(chart, incident(LABELS), discovery=None, label='discovery failed')
    expect(f, 'discovery not served: the link still goes to the composition, without a version it cannot name', out['compRoute'], '/compositions/team-a/web-app')
    ra = chart.get('RESTAction', 'incident-detail')
    step = [s for s in ra['spec']['api'] if s['name'] == 'compgroup'][0]
    iterate = lambda inc, al: tbi.jq(step['dependsOn']['iterator'], {'incident': inc, 'alert': al})
    expect(f, 'the group is read from the incident, else its alert, and not at all without labels',
           (iterate(incident(LABELS), {}), iterate(incident(), alert(LABELS)), iterate(incident(), alert()), iterate(incident({'krateo.io/composition-group': 'bad group/../x'}), {})),
           ([{'group': 'composition.krateo.io'}], [{'group': 'composition.krateo.io'}], [], []))
    return f



def check_analysis_notice_per_reason(chart):
    f = []
    def notice(reason, status='True', msg='the condition says this'):
        inc = incident()
        inc['status'] = {'state': 'Open', 'conditions': [{'type': 'AnalysisUnavailable', 'status': status, 'reason': reason, 'message': msg}]}
        ex = {'name': inc['metadata']['name'], 'namespace': TENANT}
        resp = {'incident': inc, 'incidents': {'items': [inc]}, 'incidentApplies': 'ERROR:x', 'alert': 'ERROR:x'} | tre.OWNER
        out = tpr.resolved(chart, 'incident-detail', resp, ex)
        page = [i['resourceRefId'] for i in tbi.resolved_widget(chart, 'Flex', 'page-incident-detail', out, ex, 'page')['spec']['widgetData']['items']]
        keyed = tbi.resolved_widget(chart, 'Alert', 'incident-no-analysis', out, ex, 'known')['spec']['widgetData']
        return out, page, keyed
    for reason, status, kind in (('NoAnalysisAgent', 'True', 'agent'), ('AnalysisNotConfined', 'True', 'not-confined'), ('AnalysisAgentAvailable', 'False', 'available')):
        out, page, keyed = notice(reason, status)
        expect(f, f'{reason}: a title and a sentence of its own, both catalog messages, never the condition\'s English message',
               (out['noAnalysisTitleKind'], keyed['titleKey'], keyed['descriptionKey'], 'the condition says this' in out['noAnalysisText'],
                'incident-no-analysis' in page, 'incident-no-analysis-other' in page),
               (kind, f'app.incidents.no-analysis.title-{kind}', f'app.incidents.no-analysis.text-{kind}', False, True, False))
    out, page, _ = notice('SomethingNew')
    expect(f, 'a reason this chart does not know: the condition\'s own message, in its own widget',
           (out['noAnalysisTitleKind'], out['noAnalysisText'], 'incident-no-analysis-other' in page, 'incident-no-analysis' in page), ('other', 'the condition says this', True, False))
    return f

CHECKS = [check_viewer_sees_no_action, check_composition_link, check_analysis_notice_per_reason]


def main():
    chart = tbi.Chart(tbi.render(os.path.join(os.path.dirname(HERE), 'helm', 'incidents-page')))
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
    print(f'\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed ({tbi.JQ}; resolved widgets NOT validated (no --crds))')
    return failed


if __name__ == '__main__':
    sys.exit(main())
