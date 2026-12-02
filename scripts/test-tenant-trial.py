#!/usr/bin/env python3
"""The dashboard's trial strip, over the chart's OWN jq.

tenant-trial reads the `tenant-trial` ConfigMap (expiresAt, plan) and the strip shows a trial countdown: "Trial ends in 3 days",
blue; orange inside the last 48 hours; "Your trial has ended", red, once it has. None of that is decided on the server: the result is
cached, so a verdict computed from jq's `now` is the answer of the moment it was resolved. The RESTAction sends the two instants
(expiresAt, and warnFrom, 48 hours before it) and the browser writes the strip with {until:<ISO>|..}{from:<ISO>|..} (frontend 1.8.176).

THIS RUNS the RESTAction's filter and the Listy's widgetDataTemplate for real, then the browser's writer (scripts/_timeswitch.py, a port of
the frontend's utils/timeSwitch.ts) at fixed times either side of each instant, from ONE result.

Usage: test-tenant-trial.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CHART = os.path.join(REPO, 'helm', 'dashboard-page')
JQ = os.environ.get('JQ', 'jq')
NS = 'krateo-system'


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


timeswitch = load('timeswitch', '_timeswitch.py')
lintjq = load('lintjq', 'lint-jq-time.py')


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
        proc = subprocess.run(['helm', 'template', 'd', copy, '--namespace', NS], capture_output=True, text=True, check=False)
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
    strip = named(docs, 'Listy', 'dashboard-trial')
    failures = []

    def check(label, got, want):
        if got != want:
            failures.append(f'{label}: got {got!r}, want {want!r}')

    def trial(data=None, error=False):
        cm = {'trialCm': {'data': data}} if data is not None else {'trialError': {'code': 404}}
        return jq(ra['spec']['filter'], cm)

    def rows(out, now, tz='UTC'):
        expr = unwrap(next(t['expression'] for t in strip['spec']['widgetDataTemplate'] if t['forPath'] == 'dataSource'))
        sent = jq(expr, out)
        return timeswitch.resolve_tree(sent, datetime.fromisoformat(now), tz)

    check('the RESTAction reads no jq `now`', [w for w, p in lintjq.programs(ra) if lintjq.scan(p)[1]], [])
    check('the strip reads no jq `now`', [w for w, p in lintjq.programs(strip) if lintjq.scan(p)[1]], [])

    # What the RESTAction sends: the two instants, never a verdict.
    out = trial({'expiresAt': '2026-12-09T10:00:00Z', 'plan': 'pilot'})
    check('it sends the deadline and 48 hours before it, and no verdict', out, {'trial': {
        'expiresAt': '2026-12-09T10:00:00Z', 'warnFrom': '2026-12-07T10:00:00Z', 'plan': 'pilot'}})
    check('no ConfigMap: no trial, no strip', (trial(), rows(trial(), '2026-12-01T00:00:00+00:00')), ({'trial': None}, []))
    check('an expiresAt that is not a time: no trial', trial({'expiresAt': 'soon'}), {'trial': None})
    check('an empty expiresAt: no trial', trial({'expiresAt': ''}), {'trial': None})
    check('the plan defaults to trial', trial({'expiresAt': '2026-12-09T10:00:00Z'})['trial']['plan'], 'trial')

    # The strip, from the one result, at each side of each instant.
    END = '{ago:2026-12-09T10:00:00Z}'
    BLUE = ('Trial ends ' + END, 'fa-hourglass-half', 'blue', 'Ends on 2026-12-09 10:00 UTC. When it ends, this environment and its data are deleted.')
    ORANGE = ('Trial ends ' + END, 'fa-hourglass-half', 'orange', BLUE[3])
    RED = ('Your trial has ended', 'fa-hourglass-end', 'red', 'It ended on 2026-12-09 10:00 UTC. Contact your platform admin to keep this environment.')
    for label, at, want in [
            ('a week before', '2026-12-02T10:00:00+00:00', BLUE),
            ('1 ms before the last 48 hours', '2026-12-07T09:59:59.999+00:00', BLUE),
            ('the last 48 hours begin', '2026-12-07T10:00:00+00:00', ORANGE),
            ('a day before the end', '2026-12-08T10:00:00+00:00', ORANGE),
            ('1 ms before the end', '2026-12-09T09:59:59.999+00:00', ORANGE),
            ('the instant it ends', '2026-12-09T10:00:00+00:00', RED),
            ('a week after', '2026-12-16T10:00:00+00:00', RED)]:
        got = rows(out, at)
        check(f'{label}: one row', len(got), 1)
        row = got[0] if got else {}
        check(f'{label}: name, icon, colour, text', (row.get('name'), row.get('icon'), row.get('color'), row.get('description')), want)
    check('the same either side of the deadline in Rome and in Los Angeles', [
        rows(out, at, tz)[0]['color'] for at, tz in [('2026-12-09T09:59:59+00:00', 'Europe/Rome'), ('2026-12-09T10:00:01+00:00', 'Europe/Rome'),
                                                      ('2026-12-09T09:59:59+00:00', 'America/Los_Angeles'), ('2026-12-09T10:00:01+00:00', 'America/Los_Angeles')]],
        ['orange', 'red', 'orange', 'red'])

    # The itemTemplate still reads the same four fields.
    tpl = strip['spec']['widgetData']['itemTemplate']
    check('the Listy reads name, icon, colour and description from the row', (tpl['primaryText'], tpl['icon'], tpl['color'], tpl['description']),
          ('{name}', '{icon}', {'value': '{color}', 'default': 'blue'}, '{description}'))

    for line in failures:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if failures else "ok"}: tenant trial ({len(failures)} failure(s))')
    return min(len(failures), 125)


if __name__ == '__main__':
    sys.exit(main())
