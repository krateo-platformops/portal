#!/usr/bin/env python3
"""
test-builder-publish-state — when one file of a publish counts as published, and what a publish says while it does not.

THE RULE. A part is published only if its Ready condition is True for the object's current generation. An earlier
status.targetCommitId stays in place when a later attempt fails, so by itself it proves nothing; no other condition
changes the answer. The three reads of the builders page (blueprint, controller, change requests) use the same
expression, and this runs it, as rendered, with `jq`.

Usage: test-builder-publish-state.py. Exit code = failed checks. JQ=gojq runs the same checks on it.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(HERE, '..', 'helm', 'builders-page')
JQ = os.environ.get('JQ', 'jq')
failures = 0


def expect(what, got, want):
    global failures
    if got != want:
        failures += 1
        print(f'FAIL {what}: got {got!r}, want {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        chart = shutil.copytree(CHART, os.path.join(tmp, 'chart'))
        meta = os.path.join(chart, 'Chart.yaml')
        with open(meta) as fh:
            text = fh.read().replace('CHART_VERSION', '0.0.1')
        with open(meta, 'w') as fh:
            fh.write(text)
        return subprocess.run(['helm', 'template', 'x', chart], check=True, capture_output=True, text=True).stdout


def jq(program, doc):
    out = subprocess.run([JQ, '-c', program], input=json.dumps(doc), check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def part(ready=None, commit='', generation=3, on_condition=None, on_status=None, synced=None, message=''):
    """One LocalResource. Reasons and messages are made up: nothing may depend on them for `published`."""
    conditions = []
    if ready is not None:
        condition = {'type': 'Ready', 'status': ready, 'reason': 'SomeReason', 'message': 'made-up message'}
        if on_condition is not None:
            condition['observedGeneration'] = on_condition
        conditions.append(condition)
    if synced is not None:
        conditions.append({'type': 'Synced', 'status': synced, 'reason': 'OtherReason', 'message': message})
    status = {'conditions': conditions, 'targetCommitId': commit}
    if on_status is not None:
        status['observedGeneration'] = on_status
    return {'metadata': {'generation': generation}, 'status': status}


def main():
    text = render()
    used = re.findall(r'^\s*published: (\(\(\[ \(\.status\.conditions.*),$', text, re.M)
    expect('every LocalResource projection says published', len(used) >= 3, True)
    expect('one expression for all of them', len(set(used)), 1)
    behinds = re.findall(r'^\s*behind: (\(\(\[ \(\.status\.conditions.*),$', text, re.M)
    expect('one expression for "behind" too', (len(behinds) == len(used), len(set(behinds))), (True, 1))
    behind = behinds[0] if behinds else 'false'
    expect('nothing counts a commit id as published', re.findall(r'committed:|select\(\.committed', text), [])
    if not used:
        return
    for what, resource, want in [
        ('Ready True, no generation stated', part(ready='True'), True),
        ('Ready True for the current generation (condition)', part(ready='True', on_condition=3), True),
        ('Ready True for the current generation (status)', part(ready='True', on_status=3), True),
        ('Ready True for an earlier generation (condition)', part(ready='True', on_condition=2), False),
        ('Ready True for an earlier generation (status)', part(ready='True', on_status=2), False),
        ('Ready False beside an old commit id', part(ready='False', commit='0abc'), False),
        ('Ready Unknown beside an old commit id', part(ready='Unknown', commit='0abc'), False),
        ('no Ready condition, a commit id and Synced True', part(commit='0abc', synced='True'), False),
        ('Ready True, another condition False', part(ready='True', synced='False'), True),
    ]:
        expect(what, jq(used[0], resource), want)

    state = re.search(r'def blockingReasons:.*?file: \(\$stop // \$held\) \};', text, re.S)
    expect('the state definition is rendered', state is not None, True)
    if state is None:
        return
    program = state.group(0) + ' publishState'
    expect('no reason is blocking today', 'def blockingReasons: [];' in program, True)
    expect('no message is searched', re.findall(r'syncMsg[^\n]*(contains|test\()', program), [])

    def f(published, synced='', reason='', message='made-up message', behind=False):
        return {'published': published, 'behind': behind, 'synced': synced, 'syncReason': reason, 'syncMsg': message}


    done = f(True, 'True', 'AnyReason')
    for what, files, want in [
        ('all published', [done, done], (2, 2, True, False, False)),
        ('not published, no Synced yet: publishing', [done, f(False)], (1, 2, False, False, False)),
        ('not published, Synced True: publishing', [done, f(False, 'True', 'AnyReason')], (1, 2, False, False, False)),
        ('not published, Synced False: waiting', [done, f(False, 'False', 'AnyReason')], (1, 2, False, False, True)),
        ('a collision in the middle: one refused, one not read yet, still publishing',
         [done, f(False, 'False', 'AnyReason'), f(False)], (1, 3, False, False, False)),
        ('mixed with one Synced True: still publishing', [f(False, 'False'), f(False, 'True')], (0, 2, False, False, False)),
        ('every file refused: waiting', [f(False, 'False'), f(False, 'False')], (0, 2, False, False, True)),
        ('the last one refused: waiting', [done, done, f(False, 'False')], (2, 3, False, False, True)),
        ('Synced False on a published file says nothing', [done, f(True, 'False', 'AnyReason')], (2, 2, True, False, False)),
    ]:
        got = jq(program, files)
        expect(what, (got['n'], got['total'], got['pushed'], got['failed'], got['waiting']), want)
    # "Publish failed" needs a reason that says so. The provider has none today, so the list is filled with a made-up one.
    blocked = program.replace('def blockingReasons: [];', 'def blockingReasons: ["MadeUpBlocked"];')
    for what, files, want in [
        ('a blocking reason: failed, not waiting', [done, f(False, 'False', 'MadeUpBlocked')], (True, False)),
        ('another reason beside it in the list: waiting', [done, f(False, 'False', 'MadeUp')], (False, True)),
        ('a blocking reason on a published file says nothing', [done, f(True, 'False', 'MadeUpBlocked')], (False, False)),
    ]:
        got = jq(blocked, files)
        expect(what, (got['failed'], got['waiting']), want)
    shared(used[0], behind, program)


def shared(published_expr, behind_expr, program):
    """scripts/publish-state-cases.json, the table the frontend's watcher is tested on too. A part that could not be read
    is not among the objects this page lists, so here it stands as a file with no condition."""
    with open(os.path.join(HERE, 'publish-state-cases.json'), encoding='utf-8') as fh:
        cases = json.load(fh)['cases']
    expect('the shared table has its rows', len(cases) >= 24, True)
    for case in cases:
        files = []
        for p in case['parts']:
            conditions = []
            if 'ready' in p:
                condition = {'type': 'Ready', 'status': p['ready'], 'reason': 'MadeUp'}
                if 'readyObserved' in p:
                    condition['observedGeneration'] = p['readyObserved']
                conditions.append(condition)
            if 'synced' in p:
                conditions.append({'type': 'Synced', 'status': p['synced'], 'reason': p.get('reason', 'MadeUp')})
            status = {'conditions': conditions}
            if 'statusObserved' in p:
                status['observedGeneration'] = p['statusObserved']
            obj = {'metadata': {'generation': p.get('generation', 1)}, 'status': status}
            files.append({'published': jq(published_expr, obj), 'behind': jq(behind_expr, obj), 'synced': p.get('synced', ''),
                          'syncReason': p.get('reason', 'MadeUp') if 'synced' in p else '', 'syncMsg': ''})
        run = program.replace('def blockingReasons: [];', f"def blockingReasons: {json.dumps(case.get('blockingReasons', []))};")
        got = jq(run, files)
        state = 'published' if got['pushed'] else 'failed' if got['failed'] else 'waiting' if got['waiting'] else 'publishing'
        expect(f"shared: {case['name']}", (got['n'], state), (case['published'], case['state']))


if __name__ == '__main__':
    main()
    print(f'{failures} failed')
    sys.exit(1 if failures else 0)
