#!/usr/bin/env python3
"""The blueprint header's health pill, over the chart's OWN jq.

THE PILL PRINTS THE KUBERNETES WORD (portal#543): Ready, not "Healthy"; NotReady for a failed Ready,
NotSynced for a failed pass (red) or a Ready definition whose last pass failed (violet), the Ready
reason (Creating, Deleting, NotObserved) while it converges, Pending before any Ready condition,
Paused, Unknown. Never "Healthy", "Degraded" or "Drift": the composition header's vocabulary.

A CompositionDefinition's health is Ready plus Synced (core-provider). Its other conditions can be
False on a healthy definition, so they must never make the pill read NotReady:

  AuthnMappingApplied  False/AuthnNotInstalled: no authn CRD on the controller's cluster (core-provider#504)
  ControllerActive     False/ScaledToZero: an idle opted-in controller; Ready reads True/ScaledToZero
  SchemaFullyEnforced  False/ConstraintsNotEnforced: informational (the demo cluster's installer CD carries it)
  AuthnDelegation      False/DelegationUnsupported: informational
  ApiRefRBACComplete   False only explains a Synced=False, which Ready/Synced already carry

The old rule was "any condition False -> Degraded", which read a converging definition (Ready
Unknown, or no Ready yet) carrying one of these as failed instead of converging.

The pill reads cdState (helm/portal/templates/_cd-ready-reasons.tpl), which classifies the Ready
reason by the verdict core-provider declares for it (docs/cd-ready-reasons.md). Ready=False is no
longer NotReady by itself: Creating and Deleting are CONVERGING (their reason, orange), and only a failed
reason (Unavailable, RemoteChartUnreachable, SchemaDefaultContradiction, ValuesSchemaMissing,
DerivedNameTooLong) reads NotReady. Synced=False/
ReconcilePaused reads Paused. The run starts with a control: with the verdict table emptied, every
Ready=False falls back to failed (the "any Ready=False" rule), and that must FAIL exactly the
CONVERGING cases, or the cases are not testing the table.

UNDER THE HEADER, THE ERROR ALERT (portal#542; mockup revision 3, "cannot be served"). When the
pill reads that failure from Ready=False, the page mounts exactly ONE red Alert, for that reason:
blueprint-detail's definitionAlert (cdReadyFailedAlert, _reason-actions.tpl) gives its title (the
portal's, CD_FAILED_TITLES in scripts/gen-reason-defs.py), its body (core-provider's action), its tag
(the reason) and its Details (the condition's message). This runs blueprint-detail's filter, the
page Flex's items and the Alert's templates as they ship, over: DerivedNameTooLong (the approved
action and the message under Details), every failed reason (its own title and a non-empty action), a
reason the JSON does not list (the generic title, never empty), and the cases that mount nothing:
Ready=True, a converging Ready=False, Ready=False with no reason (a core-provider older than the
reason: the absence rule), no conditions, Ready Unknown with Synced=False, and a paused definition.
Three controls: with the titles emptied the failed cases must lose their Alert, without the
"listed but not failed" guard the converging cases must gain one, and without the paused gate the
paused case must gain one.

THE STRINGS ARE THE VALUES core-provider EMITS (its condition types and reasons, as core-provider
listed them for this change). A misspelt type would pass silently, because an unknown type is simply
ignored by the new rule.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import _jqprog
import re
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.environ.get('BLUEPRINTS_CHART') or os.path.join(REPO, 'helm', 'blueprints-page')
JQ = os.environ.get('JQ', 'jq')

VERDICTS = re.compile(r'def cdReadyVerdict: \{[^}]*\};')
NO_VERDICTS = 'def cdReadyVerdict: {};'


def c(type_, status, reason=''):
    return {'type': type_, 'status': status, 'reason': reason}


# (name, conditions, label, color). The INFORMATIONAL cases are the ones the old rule got wrong.
CASES = [
    ('no conditions', [], 'Unknown', 'gray'),
    ('ready', [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess')], 'Ready', 'green'),
    ('drift', [c('Ready', 'True', 'Available'), c('Synced', 'False', 'ReconcileError')], 'NotSynced', 'violet'),
    ('ready false', [c('Ready', 'False', 'Unavailable'), c('Synced', 'True', 'ReconcileSuccess')], 'Not ready', 'red'),
    ('ready false, synced false', [c('Ready', 'False', 'Unavailable'), c('Synced', 'False', 'ReconcileError'),
                                   c('ApiRefRBACComplete', 'False', 'Missing')], 'Not ready', 'red'),
    ('ready unknown', [c('Ready', 'Unknown', 'NotObserved')], 'NotObserved', 'orange'),
    ('healthy + authn not installed', [c('Ready', 'True', 'Available'), c('Synced', 'True', 'ReconcileSuccess'),
                                       c('AuthnMappingApplied', 'False', 'AuthnNotInstalled')], 'Ready', 'green'),
    ('scaled to zero', [c('Ready', 'True', 'ScaledToZero'), c('Synced', 'True', 'ReconcileSuccess'),
                        c('ControllerActive', 'False', 'ScaledToZero')], 'Ready', 'green'),
    # --- informational: the old rule read each of these as Degraded/red ---
    ('INFORMATIONAL converging + authn not installed', [c('Ready', 'Unknown', 'NotObserved'),
                                                       c('AuthnMappingApplied', 'False', 'AuthnNotInstalled')], 'NotObserved', 'orange'),
    ('INFORMATIONAL converging + scaled to zero', [c('Ready', 'Unknown', 'NotObserved'),
                                                  c('ControllerActive', 'False', 'ScaledToZero')], 'NotObserved', 'orange'),
    ('INFORMATIONAL converging + schema not fully enforced', [c('Ready', 'Unknown', 'NotObserved'),
                                                             c('SchemaFullyEnforced', 'False', 'ConstraintsNotEnforced')], 'NotObserved', 'orange'),
    ('INFORMATIONAL no Ready yet + delegation unsupported', [c('AuthnDelegation', 'False', 'DelegationUnsupported')], 'Pending', 'orange'),
    # --- core-provider's verdicts (docs/cd-ready-reasons.md) ---
    ('schema default contradiction', [c('Ready', 'False', 'SchemaDefaultContradiction'),
                                      c('Synced', 'False', 'ReconcileError')], 'Not ready', 'red'),
    ('remote chart unreachable', [c('Ready', 'False', 'RemoteChartUnreachable'), c('Synced', 'True', 'ReconcileSuccess')],
     'Not ready', 'red'),
    ('values schema missing', [c('Ready', 'False', 'ValuesSchemaMissing'), c('Synced', 'True', 'ReconcileSuccess')],
     'Not ready', 'red'),
    ('derived name too long', [c('Ready', 'False', 'DerivedNameTooLong'), c('Synced', 'True', 'ReconcileSuccess')],
     'Not ready', 'red'),
    ('paused', [c('Ready', 'True', 'Available'), c('Synced', 'False', 'ReconcilePaused')], 'Paused', 'gray'),
    # core-provider 2.13.164 (portal#728): Ready=Unknown/ReconcilePaused, written with Synced=False/ReconcilePaused when a paused definition has a pending edit.
    ('paused, both rows', [c('Ready', 'Unknown', 'ReconcilePaused'), c('Synced', 'False', 'ReconcilePaused')], 'Paused', 'gray'),
    ('paused, Ready row alone', [c('Ready', 'Unknown', 'ReconcilePaused')], 'Paused', 'gray'),
    ('paused over a failed Ready', [c('Ready', 'False', 'Unavailable'), c('Synced', 'False', 'ReconcilePaused')], 'Paused', 'gray'),
    ('chart digest not enforceable', [c('Ready', 'False', 'ChartDigestNotEnforceable'), c('Synced', 'True', 'ReconcileSuccess')], 'Not ready', 'red'),
    ('management policy invalid on Ready', [c('Ready', 'False', 'ManagementPolicyInvalid'), c('Synced', 'False', 'ManagementPolicyInvalid')], 'Not ready', 'red'),
    ('deletion policy invalid on Ready', [c('Ready', 'False', 'DeletionPolicyInvalid'), c('Synced', 'False', 'DeletionPolicyInvalid')], 'Not ready', 'red'),
    # The management-policy reasons (core-provider cd-ready-reasons.md, provider-runtime): a create the
    # policy withholds will not happen by itself (failed); an update it withholds leaves a working
    # definition (healthy); an unparseable policy or deletion policy is a Synced=False like any other.
    ('create withheld by policy', [c('Ready', 'False', 'CreateWithheldByPolicy'), c('Synced', 'True', 'ReconcileSuccess')], 'Not ready', 'red'),
    ('update withheld by policy', [c('Ready', 'True', 'UpdateWithheldByPolicy'), c('Synced', 'True', 'ReconcileSuccess')], 'Ready', 'green'),
    ('management policy invalid', [c('Ready', 'True', 'Available'), c('Synced', 'False', 'ManagementPolicyInvalid')], 'NotSynced', 'violet'),
    ('deletion policy invalid', [c('Ready', 'True', 'Available'), c('Synced', 'False', 'DeletionPolicyInvalid')], 'NotSynced', 'violet'),
    ('not observed, error on Synced', [c('Ready', 'Unknown', 'NotObserved'), c('Synced', 'False', 'ReconcileError')],
     'NotSynced', 'red'),
    ('a reason this portal does not know, False', [c('Ready', 'False', 'SomethingNew2028')], 'Not ready', 'red'),
    ('CONVERGING creating', [c('Ready', 'False', 'Creating'), c('Synced', 'True', 'ReconcileSuccess')], 'Creating', 'orange'),
    # A deletion is its own state (test-blueprint-being-deleted.py), not a converging one.
    ('DELETING, by the Ready reason', [c('Ready', 'False', 'Deleting')], 'Being deleted', 'orange'),
    # A converging Ready=False whose pass failed is failed by Synced, and says so (portal#543).
    ('CONVERGING creating, synced false', [c('Ready', 'False', 'Creating'), c('Synced', 'False', 'ReconcileError')], 'NotSynced', 'red'),
    ('ready unknown, no reason', [c('Ready', 'Unknown')], 'Unknown', 'orange'),
]


# (label, text in the pill program, its replacement, the cases that must then fail)
PAUSE_MUTANTS = [
    ('the Synced=False/ReconcilePaused guard removed', '($s.status == "False" and (cdSyncedPaused | index($s.reason // "")) != null)', 'false',
     ['paused', 'paused over a failed Ready']),
    ('the Ready-reason paused guard removed', ' or (cdSyncedPaused | index($r.reason // "")) != null then "paused"', ' then "paused"',
     ['paused, Ready row alone']),
]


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
        proc = subprocess.run(['helm', 'template', 'b', copy, '--set', 'namespace=krateo-blueprints'],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def tags_program(docs):
    header = next(d for d in docs if d.get('metadata', {}).get('name') == 'blueprint-detail-page-header')
    expr = next(t['expression'] for t in header['spec']['widgetDataTemplate'] if t['forPath'] == 'tags')
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def pill(program, conditions):
    data = {'detail': {'status': {'conditions': conditions}}}
    proc = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()}')
    got = json.loads(proc.stdout)[0]
    return got['label'], got['color']


def failures(program, verbose):
    bad = []
    for name, conditions, label, color in CASES:
        got = pill(program, conditions)
        if got != (label, color):
            bad.append(name)
            if verbose:
                print(f'FAIL {name}: got {got[0]}/{got[1]}, want {label}/{color}')
    return bad


# ---- the error Alert -------------------------------------------------------------------------------

ALERT = 'alert-blueprint-detail-definition-failed'
HEADER, GRID = 'blueprint-detail-page-header', 'blueprint-detail-grid'
GENERIC = "This blueprint can’t be offered"
TITLES = re.compile(r'def cdReadyFailedTitles: \{[^}]*\};')
PAUSED_GATE = 'if ($cst | IN("paused", "deleting") | not) then'
GUARD = ' or ((cdReasonActions.Ready.False[$why] // null) != null and (cdReadyFailedTitles[$why] // null) == null)'
DERIVED_MESSAGE = ('derived names do not fit: controller Deployment name '
                   '"data-platform-observability-stack-v10-20-30-controller" is 66 characters, over the 63 allowed')
FAILED = ['Unavailable', 'RemoteChartUnreachable', 'SchemaDefaultContradiction', 'ValuesSchemaMissing',
          'DerivedNameTooLong', 'CreateWithheldByPolicy']


DIGEST_MESSAGE = ('the controller for version 1.2.3 is stopped: its image 1.0.0 does not announce chart-digest (absent), '
                  'so spec.chart.digest cannot be enforced')


def follower_message(follower_digest, owner_namespace, owner_name, owner_digest):
    # Mirrors followerDigestMessage in core-provider 2.13.165
    # (go/core-provider/internal/controllers/compositiondefinitions/cdcannouncement.go), with made-up values.
    enforces = 'digest ' + owner_digest if owner_digest else 'no digest'
    return (f'spec.chart.digest {follower_digest} cannot be enforced: this definition shares its composition controller with '
            f'{owner_namespace}/{owner_name}, which pins {enforces}, '
            "and the shared controller is stopped only for its owner's pin, never on a follower's account. "
            'Make the two digests equal, or remove this one')


FOLLOWER_DIGEST = 'sha256:' + '1' * 64
FOLLOWER_OWNER_PINNED = follower_message(FOLLOWER_DIGEST, 'demo-system', 'fireworks-v1', 'sha256:' + '2' * 64)
FOLLOWER_OWNER_UNPINNED = follower_message(FOLLOWER_DIGEST, 'demo-system', 'fireworks-v1', '')
DIGEST_ACTION = ('The composition controller is stopped, so no composition of this blueprint is changed, until it runs an image that supports pinning '
                 'a chart to one build: roll such an image (a held back image, or a target that cannot pull the new one, is the usual cause), or remove '
                 'the pin from the blueprint. A blueprint that shares its controller with an older one must pin the same build as that one, or none.')


def cm(type_, status, reason='', message=''):
    return {'type': type_, 'status': status, 'reason': reason, 'message': message}


# (name, conditions, the Alert drawn or None for no Alert). A drawn Alert is {title, description, details}; the reason code is inside the details, no chip.
ALERT_CASES = [
    ('derived name too long', [cm('Ready', 'False', 'DerivedNameTooLong', DERIVED_MESSAGE), cm('Synced', 'True', 'ReconcileSuccess')],
     {'title': "This blueprint can’t be offered: a name derived from it is too long",
      'description': "Shorten the chart's name or its version, then publish it again.",
      'details': 'DerivedNameTooLong: ' + DERIVED_MESSAGE}),
    # core-provider 2.13.164's failed reasons: the portal's title, core-provider's action and the condition's message, verbatim.
    ('chart digest not enforceable', [cm('Ready', 'False', 'ChartDigestNotEnforceable', DIGEST_MESSAGE), cm('Synced', 'True', 'ReconcileSuccess')],
     {'title': "This blueprint can’t be offered: its chart pin can’t be enforced",
      'description': DIGEST_ACTION, 'details': 'ChartDigestNotEnforceable: ' + DIGEST_MESSAGE}),
    # A FOLLOWER (shares an older owner's controller; its pin differs from the owner's). The message is core-provider's real format
    # (followerDigestMessage, core-provider 2.13.165) rendered with made-up values; same title, tag and action as the owner case.
    ('chart digest not enforceable, follower, owner pinned', [cm('Ready', 'False', 'ChartDigestNotEnforceable', FOLLOWER_OWNER_PINNED), cm('Synced', 'True', 'ReconcileSuccess')],
     {'title': "This blueprint can’t be offered: its chart pin can’t be enforced",
      'description': DIGEST_ACTION, 'details': 'ChartDigestNotEnforceable: ' + FOLLOWER_OWNER_PINNED}),
    ('chart digest not enforceable, follower, owner unpinned', [cm('Ready', 'False', 'ChartDigestNotEnforceable', FOLLOWER_OWNER_UNPINNED), cm('Synced', 'True', 'ReconcileSuccess')],
     {'title': "This blueprint can’t be offered: its chart pin can’t be enforced",
      'description': DIGEST_ACTION, 'details': 'ChartDigestNotEnforceable: ' + FOLLOWER_OWNER_UNPINNED}),
    ('management policy invalid', [cm('Ready', 'False', 'ManagementPolicyInvalid', 'krateo.io/management-policy "Observe,Banana" does not parse')],
     {'title': "Changes to this blueprint aren’t applied: its management policy can’t be read",
      'description': "An admin fixes its management policy: the message names the value that can't be read.",
      'details': 'ManagementPolicyInvalid: ' + 'krateo.io/management-policy "Observe,Banana" does not parse'}),
    ('deletion policy invalid', [cm('Ready', 'False', 'DeletionPolicyInvalid', 'krateo.io/deletion-policy "keep" is neither delete nor orphan'),
                                 cm('Synced', 'False', 'DeletionPolicyInvalid')],
     {'title': "This blueprint’s deletion policy is not valid", 'description': 'An admin sets its deletion policy to delete or orphan.',
      'details': 'DeletionPolicyInvalid: ' + 'krateo.io/deletion-policy "keep" is neither delete nor orphan'}),
    ('NONE paused, Ready=Unknown/ReconcilePaused alone', [cm('Ready', 'Unknown', 'ReconcilePaused')], None),
    ('NONE paused, both rows', [cm('Ready', 'Unknown', 'ReconcilePaused'), cm('Synced', 'False', 'ReconcilePaused')], None),
    ('a failed reason the JSON does not list', [cm('Ready', 'False', 'SomethingNew2028', 'the new reason says why')],
     {'title': GENERIC, 'description': '', 'details': 'SomethingNew2028: ' + 'the new reason says why'}),
    ('NONE ready', [cm('Ready', 'True', 'Available'), cm('Synced', 'True', 'ReconcileSuccess')], None),
    ('NONE update withheld (Ready=True)', [cm('Ready', 'True', 'UpdateWithheldByPolicy')], None),
    ('NONE CONVERGING creating', [cm('Ready', 'False', 'Creating', 'waiting for the CRD')], None),
    ('NONE deleting', [cm('Ready', 'False', 'Deleting')], None),
    ('NONE Ready=False without a reason (absence rule)', [cm('Ready', 'False', '', 'something')], None),
    ('NONE no conditions', [], None),
    ('NONE Ready unknown, Synced failed', [cm('Ready', 'Unknown', 'NotObserved'), cm('Synced', 'False', 'ReconcileError', 'boom')], None),
    ('NONE paused', [cm('Ready', 'False', 'DerivedNameTooLong', DERIVED_MESSAGE), cm('Synced', 'False', 'ReconcilePaused')], None),
] + [(f'failed {r}', [cm('Ready', 'False', r, f'{r} message')], 'own') for r in FAILED if r != 'DerivedNameTooLong']


def jq(program, data):
    proc = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f'jq failed: {proc.stderr.strip()[:400]}')
    return json.loads(proc.stdout)


def template(doc, for_path):
    e = next(t['expression'] for t in doc['spec']['widgetDataTemplate'] if t['forPath'] == for_path).strip()
    return e.removeprefix('${').removesuffix('}').strip()


def drawn_page(docs, filter_program, conditions):
    """(the page's item ids, the Alert as drawn or None)."""
    by = {d['metadata']['name']: d for d in docs if d.get('metadata', {}).get('name')}
    compdef = {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
               'metadata': {'name': 'data-platform-observability-stack', 'namespace': 'krateo-system',
                            'creationTimestamp': '2026-11-23T00:00:00Z'},
               'spec': {'chart': {'repo': 'data-platform-observability-stack', 'version': '10.20.30'}},
               'status': {'conditions': conditions}}
    out = jq(filter_program, {'name': compdef['metadata']['name'], 'namespace': 'krateo-system', 'compdef': compdef,
                              'catalog': {'entries': {}}, 'comps': {'items': []}})
    ids = [i['resourceRefId'] for i in jq(template(by['page-blueprint-detail'], 'items'), out)]
    if ALERT not in ids:
        return ids, None
    alert = by[ALERT]
    drawn = {t['forPath']: jq(t['expression'].strip()[2:-1], out) for t in alert['spec']['widgetDataTemplate']}
    return ids, {**alert['spec']['widgetData'], **drawn}


def alert_failures(docs, filter_program, verbose):
    bad = []
    titles = set()
    for name, conditions, want in ALERT_CASES:
        ids, got = drawn_page(docs, filter_program, conditions)
        ids = [i for i in ids if i not in ('card-blueprint-detail-verdict', 'blueprint-detail-failed-line')]  # BPD-1: the verdict card sits between the alerts and the grid
        problem = None
        if want is None:
            if got is not None or ids.count(ALERT):
                problem = f'an Alert is mounted: {got}'
        elif got is None:
            problem = 'no Alert'
        elif ids.count(ALERT) != 1 or ids.index(ALERT) != ids.index(HEADER) + 1 or ids.index(GRID) != ids.index(ALERT) + 1:
            problem = f'the Alert is not mounted once, between the header and the grid: {ids}'
        elif (got.get('type'), got.get('showIcon')) != ('error', True):
            problem = f'not a red Alert: type {got.get("type")!r}'
        elif want == 'own':
            reason = conditions[0]['reason']
            if (not got['title'].startswith(GENERIC + ': ') or got['title'] in titles or not got['description']
                    or 'tag' in got or got['details'] != f'{reason}: {reason} message'):
                problem = f'not its own title, a non-empty action, its tag and its message: {got}'
            titles.add(got['title'])
        else:
            have = {k: got.get(k) for k in want}
            if have != want:
                problem = f'got {have}, want {want}'
        if problem:
            bad.append(name)
            if verbose:
                print(f'FAIL alert, {name}: {problem}')
    return bad


def note_program():
    header = next(d for d in render() if d.get('metadata', {}).get('name') == 'blueprint-detail-page-header')
    expr = next(t['expression'] for t in header['spec']['widgetDataTemplate'] if t['forPath'] == 'note')
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def note(program, generation, observed, deleting=False):
    meta = {} if generation is None else {'generation': generation}
    if deleting:
        meta['deletionTimestamp'] = '2026-11-25T10:00:00Z'
    status = {} if observed is None else {'observedGeneration': observed}
    proc = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps({'detail': {'metadata': meta, 'status': status}}),
                          capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def note_failures():
    """The older-spec note (core-provider >= 2.13.130): only while the status describes an older version."""
    program, bad = note_program(), []
    behind = note(program, 4, 3)
    if behind['text'] != 'about the previous version · updating' or 'version 3' not in behind['tooltip'] or 'version 4' not in behind['tooltip']:
        bad.append(f'behind: {behind}')
    if 'not been evaluated yet' not in behind['tooltip']:
        bad.append(f'tooltip wording: {behind}')
    for name, g, o, deleting in (('caught up', 4, 4, False), ('no observedGeneration (older core-provider)', 4, None, False),
                                 ('no generation', None, 2, False), ('being deleted', 4, 3, True)):
        if note(program, g, o, deleting) != {'text': ''}:
            bad.append(f'{name}: {note(program, g, o, deleting)}')
    # Control: a note on any observedGeneration would show on a caught-up definition.
    if note(program.replace('$o < $g', '$o <= $g'), 4, 4) == {'text': ''}:
        bad.append('control: the comparison does not decide the note')
    for b in bad:
        print(f'FAIL older-spec note: {b}')
    print(f'[{"FAIL" if bad else "PASS"}] older-spec note: only while the status describes an older version')
    return len(bad)


def main():
    docs = render()
    program = tags_program(docs)
    if len(VERDICTS.findall(program)) != 1:
        print('FAIL the pill does not read cdState\'s verdict table exactly once')
        return 1
    # Control: with no verdicts, every Ready=False is failed. That must fail exactly the CONVERGING cases.
    old = failures(VERDICTS.sub(NO_VERDICTS, program), verbose=False)
    converging = [name for name, *_ in CASES if name.startswith('CONVERGING')]
    if old != converging:
        print(f'FAIL control: without the verdict table the pill failed {old}, expected exactly {converging}')
        return 1
    # Controls: each guard of the paused state, removed in turn, must fail the cases that need it (portal#728).
    for label, old, new, want in PAUSE_MUTANTS:
        if program.count(old) != 1:
            print(f'FAIL control: {label}: the guard is not in the pill program exactly once')
            return 1
        lost = failures(program.replace(old, new), verbose=False)
        if lost != want:
            print(f'FAIL control: {label}: the pill failed {lost}, expected exactly {want}')
            return 1
    print(f'[PASS] controls: each of the {len(PAUSE_MUTANTS)} paused guards, removed, fails the paused cases that need it')
    print(f'[PASS] control: without core-provider\'s verdicts, the {len(converging)} converging cases read NotReady')
    bad = failures(program, verbose=True)
    print(f'{len(CASES) - len(bad)}/{len(CASES)} blueprint pill cases ok')

    ra = next(d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'blueprint-detail')
    filter_program = ra['spec']['filter']
    if len(TITLES.findall(filter_program)) != 1 or filter_program.count(GUARD) != 1 or filter_program.count(PAUSED_GATE) != 1:
        print('FAIL blueprint-detail does not read cdReadyFailedAlert\'s titles, its guard and the paused gate exactly once')
        return 1
    # Controls: without titles the failed reasons the JSON lists read "not failed", so every Alert of a
    # listed failed reason must go; without the guard a converging Ready=False gets the generic Alert.
    want_lost = [n for n, _, w in ALERT_CASES if w is not None and n != 'a failed reason the JSON does not list']
    lost = alert_failures(docs, TITLES.sub('def cdReadyFailedTitles: {};', filter_program), verbose=False)
    if lost != want_lost:
        print(f'FAIL control: without the titles the Alert cases failed {lost}, expected exactly {want_lost}')
        return 1
    want_gained = [n for n, *_ in ALERT_CASES if n.startswith('NONE CONVERGING')]
    gained = alert_failures(docs, filter_program.replace(GUARD, ''), verbose=False)
    if gained != want_gained:
        print(f'FAIL control: without the guard the Alert cases failed {gained}, expected exactly {want_gained}')
        return 1
    gained = alert_failures(docs, filter_program.replace(PAUSED_GATE, 'if true then'), verbose=False)
    if gained != ['NONE paused']:
        print(f'FAIL control: without the paused gate the Alert cases failed {gained}, expected exactly [\'NONE paused\']')
        return 1
    print(f'[PASS] controls: without the titles {len(want_lost)} failed reasons lose their Alert; without the guard '
          f'{len(want_gained)} converging reasons gain one; without the paused gate the paused one gains one')
    alert_bad = alert_failures(docs, filter_program, verbose=True)
    print(f'{len(ALERT_CASES) - len(alert_bad)}/{len(ALERT_CASES)} blueprint error Alert cases ok')
    return min(len(bad) + len(alert_bad) + note_failures(), 125)


if __name__ == '__main__':
    sys.exit(main())
