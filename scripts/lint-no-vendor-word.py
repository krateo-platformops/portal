#!/usr/bin/env python3
"""No text a customer reads names the support product.

The service desk pages are for the platform's customers, who read "service desk", never the product behind it. A text names its product only
in a place nobody reads: a resource or field name (ZendeskRequest, zendeskrequests, {zendesk}), a comment, a setting where an administrator
picks the product by name.

The rule is on the SOURCE of every chart template: outside comments, the word `Zendesk` (capital Z, standing alone: not ZendeskRequest, not
zendesk-requests) may not appear. A resource name is CamelCase or lower case, a sentence says "Zendesk" with a capital Z. A place that must
keep the word (an administrator's setting, an RBAC rule's comment-free name) is listed in ALLOWED with its reason.

Usage: lint-no-vendor-word.py. Exit code = number of findings.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

WORD = re.compile(r'(?<![A-Za-z])Zendesk(?![A-Za-z])')
# path -> reason, for a template that must name the product.
ALLOWED = {}


def visible_lines(text):
    """(line number, line) outside `{{/* */}}` blocks and `#` comments (a whole-line comment, or ` # ` after code with no quote after it)."""
    text = re.sub(r'\{\{-?\s*/\*.*?\*/\s*-?\}\}', lambda m: '\n' * m.group(0).count('\n'), text, flags=re.S)
    for n, line in enumerate(text.split('\n'), 1):
        stripped = line.strip()
        if stripped.startswith('#'):
            continue
        m = re.search(r'\s#\s', line)
        if m and line[:m.start()].count('"') % 2 == 0 and line[:m.start()].count("'") % 2 == 0:
            line = line[:m.start()]
        yield n, line


def findings(root):
    out = []
    for path in sorted(glob.glob(os.path.join(root, 'helm', '*', 'templates', '*'))):
        rel = os.path.relpath(path, root)
        if rel in ALLOWED or not path.endswith(('.yaml', '.tpl')):
            continue
        for n, line in visible_lines(open(path, encoding='utf-8').read()):
            if WORD.search(line):
                out.append(f'{rel}:{n}: {line.strip()[:120]}')
    return out


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, 'helm', 'x', 'templates')
        os.makedirs(d)
        open(os.path.join(d, 'a.yaml'), 'w').write('{{/* Zendesk in a comment */}}\n# Zendesk here too\nkind: ZendeskRequest\nname: zendesk-requests\ntext: "Sent to Zendesk"\nlabel: "x" # Zendesk after code\ntitle: Zendesk #\n')
        got = findings(tmp)
        assert len(got) == 2 and got[0].endswith('text: "Sent to Zendesk"') and got[1].endswith('title: Zendesk #'), got


def main():
    selftest()
    found = findings(REPO)
    for f in found:
        print('FAIL: ' + f)
    print(f'{"ok" if not found else "FAIL"}: {len(found)} finding(s)')
    return len(found)


if __name__ == '__main__':
    sys.exit(min(main(), 255))
