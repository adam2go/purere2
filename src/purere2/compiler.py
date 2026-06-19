"""Compile an AST into a flat NFA program for the Pike VM.

Instructions are tuples whose first element is an integer opcode (see _ops):
    (CHAR, cp)                consume one codepoint == cp
    (SET, ranges, fset)       consume a codepoint in ranges (fset: O(1) fast
                              path for small classes, else None)
    (ANY, dotall)             consume any codepoint (excl. \\n unless dotall)
    (SPLIT, x, y)             epsilon-fork; x has priority (greedy preference)
    (JMP, x)                  epsilon jump
    (SAVE, slot)              record current input position into a capture slot
    (ASSERT, kind, ml)        zero-width assertion
    (MATCH,)                  accept

Greedy vs non-greedy is encoded purely by the order of split targets, so the
VM stays a plain priority-ordered Thompson simulation - linear in input.
"""
from __future__ import annotations

from . import parser as P
from ._ops import ANY, ASSERT, CHAR, JMP, MATCH, SAVE, SET, SPLIT

__all__ = ["compile_ast"]

_FSET_LIMIT = 512   # build an O(1) codepoint set for classes up to this size


def _fset(ranges):
    total = 0
    for lo, hi in ranges:
        total += hi - lo + 1
        if total > _FSET_LIMIT:
            return None
    out = set()
    for lo, hi in ranges:
        out.update(range(lo, hi + 1))
    return frozenset(out)


class _Compiler:
    def __init__(self):
        self.prog = []

    def emit(self, instr):
        self.prog.append(instr)
        return len(self.prog) - 1

    def patch(self, pc, instr):
        self.prog[pc] = instr

    def compile(self, node, ngroups):
        self.emit((SAVE, 0))
        self._c(node)
        self.emit((SAVE, 1))
        self.emit((MATCH,))
        return self.prog

    def _c(self, node):
        t = type(node)
        if t is P.Empty:
            return
        if t is P.Lit:
            if len(node.cps) == 1:
                self.emit((CHAR, node.cps[0]))
            else:
                rs = tuple((c, c) for c in node.cps)
                self.emit((SET, rs, _fset(rs)))
        elif t is P.Dot:
            self.emit((ANY, node.dotall))
        elif t is P.Class:
            self.emit((SET, node.ranges, _fset(node.ranges)))
        elif t is P.Anchor:
            self.emit((ASSERT, node.kind, node.multiline))
        elif t is P.Concat:
            for it in node.items:
                self._c(it)
        elif t is P.Group:
            if node.index is not None:
                self.emit((SAVE, 2 * node.index))
                self._c(node.sub)
                self.emit((SAVE, 2 * node.index + 1))
            else:
                self._c(node.sub)
        elif t is P.Alt:
            self._alt(node.opts)
        elif t is P.Star:
            self._star(node.sub, node.greedy)
        elif t is P.Plus:
            self._plus(node.sub, node.greedy)
        elif t is P.Quest:
            self._quest(node.sub, node.greedy)
        elif t is P.Repeat:
            self._repeat(node)
        else:
            raise AssertionError("unknown node %r" % t)

    def _alt(self, opts):
        jmps = []
        for k, opt in enumerate(opts):
            if k != len(opts) - 1:
                sp = self.emit((SPLIT, None, None))
                a = len(self.prog)
                self._c(opt)
                jmps.append(self.emit((JMP, None)))
                self.patch(sp, (SPLIT, a, len(self.prog)))
            else:
                self._c(opt)
        end = len(self.prog)
        for j in jmps:
            self.patch(j, (JMP, end))

    def _star(self, sub, greedy):
        # e* compiled as (e+)? so a nullable body still runs its captures once
        # before the optional exit - matching RE2's submatch semantics.
        sp = self.emit((SPLIT, None, None))
        plus = len(self.prog)
        self._plus(sub, greedy)
        exit_ = len(self.prog)
        self.patch(sp, (SPLIT, plus, exit_) if greedy else (SPLIT, exit_, plus))

    def _plus(self, sub, greedy):
        body = len(self.prog)
        self._c(sub)
        sp = self.emit((SPLIT, None, None))
        exit_ = len(self.prog)
        self.patch(sp, (SPLIT, body, exit_) if greedy else (SPLIT, exit_, body))

    def _quest(self, sub, greedy):
        sp = self.emit((SPLIT, None, None))
        body = len(self.prog)
        self._c(sub)
        exit_ = len(self.prog)
        self.patch(sp, (SPLIT, body, exit_) if greedy else (SPLIT, exit_, body))

    def _repeat(self, node):
        lo, hi = node.lo, node.hi
        for _ in range(lo):
            self._c(node.sub)
        if hi is None:
            self._star(node.sub, node.greedy)
        else:
            self._nested_opt(node.sub, hi - lo, node.greedy)

    def _nested_opt(self, sub, k, greedy):
        if k <= 0:
            return
        sp = self.emit((SPLIT, None, None))
        body = len(self.prog)
        self._c(sub)
        self._nested_opt(sub, k - 1, greedy)
        exit_ = len(self.prog)
        self.patch(sp, (SPLIT, body, exit_) if greedy else (SPLIT, exit_, body))


def compile_ast(node, ngroups):
    return _Compiler().compile(node, ngroups)
