#!/usr/bin/env python3
"""Two notes on the composition detail page, over the chart's OWN jq.

  1. A resource with no health signal says so on its own row (the Status cell of the resources table): a muted second line under the tag, a Secret's
     own sentence for a Secret and a general one for every other kind. A resource that does report a state carries none.
  2. The Version row of Built from: how many RELEASED versions of the chart lie between the one this composition runs and the newest in the same catalog
     entry ("1 version behind", "Latest"), and nothing at all when the running version is not among them (never a guess). A pre-release is not released.

Usage: test-composition-detail-notes.py. Needs helm and jq. Exit code = failures.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'compositions-page')
JQ = os.environ.get('JQ', 'jq')


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read().replace('CHART_VERSION', '0.0.0').replace('APP_VERSION', '0.0.0')
        open(meta, 'w', encoding='utf-8').write(text)
        out = subprocess.run(['helm', 'template', 't', copy], capture_output=True, text=True, check=True).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def jq(prog, data):
    proc = subprocess.run([JQ, '-c', prog], input=json.dumps(data), capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr.strip()[:500])
    return json.loads(proc.stdout)


def main():
    docs = render()
    bad = []

    def check(what, got, want):
        if got != want:
            bad.append(what)
            print(f'FAIL {what}:\n  got  {got!r}\n  want {want!r}')

    # 1. the Status cell
    table = next(d for d in docs if d['kind'] == 'Table' and d['metadata']['name'] == 'table-composition-detail-relations')
    rows_prog = next(t['expression'] for t in table['spec']['widgetDataTemplate'] if '$tone' in t['expression']).strip()[2:-1]

    def cell(kind, state):
        rows = jq(rows_prog, {'resources': [{'kind': kind, 'name': 'x', 'state': state, 'stateLabel': 'Label'}]})
        return next(c for c in rows[0] if c['valueKey'] == 'state')
    secret = cell('Secret', 'noReadiness')
    other = cell('ConfigMap', 'noReadiness')
    check('a Secret without a health signal says what that means for a Secret', (secret['secondaryText'], secret['secondaryTextKey']),
          ('Kubernetes Secrets have no Ready condition. Counted as present, not as healthy.', 'app.compositions.resources.no-signal-secret'))
    check('any other kind without one says it in general words, never the Secret sentence', (other['secondaryTextKey'], 'Secret' in other['secondaryText']), ('app.compositions.resources.no-signal', False))
    check('CONTROL: a resource that reports its state has no second line, whatever its kind', [('secondaryText' in cell(k, s)) for k, s in (('Secret', 'healthy'), ('Deployment', 'healthy'), ('Deployment', 'failed'), ('Secret', 'unread'))], [False] * 4)

    # 2. the Version row
    ra = next(d for d in docs if d['kind'] == 'RESTAction' and d['metadata']['name'] == 'composition-detail-catalog')['spec']['filter']
    start = ra.index('| ([ $vers[] | select(type == "object") | ((.version')
    end = ra.index('as $ix', start) + len('as $ix')
    snippet = re.sub(r'\s+', ' ', ra[start:end])
    prog = '. as $in | $in.vers as $vers | $in.st as $st ' + snippet + ' | { latest: ($rel | last // ""), behind: (if $ix == null then null else (($rel | length) - 1 - $ix) end) }'

    def versions(installed, *vs):
        return jq(prog, {'vers': [{'version': v} for v in vs], 'st': {'helmChartVersion': installed}})
    check('one version behind', versions('1.3.0', '1.4.0', '1.3.0', '1.2.0'), {'latest': '1.4.0', 'behind': 1})
    check('Latest is zero behind', versions('1.4.0', '1.4.0', '1.3.0'), {'latest': '1.4.0', 'behind': 0})
    check('numeric order, not text order (1.10.0 is newer than 1.9.0)', versions('1.9.0', '1.9.0', '1.10.0', '1.2.0'), {'latest': '1.10.0', 'behind': 1})
    check('only versions between the two count, however the entry is ordered', versions('1.0.0', '1.3.0', '1.1.0', '1.0.0', '1.2.0'), {'latest': '1.3.0', 'behind': 3})
    check('a pre-release is not released: it neither counts nor is the latest', versions('1.3.0', '1.4.0-rc1', '1.3.0'), {'latest': '1.3.0', 'behind': 0})
    check('CONTROL: no count when the running version is not in the entry, and none without a running version', (versions('9.9.9', '1.4.0', '1.3.0')['behind'], versions('', '1.4.0')['behind']), (None, None))
    check('CONTROL: an entry with no versions has no latest and no count', versions('1.3.0'), {'latest': '', 'behind': None})
    row = next(d for d in docs if d['kind'] == 'Descriptions' and d['metadata']['name'] == 'descriptions-composition-detail-built-from')
    items = next(t['expression'] for t in row['spec']['widgetDataTemplate'] if t['forPath'] == 'items').strip()[2:-1]

    def version_row(behind):
        out = jq(items, {'detail': {'metadata': {'labels': {}}}, 'builtFrom': {'installed': '1.3.0', 'versionsBehind': behind}})
        return next(i for i in out if i['label'] == 'Version')
    check('the row says Latest', (version_row(0)['note'], version_row(0)['noteKey']), ('Latest', 'app.compositions.built-from.latest'))
    check('the row says how many behind, with the count for the plural', (version_row(2)['noteKey'], version_row(2)['noteParams']), ('app.compositions.built-from.versions-behind', {'count': 2}))
    check('CONTROL: no count known, no note', 'note' in version_row(None), False)
    print(f'composition detail notes: {len(bad)} failure(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
