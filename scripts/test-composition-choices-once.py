#!/usr/bin/env python3
"""A picker lists each composition once, whatever number of versions its kind is served at.

A composition kind served at several versions (conversion None) answers a list at EVERY served version with every stored object. A read per served version
listed each composition once per version: the same application four times in the picker, and the picker's cap (500) spent on copies.

The chain is run as snowplow runs it, from REAL answers of an API server (scripts/fixtures/served-versions: a CRD served at four versions, three objects, taken from a
kind cluster): the group's versions, the kinds of each version, the list at each version the stage reads. The iterators and filters are the rendered chart's own.

Cases: the real answer (3 compositions, 4 versions: 3 choices, each once, and the version it names is the highest by numbers); 520 compositions at 4 versions (the cap
spends itself on 500 distinct compositions); one served version (nothing changes); a definition that names an older version of the same kind (still once).
CHART_DIR overrides the chart, so a control runs the same cases over another tree. Needs helm and jq.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
JQ = os.environ.get('JQ', 'jq')
CHART = os.environ.get('SETTINGS_PAGE_DIR', os.path.join(REPO, 'helm', 'settings-page'))
REAL = os.path.join(HERE, 'fixtures', 'served-versions')
failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--set', 'namespace=krateo-settings'], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed:\n{proc.stderr.strip()}')
        docs = [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]
    return next(d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'access-share')['spec']


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()[:500]}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def real(name):
    with open(os.path.join(REAL, name), encoding='utf-8') as fh:
        return json.load(fh)


def pad(n, items):
    """Extra compositions with distinct uids, in every version's list."""
    return items + [{'apiVersion': items[0]['apiVersion'], 'kind': items[0]['kind'], 'metadata': {'name': f'c{i:04d}', 'namespace': 'team-a', 'uid': f'pad-{i}'}} for i in range(n)]


def chain(spec, group, kinds_by_version, lists_by_version, crds, discovery=True):
    """The read as snowplow runs it, over the given answers; returns (the reads made, the final answer's options)."""
    stages = {s['name']: s for s in spec['api']}
    versions = jq(stages['versions']['filter'], {'versions': group})
    kinds = [jq(stages['kinds']['filter'], {'kinds': kinds_by_version[v['version']]}) for v in versions] if discovery else []
    st = stages['allCompositions']
    reads = jq(st['dependsOn']['iterator'], {'crds': crds, 'kinds': kinds})
    # a list at a version the cluster does not serve answers 404: no rows (the step continues on error)
    answers = [jq(st['filter'], {'allCompositions': lists_by_version[r['version']]}) if r['version'] in lists_by_version else [] for r in reads]
    out = jq(spec['filter'], {'crds': crds, 'versions': versions, 'kinds': kinds, 'allCompositions': answers})
    return reads, out['options'], out


spec = render()
group = real('group.json')
versions = [v['version'] for v in group['versions']]
kinds = {v: real(f'kinds-{v}.json') for v in versions}
lists = {v: real(f'list-{v}.json') for v in versions}
assert len(versions) == 4 and all(len(lists[v]['items']) == 3 for v in versions), 'the real answers are a CRD at four versions with three objects'
HIGH = 'v0-2-170'

reads, options, out = chain(spec, group, kinds, lists, [])
check('real answer, four served versions: one read, at the highest version by numbers (170, not 99 by text)', [r['version'] for r in reads], [HIGH])
check('real answer: each composition once, by name', sorted(o['label'] for o in options), ['alpha', 'beta', 'gamma'])
check('real answer: each composition once, by uid', len({o['value'].split('|')[-1] for o in options}), 3)
check('real answer: the version a choice names is the highest', {o['value'].split('|')[0] for o in options}, {f'composition.krateo.io/{HIGH}'})

crds = [{'plural': 'widgets', 'version': 'v0-2-99'}]
reads, options, out = chain(spec, group, kinds, lists, crds)
check('a definition naming an older version of the same kind: still one read', [r['version'] for r in reads], [HIGH])
check('a definition naming an older version: each composition once', sorted(o['label'] for o in options), ['alpha', 'beta', 'gamma'])

# A definition that names a version the cluster does not serve (ahead of discovery, during an update): the kind is read at a served version, so its applications stay.
ahead = [{'plural': 'widgets', 'version': 'v0-2-300'}]
reads, options, out = chain(spec, group, kinds, {v: lists[v] for v in versions}, ahead)
check('a definition ahead of discovery: the read is at the highest SERVED version, not the definition\'s', [r['version'] for r in reads], [HIGH])
check('a definition ahead of discovery: the list stays complete', sorted(o['label'] for o in options), ['alpha', 'beta', 'gamma'])
# Discovery unread (no kinds): the definition's version is what there is, and it is read.
reads, options, out = chain(spec, group, kinds, lists, [{'plural': 'widgets', 'version': 'v0-2-99'}, {'plural': 'widgets', 'version': 'v0-2-97'}], discovery=False)
check('discovery unread: the definition\'s highest version is read', [r['version'] for r in reads], ['v0-2-99'])
# (the choices themselves need discovery's kind for each application, as before; here the point is that the read is made, at a version the definition names)
# A kind discovery lists, beside one it does not (only a definition names it): each by its own source.
reads, options, out = chain(spec, group, kinds, dict(lists, **{'v0-2-5': lists['v0-2-97']}), [{'plural': 'gadgets', 'version': 'v0-2-5'}])
check('a definition naming a kind discovery does not list is read at its own version, beside the listed kind', sorted((r['plural'], r['version']) for r in reads), [('gadgets', 'v0-2-5'), ('widgets', HIGH)])

one_group = {'kind': 'APIGroup', 'name': 'composition.krateo.io', 'versions': [group['versions'][0]]}
only = group['versions'][0]['version']
reads, options, out = chain(spec, one_group, kinds, lists, [])
check('one served version: one read, as before', [r['version'] for r in reads], [only])
check('one served version: each composition once', sorted(o['label'] for o in options), ['alpha', 'beta', 'gamma'])

big = {v: dict(lists[v], items=[dict(i, apiVersion=f'composition.krateo.io/{v}') for i in pad(517, lists[v]['items'])]) for v in versions}
reads, options, out = chain(spec, group, kinds, big, [])
check('520 compositions at four versions: the picker holds its cap of 500, all different', (len(options), len({o['value'].split('|')[-1] for o in options})), (500, 500))

if failures:
    print('FAIL: a picker lists each composition once')
    for f in failures:
        print(' -', f)
    raise SystemExit(1)
print('ok: a picker lists each composition once (0 failures)')
