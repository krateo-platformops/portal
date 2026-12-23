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
nothing is not a clean run. A chart with a ClickHouse stage in any state must also declare, in Chart.yaml annotations,
`krateo.io/requires-krateo-observability: ">= X.Y.Z"` with X.Y.Z at least 0.1.57, the release where clickhouse-portal-endpoint
exists (a chart that also needs a later release, e.g. for a newer grant, declares that one instead): installer
refuses a pin below it, so a portal can't land where the Secret is missing and every ClickHouse widget goes blank.
The component name is krateo-observability (installer-confirmed), not observability or krateo-observability-crds.
A control runs first on planted steps.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import functools
import importlib.util
import os
import re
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


# Pure in its arguments, and called with the same rendered text in every flag state that leaves this chart alone (see
# lint-dangling-refs.py, render_text): computed once per distinct text.
@functools.lru_cache(maxsize=None)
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


FLOOR_KEY = 'krateo.io/requires-krateo-observability'
FLOOR = '>= 0.1.57'
FLOOR_MIN = (0, 1, 57)


def floor_version(value):
    """The X.Y.Z of a '>= X.Y.Z' floor as a tuple, or None for any other shape."""
    m = re.fullmatch(r'>= (\d+)\.(\d+)\.(\d+)', value or '')
    return tuple(int(g) for g in m.groups()) if m else None


def floor_finding(chart, chart_dir, has_clickhouse):
    if not has_clickhouse:
        return []
    try:
        meta = yaml.safe_load(open(os.path.join(chart_dir, 'Chart.yaml'), encoding='utf-8'))
    except OSError as e:
        return [f'{chart}: cannot read Chart.yaml: {e}']
    got = ((meta or {}).get('annotations') or {}).get(FLOOR_KEY)
    v = floor_version(got)
    if v is None or v < FLOOR_MIN:
        return [f'{chart}: has a ClickHouse stage but Chart.yaml annotation {FLOOR_KEY} is {got!r}, want {FLOOR!r} or a later \'>= X.Y.Z\'']
    return []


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
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        for label, ann, has, want in [
            ('a ClickHouse chart with the floor', {FLOOR_KEY: FLOOR}, True, 0),
            ('a ClickHouse chart with no floor', {}, True, 1),
            ('a ClickHouse chart with a lower floor', {FLOOR_KEY: '>= 0.1.56'}, True, 1),
            ('a ClickHouse chart with a later floor', {FLOOR_KEY: '>= 0.1.110'}, True, 0),
            ('a ClickHouse chart with a later minor floor', {FLOOR_KEY: '>= 0.2.0'}, True, 0),
            ('a ClickHouse chart with a floor that is not >= X.Y.Z', {FLOOR_KEY: '0.1.57'}, True, 1),
            ('a ClickHouse chart with the wrong component name', {'krateo.io/requires-observability': FLOOR}, True, 1),
            ('a chart with no ClickHouse stage and no floor', {}, False, 0),
        ]:
            open(os.path.join(d, 'Chart.yaml'), 'w').write(yaml.safe_dump({'annotations': ann}))
            got = len(floor_finding('control', d, has))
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
    with_stages = set()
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
            if n:
                with_stages.add(chart)
        stages = max(stages, most)
    for chart in sorted(with_stages):
        found.update(floor_finding(os.path.basename(chart), chart, True))
    if stages == 0:
        print('lint-clickhouse-reader: FAILED: no ClickHouse stage rendered in any state. A run that checked nothing is not a clean run.')
        return 1
    for f in sorted(found):
        print(f'[FAIL] {f}')
    print(f'lint-clickhouse-reader: {len(dangling.CHARTS)} chart(s), {len(states)} flag state(s), {renders} render(s), '
          f'up to {stages} ClickHouse stage(s) in one state, {len(with_stages)} chart(s) with ClickHouse stages declare the floor, {len(found)} finding(s)')
    return min(len(found), 125)


if __name__ == '__main__':
    sys.exit(main())
