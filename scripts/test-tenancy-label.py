#!/usr/bin/env python3
"""`tenancy.label` in helm/portal and helm/blueprint-onboarding-page: every place that recognises a tenant's Namespace agrees.

WHAT IT PINS (the dashboard's Tenants card has its own case in test-dashboard-tenants.py):
  - the sidebar's ranking (restaction.sidebar-nav, stage `namespaces`: `tenant`) runs on Namespace objects and answers by the label the chart value names: unset, as before (the sidebar reads `krateo.io/tenant` equal to "true"); `key=value` only that value; `key` alone any non-empty value;
  - Expose lists tenants with a labelSelector built from the same value (unset: krateo.io/tenant=true, as before; `key=value`; `key`);
  - a value that is not a label key or key=value fails the render;
  - ONE MEANING OF EMPTY: every call of tenancy.labelSelect, labelSelector and labelText in every chart passes the same default, krateo.io/tenant=true.
CONTROLS (--controls): each program with the label ignored is caught.
WHAT IT CANNOT TEST: snowplow's own evaluation (gojq) of the programs; `JQ=gojq` runs the same checks on gojq.
Usage: test-tenancy-label.py [--controls]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--controls',))
import _jqprog
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
CONTROLS = '--controls' in sys.argv
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def render(chart, *sets):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, chart)
        shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
        meta = os.path.join(dst, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.1').replace('APP_VERSION', '0.0.1')
        open(meta, 'w').write(text)
        done = subprocess.run(['helm', 'template', chart, dst] + [a for s in sets for a in ('--set', s)], capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip()[:300])
    return [d for d in yaml.safe_load_all(done.stdout) if isinstance(d, dict)]


def jq(program, data):
    p = subprocess.run(_jqprog.argv(JQ, program), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:300])
    return json.loads(p.stdout)


def ns(name, **labels):
    return {'metadata': {'name': name, 'labels': labels}}


NSS = [ns('platform'), ns('t-true', **{'krateo.io/tenant': 'true'}), ns('t-other', **{'krateo.io/tenant': 'yes'}),
       ns('e1', **{'app.kubernetes.io/name': 'team-environment'}), ns('e2', **{'app.kubernetes.io/name': 'other'})]


def sidebar(*sets):
    [ra] = [d for d in render('portal', *sets) if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'sidebar-nav']
    [st] = [s for s in ra['spec']['api'] if s['name'] == 'namespaces']
    return {n['name']: n['tenant'] for n in jq(st['filter'], {'namespaces': {'items': NSS}})}


def expose(*sets):
    [ra] = [d for d in render('blueprint-onboarding-page', *sets) if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'blueprint-expose-options']
    [st] = [s for s in ra['spec']['api'] if s['name'] == 'tenantNamespaces']
    return urllib.parse.unquote(st['path'].split('labelSelector=')[1])


CALL = re.compile(r'include "tenancy\.label(?:Select|Selector|Text)" \(dict "ctx" (?:\.|\$ctx) "default" "([^"]*)"\)')  # `.` in a template, `$ctx` in a helper that took the context as an argument
WANT = 'krateo.io/tenant=true'


def defaults(text):
    return CALL.findall(text)


def all_calls():
    found = []
    for chart in sorted(os.listdir(os.path.join(REPO, 'helm'))):
        base = os.path.join(REPO, 'helm', chart, 'templates')
        for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            if name.startswith('_tenancy-label'):
                continue
            for d in defaults(open(os.path.join(base, name)).read()):
                found.append((chart, name, d))
    return found


TEAM = 'tenancy.label=app.kubernetes.io/name=team-environment'
KEY = 'tenancy.label=app.kubernetes.io/name'
if not CONTROLS:
    check('sidebar, unset: krateo.io/tenant equal to "true", as before', sidebar(),
          {'platform': False, 't-true': True, 't-other': False, 'e1': False, 'e2': False})
    check('sidebar, key=value: only that value', sidebar(TEAM), {'platform': False, 't-true': False, 't-other': False, 'e1': True, 'e2': False})
    check('sidebar, key alone: any non-empty value', sidebar(KEY), {'platform': False, 't-true': False, 't-other': False, 'e1': True, 'e2': True})
    check('sidebar, krateo.io/tenant set explicitly: any non-empty value', sidebar('tenancy.label=krateo.io/tenant')['t-other'], True)
    # The header picker no longer recognises a tenant by this label: every readable Namespace outside tenancy.platformNamespaces is a tenant's
    # (test-platform-namespaces.py).
    check('expose, unset: krateo.io/tenant=true, as before', expose(), 'krateo.io/tenant=true')
    check('expose, key=value', expose(TEAM), 'app.kubernetes.io/name=team-environment')
    check('expose, key alone: exists', expose(KEY), 'app.kubernetes.io/name')
    calls = all_calls()
    check('one meaning of empty: every call passes krateo.io/tenant=true', sorted({d for _, _, d in calls}), [WANT])
    check('one meaning of empty: the calls are found in every chart that has the helper', sorted({c for c, _, _ in calls}),
          ['alerts-page', 'blueprint-onboarding-page', 'blueprints-page', 'dashboard-page', 'incidents-page', 'observability-page', 'portal'])
    for chart in ('portal', 'blueprint-onboarding-page'):
        try:
            render(chart, 'tenancy.label=not a label')
            failures.append(f'{chart}: a value that is not a label rendered')
        except RuntimeError:
            pass
else:
    check('control: a call that passes the helper\'s own $ctx is read too', defaults('{{ include "tenancy.labelSelect" (dict "ctx" $ctx "default" "krateo.io/tenant=true") }}'), [WANT])
    check('control: a call with another default is caught', [d for d in defaults('{{ include "tenancy.labelSelect" (dict "ctx" . "default" "krateo.io/tenant") }}') if d != WANT], ['krateo.io/tenant'])
    # controls: the sidebar/picker/expose with the value ignored are caught by the same checks
    import re
    for chart, tpl_file in (('portal', 'restaction.sidebar-nav.yaml'), ('blueprint-onboarding-page', '_expose.tpl')):
        path = os.path.join(REPO, 'helm', chart, 'templates', tpl_file)
        original = open(path).read()
        broken = re.sub(r'\{\{ include "tenancy\.label(Select|Selector)" \(dict "ctx" (?:\.|\$ctx) "default" "([^"]+)"\) \}\}',
                        lambda m: ('((.metadata.labels // {})["krateo.io/tenant"] // "") != ""' if m.group(1) == 'Select' else 'krateo.io%2Ftenant%3Dtrue'), original)
        if broken == original:
            failures.append(f'control {tpl_file}: nothing to break')
            continue
        try:
            open(path, 'w').write(broken)
            got = {'sidebar-nav': lambda: sidebar(TEAM), '_expose': lambda: expose(TEAM)}[
                'sidebar-nav' if 'sidebar' in tpl_file else '_expose']()
        finally:
            open(path, 'w').write(original)
        ok = {'restaction.sidebar-nav.yaml': got == {'platform': False, 't-true': False, 't-other': False, 'e1': True, 'e2': False} if isinstance(got, dict) else False,
              '_expose.tpl': got == 'app.kubernetes.io/name=team-environment'}[tpl_file]
        check(f'control: {tpl_file} with the label ignored is caught', ok, False)
print(f'{"FAILED" if failures else "ok"}: tenancy label{" controls" if CONTROLS else ""} ({len(failures)} failure(s))')
for f in failures:
    print('  ' + f)
sys.exit(1 if failures else 0)
