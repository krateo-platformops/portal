#!/usr/bin/env python3
"""
test-tenant-projects-scope: ?projects= is a SCOPE on the Alerts and Incidents lists, not only a parameter their links carry.

With a tenant (or several) chosen on the Dashboard, /alerts and /incidents list the alerts and the incidents of those namespaces and
nothing else, count them the same way (rows, chips, figures), and say so in the line under the header ("Showing the alerts in team-a").
No selection is every namespace the caller may read, as before. A selection with none of either reads 0 rows, not the platform's.
The same incident name lives in two namespaces: the selection tells them apart.

Control: run against a chart where the lists ignore ?projects (the chart before the change) these checks fail.
Usage: test-tenant-projects-scope.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HELM = os.path.join(os.path.dirname(HERE), 'helm')


def _load(mod, file):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(HERE, file))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tbi = _load('tbi', 'test-builder-install.py')


def alert(name, ns, state='ALERT'):
    return {'metadata': {'name': name, 'namespace': ns}, 'spec': {'displayName': name, 'description': 'd', 'threshold': 5, 'thresholdType': 'above', 'interval': '5m'},
            'status': {'state': state, 'type': 'Logs', 'hyperdxAlertId': 'h-' + name}}


def incident(name, ns, alert_name, state='Open'):
    return {'metadata': {'name': name, 'namespace': ns, 'labels': {'observability.krateo.io/alert': alert_name}},
            'spec': {'alertRef': {'name': alert_name}, 'triggeredAt': '2026-12-18T10:00:00Z'}, 'status': {'state': state, 'rootCause': {'statement': 'x'}}}


ALERTS = [alert('probe', 'team-a'), alert('lat', 'team-a', 'OK'), alert('probe', 'team-b', 'OK'), alert('disk', 'krateo-system'), alert('mem', 'krateo-system')]
INCIDENTS = [incident('probe-1', 'team-a', 'probe'), incident('probe-2', 'team-a', 'probe'), incident('probe-1', 'team-b', 'probe'),
             incident('old', 'team-b', 'probe', 'Resolved'), incident('disk-1', 'krateo-system', 'disk'), incident('disk-2', 'krateo-system', 'disk')]
# The raw answers of the two stages that say what the caller may read: not every namespace of the cluster, but these three.
READ = {'readNamespaces': {'items': [{'metadata': {'name': n}} for n in ('team-a', 'team-b', 'krateo-system')]}, 'listAll': {'allowed': False}}


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: {got!r} != {want!r}')


def alerts_page(chart, projects):
    # ?status=all: the page opens on the firing ones, and the scope is about every state.
    extras = {'status': 'all', **({'projects': projects} if projects is not None else {})}
    return tbi.resolve(chart, 'obs-alerts', {'alerts': {'items': ALERTS}, 'incidents': {'items': INCIDENTS}, 'createNamespaces': {'items': []}, **READ}, extras)


def incidents_page(chart, projects, status='all'):
    extras = {'projects': projects, 'status': status} if projects is not None else {'status': status}
    return tbi.resolve(chart, 'incidents-list', {'incidents': {'items': INCIDENTS}, 'alerts': {'items': ALERTS}, **READ}, extras)


def check_alerts_list_follows_projects(chart):
    f = []
    names = lambda out: sorted((r['routeNs'], r['routeName']) for r in out['rows'])
    expect(f, 'no selection: every namespace', len(alerts_page(chart, None)['rows']), 5)
    expect(f, 'an empty selection is none', len(alerts_page(chart, '')['rows']), 5)
    expect(f, 'team-a: its two alerts only', names(alerts_page(chart, 'team-a')), [('team-a', 'lat'), ('team-a', 'probe')])
    expect(f, 'team-b: one', names(alerts_page(chart, 'team-b')), [('team-b', 'probe')])
    expect(f, 'team-a,team-b: three, never the platform namespace', len(alerts_page(chart, 'team-a,team-b')['rows']), 3)
    expect(f, 'a namespace with none: no rows, not the platform\'s', alerts_page(chart, 'team-c')['rows'], [])
    out = alerts_page(chart, 'team-a')
    expect(f, 'team-a: the chips count the same alerts', (out['counts']['all'], out['counts']['alert']), (2, 1))
    expect(f, 'team-a: the unresolved-incidents figure counts its incidents only', sorted((r['routeName'], r.get('openIncidents', 0)) for r in out['rows']), [('lat', 0), ('probe', 2)])
    expect(f, 'the same alert name in two namespaces is told apart', (sum(r.get('openIncidents', 0) for r in alerts_page(chart, 'team-a')['rows']),
                                                                         sum(r.get('openIncidents', 0) for r in alerts_page(chart, 'team-b')['rows'])), (2, 1))
    return f


def check_alerts_scope_line_says_the_selection(chart):
    f = []
    sc = lambda p: {k: v for k, v in alerts_page(chart, p)['scope'].items()}
    expect(f, 'one namespace chosen: named', sc('team-a'), {'kind': 'one', 'namespace': 'team-a', 'name': 'team-a', 'count': 1})
    expect(f, 'two chosen: counted', sc('team-a,team-b'), {'kind': 'many', 'namespace': '', 'count': 2})
    expect(f, 'none chosen: what the caller may read, as before', alerts_page(chart, None)['scope']['kind'], 'many')
    return f


def check_incidents_list_follows_projects(chart):
    f = []
    rows = lambda p, s='all': sorted((r['namespace'], r['name']) for r in incidents_page(chart, p, s)['rows'])
    expect(f, 'no selection: all six', len(rows(None)), 6)
    expect(f, 'team-a: its two', rows('team-a'), [('team-a', 'probe-1'), ('team-a', 'probe-2')])
    expect(f, 'team-b: its two, the same name probe-1 not mixed with team-a\'s', rows('team-b'), [('team-b', 'old'), ('team-b', 'probe-1')])
    expect(f, 'team-a,team-b: four', len(rows('team-a,team-b')), 4)
    expect(f, 'a namespace with none: no rows', rows('team-c'), [])
    expect(f, 'team-a, open: two; team-b, open: one (the resolved one is not open)', (len(rows('team-a', 'open')), len(rows('team-b', 'open'))), (2, 1))
    out = incidents_page(chart, 'team-a', 'open')
    expect(f, 'team-a: the chips count its incidents', out['counts']['open'], 2)
    sc = lambda p: incidents_page(chart, p)['scope']
    expect(f, 'one namespace chosen: named', (sc('team-a')['kind'], sc('team-a')['namespace']), ('one', 'team-a'))
    expect(f, 'two chosen: counted', (sc('team-a,team-b')['kind'], sc('team-a,team-b')['count']), ('many', 2))
    return f


CHECKS = [check_alerts_list_follows_projects, check_alerts_scope_line_says_the_selection, check_incidents_list_follows_projects]


def main():
    charts = {'alerts': tbi.Chart(tbi.render(os.path.join(HELM, 'alerts-page'))), 'incidents': tbi.Chart(tbi.render(os.path.join(HELM, 'incidents-page')))}
    which = {check_alerts_list_follows_projects: 'alerts', check_alerts_scope_line_says_the_selection: 'alerts', check_incidents_list_follows_projects: 'incidents'}
    failed = 0
    for check in CHECKS:
        try:
            problems = check(charts[which[check]])
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed')
    return failed


if __name__ == '__main__':
    sys.exit(main())
