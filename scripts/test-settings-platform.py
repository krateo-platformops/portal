#!/usr/bin/env python3
"""
test-settings-platform — Settings > Platform: the Theme form and the install-time cards.

WHAT IT GUARDS. The Platform tab edits the tenant Theme (white-label) and shows what was set at install
time. The portal chart no longer ships the Theme, so this tab is its only writer, and every behaviour
below is a jq expression or a ref nobody had evaluated:
  1. Read: platform-settings says whether the Theme is `present`, `absent` (the apiserver's 404: nothing
     saved yet) or `failed` (anything else), and hands the form every field, saved or empty.
  2. Create or update: the form's ONE submit action is picked by that state (a POST to the collection,
     application/json, while absent; a merge-PATCH of app-theme once present), and the two save
     expressions rebuild the Theme's nesting from the form's flat values. An emptied field is removed by
     the update and never sent by the create; a group left empty is removed whole.
  3. Reset replaces the spec with {} (a PUT carrying the resourceVersion it read), and is offered only
     when a Theme exists.
  4. The card holds the form, or ONE error Alert with Try again and no form when the read failed.
  5. Install-time cards read the Frontend and Portal compositions through their
     CompositionDefinition and authn's ConfigMap, never a Secret, and say "Not available" for what cannot be read.
  6. RBAC: create namespace-wide, get/update/patch on app-theme alone, readers get the six objects by
     name; namespaced only.
  7. Settings is two tabs; "New user" is the Users panel's action and appears nowhere else.
  8. Nothing on screen is a field or environment name.
Each is checked on fixtures shaped like the objects they were written against. With --crds DIR (a
frontend-crds chart) every widget and every Theme body is also validated against its CRD.

Usage: test-settings-platform.py [--crds DIR]. Exit code = failed checks.
"""
import copy
import importlib.util
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi', 'test-builder-install.py')
expect = tbi.expect
RA = 'platform-settings'
NS = tbi.NS            # the release namespace the Theme lives in
CHART = None
CRDS = None

# The Theme's own fields, as the form names them: the CRD's property paths.
THEME_FIELDS = ['mode', 'token.fontSize', 'token.fontFamily', 'token.colorPrimary', 'token.colorBgContainer',
                'token.colorBgLayout', 'token.colorBorder', 'token.colorText', 'custom.sidebar.bgGradientStart',
                'custom.sidebar.bgGradientEnd', 'custom.menu.itemColor', 'custom.menu.itemHoverColor',
                'custom.menu.itemSelectedBg', 'custom.menu.itemSelectedColor', 'logo.url', 'logo.alt']


def ra_filter():
    return CHART.get('RESTAction', RA)['spec']['filter']


def read(data):
    """platform-settings' final filter over the dict snowplow would have built."""
    return tbi.jq(ra_filter(), data)


THEME = {'apiVersion': 'widgets.templates.krateo.io/v1beta1', 'kind': 'Theme',
         'metadata': {'name': 'app-theme', 'namespace': NS, 'resourceVersion': '4711',
                      'annotations': {'helm.sh/resource-policy': 'keep'}, 'managedFields': [{'manager': 'x'}]},
         'spec': {'widgetData': {'mode': 'light',
                                 'token': {'colorPrimary': '#1668dc', 'fontSize': 14, 'fontFamily': 'Inter, sans-serif'},
                                 'custom': {'sidebar': {'bgGradientStart': '#0f2a4a'}},
                                 'logo': {'alt': 'Acme'}}}}
STATUS_404 = {'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'message': 'themes "app-theme" not found'}
STATUS_403 = {'kind': 'Status', 'code': 403, 'reason': 'Forbidden', 'message': 'forbidden'}


def comp(spec):
    return {'apiVersion': 'composition.krateo.io/v1-0-0', 'metadata': {'name': 'x'}, 'spec': spec}


AUTHN = {'expiresIn': '24h'}   # authn's ConfigMap after the step's filter: the effective value
FRONTEND = comp({'config': {'AUTOPILOT_API_BASE_URL': 'https://gw.example', 'AUTOPILOT_AVAILABLE': '',
                            'PROVENANCE_ENABLED': 'true', 'WIDGET_LIVE_REFRESH_ENABLED': True,
                            'AUTOPILOT_VOICE_TRANSCRIBE_URL': ''},
                 'login': {'installationName': 'Acme Platform', 'logoUrl': 'https://cdn.acme.example/brand/login.svg',
                           'logoAlt': 'Acme mark', 'headline': 'Build and run your services',
                           'subtitle': 'One place for every team at Acme.',
                           'highlights': ['Self-service environments', 'Audited changes', 'Single sign-on']}})
PORTAL = comp({'platformName': 'Acme Platform'})
ALL = {'theme': THEME, 'authnConfig': AUTHN, 'frontend': FRONTEND, 'portal': PORTAL}


def rows(out, card):
    return {r['label']: r['value'] for r in out['install'][card]}


# ---------------------------------------------------------------------------------------------
# 1. the read
# ---------------------------------------------------------------------------------------------

def check_the_theme_read_has_three_states():
    f = []
    expect(f, 'a Theme that exists', read(ALL)['theme']['state'], 'present')
    expect(f, 'the apiserver\'s 404 is "absent", not a failure', read({'themeError': [STATUS_404]})['theme']['state'], 'absent')
    for label, data in [('a 403', {'themeError': [STATUS_403]}), ('a 5xx', {'themeError': [{'kind': 'Status', 'code': 503}]}),
                        ('a bare message', {'themeError': ['boom']}), ('a 404 and a 403', {'themeError': [STATUS_404, STATUS_403]}),
                        ('nothing came back at all (prewarm)', {})]:
        expect(f, f'{label} is "failed"', read(data)['theme']['state'], 'failed')
    # CONTROL for the 404 reading: a Theme that came back wins over a stale error.
    expect(f, 'a Theme in the answer is present even beside an error', read({**ALL, 'themeError': [STATUS_404]})['theme']['state'], 'present')
    return f


def check_the_form_opens_on_every_field():
    f = []
    saved = read(ALL)['theme']['initialValues']
    expect(f, 'every field the form edits is present', sorted(saved), sorted(THEME_FIELDS))
    expect(f, 'saved values arrive, by the Theme\'s own path',
           {k: saved[k] for k in ('mode', 'token.colorPrimary', 'token.fontSize', 'custom.sidebar.bgGradientStart', 'logo.alt')},
           {'mode': 'light', 'token.colorPrimary': '#1668dc', 'token.fontSize': 14, 'custom.sidebar.bgGradientStart': '#0f2a4a', 'logo.alt': 'Acme'})
    expect(f, 'what was never saved is empty, not missing', saved['token.colorBorder'], '')
    expect(f, 'with no Theme every field is empty and still present',
           sorted(k for k, v in read({'themeError': [STATUS_404]})['theme']['initialValues'].items() if v == ''), sorted(THEME_FIELDS))
    # The form's own fields are exactly these: the referent, not just the list.
    names = sorted(d['spec']['widgetData']['name'] for d in CHART.docs if d['kind'] in ('Input', 'InputNumber', 'Radio', 'ColorPicker')
                   and d['metadata']['name'].startswith('settings-theme-'))
    expect(f, 'the rendered fields are the Theme\'s fields', names, sorted(THEME_FIELDS))
    return f


# ---------------------------------------------------------------------------------------------
# 2. create or update
# ---------------------------------------------------------------------------------------------

def form_spec():
    return CHART.get('Form', 'settings-theme-form')['spec']


def check_the_submit_action_follows_the_read():
    f = []
    spec = form_spec()
    entry = {e['forPath']: e['expression'] for e in spec['widgetDataTemplate']}['submitActionId']
    pick = lambda data: tbi.jq(entry[2:-1].strip(), read(data))
    expect(f, 'absent: create', pick({'themeError': [STATUS_404]}), 'save-create')
    expect(f, 'present: update', pick(ALL), 'save-update')
    actions = {a['id']: a for a in spec['widgetData']['actions']['rest']}
    expect(f, 'the two actions', sorted(actions), ['save-create', 'save-update'])
    refs = {r['id']: r for r in spec['resourcesRefs']['items']}
    create, update = refs[actions['save-create']['resourceRefId']], refs[actions['save-update']['resourceRefId']]
    expect(f, 'create is a POST to the collection: no name, no namespace',
           {k: create.get(k) for k in ('verb', 'resource', 'name', 'namespace')}, {'verb': 'POST', 'resource': 'themes', 'name': None, 'namespace': None})
    expect(f, 'update is a PATCH of app-theme in the shell\'s namespace',
           {k: update.get(k) for k in ('verb', 'resource', 'name', 'namespace')}, {'verb': 'PATCH', 'resource': 'themes', 'name': 'app-theme', 'namespace': NS})
    expect(f, 'create sends application/json', actions['save-create']['headers'], ['Content-Type: application/json'])
    expect(f, 'update sends a merge-patch', actions['save-update']['headers'], ['Content-Type: application/merge-patch+json'])
    over = {o['name']: o['value'] for o in actions['save-create']['payloadToOverride']}
    expect(f, 'create names the object app-theme in the shell\'s namespace', (over['metadata.name'], over['metadata.namespace']), ('app-theme', NS))
    return f


def save_body(action_id, form_values):
    action = {a['id']: a for a in form_spec()['widgetData']['actions']['rest']}[action_id]
    expr = {o['name']: o['value'] for o in action['payloadToOverride']}['spec.widgetData']
    assert expr.startswith('${') and expr.endswith('}'), expr
    return tbi.jq(expr[2:-1].strip(), {'json': form_values})


def without_nulls(node):
    """What a merge-patch leaves: a null removes its key. The CRD validates the object that results."""
    if isinstance(node, dict):
        return {k: without_nulls(v) for k, v in node.items() if v is not None}
    return node


def theme_crd_errors(body):
    """The body as a Theme's widgetData, against the Theme CRD (strict), when --crds is given."""
    if not CRDS:
        return []
    body = without_nulls(body)
    import glob
    import jsonschema
    for path in glob.glob(os.path.join(CRDS, '**', 'Theme.crd.yaml'), recursive=True):
        crd = tbi.yaml.safe_load(open(path))
        schema = tbi.strict(copy.deepcopy(crd['spec']['versions'][0]['schema']['openAPIV3Schema']))
        wd = schema['properties']['spec']['properties']['widgetData']
        return [f'{"/".join(map(str, e.path))}: {e.message[:120]}' for e in jsonschema.Draft7Validator(wd).iter_errors(body)]
    return ['no Theme CRD in --crds']


FULL = {'mode': 'dark', 'token.fontSize': 16, 'token.fontFamily': 'Syne, sans-serif', 'token.colorPrimary': '#ff0000',
        'token.colorBgContainer': '#111111', 'token.colorBgLayout': '#222222', 'token.colorBorder': '#333333',
        'token.colorText': '#eeeeee', 'custom.sidebar.bgGradientStart': '#000000', 'custom.sidebar.bgGradientEnd': '#0a0a0a',
        'custom.menu.itemColor': '#cccccc', 'custom.menu.itemHoverColor': '#ffffff', 'custom.menu.itemSelectedBg': '#444444',
        'custom.menu.itemSelectedColor': '#fafafa', 'logo.url': 'https://x.example/l.svg', 'logo.alt': 'Logo'}
NESTED = {'mode': 'dark',
          'token': {'fontSize': 16, 'fontFamily': 'Syne, sans-serif', 'colorPrimary': '#ff0000', 'colorBgContainer': '#111111',
                    'colorBgLayout': '#222222', 'colorBorder': '#333333', 'colorText': '#eeeeee'},
          'custom': {'sidebar': {'bgGradientStart': '#000000', 'bgGradientEnd': '#0a0a0a'},
                     'menu': {'itemColor': '#cccccc', 'itemHoverColor': '#ffffff', 'itemSelectedBg': '#444444', 'itemSelectedColor': '#fafafa'}},
          'logo': {'url': 'https://x.example/l.svg', 'alt': 'Logo'}}


def check_save_rebuilds_the_themes_nesting():
    f = []
    for action in ('save-create', 'save-update'):
        body = save_body(action, FULL)
        expect(f, f'{action}: the form\'s flat values become the Theme\'s own shape', body, NESTED)
        f.extend(f'{action}: {e}' for e in theme_crd_errors(body))
    return f


def check_cleared_fields_are_removed_by_update_and_never_sent_by_create():
    f = []
    emptied = {**FULL, 'token.colorBorder': '', 'logo.url': '', 'logo.alt': '', 'token.fontSize': None}
    update = save_body('save-update', emptied)
    expect(f, 'update: an emptied field is null, which a merge-patch removes',
           (update['token']['colorBorder'], update['token']['fontSize']), (None, None))
    expect(f, 'update: a group emptied whole is null, not an empty object that would linger', update['logo'], None)
    create = save_body('save-create', emptied)
    expect(f, 'create: nothing empty is sent, at any depth', json.dumps(create).count('null'), 0)
    expect(f, 'create: the emptied group is absent', 'logo' in create, False)
    expect(f, 'create: what remains is exact', create['token'], {k: v for k, v in NESTED['token'].items() if k not in ('colorBorder', 'fontSize')})
    for action, body in (('save-update', update), ('save-create', create)):
        f.extend(f'{action}: {e}' for e in theme_crd_errors(body))
    # A group left empty must not leave `custom.sidebar: {}` behind: the Theme widget lets an explicit
    # (even empty) sidebar suppress its rail fallback.
    no_sidebar = {**FULL, 'custom.sidebar.bgGradientStart': '', 'custom.sidebar.bgGradientEnd': ''}
    expect(f, 'update: an empty sidebar is removed whole', save_body('save-update', no_sidebar)['custom']['sidebar'], None)
    expect(f, 'create: an empty sidebar is not sent', 'sidebar' in save_body('save-create', no_sidebar).get('custom', {}), False)
    nothing = {k: '' for k in THEME_FIELDS}
    expect(f, 'create: a form with nothing in it is an empty widgetData, which the CRD accepts', save_body('save-create', nothing), {})
    expect(f, 'update: a form with nothing in it removes every group', set(save_body('save-update', nothing).values()), {None})
    return f


def check_save_confirmation_lists_every_field():
    f = []
    for action in form_spec()['widgetData']['actions']['rest']:
        c = action['confirmation']
        expect(f, f'{action["id"]}: changes name every field of the Theme', sorted(e['name'] for e in c['changes']), sorted(THEME_FIELDS))
        expect(f, f'{action["id"]}: every entry has words for a person', [e['name'] for e in c['changes'] if not e['label'].strip() or e['label'] == e['name']], [])
        expect(f, f'{action["id"]}: the dialog\'s own words', (c['title'], c['okLabel']), ('Save the theme?', 'Save theme'))
    wd = form_spec()['widgetData']
    expect(f, 'Save waits for a change', wd.get('submitDisabledWhenPristine'), True)
    expect(f, 'Discard changes resets the form', wd['buttonConfig']['secondary']['label'], 'Discard changes')
    return f


# ---------------------------------------------------------------------------------------------
# 3. reset
# ---------------------------------------------------------------------------------------------

def check_reset_replaces_the_spec_with_nothing():
    f = []
    btn = CHART.get('Button', 'settings-theme-reset')['spec']
    action = btn['widgetData']['actions']['rest'][0]
    ref = {r['id']: r for r in btn['resourcesRefs']['items']}[action['resourceRefId']]
    expect(f, 'a PUT of app-theme in the shell\'s namespace', {k: ref.get(k) for k in ('verb', 'name', 'namespace', 'resource')},
           {'verb': 'PUT', 'name': 'app-theme', 'namespace': NS, 'resource': 'themes'})
    expect(f, 'the body\'s spec is widgetData {}', action['payload']['spec'], {'widgetData': {}})
    # A PUT of a custom resource must carry the resourceVersion it replaces: the page reads it.
    tmpl = {e['forPath']: e['expression'] for e in btn['widgetDataTemplate']}
    meta = tbi.jq(tmpl['actions.rest[0].payload.metadata'][2:-1].strip(), read(ALL))
    expect(f, 'it carries the resourceVersion read, and the annotations (keep) it must not drop',
           (meta['resourceVersion'], meta['annotations']), ('4711', {'helm.sh/resource-policy': 'keep'}))
    expect(f, 'managedFields do not ride along', 'managedFields' in meta, False)
    c = action['confirmation']
    expect(f, 'a confirmation says what it clears', (c['title'], c['okLabel']), ('Reset to the default theme?', 'Reset theme'))
    expect(f, 'the button is danger', btn['widgetData'].get('danger'), True)
    expect(f, 'a PUT, never a delete', [r['verb'] for r in btn['resourcesRefs']['items']], ['PUT'])
    return f


def card_children(state, data):
    spec = CHART.get('Card', 'settings-theme-card')['spec']
    tmpl = {e['forPath']: e['expression'] for e in spec['widgetDataTemplate']}
    out = read(data)
    items = tbi.jq(tmpl['items'][2:-1].strip(), out)
    footer = tbi.jq(tmpl['footer'][2:-1].strip(), out)
    return [i['resourceRefId'] for i in items], [i['resourceRefId'] for i in footer]


def check_the_theme_card_follows_the_read():
    f = []
    expect(f, 'a Theme exists: intro, form, and Reset in the footer', card_children('present', ALL),
           (['settings-theme-intro', 'settings-theme-form'], ['settings-theme-reset']))
    expect(f, 'no Theme yet: intro and form, nothing to reset', card_children('absent', {'themeError': [STATUS_404]}),
           (['settings-theme-intro', 'settings-theme-form'], []))
    expect(f, 'unreadable: ONE failure flex and no form, no Reset', card_children('failed', {'themeError': [STATUS_403]}),
           (['settings-theme-failed'], []))
    # The static items are the failed state, so a card with no read yet shows no form.
    expect(f, 'with no read the card holds no form',
           [i['resourceRefId'] for i in CHART.get('Card', 'settings-theme-card')['spec']['widgetData']['items']], ['settings-theme-failed'])
    return f


def check_the_failed_state_is_one_alert_and_try_again():
    f = []
    flex = CHART.get('Flex', 'settings-theme-failed')['spec']
    refs = {r['id']: r for r in flex['resourcesRefs']['items']}
    expect(f, 'one Alert and one button', sorted(r['resource'] for r in refs.values()), ['alerts', 'buttons'])
    alert = CHART.get('Alert', 'settings-theme-failed-alert')['spec']['widgetData']
    expect(f, 'an error Alert that says what happened', (alert['type'], alert['title']), ('error', "The theme can't be read"))
    expect(f, 'and why the form is not there', 'hidden to avoid saving over it' in alert['description'], True)
    btn = CHART.get('Button', 'settings-theme-retry')['spec']
    expect(f, 'Try again', btn['widgetData']['label'], 'Try again')
    action = btn['widgetData']['actions']['rest'][0]
    ref = {r['id']: r for r in btn['resourcesRefs']['items']}[action['resourceRefId']]
    expect(f, 'it re-reads platform-settings, and writes nothing', (ref['verb'], ref['resource'], ref['name']), ('GET', 'restactions', RA))
    expect(f, 'no confirmation for a read', bool('confirmation' in action or action.get('requireConfirmation')), False)
    return f


# ---------------------------------------------------------------------------------------------
# 4. the install-time cards
# ---------------------------------------------------------------------------------------------

def check_session_length_is_read_from_authn():
    """The EFFECTIVE value, from authn's own ConfigMap (its env with the chart default already applied), not
    a copy of authn's default kept here. 057's Authn composition has no env at all, so reading the
    composition said "not available"; the ConfigMap has AUTHN_KUBECONFIG_CRT_EXPIRES_IN: 24h."""
    f = []
    cases = [('24h', 'Sign-in lasts 24 hours'), ('1h', 'Sign-in lasts 1 hour'), ('90m', 'Sign-in lasts 90 minutes'),
             ('8h', 'Sign-in lasts 8 hours'), ('soon', 'Not available'), ('0s', 'Not available'), ('', 'Not available')]
    for given, want in cases:
        expect(f, f'{given!r}', rows(read({**ALL, 'authnConfig': {'expiresIn': given}}), 'signIn'), {'Session length': want})
    expect(f, 'the ConfigMap could not be read', rows(read({k: v for k, v in ALL.items() if k != 'authnConfig'}), 'signIn'), {'Session length': 'Not available'})
    step = {s['name']: s for s in CHART.get('RESTAction', RA)['spec']['api']}['authnConfig']
    expect(f, 'it is authn\'s ConfigMap, in the shell\'s namespace, by name', step['path'], f'/api/v1/namespaces/{NS}/configmaps/authn')
    # The step's filter keeps the one key: nothing else of the map reaches the page.
    out = tbi.jq(step['filter'], {'authnConfig': {'data': {'AUTHN_KUBECONFIG_CRT_EXPIRES_IN': '24h', 'AUTHN_BASIC_DECOY_SECRET': 'authn-basic-decoy', 'AUTHN_CORS': 'true'}}})
    expect(f, 'only the expiry survives the filter', out, {'expiresIn': '24h'})
    expect(f, 'the Authn composition is no longer read for it', sorted(k for k in {s['name'] for s in CHART.get('RESTAction', RA)['spec']['api']} if k.startswith('authn')), ['authnConfig'])
    return f


def check_sign_in_page_is_read_from_the_frontend_composition():
    f = []
    page = rows(read(ALL), 'signInPage')
    expect(f, 'as installed', page, {'Installation name': 'Acme Platform', 'Logo': 'Acme mark (cdn.acme.example/brand/login.svg)',
                                     'Headline': 'Build and run your services', 'Subtitle': 'One place for every team at Acme.',
                                     'Highlights': 'Self-service environments · Audited changes · Single sign-on', 'Request account link': 'Not set'})
    unset = rows(read({**ALL, 'frontend': comp({'config': {}})}), 'signInPage')
    expect(f, 'a login block left unset is "Not set", which is a value', set(unset.values()), {'Not set'})
    expect(f, 'a logo with an address and no description shows the address',
           rows(read({**ALL, 'frontend': comp({'login': {'logoUrl': 'https://a.example/x.svg'}})}), 'signInPage')['Logo'], 'a.example/x.svg')
    gone = rows(read({k: v for k, v in ALL.items() if k != 'frontend'}), 'signInPage')
    expect(f, 'an unreadable composition is "Not available", every row', set(gone.values()), {'Not available'})
    expect(f, 'the same rows either way', sorted(gone), sorted(page))
    return f


def check_portal_card_is_read_from_the_portal_and_frontend_compositions():
    f = []
    expect(f, 'as installed', rows(read(ALL), 'portal'),
           {'Platform name': 'Acme Platform', 'Agentiko': 'On', 'Voice input': 'Off', 'Live refresh': 'On', 'Change provenance': 'On'})
    off = comp({'config': {'AUTOPILOT_AVAILABLE': 'false', 'AUTOPILOT_API_BASE_URL': 'https://gw.example', 'PROVENANCE_ENABLED': 'false',
                           'WIDGET_LIVE_REFRESH_ENABLED': False, 'AUTOPILOT_VOICE_TRANSCRIBE_URL': 'https://gw.example/stt'}})
    got = rows(read({**ALL, 'frontend': off}), 'portal')
    expect(f, 'switched', {k: got[k] for k in ('Agentiko', 'Voice input', 'Live refresh', 'Change provenance')},
           {'Agentiko': 'Off', 'Voice input': 'On', 'Live refresh': 'Off', 'Change provenance': 'Off'})
    # Live refresh and provenance are ON unless switched off: an unset key is the default, on.
    got = rows(read({**ALL, 'frontend': comp({'config': {}})}), 'portal')
    expect(f, 'unset keys are the defaults', (got['Live refresh'], got['Change provenance'], got['Agentiko']), ('On', 'On', 'Off'))
    expect(f, 'the Platform name comes from the Portal composition: no Portal, no name, the rest still reads',
           (lambda g: (g['Platform name'], g['Agentiko']))(rows(read({k: v for k, v in ALL.items() if k != 'portal'}), 'portal')), ('Not available', 'On'))
    expect(f, 'a Platform name left unset', rows(read({**ALL, 'portal': comp({'platformName': ''})}), 'portal')['Platform name'], 'Not set')
    expect(f, 'no Frontend: the switches are "Not available", the name still reads',
           rows(read({k: v for k, v in ALL.items() if k != 'frontend'}), 'portal'),
           {'Platform name': 'Acme Platform', 'Agentiko': 'Not available', 'Voice input': 'Not available', 'Live refresh': 'Not available', 'Change provenance': 'Not available'})
    return f


def check_compositions_are_found_through_their_definition():
    """Each composition step is gated by its definition's status and builds its path from one segment per
    field, so no definition (or an unreconciled one) dials nothing, and a path is one the apiserver serves."""
    f = []
    ra = CHART.get('RESTAction', RA)['spec']['api']
    steps = {s['name']: s for s in ra}
    for key, plural, name in (('frontend', 'frontends', 'frontend'), ('portal', 'portals', 'portal')):
        step = steps[key]
        iterator = step['dependsOn']['iterator']
        dep = step['dependsOn']['name']
        expect(f, f'{key} waits on its definition', dep, f'{key}Def')
        good = tbi.jq(iterator, {dep: {'apiVersion': 'composition.krateo.io/v1-8-3', 'resource': plural}})
        expect(f, f'{key}: one element for a reconciled definition', good, [{'resource': plural, 'group': 'composition.krateo.io', 'version': 'v1-8-3'}])
        for label, data in [('no definition', {}), ('no status yet', {dep: {'apiVersion': '', 'resource': ''}}),
                            ('a core-group apiVersion', {dep: {'apiVersion': 'v1', 'resource': plural}}),
                            ('no plural', {dep: {'apiVersion': 'composition.krateo.io/v1', 'resource': ''}})]:
            expect(f, f'{key}: {label} makes no call', tbi.jq(iterator, data), [])
        path = tbi.jq(step['path'][2:-1].strip(), good[0])
        expect(f, f'{key}: the path', path, f'/apis/composition.krateo.io/v1-8-3/namespaces/{NS}/{plural}/{name}')
        d = steps[f'{key}Def']
        expect(f, f'{key}: the definition is read by name in the shell\'s namespace', d['path'], f'/apis/core.krateo.io/v1alpha1/namespaces/{NS}/compositiondefinitions/{name}')
        expect(f, f'{key}: a caller who cannot read them still gets the page', (step.get('continueOnError'), d.get('continueOnError')), (True, True))
    expect(f, 'the Theme is read by name', steps['theme']['path'], f'/apis/widgets.templates.krateo.io/v1beta1/namespaces/{NS}/themes/app-theme')
    return f


def check_no_secret_is_read():
    f = []
    ra = CHART.get('RESTAction', RA)
    expect(f, 'no step reads a Secret', [s['name'] for s in ra['spec']['api'] if 'secret' in (s.get('path') or '').lower()
                                         or (s.get('userAccessFilter') or {}).get('resource') == 'secrets'], [])
    expect(f, 'every step\'s error is a list-shaped errorKey, never read as text',
           sorted(s['errorKey'] for s in ra['spec']['api']), sorted(['themeError', 'authnConfigError'] + [f'{k}{sfx}Error' for k in ('frontend', 'portal') for sfx in ('', 'Def')]))
    return f


# ---------------------------------------------------------------------------------------------
# 5. ownership and RBAC
# ---------------------------------------------------------------------------------------------

def check_the_ui_is_the_themes_only_writer():
    f = []
    expect(f, 'no chart in the repo renders a Theme', sorted(d['metadata']['name'] for d in CHART.docs if d['kind'] == 'Theme'), [])
    shell = CHART.get('Layout', 'app-shell')['spec']
    expect(f, 'the shell still mounts app-theme as an effect', shell['widgetData']['effects'], ['app-theme'])
    ref = {r['id']: r for r in shell['resourcesRefs']['items']}['app-theme']
    expect(f, 'in the namespace the form writes to', (ref['name'], ref['namespace'], ref['resource']), ('app-theme', NS, 'themes'))
    return f


def settings_docs(kind):
    return [d for d in CHART.docs if d['kind'] == kind and d['metadata']['name'].endswith(('-edit-theme', '-read-platform-settings'))]


def check_rbac_is_narrow_and_namespaced():
    f = []
    expect(f, 'no cluster-scoped grant anywhere in the settings pages',
           sorted(d['metadata']['name'] for d in CHART.docs if d['kind'] in ('ClusterRole', 'ClusterRoleBinding')
                  and ('settings' in d['metadata']['name'] or 'theme' in d['metadata']['name'])), [])
    edit = next(d for d in settings_docs('Role') if d['metadata']['name'] == 'admins-edit-theme')
    expect(f, 'in the shell\'s namespace, where the Theme lives', edit['metadata']['namespace'], NS)
    create = [r for r in edit['rules'] if 'create' in r['verbs']]
    expect(f, 'create is namespace-wide (a name cannot narrow a create) and nothing else is', [(r['resources'], r.get('resourceNames')) for r in create], [(['themes'], None)])
    expect(f, 'create carries only create', [r['verbs'] for r in create], [['create']])
    named = [r for r in edit['rules'] if 'create' not in r['verbs']]
    expect(f, 'get, update and patch are on app-theme alone', [(r['resources'], r['resourceNames'], sorted(r['verbs'])) for r in named],
           [(['themes'], ['app-theme'], ['get', 'patch', 'update'])])
    expect(f, 'no delete, no list, no wildcard', [v for r in edit['rules'] for v in r['verbs'] if v in ('delete', 'list', 'watch', '*', 'deletecollection')], [])
    expect(f, 'only the widgets group', sorted({g for r in edit['rules'] for g in r['apiGroups']}), ['widgets.templates.krateo.io'])
    bind = next(d for d in settings_docs('RoleBinding') if d['metadata']['name'] == 'admins-edit-theme')
    expect(f, 'bound to the editor group, in that namespace', (bind['subjects'], bind['metadata']['namespace']),
           ([{'kind': 'Group', 'name': 'admins', 'apiGroup': 'rbac.authorization.k8s.io'}], NS))
    read_role = next(d for d in settings_docs('Role') if d['metadata']['name'] == 'admins-read-platform-settings')
    expect(f, 'readers get five objects by name and only get', sorted((tuple(r['apiGroups']), tuple(r['resources']), tuple(sorted(r['resourceNames'])), tuple(r['verbs'])) for r in read_role['rules']),
           [(('',), ('configmaps',), ('authn',), ('get',)),
            (('composition.krateo.io',), ('frontends', 'portals'), ('frontend', 'portal'), ('get',)),
            (('core.krateo.io',), ('compositiondefinitions',), ('frontend', 'portal'), ('get',))])
    expect(f, 'no Secret in any rule', [r for d in settings_docs('Role') for r in d['rules'] if 'secrets' in r['resources']], [])
    return f


# ---------------------------------------------------------------------------------------------
# 6. the page
# ---------------------------------------------------------------------------------------------

def check_settings_is_two_tabs_and_new_user_belongs_to_users():
    f = []
    tabs = CHART.get('Tabs', 'settings-tabs')['spec']['widgetData']['items']
    expect(f, 'two tabs, in order', [(t['label'], t['resourceRefId']) for t in tabs], [('Users', 'settings-tab-users'), ('Platform', 'settings-tab-platform')])
    header = CHART.get('PageHeader', 'settings-page-header')['spec']
    expect(f, 'the header has no action (it would show on both tabs)', header['widgetData'].get('items'), None)
    users = CHART.get('Card', 'settings-users-card')['spec']
    expect(f, 'New user is the Users panel\'s action', users['widgetData']['extraRefId'], 'settings-user-create-cta')
    holders = sorted(d['metadata']['name'] for d in CHART.docs if 'settings-user-create-cta' in json.dumps(d.get('spec') or {}) and d['kind'] != 'Button')
    expect(f, 'and no other widget refers to it', holders, ['settings-users-card'])
    platform = [i['resourceRefId'] for i in CHART.get('Flex', 'settings-tab-platform')['spec']['widgetData']['items']]
    expect(f, 'the Platform tab: Theme, the three install-time cards, the footnote', platform,
           ['settings-theme-card', 'settings-signin-card', 'settings-signinpage-card', 'settings-portal-card', 'settings-platform-footnote'])
    expect(f, 'the footnote says what is tracked elsewhere', 'Password rules and idle sign-out'
           in CHART.get('Paragraph', 'settings-platform-footnote')['spec']['widgetData']['text'], True)
    return f


def check_install_time_cards_are_marked_and_read_only():
    f = []
    for name, title in (('settings-signin-card', 'Sign-in'), ('settings-signinpage-card', 'Sign-in page'), ('settings-portal-card', 'Portal')):
        wd = CHART.get('Card', name)['spec']['widgetData']
        expect(f, f'{name}', (wd['title'], wd['extra'], wd['extraVariant']), (title, 'Set at install time', 'tag'))
        kinds = [r['resource'] for r in CHART.get('Card', name)['spec']['resourcesRefs']['items']]
        expect(f, f'{name} holds no control', [k for k in kinds if k in ('forms', 'buttons', 'inputs')], [])
    note = CHART.get('Paragraph', 'settings-signin-note')['spec']['widgetData']['text']
    expect(f, 'sign-in says why it is not editable', 'installer' in note and 'not editable here' in note, True)
    return f


FORBIDDEN = re.compile(r'AUTHN_|AUTOPILOT_|PROVENANCE_ENABLED|WIDGET_LIVE|CRT_EXPIRES|colorPrimary|colorBg|colorText|colorBorder|bgGradient|itemSelected|itemHover|fontFamily|fontSize|\btoken\.|\bcustom\.|widgetData|platformName|installationName|logoUrl|logoAlt|requestAccountUrl', re.I)
TEXT_KEYS = ('label', 'title', 'text', 'description', 'markdown', 'subtitle', 'extra', 'message', 'okLabel', 'errorMessage', 'successMessage')


def strings(node, out):
    if isinstance(node, dict):
        for k, v in node.items():
            if k in TEXT_KEYS and isinstance(v, str) and not v.startswith('${'):
                out.append(v)
            elif k != 'name':
                strings(v, out)
    elif isinstance(node, list):
        for v in node:
            strings(v, out)
    return out


def check_no_field_or_env_name_is_on_screen():
    f = []
    mine = [d for d in CHART.docs if d['kind'] in ('Card', 'Alert', 'Paragraph', 'Markdown', 'Button', 'Divider', 'ColorPicker', 'Input', 'InputNumber', 'Radio',
                                                   'ThemePreview', 'Descriptions', 'Form', 'Tabs', 'PageHeader')
            and (d['metadata']['name'].startswith('settings-theme') or d['metadata']['name'] in
                 ('settings-signin-card', 'settings-signinpage-card', 'settings-portal-card', 'settings-signin-note',
                  'settings-platform-footnote', 'settings-tabs', 'settings-page-header'))]
    expect(f, 'found the Platform tab\'s widgets', len(mine) > 30, True)
    for d in mine:
        wd = copy.deepcopy((d.get('spec') or {}).get('widgetData') or {})
        wd.pop('initialValues', None)
        for text in strings(wd, []):
            if FORBIDDEN.search(text):
                f.append(f'{d["kind"]}/{d["metadata"]["name"]}: "{text[:80]}"')
    # What the RESTAction puts on screen, with every composition and a Theme present.
    for card, rws in read(ALL)['install'].items():
        for r in rws:
            for text in (r['label'], str(r['value'])):
                if FORBIDDEN.search(text):
                    f.append(f'install.{card}: "{text}"')
    # CONTROL: the matcher sees what it is for.
    for bad in ('AUTHN_KUBECONFIG_CRT_EXPIRES_IN', 'token.colorPrimary', 'bgGradientStart'):
        if not FORBIDDEN.search(bad):
            f.append(f'the matcher misses {bad}')
    return f


def check_a_row_holds_its_content_not_columns():
    """A Row's items ARE its columns: Row wraps every child in a grid column sized from the ITEM (`size`,
    xs..xxl). A Col widget inside a Row is a column inside a column, which on 057 left the preview about
    60 px wide and the colour labels cut to two letters. So no Row of the tab holds a Col, each item
    carries its own sizing, and the sizes make a row (24 columns) that stacks below the breakpoint."""
    f = []
    rows_ = [d for d in CHART.docs if d['kind'] == 'Row' and d['metadata']['name'].startswith('settings-theme')]
    expect(f, 'the layout row and the five section rows', len(rows_), 6)
    for d in rows_:
        refs = {r['id']: r for r in d['spec']['resourcesRefs']['items']}
        items = d['spec']['widgetData']['items']
        name = d['metadata']['name']
        expect(f, f'{name}: no Col widget inside a Row', sorted(r['resource'] for r in refs.values() if r['resource'] == 'cols'), [])
        for it in items:
            if 'size' not in it:
                f.append(f'{name}: {it["resourceRefId"]} has no size (it would share the row equally)')
    layout = CHART.get('Row', 'settings-theme-layout')['spec']['widgetData']['items']
    expect(f, 'the form beside the preview from 992 px, each full width below', [(i['size'], i.get('lg')) for i in layout], [(24, 14), (24, 10)])
    expect(f, 'together they fill the row', sum(i['lg'] for i in layout), 24)
    for d in rows_:
        if d['metadata']['name'].startswith('settings-theme-section-'):
            for it in d['spec']['widgetData']['items']:
                if it['md'] not in (12, 24) or it['size'] != 24:
                    f.append(f'{d["metadata"]["name"]}: {it["resourceRefId"]} is not full width on a phone and one or two up from md')
    # What a Row item may carry (the frontend's Row schema): nothing else is sizing.
    for d in rows_:
        for it in d['spec']['widgetData']['items']:
            extra = set(it) - {'resourceRefId', 'size', 'xs', 'sm', 'md', 'lg', 'xl', 'xxl', 'alignment'}
            if extra:
                f.append(f'{d["metadata"]["name"]}: item keys the Row does not read: {sorted(extra)}')
    return f


def check_colour_fields_say_default_when_empty():
    f = []
    colours = [d for d in CHART.docs if d['kind'] == 'ColorPicker']
    expect(f, 'eleven colour fields', len(colours), 11)
    expect(f, 'each says what an empty one means', sorted({d['spec']['widgetData'].get('placeholder') for d in colours}), ['Default'])
    return f


def check_every_ref_of_the_tab_resolves():
    """The referent, not the reference: each widget a Platform-tab widget names, and each RESTAction it
    reads, is rendered, in the namespace the ref says. (A card that named `settings-theme-form` while
    the Form was called `settings-theme` once passed every check above and would have rendered nothing.)"""
    f = []
    defined = {(d['metadata']['name'], d['metadata'].get('namespace')) for d in CHART.docs}
    mine = [d for d in CHART.docs if d['metadata'].get('namespace') == 'krateo-settings' and d['metadata']['name'].startswith('settings-')
            and d['kind'] not in ('Role', 'RoleBinding')]
    expect(f, 'found the tab\'s widgets', len(mine) > 40, True)
    for d in mine:
        for ref in ((d.get('spec') or {}).get('resourcesRefs') or {}).get('items') or []:
            # A ref with no name is a create POST (the body names the object); one in the shell's
            # namespace is data, not a widget of this chart.
            if ref.get('name') and ref.get('namespace') == 'krateo-settings' and (ref['name'], ref['namespace']) not in defined:
                f.append(f'{d["kind"]}/{d["metadata"]["name"]} refs {ref["name"]} @ {ref["namespace"]}: not rendered')
        api = (d.get('spec') or {}).get('apiRef')
        if api and (api['name'], api['namespace']) not in defined:
            f.append(f'{d["kind"]}/{d["metadata"]["name"]} reads RESTAction {api["name"]} @ {api["namespace"]}: not rendered')
    # Everything the form lays out is reachable from the form: the layout, then each section, then each field.
    names = {d['metadata']['name'] for d in mine}
    reachable, todo = set(), ['settings-theme-form']
    while todo:
        cur = todo.pop()
        if cur in reachable or cur not in names:
            continue
        reachable.add(cur)
        doc = next(d for d in mine if d['metadata']['name'] == cur)
        todo += [r['name'] for r in ((doc.get('spec') or {}).get('resourcesRefs') or {}).get('items') or []
                 if r.get('name') and r.get('namespace') == 'krateo-settings']
    orphans = sorted(n for n in names if n.startswith('settings-theme-') and n not in reachable
                     and n not in ('settings-theme-card', 'settings-theme-audit-link', 'settings-theme-failed', 'settings-theme-failed-alert',
                                   'settings-theme-retry', 'settings-theme-intro', 'settings-theme-reset'))
    expect(f, 'every form widget is reachable from the form', orphans, [])
    return f


CHECKS = [check_the_theme_read_has_three_states, check_the_form_opens_on_every_field, check_the_submit_action_follows_the_read,
          check_save_rebuilds_the_themes_nesting, check_cleared_fields_are_removed_by_update_and_never_sent_by_create,
          check_save_confirmation_lists_every_field, check_reset_replaces_the_spec_with_nothing, check_the_theme_card_follows_the_read,
          check_the_failed_state_is_one_alert_and_try_again, check_session_length_is_read_from_authn,
          check_sign_in_page_is_read_from_the_frontend_composition, check_portal_card_is_read_from_the_portal_and_frontend_compositions,
          check_compositions_are_found_through_their_definition, check_no_secret_is_read, check_the_ui_is_the_themes_only_writer,
          check_rbac_is_narrow_and_namespaced, check_settings_is_two_tabs_and_new_user_belongs_to_users,
          check_install_time_cards_are_marked_and_read_only, check_no_field_or_env_name_is_on_screen,
          check_every_ref_of_the_tab_resolves, check_a_row_holds_its_content_not_columns, check_colour_fields_say_default_when_empty]


def resolve_widgets():
    """Every widget of the tab, resolved as snowplow serves it, for the CRD check."""
    out = read(ALL)
    absent = read({'themeError': [STATUS_404]})
    for d in CHART.docs:
        if d['metadata'].get('namespace') != 'krateo-settings' or not d['metadata']['name'].startswith('settings-'):
            continue
        if d['kind'] in ('Role', 'RoleBinding', 'RESTAction', 'Namespace'):
            continue
        for label, ra_out in (('present', out), ('absent', absent)):
            if (d['spec'].get('apiRef') or {}).get('name') == RA:
                tbi.resolved_widget(CHART, d['kind'], d['metadata']['name'], ra_out, {}, f'{d["kind"]}/{d["metadata"]["name"]} ({label})')
        if not (d['spec'].get('apiRef') or {}).get('name') == RA:
            tbi.RESOLVED.append((f'{d["kind"]}/{d["metadata"]["name"]}', copy.deepcopy(d)))


def main():
    global CHART, CRDS
    args = sys.argv[1:]
    if '--crds' in args:
        i = args.index('--crds')
        CRDS = args[i + 1]
        del args[i:i + 2]
    CHART = tbi.Chart(tbi.render_portal_and_pages())
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, KeyError, TypeError, StopIteration) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if CRDS:
        total += 1
        resolve_widgets()
        problems = tbi.validate_resolved(CRDS)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if CRDS else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
