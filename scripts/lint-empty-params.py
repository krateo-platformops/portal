#!/usr/bin/env python3
"""
lint-empty-params: every widget must stay valid against its CRD when it is resolved WITHOUT the page's parameters.

WHAT HAPPENED. snowplow prepares widgets ahead of the pages that show them, with no `?name=` and nothing read. Twelve widgets of portal
1.8.319 answered 400 there: a `value: $r.version` that was null, a Button payload that was null, a confirmation with empty words.

WHAT IT DOES. Over every rendered widget that has a widgetDataTemplate, its RESTAction's filter runs with no extras and no step served (what
it answers when nothing is read; `{}` without an apiRef), each expression runs on that answer, the results are written
into the static widgetData as snowplow writes them (null stays null, "" stays ""), and the result is validated against the widget's CRD
(types, required, minLength, minItems, enum, pattern) of the frontend-crds version the chart declares as its floor. An expression that
fails there is a finding too. It is a model: on the cluster the steps do answer, so a widget that fails only on particular read data is not
found here. Needs `helm` and `jq`.

Usage: lint-empty-params.py [CHART ...]   (no argument: all charts). Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=99)
import concurrent.futures
import importlib.util
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi_empty', 'test-builder-install.py')
pinned = _load('pinned_empty', 'lint-pinned-crds.py')
TYPES = {'object': dict, 'array': list, 'string': str, 'boolean': bool, 'integer': int, 'number': (int, float)}


def invalid(value, schema, path):
    """The ways `value` breaks `schema`, the part of OpenAPI the widget CRDs use for what a template can get wrong."""
    if not isinstance(schema, dict):
        return []
    if value is None:
        return [] if schema.get('nullable') or not schema.get('type') else [f'{path}: null, must be {schema["type"]}']
    if schema.get('x-kubernetes-int-or-string'):
        return []
    kind = schema.get('type')
    if kind in TYPES and (not isinstance(value, TYPES[kind]) or (kind in ('integer', 'number') and isinstance(value, bool))):
        return [f'{path}: {type(value).__name__}, must be {kind}']
    bad = []
    if 'enum' in schema and value not in schema['enum']:
        bad.append(f'{path}: {value!r} is not one of {schema["enum"]}')
    if isinstance(value, str):
        if len(value) < schema.get('minLength', 0):
            bad.append(f'{path}: {value!r} is shorter than {schema["minLength"]}')
        if 'pattern' in schema and not re.search(schema['pattern'], value):
            bad.append(f'{path}: {value!r} does not match {schema["pattern"]}')
    if isinstance(value, dict):
        props = schema.get('properties') or {}
        bad += [f'{path}.{k}: required' for k in schema.get('required') or [] if k not in value]
        for k, v in value.items():
            sub = props.get(k, schema.get('additionalProperties'))
            bad += invalid(v, sub, f'{path}.{k}')
    if isinstance(value, list):
        if len(value) < schema.get('minItems', 0):
            bad.append(f'{path}: fewer than {schema["minItems"]} items')
        for i, v in enumerate(value):
            bad += invalid(v, schema.get('items'), f'{path}[{i}]')
    return bad


def check(doc, schema, cache, answer=None):
    """Findings of one widget: its templates over the empty answer `answer`, then the CRD."""
    answer = answer or {}
    key_data = json.dumps(answer, sort_keys=True)
    spec = doc.get('spec') or {}
    data = json.loads(json.dumps(spec.get('widgetData') or {}))
    found = []
    for t in spec.get('widgetDataTemplate') or []:
        fp, e = str(t.get('forPath') or '').lstrip('.'), str(t.get('expression') or '').strip()
        if not fp or not e:
            continue
        if not (e.startswith('${') and e.endswith('}')):
            value = e
        else:
            program = e[2:-1]
            key = (program, key_data)
            if key not in cache:
                try:
                    cache[key] = (tbi.jq(program, answer, empty_ok=True), None)
                except RuntimeError as exc:
                    cache[key] = (None, str(exc).splitlines()[0][:200])
                except ValueError:
                    cache[key] = (None, 'more than one output')
            value, error = cache[key]
            if error:
                found.append(f'{fp}: the expression fails on empty data: {error}')
                continue
        try:
            tbi.set_path(data, fp, json.loads(json.dumps(value)))
        except (IndexError, TypeError, KeyError):
            pass  # a forPath with no static parent: snowplow creates or overwrites it (lint-forpath-parent)
    return found + invalid(data, schema, 'widgetData')


def controls():
    schema = {'type': 'object', 'required': ['title'], 'properties': {'title': {'type': 'string', 'minLength': 1}, 'payload': {'type': 'object'}}}
    w = lambda wd, *t: {'spec': {'widgetData': wd, 'widgetDataTemplate': [{'forPath': p, 'expression': e} for p, e in t]}}
    assert check(w({'title': 'a'}, ('payload', '${ .x // {} }')), schema, {}) == [], 'a fallback passes'
    assert check(w({'title': 'a'}, ('payload', '${ .x }')), schema, {}), 'a null is reported'
    assert check(w({'title': 'a'}, ('title', '${ .x // "" }')), schema, {}), 'a short string is reported'
    assert check(w({}), schema, {}), 'a missing required field is reported'


def main():
    controls()
    charts = sys.argv[1:] or ['portal', *tbi.PAGE_CHARTS]
    helm = os.path.join(os.path.dirname(HERE), 'helm')
    floors = {c: pinned.floor_of(c)[0] for c in charts}
    highest = max((v for v in (pinned.floor_of(c)[0] for c in ['portal', *tbi.PAGE_CHARTS]) if v), key=pinned.vtuple)
    findings, cache, answers, jobs, skipped = [], {}, {}, [], 0
    everything = tbi.Chart(tbi.render_portal_and_pages())
    for chart in charts:
        schemas = pinned.schemas(pinned.unpack(floors[chart] or highest))
        for doc in tbi.render(os.path.join(helm, chart)):
            api = str(doc.get('apiVersion', ''))
            if not api.startswith(pinned.WIDGET_GROUP + '/') or not (doc.get('spec') or {}).get('widgetDataTemplate'):
                continue
            spec = (schemas.get(doc['kind']) or {}).get(api.split('/')[1])
            if not spec:
                continue  # lint-pinned-crds reports an unknown kind
            schema_of = (spec.get('properties') or {}).get('widgetData') or {}
            ref = ((doc['spec'].get('apiRef') or {}).get('name'))
            if ref and ref not in answers:
                try:
                    answers[ref] = tbi.resolve(everything, ref, {}, {})
                except Exception as exc:  # a filter that cannot run on nothing answers nothing
                    # jq has not every function snowplow has: such a widget is counted as not checked, never guessed at
                    print(f'note: RESTAction {ref} cannot be modelled: {str(exc).splitlines()[0][:160]}', file=sys.stderr)
                    answers[ref] = None
            if ref and answers[ref] is None:
                skipped += 1
                continue
            jobs.append((f'{chart}: {doc["kind"]}/{doc["metadata"]["name"]}', doc, schema_of, answers.get(ref)))
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count() or 4) as pool:
        for label, found in zip([j[0] for j in jobs], pool.map(lambda j: check(j[1], j[2], cache, j[3]), jobs)):
            findings += [f'{label}: {f}' for f in found]
    count = len(jobs)
    for f in findings:
        print(f'[FAIL] {f}')
    print(f'empty parameters: {count} widgets with templates checked, {skipped} not checked (their RESTAction needs snowplow\'s own jq), {len(findings)} finding(s)')
    if not count:
        return 1
    return len(findings)


if __name__ == '__main__':
    sys.exit(min(main(), 250))
