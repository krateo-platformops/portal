#!/usr/bin/env python3
"""A Form notice carries a type the Form's CRD accepts.

WHY. snowplow validates every widget it resolves against the widget's CRD, so a Form whose `notices` hold a `type` the CRD does not
list (the Form takes `info` and `warning`) is refused as a whole: the person gets an error instead of the form and the sentence that
would have explained it. Pictures drawn from a mocked answer never go through that check, so a wrong type survived there.

WHAT THIS CHECKS, over every chart the portal renders (the portal and each page chart, with their defaults, as scripts/test-builder-install.py does): every place a Form's notices can come
from, in EVERY state at once, because it reads the literals the filters can emit and not one run of them:
  - a RESTAction filter or helper text that sets `notices: ...` (the whole expression, to its closing bracket, however many `if`
    branches it has): each `type: "X"` in it;
  - a widgetDataTemplate entry whose forPath is a `notices` path: each `type: "X"` in its expression;
  - a Form widget's static `notices` (widgetData or the CR's own): each item's `type`;
and each X must be a value of notices[].type in the Form CRD. A type that is not a literal is reported too, because this cannot
read what it emits; a pass-through (`.notices // []`) carries no type of its own, its source is checked where it is written. The allowed values are read from the CRD with --crds DIR (a
frontend-crds chart, as `helm pull --untar` leaves it); without it, the values the released CRD (frontend-crds 1.8.237) lists.
Control: the check must flag a notice of type error, and one whose type is not a literal.
WHAT THIS CANNOT TEST: how the type is drawn, and a type computed at run time from data (reported, not read).
Usage: test-form-notice-types.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import glob
import importlib.util
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

RELEASED = {'info', 'warning'}
KEY = re.compile(r'\bnotices\s*:')
TYPE = re.compile(r'\btype\s*:\s*("(?:[^"\\]|\\.)*"|[^,\s}\]]+)')


def allowed_types(crds_dir):
    if not crds_dir:
        return set(RELEASED)
    for path in glob.glob(os.path.join(crds_dir, '**', '*.yaml'), recursive=True):
        for doc in yaml.safe_load_all(open(path)):
            if isinstance(doc, dict) and (doc.get('spec') or {}).get('names', {}).get('kind') == 'Form':
                found = set()
                for version in doc['spec']['versions']:
                    node = version['schema']['openAPIV3Schema']['properties']['spec']['properties']['widgetData']['properties']['notices']
                    found |= set(node['items']['properties']['type']['enum'])
                return found
    raise SystemExit(f'no Form CRD under {crds_dir}')


def region(text, start):
    """The expression after `notices:` at `start`, up to the bracket that closes the object it sits in (or the end)."""
    depth, i, quote = 0, start, None
    while i < len(text):
        c = text[i]
        if quote:
            if c == '\\':
                i += 1
            elif c == quote:
                quote = None
        elif c == '"':
            quote = c
        elif c in '([{':
            depth += 1
        elif c in ')]}':
            if depth == 0:
                break
            depth -= 1
        elif c == ',' and depth == 0:
            break
        elif c == '\n' and depth == 0 and text[start:i].strip():
            nxt = text[i + 1:].lstrip(' ')
            if re.match(r'[A-Za-z_$"]+\s*:', nxt):
                break
        i += 1
    return text[start:i]


def problems_in(label, expr, allowed):
    out = []
    types = TYPE.findall(expr)
    for raw in types:
        value = raw.strip('"')
        if raw.startswith('"') and value in allowed:
            continue
        what = 'which the Form does not accept' if raw.startswith('"') else 'not a literal, which this cannot read'
        out.append(f'{label}: a notice of type {raw}, {what} ({", ".join(sorted(allowed))})')
    return out


def strings(node, where=''):
    if isinstance(node, str):
        yield where, node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from strings(value, f'{where}/{key}')
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from strings(value, f'{where}[{i}]')


def scan_text(label, text, allowed):
    out = []
    for m in KEY.finditer(text):
        expr = region(text, m.end())
        if not expr.strip():
            continue
        out += problems_in(label, expr, allowed)
    return out


def scan_doc(doc, allowed):
    name = f'{doc.get("kind")} {(doc.get("metadata") or {}).get("name")}'
    out = []
    spec = doc.get('spec') or {}
    for where, text in strings(spec):
        out += scan_text(f'{name}{where}', text, allowed)
    for entry in spec.get('widgetDataTemplate') or []:
        if re.search(r'(^|\.)notices(\[|$)', str(entry.get('forPath', ''))):
            out += problems_in(f'{name} forPath {entry["forPath"]}', str(entry.get('expression', '')), allowed)
    if doc.get('kind') == 'Form':
        for i, item in enumerate(((spec.get('widgetData') or {}).get('notices')) or []):
            if isinstance(item, dict) and item.get('type') not in (None, *allowed):
                out.append(f'{name} widgetData.notices[{i}]: type {item.get("type")!r}, which the Form does not accept')
    return out


def main(crds_dir):
    allowed = allowed_types(crds_dir)
    failures = []
    # the control: the check has to see a wrong type and one it cannot read
    seen = scan_text('control', 'notices: [ { type: "error", title: "x" } ]', allowed)
    seen += scan_text('control', 'notices: (if $a then [ { type: $t } ] else [] end)', allowed)
    if len(seen) != 2:
        failures.append(f'control: expected 2 findings on a wrong and an unreadable type, got {seen!r}')
    docs = 0
    for doc in tbi.render_portal_and_pages():
        docs += 1
        failures += scan_doc(doc, allowed)
    for p in dict.fromkeys(failures):
        print(f'FAIL {p}')
    print(f'test-form-notice-types: {docs} rendered documents, {len(failures)} finding(s)')
    return len(failures)


if __name__ == '__main__':
    crds = None
    if '--crds' in sys.argv:
        crds = sys.argv[sys.argv.index('--crds') + 1]
    sys.exit(1 if main(crds) else 0)
