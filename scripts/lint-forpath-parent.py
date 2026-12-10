#!/usr/bin/env python3
"""
lint-forpath-parent — a widgetDataTemplate `forPath` into an object the static widgetData does not have.

snowplow writes a computed value with SetNestedValue(widgetData, forPath, value). For a dotted forPath
(`valueStyle.color`) whose parent (`valueStyle`) is ABSENT from the static widgetData, the missing parent is not
created as an object: it is overwritten by the value, so the widget gets `valueStyle: "<the string>"` instead of
`valueStyle: {color: ...}`, and the field is silently lost (or the CR fails its schema). A parent that exists as
an object (even `{}`) is safe. So, over every rendered widget, each forPath with more than one segment
(`a.b`, `a[0].b`) must find its parent in `spec.widgetData`: every segment but the last present, objects for a
key and lists long enough for an index.

`check(docs)` returns the findings, so the lint runs its own controls first. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

PART = re.compile(r'[^.\[\]]+|\[\d+\]')


def parent_missing(widget_data, for_path):
    """None when the parent of `for_path` exists in `widget_data`; else the part of the path that is missing."""
    parts = PART.findall(for_path)
    node = widget_data
    walked = ''
    for part in parts[:-1]:
        if part.startswith('['):
            i = int(part[1:-1])
            if not isinstance(node, list) or i >= len(node):
                return walked + part
            node = node[i]
        else:
            if not isinstance(node, dict) or part not in node:
                return (walked + '.' + part).lstrip('.')
            node = node[part]
        walked += part if part.startswith('[') else '.' + part
    if len(parts) > 1 and not isinstance(node, (dict, list)):
        return walked.lstrip('.')
    return None


def check(docs):
    found = []
    for d in docs:
        if 'widgets.templates' not in d.get('apiVersion', ''):
            continue
        spec = d.get('spec') or {}
        wd = spec.get('widgetData') or {}
        for t in spec.get('widgetDataTemplate') or []:
            fp = t.get('forPath') if isinstance(t, dict) else None
            if not fp or len(PART.findall(fp)) < 2:
                continue
            miss = parent_missing(wd, fp)
            if miss is not None:
                found.append(f"{d['kind']}/{d['metadata']['name']}: forPath {fp!r}: {miss!r} is not in the static widgetData, so snowplow overwrites it with the value")
    return found


def controls():
    doc = lambda wd, fp: [{'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'W', 'metadata': {'name': 'w'},
                           'spec': {'widgetData': wd, 'widgetDataTemplate': [{'forPath': fp, 'expression': '${ 1 }'}]}}]
    assert check(doc({'valueStyle': {}}, 'valueStyle.color')) == [], 'a present parent passes'
    assert len(check(doc({}, 'valueStyle.color'))) == 1, 'an absent parent is reported'
    assert check(doc({'a': {'b': {}}}, 'a.b.c')) == [] and len(check(doc({'a': {}}, 'a.b.c'))) == 1, 'every level is checked'
    assert check(doc({'items': [{}]}, 'items[0].x')) == [] and len(check(doc({'items': []}, 'items[0].x'))) == 1, 'a list index needs the element'
    assert len(check(doc({'a': 'str'}, 'a.b'))) == 1, 'a parent that is a string is reported'
    assert check(doc({}, 'title')) == [], 'a top-level forPath has no parent'


def main():
    controls()
    docs = tbi.render_portal_and_pages()
    findings = check(docs)
    for f in findings:
        print(f'[FAIL] {f}')
    print(f'forPath parents: {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
