#!/usr/bin/env python3
"""A chart that defaults a top-level `namespace:` either creates that Namespace, or names the release that does.

WHY THIS EXISTS. Every page chart under helm/ whose values.yaml defaults a top-level `namespace:` ships a
templates/namespace.yaml that creates it, except access-requests-page, by design: its namespace is the DATA namespace
owned by the identity-lifecycle release. An installer cannot tell that deliberate omission from a forgotten template,
so the omission is declared in machine-readable form: the chart's Chart.yaml annotation `krateo.io/namespace-owner`
names the owning release.

THE RULE, per chart directory under helm/ whose values.yaml has a top-level `namespace` key. Exactly one of:
  - a template under templates/ renders `kind: Namespace`;
  - Chart.yaml annotations carry a non-empty `krateo.io/namespace-owner`.
Both is an error (two owners), neither is an error (nobody creates it).

Usage: lint-namespace-owner.py [helm-dir]   (default: helm/ beside this script). Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=1)
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ANNOTATION = 'krateo.io/namespace-owner'
NAMESPACE_KIND = re.compile(r'^\s*kind:\s*["\']?Namespace["\']?\s*(#.*)?$', re.M)


def ships_namespace(chart_dir):
    tdir = os.path.join(chart_dir, 'templates')
    for root, _, files in os.walk(tdir):
        for f in sorted(files):
            if f.endswith(('.yaml', '.yml', '.tpl')):
                with open(os.path.join(root, f)) as fh:
                    if NAMESPACE_KIND.search(fh.read()):
                        return True
    return False


def load(path):
    with open(path) as fh:
        return yaml.safe_load(fh) or {}


def check(helm_dir):
    out = []
    for name in sorted(os.listdir(helm_dir)):
        d = os.path.join(helm_dir, name)
        vpath, cpath = os.path.join(d, 'values.yaml'), os.path.join(d, 'Chart.yaml')
        if not (os.path.isfile(vpath) and os.path.isfile(cpath)):
            continue
        if 'namespace' not in (load(vpath) if isinstance(load(vpath), dict) else {}):
            continue
        owner = ((load(cpath).get('annotations') or {}).get(ANNOTATION) or '')
        owner = owner.strip() if isinstance(owner, str) else ''
        ships = ships_namespace(d)
        if ships and owner:
            out.append(f'{name}: ships a Namespace template AND declares {ANNOTATION}: {owner}: two owners; keep one')
        elif not ships and not owner:
            out.append(f'{name}: values.yaml defaults a top-level `namespace` but the chart ships no `kind: Namespace` '
                       f'template and Chart.yaml has no {ANNOTATION} annotation: nothing creates that namespace')
    return out


if __name__ == '__main__':
    helm = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', 'helm')
    findings = check(helm)
    for f in findings:
        print(f'FAIL {f}')
    if not findings:
        print('lint-namespace-owner: every chart with a top-level namespace has exactly one owner')
    sys.exit(min(len(findings), 125))
