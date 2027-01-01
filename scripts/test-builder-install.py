#!/usr/bin/env python3
"""
test-builder-install — the Install step of the builder publish chain, evaluated end to end.

WHAT IT GUARDS. A chart published from the Portal or Blueprint builder becomes installable when a
person opens its row on /portal-builder or /blueprint-builder and submits the install form at
/marketplace/<chart>/install. That path is four RESTActions and three widgets of jq, and every
defect found in it so far was a jq branch nobody had evaluated:
  - a builder claim that shared a helm-index name re-pointed that index chart's official
    marketplace card at the claim's chart;
  - a publish with no registration file was offered Install, and the form then opened on a
    helm-index chart of the same name;
  - rows sent people to the form while nothing on the form linked back to the change request
    they were told to check;
  - a page set was told to "Register" when its merge had released nothing;
  - the same merged PR wore a different colour on each list;
  - the row said "Register" and the page it opened said "Install";
  - the install header read a lone "v" for every chart outside the helm index.
Each is pinned below by what the person would see, on synthetic fixtures shaped like the
The demo cluster objects they were found on.

The same builder pages also list drafts: "Your drafts" (the caller's draft records, owned by the
server-injected username sanitized exactly as the frontend kernel's draftOwner) and "Unowned
drafts" (page previews from before drafts had owners). Those RESTActions are pinned here too — who
sees which rows, and that the prewarm resolves them to nothing rather than to a jq error.

HOW. Renders helm/portal with helm (in a tempdir, with the CHART_VERSION placeholder stamped, as
lint-keyextras.py does), then models snowplow's RESTAction resolution closely enough to run the
chart's own jq: each api step's response is placed under the step's name, the step's own `filter`
runs over {<step>: response} and replaces it, a failed continueOnError step leaves only its
errorKey, the route's extras are merged in, and the top-level filter runs over the result. A
widget's `${ … }` expression is then evaluated over that output, as the frontend receives it.

Uses the `jq` binary (preinstalled on GitHub's ubuntu runners). snowplow runs gojq; JQ=gojq runs
the same checks on it.

With --crds DIR (a frontend-crds chart, as `helm pull --untar` leaves it), every Form the checks
resolve is also validated, as resolved, against its CRD, closed the way the apiserver's strict field
validation closes it: snowplow refuses a resolved widget its CRD does not admit (HTTP 400), and portal
1.8.45 shipped exactly that — an object where the Form CRD wants a string — for every install.

Usage: test-builder-install.py [chart-dir] [--crds DIR]   (default helm/portal). Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',), positionals=1)
import copy
import glob
import json
import re
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

NS = 'krateo-system'
JQ = os.environ.get('JQ', 'jq')
ABSENT = object()


# ---------------------------------------------------------------------------------------------
# Rendering and evaluation
# ---------------------------------------------------------------------------------------------

def render(chart_dir, sets=(), extra=()):
    with tempfile.TemporaryDirectory() as tmp:
        staged = os.path.join(tmp, 'chart')
        shutil.copytree(chart_dir, staged)
        meta = os.path.join(staged, 'Chart.yaml')
        text = open(meta, encoding='utf-8').read()
        open(meta, 'w', encoding='utf-8').write(
            text.replace('CHART_VERSION', '0.0.0-dev').replace('APP_VERSION', '0.0.0-dev'))
        proc = subprocess.run(['helm', 'template', 'portal', staged, '--namespace', NS] + [a for s in sets for a in ('--set', s)] + list(extra),
                              capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise SystemExit(f'helm template failed:\n{proc.stderr.strip()}')
        return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


# The portal's pages no longer all live in helm/portal: /incidents, /alerts and /marketplace are
# their own charts in their own namespaces (#261). A test that renders only helm/portal therefore
# cannot find their RESTActions, so render the page charts beside it and work on the union — which
# is what a running cluster has. Rendered with their real default namespaces, not flattened back
# onto krateo-system, so a test that silently assumed one namespace fails here rather than in
# production.
# DISCOVERED: every page chart beside the portal, so a new one is covered the day it lands.
PAGE_CHARTS = tuple(sorted(
    os.path.basename(os.path.dirname(p))
    for p in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm',
                                    '*', 'Chart.yaml'))
    if os.path.basename(os.path.dirname(p)) not in ('portal', 'builder-publish')))


def render_portal_and_pages(repo_helm=None):
    """Every doc the portal's pages render to, across the chart split."""
    helm = repo_helm or os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm')
    docs = list(render(os.path.join(helm, 'portal')))
    for name in PAGE_CHARTS:
        docs += render(os.path.join(helm, name))
    return docs


class Chart:
    def __init__(self, docs):
        self.docs = docs

    def get(self, kind, name):
        for d in self.docs:
            if d.get('kind') == kind and (d.get('metadata') or {}).get('name') == name:
                return d
        raise LookupError(f'the chart renders no {kind} {name}')

    def expression(self, kind, name, path):
        doc = self.get(kind, name)
        for entry in (doc['spec'].get('widgetDataTemplate') or []):
            if entry.get('forPath') == path:
                expr = entry['expression'].strip()
                assert expr.startswith('${') and expr.endswith('}'), expr
                return expr[2:-1]
        raise LookupError(f'{kind} {name} has no widgetDataTemplate for {path}')


# jq module directories passed as -L, so a filter's `include "<name>";` loads what snowplow's
# ModuleLoader loads: a caller that runs such a filter appends snowplow-path's jq_modules().
JQ_LIBS = []
# A test that needs one clock for the fixtures AND the filter sets this to epoch seconds: jq's `now`
# then answers it instead of the wall clock (a `def now:` placed after any import/include lines,
# so the filter under test is unchanged and cannot see a second reading across an hour boundary).
CLOCK = None


def pin_clock(program, epoch):
    lines = program.split('\n')
    i = 0
    while i < len(lines) and (not lines[i].strip() or re.match(r'\s*(import|include)\s', lines[i])):
        i += 1
    return '\n'.join(lines[:i] + [f'def now: {epoch!r};'] + lines[i:])


_ONE_CLOCK = None


def one_clock(env='TEST_NOW'):
    """THE clock of a test whose fixtures, expectations and filter all read the time: a datetime, and jq's `now` pinned to it (CLOCK).

    Python's time and the filter's `now` are two readings of the wall clock, and across an hour or midnight UTC the two disagree (a bucket
    "ends now" at 23:59:59 in one and 00:00:03 in the other). One reading, shared, cannot. The environment variable `env` (ISO 8601, for
    example 2026-11-29T23:59:59Z) sets it, to test a boundary on purpose; otherwise it is the wall clock, read once."""
    import datetime
    global CLOCK, _ONE_CLOCK
    if _ONE_CLOCK is None:           # read ONCE per process: every later call answers the same instant
        at = os.environ.get(env) or os.environ.get('TEST_NOW')
        _ONE_CLOCK = datetime.datetime.fromisoformat(at.replace('Z', '+00:00')) if at else datetime.datetime.now(datetime.timezone.utc)
        CLOCK = _ONE_CLOCK.timestamp()
    return _ONE_CLOCK


NO_OUTPUT = object()   # a widgetDataTemplate expression that yields nothing: snowplow >= 1.12.84 makes no assignment


# `sha256` is a snowplow jq builtin that the jq binary lacks. The stand-in answers 64 hex digits that depend on the whole text, which is all a test about names, labels
# and matches needs; the REAL digits are checked with snowplow's own jq (test-access-subject.py).
SHA256_STAND_IN = ('def sha256: if type == "string" then (explode as $c | [range(8) as $i | reduce $c[] as $x (7 + $i; (. * 31 + $x + $i) % 4294967291)] '
                   '| map(. as $n | [range(8) as $p | ($n / pow(16; 7 - $p) | floor) % 16 | "0123456789abcdef"[.:. + 1]] | join("")) | join("")) else error("sha256: not a string") end;')


def with_sha256(program):
    """The program with the stand-in, placed after its import/include lines."""
    if 'sha256' not in program:
        return program
    lines = program.split('\n')
    i = 0
    while i < len(lines) and (not lines[i].strip() or re.match(r'\s*(import|include)\s', lines[i])):
        i += 1
    return '\n'.join(lines[:i] + [SHA256_STAND_IN] + lines[i:])


def jq(program, data, empty_ok=False):
    program = with_sha256(program)
    if CLOCK is not None:
        program = pin_clock(program, CLOCK)
    with tempfile.NamedTemporaryFile('w', suffix='.jq', delete=False) as fh:
        fh.write(program)
        path = fh.name
    try:
        libs = [arg for d in JQ_LIBS for arg in ('-L', d)]
        proc = subprocess.run([JQ, '-c', *libs, '-f', path], input=json.dumps(data),
                              capture_output=True, text=True, check=False)
    finally:
        os.unlink(path)
    if proc.returncode != 0:
        raise RuntimeError(f'{JQ} failed: {proc.stderr.strip()}')
    if empty_ok and not proc.stdout.strip():
        return NO_OUTPUT
    return json.loads(proc.stdout)


from _liveparts import LIVE_BASE, is_part_step, live_as_parts, part_of, read_part_step  # noqa: E402,F401  (the fixtures' live index as the parts the fetcher keeps)


def resolve(chart, name, responses, extras):
    """Model snowplow's resolution of RESTAction `name`. `responses` maps a step name to its raw
    response, or to the string ERROR for a failed call; a step with no entry was not served."""
    ra = chart.get('RESTAction', name)
    data = copy.deepcopy(extras)
    responses = live_as_parts(responses)
    for step in ra['spec'].get('api') or []:  # a RESTAction that only reshapes the request's own extras has no steps
        step_name = step['name']
        if is_part_step(step):
            out, error = read_part_step(step, data, responses, jq)
            if out is not None:
                data[step_name] = out
            if error is not None:
                data[step.get('errorKey', 'error')] = error
            continue
        if step_name not in responses:
            continue
        raw = responses[step_name]
        # 'ERROR' is a refused read (a 403); 'ERROR:<text>' is a failure with that text, for a case that is not a refusal
        # ('ERROR:context deadline exceeded' is a timeout).
        if raw == 'ERROR' or (isinstance(raw, str) and raw.startswith('ERROR:')):
            if not step.get('continueOnError'):
                raise RuntimeError(f'{name}: step {step_name} failed and does not continue on error')
            data[step.get('errorKey', 'error')] = {'error': raw[len('ERROR:'):].strip() if raw != 'ERROR' else 'simulated 403 forbidden'}
            continue
        data[step_name] = jq(step['filter'], {step_name: raw}) if step.get('filter') else raw
    return jq(ra['spec']['filter'], data)


def widget(chart, kind, name, path, ra_output, extras, empty_ok=False):
    """A widget expression over its RA's output, with the extras merged in underneath."""
    data = dict(extras)
    data.update(ra_output if isinstance(ra_output, dict) else {})
    return jq(chart.expression(kind, name, path), data, empty_ok)


# Every widget a check resolved, as snowplow would serve it: validated against its CRD with --crds.
RESOLVED = []


def set_path(target, path, value):
    """Write `value` at a widgetDataTemplate forPath: dotted keys with [i] indexes."""
    keys = [int(k) if k.isdigit() else k for k in re.findall(r'[^.\[\]]+', path)]
    for key, nxt in zip(keys, keys[1:]):
        if isinstance(key, int):
            target = target[key]
        else:
            target = target.setdefault(key, [] if isinstance(nxt, int) else {})
    target[keys[-1]] = value


def resolved_widget(chart, kind, name, ra_output, extras, label):
    """The widget CR with every widgetDataTemplate entry written into widgetData — what snowplow
    validates — recorded for the CRD check."""
    doc = copy.deepcopy(chart.get(kind, name))
    for entry in doc['spec'].get('widgetDataTemplate') or []:
        value = widget(chart, kind, name, entry['forPath'], ra_output, extras, empty_ok=True)
        if value is NO_OUTPUT:      # no output, no assignment: the key stays absent (snowplow >= 1.12.84)
            continue
        set_path(doc['spec'].setdefault('widgetData', {}), entry['forPath'], value)
    RESOLVED.append((label, doc))
    return doc


# ---------------------------------------------------------------------------------------------
# Fixtures, shaped like the the demo cluster objects (github-provider-kog 0.3.1, builder-publish 1.8.x)
# ---------------------------------------------------------------------------------------------

def registration_file(name, url, version):
    return (f'# REGISTERS this chart. Install it from the portal once its release is green.\n'
            f'#   kubectl apply -f https://github.com/krateo-blueprints/{name}/releases/download/<tag>/compositiondefinition.yaml\n'
            f'apiVersion: core.krateo.io/v1alpha1\nkind: CompositionDefinition\nmetadata:\n'
            f'  name: {name}\n  namespace: {NS}\nspec:\n  chart:\n    url: {url}\n    version: {version}\n')


def local_resource(publish, builder, file_name, path='/', content='x: 1\n'):
    return {'metadata': {'name': f'{publish}-{file_name}-{path.strip("/") or "root"}',
                         'namespace': NS,
                         'creationTimestamp': '2026-09-20T10:00:00Z',
                         'labels': {'krateo.io/publish': publish, 'krateo.io/builder': builder}},
            'spec': {'fromResource': {'fileName': file_name, 'fromString': content},
                     'toRepo': {'url': f'https://github.com/krateo-blueprints/{publish[8:]}.git',
                                'branch': f'builder/{publish[8:]}', 'path': path}},
            'status': {'conditions': [{'type': 'Ready', 'status': 'True', 'reason': 'Available'},
                                      {'type': 'Synced', 'status': 'True', 'reason': 'ReconcileSuccess'}]}}


def pull_request(publish, number, state, merged=ABSENT, repo=None, head=None, merged_at=ABSENT):
    chart = publish[8:] if publish else (head or '').replace('builder/', '')
    status = {'number': number, 'state': state,
              'html_url': f'https://github.com/krateo-blueprints/{repo or chart}/pull/{number}'}
    if merged is not ABSENT:
        status['merged'] = merged
    if merged_at is not ABSENT:
        status['merged_at'] = merged_at
    labels = {'krateo.io/publish': publish} if publish else {}
    return {'metadata': {'name': f'{publish or chart}-pr', 'namespace': NS, 'labels': labels,
                         'creationTimestamp': '2026-09-20T10:05:00Z'},
            'spec': {'owner': 'krateo-blueprints', 'repo': repo or chart,
                     'head': head or f'builder/{chart}', 'title': f'feat: {chart}'},
            'status': status}


def index(entries):
    return {'apiVersion': 'v1', 'entries': entries}


def catalog_configmap():
    blueprints = index({'aws-ec2-instance': [{
        'name': 'aws-ec2-instance', 'version': '0.3.0',
        'urls': ['https://krateo-blueprints.github.io/charts/blueprints/aws-ec2-instance-0.3.0.tgz']}]})
    operators = index({'ec2-chart': [{
        'name': 'ec2-chart', 'version': '1.15.2',
        'urls': ['https://krateo-blueprints.github.io/charts/operators/ec2-chart-1.15.2.tgz']}]})
    return {'apiVersion': 'v1', 'kind': 'ConfigMap',
            'data': {'blueprints-index.json': json.dumps(blueprints),
                     'operators-index.json': json.dumps(operators)}}


def compositiondefinition_crd():
    spec = {'type': 'object', 'properties': {
        'chart': {'type': 'object', 'required': ['url'], 'properties': {
            'url': {'type': 'string'}, 'repo': {'type': 'string'},
            'version': {'type': 'string', 'description': 'needed for oci charts'},
            'credentials': {'type': 'object', 'required': ['username'],
                            'properties': {'username': {'type': 'string'}}}}},
        'deploy': {'type': 'object', 'properties': {'targetRef': {
            'type': 'object', 'required': ['name'], 'properties': {'name': {'type': 'string'}}}}},
        'statusDataTemplate': {'type': 'array'},
        # core-provider >= the upgrade-policy release, as the demo cluster serves it.
        'upgradePolicy': {'type': 'string', 'default': 'Automatic', 'enum': ['Automatic', 'Manual', 'Paused']},
        'controller': {'type': 'object', 'properties': {
            'resyncInterval': {'type': 'string', 'pattern': '^([0-9]+(\\.[0-9]+)?(ns|us|µs|ms|s|m|h))+$'},
            'workers': {'type': 'integer', 'minimum': 1}}}}}
    return {'spec': {'versions': [{'name': 'v1alpha1',
                                   'schema': {'openAPIV3Schema': {'properties': {'spec': spec}}}}]}}


# The builder publishes on the fixture cluster:
#   my-bp            a blueprint with its root registration file (and a templates/ decoy CD)
#   aws-ec2-instance a blueprint with a root registration file, sharing a blueprints-index name,
#                    at an owner of the publisher's choosing
#   old-bp           a blueprint published before blueprints wrote a registration file: only its
#                    own templates/compositiondefinition.yaml, which is NOT a registration file
#   pages-a          a page set, whose registration file carries the CHART_VERSION placeholder
#   pet              a controller publish (never registered through a CompositionDefinition)
LOCAL_RESOURCES = [
    local_resource('publish-my-bp', 'blueprint', 'Chart.yaml'),
    local_resource('publish-my-bp', 'blueprint', 'compositiondefinition.yaml', '/',
                   registration_file('my-bp', 'oci://ghcr.io/krateo-blueprints/charts/my-bp', '0.1.0')),
    local_resource('publish-my-bp', 'blueprint', 'compositiondefinition.yaml', '/templates',
                   registration_file('my-bp', 'oci://ghcr.io/decoy/charts/my-bp', '9.9.9')),
    local_resource('publish-aws-ec2-instance', 'blueprint', 'Chart.yaml'),
    local_resource('publish-aws-ec2-instance', 'blueprint', 'compositiondefinition.yaml', '/',
                   registration_file('aws-ec2-instance', 'oci://ghcr.io/someone-else/charts/aws-ec2-instance', '0.1.0')),
    local_resource('publish-old-bp', 'blueprint', 'Chart.yaml'),
    local_resource('publish-old-bp', 'blueprint', 'compositiondefinition.yaml', '/templates',
                   registration_file('old-bp', 'oci://ghcr.io/krateo-blueprints/charts/old-bp', '0.1.0')),
    local_resource('publish-pages-a', 'page', 'Chart.yaml'),
    local_resource('publish-pages-a', 'page', 'compositiondefinition.yaml', '/',
                   registration_file('pages-a', 'oci://ghcr.io/krateo-blueprints/charts/pages-a', 'CHART_VERSION')),
    local_resource('publish-pet', 'controller', 'pet.yaml'),
]

CLAIMS = ['publish-my-bp', 'publish-aws-ec2-instance', 'publish-old-bp', 'publish-pages-a', 'publish-pet']


def prs(state, merged=ABSENT, merged_at=ABSENT):
    """One PR per claim, all in the same state, plus one LEGACY PR (no krateo.io/publish label) to
    the krateo-blueprints repo, as the pre-claim builder opened them."""
    items = [pull_request(p, n + 1, state, merged, merged_at=merged_at) for n, p in enumerate(CLAIMS)]
    items.append(pull_request('', 40, state, merged, repo='krateo-blueprints', head='builder/legacy-bp', merged_at=merged_at))
    return {'items': items}


def responses(pr_list, cds=()):
    return {
        'crd': compositiondefinition_crd(),
        'catalog': catalog_configmap(),
        'operators': catalog_configmap(),
        'builderCds': {'items': LOCAL_RESOURCES},
        'builderPrs': pr_list,
        'publishes': {'items': LOCAL_RESOURCES},
        'prs': pr_list,
        'cds': {'items': [{'metadata': {'name': n}, 'spec': {'chart': {'version': '0.1.0'}},
                           'status': {'conditions': [{'type': 'Ready', 'status': 'True'}]}} for n in cds]},
        'namespaces': {'items': [{'metadata': {'name': NS}}]},
        'targets': {'items': []},
    }


CLOSED = responses(prs('closed'))                  # github-provider-kog 0.3.1: no `merged` field
MERGED = responses(prs('closed', merged=True))     # a provider that reports it
REJECTED = responses(prs('closed', merged=False))
# github-provider-kog 0.3.2: merged + merged_at (RFC3339, null until merged).
MERGED_AT = '2026-09-30T14:02:11Z'
MERGED_DATED = responses(prs('closed', merged=True, merged_at=MERGED_AT))
REJECTED_032 = responses(prs('closed', merged=False, merged_at=None))
OPEN = responses(prs('open'))


def rows(chart, ra, resp):
    return resolve(chart, ra, resp, {})['rows']


def row(chart, ra, resp, key, value):
    hits = [r for r in rows(chart, ra, resp) if r.get(key) == value]
    if len(hits) != 1:
        raise AssertionError(f'{ra}: expected one row with {key}={value!r}, got {len(hits)}')
    return hits[0]


def pr_url(chart_name, number):
    return f'https://github.com/krateo-blueprints/{chart_name}/pull/{number}'


# ---------------------------------------------------------------------------------------------
# Checks — each returns a list of failure messages
# ---------------------------------------------------------------------------------------------

def expect(failures, label, got, want):
    if got != want:
        failures.append(f'{label}: got {got!r}, want {want!r}')


def check_index_name_keeps_its_index_chart(chart):
    """The install route is also the official marketplace card: a builder claim that shares a
    helm-index name must not re-point it at the claim's chart."""
    f = []
    out = resolve(chart, 'blueprint-install-formdef', CLOSED, {'name': 'aws-ec2-instance'})
    expect(f, 'index name: chart pre-fill', out['initialValues']['chart'],
           {'url': 'https://krateo-blueprints.github.io/charts/blueprints', 'repo': 'aws-ec2-instance', 'version': '0.3.0'})
    expect(f, 'index name: chart.required (index behaviour)', out['schemaSpec']['properties']['chart'].get('required'), None)
    out = resolve(chart, 'blueprint-install-formdef', CLOSED, {'name': 'my-bp'})
    expect(f, 'builder-only name: chart pre-fill (root file, not the templates/ decoy)', out['initialValues']['chart'],
           {'url': 'oci://ghcr.io/krateo-blueprints/charts/my-bp', 'version': '0.1.0'})
    expect(f, 'builder-only name: chart.required', out['schemaSpec']['properties']['chart'].get('required'), ['url', 'version'])
    out = resolve(chart, 'blueprint-install-formdef', CLOSED, {'name': 'ec2-chart'})
    expect(f, 'operator name: chart pre-fill', out['initialValues']['chart'],
           {'url': 'https://krateo-blueprints.github.io/charts/operators', 'repo': 'ec2-chart', 'version': '1.15.2'})
    return f


def check_install_page_links_the_change_request(chart):
    """Rows lead to the install form while the provider cannot say whether the PR merged; the
    page they lead to must name that PR, as a link, and say what is known about how it ended."""
    f = []
    header, note, form = 'blueprint-install-page-header', 'blueprint-install-origin', 'blueprint-install-form'
    cases = [
        (CLOSED, 'my-bp', 'Published by ' + pr_url('my-bp', 1) + ', now closed. Install it only if that change request merged and its release is green.'),
        (MERGED, 'my-bp', 'Published by ' + pr_url('my-bp', 1) + ', which merged. Install it once its release is green.'),
        (REJECTED, 'my-bp', 'Published by ' + pr_url('my-bp', 1) + ', which closed without merging: nothing was released, so there is nothing to install.'),
        (OPEN, 'my-bp', 'Published by ' + pr_url('my-bp', 1) + ', still open. Install it once it merges and its release is green.'),
        (MERGED, 'pages-a', 'Published by ' + pr_url('pages-a', 4) + ', which merged. Install it once a release you tagged on main is green.'),
        # An index name: the form holds the index chart, and the author the row sent here is told so.
        (CLOSED, 'aws-ec2-instance', 'Published by ' + pr_url('aws-ec2-instance', 2) + ' under a name the marketplace already has. '
                                     'This form installs the marketplace chart of that name, not the published one; '
                                     'to install that one, publish it under another name.'),
        (CLOSED, 'ec2-chart', ''),
        (CLOSED, 'old-bp', ''),             # no registration file: the form has no builder chart
    ]
    for resp, name, want in cases:
        extras = {'name': name}
        out = resolve(chart, 'blueprint-install-origin', resp, extras)
        got = widget(chart, 'Paragraph', note, 'text', out, extras)
        expect(f, f'note for {name}', got, want)
        items = [i['resourceRefId'] for i in widget(chart, 'Flex', 'page-blueprint-install', 'items', out, extras)]
        expect(f, f'page items for {name}', items, [header, note, 'blueprint-install-prereq-block', form] if want else [header, 'blueprint-install-prereq-block', form])
    # Every step failing (a person who may read none of it) still renders the page, without a note.
    failing = {k: 'ERROR' for k in ('catalog', 'operators', 'builderCds', 'builderPrs')}
    out = resolve(chart, 'blueprint-install-origin', failing, {'name': 'my-bp'})
    items = [i['resourceRefId'] for i in widget(chart, 'Flex', 'page-blueprint-install', 'items', out, {'name': 'my-bp'})]
    expect(f, 'page items when every origin step fails', items, [header, 'blueprint-install-prereq-block', form])
    # And the rows keep leading there without a `merged` field: the Install step stays reachable.
    expect(f, 'builder-prs: closed, merge unreported -> install form',
           row(chart, 'builder-prs', CLOSED, 'name', 'publish-my-bp')['url'], '/marketplace/my-bp/install')
    expect(f, 'deliverables: closed, merge unreported -> install form',
           row(chart, 'blueprint-builder-deliverables', CLOSED, 'chart', 'my-bp')['rowHref'], '/marketplace/my-bp/install')
    return f


def check_install_needs_the_registration_file(chart):
    """The form pre-fills from the publish's ROOT compositiondefinition.yaml alone; a publish
    without one must keep linking to its change request instead of opening the form."""
    f = []
    for resp, label in ((CLOSED, 'closed'), (MERGED, 'merged')):
        r = row(chart, 'blueprint-builder-deliverables', resp, 'chart', 'old-bp')
        expect(f, f'deliverables old-bp ({label}): next', r['next'], '')
        expect(f, f'deliverables old-bp ({label}): rowHref', r['rowHref'], pr_url('old-bp', 3))
        r = row(chart, 'builder-prs', resp, 'name', 'publish-old-bp')
        expect(f, f'builder-prs old-bp ({label}): next', r['next'], '')
        expect(f, f'builder-prs old-bp ({label}): url', r['url'], pr_url('old-bp', 3))
        r = row(chart, 'blueprint-builder-deliverables', resp, 'chart', 'legacy-bp')
        expect(f, f'deliverables legacy PR ({label}): next', r['next'], '')
        expect(f, f'deliverables legacy PR ({label}): rowHref', r['rowHref'], pr_url('krateo-blueprints', 40))
        r = row(chart, 'blueprint-builder-deliverables', resp, 'chart', 'my-bp')
        expect(f, f'deliverables my-bp ({label}): rowHref', r['rowHref'], '/marketplace/my-bp/install')
    # A registered chart goes to its blueprint page, as before.
    registered = responses(prs('closed', merged=True), cds=['my-bp'])
    r = row(chart, 'blueprint-builder-deliverables', registered, 'chart', 'my-bp')
    expect(f, 'deliverables my-bp registered: rowHref', r['rowHref'], f'/blueprints/{NS}/my-bp')
    expect(f, 'deliverables my-bp registered: next', r['next'], '')
    return f


def check_page_set_next_step_is_a_tag(chart):
    """A page set's merge releases nothing: its next step starts with pushing a tag, and the form
    says how, in the person's terms."""
    f = []
    expect(f, 'builder-prs page row, merge unreported', row(chart, 'builder-prs', CLOSED, 'name', 'publish-pages-a')['next'],
           'If merged: tag a release, then install')
    expect(f, 'builder-prs page row, merged', row(chart, 'builder-prs', MERGED, 'name', 'publish-pages-a')['next'],
           'Tag a release, then install')
    out = resolve(chart, 'blueprint-install-formdef', MERGED, {'name': 'pages-a'})
    expect(f, 'page set pre-fill', out['initialValues']['chart'],
           {'url': 'oci://ghcr.io/krateo-blueprints/charts/pages-a', 'version': ''})
    desc = out['schemaSpec']['properties']['chart']['properties']['version'].get('description', '')
    for needle in ("merge releases nothing", 'git tag 0.1.0 origin/main && git push origin 0.1.0', 'type the tag here'):
        if needle not in desc:
            f.append(f'page set version description lacks {needle!r}: {desc!r}')
    for jargon in ('CHART_VERSION', 'registration file'):
        if jargon in desc:
            f.append(f'page set version description still says {jargon!r}: {desc!r}')
    return f


def check_merged_is_one_colour(chart):
    """The same merged PR is listed on both builder pages; it wears one colour on both."""
    f = []
    d = row(chart, 'blueprint-builder-deliverables', MERGED, 'chart', 'my-bp')
    p = row(chart, 'builder-prs', MERGED, 'name', 'publish-my-bp')
    expect(f, 'deliverables merged status', (d['status'], d['statusColor']), ('Merged', 'green'))
    expect(f, 'builder-prs merged status', (p['stateLabel'], p['stateColor']), ('Merged', 'green'))
    return f


def check_merged_is_the_providers_word(chart):
    """github-provider-kog 0.3.2 reports `merged` and `merged_at`. merged=true is authoritative and
    carries its date into each list's Merged column and the install note; merged=false is a plain
    Closed with no date; an absent field (<= 0.3.1) keeps the "Closed" / "… if merged" inference."""
    f = []
    lists = (('blueprint-builder-deliverables', 'chart', 'my-bp', 'status'),
             ('blueprint-builder-deliverables', 'chart', 'legacy-bp', 'status'),
             ('builder-prs', 'name', 'publish-my-bp', 'stateLabel'),
             ('builder-prs', 'name', 'legacy-bp-pr', 'stateLabel'))
    cases = (('merged=true', MERGED_DATED, 'Merged', MERGED_AT),
             ('merged=true, no merged_at', MERGED, 'Merged', ''),
             ('merged=false', REJECTED_032, 'Closed', ''),
             ('merged absent', CLOSED, 'Closed', ''),
             # Authoritative: a merge reads as one even if the status's state has not caught up.
             ('merged=true, state not closed', responses(prs('open', merged=True, merged_at=MERGED_AT)), 'Merged', MERGED_AT),
             # A merged_at with no merge is no merge, and no date.
             ('merged=false, stray merged_at', responses(prs('closed', merged=False, merged_at=MERGED_AT)), 'Closed', ''))
    tables = {'blueprint-builder-deliverables': ('chart', 'Blueprint'), 'builder-prs': ('title', 'Change request')}
    for label, resp, status, date in cases:
        for ra, key, value, status_key in lists:
            r = row(chart, ra, resp, key, value)
            expect(f, f'{ra} {value} ({label}): status', r[status_key], status)
            expect(f, f'{ra} {value} ({label}): mergedAt', r.get('mergedAt'), date)
        for ra, (first, _) in tables.items():
            out = resolve(chart, ra, resp, {})
            doc = resolved_widget(chart, 'Table', ra, out, {}, f'{ra} ({label})')
            cells = [{c['valueKey']: c for c in cr} for cr in doc['spec']['widgetData']['dataSource']]
            got = sorted({c['merged']['stringValue'] for c in cells})
            want = sorted({date} | ({''} if any(rw.get('mergedAt', '') == '' for rw in out['rows']) else set()))
            expect(f, f'Table {ra} ({label}): Merged cells', got, want)
            for c in cells:
                if c['merged'].get('format') != 'relative':
                    f.append(f'Table {ra} ({label}): Merged cell is not format relative: {c["merged"]!r}')
    for ra in tables:
        cols = [c['title'] for c in chart.get('Table', ra)['spec']['widgetData']['columns']]
        expect(f, f'Table {ra}: Merged is the last column', cols[-1], 'Merged')
    notes = ((MERGED_DATED, ', which merged on 2026-09-30. Install it once its release is green.'),
             (MERGED, ', which merged. Install it once its release is green.'),
             (REJECTED_032, ', which closed without merging: nothing was released, so there is nothing to install.'),
             (CLOSED, ', now closed. Install it only if that change request merged and its release is green.'))
    for resp, tail in notes:
        out = resolve(chart, 'blueprint-install-origin', resp, {'name': 'my-bp'})
        expect(f, f'install note ({tail[:24]}…)', widget(chart, 'Paragraph', 'blueprint-install-origin', 'text', out, {'name': 'my-bp'}),
               'Published by ' + pr_url('my-bp', 1) + tail)
    # Next steps: merged=true says Install outright, absent keeps the hedge, false offers nothing.
    for resp, want in ((MERGED_DATED, 'Install'), (CLOSED, 'Install if merged'), (REJECTED_032, '')):
        expect(f, f'deliverables my-bp next ({want or "none"})', row(chart, 'blueprint-builder-deliverables', resp, 'chart', 'my-bp')['next'], want)
        expect(f, f'builder-prs my-bp next ({want or "none"})', row(chart, 'builder-prs', resp, 'name', 'publish-my-bp')['next'], want)
    return f


def check_the_step_is_called_install(chart):
    """The row names the step the page it opens performs: Install, the portal's verb for
    creating a CompositionDefinition."""
    f = []
    expect(f, 'deliverables blueprint, merged', row(chart, 'blueprint-builder-deliverables', MERGED, 'chart', 'my-bp')['next'], 'Install')
    expect(f, 'deliverables blueprint, merge unreported', row(chart, 'blueprint-builder-deliverables', CLOSED, 'chart', 'my-bp')['next'], 'Install if merged')
    expect(f, 'builder-prs blueprint, merged', row(chart, 'builder-prs', MERGED, 'name', 'publish-my-bp')['next'], 'Install')
    expect(f, 'builder-prs blueprint, merge unreported', row(chart, 'builder-prs', CLOSED, 'name', 'publish-my-bp')['next'], 'Install if merged')
    for resp in (CLOSED, MERGED, REJECTED, OPEN):
        for ra in ('blueprint-builder-deliverables', 'builder-prs'):
            for r in rows(chart, ra, resp):
                if 'regist' in (r.get('next') or '').lower():
                    f.append(f'{ra}: a Next step still says {r["next"]!r}')
    for name in ('blueprint-builder-deliverables-note', 'builder-change-requests-note'):
        text = chart.get('Paragraph', name)['spec']['widgetData']['text']
        if 'installs it' not in text or 'registers it' in text:
            f.append(f'{name} does not name the step Install: {text!r}')
    return f


def check_install_header_has_no_lone_v(chart):
    """For a chart in no index (every builder chart) there is no version: no lone "v"."""
    f = []
    def catalog(entries):
        return {'apiVersion': 'v1', 'kind': 'ConfigMap',
                'data': {'blueprints-index.json': json.dumps(index(entries)), 'operators-index.json': json.dumps(index({}))}}
    cases = [('pod-sizing-e3', {}, ''),
             ('x', {'x': [{'name': 'x', 'version': '', 'annotations': {'krateo.io/maturity': 'beta'}}]}, 'beta'),
             ('keystone', {'keystone': [{'name': 'keystone', 'version': '0.2.0', 'annotations': {'krateo.io/maturity': 'stable'}}]}, 'stable  ·  v0.2.0'),
             ('y', {'y': [{'name': 'y', 'version': '1.0.0'}]}, 'v1.0.0')]
    for name, entries, want in cases:
        out = resolve(chart, 'blueprint-install-origin', {'catalog': catalog(entries)}, {'name': name})
        got = widget(chart, 'PageHeader', 'blueprint-install-page-header', 'subtitle', out, {'name': name})
        expect(f, f'install header subtitle for {name}', got, want)
    return f


def live_entry(name, version, sources=None, annotations=None):
    """A live blueprints-index version, as a krateo-blueprints repository's release publishes it."""
    entry = {'name': name, 'version': version,
             'urls': [f'https://github.com/krateo-blueprints/{name}/releases/download/{version}/{name}-{version}.tgz']}
    if sources is not None:
        entry['sources'] = sources
    if annotations is not None:
        entry['annotations'] = annotations
    return entry


def snapshot_catalog(blueprints, operators=None):
    return {'apiVersion': 'v1', 'kind': 'ConfigMap',
            'data': {'blueprints-index.json': json.dumps(index(blueprints)),
                     'operators-index.json': json.dumps(index(operators or {}))}}


def check_install_header_reads_the_live_index(chart):
    """The Install page header names the version the form installs. On the demo cluster the openstack
    card, its Details page and the form's chart.version all read v0.3.37 from the live blueprints
    index, while the header read "stable · v0.2.0" from the catalog snapshot: the origin RESTAction
    took the bare catalog and never read the live index. The header now reads through withLive, as
    the formdef does, so the live index leads and the snapshot is the fallback."""
    f = []
    snap = {'openstack': [{'name': 'openstack', 'version': '0.2.0', 'annotations': {'krateo.io/maturity': 'beta'},
                           'urls': ['https://krateo-blueprints.github.io/charts/blueprints/openstack-0.2.0.tgz']}]}
    owned = ['https://github.com/krateo-blueprints/openstack']
    live = index({'openstack': [live_entry('openstack', '0.3.37', owned, {'krateo.io/maturity': 'stable'}),
                                live_entry('openstack', '0.3.36', owned, {'krateo.io/maturity': 'stable'})]})
    other_live = index({'something-else': [live_entry('something-else', '1.0.0', ['https://github.com/krateo-blueprints/something-else'])]})
    older_live = index({'openstack': [live_entry('openstack', '0.1.0', owned, {'krateo.io/maturity': 'alpha'})]})
    ops = {'ec2-chart': [{'name': 'ec2-chart', 'version': '1.15.2',
                          'urls': ['https://krateo-blueprints.github.io/charts/operators/ec2-chart-1.15.2.tgz']}]}
    cases = [
        ('live leads', 'openstack', snap, {}, live, 'stable  ·  v0.3.37', '0.3.37'),
        ('no live entry for the name', 'openstack', snap, {}, other_live, 'beta  ·  v0.2.0', '0.2.0'),
        ('live step failed', 'openstack', snap, {}, 'ERROR', 'beta  ·  v0.2.0', '0.2.0'),
        ('live step not served', 'openstack', snap, {}, ABSENT, 'beta  ·  v0.2.0', '0.2.0'),
        ('live older than the snapshot: newest wins', 'openstack', snap, {}, older_live, 'beta  ·  v0.2.0', '0.2.0'),
        ('neither carries the name', 'openstack', {}, {}, other_live, '', ''),
        # The header reads the same entry the form pre-fills from (indexEntry), operators included.
        ('operator', 'ec2-chart', {}, ops, other_live, 'v1.15.2', '1.15.2'),
    ]
    base = responses(prs('closed'))
    for label, name, blueprints, operators, live_resp, want, want_ver in cases:
        resp = dict(base, catalog=snapshot_catalog(blueprints, operators), operators=snapshot_catalog(blueprints, operators))
        resp.pop('catalogLive', None)
        if live_resp is not ABSENT:
            resp['catalogLive'] = live_resp
        extras = {'name': name}
        out = resolve(chart, 'blueprint-install-origin', resp, extras)
        got = widget(chart, 'PageHeader', 'blueprint-install-page-header', 'subtitle', out, extras)
        expect(f, f'install header subtitle ({label})', got, want)
        form = resolve(chart, 'blueprint-install-formdef', resp, extras)
        expect(f, f'form chart.version ({label})', form['initialValues']['chart'].get('version'), want_ver)
    return f


# Every copy of _catalog.tpl: a `define` lives in the chart that declares it, so each page chart
# carries its own (#261), and nothing else keeps them alike. Discovered, so a new copy is covered.
CATALOG_TPLS = sorted(glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm',
                                             '*', 'templates', '_catalog.tpl')))

OWNERSHIP_CASES = [
    ('lowercase owner', {'sources': ['https://github.com/krateo-blueprints/x']}, True),
    ('mixed-case owner, as a builder writes what the person typed',
     {'sources': ['https://github.com/Krateo-Blueprints/x']}, True),
    ('upper-case URL', {'sources': ['HTTPS://GITHUB.COM/KRATEO-BLUEPRINTS/x']}, True),
    ('owned among other sources', {'sources': ['https://example.com/x', 'https://github.com/Krateo-Blueprints/x']}, True),
    ('another owner', {'sources': ['https://github.com/braghettos/x']}, False),
    ('an owner that only starts with the name', {'sources': ['https://github.com/krateo-blueprints-evil/x']}, False),
    ('the same, mixed case', {'sources': ['https://github.com/Krateo-Blueprints-Evil/x']}, False),
    ('no sources', {}, False),
    ('source-repo annotation, foreign sources', {'annotations': {'krateo.io/source-repo': 'acme/x'},
                                                 'sources': ['https://github.com/braghettos/x']}, True),
]


def check_live_index_ownership_ignores_owner_case(chart):
    """A live-index chart counts as a krateo-blueprints publish when a `sources` entry is under
    https://github.com/krateo-blueprints/. GitHub owner names are case-insensitive, and the
    frontend's builders write `sources` with the owner as the person typed it, so
    https://github.com/Krateo-Blueprints/x is the same repository and must count. The trailing
    slash stays in the test: krateo-blueprints-evil is a different owner. Pinned in the
    fetcher's `owned` rule, and end to end through the install header the marketplace-page copy renders."""
    f = []
    entries = [e for _, e, _ in OWNERSHIP_CASES]
    # the ownership rule lives in the catalog parts fetcher now (a live chart is taken only if a krateo-blueprints repository published it)
    fetcher = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'helm', 'portal', 'files', 'registries', 'registry-fetch.sh')
    defs = re.findall(r'^\s*def owned:.*$', open(fetcher, encoding='utf-8').read(), re.M)
    if len(defs) != 1:
        f.append(f'registry-fetch.sh: expected one `def owned:` line, found {len(defs)}')
    else:
        got = jq(defs[0].strip() + '\n[ .[] | owned ]', entries)
        for (label, _, want), g in zip(OWNERSHIP_CASES, got):
            expect(f, f'registry-fetch.sh: owned ({label})', g, want)
    snap = {'x': [{'name': 'x', 'version': '0.2.0'}]}
    base = responses(prs('closed'))
    for label, entry, owned in OWNERSHIP_CASES:
        live = index({'x': [dict(live_entry('x', '0.3.37'), **entry)]})
        resp = dict(base, catalog=snapshot_catalog(snap), operators=snapshot_catalog(snap), catalogLive=live)
        out = resolve(chart, 'blueprint-install-origin', resp, {'name': 'x'})
        got = widget(chart, 'PageHeader', 'blueprint-install-page-header', 'subtitle', out, {'name': 'x'})
        expect(f, f'install header ({label})', got, 'v0.3.37' if owned else 'v0.2.0')
    return f


K = 'app.marketplace.install.'


def check_a_controller_is_registered(chart):
    """/marketplace/<name>/install is the Register step of a Controller Builder publish (the
    controller deliverables row sends it there). For that chart the header, the button, the
    success message, the field help and the change-request note say controller and Register;
    for a blueprint, a page set and an index chart they say exactly what they said before."""
    f = []
    resp = copy.deepcopy(MERGED)
    for key in ('builderCds', 'publishes'):
        resp[key]['items'] = resp[key]['items'] + [
            local_resource('publish-petstore', 'controller', 'compositiondefinition.yaml', '/',
                           registration_file('petstore', 'oci://ghcr.io/krateo-blueprints/charts/petstore', '0.1.0')),
            # A controller publish that shares a blueprints-index name: the form holds the index chart.
            local_resource('publish-aws-ec2-instance', 'controller', 'compositiondefinition.yaml', '/',
                           registration_file('aws-ec2-instance', 'oci://ghcr.io/x/charts/aws-ec2-instance', '0.1.0'))]
    for key in ('builderPrs', 'prs'):
        resp[key] = {'items': resp[key]['items'] + [pull_request('publish-petstore', 9, 'closed', True)]}
    controller = {'noun': 'controller', 'title': (K + 'title-register', 'petstore'), 'button': K + 'register-controller',
                  'success': K + 'controller-registered',
                  'name': 'Name for the registered controller',
                  'namespace': 'Namespace to register the controller in',
                  'note': 'Published by ' + pr_url('petstore', 9) + ', which merged. Register it once its release is green.'}
    def blueprint(name, note):
        return {'noun': 'blueprint', 'title': (K + 'title-install', name), 'button': K + 'install-blueprint', 'success': K + 'blueprint-installed',
                'name': 'Name for the installed blueprint',
                'namespace': 'Namespace to install the blueprint into', 'note': note}
    cases = [('petstore', controller),
             ('my-bp', blueprint('my-bp', 'Published by ' + pr_url('my-bp', 1) + ', which merged. Install it once its release is green.')),
             ('pages-a', blueprint('pages-a', 'Published by ' + pr_url('pages-a', 4) + ', which merged. Install it once a release you tagged on main is green.')),
             ('aws-ec2-instance', blueprint('aws-ec2-instance', None)),
             ('ec2-chart', blueprint('ec2-chart', ''))]
    for name, want in cases:
        extras = {'name': name}
        origin = resolve(chart, 'blueprint-install-origin', resp, extras)
        formdef = resolve(chart, 'blueprint-install-formdef', resp, extras)
        header = resolved_widget(chart, 'PageHeader', 'blueprint-install-page-header', origin, extras, f'install header ({name})')
        form = resolved_widget(chart, 'Form', 'blueprint-install', formdef, extras, f'install form ({name})')['spec']['widgetData']
        props = formdef['schemaSpec']['properties']
        got = {'noun': formdef['noun'], 'title': (header['spec']['widgetData']['titleKey'], header['spec']['widgetData']['titleParams']['name']),
               'button': form['buttonConfig']['primary']['labelKey'], 'success': form['actions']['rest'][0]['successMessageKey'],
               'name': props['name']['description'], 'namespace': props['namespace']['description'],
               'note': origin['note'] if want['note'] is not None else None}
        expect(f, f'install page copy for {name}', got, want)
        expect(f, f'origin and formdef agree on {name}', origin['noun'], formdef['noun'])
    # The prewarm (no name, no responses) is the blueprint page.
    origin = resolve(chart, 'blueprint-install-origin', {}, {})
    expect(f, 'prewarm header', widget(chart, 'PageHeader', 'blueprint-install-page-header', 'titleKey', origin, {}), K + 'title-install')
    return f


def check_install_applies_the_status_projection(chart):
    """S12 (decision D1): a builder blueprint that publishes status-projection.json installs as two
    writes — its <chart>-status RESTAction, then the CompositionDefinition carrying that apiRef and
    its rows. Every other install keeps the one plain write, and a malformed bundle is no bundle.

    And EVERY templated payloadToOverride value is a STRING, in every case: snowplow validates the
    resolved widgetData against the Form CRD, where that field is a string, and an object there
    refused the whole form for every install (portal 1.8.45-1.8.46 on the demo cluster)."""
    f = []
    restaction = {'apiVersion': 'templates.krateo.io/v1', 'kind': 'RESTAction',
                  'metadata': {'name': 'my-bp-status', 'namespace': NS},
                  'spec': {'api': [{'name': 'arch', 'path': '${ "/api/v1/namespaces/" + .compositionNamespace + "/configmaps" }', 'verb': 'GET'}],
                           'filter': '.'}}
    bundle = {'apiRef': {'name': 'my-bp-status', 'namespace': NS}, 'restaction': restaction,
              'statusDataTemplate': [{'forPath': 'architectureReady', 'expression': '${ .api.allReady == true }', 'type': 'boolean'}]}
    extras = {'name': 'my-bp'}
    SPEC = 'actions.rest[1].ops[1].payloadToOverride[2].value'

    def install(projection_file):
        resp = responses(prs('closed', merged=True))
        resp['builderProjections'] = {'items': [local_resource('publish-my-bp', 'blueprint', 'status-projection.json', content=projection_file)]} if projection_file is not None else {'items': []}
        out = resolve(chart, 'blueprint-install-formdef', resp, extras)
        resolved_widget(chart, 'Form', 'blueprint-install', out, extras,
                        f'blueprint-install ({"no bundle" if projection_file is None else "bundle"})')
        return out, {path: widget(chart, 'Form', 'blueprint-install', path, out, extras) for path in (
            'submitActionId', 'actions.rest[1].ops[0].payload', SPEC)}

    # What the form submits for this chart (the values the person reviewed).
    submitted = {'name': 'my-bp', 'namespace': NS, 'chart': {'url': 'oci://ghcr.io/krateo-blueprints/charts/my-bp', 'version': '0.1.0'}}
    out, w = install(json.dumps(bundle))
    expect(f, 'projected: action', w['submitActionId'], 'submit-projected')
    expect(f, 'projected: RESTAction op payload', w['actions.rest[1].ops[0].payload'], restaction)
    # The ref's payload base is merged OVER the op's payload, blanking metadata.name (the demo cluster): the op sets
    # it again, as a string, from the bundle.
    expect(f, 'projected: RESTAction name override', widget(chart, 'Form', 'blueprint-install', 'actions.rest[1].ops[0].payloadToOverride[0].value', out, extras), 'my-bp-status')
    expect(f, 'projected: RESTAction namespace override', widget(chart, 'Form', 'blueprint-install', 'actions.rest[1].ops[0].payloadToOverride[1].value', out, extras), NS)
    expect(f, 'projected: spec override is a ${ } string', isinstance(w[SPEC], str) and w[SPEC].startswith('${') and w[SPEC].endswith('}'), True)
    spec = jq(w[SPEC][2:-1], {'json': submitted})
    expect(f, 'projected: spec keeps the form', spec.get('chart'), submitted['chart'])
    expect(f, 'projected: spec.apiRef', spec.get('apiRef'), bundle['apiRef'])
    expect(f, 'projected: spec.statusDataTemplate', spec.get('statusDataTemplate'), bundle['statusDataTemplate'])
    expect(f, 'projected: chart prefill unchanged', out['initialValues']['chart'], submitted['chart'])
    for label, content in (('no bundle', None), ('malformed bundle', '{not json'), ('bundle without a RESTAction', json.dumps({**bundle, 'restaction': None}))):
        out, w = install(content)
        expect(f, f'{label}: action', w['submitActionId'], 'submit')
        expect(f, f'{label}: projection', out.get('projection'), None)
        expect(f, f'{label}: the templated override is still a string', isinstance(w[SPEC], str), True)
        expect(f, f'{label}: the name override is still a string', isinstance(widget(chart, 'Form', 'blueprint-install', 'actions.rest[1].ops[0].payloadToOverride[0].value', out, extras), str), True)
    # The form's own shape: the projected action writes the RESTAction FIRST, and each op's ref exists.
    form = chart.get('Form', 'blueprint-install')
    projected = [a for a in form['spec']['widgetData']['actions']['rest'] if a['id'] == 'submit-projected'][0]
    expect(f, 'projected: op order', [op['resourceRefId'] for op in projected['ops']], ['create-status-restaction', 'create-compdef'])
    refs = {r['id']: r for r in form['spec']['resourcesRefs']['items']}
    expect(f, 'projected: RESTAction ref', {k: refs['create-status-restaction'][k] for k in ('apiVersion', 'resource', 'verb')},
           {'apiVersion': 'templates.krateo.io/v1', 'resource': 'restactions', 'verb': 'POST'})
    # Every templated forPath under a payloadToOverride value must be one — and nothing may template
    # a non-string there (the CRD's type).
    for t in form['spec']['widgetDataTemplate']:
        if 'payloadToOverride' in t['forPath']:
            expect(f, f'template {t["forPath"]} targets a value', t['forPath'].endswith('.value'), True)
    return f

def check_register_sets_the_upgrade_policy(chart):
    """A controller registers with upgradePolicy Manual and a 4h CDC resync; a blueprint or page set
    with upgradePolicy Automatic, written out. Both reach the POSTed spec even when the person never
    opens the section that shows them (specBase, merged under the form), what the person sets wins,
    the help says why, and an older CRD without the fields gets neither."""
    f = []
    resp = copy.deepcopy(MERGED)
    for key in ('builderCds', 'publishes'):
        resp[key]['items'] = resp[key]['items'] + [
            local_resource('publish-petstore', 'controller', 'compositiondefinition.yaml', '/',
                           registration_file('petstore', 'oci://ghcr.io/krateo-blueprints/charts/petstore', '0.1.0'))]
    old_crd = copy.deepcopy(resp)
    props = old_crd['crd']['spec']['versions'][0]['schema']['openAPIV3Schema']['properties']['spec']['properties']
    del props['upgradePolicy'], props['controller']
    PLAIN, PROJECTED = 'actions.rest[0].payloadToOverride[2].value', 'actions.rest[1].ops[1].payloadToOverride[2].value'

    def submit(r, name, json_values):
        extras = {'name': name}
        out = resolve(chart, 'blueprint-install-formdef', r, extras)
        resolved_widget(chart, 'Form', 'blueprint-install', out, extras, f'blueprint-install ({name}, policy)')
        specs = []
        for path in (PLAIN, PROJECTED):
            expr = widget(chart, 'Form', 'blueprint-install', path, out, extras)
            expect(f, f'{name}: {path} is a ${{ }} string', isinstance(expr, str) and expr.startswith('${') and expr.endswith('}'), True)
            specs.append(jq(expr[2:-1], {'json': json_values}))
        return out, specs

    chart_values = {'url': 'oci://ghcr.io/krateo-blueprints/charts/petstore', 'version': '0.1.0'}
    # The section is never opened: only the registered top fields reach the payload.
    out, (plain, projected) = submit(resp, 'petstore', {'name': 'petstore', 'namespace': NS, 'chart': chart_values})
    expect(f, 'controller: POSTed spec', {k: plain.get(k) for k in ('upgradePolicy', 'controller', 'chart')},
           {'upgradePolicy': 'Manual', 'controller': {'resyncInterval': '4h'}, 'chart': chart_values})
    expect(f, 'controller: the projected write carries the same choice',
           {k: projected.get(k) for k in ('upgradePolicy', 'controller')}, {'upgradePolicy': 'Manual', 'controller': {'resyncInterval': '4h'}})
    expect(f, 'controller: pre-filled as it is sent', {k: out['initialValues'].get(k) for k in ('upgradePolicy', 'controller')},
           {'upgradePolicy': 'Manual', 'controller': {'resyncInterval': '4h'}})
    schema = out['schemaSpec']
    expect(f, 'controller: policy and resync are up front', [('upgradePolicy' in schema['required']), ('controller' in schema['required']),
                                                             schema['properties']['controller'].get('required')], [True, True, ['resyncInterval']])
    expect(f, 'controller: the policy field defaults to Manual', schema['properties']['upgradePolicy'].get('default'), 'Manual')
    for needle in ('Manual', 'approve the upgrade', 'moves all of them at once', 'Automatic moves every instance'):
        if needle not in schema['properties']['upgradePolicy'].get('description', ''):
            f.append(f'controller policy help lacks {needle!r}')
    pol = schema['properties']['upgradePolicy']
    expect(f, 'controller: the policy help is keyed and never tells a person to annotate an instance (the annotation is read on the DEFINITION)',
           (pol.get('titleKey'), pol.get('descriptionKey'), 'annotate' in pol.get('description', '')),
           ('app.marketplace.install.field-upgrade-policy', 'app.marketplace.install.field-upgrade-policy-description-controller', False))
    expect(f, 'the three values of the policy are shown by catalog key, the posted value stays the raw one',
           [(o['value'], o['labelKey']) for o in out['optionLabels'][0]['options']],
           [('Automatic', 'app.marketplace.install.policy-automatic'), ('Manual', 'app.marketplace.install.policy-manual'), ('Paused', 'app.marketplace.install.policy-paused')])
    resync_help = schema['properties']['controller']['properties']['resyncInterval'].get('description', '')
    for needle in ('can stay for up to four hours', 'edited or deleted by hand'):
        if needle not in resync_help:
            f.append(f'controller resync help lacks {needle!r}')
    if 'every change arrives' in resync_help:
        f.append('controller resync help still claims every change arrives as a watch event')
    # What the person sets wins.
    _, (plain, _) = submit(resp, 'petstore', {'name': 'petstore', 'namespace': NS, 'chart': chart_values,
                                              'upgradePolicy': 'Paused', 'controller': {'resyncInterval': '30m', 'workers': 2}})
    expect(f, 'controller: the person\'s values win', {k: plain.get(k) for k in ('upgradePolicy', 'controller')},
           {'upgradePolicy': 'Paused', 'controller': {'resyncInterval': '30m', 'workers': 2}})
    # Blueprints and page sets: Automatic, written out; no resync.
    for name in ('my-bp', 'pages-a', 'aws-ec2-instance'):
        out, (plain, projected) = submit(resp, name, {'name': name, 'namespace': NS, 'chart': {'url': 'x', 'version': '1.0.0'}})
        expect(f, f'{name}: POSTed policy and resync', [plain.get('upgradePolicy'), plain.get('controller'), projected.get('upgradePolicy')],
               ['Automatic', None, 'Automatic'])
        expect(f, f'{name}: no controller section required', 'controller' in out['schemaSpec']['required'], False)
        policy_help = out['schemaSpec']['properties']['upgradePolicy'].get('description', '')
        if 'Automatic: every instance moves to a new version' not in policy_help:
            f.append(f'{name}: policy help does not explain Automatic')
        if 'this blueprint' in policy_help:
            f.append(f'{name}: policy help names a blueprint (page sets and index charts read it too)')
    # A CompositionDefinition CRD that predates both fields: nothing is added.
    out, (plain, _) = submit(old_crd, 'petstore', {'name': 'petstore', 'namespace': NS, 'chart': chart_values})
    expect(f, 'older CRD: neither key is sent', [plain.get('upgradePolicy'), plain.get('controller'), out['specBase']], [None, None, {}])
    return f


def check_create_form_says_when_the_blueprint_is_not_registered_yet(chart):
    """The create form (/blueprints/<ns>/<name>/create) right after an Install, before core-provider
    has generated the kind: the CompositionDefinition has no status.apiVersion yet. That used to fail
    the whole widget (`split cannot be applied to: null`, and on the demo cluster ~1,500 lines an hour from
    the background prewarm, which resolves it with no blueprint named). It must resolve, and say the
    blueprint is still being registered — and, once registered, render the chart's fields."""
    f = []
    extras = {'name': 'my-bp', 'namespace': NS, 'username': 'admin'}
    cd = {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
          'metadata': {'name': 'my-bp', 'namespace': NS}}
    registered = {**cd, 'status': {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'MyBp', 'resource': 'mybps'}}
    crd = {'spec': {'versions': [{'name': 'v0-1-0', 'schema': {'openAPIV3Schema': {'properties': {'spec': {
        'type': 'object', 'properties': {'replicas': {'type': 'integer', 'title': 'Replicas'}}}}}}}]}}
    schema_cm = {'data': {'values.schema.json': json.dumps({'type': 'object', 'properties': {'replicas': {'type': 'integer', 'title': 'Replicas'}}})}}
    namespaces = {'items': [{'metadata': {'name': NS}}]}

    def create(label, responses, extras=extras):
        out = resolve(chart, 'blueprint-formdef', responses, extras)
        return out, resolved_widget(chart, 'Form', 'blueprint-create', out, extras, f'blueprint-create ({label})')

    NOT_THERE = 'ERROR:the server could not find the requested resource'   # a 404: the kind is not generated yet
    not_ready = {
        'no status yet': {'compdef': cd, 'jsonschema': NOT_THERE, 'crd': NOT_THERE, 'namespaces': namespaces},
        'no status, core-provider says why': {'compdef': {**cd, 'status': {'conditions': [
            {'type': 'Ready', 'status': 'False', 'reason': 'ReconcileError', 'message': 'chart not found: oci://x/my-bp:0.1.0'}]}},
            'jsonschema': NOT_THERE, 'crd': NOT_THERE, 'namespaces': namespaces},
        'status, CRD not served yet': {'compdef': registered, 'jsonschema': NOT_THERE, 'crd': NOT_THERE, 'namespaces': namespaces},
        'no blueprint named (prewarm)': {'compdef': {'apiVersion': 'v1', 'kind': 'List', 'items': []},
                                         'jsonschema': NOT_THERE, 'crd': NOT_THERE, 'namespaces': namespaces},
    }
    for label, responses in not_ready.items():
        out, doc = create(label, responses, extras if 'prewarm' not in label else {'username': 'admin'})
        schema = doc['spec']['widgetData']['schema']
        expect(f, f'{label}: says it is being registered', schema.get('title'), 'This blueprint is still being registered')
        expect(f, f'{label}: no fields to fill', schema.get('properties'), None)
        expect(f, f'{label}: the registering words are keyed', (schema.get('titleKey'), schema.get('descriptionKey'), schema.get('descriptionParams')),
               ('app.blueprints.create.registering-title', 'app.blueprints.create.registering-why' if 'core-provider says why' in label else 'app.blueprints.create.registering',
                {'why': 'chart not found: oci://x/my-bp:0.1.0'} if 'core-provider says why' in label else {}))
        expect(f, f'{label}: resource refs are strings', [out['apiVersion'], out['resource']], ['', ''])
    # A READ THAT FAILED IS NOT "STILL BEING REGISTERED": neither source resolved because a read was refused or failed, so the form says it
    # could not be read (the control above, both "not there", is the registering sentence).
    for label, responses, want in (
            ('both refused', {'compdef': registered, 'jsonschema': 'ERROR', 'crd': 'ERROR', 'namespaces': namespaces}, 'Your role cannot read'),
            ('schema refused, CRD not there', {'compdef': registered, 'jsonschema': 'ERROR', 'crd': NOT_THERE, 'namespaces': namespaces}, 'Your role cannot read'),
            ('schema timed out, CRD not there', {'compdef': registered, 'jsonschema': 'ERROR:context deadline exceeded', 'crd': NOT_THERE, 'namespaces': namespaces}, 'could not be read right now')):
        out, doc = create(label, responses)
        schema = doc['spec']['widgetData']['schema']
        expect(f, f'{label}: says the form could not be read, not that it is being registered', (schema.get('title'), want in schema.get('description', ''), schema.get('properties')),
               ("This blueprint\u2019s form could not be read", True, None))
        expect(f, f'{label}: the words are keyed (the Italian page says them in Italian)', (schema.get('titleKey'), schema.get('descriptionKey')),
               ('app.blueprints.create.unread-title', 'app.blueprints.create.unread-denied' if want.startswith('Your role') else 'app.blueprints.create.unread-failed'))
    out, doc = create('CRD refused, schema read', {'compdef': registered, 'jsonschema': schema_cm, 'crd': 'ERROR', 'namespaces': namespaces})
    expect(f, 'a CRD a tenant cannot read, with the schema ConfigMap read: the form, built from the ConfigMap as before', ('replicas' in doc['spec']['widgetData']['stringSchema'], out['resource']),
           (True, 'mybps'))
    out, _ = create('core-provider says why', not_ready['no status, core-provider says why'])
    expect(f, 'the reason core-provider gives is shown', 'chart not found' in out['schemaSpec']['description'], True)

    out, doc = create('registered, no values.schema.json', {'compdef': registered, 'jsonschema': 'ERROR', 'crd': crd, 'namespaces': namespaces})
    expect(f, 'registered without a jsonschema ConfigMap: stringSchema is "" (the CRD wants a string)', doc['spec']['widgetData']['stringSchema'], '')
    out, doc = create('registered', {'compdef': registered, 'jsonschema': schema_cm, 'crd': crd, 'namespaces': namespaces})
    schema = doc['spec']['widgetData']['schema']
    expect(f, 'registered: the chart\'s fields', sorted(schema['properties']), ['__composition_name__', '__composition_namespace__', 'replicas'])
    expect(f, 'registered: the kind it creates', [out['apiVersion'], out['resource']], ['composition.krateo.io/v0-1-0', 'mybps'])
    return f


def option_refs(chart, kind, name, ra_output):
    """The GET refs a form's options iterator (resourcesRefsTemplate) makes from its RA's output."""
    refs = []
    for entry in chart.get(kind, name)['spec'].get('resourcesRefsTemplate') or []:
        iterator = (entry.get('iterator') or '').strip()
        if not iterator:
            continue
        for item in jq(iterator[2:-1], ra_output) or []:
            refs.append({k: (jq(v.strip()[2:-1], item) if isinstance(v, str) and v.strip().startswith('${') else v)
                         for k, v in entry['template'].items()})
    return refs


def check_create_form_loads_field_options(chart):
    """A blueprint field with `x-krateo-options` (frontend widgets/Form/fieldOptions.ts) names its
    options RESTAction by `ref`; the create form must carry one GET ref per source so snowplow
    resolves the path and `allowed`. The raw schema is spliced, never re-emitted, and a schema whose
    `if` (or any nested `properties`) comes BEFORE its top-level `properties` must still get the
    identity fields at the top level. With no jsonschema ConfigMap the form says what it lost."""
    f = []
    extras = {'name': 'my-bp', 'namespace': 'team-bp', 'username': 'admin'}
    registered = {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
                  'metadata': {'name': 'my-bp', 'namespace': 'team-bp'},
                  'status': {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'MyBp', 'resource': 'mybps'}}
    crd = {'spec': {'versions': [{'name': 'v0-1-0', 'schema': {'openAPIV3Schema': {'properties': {'spec': {
        'type': 'object', 'properties': {'region': {'type': 'string'}}}}}}}]}}
    namespaces = {'items': [{'metadata': {'name': 'team-bp'}}]}
    raw = (
        '{\n  "$schema": "http://json-schema.org/draft-07/schema#",\n'
        '  "description": "a \\"properties\\": { trap in a string",\n'
        '  "if": { "properties": { "tier": { "const": "gold" } } },\n'
        '  "then": { "required": ["zone"] },\n'
        '  "properties"  :  {\n'
        '    "region": { "type": "string", "x-krateo-options": { "ref": "regions" } },\n'
        '    "zone": { "type": "string", "x-krateo-options": { "ref": "krateo-system/form-options-namespaces", "closed": true } },\n'
        '    "nested": { "type": "object", "properties": { "again": { "type": "string", "x-krateo-options": { "ref": " regions " } } } },\n'
        '    "bad": { "type": "string", "x-krateo-options": { "ref": "Not A Name!" } },\n'
        '    "owner": { "type": "string", "x-krateo-options": { "ref": "users", "search": { "param": "q", "minChars": 2 }, "fallback": "manual" } },\n'
        '    "hosts": { "type": "array", "items": { "type": "object", "properties": {\n'
        '      "cell": { "type": "string", "x-krateo-options": { "ref": "cells", "closed": true, "dependsOn": { "field": "/region", "param": "region" } } },\n'
        '      "rack": { "type": "string", "x-krateo-options": { "ref": "racks", "dependsOn": { "field": "cell", "param": "cell" } } } } } },\n'
        '    "items": { "type": "object", "properties": { "properties": { "type": "string", "x-krateo-options": { "ref": "odd" } } } },\n'
        '    "tier": { "type": "string" }\n'
        '  },\n'
        '  "required": ["region"]\n}\n')

    def create(label, schema_text):
        responses = {'compdef': registered, 'crd': crd, 'namespaces': namespaces,
                     'jsonschema': 'ERROR' if schema_text is None else {'data': {'values.schema.json': schema_text}}}
        out = resolve(chart, 'blueprint-formdef', responses, extras)
        return out, resolved_widget(chart, 'Form', 'blueprint-create', out, extras, f'blueprint-create ({label})')

    out, doc = create('options', raw)
    schema = json.loads(doc['spec']['widgetData']['stringSchema'])
    expect(f, 'identity fields at the TOP level, before the blueprint\'s own, in order',
           list(schema['properties']), ['__composition_name__', '__composition_namespace__', 'region', 'zone', 'nested', 'bad', 'owner', 'hosts', 'items', 'tier'])
    expect(f, 'the `if` that precedes `properties` is untouched', schema['if'], {'properties': {'tier': {'const': 'gold'}}})
    expect(f, 'identity fields are required, then the blueprint\'s own', schema['required'], ['__composition_name__', '__composition_namespace__', 'region'])
    local = lambda name: {'id': name, 'name': name, 'namespace': 'team-bp'}
    expect(f, 'one ref per distinct source; a bare name lives in the blueprint namespace; a non-name is dropped',
           out['optionRefs'], [local('cells'),
                               {'id': 'krateo-system/form-options-namespaces', 'name': 'form-options-namespaces', 'namespace': 'krateo-system'},
                               local('odd'), local('racks'), local('regions'), local('users')])
    expect(f, 'the form gets a GET ref per source', [r['id'] for r in option_refs(chart, 'Form', 'blueprint-create', out)],
           ['cells', 'krateo-system/form-options-namespaces', 'odd', 'racks', 'regions', 'users'])
    expect(f, 'a ConfigMap schema carries no CRD-fallback notice', doc['spec']['widgetData'].get('notice'), '')
    # THE LISTS ARE WHAT WORKS: since frontend 1.8.18 the Form ignores the schema keyword, so a ref
    # without an entry here renders a plain input with no error.
    wd = doc['spec']['widgetData']
    by_name = lambda entries: {e['name']: e for e in entries}
    auto = by_name(wd['autocomplete'])
    expect(f, 'every plain source gets an autocomplete entry, and a bad ref gets none', sorted(auto),
           ['items.properties', 'nested.again', 'owner', 'region', 'zone'])
    expect(f, 'an open source stays open, written explicitly because the lists default differently',
           auto['region'], {'name': 'region', 'resourceRefId': 'regions', 'closed': False})
    expect(f, 'search and fallback survive the translation', auto['owner'],
           {'name': 'owner', 'resourceRefId': 'users', 'closed': False, 'fallback': 'manual',
            'extra': {'key': 'q'}, 'minChars': 2})
    expect(f, 'fields named like keywords are walked by position', auto['items.properties']['resourceRefId'], 'odd')
    deps = by_name(wd['dependencies'])
    expect(f, 'an absolute dependsOn is read from the root', deps['hosts.cell'],
           {'name': 'hosts.cell', 'resourceRefId': 'cells', 'closed': True,
            'dependsOn': {'name': 'region'}, 'extra': {'key': 'region'}})
    expect(f, 'a relative dependsOn stays inside the list row', deps['hosts.rack']['dependsOn'], {'name': 'hosts.cell'})

    out, doc = create('no fields yet', '{"type": "object", "properties": {}}')
    schema = json.loads(doc['spec']['widgetData']['stringSchema'])
    expect(f, 'a schema with `properties: {}` still parses, with the identity fields', list(schema['properties']),
           ['__composition_name__', '__composition_namespace__'])
    expect(f, 'no sources, no refs', option_refs(chart, 'Form', 'blueprint-create', out), [])

    out, doc = create('no ConfigMap', None)
    expect(f, 'CRD fallback: the form says field order and runtime options are lost, in a notice named by its key',
           [(n.get('titleKey'), 'options a field loads at runtime are not available' in n.get('title', '')) for n in doc['spec']['widgetData'].get('notices', [])
            if n.get('titleKey') == 'app.blueprints.create.notice-crd-fallback'], [('app.blueprints.create.notice-crd-fallback', True)])
    expect(f, 'CRD fallback: no option refs (the CRD has no x-krateo-* keys)', out['optionRefs'], [])
    return f


def check_create_form_requires_what_the_blueprint_flags(chart):
    """`x-krateo-required-on-create: true` on a top-level property (docs/form-options.md): the create
    form lists the field as required, so it shows up front with the required mark and is validated
    before anything is sent. Both schema sources: the raw ConfigMap schema (stringSchema), and the
    CRD fallback (schemaSpec), where only the raw schema carries the flag because the CRD drops
    x-krateo-* keys. Only `true` counts, only on a top-level property, and nothing is required twice.
    (The edit form ignores it: scripts/test-composition-editdef.py.)"""
    f = []
    extras = {'name': 'my-bp', 'namespace': 'team-bp', 'username': 'admin'}
    registered = {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
                  'metadata': {'name': 'my-bp', 'namespace': 'team-bp'},
                  'status': {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'MyBp', 'resource': 'mybps'}}
    flag = 'x-krateo-required-on-create'
    crd_props = {k: {'type': 'string'} for k in ('datastore', 'region', 'replicas', 'tier', 'text', 'nested')}
    crd = {'spec': {'versions': [{'name': 'v0-1-0', 'schema': {'openAPIV3Schema': {'properties': {'spec': {
        'type': 'object', 'required': ['replicas'], 'properties': crd_props}}}}}]}}
    namespaces = {'items': [{'metadata': {'name': 'team-bp'}}]}
    ids = ['__composition_name__', '__composition_namespace__']

    def schema_text(flags, required=('replicas',)):
        props = {'datastore': {'type': 'string'}, 'region': {'type': 'string'}, 'replicas': {'type': 'integer'},
                 'tier': {'type': 'string'}, 'text': {'type': 'string'},
                 'nested': {'type': 'object', 'properties': {'inner': {'type': 'string', flag: True}}}}
        for key, value in flags.items():
            props[key][flag] = value
        return json.dumps({'type': 'object', 'properties': props, 'required': list(required)}, indent=2)

    def create(label, text):
        out = resolve(chart, 'blueprint-formdef',
                      {'compdef': registered, 'crd': crd, 'namespaces': namespaces,
                       'jsonschema': 'ERROR' if text is None else {'data': {'values.schema.json': text}}}, extras)
        resolved_widget(chart, 'Form', 'blueprint-create', out, extras, f'blueprint-create ({label})')
        return out

    out = create('flagged', schema_text({'datastore': True}))
    expect(f, 'flagged: required on create, after the schema\'s own required',
           json.loads(out['stringSchema'])['required'], ids + ['replicas', 'datastore'])
    expect(f, 'flagged, CRD fallback: required too (the flag comes from the raw schema)',
           out['schemaSpec']['required'], ids + ['replicas', 'datastore'])
    expect(f, 'flagged: the field itself is untouched', json.loads(out['stringSchema'])['properties']['datastore'],
           {'type': 'string', flag: True})

    out = create('unflagged', schema_text({}))
    expect(f, 'unflagged: required is unchanged', json.loads(out['stringSchema'])['required'], ids + ['replicas'])
    expect(f, 'unflagged, CRD fallback: unchanged', out['schemaSpec']['required'], ids + ['replicas'])

    out = create('only true counts', schema_text({'datastore': False, 'region': 'true', 'tier': 1}))
    expect(f, 'false, "true" and 1 do not require', json.loads(out['stringSchema'])['required'], ids + ['replicas'])
    expect(f, 'a flag on a nested property is not a top-level field',
           json.loads(create('nested', schema_text({}))['stringSchema'])['required'], ids + ['replicas'])

    out = create('twice', schema_text({'replicas': True, 'datastore': True, 'region': True}, required=('replicas', 'tier')))
    expect(f, 'already required: listed once; the flagged follow, in schema order',
           json.loads(out['stringSchema'])['required'], ids + ['replicas', 'tier', 'datastore', 'region'])
    expect(f, 'already required, CRD fallback: once too', out['schemaSpec']['required'],
           ids + ['replicas', 'datastore', 'region'])

    crd_without = {'spec': {'versions': [{'name': 'v0-1-0', 'schema': {'openAPIV3Schema': {'properties': {'spec': {
        'type': 'object', 'properties': {'replicas': {'type': 'integer'}}}}}}}]}}
    out = resolve(chart, 'blueprint-formdef', {'compdef': registered, 'crd': crd_without, 'namespaces': namespaces,
                                               'jsonschema': {'data': {'values.schema.json': schema_text({'datastore': True})}}}, extras)
    expect(f, 'CRD fallback never requires a field the CRD does not have', out['schemaSpec']['required'], ids)

    out = create('no ConfigMap', None)
    expect(f, 'no ConfigMap: nothing carries the flag, so the CRD\'s own required stands',
           out['schemaSpec']['required'], ids + ['replicas'])
    return f


def create_ref(chart, kind, name, ra_output, extras):
    """The form's NON-iterated resourcesRefsTemplate entry — its create target — as snowplow renders
    it: each `${ … }` field over the RA output with the request extras folded in UNDERNEATH
    (snowplow mergeExtras: the apiRef result wins every key it carries)."""
    entries = [e for e in chart.get(kind, name)['spec'].get('resourcesRefsTemplate') or []
               if not (e.get('iterator') or '').strip()]
    assert len(entries) == 1, f'{kind} {name}: expected one non-iterated ref template, got {len(entries)}'
    data = dict(extras)
    data.update(ra_output)
    return {k: (jq(v.strip()[2:-1], data) if isinstance(v, str) and v.strip().startswith('${') else v)
            for k, v in entries[0]['template'].items()}


def check_create_ref_names_a_namespace_the_user_can_create_in(chart):
    """The create POST ref must name a namespace the CALLER can create in, or snowplow drops it and
    the button sends nothing ("Cannot find resources refs for resource ref with ID
    create-composition"). The ref used `.namespace`, which the formdef never emits, so it fell
    through to the route's blueprint namespace: fine for an admin, a dropped ref for a tenant whose
    blueprints live in a namespace they can only read. `namespaces` here is the userAccessFilter
    output — the namespaces where the caller can `create` this kind."""
    f = []
    bp_ns = 'krateo-blueprints'
    registered = {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
                  'metadata': {'name': 'my-bp', 'namespace': bp_ns},
                  'status': {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'MyBp', 'resource': 'mybps'}}
    schema_cm = {'data': {'values.schema.json': json.dumps({'type': 'object', 'properties': {'replicas': {'type': 'integer'}}})}}
    allowed = lambda *names: {'items': [{'metadata': {'name': n}} for n in names]}

    def create(label, username, namespaces, compdef=registered):
        extras = {'name': 'my-bp', 'namespace': bp_ns, 'username': username}
        out = resolve(chart, 'blueprint-formdef',
                      {'compdef': compdef, 'jsonschema': schema_cm, 'crd': 'ERROR', 'namespaces': namespaces}, extras)
        resolved_widget(chart, 'Form', 'blueprint-create', out, extras, f'blueprint-create ({label})')
        return out, create_ref(chart, 'Form', 'blueprint-create', out, extras)

    for label, username, namespaces, want in [
            ('tenant, create only in its own namespace', 'tenant-a', allowed('team-a'), 'team-a'),
            ('admin, create in the blueprint namespace too', 'admin', allowed('krateo-system', bp_ns, 'team-a'), bp_ns)]:
        out, ref = create(label, username, namespaces)
        expect(f, f'{label}: the formdef names the create namespace', out.get('createNamespace'), want)
        expect(f, f'{label}: the create ref POSTs into that namespace',
               {k: ref.get(k) for k in ('id', 'apiVersion', 'resource', 'namespace', 'verb')},
               {'id': 'create-composition', 'apiVersion': 'composition.krateo.io/v0-1-0', 'resource': 'mybps',
                'namespace': want, 'verb': 'POST'})
        picker = json.loads(out['stringSchema'])['properties']['__composition_namespace__']
        # One allowed namespace starts the picker; several, with nothing chosen at the top, do not (the person chooses),
        # while the ref still names one the caller can create in.
        expect(f, f'{label}: the picker starts with the namespace only when there is one to start with', picker.get('default'),
               want if len(namespaces['items']) == 1 else None)

    # Nowhere to create: no namespace to name, so no ref namespace either (the form says so and is
    # submit disabled: check_create_form_without_a_namespace).
    out, ref = create('can create nowhere', 'tenant-b', allowed())
    expect(f, 'can create nowhere: no namespace is guessed for the ref', ref.get('namespace'), '')

    out, ref = create('not registered', 'tenant-a', allowed('team-a'),
                      compdef={k: v for k, v in registered.items() if k != 'status'})
    expect(f, 'not registered: no create namespace (no form, no target)', out.get('createNamespace'), '')
    return f


def check_create_form_without_a_namespace(chart):
    """A caller who may create the blueprint in NO namespace (`namespaces`, the userAccessFilter output,
    is empty) used to be offered [blueprint namespace]: one that may not exist, or may refuse the
    create. The form now offers none, says so in an info notice, and cannot be submitted: the Form's
    `submitDisabled` disables the primary button. A caller with namespaces is unchanged."""
    f = []
    bp_ns = 'krateo-blueprints'
    extras = {'name': 'my-bp', 'namespace': bp_ns, 'username': 'tenant-b'}
    registered = {'apiVersion': 'core.krateo.io/v1alpha1', 'kind': 'CompositionDefinition',
                  'metadata': {'name': 'my-bp', 'namespace': bp_ns},
                  'status': {'apiVersion': 'composition.krateo.io/v0-1-0', 'kind': 'MyBp', 'resource': 'mybps'}}
    schema_cm = {'data': {'values.schema.json': json.dumps({'type': 'object', 'properties': {'replicas': {'type': 'integer'}}})}}
    crd = {'spec': {'versions': [{'name': 'v0-1-0', 'schema': {'openAPIV3Schema': {'properties': {'spec': {
        'type': 'object', 'properties': {'replicas': {'type': 'integer'}}}}}}}]}}
    notice = [{'title': 'You can’t create this blueprint in any namespace yet.', 'titleKey': 'app.blueprints.create.namespace-none-title',
               'paragraphs': [{'text': 'Ask an administrator of your tenant for access, or the platform team if you don’t have one.',
                               'textKey': 'app.blueprints.create.namespace-none'}]}]

    def create(label, names):
        out = resolve(chart, 'blueprint-formdef',
                      {'compdef': registered, 'jsonschema': schema_cm, 'crd': crd,
                       'namespaces': {'items': [{'metadata': {'name': n}} for n in names]}}, extras)
        return out, resolved_widget(chart, 'Form', 'blueprint-create', out, extras, f'blueprint-create ({label})')['spec']['widgetData']

    out, wd = create('no namespace', [])
    for where, picker in (('stringSchema', json.loads(out['stringSchema'])['properties']['__composition_namespace__']),
                          ('schemaSpec', out['schemaSpec']['properties']['__composition_namespace__'])):
        expect(f, f'no namespace: {where} offers no option and no default (not the blueprint namespace)',
               [picker.get('enum'), 'default' in picker], [[], False])
    expect(f, 'no namespace: the info notice says so', wd['notices'], notice)
    expect(f, 'no namespace: no create namespace', out['createNamespace'], '')
    expect(f, 'no namespace: the primary button is disabled, the fields stay editable',
           [wd.get('submitDisabled'), wd.get('disabled')], [True, None])

    out, wd = create('one namespace', ['team-a'])
    picker = json.loads(out['stringSchema'])['properties']['__composition_namespace__']
    expect(f, 'with a namespace: the picker is unchanged', [picker['enum'], picker['default']], [['team-a'], 'team-a'])
    expect(f, 'with a namespace: no notice, submit enabled', [wd['notices'], wd.get('submitDisabled')],
           [[], False])
    out, wd = create('admin', ['krateo-system', bp_ns, 'team-a'])
    picker = json.loads(out['stringSchema'])['properties']['__composition_namespace__']
    expect(f, 'with several and nothing chosen: no start value', [picker['enum'], picker.get('default')],
           [['krateo-system', bp_ns, 'team-a'], None])
    return f


def check_marketplace_detail_resolves_without_a_name(chart):
    """The marketplace detail RESTAction behind /marketplace/<name> and the Install page header. The
    background prewarm resolves it with no ?extras.name, and `.entries[null]` raised "expected a
    string for object key but got: null" — every widget on it failed, ~670 an hour on the demo cluster.
    With no name it must resolve (found: false); with a name, exactly as before. Every widget on it
    is recorded for the CRD validation, in both cases."""
    f = []
    index = {'entries': {'my-bp': [{'name': 'my-bp', 'version': '0.2.0', 'description': 'A blueprint',
                                     'urls': ['oci://ghcr.io/krateo-blueprints/charts/my-bp'],
                                     'annotations': {'krateo.io/category': 'blueprint'}}]}}
    responses = {'catalog': {'data': {'blueprints-index.json': json.dumps(index)}},
                 'compdefs': {'items': [{'metadata': {'name': 'my-bp', 'namespace': NS}, 'spec': {'chart': {'version': '0.1.0', 'url': 'oci://ghcr.io/krateo-blueprints/charts/my-bp'}}}]}}
    widgets = [('Button', 'marketplace-detail-action'), ('Descriptions', 'descriptions-marketplace-detail-about'),
               ('PageHeader', 'blueprint-install-page-header'), ('PageHeader', 'marketplace-detail-page-header'),
               ('Paragraph', 'marketplace-detail-description'), ('Paragraph', 'marketplace-detail-installed'),
               ('Listy', 'list-marketplace-detail-versions'), ('Listy', 'list-marketplace-detail-compositions'), ('Button', 'marketplace-detail-update')]
    for label, extras in (('no name (prewarm)', {}), ('named', {'name': 'my-bp'})):
        out = resolve(chart, 'marketplace-detail', responses, extras)
        for kind, name in widgets:
            resolved_widget(chart, kind, name, out, extras, f'{name} ({label})')
        if label == 'named':
            expect(f, 'named: found', out['found'], True)
            expect(f, 'named: installed, at the installed version', [out['installed'], out['installedVersion']], [True, '0.1.0'])
        else:
            expect(f, 'no name: not found, and nothing installed', [out['found'], out['installed']], [False, False])
    # ONE rule for installed (portal.marketplaceInstalledDefs): chart identity, not the CD's name. A CD named
    # my-bp installed from another chart is not an install of the catalog's my-bp; the same chart installed
    # under another CD name is, and Configure opens that CD.
    foreign = dict(responses, compdefs={'items': [{'metadata': {'name': 'my-bp', 'namespace': NS},
                                                   'spec': {'chart': {'version': '0.1.0', 'url': 'oci://ghcr.io/elsewhere/charts/other'}}}]})
    out = resolve(chart, 'marketplace-detail', foreign, {'name': 'my-bp'})
    expect(f, 'named: a same-named CD of a foreign chart is not an install', [out['installed'], out['installedVersion']], [False, ''])
    renamed = dict(responses, compdefs={'items': [{'metadata': {'name': 'my-bp-prod', 'namespace': NS},
                                                   'spec': {'chart': {'version': '0.1.0', 'url': 'oci://ghcr.io/krateo-blueprints/charts/my-bp'}}}]})
    out = resolve(chart, 'marketplace-detail', renamed, {'name': 'my-bp'})
    expect(f, 'named: the chart installed under another CD name is an install, and names that CD',
           [out['installed'], out['installedName']], [True, 'my-bp-prod'])
    return f


def check_render_draft_reads_the_chart_from_its_configmap(chart):
    """blueprint-render-draft: the composer's Preview writes the chart into the preview sandbox as a
    ConfigMap and renders it BY NAME — a chart in ?extras rides the URL, and the gateway refuses an
    HTTP/2 request whose headers pass 16 KB (431 for a 12 KB chart). The render body must be the
    ConfigMap's chart.json, narrowed to what /render reads; every way of having no chart must be a
    sentence, never a render of nothing."""
    f = []
    ra = chart.get('RESTAction', 'blueprint-render-draft')
    render_step = [s for s in ra['spec']['api'] if s['name'] == 'render'][0]
    payload = render_step['payload'].strip()
    expect(f, 'the payload is one ${ } program', payload.startswith('${') and payload.endswith('}'), True)
    files = {'Chart.yaml': 'apiVersion: v2\nname: big\nversion: 0.1.0\n',
             'values.schema.json': json.dumps({'type': 'object', 'properties': {f'p{i}': {'type': 'string', 'title': 'x' * 200} for i in range(80)}})}
    stubs = [{'apiVersion': 'v1', 'kind': 'ConfigMap', 'object': {}}]
    cm = {'data': {'chart.json': json.dumps({'rawTemplates': files, 'values': {'a': 1}, 'lookupStubs': stubs, 'ignored': True})}}
    body = json.loads(jq(payload[2:-1], {'draft': cm}))
    expect(f, 'the body is the chart, its values and its stand-ins — nothing else', body,
           {'rawTemplates': files, 'values': {'a': 1}, 'lookupStubs': stubs})
    expect(f, 'a chart far past the 16 KB URL limit travels whole', len(files['values.schema.json']) > 16000, True)
    named = {'namespace': 'krateo-preview', 'name': 'bp-preview-big-x1'}
    out = resolve(chart, 'blueprint-render-draft', {'draft': cm, 'render': {'objects': [{'kind': 'Deployment', 'name': 'r-app', 'yaml': 'kind: Deployment\n'}],
                                                                          'lookups': [{'apiVersion': 'v1', 'kind': 'ConfigMap', 'namespace': 'ns', 'name': 'c', 'stubbed': True}]}}, named)
    expect(f, 'rendered: the objects', [o['kind'] for o in out['objects']], ['Deployment'])
    expect(f, 'rendered: the lookups report rides along', len(out.get('lookups', [])), 1)
    expect(f, 'rendered: no error', 'error' in out, False)
    for label, responses, extras, says in (
            ('no draft named', {}, {}, 'no draft named'),
            ('the ConfigMap could not be read', {'draft': 'ERROR', 'render': 'ERROR'}, named, 'could not be read'),
            ('a ConfigMap with no chart', {'draft': {'data': {}}, 'render': {'error': 'chart: one of url, files or rawTemplates is required'}}, named, 'holds no chart')):
        out = resolve(chart, 'blueprint-render-draft', responses, extras)
        expect(f, f'{label}: says so', says in (out.get('error') or ''), True)
        expect(f, f'{label}: renders nothing', out['objects'], [])
    return f


def check_review_proposals_are_not_builder_publishes(chart):
    """A nightly-review proposal rides the builder-publish chain with krateo.io/builder: review. It is
    not a builder's publish, so the builders' change-request feed must not list it — while a
    blueprint publish in the same response still is listed."""
    f = []
    resp = responses(prs('open'))
    review = [local_resource('publish-nightly-0928', 'review', 'proposals/0928.md', path='/docs')]
    resp['publishes'] = {'items': LOCAL_RESOURCES + review}
    names = [r.get('name') for r in rows(chart, 'builder-prs', resp)]
    expect(f, 'review publish is not a builder row', 'publish-nightly-0928' in names, False)
    expect(f, 'a blueprint publish still is', 'publish-my-bp' in names, True)
    return f


def draft_owner(username):
    """The frontend kernel's draftOwner (ui/src/components/Autopilot/draftRecord.ts), ported line
    for line, so the RA's jq is held to the browser's sanitizer rather than to itself."""
    cleaned = re.sub(r'[^a-z0-9-]+', '-', (username or '').lower())
    cleaned = re.sub(r'^-+|-+$', '', cleaned)[:40]
    cleaned = re.sub(r'-+$', '', cleaned)
    return cleaned or 'unknown'


def draft_record(kind, owner, name, updated, state='open', previewed=False, thread=None, publish=None, files=None):
    """A draft record ConfigMap as draftRecordConfigMap() writes it."""
    files = files if files is not None else (
        {'Chart.yaml': f'apiVersion: v2\nname: {name}\nversion: "0.2.0"\n', 'values.yaml': 'a: 1\n', 'templates/cm.yaml': 'kind: ConfigMap\n'}
        if kind in ('blueprint', 'controller') else {'page.yaml': 'kind: Flex\n', 'header.yaml': 'kind: PageHeader\n'})
    body = {'version': 1, 'kind': kind, 'name': name, 'files': files, 'updatedAt': updated, 'state': state}
    if thread:
        body['threadId'] = thread
    if publish:
        body['publish'] = publish
    return {'apiVersion': 'v1', 'kind': 'ConfigMap',
            'metadata': {'name': f'draft-{kind}-{owner}-{name}'[:63].rstrip('-'), 'namespace': 'krateo-preview',
                         'creationTimestamp': '2026-09-01T00:00:00Z',
                         'labels': {'krateo.io/purpose': 'draft-record', 'krateo.io/draft-owner': owner,
                                    'krateo.io/draft-kind': kind, 'krateo.io/draft-state': state,
                                    'krateo.io/draft-previewed': 'true' if previewed else 'false'},
                         'annotations': {'krateo.io/draft-name': name, 'krateo.io/draft-updated-at': updated}},
            'data': {'draft.json': json.dumps(body)}}


MY_DRAFT_WIDGETS = [('Listy', f'my-drafts-{kind}{suffix}') for kind in ('blueprint', 'controller', 'page') for suffix in ('', '-published')] \
    + [('Card', 'blueprint-builder-drafts-card'), ('Card', 'controller-builder-drafts-card'), ('Card', 'portal-builder-drafts-card')]
MY_DRAFT_LISTS = [(kind, name) for kind, name in MY_DRAFT_WIDGETS if kind == 'Listy']


def listy_placeholders_resolve(f, chart, name, rows, label):
    """Every `{key}` the row template reads and every `${key}` a row action interpolates must be a
    key on each row: an unresolved one renders literally, or navigates to the literal braces."""
    wd = chart.get('Listy', name)['spec']['widgetData']
    keys = set(re.findall(r'\{(\w+)\}', json.dumps(wd.get('itemTemplate') or {})))
    for action in (wd.get('actions') or {}).get('navigate') or []:
        keys |= set(re.findall(r'\$\{(\w+)\}', action.get('path') or ''))
    for action in (wd.get('actions') or {}).get('rest') or []:
        for entry in action.get('payloadToOverride') or []:
            keys |= set(re.findall(r'\.json\.(\w+)', entry['value']))
    for row in rows:
        missing = sorted(k for k in keys if k not in row)
        expect(f, f'{label}: {name} rows carry every key the list reads', missing, [])


def check_my_drafts_are_the_callers_own(chart):
    """restaction.my-drafts behind "Your drafts" on /blueprint-builder and /portal-builder. The owner
    is the caller's server-injected username, sanitized exactly as the frontend kernel's draftOwner;
    another person's records, records owned by "unknown", and ConfigMaps that are not records never
    appear; the prewarm (no username, no extras, no response) resolves to no rows, never an error.
    Every widget on it is resolved and recorded for the CRD validation."""
    f = []
    me = 'Jordan.Lee@Example.com'
    owner = draft_owner(me)
    items = [
        draft_record('blueprint', owner, 'catalog-service', '2026-09-29T10:58:00Z', thread='thread-1'),
        draft_record('blueprint', owner, 'payments-api', '2026-09-28T17:42:00Z', previewed=True),
        draft_record('blueprint', owner, 'aws-vpc-network', '2026-09-26T09:10:00Z', state='published', previewed=True,
                     publish={'repo': 'krateo-blueprints/aws-vpc-network', 'prUrl': 'https://github.com/krateo-blueprints/aws-vpc-network/pull/1'}),
        draft_record('page', owner, 'service-catalog', '2026-09-29T10:50:00Z', previewed=True),
        draft_record('controller', owner, 'petstore', '2026-09-27T08:00:00Z', thread='thread-2'),
        # A kind no builder declares: nothing could resume it, so it is not listed.
        draft_record('widget', owner, 'orphan-kind', '2026-09-29T12:00:00Z'),
        draft_record('blueprint', 'alice', 'catalog-service', '2026-09-29T11:00:00Z'),
        draft_record('page', 'unknown', 'pod-sizing', '2026-09-24T18:49:00Z'),
        {'metadata': {'name': 'bp-preview-big-x1', 'labels': {'krateo.io/purpose': 'blueprint-render'}},
         'data': {'chart.json': '{}'}},
        {'metadata': {'name': 'kube-root-ca.crt'}, 'data': {'ca.crt': 'x'}},
    ]
    responses = {'records': {'items': items}}
    out = resolve(chart, 'my-drafts', responses, {'username': me})
    rows = out['items']
    expect(f, 'named: the owner is the kernel\'s draftOwner of the username', out['owner'], owner)
    expect(f, 'named: only my records, newest first', [r['recordName'] for r in rows],
           [f'draft-blueprint-{owner}-catalog-service', f'draft-page-{owner}-service-catalog',
            f'draft-blueprint-{owner}-payments-api', f'draft-controller-{owner}-petstore', f'draft-blueprint-{owner}-aws-vpc-network'])
    expect(f, 'named: another person\'s record with the same name is not mine',
           any('alice' in r['recordName'] for r in rows), False)
    by = {r['name'] + '/' + r['kind']: r for r in rows}
    expect(f, 'the three states say what the mockup says',
           [by['catalog-service/blueprint']['statusLabel'], by['payments-api/blueprint']['statusLabel'], by['aws-vpc-network/blueprint']['statusLabel']],
           ['Preview needed', 'Previewed · ready to publish', 'Published'])
    # The record knows it was published, never whether the change request merged since.
    expect(f, 'published never claims a merge state', [r['statusLabel'] for r in rows if 'merge' in r['statusLabel'].lower()], [])
    expect(f, 'started from: a thread, or by hand',
           [by['catalog-service/blueprint']['startedFrom'], by['payments-api/blueprint']['startedFrom']],
           ['Agentiko thread', 'Composed by hand'])
    expect(f, 'Resume opens each kind\'s composer on the record',
           [by['catalog-service/blueprint']['resumePath'], by['service-catalog/page']['resumePath'], by['petstore/controller']['resumePath']],
           [f'/blueprint-builder/compose?resume=draft-blueprint-{owner}-catalog-service',
            f'/portal-builder/compose?resume=draft-page-{owner}-service-catalog',
            f'/controller-builder/compose?resume=draft-controller-{owner}-petstore'])
    expect(f, 'published: the PR link rides along', by['aws-vpc-network/blueprint']['prUrl'],
           'https://github.com/krateo-blueprints/aws-vpc-network/pull/1')
    expect(f, 'the chart version and file count, from the tree', [by['payments-api/blueprint']['version'], by['payments-api/blueprint']['files']], ['0.2.0', 3])
    expect(f, 'the body itself is never returned', any('body' in r or 'data' in r or isinstance(r.get('files'), dict) for r in rows), False)
    # The filter is the owner and nothing else: a `kind` extra no longer narrows (nothing sends one, and each
    # page's widgets select their own kind), so asking for one changes neither the rows nor whose they are, and
    # a kind no builder declares (the orphan record) is still never listed.
    named = [r['recordName'] for r in rows]
    for asked in ('page', 'controller', 'widget'):
        got = resolve(chart, 'my-drafts', responses, {'username': me, 'kind': asked})['items']
        expect(f, f'a kind extra ({asked}) does not change the rows: still the caller\'s own, newest first',
               [r['recordName'] for r in got], named)
        expect(f, f'a kind extra ({asked}) never lists another owner or an undeclared kind',
               [r['recordName'] for r in got if 'alice' in r['recordName'] or r['kind'] == 'widget'], [])

    # The sanitizer, against the kernel, on names that exercise every step of it.
    for username in ('Jordan.Lee@Example.com', 'ADMIN', '--a__b--', 'x' * 39 + '-yyyy', 'élodie', 'cyberjoker'):
        got = resolve(chart, 'my-drafts', {'records': {'items': []}}, {'username': username})['owner']
        expect(f, f'owner of {username!r} matches the kernel', got, draft_owner(username))

    for label, resp, extras in (('no username (prewarm)', responses, {}),
                                ('no username, no response', {}, {}),
                                ('empty username', responses, {'username': ''}),
                                ('a username the sanitizer empties', responses, {'username': '!!!'}),
                                ('the sandbox could not be read', {'records': 'ERROR'}, {'username': me})):
        expect(f, f'{label}: no rows', resolve(chart, 'my-drafts', resp, extras)['items'], [])

    for kind, name in MY_DRAFT_WIDGETS:
        for label, ra_out in (('named', out), ('prewarm', resolve(chart, 'my-drafts', {}, {}))):
            doc = resolved_widget(chart, kind, name, ra_out, {}, f'{name} ({label})')
            if kind == 'Listy':
                listy_placeholders_resolve(f, chart, name, doc['spec']['widgetData']['dataSource'], label)
    rendered = {name: resolved_widget(chart, kind, name, out, {}, f'{name} (named, again)')['spec']['widgetData']
                for kind, name in MY_DRAFT_WIDGETS}
    expect(f, 'blueprint list: the open drafts, their meta line', [(r['name'], r['meta'], r['statusKey']) for r in rendered['my-drafts-blueprint']['dataSource']],
           [('catalog-service', '0.2.0 · 3 files · Agentiko thread', 'preview-needed'),
            ('payments-api', '0.2.0 · 3 files · Composed by hand', 'previewed')])
    expect(f, 'blueprint published list: the change request, named', [r['meta'] for r in rendered['my-drafts-blueprint-published']['dataSource']],
           ['0.2.0 · krateo-blueprints/aws-vpc-network #1 · follow it under All, above'])
    # An open list that is empty above a published one is hidden, not an antd "No data" box; with
    # nothing published it stays, as before. The published list hides when empty, always.
    published_only = {'owner': owner, 'items': [r for r in rows if r['state'] == 'published']}
    hidden = {name: resolved_widget(chart, 'Listy', name, published_only, {}, f'{name} (published only)')['spec']['widgetData'].get('hideWhenEmpty')
              for name in ('my-drafts-blueprint', 'my-drafts-controller', 'my-drafts-page')}
    expect(f, 'open lists hide when empty only beside published drafts', hidden,
           {'my-drafts-blueprint': True, 'my-drafts-controller': False, 'my-drafts-page': False})
    expect(f, 'open lists, named: blueprint has a published draft, the others do not',
           [rendered[n].get('hideWhenEmpty') for n in ('my-drafts-blueprint', 'my-drafts-controller', 'my-drafts-page')], [True, False, False])
    expect(f, 'page list: the page draft only', [(r['name'], r['meta']) for r in rendered['my-drafts-page']['dataSource']],
           [('service-catalog', 'page · 2 files · Composed by hand')])
    expect(f, 'controller list: the controller draft only, a chart\'s meta line', [(r['name'], r['meta']) for r in rendered['my-drafts-controller']['dataSource']],
           [('petstore', '0.2.0 · 3 files · Agentiko thread')])
    expect(f, 'controller published list: empty, hidden', [rendered['my-drafts-controller-published']['dataSource'], chart.get('Listy', 'my-drafts-controller-published')['spec']['widgetData'].get('hideWhenEmpty')],
           [[], True])
    expect(f, 'controller Resume opens the controller composer', chart.get('Listy', 'my-drafts-controller')['spec']['widgetData']['actions']['navigate'],
           [{'id': 'resume', 'type': 'navigate', 'path': '/controller-builder/compose?resume=${recordName}'}])
    expect(f, 'card counts: blueprint, controller and page',
           [rendered['blueprint-builder-drafts-card']['extra'], rendered['controller-builder-drafts-card']['extra'], rendered['portal-builder-drafts-card']['extra']],
           ['3 drafts · only you see these', '1 draft · only you see these', '1 draft · only you see these'])
    # The controller card IS the blueprint card with its kind changed: same copy, same children
    # in the same order, differing only where the kind is named.
    bp, ctl = (json.dumps(chart.get('Card', n)['spec'], sort_keys=True) for n in ('blueprint-builder-drafts-card', 'controller-builder-drafts-card'))
    expect(f, 'controller drafts card mirrors the blueprint one', ctl, bp.replace('blueprint', 'controller'))

    # The mockup's buttons: visible at the row's end, the first primary, none red.
    for kind, name in MY_DRAFT_LISTS:
        tpl = chart.get('Listy', name)['spec']['widgetData']['itemTemplate']
        expect(f, f'{name}: row actions are visible buttons, none danger', [tpl.get('rowActionsDisplay'), [a.get('danger', False) for a in tpl['rowActions']]],
               ['buttons', [False] * len(tpl['rowActions'])])
        expect(f, f'{name}: the first (primary) button', tpl['rowActions'][0]['actionId'], 'discard' if name.endswith('-published') else 'resume')
        # An open draft has Resume and no row-wide link to the same place; a published one opens its change request from the row.
        expect(f, f'{name}: the row link', tpl.get('navigateTo'), '{prUrl}' if name.endswith('-published') else None)

    # Discard: a DELETE of the row's record in the sandbox, never of a name that could be one.
    for kind, name in MY_DRAFT_LISTS:
        spec = chart.get('Listy', name)['spec']
        ref = spec['resourcesRefs']['items'][0]
        rest = spec['widgetData']['actions']['rest'][0]
        overrides = {e['name']: e['value'] for e in rest['payloadToOverride']}
        expect(f, f'{name}: Discard deletes a ConfigMap in the sandbox', [ref['verb'], ref['resource'], ref['namespace']], ['DELETE', 'configmaps', 'krateo-preview'])
        expect(f, f'{name}: the ref\'s own name is never a record', ref['name'].startswith('draft-'), False)
        expect(f, f'{name}: the row names the record', overrides, {'metadata.name': '${ .json.recordName }', 'metadata.namespace': 'krateo-preview'})
    return f


def check_unowned_drafts_are_the_legacy_roots(chart):
    """restaction.unowned-drafts behind "Unowned drafts" on /portal-builder: the page roots a
    preview wrote before drafts had owners. A root with an owner, a child Flex, and anything that
    is not a preview never appear; nothing to read is no rows. Every widget is CRD-validated."""
    f = []

    def flex(name, created, owner=None, purpose='preview-draft', children=()):
        labels = {'krateo.io/purpose': purpose, 'krateo.io/preview-session': 'unattributed'}
        if owner:
            labels['krateo.io/draft-owner'] = owner
        return {'metadata': {'name': name, 'labels': labels, 'creationTimestamp': created},
                'spec': {'resourcesRefs': {'items': [{'id': c, 'name': c, 'resource': r, 'namespace': 'krateo-preview'} for r, c in children]}}}

    items = [
        flex('page-agentprobe3', '2026-09-21T14:12:00Z', children=[('pageheaders', 'page-agentprobe3-header'), ('flexes', 'page-agentprobe3-body')]),
        flex('page-agentprobe3-body', '2026-09-21T14:12:00Z'),
        flex('page-pod-sizing', '2026-09-24T18:49:00Z', children=[('pageheaders', 'h'), ('cards', 'c'), ('tables', 't'), ('rows', 'r')]),
        flex('page-alert-catalog', '2026-09-16T10:05:00Z', children=[('pageheaders', 'h')]),
        flex('page-mine', '2026-09-29T10:00:00Z', owner='riley'),
        # An owner-scoped root as the frontend names them since #390: page-<slug>-<owner tag>.
        flex('page-service-catalog-3f9a1c2e', '2026-09-29T11:00:00Z', owner='riley', children=[('pageheaders', 'h')]),
        flex('page-shipped', '2026-09-20T10:00:00Z', purpose='page'),
        flex('layout-row', '2026-09-20T10:00:00Z'),
    ]
    out = resolve(chart, 'unowned-drafts', {'roots': {'items': items}}, {})
    rows = out['items']
    expect(f, 'only ownerless preview roots, newest first', [r['rootName'] for r in rows],
           ['page-pod-sizing', 'page-agentprobe3', 'page-alert-catalog'])
    expect(f, 'slug, widgets and adopt path', rows[1], {'rootName': 'page-agentprobe3', 'slug': 'agentprobe3', 'created': '2026-09-21T14:12:00Z',
                                                         'widgets': 2, 'adoptPath': '/portal-builder/compose?adopt=page-agentprobe3'})
    for label, resp in (('prewarm, no response', {}), ('the sandbox could not be read', {'roots': 'ERROR'})):
        expect(f, f'{label}: no rows', resolve(chart, 'unowned-drafts', resp, {})['items'], [])

    card = resolved_widget(chart, 'Card', 'unowned-drafts-card', out, {}, 'unowned-drafts-card (three)')['spec']['widgetData']
    def said(w):
        return (w.get('extraKey'), w.get('extraParams'))
    expect(f, 'card: how many, over which days (a catalog key, the days as date tokens)', said(card),
           ('app.builders.unowned.count-range', {'count': 3, 'from': '{date:2026-09-16T10:05:00Z}', 'to': '{date:2026-09-24T18:49:00Z}'}))
    for label, roots, says in (('none', [], ('app.builders.unowned.none-left', {'count': 0})),
                               ('one', [items[3]], ('app.builders.unowned.count-day', {'count': 1, 'day': '{date:2026-09-16T10:05:00Z}'})),
                               ('across months', [items[3], flex('page-old', '2026-08-30T08:00:00Z')],
                                ('app.builders.unowned.count-range', {'count': 2, 'from': '{date:2026-08-30T08:00:00Z}', 'to': '{date:2026-09-16T10:05:00Z}'}))):
        got = resolved_widget(chart, 'Card', 'unowned-drafts-card', resolve(chart, 'unowned-drafts', {'roots': {'items': roots}}, {}), {},
                              f'unowned-drafts-card ({label})')['spec']['widgetData']
        expect(f, f'card, {label}: {says[0]}', said(got), says)
    for label, ra_out in (('three', out), ('prewarm', resolve(chart, 'unowned-drafts', {}, {}))):
        doc = resolved_widget(chart, 'Listy', 'unowned-drafts', ra_out, {}, f'unowned-drafts ({label})')
        listy_placeholders_resolve(f, chart, 'unowned-drafts', doc['spec']['widgetData']['dataSource'], label)
    listed = resolved_widget(chart, 'Listy', 'unowned-drafts', out, {}, 'unowned-drafts (three, again)')['spec']['widgetData']['dataSource']
    expect(f, 'list: widget counts read as words', [r['widgetsLabel'] for r in listed], ['4 widgets', '2 widgets', '1 widget'])
    # Discard hands the WHOLE set to the composer (root and every child it names, behind the
    # standard confirm); a rest DELETE from here could only reach the root and orphan the rest.
    spec = chart.get('Listy', 'unowned-drafts')['spec']
    actions = spec['widgetData']['actions']
    navigate = {a['id']: a['path'] for a in actions.get('navigate') or []}
    expect(f, 'Adopt and Discard are routes into the page composer', navigate,
           {'adopt': '/portal-builder/compose?adopt=${rootName}', 'discard': '/portal-builder/compose?discard-legacy=${rootName}'})
    tpl = spec['widgetData']['itemTemplate']
    expect(f, 'visible buttons, Adopt first (primary), none danger',
           [tpl.get('rowActionsDisplay'), [(a['actionId'], a.get('danger', False)) for a in tpl['rowActions']]],
           ['buttons', [('adopt', False), ('discard', False)]])
    expect(f, 'the list writes nothing itself: no rest action, no refs', [actions.get('rest'), spec['resourcesRefs']['items'], spec.get('resourcesRefsTemplate')],
           [None, [], None])
    return f


CHECKS = [
    check_index_name_keeps_its_index_chart,
    check_install_page_links_the_change_request,
    check_install_needs_the_registration_file,
    check_page_set_next_step_is_a_tag,
    check_merged_is_one_colour,
    check_merged_is_the_providers_word,
    check_the_step_is_called_install,
    check_install_header_has_no_lone_v,
    check_install_header_reads_the_live_index,
    check_live_index_ownership_ignores_owner_case,
    check_a_controller_is_registered,
    check_install_applies_the_status_projection,
    check_register_sets_the_upgrade_policy,
    check_review_proposals_are_not_builder_publishes,
    check_create_form_says_when_the_blueprint_is_not_registered_yet,
    check_create_form_loads_field_options,
    check_create_form_requires_what_the_blueprint_flags,
    check_create_ref_names_a_namespace_the_user_can_create_in,
    check_create_form_without_a_namespace,
    check_marketplace_detail_resolves_without_a_name,
    check_render_draft_reads_the_chart_from_its_configmap,
    check_my_drafts_are_the_callers_own,
    check_unowned_drafts_are_the_legacy_roots,
]


def strict(schema):
    """Close an openAPIV3Schema the way the apiserver's strict field validation does (the same
    closure test-composition-architecture.py applies)."""
    if isinstance(schema, dict):
        schema = {k: strict(v) for k, v in schema.items()}
        if schema.get('type') == 'object' and 'properties' in schema \
                and not schema.get('x-kubernetes-preserve-unknown-fields') and 'additionalProperties' not in schema:
            schema['additionalProperties'] = False
        if schema.get('x-kubernetes-int-or-string'):
            schema.pop('type', None)
            schema['anyOf'] = [{'type': 'integer'}, {'type': 'string'}]
        # `nullable: true` admits null, as the apiserver reads it (PageHeader `progress` is sent as
        # null when nothing is in progress). JSON Schema has no keyword for it, so null joins the type.
        if schema.get('nullable') is True and isinstance(schema.get('type'), str):
            schema['type'] = [schema['type'], 'null']
        return schema
    if isinstance(schema, list):
        return [strict(x) for x in schema]
    return schema


def text_compare_problems(label, doc):
    """The frontend compares a row action's `visibleWhenKey` and `disabledWhenKey` fields with the TEXT 'true' (RowActions.tsx), so every row that carries that field must
    carry text: a boolean hides the button for ever, and a schema cannot see it (the field is free-form). One check for every widget that has one."""
    keys, lists = set(), []

    def walk(node):
        if isinstance(node, dict):
            for field in ('visibleWhenKey', 'disabledWhenKey'):
                if isinstance(node.get(field), str):
                    keys.add(node[field])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            if node and all(isinstance(x, dict) for x in node):
                lists.append(node)
            for v in node:
                walk(v)
    walk(doc)
    out = []
    for k in sorted(keys):
        for rows in lists:
            for i, row in enumerate(rows):
                if k in row and not isinstance(row[k], str):
                    out.append(f'{label}: row {i} carries {k}={row[k]!r}: the frontend compares it with the text "true", so it must be text')
    return out


def validate_resolved(crds_dir):
    """Every widget the checks resolved, against its CRD. Returns the problems."""
    import jsonschema
    crds = {}
    for path in glob.glob(os.path.join(crds_dir, '**', '*.yaml'), recursive=True):
        for doc in yaml.safe_load_all(open(path)):
            if isinstance(doc, dict) and doc.get('kind') == 'CustomResourceDefinition':
                crds[doc['spec']['names']['kind']] = doc
    problems = []
    for label, doc in RESOLVED:
        problems += text_compare_problems(label, doc)
        crd = crds.get(doc['kind'])
        if crd is None:
            problems.append(f'{label}: no CRD for kind {doc["kind"]} in {crds_dir}')
            continue
        version = doc['apiVersion'].split('/')[1]
        served = [v for v in crd['spec']['versions'] if v['name'] == version]
        if not served:
            problems.append(f'{label}: the {doc["kind"]} CRD serves no {version}')
            continue
        schema = strict(copy.deepcopy(served[0]['schema']['openAPIV3Schema']))
        schema.setdefault('properties', {}).update({'metadata': {'type': 'object'},
                                                    'apiVersion': {'type': 'string'}, 'kind': {'type': 'string'}})
        for err in sorted(jsonschema.Draft7Validator(schema).iter_errors(doc), key=lambda e: list(e.path)):
            problems.append(f'{label}: {"/".join(map(str, err.path))}: {err.message[:200]}')
    return problems


def main():
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        i = args.index('--crds')
        crds_dir = args[i + 1]
        del args[i:i + 2]
    chart_dir = args[0] if args else 'helm/portal'
    chart = Chart(render_portal_and_pages() if chart_dir.rstrip('/').endswith('portal') else render(chart_dir))
    failed = 0
    for check in CHECKS:
        try:
            problems = check(chart)
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        name = check.__name__.replace('check_', '').replace('_', ' ')
        print(f'[{"FAIL" if problems else "PASS"}] {name}')
        for problem in dict.fromkeys(problems):     # one line per distinct problem, in order
            print(f'        {problem}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(RESOLVED)} resolved widgets validate against their CRDs')
        for problem in dict.fromkeys(problems):
            print(f'        {problem}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
