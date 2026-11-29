#!/usr/bin/env python3
"""
test-theme-keep — release N of the S9 two-release hand-over keeps the live app-theme.

WHAT IT GUARDS. The portal chart stops shipping Theme/app-theme in release N+1, so the Settings >
Platform form is its only writer. Helm reads `helm.sh/resource-policy: keep` from the LIVE object,
so a release that both adds the annotation and removes the template does not save the object: the
annotation has to be on the live object first. Release N therefore ships the template with keep and
nothing else changed. This renders the chart and asserts the annotation, with a control that strips
it and must fail.

Usage: test-theme-keep.py [chart-dir]. Exit code = failed checks.
"""
import copy
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tbi)


def keeps(docs):
    themes = [d for d in docs if d.get('kind') == 'Theme' and d['metadata']['name'] == 'app-theme']
    if len(themes) != 1:
        return f'expected one Theme app-theme, found {len(themes)}'
    ann = themes[0]['metadata'].get('annotations') or {}
    if ann.get('helm.sh/resource-policy') != 'keep':
        return f'app-theme annotations lack helm.sh/resource-policy: keep ({ann})'
    if themes[0]['spec'].get('widgetData') != {}:
        return 'release N must keep widgetData {} (nothing else changes)'
    return None


def main():
    chart = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '..', 'helm', 'portal')
    docs = tbi.render(chart)
    failed = 0
    err = keeps(docs)
    print('app-theme keeps:', 'ok' if err is None else f'FAIL {err}')
    failed += err is not None
    # control: the same check on a chart without the annotation must fail
    broken = copy.deepcopy(docs)
    for d in broken:
        if d.get('kind') == 'Theme':
            d['metadata']['annotations'].pop('helm.sh/resource-policy', None)
    ctl = keeps(broken)
    print('control (annotation stripped) is refused:', 'ok' if ctl else 'FAIL, control passed')
    failed += ctl is None
    sys.exit(failed)


main()
