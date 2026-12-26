#!/usr/bin/env python3
"""Every row label of the blueprint onboarding page's facts, checks and summaries carries a catalog key, so the Italian page does not show English labels.

WHAT HAPPENED. The Italian sheets of the sandbox result and the approve facts showed "Result", "Run", "Finished at", "Approved by", "Metering"... in English: the
items were written as `{ label: "Result", value: ... }` with no `labelKey`, and nothing failed, because a literal label is valid in every other check.

WHAT THIS CHECKS. In every Descriptions template of the chart and in the RESTAction that builds their rows (_onboard-state.tpl, shared by blueprint-onboard-state and blueprint-onboard-render), each item object that has a `label:` and
goes on to a `value:`, `lines:` or `ok:` (a row of a Descriptions or of the Approve checks) also has a `labelKey:` before that. Two kinds of label are
not words and need no key: a record key name shown as it is (`validated.at`, `last-test`: lowercase identifiers joined by dots or dashes). Buttons (`label: ... primary:`)
are not rows and name their key in their own widget. A control proves the check can fail: the same templates with one `labelKey` removed are refused.
Usage: test-onboarding-label-keys.py. Exit code = failed checks.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import glob
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TPL = os.path.join(HERE, '..', 'helm', 'blueprint-onboarding-page', 'templates')
LABEL = re.compile(r'(?<![A-Za-z])label:\s*')
IDENT = re.compile(r'^"[a-z]+([.-][a-z]+)+"$')
ROW_AFTER = re.compile(r'\b(value|lines|ok):')


def findings(text):
    out = []
    for m in LABEL.finditer(text):
        rest = text[m.end():]
        # the label's own expression ends at the first top-level ", " that starts the next key; a row goes on to value/lines/ok, a button to primary/can/note
        nxt = re.search(r'(?<![A-Za-z])(value|lines|ok|primary|can|note|labelKey|line):', rest)
        if not nxt:
            continue
        word, head = nxt.group(1), rest[:nxt.start()]
        if word == 'labelKey':
            continue
        if head.strip().startswith('(.label |'):
            continue  # the chart's own `label` field read into the gate model ({capability, acr, label: (.label | str), ...}), not a row label
        # a labelKey may also come after other fields but before the row's value/lines/ok
        if word in ('value', 'lines', 'ok'):
            if IDENT.match(head.strip().rstrip(',').strip()):
                continue
            out.append(text.count('\n', 0, m.start()) + 1)
        elif word == 'line':
            continue  # {label: "Added", line: ...} builds a text line of the usage diff, not a row label
    return out


def scan(files):
    bad = []
    for f in files:
        with open(f) as fh:
            text = fh.read()
        for line in findings(text):
            bad.append((os.path.basename(f), line))
    return bad


def main():
    # the Descriptions widgets, and the RESTAction that builds the rows they show (the form, button and option labels are other widgets' fields)
    files = sorted(f for f in glob.glob(os.path.join(TPL, '*.yaml')) + glob.glob(os.path.join(TPL, '*.tpl')) if os.path.basename(f) == '_onboard-state.tpl' or re.search(r'^kind: Descriptions$', open(f).read(), re.M))
    fail = 0
    bad = scan(files)
    for name, line in bad:
        print(f'FAIL {name}:{line}: a row label with no labelKey')
        fail += 1
    rows = sum(len(re.findall(r'labelKey:', open(f).read())) for f in files)
    print(f'{len(files)} templates, {rows} labelKey fields, {len(bad)} row label(s) without a key')
    # control: remove one labelKey from the facts and the check must refuse it
    probe = os.path.join(TPL, 'descriptions.blueprint-approve-facts.yaml')
    text = open(probe).read()
    mutated = re.sub(r' labelKey: "[^"]+",', '', text, count=1)
    if mutated == text or not findings(mutated):
        print('FAIL control: a row label without its labelKey was not refused')
        fail += 1
    else:
        print('control ok: a row label without its labelKey is refused')
    # control 2: a literal Italian-visible label that is a plain word is refused, a record key name is not
    if not findings('{ label: "Result", value: 1 }') or findings('{ label: "validated.at", value: 1 }'):
        print('FAIL control: plain word / record key handling')
        fail += 1
    return fail


if __name__ == '__main__':
    sys.exit(main())
