#!/usr/bin/env python3
"""The rollup cut (scripts/vendor-portal-rollups.py): blob pin, fences, and drift. Offline, on synthetic documents.

Cases: the blob id is git's (known value); the cut takes each marked fence verbatim and the unmarked service
condition, and ignores the unmarked documentation fence; a missing stage, a duplicate stage and an unexpected
marker each fail the cut; and SOURCE names a full pin. CONTROL: the same document with one byte changed
in a statement yields a different cut, which is what --check reports as drift.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('vendor_rollups', os.path.join(HERE, 'vendor-portal-rollups.py'))
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)

failed = 0


def check(label, got, want):
    global failed
    ok = got == want
    failed += not ok
    print(f'[{"PASS" if ok else "FAIL"}] {label}' + ('' if ok else f': got {got!r}, want {want!r}'))


def refuses(fn, *a):
    try:
        fn(*a)
    except SystemExit as e:
        return str(e)
    return None


def doc(stages=v.STAGES, extra='', cond=True):
    t = '# doc\n'
    for s in stages:
        t += f'<!-- stage: {s} -->\n```sql\nSELECT {s}\nFROM t_{s}\n```\n\ntext\n\n'
    if cond:
        t += '```sql\nAND ServiceName IN (SELECT 1)\n```\n\n'
    t += '```sql\nSELECT rollup, cutover FROM state\n```\n' + extra
    return t


check('blob id is git\'s (hello\\n)', v.blob_sha(b'hello\n'), 'ce013625030ba8dba906f756967f9e9ca394464a')
cut = v.cut(doc())
check('six statements: five stages and the service condition', sorted(cut), sorted(v.STAGES + [v.UNMARKED]))
check('a statement is its fence verbatim, closing newline included', cut['tot'], 'SELECT tot\nFROM t_tot\n')
check('the service condition is the unmarked AND fence', cut[v.UNMARKED], 'AND ServiceName IN (SELECT 1)\n')
check('the state-query fence is documentation, not vendored', any('rollup' in s for s in cut.values()), False)
check('a missing stage fails the cut', 'statements' in (refuses(v.cut, doc(v.STAGES[:-1])) or ''), True)
check('a missing service condition fails the cut', 'statements' in (refuses(v.cut, doc(cond=False)) or ''), True)
check('a stage the chart does not name fails the cut', 'statements' in (refuses(v.cut, doc(v.STAGES + ['newstage'])) or ''), True)
check('a duplicated stage fails the cut', 'two statements' in (refuses(v.cut, doc(v.STAGES + ['tot'])) or ''), True)
changed = doc().replace('FROM t_phases', 'FROM t_phasez')
check('CONTROL: one byte changed in a statement is a different cut (what --check reports as drift)', v.cut(changed)['phases'] != cut['phases'], True)

pin = v.pinned()
# --verify-tag, against a stand-in for GitHub's API: a tag that moved, an annotated tag that is peeled, a changed blob.
def fake(tag_obj, blob):
    def api(path):
        if path.startswith('git/ref/tags/'):
            return {'object': tag_obj}
        if path.startswith('git/tags/'):
            return {'object': {'type': 'commit', 'sha': pin['commit']}}
        return {'sha': blob}
    return api


real = v.api
try:
    v.api = fake({'type': 'commit', 'sha': pin['commit']}, pin['blob'])
    check('verify-tag: the tag names the pinned commit and the document is the pinned blob', v.verify_tag(pin), [])
    v.api = fake({'type': 'tag', 'sha': 'x' * 40}, pin['blob'])
    check('verify-tag: an annotated tag is peeled to its commit', v.verify_tag(pin), [])
    v.api = fake({'type': 'commit', 'sha': 'f' * 40}, pin['blob'])
    check('CONTROL verify-tag: a tag moved to another commit is reported', len(v.verify_tag(pin)), 1)
    v.api = fake({'type': 'commit', 'sha': pin['commit']}, '0' * 40)
    check('CONTROL verify-tag: a document that is not the pinned blob is reported', len(v.verify_tag(pin)), 1)
finally:
    v.api = real
check('SOURCE pins repo, path, tag, commit and blob', sorted(pin), ['blob', 'commit', 'path', 'repo', 'tag'])
check('the commit and blob are full shas', (len(pin['commit']), len(pin['blob'])), (40, 40))
names = sorted(f[:-4] for f in os.listdir(v.DIR) if f.endswith('.sql'))
check('the chart vendors exactly the six statements', names, sorted(v.STAGES + [v.UNMARKED]))
print(f'{"FAILED" if failed else "ok"}: {failed} failure(s)')
sys.exit(1 if failed else 0)
