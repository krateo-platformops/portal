#!/usr/bin/env python3
"""The dashboard's AI budget notice (the 80 % warning and the "used up" notice), over the chart's OWN jq and templates.

restaction.tenant-trial reads the ConfigMap `tenant-credit` (krateo-system) and sends `budget` when a notice is due; the Flex
`dashboard-ai-budget-slot` draws at most ONE of the five Alerts `dashboard-ai-budget-<variant>`; a member without the read right (a 403) and any missing
or empty key get NO `budget`, so no banner and no error. This runs the RESTAction's filter, the slot's items expression and the Alerts' params for real,
and renders the chart's RBAC to check the right: one Role and one RoleBinding per reader group, in krateo-system whatever the release namespace is, with
`get` on the one ConfigMap `tenant-credit` and nothing else.

Rules checked: `state` alone decides "used up"; `notice` only adds the 80 % warning; `usedUsd` is for display and decides nothing.

Usage: test-ai-budget.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'dashboard-page')
JQ = os.environ.get('JQ', 'jq')
VARIANTS = ['generic', 'month', 'month-until', 'trial', 'warn']


def render(namespace='krateo-system', *extra):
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
        proc = subprocess.run(['helm', 'template', 'd', copy, '--namespace', namespace, *extra], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def named(docs, kind, name):
    return next(d for d in docs if d.get('kind') == kind and d.get('metadata', {}).get('name') == name)


def unwrap(expr):
    return expr.strip().removeprefix('${').removesuffix('}').strip()


def main():
    docs = render()
    ra = named(docs, 'RESTAction', 'tenant-trial')
    slot = named(docs, 'Flex', 'dashboard-ai-budget-slot')
    failures = []

    def check(label, got, want):
        if got != want:
            failures.append(f'{label}: got {got!r}, want {want!r}')

    def cm(**kv):
        flat = {'metered': 'true', 'state': 'active', 'reason': '', 'allowanceUsd': '', 'windowEnd': '', 'suspendedUntil': '', 'notice': '', 'usedUsd': ''}
        flat.update({k: str(v) for k, v in kv.items()})
        return {'data': flat}

    def budget(data, admin=False):
        d = dict(data)
        if admin:
            d['admin'] = [{'allowed': True}]
        return jq(ra['spec']['filter'], d)

    def items(out):
        expr = unwrap(next(t['expression'] for t in slot['spec']['widgetDataTemplate'] if t['forPath'] == 'items'))
        return [i['resourceRefId'] for i in jq(expr, out)]

    def params(variant, out, path):
        a = named(docs, 'Alert', f'dashboard-ai-budget-{variant}')
        expr = unwrap(next(t['expression'] for t in a['spec']['widgetDataTemplate'] if t['forPath'] == path))
        return jq(expr, out)

    W = '2027-01-05T00:00:00Z'

    # THE READ: the ConfigMap, as the caller, one stage.
    st = [t for t in ra['spec']['api'] if t['name'] == 'creditCm'][0]
    check('the notice reads tenant-credit in krateo-system, GET, as the caller', (st['verb'], st['path'], st.get('continueOnError')),
          ('GET', '/api/v1/namespaces/krateo-system/configmaps/tenant-credit', True))

    # NO NOTICE: nothing in the data, nothing drawn, no error.
    for label, d in [('no output at all', {}), ('a missing ConfigMap (404)', {'creditError': {'code': 404}}),
                     ('a member without the right (403)', {'creditError': {'code': 403}}), ('a failed read (500)', {'creditError': {'code': 500}}),
                     ('every key empty', {'creditCm': {'data': {}}}), ('the keys all "" and state active', {'creditCm': cm()}),
                     ('notice "" with an amount used', {'creditCm': cm(usedUsd='49.00', allowanceUsd='50')}),
                     ('notice "100" but the state is active (state alone decides)', {'creditCm': cm(notice='100', usedUsd='50.00', allowanceUsd='50')}),
                     ('notice "80" on an unmetered entry', {'creditCm': cm(notice='80', metered='false')}),
                     ('notice something else', {'creditCm': cm(notice='90')})]:
        out = budget(d)
        check(f'{label}: no budget key', 'budget' in out, False)
        check(f'{label}: nothing is drawn', items(out), [])

    # 80 %: from the notice, info, the amounts when present, the month's end.
    for admin in (False, True):
        out = budget({'creditCm': cm(notice='80', allowanceUsd='50', usedUsd='40', windowEnd=W)}, admin)
        check(f'80 %, admin={admin}: the data', out['budget'], {'level': '80', 'reason': '', 'limit': '50.00', 'used': '40.00', 'end': W})
        check(f'80 %, admin={admin}: exactly one Alert, the warn one', items(out), ['dashboard-ai-budget-warn'])
        p = params('warn', out, 'descriptionParams')
        check(f'80 %, admin={admin}: the arguments of the sentence', p, {'hasUsed': 'yes', 'used': 40, 'hasLimit': 'yes', 'limit': 50, 'hasEnd': 'yes',
                                                                         'when': '{moment:' + W + '}', 'admin': 'yes' if admin else 'no'})
    out = budget({'creditCm': cm(notice='80', allowanceUsd='50', windowEnd=W)})
    check('80 % without usedUsd: only the limit', params('warn', out, 'descriptionParams')['hasUsed'], 'no')
    check('80 % without usedUsd: the limit is still there', params('warn', out, 'descriptionParams')['hasLimit'], 'yes')
    out = budget({'creditCm': cm(notice='80')})
    check('80 % with no figure and no date: the sentence leaves both out', (params('warn', out, 'descriptionParams')['hasUsed'], params('warn', out, 'descriptionParams')['hasLimit'],
                                                                           params('warn', out, 'descriptionParams')['hasEnd']), ('no', 'no', 'no'))
    for bad in ('lots', '-3', '$40'):
        out = budget({'creditCm': cm(notice='80', allowanceUsd='50', usedUsd=bad)})
        check(f'usedUsd {bad!r} is not an amount: left out, the notice stays', (out['budget']['used'], items(out)), (None, ['dashboard-ai-budget-warn']))
    check('a windowEnd that is not a time: no date', budget({'creditCm': cm(notice='80', windowEnd='soon')})['budget']['end'], None)

    # 100 %: from the state, never from usedUsd.
    out = budget({'creditCm': cm(state='suspended', reason='monthly_limit', allowanceUsd='50', usedUsd='50', suspendedUntil=W, notice='100')})
    check('100 %, monthly with a date: month-until, and only that one', items(out), ['dashboard-ai-budget-month-until'])
    check('100 %: the data', out['budget'], {'level': '100', 'reason': 'monthly_limit', 'limit': '50.00', 'used': '50.00', 'end': W})
    check('100 %: the title argument is the resume instant', params('month-until', out, 'titleParams'), {'u': W})
    out = budget({'creditCm': cm(state='suspended', reason='monthly_limit', allowanceUsd='50')})
    check('100 %, monthly without a date: month', items(out), ['dashboard-ai-budget-month'])
    out = budget({'creditCm': cm(state='suspended', reason='trial_exhausted', allowanceUsd='5')})
    check('100 %, trial: trial', items(out), ['dashboard-ai-budget-trial'])
    check('100 %, trial: a stray date is not drawn', budget({'creditCm': cm(state='suspended', reason='trial_exhausted', suspendedUntil=W)})['budget']['end'], None)
    out = budget({'creditCm': cm(state='suspended')})
    check('100 %, no reason: generic', items(out), ['dashboard-ai-budget-generic'])
    out = budget({'creditCm': cm(state='suspended', reason='monthly_limit', allowanceUsd='50')})
    check('100 % without usedUsd: say only the limit', (params('month', out, 'descriptionParams')['hasUsed'], params('month', out, 'descriptionParams')['hasLimit']), ('no', 'yes'))
    # THE RULE the lead gave: notice "80" while the state is suspended draws the 100 % notice and no other.
    out = budget({'creditCm': cm(state='suspended', reason='monthly_limit', notice='80', allowanceUsd='50', usedUsd='40', suspendedUntil=W, windowEnd=W)})
    check('notice "80" with state suspended: only the 100 % notice', (out['budget']['level'], items(out)), ('100', ['dashboard-ai-budget-month-until']))
    # Only ever one Alert.
    for d in [{'creditCm': cm(notice='80')}, {'creditCm': cm(state='suspended')}, {'creditCm': cm(state='suspended', reason='monthly_limit', notice='80', suspendedUntil=W)}]:
        check('at most one notice at a time', len(items(budget(d))), 1)

    # The old credit key stays for the Agentiko rail, unchanged; spend is never sent (usedUsd is the notice's, and only inside budget).
    out = budget({'creditCm': cm(state='suspended', reason='monthly_limit', allowanceUsd='50', usedUsd='50', suspendedUntil=W)})
    check('the rail still gets credit, with no spend figure in it', sorted(out['credit']), ['allowanceUsd', 'reason', 'state', 'suspendedUntil'])

    # THE WIDGETS: five Alerts, fixed keys, a title and a body each; the slot names exactly the Alerts it can pick.
    got = sorted(d['metadata']['name'].removeprefix('dashboard-ai-budget-') for d in docs if d.get('kind') == 'Alert' and d['metadata']['name'].startswith('dashboard-ai-budget-'))
    check('five Alerts, one per variant', got, VARIANTS)
    check('the slot can reach exactly those', sorted(r['id'].removeprefix('dashboard-ai-budget-') for r in slot['spec']['resourcesRefs']['items']), VARIANTS)
    for v in VARIANTS:
        a = named(docs, 'Alert', f'dashboard-ai-budget-{v}')
        wd = a['spec']['widgetData']
        check(f'{v}: keys', (wd['titleKey'], wd['descriptionKey']), (f'app.dashboard.budget.{v}-title', f'app.dashboard.budget.{v}-body-2'))
        check(f'{v}: colour by level (info at 80 %, warning when used up)', wd['type'], 'info' if v == 'warn' else 'warning')
        check(f'{v}: an English fallback beside each key, with no figure', ('$' in wd['title'] + wd['description'], bool(wd['title']), bool(wd['description'])), (False, True, True))
    check('the slot is an empty Flex that only allows Alerts', slot['spec']['widgetData']['allowedResources'], ['alerts'])

    # THE PLACE: right under the trial strip, on every layout of the page.
    root = named(docs, 'Flex', 'page-dashboard')
    exprs = [t['expression'] for t in root['spec']['widgetDataTemplate'] if t['forPath'] == 'items'][0]
    check('every place the trial strip is listed has the budget slot right after it', exprs.count('resourceRefId: "dashboard-trial" }, { resourceRefId: "dashboard-ai-budget-slot" }'),
          exprs.count('resourceRefId: "dashboard-trial"'))
    check('the old row at 100 % is gone from the strip', 'credit' in json.dumps(named(docs, 'Listy', 'dashboard-trial')['spec']['widgetDataTemplate']), False)

    # THE RIGHT: one Role and one RoleBinding per reader group, in krateo-system, whatever the release namespace is, the one ConfigMap, get only.
    for ns in ('krateo-system', 'somewhere-else'):
        rd = render(ns)
        groups = ['admins', 'devs']
        roles = [d for d in rd if d.get('kind') == 'Role' and d['metadata']['name'].endswith('-read-tenant-credit')]
        binds = [d for d in rd if d.get('kind') == 'RoleBinding' and d['metadata']['name'].endswith('-read-tenant-credit')]
        check(f'release in {ns}: one Role and one RoleBinding per reader group', (len(roles), len(binds)), (len(groups), len(groups)))
        check(f'release in {ns}: all in krateo-system', sorted({d['metadata'].get('namespace') for d in roles + binds}), ['krateo-system'])
        check(f'release in {ns}: the rule names only the ConfigMap tenant-credit, get only',
              [r['rules'] for r in roles], [[{'apiGroups': [''], 'resources': ['configmaps'], 'resourceNames': ['tenant-credit'], 'verbs': ['get']}]] * len(groups))
        check(f'release in {ns}: each RoleBinding names its Role and one reader group',
              sorted((b['roleRef']['name'], b['subjects'][0]['name']) for b in binds), sorted((r['metadata']['name'], g) for r, g in zip(sorted(roles, key=lambda r: r['metadata']['name']), sorted(groups))))
        check(f'release in {ns}: no other object of the chart is written in krateo-system',
              sorted(d['kind'] + '/' + d['metadata']['name'] for d in rd if d.get('metadata', {}).get('namespace') == 'krateo-system'
                     and not d['metadata']['name'].endswith('-read-tenant-credit') and d['kind'] in ('Role', 'RoleBinding', 'ClusterRole', 'ClusterRoleBinding')
                     and ns != 'krateo-system'), [])

    for line in failures:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if failures else "ok"}: ai budget ({len(failures)} failure(s))')
    return min(len(failures), 125)


if __name__ == '__main__':
    sys.exit(main())
