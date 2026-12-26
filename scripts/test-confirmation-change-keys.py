#!/usr/bin/env python3
"""Every line a confirmation window lists under `confirmation.changes` carries a catalog key, in every chart.

WHY. The window "Save the theme?" listed "Font size (px): 14 -> 15" in English on an Italian page, because the entries of
`confirmation.changes` in settings-page's theme form wrote only `label`. A text with no `labelKey` shows its English
literal in every language, and nothing else notices (lint-chart-keys looks at the keys a render finds, and this one named none).

THE RULE, over EVERY chart that writes a `changes:` list: the chart is rendered with its defaults (as test-blueprint-waiting-confirm
renders), every widget's `spec.widgetData`, searched at any depth, is walked, and every entry of a `confirmation.changes` list has a
non-empty `labelKey`. With `--catalog DIR` (en.json and it.json of the frontend) the key must also be an entry of both catalogs.
Whether a key stem a template completes itself has a catalog entry is lint-template-keys' rule; this one is about the entry having a key at all.

A control first: an entry with no labelKey, an empty one, and a key in no catalog are each judged red, a good entry green.
Usage: test-confirmation-change-keys.py [--catalog DIR]. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--catalog',))
import glob, json, os, shutil, subprocess, sys, tempfile
import yaml

HERE = os.path.dirname(os.path.abspath(__file__)); REPO = os.path.dirname(HERE)


def entries(node, where):
    """[(where, entry)] for every item of every `confirmation.changes` list found at any depth."""
    out = []
    if isinstance(node, dict):
        c = node.get('confirmation')
        if isinstance(c, dict) and isinstance(c.get('changes'), list):
            out += [(where, e) for e in c['changes']]
        for k, v in node.items():
            out += entries(v, f'{where}.{k}')
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += entries(v, f'{where}[{i}]')
    return out


def judge(items, catalogs):
    bad = []
    for where, e in items:
        key = e.get('labelKey') if isinstance(e, dict) else None
        if not isinstance(key, str) or not key.strip():
            bad.append(f'{where}: the change {e.get("name") if isinstance(e, dict) else e!r} has no labelKey (its label "{e.get("label") if isinstance(e, dict) else ""}" shows in English on every page)')
        elif catalogs and any(key not in c for c in catalogs):
            bad.append(f'{where}: the change {e.get("name")} names labelKey {key}, which is not in the catalog')
    return bad


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, 'c'); shutil.copytree(os.path.join(REPO, 'helm', chart), dst)
        meta = os.path.join(dst, 'Chart.yaml'); text = open(meta).read().replace('CHART_VERSION', '0.0.1'); open(meta, 'w').write(text)
        d = subprocess.run(['helm', 'template', 'rel', dst], capture_output=True, text=True)
    if d.returncode:
        raise SystemExit(f'helm template {chart} failed: {d.stderr[:400]}')
    return [x for x in yaml.safe_load_all(d.stdout) if x]


catalogs = None
if '--catalog' in sys.argv:
    d = sys.argv[sys.argv.index('--catalog') + 1]
    catalogs = [json.load(open(os.path.join(d, f))) for f in ('en.json', 'it.json')]

# control
good = {'name': 'a', 'label': 'A', 'labelKey': 'app.x.a'}
ctrl = [('c', good), ('c', {'name': 'b', 'label': 'B'}), ('c', {'name': 'c', 'label': 'C', 'labelKey': ' '}), ('c', {'name': 'd', 'label': 'D', 'labelKey': 'app.x.none'})]
got = judge(ctrl, [{'app.x.a': 'A'}])
if len(got) != 3 or any('c: the change a' in g for g in got):
    raise SystemExit(f'control failed: {got}')

findings, n, charts = [], 0, []
for chart in sorted(os.listdir(os.path.join(REPO, 'helm'))):
    files = glob.glob(os.path.join(REPO, 'helm', chart, 'templates', '*'))
    if not any('changes:' in open(f, encoding='utf-8').read() for f in files if os.path.isfile(f)):
        continue
    items = []
    for doc in render(chart):
        items += entries(doc.get('spec', {}), f'{chart}/{doc.get("kind")}/{(doc.get("metadata") or {}).get("name")}')
    charts.append(chart); n += len(items)
    findings += judge(items, catalogs)
if not n:
    findings.append('no confirmation.changes entry was found in any rendered chart: the walk reads nothing')
for f in findings:
    print('FAIL:', f)
print(f'test-confirmation-change-keys: {len(charts)} chart(s) ({", ".join(charts)}), {n} entry(ies), {len(findings)} finding(s)'
      + (' (catalog not checked: no --catalog)' if catalogs is None else ''))
sys.exit(min(len(findings), 125))
