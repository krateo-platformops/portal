#!/usr/bin/env python3
"""A sentence written INSIDE jq (a RESTAction filter, a template's helper, a widget expression) names its catalog key beside it.

WHY. lint-computed-english looks at a widget's forPath. A text a filter builds and a widget only copies is invisible to it: the
dashboard said "Cluster x is Down", "Went down 2 minutes ago" and "Open cluster" in English on an Italian page and no check noticed.

THE RULE, over the jq of every chart's templates (`filter:` and `expression:` values, and the .tpl helpers): in a jq object
`{ … }`, a field whose name is a text a person reads (scripts/_translatable_fields.py, plus tag, cta, meta, body) whose value
holds an English literal has `<field>Key` in the same object. Every hit is either keyed or listed in
scripts/fixtures/jq-sentences-known.json: the list is what is still English, not what may stay so. A new hit fails, and so does a
listed one that is gone (the list only shrinks).

WHAT IT CANNOT SEE: a sentence bound to a variable first (`"…" as $t | { title: $t }`) or passed as a function's argument.

Usage: lint-jq-sentences.py [--write]. Exit code = findings (capped at 125). Runs a control first.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--write',))
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _translatable_fields import TRANSLATABLE_FIELD_NAMES  # noqa: E402

KNOWN_FILE = os.path.join(HERE, 'fixtures', 'jq-sentences-known.json')
FIELDS = frozenset(n for n in TRANSLATABLE_FIELD_NAMES if not n.endswith('Key') and not n.endswith('Params')) | {'tag', 'cta', 'meta', 'body'}
TOKEN = re.compile(r'(?P<comment>#[^\n]*)|(?P<string>"(?:[^"\\\n]|\\.)*")|(?P<open>[{\[(])|(?P<close>[}\])])|(?P<sep>[,:|;])|(?P<cmp>==|!=)|(?P<word>[$.@]?[A-Za-z_][A-Za-z0-9_]*)|(?P<other>\S)')
# A literal a person would read: a capitalised word ("Down", "Open cluster"), or two or more words.
ENGLISH = re.compile(r'^[^A-Za-z]*[A-Z][a-z]+\b|[A-Za-z]{2,} [A-Za-z]{2,}')
# Functions whose string argument is matched or looked up, never shown.
MATCHERS = frozenset(('test', 'match', 'capture', 'startswith', 'endswith', 'split', 'ltrimstr', 'rtrimstr', 'contains', 'index', 'has', 'sub', 'gsub'))


def english(literal):
    s = literal[1:-1]
    return not s.startswith(('app.', '/', 'http', '#', 'fa-')) and '/apis/' not in s and bool(ENGLISH.search(s))


def scan(program):
    """[(field, literal)] for every text field of a jq object that holds an English literal and has no <field>Key beside it."""
    program = re.sub(r'\{\{-?\s*/\*.*?\*/\s*-?\}\}', ' ', program, flags=re.S)
    program = re.sub(r'\{\{.*?\}\}', ' ', program)
    hits = []
    # stack of frames: an object frame collects its field names and what each field's value holds
    stack = [{'kind': '', 'keys': set(), 'found': [], 'field': None, 'name': None, 'inherited': None, 'skip': False}]
    previous = ''
    for m in TOKEN.finditer(program):
        kind, tok = m.lastgroup, m.group()
        top = stack[-1]
        if kind == 'comment':
            continue
        if kind == 'open':
            inherited = None if tok == '{' else (top['field'] or top['inherited'])
            owner = top if tok == '{' else (top if top['kind'] == '{' else top.get('owner', top))
            skip = top['skip'] or (tok == '(' and (previous in MATCHERS or previous.endswith('_k') or previous == 'nd_k'))
            stack.append({'kind': tok, 'keys': set(), 'found': [], 'field': None, 'name': None, 'inherited': inherited, 'owner': owner, 'skip': skip})
        elif kind == 'close':
            if len(stack) > 1:
                frame = stack.pop()
                if frame['kind'] == '{':
                    hits.extend((f, s) for f, s in frame['found'] if f + 'Key' not in frame['keys'])
        elif top['kind'] == '{' and tok == ':' and top['name']:
            top['keys'].add(top['name'])
            top['field'] = top['name']
        elif top['kind'] == '{' and tok == ',':
            top['field'] = None
        elif kind in ('word', 'string') and top['kind'] == '{' and top['field'] is None:
            top['name'] = tok.strip('"')
        elif kind == 'string' and not top['skip'] and previous not in ('==', '!=') and english(tok):
            owner = top if top['kind'] == '{' else top.get('owner')
            field = top['field'] if top['kind'] == '{' else top['inherited']
            if owner is not None and owner['kind'] == '{' and field in FIELDS:
                owner['found'].append((field, tok[1:-1]))
        previous = tok
    return hits


def programs(path):
    """The jq of a template file: a .tpl helper whole; in a manifest, each `filter:` and `expression:` value."""
    text = open(path, encoding='utf-8').read()
    text = re.sub(r'\{\{-?\s*/\*.*?\*/\s*-?\}\}', ' ', text, flags=re.S)
    if path.endswith('.tpl'):
        return [text]
    lines, out, i = text.split('\n'), [], 0
    while i < len(lines):
        m = re.match(r'^(\s*)(?:- )?(?:filter|expression):\s*(.*)$', lines[i])
        i += 1
        if not m:
            continue
        indent, value = len(lines[i - 1]) - len(lines[i - 1].lstrip()) + (2 if lines[i - 1].lstrip().startswith('- ') else 0), m.group(2)
        block = [] if re.match(r'^[|>][-+0-9]*$', value) else [value]
        while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
            block.append(lines[i])
            i += 1
        program = '\n'.join(block).strip()
        if len(program) > 1 and program[0] == program[-1] == "'":
            program = program[1:-1].replace("''", "'")
        out.append(program)
    return out


def control():
    found = lambda p: [f for f, _ in scan(p)]
    cases = [
        ('a sentence in a row', '{ title: ("Cluster " + .name), cta: "Open cluster" }', ['title', 'cta']),
        ('a branch', '{ tag: (if .x == "Down" then "Not ready" else empty end) }', ['tag']),
        ('keys beside them', '{ title: "Open cluster", titleKey: "app.a.b.c" }', []),
        ('a comparison, a matcher, a path', '{ title: (if .s == "Ready Now" then .n else .m | test("^Not found") end), body: "/a/b" }', []),
        ('a field nobody reads', '{ tone: "Not ready" }', []),
        ('an inner object has its own keys', '{ rows: [ { title: "Open cluster" } ], titleKey: "app.a.b.c" }', ['title']),
        ('a comment', '# title: "Open cluster"\n{ a: 1 }', []),
    ]
    return [f'control: {name}: wanted {want}, got {found(p)}' for name, p, want in cases if found(p) != want]


def main():
    problems = control()
    if problems:
        print('\n'.join(f'[FAIL] {p}' for p in problems))
        return len(problems)
    print('[PASS] control: a sentence in a field with no key is found; a keyed field, a comparison, a matcher, a path and a comment are not')
    root = os.path.join(HERE, '..')
    files = sorted(glob.glob(os.path.join(root, 'helm', '*', 'templates', '**', '*.yaml'), recursive=True)
                   + glob.glob(os.path.join(root, 'helm', '*', 'templates', '**', '*.tpl'), recursive=True))
    if not files:
        print('lint-jq-sentences: FAILED: found ZERO template files.')
        return 1
    found = {}
    for path in files:
        for program in programs(path):
            for field, sentence in scan(program):
                k = f'{os.path.relpath(path, root)} {field}: {sentence}'
                found[k] = found.get(k, 0) + 1
    total = sum(found.values())
    if '--write' in sys.argv:
        with open(KNOWN_FILE, 'w', encoding='utf-8') as out:
            json.dump(found, out, indent=1, ensure_ascii=False, sort_keys=True)
            out.write('\n')
        print(f'wrote {len(found)} entries, {total} hits, to {KNOWN_FILE}')
        return 0
    known = json.load(open(KNOWN_FILE, encoding='utf-8')) if os.path.exists(KNOWN_FILE) else {}
    bad = [f'{k}: an English sentence written in jq with no <field>Key beside it' for k, n in sorted(found.items()) if n > known.get(k, 0)]
    bad += [f'{k}: listed in jq-sentences-known.json but keyed or gone: remove it (--write)' for k, n in sorted(known.items()) if found.get(k, 0) < n]
    for b in bad:
        print(f'[FAIL] {b}')
    print(f'lint-jq-sentences: {len(files)} template file(s), {total} English text(s) in jq without a key, {len(bad)} finding(s)')
    return min(len(bad), 125)


if __name__ == '__main__':
    sys.exit(main())
