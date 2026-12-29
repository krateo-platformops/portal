#!/usr/bin/env python3
"""
lint-caller-cluster-reads — nothing `devs` reaches may require one of the two ClusterRoles #261
deleted, and no chart template may bind the `devs` group cluster-wide.

WHAT THIS GUARDS (#261). `devs` carries no ClusterRole and no ClusterRoleBinding. That is a
property of the CHART, not of the cluster: the moment a RESTAction step dials a cluster-scoped
path as the caller, every persona that loads the page hosting it needs a cluster-wide grant, and
the only way to give one is the thing we just deleted. The two ClusterRoles this chart used to
ship existed for exactly that reason and for no other.

WHICH STEPS NEED ONE. snowplow resolves a step's endpoint per `resolveStageEndpoint`
(resolvers/restactions/api/resolve.go:386): "UAF stages use the snowplow-SA endpoint (cluster-wide
read); non-UAF stages go through the per-user clientconfig (or the named EndpointRef)." So:

  userAccessFilter  -> snowplow's SA dials, the UAF narrows per item   -> caller needs NO grant
  endpointRef       -> that endpoint's own credential                  -> caller needs NO grant
  neither           -> the CALLER's own <user>-clientconfig            -> caller needs the grant

and a path with no `/namespaces/<ns>/` segment is a cluster-scoped request, which RBAC can only
satisfy from a ClusterRole. `resourceNames` does not narrow a `list`, so there is no smaller
version of such a grant for the LIST cases — it is all or nothing.

THE FIX IS USUALLY TO CHANGE THE QUESTION, not to add the grant. Four steps listed CRDs to learn
which composition kinds exist; CompositionDefinitions carry the same GVR in `.status`, are
namespaced, and can be read cluster-scope under a UAF — which is how compositions-list always did
it. `projects` asked "may I list namespaces", which no Role can answer, and now asks where the
caller may list compositions.

SCOPE, DELIBERATELY NARROW. This checks the two resources whose ClusterRoles were deleted —
`namespaces` and `customresourcedefinitions` — and nothing else. The chart has ~35 caller-dialled
cluster-scoped steps in total (rolebindings, users, SubjectAccessReviews, `/apis`, cluster-scope
composition LISTs). Those are NOT regressions of #261: `devs` never held a grant for any of them,
so they already degraded through `continueOnError` long before this change, and widening the lint
to cover them would encode ~28 "this is an admin page" claims nobody has verified. They are worth
their own pass; this gate exists to stop the two that were fixed from coming back, and to stop a
new cluster-wide grant being attached to `devs` to paper over a question that should change
instead.

Usage: lint-caller-cluster-reads.py. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS = 'krateo-system'
# enableIncidentResponse renders the one cluster binding this chart is allowed to make for a
# persona (#340 gates it; see ALLOWED_CLUSTER_BINDINGS). Without it this gate would pass
# because the binding is switched off, not because it is acceptable.
# observability-page: obs-reconciliation's composition lists are cluster-scope reads (under a
# userAccessFilter); reconcileTracing adds its ClickHouse stage, so the chart is checked with the flag
# on, every stage rendered.
EXTRA_VALUES = {'portal': ['observability.snowplowSli=true', 'enableIncidentResponse=true'],
                'observability-page': ['observability.reconcileTracing=true']}

# Every first-class chart in helm/. The page-set charts split out of portal (#261) carry page
# RESTActions of their own, so they are checked on the same terms — a cluster-scoped caller dial is
# no more acceptable for living in its own chart.
# DISCOVERED, not listed. The page-per-namespace split (#261) added eleven charts in three
# batches and a hardcoded list went stale each time — twice silently, once as a confusing failure.
# Every chart under helm/ is checked except builder-publish, which is a BLUEPRINT chart that CDC
# renders with a composition's own values and whose closed schema rejects the values used here.
CHARTS = tuple(sorted(os.path.basename(os.path.dirname(p))
                      for p in glob.glob(os.path.join(REPO, 'helm', '*', 'Chart.yaml'))
                      if os.path.basename(os.path.dirname(p)) != 'builder-publish'))

# (RESTAction, step) -> why a caller-dialled cluster-scoped read is acceptable here.
# Only ever an ADMIN-ONLY page: `admins` is bound to cluster-admin, so the grant already exists and
# is not a tenant persona's. A dev-reachable page must never appear in this list — change the
# question instead.
ALLOWED = {
    ('alert-formdef', 'crd'): 'Alerts is an admin page; the Alert CRD by name feeds the create form schema',
    ('alert-editdef', 'crd'): 'Alerts is an admin page (edit form, same CRD)',
    ('agent-formdef', 'crd'): 'Agents is an admin page; the kagent Agent CRD by name feeds the create form',
    ('agents-kinds', 'agentCrd'): 'Agents is an admin page; the kagent Agent CRD by name says whether the kind is installed, and the read has to be the caller\'s own on purpose, exactly like the create form\'s (agent-formdef): a caller who may not read it gets the form\'s own answer, never a platform-wide one',
    ('agents-kinds', 'policyCrd'): 'Agents is an admin page; the AgentgatewayPolicy CRD by name says whether the kind is installed, a caller\'s own read on purpose, as agents-policy-formdef',
    ('agents-policy-formdef', 'crd'): 'Agents policies is an admin page; the AgentgatewayPolicy CRD by name',
    ('controller-configure-formdef', 'crd'): 'Controller Builder is an admin page; the RestDefinition CRD by name',
    ('marketplace-detail', 'crds'): 'Marketplace entry page is an admin page (readerGroups: admins); the prerequisite check reads each CRD a chart declares in krateo.io/requires-crd BY NAME, as the caller, and a CRD it cannot read reads as not found here',
    ('blueprint-install-formdef', 'crds'): 'Marketplace install is an admin page; the prerequisite check reads each CRD a chart declares in krateo.io/requires-crd BY NAME, as the caller; one it cannot read reads as not found here',
    ('blueprint-onboard-state', 'crds'): 'Onboarding is an admin page; the requirement check reads each CRD a chart declares in krateo.io/requires-crd BY NAME, as the caller; an approver who may not read CRDs sees "could not be checked" and the approval is unchanged (test-onboard-prereq, the 403 cases)',
    ('blueprint-onboard-render', 'crds'): 'Same read as blueprint-onboard-state (the render variant adds only the three render-service POSTs); a CRD the caller cannot read says "could not be checked", never "not found here" (test-onboard-prereq)',
    ('blueprint-install-formdef', 'crd'): 'Marketplace install is an admin page; the CompositionDefinition CRD by name',
    ('blueprint-palette', 'crds'): 'Blueprint Builder is an admin page; the palette is a LIST of every non-krateo '
                                   'CRD, which has no namespaced equivalent — there is no CR that enumerates '
                                   'third-party kinds',
    ('blueprint-expose-state', 'tenantNamespaces'): 'Step 5 of onboarding (Expose to tenants, /blueprints/onboard?step=expose) is an admin page, admin-only by RBAC: it lives in its own namespace (blueprint-onboarding-page `namespace`) whose only reader is the admins group. The tenants are the namespaces labelled krateo.io/tenant=true: a LIST with no namespaced equivalent; it gives the tenant count of the Stage 3 confirm and the tenants that are gone',
    ('blueprint-expose-options', 'tenantNamespaces'): 'Step 5 of onboarding is an admin page, admin-only by RBAC (see blueprint-expose-state): the tenants a Stage 2 list can hold, namespaces labelled krateo.io/tenant=true that hold a SelfserviceKrateo',
    ('blueprint-detail', 'defCrds'): 'creating an operator waits for its definitions: the page reads each CustomResourceDefinition the operator declares in krateo.io/requires-crd BY NAME, as the caller, and keeps only its name and Established condition. It is NOT required: a caller who cannot read CRDs gets the state "unchecked" (definitionsLock, lockReadFailed), which locks nothing, so the create button behaves as before for them; only a caller who can read them gets the lock. A userAccessFilter would narrow by the same right and give an ordinary caller the same answer; reading it with a service credential would be a new right and is not done here',
    ('blueprint-formdef', 'defCrds'): 'creating an operator waits for its definitions: the page reads each CustomResourceDefinition the operator declares in krateo.io/requires-crd BY NAME, as the caller, and keeps only its name and Established condition. It is NOT required: a caller who cannot read CRDs gets the state "unchecked" (definitionsLock, lockReadFailed), which locks nothing, so the create button behaves as before for them; only a caller who can read them gets the lock. A userAccessFilter would narrow by the same right and give an ordinary caller the same answer; reading it with a service credential would be a new right and is not done here',
    ('access-fresh-read', 'crd'): 'read with the caller\'s own rights, by name; the form is offered only to people who may write what it creates (get on the CRDs is in the read role of the administrators, no right is added). It is NOT required: a caller who cannot read CRDs gets the composition through the version the page carried and the one its label names; if that read is refused too, it is said and nothing is written',
    ('composition-fresh-read', 'crd'): 'same read as access-fresh-read for the share drawer of a composition: the caller\'s own rights, by name; the drawer is offered only to people who may write what it creates (greyed with its reason otherwise). NOT required, as for access-fresh-read',
    ('blueprint-formdef', 'crd'): 'DEV-REACHABLE (/blueprints/{namespace}/{name}/new) but no longer REQUIRED: '
                                  'continueOnError, and the not-ready gate accepts the namespaced jsonschema '
                                  'ConfigMap on its own, so a caller who cannot read CRDs still gets the real '
                                  'form. Verified: the no-CRD path yields one value with stringSchema populated '
                                  'and no "still being registered"',
}


# Portal personas. None may hold a ClusterRole for a portal read — the questions the portal asks
# are namespaced now, and `resourceNames` cannot narrow a `list`, so a cluster grant here is always
# all-or-nothing over every tenant's data.
PERSONA_GROUPS = {'devs', 'sre'}

# Cluster bindings this chart MAY make for a persona, because they are not portal reads.
ALLOWED_CLUSTER_BINDINGS = {
    'sre-incident-responder': 'binds krateo-incident-responder, a ClusterRole this chart does not '
                              'render — it ships with the incident-controller and is the SRE\'s '
                              'actual work permission, not a page or widget read. Gated on '
                              'enableIncidentResponse (#340), which is why this gate renders the '
                              'chart with that flag set.',
}


def render(chart):
    d = tempfile.mkdtemp()
    dst = os.path.join(d, 'c')
    shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
    cy = open(os.path.join(dst, 'Chart.yaml')).read().replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0')
    open(os.path.join(dst, 'Chart.yaml'), 'w').write(cy)
    cmd = ['helm', 'template', 'x', dst, '--namespace', NS]
    for v in EXTRA_VALUES.get(chart, []):
        cmd += ['--set', v]
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode:
        raise SystemExit(f'helm template {chart} failed:\n{out.stderr[-2000:]}')
    return [d for d in yaml.safe_load_all(out.stdout) if d]


def cluster_scoped(path):
    """True when the request names no namespace, so RBAC can only satisfy it cluster-wide."""
    p = (path or '').split('?')[0]
    if not p.startswith('/'):          # a ${ … } expression: judge the literal segments it concatenates
        p = ''.join(re.findall(r'"([^"]*)"', path or ''))
    if not p.startswith('/'):
        return False
    return '/namespaces/' not in p


def main():
    findings, checked, allowed_hit = [], 0, set()
    for chart in CHARTS:
        for doc in render(chart):
            if doc.get('kind') == 'RESTAction':
                ra = doc['metadata']['name']
                for st in (doc.get('spec') or {}).get('api') or []:
                    if st.get('userAccessFilter') or st.get('endpointRef'):
                        continue
                    if not cluster_scoped(st.get('path')):
                        continue
                    if not re.search(r'/(namespaces|customresourcedefinitions)(/|$|\?)',
                                     (st.get('path') or '').split('?')[0] + '/'):
                        continue   # see SCOPE in the docstring
                    checked += 1
                    key = (ra, st.get('name'))
                    if key in ALLOWED:
                        allowed_hit.add(key)
                        continue
                    findings.append(f'{ra}/{st.get("name")}: caller-dialled cluster-scoped read of '
                                    f'{st.get("path")} — needs a ClusterRole on every persona that '
                                    f'loads this page. Give it a userAccessFilter, read a namespaced '
                                    f'equivalent, or add it to ALLOWED with the admin-only page it '
                                    f'belongs to.')
            # The requirement itself, structurally.
            if doc.get('kind') in ('ClusterRole', 'ClusterRoleBinding'):
                subjects = [s.get('name') for s in (doc.get('subjects') or [])]
                hit = PERSONA_GROUPS & set(subjects)
                if hit and doc['metadata']['name'] not in ALLOWED_CLUSTER_BINDINGS:
                    findings.append(f'{doc["kind"]}/{doc["metadata"]["name"]} binds {sorted(hit)} '
                                    f'cluster-wide. A persona carries no cluster-scoped RBAC (#261); '
                                    f'use a Role in a namespace, or list it in '
                                    f'ALLOWED_CLUSTER_BINDINGS with why it is not a portal read.')

    for key in sorted(set(ALLOWED) - allowed_hit):
        findings.append(f'{key[0]}/{key[1]} is in ALLOWED but no longer exists — drop the entry.')

    for f in findings:
        print(f'  {f}')
    print(f'\nlint-caller-cluster-reads: {checked} caller-dialled cluster-scoped step(s), '
          f'{len(allowed_hit)} allowed, {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
