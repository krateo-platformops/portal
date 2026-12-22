#!/usr/bin/env python3
"""Seven small findings of the CTA audit, each checked on the rendered chart, each with a CONTROL on the chart of 1.8.313, the last release before the change (OLD_REF; a tag, since main is the new chart once this is merged) that must fail:
  155 Settings > Theme: a note above Reset says how it differs from Discard changes     160 the grant-scope placeholder names the namespace and says what it is
  163 the existing-grants card says a row click re-scopes the page                       179 the reviews' two caps (24, then 8 a page) are said once, with the numbers
  184 "Record as change request open" has a sentence saying what it does                 199 Save draft says the draft stays in this browser
  40  Clusters search filters as you type.
Uses git and helm; no cluster. With --crds DIR every widget these findings changed is also RESOLVED with its test data and validated against the CRDs in DIR (frontend-crds of the floor).
Usage: test-cta-small.py [--crds DIR]. Exit code = failures."""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',))
import importlib.util
import os
import subprocess
import sys
import tempfile

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD_REF = os.environ.get('OLD_REF', '1.8.313')
fails = []


def render(chart_dir, name):
    with tempfile.TemporaryDirectory() as tmp:
        dst = os.path.join(tmp, name)
        subprocess.run(['cp', '-R', chart_dir, dst], check=True)
        cy = os.path.join(dst, 'Chart.yaml')
        text = open(cy).read().replace('CHART_VERSION', '0.0.1').replace('APP_VERSION', '0.0.1')
        with open(cy, 'w') as out_file:
            out_file.write(text)
        run = subprocess.run(['helm', 'template', 'x', dst, '-n', 'krateo-system'], capture_output=True, text=True)
        if run.returncode:
            raise SystemExit(f'helm template of {name} ({chart_dir}) failed: {run.stderr[:600]}')
        out = run.stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if d}


def old_chart(chart):
    if os.environ.get('OLD_TREE'):  # a tree of the control (a machine that has no git history): OLD_TREE=/path with helm/ in it
        return os.path.join(os.environ['OLD_TREE'], 'helm', chart)
    tmp = tempfile.mkdtemp()
    if subprocess.run(['git', '-C', ROOT, 'cat-file', '-e', f'{OLD_REF}^{{commit}}'], capture_output=True).returncode != 0:  # a shallow checkout has no tags
        subprocess.run(['git', '-C', ROOT, 'fetch', '--quiet', '--depth=1', 'origin', f'refs/tags/{OLD_REF}:refs/tags/{OLD_REF}'], check=True)
    arc = subprocess.run(['git', '-C', ROOT, 'archive', OLD_REF, f'helm/{chart}'], capture_output=True, check=True).stdout
    subprocess.run(['tar', 'x', '-C', tmp], input=arc, check=True)
    return os.path.join(tmp, 'helm', chart)


def wd(docs, kind, name):
    return docs[(kind, name)]['spec'].get('widgetData', {})


def tmpl(docs, kind, name):
    return {t['forPath']: t['expression'] for t in docs[(kind, name)]['spec'].get('widgetDataTemplate', [])}


# each: chart, what to read, the wanted value; the control reads the same from the old chart and must NOT equal it
CASES = [
    ('settings-page', '155 the Reset note exists and is the footer\'s first child',
     lambda d: (('Paragraph', 'settings-theme-reset-note') in d and ('Flex', 'settings-theme-reset-row') in d and [i['resourceRefId'] for i in d[('Flex', 'settings-theme-reset-row')]['spec']['widgetData']['items']] == ['settings-theme-reset-note', 'settings-theme-reset'] and 'settings-theme-reset-row' in tmpl(d, 'Card', 'settings-theme-card')['items']), True),
    ('settings-page', '155 the note is keyed', lambda d: wd(d, 'Paragraph', 'settings-theme-reset-note').get('textKey') if ('Paragraph', 'settings-theme-reset-note') in d else None, 'app.settings.theme-reset.note'),
    ('settings-page', '160 the placeholder is keyed with the namespace as its parameter',
     lambda d: (wd(d, 'Select', 'access-ns-select').get('placeholderKey'), wd(d, 'Select', 'access-ns-select').get('placeholderParams')),
     ('app.settings.access-grant.namespace-placeholder', {'namespace': 'krateo-system'})),
    ('settings-page', '160 the placeholder no longer says "(default)"', lambda d: '(default)' in wd(d, 'Select', 'access-ns-select')['placeholder'], False),
    ('settings-page', '163 the grants card says a row click re-scopes the page', lambda d: wd(d, 'Card', 'access-grants-card').get('headerLeftKey'), 'app.settings.access-grants.row-hint'),
    ('reviews-page', '179 the two caps are one keyed sentence, read from the data, with the English beside it',
     lambda d: tuple(t.get('forPath') and t['forPath'] for t in d[('Paragraph', 'reviews-more')]['spec']['widgetDataTemplate']),
     ('text', 'textKey', 'textParams')),
    ('reviews-page', '184 Record as change request open says what it does', lambda d: wd(d, 'Button', 'review-proposal-record').get('tooltipKey'), 'app.reviews.record.tooltip'),
    ('portal-agents', '199 Save draft says where the draft stays', lambda d: wd(d, 'Form', 'agent-create')['buttonConfig']['draft']['labelKey'] if 'buttonConfig' in wd(d, 'Form', 'agent-create') else None, 'app.agents.create.save-draft-local'),
    ('clusters-page', '40 the Clusters search filters as you type', lambda d: (wd(d, 'Input', 'clusters-search').get('commitWhileTyping'), wd(d, 'Input', 'clusters-search').get('placeholderKey')),
     (True, 'app.clusters.search.placeholder-live')),
]


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def validate_against(crds_dir):
    """Every widget the findings changed, resolved with its test data (the sibling tests' own fixtures), against the CRDs in `crds_dir`."""
    tbi = _load('tbi', 'test-builder-install.py')
    tsp = _load('tsp', 'test-settings-platform.py')
    tpr = _load('tpr', 'test-platform-review.py')
    chart = lambda name: tbi.Chart(tbi.render(os.path.join(ROOT, 'helm', name)))  # noqa: E731
    settings = chart('settings-page')
    tsp.CHART = settings
    theme_out = tsp.read(tsp.ALL)
    for kind, name, out in (('Card', 'settings-theme-card', theme_out), ('Flex', 'settings-theme-reset-row', {}), ('Paragraph', 'settings-theme-reset-note', {}),
                            ('Button', 'settings-theme-reset', theme_out), ('Select', 'access-ns-select', {'options': [{'label': 'team-a', 'value': 'team-a'}]}), ('Card', 'access-grants-card', {})):
        tbi.resolved_widget(settings, kind, name, out, {}, f'{kind}/{name}')
    reviews = chart('reviews-page')
    review_out = tpr.resolved(reviews, 'platform-reviews', tpr.list_responses(), {})
    for kind, name in (('Paragraph', 'reviews-more'), ('Button', 'review-proposal-record')):
        tbi.resolved_widget(reviews, kind, name, review_out, {}, f'{kind}/{name}')
    tbi.resolved_widget(chart('clusters-page'), 'Input', 'clusters-search', {}, {}, 'Input/clusters-search')
    # the agent form reads what agent-formdef emits: a schema string, the properties to hide, the values to open with (the shapes, not a run of the RESTAction)
    tbi.resolved_widget(chart('portal-agents'), 'Form', 'agent-create', {'schemaString': '{"type": "object", "properties": {}}', 'propertiesToHide': [], 'initialValues': {}}, {}, 'Form/agent-create')
    problems = tbi.validate_resolved(crds_dir)
    print(f'{len(tbi.RESOLVED)} resolved widgets validated against {crds_dir}')
    return list(dict.fromkeys(problems))


def main():
    cache = {}
    for chart, label, read, want in CASES:
        if chart not in cache:
            cache[chart] = (render(os.path.join(ROOT, 'helm', chart), chart), render(old_chart(chart), chart))
        new, old = cache[chart]
        for tag, docs, expect_equal in (('now', new, True), ('CONTROL main', old, False)):
            try:
                got = read(docs)
            except Exception as exc:  # noqa: BLE001 - a missing widget on main is the control failing, as wanted
                got = f'<{type(exc).__name__}>'
            if (got == want) != expect_equal:
                fails.append(f'{label} [{tag}]: got {got!r}, want {"" if expect_equal else "something else than "}{want!r}')
    args = sys.argv[1:]
    if '--crds' in args:
        fails.extend(f'CRD: {p}' for p in validate_against(args[args.index('--crds') + 1]))
    for x in fails:
        print('FAIL', x)
    print('ok' if not fails else f'{len(fails)} failure(s)')
    return len(fails)


if __name__ == '__main__':
    raise SystemExit(1 if main() else 0)
