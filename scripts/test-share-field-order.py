#!/usr/bin/env python3
"""
test-share-field-order: the share forms ask their fields in the order promised, in the TEXT of the schema, evaluated with SNOWPLOW'S OWN jq (gojq).

A form draws its fields in the order of the keys of the schema's `properties`. `tojson` sorts the keys of an object in gojq, so a schema built as an object
comes out alphabetical (Compositions, What they can do, What to share, Name). The schema is therefore built as TEXT from a list of [key, value] pairs
(define share.orderedObject). This test reads the order of the keys in that text, with the form's expression evaluated by the released snowplow's jq, for
both forms (the Access page's and the drawer on a composition's page) and every mode of the groups answer (person only, a set of groups, free).

  Order asked: Share with (only where there is a choice) -> Name, or Group -> What to share -> Blueprint, or Compositions -> What they can do.
  The drawer carries the same schema (the composition and the scope are hidden by the form, not removed from the schema).
CONTROL: the same expression built as an object, as it was, must be found alphabetical.
Usage: test-share-field-order.py   Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


os.environ.setdefault('LINT_JQ_TIME_REPO', REPO)
scale = _load('test_share_scale_for_field_order', 'test-share-scale.py')
jqtime = scale.jqtime
FAILED = 0


def expect(label, got, want):
    global FAILED
    ok = got == want
    FAILED += 0 if ok else 1
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else f'\n        got {got!r}\n       want {want!r}'))


def strip(p):
    p = p.strip()
    return p[2:-1] if p.startswith('${') and p.endswith('}') else p


def main():
    runner = scale.Runner()
    forms = {'access page': ('settings-page', 'access-share'), 'drawer': ('compositions-page', 'composition-share')}
    group = lambda i: {'id': f'g{i}', 'names': [f'n{i}'], 'label': f'Group {i}'}
    answers = {
        'person only': {'groups': {'mode': 'person', 'options': []}},
        'a set of groups': {'groups': {'mode': 'set', 'options': [group(1), group(2)]}},
        'free': {'groups': {'mode': 'free', 'options': []}},
    }
    want = {
        'person only': ['subjectName', 'scope', 'kind', 'compositions', 'kindRights', 'rights'],
        'a set of groups': ['subjectKind', 'subjectName', 'group', 'scope', 'kind', 'compositions', 'kindRights', 'rights'],
        'free': ['subjectKind', 'subjectName', 'scope', 'kind', 'compositions', 'kindRights', 'rights'],
    }
    for fname, (chart, name) in forms.items():
        args = [] if chart == 'settings-page' else ['namespace=krateo-composition']
        form = next(d for d in jqtime.render(os.path.join(REPO, 'helm', chart), args) if d.get('kind') == 'Form' and d['metadata']['name'] == name)
        expr = next(t['expression'] for t in form['spec']['widgetDataTemplate'] if t['forPath'] == 'stringSchema')
        for mode, dict_ in answers.items():
            dict_ = dict(dict_, levels=['open', 'change', 'delete'], kindLevels=['open'], kindOptions=[{'value': 'k1', 'label': 'Kind', 'description': 'd'}], options=[{'value': 'a', 'label': 'a', 'description': 'ns'}])
            out = runner.run(strip(expr), dict_)
            text = out['outputs'][0] if 'outputs' in out else None
            if not isinstance(text, str):
                expect(f'{fname}, {mode}: the schema is text', out, 'a string')
                continue
            sch = json.loads(text, object_pairs_hook=lambda pairs: pairs)
            props = dict(sch)['properties']
            order = [k for k, _ in props]
            expect(f'{fname}, {mode}: the keys of `properties` in the promised order (in the text)', order, want[mode])
            expect(f'{fname}, {mode}: the text has type and required first, as a schema reads', [k for k, _ in sch], ['type', 'required', 'properties'])
            alpha = sorted(order)
            expect(f'CONTROL {fname}, {mode}: the order is not the alphabetical one a tojson of an object gives', order != alpha, True)
    print(f'\n{FAILED} failure(s)')
    sys.exit(FAILED)


if __name__ == '__main__':
    main()
