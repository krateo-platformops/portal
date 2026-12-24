#!/usr/bin/env python3
"""The alert's own page (/alerts/<ns>/<name>) links to the composition the alert is about, as the incident page does.

THE RULE (portal.compositionLinkDefs, one helper copied from incidents-page into alerts-page: test-copied-helpers keeps the two equal):
the five krateo.io/composition-{namespace,name,kind,group,resource} labels are all there or the alert has no link; a link goes only to a
composition in the alert's own namespace; the route names the kind and the group/version the API's discovery document served. On top of
it, for the alert page: the link is drawn only when the CALLER may GET that composition (an `access` stage, fails closed: only an explicit
yes), so nobody is sent to a page that refuses them.

Runs the chart's own jq over: the labels present, partly present, absent, another namespace's, a caller without access, an access review
that was not answered, and discovery not served. Also: an alert without the labels makes NO call (the two stages' iterators are empty),
the actions row draws the link only with a route, and the list's click still opens the alert's page. Controls: each check is run against a
mutant of the chart and must fail there. JQ=<gojq> runs the same on the engine snowplow uses.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import copy
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CHART = os.path.join(os.path.dirname(HERE), 'helm', 'alerts-page')
JQ = os.environ.get('JQ', 'jq')
TENANT = 'team-a'
LABELS = {'krateo.io/composition-namespace': TENANT, 'krateo.io/composition-name': 'web-app', 'krateo.io/composition-kind': 'WebApp',
          'krateo.io/composition-group': 'composition.krateo.io', 'krateo.io/composition-resource': 'webapps'}
def group(pref, *versions):
    return {'kind': 'APIGroup', 'name': 'composition.krateo.io', 'preferredVersion': {'groupVersion': 'composition.krateo.io/' + pref, 'version': pref},
            'versions': [{'groupVersion': 'composition.krateo.io/' + v, 'version': v} for v in versions]}


def served(version, *plurals):
    # /apis/<group>/<version>: the resources THAT version serves (each chart brings its own version into the same group)
    return {'kind': 'APIResourceList', 'groupVersion': 'composition.krateo.io/' + version, 'resources': [{'name': n, 'kind': n} for n in plurals]}


DISCOVERY = group('v1-2-3', 'v1-2-3')
VERSIONS = [served('v1-2-3', 'webapps')]
ROUTE = '/compositions/team-a/web-app?apiVersion=composition.krateo.io%2Fv1-2-3&kind=WebApp'
YES = [{'allowed': True, 'evaluated': True}]
NO = [{'allowed': False, 'evaluated': True}]


def render():
    with tempfile.TemporaryDirectory() as tmp:
        copy_ = os.path.join(tmp, 'chart')
        subprocess.run(['cp', '-r', CHART, copy_], check=True)
        meta = os.path.join(copy_, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read().replace('version: CHART_VERSION', 'version: 0.0.0-test').replace('appVersion: CHART_VERSION', 'appVersion: 0.0.0-test')
        open(meta, 'w', encoding='utf-8').write(text)
        proc = subprocess.run(['helm', 'template', 'c', copy_, '--namespace', 'krateo-alerts-page', '--set', 'namespace=krateo-alerts'], capture_output=True, text=True)
        if proc.returncode != 0:
            raise SystemExit(proc.stderr.strip())
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


def get(docs, kind, name):
    return next(d for d in docs if d.get('kind') == kind and d['metadata']['name'] == name)


def jq(program, data):
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        proc = subprocess.run([JQ, '-c', '-f', path], input=json.dumps(data), capture_output=True, text=True)
        if proc.returncode != 0:
            raise AssertionError(f'jq failed: {proc.stderr.strip()[:300]}')
        return json.loads(proc.stdout)
    finally:
        os.unlink(path)


def expr(t):
    t = ' '.join(t.split())
    assert t.startswith('${') and t.endswith('}'), t
    return t[2:-1]


def tmpl(docs, kind, name, path, data):
    for t in get(docs, kind, name)['spec'].get('widgetDataTemplate') or []:
        if t['forPath'] == path:
            return jq(expr(t['expression']), data)
    raise AssertionError(f'{kind}/{name} has no template for {path}')


def alert(labels, ns=TENANT, about=None):
    ann = {} if about is None else {'observability.krateo.io/about-composition': about}
    return {'metadata': {'name': 'probe-failing', 'namespace': ns, 'labels': dict(labels), 'annotations': ann}, 'spec': {'displayName': 'Probe failing'}, 'status': {'state': 'ALERT'}}


def page(a, access, discovery=DISCOVERY, versions=VERSIONS):
    d = {'name': 'probe-failing', 'namespace': TENANT, 'alert': a, 'incidents': {'items': []}}
    if access is not None:
        d['compaccess'] = access
    if discovery is not None:
        d['compgroup'] = discovery
        d['compversions'] = versions
    return d


def checks(docs):
    f = []

    def check(label, got, want):
        if got != want:
            f.append(f'{label}: {got!r} != {want!r}')

    ra = get(docs, 'RESTAction', 'alert-detail')
    flt = ra['spec']['filter']
    part = {k: v for k, v in LABELS.items() if k != 'krateo.io/composition-resource'}
    cases = (
        ('labels present, caller may read', page(alert(LABELS), YES), ROUTE),
        ('the preferred version does not serve the kind: the last that does', page(alert(LABELS), YES, group('v0-1-1', 'v0-1-0', 'v0-1-1', 'v0-1-2'),
                                                                                    [served('v0-1-0', 'webapps'), served('v0-1-1', 'selfservicekrateos'), served('v0-1-2', 'webapps')]), ROUTE.replace('v1-2-3', 'v0-1-2')),
        ('the preferred version serves it among others: the preferred one', page(alert(LABELS), YES, group('v0-1-1', 'v0-1-0', 'v0-1-1', 'v0-1-2'),
                                                                                  [served('v0-1-0', 'webapps'), served('v0-1-1', 'webapps'), served('v0-1-2', 'webapps')]), ROUTE.replace('v1-2-3', 'v0-1-1')),
        ('no version serves it: none is named', page(alert(LABELS), YES, group('v0-1-1', 'v0-1-0', 'v0-1-1'), [served('v0-1-0', 'others'), served('v0-1-1', 'others')]), '/compositions/team-a/web-app'),
        ('a version document that was not served is skipped', page(alert(LABELS), YES, group('v0-1-1', 'v0-1-0', 'v0-1-1'), ['ERROR:not found', served('v0-1-1', 'webapps')]), ROUTE.replace('v1-2-3', 'v0-1-1')),
        ('discovery not served: no version to name', page(alert(LABELS), YES, discovery=None), '/compositions/team-a/web-app'),
        ('labels partly present (four of five)', page(alert(part), YES), ''),
        ('labels absent', page(alert({}), YES), ''),
        ('about-composition "false": no link although all five labels are there', page(alert(LABELS, about='false'), YES), ''),
        ('about-composition "true": the link', page(alert(LABELS, about='true'), YES), ROUTE),
        ('about-composition empty: the link', page(alert(LABELS, about=''), YES), ROUTE),
        ('about-composition "False" (not exactly false): the link', page(alert(LABELS, about='False'), YES), ROUTE),
        ('the composition is in another namespace', page(alert(dict(LABELS, **{'krateo.io/composition-namespace': 'team-b'})), YES), ''),
        ('caller without access', page(alert(LABELS), NO), ''),
        ('access review not answered (fails closed)', page(alert(LABELS), None), ''),
        ('access review failed (a list of nothing)', page(alert(LABELS), []), ''),
    )
    for label, data, want in cases:
        out = jq(flt, data)
        check(f'[{label}] compRoute', out['compRoute'], want)
        want_label = 'WebApp web-app' if want else ''
        check(f'[{label}] compLabel', out['compLabel'], want_label)
        check(f'[{label}] compParams', out['compParams'], {'kind': 'WebApp', 'name': 'web-app'} if want else {'kind': '', 'name': ''})
        items = [i['resourceRefId'] for i in tmpl(docs, 'Flex', 'alert-detail-actions', 'items', out)]
        check(f'[{label}] actions row draws the link', 'alert-detail-composition-link' in items, bool(want))
        check(f'[{label}] actions row keeps its other controls', [i for i in items if i != 'alert-detail-composition-link'],
              ['alert-detail-investigate', 'alert-detail-edit', 'alert-detail-more'])
        if want:
            path = tmpl(docs, 'Button', 'alert-detail-composition-link', 'actions', out)['navigate'][0]['path']
            check(f'[{label}] the button opens that route', path, want)
            check(f'[{label}] its text', tmpl(docs, 'Button', 'alert-detail-composition-link', 'label', out), 'WebApp web-app')

    # No labels, no call: both stages' iterators are empty for an alert without them (and without a same-namespace composition).
    for stage in ('compgroup', 'compaccess'):
        it = expr(next(s for s in ra['spec']['api'] if s['name'] == stage)['dependsOn']['iterator'].join(['${', '}']))
        for label, a, n in (('absent', alert({}), 0), ('partly present', alert(part), 0), ('another namespace', alert(dict(LABELS, **{'krateo.io/composition-namespace': 'team-b'})), 0),
                            ('present', alert(LABELS), 1), ('about-composition false', alert(LABELS, about='false'), 0), ('about-composition true', alert(LABELS, about='true'), 1)):
            check(f'[{stage}, labels {label}] calls', len(jq(it, {'name': 'probe-failing', 'namespace': TENANT, 'alert': a})), n)
    cv = next(s for s in ra['spec']['api'] if s['name'] == 'compversions')
    it = expr(cv['dependsOn']['iterator'].join(['${', '}']))
    check('compversions reads each version the group lists', jq(it, {'compgroup': group('v0-1-1', 'v0-1-0', 'v0-1-1')}),
          [{'group': 'composition.krateo.io', 'version': 'v0-1-0'}, {'group': 'composition.krateo.io', 'version': 'v0-1-1'}])
    check('compversions makes no call when discovery gave nothing', (jq(it, {}), jq(it, {'compgroup': 'ERROR:not found'})), ([], []))
    check('compversions is gated on compgroup', cv['dependsOn']['name'], 'compgroup')
    check('compversions reads the version document', cv['path'], '${ "/apis/" + .group + "/" + .version }')
    acc = next(s for s in ra['spec']['api'] if s['name'] == 'compaccess')
    check('compaccess asks to GET the composition', acc['access']['verb'], 'get')
    it = expr(acc['dependsOn']['iterator'].join(['${', '}']))
    check('compaccess names the composition', jq(it, {'alert': alert(LABELS)}),
          [{'group': 'composition.krateo.io', 'resource': 'webapps', 'namespace': TENANT, 'name': 'web-app'}])

    # The list's click is unchanged: the alert's own page.
    check('the list row opens the alert page', get(docs, 'Table', 'obs-alerts')['spec']['widgetData'].get('rowNavigateTo'), '/alerts/{routeNs}/{routeName}')
    check('the list card opens the alert page', get(docs, 'Listy', 'alerts-cards')['spec']['widgetData']['itemTemplate'].get('navigateTo'), '/alerts/{routeNs}/{routeName}')
    # The text is a key already in frontend 1.8.231.
    check('the text is data, not a catalog key', 'labelKey' in get(docs, 'Button', 'alert-detail-composition-link')['spec']['widgetData'], False)
    return f


def mutate(docs, kind, name, fn):
    out = copy.deepcopy(docs)
    fn(get(out, kind, name)['spec'])
    return out


def ssub(old, new):
    def go(spec):
        assert old in spec['filter'], old
        spec['filter'] = spec['filter'].replace(old, new)
    return go


def isub(stage, old, new):
    def go(spec):
        s = next(x for x in spec['api'] if x['name'] == stage)
        assert old in s['dependsOn']['iterator'], old
        s['dependsOn']['iterator'] = s['dependsOn']['iterator'].replace(old, new)
    return go


def tsub(old, new):
    def go(spec):
        n = 0
        for t in spec['widgetDataTemplate']:
            if old in t['expression']:
                t['expression'] = t['expression'].replace(old, new)
                n += 1
        assert n, old
    return go


CONTROLS = (
    ('the access gate dropped', 'RESTAction', 'alert-detail', ssub('creator(.compaccess)', 'true'), 'without access|not answered|failed'),
    ('the access gate fails open', 'RESTAction', 'alert-detail', ssub('creator(.compaccess)', '(creator(.compaccess) or (.compaccess == null))'), 'not answered'),
    ('the namespace rule dropped', 'RESTAction', 'alert-detail', ssub('compLink($cla; $ns;', 'compLink($cla | if . == null then . else (.namespace = $ns) end; $ns;'), 'another namespace'),
    ('the label gate dropped from compgroup', 'RESTAction', 'alert-detail', isub('compgroup', 'all(["namespace", "name", "kind", "group", "resource"][]; ($l["krateo.io/composition-" + .] // "") != "") and ', ''), 'compgroup, labels partly'),
    ('the about-composition gate dropped from the link', 'RESTAction', 'alert-detail', ssub('if aboutNo(.alert) then null else compLabels(.alert) end', 'compLabels(.alert)'), 'about-composition "false"'),
    ('the about-composition gate dropped from compgroup', 'RESTAction', 'alert-detail', isub('compgroup', 'select(((((.alert | objects | .metadata.annotations) // {}) | .["observability.krateo.io/about-composition"]) // "") != "false") | ', ''), 'about-composition false'),
    ('the actions row ignores the route', 'Flex', 'alert-detail-actions', tsub('(.compRoute // "") != ""', 'true'), 'actions row draws'),
)


def main():
    docs = render()
    problems = checks(docs)
    for p in problems:
        print(f'FAIL {p}')
    bad = 0
    for label, kind, name, fn, marker in CONTROLS:
        got = checks(mutate(docs, kind, name, fn))
        hits = [g for g in got if re.search(marker, g)]
        if hits:
            print(f'ok   control "{label}": fails ({hits[0][:110]})')
        else:
            print(f'FAIL control "{label}": the checks did not fail on it ({got[:2] or "none"})')
            bad += 1
    if not problems:
        print('ok   alert composition link: labels present, partly present, absent, another namespace, no access, access unanswered')
    return len(problems) + bad


if __name__ == '__main__':
    sys.exit(main())
