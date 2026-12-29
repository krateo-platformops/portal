#!/usr/bin/env python3
"""test-share-confirmation: the write confirmation of the Share form says who gets what, from the form's own answers (`confirmation.fields`, frontend 1.8.245).

Rendered by the ONE share.form define, so the Access page (form access-share, settings-page) and the drawer on a composition's page (form composition-share,
compositions-page) are both held here. What the test guards:
  1. THE FIELDS follow what the groups service answered: a form that offers a person only has the person's name and nothing about a kind of subject or a group; where a
     group is picked (`set`) the group is its own field; where it is typed (`free`) the group's name is the person's field. The Access page adds scope, compositions,
     blueprint and the two levels; the drawer only the level (its composition is a parameter written by the chart).
  2. EVERY ENTRY IS FILLABLE: each `field` is in the rendered stringSchema, is a leaf (not an object, not a list of objects), is not a secret (`format: password`,
     `writeOnly`); the parameter names are different from each other and from the ones the chart writes by hand (the frontend refuses the whole block otherwise and falls
     back to the literal words); no more than FIELD_LIMIT entries.
  3. THE SENTENCE USES ONLY WHAT IS FILLED: for each catalog key the chart names, the placeholders of its sentence (SENTENCES below, the words as asked of the frontend)
     are all parameters of the confirmation.
  4. THE LITERALS stay beside the keys (title, message, OK label) with no placeholder in them: an older frontend, or a field that cannot be read, shows them.
  5. NOTHING IS FREE TEXT: the sentence is the catalog's, the form only supplies words (no `titleParams`/`messageParams` that carry a form value).
CONTROLS: a secret field named by an entry, a duplicate parameter name, an entry for a field that does not exist and a sentence with a placeholder nobody fills are each reported.

Usage: test-share-confirmation.py. Needs helm and jq. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(positionals=0)
import importlib.util, json, os, re

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, fn))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = load('tbi', 'test-builder-install.py')
fails = []
# The frontend's limit on entries (ui/src/widgets/Form/confirmationFields.ts MAX_FIELDS). The Access page of a platform with groups needs 8: it waits for the frontend line that carries 8.
FIELD_LIMIT = 8


def expect(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


# The placeholders each catalog sentence uses (the words are in the request file to the frontend; a parameter used there is a name filled here).
SENTENCES = {
    'app.settings.access-share.confirm-with-person-title': {'name'},
    'app.settings.access-share.confirm-with-subject-title': {'subjectKind', 'group', 'name'},
    'app.settings.access-share.confirm-with-person-message': {'name', 'scope', 'compositions', 'kind', 'rights', 'kindRights'},
    'app.settings.access-share.confirm-with-subject-message': {'subjectKind', 'group', 'name', 'scope', 'compositions', 'kind', 'rights', 'kindRights'},
    'app.settings.access-share.confirm-with-person-message-fixed': {'name', 'composition', 'rights'},
    'app.settings.access-share.confirm-with-subject-message-fixed': {'subjectKind', 'group', 'name', 'composition', 'rights'},
}
MORE_KEYS = {'app.settings.access-share.confirm-more'}

SETTINGS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'settings-page')))
COMPS = tbi.Chart(tbi.render(os.path.join(REPO, 'helm', 'compositions-page'), ['namespace=krateo-composition']))

GROUPS = {
    'person': {'mode': 'person', 'options': [], 'note': '', 'more': False, 'cause': ''},
    'free': {'mode': 'free', 'options': [], 'note': '', 'more': False, 'cause': ''},
    'set': {'mode': 'set', 'options': [{'id': 'ops', 'label': 'ops', 'names': ['/ops']}], 'note': '', 'more': False, 'cause': ''},
}
BASE = {'levels': ['open', 'change', 'delete'], 'kindLevels': ['open'], 'kindOptions': [{'value': 'a|K|ks|ns', 'label': 'K', 'description': 'ns'}],
        'options': [{'value': 'a|K|ks|ns|n|u', 'label': 'n', 'description': 'K · ns'}], 'compositionName': 'alpha'}

LEAF_BAD = ('object', 'array-of-objects')


def node_of(schema, field):
    node = (schema.get('properties') or {}).get(field)
    return node


def is_secret(node):
    return bool(node) and (node.get('format') == 'password' or node.get('writeOnly') is True)


def kind_of(node):
    t = node.get('type')
    if t == 'object' or node.get('properties'):
        return 'object'
    if t == 'array':
        items = node.get('items') or {}
        return 'array-of-objects' if (items.get('type') == 'object' or items.get('properties')) else 'array'
    return 'leaf'


def problems(conf, schema, by_hand):
    out = []
    fields = conf.get('fields') or []
    if len(fields) > FIELD_LIMIT:
        out.append(f'{len(fields)} entries, the limit is {FIELD_LIMIT}')
    params = [e['param'] for e in fields]
    if len(params) != len(set(params)):
        out.append('a parameter name is given twice')
    for p in params:
        if p in by_hand:
            out.append(f'{p} is also written by hand')
    for e in fields:
        node = node_of(schema, e['field'])
        if node is None:
            out.append(f'{e["field"]} is not a field of the form')
            continue
        if kind_of(node) in LEAF_BAD:
            out.append(f'{e["field"]} is not a leaf')
        if is_secret(node):
            out.append(f'{e["field"]} is a secret')
    keys = {conf.get('titleKey'), conf.get('messageKey')}
    for key in keys:
        used = SENTENCES.get(key)
        if used is None:
            out.append(f'{key} has no recorded sentence')
            continue
        missing = used - set(params) - set(by_hand)
        if missing:
            out.append(f'{key} uses {sorted(missing)} which nothing fills')
    if conf.get('moreKey') or any(e.get('moreKey') and e['moreKey'] not in MORE_KEYS for e in fields):
        out.append('an unknown moreKey')
    return out


def check(chart, form, label, fixed):
    for mode, groups in GROUPS.items():
        data = dict(BASE, groups=groups)
        conf = tbi.jq(chart.expression('Form', form, 'actions.rest[0].confirmation'), data)
        schema = json.loads(tbi.jq(chart.expression('Form', form, 'stringSchema'), data))
        by_hand = set((conf.get('messageParams') or {}).keys()) | set((conf.get('titleParams') or {}).keys())
        names = [e['field'] for e in conf['fields']]
        want = ['subjectName'] + (['subjectKind', 'group'] if mode == 'set' else ['subjectKind', 'subjectName'] if mode == 'free' else [])
        want += ['rights'] if fixed else ['scope', 'compositions', 'kind', 'rights', 'kindRights']
        expect(f'{label}/{mode}: the entries', names, want)
        expect(f'{label}/{mode}: problems', problems(conf, schema, by_hand), [])
        expect(f'{label}/{mode}: the keys by mode', (conf['titleKey'].split('confirm-with-')[1].split('-')[0], conf['messageKey'].split('confirm-with-')[1].split('-')[0]),
               ('person' if mode == 'person' else 'subject',) * 2)
        expect(f'{label}/{mode}: the literals stay beside the keys, with no placeholder',
               [bool(conf.get(k)) and '{' not in conf[k] for k in ('title', 'message', 'okLabel')], [True] * 3)
        expect(f'{label}/{mode}: the fixed form names its composition by hand, the Access page does not', conf.get('messageParams'), {'composition': 'alpha'} if fixed else None)
        expect(f'{label}/{mode}: no titleParams', conf.get('titleParams'), None)
        expect(f'{label}/{mode}: the OK label key stays', conf['okLabelKey'], 'app.settings.access-share.submit')
        for e in conf['fields']:
            if e['param'] in ('subjectKind', 'scope', 'rights', 'kindRights'):
                expect(f'{label}/{mode}: {e["param"]} is asked as its constant', e.get('as'), 'value')
        if not fixed:
            c = [e for e in conf['fields'] if e['param'] == 'compositions'][0]
            expect(f'{label}/{mode}: compositions are named, three, then "and N more" with the key of its own', (c.get('maxItems'), c.get('moreKey')), (3, 'app.settings.access-share.confirm-more'))


check(SETTINGS, 'access-share', 'access page', False)
check(COMPS, 'composition-share', 'drawer', True)

# CONTROLS: each fault is seen
data = dict(BASE, groups=GROUPS['set'])
conf = tbi.jq(SETTINGS.expression('Form', 'access-share', 'actions.rest[0].confirmation'), data)
schema = json.loads(tbi.jq(SETTINGS.expression('Form', 'access-share', 'stringSchema'), data))
secret = json.loads(json.dumps(schema)); secret['properties']['subjectName']['format'] = 'password'
if not problems(conf, secret, set()):
    fails.append('control: a secret field named by an entry was not reported')
dup = json.loads(json.dumps(conf)); dup['fields'].append({'param': 'name', 'field': 'rights'})
if not problems(dup, schema, set()):
    fails.append('control: a duplicate parameter name was not reported')
ghost = json.loads(json.dumps(conf)); ghost['fields'].append({'param': 'x', 'field': 'nothere'})
if not problems(ghost, schema, set()):
    fails.append('control: an entry for a field that does not exist was not reported')
SENTENCES['control.key'] = {'name', 'nobody'}
unfilled = dict(conf, messageKey='control.key')
if not problems(unfilled, schema, set()):
    fails.append('control: a placeholder nobody fills was not reported')
del SENTENCES['control.key']

for f in fails:
    print('[FAIL]', f)
if not fails:
    print('[PASS] the write confirmation of the Share form (Access page and drawer) fills its sentence from the form, for every kind of groups answer')
raise SystemExit(len(fails))
