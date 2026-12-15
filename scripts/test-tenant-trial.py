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
import re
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
        check(f'{label}: name, icon, colour, text', (row.get('title'), row.get('icon'), row.get('color'), row.get('description')), want)
    check('the same either side of the deadline in Rome and in Los Angeles', [
        rows(out, at, tz)[0]['color'] for at, tz in [('2026-12-09T09:59:59+00:00', 'Europe/Rome'), ('2026-12-09T10:00:01+00:00', 'Europe/Rome'),
                                                      ('2026-12-09T09:59:59+00:00', 'America/Los_Angeles'), ('2026-12-09T10:00:01+00:00', 'America/Los_Angeles')]],
        ['orange', 'red', 'orange', 'red'])

    # The reader: a platform admin is never told to contact the platform admin (DASH-3, OPS-Dashboard-5).
    adm = jq(ra['spec']['filter'], {'trialCm': {'data': {'expiresAt': '2026-12-09T10:00:00Z', 'plan': 'pilot'}}, 'admin': [{'allowed': True}]})
    notadm = jq(ra['spec']['filter'], {'trialCm': {'data': {'expiresAt': '2026-12-09T10:00:00Z', 'plan': 'pilot'}}, 'admin': [{'allowed': False}], 'adminError': {'code': 403}})
    check('an admin: the result says so, and only then', (adm.get('admin'), 'admin' in notadm, 'admin' in out), (True, False, False))
    ended_admin = rows(adm, '2026-12-16T10:00:00+00:00')[0]['description']
    check('an admin, ended: one plain sentence, no "contact your platform admin"', ended_admin, 'It ended on 2026-12-09 10:00 UTC.')
    check('a member, ended: still told whom to ask', rows(notadm, '2026-12-16T10:00:00+00:00')[0]['description'], RED[3])
    cred = {'trialCm': {'data': {'expiresAt': '2026-12-09T10:00:00Z', 'creditState': 'suspended', 'creditReason': 'trial_exhausted', 'creditAllowanceUsd': '5'}}}
    check('credit used up: an admin is not told to contact the admin, a member is',
          ['Contact your platform admin' in r['description'] for r in (rows(jq(ra['spec']['filter'], dict(cred, admin=[{'allowed': True}])), '2026-12-01T00:00:00+00:00')[1:] + rows(jq(ra['spec']['filter'], cred), '2026-12-01T00:00:00+00:00')[1:])],
          [False, True])

    # LLM credit (selfservice #27): the same ConfigMap's credit keys. State, reason, allowance and dates; never spend.
    base = {'expiresAt': '2026-12-09T10:00:00Z', 'plan': 'pilot'}
    plain = trial(base)
    SPEND = {'spentUsd': '7.10', 'spendUsd': '7.10', 'creditSpentUsd': '7.10', 'creditSpendUsd': '7.10', 'creditSpentUsd': '7.10', 'creditUsedUsd': '7.10', 'spend': '7.10'}
    check('a trial ConfigMap without credit keys: the result is byte for byte what it was',
          json.dumps(trial(base), separators=(',', ':')),
          '{"trial":{"expiresAt":"2026-12-09T10:00:00Z","warnFrom":"2026-12-07T10:00:00Z","plan":"pilot"}}')
    for label, extra in [
            ('creditState active', {'creditState': 'active', 'creditAllowanceUsd': '7.50'}),
            ('active with a stale reason and date', {'creditState': 'active', 'creditReason': 'monthly_limit', 'creditSuspendedUntil': '2027-01-05T00:00:00Z'}),
            ('an empty creditState', {'creditState': ''}),
            ('an unknown creditState', {'creditState': 'paused'})]:
        check(f'{label}: nothing at all, the same result as without credit', trial({**base, **extra}), plain)
        check(f'{label}: no row beyond the countdown', len(rows(trial({**base, **extra}), '2026-12-02T10:00:00+00:00')), 1)
    check('a standard tenant without credit keys and without expiresAt: no card', trial({'plan': 'standard'}), {'trial': None})

    exhausted = trial({**base, 'creditState': 'suspended', 'creditReason': 'trial_exhausted', 'creditAllowanceUsd': '7.5', **SPEND})
    check('trial_exhausted: the trial keys unchanged, a credit key with state, reason, allowance, no date',
          exhausted, {**plain, 'credit': {'state': 'suspended', 'reason': 'trial_exhausted', 'allowanceUsd': '7.50', 'suspendedUntil': None}})
    got = rows(exhausted, '2026-12-02T10:00:00+00:00')
    check('trial_exhausted: the countdown, then the red credit row', [r['color'] for r in got], ['blue', 'red'])
    check('trial_exhausted: the red row says so', (got[1]['title'], got[1]['icon'], got[1]['description']), (
        "Your trial's LLM credit is used up", 'fa-pause',
        "Agentiko can't answer until the plan is upgraded. The trial included $7.50 of LLM credit. Contact your platform admin to upgrade."))
    check('trial_exhausted: it does not change with the clock', [rows(exhausted, at)[1] for at in ('2026-12-20T00:00:00+00:00',)], [got[1]])
    noallow = trial({**base, 'creditState': 'suspended', 'creditReason': 'trial_exhausted'})
    check('trial_exhausted without an allowance: no sentence about it', rows(noallow, '2026-12-02T10:00:00+00:00')[1]['description'],
          "Agentiko can't answer until the plan is upgraded. Contact your platform admin to upgrade.")

    U = '2027-01-05T00:00:00Z'
    monthly = trial({'plan': 'standard', 'creditState': 'suspended', 'creditReason': 'monthly_limit', 'creditAllowanceUsd': '40',
                     'creditWindowEnd': U, 'creditSuspendedUntil': U, **SPEND})
    check('monthly_limit on a standard tenant (no expiresAt): no trial, a credit key', monthly, {'trial': None, 'credit': {
        'state': 'suspended', 'reason': 'monthly_limit', 'allowanceUsd': '40.00', 'suspendedUntil': U}})
    for label, at, want in [
            ('before the resume time', '2026-12-24T00:00:00+00:00', (
                'Monthly LLM credit used up · resumes {ago:' + U + '}', 'fa-pause', 'orange',
                'The $40.00 monthly allowance renews on {moment:' + U + "}. Until then Agentiko can't answer. Contact your platform admin to upgrade.")),
            ('1 ms before the resume time', '2027-01-04T23:59:59.999+00:00', (
                'Monthly LLM credit used up · resumes {ago:' + U + '}', 'fa-pause', 'orange',
                'The $40.00 monthly allowance renews on {moment:' + U + "}. Until then Agentiko can't answer. Contact your platform admin to upgrade.")),
            ('the resume instant', '2027-01-05T00:00:00+00:00', (
                'Monthly LLM credit renewed', 'fa-rotate-right', 'blue', 'The allowance renewed on {moment:' + U + '}. Reload to use Agentiko again.')),
            ('a week after', '2027-01-12T00:00:00+00:00', (
                'Monthly LLM credit renewed', 'fa-rotate-right', 'blue', 'The allowance renewed on {moment:' + U + '}. Reload to use Agentiko again.'))]:
        got = rows(monthly, at)
        check(f'monthly_limit {label}: only the credit row (no countdown for a standard plan)', len(got), 1)
        row = got[0] if got else {}
        check(f'monthly_limit {label}: name, icon, colour, text', (row.get('title'), row.get('icon'), row.get('color'), row.get('description')), want)
    check('monthly_limit with only creditWindowEnd: the window end is the resume time',
          trial({'creditState': 'suspended', 'creditReason': 'monthly_limit', 'creditWindowEnd': U})['credit']['suspendedUntil'], U)
    nodate = trial({'plan': 'standard', 'creditState': 'suspended', 'creditReason': 'monthly_limit', 'creditAllowanceUsd': '40.00'})
    got = rows(nodate, '2026-12-24T00:00:00+00:00')
    check('monthly_limit without a date: an orange row that names no time', [(r['title'], r['color'], r['description']) for r in got], [(
        'Monthly LLM credit used up', 'orange',
        "The $40.00 monthly allowance is used up. Until it renews Agentiko can't answer. Contact your platform admin to upgrade.")])
    check('...and its wording is the catalog\'s, the literal beside it the fallback, no date invented',
          [(r['descriptionKey'], r['descriptionParams']) for r in got], [('app.dashboard.trial.monthly-used-up', {'hasAmount': 'yes', 'amount': '$40.00', 'admin': 'no'})])
    admin_nodate = dict(nodate, admin=True)
    check('...for an admin the key says so and the literal drops the contact sentence',
          [(r['descriptionParams']['admin'], r['description']) for r in rows(admin_nodate, '2026-12-24T00:00:00+00:00')],
          [('yes', "The $40.00 monthly allowance is used up. Until it renews Agentiko can't answer.")])
    # EVERY SENTENCE IS A CATALOG KEY with its arguments (the literal beside it is the fallback); the time-switch structure lives in the catalog message, the instant is an argument.
    first = rows(out, '2026-12-02T10:00:00+00:00')[0]
    check('the trial strip: title and description by key, the instant and the reader as arguments',
          (first['titleKey'], first['titleParams'], first['descriptionKey'], first['descriptionParams']),
          ('app.dashboard.trial.title', {'end': '2026-12-09T10:00:00Z'}, 'app.dashboard.trial.description', {'end': '2026-12-09T10:00:00Z', 'when': '2026-12-09 10:00 UTC', 'admin': 'no'}))
    check('every row the strip can draw names its catalog keys', sorted({(k) for r in (rows(trial({'creditState': 'suspended', 'creditReason': 'trial_exhausted', 'creditAllowanceUsd': '5'}), '2026-12-01T00:00:00+00:00')
                                                                                      + [first] + rows(monthly, '2026-12-01T00:00:00+00:00') + rows(nodate, '2026-12-01T00:00:00+00:00') + rows(trial({'creditState': 'suspended'}), '2026-12-01T00:00:00+00:00')) for k in (r.get('titleKey'), r.get('descriptionKey')) if k}),
          sorted({'app.dashboard.trial.title', 'app.dashboard.trial.description', 'app.dashboard.trial.credit-exhausted-title', 'app.dashboard.trial.credit-exhausted-desc', 'app.dashboard.trial.credit-monthly-title',
                  'app.dashboard.trial.credit-monthly-desc', 'app.dashboard.trial.credit-monthly-used-up-title', 'app.dashboard.trial.monthly-used-up', 'app.dashboard.trial.credit-generic-title', 'app.dashboard.trial.credit-generic-desc'}))
    check('monthly_limit with a date that is not a time: no date', trial({'creditState': 'suspended', 'creditReason': 'monthly_limit',
          'creditSuspendedUntil': 'soon'})['credit']['suspendedUntil'], None)
    check('a trial_exhausted with a stray date sends none', trial({**base, 'creditState': 'suspended', 'creditReason': 'trial_exhausted',
          'creditSuspendedUntil': U})['credit']['suspendedUntil'], None)
    unknown = trial({'plan': 'standard', 'creditState': 'suspended'})
    check('suspended with no reason: a plain orange notice', [(r['title'], r['color']) for r in rows(unknown, '2026-12-24T00:00:00+00:00')],
          [('LLM credit used up', 'orange')])
    check('an allowance that is not a number is left out', trial({'creditState': 'suspended', 'creditReason': 'trial_exhausted',
          'creditAllowanceUsd': 'lots'})['credit']['allowanceUsd'], None)
    check('the monthly row in Rome and in Los Angeles flips at the same instant', [
        rows(monthly, at, tz)[0]['color'] for at, tz in [('2027-01-04T23:59:59+00:00', 'Europe/Rome'), ('2027-01-05T00:00:01+00:00', 'Europe/Rome'),
                                                          ('2027-01-04T23:59:59+00:00', 'America/Los_Angeles'), ('2027-01-05T00:00:01+00:00', 'America/Los_Angeles')]],
        ['orange', 'blue', 'orange', 'blue'])

    check('only the credit keys reach the output, whatever else the ConfigMap carries',
          [sorted(o['credit']) for o in (exhausted, monthly)], [['allowanceUsd', 'reason', 'state', 'suspendedUntil']] * 2)
    check('the output has only trial and credit at the top', [sorted(o) for o in (exhausted, monthly)], [['credit', 'trial']] * 2)

    # Never spend: not in what the RESTAction sends, not in a word the card writes.
    every = [exhausted, monthly, noallow, nodate, unknown]
    for out in every:
        text = json.dumps([out, rows(out, '2026-12-24T00:00:00+00:00')]).lower()
        check('no spend field or figure anywhere in what is sent or shown', re.findall(r'\b(?:spend\w*|spent\w*)\b|7\.10', text), [])

    # The itemTemplate still reads the same four fields.
    tpl = strip['spec']['widgetData']['itemTemplate']
    check('the Listy reads name, icon, colour and description from the row', (tpl['primaryText'], tpl['icon'], tpl['color'], tpl['description']),
          ('{title}', '{icon}', {'value': '{color}', 'default': 'blue'}, '{description}'))

    for line in failures:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if failures else "ok"}: tenant trial ({len(failures)} failure(s))')
    return min(len(failures), 125)


if __name__ == '__main__':
    sys.exit(main())
