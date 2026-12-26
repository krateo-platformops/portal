#!/usr/bin/env python3
"""A child's readiness, over the chart's OWN jq.

A Ready condition is True, False or Unknown. `Unknown` used to fall off the end of the state chain
into "pending", so a child whose provider never reported readiness rendered as CONVERGING — it
looked like it was still working. provider-runtime's framing, and the reason this matters more than
a wrong label: an operator watching a stuck resource waits instead of looking.

The two Unknown cases are split by reason because their causes and fixes differ. `NotObserved` with
Synced=False is "we cannot observe it"; the same reason with Synced=TRUE is a contract breach — the
provider finished Observe and never set Ready — for which the runtime records a Warning event whose
reason is verbatim `ReadyNotSetAfterObserve`.

A child's state is core-provider's verdict for it (classifyChildEval, childhealth.go): a group rule,
not a list of kinds. In a native group only the kinds that carry readiness are judged (apps workloads,
Job, CronJob, Pod, PVC, CRD) and every other native kind is healthy by existence; a custom resource is
read only through a Ready condition (or a documented kind's own), else it has no readiness. So the
page's "N of M healthy" is the count the composition's own Ready verdict was made from.

THE ASSERTION THAT CANNOT BE REPLACED BY A COMMENT: every state the RA can emit must appear in the
relations list's colour map. A state missing from it falls through to the raw state string as a
palette colour NAME, and getColorCode returns near-black for a name it does not know — so the row
renders as dark ink and nothing reports it.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',))
import importlib.util
import json
import re
import sys
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')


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
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-compositions'],
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def named(docs, name):
    for d in docs:
        if d.get('metadata', {}).get('name') == name:
            return d
    raise AssertionError(f'{name} not in the rendered chart')


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data),
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def conds(*triples):
    return [{'type': t, 'status': s, 'reason': r} for t, s, r in triples]


# One managed child, fetched, with these conditions. The shapes mirror what the upstream stages
# project: `found[]` carries the managed entry, `resources` the fetched object.
# The kind a fetched object of each plural here carries: the fetched object is the row's only when its kind is the row's
# (the join is name + namespace + kind), so a fixture's live object names the kind it is.
KIND_OF = {'configmaps': 'ConfigMap', 'rolebindings': 'RoleBinding', 'persistentvolumeclaims': 'PersistentVolumeClaim',
           'namespaces': 'Namespace', 'cronjobs': 'CronJob', 'deployments': 'Deployment', 'statefulsets': 'StatefulSet',
           'daemonsets': 'DaemonSet', 'jobs': 'Job', 'pods': 'Pod', 'roles': 'Role', 'services': 'Service',
           'customresourcedefinitions': 'CustomResourceDefinition', 'ingresses': 'Ingress'}


def payload(conditions, getpath='/api/v1/namespaces/ns/configmaps/c', kind='configmaps', grp=None, phase='', **live):
    grp, rns = ('apiextensions.k8s.io', '') if kind == 'customresourcedefinitions' else (grp or 'core', 'ns')
    return {
        'found': [{'_cn': 'comp', '_cns': 'ns', '_rns': rns, '_name': 'c', '_kind': kind,
                   '_grp': grp, '_ver': 'v1', '_cluster': rns == '', '_getpath': getpath,
                   '_wh': True, '_whMsg': ''}],
        # `live` is the rest of what the resources step projects (gen, ogen, counts).
        'resources': [{'rname': 'c', 'rns': rns, 'rkind': KIND_OF.get(kind, 'ConfigMap'), 'rapi': 'v1' if grp == 'core' else grp + '/v1',
                       'conditions': conditions, 'phase': phase, **live}],
        'name': 'comp', 'namespace': 'ns',
    }


# The condition cases below are read off a KRATEO custom resource (a rest-dynamic-controller kind),
# because core-provider reads conditions only there and on a third-party CR: a ConfigMap carrying a
# Ready=False is healthy by existence (native group), so these cases used to test a reading that the
# controller never makes.
KRATEO_KIND, KRATEO_GRP = 'repoes', 'github.ogen.krateo.io'
KRATEO_PATH = f'/apis/{KRATEO_GRP}/v1alpha1/namespaces/ns/{KRATEO_KIND}/c'


CASES = [
    # (label, conditions, want state, want stateLabel)
    ('Ready=True, Synced=True',   conds(('Ready', 'True', 'Available'), ('Synced', 'True', 'ReconcileSuccess')), 'healthy', 'Healthy'),
    ('Ready=True, Synced=False',  conds(('Ready', 'True', 'Available'), ('Synced', 'False', 'ReconcileError')),  'drift',   'Drift'),
    ('Ready=False',               conds(('Ready', 'False', 'Unavailable'),),                                     'failed',  'NotReady'),
    # THE REGRESSION. Each of these three was "pending" — i.e. rendered as progress.
    ('Unknown/NotObserved + Synced=False',
     conds(('Ready', 'Unknown', 'NotObserved'), ('Synced', 'False', 'ReconcileError')), 'notObserved', 'NotObserved'),
    ('Unknown/NotObserved + Synced=True',
     conds(('Ready', 'Unknown', 'NotObserved'), ('Synced', 'True', 'ReconcileSuccess')), 'readyNotSet', 'ReadyNotSetAfterObserve'),
    ('Unknown, empty reason',
     conds(('Ready', 'Unknown', ''),), 'unknown', 'Unknown'),
    # ObserveFailed is the SAME FACT as NotObserved, from unstructured-runtime rather than
    # provider-runtime. Same state and same rank; the label stays verbatim per reason, because
    # greppability is the point of the rule and an operator reading `ObserveFailed` can find it.
    ('Unknown/ObserveFailed + Synced=False',
     conds(('Ready', 'Unknown', 'ObserveFailed'), ('Synced', 'False', 'ReconcileError')), 'notObserved', 'ObserveFailed'),
    ('Unknown/ObserveFailed + Synced=True',
     conds(('Ready', 'Unknown', 'ObserveFailed'), ('Synced', 'True', 'ReconcileSuccess')), 'readyNotSet', 'ReadyNotSetAfterObserve'),
    # Ready=False is not one thing either, and this was the MIRROR of the Unknown defect: these two
    # are genuinely in progress and were rendering red.
    ('Ready=False/Pending',  conds(('Ready', 'False', 'Pending'),),  'converging', 'Pending'),
    ('Ready=False/Updating', conds(('Ready', 'False', 'Updating'),), 'converging', 'Updating'),
    # And these two are TERMINAL — the controller has stopped and a human must act — where they
    # previously rendered identically to a transient failure.
    ('Ready=False/DriftNotConverging',
     conds(('Ready', 'False', 'DriftNotConverging'),), 'terminal', 'DriftNotConverging'),
    ('Ready=False/AuthorizationDenied',
     conds(('Ready', 'False', 'AuthorizationDenied'),), 'terminal', 'AuthorizationDenied'),
    # A Ready=False reason core-provider's krateoEval does not list as a failure is CONVERGING there
    # (its `default` arm, childhealth.go:1403), so it is here, labelled with the reason verbatim. It
    # used to be "failed", which put a Ready=False/Creating child Composition in the problems list
    # while its parent's own verdict said Creating.
    ('Ready=False/SomeNewReason',
     conds(('Ready', 'False', 'SomeNewReason2028'),), 'converging', 'SomeNewReason2028'),
    ('Ready=False/Creating (a child Composition)',
     conds(('Ready', 'False', 'Creating'),), 'converging', 'Creating'),
    # A timer-bounded helm operation reads Pending (portal.readyReasonDefs, decided 2026-11-15).
    ('Ready=False/HelmOperationInProgress',
     conds(('Ready', 'False', 'HelmOperationInProgress'),), 'converging', 'Pending'),
    ('Ready=False/Unavailable', conds(('Ready', 'False', 'Unavailable'),), 'failed', 'NotReady'),
    ('Ready=Unknown/Unavailable', conds(('Ready', 'Unknown', 'Unavailable'),), 'failed', 'NotReady'),
    ('Ready=False/CreateWithheldByPolicy', conds(('Ready', 'False', 'CreateWithheldByPolicy'),), 'failed', 'NotReady'),
    ('Ready=False/InstallFailing', conds(('Ready', 'False', 'InstallFailing'),), 'failed', 'NotReady'),
    # Ready=True/AssumedUpToDate is ASSERTED, not observed (oasgen-provider#709): unevaluated there,
    # so no readiness here — not healthy.
    ('Ready=True/AssumedUpToDate', conds(('Ready', 'True', 'AssumedUpToDate'),), 'noReadiness', 'AssumedUpToDate'),
    # Resting at Ready=False is the child's declared design (#498): healthy there, healthy here.
    ('Ready=False/TerminalByDesign', conds(('Ready', 'False', 'TerminalByDesign'),), 'healthy', 'TerminalByDesign'),
    # A child Composition that could judge none of its own children: unevaluated (noEvidenceBelow).
    ('Ready=Unknown/ZeroEvidence', conds(('Ready', 'Unknown', 'ZeroEvidence'),), 'noReadiness', 'ZeroEvidence'),
    # Conditions, but none that says ready for a kind with no readiness model: honest, not pending.
    ('no Ready/Available among conditions',
     conds(('Complete', 'True', ''),), 'noReadiness', 'NoReadyCondition'),
    # Only Ready is read on a custom resource. Available is not core-provider's reading of a CR.
    ('Available=True, no Ready', conds(('Available', 'True', ''),), 'noReadiness', 'NoReadyCondition'),
]

# oasgen-provider 1.8.1: a spec edit that is never sent to the vendor leaves Synced successful, so
# these two Ready=False reasons are the only sign. They READ as "requires your action" (the terminal
# state: red, a human must act), carry the condition's message VERBATIM as the row's detail, and a
# one-line action ordered by who can act: the editing user can usually only revert.
NOUPDATE_MSG = ('spec.a, spec.b changed at generation 4 but this kind declares no update verb; '
                'revert the change or declare one in the RestDefinition')
SCOPE_MSG = ("spec.a changed at generation 4; spec.a is outside this kind's compareScope, so the "
             'change is never compared; revert it or widen compareScope')
SPEC_CHANGE = [
    ('SpecChangeNoUpdateVerb', NOUPDATE_MSG, 'SpecChangeNoUpdateVerb',
     "Revert the edit, or ask the kind's author to add an update verb to its RestDefinition."),
    ('SpecChangeOutsideCompareScope', SCOPE_MSG, 'SpecChangeOutsideCompareScope',
     "Revert the edit, or ask the kind's author to widen compareScope."),
]
HELP_ABSENT = "This warning appears only for some resource kinds; when it's absent, that doesn't confirm the edit reached the provider."

# EXISTING IS NOT BEING HEALTHY (portal#230): with no conditions, only a kind whose existence is
# its state is healthy by presence. (label, kind, group, phase, state, stateLabel, healthPercent)
PRESENCE_CASES = [
    ('a ConfigMap with no conditions', 'configmaps', 'core', '', 'healthy', 'Healthy', 100),
    ('a RoleBinding with no conditions', 'rolebindings', 'rbac.authorization.k8s.io', '', 'healthy', 'Healthy', 100),
    ('a Failed MongoDBCommunity (no conditions, status.phase)', 'mongodbcommunity', 'mongodbcommunity.mongodb.com', 'Failed', 'noReadiness', 'Failed', 50),
    ('a custom resource with no conditions and no phase', 'widgets', 'example.io', '', 'noReadiness', 'NoReadyCondition', 50),
    ('a Bound PersistentVolumeClaim', 'persistentvolumeclaims', 'core', 'Bound', 'healthy', 'Bound', 100),
    ('an Active Namespace', 'namespaces', 'core', 'Active', 'healthy', 'Healthy', 100),
    # core-provider never reads a Namespace: native and not judged, so healthy by existence,
    # Terminating included (it used to be "converging" here).
    ('a Terminating Namespace', 'namespaces', 'core', 'Terminating', 'healthy', 'Healthy', 100),
    ('a Pending PersistentVolumeClaim', 'persistentvolumeclaims', 'core', 'Pending', 'converging', 'Pending', 50),
    ('a Lost PersistentVolumeClaim', 'persistentvolumeclaims', 'core', 'Lost', 'failed', 'Lost', 20),
    # pvcReady: a phase not yet written is healthy, fail-safe (it used to be "converging" here).
    ('a PersistentVolumeClaim with no phase yet', 'persistentvolumeclaims', 'core', '', 'healthy', 'Healthy', 100),
    # THE GROUP RULE (isNativeGroup): a native kind no list here names is healthy by existence. Each of
    # these read "noReadiness" before, because it was not on the presence list.
    ('an HPA (autoscaling)', 'horizontalpodautoscalers', 'autoscaling', '', 'healthy', 'Healthy', 100),
    ('a PDB (policy)', 'poddisruptionbudgets', 'policy', '', 'healthy', 'Healthy', 100),
    ('a Lease (coordination.k8s.io)', 'leases', 'coordination.k8s.io', '', 'healthy', 'Healthy', 100),
    ('a ControllerRevision (apps, unjudged)', 'controllerrevisions', 'apps', '', 'healthy', 'Healthy', 100),
    ('a CronJob (batch)', 'cronjobs', 'batch', '', 'healthy', 'Healthy', 100),
    ('a legacy extensions kind', 'ingresses', 'extensions', '', 'healthy', 'Healthy', 100),
]

# A CRD child: readiness is Established/NamesAccepted, never Ready (the demo cluster authn-crd showed
# "pending" forever). The arms are core-provider#473's crdReady, so portal and composition agree.
CRD = '/apis/apiextensions.k8s.io/v1/customresourcedefinitions/c'
CRD_CASES = [
    ('CRD Established=True', conds(('NamesAccepted', 'True', 'NoConflicts'), ('Established', 'True', 'InitialNamesAccepted')), 'healthy', 'Healthy'),
    ('CRD NamesAccepted=False', conds(('NamesAccepted', 'False', 'KindConflict'), ('Established', 'False', 'NotAccepted')), 'failed', 'KindConflict'),
    # A fresh CRD is briefly Established=False: progress, never a failure flash on install.
    ('CRD Established=False', conds(('NamesAccepted', 'True', 'NoConflicts'), ('Established', 'False', 'Installing')), 'converging', 'Creating'),
    ('CRD Established=Unknown', conds(('Established', 'Unknown', ''),), 'converging', 'Creating'),
    ('CRD with no conditions yet', [], 'converging', 'Creating'),
    # crdReady's order: NamesAccepted=False first (even while Established), and Established counts
    # only while not Terminating.
    ('CRD established but terminating', conds(('Established', 'True', 'InitialNamesAccepted'), ('Terminating', 'True', 'InstanceDeletionInProgress')), 'converging', 'Terminating'),
    ('CRD name conflict while Established', conds(('NamesAccepted', 'False', 'ListKindConflict'), ('Established', 'True', 'InitialNamesAccepted')), 'failed', 'ListKindConflict'),
]

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


docs = render()
prog = named(docs, 'composition-resources')['spec']['filter']

ALL = [(l, c, s, lb, KRATEO_KIND, KRATEO_GRP, KRATEO_PATH) for l, c, s, lb in CASES] + \
      [(l, c, s, lb, 'customresourcedefinitions', None, CRD) for l, c, s, lb in CRD_CASES]

for label, conditions, want_state, want_label, kind, grp, getpath in ALL:
    out = jq(prog, payload(conditions, getpath=getpath, kind=kind, grp=grp))
    rows = out['resources']
    check(f'{label}: one row', len(rows), 1)
    if not rows:
        continue
    check(f'{label}: state', rows[0]['state'], want_state)
    check(f'{label}: stateLabel', rows[0]['stateLabel'], want_label)
    # The generic NotReady is this chart's own word, so it names the same key the title pill uses; a reason taken from the object stays verbatim.
    check(f'{label}: labelKey only on the generic NotReady', rows[0].get('labelKey'), 'app.compositions.rollout.not-ready' if want_label == 'NotReady' else ('app.compositions.resources.state-healthy' if want_label == 'Healthy' else None))
    # A row with no health signal carries its CODE apart, so the table can say "No health signal" and keep the code for the tooltip.
    check(f'{label}: noSignalCode is the code of a no-signal row, and only that', rows[0].get('noSignalCode'), 'Ready=Unknown' if want_state == 'unknown' else want_label if ((want_state == 'noReadiness' and want_label in ('NoReadyCondition', 'ZeroEvidence', 'GrantNotSettled', 'AssumedUpToDate')) or want_state in ('notObserved', 'readyNotSet')) else '')
    # THE PARTITION. Every checked row belongs to exactly one counted bucket; a state added later
    # must not land in an existing one silently, which is how Ready=Unknown became "pending".
    # healthyCount is core-provider's count and so INCLUDES the drifted rows; driftCount is the
    # display count of those same rows. Every other display state has its own bucket.
    buckets = ['healthyCount', 'failedCount', 'pendingCount',
               'notObservedCount', 'readyNotSetCount', 'unknownCount',
               'terminalCount', 'convergingCount', 'noReadinessCount', 'notFoundCount']
    summed = sum(out.get(b, 0) for b in buckets)
    check(f'{label}: counts sum to total', summed, out['total'])
    # THE BOUNDARY. The portal's finer states sit inside core-provider's buckets: none of these may
    # be counted healthy or without readiness, so a later change cannot move one across silently.
    if want_state in ('notObserved', 'readyNotSet', 'unknown', 'terminal'):
        check(f'{label}: {want_state} crosses neither the healthy nor the noReadiness boundary',
              (out['healthyCount'], out['noReadinessCount'], rows[0].get('countedAs')), (0, 0, want_state))

for label, kind, grp, phase, want_state, want_label, want_pct in PRESENCE_CASES:
    out = jq(prog, payload([], getpath=f'/apis/{grp}/v1/namespaces/ns/{kind}/c', kind=kind, grp=grp, phase=phase))
    row = out['resources'][0]
    check(f'{label}: state, label, percent', (row['state'], row['stateLabel'], row['healthPercent']), (want_state, want_label, want_pct))
# The composition whose child failed this way no longer reads 100% match.
out = jq(prog, payload([], getpath='/apis/mongodbcommunity.mongodb.com/v1/namespaces/ns/mongodbcommunity/c',
                       kind='mongodbcommunity', grp='mongodbcommunity.mongodb.com', phase='Failed'))
check('a failed conditionless custom resource: not healthy, not converged', (out['healthyCount'], out['converged']), (0, False))

# ---------------------------------------------------------------------------------------------
# core-provider's classifyChildEval, kind by kind (childhealth.go:832-879). Each case is the child
# as it is fetched — conditions, phase and the counts the resources step projects — and the state
# the controller's own rollup gives it. (label, kind, group, conditions, phase, live, state, label)
BUSY = conds(('AbleToScale', 'True', 'ReadyForNewScale'), ('ScalingActive', 'False', 'FailedGetResourceMetric'))
GROUP_CASES = [
    # A native kind's conditions are NOT read: healthy by existence whatever they say.
    ('an HPA whose metrics fail', 'horizontalpodautoscalers', 'autoscaling', BUSY, '', {}, 'healthy', 'Healthy'),
    ('a PDB with no disruption allowed', 'poddisruptionbudgets', 'policy',
     conds(('DisruptionAllowed', 'False', 'InsufficientPods'),), '', {}, 'healthy', 'Healthy'),
    ('an APIService Available=False', 'apiservices', 'apiregistration.k8s.io',
     conds(('Available', 'False', 'MissingEndpoints'),), '', {}, 'healthy', 'Healthy'),
    ('a Namespace Terminating with conditions', 'namespaces', 'core',
     conds(('NamespaceDeletionContentFailure', 'False', 'ContentDeleted'),), 'Terminating', {}, 'healthy', 'Healthy'),
    ('a ConfigMap carrying a Ready=False', 'configmaps', 'core', conds(('Ready', 'False', 'Unavailable'),), '', {}, 'healthy', 'Healthy'),
    ('a ConfigMap, plain', 'configmaps', 'core', [], '', {}, 'healthy', 'Healthy'),
    # workloadReady (:1438-1456): replica counts, never failed; spec.replicas defaults to 1.
    ('a Deployment 2 of 2 ready', 'deployments', 'apps', conds(('Available', 'True', 'MinimumReplicasAvailable'),), '',
     {'counts': {'replicas': 2, 'readyReplicas': 2}}, 'healthy', 'Healthy'),
    ('a Deployment 0 of 1 ready, Available=False', 'deployments', 'apps', conds(('Available', 'False', 'MinimumReplicasUnavailable'),), '',
     {'counts': {'replicas': 1, 'readyReplicas': None, 'unavailableReplicas': 1}}, 'converging', 'NotReady'),
    ('a Deployment with replicas unset and none ready', 'deployments', 'apps', [], '', {'counts': {}}, 'converging', 'NotReady'),
    ('a Deployment scaled to 0', 'deployments', 'apps', [], '', {'counts': {'replicas': 0}}, 'healthy', 'Healthy'),
    ('a StatefulSet 3 of 3, 1 unavailable', 'statefulsets', 'apps', [], '',
     {'counts': {'replicas': 3, 'readyReplicas': 3, 'unavailableReplicas': 1}}, 'converging', 'NotReady'),
    ('a DaemonSet on every node', 'daemonsets', 'apps', [], '',
     {'counts': {'desiredNumberScheduled': 3, 'numberReady': 3, 'numberUnavailable': 0}}, 'healthy', 'Healthy'),
    ('a DaemonSet short of a node', 'daemonsets', 'apps', [], '',
     {'counts': {'desiredNumberScheduled': 3, 'numberReady': 2, 'numberUnavailable': 1}}, 'converging', 'NotReady'),
    # jobReady (:1498-1507).
    ('a Job that succeeded', 'jobs', 'batch', conds(('Complete', 'True', 'CompletionsReached'),), '',
     {'counts': {'succeeded': 1, 'backoffLimit': 6}}, 'healthy', 'Healthy'),
    ('a Job past its backoffLimit', 'jobs', 'batch', conds(('Failed', 'True', 'BackoffLimitExceeded'),), '',
     {'counts': {'failed': 7, 'backoffLimit': 6}}, 'failed', 'BackoffLimitExceeded'),
    ('a Job still running', 'jobs', 'batch', [], '', {'counts': {'failed': 1, 'backoffLimit': 6}}, 'converging', 'Running'),
    # podReady (:999-1016).
    ('a Pod that Succeeded', 'pods', 'core', conds(('Ready', 'False', 'PodCompleted'),), 'Succeeded', {}, 'healthy', 'Healthy'),
    ('a Pod that Failed', 'pods', 'core', conds(('Ready', 'False', 'PodFailed'),), 'Failed', {}, 'failed', 'Failed'),
    ('a Running Pod, Ready', 'pods', 'core', conds(('Ready', 'True', ''),), 'Running', {}, 'healthy', 'Healthy'),
    ('a Running Pod failing its probe', 'pods', 'core', conds(('Ready', 'False', 'ContainersNotReady'),), 'Running', {}, 'converging', 'NotReady'),
    ('a Pending Pod', 'pods', 'core', conds(('PodScheduled', 'False', 'Unschedulable'),), 'Pending', {}, 'converging', 'Pending'),
    # pvcReady reads the phase even when the claim carries conditions (a resize).
    ('a Bound PVC mid-resize', 'persistentvolumeclaims', 'core', conds(('Resizing', 'True', ''),), 'Bound', {}, 'healthy', 'Bound'),
    # thirdPartyEval (:904-949): a current Ready, or a documented kind's own condition; nothing else.
    ('a CR in an undocumented shape (Synced only)', 'widgets', 'example.io', conds(('Synced', 'True', 'ReconcileSuccess'),), '', {}, 'noReadiness', 'NoReadyCondition'),
    ('a CR with only Available', 'widgets', 'example.io', conds(('Available', 'True', ''),), '', {}, 'noReadiness', 'NoReadyCondition'),
    ('a CR Ready=True', 'clusters', 'postgresql.cnpg.io', conds(('Ready', 'True', 'ClusterIsReady'),), '', {}, 'healthy', 'Healthy'),
    # Not failed: a third party's reasons are its own vocabulary.
    ('a CR Ready=False', 'clusters', 'postgresql.cnpg.io', conds(('Ready', 'False', 'ClusterIsNotReady'),), '', {}, 'converging', 'ClusterIsNotReady'),
    ('a CR Ready=True for an older generation', 'clusters', 'postgresql.cnpg.io',
     [{'type': 'Ready', 'status': 'True', 'reason': 'ClusterIsReady', 'observedGeneration': 3}], '', {'gen': 4}, 'converging', 'Updating'),
    ('a CR Ready=True, status.observedGeneration behind', 'keycloaks', 'k8s.keycloak.org',
     conds(('Ready', 'True', '')), '', {'gen': 2, 'ogen': 1}, 'converging', 'Updating'),
    ('a CR Ready=True, current', 'keycloaks', 'k8s.keycloak.org', conds(('Ready', 'True', '')), '', {'gen': 2, 'ogen': 2}, 'healthy', 'Healthy'),
    ('a kagent ModelConfig Accepted', 'modelconfigs', 'kagent.dev', conds(('Accepted', 'True', 'ModelConfigReconciled'),), '', {}, 'healthy', 'Healthy'),
    ('a kagent ModelConfig, refs unresolved', 'modelconfigs', 'kagent.dev',
     conds(('Accepted', 'True', 'ModelConfigReconciled'), ('ResolvedRefs', 'False', 'SecretNotFound')), '', {}, 'converging', 'SecretNotFound'),
    ('a kagent ModelConfig not Accepted', 'modelconfigs', 'kagent.dev',
     conds(('Accepted', 'False', 'ModelConfigReconcileFailed'),), '', {}, 'converging', 'ModelConfigReconcileFailed'),
    # `Accepted` is never read generically: in Gateway API, Accepted is not Programmed.
    ('a Gateway API HTTPRoute Accepted', 'httproutes', 'gateway.networking.k8s.io',
     conds(('Accepted', 'True', 'Accepted'),), '', {}, 'healthy', 'Healthy'),  # .k8s.io: native, by existence
    ('another CR with only Accepted', 'agents', 'kagent.dev', conds(('Accepted', 'True', ''),), '', {}, 'noReadiness', 'NoReadyCondition'),
]
group_emitted = set()
for label, kind, grp, c, phase, live, want_state, want_label in GROUP_CASES:
    path = f'/apis/{grp}/v1/namespaces/ns/{kind}/c' if grp != 'core' else f'/api/v1/namespaces/ns/{kind}/c'
    out = jq(prog, payload(c, getpath=path, kind=kind, grp=grp, phase=phase, **live))
    row = out['resources'][0]
    check(f'{label}: state, label', (row['state'], row['stateLabel']), (want_state, want_label))
    group_emitted.add(row['state'])

# core-provider's own table of a composition's Ready reasons and the verdict a PARENT's rollup gives
# each (docs/ready-reasons.json at the core-provider ref scripts/gen-reason-defs.py pins, the same
# JSON the ready-reasons workflow generates the portal's maps from). A child Composition carrying
# each one lands in that verdict's bucket here.
# The portal's finer states sit inside a bucket: `terminal` is a failure, `unknown` a Ready=Unknown
# core-provider counts converging, notObserved/readyNotSet its unevaluated `notObserved` cause.
VERDICT_STATES = {'healthy': {'healthy'}, 'failed': {'failed', 'terminal'}, 'converging': {'converging', 'unknown'},
                  'unevaluated': {'noReadiness', 'notObserved', 'readyNotSet'}}
_spec = importlib.util.spec_from_file_location('gen_reason_defs', os.path.join(HERE, 'gen-reason-defs.py'))
_gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_gen)
# A Ready entry with no fixed reason (reasonFrom: the reason is copied from elsewhere) has none to feed.
_table = [e for e in _gen.ready_entries(_gen.load_tables()[_gen.COMPOSITION]) if e.get('reason')]
check('the ready-reasons JSON is read', len(_table) > 0, True)
for _row in _table:
    _out = jq(prog, payload(conds(('Ready', _row['status'], _row['reason'])),
                            getpath='/apis/composition.krateo.io/v1-2-0/namespaces/ns/portals/c',
                            kind='portals', grp='composition.krateo.io'))
    _state = _out['resources'][0]['state']
    check(f'child Composition Ready={_row["status"]}/{_row["reason"]}: {_state} is core-provider\'s {_row["verdict"]}',
          _state in VERDICT_STATES.get(_row['verdict'], set()), True)

# THE REASON TABLE IS CHOSEN BY WHO WROTE THE STATUS (#722), not by the child's API group. core-provider's reason JSON names the routing key itself:
# status.writtenBy.name. A child written by composition-dynamic-controller is read with the composition table whatever its group; a composition-group child
# written by anything else is not. A child with no writtenBy at all (an older core-provider writes none) keeps the group rule, so compositions written before it
# keep their reading.
_LISTS = {n: json.loads(re.search(r'def readyUnknown' + n + r': (\[[^\]]*\]);', prog).group(1)) for n in ('Healthy', 'Converging', 'Failed')}
_COMP, _CDC = 'composition.krateo.io', 'composition-dynamic-controller'
_COMP_PATH = '/apis/composition.krateo.io/v1-2-0/namespaces/ns/portals/c'


def _reading(grp, reason, wb):
    kind, path = ('portals', _COMP_PATH) if grp == _COMP else (KRATEO_KIND, KRATEO_PATH)
    live = {} if wb is None else {'wbname': wb}
    row = jq(prog, payload(conds(('Ready', 'Unknown', reason)), getpath=path, kind=kind, grp=grp, **live))['resources'][0]
    return (row['state'], row['stateLabel'])


for _cls, _want in (('Failed', lambda r: ('failed', 'NotReady')), ('Healthy', lambda r: ('healthy', r)), ('Converging', lambda r: ('converging', r))):
    _r = _LISTS[_cls][0]
    check(f'#722: the table lists a {_cls} Ready=Unknown reason to test with', bool(_LISTS[_cls]), True)
    check(f'#722: a composition-group child written by {_CDC} ({_r}) reads as the composition table says', _reading(_COMP, _r, _CDC), _want(_r))
    check(f'#722: a composition-group child written by another controller ({_r}) does NOT get the composition reading', _reading(_COMP, _r, 'unstructured-runtime') != _want(_r), True)
    check(f'#722: a child of another group written by {_CDC} ({_r}) DOES get it', _reading(KRATEO_GRP, _r, _CDC), _want(_r))
    check(f'#722: a child of another group with no writtenBy ({_r}) does not', _reading(KRATEO_GRP, _r, None) != _want(_r), True)
    check(f'#722: a composition-group child with no writtenBy ({_r}) keeps the group rule (an older core-provider writes none)', _reading(_COMP, _r, None), _want(_r))

# DRIFT: counted as core-provider counts it (healthy), shown as what it is (Drift), and it keeps the
# composition from reading converged ("All N resources match the desired state").
out = jq(prog, payload(conds(('Ready', 'True', 'Available'), ('Synced', 'False', 'ReconcileError')),
                       getpath=KRATEO_PATH, kind=KRATEO_KIND, grp=KRATEO_GRP))
check('one drifting child: counted healthy, its row reads Drift, not converged',
      (out['healthyCount'], out['driftCount'], out['total'], out['resources'][0]['state'],
       out['resources'][0]['stateLabel'], out['resources'][0].get('countedAs'), out['converged']),
      (1, 1, 1, 'drift', 'Drift', 'healthy', False))

# CONTROLS for the two assertions above, run on mutated copies of the chart's own program: drift
# counted by its display state, and a Ready=Unknown counted healthy, must each be caught.
DRIFT_ARM = '{s: "drift", l: "Drift", c: "healthy"}'
UNKNOWN_ARM = '{s: "unknown", l: "Unknown", code: true, t: "Ready=Unknown"}'
check('the drift arm carries its count class (both CR arms)', prog.count(DRIFT_ARM), 2)
check('the Ready=Unknown arm is there once', prog.count(UNKNOWN_ARM), 1)
_drift_in = payload(conds(('Ready', 'True', 'Available'), ('Synced', 'False', 'ReconcileError')),
                    getpath=KRATEO_PATH, kind=KRATEO_KIND, grp=KRATEO_GRP)
_ctl = jq(prog.replace(DRIFT_ARM, '{s: "drift", l: "Drift"}'), _drift_in)
check('control: drift counted by its display state is caught', _ctl['healthyCount'] == 1, False)
_ctl = jq(prog.replace(UNKNOWN_ARM, '{s: "unknown", l: "Unknown", c: "healthy", code: true, t: "Ready=Unknown"}'),
          payload(conds(('Ready', 'Unknown', '')), getpath=KRATEO_PATH, kind=KRATEO_KIND, grp=KRATEO_GRP))
check('control: a Ready=Unknown counted healthy is caught', (_ctl['healthyCount'], _ctl['resources'][0].get('countedAs')) == (0, 'unknown'), False)

# A CHILD BEING DELETED (core-provider#678, implemented here ahead of the controller): converging
# "Terminating" for every class — unless the composition itself is being deleted, when the row keeps
# the reading it has without the timestamp.
DELETING = [
    ('a deleting ConfigMap', 'configmaps', 'core', [], '', {}, ('healthy', 'Healthy')),
    ('a deleting Namespace', 'namespaces', 'core', [], 'Terminating', {}, ('healthy', 'Healthy')),
    ('a deleting Deployment', 'deployments', 'apps', [], '', {'counts': {'replicas': 1, 'readyReplicas': 1}}, ('healthy', 'Healthy')),
    ('a deleting failed Pod', 'pods', 'core', [], 'Failed', {}, ('failed', 'Failed')),
]
for label, kind, grp, c, phase, live, without in DELETING:
    path = f'/api/v1/namespaces/ns/{kind}/c' if grp == 'core' else f'/apis/{grp}/v1/namespaces/ns/{kind}/c'
    p = payload(c, getpath=path, kind=kind, grp=grp, phase=phase, deletionTimestamp='2026-11-25T10:00:00Z', **live)
    out = jq(prog, p)
    row = out['resources'][0]
    check(f'{label}: converging Terminating, not counted healthy',
          (row['state'], row['stateLabel'], row.get('countedAs'), out['healthyCount'], out['convergingCount']),
          ('converging', 'Terminating', 'converging', 0, 1))
    p['found'][0]['_cdel'] = True
    row = jq(prog, p)['resources'][0]
    check(f'{label}, under a composition itself being deleted: unchanged', (row['state'], row['stateLabel']), without)
    p['found'][0]['_cdel'] = False
    del p['resources'][0]['deletionTimestamp']
    row = jq(prog, p)['resources'][0]
    check(f'{label}, without the timestamp: its class reading', (row['state'], row['stateLabel']), without)

# THE HEADLINE. One composition with the children the issue names: the page's "N of M healthy" is
# core-provider's count of healthy children, and its no-readiness count is the unevaluated one.
MIXED = [
    ('cm', 'configmaps', 'core', [], {}),
    ('hpa', 'horizontalpodautoscalers', 'autoscaling', BUSY, {}),
    ('pdb', 'poddisruptionbudgets', 'policy', conds(('DisruptionAllowed', 'True', 'SufficientPods'),), {}),
    ('lease', 'leases', 'coordination.k8s.io', [], {}),
    ('cr', 'widgets', 'example.io', conds(('Synced', 'True', 'ReconcileSuccess'),), {}),
    ('crd', 'customresourcedefinitions', 'apiextensions.k8s.io',
     conds(('NamesAccepted', 'True', 'NoConflicts'), ('Established', 'False', 'Installing')), {}),
]
mixed = {'found': [], 'resources': [], 'name': 'comp', 'namespace': 'ns'}
for nm, kind, grp, c, live in MIXED:
    rns = '' if kind == 'customresourcedefinitions' else 'ns'
    path = (f'/apis/{grp}/v1/{kind}/{nm}' if rns == '' else
            f'/api/v1/namespaces/ns/{kind}/{nm}' if grp == 'core' else f'/apis/{grp}/v1/namespaces/ns/{kind}/{nm}')
    mixed['found'].append({'_cn': 'comp', '_cns': 'ns', '_rns': rns, '_name': nm, '_kind': kind, '_grp': grp, '_ver': 'v1',
                           '_cluster': rns == '', '_getpath': path, '_wh': True, '_whMsg': ''})
    mixed['resources'].append({'rname': nm, 'rns': rns, 'rkind': '', 'conditions': c, 'phase': '', **live})
out = jq(prog, mixed)
check('the mixed composition: healthy / no readiness / converging of total',
      (out['healthyCount'], out['noReadinessCount'], out['convergingCount'], out['total']), (4, 1, 1, 6))

# The resources step projects what those predicates read, off the object as fetched: the counts and
# generations, and nothing that errors on a kind whose spec is not an object.
res_prog = [_st for _st in named(docs, 'composition-resources')['spec']['api'] if _st['name'] == 'resources'][0]['filter']
_deploy = {'metadata': {'name': 'd', 'namespace': 'ns', 'generation': 4},
           'spec': {'replicas': 2, 'backoffLimit': None},
           'status': {'readyReplicas': 1, 'unavailableReplicas': 1, 'observedGeneration': 3, 'conditions': []}}
_odd = {'metadata': {'name': 'o', 'namespace': 'ns'}, 'spec': 'not-an-object', 'status': {}}
_proj = jq(res_prog, {'resources': _deploy}) + jq(res_prog, {'resources': _odd})
_wb = jq(res_prog, {'resources': {'kind': 'Portal', 'apiVersion': 'composition.krateo.io/v1-2-0', 'metadata': {'name': 'w', 'namespace': 'ns'}, 'status': {'writtenBy': {'name': 'composition-dynamic-controller', 'version': '2.13.135'}, 'conditions': []}}})
_wb += jq(res_prog, {'resources': {'kind': 'Portal', 'apiVersion': 'composition.krateo.io/v1-2-0', 'metadata': {'name': 'x', 'namespace': 'ns'}, 'status': {'writtenBy': 'not-an-object', 'conditions': []}}})
_wb += jq(res_prog, {'resources': _odd})
check('#722: the resources step projects who wrote the status (its name; nothing when it is absent or not an object)', [(_p['rname'], _p.get('wbname')) for _p in _wb],
      [('w', 'composition-dynamic-controller'), ('x', ''), ('o', '')])
check('resources step: a Deployment counts and generations',
      [(_p['rname'], _p.get('gen'), _p.get('ogen'), *[(_p.get('counts') or {}).get(k)
        for k in ('replicas', 'readyReplicas', 'unavailableReplicas')]) for _p in _proj],
      [('d', 4, 3, 2, 1, 1), ('o', 0, None, None, None, None)])

# The RA names core-provider's function as the source of truth, beside the chain that ports it.
with open(os.path.join(CHART, 'templates', 'restaction.composition-resources.yaml'), encoding='utf-8') as fh:
    _src = fh.read()
check('the RA names classifyChildEval as its source of truth', 'core-provider\'s classifyChildEval' in _src, True)
check('the presence list is gone (the rule is by group)', '$presenceKind' in _src, False)

for _reason, _msg, _label, _action in SPEC_CHANGE:
    _c = [{'type': 'Ready', 'status': 'False', 'reason': _reason, 'message': _msg},
          {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]
    _out = jq(prog, payload(_c, getpath=KRATEO_PATH, kind=KRATEO_KIND, grp=KRATEO_GRP))
    _row = _out['resources'][0]
    check(f'{_reason}: the requires-action state, label, verbatim message, action',
          (_row['state'], _row['stateLabel'], _row.get('detail'), _row.get('action')),
          ('terminal', _label, _msg, _action))
    check(f'{_reason}: counted terminal, never healthy', (_out['healthyCount'], _out['terminalCount']), (0, 1))
    # The message is never parsed: an odd one passes through byte for byte.
    _odd_msg = 'spec.x changed at generation 9 -- "quoted" {braces} \u00e9'
    _c[0]['message'] = _odd_msg
    check(f'{_reason}: an arbitrary message is shown verbatim',
          jq(prog, payload(_c, getpath=KRATEO_PATH, kind=KRATEO_KIND, grp=KRATEO_GRP))['resources'][0].get('detail'), _odd_msg)
# DriftNotConverging is unchanged: terminal, its own reason as the label, and no detail or action.
_row = jq(prog, payload([{'type': 'Ready', 'status': 'False', 'reason': 'DriftNotConverging', 'message': 'x'}],
                        getpath=KRATEO_PATH, kind=KRATEO_KIND, grp=KRATEO_GRP))['resources'][0]
check('DriftNotConverging: unchanged', (_row['state'], _row['stateLabel'], _row.get('detail'), _row.get('action')),
      ('terminal', 'DriftNotConverging', '', ''))
# NO POSITIVE "APPLIED". The provider raises these only for some kinds, so the
# absence of a warning proves nothing: a Ready=True resource carries no marker of any kind.
_row = jq(prog, payload(conds(('Ready', 'True', 'Available'), ('Synced', 'True', 'ReconcileSuccess')),
                        getpath=KRATEO_PATH, kind=KRATEO_KIND, grp=KRATEO_GRP))['resources'][0]
check('Ready=True: no detail, no action, no "applied" anywhere in the row',
      (_row.get('detail'), _row.get('action'), 'applied' in json.dumps(_row).lower()), ('', '', False))

# A state the chain can emit but nothing counts would pass every case above and still be wrong, so
# the set of emitted states is compared against the colour map rather than enumerated by hand.
emitted = set()
for _, conditions, _, _, kind, grp, getpath in ALL:
    emitted.add(jq(prog, payload(conditions, getpath=getpath, kind=kind, grp=grp))['resources'][0]['state'])
# `unread` (a Secret, refused by fetchablePath) and `pending` (managed but not fetched) are reachable
# through inputs these fixtures do not build; they are in the map and in the chain, so they are
# listed here rather than silently excluded.
emitted |= {'unread', 'pending'}
emitted |= group_emitted
# `notFound` (managed, not fetched, and the apiserver said NotFound) is built by the NOT THERE cases
# below; it is listed here so the maps are checked against it.
emitted |= {'notFound'}

relations = named(docs, 'table-composition-detail-relations')
# The tone map lives in the dataSource expression (a Table has no colour map): read it back by running the expression on one row per state.
_REL_EXPR = [e for e in relations['spec']['widgetDataTemplate'] if e['forPath'] == 'dataSource'][0]['expression']
_REL_PROG = _REL_EXPR[len('${'):-1] if _REL_EXPR.startswith('${') else _REL_EXPR
def _tone(state):
    _rows = jq(_REL_PROG, {'resources': [{'kind': 'K', 'name': 'n', 'state': state, 'stateLabel': 'Label', 'navHref': ''}]})
    _cell = [c for c in _rows[0] if c['valueKey'] == 'state'][0]
    return _cell.get('color')
_COL_EXPR = [e for e in relations['spec']['widgetDataTemplate'] if e['forPath'] == 'columns'][0]['expression']
_COL_PROG = _COL_EXPR[len('${'):-1]
def _cols(*states):
    return [c['valueKey'] for c in jq(_COL_PROG, {'resources': [{'kind': 'K', 'name': 'n', 'state': st} for st in states]})]
check('Relations: the Status column is always drawn, so every row says its state', (_cols('healthy', 'healthy'), _cols()), (['kind', 'name', 'state'], ['kind', 'name', 'state']))
check('control: one resource with something to say brings the Status column back', (_cols('healthy', 'failed'), _cols('unread'), _cols('converging', 'healthy')), (['kind', 'name', 'state'],) * 3)
check('every column titled by a catalog key', all(c.get('titleKey', '').startswith('app.compositions.') for c in jq(_COL_PROG, {'resources': [{'state': 'failed'}]})), True)
def _statecell(row):
    return [c for c in jq(_REL_PROG, {'resources': [dict({'kind': 'K', 'name': 'n', 'navHref': ''}, **row)]})[0] if c['valueKey'] == 'state'][0]
_nsc = _statecell({'state': 'noReadiness', 'stateLabel': 'NoReadyCondition', 'noSignalCode': 'NoReadyCondition'})
check('Relations: a row with no health signal says so in words, by catalog key, the code in the tooltip', (_nsc.get('stringValue'), _nsc.get('stringValueKey'), _nsc.get('tooltip')), ('No health signal', 'app.compositions.resources.state-no-signal', 'NoReadyCondition'))
for _st, _code in (('notObserved', 'NotObserved'), ('notObserved', 'ObserveFailed'), ('readyNotSet', 'ReadyNotSetAfterObserve')):
    _c = _statecell({'state': _st, 'stateLabel': _code, 'noSignalCode': _code})
    check(f'Relations: {_st} ({_code}) says the same words as the other no-signal rows, the code in the tooltip', (_c.get('stringValue'), _c.get('stringValueKey'), _c.get('tooltip')), ('No health signal', 'app.compositions.resources.state-no-signal', _code))
_unk = _statecell({'state': 'unknown', 'stateLabel': 'Unknown', 'noSignalCode': 'Ready=Unknown'})
check('Relations: a Ready=Unknown row counted without a health signal says the same words, "Ready=Unknown" in the tooltip', (_unk.get('stringValue'), _unk.get('stringValueKey'), _unk.get('tooltip')), ('No health signal', 'app.compositions.resources.state-no-signal', 'Ready=Unknown'))
_unk0 = _statecell({'state': 'unknown', 'stateLabel': 'Unknown', 'noSignalCode': ''})
check('control: a row that carries no code keeps its own label, no tooltip', (_unk0.get('stringValue'), _unk0.get('tooltip')), ('Unknown', None))
_phase = _statecell({'state': 'noReadiness', 'stateLabel': 'Failed', 'noSignalCode': ''})
check('control: a child\'s own status.phase stays as the object says it, no tooltip', (_phase.get('stringValue'), _phase.get('stringValueKey'), _phase.get('tooltip')), ('Failed', None, None))
_zero = _statecell({'state': 'noReadiness', 'stateLabel': 'ZeroEvidence', 'noSignalCode': 'ZeroEvidence'})
check('Relations: a recorded reason with no health signal reads the same, its code in the tooltip', (_zero.get('stringValue'), _zero.get('tooltip')), ('No health signal', 'ZeroEvidence'))
import re as _re
_tone_src = _re.search(r'\{([^{}]*)\} as \$tone', _REL_EXPR).group(1)
colour_map = dict(_re.findall(r'(\w+): "(\w+)"', _tone_src))
check('the tone map\'s own entries are what the expression paints', {s: _tone(s) for s in colour_map if s != 'healthy'}, {s: c for s, c in colour_map.items() if s != 'healthy'})
missing = sorted(emitted - set(colour_map))
extra = sorted(set(colour_map) - emitted)
check('every emitted state has a colour', missing, [])
check('no colour map entry is dead', extra, [])
# And every colour is a real palette name: getColorCode returns near-black for one it cannot resolve,
# which is a wrong colour rather than an error.
PALETTE = {'green', 'violet', 'orange', 'red', 'gray', 'slate', 'blue', 'success', 'warning', 'error'}  # success/warning/error: the status inks of a plain-text cell (Table schema, 1.8.226)
check('every mapped colour is a palette name', sorted(set(colour_map.values()) - PALETTE), [])
# The row's detail and action reach the widget, and the view says what the warning cannot see.
_rel_expr = [e for e in relations['spec']['widgetDataTemplate'] if e['forPath'] == 'dataSource'][0]['expression']
def _order(*states):
    _rows = jq(_REL_PROG, {'resources': [{'kind': 'K', 'name': f'{st}-{i}', 'state': st, 'stateLabel': 'L', 'navHref': ''} for i, st in enumerate(states)]})
    return [[c for c in r if c['valueKey'] == 'name'][0]['stringValue'] for r in _rows]
check('the relations table lists failed, then drifted, then still coming up, then healthy, then kinds with no state (each group in the composition\'s own order)',
      _order('healthy', 'noReadiness', 'converging', 'drift', 'healthy', 'failed', 'pending', 'unread', 'notFound'),
      ['failed-5', 'notFound-8', 'drift-3', 'converging-2', 'pending-6', 'healthy-0', 'healthy-4', 'noReadiness-1', 'unread-7'])
_hrow = jq(_rel_expr[len('${'):-1], {'resources': [{'kind': 'Deployment', 'name': 'web', 'state': 'healthy', 'stateLabel': 'Ready'}]})[0]
check('no Resources column sorts (the canvas draws no sort arrows)', [c.get('sortable') for c in jq(_COL_PROG, {'resources': [{'kind': 'K', 'name': 'n', 'state': 'failed'}]})], [False] * 3)
check('a healthy resource says Ready in the success ink as a plain word (canvas), not a Tag and not an empty cell', [(c['kind'], c['stringValue'], c.get('color')) for c in _hrow if c['valueKey'] == 'state'], [('jsonSchemaType', 'Ready', 'success')])
check('the relations table passes the detail and action through', ('.detail' in _rel_expr, '.action' in _rel_expr), (True, True))
_card = named(docs, 'card-composition-detail-relations')['spec']['widgetData']
check('the Resources card has no help icon in its title (canvas): the note about a missing warning is not drawn there', 'tooltip' in _card, False)
for _name in ('table-composition-detail-relations', 'list-composition-detail-problems', 'card-composition-detail-relations'):
    check(f'{_name}: never claims an edit was applied', 'applied' in json.dumps(named(docs, _name)['spec']).lower().replace('not applied', ''), False)

# The label must come from the RA verbatim, not be re-cased in the widget: `ReadyNotSetAfterObserve`
# cannot be produced by capitalising a state string.
expr = [e for e in relations['spec']['widgetDataTemplate'] if e['forPath'] == 'dataSource'][0]['expression']
check('stateLabel is passed through, not re-cased', 'ascii_upcase' in expr, False)

# ---------------------------------------------------------------------------------------------
# THE JOIN: a fetched object belongs to a row by name and the CHILD's namespace.
#
# Not by group or kind: an informer-served object has no apiVersion/kind (snowplow
# dispatchViaInformer), so a fixture object here carries neither, as such an object would.
#
# It used to join on the COMPOSITION's namespace. A page chart's composition lives in krateo-system
# and its widgets in the page's own namespace, so on the demo cluster alerts-page read 44 of its 45
# children "Pending" although every one was fetched; portal's 17 demo-system Roles/RoleBindings the
# same. The cases above could not see it: their one child sits in the composition's namespace.
# So these children do NOT, and each carries a condition that makes a joined row distinguishable
# from an unjoined one ("pending").
#
# _rns comes from the found step, so that step's own jq is run over status.managed paths first.
found_prog = next(st for st in named(docs, 'composition-resources')['spec']['api'] if st['name'] == 'found')['filter']
managed = [
    {'path': '/apis/rbac.authorization.k8s.io/v1/namespaces/krateo-alerts/roles/admins-read'},   # another namespace
    {'path': '/api/v1/namespaces/krateo-alerts'},                                                 # cluster-scoped Namespace
    {'path': '/apis/templates.krateo.io/v1/namespaces/krateo-alerts/restactions/obs-alerts'},
    {'path': '/api/v1/configmaps/legacy'},                                                        # old shape: no /namespaces/
    {'path': '/apis/rbac.authorization.k8s.io/v1/clusterroles/shared'},
]
found_in = {'found': {'items': [{'metadata': {'name': 'alerts-page', 'namespace': 'krateo-system'},
                                 'status': {'managed': managed, 'workloadHealthy': True}}]},
            'extras': {'name': 'alerts-page', 'namespace': 'krateo-system'}}
found_all = jq(found_prog, found_in)
# One _meta row per composition rides beside the managed rows (the rollout reads the composition's trimmed status from it); the
# managed rows are what the rest of this test is about.
found_rows = [r for r in found_all if not r.get('_meta')]
check('found: exactly one _meta row, carrying the composition and its status', [(r['_cn'], r['_cns'], r['_st']['workloadHealthy'], 'managed' in r['_st']) for r in found_all if r.get('_meta')],
      [('alerts-page', 'krateo-system', True, True)])
# WHEN EACH STAGE FIRST HAPPENED rides on the _meta row, from the composition's own fields (core-provider); the newer two are absent on an older composition and stay empty.
timed_in = {'found': {'items': [{'metadata': {'name': 'a', 'namespace': 'ns', 'creationTimestamp': '2026-12-03T10:12:00Z'},
                                 'status': {'managed': [], 'firstInstalledTime': '2026-12-03T10:17:00Z', 'firstReadyTime': '2026-12-03T10:19:00Z'}}]},
            'extras': {'name': 'a', 'namespace': 'ns'}}
check('found: the stage times ride on the _meta row; one core-provider has not recorded is empty, never made up',
      [r['_st']['times'] for r in jq(found_prog, timed_in) if r.get('_meta')],
      [{'accepted': '2026-12-03T10:12:00Z', 'installing': '', 'installed': '2026-12-03T10:17:00Z', 'ready': '2026-12-03T10:19:00Z'}])
check('found: child namespaces come from the path, not the composition',
      [(r['_name'], r['_rns'], r['_grp']) for r in found_rows],
      [('admins-read', 'krateo-alerts', 'rbac.authorization.k8s.io'),
       ('krateo-alerts', '', 'core'),
       ('obs-alerts', 'krateo-alerts', 'templates.krateo.io'),
       ('legacy', 'krateo-system', 'core'),      # injected namespace = the composition's (#152 shape)
       ('shared', '', 'rbac.authorization.k8s.io')])

READY_FALSE = conds(('Ready', 'False', 'Unavailable'))
READY_TRUE = conds(('Ready', 'True', 'Available'))


def fetched(name, ns, c):
    return {'rname': name, 'rns': ns, 'rkind': '', 'conditions': c}


join_in = {
    'found': found_rows + [
        # A Role named like a cluster-scoped ClusterRole: only the ClusterRole is fetched below.
        {**found_rows[0], '_name': 'shared', '_getpath': '/apis/rbac.authorization.k8s.io/v1/namespaces/krateo-alerts/roles/shared'},
    ],
    'resources': [
        fetched('admins-read', 'krateo-alerts', READY_FALSE),
        fetched('krateo-alerts', '', []),
        fetched('obs-alerts', 'krateo-alerts', READY_TRUE),
        fetched('legacy', 'krateo-system', READY_TRUE),
        fetched('shared', '', READY_FALSE),
    ],
    'name': 'alerts-page', 'namespace': 'krateo-system',
}
# A joined Role/ClusterRole is healthy by existence whatever its conditions say (native group); an
# unjoined one is "pending", so a joined row is still told from an unjoined one.
WANT_JOIN = [
    # (name, row ns, state, navHref)
    ('admins-read', 'krateo-alerts', 'healthy', '/resources/krateo-alerts/rbac.authorization.k8s.io/v1/roles/admins-read'),
    ('krateo-alerts', '', 'healthy', '/resources/cluster/core/v1/namespaces/krateo-alerts'),
    ('obs-alerts', 'krateo-alerts', 'healthy', '/resources/krateo-alerts/templates.krateo.io/v1/restactions/obs-alerts'),
    ('legacy', 'krateo-system', 'healthy', '/resources/krateo-system/core/v1/configmaps/legacy'),
    ('shared', '', 'healthy', '/resources/cluster/rbac.authorization.k8s.io/v1/clusterroles/shared'),
    # Not fetched: the same-named ClusterRole must not stand in for it.
    ('shared', 'krateo-alerts', 'pending', '/resources/krateo-alerts/rbac.authorization.k8s.io/v1/roles/shared'),
]


def join_failures(program):
    rows = jq(program, join_in)['resources']
    got = [(r['name'], r['ns'], r['state'], r['navHref']) for r in rows]
    return [f'join row {i}: {g!r} != {w!r}' for i, (g, w) in enumerate(zip(got, WANT_JOIN)) if g != w] + \
           ([f'join: {len(got)} rows, want {len(WANT_JOIN)}'] if len(got) != len(WANT_JOIN) else [])


NEW_JOIN = 'select(.rname == $m._name and .rns == $m._rns)'
OLD_JOIN = 'select(.rname == $m._name and ((.rns == $m._cns) or (.rns == "")))'
check('the join is the name+child-namespace rule exactly once', prog.count(NEW_JOIN), 1)
# CONTROL: the old join, swapped into the same program, must fail these cases, or they do not test it.
old_prog = prog.replace(NEW_JOIN, OLD_JOIN).replace('ns: $m._rns,', 'ns: $m._cns,')
check('control: the old composition-namespace join fails the join cases', bool(join_failures(old_prog)), True)
failures.extend(join_failures(prog))

# ---------------------------------------------------------------------------------------------
# NO STATED HEALTH. The rows used to state each child's health for the page header's worst-child pill
# (frontend Listy itemTemplate.health); the pill is gone (frontend 1.8.182), and the Status panel says
# how many resources are ready, converging or unjudged. Nothing on the row may feed it any more.
check('the relations table states no health', 'health' in relations['spec']['widgetData'], False)
check('the rows carry no health', '$health' in expr or 'health:' in expr, False)

# ---------------------------------------------------------------------------------------------
# NOT THERE (visual audit CMP-2). A paused composition's two children had been deleted; the page read
# them "Pending" and the verdict "the rest still converging". A child is NotFound exactly when the
# resources stage's errors (resErr, a list) hold the apiserver's NotFound for it: snowplow records a
# definite NotFound as a 404 Status whose message is `<plural>[.<group>] "<name>" not found`, any
# other failure as text. Anything else unfetched stays Pending, as before.
def unfetched(kind, grp, name='c', getpath=None, res_err=None, apiresources=None, conds_=None):
    path = getpath or (f'/api/v1/namespaces/ns/{kind}/{name}' if grp == 'core' else f'/apis/{grp}/v1alpha1/namespaces/ns/{kind}/{name}')
    d = {'found': [{'_cn': 'comp', '_cns': 'ns', '_rns': 'ns', '_name': name, '_kind': kind, '_grp': grp,
                    '_ver': 'v1' if grp == 'core' else 'v1alpha1', '_getpath': path, '_wh': None, '_whMsg': '',
                    '_conds': conds_ or []}],
         'resources': [], 'name': 'comp', 'namespace': 'ns'}
    if res_err is not None:
        d['resErr'] = res_err
    if apiresources is not None:
        d['apiresources'] = apiresources
    return d


def one(d):
    out = jq(prog, d)
    r = out['resources'][0]
    return out, (r['kind'], r['state'], r['stateLabel'], r['healthPercent'])


NF = {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'reason': 'NotFound', 'code': 404}
out, got = one(unfetched('configmaps', 'core', 'acme-feedback-oas',
                         res_err=[dict(NF, message='configmaps "acme-feedback-oas" not found')]))
check('NotFound (a definite 404 Status): the row says so, no health', got, ('ConfigMap', 'notFound', 'NotFound', 0))
check('NotFound: counted apart, not pending, and the counts still partition',
      (out.get('notFoundCount'), out['pendingCount'], out['healthyCount'], out['total']), (1, 0, 0, 1))
_, got = one(unfetched('restdefinitions', 'ogen.krateo.io', 'acme-feedback-form',
                       res_err=['restdefinitions.ogen.krateo.io "acme-feedback-form" not found']))
check('NotFound as text (a client-go StatusError): the same', got[1:3], ('notFound', 'NotFound'))
_, got = one(unfetched('configmaps', 'core', 'c', res_err=[{'kind': 'Status', 'code': 500, 'reason': 'InternalError',
                                                         'message': 'configmaps "c" could not be read'}]))
check('failed some other way (not a 403 or a 404): still Pending', got[1:3], ('pending', 'Pending'))
_, got = one(unfetched('configmaps', 'core', 'c'))
check('no error recorded at all: still Pending', got[1:3], ('pending', 'Pending'))
_, got = one(unfetched('roles', 'rbac.authorization.k8s.io', 'shared',
                       res_err=['clusterroles.rbac.authorization.k8s.io "shared" not found']))
check('another kind\'s NotFound (clusterroles ends with roles) does not match', got[1:3], ('pending', 'Pending'))
_, got = one(unfetched('configmaps', 'core', 'c', res_err=[dict(NF, message='configmaps "c2" not found')]))
check('another name\'s NotFound does not match', got[1:3], ('pending', 'Pending'))

# THE KIND AS SERVED (visual audit REL-2): a child that was not fetched read "Restdefinition", made up
# from its plural; the served kind is RestDefinition, which discovery (the apiresources stage) names.
DISC = [[{'group': 'ogen.krateo.io', 'kind': 'RestDefinition', 'plural': 'restdefinitions'}]]
_, got = one(unfetched('restdefinitions', 'ogen.krateo.io', apiresources=DISC))
check('an unfetched child: the kind discovery serves', got[0], 'RestDefinition')
_, got = one(unfetched('restdefinitions', 'ogen.krateo.io'))
check('discovery unread: the plural as recorded, never a made-up kind', got[0], 'restdefinitions')
stage = next((st for st in named(docs, 'composition-resources')['spec']['api'] if st['name'] == 'apiresources'),
             {'dependsOn': {'iterator': '[]'}, 'filter': '[]'})
it = jq(stage['dependsOn']['iterator'], {'name': 'comp', 'namespace': 'ns', 'found': [
    {'_cn': 'comp', '_cns': 'ns', '_grp': 'ogen.krateo.io', '_ver': 'v1alpha1', '_gvpath': '/apis/ogen.krateo.io/v1alpha1'},
    {'_cn': 'comp', '_cns': 'ns', '_grp': 'ogen.krateo.io', '_ver': 'v1alpha1', '_gvpath': '/apis/ogen.krateo.io/v1alpha1'},
    {'_cn': 'comp', '_cns': 'ns', '_grp': 'core', '_ver': 'v1', '_gvpath': ''},
    {'_cn': 'other', '_cns': 'ns', '_grp': 'apps', '_ver': 'v1', '_gvpath': '/apis/apps/v1'}]})
check('discovery: one call per group/version of THIS composition\'s children, core left to the map',
      it, [{'g': 'ogen.krateo.io', 'v': 'v1alpha1', 'ns': '', 'pl': '', 'nm': ''}])
check('discovery: nothing to look up without the composition', jq(stage['dependsOn']['iterator'], {'name': 'comp', 'namespace': 'ns', 'found': []}), [])
check('discovery filter: plural -> kind, subresources dropped',
      jq(stage['filter'], {'apiresources': {'groupVersion': 'ogen.krateo.io/v1alpha1', 'resources': [
          {'name': 'restdefinitions', 'kind': 'RestDefinition'}, {'name': 'restdefinitions/status', 'kind': 'RestDefinition'}]}}),
      [{'group': 'ogen.krateo.io', 'kind': 'RestDefinition', 'plural': 'restdefinitions'}])

# A CLUSTER-SCOPED CHILD the static list does not name (visual audit CMP-7: internal-ca-bundle's
# trust-manager Bundle). core-provider records namespace "" for it and a path without /namespaces/;
# the composition's namespace used to be spliced in, so the GET 404'd and the row read Pending.
found_new = jq(found_prog, {'found': {'items': [{'metadata': {'name': 'ca', 'namespace': 'krateo-system'}, 'status': {'managed': [
    {'apiVersion': 'trust.cert-manager.io/v1alpha1', 'resource': 'bundles', 'name': 'krateo-internal-ca', 'namespace': '',
     'path': '/apis/trust.cert-manager.io/v1alpha1/bundles/krateo-internal-ca'},
    {'apiVersion': 'v1', 'resource': 'configmaps', 'name': 'cm', 'namespace': 'team-a', 'path': '/api/v1/configmaps/cm'}]}}]},
    'extras': {'name': 'ca', 'namespace': 'krateo-system'}})
check('found: a cluster-scoped child is fetched where core-provider recorded it; a namespaced one in its own namespace',
      [(r['_name'], r['_getpath'], r['_rns'], r.get('_gvpath')) for r in found_new if not r.get('_meta')],
      [('krateo-internal-ca', '/apis/trust.cert-manager.io/v1alpha1/bundles/krateo-internal-ca', '', '/apis/trust.cert-manager.io/v1alpha1'),
       ('cm', '/api/v1/namespaces/team-a/configmaps/cm', 'team-a', '')])

# THE COMPOSITION'S OWN STATE rides on the rows (its Ready and Synced), for the verdict.
PAUSED = [{'type': 'Ready', 'status': 'True', 'reason': 'ReconcilePaused', 'lastTransitionTime': '2026-11-04T10:10:00Z'},
          {'type': 'Synced', 'status': 'False', 'reason': 'ReconcilePaused', 'lastTransitionTime': '2026-11-04T10:10:05Z'}]
out, _ = one(unfetched('configmaps', 'core', conds_=PAUSED))
check('the composition: Paused, since its pause', out.get('composition'), {'state': 'paused', 'stateLabel': 'Paused',
      'pausedAt': '2026-11-04T10:10:00Z', 'pausedSince': '4 Nov 10:10 UTC', 'readySince': '', 'readyReason': 'ReconcilePaused', 'readyMessage': ''})
out, _ = one(unfetched('configmaps', 'core', conds_=[{'type': 'Ready', 'status': 'True', 'reason': 'Available', 'lastTransitionTime': '2026-12-03T11:00:00Z'},
                                                       {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]))
check('the composition: Ready says since when (the Ready condition\'s own time); a paused one does not', out.get('composition', {}).get('readySince'), '2026-12-03T11:00:00Z')
out, _ = one(unfetched('configmaps', 'core', conds_=[{'type': 'Ready', 'status': 'Unknown', 'reason': 'ZeroEvidence',
                                                       'message': 'Composition health is unknown: no child reports readiness'}]))
check('the composition: Unknown (ZeroEvidence), its message', (out.get('composition', {}).get('state'), out.get('composition', {}).get('readyMessage')),
      ('unknown', 'no child reports readiness'))
found_paused = jq(found_prog, {'found': {'items': [{'metadata': {'name': 'p', 'namespace': 'ns'}, 'status': {
    'conditions': PAUSED + [{'type': 'Healthy', 'status': 'True'}], 'managed': [{'path': '/api/v1/namespaces/ns/configmaps/x'}]}}]},
    'extras': {'name': 'p', 'namespace': 'ns'}})
check('found: the composition\'s Ready and Synced ride on its rows, nothing else', [c['type'] for c in [r for r in found_paused if not r.get('_meta')][0].get('_conds', [])], ['Ready', 'Synced'])

# ---------------------------------------------------------------------------------------------
# THE JOIN IS BY KIND TOO. Children of different kinds may share a name and a namespace (a StatefulSet and its
# Service, a ServiceAccount, a RoleBinding and a CronJob named alike): the fetched object is a row's only when its
# kind (and the group of its apiVersion) is the row's. Before, the first fetched object of that name took over the
# row's kind AND state: "StatefulSet redi-etcd" read "Service redi-etcd NotReady".
def child(name, kind, grp, ver='v1', ns='ns', comp='comp', capi='', ckind=''):
    path = (f'/api/{ver}/namespaces/{ns}/{kind}/{name}' if grp == 'core' else f'/apis/{grp}/{ver}/namespaces/{ns}/{kind}/{name}')
    return {'_cn': comp, '_cns': 'ns', '_capi': capi, '_ckind': ckind, '_rns': ns, '_name': name, '_kind': kind, '_grp': grp,
            '_ver': ver, '_getpath': path, '_wh': True, '_whMsg': '', '_conds': []}


def live(name, kind, api, ns='ns', **more):
    return {'rname': name, 'rns': ns, 'rkind': kind, 'rapi': api, 'conditions': [], 'phase': '', **more}


SAME_NAME = {
    'found': [child('etcd', 'statefulsets', 'apps'), child('etcd', 'services', 'core'), child('snap', 'serviceaccounts', 'core'),
              child('snap', 'rolebindings', 'rbac.authorization.k8s.io'), child('snap', 'cronjobs', 'batch'),
              child('snap', 'roles', 'rbac.authorization.k8s.io')],
    # The Service is fetched FIRST, and the StatefulSet (one ready of two) after it: the row of the StatefulSet used to take the Service.
    'resources': [live('etcd', 'Service', 'v1'),
                  live('etcd', 'StatefulSet', 'apps/v1', spec={}, counts={'replicas': 2, 'readyReplicas': 1}),
                  live('snap', 'Role', 'rbac.authorization.k8s.io/v1'), live('snap', 'ServiceAccount', 'v1'),
                  live('snap', 'CronJob', 'batch/v1'), live('snap', 'RoleBinding', 'rbac.authorization.k8s.io/v1')],
    'name': 'comp', 'namespace': 'ns',
}
WANT_SAME = {('etcd', 'StatefulSet'): 'converging', ('etcd', 'Service'): 'healthy', ('snap', 'ServiceAccount'): 'healthy',
             ('snap', 'RoleBinding'): 'healthy', ('snap', 'CronJob'): 'healthy', ('snap', 'Role'): 'healthy'}


def same_name_failures(program):
    rows = jq(program, SAME_NAME)['resources']
    got = {(r['name'], r['kind']): r['state'] for r in rows}
    return [f'same-named children: {got!r} != {WANT_SAME!r}'] if got != WANT_SAME or len(rows) != len(WANT_SAME) else []


_OBJ_START = '( ( [ $cands[] | select('
_OBJ_END = ') as $obj\n'
check('the join by kind is in the program once', prog.count(_OBJ_START), 1)
if prog.count(_OBJ_START) == 1:
    # CONTROL: the join by name and namespace alone (what main did), swapped into the same program, must fail these cases.
    _a = prog.index(_OBJ_START)
    _b = prog.index(_OBJ_END, _a) + len(_OBJ_END)
    name_ns_only = prog[:_a] + '( [ $cands[] ][0] ) as $obj\n' + prog[_b:]
    check('control: a join by name and namespace alone fails the same-named children case', bool(same_name_failures(name_ns_only)), True)
failures.extend(same_name_failures(prog))
# A fetched object with NO kind (informer-served, no TypeMeta) is a row's only when it is the only one of its name.
KINDLESS = {'found': [child('only', 'services', 'core'), child('dup', 'services', 'core'), child('dup', 'roles', 'rbac.authorization.k8s.io')],
            'resources': [{'rname': 'only', 'rns': 'ns', 'rkind': '', 'conditions': []},
                          {'rname': 'dup', 'rns': 'ns', 'rkind': '', 'conditions': []}, {'rname': 'dup', 'rns': 'ns', 'rkind': '', 'conditions': []}],
            'name': 'comp', 'namespace': 'ns'}
check('kind-less objects: the only one of its name is the row\'s, an ambiguous pair is not guessed (Pending)',
      [(r['name'], r['kind'], r['state']) for r in jq(prog, KINDLESS)['resources']],
      [('only', 'Service', 'healthy'), ('dup', 'Service', 'pending'), ('dup', 'Role', 'pending')])

# ---------------------------------------------------------------------------------------------
# TWO COMPOSITIONS OF ONE NAME AND NAMESPACE, in different composition kinds (a SelfserviceKrateo `redi` and the
# Vcluster `redi` it manages). The route carries no kind, so the page shows ONE: the outermost (not another's managed
# child), then the first by apiVersion and kind. The rows of the other must not merge into its counts.
OUTER, INNER = ('composition.krateo.io/v0-1-0', 'SelfserviceKrateo'), ('composition.krateo.io/v0-2-0', 'Vcluster')
outer_rows = [child('redi', 'vclusters', 'composition.krateo.io', 'v0-2-0', comp='redi', capi=OUTER[0], ckind=OUTER[1]),
              child('redi-cm', 'configmaps', 'core', comp='redi', capi=OUTER[0], ckind=OUTER[1])]
inner_rows = [child('redi', 'deployments', 'apps', comp='redi', capi=INNER[0], ckind=INNER[1]),
              child('redi-svc', 'services', 'core', comp='redi', capi=INNER[0], ckind=INNER[1])]
TWO = {'found': inner_rows + outer_rows,       # the inner one's rows arrive first
       'resources': [live('redi', 'Vcluster', 'composition.krateo.io/v0-2-0', conditions=[{'type': 'Ready', 'status': 'True', 'reason': 'Available'}]),
                     live('redi-cm', 'ConfigMap', 'v1'), live('redi', 'Deployment', 'apps/v1', counts={'replicas': 1, 'readyReplicas': 0}),
                     live('redi-svc', 'Service', 'v1')],
       'name': 'redi', 'namespace': 'ns'}


def two_failures(program):
    out = jq(program, TWO)
    got = sorted((r['kind'], r['name'], r['state']) for r in out['resources'])
    want = [('ConfigMap', 'redi-cm', 'healthy'), ('Vcluster', 'redi', 'healthy')]
    reversed_ = jq(program, {**TWO, 'found': outer_rows + inner_rows})
    return ([f'two compositions: {got!r} != {want!r}'] if got != want else []) + \
           ([f'two compositions: the answer depends on the order the rows arrive: {reversed_["total"]} != {out["total"]}'] if reversed_['total'] != out['total'] else []) + \
           ([f'two compositions: total {out["total"]}, want 2'] if out['total'] != 2 else [])


def _found_rows_text():
    """the expression portal.foundRows renders for a page that does not focus by name: the list read and the by-name read, each composition once"""
    src = open(os.path.join(REPO, 'helm', 'portal', 'templates', '_composition-resources.tpl'), encoding='utf-8').read()
    m = _re.search(r'define "portal\.foundRows" -\}\}\n\{\{- if not \.focusRoot -\}\}\n(.*?)\n\{\{- else -\}\}', src, _re.S)
    return m.group(1)
FOUND_ROWS = _found_rows_text()
TWO_SEL = 'mineOf(' + FOUND_ROWS + '; $n; $ns; (.apiVersion // ""); hintKind) ) as $managed'
check('the composition choice is in the final filter once', prog.count(TWO_SEL), 1)
# CONTROL: the selection by name and namespace alone (what main did) merges both compositions' rows.
by_name = prog.replace(TWO_SEL, '[ ' + FOUND_ROWS + '[]? | select(._cn == $n and ._cns == $ns) ] ) as $managed')
check('control: a selection by name and namespace alone fails the two-compositions case', bool(two_failures(by_name)), True)
failures.extend(two_failures(prog))
stage_resources = next(st for st in named(docs, 'composition-resources')['spec']['api'] if st['name'] == 'resources')
check('found: every row names the composition it belongs to (apiVersion and kind)',
      [(r.get('_capi'), r.get('_ckind')) for r in jq(found_prog, {'found': {'items': [{'apiVersion': 'composition.krateo.io/v0-2-0', 'kind': 'Vcluster',
          'metadata': {'name': 'redi', 'namespace': 'ns'}, 'status': {'managed': [{'path': '/api/v1/namespaces/ns/configmaps/x'}]}}]},
          'extras': {'name': 'redi', 'namespace': 'ns'}})], [('composition.krateo.io/v0-2-0', 'Vcluster')] * 2)  # its managed row, and its _meta row
# The stages that fetch read the same choice: only the picked composition's children are fetched.
fetch_in = {'name': 'redi', 'namespace': 'ns', 'found': inner_rows + outer_rows}
check('resources: only the chosen composition\'s children are fetched',
      sorted(t['nm'] for t in jq(stage_resources['dependsOn']['iterator'], fetch_in)), ['redi', 'redi-cm'])
for st in named(docs, 'composition-resources')['spec']['api']:
    if st['name'] == 'apiresources':
        check('apiresources: only the chosen composition\'s group/versions are looked up',
              sorted({t['g'] for t in jq(st['dependsOn']['iterator'],
                  {'name': 'redi', 'namespace': 'ns', 'found': [{**r, '_gvpath': '/apis/' + r['_grp'] + '/' + r['_ver'] if r['_grp'] != 'core' else ''} for r in inner_rows + outer_rows]})}),
              ['composition.krateo.io'])

# ---------------------------------------------------------------------------------------------
# A CHILD THE CALLER MAY NOT READ (a 403). It read "Pending", so it counted as converging ("24 of 32", "8 converging"
# over a cluster whose every object was healthy). The apiserver's own 403 for it is among the resources stage's errors
# (resErr): a Status with code 403 whose message names the object, `<plural>[.<group>] "<name>" is forbidden: User ...`.
# It is "unread" (this page's word for a child that was declared and not read: a Secret), outside the checked counts and
# counted in unreadCount, with no link onward.
FORBID = ('deployments.apps "redi" is forbidden: User "u" cannot get resource "deployments" in API group "apps" in the namespace "ns"')
F403 = {'kind': 'Status', 'apiVersion': 'v1', 'status': 'Failure', 'reason': 'Forbidden', 'code': 403, 'message': FORBID}
forb_in = {'found': [child('redi', 'deployments', 'apps'), child('ok-cm', 'configmaps', 'core'), child('gone', 'configmaps', 'core'),
                     child('redi', 'configmaps', 'core')],
           'resources': [live('ok-cm', 'ConfigMap', 'v1')],
           'resErr': [F403, dict(NF, message='configmaps "gone" not found')],
           'name': 'comp', 'namespace': 'ns'}


def forbidden_failures(program):
    out = jq(program, forb_in)
    rows = {(r['kind'], r['name']): r for r in out['resources']}
    dep = rows.get(('Deployment', 'redi'), rows.get(('deployments', 'redi'), {}))
    got = (dep.get('state'), dep.get('stateLabel'), dep.get('labelKey'), dep.get('navHref'), dep.get('healthPercent'))
    f = [] if got == ('unread', 'Not readable', 'app.compositions.resources.state-unread', '', 0) else [f'a 403 child: {got!r}']
    counts = (out['total'], out['healthyCount'], out['unreadCount'], out['pendingCount'], out['notFoundCount'], out['convergingCount'])
    if counts != (3, 1, 1, 1, 1, 0) or out['converged']:
        f.append(f'a 403 child: total/healthy/unread/pending/notFound/converging/converged {counts!r}, converged {out["converged"]!r}')
    # Another object's 403 (the same name, another plural) is not this one's.
    other = rows.get(('ConfigMap', 'redi'), {})
    if other.get('state') != 'pending':
        f.append(f'a 403 for deployments.apps "redi" must not mark the ConfigMap redi: {other.get("state")!r}')
    return f


FORB_ARM = 'elif $forbidden then {s: "unread", l: "Not readable"}\n'
check('the 403 arm is in the state chain once', prog.count(FORB_ARM), 1)
# CONTROL: without the arm (main) a 403 child reads Pending, which counts as converging: the case must fail there.
check('control: without the 403 arm the case fails (the child reads Pending)', bool(forbidden_failures(prog.replace(FORB_ARM, ''))), True)
failures.extend(forbidden_failures(prog))
# The state is decided by the Status's code/reason, never by message text: a reason-only Forbidden Status counts; a plain
# string that merely says "forbidden" (an unparseable upstream reply) is a generic error, so the child stays Pending.
for _lbl, _e, _want in (('a Status with reason Forbidden and no code', {'kind': 'Status', 'reason': 'Forbidden', 'message': FORBID}, 'unread'),
                        ('a plain-string error that says forbidden', FORBID, 'pending'),
                        ('a 500 Status whose message says forbidden', {'kind': 'Status', 'code': 500, 'reason': 'InternalError', 'message': FORBID}, 'pending')):
    _o = jq(prog, {**forb_in, 'resErr': [_e]})
    _r = [r for r in _o['resources'] if r['name'] == 'redi' and r['kind'] in ('Deployment', 'deployments')][0]
    check(f'403 by code/reason only: {_lbl}', _r['state'], _want)
# "Healthy" is this chart's word too (a Healthy tag read English in Italian): the keyed states are exactly healthy and unread.
check('a row carries a catalog key only where the label is this chart\'s own word (healthy, unread)',
      sorted({r['state'] for r in jq(prog, forb_in)['resources'] if 'labelKey' in r}), ['healthy', 'unread'])
check('the relations table opens a row by the RA row\'s own navHref', relations['spec']['widgetData']['rowNavigateTo'], '{route}')
check('and carries the label and, where the word is this chart\'s own, its labelKey', '.stateLabel' in expr and '.labelKey' in expr and '.navHref' in expr, True)

# --floor: the relations widget must validate against the frontend-crds compositions-page declares as
# its floor. The `health` field exists from frontend 1.8.46; a portal that emits it before that CRD is
# live has its widget refused by snowplow (400), so this keeps the order: frontend line first, then portal.
if '--floor' in sys.argv[1:]:
    import importlib.util as _ilu
    def _load(name, file):
        spec = _ilu.spec_from_file_location(name, os.path.join(HERE, file))
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    _pinned = _load('pinned', 'lint-pinned-crds.py')
    _version, _crds = _pinned.floor_crds('compositions-page')
    _tbi = _load('gates', 'test-ra-input-gates.py').tbi
    _tbi.RESOLVED.append(('authored table-composition-detail-relations', relations))
    failures.extend(f'frontend-crds {_version} (compositions-page floor): {p}' for p in _tbi.validate_resolved(_crds))
    print(f'relations widget checked against frontend-crds {_version}, the floor compositions-page declares')

# The two upstream steps carry what the arm reads: the child's deletionTimestamp, the composition's own.
check('resources step: deletionTimestamp passed through',
      [_p.get('deletionTimestamp') for _p in jq([_st for _st in named(docs, 'composition-resources')['spec']['api'] if _st['name'] == 'resources'][0]['filter'], {'resources': {'metadata': {'name': 'd', 'deletionTimestamp': 'T'}}})],
      ['T'])
_found_del = {'found': {'items': [{'metadata': {'name': 'p', 'namespace': 'ns', 'deletionTimestamp': 'T'},
                                   'status': {'managed': [{'path': '/api/v1/namespaces/ns/configmaps/c'}]}},
                                  {'metadata': {'name': 'q', 'namespace': 'ns'},
                                   'status': {'managed': [{'path': '/api/v1/namespaces/ns/configmaps/c'}]}}]}}
check('found step: the composition being deleted is carried as _cdel',
      [r.get('_cdel') for n in ('p', 'q') for r in [x for x in jq(next(st for st in named(docs, 'composition-resources')['spec']['api'] if st['name'] == 'found')['filter'], {**_found_del, 'extras': {'name': n, 'namespace': 'ns'}}) if not x.get('_meta')]],
      [True, False])

# ---------------------------------------------------------------------------------------------
# THE ROLLOUT (portal.compositionRollout, portal.compositionFailure), resource-aware: this RA's final filter folds its own
# counts into the shared projection, and the first workload still short of its replicas is its `lagging`.
def meta(**status):
    return {'_meta': True, '_cn': 'comp', '_cns': 'ns', '_capi': '', '_ckind': '', '_st': status}


def web(name, ready, desired, kind='deployments'):
    return {**child(name, kind, 'apps'), '_conds': []}, live(name, KIND_OF[kind], 'apps/v1', counts={'replicas': desired, 'readyReplicas': ready})


(_d_found, _d_live), (_s_found, _s_live) = web('web', 0, 2), web('db', 1, 1, 'statefulsets')
_creating = conds(('Ready', 'False', 'Creating'))
_roll = jq(prog, {'found': [meta(conditions=_creating, managed=[{'path': 'x'}]), _d_found, _s_found], 'resources': [_d_live, _s_live], 'name': 'comp', 'namespace': 'ns'})
check('rollout: converging 1 of 2 from the resources this RA checked', (_roll['rollout']['phase'], _roll['rollout']['resources'], _roll['rollout']['percent']), ('converging', {'ready': 1, 'total': 2}, 50))
check('rollout: lagging is the first workload short of its replicas', _roll['rollout']['lagging'], {'kind': 'Deployment', 'name': 'web', 'ready': 0, 'desired': 2})
check('rollout: a row carries its workload counts only for a workload', sorted((r['name'], r['workload']) for r in _roll['resources'] if r['workload'] is not None),
      [('db', {'ready': 1, 'desired': 1}), ('web', {'ready': 0, 'desired': 2})])
_roll = jq(prog, {'found': [meta(conditions=_creating, managed=[{'path': 'x'}]), _d_found], 'resources': [{**_d_live, 'counts': {'replicas': 2, 'readyReplicas': 2}}], 'name': 'comp', 'namespace': 'ns'})
check('rollout: no workload short, no lagging', _roll['rollout']['lagging'], None)
# A composition with NO managed entries yet (just created, or managed=[]) has no rows, and is still read from its _meta row.
for label, st, want in [('no status.managed key (installing)', {'conditions': conds(('Ready', 'False', 'HelmOperationInProgress'))}, ('installing', None)),
                        ('managed=[] (installed, nothing to count)', {'conditions': _creating, 'managed': []}, ('converging', None)),
                        ('accepted, not installing', {'conditions': _creating}, ('accepted', None))]:
    _roll = jq(prog, {'found': [meta(**st)], 'resources': [], 'name': 'comp', 'namespace': 'ns'})
    check(f'rollout: {label}', (_roll['rollout']['phase'], _roll['rollout']['resources']), want)
_roll = jq(prog, {'found': [meta(conditions=conds(('Ready', 'False', 'Unavailable')), managed=[])], 'resources': [], 'name': 'comp', 'namespace': 'ns'})
check('rollout: a failed reason carries the reason table sentence in failure', (_roll['failure']['reason'], bool(_roll['failure']['sentence'])), ('Unavailable', True))
check('rollout: no composition read, none made up', jq(prog, {'found': [], 'resources': [], 'name': 'comp', 'namespace': 'ns'})['rollout'], None)
# WHY THERE IS NO ROLLOUT: the composition's own read failed. errorKey (foundErr) is a LIST of strings and Status objects; only the class comes out.
_none = {'found': [], 'resources': [], 'name': 'comp', 'namespace': 'ns'}
_rf = lambda **k: jq(prog, {**_none, **k})['readFailed']  # noqa: E731
check('readFailed: the found step keeps its errors under foundErr', [st.get('errorKey') for st in named(docs, 'composition-resources')['spec']['api'] if st['name'] == 'found'], ['foundErr'])
check('readFailed: a refusal is denied (a Status with code 403, its reason, or a bare string); any other failure is failed; no error is null',
      [_rf(foundErr=[{'kind': 'Status', 'code': 403, 'message': 'x'}]), _rf(foundErr=[{'reason': 'Forbidden'}]), _rf(foundErr=['forbidden: user cannot get']),
       _rf(foundErr=[{'kind': 'Status', 'code': 500}]), _rf(foundErr=['dial tcp: connection refused']), _rf(foundErr=[{'code': 404}, {'code': 403}]), _rf(), _rf(foundErr=[]), _rf(foundErr=None)],
      ['denied', 'denied', 'denied', 'failed', 'failed', 'denied', None, None, None])
check('readFailed: the composition WAS read: an error of another kind does not make the read a failure; the backend words are never in the output',
      (jq(prog, {'found': [meta(conditions=READY_TRUE, managed=[])], 'resources': [], 'name': 'comp', 'namespace': 'ns', 'foundErr': [{'code': 403}]})['readFailed'],
       'connection refused' in json.dumps(jq(prog, {**_none, 'foundErr': ['dial tcp: connection refused']}))), (None, False))
# The classification moved to the shared define (_composition-resources.tpl); the comment travels with it.
with open(os.path.join(CHART, 'templates', '_composition-resources.tpl'), encoding='utf-8') as fh:
    check('the deletion arm names core-provider#678 as the disagreement', 'core-provider#678' in fh.read(), True)

# WHICH RESOURCES HAVE NO HEALTH SIGNAL: the count, the address "Which one?" leads to, and the per-row flag
def _signal_case(n, ready=False, **extra):
    c = conds(('Ready', 'True', 'Available'), ('Synced', 'True', 'ReconcileSuccess')) if ready else conds(('Available', 'True', ''),)
    base = payload(c, getpath=KRATEO_PATH, kind=KRATEO_KIND, grp=KRATEO_GRP)
    found, resources = [base['found'][0]], [base['resources'][0]]
    for k in range(1, n):
        found.append(dict(base['found'][0], _name=f'c{k}', _getpath=KRATEO_PATH.replace('/c', f'/c{k}')))
        resources.append(dict(base['resources'][0], rname=f'c{k}'))
    return jq(prog, {'found': [meta(conditions=READY_TRUE, managed=[{'path': 'x'}])] + found, 'resources': resources, 'name': 'comp', 'namespace': 'ns', **extra})


_one, _sig, _many = _signal_case(1), _signal_case(1, ready=True), _signal_case(2)
check('no health signal: exactly one is counted, and Which one? leads straight to its page', (_one['noSignal']['count'], _one['noSignal']['href'].startswith('/resources/')), (1, True))
check('CONTROL: a resource that reports its health is not counted', _sig['noSignal']['count'], 0)
check('no health signal: the kinds of those resources are listed once each, none when every resource reports', (_one['noSignal']['kinds'], _many['noSignal']['kinds'] == sorted(set(_many['noSignal']['kinds'])), _sig['noSignal']['kinds']), (_one['noSignal']['kinds'], True, []))
check('no health signal: one resource gives one kind, and it is a non-empty name', (len(_one['noSignal']['kinds']), all(k for k in _one['noSignal']['kinds'])), (1, True))
check('several without a signal: the address is the composition page narrowed to them, and the unnarrowed address is the same without it',
      (_many['noSignal']['count'], _many['noSignal']['href'].startswith('/compositions/ns/comp?'), _many['noSignal']['href'].endswith('&show=no-signal'), _many['noSignal']['allHref'] + '&show=no-signal' == _many['noSignal']['href']), (2, True, True, True))
check('the query does not read ?show= (every widget on it would have to declare it): the rows carry the flag instead, and a ?show= given changes nothing',
      (_signal_case(1, show='no-signal') == _signal_case(1), 'show' in _one, [r.get('unjudged') for r in _one['resources']]), (True, False, [True]))
check('CONTROL: a resource that reports its health is not flagged', [r.get('unjudged') for r in _sig['resources']], [False])

for f in failures:
    print(f'FAIL  {f}')
print(f'{"FAILED" if failures else "ok"}: composition resources, {len(ALL)} condition shapes,'
      f' {len(WANT_JOIN)} join cases ({len(failures)} failure(s))')
raise SystemExit(1 if failures else 0)
