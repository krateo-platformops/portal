#!/usr/bin/env python3
"""test-lint-sentinel — the value the lints put into an empty text field to turn its gate on (lint-dangling-refs.gate_flags, shared by the other lints)
is one the field may hold.

A field whose schema has a `pattern` (a label key, a name) refuses a URL, so the chart did not render and the lints stopped being gates for it. The
rule: the usual sentinel where the field has no pattern or the pattern takes it; otherwise the first fallback word the pattern takes; and when none
fits, no flag at all, said on stderr. The cases below run on charts built in a temporary folder, with a field with a pattern and one without,
a nested one, one nothing fits, and then on every real chart: each flag's value matches its own pattern.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import glob
import importlib.util
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)

import yaml  # noqa: E402

bad = []


def check(what, got, want):
    if got != want:
        bad.append(what)
        print(f'FAIL  {what}: {got!r} != {want!r}')


LABEL = '^$|^([A-Za-z0-9]([-A-Za-z0-9_.]*[A-Za-z0-9])?/)?[A-Za-z0-9]([-A-Za-z0-9_.]*[A-Za-z0-9])?(=([A-Za-z0-9]([-A-Za-z0-9_.]*[A-Za-z0-9])?)?)?$'
SCHEMA = {'properties': {
    'plain': {'type': 'string'},
    'label': {'type': 'string', 'pattern': LABEL},
    'digits': {'type': 'string', 'pattern': '^[0-9]+$'},
    'tenancy': {'properties': {'label': {'type': 'string', 'pattern': LABEL}}},
}}

check('no schema: the usual sentinel', dangling.sentinel_for(None, 'plain'), dangling.SENTINEL)
check('a field without a pattern: the usual sentinel', dangling.sentinel_for(SCHEMA, 'plain'), dangling.SENTINEL)
check('a field the schema does not describe: the usual sentinel', dangling.sentinel_for(SCHEMA, 'unknown'), dangling.SENTINEL)
check('a field with a pattern that refuses a URL: a word that fits', dangling.sentinel_for(SCHEMA, 'label'), 'zzsentinel')
check('a nested field with a pattern', dangling.sentinel_for(SCHEMA, 'tenancy.label'), 'zzsentinel')
check('a field nothing fits: none', dangling.sentinel_for(SCHEMA, 'digits'), None)
check('CONTROL: the label pattern does refuse the usual sentinel', bool(re.search(LABEL, dangling.SENTINEL)), False)

with tempfile.TemporaryDirectory() as tmp:
    open(os.path.join(tmp, 'values.yaml'), 'w').write('plain: ""\nlabel: ""\ndigits: ""\nenabled: false\ntenancy:\n  label: ""\n')
    json.dump(SCHEMA, open(os.path.join(tmp, 'values.schema.json'), 'w'))
    flags = dict(dangling.gate_flags(tmp))
    check('gate_flags: each empty text takes the value that fits, a boolean turns on, the unfit one is left out',
          flags, {'plain': dangling.SENTINEL, 'label': 'zzsentinel', 'enabled': 'true', 'tenancy.label': 'zzsentinel'})

# every real chart: the value of each flag is accepted by its own pattern
repo = os.path.dirname(HERE)
n = 0
for chart in sorted(glob.glob(os.path.join(repo, 'helm', '*'))):
    schema_file = os.path.join(chart, 'values.schema.json')
    schema = json.load(open(schema_file)) if os.path.isfile(schema_file) else None
    for flag, on in dangling.gate_flags(chart):
        node = dangling._schema_node(schema, flag) if schema else None
        n += 1
        if node and node.get('pattern') and on != 'true':
            check(f'{os.path.basename(chart)}: {flag} takes its own sentinel', bool(re.search(node['pattern'], on)), True)
print(f'{"FAILED" if bad else "ok"}: lint sentinel ({len(bad)} failure(s); {n} flag(s) over the real charts)')
sys.exit(1 if bad else 0)
