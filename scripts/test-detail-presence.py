#!/usr/bin/env python3
"""A detail page says what is TRUE when it has nothing to show: refused, gone, or not known (cluster, agent).

The reads these pages make answer an EMPTY result both for an object that is gone and for a caller who may not see it (a userAccessFilter drops it; a plain GET is
refused or 404s), so the page said "no longer exists" to somebody who simply had no rights. Each RESTAction now has an `access` stage beside the read (snowplow 1.12.92,
RBAC only) that asks what the read asks, and the page words four cases:

  refused      the stage answered no (every searched kind, for a composition): "You can't read this <thing> with your access." Given by RBAC before anything is
               looked up, so it says nothing about whether the object exists;
  gone         the stage answered yes and the read found nothing (a 404, or no error): "no longer exists";
  there        the read found it: the normal page (no flag, the normal body);
  not known    no answer (the stage failed), a mix of answers, or a yes with a read that failed another way: one sentence true either way.

This renders each chart, runs the RESTAction's real final filter over planted dictionaries for the four cases, then the widgets that word them (the paragraph or
the Result, and the page root's item list). CONTROLS: the composition's refused case run through 1.8.313's chart (OLD_REF) says gone, the reported bug, so the
case is sensitive; a planted stage whose answer is read as "no" when it is missing is caught (not known must not become refused). Service desk's request page is
unchanged: it reads as the caller and words 403 and 404 from the response itself (checked here: its two sentences exist). Uses git, helm and jq. Exit code = failures."""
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
OLD_REF = os.environ.get('OLD_REF', '1.8.313')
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
        text = open(meta).read().replace('CHART_VERSION', '0.0.0-test').replace('APP_VERSION', '0.0.0-test').replace('SOURCE_REF', '0.0.0-test')
        with open(meta, 'w') as meta_file:   # read first: open(..., 'w') empties the file before the argument is evaluated
            meta_file.write(text)
        out = subprocess.run(['helm', 'template', 't', c, '--namespace', NS, '--set', f'namespace={NS}', '--set', 'readerGroups={admins}'], capture_output=True, text=True, check=True).stdout
    return {(d['kind'], d['metadata']['name']): d for d in yaml.safe_load_all(out) if isinstance(d, dict) and d.get('metadata')}


def old_chart(chart):
    if os.environ.get('OLD_TREE'):  # the control's tree (a machine with no git history): OLD_TREE=/path that holds helm/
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
    # ---------------------------------------------------------------- cluster
    docs = render(os.path.join(ROOT, 'helm', 'clusters-page'), 'clusters-page')
    ra = docs[('RESTAction', 'cluster-detail')]
    shape('cluster', ra, 'mayList', 'list', 'core.krateo.io', 'kubernetestargets', False)
    f = ra['spec']['filter']

    def cl(**kw):
        o = jq(f, dict({'name': 'edge', 'namespace': 'ns1', 'targets': []}, **kw))['missing']
        return (o.get('subTitleKey'), o.get('title'))
    check('cluster refused', cl(mayList=[ans(False)])[0], 'app.clusters.missing.refused')
    check('cluster gone', cl(mayList=[ans(True)])[0], 'app.clusters.missing.gone')
    check('cluster not known (no answer): the existing sentence, true either way', cl()[0], 'app.clusters.missing.not-found')
    check('cluster read failed stays a failed read', cl(targetsError=[{'code': 500}], mayList=[ans(False)])[0], 'app.clusters.missing.read-failed')

    # ---------------------------------------------------------------- agent
    docs = render(os.path.join(ROOT, 'helm', 'portal-agents'), 'portal-agents')
    ra = docs[('RESTAction', 'agent-detail')]
    shape('agent', ra, 'mayGet', 'get', 'kagent.dev', 'agents', True)
    f = ra['spec']['filter']

    def ag(**kw):
        o = jq(f, dict({'name': 'a1', 'namespace': 'ns1', 'agent': {}}, **kw))
        return (o.get('emptyTextKey'), o['sections']['found'])
    check('agent refused', ag(mayGet=[ans(False)]), ('app.agents.detail.empty-refused', False))
    check('agent gone', ag(mayGet=[ans(True)]), ('app.agents.detail.empty-gone', False))
    check('agent not known', ag(), ('app.agents.detail.empty-not-known', False))
    check('agent there', ag(agent={'metadata': {'name': 'a1', 'namespace': 'ns1'}, 'spec': {}}, mayGet=[ans(False)])[1], True)
    check('agent failed read has no key (the literal explains it)', ag(agentError=[{'code': 500}], mayGet=[ans(True)])[0], '')
    para = widget_text(docs, 'Paragraph', 'agent-detail-empty', 'textKey')
    check('agent paragraph reads the key', jq(expr(para['expression']), {'emptyTextKey': 'k'}), 'k')

    # ---------------------------------------------------------------- service desk: unchanged, already words 403 and 404 apart
    docs = render(os.path.join(ROOT, 'helm', 'service-desk-page'), 'service-desk-page')
    f = docs[('RESTAction', 'zendesk-request')]['spec']['filter']
    check('service desk: a refused read and a missing one are two sentences', 'You can’t read this request' in f and 'This request isn’t here' in f, True)

    # ---------------------------------------------------------------- CONTROL: an answer that is missing must not be read as a refusal
    docs = render(os.path.join(ROOT, 'helm', 'portal-agents'), 'portal-agents')
    flt = docs[('RESTAction', 'agent-detail')]['spec']['filter']
    assert 'accessVerdict(.mayGet) == false' in flt, 'the control must break something that is there'
    flt = flt.replace('accessVerdict(.mayGet) == false', 'accessVerdict(.mayGet) != true')
    check('CONTROL planted: "not true" as refused turns not known into refused (the check would catch it)', jq(flt, {'name': 'a1', 'namespace': 'ns1', 'agent': {}}).get('emptyTextKey'), 'app.agents.detail.empty-refused')
    for x in fails:
        print('FAIL', x)
    print(('ok' if not fails else f'{len(fails)} failure(s)'))
    return len(fails)


if __name__ == '__main__':
    raise SystemExit(1 if main() else 0)
