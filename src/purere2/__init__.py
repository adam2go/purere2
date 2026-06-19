"""purere2: RE2 in pure Python - linear-time, ReDoS-safe regular expressions.

A pattern compiles to an NFA run by a Pike VM, so matching is always linear in
the input and no pattern can cause catastrophic backtracking. Like RE2 (and
unlike Python's `re`), backreferences and lookaround are intentionally absent -
that absence is exactly what makes the linear-time guarantee possible.

    import purere2
    purere2.search(r"(\\w+)@(\\w+)", "x@y").groups()      # ('x', 'y')
    pat = purere2.compile(r"\\d{4}-\\d\\d-\\d\\d")
    pat.findall("2026-06-19 and 2027-01-01")

The API mirrors the common subset of the stdlib `re` module, so it is close to
a drop-in replacement for running untrusted or LLM-generated patterns safely.
"""
from __future__ import annotations

from .compiler import compile_ast
from .parser import Anchor, Concat, RegexError, parse
from .pikevm import Program

__version__ = "0.1.1"
__all__ = ["compile", "search", "match", "fullmatch", "finditer", "findall",
           "sub", "subn", "split", "escape", "Pattern", "Match", "RegexError",
           "error", "I", "IGNORECASE", "M", "MULTILINE", "S", "DOTALL"]

# flag constants (compatible values with re)
I = IGNORECASE = 2
M = MULTILINE = 8
S = DOTALL = 16

error = RegexError


def _nslots(ngroups):
    return 2 * (ngroups + 1)


class Match:
    __slots__ = ("_slots", "string", "_names", "re", "pos", "endpos")

    def __init__(self, slots, string, names, pattern):
        self._slots = slots
        self.string = string
        self._names = names
        self.re = pattern

    def _idx(self, group):
        if isinstance(group, str):
            if group not in self._names:
                raise IndexError("no such group %r" % group)
            return self._names[group]
        return group

    def group(self, *groups):
        if not groups:
            groups = (0,)
        res = tuple(self._one(g) for g in groups)
        return res[0] if len(res) == 1 else res

    def _one(self, group):
        g = self._idx(group)
        a = self._slots[2 * g]
        b = self._slots[2 * g + 1]
        if a is None or b is None:
            return None
        return self.string[a:b]

    def groups(self, default=None):
        out = []
        for g in range(1, len(self._slots) // 2):
            v = self._one(g)
            out.append(default if v is None else v)
        return tuple(out)

    def groupdict(self, default=None):
        return {name: (self._one(i) if self._one(i) is not None else default)
                for name, i in self._names.items()}

    def start(self, group=0):
        s = self._slots[2 * self._idx(group)]
        return -1 if s is None else s

    def end(self, group=0):
        e = self._slots[2 * self._idx(group) + 1]
        return -1 if e is None else e

    def span(self, group=0):
        return (self.start(group), self.end(group))

    def __getitem__(self, group):
        return self._one(group)

    def __repr__(self):
        return "<purere2.Match span=%r match=%r>" % (self.span(), self.group(0))


class Pattern:
    __slots__ = ("pattern", "flags", "groups", "groupindex", "_prog", "_full",
                 "_ast")

    def __init__(self, pattern, flags=0):
        self.pattern = pattern
        self.flags = flags
        ast, ngroups, names = parse(pattern,
                                    flags_i=bool(flags & I),
                                    flags_m=bool(flags & M),
                                    flags_s=bool(flags & S))
        self._ast = ast
        self.groups = ngroups
        self.groupindex = dict(names)
        self._prog = Program(compile_ast(ast, ngroups), _nslots(ngroups))
        self._full = None

    def _fullprog(self):
        if self._full is None:
            ast = Concat([self._ast, Anchor("\\z")])
            self._full = Program(compile_ast(ast, self.groups),
                                 _nslots(self.groups))
        return self._full

    def search(self, string, pos=0, endpos=None):
        return self._run(self._prog, string, pos, endpos, anchored=False)

    def match(self, string, pos=0, endpos=None):
        return self._run(self._prog, string, pos, endpos, anchored=True)

    def fullmatch(self, string, pos=0, endpos=None):
        return self._run(self._fullprog(), string, pos, endpos, anchored=True)

    def _run(self, prog, string, pos, endpos, anchored):
        slots = prog.search(string, pos,
                            anchored=anchored) if endpos is None else \
            prog.search(string[:endpos], pos, anchored=anchored)
        if slots is None:
            return None
        return Match(slots, string, self.groupindex, self)

    def finditer(self, string, pos=0, endpos=None):
        s = string if endpos is None else string[:endpos]
        n = len(s)
        while pos <= n:
            slots = self._prog.search(s, pos, anchored=False)
            if slots is None:
                return
            yield Match(slots, string, self.groupindex, self)
            a, b = slots[0], slots[1]
            pos = b + 1 if b == a else b   # avoid stalling on empty matches

    def findall(self, string, pos=0, endpos=None):
        out = []
        for m in self.finditer(string, pos, endpos):
            if self.groups == 0:
                out.append(m.group(0))
            elif self.groups == 1:
                out.append(m.group(1) or "")
            else:
                out.append(tuple(g or "" for g in m.groups()))
        return out

    def sub(self, repl, string, count=0):
        return self.subn(repl, string, count)[0]

    def subn(self, repl, string, count=0):
        out = []
        last = 0
        n = 0
        for m in self.finditer(string):
            if count and n >= count:
                break
            out.append(string[last:m.start()])
            out.append(repl(m) if callable(repl) else _expand(repl, m))
            last = m.end()
            n += 1
        out.append(string[last:])
        return "".join(out), n

    def split(self, string, maxsplit=0):
        out = []
        last = 0
        n = 0
        for m in self.finditer(string):
            if maxsplit and n >= maxsplit:
                break
            if m.end() == m.start():
                continue           # don't split on empty matches (re semantics)
            out.append(string[last:m.start()])
            out.extend(m.groups())
            last = m.end()
            n += 1
        out.append(string[last:])
        return out

    def __repr__(self):
        return "purere2.compile(%r)" % self.pattern


def _expand(template, m):
    """Expand a replacement template: \\1 \\g<1> \\g<name> and escapes."""
    out = []
    i = 0
    n = len(template)
    while i < n:
        c = template[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        i += 1
        if i >= n:
            out.append("\\")
            break
        c = template[i]
        if c == "g":
            j = template.index(">", i) if ">" in template[i:] else -1
            assert template[i + 1] == "<" and j != -1, "bad group reference"
            ref = template[i + 2:j]
            i = j + 1
            out.append(m.group(int(ref) if ref.isdigit() else ref) or "")
        elif c.isdigit():
            j = i
            while j < n and template[j].isdigit():
                j += 1
            out.append(m.group(int(template[i:j])) or "")
            i = j
        else:
            out.append({"n": "\n", "t": "\t", "r": "\r", "\\": "\\"}.get(c, c))
            i += 1
    return "".join(out)


_cache = {}


def compile(pattern, flags=0):
    key = (pattern, flags)
    p = _cache.get(key)
    if p is None:
        p = Pattern(pattern, flags)
        if len(_cache) < 512:
            _cache[key] = p
    return p


def search(pattern, string, flags=0):
    return compile(pattern, flags).search(string)


def match(pattern, string, flags=0):
    return compile(pattern, flags).match(string)


def fullmatch(pattern, string, flags=0):
    return compile(pattern, flags).fullmatch(string)


def finditer(pattern, string, flags=0):
    return compile(pattern, flags).finditer(string)


def findall(pattern, string, flags=0):
    return compile(pattern, flags).findall(string)


def sub(pattern, repl, string, count=0, flags=0):
    return compile(pattern, flags).sub(repl, string, count)


def subn(pattern, repl, string, count=0, flags=0):
    return compile(pattern, flags).subn(repl, string, count)


def split(pattern, string, maxsplit=0, flags=0):
    return compile(pattern, flags).split(string, maxsplit)


_SPECIAL = set("\\^$.|?*+()[]{}")


def escape(s):
    return "".join("\\" + c if c in _SPECIAL or c.isspace() else c for c in s)
