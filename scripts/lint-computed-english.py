#!/usr/bin/env python3
"""A visible text a widget COMPUTES from an English sentence has a catalog key beside it, or is listed with a reason.

WHY THIS EXISTS. A widget whose text is a static literal gets a `<field>Key` (lint-chart-keys pins it). A widgetDataTemplate that COMPUTES the text
(`forPath: text`, a jq expression holding "The quota could not be read: …") is easy to leave out: the page works, in English, for everyone, and nothing
fails. The sweep of 24 December 2026 found about fifteen of them (incident buttons, the audit note of a composition, the empty states of the clusters
page, ...). This lint finds the next one.

THE RULE, over EVERY chart rendered with defaults: a widgetDataTemplate whose `forPath` ends in a translatable field name (scripts/_translatable_fields.py:
text, title, label, description, tooltip, disabledReason, ... never a `…Key` or `…Params`) and whose expression holds a string literal that reads as an
English sentence (three or more words, one of them a common function word) must have beside it, in the same widget, either
  - a forPath of `<field>Key` (the key is computed), or
  - a static widgetData `<field>Key` that names an "app.…" key, or
  - an expression that itself writes `<field>Key: "app.…"` in a computed item;
otherwise the widget and field must be listed in scripts/fixtures/computed-english-allow.json with a reason. An entry that is no longer needed is refused.

WHAT IT CANNOT SEE (it says so rather than staying quiet): a text built in a RESTAction's filter and passed on (the widget only copies it), text of fewer than
three words, a sentence assembled from pieces with no literal of three words, and a widget that no chart renders by default. Those need a person's reading.

Usage: lint-computed-english.py [--write]. Exit code = findings (capped at 125). Runs a control first.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--write',))
import importlib.util
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _translatable_fields import TRANSLATABLE_FIELD_NAMES  # noqa: E402

spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)

ALLOW_FILE = os.path.join(HERE, 'fixtures', 'computed-english-allow.json')
TEXT_FIELDS = frozenset(n for n in TRANSLATABLE_FIELD_NAMES if not n.endswith('Key') and not n.endswith('Params'))
LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"')
WORD = re.compile(r"[A-Za-z][A-Za-z’']*")
FUNCTION_WORD = re.compile(r'\b(the|a|an|is|are|no|not|you|your|this|that|to|of|for|in|on|has|have|can|could|will|was|and|or|with|from|it|its|be|by|at|as|when|so|if|there)\b', re.I)


def sentences(expression):
    out = []
    for m in LITERAL.finditer(expression):
        s = m.group(1).replace('\\"', '"')
        if s.startswith('app.') or (' ' not in s and '/' in s):
            continue
        if len(s.split()) >= 3 and len(WORD.findall(s)) >= 3 and FUNCTION_WORD.search(s):
            out.append(s)
    return out


def last_segment(path):
    return re.split(r'[.\[\]]+', str(path).strip('.'))[-1] if path else ''


def findings_in(docs, label):
    """[(key, sentence)] for every computed text with an English sentence and no key beside it."""
    out = []
    for d in docs:
        if 'widgets.templates' not in d.get('apiVersion', ''):
            continue
        spec_ = d.get('spec') or {}
        wd = spec_.get('widgetData') or {}
        tmpl = [t for t in (spec_.get('widgetDataTemplate') or []) if isinstance(t, dict)]
        paths = {str(t.get('forPath') or '') for t in tmpl}
        for t in tmpl:
            fp = str(t.get('forPath') or '')
            field = last_segment(fp)
            if field not in TEXT_FIELDS or 'payloadToOverride' in fp:
                continue   # a payload a button sends is data for the API, not a text a person reads
            expr = str(t.get('expression') or '')
            found = sentences(expr)
            if not found:
                continue
            base = fp[:len(fp) - len(field)]
            keyed = (base + field + 'Key') in paths
            if not base:
                v = wd.get(field + 'Key')
                keyed = keyed or (isinstance(v, str) and v.startswith('app.'))
            if re.search(r'\b' + re.escape(field) + r'Key\s*:\s*[^,}]*"app\.', expr) or re.search(r'\.[A-Za-z_][A-Za-z0-9_.]*Key\b', expr) and '"app.' in expr:
                keyed = True
            if not keyed:
                out.append((f"{label} {d.get('kind')}/{(d.get('metadata') or {}).get('name')} {fp}", found[0]))
    return out


def control():
    w = lambda wd, tpl: [{'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'Paragraph', 'metadata': {'name': 'x'}, 'spec': {'widgetData': wd, 'widgetDataTemplate': tpl}}]
    sentence = '${ if .a then "The quota could not be read." else "" end }'
    problems = []
    if not findings_in(w({'text': ''}, [{'forPath': 'text', 'expression': sentence}]), 'c'):
        problems.append('control: a computed English sentence with no key was NOT found')
    for name, docs in (('a computed key beside it', w({'text': ''}, [{'forPath': 'text', 'expression': sentence}, {'forPath': 'textKey', 'expression': '${ "app.x.y.z" }'}])),
                       ('a static key beside it', w({'text': '', 'textKey': 'app.x.y.z'}, [{'forPath': 'text', 'expression': sentence}])),
                       ('a one-word value', w({}, [{'forPath': 'text', 'expression': '${ "Pending" }'}])),
                       ('a key field itself', w({}, [{'forPath': 'textKey', 'expression': '${ "app.x.y.z" }'}])),
                       ('a field no one translates', w({}, [{'forPath': 'items', 'expression': sentence}]))):
        if findings_in(docs, 'c'):
            problems.append(f'control: {name} was reported')
    return problems


def main():
    problems = control()
    if problems:
        for p in problems:
            print(f'[FAIL] {p}')
        return len(problems)
    print('[PASS] control: a computed English sentence with no key is found; a key beside it (computed or static), a one-word value and a field no one translates are not')
    if not dangling.CHARTS:
        print('lint-computed-english: FAILED: discovered ZERO charts.')
        return 1
    found = {}
    for chart in dangling.CHARTS:
        text = dangling.render_text(chart, ())
        if text is None:
            print(f'lint-computed-english: FAILED: {os.path.basename(chart)} did not render')
            return 1
        for key, sentence in findings_in([d for d in yaml.safe_load_all(text) if isinstance(d, dict)], os.path.basename(chart)):
            found[key] = sentence
    if '--write' in sys.argv:
        old = json.load(open(ALLOW_FILE)) if os.path.exists(ALLOW_FILE) else {}
        new = {k: old.get(k, {'sentence': v, 'reason': 'TODO'}) for k, v in sorted(found.items())}
        for k, v in new.items():
            v['sentence'] = found[k]
        json.dump(new, open(ALLOW_FILE, 'w'), indent=1, ensure_ascii=False)
        open(ALLOW_FILE, 'a').write('\n')
        print(f'wrote {len(new)} entries to {ALLOW_FILE}')
        return 0
    allow = json.load(open(ALLOW_FILE)) if os.path.exists(ALLOW_FILE) else {}
    bad = []
    for k, s in sorted(found.items()):
        if k not in allow:
            bad.append(f'{k}: computes an English sentence ("{s[:70]}") with no catalog key beside it and is not in scripts/fixtures/computed-english-allow.json')
    for k, v in sorted(allow.items()):
        if k not in found:
            bad.append(f'{k}: listed in computed-english-allow.json but it now has a key (or is gone): remove the entry')
        elif not isinstance(v.get('reason'), str) or not v['reason'].strip() or v['reason'].strip() == 'TODO':
            bad.append(f'{k}: the allow entry needs a reason')
    for b in bad:
        print(f'[FAIL] {b}')
    print(f'lint-computed-english: {len(dangling.CHARTS)} chart(s), {len(found)} computed English text(s) without a key, {len(allow)} listed, {len(bad)} finding(s)')
    return min(len(bad), 125)


if __name__ == '__main__':
    sys.exit(main())
