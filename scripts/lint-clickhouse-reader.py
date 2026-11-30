#!/usr/bin/env python3
"""No RESTAction reads ClickHouse as `default`: every ClickHouse stage names the Secret
clickhouse-portal-endpoint (the read-only user snowplow_reader, krateo-observability 0.1.57+).

WHY. clickhouse-endpoint carries a server-url and nothing else, so snowplow queried ClickHouse as
`default`, which had no password and GRANT ALL. S11 moved all 56 stages to the reader, one RESTAction
first and then the rest. Nothing stops the next RESTAction from copying an old one and bringing the
default login back, and the two Secrets differ by one word in a path nobody reads.

THE RULE, per rendered chart, in every chart and every single-flag state (the render and flag
discovery of lint-dangling-refs.py, as lint-yaml11-booleans.py does): a RESTAction api step fails
when its endpointRef names clickhouse-endpoint, or when it speaks to ClickHouse (a path carrying
`query=` and either `FORMAT` or `default_format`, after percent-decoding) through any endpoint but
clickhouse-portal-endpoint. No chart ships a Secret named clickhouse-endpoint either (the portal's
own copy was removed once nothing read it; a second copy would be a login nobody reads). A render with no ClickHouse stage at all fails too: a run that checked
nothing is not a clean run. A control runs first on planted steps.
"""
import importlib.util
import os
import sys
import urllib.parse

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)

READER = 'clickhouse-portal-endpoint'
DEFAULT = 'clickhouse-endpoint'


def is_clickhouse(step):
    path = urllib.parse.unquote(str(step.get('path') or '')).lower()
    return 'query=' in path and ('format' in path or 'default_format' in path)


def findings_in_step(chart, ra, step):
    ref = (step.get('endpointRef') or {}).get('name')
    where = f'{chart}: RESTAction {ra} step {step.get("name")}'
    if ref == DEFAULT:
        return [f'{where} names {DEFAULT}: ClickHouse would run it as `default`; name {READER}']
    if is_clickhouse(step) and ref != READER:
        return [f'{where} queries ClickHouse through {ref!r}; name {READER}']
    return []


def findings_in(text, chart):
    found, seen = [], 0
    for doc in yaml.safe_load_all(text):
        if isinstance(doc, dict) and doc.get('kind') == 'Secret' and (doc.get('metadata') or {}).get('name') == DEFAULT:
            found.append(f'{chart}: ships a Secret named {DEFAULT}; nothing reads it (every ClickHouse stage names {READER}, which krateo-observability creates)')
        if not isinstance(doc, dict) or doc.get('kind') != 'RESTAction':
            continue
        for step in (doc.get('spec') or {}).get('api') or []:
            if isinstance(step, dict):
                found += findings_in_step(chart, doc['metadata']['name'], step)
                seen += is_clickhouse(step)
    return found, seen


def control():
    q = '/?query=SELECT%201%20FORMAT%20JSON'
    def ra(ref, path):
        return yaml.safe_dump({'kind': 'RESTAction', 'metadata': {'name': 'x'},
                               'spec': {'api': [{'name': 's', 'endpointRef': {'name': ref}, 'path': path}]}})
    problems = []
    for label, text, want in [
        ('the default Secret', ra(DEFAULT, q), 1),
        ('ClickHouse through another Secret', ra('other-endpoint', q), 1),
        ('ClickHouse with no endpointRef name', ra(None, q), 1),
        ('a shipped Secret named clickhouse-endpoint', yaml.safe_dump({'kind': 'Secret', 'metadata': {'name': DEFAULT}}), 1),
        ('a shipped Secret of another name', yaml.safe_dump({'kind': 'Secret', 'metadata': {'name': 'other'}}), 0),
        ('the reader', ra(READER, q), 0),
        ('a non-ClickHouse step on another Secret', ra('blueprint-render-endpoint', '/render'), 0),
    ]:
        got = len(findings_in(text, 'control')[0])
        if got != want:
            problems.append(f'control: {label}: {got} finding(s), want {want}')
    return problems


def main():
    problems = control()
    if problems:
        for p in problems:
            print(f'[FAIL] {p}')
        return len(problems)
    print('[PASS] control: the default Secret and a foreign Secret on a ClickHouse path are found; the reader and a non-ClickHouse step pass')
    if not dangling.CHARTS:
        print('lint-clickhouse-reader: FAILED: discovered ZERO charts. A run that checked nothing is not a clean run.')
        return 1
    states = [('defaults', {})]
    for chart in dangling.CHARTS:
        for flag, on in dangling.gate_flags(chart):
            states.append((f'{os.path.basename(chart)}:{flag}={on}', {chart: [f'{flag}={on}']}))
    found, renders, stages = set(), 0, 0
    for label, overrides in states:
        most = 0
        for chart in dangling.CHARTS:
            text = dangling.render_text(chart, overrides.get(chart, ()))
            if text is None:
                print(f'lint-clickhouse-reader: FAILED: {os.path.basename(chart)} did not render in state {label}')
                return 1
            renders += 1
            f, n = findings_in(text, os.path.basename(chart))
            found.update(f)
            most += n
        stages = max(stages, most)
    if stages == 0:
        print('lint-clickhouse-reader: FAILED: no ClickHouse stage rendered in any state. A run that checked nothing is not a clean run.')
        return 1
    for f in sorted(found):
        print(f'[FAIL] {f}')
    print(f'lint-clickhouse-reader: {len(dangling.CHARTS)} chart(s), {len(states)} flag state(s), {renders} render(s), '
          f'up to {stages} ClickHouse stage(s) in one state, {len(found)} finding(s)')
    return min(len(found), 125)


if __name__ == '__main__':
    sys.exit(main())
