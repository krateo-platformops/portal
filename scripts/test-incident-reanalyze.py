#!/usr/bin/env python3
"""
test-incident-reanalyze — the incident page's Re-run analysis, evaluated end to end.

WHAT IT GUARDS. A person asks alert-provider for a new root-cause analysis by setting the Incident's
spec.reanalysis (incident-controller CRD), optionally with feedback: what the analysis got wrong.
alert-provider consumes it: it clears the analysis and its check results, records the request in
status.reanalysis {at, feedback, count} and runs the analysis again. The rules, each pinned below by
what a reader would see:
  - Re-run analysis shows for an Open or Verifying incident while no request waits for alert-provider,
    and never for an Analyzing, Resolved or Closed one;
  - it opens a drawer holding only its form, one labelled field, which merge-PATCHes this incident with {spec: {reanalysis: {feedback}}},
    feedback "" when the person writes none (never an empty object), bounded like the CRD (2000);
  - a waiting request and a recorded reanalysis show in the incident's meta items;
  - a precondition or verify whose last run gave no verdict shows what the run printed
    (status.lastChecks.<script>.output); the apply step never does;
  - the Flagged note offers the re-run; a flagged Open or Verifying incident says "Precondition
    flagged" in its header, as a note with the reason on hover, never as a pill beside the state,
    and a Resolved or Closed one says nothing of it (audit INC-7);
  - an incident no model analyses (its alert is analysed by a person, or no analysis agent is
    installed) is information, never a failed analysis: no Re-run and no "Analyzed";
  - a Resolved or Closed incident names what ended it (status.resolution.by): the verify script, a
    person, or an automated close (alert-gone: its Alert was deleted; analysis-failed: the analysis
    failed), and a value the page does not know yet reads as itself, never as "a person". A Resolved
    incident whose header already says who resolved it and when has no Resolved item in its meta row
    (audit INC-7: the time once); Closed keeps its item, as the header has no line for Closed.

HOW. As test-incident-apply: helm/portal is rendered, incident-detail is resolved over fixtures shaped
like the demo cluster's Incidents, and the widgets are evaluated over its output.

With --crds DIR (a frontend-crds chart), every widget resolved here is validated against its CRD.
Usage: test-incident-reanalyze.py [--crds DIR]. Exit code = failed checks.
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


tpr = _load('tpr', 'test-platform-review.py')
tbi = tpr.tbi
NS = tbi.NS
expect, apply_overrides, ref_template = tpr.expect, tpr.apply_overrides, tpr.ref_template
WIDGETS = (('Flex', 'incident-detail-actions'), ('Dropdown', 'incident-detail-more'), ('Button', 'incident-detail-reanalyze'),
           ('Form', 'incident-reanalyze-form'),
           ('Markdown', 'incident-rem-step-md-0'), ('Markdown', 'incident-rem-step-md-1'),
           ('Markdown', 'incident-rem-step-md-2'), ('Alert', 'incident-no-analysis'), ('Alert', 'incident-error'),
           ('PageHeader', 'incident-detail-page-header'), ('Descriptions', 'incident-error-desc'))

# As the demo cluster carries it (sre-probe-failing-20261011-224948): verify exits 2 on a jq parse error.
JQ_ERROR = ('jq: error: Invalid escape at line 1, column 4 (while parsing \'"\\x"\') at <top-level>, line 1:\n'
            'jq: 4 compile errors')


def incident(name, state='Open', flagged=False, last_checks=None, spec_reanalysis=None, reanalysis=None):
    spec = {'alertRef': {'name': 'sre-probe-failing', 'namespace': NS}, 'trigger': 'alert',
            'triggeredAt': '2026-10-11T22:49:48Z'}
    if spec_reanalysis is not None:
        spec['reanalysis'] = spec_reanalysis
    status = {'state': state,
              'howToFix': {'precondition': '#!/usr/bin/env bash\n# Holds while the filter is missing.\nexit 1\n',
                           'apply': '#!/usr/bin/env bash\n# Add the filter.\nkubectl patch ...\n',
                           'verify': '#!/usr/bin/env bash\n# Fixed once the filter is there.\nexit 0\n'},
              'rootCause': {'category': 'config', 'confidence': '0.85', 'statement': 'The alert counts DELETED events.'},
              'completedAt': '2026-10-11T22:59:00Z',
              'lastChecks': last_checks or {'precondition': {'exit': 1, 'since': '2026-10-11T23:00:00Z'}},
              'conditions': [{'type': 'Reproduced', 'status': 'False' if flagged else 'True'}]}
    if reanalysis is not None:
        status['reanalysis'] = reanalysis
    return {'apiVersion': 'observability.krateo.io/v1alpha1', 'kind': 'Incident',
            'metadata': {'name': name, 'namespace': NS, 'creationTimestamp': '2026-10-11T22:49:48Z',
                         'labels': {'observability.krateo.io/alert': 'sre-probe-failing'}},
            'spec': spec, 'status': status}


# A caller who may change the incident: the three access reviews the page draws its buttons from.
OWNER = {'accessPatch': {'allowed': True}, 'accessDelete': {'allowed': True}, 'accessRun': {'allowed': True}, 'accessCreateAlert': {'allowed': True}}


def resolve(chart, inc, label):
    ex = {'name': inc['metadata']['name'], 'namespace': NS}
    out = tpr.resolved(chart, 'incident-detail', {'incident': inc, 'incidents': {'items': [inc]},
                                                   'incidentApplies': 'ERROR:the server could not find the requested resource',
                                                   'alert': 'ERROR:alerts "sre-probe-failing" not found'} | OWNER, ex)
    w = {n: tbi.resolved_widget(chart, k, n, out, ex, f'{label}: {k} {n}')['spec'].get('widgetData', {})
         for k, n in WIDGETS}
    return out, w


def actions(w):
    """The header's actions in order, the "⋯" menu (incident-detail-more) opened in place."""
    return [m for i in w['incident-detail-actions']['items']
            for m in ([j['resourceRefId'] for j in w['incident-detail-more']['items']]
                      if i['resourceRefId'] == 'incident-detail-more' else [i['resourceRefId']])]


def check_shown_for_open_and_verifying_only(chart):
    f = []
    for state, want in (('Open', True), ('Verifying', True), ('Analyzing', False), ('Resolved', False), ('Closed', False)):
        out, w = resolve(chart, incident('st-1', state=state), state)
        expect(f, f'{state}: canReanalyze', out['canReanalyze'], want)
        expect(f, f'{state}: button', 'incident-detail-reanalyze' in actions(w), want)
    out, w = resolve(chart, incident('pend-1', spec_reanalysis={'feedback': ''}), 'pending')
    expect(f, 'a waiting request hides it', 'incident-detail-reanalyze' in actions(w), False)
    out, w = resolve(chart, incident('ord-1'), 'order')
    expect(f, 'Ask Agentiko and Re-run analysis in view; Close without verifying and Delete incident under "⋯" (Close itself is the step after Verify)',
           ([i['resourceRefId'] for i in w['incident-detail-actions']['items']], [i['resourceRefId'] for i in w['incident-detail-more']['items']]),
           (['incident-detail-diagnose', 'incident-detail-reanalyze', 'incident-detail-more'], ['incident-detail-close', 'incident-detail-discard']))
    return f


def check_no_analysis_agent(chart):
    """alert-provider >= 0.2.88: AnalysisUnavailable=True/NoAnalysisAgent on an open incident. Nothing
    failed and nothing would answer a Re-run, so the page says so as information and offers none."""
    f = []
    msg = 'No analysis agent is installed here: a person looks into this incident.'

    def no_agent(name, state='Open', status='True', error=None):
        inc = incident(name, state=state)
        inc['status'] = {'state': state, 'completedAt': '2026-10-11T22:59:00Z',
                         'conditions': [{'type': 'AnalysisUnavailable', 'status': status,
                                         'reason': 'NoAnalysisAgent' if status == 'True' else 'AnalysisAgentAvailable', 'message': msg},
                                        {'type': 'Ready', 'status': 'True'}]}
        if error:
            inc['status']['error'] = error
        return inc

    out, w = resolve(chart, no_agent('na-1'), 'no agent')
    expect(f, 'no Re-run', (out['canReanalyze'], 'incident-detail-reanalyze' in actions(w)), (False, False))
    expect(f, 'its own notice, a catalog sentence per known reason; no failure and no empty-report sentence',
           (out['sections']['noAnalysis'], out['noAnalysisText'], out['sections']['error'], out['sections']['prose']), (True, 'No analysis agent is installed on this platform, so a person looks into this incident.', False, False))
    expect(f, 'the notice is information, titled as such (the English title in the page data, the catalog key on the widget)',
           (w['incident-no-analysis']['type'], out['noAnalysisTitle'], w['incident-no-analysis']['titleKey']),
           ('info', 'No analysis on this platform', 'app.incidents.no-analysis.title-agent'))
    expect(f, 'completedAt is not an analysis: no "Analyzed"', [i['label'] for i in out['metaItems']], [])
    out, _ = resolve(chart, no_agent('na-2', error='old failure'), 'no agent, error')
    expect(f, 'the condition wins over a leftover status.error', (out['sections']['noAnalysis'], out['sections']['error']), (True, False))
    out, w3 = resolve(chart, no_agent('na-3', status='False'), 'agent arrived')
    expect(f, 'False/AnalysisAgentAvailable: an agent is there now: Re-run is offered, beside an info notice that says so',
           (out['canReanalyze'], out['sections']['noAnalysis'], w3['incident-no-analysis']['type'], out['noAnalysisTitle']), (True, True, 'info', 'Analysis can be requested'))
    nc = no_agent('na-5')
    for c in nc['status']['conditions']:
        if c['type'] == 'AnalysisUnavailable':
            c.update(reason='AnalysisNotConfined', message='The analysis could not be confined to your namespace, so none was run.')
    out, wn = resolve(chart, nc, 'not confined')
    expect(f, 'AnalysisNotConfined (every tenant incident today): info, the condition\'s own words, no Re-run, no failure, no empty-report sentence',
           (wn['incident-no-analysis']['type'], out['noAnalysisTitle'], out['noAnalysisText'], out['canReanalyze'], out['sections']['error'], out['sections']['prose']),
           ('info', 'No analysis for this incident', 'The analysis could not be confined to your namespace, so none was run.', False, False, False))
    expect(f, 'and its title names a catalog message (the widget maps the kind to a literal key)', (out['noAnalysisTitleKind'], wn['incident-no-analysis'].get('titleKey')), ('not-confined', 'app.incidents.no-analysis.title-not-confined'))
    for state in ('Verifying', 'Resolved', 'Closed'):
        out, wc = resolve(chart, no_agent('na-4', state=state), state.lower())
        expect(f, f'{state}: with the agent condition the none-recorded sentence is not drawn', out['sections']['proseNone'], False)
        expect(f, f'{state}: the reason holds in every state (title, no "Analyzed", no empty-report sentence, no Re-run)',
               (out['noAnalysisTitle'], out['sections']['noAnalysis'], out['analyzedLabel'], out['sections']['prose'], out['canReanalyze']),
               ('No analysis on this platform', True, '', False, False))
    # The condition is gone and no report exists: only what is known, never "Analyzed" and never "no error recorded".
    for state in ('Resolved', 'Closed'):
        inc = no_agent('na-6', state=state)
        inc['status']['conditions'] = [c for c in inc['status']['conditions'] if c['type'] != 'AnalysisUnavailable']
        for k in ('rootCause', 'howToFix', 'report', 'error'):
            inc['status'].pop(k, None)
        out, _ = resolve(chart, inc, f'{state} no condition no report')
        expect(f, f'{state}, no condition and no report: "No analysis was recorded", no "Analyzed" line',
               (out['proseMd'], out['analyzedLabel'], out['sections']['prose'], out['sections']['proseNone']), ('No analysis was recorded for this incident.', '', True, True))
    return f


# alert-provider's HumanOnly, which it writes into status.error of every incident of an alert labelled
# observability.krateo.io/analysis=human (internal/incident/writer.go).
HUMAN_ONLY = 'This alert is analysed by a person: no model reads what it matched.'


def check_analysed_by_a_person(chart):
    """An alert labelled observability.krateo.io/analysis=human (copied to its incidents) is analysed by a
    person by design: alert-provider opens its incident Open, with completedAt and HumanOnly in
    status.error, and drops any reanalysis request. Nothing failed, nothing was analysed, nothing would
    answer a Re-run (the demo cluster: sre-incident-checks-unknown-20261114-171427 read "The analysis failed")."""
    f = []

    def person(name, state='Open'):
        inc = incident(name, state=state)
        inc['metadata']['labels']['observability.krateo.io/analysis'] = 'human'
        inc['status'] = {'state': state, 'error': HUMAN_ONLY, 'completedAt': '2026-11-14T17:14:27Z'}
        return inc

    out, w = resolve(chart, person('hp-1'), 'by a person')
    expect(f, 'no failure banner and no empty-report sentence', (out['sections']['error'], out['sections']['prose']), (False, False))
    expect(f, 'a notice, information, in the page\'s words',
           (out['sections']['noAnalysis'], w['incident-no-analysis']['type'], out['noAnalysisTitle'], out['noAnalysisText']),
           (True, 'info', 'Analyzed by a person',
            'This alert is analyzed by a person: no model reads what it matched, so no analysis or fix is proposed here.'))
    expect(f, 'no Re-run: alert-provider drops the request', (out['canReanalyze'], 'incident-detail-reanalyze' in actions(w)), (False, False))
    expect(f, 'no "Analyzed" anywhere', ([i['label'] for i in out['metaItems']], out['headerProgress']), ([], None))
    expect(f, 'Close is still offered', out['canClose'], True)
    out, w = resolve(chart, person('hp-2', state='Closed'), 'by a person, closed')
    expect(f, 'closed: still no failure, still said (a label does not change)',
           (out['sections']['error'], out['sections']['noAnalysis']), (False, True))
    plain = incident('hp-3')
    plain['metadata']['labels']['observability.krateo.io/analysis'] = 'model'
    plain['status'].update({'error': 'the model timed out'})
    del plain['status']['howToFix'], plain['status']['rootCause']
    out, _ = resolve(chart, plain, 'another label value')
    expect(f, 'any other label value: a failure is still one', (out['sections']['error'], out['sections']['noAnalysis']), (True, False))
    # The failed analysis's own words are a Descriptions line of their own under the details (never in a row shared with other items, never inside a sentence).
    expect(f, 'a failed analysis: its raw cause is one line of its own, not a sentence and not a meta row',
           ([(i['label'], i['value'], i.get('valueStyle')) for i in out['errorItems']], [i['label'] for i in out['metaItems']]),
           ([('Analysis error', 'the model timed out', 'text')], []))
    out, _ = resolve(chart, plain, 'header block')
    ids = [i['resourceRefId'] for i in tbi.widget(chart, 'Flex', 'incident-detail-header-block', 'items', out, {'name': 'hp-3', 'namespace': NS})]
    expect(f, 'the header block shows the error line under the meta line', 'incident-error-desc' in ids, True)
    out, _ = resolve(chart, incident('ok-2'), 'header block, no error')
    ids = [i['resourceRefId'] for i in tbi.widget(chart, 'Flex', 'incident-detail-header-block', 'items', out, {'name': 'ok-2', 'namespace': NS})]
    expect(f, 'no error: no error line in the header block', 'incident-error-desc' in ids, False)
    expect(f, 'the line is not truncated', len(resolve(chart, dict(plain, status=dict(plain['status'], error='x' * 900)), 'long error')[0]['errorItems'][0]['value']), 900)
    out, _ = resolve(chart, person('hp-4'), 'by a person, no line')
    expect(f, 'no line for an incident no model analyses', out['errorItems'], [])
    out, _ = resolve(chart, incident('ok-1'), 'no error, no line')
    expect(f, 'no error: no line', out['errorItems'], [])
    return f


def check_error_line_widget(chart):
    """The Descriptions line that carries a failed analysis's own words (incident-error-desc), over what the incident-detail RESTAction answers
    for each incident a person can open: one item, written as the provider wrote it, or none."""
    f = []
    line = lambda text: [{'label': 'Analysis error', 'labelKey': 'app.incidents.meta.analysis-error', 'value': text, 'valueStyle': 'text'}]  # noqa: E731

    def shown(inc, label):
        out, w = resolve(chart, inc, label)
        ex = {'name': inc['metadata']['name'], 'namespace': NS}
        ids = [i['resourceRefId'] for i in tbi.widget(chart, 'Flex', 'incident-detail-header-block', 'items', out, ex)]
        return w['incident-error-desc']['items'], 'incident-error-desc' in ids

    failed_with = incident('el-1')
    failed_with['status'].update({'error': 'the model timed out'})
    del failed_with['status']['howToFix'], failed_with['status']['rootCause']
    expect(f, 'a failed analysis with its message: one line, the provider\'s words, and the header block shows it',
           shown(failed_with, 'failed, with a message'), (line('the model timed out'), True))
    multi = incident('el-2')
    multi['status']['error'] = 'rpc error: code = DeadlineExceeded\ndesc = context deadline exceeded'
    expect(f, 'a message of several lines is one value, unchanged', shown(multi, 'several lines')[0], line('rpc error: code = DeadlineExceeded\ndesc = context deadline exceeded'))
    expect(f, 'a long message is shown whole', len(shown(dict(failed_with, status=dict(failed_with['status'], error='x' * 900)), 'long')[0][0]['value']), 900)
    for label, mutate in (('no message', lambda s: s.pop('error', None)), ('an empty message', lambda s: s.update(error=''))):
        inc = incident('el-3')
        mutate(inc['status'])
        del inc['status']['howToFix'], inc['status']['rootCause']
        expect(f, f'a failed analysis with {label}: no line, and the header block does not make room for one', shown(inc, label), ([], False))
    expect(f, 'an incident that was analysed: no line', shown(incident('el-4'), 'analysed'), ([], False))
    human = incident('el-5')
    human['metadata']['labels']['observability.krateo.io/analysis'] = 'human'
    human['status'] = {'state': 'Open', 'error': HUMAN_ONLY, 'completedAt': '2026-11-14T17:14:27Z'}
    expect(f, 'an alert a person analyses carries a message that is not a failure: no line', shown(human, 'a person'), ([], False))
    return f


def check_drawer_form_patches_spec_reanalysis(chart):
    f = []
    out, w = resolve(chart, incident('form-1'), 'form')
    drawer = w['incident-detail-reanalyze']['actions']['openDrawer'][0]
    expect(f, 'the button opens the form in a drawer', (drawer['type'], drawer['resourceRefId']), ('openDrawer', 'incident-reanalyze-form'))
    form = w['incident-reanalyze-form']
    expect(f, 'one field, labelled and nothing more', (list(form['schema']['properties']), form['schema']['properties']['feedback'].get('title'),
           'description' in form['schema']['properties']['feedback']), (['feedback'], 'What is wrong with the analysis (optional)', False))
    act = form['actions']['rest'][0]
    expect(f, 'submit is the PATCH', (form['submitActionId'], act['id'], act['type']), ('reanalyze', 'reanalyze', 'rest'))
    expect(f, 'a merge-patch', act['headers'], ['Content-Type: application/merge-patch+json'])
    body = apply_overrides(act['payload'], act.get('payloadToOverride'), {'feedback': 'the verify jq does not parse'})
    expect(f, 'body with feedback', body, {'spec': {'reanalysis': {'feedback': 'the verify jq does not parse'}}})
    body = apply_overrides(act['payload'], act.get('payloadToOverride'), {})
    expect(f, 'body without feedback is never an empty object', body, {'spec': {'reanalysis': {'feedback': ''}}})
    expect(f, 'feedback is optional, bounded like the CRD',
           (form['schema'].get('required'), form['schema']['properties']['feedback']['maxLength']), (None, 2000))
    ref = ref_template(chart, 'Form', 'incident-reanalyze-form', 'reanalyze-incident', out)
    expect(f, 'target is this incident', (ref['apiVersion'], ref['resource'], ref['name'], ref['namespace'], ref['verb']),
           ('observability.krateo.io/v1alpha1', 'incidents', 'form-1', NS, 'PATCH'))
    return f


def check_meta_items_show_the_reanalysis(chart):
    f = []
    out, _ = resolve(chart, incident('m-1'), 'none')
    expect(f, 'no reanalysis: no item; Open, "Analyzed" is the header\'s alone', [i['label'] for i in out['metaItems']], [])
    out, _ = resolve(chart, incident('m-1v', state='Verifying'), 'verifying')
    expect(f, 'Verifying: the header says something else, so the line under the title says when it was analyzed, and the meta row is not drawn for it',
           ([i['label'] for i in out['metaItems']], out['analyzedLabel'].startswith('Analyzed '), out['analyzedKey']), ([], True, 'app.incidents.detail.analyzed'))
    out, _ = resolve(chart, incident('m-1o'), 'open')
    expect(f, 'Open: the progress line says it, so the chip is not drawn', out['analyzedLabel'], '')
    out, _ = resolve(chart, incident('m-2', spec_reanalysis={'feedback': 'x'}), 'pending')
    expect(f, 'a waiting request', {k: out['metaItems'][-1][k] for k in ('label', 'value')}, {'label': 'Re-analysis', 'value': 'Requested, waiting to start'})
    out, _ = resolve(chart, incident('m-3', reanalysis={'at': '2026-10-21T10:00:00Z', 'count': 2,
                                                        'feedback': 'the verify jq does not parse'}), 'recorded')
    expect(f, 'a recorded reanalysis', {k: out['metaItems'][-1][k] for k in ('label', 'value')},
           {'label': 'Re-analysis', 'value': '#2 · {moment:2026-10-21T10:00:00Z} · "the verify jq does not parse"'})
    out, _ = resolve(chart, incident('m-4', reanalysis={'at': '2026-10-21T10:00:00Z', 'count': 1}), 'no feedback')
    expect(f, 'a recorded reanalysis without feedback', {k: out['metaItems'][-1][k] for k in ('label', 'value')},
           {'label': 'Re-analysis', 'value': '#1 · {moment:2026-10-21T10:00:00Z}'})
    return f


# status.resolution.by -> the meta item a reader sees. "Resolved" only for verify; everything else is
# "Closed". The automated closes (incident-provider's alert-gone, alert-provider's analysis-failed)
# must never read "by a person", and neither may a value the page has not been taught yet.
# A Resolved incident the header names the resolver of (verify, user) has no item: None below.
RESOLUTIONS = [
    ('verify', 'Resolved', None, None),
    ('user', 'Resolved', None, None),
    ('budget-exceeded', 'Resolved', 'Closed', '{moment:2026-10-21T10:00:00Z} (budget-exceeded)'),
    ('user', 'Closed', 'Closed', '{moment:2026-10-21T10:00:00Z} by a person'),
    ('alert-gone', 'Closed', 'Closed', '{moment:2026-10-21T10:00:00Z} automatically: its Alert was deleted'),
    ('analysis-failed', 'Closed', 'Closed', '{moment:2026-10-21T10:00:00Z} automatically: the analysis failed'),
    ('budget-exceeded', 'Closed', 'Closed', '{moment:2026-10-21T10:00:00Z} (budget-exceeded)'),
    (None, 'Closed', 'Closed', '{moment:2026-10-21T10:00:00Z} (unknown)'),
    ('', 'Closed', 'Closed', '{moment:2026-10-21T10:00:00Z} (unknown)'),
]


def check_meta_items_name_what_ended_it(chart):
    f = []
    for by, state, label, value in RESOLUTIONS:
        inc = incident(f'r-{by or "none"}', state=state)
        inc['status']['resolution'] = {'at': '2026-10-21T10:00:00Z'} if by is None else {'at': '2026-10-21T10:00:00Z', 'by': by}
        out, _ = resolve(chart, inc, f'resolution {by!r}')
        if label is None:
            expect(f, f'{state}, resolution.by={by!r}: the header says it, the meta row does not (when it was analyzed is a chip under the title)',
                   ([i['label'] for i in out['metaItems']], out['analyzedLabel'].startswith('Analyzed ')), ([], True))
        else:
            expect(f, f'{state}, resolution.by={by!r}', {k: out['metaItems'][-1][k] for k in ('label', 'value')}, {'label': label, 'value': value})
    inc = incident('r-open')
    out, _ = resolve(chart, inc, 'no resolution')
    expect(f, 'no resolution: no item', [i['label'] for i in out['metaItems']], [])
    return f


def check_an_unknown_result_shows_what_it_printed(chart):
    f = []
    lc = {'precondition': {'exit': 0, 'since': '2026-10-19T15:31:15Z'},
          'verify': {'exit': 2, 'since': '2026-10-19T15:41:19Z', 'output': JQ_ERROR},
          'apply': {'exit': 2, 'since': '2026-10-19T15:35:00Z', 'output': 'never shown'}}
    out, w = resolve(chart, incident('u-1', state='Verifying', last_checks=lc), 'unknown')
    md2 = w['incident-rem-step-md-2']['markdown']
    if '**Last run:** unknown · since 2026-10-19 15:41 UTC\n\nIt printed:\n\n```text\n' + JQ_ERROR + '\n```' not in md2:
        f.append(f'verify does not show what its run printed: {md2[:500]!r}')
    if 'It printed' in w['incident-rem-step-md-0']['markdown']:
        f.append('a verdict shows output')
    if 'It printed' in w['incident-rem-step-md-1']['markdown']:
        f.append('the apply step shows output')
    return f


def check_flagged_note_offers_the_rerun(chart):
    f = []
    out, w = resolve(chart, incident('fl-1', flagged=True, last_checks={'precondition': {'exit': 0, 'since': '2026-10-20T10:46:00Z'}}),
                     'flagged')
    if 'Apply the fix, re-run the analysis, or close the incident.' not in w['incident-rem-step-md-0']['markdown']:
        f.append('the Flagged note does not offer the re-run')
    expect(f, 'flagged: button', 'incident-detail-reanalyze' in actions(w), True)
    note = {'text': 'Precondition flagged',
            'tooltip': "Its first run already passed, so it can't see the problem, and it no longer runs. "
                       'Apply the fix, re-run the analysis, or close the incident.'}
    for state, want in (('Open', note), ('Verifying', note), ('Resolved', {'text': ''}), ('Closed', {'text': ''})):
        out, w = resolve(chart, incident(f'fl-{state}', state=state, flagged=True,
                                         last_checks={'precondition': {'exit': 0, 'since': '2026-10-20T10:46:00Z'}}), f'flagged {state}')
        header = w['incident-detail-page-header']
        expect(f, f'flagged, {state}: the header note', header.get('note'), want)
        expect(f, f'flagged, {state}: the state pill alone', [t['label'] for t in header['tags']], [state])
    out, w = resolve(chart, incident('fl-not'), 'not flagged')
    expect(f, 'not flagged: an empty note, which draws nothing', w['incident-detail-page-header'].get('note'), {'text': ''})
    return f


ERR_OPEN = ('No fix was proposed. If you close the incident while the alert still fires, a new incident opens with a '
            'fresh analysis, unless another unresolved incident of this alert describes the same problem.')
ERR_CLOSED = ('No fix was proposed, so this incident was closed. If the alert still fires after a short wait, a new incident opens '
              'with a fresh analysis, unless another unresolved incident of this alert describes the same problem.')


def check_failed_analysis_says_what_happens_next(chart):
    """alert-provider closes the incident ITSELF after a first (or a person's) analysis without a usable fix
    (spec.closed + closed-reason=analysis-failed); it stays Open only when a re-analysis failed or the close
    was refused. So the notice has two sentences, by state; a close by a person, a Resolved incident and an
    incident no model analyses get neither."""
    f = []

    def failed(name, state, reason=None, by=None):
        inc = incident(name, state=state)
        inc['status'].update({'error': 'the model timed out'})
        del inc['status']['howToFix'], inc['status']['rootCause']
        if reason:
            inc['metadata'].setdefault('annotations', {})['observability.krateo.io/closed-reason'] = reason
        if by:
            inc['status']['resolution'] = {'at': '2026-10-21T10:00:00Z', 'by': by}
        return inc

    def notice(inc, label):
        out, w = resolve(chart, inc, label)
        shown = out['sections']['error']
        return shown, (w['incident-error'].get('description'), w['incident-error'].get('descriptionKey')) if shown else None

    expect(f, 'still Open: ask again or close',
           notice(failed('fa-1', 'Open'), 'open'), (True, (ERR_OPEN, 'app.incidents.detail.analysis-failed-open')))
    expect(f, 'closed by alert-provider (annotation): it says it was closed',
           notice(failed('fa-2', 'Closed', reason='analysis-failed'), 'closed annotation'),
           (True, (ERR_CLOSED, 'app.incidents.detail.analysis-failed-closed')))
    expect(f, 'closed by alert-provider (resolution.by): the same',
           notice(failed('fa-3', 'Closed', by='analysis-failed'), 'closed by')[1],
           (ERR_CLOSED, 'app.incidents.detail.analysis-failed-closed'))
    expect(f, 'closed by a person: no sentence about what happens next', notice(failed('fa-4', 'Closed', by='user'), 'closed by a person'), (False, None))
    expect(f, 'resolved: none', notice(failed('fa-5', 'Resolved', by='verify'), 'resolved'), (False, None))
    na = failed('fa-6', 'Open')
    na['status']['conditions'] = [c for c in na['status']['conditions'] if c['type'] != 'AnalysisUnavailable'] + [
        {'type': 'AnalysisUnavailable', 'status': 'True', 'reason': 'NoAnalysisAgent', 'message': 'none'}]
    out, w = resolve(chart, na, 'no analysis agent, with an error')
    expect(f, 'no analysis agent (every platform without assistants): never this notice (the page shows it only when sections.error), only the existing one',
           (out['sections']['error'], out['sections']['noAnalysis']),
           (False, True))
    return f


CHECKS = [
    check_failed_analysis_says_what_happens_next,
    check_no_analysis_agent,
    check_analysed_by_a_person,
    check_error_line_widget,
    check_shown_for_open_and_verifying_only,
    check_drawer_form_patches_spec_reanalysis,
    check_meta_items_show_the_reanalysis,
    check_meta_items_name_what_ended_it,
    check_an_unknown_result_shows_what_it_printed,
    check_flagged_note_offers_the_rerun,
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
