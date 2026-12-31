#!/usr/bin/env python3
"""/blueprints/onboard, step 3 (Sandbox test) and the Approve gate it feeds, over the chart's OWN jq. Admin-only; the platform (blueprint-sandbox and blueprint-rollout) is the authority.

WHAT IT PINS, because each is a way the page could say something the platform did not, or start something it should not:
  - There is no phase field: the page DERIVES it from three reads, as the caller. QUEUED: the request exists and the runner Job has not started. RUNNING: the request exists and the Job
    has started, and last-test does not name this run. DONE: last-test names the run. EXPIRED: the request is gone and last-test does not name the run. runId = "r" + the first 12 hex
    digits of the request's UID, dashes removed; the redirect after Run carries it (?run=), which is the only way a vanished request can be told from a run never made.
  - Only the LATEST result is shown. A result recorded for another digest is not this chart's result.
  - Passed, Passed (install-only) and Failed are three screens. A failed run's reason is shown VERBATIM, as plain text; a gloss is added only for the reasons the approved mockup draws one for.
  - Run is ONE create of the ConfigMap `run-<blueprint>` in the sandbox namespace, as the caller, with ONE data key `blueprint` and nothing else (no labels, no annotations).
    A viewer who is not a sandbox approver sees the button disabled, with its reason, never hidden. Run again stays after a pass, with the line that says what it does.
  - A refusal of the request is shown from its `blueprint-sandbox:` prefix on, never as the apiserver's 400; an existing request (409) says a run is already requested.
  - The reads are by LITERAL core and batch paths, and a 404 is data, not a failure.
WHAT THIS CANNOT TEST: the platform (the policies, the Job, the write-back), the apiserver, snowplow's injection of the groups and its cache, and how the frontend draws a disabled button or a time token.
Usage: test-blueprint-sandbox.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# The approve test's own helpers (render, jq, rec, tpl, the DOCS of the rendered chart) are the page's: one definition, loaded from the file next to this one.
spec = importlib.util.spec_from_file_location('approve_t', os.path.join(HERE, 'test-blueprint-approve.py'))
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)
failures = []
DOCS, RA, STAGES, NAME, D1, D2, jq, tpl, expr = A.DOCS, A.RA, A.STAGES, A.NAME, A.D1, A.D2, A.jq, A.tpl, A.expr

SANDBOX = 'krateo-sandbox'
UID = '3f9a1c7e-20b4-4c5d-8e11-0a1b2c3d4e5f'
RUN = 'r3f9a1c7e20b4'
OTHER_RUN = 'r0123456789ab'
STARTED = '2026-12-09T14:41:00Z'
FINISHED = '2026-12-09T14:47:00Z'
ADMIN = 'platform-admin@acme.example'
DEV = 'app-developer@acme.example'
NOT_ALLOWED_REASON = 'Needs membership of an approver group.'
AGAIN_LINE = 'A new run replaces this result; if it fails, Approve turns off.'


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def request(uid=UID, name=NAME):
    return {'apiVersion': 'v1', 'kind': 'ConfigMap',
            'metadata': {'name': f'run-{name}', 'namespace': SANDBOX, 'uid': uid, 'annotations': {'krateo.io/requested-by': ADMIN}},
            'data': {'blueprint': name}}


def job(started=True, active=1, deadline=2700):
    status = {}
    if started:
        status['startTime'] = STARTED
    if active:
        status['active'] = active
    return {'apiVersion': 'batch/v1', 'kind': 'Job', 'metadata': {'name': f'sandbox-runner-{RUN}', 'namespace': SANDBOX}, 'spec': ({'activeDeadlineSeconds': deadline} if deadline is not None else {}), 'status': status}


def result(word='Passed', run=RUN, reason=None, digest=D1, at=FINISHED):
    last = f'{word};{run};{at}' + (f';{reason}' if reason is not None else '')
    return {f'{NAME}.last-test': last, f'{NAME}.tested-digest': digest}


NOT_FOUND = [{'code': 404, 'message': 'not found'}]
FORBIDDEN = [{'code': 403, 'message': 'forbidden'}]


def sstate(req=None, jb=None, rollout=None, run='', groups=('admins',), settings='DEFAULT', username=ADMIN, record='DEFAULT', errors=None, step='sandbox'):
    """The page's state for ?step=sandbox. req/jb/rollout None = absent (a 404 on the read, which is data)."""
    d = dict(errors or {})
    d['name'] = NAME
    d['step'] = step
    if run:
        d['run'] = run
    d['username'] = username
    if groups is not None:
        d['groups'] = list(groups)
    d['record'] = A.rec() if record == 'DEFAULT' else record
    if req is not None:
        d['sbxRequest'] = req
    else:
        d.setdefault('sbxRequestError', NOT_FOUND)
    if jb is not None:
        d['sbxJob'] = jb
    if rollout is not None:
        d['rollout'] = A.CMAP(rollout)
    elif 'rolloutError' not in d:
        d['rollout'] = A.CMAP({})  # the component creates the ConfigMap empty: present, no keys = not tested yet
    st = {'approverGroups': '["admins"]'} if settings == 'DEFAULT' else settings
    if st is not None:
        d['approverSettings'] = A.CMAP(st)
    return jq(RA['spec']['filter'], d)


def sstate_pods(pl, **kw):
    """sstate with the sbxPod stage's answer added (None = not listed: the caller's errors say why)."""
    errors = dict(kw.pop('errors', None) or {})
    if pl is not None:
        errors['sbxPod'] = pl
    return sstate(errors=errors, **kw)


def sb(s):
    return s['sandbox']


def main():
    # --- the reads: LITERAL paths, 404 is data, and they run only for step=sandbox
    req_it = STAGES['sbxRequest']['dependsOn']['iterator']
    check('the request is read by a literal core path in the sandbox namespace', (STAGES['sbxRequest']['path'], STAGES['sbxRequest']['verb'], STAGES['sbxRequest'].get('continueOnError')),
          ('${ "/api/v1/namespaces/krateo-sandbox/configmaps/run-" + .name }', 'GET', True))
    check('the Job is read by a literal batch path, named from the request', (STAGES['sbxJob']['path'], STAGES['sbxJob']['verb'], STAGES['sbxJob'].get('continueOnError')),
          ('${ "/apis/batch/v1/namespaces/krateo-sandbox/jobs/sandbox-runner-" + .runId }', 'GET', True))
    check('the request is read only for step=sandbox with a record and a valid name', (jq(req_it, {'name': NAME, 'step': 'sandbox', 'record': A.rec()}), jq(req_it, {'name': NAME, 'step': 'approve', 'record': A.rec()}),
                                                                                  jq(req_it, {'name': NAME, 'step': 'sandbox'}), jq(req_it, {'name': 'Bad Name', 'step': 'sandbox', 'record': A.rec()})),
          ([{'name': NAME}], [], [], []))
    job_it = STAGES['sbxJob']['dependsOn']['iterator']
    check('the Job is named by "r" + the first 12 hex digits of the request UID, dashes removed', jq(job_it, {'sbxRequest': request()}), [{'runId': RUN}])
    check('no request (a 404 Status): no Job is read', (jq(job_it, {'sbxRequest': {'kind': 'Status', 'code': 404}}), jq(job_it, {})), ([], []))
    check('the rollout ConfigMap is read for step=sandbox too (the caller may read it only as an approver)', jq(STAGES['rollout']['dependsOn']['iterator'], {'step': 'sandbox', 'record': A.rec()}), [{'approve': True}])
    check('the approver settings are read for step=sandbox', jq(STAGES['approverSettings']['dependsOn']['iterator'], {'step': 'sandbox', 'record': A.rec()}), [{'approve': True}])
    check('no step=sandbox: nothing is derived', sstate(step='')['sandbox'], None)

    # --- the derived phase
    check('no request, no result: none', sb(sstate())['phase'], 'none')
    check('QUEUED: the request exists and there is no Job', sb(sstate(req=request()))['phase'], 'queued')
    check('QUEUED: the Job exists but has not started', sb(sstate(req=request(), jb=job(started=False, active=0)))['phase'], 'queued')
    check('RUNNING: the Job has started', sb(sstate(req=request(), jb=job()))['phase'], 'running')
    check('RUNNING: the Job is active', sb(sstate(req=request(), jb=job(started=False, active=1)))['phase'], 'running')
    check('RUNNING: an earlier run\'s result does not name this run', sb(sstate(req=request(), jb=job(), rollout=result(run=OTHER_RUN)))['phase'], 'running')
    check('QUEUED: an earlier run\'s result does not make this one done', sb(sstate(req=request(), rollout=result(run=OTHER_RUN)))['phase'], 'queued')
    check('the runId is "r" + 12 hex of the UID', sb(sstate(req=request(), jb=job()))['runId'], RUN)
    check('DONE: last-test names the run (the request is still there until the teardown)', sb(sstate(req=request(), jb=job(), rollout=result()))['phase'], 'done')
    check('DONE: and after the teardown, the run named by ?run=', sb(sstate(rollout=result(), run=RUN))['phase'], 'done')
    check('EXPIRED: the request is gone, ?run= names a run, and last-test does not name it', sb(sstate(run=RUN, rollout=result(run=OTHER_RUN)))['phase'], 'expired')
    check('EXPIRED: also when nothing was ever recorded', sb(sstate(run=RUN))['phase'], 'expired')
    check('a malformed ?run= names nothing', sb(sstate(run='r123', rollout=result(run=OTHER_RUN)))['phase'], 'done')
    check('a request that is another blueprint\'s is not this one', sb(sstate(req=request(name='other-bp')))['phase'], 'none')
    check('the latest recorded result, with no request and no ?run=, when it is for this digest', sb(sstate(rollout=result()))['phase'], 'done')
    check('a result for ANOTHER digest is not this chart\'s result', sb(sstate(rollout=result(digest=D2)))['phase'], 'none')
    check('a rollout ConfigMap that could not be read (not 403, not 404): unread', sb(sstate(rollout=None, errors={'rolloutError': [{'code': 500, 'message': 'boom'}]}))['phase'], 'unread')
    SERVER = [{'code': 500, 'message': 'boom'}]
    check('the request could not be read (500): unread, never "none" (which offers a second run) and never "expired"', (sb(sstate(errors={'sbxRequestError': SERVER}))['phase'], sb(sstate(run=RUN, errors={'sbxRequestError': SERVER}))['phase']), ('unread', 'unread'))
    check('the request could not be read (transport error): unread', sb(sstate(errors={'sbxRequestError': ['dial tcp: connection refused']}))['phase'], 'unread')
    check('the request read was refused (403): as before, this role does not run tests (not "unread")', sb(sstate(errors={'sbxRequestError': FORBIDDEN}))['phase'], 'none')
    check('the request read worked and there is none (404): none, as before', sb(sstate(errors={'sbxRequestError': NOT_FOUND}))['phase'], 'none')
    check('the Job could not be read (500) while the request is there: unread, never "queued"', sb(sstate(req=request(), errors={'sbxJobError': SERVER}))['phase'], 'unread')
    check('the Job is not there yet (404) while the request is: queued, as before', sb(sstate(req=request(), errors={'sbxJobError': NOT_FOUND}))['phase'], 'queued')
    check('last-test in a shape the platform does not write: unread, never a result', sb(sstate(rollout={f'{NAME}.last-test': f'Maybe;{RUN};y', f'{NAME}.tested-digest': D1}, run=RUN))['phase'], 'unread')
    check('only the latest is shown: a new request over an old pass is queued', sb(sstate(req=request(), rollout=result(run=OTHER_RUN, at='2026-12-08T10:00:00Z')))['phase'], 'queued')

    # --- the three results, verbatim
    al = lambda a: a and {k: v for k, v in a.items() if k not in ('id', 'params')}   # the alert's catalog key and params are checked on their own
    nokey = lambda items: [{k: v for k, v in i.items() if k not in ('valueKey', 'valueParams', 'valueStyle')} for i in items]
    s = sb(sstate(req=request(), jb=job(), rollout=result('Passed')))
    check('Passed: no banner (the Result row says Passed), the plain namespace line, the facts, the tested digest as the mockup writes it', (s['kind'], s['alert'], s['passedNote'], s['facts']['title'], [(i['label'], i['value']) for i in s['facts']['items']]),
          ('passed', None, True, 'Result',
           [('Result', 'Passed'), ('Run', RUN), ('Finished at', FINISHED), ('Cleaning up for', FINISHED), ('Tested digest', 'sha256:7f3c…7f3c')]))
    check('every fact value of a result is a word with a catalog key, set as text; run id, digest and time stay code', [(i['label'], i.get('valueKey'), i.get('valueStyle')) for i in s['facts']['items']],
          [('Result', 'app.blueprint-onboarding.sandbox.value-passed', 'text'), ('Run', None, None), ('Finished at', None, None), ('Cleaning up for', None, None), ('Tested digest', None, None)])
    check('the buttons name their label and note by key', [(r['label'], r['labelId'], r.get('noteId')) for r in (sb(sstate())['run'], sb(sstate(req=request(), rollout=result()))['run'], sb(sstate(groups=('developers',), settings={'approverGroups': '["admins"]'}, username='dev'))['run'])],
          [('Run in sandbox', 'run', ''), ('Run again', 'run-again', 'rerun'), ('Run in sandbox', 'run', 'need-approver')])
    check('the finish time is a browser token (format), never text built in jq', [i.get('format') for i in s['facts']['items']], [None, None, 'moment', 'age', None])
    s = sb(sstate(req=request(), jb=job(), rollout=result('Passed (install-only)')))
    check('Passed (install-only): its own screen, a warning that says what was and was not tested', (s['kind'], s['alert']['type'], s['alert']['text'], s['facts']['items'][0]['value']),
          ('installOnly', 'warning', 'openstack-vm 1.4.2 passed as install only. This blueprint is metered by the host, so the run checked that it installs and becomes healthy. It did not check usage reporting, because there is none to check in the sandbox.', 'Passed (install only)'))
    check('both passes offer the way on, and only they do', (sb(sstate(req=request(), rollout=result('Passed')))['next'], sb(sstate(req=request(), rollout=result('Passed (install-only)')))['next'], sb(sstate(req=request(), rollout=result('Failed', reason='verdict:fail')))['next'], sb(sstate())['next']),
          (True, True, False, False))
    s = sb(sstate(req=request(), jb=job(), rollout=result('Failed', reason='install:not-ready:deployment/openstack-vm-api')))
    check('Failed: the reason VERBATIM, the sentence, the facts under the failed label', (s['kind'], al(s['alert']), s['reason'], s['facts']['items'][-1]['label']),
          ('failed', {'type': 'error', 'text': 'openstack-vm 1.4.2 failed its sandbox test. The sandbox namespace was deleted when the result was written.'}, 'install:not-ready:deployment/openstack-vm-api', 'Tested digest'))
    check('a pass and a failure both say Tested digest (one key)', (sb(sstate(req=request(), rollout=result('Passed')))['facts']['items'][-1]['label'],), ('Tested digest',))
    check('a reason with a semicolon is kept whole, as recorded', sb(sstate(req=request(), rollout=result('Failed', reason='a;b')))['reason'], 'a;b')
    check('markup in a reason is text: it is carried as a string and never interpreted', sb(sstate(req=request(), rollout=result('Failed', reason='<b>x</b>')))['reason'], '<b>x</b>')
    s = sb(sstate(req=request(), jb=job(), rollout=result('Failed', reason='deadline-exceeded')))
    check('Failed on the deadline: its own sentence, from the Job\'s 45 min (2700 s)', s['alert']['text'],
          'openstack-vm 1.4.2 failed its sandbox test. The run did not finish within its 45 min (2700 s) deadline. The sandbox namespace was deleted when the result was written.')
    check('the same sentence once the Job is gone, from the chart\'s deadline value', sb(sstate(rollout=result('Failed', reason='deadline-exceeded'), run=RUN))['alert']['text'],
          'openstack-vm 1.4.2 failed its sandbox test. The run did not finish within its 45 min (2700 s) deadline. The sandbox namespace was deleted when the result was written.')

    # --- the glosses: only the ones the mockup draws
    gl = lambda r: sb(sstate(req=request(), rollout=result('Failed', reason=r)))['gloss']  # noqa: E731
    for r, g in (('install:not-ready:deployment/openstack-vm-api', 'The blueprint was installed in the sandbox, but a workload did not become ready.'),
                 ('deadline-exceeded', 'The run took longer than its deadline and was stopped.'),
                 ('install:helm-failed', 'The blueprint could not be installed in the sandbox.'),
                 ('preflight:digest-moved', 'The run stopped before installing: the chart at this version no longer matches the validated digest.'),
                 ('runner-failed', 'The sandbox runner itself failed, so the blueprint was not tested.'),
                 ('reason-malformed', 'The run failed, but the reason it recorded could not be read.'),
                 ('verdict:fail', "The blueprint installed, but the run's verdict was negative."),
                 ('verdict:declared-missing,health-not-ok', "The blueprint installed, but the run's verdict was negative."),
                 ('verdict-unavailable', 'The blueprint installed, but the run could not get a verdict.')):
        check(f'gloss for {r}', gl(r), g)
    # The runner's sandbox-values refusal (any <why>): the sandbox installs with real values and takes them from the chart's sandbox-values.yaml only; the gloss says so and points at Validate's list.
    sv = lambda r: sb(sstate(req=request(), rollout=result('Failed', reason=r)))  # noqa: E731
    check('gloss for preflight:sandbox-values:schema names sandbox-values.yaml and Validate, and its paragraph key', (sv('preflight:sandbox-values:schema')['gloss'][:60], sv('preflight:sandbox-values:schema')['glossId'], sv('preflight:sandbox-values:oversize')['glossId']),
          ("The run stopped before installing: the chart's values, with ", 'gloss-sandbox-values', 'gloss-sandbox-values'))
    check('a reason the mockup draws no gloss for gets none (the reason is still shown)', (gl('preflight:not-a-chart'), gl('something-new'), sb(sstate(req=request(), rollout=result('Failed', reason='preflight:not-a-chart')))['reason']),
          ('', '', 'preflight:not-a-chart'))
    check('a pass has no gloss and no reason', (sb(sstate(req=request(), rollout=result('Passed')))['gloss'], sb(sstate(req=request(), rollout=result('Passed')))['reason']), ('', ''))

    # --- queued, running, expired
    s = sb(sstate(req=request()))
    check('QUEUED: the sentence and the facts, who asked', (al(s['alert']), s['facts']['title'], [(i['label'], i['value']) for i in s['facts']['items']]),
          ({'type': 'info', 'text': 'Run requested. It is waiting for a runner; the namespace is created when the runner starts. Nothing is running yet.'}, 'Run', [('Status', 'Queued'), ('Run', RUN), ('Requested by', ADMIN)]))
    s = sb(sstate(req=request(), jb=job()))
    check('RUNNING: the sentence carries the stage, the age and the latest stop; the facts keep the run id alone, not the same things again', (al(s['alert']), nokey(s['facts']['items'])),
          ({'type': 'info', 'text': f'Running, started {{ago:{STARTED}}}. It stops by {{moment:2026-12-09T15:26:00Z}} at the latest.'},
           [{'label': 'Run', 'labelKey': 'app.blueprint-onboarding.label.run', 'value': RUN}]))
    check('RUNNING: a Job with no start time keeps the status, the elapsed time and the deadline as facts', [i['label'] for i in sb(sstate(req=request(), jb=job(started=False, active=1)))['facts']['items']], ['Status', 'Run', 'Deadline'])
    s = sb(sstate(run=RUN, rollout=result(run=OTHER_RUN)))
    check('EXPIRED: plainly nothing was recorded', (al(s['alert']), [(i['label'], i['value']) for i in s['facts']['items']]),
          ({'type': 'warning', 'text': "No result was recorded for this run. The request has expired (the 2 h limit removed it) and the blueprint's last-test does not name it. Nothing is known about whether it passed. Run again to get a result."},
           [('Status', 'No result'), ('Run', RUN), ('Request', 'gone'), ('last-test', 'does not name this run')]))


    # --- the phase the runner records on its pod (blueprint-sandbox, "The phase"): shown only when recorded, and only as recorded
    PHASE_AT = '2026-12-09T14:43:10Z'

    def pods(*items, kind='PodsList'):
        # snowplow names a list from the PLURAL ("PodsList", listenvelope.KindFor); the API server says "PodList". Both are this list.
        return {'kind': kind, 'items': list(items)}

    def pod(run=RUN, phase=None, at=PHASE_AT):
        ann = {}
        if phase is not None:
            ann['krateo.io/sandbox-phase'] = phase
        if at is not None:
            ann['krateo.io/sandbox-phase-at'] = at
        return {'kind': 'Pod', 'metadata': {'name': f'sandbox-runner-{run}-x', 'labels': {'krateo.io/sandbox-run-id': run}, 'annotations': ann}}

    def with_pods(pl, **kw):
        # sstate has no pod argument: read the filter with the list added (a list that could not be read is an error key, never a phase)
        return sstate_pods(pl, **kw)

    st = lambda x: (sb(x)['stage'], [(i['label'], i['value'], i.get('valueKey'), i.get('format')) for i in sb(x)['facts']['items'] if i['label'] in ('Status', 'In this phase')])  # noqa: E731
    check('PHASE: installing, recorded: the stage and since when it began are the sentence\'s, not facts again', st(with_pods(pods(pod(phase='installing')), req=request(), jb=job())),
          ({'name': 'installing', 'at': PHASE_AT, 'since': PHASE_AT}, []))
    check('PHASE: the API server\'s own list name is read too', st(with_pods(pods(pod(phase='installing'), kind='PodList'), req=request(), jb=job()))[0]['name'], 'installing')
    check('PHASE: a list that is neither is not read', st(with_pods(pods(pod(phase='installing'), kind='List'), req=request(), jb=job()))[0]['name'], 'running')
    # ONE sentence says the stage, since when and the latest the run can end. The latest end is the Job's own start plus ITS deadline; a Job with no
    # deadline of its own gives the plain running sentence, never a figure taken from a chart value; a Job with no start time gives the plain running sentence.
    al_full = lambda x: (sb(x)['alert']['id'], sb(x)['alert']['params'], sb(x)['alert']['text'])  # noqa: E731
    check('SENTENCE: installing, recorded: the stage, the phase time as an age token, the latest stop as a moment token',
          al_full(with_pods(pods(pod(phase='installing')), req=request(), jb=job())),
          ('running-started', {'stage': 'installing', 'started': f'{{ago:{PHASE_AT}}}', 'until': '{moment:2026-12-09T15:26:00Z}'},
           f'Installing, started {{ago:{PHASE_AT}}}. It stops by {{moment:2026-12-09T15:26:00Z}} at the latest.'))
    check('SENTENCE: testing, recorded', al_full(with_pods(pods(pod(phase='testing')), req=request(), jb=job()))[1]['stage'], 'testing')
    check('SENTENCE: nothing recorded: Running, counted from the Job start, still with the latest stop', al_full(with_pods(pods(pod()), req=request(), jb=job())),
          ('running-started', {'stage': 'running', 'started': f'{{ago:{STARTED}}}', 'until': '{moment:2026-12-09T15:26:00Z}'},
           f'Running, started {{ago:{STARTED}}}. It stops by {{moment:2026-12-09T15:26:00Z}} at the latest.'))
    check('SENTENCE: the Job\'s own deadline is the latest stop', al_full(sstate(req=request(), jb=job(deadline=600)))[1]['until'], '{moment:2026-12-09T14:51:00Z}')
    check('SENTENCE: no deadline on the Job: the plain running sentence, no figure taken from the chart value', al_full(sstate(req=request(), jb=job(deadline=None)))[0], 'running')
    check('SENTENCE: no deadline, installing: still the plain running sentence', al_full(with_pods(pods(pod(phase='installing')), req=request(), jb=job(deadline=None)))[0], 'running')
    check('SENTENCE: a deadline of 0 or a text is not a deadline', [al_full(sstate(req=request(), jb=job(deadline=d)))[0] for d in (0, '2700')], ['running', 'running'])
    check('FACTS: no deadline on the Job: the sentence does not carry the time, so the facts keep their elapsed time and the existing Deadline row', [i['label'] for i in sb(sstate(req=request(), jb=job(deadline=None)))['facts']['items']], ['Status', 'Run', 'Elapsed', 'Deadline'])
    check('SENTENCE: no Job start time: the plain running sentence, no made-up time', sb(sstate(req=request(), jb={'kind': 'Job', 'metadata': {'name': 'x'}, 'status': {'active': 1}}))['alert']['id'], 'running')
    # LIVE REFRESH (snowplow's rules): the pod is a LIST with a labelSelector; the request, the Job and the result are read by name and may be missing;
    # nothing in this RESTAction reads a Secret, limits a list or calls outside the cluster.
    pod_path = STAGES['sbxPod']['path']
    check('LIVE: the pod is a list with a labelSelector on the run id', ('/pods?labelSelector=' in pod_path, 'krateo.io%2Fsandbox-run-id%3D' in pod_path, '/pods/' in pod_path), (True, True, False))
    check('LIVE: the request, the Job and the result are read by name and a missing one is data', [(n, bool(STAGES[n].get('continueOnError')), bool(STAGES[n].get('errorKey'))) for n in ('sbxRequest', 'sbxJob', 'rollout')],
          [('sbxRequest', True, True), ('sbxJob', True, True), ('rollout', True, True)])
    check('LIVE: no Secret, no limit, no outside call in the state RESTAction', [n for n, st in STAGES.items() if 'secrets' in str(st.get('path', '')) or 'limit=' in str(st.get('path', '')) or 'endpointRef' in st], [])
    check('PHASE: testing, recorded', st(with_pods(pods(pod(phase='testing')), req=request(), jb=job()))[0]['name'], 'testing')
    check('PHASE: nothing recorded (an older runner): Running, counted from the Job start, no phase shown', st(with_pods(pods(pod()), req=request(), jb=job())),
          ({'name': 'running', 'since': STARTED}, []))
    check('PHASE: no pod listed yet: Running', st(with_pods(pods(), req=request(), jb=job()))[0]['name'], 'running')
    check('PHASE: the pod of ANOTHER run is not this run\'s', st(with_pods(pods(pod(run=OTHER_RUN, phase='testing')), req=request(), jb=job()))[0]['name'], 'running')
    check('PHASE: a word the runner does not write is never shown', st(with_pods(pods(pod(phase='cleaning-up')), req=request(), jb=job()))[0]['name'], 'running')
    check('PHASE: a time that is not UTC RFC 3339 is never shown', st(with_pods(pods(pod(phase='testing', at='yesterday')), req=request(), jb=job()))[0]['name'], 'running')
    check('PHASE: a phase with no time is never shown', st(with_pods(pods(pod(phase='testing', at=None)), req=request(), jb=job()))[0]['name'], 'running')
    check('PHASE: the pods could not be read (403): Running, not a phase', st(with_pods(None, req=request(), jb=job(), errors={'sbxPodError': FORBIDDEN}))[0]['name'], 'running')
    # the guard does not enforce the order (testing may be followed by installing): the page shows the phase as recorded and derives no duration between phases
    check('PHASE: a phase recorded out of order is shown as recorded, with its own time and no derived duration', st(with_pods(pods(pod(phase='installing', at='2026-12-09T14:40:00Z')), req=request(), jb=job()))[0],
          {'name': 'installing', 'at': '2026-12-09T14:40:00Z', 'since': '2026-12-09T14:40:00Z'})
    check('PHASE: queued shows no phase even if a stale pod says one', st(with_pods(pods(pod(phase='testing')), req=request()))[0]['name'], 'queued')
    done = with_pods(pods(), req=request(), jb=job(started=True, active=0), rollout=result())
    check('CLEANING UP: the result names the run and the request still exists: since when the result was written', sb(done)['stage'], {'name': 'cleaning-up', 'since': FINISHED})
    check('CLEANING UP: the request is gone: nothing is cleaning up', sb(with_pods(pods(), run=RUN, rollout=result()))['stage'], None)
    check('CLEANING UP: the result has no time: no "since when" is made up', sb(with_pods(pods(), req=request(), jb=job(), rollout={f'{NAME}.last-test': f'Passed;{RUN}', f'{NAME}.tested-digest': D1}))['stage'], None)

    # --- the Run button: who, when, and what it says
    run = lambda s: (sb(s)['run']['label'], sb(s)['run']['primary'], sb(s)['run']['can'], sb(s)['run']['note'])  # noqa: E731
    check('S1: Run in sandbox, primary, enabled, no note', run(sstate()), ('Run in sandbox', True, True, ''))
    check('S2: disabled, "A run is already requested for this blueprint."', run(sstate(req=request())), ('Run in sandbox', True, False, 'A run is already requested for this blueprint.'))
    check('S3: disabled, "A run is in progress."', run(sstate(req=request(), jb=job())), ('Run in sandbox', True, False, 'A run is in progress.'))
    check('S4: Run again stays after a pass, default, with the line that says what it does (ruling a)', run(sstate(req=request(), rollout=result())), ('Run again', False, True, AGAIN_LINE))
    check('S5: and after a pass that is install only', run(sstate(req=request(), rollout=result('Passed (install-only)'))), ('Run again', False, True, AGAIN_LINE))
    check('S6: Run again, primary, after a failure, no line', run(sstate(req=request(), rollout=result('Failed', reason='verdict:fail'))), ('Run again', True, True, ''))
    check('S9: Run again, primary, after an expired run', run(sstate(run=RUN)), ('Run again', True, True, ''))
    dev = dict(groups=('developers',), settings={'approverGroups': '["admins"]'}, username=DEV)
    check('S10: a viewer in no approver group sees it disabled, with the reason', run(sstate(**dev)), ('Run in sandbox', True, False, NOT_ALLOWED_REASON))
    check('S10: the "Not allowed" alert is only for a viewer who cannot run, and only where no run is recorded', (sb(sstate(**dev))['notAllowed'], sb(sstate())['notAllowed'], sb(sstate(req=request(), **dev))['notAllowed']), (True, False, False))
    forbidden = dict(groups=('developers',), settings=None, username=DEV, errors={'approverSettingsError': FORBIDDEN, 'rolloutError': FORBIDDEN})
    check('S10: a 403 on the approver settings is how the platform says "not an approver" (its Role names the groups)', (run(sstate(**forbidden)), sb(sstate(**forbidden))['notAllowed'], sb(sstate(**forbidden))['phase']),
          (('Run in sandbox', True, False, NOT_ALLOWED_REASON), True, 'none'))
    check('approver groups that cannot be read at all: disabled with the same reason, no claim about the viewer', (run(sstate(groups=('admins',), settings=None)), sb(sstate(groups=('admins',), settings=None))['notAllowed']),
          (('Run in sandbox', True, False, NOT_ALLOWED_REASON), False))
    check('Run again after a pass is disabled for a viewer who cannot run', run(sstate(req=request(), rollout=result(), **dev))[2:], (False, NOT_ALLOWED_REASON))
    check('a viewer in one of several approver groups can run', run(sstate(groups=('x', 'ops'), settings={'approverGroups': '["admins","ops"]'}))[2], True)

    # --- Run writes ONE ConfigMap, as the caller, and nothing else
    btn = DOCS[('Button', 'blueprint-sandbox-run')]
    s = sstate()
    pay = tpl(btn, s, 'actions.rest[0].payload')
    check('the request: kind, name, namespace', (pay['kind'], pay['metadata']), ('ConfigMap', {'name': f'run-{NAME}', 'namespace': SANDBOX}))
    check('the request carries ONE data key, `blueprint`, and no labels or annotations', (pay['data'], 'labels' in pay['metadata'], 'annotations' in pay['metadata'], sorted(pay)), ({'blueprint': NAME}, False, False, ['apiVersion', 'data', 'kind', 'metadata']))
    ref = btn['spec']['resourcesRefsTemplate'][0]
    check('Run is a POST of a ConfigMap into the sandbox namespace, named run-<blueprint>', (ref['template']['verb'], ref['template']['resource'], ref['template']['namespace'], jq(expr(ref['template']['name']), s)),
          ('POST', 'configmaps', SANDBOX, f'run-{NAME}'))
    offered = lambda st: jq(expr(ref['iterator']), st)  # noqa: E731
    check('the write is offered only to a sandbox approver with a username, and not while a run is queued or running',
          (len(offered(s)), offered(sstate(**dev)), offered(sstate(username='')), offered(sstate(req=request())), offered(sstate(req=request(), jb=job())), len(offered(sstate(req=request(), rollout=result())))), (1, [], [], [], [], 1))
    check('the headers say JSON', btn['spec']['widgetData']['actions']['rest'][0]['headers'], ['Content-Type: application/json'])
    nav = tpl(btn, s, 'actions.rest[0].onSuccessNavigateTo')
    check('after Run the page carries the run, from the created object\'s UID (the inner expression is resolved by the browser)', jq(expr(nav), {'response': {'metadata': {'uid': UID}}}), f'/blueprints/onboard?name={NAME}&step=sandbox&run={RUN}')
    check('the live button is primary on a first run, default after a pass, primary after a failure', (tpl(btn, sstate(), 'type'), tpl(btn, sstate(req=request(), rollout=result()), 'type'), tpl(btn, sstate(req=request(), rollout=result('Failed', reason='verdict:fail')), 'type')), ('primary', 'default', 'primary'))
    off = DOCS[('Button', 'blueprint-sandbox-run-off')]
    check('the disabled one is the same button, with no action that writes', (off['spec']['widgetData']['disabled'], 'rest' in off['spec']['widgetData']['actions'], off['spec'].get('resourcesRefsTemplate'), tpl(off, sstate(req=request()), 'labelKey')), (True, False, None, 'app.blueprint-onboarding.sandbox.run'))
    box = DOCS[('Flex', 'blueprint-sandbox-run-box')]
    ids = lambda w, st: [i['resourceRefId'] for i in tpl(w, st, 'items')]  # noqa: E731
    check('the box: the live button, or the disabled one, and the note when there is one', (ids(box, sstate()), ids(box, sstate(req=request())), ids(box, sstate(req=request(), rollout=result())), ids(box, sstate(req=request(), rollout=result('Failed', reason='verdict:fail')))),
          (['blueprint-sandbox-run'], ['blueprint-sandbox-run-off', 'blueprint-sandbox-note'], ['blueprint-sandbox-run', 'blueprint-sandbox-note'], ['blueprint-sandbox-run']))
    check('the note is the line under the button', tpl(DOCS[('Paragraph', 'blueprint-sandbox-note')], sstate(req=request(), rollout=result()), 'textKey'), 'app.blueprint-onboarding.sandbox.note-rerun')

    # --- a refusal is shown from its prefix on, never as "400 Bad Request"
    refuse = lambda body: jq(expr(btn['spec']['widgetData']['actions']['rest'][0]['errorMessage']), {'response': body})  # noqa: E731
    wrap = 'admission webhook "vpol.validate.kyverno.svc-fail" denied the request: Policy krateo-sandbox-request failed: '
    for m in ('only rollout approvers can start a sandbox test.', f'{NAME}: no blueprint record exists; register the blueprint first.', f"{NAME}: the record's current version is not validated; validate it before testing.",
              'too many sandbox tests are running (5); try again when one has finished.'):
        check(f'refusal shown from the prefix: {m[:40]}', refuse({'kind': 'Status', 'code': 400, 'message': wrap + 'blueprint-sandbox: ' + m}), m)
    check('an existing request (409): a run is already requested', refuse({'kind': 'Status', 'code': 409, 'reason': 'AlreadyExists', 'message': f'configmaps "run-{NAME}" already exists'}), 'A run is already requested for this blueprint.')
    check('any other failure is shown as it came, never rewritten', refuse({'kind': 'Status', 'code': 403, 'message': 'configmaps is forbidden: User cannot create resource'}), 'configmaps is forbidden: User cannot create resource')
    check('the prefix must not start inside a longer name', refuse({'message': 'x-blueprint-sandbox: y'}), 'x-blueprint-sandbox: y')

    # --- the widgets per phase (the mockup's screens)
    card = DOCS[('Card', 'blueprint-onboard-sandbox')]
    acts = DOCS[('Flex', 'blueprint-sandbox-actions')]   # the buttons: the last item of the card body, a Flex that wraps (the card footer does not wrap: at 390px they were cut)
    cid = lambda st: ([i['resourceRefId'] for i in tpl(card, st, 'items') if i['resourceRefId'] not in ('blueprint-sandbox-actions', 'blueprint-sandbox-values-box', 'blueprint-sandbox-run-gated', 'blueprint-sandbox-continue-box')], [i['resourceRefId'] for i in tpl(acts, st, 'items')])  # noqa: E731
    check('the buttons wrap: a Flex with wrap, last in the card body, and the card has no footer', (acts['spec']['widgetData'].get('vertical'), [i['resourceRefId'] for i in tpl(card, sstate(), 'items')][-1], 'footer' in card['spec']['widgetData'], 'footer' in [t['forPath'] for t in card['spec'].get('widgetDataTemplate', [])]), (True, 'blueprint-sandbox-run-gated', False, False))  # no run in flight: the gated Run (blueprint-sandbox-run-gated) is last, after the values panel; while one is, blueprint-sandbox-actions is (test-blueprint-sandbox-values.py)
    cbox = DOCS[('Flex', 'blueprint-sandbox-continue-box')]['spec']['widgetData']
    check('the run box starts at the left edge, Continue to Approve sits at the right under it', (acts['spec']['widgetData'].get('align'), cbox.get('justify'), [i['resourceRefId'] for i in cbox['items']]), ('stretch', 'flex-end', ['blueprint-onboard-continue-approve']))
    check('S1: the requirements block stands above Run', cid(sstate()), (['blueprint-sandbox-intro', 'blueprint-sandbox-sends', 'blueprint-sandbox-prereq-block'], ['blueprint-sandbox-run-box']))
    check('S10: no requirements block (the person cannot run, so a requirement is nothing they can act on)', cid(sstate(**dev)), (['blueprint-sandbox-intro', 'blueprint-sandbox-notallowed', 'blueprint-sandbox-sends'], ['blueprint-sandbox-run-box']))
    check('S2 and S3', (cid(sstate(req=request())), cid(sstate(req=request(), jb=job()))), ((['blueprint-sandbox-result', 'blueprint-sandbox-facts'], ['blueprint-sandbox-run-box']),) * 2)
    check('S4 and S5: the result, the facts; Run again and Continue to Approve', (cid(sstate(req=request(), rollout=result())), cid(sstate(req=request(), rollout=result('Passed (install-only)')))),
          ((['blueprint-sandbox-deleted', 'blueprint-sandbox-facts'], ['blueprint-sandbox-run-box', 'blueprint-sandbox-continue-box']),
           (['blueprint-sandbox-result', 'blueprint-sandbox-facts'], ['blueprint-sandbox-run-box', 'blueprint-sandbox-continue-box'])))
    check('S6: the failed alert with the reason, the gloss, the facts; Run again only', cid(sstate(req=request(), rollout=result('Failed', reason='install:helm-failed'))),
          (['blueprint-sandbox-failed', 'blueprint-sandbox-gloss', 'blueprint-sandbox-facts', 'blueprint-sandbox-prereq-block'], ['blueprint-sandbox-run-box']))
    check('a reason with no gloss: no gloss widget', cid(sstate(req=request(), rollout=result('Failed', reason='preflight:not-a-chart')))[0], ['blueprint-sandbox-failed', 'blueprint-sandbox-facts', 'blueprint-sandbox-prereq-block'])
    # THE REQUIREMENTS BLOCK belongs where a run can be started or repeated: before the first run, after a failure and after an expired result; NOT while a run is going on or unread,
    # NOT for a person who cannot run, and after a pass ONLY when something is missing (a requirement that is met, or one that could not be checked, is nothing to act on then).
    for nm, st in (('S2 queued', sstate(req=request())), ('S3 running', sstate(req=request(), jb=job())), ('S9 expired', sstate(run=RUN))):
        check(f'{nm}: the block is there only where a run can be repeated', 'blueprint-sandbox-prereq-block' in cid(st)[0], nm == 'S9 expired')
    passed = sstate(req=request(), rollout=result('Passed (install-only)'))
    check('after a pass the block is left out when nothing is missing (could not be checked, all met)', [('blueprint-sandbox-prereq-block' in cid(dict(passed, prereq={'state': k, 'count': 1, 'tone': 'info', 'rows': [], 'retry': False}))[0]) for k in ('nocheck', 'unchecked', 'allmet')], [False, False, False])
    check('after a pass the block comes back when a requirement is not met or not found', [('blueprint-sandbox-prereq-block' in cid(dict(passed, prereq={'state': k, 'count': 1, 'tone': 'warning', 'rows': [], 'retry': False}))[0]) for k in ('notmet', 'notfound')], [True, True])
    check('S9: the result expired, a new run can be started, so the block stands there too', cid(sstate(run=RUN)), (['blueprint-sandbox-result', 'blueprint-sandbox-facts', 'blueprint-sandbox-prereq-block'], ['blueprint-sandbox-run-box']))
    check('unread: the sentence, and Check again', cid(sstate(rollout=None, errors={'rolloutError': [{'code': 500, 'message': 'x'}]})), (['blueprint-sandbox-result'], ['blueprint-approve-again']))
    check('the unread sentence is the one the Approve card already says', sb(sstate(rollout=None, errors={'rolloutError': [{'code': 500, 'message': 'x'}]}))['alert']['text'], 'The sandbox test result could not be read. Check again in a moment.')
    page = DOCS[('Flex', 'page-blueprint-onboard')]
    check('the page shows step 3 on ?step=sandbox', [i['resourceRefId'] for i in tpl(page, sstate(), 'items')][-1], 'blueprint-onboard-sandbox')
    check('the card holds one primary button: Run, or Run again after a failure, or Continue to Approve after a pass',
          (tpl(DOCS[('Button', 'blueprint-sandbox-run')], sstate(req=request(), rollout=result()), 'type'), DOCS[('Button', 'blueprint-onboard-continue-approve')]['spec']['widgetData']['type']), ('default', 'primary'))

    # --- the widgets that carry the strings
    ro = sstate(req=request(), rollout=result('Passed (install-only)'))
    check('the alert widget carries type, text, catalog key and params from the state', tuple(tpl(DOCS[('Alert', 'blueprint-sandbox-result')], ro, k) for k in ('type', 'descriptionKey', 'descriptionParams')),
          ('warning', 'app.blueprint-onboarding.sandbox.alert-install-only', {'what': 'openstack-vm 1.4.2'}))
    check('a pass has the plain line, not a banner', (tpl(DOCS[('Paragraph', 'blueprint-sandbox-deleted')], {}, 'text') if False else DOCS[('Paragraph', 'blueprint-sandbox-deleted')]['spec']['widgetData']['text'], DOCS[('Paragraph', 'blueprint-sandbox-deleted')]['spec']['widgetData']['textKey']), ('The sandbox namespace was deleted when the result was written.', 'app.blueprint-onboarding.sandbox.namespace-deleted'))
    fl = DOCS[('Alert', 'blueprint-sandbox-failed')]
    fs = sstate(req=request(), rollout=result('Failed', reason='install:not-ready:deployment/openstack-vm-api'))
    check('the failed alert: error, the reason in a labelled monospace box that is open', (tpl(fl, fs, 'type'), tpl(fl, fs, 'rows'), fl['spec']['widgetData']['rowsMonospace'], fl['spec']['widgetData']['rowsFold']),
          ('error', ['install:not-ready:deployment/openstack-vm-api'], True, {'label': 'Reason, as recorded', 'labelKey': 'app.blueprint-onboarding.sandbox.reason-label', 'open': True}))
    check('the gloss widget names its catalog key; its literal is the sentence (fallback)', (tpl(DOCS[('Paragraph', 'blueprint-sandbox-gloss')], fs, 'textKey'), sb(fs)['gloss']), ('app.blueprint-onboarding.sandbox.gloss-not-ready', 'The blueprint was installed in the sandbox, but a workload did not become ready.'))
    cg = sstate(req=request(), rollout=result('Failed', reason='install:contract:usage-metrics'))
    check('a contract reason names its own gloss key', tpl(DOCS[('Paragraph', 'blueprint-sandbox-gloss')], cg, 'textKey'), 'app.blueprint-onboarding.sandbox.gloss-contract-usage-metrics')
    fd = DOCS[('Descriptions', 'blueprint-sandbox-facts')]
    check('the facts widget has no title of its own (not set by the state, not static: the rows say what they are)', ('title' in fd['spec']['widgetData'], [w['forPath'] for w in fd['spec'].get('widgetDataTemplate', [])], [i['label'] for i in tpl(fd, fs, 'items')]), (False, ['items'], ['Result', 'Run', 'Finished at', 'Cleaning up for', 'Tested digest']))
    sends = tpl(DOCS[('Descriptions', 'blueprint-sandbox-sends')], sstate(), 'items')
    check('What Run sends: the request, its one key, and that the rest is the validated record\'s', [(i['label'], i['value']) for i in sends],
          [('Request', f'ConfigMap run-{NAME} in namespace {SANDBOX}'), ('Its one key', f'blueprint: {NAME}'), ('Everything else', 'version 1.4.2, digest sha256:7f3c…7f3c and the chart\'s own values come from the validated record. Values typed for the test are kept apart; the sandbox reads them when it starts. The page sends nothing else.')])
    check('Not allowed names the viewer and the approver groups, as drawn', tpl(DOCS[('Alert', 'blueprint-sandbox-notallowed')], sstate(**dev), 'description'),
          f'Only members of the approver groups (by default, admins) can run a sandbox test. You are signed in as {DEV}, who is not in one of them. Ask an approver to run it.')
    check('the intro says what a run is', DOCS[('Alert', 'blueprint-sandbox-intro')]['spec']['widgetData']['description'],
          'A run creates a fresh, locked-down namespace (bp-sbx-<runId>: resource quota, no tenant access, default-deny network), installs the blueprint in it and tests it. The namespace is deleted as soon as the result is written, whether it passed or failed.')

    # --- the rail
    rail = DOCS[('Steps', 'blueprint-onboard-rail')]
    st = lambda s: [i['status'] for i in tpl(rail, s, 'items')]  # noqa: E731
    check('rail: queued and running are in progress', (st(sstate(req=request()))[:3], st(sstate(req=request(), jb=job()))[:3]), (['finish', 'finish', 'process'],) * 2)
    check('rail: a pass finishes step 3', st(sstate(req=request(), rollout=result())), ['finish', 'finish', 'finish', 'wait', 'wait'])
    check('rail: a failure and an expired run are errors', (st(sstate(req=request(), rollout=result('Failed', reason='verdict:fail')))[2], st(sstate(run=RUN))[2]), ('error', 'error'))
    check('rail: the current step is 3', tpl(rail, sstate(), 'current'), 2)
    # who and when come only from what the platform recorded; a step nobody recorded says in one line what the step is (its caption), never a name or a date
    ri = lambda s: [{k: v for k, v in i.items() if k in ('description', 'time')} for i in tpl(rail, s, 'items')]  # noqa: E731
    AP = {'approved.by': 'lin', 'approved.at': '2026-12-10T08:00:00Z', 'approved.version': '1.4.2', 'approved.digest': D1}
    done = sstate(req=request(), jb=job(), rollout=result(), record=A.rec(approved=AP))
    check('RAIL HISTORY: who and when of each finished step, the name, a middle dot and the date as a moment token (the name never runs into the date)', ri(done),
          [{'description': A.SUBMITTER + ' · {moment:2026-12-05T09:12:00Z}'},
           {'description': A.SUBMITTER + ' · {moment:2026-12-05T09:20:00Z}'},
           {'time': {'value': FINISHED, 'format': 'moment'}},
           {'description': 'lin · {moment:2026-12-10T08:00:00Z}'},
           {'description': 'Three stages'}])
    check('RAIL HISTORY: the test names no one (the platform does not record who asked once the request is gone)', 'description' in ri(done)[2], False)
    CAP3 = {'description': 'Fresh namespace'}
    fresh = ri(sstate(rollout={}, record=A.rec(validated=None)))
    check('RAIL HISTORY: not reached shows its caption, no name or date: no validation, no test, no approval', fresh[1:], [{'description': d} for d in ('Render and values schema', 'Fresh namespace', 'Who and when', 'Three stages')])
    check('RAIL HISTORY: a test of ANOTHER digest is not this version\'s date', ri(sstate(req=request(), jb=job(), rollout=result(digest=D2)))[2], CAP3)
    check('RAIL HISTORY: a failed test shows no date as if it had passed', ri(sstate(req=request(), rollout=result('Failed', reason='verdict:fail')))[2], CAP3)
    check('RAIL HISTORY: an approval of another digest is not this version\'s', ri(sstate(record=A.rec(approved={**AP, 'approved.digest': D2})))[3], {'description': 'Who and when'})
    check('RAIL HISTORY: a time that is not a timestamp is never shown', ri(sstate(record=A.rec(extra={'validated.at': 'yesterday'})))[1].get('time'), None)

    # --- the way in
    vcard = DOCS[('Card', 'blueprint-onboard-validate')]
    vst = A.jq(RA['spec']['filter'], {'name': NAME, 'step': 'validate', 'username': ADMIN, 'record': A.rec(extra={'validated.at': '2026-12-05T09:20:00Z'}), 'validate': {'digest': D1, 'objects': []}})
    check('a validated chart offers Continue to Sandbox test', [i['resourceRefId'] for i in tpl(vcard, vst, 'items')][-1], 'blueprint-onboard-continue-sandbox')
    check('it goes to step 3', tpl(DOCS[('Button', 'blueprint-onboard-continue-sandbox')], vst, 'actions.navigate[0].path'), f'/blueprints/onboard?name={NAME}&step=sandbox')
    check('it writes nothing', 'rest' in DOCS[('Button', 'blueprint-onboard-continue-sandbox')]['spec']['widgetData']['actions'], False)


    # --- the Approve gate (A1 to A3): enabled only when last-test starts with Passed AND tested-digest is the digest being approved
    card4 = DOCS[('Card', 'blueprint-onboard-approve')]
    gate_alert = DOCS[('Alert', 'blueprint-approve-gate')]
    aids = lambda st: [i['resourceRefId'] for i in tpl(card4, st, 'items')]  # noqa: E731
    gst = lambda **kw: A.state(**kw)  # noqa: E731
    passed = {f'{NAME}.last-test': f'Passed;{RUN};{FINISHED}', f'{NAME}.tested-digest': D1}
    a1 = gst(rollout=passed)
    check('A1: same digest, Passed: Approve is enabled', (a1['approval']['can'], a1['approval']['gate']['state']), (True, 'open'))
    check('A1: no success banner (the ticks and an enabled Approve are the message)', a1['approval']['gate']['alert'], None)
    check('A1: the card is the form (Approve), and no alert and no Go to Sandbox test', [i for i in aids(a1) if i in ('blueprint-approve-gate', 'blueprint-approve-form', 'blueprint-approve-disabled', 'blueprint-approve-go-sandbox', 'blueprint-approve-beside')],
          ['blueprint-approve-form'])
    check('A1: Last sandbox test reads Passed on the digest, at the time (a browser token)', a1['approval']['test'], f'Passed on sha256:7f3c…7f3c at {{moment:{FINISHED}}}')
    check('install only passes the gate, as Passed does', gst(rollout={f'{NAME}.last-test': f'Passed (install-only);{RUN};{FINISHED}', f'{NAME}.tested-digest': D1})['approval']['can'], True)
    a2 = gst(rollout={})
    check('A2: no result: Approve is disabled, and the gate says none', (a2['approval']['can'], a2['approval']['gate']['state'], a2['approval']['test']), (False, 'none', 'none yet'))
    check('A2: the alert, the line under Approve, and Go to Sandbox test (primary: it is the next step)', (tpl(gate_alert, a2, 'type'), tpl(gate_alert, a2, 'description'), tpl(DOCS[('Paragraph', 'blueprint-approve-beside')], a2, 'text'),
                                                                                  tpl(DOCS[('Button', 'blueprint-approve-go-sandbox')], a2, 'type'), tpl(DOCS[('Button', 'blueprint-approve-go-sandbox')], a2, 'actions.navigate[0].path')),
          ('warning', 'Approve is not available yet. This blueprint has no passing sandbox test.', 'Run a sandbox test that passes first.', 'primary', f'/blueprints/onboard?name={NAME}&step=sandbox'))
    check('A2: the card has its line, the form (Approve disabled in it) and Go to Sandbox test', [i for i in aids(a2) if i in ('blueprint-approve-form', 'blueprint-approve-go-sandbox', 'blueprint-approve-beside')],
          ['blueprint-approve-beside', 'blueprint-approve-form', 'blueprint-approve-go-sandbox'])
    a2f = gst(rollout={f'{NAME}.last-test': f'Failed;{RUN};{FINISHED};verdict:fail', f'{NAME}.tested-digest': D1})
    check('A2, last run failed: the same message, and the facts row reads Failed', (a2f['approval']['can'], tpl(gate_alert, a2f, 'description'), a2f['approval']['test']),
          (False, 'Approve is not available yet. This blueprint has no passing sandbox test.', f'Failed at {{moment:{FINISHED}}}, on sha256:7f3c…7f3c'))
    a3 = gst(rollout={f'{NAME}.last-test': f'Passed;{RUN};{FINISHED}', f'{NAME}.tested-digest': D2})
    check('A3: Passed, but on an older digest: Approve is disabled', (a3['approval']['can'], a3['approval']['gate']['state']), (False, 'older'))
    check('A3: the alert names both digests; the line under Approve; Go to Sandbox test is primary', (tpl(gate_alert, a3, 'description'), tpl(DOCS[('Paragraph', 'blueprint-approve-beside')], a3, 'text'), tpl(DOCS[('Button', 'blueprint-approve-go-sandbox')], a3, 'type')),
          ('Approve is not available. The last sandbox test passed on another digest (sha256:a91e…a91e), not on the digest you are approving (sha256:7f3c…7f3c). Run the sandbox test again.', 'The passing test is for an older digest.', 'primary'))
    check('A3: Last sandbox test reads Passed on the older digest', a3['approval']['test'], 'Passed on sha256:a91e…a91e')
    check('the gate is exactly: Passed AND the same digest (four cells)', [gst(rollout={f'{NAME}.last-test': f'{w};{RUN};{FINISHED}', f'{NAME}.tested-digest': d})['approval']['can'] for w, d in (('Passed', D1), ('Passed', D2), ('Failed', D1), ('Failed', D2))], [True, False, False, False])
    a5 = gst(rollout=None, errors={'rolloutError': [{'code': 500, 'message': 'boom'}]})
    check('a result that cannot be read is not a pass: disabled, and the line is the one the card already says', (a5['approval']['can'], tpl(gate_alert, a5, 'description'), 'blueprint-approve-go-sandbox' in aids(a5)),
          (False, 'The sandbox test result could not be read. Check again in a moment.', False))
    check('no title of its own (the rail says it) and the last allowed kind', ('title' in card4['spec']['widgetData'], card4['spec']['widgetData']['allowedResources'][-1]), (False, 'paragraphs'))
    # the cluster's refusal (the record guard, rule 18) is shown from the prefix on, never as a 400
    form = DOCS[('Form', 'blueprint-approve-form')]
    refuse = lambda body: jq(expr(form['spec']['widgetData']['actions']['rest'][0]['errorMessage']), {'response': body})  # noqa: E731
    text = f'blueprint-rollout: {NAME}: the sandbox test has not passed for this digest (last-test Passed and tested-digest equal to the approved digest are required).'
    raw = {'kind': 'Status', 'apiVersion': 'v1', 'metadata': {}, 'status': 'Failure', 'code': 400,
           'message': 'admission webhook "vpol.validate.kyverno.svc-fail" denied the request: Policy krateo-blueprint-record failed: ' + text}
    shown = refuse(raw)
    check('the refusal: the text from the blueprint-rollout: prefix on, verbatim', shown, text)
    check('never "400 Bad Request", never the webhook\'s wrapper', ('400' in shown, 'Bad Request' in shown, 'admission webhook' in shown, 'Policy ' in shown), (False, False, False, False))

    # --- the rollout ConfigMap: present with no keys is "not tested yet"; a 404 on it is a component that is not installed (never "not tested")
    check('empty ConfigMap, no request: not run yet (S1), Run enabled', (sb(sstate())['phase'], sb(sstate())['run']['can']), ('none', True))
    check('empty ConfigMap, a ?run= that nothing names: expired, not unavailable', sb(sstate(run=RUN))['phase'], 'expired')
    nf = sstate(rollout=None, errors={'rolloutError': NOT_FOUND})
    check('404 on the ConfigMap: unavailable, said plainly, never "not run yet"', (sb(nf)['phase'], al(sb(nf)['alert'])), ('unavailable', {'type': 'warning', 'text': "The sandbox test can't be used here: the blueprint-rollout component isn't installed."}))
    check('unavailable: Check again, no Run', cid(nf), (['blueprint-sandbox-result'], ['blueprint-approve-again']))
    empty = gst(rollout={})
    check('empty ConfigMap on Approve: A2, no passing run (not unavailable, not unread)', (empty['approval']['gate']['state'], tpl(gate_alert, empty, 'description'), empty['approval']['test']), ('none', 'Approve is not available yet. This blueprint has no passing sandbox test.', 'none yet'))
    nfa = gst(rollout=None, errors={'rolloutError': NOT_FOUND})
    check('404 on Approve: unavailable, Approve disabled, no Go to Sandbox test', (nfa['approval']['can'], nfa['approval']['gate']['state'], tpl(gate_alert, nfa, 'description'), 'blueprint-approve-go-sandbox' in aids(nfa)),
          (False, 'unavailable', "The sandbox test can't be used here: the blueprint-rollout component isn't installed.", False))

    # --- the Contract check is NOT built here: Validate is as it was
    vres = DOCS[('Descriptions', 'blueprint-validate-checks')]
    check('Validate is unchanged: the same checks, no Contract row (its carrier waits on selfservice#49)', [i['label'] for i in tpl(vres, A.jq(RA['spec']['filter'], {'name': NAME, 'step': 'validate', 'username': ADMIN, 'record': A.rec(), 'validate': {'digest': D1}}), 'items')],
          ['Digest pin', 'Chart renders', 'Values match values.schema.json', 'Validated against'])

    # --- the typed values and the verdict (the sandbox values contract, s6 and s7): a pass counts only while the values it used are the current ones
    SHA1, SHA2 = 'a' * 64, 'b' * 64
    typed = lambda sha=SHA1, at='2026-12-09T14:30:00Z', data='{"domain":"a.example.com"}': {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': f'blueprint-sandbox-values-{NAME}', 'annotations': {'krateo.io/values-sha256': sha, 'krateo.io/values-set-at': at, 'krateo.io/values-set-by': ADMIN}}, 'data': {'values.yaml': data}}  # noqa: E731
    withv = lambda tested=None, **kw: dict(kw.pop('rollout_extra', {}), **{})  # noqa: E731
    def run_with(tv, tested, word='Passed', step='sandbox', **kw):
        ro = result(word)
        if tested is not None:
            ro[f'{NAME}.tested-values-typed'] = tested
        errs = {'sbxTyped': tv} if tv is not None else {'sbxTypedError': NOT_FOUND}
        return sstate(req=kw.pop('req', None), rollout=ro, errors=errs, step=step, **kw)
    ok = run_with(typed(), SHA1, run=RUN)
    check('S4 with typed values used: the pass counts, Continue is offered, and the result says typed values were used', (sb(ok)['valuesChanged'], sb(ok)['next'], (sb(ok)['alert'] or {}).get('id')), (False, True, None))
    check('S4: the result has a "Test values" row saying typed values were used', [(r['valueKey'].rsplit('.', 1)[1]) for r in sb(ok)['facts']['items'] if r['label'] == 'Test values'], ['value-values-typed'])
    none_used = run_with(None, None, run=RUN)
    check('a pass without typed values: no row about them, and nothing changed', ([r for r in sb(none_used)['facts']['items'] if r['label'] == 'Test values'], sb(none_used)['valuesChanged'], sb(none_used)['next']), ([], False, True))
    old = run_with(None, None, run=RUN)
    check('an old pass with no hash and no typed values still counts (an absent key is none)', sb(old)['valuesChanged'], False)
    for label, tv in (('changed', typed(SHA2)), ('deleted', None)):
        ch = run_with(tv, SHA1, run=RUN)
        check(f'values {label} after a pass: the pass no longer counts, said once, Continue is off, Run again is the primary action',
              (sb(ch)['valuesChanged'], sb(ch)['alert']['id'], sb(ch)['next'], sb(ch)['run']['labelId'], sb(ch)['run']['primary'], sb(ch)['run']['can']), (True, 'values-changed', False, 'run-again', True, True))
    created = run_with(typed(SHA2), None, run=RUN)
    check('typed values saved over a pass that used none: the pass no longer counts either', sb(created)['valuesChanged'], True)
    check('a failed test is not a pass that stopped counting: the failure is shown as it is', (sb(run_with(typed(SHA2), SHA1, word='Failed', run=RUN))['valuesChanged'], sb(run_with(typed(SHA2), SHA1, word='Failed', run=RUN))['alert']['id']), (False, 'failed'))
    check('a platform that stamps nothing (no sha) is not accused of a change', sb(run_with({**typed(), 'metadata': {'name': 'x'}}, SHA1, run=RUN))['valuesChanged'], False)
    check('an empty document counts as none, like the server', (sb(run_with(typed(data=' \n'), None, run=RUN))['valuesChanged'], sb(run_with(typed(data=' \n'), SHA1, run=RUN))['valuesChanged']), (False, True))
    amap = {r['id']: r for r in []}
    for w in ('blueprint-sandbox-result', 'blueprint-sandbox-failed'):
        check(f'{w} words the change by key', tpl(DOCS[('Alert', w)], run_with(typed(SHA2), SHA1, run=RUN), 'descriptionKey'), 'app.blueprint-onboarding.sandbox.alert-values-changed')
    # during a run: the runner read the values once, at the start
    runq = request()
    runq['metadata']['creationTimestamp'] = '2026-12-09T14:40:00Z'
    def running(at):
        return sstate(req=runq, jb=job(), rollout={}, errors={'sbxTyped': typed(at=at)})
    check('a save made after the run began: the page says the run used the earlier values', [r['valueKey'].rsplit('.', 1)[1] for r in sb(running('2026-12-09T14:45:00Z'))['facts']['items'] if r['label'] == 'Test values'], ['value-values-earlier'])
    check('a save made before the run began says nothing', [r for r in sb(running('2026-12-09T14:30:00Z'))['facts']['items'] if r['label'] == 'Test values'], [])
    # Approve
    def appr(tv, tested, word='Passed'):
        ro = result(word)
        if tested is not None:
            ro[f'{NAME}.tested-values-typed'] = tested
        return sstate(rollout=ro, errors={'sbxTyped': tv} if tv is not None else {'sbxTypedError': NOT_FOUND}, step='approve')['approval']
    good, bad = appr(typed(), SHA1), appr(typed(SHA2), SHA1)
    check('Approve: values unchanged since the pass: the gate state does not mention them', (good['gate']['state'] != 'valuesChanged', good['testValues']), (True, {'used': True, 'changed': False}))
    check('Approve: values changed after the pass: the gate is closed with that reason, and the person is taken back to the test', (bad['gate']['state'], bad['can'], bad['gate']['toSandbox'], bad['gate']['primary'], bad['gate']['alert']['text'].startswith('Approve is not available. The test values were changed')), ('valuesChanged', False, True, True, True))
    check('Approve: values changed after the pass: the rail step is not finished (the pass no longer counts), unchanged values keep it finished', (bad['testState'], good['testState']), ('changed', 'passed'))
    check('Approve: values deleted after the pass: the same', (appr(None, SHA1)['gate']['state'], appr(None, SHA1)['can']), ('valuesChanged', False))
    check('Approve: a pass with no typed values on either side: open as before', (appr(None, None)['gate']['state'], appr(None, None)['testValues']), ('open', None))
    check('Approve: a failed test says nothing about values', appr(typed(SHA2), SHA1, word='Failed')['gate']['state'] != 'valuesChanged', True)
    check('Approve: the facts say what was used', [r['valueKey'].rsplit('.', 1)[1] for r in tpl(DOCS[('Descriptions', 'blueprint-approve-facts')], sstate(rollout={**result(), f'{NAME}.tested-values-typed': SHA1}, errors={'sbxTyped': typed(SHA2)}, step='approve'), 'items') if r['label'] == 'Test values'], ['value-values-changed'])
    for f in failures:
        print('FAIL', f)
    print(f'test-blueprint-sandbox: {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
