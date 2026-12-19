#!/usr/bin/env python3
"""
lint-nav-label-key — a sidebar entry's name is a catalog key, and the key is in the frontend catalog.

`krateo.io/nav-label` is the English name a page root gives its sidebar entry. Beside it, `krateo.io/nav-label-key`
names the frontend catalog key for that name (restaction.sidebar-nav emits it as the item's `labelKey`, the Menu's
own `<field>Key` sibling; the frontend resolves it in the viewer's language and falls back to the label). Losing
the key is silent: the entry renders, in English, for everyone. So, over every rendered page root:

  - a root with a `nav-label` has a `nav-label-key`, and a `nav-label-key` has a `nav-label` (a key with no label
    would resolve into a label and unhide a route that was meant to be hidden);
  - the key follows the catalog's scheme `app.<area>.<component>.<purpose>` (lowercase, kebab inside a segment);
  - THE SAME FOR THE GROUP HEADING: `krateo.io/nav-group` pairs with `krateo.io/nav-group-key`, held to the same rules;
  - THE GROUP IS IN THE STATED ORDER: every `nav-group` a shipped root names is in the portal chart's `nav.groupOrder`
    (helm/portal/values.yaml). A group not listed there still draws, but after the listed ones, in no declared place: a
    new page with a new (or misspelt, or renamed) group would land at the bottom of the sidebar unnoticed;
  - the key has an entry in the frontend catalog, English AND Italian, and the English entry IS the `nav-label`, so
    the literal the sidebar falls back to and the text the catalog says cannot drift apart or point at another text.

THE CATALOG is the frontend repository's ui/src/i18n/en.json and it.json: `--catalog DIR` reads them from a checkout
(the frontend's ui/src/i18n), else they are fetched from the frontend's main. A key a chart names before the catalog
has it fails here: the catalog change is merged first (data before consumer), which is also the order it rolls in.

Another repository's charts adopt the convention by adding the annotation beside theirs; this lint is the part
that cannot reach them, so they pin the same facts in their own tests.

`check(docs, en, it)` returns the findings, so test-sidebar-nav can hold it against controls. Exit code = findings.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--catalog',))
import importlib.util
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('tbi', os.path.join(HERE, 'test-builder-install.py'))
tbi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tbi)

LABEL = 'krateo.io/nav-label'
KEY = 'krateo.io/nav-label-key'
GROUP = 'krateo.io/nav-group'
GROUP_KEY = 'krateo.io/nav-group-key'
SEGMENT = r'[a-z0-9]+(?:-[a-z0-9]+)*'
SCHEME = re.compile(rf'^app\.{SEGMENT}\.{SEGMENT}\.{SEGMENT}$')
CATALOG_URL = 'https://raw.githubusercontent.com/krateo-platformops/frontend/main/ui/src/i18n/'


def _pair(who, name_field, key_field, notes, en, it):
    """The findings for one name annotation and its key annotation (the sidebar group heading)."""
    name, key = notes.get(name_field), notes.get(key_field)
    if name is None and key is None:
        return []
    if name and not key:
        return [f'{who}: {name_field} {name!r} has no {key_field}: the heading is English for everyone']
    if key and not name:
        return [f'{who}: {key_field} {key!r} with no {name_field}: the key would give an entry a heading it does not have']
    if not isinstance(key, str) or not SCHEME.match(key):
        return [f'{who}: {key_field} {key!r} is not app.<area>.<component>.<purpose> (lowercase, kebab inside a segment)']
    found = []
    if key not in en:
        found.append(f'{who}: {key_field} {key!r} has no entry in the frontend catalog (en.json)')
    elif en[key] != name:
        found.append(f'{who}: {key_field} {key!r} is {en[key]!r} in the catalog, but {name_field} is {name!r}')
    if key not in it:
        found.append(f'{who}: {key_field} {key!r} has no entry in the frontend catalog (it.json)')
    return found


def check(docs, en, it):
    """The findings, as strings, over a list of rendered documents and the two catalogs."""
    found = []
    for doc in docs:
        notes = (doc.get('metadata') or {}).get('annotations') or {}
        meta = doc.get('metadata') or {}
        who = f"{doc.get('kind')} {meta.get('namespace', '?')}/{meta.get('name')}"
        found += _pair(who, GROUP, GROUP_KEY, notes, en, it)
        if LABEL not in notes and KEY not in notes:
            continue
        label, key = notes.get(LABEL), notes.get(KEY)
        if label and not key:
            found.append(f'{who}: {LABEL} {label!r} has no {KEY}: the entry is English for everyone')
            continue
        if key and not label:
            found.append(f'{who}: {KEY} {key!r} with no {LABEL}: the key would give a hidden route a sidebar entry')
            continue
        if not isinstance(key, str) or not SCHEME.match(key):
            found.append(f'{who}: {KEY} {key!r} is not app.<area>.<component>.<purpose> (lowercase, kebab inside a segment)')
            continue
        if key not in en:
            found.append(f'{who}: {KEY} {key!r} has no entry in the frontend catalog (en.json)')
        elif en[key] != label:
            found.append(f'{who}: {KEY} {key!r} is {en[key]!r} in the catalog, but {LABEL} is {label!r}')
        if key not in it:
            found.append(f'{who}: {KEY} {key!r} has no entry in the frontend catalog (it.json)')
    return found


def check_group_order(docs, order):
    """The findings for a page root whose `nav-group` is not in the stated group order."""
    found = []
    for doc in docs:
        meta = doc.get('metadata') or {}
        group = (meta.get('annotations') or {}).get(GROUP)
        if group and group not in order:
            found.append(f"{doc.get('kind')} {meta.get('namespace', '?')}/{meta.get('name')}: {GROUP} {group!r} is not in nav.groupOrder {order}: "
                         'add it there, at the place the sidebar should draw it')
    return found


def shipped_group_order():
    """`nav.groupOrder` as helm/portal/values.yaml ships it."""
    import yaml
    with open(os.path.join(HERE, '..', 'helm', 'portal', 'values.yaml'), encoding='utf-8') as fh:
        return (yaml.safe_load(fh).get('nav') or {}).get('groupOrder') or []


def load(catalog):
    """(en, it): from the directory `catalog`, else the frontend's main."""
    out = []
    for name in ('en.json', 'it.json'):
        if catalog:
            with open(os.path.join(catalog, name), encoding='utf-8') as fh:
                out.append(json.load(fh))
        else:
            with urllib.request.urlopen(CATALOG_URL + name, timeout=60) as resp:
                out.append(json.loads(resp.read().decode('utf-8')))
    return out


def main():
    catalog = sys.argv[sys.argv.index('--catalog') + 1] if '--catalog' in sys.argv else None
    en, it = load(catalog)
    docs = tbi.render_portal_and_pages()
    findings = check(docs, en, it)
    # Controls: the lint must catch each way a key goes wrong, or it is not looking.
    root = {'kind': 'Flex', 'metadata': {'name': 'page-x', 'namespace': 'ns', 'annotations': {LABEL: 'Settings', KEY: 'app.settings.header.title'}}}
    sample_en, sample_it = {'app.settings.header.title': 'Settings'}, {'app.settings.header.title': 'Impostazioni'}
    controls = [
        ('a good root passes', root, 0),
        ('a label with no key', {**root, 'metadata': {**root['metadata'], 'annotations': {LABEL: 'Settings'}}}, 1),
        ('a key with no label', {**root, 'metadata': {**root['metadata'], 'annotations': {KEY: 'app.settings.header.title'}}}, 1),
        ('a malformed key', {**root, 'metadata': {**root['metadata'], 'annotations': {LABEL: 'Settings', KEY: 'Settings'}}}, 1),
        ('a key the catalog lacks', {**root, 'metadata': {**root['metadata'], 'annotations': {LABEL: 'Settings', KEY: 'app.settings.nav.nowhere'}}}, 2),
        ('a key that says another text', {**root, 'metadata': {**root['metadata'], 'annotations': {LABEL: 'Setting', KEY: 'app.settings.header.title'}}}, 1),
    ]
    for name, doc, want in controls:
        got = len(check([doc], sample_en, sample_it))
        if got != want:
            findings.append(f'control "{name}": {got} finding(s), expected {want}')
    group = {**root, 'metadata': {**root['metadata'], 'annotations': {GROUP: 'Platform', GROUP_KEY: 'app.portal.nav-group.platform'}}}
    gen, git_ = {'app.portal.nav-group.platform': 'Platform'}, {'app.portal.nav-group.platform': 'Piattaforma'}
    for name, notes, want in (
            ('a good group', {GROUP: 'Platform', GROUP_KEY: 'app.portal.nav-group.platform'}, 0),
            ('a group with no key', {GROUP: 'Platform'}, 1),
            ('a group key with no group', {GROUP_KEY: 'app.portal.nav-group.platform'}, 1),
            ('a group key the catalog lacks', {GROUP: 'Platform', GROUP_KEY: 'app.portal.nav-group.nowhere'}, 2),
            ('a group key that says another text', {GROUP: 'Platforms', GROUP_KEY: 'app.portal.nav-group.platform'}, 1)):
        got = len(check([{**group, 'metadata': {**group['metadata'], 'annotations': notes}}], gen, git_))
        if got != want:
            findings.append(f'control "{name}": {got} finding(s), expected {want}')
    if len(check([root], sample_en, {})) != 1:
        findings.append('control "a key with no Italian entry" was not caught')
    order = shipped_group_order()
    findings += check_group_order(docs, order)
    in_order = {**group, 'metadata': {**group['metadata'], 'annotations': {GROUP: 'Support'}}}
    for name, doc, want in (('a group in the order', in_order, 0), ('a group the order lacks', {**in_order, 'metadata': {**in_order['metadata'], 'annotations': {GROUP: 'Platform'}}}, 1)):
        got = len(check_group_order([doc], ['Operations', 'Support']))
        if got != want:
            findings.append(f'control "{name}": {got} finding(s), expected {want}')
    if not order:
        findings.append('nav.groupOrder is empty in helm/portal/values.yaml: the lint is looking at nothing')
    labelled = [d for d in docs if LABEL in ((d.get('metadata') or {}).get('annotations') or {})]
    grouped = [d for d in docs if GROUP in ((d.get('metadata') or {}).get('annotations') or {})]
    if not grouped:
        findings.append('no page root with a nav-group was rendered: the lint is looking at nothing')
    if not labelled:
        findings.append('no page root with a nav-label was rendered: the lint is looking at nothing')
    for finding in findings:
        print(f'[FAIL] {finding}')
    print(f'nav-label-key: {len(labelled)} labelled root(s), {len(grouped)} grouped, {len(findings)} finding(s)')
    return len(findings)


if __name__ == '__main__':
    sys.exit(main())
