#!/usr/bin/env python3
"""The shared reason keys (scripts/gen-reason-defs.py): app.shared.reason-<kind>.<type>-<status>-<reason>.

Every row of core-provider's three reason tables that has an `action` gets ONE stable key, each part lowercase kebab, four dot segments (the catalog's own rule); the generated
defs carry it as `actionKey` beside `action`, the generated English catalog entry is core-provider's own text, and every key has an Italian draft. This checks the spelling
(the cases that matter: CamelCase and acronyms), that no two rows share a key (a collision is refused, with a control), that the defs, the English catalog and the Italian
drafts name the same keys, and that no draft is stale against the English it was written for.

Usage: test-reason-keys.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
spec = importlib.util.spec_from_file_location('gen', os.path.join(HERE, 'gen-reason-defs.py'))
gen = importlib.util.module_from_spec(spec)
sys.modules['gen'] = gen
spec.loader.exec_module(gen)

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def main():
    k = gen.reason_key
    check('CamelCase is split into kebab parts', k('composition', 'Ready', 'False', 'ControllerActive'), 'app.shared.reason-composition.ready-false-controller-active')
    check('a run of capitals is one word until the next', (gen.kebab('HTTPRoute'), gen.kebab('ScaledToZero'), gen.kebab('CRDEstablished'), gen.kebab('v2Ready')), ('http-route', 'scaled-to-zero', 'crd-established', 'v2-ready'))
    check('a reasonFrom entry (no reason) spells it `from`', k('composition', 'ApiResolved', 'False', None), 'app.shared.reason-composition.api-resolved-false-from')
    check('the three kinds', [k(x, 'Ready', 'True', 'Available') for x in ('composition', 'blueprint', 'cluster')],
          ['app.shared.reason-composition.ready-true-available', 'app.shared.reason-blueprint.ready-true-available', 'app.shared.reason-cluster.ready-true-available'])

    # A collision is refused. Two rows that kebab to the same key (Foo-Bar and FooBar) are a table this must not generate from.
    twin = {'ready-reasons': {'reasons': [{'condition': 'Ready', 'status': 'False', 'reason': 'FooBar', 'action': 'a'}, {'condition': 'Ready', 'status': 'False', 'reason': 'Foo-Bar', 'action': 'b'}]},
            'cd-ready-reasons': {'reasons': []}, 'kubernetestarget-reasons': {'reasons': []}}
    _en, collisions = gen.shared_catalog(twin)
    check('two rows that spell one key are reported (control)', collisions, ['app.shared.reason-composition.ready-false-foo-bar'])

    en = json.load(open(os.path.join(REPO, gen.EN_JSON), encoding='utf-8'))
    it = json.load(open(os.path.join(REPO, gen.IT_JSON), encoding='utf-8'))
    check('every generated key is in the catalog\'s spelling', [x for x in en if not gen.KEY_PATTERN.match(x)], [])
    rx = re.compile(r'^app\.[a-z0-9]+(-[a-z0-9]+)*(\.[a-z0-9]+(-[a-z0-9]+)*){2,}$')
    check('...and in the frontend\'s own key rule (chromeKeys)', [x for x in en if not rx.match(x)], [])
    check('English and Italian name the same keys, none empty', (sorted(en) == sorted(it), [x for x in list(en.values()) + list(it.values()) if not x.strip()]), (True, []))
    titles = [gen.title_key(r) for r in gen.CD_FAILED_TITLES] + [gen.CD_FAILED_TITLE_GENERIC_KEY]
    check('every Alert title, and the generic one, has a key in the English and the Italian catalog with its own text',
          ([x for x in titles if x not in en or x not in it], [x for r, t in gen.CD_FAILED_TITLES.items() if en.get(gen.title_key(r)) != t.replace("'", '\u2019')]), ([], []))
    check('no ICU brace in a sentence (they are plain text, never format arguments)', [v for v in list(en.values()) + list(it.values()) if '{' in v or '}' in v], [])

    # The defs carry the same keys as the catalog, and the sentence beside each is the catalog's English.
    text = open(os.path.join(REPO, 'helm', 'portal', 'templates', '_reason-actions.tpl'), encoding='utf-8').read()
    in_defs = {}
    for m in re.finditer(r'\{"action": "((?:[^"\\]|\\.)*)", "actionKey": "([^"]+)"', text):
        in_defs[m.group(2)] = json.loads('"' + m.group(1) + '"')
    title_keys = {gen.title_key(r): r for r in gen.CD_FAILED_TITLES}
    check('the defs name exactly the catalog\'s keys (the action keys, and beside them the Alert titles\')', sorted(set(in_defs) | set(title_keys) | {gen.CD_FAILED_TITLE_GENERIC_KEY}), sorted(en))
    check('each Alert title key the catalog holds is named in the defs', [x for x in title_keys if '"' + x + '"' not in text], [])
    check('...with the catalog\'s English beside each (the fallback is the source; the catalog spells an apostrophe typographically)', {x: v for x, v in in_defs.items() if en.get(x) != v.replace("'", '\u2019')}, {})
    check('a step with no action has no key', bool(re.search(r'"action": "", "actionKey"', text)), False)
    # Copies stay identical (their own test); here: every copy carries the same keys.
    for rel in ('helm/blueprints-page/templates/_reason-actions.tpl', 'helm/compositions-page/templates/_reason-actions.tpl', 'helm/dashboard-page/templates/_reason-actions.tpl'):
        copy = open(os.path.join(REPO, rel), encoding='utf-8').read()
        check(f'{rel}: the same keys', sorted(set(re.findall(r'"actionKey": "([^"]+)"', copy)) | set(title_keys) | {gen.CD_FAILED_TITLE_GENERIC_KEY}), sorted(en))

    # No stale draft: every draft is keyed by an English text that core-provider still has.
    drafts = json.load(open(os.path.join(REPO, gen.IT_DRAFTS), encoding='utf-8'))
    check('every Italian draft is for an English sentence a row still has', sorted(set(drafts) - {v.replace('\u2019', "'") for v in en.values()}), [])
    check('no straight apostrophe in an Italian draft (in ICU it is the quote character)', [v for v in it.values() if "'" in v], [])

    for line in failures:
        print(f'FAIL  {line}')
    print(f'{"FAILED" if failures else "ok"}: reason keys ({len(failures)} failure(s), {len(en)} keys)')
    raise SystemExit(1 if failures else 0)


main()
