#!/usr/bin/env python3
"""The refusal sentence of a SET of writes stands on the write, not on the action.

A rest action with `ops` is run by the frontend as an ordered set, and a refusal says only what the FAILED WRITE says: its
`errorMessage` / `errorMessageCases` (frontend hooks/runRestOps.ts and runRestSet.ts). The action's own are never read, so a
sentence written there is never shown and the person gets the general notice of the set.

Reported: a set whose action has a refusal sentence while one of its writes has none for every status (no `errorMessage`,
and no `errorMessageCases` entry for every refusal: without a `status`, or `4xx`). A wait (`await`) is not a write.

Every chart is rendered with its ci values, again with every switch that is off turned on, and with the VARIANTS below.
"""
import copy
import glob
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _args
from _chart_values import ci_values_args

WORDS = ('errorMessage', 'errorMessageCases', 'errorMessageKey', 'errorDetails')
# Renders a boolean switch does not reach.
VARIANTS = {'settings-page': [['--set', 'users.accounts=identityProvider']]}


def switches(values, prefix=''):
    for key, value in (values or {}).items():
        if value is False:
            yield prefix + key
        elif isinstance(value, dict):
            yield from switches(value, prefix + key + '.')


def says(write):
    return bool(write.get('errorMessage')) or any(c.get('status') in (None, '4xx') for c in write.get('errorMessageCases') or [])


def findings(docs):
    """-> (sets looked at, {(widget, action id): problem})."""
    looked, problems = set(), {}
    for d in docs:
        data = ((d or {}).get('spec') or {}).get('widgetData') if isinstance(d, dict) else None
        if not isinstance(data, dict):
            continue
        actions = data.get('actions')
        rest = (actions.get('rest') if isinstance(actions, dict) else None) or []
        templated = {t.get('forPath', '') for t in ((d['spec'].get('widgetDataTemplate')) or [])}
        for index, action in enumerate(rest):
            if not action.get('ops'):
                continue
            who = (f'{d.get("kind")}/{d["metadata"]["name"]}', action.get('id'))
            looked.add(who)
            on_action = [w for w in WORDS if action.get(w) or f'actions.rest[{index}].{w}' in templated]
            silent = [op.get('resourceRefId') for i, op in enumerate(action['ops']) if op.get('resourceRefId') and not says(op)
                      and f'actions.rest[{index}].ops[{i}].errorMessage' not in templated]
            if on_action and silent:
                problems[who] = f'{", ".join(on_action)} on the action, never shown; no sentence of its own on the write(s) {", ".join(silent)}'
    return looked, problems


def stage(chart, into):
    """A copy whose Chart.yaml has a version helm accepts: the tree keeps the placeholder the release fills in."""
    copy_ = os.path.join(into, os.path.basename(chart))
    shutil.copytree(chart, copy_)
    path = os.path.join(copy_, 'Chart.yaml')
    with open(path, encoding='utf-8') as f:
        text = f.read()
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text.replace('CHART_VERSION', '0.0.0'))
    return copy_


def render(chart, extra):
    proc = subprocess.run(['helm', 'template', 'c', chart, *ci_values_args(chart), *extra], capture_output=True, text=True, check=False)
    if proc.returncode:
        raise SystemExit(f'lint-set-refusals: helm template {chart} {" ".join(extra)} failed:\n{proc.stderr[-800:]}')
    return list(yaml.safe_load_all(proc.stdout))


def controls():
    doc = lambda action: [{'kind': 'Form', 'metadata': {'name': 'f'}, 'spec': {'widgetData': {'actions': {'rest': [action]}}}}]
    ops = lambda *o: {'id': 'a', 'errorMessage': 'No.', 'ops': list(o)}
    assert findings(doc(ops({'resourceRefId': 'x'})))[1], 'a sentence on the action only must be reported'
    assert findings(doc(ops({'resourceRefId': 'x', 'errorMessage': 'No.'}, {'resourceRefId': 'y'})))[1], 'every write needs its own'
    assert findings(doc(ops({'resourceRefId': 'x', 'errorMessageCases': [{'status': '403'}]})))[1], 'status cases only leave the other statuses silent'
    assert not findings(doc(ops({'resourceRefId': 'x', 'errorMessage': 'No.'}, {'await': {}})))[1], 'a sentence on the write is right; a wait is no write'
    assert not findings(doc(ops({'resourceRefId': 'x', 'errorMessageCases': [{'key': 'k'}]})))[1], 'a case with no status covers every refusal'
    assert not findings(doc(ops({'resourceRefId': 'x', 'errorMessageCases': [{'status': '4xx'}]})))[1], 'a 4xx case is the sentence of every refusal (a 5xx or no answer is the unknown result, said by the frontend)'
    assert not findings(doc({'id': 'a', 'errorMessage': 'No.'}))[1], 'a single write reads the action'
    assert not findings(doc({'id': 'a', 'ops': [{'resourceRefId': 'x'}]}))[1], 'no sentence anywhere loses nothing'


def main():
    _args.check()
    controls()
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm')
    sets, problems = set(), {}
    staging = tempfile.mkdtemp(prefix='lint-set-refusals-')
    for chart in sorted(stage(os.path.dirname(p), staging) for p in glob.glob(os.path.join(root, '*', 'Chart.yaml'))):
        name = os.path.basename(chart)
        values_file = os.path.join(chart, 'values.yaml')
        values = yaml.safe_load(open(values_file, encoding='utf-8')) if os.path.exists(values_file) else {}
        runs = [[]] + copy.deepcopy(VARIANTS.get(name, []))
        on = [a for s in switches(values) for a in ('--set', f'{s}=true')]
        if on:
            runs.append(on)
            runs += [on + v for v in VARIANTS.get(name, [])]
        for extra in runs:
            looked, found = findings(render(chart, extra))
            sets |= {(name, *w) for w in looked}
            problems.update({(name, *w): p for w, p in found.items()})
    shutil.rmtree(staging)
    if len(sets) < 8:
        raise SystemExit(f'lint-set-refusals: only {len(sets)} sets of writes seen: the renders reach less than the charts hold')
    for (chart, widget, action), problem in sorted(problems.items()):
        print(f'FAIL {chart} {widget} action {action}: {problem}')
    if problems:
        print(f'lint-set-refusals: {len(problems)} of {len(sets)} sets lose their refusal sentence')
        return 1
    print(f'lint-set-refusals: {len(sets)} sets of writes, no refusal sentence on the action only')
    return 0


if __name__ == '__main__':
    sys.exit(main())
