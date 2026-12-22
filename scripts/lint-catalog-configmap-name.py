#!/usr/bin/env python3
"""lint-catalog-configmap-name — the catalog ConfigMap's name is the same preset in every chart that reads it.

The Marketplace pages read the catalog index from the ConfigMap named by `marketplace.configMapName` (portal and marketplace-page),
and the blueprint onboarding page reads the same ConfigMap for the sandbox step's prerequisites, by its own `catalogConfigMapName`.
Two settings in two charts that must agree are easily forgotten: set apart, the sandbox step cannot find the catalog and says so.
This lint fails when the PRESETS differ. It cannot see a value a platform sets differently through componentValues: that case is
what the page itself says (the catalog "can't be read here", with the ConfigMap's name in the details).

Reads helm/*/values.yaml only. Usage: lint-catalog-configmap-name.py. Exit code = findings. It first runs a control on a changed name.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import os
import sys

import yaml

HELM = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'helm')


def load(chart):
    with open(os.path.join(HELM, chart, 'values.yaml'), encoding='utf-8') as fh:
        return yaml.safe_load(fh) or {}


def names(portal, market, onboarding):
    return {'portal marketplace.configMapName': (portal.get('marketplace') or {}).get('configMapName'),
            'marketplace-page marketplace.configMapName': (market.get('marketplace') or {}).get('configMapName'),
            'blueprint-onboarding-page catalogConfigMapName': onboarding.get('catalogConfigMapName')}


def findings(found):
    out = [f'{k} is not set' for k, v in found.items() if not v]
    if len({v for v in found.values() if v}) > 1:
        out.append('the presets differ: ' + '; '.join(f'{k} = {v!r}' for k, v in found.items()))
    return out


def main():
    found = names(load('portal'), load('marketplace-page'), load('blueprint-onboarding-page'))
    if not findings(dict(found, **{'blueprint-onboarding-page catalogConfigMapName': 'a-different-name'})):
        print('lint-catalog-configmap-name: the control (a changed name) was not caught: the check cannot see')
        return 1
    if findings(dict.fromkeys(found, 'same-name')):
        print('lint-catalog-configmap-name: the control (three equal names) failed')
        return 1
    if not findings(dict(found, **{'portal marketplace.configMapName': None})):
        print('lint-catalog-configmap-name: the control (a missing name) was not caught')
        return 1
    out = findings(found)
    for f in out:
        print('FAIL', f)
    print(f'lint-catalog-configmap-name: {len(found)} presets, {len(out)} finding(s)')
    return len(out)


if __name__ == '__main__':
    sys.exit(main())
