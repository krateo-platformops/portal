#!/usr/bin/env python3
"""Controls for lint-access-stage-floors.py, over in-memory charts."""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('floors', os.path.join(here, 'lint-access-stage-floors.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

RA = 'spec:\n  api:\n    - name: review\n      access:\n        - verb: patch\n'
NONE = 'spec:\n  api:\n    - name: read\n      path: /x\n'
COMMENT = '{{/* the step has an\n   access:\n   stage later */}}\nspec: {}\n'
BOTH = 'annotations:\n  krateo.io/requires-snowplow: ">= 1.12.92"\n  krateo.io/requires-snowplow-crd: ">= 1.12.92"\n'
ONLY_CRD = 'annotations:\n  krateo.io/requires-snowplow-crd: ">= 1.12.92"\n'
ONLY_IMG = 'annotations:\n  krateo.io/requires-snowplow: ">= 1.12.92"\n'
LOW = 'annotations:\n  krateo.io/requires-snowplow: ">= 1.12.91"\n  krateo.io/requires-snowplow-crd: ">= 1.12.92"\n'
HIGH = 'annotations:\n  krateo.io/requires-snowplow: ">= 1.13.0"\n  krateo.io/requires-snowplow-crd: ">= 1.12.100"\n'
fail = []


def expect(label, got, want):
    if got != want:
        fail.append(f'{label}: got {got!r}, want {want!r}')


f = m.findings
expect('both floors at 1.12.92: clean', f('c', BOTH, {'a.yaml': RA}), [])
expect('floors above 1.12.92: clean', f('c', HIGH, {'a.yaml': RA}), [])
expect('no access stage: no floor needed', f('c', '', {'a.yaml': NONE}), [])
expect('the word access in a comment is not a stage', f('c', '', {'a.yaml': COMMENT}), [])
expect('the crds floor alone: one finding naming the missing snowplow floor', [('requires-snowplow (' in x) for x in f('c', ONLY_CRD, {'a.yaml': RA})], [True])
expect('the image floor alone: one finding naming the crds floor', [('requires-snowplow-crd (' in x) for x in f('c', ONLY_IMG, {'a.yaml': RA})], [True])
expect('no floors at all: two findings', len(f('c', '', {'a.yaml': RA})), 2)
expect('a floor below 1.12.92: one finding', [('below' in x) for x in f('c', LOW, {'a.yaml': RA})], [True])
if fail:
    print('\n'.join(fail))
    raise SystemExit(1)
print('test-access-stage-floors: 8 checks passed')
