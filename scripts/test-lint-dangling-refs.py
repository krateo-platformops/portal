#!/usr/bin/env python3
"""lint-dangling-refs, case by case on small inline fixtures (not the real charts).

The lint once pooled widgets and RESTActions into one set, so a Collapse named like the RESTAction its
apiRef named satisfied the ref (dashboard-page 1.x: `dashboard-recent-changes-collapsed`, 404 on fold).
These cases pin that an apiRef resolves against RESTActions only, by (name, namespace), and that the
runtime-owned exemption still holds.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('lint_dangling_refs', os.path.join(HERE, 'lint-dangling-refs.py'))
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)

W = 'widgets.templates.krateo.io/v1beta1'
T = 'templates.krateo.io/v1'


def widget(name, ns, api=None, refs=()):
    spec = {}
    if api:
        spec['apiRef'] = {'name': api[0], 'namespace': api[1]}
    if refs:
        spec['resourcesRefs'] = {'items': [{'apiVersion': W, 'name': n, 'namespace': x} for n, x in refs]}
    return {'kind': 'Collapse', 'apiVersion': W, 'metadata': {'name': name, 'namespace': ns}, 'spec': spec}


def restaction(name, ns):
    return {'kind': 'RESTAction', 'apiVersion': T, 'metadata': {'name': name, 'namespace': ns}, 'spec': {}}


def run(charts):
    """charts: {chart name: [docs]}. Returns (bad, output lines)."""
    defined, restactions, refs = set(), set(), []
    for name, docs in charts.items():
        lint.index_docs(name, docs, defined, restactions, refs)
    bad = lint.unresolved(defined, restactions, refs)
    return bad, lint.describe(bad, defined, restactions)


failures = []


def expect(label, ok):
    print(('ok   ' if ok else 'FAIL ') + label)
    if not ok:
        failures.append(label)


# 1. an apiRef naming only a same-named WIDGET fails, and says it wanted a RESTAction
bad, out = run({'a': [widget('x-collapsed', 'ns', api=('x-collapsed', 'ns'))]})
expect('apiRef satisfied only by a same-named widget fails', len(bad) == 1)
expect('  ... and the message says "(apiRef, a RESTAction)"', any('(apiRef, a RESTAction)' in l for l in out))

# 2. an apiRef naming an existing RESTAction passes
bad, _ = run({'a': [widget('x', 'ns', api=('ra', 'ns')), restaction('ra', 'ns')]})
expect('apiRef to a RESTAction in the same chart passes', bad == [])

# 3. a cross-chart RESTAction resolves by (name, namespace): right ns passes, wrong ns fails
bad, _ = run({'a': [widget('x', 'ns', api=('ra', 'shell'))], 'b': [restaction('ra', 'shell')]})
expect('apiRef to a RESTAction in another chart passes', bad == [])
bad, _ = run({'a': [widget('x', 'ns', api=('ra', 'ns'))], 'b': [restaction('ra', 'shell')]})
expect('same name in the wrong namespace fails', len(bad) == 1)

# resourcesRefs still resolve against widgets (the other half must not regress)
bad, _ = run({'a': [widget('x', 'ns', refs=[('y', 'ns')]), widget('y', 'ns')]})
expect('resourcesRefs to a widget passes', bad == [])
bad, _ = run({'a': [widget('x', 'ns', refs=[('y', 'ns')])]})
expect('resourcesRefs to nothing fails', len(bad) == 1)

# 4. a RUNTIME_OWNED target stays exempt
(name, ns), = list(lint.RUNTIME_OWNED)[:1]
bad, _ = run({'a': [widget('x', 'ns', refs=[(name, ns)])]})
expect('RUNTIME_OWNED ref is exempt', bad == [])

if failures:
    print(f'test-lint-dangling-refs: {len(failures)} case(s) FAILED', file=sys.stderr)
    sys.exit(1)
print('test-lint-dangling-refs: all cases passed')
