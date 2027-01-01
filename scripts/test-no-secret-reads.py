#!/usr/bin/env python3
"""
test-no-secret-reads — the RESTActions whose paths come from DATA never GET a Secret, and their
pages say so instead of guessing.

WHAT IT GUARDS. lint-ra-secrets.py proves every data-driven step's iterator applies
portal.fetchableDefs; this resolves them and checks what that means on the page:
  1. composition-resources: a composition managing a Secret (19 on the demo cluster) requests every
     managed object EXCEPT the Secret; the Secret is still a row, state "unread", with no link,
     outside the convergence count, and the rail says how many were not read.
  2. resource-detail on /resources/<ns>/core/v1/secrets/<name>: discovery is read, the object is
     not, and the header says the portal does not read Secrets — not "Not found".
  3. fetchablePath itself: non-core groups pass, core passes only for discovery, namespaces and
     the allowlisted kinds.
  Every resolved widget is validated against its CRD with --crds.

Usage: test-no-secret-reads.py [--crds DIR]. Exit code = failed checks.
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


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi', 'test-builder-install.py')
gates = _load('gates', 'test-ra-input-gates.py')
expect = tbi.expect
CHART = None

CM = '/api/v1/namespaces/team-a/configmaps/c1-values'
SECRET = '/api/v1/namespaces/team-a/secrets/c1-credentials'
REPO = '/apis/github.krateo.io/v1alpha1/namespaces/team-a/repoes/c1-repo'
COMP = copy.deepcopy(gates.COMP)
COMP['status'] = {'managed': [{'apiVersion': 'v1', 'resource': 'configmaps', 'name': 'c1-values', 'path': CM},
                              {'apiVersion': 'v1', 'resource': 'secrets', 'name': 'c1-credentials', 'path': SECRET},
                              {'apiVersion': 'github.krateo.io/v1alpha1', 'resource': 'repoes', 'name': 'c1-repo', 'path': REPO}],
                  'conditions': []}


def check_composition_resources_skip_the_secret():
    f = []
    ra = CHART.get('RESTAction', 'composition-resources')
    responses = {'crds': {'items': [gates.CD]},
                 'found': {'/apis/composition.krateo.io/v0-1-0/keystonedemoes': {'items': [COMP]}},
                 'resources': {CM: {'kind': 'ConfigMap', 'metadata': {'name': 'c1-values', 'namespace': 'team-a'}},
                               REPO: {'kind': 'Repo', 'metadata': {'name': 'c1-repo', 'namespace': 'team-a'},
                                      'status': {'conditions': [{'type': 'Ready', 'status': 'True'}]}},
                               SECRET: {'kind': 'Secret', 'metadata': {'name': 'c1-credentials'}, 'data': {'token': 'eA=='}}}}
    requests, _, out = gates.resolve(ra, {'namespace': 'team-a', 'name': 'c1'}, responses)
    expect(f, 'requested', sorted(p for s, p, _ in requests if s == 'resources'), sorted([CM, REPO]))
    rows = {r['name']: r for r in out['resources']}
    expect(f, 'the Secret is a row, unread, unlinked', {k: rows['c1-credentials'][k] for k in ('kind', 'state', 'navHref')},
           {'kind': 'Secret', 'state': 'unread', 'navHref': ''})
    expect(f, 'the others are read', [rows['c1-values']['state'], rows['c1-repo']['state']], ['healthy', 'healthy'])
    expect(f, 'counts', {k: out[k] for k in ('total', 'healthyCount', 'unreadCount', 'convergencePercent', 'converged')},
           {'total': 2, 'healthyCount': 2, 'unreadCount': 1, 'convergencePercent': 100, 'converged': True})
    rel = tbi.resolved_widget(CHART, 'Table', 'table-composition-detail-relations', out, {}, 'relations (a Secret managed)')
    secret_row = [r for r in rel['spec']['widgetData']['dataSource'] if any(c['valueKey'] == 'name' and c['stringValue'] == 'c1-credentials' for c in r)]
    state_cell = {c['valueKey']: c for c in secret_row[0]}['state'] if secret_row else {}
    expect(f, 'relations: the Secret row is an unread, gray tag', (state_cell.get('stringValue'), state_cell.get('color')), ('Not readable', 'gray'))
    return f


def check_resource_detail_does_not_read_a_secret():
    f = []
    ra = CHART.get('RESTAction', 'resource-detail')
    extras = {'group': 'core', 'version': 'v1', 'plural': 'secrets', 'namespace': 'team-a', 'name': 'c1-credentials'}
    disco = {'resources': [{'name': 'secrets', 'kind': 'Secret', 'namespaced': True}]}
    requests, _, out = gates.resolve(ra, extras, {'disco': disco})
    # The object itself is never requested (fetchablePath refuses Secrets), so there is no events read either; the compositions of the namespace
    # are looked up (crds), and the composition group's served versions (sharedVersions: the kinds a composition is shared as), only to offer the owning
    # composition. logsPage is a question about the caller's own right (no address). No request names a Secret.
    expect(f, 'requests', [(s, p) for s, p, _ in requests], [('disco', '/api/v1'), ('logsPage', ''), ('crds', '/apis/core.krateo.io/v1alpha1/compositiondefinitions'),
                                                             ('sharedVersions', '/apis/composition.krateo.io')])
    expect(f, 'no request names a secret or an event list', [p for s, p, _ in requests if 'secrets' in p or p.endswith('/events')], [])
    expect(f, 'header', [out['found'], out['state'], out['manifestJson']], [False, 'notread', ''])
    # A ConfigMap still reads.
    extras = dict(extras, plural='configmaps', name='c1-values')
    requests, _, out = gates.resolve(ra, extras, {'disco': {'resources': [{'name': 'configmaps', 'kind': 'ConfigMap', 'namespaced': True}]},
                                                  'object': {'kind': 'ConfigMap', 'metadata': {'name': 'c1-values', 'namespace': 'team-a'}}})
    expect(f, 'a ConfigMap is read', [p for s, p, _ in requests if s == 'object'], ['/api/v1/namespaces/team-a/configmaps/c1-values'])
    return f


def check_fetchable_path():
    f = []
    defs = CHART.get('RESTAction', 'composition-resources')['spec']['filter'].split('(.name) as $n')[0]
    cases = {'/api/v1': True, '/api/v1/namespaces/x': True, '/api/v1/namespaces': True,
             '/api/v1/namespaces/x/configmaps/y': True, '/api/v1/nodes/n': True,
             '/api/v1/namespaces/x/secrets/y': False, '/api/v1/secrets': False, '/api/v1/namespaces/x/secrets': False,
             '/api/v1/namespaces/x/secrets?labelSelector=a': False, '/api/v1/namespaces/x/serviceaccounts/y/token': True,
             '/apis/apps/v1/namespaces/x/deployments/d': True, '/apis/github.krateo.io/v1alpha1/repoes': True,
             'https://example.com/api/v1/secrets': False, '': False}
    got = tbi.jq(defs + ' map(fetchablePath)', list(cases))
    expect(f, 'fetchablePath', dict(zip(cases, got)), cases)
    return f


def check_fetchable_target():
    """fetchableTarget and portal.targetPath give back the same path, or nothing.

    Every stage built on them sends exactly what it sent as a whole path. A path that does not rebuild
    exactly, or that the guard refuses, yields no item, so the stage makes no call."""
    f = []
    defs = CHART.get('RESTAction', 'composition-resources')['spec']['filter'].split('(.name) as $n')[0]
    tpl = open(os.path.join(HERE, '..', 'helm', 'portal', 'templates', '_fetchable.tpl'), encoding='utf-8').read()
    template = re.search(r'define "portal\.targetPath" -\}\}\n(.*?)\n\{\{- end', tpl, re.S).group(1)
    same = ['/api/v1', '/apis/apps/v1', '/api/v1/namespaces', '/api/v1/namespaces/x', '/api/v1/nodes/n',
            '/api/v1/namespaces/x/configmaps', '/api/v1/namespaces/x/configmaps/y',
            '/apis/apps/v1/deployments', '/apis/apps/v1/namespaces/x/deployments/d',
            '/apis/rbac.authorization.k8s.io/v1/clusterroles/admin',
            '/apis/github.krateo.io/v1alpha1/namespaces/team-a/repoes/r',
            '/apis/composition.krateo.io/v0-1-0/namespaces/n/keystonedemoes/k']
    got = tbi.jq(defs + ' [ .[] | [ fetchableTarget ] | map(' + template + ') ]', same)
    expect(f, 'rebuilds exactly', dict(zip(same, got)), {p: [p] for p in same})
    refused = ['', '/', 'https://example.com/api/v1/pods', '/api/v1/namespaces/x/secrets/y', '/api/v1/secrets',
               '/api/v1/namespaces/x/secrets', '/apis/apps/v1/namespaces/x/deployments/d/scale',
               '/apis/apps/v1/namespaces/x/deployments/a/b', '/apis/../api/v1/namespaces/x/secrets/y',
               '/apis/apps/v1/namespaces/../deployments/d', '/apis/apps/v1/namespaces/x/deployments/..',
               '/apis/apps/v1/./deployments', '/apis/apps/v1//deployments', '/apis/apps/v1/deployments/',
               '/apis/apps/v1/deployments?limit=1', '/apis/apps/v1/deployments#x', '/apis/apps/v1/%2e%2e/deployments',
               '/apis/apps/v1/a\\b', '/apis/apps', '/apis']
    got = tbi.jq(defs + ' map([ fetchableTarget ] | length)', refused)
    expect(f, 'yields nothing', dict(zip(refused, got)), dict.fromkeys(refused, 0))
    return f


CHECKS = [check_composition_resources_skip_the_secret, check_fetchable_target, check_resource_detail_does_not_read_a_secret, check_fetchable_path]


def main():
    global CHART
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    CHART = tbi.Chart(tbi.render(args[0]) if args else tbi.render_portal_and_pages())
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError) as exc:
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
