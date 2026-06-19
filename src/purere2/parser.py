"""Parse RE2 syntax into an AST.

RE2 deliberately omits backreferences and lookaround - the features that make
backtracking engines superexponential - so every pattern compiles to an NFA
that runs in linear time. This parser accepts the common RE2 subset; flags
(i, m, s) are resolved into the nodes as they are parsed so the compiler and
VM never need to know about them.

Character-class set semantics follow RE2: \\d = [0-9], \\w = [0-9A-Za-z_],
\\s = [\\t\\n\\f\\r ] (ASCII), unlike Python's Unicode-by-default re.
"""
from __future__ import annotations

MAXCP = 0x10FFFF

__all__ = ["parse", "RegexError",
           "Lit", "Dot", "Class", "Concat", "Alt", "Star", "Plus", "Quest",
           "Repeat", "Group", "Anchor", "Empty"]


class RegexError(ValueError):
    """Raised for a malformed or unsupported pattern."""


# --- AST nodes (lightweight) ------------------------------------------------

class _Node:
    __slots__ = ()


class Empty(_Node):
    __slots__ = ()


class Lit(_Node):
    __slots__ = ("cps",)            # tuple of codepoints (>1 only when folding)

    def __init__(self, cps):
        self.cps = cps


class Dot(_Node):
    __slots__ = ("dotall",)

    def __init__(self, dotall):
        self.dotall = dotall


class Class(_Node):
    """A set of inclusive codepoint ranges (already negation/fold-resolved)."""
    __slots__ = ("ranges",)

    def __init__(self, ranges):
        self.ranges = normalize_ranges(ranges)


class Concat(_Node):
    __slots__ = ("items",)

    def __init__(self, items):
        self.items = items


class Alt(_Node):
    __slots__ = ("opts",)

    def __init__(self, opts):
        self.opts = opts


class Star(_Node):
    __slots__ = ("sub", "greedy")

    def __init__(self, sub, greedy):
        self.sub = sub
        self.greedy = greedy


class Plus(_Node):
    __slots__ = ("sub", "greedy")

    def __init__(self, sub, greedy):
        self.sub = sub
        self.greedy = greedy


class Quest(_Node):
    __slots__ = ("sub", "greedy")

    def __init__(self, sub, greedy):
        self.sub = sub
        self.greedy = greedy


class Repeat(_Node):
    __slots__ = ("sub", "lo", "hi", "greedy")   # hi=None means unbounded

    def __init__(self, sub, lo, hi, greedy):
        self.sub = sub
        self.lo = lo
        self.hi = hi
        self.greedy = greedy


class Group(_Node):
    __slots__ = ("sub", "index", "name")        # index=None -> non-capturing

    def __init__(self, sub, index, name):
        self.sub = sub
        self.index = index
        self.name = name


class Anchor(_Node):
    __slots__ = ("kind", "multiline")           # kind: ^ $ \b \B \A \z \Z

    def __init__(self, kind, multiline=False):
        self.kind = kind
        self.multiline = multiline


# --- range helpers ----------------------------------------------------------

def normalize_ranges(ranges):
    """Merge a list of (lo, hi) inclusive ranges into a sorted disjoint tuple."""
    rs = sorted(ranges)
    out = []
    for lo, hi in rs:
        if out and lo <= out[-1][1] + 1:
            if hi > out[-1][1]:
                out[-1] = (out[-1][0], hi)
        else:
            out.append((lo, hi))
    return tuple(out)


def negate_ranges(ranges):
    """Complement a normalized range set over [0, MAXCP]."""
    out = []
    nxt = 0
    for lo, hi in ranges:
        if lo > nxt:
            out.append((nxt, lo - 1))
        nxt = max(nxt, hi + 1)
    if nxt <= MAXCP:
        out.append((nxt, MAXCP))
    return tuple(out)


def _fold_ranges(ranges):
    """Add simple case-fold variants (ASCII + per-char .lower()/.upper())."""
    extra = []
    for lo, hi in ranges:
        if hi - lo > 2000:           # don't iterate giant ranges; fold edges
            span = list(range(lo, min(lo + 256, hi + 1)))
            span += list(range(max(lo, hi - 256), hi + 1))
        else:
            span = range(lo, hi + 1)
        for cp in span:
            ch = chr(cp)
            for alt in (ch.lower(), ch.upper()):
                if len(alt) == 1 and ord(alt) != cp:
                    extra.append((ord(alt), ord(alt)))
    return normalize_ranges(list(ranges) + extra)


# RE2 perl classes (ASCII)
_D = [(0x30, 0x39)]
_W = [(0x30, 0x39), (0x41, 0x5A), (0x5F, 0x5F), (0x61, 0x7A)]
_S = [(0x09, 0x0A), (0x0C, 0x0D), (0x20, 0x20)]   # \t \n \f \r space
_PERL = {"d": _D, "D": negate_ranges(normalize_ranges(_D)),
         "w": _W, "W": negate_ranges(normalize_ranges(_W)),
         "s": _S, "S": negate_ranges(normalize_ranges(_S))}

_POSIX = {
    "alpha": [(0x41, 0x5A), (0x61, 0x7A)],
    "digit": [(0x30, 0x39)],
    "alnum": [(0x30, 0x39), (0x41, 0x5A), (0x61, 0x7A)],
    "upper": [(0x41, 0x5A)], "lower": [(0x61, 0x7A)],
    "space": [(0x09, 0x0D), (0x20, 0x20)],
    "blank": [(0x09, 0x09), (0x20, 0x20)],
    "punct": [(0x21, 0x2F), (0x3A, 0x40), (0x5B, 0x60), (0x7B, 0x7E)],
    "xdigit": [(0x30, 0x39), (0x41, 0x46), (0x61, 0x66)],
    "cntrl": [(0x00, 0x1F), (0x7F, 0x7F)],
    "print": [(0x20, 0x7E)], "graph": [(0x21, 0x7E)],
    "word": _W,
}

_SIMPLE_ESC = {"n": 0x0A, "t": 0x09, "r": 0x0D, "f": 0x0C, "v": 0x0B,
               "a": 0x07, "0": 0x00}


class Parser:
    def __init__(self, pattern, flags_i=False, flags_m=False, flags_s=False):
        self.s = pattern
        self.i = 0
        self.n = len(pattern)
        self.ncap = 0
        self.names = {}
        self.fi = flags_i
        self.fm = flags_m
        self.fs = flags_s

    def error(self, msg):
        raise RegexError("%s at position %d in %r" % (msg, self.i, self.s))

    def peek(self):
        return self.s[self.i] if self.i < self.n else ""

    def parse(self):
        node = self.parse_alt()
        if self.i != self.n:
            self.error("unexpected %r" % self.peek())
        return node, self.ncap, self.names

    # alternation: concat ('|' concat)*
    def parse_alt(self):
        opts = [self.parse_concat()]
        while self.peek() == "|":
            self.i += 1
            opts.append(self.parse_concat())
        return opts[0] if len(opts) == 1 else Alt(opts)

    def parse_concat(self):
        items = []
        while self.i < self.n and self.peek() not in "|)":
            items.append(self.parse_repeat())
        if not items:
            return Empty()
        return items[0] if len(items) == 1 else Concat(items)

    def parse_repeat(self):
        atom = self.parse_atom()
        while True:
            c = self.peek()
            if c == "*":
                self.i += 1
                atom = Star(atom, self._greedy())
            elif c == "+":
                self.i += 1
                atom = Plus(atom, self._greedy())
            elif c == "?":
                self.i += 1
                atom = Quest(atom, self._greedy())
            elif c == "{":
                rep = self._try_counted(atom)
                if rep is None:
                    break          # literal '{'
                atom = rep
            else:
                break
        return atom

    def _greedy(self):
        if self.peek() == "?":
            self.i += 1
            return False
        return True

    def _try_counted(self, atom):
        save = self.i
        self.i += 1               # consume '{'
        lo = self._read_int()
        hi = lo
        if self.peek() == ",":
            self.i += 1
            hi = self._read_int()      # None => unbounded
        if self.peek() != "}" or lo is None:
            self.i = save
            return None
        self.i += 1               # consume '}'
        if hi is not None and hi < lo:
            self.error("invalid counted repetition {%d,%d}" % (lo, hi))
        return Repeat(atom, lo, hi, self._greedy())

    def _read_int(self):
        j = self.i
        while self.i < self.n and self.s[self.i].isdigit():
            self.i += 1
        return int(self.s[j:self.i]) if self.i > j else None

    def parse_atom(self):
        c = self.peek()
        if c == "(":
            return self.parse_group()
        if c == "[":
            return self.parse_class()
        if c == ".":
            self.i += 1
            return Dot(self.fs)
        if c == "^":
            self.i += 1
            return Anchor("^", self.fm)
        if c == "$":
            self.i += 1
            return Anchor("$", self.fm)
        if c == "\\":
            return self.parse_escape()
        if c in "*+?":
            self.error("nothing to repeat")
        if c == "{":
            # a '{' that is not a valid counted repetition is a literal
            self.i += 1
            return self._lit(0x7B)
        self.i += 1
        return self._lit(ord(c))

    def _lit(self, cp):
        if self.fi:
            ch = chr(cp)
            cps = {cp}
            for alt in (ch.lower(), ch.upper()):
                if len(alt) == 1:
                    cps.add(ord(alt))
            if len(cps) > 1:
                return Class([(c, c) for c in cps])
        return Lit((cp,))

    def parse_group(self):
        self.i += 1               # consume '('
        if self.peek() == "?":
            self.i += 1
            c = self.peek()
            if c == ":":
                self.i += 1
                sub = self.parse_alt()
                self._expect(")")
                return Group(sub, None, None)
            if c == "P" and self.s[self.i:self.i + 2] == "P<":
                self.i += 2
                return self._named_group()
            if c == "<" and self.s[self.i:self.i + 2] not in ("<=", "<!"):
                self.i += 1
                return self._named_group()
            # inline / scoped flags: (?ims) or (?ims:...) or (?-i:...)
            return self._flags_group()
        idx = self.ncap + 1
        self.ncap = idx
        sub = self.parse_alt()
        self._expect(")")
        return Group(sub, idx, None)

    def _named_group(self):
        j = self.i
        while self.i < self.n and self.s[self.i] != ">":
            self.i += 1
        if self.i >= self.n:
            self.error("unterminated group name")
        name = self.s[j:self.i]
        self.i += 1               # consume '>'
        idx = self.ncap + 1
        self.ncap = idx
        self.names[name] = idx
        sub = self.parse_alt()
        self._expect(")")
        return Group(sub, idx, name)

    def _flags_group(self):
        saved = (self.fi, self.fm, self.fs)
        neg = False
        while self.i < self.n and self.peek() in "imsU-":
            c = self.s[self.i]
            self.i += 1
            if c == "-":
                neg = True
            elif c == "i":
                self.fi = not neg
            elif c == "m":
                self.fm = not neg
            elif c == "s":
                self.fs = not neg
            # 'U' (ungreedy swap) accepted but not applied in v0.1
        c = self.peek()
        if c == ")":              # (?ims) - flags apply to the rest of group
            self.i += 1
            return Empty()        # remaining concat picks up new flags
        if c == ":":              # (?ims:...) - scoped
            self.i += 1
            sub = self.parse_alt()
            self._expect(")")
            self.fi, self.fm, self.fs = saved
            return Group(sub, None, None)
        self.error("bad inline flags")

    def _expect(self, ch):
        if self.peek() != ch:
            self.error("expected %r" % ch)
        self.i += 1

    def parse_escape(self):
        self.i += 1               # consume '\'
        if self.i >= self.n:
            self.error("trailing backslash")
        c = self.s[self.i]
        self.i += 1
        if c in "dDwWsS":
            return Class(_resolve(_PERL[c]))
        if c in "bB":
            return Anchor("\\" + c)
        if c == "A":
            return Anchor("\\A")
        if c == "z":
            return Anchor("\\z")
        if c == "Z":
            return Anchor("\\Z")
        if c in _SIMPLE_ESC:
            return self._lit(_SIMPLE_ESC[c])
        if c == "x":
            return self._lit(self._read_hex())
        if c.isdigit():
            self.error("backreferences are not supported (RE2 is backref-free)")
        # any other escaped char is a literal
        return self._lit(ord(c))

    def _read_hex(self):
        if self.peek() == "{":
            self.i += 1
            j = self.i
            while self.i < self.n and self.s[self.i] != "}":
                self.i += 1
            val = self.s[j:self.i]
            self._expect("}")
            return int(val, 16)
        h = self.s[self.i:self.i + 2]
        if len(h) < 2 or not all(ch in "0123456789abcdefABCDEF" for ch in h):
            self.error("bad \\x escape")
        self.i += 2
        return int(h, 16)

    def parse_class(self):
        self.i += 1               # consume '['
        negated = False
        if self.peek() == "^":
            negated = True
            self.i += 1
        ranges = []
        first = True
        while True:
            if self.i >= self.n:
                self.error("unterminated character class")
            c = self.peek()
            if c == "]" and not first:
                self.i += 1
                break
            first = False
            # POSIX class [[:alpha:]]
            if c == "[" and self.s[self.i:self.i + 2] == "[:":
                ranges += self._posix_class()
                continue
            kind, lo = self._class_atom()
            if kind == "ranges":      # a perl class (\d, \w, ...): add its set
                ranges += lo
                continue
            if self.peek() == "-" and self.s[self.i:self.i + 2] != "-]" \
                    and self.i + 1 < self.n and self.s[self.i + 1] != "]":
                self.i += 1
                hkind, hi = self._class_atom()
                if hkind != "cp":
                    self.error("bad range in class")
                if hi < lo:
                    self.error("range out of order in class")
                ranges.append((lo, hi))
            else:
                ranges.append((lo, lo))
        ranges = normalize_ranges(ranges)
        if self.fi:
            ranges = _fold_ranges(ranges)
        if negated:
            ranges = negate_ranges(ranges)
        if not ranges:
            self.error("empty character class")
        return Class(ranges)

    def _posix_class(self):
        self.i += 2               # consume '[:'
        neg = False
        if self.peek() == "^":
            neg = True
            self.i += 1
        j = self.i
        while self.i < self.n and self.s[self.i] != ":":
            self.i += 1
        name = self.s[j:self.i]
        if self.s[self.i:self.i + 2] != ":]":
            self.error("bad POSIX class")
        self.i += 2
        if name not in _POSIX:
            self.error("unknown POSIX class [:%s:]" % name)
        rs = normalize_ranges(_POSIX[name])
        return list(negate_ranges(rs) if neg else rs)

    def _class_atom(self):
        """Return ('cp', codepoint) or ('ranges', [(lo,hi),...]) for \\d etc."""
        c = self.peek()
        if c == "\\":
            self.i += 1
            if self.i >= self.n:
                self.error("trailing backslash in class")
            e = self.s[self.i]
            self.i += 1
            if e in "dDwWsS":
                return "ranges", list(_resolve(_PERL[e]))
            if e in _SIMPLE_ESC:
                return "cp", _SIMPLE_ESC[e]
            if e == "x":
                return "cp", self._read_hex()
            if e == "b":
                return "cp", 0x08      # \b is backspace inside a class
            return "cp", ord(e)
        self.i += 1
        return "cp", ord(c)


def _resolve(r):
    return r if isinstance(r, tuple) else normalize_ranges(r)


def parse(pattern, flags_i=False, flags_m=False, flags_s=False):
    """Parse `pattern`; returns (ast, n_groups, name->index dict)."""
    return Parser(pattern, flags_i, flags_m, flags_s).parse()
