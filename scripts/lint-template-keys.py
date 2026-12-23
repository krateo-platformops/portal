#!/usr/bin/env python3
"""Every catalog key a chart's templates name is in the frontend catalog, whether or not a switch turns it on.

WHY THIS EXISTS. lint-chart-keys renders a chart (with its defaults, plus the renders a fixture lists) and checks what it
finds. A text key behind a switch that no render turns on is never seen: a wrong or missing key there shows its English
literal (or the raw key) only when somebody turns the feature on. Most charts have no second render, so this check does
not render at all: it reads the TEXT of every file under helm/<chart>/templates and takes every `app.<area>.…` name in it.

THE RULE, over EVERY chart:
  1. a complete key (`app.settings.access-share.title`) has an entry in the English and in the Italian catalog;
  2. a STEM, a key a page completes itself (`app.resources.state.{{ .x }}`, `"app.shared.reason-" + .r`,
     `"app.x.y.\\(.z)"`), has at least one catalog key that starts with it, in both languages.
A finding names the chart, the file and line, and the key.

NOT A KEY, and skipped: `app.kubernetes.io/…` labels (followed by `/`, or the `app.kubernetes.io` prefix), and a name
reached through another name (`.Values.app.x`, `foo.app.x`): the character before `app.` is not a letter, digit, `.`, `_` or `-`.

WITH --floors the same rule is also run against the catalog of the frontend release each chart declares as its floor
(`krateo.io/requires-frontend: ">= X.Y.Z"` in helm/<chart>/Chart.yaml), read at that tag as lint-chart-keys-floor reads it
(scripts/lint-chart-keys-floor.py: same fetch, same cache): a key only on the frontend's main, in no release the chart may run
on, is then red. A chart with no floor is checked against --catalog only.

Usage: lint-template-keys.py --catalog DIR [--floors] [chart ...]  (DIR holds en.json and it.json; no chart: every chart).
Exit code = findings (capped at 125). Runs a control first: a wrong key in a block no switch turns on is reported, a right
one, a stem with a catalog entry, a stem with none, and a label are each judged correctly.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floors',), valued=('--catalog',), positionals=100)
import glob
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# The name, with the character before it checked by hand (look-behind keeps `Values.app.x` out).
NAME = re.compile(r'(?<![A-Za-z0-9._-])app\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.?-?')
STEM_AFTER = re.compile(r'[ \t]*(\{\{|\\\(|["\']?[ \t]*\+)')
MAP_KEY_AFTER = re.compile(r'["\'][ \t]*:')
SEPARATOR_END = ('.', '-')


COMMENT_BLOCK = re.compile(r'\{\{-?\s*/\*.*?\*/\s*-?\}\}', re.S)
COMMENT_LINE = re.compile(r'(?m)(?:^|(?<=\s))#.*$')


def uncommented(text):
    """The text with Helm comment blocks and `#` comments blanked (newlines kept, so a line number stays true): a comment names a key as an example."""
    text = COMMENT_BLOCK.sub(lambda m: re.sub(r'[^\n]', ' ', m.group(0)), text)
    return COMMENT_LINE.sub('', text)


def keys_in(text):
    """[(line, key, is_stem)] for every catalog-key-looking name in a template's text."""
    out = []
    text = uncommented(text)
    for m in NAME.finditer(text):
        name, end = m.group(0), m.end()
        if name.startswith('app.kubernetes.io') or text[end:end + 1] == '/':
            continue
        # a complete key has >= 3 segments `app.<area>.<component>.<purpose>`; a shorter name is no key
        stem = name.endswith(SEPARATOR_END) or bool(STEM_AFTER.match(text[end:end + 8]))
        if name.endswith('.') or name.endswith('-'):
            stem = True
        # a quoted name followed by `:` is the key of a lookup table (`{ "app.a.b.reason-x": "text" }`), not a text key itself: the page
        # completes it (`alertKey + "-title"`), so it is judged as a stem
        if MAP_KEY_AFTER.match(text[end:end + 4]):
            stem = True
        if not stem and name.count('.') < 3:
            continue
        out.append((text.count('\n', 0, m.start()) + 1, name, stem))
    return out


def judge(found, catalog, label=''):
    """[(line, key, why)] for the names a catalog (en, it) does not hold. label names the catalog when it is not the frontend's main."""
    out = []
    at = f' of {label}' if label else ''
    for line, key, stem in found:
        for lang, cat in zip(('en', 'it'), catalog):
            if stem:
                if not any(k.startswith(key) for k in cat):
                    out.append((line, key, f'no catalog key starts with this stem ({lang}{at})'))
            elif key not in cat:
                out.append((line, key, f'no entry in the catalog ({lang}{at})'))
    return out


def files_of(chart):
    return sorted(p for p in glob.glob(os.path.join(ROOT, 'helm', chart, 'templates', '**', '*'), recursive=True) if os.path.isfile(p))


def floor_catalog(chart):
    """(label, (en, it)) of the chart's floor release, or None when the chart declares no floor."""
    spec = importlib.util.spec_from_file_location('floorlint', os.path.join(HERE, 'lint-chart-keys-floor.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with open(os.path.join(ROOT, 'helm', chart, 'Chart.yaml'), encoding='utf-8') as fh:
        m = mod.FLOOR.search(fh.read())
    return (f'its floor, frontend {m.group(1)}', mod.catalog(m.group(1))) if m else None


def lint(chart, catalog, floors=False):
    n = 0
    at_floor = floor_catalog(chart) if floors else None
    for path in files_of(chart):
        with open(path, encoding='utf-8') as fh:
            text = fh.read()
        found = keys_in(text)
        for line, key, why in judge(found, catalog) + (judge(found, at_floor[1], at_floor[0]) if at_floor else []):
            print(f'{chart}: {os.path.relpath(path, ROOT)}:{line}: {key!r}: {why}')
            n += 1
    return n


def controls():
    cat = ({'app.a.b.c': 'x', 'app.a.state.ready': 'x'}, {'app.a.b.c': 'x', 'app.a.state.ready': 'x'})
    sw = '{{- if .Values.featureOff }}\n  titleKey: app.a.b.wrong\n{{- end }}\n'
    assert [k for _, k, _ in judge(keys_in(sw), cat)] == ['app.a.b.wrong'] * 2, 'a wrong key behind a switched-off block must be reported (en and it)'
    assert judge(keys_in('# app.a.b.nope\n{{- /* app.a.b.nope too */ -}}\nk: app.a.b.c  # app.a.b.nope\n'), cat) == [], 'a comment names an example, not a key'
    assert len(judge(keys_in('k: app.a.b.wrong\n{{- end }}\n'), cat)) == 2, 'a key at the end of a line is complete, not a stem, whatever the next line starts with'
    assert judge(keys_in('m: ${ { "app.a.state.rea": "x" }[.k] }\n'), cat) == [], 'the key of a lookup table is judged as a stem'
    assert len(judge(keys_in('m: ${ { "app.zzz.state.ready": "x" }[.k] }\n'), cat)) == 2, 'a lookup-table key with no catalog entry under it is reported'
    assert judge(keys_in('titleKey: app.a.b.c\n'), cat) == [], 'a right key passes'
    assert judge(keys_in('k: app.a.state.{{ .x }}\n'), cat) == [], 'a stem with catalog entries passes'
    assert judge(keys_in('k: "app.a.state." + .x\n'), cat) == [], 'a jq-concatenated stem with entries passes'
    assert judge(keys_in('k: "app.a.state.\\(.x)"\n'), cat) == [], 'a jq-interpolated stem with entries passes'
    assert len(judge(keys_in('k: app.zzz.{{ .x }}\n'), cat)) == 2, 'a stem with no catalog entry must be reported'
    assert judge(keys_in('app.kubernetes.io/name: x\nv: .Values.app.a.b.wrong\n'), cat) == [], 'a label and a values path are no key'
    assert [w for _, _, w in judge(keys_in('k: app.a.b.c\n'), ({}, cat[1]), 'its floor, frontend 1.0.0')] == ['no entry in the catalog (en of its floor, frontend 1.0.0)'], 'a key missing at the floor must name the floor'
    assert len(judge(keys_in('k: app.a.b.c\n'), ({}, cat[1]))) == 1, 'a key missing from one language must be reported once'


def main():
    controls()
    d = sys.argv[sys.argv.index('--catalog') + 1] if '--catalog' in sys.argv else None
    if not d:
        print('lint-template-keys: FAILED: --catalog DIR is required.')
        return 1
    catalog = tuple(json.load(open(os.path.join(d, f), encoding='utf-8')) for f in ('en.json', 'it.json'))
    charts = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith('-') and sys.argv[i - 1] != '--catalog']
    if not charts:
        charts = sorted(os.path.basename(p) for p in glob.glob(os.path.join(ROOT, 'helm', '*')) if os.path.isdir(os.path.join(p, 'templates')))
    if not charts:
        print('lint-template-keys: FAILED: discovered ZERO charts.')
        return 1
    n = sum(lint(c, catalog, '--floors' in sys.argv) for c in charts)
    print(f'lint-template-keys: {len(charts)} chart(s), {n} finding(s)')
    return min(n, 125)


if __name__ == '__main__':
    sys.exit(main())
