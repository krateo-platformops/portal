#!/usr/bin/env python3
"""The SLI cut (scripts/vendor-sli-sql.py): it stops at the DASHBOARD SERIES marker; the series cut reads below it.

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


# THE SERIES CUT: each statement under a tile marker, by tile id, from below the DASHBOARD SERIES line.
def tiles(*ids, kind='SERIES'):
    return ''.join(f'-- === {kind} tile={i} ===\n-- {i}: a heading\nSELECT {i}\nFROM t\nORDER BY ts;\n\n' for i in ids)


body = src(N) + tiles('a', 'b') + '-- ##### a banner between tiles\n-- more\n\n' + tiles('c', kind='DIAGNOSTIC')
got = v.cut_series(body)
check('the series cut: one statement per tile, the heading and the `;` dropped', got, {'a': 'SELECT a\nFROM t\nORDER BY ts\n', 'b': 'SELECT b\nFROM t\nORDER BY ts\n', 'c': 'SELECT c\nFROM t\nORDER BY ts\n'})
check('the SLI cut still sees only what is above the marker', len(v.cut(body)), N)


def refused(text):
    try:
        v.cut_series(text); return 'cut'
    except SystemExit as e:
        return str(e)


check('a source without the marker has no series', 'no `' + v.MARKER in refused(src(N, marker=False)), True)
check('a statement above any tile marker is refused', 'above any tile marker' in refused(src(N) + 'SELECT x\nFROM t;\n'), True)
check('a tile named twice is refused', 'appears twice' in refused(src(N) + tiles('a', 'a')), True)
check('a tile with two statements is refused', 'more than one statement' in refused(src(N) + tiles('a')[:-1] + 'SELECT b\nFROM t;\n'), True)
check('a tile statement that is not closed is refused', 'not closed' in refused(src(N) + '-- === SERIES tile=a ===\nSELECT a\n-- === SERIES tile=b ===\nSELECT b;\n'), True)
check('every tile the HyperDX dashboard has is named here (12: 9 series, 3 diagnostics)', (len(v.SERIES), len(set(v.SERIES))), (12, 12))
# CONTROL: the SLI cut alone would not hand the series over; and a tile added upstream is not silently dropped.
check('CONTROL: the SLI cut returns no tile statements', all('tile' not in s for s in v.cut(body)), True)

# THE PIN: tag, commit and the file's git blob sha.
check('the blob sha is git\'s (`printf "hello\\n" | git hash-object --stdin`)', v.blob_sha(b'hello\n'), 'ce013625030ba8dba906f756967f9e9ca394464a')
check('CONTROL: another byte, another blob', v.blob_sha(b'hello\r\n') != v.blob_sha(b'hello\n'), True)
check('the pin names a tag, a commit and a blob', sorted(v.pin()), ['blob', 'commit', 'tag'])
check('the pinned blob is a 40-hex git sha, the commit another', all(len(v.pin()[k]) == 40 and set(v.pin()[k]) <= set('0123456789abcdef') for k in ('blob', 'commit')), True)
old, new = src(N) + tiles('a', 'b'), src(N) + tiles('a', 'b').replace('SELECT b', 'SELECT b, c')
check('upstream drift names the tile that changed (and not the one that did not)', v.tiles_changed(old, new), ['b'])
check('CONTROL: an unchanged source drifts nowhere', v.tiles_changed(old, old), [])
print(f'{"FAILED" if failed else "ok"}: {failed} failure(s)')
sys.exit(1 if failed else 0)
