#!/usr/bin/env python3
"""
test-telemetry-order — the user list keeps working when the telemetry store is not installed, and the ClickHouse stage runs last.

WHAT IT GUARDS. restaction.settings-users reads ClickHouse (stage lastSignin) through the endpointRef Secret clickhouse-portal-endpoint.
Where krateo-observability is not installed that Secret is missing, and snowplow STOPS the resolution at that stage: every stage after it in
the RUNNING order is lost. snowplow runs first every stage without a dependency, in file order, then the dependent ones. Three things keep
the user list whole:
  1. RUNNING ORDER. The ClickHouse stage waits for the stage that lists the telemetry store's Service, which waits for the last Kubernetes
     stage, so no Kubernetes stage follows it (and mayDeleteBinding and mayDeleteRole, which depend on grantBindings, are not lost).
  2. THE GATE (helm/portal/templates/_telemetry-store.tpl), two stages: (a) an `access` stage, may this caller list Services in the release
     namespace; (b) the list of the Service, asked only after a yes. The ClickHouse stage is skipped only when (a) says yes AND (b) came back,
     without an error, without that Service: an empty list proves nothing by itself, because a caller without the right may get an empty list where
     the Service is there. No answer, a no, a failed list and a list that holds the Service all leave the stage to run as before. The filter selects
     by name, so a list of other Services (a selector that was ignored) is also "absent".
  3. THE FILTER WITHOUT THE ENTRY. With no lastSignin entry at all (the stage did not run or was lost) the RESTAction's own filter still
     gives the page's data, never null or an error; and with a failed gate list too.
  4. THE FOUR RIGHT PROBES are `access` stages (no SelfSubjectAccessReview posted): each names the same verb, group, resource and namespace
     as the review it replaced, and the namespace is never empty (an empty one asks for every namespace). Allowed, denied and no answer read
     as they did: a control is greyed only on an explicit no.
CONTROLS: a ClickHouse stage without a dependency above a dependent Kubernetes stage is reported; a gate that skips on no answer is reported; a definition without (a) turns "a person without the right, on a platform WITH the chart" red;
a filter that reads the entry without a default is reported.

Usage: test-telemetry-order.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi', 'test-builder-install.py')
expect = tbi.expect
CH = 'clickhouse-portal-endpoint'
SERVICE = 'krateo-clickstack-api'
RA = 'settings-users'


def running_order(api):
    """snowplow's order: every stage without a dependency first, in file order, then the dependent ones (each after the stage it names)."""
    def dep(s):
        return ((s.get('dependsOn') or {}).get('name') or '')
    done = [s['name'] for s in api if not dep(s)]
    pending = [s for s in api if dep(s)]
    while pending:
        nxt = next((s for s in pending if dep(s) in done), None)
        if nxt is None:  # a dependency that is not in the list: file order for the rest
            nxt = pending[0]
        done.append(nxt['name'])
        pending.remove(nxt)
    return done


def kubernetes_after_clickhouse(api):
    """The stages that run after a ClickHouse stage and would be lost where its Secret is missing."""
    order = running_order(api)
    ch = {s['name'] for s in api if (s.get('endpointRef') or {}).get('name') == CH}
    if not ch:
        return []
    first = min(order.index(n) for n in ch)
    return [n for n in order[first + 1:] if n not in ch]


def stages(chart):
    return {s['name']: s for s in chart.get('RESTAction', RA)['spec']['api']}


def check_running_order():
    f = []
    chart = CHART
    for sets in ((), ('users.accounts=identityProvider',)):
        docs = tbi.render(os.path.join(HELM, 'settings-page'), sets)
        c = tbi.Chart(docs)
        api = c.get('RESTAction', RA)['spec']['api']
        order = running_order(api)
        expect(f, f'{sets or "default"}: no Kubernetes stage runs after the ClickHouse stage', kubernetes_after_clickhouse(api), [])
        expect(f, f'{sets or "default"}: the ClickHouse stage is the last to run, after the two store stages', order[-3:], ['telemetryStoreMay', 'telemetryStore', 'lastSignin'])
        expect(f, f'{sets or "default"}: the store stages wait for the last Kubernetes stage', stages(c)['telemetryStoreMay']['dependsOn']['name'], 'mayDeleteRole')
        expect(f, f'{sets or "default"}: mayDeleteBinding and mayDeleteRole run before the ClickHouse stage', [order.index('mayDeleteBinding') < order.index('lastSignin'), order.index('mayDeleteRole') < order.index('lastSignin')], [True, True])
    # CONTROL: the old shape (a ClickHouse stage with no dependency, above dependent Kubernetes stages) is reported
    api = copy.deepcopy(chart.get('RESTAction', RA)['spec']['api'])
    for s in api:
        if s['name'] == 'lastSignin':
            s['dependsOn'] = {'name': ''}
    api = [s for s in api if s['name'] not in ('telemetryStore', 'telemetryStoreMay')]
    expect(f, 'CONTROL: a ClickHouse stage without a dependency loses the dependent Kubernetes stages', sorted(kubernetes_after_clickhouse(api)), ['grantBindings', 'mayDeleteBinding', 'mayDeleteRole'])   # grantBindings waits for `admin` (name only), so it is dependent too
    return f


YES = [{'allowed': True}]
NO = [{'allowed': False}]


def gate_cases(it, may_key='telemetryStoreMay'):
    admin = {'admin': [{'allowed': True}]}
    other = {'admin': [{'allowed': False}]}
    return [
        ('a person WITHOUT the right on a platform WITH the chart (the list came back empty): asked', dict(admin, **{may_key: NO, 'telemetryStore': []}), 'ASK'),
        ('the right, and no chart (a real empty list): not asked', dict(admin, **{may_key: YES, 'telemetryStore': []}), 'SKIP'),
        ('the right, and the Service is listed: asked', dict(admin, **{may_key: YES, 'telemetryStore': [SERVICE]}), 'ASK'),
        ('the right, the list failed: asked', dict(admin, **{may_key: YES, 'telemetryStoreError': {'error': 'simulated 403 forbidden'}}), 'ASK'),
        ('the right, no answer to the list: asked', dict(admin, **{may_key: YES}), 'ASK'),
        ('no answer to the right and an empty list: asked', dict(admin, **{'telemetryStore': []}), 'ASK'),
        ('the right stage failed and an empty list: asked', dict(admin, **{'telemetryStoreMayError': {'error': 'x'}, 'telemetryStore': []}), 'ASK'),
        ('the right stage answered an empty list: asked', dict(admin, **{may_key: [], 'telemetryStore': []}), 'ASK'),
    ]


def check_gate():
    f = []
    st = stages(CHART)
    it = st['lastSignin']['dependsOn']['iterator']
    other = {'admin': [{'allowed': False}]}
    for label, data, want in gate_cases(it):
        expect(f, f'gate, {label}', tbi.jq(it, data), [{'admin': True}] if want == 'ASK' else [])
    expect(f, 'gate, not an admin: skipped whatever the lists say', tbi.jq(it, dict(other, telemetryStoreMay=YES, telemetryStore=[SERVICE])), [])
    # CONTROL: the definition without (a) (the right) turns the first case red, and a gate that skips on no answer is told apart
    bad = it.replace('telemetryStoreMayList and ', '')
    if bad == it:
        f.append('control: the definition no longer carries the right check this control removes')
    first = gate_cases(it)[0]
    if tbi.jq(bad, first[1]) != []:
        f.append('control: without the right check, a person without the right on a platform with the chart would still be asked')
    # the two store stages
    may = st['telemetryStoreMay']
    a = may.get('access') or {}
    expect(f, 'the right stage asks to list Services in the release namespace', (a.get('verb'), a.get('group'), a.get('resource'), a.get('namespace')), ('list', '', 'services', tbi.NS))
    admin = {'admin': [{'allowed': True}]}
    mit = may['dependsOn']['iterator']
    expect(f, 'the right is asked of an admin only', (tbi.jq(mit, admin), tbi.jq(mit, other)), ([{}], []))
    sit = st['telemetryStore']['dependsOn']['iterator']
    expect(f, 'the list is asked only after a yes to the right', (tbi.jq(sit, dict(admin, telemetryStoreMay=YES)), tbi.jq(sit, dict(admin, telemetryStoreMay=NO)), tbi.jq(sit, admin)), ([{}], [], []))
    expect(f, 'the list waits for the right stage', st['telemetryStore']['dependsOn']['name'], 'telemetryStoreMay')
    flt = st['telemetryStore']['filter']
    svc = lambda n: {'metadata': {'name': n}}  # noqa: E731
    expect(f, 'a list of several Services without ours is absent (a selector that was ignored)', tbi.jq(flt, {'telemetryStore': {'items': [svc('a'), svc('b'), svc('snowplow')]}}), [])
    expect(f, 'a list with ours among others holds it', tbi.jq(flt, {'telemetryStore': {'items': [svc('a'), svc(SERVICE)]}}), [SERVICE])
    expect(f, 'an empty list is empty', tbi.jq(flt, {'telemetryStore': {'items': []}}), [])
    expect(f, 'the path names the Service as a field selector, in the release namespace', (SERVICE in st['telemetryStore']['path'], f'/namespaces/{tbi.NS}/services' in st['telemetryStore']['path']), (True, True))
    expect(f, 'the list is optional', (st['telemetryStore'].get('continueOnError'), st['telemetryStore'].get('errorKey')), (True, 'telemetryStoreError'))
    return f


def check_reconciliation_read():
    """observability-page: the reconcile-trace read (only with observability.reconcileTracing) is last too, skipped under the same gate, keeps the range
    the request asked for, and says "not installed" when the store is known to be absent."""
    f = []
    c = tbi.Chart(tbi.render(os.path.join(HELM, 'observability-page'), ('observability.reconcileTracing=true',)))
    ra = c.get('RESTAction', 'obs-reconciliation')
    api = ra['spec']['api']
    order = running_order(api)
    expect(f, 'no Kubernetes stage runs after the ClickHouse stage', kubernetes_after_clickhouse(api), [])
    expect(f, 'the trace read is the last to run, after the two store stages', order[-3:], ['telemetryStoreMay', 'telemetryStore', 'last'])
    it = {s['name']: s for s in api}['last']['dependsOn']['iterator']
    for label, data, want in gate_cases(it):
        expect(f, f'gate, {label}', tbi.jq(it, dict(data, range='6h')), [{'range': '6h'}] if want == 'ASK' else [])
    expect(f, 'the element carries the range (the path reads it), 24h without one', tbi.jq(it, {}), [{'range': '24h'}])
    out = lambda extra: tbi.jq(ra['spec']['filter'], dict({'crds': [], 'comps': []}, **extra))  # noqa: E731
    got = out({'telemetryStoreMay': YES, 'telemetryStore': []})
    expect(f, 'a store known to be absent: the page says so, in its own state', (got.get('telemetry'), 'not installed' in got.get('note', '')), ('notInstalled', True))
    for label, extra in (('the right is no', {'telemetryStoreMay': NO, 'telemetryStore': []}), ('no answer', {}), ('the list failed', {'telemetryStoreMay': YES, 'telemetryStoreError': {'error': 'x'}})):
        expect(f, f'{label}: not "not installed" (the read is tried, and its own failure says what happened)', out(extra).get('telemetry'), 'unavailable')
    return f


def check_filter_without_the_entry():
    f = []
    base = {'basicUsers': {'items': [{'metadata': {'name': 'admin'}, 'spec': {'groups': ['admins']}}]}, 'grantBindings': {'items': []}}
    flt = CHART.get('RESTAction', RA)['spec']['filter']
    for label, extra in (('the entry is missing and the store is absent', {'telemetryStore': []}), ('the entry is missing and the list failed', {'telemetryStoreError': {'error': 'x'}}),
                         ('the entry is missing, nothing else', {}), ('the entry failed', {'lastSigninError': {'error': 'x'}})):
        out = tbi.resolve(CHART, RA, {'basicUsers': base['basicUsers'], 'grantBindings': base['grantBindings']}, extra)
        expect(f, f'{label}: a page, never null', isinstance(out, dict) and [p['username'] for p in out.get('personas', [])], ['admin'])
    return f


def check_access_probes():
    f = []
    docs = tbi.render(os.path.join(HELM, 'settings-page'), ('users.accounts=identityProvider',))
    c = tbi.Chart(docs)
    st = stages(c)
    want = {'mayPatchUser': ('patch', 'basic.authn.krateo.io', 'users', tbi.NS), 'mayDeleteUser': ('delete', 'basic.authn.krateo.io', 'users', tbi.NS),
            'maySetPassword': ('patch', '', 'secrets', tbi.NS), 'mayPatchInvitation': ('patch', 'identity.krateo.io', 'accountinvitations', 'krateo-access-requests')}
    for name, w in want.items():
        s = st[name]
        a = s.get('access') or {}
        expect(f, f'{name} is an access stage with the verb, group, resource and namespace the review had', (a.get('verb'), a.get('group'), a.get('resource'), a.get('namespace')), w)
        expect(f, f'{name} posts nothing', ('verb' in s, 'payload' in s, 'path' in s), (False, False, False))
        expect(f, f'{name} is optional', (s.get('continueOnError'), s.get('errorKey')), (True, name + 'Error'))
    # no SelfSubjectAccessReview left in the file
    import json
    expect(f, 'no stage of the RESTAction posts a SelfSubjectAccessReview', [n for n, s in st.items() if 'selfsubjectaccessreviews' in json.dumps(s)], [])
    # allowed / denied / no answer, for each of the four
    users = {'items': [{'metadata': {'name': 'a'}, 'spec': {'groups': ['devs']}}]}
    keys = {'mayPatchUser': 'deniedPatchUser', 'mayDeleteUser': 'deniedDeleteUser', 'maySetPassword': 'deniedSetPassword', 'mayPatchInvitation': 'deniedResend'}
    flt = c.get('RESTAction', RA)['spec']['filter']
    inv = {'invitations': [{'name': 'ada', 'who': 'Ada', 'phase': 'MailSent', 'reason': ''}]}
    for stage, out_key in keys.items():
        for label, ans, deny in (('allowed', [{'allowed': True}], False), ('denied', [{'allowed': False}], True), ('no answer', None, False), ('empty list', [], False), ('failed (error entry)', 'ERR', False)):
            data = dict({'basicUsers': [{'name': 'a', 'groups': ['devs']}], 'grantBindings': []}, **inv)
            if ans == 'ERR':
                data[stage + 'Error'] = {'error': 'x'}
            elif ans is not None:
                data[stage] = ans
            got = tbi.jq(flt, data).get(out_key)
            expect(f, f'{stage}: {label} gives {out_key} {deny}', got, deny)
    return f


CHECKS = [check_running_order, check_gate, check_reconciliation_read, check_filter_without_the_entry, check_access_probes]
HELM = os.path.join(HERE, '..', 'helm')
CHART = None

if __name__ == '__main__':
    CHART = tbi.Chart(tbi.render(os.path.join(HELM, 'settings-page')))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += len(problems)
    print(f'telemetry order: {failed} failure(s)')
    sys.exit(min(failed, 125))
