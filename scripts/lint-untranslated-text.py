#!/usr/bin/env python3
"""No English text of ours on an Italian page: every visible text of a widget has a catalog key beside it, or a reasoned exception.

WHY. lint-computed-english looks at three-word sentences a widgetDataTemplate computes, lint-jq-sentences at objects inside jq (with a list
of what is still English), lint-chart-keys at the keys already there. None of them reads a STATIC literal that never got a key, so "Sign in"
or a one-word column title stays English and nothing fails. This reads all of it from the RENDERED charts (defaults, and each flag on).

WHAT IS A FINDING (kind "widget": the text is shown; kind "judge": a person has to follow the path to a widget)
  1. a static widgetData text field (scripts/_translatable_fields.py), at any depth and in a Form's schema, holding English words, with no
     `<field>Key` beside it and not computed by a forPath;
  2. a widgetDataTemplate whose forPath is a text field and whose expression holds an English literal, with no key forPath, static key or
     key in the same jq object;
  3. a jq object in a widgetDataTemplate expression with a text field holding an English literal and no `<field>Key`; any other literal
     there of two or more words is "judge";
  4. in a RESTAction filter: the same objects, and every other literal of two or more words. All "judge".
THE BASELINE: scripts/fixtures/untranslated-text-baseline.json holds what is still not decided, per source file and text, with the number
of places. A text that is not there, or more places of one that is, turns the check red. Fewer is red too until --write-baseline
records it, and that only ever lowers: the list cannot grow by being rewritten.

Exceptions: scripts/fixtures/untranslated-text-exceptions.json, one entry per place {"where", "text", "reason"}. An entry with no reason, a
wildcard, or one that matches nothing is refused.

WHAT IT CANNOT SEE: a text a controller or an API writes (conditions, events, alert rule names, data), a widget no flag renders (`lookup`,
two flags at once, non-empty values), a single word alone bound to a variable or written outside a text field (unless a space or a value
joins it to more), a text in a field that is not on the translatable list and
is not a jq object field, whether a RESTAction's text is really shown, a key that has no entry in the frontend catalog (lint-chart-keys),
and anything the frontend draws itself.

Usage: lint-untranslated-text.py [--json FILE] [--write-baseline]. Exit code = new and vanished findings (capped at 125). Runs its controls first.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--write-baseline',), valued=('--json',))
import importlib.util
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from _translatable_fields import TRANSLATABLE_FIELD_NAMES  # noqa: E402


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dangling = load('dangling', 'lint-dangling-refs.py')
jqs = load('jqs', 'lint-jq-sentences.py')

EXCEPTIONS = os.path.join(HERE, 'fixtures', 'untranslated-text-exceptions.json')
TEXT = frozenset(n for n in TRANSLATABLE_FIELD_NAMES if not n.endswith(('Key', 'Params'))) | {'cta', 'meta'}
MATCHERS = jqs.MATCHERS | {'error', 'endswith', 'startswith', 'inside', 'in', 'getpath', 'select', 'index', 'rindex', 'strptime', 'strftime', 'strflocaltime', 'fromdate', 'join', 'env'}
WORD = re.compile(r"(?<![A-Za-z0-9_.\-/])[A-Za-z][a-z’']+(?![A-Za-z0-9_\-/]|\.[A-Za-z])")
UNITS = frozenset(('ms', 'px', 'min', 'sec', 'kib', 'mib', 'gib', 'vcpu'))


def english(text):
    """True when a person would read English words in it (not a key, a path, an identifier, a unit or an acronym)."""
    text = re.sub(r'`{3,}\w*', ' ', text)
    s = re.sub(r'\$\{[^}]*\}|\{[^{}]*\}|`[^`]*`|\b[a-z]+://\S+', ' ', text).strip()
    if not s or s.startswith(('app.', '/', '#', 'fa-', 'http')) or '/apis/' in s:
        return False
    words = [w for w in WORD.findall(s) if w.lower() not in UNITS]
    if not words:
        return False
    if len(s.split()) == 1:
        # a piece of a sentence ("\(.n) retries", " backoff"): the space or the value beside it shows that it is joined to more
        if (text != text.strip() or '{…}' in text) and re.fullmatch(r"[a-z]{2,}[a-z’']*[.,:;…?!)]*", s):
            return s.rstrip('.,:;…?!)') not in UNITS
        # one token: a capitalised word ("Pending", "Logs…"), not "krateo-system", "ms", "ConfigMap"
        return bool(re.fullmatch(r"[A-Z][a-z’']+[.:…?!]*", s))
    return True


def phrase(text):
    """Two or more words."""
    plain = re.sub(r'\{[^{}]*\}', ' ', text)
    return english(text) and len(WORD.findall(plain)) + len(re.findall(r'\b[A-Z]{2,}s?\b', plain)) >= 2


def tokens(program):
    """(kind, token) of a jq program. A string is one token even with \\( … ) in it; the code inside is read as code after it."""
    i, n = 0, len(program)
    simple = re.compile(r'(?P<comment>#[^\n]*)|(?P<open>[{\[(])|(?P<close>[}\])])|(?P<cmp>==|!=)|(?P<sep>[,:|;])|(?P<word>[$.@]?[A-Za-z_][A-Za-z0-9_]*)|(?P<other>\S)')
    while i < n:
        c = program[i]
        if c.isspace():
            i += 1
            continue
        if c == '"':
            out, inner, i = [], [], i + 1
            while i < n and program[i] != '"':
                if program.startswith('\\(', i):
                    depth, j, quoted = 1, i + 2, False
                    while j < n and depth:
                        d = program[j]
                        if quoted:
                            if d == '\\':
                                j += 1
                            elif d == '"':
                                quoted = False
                        elif d == '"':
                            quoted = True
                        elif d in '()':
                            depth += 1 if d == '(' else -1
                        j += 1
                    inner.append(program[i + 2:j - 1])
                    out.append('{…}')
                    i = j
                elif re.match(r'\\u[0-9a-fA-F]{4}', program[i:i + 6]):
                    out.append(chr(int(program[i + 2:i + 6], 16)))
                    i += 6
                elif program[i] == '\\' and i + 1 < n:
                    out.append(program[i + 1] if program[i + 1] in '"\\' else ' ')
                    i += 2
                else:
                    out.append(program[i])
                    i += 1
            i += 1
            yield 'string', ''.join(out)
            for code in inner:
                yield 'open', '('
                yield from tokens(code)
                yield 'close', ')'
            continue
        m = simple.match(program, i)
        i = m.end()
        yield m.lastgroup, m.group()


def literals(program):
    """[(field or None, literal, keyed)] for every English literal of a jq program that can reach a person."""
    program = re.sub(r'\{\{.*?\}\}', ' ', program, flags=re.S).strip()
    if program.startswith('${') and program.endswith('}'):
        program = program[2:-1]   # the widget's ${ … } wrapper is not a jq object
    out = []
    stack = [{'kind': '', 'keys': set(), 'found': [], 'field': None, 'name': None, 'inherited': None, 'skip': False, 'owner': None}]
    previous = ''
    for kind, tok in tokens(program):
        top = stack[-1]
        if kind == 'comment':
            continue
        if kind == 'open':
            inherited = None if tok == '{' else (top['field'] or top['inherited'])
            owner = top if top['kind'] == '{' else top['owner']
            skip = top['skip'] or (tok == '(' and (previous in MATCHERS or previous.endswith('_k')))
            stack.append({'kind': tok, 'keys': set(), 'found': [], 'field': None, 'name': None, 'inherited': inherited, 'owner': owner, 'skip': skip})
        elif kind == 'close':
            if len(stack) > 1:
                frame = stack.pop()
                out.extend((f, s, f + 'Key' in frame['keys']) for f, s in frame['found'])
        elif top['kind'] == '{' and tok == ':' and top['name']:
            top['keys'].add(top['name'])
            top['field'] = top['name']
        elif top['kind'] == '{' and tok == ',':
            top['field'] = None
        elif kind in ('word', 'string') and top['kind'] == '{' and top['field'] is None:
            top['name'] = tok
        elif kind == 'string' and tok.lstrip().startswith('${'):
            out.extend(literals(tok.strip()))   # an expression kept in a string: read it as code
        elif kind == 'string' and not top['skip'] and previous not in ('==', '!=') and english(tok):
            owner = top if top['kind'] == '{' else top['owner']
            field = top['field'] if top['kind'] == '{' else top['inherited']
            if owner is not None and field:
                owner['found'].append((field, tok))
            else:
                out.append((None, tok, False))
        previous = tok
    for frame in stack:
        out.extend((f, s, f + 'Key' in frame['keys']) for f, s in frame['found'])
    return out


def piece(text):
    """A piece of a sentence: joined to more by a space or a value (" retry", " backoff", "carries ")."""
    return text != text.strip() or '{…}' in text


def last_segment(path):
    return re.split(r'[.\[\]]+', str(path).strip('.[]'))[-1] if path else ''


def norm(path):
    return re.sub(r'\[(\d+)\]', r'.\1', str(path)).strip('.')


def check_doc(d):
    """[{path, text, place, kind}] of one rendered widget or RESTAction."""
    out = []
    spec = d.get('spec') or {}

    def add(path, text, place, kind):
        out.append({'path': path, 'text': ' '.join(text.split()), 'place': place, 'kind': kind})

    if d.get('kind') == 'RESTAction':
        programs = [('filter', spec.get('filter'))] + [(f"api[{s.get('name', i)}].filter", s.get('filter'))
                                                       for i, s in enumerate(spec.get('api') or []) if isinstance(s, dict)]
        for where, program in programs:
            for field, text, keyed in literals(str(program or '')):
                if not keyed and (field in TEXT or phrase(text) or piece(text)):
                    add(f'{where} {field or "-"}', text, 'RESTAction filter', 'judge')
        return out
    if 'widgets.templates' not in d.get('apiVersion', ''):
        return out
    wd = spec.get('widgetData') or {}
    templates = [t for t in spec.get('widgetDataTemplate') or [] if isinstance(t, dict)]
    computed = {norm(t.get('forPath') or '') for t in templates}

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                here = f'{path}{k}'
                if k == 'oneOf' and node.get('format') == 'iso3166-alpha2':
                    continue   # the frontend names a country from its code in the person's language; the title is the fallback
                if here in computed and not isinstance(v, str):
                    continue   # the whole value is computed; this is its fallback, and the expression is judged on its own
                if here.startswith('actions.') and k == 'payloadToOverride':
                    continue
                if k in ('stringSchema', 'schema') and isinstance(v, str) and v.strip():
                    try:
                        walk(json.loads(v), here + '.')
                    except ValueError:
                        pass
                elif isinstance(v, str) and v.startswith('${') and k in TEXT:
                    # an expression written straight into widgetData: its literals are what a person can read
                    for _, text, keyed in literals(v):
                        if not keyed and phrase(text):
                            add(here, text, 'expression in widgetData', 'widget')
                elif isinstance(v, str):
                    if k not in TEXT or not english(v) or here in computed:
                        continue
                    if k == 'value' and ('label' in node or 'key' in node or 'labelKey' in node):
                        continue
                    if node.get(k + 'KeyField') or (k == 'label' and str(node.get('key', '')).startswith('app.')):
                        continue   # the key is read from the row (`<x>KeyField`) or stands as `key`
                    key = node.get(k + 'Key')
                    if (isinstance(key, str) and key.startswith('app.')) or f'{path}{k}Key' in computed:
                        continue
                    add(here, v, 'static widgetData', 'widget')
                else:
                    walk(v, here + '.')
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f'{path}{i}.')

    walk(wd, '')
    for t in templates:
        target = norm(t.get('forPath') or '')
        field = last_segment(target)
        if field.endswith(('Key', 'Params')) or 'payloadToOverride' in target:
            continue
        expression = str(t.get('expression') or '')
        base = target[:len(target) - len(field)]
        holder = wd
        for part in [p for p in base.split('.') if p]:
            try:
                holder = holder[int(part)] if isinstance(holder, list) else holder.get(part, {})
            except (IndexError, ValueError, AttributeError):
                holder = {}
        static = holder.get(field + 'Key') if isinstance(holder, dict) else None
        has_key = base + field + 'Key' in computed or (isinstance(static, str) and static.startswith('app.'))
        for inner, text, keyed in literals(expression):
            if keyed:
                continue
            if inner is None and field in TEXT:
                if not has_key:
                    add(f'forPath {target}', text, 'widgetDataTemplate', 'widget')
            elif inner in TEXT:
                add(f'forPath {target} {inner}', text, 'item built in jq', 'widget')
            elif (phrase(text) or piece(text)) and not has_key:
                add(f'forPath {target} {inner or "-"}', text, 'item built in jq', 'judge')
    return out


def exception_findings(found, entries):
    """(remaining findings, problems of the exception file)."""
    problems, listed = [], {}
    for e in entries:
        where, text, reason = e.get('where', ''), e.get('text', ''), e.get('reason', '')
        if not isinstance(reason, str) or len(reason.strip()) < 10:
            problems.append(f'exception {where} "{text}": needs a reason')
        elif not where or not text or '*' in where:
            problems.append(f'exception {where!r} "{text}": names exactly one place and one text, no wildcard')
        else:
            listed[(where, text)] = reason
    used, left = set(), []
    for f in found:
        k = (f['where'], f['text'])
        if k in listed:
            used.add(k)
        else:
            left.append(f)
    problems += [f'exception {w} "{t}": matches nothing any more, remove it' for w, t in sorted(set(listed) - used)]
    return left, problems


BASELINE = os.path.join(HERE, 'fixtures', 'untranslated-text-baseline.json')


def counted(found):
    out = {}
    for f in found:
        per = out.setdefault(f['file'], {})
        per[f['text']] = per.get(f['text'], 0) + 1
    return out


def against(baseline, now):
    """(new, gone): [(file, text, places)] beyond the baseline, and in the baseline but no longer found."""
    new, gone = [], []
    for file in sorted(set(baseline) | set(now)):
        a, b = baseline.get(file, {}), now.get(file, {})
        for text in sorted(set(a) | set(b)):
            difference = b.get(text, 0) - a.get(text, 0)
            if difference > 0:
                new.append((file, text, difference))
            elif difference < 0:
                gone.append((file, text, -difference))
    return new, gone


def controls():
    w = lambda wd, tpl=None: {'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'Listy', 'metadata': {'name': 'x'},
                             'spec': {'widgetData': wd, 'widgetDataTemplate': tpl or []}}
    ra = lambda f: {'apiVersion': 'templates.krateo.io/v1', 'kind': 'RESTAction', 'metadata': {'name': 'r'}, 'spec': {'filter': f}}
    s = 'The quota could not be read.'
    found = (('static sentence', w({'text': s})), ('static one word', w({'columns': [{'title': 'Status'}]})),
             ('Form stringSchema title', w({'stringSchema': json.dumps({'properties': {'a': {'title': 'Your name'}}})})),
             ('template sentence', w({}, [{'forPath': 'text', 'expression': '${ if .a then "%s" else "" end }' % s}])),
             ('template with interpolation', w({}, [{'forPath': 'text', 'expression': '${ "\\(.n) draft\\(if .n == 1 then "" else "s" end) waiting" }'}])),
 ('sentence piece', w({}, [{'forPath': 'text', 'expression': '${ (.n | tostring) + " retries" }'}])),
 ('expression in widgetData', w({'message': '${ .m // "%s" }' % s})),
 ('sentence piece in a RESTAction', ra('{rows: [((.n | tostring) + " backoff")]}')),
             ('item in jq', w({}, [{'forPath': 'dataSource', 'expression': '${ [{label: "All items", v: 1}] }'}])),
             ('RESTAction row', ra('{rows: [{title: "Open cluster"}]}')), ('RESTAction variable', ra('"%s" as $t | {title: $t}' % s)))
    clean = (('static with key', w({'text': s, 'textKey': 'app.x.y.z'})),
             ('template with key forPath', w({}, [{'forPath': 'text', 'expression': '${ "%s" }' % s}, {'forPath': 'textKey', 'expression': '${ "app.x.y.z" }'}])),
             ('template with static key', w({'textKey': 'app.x.y.z'}, [{'forPath': 'text', 'expression': '${ "%s" }' % s}])),
             ('item in jq with key', w({}, [{'forPath': 'dataSource', 'expression': '${ [{label: "All items", labelKey: "app.x.y.z"}] }'}])),
             ('RESTAction row with key', ra('{rows: [{title: "Open cluster", titleKey: "app.x.y.z"}]}')),
 ('unit beside a value', w({}, [{'forPath': 'text', 'expression': '${ "\\(.n) ms" }'}])),
 ('fallback under a computed object', w({'confirmation': {'title': s}}, [{'forPath': 'confirmation', 'expression': '${ .c }'}])),
             ('a value beside its labelKey', w({'legendLabels': [{'value': 'Alerts', 'labelKey': 'app.x.y.z'}]})),
             ('a text whose key a KeyField names', w({'disabledReason': s, 'disabledReasonKeyField': 'why'})),
 ('country names under the code format', w({'schema': {'properties': {'c': {'format': 'iso3166-alpha2', 'oneOf': [{'const': 'TD', 'title': 'Chad'}]}}}})),
             ('comparison, matcher, identifier, unit', w({'title': 'krateo-system', 'suffix': 'ms'}, [{'forPath': 'text', 'expression': '${ if .a == "Not Ready now" then .b else (.c | test("^Not found here")) end }'}])))
    problems = [f'control: {name} without a key was NOT found' for name, d in found if not check_doc(d)]
    problems += [f'control: {name} was reported: {check_doc(d)}' for name, d in clean if check_doc(d)]
    one = [{'where': 'c Listy/x text', 'text': s}]
    if not exception_findings(one, [{'where': 'c Listy/x text', 'text': s}])[1]:
        problems.append('control: an exception without a reason was NOT refused')
    if not exception_findings(one, [{'where': 'c *', 'text': s, 'reason': 'a long enough reason'}])[1]:
        problems.append('control: a wildcard exception was NOT refused')
    if not exception_findings([], [{'where': 'c Listy/x text', 'text': s, 'reason': 'a long enough reason'}])[1]:
        problems.append('control: an unused exception was NOT refused')
    if exception_findings(one, [{'where': 'c Listy/x text', 'text': s, 'reason': 'a long enough reason'}]) != ([], []):
        problems.append('control: a reasoned exception did not apply')
    base = {'a.yaml': {'One two': 2}}
    for name, now, want in (('the same', {'a.yaml': {'One two': 2}}, (0, 0)), ('a new text', {'a.yaml': {'One two': 2, 'Three four': 1}}, (1, 0)),
                            ('another place of an old text', {'a.yaml': {'One two': 3}}, (1, 0)), ('a repaired one', {'a.yaml': {'One two': 1}}, (0, 1)),
                            ('a new file', {'a.yaml': {'One two': 2}, 'b.yaml': {'One two': 1}}, (1, 0))):
        if tuple(map(len, against(base, now))) != want:
            problems.append(f'control: the baseline with {name}: expected {want}, got {against(base, now)}')
    return problems


def source_line(chart, template, text, path):
    """(file, line) where the text is written: the manifest, else a helper of the chart."""
    base = os.path.join(chart, 'templates')
    helpers = sorted(os.path.join(r, f) for r, _, fs in os.walk(base) for f in fs if f.endswith('.tpl'))
    first = os.path.join(chart, template)
    needle = max(text.split('{…}'), key=len).strip()[:40]
    data = sorted(os.path.join(r, f) for r, _, fs in os.walk(os.path.join(chart, 'files')) for f in fs)
    needles = [needle, max(re.split(r'["\\’\']', needle), key=len)]
    for needle, file in [(x, f) for x in needles for f in [first] + helpers + data]:
        if os.path.isfile(file):
            # comments are blanked, line numbers kept: a text quoted in one is not where it is written
            source = re.sub(r'\{\{-?\s*/\*.*?\*/\s*-?\}\}', lambda c: '\n' * c.group().count('\n'), open(file, encoding='utf-8').read(), flags=re.S)
            for n, line in enumerate(source.split('\n'), 1):
                if line.lstrip().startswith('#'):
                    continue
                line = re.sub(r'\\u0027', "'", line)
                if needle and (needle in line or needle in line.replace('\\"', '"').replace("''", "'")):
                    return os.path.relpath(file, REPO), n
    return os.path.relpath(first, REPO), 0


def main():
    problems = controls()
    if problems:
        print('\n'.join(f'[FAIL] {p}' for p in problems))
        return min(len(problems), 125)
    print('[PASS] controls: a text with no key is found as static widgetData, in a template and in a jq item; with a key it is not; an exception without a reason is refused')
    if not dangling.CHARTS:
        print('lint-untranslated-text: FAILED: discovered ZERO charts.')
        return 1
    found, widgets, restactions, renders = {}, set(), set(), 0
    for chart in dangling.CHARTS:
        name = os.path.basename(chart)
        for sets in [()] + [(f'{p}={v}',) for p, v in dangling.gate_flags(chart)]:
            text = dangling.render_text(chart, sets)
            if text is None:
                print(f'lint-untranslated-text: FAILED: {name} {list(sets)} did not render')
                return 1
            renders += 1
            for chunk in re.split(r'(?m)^---\s*$', text):
                m = re.search(r'(?m)^# Source: [^/]+/(.+)$', chunk)
                d = yaml.safe_load(chunk)
                if not isinstance(d, dict):
                    continue
                who = f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}"
                if 'widgets.templates' in d.get('apiVersion', ''):
                    widgets.add((name, who))
                elif d.get('kind') == 'RESTAction':
                    restactions.add((name, who))
                else:
                    continue
                for f in check_doc(d):
                    where = f"{name} {who} {f['path']}"
                    if (where, f['text']) in found:
                        continue
                    file, line = source_line(chart, m.group(1).strip() if m else '', f['text'], f['path'])
                    found[(where, f['text'])] = {'where': where, 'chart': name, 'resource': who, 'file': file, 'line': line,
                                                 'flag': ' '.join(sets), **f}
    if not widgets or not restactions:
        print(f'lint-untranslated-text: FAILED: read {len(widgets)} widget(s) and {len(restactions)} RESTAction(s).')
        return 1
    entries = json.load(open(EXCEPTIONS, encoding='utf-8')) if os.path.exists(EXCEPTIONS) else []
    left, bad = exception_findings(list(found.values()), entries)
    for b in bad:
        print(f'[FAIL] {b}')
    now = counted(left)
    baseline = json.load(open(BASELINE, encoding='utf-8')) if os.path.exists(BASELINE) else None
    if '--write-baseline' in sys.argv:
        if baseline is not None and against(baseline, now)[0]:
            for file, text, n in against(baseline, now)[0]:
                print(f'[FAIL] {file}: new, so the baseline is not rewritten: {text!r} ({n})')
            return 1
        with open(BASELINE, 'w', encoding='utf-8') as out:
            json.dump(now, out, indent=1, ensure_ascii=False, sort_keys=True)
            out.write('\n')
        baseline = now
    new, gone = against(baseline or {}, now)
    where = {}
    for f in left:
        where.setdefault((f['file'], f['text']), f"line {f['line']}, {f['where']}")
    for file, text, n in new:
        print(f'[FAIL] new English text with no catalog key: {file} ({where[(file, text)]}): {text!r} ({n} place(s))')
    for file, text, n in gone:
        print(f'[FAIL] {file}: {n} place(s) of {text!r} are in the baseline and no longer found: run --write-baseline')
    total = (f'lint-untranslated-text: {len(dangling.CHARTS)} chart(s), {renders} render(s), {len(widgets)} widget(s), {len(restactions)} RESTAction(s): '
             f"{sum(f['kind'] == 'widget' for f in left)} widget and {sum(f['kind'] == 'judge' for f in left)} to-be-judged place(s) in the baseline or new, "
             f'{len(found) - len(left)} excepted, {len(new)} new, {len(gone)} gone, {len(bad)} exception-file problem(s)')
    print(total)
    if '--json' in sys.argv:
        with open(sys.argv[sys.argv.index('--json') + 1], 'w', encoding='utf-8') as out:
            json.dump({'summary': total, 'findings': left}, out, indent=1, ensure_ascii=False)
    return min(len(new) + len(gone) + len(bad), 125)


if __name__ == '__main__':
    sys.exit(main())
