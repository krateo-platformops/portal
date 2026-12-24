#!/usr/bin/env python3
"""The marketplace widgets that read blueprints-catalog and do NOT declare `spotlight` must not depend on it.

`spotlight` (?spotlight=<name>, the global-search hand-off) reorders and marks one card in the catalog's `cards`.
The grid declares it. The header, the Ask button, the category chips, the source toggle and the keyword select do
not (they are `allowUndeclared` in scripts/fixtures/extras-read.json, reason: this probe). It runs the RESTAction's
rendered filter over the catalog fixture with and without `spotlight`, then each widget's widgetDataTemplate
expressions over both results, and fails when a widget's output differs. If a template starts to use `cards`
(or any key that moves with spotlight), declare `spotlight` on that widget and drop its allow entry.

USAGE: test-marketplace-spotlight.py
Exit code = failed checks.
"""
import _jqprog
import glob
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HELM = os.path.join(HERE, '..', 'helm')
FIXTURE = os.path.join(HELM, 'portal', 'tests', 'blueprints-catalog', 'input.default.json')
WIDGETS = ['Button/krateo-marketplace/marketplace-ask-agentiko', 'Listy/krateo-marketplace/marketplace-category-chips',
           'Listy/krateo-marketplace/marketplace-community-toggle',
           'Paragraph/krateo-marketplace/marketplace-count',
           'PageHeader/krateo-marketplace/marketplace-page-header',
           'Listy/krateo-marketplace/marketplace-cloud-chips', 'Listy/krateo-marketplace/marketplace-show-more']


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def jq(prog, data):
    with tempfile.NamedTemporaryFile('w', suffix='.json') as f:
        json.dump(data, f)
        f.flush()
        p = subprocess.run(_jqprog.argv('jq', prog) + [f.name], capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[:300])
    return [json.loads(x) for x in p.stdout.splitlines()]


def main():
    L = load(os.path.join(HERE, 'lint-extras-read.py'), 'lint_extras_read')
    docs, err = L.render(os.path.join(HELM, 'marketplace-page'))
    if docs is None:
        print('FAIL helm template: %s' % err)
        return 1
    ra = [d for d in docs if d.get('kind') == 'RESTAction' and d['metadata']['name'] == 'blueprints-catalog'][0]
    base = json.load(open(FIXTURE))
    names = sorted(base['catalog']['entries'])
    out = {}
    for label, extra in (('without', {}), ('with', {'spotlight': names[0]})):
        out[label] = jq(ra['spec']['filter'], dict(base, **extra))[0]
    failures = []
    print('[INFO] the RESTAction output differs by spotlight in: %s' % ', '.join(
        sorted(k for k in set(out['with']) | set(out['without']) if out['with'].get(k) != out['without'].get(k))))
    by_ident = {'%s/%s/%s' % (d['kind'], d['metadata']['namespace'], d['metadata']['name']): d for d in docs
                if str(d.get('apiVersion', '')).startswith('widgets.templates.krateo.io')}
    checked = 0
    for ident in WIDGETS:
        w = by_ident.get(ident)
        if w is None:
            failures.append('%s: not rendered' % ident)
            continue
        for t in w['spec'].get('widgetDataTemplate') or []:
            expr = t['expression'].strip()
            assert expr.startswith('${') and expr.endswith('}'), expr
            r = [jq(expr[2:-1], out[k]) for k in ('without', 'with')]
            checked += 1
            if r[0] != r[1]:
                failures.append('%s %s: output differs with spotlight set: declare spotlight on it and '
                                'drop its allowUndeclared entry' % (ident, t['forPath']))
        if 'spotlight' in (w['spec'].get('keyExtras') or []):
            failures.append('%s: declares spotlight, so it should not be allowUndeclared' % ident)
    print('[%s] the 7 widgets that do not render the catalog cards give the same output with and without spotlight '
          '(%d expressions)' % ('FAIL' if failures else 'PASS', checked))
    for f in failures:
        print('        ' + f)
    return len(failures)


if __name__ == '__main__':
    import _args
    _args.check()
    sys.exit(main())
