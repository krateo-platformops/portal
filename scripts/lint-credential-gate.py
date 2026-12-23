#!/usr/bin/env python3
"""A RESTAction stage that reads with the PLATFORM's credential must be gated by the caller's own rights.

WHY. A stage that names an `endpointRef` (ClickHouse through clickhouse-portal-endpoint, the sse-proxy, a render
or a git endpoint) is answered with the endpoint's own credential, which no person's Kubernetes rights limit. What
such a stage is asked for, and whether it is asked at all, is therefore the only thing standing between a person
and data they may not read. The question whether the person may see it must therefore be part of the same RESTAction.

THE RULE, per rendered chart, in every chart and every single-flag state (the render and flag discovery of
lint-dangling-refs.py): every stage with an `endpointRef` must
  1. depend (`dependsOn.name`), directly or through the stages it waits for, on a stage that is asked AS THE
     CALLER: a stage with a `userAccessFilter` or an `access` review, a SelfSubjectAccessReview, or a read of the
     apiserver made with the caller's identity (a GET of a path under /api or /apis with no endpointRef: the page's
     own Flex as the caller, the composition's own list, the object itself); and
  2. READ that stage in its `dependsOn.iterator` (`.<stage>`): a dependency that only orders the stages gates nothing,
     because an iterator that yields an element whatever the answer makes the call anyway.
No answer must mean no call: the iterator yields nothing when the gate stage has no item.

EXCEPTIONS are a list in this file, each with its reason, and only for a chart whose reader groups are, by default,
exactly the administrators (observability-page: whoever is listed in `readerGroups` sees the telemetry of the whole
platform, unfiltered, and that is the description its values.yaml gives for the key, in a sentence that starts "Whoever is listed here sees"). The exception is valid only
while that stays true: the lint reads the chart's values.yaml and refuses it otherwise.

A control runs first on planted RESTActions: a stage with no gate, a gate that is only an ordering, a gate that is
not asked as the caller, and the gated forms that must pass.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import functools
import importlib.util
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('dangling', os.path.join(HERE, 'lint-dangling-refs.py'))
dangling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dangling)

# chart -> why its credential stages need no gate of their own. The reader groups of the chart must be [admins].
EXCEPTIONS = {
    'portal-agents': 'the page is for the administrators only (readerGroups defaults to [admins]); it shows the agents\' token use of the whole platform',
    'settings-page': 'the page is for the administrators only (readerGroups defaults to [admins]); it lists every user\'s last sign-in',
    'observability-page': 'the page is for the administrators only (readerGroups defaults to [admins]); every figure it shows is the platform\'s '
                          'telemetry and is meant to be read whole by whoever may open the page',
}
# (chart, RESTAction, step) -> why this one stage needs no gate. For data that is the same for every caller and is not a person's.
STAGE_EXCEPTIONS = {
    ('blueprints-page', 'blueprint-detail', 'catalogLive'): 'reads the blueprint catalog index, the same for every caller (public chart repository content)',
    ('compositions-page', 'composition-detail-catalog', 'catalogLive'): 'reads the blueprint catalog index, the same for every caller (public chart repository content)',
    ('dashboard-page', 'dashboard-first-creates', 'catalogLive'): 'reads the blueprint catalog index, the same for every caller (public chart repository content)',
    ('marketplace-page', 'blueprint-install-formdef', 'catalogLive'): 'reads the blueprint catalog index, the same for every caller (public chart repository content)',
    ('marketplace-page', 'blueprint-install-origin', 'catalogLive'): 'reads the blueprint catalog index, the same for every caller (public chart repository content)',
    ('marketplace-page', 'blueprints-catalog', 'catalogLive'): 'reads the blueprint catalog index, the same for every caller (public chart repository content)',
    ('marketplace-page', 'marketplace-detail', 'catalogLive'): 'reads the blueprint catalog index, the same for every caller (public chart repository content)',
    ('portal', 'blueprint-render', 'render'): 'renders the chart the caller sends in the request and stores or reads nothing of anyone',
}
PLAIN_WARNING = 'whoever is listed here sees'


def asked_as_caller(step):
    """True when the stage's answer depends on what the CALLER may do."""
    if step.get('userAccessFilter') or step.get('access'):
        return True
    path = str(step.get('path') or '')
    if path.endswith('/selfsubjectaccessreviews'):
        return True
    return not step.get('endpointRef') and path.startswith(('/api/', '/apis/', '${ "/api/', '${ "/apis/'))


def reads(iterator, name):
    """`.name` as a path from the dict's root (`.found`, `$d.found`), not a field of something else (`.x.found`) or a longer name (`.foundation`)."""
    return re.search(r'(?:(?<![\w$.])\.|\$\w+\.)' + re.escape(name) + r'(?![\w])', iterator or '') is not None


def gated(step, by_name, trail=()):
    """True when the stage's iterator reads a stage asked as the caller, or reads a stage that is itself gated in that way,
    on the chain of stages it waits for."""
    dep = step.get('dependsOn') or {}
    iterator = dep.get('iterator') or ''
    seen, queue = set(trail), [dep.get('name') or '']
    while queue:
        current = queue.pop(0)
        if not current or current in seen or current not in by_name:
            continue
        seen.add(current)
        other = by_name[current]
        if reads(iterator, current) and (asked_as_caller(other) or gated(other, by_name, tuple(seen))):
            return True
        queue.append((other.get('dependsOn') or {}).get('name') or '')
    return False


def findings_in_ra(chart, ra):
    """The stages of one RESTAction that use the platform's credential without a gate on the caller's rights."""
    found = []
    api = [s for s in ((ra.get('spec') or {}).get('api') or []) if isinstance(s, dict)]
    by_name = {s.get('name'): s for s in api}
    name = (ra.get('metadata') or {}).get('name')
    for step in api:
        if not step.get('endpointRef'):
            continue
        where = f'{chart}: RESTAction {name} step {step.get("name")}'
        dep = step.get('dependsOn') or {}
        if (chart, name, step.get('name')) in STAGE_EXCEPTIONS:
            continue
        if gated(step, by_name):
            continue
        if not dep.get('name'):
            found.append(f'{where} uses the platform credential ({step["endpointRef"].get("name")}) and waits for no stage: '
                         'ask the caller\'s right first (an `access` review, a userAccessFilter, or the object itself as the caller) and make the iterator read it')
        else:
            found.append(f'{where} uses the platform credential ({step["endpointRef"].get("name")}) but its iterator reads no stage asked as the caller '
                         f'(it depends on {dep.get("name")!r}): a dependency that only orders the stages gates nothing')
    return found


# Pure in its arguments, and called with the same rendered text in every flag state that leaves this chart alone (see
# lint-dangling-refs.py, render_text): computed once per distinct text.
@functools.lru_cache(maxsize=None)
def findings_in(text, chart):
    found, seen = [], 0
    for doc in yaml.safe_load_all(text):
        if isinstance(doc, dict) and doc.get('kind') == 'RESTAction':
            seen += sum(1 for s in ((doc.get('spec') or {}).get('api') or []) if isinstance(s, dict) and s.get('endpointRef'))
            found += findings_in_ra(chart, doc)
    return found, seen


def exception_problems(chart_dir):
    """The reasons an exception does not hold for this chart's values.yaml."""
    path = os.path.join(chart_dir, 'values.yaml')
    try:
        text = open(path, encoding='utf-8').read()
        values = yaml.safe_load(text) or {}
    except OSError as e:
        return [f'{os.path.basename(chart_dir)}: cannot read values.yaml: {e}']
    problems = []
    if values.get('readerGroups') != ['admins']:
        problems.append(f'{os.path.basename(chart_dir)}: listed as an exception (administrators only) but readerGroups defaults to {values.get("readerGroups")!r}')
    block = re.search(r'#\s*@schema\n((?:#.*\n)*?)#\s*@schema\nreaderGroups:', text)
    if not block or PLAIN_WARNING not in block.group(1).replace('\n# ', ' ').lower():
        problems.append(f'{os.path.basename(chart_dir)}: the description of `readerGroups` in values.yaml must say plainly, in a sentence that starts "Whoever is listed here sees", what the page shows to everyone listed')
    return problems


def control():
    def ra(*steps):
        return yaml.safe_dump({'kind': 'RESTAction', 'metadata': {'name': 'x'}, 'spec': {'api': list(steps)}})
    ch = {'name': 'perf', 'endpointRef': {'name': 'clickhouse-portal-endpoint'}, 'path': '/?query=1'}
    found = {'name': 'found', 'path': '/apis/composition.krateo.io/v1/things', 'userAccessFilter': {'verb': 'list'}}
    review = {'name': 'may', 'path': '/apis/authorization.k8s.io/v1/selfsubjectaccessreviews', 'verb': 'POST'}
    flex = {'name': 'gate', 'path': '/apis/widgets.templates.krateo.io/v1beta1/namespaces/x/flexes/page'}
    sibling = {'name': 'other', 'path': '/apis/x/v1/y', 'dependsOn': {'name': ''}}
    problems = []
    cases = [
        ('no dependency at all', ra(dict(ch, dependsOn={'name': '', 'iterator': '[ {n: .name} ]'})), 1),
        ('a gate that only orders (iterator does not read it)', ra(found, dict(ch, dependsOn={'name': 'found', 'iterator': '[ {n: .name} ]'})), 1),
        ('a gate that is not asked as the caller', ra({'name': 'prep', 'endpointRef': {'name': 'e'}, 'path': '/x'},
                                                       dict(ch, dependsOn={'name': 'prep', 'iterator': '.prep // []'})), 2),
        ('a gate the stage does not depend on', ra(found, dict(ch, dependsOn={'name': 'other', 'iterator': '.found // []'}), sibling), 1),
        ('a gate whose name only looks like a read (.foundation)', ra(found, dict(ch, dependsOn={'name': 'found', 'iterator': '.foundation'})), 1),
        ('the caller\'s list, read by the iterator', ra(found, dict(ch, dependsOn={'name': 'found', 'iterator': '.found | arrays | .[]'})), 0),
        ('an access review, read by the iterator', ra(review, dict(ch, dependsOn={'name': 'may', 'iterator': '[ select(.may.allowed == true) | 1 ]'})), 0),
        ('the page\'s own Flex as the caller', ra(flex, dict(ch, dependsOn={'name': 'gate', 'iterator': '.gate // []'})), 0),
        ('a gate two stages up', ra(found, {'name': 'mid', 'dependsOn': {'name': 'found'}, 'path': '/apis/x/v1/z'},
                                    dict(ch, dependsOn={'name': 'mid', 'iterator': '.found | arrays | .[]'})), 0),
        ('no endpointRef at all', ra({'name': 'plain', 'path': '/apis/x/v1/y'}), 0),
    ]
    for label, text, want in cases:
        got = len(findings_in(text, 'control')[0])
        if got != want:
            problems.append(f'control: {label}: {got} finding(s), want {want}')
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        ok = '# @schema\n# description: Groups. Whoever is listed here sees all of it.\n# @schema\nreaderGroups:\n  - admins\n'
        for label, body, want in [
            ('an administrators-only chart with the plain warning', ok, 0),
            ('an administrators-only chart without the warning', '# @schema\n# description: Groups.\n# @schema\nreaderGroups:\n  - admins\n', 1),
            ('a chart that also lists another group', ok.replace('  - admins\n', '  - admins\n  - readers\n'), 1),
        ]:
            open(os.path.join(d, 'values.yaml'), 'w').write(body)
            got = len(exception_problems(d))
            if got != want:
                problems.append(f'control: {label}: {got} problem(s), want {want}')
    return problems


def main():
    problems = control()
    if problems:
        for p in problems:
            print(f'[FAIL] {p}')
        return len(problems)
    print('[PASS] control: an ungated stage, a gate that only orders, a gate not asked as the caller and a gate the stage does not depend on are found; '
          'the caller\'s list, an access review, the page\'s own Flex and a gate two stages up pass')
    if not dangling.CHARTS:
        print('lint-credential-gate: FAILED: discovered ZERO charts. A run that checked nothing is not a clean run.')
        return 1
    states = [('defaults', {})]
    for chart in dangling.CHARTS:
        for flag, on in dangling.gate_flags(chart):
            states.append((f'{os.path.basename(chart)}:{flag}={on}', {chart: [f'{flag}={on}']}))
    found, renders, stages, excused = set(), 0, 0, set()
    for label, overrides in states:
        most = 0
        for chart in dangling.CHARTS:
            text = dangling.render_text(chart, overrides.get(chart, ()))
            if text is None:
                print(f'lint-credential-gate: FAILED: {os.path.basename(chart)} did not render in state {label}')
                return 1
            renders += 1
            f, n = findings_in(text, os.path.basename(chart))
            most += n
            if os.path.basename(chart) in EXCEPTIONS:
                excused.add(chart)
                continue
            found.update(f)
        stages = max(stages, most)
    for chart in sorted(excused):
        found.update(exception_problems(chart))
    if stages == 0:
        print('lint-credential-gate: FAILED: no endpointRef stage rendered in any state. A run that checked nothing is not a clean run.')
        return 1
    for f in sorted(found):
        print(f'[FAIL] {f}')
    print(f'lint-credential-gate: {len(dangling.CHARTS)} chart(s), {len(states)} flag state(s), {renders} render(s), up to {stages} platform-credential stage(s) in one state, '
          f'{len(excused)} administrators-only chart(s) excepted, {len(found)} finding(s)')
    return min(len(found), 125)


if __name__ == '__main__':
    sys.exit(main())
