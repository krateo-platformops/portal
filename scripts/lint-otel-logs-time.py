#!/usr/bin/env python3
"""Every read of otel_logs with a period names both time columns, `Timestamp` and `TimestampTime`, with the same bounds.

otel_logs has two layouts in the field. An earlier collector created it PARTITION BY toDate(TimestampTime) with TimestampTime in the
sorting key; krateo-observability creates it PARTITION BY toDate(Timestamp), sorted by toStartOfFiveMinutes(Timestamp) first. Each
finds the rows of a period best by its own column: a query that names one of them reads more than its period asks for on the other
layout, for "1 hour" up to the whole day so far, and on a busy platform that costs time the page does not have.

The check renders each chart that reads otel_logs and looks at every query in it, URL-decoded, SELECT by SELECT. Where a SELECT
reads FROM otel_logs, each bound it puts on one of the two columns (from below or from above) it puts on the other too. A bound is
`now() - INTERVAL <period>`, `toDateTime(<value>)` or `<name> +/- INTERVAL <period>`; anything else is a finding, so that a new form
is looked at and not passed over. A read with no period is allowed. A query built in jq from a column NAME (`column:
"TimestampTime"`, alerts-page's signal) must carry a `Timestamp >=` condition beside it; test-alert-signal.py reads the query.

Usage: lint-otel-logs-time.py [--root DIR]. Needs helm. Exit code = findings.
"""
import argparse
import glob
import os
import re
import subprocess
import sys
import tempfile
from urllib.parse import unquote

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOUND = (r'(?:now\(\)\s*-\s*INTERVAL\s+(?:\d+\s+[A-Za-z]+|"\s*\+\s*\$\w+)'
         r'|toDateTime\("\s*\+\s*\(\.\w+\s*\|\s*@uri\)\s*\+\s*"\)'
         r'|\w+\s*[+-]\s*INTERVAL\s+\d+\s+[A-Za-z]+)')
COMPARED = re.compile(r'\b(Timestamp|TimestampTime)\b\s*(>=|>|<=|<|=|BETWEEN\b)')
BOUNDED = re.compile(r'\b(Timestamp|TimestampTime)\b\s*(>=|>|<=|<)\s*(' + BOUND + r')')


def findings(query):
    """What is wrong with one query text (decoded or not)."""
    out = []
    for select in re.split(r'(?i)\bSELECT\b', unquote(query)):
        if not re.search(r'\bFROM\s+otel_logs\b', select):
            continue
        bounded = BOUNDED.findall(select)
        if len(bounded) != len(COMPARED.findall(select)):
            out.append('a time condition this check cannot read')
            continue
        # from below or from above, and the bound: TimestampTime > x goes with Timestamp >= x (Timestamp may keep the edge second)
        of = lambda col: {(op[0], re.sub(r'\s+', '', b)) for c, op, b in bounded if c == col}  # noqa: E731
        if of('TimestampTime') - of('Timestamp'):
            out.append('TimestampTime without Timestamp for the same period')
        if of('Timestamp') - of('TimestampTime'):
            out.append('Timestamp without TimestampTime for the same period')
    return out


def self_check():
    """The check must see what it is for: samples it has to refuse, and samples it has to accept."""
    hour = 'now() - INTERVAL 1 HOUR'
    q = lambda cond: f'SELECT a FROM otel_logs WHERE {cond}'  # noqa: E731
    bad = [q(f'TimestampTime > {hour}'), q(f'Timestamp >= {hour}'), q(f'TimestampTime > {hour} AND Timestamp >= now() - INTERVAL 2 HOUR'),
           q('Timestamp >= wf - INTERVAL 1 MINUTE AND Timestamp < wt + INTERVAL 1 MINUTE AND TimestampTime >= wf - INTERVAL 1 MINUTE'),
           q(f'TimestampTime > {hour}') + f' UNION ALL SELECT b FROM otel_traces WHERE Timestamp >= {hour}',
           q('Timestamp > 5'), q(f'TimestampTime > {hour}').replace(' ', '%20')]
    good = [q(f'TimestampTime > {hour} AND Timestamp >= {hour}'), q('ServiceName = 1'),
            f'SELECT b FROM otel_traces WHERE Timestamp >= {hour}']
    wrong = [s for s in bad if not findings(s)] + [s for s in good if findings(s)]
    if wrong:
        sys.exit(f'lint-otel-logs-time: the check is broken on {wrong!r}')


def strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from strings(v)


def render(chart):
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', chart, copy], check=True)
        meta = os.path.join(copy, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read().replace('CHART_VERSION', '0.0.0-test').replace('APP_VERSION', '0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy, '--namespace', 'krateo-system'], capture_output=True, text=True)
        if proc.returncode:
            sys.exit(f'lint-otel-logs-time: helm template {chart}: {proc.stderr.strip()[:600]}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--root', default=ROOT)
    root = ap.parse_args().root
    self_check()
    bad, charts, reads = [], 0, 0
    for chart in sorted(glob.glob(os.path.join(root, 'helm', '*'))):
        texts = [open(p, encoding='utf-8').read() for p in glob.glob(os.path.join(chart, 'templates', '**', '*.*'), recursive=True)]
        name = os.path.relpath(chart, root)
        if any(re.search(r'column:\s*"TimestampTime"', t) and not re.search(r'\bTimestamp >= ', t) for t in texts):
            bad.append(f'{name}: names the column TimestampTime and no condition on Timestamp')
        if not any(re.search(r'\bFROM\s+otel_logs\b', unquote(t)) for t in texts):
            continue
        charts += 1
        seen = 0
        for doc in render(chart):
            if doc.get('kind') != 'RESTAction':
                continue
            for text in strings(doc.get('spec')):
                if not re.search(r'\bFROM\s+otel_logs\b', unquote(text)):
                    continue
                seen += 1
                bad += [f"{name}: RESTAction {doc['metadata']['name']}: {what}" for what in findings(text)]
        if not seen:
            bad.append(f'{name}: names otel_logs in its templates and no query of it was rendered: the check looked at nothing')
        reads += seen
    if not reads:
        bad.append('no query of otel_logs was found: the check looked at nothing')
    for b in bad:
        print(b)
    print(f'lint-otel-logs-time: {reads} queries of otel_logs in {charts} charts, {len(bad)} findings')
    return len(bad)


if __name__ == '__main__':
    sys.exit(main())
