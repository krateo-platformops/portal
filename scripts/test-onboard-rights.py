#!/usr/bin/env python3
"""The controls of /blueprints/onboard whose write the caller may not make are locked and say why: register (create a record) and validate, new version,
contract on and off, reject and submit again (patch a record). Only a clear no locks; no answer, or one that was not evaluated, leaves them usable.
Reads the chart's own jq. Exit code = number of failed checks."""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location('onboard', os.path.join(HERE, 'test-blueprint-onboard.py'))
ob = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ob)

NO, YES, UNKNOWN = {'allowed': False, 'evaluated': True}, {'allowed': True, 'evaluated': True}, {'allowed': False, 'evaluated': False}
FORMS = {'blueprint-register-form': ('create', 'register.denied'), 'blueprint-validate-form': ('patch', 'record.denied'),
         'blueprint-reject-form': ('patch', 'record.denied'), 'blueprint-newversion-form': ('patch', 'record.denied')}
BUTTONS = {'blueprint-contract-optin': 'record.denied', 'blueprint-contract-off': 'record.denied', 'blueprint-rejected-again': 'record.denied'}
failures = []
count = 0


def check(label, got, want):
    global count
    count += 1
    if got != want:
        failures.append(f'{label}: {got!r} != {want!r}')


def answers(create, patch):
    extras = {'name': 'blueprint-a'}
    if create is not None:
        extras['mayCreateRecord'] = create
    return ob.state(extras, record=ob.record(), may=patch if patch is not None else {})


def last(key):
    return key.replace('app.blueprint-onboarding.', '')


def main():
    for label, create, patch, want in (('clear no', NO, NO, True), ('yes', YES, YES, False), ('not evaluated', UNKNOWN, UNKNOWN, False), ('no answer', None, None, False)):
        st = answers(create, patch)
        check(f'{label}: what the state says', st['denied'], {'create': want, 'patch': want})
        for name, (verb, key) in FORMS.items():
            form = ob.DOCS[('Form', name)]
            check(f'{label}: {name} fields and reason', (ob.tpl(form, st, 'disabled'), [last(n['titleKey']) for n in ob.tpl(form, st, 'notices')]), (want, [key] if want else []))
            if name != 'blueprint-newversion-form':
                check(f'{label}: {name} submit', ob.tpl(form, st, 'submitDisabled'), want)
        for name, key in BUTTONS.items():
            button = ob.DOCS[('Button', name)]
            check(f'{label}: {name}', (ob.tpl(button, st, 'disabled'), last(ob.tpl(button, st, 'disabledReasonKey'))), (want, key if want else ''))
    # the two questions are independent: who may patch but not create is locked at Register only
    st = answers(NO, YES)
    check('may patch, may not create: Register locked, the record forms not', (ob.tpl(ob.DOCS[('Form', 'blueprint-register-form')], st, 'disabled'), ob.tpl(ob.DOCS[('Form', 'blueprint-validate-form')], st, 'disabled'), ob.tpl(ob.DOCS[('Button', 'blueprint-rejected-again')], st, 'disabled')), (True, False, False))
    # the first save of the test values is a create; saved values are patched, so a clear no locks only while nothing is saved
    form, flags = ob.DOCS[('Form', 'blueprint-sandbox-values-form')], ob.DOCS[('RESTAction', 'blueprint-sandbox-values')]['spec']
    check('test values: the question', [a['access']['verb'] for a in flags['api'] if a['name'] == 'mayCreateValues'], ['create'])
    for label, answer, exists, want in (('clear no, nothing saved', NO, False, True), ('clear no, values saved', NO, True, False), ('yes', YES, False, False), ('not evaluated', UNKNOWN, False, False), ('no answer', None, False, False)):
        got = ob.jq(flags['filter'], dict({'name': 'blueprint-a', 'username': 'admin-a'}, **({} if answer is None else {'mayCreateValues': answer})))['denied']['createValues']
        data = {'denied': {'createValues': got}, 'sandboxValues': {'can': {'write': True}, 'write': {'exists': exists}}}
        check(f'test values, {label}: fields, submit, reason', (ob.tpl(form, data, 'disabled'), ob.tpl(form, data, 'submitDisabled'), [last(n['titleKey']) for n in ob.tpl(form, data, 'notices')]),
              (want, want, ['sandbox-values.denied'] if want else []))
    data = {'denied': {'createValues': False}, 'sandboxValues': {'can': {'write': False}, 'write': {'exists': False}}}
    check('test values, not an approver: submit stays off, no permission notice', (ob.tpl(form, data, 'submitDisabled'), ob.tpl(form, data, 'notices')), (True, []))
    # control: a definition that locks on anything but a yes is caught by the not-evaluated row
    clear = ob.DOCS[('RESTAction', 'blueprint-onboard-state')]['spec']['filter']
    broken = clear.replace('$a.allowed == false and $a.evaluated != false', '$a.allowed != true')
    got = ob.jq(broken, {'name': 'blueprint-a', 'username': 'admin-a', 'mayDecide': UNKNOWN, 'mayCreateRecord': UNKNOWN})['denied']
    check('control: locking on no answer is caught', (broken != clear, got), (True, {'create': True, 'patch': True}))
    for f in failures:
        print(f'FAIL {f}')
    print(f'test-onboard-rights: {count} check(s), {len(failures)} failure(s)')
    return len(failures)


if __name__ == '__main__':
    sys.exit(main())
