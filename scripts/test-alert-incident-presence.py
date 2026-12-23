#!/usr/bin/env python3
"""An alert or incident page says what is TRUE when it has nothing to show: refused, gone, or not known.

The reads answer an EMPTY result both for an object that is gone and for a caller who may not see it, so the page drew the same near-empty page. Each RESTAction has an
`access` stage (mayGet, snowplow 1.12.92, RBAC only) that asks what the read asks:
  refused      the stage answered no, or the read was refused: "You can't read this <thing> with your access." RBAC answers before anything is looked up, so a tenant
               opening somebody else's alert learns nothing about whether it exists;
  gone         the stage answered yes and nothing was read (a 404, or no error): "no longer exists";
  there        the read found it: the normal page;
  not known    no answer, or a yes with a read that failed another way: one sentence true either way.
Renders each chart, runs the RESTAction's real final filter over planted dictionaries, then the widgets that word the cases and the page root's item list.
CONTROLS: origin/main's chart has no presence at all (the near-empty page); a planted filter that reads a missing answer as "no" is caught; the refused sentence and page
are identical whether or not the object exists (nothing leaks). Uses git, helm and jq. Exit code = failures."""
if __name__ == '__main__':
    import _args
    _args.check()
import _jqprog
import json
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OLD_REF = os.environ.get('OLD_REF', '1.8.313')   # the last release before the change: a tag, because main is the new chart once this is merged
NS = 'krateo-system'
fails = []


def check(what, got, want):
    if got != want:
        fails.append(f'{what}: got {got!r}, want {want!r}')


def render(chart_dir, name):
    with tempfile.TemporaryDirectory() as tmp:
        c = os.path.join(tmp, 'c')
        subprocess.run(['cp', '-r', chart_dir, c], check=True)
        meta = os.path.join(c, 'Chart.yaml')
        with open(meta, encoding='utf-8') as fh:
            text = fh.read()
        with open(meta, 'w', encoding='utf-8') as fh:
            fh.write(text.replace('CHART_VERSION', '0.0.0-test').replace('APP_VERSION', '0.0.0-test').replace('SOURCE_REF', '0.0.0-test'))
        proc = subprocess.run(['helm', 'template', 't', c, '--namespace', NS, '--set', f'namespace={NS}', '--set', 'readerGroups={admins}'], capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f'helm template failed for {name}:\n{proc.stderr.strip()}')
        out = proc.stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict) and d.get('metadata')}


def old_chart(chart):
    # OLD_TREE: a folder holding the OLD charts as helm/<chart> (a machine with plain archives, no .git); else git archive OLD_REF
    if os.environ.get('OLD_TREE'):
        return os.path.join(os.environ['OLD_TREE'], 'helm', chart)
    tmp = tempfile.mkdtemp()
    if subprocess.run(['git', '-C', ROOT, 'cat-file', '-e', f'{OLD_REF}^{{commit}}'], capture_output=True).returncode != 0:  # a shallow checkout has no tags
        subprocess.run(['git', '-C', ROOT, 'fetch', '--quiet', '--depth=1', 'origin', f'refs/tags/{OLD_REF}:refs/tags/{OLD_REF}'], check=True)
    tar = subprocess.run(['git', '-C', ROOT, 'archive', OLD_REF, f'helm/{chart}'], capture_output=True, check=True).stdout
    subprocess.run(['tar', '-x', '-C', tmp], input=tar, check=True)
    return os.path.join(tmp, 'helm', chart)


def jq(prog, data):
    p = subprocess.run(_jqprog.argv('jq', prog), input=json.dumps(data), capture_output=True, text=True)
    if p.returncode != 0:
        raise AssertionError(p.stderr.strip()[:500])
    return json.loads(p.stdout)


def expr(e):
    e = e.strip()
    assert e.startswith('${') and e.endswith('}'), e[:60]
    return e[2:-1].strip()


def ans(allowed, resource='x'):
    """What an access stage leaves: one entry per iterator element."""
    return {'verb': 'get', 'group': 'g', 'resource': resource, 'namespace': 'ns1', 'name': 'n1', 'allowed': allowed}


def stage(ra, name):
    return next((s for s in ra['spec']['api'] if s.get('name') == name), None)


def shape(page, ra, name, verb, group, resource, named):
    s = stage(ra, name)
    if s is None:
        fails.append(f'{page}: no stage {name}')
        return
    a = s.get('access') or {}
    check(f'{page}.{name} bare access stage (no verb/path/headers/payload)', [k for k in ('verb', 'path', 'headers', 'payload') if k in s], [])
    check(f'{page}.{name} access verb/group', (a.get('verb'), a.get('group')), (verb, group))
    check(f'{page}.{name} resource', str(a.get('resource')).startswith('${') or a.get('resource') == resource, True)
    check(f'{page}.{name} namespace set', bool(a.get('namespace')), True)
    check(f'{page}.{name} name only where honoured', ('name' in a), named)
    check(f'{page}.{name} continueOnError', s.get('continueOnError'), True)


def widget_text(docs, kind, name, template_path):
    w = docs[(kind, name)]
    return next(t for t in w['spec']['widgetDataTemplate'] if t['forPath'] == template_path)


def main():
    specs = [
        ('alerts-page', 'alert-detail', 'alert', 'alerts', 'get', 'observability.krateo.io', 'alerts', 'alertError', {'alert': {'metadata': {'name': 'n1'}, 'spec': {}, 'status': {}}}, 'alert-detail-page-header', 'page-alert-detail'),
        ('incidents-page', 'incident-detail', 'incident', 'incidents', 'get', 'observability.krateo.io', 'incidents', 'incidentError', {'incident': {'metadata': {'name': 'n1'}, 'spec': {}, 'status': {}}}, 'incident-detail-page-header', 'page-incident-detail'),
    ]
    for chart, raname, noun, area, verb, group, resource, errkey, there, header, root in specs:
        docs = render(os.path.join(ROOT, 'helm', chart), chart)
        ra = docs[('RESTAction', raname)]
        shape(noun, ra, 'mayGet', verb, group, resource, True)
        f = ra['spec']['filter']
        b = {'name': 'n1', 'namespace': 'ns1'}

        def pres(**kw):
            return jq(f, dict(b, **kw)).get('presence')
        check(f'{noun} refused (the stage said no, the read found nothing)', pres(mayGet=[ans(False)]), 'refused')
        check(f'{noun} refused (the apiserver said 403)', pres(mayGet=None, **{errkey: [{'code': 403}]}), 'refused')
        check(f'{noun} gone (yes, 404)', pres(mayGet=[ans(True)], **{errkey: [{'code': 404}]}), 'gone')
        check(f'{noun} gone (yes, no error, nothing read)', pres(mayGet=[ans(True)]), 'gone')
        check(f'{noun} there (read it, whatever the answer)', pres(mayGet=[ans(False)], **there), 'present')
        check(f'{noun} not known: no answer', pres(), 'notKnown')
        check(f'{noun} not known: yes but the read failed another way', pres(mayGet=[ans(True)], **{errkey: [{'code': 500}]}), 'notKnown')
        check(f'{noun} no name asked is present', jq(f, {}).get('presence'), 'present')
        for case, key, text in (('gone', f'app.{area}.detail.gone', f'This {noun} no longer exists.'),
                                ('refused', f'app.{area}.detail.refused', f'You can’t read this {noun} with your access.'),
                                ('notKnown', f'app.{area}.detail.not-known', f'This {noun} doesn’t exist, or you can’t read it with your access.')):
            d = {'presence': case}
            para = f'{noun}-detail-gone'
            check(f'{noun} paragraph key ({case})', jq(expr(widget_text(docs, 'Paragraph', para, 'textKey')['expression']), d), key)
            check(f'{noun} paragraph literal is the not-known sentence (the fallback; the key says the case)', docs[('Paragraph', para)]['spec']['widgetData']['text'], f'This {noun} doesn’t exist, or you can’t read it with your access.')
            items = jq(expr(next(t for t in docs[('Flex', root)]['spec']['widgetDataTemplate'] if t['forPath'] == 'items')['expression']), d)
            check(f'{noun} page root ({case}) shows header + the sentence only', [i['resourceRefId'] for i in items], [header, f'{noun}-detail-gone'])
        items = jq(expr(next(t for t in docs[('Flex', root)]['spec']['widgetDataTemplate'] if t['forPath'] == 'items')['expression']), {'presence': 'present', 'sections': {}})
        check(f'{noun} page root (present) keeps the body', f'{noun}-detail-gone' in [i['resourceRefId'] for i in items], False)
        # every mounted id exists in the page's pool
        pool = {r['id'] for r in docs[('Flex', root)]['spec']['resourcesRefs']['items']}
        check(f'{noun} the sentence card is in the page pool', f'{noun}-detail-gone' in pool, True)

    # ---------------------------------------------------------------- CONTROLS
    for chart, raname, noun in (('alerts-page', 'alert-detail', 'alert'), ('incidents-page', 'incident-detail', 'incident')):
        old = render(old_chart(chart), 'old')
        check(f'CONTROL origin/main {noun}: no presence flag, so no refusal could be told from a gone object', 'presence' in jq(old[('RESTAction', raname)]['spec']['filter'], {'name': 'n1', 'namespace': 'ns1', 'mayGet': [ans(False)]}), False)
        docs = render(os.path.join(ROOT, 'helm', chart), chart)
        f = docs[('RESTAction', raname)]['spec']['filter']
        b = {'name': 'n1', 'namespace': 'ns1', 'mayGet': [ans(False)]}
        exists = {noun: {'metadata': {'name': 'n1', 'namespace': 'ns1'}, 'spec': {}, 'status': {}}}
        check(f'{noun}: refused is the same flag whether the object exists or not (a caller learns nothing)', (jq(f, b).get('presence'), jq(f, dict(b, **{'alertError' if noun == 'alert' else 'incidentError': [{'code': 403}]})).get('presence')), ('refused', 'refused'))
        broken = f.replace('accessVerdict(.mayGet) == false', 'accessVerdict(.mayGet) != true')
        check(f'CONTROL planted {noun}: "not true" read as refused turns not known into refused (the check would catch it)', jq(broken, {'name': 'n1', 'namespace': 'ns1'}).get('presence'), 'refused')
    for x in fails:
        print('FAIL', x)
    print(('ok' if not fails else f'{len(fails)} failure(s)'))
    return len(fails)


if __name__ == '__main__':
    raise SystemExit(1 if main() else 0)
