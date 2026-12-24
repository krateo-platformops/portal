#!/usr/bin/env python3
"""The steps of the RESTActions that read another step's result say so with `dependsOn`: any order that respects the dependencies gives the same result.

snowplow runs the steps of a RESTAction one after another, the steps without a dependency first and in file order (scripts/_step_order.py), and says it is
not a promise. A step that names another step's result (`.name`) without waiting for it, directly or through a chain, reads nothing when the other happens to run
later. The charts below used to rely on the queue for that; each read now waits, so the order is stated.

WHAT THIS DOES. For each RESTAction below, in every state the charts are rendered in, it draws SAMPLES random orders that respect every `dependsOn` (a random
topological order: which of the independent steps goes first is the thing that may change), and requires that in each of them every step that reads another step's
result runs after it. It also requires `unwaited_references` (the same fact without sampling) to be empty. The orders are seeded, so a failure repeats.

CONTROL. The old shapes, planted: the audit access stages without the wait of `allNamespaces` for `namespaces`, and the install form's `compdefs` without the wait for
the catalog sources. Each must fail in at least one drawn order, or the sampling is not looking. The same test run on the tree before this change must be red (the
RESTActions are rendered from the chart in the tree).

Usage: test-step-order-stated.py. Exit code = number of failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import importlib.util
import os
import random
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _step_order as so  # noqa: E402

SAMPLES = 40
SEED = 20261224

# RESTActions whose reads are stated. A name is checked in whichever chart renders it.
TARGETS = {
    # the audit access stages: allNamespaces waits for namespaces
    'audit-facets', 'audit-recent-by-resource', 'audit-record', 'audit-records', 'audit-unknown-sources', 'composition-audit', 'dashboard-recent-changes',
    'settings-brand-audit', 'settings-language-audit', 'settings-theme-audit',
    # foundShared waits for found
    'composition-detail', 'composition-detail-catalog', 'composition-editdef', 'composition-events', 'composition-reconcile-perf', 'composition-resources',
    'composition-values',
    # the shared composition reads wait for the list read, which waits for the definitions
    'dashboard-first-composition-health', 'dashboard-first-creates', 'dashboard-guide', 'dashboard-inbox', 'dashboard-layout', 'dashboard-pin-options',
    'dashboard-pinned', 'dashboard-returning', 'dashboard-tenants', 'compositions-list', 'global-search', 'obs-reconciliation', 'access-share',
    # the catalog sources are chained
    'marketplace-detail', 'blueprint-install-formdef',
    # gatewayAccess, agents, catalog
    'agents-cost',
}


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def readers(api):
    """[(reader, other)]: every step that names another step's result, whether or not it waits for it (the textual rule of _step_order)."""
    names = [s['name'] for s in api if isinstance(s, dict) and s.get('name')]
    bare = []
    for s in api:
        if not isinstance(s, dict) or not s.get('name'):
            continue
        no_wait = copy.deepcopy(s)
        no_wait.pop('dependsOn', None)
        # the same text with no dependency: every reference shows up as unwaited against an empty chain
        for r, o, _ in so.unwaited_references([no_wait] + [{'name': n} for n in names if n != s['name']]):
            bare.append((r, o))
    return bare


def topological_orders(api, rng, n):
    """n random orders of the steps that respect every dependsOn (a step whose dependency is not in the list never runs and is left out)."""
    by = {s['name']: s for s in api if isinstance(s, dict) and s.get('name')}
    deps = {k: so.dependency(v) for k, v in by.items()}
    out = []
    for _ in range(n):
        done, order = set(), []
        pending = [k for k in by]
        while True:
            ready = [k for k in pending if k not in done and (not deps[k] or deps[k] in done)]
            if not ready:
                break
            pick = rng.choice(ready)
            done.add(pick)
            order.append(pick)
        out.append(order)
    return out


def violations(api, rng):
    """The (reader, other) pairs that some drawn order runs the wrong way round, plus the unwaited references (the same fact, no sampling)."""
    bad = {(r, o) for r, o, _ in so.unwaited_references(api)}
    pairs = readers(api)
    for order in topological_orders(api, rng, SAMPLES):
        pos = {n: i for i, n in enumerate(order)}
        for r, o in pairs:
            if r in pos and (o not in pos or pos[r] < pos[o]):
                bad.add((r, o))
    return sorted(bad)


def resolve_model(api, failing):
    """snowplow's resolveStages, as a model (resolve.go, runStage): the steps run one after another in an order that respects dependsOn (the dependency is a NAME,
    sort.go; whether the read succeeded plays no part), and a step that fails with continueOnError leaves its errorKey and the resolution goes on; one without it
    stops the resolution. Returns (steps that ran, errorKeys left, stopped)."""
    by = {s['name']: s for s in api if isinstance(s, dict) and s.get('name')}
    ran, errors = [], []
    for name in so.running_order(api):
        if name in failing:
            if not by[name].get('continueOnError'):
                return ran, errors, True
            errors.append(by[name].get('errorKey'))
            continue
        ran.append(name)
    return ran, errors, False


def lost_for_nothing(api):
    """[(endpoint stage, steps)]: the steps that run after a stage with a (non-computed) endpointRef and do not wait for it, directly or through a chain."""
    by = {x['name']: x for x in api if isinstance(x, dict) and x.get('name')}
    order = so.running_order(api)
    out = []
    for n in order:
        ep = (by[n].get('endpointRef') or {}).get('name') or ''
        if ep and '$' not in ep:
            lost = [m for m in order[order.index(n) + 1:] if n not in so.waits_for(api, m) and not (by[m].get('endpointRef') or {}).get('name')]
            if lost:
                out.append((n, lost))
    return out


def restactions(text):
    return [d for d in yaml.safe_load_all(text) if isinstance(d, dict) and d.get('kind') == 'RESTAction']


def main():
    dangling = load('dangling', 'lint-dangling-refs.py')
    failures = []
    rng = random.Random(SEED)
    states = [('defaults', {})]
    for chart in dangling.CHARTS:
        for flag, on in dangling.gate_flags(chart):
            states.append((f'{os.path.basename(chart)}:{flag}={on}', {chart: [f'{flag}={on}']}))
        vals = os.path.join(chart, 'values.yaml')
        if os.path.isfile(vals) and 'tenantsBy' in ((yaml.safe_load(open(vals, encoding='utf-8')) or {}).get('tenancy') or {}):
            states.append((f'{os.path.basename(chart)}:tenancy.tenantsBy=label', {chart: ['tenancy.tenantsBy=label']}))
    seen, checked, names, shapes = set(), 0, set(), {}
    for label, overrides in states:
        for chart in dangling.CHARTS:
            text = dangling.render_text(chart, overrides.get(chart, ()))
            if text is None:
                failures.append(f'{os.path.basename(chart)} did not render in state {label}')
                continue
            if (chart, text) in seen:
                continue
            seen.add((chart, text))
            for ra in restactions(text):
                name = ra['metadata']['name']
                if name not in TARGETS:
                    continue
                api = [s for s in ((ra.get('spec') or {}).get('api') or []) if isinstance(s, dict)]
                checked += 1
                names.add(name)
                shapes.setdefault(name, api)
                for r, o in violations(api, rng):
                    failures.append(f'{os.path.basename(chart)}/{name} ({label}): {r} reads {o}, and an order that respects the dependencies runs {r} first')
    if checked == 0:
        failures.append('ZERO RESTActions checked: a run that checked nothing is not a clean run')
    missing = sorted(TARGETS - names)
    if missing:
        failures.append(f'RESTActions named here and rendered nowhere (renamed? update the list): {missing}')

    # THE SECOND KIND OF FAILURE: a stage whose endpointRef cannot be resolved (its Secret is missing) ends the whole run whatever continueOnError says, and every
    # stage after it is missing from the answer. The catalog sources of the marketplace RESTActions are such stages (catalogLive reads the blueprints endpoint even
    # in the default state), so what runs after one must be what reads it: a step that does not wait for the endpoint stage, in the running order after it, is lost
    # for nothing. Here: none, in the default state.
    for name in ('marketplace-detail', 'blueprint-install-formdef', 'composition-detail-catalog', 'dashboard-first-creates'):
        api = shapes.get(name)
        if api:
            for stage, lost in lost_for_nothing(api):
                failures.append(f'{name}: {stage} reads an endpoint; if its Secret is missing the run ends there and {lost} (which do not wait for it) are lost with it')
            old = copy.deepcopy(api)
            for x in old:
                if x['name'] in ('compdefs', 'catalogLive'):
                    x.pop('dependsOn', None)
            if not lost_for_nothing(old):
                failures.append(f'CONTROL: {name} without the waits of compdefs and catalogLive must show steps lost for nothing after an endpoint stage')

    # CONTROL: the old shapes, planted, must be seen
    audit = shapes.get('audit-records')
    if audit:
        old = copy.deepcopy(audit)
        for s in old:
            if s['name'] == 'allNamespaces':
                s.pop('dependsOn', None)
        if not violations(old, random.Random(SEED)):
            failures.append('CONTROL: audit-records without the wait of allNamespaces for namespaces must show a read that can run first')
    form = shapes.get('blueprint-install-formdef')
    if form:
        old = copy.deepcopy(form)
        for s in old:
            if s['name'] == 'compdefs':
                s.pop('dependsOn', None)
        if not violations(old, random.Random(SEED)):
            failures.append('CONTROL: the install form without the wait of compdefs for the catalog sources must show a read that can run first')
    # THE CHAIN OF CATALOG SOURCES: the first source failing (or timing out) leaves its error and the others are still read, as when they were independent.
    for name in ('marketplace-detail', 'blueprint-install-formdef'):
        api = shapes.get(name)
        if not api:
            continue
        sources = [n for n in ('catalog', 'catalogLive', 'registryIndex', 'operators') if any(x['name'] == n for x in api)]
        by = {x['name']: x for x in api}
        for n in sources:
            if not by[n].get('continueOnError') or not by[n].get('errorKey'):
                failures.append(f'{name}: the source {n} must carry continueOnError and an errorKey, or a failing source would stop the steps that wait for it')
        everything = so.running_order(api)
        for n in sources:
            ran, errors, stopped = resolve_model(api, {n})
            others = [x for x in everything if x != n]
            if stopped or ran != others:
                failures.append(f'{name}: with {n} failing the resolution must go on and read every other step, got stopped={stopped}, missing {sorted(set(others) - set(ran))}')
            if errors != [by[n].get('errorKey')]:
                failures.append(f'{name}: with {n} failing its error {by[n].get("errorKey")!r} must be named, got {errors}')
        # CONTROL: a source without continueOnError does stop it
        broken = copy.deepcopy(api)
        for x in broken:
            if x['name'] == sources[0]:
                x.pop('continueOnError', None)
        if not resolve_model(broken, {sources[0]})[2]:
            failures.append('CONTROL: a source without continueOnError that fails must stop the model')
    for f in failures:
        print('FAIL', f)
    print(f'test-step-order-stated: {checked} RESTAction renders checked ({len(names)} RESTActions, {SAMPLES} orders each), {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
