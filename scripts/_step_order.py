"""The order snowplow runs the steps of a RESTAction in, and what a chart may rely on. Shared by the lints and tests that reason about it
(lint-restaction-step-order.py); a module, not a script.

THE ORDER (snowplow api/sort.go, read in 1.12.98): a queue, first in, first out. All steps without a dependency (`dependsOn` missing, or its
name empty) enter in file order; after a step has run, the steps that depend on it join the END of the queue, among themselves in file order.
So with different dependencies, the step whose dependency ran first comes first.

Order among steps that don't depend on each other is stable in snowplow, but no contract; never rely on it.

TWO THINGS A CHART MUST GET RIGHT, both from that order:
  (a) a step whose endpointRef Secret is missing (clickhouse-portal-endpoint where krateo-observability is not installed) stops the resolution: every
      step after it in the running order is lost. `lost_after_clickhouse` lists the Kubernetes steps that run after a ClickHouse one.
  (b) a step that reads another step's result (`.name` in its iterator, path, payload, access or userAccessFilter, or its filter) must wait for it
      through `dependsOn`, directly or through a chain (one `dependsOn` per step, so a chain). `unwaited_references` lists those that do not, and
      says for each whether it is a FAULT NOW (in the running order the reader runs BEFORE the step it reads, so it reads nothing) or only RELIES ON
      THE ORDER (the reader happens to run after: for instance a dependent step reading an independent one, which is always queued first).
"""
import json
import re

CLICKHOUSE_ENDPOINT = 'clickhouse-portal-endpoint'


def dependency(step):
    return ((step.get('dependsOn') or {}).get('name') or '')


def running_order(api):
    """Names of the steps in the order snowplow runs them (a step whose dependency is not a step of the list never runs)."""
    steps = [s for s in api if isinstance(s, dict) and s.get('name')]
    queue = [s['name'] for s in steps if not dependency(s)]
    order = []
    while queue:
        name = queue.pop(0)
        order.append(name)
        queue += [s['name'] for s in steps if dependency(s) == name and s['name'] not in queue and s['name'] not in order]
    return order


def is_clickhouse(step):
    return ((step.get('endpointRef') or {}).get('name')) == CLICKHOUSE_ENDPOINT


def templated_endpoint_refs(api):
    """Steps whose endpointRef name is computed ({{ }} gone by now, so `${ }`): the lint cannot tell which Secret they read."""
    return [s['name'] for s in api if isinstance(s, dict) and '$' in str((s.get('endpointRef') or {}).get('name') or '')]


def lost_after_clickhouse(api):
    """The steps that run AFTER a ClickHouse step and are not ClickHouse steps themselves (a Kubernetes step, an access step)."""
    by = {s['name']: s for s in api if isinstance(s, dict) and s.get('name')}
    order = running_order(api)
    ch = [i for i, n in enumerate(order) if is_clickhouse(by[n])]
    if not ch:
        return []
    return [n for n in order[ch[0] + 1:] if not is_clickhouse(by[n])]


def _text(step):
    """The parts of a step that can read another step's result, as one string."""
    parts = {k: v for k, v in step.items() if k in ('dependsOn', 'path', 'payload', 'access', 'userAccessFilter', 'filter', 'endpointRef', 'headers')}
    dep = dict(parts.get('dependsOn') or {})
    dep.pop('name', None)  # the dependency itself is the wait, not a read
    parts['dependsOn'] = dep
    return json.dumps(parts, ensure_ascii=False)


def waits_for(api, name):
    """Every step `name` waits for, directly or through a chain."""
    by = {s['name']: s for s in api if isinstance(s, dict) and s.get('name')}
    seen, cur = set(), name
    while cur in by and dependency(by[cur]) and dependency(by[cur]) not in seen:
        cur = dependency(by[cur])
        seen.add(cur)
    return seen


def unwaited_references(api):
    """[(step, other, fault_now)] for a step that names another step's result (`.other`) without waiting for it, directly or through a chain.
    fault_now is True when, in the running order, the reader runs before the step it reads (or the other never runs)."""
    names = [s['name'] for s in api if isinstance(s, dict) and s.get('name')]
    order = running_order(api)
    found = []
    for s in api:
        if not isinstance(s, dict) or not s.get('name'):
            continue
        text = _text(s)
        waits = waits_for(api, s['name'])
        for other in names:
            if other == s['name'] or other in waits:
                continue
            # a jq field access of that name: not a longer identifier, not a field of something else (`.a.other`, `x.other`)
            if re.search(r'(?<![A-Za-z0-9_.$\]\)])\.' + re.escape(other) + r'(?![A-Za-z0-9_-])', text):
                fault = s['name'] not in order or other not in order or order.index(s['name']) < order.index(other)
                found.append((s['name'], other, fault))
    return found
