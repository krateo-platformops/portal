#!/usr/bin/env python3
"""A write that sets a field a CRD can drop says so when it was dropped (frontend `verify`, 1.8.216).

The API server answers 200 to a merge-patch whose field the CRD does not know: it prunes the field and keeps the rest. A page that
then says "Request approved on the standard plan" or "Incident closed" is wrong, and nothing on it shows it. These writes set fields
that came to their CRDs after the first version (spec.priorTrialChoice, spec.rejectReason, spec.closed, spec.reanalysis, a kagent
tool's requireApproval, a CompositionDefinition's spec.controller), so each carries `verify`: every leaf the body sets under spec is what the server answered with. When it is
not, the frontend shows a warning (app.common.actions.verify-failed) in place of the success toast.

Checks, on the charts as CI renders them:
  1. each write below carries the one shared expression, and none of them is a shape the frontend refuses `verify` on
     (`ops`, `fanOutPath`, `onEventNavigateTo`);
  2. the expression, run with jq over a body each write sends: true when the server holds the body and adds its own fields
     (a default, a decider), false when any one leaf the body set is missing, false when the answer has no spec at all. A leaf the body
     removes (null) is absent from the answer when it was removed; still being there is the failure.
Uses `helm` and `jq`. Exit code = number of failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)
HELM = os.path.join(HERE, '..', 'helm')

EXPR = ('${ . as $in | [ ($in.json.spec // {}) | paths((type != "object" and type != "array") or . == []) ] '
        '| all(. as $p | (($in.response.spec // {}) | getpath($p)) == ($in.json.spec | getpath($p))) }')

AGENT_SPEC = {'description': 'triage', 'declarative': {'modelConfig': 'default', 'runtime': 'python', 'systemMessage': 'be brief', 'tools': [
    {'type': 'McpServer', 'mcpServer': {'apiGroup': 'kagent.dev', 'kind': 'RemoteMCPServer', 'name': 'k8s', 'toolNames': ['get', 'delete'],
                                        'requireApproval': ['delete']}},
    {'type': 'Agent', 'agent': {'apiGroup': 'kagent.dev', 'kind': 'Agent', 'name': 'helper'}}]}}

# How many actions of a widget send the write; one where not said (the settings form sends the same body from four).
ACTIONS = {'blueprint-controller-settings': 4}

# (chart, kind, widget name, a body spec it sends; None = the action's own literal payload spec)
WRITES = [
    ('portal-agents', 'Form', 'agent-edit', AGENT_SPEC),
    ('incidents-page', 'Form', 'incident-reanalyze-form', {'reanalysis': {'feedback': 'look at the database first'}}),
    ('incidents-page', 'Button', 'incident-detail-close', None),
    ('incidents-page', 'Button', 'incident-rem-close', None),
    ('reviews-page', 'Form', 'review-reject-form', {'decision': {'phase': 'Rejected', 'reason': 'not now'}}),
    ('reviews-page', 'Button', 'review-proposal-record', {'decision': {'phase': 'PrOpen', 'claim': 'orders-db'}}),
    ('access-requests-page', 'Button', 'access-request-review-approve', None),
    ('access-requests-page', 'Button', 'access-request-review-standard', None),
    ('access-requests-page', 'Button', 'access-request-review-new-trial', None),
    ('access-requests-page', 'Form', 'access-request-review-reject', {'decision': 'Rejected', 'rejectReason': 'duplicate'}),
    ('blueprints-page', 'Form', 'blueprint-controller-settings', {'controller': {'pool': 'providers', 'workers': 4, 'scaleToZero': None}}),
    ('blueprints-page', 'Form', 'blueprint-controller-settings', {'controller': {'pool': None, 'scaleToZero': True, 'resyncInterval': '30m'}}),
    ('blueprints-page', 'Form', 'controller-pool-add', {'controller': {'pool': 'providers', 'scaleToZero': None}}),
]


def leaves(node, path=()):
    """Every leaf path of a JSON value (an empty list is a leaf), as the expression walks it."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from leaves(v, path + (k,))
    elif isinstance(node, list) and node:
        for i, v in enumerate(node):
            yield from leaves(v, path + (i,))
    else:
        yield path


def without(node, path):
    out = copy.deepcopy(node)
    target = out
    for step in path[:-1]:
        target = target[step]
    if target[path[-1]] is None:
        target[path[-1]] = 'still there'
    elif isinstance(target, list):
        target.pop(path[-1])
    else:
        del target[path[-1]]
    return out


def no_nulls(node):
    """What a merge patch leaves: a key set to null is removed."""
    if isinstance(node, dict):
        return {k: no_nulls(v) for k, v in node.items() if v is not None}
    return [no_nulls(v) for v in node] if isinstance(node, list) else copy.deepcopy(node)


def with_server_fields(node):
    """What a server adds to what it was sent: a field beside the body's, and one inside every object of a list."""
    out = no_nulls(node)
    out['decidedBy'] = 'admin'

    def walk(n):
        if isinstance(n, list):
            for item in n:
                if isinstance(item, dict):
                    item['defaulted'] = True
                walk(item)
        elif isinstance(n, dict):
            for v in n.values():
                walk(v)
    walk(out)
    return out


def run(program, data):
    try:
        return tbi.jq(program, data)
    except RuntimeError as e:
        return f'error: {e}'


def main():
    failures = []
    rendered = {}
    program = EXPR[2:-1].strip()
    for chart, kind, name, sample in WRITES:
        if chart not in rendered:
            rendered[chart] = tbi.render(os.path.join(HELM, chart))
        docs = [d for d in rendered[chart] if d.get('kind') == kind and (d.get('metadata') or {}).get('name') == name]
        if len(docs) != 1:
            failures.append(f'{chart}: {kind} {name} is rendered {len(docs)} times, want once')
            continue
        rest = (((docs[0].get('spec') or {}).get('widgetData') or {}).get('actions') or {}).get('rest') or []
        verified = [a for a in rest if 'verify' in a]
        label = f'{chart} {kind} {name}'
        want = ACTIONS.get(name, 1)
        if len(verified) != want:
            failures.append(f'{label}: {len(verified)} rest actions carry verify, want {want}')
            continue
        action = verified[0]
        for a in verified:
            if a['verify'] != EXPR:
                failures.append(f'{label}: verify is not the shared expression:\n  {a["verify"]}')
            refused = [k for k in ('ops', 'fanOutPath', 'onEventNavigateTo') if k in a]
            if refused:
                failures.append(f'{label}: verify beside {refused}, which the frontend refuses before sending')
        spec = sample if sample is not None else ((action.get('payload') or {}).get('spec'))
        if not spec:
            failures.append(f'{label}: no body spec to check the expression over')
            continue
        body = {'spec': spec}
        got = run(program, {'json': body, 'response': {'spec': with_server_fields(spec)}})
        if got is not True:
            failures.append(f'{label}: the server held the body and added its own fields, and verify says {got!r}, want true')
        for path in leaves(spec):
            got = run(program, {'json': body, 'response': {'spec': with_server_fields(without(spec, path))}})
            if got is not False:
                failures.append(f'{label}: the server dropped spec.{".".join(map(str, path))}, and verify says {got!r}, want false')
        got = run(program, {'json': body, 'response': {'kind': 'Status'}})
        if got is not False:
            failures.append(f'{label}: an answer with no spec, and verify says {got!r}, want false')
    for f in failures:
        print(f'FAIL {f}')
    print(f'{len(WRITES)} writes, {len(failures)} failures')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
