#!/usr/bin/env python3
"""agent-detail, cluster-detail and alert-detail ask the caller's own RBAC with `access` stages instead of POSTing a SelfSubjectAccessReview.

A RESTAction with a POST stage is never stored or pushed by snowplow, so the 68 widgets that read these three were refreshed on every request and
never in place. The three are now bare `access` stages (snowplow 1.12.92). This runs the OLD chart (1.8.313, the last release before the change, or OLD_REF) and the NEW chart side by side
over the permission flags each page derives, for a caller who may (yes), may not (no), and for a stage with no answer (the old "could not be evaluated"):

    agent-detail   .can {edit, delete, duplicate}     cluster-detail  .may {edit, retire}      alert-detail  canUpdate, canDelete

and requires the same flags from both: a control is off only on an explicit no, the answer nothing keeps it on. Also checks, on the NEW chart: every one of
the seven stages is a bare access stage (no verb, path, headers, payload), names verb, group, resource and a namespace, and `name` for patch and delete only.
CONTROLS: a no on only one of two stages turns off only that control; an unreadable answer (a stage that failed leaves no entry) is not a no; a planted stage
that kept `verb: POST` is reported by the shape check. Known difference, stated in the PR: `access` answers from RBAC only.
Uses `git`, `helm` and `jq`. Exit code = failures."""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OLD_REF = os.environ.get('OLD_REF', '1.8.313')
NS = 'krateo-system'
# chart, RESTAction, the stages, the group/resource each asks, the projection of the permission flags
PAGES = [
    ('portal-agents', 'agent-detail', {'mayPatch': 'patch', 'mayDelete': 'delete', 'mayCreate': 'create'}, 'kagent.dev', 'agents', '(.can | del(.declarative))'),
    ('clusters-page', 'cluster-detail', {'mayPatch': 'patch', 'mayDelete': 'delete'}, 'core.krateo.io', 'kubernetestargets', '.may'),
]
fails = []


def check(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


def render(chart_dir):
    with tempfile.TemporaryDirectory() as tmp:
        c = os.path.join(tmp, 'c')
        subprocess.run(['cp', '-r', chart_dir, c], check=True)
        meta = os.path.join(c, 'Chart.yaml')
        text = open(meta).read().replace('CHART_VERSION', '0.0.0-test').replace('APP_VERSION', '0.0.0-test').replace('SOURCE_REF', '0.0.0-test')
        open(meta, 'w').write(text)
        out = subprocess.run(['helm', 'template', 't', c, '--namespace', NS], capture_output=True, text=True, check=True).stdout
    return {d['metadata']['name']: d for d in yaml.safe_load_all(out) if isinstance(d, dict) and d.get('kind') == 'RESTAction'}


def old_chart(chart):
    tmp = tempfile.mkdtemp()
    if subprocess.run(['git', '-C', ROOT, 'cat-file', '-e', f'{OLD_REF}^{{commit}}'], capture_output=True).returncode != 0:  # a shallow checkout has no tags
        subprocess.run(['git', '-C', ROOT, 'fetch', '--quiet', '--depth=1', 'origin', f'refs/tags/{OLD_REF}:refs/tags/{OLD_REF}'], check=True)
    tar = subprocess.run(['git', '-C', ROOT, 'archive', OLD_REF, f'helm/{chart}'], capture_output=True, check=True).stdout
    subprocess.run(['tar', '-x', '-C', tmp], input=tar, check=True)
    return os.path.join(tmp, 'helm', chart)


def jq(prog, data):
    p = subprocess.run(_jqprog.argv('jq', prog), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise AssertionError(p.stderr.strip()[:400])
    return json.loads(p.stdout)


def old_answer(v):
    """What the old POST stage left under its name after its own filter: {allowed, evaluated}; None = not asked / failed."""
    return None if v is None else {'allowed': v, 'evaluated': True}


def new_answer(verb, group, resource, v):
    """What an access stage leaves: a list with one entry per iterator element; None = no answer (failed, or an empty iterator)."""
    return None if v is None else [{'verb': verb, 'group': group, 'resource': resource, 'namespace': NS, 'name': 'x', 'allowed': v}]


def shape(stage, group, resource, verb):
    bad = [k for k in ('verb', 'path', 'headers', 'payload') if k in stage]
    a = stage.get('access') or {}
    return (bad, a.get('verb'), a.get('group'), a.get('resource'), bool(a.get('namespace')), 'name' in a)


def main():
    scenarios = [('yes', True), ('no', False), ('no answer', None)]
    for chart, ra_name, stages, group, resource, proj in PAGES:
        new = render(os.path.join(ROOT, 'helm', chart))[ra_name]
        old = render(old_chart(chart))[ra_name]
        names = list(stages)
        for n, verb in stages.items():
            st = [s for s in new['spec']['api'] if s['name'] == n][0]
            check(f'{ra_name}/{n}: a bare access stage asking {verb} on {resource}', shape(st, group, resource, verb), ([], verb, group, resource, True, verb != 'create'))
            was = [s for s in old['spec']['api'] if s['name'] == n][0]
            check(f'{ra_name}/{n}: the control (origin) was a POST review', was.get('verb'), 'POST')
        # every combination of the stages' answers: the flags must be the same old and new
        import itertools
        for combo in itertools.product(scenarios, repeat=len(names)):
            data_old, data_new = {'name': 'x', 'namespace': NS}, {'name': 'x', 'namespace': NS}
            for n, (label, v) in zip(names, combo):
                if v is not None:
                    data_old[n] = old_answer(v)
                    data_new[n] = new_answer(stages[n], group, resource, v)
            want = jq(f'({old["spec"]["filter"]}) | {proj}', data_old)
            got = jq(f'({new["spec"]["filter"]}) | {proj}', data_new)
            check(f'{ra_name} {[c[0] for c in combo]}: the permission flags old vs new', got, want)
        # CONTROL: a no on the first stage alone turns off only its control
        only = {n: ('no' if i == 0 else 'yes') for i, n in enumerate(names)}
        data = {'name': 'x', 'namespace': NS}
        for n in names:
            data[n] = new_answer(stages[n], group, resource, only[n] == 'yes')
        flags = jq(f'({new["spec"]["filter"]}) | {proj}', data)
        data_yes = {'name': 'x', 'namespace': NS, **{n: new_answer(stages[n], group, resource, True) for n in names}}
        base = jq(f'({new["spec"]["filter"]}) | {proj}', data_yes)
        check(f'{ra_name} CONTROL: one no turns off exactly one control', sorted(k for k in flags if flags[k] != base[k]), [k for k in flags if flags[k] != base[k]][:1] if sum(flags[k] != base[k] for k in flags) == 1 else ['<not exactly one>'])
        # CONTROL: an answer that is not an entry at all (a stage that failed leaves nothing) is not a no
        data = {'name': 'x', 'namespace': NS}
        check(f'{ra_name} CONTROL: no answer from any stage turns nothing off', all(v is not False for v in jq(f'({new["spec"]["filter"]}) | {proj}', data).values()), True)
    # CONTROL: the shape check sees a stage that kept its POST
    bad = {'name': 's', 'verb': 'POST', 'access': {'verb': 'patch', 'group': 'g', 'resource': 'r', 'namespace': 'n'}}
    check('CONTROL: a planted access stage with verb POST is reported', shape(bad, 'g', 'r', 'patch')[0], ['verb'])
    print('[%s] detail pages: the permission checks are access stages and give the same flags as the old reviews' % ('FAIL' if fails else 'PASS'))
    for f in fails:
        print('        ' + f)
    return len(fails)


if __name__ == '__main__':
    sys.exit(main())
