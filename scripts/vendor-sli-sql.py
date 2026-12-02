#!/usr/bin/env python3
"""Vendor the SLI statements the observability page's SLOs tab runs, from their single source.

The SLI definitions live in krateo-platformops/observability, ops/slo-alert/sli-span-metrics.sql:
the cmp-slo-* alerts, the HyperDX dashboard and this tab all read them, and a reader that needs a
different number changes THAT file, never its own copy. The portal keeps a byte-exact copy of each
statement in helm/observability-page/files/slo/, cut from the file at the commit in SOURCE.

  vendor-sli-sql.py            re-cut the statements from the pinned commit and write them
  vendor-sli-sql.py --check    fail if the vendored files differ from that cut (CI)
  vendor-sli-sql.py --pin SHA  move the pin to SHA, then re-cut

THE CUT. A statement runs from its first line that is neither blank nor a `--` comment to the line
that ends with `;`, which is dropped. Comments between statements (each statement's heading) are
not part of it; a comment INSIDE a statement is, so the text sent is the text reviewed.

THE CUT STOPS AT `-- ##### DASHBOARD SERIES`. Below that line the source appends the HyperDX
dashboard's time-series statements. They are not SLIs: each needs `--param_step` (the bucket width)
and returns a series, where the SLOs tab's figures run one scalar statement each. So the figures read
only what is above the marker.

THE SERIES, BELOW IT, ARE VENDORED TOO, for the tab's trend charts (obs-slo-series, obs-slo-diagnostics):
each statement sits under a `-- === SERIES tile=<id> ===` or `-- === DIAGNOSTIC tile=<id> ===` line, and
is written, cut the same way, to files/slo/series/<id>.sql. The tiles of the HyperDX dashboard "CMP
performance SLOs" are those ids, and SERIES below names them: a tile added or dropped upstream fails the
cut until it is named here. The marker exists in the source from commit 5fab5b02b51e on; a pinned
version older than that has no series statements, and the tab then has no trends. The marker exists in the source from commit 5fab5b02b51e on; a pinned
version older than that has no series statements and no marker. If the marker is missing and the
file has more statements than NAMES, the cut fails and says so, rather than guessing which
statements are SLIs.
"""
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(os.path.dirname(HERE), 'helm', 'observability-page', 'files', 'slo')
SOURCE = os.path.join(DIR, 'SOURCE')
SERIES_DIR = os.path.join(DIR, 'series')
MARKER = '-- ##### DASHBOARD SERIES'
REPO, PATH = 'krateo-platformops/observability', 'ops/slo-alert/sli-span-metrics.sql'
# One name per statement, in file order. A statement added upstream fails the cut until it is named
# here, so the tab never silently gains or loses one.
NAMES = [
    '1-availability',
    '2-api-latency',
    '3-ui-latency',
    '4-widget-fetch',
    '5-burn',
    '30d-1-availability-budget',
    '30d-2-api-latency',
    '30d-3-ui-latency',
]
# The tiles of the dashboard, by id, in file order: the nine series and the three diagnostics.
SERIES = [
    'page-load-p95',
    'composition-open-p95',
    'form-submit-p95',
    'page-publish-p95',
    'api-p95',
    'api-failure-share',
    'widget-fetch-failure-share',
    'widget-fetch-4xx',
    'sli-spans-by-name',
    'rum-attributes-dropped',
    'rum-spans-dropped-name',
    'abandoned-share',
]
TILE = re.compile(r'^-- === (SERIES|DIAGNOSTIC) tile=(\S+) ===\s*$')


def pinned():
    for line in open(SOURCE, encoding='utf-8'):
        if line.startswith('commit: '):
            return line.split(':', 1)[1].strip()
    raise SystemExit(f'{SOURCE}: no "commit:" line')


def fetch(sha):
    url = f'https://raw.githubusercontent.com/{REPO}/{sha}/{PATH}'
    with urllib.request.urlopen(url, timeout=30) as resp:
        return resp.read().decode('utf-8')


def cut(text):
    out, buf = [], []
    lines = text.splitlines()
    # The source pads the marker with trailing `#`s, so a line is the marker when it starts with it.
    at = next((i for i, l in enumerate(lines) if l.strip().startswith(MARKER)), None)
    marked = at is not None
    if marked:
        lines = lines[:at]
    for line in lines:
        if not buf and (not line.strip() or line.lstrip().startswith('--')):
            continue
        buf.append(line)
        if line.rstrip().endswith(';'):
            buf[-1] = buf[-1].rstrip()[:-1].rstrip()
            out.append('\n'.join(buf) + '\n')
            buf = []
    if buf:
        raise SystemExit('the file ends inside a statement (no closing `;`)')
    if not marked and len(out) > len(NAMES):
        raise SystemExit(f'the file has {len(out)} statements, more than the {len(NAMES)} this tab names, and no '
                         f'`{MARKER}` line to say where the SLIs end: the source must carry the marker above its '
                         'non-SLI statements')
    return out


def cut_series(text):
    """{tile id: statement} for every statement under a tile marker, below the DASHBOARD SERIES line. A tile
    statement is cut as an SLI is: from its first line that is neither blank nor a `--` comment to the line
    that ends with `;`, which is dropped. A tile whose marker has no statement, a second statement, or a
    statement above any marker is refused, so no tile is ever read from the wrong text."""
    lines = text.splitlines()
    at = next((i for i, l in enumerate(lines) if l.strip().startswith(MARKER)), None)
    if at is None:
        raise SystemExit(f'no `{MARKER}` line: this source has no series statements (pin 5fab5b02b51e or later)')
    out, buf, tile = {}, [], None
    for line in lines[at + 1:]:
        m = TILE.match(line)
        if m:
            if buf:
                raise SystemExit(f'tile {tile}: the statement is not closed by `;` before the next tile marker')
            tile = m.group(2)
            if tile in out:
                raise SystemExit(f'tile {tile} appears twice')
            continue
        if not buf and (not line.strip() or line.lstrip().startswith('--')):
            continue
        if tile is None:
            raise SystemExit('a statement below the DASHBOARD SERIES line and above any tile marker')
        buf.append(line)
        if line.rstrip().endswith(';'):
            buf[-1] = buf[-1].rstrip()[:-1].rstrip()
            if out.get(tile) is not None:
                raise SystemExit(f'tile {tile} has more than one statement')
            out[tile] = '\n'.join(buf) + '\n'
            buf = []
    if buf:
        raise SystemExit('the file ends inside a statement (no closing `;`)')
    return out


def main(argv):
    if '--pin' in argv:
        sha = argv[argv.index('--pin') + 1]
        with open(SOURCE, 'w', encoding='utf-8') as fh:
            fh.write(f'# Cut by scripts/vendor-sli-sql.py; edit only through it.\n'
                     f'repo: {REPO}\npath: {PATH}\ncommit: {sha}\n')
    sha = pinned()
    fetch_cached = fetch(sha)
    statements = cut(fetch_cached)
    if len(statements) != len(NAMES):
        raise SystemExit(f'{PATH}@{sha[:12]} has {len(statements)} statements; this tab names {len(NAMES)} '
                         f'({", ".join(NAMES)}). Name the new one in NAMES and give it a tile, or drop it there.')
    problems = []
    for name, stmt in zip(NAMES, statements):
        path = os.path.join(DIR, name + '.sql')
        if '--check' in argv:
            have = open(path, encoding='utf-8').read() if os.path.exists(path) else None
            if have != stmt:
                problems.append(f'{name}.sql differs from {PATH}@{sha[:12]}: run scripts/vendor-sli-sql.py')
        else:
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(stmt)
    series = cut_series(fetch_cached)
    if sorted(series) != sorted(SERIES):
        raise SystemExit(f'{PATH}@{sha[:12]} has the tiles {sorted(series)}; this tab names {sorted(SERIES)}. '
                         'Name the new one in SERIES and give it a chart, or drop it there.')
    for name in SERIES:
        path = os.path.join(SERIES_DIR, name + '.sql')
        if '--check' in argv:
            have = open(path, encoding='utf-8').read() if os.path.exists(path) else None
            if have != series[name]:
                problems.append(f'series/{name}.sql differs from {PATH}@{sha[:12]}: run scripts/vendor-sli-sql.py')
        else:
            os.makedirs(SERIES_DIR, exist_ok=True)
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(series[name])
    if '--check' in argv and os.path.isdir(SERIES_DIR):
        for extra in sorted(set(os.listdir(SERIES_DIR)) - {n + '.sql' for n in SERIES}):
            problems.append(f'series/{extra} is not a tile this tab names')
    for p in problems:
        print(f'[FAIL] {p}')
    if not problems:
        print(f'[PASS] {len(NAMES)} statements and {len(SERIES)} series {"match" if "--check" in argv else "written from"} {PATH}@{sha[:12]}')
    return len(problems)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
