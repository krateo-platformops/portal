#!/usr/bin/env python3
"""dashboard-first-composition-health: no step reads the result of a step that has not run yet.

snowplow runs the steps of a RESTAction first in, first out (scripts/_step_order.py): the steps without a dependency in file order, a dependent step joins the end of
the queue when its dependency has run. `found` reads the compositions the person may see (the focus, which is built from allCompositions AND sharedCompositions)
but depended only on focusKinds, which has no dependency, so it ran BEFORE sharedCompositions and read nothing: a composition shared with the caller by name was
silently missing from the line "which workload is short of its replicas". focusKinds now waits for sharedCompositions (by name, no iterator), so found,
apiresources and resources run after it.

CONTROL: the same RESTAction with focusKinds' dependsOn removed (the old shape) must show the fault, or the test is not looking.
Usage: test-dashboard-first-composition-health-order.py. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _step_order as so  # noqa: E402

CHART = os.path.join(os.path.dirname(HERE), 'helm', 'dashboard-page')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy_dir = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy_dir], check=True)
        meta = os.path.join(copy_dir, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy_dir, '--set', 'namespace=krateo-composition'], capture_output=True, text=True)
        if proc.returncode:
            raise SystemExit('helm template failed: ' + proc.stderr[-600:])
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def main():
    api = next(d for d in render() if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'dashboard-first-composition-health')['spec']['api']
    failures = []
    faults = [(r, o) for r, o, now in so.unwaited_references(api) if now]
    if faults:
        failures.append(f'a step reads the result of a step that runs after it: {faults}')
    order = so.running_order(api)
    if order.index('sharedCompositions') > order.index('found'):
        failures.append(f'found runs before sharedCompositions: {order}')
    by = {s['name']: s for s in api}
    d = by['focusKinds'].get('dependsOn') or {}
    if d.get('name') != 'sharedCompositions' or 'iterator' in d:
        failures.append(f'focusKinds must wait for sharedCompositions by name only (no iterator, an empty one means zero runs): {d}')
    old = copy.deepcopy(api)
    for s in old:
        if s['name'] == 'focusKinds':
            s.pop('dependsOn', None)
    ctl = [(r, o) for r, o, now in so.unwaited_references(old) if now]
    if ('found', 'sharedCompositions') not in ctl:
        failures.append(f'CONTROL: the old order (no wait) must show found reading sharedCompositions before it ran, got {ctl}')
    for f in failures:
        print('FAIL', f)
    print(f'test-dashboard-first-composition-health-order: {len(failures)} failure(s), running order {order}')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
