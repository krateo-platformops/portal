#!/usr/bin/env python3
"""An edit form waits until the current values are read.

A Form that opens with the values of an existing object (`initialValues`) and writes with a PATCH or a PUT replaces that object's values with whatever
the form holds. When the read of the object failed, a form that opens anyway holds invented starting values (a group "none", a preset "viewer", 0
replicas) and a save overwrites the real ones. So such a form must tie its Save to that read: a widgetDataTemplate `submitDisabled` (and the form's
`disabled` and a `notices` reason, which scripts/test-edit-forms-refuse-unread.py runs) computed from the read's error.

This lint finds every helm/*/templates/form.*.yaml that has `initialValues` and writes with PATCH or PUT, and fails when it has no `submitDisabled`
entry in its widgetDataTemplate, unless it names an exception: the annotation `krateo.io/edit-unread-exempt` with a `-reason` (why a failed read cannot
overwrite anything: e.g. the payload sends only the fields the person typed), or it is listed in PENDING below (not yet judged: the list only shrinks).
A PENDING form that has since been fixed is only reported, so two branches that fix and list the same form do not block each other.

Usage: lint-edit-forms-unread.py. Exit code = number of findings.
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

# Forms that open with values and write with PATCH/PUT and are not yet judged (or are fixed in a branch not merged yet). Each with its reason.
PENDING = {}
WRITES = re.compile(r'(?m)^\s*(?:-\s*)?(?:verb|method):\s*(PATCH|PUT)\b|Content-Type:\s*application/(?:merge-)?(?:json-)?patch\+json')


def scan(path, text):
    """('exempt' | 'fixed' | 'open', why) for a form that is in scope, else None."""
    if 'initialValues' not in text or not WRITES.search(text):
        return None
    template = text.split('widgetDataTemplate:', 1)[1] if 'widgetDataTemplate:' in text else ''
    if re.search(r'forPath:\s*submitDisabled\b', template):
        return ('fixed', '')
    m = re.search(r'krateo\.io/edit-unread-exempt:\s*"?([^"\n]+)"?', text)
    if m:
        reason = re.search(r'krateo\.io/edit-unread-exempt-reason:\s*"?([^"\n]{20,})"?', text)
        return ('exempt', '') if reason else ('open', 'the exemption has no reason (krateo.io/edit-unread-exempt-reason, at least 20 characters)')
    return ('open', '')


def lint(root, pending):
    problems, notes = [], []
    seen = set()
    for path in sorted(glob.glob(os.path.join(root, 'helm', '*', 'templates', 'form.*.yaml'))):
        rel = os.path.relpath(path, root)
        res = scan(rel, open(path, encoding='utf-8').read())
        if res is None:
            continue
        seen.add(rel)
        state, why = res
        if state == 'open' and rel not in pending:
            problems.append(f'{rel}: opens with values and writes with PATCH/PUT, but no widgetDataTemplate `submitDisabled` ties Save to the read of those values{(" (" + why + ")") if why else ""}: add one, or annotate krateo.io/edit-unread-exempt with a -reason')
        elif state == 'fixed' and rel in pending:
            notes.append(f'{rel} is in PENDING but already has submitDisabled: remove it from PENDING')
    for rel in pending:
        if rel not in seen:
            notes.append(f'{rel} is in PENDING but is no longer an edit form in scope: remove it')
    return problems, notes


def selftest():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, 'helm', 'x', 'templates')
        os.makedirs(d)
        body = 'kind: Form\nspec:\n  widgetData:\n    layout: vertical\n  widgetDataTemplate:\n    - forPath: initialValues\n      expression: x\n{extra}  resourcesRefs:\n    items:\n      - verb: PATCH\n'
        def write(name, extra, head=''):
            open(os.path.join(d, name), 'w').write(head + body.replace('{extra}', extra))
        write('form.open.yaml', '')
        write('form.fixed.yaml', '    - forPath: submitDisabled\n      expression: y\n')
        write('form.exempt.yaml', '', 'metadata:\n  annotations:\n    krateo.io/edit-unread-exempt: "yes"\n    krateo.io/edit-unread-exempt-reason: "only the typed fields are sent, nothing is replaced"\n')
        write('form.noreason.yaml', '', 'metadata:\n  annotations:\n    krateo.io/edit-unread-exempt: "yes"\n')
        problems, _ = lint(tmp, {})
        names = sorted(p.split(':')[0] for p in problems)
        assert names == ['helm/x/templates/form.noreason.yaml', 'helm/x/templates/form.open.yaml'], names
        problems, notes = lint(tmp, {'helm/x/templates/form.open.yaml': 'r', 'helm/x/templates/form.fixed.yaml': 'r', 'helm/x/templates/form.gone.yaml': 'r'})
        assert [p.split(':')[0] for p in problems] == ['helm/x/templates/form.noreason.yaml'], problems
        assert len(notes) == 2, notes


def main():
    selftest()
    problems, notes = lint(REPO, PENDING)
    for n in notes:
        print('note: ' + n)
    for p in problems:
        print('FAIL: ' + p)
    print(f'{"ok" if not problems else "FAIL"}: {len(PENDING)} pending, {len(problems)} finding(s)')
    return len(problems)


if __name__ == '__main__':
    sys.exit(min(main(), 255))
