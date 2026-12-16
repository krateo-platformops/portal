#!/usr/bin/env python3
"""Every catalog key a page chart pins exists in the frontend release the chart declares as its floor.

WHY. scripts/lint-chart-keys.py pins each chart's keyed fields (scripts/fixtures/chart-keys/<chart>.json) but, by design, only
checks computed keys and catalogKey fields against the frontend catalog: a plain `<field>Key` with no catalog entry falls back
to its English literal, so an Italian page can ship in English and no check notices. This check closes that.

THE RULE. For each fixture, every key it pins (fields, computed keys, emitted keys, data keys: every "app.…" string VALUE in
the fixture) must be in ui/src/i18n/en.json AND it.json of the frontend release named by the chart's
`krateo.io/requires-frontend: ">= X.Y.Z"` (helm/<chart>/Chart.yaml), read AT THAT TAG, never from main. A failure names the chart,
the key, the floor, which language is missing, and the first release that has the key ("not released yet" if no release has it;
that also catches a floor that is too low). A chart with a fixture and no floor is refused.

    python3 scripts/lint-chart-keys-floor.py [chart ...]      all fixtures when none is named
    python3 scripts/lint-chart-keys-floor.py --list-floors    per chart: the lowest release that has ALL its keys, and its floor
Release catalogs are read from raw.githubusercontent.com and cached under $CATALOG_CACHE (default: a temp dir); the tag list from
`git ls-remote --tags`. scripts/test-chart-keys-floor.py runs the rule over an in-memory release history, with controls.
"""
import json, os, re, subprocess, sys, tempfile, urllib.error, urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
FRONTEND = 'krateo-platformops/frontend'
KEY = re.compile(r'^app\.[a-z0-9-]+(\.[a-z0-9-]+)+$')
WAIVERS = 'chart-keys-floor-waivers.json'   # scripts/fixtures/: {chart: reason}; a floor known to be too low, to be raised by its owner. A waiver that is not needed any more is refused.
FLOOR = re.compile(r'^\s*krateo\.io/requires-frontend:\s*["\']?>=\s*(\d+\.\d+\.\d+)', re.M)


def fixture_keys(node, out=None):
    """Every pinned key: each string VALUE shaped app.<area>.<component>.<purpose> (prefix entries end in a dot and do not match)."""
    out = set() if out is None else out
    if isinstance(node, dict):
        for v in node.values():
            fixture_keys(v, out)
    elif isinstance(node, list):
        for v in node:
            fixture_keys(v, out)
    elif isinstance(node, str) and KEY.match(node):
        out.add(node)
    return out


def vkey(v):
    return tuple(int(x) for x in v.split('.'))


def check(chart, keys, floor, releases, catalog):
    """-> problems. releases: sorted versions; catalog(version) -> (en keys, it keys); None = the tag has no catalog."""
    problems = []
    en, it = catalog(floor)
    missing = sorted(k for k in keys if k not in en or k not in it)
    if not missing:
        return problems
    later = [r for r in releases if vkey(r) > vkey(floor)]

    def first(key):
        # catalogs only grow in practice: binary search the first later release holding the key in both languages
        lo, hi = 0, len(later)
        while lo < hi:
            mid = (lo + hi) // 2
            e, i = catalog(later[mid])
            lo, hi = (lo, mid) if key in e and key in i else (mid + 1, hi)
        return later[lo] if lo < len(later) else None
    for k in missing:
        where = ', '.join(l for l, s in (('en.json', en), ('it.json', it)) if k not in s)
        f = first(k)
        problems.append(f'{chart}: {k} is not in {where} of frontend {floor} (the chart\'s floor); '
                        + (f'first release that has it: {f}' if f else 'not released yet'))
    return problems


def lowest(keys, releases, catalog):
    """The lowest release holding every key in both languages (catalogs only grow: a binary search), or None."""
    ok = lambda r: all(k in catalog(r)[0] and k in catalog(r)[1] for k in keys)
    lo, hi = 0, len(releases)
    while lo < hi:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if ok(releases[mid]) else (mid + 1, hi)
    return releases[lo] if lo < len(releases) else None


def releases():
    out = subprocess.run(['git', 'ls-remote', '--tags', f'https://github.com/{FRONTEND}'], capture_output=True, text=True, check=True).stdout
    return sorted({m.group(1) for m in re.finditer(r'refs/tags/(\d+\.\d+\.\d+)$', out, re.M)}, key=vkey)


CACHE = os.environ.get('CATALOG_CACHE') or os.path.join(tempfile.gettempdir(), 'chart-keys-floor-catalogs')


def catalog(version):
    os.makedirs(CACHE, exist_ok=True)
    got = []
    for lang in ('en', 'it'):
        f = os.path.join(CACHE, f'{version}.{lang}.json')
        if not os.path.exists(f):
            url = f'https://raw.githubusercontent.com/{FRONTEND}/{version}/ui/src/i18n/{lang}.json'
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(url, timeout=30) as r:
                        data = r.read()
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code == 404:      # a release with no catalog file holds no keys
                        data = b'{}'
                        break
                    if attempt == 2:
                        raise SystemExit(f'cannot read {url}: {exc}')
                except Exception as exc:
                    if attempt == 2:
                        raise SystemExit(f'cannot read {url}: {exc}')
            open(f, 'wb').write(data)
        got.append(set(json.load(open(f))))
    return tuple(got)


def main(argv):
    list_floors = '--list-floors' in argv
    names = [a for a in argv if not a.startswith('--')]
    fdir = os.path.join(ROOT, 'scripts', 'fixtures', 'chart-keys')
    names = names or sorted(f[:-5] for f in os.listdir(fdir) if f.endswith('.json'))
    rel = releases()
    problems = []
    waivers = json.load(open(os.path.join(fdir, '..', WAIVERS))) if os.path.exists(os.path.join(fdir, '..', WAIVERS)) else {}
    for chart in waivers:
        if chart not in names and len(names) == len(os.listdir(fdir)):
            problems.append(f'{WAIVERS} names {chart}, which has no fixture')
    for chart in names:
        keys = fixture_keys(json.load(open(os.path.join(fdir, chart + '.json'))))
        m = FLOOR.search(open(os.path.join(ROOT, 'helm', chart, 'Chart.yaml')).read())
        if not m:
            problems.append(f'{chart}: pins {len(keys)} catalog keys and declares no krateo.io/requires-frontend floor')
            continue
        floor = m.group(1)
        if list_floors:
            have = lowest(keys, rel, catalog)
            print(f'{chart}: floor {floor}, {len(keys)} keys, lowest release with all of them: {have or "none (not released yet)"}'
                  + ('  <- floor too low' if have and vkey(have) > vkey(floor) else ''))
            continue
        found = check(chart, keys, floor, rel, catalog)
        if chart in waivers:
            if not found:
                problems.append(f'{chart}: is waived in {WAIVERS} but its floor now holds every key; remove the waiver')
            else:
                print(f'{chart}: WAIVED ({len(found)} keys missing at floor {floor}): {waivers[chart]}')
            continue
        if found:
            found.append(f'{chart}: the lowest release that holds all of its {len(keys)} keys is {lowest(keys, rel, catalog) or "none (not released yet)"}; the floor is {floor}')
        problems += found
        print(f'{chart}: {len(keys)} keys, floor {floor}')
    for p in problems:
        print(f'FAIL {p}')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
