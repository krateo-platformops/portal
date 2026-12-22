#!/usr/bin/env python3
"""Vendor the SLI statements the observability page's SLOs tab runs, from their single source.

The SLI definitions live in krateo-platformops/observability, ops/slo-alert/sli-span-metrics.sql:
the cmp-slo-* alerts, the HyperDX dashboard and this tab all read them, and a reader that needs a
different number changes THAT file, never its own copy. The portal keeps a byte-exact copy of each
statement in helm/observability-page/files/slo/, cut from the file at the commit in SOURCE.

  vendor-sli-sql.py            re-cut the statements from the pinned commit and write them
  vendor-sli-sql.py --check    fail if the vendored files differ from that cut (CI)
  vendor-sli-sql.py --pin SHA --tag TAG   move the pin to the commit SHA (release TAG), then re-cut
  vendor-sli-sql.py --check --verify-tag  also: the tag still points at that file (GitHub's own blob sha of
                                          the path at the tag), not only the commit (CI, network)
  vendor-sli-sql.py --upstream            fail when observability's main has moved past the pin: the file's
                                          blob there differs (the daily run; read what changed, then move the pin)

THE PIN is files/slo/SOURCE: the release TAG, the COMMIT it points at and the git BLOB sha of the file there. The
blob names the file's exact bytes, so a pin that was edited by hand, a file that was re-cut from other bytes, or a
tag that was moved is a red --check, not a silent change of what the tab asks ClickHouse.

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
import hashlib
import json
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
# Named so that the cut keeps its positions, but NOT vendored: the tab runs the maintenance-aware twins of these three
# (MAINTENANCE 4, 5, 6 below), so a copy of the original would be a file nothing reads.
NOT_VENDORED = {'1-availability', '5-burn', '30d-1-availability-budget'}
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
# THE MAINTENANCE-AWARE TWINS, below `-- ##### MAINTENANCE-AWARE STATEMENTS`: each sits under a `-- === MAINTENANCE <n>: ...` line.
# Only the twins of the statements this tab runs are vendored (4: SLI 1, 5: the burn rate, 6: 30d-1), by number, to files/slo/<name>.sql.
# 1 to 3 are other readers' (API availability, page-ready p95, error rate) and are not read here.
MAINT_MARKER = '-- ##### MAINTENANCE-AWARE STATEMENTS'
MAINT = {
    '4': 'maintenance-4-availability',
    '5': 'maintenance-5-burn',
    '6': 'maintenance-6-availability-budget-30d',
}
MAINT_HEAD = re.compile(r'^-- === MAINTENANCE (\d+):')
TILE = re.compile(r'^-- === (SERIES|DIAGNOSTIC) tile=(\S+) ===\s*$')


def pin():
    """{tag, commit, blob} from SOURCE."""
    out = {}
    for line in open(SOURCE, encoding='utf-8'):
        key, _, value = line.partition(':')
        if key in ('tag', 'commit', 'blob'):
            out[key] = value.strip()
    missing = [k for k in ('tag', 'commit', 'blob') if k not in out]
    if missing:
        raise SystemExit(f'{SOURCE}: no {", ".join(missing)} line')
    return out


def pinned():
    return pin()['commit']


def blob_sha(data):
    """git's blob id of these bytes: what GitHub calls the file's sha."""
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def fetch_bytes(ref):
    url = f'https://raw.githubusercontent.com/{REPO}/{ref}/{PATH}'
    with urllib.request.urlopen(url, timeout=30) as resp:
        return resp.read()


def fetch(sha):
    return fetch_bytes(sha).decode('utf-8')


def api_blob(ref):
    """GitHub's own blob sha of the file at a tag or branch (the contents API)."""
    request = urllib.request.Request(f'https://api.github.com/repos/{REPO}/contents/{PATH}?ref={ref}',
                                     headers={'Accept': 'application/vnd.github+json'})
    if os.environ.get('GITHUB_TOKEN'):
        request.add_header('Authorization', 'Bearer ' + os.environ['GITHUB_TOKEN'])
    with urllib.request.urlopen(request, timeout=30) as resp:
        return json.load(resp)['sha']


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
    end = next((i for i, l in enumerate(lines) if l.strip().startswith(MAINT_MARKER)), len(lines))
    for line in lines[at + 1:end]:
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


def cut_maintenance(text):
    """{MAINTENANCE number: statement} for every statement under a `-- === MAINTENANCE <n>:` heading, below the
    MAINTENANCE-AWARE STATEMENTS line, cut as an SLI is. A statement above any heading, a second statement under
    one heading, or a heading without a statement is refused."""
    lines = text.splitlines()
    at = next((i for i, l in enumerate(lines) if l.strip().startswith(MAINT_MARKER)), None)
    if at is None:
        raise SystemExit(f'no `{MAINT_MARKER}` line: this source has no maintenance-aware statements (observability 3.1.186 or later)')
    out, buf, num = {}, [], None
    # The twins end where the next `-- #####` banner starts (the maintenance-aware dashboard series follow it).
    end = next((i for i in range(at + 1, len(lines)) if lines[i].startswith('-- #####')), len(lines))
    for line in lines[at + 1:end]:
        m = MAINT_HEAD.match(line)
        if m:
            if buf:
                raise SystemExit(f'MAINTENANCE {num}: the statement is not closed by `;` before the next heading')
            num = m.group(1)
            if num in out:
                raise SystemExit(f'MAINTENANCE {num} appears twice')
            out[num] = None
            continue
        if not buf and (not line.strip() or line.lstrip().startswith('--')):
            continue
        if num is None:
            raise SystemExit('a statement below the MAINTENANCE-AWARE STATEMENTS line and above any heading')
        buf.append(line)
        if line.rstrip().endswith(';'):
            buf[-1] = buf[-1].rstrip()[:-1].rstrip()
            if out.get(num) is not None:
                raise SystemExit(f'MAINTENANCE {num} has more than one statement')
            out[num] = '\n'.join(buf) + '\n'
            buf = []
    if buf:
        raise SystemExit('the file ends inside a statement (no closing `;`)')
    empty = sorted(k for k, v in out.items() if v is None)
    if empty:
        raise SystemExit(f'MAINTENANCE {", ".join(empty)} has a heading and no statement')
    missing = sorted(set(MAINT) - set(out))
    if missing:
        raise SystemExit(f'the source has no MAINTENANCE {", ".join(missing)} statement; this tab reads {", ".join(sorted(MAINT))}')
    return out


def tiles_changed(old, new):
    """Which statements and tiles differ between two sources, by name (for the daily run's message)."""
    before = dict(zip(NAMES, cut(old))); after = dict(zip(NAMES, cut(new)))
    before.update(cut_series(old)); after.update(cut_series(new))
    for src, into in ((old, before), (new, after)):
        try:
            into.update({MAINT[k]: v for k, v in cut_maintenance(src).items() if k in MAINT})
        except SystemExit:
            pass   # a pin older than the twins has none
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def main(argv):
    if '--upstream' in argv:
        have, mine = pin(), None
        main_bytes = fetch_bytes('main')
        now = blob_sha(main_bytes)
        if now == have['blob']:
            print(f'[PASS] observability main has not moved past the pin ({have["tag"]}, blob {have["blob"][:12]})')
            return 0
        try:
            changed = tiles_changed(fetch(have['commit']), main_bytes.decode('utf-8'))
        except SystemExit as exc:
            changed = [f'(could not tell which: {exc})']
        print(f'[FAIL] observability main has moved past the pin: {PATH} is blob {now[:12]} there, {have["blob"][:12]} here '
              f'({have["tag"]}). Statements or tiles that differ: {", ".join(changed) or "none, only comments or layout"}. '
              'Decide what the tab shows of the change, then run scripts/vendor-sli-sql.py --pin <commit> --tag <tag>.')
        return 1
    if '--pin' in argv:
        sha = argv[argv.index('--pin') + 1]
        tag = argv[argv.index('--tag') + 1] if '--tag' in argv else ''
        if not tag:
            raise SystemExit('--pin needs --tag: the release the commit belongs to')
        with open(SOURCE, 'w', encoding='utf-8') as fh:
            fh.write(f'# Cut by scripts/vendor-sli-sql.py; edit only through it.\n'
                     f'repo: {REPO}\npath: {PATH}\ntag: {tag}\ncommit: {sha}\nblob: {blob_sha(fetch_bytes(sha))}\n')
    have = pin()
    sha = have['commit']
    raw = fetch_bytes(sha)
    fetch_cached = raw.decode('utf-8')
    statements = cut(fetch_cached)
    if len(statements) != len(NAMES):
        raise SystemExit(f'{PATH}@{sha[:12]} has {len(statements)} statements; this tab names {len(NAMES)} '
                         f'({", ".join(NAMES)}). Name the new one in NAMES and give it a tile, or drop it there.')
    problems = []
    if blob_sha(raw) != have['blob']:
        problems.append(f'{PATH}@{sha[:12]} is blob {blob_sha(raw)[:12]}, the pin says {have["blob"][:12]}: the pin was edited, or the commit does not hold the file it names')
    if '--verify-tag' in argv:
        at_tag = api_blob(have['tag'])
        if at_tag != have['blob']:
            problems.append(f'the tag {have["tag"]} points at {PATH} blob {at_tag[:12]}, the pin says {have["blob"][:12]}: the tag moved')
    for name, stmt in zip(NAMES, statements):
        path = os.path.join(DIR, name + '.sql')
        if name in NOT_VENDORED:
            if '--check' in argv and os.path.exists(path):
                problems.append(f'{name}.sql is vendored, and nothing reads it: the tab runs its maintenance-aware twin')
            continue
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
    twins = cut_maintenance(fetch_cached)
    for num, name in MAINT.items():
        path = os.path.join(DIR, name + '.sql')
        if '--check' in argv:
            have = open(path, encoding='utf-8').read() if os.path.exists(path) else None
            if have != twins[num]:
                problems.append(f'{name}.sql differs from {PATH}@{sha[:12]} (MAINTENANCE {num}): run scripts/vendor-sli-sql.py')
        else:
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(twins[num])
    if '--check' in argv and os.path.isdir(SERIES_DIR):
        for extra in sorted(set(os.listdir(SERIES_DIR)) - {n + '.sql' for n in SERIES}):
            problems.append(f'series/{extra} is not a tile this tab names')
    for p in problems:
        print(f'[FAIL] {p}')
    if not problems:
        print(f'[PASS] {len(NAMES) - len(NOT_VENDORED)} statements, {len(MAINT)} maintenance twins and {len(SERIES)} series {"match" if "--check" in argv else "written from"} {PATH}@{sha[:12]}')
    return len(problems)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
