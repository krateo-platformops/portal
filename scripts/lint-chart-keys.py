#!/usr/bin/env python3
"""A portal chart names its static on-screen text by `<field>Key` beside the English literal; the keyed fields are pinned.

WHAT IT GUARDS (X2 step 3, portal issue #524). A widget field `foo` may carry a sibling `fooKey` naming a
catalog key (frontend #317, Shape A); the frontend shows the person's language for it and falls back to the
literal `foo`. The conversion is silent when it is lost: a widget that drops its `fooKey` still renders, in
English, for everyone. So each converted chart's keyed fields are pinned in a fixture.

ONE FIXTURE PER CHART: scripts/fixtures/chart-keys/<chart>.json, for the chart helm/<chart>:
    { "keyPrefix": "app.<area>.", "fields": { "Kind/name": { "path.to.field": "app.<area>.<component>.<purpose>" } } }
A fixture may instead list RENDERS, for widgets a flag gates (a render with defaults leaves them unpinned):
    { "keyPrefix": "app.<area>.", "renders": [ { "name": "default", "set": {}, "fields": {...} },
                                             { "name": "agent-clients", "set": {"agentClients.enabled": true}, "fields": {...} } ] }
Each render is the chart rendered with its `set` values and pins its own fields; without "renders", `fields` is the
one default render. A failure names the chart AND the render. `--write` keeps a fixture's renders and re-pins each.
A chart is added to this lint by adding its fixture and nothing else (`--write <chart>` generates it from the render;
review it). lint.yaml runs the lint once for every fixture.

THE RULES, over the rendered chart:
  0. `catalogKey` (Form.preview, Button.drafts: the widget resolves it itself) is a keyed field too: pinned like the others, on the fixture's prefix
     and scheme, with an English `sentence` or `label` beside it, and (with --catalog) present in the frontend catalog in English and Italian.
  1. Every `<field>Key` in a widget's widgetData names a key that starts with the fixture's keyPrefix and follows the
     frontend's scheme `app.<area>.<component>.<purpose>` (lowercase, kebab inside a segment), and the literal
     `<field>` is still beside it.
  2. The set of (widget, path, key) triples equals the fixture exactly, both ways: a converted field cannot regress to
     literal-only, and a new keyed field is a reviewed change to the fixture.
  3. A keyed field is never a forPath of its widget: the key replaces the field after the server resolved it, so it
     would REPLACE the computed text. The key itself may be computed: a widgetDataTemplate `forPath: <field>Key`
     whose jq expression chooses between keys (the literal `<field>` stays beside as the fallback, and is not
     itself a forPath). A computed key is only allowed on a `<field>Key`.
  4. Every key a computed `<field>Key` expression can emit (each "app.…" string in the expression) follows the same
     scheme and prefix as rule 1, and there is at least one. The fixture pins them as a SORTED LIST, so a key
     added to or dropped from the expression is a reviewed change; a field with one static key is pinned as a string.

  5. A Form's `stringSchema` (a JSON string; Form.tsx parses it and resolves the keys itself) is read like the rest of
     widgetData: rules 1-4 apply inside it, and a field is addressed by its schema path, e.g.
     `stringSchema.properties.username.title`. A Form's `schema` object needs nothing new.
  6. OPT-IN PER CHART, by `"allowUnkeyed": { "Form/name": { "stringSchema.properties.country.oneOf[*].title": "reason" } }`
     in the fixture (an empty object opts in with nothing allowed): every `title` and `description` literal in a
     Form's `schema` or `stringSchema`, at any depth and in oneOf items too, is keyed or listed with a reason (`[*]`
     stands for any list index). An entry that is not needed any more (keyed, or gone) is refused. A chart without
     `allowUnkeyed` is not asked.

  7. KEYS A COMPUTED ITEM EMITS (the Listy `dataSource` and the RESTAction that feeds it). A computed item names
     its own translatable text by a `<field>Key` inside the item (`{label: "All", labelKey: "app.x.y.z"}`), and the
     frontend resolves it at any depth, arrays included. Those keys sit inside a jq expression, where rules 1-4
     cannot see them, so: every `"app.…"` string literal in (a) a widgetDataTemplate expression that is not a
     `<field>Key` forPath and (b) a RESTAction's `spec.filter` and `spec.api[].filter` is a key; each follows the
     scheme (`app.<area>.<component>.<purpose>`) under the fixture's keyPrefix or one of its `emittedPrefixes` (a
     RESTAction in one chart feeds a page of another, so the area is the page's), and the SORTED LIST per resource
     (`Kind/name` for a filter, `Kind/name <forPath>` for a template) is pinned in the fixture's `emitted`
     (per render, like `fields`). A key added to or dropped from an expression is a reviewed change. A resource
     whose expressions hold no key is not listed.

  8. SHARED KEYS. The text of a helper COPIED into several charts (a COPIED FROM header, scripts/test-copied-helpers.py) has ONE set of
     catalog keys under a neutral prefix, not one per chart. A fixture lists such a prefix in `sharedPrefixes` (e.g. ["app.shared."]); a
     widget's key, a computed key in its expression and an emitted key may then live under it as well as under `keyPrefix`. A prefix
     that is neither is still refused.

  9. DATA KEYS. A `<field>Key` may be computed from a key a RESTAction EMITS, not from a literal in the widget's own expression: the widget's
     expression reads a data path ending in `Key` (`.definitionAlert.titleKey`) and the RESTAction's filter holds every key it can emit, each
     pinned under `emitted` (rule 7) and, with `--catalog`, present in the frontend catalog. Such a field is listed in the fixture's
     `dataKeys` ("Kind/name <field>"), a reviewed opt-in; the expression must then read a `…Key` data path. The English `<field>` may be a
     forPath beside it (the fallback for an older catalog or a missing key). A field not listed still needs a literal key in its expression.

  10. RESERVED PARAM NAMES. A `<field>Params` object (in a widget, or written in a RESTAction filter or a widgetDataTemplate expression) never
     names a param `ns`, `lng`, `defaultValue`, `context`, ...: i18next reads them as its own options and the message shows its raw key.

NOT CHECKED HERE by default: that each key has an entry in the frontend catalog (ui/src/i18n/en.json, it.json). It is
another repository; a key with no entry shows its literal, which is the designed rollout state. `--catalog DIR` (the
frontend's ui/src/i18n, or a directory holding en.json and it.json) checks it for the keys of rule 7: every emitted
key has an entry in both. CI fetches the catalog from the frontend's main, so the catalog change merges first.

Usage: lint-chart-keys.py [--write] [chart ...]  (no chart: every fixture). Exit code = findings. Runs its own controls first.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--write',), valued=('--catalog',), positionals=100)
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)

FIXTURES = os.path.join(HERE, 'fixtures', 'chart-keys')


def load_fixture(fh):
    """A fixture as JSON, refusing a key written twice in one object. json.load keeps the LAST silently, so a merge that left an entry twice
    passed every plain run, and the next --write dropped the first copy as if the widget were gone."""
    def no_duplicates(pairs):
        seen = set()
        for k, _ in pairs:
            if k in seen:
                raise ValueError(f'the key {k!r} is written twice in one object')
            seen.add(k)
        return dict(pairs)
    return json.load(fh, object_pairs_hook=no_duplicates)


def keyed(docs, prefix, shared=(), data_keys=()):
    """({ 'Kind/name': { 'path': key } }, findings of rules 1 and 3) for every widget. `shared`: further prefixes a widget's key may
    live under (the fixture's `sharedPrefixes`): the text of a helper COPIED into several charts has one set of keys, not one per chart.
    `data_keys`: the fixture's `dataKeys`, `Kind/name <field>` entries whose `<field>Key` is computed from a key a RESTAction EMITS (rule 9)."""
    scheme = re.compile('^(?:' + '|'.join(re.escape(x) for x in [prefix] + list(shared)) + r')[a-z0-9]+(-[a-z0-9]+)*\.[a-z0-9]+(-[a-z0-9]+)*$')
    found, problems = {}, []
    for d in docs:
        if 'widgets.templates' not in d.get('apiVersion', ''):
            continue
        who = f"{d['kind']}/{d['metadata']['name']}"
        spec = d.get('spec') or {}
        templates = [t for t in spec.get('widgetDataTemplate') or [] if isinstance(t, dict)]
        overridden = {t.get('forPath') for t in templates}

        def walk(node, path):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k == 'stringSchema' and isinstance(v, str) and v.strip():
                        schema = schema_of(v)
                        if schema is None:
                            problems.append(f'{who} {path}{k}: not valid JSON, so its keys cannot be read')
                        else:
                            walk(schema, f'{path}{k}.')
                    elif k == 'catalogKey' and isinstance(v, str) and v.startswith('app.'):
                        # Form.preview and Button.drafts name their catalog message by `catalogKey`, beside the English `sentence` or `label`
                        # (the sibling-key rule does not apply to them: the widget resolves it). Pinned like any keyed field.
                        found.setdefault(who, {})[path + k] = v
                        if not scheme.match(v):
                            problems.append(f'{who} {path}{k}: {v!r} is not {prefix}<component>.<purpose>')
                        if not any(isinstance(node.get(lit), str) for lit in ('sentence', 'label')):
                            problems.append(f'{who} {path}{k}: no English `sentence` or `label` beside it as its fallback')
                    elif k == 'key' and isinstance(v, str) and v.startswith('app.') and 'fallback' in node:
                        # A rest action's `errorMessageCases[]` names its catalog message by `key`, beside the English `fallback`.
                        found.setdefault(who, {})[path + k] = v
                        if not scheme.match(v):
                            problems.append(f'{who} {path}{k}: {v!r} is not {prefix}<component>.<purpose>')
                        if not isinstance(node['fallback'], str):
                            problems.append(f'{who} {path}{k}: the `fallback` beside it is not a string')
                    elif k.endswith('Key') and len(k) > 3 and isinstance(v, str) and k[:-3] in node and v.startswith('app.'):
                        field = path + k[:-3]
                        found.setdefault(who, {})[field] = v
                        if not scheme.match(v):
                            problems.append(f'{who} {path}{k}: {v!r} is not {prefix}<component>.<purpose>')
                        if not isinstance(node[k[:-3]], str):
                            problems.append(f'{who} {field}: the literal beside {k} is not a string')
                        if field in overridden:
                            problems.append(f'{who} {field}: computed by a widgetDataTemplate forPath, so the key would replace the computed text')
                    else:
                        walk(v, f'{path}{k}.')
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    walk(v, f'{path[:-1]}[{i}].')

        walk(spec.get('widgetData') or {}, '')
        for t in templates:
            target = t.get('forPath') or ''
            last = re.split(r'[.\]]', target.rstrip(']'))[-1] if target else ''
            if not (last.endswith('Key') and len(last) > 3):
                continue
            field = target[:-3]
            emitted = sorted(set(KEY_IN_EXPRESSION.findall(str(t.get('expression') or ''))))
            for k in emitted:
                if not scheme.match(k):
                    problems.append(f'{who} {target}: the expression can emit {k!r}, which is not {prefix}<component>.<purpose>')
            data_key = f'{who} {field}' in data_keys
            if data_key and not DATA_KEY_READ.search(str(t.get('expression') or '')):
                problems.append(f'{who} {target}: listed in dataKeys, but its expression reads no data path ending in Key')
            if not emitted and not data_key:
                problems.append(f'{who} {target}: a computed key whose expression holds no "app.…" key')
            if data_key:
                pass
            elif not isinstance(at(spec.get('widgetData') or {}, field), str):
                problems.append(f'{who} {field}: the literal beside the computed {last} is missing or not a string')
            if field in overridden and not data_key:
                problems.append(f'{who} {field}: computed by a widgetDataTemplate forPath as well as keyed by {last}; the literal is the fallback and stays a literal')
            static = found.get(who, {}).get(field)
            found.setdefault(who, {})[field] = sorted(set(emitted) | ({static} if isinstance(static, str) else set()))
    return found, problems


def emitted(docs, prefixes):
    """({ 'Kind/name[ forPath]': [sorted keys] }, problems): every "app.…" literal a computed item's expression can
    emit (rule 7): a widgetDataTemplate expression not computing a `<field>Key`, and a RESTAction's filters."""
    scheme = re.compile('^(?:' + '|'.join(re.escape(x) for x in prefixes) + r')[a-z0-9]+(-[a-z0-9]+)*\.[a-z0-9]+(-[a-z0-9]+)*$')
    found, problems = {}, []

    def take(label, text):
        keys = sorted(set(EMITTED_KEY.findall(str(text or ''))))
        for k in keys:
            if not scheme.match(k):
                problems.append(f'{label}: the expression can emit {k!r}, which is not <prefix><component>.<purpose> under {sorted(prefixes)}')
        if keys:
            found[label] = keys

    for d in docs:
        who = f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}"
        spec = d.get('spec') or {}
        if 'widgets.templates' in d.get('apiVersion', ''):
            for t in spec.get('widgetDataTemplate') or []:
                if not isinstance(t, dict):
                    continue
                target = t.get('forPath') or ''
                last = re.split(r'[.\]]', target.rstrip(']'))[-1] if target else ''
                if last.endswith('Key') and len(last) > 3:
                    continue
                take(f'{who} {target}', t.get('expression'))
        elif d.get('kind') == 'RESTAction':
            take(who, spec.get('filter'))
            for i, step in enumerate(spec.get('api') or []):
                if isinstance(step, dict) and step.get('filter'):
                    take(f"{who} api[{step.get('name', i)}]", step.get('filter'))
    return found, problems


def reserved_params(docs):
    """Rule 10: no `<field>Params` object, in a widget or in a RESTAction filter's text, names a param after an i18next option (`ns`, `lng`, ...)."""
    out = []

    def walk(who, node, path):
        if isinstance(node, dict):
            for key, v in node.items():
                if key.endswith('Params') and isinstance(v, dict):
                    for name in v:
                        if name in RESERVED_PARAMS:
                            out.append(f'{who} {path}{key}: the param {name!r} is an i18next option name, so the message would not resolve')
                walk(who, v, f'{path}{key}.')
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(who, v, f'{path}[{i}].')

    for d in docs:
        who = f"{d.get('kind')}/{(d.get('metadata') or {}).get('name')}"
        spec = d.get('spec') or {}
        walk(who, spec.get('widgetData') or {}, '')
        texts = [str(spec.get('filter') or '')] + [str(s.get('filter') or '') for s in (spec.get('api') or []) if isinstance(s, dict)]
        texts += [str(t.get('expression') or '') for t in (spec.get('widgetDataTemplate') or []) if isinstance(t, dict)]
        for text in texts:
            for body in PARAMS_IN_TEXT.findall(text):
                for name in re.findall(r'(?:^|,)\s*([A-Za-z_][A-Za-z0-9_]*)\s*:', body):
                    if name in RESERVED_PARAMS:
                        out.append(f'{who}: a params object names the param {name!r}, an i18next option name, so the message would not resolve')
    return sorted(set(out))


def catalog_findings(found, catalog):
    """Rule 7 against the frontend catalog: every emitted key has an English and an Italian entry."""
    en, it = catalog
    out = []
    for who, keys in sorted(found.items()):
        for k in keys:
            for name, cat in (('en.json', en), ('it.json', it)):
                if k not in cat:
                    out.append(f'{who}: {k!r} has no entry in the frontend catalog ({name})')
    return out


def schema_of(text):
    """A Form's `stringSchema` (a JSON string) as a tree, or None when it is not JSON."""
    try:
        return json.loads(text)
    except ValueError:
        return None


def keyable(docs, allow):
    """Findings of rule 5, for a fixture that opts in with `allowUnkeyed`: every title and description literal in a
    Form's `schema` or `stringSchema` (at any depth, oneOf items included) is keyed or listed with a reason."""
    problems = []
    if allow is None:
        return problems
    for d in docs:
        if 'widgets.templates' not in d.get('apiVersion', '') or d.get('kind') != 'Form':
            continue
        who = f"{d['kind']}/{d['metadata']['name']}"
        wd = (d.get('spec') or {}).get('widgetData') or {}
        listed = {p: r for p, r in (allow.get(who) or {}).items()}
        seen = set()
        for field in ('schema', 'stringSchema'):
            tree = schema_of(wd[field]) if isinstance(wd.get(field), str) else wd.get(field)
            if not isinstance(tree, (dict, list)):
                continue

            def walk(node, path):
                if isinstance(node, dict):
                    for k, v in node.items():
                        if k in ('title', 'description') and isinstance(v, str) and LETTERS.search(re.sub(r'\$\{[^}]*\}|\{[^}]*\}', '', v)) \
                                and not (isinstance(node.get(k + 'Key'), str) and node[k + 'Key'].startswith('app.')):
                            full = f'{path}{k}'
                            hit = next((p for p in listed if re.fullmatch(re.escape(p).replace(r'\[\*\]', r'\[\d+\]'), full)), None)
                            if hit is None:
                                problems.append(f'{who} {full}: a literal with no key and not listed in allowUnkeyed')
                            else:
                                seen.add(hit)
                        walk(v, f'{path}{k}.')
                elif isinstance(node, list):
                    for i, v in enumerate(node):
                        walk(v, f'{path[:-1]}[{i}].')
            walk(tree, f'{field}.')
        for p, reason in listed.items():
            if not isinstance(reason, str) or not reason.strip():
                problems.append(f'{who} {p}: allowUnkeyed needs a reason')
            if p not in seen:
                problems.append(f'{who} {p}: listed in allowUnkeyed but it is keyed, absent or no longer a literal')
    return problems


LETTERS = re.compile(r'[A-Za-z].*[A-Za-z]')
KEY_IN_EXPRESSION = re.compile(r'"(app\.[^"\\]*)"')
# A data path the expression reads that ends in Key (e.g. `.definitionAlert.titleKey`): the key a RESTAction emitted.
DATA_KEY_READ = re.compile(r'\.[A-Za-z_][A-Za-z0-9_.]*Key\b')
# i18next options a message cannot use as a param name: i18next reads them as ITS options, so the message silently stops resolving (its raw key shows).
RESERVED_PARAMS = frozenset({'ns', 'lng', 'lngs', 'defaultValue', 'context', 'replace', 'interpolation', 'returnObjects', 'joinArrays', 'postProcess',
                             'keySeparator', 'nsSeparator', 'fallbackLng', 'ordinal', 'skipInterpolation', 'returnDetails'})
PARAMS_IN_TEXT = re.compile(r'[A-Za-z]*[Pp]arams\s*:\s*\{([^{}]*)\}')
# Rule 7 reads whole programs, where "app.kubernetes.io/name" (a label key) is a string too: a message key has no slash or space.
EMITTED_KEY = re.compile(r'"(app\.[^"\\/\s]*)"')


def at(node, path):
    """The value at a forPath-style path (a.b[0].c) in a widgetData tree, or None."""
    for part in re.findall(r'[^.\[\]]+|\[\d+\]', path):
        if part.startswith('['):
            node = node[int(part[1:-1])] if isinstance(node, list) and int(part[1:-1]) < len(node) else None
        else:
            node = node.get(part) if isinstance(node, dict) else None
        if node is None:
            return None
    return node


def compare(found, expected):
    out = []
    for who in sorted(set(found) | set(expected)):
        a, b = found.get(who, {}), expected.get(who, {})
        for path in sorted(set(a) | set(b)):
            if a.get(path) != b.get(path):
                out.append(f'{who} {path}: renders {a.get(path)!r}, the fixture pins {b.get(path)!r}')
    return out


def compare_lists(found, expected):
    """Rule 7's pin: the sorted key list of each resource's expression equals the fixture's, both ways."""
    out = []
    for label in sorted(set(found) | set(expected)):
        if found.get(label) != expected.get(label):
            out.append(f'{label}: the expression emits {found.get(label)!r}, the fixture pins {expected.get(label)!r}')
    return out


def load_catalog(directory):
    """(en, it) from a directory holding en.json and it.json, or None."""
    if not directory:
        return None
    out = []
    for name in ('en.json', 'it.json'):
        with open(os.path.join(directory, name), encoding='utf-8') as fh:
            out.append(json.load(fh))
    return tuple(out)


def controls():
    """The check must see each failure it exists for."""
    import io
    try:
        load_fixture(io.StringIO('{"fields": {"A/a": {"x": "app.x.y.z"}, "A/a": {"x": "app.x.y.z"}}}'))
        raise AssertionError('a fixture with an entry written twice must be refused')
    except ValueError:
        pass
    assert load_fixture(io.StringIO('{"fields": {"A/a": {}, "B/b": {}}}')) == {'fields': {'A/a': {}, 'B/b': {}}}, 'a fixture without a repeated key loads'
    P = 'app.x.'
    ok = {'Button/b': {'label': 'app.x.y.z'}}
    doc = lambda wd, tpl=None: [{'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'Button', 'metadata': {'name': 'b'},
                                'spec': {'widgetData': wd, **({'widgetDataTemplate': tpl} if tpl else {})}}]
    good = keyed(doc({'label': 'L', 'labelKey': 'app.x.y.z'}), P)
    assert good == (ok, []), good
    assert compare(keyed(doc({'label': 'L'}), P)[0], ok), 'a dropped key must be reported'
    assert compare(keyed(doc({'label': 'L', 'labelKey': 'app.x.y.w'}), P)[0], ok), 'a changed key must be reported'
    assert keyed(doc({'label': 'L', 'labelKey': 'Customize'}), P)[1] == [], 'a non-catalog value is not a key'
    assert keyed(doc({'label': 'L', 'labelKey': 'app.page.y.z'}), P)[1], 'a key outside the prefix must be reported'
    assert keyed(doc({'label': 'L', 'labelKey': 'app.page.y.z'}), P, ['app.page.'])[1] == [], 'a shared prefix is allowed for a widget key'
    assert keyed(doc({'label': 'L', 'labelKey': 'app.other.y.z'}), P, ['app.page.'])[1], 'a prefix that is neither the chart\'s nor shared must still be reported'
    assert keyed(doc({'label': 'L', 'labelKey': 'app.x.y.z'}, [{'forPath': 'label', 'expression': '${ "x" }'}]), P)[1], 'a computed field must be reported'
    assert keyed(doc({'valueKey': 'n', 'value': 'x'}), P)[0] == {}, 'a data path named *Key is not a message key'
    cat = lambda wd: [{'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'Form', 'metadata': {'name': 'f'}, 'spec': {'widgetData': wd}}]
    pv = {'preview': {'sentence': 'S {a}', 'catalogKey': 'app.x.y.z'}}
    assert keyed(cat(pv), P) == ({'Form/f': {'preview.catalogKey': 'app.x.y.z'}}, []), 'a catalogKey is a keyed field'
    assert compare(keyed(cat({'preview': {'sentence': 'S {a}'}}), P)[0], {'Form/f': {'preview.catalogKey': 'app.x.y.z'}}), 'a dropped catalogKey must be reported'
    assert keyed(cat({'preview': {'sentence': 'S', 'catalogKey': 'app.page.y.z'}}), P)[1], 'a catalogKey off the prefix must be reported'
    assert keyed(cat({'drafts': {'owner': 'o', 'catalogKey': 'app.x.y.z'}}), P)[1], 'a catalogKey with no English fallback must be reported'
    assert keyed(cat({'drafts': {'owner': 'o', 'label': 'L ({count})', 'catalogKey': 'app.x.y.z'}}), P)[1] == [], 'label is the fallback of drafts'
    # a rest action's errorMessageCases name their message by `key`, beside `fallback`
    case = lambda c: cat({'actions': {'rest': [{'id': 'a', 'errorMessageCases': [c]}]}})
    hit = {'status': '409', 'key': 'app.x.y.z', 'fallback': 'F'}
    seen = keyed(case(hit), P)
    assert list(seen[0].get('Form/f', {}).values()) == ['app.x.y.z'] and seen[1] == [], f'an errorMessageCases key is a keyed field: {seen}'
    assert compare(keyed(case({'status': '409', 'fallback': 'F'}), P)[0], seen[0]), 'a dropped errorMessageCases key must be reported'
    assert keyed(case({**hit, 'key': 'app.page.y.z'}), P)[1], 'an errorMessageCases key off the prefix must be reported'
    assert keyed(cat({'item': {'key': 'app.x.y.z'}}), P) == ({}, []), 'a `key` with no fallback beside it is data, not a message'
    assert catalog_findings({'Form/f': ['app.x.y.z']}, ({}, {'app.x.y.z': 'a'})), 'a catalogKey missing from a catalog must be reported'
    assert catalog_findings({'Form/f': ['app.x.y.z']}, ({'app.x.y.z': 'a'}, {'app.x.y.z': 'b'})) == [], 'a catalogKey in both catalogs is fine'
    assert write_findings('c', []) == [], 'a clean render may be written'
    assert len(write_findings('c', ['a key is malformed', 'another'])) == 2, '--write must refuse a render with findings'
    assert all('refuses' in x for x in write_findings('c', ['x'])), 'the refusal says why'
    # a concatenated key is a finding the write must not pin (the walk reports it, so write_findings carries it)
    assert write_findings('c', keyed(doc({'label': 'L', 'labelKey': 'app.page.y.z'}), P)[1]), 'a key off the prefix is refused by --write'
    form = lambda ss, **wd: [{'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'Form', 'metadata': {'name': 'f'},
                              'spec': {'widgetData': {'stringSchema': json.dumps(ss), **wd}}}]
    ssk = {'properties': {'a': {'title': 'A', 'titleKey': 'app.x.y.z'}}}
    fk = keyed(form(ssk), P)
    assert fk == ({'Form/f': {'stringSchema.properties.a.title': 'app.x.y.z'}}, []), fk
    assert keyed(form({'properties': {'a': {'title': 'A', 'titleKey': 'app.page.y.z'}}}), P)[1], 'a stringSchema key off the prefix must be reported'
    assert compare(fk[0], {}), 'a stringSchema key the fixture does not pin must be reported'
    assert compare(keyed(form({'properties': {'a': {'title': 'A'}}}), P)[0], fk[0]), 'a stringSchema key dropped from the render must be reported'
    assert keyed([{**form({})[0], 'spec': {'widgetData': {'stringSchema': '{not json'}}}], P)[1], 'a stringSchema that is not JSON must be reported'
    bare = {'properties': {'a': {'title': 'A one'}, 'c': {'oneOf': [{'title': 'Italy'}, {'title': 'Peru'}]}}}
    assert keyable(form(bare), None) == [], 'a fixture that did not opt in is not asked'
    assert len(keyable(form(bare), {})) == 3, 'every keyable literal not keyed or listed must be reported'
    allow = {'Form/f': {'stringSchema.properties.a.title': 'kept English', 'stringSchema.properties.c.oneOf[*].title': 'country names'}}
    assert keyable(form(bare), allow) == [], keyable(form(bare), allow)
    assert keyable(form(ssk), allow), 'a listed literal that is keyed or gone must be reported'
    one = {'properties': {'a': {'title': 'A one'}}}
    assert keyable(form(one), {'Form/f': {'stringSchema.properties.a.title': 'kept'}}) == [], 'a listed literal with a reason is accepted'
    assert keyable(form(one), {'Form/f': {'stringSchema.properties.a.title': ''}}), 'an allowUnkeyed entry needs a reason'
    pick = lambda expr: [{'forPath': 'labelKey', 'expression': expr}]
    two = '${ if .a then "app.x.y.z" else "app.x.y.w" end }'
    computed = keyed(doc({'label': 'L'}, pick(two)), P)
    assert computed == ({'Button/b': {'label': ['app.x.y.w', 'app.x.y.z']}}, []), computed
    assert keyed(doc({'label': 'L'}, pick('${ if .a then "app.x.y.z" else "app.page.y.z" end }')), P)[1], 'an emitted key off the scheme must be reported'
    assert compare(computed[0], {}), 'a computed key the fixture does not pin must be reported'
    assert compare(computed[0], {'Button/b': {'label': ['app.x.y.z']}}), 'a key dropped from the fixture list, or added to the expression, must be reported'
    assert compare(keyed(doc({'label': 'L'}, pick('${ "app.x.y.z" }')), P)[0], computed[0]), 'a key dropped from the expression must be reported'
    assert keyed(doc({'label': 'L'}, pick('${ "none" }')), P)[1], 'an expression with no key must be reported'
    assert keyed(doc({'label': 'L'}, pick(two) + [{'forPath': 'label', 'expression': '${ "x" }'}]), P)[1], 'a computed key beside a computed literal must be reported'
    # rule 9: a key computed from a RESTAction-emitted data path
    dk = lambda expr='${ .a.titleKey }': [{'forPath': 'labelKey', 'expression': expr}, {'forPath': 'label', 'expression': '${ .a.title }'}]
    assert keyed(doc({'label': ''}, dk()), P)[1], 'a key read from data, not listed in dataKeys, must be reported'
    listed = keyed(doc({'label': ''}, dk()), P, (), ['Button/b label'])
    assert listed[1] == [], listed
    assert keyed(doc({'label': ''}, dk('${ "none" }')), P, (), ['Button/b label'])[1], 'a listed data key whose expression reads no ...Key path must be reported'
    assert keyed(doc({'label': ''}, dk()), P, (), ['Button/b other'])[1], 'a listing for another field does not cover this one'
    assert reserved_params(doc({'label': 'L', 'labelKey': 'app.x.y.z', 'labelParams': {'ns': 'a'}})), 'a reserved param name must be reported'
    assert reserved_params(doc({'label': 'L', 'labelKey': 'app.x.y.z', 'labelParams': {'namespace': 'a'}})) == [], 'an ordinary param name is accepted'
    assert reserved_params([{'kind': 'RESTAction', 'metadata': {'name': 'r'}, 'spec': {'filter': '{ titleParams: { ns: .a, count: 1 } }'}}]), 'a reserved param in a filter must be reported'
    assert reserved_params([{'kind': 'RESTAction', 'metadata': {'name': 'r'}, 'spec': {'filter': '{ titleParams: { namespace: .a, count: 1 } }'}}]) == [], 'an ordinary param in a filter is accepted'
    item = lambda expr, kind='Listy', forpath='dataSource': [{'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': kind, 'metadata': {'name': 'l'},
                                                              'spec': {'widgetDataTemplate': [{'forPath': forpath, 'expression': expr}]}}]
    ra = lambda flt, step=None: [{'apiVersion': 'templates.krateo.io/v1', 'kind': 'RESTAction', 'metadata': {'name': 'r'},
                                  'spec': {'filter': flt, **({'api': [{'name': 's', 'filter': step}]} if step else {})}}]
    ra_emit = emitted(ra('{a: "app.x.y.z"}'), [P])
    assert catalog_findings(ra_emit[0], ({}, {'app.x.y.z': 'Tutti'})), 'a data key the RESTAction can emit, missing from a catalog, must be reported'
    em = emitted(item('${ [{label: "All", labelKey: "app.x.y.z"}] }'), [P])
    assert em == ({'Listy/l dataSource': ['app.x.y.z']}, []), em
    assert emitted(item('${ [{label: "All"}] }'), [P]) == ({}, []), 'an expression with no key is not listed'
    assert emitted(item('${ [{labelKey: "app.page.y.z"}] }'), [P])[1], 'an emitted key off the prefix must be reported'
    assert emitted(item('${ [{labelKey: "app.page.y.z"}] }'), [P, 'app.page.'])[1] == [], 'an extra prefix is allowed'
    assert emitted(item('${ [{labelKey: "app.x.yz"}] }'), [P])[1], 'an emitted key off the scheme must be reported'
    assert emitted(item('${ select(.metadata.labels["app.kubernetes.io/name"] == "a") }'), [P]) == ({}, []), 'a label key is not a message key'
    assert emitted(item('${ "app.x.y.z" }', forpath='labelKey'), [P]) == ({}, []), 'a computed <field>Key is rule 4, not rule 7'
    assert emitted(ra('{a: "app.x.y.z"}', '{b: "app.x.y.w"}'), [P]) == ({'RESTAction/r': ['app.x.y.z'], 'RESTAction/r api[s]': ['app.x.y.w']}, []), 'a RESTAction filter and a step filter are read'
    assert compare_lists(em[0], {}), 'an emitted key the fixture does not pin must be reported'
    assert compare_lists(emitted(item('${ [{labelKey: "app.x.y.w"}] }'), [P])[0], em[0]), 'a changed emitted key must be reported'
    assert catalog_findings(em[0], ({'app.x.y.z': 'All'}, {'app.x.y.z': 'Tutti'})) == [], 'a key in both catalogs passes'
    assert len(catalog_findings(em[0], ({}, {'app.x.y.z': 'Tutti'}))) == 1 and len(catalog_findings(em[0], ({'app.x.y.z': 'All'}, {}))) == 1, 'a key missing from a catalog must be reported'
    assert renders_of({'fields': ok}) == [{'name': 'default', 'set': {}, 'fields': ok, 'emitted': {}}], 'no renders: one default render'
    two = {'renders': [{'name': 'default', 'set': {}, 'fields': ok}, {'name': 'flag', 'set': {'a.b': True}, 'fields': {}}]}
    assert [r['name'] for r in renders_of(two)] == ['default', 'flag'], 'renders keep their names and order'
    assert sets_of({'a.b': True, 'c': 'x', 'd': False}) == ['a.b=true', 'c=x', 'd=false'], 'booleans are spelled as helm reads them'
    for bad in ({'fields': {}, 'renders': []}, {'renders': [{'name': 'a'}, {'name': 'a'}]}, {'renders': []}):
        try:
            renders_of(bad)
        except AssertionError:
            continue
        raise AssertionError(f'a malformed fixture must be refused: {bad}')


def renders_of(pinned):
    """The fixture's renders: [{name, set, fields}]. A fixture with `fields` is one default render."""
    if 'renders' in pinned:
        assert 'fields' not in pinned, 'a fixture has either `fields` or `renders`, not both'
        names = [r['name'] for r in pinned['renders']]
        assert names and len(set(names)) == len(names), f'render names must be unique and not empty: {names}'
        return pinned['renders']
    return [{'name': 'default', 'set': {}, 'fields': pinned['fields'], 'emitted': pinned.get('emitted', {})}]


def sets_of(values):
    """helm --set arguments for a render's {"a.b": true} (JSON booleans spelled as helm reads them)."""
    return [f'{k}={json.dumps(v) if isinstance(v, bool) else v}' for k, v in sorted(values.items())]


def write_findings(who, problems):
    """The lines --write prints, and refuses to write over, when the render has findings; none when it is clean."""
    return [f'FAIL {who}: {p} (--write refuses to pin a render with findings)' for p in problems]


def no_fixture(chart, chart_dir, fixture):
    """A chart named on the command line with no fixture: say which of the two cases it is, instead of failing on the missing file. A chart whose render has no keyed
    widget text (a chart of repositories and claims, no page) has nothing to pin; one that has keyed text needs its fixture (--write makes it)."""
    if not any('widgets.templates.krateo.io' in open(os.path.join(d, n), encoding='utf-8', errors='replace').read()
               for d, _, names in os.walk(os.path.join(chart_dir, 'templates')) for n in names):
        print(f'lint-chart-keys {chart}: no fixture, and no template of the chart is a widget: nothing to pin')
        return 0
    docs = dangling.render(chart_dir, {})
    if docs is None:
        print(f'FAIL {chart}: no fixture {fixture}, and helm failed to render the chart', file=sys.stderr)
        return 1
    found, problems = keyed(docs, 'app.' + chart.split('-')[0] + '.', [], [])
    if found or problems:
        print(f'FAIL {chart}: no fixture {fixture}, and the render has {sum(len(v) for v in found.values())} keyed field(s) in {len(found)} widget(s) to pin: run --write {chart}')
        return 1
    print(f'lint-chart-keys {chart}: no fixture, and the render has no keyed widget text: nothing to pin')
    return 0


def lint(chart, write, catalog=None):
    """Findings for one chart (printed with the chart's and the render's name)."""
    fixture = os.path.join(FIXTURES, f'{chart}.json')
    chart_dir = os.path.join(HERE, '..', 'helm', chart)
    if not os.path.isdir(chart_dir):
        print(f'FAIL {chart}: no chart helm/{chart} for the fixture {fixture}')
        return 1
    if write:
        pinned = load_fixture(open(fixture, encoding='utf-8')) if os.path.exists(fixture) else {'keyPrefix': 'app.' + chart.split('-')[0] + '.', 'fields': {}}
    elif not os.path.exists(fixture):
        return no_fixture(chart, chart_dir, fixture)
    else:
        with open(fixture, encoding='utf-8') as f:
            pinned = load_fixture(f)
    count, out_renders = 0, []
    for render in renders_of(pinned):
        who = f'{chart} [render {render["name"]}]'
        docs = dangling.render(chart_dir, sets_of(render['set']))
        if docs is None:
            print(f'FAIL {who}: helm failed to render it', file=sys.stderr)
            count += 1
            continue
        found, problems = keyed(docs, pinned['keyPrefix'], pinned.get('sharedPrefixes', []), pinned.get('dataKeys', []))
        problems += keyable(docs, pinned.get('allowUnkeyed'))
        emits, emit_problems = emitted(docs, [pinned['keyPrefix']] + list(pinned.get('emittedPrefixes', [])) + list(pinned.get('sharedPrefixes', [])))
        problems += emit_problems
        problems += reserved_params(docs)
        if write:
            # --write pins what the render holds: a finding (a malformed or concatenated key) pinned as if it were right would hide from every later plain run.
            refused = write_findings(who, problems)
            if refused:
                for line in refused:
                    print(line)
                count += len(refused)
                continue
            out_renders.append({**render, 'fields': found, **({'emitted': emits} if emits else {})})
            print(f'{who}: {sum(len(v) for v in found.values())} keyed fields in {len(found)} widgets, {sum(len(v) for v in emits.values())} emitted keys in {len(emits)} expressions (prefix {pinned["keyPrefix"]})')
            continue
        if not found:
            problems.append('the render has no keyed field at all: the walk matched nothing')
        problems += compare(found, render['fields'])
        problems += compare_lists(emits, render.get('emitted', {}))
        if catalog:
            problems += catalog_findings(emits, catalog)
            # A `catalogKey` is the only text path of its widget (the widget resolves it), so it must be in the catalog now.
            problems += catalog_findings({w: [v for p, v in f.items() if p.endswith('catalogKey')] for w, f in found.items()}, catalog)
        for p in problems:
            print(f'FAIL {who}: {p}')
        print(f'lint-chart-keys {who}: {sum(len(v) for v in found.values())} keyed fields in {len(found)} widgets, {len(problems)} finding(s)')
        count += len(problems)
    if write and count == 0:
        body = {'keyPrefix': pinned['keyPrefix']}
        if 'allowUnkeyed' in pinned:
            body['allowUnkeyed'] = pinned['allowUnkeyed']
        if 'emittedPrefixes' in pinned:
            body['emittedPrefixes'] = pinned['emittedPrefixes']
        if 'sharedPrefixes' in pinned:
            body['sharedPrefixes'] = pinned['sharedPrefixes']
        if 'dataKeys' in pinned:
            body['dataKeys'] = pinned['dataKeys']
        if 'renders' in pinned:
            body['renders'] = out_renders
        else:
            body['fields'] = out_renders[0]['fields']
            if out_renders[0].get('emitted'):
                body['emitted'] = out_renders[0]['emitted']
        os.makedirs(FIXTURES, exist_ok=True)
        with open(fixture, 'w', encoding='utf-8') as f:
            json.dump(body, f, indent=2, sort_keys=True)
            f.write('\n')
        print(f'{chart}: wrote {fixture}')
    return count


def main():
    controls()
    write = '--write' in sys.argv
    charts = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith('-') and sys.argv[i - 1] != '--catalog']
    if not charts:
        charts = sorted(f[:-5] for f in os.listdir(FIXTURES) if f.endswith('.json'))
        if write or not charts:
            print('lint-chart-keys: name the chart to --write, and there must be at least one fixture', file=sys.stderr)
            return 2 if write else 1
    catalog = load_catalog(sys.argv[sys.argv.index('--catalog') + 1] if '--catalog' in sys.argv else None)
    return min(sum(lint(c, write, catalog) for c in charts), 125)


if __name__ == '__main__':
    sys.exit(main())
