#!/usr/bin/env python3
"""The incident header's progress line (PageHeader `progress`), over the chart's OWN jq.

An analysis was re-run and the page showed "no sign of life" for 17 minutes (rate-limited model
calls, observability). The header now says what is in progress and since when; the browser ticks the
minutes while `live`. This runs restaction.incident-detail's filter, exactly as it ships, over one
incident per state and checks the line it emits:

  Analyzing, re-analysis   "Re-analysis since" status.reanalysis.at, live, with the hint
  Analyzing, first         "Analyzing since" the incident's creation, live, with the hint
  Analyzing, stale reAt    a reanalysis.at older than completedAt is a past one: first-analysis rule
  Verifying                "Checking the fix since" lastChecks.precondition.since, live, no hint
  Verifying, gave up       ChecksUnknown=True: "Fix check gave no verdict at" its time, NOT live
  Open                     "Analyzed at" completedAt, not live
  Open, no model analyses  no line: analysed by a person (label observability.krateo.io/analysis=human)
                           or no analysis agent (AnalysisUnavailable=True); completedAt is not an analysis
  Resolved                 "Resolved by the verify script at" / "Resolved by a person at" resolution.at,
                           not live; "Resolved at" for a resolution.by it has no words for
  Closed / missing         no line
A control: with the Analyzing branch forced off, the re-analysis case must fail.
Another: ignoring ChecksUnknown must make the gave-up Verifying case tick again, and fail.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.environ.get('INCIDENTS_CHART') or os.path.join(os.path.dirname(HERE), 'helm', 'incidents-page')
JQ = os.environ.get('JQ', 'jq')
LABEL_KEYS = {
    'Re-analysis since': 'app.incidents.progress.reanalysis-since', 'Analyzing since': 'app.incidents.progress.analyzing-since',
    'Checking the fix since': 'app.incidents.progress.checking-since', 'Fix check gave no verdict at': 'app.incidents.progress.fix-no-verdict',
    'Checks gave no verdict at': 'app.incidents.progress.checks-no-verdict', 'Analyzed at': 'app.incidents.progress.analyzed-at',
    'Resolved by the verify script at': 'app.incidents.progress.resolved-by-verify', 'Resolved by a person at': 'app.incidents.progress.resolved-by-person',
    'Resolved at': 'app.incidents.progress.resolved-at'}
HINT = 'Usually 2–3 min; longer when the model is rate-limited.'


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if isinstance(d, dict)]


def incident(state, **status):
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Incident',
            'metadata': {'name': 'sre-pod-oomkilled-20261120-153217', 'namespace': 'krateo-system', 'uid': 'u1',
                         'creationTimestamp': '2026-11-20T15:32:17Z',
                         'labels': {'observability.krateo.io/alert': 'sre-pod-oomkilled'}},
            'spec': {'alertRef': {'name': 'sre-pod-oomkilled', 'namespace': 'krateo-system'}, 'trigger': 'alert',
                     'triggeredAt': '2026-11-20T15:32:17Z'},
            'status': dict({'state': state}, **status)}


def by_person(inc):
    inc['metadata']['labels']['observability.krateo.io/analysis'] = 'human'
    return inc


CASES = [
    ('Analyzing, re-analysis', incident('Analyzing', completedAt='2026-11-21T10:00:00Z',
                                        reanalysis={'at': '2026-11-21T11:54:15Z', 'cause': 'Person', 'count': 4}),
     {'label': 'Re-analysis since', 'since': '2026-11-21T11:54:15Z', 'live': True, 'hint': HINT}),
    ('Analyzing, first', incident('Analyzing'),
     {'label': 'Analyzing since', 'since': '2026-11-20T15:32:17Z', 'live': True, 'hint': HINT}),
    ('Analyzing, a past reanalysis.at', incident('Analyzing', completedAt='2026-11-21T12:11:19Z',
                                                 reanalysis={'at': '2026-11-21T11:54:15Z'}),
     {'label': 'Analyzing since', 'since': '2026-11-20T15:32:17Z', 'live': True, 'hint': HINT}),
    ('Verifying', incident('Verifying', completedAt='2026-11-21T12:11:19Z',
                           lastChecks={'precondition': {'exit': 0, 'since': '2026-11-21T12:11:22Z'}}),
     {'label': 'Checking the fix since', 'since': '2026-11-21T12:11:22Z', 'live': True}),
    # The demo cluster's sre-krateo-composition-reconcile-error-20261113-221259: verify gave no verdict six
    # times, incident-provider raised ChecksUnknown and stopped; the state stays Verifying. Not live.
    ('Verifying, checks gave up', incident('Verifying', completedAt='2026-11-13T22:28:17Z',
                                           lastChecks={'precondition': {'exit': '0', 'since': '2026-11-14T15:54:44Z'}},
                                           conditions=[{'type': 'ChecksUnknown', 'status': 'True', 'reason': 'VerifyNoVerdict',
                                                        'lastTransitionTime': '2026-11-14T16:55:01Z'}]),
     {'label': 'Fix check gave no verdict at', 'since': '2026-11-14T16:55:01Z', 'live': False}),
    ('Verifying, a resolved ChecksUnknown', incident('Verifying', completedAt='2026-11-21T12:11:19Z',
                                                     lastChecks={'precondition': {'exit': 0, 'since': '2026-11-21T12:11:22Z'}},
                                                     conditions=[{'type': 'ChecksUnknown', 'status': 'False', 'reason': 'Served',
                                                                  'lastTransitionTime': '2026-11-21T12:11:22Z'}]),
     {'label': 'Checking the fix since', 'since': '2026-11-21T12:11:22Z', 'live': True}),
    ('Open', incident('Open', completedAt='2026-11-21T12:11:19Z'),
     {'label': 'Analyzed at', 'since': '2026-11-21T12:11:19Z', 'live': False}),
    # alert-provider opens a person's incident Open, with completedAt and its reason in status.error.
    ('Open, analysed by a person', by_person(incident('Open', completedAt='2026-11-14T17:14:27Z',
                                                      error='This alert is analysed by a person: no model reads what it matched.')),
     None),
    # alert-provider >= 0.2.88 with no agent: Open, completedAt, AnalysisUnavailable=True.
    ('Open, no analysis agent', incident('Open', completedAt='2026-11-24T12:00:00Z',
                                         conditions=[{'type': 'AnalysisUnavailable', 'status': 'True', 'reason': 'NoAnalysisAgent'}]),
     None),
    # Who resolved it, in the header, so the meta row need not say it again (audit INC-7).
    ('Resolved', incident('Resolved', completedAt='2026-11-21T12:11:19Z',
                          resolution={'at': '2026-11-21T12:21:24Z', 'by': 'verify'}),
     {'label': 'Resolved by the verify script at', 'since': '2026-11-21T12:21:24Z', 'live': False}),
    ('Resolved by a person', incident('Resolved', completedAt='2026-11-21T12:11:19Z',
                                      resolution={'at': '2026-11-21T12:21:24Z', 'by': 'user'}),
     {'label': 'Resolved by a person at', 'since': '2026-11-21T12:21:24Z', 'live': False}),
    ('Resolved, by a value with no words', incident('Resolved', completedAt='2026-11-21T12:11:19Z',
                                                    resolution={'at': '2026-11-21T12:21:24Z', 'by': 'budget-exceeded'}),
     {'label': 'Resolved at', 'since': '2026-11-21T12:21:24Z', 'live': False}),
    ('Closed', incident('Closed', completedAt='2026-11-21T12:11:19Z'), None),
]


def run(prog, inc):
    data = {'name': 'sre-pod-oomkilled-20261120-153217', 'namespace': 'krateo-system',
            'incident': inc, 'incidents': {'items': [inc] if inc else []}}
    proc = subprocess.run(_jqprog.argv(JQ, prog + ' | .headerProgress'), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip())
    return json.loads(proc.stdout)


def main():
    docs = render()
    prog = next(d for d in docs if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'incident-detail')['spec']['filter']
    header = next(d for d in docs if d['kind'] == 'PageHeader' and d['metadata']['name'] == 'incident-detail-page-header')
    bad = 0
    if not any(t['forPath'] == 'progress' for t in header['spec'].get('widgetDataTemplate', [])):
        bad += 1
        print('FAIL the incident PageHeader does not template `progress`')
    for label, inc, want in CASES:
        got = run(prog, inc)
        # Every label is also a catalog message, and the hint too: the key follows the sentence, so the Italian page has no English lead-in.
        if want is not None:
            want = dict(want, labelKey=LABEL_KEYS[want['label']], **({'hintKey': 'app.incidents.progress.hint'} if 'hint' in want else {}))
        if got != want:
            bad += 1
            print(f'FAIL {label}: got {got!r}, want {want!r}')
    if run(prog, {}) is not None:
        bad += 1
        print('FAIL a missing incident must have no progress line')
    broken = prog.replace('elif $state == "Analyzing" then', 'elif false then', 1)
    if broken == prog or run(broken, CASES[0][1]) == CASES[0][2]:
        bad += 1
        print('FAIL control: forcing the Analyzing branch off did not change the re-analysis case')
    gave_up = next(c for c in CASES if c[0] == 'Verifying, checks gave up')
    ignored = prog.replace('select(.type == "ChecksUnknown" and .status == "True")', 'select(false)', 1)
    if ignored == prog or run(ignored, gave_up[1]) == gave_up[2]:
        bad += 1
        print('FAIL control: ignoring ChecksUnknown did not change the gave-up case')
    print(f'incident progress: {len(CASES) + 1} cases, {bad} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
