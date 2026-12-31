#!/usr/bin/env python3
"""
test-incident-apply — the incident page's Apply button, evaluated end to end.

WHAT IT GUARDS. An Incident's status.howToFix.applyAction (alert-provider >= 0.2.45) is the fix as ONE
Kubernetes API write: verb (patch | create | delete), apiVersion, resource, namespace, name, payload.
The "Review & apply" step offers Apply for it: one `ops` set that sends exactly that write through
snowplow /call as the signed-in user, then marks the incident applied (spec.applied: true) the way
"I applied it" does. The rules, each pinned below by what a reader would see:
  - Apply shows only for an Open incident with an actionable applyAction (a known verb, apiVersion,
    resource and name, and a payload object unless it deletes) and no click waiting for the
    controller; "I applied it" stays for a fix that is only a script, and never shows beside Apply;
  - the first op targets exactly the applyAction's object with the HTTP method its verb names, and
    carries its payload unchanged (none for a delete); the second PATCHes this incident with
    {spec: {applied: true}};
  - only the ref the verb names is emitted, so a widget never carries a target it will not write;
  - the step's text names the verb, the object and, for a patch, each field it sets;
  - a composition (composition.krateo.io) and a Deployment both work, and so does the delete
    The demo cluster carries today;
  - a fix that is only a script offers Run apply beside "I applied it" when incidentapplies can be
    listed and no run of this incident is unfinished: one POST of an IncidentApply naming only the
    incident, to `<incident>-apply-<unix seconds>` in its namespace, that waits for its ApplyFinished
    Event and shows its message;
  - the Apply runs tab lists this incident's runs (and no other's), newest first, with each output;
  - the apply step shows the latest apply result's exit when it has one, and "applied by hand" when
    not, at an absolute time;
  - while incident-provider marks the applyAction stale (condition ApplyActionStale True: it targets
    an apiVersion or resource the cluster does not serve), Apply stays visible but disabled, with the
    condition's message and "A new analysis has been requested automatically." under it; and while
    the re-analysis the provider requested for it runs, the header says so instead of "Re-analysis".

HOW. helm/portal is rendered, incident-detail is resolved over fixtures shaped like the demo cluster's
Incidents by test-platform-review's model of snowplow's resolver, and the remediation widgets are
evaluated over its output. A resourcesRefsTemplate entry runs its iterator, then its template over
each element, as snowplow's resourcesrefstemplate.Resolve does.

With --crds DIR (a frontend-crds chart), every widget resolved here is validated against its CRD.
Usage: test-incident-apply.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',), positionals=1)
import copy
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tpr = _load('tpr', 'test-platform-review.py')
tbi = tpr.tbi
NS = tbi.NS
expr, expect = tpr.expr, tpr.expect
WIDGETS = (('Flex', 'incident-rem-step-1'), ('Markdown', 'incident-rem-step-md-1'),
           ('Button', 'incident-rem-apply'), ('Button', 'incident-rem-apply-stale-btn'), ('Markdown', 'incident-rem-apply-stale'), ('Collapse', 'incident-rem-apply-stale-details'), ('Markdown', 'incident-rem-apply-stale-raw'), ('Button', 'incident-rem-applied'),
           ('Flex', 'incident-rem-script-actions'), ('Flex', 'incident-rem-apply-actions'), ('Button', 'incident-rem-copy-fix'), ('Button', 'incident-rem-run-apply'),
           ('Tabs', 'incident-detail-tabs'),
           ('Table', 'incident-apply-runs'), ('Markdown', 'incident-apply-runs-output'))


def incident(name, state='Open', apply_action=None, applied=False, apply_script=True):
    fix = {'precondition': '#!/usr/bin/env bash\n# Holds while the alert fires.\nexit 1\n',
           'verify': '#!/usr/bin/env bash\n# Fixed once it stops.\nexit 0\n'}
    if apply_script:
        fix['apply'] = '#!/usr/bin/env bash\n# Patch the object.\nset -euo pipefail\nkubectl patch ...\n'
    if apply_action is not None:
        fix['applyAction'] = apply_action
    spec = {'alertRef': {'name': 'sre-pod-crashloop', 'namespace': NS}, 'trigger': 'alert',
            'triggeredAt': '2026-10-05T07:00:21Z'}
    if applied:
        spec['applied'] = True
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Incident',
            'metadata': {'name': name, 'namespace': NS, 'creationTimestamp': '2026-10-05T07:00:21Z',
                         'labels': {'observability.krateo.io/alert': 'sre-pod-crashloop'}},
            'spec': spec,
            'status': {'state': state, 'howToFix': fix,
                       'rootCause': {'category': 'config', 'confidence': '0.85', 'statement': 'The replica count is too low.'},
                       'lastChecks': {'precondition': {'exit': 1, 'since': '2026-10-05T08:32:08Z'}},
                       'conditions': [{'type': 'Reproduced', 'status': 'True'}],
                       'analyzedResources': [{'gvr': 'apps/v1/deployments', 'name': 'web', 'namespace': 'demo-system',
                                              'whatWasRead': 'status'}]}}


COMPOSITION = {'verb': 'patch', 'apiVersion': 'composition.krateo.io/v1-2-0', 'resource': 'githubscaffoldingwithcompositionpages',
               'namespace': 'demo-system', 'name': 'demo-app', 'payload': {'spec': {'app': {'replicaCount': 2}}}}
DEPLOYMENT = {'verb': 'patch', 'apiVersion': 'apps/v1', 'resource': 'deployments', 'namespace': 'demo-system',
              'name': 'web', 'payload': {'spec': {'template': {'spec': {'containers': [{'name': 'web', 'image': 'nginx:1.27'}]}}}}}
# As the demo cluster carries it (krateo-platform-crashloop-20261004-214557).
POD_DELETE = {'verb': 'delete', 'apiVersion': 'v1', 'resource': 'pods', 'namespace': NS,
              'name': 'otel-collector-daemonset-opentelemetry-collector-agent-hmsp4'}


# The incidentapplies list when the CRD is not installed: snowplow keeps the error, no list.
NO_CRD = 'ERROR:the server could not find the requested resource'


def run(incident_name, name, phase=None, exit_code=None, started='2026-10-05T09:00:00Z', output='', message='',
        script=None, user='admin'):
    status = {}
    if phase:
        status = {'phase': phase, 'startedAt': started, 'message': message, 'output': output}
        if exit_code is not None:
            status['exitCode'] = exit_code
        if script is not None:
            status['script'] = script
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'IncidentApply',
            'metadata': {'name': name, 'namespace': NS, 'creationTimestamp': started},
            'spec': {'incidentRef': {'name': incident_name}, 'requestedBy': {'username': user, 'groups': ['admins']}},
            'status': status}


def runs_list(*items):
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'IncidentApplyList', 'items': list(items)}


# A caller who may change the incident: the three access reviews the page draws its buttons from.
OWNER = {'accessPatch': {'allowed': True}, 'accessDelete': {'allowed': True}, 'accessRun': {'allowed': True}, 'accessCreateAlert': {'allowed': True}}


def status(code, reason):
    return {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'code': code, 'reason': reason}


def resolve(chart, inc, label, applies=NO_CRD):
    ex = {'name': inc['metadata']['name'], 'namespace': NS}
    resp = {'incident': inc, 'incidents': {'items': [inc]}, 'incidentApplies': applies,
            'alert': 'ERROR:alerts "sre-pod-crashloop" not found'} | OWNER
    if isinstance(applies, list):
        # snowplow's own record of a failed read: a list of Status objects under the errorKey, and no result.
        del resp['incidentApplies']
        ex['incidentAppliesError'] = applies
    out = tpr.resolved(chart, 'incident-detail', resp, ex)
    w = {n: tbi.resolved_widget(chart, k, n, out, ex, f'{label}: {k} {n}')['spec'].get('widgetData', {})
         for k, n in WIDGETS}
    return out, w


def refs(chart, kind, name, output):
    """A widget's resourcesRefsTemplate, resolved: iterator (when set), then the template per element."""
    got = []
    for entry in chart.get(kind, name)['spec'].get('resourcesRefsTemplate') or []:
        els = tbi.jq(expr(entry['iterator']), output) if entry.get('iterator') else [output]
        for el in els if isinstance(els, list) else []:
            got.append({k: (tbi.jq(expr(v), el) if isinstance(v, str) and expr(v) is not None else v)
                        for k, v in entry['template'].items()})
    return got


def items(w, flex='incident-rem-step-1'):
    return [i['resourceRefId'] for i in w[flex]['items']]


def check_apply_patches_a_composition(chart):
    f = []
    out, w = resolve(chart, incident('comp-1', apply_action=COMPOSITION), 'composition')
    expect(f, 'Apply, not "I applied it"', items(w), ['incident-rem-step-md-1', 'incident-rem-apply-actions'])
    act = w['incident-rem-apply']['actions']['rest'][0]
    first = act['ops'][0]
    words = {k: first.pop(k) for k in ('errorMessage', 'errorMessageKey', 'errorMessageParams', 'errorDetails', 'errorDetailsKey', 'errorDetailsParams')}
    expect(f, 'ops', act['ops'], [{'resourceRefId': 'apply-target-patch', 'payload': COMPOSITION['payload']},
                                   {'resourceRefId': 'apply-mark-incident', 'payload': {'spec': {'applied': True}}}])
    expect(f, 'top-level ref is the first op', act['resourceRefId'], 'apply-target-patch')
    # A refusal says in one plain sentence what was not applied, naming the kind; what to do is behind "Details". The words
    # sit on the write's op: a rest action with ops reads only its ops' words. It never explains the platform's RBAC model
    # (the status line of the toast already carries the server's word).
    expect(f, 'a refused apply says in one sentence what was not changed', words['errorMessage'], COMPOSITION['resource'] + ' was not changed.')
    expect(f, 'the help says what to do', all(x in words['errorDetails'] for x in ('the permission to patch ' + COMPOSITION['resource'], 'copy the fix and ask someone who can to apply it', 'reload the incident')), True)
    expect(f, 'a refused apply does not explain RBAC', any(x in (words['errorMessage'] + words['errorDetails']).lower() for x in ('platform admin', 'forbidden', 'rbac')), False)
    expect(f, 'the sentence and the help are catalog keys, the kind a parameter',
           (words['errorMessageKey'], words['errorMessageParams'], words['errorDetailsKey']),
           ('app.incidents.apply.refused-sentence', {'resource': COMPOSITION['resource']}, 'app.incidents.apply.refused-help-permission'))
    expect(f, 'the action itself carries no words (they would never be read)', [k for k in act if k.startswith('error')], [])
    r = {x['id']: x for x in refs(chart, 'Button', 'incident-rem-apply', out)}
    expect(f, 'only the patch target and the incident', sorted(r), ['apply-mark-incident', 'apply-target-patch'])
    expect(f, 'target', {k: r['apply-target-patch'][k] for k in ('apiVersion', 'resource', 'name', 'namespace', 'verb')},
           {'apiVersion': COMPOSITION['apiVersion'], 'resource': COMPOSITION['resource'], 'name': 'demo-app',
            'namespace': 'demo-system', 'verb': 'PATCH'})
    expect(f, 'incident', {k: r['apply-mark-incident'][k] for k in ('apiVersion', 'resource', 'name', 'namespace', 'verb')},
           {'apiVersion': 'observability.krateo.io/v1alpha1', 'resource': 'incidents', 'name': 'comp-1',
            'namespace': NS, 'verb': 'PATCH'})
    md = w['incident-rem-step-md-1']['markdown']
    want = ('**update** `githubscaffoldingwithcompositionpages/demo-app` in `demo-system`, '
            'setting `spec.app.replicaCount` to `2`')
    if want not in md:
        f.append(f'apply step does not say what it writes: {md[:300]!r}')
    expect(f, 'apply step in progress', out['fixStepsForWidget'][1]['status'], 'process')
    return f


def check_apply_patches_a_deployment(chart):
    f = []
    out, w = resolve(chart, incident('dep-1', apply_action=DEPLOYMENT), 'deployment')
    expect(f, 'Apply', items(w), ['incident-rem-step-md-1', 'incident-rem-apply-actions'])
    ops = w['incident-rem-apply']['actions']['rest'][0]['ops']
    expect(f, 'payload unchanged', ops[0]['payload'], DEPLOYMENT['payload'])
    r = [x for x in refs(chart, 'Button', 'incident-rem-apply', out) if x['id'] == 'apply-target-patch']
    expect(f, 'target', [(x['apiVersion'], x['resource'], x['name'], x['namespace'], x['verb']) for x in r],
           [('apps/v1', 'deployments', 'web', 'demo-system', 'PATCH')])
    md = w['incident-rem-step-md-1']['markdown']
    if '`spec.template.spec.containers` to `[{"image":"nginx:1.27","name":"web"}]`' not in md \
            and '`spec.template.spec.containers` to `[{"name":"web","image":"nginx:1.27"}]`' not in md:
        f.append(f'an array is one field, set whole: {md[:400]!r}')
    return f


def check_apply_deletes_without_a_body(chart):
    f = []
    out, w = resolve(chart, incident('del-1', apply_action=POD_DELETE), 'delete')
    ops = w['incident-rem-apply']['actions']['rest'][0]['ops']
    expect(f, 'delete op has no payload (only its words for a refusal)', {k: v for k, v in ops[0].items() if not k.startswith('error')}, {'resourceRefId': 'apply-target-delete'})
    expect(f, 'the delete op carries the refusal words too', ops[0].get('errorDetailsKey'), 'app.incidents.apply.refused-help-permission')
    r = [x for x in refs(chart, 'Button', 'incident-rem-apply', out) if x['id'].startswith('apply-target-')]
    expect(f, 'one DELETE target', [(x['id'], x['resource'], x['name'], x['verb']) for x in r],
           [('apply-target-delete', 'pods', POD_DELETE['name'], 'DELETE')])
    if '**delete** `pods/' + POD_DELETE['name'] + '` in `' + NS + '`' not in w['incident-rem-step-md-1']['markdown']:
        f.append('the delete is not named in the step')
    create = dict(POD_DELETE, verb='create', resource='configmaps', name='x',
                  payload={'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'x'}, 'data': {'a': 'b'}})
    out, w = resolve(chart, incident('cre-1', apply_action=create), 'create')
    r = [x for x in refs(chart, 'Button', 'incident-rem-apply', out) if x['id'].startswith('apply-target-')]
    expect(f, 'create is a POST', [(x['id'], x['verb']) for x in r], [('apply-target-post', 'POST')])
    expect(f, 'create body unchanged', w['incident-rem-apply']['actions']['rest'][0]['ops'][0]['payload'], create['payload'])
    return f


def check_script_only_keeps_i_applied_it(chart):
    f = []
    out, w = resolve(chart, incident('scr-1'), 'script-only')
    expect(f, 'script buttons', items(w), ['incident-rem-step-md-1', 'incident-rem-script-actions'])
    expect(f, 'no incidentapplies CRD: "I applied it" only', items(w, 'incident-rem-script-actions'), ['incident-rem-applied', 'incident-rem-copy-fix'])
    expect(f, 'no target ref', [x['id'] for x in refs(chart, 'Button', 'incident-rem-apply', out)], ['apply-mark-incident'])
    for bad, why in ((dict(COMPOSITION, verb='scale'), 'unknown verb'), (dict(COMPOSITION, name=''), 'no name'),
                     ({k: v for k, v in COMPOSITION.items() if k != 'payload'}, 'patch without a payload')):
        out, w = resolve(chart, incident('bad-1', apply_action=bad), why)
        expect(f, f'{why}: script path', items(w), ['incident-rem-step-md-1', 'incident-rem-script-actions'])
        expect(f, f'{why}: no applyAction', out['applyAction'], None)
    return f


def check_no_button_once_applied_or_closed(chart):
    f = []
    for label, inc in (('applied', incident('ap-1', apply_action=COMPOSITION, applied=True)),
                       ('resolved', incident('rs-1', state='Resolved', apply_action=COMPOSITION)),
                       ('closed', incident('cl-1', state='Closed', apply_action=COMPOSITION)),
                       ('verifying', incident('vf-1', state='Verifying', apply_action=COMPOSITION))):
        out, w = resolve(chart, inc, label)
        expect(f, f'{label}: no button', items(w), ['incident-rem-step-md-1'])
    # applyAction without an apply script still renders the fix section and offers Apply.
    out, w = resolve(chart, incident('na-1', apply_action=COMPOSITION, apply_script=False), 'no-script')
    expect(f, 'no script: fix section', out['sections']['fix'], True)
    expect(f, 'no script: Apply', items(w), ['incident-rem-step-md-1', 'incident-rem-apply-actions'])
    return f


def check_no_fix_offers_no_apply(chart):
    # A failed reanalysis returns the incident to Open with status.error and no status.howToFix
    # (alert-provider >= 0.2.76). Nothing may set spec.applied there: there is nothing to verify.
    f = []
    inc = incident('nf-1', apply_script=False)
    del inc['status']['howToFix']
    inc['status']['error'] = 'the reanalysis failed: the agent returned no root cause'
    out, w = resolve(chart, inc, 'no-fix')
    expect(f, 'no fix: no Apply, no Run apply, no "I applied it"', items(w), ['incident-rem-step-md-1'])
    expect(f, 'no fix: canApply', out['canApply'], False)
    expect(f, 'no fix: canApplyAction', out['canApplyAction'], False)
    expect(f, 'no fix: applyAction', out['applyAction'], None)
    return f


def check_run_apply_posts_an_incidentapply(chart):
    f = []
    out, w = resolve(chart, incident('scr-2'), 'run-apply', runs_list())
    expect(f, 'where the script runs here: Apply, then Copy fix, one filled button', items(w, 'incident-rem-script-actions'),
           ['incident-rem-run-apply', 'incident-rem-copy-fix'])
    expect(f, 'its label is the one verb', (w['incident-rem-run-apply']['label'], w['incident-rem-run-apply']['labelKey'], w['incident-rem-run-apply']['type']),
           ('Apply', 'app.incidents.remediation.apply', 'primary'))
    acts = w['incident-rem-run-apply']['actions']['rest']
    expect(f, 'one rest action', len(acts), 1)
    act = acts[0]
    expect(f, 'body names only the incident', act['payload'],
           {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'IncidentApply',
            'spec': {'incidentRef': {'name': 'scr-2'}}})
    expect(f, 'json content type', act['headers'], ['Content-Type: application/json'])
    expect(f, 'waits for ApplyFinished, then reopens the incident', act['onEventNavigateTo'],
           {'eventReason': 'ApplyFinished', 'timeout': 180, 'loadingMessage': 'Applying the fix…', 'loadingMessageKey': 'app.incidents.remediation.applying',
            'url': f'/incidents/{NS}/scr-2'})
    expect(f, 'shows the Event\'s message', act['successMessage'], '${ .event.message }')
    expect(f, 'the name is written at the click: the seconds are a {unix} token, not a `now` stored with the widget', act.get('payloadToOverride'),
           [{'name': 'metadata.name', 'value': 'scr-2-apply-{unix}'}])
    for k in ('ops', 'fanOutPath', 'onSuccessNavigateTo'):
        if k in act:
            f.append(f'{k} cannot ride with onEventNavigateTo: {act[k]!r}')
    r = refs(chart, 'Button', 'incident-rem-run-apply', out)
    expect(f, 'one ref', [x['id'] for x in r], ['run-apply-incident'])
    expect(f, 'POST to incidentapplies in the incident\'s namespace',
           {k: r[0][k] for k in ('apiVersion', 'resource', 'namespace', 'verb')},
           {'apiVersion': 'observability.krateo.io/v1alpha1', 'resource': 'incidentapplies', 'namespace': NS, 'verb': 'POST'})
    expect(f, 'the ref carries the stem only: a time in it would be the same for every click', r[0]['name'], 'scr-2-apply')
    if not w['incident-rem-step-md-1']['markdown'].startswith('**Last run:** '):
        f.append('the apply step of a script-only fix does not open on its last run')

    # Another incident's unfinished run does not hide it; this incident's does, and the step says so.
    out, w = resolve(chart, incident('scr-2'), 'other run', runs_list(run('scr-9', 'scr-9-apply-1', 'Running')))
    expect(f, "another incident's run", items(w, 'incident-rem-script-actions'), ['incident-rem-run-apply', 'incident-rem-copy-fix'])
    for label, r in (('running', run('scr-2', 'scr-2-apply-1', 'Running')), ('not started', run('scr-2', 'scr-2-apply-1'))):
        out, w = resolve(chart, incident('scr-2'), label, runs_list(r))
        expect(f, f'{label}: no Run apply', items(w, 'incident-rem-script-actions'), ['incident-rem-applied', 'incident-rem-copy-fix'])
        if 'Run apply in progress, as admin' not in w['incident-rem-step-md-1']['markdown']:
            f.append(f'{label}: the apply step does not say a run is in progress')
    out, w = resolve(chart, incident('scr-2'), 'finished', runs_list(run('scr-2', 'scr-2-apply-1', 'Failed', 1)))
    expect(f, 'a finished run does not hide it', items(w, 'incident-rem-script-actions'), ['incident-rem-run-apply', 'incident-rem-copy-fix'])
    if 'Run apply failed · exit 1' not in w['incident-rem-step-md-1']['markdown']:
        f.append('the apply step does not name the failed run')
    out, w = resolve(chart, incident('scr-2'), '403', 'ERROR:incidentapplies is forbidden')
    expect(f, 'a 403 hides it', items(w, 'incident-rem-script-actions'), ['incident-rem-applied', 'incident-rem-copy-fix'])
    out, w = resolve(chart, incident('scr-2', apply_action=COMPOSITION), 'applyAction', runs_list())
    expect(f, 'an applyAction offers Apply, not Run apply', items(w), ['incident-rem-step-md-1', 'incident-rem-apply-actions'])
    return f


def check_apply_runs_tab(chart):
    f = []
    out, w = resolve(chart, incident('scr-3'), 'no runs', runs_list())
    expect(f, 'no runs: no tab', out['sections']['applyRuns'], False)
    if 'incident-apply-runs-flex' in items(w, 'incident-detail-tabs'):
        f.append('no runs: the tab shows')
    changed = '#!/usr/bin/env bash\nkubectl scale deploy/web --replicas=2\n'
    applies = runs_list(
        run('scr-3', 'scr-3-apply-1', 'Rejected', None, '2026-10-05T09:00:00Z', '', 'another apply is running for this incident'),
        run('scr-3', 'scr-3-apply-3', 'Succeeded', 0, '2026-10-05T09:20:00Z', 'deployment.apps/web patched\n',
            'the apply script exited 0', incident('x')['status']['howToFix']['apply']),
        run('other', 'other-apply-1', 'Succeeded', 0, '2026-10-05T09:30:00Z'),
        run('scr-3', 'scr-3-apply-2', 'Failed', 1, '2026-10-05T09:10:00Z', 'Error from server (Forbidden): ```x```',
            'the apply script exited 1', changed, user='sre-1'))
    out, w = resolve(chart, incident('scr-3'), 'runs', applies)
    expect(f, 'tab', out['sections']['applyRuns'], True)
    expect(f, 'tab label', out['applyRunsLabel'], 'Apply runs · 3')
    if 'incident-apply-runs-flex' not in items(w, 'incident-detail-tabs'):
        f.append('the Apply runs tab does not show')
    expect(f, 'rows, newest first, this incident only',
           [(r['phase'], r['exit'], r['who'], r['message']) for r in out['applyRunRows']],
           [('Succeeded', '0', 'admin', 'the apply script exited 0'),
            ('Failed', '1', 'sre-1', 'the apply script exited 1'),
            ('Rejected', '—', 'admin', 'another apply is running for this incident')])
    cells = [[c['stringValue'] for c in row] for row in w['incident-apply-runs']['dataSource']]
    expect(f, 'table cells', [c[1:] for c in cells],
           [['admin', 'Succeeded', '0', 'the apply script exited 0'],
            ['sre-1', 'Failed', '1', 'the apply script exited 1'],
            ['admin', 'Rejected', '—', 'another apply is running for this incident']])
    md = w['incident-apply-runs-output']['markdown']
    for want in ('#### Succeeded · exit 0 · admin', '```text\ndeployment.apps/web patched\n```',
                 '#### Failed · exit 1 · sre-1', '````text\nError from server (Forbidden): ```x```\n````',
                 '**Script** (not the apply step\'s current one)', 'kubectl scale deploy/web', '#### Rejected · admin'):
        if want not in md:
            f.append(f'output markdown lacks {want!r}: {md[:600]!r}')
    if md.count('**Script**') != 1:
        f.append('a run of the current apply script repeats it')
    if md.index('#### Succeeded') > md.index('#### Failed') or md.index('#### Failed') > md.index('#### Rejected'):
        f.append('output is not newest first')
    return f


def check_apply_step_shows_its_last_result(chart):
    f = []
    inc = incident('scr-4', state='Verifying')
    inc['status']['lastChecks']['apply'] = {'since': '2026-10-05T09:00:00Z', 'exit': 0}
    # A run that failed before the last recorded apply is not the step's last run.
    out, w = resolve(chart, inc, 'apply result', runs_list(run('scr-4', 'scr-4-apply-1', 'Failed', 1, '2026-10-05T08:30:00Z')))
    md = w['incident-rem-step-md-1']['markdown']
    expect(f, 'apply last run', md.split('**Last run:** ')[1].split('\n')[0], 'applied · at 2026-10-05 09:00 UTC')
    md0 = tbi.resolved_widget(chart, 'Markdown', 'incident-rem-step-md-0', out, {'name': 'scr-4', 'namespace': NS},
                              'apply result: precondition')['spec']['widgetData']['markdown']
    expect(f, 'precondition last run', md0.split('**Last run:** ')[1].split('\n')[0],
           'still holds · since 2026-10-05 08:32 UTC')
    inc['status']['lastChecks']['apply'] = {'since': '2026-10-05T09:00:00Z'}
    out, w = resolve(chart, inc, 'hand-run apply')
    expect(f, 'hand-run apply', w['incident-rem-step-md-1']['markdown'].split('**Last run:** ')[1].split('\n')[0],
           'applied by hand · at 2026-10-05 09:00 UTC')
    expect(f, 'meta items: Started is a chip in the line under the title, not a row', out['metaItems'], [])
    tabs = [t['resourceRefId'] for t in w['incident-detail-tabs']['items']]
    if 'incident-checks' in tabs:
        f.append(f'the Check history tab is still offered: {tabs}')
    return f
STALE_MESSAGE = ('applyAction targets composition.krateo.io/v1-2-0 githubscaffoldingwithcompositionpages, '
                 'which this cluster does not serve; served: v1-3-0, v1-4-0')


def stale(inc, status='True', reason='VersionNotServed', message=STALE_MESSAGE):
    inc['status']['conditions'].append({'type': 'ApplyActionStale', 'status': status, 'reason': reason,
                                        'message': message, 'lastTransitionTime': '2026-10-05T08:40:00Z'})
    return inc


def check_stale_apply_is_disabled_with_its_reason(chart):
    f = []
    out, w = resolve(chart, incident('fresh-1', apply_action=COMPOSITION), 'fresh')
    expect(f, 'fresh: Apply alone', items(w), ['incident-rem-step-md-1', 'incident-rem-apply-actions'])
    expect(f, 'fresh: enabled', w['incident-rem-apply'].get('disabled'), False)
    out, w = resolve(chart, stale(incident('cleared-1', apply_action=COMPOSITION), status='False', reason='Served',
                                  message=''), 'cleared')
    expect(f, 'cleared (False): enabled', w['incident-rem-apply'].get('disabled'), False)
    expect(f, 'cleared (False): no reason', items(w), ['incident-rem-step-md-1', 'incident-rem-apply-actions'])
    out, w = resolve(chart, stale(incident('stale-1', apply_action=COMPOSITION)), 'stale')
    expect(f, 'stale: Apply stays, the reason under it', items(w),
           ['incident-rem-step-md-1', 'incident-rem-apply-actions', 'incident-rem-apply-stale', 'incident-rem-apply-stale-details'])
    expect(f, 'stale: a disabled Apply with no reason of its own (the note under it is the reason), in the place of the live one', (items(w, 'incident-rem-apply-actions')[0], w['incident-rem-apply-stale-btn'].get('disabled'), w['incident-rem-apply-stale-btn']['label'], 'disabledReason' in w['incident-rem-apply-stale-btn']), ('incident-rem-apply-stale-btn', True, 'Apply', False))
    expect(f, 'stale: a plain sentence (keyed), no provider text', (w['incident-rem-apply-stale']['markdownKey'], STALE_MESSAGE in w['incident-rem-apply-stale']['markdown']),
           ('app.incidents.fix-step.apply-stale', False))
    expect(f, 'stale: the provider message, then the automatic re-analysis, under Details', w['incident-rem-apply-stale-raw']['markdown'],
           STALE_MESSAGE + '. A new analysis has been requested automatically.')
    out, w = resolve(chart, stale(incident('stale-2', apply_action=COMPOSITION), reason='ResourceNotFound',
                                  message=STALE_MESSAGE + '.'), 'trailing period')
    expect(f, 'a trailing period is not doubled', w['incident-rem-apply-stale-raw']['markdown'],
           STALE_MESSAGE + '. A new analysis has been requested automatically.')
    # The condition is about applyAction: a fix that is only a script keeps its buttons.
    out, w = resolve(chart, stale(incident('stale-scr', apply_action=None)), 'stale, script only')
    expect(f, 'script only: script buttons, no reason', items(w), ['incident-rem-step-md-1', 'incident-rem-script-actions'])
    expect(f, 'script only: not stale', out['applyStale'], False)
    return f


def check_reanalysing_a_stale_fix_says_so(chart):
    f = []
    def reanalysing(name, cause):
        inc = stale(incident(name, state='Analyzing', apply_action=COMPOSITION))
        inc['status']['reanalysis'] = {'count': 1, 'at': '2026-10-05T08:40:05Z'}
        if cause is not None:
            inc['status']['reanalysis']['cause'] = cause
        return inc
    out, w = resolve(chart, reanalysing('ra-stale', 'ApplyActionStale'), 'provider re-analysis')
    expect(f, 'provider re-analysis', out['metaItems'][-1],
           {'label': 'Re-analysing', 'labelKey': 'app.incidents.meta.reanalysing', 'value': 'The previous fix targeted a version the cluster does not serve', 'valueKey': 'app.incidents.meta.reanalysis-stale'})
    expect(f, 'Analyzing: no Apply', items(w), ['incident-rem-step-md-1'])
    for cause in ('Person', None):
        out, w = resolve(chart, reanalysing(f'ra-{cause}', cause), f'cause {cause}')
        expect(f, f'cause {cause}: the usual item', out['metaItems'][-1]['label'], 'Re-analysis')
    return f


def check_step_text_is_one_catalog_message_with_params(chart):
    """A step's markdown is the catalog message app.incidents.fix-step.body filled with params, so the viewer's language writes the
    words; the times are tokens the browser writes (never UTC text); a script and what it printed pass as params."""
    f = []
    inc = incident('key-1', state='Verifying', apply_action=COMPOSITION)
    inc['status']['lastChecks']['apply'] = {'since': '2026-10-05T09:00:00Z', 'exit': 0}
    out, w = resolve(chart, inc, 'step keys', runs_list(run('key-1', 'key-1-apply-1', 'Failed', 1, '2026-10-05T08:30:00Z')))
    steps = out['fixSteps']
    expect(f, 'every step names the one message, the Close step its own', ({st['mdKey'] for st in steps[:3]}, steps[3]['mdKey'], steps[3]['mdParams']), ({'app.incidents.fix-step.body'}, 'app.incidents.fix-step.close-body', {'state': 'other'}))
    expect(f, 'each step names its title and eyebrow by key',
           [(st['titleKey'], st['eyebrowKey'], st['eyebrowParams']) for st in out['fixStepsForWidget']],
           [('app.incidents.fix-step.title-precondition', 'app.incidents.fix-step.eyebrow-step', {'n': 1}),
            ('app.incidents.fix-step.title-apply', 'app.incidents.fix-step.eyebrow-step', {'n': 2}),
            ('app.incidents.fix-step.title-verify', 'app.incidents.fix-step.eyebrow-step', {'n': 3}),
            ('app.incidents.fix-step.title-close', 'app.incidents.fix-step.eyebrow-step', {'n': 4})])
    pre, app, ver = (st['mdParams'] for st in steps[:3])
    expect(f, 'precondition: a result, its time a token',
           (pre['last'], pre['outcome'], pre['join'], pre['when'], pre['lead']), ('result', 'holds', 'since', '{moment:2026-10-05T08:32:08Z}', 'none'))
    expect(f, 'apply: the sentence is params, the last run is the apply result at a token time',
           (app['lead'], app['word'], app['obj'], app['scope'], app['nsName'], app['hasSets'], app['sets'], app['last'], app['outcome'], app['join'], app['when'], app['hasScript']),
           ('write', 'update', '`githubscaffoldingwithcompositionpages/demo-app`', 'namespaced', '`demo-system`', 'yes', '`spec.app.replicaCount` = `2`',
            'result', 'applied', 'at', '{moment:2026-10-05T09:00:00Z}', 'yes'))
    expect(f, 'verify: never run', (ver['last'], ver['step']), ('never', 'verify'))
    expect(f, 'no param carries a UTC text time', [k for st in steps for k, v in st['mdParams'].items() if isinstance(v, str) and ' UTC' in v], [])
    inc4 = incident('key-4', apply_action={'verb': 'patch', 'apiVersion': 'apps/v1', 'resource': 'deployments', 'namespace': 'demo-system', 'name': 'web',
                                            'payload': {'spec': {'paused': None, 'replicas': 2}}})
    out4, _ = resolve(chart, inc4, 'removal')
    p4 = out4['fixSteps'][1]['mdParams']
    expect(f, 'a removed field is its own param, not a value', (p4['hasSets'], p4['sets'], p4['hasRemoved'], p4['removed']),
           ('yes', '`spec.replicas` = `2`', 'yes', '`spec.paused`'))
    # A refused run names its phase and exit, not an English sentence.
    inc2 = incident('key-2', apply_action=COMPOSITION)
    out2, _ = resolve(chart, inc2, 'missed run', runs_list(run('key-2', 'key-2-apply-1', 'Rejected', None, '2026-10-05T09:30:00Z')))
    p2 = out2['fixSteps'][1]['mdParams']
    expect(f, 'a run missed', (p2['last'], p2['phase'], p2['hasExit'], p2['when']), ('missed', 'rejected', 'no', '{moment:2026-10-05T09:30:00Z}'))
    # A cluster-scoped write and a delete have no namespace and no set fields.
    inc3 = incident('key-3', apply_action={'verb': 'delete', 'apiVersion': 'v1', 'resource': 'namespaces', 'name': 'old'})
    out3, _ = resolve(chart, inc3, 'cluster delete')
    p3 = out3['fixSteps'][1]['mdParams']
    expect(f, 'cluster-scoped delete', (p3['word'], p3['scope'], p3['hasSets']), ('delete', 'cluster', 'no'))
    return f


def check_copy_fix_is_secondary_and_carries_the_fix(chart):
    """INC-3: Copy fix sits beside Apply (and beside Run apply / "I applied it"), a default button that copies the
    apply script, or the one proposed write as JSON, and only while the fix is still to be applied."""
    import json
    f = []
    out, w = resolve(chart, incident('copy-1', apply_action=DEPLOYMENT), 'copy apply')
    expect(f, 'with Apply: Apply, then Copy fix', items(w, 'incident-rem-apply-actions'), ['incident-rem-apply', 'incident-rem-copy-fix'])
    btn = w['incident-rem-copy-fix']
    expect(f, 'a default button, so Apply stays the step\'s one primary', (btn['type'], btn['label'], btn['labelKey']),
           ('default', 'Copy fix', 'app.incidents.remediation.copy-fix'))
    expect(f, 'it is a copy action', btn['actions']['copy'][0]['type'], 'copy')
    expect(f, 'with a script too, the script is what is copied', out['copyFixText'].startswith('#!'), True)
    out, w = resolve(chart, incident('copy-1b', apply_action=DEPLOYMENT, apply_script=False), 'copy write')
    expect(f, 'with only the write, it copies that write as JSON', sorted(json.loads(w['incident-rem-copy-fix']['actions']['copy'][0]['text'])),
           ['apiVersion', 'name', 'namespace', 'payload', 'resource', 'verb'])
    expect(f, 'a proposed write above Apply: no "No apply script." line', 'No apply script' in json.dumps(out), False)
    out_ns, _ = resolve(chart, incident('copy-1c', apply_script=False), 'no write, no script')
    expect(f, 'with neither a write nor a script the step says there is no script', 'No apply script' in json.dumps(out_ns), True)
    out, w = resolve(chart, incident('copy-2'), 'copy script')
    expect(f, 'script only: it copies the script', w['incident-rem-copy-fix']['actions']['copy'][0]['text'], out['copyFixText'])
    expect(f, 'and that is the apply script', out['copyFixText'].startswith('#!'), True)
    out, w = resolve(chart, incident('copy-3', state='Resolved'), 'copy resolved')
    expect(f, 'resolved: nothing left to copy', (out['canCopyFix'], 'incident-rem-copy-fix' in items(w, 'incident-rem-script-actions')), (False, False))
    return f


def check_runs_the_person_may_not_read_are_not_a_fix_never_applied(chart):
    """The runs are read as the caller. A refusal (403) or another failure leaves no list: the apply step then read "not applied yet" and the page looked as if no
    fix had been applied. It says refused / could not be read, and a cluster without the CRD (404) or a list with no run says nothing."""
    f = []
    cases = [('refused', [status(403, 'Forbidden')], 'denied', True, 'app.incidents.apply-runs.title-denied'),
             ('read failed', [status(500, 'InternalError')], 'unread', True, 'app.incidents.apply-runs.title-unread'),
             ('no CRD (404)', [status(404, 'NotFound')], 'ok', False, None),
             ('really none', runs_list(), 'ok', False, None),
             ('a run', runs_list(run('scr-3', 'scr-3-apply-1', 'Succeeded', 0)), 'ok', False, None)]
    for label, applies, read, unseen, key in cases:
        out, w = resolve(chart, incident('scr-3'), label, applies)
        expect(f, f'{label}: read', out['applyRunsRead'], read)
        expect(f, f'{label}: sections.applyRunsUnseen', out['sections']['applyRunsUnseen'], unseen)
        page = [i['resourceRefId'] for i in tbi.widget(chart, 'Flex', 'page-incident-detail', 'items', out, {'name': 'scr-3', 'namespace': NS})]
        expect(f, f'{label}: the notice is mounted only when the runs were not read', 'incident-apply-runs-unseen' in page, unseen)
        if key:
            expect(f, f'{label}: the notice names it', tbi.widget(chart, 'Alert', 'incident-apply-runs-unseen', 'titleKey', out, {'name': 'scr-3', 'namespace': NS}), key)
    return f


CHECKS = [
    check_runs_the_person_may_not_read_are_not_a_fix_never_applied,
    check_apply_patches_a_composition,
    check_copy_fix_is_secondary_and_carries_the_fix,
    check_step_text_is_one_catalog_message_with_params,
    check_apply_patches_a_deployment,
    check_apply_deletes_without_a_body,
    check_script_only_keeps_i_applied_it,
    check_no_button_once_applied_or_closed,
    check_run_apply_posts_an_incidentapply,
    check_apply_runs_tab,
    check_apply_step_shows_its_last_result,
    check_stale_apply_is_disabled_with_its_reason,
    check_reanalysing_a_stale_fix_says_so,
    check_no_fix_offers_no_apply,
]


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
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
