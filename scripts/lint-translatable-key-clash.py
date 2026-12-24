#!/usr/bin/env python3
"""A list row's message key must not sit beside a field the frontend translates in place.

A Listy item template can name the row field that holds a message key: `footerKeyField: footKey` (the
`*KeyField` and `*ParamsField` slots, itemTemplate.ts). The frontend resolves every `<name>Key` it finds in
the data, before the widget sees it, for each <name> it lists as translatable
(ui/src/i18n/translatableFields.generated.ts, resolveKeys.ts): the `<name>` field takes the translated text and
the `<name>Key` field is REMOVED. So a row that carries `footerKey` for a slot that shows something else
(`footer: '{footerLabel}'`) is handed a row with no `footerKey`: the slot shows its English literal for everyone,
and the tile footer of the 1.8.239 marketplace was English on an Italian page for that reason. The same row
field named `footKey` is not touched, because `foot` is not a translatable name.

The rule, per `<slot>KeyField: <name>Key` in a chart template where <name> is translatable: fine when the
slot itself shows `{<name>}` (the frontend translates that field in place, and the key field is not needed
anyway); broken in every other case, including a slot whose value is not in the file. The fix is a row field
whose name is not translatable (`footKey`, `footLabel`), as marketplace-grid does.

  lint-translatable-key-clash.py [--list FILE]   --list: a translatableFields.generated.ts to read instead of the
                                                 frontend's main (offline runs, the controls)
Runs its own controls first. Exit 1 on a finding.
"""
import glob
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
LIST_URL = 'https://raw.githubusercontent.com/krateo-platformops/frontend/main/ui/src/i18n/translatableFields.generated.ts'
KEYFIELD = re.compile(r'^(\s*)([A-Za-z]+)KeyField:\s*["\']?([A-Za-z]+)["\']?\s*$')


def translatable(text):
    names = set(re.findall(r"^\s+'([A-Za-z]+)',\s*$", text, re.M))
    if len(names) < 20:
        raise SystemExit(f'read only {len(names)} translatable names: the list changed shape, so this check would pass on nothing')
    return names


def indent(line):
    return len(line) - len(line.lstrip(' '))


def findings(lines, names, where):
    out = []
    for n, line in enumerate(lines):
        m = KEYFIELD.match(line)
        if not m:
            continue
        ind, slot, field = len(m.group(1)), m.group(2), m.group(3)
        if not field.endswith('Key') or field[:-3] not in names:
            continue
        stem = field[:-3]
        shown = None
        for rng in (range(n - 1, -1, -1), range(n + 1, len(lines))):
            for i in rng:
                t = lines[i]
                if not t.strip() or t.strip().startswith('{{'):
                    continue
                if indent(t) < ind:
                    break
                if indent(t) == ind and re.match(rf'\s*{slot}:', t):
                    shown = t.split(':', 1)[1].strip()
                    break
            if shown is not None:
                break
        if shown is not None and re.search(r'\{' + stem + r'\}', shown):
            continue
        out.append(f'{where}:{n + 1}: {slot}KeyField: {field} names a row field the frontend strips ("{stem}" is translatable); '
                   f'the slot shows {shown!r}. Use a field that is not translatable, e.g. {stem}Msg')
    return out


def controls(names):
    """The check must see the failure it exists for, and let the fixed spellings through."""
    broken = ["      footer: '{footerLabel}'", '      footerKeyField: footerKey']
    assert len(findings(broken, names, 'c')) == 1, 'control: footerKeyField footerKey beside a slot that shows another field must be a finding'
    assert findings(["      footer: '{footer}'", '      footerKeyField: footerKey'], names, 'c') == [], 'control: the slot that shows {footer} is translated in place'
    assert findings(["      footer: '{footLabel}'", '      footerKeyField: footKey'], names, 'c') == [], 'control: footKey is not a translatable name'
    assert len(findings(['      footerKeyField: footerKey'], names, 'c')) == 1, 'control: a slot with no value in the file is a finding'
    assert findings(["      other: x", '      footerKeyField: footerKey', "      footer: '{footer}'"], names, 'c') == [], 'control: the slot may follow its key field'


def main():
    import _args
    _args.check(valued=('--list',))
    if '--list' in sys.argv:
        text = open(sys.argv[sys.argv.index('--list') + 1], encoding='utf-8').read()
    else:
        text = urllib.request.urlopen(LIST_URL, timeout=30).read().decode('utf-8')
    names = translatable(text)
    controls(names)
    files = sorted(glob.glob(os.path.join(REPO, 'helm', '*', 'templates', '*.yaml')) + glob.glob(os.path.join(REPO, 'helm', '*', 'templates', '*.tpl')))
    bad, pairs = [], 0
    for f in files:
        lines = open(f, encoding='utf-8').read().split('\n')
        pairs += sum(1 for l in lines if KEYFIELD.match(l))
        bad += findings(lines, names, os.path.relpath(f, REPO))
    for b in bad:
        print('FAIL ' + b)
    print(f'lint-translatable-key-clash: {len(names)} translatable names, {pairs} *KeyField slots in {len(files)} templates, {len(bad)} finding(s)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
