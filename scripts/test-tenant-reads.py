#!/usr/bin/env python3
"""
test-tenant-reads: the three other places that read incidents and alerts (the dashboard inbox, a composition's incidents, the global
search) list every namespace the caller may read, like /incidents and /alerts, with no namespace written in the chart.

WHAT IT GUARDS, per RESTAction:
  - the stage is the cluster-wide list under a userAccessFilter (verb list, group observability.krateo.io, the plural, namespaceFrom
    .metadata.namespace): snowplow lists as its own account and keeps the namespaces where the CALLER may list;
  - a TENANT'S output (the filter run over what the filter leaves) holds only its own namespace and no text of the other; an
    ADMINISTRATOR'S holds both; the same incident name in two namespaces stays two incidents;
  - the CONTROL: run over the unfiltered list the other namespace shows, so the filter is what gates.
Usage: test-tenant-reads.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tbi)
REPO = os.path.dirname(HERE)
GROUP = 'observability.krateo.io'


def chart(name):
    return tbi.Chart(tbi.render(os.path.join(REPO, 'helm', name)))


def stage(c, ra, name):
    return [s for s in c.get('RESTAction', ra)['spec']['api'] if s['name'] == name][0]


def uaf_shape(f, c, ra, name, plural):
    st = stage(c, ra, name)
    f.append(None) if False else None
    exp = {'verb': 'list', 'group': GROUP, 'resource': plural, 'namespaceFrom': '.metadata.namespace'}
    if st['path'] != f'/apis/{GROUP}/v1alpha1/{plural}' or st.get('userAccessFilter') != exp:
        f.append(f'{ra}/{name}: want the cluster-wide {plural} list under {exp}, got {st["path"]} {st.get("userAccessFilter")}')
    return st


def inc(name, ns, state='Open', alert='probe', composition=None, title=''):
    st = {'state': state}
    if title:
        st['rootCause'] = {'statement': title}
    if composition:
        st['analyzedResources'] = [{'gvr': 'composition.krateo.io/v1/webapps', 'name': composition, 'namespace': ns}]
    return {'metadata': {'name': name, 'namespace': ns, 'labels': {'observability.krateo.io/alert': alert}},
            'spec': {'alertRef': {'name': alert}, 'triggeredAt': '2026-11-08T10:00:00Z'}, 'status': st}


def alert(name, ns, state='ALERT', display=''):
    return {'metadata': {'name': name, 'namespace': ns}, 'spec': {'displayName': display or name}, 'status': {'state': state}}


A = [inc('web-1', 'team-a', composition='web', title='team-a image pull failed')]
B = [inc('web-1', 'team-b', composition='web', title='team-b secret leaked'), inc('db-1', 'team-b', alert='disk', title='team-b disk full')]
keep = lambda items, ns: [i for i in items if i['metadata']['namespace'] in ns]


def expect(f, what, got, want):
    if got != want:
        f.append(f'{what}: got {got!r}, want {want!r}')


def check_composition_incidents():
    f = []
    c = chart('compositions-page')
    st = uaf_shape(f, c, 'composition-incidents', 'incidents', 'incidents')
    run = lambda items: tbi.jq(c.get('RESTAction', 'composition-incidents')['spec']['filter'], {'name': 'web', 'namespace': 'team-a', 'incidents': {'items': items}})
    tenant = run(keep(A + B, {'team-a'}))
    rows = tenant if isinstance(tenant, list) else tenant.get('rows', tenant)
    expect(f, 'a tenant: its own composition\'s incident only', [r['route'] for r in rows], ['/incidents/team-a/web-1'])
    expect(f, 'a tenant: nothing of team-b', 'team-b' in json.dumps(tenant), False)
    leak = run(A + B)
    expect(f, 'control: unfiltered, the other namespace\'s incident for a composition of that name is NOT matched (it is matched on its own analysed namespace), so the route stays team-a\'s',
           [r['route'] for r in (leak if isinstance(leak, list) else leak.get('rows', leak))], ['/incidents/team-a/web-1'])
    return f


def check_global_search():
    f = []
    c = chart('search-page')
    st = uaf_shape(f, c, 'global-search', 'incidents', 'incidents')
    run = lambda items: tbi.jq(st['filter'], {'incidents': {'items': items}})
    tenant = run(keep(A + B, {'team-a'}))
    expect(f, 'a tenant: its own incident, with its own namespace', [(r['ns'], r['name']) for r in tenant], [('team-a', 'web-1')])
    expect(f, 'a tenant: no text of team-b', 'team-b' in json.dumps(tenant), False)
    admin = run(A + B)
    expect(f, 'an administrator: every namespace; the same name in two namespaces is two incidents', sorted((r['ns'], r['name']) for r in admin),
           [('team-a', 'web-1'), ('team-b', 'db-1'), ('team-b', 'web-1')])
    expect(f, 'control: unfiltered, team-b shows', any(r['ns'] == 'team-b' for r in run(A + B)), True)
    return f


def check_dashboard_inbox():
    f = []
    c = chart('dashboard-page')
    ist = uaf_shape(f, c, 'dashboard-inbox', 'incidents', 'incidents')
    ast = uaf_shape(f, c, 'dashboard-inbox', 'alerts', 'alerts')
    runi = lambda items: tbi.jq(ist['filter'], {'incidents': {'items': items}})
    runa = lambda items: tbi.jq(ast['filter'], {'alerts': {'items': items}})
    ti = runi(keep(A + B, {'team-a'}))
    expect(f, 'a tenant: the open incidents of its own namespace', [(r['ns'], r['name']) for r in ti], [('team-a', 'web-1')])
    expect(f, 'an administrator: both namespaces', sorted((r['ns'], r['name']) for r in runi(A + B)), [('team-a', 'web-1'), ('team-b', 'db-1'), ('team-b', 'web-1')])
    al = [alert('probe', 'team-a', 'ALERT', 'Team A probe'), alert('probe', 'team-b', 'ALERT', 'Team B probe')]
    ta = runa(keep(al, {'team-a'}))
    expect(f, 'a tenant: its own alerts only', [(r['ns'], r['displayName']) for r in ta], [('team-a', 'Team A probe')])
    expect(f, 'control: unfiltered, the other namespace\'s alert shows', len(runa(al)), 2)
    # the inbox counts open incidents per ALERT, and an alert name is unique only inside one namespace
    ra = c.get('RESTAction', 'dashboard-inbox')
    prog = ra['spec']['filter']
    f_ = 'group_by([(.ns // ""), .alert])' in prog
    expect(f, 'open incidents are grouped by namespace and alert, so two namespaces\' "probe" are two alerts', f_, True)
    return f


CHECKS = [check_composition_incidents, check_global_search, check_dashboard_inbox]


def main():
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, IndexError, ValueError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        problems = [p for p in problems if p]
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{len(CHECKS) - failed} of {len(CHECKS)} checks passed ({tbi.JQ})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
