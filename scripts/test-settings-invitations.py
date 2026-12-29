#!/usr/bin/env python3
"""
test-settings-invitations — Settings > Users on a platform that invites people into its identity provider (users.accounts: identityProvider).

WHAT IT GUARDS. The Add user form creates one AccountInvitation (no password); the page after it, the Users table, and the Grant access sentence read it.
  1. With users.accounts left at local nothing of this exists: no invitation kind, no invitation widget, and the form still has its password field.
  2. The invitation service: only a real 404 means "not served"; a 403 or anything else is its own error; none of them offers local accounts.
  3. The group choice is exactly the list the provider publishes, and is left out when there is none (no ConfigMap, empty list, unreadable).
  4. The form has first name, last name, email, username and no password; its writes are the invitation's, in the order withdraw then create for a replacement.
  5. The page after it says every phase and every reason, and offers the right way forward.
  6. The form opened to replace a failed invitation carries only the old name in its address: the email comes from the object, never from the address.
  7. The table lists invitations, with the states, and offers Send again / Withdraw only before the first sign-in.
  0. Every new filter prints an object for every state and every missing or refused read (reports all failures).
Usage: test-settings-invitations.py [--crds DIR]. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check(valued=('--crds',), positionals=0)
import importlib.util
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tbi = _load('tbi', 'test-builder-install.py')
expect = tbi.expect
NS = tbi.NS
SETTINGS = os.path.join(HERE, '..', 'helm', 'settings-page')
LOCAL = None
IDP = None
FIXTURES = os.path.join(HERE, 'fixtures', 'account-invitations')


def real_states():
    """The objects the controller really writes, one per state (see fixtures/account-invitations/SOURCE.txt)."""
    out = {}
    for fn in sorted(os.listdir(FIXTURES)):
        if not fn.endswith('.yaml') or fn == 'invite.yaml':     # invite.yaml is what the form creates, not a state
            continue
        with open(os.path.join(FIXTURES, fn)) as fh:
            out[fn[:-5]] = yaml.safe_load(fh)
    return out


def invitation(name, phase='MailSent', reason=None, groups=None, email='ada@example.com', next_at=None, status=True, message=None, account=False, deleting=False):
    obj = {'apiVersion': 'identity.krateo.io/v1alpha1', 'kind': 'AccountInvitation', 'metadata': {'name': name, 'namespace': 'krateo-access-requests'},
           'spec': {'username': name, 'email': email, 'firstName': 'Ada', 'lastName': 'Example'}, 'status': {'phase': phase}}
    if groups is not None:
        obj['spec']['groups'] = groups
    if reason:
        obj['status']['conditions'] = [{'type': 'Ready', 'status': 'False', 'reason': reason}]
        if message is not None:
            obj['status']['conditions'][0]['message'] = message
    if account:
        obj['status']['keycloakUserId'] = '00000000-0000-0000-0000-000000000001'
    if deleting:
        obj['metadata']['deletionTimestamp'] = '2026-12-22T09:45:00Z'
    if next_at:
        obj['status']['nextAttemptAt'] = next_at
    if not status:
        del obj['status']          # right after creating there is no status yet
    return obj


def ra_filter(name):
    return IDP.get('RESTAction', name)['spec']['filter']


def widget(kind, name, out, extras=None, label=None):
    return tbi.resolved_widget(IDP, kind, name, out, extras or {}, label or name)['spec']['widgetData']


def check_local_is_untouched():
    f = []
    text = json.dumps(LOCAL.docs)
    for needle in ('accountinvitations', 'AccountInvitation', 'settings-user-invite', 'settings-user-invitation', 'identity.krateo.io'):
        expect(f, f'users.accounts local renders no {needle}', needle in text, False)
    form = LOCAL.get('Form', 'settings-user-create')['spec']['widgetData']
    expect(f, 'the local Add user form still has its password field', 'password' in form['schema']['properties'], True)
    expect(f, 'and its Create user button', form['buttonConfig']['primary']['label'], 'Create user')
    return f


def check_invitation_service_states():
    f = []
    flt = ra_filter('settings-user-invite')
    for label, data, want in (('answers', {'invitations': {'items': []}}, 'ready'), ('a real 404', {'invitationsError': {'code': 404}}, 'missing'),
                              ('a 403', {'invitationsError': {'code': 403}}, 'denied'), ('a 500', {'invitationsError': {'code': 500}}, 'failed'),
                              ('an error with no code', {'invitationsError': {'error': 'oops'}}, 'failed')):
        out = tbi.jq(flt, data)
        expect(f, f'{label}: {want}', out['invitationService'], want)
    page = IDP.get('Flex', 'page-settings-user-create')
    expr = IDP.expression('Flex', 'page-settings-user-create', 'items')
    for state, want in (('ready', 'settings-user-create-form'), ('missing', 'settings-user-create-unavailable'), ('denied', 'settings-user-create-unavailable'), ('failed', 'settings-user-create-unavailable')):
        got = [i['resourceRefId'] for i in tbi.jq(expr, {'invitationService': state})]
        expect(f, f'service {state}: the page shows {want} and never a local-accounts form', got, ['settings-user-create-page-header', want])
    expect(f, 'the unavailable alert is an error that says nothing was created', 'No account was created' in IDP.get('Alert', 'settings-user-create-unavailable')['spec']['widgetDataTemplate'][2]['expression'], True)
    denied = widget('Alert', 'settings-user-create-unavailable', {'invitationService': 'denied'})
    expect(f, 'a 403 is told apart from a missing service', denied['titleKey'], 'app.settings.invite.denied-title')
    return f


def check_group_choice_is_exactly_the_list():
    f = []
    flt = ra_filter('settings-user-invite')
    cm = lambda value: {'groupsMap': {'data': {'allowedGroups': value}}}
    for label, data, want in (('a list', cm('["/team-a","/team-b"]'), ('listed', ['/team-a', '/team-b'])), ('an empty list', cm('[]'), ('none', [])),
                              ('no ConfigMap (404)', {'groupsMapError': {'code': 404}}, ('none', [])), ('a refusal (403) is not "none"', {'groupsMapError': {'code': 403}}, ('denied', [])),
                              ('another failure', {'groupsMapError': {'code': 500}}, ('failed', [])), ('not JSON', cm('not json'), ('failed', []))):
        out = tbi.jq(flt, data)
        expect(f, label, (out['groupsState'], out['groups']), want)
    # a protected group is never offered: the ConfigMap already omits it, and the form shows what is listed and nothing else
    listed = {'groupsState': 'listed', 'groups': ['/team-a', '/support']}
    schema = widget('Form', 'settings-user-create', listed)['schema']
    expect(f, 'the choice is the list, in order, and nothing is added to it', schema['properties']['groups']['items']['enum'], ['/team-a', '/support'])
    expect(f, 'the group choice is optional', 'groups' in schema['required'], False)
    for state in ('none', 'denied', 'failed'):
        expect(f, f'{state}: no group choice', 'groups' in widget('Form', 'settings-user-create', {'groupsState': state, 'groups': []})['schema']['properties'], False)
    return f


def check_form_fields_and_writes():
    f = []
    form = widget('Form', 'settings-user-create', {'groupsState': 'none', 'groups': []})
    props = form['schema']['properties']
    expect(f, 'first name, last name, email and username; hidden mode and replaces', sorted(props), ['email', 'firstName', 'lastName', 'mode', 'replaces', 'username'])
    expect(f, 'no password field, anywhere', 'password' in json.dumps(form), False)
    expect(f, 'the four are required', form['schema']['required'], ['firstName', 'lastName', 'email', 'username'])
    expect(f, 'the username is the contract pattern, 3 to 56', (props['username']['pattern'], props['username']['minLength'], props['username']['maxLength']), ('^[a-z0-9]([-a-z0-9]*[a-z0-9])?$', 3, 56))
    expect(f, 'the hint is short enough that email and username sit side by side', len(props['username']['description']) <= 64 and len(props['email']['description']) <= 64, True)
    raw = IDP.get('Form', 'settings-user-create')
    acts = {a['id']: a for a in raw['spec']['widgetData']['actions']['rest']}
    ops = lambda a: [o['resourceRefId'] for o in a['ops']]
    expect(f, 'a plain save creates', ops(acts['submit']), ['create-invitation'])
    expect(f, 'a replacement withdraws the old invitation first, then creates', ops(acts['submit-replace']), ['delete-invitation', 'create-invitation'])
    expect(f, 'when the create still answers 409 (the same name, the old object not gone yet) the sentence says the earlier invitation is still being withdrawn',
           [(c.get('status'), c['key']) for c in acts['submit-replace']['ops'][1]['errorMessageCases']],
           [('409', 'app.settings.invite.replace-conflict'), ('4xx', 'app.settings.invite.replace-create-failed')])
    expect(f, 'sending again after a create that failed does not stop on the invitation already withdrawn', acts['submit-replace']['ops'][0].get('okStatuses'), ['404'])
    expect(f, 'the selector picks the replacement by the hidden mode', raw['spec']['widgetData']['submitActionSelector'], {'field': 'mode', 'default': 'submit', 'map': {'replace': 'submit-replace'}})
    create = [o for o in acts['submit']['ops'] if o['resourceRefId'] == 'create-invitation'][0]
    names = {o['name'] for o in create['payloadToOverride']}
    expect(f, 'the writes name the invitation, never who invited and never a password', (sorted(n for n in names if 'password' in n.lower() or 'invited' in n.lower()), 'metadata.name' in names), ([], True))
    for a in ('submit', 'submit-replace'):
        c = [o for o in acts[a]['ops'] if o['resourceRefId'] == 'create-invitation'][0]
        vals = {o['name']: o['value'] for o in c['payloadToOverride']}
        expect(f, f'{a}: the email goes lower-cased', 'ascii_downcase' in vals['spec.email'], True)
        expect(f, f'{a}: groups are unique and at most 20', ('unique' in vals['spec.groups'], '[0:20]' in vals['spec.groups']), (True, True))
        expect(f, f'{a}: the name of the object is the username', vals['metadata.name'], '${ .json.username }')
    refs = {r['id']: r for r in raw['spec']['resourcesRefs']['items']}
    expect(f, 'the writes are POST and DELETE on accountinvitations', (refs['create-invitation']['verb'], refs['delete-invitation']['verb'], refs['create-invitation']['resource']), ('POST', 'DELETE', 'accountinvitations'))
    return f


def check_replacement_form_comes_from_the_object():
    f = []
    flt = ra_filter('settings-user-invite')
    cases = (('UsernameTaken', ''), ('InvalidUsername', ''), ('EmailAlreadyUsed', 'ada'), ('GroupNotAllowed', 'ada'))
    for reason, want_user in cases:
        data = {'replace': 'ada', 'replaced': invitation('ada', 'Failed', reason, ['/team-a', '/gone']), 'groupsMap': {'data': {'allowedGroups': '["/team-a"]'}}}
        out = tbi.jq(flt, data)
        init = widget('Form', 'settings-user-create', out, {'replace': 'ada'}, f'form replace {reason}')['initialValues']
        expect(f, f'{reason}: mode replace, the old name, names and email from the object', (init['mode'], init['replaces'], init['firstName'], init['lastName'], init['email']), ('replace', 'ada', 'Ada', 'Example', 'ada@example.com'))
        expect(f, f'{reason}: the username is {"cleared" if not want_user else "kept"}', init['username'], want_user)
        expect(f, f'{reason}: only groups the list still offers are kept', init['groups'], ['/team-a'])
    plain = widget('Form', 'settings-user-create', tbi.jq(flt, {'invitations': {'items': []}}), {}, 'form plain')['initialValues']
    expect(f, 'without replace the form opens empty, in mode new', plain, {'mode': 'new', 'replaces': ''})
    # a name that is not a Kubernetes name asks for nothing real
    bad = tbi.jq(flt, {'replace': '../x', 'replaced': invitation('ada')})
    expect(f, 'a foreign name finds nothing', bad['replace'], None)
    ra = IDP.get('RESTAction', 'settings-user-invite')
    expect(f, 'the replaced invitation is read by a validated name', 'invalid-name' in [s for s in ra['spec']['api'] if s['name'] == 'replaced'][0]['path'], True)
    return f


PHASES = (('Creating', None, 'found'), ('MailSent', None, 'found'), ('SignedIn', None, 'found'), ('Withdrawn', None, 'found'),
          ('Failed', 'UsernameTaken', 'found'), ('Failed', 'InvalidUsername', 'found'), ('Failed', 'EmailAlreadyUsed', 'found'), ('Failed', 'GroupNotFound', 'found'),
          ('Failed', 'GroupNotAllowed', 'found'), ('Creating', 'MailFailed', 'found'), ('Creating', 'NameCheckUnavailable', 'found'), ('Failed', 'NotAttributed', 'found'))


def check_page_after_sending_every_phase_and_reason():
    f = []
    flt = ra_filter('settings-user-invitation')
    seen = {}
    for phase, reason, _ in PHASES:
        out = tbi.jq(flt, {'username': 'ada', 'invitation': invitation('ada', phase, reason)})
        header = widget('PageHeader', 'settings-user-created-header', out, {'username': 'ada'}, f'header {phase}/{reason}')
        seen[(phase, reason)] = (out, header)
        expect(f, f'{phase}/{reason}: found, with a title', (out['state'], bool(header['title'])), ('found', True))
    mail = seen[('MailSent', None)]
    expect(f, 'sent: says "sent to" the address, never "received"', ('Email sent to ada@example.com' in mail[1]['subtitle'], 'received' in mail[1]['subtitle'].lower()), (True, False))
    expect(f, 'sent: the steps for the person are shown', mail[0]['showSteps'], True)
    for key, (out, _) in seen.items():
        if key != ('MailSent', None):
            expect(f, f'{key}: no steps card until the mail is sent', out['showSteps'], False)
    expect(f, 'failed mail still says the account exists', seen[('Creating', 'MailFailed')][1]['title'], 'Invitation created')
    expect(f, 'signed in says who', seen[('SignedIn', None)][1]['title'], 'Ada Example has signed in')
    fixes = {reason: seen[(phase, reason)][0]['fix'] for phase, reason, _state in PHASES if reason in ('UsernameTaken', 'InvalidUsername', 'EmailAlreadyUsed', 'GroupNotFound', 'GroupNotAllowed', 'MailFailed', 'NameCheckUnavailable', 'NotAttributed')}
    expect(f, 'the way forward: replace for what the person typed, resend for the mail, none otherwise',
           fixes, {'UsernameTaken': 'replace', 'InvalidUsername': 'replace', 'EmailAlreadyUsed': 'replace', 'GroupNotFound': 'replace', 'GroupNotAllowed': 'replace', 'MailFailed': 'resend', 'NameCheckUnavailable': 'none', 'NotAttributed': 'none'})
    taken = widget('Alert', 'settings-user-created-alert', seen[('Failed', 'UsernameTaken')][0], {'username': 'ada'}, 'alert taken')
    expect(f, 'name taken: its own words, error, and the one-step sentence', (taken['title'], taken['description'], taken['type']),
           ('That username is taken', 'No account was created. Choose another one; everything else you typed is kept.', 'error'))
    timed = tbi.jq(flt, {'username': 'ada', 'invitation': invitation('ada', 'Creating', 'MailFailed', next_at='2026-12-22T09:03:42Z')})
    mailed = widget('Alert', 'settings-user-created-alert', timed, {'username': 'ada'}, 'alert mail')
    expect(f, 'mail failed (phase Creating, tried again by itself) is a warning with Send again, and says when the next try is', (mailed['type'], [a['resourceRefId'] for a in mailed['actions']], 'tries again at {moment:2026-12-22T09:03:42Z}' in mailed['description'], mailed['descriptionKey']),
           ('warning', ['settings-user-created-resend'], True, 'app.settings.invite.reason-mailfailed-description'))
    untimed = widget('Alert', 'settings-user-created-alert', seen[('Creating', 'MailFailed')][0], {'username': 'ada'}, 'alert mail untimed')
    expect(f, 'with no time given the sentence promises none: it does not say the platform tries again', ('{moment' in untimed['description'], 'tries again' in untimed['description'], untimed['descriptionKey']),
           (False, False, 'app.settings.invite.reason-mailfailed-description-noretry'))
    namecheck = widget('Alert', 'settings-user-created-alert', seen[('Creating', 'NameCheckUnavailable')][0], {'username': 'ada'}, 'alert namecheck')
    expect(f, 'a name check that could not be made is a warning with no button, and with no next time it promises no new try', (namecheck['type'], namecheck['actions'], 'tries again' in namecheck['description'], namecheck['descriptionKey']),
           ('warning', [], False, 'app.settings.invite.reason-namecheckunavailable-description-noretry'))
    fresh = tbi.jq(flt, {'username': 'ada', 'invitation': invitation('ada', status=False)})
    freshh = widget('PageHeader', 'settings-user-created-header', fresh, {'username': 'ada'}, 'header no status')
    expect(f, 'right after creating there is no status: it says "Creating the account", no alert, no steps', (freshh['title'], fresh['alertKey'], fresh['showSteps'], fresh['phase']), ('Creating the account', '', False, 'Creating'))
    notattr = widget('Alert', 'settings-user-created-alert', seen[('Failed', 'NotAttributed')][0], {'username': 'ada'}, 'alert notattributed')
    expect(f, 'NotAttributed says what to check', 'rules for invitations' in notattr['description'], True)
    # every state a person can reach a page in, not only found
    for code, want in ((403, 'forbidden'), (404, 'missing'), (500, 'unread')):
        out = tbi.jq(flt, {'username': 'ada', 'invitationError': {'code': code, 'message': 'SECRET-TEXT'}})
        expect(f, f'{code}: {want}, and the error text never leaves the RESTAction', (out['state'], 'SECRET-TEXT' in json.dumps(out)), (want, False))
    expect(f, 'a wrong name asks for nothing real', 'invalid-name' in [s for s in IDP.get('RESTAction', 'settings-user-invitation')['spec']['api']][0]['path'], True)
    return f


def check_fix_button_carries_only_the_name():
    f = []
    out = tbi.jq(ra_filter('settings-user-invitation'), {'username': 'ada', 'invitation': invitation('ada', 'Failed', 'EmailAlreadyUsed', email='secret.person@example.com')})
    btn = widget('Button', 'settings-user-created-fix', out, {'username': 'ada'}, 'fix button')
    expect(f, 'the button opens the form with the old name only', btn['actions']['navigate'][0]['path'], '/settings/users/new?replace=ada')
    expect(f, 'no email address anywhere in the button', 'secret.person' in json.dumps(btn), False)
    expect(f, 'its label is the way forward', btn['label'], 'Use another address')
    resend = IDP.get('Button', 'settings-user-created-resend')['spec']['widgetData']
    expect(f, 'Send again patches the resend annotation with a new value', resend['actions']['rest'][0]['headers'], ['Content-Type: application/merge-patch+json'])
    resolved_btn = widget('Button', 'settings-user-created-resend', tbi.jq(ra_filter('settings-user-invitation'), {'username': 'ada', 'invitation': invitation('ada')}), {'username': 'ada'}, 'resend')
    ov = resolved_btn['actions']['rest'][0]['payloadToOverride']
    expect(f, 'every override value is a string (the frontend CRD admits no other), and the name is the username', ([type(o['value']).__name__ for o in ov], ov[0]['value']), (['str', 'str', 'str'], 'ada'))
    ann = [o['value'] for o in ov if o['name'] == 'metadata.annotations'][0]
    expect(f, 'the value is the time, worked out when the button is pressed, so each press is a new value', ('now' in ann and 'access.krateo.io/resend' in ann), True)
    expect(f, 'the page patch sets exactly the one annotation, at most 64 characters', (sorted(tbi.jq(ann[2:-1], {})), all(len(str(v)) <= 64 for v in tbi.jq(ann[2:-1], {}).values())), (['access.krateo.io/resend'], True))
    expect(f, 'and no other path is overridden but the target (name, namespace) and that annotation', sorted(o['name'] for o in ov), ['metadata.annotations', 'metadata.name', 'metadata.namespace'])
    again = [a for a in IDP.get('Table', 'settings-users')['spec']['widgetData']['actions']['rest'] if a['id'] == 'send-again'][0]
    tann = tbi.jq([o['value'] for o in again['payloadToOverride'] if o['name'] == 'metadata.annotations'][0][2:-1], {})
    expect(f, 'the table patch sets exactly the one annotation too', sorted(tann), ['access.krateo.io/resend'])
    expect(f, 'Send again is a merge patch', again['headers'], ['Content-Type: application/merge-patch+json'])
    ok = tbi.jq(IDP.get('RESTAction', 'settings-user-invitation')['spec']['filter'], {'username': 'ada', 'invitation': invitation('ada'), 'mayResend': [{'allowed': True}]})
    no = tbi.jq(IDP.get('RESTAction', 'settings-user-invitation')['spec']['filter'], {'username': 'ada', 'invitation': invitation('ada'), 'mayResend': [{'allowed': False}]})
    unk = tbi.jq(IDP.get('RESTAction', 'settings-user-invitation')['spec']['filter'], {'username': 'ada', 'invitation': invitation('ada')})
    expect(f, 'Send again is disabled, with a reason, only on an explicit NO (an unanswered check leaves it on)', [widget('Button', 'settings-user-created-resend', o, {'username': 'ada'}, 'resend rights')['disabled'] for o in (ok, no, unk)], [False, True, False])
    stage = [st for st in IDP.get('RESTAction', 'settings-user-invitation')['spec']['api'] if st['name'] == 'mayResend'][0]['access']
    expect(f, 'the access stage asks for patch on accountinvitations', (stage['verb'], stage['group'], stage['resource']), ('patch', 'identity.krateo.io', 'accountinvitations'))
    return f


def check_buttons_one_primary():
    f = []
    types = {n: IDP.get('Button', n)['spec']['widgetData']['type'] for n in ('settings-user-created-back', 'settings-user-created-add-another')}
    expect(f, 'Back to Users is the primary, Add another user an ordinary button', types, {'settings-user-created-back': 'primary', 'settings-user-created-add-another': 'default'})
    return f


def table_rows(responses):
    out = tbi.jq(ra_filter('settings-users'), {'basicUsers': [], 'grantBindings': [], **responses})
    doc = tbi.resolved_widget(IDP, 'Table', 'settings-users', out, {}, 'users table (invitations)')
    return out, [{c['valueKey']: c.get('stringValue') for c in row} for row in doc['spec']['widgetData']['dataSource']]


def check_table_lists_invitations():
    f = []
    inv = [{'name': n, 'who': 'Ada Example', 'phase': p, 'reason': r or ''} for n, p, r in (('ada', 'MailSent', None), ('grace', 'SignedIn', None), ('alan', 'Withdrawn', None), ('edsger', 'Creating', 'MailFailed'),
                                                                                            ('kay', 'Creating', None), ('linus', 'Failed', 'UsernameTaken'))]
    out, rows = table_rows({'invitations': inv})
    byname = {r['user']: r for r in rows}
    expect(f, 'every invitation is a row, with no User and no grant', sorted(byname), sorted(i['name'] for i in inv))
    expect(f, 'the state words', {n: byname[n]['signin'] for n in byname},
           {'ada': 'Invited', 'grace': 'Signed in', 'alan': 'Withdrawn', 'edsger': 'Email failed', 'kay': 'Being created', 'linus': 'Failed'})
    expect(f, 'Withdraw only before the first sign-in (not signed in, not withdrawn)', {n: byname[n]['invitePending'] for n in byname},
           {'ada': 'true', 'grace': 'false', 'alan': 'false', 'edsger': 'true', 'kay': 'true', 'linus': 'true'})
    expect(f, 'Send again only while the mail is the question (sent, or mail failed)', {n: byname[n]['canResend'] for n in byname},
           {'ada': 'true', 'grace': 'false', 'alan': 'false', 'edsger': 'true', 'kay': 'false', 'linus': 'false'})
    expect(f, 'Remove from list only for a person who has signed in', {n: byname[n]['inviteSignedIn'] for n in byname},
           {'ada': 'false', 'grace': 'true', 'alan': 'false', 'edsger': 'false', 'kay': 'false', 'linus': 'false'})
    expect(f, 'the person is named by the invitation when there is no User', byname['ada']['person'], 'Ada Example')
    tbl = IDP.get('Table', 'settings-users')['spec']['widgetData']
    withdraw = [a for a in tbl['actions']['rest'] if a['id'] == 'withdraw-invitation'][0]
    remove = [a for a in tbl['actions']['rest'] if a['id'] == 'remove-invitation'][0]
    expect(f, 'Remove from list asks first and says the account stays', (remove['confirmation']['message'], remove['confirmation']['okLabel'], remove['resourceRefId']),
           ('The account stays, because the person has already signed in. Only the invitation is removed.', 'Remove from list', 'delete-invitation'))
    expect(f, 'the row actions are Withdraw (before the first sign-in) and Remove from list (after it)',
           {a['actionId']: a.get('visibleWhenKey') for a in tbl['rowActions'] if a['actionId'] in ('withdraw-invitation', 'remove-invitation')}, {'withdraw-invitation': 'inviteWithAccount', 'remove-invitation': 'inviteSignedIn'})
    noacc = [a for a in tbl['actions']['rest'] if a['id'] == 'withdraw-invitation-noaccount'][0]
    acc = [a for a in tbl['actions']['rest'] if a['id'] == 'withdraw-invitation'][0]
    expect(f, 'withdrawing asks differently with and without an account: deleted, or nothing was created',
           (acc['confirmation']['message'], noacc['confirmation']['message'], noacc['confirmation']['messageKey']),
           ('The account will be deleted, because nobody has signed in to it yet. This can’t be undone. You can invite the person again.',
            'No account was created. Only the invitation is removed. You can invite the person again.', 'app.settings.invite.withdraw-confirm-message-noaccount'))
    expect(f, 'both withdraw actions do the same write', (acc['resourceRefId'], noacc['resourceRefId'], acc['payloadToOverride'] == noacc['payloadToOverride']), ('delete-invitation', 'delete-invitation', True))
    expect(f, 'the no-account one is offered by its own cell', [a.get('visibleWhenKey') for a in tbl['rowActions'] if a['actionId'] == 'withdraw-invitation-noaccount'], ['inviteNoAccount'])
    expect(f, 'Manage access is hidden by canManage (a row being withdrawn has no menu)', [a.get('visibleWhenKey') for a in tbl['rowActions'] if a['actionId'] == 'manage-access'], ['canManage'])
    expect(f, 'the withdraw asks first, and says what happens', ('confirmation' in withdraw, withdraw['confirmation']['okLabel']), (True, 'Withdraw invitation'))
    expect(f, 'the question says the account is deleted because nobody signed in, that it cannot be undone and that the person can be invited again',
           (withdraw['confirmation']['message'], withdraw['confirmation']['messageKey']),
           ('The account will be deleted, because nobody has signed in to it yet. This can’t be undone. You can invite the person again.', 'app.settings.invite.withdraw-confirm-message-delete'))
    cannot = [tbi.jq(ra_filter('settings-users'), {'basicUsers': [], 'grantBindings': [], 'invitations': inv[:1], 'mayPatchInvitation': m})['deniedResend'] for m in ([{'allowed': False}], [{'allowed': True}], [])]
    expect(f, 'the row action is disabled only on an explicit NO from the access review', cannot, [True, False, False])
    expect(f, 'the column is called State', [c['title'] for c in tbl['columns'] if c['valueKey'] == 'signin'], ['State'])
    _, none = table_rows({'invitationsError': {'code': 403}})
    expect(f, 'a refused list says the list may be incomplete', tbi.jq(ra_filter('settings-users'), {'basicUsers': [], 'grantBindings': [], 'invitationsError': {'code': 403}})['unreadUsers'], True)
    exempt = IDP.get('Table', 'settings-users')['metadata']['annotations']['krateo.io/admin-write-exempt']
    expect(f, 'the invitation writes are declared as granted elsewhere', ('delete-invitation' in exempt, 'patch-invitation' in exempt), (True, True))
    return f


def check_no_secret_and_no_provider_name():
    f = []
    text = json.dumps([d for d in IDP.docs if d.get('metadata', {}).get('name', '').startswith(('settings-user-invit', 'settings-user-created', 'settings-user-create'))]).lower()
    # the one product word allowed is the API's own field name status.keycloakUserId, which is how an account is known to exist; nothing else may name the product
    expect(f, 'no template names an identity provider by product (the invitation status field keycloakUserId is the one API name read)', 'keycloak' in text.replace('keycloakuserid', ''), False)
    for d in IDP.docs:
        if d.get('kind') == 'RESTAction' and d['metadata']['name'] in ('settings-user-invite', 'settings-user-invitation'):
            expect(f, f'{d["metadata"]["name"]} reads no Secret', any('/secrets' in (s.get('path') or '') for s in d['spec']['api']), False)
    return f


def _answers(flt, data):
    """The one thing every filter must do: print exactly one JSON object, whatever it was given."""
    try:
        out = tbi.jq(flt, data)
    except (RuntimeError, ValueError) as exc:
        return f'{type(exc).__name__}: {str(exc)[:160]}'
    return None if isinstance(out, dict) else f'answered {type(out).__name__}, not an object'


def check_every_filter_answers_every_input():
    """Sweep: every new filter against every state and every missing or refused read. Reports all failures, not the first."""
    f = []
    states = [invitation('ada', ph, rs) for ph, rs, _ in PHASES] + [invitation('ada', status=False), invitation('ada', 'Creating', 'MailFailed', next_at='2026-12-22T09:03:42Z'),
                                                                     invitation('ada', 'Failed', 'UsernameTaken', groups=['/team-a', '/gone'])]
    states += list(real_states().values())
    errors = [('403', {'code': 403, 'message': 'x'}), ('404', {'code': 404}), ('500', {'code': 500}), ('no code', {'error': 'oops'})]
    cases = {'settings-user-invite': [('nothing at all', {}), ('answers', {'invitations': {'items': []}})], 'settings-user-invitation': [('nothing at all', {}), ('only the name', {'username': 'ada'})],
             'settings-users': [('nothing at all', {}), ('only empty lists', {'basicUsers': [], 'grantBindings': []})]}
    for label, err in errors:
        cases['settings-user-invite'] += [(f'invitations {label}', {'invitationsError': err}), (f'groups ConfigMap {label}', {'invitations': {'items': []}, 'groupsMapError': err}),
                                          (f'replaced {label}', {'replace': 'ada', 'replacedError': err}), (f'replaced {label} (stage key replaced)', {'replace': 'ada', 'replaced': err})]
        cases['settings-user-invitation'] += [(f'invitation {label}', {'username': 'ada', 'invitationError': err}), (f'mayResend {label}', {'username': 'ada', 'invitation': invitation('ada'), 'mayResendError': err})]
        cases['settings-users'] += [(f'invitations {label}', {'basicUsers': [], 'grantBindings': [], 'invitationsError': err}), (f'mayPatchInvitation {label}', {'basicUsers': [], 'grantBindings': [], 'invitations': [], 'mayPatchInvitationError': err})]
    for st in states:
        tag = f"{st['status']['phase'] if 'status' in st else 'no status'}/{(st.get('status', {}).get('conditions') or [{}])[0].get('reason', '-')}"
        for groups in ({}, {'groupsMap': {'data': {'allowedGroups': '["/team-a"]'}}}, {'groupsMapError': {'code': 404}}):
            cases['settings-user-invite'].append((f'replace {tag}, groups {sorted(groups) or "unread"}', {'replace': 'ada', 'replaced': st, **groups}))
        for may in ({}, {'mayResend': [{'allowed': True}]}, {'mayResend': [{'allowed': False}]}, {'mayResend': []}):
            cases['settings-user-invitation'].append((f'{tag}, mayResend {may or "absent"}', {'username': 'ada', 'invitation': st, **may}))
    for may in ([], [{'allowed': True}], [{'allowed': False}]):
        cases['settings-users'].append((f'one invitation, mayPatchInvitation {may or "absent"}', {'basicUsers': [], 'grantBindings': [], 'invitations': [{'name': 'ada', 'who': 'Ada', 'phase': 'MailSent', 'reason': ''}], 'mayPatchInvitation': may}))
        cases['settings-users'].append((f'invitation missing fields, mayPatchInvitation {may or "absent"}', {'basicUsers': [], 'grantBindings': [], 'invitations': [{'name': 'x'}], 'mayPatchInvitation': may}))
    total = 0
    for name, items in cases.items():
        flt = ra_filter(name)
        for label, data in items:
            total += 1
            problem = _answers(flt, data)
            if problem:
                f.append(f'{name}: {label}: {problem}')
    f.append(f'swept {total} filter cases') if f else None
    return f


K = 'app.settings.invite.reason-'
EXPECTED_REAL = {  # fixture: (phase, fix, showSteps, alert type or None, the description key or None, the word the Users table shows)
    'creating': ('Creating', 'none', False, None, None, 'Being created'),
    'mail-sent': ('MailSent', 'none', True, None, None, 'Invited'),
    'signed-in': ('SignedIn', 'none', False, None, None, 'Signed in'),
    'withdrawn': ('Withdrawn', 'none', False, 'info', K + 'withdrawing-description', 'Withdrawing…'),
    'withdrawing': ('MailSent', 'none', False, 'info', K + 'withdrawing-description', 'Withdrawing…'),
    'withdrawing-late-account': ('Creating', 'none', False, 'info', K + 'withdrawing-description', 'Withdrawing…'),
    'retrying-mail-failed': ('Creating', 'resend', False, 'warning', K + 'mailfailed-description', 'Email failed'),
    'retrying-name-check-unavailable': ('Creating', 'none', False, 'warning', K + 'namecheckunavailable-description', 'Being created'),
    'retrying-identity-provider-unavailable': ('Creating', 'none', False, 'warning', K + 'identityproviderunavailable-description', 'Being created'),
    'retrying-name-reservation-refused': ('Creating', 'none', False, 'warning', K + 'namereservationrefused-description-timed', 'Being created'),
    'retrying-group-not-found': ('Creating', 'none', False, 'warning', K + 'groupnotfound-description-retry', 'Being created'),
    'failed-username-taken': ('Failed', 'replace', False, 'error', K + 'usernametaken-description', 'Failed'),
    'failed-username-taken-after-account': ('Failed', 'replace', False, 'error', K + 'usernametaken-description-account', 'Failed'),
    'failed-invalid-username': ('Failed', 'replace', False, 'error', K + 'invalidusername-description', 'Failed'),
    'failed-email-already-used': ('Failed', 'replace', False, 'error', K + 'emailalreadyused-description', 'Failed'),
    'failed-group-not-found': ('Failed', 'replace', False, 'error', K + 'groupnotfound-description', 'Failed'),
    'failed-group-not-allowed': ('Failed', 'replace', False, 'error', K + 'groupnotallowed-description', 'Failed'),
    'failed-not-attributed': ('Failed', 'none', False, 'error', K + 'notattributed-description', 'Failed')}


def sensible_page(f, label, out, header, alert):
    """What must hold for ANY state the controller can write, known to this test or not (a later example file is covered by this alone)."""
    expect(f, f'{label}: the page is about an invitation that was found', out['state'], 'found')
    expect(f, f'{label}: the header has a title and its key', (bool(header['title']), str(header['titleKey']).startswith('app.settings.invite.title-')), (True, True))
    if out['alertKey'] == '':
        expect(f, f'{label}: no alert means no alert type and no description key', (out['alertType'], out['alertDescKey']), ('', ''))
        return
    keys = (alert.get('titleKey'), alert.get('descriptionKey'))
    expect(f, f'{label}: the alert has a title and a description, each with a key of the invite family', (bool(alert['title']), bool(alert['description']), all(str(k).startswith('app.settings.invite.reason-') for k in keys)), (True, True, True))
    expect(f, f'{label}: the title key is the alert key with -title, and no key is built from a reason text (no space, no capital)', (alert['titleKey'] == out['alertKey'] + '-title', all(k == k.lower() and ' ' not in k for k in keys)), (True, True))
    text = alert['description']
    leftover = [w for w in re.findall(r'\{[a-z]+[^}]*\}', text) if not w.startswith('{moment:')]
    expect(f, f'{label}: no placeholder is left in the description', leftover, [])
    expect(f, f'{label}: the alert is one of info, warning, error', alert['type'] in ('info', 'warning', 'error'), True)
    if out['nextAt'] == '':
        expect(f, f'{label}: with no next try set the text does not say the platform tries again', 'tries again' in text.lower(), False)
    if out['hasAccount']:
        expect(f, f'{label}: an account exists, so the text never says "No account was created"', 'No account was created' in text, False)
    if alert['actions']:
        expect(f, f'{label}: an alert that offers a button is not a withdrawal', out['withdrawing'], False)


def check_real_objects_every_state():
    f = []
    real = real_states()
    # every file of the folder is covered: a file this test has no expectation for yet still gets the sensible-page checks
    missing = sorted(set(EXPECTED_REAL) - set(real))
    expect(f, 'every state the test knows is in the folder', missing, [])
    ids = {n: o.get('status', {}).get('keycloakUserId') for n, o in real.items() if o.get('status', {}).get('keycloakUserId') is not None}
    expect(f, 'no fixture carries a real-looking account id: status.keycloakUserId is the placeholder in every file that has it (a secret scanner flags the example\'s UUID; copy the next example with the same one change)',
           sorted(n for n, v in ids.items() if v != '00000000-0000-0000-0000-000000000001'), [])
    flt = ra_filter('settings-user-invitation')
    for name, obj in real.items():
        try:
            who = {'username': obj['metadata']['name']}      # the page reads the object of the person it is about: the name the object carries
            out = tbi.jq(flt, dict(who, invitation=obj))
            header = widget('PageHeader', 'settings-user-created-header', out, who, f'header {name}')
            al = widget('Alert', 'settings-user-created-alert', out, who, f'alert {name}')
        except (RuntimeError, ValueError, LookupError) as exc:
            f.append(f'{name}: {type(exc).__name__}: {str(exc)[:160]}')
            continue
        sensible_page(f, name, out, header, al)
        if name not in EXPECTED_REAL:
            continue
        phase, fix, steps, alert, desc, _word = EXPECTED_REAL[name]
        expect(f, f'{name}: its phase, the way forward, whether the steps show', (out['phase'], out['fix'], out['showSteps']), (phase, fix, steps))
        expect(f, f'{name}: the alert is {alert or "not drawn"}', out['alertType'] if alert else out['alertKey'], alert or '')
        if desc:
            expect(f, f'{name}: its description key', al['descriptionKey'], desc)
        if name == 'withdrawn':
            expect(f, 'phase Withdrawn (the account goes once its group memberships end) is the same page as a deletion: Withdrawing, the object\'s message, nothing to press',
                   (out['titleKey'], out['subtitleKey'], out['fix'], al['actions'], al['description']), ('app.settings.invite.title-withdrawing', 'app.settings.invite.subtitle-withdrawing-done', 'none', [], 'The platform says: the invitation was withdrawn; the account is disabled'))
        if name.startswith('withdrawing'):
            expect(f, f'{name}: "Withdrawing the invitation" as information, with the object\'s own message word for word and no button',
                   (header['title'], al['title'], al['type'], al['description'], al['actions']), ('Invitation for Ada Example', 'Withdrawing the invitation', 'info', 'The platform says: checking that no account was created' if name == 'withdrawing-late-account' else 'The platform says: the invitation is being withdrawn', []))
        if name == 'retrying-mail-failed':
            expect(f, 'the next try is the object\'s own time', out['nextAt'], '2026-12-22T09:03:42Z')
        if name == 'retrying-name-reservation-refused':
            expect(f, 'an operator has to act: the message is the object\'s own, then the time of the next try', (al['title'], al['actions'], al['description'].startswith('Ask whoever runs the platform. The platform tries again at {moment:2026-12-22T09:15:12Z}. The platform says: authn does not allow this service')),
                   ('This invitation is waiting for a platform setting', [], True))
        if name == 'retrying-group-not-found':
            expect(f, 'a group that disappeared while the account exists is not a replacement and does not say no account was created', (al['actions'], 'No account was created' in al['description'], 'tries again at {moment:' in al['description']), ([], False, True))
        if name == 'failed-username-taken-after-account':
            expect(f, 'an account exists: the disabled-account sentence, the same one step', (al['description'], [a['resourceRefId'] for a in al['actions']]),
                   ('The account that was started is disabled. Choose another username; everything else you typed is kept.', ['settings-user-created-fix']))
    # the Users table reads the same objects: shape them with the table's own list stage, then draw
    stage = [st for st in IDP.get('RESTAction', 'settings-users')['spec']['api'] if st['name'] == 'invitations'][0]['filter']
    items = []
    for n in real:
        o = json.loads(json.dumps(real[n]))
        o['metadata']['name'] = n          # the fixtures all name the same person; the table keys rows by name
        items.append(o)
    shaped = tbi.jq(stage, {'invitations': {'items': items}})
    expect(f, 'the list stage keeps every invitation', [i['name'] for i in shaped], list(real))
    out, rows = table_rows({'invitations': shaped})
    words = {r['user']: r['signin'] for r in rows}
    expect(f, 'the table says each known state in its word', {n: words[n] for n in EXPECTED_REAL if n in words}, {n: v[5] for n, v in EXPECTED_REAL.items() if n in real})
    for r in rows:
        if r['signin'] == 'Withdrawing…':
            expect(f, f'{r["user"]}: a row being withdrawn offers no action', (r['invitePending'], r['canResend']), ('false', 'false'))
    return f


def check_unknown_and_new_reasons():
    f = []
    flt = ra_filter('settings-user-invitation')

    def page(obj):
        out = tbi.jq(flt, {'username': 'ada', 'invitation': obj})
        return out, widget('Alert', 'settings-user-created-alert', out, {'username': 'ada'}, 'alert ' + out['alertKey']), widget('PageHeader', 'settings-user-created-header', out, {'username': 'ada'}, 'header')
    # a reason the page does not know: the general alert with the object's own message, in both phases; no missing key
    for phase, typ in (('Failed', 'error'), ('Creating', 'warning')):
        out, al, _ = page(invitation('ada', phase, 'SomethingNew', message='the thing {time} broke; ask {message}'))
        expect(f, f'unknown reason in {phase}: general title, {typ}, no button', (al['title'], al['type'], al['actions'], al['titleKey'], al['descriptionKey']),
               ('The invitation needs attention', typ, [], K + 'unknown-title', K + 'unknown-description'))
        expect(f, f'unknown reason in {phase}: the message word for word, even with braces in it', al['description'], 'The platform says: the thing {time} broke; ask {message}')
        expect(f, f'unknown reason in {phase}: the message travels as a parameter', al['descriptionParams']['message'], 'the thing {time} broke; ask {message}')
        out, al, _ = page(invitation('ada', phase, 'SomethingNew', message='', next_at='2026-12-22T09:03:42Z'))
        expect(f, f'unknown reason in {phase}, no message: the reason code, and the time of the next try when it is set', (al['description'], al['descriptionKey']),
               ('The platform tries again at {moment:2026-12-22T09:03:42Z}. The platform says: SomethingNew', K + 'unknown-description-timed'))
    out, al, _ = page(invitation('ada', 'Failed'))
    expect(f, 'Failed with no reason and no message still gets an alert, never an empty key', (out['alertKey'], al['descriptionKey'], al['description']), (K + 'unknown', K + 'unknown-description-bare', 'The platform gave no reason.'))
    for reason in ('Creating', 'Deleting', 'Available'):
        out, _, _ = page(invitation('ada', 'Creating', reason, message='the account is being set up'))
        expect(f, f'the controller\'s own progress word {reason} in Creating draws no alert', out['alertKey'], '')
    # IdentityProviderUnavailable: phase Creating, nothing for the administrator to do
    out, al, hd = page(invitation('ada', 'Creating', 'IdentityProviderUnavailable', next_at='2026-12-22T09:03:42Z'))
    expect(f, 'IdentityProviderUnavailable with a time: its text, a warning, no button', (al['title'], al['description'], al['type'], al['actions'], out['fix']),
           ('The sign-in system isn’t responding', 'The platform tries again at {moment:2026-12-22T09:03:42Z}; you don’t need to do anything.', 'warning', [], 'none'))
    out, al, _ = page(invitation('ada', 'Creating', 'IdentityProviderUnavailable'))
    expect(f, 'IdentityProviderUnavailable with no time promises no new try', (al['descriptionKey'], 'tries again' in al['description'], al['type']), (K + 'identityproviderunavailable-description-noretry', False, 'warning'))
    # NameReservationRefused with no message falls back to the reason code
    out, al, _ = page(invitation('ada', 'Creating', 'NameReservationRefused', message=''))
    expect(f, 'NameReservationRefused with no message shows the reason code and promises no new try', (al['description'], al['descriptionKey']), ('Ask whoever runs the platform. The platform says: NameReservationRefused', K + 'namereservationrefused-description'))
    # GroupNotFound: Failed (replace) or Creating (tried again by itself, no replacement)
    out, al, _ = page(invitation('ada', 'Failed', 'GroupNotFound'))
    expect(f, 'GroupNotFound in Failed before an account exists: Change the groups, no account was created', (out['fix'], out['fixLabel'], al['description']), ('replace', 'Change the groups', 'No account was created. Change the groups; everything else you typed is kept.'))
    out, al, _ = page(invitation('ada', 'Failed', 'GroupNotFound', account=True))
    expect(f, 'GroupNotFound in Failed after an account was started: Change the groups, the account is disabled', (out['fix'], al['description']), ('replace', 'The account that was started is disabled. Change the groups; everything else you typed is kept.'))
    out, al, _ = page(invitation('ada', 'Creating', 'GroupNotFound', account=True, next_at='2026-12-22T09:03:42Z'))
    expect(f, 'GroupNotFound in Creating: warning, no replacement, never "No account was created", the time of the next try', (out['fix'], al['type'], al['actions'], 'No account was created' in al['description'], al['descriptionKey']),
           ('none', 'warning', [], False, K + 'groupnotfound-description-retry'))
    out, al, _ = page(invitation('ada', 'Creating', 'GroupNotFound', account=True))
    expect(f, 'GroupNotFound in Creating with no time: no promise of a new try', (out['fix'], al['descriptionKey'], 'tries again' in al['description']), ('none', K + 'groupnotfound-description-noretry', False))
    # the rule is the same for every reason that asks the person to replace: with and without an account
    for reason, label in (('UsernameTaken', 'Choose another username'), ('InvalidUsername', 'Choose another username'), ('EmailAlreadyUsed', 'Use another address'), ('GroupNotAllowed', 'Change the groups'), ('GroupNotFound', 'Change the groups')):
        for account in (False, True):
            out, al, _ = page(invitation('ada', 'Failed', reason, account=account))
            first = 'The account that was started is disabled.' if account else 'No account was created.'
            expect(f, f'{reason} {"with" if account else "without"} an account: {first[:-1]}, and the button {label}', (al['description'].startswith(first), out['fixLabel'], out['fix']), (True, label, 'replace'))
    # a group taken off the allowed list AFTER the mail went out: Failed, the account disabled, the person's link worthless
    late = invitation('ada', 'Failed', 'GroupNotAllowed', account=True)
    late['status']['mailSentAt'] = '2026-12-22T09:00:12Z'
    out, al, hd = page(late)
    expect(f, 'GroupNotAllowed after the mail went out: the account is disabled, Change the groups, no Send again, and no steps for the person (their link is worthless)',
           (al['description'].startswith('The account that was started is disabled.'), out['fixLabel'], out['fix'], [x['resourceRefId'] for x in al['actions'] if 'resend' in x['resourceRefId']], out['showSteps'], al['type']),
           (True, 'Change the groups', 'replace', [], False, 'error'))
    expect(f, 'GroupNotAllowed after the mail went out: the header does not say the mail is waiting for a first sign-in', 'sign' in (hd.get('subtitle') or '').lower(), False)
    # a reason that needs the person is not offered in phase Creating (the controller tries again by itself): it is a general alert
    out, al, _ = page(invitation('ada', 'Creating', 'UsernameTaken', message='x'))
    expect(f, 'UsernameTaken in Creating is not a replacement', (out['fix'], al['actions'], al['titleKey']), ('none', [], K + 'unknown-title'))
    # MailFailed: a next try only when the object says so (phase MailSent has none: the administrator presses Send again)
    out, al, _ = page(invitation('ada', 'MailSent', 'MailFailed'))
    expect(f, 'MailFailed in MailSent: the steps for the person are not told (no mail is out)', out['showSteps'], False)
    expect(f, 'MailFailed in MailSent: Send again, and no promise that the platform tries again', (out['fix'], 'tries again' in al['description'], al['descriptionKey'], al['type']), ('resend', False, K + 'mailfailed-description-noretry', 'warning'))
    out, al, _ = page(invitation('ada', 'Creating', 'MailFailed', next_at='2026-12-22T09:03:42Z'))
    expect(f, 'MailFailed in Creating with a time: says when the platform tries again', ('tries again at {moment:2026-12-22T09:03:42Z}' in al['description'], out['fix']), (True, 'resend'))
    # being withdrawn wins over phase and reason, but a finished withdrawal and a person who signed in keep their page
    for phase, reason in (('Failed', 'UsernameTaken'), ('Creating', 'MailFailed'), ('MailSent', None), ('Creating', 'NameCheckUnavailable')):
        out, al, hd = page(invitation('ada', phase, reason, message='checking that no account was created', deleting=True, account=True, next_at='2026-12-22T09:03:42Z'))
        expect(f, f'being deleted in {phase}/{reason}: information, no button, no steps, the object\'s own message (the plain sentence when it has none)', (hd['title'], al['type'], al['actions'], out['fix'], out['showSteps'], al['description']),
               ('Invitation for Ada Example', 'info', [], 'none', False, 'The platform says: checking that no account was created' if reason else 'The platform is checking that no account was left behind.'))
    out, al, _ = page(invitation('ada', 'Creating', 'Deleting', message='', deleting=True))
    expect(f, 'being deleted with no message: the plain sentence', (al['descriptionKey'], al['description']), (K + 'withdrawing-description-bare', 'The platform is checking that no account was left behind.'))
    out, al, hd = page(invitation('ada', 'Withdrawn', 'Deleting', message='waiting for the group memberships to end'))
    expect(f, 'phase Withdrawn with no deletion time yet is the same as a deletion', (out['withdrawing'], hd['title'], al['type'], al['actions'], al['description']), (True, 'Invitation for Ada Example', 'info', [], 'The platform says: waiting for the group memberships to end'))
    out, _, hd = page(invitation('ada', 'SignedIn', deleting=True))
    expect(f, 'a person who signed in keeps their own page even with a deletion time', (out['withdrawing'], out['alertKey']), (False, ''))
    return f


def check_users_table_withdrawing_row():
    f = []
    inv = [{'name': 'ada', 'who': 'Ada Example', 'phase': 'MailSent', 'reason': '', 'deleting': True}, {'name': 'grace', 'who': 'Grace Example', 'phase': 'Failed', 'reason': 'UsernameTaken', 'deleting': True},
           {'name': 'alan', 'who': 'Alan Example', 'phase': 'MailSent', 'reason': 'MailFailed', 'deleting': False}]
    _, rows = table_rows({'invitations': inv})
    byname = {r['user']: r for r in rows}
    acct = [{'name': 'a1', 'who': 'A One', 'phase': 'MailSent', 'reason': '', 'deleting': False, 'account': True}, {'name': 'a2', 'who': 'A Two', 'phase': 'Failed', 'reason': 'GroupNotFound', 'deleting': False, 'account': False},
            {'name': 'a3', 'who': 'A Three', 'phase': 'Creating', 'reason': '', 'deleting': False}, {'name': 'a4', 'who': 'A Four', 'phase': 'MailSent', 'reason': '', 'deleting': True, 'account': True}]
    _, arows = table_rows({'invitations': acct})
    ab = {r['user']: r for r in arows}
    expect(f, 'Withdraw is the account one only with an account, the no-account one without (a missing field counts as none)', {n: (ab[n]['inviteWithAccount'], ab[n]['inviteNoAccount']) for n in ab},
           {'a1': ('true', 'false'), 'a2': ('false', 'true'), 'a3': ('false', 'true'), 'a4': ('false', 'false')})
    expect(f, 'a row being withdrawn offers no action of any kind: no Manage access, no Withdraw, no Send again, no Remove', {k: ab['a4'][k] for k in ('canManage', 'inviteWithAccount', 'inviteNoAccount', 'inviteSignedIn', 'canResend', 'hasAccount', 'canDisable')},
           {'canManage': 'false', 'inviteWithAccount': 'false', 'inviteNoAccount': 'false', 'inviteSignedIn': 'false', 'canResend': 'false', 'hasAccount': 'false', 'canDisable': 'false'})
    expect(f, 'and the other rows keep Manage access', [ab[n]['canManage'] for n in ('a1', 'a2', 'a3')], ['true', 'true', 'true'])
    expect(f, 'an invitation being deleted shows Withdrawing… in the list, whatever its phase', {n: byname[n]['signin'] for n in byname}, {'ada': 'Withdrawing…', 'grace': 'Withdrawing…', 'alan': 'Email failed'})
    expect(f, 'and offers neither Withdraw nor Send again', {n: (byname[n]['invitePending'], byname[n]['canResend']) for n in byname}, {'ada': ('false', 'false'), 'grace': ('false', 'false'), 'alan': ('true', 'true')})
    stage = [st for st in IDP.get('RESTAction', 'settings-users')['spec']['api'] if st['name'] == 'invitations'][0]['filter']
    objs = [invitation('ada', 'MailSent', deleting=True), invitation('grace', 'Withdrawn', 'Deleting'), invitation('alan', 'SignedIn', deleting=True), invitation('kay', 'MailSent')]
    shaped = tbi.jq(stage, {'invitations': {'items': objs}})
    expect(f, 'the list stage marks only an invitation that is being withdrawn (phase Withdrawn counts, a signed-in person does not)', {i['name']: i['deleting'] for i in shaped}, {'ada': True, 'grace': True, 'alan': False, 'kay': False})
    return f


def check_add_user_is_offered_only_while_the_kind_is_served():
    """Add user on an invitation platform: the card always draws it; the button greys itself out with its reason (kind not served, then no right) and stays usable when nothing says no."""
    f = []
    # 1. the card that holds the button
    for service in ('missing', 'ready', 'denied', 'failed'):
        card = widget('Card', 'settings-users-card', {'invitationService': service, 'mayCreate': None}, {}, f'users card, service {service}')
        expect(f, f'service {service}: the card always draws Add user (the button greys itself out with its reason)', card['extraRefId'], 'settings-user-create-cta')
    # 2. the button itself
    for label, may, want in (('an explicit NO', False, True), ('yes', True, False), ('unanswered', None, False)):
        btn = widget('Button', 'settings-user-create-cta', {'invitationService': 'ready', 'mayCreate': may}, {}, f'add user, {label}')
        expect(f, f'create right {label}: greyed out is {want}', btn['disabled'], want)
    expect(f, 'the reason is the page\'s own sentence, keyed', (btn['disabledReason'], widget('Button', 'settings-user-create-cta', {'invitationService': 'ready', 'mayCreate': False}, {}, 'add user, denied')['disabledReasonKey']),
           ('Your account may not create invitations on this platform. Ask an administrator for access.', 'app.settings.invite.denied-description'))
    # 2b. ONE place decides why it is greyed out: the kind is not served first, then no right; an answer that says neither leaves it usable
    MISSING, DENIED = 'app.settings.invite.unavailable-missing-description', 'app.settings.invite.denied-description'
    for service, may, want_disabled, want_key in (('missing', None, True, MISSING), ('missing', True, True, MISSING), ('missing', False, True, MISSING),
                                                  ('ready', False, True, DENIED), ('ready', True, False, None), ('ready', None, False, None),
                                                  ('denied', None, False, None), ('failed', None, False, None), ('denied', False, True, DENIED)):
        b = widget('Button', 'settings-user-create-cta', {'invitationService': service, 'mayCreate': may}, {}, f'add user, {service} / {may}')
        expect(f, f'kind {service}, create right {may}: greyed out, and which reason', (b['disabled'], b['disabledReasonKey'] if b['disabled'] else None), (want_disabled, want_key))
    ra = IDP.get('RESTAction', 'settings-user-invite')
    stage = [st for st in ra['spec']['api'] if st['name'] == 'mayCreate'][0]['access']
    expect(f, 'the access stage asks for create on accountinvitations in the invitation namespace', (stage['verb'], stage['group'], stage['resource']), ('create', 'identity.krateo.io', 'accountinvitations'))
    flt = ra_filter('settings-user-invite')
    got = [tbi.jq(flt, {'invitations': {'items': []}, 'mayCreate': m})['mayCreate'] for m in ([{'allowed': False}], [{'allowed': True}], [], None)]
    expect(f, 'the filter hands on only an explicit answer', got, [False, True, None, None])
    # 3. kind missing: the Users tab is that of a platform without invitations
    data = {'basicUsers': [{'name': 'admin', 'groups': ['admins']}], 'grantBindings': [], 'mayPatchUser': [{'allowed': True}]}
    local = tbi.jq(LOCAL.get('RESTAction', 'settings-users')['spec']['filter'], data)
    idp = tbi.jq(ra_filter('settings-users'), dict(data, invitationsError={'code': 404, 'message': 'the server could not find the requested resource'}))
    for out in (local, idp):
        out.pop('deniedResend', None)
        for persona in out['personas']:
            persona.pop('invitation', None)         # the one key the invitation platform adds to a row; empty here
    expect(f, 'kind not served (404 on the list): the Users answer is exactly the answer without invitations, no unread list', idp, local)
    for code in (403, 500):
        out = tbi.jq(ra_filter('settings-users'), dict(data, invitationsError={'code': code}))
        expect(f, f'a {code} on the list is still said (the list may be incomplete)', out['unreadUsers'], True)
    lrows = [{c['valueKey']: c.get('stringValue') for c in row} for row in tbi.resolved_widget(LOCAL, 'Table', 'settings-users', tbi.jq(LOCAL.get('RESTAction', 'settings-users')['spec']['filter'], data), {}, 'users table, no invitations')['spec']['widgetData']['dataSource']]
    irows = [{c['valueKey']: c.get('stringValue') for c in row} for row in tbi.resolved_widget(IDP, 'Table', 'settings-users', tbi.jq(ra_filter('settings-users'), dict(data, invitationsError={'code': 404})), {}, 'users table, kind missing')['spec']['widgetData']['dataSource']]
    expect(f, 'and the rows are the same cells, plus only the invitation cells (no row of theirs)', [{k: v for k, v in r.items() if k in l} for r, l in zip(irows, lrows)] == lrows and len(irows) == len(lrows), True)
    return f


CHECKS = [check_local_is_untouched, check_add_user_is_offered_only_while_the_kind_is_served, check_every_filter_answers_every_input, check_real_objects_every_state, check_invitation_service_states, check_group_choice_is_exactly_the_list, check_form_fields_and_writes,
          check_replacement_form_comes_from_the_object, check_page_after_sending_every_phase_and_reason, check_unknown_and_new_reasons, check_users_table_withdrawing_row, check_fix_button_carries_only_the_name, check_buttons_one_primary,
          check_table_lists_invitations, check_no_secret_and_no_provider_name]


def main():
    global LOCAL, IDP
    args = sys.argv[1:]
    crds_dir = None
    if '--crds' in args:
        crds_dir = args[args.index('--crds') + 1]
    LOCAL = tbi.Chart(tbi.render(SETTINGS))
    IDP = tbi.Chart(tbi.render(SETTINGS, sets=['users.accounts=identityProvider']))
    failed = 0
    for check in CHECKS:
        try:
            problems = check()
        except (AssertionError, LookupError, RuntimeError, ValueError, KeyError, TypeError, IndexError) as exc:
            problems = [f'{type(exc).__name__}: {exc}']
        print(f'[{"FAIL" if problems else "PASS"}] {check.__name__.replace("check_", "").replace("_", " ")}')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    total = len(CHECKS)
    if crds_dir:
        total += 1
        problems = tbi.validate_resolved(crds_dir)
        print(f'[{"FAIL" if problems else "PASS"}] {len(tbi.RESOLVED)} resolved widgets validate against their CRDs')
        for p in dict.fromkeys(problems):
            print(f'        {p}')
        failed += bool(problems)
    print(f'\n{total - failed} of {total} checks passed ({tbi.JQ}{"" if crds_dir else "; resolved widgets NOT validated (no --crds)"})')
    return failed


if __name__ == '__main__':
    sys.exit(main())
