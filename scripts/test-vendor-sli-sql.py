#!/usr/bin/env python3
"""The SLI cut (scripts/vendor-sli-sql.py): it stops at the DASHBOARD SERIES marker.

Offline, on synthetic sources. Cases: statements below the marker are ignored; a source without the
marker and with the same number of statements as NAMES still cuts (the pre-marker pin); a source
without the marker and with extra statements fails naming the marker. CONTROL: the same source cut
by the old rule (no marker handling) yields extra statements, which is what the NAMES check rejects.
"""
if __name__ == '__main__':
    import _args
    _args.check()
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('vendor_sli', os.path.join(HERE, 'vendor-sli-sql.py'))
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)

failed = 0


def check(label, got, want):
    global failed
    ok = got == want
    failed += not ok
    print(f'[{"PASS" if ok else "FAIL"}] {label}' + ('' if ok else f': got {got!r}, want {want!r}'))


def src(n, series=0, marker=True):
    t = ''.join(f'-- heading {i}\nSELECT {i}\nFROM t;\n\n' for i in range(n))
    if marker:
        t += f'{v.MARKER} ##########\n-- needs --param_step\n'
    t += ''.join(f'SELECT s{i}\nFROM series;\n' for i in range(series))
    return t


def old_cut(text):
    """The cut as it was before the marker: every statement in the file."""
    out, buf = [], []
    for line in text.splitlines():
        if not buf and (not line.strip() or line.lstrip().startswith('--')):
            continue
        buf.append(line)
        if line.rstrip().endswith(';'):
            out.append('\n'.join(buf)); buf = []
    return out


N = len(v.NAMES)
text = src(N, series=3)
check('statements after the marker are ignored', len(v.cut(text)), N)
check('the SLI statements are the ones above it', v.cut(text)[0], 'SELECT 0\nFROM t\n')
check('a source with the marker and nothing after it cuts', len(v.cut(src(N))), N)
check('the pre-marker source (exactly NAMES statements, no marker) still cuts', len(v.cut(src(N, marker=False))), N)
try:
    v.cut(src(N, series=2, marker=False)); got = 'cut'
except SystemExit as e:
    got = 'marker' if v.MARKER in str(e) else str(e)
check('no marker and extra statements fails naming the marker', got, 'marker')
check('CONTROL: without the marker handling the series statements are counted (what NAMES rejects)',
      len(old_cut(text)) != N, True)
print(f'{"FAILED" if failed else "ok"}: {failed} failure(s)')
sys.exit(1 if failed else 0)
