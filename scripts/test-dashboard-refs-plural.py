#!/usr/bin/env python3
"""Every widget a dashboard-page widget refs is asked for by the plural of its OWN kind.

A ref whose `resource` is the wrong plural (a Flex asked for as `paragraphs`) never loads on a cluster, and a render of one
chart cannot tell: the target exists, under another name. This reads the rendered chart, finds the widget each
`resourcesRefs` item names in this chart, and compares its `resource` with the plural of that widget's kind (the widget CRDs' naming, with the irregular ones listed). Refs to objects another chart owns are not
judged here (lint-dangling-refs follows those)."""
if __name__ == '__main__':
    import _args
    _args.check()
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
WIDGETS = 'widgets.templates.krateo.io'


def render(sets=()):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'dashboard-page')
        shutil.copytree(os.path.join(REPO, 'helm', 'dashboard-page'), dst)
        chart = os.path.join(dst, 'Chart.yaml')
        text = open(chart).read().replace('CHART_VERSION', '0.0.1')
        open(chart, 'w').write(text)
        args = ['helm', 'template', 'dashboard-page', dst]
        for s in sets:
            args += ['--set', s]
        done = subprocess.run(args, capture_output=True, text=True)
        if done.returncode != 0:
            raise SystemExit(f'helm template failed: {done.stderr.strip()[:500]}')
        return [d for d in yaml.safe_load_all(done.stdout) if d]


# The widget CRDs' own irregular plurals (the rest is Kind lower-cased + `s`, `es` after x or s).
IRREGULAR = {'Listy': 'listies', 'Descriptions': 'descriptions', 'Steps': 'steps', 'Tabs': 'tabs', 'Paragraphs': 'paragraphs'}


def plural(kind):
    if kind in IRREGULAR:
        return IRREGULAR[kind]
    low = kind.lower()
    return low + ('es' if low.endswith(('x', 's')) else 's')


def problems(docs):
    kinds = {d['metadata']['name']: d['kind'] for d in docs if str(d.get('apiVersion', '')).startswith(WIDGETS)}
    found = []
    for d in docs:
        for ref in ((d.get('spec') or {}).get('resourcesRefs') or {}).get('items') or []:
            if not str(ref.get('apiVersion', '')).startswith(WIDGETS) or ref.get('name') not in kinds:
                continue
            want = plural(kinds[ref['name']])
            if ref.get('resource') != want:
                found.append(f"{d['kind']}/{d['metadata']['name']}: ref {ref['name']} asks for `{ref.get('resource')}`, it is a {kinds[ref['name']]} (`{want}`)")
    return found, len(kinds)


def main():
    found, n = problems(render())
    for f in found:
        print('FAIL', f)
    print(f'test-dashboard-refs-plural: {n} widgets, {len(found)} wrong plural(s)')
    return len(found)


if __name__ == '__main__':
    sys.exit(main())
