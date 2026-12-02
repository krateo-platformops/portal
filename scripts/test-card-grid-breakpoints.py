#!/usr/bin/env python3
"""A card grid that is three across on a desktop must not be three across on a phone.

The Blueprints and Marketplace grids are antd List grids (`column: 3`). Without `xs`/`sm`/`md`, antd uses
`column` at every width: at 390px that is three ~110px cards, the name cut to one letter, the version pill
past the card's edge. This renders both charts and asserts every Listy grid with `column` above 1 also
says one column at `xs` (below 576px), at most two at `sm` and `md`, and `column` from `lg`.

Usage: test-card-grid-breakpoints.py
"""
if __name__ == '__main__':
    import _args
    _args.check()
import os
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHARTS = ['blueprints-page', 'marketplace-page']


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', os.path.join(os.path.dirname(HERE), 'helm', chart), copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        for ph in ('CHART_VERSION', 'SOURCE_REF', 'APP_VERSION'):
            text = text.replace(ph, '0.0.0-test')
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if isinstance(d, dict)]


def main():
    failures, checked = [], 0
    for chart in CHARTS:
        for doc in render(chart):
            if doc.get('kind') != 'Listy':
                continue
            grid = (doc['spec'].get('widgetData') or {}).get('grid') or {}
            column = grid.get('column', 1)
            if column <= 1:
                continue
            checked += 1
            name = f"{chart}/{doc['metadata']['name']}"
            if grid.get('xs') != 1:
                failures.append(f'{name}: xs must be 1 (one card per row on a phone), got {grid.get("xs")}')
            for bp in ('sm', 'md'):
                if not 1 <= grid.get(bp, column) <= 2:
                    failures.append(f'{name}: {bp} must be 1 or 2, got {grid.get(bp)}')
            if grid.get('lg') != column:
                failures.append(f'{name}: lg must be {column}, got {grid.get("lg")}')
    if checked < 2:
        failures.append(f'expected to check both multi-column grids, checked {checked}')
    for line in failures:
        print('FAIL', line)
    print(f'{checked} multi-column grids checked, {len(failures)} failures')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
