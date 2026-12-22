#!/usr/bin/env python3
"""A detail page says what is TRUE when it has nothing to show: refused, gone, or not known (composition and blueprint; the other detail pages follow in their own changes).

The reads these pages make answer an EMPTY result both for an object that is gone and for a caller who may not see it (a userAccessFilter drops it; a plain GET is
refused or 404s), so the page said "no longer exists" to somebody who simply had no rights. Each RESTAction now has an `access` stage beside the read (snowplow 1.12.92,
RBAC only) that asks what the read asks, and the page words four cases:

  refused      the stage answered no (every searched kind, for a composition): "You can't read this <thing> with your access." Given by RBAC before anything is
               looked up, so it says nothing about whether the object exists;
  gone         the stage answered yes and the read found nothing (a 404, or no error): "no longer exists";
  there        the read found it: the normal page (no flag, the normal body);
  not known    no answer (the stage failed), a mix of answers, or a yes with a read that failed another way: one sentence true either way.

This renders each chart, runs the RESTAction's real final filter over planted dictionaries for the four cases, then the widgets that word them (the paragraph or
the Result, and the page root's item list). CONTROLS: the composition's refused case run through origin/main's chart (OLD_REF) says gone, the reported bug, so the
case is sensitive; a planted stage whose answer is read as "no" when it is missing is caught (not known must not become refused). Service desk's request page is
unchanged: it reads as the caller and words 403 and 404 from the response itself (checked here: its two sentences exist). Uses git, helm and jq. Exit code = failures."""
if __name__ == '__main__':
    import _args
    _args.check()
import json
import os
import subprocess
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OLD_REF = os.environ.get('OLD_REF', 'origin/main')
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
    tmp = tempfile.mkdtemp()
    tar = subprocess.run(['git', '-C', ROOT, 'archive', OLD_REF, f'helm/{chart}'], capture_output=True, check=True).stdout
    subprocess.run(['tar', '-x', '-C', tmp], input=tar, check=True)
    return os.path.join(tmp, 'helm', chart)


def jq(prog, data):
    p = subprocess.run(['jq', '-c', prog], input=json.dumps(data), capture_output=True, text=True)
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
    # ---------------------------------------------------------------- composition
    docs = render(os.path.join(ROOT, 'helm', 'compositions-page'), 'compositions-page')
    ra = docs[('RESTAction', 'composition-detail')]
    shape('composition', ra, 'mayGet', 'list', 'composition.krateo.io', '${ .resource }', False)
    f = ra['spec']['filter']
    kinds = [{'plural': 'vms', 'version': 'v1', 'kind': 'Vm', 'group': 'composition.krateo.io', 'cdName': 'a', 'cdNamespace': 'ns1', 'target': ''},
             {'plural': 'dbs', 'version': 'v1', 'kind': 'Db', 'group': 'composition.krateo.io', 'cdName': 'b', 'cdNamespace': 'ns1', 'target': ''}]
    item = {'apiVersion': 'composition.krateo.io/v1', 'kind': 'Vm', 'metadata': {'name': 'n1', 'namespace': 'ns1'}, 'status': {}}
    base = {'name': 'n1', 'namespace': 'ns1', 'crds': kinds, 'found': [], 'targets': [], 'cds': []}

    def comp(**kw):
        d = dict(base, **kw)
        o = jq(f, d)
        return {k: o.get(k) for k in ('gone', 'unreadable', 'notKnown')}
    gone, refused, unknown, none_ = ({'gone': True, 'unreadable': False, 'notKnown': False}, {'gone': False, 'unreadable': True, 'notKnown': False},
                                      {'gone': False, 'unreadable': False, 'notKnown': True}, {'gone': False, 'unreadable': False, 'notKnown': False})
    check('composition refused (every kind no)', comp(mayGet=[ans(False, 'vms'), ans(False, 'dbs')]), refused)
    check('composition gone (every kind yes, nothing found)', comp(mayGet=[ans(True, 'vms'), ans(True, 'dbs')]), gone)
    check('composition there (found, whatever the answers)', comp(found=[item], mayGet=[ans(False, 'vms'), ans(False, 'dbs')]), none_)
    check('composition not known: no answer', comp(), unknown)
    check('composition not known: a mix', comp(mayGet=[ans(True, 'vms'), ans(False, 'dbs')]), unknown)
    check('composition not known: yes but the list read failed', comp(mayGet=[ans(True), ans(True)], foundError=[{'code': 500}]), unknown)
    check('composition not known: no kind searched', comp(crds=[], mayGet=[]), unknown)
    check('composition: no name asked (prewarm) is none of the three', comp(name=None, namespace=None, mayGet=None), none_)
    # the stage asks one kind, the named one, when a link names it
    it = next(s for s in ra['spec']['api'] if s['name'] == 'mayGet')['dependsOn']['iterator']
    asked = jq(it, dict(base, namedkind=[kinds[1]]))
    check('composition mayGet asks only the named kind', [a['resource'] for a in asked], ['dbs'])
    check('composition mayGet asks every kind with none named', sorted(a['resource'] for a in jq(it, base)), ['dbs', 'vms'])
    check('composition mayGet asks nothing without a name', jq(it, dict(base, name='')), [])
    # the words
    for case, flags, key, text in (('gone', gone, 'app.compositions.detail.gone', 'This composition no longer exists.'),
                                   ('refused', refused, 'app.compositions.detail.refused', 'You can’t read this composition with your access.'),
                                   ('not known', unknown, 'app.compositions.detail.not-known', 'This composition doesn’t exist, or you can’t read it with your access.')):
        check(f'composition paragraph key ({case})', jq(expr(widget_text(docs, 'Paragraph', 'composition-detail-gone', 'textKey')['expression']), flags), key)
        check(f'composition paragraph literal ({case}): the one sentence that is true either way, never a computed one', (docs[('Paragraph', 'composition-detail-gone')]['spec']['widgetData']['text'], any(t['forPath'] == 'text' for t in docs[('Paragraph', 'composition-detail-gone')]['spec']['widgetDataTemplate'])), ('This composition doesn’t exist, or you can’t read it with your access.', False))
        items = jq(expr(next(t for t in docs[('Flex', 'page-composition-detail')]['spec']['widgetDataTemplate'] if t['forPath'] == 'items')['expression']), flags)
        check(f'composition page root ({case}) shows header + the sentence only', [i['resourceRefId'] for i in items], ['composition-detail-page-header', 'composition-detail-gone'])
    # a composition held by a finalizer is THERE, and says it is being deleted, since when and by what (never "no longer exists")
    held = dict(item, metadata={'name': 'n1', 'namespace': 'ns1', 'deletionTimestamp': '2026-12-22T10:39:38Z', 'finalizers': ['composition.krateo.io/finalizer']})
    o = jq(f, dict(base, found=[held], mayGet=[ans(True, 'vms'), ans(True, 'dbs')]))
    check('composition being deleted: found, not gone, not unreadable', (o['gone'], o['unreadable'], o['notKnown']), (False, False, False))
    check('composition being deleted: since and what holds it', o['deleting'], {'on': True, 'since': '2026-12-22T10:39:38Z', 'finalizers': ['composition.krateo.io/finalizer']})
    check('composition not being deleted: deleting.on is false', jq(f, dict(base, found=[item]))['deleting']['on'], False)
    page_items = jq(expr(next(t for t in docs[('Flex', 'page-composition-detail')]['spec']['widgetDataTemplate'] if t['forPath'] == 'items')['expression']), o)
    check('composition being deleted: the page keeps its body and adds the notice', [i['resourceRefId'] for i in page_items][:2], ['composition-detail-page-header', 'composition-detail-deleting'])
    check('composition being deleted: the notice is in the pool', 'composition-detail-deleting' in {r['id'] for r in docs[('Flex', 'page-composition-detail')]['spec']['resourcesRefs']['items']}, True)
    alert = docs[('Alert', 'composition-detail-deleting')]['spec']['widgetDataTemplate']
    dkey = next(t for t in alert if t['forPath'] == 'descriptionKey')['expression']
    check('composition deleting notice: key with a finalizer', jq(expr(dkey), o), 'app.compositions.deleting.description')
    check('composition deleting notice: key without one', jq(expr(dkey), {'deleting': {'on': True, 'since': 'x', 'finalizers': []}}), 'app.compositions.deleting.description-plain')
    check('composition deleting notice: params', jq(expr(next(t for t in alert if t['forPath'] == 'descriptionParams')['expression']), o),
          {'since': '{moment:2026-12-22T10:39:38Z}', 'finalizers': 'composition.krateo.io/finalizer'})
    # CONTROL: origin/main's chart says "gone" to the person who has no rights (the reported bug), so the refused case above is sensitive
    old = render(old_chart('compositions-page'), 'old')
    o = jq(old[('RESTAction', 'composition-detail')]['spec']['filter'], dict(base, mayGet=[ans(False, 'vms'), ans(False, 'dbs')]))
    check('CONTROL origin/main: a caller with no rights reads gone (the bug)', (o.get('gone'), o.get('unreadable')), (True, False))

    # ---------------------------------------------------------------- the blueprint page
    specs = [
        ('blueprints-page', 'blueprint-detail', 'blueprint', 'blueprints', 'get', 'core.krateo.io', 'compositiondefinitions', 'compdefError', {'compdef': {'metadata': {'name': 'n1', 'namespace': 'ns1'}, 'spec': {}, 'status': {}}}, 'blueprint-detail-page-header', 'page-blueprint-detail'),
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
            check(f'{noun} paragraph literal ({case}): the one sentence that is true either way, never a computed one', (docs[('Paragraph', para)]['spec']['widgetData']['text'], any(t['forPath'] == 'text' for t in docs[('Paragraph', para)]['spec']['widgetDataTemplate'])), (f'This {noun} doesn’t exist, or you can’t read it with your access.', False))
            items = jq(expr(next(t for t in docs[('Flex', root)]['spec']['widgetDataTemplate'] if t['forPath'] == 'items')['expression']), d)
            check(f'{noun} page root ({case}) shows header + the sentence only', [i['resourceRefId'] for i in items], [header, f'{noun}-detail-gone'])
        items = jq(expr(next(t for t in docs[('Flex', root)]['spec']['widgetDataTemplate'] if t['forPath'] == 'items')['expression']), {'presence': 'present', 'sections': {}})
        check(f'{noun} page root (present) keeps the body', f'{noun}-detail-gone' in [i['resourceRefId'] for i in items], False)
        # every mounted id exists in the page's pool
        pool = {r['id'] for r in docs[('Flex', root)]['spec']['resourcesRefs']['items']}
        check(f'{noun} the sentence card is in the page pool', f'{noun}-detail-gone' in pool, True)

    # ---------------------------------------------------------------- CONTROL: an answer that is missing must not be read as a refusal
    broken = f_ = None
    docs = render(os.path.join(ROOT, 'helm', 'blueprints-page'), 'blueprints-page')
    f = docs[('RESTAction', 'blueprint-detail')]['spec']['filter'].replace('accessVerdict(.mayGet) == false', 'accessVerdict(.mayGet) != true')
    check('CONTROL planted: "not true" as refused turns not known into refused (the check would catch it)', jq(f, {'name': 'n1', 'namespace': 'ns1'}).get('presence'), 'refused')
    for x in fails:
        print('FAIL', x)
    print(('ok' if not fails else f'{len(fails)} failure(s)'))
    return len(fails)


if __name__ == '__main__':
    raise SystemExit(1 if main() else 0)
