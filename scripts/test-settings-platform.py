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
  6b. Language (X2): the Platform's default language is ConfigMap portal-language, key defaultLocale. Its
     own card under the Theme (not a row of the Theme form: a theme reset would wipe it), the same three
     read states, create-or-update by the read, its refusal said in the apiserver's words, and its own
     narrow Role (create namespace-wide, get/update/patch on portal-language alone).
  7. Settings is three tabs (Users, Platform, Marketplace); "New user" is the Users panel's action and appears nowhere else.
  8. Nothing on screen is a field or environment name.
Each is checked on fixtures shaped like the objects they were written against. With --crds DIR (a
frontend-crds chart) every widget and every Theme body is also validated against its CRD.

Usage: test-settings-platform.py [--crds DIR | --floor]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(flags=('--floor',), valued=('--crds',))
import copy
import importlib.util
import json
import os
import re
import sys


# A namespace as the access stage hands it on: its name and its creation time; a namespace with no creation time is left out (see
# audit.access).
NS_CREATED = '2026-12-22T10:00:00Z'
NS_SINCE = 1797933595  # NS_CREATED minus 5 seconds


def nsl(names, created=NS_CREATED):
    return [{'name': n, 'created': created} for n in names]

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
                'custom.menu.itemSelectedBg', 'custom.menu.itemSelectedColor']


def ra_spec():
    return CHART.get('RESTAction', RA)['spec']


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
           {k: saved[k] for k in ('mode', 'token.colorPrimary', 'token.fontSize', 'custom.sidebar.bgGradientStart')},
           {'mode': 'light', 'token.colorPrimary': '#1668dc', 'token.fontSize': 14, 'custom.sidebar.bgGradientStart': '#0f2a4a'})
    expect(f, 'a logo an older Theme still carries is not offered by the Theme form (the Logo and symbol card owns it)', [k for k in saved if k.startswith('logo')], [])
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
    # The namespace is on the ref: snowplow's `allowed` is a create check IN it, and an empty one is the
    # cluster-wide check, which a namespaced editor (editorGroups) fails, so the save would send nothing.
    expect(f, 'create is a POST to the collection in the Theme\'s namespace: no name',
           {k: create.get(k) for k in ('verb', 'resource', 'name', 'namespace')}, {'verb': 'POST', 'resource': 'themes', 'name': None, 'namespace': NS})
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
        'custom.menu.itemSelectedColor': '#fafafa'}
NESTED = {'mode': 'dark',
          'token': {'fontSize': 16, 'fontFamily': 'Syne, sans-serif', 'colorPrimary': '#ff0000', 'colorBgContainer': '#111111',
                    'colorBgLayout': '#222222', 'colorBorder': '#333333', 'colorText': '#eeeeee'},
          'custom': {'sidebar': {'bgGradientStart': '#000000', 'bgGradientEnd': '#0a0a0a'},
                     'menu': {'itemColor': '#cccccc', 'itemHoverColor': '#ffffff', 'itemSelectedBg': '#444444', 'itemSelectedColor': '#fafafa'}}}


def check_save_rebuilds_the_themes_nesting():
    f = []
    for action in ('save-create', 'save-update'):
        body = save_body(action, FULL)
        expect(f, f'{action}: the form\'s flat values become the Theme\'s own shape', body, NESTED)
        f.extend(f'{action}: {e}' for e in theme_crd_errors(body))
    return f


def check_cleared_fields_are_removed_by_update_and_never_sent_by_create():
    f = []
    emptied = {**FULL, 'token.colorBorder': '', 'custom.menu.itemColor': '', 'custom.menu.itemHoverColor': '', 'custom.menu.itemSelectedBg': '', 'custom.menu.itemSelectedColor': '', 'token.fontSize': None}
    update = save_body('save-update', emptied)
    expect(f, 'update: an emptied field is null, which a merge-patch removes',
           (update['token']['colorBorder'], update['token']['fontSize']), (None, None))
    expect(f, 'update: a group emptied whole is null, not an empty object that would linger', update['custom']['menu'], None)
    create = save_body('save-create', emptied)
    expect(f, 'create: nothing empty is sent, at any depth', json.dumps(create).count('null'), 0)
    expect(f, 'create: the emptied group is absent', 'menu' in create.get('custom', {}), False)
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
    footer = spec['widgetData'].get('footer') or []
    return [i['resourceRefId'] for i in items], [i['resourceRefId'] for i in footer]


def check_the_theme_card_follows_the_read():
    f = []
    expect(f, 'a Theme exists: intro and form; nothing in the footer', card_children('present', ALL),
           (['settings-theme-intro', 'settings-theme-form'], []))
    head = {e['forPath']: e['expression'] for e in CHART.get('Flex', 'settings-theme-header')['spec']['widgetDataTemplate']}['items'][2:-1]
    drawn = lambda state: [i['resourceRefId'] for i in tbi.jq(head, {'theme': {'state': state}})]  # noqa: E731
    expect(f, 'Reset is in the header\'s menu, away from Save, and only when there is a Theme to reset', (drawn('present'), drawn('absent'), [i['resourceRefId'] for i in CHART.get('Dropdown', 'settings-theme-more')['spec']['widgetData']['items']]),
           (['settings-theme-audit-link', 'settings-theme-more'], ['settings-theme-audit-link'], ['settings-theme-reset']))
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
    a copy of authn's default kept here. the demo cluster's Authn composition has no env at all, so reading the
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
    # A missing value never moves another one: with NO subtitle, only the Subtitle row changes, in every card.
    sub = {**FRONTEND, 'spec': {**FRONTEND['spec'], 'login': {k: v for k, v in FRONTEND['spec']['login'].items() if k != 'subtitle'}}}
    a, b = read(ALL), read({**ALL, 'frontend': sub})
    expect(f, 'no subtitle: the Subtitle row says "Not set"', rows(b, 'signInPage')['Subtitle'], 'Not set')
    expect(f, 'no subtitle: every other row of every card keeps its own value',
           {c: {k: v for k, v in rows(b, c).items() if (c, k) != ('signInPage', 'Subtitle')} for c in a['install']},
           {c: {k: v for k, v in rows(a, c).items() if (c, k) != ('signInPage', 'Subtitle')} for c in a['install']})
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
    # Both key families, in the frontend's order: AGENTIKO_ wins when present (an empty string is present), else AUTOPILOT_.
    fam = lambda cfg: (lambda g: (g['Agentiko'], g['Voice input']))(rows(read({**ALL, 'frontend': comp({'config': cfg})}), 'portal'))
    expect(f, 'AGENTIKO_ keys alone', fam({'AGENTIKO_API_BASE_URL': 'https://gw.example', 'AGENTIKO_VOICE_TRANSCRIBE_URL': 'https://gw.example/stt'}), ('On', 'On'))
    expect(f, 'AGENTIKO_AVAILABLE false switches it off', fam({'AGENTIKO_API_BASE_URL': 'https://gw.example', 'AGENTIKO_AVAILABLE': 'false'}), ('Off', 'Off'))
    expect(f, 'AUTOPILOT_ keys alone still read', fam({'AUTOPILOT_API_BASE_URL': 'https://gw.example', 'AUTOPILOT_VOICE_TRANSCRIBE_URL': 'https://gw.example/stt'}), ('On', 'On'))
    expect(f, 'both: AGENTIKO_ wins (an empty endpoint is present, so Off)', fam({'AGENTIKO_API_BASE_URL': '', 'AUTOPILOT_API_BASE_URL': 'https://old.example'}), ('Off', 'Off'))
    expect(f, 'both: AGENTIKO_ available wins over AUTOPILOT_ false', fam({'AGENTIKO_AVAILABLE': 'true', 'AUTOPILOT_AVAILABLE': 'false', 'AGENTIKO_API_BASE_URL': 'https://gw.example'})[0], 'On')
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
           sorted(s['errorKey'] for s in ra['spec']['api']), sorted(['themeError', 'languageError', 'brandError', 'mayBrandPatchError', 'authnConfigError', 'docsLinksError'] + [f'{k}{sfx}Error' for k in ('frontend', 'portal') for sfx in ('', 'Def')]))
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
    expect(f, 'two tabs, in order', [(t['label'], t['resourceRefId']) for t in tabs], [('Users', 'settings-tab-users'), ('Platform', 'settings-tab-platform'), ('Marketplace', 'settings-tab-marketplace')])
    header = CHART.get('PageHeader', 'settings-page-header')['spec']
    expect(f, 'the header has no action (it would show on both tabs)', header['widgetData'].get('items'), None)
    users = CHART.get('Card', 'settings-users-card')['spec']
    expect(f, 'New user is the Users panel\'s action', users['widgetData']['extraRefId'], 'settings-user-create-cta')
    holders = sorted(d['metadata']['name'] for d in CHART.docs if 'settings-user-create-cta' in json.dumps(d.get('spec') or {}) and d['kind'] != 'Button')
    expect(f, 'and no other widget refers to it', holders, ['settings-users-card'])
    platform = [i['resourceRefId'] for i in CHART.get('Flex', 'settings-tab-platform')['spec']['widgetData']['items']]
    expect(f, 'the Platform tab: Theme, Logo and symbol, Language, one install-time panel (no footnote)', platform,
           ['settings-theme-card', 'settings-brand-card', 'settings-language-card', 'settings-install-card'])
    if any(d['metadata']['name'] == 'settings-platform-footnote' for d in CHART.docs):
        f.append('the footnote about work tracked elsewhere is still rendered: it was internal status text')
    return f


def check_install_time_cards_are_marked_and_read_only():
    """One "Set at install time" panel holds the three groups of read-only facts (sign-in page rows prefixed so "Installation
    name" is not ambiguous beside "Platform name"); it holds no control and says why it is not editable."""
    f = []
    wd = CHART.get('Card', 'settings-install-card')['spec']['widgetData']
    expect(f, 'the panel', (wd['title'], wd['extra'], wd['extraVariant']), ('Set at install time', 'Read-only here', 'tag'))
    kinds = [r['resource'] for r in CHART.get('Card', 'settings-install-card')['spec']['resourcesRefs']['items']]
    expect(f, 'the panel holds no control', [k for k in kinds if k in ('forms', 'buttons', 'inputs')], [])
    for old in ('settings-signin-card', 'settings-signinpage-card', 'settings-portal-card'):
        if any(d['metadata']['name'] == old for d in CHART.docs):
            f.append(f'{old} is still rendered beside the merged panel')
    out = read(ALL)
    doc = tbi.resolved_widget(CHART, 'Table', 'settings-install-facts', out, {}, 'settings-install-facts')
    rows = [{c['valueKey']: c for c in r} for r in doc['spec']['widgetData']['dataSource']]
    items = [{'label': r['setting']['stringValue'], 'labelKey': r['setting'].get('stringValueKey', ''), 'value': r['value']['stringValue'],
              'valueKey': r['value'].get('stringValueKey', '')} for r in rows]
    expect(f, 'the sign-in page rows say what they belong to', [i['label'] for i in items if i['label'].startswith('Sign-in page · ')][:2], ['Sign-in page · Installation name', 'Sign-in page · Logo'])
    expect(f, 'every row is keyed', [i['label'] for i in items if not i.get('labelKey', '').startswith(('app.settings.install.row-', 'app.settings.install.sign-in-page-'))], [])
    expect(f, 'the rows are the three groups together', len(items), sum(len(v) for v in out['install'].values()))
    # "How to change" on every row: an inline action opening the address the installation publishes, only when there is one (http or https).
    wdt = doc['spec']['widgetData']
    expect(f, 'every row has a "How to change" link beside it (an inline row action to the row\'s address), and no address means no link',
           ([(a['actionId'], a.get('inline'), a.get('visibleWhenKey')) for a in wdt['rowActions']], wdt['actions']['navigate'],
            {r['hasHow']['stringValue'] for r in rows}, {r['howUrl']['stringValue'] for r in rows}),
           ([('how-to-change', True, 'hasHow')], [{'id': 'how-to-change', 'type': 'navigate', 'pathValueKey': 'howUrl'}], {'false'}, {''}))
    # A PHONE: the pinned "How to change" column is ~95 px and the card ~358 px inside, so the two data columns must be able to share ~260 px: with minimum widths that add up
    # to more (200 + 240 was measured at 390), the table scrolls sideways and the pinned column covers the Value column, so the values are not seen.
    cols = {c['valueKey']: c.get('minWidth') for c in wdt['columns']}
    expect(f, 'on a phone the Value column is stacked under the setting (stackBelow), never cut beside the pinned link column', [c.get('stackBelow') for c in wdt['columns'] if c['valueKey'] == 'value'], [480])
    expect(f, 'Setting and Value together fit a phone beside the pinned link column (their minimum widths add up to 260 or less: 100 and 140)', (sum(cols.values()) <= 260, sorted(cols)), (True, ['setting', 'value']))
    docs = {'kind': 'ConfigMap', 'data': {'installSettingsUrl': 'https://docs.example/settings'}}
    linked = tbi.resolved_widget(CHART, 'Table', 'settings-install-facts', read({**ALL, 'docsLinks': docs}), {}, 'linked')['spec']['widgetData']['dataSource']
    cells_of = [{c['valueKey']: c['stringValue'] for c in r} for r in linked]
    expect(f, 'a configured address is on every row', {(c['hasHow'], c['howUrl']) for c in cells_of}, {('true', 'https://docs.example/settings')})
    for bad in ('javascript:alert(1)', 'ftp://x', '/relative', ''):
        refused = read({**ALL, 'docsLinks': {'data': {'installSettingsUrl': bad}}})
        expect(f, f'an address that is not http(s) is no link: {bad!r}', refused['howToChangeUrl'], '')
    note = CHART.get('Paragraph', 'settings-signin-note')['spec']['widgetData']['text']
    expect(f, 'sign-in says why it is not editable', 'installer' in note and 'read-only here' in note, True)
    card = CHART.get('Card', 'settings-install-card')['spec']['widgetData']['items']
    expect(f, 'the explanation is the panel description, above the rows', [i['resourceRefId'] for i in card], ['settings-signin-note', 'settings-install-facts'])
    # Every value that is not the operator's own words is keyed: the three states and the session length. The operator's names,
    # URLs, headline and highlights stay as written.
    bare = [i['label'] for i in items if i['value'] in ('On', 'Off', 'Not set', 'Not available') and not i.get('valueKey')]
    expect(f, 'no stock value is left unkeyed', bare, [])
    out2 = read({**ALL, 'frontend': None, 'portal': None, 'authnConfig': {'expiresIn': '90m'}})
    expect(f, 'the session length carries its count', {k: out2['install']['signIn'][0].get(k) for k in ('valueKey', 'valueParams')},
           {'valueKey': 'app.settings.install.value-session-minutes', 'valueParams': {'count': 90}})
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
                 ('settings-install-card', 'settings-signin-note', 'settings-tabs', 'settings-page-header'))]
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
    xs..xxl). A Col widget inside a Row is a column inside a column, which on the demo cluster left the preview about
    60 px wide and the colour labels cut to two letters. So no Row of the tab holds a Col, each item
    carries its own sizing, and the sizes make a row (24 columns) that stacks below the breakpoint."""
    f = []
    rows_ = [d for d in CHART.docs if d['kind'] == 'Row' and d['metadata']['name'].startswith('settings-theme')]
    expect(f, 'the layout row, the sidebar-and-menu row and the four section rows', len(rows_), 6)
    for d in rows_:
        refs = {r['id']: r for r in d['spec']['resourcesRefs']['items']}
        items = d['spec']['widgetData']['items']
        name = d['metadata']['name']
        expect(f, f'{name}: no Col widget inside a Row', sorted(r['resource'] for r in refs.values() if r['resource'] == 'cols'), [])
        for it in items:
            if 'size' not in it:
                f.append(f'{name}: {it["resourceRefId"]} has no size (it would share the row equally)')
    layout = CHART.get('Row', 'settings-theme-layout')['spec']['widgetData']['items']
    expect(f, 'Appearance and Colours beside the preview from 992 px, each full width below, then the rest across the whole card',
           [(i['resourceRefId'], i['size'], i.get('lg')) for i in layout],
           [('settings-theme-left', 24, 14), ('settings-theme-preview-col', 24, 10), ('settings-theme-rest', 24, None)])
    expect(f, 'the first two fill a row', sum(i['lg'] for i in layout if 'lg' in i), 24)
    expect(f, 'the row aligns its items to the top, so the preview does not stretch', CHART.get('Row', 'settings-theme-layout')['spec']['widgetData'].get('alignment'), 'top')
    rest = CHART.get('Flex', 'settings-theme-rest')['spec']['widgetData']['items']
    expect(f, 'the left column holds Appearance, then Colours', [i['resourceRefId'] for i in CHART.get('Flex', 'settings-theme-left')['spec']['widgetData']['items']],
           ['settings-theme-section-appearance', 'settings-theme-section-colours'])
    expect(f, 'Sidebar and Menu share one row, under both (the logo is its own card)', [i['resourceRefId'] for i in rest],
           ['settings-theme-sidebar-menu'])
    sm = CHART.get('Row', 'settings-theme-sidebar-menu')['spec']['widgetData']['items']
    expect(f, 'Sidebar (2 fields) and Menu (4) fill the row from lg: 8 and 16 of 24', [(i['resourceRefId'], i['size'], i.get('lg')) for i in sm],
           [('settings-theme-section-sidebar', 24, 8), ('settings-theme-section-menu', 24, 16)])
    # Colours are three to a row (8 of 24 of the fields' column): narrower, the control's own placeholder was cut at 1240 px in Italian.
    LG = {'colours': 8, 'sidebar': 12}
    for d in rows_:
        if d['metadata']['name'].startswith('settings-theme-section-'):
            for it in d['spec']['widgetData']['items']:
                if it['md'] not in (12, 24) or it['size'] != 24:
                    f.append(f'{d["metadata"]["name"]}: {it["resourceRefId"]} is not full width on a phone and one or two up from md')
                sec = d['metadata']['name'][len('settings-theme-section-'):-len('-fields')]
                want = 12 if it['md'] == 24 else LG.get(sec, 6)
                if sec != 'appearance' and it.get('lg') != want:
                    f.append(f'{d["metadata"]["name"]}: {it["resourceRefId"]} is not {want} of 24 from lg (colours three to a row, sidebar two up, menu four up)')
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
                     and n not in ('settings-theme-card', 'settings-theme-audit-link', 'settings-theme-audit', 'settings-theme-failed', 'settings-theme-failed-alert',
                                   'settings-theme-retry', 'settings-theme-intro', 'settings-theme-reset', 'settings-theme-header', 'settings-theme-more'))
    expect(f, 'every form widget is reachable from the form', orphans, [])
    return f


# ---------------------------------------------------------------------------------------------
# 7. the Language card (X2)
# ---------------------------------------------------------------------------------------------

LANG_CM = {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'portal-language', 'namespace': NS, 'resourceVersion': '9'},
           'data': {'defaultLocale': 'it'}}
LANG_404 = {'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'message': 'configmaps "portal-language" not found'}


def lang_form():
    return CHART.get('Form', 'settings-language-form')['spec']


def check_the_language_read_has_two_states():
    f = []
    expect(f, 'a ConfigMap that exists', read({**ALL, 'language': LANG_CM})['language'], {'state': 'present', 'initialValues': {'defaultLocale': 'it'}})
    expect(f, 'an empty one (as the portal chart ships it) opens as English',
           read({**ALL, 'language': {**LANG_CM, 'data': None}})['language'], {'state': 'present', 'initialValues': {'defaultLocale': 'en'}})
    # The chart ships it, and the form only patches: a 404 is a failure, never a first run.
    for label, data in [('a 404', {'languageError': [LANG_404]}), ('a 403', {'languageError': [STATUS_403]}),
                        ('a 5xx', {'languageError': [{'kind': 'Status', 'code': 503}]}), ('nothing came back (prewarm)', {})]:
        expect(f, f'{label} is "failed"', read(data)['language']['state'], 'failed')
    expect(f, 'a value the portal has no catalog for opens as English',
           read({'language': {**LANG_CM, 'data': {'defaultLocale': 'fr'}}})['language']['initialValues'], {'defaultLocale': 'en'})
    expect(f, 'the Theme is read on its own', read({'themeError': [STATUS_404], 'language': LANG_CM})['theme']['state'], 'absent')
    return f


def check_the_language_select_is_each_language_in_its_own():
    f = []
    sel = CHART.get('Select', 'settings-language-default')['spec']['widgetData']
    expect(f, 'the field is defaultLocale, labelled', (sel['name'], sel['label']), ('defaultLocale', 'Default language'))
    expect(f, 'English and Italiano, each in its own language, nothing else', sel['options'],
           [{'label': 'English', 'value': 'en'}, {'label': 'Italiano', 'value': 'it'}])
    return f


def check_the_language_form_only_patches():
    f = []
    spec = lang_form()
    entry = {e['forPath']: e['expression'] for e in spec['widgetDataTemplate']}
    expect(f, 'no submit-action switch: there is no create', 'submitActionId' in entry, False)
    expect(f, 'the one submit action is the update', spec['widgetData']['submitActionId'], 'save-update')
    expect(f, 'the form opens on the read\'s value', tbi.jq(entry['initialValues'][2:-1].strip(), read({'language': LANG_CM})), {'defaultLocale': 'it'})
    actions = {a['id']: a for a in spec['widgetData']['actions']['rest']}
    expect(f, 'one action, an update', sorted(actions), ['save-update'])
    refs = {r['id']: r for r in spec['resourcesRefs']['items']}
    expect(f, 'no POST anywhere in the form', [r['id'] for r in refs.values() if r.get('verb') == 'POST'], [])
    update = refs[actions['save-update']['resourceRefId']]
    expect(f, 'update is a PATCH of portal-language in the shell\'s namespace',
           {k: update.get(k) for k in ('verb', 'apiVersion', 'resource', 'name', 'namespace')},
           {'verb': 'PATCH', 'apiVersion': 'v1', 'resource': 'configmaps', 'name': 'portal-language', 'namespace': NS})
    expect(f, 'update sends a merge-patch', actions['save-update']['headers'], ['Content-Type: application/merge-patch+json'])
    action = actions['save-update']
    o = {x['name']: x['value'] for x in action['payloadToOverride']}
    expect(f, 'it writes the form\'s value under data.defaultLocale and nothing else',
           (o['data.defaultLocale'], sorted(o)), ('${ .json.defaultLocale }', ['data.defaultLocale']))
    expect(f, 'it sends the language chosen', tbi.jq(o['data.defaultLocale'][2:-1].strip(), {'json': {'defaultLocale': 'it'}}), 'it')
    expect(f, 'it asks first, in the dialog\'s words', (action['confirmation']['title'], action['confirmation']['message'], action['confirmation']['okLabel']),
           ('Save the default language?', 'This changes the default language for everyone on this Platform who has not chosen their own. '
            'The change is recorded in the audit trail under your name.', 'Save language'))
    bc = spec['widgetData']['buttonConfig']
    expect(f, 'the buttons', (bc['primary']['label'], bc['secondary']['label']), ('Save language', 'Discard changes'))
    expect(f, 'Save is off until something changed', spec['widgetData']['submitDisabledWhenPristine'], True)
    return f


def check_a_roll_cannot_revert_the_default_language():
    """The chart ships portal-language EMPTY. The composition controller merges three ways (last manifest,
    new manifest, live object) and only touches keys a manifest names, so with no `data` here a roll leaves
    the admin's `data.defaultLocale` alone. Any key under `data` would make the chart a second writer."""
    f = []
    cms = [d for d in CHART.docs if d['kind'] == 'ConfigMap' and d['metadata']['name'] == 'portal-language']
    expect(f, 'the portal chart ships portal-language once', len(cms), 1)
    cm = cms[0]
    expect(f, 'in the shell\'s namespace', cm['metadata']['namespace'], NS)
    expect(f, 'with NO data keys (absent or empty): a roll names no key to set or reset', sorted((cm.get('data') or {}).keys()), [])
    expect(f, 'no binaryData either', sorted((cm.get('binaryData') or {}).keys()), [])
    expect(f, 'an uninstall keeps what an admin chose', (cm['metadata'].get('annotations') or {}).get('helm.sh/resource-policy'), 'keep')
    return f


def check_a_refused_language_save_is_said_in_the_apiservers_words():
    f = []
    actions = {a['id']: a for a in lang_form()['widgetData']['actions']['rest']}
    forbidden = {'response': {'code': 403, 'reason': 'Forbidden',
                              'message': 'configmaps "portal-language" is forbidden: User "x" cannot patch resource "configmaps" in API group "" in the namespace "krateo-system"'}}
    got = tbi.jq(actions['save-update']['errorMessage'][2:-1].strip(), forbidden)
    expect(f, 'the Theme\'s error pattern: what was not saved, then the apiserver\'s words', got,
           'The default language was not saved. ' + forbidden['response']['message'])
    expect(f, 'an update of a ConfigMap that is gone says reload', 'Reload the page' in tbi.jq(actions['save-update']['errorMessage'][2:-1].strip(),
           {'response': {'code': 404, 'reason': 'NotFound'}}), True)
    return f


def lang_children(data):
    spec = CHART.get('Card', 'settings-language-card')['spec']
    tmpl = {e['forPath']: e['expression'] for e in spec['widgetDataTemplate']}
    return [i['resourceRefId'] for i in tbi.jq(tmpl['items'][2:-1].strip(), read(data))]


def check_the_language_card_follows_the_read_and_sits_under_the_theme():
    f = []
    expect(f, 'the ConfigMap is there: intro and form', lang_children({'language': LANG_CM}), ['settings-language-intro', 'settings-language-form'])
    expect(f, 'no ConfigMap to patch: ONE failure flex and no form', lang_children({'languageError': [LANG_404]}), ['settings-language-failed'])
    expect(f, 'unreadable: ONE failure flex and no form', lang_children({'languageError': [STATUS_403]}), ['settings-language-failed'])
    expect(f, 'with no read the card holds no form',
           [i['resourceRefId'] for i in CHART.get('Card', 'settings-language-card')['spec']['widgetData']['items']], ['settings-language-failed'])
    wd = CHART.get('Card', 'settings-language-card')['spec']['widgetData']
    expect(f, 'an outlined card with an eyebrow title and the audit link as its extra', (wd['title'], wd['titleVariant'], wd['variant'], wd['extraRefId']),
           ('Language', 'eyebrow', 'outlined', 'settings-language-audit-link'))
    expect(f, 'the audit link (the text is read from the trail, section 8)', CHART.get('Markdown', 'settings-language-audit-link')['spec']['widgetData']['markdown'], '[**Changes to the language →**](/audit)')
    expect(f, 'the intro copy', CHART.get('Paragraph', 'settings-language-intro')['spec']['widgetData']['text'],
           'The language everyone on this Platform sees until they choose their own. People change theirs from the account menu. Changes are recorded in the audit trail.')
    # One signal with the account menu: user-locale's `available` (the menu's switcher is on only when it is true).
    intro = CHART.get('Paragraph', 'settings-language-intro')['spec']
    expect(f, 'the intro reads the shell\'s own user-locale, as the caller (the menu\'s signal)',
           (intro['apiRef']['name'], intro.get('identityContext')), ('user-locale', ['username']))
    key = lambda out: tbi.resolved_widget(CHART, 'Paragraph', 'settings-language-intro', out, {}, 'language intro')['spec']['widgetData']['textKey']
    expect(f, 'personal choice available: people change theirs from the menu', key({'state': 'ready', 'available': True}), 'app.settings.language.intro')
    for state in ('disabled', 'unreadable', 'anonymous'):
        expect(f, f'no personal store ({state}): the shared sentence, as the menu says it is off', key({'state': state, 'available': False}), 'app.settings.language.intro-shared')
    expect(f, 'a read that answered nothing is the shared sentence too (the menu\'s switcher is off with no read)', key({}), 'app.settings.language.intro-shared')
    flex = CHART.get('Flex', 'settings-language-failed')['spec']
    expect(f, 'the failure is an Alert and the Theme\'s Try again', sorted(r['resource'] for r in flex['resourcesRefs']['items']), ['alerts', 'buttons'])
    expect(f, 'it says why the form is hidden', 'hidden to avoid saving over it' in CHART.get('Alert', 'settings-language-failed-alert')['spec']['widgetData']['description'], True)
    # Its own card: the Theme form and the Theme reset know nothing of the language.
    theme_text = json.dumps([CHART.get('Form', 'settings-theme-form')['spec'], CHART.get('Button', 'settings-theme-reset')['spec']])
    expect(f, 'the Theme form and its reset never mention the language', 'defaultLocale' in theme_text or 'portal-language' in theme_text, False)
    return f


def check_language_editors_have_a_narrow_namespaced_role():
    f = []
    role = next(d for d in CHART.docs if d['kind'] == 'Role' and d['metadata']['name'] == 'admins-edit-language')
    expect(f, 'in the shell\'s namespace, where the ConfigMap lives', role['metadata']['namespace'], NS)
    expect(f, 'no create: the ConfigMap is shipped, the form only patches', [r for r in role['rules'] if 'create' in r['verbs']], [])
    expect(f, 'get, update and patch on portal-language alone',
           [(r['resources'], r.get('resourceNames'), sorted(r['verbs'])) for r in role['rules']],
           [(['configmaps'], ['portal-language'], ['get', 'patch', 'update'])])
    expect(f, 'no delete, no list, no watch, no wildcard', [v for r in role['rules'] for v in r['verbs'] if v in ('delete', 'list', 'watch', '*', 'deletecollection')], [])
    expect(f, 'the core group only', sorted({g for r in role['rules'] for g in r['apiGroups']}), [''])
    bind = next(d for d in CHART.docs if d['kind'] == 'RoleBinding' and d['metadata']['name'] == 'admins-edit-language')
    expect(f, 'bound to the editor group, in that namespace', (bind['subjects'], bind['metadata']['namespace']),
           ([{'kind': 'Group', 'name': 'admins', 'apiGroup': 'rbac.authorization.k8s.io'}], NS))
    expect(f, 'no cluster-scoped grant', [d['metadata']['name'] for d in CHART.docs if d['kind'] in ('ClusterRole', 'ClusterRoleBinding') and 'language' in d['metadata']['name']], [])
    return f


def check_save_model_and_contrast():
    """SET-6: the Platform tab's forms use the unsaved-changes bar (frontend unsavedChangesBar: a bar pinned to the bottom of the window once a
    value changed, with Discard and Save), and the theme sample checks the text's contrast before the theme is saved (ThemePreview contrastCheck)."""
    f = []
    w = {(d['kind'], d['metadata']['name']): d['spec']['widgetData'] for d in CHART.docs if 'widgetData' in (d.get('spec') or {})}
    expect(f, 'the theme and language forms show the unsaved-changes bar, Save disabled while nothing changed',
           [(w[('Form', n)].get('unsavedChangesBar'), w[('Form', n)].get('submitDisabledWhenPristine')) for n in ('settings-theme-form', 'settings-language-form', 'settings-brand-form')],
           [(True, True)] * 3)
    expect(f, 'the theme sample checks the contrast of the text it shows', w[('ThemePreview', 'settings-theme-preview')].get('contrastCheck'), True)
    return f


# ---------------------------------------------------------------------------------------------
# 8. "Last changed by" on the Theme and the Language, from the audit trail (SET-6, #876)
# ---------------------------------------------------------------------------------------------

# ---------------------------------------------------------------------------------------------
# 6c. Logo and symbol: the Platform's own mark is ConfigMap portal-brand, key brand.json
# ---------------------------------------------------------------------------------------------

PNG = 'data:image/png;base64,iVBORw0KGgo='
SVG = 'data:image/svg+xml;base64,PHN2Zz48L3N2Zz4='


def brand_cm(brand_json=None):
    cm = {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'portal-brand', 'namespace': NS, 'resourceVersion': '3'}}
    if brand_json is not None:
        cm['data'] = {'brand.json': brand_json}
    return cm


BRAND_404 = {'kind': 'Status', 'code': 404, 'reason': 'NotFound', 'message': 'configmaps "portal-brand" not found'}
EMPTY_BRAND = {'logo': '', 'logoAddress': '', 'symbol': '', 'symbolAddress': '', 'logoAlt': ''}


def btn_spec():
    return CHART.get('Button', 'settings-brand-reset')['spec']


def brand_form():
    return CHART.get('Form', 'settings-brand-form')['spec']


def brand_payload(values):
    """The `data` the save sends, for the form's values, and the brand.json inside it, parsed."""
    spec = brand_form()
    o = {x['name']: x['value'] for x in spec['widgetData']['actions']['rest'][0]['payloadToOverride']}
    data = tbi.jq(o['data'][2:-1].strip(), {'json': values})
    return data, json.loads(data['brand.json'])


def check_the_brand_read_has_two_states_and_sorts_each_mark_to_its_field():
    f = []
    expect(f, 'an empty ConfigMap: present, nothing saved', read({**ALL, 'brand': brand_cm()})['brand'], {'state': 'present', 'mayEdit': None, 'locked': False, 'saved': False, 'initialValues': EMPTY_BRAND})
    full = json.dumps({'login': {'logoUrl': SVG, 'symbolUrl': 'https://cdn.example.com/s.png', 'logoAlt': 'Acme'}})
    expect(f, 'a file goes to its file field, an https address to its address field',
           read({**ALL, 'brand': brand_cm(full)})['brand'],
           {'state': 'present', 'mayEdit': None, 'locked': False, 'saved': True, 'initialValues': {**EMPTY_BRAND, 'logo': SVG, 'symbolAddress': 'https://cdn.example.com/s.png', 'logoAlt': 'Acme'}})
    for label, data in [('nothing came back (prewarm)', {}), ('a 5xx', {'brandError': [{'kind': 'Status', 'code': 503}]}), ('a 403 beside a 404', {'brandError': [STATUS_403, BRAND_404]})]:
        expect(f, f'{label} is "failed"', read(data)['brand']['state'], 'failed')
    expect(f, 'a 403 only is "denied": the person may not read the saved brand', read({'brandError': [STATUS_403]})['brand']['state'], 'denied')
    expect(f, 'a 404 is "absent" (a portal older than the card): locked, with its own reason, never a first-run form that cannot save', (read({'brandError': [BRAND_404]})['brand']['state'], read({'brandError': [BRAND_404]})['brand']['locked']), ('absent', True))
    # THE RIGHT: only a clear NO from the access stage locks the card; no answer leaves it usable.
    yes, no = [{'allowed': True}], [{'allowed': False}]
    for label, data, want in [('allowed', {'mayBrandPatch': yes}, (True, False)), ('refused', {'mayBrandPatch': no}, (False, True)), ('no answer', {}, (None, False)),
                              ('an answer that is not one', {'mayBrandPatch': [{}]}, (None, False)), ('the check failed', {'mayBrandPatchError': [STATUS_403]}, (None, False))]:
        b = read({**ALL, 'brand': brand_cm(), **data})['brand']
        expect(f, f'the right, {label}: mayEdit and locked', (b['mayEdit'], b['locked']), want)
    stage = next(st for st in ra_spec()['api'] if st['name'] == 'mayBrandPatch')
    expect(f, 'the access stage asks patch on THE ConfigMap by name, in its namespace, as the caller (RBAC only)', stage['access'], {'verb': 'patch', 'resource': 'configmaps', 'namespace': NS, 'name': 'portal-brand'})
    for label, text in [('not JSON', 'not json'), ('empty', ''), ('a list', '[]'), ('no login', '{"api":{}}'), ('numbers where text belongs', '{"login":{"logoUrl":5}}')]:
        got = read({**ALL, 'brand': brand_cm(text)})['brand']
        expect(f, f'a brand.json that is {label} reads as nothing saved, never as an error', (got['state'], got['saved'] and got['initialValues']['logo'] != ''), ('present', False))
    expect(f, 'the Theme and the language are read on their own', (read({'themeError': [STATUS_404], 'brand': brand_cm()})['theme']['state'], read({'brandError': [BRAND_404], 'language': LANG_CM})['language']['state']), ('absent', 'present'))
    return f


def check_the_brand_form_only_patches_and_builds_the_json_in_jq():
    f = []
    spec = brand_form()
    wd = spec['widgetData']
    actions = {a['id']: a for a in wd['actions']['rest']}
    expect(f, 'one action, an update, no create', (sorted(actions), wd['submitActionId']), (['save-update'], 'save-update'))
    refs = {r['id']: r for r in spec['resourcesRefs']['items']}
    expect(f, 'no POST anywhere in the form', [r['id'] for r in refs.values() if r.get('verb') == 'POST'], [])
    update = refs[actions['save-update']['resourceRefId']]
    expect(f, 'update is a PATCH of portal-brand in the release namespace',
           {k: update.get(k) for k in ('verb', 'apiVersion', 'resource', 'name', 'namespace')},
           {'verb': 'PATCH', 'apiVersion': 'v1', 'resource': 'configmaps', 'name': 'portal-brand', 'namespace': NS})
    expect(f, 'update sends a merge-patch', actions['save-update']['headers'], ['Content-Type: application/merge-patch+json'])
    o = [x['name'] for x in actions['save-update']['payloadToOverride']]
    expect(f, 'it writes `data` as a whole (a dotted name would read brand.json as a path) and nothing else', o, ['data'])
    expect(f, 'the form opens on the read, and is locked by the read\'s own `locked`', dict(e for e in [(x['forPath'], x['expression']) for x in spec['widgetDataTemplate']]),
           {'disabled': '${ (.brand.locked // false) }', 'submitDisabled': '${ (.brand.locked // false) }', 'initialValues': '${ .brand.initialValues }'})
    expect(f, 'Save is off until something changed, in the unsaved bar', (wd['unsavedChangesBar'], wd['submitDisabledWhenPristine']), (True, True))
    c = actions['save-update']['confirmation']
    expect(f, 'it asks first, and says how long it takes and that only https addresses are saved',
           ('It can take up to two minutes until everybody sees it.' in c['message'], 'https://' in c['message'], 'audit trail' in c['message']), (True, True, True))
    # What is sent.
    data, parsed = brand_payload({**EMPTY_BRAND, 'logo': SVG, 'symbol': PNG, 'logoAlt': '  Acme  '})
    expect(f, 'a file and a description: both marks and the trimmed description, under the key brand.json', (list(data), parsed), (['brand.json'], {'login': {'logoUrl': SVG, 'symbolUrl': PNG, 'logoAlt': 'Acme'}}))
    _, parsed = brand_payload({**EMPTY_BRAND, 'logo': SVG, 'logoAddress': 'https://cdn.example.com/l.svg', 'symbolAddress': 'https://cdn.example.com/s.png'})
    expect(f, 'a typed https address wins over the held file', parsed, {'login': {'logoUrl': 'https://cdn.example.com/l.svg', 'symbolUrl': 'https://cdn.example.com/s.png'}})
    _, parsed = brand_payload({**EMPTY_BRAND, 'logoAddress': 'http://cdn.example.com/l.svg', 'symbolAddress': 'javascript:1', 'symbol': 'data:text/html;base64,PGI+'})
    expect(f, 'an http address, a script address and a data address of another type are not saved', parsed, {'login': {}})
    _, parsed = brand_payload(EMPTY_BRAND)
    expect(f, 'nothing chosen saves {"login": {}}, which the frontend reads as nothing saved', parsed, {'login': {}})
    return f


def check_the_brand_fields_are_files_and_addresses_with_the_limits():
    f = []
    docs = {(d['kind'], d['metadata']['name']): d['spec']['widgetData'] for d in CHART.docs if d['metadata']['name'].startswith('settings-brand-') and 'widgetData' in (d.get('spec') or {})}
    for slot, square in (('logo', None), ('symbol', True)):
        w = docs[('FileInput', f'settings-brand-{slot}-file')]
        expect(f, f'the {slot} file: PNG or SVG, 100 KB, cleaned, previewed on the menu',
               (w['name'], w['accept'], w['maxBytes'], w['inspect'], w['preview'], w['surface'], w.get('square')),
               (slot, ['image/png', 'image/svg+xml'], 102400, 'svg', 'image', 'krateo-nav-gradient-start', square))
        a = docs[('Input', f'settings-brand-{slot}-address')]
        expect(f, f'the {slot} address says https', (a['name'], a['placeholder']), (f'{slot}Address', 'https://'))
        expect(f, f'the {slot} address refuses what is not https, in words, at the field', (a['pattern'], a['patternMessage'], a['patternMessageKey']), ('^https://[^\\s]+$', 'Use an address that starts with https://.', 'app.settings.brand.address-https'))
        expect(f, f'the pattern admits an https address and refuses http, a script and a space', [bool(__import__('re').match(a['pattern'], v)) for v in ('https://cdn.example.com/l.svg', 'http://x.example/l.svg', 'javascript:alert(1)', 'https://a b')], [True, False, False, False])
    expect(f, 'the logo has a description, the symbol has none', sorted(n for (k, n) in docs if k == 'Input' and n.endswith('-alt')), ['settings-brand-logo-alt'])
    expect(f, 'the Theme form offers no logo field any more, and no note about the sign-in page',
           sorted(n for (k, n) in [(d['kind'], d['metadata']['name']) for d in CHART.docs] if n.startswith('settings-theme-') and ('logo' in n)), [])
    return f


def check_a_roll_cannot_revert_the_brand():
    f = []
    cms = [d for d in CHART.docs if d['kind'] == 'ConfigMap' and d['metadata']['name'] == 'portal-brand']
    expect(f, 'the portal chart ships portal-brand once', len(cms), 1)
    if cms:
        expect(f, 'with no `data` and no `binaryData` at all: the chart is not a second writer', ('data' in cms[0], 'binaryData' in cms[0]), (False, False))
        expect(f, 'an uninstall keeps what an administrator saved', cms[0]['metadata'].get('annotations', {}).get('helm.sh/resource-policy'), 'keep')
    # NO right for everybody: the logo and name every person sees are served by the frontend from its own mount (/config/brand.json), not read as the caller.
    expect(f, 'no Role or RoleBinding opens portal-brand to everybody signed in', sorted(d['metadata']['name'] for d in CHART.docs if d['kind'] in ('Role', 'RoleBinding') and 'brand' in d['metadata']['name'] and 'edit-brand' not in d['metadata']['name']), [])
    expect(f, 'every grant on portal-brand names a group of editorGroups, none names system:authenticated', sorted(set(sub.get('name') for d in CHART.docs if d['kind'] == 'RoleBinding' and 'edit-brand' in d['metadata']['name'] for sub in d['subjects'])), ['admins'])
    role = next(d for d in CHART.docs if d['kind'] == 'Role' and d['metadata']['name'] == 'admins-edit-brand')
    expect(f, 'editors: get, update and patch on portal-brand alone', [(r['resources'], r['resourceNames'], sorted(r['verbs'])) for r in role['rules']], [(['configmaps'], ['portal-brand'], ['get', 'patch', 'update'])])
    expect(f, 'no cluster-scoped grant', [d['metadata']['name'] for d in CHART.docs if d['kind'] in ('ClusterRole', 'ClusterRoleBinding') and 'brand' in d['metadata']['name']], [])
    return f


def check_the_brand_card_follows_the_read_and_sits_under_the_theme():
    f = []
    card = CHART.get('Card', 'settings-brand-card')['spec']
    wd = card['widgetData']
    exprs = {e['forPath']: e['expression'] for e in card['widgetDataTemplate']}
    kids = lambda data: [i['resourceRefId'] for i in tbi.jq(exprs['items'][2:-1].strip(), data)]  # noqa: E731
    foot = lambda data: [i['resourceRefId'] for i in tbi.jq(exprs['footer'][2:-1].strip(), data)]  # noqa: E731
    ok = read({**ALL, 'brand': brand_cm()})
    expect(f, 'the ConfigMap is there: intro, the dark-background note and form', kids(ok), ['settings-brand-intro', 'settings-brand-dark-note', 'settings-brand-form'])
    expect(f, 'unreadable (a 5xx): ONE failure flex and no form', kids(read({'brandError': [{'kind': 'Status', 'code': 503}]})), ['settings-brand-failed'])
    denied = read({'brandError': [STATUS_403]})
    expect(f, 'a person who may not READ the saved brand: ONLY the reason sentence, no intro, no form, no values, nothing in the footer', (kids(denied), foot(denied)), (['settings-brand-denied'], []))
    expect(f, 'the Platform tab still lists the Logo card for them (it holds the sentence)', [i['resourceRefId'] for i in CHART.get('Flex', 'settings-tab-platform')['spec']['widgetData']['items']].count('settings-brand-card'), 1)
    expect(f, 'CONTROL: who may read but not patch keeps the greyed form with the saved values, not only the sentence', kids(read({**ALL, 'brand': brand_cm(), 'mayBrandPatch': [{'allowed': False}]})), ['settings-brand-denied', 'settings-brand-intro', 'settings-brand-dark-note', 'settings-brand-form'])
    expect(f, 'no ConfigMap (older portal): the reason, then the same form, locked', kids(read({'brandError': [BRAND_404]})), ['settings-brand-absent', 'settings-brand-intro', 'settings-brand-dark-note', 'settings-brand-form'])
    expect(f, 'a clear NO to patching: the reason, then the same form, locked', kids(read({**ALL, 'brand': brand_cm(), 'mayBrandPatch': [{'allowed': False}]})), ['settings-brand-denied', 'settings-brand-intro', 'settings-brand-dark-note', 'settings-brand-form'])
    expect(f, 'allowed or unanswered: no reason shown', (kids(read({**ALL, 'brand': brand_cm(), 'mayBrandPatch': [{'allowed': True}]})), kids(ok)), (['settings-brand-intro', 'settings-brand-dark-note', 'settings-brand-form'],) * 2)
    # the locked state reaches the widgets: the form's fields and Save, the reset button (greyed with the sentence), and the sentence is a catalog key
    fw = {e['forPath']: e['expression'] for e in CHART.get('Form', 'settings-brand-form')['spec']['widgetDataTemplate']}
    bw = {e['forPath']: e['expression'] for e in btn_spec()['widgetDataTemplate']}
    lk = lambda expr, data: tbi.jq(expr[2:-1].strip(), data)  # noqa: E731
    expect(f, 'locked: the form is disabled and Save is off; not locked: usable', (lk(fw['disabled'], {'brand': {'locked': True}}), lk(fw['submitDisabled'], {'brand': {'locked': True}}), lk(fw['disabled'], {'brand': {'locked': False}}), lk(fw['submitDisabled'], {'brand': {}})), (True, True, False, False))
    expect(f, 'locked: Reset to the default is greyed with the sentence by key; not locked: usable', (lk(bw['disabled'], {'brand': {'locked': True}}), lk(bw['disabled'], {'brand': {'locked': False}}), btn_spec()['widgetData']['disabledReasonKey']), (True, False, 'app.settings.brand.denied'))
    expect(f, 'nothing saved: no "Reset to the default"', foot(ok), [])
    expect(f, 'a logo saved: "Reset to the default" in the footer', foot(read({**ALL, 'brand': brand_cm(json.dumps({'login': {'logoUrl': SVG}}))})), ['settings-brand-reset'])
    expect(f, 'the card: title, eyebrow, outlined, the audit link', (wd['title'], wd['titleVariant'], wd['variant'], wd['extraRefId']), ('Logo and symbol', 'eyebrow', 'outlined', 'settings-brand-audit-link'))
    btn = btn_spec()
    rest = btn['widgetData']['actions']['rest'][0]
    ref = btn['resourcesRefs']['items'][0]
    expect(f, 'reset is a PATCH of the one key to the empty brand, never a delete of the ConfigMap',
           (ref['verb'], ref['name'], rest['payload'], rest['headers'], btn['widgetData']['danger']),
           ('PATCH', 'portal-brand', {'data': {'brand.json': '{"login":{}}'}}, ['Content-Type: application/merge-patch+json'], True))
    expect(f, 'and asks first', 'audit trail' in rest['confirmation']['message'], True)
    theme_reset = CHART.get('Button', 'settings-theme-reset')['spec']['widgetData']['actions']['rest'][0]['confirmation']
    expect(f, 'the Theme reset no longer says it clears the logo, under a new key', ('logo' in theme_reset['message'].lower(), theme_reset['messageKey']), (False, 'app.settings.theme-reset.confirm-message-no-logo'))
    theme_text = json.dumps([CHART.get('Form', 'settings-theme-form')['spec'], CHART.get('Button', 'settings-theme-reset')['spec']])
    expect(f, 'the Theme form and its reset never mention the brand', 'portal-brand' in theme_text or 'brand.json' in theme_text, False)
    return f


AUDIT = {'theme': ('settings-theme-audit', 'settings-theme-audit-link', 'app-theme', 'themes'),
         'language': ('settings-language-audit', 'settings-language-audit-link', 'portal-language', 'configmaps'),
         'brand': ('settings-brand-audit', 'settings-brand-audit-link', 'portal-brand', 'configmaps')}
DRY = "(LogAttributes['krateo.audit.dry_run'] = 'true' OR endsWith(LogAttributes['krateo.action'], '.dryRun'))"
POP = ("(ScopeName IN ('github.com/krateo-platformops/snowplow/audit', 'rest-dynamic-controller/audit', "
       "'github.com/krateo-platformops/rest-dynamic-controller/audit', "
       "'github.com/krateo-platformops/identity-lifecycle/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/access-review/audit', "
       "'github.com/krateo-agentiko/agentgateway-policies/cert-replay-hop/audit', 'github.com/krateo-platformops/identity-lifecycle/audit/idp', 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit') OR "
       "(ScopeName = 'github.com/krateo-platformops/authn/audit' AND LogAttributes['krateo.action'] IN "
       "('authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc', 'grant.exchange')))")
_RID = "LogAttributes['krateo.audit.request_id']"
_PH = "LogAttributes['krateo.audit.record_phase']"
_AK = "if(LogAttributes['krateo.audit.affected_user.uid'] != '', LogAttributes['krateo.audit.affected_user.uid'], LogAttributes['krateo.audit.affected_user.name'])"
# Which records count (portal#1058), written out here independently of the chart's define.
_EV = "LogAttributes['krateo.audit.source_event.id']"
# The identity provider's sign-in the platform's own sign-in already shows, written out independently of the chart (test-audit-page.py's IDP_SHOWN).
_IDP = 'github.com/krateo-platformops/identity-lifecycle/audit/idp'
_H, _C = "LogAttributes['krateo.audit.identity_provider.session_sha256']", "LogAttributes['krateo.audit.identity_provider.client_id']"
_R, _T = "LogAttributes['krateo.audit.identity_provider.realm']", 'toUnixTimestamp64Milli(Timestamp)'
_WRITTEN = ("if(LogAttributes['krateo.audit.record_phase'] = 'intent', 'started', "
            "if(LogAttributes['krateo.audit.outcome'] != '', LogAttributes['krateo.audit.outcome'], LogAttributes['outcome']))")
# A refused emergency request is written as a success of the refusal: it reads as no outcome (test-audit-page.py's OUTCOME).
_DECISION = ("if(LogAttributes['krateo.action'] != 'accessrequest.decision', '', if(LogAttributes['krateo.audit.decision'] != '', LogAttributes['krateo.audit.decision'], "
             "if(Body = 'access request approved', 'approved', if(Body = 'access request rejected', 'rejected', ''))))")
_OC = f"if(((ScopeName = 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit' AND LogAttributes['krateo.action'] = 'grant.deny') OR (ScopeName = 'github.com/krateo-platformops/identity-lifecycle/audit' AND {_DECISION} = 'rejected')) AND {_WRITTEN} = 'success', 'none', {_WRITTEN})"
_ACT = "LogAttributes['krateo.action']"
_AUTHN_ACTS = "'authn.login.oidc', 'authn.login.basic', 'authn.login.ldap', 'authn.login.oauth', 'authn.stepup.oidc'"
_AUTHN = 'github.com/krateo-platformops/authn/audit'
# ONE PASS reads both lookups (the results and group intents of an id, the sign-ins the platform already shows) in one scalar of three arrays, written out here
# independently of the chart (audit.sql.links, as test-audit-page.py's LINKS).
_PAIRED = "'github.com/krateo-platformops/identity-lifecycle/audit/action', 'github.com/krateo-platformops/identity-lifecycle/audit'"
# what names one change: in the controllers' scope the id AND the action (an expiry and the deletion after it share an id), else the id alone (audit.attr.changeId)
_CHANGE = f"if(ScopeName = 'github.com/krateo-platformops/identity-lifecycle/audit', concat({_RID}, '|', LogAttributes['krateo.action']), {_RID})"
_LINKS = ("(SELECT arrayConcat(a, arrayMap(x -> concat(x.1, '|', toString(x.2)), arrayFilter((x, i) -> s[i + 1].1 = x.1, s, arrayEnumerate(s)))), g, h FROM (SELECT groupArrayArray(res_ids) AS a, arraySort(arrayDistinct(groupArrayArray(res_at))) AS s, groupArrayArray(gint_ids) AS g, groupArrayArray(hidden) AS h FROM (SELECT hh, cc, groupArrayIf(rid, is_res) AS res_ids, groupArrayIf(tuple(rid, tns), is_res AND sc = 'github.com/krateo-platformops/identity-lifecycle/audit') AS res_at, groupArrayIf(rid, is_gint) AS gint_ids, groupArrayIf(tuple(tms, rr, ee), is_idp) AS idps, groupArrayIf(tms, is_authn) AS atimes, "
          "arrayMap(i -> sipHash128(i.1, hh, cc, i.2, i.3), arrayFilter(i -> arrayExists(x -> x >= i.1 - 60000 AND x <= i.1 + 600000, atimes), idps)) AS hidden FROM (SELECT tms, tns, sc, hh, cc, rr, ee, rid, "
          f"(sc = '{_IDP}' AND act = 'idp.signin' AND oc = 'success') AS is_idp, (sc = '{_AUTHN}' AND act IN ({_AUTHN_ACTS}) AND oc = 'success') AS is_authn, (sc IN ({_PAIRED}) AND ph = 'result') AS is_res, "
          f"(sc IN ({_PAIRED}) AND ph = 'intent' AND startsWith(act, 'group.')) AS is_gint FROM (SELECT {_T} AS tms, toUnixTimestamp64Nano(Timestamp) AS tns, ScopeName AS sc, {_ACT} AS act, {_OC} AS oc, {_H} AS hh, {_C} AS cc, {_R} AS rr, {_EV} AS ee, {_CHANGE} AS rid, {_PH} AS ph "
          f"FROM krateo_audit WHERE Timestamp > now() - INTERVAL 30 DAY - INTERVAL 1 MINUTE AND ((ScopeName IN ('{_IDP}', '{_AUTHN}') AND {_ACT} IN ('idp.signin', {_AUTHN_ACTS}) AND {_H} != '' AND {_C} != '') "
          f"OR (ScopeName IN ({_PAIRED}) AND {_RID} != '' AND Timestamp > now() - INTERVAL 30 DAY AND ({_PH} = 'result' OR ({_PH} = 'intent' AND startsWith({_ACT}, 'group.'))))))) GROUP BY hh, cc)))")
# Which records count (portal#1058) and the sign-in the platform already shows (test-audit-page.py's COUNTED and IDP_SHOWN).
POP = POP + (f" AND (ScopeName NOT IN ({_PAIRED}) OR {_RID} = '' OR {_PH} NOT IN ('intent', 'result') OR (if({_PH} = 'intent', {_CHANGE}, concat({_CHANGE}, '|', toString(toUnixTimestamp64Nano(Timestamp)))) NOT IN (SELECT arrayJoin(tupleElement({_LINKS}, 1))) "
             f"AND ({_PH} = 'result' OR startsWith(LogAttributes['krateo.action'], 'group.') OR {_RID} NOT IN (SELECT arrayJoin(tupleElement({_LINKS}, 2))))))")
_IDP_SHOWN = (f"(ScopeName != '{_IDP}' OR {_ACT} != 'idp.signin' OR {_OC} != 'success' OR {_H} = '' OR {_C} = '' OR "
              f"sipHash128({_T}, {_H}, {_C}, {_R}, {_EV}) NOT IN (SELECT arrayJoin(tupleElement({_LINKS}, 3))))")
POP = POP + " AND " + _IDP_SHOWN
_DK = (f"if({_RID} != '', concat({_RID}, '|', {_PH}, '|', LogAttributes['krateo.action'], '|', {_AK}), "
       f"if({_EV} != '', concat('idp|', {_R}, '|', {_EV}, '|', LogAttributes['krateo.action']), '')), if({_RID} != '' OR {_EV} != '', 0, _part_index), if({_RID} != '' OR {_EV} != '', 0, _part_offset)")
WHEN = '2026-12-03 10:00:00 UTC'


def audit_stage(which):
    ra = CHART.get('RESTAction', AUDIT[which][0])['spec']
    return ra, next(s for s in ra['api'] if s['name'] == 'records')


def audit_view(which, dict_):
    return tbi.jq(audit_stage(which)[0]['filter'], dict_)


def ch_answer(rows):
    return {'meta': [], 'rows': len(rows), 'data': [dict({'ts_ms': '1796292000000', 'usr': 'maria.rossi'}, **r) for r in rows]}


def audit_widget(which, out):
    doc = CHART.get('Markdown', AUDIT[which][1])['spec']
    return doc, {e['forPath']: tbi.jq(e['expression'].strip()[2:-1].strip(), out) for e in doc['widgetDataTemplate']}


def check_the_audit_copy_is_audit_pages():
    f = []
    base = os.path.join(HERE, '..', 'helm')
    with open(os.path.join(base, 'settings-page', 'templates', '_audit.tpl'), encoding='utf-8') as a, \
            open(os.path.join(base, 'audit-page', 'templates', '_audit.tpl'), encoding='utf-8') as b:
        expect(f, "_audit.tpl is audit-page's, byte for byte (who sees which rows is /audit's rule)", a.read() == b.read(), True)
    return f


def check_the_audit_read_is_gated_and_degrades():
    f = []
    for which, (_ra, _w, name, _res) in AUDIT.items():
        ra, stage = audit_stage(which)
        expect(f, f'{which}: the two access stages run first, then one read', [s['name'] for s in ra['api']], ['namespaces', 'allNamespaces', 'records'])
        expect(f, f'{which}: the read is the portal endpoint in the release namespace, and degrades',
               (stage['endpointRef']['name'], stage['endpointRef']['namespace'], stage.get('continueOnError'), stage.get('errorKey')),
               ('clickhouse-portal-endpoint', NS, True, 'recordsError'))

        def it(d, prog=stage['dependsOn']['iterator']):
            return tbi.jq(prog, d)
        expect(f, f'{which}: no grant, no call', it({'namespaces': nsl([]), 'allNamespaces': False}), [])
        expect(f, f'{which}: a grant in another namespace, no call', it({'namespaces': nsl(['tenant-a']), 'allNamespaces': False}), [])
        expect(f, f'{which}: a grant in the release namespace, one call', [(i['n'], i['ns']) for i in it({'namespaces': nsl([NS]), 'allNamespaces': False})], [(name, NS)])
        expect(f, f'{which}: a cluster-wide grant, one call', len(it({'namespaces': nsl([]), 'allNamespaces': True})), 1)
        # The name goes into SQL only if it is a Kubernetes name: the iterator's literal, swapped for a bad one, yields no call.
        for label, bad in (('a quote in the name', "x' OR '1'='1"), ('an uppercase name', 'App-Theme'), ('an empty name', '')):
            prog = stage['dependsOn']['iterator'].replace(f'n: "{name}"', f'n: "{bad}"')
            expect(f, f'{which}: {label}: no call', tbi.jq(prog, {'namespaces': nsl([NS]), 'allNamespaces': True}), [])
        prog = stage['dependsOn']['iterator'].replace(f'ns: "{NS}"', 'ns: "Krateo"')
        expect(f, f'{which}: an uppercase namespace: no call', tbi.jq(prog, {'namespaces': nsl([NS]), 'allNamespaces': True}), [])
    return f


def check_the_audit_sql_is_the_latest_successful_write_of_the_object():
    f = []
    import urllib.parse
    for which, (_ra, _w, name, res) in AUDIT.items():
        _r, stage = audit_stage(which)
        item = tbi.jq(stage['dependsOn']['iterator'], {'namespaces': nsl([NS]), 'allNamespaces': False})[0]
        path = tbi.jq(stage['path'].strip()[2:-1].strip(), item)
        expect(f, f'{which}: the path holds no raw space or quote', (' ' in path, "'" in path), (False, False))
        expect(f, f'{which}: the SQL, decoded', urllib.parse.unquote(path.removeprefix('/?query=')),
               "SELECT toUnixTimestamp64Milli(Timestamp) AS ts_ms, LogAttributes['user.name'] AS usr FROM krateo_audit WHERE " + POP +
               " AND Timestamp > now() - INTERVAL 30 DAY AND NOT " + DRY +
               f" AND LogAttributes['k8s.namespace.name'] = '{NS}' AND ScopeName != 'github.com/krateo-blueprints/krateo-selfservice-blueprint/break-glass/audit' AND Timestamp >= toDateTime64({NS_SINCE}, 9) AND LogAttributes['k8s.resource.name'] = '{name}'"
               f" AND LogAttributes['k8s.resource.resource'] = '{res}' AND LogAttributes['outcome'] = 'success'"
               " AND (LogAttributes['http.request.method'] IN ('POST', 'PATCH', 'PUT', 'DELETE') OR LogAttributes['krateo.audit.verb'] IN ('create', 'update', 'patch', 'delete', 'deletecollection', 'post', 'put')) AND LogAttributes['krateo.action'] != 'export'"
               " ORDER BY Timestamp DESC LIMIT 1 FORMAT JSON")
    return f


def check_the_audit_answer_has_four_states():
    f = []
    for which, (_ra, _w, name, _res) in AUDIT.items():
        url = f'/audit?range=30d&auditNamespace={NS}&q={name}'
        granted = {'namespaces': nsl([NS]), 'allNamespaces': False}
        expect(f, f'{which}: the latest write: who, when (UTC), and the filtered link',
               audit_view(which, {**granted, 'records': ch_answer([{}])}), {'state': 'changed', 'user': 'maria.rossi', 'when': WHEN, 'href': url})
        expect(f, f'{which}: no write in 30 days: a plain link', audit_view(which, {**granted, 'records': ch_answer([])}),
               {'state': 'none', 'user': '', 'when': '', 'href': url})
        expect(f, f'{which}: a trail not shared with the caller', audit_view(which, {'namespaces': nsl([]), 'allNamespaces': False}),
               {'state': 'not-shared', 'user': '', 'when': '', 'href': url})
        expect(f, f'{which}: a grant in another namespace is not shared either', audit_view(which, {'namespaces': nsl(['tenant-a']), 'allNamespaces': False})['state'], 'not-shared')
        expect(f, f'{which}: not shared, though an answer is there: nothing of it is passed on',
               audit_view(which, {'namespaces': nsl([]), 'allNamespaces': False, 'records': ch_answer([{}])}),
               {'state': 'not-shared', 'user': '', 'when': '', 'href': url})
        expect(f, f'{which}: a cluster-wide grant reads', audit_view(which, {'namespaces': nsl([]), 'allNamespaces': True, 'records': ch_answer([{}])})['state'], 'changed')
        # NO ANSWER IS NOT A NO: access stages that failed or never answered are "not-read"; an explicit no (a 403 or 404 on a stage) is still "not-shared".
        for label, extra in (('the namespaces stage failed', {'allNamespaces': False, 'namespacesError': [{'code': 500}]}),
                             ('the cluster-scope check failed', {'namespaces': [], 'allNamespacesError': [{'code': 500}]}),
                             ('both stages gave nothing and no error', {})):
            expect(f, f'{which}: {label}: not read, not "not shared"', audit_view(which, extra)['state'], 'not-read')
        for label, extra in (('a 403 on the namespaces stage', {'allNamespaces': False, 'namespacesError': [{'code': 403}]}),
                             ('a 404 on the cluster-scope check', {'namespaces': [], 'allNamespacesError': [{'code': 404}]})):
            expect(f, f'{which}: {label} is an answer: not shared', audit_view(which, extra)['state'], 'not-shared')
        expect(f, f'{which}: ClickHouse failed: not read', audit_view(which, {**granted, 'recordsError': ['connection refused']})['state'], 'not-read')
        expect(f, f'{which}: called, no object back and no error: not read, never "no changes"', audit_view(which, granted)['state'], 'not-read')
        expect(f, f'{which}: a record that names no person: not read', audit_view(which, {**granted, 'records': ch_answer([{'usr': ''}])})['state'], 'not-read')
        # the name is encoded in q (a Kubernetes name has nothing to encode, so the filter's own @uri is read in its program)
        expect(f, f'{which}: q is the name, URL-encoded', 'q=" + ($name | @uri)' in audit_stage(which)[0]['filter'], True)
    return f


def check_both_audit_links_carry_the_key_and_params():
    f = []
    for which, (_ra, widget, name, _res) in AUDIT.items():
        out = {'state': 'changed', 'user': 'maria.rossi', 'when': WHEN, 'href': f'/audit?range=30d&auditNamespace={NS}&q={name}'}
        doc, tpl = audit_widget(which, out)
        wd = doc['widgetData']
        expect(f, f'{which}: reads its own RESTAction', (doc['apiRef']['name'], doc['apiRef']['namespace']), (AUDIT[which][0], 'krateo-settings'))
        expect(f, f'{which}: a fixed English literal is the fallback, the static key beside it', (wd['markdown'], wd['markdownKey']),
               (f'[**Changes to the {which} →**](/audit)', f'app.settings.{which}.audit-link'))
        expect(f, f'{which}: the literal is not computed', sorted(tpl), ['markdownKey', 'markdownParams'])
        expect(f, f'{which}: changed: key, user, when, url', (tpl['markdownKey'], tpl['markdownParams']),
               (f'app.settings.{which}.audit-link-changed', {'user': 'maria.rossi', 'when': WHEN, 'url': out['href']}))
        for state, suffix in (('not-shared', '-not-shared'), ('not-read', '-not-read'), ('none', '')):
            _d, t = audit_widget(which, {**out, 'state': state, 'user': '', 'when': ''})
            expect(f, f'{which}: {state}', (t['markdownKey'], t['markdownParams']), (f'app.settings.{which}.audit-link{suffix}', {'url': out['href']}))
        # no answer at all (a render before the read): the plain key, never a stale name
        _d, t = audit_widget(which, {})
        expect(f, f'{which}: no answer yet: the plain key', t['markdownKey'], f'app.settings.{which}.audit-link')
    return f


CHECKS = [check_the_audit_copy_is_audit_pages, check_the_audit_read_is_gated_and_degrades, check_the_audit_sql_is_the_latest_successful_write_of_the_object, check_the_audit_answer_has_four_states, check_both_audit_links_carry_the_key_and_params, check_save_model_and_contrast, check_the_theme_read_has_three_states, check_the_form_opens_on_every_field, check_the_submit_action_follows_the_read,
          check_save_rebuilds_the_themes_nesting, check_cleared_fields_are_removed_by_update_and_never_sent_by_create,
          check_save_confirmation_lists_every_field, check_reset_replaces_the_spec_with_nothing, check_the_theme_card_follows_the_read,
          check_the_failed_state_is_one_alert_and_try_again, check_session_length_is_read_from_authn,
          check_sign_in_page_is_read_from_the_frontend_composition, check_portal_card_is_read_from_the_portal_and_frontend_compositions,
          check_compositions_are_found_through_their_definition, check_no_secret_is_read, check_the_ui_is_the_themes_only_writer,
          check_rbac_is_narrow_and_namespaced, check_settings_is_two_tabs_and_new_user_belongs_to_users,
          check_install_time_cards_are_marked_and_read_only, check_no_field_or_env_name_is_on_screen,
          check_every_ref_of_the_tab_resolves, check_a_row_holds_its_content_not_columns, check_colour_fields_say_default_when_empty,
          check_the_language_read_has_two_states, check_the_language_select_is_each_language_in_its_own,
          check_the_language_form_only_patches, check_a_roll_cannot_revert_the_default_language, check_a_refused_language_save_is_said_in_the_apiservers_words,
          check_the_language_card_follows_the_read_and_sits_under_the_theme, check_language_editors_have_a_narrow_namespaced_role,
          check_the_brand_read_has_two_states_and_sorts_each_mark_to_its_field, check_the_brand_form_only_patches_and_builds_the_json_in_jq,
          check_the_brand_fields_are_files_and_addresses_with_the_limits, check_a_roll_cannot_revert_the_brand, check_the_brand_card_follows_the_read_and_sits_under_the_theme]


def resolve_widgets():
    """Every widget of the tab, resolved as snowplow serves it, for the CRD check."""
    out = read({**ALL, 'language': LANG_CM})
    absent = read({'themeError': [STATUS_404], 'languageError': [LANG_404]})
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


def _load_pinned():
    import importlib.util
    spec = importlib.util.spec_from_file_location('pinned', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lint-pinned-crds.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    global CHART, CRDS
    args = sys.argv[1:]
    if '--crds' in args:
        i = args.index('--crds')
        CRDS = args[i + 1]
        del args[i:i + 2]
    elif '--floor' in args:
        pinned = _load_pinned()
        version, CRDS = pinned.floor_crds('settings-page')
        print(f'validating against frontend-crds {version}, the floor settings-page declares')
        args.remove('--floor')
    if args:
        # An unknown flag used to be ignored, so `--floor` ran with no CRD check and still printed a pass.
        raise SystemExit(f'unknown arguments {args}; usage: test-settings-platform.py [--crds DIR | --floor]')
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
