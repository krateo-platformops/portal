#!/usr/bin/env python3
"""Vendor the statements four observability-page stages read from krateo-portal-rollup's summary tables.

They live in krateo-platformops/observability, docs/portal-rollups.md: for each heavy stage, the table
that replaces its scan of otel_logs / otel_metrics_gauge / otel_metrics_histogram and the statement that
reads it. That repository tests every one of them against the original stage text on the ClickHouse the
platform runs (tests/portal-rollups-docker.py), reading them from this very file, so the portal does not
retype them: it keeps a byte-exact copy of each in helm/observability-page/files/rollup/, cut from the
document at the commit in SOURCE, and the RESTActions send that text.

  vendor-portal-rollups.py                       re-cut the statements from the pinned commit and write them
  vendor-portal-rollups.py --check               fail if the vendored files differ from that cut (CI)
  vendor-portal-rollups.py --check --verify-tag  ... and fail if the tag no longer names the pinned commit,
                                                 or the document at the tag is not the pinned blob
  vendor-portal-rollups.py --pin TAG             move the pin to TAG (its commit and the document's blob
                                                 are read from GitHub), then re-cut

THE PIN. SOURCE names the tag, the commit it pointed at and the git blob sha of the document at that
commit. A fetch of the document at the commit is refused unless its git blob sha is the pinned one, so
the cut is always of the document that was reviewed, never of whatever the host answers.

THE CUT. Each statement is the body of the ```sql fence after its `<!-- stage: NAME -->` marker, as written
(its closing newline included). The one unmarked fence that starts `AND ServiceName IN (` is the service
condition the `stream` stage splices in at {svc_cond}; it is named UNMARKED below. Any other unmarked fence is
documentation (the state query under Switching) and is not vendored. Any other count of fences or markers fails the cut, so a
statement added upstream is named here and given a stage, never silently picked up or dropped.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--check', '--verify-tag'), valued=('--pin',))
import hashlib
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(os.path.dirname(HERE), 'helm', 'observability-page', 'files', 'rollup')
SOURCE = os.path.join(DIR, 'SOURCE')
REPO, PATH = 'krateo-platformops/observability', 'docs/portal-rollups.md'
# One name per statement, in file order; the stage markers name five of them and the unmarked fence is the sixth.
STAGES = ['digest', 'tot', 'usage', 'stream', 'phases']
UNMARKED = 'stream-svc-cond'
SVC_COND_START = 'AND ServiceName IN ('
FENCE = re.compile(r'(<!-- stage: (\w+) -->\n)?```sql\n(.*?)```', re.S)


def blob_sha(data):
    """git's object id of a file: sha1 over `blob <size>\\0` and the bytes."""
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def pinned():
    out = {}
    for line in open(SOURCE, encoding='utf-8'):
        if ': ' in line and not line.startswith('#'):
            k, v = line.split(': ', 1)
            out[k] = v.strip()
    missing = [k for k in ('repo', 'path', 'tag', 'commit', 'blob') if k not in out]
    if missing:
        raise SystemExit(f'{SOURCE}: no {", ".join(missing)} line')
    return out


def get(url, accept=None):
    req = urllib.request.Request(url, headers={'Accept': accept} if accept else {})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()
    except OSError as e:                      # HTTPError and URLError: a refusal to read is a failed check, not a trace
        raise SystemExit(f'{url}: {e}')


def fetch(pin):
    """The document at the pinned commit, refused unless it is the pinned blob."""
    data = get(f'https://raw.githubusercontent.com/{REPO}/{pin["commit"]}/{PATH}')
    if blob_sha(data) != pin['blob']:
        raise SystemExit(f'{PATH}@{pin["commit"][:12]} is blob {blob_sha(data)}, SOURCE pins {pin["blob"]}')
    return data.decode('utf-8')


def cut(text):
    out = {}
    for m in FENCE.finditer(text):
        if not m.group(2) and not m.group(3).startswith(SVC_COND_START):
            continue                          # documentation (the state query under Switching), not a statement the stages send
        name = m.group(2) or UNMARKED
        if name in out:
            raise SystemExit(f'the document has two statements named {name}')
        out[name] = m.group(3)
    want = sorted(STAGES + [UNMARKED])
    if sorted(out) != want:
        raise SystemExit(f'the document has statements {sorted(out)}, this chart names {want}: name the new one here '
                         'and give it a stage, or drop it there')
    return out


def api(path):
    """GitHub's API; GH_TOKEN (CI's github.token) lifts the anonymous rate limit when it is set."""
    url = f'https://api.github.com/repos/{REPO}/{path}'
    req = urllib.request.Request(url, headers={'Accept': 'application/vnd.github+json'})
    if os.environ.get('GH_TOKEN'):
        req.add_header('Authorization', f'Bearer {os.environ["GH_TOKEN"]}')
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except OSError as e:
        raise SystemExit(f'{url}: {e}')


def tag_commit(tag):
    """The commit a tag names, peeling an annotated tag."""
    obj = api(f'git/ref/tags/{tag}')['object']
    while obj['type'] == 'tag':
        obj = api(f'git/tags/{obj["sha"]}')['object']
    return obj['sha']


def verify_tag(pin):
    problems = []
    sha = tag_commit(pin['tag'])
    if sha != pin['commit']:
        problems.append(f'tag {pin["tag"]} names {sha}, SOURCE pins {pin["commit"]}')
    have = api(f'contents/{PATH}?ref={pin["tag"]}')['sha']
    if have != pin['blob']:
        problems.append(f'{PATH} at {pin["tag"]} is blob {have}, SOURCE pins {pin["blob"]}')
    return problems


def write_source(tag):
    commit = tag_commit(tag)
    blob = api(f'contents/{PATH}?ref={commit}')['sha']
    with open(SOURCE, 'w', encoding='utf-8') as fh:
        fh.write('# Cut by scripts/vendor-portal-rollups.py; edit only through it.\n'
                 f'repo: {REPO}\npath: {PATH}\ntag: {tag}\ncommit: {commit}\nblob: {blob}\n')


def main(argv):
    if '--pin' in argv:
        write_source(argv[argv.index('--pin') + 1])
    pin = pinned()
    if (pin['repo'], pin['path']) != (REPO, PATH):
        raise SystemExit(f'{SOURCE} names {pin["repo"]}:{pin["path"]}, this script vendors {REPO}:{PATH}')
    statements = cut(fetch(pin))
    problems = []
    for name, stmt in statements.items():
        path = os.path.join(DIR, name + '.sql')
        if '--check' in argv:
            have = open(path, encoding='utf-8').read() if os.path.exists(path) else None
            if have != stmt:
                problems.append(f'{name}.sql differs from {PATH}@{pin["commit"][:12]}: run scripts/vendor-portal-rollups.py')
        else:
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(stmt)
    if '--check' in argv:
        extra = sorted(set(os.listdir(DIR)) - {'SOURCE'} - {n + '.sql' for n in statements})
        problems += [f'{e}: not a statement of the pinned document' for e in extra]
    if '--verify-tag' in argv:
        problems += verify_tag(pin)
    for p in problems:
        print(f'[FAIL] {p}')
    if not problems:
        verb = 'match' if '--check' in argv else 'written from'
        print(f'[PASS] {len(statements)} statements {verb} {PATH}@{pin["commit"][:12]} (tag {pin["tag"]}, blob {pin["blob"][:12]})'
              + (', tag verified' if '--verify-tag' in argv else ''))
    return len(problems)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
