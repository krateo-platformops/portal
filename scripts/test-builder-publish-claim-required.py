#!/usr/bin/env python3
"""builder-publish has no defaults for what a claim must supply, and its example values are not packaged.

WHY. A BuilderPublish claim is a request to commit files to a real git repository. values.yaml used to hold
example values for the per-publish fields (name, builder, branch, target.namespace, target.repo, files). core-provider
stops marking a CRD field `required` when values.yaml already supplies it, so a claim that left out target.repo would
have been accepted and rendered against "example", and one with no files would have committed a placeholder README.
The examples live in ci/ci-values.yaml now, which .helmignore keeps out of the packaged chart.

WHAT THIS CHECKS, rendering the chart as `helm template` does (CHART_VERSION stamped, nothing else changed):
  1. with no values the render FAILS, and the error names every missing field;
  2. with ci/ci-values.yaml it renders, and commits at least one file;
  3. with ci/ci-values.yaml minus ONE field, for each field in turn, it FAILS and the error names that field;
     for `files` the error names `files` and `filesBundle`;
  4. `helm package` of the chart holds no ci/ file;
  5. the same render with `filesBundle` in place of `files` still works (the form's shape is not broken).
Each check runs against a broken copy first (the CONTROLS below) and must fail on it: `target.repo: example` put back
in values.yaml, a placeholder `files` put back, and .helmignore removed. A check whose control passes is not looking.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHART = os.path.join(REPO, 'helm', 'builder-publish')

# field (dotted path in ci-values) -> text the failing render must contain to name it.
REQUIRED = {
    'name': "'name'",
    'builder': "'builder'",
    'branch': "'branch'",
    'target.namespace': "'namespace'",
    'target.repo': "'repo'",
}
FILES_MARKERS = ('`files`', '`filesBundle`')


def stage(tmp, mutate=None):
    dst = os.path.join(tmp, 'builder-publish')
    shutil.copytree(CHART, dst)
    meta = os.path.join(dst, 'Chart.yaml')
    with open(meta, encoding='utf-8') as fh:
        text = fh.read()
    with open(meta, 'w', encoding='utf-8') as fh:
        fh.write(text.replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0'))
    if mutate:
        mutate(dst)
    return dst


def helm_template(chart, values=None):
    cmd = ['helm', 'template', 'r', chart, '--namespace', 'krateo-system']
    if values is not None:
        cmd += ['-f', values]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def without(doc, dotted):
    doc = json.loads(json.dumps(doc))
    node = doc
    *parents, leaf = dotted.split('.')
    for p in parents:
        node = node[p]
    del node[leaf]
    return doc


def write(tmp, name, doc):
    path = os.path.join(tmp, name)
    with open(path, 'w', encoding='utf-8') as fh:
        yaml.safe_dump(doc, fh)
    return path


def check(mutate=None):
    """The failures of the whole check against the chart as it is, or as `mutate` breaks a staged copy of it."""
    fails = []
    with tempfile.TemporaryDirectory() as tmp:
        chart = stage(tmp, mutate)
        ci_path = os.path.join(chart, 'ci', 'ci-values.yaml')
        if not os.path.isfile(ci_path):
            return ['ci/ci-values.yaml is missing: the chart has no values CI can render it with']
        with open(ci_path, encoding='utf-8') as fh:
            ci = yaml.safe_load(fh)

        bare = helm_template(chart)
        if bare.returncode == 0:
            fails.append('1: rendered with no values -- a claim that supplies nothing would be accepted')
        else:
            for field, marker in REQUIRED.items():
                if marker not in bare.stderr:
                    fails.append(f'1: the no-values render does not name {field}: {bare.stderr.strip()[-200:]}')

        full = helm_template(chart, ci_path)
        if full.returncode != 0:
            fails.append(f'2: ci/ci-values.yaml does not render: {full.stderr.strip()[-300:]}')
        elif 'kind: LocalResource' not in full.stdout:
            fails.append('2: ci/ci-values.yaml renders no LocalResource')

        for field, marker in REQUIRED.items():
            got = helm_template(chart, write(tmp, 'minus.yaml', without(ci, field)))
            if got.returncode == 0:
                fails.append(f'3: renders without {field} -- something supplies it by default')
            elif marker not in got.stderr:
                fails.append(f'3: the render without {field} fails but does not name it: {got.stderr.strip()[-200:]}')
        got = helm_template(chart, write(tmp, 'nofiles.yaml', without(ci, 'files')))
        if got.returncode == 0:
            fails.append('3: renders without files -- a placeholder is committed to a real repository')
        elif not all(m in got.stderr for m in FILES_MARKERS):
            fails.append(f'3: the render without files fails but does not name files/filesBundle: {got.stderr.strip()[-200:]}')

        bundle = without(ci, 'files')
        bundle['filesBundle'] = {'README.md': '# example\n'}
        got = helm_template(chart, write(tmp, 'bundle.yaml', bundle))
        if got.returncode != 0 or 'kind: LocalResource' not in got.stdout:
            fails.append(f'5: filesBundle in place of files does not render: {got.stderr.strip()[-200:]}')

        out = os.path.join(tmp, 'out')
        pkg = subprocess.run(['helm', 'package', chart, '-d', out], capture_output=True, text=True, check=False)
        if pkg.returncode != 0:
            fails.append(f'4: helm package failed: {pkg.stderr.strip()[-200:]}')
        else:
            with tarfile.open(os.path.join(out, os.listdir(out)[0])) as tar:
                leaked = [n for n in tar.getnames() if '/ci/' in n or n.endswith('/ci')]
            if leaked:
                fails.append(f'4: the packaged chart holds {leaked}')
    return fails


def set_default(dotted, value):
    """values.yaml gains a default for `dotted` (a comment-free rewrite of the copy; the original is untouched)."""
    def mutate(chart):
        path = os.path.join(chart, 'values.yaml')
        with open(path, encoding='utf-8') as fh:
            doc = yaml.safe_load(fh)
        node = doc
        *parents, leaf = dotted.split('.')
        for p in parents:
            node = node.setdefault(p, {})
        node[leaf] = value
        with open(path, 'w', encoding='utf-8') as fh:
            yaml.safe_dump(doc, fh)
    return mutate


def drop_helmignore(chart):
    os.remove(os.path.join(chart, '.helmignore'))


CONTROLS = [
    ('target.repo: example back in values.yaml', set_default('target.repo', 'example'), 'without target.repo'),
    ('placeholder files back in values.yaml', set_default('files', [{'path': 'README.md', 'content': 'x'}]), 'without files'),
    ('name: example back in values.yaml', set_default('name', 'example'), 'without name'),
    ('.helmignore removed', drop_helmignore, 'packaged chart holds'),
]


def main():
    if shutil.which('helm') is None:
        raise SystemExit('helm is not on PATH')
    problems = []
    for label, mutate, marker in CONTROLS:
        hits = [f for f in check(mutate) if marker in f]
        if not hits:
            problems.append(f'control "{label}": the check did not fail on it -- it is not looking')
        else:
            print(f'ok   control "{label}": fails ({hits[0][:140]})')
    findings = check()
    for f in findings:
        print(f'FAIL {f}')
    if not findings:
        print('ok   builder-publish renders only with a claim, renders with ci/ci-values.yaml, packages without ci/')
    for p in problems:
        print(f'FAIL {p}')
    return len(findings) + len(problems)


if __name__ == '__main__':
    sys.exit(main())
