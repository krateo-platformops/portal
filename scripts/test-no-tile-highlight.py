#!/usr/bin/env python3
"""Stat tiles keep a neutral border (Diego, 2026-11-30): colour lives on the number only.

Frontend's Listy draws a statistic tile's border in the tile's colour whenever `highlight` is ABSENT
(itemTemplate.ts resolveHighlight: "Absent: the border follows `color`"); only a `highlight` that
resolves to something other than 'true' leaves it neutral. So neutrality is stated, not left to a
default: every `rowVariant: statistic` itemTemplate in helm/*/templates binds the literal
`highlight: 'false'`, and nothing computes a `highlight` (portal.tileDefs' tilePaint and every
RESTAction emit `color` only), so no condition can turn a border on.

Checks, over the chart templates as written:
  1. every statistic itemTemplate carries `highlight: 'false'`, at its own indent;
  2. no other `highlight:` is bound or emitted in a template (a `'{highlight}'` binding, a jq
     `highlight:` key, `highlight: true`), comments aside.
CONTROLS: a statistic template with the line removed, one bound to '{highlight}', one set to 'true',
and a jq object emitting `highlight: true` are each caught.
"""
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STAT = re.compile(r'^(\s*)rowVariant: statistic\s*$')
NEUTRAL = re.compile(r"^\s*highlight: 'false'\s*$")
ANY = re.compile(r'\bhighlight\s*:')


def uncommented(text):
    """The text with every {{/* ... */}} and {{- /* ... */ -}} comment blanked, line count kept."""
    return re.sub(r'\{\{-?\s*/\*.*?\*/\s*-?\}\}', lambda m: '\n' * m.group(0).count('\n'), text, flags=re.S)


def problems(name, text):
    out, lines = [], uncommented(text).split('\n')
    for i, line in enumerate(lines):
        m = STAT.match(line)
        if m:
            ind = len(m.group(1))
            block = []
            for nxt in lines[i + 1:]:
                if nxt.strip() and len(nxt) - len(nxt.lstrip()) < ind:
                    break
                block.append(nxt)
            own = [b for b in block if len(b) - len(b.lstrip()) == ind and ANY.search(b)]
            if not any(NEUTRAL.match(b) for b in own) or len(own) != 1:
                out.append(f"{name}:{i + 1}: a statistic itemTemplate must bind exactly `highlight: 'false'` "
                           "(absent, frontend draws the border in the tile's colour)")
        if ANY.search(line) and not NEUTRAL.match(line):
            stripped = line.strip()
            if not stripped.startswith(('#', '{{/*', '{{-', '*', '//')):
                out.append(f'{name}:{i + 1}: `highlight` is bound or emitted: {stripped[:100]}')
    return out


def main():
    files = sorted(glob.glob(os.path.join(ROOT, 'helm', '*', 'templates', '*')))
    texts = {os.path.relpath(f, ROOT): open(f, encoding='utf-8').read() for f in files if os.path.isfile(f)}
    stat_files = {n for n, t in texts.items() if STAT.search(t) or re.search(r'^\s*rowVariant: statistic', t, re.M)}
    failed = 0

    # CONTROLS, on a real statistic template.
    sample_name = next(n for n in sorted(stat_files) if 'alerts-stats' in n)
    sample = texts[sample_name]
    assert not problems(sample_name, sample), 'the sample must pass before it is mutated'
    neutral_line = "      highlight: 'false'"
    assert neutral_line in sample
    controls = {
        'a statistic template without the binding': sample.replace(neutral_line + '\n', ''),
        "a statistic template bound to '{highlight}'": sample.replace("'false'", "'{highlight}'"),
        "a statistic template set to 'true'": sample.replace("'false'", "'true'"),
        'a jq object emitting highlight': sample + "\n  expression: '${ { color: \"red\", highlight: true } }'\n",
    }
    for label, text in controls.items():
        caught = bool(problems(sample_name, text))
        failed += not caught
        print(f'[{"PASS" if caught else "FAIL"}] control: {label} is caught')

    found = []
    for name, text in texts.items():
        found += problems(name, text)
    for p in found:
        print(f'[FAIL] {p}')
    failed += len(found)
    n = sum(len(re.findall(r'^\s*rowVariant: statistic\s*$', t, re.M)) for t in texts.values())
    if not found:
        print(f"[PASS] {n} statistic itemTemplate(s) in {len(stat_files)} template(s) bind highlight: 'false'; nothing emits a highlight")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
