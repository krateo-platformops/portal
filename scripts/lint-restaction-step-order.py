#!/usr/bin/env python3
"""The steps of every RESTAction run in an order a chart can live with (the order itself is in scripts/_step_order.py).

WHY. snowplow runs the steps of a RESTAction as a queue (api/sort.go): the steps without a dependency first, in file order, then each step's
dependents after it. A step that reads the Secret of an endpoint that is not there (clickhouse-portal-endpoint on a platform without
krateo-observability) stops the resolution, and every step after it in THAT order is lost. And a step that reads another step's result without
waiting for it reads nothing, silently.

THE RULES, on every RESTAction of every chart in every single-flag state (the render and flag discovery of lint-dangling-refs.py, plus tenancy.tenantsBy=label,
which is a choice between two values and not a flag):
  (a) no step that is not a ClickHouse step runs after a ClickHouse step (`lost_after_clickhouse`);
  (b) a step that names another step's result (`.name` in its iterator, path, payload, access, userAccessFilter or filter) depends on it, directly or
      through a chain (`unwaited_references`). A reader that runs BEFORE the step it reads is a failure; a reader that only works because the queue
      happens to run the other first is listed as RELIES-ON-ORDER (not yet a failure: the number is for the owner of the rule to rule on).
An endpointRef whose name is computed is listed (the lint cannot tell which Secret it reads) and counts as a finding.

Order among steps that don't depend on each other is stable in snowplow, but no contract; never rely on it.

The number of RESTActions compared is printed, and ZERO is a failure. A control runs first on planted RESTActions: the old shape of settings-users
(a ClickHouse step with no dependency above dependent Kubernetes steps), of observability's reconciliation read, and of the Dashboard's recent changes
(a step that reads a result it does not wait for) are each found, and the right shapes pass.

EXCEPTIONS are a list in this file, each with its reason. There are none.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


dangling = _load('dangling', 'lint-dangling-refs.py')
so = _load('step_order', '_step_order.py')

# (chart, RESTAction) -> why a rule does not apply to this one. A finding listed here is not reported.
EXCEPTIONS = {}


def ch(name, **kw):
    return dict({'name': name, 'endpointRef': {'name': so.CLICKHOUSE_ENDPOINT, 'namespace': 'x'}, 'path': '/?q=1', 'verb': 'GET'}, **kw)


def k8s(name, **kw):
    return dict({'name': name, 'path': '/api/v1/namespaces', 'verb': 'GET'}, **kw)


def control():
    f = []

    def expect(label, got, want):
        if got != want:
            f.append(f'control: {label}: got {got!r}, want {want!r}')
    # settings-users as it was: ClickHouse without a dependency, above Kubernetes steps that depend on grantBindings
    old = [k8s('admin'), k8s('grantBindings'), ch('lastSignin'), k8s('mayDeleteBinding', dependsOn={'name': 'grantBindings'}), k8s('mayDeleteRole', dependsOn={'name': 'grantBindings'})]
    expect('a ClickHouse step with no dependency above dependent Kubernetes steps loses them', so.lost_after_clickhouse(old), ['mayDeleteBinding', 'mayDeleteRole'])
    # observability's reconciliation read as it was: the ClickHouse step (no dependency) runs third, before the dependent comps
    obs_old = [k8s('crds'), k8s('comps', dependsOn={'name': 'crds'}), k8s('sharedVersions'), k8s('sharedKinds', dependsOn={'name': 'sharedVersions'}), ch('last')]
    expect('observability\'s reconciliation read as it was loses comps and sharedKinds', sorted(so.lost_after_clickhouse(obs_old)), ['comps', 'sharedKinds'])
    new = [k8s('admin'), k8s('grantBindings'), k8s('mayDeleteBinding', dependsOn={'name': 'grantBindings'}), k8s('mayDeleteRole', dependsOn={'name': 'grantBindings'}),
           ch('lastSignin', dependsOn={'name': 'mayDeleteRole'})]
    expect('the ClickHouse step waiting for the last Kubernetes step loses nothing', so.lost_after_clickhouse(new), [])
    # first in, first out: the steps that depend on an earlier-running step come first
    expect('the queue order', so.running_order([k8s('a'), k8s('b', dependsOn={'name': 'a'}), k8s('c'), k8s('d', dependsOn={'name': 'c'})]), ['a', 'c', 'b', 'd'])
    # a step that reads a result it does not wait for (the Dashboard's recent changes)
    bad = [k8s('allNamespaces'), k8s('platformNs'), ch('recent', dependsOn={'name': 'allNamespaces', 'iterator': '[ .platformNs[] | {ns: .} ]'})]
    expect('a step reading a result it does not wait for is found', so.unwaited_references(bad), [('recent', 'platformNs', False)])
    chain = [k8s('allNamespaces'), k8s('platformNs', dependsOn={'name': 'allNamespaces'}), ch('recent', dependsOn={'name': 'platformNs', 'iterator': '[ .platformNs[] | {ns: .} ]'})]
    late = [k8s('reader', dependsOn={'name': 'first'}, filter='.second'), k8s('first'), k8s('second', dependsOn={'name': 'first'})]
    expect('a reader that runs before the step it reads is a fault now', so.unwaited_references(late), [('reader', 'second', True)])
    expect('the same read behind a dependency passes', so.unwaited_references(chain), [])
    deep = [k8s('a'), k8s('b', dependsOn={'name': 'a'}), k8s('c', dependsOn={'name': 'b', 'iterator': '[ .a[] ]'})]
    expect('a read of a result two steps up passes (a chain counts)', so.unwaited_references(deep), [])
    expect('a field of another object with the same name as a step is not a read', so.unwaited_references([k8s('items'), k8s('x', filter='.metadata.items')]), [])
    expect('a step\'s own name is not a read of another step', so.unwaited_references([k8s('x', filter='[.x.items[]?]')]), [])
    expect('a computed endpointRef is listed', so.templated_endpoint_refs([dict(ch('t'), endpointRef={'name': '${ .x }'})]), ['t'])
    return f


def findings_in(text, chart):
    found, relies, ras, ch_steps = [], [], 0, 0
    import yaml
    for doc in yaml.safe_load_all(text):
        if not (isinstance(doc, dict) and doc.get('kind') == 'RESTAction'):
            continue
        api = [s for s in ((doc.get('spec') or {}).get('api') or []) if isinstance(s, dict)]
        name = (doc.get('metadata') or {}).get('name')
        ras += 1
        ch_steps += sum(1 for s in api if so.is_clickhouse(s))
        if (chart, name) in EXCEPTIONS:
            continue
        for n in so.lost_after_clickhouse(api):
            found.append(f'{chart}/{name}: step {n} runs after a ClickHouse step (running order {" > ".join(so.running_order(api))}): it is lost where the endpoint Secret is missing')
        for step, other, fault in so.unwaited_references(api):
            if fault:
                found.append(f'{chart}/{name}: step {step} runs BEFORE {other} (running order {" > ".join(so.running_order(api))}) and reads its result: it reads nothing')
            else:
                relies.append(f'{chart}/{name}: step {step} reads the result of {other} without waiting for it (dependsOn); it only works because of the queue order')
        for n in so.templated_endpoint_refs(api):
            found.append(f'{chart}/{name}: step {n} names its endpointRef by an expression: the lint cannot tell which Secret it reads')
    return found, relies, ras, ch_steps


def main():
    problems = control()
    if problems:
        for p in problems:
            print(f'[FAIL] {p}')
        return len(problems)
    print('[PASS] control: a ClickHouse step above dependent Kubernetes steps, an unwaited read and a computed endpointRef are found; the queue order, a chain and the right shapes pass')
    if not dangling.CHARTS:
        print('lint-restaction-step-order: FAILED: discovered ZERO charts. A run that checked nothing is not a clean run.')
        return 1
    states = [('defaults', {})]
    for chart in dangling.CHARTS:
        for flag, on in dangling.gate_flags(chart):
            states.append((f'{os.path.basename(chart)}:{flag}={on}', {chart: [f'{flag}={on}']}))
    # The flag sweep flips booleans and fills empty strings; a choice between two named values is not a flag. tenancy.tenantsBy=label adds the
    # platform stages (platformCrds, platformNs) in front of a page's reads, and the order of the others with them.
    import yaml
    for chart in dangling.CHARTS:
        vals = os.path.join(chart, 'values.yaml')
        if os.path.isfile(vals) and 'tenantsBy' in ((yaml.safe_load(open(vals, encoding='utf-8')) or {}).get('tenancy') or {}):
            states.append((f'{os.path.basename(chart)}:tenancy.tenantsBy=label', {chart: ['tenancy.tenantsBy=label']}))
    found, relies_on, compared, with_ch, seen = set(), set(), 0, 0, set()
    for label, overrides in states:
        for chart in dangling.CHARTS:
            text = dangling.render_text(chart, overrides.get(chart, ()))
            if text is None:
                print(f'lint-restaction-step-order: FAILED: {os.path.basename(chart)} did not render in state {label}')
                return 1
            if (chart, text) in seen:
                continue
            seen.add((chart, text))
            f, rl, ras, chs = findings_in(text, os.path.basename(chart))
            found.update(f)
            relies_on.update(rl)
            compared += ras
            with_ch += chs
    if compared == 0:
        print('lint-restaction-step-order: FAILED: ZERO RESTActions compared. A run that checked nothing is not a clean run.')
        return 1
    if with_ch == 0:
        print('lint-restaction-step-order: FAILED: no ClickHouse step rendered in any state. A run that checked nothing is not a clean run.')
        return 1
    for line in sorted(found):
        print(f'[FAIL] {line}')
    for line in sorted(relies_on):
        print(f'[RELIES-ON-ORDER] {line}')
    print(f'lint-restaction-step-order: {len(relies_on)} read(s) rely on the queue order without a dependsOn (listed above; not yet a failure).')
    print(f'lint-restaction-step-order: {len(dangling.CHARTS)} chart(s), {len(states)} flag state(s), {compared} RESTAction(s) compared (distinct renders), '
          f'{with_ch} ClickHouse step(s), {len(found)} finding(s)')
    return min(len(found), 125)


if __name__ == '__main__':
    sys.exit(main())
