"""A jq reader that answers one question: which keys of the INPUT OBJECT does this program read?

It is a parser for the jq/gojq subset the portal charts use, plus a scope-aware walk. The walk
tracks, for every sub-expression, WHAT its input is:

  R  the root input object (widget data source / RESTAction dict)   -> `.foo` reads key foo
  P  the api-step filter pig {extras, <stage>, slice}               -> `.extras` is E, `.foo` is the stage
  E  the request-extras object (`.extras` of P)                     -> `.foo` reads extra foo
  O  anything else (an element, a field's value, a string, ...)     -> `.foo` reads nothing we track

`.a | .b`: b's input is a's output, so b reads nothing from the root; `. as $d | $d.b` reads b;
`map(.b)` reads nothing (elements); `select(.b)`/`if .b`/`.a // .b`/`{b}`/`"\\(.b)"` read b because they
evaluate against the same input. Variables bound to the root keep the kind. Function definitions are
analysed at each call site with the call-site input, and closure parameters are evaluated where used.

Anything it cannot attribute to a name (`.[$k]`, `keys`, `to_entries`, `..`, `.[]` on the root) is
reported as a DYNAMIC read, never silently dropped.
"""
import re

R, P, E, O = 'R', 'P', 'E', 'O'

KEYWORDS = {'def', 'if', 'then', 'elif', 'else', 'end', 'as', 'reduce', 'foreach', 'try', 'catch', 'label',
            'import', 'include', 'and', 'or', '__loc__'}


def isr(k):
    """A root object, or the root with keys added (`. + {a}`, `.a = 1`)."""
    return k == R or (isinstance(k, tuple) and k[0] == 'R+')


def isrx(k):
    return isr(k) or k == E


def added(k):
    return k[1] if isinstance(k, tuple) and k[0] == 'R+' else frozenset()


def merge(kinds):
    """The kind of a value that is one of `kinds`: root-derived when any of them is (reading a key of it may
    read the root), with only the keys every root-derived alternative added."""
    roots = [k for k in kinds if isr(k)]
    if not roots:
        return O
    adds = frozenset.intersection(*[added(k) for k in roots]) if len(roots) == len(kinds) else frozenset()
    return ('R+', adds) if adds else R


def obj_keys(node):
    """The literal keys of an object-construction node, or None."""
    if node[0] == 'paren':
        return obj_keys(node[1])
    if node[0] != 'obj':
        return None
    out = set()
    for key, _ in node[1]:
        if key[0] != 'lit':
            return None
        out.add(key[1])
    return frozenset(out)


class JqError(Exception):
    pass


# ---------------------------------------------------------------- lexer
TOKEN_RE = re.compile(r'''
    (?P<ws>\s+|\#[^\n]*)
  | (?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<dotdot>\.\.)
  | (?P<field>\.[A-Za-z_][A-Za-z0-9_]*)
  | (?P<var>\$(?:__loc__|__prog_args|[A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)*))
  | (?P<fmt>@[A-Za-z0-9_]+)
  | (?P<ident>[A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)*)
  | (?P<op>\?//|//=|\|=|\+=|-=|\*=|/=|%=|==|!=|<=|>=|//|[|,+\-*/%=<>()\[\]{}:;?.])
''', re.X)


def lex(src):
    toks, i, n = [], 0, len(src)
    while i < n:
        if src[i] == '"':
            parts, i = lex_string(src, i)
            toks.append(('str', parts))
            continue
        m = TOKEN_RE.match(src, i)
        if not m:
            raise JqError('cannot lex %r' % src[i:i + 20])
        i = m.end()
        k = m.lastgroup
        if k == 'ws':
            continue
        v = m.group(k)
        if k == 'ident' and v in KEYWORDS:
            k = 'kw'
        toks.append((k, v))
    return toks


def lex_string(src, i):
    """src[i] == '"'. Returns (parts, next index); parts = [str | ('expr', ast)]."""
    i += 1
    parts, buf, n = [], [], len(src)
    while i < n:
        c = src[i]
        if c == '"':
            if buf:
                parts.append(''.join(buf))
            return parts, i + 1
        if c == '\\':
            if i + 1 >= n:
                break
            d = src[i + 1]
            if d == '(':
                depth, j = 1, i + 2
                while j < n and depth:
                    if src[j] == '"':
                        _, j = lex_string(src, j)
                        continue
                    if src[j] == '(':
                        depth += 1
                    elif src[j] == ')':
                        depth -= 1
                    j += 1
                if depth:
                    raise JqError('unterminated \\( in string')
                if buf:
                    parts.append(''.join(buf))
                    buf = []
                parts.append(('expr', parse(src[i + 2:j - 1])))
                i = j
                continue
            buf.append({'n': '\n', 't': '\t', 'r': '\r'}.get(d, d))
            i += 2
            continue
        buf.append(c)
        i += 1
    raise JqError('unterminated string')


# ---------------------------------------------------------------- parser
class Parser:
    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else ('eof', '')

    def next(self):
        tok = self.peek()
        self.i += 1
        return tok

    def isop(self, v, k=0):
        t = self.peek(k)
        return t[0] == 'op' and t[1] == v

    def iskw(self, v):
        t = self.peek()
        return t[0] == 'kw' and t[1] == v

    def expect_op(self, v):
        t = self.next()
        if t != ('op', v):
            raise JqError('expected %r, got %r' % (v, t))

    def expect_kw(self, v):
        t = self.next()
        if t != ('kw', v):
            raise JqError('expected %r, got %r' % (v, t))

    # Exp := def | comma-level ('|' Exp)?
    def pipe(self, nocomma=False):
        if self.iskw('def'):
            d = self.funcdef()
            return ('def', d, self.pipe(nocomma))
        if self.iskw('label'):
            self.next()
            self.next()  # $name
            self.expect_op('|')
            return ('label', self.pipe(nocomma))
        lhs = self.alt() if nocomma else self.comma()
        if self.isop('|'):
            self.next()
            return ('pipe', lhs, self.pipe(nocomma))
        return lhs

    def comma(self):
        lhs = self.alt()
        while self.isop(','):
            self.next()
            lhs = ('comma', lhs, self.alt())
        return lhs

    def alt(self):  # '//' right assoc, below assignment
        lhs = self.assign()
        if self.isop('//'):
            self.next()
            return ('alt', lhs, self.alt())
        return lhs

    def assign(self):
        lhs = self.orop()
        t = self.peek()
        if t[0] == 'op' and t[1] in ('=', '|=', '+=', '-=', '*=', '/=', '%=', '//='):
            self.next()
            return ('assign', t[1], lhs, self.alt())
        return lhs

    def orop(self):
        lhs = self.andop()
        while self.iskw('or'):
            self.next()
            lhs = ('bin', 'or', lhs, self.andop())
        return lhs

    def andop(self):
        lhs = self.cmp()
        while self.iskw('and'):
            self.next()
            lhs = ('bin', 'and', lhs, self.cmp())
        return lhs

    def cmp(self):
        lhs = self.add()
        t = self.peek()
        if t[0] == 'op' and t[1] in ('==', '!=', '<', '<=', '>', '>='):
            self.next()
            return ('bin', t[1], lhs, self.add())
        return lhs

    def add(self):
        lhs = self.mul()
        while self.peek()[0] == 'op' and self.peek()[1] in ('+', '-'):
            op = self.next()[1]
            lhs = ('bin', op, lhs, self.mul())
        return lhs

    def mul(self):
        lhs = self.unary()
        while self.peek()[0] == 'op' and self.peek()[1] in ('*', '/', '%'):
            op = self.next()[1]
            lhs = ('bin', op, lhs, self.unary())
        return lhs

    def unary(self):
        if self.isop('-'):
            self.next()
            return ('neg', self.unary())
        return self.postfix()

    def funcdef(self):
        self.expect_kw('def')
        name = self.next()
        if name[0] not in ('ident', 'kw'):
            raise JqError('bad def name %r' % (name,))
        params = []
        if self.isop('('):
            self.next()
            while True:
                p = self.next()
                params.append(p[1])  # 'x' closure or '$x' value
                if self.isop(';'):
                    self.next()
                    continue
                break
            self.expect_op(')')
        self.expect_op(':')
        body = self.pipe()
        self.expect_op(';')
        return (name[1], params, body)

    def postfix(self):
        t = self.term()
        while True:
            if self.isop('?'):
                self.next()
                t = ('opt', t)
            elif self.peek()[0] == 'field':
                t = ('idx', t, ('lit', self.next()[1][1:]))
            elif self.isop('.') and self.peek(1)[0] == 'str':
                self.next()
                t = ('idx', t, self.strkey(self.next()))
            elif self.isop('.') and self.isop('[', 1):
                self.next()
            elif self.isop('['):
                t = self.bracket(t)
            elif self.iskw('as'):
                self.next()
                pats = self.patterns()
                self.expect_op('|')
                return ('bind', t, pats, self.pipe())
            else:
                return t

    def strkey(self, tok):
        parts = tok[1]
        if all(isinstance(p, str) for p in parts):
            return ('lit', ''.join(parts))
        return ('dyn', [p[1] for p in parts if not isinstance(p, str)])

    def bracket(self, base):
        self.expect_op('[')
        if self.isop(']'):
            self.next()
            return ('iter', base)
        if self.isop(':'):
            self.next()
            hi = self.pipe()
            self.expect_op(']')
            return ('slice', base, None, hi)
        e = self.pipe()
        if self.isop(':'):
            self.next()
            hi = None if self.isop(']') else self.pipe()
            self.expect_op(']')
            return ('slice', base, e, hi)
        self.expect_op(']')
        if e[0] == 'str' and all(isinstance(p, str) for p in e[1]):
            return ('idx', base, ('lit', ''.join(e[1])))
        return ('idx', base, ('expr', e))

    def patterns(self):
        pats = [self.pattern()]
        while self.isop('?//'):
            self.next()
            pats.append(self.pattern())
        return pats

    def pattern(self):
        t = self.peek()
        if t[0] == 'var':
            self.next()
            return ('pvar', t[1][1:])
        if self.isop('['):
            self.next()
            els = []
            while True:
                els.append(self.pattern())
                if self.isop(','):
                    self.next()
                    continue
                break
            self.expect_op(']')
            return ('parr', els)
        if self.isop('{'):
            self.next()
            ents = []
            while True:
                t = self.next()
                if t[0] == 'var':
                    key = ('lit', t[1][1:])
                    val = ('pvar', t[1][1:])
                    if self.isop(':'):
                        self.next()
                        val = self.pattern()
                    ents.append((key, val, t[1][1:]))
                else:
                    if t[0] in ('ident', 'kw'):
                        key = ('lit', t[1])
                    elif t[0] == 'str':
                        key = self.strkey(t)
                    elif t == ('op', '('):
                        e = self.pipe()
                        self.expect_op(')')
                        key = ('expr', e)
                    else:
                        raise JqError('bad object pattern key %r' % (t,))
                    self.expect_op(':')
                    ents.append((key, self.pattern(), None))
                if self.isop(','):
                    self.next()
                    continue
                break
            self.expect_op('}')
            return ('pobj', ents)
        raise JqError('bad pattern at %r' % (t,))

    def term(self):
        t = self.next()
        k, v = t
        if k == 'num':
            return ('lit_',)
        if k == 'str':
            return ('str', v)
        if k == 'fmt':
            if self.peek()[0] == 'str':
                return ('str', self.next()[1])
            return ('fmtfn',)
        if k == 'dotdot':
            return ('recurse',)
        if k == 'field':
            return ('idx', ('id',), ('lit', v[1:]))
        if k == 'var':
            return ('var', v[1:])
        if k == 'op':
            if v == '.':
                if self.peek()[0] == 'str':
                    return ('idx', ('id',), self.strkey(self.next()))
                return ('id',)
            if v == '(':
                e = self.pipe()
                self.expect_op(')')
                return ('paren', e)
            if v == '[':
                if self.isop(']'):
                    self.next()
                    return ('arr', None)
                e = self.pipe()
                self.expect_op(']')
                return ('arr', e)
            if v == '{':
                return self.obj()
            if v == '-':
                return ('neg', self.postfix())
        if k == 'kw':
            if v == 'if':
                return self.ifexp()
            if v == 'reduce':
                src = self.postfix_noas()
                self.expect_kw('as')
                pats = self.patterns()
                self.expect_op('(')
                init = self.pipe()
                self.expect_op(';')
                upd = self.pipe()
                self.expect_op(')')
                return ('reduce', src, pats, init, upd)
            if v == 'foreach':
                src = self.postfix_noas()
                self.expect_kw('as')
                pats = self.patterns()
                self.expect_op('(')
                init = self.pipe()
                self.expect_op(';')
                upd = self.pipe()
                ext = None
                if self.isop(';'):
                    self.next()
                    ext = self.pipe()
                self.expect_op(')')
                return ('foreach', src, pats, init, upd, ext)
            if v == 'try':
                body = self.postfix_noas()
                if self.iskw('catch'):
                    self.next()
                    return ('try', body, self.postfix_noas())
                return ('try', body, None)
            if v == 'def':
                self.i -= 1
                d = self.funcdef()
                return ('def', d, self.pipe())
            if v == 'label':
                self.i -= 1
                return self.pipe()
        if k in ('ident', 'kw'):
            name = v
            args = []
            if self.isop('('):
                self.next()
                while True:
                    args.append(self.pipe())
                    if self.isop(';'):
                        self.next()
                        continue
                    break
                self.expect_op(')')
            return ('call', name, args)
        raise JqError('unexpected token %r' % (t,))

    def postfix_noas(self):
        """A PostTerm: a term with postfix operators but no `as` binding (reduce/foreach/try operand)."""
        t = self.term()
        while True:
            if self.isop('?'):
                self.next()
                t = ('opt', t)
            elif self.peek()[0] == 'field':
                t = ('idx', t, ('lit', self.next()[1][1:]))
            elif self.isop('.') and self.peek(1)[0] == 'str':
                self.next()
                t = ('idx', t, self.strkey(self.next()))
            elif self.isop('.') and self.isop('[', 1):
                self.next()
            elif self.isop('['):
                t = self.bracket(t)
            else:
                return t

    def ifexp(self):
        cond = self.pipe()
        self.expect_kw('then')
        then = self.pipe()
        branches = [(cond, then)]
        els = None
        while True:
            if self.iskw('elif'):
                self.next()
                c = self.pipe()
                self.expect_kw('then')
                branches.append((c, self.pipe()))
            elif self.iskw('else'):
                self.next()
                els = self.pipe()
                self.expect_kw('end')
                break
            else:
                self.expect_kw('end')
                break
        return ('if', branches, els)

    def obj(self):
        ents = []
        while not self.isop('}'):
            t = self.next()
            k, v = t
            if k == 'var':
                key, val = ('lit', v[1:]), ('var', v[1:])
                shorthand = True
            elif k in ('ident', 'kw'):
                key, val = ('lit', v), ('idx', ('id',), ('lit', v))
                shorthand = True
            elif k == 'str':
                key = self.strkey(t)
                val = ('idx', ('id',), key)
                shorthand = True
            elif k == 'fmt' and self.peek()[0] == 'str':
                key = self.strkey(self.next())
                val = ('idx', ('id',), key)
                shorthand = True
            elif k == 'num':
                key, val, shorthand = ('lit', v), ('id',), True
            elif t == ('op', '('):
                e = self.pipe()
                self.expect_op(')')
                key, val, shorthand = ('expr', e), None, False
            else:
                raise JqError('bad object key %r' % (t,))
            if self.isop(':'):
                self.next()
                val = self.pipe(nocomma=True)
                shorthand = False
            ents.append((key, val))
            if self.isop(','):
                self.next()
                continue
            break
        self.expect_op('}')
        return ('obj', ents)


def parse(src):
    toks = lex(src)
    # module directives (`include "m"; import "m" as n;`) define functions we cannot see: skip them
    while toks and toks[0][0] == 'kw' and toks[0][1] in ('include', 'import'):
        j = next((i for i, x in enumerate(toks) if x == ('op', ';')), None)
        if j is None:
            raise JqError('unterminated include/import')
        toks = toks[j + 1:]
    p = Parser(toks)
    e = p.pipe()
    if p.peek()[0] != 'eof':
        raise JqError('trailing input at %r' % (p.peek(),))
    return e


# ---------------------------------------------------------------- analysis
# builtins whose closure arguments run against the ELEMENTS of the input (never the input itself)
ELEM_CLOSURE = {'map', 'map_values', 'sort_by', 'group_by', 'unique_by', 'min_by', 'max_by', 'with_entries',
                'walk', 'any', 'all', 'paths', 'recurse', 'until', 'while', 'repeat', 'to_entries_by',
                'flatten_by', 'sub', 'gsub', 'ascii_by', 'recurse_down', 'in_by'}
# builtins that look at the whole input object when applied to it
WHOLE = {'keys', 'keys_unsorted', 'to_entries', 'with_entries', 'map_values', 'map', 'values', 'length',
         'tojson', 'tostring', 'add', 'del', 'delpaths', 'paths', 'leaf_paths', 'walk', 'flatten', 'any', 'all',
         'sort', 'unique', 'reverse', 'first', 'last', 'min', 'max', 'tostream', 'fromstream', 'splits',
         'getpath', 'has', 'in', 'inside', 'contains', 'path'}
# builtins that read nothing from the input object itself even when applied to it
NO_READ = {'not', 'empty', 'error', 'now', 'env', 'input', 'inputs', 'null', 'true', 'false', 'range', 'limit',
           'select', 'if', 'debug', 'stderr', 'input_line_number', 'halt', 'halt_error', 'type', 'isempty',
           'infinite', 'nan', 'isnan', 'isinfinite', 'isnormal', 'builtins', 'input_filename', 'tojson',
           'tostring', 'ascii_downcase', 'ascii_upcase', 'ltrimstr', 'rtrimstr', 'startswith', 'endswith',
           'test', 'match', 'capture', 'scan', 'split', 'join', 'ascii', 'tonumber', 'floor', 'ceil', 'round',
           'sqrt', 'abs', 'fabs', 'trim', 'ltrim', 'rtrim', 'explode', 'implode', 'fromjson', 'todate',
           'fromdate', 'dateadd', 'datesub', 'date', 'strftime', 'strptime', 'mktime', 'gmtime', 'localtime',
           'strflocaltime', 'todateiso8601', 'fromdateiso8601', 'tojson', 'ascii', 'splits', 'sub', 'gsub',
           'utf8bytelength', 'getpath', 'min_by', 'max_by', 'first', 'last', 'nth', 'tostring'}


class Reads:
    def __init__(self):
        self.names = {}     # name -> where
        self.dynamic = []   # (what)

    def add(self, name, src=''):
        self.names.setdefault(name, src)

    def dyn(self, what):
        if what not in self.dynamic:
            self.dynamic.append(what)


class Closure:
    def __init__(self, node, env, funcs):
        self.node, self.env, self.funcs = node, env, funcs


class Analyzer:
    def __init__(self, reads):
        self.r = reads
        self.depth = 0
        self.active = set()

    def lit_of(self, node):
        """The constant string a node is, else None."""
        if node[0] == 'str' and all(isinstance(p, str) for p in node[1]):
            return ''.join(node[1])
        if node[0] == 'paren':
            return self.lit_of(node[1])
        return None

    def read(self, kind, name):
        if isrx(kind) and name not in added(kind):
            self.r.add(name)
        # P / O: nothing tracked

    def field(self, kind, name):
        """Result kind of `<kind>.name`, recording the read."""
        if isrx(kind):
            self.read(kind, name)
            return O
        if kind == P and name == 'extras':
            return E
        return O

    def an(self, n, ctx, env, funcs):
        self.depth += 1
        if self.depth > 6000:
            raise JqError('analysis too deep')
        try:
            return self._an(n, ctx, env, funcs)
        finally:
            self.depth -= 1

    def _an(self, n, ctx, env, funcs):
        k = n[0]
        a = lambda x, c=ctx, e=env, f=funcs: self.an(x, c, e, f)  # noqa: E731
        if k == 'id':
            return ctx
        if k == 'lit_':
            return O
        if k == 'recurse':
            if isrx(ctx):
                self.r.dyn('..')
            return O
        if k == 'paren':
            return a(n[1])
        if k == 'opt':
            return a(n[1])
        if k == 'neg':
            a(n[1])
            return O
        if k == 'str':
            for p in n[1]:
                if not isinstance(p, str):
                    a(p[1])
            if all(isinstance(p, str) for p in n[1]):
                return ('S', frozenset([''.join(n[1])]))  # a constant string: usable as a key
            return O
        if k == 'fmtfn':
            return O
        if k == 'var':
            nm = n[1]
            if nm in env:
                return env[nm]
            return O
        if k == 'pipe':
            return self.an(n[2], a(n[1]), env, funcs)
        if k == 'comma':
            ka, kb = a(n[1]), a(n[2])
            if all(isinstance(x, tuple) and x[0] == 'S' for x in (ka, kb)):
                return ('S', ka[1] | kb[1])  # ("a", "b") as $k: a generator of constant strings
            return merge([ka, kb])
        if k == 'alt':
            return merge([a(n[1]), a(n[2])])
        if k == 'bin':
            ka, kb = a(n[2]), a(n[3])
            if n[1] in ('+', '*') and (isr(ka) or isr(kb)):
                # an object merge keeps the root's keys and adds the other side's
                root, other, node = (ka, kb, n[3]) if isr(ka) else (kb, ka, n[2])
                add = obj_keys(node)
                return ('R+', added(root) | (add or frozenset()))
            return O
        if k == 'assign':
            op = n[1]
            lk = a(n[2]) if op != '=' else self.lhs_path(n[2], ctx, env, funcs)
            if op == '|=':
                self.an(n[3], O, env, funcs)
            else:
                a(n[3])
            if isr(ctx):
                lhs = n[2]
                top = lhs[2][1] if lhs[0] == 'idx' and lhs[1] == ('id',) and lhs[2][0] == 'lit' else None
                return ('R+', added(ctx) | ({top} if top else frozenset()))
            return O
        if k == 'idx':
            base = a(n[1])
            key = n[2]
            if key[0] == 'lit':
                return self.field(base, key[1])
            if key[0] == 'dyn':
                for x in key[1]:
                    a(x)
                kk = O
            else:
                kk = a(key[1])
            if isrx(base):
                if isinstance(kk, tuple) and kk[0] == 'S':
                    for name in sorted(kk[1]):
                        self.read(base, name)
                else:
                    self.r.dyn('.[<expression>] on the %s' % ('request extras' if base == E else 'root'))
            return O
        if k == 'iter':
            base = a(n[1])
            if isinstance(base, tuple) and base[0] == 'A':
                return ('S', base[1])
            if isrx(base):
                self.r.dyn('.[] over the %s' % ('request extras' if base == E else 'root'))
            return O
        if k == 'slice':
            a(n[1])
            for x in (n[2], n[3]):
                if x is not None:
                    a(x)
            return O
        if k == 'arr':
            lits = self.lit_array(n)
            if lits is not None:
                return ('A', frozenset(lits))
            if n[1] is not None:
                a(n[1])
            return O
        if k == 'obj':
            for key, val in n[1]:
                if key[0] == 'expr':
                    a(key[1])
                elif key[0] == 'dyn':
                    for x in key[1]:
                        a(x)
                if val is not None:
                    a(val)
            return O
        if k == 'if':
            outs = []
            for c, t in n[1]:
                a(c)
                outs.append(a(t))
            outs.append(a(n[2]) if n[2] is not None else ctx)
            return merge(outs)
        if k == 'try':
            kb = a(n[1])
            if n[2] is not None:
                self.an(n[2], O, env, funcs)
            return kb
        if k == 'label':
            return a(n[1])
        if k == 'bind':
            src = a(n[1])
            env2 = dict(env)
            self.bind(n[2][0], src, env2, ctx, funcs)
            for alt in n[2][1:]:
                self.bind(alt, O, env2, ctx, funcs)
            return self.an(n[3], ctx, env2, funcs)
        if k == 'reduce':
            src = a(n[1])
            env2 = dict(env)
            for p in n[2]:
                self.bind(p, src, env2, ctx, funcs)
            kinit = a(n[3])
            self.an(n[4], O, env2, funcs)
            return kinit if isr(kinit) else O
        if k == 'foreach':
            src = a(n[1])
            env2 = dict(env)
            for p in n[2]:
                self.bind(p, src, env2, ctx, funcs)
            a(n[3])
            self.an(n[4], O, env2, funcs)
            if n[5] is not None:
                self.an(n[5], O, env2, funcs)
            return O
        if k == 'def':
            name, params, body = n[1]
            funcs2 = dict(funcs)
            funcs2[(name, len(params))] = ('def', params, body, funcs2, env)
            return self.an(n[2], ctx, env, funcs2)
        if k == 'call':
            return self.call(n, ctx, env, funcs)
        raise JqError('unhandled node %r' % (k,))

    def lit_array(self, node):
        """['a', 'b'] as a set of strings when every element is a string literal, else None."""
        if node[0] == 'paren':
            return self.lit_array(node[1])
        if node[0] != 'arr' or node[1] is None:
            return None
        out, stack = [], [node[1]]
        while stack:
            x = stack.pop()
            if x[0] == 'comma':
                stack += [x[1], x[2]]
                continue
            s = self.lit_of(x)
            if s is None:
                return None
            out.append(s)
        return out

    def del_top_keys(self, node):
        """The keys `del(...)` removes when its argument is only literal top-level fields (`.a`, `.a, .b`), else None."""
        if node[0] == 'paren':
            return self.del_top_keys(node[1])
        if node[0] == 'comma':
            a, b = self.del_top_keys(node[1]), self.del_top_keys(node[2])
            return None if a is None or b is None else a | b
        if node[0] == 'idx' and node[1] == ('id',) and node[2][0] == 'lit':
            return frozenset({node[2][1]})
        return None

    def lhs_path(self, node, ctx, env, funcs):
        """The left side of `=`: a write target, so `.x = 1` reads nothing; its index sub-expressions do."""
        if node[0] == 'idx':
            self.lhs_path(node[1], ctx, env, funcs)
            if node[2][0] == 'expr':
                self.an(node[2][1], ctx, env, funcs)
            return O
        if node[0] in ('id', 'paren'):
            return ctx
        return self.an(node, ctx, env, funcs)

    def bind(self, pat, src, env, ctx, funcs):
        k = pat[0]
        if k == 'pvar':
            env[pat[1]] = src
        elif k == 'parr':
            for p in pat[1]:
                self.bind(p, O, env, ctx, funcs)
        elif k == 'pobj':
            for key, val, var in pat[1]:
                if key[0] == 'lit':
                    kind = self.field(src, key[1])
                else:
                    if key[0] == 'expr':
                        self.an(key[1], ctx, env, funcs)
                    if isrx(src):
                        self.r.dyn('destructuring with a computed key')
                    kind = O
                if var is not None:
                    env[var] = kind
                self.bind(val, kind if val[0] == 'pobj' or val[0] == 'parr' else kind, env, ctx, funcs)

    def call(self, n, ctx, env, funcs):
        name, args = n[1], n[2]
        key = (name, len(args))
        if key in funcs:
            kind, *rest = funcs[key]
            if kind == 'def':
                params, body, fdefs, denv = rest
                env2 = dict(denv)
                funcs2 = dict(fdefs)
                for p, arg in zip(params, args):
                    if p.startswith('$'):
                        env2[p[1:]] = self.an(arg, ctx, env, funcs)
                        funcs2[(p[1:], 0)] = ('closure', Closure(('lit_',), env, funcs))
                    else:
                        funcs2[(p, 0)] = ('closure', Closure(arg, env, funcs))
                funcs2[key] = funcs[key]
                guard = (id(body), ctx, tuple(sorted((k, v) for k, v in env2.items())))
                if guard in self.active:
                    return O  # a recursive call: its reads are those of the outer one
                self.active.add(guard)
                try:
                    return self.an(body, ctx, env2, funcs2)
                finally:
                    self.active.discard(guard)
            if kind == 'closure':
                c = rest[0]
                return self.an(c.node, ctx, c.env, c.funcs)
        # unknown / builtin
        a = lambda x, c=ctx: self.an(x, c, env, funcs)  # noqa: E731
        if name in ('select',) and len(args) == 1:
            a(args[0])
            return ctx
        if name in ('empty', 'error', 'not', 'null', 'true', 'false') or name in ('input', 'inputs', 'now', 'env'):
            for x in args:
                a(x)
            return O
        if name == 'first' and len(args) == 1 or name in ('last', 'isempty') and len(args) == 1:
            return a(args[0])
        if name in ('limit', 'nth', 'range', 'splits') and args:
            for x in args:
                a(x)
            return O
        if name == 'getpath' and len(args) == 1:
            lit = None
            if args[0][0] == 'arr' and args[0][1] is not None:
                first = args[0][1]
                while first[0] == 'comma':
                    first = first[1]
                lit = self.lit_of(first)
            if isrx(ctx):
                if lit is not None:
                    self.read(ctx, lit)
                else:
                    self.r.dyn('getpath(<expression>) on the %s' % ('request extras' if ctx == E else 'root'))
            a(args[0])
            return O
        if name == 'has' and len(args) == 1:
            lit = self.lit_of(args[0])
            if isrx(ctx):
                if lit is not None:
                    self.read(ctx, lit)
                else:
                    self.r.dyn('has(<expression>) on the %s' % ('request extras' if ctx == E else 'root'))
            a(args[0])
            return O
        if name in ('any', 'all') and len(args) == 2:
            a(args[0])
            self.an(args[1], O, env, funcs)
            return O
        if name in ('sub', 'gsub') and len(args) >= 2:
            a(args[0])
            self.an(args[1], O, env, funcs)
            for x in args[2:]:
                a(x)
            return O
        if name in ('until', 'while', 'repeat', 'recurse') and args:
            for x in args:
                self.an(x, O, env, funcs)
            return O
        if name == 'path' and len(args) == 1:
            self.lhs_path(args[0], ctx, env, funcs)
            return O
        if name == 'del' and len(args) == 1:
            # `del(.a, .b)` on the root: the keys are removed from what follows, so a later `.a` reads a key that
            # is absent, never a request extra (the same effect, for the reader, as a key the program adds)
            top = self.del_top_keys(args[0])
            if top is not None and isr(ctx):
                return ('R+', added(ctx) | top)
            self.lhs_path(args[0], ctx, env, funcs)
            return O
        if name == 'debug' or name == 'stderr' or name == 'tojson' or name == 'tostring':
            for x in args:
                a(x)
            return O if name not in ('debug',) else ctx
        if name in ELEM_CLOSURE:
            if isrx(ctx) and name in ('map', 'map_values', 'with_entries', 'walk', 'any', 'all', 'sort_by',
                                           'group_by', 'unique_by', 'min_by', 'max_by', 'paths'):
                self.r.dyn('%s(...) over the %s' % (name, 'request extras' if ctx == E else 'root'))
            elem = ('S', ctx[1]) if isinstance(ctx, tuple) and ctx[0] == 'A' else O
            for x in args:
                self.an(x, elem, env, funcs)
            return O
        # value-argument builtins evaluate their arguments against the same input
        for x in args:
            a(x)
        if name in ('keys', 'keys_unsorted', 'to_entries', 'values', 'tojson', 'add', 'length', 'flatten',
                    'tostream', 'leaf_paths', 'paths') and isrx(ctx) and not args:
            if name not in ('length', 'values', 'tojson', 'add'):
                self.r.dyn('%s on the %s' % (name, 'request extras' if ctx == E else 'root'))
        if name in ('with_entries',) and isrx(ctx):
            self.r.dyn('with_entries on the %s' % ('request extras' if ctx == E else 'root'))
        if name in ('first', 'last', 'min', 'max', 'sort', 'unique', 'reverse', 'tojson', 'ascii_downcase',
                    'ascii_upcase', 'length', 'type', 'not', 'tonumber', 'tostring', 'trim', 'ltrim', 'rtrim',
                    'floor', 'ceil', 'round', 'abs', 'fromjson', 'explode', 'implode', 'values', 'add'):
            return O
        return O


def reads_of(src, root_kind, extra_fns=None):
    """Parse jq program `src`, return Reads for an input of kind root_kind."""
    ast = parse(src)
    r = Reads()
    Analyzer(r).an(ast, root_kind, {}, {})
    return r


def result_keys(src):
    """The literal top-level keys of the object a jq program outputs, or None when it cannot tell.

    Follows `def …; body`, `a | b` (b sees a's keys as its input `.`), `. as $x | body`, if/elif/else (union),
    `{...}`, `a + b` (object addition) and `.k = v` / `.k |= v` (adds k); an object construction with a
    computed key, or any call, makes the answer None."""
    ast = parse(src)

    env = {}

    def go(n, inp):
        k = n[0]
        if k == 'id':
            return inp
        if k == 'var':
            return env.get(n[1])
        if k == 'def':
            return go(n[2], inp)
        if k == 'pipe':
            return go(n[2], go(n[1], inp))
        if k == 'bind':
            if len(n[2]) == 1 and n[2][0][0] == 'pvar':
                env[n[2][0][1]] = go(n[1], inp)
            return go(n[3], inp)
        if k in ('paren', 'label'):
            return go(n[1], inp)
        if k == 'if':
            out = set()
            parts = [t for _, t in n[1]] + ([n[2]] if n[2] is not None else [])
            for p in parts:
                s = go(p, inp)
                if s is None:
                    return None
                out |= s
            return out
        if k == 'alt':
            a, b = go(n[1], inp), go(n[2], inp)
            return None if a is None or b is None else a | b
        if k == 'obj':
            out = set()
            for key, _ in n[1]:
                if key[0] != 'lit':
                    return None
                out.add(key[1])
            return out
        if k == 'bin':  # object + object
            a, b = go(n[2], inp), go(n[3], inp)
            return None if a is None or b is None else a | b
        if k == 'assign':
            lhs = n[2]
            base = go(('id',), inp)
            if base is None or lhs[0] != 'idx' or lhs[1] != ('id',) or lhs[2][0] != 'lit':
                return None
            return base | {lhs[2][1]}
        return None
    return go(ast, None)
