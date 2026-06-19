"""Compile an AST into a flat NFA program for the Pike VM.

Instructions (tuples, pc-indexed list):
    ("char", cp)              consume one codepoint == cp
    ("set", ranges)           consume one codepoint within ranges
    ("any", dotall)           consume any codepoint (excl. \\n unless dotall)
    ("split", x, y)           epsilon-fork; x has priority (greedy preference)
    ("jmp", x)                epsilon jump
    ("save", slot)            record current input position into capture slot
    ("assert", kind, ml)      zero-width assertion (^ $ \\b \\B \\A \\z \\Z)
    ("match",)                accept

Greedy vs non-greedy is encoded purely by the order of split targets, so the
VM stays a plain priority-ordered Thompson simulation - linear in input.
"""
from __future__ import annotations

from . import parser as P

__all__ = ["compile_ast"]


class _Compiler:
    def __init__(self):
        self.prog = []

    def emit(self, instr):
        self.prog.append(instr)
        return len(self.prog) - 1

    def patch(self, pc, instr):
        self.prog[pc] = instr

    def compile(self, node, ngroups):
        self.emit(("save", 0))
        self._c(node)
        self.emit(("save", 1))
        self.emit(("match",))
        return self.prog

    # emit code for `node`; falls through to the next instruction on success
    def _c(self, node):
        t = type(node)
        if t is P.Empty:
            return
        if t is P.Lit:
            if len(node.cps) == 1:
                self.emit(("char", node.cps[0]))
            else:
                self.emit(("set", tuple((c, c) for c in node.cps)))
        elif t is P.Dot:
            self.emit(("any", node.dotall))
        elif t is P.Class:
            self.emit(("set", node.ranges))
        elif t is P.Anchor:
            self.emit(("assert", node.kind, node.multiline))
        elif t is P.Concat:
            for it in node.items:
                self._c(it)
        elif t is P.Group:
            if node.index is not None:
                self.emit(("save", 2 * node.index))
                self._c(node.sub)
                self.emit(("save", 2 * node.index + 1))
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
        # opt0 | (opt1 | (opt2 | ...)) with priority left-to-right
        jmps = []
        for k, opt in enumerate(opts):
            last = k == len(opts) - 1
            if not last:
                sp = self.emit(("split", None, None))
                a = len(self.prog)
                self._c(opt)
                jmps.append(self.emit(("jmp", None)))
                b = len(self.prog)
                self.patch(sp, ("split", a, b))
            else:
                self._c(opt)
        end = len(self.prog)
        for j in jmps:
            self.patch(j, ("jmp", end))

    def _star(self, sub, greedy):
        # Compile e* as (e+)? rather than a bare loop. With a plain loop the
        # exit branch is taken before the body's `save` instructions run, so a
        # nullable body (e.g. a capturing group that can match empty) would
        # never record its empty capture. Routing through e+ runs the body's
        # captures once before the optional exit - matching RE2's submatches.
        sp = self.emit(("split", None, None))
        plus = len(self.prog)
        self._plus(sub, greedy)
        exit_ = len(self.prog)
        self.patch(sp, ("split", plus, exit_) if greedy
                   else ("split", exit_, plus))

    def _plus(self, sub, greedy):
        body = len(self.prog)
        self._c(sub)
        sp = self.emit(("split", None, None))
        exit_ = len(self.prog)
        self.patch(sp, ("split", body, exit_) if greedy else ("split", exit_, body))

    def _quest(self, sub, greedy):
        sp = self.emit(("split", None, None))
        body = len(self.prog)
        self._c(sub)
        exit_ = len(self.prog)
        self.patch(sp, ("split", body, exit_) if greedy else ("split", exit_, body))

    def _repeat(self, node):
        lo, hi = node.lo, node.hi
        for _ in range(lo):
            self._c(node.sub)
        if hi is None:
            if lo == 0:
                self._star(node.sub, node.greedy)
            else:
                self._star(node.sub, node.greedy)
        else:
            # (hi - lo) nested optionals: sub(sub(...)?)?  to preserve greedy
            n_opt = hi - lo
            self._nested_opt(node.sub, n_opt, node.greedy)

    def _nested_opt(self, sub, k, greedy):
        if k <= 0:
            return
        sp = self.emit(("split", None, None))
        body = len(self.prog)
        self._c(sub)
        self._nested_opt(sub, k - 1, greedy)
        exit_ = len(self.prog)
        self.patch(sp, ("split", body, exit_) if greedy else ("split", exit_, body))


def compile_ast(node, ngroups):
    return _Compiler().compile(node, ngroups)
